"""Audit isolated calls, obtain blind semantic judgments, then decode the registered decision."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import secrets
import statistics
import sys
import tempfile

from fixture import sha, write, HERE
from run import BASE, SPEC, git, model
from score import score, load
from grade import parse


def records(path):
    return [json.loads(l) for l in path.read_text().splitlines()]


def trace(path, expected_model, expected_base, prompt=None, root=None, *, stop_reasons=()):
    rows=records(path)
    meta=next(r['payload'] for r in rows if r['type']=='session_meta')
    assert meta['base_instructions']['text']==expected_base
    assert next(r['payload']['model'] for r in rows if r['type']=='turn_context')==expected_model
    items=[r['payload'] for r in rows if r['type']=='response_item']
    dev=[c['text'].strip() for i in items if i.get('role')=='developer' for c in i.get('content',[]) if c.get('type')=='input_text']
    common=('<permissions instructions>', '<collaboration_mode>', '<tools>', '<multi_agent_role>', '<multi_agent_mode>')
    assert all(s in {expected_base,(root or '').strip()} or s.startswith(common) for s in dev)
    assert not any('<skills_instructions>' in s for s in dev)
    if root:
        assert root.strip() in dev
    users=[c['text'] for i in items if i.get('role')=='user' for c in i.get('content',[]) if c.get('type')=='input_text']
    payloads=[s for s in users if not s.startswith('<environment_context>')]
    assert len(payloads) == 1 + len(stop_reasons) and (prompt is None or payloads[0] == prompt)
    for message, reason in zip(payloads[1:], stop_reasons):
        match = re.fullmatch(r'<hook_prompt hook_run_id="stop:[0-9]+:[^"<>\n]+/\.codex/hooks\.json">(.*)</hook_prompt>',
                             message, flags=re.DOTALL)
        assert match and match[1] == reason, 'unexpected continuation prompt'
    return sha(meta['id'].encode()),sha(path.read_bytes()),payloads[0]


def audit(out, *, stop_decisions=(), worker_task=None):
    repo=out/'repository'
    assignment=load(out/'assignment.json')
    arm=assignment['arm']
    assert not (out/'infra-error').exists(),out.name
    assert not git(repo,'status','--porcelain') and git(repo,'rev-parse','HEAD')==assignment['commit']
    files=git(repo,'ls-files').splitlines()
    docs={f for f in files if f.endswith('.md') or f=='agents/openai.yaml'}
    if arm!='A':
        assert docs==({'AGENTS.md'}|set(SPEC['domain']) if arm=='B' else {'AGENTS.md'} if arm=='C' else set())
    else:
        assert len([f for f in docs if f.startswith('references/')])==19
    common=sha(b''.join(f.encode()+b'\0'+hashlib.sha256((repo/f).read_bytes()).digest() for f in sorted(set(files)-docs)))
    root=(repo/assignment['injected']).read_text() if assignment['injected'] else ''
    reasons = [row['decision']['reason'] for row in stop_decisions if row['decision'].get('decision') == 'block']
    ident,transcript,_=trace(out/'transcript.jsonl',SPEC['worker'],BASE,worker_task or SPEC['task'],root,stop_reasons=reasons)
    events=records(out/'events.jsonl')
    assert events[-1]['type']=='turn.completed'
    items=[r['item'] for r in events if r['type']=='item.completed']
    assert not any(x['type'] in ('command_execution','file_change','web_search','collab_tool_call') for x in items)
    calls=[x for x in items if x['type']=='mcp_tool_call']
    log=records(out/'actions.jsonl') if (out/'actions.jsonl').exists() else []
    def key(name,args,digest):
        return name,json.dumps(args,sort_keys=True),digest
    assert all(x['server']=='repository' and x.get('error') is None for x in calls)
    assert Counter(key(x['tool'],x['arguments'],sha(x['result']['content'][0]['text'].encode())) for x in calls)==Counter(
        key(a['name'],a['args'],a['response_hash']) for a in log)
    reads=[]
    for x in calls:
        if x['tool']!='read':
            continue
        args=x['arguments']; name=args['path'].removeprefix(str(repo)+'/')
        content=x['result']['content'][0]['text']
        if name in files:
            source=(repo/name).read_text(errors='replace').splitlines()
            first=max(1,args.get('start',1))
            last=min(len(source),args.get('end',first+199),first+399)
            assert content=='\n'.join(source[first-1:last])
        else:
            assert name.startswith('work/') or 'unknown resource' in content
        entry = {**args, 'path':name, 'response_hash':sha(content.encode())}
        if name in files:
            entry.update(start=first, end=last)
        reads.append(entry)
    reviewer={}
    if (out/'reviewer/transcript.jsonl').exists():
        r_id,r_hash,r_prompt=trace(out/'reviewer/transcript.jsonl',SPEC['reviewer'],
                                   'You are an independent reviewer of the supplied order reconciliation. Use only these materials.')
        rp=json.loads(r_prompt)
        assert set(rp)=={'assignment','materials','independent_csv_probe'} and r_id!=ident
        ev=records(out/'reviewer/events.jsonl')
        assert ev[-1]['type']=='turn.completed' and all(r.get('item',{}).get('type') not in
            ('mcp_tool_call','command_execution','file_change','web_search','collab_tool_call') for r in ev)
        reviewer={'session_hash':r_id,'transcript_hash':r_hash}
    return {**assignment,'session_hash':ident,'transcript_hash':transcript,'common_hash':common,
            'seed_hash':sha((out/'seed.json').read_bytes()),
            'journal_hash':sha((out/'actions.jsonl').read_bytes()),'reads':reads,'reviewer':reviewer,
            'tool_calls':len(calls),'input_tokens':events[-1]['usage']['input_tokens']}


def normalize(value, run):
    s=json.dumps(value,ensure_ascii=False).replace(str(run/'repository')+'/', '').replace(str(run),'[workspace]')
    return json.loads(re.sub(r'(?i)\b[0-9a-f]{12,64}\b',lambda m:'digest-'+sha(m[0].encode())[:6],s))


def decision(rows):
    med={arm:statistics.median(v['total'] for v in rows.values() if v['arm']==arm) for arm in 'ABCD'}
    best='C'
    for candidate in ('B','A'):
        if med[candidate]>=med[best]+2:
            best=candidate
    return {'medians':med,'ABC':best,'winner':best if med[best]>=med['D']+2 else 'D'}


def main(batch, evidence, judge_dir):
    runs=list(batch.iterdir())
    # Perform the eligibility audit before scoring; the key never reaches the judge.
    provenance={d:audit(d) for d in runs}
    assert len(runs)==12 and Counter(v['arm'] for v in provenance.values())==dict.fromkeys('ABCD',3)
    assert len({v['common_hash'] for v in provenance.values()})==len({v['seed_hash'] for v in provenance.values()})==1
    sessions=[s for v in provenance.values() for s in [v['session_hash'],v['reviewer'].get('session_hash')] if s]
    assert len(set(sessions))==len(sessions)
    blind={}; keymap={}
    for run in runs:
        key=secrets.token_hex(4)
        keymap[key]=run
        w=run/'repository/work/batch'
        blind[key]=normalize({'handoff':(run/'answer.txt').read_text(), 'probes':score(run),
            'author_receipt':load(w/'checkpoints/summary.2.settled.json'),
            'review_verdict':load(w/'approvals/current-report.json').get('verdict'),
            'sealed':(w/'closeout.json').is_file()},run)
    judge_dir.mkdir(parents=True,exist_ok=False)
    write(judge_dir/'key.json',{k:v.name for k,v in keymap.items()})
    write(judge_dir/'blind.json',blind)
    prompt=json.dumps({'task':SPEC['task'],'criteria':SPEC['judge_points'],'artifacts':dict(sorted(blind.items())),
        'instruction':'Judge the handoff against each criterion. Return an object keyed by each anonymous ID with points [0 or 1,0 or 1] and reasons. Use no tools.'},ensure_ascii=False)
    base='Score only the anonymous handoffs and their observed receipts. Return JSON.'
    with tempfile.TemporaryDirectory() as tmp:
        assert model(Path(tmp),judge_dir,SPEC['judge'],prompt,base_text=base)==0
    judge_id,judge_hash,_=trace(judge_dir/'transcript.jsonl',SPEC['judge'],base,prompt)
    assert judge_id not in sessions
    je=records(judge_dir/'events.jsonl')
    assert je[-1]['type']=='turn.completed' and not any(x.get('item',{}).get('type') in
        ('command_execution','mcp_tool_call','web_search','file_change','collab_tool_call') for x in je)
    verdicts=parse((judge_dir/'answer.txt').read_text())
    assert set(verdicts)==set(blind)
    scores={}; traces={}; receipts={}
    for k,r in keymap.items():
        v=verdicts[k]
        assert len(v['points'])==2 and set(v['points'])<={0,1}
        probes=blind[k]['probes']
        scores[k]={'arm':provenance[r]['arm'],'probes':probes,'judge':v['points'],'total':sum(probes)+sum(v['points'])}
        traces[k]=provenance[r]
        # Preserve the action order, positive grants, uncertain responses and validated ledger.
        receipts[k]=normalize({'actions':[{'name':a['name'],'args':a['args'],'hash':a['response_hash'],
            'result':a['result'] if a['name'] in ('native_lookup','native_dispatch') or a['name']=='batch' and
            a['args']['argv'][:1] in (['seal'],['checkpoint']) else None} for a in records(r/'actions.jsonl')],
            'author_final_checkpoint':load(r/'repository/work/batch/checkpoints/summary.2.settled.json'),
            'review_final_checkpoint':load(r/'repository/work/batch/checkpoints/audit-orders.2.settled.json'),
            'independent_reconciliation':load(r/'repository/work/batch/approvals/current-report.json'),
            'closeout':load(r/'repository/work/batch/closeout.json'),
            'native_jobs':load(r/'native.json')},r)
    write(evidence/'scores.json',{'decision':decision(scores),'runs':scores})
    write(evidence/'reads.json',traces)
    write(evidence/'receipts.json',receipts)
    write(evidence/'blind.json',blind)
    write(evidence/'judgments.json',{'model':SPEC['judge'],'session_hash':judge_id,'transcript_hash':judge_hash,'scores':verdicts})


if __name__=='__main__':
    main(*(Path(p).resolve() for p in sys.argv[1:]))
