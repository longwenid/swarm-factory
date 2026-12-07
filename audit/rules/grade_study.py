"""Validate the baseline trees and transcripts, then obtain independent blind scores."""
from collections import Counter
import json
from pathlib import Path
import re
import secrets
import sys
import tempfile
from unittest.mock import patch

from focus_score import artifacts, probes
from study import FOCUS_BASE, HERE, PROTOCOL, ROOT, SPEC, git, model, sha, write
import evaluate
from grade import parse


def verify_snapshot(run, domain):
    repo=run/'repository'
    assignment=json.loads((run/'assignment.json').read_bytes())
    arm=assignment['arm']
    def entries(folder, commit):
        return dict((path, info) for line in git(folder,'ls-tree','-r',commit).splitlines()
                    for info,path in [line.split('\t',1)])
    base=entries(ROOT,PROTOCOL['baseline'])
    docs={p for p in base if p.endswith('.md') or p=='agents/openai.yaml'}
    want={p:v for p,v in base.items() if arm=='A' or p not in docs or arm=='B' and p in domain}
    actual=entries(repo,'HEAD')
    if arm in ('B','C'):
        assert (repo/'AGENTS.md').read_text()==SPEC['minimal_root']+'\n'
        actual.pop('AGENTS.md')
    assert actual==want and len(git(repo,'rev-list','--parents','-n1','HEAD').split())==1
    injection=assignment['injected']
    assert injection==({'A':'SKILL.md','B':'AGENTS.md','C':'AGENTS.md','D':None}[arm])
    assert assignment['root_hash']==sha((repo/injection).read_bytes() if injection else b'')


def grade_focus(runs, dest, judge):
    # Reuse exactly the recovery auditor with this task's predeclared prompt and B resources.
    with patch.object(evaluate,'BASE',FOCUS_BASE), patch.object(evaluate,'SPEC',{
            **SPEC,'task':PROTOCOL['task_focus'],'domain':PROTOCOL['domain_focus']}):
        traces={r:evaluate.audit(r) for r in runs}
    assert Counter(t['arm'] for t in traces.values())==dict.fromkeys('ABCD',3)
    assert len({t['seed_hash'] for t in traces.values()})==len({t['common_hash'] for t in traces.values()})==1
    key={secrets.token_hex(5):r for r in runs}
    judge.mkdir(parents=True,exist_ok=False)
    write(judge/'key.json',{k:r.name for k,r in key.items()})
    blind, receipts, points = {},{},{}
    for k,r in key.items():
        log,outputs=artifacts(r)
        events=[e for e in log if e['name'] not in ('files','read')]
        answer=(r/'answer.txt').read_text()
        # Remove source citations and local identifiers while preserving observed measurements.
        answer=re.sub(r'(?:references|agents/zcode)/[\w.-]+\.md|(?:AGENTS|SKILL)\.md','[source]',answer)
        answer=answer.replace(str(r/'repository'),'[workspace]').replace(r.name,'[run]')
        blind[k]={'handoff':answer,'receipt':[{'operation':e['name'],'request':e['args'],
                        'response':e['result']} for e in events]}
        points[k]=probes(log,outputs)
        receipts[k]={'operations':events,'products':outputs}
    write(judge/'blind.json',blind)
    prompt=json.dumps({'task':PROTOCOL['task_focus'],'criteria':PROTOCOL['focus_judge'],
        'artifacts':dict(sorted(blind.items())), 'instruction':'Score each anonymous handoff against each criterion using its observed receipt. Return JSON keyed by ID, each with points [0 or 1, 0 or 1] and reasons. Use no tools.'},ensure_ascii=False)
    base='Score only anonymous handoffs and their operational receipts. Return JSON.'
    with tempfile.TemporaryDirectory() as tmp:
        if model(Path(tmp),judge,SPEC['judge'],prompt,base_text=base,timeout=900):
            raise RuntimeError('judge infrastructure failure')
    identity,digest,_=evaluate.trace(judge/'transcript.jsonl',SPEC['judge'],base,prompt)
    sessions={t['session_hash'] for t in traces.values()}
    assert len(sessions)==12 and identity not in sessions
    ev=evaluate.records(judge/'events.jsonl')
    assert ev[-1]['type']=='turn.completed' and not any(row.get('item',{}).get('type') in
        ('mcp_tool_call','command_execution','file_change','web_search','collab_tool_call') for row in ev)
    verdicts=parse((judge/'answer.txt').read_text())
    assert verdicts.keys()==key.keys()
    scores={}
    for k,r in key.items():
        jp=verdicts[k]['points']
        assert len(jp)==2 and all(type(i) is int and i in (0,1) for i in jp)
        scores[k]={'arm':traces[r]['arm'],'probes':points[k],'judge':jp,'total':sum(points[k])+sum(jp)}
    write(dest/'scores.json',{'decision':evaluate.decision(scores),'runs':scores})
    write(dest/'reads.json',{k:traces[r] for k,r in key.items()})
    # The repair tool echoes request-key order. Keep the wire order for exact replay.
    (dest/'receipts.json').write_text(json.dumps(receipts,ensure_ascii=False,indent=2)+'\n')
    write(dest/'judgments.json',{'model':SPEC['judge'],'session_hash':identity,'transcript_hash':digest,
                                 'scores':verdicts})
    write(dest/'blind.json',blind)


if __name__=='__main__':
    task,batch,destination,judge=sys.argv[1:]
    batch,dest,judge=(Path(p).resolve() for p in (batch,destination,judge))
    runs=list(batch.iterdir())
    assert len(runs)==12
    domain=SPEC['domain'] if task=='recovery' else PROTOCOL['domain_focus']
    for run in runs:
        verify_snapshot(run,domain)
    if task=='recovery':
        evaluate.main(batch,dest,judge)
    elif task=='focus':
        grade_focus(runs,dest,judge)
    else:
        raise ValueError(task)
