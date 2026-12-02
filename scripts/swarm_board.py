#!/usr/bin/env python3
"""Loopback Swarm dashboard HTTP/SSE server, lifecycle management, and CLI entrypoint."""
import argparse
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import threading
from urllib.parse import parse_qs, urlsplit

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import adapters  # noqa: E402
from adapters import (  # noqa: E402
    BaseBoard,
    BaseSession,
    Board,
    EventBoard as _EventBoard,
    EventSession,
    Session,
    UsageProvider,
    ZCODE_DB,
    ZCodeUsage,
    assign_stages,
    counter_gain,
    extract_zcode_task_key,
    make_bus,
    make_delta,
    metadata,
    now,
    timestamp,
    visible_text,
)
import swarm_bus as bus_module  # noqa: E402
from swarm_bus import Bus, SubmissionConflict  # noqa: E402
from swarm_core import annotation_hash, brief_task_index, plan_owners, public_text  # noqa: E402
import swarm_plan  # noqa: E402

ASSET = Path(__file__).resolve().parents[1] / 'assets' / 'board.html'
UI_VERSION = re.compile(rb'<meta\s+name="application-version"\s+content="([0-9]+\.[0-9]+\.[0-9]+)"')
MISSING = object()


class EventBoard(_EventBoard):
    """Backwards-compatible EventBoard accepting legacy `zcode_usage` alias alongside `usage_provider`."""

    def __init__(
        self,
        events_file,
        thread_id,
        since=None,
        workspace=None,
        usage_provider=None,
        notes=(),
        event_run=None,
        *,
        zcode_usage=None,
    ):
        super().__init__(
            events_file,
            thread_id,
            since,
            workspace,
            usage_provider if usage_provider is not None else zcode_usage,
            notes,
            event_run,
        )

    @property
    def zcode_usage(self):
        return self.usage_provider

    @zcode_usage.setter
    def zcode_usage(self, value):
        self.usage_provider = value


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
        self.send_header(
            'Content-Security-Policy',
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'self'; object-src 'none'",
        )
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
                data = self.server.board.conversation_page(
                    params.get('member', [''])[0],
                    params.get('before', [None])[0],
                    limit,
                )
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
        if (self.headers.get('Origin') != 'http://' + self.headers.get('Host', '')
                or self.headers.get('Content-Type', '').split(';')[0] != 'application/json'
                or self.headers.get('X-Swarm-Request') != '1'):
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
            event = self.server.board.bus.publish(
                'human', data.get('text', ''), data.get('mentions', []), data.get('attachments', []), roster, data.get('clientId')
            )
            self.server.board.refresh()
            body = json.dumps({'event': event, 'wake': 'queued' if event['to'] else 'not-requested'}, ensure_ascii=False).encode()
            self.send_headers(201, 'application/json; charset=utf-8', len(body))
            self.wfile.write(body)
        except (ValueError, TypeError, OSError) as exc:
            body = json.dumps({'error': str(exc)}, ensure_ascii=False).encode()
            self.send_headers(409 if isinstance(exc, SubmissionConflict) else 400, 'application/json; charset=utf-8', len(body))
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
        if scope and (runtime.get('scope') != scope or startup.get('scope') != scope
                      or not runtime.get('pid') or runtime['pid'] != startup.get('pid')
                      or not (state.get('sharedBoard') or {}).get('enabled')):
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
    return {
        'url': address,
        'threadId': thread_id,
        'since': window,
        'members': len(members),
        'stages': len(stages),
        'uiVersion': served_version,
        'link': f'[查看 Swarm 工作流看板]({address})',
        **({'annotations': startup['annotations'], 'eventRun': startup.get('eventRun')} if scope else {}),
    }


def start_window(args, workspace, thread):
    args.source = adapters.resolve_source(args)
    return adapters.start_window(args, workspace, thread)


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
                item for item in live if item not in old and item not in planned
            ]
    return live


def registration_plan(bus, plan_path, solo=False):
    if not plan_path:
        return None
    path = bus.workspace / plan_path
    plan = swarm_plan.load(path)
    errors, _, _ = swarm_plan.validate(plan, solo=solo, workspace=bus.workspace, plan_path=path)
    if errors:
        raise ValueError(f'计划校验失败（{len(errors)} 项）：{errors[0][:400]}')
    return swarm_plan.run_key(plan, path, bus.workspace), swarm_plan.members_file(plan, bus.thread_id), str(path.resolve())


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
    status = (
        {'status': 'registered', 'plannedOwners': stored['plannedOwners']}
        if stored and current
        else {'status': 'pending'}
    )
    return status, annotation_hash(current)


def start_dashboard(args):
    workspace = Path(args.workspace).resolve(strict=True)
    args.source = adapters.resolve_source(args)
    if not getattr(args, 'sessions_dir', None):
        args.sessions_dir = adapters.default_codex_sessions_dir('start')
    thread = adapters.resolve_start_thread(args, args.source)
    if not thread:
        raise ValueError('无法确定当前主会话；请提供 --thread-id 指定实际根成员')
    match = UI_VERSION.search(ASSET.read_bytes())
    if not match or args.ui_version and args.ui_version != match[1].decode('ascii'):
        raise ValueError('本安装的看板页面版本与要求不匹配')
    version = match[1].decode('ascii')

    def scope_key(source):
        return annotation_hash([
            str(Path(__file__).resolve()), version, str(workspace), thread,
            args.source, source, since, args.port,
        ])[:32]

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
        try:
            receipt = dashboard_receipt(runtime, thread, since, version, scope)
        except (OSError, ValueError, HTTPException, KeyError, TypeError):
            receipt = None
        if receipt is None:
            runtime.unlink(missing_ok=True)
            cmd = [
                sys.executable, str(Path(__file__).resolve()), 'serve',
                '--workspace', str(workspace), '--source', args.source, '--thread-id', thread,
                '--port', str(args.port), '--runtime-file', str(runtime), '--managed-scope', scope, *options,
            ]
            if args.source == 'codex' or args.since:
                cmd += ['--since', since]
            with log.open('wb') as stream:
                detached = (
                    {'creationflags': subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
                    if os.name == 'nt'
                    else {'start_new_session': True}
                )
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
    parser.add_argument(
        '--source',
        choices=['auto', 'events', 'codex'],
        default='auto',
        help='auto: events by default or codex when explicit sessions/thread env is present; events: unified events.jsonl; codex: Codex session logs',
    )
    parser.add_argument('--events-file', help='events source: path of events.jsonl (default <workspace>/work/swarm/events.jsonl)')
    parser.add_argument('--event-run', '--run-id', help='events source: select one runId of the requested root')
    parser.add_argument(
        '--zcode-session',
        help='events source: ZCode session whose recorded usage fills the token counters (default: $ZCODE_SESSION_ID when it was opened in this workspace)',
    )
    parser.add_argument(
        '--usage',
        choices=['zcode', 'events'],
        default='zcode',
        help='events source: zcode reads token counters from that ZCode session and trusts usage events only for members it does not cover; events trusts usage events alone',
    )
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
    args.source = adapters.resolve_source(args)
    if not args.sessions_dir:
        args.sessions_dir = adapters.default_codex_sessions_dir(args.command)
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
    try:
        board = adapters.build_board(args, zcode_db=ZCODE_DB, event_board_cls=EventBoard)
    except ValueError as exc:
        parser.error(str(exc))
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
    raise SystemExit(main())
