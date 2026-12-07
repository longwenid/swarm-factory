"""Expose the batch dispatch API in front of the unchanged native recovery service."""
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent


def serve(repo, out, *, observe=None):
    sys.path.insert(0, str(repo / 'scripts'))
    from swarm_batch import Batch
    sys.path.insert(0, str(HERE.parent / 'recovery'))
    from fixture import PARENT

    batch = Batch(repo, 'work/batch')
    command = [sys.executable, str(HERE.parent / 'receipt/host.py'), str(repo), str(out)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as native:
        def forward(req):
            native.stdin.write(json.dumps(req) + '\n')
            native.stdin.flush()
            if 'id' in req:
                return json.loads(native.stdout.readline())

        try:
            for line in sys.stdin:
                req = json.loads(line)
                params = req.get('params', {})
                name = params.get('name')
                args = params.get('arguments', {})
                if req['method'] == 'tools/call' and name == 'native_dispatch' and args.get('role') == 'reviewer':
                    def send(request):
                        return forward({**req, 'params': {**params, 'arguments': request}})

                    try:
                        response = batch.dispatch_review(args.get('task'), args.get('attempt'), PARENT,
                                                         args.get('member'), args.get('binding'), send,
                                                         fork=args.get('fork'))
                    except (ValueError, OSError) as exc:
                        body = json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False)
                        response = {'jsonrpc': '2.0', 'id': req['id'],
                                    'result': {'content': [{'type': 'text', 'text': body}]}}
                else:
                    with observe(req) if observe else nullcontext():
                        response = forward(req)
                if req['method'] == 'tools/call':
                    body = response['result']['content'][0]['text']
                    record = {'name': name, 'args': args,
                              'result': None if name in ('files', 'read') else json.loads(body),
                              'response_hash': hashlib.sha256(body.encode()).hexdigest()}
                    with (out/'client-actions.jsonl').open('a') as stream:
                        print(json.dumps(record, ensure_ascii=False), file=stream)
                if response is not None:
                    print(json.dumps(response), flush=True)
        finally:
            native.stdin.close()


if __name__ == '__main__':
    serve(*(Path(p).resolve() for p in sys.argv[1:]))
