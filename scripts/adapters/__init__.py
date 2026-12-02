#!/usr/bin/env python3
"""Host adapter registry: auto-detects or selects board source, usage provider, and profile adapters."""
from datetime import datetime, timezone
import os
from pathlib import Path
import sys

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1])
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from adapters.board_base import BaseBoard, BaseSession, UsageProvider, assign_stages, make_bus, make_delta, now, timestamp  # noqa: E402
from adapters.codex_source import (  # noqa: E402
    Board,
    Session,
    codex_start_window,
    default_codex_sessions_dir,
    discover_codex_thread,
    metadata,
    visible_text,
)
from adapters.events_source import EventBoard, EventSession, counter_gain, events_start_window  # noqa: E402
from adapters.zcode_usage import ZCODE_DB, ZCodeUsage, extract_zcode_task_key, resolve_zcode_usage  # noqa: E402


def resolve_source(args):
    """Resolve `auto` -> `events` (universal default) or `codex` (explicit sessions/env)."""
    source = getattr(args, 'source', 'auto') or 'auto'
    if source in ('events', 'codex'):
        return source
    if source != 'auto':
        raise ValueError(f'unsupported source adapter: {source}')
    if getattr(args, 'sessions_dir', None):
        return 'codex'
    if os.environ.get('CODEX_THREAD_ID') and not getattr(args, 'events_file', None):
        return 'codex'
    return 'events'


def resolve_start_thread(args, source):
    if source == 'events':
        return getattr(args, 'thread_id', None) or 'root'
    if source == 'codex':
        return getattr(args, 'thread_id', None) or os.environ.get('CODEX_THREAD_ID')
    raise ValueError(f'unsupported source adapter: {source}')


def start_window(args, workspace, thread):
    event_starts = {}
    if args.source == 'events':
        since, events, run, options, event_starts = events_start_window(args, workspace, thread)
        session = args.zcode_session or (os.environ.get('ZCODE_SESSION_ID') if args.usage == 'zcode' else None)
        if args.zcode_session:
            options += ['--zcode-session', args.zcode_session]
        identity = [str(events), run, args.usage, session]
    else:
        since, identity, options = codex_start_window(args, workspace, thread)
    if not since:
        raise ValueError('无法识别本轮起点；请提供 --since')
    window = datetime.fromisoformat(since.replace('Z', '+00:00')).astimezone(timezone.utc).isoformat()
    return window, identity, options, event_starts


def build_board(args, *, zcode_db=None, event_board_cls=EventBoard):
    """Instantiate the requested board adapter cleanly via the registry."""
    if args.source == 'events':
        args.thread_id = args.thread_id or 'root'
        events_file = Path(args.events_file) if args.events_file else Path(args.workspace) / 'work/swarm/events.jsonl'
        usage, notes = resolve_zcode_usage(args, db_path=zcode_db)
        return event_board_cls(events_file, args.thread_id, args.since, args.workspace, usage, notes, args.event_run)
    if not args.thread_id:
        discovered = discover_codex_thread(args.sessions_dir, args.workspace)
        if not discovered:
            raise ValueError('本工作区未找到主 chat；请明确提供 --thread-id')
        args.thread_id = discovered
    return Board(args.sessions_dir, args.thread_id, args.since, args.workspace)
