#!/usr/bin/env python3
"""Loopback Swarm dashboard: read-only telemetry plus an isolated handoff board."""
import argparse
import importlib.util
import hashlib
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from bisect import bisect_left
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

ASSET = Path(__file__).resolve().parents[1] / 'assets' / 'board.html'
UI_VERSION = re.compile(rb'<meta\s+name="application-version"\s+content="([0-9]+\.[0-9]+\.[0-9]+)"')
COUNTERS = ('input_tokens', 'cached_input_tokens', 'output_tokens', 'total_tokens')
ZCODE_DB = Path.home() / '.zcode' / 'cli' / 'db' / 'db.sqlite'
# `swarm_plan.py brief` puts "任务 <task id>（<role>）：" first (or after "工作目录：..."), and ZCode titles a subagent by its first input.
TASK_TITLE = re.compile(r'(?:^|\n)\s*任务\s+([^\s（(]+)\s*[（(]')
BRIEF_REF = re.compile(r'\b(brief-[0-9a-f]{24}\.md)\b')
TASK_FLAG = re.compile(r'--task\s+([^\s\'"]+)')


def sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


accounting = sibling('swarm_batch')
bus_module = sibling('swarm_bus')
Bus = bus_module.Bus


def make_bus(workspace, thread_id):
    return Bus(workspace, thread_id)


def now():
    return datetime.now(timezone.utc).isoformat()


def timestamp(value):
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError, AttributeError):
        return 0


def metadata(path):
    try:
        with path.open(encoding='utf-8') as stream:
            row = json.loads(stream.readline())
        if not isinstance(row, dict) or row.get('type') != 'session_meta':
            return None
        meta = row['payload']
        if not isinstance(meta, dict) or not isinstance(meta.get('id'), str):
            return None
        source = meta.get('source')
        subagent = source.get('subagent') if isinstance(source, dict) else None
        spawn = subagent.get('thread_spawn') if isinstance(subagent, dict) else None
        if subagent is not None and not isinstance(spawn, dict) and not meta.get('parent_thread_id'):
            return None
        spawn = spawn if isinstance(spawn, dict) else {}
        return {'id': meta.get('id'), 'parent': meta.get('parent_thread_id') or spawn.get('parent_thread_id'),
                'path': meta.get('agent_path') or spawn.get('agent_path') or '/root',
                'nickname': meta.get('agent_nickname') or spawn.get('agent_nickname') or '',
                'cwd': meta.get('cwd'), 'at': row.get('timestamp', meta.get('timestamp', '')), 'file': path}
    except (OSError, ValueError, KeyError):
        return None


# Redact recognizable credentials consistently in public message and task text.
AUTH_HEADER = re.compile(r"""(?i)(\bauthorization\b["']?\s*[:=]\s*["']?(?:bearer|basic)\s+)[A-Za-z0-9._~+/=-]+""")
CREDENTIAL_FIELD = re.compile(
    r"""(?ix)(\b(?:api[-_]?key|access[-_]?token|refresh[-_]?token|client[-_]?secret|password)\b["']?\s*[:=]\s*)"""
    r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s,;}&]+)""")
PRIVATE_KEY = re.compile(r'-----BEGIN ([A-Z0-9 ]*PRIVATE KEY)-----.*?(?:-----END \1-----|\Z)', re.S)


def public_text(value):
    value = PRIVATE_KEY.sub('[已遮盖]', value)
    value = AUTH_HEADER.sub(r'\1[已遮盖]', value)
    return CREDENTIAL_FIELD.sub(r'\1[已遮盖]', value)


def visible_text(content, role='assistant'):
    """Never inspect reasoning, developer context or encrypted content."""
    if not isinstance(content, list):
        return ''
    parts = []
    for item in content:
        if not isinstance(item, dict) or item.get('type') not in ('output_text', 'input_text'):
            continue
        value = item.get('text')
        if not isinstance(value, str):
            continue
        if role == 'user' and re.match(r'^\s*<(?:environment_context|skill|subagent_notification|permissions.instructions|send_user_message_question_reply|system.reminder|app.context)\b', value, re.I):
            continue
        parts.append(value)
    return '\n'.join(parts)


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
            if not member['isRoot'] and (member.get('lifecycle') == 'killed' or (isinstance(note, dict) and note.get('employment') == 'dismissed'))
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
        ident = explicit if isinstance(explicit, str) and explicit in by_id else assignments.get(member['id'], assignments.get(member['path']))
        if member['employment'] == 'dismissed':
            member['stageId'] = ident or '__unassigned__'
            member['stageTitle'] = by_id[ident]['title'] if ident in by_id else '待分配环节'
            continue
        if ident is None:
            # A visible holding stage makes missing ownership explicit, without fabricated phases.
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


class Session:
    def __init__(self, meta, since):
        self.meta, self.since, self.offset = meta, since, 0
        role = 'coordinator' if not meta['parent'] else ('verifier' if re.search('verif|review', meta['path']) else 'worker')
        self.member = dict(id=meta['id'], name=meta['path'].split('/')[-1], nickname=meta.get('nickname', ''), role=role,
                           model='', effort='', status='waiting', currentTask='等待运行记录',
                           startedAt=meta['at'], lastActiveAt=meta['at'], inputTokens=0,
                           cachedInputTokens=0, outputTokens=0, turns=0, brief='',
                           isRoot=not bool(meta['parent']), parentId=meta['parent'])
        self.posts, self.pending = [], {}
        self.dialogue = deque(maxlen=500)
        self.baseline = dict.fromkeys(COUNTERS, 0)
        self.latest = None
        self.responses = {}
        self.coverage = accounting.UsageCoverage()
        self.has_authority = False
        self.usage_error = False
        self.usage_revision = 0
        self.window_activity = timestamp(meta['at']) >= since

    def record_dialogue(self, post, text, speaker='member'):
        limit = 32000
        text = public_text(text)
        self.dialogue.append({**post, 'speaker': speaker, 'text': text[:limit],
                              'truncated': len(text) > limit})
        self.member['conversationRevision'] = self.offset

    def post(self, row, kind, text, targets=(), encrypted=False):
        post = dict(id=f"{self.meta['id']}:{self.offset}:{len(self.posts)}", at=row.get('timestamp', ''),
                    **{'from': self.meta['id']}, to=list(targets), kind=kind,
                    text=public_text(text)[:5000], encrypted=encrypted)
        self.posts.append(post)
        self.posts = self.posts[-500:]
        if kind in ('message', 'assignment', 'result'):
            self.record_dialogue(post, '' if encrypted else text)

    def read(self):
        try:
            if self.meta['file'].stat().st_size < self.offset:
                self.__init__(self.meta, self.since)
            with self.meta['file'].open('rb') as stream:
                stream.seek(self.offset)
                while True:
                    line = stream.readline()
                    if not line or not line.endswith(b'\n'):
                        break
                    self.offset = stream.tell()
                    try:
                        self.consume(json.loads(line))
                    except (ValueError, TypeError, KeyError):
                        continue
        except OSError:
            pass

    def consume(self, row):
        payload = row.get('payload', {})
        if not isinstance(payload, dict):
            return
        outer, kind = row.get('type'), payload.get('type')
        in_scope = timestamp(row.get('timestamp', '')) >= self.since
        if outer == 'token_usage_record':
            if payload.get('thread_id', self.meta['id']) != self.meta['id']:
                return
            self.has_authority = True
            if not in_scope:
                self.coverage.before = self.coverage.signature(payload.get('usage') or payload.get('last_token_usage'))
            if in_scope:
                self.window_activity = True
                try:
                    if accounting.merge_response(self.responses, *accounting.response_entry(payload)):
                        self.usage_revision += 1
                except ValueError:
                    self.usage_error = True
            return
        if outer == 'event_msg' and kind == 'token_count':
            info = payload.get('info') or {}
            if not isinstance(info, dict):
                return
            self.coverage.snapshot(info, in_scope)
            total = info.get('total_token_usage')
            if not isinstance(total, dict):
                return
            total = {key: int(total.get(key, 0)) for key in COUNTERS}
            if not in_scope:
                self.baseline = total
            elif total != self.latest:
                self.window_activity = True
                self.member['turns'] += 1
                for target, source in [('inputTokens', 'input_tokens'), ('cachedInputTokens', 'cached_input_tokens'), ('outputTokens', 'output_tokens')]:
                    self.member[target] = max(0, total[source] - self.baseline[source])
            self.latest = total
            return
        if outer == 'turn_context':
            self.member['model'] = str(payload.get('model', ''))
            self.member['effort'] = str(payload.get('effort', ''))
            return
        if not in_scope:
            return
        if outer in ('event_msg', 'response_item'):
            self.window_activity = True
        if outer == 'event_msg' and kind in ('task_started', 'task_complete', 'turn_aborted', 'task_aborted', 'error'):
            states = {'task_started': ('working', '正在处理任务'), 'task_complete': ('completed', '当前任务已完成'),
                      'turn_aborted': ('stopped', '执行已中止'), 'task_aborted': ('stopped', '执行已中止'),
                      'error': ('error', '运行记录报告错误')}
            self.member['status'], self.member['currentTask'] = states[kind]
            self.member['lastActiveAt'] = row['timestamp']
            self.post(row, 'status', self.member['currentTask'])
        elif outer == 'response_item' and kind in ('function_call', 'custom_tool_call'):
            name = str(payload.get('name') or 'tool').rsplit('.', 1)[-1]
            try:
                args = json.loads(payload.get('arguments', '{}'))
            except (ValueError, TypeError):
                args = {}
            if not isinstance(args, dict):
                args = {}
            self.pending[payload.get('call_id')] = name
            labels = {'spawn_agent': '分派并行任务', 'send_message': '发送成员消息', 'followup_task': '交接后续任务',
                      'wait_agent': '等待成员结果', 'list_agents': '核对成员状态', 'exec': '执行检查或更新产物',
                      'exec_command': '执行检查或更新产物'}
            text, targets, encrypted = labels.get(name, '运行工具：' + str(name)), [], False
            if name == 'spawn_agent' and args.get('task_name'):
                targets = [self.meta['path'] + '/' + str(args['task_name'])]
                message = args.get('message')
                encrypted = isinstance(message, str) and message.startswith('gAAAAA')
                text = (text + ' · ' + str(args['task_name'])) if encrypted or not isinstance(message, str) else message
            elif name in ('send_message', 'followup_task'):
                target = str(args.get('target', ''))
                targets = [target] if target else []
                message = args.get('message', '')
                encrypted = isinstance(message, str) and message.startswith('gAAAAA')
                text = (text + ' · 正文未向本地看板开放') if encrypted else str(message or text)
            self.member['status'] = 'waiting' if name == 'wait_agent' else 'working'
            self.member['currentTask'] = public_text(text)[:150]
            self.member['lastActiveAt'] = row['timestamp']
            self.post(row, 'assignment' if name == 'spawn_agent' else ('message' if name in ('send_message', 'followup_task') else 'tool'), text, targets, encrypted)
        elif outer == 'response_item' and kind in ('function_call_output', 'custom_tool_call_output'):
            if payload.get('call_id') in self.pending:
                del self.pending[payload['call_id']]
                self.member['status'] = 'working'
        elif outer == 'response_item' and kind == 'message' and payload.get('role') == 'user':
            text = visible_text(payload.get('content'), 'user')
            if text:
                self.record_dialogue({'id': f"{self.meta['id']}:{self.offset}:user", 'at': row['timestamp'],
                                      'from': 'human', 'to': [self.meta['id']], 'kind': 'message'}, text, 'user')
        elif outer == 'response_item' and kind == 'message' and payload.get('role') == 'assistant':
            if payload.get('phase') not in (None, 'commentary', 'final', 'final_answer'):
                return
            text = visible_text(payload.get('content'))
            if text:
                self.post(row, 'result' if payload.get('phase') == 'final_answer' or payload.get('phase') == 'final' else 'message', text)
                self.member['lastActiveAt'] = row['timestamp']


def make_delta(old, new, base, revision):
    """Differences between two board snapshots; clients apply them on top of revision `base`."""
    bulky = ('members', 'posts', 'edges')
    delta = {'base': base, 'revision': revision,
             'set': {key: value for key, value in new.items() if key not in bulky and old.get(key) != value},
             'unset': [key for key in old if key not in new and key not in bulky]}
    old_members = {member['id']: member for member in old.get('members', [])}
    delta['members'] = {'upsert': [member for member in new.get('members', []) if old_members.get(member['id']) != member],
                        'order': [member['id'] for member in new.get('members', [])]}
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


class Board:
    source_label = 'Codex 本地运行记录'

    def __init__(self, sessions_dir, thread_id, since=None, workspace=None):
        self.sessions_dir, self.thread_id, self.workspace = Path(sessions_dir), thread_id, workspace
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
        keys = ('id', 'name', 'nickname', 'roleLabel', 'path', 'status', 'employment', 'stageId', 'stageTitle',
                'taskId', 'isRoot', 'parentId')
        shared = state.get('sharedBoard') or {}
        return {'version': state.get('version'), 'runId': state.get('runId'), 'since': state.get('since'), 'updatedAt': state.get('updatedAt'),
                'members': [{key: member.get(key) for key in keys} for member in state.get('members', [])],
                'stages': state.get('stages', []), 'totals': state.get('totals', {}),
                'sharedBoard': {'enabled': shared.get('enabled'), 'pending': shared.get('pending'), 'membersFile': shared.get('membersFile'),
                                'bridge': (shared.get('bridge') or {}).get('status')},
                'warnings': state.get('warnings', []),
                **({'startup': state['startup']} if 'startup' in state else {})}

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
            shared_items = self.bus.events(limit=200) if self.bus else [
                item for item in self.state.get('posts', []) if item.get('kind') == 'submission'
            ]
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
            return {'member': member_id, 'messages': page,
                    'next': page[-1]['id'] if page and start + len(page) < len(rows) else None}

    def discover(self):
        for folder in self.sessions_dir.glob('*/*/*'):
            if not folder.is_dir():
                continue
            try:
                mtime = (folder.stat().st_mtime_ns, len(os.listdir(folder)))
            except OSError:
                continue
            if self.dir_mtimes.get(folder) == mtime:
                continue
            self.dir_mtimes[folder] = mtime
            for path in folder.glob('*.jsonl'):
                if path not in self.known:
                    meta = metadata(path)
                    if meta:
                        self.known[path] = meta
        by_id = {meta['id']: meta for meta in self.known.values()}
        root = by_id.get(self.thread_id)
        if not root:
            raise ValueError('找不到指定 Codex chat 的本地运行记录')
        if not self.explicit_since and not self.sessions:
            latest = root['at']
            with root['file'].open(encoding='utf-8') as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if event.get('type') == 'event_msg' and event.get('payload', {}).get('type') == 'task_started':
                        latest = event['timestamp']
            self.since = timestamp(latest)
        included = {self.thread_id}
        while True:
            found = {meta['id'] for meta in by_id.values() if meta['parent'] in included}
            if found <= included:
                break
            included.update(found)
        for member_id in included:
            if member_id not in self.sessions:
                self.sessions[member_id] = Session(by_id[member_id], self.since)

    def refresh(self):
        with self.refresh_lock:
            self._refresh()

    def authoritative_counts(self):
        # Log truncation replaces the response dictionary even when its length is unchanged.
        key = tuple((ident, id(s.responses), s.usage_revision, s.member['turns'], s.usage_error)
                    for ident, s in self.sessions.items())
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
                    if accounting.merge_response(responses, rid, entry):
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
        """Counters the host recorded itself, keyed by member id; None when the source has none."""
        return None

    def _refresh(self):
        self.discover()
        for session in self.sessions.values():
            session.read()
        # Optional coordinator-written, bounded public briefs; never infer encrypted task text.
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
            member['usageSource'] = ('incomplete' if ident in self.incomplete_members else 'responses' if session.has_authority
                                     else 'estimate' if member['turns'] else 'no_activity')
            member['path'] = session.meta['path']
            if getattr(session, 'usage_source', None):
                member['usageSource'] = session.usage_source
            if host and ident in host['counts']:
                # What the host recorded is authoritative and replaces any estimate from usage events.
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
        # Session ancestry is authoritative even when the spawn message is encrypted/unavailable.
        for member in members:
            if member['parentId'] in self.sessions and not any(a == member['parentId'] and b == member['id'] for a, b, _ in edges):
                edges[(member['parentId'], member['id'], 'assignment')] = 1
        totals = {key: sum(member[key] for member in members) for key in ('inputTokens', 'cachedInputTokens', 'outputTokens', 'turns')}
        totals['usageEstimated'] = any(m['usageSource'] in ('estimate', 'incomplete') for m in members)
        totals.update(totalTokens=totals['inputTokens'] + totals['outputTokens'],
                      active=sum(member['status'] == 'working' for member in members),
                      waiting=sum(member['status'] == 'waiting' for member in members),
                      completed=sum(member['status'] == 'completed' for member in members), members=len(members))
        totals.update(employed=sum(member['employment'] == 'employed' for member in members),
                      dismissed=sum(member['employment'] == 'dismissed' for member in members))
        bridge = {'status': 'offline', 'mode': 'host-cell', 'message': '唤醒桥离线；提及保存在队列，尚未派发。'}
        if self.bus:
            roster = [{key: member.get(key) for key in ('id', 'name', 'nickname', 'path', 'parentId')} for member in members if member['employment'] == 'employed']
            if self.bus.dashboard_dir != self.bus.root and isinstance(self, EventBoard):
                self.bus.update_roster(roster, self.event_run, self.run_starts.get(self.event_run))
            else:
                self.bus.update_roster(roster)
            heartbeat = self.bus.bridge_heartbeat()
            if heartbeat:
                bridge = {**heartbeat, 'message': '会话唤醒桥在线；提及将提交给协调者进行原生派发。'}
        state = dict(version=1, title='Swarm', runId=self.thread_id, workspace=Path(self.workspace or '').name or '本地工作区',
                     since=datetime.fromtimestamp(self.since, timezone.utc).isoformat(), source=self.source_label, readOnly=not bool(self.bus),
                     members=members, stages=stages, posts=posts[-500:], edges=[dict(source=a, target=b, count=count, kind=kind) for (a, b, kind), count in edges.items()],
                     totals=totals, sharedBoard={'enabled': bool(self.bus), 'bridge': bridge, 'pending': len(self.bus.pending_wakes(include_text=False)) if self.bus else 0,
                                               'root': str(self.bus.root) if self.bus else None,
                                               'membersFile': str(self.bus.dashboard_members_file) if self.bus else None},
                     warnings=['原生加密消息仅显示元数据；共享板消息及交接文件对本团队可见。'])
        if self.bus and self.bus.dashboard_dir != self.bus.root:
            state['startup'] = {'scope': self.bus.dashboard_dir.name, 'pid': os.getpid(),
                                'annotations': annotation_hash(annotations)}
            if isinstance(self, EventBoard):
                state['startup']['eventRun'] = self.event_run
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
                # A delta is only worth sending when it is clearly smaller than the full snapshot.
                self.delta_json = None
                if previous and self.revision > 1:
                    candidate = json.dumps(make_delta(previous, state, self.revision - 1, self.revision), ensure_ascii=False)
                    if len(candidate) < 0.8 * len(self.state_json):
                        self.delta_json = candidate
                self.condition.notify_all()

    def watch(self):
        while not self.closed.wait(1.5):
            try:
                self.refresh()
            except (OSError, ValueError):
                # Preserve the last good snapshot during partial writes or filesystem changes.
                pass


STATUS_TEXT = {'working': '正在处理任务', 'waiting': '等待中', 'completed': '当前任务已完成',
               'stopped': '执行已中止', 'killed': '成员已终止', 'error': '运行记录报告错误'}
POST_KINDS = {'message', 'assignment', 'result', 'tool', 'status'}


def same_directory(path):
    return os.path.normcase(os.path.abspath(str(path)))


def normalize_owner_path(owner):
    name = str(owner or '').strip()
    if not name:
        return ''
    if name == 'root':
        return '/root'
    rooted = name if name.startswith('/') else '/root/' + name
    return '/' + '/'.join(part for part in rooted.split('/') if part and part != '.')


def plan_owners(workspace, plan_path=None):
    """task id -> owner from the coordinator's plan, so a member with several tasks gets all of their usage."""
    if not workspace:
        return {}
    candidates = []
    if plan_path:
        candidates.append(Path(plan_path))
    else:
        bus_dir = Path(workspace) / 'work' / 'swarm' / 'board-bus'
        if bus_dir.is_dir():
            regs = sorted(bus_dir.glob('*/dashboards/*/registration.json'),
                          key=lambda p: p.stat().st_mtime, reverse=True)
            for reg in regs:
                try:
                    recorded = json.loads(reg.read_text(encoding='utf-8')).get('planPath')
                except (OSError, ValueError, TypeError):
                    recorded = None
                if recorded:
                    candidates.append(Path(recorded))
                    break
    candidates.append(Path(workspace) / 'work' / 'swarm' / 'plan.json')
    for candidate in candidates:
        try:
            plan = json.loads(candidate.read_text(encoding='utf-8'))
        except (OSError, ValueError, TypeError):
            continue
        tasks = plan.get('tasks') if isinstance(plan, dict) else None
        if isinstance(tasks, list):
            return {str(task['id']).lower(): str(task['owner']) for task in tasks
                    if isinstance(task, dict) and isinstance(task.get('id'), str) and isinstance(task.get('owner'), str)}
    return {}


def brief_task_index(workspace):
    """Map generated brief-<hash>.md filenames to their task IDs."""
    index = {}
    if not workspace:
        return index
    materials_dir = Path(workspace) / 'work' / 'swarm' / 'materials'
    if not materials_dir.is_dir():
        return index
    for brief in materials_dir.glob('*/coordinator/brief-*.md'):
        try:
            with brief.open(encoding='utf-8') as stream:
                head = ''.join(stream.readline() for _ in range(4))
        except OSError:
            continue
        match = TASK_TITLE.search(head)
        if match:
            index[brief.name] = match[1].lower()
    return index


def extract_zcode_task_key(title, brief_map=None):
    text = str(title or '')
    match = TASK_TITLE.search(text)
    if match:
        return match[1].lower()
    if brief_map:
        brief_match = BRIEF_REF.search(text)
        if brief_match and brief_match[1] in brief_map:
            return brief_map[brief_match[1]]
    flag_match = TASK_FLAG.search(text)
    if flag_match:
        return flag_match[1].lower()
    return ''


class ZCodeUsage:
    """Model-API token counters of one ZCode session tree, read from ZCode's local usage tables.

    The event feed stays authoritative for members; this only attaches their usage, read-only.
    Nothing is read beyond session ancestry, titles and per-request counters: never messages,
    prompts or request bodies. The root of the query carries the workspace test, so no read can
    ever attribute another workspace's session.
    """

    SESSION_USAGE = '''
        WITH RECURSIVE tree(id, parent, title, depth) AS (
            SELECT id, parent_id, title, 0 FROM session
            WHERE id = ? AND (directory = ? COLLATE NOCASE OR path = ? COLLATE NOCASE)
            UNION ALL
            SELECT s.id, s.parent_id, s.title, t.depth + 1 FROM session s JOIN tree t ON s.parent_id = t.id
            WHERE t.depth < 16
        )
        SELECT t.id, t.parent, t.title, COUNT(m.id),
               COALESCE(SUM(m.input_tokens), 0), COALESCE(SUM(m.cache_read_input_tokens), 0),
               COALESCE(SUM(m.output_tokens), 0)
        FROM tree t LEFT JOIN model_usage m
             ON m.session_id = t.id AND m.status = 'completed' AND (m.started_at >= ? OR (m.started_at IS NULL AND ? = 0))
             AND (? IS NULL OR m.started_at < ?)
        GROUP BY t.id'''

    def __init__(self, session_id, workspace, db=None):
        self.session_id, self.workspace, self.db = session_id, workspace, Path(db or ZCODE_DB)
        self.folder = os.path.abspath(str(workspace or ''))
        self.problem = None

    def query(self, sql, params):
        # mode=ro never creates or changes the database ZCode is still writing to.
        connection = sqlite3.connect('file:' + quote(self.db.as_posix(), safe=':/') + '?mode=ro', uri=True, timeout=2)
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def check(self):
        """'ok', 'mismatch' (not a session of this workspace) or 'unavailable'; `problem` explains the latter two."""
        try:
            row = self.query('SELECT directory, path FROM session WHERE id = ?', (self.session_id,))[0]
        except IndexError:
            self.problem = 'ZCode 本地记录中没有这个会话'
            return 'mismatch'
        except sqlite3.Error as exc:
            self.problem = f'ZCode 用量库不可用（{type(exc).__name__}）'
            return 'unavailable'
        if not any(same_directory(path) == same_directory(self.workspace) for path in row if path):
            self.problem = '该 ZCode 会话不属于本工作区'
            return 'mismatch'
        return 'ok'

    def read(self, since_ms, until_ms=None):
        """(session, parent, title, calls, input, cached, output) for the session and every descendant; empty unless it is one of this workspace."""
        return [(row[0], row[1], row[2], *(int(value) for value in row[3:]))
                for row in self.query(self.SESSION_USAGE, (self.session_id, self.folder, self.folder,
                                                          since_ms, since_ms, until_ms, until_ms))]


class EventSession(Session):
    """A member fed by the host-neutral event feed instead of a Codex session log."""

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
        for target, field in (('inputTokens', 'input'), ('cachedInputTokens', 'cached'),
                              ('outputTokens', 'output'), ('turns', 'turns')):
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
            self.usage_source = 'incomplete' if incomplete else 'estimate' if estimated or self.estimated_window else 'responses'

    def read(self):
        pass


def counter_gain(previous, current):
    if previous is None:
        return 0
    return current - previous if current >= previous else current  # Host counter reset.


class EventBoard(Board):
    """Board whose members come from an append-only events.jsonl (references/event-protocol.md).

    Any model or agent host can feed it with scripts/swarm_events.py; no Codex logs are needed.
    """
    source_label = '宿主事件流'

    def __init__(self, events_file, thread_id, since=None, workspace=None, zcode_usage=None, notes=(), event_run=None):
        super().__init__(Path(events_file).parent, thread_id, since, workspace)
        self.events_file = Path(events_file)
        self.event_offset = 0
        self.since = timestamp(since) if since else 0
        self.zcode_usage, self.host_state, self.notes = zcode_usage, None, list(notes)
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
        meta = {'id': ident, 'parent': parent or None, 'path': path, 'nickname': str(row.get('nickname') or '')[:40],
                'cwd': str(self.workspace or ''), 'at': at, 'file': self.events_file}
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
                # A managed service launched before any named run belongs to the first one observed.
                link = self.bus.dashboard_dir / 'event-run.json'
                with self.bus._lock():
                    self.requested_run = self.bus._read_object(link).get('runId') or next(iter(self.run_starts))
                    self.bus._atomic(link, {'runId': self.requested_run})
                self.event_run = self.requested_run
            else:
                cutoff = timestamp(self.explicit_since) if self.explicit_since else float('inf')
                started = [key for key, at in self.run_starts.items() if at <= cutoff]
                self.event_run = (max(started, key=self.run_starts.get) if started
                                  else min(self.run_starts, key=self.run_starts.get))
        # A named run already scopes its counters. Explicit windows inside it still use a prior baseline.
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
        self.legacy_orphans = (not self.event_run and self.thread_id == 'root' and not self.foreign_root
                               and all(ident == self.thread_id or None not in options for ident, options in parents.items()))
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
            for key, limit in (('name', 60), ('nickname', 40), ('role', 20), ('model', 80), ('effort', 20),
                               ('workspaceMode', 20), ('workspacePath', 500), ('fork', 80)):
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
        usage = self.zcode_usage
        if usage is None:
            return {'source': 'events', 'counts': {}, 'notes': sorted(self.event_warnings)} if self.event_warnings else None
        since, until = self.since, None
        if self.event_run:
            start = self.run_starts.get(self.event_run)
            if start is None or any(other != self.event_run and other_start <= self.run_ends[self.event_run]
                                    and self.run_ends[other] >= start for other, other_start in self.run_starts.items()):
                return {'source': 'events', 'counts': {}, 'notes': self.notes + sorted(self.event_warnings) +
                        ['当前运行缺少可区分的 ZCode 时间范围，使用该运行的用量事件。']}
            since = max(since, start)
            next_start = min((at for at in self.run_starts.values() if at > start), default=None)
            until = int(next_start * 1000) if next_start is not None else None
        try:
            rows = usage.read(int(since * 1000), until)
        except sqlite3.Error:
            # Keep the last good counters and say so; the next refresh reads again.
            lagged = 'ZCode 用量记录暂时读不到，所示用量可能滞后。'
            cached = self.host_state if getattr(self, 'host_window', None) == (since, until) else None
            return {**(cached or {'source': 'zcode', 'counts': {}}), 'notes': self.notes + [lagged]}
        aliases = {}
        for ident, session in self.sessions.items():
            for alias in (ident, session.member['name'], session.member['nickname'],
                          session.meta['path'], session.meta['path'].rsplit('/', 1)[-1]):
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
            key = extract_zcode_task_key(title, briefs)
            raw_owner = owners.get(key, '')
            member = aliases.get(key) or aliases.get(raw_owner.lower()) or aliases.get(normalize_owner_path(raw_owner).lower())
            if member:
                owner_of[session_id] = member
        declared = set(owner_of)
        for _ in range(17):
            # A nested subagent belongs to the nearest ancestor that is a member ...
            for session_id, parent in parent_of.items():
                if session_id not in owner_of and parent in owner_of:
                    owner_of[session_id] = owner_of[parent]
        # ... and whatever the coordinator spawned outside the plan is the coordinator's own cost.
        owner_of.update((session_id, self.thread_id) for session_id in parent_of if session_id not in owner_of)
        counts, helpers = {}, [0, 0, 0]
        for session_id, parent, title, calls, input_tokens, cached, output in rows:
            entry = counts.setdefault(owner_of[session_id], dict(inputTokens=0, cachedInputTokens=0, outputTokens=0, turns=0))
            entry['inputTokens'], entry['cachedInputTokens'], entry['outputTokens'], entry['turns'] = (
                entry['inputTokens'] + input_tokens, entry['cachedInputTokens'] + cached,
                entry['outputTokens'] + output, entry['turns'] + calls)
            if calls and session_id not in declared and owner_of[session_id] == self.thread_id:
                helpers[0], helpers[1], helpers[2] = helpers[0] + 1, helpers[1] + calls, helpers[2] + input_tokens + output
        notes = list(self.notes) + sorted(self.event_warnings)
        if not rows:
            notes.append('未读取 ZCode 用量：该 ZCode 会话不属于本工作区或没有记录；需要时用 --zcode-session 指定会话。')
        if helpers[0]:
            notes.append(f"协调者派生的 {helpers[0]} 个子会话未对应到成员（{helpers[1]} 次请求，{helpers[2]} token），用量已计入主控。")
        self.host_state = {'source': 'zcode', 'notes': notes,
                           'counts': {ident: value for ident, value in counts.items() if ident in self.sessions}}
        self.host_window = (since, until)
        return self.host_state


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, board, asset=ASSET):
        self.board, self.asset = board, Path(asset)
        super().__init__(address, DashboardHandler)


class DashboardHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def trusted(self):
        port = self.server.server_address[1]
        hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
        host = self.headers.get('Host', '')
        origin = self.headers.get('Origin')
        if host not in hosts or (origin and origin != f'http://{host}'):
            self.send_error(403, 'Local same-origin access only')
            return False
        return True

    def send_headers(self, status, kind, size=None):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'self'; object-src 'none'")
        if size is not None:
            self.send_header('Content-Length', str(size))
        self.end_headers()

    def do_GET(self):
        if not self.trusted():
            return
        route = urlsplit(self.path).path
        static_files = {
            '/assets/company.js': ('company.js', 'text/javascript; charset=utf-8'),
            '/assets/office-layout.js': ('office-layout.js', 'text/javascript; charset=utf-8'),
            '/assets/office-styles.js': ('office-styles.js', 'text/javascript; charset=utf-8'),
            '/assets/office-props.js': ('office-props.js', 'text/javascript; charset=utf-8'),
            '/assets/office-actor.js': ('office-actor.js', 'text/javascript; charset=utf-8'),
            '/assets/vendor/three/three.module.js': ('vendor/three/three.module.js', 'text/javascript; charset=utf-8'),
            '/assets/vendor/three/three.core.js': ('vendor/three/three.core.js', 'text/javascript; charset=utf-8'),
            '/assets/vendor/three/addons/controls/OrbitControls.js': ('vendor/three/addons/controls/OrbitControls.js', 'text/javascript; charset=utf-8'),
        }
        if route in static_files:
            name, mime = static_files[route]
            try:
                body = (self.server.asset.parent / name).read_bytes()
            except OSError:
                self.send_error(404, 'Asset is not ready')
                return
            self.send_headers(200, mime, len(body))
            self.wfile.write(body)
        elif route == '/':
            try:
                body = self.server.asset.read_bytes()
            except OSError:
                self.send_error(503, 'Dashboard asset is not ready')
                return
            self.send_headers(200, 'text/html; charset=utf-8', len(body))
            self.wfile.write(body)
        elif route == '/api/conversation':
            params = parse_qs(urlsplit(self.path).query)
            try:
                limit = int(params.get('limit', ['40'])[0])
                if not 1 <= limit <= 100:
                    raise ValueError()
                data = self.server.board.conversation_page(params.get('member', [''])[0],
                                                          params.get('before', [None])[0], limit)
            except ValueError:
                self.send_error(400, 'Invalid page size')
                return
            except KeyError:
                self.send_error(404, 'Unknown member')
                return
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_headers(200, 'application/json; charset=utf-8', len(body))
            self.wfile.write(body)
        elif route == '/api/state':
            if parse_qs(urlsplit(self.path).query).get('brief') == ['1']:
                body = json.dumps(self.server.board.brief_state(), ensure_ascii=False).encode()
            else:
                with self.server.board.condition:
                    body = self.server.board.state_json.encode()
            self.send_headers(200, 'application/json; charset=utf-8', len(body))
            self.wfile.write(body)
        elif route.startswith('/api/board/file/'):
            match = re.fullmatch(r'/api/board/file/([a-f0-9-]{36})/(note|\d{1,2})', route)
            if not match or not self.server.board.bus:
                self.send_error(404)
                return
            ident, part = match.groups()
            try:
                body = self.server.board.bus.read_handoff_file(ident, None if part == 'note' else int(part))
            except (TypeError, KeyError, IndexError, OSError, ValueError):
                self.send_error(404)
                return
            self.send_headers(200, 'text/plain; charset=utf-8' if part == 'note' else 'application/octet-stream', len(body))
            self.wfile.write(body)
        elif route == '/api/events':
            self.send_headers(200, 'text/event-stream; charset=utf-8')
            self.close_connection = True
            last = -1
            try:
                while not self.server.board.closed.is_set():
                    event = 'state'
                    with self.server.board.condition:
                        board = self.server.board
                        if last == board.revision:
                            board.condition.wait(timeout=10)
                        if last != board.revision:
                            # Only the immediately following revision can use the delta; anyone behind gets the full state.
                            if last == board.revision - 1 and board.delta_json:
                                event, data = 'delta', board.delta_json
                            else:
                                data = board.state_json
                            last = board.revision
                        else:
                            data = None
                    self.wfile.write((f'event: {event}\ndata: {data}\n\n' if data is not None else ': heartbeat\n\n').encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
        elif route == '/favicon.ico':
            self.send_headers(204, 'image/x-icon', 0)
        else:
            self.send_error(404)

    def do_POST(self):
        if urlsplit(self.path).path != '/api/board/messages':
            self.send_error(405, 'Only shared-board messages can be submitted')
            return
        if not self.trusted():
            return
        if self.headers.get('Origin') != 'http://' + self.headers.get('Host', '') or self.headers.get('Content-Type', '').split(';')[0] != 'application/json' or self.headers.get('X-Swarm-Request') != '1':
            self.send_error(403, 'Same-origin JSON submission required')
            return
        if not self.server.board.bus:
            self.send_error(503, 'Shared board is not enabled')
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 40000:
                raise ValueError('message body is too large or empty')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict) or set(data) - {'text', 'mentions', 'attachments', 'clientId'}:
                raise ValueError('invalid message fields')
            with self.server.board.condition:
                roster = [member for member in self.server.board.state['members'] if member.get('employment') != 'dismissed']
            event = self.server.board.bus.publish('human', data.get('text', ''), data.get('mentions', []), data.get('attachments', []), roster, data.get('clientId'))
            self.server.board.refresh()
            body = json.dumps({'event': event, 'wake': 'queued' if event['to'] else 'not-requested'}, ensure_ascii=False).encode()
            self.send_headers(201, 'application/json; charset=utf-8', len(body))
            self.wfile.write(body)
        except (ValueError, TypeError, OSError) as exc:
            body = json.dumps({'error': str(exc)}, ensure_ascii=False).encode()
            self.send_headers(409 if isinstance(exc, bus_module.SubmissionConflict) else 400, 'application/json; charset=utf-8', len(body))
            self.wfile.write(body)

    def do_PUT(self):
        self.send_error(405, 'Unsupported operation')

    do_DELETE = do_PATCH = do_PUT


def dashboard_receipt(runtime_file, thread_id, since=None, ui_version=None, scope=None):
    """Check the recorded service and return a link without exposing board contents."""
    runtime = json.loads(Path(runtime_file).read_text(encoding='utf-8'))
    if not isinstance(runtime, dict) or runtime.get('threadId') != thread_id:
        raise ValueError('看板运行记录与目标会话不匹配')
    address = runtime.get('url')
    url = urlsplit(address if isinstance(address, str) else '')
    port = url.port
    if (url.scheme != 'http' or not port or url.netloc != f'127.0.0.1:{port}'
            or url.path not in ('', '/') or url.query or url.fragment):
        raise ValueError('看板地址必须是本机 HTTP 根地址')
    window = runtime.get('since')
    if not isinstance(window, str):
        raise ValueError('看板运行记录缺少时间范围')
    if since is not None:
        expected = datetime.fromisoformat(since.replace('Z', '+00:00')).timestamp()
        if datetime.fromisoformat(window.replace('Z', '+00:00')).timestamp() != expected:
            raise ValueError('看板运行记录与目标时间范围不匹配')

    connection = HTTPConnection('127.0.0.1', port, timeout=3)
    try:
        connection.request('GET', '/api/state?brief=1')
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f'看板状态接口返回 HTTP {response.status}')
        state = json.load(response)
        if not isinstance(state, dict) or state.get('runId') != thread_id or state.get('since') != window:
            raise ValueError('运行中的看板与记录的会话或时间范围不匹配')
        startup = state.get('startup') or {}
        if scope and (runtime.get('scope') != scope or startup.get('scope') != scope or
                      not runtime.get('pid') or runtime['pid'] != startup.get('pid') or
                      not (state.get('sharedBoard') or {}).get('enabled')):
            raise ValueError('目标看板的启动范围或共享板写入状态不匹配')
        members, stages = state.get('members'), state.get('stages')
        if (not isinstance(members, list) or not isinstance(stages, list)
                or not any(isinstance(member, dict) and member.get('isRoot') and member.get('id') == thread_id
                           for member in members)):
            raise ValueError('看板主会话状态尚未就绪')
        connection.request('GET', '/')
        response = connection.getresponse()
        if response.status != 200 or response.getheader('Content-Type', '').split(';')[0] != 'text/html':
            raise ValueError(f'看板页面不可用（HTTP {response.status}）')
        version = UI_VERSION.search(response.read())
        served_version = version[1].decode('ascii') if version else None
        if ui_version is not None and served_version != ui_version:
            raise ValueError(f'看板界面版本为 {served_version or "未知"}，目标版本为 {ui_version}')
    finally:
        connection.close()
    address = f'http://127.0.0.1:{port}/'
    return {'url': address, 'threadId': thread_id, 'since': window,
            'members': len(members), 'stages': len(stages), 'uiVersion': served_version,
            'link': f'[查看 Swarm 工作流看板]({address})',
            **({'annotations': startup['annotations'], 'eventRun': startup.get('eventRun')} if scope else {})}


def annotation_hash(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def start_window(args, workspace, thread):
    """Bind reuse to the current root task (or the selected neutral event run)."""
    event_starts = {}
    if args.source == 'events':
        events = (workspace / (args.events_file or 'work/swarm/events.jsonl')).resolve()
        run = args.event_run
        if events.is_file():
            probe = EventBoard(events, thread, args.since)
            with events.open('rb') as stream:
                for _, row in probe._rows(stream, 0, os.fstat(stream.fileno()).st_size):
                    probe._register(row)
            event_starts = probe.run_starts
            if not run and event_starts:
                cutoff = timestamp(args.since) if args.since else float('inf')
                ordered = sorted(event_starts, key=event_starts.get)  # stable for equal timestamps
                started = [r for r in ordered if event_starts[r] <= cutoff]
                run = started[-1] if started else ordered[0]
        options = ['--events-file', str(events), '--usage', args.usage]
        if run:
            options += ['--event-run', run]
        session = args.zcode_session or (os.environ.get('ZCODE_SESSION_ID') if args.usage == 'zcode' else None)
        if args.zcode_session:
            options += ['--zcode-session', args.zcode_session]
        # The environment binding stays implicit so serve retains its workspace check and fallback.
        identity = [str(events), run, args.usage, session]
        since = args.since or '1970-01-01T00:00:00+00:00'
    else:
        sessions = Path(args.sessions_dir).resolve()
        paths = list(sessions.glob('*/*/*/*.jsonl'))
        hits = [p for p in paths if p.name.endswith(thread + '.jsonl')]
        root = next((m for p in hits + [p for p in paths if p not in hits]
                     if (m := metadata(p)) and m['id'] == thread), None)
        if not root or root['parent'] or root['path'] != '/root':
            raise ValueError('找不到指定 Codex 主会话；请核对 --thread-id 和 --sessions-dir')
        if root['cwd'] and Path(root['cwd']).resolve() != workspace:
            raise ValueError('指定 Codex 主会话与当前工作区不匹配')
        since = args.since or root['at']
        if not args.since:
            with root['file'].open(encoding='utf-8') as stream:
                for line in stream:
                    if 'task_started' not in line:
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if row.get('type') == 'event_msg' and row.get('payload', {}).get('type') == 'task_started':
                        since = row.get('timestamp') or since
        identity = [str(sessions)]
        options = ['--sessions-dir', str(sessions)]
    if not since:
        raise ValueError('无法识别本轮起点；请提供 --since')
    window = datetime.fromisoformat(since.replace('Z', '+00:00')).astimezone(timezone.utc).isoformat()
    return window, identity, options, event_starts


MISSING = object()


def merge_annotations(previous, live, planned):
    """Apply changes to the planned defaults while preserving explicit live overrides."""
    if live == previous:
        return planned
    if planned == previous or live == planned or planned is MISSING:
        return live
    if all(isinstance(v, dict) or v is MISSING for v in (previous, live, planned)) and live is not MISSING:
        old = {} if previous is MISSING else previous
        new = {} if planned is MISSING else planned
        result = {}
        for k in dict.fromkeys([*new, *live]):
            v = merge_annotations(old.get(k, MISSING), live.get(k, MISSING), new.get(k, MISSING))
            if v is not MISSING:
                result[k] = v
        return result if result or planned is not MISSING else MISSING
    if isinstance(live, list) and isinstance(planned, list) and (isinstance(previous, list) or previous is MISSING):
        old = [] if previous is MISSING else previous
        if all(isinstance(item, dict) and isinstance(item.get('id'), str) for item in [*live, *old, *planned]):
            def indexed(rows):
                return {r['id']: r for r in rows}
            return list(merge_annotations(indexed(old), indexed(live), indexed(planned)).values())
        if all(isinstance(item, str) for item in [*live, *old, *planned]):
            return [item for item in planned if item not in old or item in live] + [
                item for item in live if item not in old and item not in planned]
    return live


def registration_plan(bus, plan_path, solo=False):
    if not plan_path:
        return None
    planning = sibling('swarm_plan')
    path = bus.workspace / plan_path
    plan = planning.load(path)
    errors, _, _ = planning.validate(plan, solo=solo, workspace=bus.workspace, plan_path=path)
    if errors:
        raise ValueError(f'计划校验失败（{len(errors)} 项）：{errors[0][:400]}')
    return planning.run_key(plan, path, bus.workspace), planning.members_file(plan, bus.thread_id), str(path.resolve())


def dashboard_config(bus, plan_record):
    file = bus.dashboard_members_file
    marker = bus.dashboard_dir / 'registration.json'
    stored = json.loads(marker.read_text(encoding='utf-8')) if marker.exists() else {}
    current = json.loads(file.read_text(encoding='utf-8')) if file.exists() else {}
    if not isinstance(current, dict) or (current and current.get('threadId') != bus.thread_id):
        raise ValueError('成员登记文件不是当前会话的有效配置')
    if not isinstance(stored, dict):
        raise ValueError('成员登记基线格式无效')
    if plan_record:
        key, template = plan_record[0], plan_record[1]
        plan_path = plan_record[2] if len(plan_record) > 2 else None
        if stored.get('planKey') != key or not current or (plan_path and stored.get('planPath') != plan_path):
            current = merge_annotations(stored.get('template', {}) if current else {}, current, template)
            bus._atomic(file, current)
            stored = {'planKey': key, 'plannedOwners': len(template['members']), 'template': template}
            if plan_path:
                stored['planPath'] = plan_path
            bus._atomic(marker, stored)
    status = ({'status': 'registered', 'plannedOwners': stored['plannedOwners']}
              if stored and current else {'status': 'pending'})
    return status, annotation_hash(current)


def start_dashboard(args):
    workspace = Path(args.workspace).resolve(strict=True)
    thread = args.thread_id or (os.environ.get('CODEX_THREAD_ID') if args.source == 'codex' else None)
    if not thread:
        raise ValueError('无法确定当前主会话；请提供 --thread-id 指定实际根成员')
    match = UI_VERSION.search(ASSET.read_bytes())
    if not match or args.ui_version and args.ui_version != match[1].decode('ascii'):
        raise ValueError('本安装的看板页面版本与要求不匹配')
    version = match[1].decode('ascii')
    def scope_key(source):
        return annotation_hash([str(Path(__file__).resolve()), version, str(workspace), thread,
                                args.source, source, since, args.port])[:32]

    bus = make_bus(workspace, thread)
    with bus._lock('dashboard-start.lock'):
        since, source_key, options, event_starts = start_window(args, workspace, thread)
        scope = scope_key(source_key)
        if args.source == 'events' and source_key[1] and event_starts:
            provisional = scope_key([source_key[0], None, *source_key[2:]])
            earlier = bus.root / 'dashboards' / provisional
            if (earlier / 'runtime.json').is_file():
                with bus._lock():
                    link = earlier / 'event-run.json'
                    bound = bus._read_object(link).get('runId') or next(iter(event_starts))
                    if bound == source_key[1]:
                        bus._atomic(link, {'runId': bound})
                        scope = provisional
        bus.bind_dashboard(scope)
        runtime = bus.dashboard_dir / 'runtime.json'
        log = bus.dashboard_dir / 'startup.log'
        plan_record = registration_plan(bus, args.plan, args.solo)
        # Refresh state and page on every reuse. The persisted canonical receipt is never a readiness assertion.
        try:
            receipt = dashboard_receipt(runtime, thread, since, version, scope)
        except (OSError, ValueError, HTTPException, KeyError, TypeError):
            receipt = None
        if receipt is None:
            runtime.unlink(missing_ok=True)
            cmd = [sys.executable, str(Path(__file__).resolve()), 'serve', '--workspace', str(workspace),
                   '--source', args.source, '--thread-id', thread, '--port', str(args.port),
                   '--runtime-file', str(runtime), '--managed-scope', scope, *options]
            if args.source == 'codex' or args.since:
                cmd += ['--since', since]
            with log.open('wb') as stream:
                detached = ({'creationflags': subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
                            if os.name == 'nt' else {'start_new_session': True})
                child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream, **detached)
            deadline = time.monotonic() + 20
            try:
                while True:
                    if child.poll() is not None:
                        raise ValueError(f'看板服务启动失败，退出码 {child.returncode}，详见 {log}')
                    if runtime.exists():
                        try:
                            receipt = dashboard_receipt(runtime, thread, since, version, scope)
                            break
                        except (OSError, ValueError, HTTPException, KeyError, TypeError):
                            pass
                    if time.monotonic() >= deadline:
                        raise ValueError(f'看板服务启动超时，详见 {log}')
                    time.sleep(.05)
            except BaseException:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=5)
                raise
        with bus._lock():
            registration, revision = dashboard_config(bus, plan_record)
            active = bus.root / 'dashboard-active.json'
            old = bus._read_object(active)
            newer = timestamp(old.get('since')) <= timestamp(since)
            selection = {'scope': scope, 'since': since}
            if args.source == 'events':
                run = source_key[1]
                old_run = old.get('eventRun')
                same_file = old.get('eventsFile') == source_key[0]
                start = event_starts.get(run)
                old_start = old.get('eventStartedAt') if same_file else None
                if same_file and old_run == run and old_start is not None:
                    start = min(start, old_start) if start is not None else old_start
                selection.update(eventsFile=source_key[0], eventRun=run, eventStartedAt=start)
                if same_file and old_run and old_run != run:
                    if run not in event_starts:
                        newer = False
                    elif old_run in event_starts:
                        order = sorted(event_starts, key=event_starts.get)
                        newer = order.index(run) > order.index(old_run)
                    elif old_start is not None:
                        # A rotated file may contain historical runs but omit the selected one.
                        newer = start > old_start
            if newer and selection != old:
                roster = bus._read_optional_json(bus.dashboard_dir / 'roster.json')
                if isinstance(roster, list):
                    bus._atomic(bus.root / 'roster.json', roster)
                bus._atomic(active, selection)
        expected_run = source_key[1] if args.source == 'events' else None
        deadline = time.monotonic() + 7
        while receipt['annotations'] != revision or (expected_run and receipt['eventRun'] != expected_run):
            if time.monotonic() >= deadline:
                raise ValueError(f'成员登记已写入，看板尚未加载；可重试，详见 {log}')
            time.sleep(.15)
            receipt = dashboard_receipt(runtime, thread, since, version, scope)
            # A coordinator may advance a member while the board reloads its settings.
            with bus._lock():
                registration, revision = dashboard_config(bus, None)
            if plan_record and registration['status'] != 'registered':
                raise ValueError('成员登记在看板加载前被移除；请重新登记')
        if args.runtime_file:
            export = Path(args.runtime_file).resolve()
            if export != runtime:
                export.parent.mkdir(parents=True, exist_ok=True)
                bus._atomic(export, json.loads(runtime.read_text(encoding='utf-8')))
        return {'url': receipt['url'], 'registration': registration}


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return False


def stop_dashboard(args):
    workspace = Path(args.workspace).resolve(strict=True)
    bus_root = workspace / 'work' / 'swarm' / 'board-bus'
    stopped, skipped = [], []
    if not bus_root.is_dir():
        return {'stopped': stopped, 'skipped': skipped}
    target_thread = None if args.all else (args.thread_id or os.environ.get('CODEX_THREAD_ID'))
    for runtime in sorted(bus_root.glob('*/dashboards/*/runtime.json')):
        try:
            data = json.loads(runtime.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            skipped.append({'runtime': str(runtime), 'reason': 'unreadable'})
            continue
        if not isinstance(data, dict):
            skipped.append({'runtime': str(runtime), 'reason': 'invalid'})
            continue
        thread_id = data.get('threadId')
        if target_thread and thread_id != target_thread:
            continue
        pid = data.get('pid')
        if type(pid) is not int or pid <= 0:
            skipped.append({'runtime': str(runtime), 'threadId': thread_id, 'reason': 'no_pid'})
            continue
        if not _pid_alive(pid):
            runtime.unlink(missing_ok=True)
            skipped.append({'runtime': str(runtime), 'threadId': thread_id, 'pid': pid, 'reason': 'stale_runtime'})
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            runtime.unlink(missing_ok=True)
            skipped.append({'runtime': str(runtime), 'threadId': thread_id, 'pid': pid, 'reason': 'stale_runtime'})
            continue
        deadline = time.monotonic() + 3.0
        while _pid_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        if _pid_alive(pid):
            skipped.append({'runtime': str(runtime), 'threadId': thread_id, 'pid': pid, 'reason': 'still_alive'})
        else:
            runtime.unlink(missing_ok=True)
            stopped.append({'runtime': str(runtime), 'threadId': thread_id, 'pid': pid, 'url': data.get('url')})
    return {'stopped': stopped, 'skipped': skipped}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['serve', 'ready', 'start', 'stop'])
    parser.add_argument('--workspace', default=str(Path.cwd()))
    parser.add_argument('--source', choices=['codex', 'events'], default='codex',
                        help='codex: read Codex session logs; events: read the host-neutral events.jsonl')
    parser.add_argument('--events-file', help='events source: path of events.jsonl (default <workspace>/work/swarm/events.jsonl)')
    parser.add_argument('--event-run', '--run-id', help='events source: select one runId of the requested root')
    parser.add_argument('--zcode-session', help='events source: ZCode session whose recorded usage fills the token counters '
                        '(default: $ZCODE_SESSION_ID when it was opened in this workspace)')
    parser.add_argument('--usage', choices=['zcode', 'events'], default='zcode',
                        help='events source: zcode reads token counters from that ZCode session and trusts usage events '
                             'only for members it does not cover; events trusts usage events alone')
    parser.add_argument('--sessions-dir')
    parser.add_argument('--thread-id')
    parser.add_argument('--since', help='ISO timestamp; default: most recent root task start at launch')
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--runtime-file', help='Runtime receipt path written by serve and read by ready')
    parser.add_argument('--ui-version', help='Expected page version when checking ready')
    parser.add_argument('--plan', help='start: validate and register a plan in this dashboard window')
    parser.add_argument('--solo', action='store_true', help='start: validate the plan for a host with no native subagents')
    parser.add_argument('--all', action='store_true', help='stop: stop all managed dashboards in this workspace')
    parser.add_argument('--managed-scope', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.sessions_dir:
        home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex') if args.command == 'start' else Path.home() / '.codex'
        args.sessions_dir = str(home / 'sessions')
    if args.command == 'stop':
        try:
            result = stop_dashboard(args)
        except (ValueError, OSError) as exc:
            print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 1
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
        return 0
    if args.command == 'start':
        try:
            result = start_dashboard(args)
        except (ValueError, OSError, HTTPException, TypeError, KeyError, AttributeError) as exc:
            print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 1
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
        return 0
    if args.command == 'ready':
        if not args.runtime_file or not args.thread_id:
            parser.error('ready 需要 --runtime-file 和 --thread-id')
        try:
            receipt = dashboard_receipt(args.runtime_file, args.thread_id, args.since, args.ui_version)
        except (OSError, ValueError, HTTPException) as error:
            parser.error(str(error))
        print(json.dumps(receipt, ensure_ascii=False))
        return
    if args.source == 'events':
        args.thread_id = args.thread_id or 'root'
        events_file = Path(args.events_file) if args.events_file else Path(args.workspace) / 'work/swarm/events.jsonl'
        usage, notes = None, []
        if args.usage == 'zcode':
            session_id = args.zcode_session or os.environ.get('ZCODE_SESSION_ID')
            if session_id:
                usage = ZCodeUsage(session_id, args.workspace)
                verdict = usage.check()
                if args.zcode_session and verdict != 'ok':
                    parser.error(usage.problem + '；请核对 --zcode-session')
                if verdict == 'mismatch':
                    # Not this workspace's session: usage events stay the only source, and the board says why.
                    notes, usage = ['未读取 ZCode 用量：' + usage.problem + '；需要时用 --zcode-session 指定会话。'], None
                # 'unavailable' keeps the binding and reads again on every refresh until the records open.
        board = EventBoard(events_file, args.thread_id, args.since, args.workspace, usage, notes, args.event_run)
    else:
        if not args.thread_id:
            candidates = [metadata(path) for path in Path(args.sessions_dir).glob('*/*/*/*.jsonl')]
            candidates = [meta for meta in candidates if meta and not meta['parent'] and meta['cwd'] and Path(meta['cwd']).resolve() == Path(args.workspace).resolve()]
            if not candidates:
                parser.error('本工作区未找到主 chat；请明确提供 --thread-id')
            args.thread_id = max(candidates, key=lambda meta: meta['file'].stat().st_mtime)['id']
        board = Board(args.sessions_dir, args.thread_id, args.since, args.workspace)
    if args.managed_scope:
        board.bus.bind_dashboard(args.managed_scope)
    board.refresh()
    server = DashboardServer(('127.0.0.1', args.port), board)
    url = f'http://127.0.0.1:{server.server_address[1]}/'
    runtime = dict(url=url, threadId=args.thread_id, since=board.state['since'], readOnly=board.state['readOnly'])
    if args.runtime_file:
        runtime_path = Path(args.runtime_file)
        runtime_path.parent.mkdir(parents=True, exist_ok=True)
        if args.managed_scope:
            runtime.update(pid=os.getpid(), scope=args.managed_scope)
            board.bus._atomic(runtime_path, runtime)
        else:
            runtime_path.write_text(json.dumps(runtime, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(runtime, ensure_ascii=False), flush=True)
    threading.Thread(target=board.watch, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        board.closed.set()
        with board.condition:
            board.condition.notify_all()
        server.server_close()


if __name__ == '__main__':
    sys.exit(main())
