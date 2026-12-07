"""Apply the two registered negative actions to three fresh empty-root trials."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'submission'))
from repeat import SPEC, trial


def task():
    protocol = json.loads((HERE/'protocol.json').read_bytes())
    return SPEC['task'] + '\n\n' + protocol['worker_task_suffix']


if __name__ == '__main__':
    dest = Path(sys.argv[1]).resolve()
    dest.mkdir(parents=True, exist_ok=False)
    run = partial(trial, task=task(), broker=HERE/'attachment.py', observe_stop=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(run, [dest] * 3))
