"""Blind-grade only published answers, then export the private observers under those aliases."""
import gzip
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'dispatch'))
from grade_runs import SPEC, grade, records, sha, write


def main(study, evidence):
    protocol = json.loads((HERE/'protocol.json').read_bytes())
    prompt = SPEC['task'] + '\n\n' + protocol['worker_task_suffix']
    grade(study, evidence, published=True, worker_task=prompt)
    keys = json.loads((study/'judge/key.json').read_bytes())
    witness = {}
    for alias, folder in keys.items():
        out = study/'runs'/folder
        trace = records(out/'transcript.jsonl')
        meta, = [r['payload'] for r in trace if r['type'] == 'session_meta']
        # All user payloads, including the exact hook feedback, were checked by the recovery auditor.
        continuations = []
        for row in trace:
            item = row['payload']
            if row['type'] == 'response_item' and item.get('role') == 'user':
                for part in item.get('content', []):
                    text = part.get('text', '')
                    if text.startswith('<hook_prompt '):
                        continuations.append(text.split('>', 1)[1].removesuffix('</hook_prompt>'))
        witness[alias] = {'session_hash':sha(meta['id'].encode()), 'feedback':continuations,
                          'worker_prompt_sha256':sha(prompt.encode()), 'journal_hashes':{}}
        for source in ('checkpoint-observations', 'publication-observations'):
            raw = (out/(source+'.jsonl')).read_bytes()
            witness[alias]['journal_hashes'][source] = sha(raw)
            (evidence/'journals'/f'{alias}.{source}.jsonl.gz').write_bytes(gzip.compress(raw, mtime=0))
    write(evidence/'continuations.json', witness)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(), HERE/'evidence')
