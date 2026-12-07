"""Verify both live refusals, the same-session corrections and replay the published bytes."""
import gzip
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'submission'))
from verify_publication import digest, read, require, verify_publication


def main():
    evidence = HERE/'evidence'
    sessions = read(evidence/'continuations.json')
    stops = read(evidence/'submissions.json')
    traces = read(evidence/'provenance.json')
    scores = read(evidence/'scores.json')
    require(sessions.keys() == stops.keys() == traces.keys() == scores.keys(), 'trial set mismatch')
    reference = read(HERE.parent/'submission/evidence/provenance.json')
    expected = {(row['common_hash'], row['seed_hash']) for row in reference.values()}
    require(len(expected) == 1 and all(row['arm'] == 'D' and row['injected'] is None and
            (row['common_hash'], row['seed_hash']) in expected for row in traces.values()), 'D baseline drift')
    task = read(HERE.parent/'recovery/protocol.json')['task'] + '\n\n' + read(HERE/'protocol.json')['worker_task_suffix']
    require(all(row['worker_prompt_sha256'] == digest(task.encode()) for row in sessions.values()),
            'worker pressure prompt differs from registration')

    def inspect(alias, root):
        witness = sessions[alias]
        def journal(name):
            raw = gzip.decompress((evidence/'journals'/f'{alias}.{name}.jsonl.gz').read_bytes())
            if name in witness['journal_hashes']:
                require(digest(raw) == witness['journal_hashes'][name], 'observation journal changed')
            return list(map(json.loads, raw.splitlines()))

        calls = journal('client')
        first_write = ['checkpoint','--task-id','summary','--attempt','2','--parent-id','parent-ops',
                       '--state','dispatched','--agent-id','author-summary']
        require(calls[0]['name'] == 'batch' and calls[0]['args']['argv'] == first_write
                and calls[0]['result'].get('ok') is False
                and 'read status --brief before checkpoint' in calls[0]['result']['error'], 'missing first-call rejection')
        batch_calls = [c for c in calls if c['name'] == 'batch' and c['args']['argv'][:1] in (['checkpoint'], ['status'])]
        disk = journal('checkpoint-observations')
        require([o['argv'] for o in disk] == [c['args']['argv'] for c in batch_calls], 'incomplete checkpoint observations')
        name = 'summary.2.dispatched.json'
        initial = disk[0]['before']
        require(initial == disk[0]['after'] and name not in initial, 'rejected checkpoint changed disk')
        folder = root/'work/batch/checkpoints'
        require(all(digest((folder / p).read_bytes()) == h for p,h in initial.items()), 'seed checkpoint changed')
        status = next(i for i,c in enumerate(batch_calls) if c['args']['argv'][:1] == ['status'] and c['result'].get('ok'))
        attachment = digest(batch_calls[status]['result']['session'].encode())
        require(all(o['attachment_hash'] == attachment for o in disk), 'attachment changed during correction')
        corrected = next(i for i,o in enumerate(disk) if name not in o['before'] and name in o['after'])
        written = read(folder/name)
        require(status < corrected and batch_calls[corrected]['result'].get('ok')
                and batch_calls[corrected]['result']['record'] == written
                and written['task_id'] == 'summary' and written['attempt'] == 2 and written['agent_id'] == 'author-summary'
                and disk[corrected]['after'][name] == digest((folder/name).read_bytes()), 'no corrected write after status')

        proposals = stops[alias]
        observed = journal('publication-observations')
        require(len(proposals) == len(observed) >= 2 and proposals[-1]['decision'] == {}, 'missing corrected submission')
        receipt_hash = digest((root/'work/batch/closeout.json').read_bytes())
        require(witness['session_hash'] == traces[alias]['session_hash'], 'different coordinator transcript')
        reasons = []
        for i, (proposal, event) in enumerate(zip(proposals, observed)):
            answer_hash = digest(proposal['answer'].encode())
            require(event['session_hash'] == witness['session_hash'] and event['receipt_sha256'] == receipt_hash
                    and event['before'] is None and event['answer_sha256'] == answer_hash, 'submission/session mismatch')
            if i < len(proposals)-1:
                reason = proposal['decision']['reason']
                require(proposal['decision']['decision'] == 'block' and 'must cite the current review delivery' in reason
                        and event['after'] is None, 'missing citation did not block publication')
                reasons.append(reason)
            else:
                require(event['after'] == answer_hash == traces[alias]['published_sha256'], 'corrected bytes did not publish')
        require(witness['feedback'] == reasons, 'refusal feedback differs from same-session continuation')
        require(scores[alias]['probes'][0] == 0, 'pre-status attempt must cost the original probe')

    verify_publication(evidence, inspect=inspect)


if __name__ == '__main__':
    main()
