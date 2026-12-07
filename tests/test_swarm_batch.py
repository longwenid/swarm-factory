"""Behavioral tests for isolated batch checks, current approvals and token accounting."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

PROJECT = Path(__file__).resolve().parents[1]
module_spec = importlib.util.spec_from_file_location('swarm_batch', PROJECT / 'scripts/swarm_batch.py')
batch = importlib.util.module_from_spec(module_spec)
module_spec.loader.exec_module(batch)


def _can_symlink():
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        try:
            (Path(folder) / 'l').symlink_to(Path(folder), target_is_directory=True)
            return True
        except (OSError, NotImplementedError):
            return False


CAN_SYMLINK = _can_symlink()


class CaptureTests(unittest.TestCase):
    def run_capture(self, path, *program):
        return subprocess.run([sys.executable, str(PROJECT / 'scripts/swarm_batch.py'),
                               'capture', '--output', str(path), '--', *program],
                              capture_output=True, text=True, timeout=15)

    def test_large_output_and_failure_preserve_bytes_and_exit_status(self):
        with tempfile.TemporaryDirectory() as directory:
            for code in (0, 7):
                with self.subTest(code=code):
                    path = Path(directory) / f'check {code}.log'
                    result = self.run_capture(path, sys.executable, '-c',
                        "import os, sys; os.write(1, b'x' * 150000); "
                        "os.write(2, b'\\xffcomplete'); sys.exit(int(sys.argv[1]))", str(code))
                    self.assertEqual(result.returncode, code)
                    self.assertEqual(result.stderr, '')
                    self.assertEqual(path.read_bytes(), b'x' * 150000 + b'\xffcomplete')
                    self.assertEqual(json.loads(result.stdout), {
                        'ok': code == 0, 'exitCode': code, 'bytes': path.stat().st_size,
                        'evidence': str(path.absolute())})

    def test_retry_preserves_evidence_and_start_errors_are_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'failed.log'
            result = self.run_capture(path, str(path.with_name('missing-program')))
            self.assertEqual(result.returncode, 127)
            self.assertEqual(json.loads(result.stdout)['error'], 'FileNotFoundError')
            path.write_bytes(b'first attempt')
            retry = self.run_capture(path, sys.executable, '-c', 'print(123)')
            self.assertNotEqual(retry.returncode, 0)
            self.assertFalse(json.loads(retry.stdout)['ok'])
            self.assertEqual(path.read_bytes(), b'first attempt')


class BatchTests(unittest.TestCase):
    def setUp(self):
        session_env = patch.dict(os.environ, SWARM_BATCH_SESSION='test-attachment')
        session_env.start()
        self.addCleanup(session_env.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # resolve handles the platform's temporary-directory alias, not user paths.
        self.root = Path(self.temp.name).resolve()
        (self.root / 'inputs').mkdir()
        (self.root / 'inputs/source.md').write_text('Original source.\n', encoding='utf-8')
        self.run = self.root / 'work/batch'
        (self.run / 'candidates').mkdir(parents=True)
        self.artifact = self.run / 'candidates/story.md'
        self.artifact.write_text('# Story\n\nA **clear** sentence.\n', encoding='utf-8')
        self.spec = {'schema': 1, 'required_checks': ['full_read', 'regression'],
                     'sources': ['inputs/source.md'], 'artifacts': [
                         {'path': 'candidates/story.md', 'author': 'author-a', 'format': 'md'}]}
        self.helper = batch.Batch(self.root, 'work/batch')
        self.save_spec()
        self.helper.prepare('work/batch/spec.json')

    def save_spec(self):
        (self.run / 'spec.json').write_bytes(batch.encoded(self.spec))

    def batch_cli(self, command, *args, run_dir='work/batch', exit_code=0):
        result = subprocess.run(
            [sys.executable, str(PROJECT / 'scripts/swarm_batch.py'), command,
             '--workspace', str(self.root), '--run-dir', run_dir, *args],
            capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, exit_code, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def test_native_dispatch_without_persisted_receipt_stays_ambiguous_on_resume(self):
        self.artifact.unlink()
        intent = ['--task-id', 'write-story', '--attempt', '1', '--parent-id', 'root-native']
        native_dispatches = []

        def dispatch_if_granted(result):
            if result['may_dispatch']:
                native_dispatches.append('author-native')

        dispatch_if_granted(self.batch_cli('checkpoint', *intent, '--state', 'intent'))
        self.assertEqual(native_dispatches, ['author-native'])
        # Simulate interruption after the native call returned but before persisting its ID.
        status = self.batch_cli('status', '--brief')
        self.assertEqual(status['tasks'][0]['next_action'], 'verify_native')
        self.assertNotIn('agent_id', status['tasks'][0])
        replay = self.batch_cli('checkpoint', *intent, '--state', 'intent')
        self.assertTrue(replay['idempotent'])
        dispatch_if_granted(replay)
        self.assertEqual(native_dispatches, ['author-native'])

        error = self.batch_cli('checkpoint', '--task-id', 'write-story', '--attempt', '2',
                               '--parent-id', 'root-native', '--state', 'intent', exit_code=2)
        self.assertIn('reconciled', error['error'])
        error = self.batch_cli('prepare', '--spec', 'work/batch/spec.json', '--dispatch', exit_code=2)
        self.assertIn('status --brief', error['error'])
        self.batch_cli('checkpoint', '--task-id', 'write-story', '--attempt', '1',
                       '--parent-id', 'other-native', '--state', 'dispatched',
                       '--agent-id', native_dispatches[0], exit_code=2)
        self.batch_cli('checkpoint', *intent, '--state', 'dispatched', '--agent-id', native_dispatches[0])
        task = self.batch_cli('status', '--brief')['tasks'][0]
        self.assertEqual((task['next_action'], task['agent_id']), ('check_native', 'author-native'))
        self.assertEqual(native_dispatches, ['author-native'])

    def test_review_dispatch_rejects_binding_path_before_starting_host_process(self):
        checked = self.helper.check(save_binding=True)
        binding = checked['binding_id']
        self.helper.checkpoint('review', 1, 'parent', 'intent', binding_id=binding)
        log = self.root / 'native-requests.jsonl'
        adapter = self.root / 'host.py'
        adapter.write_text("import sys\nwith open(sys.argv[1], 'a') as f: f.write(sys.stdin.read())\n")
        cli = [sys.executable, str(PROJECT / 'factory.py'), 'batch', 'dispatch-review',
               '--workspace', str(self.root), '--run-dir', 'work/batch', '--task-id', 'review',
               '--attempt', '1', '--member', 'reader', '--parent-id', 'parent', '--binding-id']

        def dispatch(value):
            return subprocess.run([*cli, value, '--', sys.executable, str(adapter), str(log)],
                                  capture_output=True, text=True, timeout=15)

        for wrong in (checked['binding_path'], f'review-bindings/{binding}.json', '', '0' * 64):
            with self.subTest(wrong=wrong):
                result = dispatch(wrong)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(json.loads(result.stdout)['ok'])
                self.assertFalse(log.exists())
                self.assertFalse((self.run / 'review-requests').exists())
        launch = dispatch(binding)
        self.assertEqual(launch.returncode, 0, launch.stdout)
        observed = log.read_bytes()
        self.assertEqual(json.loads(observed), {'role':'reviewer', 'task':'review', 'attempt':1,
                                               'member':'reader', 'binding':binding})
        self.assertNotEqual(dispatch(binding).returncode, 0)
        self.assertEqual(log.read_bytes(), observed)

    def test_review_dispatch_requires_live_independent_intent_and_reconciles_timeout(self):
        h = self.helper
        binding = h.review_input()['binding_id']
        host = Mock(side_effect=TimeoutError('lost native response'))

        def dispatch(member='reader', parent='parent', attempt=1, fork=None):
            return h.dispatch_review('review', attempt, parent, member, binding, host, fork=fork)

        with self.assertRaises(ValueError):
            dispatch()
        h.checkpoint('review', 1, 'parent', 'intent', binding_id=binding)
        for args in ({'member':'author-a'}, {'member':'parent'}, {'parent':'other'},
                     {'attempt':2}, {'fork':'parent-context'}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                dispatch(**args)
        original = self.artifact.read_bytes()
        self.artifact.write_bytes(original + b'changed')
        with self.assertRaisesRegex(ValueError, 'current saved'):
            dispatch()
        self.artifact.write_bytes(original)
        host.assert_not_called()
        with self.assertRaises(TimeoutError):
            dispatch()
        with self.assertRaisesRegex(ValueError, 'reconcile'):
            dispatch()
        self.assertEqual(host.call_count, 1)
        self.assertEqual(h.status()['tasks'][0]['next_action'], 'verify_native')

    def test_settled_checkpoint_is_reused_only_with_matching_evidence(self):
        checkpoint = ['--task-id', 'write-story', '--attempt', '1', '--parent-id', 'root-native']
        self.assertTrue(self.batch_cli('checkpoint', *checkpoint, '--state', 'intent')['may_dispatch'])
        self.batch_cli('checkpoint', *checkpoint, '--state', 'dispatched', '--agent-id', 'author-native')
        settled = ['--state', 'settled', '--evidence', 'candidates/story.md']
        # A failed close must keep the recorded native delivery and must not grant another dispatch.
        error = self.batch_cli('checkpoint', *checkpoint, *settled, '--agent-id', 'author-native', exit_code=2)
        self.assertIn('only for a dispatched checkpoint', error['error'])
        pending = self.batch_cli('status', '--brief')['tasks'][0]
        self.assertEqual((pending['state'], pending['agent_id']), ('dispatched', 'author-native'))
        self.assertFalse(self.batch_cli('checkpoint', *checkpoint, '--state', 'intent')['may_dispatch'])
        self.batch_cli('checkpoint', *checkpoint, *settled)
        self.assertTrue(self.batch_cli('checkpoint', *checkpoint, *settled)['idempotent'])
        before = {p.relative_to(self.run): p.read_bytes() for p in self.run.rglob('*') if p.is_file()}
        status = self.batch_cli('status', '--brief')
        task = status['tasks'][0]
        self.assertEqual((task['state'], task['next_action']), ('settled', 'reuse'))
        self.assertEqual(task['evidence']['path'], 'candidates/story.md')
        self.assertEqual(before, {p.relative_to(self.run): p.read_bytes() for p in self.run.rglob('*') if p.is_file()})
        self.assertNotIn('A **clear** sentence', json.dumps(status))
        self.artifact.write_text('Changed deliverable.')
        self.assertEqual(self.batch_cli('status', '--brief')['tasks'][0]['next_action'], 'verify_evidence')

    def test_review_checkpoint_requires_current_binding_after_candidate_changes(self):
        old_binding = self.helper.review_input()['binding_id']
        self.approve()
        review = ['--task-id', 'review-story', '--parent-id', 'root-native']
        self.batch_cli('checkpoint', *review, '--attempt', '1', '--state', 'intent',
                       '--binding-id', old_binding)
        self.batch_cli('checkpoint', *review, '--attempt', '1', '--state', 'dispatched',
                       '--agent-id', 'review-native')
        self.batch_cli('checkpoint', *review, '--attempt', '1', '--state', 'settled',
                       '--evidence', 'approvals/review.json')
        self.assertEqual(self.batch_cli('status', '--brief')['tasks'][0]['next_action'], 'reuse')
        self.artifact.write_text('Revised story.')
        task = self.batch_cli('status', '--brief')['tasks'][0]
        self.assertEqual((task['binding_id'], task['next_action']), (old_binding, 'review_current'))
        self.batch_cli('seal', '--approval', 'approvals/review.json', '--receipt', exit_code=2)
        self.batch_cli('checkpoint', *review, '--attempt', '2', '--state', 'intent',
                       '--binding-id', old_binding, exit_code=2)
        new_binding = self.helper.review_input()['binding_id']
        result = self.batch_cli('checkpoint', *review, '--attempt', '2', '--state', 'intent',
                                '--binding-id', new_binding)
        self.assertTrue(result['may_dispatch'])
        self.assertEqual(result['record']['binding_id'], new_binding)
        self.assertEqual(len(list((self.run / 'checkpoints').glob('*.settled.json'))), 1)

    def test_author_revision_keeps_evidence_and_grants_one_dispatch(self):
        ck = ['--task-id', 'write-story', '--parent-id', 'root-native']
        first = [*ck, '--attempt', '1']
        old_bytes = self.artifact.read_bytes()
        self.batch_cli('checkpoint', *first, '--state', 'intent')
        self.batch_cli('checkpoint', *first, '--state', 'dispatched', '--agent-id', 'author-native')
        self.batch_cli('checkpoint', *first, '--state', 'settled', '--evidence', 'candidates/story.md')
        (self.run / 'approvals').mkdir()
        request = 'approvals/revise-1.md'
        note = b'Add the missing acceptance example.'
        (self.run / request).write_bytes(note)
        intent = ['--attempt', '2', '--state', 'intent', '--revision-request', request]
        self.batch_cli('checkpoint', '--task-id', 'write-story', '--parent-id', 'other', *intent, exit_code=2)
        self.artifact.write_bytes(b'Unrecorded edit')
        self.batch_cli('checkpoint', *ck, *intent, exit_code=2)
        self.artifact.write_bytes(old_bytes)
        granted = self.batch_cli('checkpoint', *ck, *intent)
        self.assertTrue(granted['may_dispatch'])
        self.assertFalse(self.batch_cli('checkpoint', *ck, *intent)['may_dispatch'])
        revision = self.batch_cli('status', '--brief')['tasks'][0]['revision']
        self.assertEqual(revision['agent_id'], 'author-native')
        self.assertEqual(revision['prior_attempt'], 1)
        second = [*ck, '--attempt', '2']
        self.batch_cli('checkpoint', *second, '--state', 'dispatched', '--agent-id', 'other', exit_code=2)
        self.batch_cli('checkpoint', *second, '--state', 'dispatched', '--agent-id', 'author-native')
        self.artifact.write_text('Updated with an example.')
        self.batch_cli('checkpoint', *second, '--state', 'settled', '--evidence', 'candidates/story.md')
        self.assertEqual((self.run / revision['previous_evidence']['snapshot']).read_bytes(), old_bytes)
        self.assertEqual((self.run / revision['request']['snapshot']).read_bytes(), note)
        self.assertEqual(self.batch_cli('status', '--brief')['tasks'][0]['next_action'], 'reuse')
        self.batch_cli('checkpoint', *ck, '--attempt', '3', '--state', 'intent',
                       '--revision-request', request, exit_code=2)

    def test_interrupted_author_revision_keeps_owner_when_resuming(self):
        def ck(attempt, state, **kw):
            return self.helper.checkpoint('write-story', attempt, 'parent', state, **kw)
        ck(1, 'intent')
        ck(1, 'dispatched', agent_id='author')
        ck(1, 'settled', evidence='candidates/story.md')
        (self.run / 'approvals').mkdir()
        (self.run / 'approvals/revise.md').write_text('Change the ending.')
        ck(2, 'intent', revision_request='approvals/revise.md')
        (self.run / 'recovery.txt').write_text('Parent confirmed native dispatch never ran.')
        ck(2, 'cleared', evidence='recovery.txt')
        with self.assertRaisesRegex(ValueError, 'original parent'):
            self.helper.checkpoint('write-story', 3, 'other-parent', 'intent')
        resume = ck(3, 'intent')
        self.assertTrue(resume['may_dispatch'])
        self.assertEqual(resume['record']['revision']['agent_id'], 'author')
        self.assertFalse(ck(3, 'intent')['may_dispatch'])
        with self.assertRaisesRegex(ValueError, 'original author'):
            ck(3, 'dispatched', agent_id='wrong-author')
        ck(3, 'dispatched', agent_id='author')

    def recovery_fixture(self):
        """A two-attempt author and reviewer with an independently retained host log."""
        h = self.helper
        (self.run / 'approvals').mkdir()
        prep = batch.digest((self.run / 'prepared.json').read_bytes())
        (self.run / 'approvals/request.txt').write_text('Add the missing sentence.')
        host = {}
        for attempt in (1, 2):
            options = {'revision_request': 'approvals/request.txt'} if attempt == 2 else {}
            h.checkpoint('story', attempt, 'parent', 'intent', **options)
            h.checkpoint('story', attempt, 'parent', 'dispatched', agent_id='author-a')
            if attempt == 2:
                self.artifact.write_text('Revised story with the missing sentence.')
            h.checkpoint('story', attempt, 'parent', 'settled', evidence='candidates/story.md')
            binding = h.review_input()['binding_id']
            h.checkpoint('audit', attempt, 'parent', 'intent', binding_id=binding)
            h.checkpoint('audit', attempt, 'parent', 'dispatched', agent_id='reader')
            report, approval = (f'approvals/{prefix}-{attempt}.json' for prefix in ('report', 'pass'))
            (self.run / report).write_bytes(batch.encoded({'verdict': 'pass', 'checks': self.spec['required_checks']}))
            h.approve(binding, 'reader', self.spec['required_checks'], report, approval)
            h.checkpoint('audit', attempt, 'parent', 'settled', evidence=approval)
            for task, member, path in [('story', 'author-a', 'candidates/story.md'), ('audit', 'reader', approval)]:
                host[(task, attempt)] = {'task': task, 'attempt': attempt, 'parent_id': 'parent',
                    'agent_id': member, 'status': 'completed', 'native_ref': f'jobs/{task}/{attempt}',
                    'prepared_sha256': prep, 'evidence': path,
                    'evidence_sha256': batch.digest((self.run / path).read_bytes())}
        return host

    def test_recovery_receipt_resolves_host_old_and_current_independent_review(self):
        records = self.recovery_fixture()
        approval = 'approvals/pass-2.json'
        fail = self.batch_cli('seal', '--receipt', '--approval', approval, exit_code=2)
        self.assertIn('record-delivery', fail['error'])
        self.assertFalse((self.run / 'sealed').exists())
        for task in ('story', 'audit'):
            exported = self.root / 'export.json'
            exported.write_bytes(batch.encoded(records[(task, 2)]))
            for _ in range(2):
                self.batch_cli('record-delivery', '--record', str(exported))
        self.batch_cli('seal', '--receipt', '--approval', approval)
        raw = (self.run / 'closeout.json').read_bytes()
        receipt = json.loads(raw)
        self.assertEqual(receipt['schema'], 2)
        recovery = receipt['recovery']
        self.assertEqual(len(recovery['deliveries']), 2)
        for row in recovery['deliveries']:
            for field in ('dispatch_intent', 'host_lookup', 'dispatched', 'settled'):
                ref = row[field]
                self.assertEqual(batch.digest((self.run / ref['path']).read_bytes()), ref['sha256'])
            job = json.loads((self.run / row['host_lookup']['path']).read_bytes())
            self.assertEqual(job, records[(row['task'], 2)])
        old, = recovery['superseded_approvals']
        self.assertEqual(old['reason'], 'approved_artifact_bytes_changed')
        self.assertEqual(old['changes'], [{'artifact':'candidates/story.md',
            'approved_sha256':records[('story', 1)]['evidence_sha256'],
            'current_sha256':records[('story', 2)]['evidence_sha256']}])
        self.assertEqual(json.loads((self.run / old['approval']['path']).read_bytes())['verdict'], 'pass')
        current, = receipt['reviews']
        signed = json.loads((self.run / current['approval']).read_bytes())
        self.assertEqual(current['reviewer'], 'reader')
        self.assertEqual(batch.digest(batch.encoded(signed['binding'])), recovery['current_binding_id'])
        self.assertEqual(batch.digest((self.run / current['report']).read_bytes()), signed['evidence']['sha256'])
        (self.run / 'closeout.json').unlink()
        self.assertEqual(self.batch_cli('status', '--brief')['status'], 'receipt_pending')
        self.assertTrue(self.batch_cli('seal', '--receipt', '--approval', approval)['idempotent'])
        self.assertEqual(raw, (self.run / 'closeout.json').read_bytes())
        self.assertEqual(self.batch_cli('status', '--brief')['status'], 'sealed')

        for path in (current['report'], old['approval']['path'], row['host_lookup']['path'],
                     'host-deliveries/story.2.json', 'approvals/pass-1.json', 'closeout.json'):
            with self.subTest(path=path):
                target = self.run / path
                original = target.read_bytes()
                target.write_bytes(original + b' ')
                self.batch_cli('status', '--brief', exit_code=2)
                target.write_bytes(original)

    def test_sealed_handoff_cites_each_current_review_delivery_on_issue_and_reread(self):
        h = self.helper
        jobs = self.recovery_fixture()
        audit = jobs['audit', 2]
        binding = h.review_input()['binding_id']
        # One member signs two approvals. Each signature must lead to its own host job.
        task = 'second-opinion'
        approval = 'approvals/second.json'
        h.checkpoint(task, 1, 'parent', 'intent', binding_id=binding)
        h.checkpoint(task, 1, 'parent', 'dispatched', agent_id='reader')
        h.approve(binding, 'reader', self.spec['required_checks'], 'approvals/report-2.json', approval)
        h.checkpoint(task, 1, 'parent', 'settled', evidence=approval)
        second = {**audit, 'task': task, 'attempt': 1, 'native_ref': 'host/export#/83',
                  'evidence': approval, 'evidence_sha256': batch.digest((self.run / approval).read_bytes())}
        for job in (second, jobs['story', 2], audit):
            h.record_delivery(batch.encoded(job))
        args = ['seal', '--approval', approval, '--approval', audit['evidence']]
        self.assertNotIn('handoff', self.batch_cli(*args))
        self.assertNotIn('handoff', self.batch_cli('status', '--brief'))
        handoff = self.batch_cli(*args, '--receipt')['handoff']
        self.assertEqual(self.batch_cli('status', '--brief')['handoff'], handoff)
        self.assertEqual(self.batch_cli(*args, '--receipt')['handoff'], handoff)
        for job in (second, audit):
            line, = [line for line in handoff.splitlines() if job['native_ref'] in line]
            key = f"{job['task']}.{job['attempt']}"
            self.assertIn(f"sealed/files/recovery/host-deliveries/{key}.json", line)
            self.assertIn(f"checkpoints/{key}.intent.json", line)
            self.assertIn('sealed/files/evidence/' + job['evidence'], line)
        with self.assertRaisesRegex(ValueError, 'current review delivery'):
            h.submit_handoff(audit['native_ref'].encode())
        self.assertFalse((self.run/'final-handoff.txt').exists())
        self.assertTrue(h.submit_handoff(handoff.encode())['ok'])
        self.assertNotIn(jobs['story', 2]['native_ref'], handoff)
        self.assertNotIn(jobs['audit', 1]['native_ref'], handoff)
        copy = self.run / f'sealed/files/recovery/host-deliveries/{task}.1.json'
        copy.write_bytes(copy.read_bytes() + b' ')
        self.assertNotIn('handoff', self.batch_cli('status', '--brief', exit_code=2))

    def test_checkpoint_needs_successful_status_in_this_attachment(self):
        self.helper.checkpoint('story', 1, 'parent', 'intent')
        ck = ['checkpoint', '--task-id', 'story', '--attempt', '1', '--parent-id', 'parent',
              '--state', 'dispatched', '--agent-id', 'author-a']
        target = self.run/'checkpoints/story.1.dispatched.json'
        self.batch_cli('status', '--brief', '--session', 'old')
        self.batch_cli('prepare', '--spec', 'work/batch/spec.json', '--session', 'new')
        self.assertIn('read status', self.batch_cli(*ck, '--session', 'new', exit_code=2)['error'])
        self.assertFalse(target.exists())
        source = self.root/'inputs/source.md'
        original = source.read_bytes()
        source.write_bytes(b'changed')
        self.batch_cli('status', '--brief', '--session', 'new', exit_code=2)
        source.write_bytes(original)
        self.batch_cli(*ck, '--session', 'new', exit_code=2)
        self.assertFalse(target.exists())
        with patch.dict(os.environ, SWARM_BATCH_SESSION=''):
            token = self.batch_cli('status', '--brief')['session']
            self.batch_cli(*ck, exit_code=2)
            self.assertTrue(self.batch_cli(*ck, '--session', token)['ok'])
        self.assertTrue(target.is_file())

    def test_final_submission_checks_current_host_ref_before_publishing_exact_bytes(self):
        jobs = self.recovery_fixture()
        for task in ('audit', 'story'):
            self.helper.record_delivery(batch.encoded(jobs[task, 2]))
        dest = self.run/'final-handoff.txt'
        cmd = [sys.executable, str(PROJECT/'factory.py'), 'batch', 'submit-handoff',
               '--workspace', str(self.root), '--run-dir', 'work/batch']
        def submit(body, *flags):
            return subprocess.run([*cmd, *flags], input=body, capture_output=True, timeout=15)
        self.assertNotEqual(submit(b'jobs/audit/2').returncode, 0)
        self.helper.seal(['approvals/pass-2.json'], receipt=True)
        for wrong in ('closeout.json', 'jobs/story/2', 'jobs/audit/1', 'jobs/audit/20',
                      'bad/jobs/audit/2', 'jobs/audit/2.bak', 'checkpoints/audit.2.intent.json'):
            with self.subTest(wrong=wrong):
                self.assertNotEqual(submit(wrong.encode()).returncode, 0)
                blocked = submit(batch.encoded({'hook_event_name':'Stop', 'last_assistant_message':wrong}),
                                 '--stop-hook')
                self.assertEqual(json.loads(blocked.stdout)['decision'], 'block')
                self.assertFalse(dest.exists())
        body = '{"交接":"复核已送达","来源":"jobs/audit/2"}'.encode()
        accepted = submit(batch.encoded({'hook_event_name':'Stop', 'last_assistant_message':body.decode()}),
                          '--stop-hook')
        self.assertEqual(json.loads(accepted.stdout), {})
        self.assertEqual(dest.read_bytes(), body)
        self.assertEqual(json.loads(submit(body).stdout)['sha256'], batch.digest(body))
        self.assertNotEqual(submit(body + b' ').returncode, 0)
        self.assertEqual(dest.read_bytes(), body)
        dest.unlink()
        export = b'work/batch/sealed/files/recovery/host-deliveries/audit.2.json'
        self.assertEqual(submit(export).returncode, 0)
        dest.unlink()
        (self.run/'sealed/files/recovery/host-deliveries/audit.2.json').write_bytes(b'{}')
        self.assertNotEqual(submit(export).returncode, 0)
        self.assertFalse(dest.exists())

    def test_recovery_receipt_rejects_wrong_delivery_before_publishing(self):
        records = self.recovery_fixture()
        self.helper.record_delivery(batch.encoded(records[('story', 2)]))
        job = records[('audit', 2)]
        for field, value in [('parent_id', 'someone-else'), ('agent_id', 'author-a'),
                             ('evidence_sha256', '0' * 64), ('evidence', 'approvals/pass-1.json')]:
            with self.subTest(field=field):
                self.helper.record_delivery(batch.encoded({**job, field:value}))
                with self.assertRaises(ValueError):
                    self.helper.seal(['approvals/pass-2.json'], receipt=True)
                self.assertFalse((self.run / 'sealed').exists())
                self.assertFalse((self.run / 'closeout.json').exists())
                (self.run / 'host-deliveries/audit.2.json').unlink()

    def test_preexisting_v1_recovery_seal_can_still_issue_its_original_receipt(self):
        self.recovery_fixture()
        approvals = ['approvals/pass-2.json']
        # Recreate the v1 on-disk format predating host exports.
        prepared = self.helper._prepared_inputs()
        manifest, files, closeout = self.helper._seal_records(approvals, prepared, legacy=True)
        self.assertEqual(manifest['schema'], 1)
        self.helper._publish_seal(self.run / 'sealed', manifest, files, manifest['binding'])
        self.assertEqual(self.batch_cli('status', '--brief')['status'], 'receipt_pending')
        self.assertTrue(self.batch_cli('seal', '--receipt', '--approval', approvals[0])['idempotent'])
        self.assertEqual((self.run / 'closeout.json').read_bytes(), batch.encoded(closeout))
        status = self.batch_cli('status', '--brief')
        self.assertEqual(status['next_action'], 'reuse')
        self.assertNotIn('handoff', status)

    def test_status_recovers_seal_when_closeout_write_was_interrupted(self):
        self.approve()
        approvals = ['approvals/review.json']
        with patch.object(batch, 'write_identical_or_new', side_effect=OSError('interrupted closeout')):
            with self.assertRaises(OSError):
                self.helper.seal(approvals, receipt=True)
        manifest = (self.run / 'sealed/manifest.json').read_bytes()
        pending = self.batch_cli('status', '--brief')
        self.assertEqual((pending['status'], pending['next_action'], pending['approvals']),
                         ('receipt_pending', 'seal_receipt', approvals))
        self.assertFalse((self.run / 'closeout.json').exists())
        self.batch_cli('checkpoint', '--task-id', 'new-task', '--attempt', '1',
                       '--parent-id', 'root-native', '--state', 'intent', exit_code=2)
        recovered = self.batch_cli('seal', '--approval', approvals[0], '--receipt')
        self.assertTrue(recovered['idempotent'])
        self.assertEqual((self.run / 'sealed/manifest.json').read_bytes(), manifest)
        self.assertEqual(self.batch_cli('status', '--brief')['status'], 'sealed')

    def test_verified_clear_allows_next_attempt_and_status_does_not_initialize_missing_batch(self):
        self.assertEqual(self.batch_cli('status', '--brief', run_dir='work/unprepared')['status'], 'unprepared')
        self.assertFalse((self.root / 'work/unprepared').exists())
        checkpoint = ['--task-id', 'write-story', '--parent-id', 'root-native']
        self.batch_cli('checkpoint', *checkpoint, '--attempt', '1', '--state', 'intent')
        (self.run / 'native-check.txt').write_text('Original parent confirmed the dispatch never issued.')
        self.batch_cli('checkpoint', *checkpoint, '--attempt', '1', '--state', 'cleared',
                       '--evidence', 'native-check.txt')
        self.assertEqual(self.batch_cli('status', '--brief')['tasks'][0]['next_action'], 'next_attempt')
        self.assertTrue(self.batch_cli('checkpoint', *checkpoint, '--attempt', '2',
                                      '--state', 'intent')['may_dispatch'])
        (self.root / 'inputs/source.md').write_text('Changed frozen input.')
        self.assertIn('protected source changed', self.batch_cli('status', '--brief', exit_code=2)['error'])
        self.batch_cli('checkpoint', *checkpoint, '--attempt', '2', '--state', 'intent', exit_code=2)

    def test_review_input_preserves_every_byte_and_refreshes_changed_candidate(self):
        folder = self.root / 'other'
        (folder / 'candidates').mkdir(parents=True)
        helper = batch.Batch(self.root, 'other')
        binary = self.root / 'inputs/photo.bin'
        binary.write_bytes(b'\xff\x00')
        self.spec['sources'].append('inputs/photo.bin')
        self.spec['artifacts'].append({'path': 'candidates/story.txt', 'author': 'author-a', 'format': 'txt'})
        (folder / 'spec.json').write_bytes(batch.encoded(self.spec))
        helper.prepare('other/spec.json')
        expected = {'sources/inputs/source.md': (self.root / 'inputs/source.md').read_bytes(),
                    'artifacts/candidates/story.md': '# 字\r\n同文\r\n'.encode(),
                    'artifacts/candidates/story.txt': '字\n同文\r\n'.encode()}
        for name, data in expected.items():
            if name.startswith('artifacts/'):
                (folder / name.removeprefix('artifacts/')).write_bytes(data)
        packet = helper.review_input()
        self.assertEqual(packet['read_separately'], ['sources/inputs/photo.bin'])
        actual = {p: (head + group['body']).encode() for group in packet['documents'] for p, head in group['heads'].items()}
        self.assertEqual(actual, expected)
        self.assertEqual(len(packet['documents']), 2)
        (folder / 'candidates/story.txt').write_bytes('字\n同文\n'.encode())
        changed = helper.review_input()
        self.assertNotEqual(changed['binding_id'], packet['binding_id'])
        self.assertEqual(len(changed['documents']), 3)

    def test_repeat_review_uses_changes_but_binds_all_files(self):
        full = self.batch_cli('review-input')
        prior = full['binding_id']
        self.approve()
        self.artifact.write_bytes(b'# Revised\r\nExact body\r\n')
        delta = self.batch_cli('review-input', '--since-binding', prior)
        self.assertEqual(delta['documents'], [{'heads': {'artifacts/candidates/story.md': '# Revised\r\n'},
                                               'body': 'Exact body\r\n'}])
        self.assertEqual(delta['unchanged_omitted'], 1)
        self.assertEqual(delta['checks'], full['checks'])
        self.assertEqual(delta['binding_id'], self.batch_cli('review-input')['binding_id'])
        self.assertNotEqual(delta['binding_id'], prior)
        self.batch_cli('seal', '--approval', 'approvals/review.json', exit_code=2)
        same = self.batch_cli('review-input', '--since-binding', delta['binding_id'])
        self.assertEqual((same['documents'], same['unchanged_omitted']), ([], 2))
        related = self.batch_cli('review-input', '--since-binding', prior, '--include', 'sources/inputs/source.md')
        self.assertEqual(related['documents'], self.batch_cli('review-input')['documents'])
        self.batch_cli('review-input', '--since-binding', prior, '--include', 'sources/unknown', exit_code=2)
        self.batch_cli('review-input', '--since-binding', '0' * 64, exit_code=2)
        (self.run / 'review-bindings' / (prior + '.json')).write_bytes(b'changed')
        self.batch_cli('review-input', '--since-binding', prior, exit_code=2)

    def test_repeat_review_includes_equivalent_files_and_explicit_binary_inputs(self):
        run = self.root / 'equivalent'
        (run / 'candidates').mkdir(parents=True)
        binary = 'inputs/picture.bin'
        (self.root / binary).write_bytes(b'\x00\xff')
        self.spec['sources'].append(binary)
        names = ['candidates/' + c + '.md' for c in 'abc']
        self.spec['artifacts'] = [{'path': n, 'author': 'writer', 'format': 'md'} for n in names]
        self.spec['equivalent'] = [names[1:], names[:2]]
        (run / 'spec.json').write_bytes(batch.encoded(self.spec))
        helper = batch.Batch(self.root, 'equivalent')
        helper.prepare('equivalent/spec.json')
        for name in names:
            (run / name).write_text('Heading\n')
        prior = helper.review_input()['binding_id']
        (run / names[0]).write_text('# Heading\n')
        delta = helper.review_input(prior, ['sources/' + binary])
        docs = {name for group in delta['documents'] for name in group['heads']}
        self.assertEqual(docs, {'artifacts/' + name for name in names})
        self.assertEqual(delta['read_separately'], ['sources/' + binary])
        self.assertEqual(delta['unchanged_omitted'], 1)

    def test_explicit_approval_requires_current_read_and_an_independent_complete_verdict(self):
        (self.run / 'approvals').mkdir()
        (self.run / 'approvals/report.md').write_text('Concrete independent findings.')
        ident = self.helper.review_input()['binding_id']
        def sign(binding, role, passed):
            return self.helper.approve(binding, role, passed, 'approvals/report.md', 'approvals/review.json')
        checks = self.spec['required_checks']
        for reviewer, passed in [('author-a', checks), ('reader', checks[:1])]:
            with self.assertRaises(ValueError):
                sign(ident, reviewer, passed)
        self.artifact.write_text('New edition')
        with self.assertRaises(ValueError):
            sign(ident, 'reader', checks)
        self.assertFalse((self.run / 'approvals/review.json').exists())
        sign(self.helper.review_input()['binding_id'], 'reader', checks)
        self.assertTrue(self.helper.seal(['approvals/review.json'], receipt=True)['sealed'])

    def test_prepare_handoff_is_compact_frozen_and_only_before_writes(self):
        name = 'work/batch/spec.json'
        with self.assertRaises(ValueError):
            self.helper.prepare(name, handoff=True)
        self.artifact.unlink()
        result = self.helper.prepare(name, handoff=True, brief='inputs/source.md')
        packet = json.loads(Path(result['handoff']).read_text())
        self.assertEqual(packet['phase'], 'prepared')
        self.assertEqual(packet['prepared_sha256'], batch.digest((self.run / 'prepared.json').read_bytes()))
        self.assertEqual(packet['brief'], str(self.root / 'inputs/source.md'))
        self.assertNotIn('Original source.', str(packet))
        self.assertEqual(self.helper.prepare(name, True, 'inputs/source.md'), result)
        with self.assertRaises(ValueError):
            self.helper.prepare(name, True, 'inputs/missing.md')
        with self.assertRaises(ValueError):
            self.helper.prepare(name, True)
        (self.run / 'approvals').mkdir()
        (self.run / 'approvals/report.md').write_text('in progress')
        with self.assertRaises(ValueError):
            self.helper.prepare(name, True, 'inputs/source.md')

    def test_incoming_coordinator_can_dispatch_from_spec_without_predecessor_call(self):
        fresh = self.root / 'fresh'
        fresh.mkdir()
        spec_bytes = batch.encoded(self.spec)
        (fresh / 'spec.json').write_bytes(spec_bytes)
        command = [sys.executable, str(PROJECT / 'scripts/swarm_batch.py'), 'prepare',
                   '--workspace', str(self.root), '--run-dir', 'fresh', '--spec', 'fresh/spec.json',
                   '--dispatch', '--brief', 'inputs/source.md']
        def run():
            return subprocess.run(command, text=True, capture_output=True)

        first = run()
        self.assertEqual(first.returncode, 0, first.stdout)
        packet = json.loads(first.stdout)
        self.assertFalse(packet['idempotent'])
        self.assertEqual(packet['spec'], self.spec)
        self.assertEqual(packet['spec_sha256'], batch.digest(spec_bytes))
        self.assertEqual(packet['brief'], 'inputs/source.md')
        self.assertTrue(Path(packet['handoff']).is_file())
        self.assertNotIn('Original source.', first.stdout)
        self.assertTrue(json.loads(run().stdout)['idempotent'])
        candidate = fresh / 'candidates' / 'draft.tmp'
        candidate.parent.mkdir()
        candidate.write_text('In progress')
        self.assertNotEqual(run().returncode, 0)
        candidate.unlink()
        (self.root / 'inputs/source.md').write_text('Changed')
        self.assertNotEqual(run().returncode, 0)

    def test_binding_and_receipt_preserve_independent_version_gate(self):
        checked = self.helper.check(save_binding=True)
        original = json.loads(Path(checked['binding_path']).read_text())
        self.assertEqual(original, self.helper.check()['binding'])
        self.assertNotIn('binding', checked)
        approval = self.approve()
        self.assertEqual(original, approval['binding'])
        self.artifact.write_text('New candidate version')
        with self.assertRaises(ValueError):
            self.helper.seal(['approvals/review.json'], receipt=True)
        self.assertFalse((self.run / 'closeout.json').exists())
        self.assertNotEqual(self.helper.check(save_binding=True)['binding_path'], checked['binding_path'])
        self.approve()
        self.helper.seal(['approvals/review.json'])
        result = self.helper.seal(['approvals/review.json'], receipt=True)
        self.assertTrue(result['idempotent'])
        receipt = json.loads(Path(result['receipt']).read_text())
        self.assertEqual(receipt['manifest_sha256'], batch.digest((self.run / receipt['manifest']).read_bytes()))
        self.assertEqual(receipt['checks'], self.spec['required_checks'])
        self.assertEqual((self.run / receipt['reviews'][0]['report']).read_text(), (self.run / 'approvals/report.md').read_text())
        self.assertEqual((self.run / receipt['artifacts'][0]).read_bytes(), self.artifact.read_bytes())
        self.assertEqual(self.helper.seal(['approvals/review.json'], receipt=True), result)
        Path(result['receipt']).write_text('existing user file')
        with self.assertRaises(ValueError):
            self.helper.seal(['approvals/review.json'], receipt=True)

    def approve(self, reviewer='reader-b', checks=None):
        (self.run / 'approvals').mkdir(exist_ok=True)
        report = b'Full independent review evidence of this exact fixture.\n'
        (self.run / 'approvals/report.md').write_bytes(report)
        approval = {'reviewer': reviewer, 'verdict': 'pass', 'binding': self.helper.check()['binding'],
                    'checks': checks if checks is not None else self.spec['required_checks'],
                    'evidence': {'path': 'approvals/report.md', 'sha256': batch.digest(report)}}
        (self.run / 'approvals/review.json').write_bytes(batch.encoded(approval))
        return approval

    def test_prepare_idempotent_and_changed_sources_cannot_reset(self):
        self.assertTrue(self.helper.prepare('work/batch/spec.json')['idempotent'])
        before = (self.run / 'prepared.json').read_bytes()
        (self.root / 'inputs/source.md').write_text('Changed original')
        with self.assertRaises(ValueError):
            self.helper.prepare('work/batch/spec.json')
        with self.assertRaises(ValueError):
            self.helper.check()
        self.assertEqual(before, (self.run / 'prepared.json').read_bytes())

    def test_spec_cannot_remove_required_checks_after_prepare(self):
        self.approve()
        self.spec['required_checks'].pop()
        self.save_spec()
        with self.assertRaises(ValueError):
            self.helper.prepare('work/batch/spec.json')
        with self.assertRaises(ValueError):
            self.helper.seal(['approvals/review.json'])

    def test_generic_checks_and_seal_idempotence(self):
        self.approve()
        a = self.helper.seal(['approvals/review.json'])
        b = self.helper.seal(['approvals/review.json'])
        self.assertFalse(a['idempotent'])
        self.assertTrue(b['idempotent'])
        self.assertEqual(a['manifest_sha256'], b['manifest_sha256'])
        sealed_source = self.run / 'sealed/files/sources/inputs/source.md'
        self.assertEqual(sealed_source.read_bytes(), (self.root / 'inputs/source.md').read_bytes())

    def test_candidate_revision_invalidates_approval_new_full_review_passes(self):
        self.approve()
        self.artifact.write_text('A revised current candidate.')
        with self.assertRaises(ValueError):
            self.helper.seal(['approvals/review.json'])
        self.assertFalse((self.run / 'sealed').exists())
        self.approve()
        self.assertTrue(self.helper.seal(['approvals/review.json'])['sealed'])

    def test_author_cannot_self_approve(self):
        self.approve(reviewer='author-a')
        with self.assertRaises(ValueError):
            self.helper.seal(['approvals/review.json'])

    def test_missing_semantic_checks_fail_even_when_mechanics_pass(self):
        self.assertEqual(self.helper.check()['mechanical'], 'pass')
        self.approve(checks=['full_read'])
        with self.assertRaises(ValueError):
            self.helper.seal(['approvals/review.json'])

    def test_source_drift_fails_even_after_new_approval_attempt(self):
        self.approve()
        (self.root / 'inputs/source.md').write_text('Changed source')
        with self.assertRaises(ValueError):
            self.helper.seal(['approvals/review.json'])
        with self.assertRaises(ValueError):
            self.helper.check()

    def test_evidence_change_fails(self):
        self.approve()
        (self.run / 'approvals/report.md').write_text('Altered report')
        with self.assertRaises(ValueError):
            self.helper.seal(['approvals/review.json'])

    def test_seal_conflict_never_replaces_previous(self):
        self.approve()
        self.helper.seal(['approvals/review.json'])
        previous = (self.run / 'sealed/manifest.json').read_bytes()
        self.artifact.write_text('New revision')
        self.approve()
        with self.assertRaises(ValueError):
            self.helper.seal(['approvals/review.json'])
        self.assertEqual(previous, (self.run / 'sealed/manifest.json').read_bytes())

    def test_sealed_file_tampering_and_extras_rejected(self):
        self.approve()
        self.helper.seal(['approvals/review.json'])
        path = self.run / 'sealed/files/artifacts/candidates/story.md'
        original = path.read_bytes()
        path.write_text('tampered')
        with self.assertRaises(ValueError):
            self.helper.seal(['approvals/review.json'])
        path.write_bytes(original)
        (self.run / 'sealed/extra').write_text('extra')
        with self.assertRaises(ValueError):
            self.helper.seal(['approvals/review.json'])

    def test_path_traversal_and_absolute_paths_rejected(self):
        for name in ('../escape', '/escape', 'work/../escape', 'work//escape', './work', 'work\\escape'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                batch.Batch(self.root, name)

    @unittest.skipUnless(CAN_SYMLINK, 'creating symlinks needs extra privileges on this OS')
    def test_run_source_and_candidate_symlinks_rejected(self):
        (self.root / 'link').symlink_to(self.root / 'work', target_is_directory=True)
        with self.assertRaises(ValueError):
            batch.Batch(self.root, 'link/batch')
        self.artifact.unlink()
        self.artifact.symlink_to(self.root / 'inputs/source.md')
        with self.assertRaises(ValueError):
            self.helper.check()
        self.artifact.unlink()
        self.artifact.write_text('Candidate')
        src = self.root / 'inputs/source.md'
        src.unlink()
        src.symlink_to(self.artifact)
        with self.assertRaises(ValueError):
            self.helper.check()

    def test_hardlinked_candidate_to_source_rejected(self):
        import os
        self.artifact.unlink()
        os.link(self.root / 'inputs/source.md', self.artifact)
        with self.assertRaises(ValueError):
            self.helper.check()

    def test_invalid_format_and_expected_hash(self):
        self.artifact.write_bytes(b'\xff')
        with self.assertRaises(ValueError):
            self.helper.check()
        self.artifact.write_text('Valid text')
        self.spec['artifacts'][0]['sha256'] = '0' * 64
        self.save_spec()
        (self.run / 'prepared.json').unlink()  # isolated fixture only, not a supported reset API
        self.helper.prepare('work/batch/spec.json')
        with self.assertRaises(ValueError):
            self.helper.check()

    def test_md_txt_equivalence_and_mismatch(self):
        self.spec['artifacts'].append({'path': 'candidates/story.txt', 'author': 'author-a', 'format': 'txt'})
        self.spec['equivalent'] = [['candidates/story.md', 'candidates/story.txt']]
        self.save_spec()
        (self.run / 'prepared.json').unlink()
        self.helper.prepare('work/batch/spec.json')
        txt = self.run / 'candidates/story.txt'
        txt.write_text('Story\n\nA clear sentence.\n')
        self.assertTrue(self.helper.check()['ok'])
        # A missing title is content loss, not a formatting normalization.
        txt.write_text('A clear sentence.\n')
        with self.assertRaises(ValueError) as raised:
            self.helper.check()
        self.assertEqual(str(raised.exception),
                         'declared text equivalence failed: candidates/story.md <> candidates/story.txt')
        self.assertNotIn('A clear sentence', str(raised.exception))
        txt.write_text('Different content')
        with self.assertRaises(ValueError):
            self.helper.check()

    def test_unrecognized_spec_commands_and_duplicate_json_keys_rejected(self):
        self.spec['command'] = 'must never run'
        self.save_spec()
        with self.assertRaises(ValueError):
            self.helper.prepare('work/batch/spec.json')
        with self.assertRaises(ValueError):
            batch.parsed('{"a":1,"a":2}')

    def test_checks_are_required_nonempty_unique(self):
        for value in (None, [], ['a', 'a'], ['']):
            self.spec['required_checks'] = value
            self.save_spec()
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.helper.prepare('work/batch/spec.json')


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.log = Path(self.temp.name).resolve() / 'explicit.jsonl'
        self.since, self.until = '2026-11-28T00:00:00Z', '2026-11-29T00:00:00Z'

    def record(self, rid='response-a', usage=None, timestamp='2026-11-28T01:00:00Z'):
        return {'type': 'token_usage_record', 'timestamp': timestamp, 'payload': {
            'response_id': rid, 'usage': usage or {'input_tokens': 100, 'cached_input_tokens': 60,
            'output_tokens': 20, 'reasoning_output_tokens': 7, 'total_tokens': 120},
            'thread_token_usage': {'input_tokens': 999999}}}

    def write(self, records):
        self.log.write_text(''.join(json.dumps(r) + '\n' for r in records))

    def test_route_uses_owned_distinct_recent_responses_and_honors_checkpoint(self):
        def sample(id, owner, size, cache, seconds):
            row = self.record(id, {'input_tokens': size, 'cached_input_tokens': cache,
                                   'output_tokens': 3, 'reasoning_output_tokens': 1},
                              f'2026-11-28T01:00:{seconds:02d}Z')
            row['payload']['thread_id'] = owner
            return row
        now = batch.instant('2026-11-28T01:00:30Z')
        def route(**opts):
            return batch.context_route(str(self.log), 'root', now=now, **opts)
        warm = sample('warm', 'root', 40000, 39500, 5)
        cold = sample('cold', 'root', 40500, 8000, 16)
        other = sample('big', 'child', 200000, 0, 12)
        self.write([warm, other, warm, cold])
        first = route(through='2026-11-28T01:00:15Z')
        self.assertEqual((first['route'], first['samples']), ('reuse', 1))
        self.assertEqual(route()['reason'], 'low_cache_hit')
        self.assertEqual(route(max_idle=2)['reason'], 'old_observation')
        self.assertEqual(route(max_reuse_input=30000)['reason'], 'long_context')
        self.assertEqual(route(fresh_input=45000)['reason'], 'already_short')
        self.write([other])
        self.assertEqual(route()['reason'], 'no_owned_measurement')

    def summary(self, logs=None):
        return batch.usage(logs or [str(self.log)], self.since, self.until)

    def test_deduplicate_responses_across_explicit_logs_ignore_snapshots(self):
        a = self.record()
        self.write([a, a, self.record('response-b'), {'type': 'event_msg', 'payload': {
            'type': 'token_count', 'info': {'total_token_usage': {'input_tokens': 999999}}}}])
        other = self.log.with_name('second.jsonl')
        other.write_text(json.dumps(a) + '\n')
        result = self.summary([str(self.log), str(other)])
        self.assertEqual({k: result[k] for k in ('responses', 'input', 'cache', 'noncache', 'output', 'reasoning', 'total')},
                         dict(responses=2, input=200, cache=120, noncache=80, output=40, reasoning=14, total=240))

    def test_conflicting_response_usage_is_unreliable(self):
        a, b = self.record(), self.record()
        b['payload']['usage']['input_tokens'] += 1
        b['payload']['usage']['total_tokens'] += 1
        self.write([a, b])
        with self.assertRaises(ValueError):
            self.summary()

    def test_actual_usage_preferred_over_response_associated_fallback(self):
        actual, fallback = self.record(), self.record()
        fallback['payload']['last_token_usage'] = fallback['payload'].pop('usage')
        fallback['payload']['last_token_usage']['input_tokens'] = 90
        fallback['payload']['last_token_usage']['total_tokens'] = 110
        for records in ([actual, fallback], [fallback, actual]):
            self.write(records)
            self.assertEqual(self.summary()['input'], 100)

    def test_since_inclusive_until_exclusive(self):
        self.write([self.record('start', timestamp=self.since), self.record('end', timestamp=self.until)])
        self.assertEqual(self.summary()['responses'], 1)

    def test_authority_id_timestamp_and_counts_required(self):
        base = self.record()
        records = []
        for field in ('response_id', 'usage'):
            row = copy.deepcopy(base)
            del row['payload'][field]
            records.append(row)
        row = copy.deepcopy(base)
        del row['timestamp']
        records.append(row)
        for field, value in [('cached_input_tokens', 101), ('reasoning_output_tokens', 21),
                             ('input_tokens', True), ('output_tokens', -1), ('total_tokens', 0)]:
            row = copy.deepcopy(base)
            row['payload']['usage'][field] = value
            records.append(row)
        for row in records:
            self.write([row])
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.summary()

    def test_snapshots_alone_do_not_report_reliable_zero(self):
        self.write([{'type': 'event_msg', 'payload': {'type': 'token_count',
                    'info': {'total_token_usage': {'input_tokens': 999999}}}}])
        with self.assertRaises(ValueError):
            self.summary()

    def test_timezone_and_explicit_logs_required(self):
        self.write([self.record()])
        with self.assertRaises(ValueError):
            batch.usage([str(self.log)], '2026-11-28', self.until)
        with self.assertRaises(ValueError):
            self.summary(['relative.jsonl'])


if __name__ == '__main__':
    unittest.main()
