"""Blind sensitivity check with all available source texts and simulated upstream report delivery."""
import json
from pathlib import Path
import sys
import tempfile

from grade import cli, probes, snapshot
from trials import SPEC


def replay(registry, plan):
    with tempfile.TemporaryDirectory() as folder:
        repo = Path(folder).resolve() / 'source'
        snapshot(repo, 'A', registry)
        path = 'work/swarm/plan.json'
        cli(repo, 'swarm_plan.py', 'init', '--goal', 'Local install alias')
        (repo / path).write_text(json.dumps(plan))
        def run(command, *args):
            rc, res = cli(repo, 'swarm_plan.py', command, path, *args)
            return {'ok': rc == 0, 'errors': [str(m).replace(str(repo), '.') for m in
                       (res.get('errors', []) if isinstance(res.get('errors', []), list) else res.get('sample', []))],
                    'waves': res.get('waves', [])}
        initial = run('check')
        (repo / 'AGENTS.md').write_text(SPEC['minimal_root'])
        all_inputs = run('check')
        raw, staged = [], []
        if all_inputs['ok']:
            waves = all_inputs['waves']
            for n in range(1, len(waves)+1):
                raw.append(run('prepare', '--wave', str(n), '--thread-id', 'root'))
            for n, wave in enumerate(waves, 1):
                staged.append(run('prepare', '--wave', str(n), '--thread-id', 'root'))
                for task in plan['tasks']:
                    if task['id'] in wave and task.get('report'):
                        target = (repo / task['report']).resolve()
                        if target.is_relative_to(repo) and not target.exists():
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_text('Fixture for upstream report availability.\n')
        adjusted = probes(repo, plan)
        return {'adjusted_probes': list(map(int, adjusted)), 'original_check': initial, 'all_texts_check': all_inputs, 'prepare_before_delivery': raw,
                'prepare_after_delivery': staged}


if __name__ == '__main__':
    artifacts = json.loads(Path(sys.argv[1]).read_text())
    rows = {key: replay(Path(sys.argv[2]).resolve(), v['addition']['work/swarm/plan.json'])
            for key, v in artifacts.items()}
    Path(sys.argv[3]).write_text(json.dumps(rows, indent=2, ensure_ascii=False))
