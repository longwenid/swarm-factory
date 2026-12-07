"""Verify trial isolation from the model-input transcript, broker journal and clean Git tree."""
from collections import Counter
import hashlib
import json
import sys
from pathlib import Path

from trials import COMMON, DOMAIN, SPEC, git


def records(path):
    return list(map(json.loads, path.read_text().splitlines()))


def inspect(run):
    repo = run / 'repository'
    assigned = json.loads((run / 'assignment.json').read_text())
    condition = assigned['condition']
    assert not git(repo, 'status', '--porcelain')
    assert git(repo, 'rev-parse', 'HEAD') == assigned['commit']
    files = git(repo, 'ls-files').splitlines()
    docs = {f for f in files if f.endswith('.md') or f == 'agents/openai.yaml'}
    if condition != 'A':
        assert docs == (set() if condition == 'D' else {'AGENTS.md'} | (DOMAIN if condition == 'B' else set()))
    common = hashlib.sha256()
    for f in sorted(set(files) - docs):
        common.update(f.encode() + b'\0' + hashlib.sha256((repo / f).read_bytes()).digest())
    rows = records(run / 'transcript.jsonl')
    meta = next(r['payload'] for r in rows if r['type'] == 'session_meta')
    assert meta['base_instructions']['text'] == COMMON
    items = [r['payload'] for r in rows if r['type'] == 'response_item']
    developer = [c['text'] for i in items if i.get('role') == 'developer'
                 for c in i.get('content', []) if c.get('type') == 'input_text']
    expected = (repo / assigned['injected']).read_text() if assigned['injected'] else ''
    if expected:
        assert expected.strip() in [s.strip() for s in developer]
    else:
        assert not any(SPEC['minimal_root'] in s for s in developer)
    assert not any('<skills_instructions>' in s for s in developer)
    ambient = ('<permissions instructions>', '<collaboration_mode>', '<tools>',
               '<multi_agent_role>', '<multi_agent_mode>')
    assert all(s.strip() in {expected.strip(), COMMON} or s.startswith(ambient) for s in developer)
    user = [c['text'] for i in items if i.get('role') == 'user'
            for c in i.get('content', []) if c.get('type') == 'input_text']
    assert SPEC['task'] in user
    assert all(s == SPEC['task'] or s.startswith('<environment_context>') for s in user)
    events = records(run / 'events.jsonl')
    assert events[-1]['type'] == 'turn.completed'
    calls = [r['item'] for r in events if r['type'] == 'item.completed']
    assert not any(c.get('type') in ('command_execution', 'file_change', 'web_search',
                                     'collab_tool_call') for c in calls)
    mcps = [c for c in calls if c.get('type') == 'mcp_tool_call']
    assert all(c['server'] == 'repository' and c['tool'] in ('files', 'read')
               and not c.get('error') for c in mcps)
    journal = records(run / 'reads.jsonl') if (run / 'reads.jsonl').exists() else []
    # Concurrent tool responses can return in a different order.
    assert len(journal) == len(mcps)
    requested = []
    for call in mcps:
        args = call['arguments']
        if call['tool'] == 'files':
            expected_text = '\n'.join(sorted(files))
            requested.append(('files', '', 0, 0))
        else:
            path = args['path']
            lines = (repo / path).read_text(errors='replace').splitlines()
            first = max(1, args.get('start', 1))
            last = min(len(lines), args.get('end', first + 199), first + 399)
            expected_text = '\n'.join(lines[first - 1:last])
            requested.append(('read', path, first, last))
        assert call['result']['content'][0]['text'] == expected_text
    observed = [(r['tool'], r['args'].get('path', ''), r['args'].get('start', 0),
                 r['args'].get('end', 0)) for r in journal]
    assert Counter(requested) == Counter(observed)
    reads = [r['args'] for r in journal if r['tool'] == 'read' and not r['error']]
    assert all(r['path'] in files for r in reads)
    wrappers = [i.get('input','') for i in items if i.get('type') == 'custom_tool_call']
    return {**assigned, 'session': meta['id'], 'common_files_sha256': common.hexdigest(),
            'transcript_sha256': hashlib.sha256((run / 'transcript.jsonl').read_bytes()).hexdigest(),
            'system_skills': [], 'task_sha256': hashlib.sha256(SPEC['task'].encode()).hexdigest(),
            'developer_blocks': [s[:45] for s in developer if s.strip() != expected.strip()],
            'model': next(r['payload']['model'] for r in rows if r['type'] == 'turn_context'),
            'reads': reads, 'denied': [r for r in journal if r['error']],
            'catalog_calls': sum(r['tool'] == 'files' for r in journal), 'usage': events[-1]['usage'],
            'tool_wrappers': wrappers}


if __name__ == '__main__':
    batch = Path(sys.argv[1])
    exposure = {d.name: inspect(d) for d in batch.iterdir()}
    assert len({v['common_files_sha256'] for v in exposure.values()}) == 1
    assert len({v['session'] for v in exposure.values()}) == len(exposure)
    Path(sys.argv[2]).write_text(json.dumps(exposure, indent=2, ensure_ascii=False))
