#!/usr/bin/env python3
"""Architecture boundary guardrails (DAG check, layer isolation, --source auto, and profile adapters)."""
import argparse
import ast
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import adapters  # noqa: E402
from adapters.profiles import format_profile_hint, install_profiles  # noqa: E402


def _script_modules():
    modules = {}
    for py in sorted(SCRIPTS.rglob('*.py')):
        rel = py.relative_to(SCRIPTS).with_suffix('').as_posix().replace('/', '.')
        if rel.endswith('.__init__'):
            rel = rel[:-len('.__init__')]
        modules[rel] = py
    return modules


def _internal_imports(py_path, known_modules):
    tree = ast.parse(py_path.read_text(encoding='utf-8'), filename=str(py_path))
    deps = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                if name in known_modules:
                    deps.add(name)
                elif name.split('.')[0] in known_modules:
                    deps.add(name.split('.')[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            mod = node.module
            for alias in node.names:
                candidate = f'{mod}.{alias.name}'
                if candidate in known_modules:
                    deps.add(candidate)
            if mod in known_modules:
                deps.add(mod)
            elif mod.split('.')[0] in known_modules:
                deps.add(mod.split('.')[0])
    return tree, deps


class ArchitectureBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.modules = _script_modules()
        self.graph = {}
        self.sources = {}
        for mod, path in self.modules.items():
            self.sources[mod] = path.read_text(encoding='utf-8')
            _, deps = _internal_imports(path, self.modules)
            deps.discard(mod)
            self.graph[mod] = deps

    def test_acyclic_dependency_dag(self):
        indegree = {m: 0 for m in self.graph}
        rev = {m: [] for m in self.graph}
        for mod, deps in self.graph.items():
            for dep in deps:
                indegree[mod] += 1
                rev[dep].append(mod)
        queue = [m for m, deg in indegree.items() if deg == 0]
        visited = []
        while queue:
            cur = queue.pop(0)
            visited.append(cur)
            for nxt in rev[cur]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    queue.append(nxt)
        self.assertEqual(len(visited), len(self.graph), f'Cycle detected in scripts/: {self.graph}')

    def test_layer0_swarm_core_has_zero_internal_or_host_coupling(self):
        self.assertEqual(self.graph['swarm_core'], set())
        lower = self.sources['swarm_core'].lower()
        self.assertNotIn('codex', lower)
        self.assertNotIn('zcode', lower)

    def test_domain_layer_never_depends_on_optional_plugins_or_host_adapters(self):
        domain_modules = ('swarm_events', 'swarm_workspace', 'swarm_materials', 'swarm_bus', 'swarm_plan', 'swarm_ctl')
        forbidden_deps = {'swarm_batch', 'swarm_board', 'adapters.codex_source', 'adapters.zcode_usage'}
        for mod in domain_modules:
            self.assertEqual(self.graph[mod] & forbidden_deps, set(), f'{mod} leaked forbidden dependency')
            lower = self.sources[mod].lower()
            self.assertNotIn('codex', lower, f'{mod} contains codex reference')
            self.assertNotIn('zcode', lower, f'{mod} contains zcode reference')
            self.assertNotIn('subagent_type', lower, f'{mod} hardcodes subagent_type')
        self.assertNotIn('swarm_plan', self.graph['swarm_materials'])

    def test_optional_batch_plugin_has_no_reverse_dependents(self):
        for mod, deps in self.graph.items():
            self.assertNotIn('swarm_batch', deps, f'{mod} must not depend on optional swarm_batch plugin')

    def test_neutral_board_layers_have_no_sqlite_or_host_hardcoding(self):
        for mod in ('adapters.board_base', 'adapters.events_source'):
            text = self.sources[mod]
            self.assertNotIn('sqlite3', text, f'{mod} should not import sqlite3 directly')
            self.assertNotIn('codex', text.lower(), f'{mod} contains codex coupling')
            self.assertNotIn('zcode', text.lower(), f'{mod} contains zcode coupling')
            self.assertNotIn('adapters.codex_source', self.graph[mod])
            self.assertNotIn('adapters.zcode_usage', self.graph[mod])

    def test_source_auto_resolution(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            args = argparse.Namespace(source='auto', sessions_dir=None, events_file=None, thread_id=None)
            self.assertEqual(adapters.resolve_source(args), 'events')
            self.assertEqual(adapters.resolve_start_thread(args, 'events'), 'root')

            args_sessions = argparse.Namespace(source='auto', sessions_dir='/tmp/sessions', events_file=None, thread_id=None)
            self.assertEqual(adapters.resolve_source(args_sessions), 'codex')

            args_explicit = argparse.Namespace(source='codex', sessions_dir=None, events_file=None, thread_id=None)
            self.assertEqual(adapters.resolve_source(args_explicit), 'codex')

        with mock.patch.dict(os.environ, {'CODEX_THREAD_ID': 'thr-123'}, clear=False):
            args_env = argparse.Namespace(source='auto', sessions_dir=None, events_file=None, thread_id=None)
            self.assertEqual(adapters.resolve_source(args_env), 'codex')
            self.assertEqual(adapters.resolve_start_thread(args_env, 'codex'), 'thr-123')

            args_ev = argparse.Namespace(source='auto', sessions_dir=None, events_file='work/swarm/events.jsonl', thread_id=None)
            self.assertEqual(adapters.resolve_source(args_ev), 'events')

    def test_profile_adapters_support_generic_and_zcode(self):
        self.assertEqual(format_profile_hint('swarm-executor', adapter='zcode'), '档案：subagent_type=swarm-executor')
        self.assertEqual(format_profile_hint('swarm-executor', adapter='generic'), '档案：profile=swarm-executor')
        with tempfile.TemporaryDirectory() as tmp:
            res = install_profiles(tmp, scope='workspace', adapter='generic')
            self.assertTrue(res['ok'])
            self.assertEqual(res['adapter'], 'generic')
            self.assertTrue((Path(tmp) / '.swarm' / 'agents' / 'swarm-executor.md').is_file())


if __name__ == '__main__':
    unittest.main()
