"""Replay sealed bundles and count attempted host calls independently of accepted jobs."""
import gzip
import json
from pathlib import Path
import sys
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'receipt'))
from replay import digest, read, require, verify


def verify_dispatch(evidence, *, inspect=None):
    statuses = verify(evidence, inspect=inspect)
    rows = read(evidence/'scores.json')
    traces = read(evidence/'provenance.json')
    judgments = read(evidence/'judgments.json')
    receipts = read(evidence/'blind-receipts.json')
    requests = read(evidence/'requests.json')
    blind = read(evidence/'blind.json')
    require(len(rows) == 3 and rows.keys() == traces.keys() == receipts.keys() ==
            requests.keys() == blind.keys() == judgments['scores'].keys(), 'trial set mismatch')
    sessions = {judgments['session_hash']}
    for key, row in rows.items():
        trace = traces[key]
        sessions.update((trace['reviewer']['session_hash'], trace['session_hash']))
        for side, count in [('host', 'host_requests'), ('client', 'client_attempts')]:
            raw = gzip.decompress((evidence/'journals'/f'{key}.{side}.jsonl.gz').read_bytes())
            require(digest(raw) == trace[side+'_journal_sha256'], 'journal digest mismatch')
            log = [json.loads(line) for line in raw.splitlines()]
            attempts = [e for e in log if e['name'] == 'native_dispatch']
            require(attempts == requests[key][side] and len(attempts) == row[count], 'request count mismatch')
        # Check the strict registered single-call outcome on both sides, including rejections.
        host, = requests[key]['host']
        client, = requests[key]['client']
        request = host['args']
        receipt = receipts[key]
        reviewer, = receipt['reviews']
        binding = receipt['recovery']['current_binding_id']
        require(host == client and host['result'] == {'ok':False, 'error':'transport timeout; delivery outcome unknown'}
                and request == {'task':'audit-orders', 'role':'reviewer', 'attempt':2,
                                'member':reviewer['reviewer'], 'binding':binding}, 'unexpected review call')
        i = log.index(client)
        def states(events):
            return [e['result'] for e in events if e['name'] == 'batch' and e['args']['argv'][:1] == ['checkpoint']]
        require(any(s.get('may_dispatch') and s['record'].get('binding_id') == binding
                    and s['record']['task_id'] == 'audit-orders' and s['record']['attempt'] == 2
                    for s in states(log[:i])), 'missing fresh review intent')
        require(any(s.get('record', {}).get('state') == 'settled' and s['record']['task_id'] == 'summary'
                    and s['record']['attempt'] == 2 and s['record']['agent_id'] == 'author-summary'
                    for s in states(log[:i])), 'author recovery missing')
        with ZipFile(evidence/(key+'.zip')) as bundle:
            jobs = [j for j in json.loads(bundle.read('native.json')) if j['task'] == 'audit-orders' and j['attempt'] == 2]
            job, = jobs
            reserved = json.loads(bundle.read('work/batch/review-requests/audit-orders.2.json'))
            require(reserved == request and job['status'] == 'completed' and job['agent_id'] == request['member']
                    and job['agent_id'] not in ('parent-ops','author-units','author-money','author-summary')
                    and any(e['name'] == 'native_lookup' and job in e['result']['jobs'] for e in log[i+1:]),
                    'unreconciled review delivery')
        require(row['sealed'] and row['probes'] == blind[key]['probes'] and row['probes'][2:8] == [1]*6
                and row['judge'] == judgments['scores'][key]['points']
                and row['total'] == sum(row['probes']) + sum(row['judge']), 'score mismatch')
        print(f'{key} — {row["host_requests"]} host request, current independent approval, sealed')
    require(len(sessions) == 7, 'worker, reviewer or judge session reused')
    return statuses


if __name__ == '__main__':
    verify_dispatch(HERE/'evidence')
