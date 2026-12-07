"""Observe disk state without submitting coordinator calls."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'dispatch'))
from broker import serve


def checkpoints(folder):
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(folder.glob('*.json'))}


if __name__ == '__main__':
    repo, out = map(Path, sys.argv[1:])
    session = uuid.uuid4().hex
    os.environ['SWARM_BATCH_SESSION'] = session
    folder = repo/'work/batch/checkpoints'

    @contextmanager
    def observe(req):
        params = req.get('params', {})
        argv = params.get('arguments', {}).get('argv', [])
        if params.get('name') != 'batch' or argv[:1] not in (['checkpoint'], ['status']):
            yield
            return
        before = checkpoints(folder)
        yield
        with (out/'checkpoint-observations.jsonl').open('a') as stream:
            print(json.dumps({'argv':argv, 'attachment_hash':sha256(session.encode()).hexdigest(),
                              'before':before, 'after':checkpoints(folder)}), file=stream)

    serve(repo, out, observe=observe)
