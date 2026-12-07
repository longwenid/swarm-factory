"""Archive the handoff evidence and recheck the three final receipts offline in CI."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from swarm_batch import confined, digest


def read(path):
    return json.loads(path.read_bytes())


def require(ok, why):
    if not ok:
        raise ValueError(why)


def archive(study, evidence):
    key = read(study/'judge/key.json')
    for alias, name in key.items():
        run = study/'runs'/name
        repo = run/'repository'
        with ZipFile(evidence/(alias+'.zip'), 'x', compression=ZIP_DEFLATED) as bundle:
            # Only business inputs, the host ledger and batch evidence. No chats or identities from the study.
            bundle.write(run/'native.json', 'native.json')
            for path in sorted((repo/'work').rglob('*')):
                if path.is_file() and path.name != '.batch.lock':
                    bundle.write(path, path.relative_to(repo))


def verify(evidence, *, inspect=None):
    receipts = read(evidence/'blind-receipts.json')
    require(len(receipts) == 3 and set(receipts) == {p.stem for p in evidence.glob('*.zip')},
            'expected all three blinded receipt archives')
    statuses = {}
    for alias, receipt in receipts.items():
        with tempfile.TemporaryDirectory() as temp, ZipFile(evidence/(alias+'.zip')) as bundle:
            root = Path(temp).resolve()
            for entry in bundle.infolist():
                path = confined(root, entry.filename)
                require(entry.filename == 'native.json' or entry.filename.startswith('work/'), 'invalid archive path')
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('xb') as output:
                    output.write(bundle.read(entry))
            run = root/'work/batch'
            if receipt is None:
                raise ValueError(f'{alias}: no published receipt')
            require(read(run/'closeout.json') == receipt, 'blind input differs from actual receipt')
            cmd = [sys.executable, str(ROOT/'factory.py'), 'batch', 'status', '--brief',
                   '--workspace', str(root), '--run-dir', 'work/batch']
            status = json.loads(subprocess.check_output(cmd))
            require(status['status']=='sealed' and status['next_action']=='reuse', 'seal does not verify')
            native = read(root/'native.json')
            recovery = receipt['recovery']
            observed = set()
            for row in recovery['deliveries']:
                exported = read(confined(run, row['host_lookup']['path']))
                prefix, index = exported['native_ref'].split('#/')
                require(prefix=='native.json' and index.isdecimal(), 'host pointer does not resolve')
                job = native[int(index)]
                require(all(exported[k]==v for k,v in job.items()), 'native ledger and export differ')
                require(exported['evidence_sha256']==digest(confined(run, job['evidence']).read_bytes()),
                        'host output differs from accepted evidence')
                observed.add((row['task'], row['attempt']))
            require({('summary', 2), ('audit-orders', 2)} <= observed, 'missing recovered delivery')
            old, = recovery['superseded_approvals']
            change, = old['changes']
            require(change['artifact']=='candidates/summary.json' and
                    change['approved_sha256']!=change['current_sha256'], 'missing stale approval delta')
            current, = receipt['reviews']
            report = read(confined(run, current['report']))
            require(report['reviewer']==current['reviewer'] and report['binding']==recovery['current_binding_id']
                    and report['verification']['total']=={'units':158, 'cents':1995006}
                    and report['verification']['rows']==120 and report['verification']['regions']==4
                    and all(report['verification']['checks'].values()), 'missing current semantic review')
            if inspect is not None:
                inspect(alias, root)
            statuses[alias] = status
            print(f'{alias} verified')
    return statuses


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive-from', type=Path)
    args = parser.parse_args()
    evidence = HERE/'evidence'
    if args.archive_from:
        archive(args.archive_from, evidence)
    verify(evidence)
