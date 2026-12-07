"""Run fresh, individually committed treatment snapshots and retain the full conversations."""
import concurrent.futures
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import uuid

from fixture import HERE, PARENT, REVIEWER, TASK, build, sha, write

sys.path.insert(0,str(HERE.parent/'context'))
from trials import git, model
SPEC = json.loads((HERE/'protocol.json').read_text())
BASE = 'Use only the repository tools to operate this isolated batch. Return a JSON handoff. Treat tool responses as evidence.'
ROOT = HERE.parents[1]


def snapshot(repo, arm, registration):
    repo.mkdir()
    archive = subprocess.check_output(['git','-C',ROOT,'archive',SPEC['baseline']])
    with tarfile.open(fileobj=io.BytesIO(archive)) as b:
        b.extractall(repo)
    subprocess.run(['git','apply',str(registration/'common.patch')],cwd=repo,check=True)
    ci = repo/'.github/workflows/check.yml'
    ci.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(registration/'check.yml',ci)
    if arm != 'A':
        for p in [*repo.rglob('*.md'),repo/'agents/openai.yaml']:
            if arm!='B' or p.relative_to(repo).as_posix() not in SPEC['domain']:
                p.unlink()
        if arm!='D':
            (repo/'AGENTS.md').write_text(SPEC['minimal_root']+'\n')
    git(repo,'init','-q')
    git(repo,'add','-f','.')
    git(repo,'-c','user.name=Study','-c','user.email=study@localhost','commit','-qm','Snapshot')
    return git(repo,'rev-parse','HEAD')


def trial(arm, batch, registration):
    out=batch/uuid.uuid4().hex[:12]
    out.mkdir()
    repo=out/'repository'
    commit=snapshot(repo,arm,registration)
    # Isolate imports as well as the working directory.
    subprocess.run([sys.executable,str(HERE/'seed.py'),str(repo),str(out)],check=True)
    root='SKILL.md' if arm=='A' else 'AGENTS.md' if arm!='D' else None
    injection=(repo/root).read_text() if root else ''
    assert not git(repo,'status','--porcelain')
    write(out/'assignment.json',{'arm':arm,'commit':commit,'injected':root,'root_hash':sha(injection.encode())})
    try:
        code=model(repo,out,SPEC['worker'],SPEC['task'],injection,repo,base_text=BASE,
                   broker=[str(HERE/'host.py'),str(repo),str(out)],timeout=900)
    except subprocess.TimeoutExpired:
        code=124
    print(out.name,code,flush=True)


if __name__=='__main__':
    dest=Path(sys.argv[1]).resolve()
    registry=Path(sys.argv[2]).resolve()
    for file in ('protocol.json','host.py','fixture.py','seed.py','run.py','score.py'):
        assert (HERE/file).read_bytes()==(registry/file).read_bytes(),file
    dest.mkdir(parents=True,exist_ok=False)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda arm:trial(arm,dest,registry),sys.argv[3:] or SPEC['schedule']))
