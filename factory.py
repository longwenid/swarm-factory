#!/usr/bin/env python3
"""Launch the local Swarm Factory from an installed or unpacked project."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()


# Each public tool owns its parser, defaults and exit codes.
TOOLS = ('plan', 'ctl', 'board', 'workspace', 'bus', 'events', 'materials', 'batch')


def main():
    if len(sys.argv) > 1 and sys.argv[1] in TOOLS:
        script = ROOT / 'scripts' / f'swarm_{sys.argv[1]}.py'
        return subprocess.call([sys.executable, str(script), *sys.argv[2:]])
    parser = argparse.ArgumentParser(description='Swarm 像素工厂',
                                     epilog='工具：' + ', '.join(TOOLS) + '。用 factory.py <工具> --help 查看操作。')
    parser.add_argument('--version', action='version', version=f'Swarm Factory {VERSION}')
    parser.add_argument('command', choices=['serve', 'check'])
    parser.add_argument('--port', type=int, default=54267)
    parser.add_argument('--thread-id', help='主会话 ID（codex 来源）或根成员 ID（events 来源，默认 root）；缺省使用本地配置或自动发现')
    parser.add_argument('--source', choices=['auto', 'events', 'codex'], default='auto', help='进度来源：auto（默认自动判定，普通宿主走 events）| events | codex')
    parser.add_argument('--since', help='可选 ISO 时间；缺省使用对应本地聊天配置')
    args = parser.parse_args()
    if args.command == 'check':
        from tools.package_release import release_file_names, release_payload
        missing = [name for name in release_file_names(ROOT) if not (ROOT / name).is_file()]
        errors = []
        if not missing:
            try:
                release_payload(ROOT)
            except (ValueError, KeyError, OSError) as exc:
                errors.append(str(exc))
        ready = not missing and not errors
        print(json.dumps({'version': VERSION, 'project': str(ROOT), 'missing': missing,
                          'errors': errors, 'ready': ready}, ensure_ascii=False))
        return int(not ready)
    config_path = ROOT / 'work/swarm/factory-config.json'
    config = json.loads(config_path.read_text(encoding='utf-8')) if config_path.exists() else {}
    thread_id = args.thread_id or config.get('threadId')
    since = args.since or (config.get('since') if thread_id == config.get('threadId') else None)
    command = [sys.executable, str(ROOT / 'scripts/swarm_board.py'), 'serve',
               '--workspace', str(ROOT), '--port', str(args.port),
               '--runtime-file', str(ROOT / 'work/swarm/dashboard-build/runtime.json')]
    if thread_id:
        command += ['--thread-id', thread_id]
    if since:
        command += ['--since', since]
    if args.source != 'auto':
        command += ['--source', args.source]
    return subprocess.call(command, cwd=ROOT)


if __name__ == '__main__':
    raise SystemExit(main())
