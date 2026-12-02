#!/usr/bin/env python3
"""Isolated workspace management (inherit / share / branch) and land-before-kill checks."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
from swarm_core import WORKSPACE_MODES, exclusive_file_lock  # noqa: E402

MEMBER_NAME = re.compile(r'^[a-z0-9][a-z0-9_-]{0,23}$')
RESERVED_NAMES = frozenset({'all', 'coordinator'})


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def safe_run_id(run_id):
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError('run_id must be a non-empty string')
    slug = re.sub(r'[^A-Za-z0-9_-]', '_', run_id.strip())[:32] or 'run'
    digest = hashlib.sha256(run_id.encode('utf-8')).hexdigest()[:12]
    return f'{slug}-{digest}'


def validate_member_name(name):
    if not isinstance(name, str) or not MEMBER_NAME.fullmatch(name):
        raise ValueError('member name must be 1–24 chars of [a-z0-9_-] starting with a letter or digit')
    if name in RESERVED_NAMES or name.startswith('coordinator-'):
        raise ValueError(f'reserved member name: {name}')
    return name


def _run_git(cwd, *args):
    return subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True)


def _git_root(path):
    proc = _run_git(path, 'rev-parse', '--show-toplevel')
    if proc.returncode != 0:
        return None
    return Path(proc.stdout.strip()).resolve()


def _head_commit(repo, ref='HEAD'):
    proc = _run_git(repo, 'rev-parse', '--verify', ref)
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _dirty_files(repo):
    proc = _run_git(repo, 'status', '--porcelain')
    if proc.returncode != 0:
        raise ValueError(f'git status failed in {repo}: {proc.stderr.strip()}')
    files = []
    for line in proc.stdout.splitlines():
        if not line:
            continue
        item = line[3:].strip()
        if item.startswith('work/swarm/'):
            continue
        files.append(item)
    return files


def _registry_paths(workspace, run_id):
    ws_root = Path(workspace).resolve(strict=True)
    safe_id = safe_run_id(run_id)
    state_dir = ws_root / 'work' / 'swarm' / 'workspaces' / safe_id
    worktree_dir = ws_root / 'work' / 'swarm' / 'worktrees' / safe_id
    return ws_root, safe_id, state_dir, state_dir / 'registry.json', worktree_dir


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp) / path.name
        stage.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
        os.chmod(stage, 0o600)
        stage.replace(path)


def _load_registry(path, run_id):
    if not path.is_file():
        return {'runId': run_id, 'members': {}}
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not isinstance(data.get('members'), dict):
        raise ValueError(f'corrupted workspace registry: {path}')
    return data


def create_workspace(workspace, run_id, member, mode='inherit', base='HEAD', source_path=None):
    validate_member_name(member)
    if mode not in WORKSPACE_MODES:
        raise ValueError(f'workspace mode must be one of {WORKSPACE_MODES}')
    ws_root, safe_id, state_dir, reg_file, worktree_dir = _registry_paths(workspace, run_id)
    src = Path(source_path).resolve(strict=True) if source_path else ws_root
    if not src.is_dir():
        raise ValueError(f'source workspace must be a directory: {src}')
    state_dir.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(state_dir / '.lock'):
        registry = _load_registry(reg_file, run_id)
        existing = registry['members'].get(member)
        if existing and existing.get('status') == 'active':
            if existing.get('mode') == mode and (mode == 'inherit' or Path(existing['path']).is_dir()):
                return {'ok': True, 'idempotent': True, **existing}
            raise ValueError(f'member {member} already owns an active workspace ({existing.get("mode")})')
        if mode == 'inherit':
            entry = {
                'member': member,
                'mode': 'inherit',
                'path': str(src),
                'sourcePath': str(src),
                'branch': None,
                'baseCommit': None,
                'parentRepo': None,
                'status': 'active',
                'createdAt': now(),
            }
            registry['members'][member] = entry
            _atomic_write(reg_file, registry)
            return {'ok': True, 'idempotent': False, **entry}

        git_root = _git_root(src)
        if git_root is None:
            raise ValueError(f'git repository required for workspace mode {mode}: {src}')
        base_commit = _head_commit(git_root, base)
        if not base_commit:
            raise ValueError(f'cannot resolve base ref {base!r}; repository must have at least one commit')
        branch = f'swarm/{safe_id}/{member}'
        target = worktree_dir / member
        if target.exists():
            raise ValueError(f'isolated workspace path already exists: {target}')
        target.parent.mkdir(parents=True, exist_ok=True)
        if mode == 'share':
            proc = _run_git(git_root, 'worktree', 'add', '-b', branch, str(target), base_commit)
            if proc.returncode != 0:
                raise ValueError(f'git worktree add failed: {proc.stderr.strip()}')
        else:
            clone = subprocess.run(
                ['git', 'clone', '--local', '--no-hardlinks', str(git_root), str(target)],
                capture_output=True, text=True,
            )
            if clone.returncode != 0:
                raise ValueError(f'git clone failed: {clone.stderr.strip()}')
            checkout = _run_git(target, 'checkout', '-b', branch, base_commit)
            if checkout.returncode != 0:
                shutil.rmtree(target, ignore_errors=True)
                raise ValueError(f'git checkout -b failed in clone: {checkout.stderr.strip()}')
        entry = {
            'member': member,
            'mode': mode,
            'path': str(target.resolve()),
            'sourcePath': str(src),
            'branch': branch,
            'baseCommit': base_commit,
            'parentRepo': str(git_root),
            'status': 'active',
            'createdAt': now(),
        }
        registry['members'][member] = entry
        _atomic_write(reg_file, registry)
        return {'ok': True, 'idempotent': False, **entry}


def _inspect_entry(entry):
    mode = entry.get('mode', 'inherit')
    if entry.get('status') != 'active':
        return {**entry, 'dirtyFiles': [], 'aheadCommits': 0, 'landed': True}
    if mode == 'inherit':
        return {**entry, 'dirtyFiles': [], 'aheadCommits': 0, 'landed': True}
    target = Path(entry['path'])
    if not target.is_dir():
        return {**entry, 'missing': True, 'dirtyFiles': [], 'aheadCommits': 0, 'landed': False}
    dirty = _dirty_files(target)
    branch = entry['branch']
    base_commit = entry['baseCommit']
    parent_repo = Path(entry['parentRepo'])
    repo = target if mode == 'branch' else parent_repo
    ahead_proc = _run_git(repo, 'rev-list', '--count', f'{base_commit}..{branch}')
    ahead = int(ahead_proc.stdout.strip()) if ahead_proc.returncode == 0 and ahead_proc.stdout.strip().isdigit() else 0
    branch_head = _head_commit(repo, branch)
    if dirty:
        landed = False
    elif ahead == 0:
        landed = True
    elif entry.get('landedCommit') == branch_head and branch_head is not None:
        landed = True
    elif branch_head and _head_commit(parent_repo, branch_head):
        anc = _run_git(parent_repo, 'merge-base', '--is-ancestor', branch_head, 'HEAD')
        landed = anc.returncode == 0
    else:
        landed = False
    return {**entry, 'dirtyFiles': dirty, 'aheadCommits': ahead, 'headCommit': branch_head, 'landed': landed}


def workspace_status(workspace, run_id, member=None):
    _, _, state_dir, reg_file, _ = _registry_paths(workspace, run_id)
    if member is not None:
        validate_member_name(member)
    if not reg_file.is_file():
        return {'ok': True, 'runId': run_id, 'members': {}}
    with exclusive_file_lock(state_dir / '.lock'):
        registry = _load_registry(reg_file, run_id)
        if member is not None:
            if member not in registry['members']:
                raise ValueError(f'unknown workspace member: {member}')
            return {'ok': True, 'runId': run_id, 'member': _inspect_entry(registry['members'][member])}
        return {'ok': True, 'runId': run_id,
                'members': {name: _inspect_entry(entry) for name, entry in registry['members'].items()}}


def land_workspace(workspace, run_id, member, into=None, strategy='merge'):
    validate_member_name(member)
    if strategy not in ('merge', 'ff-only'):
        raise ValueError('strategy must be merge or ff-only')
    _, _, state_dir, reg_file, _ = _registry_paths(workspace, run_id)
    state_dir.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(state_dir / '.lock'):
        registry = _load_registry(reg_file, run_id)
        entry = registry['members'].get(member)
        if not entry or entry.get('status') != 'active':
            raise ValueError(f'no active workspace for member {member}')
        mode = entry['mode']
        if mode == 'inherit':
            return {'ok': True, 'member': member, 'mode': 'inherit', 'landed': True, 'changed': False}
        info = _inspect_entry(entry)
        if info.get('missing'):
            raise ValueError(f'isolated workspace directory is missing: {entry["path"]}')
        if info['dirtyFiles']:
            raise ValueError(f'uncommitted changes in {member} workspace ({", ".join(info["dirtyFiles"][:5])}); commit before landing')
        target = Path(entry['path'])
        parent_repo = Path(entry['parentRepo'])
        branch = entry['branch']
        branch_head = info['headCommit']
        if info['aheadCommits'] == 0:
            entry['landedCommit'] = branch_head
            entry['landedAt'] = now()
            _atomic_write(reg_file, registry)
            return {'ok': True, 'member': member, 'mode': mode, 'landed': True, 'changed': False, 'commit': branch_head}
        if into:
            cur = _run_git(parent_repo, 'rev-parse', '--abbrev-ref', 'HEAD')
            if cur.returncode != 0 or cur.stdout.strip() != into:
                co = _run_git(parent_repo, 'checkout', into)
                if co.returncode != 0:
                    raise ValueError(f'cannot switch parent repo to {into}: {co.stderr.strip()}')
        if mode == 'branch':
            fetch = _run_git(parent_repo, 'fetch', str(target), f'{branch}:{branch}')
            if fetch.returncode != 0:
                raise ValueError(f'git fetch from clone failed: {fetch.stderr.strip()}')
        merge_args = ['merge', '--ff-only', branch] if strategy == 'ff-only' else ['merge', '--no-edit', branch]
        merge = _run_git(parent_repo, *merge_args)
        if merge.returncode != 0:
            conflicts_proc = _run_git(parent_repo, 'diff', '--name-only', '--diff-filter=U')
            conflicts = [line.strip() for line in conflicts_proc.stdout.splitlines() if line.strip()]
            if _head_commit(parent_repo, 'MERGE_HEAD'):
                _run_git(parent_repo, 'merge', '--abort')
            detail = f'conflicts: {", ".join(conflicts)}' if conflicts else (merge.stderr.strip() or merge.stdout.strip())
            raise ValueError(f'land failed for {member}: {detail}')
        new_head = _head_commit(parent_repo, 'HEAD')
        entry['landedCommit'] = branch_head
        entry['mergedIntoCommit'] = new_head
        entry['landedAt'] = now()
        _atomic_write(reg_file, registry)
        return {'ok': True, 'member': member, 'mode': mode, 'landed': True, 'changed': True,
                'sourceCommit': branch_head, 'commit': new_head}


def cleanup_workspace(workspace, run_id, member, force=False):
    validate_member_name(member)
    _, _, state_dir, reg_file, worktree_dir = _registry_paths(workspace, run_id)
    if not reg_file.is_file():
        return {'ok': True, 'member': member, 'status': 'removed', 'idempotent': True}
    with exclusive_file_lock(state_dir / '.lock'):
        registry = _load_registry(reg_file, run_id)
        entry = registry['members'].get(member)
        if not entry:
            return {'ok': True, 'member': member, 'status': 'removed', 'idempotent': True}
        if entry.get('status') == 'removed':
            return {'ok': True, 'member': member, 'status': 'removed', 'idempotent': True}
        mode = entry.get('mode', 'inherit')
        if mode in ('share', 'branch'):
            info = _inspect_entry(entry)
            if not force and not info.get('missing') and (info['dirtyFiles'] or not info['landed']):
                raise ValueError(
                    f'workspace {member} has unlanded changes (dirty={len(info["dirtyFiles"])}, '
                    f'ahead={info["aheadCommits"]}); land before kill/cleanup or pass --force'
                )
            target = Path(entry['path'])
            parent_repo = Path(entry['parentRepo'])
            branch = entry['branch']
            if mode == 'share':
                if target.exists():
                    rem = _run_git(parent_repo, 'worktree', 'remove', '--force', str(target))
                    if rem.returncode != 0:
                        shutil.rmtree(target, ignore_errors=True)
                        _run_git(parent_repo, 'worktree', 'prune')
                else:
                    _run_git(parent_repo, 'worktree', 'prune')
            else:
                if target.exists():
                    shutil.rmtree(target)
            if branch and _head_commit(parent_repo, f'refs/heads/{branch}'):
                _run_git(parent_repo, 'branch', '-D', branch)
            if worktree_dir.is_dir() and not any(worktree_dir.iterdir()):
                worktree_dir.rmdir()
        entry['status'] = 'removed'
        entry['removedAt'] = now()
        _atomic_write(reg_file, registry)
        return {'ok': True, 'member': member, 'mode': mode, 'status': 'removed', 'idempotent': False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--workspace', default='.')
    common.add_argument('--run-id', required=True)

    c = sub.add_parser('create', parents=[common])
    c.add_argument('--member', required=True)
    c.add_argument('--mode', choices=WORKSPACE_MODES, default='inherit')
    c.add_argument('--base', default='HEAD')
    c.add_argument('--source-path')

    s = sub.add_parser('status', parents=[common])
    s.add_argument('--member')

    l = sub.add_parser('land', parents=[common])
    l.add_argument('--member', required=True)
    l.add_argument('--into')
    l.add_argument('--strategy', choices=('merge', 'ff-only'), default='merge')

    k = sub.add_parser('cleanup', parents=[common])
    k.add_argument('--member', required=True)
    k.add_argument('--force', action='store_true')

    args = parser.parse_args(argv)
    try:
        if args.command == 'create':
            result = create_workspace(args.workspace, args.run_id, args.member, args.mode, args.base, args.source_path)
        elif args.command == 'status':
            result = workspace_status(args.workspace, args.run_id, args.member)
        elif args.command == 'land':
            result = land_workspace(args.workspace, args.run_id, args.member, args.into, args.strategy)
        else:
            result = cleanup_workspace(args.workspace, args.run_id, args.member, args.force)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
