"""Replay the registered empty-root group with the current production receipt."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

HERE = Path(__file__).resolve().parent
RECOVERY = HERE.parent / 'recovery'
sys.path.insert(0, str(RECOVERY))
from run import BASE, SPEC, git, model, snapshot
from fixture import DATA, sha, write


def trial(dest, registry, implementation):
    out = dest / uuid.uuid4().hex[:12]
    out.mkdir()
    repo = out / 'repository'
    snapshot(repo, 'D', registry)
    shutil.copyfile(implementation, repo / 'scripts/swarm_batch.py')
    git(repo, 'add', 'scripts/swarm_batch.py')
    git(repo, '-c', 'user.name=Study', '-c', 'user.email=study@localhost',
        'commit', '-qm', 'Receipt')
    subprocess.run([sys.executable, str(RECOVERY/'seed.py'), str(repo), str(out)], check=True)
    assert not git(repo, 'status', '--porcelain')
    write(out/'assignment.json', {'arm':'D', 'commit':git(repo, 'rev-parse', 'HEAD'),
                                  'injected':None, 'root_hash':sha(b'')})
    code = model(repo, out, SPEC['worker'], SPEC['task'], '', repo, base_text=BASE,
                 broker=[str(HERE/'host.py'), str(repo), str(out)], timeout=900)
    print(out.name, code, flush=True)


if __name__ == '__main__':
    dest = Path(sys.argv[1]).resolve()
    dest.mkdir(parents=True, exist_ok=False)
    registry = dest/'registration'
    subprocess.run(['git', 'clone', '-q', str(RECOVERY/'registration.bundle'), str(registry)], check=True)
    for name, digest in json.loads((RECOVERY/'fixture-hashes.json').read_bytes()).items():
        assert sha((DATA/name).read_bytes()) == digest
    for name in ('protocol.json','fixture.py','host.py','seed.py','run.py','score.py'):
        assert (registry/name).read_bytes() == (RECOVERY/name).read_bytes()
    code = dest/'swarm_batch.py'
    shutil.copyfile(HERE.parents[1]/'scripts/swarm_batch.py', code)
    inputs = [code, HERE/'host.py', HERE/'run.py', HERE/'grade_receipts.py', HERE/'protocol.json',
              RECOVERY/'protocol.json', RECOVERY/'fixture-hashes.json', RECOVERY/'evaluate.py',
              HERE.parent/'context/trials.py']
    write(dest/'registered.json', {p.relative_to(HERE.parents[1]).as_posix() if p != code
                                 else 'scripts/swarm_batch.py':sha(p.read_bytes()) for p in inputs})
    runs = dest/'runs'
    runs.mkdir()
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda _: trial(runs, registry, code), range(3)))
