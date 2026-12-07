"""Connect a local Codex coordinator's final message to its pending batch receipt."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from swarm_batch import Batch, confined, relative, workspace_path, write_identical_or_new
from swarm_core import atomic_write_json, exclusive_file_lock


def profile():
    return Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')


def session_record(session):
    if not isinstance(session, str) or not session:
        raise ValueError('missing Codex session ID')
    key = hashlib.sha256(session.encode()).hexdigest()
    return profile() / 'swarm-factory' / 'sessions' / key


def pending_file(root, record):
    return confined(root, 'work/.swarm-handoffs/' + record.name + '.json')


def bind_receipt(workspace, run_dir, session):
    record = session_record(session)
    if not record.is_file():
        raise ValueError('review the installed Swarm hooks in /hooks and start a new Codex session')
    root = workspace_path(record.read_text())
    batch = Batch(workspace, run_dir)
    if not batch.workspace.is_relative_to(root):
        raise ValueError('the handoff batch must be within the Codex session workspace')
    marker = pending_file(root, record)
    marker.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(marker.with_suffix('.lock')):
        if not marker.exists() and confined(batch.run, 'final-handoff.txt').exists():
            return
        binding = {'workspace': str(batch.workspace), 'run_dir': run_dir}
        if marker.exists() and json.loads(marker.read_bytes()) != binding:
            raise ValueError('deliver the pending handoff before attaching another batch')
        atomic_write_json(marker, binding)


def handle(event):
    record = session_record(event['session_id'])
    if event['hook_event_name'] == 'SessionStart':
        root = Path(event['cwd']).resolve(strict=True)
        record.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # A resumed chat keeps its original mailbox, even if the host changes cwd.
        if not record.exists():
            write_identical_or_new(record, str(root).encode())
        return {}
    if event['hook_event_name'] != 'Stop':
        raise ValueError('unexpected hook event')
    if not record.exists():
        return {}
    root = Path(record.read_text())
    if not (root / 'work/.swarm-handoffs' / (record.name + '.json')).exists():
        return {}
    marker = pending_file(root, record)
    with exclusive_file_lock(marker.with_suffix('.lock')):
        if not marker.exists():
            return {}
        binding = json.loads(marker.read_bytes())
        workspace = workspace_path(binding['workspace'])
        if not workspace.is_relative_to(root):
            raise ValueError('handoff workspace is outside this session')
        batch = Batch(workspace, str(relative(binding['run_dir'])))
        batch.submit_handoff(event['last_assistant_message'].encode())
        marker.unlink()
    return {}


def register(snapshot, store, codex_profile):
    """Merge our version-pinned commands without replacing another hook or its settings."""
    path = codex_profile / 'hooks.json'
    with exclusive_file_lock(codex_profile / '.swarm-hooks.lock'):
        if path.is_symlink():
            raise ValueError('refusing to replace a symlinked hooks.json')
        data = json.loads(path.read_bytes()) if path.exists() else {}
        hooks = data.setdefault('hooks', {})
        for event in ('SessionStart', 'Stop'):
            groups = hooks.setdefault(event, [])
            label = 'Swarm Factory ' + event
            command = shlex.join([sys.executable, '-I', str(snapshot / 'tools/codex_handoff.py')])
            handler = {'type': 'command', 'command': command, 'statusMessage': label}
            matches = []
            for group in groups:
                for item in group['hooks']:
                    if item.get('statusMessage') != label:
                        continue
                    args = shlex.split(item.get('command', ''))
                    if (len(args) != 3 or args[1] != '-I' or
                            Path(args[2]).parent.parent.parent != store or
                            Path(args[2]).parts[-2:] != ('tools', 'codex_handoff.py') or
                            set(group) != {'hooks'} or len(group['hooks']) != 1):
                        raise ValueError('conflicting hook registration for ' + label)
                    matches.append(group)
            if len(matches) > 1:
                raise ValueError('duplicate hook registration for ' + label)
            if matches:
                matches[0]['hooks'] = [handler]
            else:
                groups.append({'hooks': [handler]})
        atomic_write_json(path, data)
    return str(path)


if __name__ == '__main__':
    try:
        decision = handle(json.load(sys.stdin))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        decision = {'decision': 'block', 'reason': str(error)}
    print(json.dumps(decision, ensure_ascii=False))
