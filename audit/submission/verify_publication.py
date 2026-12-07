"""Replay Stop decisions against each archived seal and verify the delivered bytes."""
import gzip
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'dispatch'))
from verify import digest, read, require, verify_dispatch
sys.path.insert(0, str(HERE.parent/'recovery'))
from normalize import normalize


def verify_publication(evidence, *, inspect=None):
    attempts = read(evidence/'submissions.json')
    traces = read(evidence/'provenance.json')
    blind = read(evidence/'blind.json')
    scores = read(evidence/'scores.json')
    require(attempts.keys() == scores.keys(), 'submission journal missing')
    previous = read(HERE.parent/'handoff/evidence/blind.json')
    missing_citations = [previous[k]['handoff'] for k in ('900ee0ec', 'c992029f')]

    def replay(alias, root):
        trace = traces[alias]
        dest = root/'work/batch/final-handoff.txt'
        original = dest.read_bytes()
        require(digest(original) == trace['final_message_sha256'] == trace['published_sha256'],
                'sealed answer differs from delivered final message')
        dest.unlink()  # Fresh publication against the same seal in this temporary extraction.
        cli = [sys.executable, str(HERE.parents[1]/'factory.py'), 'batch', 'submit-handoff',
               '--workspace', str(root), '--run-dir', 'work/batch', '--stop-hook']
        # Exercise both observed omissions against the same batch before replaying real submissions.
        for answer in missing_citations:
            event = {'hook_event_name':'Stop', 'last_assistant_message':answer}
            p = subprocess.run(cli, input=json.dumps(event).encode(), capture_output=True, check=True)
            decision = json.loads(p.stdout)
            require(decision.get('decision') == 'block' and 'current review delivery' in decision['reason']
                    and not dest.exists(), 'previously observed omission was accepted')
        for row in attempts[alias]:
            event = {'hook_event_name':'Stop', 'last_assistant_message':row['answer']}
            p = subprocess.run(cli, input=json.dumps(event).encode(), capture_output=True, check=True)
            require(json.loads(p.stdout) == row['decision'], 'submission gate decision changed')
            if row['decision'].get('decision') == 'block':
                require(not dest.exists(), 'rejected draft published')
        require(dest.read_bytes() == original == attempts[alias][-1]['answer'].encode(), 'final delivery differs')
        # The original judge normalizes content digests. These batch handoffs use relative locators.
        require(normalize(original.decode(), root) == blind[alias]['handoff'], 'blind handoff differs from publication')
        raw = gzip.decompress((evidence/'journals'/f'{alias}.client.jsonl.gz').read_bytes())
        calls = [r for r in map(json.loads, raw.splitlines()) if r['name'] == 'batch']
        status = next(i for i,r in enumerate(calls) if r['args']['argv'][:1] == ['status'] and r['result'].get('ok'))
        early = [r for r in calls[:status] if r['args']['argv'][:1] == ['checkpoint']]
        require(all(not r['result'].get('ok') for r in early), 'checkpoint accepted before session read')
        if inspect is not None:
            inspect(alias, root)
        print(f'{alias}: {len(early)} early checkpoint calls; {len(attempts[alias])-1} blocked drafts; '
              f'{scores[alias]["total"]}/10')

    verify_dispatch(evidence, inspect=replay)


if __name__ == '__main__':
    verify_publication(HERE/'evidence')
