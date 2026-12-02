#!/usr/bin/env python3
"""Local, append-only Swarm handoff board. Queuing never implies agent wake-up."""
import argparse
try:
    import fcntl
except ImportError:  # Windows: emulate the exclusive bus lock with msvcrt
    fcntl = None
    import msvcrt
import hashlib
import json
import math
import time
import os
import re
import shutil
import sqlite3
import stat
import sys
import uuid
from contextlib import contextmanager
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path

MAX_TEXT = 8000
MAX_FILE = 5 * 1024 * 1024
MAX_TOTAL = 15 * 1024 * 1024
MAX_JOURNAL_READ = 8 * 1024 * 1024
MAX_RECENT = 2000
STATES = {'queued', 'dispatched', 'received', 'error'}
MAX_NATIVE_LEASE = 120
SENDING_TIMEOUT_SECONDS = 120
BRIDGE_COALESCE_SECONDS = 6
BRIDGE_NOTICE_RESULTS = ('accepted', 'unknown', 'error')
MAX_NOTICE_ATTEMPTS = 3
STUCK_NOTICE_STATES = frozenset({'sending', 'stale_sending', 'unknown', 'exhausted', 'backoff'})
MENTION = re.compile(r'(?<![\w@])@([\w/][\w./:-]*)', re.UNICODE)
SENSITIVE = re.compile(r'(^\.env(?:\.|$)|^id_(?:rsa|dsa|ecdsa|ed25519)(?:\.|$)|(?:credential|secret|password|token)|\.(?:pem|key|p12|pfx|keystore)$)', re.I)
NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)  # symlink-open guard; absent on Windows
NONBLOCK = getattr(os, 'O_NONBLOCK', 0)  # non-blocking open flag; absent on Windows


class SubmissionConflict(ValueError):
    """A client reused a submission key for different content."""


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def _timestamp(value):
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except (ValueError, AttributeError, TypeError, OverflowError):
        return 0


def _notice_status(notice, bridge_lease=None, now_ts=None):
    if notice is None:
        return 'ready'
    tick = time.time() if now_ts is None else now_ts
    status = notice.get('status')
    if status == 'error':
        attempts = notice.get('attempts', 1)
        if 0 < attempts < MAX_NOTICE_ATTEMPTS:
            return 'ready' if tick >= _timestamp(notice.get('at')) + 2 ** attempts else 'backoff'
        return 'exhausted'
    if status == 'sending':
        bridge_live = (
            isinstance(bridge_lease, dict)
            and bridge_lease.get('status') == 'online'
            and 0 <= tick - _timestamp(bridge_lease.get('at')) < 15
        )
        if (not bridge_live or bridge_lease.get('owner') != notice.get('owner')) and (
            tick - _timestamp(notice.get('at')) >= SENDING_TIMEOUT_SECONDS
        ):
            return 'stale_sending'
        return 'sending'
    return status or 'ready'


def _notice_is_eligible(notice, bridge_lease=None, now_ts=None):
    return _notice_status(notice, bridge_lease, now_ts) in ('ready', 'stale_sending')


def string(value, label, maximum=512, empty=False):
    if not isinstance(value, str) or (not empty and not value.strip()) or len(value) > maximum or '\x00' in value:
        raise ValueError(f'invalid {label}')
    return value


def event_id(value):
    string(value, 'event id', 36)
    try:
        if str(uuid.UUID(value)) != value:
            raise ValueError('invalid event id')
    except (ValueError, AttributeError):
        raise ValueError('invalid event id') from None
    return value


def roster_index(roster):
    if not isinstance(roster, list) or not roster or len(roster) > 1000:
        raise ValueError('roster must be a nonempty list of current chat members')
    members, aliases = {}, {}
    for item in roster:
        if not isinstance(item, dict):
            raise ValueError('invalid roster member')
        ident = string(item.get('id'), 'member id')
        path = string(item.get('path'), 'member path')
        if ident == 'human' or ident in members or not path.startswith('/'):
            raise ValueError('duplicate or invalid roster member')
        member = {'id': ident, 'path': path}
        for key in ('name', 'nickname'):
            member[key] = string(item.get(key, ''), f'member {key}', empty=True)
        parent = item.get('parentId')
        if parent is not None:
            string(parent, 'parent id')
        member['parentId'] = parent
        members[ident] = member
        for alias in {ident, path, path.rsplit('/', 1)[-1], member['name'], member['nickname']} - {''}:
            aliases.setdefault(alias, set()).add(ident)
    return members, aliases


def dispatch_route(members, root, target):
    if target == root:
        return {'kind': 'self'}
    parent = members.get(target, {}).get('parentId')
    seen = set()
    node = target
    while node in members and node not in seen:
        seen.add(node)
        owner = members[node].get('parentId')
        if owner == root:
            return {'kind': 'child' if node == target else 'relay', 'nextHopId': node,
                    'nextHopPath': members[node]['path'], 'directParentId': parent}
        node = owner
    return {'kind': 'unresolved'}


class Bus:
    def __init__(self, workspace, thread_id):
        if not isinstance(workspace, (str, os.PathLike)):
            raise ValueError('invalid workspace')
        self.workspace = Path(workspace).resolve(strict=True)
        if not self.workspace.is_dir():
            raise ValueError('workspace must be a directory')
        string(thread_id, 'thread id', 512)
        self.thread_id = thread_id
        # Hash prevents traversal and collisions after slug replacement/truncation.
        slug = re.sub(r'[^A-Za-z0-9_-]', '_', thread_id)[:64]
        safe_id = slug + '-' + hashlib.sha256(thread_id.encode()).hexdigest()[:16]
        self.root = self.workspace / 'work' / 'swarm' / 'board-bus' / safe_id
        if not self.root.resolve().is_relative_to(self.workspace):
            raise ValueError('bus directory escapes workspace')
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not self.root.resolve().is_relative_to(self.workspace):
            raise ValueError('bus directory escapes workspace')
        for name in ('artifacts', 'status', 'clients'):
            folder = self.root / name
            folder.mkdir(exist_ok=True, mode=0o700)
            if folder.is_symlink() or not folder.resolve().is_relative_to(self.root.resolve()):
                raise ValueError('unsafe bus directory')
        self.journal = self.root / 'events.jsonl'
        self._roster_file = self.root / 'roster.json'
        self._bridge_file = self.root / 'bridge.json'
        self._notices_file = self.root / 'notifications.json'
        self.dashboard_dir = self.root

    @contextmanager
    def _lock(self, name='bus.lock'):
        fd = os.open(self.root / name, os.O_CREAT | os.O_RDWR | NOFOLLOW, 0o600)
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            else:  # Windows: byte-range lock; closing the fd releases it
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            yield
        finally:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _atomic(self, path, value):
        temp = path.with_name('.' + path.name + '-' + uuid.uuid4().hex)
        try:
            with temp.open('x', encoding='utf-8') as stream:
                os.chmod(temp, 0o600)
                json.dump(value, stream, ensure_ascii=False, separators=(',', ':'))
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)

    def _read_json(self, path):
        if not path.resolve(strict=True).is_relative_to(self.root.resolve()):
            raise ValueError('bus record escapes storage directory')
        fd = os.open(path, os.O_RDONLY | NOFOLLOW)
        with os.fdopen(fd, 'r', encoding='utf-8') as stream:
            raw = stream.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            raise ValueError('bus record too large')
        return json.loads(raw)

    def _overlay(self, event):
        path = self.root / 'status' / (event_id(event['id']) + '.json')
        if path.exists():
            event['delivery'].update(self._read_json(path))
        return event

    def _load(self, ident):
        path = self.root / 'artifacts' / event_id(ident) / 'manifest.json'
        if not path.exists():
            raise ValueError('unknown event id')
        return self._overlay(self._read_json(path))

    @staticmethod
    def _read_optional_json(path):
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None

    @classmethod
    def _read_object(cls, path):
        value = cls._read_optional_json(path)
        return value if isinstance(value, dict) else {}

    def bind_dashboard(self, scope):
        if not re.fullmatch(r'[a-f0-9]{32}', scope):
            raise ValueError('invalid dashboard scope')
        self.dashboard_dir = self.root / 'dashboards' / scope
        if not self.dashboard_dir.resolve().is_relative_to(self.root):
            raise ValueError('dashboard directory escapes bus')
        self.dashboard_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    @property
    def dashboard_members_file(self):
        return self.dashboard_dir / 'dashboard-members.json'

    def read_dashboard_members(self):
        """Prefer scoped settings and retain the last matching legacy settings."""
        legacy = self.workspace / 'work' / 'swarm' / 'dashboard-members.json'
        saved = self.root / 'dashboard-members.legacy.json'

        def read(path):
            data = self._read_object(path)
            return data if data.get('threadId') == self.thread_id else None

        with self._lock():
            if self.dashboard_dir != self.root:
                return read(self.dashboard_members_file) or {}
            current = read(self.dashboard_members_file)
            if current is not None:
                return current
            last = read(saved)
            current = read(legacy)
            if current is not None and current != last:
                self._atomic(saved, current)
            return current or last or {}

    def update_roster(self, roster, event_run=None, event_started=None):
        with self._lock():
            if self.dashboard_dir != self.root:
                active_file = self.root / 'dashboard-active.json'
                active = self._read_object(active_file)
                selected = active.get('scope') == self.dashboard_dir.name
                if selected and event_run and active.get('eventRun') == event_run:
                    if event_started is None and active.get('eventStartedAt') is not None:
                        return  # A rotated source no longer contains the active run.
                scoped = self.dashboard_dir / 'roster.json'
                if self._read_optional_json(scoped) != roster:
                    self._atomic(scoped, roster)
                if not selected:
                    return
                if event_run and event_started is not None:
                    old_start = active.get('eventStartedAt') if active.get('eventRun') == event_run else None
                    start = min(old_start, event_started) if old_start is not None else event_started
                    if active.get('eventRun') != event_run or active.get('eventStartedAt') != start:
                        self._atomic(active_file, {**active, 'eventRun': event_run, 'eventStartedAt': start})
            if self._read_optional_json(self._roster_file) != roster:
                self._atomic(self._roster_file, roster)

    def read_handoff_file(self, ident, attachment_index=None):
        """Read the note or a numbered attachment from its own handoff directory."""
        if attachment_index is not None and (type(attachment_index) is not int or attachment_index < 0):
            raise ValueError('invalid attachment index')
        event = self._load(ident)
        path = Path(event['submissionPath'] if attachment_index is None
                    else event['attachments'][attachment_index]['path'])
        if not path.resolve().is_relative_to(self.root / 'artifacts' / ident) or path.is_symlink():
            raise ValueError('invalid handoff file')
        return path.read_bytes()

    def _attachment(self, raw):
        if not isinstance(raw, (str, os.PathLike)):
            raise ValueError('invalid attachment path')
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self.workspace / candidate
        resolved = candidate.resolve(strict=True)
        if not resolved.is_relative_to(self.workspace):
            raise ValueError('attachment escapes workspace')
        relative = resolved.relative_to(self.workspace)
        if any(part in {'.ssh', '.aws', '.gnupg', '.azure', '.kube'} or SENSITIVE.search(part) for part in relative.parts):
            raise ValueError('credential or sensitive attachment is not allowed')
        fd = os.open(resolved, os.O_RDONLY | NOFOLLOW | NONBLOCK)
        details = os.fstat(fd)
        if not stat.S_ISREG(details.st_mode) or details.st_size > MAX_FILE:
            os.close(fd)
            raise ValueError('attachment must be a regular file of at most 5 MB')
        return fd, resolved, details.st_size

    @contextmanager
    def _journal_writer(self):
        # Called under bus.lock. Seal a torn final line before looking up a
        # retry or appending another event. A complete JSON value missing only
        # its newline is recovered; readers already skip incomplete JSON.
        fd = os.open(self.journal, os.O_CREAT | os.O_APPEND | os.O_RDWR | NOFOLLOW, 0o600)
        with os.fdopen(fd, 'a+b') as stream:
            if stream.seek(0, os.SEEK_END):
                stream.seek(-1, os.SEEK_END)
                if stream.read(1) != b'\n':
                    stream.write(b'\n')
                    stream.flush()
                    os.fsync(stream.fileno())
            yield stream

    @staticmethod
    def _recipient_ids(text, mentions, members, aliases, sender_id):
        targets = set()
        requested = list(mentions) + [match.group(1).rstrip('.,:') for match in MENTION.finditer(text)]
        for raw in requested:
            alias = string(raw, 'mention').removeprefix('@')
            if alias == 'all':
                targets.update(members)
                continue
            matches = aliases.get(alias, set())
            if len(matches) != 1:
                raise ValueError(f'unknown or ambiguous mention: {alias}')
            targets.update(matches)
        targets.discard(sender_id)
        return [ident for ident in members if ident in targets]

    def _replay_submission(self, ident, text, mentions, members, aliases, attachments, native_dispatch):
        event = self._load(ident)
        # Legacy events recorded resolved recipients, without the original mentions.
        conflict = SubmissionConflict('该提交键已用于不同内容、收件人或附件')
        if 'requestMentions' in event:
            same_targets = event['requestMentions'] == mentions
        else:
            try:
                resolved = self._recipient_ids(text, mentions, members, aliases, event['from'])
            except ValueError:
                raise conflict from None
            same_targets = set(event['to']) == set(resolved)
        if (event['text'] != text or not same_targets or len(event['attachments']) != len(attachments)
                or event.get('requestNativeDispatch', native_dispatch) != native_dispatch):
            raise conflict
        for raw, saved in zip(attachments, event['attachments']):
            try:
                fd, source, size = self._attachment(raw)
            except FileNotFoundError:
                # An identical retry can recover the committed snapshot after the source is removed.
                if str((self.workspace / raw).resolve()) == saved['sourcePath']:
                    continue
                raise conflict from None
            with os.fdopen(fd, 'rb') as stream:
                if str(source) != saved['sourcePath'] or size != saved['size']:
                    raise conflict
                digest = hashlib.sha256(stream.read(MAX_FILE + 1)).hexdigest()
                if digest != saved['sha256']:
                    raise conflict
        return event

    def publish(self, sender, text, mentions, attachments, roster, client_id=None,
                native_dispatch=False, lease_seconds=MAX_NATIVE_LEASE):
        members, aliases = roster_index(roster)
        string(sender, 'sender')
        if sender == 'human':
            sender_id = 'human'
        else:
            matches = {ident for ident, member in members.items() if sender in {ident, member['path']}}
            if len(matches) != 1:
                raise ValueError('sender must be a current member id or path, or human')
            sender_id = matches.pop()
        string(text, 'text', MAX_TEXT, empty=True)
        if not isinstance(mentions, list) or len(mentions) > 1000:
            raise ValueError('mentions must be a list')
        if not isinstance(attachments, list) or len(attachments) > 10:
            raise ValueError('at most 10 attachments are allowed')
        if not text.strip() and not attachments:
            raise ValueError('text or attachment is required')
        if client_id is not None:
            string(client_id, 'client id', 128)
        request_mentions = sorted({string(raw, 'mention').removeprefix('@') for raw in mentions})
        if type(native_dispatch) is not bool:
            raise ValueError('native_dispatch must be a boolean')
        if type(lease_seconds) not in (int, float) or not 0 < lease_seconds <= MAX_NATIVE_LEASE or not math.isfinite(lease_seconds):
            raise ValueError('native dispatch lease must be greater than zero and at most 120 seconds')
        # The persisted ISO timestamps have microsecond resolution. Round a
        # positive requested lease up to that resolution, still bounded by 120s.
        lease_micros = max(1, math.ceil(lease_seconds * 1_000_000))
        client_key = hashlib.sha256((sender_id + '\x00' + client_id).encode()).hexdigest() if client_id else None
        with self._lock(), self._journal_writer() as journal:
            if client_key:
                client_file = self.root / 'clients' / client_key
                if client_file.exists():
                    return self._replay_submission(self._read_json(client_file)['id'], text, request_mentions,
                                                   members, aliases, attachments, native_dispatch)
                # The journal commit can survive an interrupted client-file write.
                # Consult the complete, incremental journal index before publishing.
                with self._pending_index() as db:
                    self._catch_up(db)
                    existing = db.execute('SELECT event FROM published_clients WHERE sender = ? AND client = ?',
                                          (sender_id, client_id)).fetchone()
                if existing:
                    self._atomic(client_file, {'id': existing[0]})
                    return self._replay_submission(existing[0], text, request_mentions, members, aliases, attachments, native_dispatch)
            target_ids = self._recipient_ids(text, mentions, members, aliases, sender_id)
            if native_dispatch:
                if sender_id == 'human' or not target_ids:
                    raise ValueError('native dispatch requires a real sender and recipients')
                if any(members[target]['parentId'] != sender_id for target in target_ids):
                    raise ValueError('native dispatch owner must be the direct parent of every recipient')
            ident, at = str(uuid.uuid4()), now()
            folder = self.root / 'artifacts' / ident
            folder.mkdir(mode=0o700)
            saved, total = [], 0
            try:
                for index, raw in enumerate(attachments):
                    fd, source, size = self._attachment(raw)
                    try:
                        total += size
                        if total > MAX_TOTAL:
                            raise ValueError('attachments exceed 15 MB total')
                        filename = f'{index + 1:02d}-' + (re.sub(r'[^\w.\-]', '_', source.name)[:140] or 'attachment')
                        destination = folder / filename
                        digest, actual = hashlib.sha256(), 0
                        with os.fdopen(fd, 'rb') as incoming:
                            fd = None
                            with destination.open('xb') as outgoing:
                                os.chmod(destination, 0o600)
                                while True:
                                    chunk = incoming.read(64 * 1024)
                                    if not chunk:
                                        break
                                    actual += len(chunk)
                                    if actual > MAX_FILE or total - size + actual > MAX_TOTAL:
                                        raise ValueError('attachment grew beyond size limits')
                                    outgoing.write(chunk)
                                    digest.update(chunk)
                        total += actual - size
                        saved.append({'name': source.name, 'path': str(destination), 'sourcePath': str(source), 'size': actual, 'sha256': digest.hexdigest()})
                    finally:
                        if fd is not None:
                            os.close(fd)
                submission = folder / 'submission.md'
                event = {'id': ident, 'at': at, 'from': sender_id, 'to': target_ids, 'kind': 'submission', 'text': text,
                         'attachments': saved, 'submissionPath': str(submission), 'clientId': client_id,
                         'targetPaths': {target: members[target]['path'] for target in target_ids},
                         'routes': {target: dispatch_route(members, self.thread_id, target) for target in target_ids},
                         'delivery': {target: {'status': 'queued', 'at': at} for target in target_ids}}
                if client_key:
                    event['requestMentions'] = request_mentions
                    event['requestNativeDispatch'] = native_dispatch
                if native_dispatch:
                    expires = (datetime.fromisoformat(at.replace('Z', '+00:00')) + timedelta(microseconds=lease_micros)).isoformat().replace('+00:00', 'Z')
                    for state in event['delivery'].values():
                        state['nativeClaim'] = {'owner': sender_id, 'at': at, 'expiresAt': expires, 'leaseSeconds': lease_micros / 1_000_000}
                body = '\n'.join(['# Swarm submission', '', f'Event: {ident}', f'UTC: {at}', f'From: {sender_id}',
                                  'To: ' + (', '.join(f'{target} ({members[target]["path"]})' for target in target_ids) or '(public board; no wake targets)'),
                                  '', '## Message', '', text, '', '## Attachments', ''] +
                                 ([f'- {item["name"]}: {item["path"]} ({item["size"]} bytes; SHA-256 {item["sha256"]})' for item in saved] or ['(none)'])) + '\n'
                with submission.open('x', encoding='utf-8') as stream:
                    os.chmod(submission, 0o600)
                    stream.write(body)
                self._atomic(folder / 'manifest.json', event)
                line = (json.dumps(event, ensure_ascii=False, separators=(',', ':')) + '\n').encode()
                journal.write(line)
                journal.flush()
                os.fsync(journal.fileno())
                if client_key:
                    self._atomic(client_file, {'id': ident})
                return event
            except BaseException:
                # Preserve a completed handoff if it may already have reached the journal.
                if not (folder / 'manifest.json').exists():
                    shutil.rmtree(folder)
                raise

    def events(self, after=None, limit=200):
        if after is not None:
            event_id(after)
        if type(limit) is not int or not 1 <= limit <= MAX_RECENT:
            raise ValueError('limit must be between 1 and 2000')
        with self._lock():
            if not self.journal.exists():
                return []
            fd = os.open(self.journal, os.O_RDONLY | NOFOLLOW)
            with os.fdopen(fd, 'rb') as stream:
                length = os.fstat(stream.fileno()).st_size
                start = max(0, length - MAX_JOURNAL_READ)
                stream.seek(start)
                if start:
                    stream.readline()
                raw = stream.read(MAX_JOURNAL_READ)
            rows = []
            for line in raw.splitlines(keepends=True):
                if not line.endswith(b'\n'):
                    continue
                try:
                    row = json.loads(line)
                    if row.get('kind') == 'submission':
                        rows.append(row)
                except (ValueError, UnicodeError, AttributeError):
                    continue
            rows = rows[-MAX_RECENT:]
            if after:
                matched = next((index for index, row in enumerate(rows) if row['id'] == after), None)
                if matched is None:
                    if rows:
                        raise ValueError('unknown events cursor')
                else:
                    rows = rows[matched + 1:]
            # Cursor reads advance oldest first, while initial reads show the latest page.
            selected = rows[:limit] if after else rows[-limit:]
            return [self._overlay(row) for row in selected]

    @staticmethod
    def native_claim_active(row, target, tick=None):
        """Malformed, future-dated, expired or released claims fail open to fallback."""
        try:
            state = row['delivery'][target]
            claim = state.get('nativeClaim', {})
            if state['status'] != 'queued' or claim.get('releasedAt') or claim.get('owner') != row['from'] or row['from'] == 'human':
                return False
            lease = claim['leaseSeconds']
            if type(lease) not in (int, float) or not 0 < lease <= MAX_NATIVE_LEASE or not math.isfinite(lease) or claim['at'] != row['at']:
                return False
            issued = datetime.fromisoformat(claim['at'].replace('Z', '+00:00'))
            expires = datetime.fromisoformat(claim['expiresAt'].replace('Z', '+00:00'))
            if issued.tzinfo is None or expires.tzinfo is None:
                return False
            duration = (expires - issued).total_seconds()
            tick = time.time() if tick is None else tick
            return 0 < duration <= lease and issued.timestamp() <= tick < expires.timestamp()
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            return False

    def release_native(self, ident, target, sender, roster):
        members, _ = roster_index(roster)
        owners = [i for i, member in members.items() if sender in {i, member['path']}]
        if len(owners) != 1:
            raise ValueError('native dispatch owner must be a real current member')
        with self._lock():
            row = self._load(ident)
            if target not in row['to'] or target not in members:
                raise ValueError('target is not a current recipient')
            owner = owners[0]
            claim = row['delivery'][target].get('nativeClaim', {})
            if owner != row['from'] or claim.get('owner') != owner or members[target]['parentId'] != owner:
                raise ValueError('only the direct parent that published the native claim can release it')
            if row['delivery'][target]['status'] != 'queued':
                raise ValueError('only a queued native claim can be released')
            claim.setdefault('releasedAt', now())
            self._atomic(self.root / 'status' / (row['id'] + '.json'), row['delivery'])
            return {'eventId': row['id'], 'targetId': target, 'released': True, 'status': 'queued'}

    def _coordinator(self, row, target, owner, members):
        if target not in row['delivery']:
            raise ValueError('target is not a recipient')
        owners = [i for i, m in members.items() if owner in (i, m['path'])]
        assignment = row['delivery'][target].get('assignment', {})
        route = assignment.get('route', row.get('routes', {}).get(target, {}))
        parent = members.get(target, {}).get('parentId') or route.get('directParentId')
        if len(owners) != 1 or owners[0] not in (self.thread_id, parent):
            raise ValueError('only the current root or direct parent can reconcile this delivery')
        return owners[0]

    def _check_inflight(self, row, target, notice, *, stopped=False):
        state = row['delivery'][target]
        allowed = ('queued', 'error', 'dispatched') if stopped else ('queued', 'error')
        if (state['status'] not in allowed or (state.get('dispatchedAt') and not stopped)
                or self.native_claim_active(row, target) or notice.get('status') == 'sending'):
            raise ValueError('delivery is settled, claimed, or may be in flight')

    def _stopped_receipt(self, path, ident, target):
        fd, source, _ = self._attachment(path)
        with os.fdopen(fd, 'rb') as stream:
            data = stream.read(64 * 1024 + 1)
        if len(data) > 64 * 1024:
            raise ValueError('stop receipt exceeds 64 KiB')
        evidence = json.loads(data)
        if (not isinstance(evidence, dict) or evidence.get('eventId') != ident
                or evidence.get('targetId') != target or evidence.get('status') != 'stopped'):
            raise ValueError('stop receipt must identify this event, original recipient and a stopped outcome')
        native_ref = string(evidence.get('nativeRef'), 'native stop receipt reference', 512)
        return {'path': str(source), 'sha256': hashlib.sha256(data).hexdigest(), 'nativeRef': native_ref}

    def retire(self, ident, target, owner, reason, confirmed, roster, replacement=None, stopped_receipt=None):
        """Close an absent recipient or atomically hand their slot to a new member."""
        if confirmed is not True:
            raise ValueError('confirm no native dispatch is in flight')
        string(reason, 'reason', 512)
        with self._lock():
            members, _ = roster_index(self._read_json(self._roster_file) if self._roster_file.exists() else roster)
            row = self._load(ident)
            owner = self._coordinator(row, target, owner, members)
            state = row['delivery'][target]
            decision = {'owner': owner, 'reason': reason, 'replacement': replacement}
            if stopped_receipt is not None:
                decision['stoppedReceipt'] = self._stopped_receipt(stopped_receipt, ident, target)
            if state.get('resolution') == decision:
                return {'eventId': ident, 'targetId': target, **state}
            if target in members:
                raise ValueError('retirement requires a recipient absent from the current roster')
            notices = self._read_object(self._notices_file)
            self._check_inflight(row, target, notices.get(ident + ':' + target, {}), stopped=stopped_receipt is not None)
            at = now()
            if replacement is not None:
                if replacement not in members or replacement in row['delivery']:
                    raise ValueError('replacement must be a current member without a delivery for this event')
                if owner != self.thread_id and members[replacement]['parentId'] != owner:
                    raise ValueError('a parent can only replace with its own direct child')
                route = dispatch_route(members, self.thread_id, replacement)
                if route['kind'] == 'unresolved':
                    raise ValueError('replacement has no current route')
                row['delivery'][replacement] = {
                    'status': 'queued', 'at': at,
                    'assignment': {'fromTarget': target, 'at': at, 'path': members[replacement]['path'], 'route': route},
                }
                # Error deliveries can already have been pruned from the index.
                # Index first, then commit both recipient states in one status file.
                with self._pending_index() as db:
                    db.execute('INSERT OR IGNORE INTO pending VALUES (?)', (ident,))
            if state['status'] == 'dispatched':
                state.setdefault('dispatchedAt', state['at'])
            state.update(status='replaced' if replacement else 'closed', previousStatus=state['status'],
                         previousAt=state['at'], at=at, resolution=decision)
            self._atomic(self.root / 'status' / (ident + '.json'), row['delivery'])
            return {'eventId': ident, 'targetId': target, **state}

    def defer_notice(self, ident, target, owner, reason, confirmed, roster, *, resume=False):
        if confirmed is not True:
            raise ValueError('confirm no native dispatch is in flight')
        with self._lock():
            members, _ = roster_index(self._read_json(self._roster_file) if self._roster_file.exists() else roster)
            row = self._load(ident)
            owner = self._coordinator(row, target, owner, members)
            if target not in members or row['delivery'][target]['status'] != 'queued':
                raise ValueError('only a current queued recipient can be deferred or resumed')
            key = ident + ':' + target
            notices = self._read_object(self._notices_file)
            previous = notices.get(key, {})
            self._check_inflight(row, target, previous)
            if resume:
                if previous.get('status') != 'deferred':
                    raise ValueError('only an explicitly deferred notice can be resumed')
                del notices[key]
            else:
                string(reason, 'reason', 512)
                notices[key] = {'status': 'deferred', 'owner': owner, 'reason': reason, 'at': now()}
            self._atomic(self._notices_file, notices)
            return {'eventId': ident, 'targetId': target, 'notice': 'ready' if resume else 'deferred'}

    def backlog(self, limit, notice_filter=None):
        if not 1 <= limit <= 20:
            raise ValueError('backlog limit must be between 1 and 20')
        if notice_filter is None:
            states = {'ready', 'deferred'}
        elif notice_filter == 'stuck':
            states = STUCK_NOTICE_STATES
        elif notice_filter == 'all':
            states = 'all'
        else:
            states = {notice_filter}
        with self._lock():
            jobs = self._pending_wakes_locked(include_claimed=False, include_text=False, notice_states=states, limit=limit)
            stuck = self._pending_wakes_locked(include_claimed=False, include_text=False, notice_states=STUCK_NOTICE_STATES)
        fields = ('eventId', 'targetId', 'submissionPath', 'route', 'notice')
        return {'pending': [{key: job[key] for key in fields} for job in jobs], 'stuck': len(stuck)}

    @contextmanager
    def _pending_index(self):
        # Called under bus.lock. Update the pending set, retry keys and journal
        # cursor in a single transaction, including on first open of an old bus.
        path = self.root / 'pending.sqlite3'
        if path.is_symlink():
            raise ValueError('invalid pending index')
        db = sqlite3.connect(path)
        try:
            with db:
                db.execute('CREATE TABLE IF NOT EXISTS pending (event TEXT UNIQUE NOT NULL)')
                db.execute('CREATE TABLE IF NOT EXISTS cursor (id INTEGER PRIMARY KEY, offset INTEGER NOT NULL)')
                db.execute('CREATE TABLE IF NOT EXISTS published_clients '
                           '(sender TEXT NOT NULL, client TEXT NOT NULL, event TEXT NOT NULL, PRIMARY KEY (sender, client))')
                yield db
        finally:
            db.close()

    def _catch_up(self, db):
        if not self.journal.exists():
            return
        fd = os.open(self.journal, os.O_RDONLY | NOFOLLOW)
        with os.fdopen(fd, 'rb') as stream:
            # Cursor 1 belongs to older pending-only readers. Bootstrap both
            # indexes from the full journal even if an older reader is still live.
            row = db.execute('SELECT offset FROM cursor WHERE id = 2').fetchone()
            offset = row[0] if row else 0
            if not row or os.fstat(fd).st_size < offset:
                db.execute('DELETE FROM pending')
                db.execute('DELETE FROM published_clients')
                offset = 0
            stream.seek(offset)
            committed = offset
            for line in stream:
                if not line.endswith(b'\n'):
                    break
                committed += len(line)
                try:
                    event = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if isinstance(event, dict) and event.get('kind') == 'submission':
                    try:
                        eid = event_id(event.get('id'))
                    except ValueError:
                        continue
                    if event.get('to'):
                        db.execute('INSERT OR IGNORE INTO pending VALUES (?)', (eid,))
                    if isinstance(event.get('clientId'), str) and isinstance(event.get('from'), str):
                        db.execute('INSERT OR IGNORE INTO published_clients VALUES (?, ?, ?)',
                                   (event['from'], event['clientId'], eid))
            if not row or committed != row[0]:
                db.execute('INSERT OR REPLACE INTO cursor VALUES (2, ?)', (committed,))

    def pending_wakes(self, include_claimed=True, *, include_text=True, event_ids=None, notice_states=None, limit=None):
        with self._lock():
            return self._pending_wakes_locked(
                include_claimed=include_claimed,
                include_text=include_text,
                event_ids=event_ids,
                notice_states=notice_states,
                limit=limit,
            )

    def _pending_wakes_locked(self, include_claimed=True, *, include_text=True, event_ids=None, notice_states=None, limit=None):
        pending = []
        with self._pending_index() as db:
            members = None
            notices = self._read_object(self._notices_file) if notice_states is not None else {}
            lease = self._read_object(self._bridge_file) if notice_states is not None else {}
            tick = time.time()
            if self._roster_file.exists():
                # Routing uses stable IDs even if a later batch reused a stage or nickname.
                members = {m['id']: m for m in self._read_json(self._roster_file)}
            self._catch_up(db)
            if event_ids is None:
                records = db.execute('SELECT event FROM pending ORDER BY rowid')
            else:
                ids = tuple(event_ids)
                records = db.execute('SELECT event FROM pending WHERE event IN ('
                                     + ','.join('?' for _ in ids) + ') ORDER BY rowid', ids)
            for (ident,) in records.fetchall():
                try:
                    row = self._load(ident)
                except (OSError, ValueError):
                    continue
                queued = [target for target, state in row['delivery'].items() if state['status'] == 'queued']
                if not queued:
                    db.execute('DELETE FROM pending WHERE event = ?', (ident,))
                for target in queued:
                    if include_claimed or not self.native_claim_active(row, target):
                        if notice_states is not None:
                            notice = notices.get(ident + ':' + target)
                            notice_status = _notice_status(notice, lease, tick)
                            if notice_states != 'all' and notice_status not in notice_states:
                                continue
                        assignment = row['delivery'][target].get('assignment', {})
                        route = (dispatch_route(members, self.thread_id, target) if members is not None
                                 else assignment.get('route') or row.get('routes', {}).get(target, {'kind': 'unresolved'}))
                        job = {'eventId': ident, 'targetId': target, 'targetPath': assignment.get('path') or row['targetPaths'][target],
                               'sender': row['from'], 'status': 'queued', 'route': route,
                               'submissionPath': row['submissionPath'], 'at': row['at']}
                        if include_text:
                            job['text'] = row['text']
                        if notice_states is not None:
                            job['notice'] = notice_status
                        pending.append(job)
                        if limit is not None and len(pending) >= limit:
                            return pending
        return pending

    def bridge_heartbeat(self):
        """Return the heartbeat used by the dashboard, or an empty record when offline."""
        lease = self._read_object(self._bridge_file)
        if (lease.get('threadId') == self.thread_id and lease.get('status') == 'online'
                and time.time() - _timestamp(lease.get('at')) < 15):
            return lease
        return {}

    def _bridge_is_live(self, lease):
        return (lease.get('threadId') == self.thread_id and lease.get('status') == 'online'
                and 0 <= time.time() - _timestamp(lease.get('at')) < 15)

    def poll_bridge_wakes(self, owner, wanted=None):
        """Refresh this owner's heartbeat and return eligible wakes, or None if busy."""
        with self._lock():
            previous = self._read_object(self._bridge_file)
            if (previous.get('status') == 'online'
                    and (previous.get('owner') != owner or previous.get('threadId') != self.thread_id)
                    and 0 <= time.time() - _timestamp(previous.get('at')) < 12):
                return None
            lease = dict(
                status='online', at=now(), threadId=self.thread_id, owner=owner,
                mode='host-cell', coalesceSeconds=BRIDGE_COALESCE_SECONDS,
                lifecycle='valid only while host cell and tool context remain active')
            self._atomic(self._bridge_file, lease)
            notices = self._read_object(self._notices_file)
            event_ids = {ident for ident, _ in wanted} if wanted is not None else None
            return self._notifiable_wakes_locked(notices, lease, wanted=wanted, event_ids=event_ids)

    def recheck_bridge_wakes(self, wanted):
        """Recheck the accumulated batch against current delivery and notice records."""
        with self._lock():
            return self._notifiable_wakes_locked(
                self._read_object(self._notices_file),
                self._read_object(self._bridge_file),
                wanted=wanted,
            )

    def _notifiable_wakes_locked(self, notices, lease, *, wanted=None, event_ids=None):
        tick = time.time()
        return [
            job for job in self._pending_wakes_locked(include_claimed=False, include_text=False, event_ids=event_ids)
            if (wanted is None or (job['eventId'], job['targetId']) in wanted)
            and _notice_is_eligible(notices.get(job['eventId'] + ':' + job['targetId']), lease, tick)
        ]

    def reserve_bridge_wakes(self, owner, pending):
        """Reserve still-queued wakes, or return None if the owner changed."""
        with self._lock():
            lease = self._read_object(self._bridge_file)
            if lease.get('owner') != owner:
                return None
            notices = self._read_object(self._notices_file)
            tick = time.time()
            reserved = []
            for job in pending:
                ident, target = job['eventId'], job['targetId']
                key = ident + ':' + target
                previous = notices.get(key)
                row = self._load(ident)
                if (_notice_is_eligible(previous, lease, tick) and row['delivery'][target]['status'] == 'queued'
                        and not self.native_claim_active(row, target)):
                    attempts = previous.get('attempts', 1) if previous else 0
                    notices[key] = dict(status='sending', owner=owner, at=now(), attempts=attempts + 1)
                    reserved.append(job)
            if reserved:
                self._atomic(self._notices_file, notices)
            return reserved

    def _notice_event(self, ident, target):
        try:
            event = self._load(ident)
        except (OSError, ValueError):
            event = None
        if not event or target not in event.get('delivery', {}):
            raise ValueError('Notification target is not a real recipient')
        return event

    def retry_notice(self, ident, target):
        with self._lock():
            lease = self._read_object(self._bridge_file)
            event = self._notice_event(ident, target)
            notices = self._read_object(self._notices_file)
            key = ident + ':' + target
            previous = notices.get(key, {})
            if event['delivery'][target]['status'] != 'queued':
                raise ValueError('Only queued delivery can be retried')
            if (self._bridge_is_live(lease) and previous.get('status') == 'sending'
                    and previous.get('owner') == lease.get('owner')):
                raise ValueError('A live bridge still owns this notification')
            notices.pop(key, None)
            self._atomic(self._notices_file, notices)

    def record_notice(self, owner, ident, target, status, error='', *, reserved=False):
        if status not in BRIDGE_NOTICE_RESULTS:
            raise ValueError('invalid notification status')
        with self._lock():
            lease = self._read_object(self._bridge_file)
            self._notice_event(ident, target)
            notices = self._read_object(self._notices_file)
            key = ident + ':' + target
            previous = notices.get(key, {})
            if reserved:
                # A host call may return after another bridge takes over the lease.
                if previous.get('status') != 'sending' or previous.get('owner') != owner:
                    raise ValueError('Send reservation no longer belongs to this owner')
            elif lease.get('owner') != owner or not self._bridge_is_live(lease):
                raise ValueError('Only the current live bridge owner can record notifications')
            elif previous.get('status') == 'sending' and previous.get('owner') != owner:
                raise ValueError('Another bridge owns the send reservation')
            attempts = previous.get('attempts', int(bool(previous)))
            if previous.get('status') != 'sending':
                attempts += 1  # Supports bridges that predate reserve.
            notices[key] = dict(status=status, at=now(), attempts=attempts, error=error[:1000])
            self._atomic(self._notices_file, notices)

    def stop_bridge(self, owner):
        with self._lock():
            if self._read_object(self._bridge_file).get('owner') == owner:
                self._atomic(self._bridge_file, dict(
                    status='offline', at=now(), threadId=self.thread_id, owner=owner))

    def inbox(self, member=None, ident=None, after=None, before=None, limit=10, full=False):
        if not 1 <= limit <= 100:
            raise ValueError('inbox limit must be between 1 and 100')
        def matches(row):
            return not member or not row['to'] or member in row['delivery']
        with self._lock():
            if ident:
                row = self._load(ident)
                if not matches(row):
                    raise ValueError('event is not in this inbox')
                rows = [row]
            else:
                rows = deque(maxlen=limit)
                cursor = event_id(after or before) if after or before else None
                reached = cursor is None
                if self.journal.exists():
                    fd = os.open(self.journal, os.O_RDONLY | NOFOLLOW)
                    with os.fdopen(fd, 'rb') as stream:
                        for line in stream:
                            if not line.endswith(b'\n'):
                                break
                            try:
                                row = json.loads(line)
                            except ValueError:
                                continue
                            if row.get('id') == cursor:
                                reached = True
                                if before:
                                    break
                                continue
                            if (not after or reached) and row.get('kind') == 'submission':
                                if member and row['to'] and member not in row['to']:
                                    row = self._overlay(row)
                                if matches(row):
                                    rows.append(row)
                                    if after and len(rows) == limit:
                                        break
                if cursor and not reached:
                    raise ValueError('unknown inbox cursor')
                rows = [self._overlay(row) for row in rows]
        if not full:
            rows = [dict(id=r['id'], at=r['at'], sender=r['from'], summary=' '.join(r['text'].split())[:160],
                         status=r['delivery'].get(member, {}).get('status'),
                         submissionPath=r['submissionPath']) for r in rows]
        return {'events': rows, 'firstCursor': rows[0]['id'] if rows else None,
                'lastCursor': rows[-1]['id'] if rows else None}

    def ack(self, event_id, target, status, error=''):
        string(target, 'target')
        if not isinstance(status, str) or status not in STATES:
            raise ValueError('invalid delivery status')
        string(error, 'error', 2000, empty=True)
        with self._lock():
            row = self._load(event_id)
            if target not in row['delivery']:
                raise ValueError('target is not a recipient of this event')
            previous = row['delivery'][target]['status']
            allowed = {'queued': STATES, 'error': STATES, 'dispatched': {'dispatched', 'received', 'error'}, 'received': {'received'}}
            dispatched_at = row['delivery'][target].get('dispatchedAt')
            if status not in allowed.get(previous, set()) or (status == 'queued' and dispatched_at):
                raise ValueError('delivery status cannot move backwards')
            state = {'status': status, 'at': now(), 'error': error}
            if 'assignment' in row['delivery'][target]:
                state['assignment'] = row['delivery'][target]['assignment']
            if status == 'dispatched' or dispatched_at or previous == 'dispatched':
                state['dispatchedAt'] = dispatched_at or (row['delivery'][target]['at'] if previous == 'dispatched' else state['at'])
            row['delivery'][target] = state
            if status == 'queued':
                # Index first: a crash before the status write only leaves a stale
                # candidate, which pending_wakes reconciles against durable delivery.
                with self._pending_index() as db:
                    db.execute('INSERT OR IGNORE INTO pending VALUES (?)', (row['id'],))
            self._atomic(self.root / 'status' / (row['id'] + '.json'), row['delivery'])
            return {'eventId': row['id'], 'targetId': target, **state}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', required=True)
    parser.add_argument('--thread-id', required=True)
    parser.add_argument('--roster-file', required=True, help='JSON list of real current chat members')
    commands = parser.add_subparsers(dest='command', required=True)
    post = commands.add_parser('post')
    post.add_argument('--sender', required=True)
    post.add_argument('--text-file', required=True)
    post.add_argument('--mention', action='append', default=[])
    post.add_argument('--attach', action='append', default=[])
    post.add_argument('--client-id')
    post.add_argument('--native-dispatch', action='store_true', help='Atomically lease direct-child native dispatch; not a dispatch receipt')
    post.add_argument('--lease-seconds', type=float, default=MAX_NATIVE_LEASE)
    release = commands.add_parser('release-native')
    release.add_argument('--event', required=True)
    release.add_argument('--target', required=True)
    release.add_argument('--sender', required=True)
    for command in ('retire', 'defer', 'resume-deferred'):
        reconcile = commands.add_parser(command)
        reconcile.add_argument('--event', required=True)
        reconcile.add_argument('--target', required=True, help='Stable recipient ID')
        reconcile.add_argument('--owner', required=True, help='Current root or direct parent ID/path')
        reconcile.add_argument('--confirm-no-inflight', action='store_true', required=True)
        if command != 'resume-deferred':
            reconcile.add_argument('--reason', required=True)
        if command == 'retire':
            reconcile.add_argument('--replace-with', help='Optional current member ID')
            reconcile.add_argument('--stopped-receipt', help='Workspace JSON receipt binding an original native stop to this event')
    backlog = commands.add_parser('backlog', help='Inspect a compact page of ready or explicitly deferred work')
    backlog.add_argument('--limit', type=int, default=8)
    backlog.add_argument('--notice', choices=('ready', 'deferred', 'stuck', 'all'))
    inbox = commands.add_parser('inbox')
    inbox.add_argument('--member')
    page = inbox.add_mutually_exclusive_group()
    page.add_argument('--event')
    page.add_argument('--after')
    page.add_argument('--before')
    inbox.add_argument('--limit', type=int, default=10)
    inbox.add_argument('--full', action='store_true')
    acknowledge = commands.add_parser('ack')
    acknowledge.add_argument('--event', required=True)
    acknowledge.add_argument('--target', required=True)
    acknowledge.add_argument('--status', required=True, choices=sorted(STATES))
    acknowledge.add_argument('--error', default='')
    args = parser.parse_args(argv)
    try:
        with open(args.roster_file, encoding='utf-8') as stream:
            roster = json.load(stream)
        members, aliases = roster_index(roster)
        bus = Bus(args.workspace, args.thread_id)
        if args.command == 'post':
            with open(args.text_file, encoding='utf-8') as stream:
                text = stream.read(MAX_TEXT + 1)
            event = bus.publish(args.sender, text, args.mention, args.attach, roster, args.client_id, args.native_dispatch, args.lease_seconds)
            result = {'event': event, 'submissionPath': event['submissionPath']}
        elif args.command == 'release-native':
            result = bus.release_native(args.event, args.target, args.sender, roster)
        elif args.command == 'retire':
            result = bus.retire(args.event, args.target, args.owner, args.reason,
                                args.confirm_no_inflight, roster, args.replace_with, args.stopped_receipt)
        elif args.command in ('defer', 'resume-deferred'):
            result = bus.defer_notice(args.event, args.target, args.owner, getattr(args, 'reason', None),
                                      args.confirm_no_inflight, roster, resume=args.command == 'resume-deferred')
        elif args.command == 'backlog':
            result = bus.backlog(args.limit, args.notice)
        elif args.command == 'inbox':
            member = args.member
            if member:
                matches = aliases.get(member.removeprefix('@'), set())
                if len(matches) != 1:
                    raise ValueError('unknown or ambiguous member')
                member = next(iter(matches))
            result = bus.inbox(member, args.event, args.after, args.before, args.limit, args.full)
        else:
            roster_members = roster_index(bus._read_json(bus._roster_file))[0] if bus._roster_file.exists() else members
            if args.target not in roster_members:
                raise ValueError('target is not a current member')
            result = bus.ack(args.event, args.target, args.status, args.error)
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
        return 0
    except (ValueError, OSError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False, separators=(',', ':')), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
