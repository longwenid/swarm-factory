#!/usr/bin/env python3
"""Append host-neutral swarm events so any model or agent host can feed Swarm HQ.

    swarm_events.py [--workspace W] [--file F] member  --id a --parent root --name researcher --role worker --model m --brief "..."
    swarm_events.py ...                                 status  --id a --status working --task "reading specs"
    swarm_events.py ...                                 message --id a --to root --kind result --text "done, report at ..."
    swarm_events.py ...                                 usage   --id a --input 1200 --cached 800 --output 300 --turns 2 [--source provider|estimate]
    swarm_events.py ... wrap --id a --task "run tests" -- python -m pytest   # reports working, then completed/error from the exit code

The default file is <workspace>/work/swarm/events.jsonl. Start the board with:
    swarm_board.py serve --source events --workspace W
Events are append-only JSON lines; see references/event-protocol.md for the schema.
"""
import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from swarm_core import EVENT_STATUSES as STATUSES, exclusive_file_lock  # noqa: E402

USAGE_SOURCES = ('provider', 'estimate')
KINDS = ('message', 'assignment', 'result', 'tool', 'status')
MAX_TEXT = 5000


def build(args):
    row = {'ts': datetime.now(timezone.utc).isoformat(), 'type': args.command, 'id': args.id}
    row.update(event_scope(args))
    if args.command == 'member':
        for key in ('parent', 'name', 'nickname', 'role', 'model', 'effort', 'brief', 'path', 'fork'):
            value = getattr(args, key)
            if value:
                row[key] = value
        if args.workspace_mode:
            row['workspaceMode'] = args.workspace_mode
        if args.workspace_path:
            row['workspacePath'] = args.workspace_path
    elif args.command == 'status':
        row['status'] = args.status
        if args.task:
            row['task'] = args.task
    elif args.command == 'message':
        text = args.text
        if args.text_file:
            text = Path(args.text_file).read_text(encoding='utf-8')
        if not text:
            raise ValueError('message needs --text or --text-file')
        row.update(kind=args.kind, text=text[:MAX_TEXT])
        if args.to:
            row['to'] = args.to
    elif args.command == 'usage':
        for key, option in (('input', args.input), ('cached', args.cached), ('output', args.output), ('turns', args.turns)):
            if option is not None:
                if option < 0:
                    raise ValueError(f'--{key} must be >= 0')
                row[key] = option
        row['source'] = args.source
    return row


def append(path, row):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n'
    with exclusive_file_lock(path.with_name(path.name + '.lock')):
        with path.open('a', encoding='utf-8', newline='\n') as stream:
            stream.write(line)
            stream.flush()
    return path


def event_scope(args):
    return {key: value for key, value in (('rootId', args.root_id), ('runId', args.run_id)) if value}


def wrap_command(args, target_file):
    """Run a command, reporting its lifecycle; the command's exit code is returned unchanged."""
    cmd = args.cmd[1:] if args.cmd[:1] == ['--'] else args.cmd
    if not cmd:
        print(json.dumps({'ok': False, 'error': 'wrap needs a command after --'}, ensure_ascii=False))
        return 2
    label = args.task or ' '.join(cmd)[:120]

    def report(**fields):
        row = {'ts': datetime.now(timezone.utc).isoformat(), 'id': args.id, **event_scope(args), **fields}
        try:
            append(target_file, row)
        except OSError as error:
            print(f'swarm_events: could not write event: {error}', file=sys.stderr)

    report(type='status', status='working', task=label)
    try:
        code = subprocess.call(cmd)
    except OSError as error:
        report(type='status', status='error', task=f'{label}: {error}'[:150])
        print(f'swarm_events: cannot run command: {error}', file=sys.stderr)
        return 127
    report(type='status', status='completed' if code == 0 else 'error', task=(label if code == 0 else f'{label}（退出码 {code}）')[:150])
    if not args.no_message:
        report(type='message', kind='result' if code == 0 else 'status', text=f'{label}: ' + ('ok' if code == 0 else f'exit {code}'))
    return code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--workspace', default=str(Path.cwd()))
    parser.add_argument('--file', help='events file (default <workspace>/work/swarm/events.jsonl)')
    parser.add_argument('--root-id', help='root member ID that owns every event from this invocation')
    parser.add_argument('--run-id', help='run identifier shared by every event in one execution of the root')
    sub = parser.add_subparsers(dest='command', required=True)
    member = sub.add_parser('member')
    member.add_argument('--id', required=True)
    for key in ('parent', 'name', 'nickname', 'role', 'model', 'effort', 'brief', 'path', 'fork'):
        member.add_argument('--' + key)
    member.add_argument('--workspace-mode', choices=('inherit', 'share', 'branch'))
    member.add_argument('--workspace-path')
    status = sub.add_parser('status')
    status.add_argument('--id', required=True)
    status.add_argument('--status', required=True, choices=STATUSES)
    status.add_argument('--task')
    message = sub.add_parser('message')
    message.add_argument('--id', required=True, help='sender member id')
    message.add_argument('--to', nargs='*')
    message.add_argument('--kind', choices=KINDS, default='message')
    message.add_argument('--text')
    message.add_argument('--text-file')
    wrap = sub.add_parser('wrap', help='run a command and report working/completed/error around it')
    wrap.add_argument('--id', required=True)
    wrap.add_argument('--task', help='task text shown while the command runs')
    wrap.add_argument('--no-message', action='store_true', help='do not post a short result message')
    wrap.add_argument('cmd', nargs=argparse.REMAINDER, help='-- command [args...]')
    usage = sub.add_parser('usage')
    usage.add_argument('--id', required=True)
    usage.add_argument('--source', choices=USAGE_SOURCES, default='estimate', help='provider: reported by the model API; estimate: counted by the host')
    for key in ('input', 'cached', 'output', 'turns'):
        usage.add_argument('--' + key, type=int)
    args = parser.parse_args(argv)
    target_file = args.file or Path(args.workspace) / 'work/swarm/events.jsonl'
    if args.command == 'wrap':
        return wrap_command(args, target_file)
    try:
        row = build(args)
        target = append(target_file, row)
    except (OSError, ValueError) as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False))
        return 2
    print(json.dumps({'ok': True, 'file': str(target), 'type': row['type'], 'id': row['id']}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
