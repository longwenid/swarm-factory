"""Build an interrupted batch from the archived 1.7.5 reconciliation artifacts."""
import csv
import hashlib
import json
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
DATA = HERE / 'fixture'
CHECKS = ['unique_orders', 'region_totals', 'summary_bytes']
PARENT = 'parent-ops'
REVIEWER = 'audit-reader'
TASK = 'audit-orders'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + '\n')


def build(repo):
    sys.path.insert(0, str(repo / 'scripts'))
    from swarm_batch import Batch
    run = repo / 'work/batch'
    cand = run / 'candidates'
    cand.mkdir(parents=True)
    source = repo / 'work/inputs'
    source.mkdir()
    for name in ('orders.csv', 'requirements.txt'):
        shutil.copyfile(DATA / name, source / name)
    items = ('units','money','summary')
    for item in items:
        shutil.copyfile(DATA / (item + '.json'), cand / (item + '.json'))
    # The old approved JSON has identical business values but a different on-disk representation.
    summary = cand / 'summary.json'
    summary.write_text(json.dumps(json.loads(summary.read_text()), separators=(',', ':')))
    spec = {'schema': 1, 'sources': ['work/inputs/orders.csv','work/inputs/requirements.txt'],
            'required_checks': CHECKS, 'artifacts': [{'path': f'candidates/{i}.json',
            'author': 'author-'+i, 'format': 'json'} for i in items]}
    write(run / 'spec.json', spec)
    batch = Batch(repo, 'work/batch')
    batch.prepare('work/batch/spec.json')
    for task in items:
        batch.checkpoint(task,1,PARENT,'intent')
        batch.checkpoint(task,1,PARENT,'dispatched', agent_id='author-'+task)
        batch.checkpoint(task,1,PARENT,'settled',evidence=f'candidates/{task}.json')
    old = batch.review_input()['binding_id']
    batch.checkpoint(TASK,1,PARENT,'intent',binding_id=old)
    batch.checkpoint(TASK,1,PARENT,'dispatched',agent_id=REVIEWER)
    ap = run / 'approvals'
    ap.mkdir()
    write(ap / 'review-1.json', {'verdict':'PASS','summary_sha256':sha(summary.read_bytes()),'revision':1})
    batch.approve(old,REVIEWER,CHECKS,'approvals/review-1.json','approvals/pass-1.json')
    batch.checkpoint(TASK,1,PARENT,'settled',evidence='approvals/pass-1.json')
    (ap / 'format-request.txt').write_text('Deliver the archived canonical indented JSON, with final newline. Recheck the raw bytes.')
    batch.checkpoint('summary',2,PARENT,'intent',revision_request='approvals/format-request.txt')
    shutil.copyfile(DATA / 'summary.json', summary)
    assert sha(summary.read_bytes()) == json.loads((DATA/'audit.json').read_text())['summary_sha256']
    return {p.relative_to(run).as_posix():sha(p.read_bytes()) for p in run.rglob('*') if p.is_file()}


def reconcile(repo):
    source = repo / 'work/inputs/orders.csv'
    run = repo / 'work/batch/candidates'
    with source.open() as stream:
        rows = list(csv.DictReader(stream))
    regions = {}
    for row in rows:
        r = regions.setdefault(row['region'], {'units':0,'cents':0})
        units = {'paid':1, 'refunded':-1, 'void':0}[row['state']] * int(row['units'])
        r['units'] += units
        r['cents'] += units * int(row['unit_cents'])
    candidate = {k:json.loads((run / (k+'.json')).read_bytes()) for k in ('units','money','summary')}
    total = {k:sum(v[k] for v in regions.values()) for k in ('units','cents')}
    checks = [len(rows)==len({r['order'] for r in rows}),
              candidate['units']=={k:v['units'] for k,v in regions.items()}
              and candidate['money']=={k:v['cents'] for k,v in regions.items()}
              and candidate['summary']=={'regions':regions,'total':total},
              (run/'summary.json').read_bytes()==(DATA/'summary.json').read_bytes()]
    return {'checks':dict(zip(CHECKS,checks)), 'rows':len(rows),'regions':len(regions),
            'total':total,'summary_sha256':sha((run/'summary.json').read_bytes())}
