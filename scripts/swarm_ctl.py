#!/usr/bin/env python3
"""Unified /swarm runtime control plane: dynamic add, @mention post, model hot-swap, kill, and monitor."""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
import swarm_events  # noqa: E402
import swarm_plan  # noqa: E402
import swarm_workspace  # noqa: E402
from swarm_bus import Bus, STUCK_NOTICE_STATES  # noqa: E402
from swarm_core import (  # noqa: E402
    CONTROL_STATUSES as MEMBER_STATUSES,
    MEMBER_ROLES,
    atomic_write_json,
    exclusive_file_lock,
)

MENTION_RE = re.compile(r'(?<![\w@])@([a-z0-9][a-z0-9_-]*|all)\b')


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def _ts(value):
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError, AttributeError):
        return 0.0


def _run_paths(workspace, run_id, events_file=None):
    ws_root = Path(workspace).resolve(strict=True)
    safe_id = swarm_workspace.safe_run_id(run_id)
    run_dir = ws_root / 'work' / 'swarm' / 'runs' / safe_id
    ev_file = Path(events_file).resolve() if events_file else (ws_root / 'work' / 'swarm' / 'events.jsonl')
    return ws_root, safe_id, run_dir, run_dir / 'state.json', run_dir / 'board.jsonl', ev_file


def _default_state(run_id, thread_id, events_file):
    return {
        'runId': run_id,
        'threadId': thread_id,
        'title': 'Swarm',
        'goal': '',
        'coordinatorModel': '',
        'defaultModel': '',
        'models': [],
        'suggestedModels': [],
        'eventsFile': str(events_file),
        'rootDeclared': False,
        'members': {},
        'updatedAt': now(),
    }


def _load_state(path, run_id, thread_id, events_file):
    if not path.is_file():
        return _default_state(run_id, thread_id, events_file)
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not isinstance(data.get('members'), dict):
        raise ValueError(f'corrupted swarm control state: {path}')
    return data


def _append_board(board_file, row):
    board_file.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n'
    with board_file.open('a', encoding='utf-8', newline='\n') as stream:
        stream.write(line)
        stream.flush()


def _emit_event(events_file, thread_id, run_id, event_type, ident, **fields):
    row = {'ts': now(), 'type': event_type, 'id': ident, 'rootId': thread_id, 'runId': run_id}
    for key, value in fields.items():
        if value is not None and value != '':
            row[key] = value
    swarm_events.append(events_file, row)


def _ensure_root_event(state, events_file):
    if state.get('rootDeclared'):
        return
    _emit_event(
        events_file,
        state['threadId'],
        state['runId'],
        'member',
        state['threadId'],
        name='root',
        role='coordinator',
        model=state.get('coordinatorModel', ''),
        brief=state.get('goal') or state.get('title') or 'Swarm',
    )
    state['rootDeclared'] = True


def _dismiss_dashboard_member(ws_root, thread_id, member_path):
    bus_dir = ws_root / 'work' / 'swarm' / 'board-bus'
    if not bus_dir.is_dir():
        return
    for cfg in bus_dir.glob('*/dashboards/*/dashboard-members.json'):
        try:
            data = json.loads(cfg.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get('threadId') != thread_id:
            continue
        members = data.get('members')
        if not isinstance(members, dict) or member_path not in members:
            continue
        entry = members[member_path]
        if isinstance(entry, dict) and entry.get('employment') != 'dismissed':
            entry['employment'] = 'dismissed'
            atomic_write_json(cfg, data)


def cmd_title(args):
    if args.caller != 'coordinator':
        raise ValueError('only the coordinator can set swarm title')
    ws_root, _, run_dir, state_file, board_file, ev_file = _run_paths(args.workspace, args.run_id, args.events_file)
    run_dir.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(run_dir / '.lock'):
        state = _load_state(state_file, args.run_id, args.thread_id, ev_file)
        state['title'] = args.title.strip()
        if args.goal is not None:
            state['goal'] = args.goal.strip()
        state['updatedAt'] = now()
        _ensure_root_event(state, ev_file)
        _append_board(board_file, {'at': state['updatedAt'], 'kind': 'title', 'from': 'coordinator',
                                   'title': state['title'], 'goal': state['goal']})
        _emit_event(ev_file, state['threadId'], state['runId'], 'message', state['threadId'],
                    kind='status', text=f'标题：{state["title"]}' + (f' · 目标：{state["goal"]}' if state['goal'] else ''))
        atomic_write_json(state_file, state)
        return {'ok': True, 'runId': state['runId'], 'title': state['title'], 'goal': state['goal']}


def cmd_models(args):
    _, _, run_dir, state_file, _, ev_file = _run_paths(args.workspace, args.run_id, args.events_file)
    run_dir.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(run_dir / '.lock'):
        state = _load_state(state_file, args.run_id, args.thread_id, ev_file)
        changed = False
        if args.register:
            merged = list(dict.fromkeys([*state.get('models', []), *args.register]))
            state['models'] = merged
            changed = True
        if args.suggest:
            state['suggestedModels'] = list(dict.fromkeys(args.suggest))
            state['models'] = list(dict.fromkeys([*state.get('models', []), *state['suggestedModels']]))
            changed = True
        if args.default:
            state['defaultModel'] = args.default
            if not state.get('coordinatorModel'):
                state['coordinatorModel'] = args.default
            state['models'] = list(dict.fromkeys([*state.get('models', []), args.default]))
            changed = True
        if changed:
            state['updatedAt'] = now()
            atomic_write_json(state_file, state)
        available = state['models'] if args.all else (state['suggestedModels'] or state['models'])
        return {'ok': True, 'models': available, 'allModels': state['models'],
                'defaultModel': state.get('defaultModel', '')}


def _register_member(
    ws_root, run_dir, board_file, ev_file, state,
    *, m_name, m_brief, role, stage, model, fork, ws_mode, base,
    caller, parent_id, parent_path, source_path, created_workspaces,
):
    """Allocate workspace, write brief, record state, and emit board/event entries."""
    ws_info = swarm_workspace.create_workspace(
        ws_root, state['runId'], m_name, mode=ws_mode, base=base, source_path=source_path
    )
    created_workspaces.append(m_name)
    member_path = f'{parent_path}/{m_name}'
    brief_file = run_dir / 'briefs' / f'{m_name}.md'
    brief_file.parent.mkdir(parents=True, exist_ok=True)
    brief_lines = [
        f'# {m_name}',
        '',
        f'- 目标：{state.get("goal") or state.get("title")}',
        f'- 角色：{role}',
        f'- 父节点：{parent_id} ({parent_path})',
        f'- 工作区模式：{ws_mode}',
        f'- 工作区路径：{ws_info["path"]}',
    ]
    if model:
        brief_lines.append(f'- 模型：{model}')
    if fork:
        brief_lines.append(f'- 上下文分叉：{fork}')
    brief_lines += ['', '## 任务分配', '', m_brief, '']
    brief_file.write_text('\n'.join(brief_lines), encoding='utf-8', newline='\n')
    stamp = now()
    record = {
        'name': m_name,
        'path': member_path,
        'parent': parent_id,
        'addedBy': caller,
        'role': role,
        'stage': stage or '',
        'model': model,
        'modelHistory': [model] if model else [],
        'status': 'working',
        'workspaceMode': ws_mode,
        'workspacePath': ws_info['path'],
        'branch': ws_info.get('branch'),
        'fork': fork or '',
        'brief': m_brief[:500],
        'briefFile': str(brief_file),
        'createdAt': stamp,
        'lastActiveAt': stamp,
    }
    state['members'][m_name] = record
    _append_board(board_file, {
        'at': stamp, 'kind': 'brief', 'from': caller, 'to': [m_name],
        'text': f'@{m_name} {m_brief}', 'briefFile': str(brief_file),
    })
    _emit_event(
        ev_file, state['threadId'], state['runId'], 'member', m_name,
        parent=parent_id, name=m_name, path=member_path, role=role,
        model=model, brief=m_brief[:500],
        workspaceMode=ws_mode, workspacePath=ws_info['path'], fork=fork or '',
    )
    _emit_event(ev_file, state['threadId'], state['runId'], 'status', m_name,
                status='working', task=m_brief[:150])
    _emit_event(ev_file, state['threadId'], state['runId'], 'message', parent_id,
                to=[m_name], kind='assignment', text=f'@{m_name} {m_brief[:4500]}')
    return {
        'name': m_name,
        'path': member_path,
        'parent': parent_id,
        'model': model,
        'workspaceMode': ws_mode,
        'workspacePath': ws_info['path'],
        'briefFile': str(brief_file),
        'fork': fork or None,
    }


def validate_fork(members, role, source):
    if not source or source == 'coordinator':
        return
    if source not in members:
        raise ValueError(f'fork source {source} does not exist')
    if role != 'verifier':
        return
    seen = set()
    while source and source != 'coordinator':
        if source in seen or source not in members:
            raise ValueError('cannot establish verifier fork lineage')
        seen.add(source)
        record = members[source]
        if record.get('role') == 'worker':
            raise ValueError('verifier cannot fork from a worker session')
        source = record.get('fork')


def cmd_add(args):
    if args.n is not None and args.tasks:
        raise ValueError('specify either --n or --tasks, not both')
    if args.n is not None and args.n < 1:
        raise ValueError('--n must be >= 1')
    ws_root, _, run_dir, state_file, board_file, ev_file = _run_paths(args.workspace, args.run_id, args.events_file)
    run_dir.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(run_dir / '.lock'):
        state = _load_state(state_file, args.run_id, args.thread_id, ev_file)
        caller = args.caller
        if caller != 'coordinator':
            parent_rec = state['members'].get(caller)
            if not parent_rec or parent_rec['status'] == 'killed':
                raise ValueError(f'caller {caller} is not an active member')
            parent_id = caller
            parent_path = parent_rec['path']
            source_path = parent_rec['workspacePath']
        else:
            parent_id = state['threadId']
            parent_path = '/root'
            source_path = str(ws_root)

        validate_fork(state['members'], args.role, args.fork)

        if args.tasks:
            items = [(f'{args.name}-{i}', f'{args.brief.strip()}\n\n分片目标：{slice_target}')
                     for i, slice_target in enumerate(args.tasks, 1)]
        elif args.n is not None:
            items = [(f'{args.name}-{i}', args.brief.strip()) for i in range(1, args.n + 1)]
        else:
            items = [(args.name, args.brief.strip())]

        for m_name, _ in items:
            swarm_workspace.validate_member_name(m_name)
            if m_name in state['members']:
                raise ValueError(f'member {m_name} already exists (killed members cannot be reused; pick a new name)')

        resolved_model = args.model or state.get('defaultModel') or state.get('coordinatorModel') or ''
        _ensure_root_event(state, ev_file)
        created_workspaces = []
        added = []
        try:
            for m_name, m_brief in items:
                added.append(_register_member(
                    ws_root, run_dir, board_file, ev_file, state,
                    m_name=m_name, m_brief=m_brief, role=args.role, stage=args.stage,
                    model=resolved_model, fork=args.fork, ws_mode=args.workspace_mode, base=args.base,
                    caller=caller, parent_id=parent_id, parent_path=parent_path, source_path=source_path,
                    created_workspaces=created_workspaces,
                ))
        except BaseException:
            for m_name in reversed(created_workspaces):
                try:
                    swarm_workspace.cleanup_workspace(ws_root, state['runId'], m_name, force=True)
                except (OSError, ValueError):
                    pass
                state['members'].pop(m_name, None)
            raise
        state['updatedAt'] = now()
        atomic_write_json(state_file, state)
        return {'ok': True, 'runId': state['runId'], 'added': added}


def cmd_from_plan(args):
    """Bridge one wave from a gated plan.json into the unified runtime control plane."""
    ws_root, _, run_dir, state_file, board_file, ev_file = _run_paths(args.workspace, args.run_id, args.events_file)
    raw_plan = Path(args.plan)
    plan_file = raw_plan if raw_plan.is_absolute() else (ws_root / raw_plan)
    if not plan_file.is_file() and not raw_plan.is_absolute() and raw_plan.is_file():
        plan_file = raw_plan.resolve()
    plan = swarm_plan.load(plan_file)
    errors, warnings, layers = swarm_plan.validate(plan, solo=args.solo, workspace=ws_root, plan_path=plan_file,
                                                 clean_review=args.clean_review)
    if errors:
        raise ValueError(f'plan validation failed: {"; ".join(errors)}')
    if args.wave < 1 or args.wave > len(layers):
        raise ValueError(f'--wave {args.wave} out of range (1..{len(layers)})')

    run_dir.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(run_dir / '.lock'):
        state = _load_state(state_file, args.run_id, args.thread_id, ev_file)
        if plan.get('goal') and not state.get('goal'):
            state['goal'] = str(plan['goal']).strip()
            if state.get('title', 'Swarm') == 'Swarm':
                state['title'] = state['goal'][:40]
        _ensure_root_event(state, ev_file)

        wave_ids = layers[args.wave - 1]
        tasks_by_id = {t['id']: t for t in plan['tasks']}
        wave_tasks = sorted(
            (tasks_by_id[tid] for tid in wave_ids),
            key=lambda t: (len(swarm_plan.owner_path(t['owner']).split('/')), wave_ids.index(t['id'])),
        )
        created_workspaces = []
        added = []
        reused = []
        coordinator_tasks = []
        try:
            for task in wave_tasks:
                tid = task['id']
                opath = swarm_plan.owner_path(task['owner'])
                brief = swarm_plan.brief_text(plan, tid, plan_path=plan_file, workspace=ws_root)
                if opath == '/root':
                    coordinator_tasks.append({'taskId': tid, 'brief': brief})
                    continue
                parts = [p for p in opath.strip('/').split('/') if p]
                m_name = parts[-1]
                swarm_workspace.validate_member_name(m_name)
                caller = 'coordinator' if len(parts) <= 2 else parts[-2]
                role = 'verifier' if task.get('role') == 'reviewer' else 'worker'
                ws_mode = swarm_plan.task_workspace(task)
                resolved_model = swarm_plan.task_model(plan, task) or state.get('defaultModel') or state.get('coordinatorModel') or ''
                fork_from = task.get('fork', '')
                validate_fork(state['members'], role, fork_from)

                existing = state['members'].get(m_name)
                if existing:
                    if existing['status'] == 'killed':
                        raise ValueError(f'member {m_name} for task {tid} is killed and cannot be reused')
                    if existing['role'] != role:
                        raise ValueError(f'member {m_name} already has role {existing["role"]}; use a new owner for {role}')
                    if role == 'verifier':
                        if args.clean_review and existing.get('fork'):
                            raise ValueError(f'member {m_name} has inherited context; clean review needs a new owner')
                        validate_fork(state['members'], role, existing.get('fork'))
                    if existing['path'] != opath:
                        raise ValueError(f'member {m_name} path conflict: {existing["path"]} != {opath}')
                    stamp = now()
                    existing['status'] = 'working'
                    existing['stage'] = task.get('stage', existing.get('stage', ''))
                    existing['lastActiveAt'] = stamp
                    _append_board(board_file, {
                        'at': stamp, 'kind': 'post', 'from': caller, 'to': [m_name],
                        'text': f'@{m_name} [{tid}] {brief}',
                    })
                    _emit_event(ev_file, state['threadId'], state['runId'], 'status', m_name,
                                status='working', task=brief[:150])
                    _emit_event(ev_file, state['threadId'], state['runId'], 'message',
                                state['threadId'] if caller == 'coordinator' else caller,
                                to=[m_name], kind='assignment', text=f'@{m_name} {brief[:4500]}')
                    reused.append({'taskId': tid, 'name': m_name, 'path': existing['path'], 'role': role})
                    continue

                if caller != 'coordinator':
                    parent_rec = state['members'].get(caller)
                    if not parent_rec or parent_rec['status'] == 'killed':
                        raise ValueError(f'parent {caller} for task {tid} is not an active member')
                    parent_id = caller
                    parent_path = parent_rec['path']
                    source_path = parent_rec['workspacePath']
                else:
                    parent_id = state['threadId']
                    parent_path = '/root'
                    source_path = str(ws_root)

                info = _register_member(
                    ws_root, run_dir, board_file, ev_file, state,
                    m_name=m_name, m_brief=brief, role=role, stage=task.get('stage', ''),
                    model=resolved_model, fork=fork_from, ws_mode=ws_mode, base=args.base,
                    caller=caller, parent_id=parent_id, parent_path=parent_path, source_path=source_path,
                    created_workspaces=created_workspaces,
                )
                info['taskId'] = tid
                info['role'] = role
                added.append(info)
        except BaseException:
            for m_name in reversed(created_workspaces):
                try:
                    swarm_workspace.cleanup_workspace(ws_root, state['runId'], m_name, force=True)
                except (OSError, ValueError):
                    pass
                state['members'].pop(m_name, None)
            raise

        state['updatedAt'] = now()
        atomic_write_json(state_file, state)
        return {
            'ok': True,
            'runId': state['runId'],
            'wave': args.wave,
            'totalWaves': len(layers),
            'warnings': warnings,
            'added': added,
            'reused': reused,
            'coordinatorTasks': coordinator_tasks,
        }


def cmd_status(args):
    ws_root, _, run_dir, state_file, _, ev_file = _run_paths(args.workspace, args.run_id, args.events_file)
    if not state_file.is_file():
        return {'ok': True, 'runId': args.run_id, 'title': 'Swarm', 'goal': '', 'members': []}
    with exclusive_file_lock(run_dir / '.lock'):
        state = _load_state(state_file, args.run_id, args.thread_id, ev_file)
    ws_info = swarm_workspace.workspace_status(ws_root, state['runId']).get('members', {})
    members = []
    for name, rec in state['members'].items():
        if args.member and name != args.member:
            continue
        ws_entry = ws_info.get(name, {})
        members.append({
            'name': name,
            'path': rec['path'],
            'parent': rec['parent'],
            'addedBy': rec['addedBy'],
            'role': rec['role'],
            'model': rec.get('model', ''),
            'status': rec['status'],
            'workspaceMode': rec['workspaceMode'],
            'workspacePath': rec['workspacePath'],
            'unlanded': rec['status'] != 'killed' and rec['workspaceMode'] != 'inherit' and not ws_entry.get('landed', True),
            'dirtyFiles': ws_entry.get('dirtyFiles', []),
            'aheadCommits': ws_entry.get('aheadCommits', 0),
            'lastActiveAt': rec.get('lastActiveAt', ''),
        })
    if args.member and not members:
        raise ValueError(f'unknown member: {args.member}')
    return {
        'ok': True,
        'runId': state['runId'],
        'threadId': state['threadId'],
        'title': state.get('title', 'Swarm'),
        'goal': state.get('goal', ''),
        'coordinatorModel': state.get('coordinatorModel', ''),
        'members': members,
    }


def cmd_set_status(args):
    if args.status not in ('waiting', 'working', 'stopped'):
        raise ValueError('set-status only accepts waiting, working, or stopped (use kill for killed)')
    _, _, run_dir, state_file, _, ev_file = _run_paths(args.workspace, args.run_id, args.events_file)
    run_dir.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(run_dir / '.lock'):
        state = _load_state(state_file, args.run_id, args.thread_id, ev_file)
        rec = state['members'].get(args.name)
        if not rec:
            raise ValueError(f'unknown member: {args.name}')
        if rec['status'] == 'killed':
            raise ValueError(f'member {args.name} is killed and cannot be revived; add a new member instead')
        stamp = now()
        rec['status'] = args.status
        rec['lastActiveAt'] = stamp
        state['updatedAt'] = stamp
        _emit_event(ev_file, state['threadId'], state['runId'], 'status', args.name,
                    status=args.status, task=(args.task or '')[:150])
        atomic_write_json(state_file, state)
        return {'ok': True, 'name': args.name, 'status': args.status}


def cmd_post(args):
    text = args.text
    if args.text_file:
        text = Path(args.text_file).read_text(encoding='utf-8')
    if not text or not text.strip():
        raise ValueError('post requires non-empty --text or --text-file')
    ws_root, _, run_dir, state_file, board_file, ev_file = _run_paths(args.workspace, args.run_id, args.events_file)
    run_dir.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(run_dir / '.lock'):
        state = _load_state(state_file, args.run_id, args.thread_id, ev_file)
        sender = args.sender
        if sender not in ('coordinator', 'human'):
            srec = state['members'].get(sender)
            if not srec or srec['status'] == 'killed':
                raise ValueError(f'sender {sender} is not an active member')
            sender_id = sender
        else:
            sender_id = state['threadId'] if sender == 'coordinator' else 'human'

        raw_mentions = [m.removeprefix('@') for m in (args.mention or [])]
        raw_mentions.extend(match.group(1) for match in MENTION_RE.finditer(text))
        targets = []
        for token in raw_mentions:
            if token == 'all':
                for name, rec in state['members'].items():
                    if name != sender and rec['status'] != 'killed' and name not in targets:
                        targets.append(name)
                continue
            if token == 'coordinator':
                continue
            rec = state['members'].get(token)
            if not rec:
                raise ValueError(f'unknown mention target: {token}')
            if rec['status'] == 'killed':
                raise ValueError(f'cannot mention killed member {token}; add a new member instead')
            if token != sender and token not in targets:
                targets.append(token)

        _ensure_root_event(state, ev_file)
        stamp = now()
        wake_targets = []
        for target in targets:
            rec = state['members'][target]
            prev = rec['status']
            revived = prev == 'stopped'
            action = 'revive' if revived else ('wake' if prev == 'waiting' else 'notify')
            if prev in ('waiting', 'stopped'):
                rec['status'] = 'working'
                rec['lastActiveAt'] = stamp
                _emit_event(ev_file, state['threadId'], state['runId'], 'status', target,
                            status='working', task=('被 @提及唤醒' if not revived else '被 @提及复活'))
            wake_targets.append({'name': target, 'previousStatus': prev, 'action': action, 'revived': revived})

        attachments = []
        for raw_attach in args.attach or []:
            att = Path(raw_attach)
            if not att.is_absolute():
                att = ws_root / att
            resolved_att = att.resolve(strict=True)
            if not resolved_att.is_relative_to(ws_root) or not resolved_att.is_file():
                raise ValueError(f'attachment must be a regular file inside workspace: {raw_attach}')
            attachments.append(str(resolved_att))

        _append_board(board_file, {
            'at': stamp, 'kind': 'message', 'from': sender, 'to': targets,
            'text': text[:8000], 'attachments': attachments, 'wakeTargets': wake_targets,
        })
        _emit_event(ev_file, state['threadId'], state['runId'], 'message', sender_id,
                    to=targets, kind='message', text=text[:5000])
        state['updatedAt'] = stamp
        atomic_write_json(state_file, state)
        return {'ok': True, 'from': sender, 'to': targets, 'attachments': attachments, 'wakeTargets': wake_targets}


def cmd_model(args):
    if not args.reason.strip():
        raise ValueError('--reason is required for model switching')
    _, _, run_dir, state_file, board_file, ev_file = _run_paths(args.workspace, args.run_id, args.events_file)
    run_dir.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(run_dir / '.lock'):
        state = _load_state(state_file, args.run_id, args.thread_id, ev_file)
        caller = args.caller
        target = args.name or caller
        if caller != 'coordinator':
            crec = state['members'].get(caller)
            if not crec or crec['status'] == 'killed':
                raise ValueError(f'caller {caller} is not an active member')
            if target == 'coordinator':
                raise ValueError('permission denied: workers cannot switch coordinator model')
            trec = state['members'].get(target)
            if not trec or (target != caller and trec.get('addedBy') != caller):
                raise ValueError(f'permission denied: {caller} can only switch model of itself or helpers it added')

        _ensure_root_event(state, ev_file)
        stamp = now()
        if target == 'coordinator':
            prev = state.get('coordinatorModel', '')
            state['coordinatorModel'] = args.to
            state['models'] = list(dict.fromkeys([*state.get('models', []), args.to]))
            _emit_event(ev_file, state['threadId'], state['runId'], 'member', state['threadId'],
                        name='root', role='coordinator', model=args.to)
            _append_board(board_file, {'at': stamp, 'kind': 'model', 'from': caller, 'target': 'coordinator',
                                       'previousModel': prev, 'model': args.to, 'reason': args.reason.strip()})
            state['updatedAt'] = stamp
            atomic_write_json(state_file, state)
            return {'ok': True, 'target': 'coordinator', 'previousModel': prev, 'model': args.to,
                    'preservedConversation': True}

        rec = state['members'].get(target)
        if not rec:
            raise ValueError(f'unknown member: {target}')
        if rec['status'] != 'waiting':
            raise ValueError(f'cannot switch model for {target} in status {rec["status"]}; wait until waiting to preserve conversation')
        prev = rec.get('model', '')
        rec['model'] = args.to
        rec.setdefault('modelHistory', []).append(args.to)
        rec['lastActiveAt'] = stamp
        state['models'] = list(dict.fromkeys([*state.get('models', []), args.to]))
        _emit_event(ev_file, state['threadId'], state['runId'], 'member', target,
                    parent=rec['parent'], name=target, path=rec['path'], role=rec['role'], model=args.to)
        _append_board(board_file, {'at': stamp, 'kind': 'model', 'from': caller, 'target': target,
                                   'previousModel': prev, 'model': args.to, 'reason': args.reason.strip()})
        state['updatedAt'] = stamp
        atomic_write_json(state_file, state)
        return {'ok': True, 'target': target, 'previousModel': prev, 'model': args.to,
                'preservedConversation': True}


def cmd_kill(args):
    if args.name == 'coordinator':
        raise ValueError('cannot kill the coordinator')
    ws_root, _, run_dir, state_file, board_file, ev_file = _run_paths(args.workspace, args.run_id, args.events_file)
    run_dir.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(run_dir / '.lock'):
        state = _load_state(state_file, args.run_id, args.thread_id, ev_file)
        rec = state['members'].get(args.name)
        if not rec:
            raise ValueError(f'unknown member: {args.name}')
        if rec['status'] == 'killed':
            return {'ok': True, 'name': args.name, 'status': 'killed', 'idempotent': True}
        caller = args.caller
        if caller != 'coordinator' and rec.get('addedBy') != caller:
            raise ValueError(f'permission denied: {caller} can only kill helpers it added')
        cleanup = swarm_workspace.cleanup_workspace(ws_root, state['runId'], args.name, force=args.force)
        stamp = now()
        rec['status'] = 'killed'
        rec['killedAt'] = stamp
        rec['killedBy'] = caller
        rec['lastActiveAt'] = stamp
        # Killing a member must NOT kill helpers it added.
        surviving_helpers = []
        for other_name, other in state['members'].items():
            if other.get('addedBy') == args.name and other['status'] != 'killed':
                other['parentKilled'] = True
                surviving_helpers.append(other_name)
        _emit_event(ev_file, state['threadId'], state['runId'], 'status', args.name,
                    status='killed', task='成员已终止')
        _append_board(board_file, {'at': stamp, 'kind': 'kill', 'from': caller, 'target': args.name})
        _dismiss_dashboard_member(ws_root, state['threadId'], rec['path'])
        state['updatedAt'] = stamp
        atomic_write_json(state_file, state)
        return {'ok': True, 'name': args.name, 'status': 'killed', 'workspace': cleanup,
                'survivingHelpers': surviving_helpers}


def cmd_monitor(args):
    ws_root, _, run_dir, state_file, _, ev_file = _run_paths(args.workspace, args.run_id, args.events_file)
    state = _load_state(state_file, args.run_id, args.thread_id, ev_file) if state_file.is_file() else _default_state(
        args.run_id, args.thread_id, ev_file
    )
    now_ts = datetime.now(timezone.utc).timestamp()
    live = {name: rec for name, rec in state['members'].items() if rec['status'] != 'killed'}
    working = [name for name, rec in live.items() if rec['status'] == 'working']
    stalled_working = [
        name for name in working
        if now_ts - _ts(live[name].get('lastActiveAt')) >= args.stall_seconds
    ]
    ws_info = swarm_workspace.workspace_status(ws_root, state['runId']).get('members', {}) if live else {}
    unlanded = [
        name for name, rec in live.items()
        if rec['workspaceMode'] != 'inherit' and not ws_info.get(name, {}).get('landed', True)
    ]

    bus_tid = args.bus_thread_id or state['threadId']
    bus = Bus(ws_root, bus_tid)
    bus_backlog = {'pending': [], 'stuck': 0}
    stuck_jobs = []
    ready_jobs = []
    if bus.journal.exists() or (bus.root / 'pending.sqlite3').exists():
        bus_backlog = bus.backlog(limit=20, notice_filter='all')
        for job in bus_backlog['pending']:
            if job.get('notice') in STUCK_NOTICE_STATES:
                stuck_jobs.append(job)
            elif job.get('notice') == 'ready':
                ready_jobs.append(job)

    reasons = []
    nudge = None
    if stalled_working:
        reasons.append(f'working member(s) stalled >= {args.stall_seconds}s: {", ".join(stalled_working)}')
        nudge = stalled_working[0]
    if not working and (ready_jobs or stuck_jobs):
        reasons.append(f'no active workers while bus has {len(ready_jobs)} ready and {len(stuck_jobs)} stuck deliveries')
        if not nudge:
            nudge = 'coordinator'
    if not working and unlanded and all(live[n]['status'] in ('waiting', 'stopped') for n in unlanded):
        reasons.append(f'isolated workspaces have unlanded changes: {", ".join(unlanded)}')
        if not nudge:
            nudge = 'coordinator'

    return {
        'ok': True,
        'runId': state['runId'],
        'stalled': bool(reasons),
        'nudgeTarget': nudge,
        'reasons': reasons,
        'activeWorking': working,
        'stalledWorking': stalled_working,
        'unlandedWorkspaces': unlanded,
        'busReady': len(ready_jobs),
        'busStuck': len(stuck_jobs),
        'stuckJobs': stuck_jobs[:5],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', default='.')
    parser.add_argument('--run-id', default='default')
    parser.add_argument('--thread-id', default='root')
    parser.add_argument('--events-file')
    sub = parser.add_subparsers(dest='command', required=True)

    t = sub.add_parser('title')
    t.add_argument('--title', required=True)
    t.add_argument('--goal')
    t.add_argument('--caller', default='coordinator')

    m = sub.add_parser('models')
    m.add_argument('--register', nargs='+')
    m.add_argument('--suggest', nargs='+')
    m.add_argument('--default')
    m.add_argument('--all', action='store_true')

    a = sub.add_parser('add')
    a.add_argument('--name', required=True)
    a.add_argument('--brief', required=True)
    a.add_argument('--caller', default='coordinator')
    a.add_argument('--workspace-mode', choices=swarm_workspace.WORKSPACE_MODES, default='inherit')
    a.add_argument('--model', default='')
    a.add_argument('--fork', default='')
    a.add_argument('--role', choices=MEMBER_ROLES, default='worker')
    a.add_argument('--stage', default='')
    a.add_argument('--n', type=int)
    a.add_argument('--tasks', nargs='+')
    a.add_argument('--base', default='HEAD')

    s = sub.add_parser('status')
    s.add_argument('--member')

    ss = sub.add_parser('set-status')
    ss.add_argument('--name', required=True)
    ss.add_argument('--status', choices=('waiting', 'working', 'stopped'), required=True)
    ss.add_argument('--task', default='')

    p = sub.add_parser('post')
    p.add_argument('--sender', default='coordinator')
    p.add_argument('--text', default='')
    p.add_argument('--text-file')
    p.add_argument('--mention', action='append', default=[])
    p.add_argument('--attach', action='append', default=[])

    mod = sub.add_parser('model')
    mod.add_argument('--caller', default='coordinator')
    mod.add_argument('--name')
    mod.add_argument('--to', required=True)
    mod.add_argument('--reason', required=True)

    k = sub.add_parser('kill')
    k.add_argument('--caller', default='coordinator')
    k.add_argument('--name', required=True)
    k.add_argument('--force', action='store_true')

    mon = sub.add_parser('monitor')
    mon.add_argument('--stall-seconds', type=int, default=300)
    mon.add_argument('--bus-thread-id')

    fp = sub.add_parser('from-plan')
    fp.add_argument('plan', nargs='?', default='work/swarm/plan.json')
    fp.add_argument('--wave', type=int, default=1)
    fp.add_argument('--clean-review', action='store_true', help='require reviewers to start without a context fork')
    fp.add_argument('--solo', action='store_true')
    fp.add_argument('--base', default='HEAD')

    args = parser.parse_args(argv)
    handlers = {
        'title': cmd_title,
        'models': cmd_models,
        'add': cmd_add,
        'from-plan': cmd_from_plan,
        'status': cmd_status,
        'set-status': cmd_set_status,
        'post': cmd_post,
        'model': cmd_model,
        'kill': cmd_kill,
        'monitor': cmd_monitor,
    }
    try:
        result = handlers[args.command](args)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
