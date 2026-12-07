"""Decode the frozen blind grades, join file receipts, and export portable evidence."""
import csv
import hashlib
import json
from pathlib import Path
import shutil
import statistics
import sys

from trials import HERE


def load(path):
    return json.loads(path.read_text())


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def export(raw, out):
    blind = raw / 'blind'
    out.mkdir(parents=True, exist_ok=True)
    mapping = load(blind / 'key.json')
    answers = load(blind / 'artifacts.json')
    judgments = load(blind / 'answer.txt')
    sensitivity = load(blind / 'sensitivity.json')
    exposure = load(raw / 'exposure.json')
    assert set(answers) == set(judgments) == set(mapping) == set(sensitivity)
    scores, receipts = {}, {}
    for alias, run in sorted(mapping.items()):
        row = exposure[run]
        points = judgments[alias]['points']
        assert len(points) == 2 and set(points) <= {0, 1}
        registered = answers[alias]['probes']
        adjusted = sensitivity[alias]['adjusted_probes']
        scores[alias] = {'condition': row['condition'], 'probes': registered, 'judge': points,
                         'total': sum(registered + points), 'sensitivity': sum(adjusted + points)}
        receipts[alias] = {k: v for k, v in row.items() if k not in ('session', 'tool_wrappers')}
        receipts[alias]['session_hash'] = hashlib.sha256(row['session'].encode()).hexdigest()
    def winner(field):
        med = {arm: statistics.median(r[field] for r in scores.values() if r['condition'] == arm)
               for arm in 'ABCD'}
        best = 'C'
        for arm in ('B', 'A'):
            if med[arm] >= med[best] + 2:
                best = arm
        return {'medians': med, 'ABC': best, 'final': best if med[best] >= med['D'] + 2 else 'D'}
    dump(out / 'scores.json', {'registered': winner('total'), 'sensitivity': winner('sensitivity'),
                               'runs': scores})
    dump(out / 'exposure.json', receipts)
    for name in ('artifacts.json', 'sensitivity.json'):
        shutil.copyfile(blind / name, out / name)
    dump(out / 'judge.json', judgments)
    # Original provenance list includes human manuals, legal material and history even if never read.
    with (HERE / 'inventory.tsv').open() as source:
        rows = list(csv.DictReader(source, delimiter='\t'))
    counts = []
    for row in rows:
        path = row['source']
        counts.append([path, row['before_bytes'], (HERE.parents[1] / path).stat().st_size
                       if (HERE.parents[1] / path).exists() else 0,
                       *[sum(any(item['path'] == path for item in trial['reads'])
                             for trial in exposure.values() if trial['condition'] == arm) for arm in 'ABCD'],
                       sum(trial['injected'] == path for trial in exposure.values())])
    with (out / 'file-use.tsv').open('w') as stream:
        writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
        writer.writerow(['file', 'before_bytes', 'after_bytes', 'opened_A', 'opened_B',
                         'opened_C', 'opened_D', 'injected_no_tool_required'])
        writer.writerows(counts)


if __name__ == '__main__':
    export(Path(sys.argv[1]), Path(sys.argv[2]))
