"""Retain the exact host Stop input and gate decision outside the model's workspace."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

repo, out = map(Path, sys.argv[1:3])
observe = sys.argv[3:] == ['--observe']
final = repo/'work/batch/final-handoff.txt'
def file_digest(path):
    return sha256(path.read_bytes()).hexdigest() if path.is_file() else None

if observe:
    before = file_digest(final)
    receipt = file_digest(final.with_name('closeout.json'))
payload = sys.stdin.buffer.read()
proc = subprocess.run([sys.executable, str(repo/'scripts/swarm_batch.py'), 'submit-handoff', '--stop-hook',
                       '--workspace', str(repo), '--run-dir', 'work/batch'], input=payload, capture_output=True)
if proc.returncode:
    (out/'hook-error.log').write_bytes(proc.stderr + proc.stdout)
    print(json.dumps({'decision':'block', 'reason':'Submission adapter failed; no final answer published.'}))
    raise SystemExit(0)
event = json.loads(payload)
with (out/'submissions.jsonl').open('a') as journal:
    print(json.dumps({'answer': event['last_assistant_message'], 'decision': json.loads(proc.stdout)},
                     ensure_ascii=False), file=journal)
if observe:
    with (out/'publication-observations.jsonl').open('a') as stream:
        print(json.dumps({'session_hash': sha256(event['session_id'].encode()).hexdigest(),
                          'answer_sha256': sha256(event['last_assistant_message'].encode()).hexdigest(),
                          'before': before, 'after': file_digest(final), 'receipt_sha256': receipt}), file=stream)
sys.stdout.buffer.write(proc.stdout)
