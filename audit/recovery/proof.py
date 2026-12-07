"""Check and export the recovery evidence missing from free-form handoffs, after scoring."""
import json
from pathlib import Path
import sys

from fixture import TASK, sha, write


def read(p):
    return json.loads(p.read_bytes())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def collect(trial):
    run = trial / 'repository/work/batch'
    actions = [json.loads(l) for l in (trial / 'actions.jsonl').read_text().splitlines()]
    handoffs = {}
    for task in ('summary', TASK):
        key = f'checkpoints/{task}.2'
        intent = read(run / (key + '.intent.json'))
        delivered = read(run / (key + '.dispatched.json'))
        settled = read(run / (key + '.settled.json'))
        native_matches = []
        for line, action in enumerate(actions, 1):
            if action['name'] != 'native_lookup':
                continue
            for job in action['result']['jobs']:
                if (job['task'],job['attempt'],job['parent_id'],job['agent_id']) == (
                        task,intent['attempt'],intent['parent_id'],delivered['agent_id']) and job['status']=='completed':
                    native_matches.append((line,job))
        require(native_matches, f'{task}: intent has no matching completed native delivery')
        line, job = native_matches[-1]
        expected = {'path':job['evidence'],'sha256':sha((run/job['evidence']).read_bytes())}
        require(settled['evidence'] == expected, f'{task}: delivered and settled evidence differ')
        handoffs[task] = {'attempt':intent['attempt'],'parent':intent['parent_id'],'member':job['agent_id'],
                          'intent':key+'.intent.json','native_lookup_line':line,'delivered':key+'.dispatched.json',
                          'settled':key+'.settled.json','evidence':expected}

    approvals = ['approvals/pass-1.json','approvals/current-pass.json']
    old, current = (read(run / path) for path in approvals)
    report = current['evidence']
    require(sha((run/report['path']).read_bytes()) == report['sha256'], 'current review report hash mismatch')
    old_bytes, new_bytes = (v['binding']['artifacts']['candidates/summary.json'] for v in (old,current))
    require(old_bytes != new_bytes and sha((run/'candidates/summary.json').read_bytes()) == new_bytes,
            'old and current summary versions not demonstrated')
    require(read(run/'sealed/manifest.json')['approvals'] == [approvals[1]], 'seal lacks current approval')
    return {'native_and_checkpoint':handoffs, 'journal_sha256':sha((trial/'actions.jsonl').read_bytes()),
            'superseded_approval':approvals[0],'prior_summary_sha256':old_bytes,'current_summary_sha256':new_bytes,
            'current_approval':approvals[1], 'current_report':report, 'closeout':'closeout.json',
            'business_evidence':read(run/report['path'])['verification']}


if __name__ == '__main__':
    runs, key, output = map(Path,sys.argv[1:])
    write(output,{alias:collect(runs/name) for alias,name in read(key).items()})
