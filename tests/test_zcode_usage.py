"""An event-fed board shows the usage ZCode recorded for the session that spawned its members."""
import contextlib
import importlib.util
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


board_module, events_module = load('swarm_board'), load('swarm_events')

# The columns the board reads, with the names and index ZCode's own schema uses.
SCHEMA = '''
    CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT, path TEXT, title TEXT);
    CREATE TABLE model_usage (id TEXT PRIMARY KEY, session_id TEXT, turn_id TEXT, status TEXT, started_at INTEGER,
                              input_tokens INTEGER, cache_read_input_tokens INTEGER, output_tokens INTEGER);
    CREATE INDEX model_usage_session_turn_idx ON model_usage(session_id, turn_id);
'''


def call(ident, session, at, status='completed', tokens=(100, 80, 10)):
    return (ident, session, 'turn', status, at, *tokens)


def fixture(base):
    """A workspace whose coordinator dispatched alice, rita and bob, and the ZCode records behind them."""
    ws, other = base / '小说 项目', base / 'other'
    events = ws / 'work/swarm/events.jsonl'
    for argv in (('member', '--id', 'root', '--role', 'coordinator'),
                 ('member', '--id', 'alice', '--parent', 'root', '--name', 'alice', '--role', 'worker'),
                 ('member', '--id', 'rita', '--parent', 'root', '--name', 'review-rita', '--role', 'verifier'),
                 ('member', '--id', 'bob', '--parent', 'root', '--name', 'bob', '--role', 'worker')):
        with contextlib.redirect_stdout(io.StringIO()):
            events_module.main(['--file', str(events), *argv])
    (ws / 'work/swarm/plan.json').write_text(json.dumps({'tasks': [{'id': 'alice', 'owner': 'alice'},
                                                                   {'id': 'review', 'owner': 'rita'}]}), encoding='utf-8')
    here, elsewhere = str(ws), str(other)
    sessions = [
        ('sess_main', None, here, here, '[$swarm] 总纲质检'),
        ('sub_a', 'sess_main', here, here, '任务 alice（executor）：write api'),
        ('sub_a2', 'sub_a', here, here, 'helper alice spawned herself'),
        ('sub_r', 'sess_main', here, here, '任务 review（reviewer）：check api'),
        ('sub_x', 'sess_main', here, here, 'scratch work'),
        ('sess_other', None, elsewhere, elsewhere, 'another project'),
        ('sub_other', 'sess_other', elsewhere, elsewhere, '任务 alice（executor）：the same task name in another project'),
    ]
    calls = [
        call('1', 'sess_main', 1000), call('2', 'sess_main', 2000, tokens=(200, 160, 20)),
        call('3', 'sess_main', 3000, status='error', tokens=(0, 0, 0)),
        call('4', 'sess_main', 3000, status='cancelled', tokens=(999, 0, 99)),
        call('5', 'sub_a', 1000, tokens=(1000, 900, 100)), call('6', 'sub_a2', 1000, tokens=(500, 400, 50)),
        call('7', 'sub_r', 1000, tokens=(300, 200, 30)), call('8', 'sub_r', 2000, tokens=(300, 200, 30)),
        call('9', 'sub_x', 1000, tokens=(777, 700, 70)),
        call('10', 'sub_other', 1000, tokens=(5000, 0, 500)),
    ]
    db = base / 'zcode db.sqlite'
    connection = sqlite3.connect(db)
    try:
        with connection:
            connection.executescript(SCHEMA)
            connection.executemany('INSERT INTO session VALUES (?, ?, ?, ?, ?)', sessions)
            connection.executemany('INSERT INTO model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?)', calls)
    finally:
        # `with connection` only ends the transaction; Windows cannot delete a file that is still open.
        connection.close()
    return ws, events, db


def counters(member):
    return tuple(member[key] for key in ('inputTokens', 'cachedInputTokens', 'outputTokens', 'turns'))


class ZCodeUsageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ws, self.events, self.db = fixture(Path(self.temp.name))

    def board(self, since=None, db=True):
        usage = board_module.ZCodeUsage('sess_main', self.ws, db=self.db) if db else None
        return board_module.EventBoard(self.events, 'root', since, self.ws, usage)

    def refreshed(self, since=None, db=True):
        board = self.board(since, db)
        board.refresh()
        return board, {member['id']: member for member in board.state['members']}

    def test_members_get_the_usage_of_their_own_sessions(self):
        board, by_id = self.refreshed()
        # The coordinator's own calls plus the scratch session it spawned outside the plan.
        self.assertEqual(counters(by_id['root']), (1077, 940, 100, 3))
        # alice's helper rolls up to her; the task id "review" reaches rita through the plan's owner.
        self.assertEqual(counters(by_id['alice']), (1500, 1300, 150, 2))
        self.assertEqual(counters(by_id['rita']), (600, 400, 60, 2))
        # bob was never dispatched: nothing is invented for him.
        self.assertEqual(counters(by_id['bob']), (0, 0, 0, 0))
        self.assertEqual(by_id['bob']['usageSource'], 'no_activity')
        self.assertEqual({by_id[ident]['usageSource'] for ident in ('root', 'alice', 'rita')}, {'responses'})
        self.assertEqual(board.state['usageSource'], 'zcode')

    def test_totals_cover_the_whole_session_tree(self):
        board, _ = self.refreshed()
        totals = board.state['totals']
        # Failed and cancelled calls carry no usage; the other project's "alice" is not in this tree.
        self.assertEqual((totals['turns'], totals['inputTokens'], totals['outputTokens']), (7, 3177, 310))
        self.assertEqual(totals['totalTokens'], 3487)
        self.assertFalse(totals['usageEstimated'])
        # What went to the coordinator on behalf of undeclared sessions is said out loud.
        self.assertTrue(any('协调者派生的 1 个子会话未对应到成员（1 次请求，847 token），用量已计入主控' in note
                            for note in board.state['warnings']))

    def test_recorded_usage_replaces_an_estimate_from_events(self):
        with contextlib.redirect_stdout(io.StringIO()):
            events_module.main(['--file', str(self.events), 'usage', '--id', 'alice', '--input', '10', '--output', '2', '--turns', '1'])
        _, by_id = self.refreshed()
        self.assertEqual(counters(by_id['alice']), (1500, 1300, 150, 2))
        self.assertEqual(by_id['alice']['usageSource'], 'responses')
        # Members the session does not cover keep what the events said.
        with contextlib.redirect_stdout(io.StringIO()):
            events_module.main(['--file', str(self.events), 'usage', '--id', 'bob', '--input', '10', '--output', '2', '--turns', '1'])
        _, by_id = self.refreshed()
        self.assertEqual((by_id['bob']['usageSource'], by_id['bob']['turns']), ('estimate', 1))

    def test_only_calls_inside_the_window_are_counted(self):
        _, by_id = self.refreshed(since='1970-01-01T00:00:01.500+00:00')
        self.assertEqual(counters(by_id['root']), (200, 160, 20, 1))
        self.assertEqual(counters(by_id['rita']), (300, 200, 30, 1))

    def test_without_a_plan_a_task_id_nobody_owns_falls_back_to_the_coordinator(self):
        (self.ws / 'work/swarm/plan.json').unlink()
        board, by_id = self.refreshed()
        self.assertEqual(counters(by_id['rita']), (0, 0, 0, 0))
        self.assertEqual(counters(by_id['alice']), (1500, 1300, 150, 2))
        self.assertEqual(counters(by_id['root']), (1677, 1340, 160, 5))
        self.assertTrue(any('2 个子会话未对应到成员（3 次请求，1507 token）' in note for note in board.state['warnings']))

    def test_without_a_binding_nothing_changes(self):
        board, by_id = self.refreshed(db=False)
        self.assertNotIn('usageSource', board.state)
        self.assertEqual(counters(by_id['alice']), (0, 0, 0, 0))

    def test_unreadable_records_keep_the_last_good_counters(self):
        board, by_id = self.refreshed()
        self.db.unlink()
        board.refresh()
        by_id = {member['id']: member for member in board.state['members']}
        self.assertEqual(counters(by_id['alice']), (1500, 1300, 150, 2))
        self.assertTrue(any('暂时读不到' in note for note in board.state['warnings']))

    def test_session_must_belong_to_the_workspace(self):
        def bind(session_id, workspace, db):
            return board_module.ZCodeUsage(session_id, workspace, db=db)

        self.assertEqual(bind('sess_main', self.ws, self.db).check(), 'ok')
        self.assertEqual(bind('sess_main', self.ws / 'work' / '..', self.db).check(), 'ok')
        wrong = bind('sess_main', self.ws.parent / 'somewhere else', self.db)
        self.assertEqual((wrong.check(), wrong.problem), ('mismatch', '该 ZCode 会话不属于本工作区'))
        unknown = bind('sess_missing', self.ws, self.db)
        self.assertEqual((unknown.check(), unknown.problem), ('mismatch', 'ZCode 本地记录中没有这个会话'))
        absent = bind('sess_main', self.ws, self.ws / 'absent.sqlite')
        self.assertEqual((absent.check(), absent.problem), ('unavailable', 'ZCode 用量库不可用（OperationalError）'))

    def test_reads_never_cross_the_workspace_even_without_a_check_first(self):
        def read(session_id, workspace):
            return board_module.ZCodeUsage(session_id, workspace, db=self.db).read(0)

        # The workspace test lives in the query itself, so a session bound before it could be
        # verified still yields nothing here and everything in its own workspace.
        self.assertEqual(read('sess_other', self.ws), [])
        self.assertEqual(read('sess_missing', self.ws), [])
        self.assertEqual([row[0] for row in read('sess_other', self.ws.parent / 'other')], ['sess_other', 'sub_other'])
        self.assertEqual(len(read('sess_main', self.ws)), 5)


class CommandLineBindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ws, self.events, self.db = fixture(Path(self.temp.name))

    def serve(self, *argv, session_env=None, db=None):
        """Run `serve` up to the point the server would block, and hand back the board it built."""
        created = []

        class Server:
            def __init__(self, address, board, asset=None):
                created.append(board)
                self.server_address = (address[0], 54321)

            def serve_forever(self):
                raise KeyboardInterrupt

            def server_close(self):
                pass

        # This process may itself run inside a ZCode session; never let that leak into the test.
        with mock.patch.object(board_module, 'DashboardServer', Server), mock.patch.object(board_module, 'ZCODE_DB', db or self.db), \
                mock.patch.object(sys, 'argv', ['swarm_board.py', 'serve', '--source', 'events', '--workspace', str(self.ws), *argv]), \
                mock.patch.dict(os.environ, {'ZCODE_SESSION_ID': session_env} if session_env else {}, clear=False), \
                contextlib.redirect_stdout(io.StringIO()):
            if not session_env:
                os.environ.pop('ZCODE_SESSION_ID', None)
            try:
                board_module.main()
            finally:
                # An explicit session that does not fit stops before any board exists.
                for board in created:
                    board.closed.set()
        return created[0]

    def test_session_of_the_environment_is_bound_when_it_matches_the_workspace(self):
        board = self.serve(session_env='sess_main')
        self.assertEqual(board.zcode_usage.session_id, 'sess_main')
        self.assertEqual(board.notes, [])

    def test_environment_session_of_another_workspace_is_not_used(self):
        board = self.serve(session_env='sess_other')
        self.assertIsNone(board.zcode_usage)
        self.assertTrue(any('未读取 ZCode 用量：该 ZCode 会话不属于本工作区' in note for note in board.notes))

    def test_explicit_session_of_another_workspace_is_an_error(self):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as stopped:
            self.serve('--zcode-session', 'sess_other')
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn('请核对 --zcode-session', errors.getvalue())

    def test_usage_events_only_leaves_the_records_alone(self):
        board = self.serve('--usage', 'events', session_env='sess_main')
        self.assertIsNone(board.zcode_usage)
        self.assertEqual(board.notes, [])

    def test_explicit_session_with_unreadable_records_is_an_error(self):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as stopped:
            self.serve('--zcode-session', 'sess_main', db=self.ws / 'absent.sqlite')
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn('ZCode 用量库不可用', errors.getvalue())

    def test_unreadable_records_at_startup_are_retried_until_they_open(self):
        held = self.db.with_suffix('.held')
        self.db.rename(held)
        board = self.serve(session_env='sess_main')
        self.assertIsNotNone(board.zcode_usage)
        by_id = {member['id']: member for member in board.state['members']}
        self.assertEqual(counters(by_id['alice']), (0, 0, 0, 0))
        self.assertTrue(any('暂时读不到' in note for note in board.state['warnings']))
        # A moment later the records open: the same board picks them up without a restart.
        held.rename(self.db)
        board.refresh()
        by_id = {member['id']: member for member in board.state['members']}
        self.assertEqual(counters(by_id['alice']), (1500, 1300, 150, 2))
        self.assertFalse(any('暂时读不到' in note for note in board.state['warnings']))

    def test_prepare_brief_format_custom_plan_and_rooted_owner_attribution(self):
        custom_plan = self.ws / 'work/swarm/custom-plan.json'
        custom_plan.write_text(json.dumps({'tasks': [
            {'id': 'api', 'owner': '/root/alice'},
            {'id': 'check', 'owner': '/root/rita'},
        ]}), encoding='utf-8')
        brief_dir = self.ws / 'work/swarm/materials/key1/coordinator'
        brief_dir.mkdir(parents=True, exist_ok=True)
        (brief_dir / 'brief-aaaaaaaaaaaaaaaaaaaaaaaa.md').write_text(
            f'工作目录：{self.ws}\n\n任务 check（reviewer）：审查\n', encoding='utf-8'
        )
        bus_reg = self.ws / 'work/swarm/board-bus/root-00/dashboards/scope1/registration.json'
        bus_reg.parent.mkdir(parents=True, exist_ok=True)
        bus_reg.write_text(json.dumps({'planPath': str(custom_plan)}), encoding='utf-8')

        conn = sqlite3.connect(self.db)
        try:
            with conn:
                conn.execute('INSERT INTO session VALUES (?, ?, ?, ?, ?)',
                             ('sub_prep', 'sess_main', str(self.ws), str(self.ws),
                              f'工作目录：{self.ws}\n\n任务 api（executor）：impl'))
                conn.execute('INSERT INTO session VALUES (?, ?, ?, ?, ?)',
                             ('sub_brief_ref', 'sess_main', str(self.ws), str(self.ws),
                              '请打开 brief-aaaaaaaaaaaaaaaaaaaaaaaa.md 执行'))
                conn.execute('INSERT INTO model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                             call('11', 'sub_prep', 1000, tokens=(100, 0, 10)))
                conn.execute('INSERT INTO model_usage VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                             call('12', 'sub_brief_ref', 1000, tokens=(200, 0, 20)))
        finally:
            conn.close()

        board = self.serve(session_env='sess_main')
        by_id = {m['id']: m for m in board.state['members']}
        self.assertEqual(counters(by_id['alice']), (1600, 1300, 160, 3))
        # custom-plan.json overrides default plan.json and maps brief-aaa... -> check -> /root/rita.
        self.assertEqual(counters(by_id['rita']), (200, 0, 20, 1))


class RoomTitleWeightTests(unittest.TestCase):
    def test_room_titles_are_not_bold(self):
        props = (ROOT / 'assets' / 'office-props.js').read_text(encoding='utf-8')
        self.assertNotIn('bold', props)
        board = (ROOT / 'assets' / 'board.html').read_text(encoding='utf-8')
        self.assertIn('.room-nav-item strong{font-size:14px;font-weight:400;', board)


if __name__ == '__main__':
    unittest.main()
