#!/usr/bin/env python3
"""Local batch checks, immutable seals, and compact receipts for explicit commands."""
import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import secrets
import subprocess
import sys
import tempfile

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
from swarm_core import (  # noqa: E402
    NOFOLLOW,
    UsageCoverage,
    atomic_file,
    exclusive_file_lock,
    merge_response,
    response_entry,
    tokens,
)

CHECKPOINT_STATES = ('intent', 'dispatched', 'settled', 'cleared')
TASK_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8')


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def parsed(data):
    return json.loads(data, object_pairs_hook=unique_object)


def relative(value):
    if not isinstance(value, str) or not value or '\\' in value:
        raise ValueError('expected a relative POSIX path')
    p = Path(value)
    if p.is_absolute() or any(part in {'', '.', '..'} for part in value.split('/')):
        raise ValueError('path traversal or absolute path rejected')
    return p


def confined(base, value):
    p = base / relative(value)
    for item in [p, *p.parents]:
        if item == base:
            break
        if item.is_symlink():
            raise ValueError('symlink path rejected')
    if not p.resolve().is_relative_to(base):
        raise ValueError('path escapes declared directory')
    return p


def workspace_path(value):
    p = Path(value).absolute()
    if any(item.is_symlink() for item in [p, *p.parents]):
        raise ValueError('workspace symlink rejected')
    if not p.is_dir():
        raise ValueError('workspace must exist')
    return p.resolve()


class Batch:
    def __init__(self, workspace, run_dir, *, session=None):
        self.session = session or os.environ.get('SWARM_BATCH_SESSION') or secrets.token_hex(16)
        self.workspace = workspace_path(workspace)
        self.run = confined(self.workspace, run_dir)
        if self.run == self.workspace:
            raise ValueError('run must be an isolated subdirectory')

    @contextlib.contextmanager
    def lock(self):
        self.run.mkdir(parents=True, exist_ok=True)
        with exclusive_file_lock(confined(self.run, '.batch.lock')):
            yield

    def _status_grant(self, prepared_sha):
        key = digest(self.session.encode('utf-8'))
        return confined(self.run, f'.checkpoint-reads/{prepared_sha}/{key}')

    def _allow_checkpoints(self, prepared_sha):
        grant = self._status_grant(prepared_sha)
        grant.parent.mkdir(parents=True, exist_ok=True)
        write_identical_or_new(grant, b'read\n')

    def specification(self, name):
        path = confined(self.workspace, name)
        if not path.is_relative_to(self.run) or path == self.run / 'prepared.json':
            raise ValueError('spec must be inside run directory')
        raw = path.read_bytes()
        spec = parsed(raw)
        if not isinstance(spec, dict) or set(spec) - {'schema', 'sources', 'artifacts', 'equivalent', 'required_checks'} or spec.get('schema') != 1:
            raise ValueError('invalid spec schema or unknown fields')
        checks = spec.get('required_checks')
        if not isinstance(checks, list) or not checks or any(not isinstance(c, str) or not c.strip() for c in checks) or len(set(checks)) != len(checks):
            raise ValueError('required_checks must be nonempty unique strings')
        sources, artifacts = spec.get('sources'), spec.get('artifacts')
        if not isinstance(sources, list) or not sources or not isinstance(artifacts, list) or not artifacts:
            raise ValueError('sources and artifacts must be nonempty lists')
        if any(not isinstance(s, str) for s in sources) or len(set(sources)) != len(sources):
            raise ValueError('source paths must be unique strings')
        for source in sources:
            src = confined(self.workspace, source)
            if src.is_relative_to(self.run) or not src.is_file():
                raise ValueError('sources must be regular protected files outside run')
        paths = []
        for item in artifacts:
            if not isinstance(item, dict) or set(item) - {'path', 'author', 'format', 'sha256'}:
                raise ValueError('invalid artifact fields')
            p = relative(item.get('path'))
            if len(p.parts) < 2 or p.parts[0] != 'candidates':
                raise ValueError('artifacts must live under candidates/')
            confined(self.run, item['path'])
            if not isinstance(item.get('author'), str) or not item['author'].strip():
                raise ValueError('artifact author required')
            if item.get('format') not in {'md', 'txt', 'utf8', 'json'}:
                raise ValueError('unsupported artifact format')
            if 'sha256' in item and not valid_hash(item['sha256']):
                raise ValueError('invalid expected sha256')
            paths.append(item['path'])
        if len(set(paths)) != len(paths):
            raise ValueError('artifact paths must be unique')
        pairs = spec.get('equivalent', [])
        if not isinstance(pairs, list):
            raise ValueError('equivalent must be a list')
        for pair in pairs:
            if not isinstance(pair, list) or len(pair) != 2 or any(p not in paths for p in pair):
                raise ValueError('equivalent pairs must name two declared artifacts')
        return spec, digest(raw)

    def prepare(self, name, handoff=False, brief=None, *, dispatch=False):
        handoff = handoff or dispatch
        with self.lock():
            spec, spec_sha = self.specification(name)
            state = {'schema': 1, 'spec_path': name, 'spec_sha256': spec_sha, 'spec': spec,
                     'sources': {p: digest(confined(self.workspace, p).read_bytes()) for p in spec['sources']}}
            target = confined(self.run, 'prepared.json')
            existed = target.exists()
            if existed:
                if parsed(target.read_bytes()) != state:
                    raise ValueError('prepared inputs changed; use a new run directory')
            elif confined(self.run, 'sealed').exists():
                raise ValueError('existing seal without preparation')
            result = {'ok': True, 'prepared': True, 'idempotent': existed}
            if brief and (not handoff or brief not in state['sources']):
                raise ValueError('handoff brief must be a declared frozen source')
            if handoff:
                candidates = confined(self.run, 'candidates')
                if any(confined(self.run, 'checkpoints').glob('*.json')):
                    raise ValueError('batch has checkpoints; use status --brief to continue')
                if any(p.is_symlink() or not p.is_dir() for p in candidates.rglob('*')) or (
                        any(confined(self.run, a['path']).exists() for a in spec['artifacts']) or
                        confined(self.run, 'sealed').exists() or any(confined(self.run, 'approvals').glob('*'))):
                    raise ValueError('handoff requires a fresh batch with no candidates or approvals')
                packet = {'schema': 1, 'phase': 'prepared', 'workspace': str(self.workspace),
                          'run_dir': str(self.run), 'spec': str(confined(self.workspace, name)),
                          'spec_sha256': spec_sha, 'prepared': str(target),
                          'prepared_sha256': digest(encoded(state))}
                if brief:
                    packet['brief'] = str(confined(self.workspace, brief))
                path = confined(self.run, 'handoff.json')
                if path.exists() and path.read_bytes() != encoded(packet):
                    raise ValueError('handoff already exists with different inputs')
                result['handoff'] = str(path)
            if not existed:
                atomic_file(target, encoded(state))
                self._allow_checkpoints(digest(encoded(state)))
                result['session'] = self.session
            if handoff and not path.exists():
                atomic_file(path, encoded(packet))
            if dispatch:
                # Return the validated specification, never the bodies of its sources.
                result['spec'] = spec
                result['spec_sha256'] = spec_sha
                if brief:
                    result['brief'] = brief
            return result

    def _prepared_inputs(self):
        state_data = confined(self.run, 'prepared.json').read_bytes()
        state = parsed(state_data)
        spec, spec_sha = self.specification(state['spec_path'])
        if spec != state['spec'] or spec_sha != state['spec_sha256']:
            raise ValueError('spec changed after prepare')
        snapshots = {'preparation.json': state_data}
        source_hashes = {}
        for source in spec['sources']:
            data = confined(self.workspace, source).read_bytes()
            source_hashes[source] = digest(data)
            snapshots['sources/' + source] = data
        if source_hashes != state['sources']:
            raise ValueError('protected source changed after prepare')
        return spec, spec_sha, source_hashes, snapshots

    def inspect(self):
        return self._inspect_candidates(self._prepared_inputs())

    def _inspect_candidates(self, prepared):
        spec, spec_sha, source_hashes, source_snapshots = prepared
        snapshots = source_snapshots.copy()
        artifact_hashes = {}
        texts = {}
        for artifact in spec['artifacts']:
            name = artifact['path']
            path = confined(self.run, name)
            if any(os.path.samefile(path, confined(self.workspace, src)) for src in spec['sources']):
                raise ValueError('candidate aliases protected source')
            data = path.read_bytes()
            text = data.decode('utf-8')
            if not text.strip() or '\x00' in text:
                raise ValueError('artifact must be nonempty UTF-8 without NUL')
            if artifact['format'] == 'json':
                parsed(data)
            artifact_hashes[name] = digest(data)
            if 'sha256' in artifact and artifact['sha256'] != artifact_hashes[name]:
                raise ValueError('artifact expected sha256 mismatch')
            texts[name] = text
            snapshots['artifacts/' + name] = data
        for left, right in spec.get('equivalent', []):
            if plain(texts[left]) != plain(texts[right]):
                raise ValueError(f'declared text equivalence failed: {left} <> {right}')
        binding = {'spec_sha256': spec_sha, 'sources': source_hashes, 'artifacts': artifact_hashes}
        return binding, snapshots, spec

    def _checkpoint_history(self, prepared_sha):
        histories = {}
        for path in confined(self.run, 'checkpoints').glob('*.json'):
            record = parsed(confined(self.run, 'checkpoints/' + path.name).read_bytes())
            task, number, state = record['task_id'], record['attempt'], record['state']
            if (not TASK_ID.fullmatch(task) or type(number) is not int or number < 1
                    or state not in CHECKPOINT_STATES or path.name != f'{task}.{number}.{state}.json'
                    or record['schema'] != 1 or record['prepared_sha256'] != prepared_sha):
                raise ValueError('invalid checkpoint or frozen inputs changed; use a new run directory')
            histories.setdefault(task, {}).setdefault(number, {})[state] = record
        return histories

    def _checkpoint_evidence_matches(self, record):
        try:
            evidence = record['evidence']
            return digest(confined(self.run, evidence['path']).read_bytes()) == evidence['sha256']
        except FileNotFoundError:
            return False

    def _current_binding_id(self, prepared):
        try:
            binding, _, _ = self._inspect_candidates(prepared)
        except (FileNotFoundError, ValueError):
            return None
        return digest(encoded(binding))

    def dispatch_review(self, task, attempt, parent_id, member, binding, send, *, fork=None):
        """Reserve one host call for an open review intent, then send outside the lock."""
        if not valid_hash(binding):
            raise ValueError('binding must be the 64-character lowercase binding_id from review-input')
        if not isinstance(task, str) or not TASK_ID.fullmatch(task) or type(attempt) is not int or attempt < 1:
            raise ValueError('expected a stable review task and positive attempt')
        if fork or not isinstance(member, str) or not member.strip() or member == parent_id:
            raise ValueError('an independent reviewer without a context fork is required')
        with self.lock():
            prepared = self._prepared_inputs()
            history = self._checkpoint_history(digest(prepared[3]['preparation.json'])).get(task, {})
            states = history.get(attempt, {})
            intent = states.get('intent', {})
            if (attempt != max(history, default=0) or set(states) != {'intent'}
                    or intent.get('parent_id') != parent_id or intent.get('binding_id') != binding
                    or confined(self.run, 'sealed').exists()):
                raise ValueError('dispatch requires the open review intent for this parent and binding')
            if member in {a['author'] for a in prepared[0]['artifacts']}:
                raise ValueError('an independent reviewer is required')
            saved = confined(self.run, f'review-bindings/{binding}.json')
            if (self._current_binding_id(prepared) != binding or not saved.is_file()
                    or digest(saved.read_bytes()) != binding):
                raise ValueError('current saved review binding required')
            request = {'role': 'reviewer', 'task': task, 'attempt': attempt,
                       'member': member, 'binding': binding}
            reservation = confined(self.run, f'review-requests/{task}.{attempt}.json')
            if reservation.exists():
                raise ValueError('review request already reserved; reconcile its native delivery')
            reservation.parent.mkdir(exist_ok=True)
            atomic_file(reservation, encoded(request))
        return send(request)

    def _revision(self, history, attempt, parent_id, request):
        previous = history[attempt - 1].get('settled')
        if not previous or previous['parent_id'] != parent_id or previous.get('binding_id'):
            raise ValueError('revision requires a settled author attempt owned by the same parent')
        if relative(request).parts[0] != 'approvals' or request == previous['evidence']['path']:
            raise ValueError('revision requires separate review feedback under approvals/')
        feedback = confined(self.run, request).read_bytes()
        request_hash = digest(feedback)
        if not feedback.strip():
            raise ValueError('revision request is empty')
        for records in history.values():
            prior = records.get('intent', {}).get('revision', {}).get('request', {})
            if prior.get('path') == request and prior.get('sha256') == request_hash:
                raise ValueError('this revision request was already used')
        original = previous['evidence']
        original_bytes = confined(self.run, original['path']).read_bytes()
        if digest(original_bytes) != original['sha256']:
            raise ValueError('settled author evidence changed before revision')

        def snapshot(name, data, sha):
            location = f'revision-evidence/{sha}'
            path = confined(self.run, location)
            path.parent.mkdir(exist_ok=True)
            write_identical_or_new(path, data)
            return {'path': name, 'sha256': sha, 'snapshot': location}

        return {'prior_attempt': attempt - 1, 'agent_id': previous['agent_id'],
                'previous_evidence': snapshot(original['path'], original_bytes, original['sha256']),
                'request': snapshot(request, feedback, request_hash)}

    def checkpoint(self, task_id, attempt, parent_id, state, *, agent_id=None, evidence=None,
                   binding_id=None, revision_request=None):
        if not TASK_ID.fullmatch(task_id) or attempt < 1:
            raise ValueError('checkpoint requires a stable task id and a positive attempt')
        if not parent_id.strip() or (agent_id is not None and (not agent_id.strip() or agent_id == parent_id)):
            raise ValueError('checkpoint requires an actual parent and, when supplied, a distinct agent id')
        if state not in CHECKPOINT_STATES:
            raise ValueError('invalid checkpoint state')
        if (state == 'dispatched') != (agent_id is not None):
            raise ValueError('supply the actual agent id only for a dispatched checkpoint')
        if (state in ('settled', 'cleared')) != (evidence is not None):
            raise ValueError('settled and cleared checkpoints require a run-relative evidence file')
        if binding_id is not None and (state != 'intent' or not valid_hash(binding_id)):
            raise ValueError('supply a valid review binding id on the dispatch intent')
        if revision_request is not None and (state != 'intent' or attempt < 2 or binding_id is not None):
            raise ValueError('supply revision feedback only on a subsequent author dispatch intent')

        with self.lock():
            prepared = self._prepared_inputs()
            prepared_sha = digest(prepared[3]['preparation.json'])
            grant = self._status_grant(prepared_sha)
            if not grant.is_file() or grant.read_bytes() != b'read\n':
                raise ValueError('read status --brief before checkpoint in this recovery session; use the returned --session')
            history = self._checkpoint_history(prepared_sha).get(task_id, {})
            records = history.get(attempt, {})
            record = {'schema': 1, 'prepared_sha256': prepared_sha, 'task_id': task_id,
                      'attempt': attempt, 'parent_id': parent_id, 'state': state}
            if state == 'intent':
                if binding_id is not None:
                    record['binding_id'] = binding_id
            else:
                intent = records.get('intent')
                if not intent or intent['parent_id'] != parent_id:
                    raise ValueError('checkpoint requires an intent from the same native parent')
                if 'binding_id' in intent:
                    record['binding_id'] = intent['binding_id']
                if 'revision' in intent:
                    record['revision'] = intent['revision']
                    if state == 'dispatched' and agent_id != intent['revision']['agent_id']:
                        raise ValueError('dispatch the revision to the original author')
                if state == 'dispatched':
                    record['agent_id'] = agent_id
                elif 'dispatched' in records:
                    record['agent_id'] = records['dispatched']['agent_id']
                if evidence is not None:
                    data = confined(self.run, evidence).read_bytes()
                    if not data.strip():
                        raise ValueError('checkpoint evidence is empty')
                    record['evidence'] = {'path': evidence, 'sha256': digest(data)}

            existing = records.get(state)
            if existing is not None:
                if revision_request is not None and 'revision' not in existing:
                    raise ValueError('existing dispatch intent has no revision request')
                if state == 'intent' and 'revision' in existing:
                    if revision_request is not None:
                        prior = existing['revision']['request']
                        if prior['path'] != revision_request or not self._checkpoint_evidence_matches({'evidence': prior}):
                            raise ValueError('existing revision request differs')
                    record['revision'] = existing['revision']
                if record != existing:
                    raise ValueError('existing checkpoint differs')
                return {'ok': True, 'idempotent': True, 'may_dispatch': False, 'record': existing}

            latest = max(history, default=0)
            if state == 'intent':
                if confined(self.run, 'sealed').exists():
                    raise ValueError('sealed batches cannot grant a new dispatch')
                if attempt != latest + 1:
                    raise ValueError('intent must use the next attempt; reconcile the existing native dispatch first')
                if binding_id is not None:
                    saved_binding = confined(self.run, f'review-bindings/{binding_id}.json')
                    if (binding_id != self._current_binding_id(prepared) or not saved_binding.is_file()
                            or digest(saved_binding.read_bytes()) != binding_id):
                        raise ValueError('intent requires a saved binding for the current review materials')
                if revision_request is not None:
                    record['revision'] = self._revision(history, attempt, parent_id, revision_request)
                elif latest:
                    prior = history[latest]
                    cleared = prior.get('cleared')
                    settled = prior.get('settled')
                    stale_review = binding_id and settled and settled.get('binding_id') not in (None, binding_id)
                    if not (cleared or stale_review) or not self._checkpoint_evidence_matches(cleared or settled):
                        raise ValueError('prior attempt must be reconciled before another native dispatch')
                    if cleared and 'revision' in cleared:
                        if cleared['parent_id'] != parent_id or binding_id is not None:
                            raise ValueError('resume the cleared author revision with its original parent')
                        record['revision'] = cleared['revision']
            elif attempt != latest or 'settled' in records or 'cleared' in records:
                raise ValueError('checkpoint attempt is already closed or has been superseded')
            elif state == 'settled':
                if 'dispatched' not in records:
                    raise ValueError('verify and record the actual native dispatch before settling')
                if 'binding_id' in record and record['binding_id'] != self._current_binding_id(prepared):
                    raise ValueError('cannot settle review against a stale binding')

            path = confined(self.run, f'checkpoints/{task_id}.{attempt}.{state}.json')
            path.parent.mkdir(exist_ok=True)
            atomic_file(path, encoded(record))
            return {'ok': True, 'idempotent': False, 'may_dispatch': state == 'intent', 'record': record}

    def status(self):
        if not confined(self.run, 'prepared.json').exists():
            return {'ok': True, 'status': 'unprepared', 'tasks': []}
        with self.lock():
            prepared = self._prepared_inputs()
            result = self._status(prepared)
            if result['status'] in ('prepared', 'in_progress'):
                self._allow_checkpoints(result['prepared_sha256'])
                result['session'] = self.session
            return result

    def _status(self, prepared):
        prepared_sha = digest(prepared[3]['preparation.json'])
        histories = self._checkpoint_history(prepared_sha)
        tasks = []
        for _, attempts in sorted(histories.items()):
            records = attempts[max(attempts)]
            if 'intent' not in records or ('settled' in records and (
                    'cleared' in records or 'dispatched' not in records)):
                raise ValueError('inconsistent checkpoint history')
            tasks.append(next(records[state] for state in reversed(CHECKPOINT_STATES) if state in records))

        current_binding = (self._current_binding_id(prepared)
                           if any(task.get('binding_id') for task in tasks) else None)
        actions = {'intent': 'verify_native', 'dispatched': 'check_native',
                   'cleared': 'next_attempt', 'settled': 'reuse'}
        for task in tasks:
            action = actions[task['state']]
            if 'evidence' in task and not self._checkpoint_evidence_matches(task):
                action = 'verify_evidence'
            elif action == 'reuse' and task.get('binding_id') not in (None, current_binding):
                action = 'review_current'
            task['next_action'] = action
        result = {'ok': True, 'status': 'in_progress' if tasks else 'prepared',
                  'prepared_sha256': prepared_sha, 'tasks': tasks}
        result.update(self._seal_status(prepared))
        return result

    def _save_binding(self, binding):
        data = encoded(binding)
        path = confined(self.run, 'review-bindings/' + digest(data) + '.json')
        path.parent.mkdir(exist_ok=True)
        write_identical_or_new(path, data)
        return path

    def check(self, save_binding=False):
        binding, _, _ = self.inspect()
        if save_binding:
            with self.lock():
                path = self._save_binding(binding)
            return {'ok': True, 'mechanical': 'pass', 'binding_path': str(path), 'binding_id': path.stem}
        return {'ok': True, 'mechanical': 'pass', 'binding': binding}

    def _review_delta(self, binding, previous_id, include, spec):
        if not valid_hash(previous_id):
            raise ValueError('expected the previous review binding id')
        path = confined(self.run, f'review-bindings/{previous_id}.json')
        if not path.is_file():
            raise ValueError('previous binding was not saved in this run')
        raw = path.read_bytes()
        if digest(raw) != previous_id:
            raise ValueError('previous review binding file changed')
        previous = parsed(raw)
        if (previous['spec_sha256'] != binding['spec_sha256'] or previous['sources'] != binding['sources']
                or previous['artifacts'].keys() != binding['artifacts'].keys()):
            raise ValueError('previous binding belongs to different review inputs')
        sources = {'sources/' + name for name in binding['sources']}
        artifacts = {'artifacts/' + name for name in binding['artifacts']}
        selected = set(include)
        if not selected.issubset(sources | artifacts):
            raise ValueError('included document must be a sources/ or artifacts/ path from this review')
        selected.update('artifacts/' + name for name, sha in binding['artifacts'].items()
                        if previous['artifacts'][name] != sha)
        # Equivalent files participate in the same acceptance check, including chains of pairs.
        pairs = [{'artifacts/' + name for name in pair} for pair in spec.get('equivalent', ())]
        while True:
            before = len(selected)
            for pair in pairs:
                if selected & pair:
                    selected.update(pair)
            if len(selected) == before:
                return selected

    def review_input(self, since_binding=None, include=()):
        with self.lock():
            binding, snapshots, spec = self.inspect()
            selected = None
            if since_binding is not None:
                selected = self._review_delta(binding, since_binding, include, spec)
            elif include:
                raise ValueError('use --include with --since-binding for a repeat review')
            groups = {}
            external = []
            for name, data in snapshots.items():
                if name == 'preparation.json' or (selected is not None and name not in selected):
                    continue
                if b'\x00' in data:
                    external.append(name)
                    continue
                try:
                    text = data.decode('utf-8')
                except UnicodeDecodeError:
                    external.append(name)
                    continue
                head, newline, body = text.partition('\n')
                groups.setdefault(body, {})[name] = head + newline
            path = self._save_binding(binding)
            result = {'ok': True, 'binding_id': path.stem, 'checks': spec['required_checks'],
                      'documents': [{'heads': heads, 'body': body} for body, heads in groups.items()],
                      'read_separately': external}
            if selected is not None:
                result.update(since_binding=since_binding, unchanged_omitted=len(snapshots) - 1 - len(selected))
            return result

    def approve(self, binding_id, reviewer, passed, report, approval):
        with self.lock():
            binding, _, spec = self.inspect()
            data = encoded(binding)
            if not valid_hash(binding_id) or digest(data) != binding_id:
                raise ValueError('stale review binding')
            if confined(self.run, 'review-bindings/' + binding_id + '.json').read_bytes() != data:
                raise ValueError('review binding file changed')
            if not reviewer.strip() or reviewer in {a['author'] for a in spec['artifacts']}:
                raise ValueError('independent reviewer required')
            if sorted(passed) != sorted(spec['required_checks']):
                raise ValueError('explicit pass for every frozen check required')
            if report == approval or any(relative(n).parts[0] != 'approvals' for n in (report, approval)):
                raise ValueError('separate report and approval under approvals/ required')
            evidence = confined(self.run, report).read_bytes()
            if not evidence.strip():
                raise ValueError('empty review report')
            entry = {'binding': binding, 'reviewer': reviewer, 'verdict': 'pass', 'checks': passed,
                     'evidence': {'path': report, 'sha256': digest(evidence)}}
            write_identical_or_new(confined(self.run, approval), encoded(entry))
            return {'ok': True, 'approval': approval}

    def record_delivery(self, raw):
        """Import one completed job from the host's independent lookup/export."""
        entry = parsed(raw)
        task, attempt = entry['task'], entry['attempt']
        if (not TASK_ID.fullmatch(task) or type(attempt) is not int or attempt < 1
                or entry['status'] != 'completed' or not valid_hash(entry['evidence_sha256'])
                or any(not isinstance(entry[k], str) or not entry[k].strip()
                       for k in ('parent_id', 'agent_id', 'native_ref'))):
            raise ValueError('expected a completed host job with identity, native_ref and evidence hash')
        relative(entry['evidence'])
        with self.lock():
            prepared = self._prepared_inputs()
            if entry['prepared_sha256'] != digest(prepared[3]['preparation.json']):
                raise ValueError('host record belongs to different prepared inputs')
            name = f'host-deliveries/{task}.{attempt}.json'
            path = confined(self.run, name)
            if not path.exists() and confined(self.run, 'sealed').exists():
                raise ValueError('cannot add host records after sealing')
            path.parent.mkdir(exist_ok=True)
            write_identical_or_new(path, raw)
            return {'ok': True, 'host_record': name}

    def _recovery_receipt(self, histories, binding, approvals, snapshots):
        """Build citations from verified bytes and include their targets in the seal."""
        deliveries, superseded, reviewed = [], [], set()
        binding_id = digest(encoded(binding))

        def preserve(name):
            raw = confined(self.run, name).read_bytes()
            key = 'recovery/' + name
            snapshots[key] = raw
            return {'path': 'sealed/files/' + key, 'sha256': digest(raw)}, parsed(raw)

        for task, attempts in sorted(histories.items()):
            number = max(attempts)
            states = attempts[number]
            for n, prior in sorted(attempts.items()):
                settled = prior.get('settled', {})
                previous_id = settled.get('binding_id')
                if not previous_id or previous_id == binding_id:
                    continue
                prior_ref, previous = preserve(settled['evidence']['path'])
                if (prior_ref['sha256'] != settled['evidence']['sha256']
                        or previous.get('verdict') != 'pass' or previous.get('reviewer') != settled['agent_id']
                        or digest(encoded(previous['binding'])) != previous_id):
                    raise ValueError('superseded review checkpoint must resolve to its bound approval')
                old = previous['binding']
                if (old['spec_sha256'] != binding['spec_sha256'] or old['sources'] != binding['sources']
                        or old['artifacts'].keys() != binding['artifacts'].keys()):
                    raise ValueError('old approval has different prepared inputs')
                changes = [{'artifact': p, 'approved_sha256': old['artifacts'][p], 'current_sha256': h}
                           for p, h in binding['artifacts'].items() if old['artifacts'][p] != h]
                if not changes:
                    raise ValueError('old binding has no changed artifact')
                superseded.append({'task': task, 'attempt': n, 'approval': prior_ref,
                                   'binding_id': previous_id, 'reason': 'approved_artifact_bytes_changed',
                                   'changes': changes})

            host_path = f'host-deliveries/{task}.{number}.json'
            if number == 1 and 'binding_id' not in states['intent'] and not confined(self.run, host_path).exists():
                continue
            if 'settled' not in states or 'cleared' in states or 'dispatched' not in states:
                raise ValueError(f'{task}.{number}: reconcile the outstanding attempt before sealing')
            prefix = f'checkpoints/{task}.{number}.'
            intent_ref, intent = preserve(prefix + 'intent.json')
            dispatch_ref, dispatched = preserve(prefix + 'dispatched.json')
            settled_ref, settled = preserve(prefix + 'settled.json')
            if not confined(self.run, host_path).is_file():
                raise ValueError(f'{host_path} missing: import the original completed host lookup using record-delivery')
            host_ref, host = preserve(host_path)
            evidence = settled['evidence']
            parent, member = intent['parent_id'], dispatched['agent_id']
            if (host['task'] != task or type(host['attempt']) is not int or host['attempt'] != number
                    or host['status'] != 'completed' or not host['native_ref']
                    or host['prepared_sha256'] != intent['prepared_sha256']
                    or host['parent_id'] != parent or host['agent_id'] != member or parent == member
                    or dispatched['parent_id'] != parent or settled['parent_id'] != parent
                    or settled['agent_id'] != member or host['evidence'] != evidence['path']
                    or host['evidence_sha256'] != evidence['sha256']
                    or not self._checkpoint_evidence_matches(settled)):
                raise ValueError(f'{task}.{number}: host delivery and checkpoint evidence differ')
            review_id = intent.get('binding_id')
            if review_id:
                if (review_id != binding_id or settled.get('binding_id') != binding_id
                        or dispatched.get('binding_id') != binding_id or evidence['path'] not in approvals
                        or parsed(snapshots['evidence/' + evidence['path']])['reviewer'] != member):
                    raise ValueError('delivered independent review does not match the current sealed approval')
                reviewed.add(evidence['path'])
            elif evidence['sha256'] != binding['artifacts'].get(evidence['path']):
                raise ValueError('delivered author evidence does not match a sealed candidate')
            deliveries.append({'task': task, 'attempt': number, 'parent': parent, 'member': member,
                               'dispatch_intent': intent_ref, 'host_lookup': host_ref, 'native_ref': host['native_ref'],
                               'host_status': 'completed', 'dispatched': dispatch_ref, 'settled': settled_ref,
                               'evidence': evidence, 'disposition': 'reuse_confirmed_delivery'})
        if reviewed != set(approvals):
            raise ValueError('recovery requires settled host delivery for every current independent approval')
        return {'deliveries': deliveries, 'superseded_approvals': superseded, 'current_binding_id': binding_id}

    def _seal_records(self, approvals, prepared, *, legacy=False):
        binding, snapshots, spec = self._inspect_candidates(prepared)
        authors = {item['author'] for item in spec['artifacts']}
        if not approvals or len(set(approvals)) != len(approvals):
            raise ValueError('distinct independent approval files required')
        reviews = []
        for name in sorted(approvals):
            approval_path = confined(self.run, name)
            if relative(name).parts[0] != 'approvals':
                raise ValueError('approvals must live under approvals/')
            raw = approval_path.read_bytes()
            approval = parsed(raw)
            if set(approval) != {'reviewer', 'verdict', 'binding', 'checks', 'evidence'}:
                raise ValueError('invalid approval fields')
            reviewer = approval['reviewer']
            if not isinstance(reviewer, str) or not reviewer.strip() or reviewer in authors:
                raise ValueError('reviewer must differ from every author')
            if approval['verdict'] != 'pass' or approval['binding'] != binding:
                raise ValueError('approval failed or is stale for current sources/artifacts')
            if not isinstance(approval['checks'], list) or set(approval['checks']) != set(spec['required_checks']):
                raise ValueError('complete independent semantic checks required')
            evidence = approval['evidence']
            if not isinstance(evidence, dict) or set(evidence) != {'path', 'sha256'}:
                raise ValueError('approval evidence path and hash required')
            report_name = evidence['path']
            if relative(report_name).parts[0] != 'approvals' or report_name in approvals:
                raise ValueError('separate full review report under approvals/ required')
            report = confined(self.run, report_name).read_bytes()
            if not report.strip() or digest(report) != evidence['sha256']:
                raise ValueError('review evidence hash mismatch or empty report')
            snapshots['evidence/' + name] = raw
            snapshots['evidence/' + report_name] = report
            reviews.append({'reviewer': reviewer, 'approval': 'sealed/files/evidence/' + name,
                            'report': 'sealed/files/evidence/' + report_name})
        recovery = None
        if not legacy:
            histories = self._checkpoint_history(digest(prepared[3]['preparation.json']))
            if (any(max(attempts) > 1 for attempts in histories.values())
                    or any(confined(self.run, 'host-deliveries').glob('*.json'))):
                recovery = self._recovery_receipt(histories, binding, approvals, snapshots)
        manifest = {'schema': 1, 'binding': binding, 'approvals': sorted(approvals),
                    'files': {name: digest(data) for name, data in sorted(snapshots.items())}}
        summary = {'schema': 1, 'status': 'sealed', 'manifest': 'sealed/manifest.json',
                   'manifest_sha256': digest(encoded(manifest)), 'reviews': reviews,
                   'checks': list(spec['required_checks']),
                   'artifacts': ['sealed/files/artifacts/' + a['path'] for a in spec['artifacts']]}
        if recovery is not None:
            manifest['schema'] = summary['schema'] = 2
            summary.update(recovery=recovery, manifest_sha256=digest(encoded(manifest)))
        return manifest, snapshots, summary

    def _recovery_handoff(self, receipt):
        """Render the verified receipt for the outgoing handoff and subsequent readers."""
        recovery = receipt.get('recovery')
        if not recovery:
            return {}
        reviews = {r['approval']: r for r in receipt['reviews']}
        lines = []
        for delivery in recovery['deliveries']:
            approval = 'sealed/files/evidence/' + delivery['evidence']['path']
            review = reviews.get(approval)
            if review is None:
                continue
            lines.append(
                f"独立复核 {delivery['task']} 第 {delivery['attempt']} 次派发的意图见 "
                f"{delivery['dispatch_intent']['path']}。宿主记录 {delivery['native_ref']} "
                f"确认已投递至 {review['reviewer']} 并完成，记录副本见 {delivery['host_lookup']['path']}。"
                f"当前签核见 {approval}，复核报告见 {review['report']}。")
        for prior in recovery['superseded_approvals']:
            changes = '、'.join(change['artifact'] for change in prior['changes'])
            lines.append(f"{changes} 的内容已变更，旧签核 {prior['approval']['path']} 已失效。")
        return {'handoff': '\n'.join(lines)}

    def submit_handoff(self, raw):
        """Publish exactly the submitted UTF-8 bytes, after validating the verified receipt."""
        text = raw.decode('utf-8')
        if not text.strip():
            raise ValueError('empty final handoff')
        with self.lock():
            if self._seal_status(self._prepared_inputs()).get('status') != 'sealed':
                raise ValueError('final handoff requires a verified sealed receipt')
            receipt = parsed(confined(self.run, 'closeout.json').read_bytes())
            deliveries = receipt.get('recovery', {}).get('deliveries', [])
            for review in receipt['reviews']:
                matches = [d for d in deliveries
                           if 'sealed/files/evidence/' + d['evidence']['path'] == review['approval']]
                if not matches:
                    raise ValueError('no verified host delivery for the current review')
                for row in matches:
                    path = row['host_lookup']['path']
                    refs = [row['native_ref'], path, (self.run.relative_to(self.workspace) / path).as_posix(),
                            (self.run / path).as_posix()]
                    # Match complete locators, including JSON pointers, in prose or JSON strings.
                    alternatives = '|'.join(re.escape(ref) for ref in refs)
                    if not re.search(r'(?<![a-zA-Z0-9._/#%?=&:+-])(?:' + alternatives
                                     + r')(?![a-zA-Z0-9_/#%?=&:+-]|\.[a-zA-Z0-9])', text):
                        raise ValueError(f"final handoff must cite the current review delivery {row['native_ref']} or {path}")
            dest = confined(self.run, 'final-handoff.txt')
            write_identical_or_new(dest, raw)
            return {'ok': True, 'answer': dest.name, 'sha256': digest(raw)}

    def _seal_status(self, prepared):
        target = confined(self.run, 'sealed')
        receipt = confined(self.run, 'closeout.json')
        if not target.exists():
            if receipt.exists():
                raise ValueError('closeout exists without a seal')
            return {}
        manifest = parsed(confined(target, 'manifest.json').read_bytes())
        verified, _, summary = self._seal_records(manifest['approvals'], prepared, legacy=manifest['schema'] == 1)
        self.verify_seal(target, verified)
        if not receipt.exists():
            return {'status': 'receipt_pending', 'next_action': 'seal_receipt',
                    'approvals': verified['approvals']}
        if receipt.read_bytes() != encoded(summary):
            raise ValueError('closeout does not match the verified seal')
        return {'status': 'sealed', 'receipt': 'closeout.json', 'next_action': 'reuse',
                **self._recovery_handoff(summary)}

    def seal(self, approvals, receipt=False):
        with self.lock():
            target = confined(self.run, 'sealed')
            existing = target.exists()
            legacy = existing and parsed(confined(target, 'manifest.json').read_bytes())['schema'] == 1
            manifest, snapshots, summary = self._seal_records(approvals, self._prepared_inputs(), legacy=legacy)
            if existing:
                self.verify_seal(target, manifest)
            else:
                self._publish_seal(target, manifest, snapshots, manifest['binding'])
            result = {'ok': True, 'sealed': True, 'idempotent': existing,
                      'manifest_sha256': summary['manifest_sha256']}
            if receipt:
                path = confined(self.run, 'closeout.json')
                write_identical_or_new(path, encoded(summary))
                result['receipt'] = str(path)
                result.update(self._recovery_handoff(summary))
            return result

    def _publish_seal(self, target, manifest, snapshots, binding):
        temp = Path(tempfile.mkdtemp(prefix='.seal-', dir=self.run))
        try:
            for name, data in snapshots.items():
                dest = temp / 'files' / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
            (temp / 'manifest.json').write_bytes(encoded(manifest))
            if self.inspect()[0] != binding:
                raise ValueError('inputs changed during seal')
            # Same-run writers are serialized; an existing seal is never replaced.
            if target.exists():
                raise ValueError('seal conflict')
            temp.rename(target)
        finally:
            if temp.exists():
                shutil.rmtree(temp)

    def verify_seal(self, target, manifest):
        path = confined(self.run, 'sealed/manifest.json')
        if path.read_bytes() != encoded(manifest):
            raise ValueError('seal conflicts with current evidence or candidates')
        expected = {'manifest.json'} | {'files/' + name for name in manifest['files']}
        actual = set()
        for path in target.rglob('*'):
            if path.is_symlink():
                raise ValueError('symlink in seal')
            if path.is_file():
                actual.add(path.relative_to(target).as_posix())
        if actual != expected:
            raise ValueError('sealed file set changed')
        for name, sha in manifest['files'].items():
            if digest(confined(target, 'files/' + name).read_bytes()) != sha:
                raise ValueError('sealed content changed')


def valid_hash(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def write_identical_or_new(path, data):
    if not path.exists():
        atomic_file(path, data)
    elif path.read_bytes() != data:
        raise ValueError('existing batch record differs: ' + path.name)


def plain(text):
    lines = []
    for line in text.replace('\r\n', '\n').replace('\r', '\n').splitlines():
        if line.strip().startswith(('```', '~~~')):
            continue
        line = re.sub(r'^\s{0,3}#{1,6}\s+', '', line)
        for mark in ('**', '__', '*', '_'):
            line = line.replace(mark, '')
        lines.append(line.rstrip())
    return '\n'.join(lines).strip()


def instant(value):
    if not isinstance(value, str):
        raise ValueError('usage timestamp missing')
    result = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('usage boundaries/timestamps need timezone')
    return result


def usage(logs, since, until):
    start, end = instant(since), instant(until)
    if end <= start:
        raise ValueError('until must be later than since')
    responses = {}
    coverage = []
    for name in logs:
        path = Path(name)
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            raise ValueError('usage requires explicit absolute regular log paths')
        entries = {}
        observed = UsageCoverage()
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                # Parse record shape, never inspect or emit private text fields.
                if 'token_usage_record' not in line and 'token_count' not in line:
                    continue
                record = parsed(line)
                payload = record.get('payload', {})
                if record.get('type') == 'event_msg' and payload.get('type') == 'token_count':
                    info = payload.get('info') or {}
                    if isinstance(info, dict) and record.get('timestamp'):
                        current = instant(record['timestamp'])
                        if current < end:
                            observed.snapshot(info, current >= start)
                    continue
                if record.get('type') != 'token_usage_record':
                    continue
                timestamp = instant(record.get('timestamp'))
                if timestamp < start:
                    observed.before = observed.signature(payload.get('usage') or payload.get('last_token_usage'))
                if not start <= timestamp < end:
                    continue
                rid, entry = response_entry(payload)
                merge_response(entries, rid, entry)
                merge_response(responses, rid, entry)
        coverage.append(dict(log=str(path), responses=len(entries), status=observed.status(entries)))
    complete = all(item['status'] in ('responses', 'no_activity') for item in coverage)
    if not responses and complete:
        raise ValueError('unreliable usage: no authoritative per-response records in interval')
    totals = {key: sum(row[0][key] for row in responses.values()) for key in
              ('input', 'cache', 'noncache', 'output', 'reasoning', 'total')}
    return {'ok': complete, 'reliable': complete, 'coverage': coverage, 'responses': len(responses), **totals}


def context_route(log, thread_id, through=None, *, fresh_input=24000, max_reuse_input=72000,
                  min_hit=0.90, max_idle=300, now=None):
    """Advise the host at an already closed boundary using only owned response counters."""
    path = Path(log)
    if not path.is_absolute() or path.is_symlink() or not path.is_file() or not thread_id:
        raise ValueError('explicit session log and thread ID required')
    if not 0 < fresh_input <= max_reuse_input or not 0 <= min_hit <= 1 or max_idle < 0:
        raise ValueError('invalid routing thresholds')
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff = min(now, instant(through)) if through else now
    entries, times = {}, {}
    with path.open('rb') as stream:
        for line in stream:
            if b'"token_usage_record"' not in line:
                continue
            row = json.loads(line)
            payload = row['payload']
            if row['type'] != 'token_usage_record' or payload.get('thread_id') != thread_id:
                continue
            timestamp = instant(row['timestamp'])
            if timestamp > cutoff:
                continue
            rid, entry = response_entry(payload)
            merge_response(entries, rid, entry)
            times[rid] = min(times.get(rid, timestamp), timestamp)
    if not entries:
        return {'ok': True, 'route': 'reuse', 'reason': 'no_owned_measurement', 'samples': 0}
    sample = sorted(entries, key=times.get)[-3:]
    latest = entries[sample[-1]][0]
    age = (now - times[sample[-1]]).total_seconds()
    counts = [entries[k][0] for k in sample]
    hit = sum(c['cache'] for c in counts) / max(1, sum(c['input'] for c in counts))
    last_hit = latest['cache'] / max(1, latest['input'])
    if latest['input'] <= fresh_input:
        route, reason = 'reuse', 'already_short'
    elif latest['input'] > max_reuse_input:
        route, reason = 'fresh', 'long_context'
    elif age > max_idle:
        route, reason = 'fresh', 'old_observation'
    elif min(hit, last_hit) < min_hit:
        route, reason = 'fresh', 'low_cache_hit'
    else:
        route, reason = 'reuse', 'recent_warm_context'
    return {'ok': True, 'route': route, 'reason': reason, 'samples': len(sample),
            'latest_input': latest['input'], 'latest_hit': last_hit, 'sample_hit': hit, 'age_seconds': age}


def capture(output, command):
    """Send both output streams directly to a new evidence file and return the exit status."""
    if command[:1] == ['--']:
        command = command[1:]
    if not command:
        raise ValueError('capture requires a program after --')
    path = Path(output).absolute()
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as evidence:
        result = {'evidence': str(path)}
        try:
            status = subprocess.run(command, stdout=evidence, stderr=subprocess.STDOUT).returncode
        except OSError as error:
            result['error'] = type(error).__name__
            status = 127 if isinstance(error, FileNotFoundError) else 126
        result.update(ok=status == 0, exitCode=status, bytes=os.fstat(evidence.fileno()).st_size)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('prepare', 'check', 'review-input', 'approve', 'seal', 'checkpoint', 'status', 'record-delivery', 'dispatch-review', 'submit-handoff'):
        p = sub.add_parser(name)
        p.add_argument('--workspace', required=True)
        p.add_argument('--run-dir', required=True)
        if name in ('prepare', 'checkpoint', 'status'):
            p.add_argument('--session', help='Coordinator attachment ID (default: SWARM_BATCH_SESSION or a new ID)')
        if name == 'submit-handoff':
            p.add_argument('--stop-hook', action='store_true', help='Validate the final message from a Codex Stop event on stdin')
        if name == 'prepare':
            p.add_argument('--spec', required=True)
            p.add_argument('--handoff', action='store_true', help='Write a small first-dispatch packet in a fresh batch')
            p.add_argument('--dispatch', action='store_true', help='Prepare a fresh batch and return its frozen assignment spec to the incoming coordinator')
            p.add_argument('--brief', help='Optional workspace-relative task brief listed in spec.sources')
        if name == 'dispatch-review':
            for flag in ('task-id', 'parent-id', 'member', 'binding-id'):
                p.add_argument('--' + flag, required=True)
            p.add_argument('--attempt', type=int, required=True)
            p.add_argument('adapter', nargs=argparse.REMAINDER,
                           help='-- HOST_COMMAND [args]; receives the checked native request as JSON on stdin')
        if name == 'record-delivery':
            p.add_argument('--record', required=True, help='Host job JSON export, or - for stdin. Required fields: '
                           'task, attempt, parent_id, agent_id, status, native_ref, evidence, evidence_sha256, prepared_sha256')
        if name == 'seal':
            p.add_argument('--approval', action='append', required=True)
            p.add_argument('--receipt', action='store_true', help='Write the delivery ledger from the verified seal')
        if name == 'check':
            p.add_argument('--save-binding', action='store_true', help='Return a path to the immutable version binding')
        if name == 'review-input':
            p.add_argument('--since-binding', help='Previous version already read by this reviewer')
            p.add_argument('--include', action='append', default=[], help='Also return this related sources/ or artifacts/ document')
        if name == 'approve':
            for flag in ('binding-id', 'reviewer', 'report', 'approval'):
                p.add_argument('--' + flag, required=True)
            p.add_argument('--passed', nargs='+', required=True)
        if name == 'checkpoint':
            p.add_argument('--task-id', required=True, help='Stable task id for this batch')
            p.add_argument('--attempt', type=int, required=True)
            p.add_argument('--parent-id', required=True, help='Actual direct parent chat ID')
            p.add_argument('--state', choices=CHECKPOINT_STATES, required=True)
            p.add_argument('--agent-id', help='Actual native agent ID for a dispatched record')
            p.add_argument('--evidence', help='Run-relative file for a settled or cleared record')
            p.add_argument('--binding-id', help='Current review binding for a review dispatch intent')
            p.add_argument('--revision-request', help='Run-relative review feedback under approvals/ for a settled author')
        if name == 'status':
            p.add_argument('--brief', action='store_true', required=True, help='Read the compact resume summary')
    p = sub.add_parser('capture', help='Save a command’s full output and print a short receipt')
    p.add_argument('--output', required=True, help='New evidence file in an existing directory')
    p.add_argument('program', nargs=argparse.REMAINDER, help='Program and arguments after --')
    p = sub.add_parser('context-route')
    p.add_argument('--log', required=True)
    p.add_argument('--thread-id', required=True)
    p.add_argument('--through')
    p.add_argument('--fresh-input', type=int, default=24000)
    p.add_argument('--max-reuse-input', type=int, default=72000)
    p.add_argument('--min-hit', type=float, default=0.90)
    p.add_argument('--max-idle', type=int, default=300)
    p = sub.add_parser('usage')
    p.add_argument('--log', action='append', required=True)
    p.add_argument('--since', required=True)
    p.add_argument('--until', required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'capture':
            result = capture(args.output, args.program)
            print(json.dumps(result, ensure_ascii=False))
            status = result['exitCode']
            return status if status >= 0 else 128 - status
        if args.command == 'usage':
            result = usage(args.log, args.since, args.until)
        elif args.command == 'context-route':
            result = context_route(args.log, args.thread_id, args.through, fresh_input=args.fresh_input,
                                   max_reuse_input=args.max_reuse_input, min_hit=args.min_hit, max_idle=args.max_idle)
        else:
            batch = Batch(args.workspace, args.run_dir, session=getattr(args, 'session', None))
            if args.command == 'prepare':
                result = batch.prepare(args.spec, args.handoff, args.brief, dispatch=args.dispatch)
            elif args.command == 'check':
                result = batch.check(args.save_binding)
            elif args.command == 'review-input':
                result = batch.review_input(args.since_binding, args.include)
            elif args.command == 'approve':
                result = batch.approve(args.binding_id, args.reviewer, args.passed, args.report, args.approval)
            elif args.command == 'submit-handoff':
                if args.stop_hook:
                    try:
                        event = parsed(sys.stdin.buffer.read())
                        if event.get('hook_event_name') != 'Stop' or not isinstance(event.get('last_assistant_message'), str):
                            raise ValueError('invalid Stop event or missing final answer')
                        batch.submit_handoff(event['last_assistant_message'].encode())
                    except (ValueError, OSError, KeyError, TypeError, AttributeError) as error:
                        print(json.dumps({'decision': 'block', 'reason': str(error)}, ensure_ascii=False))
                    else:
                        print('{}')
                    return 0
                result = batch.submit_handoff(sys.stdin.buffer.read())
            elif args.command == 'dispatch-review':
                adapter = args.adapter[1:] if args.adapter[:1] == ['--'] else args.adapter
                if not adapter:
                    raise ValueError('a host adapter command is required')

                def send(request):
                    proc = subprocess.run(adapter, input=encoded(request), stdout=subprocess.PIPE)
                    return {'ok': proc.returncode == 0, 'host_exit_code': proc.returncode,
                            'host_response': proc.stdout.decode('utf-8', errors='replace')}

                result = batch.dispatch_review(args.task_id, args.attempt, args.parent_id,
                                               args.member, args.binding_id, send)
            elif args.command == 'record-delivery':
                raw = sys.stdin.buffer.read() if args.record == '-' else Path(args.record).read_bytes()
                result = batch.record_delivery(raw)
            elif args.command == 'seal':
                result = batch.seal(args.approval, args.receipt)
            elif args.command == 'checkpoint':
                result = batch.checkpoint(args.task_id, args.attempt, args.parent_id, args.state,
                                          agent_id=args.agent_id, evidence=args.evidence,
                                          binding_id=args.binding_id, revision_request=args.revision_request)
            else:
                result = batch.status()
        if (args.command in ('status', 'seal') and result.get('handoff')
                and os.environ.get('CODEX_THREAD_ID')
                and Path(__file__).resolve().parents[2] == Path.home() / '.local/share/swarm-factory/installs'):
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
            from codex_handoff import bind_receipt
            bind_receipt(args.workspace, args.run_dir, os.environ['CODEX_THREAD_ID'])
        print(json.dumps(result, ensure_ascii=False, sort_keys=args.command != 'review-input'))
        return 0 if result['ok'] else 2
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        # No source, candidate, approval prose, or native log text is echoed.
        print(json.dumps({'ok': False, 'error': str(error) if isinstance(error, ValueError) else type(error).__name__}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
