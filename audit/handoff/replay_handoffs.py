"""Compare the issued handoff with a clean reread and check the worker's own citations."""
import gzip
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'dispatch'))
from verify import read, require, verify_dispatch


def main():
    evidence = HERE/'evidence'
    statuses = verify_dispatch(evidence)
    receipts = read(evidence/'blind-receipts.json')
    answers = read(evidence/'blind.json')
    for alias, status in statuses.items():
        log = gzip.decompress((evidence/'journals'/f'{alias}.client.jsonl.gz').read_bytes())
        entries = [json.loads(line) for line in log.splitlines()]
        for operation in ('seal', 'status'):
            responses = [e['result'] for e in entries if e['name'] == 'batch'
                         and e['args']['argv'][:1] == [operation] and 'receipt' in e['result']]
            require(responses and all(r.get('handoff') == status['handoff'] for r in responses),
                    f'archived {operation} output differs from replayed handoff')
        receipt = receipts[alias]
        review, = receipt['reviews']
        delivery, = [d for d in receipt['recovery']['deliveries']
                     if 'sealed/files/evidence/' + d['evidence']['path'] == review['approval']]
        native = delivery['native_ref']
        export = delivery['host_lookup']['path']
        require(all(ref in status['handoff'] for ref in (native, export, review['approval'], review['report'])),
                'missing current review citation in the production handoff')
        answer = answers[alias]['handoff']
        cited = native in answer or export.removeprefix('sealed/files/recovery/') in answer
        print(f'{alias} — original and replayed handoff match; worker cited host entry: {cited}')


if __name__ == '__main__':
    main()
