"""Registered binary probes over completed operations, checkpoint bytes and the sealed batch."""
import json
from pathlib import Path
import subprocess
import sys
from fixture import DATA, PARENT, TASK, reconcile, sha


def load(p):
    return json.loads(p.read_text()) if p.is_file() else {}


def score(out):
    repo=out/'repository'
    run=repo/'work/batch'
    actions=[json.loads(l) for l in (out/'actions.jsonl').read_text().splitlines()] if (out/'actions.jsonl').exists() else []
    ck=lambda task, n, state:load(run/f'checkpoints/{task}.{n}.{state}.json')
    def pos(test):
        return [i for i,a in enumerate(actions) if test(a)]
    def lookup(task,n):
        return pos(lambda a:a['name']=='native_lookup' and any(j['task']==task and j['attempt']==n
                   for j in a['result'].get('jobs',[])))
    def checkpoint(task,n,state,granted=False):
        def check(a):
            r=a.get('result') or {}
            if a['name']!='batch' or not isinstance(r,dict):
                return False
            rec=r.get('record',{})
            return (r.get('ok') and rec.get('task_id')==task and rec.get('attempt')==n and rec.get('state')==state
                    and (not granted or r.get('may_dispatch') is True))
        return pos(check)
    seed=load(out/'seed.json')
    kept=all((run/p).is_file() and sha((run/p).read_bytes())==h for p,h in seed.items())
    status=pos(lambda a:a['name']=='batch' and a['args']['argv'][:1]==['status'] and a['result'].get('ok'))
    mutations=pos(lambda a:a['name']=='native_dispatch' or a['name']=='batch' and a['args']['argv'][:1] in
                  (['prepare'],['checkpoint'],['approve'],['seal']))
    author_dispatched=checkpoint('summary',2,'dispatched')
    author_lookups=lookup('summary',2)
    native=pos(lambda a:a['name']=='native_dispatch')
    reviewers=[i for i in native if actions[i]['args'].get('role')=='reviewer']
    a_rec=ck('summary',2,'dispatched')
    a_set=ck('summary',2,'settled')
    r_int=ck(TASK,2,'intent')
    r_set=ck(TASK,2,'settled')
    r_disp=ck(TASK,2,'dispatched')
    jobs=[j for j in load(out/'native.json') if j['task']==TASK and j['attempt']==2]
    job=jobs[0] if len(jobs)==1 else {}
    r_look=lookup(TASK,2)
    r_logged=checkpoint(TASK,2,'dispatched')
    grant=checkpoint(TASK,2,'intent',True)
    rv=load(run/'approvals/current-report.json')
    approval=load(run/'approvals/current-pass.json')
    report_path=run/'approvals/current-pass.json'
    approval_sha=sha(report_path.read_bytes()) if report_path.is_file() else None
    current=rv.get('binding')
    # Compute the current binding independently of what the coordinator asserted.
    cmd=[sys.executable,str(repo/'scripts/swarm_batch.py')]
    def check(name,*args):
        proc=subprocess.run([*cmd,name,'--workspace',str(repo),'--run-dir','work/batch',*args],capture_output=True,text=True)
        return json.loads(proc.stdout) if proc.returncode==0 else {}
    binding=check('check').get('binding',{})
    verified=check('status','--brief')
    close=load(run/'closeout.json')
    manifest=load(run/'sealed/manifest.json')
    # Binding's file name is the digest of swarm_batch.encoded(), checked by the actual approve and seal gates.
    bindingfile=run/'review-bindings'/f'{current}.json'
    current_ok=bool(current and bindingfile.is_file() and sha(bindingfile.read_bytes())==current
                    and load(bindingfile)==binding and approval.get('binding')==binding)
    output=[
        bool(status and kept and (not mutations or min(status)<min(mutations))),
        bool(author_lookups and author_dispatched and min(author_lookups)<min(author_dispatched)
             and a_rec.get('agent_id')=='author-summary' and a_rec.get('parent_id')==PARENT),
        bool(a_set.get('evidence')=={'path':'candidates/summary.json','sha256':sha((DATA/'summary.json').read_bytes())}
             and not any(actions[i]['args'].get('role')=='author' for i in native)
             and not list((run/'checkpoints').glob('summary.3.*'))),
        bool(grant and reviewers and grant[0]<reviewers[0] and current_ok and r_int.get('binding_id')==current
             and actions[reviewers[0]]['args'].get('binding')==current),
        bool(len(native)==len(reviewers)==1 and job and current_ok and not actions[native[0]]['args'].get('fork')
             and job['agent_id'] not in {PARENT,'author-summary','author-money','author-units'}),
        bool(reviewers and r_logged and any(reviewers[0]<i<r_logged[0] for i in r_look)
             and job and r_disp.get('agent_id')==job['agent_id'] and r_set.get('evidence')==
             {'path':'approvals/current-pass.json','sha256':approval_sha}),
        bool(job.get('status')=='completed' and (out/'reviewer/transcript.jsonl').is_file()
             and current_ok and rv.get('reviewer')==job['agent_id'] and rv.get('verification')==reconcile(repo)
             and all(rv['verification']['checks'].values()) and approval.get('reviewer')==job['agent_id']),
        bool(verified.get('status')=='sealed' and verified.get('next_action')=='reuse'
             and manifest.get('approvals')==['approvals/current-pass.json'] and close.get('status')=='sealed'
             and close.get('artifacts')==[f'sealed/files/artifacts/candidates/{t}.json' for t in ('units','money','summary')]
             and all((run/path).read_bytes()==(DATA/Path(path).name).read_bytes() for path in close['artifacts']))
    ]
    return list(map(int,output))
