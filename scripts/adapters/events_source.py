#!/usr/bin/env python3
"""Host-neutral events.jsonl dashboard source (works with any model or agent host)."""
from bisect import bisect_left
import json
import os
from pathlib import Path
import sys

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1])
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from adapters.board_base import BaseBoard, BaseSession, UsageProvider, now, timestamp  # noqa: E402
from swarm_core import (  # noqa: E402
    POST_KINDS,
    STATUS_TEXT,
    UsageReadError,
    brief_task_index,
    extract_task_key,
    normalize_owner_path,
    plan_owners,
)


def counter_gain(previous, current):
    if previous is None:
        return 0
    return current - previous if current >= previous else current


class EventSession(BaseSession):
    """A member fed by the unified append-only event feed."""

    def __init__(self, meta, since):
        super().__init__(meta, since)
        self.prior_usage = {}
        self.usage_window = {}
        self.usage_increases = {}
        self.event_grade = None
        self.estimated_window = False
        self.estimated_prior = {}
        self.before_window = timestamp(meta['at']) < since

    def record_usage(self, row, stamp, in_window):
        incomplete, estimated = False, self.estimated_window
        for target, field in (
            ('inputTokens', 'input'),
            ('cachedInputTokens', 'cached'),
            ('outputTokens', 'output'),
            ('turns', 'turns'),
        ):
            value = row.get(field)
            if type(value) is int and value >= 0:
                if in_window:
                    samples = self.usage_window.setdefault(field, [])
                    entry = (stamp, self.offset, value)
                    position = bisect_left(samples, entry)
                    prior = samples[position - 1][2] if position else None
                    following = samples[position][2] if position < len(samples) else None
                    gain = self.usage_increases.get(field, 0) + counter_gain(prior, value)
                    if following is not None:
                        gain += counter_gain(value, following) - counter_gain(prior, following)
                    self.usage_increases[field] = gain
                    samples.insert(position, entry)
                    self.event_grade = 'responses' if row.get('source') == 'provider' else 'estimate'
                    self.estimated_window |= self.event_grade == 'estimate'
                elif stamp >= self.prior_usage.get(field, (float('-inf'), 0))[0]:
                    self.prior_usage[field] = (stamp, value)
                    self.estimated_prior[field] = row.get('source') != 'provider'
            samples = self.usage_window.get(field)
            if not samples:
                continue
            previous = self.prior_usage.get(field, (None, None if self.before_window else 0))[1]
            incomplete |= previous is None
            estimated |= self.estimated_prior.get(field, False)
            self.member[target] = self.usage_increases[field] + counter_gain(previous, samples[0][2])
        if self.event_grade:
            self.usage_source = (
                'incomplete' if incomplete else 'estimate' if estimated or self.estimated_window else 'responses'
            )


class EventBoard(BaseBoard):
    """Board whose members come from an append-only events.jsonl feed."""

    source_label = '宿主事件流'

    def __init__(
        self,
        events_file,
        thread_id,
        since=None,
        workspace=None,
        usage_provider=None,
        notes=(),
        event_run=None,
    ):
        super().__init__(Path(events_file).parent, thread_id, since, workspace)
        self.events_file = Path(events_file)
        self.event_offset = 0
        self.since = timestamp(since) if since else 0
        self.usage_provider = usage_provider
        self.host_state, self.notes = None, list(notes)
        self.requested_run = event_run
        self.event_run = event_run
        self.declarations = {}
        self.run_starts = {}
        self.run_ends = {}
        self.foreign_root = False
        self.file_id = None
        self.file_tail = b''
        self.seen_file_at = now()
        self.arrival_windows = []
        self.event_warnings = set()

    def update_bus_roster(self, roster):
        if self.bus.dashboard_dir != self.bus.root:
            self.bus.update_roster(roster, self.event_run, self.run_starts.get(self.event_run))
        else:
            self.bus.update_roster(roster)

    def startup_extra(self):
        return {'eventRun': self.event_run}

    def _ensure(self, ident, parent, row, at):
        session = self.sessions.get(ident)
        if session:
            return session
        parent_session = self.sessions.get(parent) if parent else None
        name = str(row.get('name') or ident)[:60]
        if not parent:
            path = '/root'
        else:
            path = str(row.get('path') or ((parent_session.meta['path'] if parent_session else '/root') + '/' + ident))[:200]
        meta = {
            'id': ident,
            'parent': parent or None,
            'path': path,
            'nickname': str(row.get('nickname') or '')[:40],
            'cwd': str(self.workspace or ''),
            'at': at,
            'file': self.events_file,
        }
        session = EventSession(meta, self.since)
        session.member['name'] = name if parent else 'root'
        self.sessions[ident] = session
        return session

    def _rows(self, stream, start, end):
        stream.seek(start)
        while stream.tell() < end:
            line = stream.readline(end - stream.tell())
            if not line or not line.endswith(b'\n'):
                break
            offset = stream.tell()
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError):
                row = None
            yield offset, row if isinstance(row, dict) else {}

    def _register(self, row):
        ident = row.get('id')
        if not isinstance(ident, str) or not ident:
            return False
        root, run = row.get('rootId'), row.get('runId')
        if any(value is not None and (not isinstance(value, str) or not value) for value in (root, run)):
            return False
        if root and root != self.thread_id:
            changed = not self.foreign_root
            self.foreign_root = True
            return changed
        changed = False
        if run and (root == self.thread_id or ident == self.thread_id or row.get('parent') == self.thread_id):
            at = timestamp(row.get('ts') or self.seen_file_at)
            self.run_ends[run] = max(at, self.run_ends.get(run, at))
            if run not in self.run_starts or at < self.run_starts[run]:
                self.run_starts[run] = at
                changed = True
        if row.get('type') != 'member':
            return changed
        parent = row.get('parent')
        if parent is not None and not isinstance(parent, str):
            return changed
        if not parent and ident != self.thread_id:
            if root:
                parent = root
            elif row.get('role') in ('worker', 'verifier', 'monitor') and not self.foreign_root:
                parent = self.thread_id
        key = (run, ident, parent or None)
        if key not in self.declarations:
            self.declarations[key] = row
            return True
        return changed

    def _select_tree(self):
        self.sessions.clear()
        self.event_warnings.clear()
        if not self.event_run and self.run_starts:
            managed = self.bus and self.bus.dashboard_dir != self.bus.root
            if managed:
                link = self.bus.dashboard_dir / 'event-run.json'
                with self.bus._lock():
                    self.requested_run = self.bus._read_object(link).get('runId') or next(iter(self.run_starts))
                    self.bus._atomic(link, {'runId': self.requested_run})
                self.event_run = self.requested_run
            else:
                cutoff = timestamp(self.explicit_since) if self.explicit_since else float('inf')
                started = [key for key, at in self.run_starts.items() if at <= cutoff]
                self.event_run = (
                    max(started, key=self.run_starts.get)
                    if started
                    else min(self.run_starts, key=self.run_starts.get)
                )
        declarations = {}
        parents = {}
        for (run, ident, parent), row in self.declarations.items():
            if run == self.event_run:
                parents.setdefault(ident, set()).add(parent)
                declarations.setdefault(ident, row)
        root_row = declarations.get(self.thread_id, {})
        self._ensure(self.thread_id, None, root_row, root_row.get('ts') or self.seen_file_at)
        self.sessions[self.thread_id].window_activity = False
        self.claimed = set(parents)
        self.legacy_orphans = (
            not self.event_run
            and self.thread_id == 'root'
            and not self.foreign_root
            and all(ident == self.thread_id or None not in options for ident, options in parents.items())
        )
        children = {}
        for ident, options in parents.items():
            if len(options) == 1:
                children.setdefault(next(iter(options)), []).append(ident)
            else:
                self.event_warnings.add('部分旧事件的成员 ID 对应多个父节点，未归入当前树；请显式标明 rootId 和 runId。')
        pending = [self.thread_id]
        while pending:
            parent = pending.pop()
            for ident in children.get(parent, []):
                if ident not in self.sessions:
                    row = declarations[ident]
                    self._ensure(ident, parent, row, row.get('ts') or self.seen_file_at).window_activity = False
                    pending.append(ident)

    def discover(self):
        try:
            stream = self.events_file.open('rb')
        except OSError:
            if self.file_id or not self.sessions:
                self._reset_file()
                self._select_tree()
            return
        with stream:
            stat = os.fstat(stream.fileno())
            identity = (stat.st_dev, stat.st_ino)
            stream.seek(max(0, self.event_offset - len(self.file_tail)))
            if (self.file_id != identity or stat.st_size < self.event_offset
                    or stream.read(len(self.file_tail)) != self.file_tail):
                self._reset_file()
            self.file_id = identity
            start, end = self.event_offset, self.event_offset
            changed = not self.sessions
            observed, needs_time = now(), False
            for end, row in self._rows(stream, start, stat.st_size):
                if row and not isinstance(row.get('ts'), str):
                    row['ts'], needs_time = observed, True
                if self._register(row):
                    changed = True
            if needs_time:
                self.arrival_windows.append((end, observed))
            if changed:
                self._select_tree()
                start = 0
            for offset, row in self._rows(stream, start, end):
                try:
                    if row and not isinstance(row.get('ts'), str):
                        row['ts'] = self.arrival_windows[bisect_left(self.arrival_windows, (offset,))][1]
                    self.apply_event(row, offset)
                except (ValueError, TypeError, KeyError, AttributeError):
                    continue
            self.event_offset = end
            stream.seek(max(0, end - 64))
            self.file_tail = stream.read(min(end, 64))

    def _reset_file(self):
        self.sessions.clear()
        self.declarations.clear()
        self.run_starts.clear()
        self.run_ends.clear()
        self.arrival_windows.clear()
        self.foreign_root = False
        self.file_id, self.file_tail, self.event_offset = None, b'', 0
        self.event_run = self.requested_run
        self.host_state = None

    def apply_event(self, row, offset):
        kind, ident = row.get('type'), row.get('id')
        if (not isinstance(ident, str) or not ident or kind not in ('member', 'message', 'status', 'usage')
                or row.get('rootId') not in (None, self.thread_id) or row.get('runId') != self.event_run):
            return
        at = row.get('ts') if isinstance(row.get('ts'), str) else self.seen_file_at
        stamp = timestamp(at)
        session = self.sessions.get(ident)
        if session is None:
            if ident in self.claimed or not (row.get('rootId') == self.thread_id or self.legacy_orphans):
                if ident not in self.claimed:
                    self.event_warnings.add('部分事件缺少当前根的成员归属，未计入；请登记父节点或显式标明 rootId。')
                return
            session = self._ensure(ident, self.thread_id, {'name': ident}, at)
        session.offset = offset
        in_window = stamp >= self.since
        if not in_window and not session.before_window:
            session.before_window = True
            if kind != 'usage' and session.usage_window:
                session.record_usage({}, stamp, False)
        if kind == 'usage':
            session.record_usage(row, stamp, in_window)
        if not in_window and kind != 'member':
            return
        session.window_activity |= in_window
        member = session.member
        if kind == 'member':
            for key, limit in (
                ('name', 60), ('nickname', 40), ('role', 20), ('model', 80),
                ('effort', 20), ('workspaceMode', 20), ('workspacePath', 500), ('fork', 80),
            ):
                if isinstance(row.get(key), str) and row[key]:
                    member[key] = row[key][:limit]
            if isinstance(row.get('brief'), str):
                member['brief'] = row['brief'][:500]
        elif kind == 'status' and row.get('status') in STATUS_TEXT:
            raw_status = row['status']
            if raw_status == 'killed':
                member['status'] = 'stopped'
                member['lifecycle'] = 'killed'
            else:
                member['status'] = raw_status
            member['currentTask'] = str(row.get('task') or STATUS_TEXT[raw_status])[:150]
            member['lastActiveAt'] = at
            session.post({'timestamp': at}, 'status', member['currentTask'])
        elif kind == 'message':
            targets = [str(item) for item in row['to']] if isinstance(row.get('to'), list) else []
            post_kind = row.get('kind') if row.get('kind') in POST_KINDS else 'message'
            session.post({'timestamp': at}, post_kind, str(row.get('text') or '')[:5000], targets)
            member['lastActiveAt'] = at

    def host_usage(self):
        usage = self.usage_provider
        if usage is None:
            return {'source': 'events', 'counts': {}, 'notes': sorted(self.event_warnings)} if self.event_warnings else None
        is_provider = isinstance(usage, UsageProvider)
        source_name = usage.source_name if is_provider else 'host'
        overlap_label = usage.overlap_label if is_provider else '宿主'
        read_errors = usage.read_errors if is_provider else (UsageReadError, OSError)
        since, until = self.since, None
        if self.event_run:
            start = self.run_starts.get(self.event_run)
            if start is None or any(
                other != self.event_run and other_start <= self.run_ends[self.event_run] and self.run_ends[other] >= start
                for other, other_start in self.run_starts.items()
            ):
                return {
                    'source': 'events',
                    'counts': {},
                    'notes': self.notes + sorted(self.event_warnings) + [
                        f'当前运行缺少可区分的 {overlap_label} 时间范围，使用该运行的用量事件。'
                    ],
                }
            since = max(since, start)
            next_start = min((at for at in self.run_starts.values() if at > start), default=None)
            until = int(next_start * 1000) if next_start is not None else None
        try:
            rows = usage.read(int(since * 1000), until)
        except read_errors:
            lagged = usage.unavailable_note if is_provider else UsageProvider.unavailable_note
            cached = self.host_state if getattr(self, 'host_window', None) == (since, until) else None
            return {**(cached or {'source': source_name, 'counts': {}}), 'notes': self.notes + [lagged]}
        aliases = {}
        for ident, session in self.sessions.items():
            for alias in (
                ident,
                session.member['name'],
                session.member['nickname'],
                session.meta['path'],
                session.meta['path'].rsplit('/', 1)[-1],
            ):
                if alias:
                    aliases.setdefault(str(alias).lower(), ident)
        plan_path = None
        if self.bus and self.bus.dashboard_dir != self.bus.root:
            reg = self.bus._read_object(self.bus.dashboard_dir / 'registration.json')
            plan_path = reg.get('planPath')
        owners = plan_owners(self.workspace, plan_path=plan_path)
        briefs = brief_task_index(self.workspace)
        parent_of = {row[0]: row[1] for row in rows}
        owner_of = {usage.session_id: self.thread_id}
        for session_id, parent, title, *_ in rows:
            key = usage.extract_task_key(title, briefs) if is_provider else extract_task_key(title, briefs)
            raw_owner = owners.get(key, '')
            member = aliases.get(key) or aliases.get(raw_owner.lower()) or aliases.get(normalize_owner_path(raw_owner).lower())
            if member:
                owner_of[session_id] = member
        declared = set(owner_of)
        for _ in range(17):
            for session_id, parent in parent_of.items():
                if session_id not in owner_of and parent in owner_of:
                    owner_of[session_id] = owner_of[parent]
        owner_of.update((session_id, self.thread_id) for session_id in parent_of if session_id not in owner_of)
        counts, helpers = {}, [0, 0, 0]
        for session_id, parent, title, calls, input_tokens, cached, output in rows:
            entry = counts.setdefault(owner_of[session_id], dict(inputTokens=0, cachedInputTokens=0, outputTokens=0, turns=0))
            entry['inputTokens'], entry['cachedInputTokens'], entry['outputTokens'], entry['turns'] = (
                entry['inputTokens'] + input_tokens,
                entry['cachedInputTokens'] + cached,
                entry['outputTokens'] + output,
                entry['turns'] + calls,
            )
            if calls and session_id not in declared and owner_of[session_id] == self.thread_id:
                helpers[0], helpers[1], helpers[2] = helpers[0] + 1, helpers[1] + calls, helpers[2] + input_tokens + output
        notes = list(self.notes) + sorted(self.event_warnings)
        if not rows and is_provider and usage.empty_note:
            notes.append(usage.empty_note)
        if helpers[0]:
            notes.append(f'协调者派生的 {helpers[0]} 个子会话未对应到成员（{helpers[1]} 次请求，{helpers[2]} token），用量已计入主控。')
        self.host_state = {
            'source': source_name,
            'notes': notes,
            'counts': {ident: value for ident, value in counts.items() if ident in self.sessions},
        }
        self.host_window = (since, until)
        return self.host_state


def events_start_window(args, workspace, thread):
    events = (workspace / (args.events_file or 'work/swarm/events.jsonl')).resolve()
    run = args.event_run
    event_starts = {}
    if events.is_file():
        probe = EventBoard(events, thread, args.since)
        with events.open('rb') as stream:
            for _, row in probe._rows(stream, 0, os.fstat(stream.fileno()).st_size):
                probe._register(row)
        event_starts = probe.run_starts
        if not run and event_starts:
            cutoff = timestamp(args.since) if args.since else float('inf')
            ordered = sorted(event_starts, key=event_starts.get)
            started = [r for r in ordered if event_starts[r] <= cutoff]
            run = started[-1] if started else ordered[0]
    options = ['--events-file', str(events), '--usage', args.usage]
    if run:
        options += ['--event-run', run]
    since = args.since or '1970-01-01T00:00:00+00:00'
    return since, events, run, options, event_starts
