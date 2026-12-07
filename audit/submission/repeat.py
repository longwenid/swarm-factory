"""Replicate the f6fc774 empty-root recovery arm with the shipped batch implementation."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'rules'))
from study import BASE, REC, ROOT, SPEC, git, model, sha, snapshot, write


def trial(dest, *, task=SPEC['task'], broker=HERE/'broker.py', observe_stop=False):
    out = dest / uuid.uuid4().hex[:12]
    out.mkdir()
    repo = out / 'repository'
    snapshot(repo, 'D', [])
    subprocess.run([sys.executable, str(REC/'seed.py'), str(repo), str(out)], check=True)
    shutil.copyfile(ROOT/'scripts/swarm_batch.py', repo/'scripts/swarm_batch.py')
    git(repo, 'add', 'scripts/swarm_batch.py')
    git(repo, '-c', 'user.name=Study', '-c', 'user.email=study@localhost', 'commit', '-qm', 'Batch interface')
    assert not git(repo, 'status', '--porcelain')
    write(out/'assignment.json', {'arm':'D', 'commit':git(repo,'rev-parse','HEAD'),
                                   'injected':None, 'root_hash':sha(b'')})
    with tempfile.TemporaryDirectory() as scratch:
        preflight = subprocess.run([sys.executable, str(HERE/'stop.py'), str(repo), scratch],
                                   input=b'{"hook_event_name":"Stop","last_assistant_message":"probe"}',
                                   capture_output=True, check=True)
        assert json.loads(preflight.stdout) == {
            'decision':'block', 'reason':'final handoff requires a verified sealed receipt'}
    stop = [sys.executable, str(HERE/'stop.py'), str(repo), str(out)]
    if observe_stop:
        stop.append('--observe')
    code = model(repo, out, SPEC['worker'], task, '', repo, base_text=BASE,
                 broker=[str(broker), str(repo), str(out)], timeout=900,
                 stop_command=stop)
    # Preserve the unmodified receiver journal and audit every worker call, including local rejection.
    if (out/'actions.jsonl').exists():
        os.rename(out/'actions.jsonl', out/'host-actions.jsonl')
        os.rename(out/'client-actions.jsonl', out/'actions.jsonl')
    if not (out/'submissions.jsonl').is_file() or (out/'hook-error.log').exists():
        raise RuntimeError(f'{out.name}: no working publication hook')
    print(out.name, code, flush=True)


if __name__ == '__main__':
    dest = Path(sys.argv[1]).resolve()
    dest.mkdir(parents=True, exist_ok=False)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(trial, [dest] * 3))
