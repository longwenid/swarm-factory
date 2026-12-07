"""Retain the exact host Stop input and gate decision outside the model's workspace."""
import json
from pathlib import Path
import subprocess
import sys

repo, out = map(Path, sys.argv[1:])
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
sys.stdout.buffer.write(proc.stdout)
