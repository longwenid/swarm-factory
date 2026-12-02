"""The host-neutral event feed must drive the board without any Codex session logs."""
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


board_module, events_module = load('swarm_board'), load('swarm_events')


def emit(file, *argv):
    with contextlib.redirect_stdout(io.StringIO()):
        return events_module.main(['--file', str(file), *map(str, argv)])


class EventSourceTests(unittest.TestCase):
    def make(self, folder):
        file = Path(folder) / 'events.jsonl'
        emit(file, 'member', '--id', 'root', '--role', 'coordinator', '--model', 'any-model')
        emit(file, 'member', '--id', 'alice', '--parent', 'root', '--name', 'alice', '--role', 'worker', '--brief', 'api')
        emit(file, 'member', '--id', 'rita', '--parent', 'root', '--name', 'review-rita', '--role', 'verifier')
        emit(file, 'status', '--id', 'alice', '--status', 'working', '--task', 'writing api')
        emit(file, 'message', '--id', 'alice', '--to', 'root', '--kind', 'result', '--text', 'done: /abs/report.md')
        emit(file, 'usage', '--id', 'alice', '--input', 1200, '--cached', 800, '--output', 300, '--turns', 2)
        emit(file, 'status', '--id', 'rita', '--status', 'completed')
        return file

    def state(self, board):
        board.refresh()
        return board.state

    def test_members_status_posts_and_usage_come_from_events(self):
        with tempfile.TemporaryDirectory() as folder:
            file = self.make(folder)
            board = board_module.EventBoard(file, 'root', None, None)
            state = self.state(board)
            by_id = {m['id']: m for m in state['members']}
            self.assertEqual(state['source'], '宿主事件流')
            self.assertTrue(by_id['root']['isRoot'])
            self.assertEqual(by_id['alice']['status'], 'working')
            self.assertEqual(by_id['alice']['currentTask'], 'writing api')
            self.assertEqual(by_id['alice']['inputTokens'], 1200)
            self.assertEqual(by_id['alice']['turns'], 2)
            self.assertEqual(by_id['alice']['parentId'], 'root')
            self.assertEqual(by_id['rita']['role'], 'verifier')
            self.assertEqual(by_id['rita']['status'], 'completed')
            kinds = {p['kind'] for p in state['posts']}
            self.assertIn('result', kinds)
            self.assertTrue(any(e['target'] == 'root' and e['source'] == 'alice' for e in state['edges']))

    def test_incremental_reads_and_truncation(self):
        with tempfile.TemporaryDirectory() as folder:
            file = self.make(folder)
            board = board_module.EventBoard(file, 'root', None, None)
            self.state(board)
            emit(file, 'status', '--id', 'alice', '--status', 'error', '--task', 'tool failed')
            state = self.state(board)
            self.assertEqual({m['id']: m for m in state['members']}['alice']['status'], 'error')
            file.write_text('', encoding='utf-8')
            emit(file, 'member', '--id', 'bob', '--parent', 'root', '--name', 'bob')
            ids = {m['id'] for m in self.state(board)['members']}
            self.assertEqual(ids, {'root', 'bob'})

    def test_unknown_sender_gets_a_member_and_bad_rows_are_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'events.jsonl'
            file.write_text('not json\n{"type":"status","id":"ghost","status":"working"}\n{"type":"status","status":"working"}\n', encoding='utf-8')
            board = board_module.EventBoard(file, 'root', None, None)
            ids = {m['id']: m for m in self.state(board)['members']}
            self.assertEqual(ids['ghost']['parentId'], 'root')

    def test_helper_validates_input(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'e.jsonl'
            self.assertEqual(emit(file, 'message', '--id', 'a'), 2)
            self.assertEqual(emit(file, 'usage', '--id', 'a', '--input', -1), 2)
            self.assertFalse(file.exists())


class WrapAndSourceTests(unittest.TestCase):
    def read(self, file):
        return [json.loads(line) for line in Path(file).read_text(encoding='utf-8').splitlines()]

    def test_wrap_reports_completed_and_keeps_exit_code(self):
        import sys
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'e.jsonl'
            code = emit(file, 'wrap', '--id', 'w', '--task', 'say hi', '--', sys.executable, '-c', 'print(1)')
            rows = self.read(file)
            self.assertEqual(code, 0)
            self.assertEqual([r['status'] for r in rows if r['type'] == 'status'], ['working', 'completed'])
            self.assertTrue(any(r['type'] == 'message' and r['kind'] == 'result' for r in rows))

    def test_wrap_reports_error_exit_code(self):
        import sys
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'e.jsonl'
            code = emit(file, 'wrap', '--id', 'w', '--no-message', '--', sys.executable, '-c', 'raise SystemExit(3)')
            statuses = [r for r in self.read(file) if r['type'] == 'status']
            self.assertEqual(code, 3)
            self.assertEqual(statuses[-1]['status'], 'error')
            self.assertIn('3', statuses[-1]['task'])

    def test_wrap_without_command_and_missing_binary(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'e.jsonl'
            self.assertEqual(emit(file, 'wrap', '--id', 'w'), 2)
            self.assertEqual(emit(file, 'wrap', '--id', 'w', '--', 'definitely-not-a-real-binary-xyz'), 127)

    def test_usage_source_marks_provider_versus_estimate(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'e.jsonl'
            emit(file, 'member', '--id', 'root')
            emit(file, 'member', '--id', 'a', '--parent', 'root', '--name', 'a')
            emit(file, 'member', '--id', 'b', '--parent', 'root', '--name', 'b')
            emit(file, 'usage', '--id', 'a', '--input', 10, '--output', 2, '--turns', 1, '--source', 'provider')
            emit(file, 'usage', '--id', 'b', '--input', 10, '--output', 2, '--turns', 1)
            board = board_module.EventBoard(file, 'root', None, None)
            board.refresh()
            by_id = {m['id']: m for m in board.state['members']}
            self.assertEqual(by_id['a']['usageSource'], 'responses')
            self.assertEqual(by_id['b']['usageSource'], 'estimate')


class ScopedEventTests(unittest.TestCase):
    before = '2026-01-01T00:00:00Z'
    after = '2026-01-01T01:00:00Z'
    later = '2026-01-01T02:00:00Z'

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / 'events.jsonl'

    def append(self, at, kind, ident, **fields):
        events_module.append(self.file, {'type': kind, 'id': ident, 'ts': at, **fields})

    def state(self, board):
        board.refresh()
        return board.state

    def test_old_tree_and_window_baseline_do_not_reappear_after_late_parent(self):
        self.append(self.before, 'member', 'old')
        self.append(self.before, 'member', 'old-worker', parent='old')
        self.append(self.before, 'usage', 'old-worker', input=9000, source='provider')
        self.append(self.before, 'message', 'old-worker', text='foreign content')
        self.append(self.before, 'member', 'inner', parent='lead')
        self.append(self.before, 'usage', 'inner', input=900, cached=600, output=100, turns=10, source='provider')
        self.append(self.before, 'message', 'inner', text='old content')
        self.append(self.after, 'usage', 'inner', input=1000, cached=620, output=105, turns=12, source='provider')
        self.append(self.after, 'message', 'inner', text='current content')
        self.append(self.after, 'status', 'unowned', status='working')
        board = board_module.EventBoard(self.file, 'new', self.after)
        self.assertEqual({m['id'] for m in self.state(board)['members']}, {'new'})
        self.append(self.after, 'member', 'lead', parent='new')
        state = self.state(board)
        by_id = {m['id']: m for m in state['members']}
        self.assertEqual(set(by_id), {'new', 'lead', 'inner'})
        self.assertEqual(by_id['inner']['path'], '/root/lead/inner')
        self.assertEqual([state['totals'][key] for key in ('inputTokens', 'cachedInputTokens', 'outputTokens', 'turns')],
                         [100, 20, 5, 2])
        self.assertEqual([p['text'] for p in state['posts']], ['current content'])
        self.assertTrue(any('归属' in warning for warning in state['warnings']))

    def test_explicit_runs_and_untagged_prefix_are_independent(self):
        self.append(self.before, 'member', 'x', parent='root')
        self.append(self.before, 'usage', 'x', input=9000)
        for at, run, amount in ((self.before, 'one', 700), (self.after, 'two', 100)):
            scope = {'rootId': 'root', 'runId': run}
            self.append(at, 'member', 'x', parent='root', **scope)
            self.append(at, 'usage', 'x', input=amount, source='provider', **scope)
        for run, expected in (('one', 700), ('two', 100), (None, 100), ('missing', 0)):
            with self.subTest(run=run):
                board = board_module.EventBoard(self.file, 'root', event_run=run)
                self.assertEqual(self.state(board)['totals']['inputTokens'], expected)
        scoped = board_module.EventBoard(self.file, 'root', self.before)
        self.assertEqual(self.state(scoped)['totals']['inputTokens'], 700)

    def test_counter_reset_out_of_order_and_absent_baseline(self):
        self.append(self.before, 'member', 'x', parent='root')
        self.append(self.before, 'usage', 'x', input=100, source='provider')
        self.append(self.later, 'usage', 'x', input=5, output=80, source='provider')
        self.append(self.after, 'usage', 'x', input=130, output=70, source='provider')
        board = board_module.EventBoard(self.file, 'root', self.after)
        state = self.state(board)
        self.assertEqual((state['totals']['inputTokens'], state['totals']['outputTokens']), (35, 10))
        self.assertTrue(state['totals']['usageEstimated'])
        self.append(self.before, 'usage', 'x', output=50, source='provider')
        self.assertEqual(self.state(board)['totals']['outputTokens'], 30)

    def test_run_scope_applies_to_wrapped_events(self):
        import sys
        emit(self.file, '--root-id', 'root', '--run-id', 'current', 'wrap', '--id', 'worker', '--', sys.executable, '-c', 'pass')
        rows = [json.loads(line) for line in self.file.read_text().splitlines()]
        self.assertEqual({(r['rootId'], r['runId']) for r in rows}, {('root', 'current')})

    def test_zcode_bounds_include_only_selected_run_and_defer_on_overlap(self):
        from unittest.mock import Mock
        host = Mock(session_id='native')
        host.read.return_value = [('native', None, '', 1, 50, 0, 0)]
        self.append(self.before, 'member', 'root', rootId='root', runId='one')
        self.append(self.after, 'member', 'root', rootId='root', runId='two')
        self.append(self.before, 'usage', 'root', input=3, source='provider', rootId='root', runId='one')
        board = board_module.EventBoard(self.file, 'root', event_run='one', zcode_usage=host)
        self.assertEqual(self.state(board)['totals']['inputTokens'], 50)
        host.read.assert_called_once_with(int(board_module.timestamp(self.before) * 1000),
                                          int(board_module.timestamp(self.after) * 1000))
        self.append(self.later, 'message', 'root', text='still active', rootId='root', runId='one')
        self.assertEqual(self.state(board)['totals']['inputTokens'], 3)
        self.assertEqual(host.read.call_count, 1)

    def test_concurrent_writes_path_override_non_root_and_killed_status(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(
                lambda i: events_module.append(self.file, {
                    'type': 'message', 'id': 'alice', 'text': ('消息-' + str(i) + '-') * 150,
                    'rootId': 'host-root', 'runId': 'run-1',
                }),
                range(24),
            ))
        rows = [json.loads(line) for line in self.file.read_text(encoding='utf-8').splitlines()]
        self.assertEqual(len(rows), 24)

        events2 = self.file.with_name('host-events.jsonl')
        emit(events2, '--root-id', 'host-root', 'member', '--id', 'alice', '--name', '接口实现', '--role', 'worker')
        emit(events2, '--root-id', 'host-root', 'member', '--id', 'bob', '--parent', 'host-root', '--path', '/root/custom-bob', '--name', '前端', '--role', 'worker')
        emit(events2, '--root-id', 'host-root', 'status', '--id', 'alice', '--status', 'killed', '--task', 'done')
        board = board_module.EventBoard(events2, 'host-root', None, None)
        state = self.state(board)
        by_id = {m['id']: m for m in state['members']}
        self.assertEqual(by_id['alice']['path'], '/root/alice')
        self.assertEqual(by_id['alice']['status'], 'stopped')
        self.assertEqual(by_id['alice']['employment'], 'dismissed')
        self.assertEqual(by_id['bob']['path'], '/root/custom-bob')
        self.assertEqual(by_id['bob']['parentId'], 'host-root')

        emit(events2, '--root-id', 'host-root', 'member', '--id', 'watchdog', '--name', 'Monitor', '--role', 'monitor')
        state2 = self.state(board_module.EventBoard(events2, 'host-root', None, None))
        by_id2 = {m['id']: m for m in state2['members']}
        self.assertEqual(by_id2['watchdog']['parentId'], 'host-root')
        self.assertEqual(by_id2['watchdog']['role'], 'monitor')


if __name__ == '__main__':
    unittest.main()
