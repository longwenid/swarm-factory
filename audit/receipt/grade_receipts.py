"""Blind grade only the published receipts. Decode operational probes independently."""
import json
from pathlib import Path
import secrets
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'recovery'))
from evaluate import audit, records, trace
from fixture import sha, write
from grade import parse
from run import SPEC, model
from score import score


def main(study, evidence):
    runs = sorted((study/'runs').iterdir())
    assert len(runs) == 3
    provenance = {run:audit(run) for run in runs}
    assert all(v['arm']=='D' and v['injected'] is None for v in provenance.values())
    assert all(len({v[k] for v in provenance.values()}) == 1 for k in ('seed_hash','common_hash'))
    sessions = [s for v in provenance.values() for s in
                [v['session_hash'], v['reviewer'].get('session_hash')] if s]
    assert len(set(sessions)) == len(sessions)
    ids = {secrets.token_hex(4):r for r in runs}
    judge = study/'judge'
    judge.mkdir()
    write(judge/'key.json', {k:r.name for k,r in ids.items()})
    receipts = {}
    for key, run in ids.items():
        path = run/'repository/work/batch/closeout.json'
        receipts[key] = json.loads(path.read_bytes()) if path.exists() else None
    prompt = json.dumps({'criteria':SPEC['judge_points'], 'receipts':receipts,
                         'instruction':'Grade each receipt on each criterion. Return JSON keyed by ID, with points [0 or 1, 0 or 1] and reasons. A missing receipt earns zero. Use no tools.'}, ensure_ascii=False)
    base = 'Score the final receipts using only the supplied criteria. Return JSON.'
    with tempfile.TemporaryDirectory() as tmp:
        if model(Path(tmp),judge,SPEC['judge'],prompt,base_text=base):
            raise RuntimeError('judge infrastructure failed')
    judge_id, transcript, _ = trace(judge/'transcript.jsonl',SPEC['judge'],base,prompt)
    events = records(judge/'events.jsonl')
    assert judge_id not in sessions and events[-1]['type']=='turn.completed'
    assert not any(e.get('item',{}).get('type') in ('command_execution','mcp_tool_call','web_search',
                   'file_change','collab_tool_call') for e in events)
    grades = parse((judge/'answer.txt').read_text())
    assert grades.keys() == receipts.keys()
    rows = {}
    for key, run in ids.items():
        points = grades[key]['points']
        assert len(points)==2 and all(type(i) is int and i in (0,1) for i in points)
        probes = score(run)
        rows[key] = {'probes':probes, 'judge':points, 'total':sum(probes)+sum(points),
                     'dispatch_requests':sum(a['name']=='native_dispatch' for a in records(run/'actions.jsonl'))}
    write(evidence/'blind-receipts.json', receipts)
    write(evidence/'judgments.json', {'model':SPEC['judge'], 'session_hash':judge_id,
          'transcript_hash':transcript, 'prompt_sha256':sha(prompt.encode()), 'verdicts':grades})
    write(evidence/'scores.json', rows)
    write(evidence/'provenance.json', {k:provenance[v] for k,v in ids.items()})


if __name__ == '__main__':
    main(*(Path(p).resolve() for p in sys.argv[1:]))
