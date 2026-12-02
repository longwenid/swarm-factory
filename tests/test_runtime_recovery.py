"""Regression tests for native telemetry, durable dispatch and bounded handoffs."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
from textwrap import dedent
from threading import Thread
import unittest
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from swarm_batch import usage
from swarm_board import Board, DashboardServer, dashboard_receipt
from swarm_bus import Bus, MAX_JOURNAL_READ


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name).resolve()
        self.sessions = self.workspace / 'sessions'
        self.day = self.sessions / '2026/11/28'
        self.day.mkdir(parents=True)
        self.roster = [{'id': 'r', 'path': '/root', 'parentId': None},
                       {'id': 'lead', 'path': '/root/lead', 'parentId': 'r'},
                       {'id': 'worker', 'path': '/root/lead/worker', 'parentId': 'lead'}]
        self.bus = Bus(self.workspace, 'r')

    def row(self, sec, kind, payload):
        return {'timestamp': f'2026-11-28T00:00:{sec:02d}Z', 'type': kind, 'payload': payload}

    def session(self, ident, parent, sec, rows=(), **fields):
        meta = {'id': ident, 'parent_thread_id': parent, 'agent_path': '/root/' + ident, **fields}
        path = self.day / (ident + '.jsonl')
        path.write_text(''.join(json.dumps(r) + '\n' for r in [self.row(sec, 'session_meta', meta), *rows]))
        return path

    def response(self, sec, rid, n):
        counts = dict(input_tokens=n, cached_input_tokens=0, output_tokens=0, reasoning_output_tokens=0)
        return self.row(sec, 'token_usage_record', dict(response_id=rid, usage=counts))

    def snapshot(self, sec, n):
        counts = dict(input_tokens=n, cached_input_tokens=0, output_tokens=0, reasoning_output_tokens=0)
        return self.row(sec, 'event_msg', dict(type='token_count', info=dict(total_token_usage=counts,
                                                                           last_token_usage=counts)))

    def test_dashboard_ready_returns_clickable_link_before_dispatch(self):
        self.session('r', None, 0)
        since = '2026-11-28T00:00:00Z'
        board = Board(self.sessions, 'r', since, self.workspace)
        board.refresh()
        with DashboardServer(('127.0.0.1', 0), board) as server:
            worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
            worker.start()
            try:
                address = f'http://127.0.0.1:{server.server_port}/'
                runtime = self.workspace / 'runtime.json'
                receipt_info = {'url': address, 'threadId': 'r', 'since': board.state['since']}
                runtime.write_text(json.dumps(receipt_info), encoding='utf-8')
                version = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()
                result = subprocess.run(
                    [sys.executable, str(ROOT / 'scripts/swarm_board.py'), 'ready',
                     '--runtime-file', str(runtime), '--thread-id', 'r', '--since', since,
                     '--ui-version', version],
                    capture_output=True, encoding='utf-8', timeout=5, check=True)
                self.assertEqual(json.loads(result.stdout), {
                    **receipt_info, 'members': 1, 'stages': 0, 'uiVersion': version,
                    'link': f'[查看 Swarm 工作流看板]({address})',
                })
                self.bus.dashboard_members_file.write_text(json.dumps({
                    'threadId': 'r',
                    'stages': [{'id': 'build', 'title': 'Build'}, {'id': 'review', 'title': 'Review'}],
                }), encoding='utf-8')
                board.refresh()
                updated = dashboard_receipt(runtime, 'r')
                self.assertEqual((updated['url'], updated['stages'], updated['members']), (address, 2, 1))

                with self.assertRaisesRegex(ValueError, f'看板界面版本为 {version}'):
                    dashboard_receipt(runtime, 'r', ui_version='0.0.0')
                with self.assertRaisesRegex(ValueError, '目标时间范围'):
                    dashboard_receipt(runtime, 'r', '2026-11-28T00:00:01Z')
                with self.assertRaisesRegex(ValueError, '目标会话'):
                    dashboard_receipt(runtime, 'another')

                runtime.write_text(json.dumps({**receipt_info, 'threadId': 'another'}), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, '运行中的看板'):
                    dashboard_receipt(runtime, 'another')

                runtime.write_text(json.dumps(receipt_info), encoding='utf-8')
                server.asset = self.workspace / 'missing.html'
                with self.assertRaisesRegex(ValueError, '页面不可用'):
                    dashboard_receipt(runtime, 'r')
            finally:
                server.shutdown()
                worker.join(timeout=5)

    def test_dashboard_ready_rejects_a_remote_runtime_address(self):
        runtime = self.workspace / 'runtime.json'
        runtime.write_text(json.dumps({'url': 'http://example.test:80/', 'threadId': 'r',
                                       'since': '2026-11-28T00:00:00+00:00'}), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '本机 HTTP'):
            dashboard_receipt(runtime, 'r')

    def dashboard_start(self, *args, runtime=None, success=True):
        command = [sys.executable, str(ROOT / 'scripts/swarm_board.py'), 'start', *args]
        if runtime:
            command += ['--runtime-file', str(runtime)]
        result = subprocess.run(command, cwd=self.workspace, text=True, capture_output=True, timeout=25,
                                env={**os.environ, 'CODEX_HOME': str(self.workspace), 'CODEX_THREAD_ID': 'r'})
        if not success:
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout.strip(), '')
            self.assertTrue(json.loads(result.stderr)['error'])
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(set(receipt), {'url', 'registration'})
        self.assertEqual(urlsplit(receipt['url']).hostname, '127.0.0.1')
        return receipt

    def stop_fixture_boards(self):
        # Even a failing startup assertion must release the servers created by this fixture.
        for path in self.workspace.glob('work/swarm/board-bus/*/dashboards/*/runtime.json'):
            try:
                value = json.loads(path.read_text())
                if not isinstance(value, dict) or not value.get('scope'):
                    continue
                pid = value.get('pid')
                if type(pid) is int and pid > 1 and urlsplit(value.get('url', '')).hostname == '127.0.0.1':
                    os.kill(pid, signal.SIGTERM)
            except (ValueError, FileNotFoundError, ProcessLookupError):
                pass

    def served_state(self, address):
        url = urlsplit(address)
        http = HTTPConnection(url.hostname, url.port, timeout=3)
        try:
            http.request('GET', '/api/state?brief=1')
            response = http.getresponse()
            self.assertEqual(response.status, 200)
            return json.load(response)
        finally:
            http.close()

    def test_dashboard_start_current_chat_then_register_and_preserve_live_handoff(self):
        self.addCleanup(self.stop_fixture_boards)
        self.session('r', None, 0, agent_path='/root', cwd=str(self.workspace))
        self.session('worker', 'r', 1, cwd=str(self.workspace))
        self.session('unrelated', None, 2, agent_path='/root', cwd=str(self.workspace))  # Newest file, same workspace.
        opened = self.dashboard_start()
        self.assertEqual(opened['registration'], {'status': 'pending'})
        state = self.served_state(opened['url'])
        self.assertEqual(state['runId'], 'r')
        self.assertEqual({m['id'] for m in state['members']}, {'r', 'worker'})
        plan_file = self.workspace / 'work/swarm/plan.json'
        task = dict(id='check', stage='review', owner='worker', roleLabel='初审', brief='check totals',
                    read_only=True, reads=[], acceptance=['totals checked'])
        plan = dict(goal='verify totals', stages=[dict(id='review', title='复核')], tasks=[
            task, {**task, 'id':'future', 'owner':'next'}])
        plan_file.write_text(json.dumps(plan))
        registered = self.dashboard_start('--plan', 'work/swarm/plan.json')
        self.assertEqual(registered, dict(url=opened['url'], registration=dict(status='registered', plannedOwners=2)))
        self.assertEqual(self.dashboard_start('--plan', 'work/swarm/plan.json'), registered)

        # The receipt describes the served configuration. Unstarted plan owners stay off the live roster.
        state = self.served_state(registered['url'])
        members = {m['id']: m for m in state['members']}
        self.assertEqual(members.keys(), {'r', 'worker'})
        self.assertEqual((members['worker']['roleLabel'], members['worker']['stageId']), ('初审', 'review'))
        member_file = Path(state['sharedBoard']['membersFile'])
        live = json.loads(member_file.read_text())
        live['members']['/root/worker'].update(taskId='local-step', roleLabel='现场复查')
        member_file.write_text(json.dumps(live))
        plan['stages'][0]['title'] = '总账复核'
        task['roleLabel'] = '计划复查'
        plan_file.write_text(json.dumps(plan))
        self.assertEqual(self.dashboard_start('--plan', 'work/swarm/plan.json'), registered)
        worker = next(m for m in self.served_state(registered['url'])['members'] if m['id'] == 'worker')
        self.assertEqual((worker['taskId'], worker['roleLabel'], worker['stageTitle']), ('local-step', '现场复查', '总账复核'))
        self.dashboard_start('--plan', 'missing-plan.json', success=False)
        self.assertEqual(self.dashboard_start(), registered)

    def test_dashboard_start_event_source_with_explicit_root(self):
        self.addCleanup(self.stop_fixture_boards)
        events = self.workspace / 'work/swarm/events.jsonl'
        rows = [dict(type='member', id='main', role='coordinator'),
                dict(type='member', id='reader', parent='main', role='worker')]
        events.write_text(''.join(json.dumps({**row, 'ts': '2026-11-28T00:00:00Z', 'rootId':'main',
                                               'runId':'fixture'}) + '\n' for row in rows))
        plan_file = self.workspace / 'events-plan.json'
        plan_file.write_text(json.dumps(dict(goal='check events', stages=[dict(id='audit', title='核对')],
            tasks=[dict(id='read', stage='audit', owner='reader', read_only=True, reads=[], brief='check',
                        acceptance=['events match'])])))
        args = ['--source', 'events', '--thread-id', 'main', '--event-run', 'fixture', '--usage', 'events',
                '--plan', str(plan_file)]
        runtime = self.workspace / 'events-runtime.json'
        opened = self.dashboard_start(*args, runtime=runtime)
        self.assertEqual(opened['registration'], {'status': 'registered', 'plannedOwners': 1})
        state = self.served_state(opened['url'])
        self.assertEqual(state['runId'], 'main')
        self.assertEqual({m['id'] for m in state['members']}, {'main', 'reader'})
        self.assertEqual(self.dashboard_start(*args, runtime=runtime), opened)

    def test_tree_window_and_native_source_variants(self):
        start = self.row(10, '', {})['timestamp']
        self.session('r', None, 0, [self.response(9, 'old', 100), self.snapshot(11, 100)])
        self.session('lead', 'r', 1)
        duplicate = self.response(14, 'second', 50)
        self.session('worker', 'lead', 2, [self.response(13, 'first', 80), duplicate, duplicate])
        self.session('inactive', 'r', 3)
        for source in ['compact', 'review', 'memory_consolidation']:
            self.session(source, None, 1, source={'subagent': source})
        board = Board(self.sessions, 'r', start, self.workspace)
        board.refresh()
        self.assertEqual({m['id'] for m in board.state['members']}, {'r', 'lead', 'worker'})
        totals = board.state['totals']
        self.assertEqual((totals['turns'], totals['inputTokens'], totals['usageEstimated']), (2, 130, False))
        board.refresh()
        self.assertEqual(board.state['totals'], totals)

    def test_mixed_log_coverage_and_snapshot_estimate(self):
        start, end = [self.row(t, '', {})['timestamp'] for t in [10, 20]]
        a = self.session('r', None, 0, [self.response(13, 'one', 30), self.snapshot(14, 30)])
        b = self.session('lead', 'r', 2, [self.snapshot(14, 40)])
        idle = self.session('worker', 'lead', 3)
        result = usage([str(a), str(b), str(idle)], start, end)
        self.assertFalse(result['reliable'])
        self.assertFalse(result['ok'])
        self.assertEqual((result['responses'], result['input']), (1, 30))
        self.assertEqual([row['status'] for row in result['coverage']], ['responses', 'snapshot_only', 'no_activity'])
        board = Board(self.sessions, 'r', start, self.workspace)
        board.refresh()
        self.assertTrue(board.state['totals']['usageEstimated'])
        self.assertEqual(board.state['totals']['inputTokens'], 70)
        with a.open('a') as stream:
            stream.write(json.dumps(self.snapshot(15, 60)) + '\n')
        self.assertEqual(usage([str(a)], start, end)['coverage'][0]['status'], 'partial')

    def bridge(self, owner, *args, success=True):
        command = [sys.executable, str(ROOT / 'scripts/swarm_dispatch.py'), '--workspace', str(self.workspace),
                   '--thread-id', 'r', '--owner', owner, *args]
        result = subprocess.run(command, capture_output=True, text=True)
        if not success:
            self.assertNotEqual(result.returncode, 0)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_dashboard_downloads_handoff_note_and_attachment(self):
        artifact = self.workspace / 'draft.txt'
        artifact.write_bytes(b'draft bytes\n')
        event = self.bus.publish('human', 'Review the draft', ['worker'], [artifact], self.roster)
        board = Board(self.sessions, 'r', workspace=self.workspace)
        with DashboardServer(('127.0.0.1', 0), board) as server:
            worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
            worker.start()
            client = HTTPConnection(*server.server_address, timeout=3)
            try:
                base = f"/api/board/file/{event['id']}"
                client.request('GET', f'{base}/note')
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader('Content-Type'), 'text/plain; charset=utf-8')
                self.assertIn(b'Review the draft', response.read())

                client.request('GET', f'{base}/0')
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader('Content-Type'), 'application/octet-stream')
                self.assertEqual(response.read(), artifact.read_bytes())

                client.request('GET', f'{base}/1')
                response = client.getresponse()
                self.assertEqual(response.status, 404)
                response.read()
            finally:
                client.close()
                server.shutdown()
                worker.join()

    def test_failed_notifications_survive_restart_backoff_and_do_not_rewake_receipts(self):
        event = self.bus.publish('human', 'handoff', ['worker'], [], self.roster)
        args = ['--event', event['id'], '--target', 'worker']
        jobs = json.dumps([dict(eventId=event['id'], targetId='worker')])
        notices = self.bus.root / 'notifications.json'
        for attempt in range(1, 4):
            owner = str(attempt)
            reserved = self.bridge(owner, 'reserve', '--jobs', jobs)['pending']
            self.assertEqual(len(reserved), 1)
            self.assertEqual(reserved[0]['route'], dict(kind='relay', nextHopId='lead',
                                                        nextHopPath='/root/lead', directParentId='lead'))
            self.assertFalse(self.bridge(owner, 'reserve', '--jobs', jobs)['pending'])
            self.bridge(owner, 'mark', *args, '--status', 'error')
            self.assertFalse(self.bridge(owner, 'check', '--jobs', jobs)['pending'])
            self.bridge(owner, 'stop')
            data = json.loads(notices.read_text())
            entry = data[event['id'] + ':worker']
            self.assertEqual(entry['attempts'], attempt)
            entry['at'] = self.row(0, '', {})['timestamp'].replace('2026', '2000')
            self.bus._atomic(notices, data)
        self.assertFalse(self.bridge('new', 'check', '--jobs', jobs)['pending'])
        for status in ['unknown', 'accepted']:
            self.bridge('operator', 'retry-notice', *args)
            self.assertTrue(self.bridge('new', 'reserve', '--jobs', jobs)['pending'])
            self.bridge('operator', 'retry-notice', *args, success=False)
            self.bridge('new', 'mark', *args, '--status', status)
            self.assertFalse(self.bridge('new', 'check', '--jobs', jobs)['pending'])
        self.bus.ack(event['id'], 'worker', 'dispatched')
        self.bus.ack(event['id'], 'worker', 'received')
        self.bridge('operator', 'retry-notice', *args, success=False)
        self.assertFalse(self.bus.pending_wakes())

    def test_existing_queue_survives_both_history_limits_and_status_transitions(self):
        first = self.bus.publish('human', 'old handoff', ['worker', 'lead'], [], self.roster, 'legacy')
        self.bus.ack(first['id'], 'lead', 'received')
        # Build a pre-index journal with real public posts. The old delivery must
        # survive both the byte cap and the row cap on its first indexed read.
        for i in range(2001):
            self.bus.publish('human', 'public-' + str(i) + ' ' + 'x' * 4200, [], [], self.roster)
        self.assertGreater(self.bus.journal.stat().st_size, MAX_JOURNAL_READ)
        self.assertNotIn(first['id'], {row['id'] for row in self.bus.events(limit=2000)})
        # A previous release indexed the whole journal for pending deliveries,
        # but died before writing this sender's client receipt.
        next((self.bus.root / 'clients').iterdir()).unlink()
        with sqlite3.connect(self.bus.root / 'pending.sqlite3') as legacy:
            legacy.execute('DROP TABLE published_clients')
            legacy.execute('DELETE FROM cursor')
            legacy.execute('INSERT OR IGNORE INTO pending VALUES (?)', (first['id'],))
            legacy.execute('INSERT INTO cursor VALUES (1, ?)', (self.bus.journal.stat().st_size,))
        new_bus = Bus(self.workspace, 'r')
        retry = new_bus.publish('human', 'old handoff', ['worker', 'lead'], [], self.roster, 'legacy')
        self.assertEqual(retry['id'], first['id'])
        self.assertEqual(retry['delivery']['lead']['status'], 'received')
        self.assertEqual([(j['eventId'], j['targetId']) for j in new_bus.pending_wakes()], [(first['id'], 'worker')])
        self.assertEqual(new_bus.inbox('worker', ident=first['id'])['events'][0]['status'], 'queued')
        self.assertEqual(len(new_bus.inbox('worker')['events']), 10)
        self.assertEqual(len(new_bus.inbox('worker', after=first['id'], limit=2)['events']), 2)
        new_bus.ack(first['id'], 'worker', 'error')
        self.assertFalse(new_bus.pending_wakes())
        new_bus.ack(first['id'], 'worker', 'queued')
        self.assertEqual(len(self.bus.pending_wakes()), 1)
        new_bus.ack(first['id'], 'worker', 'received')
        self.assertFalse(self.bus.pending_wakes())

    def test_committed_handoff_survives_process_death_before_client_receipt(self):
        # Terminate the writer at the old crash window with no Python cleanup.
        script = dedent('''
            import json, os, sys
            sys.path.insert(0, sys.argv[1])
            from swarm_bus import Bus
            bus = Bus(sys.argv[2], 'r')
            save = bus._atomic
            def crash_before_receipt(path, value):
                if path.parent == bus.root / 'clients':
                    os._exit(37)
                save(path, value)
            bus._atomic = crash_before_receipt
            bus.publish('human', 'handoff', ['worker'], ['draft.txt'], json.loads(sys.argv[3]), 'same')
        ''')
        source = self.workspace / 'draft.txt'
        source.write_text('original')
        stopped = subprocess.run([sys.executable, '-c', script, str(ROOT / 'scripts'),
                                  str(self.workspace), json.dumps(self.roster)], timeout=10)
        self.assertEqual(stopped.returncode, 37)
        first, = self.bus.events()
        source.unlink()  # Retries must return the original attachment snapshot.

        def retry(_):
            bus = Bus(self.workspace, 'r')
            return bus.publish('human', 'handoff', ['worker'], ['draft.txt'], self.roster, 'same')['id']

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(retry, range(2))), [first['id']] * 2)
        self.assertEqual([e['id'] for e in self.bus.events()], [first['id']])
        self.assertEqual([j['eventId'] for j in self.bus.pending_wakes()], [first['id']])
        self.assertEqual(self.bus.read_handoff_file(first['id'], 0), b'original')
        other = self.bus.publish('lead', 'independent', ['worker'], [], self.roster, 'same')
        self.assertNotEqual(other['id'], first['id'])

    def test_client_key_conflicts_keep_original_targets_and_snapshot(self):
        source = self.workspace / 'note.txt'
        source.write_text('one')
        def post(text='hello', targets=('worker',), attachments=('note.txt',)):
            return self.bus.publish('human',text,list(targets),list(attachments),self.roster,'stable')
        event = post()
        self.assertEqual(post()['id'],event['id'])
        for changes in ({'text':'changed'},{'targets':['lead']},{'attachments':[]}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError,'提交键'):
                post(**changes)
        remaining = [m for m in self.roster if m['id'] != 'worker']
        recovered = self.bus.publish('human','hello',['worker'],['note.txt'],remaining,'stable')
        self.assertEqual(recovered['id'],event['id'])
        source.write_text('two')
        with self.assertRaisesRegex(ValueError,'提交键'):
            post()
        self.assertEqual(len(self.bus.events()),1)
        self.assertEqual(self.bus.read_handoff_file(event['id'],0),b'one')

    def test_partial_tail_does_not_hide_the_next_committed_event(self):
        before = self.bus.publish('human', 'before', ['worker'], [], self.roster)
        self.bus.pending_wakes()  # An existing pending cursor precedes the torn bytes.
        with self.bus.journal.open('ab') as stream:
            stream.write(b'{"kind":"submission","text":"\xe4')
        restarted = Bus(self.workspace, 'r')
        after = restarted.publish('human', 'after', ['worker'], [], self.roster, 'after')
        retry = restarted.publish('human', 'after', ['worker'], [], self.roster, 'after')
        self.assertEqual(retry['id'], after['id'])
        ids = [before['id'], after['id']]
        self.assertEqual([e['id'] for e in restarted.events()], ids)
        self.assertEqual([e['id'] for e in restarted.inbox('worker')['events']], ids)
        self.assertEqual([j['eventId'] for j in restarted.pending_wakes()], ids)

    def test_complete_json_tail_missing_newline_is_recovered_before_key_lookup(self):
        first = self.bus.publish('human', 'public note', [], [], self.roster, 'same')
        next((self.bus.root / 'clients').iterdir()).unlink()
        self.bus.journal.write_bytes(self.bus.journal.read_bytes()[:-1])
        retry = Bus(self.workspace, 'r').publish('human', 'public note', [], [], self.roster, 'same')
        self.assertEqual(retry['id'], first['id'])
        self.assertEqual([e['id'] for e in self.bus.inbox()['events']], [first['id']])
        self.assertEqual(self.bus.pending_wakes(), [])

    def test_delayed_host_result_finishes_only_its_reserved_attempt(self):
        event = self.bus.publish('human', 'handoff', ['worker'], [], self.roster)
        jobs = json.dumps([dict(eventId=event['id'], targetId='worker')])
        args = ['--event', event['id'], '--target', 'worker']
        self.bridge('first', 'reserve', '--jobs', jobs)
        lease_path = self.bus.root / 'bridge.json'
        lease = json.loads(lease_path.read_text())
        lease['at'] = '2000-01-01T00:00:00Z'
        self.bus._atomic(lease_path, lease)
        self.assertFalse(self.bridge('next', 'check', '--jobs', jobs)['pending'])
        self.bridge('next', 'mark', '--reserved', *args, '--status', 'error', success=False)
        self.bridge('first', 'mark', '--reserved', *args, '--status', 'error')
        self.bridge('operator', 'retry-notice', *args)
        self.assertTrue(self.bridge('next', 'reserve', '--jobs', jobs)['pending'])
        self.bridge('first', 'mark', '--reserved', *args, '--status', 'accepted', success=False)

    def test_two_thousand_pending_targets_preserve_order_after_partial_drain(self):
        ids = [self.bus.publish('human', str(i), ['worker'], [], self.roster)['id'] for i in range(2005)]
        self.assertEqual([j['eventId'] for j in self.bus.pending_wakes(include_text=False)], ids)
        for ident in ids[:8]:
            self.bus.ack(ident, 'worker', 'received')
        restarted = Bus(self.workspace, 'r')
        self.assertEqual([j['eventId'] for j in restarted.pending_wakes(include_text=False)], ids[8:])
        self.assertEqual([j['eventId'] for j in restarted.pending_wakes(event_ids=[ids[0], ids[-1]])], ids[-1:])

    def bus_cli(self, *args, success=True):
        command = [sys.executable, str(ROOT / 'scripts/swarm_bus.py'), '--workspace', str(self.workspace),
                   '--thread-id', 'r', '--roster-file', str(self.bus.root / 'roster.json'), *args]
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        if not success:
            self.assertNotEqual(result.returncode, 0)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_retire_and_replace_absent_targets_through_the_public_cli(self):
        self.bus.update_roster(self.roster)
        old = self.bus.publish('human', 'handoff', ['worker'], [], self.roster)
        manifest = self.bus.root / 'artifacts' / old['id'] / 'manifest.json'
        original_bytes = manifest.read_bytes()
        args = ['retire', '--event', old['id'], '--target', 'worker', '--reason', 'new wave']
        self.bus_cli(*args, '--owner', 'r', '--confirm-no-inflight', success=False)
        members = self.roster[:2] + [dict(id='next', path='/root/lead/next', parentId='lead'),
                                      dict(id='unrelated', path='/root/unrelated', parentId='r')]
        self.bus.update_roster(members)
        self.bus_cli(*args, '--owner', 'r', success=False)
        self.bus_cli(*args, '--owner', 'unrelated', '--confirm-no-inflight', success=False)
        self.bus_cli(*args, '--owner', 'lead', '--confirm-no-inflight', '--replace-with', 'unrelated', success=False)
        command = [*args, '--owner', '/root/lead', '--confirm-no-inflight', '--replace-with', 'next']
        closed = self.bus_cli(*command)
        self.assertEqual(closed['status'], 'replaced')
        self.assertEqual(self.bus_cli(*command), closed)
        self.assertEqual(manifest.read_bytes(), original_bytes)
        self.assertEqual(self.bus_cli('inbox', '--member', 'next')['events'][0]['status'], 'queued')
        self.assertEqual([j['targetId'] for j in self.bus_cli('backlog')['pending']], ['next'])
        jobs = self.bridge('bridge', 'reserve', '--jobs', json.dumps([dict(eventId=old['id'], targetId='next')]))
        self.assertEqual(jobs['pending'][0]['route']['nextHopId'], 'lead')
        self.bridge('bridge', 'mark', '--reserved', '--event', old['id'], '--target', 'next', '--status', 'accepted')
        self.bus_cli('ack', '--event', old['id'], '--target', 'next', '--status', 'received')
        self.assertEqual(self.bus_cli(*command), closed)
        self.assertEqual(self.bus_cli('backlog')['pending'], [])
        event = self.bus_cli('inbox', '--member', 'next', '--event', old['id'], '--full')['events'][0]
        self.assertEqual(event['to'], ['worker'])
        self.assertEqual(event['delivery']['worker']['status'], 'replaced')
        self.assertEqual(event['delivery']['next']['assignment']['fromTarget'], 'worker')
        self.assertEqual(event['delivery']['next']['status'], 'received')
        self.bus.update_roster(self.roster[:2])
        self.bus_cli('retire', '--event', old['id'], '--target', 'next', '--owner', 'r',
                     '--reason', 'already done', '--confirm-no-inflight', success=False)

    def test_close_without_replacement_and_refuse_inflight_target(self):
        old = self.bus.publish('human', 'close this', ['worker'], [], self.roster)
        claimed = self.bus.publish('lead', 'claimed', ['worker'], [], self.roster, native_dispatch=True)
        sent = self.bus.publish('human', 'dispatched', ['worker'], [], self.roster)
        self.bus.ack(sent['id'], 'worker', 'dispatched')
        self.bus.update_roster(self.roster[:2])
        flags = ['--target', 'worker', '--owner', 'r', '--reason', 'retired', '--confirm-no-inflight']
        self.bus_cli('retire', '--event', claimed['id'], *flags, success=False)
        self.bus_cli('retire', '--event', sent['id'], *flags, success=False)
        receipt = self.bus_cli('retire', '--event', old['id'], *flags)
        self.assertEqual(receipt['status'], 'closed')
        self.assertEqual(self.bus_cli('retire', '--event', old['id'], *flags), receipt)
        self.assertEqual(self.bus_cli('backlog')['pending'], [])
        with self.assertRaises(ValueError):
            self.bus.ack(old['id'], 'worker', 'queued')

    def test_offline_backlog_and_only_explicit_deferral_rearms_notifications(self):
        self.bus.update_roster(self.roster)
        old = self.bus.publish('human', 'needs slot', ['worker'], [], self.roster)
        flags = ['--event', old['id'], '--target', 'worker']
        self.assertEqual(len(self.bus_cli('backlog', '--limit', '1')['pending']), 1)
        self.assertEqual(self.bus.bridge_heartbeat(), {})  # Offline inspection does not start a bridge.
        self.bus_cli('backlog', '--limit', '21', success=False)
        jobs = json.dumps([dict(eventId=old['id'], targetId='worker')])
        self.bridge('bridge', 'reserve', '--jobs', jobs)
        confirm = [*flags, '--owner', 'lead', '--confirm-no-inflight']
        self.bus_cli('defer', *confirm, '--reason', 'full', success=False)
        self.bridge('bridge', 'mark', '--reserved', *flags, '--status', 'accepted')
        self.assertEqual(self.bus_cli('backlog')['pending'], [])
        self.bus_cli('resume-deferred', *confirm, success=False)
        self.bus_cli('defer', *flags, '--owner', 'worker', '--confirm-no-inflight', '--reason', 'full', success=False)
        self.bus_cli('defer', *confirm, '--reason', 'full')
        self.assertEqual(self.bus_cli('backlog', '--notice', 'deferred')['pending'][0]['notice'], 'deferred')
        self.assertEqual(self.bridge('bridge', 'check', '--jobs', jobs)['pending'], [])
        self.bus_cli('resume-deferred', *confirm)
        self.bus_cli('resume-deferred', *confirm, success=False)
        self.assertEqual(len(self.bridge('bridge', 'reserve', '--jobs', jobs)['pending']), 1)
        self.bridge('bridge', 'mark', '--reserved', *flags, '--status', 'accepted')
        self.bus_cli('defer', *confirm, '--reason', 'full')
        self.bus_cli('ack', *flags, '--status', 'received')
        self.bus_cli('resume-deferred', *confirm, success=False)
        self.assertEqual(self.bus_cli('backlog')['pending'], [])
        self.assertEqual(self.bridge('bridge', 'check', '--jobs', jobs)['pending'], [])

    def test_retire_dispatched_member_requires_bound_native_stop_receipt(self):
        sent = self.bus.publish('human', 'in flight', ['worker'], [], self.roster)
        dispatched = self.bus.ack(sent['id'], 'worker', 'dispatched')
        received = self.bus.publish('human', 'finished', ['worker'], [], self.roster)
        self.bus.ack(received['id'], 'worker', 'received')
        self.bus.update_roster(self.roster[:2] + [dict(id='new', path='/root/lead/new', parentId='lead')])
        flags = ['--target', 'worker', '--owner', 'lead', '--confirm-no-inflight', '--reason', 'host stopped old turn',
                 '--replace-with', 'new']
        command = ['retire', '--event', sent['id'], *flags]
        self.bus_cli(*command, success=False)
        note = self.workspace / 'stop.json'
        evidence = dict(eventId=sent['id'], targetId='worker', status='stopped', nativeRef='native-event-42')
        for field, bad in [('eventId', received['id']), ('targetId', 'new'), ('status', 'working'), ('nativeRef', '')]:
            note.write_text(json.dumps({**evidence, field: bad}))
            self.bus_cli(*command, '--stopped-receipt', str(note), success=False)
        note.write_text(json.dumps(evidence))
        result = self.bus_cli(*command, '--stopped-receipt', str(note))
        self.assertEqual(result['status'], 'replaced')
        self.assertEqual(result['previousStatus'], 'dispatched')
        self.assertEqual(result['dispatchedAt'], dispatched['dispatchedAt'])
        self.assertEqual(result['resolution']['stoppedReceipt']['nativeRef'], 'native-event-42')
        self.assertEqual(len(result['resolution']['stoppedReceipt']['sha256']), 64)
        self.assertEqual(self.bus_cli(*command, '--stopped-receipt', str(note)), result)
        self.assertEqual([(j['eventId'], j['targetId']) for j in self.bus.pending_wakes()], [(sent['id'], 'new')])
        note.write_text(json.dumps({**evidence, 'eventId': received['id']}))
        self.bus_cli('retire', '--event', received['id'], *flags, '--stopped-receipt', str(note), success=False)

    def test_scoped_config_survives_legacy_writer_and_restart(self):
        for ident in ['a', 'b']:
            self.session(ident, None, 0)
            self.session(ident + 'w', ident, 1)
        start = self.row(0, '', {})['timestamp']
        a, b = [Board(self.sessions, ident, start, self.workspace) for ident in ['a', 'b']]
        legacy = self.workspace / 'work/swarm/dashboard-members.json'
        def config(ident):
            return dict(threadId=ident, members={ident + 'w': dict(employment='dismissed')})
        legacy.write_text(json.dumps(config('a')))
        a.refresh()
        legacy.write_text(json.dumps(config('b')))
        b.refresh()
        a = Board(self.sessions, 'a', start, self.workspace)
        a.refresh()
        self.assertEqual(a.state['totals']['dismissed'], 1)
        Path(a.state['sharedBoard']['membersFile']).write_text(json.dumps(dict(threadId='a', members={})))
        a.refresh()
        b.refresh()
        self.assertEqual([a.state['totals']['dismissed'], b.state['totals']['dismissed']], [0, 1])

    def test_duplicate_roster_paths_and_stuck_sending_recovery_and_corrupt_event_isolation(self):
        dup_roster = [
            {'id': 'r', 'path': '/root', 'parentId': None},
            {'id': 'w1', 'path': '/root/reviewer', 'name': 'reviewer', 'parentId': 'r'},
            {'id': 'w2', 'path': '/root/reviewer', 'name': 'reviewer', 'parentId': 'r'},
        ]
        self.bus.update_roster(dup_roster)
        ev = self.bus.publish('human', 'to w1', ['w1'], [], dup_roster)
        self.assertEqual(ev['to'], ['w1'])
        with self.assertRaises(ValueError):
            self.bus.publish('human', 'ambiguous', ['/root/reviewer'], [], dup_roster)

        # Sending stuck beyond 120s with offline bridge recovers automatically and is exposed by backlog --notice stuck.
        self.bridge('dead', 'reserve', '--jobs', json.dumps([dict(eventId=ev['id'], targetId='w1')]))
        notices_file = self.bus.root / 'notifications.json'
        notices = json.loads(notices_file.read_text(encoding='utf-8'))
        notices[ev['id'] + ':w1']['at'] = '2000-01-01T00:00:00Z'
        notices_file.write_text(json.dumps(notices), encoding='utf-8')
        bridge_file = self.bus.root / 'bridge.json'
        lease = json.loads(bridge_file.read_text(encoding='utf-8'))
        lease['at'] = '2000-01-01T00:00:00Z'
        bridge_file.write_text(json.dumps(lease), encoding='utf-8')

        stuck = self.bus_cli('backlog', '--notice', 'stuck')
        self.assertEqual(stuck['stuck'], 1)
        self.assertEqual(stuck['pending'][0]['notice'], 'stale_sending')
        reclaimed = self.bridge('fresh', 'reserve', '--jobs', json.dumps([dict(eventId=ev['id'], targetId='w1')]))
        self.assertEqual(len(reclaimed['pending']), 1)

        # Corrupt line in journal or missing manifest does not crash pending_wakes.
        with self.bus.journal.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'id': 'not-a-uuid', 'kind': 'submission', 'to': ['w1']}) + '\n')
        (self.bus.root / 'artifacts' / ev['id'] / 'manifest.json').unlink()
        self.assertEqual(self.bus.pending_wakes(), [])

    def test_high_frequency_tools_preserve_submissions_and_stop_command_and_python310_z_timestamp(self):
        rows = [self.row(i % 60, 'response_item', {
            'type': 'function_call', 'name': 'exec_command', 'arguments': '{}', 'call_id': f'c{i}'
        }) for i in range(600)]
        self.session('r', None, 0, rows=rows, cwd=str(self.workspace), agent_path='/root')
        self.session('worker', 'r', 1, rows=[self.row(2, 'event_msg', {'type': 'task_started'})], cwd=str(self.workspace))
        board = Board(self.sessions, 'r', '2026-11-28T00:00:00Z', self.workspace)
        board.bus.publish('human', 'important submission', ['worker'], [], self.roster)
        board.refresh()
        self.assertTrue(any(p['kind'] == 'submission' for p in board.state['posts']))
        self.assertTrue(any(m['kind'] == 'submission' for m in board.conversation_page('worker')['messages']))

        # dashboard_receipt accepts Z-suffixed window timestamps on Python 3.10+.
        start = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/swarm_board.py'), 'start', '--workspace', str(self.workspace),
             '--sessions-dir', str(self.sessions), '--thread-id', 'r'],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(start.returncode, 0, start.stderr)
        stop = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/swarm_board.py'), 'stop', '--workspace', str(self.workspace), '--all'],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(stop.returncode, 0, stop.stderr)
        stopped = json.loads(stop.stdout)['stopped']
        self.assertEqual(len(stopped), 1)
        runtime_files = list((self.workspace / 'work/swarm/board-bus').glob('*/dashboards/*/runtime.json'))
        self.assertEqual(runtime_files, [])
