"""Offline check of the published treatment, read ranges, judgments and decision."""
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from focus_score import probes
from study import HERE, PROTOCOL, ROOT, git, sha, snapshot
from evaluate import decision

def read(path):
    return json.loads(path.read_bytes())


def changed_lines():
    baseline = PROTOCOL['baseline']
    delta = git(ROOT,'diff','--unified=0',baseline+'^',baseline)
    additions = {}
    for line in delta.splitlines():
        if line.startswith('+++ b/'):
            name=line[6:]
            additions[name]=[]
        elif line.startswith('@@'):
            start,count=re.search(r'\+(\d+)(?:,(\d+))? @@',line).groups()
            additions[name].extend(range(int(start),int(start)+int(count or 1)))
    return additions


def replay_focus(receipt):
    """Re-execute the published operations against a fresh baseline and frozen CSV."""
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        repo=folder/'repository'
        snapshot(repo,'D',[])
        requests=[{'jsonrpc':'2.0','id':i,'method':'tools/call',
                   'params':{'name':e['name'],'arguments':e['args']}}
                  for i,e in enumerate(receipt['operations'])]
        response=subprocess.run([sys.executable,str(HERE/'host.py'),str(repo),str(folder)],
            input=''.join(json.dumps(v)+'\n' for v in requests),text=True,capture_output=True,check=True)
        replies=[json.loads(s) for s in response.stdout.splitlines()]
        assert len(replies)==len(requests)
        for i,(reply,original) in enumerate(zip(replies,receipt['operations'])):
            assert reply['id']==i
            actual=json.loads(reply['result']['content'][0]['text'])
            assert actual==original['result'], (original['name'], actual, original['result'])
            assert sha(reply['result']['content'][0]['text'].encode())==original['response_hash']
        files=repo/'work/batch'
        products={n:read(files/(n+'.json')) for n in ('units','money','summary') if (files/(n+'.json')).is_file()}
        assert products==receipt['products']


def verify():
    sessions=[]
    common=set()
    summary={}
    lines=changed_lines()
    for task in ('focus','recovery'):
        base=HERE/'evidence'/task
        scores=read(base/'scores.json')
        traces=read(base/'reads.json')
        judge=read(base/'judgments.json')
        receipts=read(base/'receipts.json')
        blind=read(base/'blind.json')
        rows=scores['runs']
        assert judge['scores'].keys()==traces.keys()==receipts.keys()==blind.keys()==rows.keys()
        assert Counter(r['arm'] for r in rows.values())=={arm:3 for arm in 'ABCD'}
        assert decision(rows)==scores['decision']
        assert len({t['seed_hash'] for t in traces.values()})==1
        sessions.append(judge['session_hash'])
        coverage={}
        for alias,r in rows.items():
            t=traces[alias]
            assert t['arm']==r['arm'] and t['injected']=={'A':'SKILL.md','B':'AGENTS.md','C':'AGENTS.md','D':None}[r['arm']]
            common.add(t['common_hash'])
            sessions.append(t['session_hash'])
            if t['reviewer']:
                sessions.append(t['reviewer']['session_hash'])
            assert r['judge']==judge['scores'][alias]['points'] and r['total']==sum(r['probes']+r['judge'])
            if task=='focus':
                receipt=receipts[alias]
                replay_focus(receipt)
                assert probes(receipt['operations'],receipt['products'])==r['probes']
                assert blind[alias]['receipt']==[{'operation':e['name'],'request':e['args'],'response':e['result']}
                                                for e in receipt['operations']]
            else:
                assert r['probes']==blind[alias]['probes']
            coverage[alias]={'arm':r['arm'],'injected':t['injected'],
                'opened':sorted({v['path'] for v in t['reads'] if v['path'] in lines and
                    any(v.get('start',0)<=i<=v.get('end',0) for i in lines[v['path']])})}
        manuals={p for p in git(ROOT,'ls-tree','-r','--name-only',PROTOCOL['baseline'],'references').splitlines()
                 if p.endswith('.md')}
        opened={entry['path'] for t in traces.values() if t['arm']=='A' for entry in t['reads']}
        summary[task]={'decision':scores['decision'],'changed_line_reads':coverage,
                       'unopened_available_manuals_in_A':sorted(manuals-opened)}
    assert len(sessions)==len(set(sessions)) and len(common)==1
    summary['changed_baseline_lines']=lines
    summary['sessions']=len(sessions)
    return summary


if __name__=='__main__':
    actual=verify()
    path=HERE/'evidence/coverage.json'
    assert read(path)==actual
    print('Verified both scorecards, blind verdicts, read ranges and common code for 12 replicates.')
