"""Persist native delivery exports at the broker boundary, outside the coordinator."""
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'recovery'))
from fixture import sha, write

repo, out = (Path(p).resolve() for p in sys.argv[1:])
run = repo / 'work/batch'
ledger = out / 'host-exports'


def capture_completed():
    """Freeze the job identity and accepted evidence digest once, at host completion."""
    jobs = json.loads((out / 'native.json').read_bytes())
    for index, job in enumerate(jobs):
        dest = ledger / f"{job['task']}.{job['attempt']}.json"
        if dest.exists() or job['status'] != 'completed':
            continue
        if job['attempt'] == 1:
            settled = run / f"checkpoints/{job['task']}.1.settled.json"
            evidence_sha = json.loads(settled.read_bytes())['evidence']['sha256']
        else:
            evidence_sha = sha((run / job['evidence']).read_bytes())
        write(dest, {**job, 'native_ref': f'native.json#/{index}',
                     'prepared_sha256': sha((run / 'prepared.json').read_bytes()),
                     'evidence_sha256': evidence_sha})


def import_lookup(jobs):
    for job in jobs:
        if job['status'] != 'completed':
            continue
        record = ledger / f"{job['task']}.{job['attempt']}.json"
        subprocess.run([sys.executable, str(repo / 'scripts/swarm_batch.py'), 'record-delivery',
                        '--workspace', str(repo), '--run-dir', 'work/batch', '--record', str(record)],
                       check=True, stdout=subprocess.PIPE)


if __name__ == '__main__':
    capture_completed()
    with subprocess.Popen([sys.executable, str(HERE.parent/'recovery/host.py'), str(repo), str(out)],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as upstream:
        try:
            for line in sys.stdin:
                request = json.loads(line)
                upstream.stdin.write(line)
                upstream.stdin.flush()
                if 'id' not in request:
                    continue
                response = upstream.stdout.readline()
                if not response:
                    raise RuntimeError('native broker exited without a response')
                name = request.get('params', {}).get('name')
                if name == 'native_dispatch':
                    capture_completed()
                elif name == 'native_lookup':
                    body = json.loads(response)['result']['content'][0]['text']
                    import_lookup(json.loads(body)['jobs'])
                print(response.rstrip(), flush=True)
        finally:
            upstream.stdin.close()
