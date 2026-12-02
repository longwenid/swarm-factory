#!/usr/bin/env python3
"""Optional Codex session-log dashboard adapter."""
import json
import os
from pathlib import Path
import re
import sys

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1])
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from adapters.board_base import BaseBoard, BaseSession, timestamp  # noqa: E402
from swarm_core import COUNTERS, merge_response, public_text, response_entry  # noqa: E402


def default_codex_sessions_dir(command=None):
    home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex') if command == 'start' else Path.home() / '.codex'
    return str(home / 'sessions')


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
        return {
            'id': meta.get('id'),
            'parent': meta.get('parent_thread_id') or spawn.get('parent_thread_id'),
            'path': meta.get('agent_path') or spawn.get('agent_path') or '/root',
            'nickname': meta.get('agent_nickname') or spawn.get('agent_nickname') or '',
            'cwd': meta.get('cwd'),
            'at': row.get('timestamp', meta.get('timestamp', '')),
            'file': path,
        }
    except (OSError, ValueError, KeyError):
        return None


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
        if role == 'user' and re.match(
            r'^\s*<(?:environment_context|skill|subagent_notification|permissions.instructions|send_user_message_question_reply|system.reminder|app.context)\b',
            value,
            re.I,
        ):
            continue
        parts.append(value)
    return '\n'.join(parts)


class Session(BaseSession):
    """Codex JSONL session log consumer."""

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
                    if merge_response(self.responses, *response_entry(payload)):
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
                for target, source in (
                    ('inputTokens', 'input_tokens'),
                    ('cachedInputTokens', 'cached_input_tokens'),
                    ('outputTokens', 'output_tokens'),
                ):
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
            states = {
                'task_started': ('working', '正在处理任务'),
                'task_complete': ('completed', '当前任务已完成'),
                'turn_aborted': ('stopped', '执行已中止'),
                'task_aborted': ('stopped', '执行已中止'),
                'error': ('error', '运行记录报告错误'),
            }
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
            labels = {
                'spawn_agent': '分派并行任务',
                'send_message': '发送成员消息',
                'followup_task': '交接后续任务',
                'wait_agent': '等待成员结果',
                'list_agents': '核对成员状态',
                'exec': '执行检查或更新产物',
                'exec_command': '执行检查或更新产物',
            }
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
            post_kind = 'assignment' if name == 'spawn_agent' else (
                'message' if name in ('send_message', 'followup_task') else 'tool'
            )
            self.post(row, post_kind, text, targets, encrypted)
        elif outer == 'response_item' and kind in ('function_call_output', 'custom_tool_call_output'):
            if payload.get('call_id') in self.pending:
                del self.pending[payload['call_id']]
                self.member['status'] = 'working'
        elif outer == 'response_item' and kind == 'message' and payload.get('role') == 'user':
            text = visible_text(payload.get('content'), 'user')
            if text:
                self.record_dialogue(
                    {'id': f"{self.meta['id']}:{self.offset}:user", 'at': row['timestamp'],
                     'from': 'human', 'to': [self.meta['id']], 'kind': 'message'},
                    text,
                    'user',
                )
        elif outer == 'response_item' and kind == 'message' and payload.get('role') == 'assistant':
            if payload.get('phase') not in (None, 'commentary', 'final', 'final_answer'):
                return
            text = visible_text(payload.get('content'))
            if text:
                self.post(
                    row,
                    'result' if payload.get('phase') in ('final', 'final_answer') else 'message',
                    text,
                )
                self.member['lastActiveAt'] = row['timestamp']


class Board(BaseBoard):
    """Dashboard source reading Codex local session logs."""

    source_label = 'Codex 本地运行记录'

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


def discover_codex_thread(sessions_dir, workspace):
    candidates = [metadata(path) for path in Path(sessions_dir).glob('*/*/*/*.jsonl')]
    candidates = [
        meta for meta in candidates
        if meta and not meta['parent'] and meta['cwd'] and Path(meta['cwd']).resolve() == Path(workspace).resolve()
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda meta: meta['file'].stat().st_mtime)['id']


def codex_start_window(args, workspace, thread):
    sessions = Path(args.sessions_dir).resolve()
    paths = list(sessions.glob('*/*/*/*.jsonl'))
    hits = [p for p in paths if p.name.endswith(thread + '.jsonl')]
    root = next(
        (m for p in hits + [p for p in paths if p not in hits] if (m := metadata(p)) and m['id'] == thread),
        None,
    )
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
    return since, [str(sessions)], ['--sessions-dir', str(sessions)]
