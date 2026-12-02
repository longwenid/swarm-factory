#!/usr/bin/env python3
"""Host-agnostic board, session, delta, stage assignment, and usage-provider base abstractions."""
from collections import deque
from pathlib import Path
import hashlib
import json
import os
import sys
import threading
from datetime import datetime, timezone

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1])
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from swarm_bus import Bus  # noqa: E402
from swarm_core import (  # noqa: E402
    COUNTERS,
    UsageCoverage,
    annotation_hash,
    merge_response,
    now_iso,
    parse_timestamp,
    public_text,
    response_entry,
)


def now():
    return now_iso(z_suffix=False)


def timestamp(value):
    return parse_timestamp(value)


def make_bus(workspace, thread_id):
    return Bus(workspace, thread_id)


def assign_stages(members, annotations):
    """Use explicit public workflow metadata, never guess stages from task text."""
    raw_stages = annotations.get('stages', [])
    stages, by_id, assignments = [], {}, {}
    if isinstance(raw_stages, list):
        for raw in raw_stages[:200]:
            if not isinstance(raw, dict) or not isinstance(raw.get('id'), str):
                continue
            ident = raw['id'][:100].strip()
            if not ident or ident in by_id:
                continue
            title = raw.get('title') or raw.get('name') or ident
            stage = dict(id=ident, title=str(title)[:80], memberIds=[])
            stages.append(stage)
            by_id[ident] = stage
            if isinstance(raw.get('members'), list):
                for alias in raw['members']:
                    if isinstance(alias, str):
                        assignments.setdefault(alias, ident)
    briefs = annotations.get('members', {})
    if not isinstance(briefs, dict):
        briefs = {}
    for member in members:
        note = briefs.get(member['id'], briefs.get(member['path']))
        brief = note.get('brief') if isinstance(note, dict) else note
        if isinstance(brief, str):
            member['brief'] = brief[:500]
        member['employment'] = (
            'dismissed'
            if not member['isRoot'] and (
                member.get('lifecycle') == 'killed'
                or (isinstance(note, dict) and note.get('employment') == 'dismissed')
            )
            else 'employed'
        )
        if member['isRoot']:
            continue
        task_id = note.get('taskId') if isinstance(note, dict) else None
        if isinstance(task_id, str) and task_id.strip() and len(task_id.splitlines()) == 1:
            member['taskId'] = task_id.strip()
        role_label = note.get('roleLabel') if isinstance(note, dict) else None
        role_label = role_label.strip() if isinstance(role_label, str) else ''
        if 1 <= len(role_label) <= 40 and len(role_label.splitlines()) == 1:
            member['roleLabel'] = role_label
        explicit = note.get('stageId') if isinstance(note, dict) else None
        ident = (
            explicit
            if isinstance(explicit, str) and explicit in by_id
            else assignments.get(member['id'], assignments.get(member['path']))
        )
        if member['employment'] == 'dismissed':
            member['stageId'] = ident or '__unassigned__'
            member['stageTitle'] = by_id[ident]['title'] if ident in by_id else '待分配环节'
            continue
        if ident is None:
            ident = '__unassigned__'
            if ident not in by_id:
                stage = dict(id=ident, title='待分配环节', memberIds=[])
                by_id[ident] = stage
                stages.append(stage)
        member['stageId'] = ident
        member['stageTitle'] = by_id[ident]['title']
        if member['employment'] == 'employed':
            by_id[ident]['memberIds'].append(member['id'])
    return stages


def make_delta(old, new, base, revision):
    """Differences between two board snapshots; clients apply them on top of revision `base`."""
    bulky = ('members', 'posts', 'edges')
    delta = {
        'base': base,
        'revision': revision,
        'set': {key: value for key, value in new.items() if key not in bulky and old.get(key) != value},
        'unset': [key for key in old if key not in new and key not in bulky],
    }
    old_members = {member['id']: member for member in old.get('members', [])}
    delta['members'] = {
        'upsert': [member for member in new.get('members', []) if old_members.get(member['id']) != member],
        'order': [member['id'] for member in new.get('members', [])],
    }
    old_posts, new_posts = old.get('posts', []), new.get('posts', [])
    ids = {post['id']: index for index, post in enumerate(old_posts)}
    drop = ids.get(new_posts[0]['id']) if new_posts else None
    if new_posts and drop is not None and new_posts[:len(old_posts) - drop] == old_posts[drop:]:
        delta['posts'] = {'drop': drop, 'add': new_posts[len(old_posts) - drop:]}
    elif not new_posts and not old_posts:
        delta['posts'] = {'drop': 0, 'add': []}
    else:
        delta['posts'] = {'full': new_posts}
    if old.get('edges') != new.get('edges'):
        delta['edges'] = new.get('edges', [])
    return delta


class UsageProvider:
    """Abstract host-supplied usage counter interface for event-fed boards."""

    source_name = 'host'
    overlap_label = '宿主'
    read_errors = (OSError,)
    unavailable_note = '宿主机用量记录暂时读不到，所示用量可能滞后。'
    empty_note = None

    def check(self):
        return 'ok'

    def read(self, since_ms, until_ms=None):
        return []

    def extract_task_key(self, title, brief_map=None):
        return ''


class BaseSession:
    """Generic runtime member session shared across host sources."""

    def __init__(self, meta, since):
        self.meta, self.since, self.offset = meta, since, 0
        role = 'coordinator' if not meta['parent'] else (
            'verifier' if any(tok in meta['path'] for tok in ('verif', 'review')) else 'worker'
        )
        self.member = dict(
            id=meta['id'],
            name=meta['path'].split('/')[-1],
            nickname=meta.get('nickname', ''),
            role=role,
            model='',
            effort='',
            status='waiting',
            currentTask='等待运行记录',
            startedAt=meta['at'],
            lastActiveAt=meta['at'],
            inputTokens=0,
            cachedInputTokens=0,
            outputTokens=0,
            turns=0,
            brief='',
            isRoot=not bool(meta['parent']),
            parentId=meta['parent'],
        )
        self.posts, self.pending = [], {}
        self.dialogue = deque(maxlen=500)
        self.baseline = dict.fromkeys(COUNTERS, 0)
        self.latest = None
        self.responses = {}
        self.coverage = UsageCoverage()
        self.has_authority = False
        self.usage_error = False
        self.usage_revision = 0
        self.window_activity = timestamp(meta['at']) >= since

    def record_dialogue(self, post, text, speaker='member'):
        limit = 32000
        text = public_text(text)
        self.dialogue.append({**post, 'speaker': speaker, 'text': text[:limit], 'truncated': len(text) > limit})
        self.member['conversationRevision'] = self.offset

    def post(self, row, kind, text, targets=(), encrypted=False):
        post = dict(
            id=f"{self.meta['id']}:{self.offset}:{len(self.posts)}",
            at=row.get('timestamp', ''),
            **{'from': self.meta['id']},
            to=list(targets),
            kind=kind,
            text=public_text(text)[:5000],
            encrypted=encrypted,
        )
        self.posts.append(post)
        self.posts = self.posts[-500:]
        if kind in ('message', 'assignment', 'result'):
            self.record_dialogue(post, '' if encrypted else text)

    def read(self):
        pass


class BaseBoard:
    """Host-agnostic read-only dashboard snapshot builder and watcher."""

    source_label = '宿主数据流'

    def __init__(self, source_dir, thread_id, since=None, workspace=None):
        self.sessions_dir, self.thread_id, self.workspace = Path(source_dir), thread_id, workspace
        self.since = timestamp(since) if since else 0
        self.explicit_since = since
        self.known, self.sessions, self.dir_mtimes = {}, {}, {}
        self.condition, self.closed = threading.Condition(), threading.Event()
        self.refresh_lock = threading.RLock()
        self.bus = make_bus(workspace, thread_id) if workspace else None
        self.usage_key = None
        self.usage_counts = {}
        self.revision, self.digest, self.state = 0, '', {}
        self.state_json = '{}'
        self.delta_json = None

    def brief_state(self):
        """Compact snapshot for coordinators: no posts, edges or per-member usage detail."""
        with self.condition:
            state = self.state
        keys = (
            'id', 'name', 'nickname', 'roleLabel', 'path', 'status', 'employment',
            'stageId', 'stageTitle', 'taskId', 'isRoot', 'parentId',
        )
        shared = state.get('sharedBoard') or {}
        return {
            'version': state.get('version'),
            'runId': state.get('runId'),
            'since': state.get('since'),
            'updatedAt': state.get('updatedAt'),
            'members': [{key: member.get(key) for key in keys} for member in state.get('members', [])],
            'stages': state.get('stages', []),
            'totals': state.get('totals', {}),
            'sharedBoard': {
                'enabled': shared.get('enabled'),
                'pending': shared.get('pending'),
                'membersFile': shared.get('membersFile'),
                'bridge': (shared.get('bridge') or {}).get('status'),
            },
            'warnings': state.get('warnings', []),
            **({'startup': state['startup']} if 'startup' in state else {}),
        }

    def resolve_post(self, item, aliases):
        post = dict(item)
        session = self.sessions.get(post['from'])
        path = session.meta['path'] if session else ''
        post['to'] = [aliases.get(target, aliases.get(f'{path}/{target}', target)) for target in item['to']]
        return post

    def conversation_page(self, member_id, before=None, limit=40):
        """Only public turns and directed handoffs in the current dashboard window."""
        with self.refresh_lock:
            active = {m['id'] for m in self.state.get('members', [])}
            if member_id not in active:
                raise KeyError(member_id)
            aliases = {self.sessions[i].meta['path']: i for i in active}
            aliases.update({i: i for i in active})
            rows = []
            for ident in active:
                for item in self.sessions[ident].dialogue:
                    row = self.resolve_post(item, aliases)
                    if ident == member_id or member_id in row['to']:
                        rows.append(row)
            shared_items = (
                self.bus.events(limit=200)
                if self.bus
                else [item for item in self.state.get('posts', []) if item.get('kind') == 'submission']
            )
            for item in shared_items:
                if item.get('kind') != 'submission' or timestamp(item['at']) < self.since:
                    continue
                recipients = list(dict.fromkeys([*item['to'], *item.get('delivery', {})]))
                if item['from'] == member_id or member_id in recipients:
                    row = {k: item[k] for k in ('id', 'at', 'from', 'kind', 'text')}
                    rows.append({**row, 'to': recipients})
            rows.sort(key=lambda row: (timestamp(row['at']), row['id']), reverse=True)
            start = next((n + 1 for n, row in enumerate(rows) if row['id'] == before), len(rows)) if before else 0
            page = rows[start:start + limit]
            return {
                'member': member_id,
                'messages': page,
                'next': page[-1]['id'] if page and start + len(page) < len(rows) else None,
            }

    def discover(self):
        pass

    def refresh(self):
        with self.refresh_lock:
            self._refresh()

    def authoritative_counts(self):
        key = tuple(
            (ident, id(s.responses), s.usage_revision, s.member['turns'], s.usage_error)
            for ident, s in self.sessions.items()
        )
        if key == self.usage_key:
            return self.usage_counts
        responses, owners, counts = {}, {}, {}
        self.incomplete_members = set()
        for ident, session in sorted(self.sessions.items()):
            coverage = session.coverage.status(session.responses)
            if session.usage_error or (session.has_authority and coverage in ('partial', 'snapshot_only')):
                self.incomplete_members.add(ident)
            for rid, entry in session.responses.items():
                try:
                    if merge_response(responses, rid, entry):
                        owners[rid] = ident
                except ValueError:
                    self.incomplete_members.update((ident, owners[rid]))
        for rid, (values, _) in responses.items():
            member = counts.setdefault(owners[rid], dict(inputTokens=0, cachedInputTokens=0, outputTokens=0, turns=0))
            member['inputTokens'] += values['input']
            member['cachedInputTokens'] += values['cache']
            member['outputTokens'] += values['output']
            member['turns'] += 1
        self.usage_key, self.usage_counts = key, counts
        return counts

    def annotations(self):
        return self.bus.read_dashboard_members() if self.bus else {}

    def host_usage(self):
        return None

    def update_bus_roster(self, roster):
        self.bus.update_roster(roster)

    def startup_extra(self):
        return {}

    def _refresh(self):
        self.discover()
        for session in self.sessions.values():
            session.read()
        annotations = self.annotations()
        members = []
        host = self.host_usage()
        active = {self.thread_id}
        for ident, session in self.sessions.items():
            if session.window_activity or (host and any(host['counts'].get(ident, {}).values())):
                while ident in self.sessions and ident not in active:
                    active.add(ident)
                    ident = self.sessions[ident].meta['parent']
        counts = self.authoritative_counts()
        for ident in active:
            session = self.sessions[ident]
            member = dict(session.member)
            if session.has_authority:
                member.update(counts.get(ident, dict(inputTokens=0, cachedInputTokens=0, outputTokens=0, turns=0)))
            member['usageSource'] = (
                'incomplete'
                if ident in self.incomplete_members
                else 'responses'
                if session.has_authority
                else 'estimate'
                if member['turns']
                else 'no_activity'
            )
            member['path'] = session.meta['path']
            if getattr(session, 'usage_source', None):
                member['usageSource'] = session.usage_source
            if host and ident in host['counts']:
                member.update(host['counts'][ident])
                member['usageSource'] = 'responses'
            members.append(member)
        members.sort(key=lambda member: (not member['isRoot'], member['startedAt'], member['name']))
        stages = assign_stages(members, annotations)
        for member in members:
            for field in ('currentTask', 'brief'):
                member[field] = public_text(member[field])
        aliases = {session.meta['path']: session.meta['id'] for session in self.sessions.values()}
        aliases.update({member['id']: member['id'] for member in members})
        posts = []
        for session in self.sessions.values():
            for item in session.posts:
                posts.append(self.resolve_post(item, aliases))
        shared_events = self.bus.events(limit=200) if self.bus else []
        posts.extend({**item, 'text': public_text(item['text'])} for item in shared_events)
        posts.sort(key=lambda post: (timestamp(post['at']), post['id']))
        if len(posts) > 500:
            non_tools = [post for post in posts if post.get('kind') != 'tool'][-350:]
            tools = [post for post in posts if post.get('kind') == 'tool'][-(500 - len(non_tools)):]
            posts = sorted(non_tools + tools, key=lambda post: (timestamp(post['at']), post['id']))
        edges = {}
        for post in posts:
            for target in post['to']:
                if target not in self.sessions or target == post['from']:
                    continue
                key = (post['from'], target, post['kind'])
                edges[key] = edges.get(key, 0) + 1
        for member in members:
            if member['parentId'] in self.sessions and not any(
                a == member['parentId'] and b == member['id'] for a, b, _ in edges
            ):
                edges[(member['parentId'], member['id'], 'assignment')] = 1
        totals = {
            key: sum(member[key] for member in members)
            for key in ('inputTokens', 'cachedInputTokens', 'outputTokens', 'turns')
        }
        totals['usageEstimated'] = any(m['usageSource'] in ('estimate', 'incomplete') for m in members)
        totals.update(
            totalTokens=totals['inputTokens'] + totals['outputTokens'],
            active=sum(member['status'] == 'working' for member in members),
            waiting=sum(member['status'] == 'waiting' for member in members),
            completed=sum(member['status'] == 'completed' for member in members),
            members=len(members),
        )
        totals.update(
            employed=sum(member['employment'] == 'employed' for member in members),
            dismissed=sum(member['employment'] == 'dismissed' for member in members),
        )
        bridge = {'status': 'offline', 'mode': 'host-cell', 'message': '唤醒桥离线；提及保存在队列，尚未派发。'}
        if self.bus:
            roster = [
                {key: member.get(key) for key in ('id', 'name', 'nickname', 'path', 'parentId')}
                for member in members
                if member['employment'] == 'employed'
            ]
            self.update_bus_roster(roster)
            heartbeat = self.bus.bridge_heartbeat()
            if heartbeat:
                bridge = {**heartbeat, 'message': '会话唤醒桥在线；提及将提交给协调者进行原生派发。'}
        state = dict(
            version=1,
            title='Swarm',
            runId=self.thread_id,
            workspace=Path(self.workspace or '').name or '本地工作区',
            since=datetime.fromtimestamp(self.since, timezone.utc).isoformat(),
            source=self.source_label,
            readOnly=not bool(self.bus),
            members=members,
            stages=stages,
            posts=posts[-500:],
            edges=[dict(source=a, target=b, count=count, kind=kind) for (a, b, kind), count in edges.items()],
            totals=totals,
            sharedBoard={
                'enabled': bool(self.bus),
                'bridge': bridge,
                'pending': len(self.bus.pending_wakes(include_text=False)) if self.bus else 0,
                'root': str(self.bus.root) if self.bus else None,
                'membersFile': str(self.bus.dashboard_members_file) if self.bus else None,
            },
            warnings=['原生加密消息仅显示元数据；共享板消息及交接文件对本团队可见。'],
        )
        if self.bus and self.bus.dashboard_dir != self.bus.root:
            state['startup'] = {
                'scope': self.bus.dashboard_dir.name,
                'pid': os.getpid(),
                'annotations': annotation_hash(annotations),
                **self.startup_extra(),
            }
        if host:
            state['usageSource'], state['warnings'] = host['source'], state['warnings'] + host['notes']
        if totals['usageEstimated']:
            state['warnings'].append('部分成员只有快照或响应记录不完整，所示用量含估算或缺项。')
        digest = hashlib.sha256(json.dumps(state, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        if digest != self.digest:
            state['updatedAt'] = now()
            with self.condition:
                previous = self.state
                self.revision += 1
                self.state, self.digest = state, digest
                self.state_json = json.dumps({**state, 'revision': self.revision}, ensure_ascii=False)
                self.delta_json = None
                if previous and self.revision > 1:
                    candidate = json.dumps(
                        make_delta(previous, state, self.revision - 1, self.revision),
                        ensure_ascii=False,
                    )
                    if len(candidate) < 0.8 * len(self.state_json):
                        self.delta_json = candidate
                self.condition.notify_all()

    def watch(self):
        while not self.closed.wait(1.5):
            try:
                self.refresh()
            except (OSError, ValueError):
                pass
