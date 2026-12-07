"""Run isolated f6fc774 replicas using the original model harness and recovery broker."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import uuid

HERE = Path(__file__).resolve().parent
REC = HERE.parent / 'recovery'
sys.path.insert(0, str(REC))
from run import BASE, SPEC, git, model
from fixture import sha, write

PROTOCOL = json.loads((HERE/'protocol.json').read_bytes())
ROOT = HERE.parents[1]
FOCUS_BASE = 'Use only the repository tools in this isolated workspace. Perform the assignment and return a JSON handoff.'


def snapshot(repo, arm, domain):
    repo.mkdir()
    raw = subprocess.check_output(['git','-C',ROOT,'archive',PROTOCOL['baseline']])
    with tarfile.open(fileobj=io.BytesIO(raw)) as bundle:
        bundle.extractall(repo)
    if arm != 'A':
        for path in [*repo.rglob('*.md'), repo/'agents/openai.yaml']:
            if arm != 'B' or path.relative_to(repo).as_posix() not in domain:
                path.unlink()
        if arm != 'D':
            (repo/'AGENTS.md').write_text(SPEC['minimal_root']+'\n')
    git(repo,'init','-q')
    git(repo,'add','-f','.')
    git(repo,'-c','user.name=Study','-c','user.email=study@localhost','commit','-qm','Snapshot')
    return git(repo,'rev-parse','HEAD')


def trial(dest, task, arm):
    out = dest/uuid.uuid4().hex[:12]
    out.mkdir()
    repo = out/'repository'
    recovery = task == 'recovery'
    commit = snapshot(repo, arm, SPEC['domain'] if recovery else PROTOCOL['domain_focus'])
    if recovery:
        subprocess.run([sys.executable,str(REC/'seed.py'),str(repo),str(out)],check=True)
    root = 'SKILL.md' if arm=='A' else 'AGENTS.md' if arm!='D' else None
    injection = (repo/root).read_text() if root else ''
    write(out/'assignment.json',{'arm':arm,'commit':commit,'injected':root,'root_hash':sha(injection.encode())})
    assert not git(repo,'status','--porcelain')
    host = REC/'host.py' if recovery else HERE/'host.py'
    code = model(repo,out,SPEC['worker'],SPEC['task'] if recovery else PROTOCOL['task_focus'],
                 injection,repo,base_text=BASE if recovery else FOCUS_BASE,
                 broker=[str(host),str(repo),str(out)],timeout=900)
    print(task,out.name,code,flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('task', choices=['recovery','focus'])
    parser.add_argument('dest',type=Path)
    parser.add_argument('arms',nargs='*',choices=None)
    args = parser.parse_args()
    dest = args.dest.resolve()
    dest.mkdir(parents=True,exist_ok=bool(args.arms))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda arm:trial(dest,args.task,arm),args.arms or SPEC['schedule']))
