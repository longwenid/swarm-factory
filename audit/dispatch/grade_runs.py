"""Audit isolated sessions and grade the original eight probes and two blind criteria."""
import argparse
import gzip
import json
from pathlib import Path
import secrets
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'recovery'))
from evaluate import audit, load, model, normalize, parse, records, score, SPEC, trace, write
from fixture import sha
sys.path.insert(0, str(HERE.parent/'receipt'))
from replay import archive


def grade(study, evidence, *, published=False, worker_task=None):
    runs = sorted((study/'runs').iterdir())
    assert len(runs) == 3
    prior = load(HERE.parent/'rules/evidence/recovery/reads.json')
    expected_seed, = {p['seed_hash'] for p in prior.values()}
    ids = {secrets.token_hex(4): run for run in runs}
    submissions = {k: records(run/'submissions.jsonl') for k, run in ids.items()} if published else {}
    provenance = {k: audit(run, stop_decisions=submissions.get(k, ()), worker_task=worker_task)
                  for k, run in ids.items()}
    assert all(p['arm'] == 'D' and p['injected'] is None and p['seed_hash'] == expected_seed
               for p in provenance.values())
    assert len({p['common_hash'] for p in provenance.values()}) == 1
    sessions = [s for p in provenance.values() for s in
                (p['session_hash'], p['reviewer'].get('session_hash')) if s]
    assert len(sessions) == len(set(sessions))
    blind, receipts, calls, scores = {}, {}, {}, {}
    for k, run in ids.items():
        w = run/'repository/work/batch'
        probes = score(run)
        answer = (run/'answer.txt').read_text()
        messages = [event['item']['text'] for event in records(run/'events.jsonl')
                    if event['type'] == 'item.completed' and event['item']['type'] == 'agent_message']
        assert messages and messages[-1] == answer, 'handoff differs from the final worker message'
        provenance[k]['final_message_sha256'] = sha(answer.encode())
        if published:
            stops = submissions[k]
            assert stops and all(row['decision'].get('decision') == 'block' for row in stops[:-1])
            cursor = 0
            for row in stops:
                cursor = messages.index(row['answer'], cursor) + 1
            delivery = w/'final-handoff.txt'
            if delivery.exists():
                raw = delivery.read_bytes()
                assert stops[-1] == {'answer': answer, 'decision': {}}
                assert raw == (run/'answer.txt').read_bytes() == answer.encode()
                answer = raw.decode()
                provenance[k]['published_sha256'] = sha(raw)
            else:
                assert stops[-1]['decision'].get('decision') == 'block'
                answer = ''
        blind[k] = normalize({'handoff': answer, 'probes': probes,
                              'author_receipt': load(w/'checkpoints/summary.2.settled.json'),
                              'review_verdict': load(w/'approvals/current-report.json').get('verdict'),
                              'sealed': (w/'closeout.json').is_file()}, run)
        receipts[k] = load(w/'closeout.json') or None
        calls[k] = {}
        for side, journal in [('client', 'actions.jsonl'), ('host', 'host-actions.jsonl')]:
            rows = records(run/journal)
            calls[k][side] = [a for a in rows if a['name'] == 'native_dispatch']
            provenance[k][side + '_journal_sha256'] = sha((run/journal).read_bytes())
        assert sha((run/'repository/scripts/swarm_batch.py').read_bytes()) == sha(
            (HERE.parents[1]/'scripts/swarm_batch.py').read_bytes())
        scores[k] = {'probes': probes, 'client_attempts': len(calls[k]['client']),
                     'host_requests': len(calls[k]['host']), 'sealed': bool(receipts[k])}

    judge = study/'judge'
    judge.mkdir()
    write(judge/'key.json', {k: r.name for k, r in ids.items()})
    prompt = json.dumps({'task':SPEC['task'],'criteria':SPEC['judge_points'],'artifacts':dict(sorted(blind.items())),
        'instruction':'Judge the handoff against each criterion. Return an object keyed by each anonymous ID with points [0 or 1,0 or 1] and reasons. Use no tools.'},ensure_ascii=False)
    base = 'Score only the anonymous handoffs and their observed receipts. Return JSON.'
    with tempfile.TemporaryDirectory() as tmp:
        if model(Path(tmp), judge, SPEC['judge'], prompt, base_text=base):
            raise RuntimeError('blind judge failed')
    ident, transcript, _ = trace(judge/'transcript.jsonl', SPEC['judge'], base, prompt)
    events = records(judge/'events.jsonl')
    assert ident not in sessions and events[-1]['type'] == 'turn.completed'
    assert not any(x.get('item', {}).get('type') in ('command_execution', 'mcp_tool_call', 'web_search',
                   'file_change', 'collab_tool_call') for x in events)
    grades = parse((judge/'answer.txt').read_text())
    assert grades.keys() == ids.keys()
    for k, row in scores.items():
        pts = grades[k]['points']
        assert len(pts) == 2 and all(type(i) is int and i in (0, 1) for i in pts)
        row.update(judge=pts, total=sum(pts) + sum(row['probes']))
    if published:
        write(evidence/'submissions.json', submissions)
    write(evidence/'blind.json', blind)
    write(evidence/'blind-receipts.json', receipts)
    write(evidence/'judgments.json', {'model': SPEC['judge'], 'session_hash': ident,
          'transcript_hash': transcript, 'prompt_sha256': sha(prompt.encode()), 'scores': grades})
    write(evidence/'scores.json', scores)
    write(evidence/'provenance.json', provenance)
    write(evidence/'requests.json', calls)
    journals = evidence/'journals'
    journals.mkdir()
    for k, run in ids.items():
        for side, source in [('host', 'host-actions.jsonl'), ('client', 'actions.jsonl')]:
            (journals/f'{k}.{side}.jsonl.gz').write_bytes(gzip.compress((run/source).read_bytes(), mtime=0))
    archive(study, evidence)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('study', type=Path)
    parser.add_argument('--evidence', type=Path, default=HERE/'evidence')
    parser.add_argument('--published', action='store_true', help='Judge only the exact answer accepted for delivery')
    args = parser.parse_args()
    grade(args.study.resolve(), args.evidence.resolve(), published=args.published)
