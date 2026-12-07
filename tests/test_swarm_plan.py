import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import swarm_plan as plan  # noqa: E402


def good():
    return {
        'goal': 'ship feature',
        'stages': [{'id': 'design', 'title': '方案'}, {'id': 'build', 'title': '实现'}, {'id': 'verify', 'title': '复核'}],
        'tasks': [
            {'id': 'd', 'stage': 'design', 'owner': 'architect', 'brief': 'design', 'read_only': True, 'reads': [], 'acceptance': ['spec written']},
            {'id': 'a', 'stage': 'build', 'owner': 'alice', 'brief': 'api', 'writes': ['src/api'], 'reads': [], 'depends_on': ['d'], 'acceptance': ['tests pass']},
            {'id': 'b', 'stage': 'build', 'owner': 'bob', 'brief': 'ui', 'writes': ['src/ui'], 'reads': [], 'depends_on': ['d'], 'acceptance': ['renders']},
            {'id': 'r', 'stage': 'verify', 'owner': 'rita', 'role': 'reviewer', 'brief': 'review', 'reviews': ['a', 'b'],
             'depends_on': ['a', 'b'], 'acceptance': ['signed off']},
        ],
    }


class PlanTests(unittest.TestCase):
    def test_valid_plan_has_waves_and_members(self):
        errors, _, layers = plan.validate(good())
        self.assertEqual(errors, [])
        self.assertEqual(layers, [['d'], ['a', 'b'], ['r']])
        out = plan.members_file(good(), 't1')
        self.assertEqual(out['members']['/root/alice']['stageId'], 'build')
        self.assertEqual(out['stages'][1]['members'], ['/root/alice', '/root/bob'])

    def test_role_labels_are_optional_public_names(self):
        p = good()
        p['tasks'][1]['roleLabel'] = ' 接口实现 '
        p['tasks'][3]['roleLabel'] = '回归复核'
        self.assertEqual(plan.validate(p)[0], [])
        output = plan.members_file(p, 't1')['members']
        self.assertEqual(output['/root/alice']['roleLabel'], '接口实现')
        self.assertEqual(output['/root/rita']['roleLabel'], '回归复核')
        self.assertNotIn('roleLabel', output['/root/bob'])

        for invalid in (None, '', ' ' * 40, 'a' * 41, '多行\n职责'):
            with self.subTest(roleLabel=invalid):
                p['tasks'][1]['roleLabel'] = invalid
                self.assertTrue(any('roleLabel' in error for error in plan.validate(p)[0]))

    def test_plan_contract_rejects_coercions_and_read_only_writes(self):
        for field, value in [('goal', None), ('brief', 1), ('read_only', 'false'), ('read_only', True)]:
            with self.subTest(field=field, value=value):
                candidate = good()
                target = candidate if field == 'goal' else candidate['tasks'][1]
                target[field] = value
                self.assertTrue(any(field in error for error in plan.validate(candidate)[0]))

    def test_freeform_constraints_do_not_silently_pass_as_dispatch_checks(self):
        candidate = dict(good(), constraints=['private constraint'], contract='private contract')
        errors, warnings, _ = plan.validate(candidate)
        self.assertFalse(errors)
        for key in ('constraints', 'contract'):
            self.assertTrue(any(f'top-level {key} is metadata only' in w for w in warnings))
        self.assertNotIn('private constraint', plan.brief_text(candidate, 'a'))

    def test_parallel_write_overlap_rejected(self):
        p = good(); p['tasks'][2]['writes'] = ['src/api/routes']
        self.assertTrue(any('parallel' in e for e in plan.validate(p)[0]))

    def test_reviewer_must_be_independent_and_cover_writers(self):
        p = good(); p['tasks'][3]['owner'] = 'alice'
        self.assertTrue(any('independent' in e for e in plan.validate(p)[0]))
        p = good(); p['tasks'][3]['reviews'] = ['a']
        self.assertTrue(any('no independent reviewer' in e for e in plan.validate(p)[0]))

    def test_cycle_missing_acceptance_unknown_stage(self):
        p = good(); p['tasks'][0]['depends_on'] = ['r']
        self.assertTrue(any('cycle' in e for e in plan.validate(p)[0]))
        p = good(); p['tasks'][1]['acceptance'] = []
        self.assertTrue(any('acceptance' in e for e in plan.validate(p)[0]))
        p = good(); p['tasks'][1]['stage'] = 'nope'
        self.assertTrue(any('not declared' in e for e in plan.validate(p)[0]))


class BriefVerifyTests(unittest.TestCase):
    def test_brief_is_compact_and_references_packet(self):
        text = plan.brief_text(good(), 'a')
        self.assertIn('work/swarm/packet.md', text)
        self.assertIn('src/api', text)
        self.assertIn(plan.report_name(good()['tasks'][1], plan.run_key(good())), text)
        self.assertLess(len(text), 600)

    def test_brief_points_to_packet_rules_originals_and_search_index(self):
        text = plan.brief_text(good(), 'a')
        self.assertIn('共同背景', text)
        self.assertIn('extract work/swarm/plan.json --task a', text)
        self.assertLess(len(text), 600)
        p = good(); p['tasks'][1]['reads'] = ['/x/spec.md#L1-L10']
        text = plan.brief_text(p, 'a')
        self.assertIn(plan.material_index_name('a', plan.run_key(p)), text)
        self.assertIn('完整读取原件', text)
        p['tasks'][3]['reads'] = ['spec.md']
        self.assertIn(plan.material_index_name('r', plan.run_key(p)), plan.brief_text(p, 'r'))
        self.assertNotIn('清单外取证', plan.brief_text(p, 'r'))
        p['profiles'] = {'executor': 'swarm-executor'}
        self.assertIn('档案：subagent_type=swarm-executor', plan.brief_text(p, 'a'))
        self.assertNotIn('档案：', plan.brief_text(p, 'r'))

    def test_verify_flags_stage_mismatch_unplanned_and_dismissed(self):
        state = {'members': [
            {'id': 'r', 'isRoot': True},
            {'id': 'u1', 'name': 'alice', 'path': '/root/alice', 'stageId': 'design', 'employment': 'employed'},
            {'id': 'u2', 'name': 'zed', 'path': '/root/zed', 'stageId': 'build', 'employment': 'employed'},
            {'id': 'u3', 'name': 'bob', 'path': '/root/bob', 'stageId': 'build', 'employment': 'dismissed'},
        ]}
        problems, notes = plan.verify(good(), state)
        text = '\n'.join(problems)
        self.assertIn('stage', text)
        self.assertIn('zed is not in the plan', text)
        self.assertIn('dismissed', text)
        self.assertTrue(any('architect' in n for n in notes))

    def test_verify_ok_when_plan_matches(self):
        state = {'members': [{'id': 'r', 'isRoot': True}] + [
            {'id': k, 'name': k, 'path': '/root/' + k, 'stageId': s, 'employment': 'employed'}
            for k, s in (('architect', 'design'), ('alice', 'build'), ('bob', 'build'), ('rita', 'verify'))]}
        self.assertEqual(plan.verify(good(), state), ([], []))


class BoardBriefTests(unittest.TestCase):
    def test_brief_state_drops_posts_and_edges(self):
        import importlib.util, threading
        spec = importlib.util.spec_from_file_location('swarm_board', Path(__file__).resolve().parents[1] / 'scripts/swarm_board.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        board = module.Board.__new__(module.Board)
        board.condition = threading.Condition()
        board.state = {'version': 1, 'runId': 'x', 'members': [{'id': 'a', 'name': 'n', 'status': 'working', 'inputTokens': 9}],
                       'posts': [{'id': 'p'}] * 50, 'edges': [{'a': 1}] * 50, 'stages': [], 'totals': {'members': 1},
                       'sharedBoard': {'enabled': True, 'pending': 0, 'membersFile': 'f', 'bridge': {'status': 'offline'}}}
        brief = board.brief_state()
        self.assertNotIn('posts', brief)
        self.assertNotIn('edges', brief)
        self.assertNotIn('inputTokens', brief['members'][0])
        self.assertEqual(brief['sharedBoard']['bridge'], 'offline')


class SoloTests(unittest.TestCase):
    def test_solo_downgrades_independence_but_keeps_other_rules(self):
        p = good(); p['tasks'][3]['owner'] = 'alice'; p['tasks'][3]['reviews'] = ['a']
        errors, warnings, layers = plan.validate(p)
        self.assertTrue(errors)
        errors, warnings, layers = plan.validate(p, solo=True)
        self.assertEqual(errors, [])
        self.assertTrue(any('solo' in w for w in warnings))
        p['tasks'][1]['acceptance'] = []
        self.assertTrue(any('acceptance' in e for e in plan.validate(p, solo=True)[0]))

    def test_cli_prints_serial_order(self):
        import contextlib, io, json, tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'plan.json'
            path.write_text(json.dumps(good()), encoding='utf-8')
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = plan.main(['check', str(path), '--solo'])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(buffer.getvalue())['order'], ['d', 'a', 'b', 'r'])


class InitTests(unittest.TestCase):
    def test_init_writes_a_plan_that_passes_check_and_refuses_overwrite(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            out, packet = Path(folder) / 'plan.json', Path(folder) / 'packet.md'
            created = plan.init_files('ship it', None, out, packet)
            errors, warnings, layers = plan.validate(created)
            self.assertEqual(errors, [])
            self.assertEqual(layers, [['spec'], ['build'], ['review']])
            text = packet.read_text(encoding='utf-8')
            self.assertIn('## 共同背景', text)
            self.assertIn('## review', text)
            with self.assertRaises(ValueError):
                plan.init_files('again', None, out, packet)
            plan.init_files('again', ['a:一', 'b'], out, packet, force=True)
            self.assertEqual([s['id'] for s in plan.load(out)['stages']], ['a', 'b'])
            self.assertEqual(plan.validate(plan.load(out))[0], [])

    def test_init_cli_reports_error_for_bad_stage(self):
        import contextlib, io, tempfile
        with tempfile.TemporaryDirectory() as folder:
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = plan.main(['init', '--goal', 'g', '--stages', ':x', '--out', str(Path(folder) / 'p.json'), '--packet-out', str(Path(folder) / 'k.md')])
            self.assertEqual(code, 2)


class ReadingScopeTests(unittest.TestCase):
    """The reading scope of a writing executor is data the gate can check; reviewers stay unrestricted."""

    def test_writing_executor_must_declare_reads(self):
        p = good(); del p['tasks'][1]['reads']
        self.assertTrue(any('must declare reads' in e for e in plan.validate(p)[0]))
        p = good(); p['tasks'][1]['reads'] = 'src/api'
        self.assertTrue(any('reads must be a list' in e for e in plan.validate(p)[0]))
        errors, warnings, _ = plan.validate(good())
        self.assertEqual(errors, [])
        self.assertTrue(any('reads is empty' in w for w in warnings))
        p = good(); del p['tasks'][0]['reads']
        self.assertEqual([e for e in plan.validate(p)[0] if 'reads' in e], [])

    def test_reads_paths_and_ranges_are_checked_except_upstream_products(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'spec.md'
            source.write_text('a\nb\nc\n', encoding='utf-8')
            p = good(); p['tasks'][1]['reads'] = [str(source) + '#L2-L3']
            self.assertEqual(plan.validate(p)[0], [])
            p['tasks'][1]['reads'] = [str(source) + '#L2-L9']
            self.assertTrue(any('exceeds' in e for e in plan.validate(p)[0]))
            p['tasks'][1]['reads'] = [str(Path(folder) / 'missing.md')]
            self.assertTrue(any('does not exist' in e for e in plan.validate(p)[0]))
            p['tasks'][1]['reads'] = ['spec#x-y']
            self.assertTrue(any('reads entry must be' in e for e in plan.validate(p)[0]))
            # A path under an upstream task's writes is checked when the source list is prepared.
            p = good(); p['tasks'][0].pop('read_only'); p['tasks'][0]['writes'] = ['docs']
            p['tasks'][1]['reads'] = [str(Path(folder) / 'docs' / 'spec.md')]
            self.assertEqual([e for e in plan.validate(p, workspace=folder)[0] if 'reads' in e], [])

    def test_profile_must_be_installed_before_dispatch(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            p = good(); p['profiles'] = {'executor': 'swarm-executor'}
            self.assertTrue(any("profile 'swarm-executor' is not installed" in e for e in plan.validate(p, workspace=folder)[0]))
            agents = Path(folder) / '.zcode' / 'agents'
            agents.mkdir(parents=True)
            (agents / 'swarm-executor.md').write_text('name: swarm-executor\n', encoding='utf-8')
            self.assertFalse(any('not installed' in e for e in plan.validate(p, workspace=folder)[0]))
            p['profiles'] = ['swarm-executor']
            self.assertTrue(any('profiles must map' in e for e in plan.validate(p, workspace=folder)[0]))

    def test_verify_summarises_the_skill_scope_log(self):
        import contextlib, io, json, os, tempfile
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / plan.MATERIALS_DIR / plan.run_key(good(), workspace=folder) / 'a.scope.log'
            log.parent.mkdir(parents=True)
            log.write_text('2026-12-01T00:00:00\t3\t2\t9\t1200\t9\tcomplete\n'
                           + json.dumps({'hits': 65, 'output': 'a.extract-2.json'}) + '\n', encoding='utf-8')
            previous = os.getcwd()
            os.chdir(folder)
            try:
                problems, notes = plan.verify(good(), {'members': [{'id': 'r', 'isRoot': True}]})
            finally:
                os.chdir(previous)
            self.assertIn('task a: 2 search call(s), 65 hits in complete indexes', '\n'.join(notes))


class PacketTests(unittest.TestCase):
    def test_shared_background_and_each_task_remain_addressable(self):
        sample = good()
        text = plan.packet_template(sample)
        self.assertIn(sample['goal'], text)
        self.assertIn('## 共同背景', text)
        for task in sample['tasks']:
            self.assertIn(f"## {task['id']}\n\n{task['brief']}", text)


class AgentProfileTests(unittest.TestCase):
    def test_agents_installs_profiles_and_only_replaces_its_own_files(self):
        import contextlib, io, json, tempfile, unittest.mock
        with tempfile.TemporaryDirectory() as folder:
            agents = Path(folder) / '.zcode' / 'agents'
            agents.mkdir(parents=True)
            (agents / 'swarm-executor.md').write_text('name: swarm-executor\n', encoding='utf-8')
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = plan.main(['agents', '--workspace', folder])
            self.assertEqual(code, 0)
            out = json.loads(buffer.getvalue())
            self.assertEqual(len(out['skipped']), 1)
            self.assertEqual(len(out['installed']), 1)
            self.assertEqual((agents / 'swarm-executor.md').read_text(encoding='utf-8'), 'name: swarm-executor\n')
            self.assertIn('reopen the session', out['next'])
            with contextlib.redirect_stdout(io.StringIO()):
                plan.main(['agents', '--workspace', folder, '--force'])
            installed = (agents / 'swarm-executor.md').read_text(encoding='utf-8')
            self.assertIn(plan.PROFILE_MARKER, installed)
            self.assertIn('tools: [Bash, Read, Edit, Write, WebFetch, WebSearch, TodoWrite]', installed)
            self.assertNotIn('thoughtLevel', installed)
            with contextlib.redirect_stdout(io.StringIO()):
                plan.main(['agents', '--workspace', folder, '--no-agents-md'])
            self.assertIn('injectAgentsMd: false', (agents / 'swarm-reviewer.md').read_text(encoding='utf-8'))
            self.assertNotIn('Edit', (agents / 'swarm-reviewer.md').read_text(encoding='utf-8').split('tools: [')[1].split(']')[0])
            with unittest.mock.patch.object(plan.Path, 'home', return_value=Path(folder) / 'home'):
                with contextlib.redirect_stdout(io.StringIO()):
                    code = plan.main(['agents', '--scope', 'user', '--workspace', folder])
            self.assertEqual(code, 0)
            self.assertTrue((Path(folder) / 'home' / '.zcode' / 'agents' / 'swarm-executor.md').is_file())
            self.assertFalse((Path(folder) / 'home' / '.zcode' / 'agents' / 'swarm-executor.md').read_text(encoding='utf-8').count('# ') != 1)


class DispatchCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.plan = good()

    def cli(self, command='check', *args, code=0):
        (self.root / 'plan.json').write_text(json.dumps(self.plan), encoding='utf-8')
        proc = subprocess.run([sys.executable, plan.__file__, command, 'plan.json', *args], cwd=self.root,
                              capture_output=True, encoding='utf-8')
        self.assertEqual(proc.returncode, code, (proc.stdout, proc.stderr))
        return proc.stdout if command == 'brief' and code == 0 else json.loads(proc.stdout)

    def test_prepare_routes_only_the_requested_group_and_retains_its_full_evidence(self):
        detail = '完整要求' * 400
        self.plan['tasks'][1]['acceptance'] = [detail]
        self.plan['tasks'][1]['reads'] = ['source.md#L1']
        self.plan['tasks'][1]['readMode'] = 'focused'
        self.plan['tasks'][3]['reads'] = ['src/api/future.py']
        (self.root / 'source.md').write_text('first version\n', encoding='utf-8')
        args = ('--thread-id', 'host', '--wave', '2', '--limit', '1')
        missing_packet = self.cli('prepare', *args, code=1)
        self.assertIn('packet', missing_packet['sample'][0])
        packet = self.root / 'work/swarm/packet.md'
        packet.parent.mkdir(parents=True, exist_ok=True)
        packet.write_text(plan.packet_template(self.plan), encoding='utf-8')
        page = self.cli('prepare', *args)
        directory = Path(page['directory'])
        first = page['ready'][0]
        self.assertEqual((page['nextOffset'], page['tasksInWave'], first['task'], first['owner']), (1, 2, 'a', '/root/alice'))
        self.assertNotIn(detail, json.dumps(page, ensure_ascii=False))
        saved = (directory / first['brief']).read_text(encoding='utf-8')
        self.assertIn(detail, saved)
        self.assertIn('--expect-sources', saved)
        manifest = next(directory.glob('sources-*.json'))
        previous = manifest.read_bytes()
        self.assertEqual(json.loads(previous)['task'], 'a')
        self.assertEqual(json.loads((directory / page['gate']).read_bytes()), self.cli())
        roster = self.cli('members', '--thread-id', 'host')['membersFile']
        self.assertEqual(json.loads((directory / page['members']).read_bytes()), roster)
        (self.root / 'source.md').write_text('newer version\n', encoding='utf-8')
        refreshed = self.cli('prepare', *args)
        self.assertNotEqual(refreshed['ready'][0]['brief'], first['brief'])
        self.assertEqual(manifest.read_bytes(), previous)
        end = self.cli('prepare', *args, '--offset', '1')
        self.assertEqual(([task['task'] for task in end['ready']], end['nextOffset']), (['b'], None))
        missing = self.cli('prepare', '--thread-id', 'host', '--wave', '3', code=1)
        self.assertIn('future.py', json.loads(Path(missing['evidence']).read_bytes())['errors'][0])

    def test_final_report_gate_checks_custom_and_default_report_files(self):
        self.plan['tasks'][0]['report'] = 'custom.md'
        (self.root / 'state.json').write_text('{"members":[]}')
        args = ('--state', 'state.json', '--require-reports')
        self.assertEqual(len(self.cli('verify', *args, code=1)['problems']), 4)
        key = plan.run_key(self.plan, self.root / 'plan.json', self.root)
        for task in self.plan['tasks']:
            report = self.root / plan.report_name(task, key)
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text('observations')
        self.assertTrue(self.cli('verify', *args)['ok'])
        (self.root / 'custom.md').write_text('')
        self.assertEqual(len(self.cli('verify', *args, code=1)['problems']), 1)

    def test_portable_plan_prepares_review_after_upstream_reports_exist(self):
        (self.root / 'work/swarm').mkdir(parents=True)
        (self.root / 'work/swarm/packet.md').write_text('background')
        writer, reviewer = self.plan['tasks'][1], self.plan['tasks'][3]
        writer['reads'] = ['AGENTS.md']
        self.assertIn('reads path does not exist', ' '.join(self.cli(code=1)['errors']))
        writer['reads'] = []
        writer['report'] = 'evidence/implementation.md'
        reviewer['reads'] = [writer['report']]
        reviewer['fork'] = 'coordinator'
        self.assertIn('omit fork', ' '.join(self.cli('check', '--clean-review', code=1)['errors']))
        reviewer.pop('fork')
        self.assertTrue(self.cli('check', '--clean-review')['ok'])
        args = ('--thread-id', 'host', '--wave', '3', '--clean-review')
        self.assertFalse(self.cli('prepare', *args, code=1)['ok'])
        (self.root / 'evidence').mkdir()
        (self.root / writer['report']).write_text('tested')
        self.assertTrue(self.cli('prepare', *args)['ok'])

    def test_coordinator_receipts_bound_failure_and_verify_output_at_the_producer(self):
        state = self.root / 'state.json'
        state.write_text(json.dumps({'members': [{'id': f'unplanned-{i}'} for i in range(100)]}), encoding='utf-8')
        full = self.cli('verify', '--state', 'state.json', code=1)
        receipt = self.cli('verify', '--state', 'state.json', '--receipt', code=1)
        self.assertEqual((receipt['problems'], len(receipt['sample'])), (100, 2))
        self.assertEqual(json.loads(Path(receipt['evidence']).read_bytes()), full)
        self.assertNotIn('unplanned-99', str(receipt))
        self.plan['tasks'] = [dict(self.plan['tasks'][0], id=f'missing-{i}', acceptance=[]) for i in range(100)]
        check = self.cli(code=1)
        failed = self.cli('prepare', '--thread-id', 'host', code=1)
        self.assertEqual((failed['errors'], len(failed['sample'])), (100, 2))
        self.assertEqual(json.loads(Path(failed['evidence']).read_bytes()), check)

    def test_large_identity_task_and_profile_are_routed_losslessly_outside_stdout(self):
        import hashlib
        self.plan['packet'] = 'packet.md'
        (self.root / 'packet.md').write_text('## 共同背景\n成员约定', encoding='utf-8')
        profile = '档' * 62
        profiles = self.root / '.zcode/agents'
        profiles.mkdir(parents=True)
        (profiles / (profile + '.md')).write_text('test profile', encoding='utf-8')
        tasks = [dict(self.plan['tasks'][0], id=f't{i}', owner='/root/' + 'segment/' * 3000 + str(i),
                      report=f'proof/{i}.md', profile=profile) for i in range(8)]
        tasks[0]['id'] += 'x' * 24000
        self.plan['tasks'] = tasks
        result = self.cli('prepare', '--thread-id', 'host', '--limit', '8')
        self.assertLess(len(json.dumps(result, ensure_ascii=False).encode('utf-8')), 4000)
        directory = Path(result['directory'])
        for task, item in zip(tasks, result['ready']):
            self.assertNotIn('owner', item)
            self.assertNotIn('profile', item)
            route = json.loads((directory / item['routeFile']).read_bytes())
            self.assertEqual((route['task'], route['owner'], route['profile']), (task['id'], task['owner'], profile))
        item = result['ready'][0]
        self.assertNotIn('task', item)
        file = directory / item['routeFile']
        # A host adapter can consume the whole record via stdin without echoing its identity fields.
        with file.open('rb') as source:
            digest = subprocess.check_output([sys.executable, '-c',
                'import hashlib,json,sys; print(hashlib.sha256(json.load(sys.stdin)["owner"].encode()).hexdigest())'],
                stdin=source, cwd=directory, encoding='utf-8').strip()
        self.assertEqual(digest, hashlib.sha256(tasks[0]['owner'].encode()).hexdigest())

        def resolve(people, root='host', code=0):
            state = self.root / 'state.json'
            state.write_text(json.dumps({'runId': root, 'members': people}), encoding='utf-8')
            result = subprocess.run([sys.executable, plan.__file__, 'resolve-route', str(file), '--state', str(state)],
                                    capture_output=True, encoding='utf-8')
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertLess(len(result.stdout.encode()), 500)
            return json.loads(result.stdout)

        actual = {'path': tasks[0]['owner'], 'id': 'native-short'}
        self.assertEqual(resolve([actual])['nativeId'], 'native-short')
        self.assertFalse(resolve([actual], root='other-chat', code=1)['ok'])
        self.assertFalse(resolve([actual, dict(actual, id='second')], code=1)['ok'])
        self.assertFalse(resolve([], code=1)['ok'])
        long_id = 'native' * 2000
        ref = resolve([dict(actual, id=long_id)])['routeFile']
        self.assertEqual(json.loads((directory / ref).read_bytes())['nativeId'], long_id)

    def test_identity_aliases_and_same_named_nested_members(self):
        self.plan['tasks'][3]['owner'] = '/root/alice/'
        self.assertIn('independent', ' '.join(self.cli(code=1)['errors']))
        self.plan['tasks'][1]['owner'] = 'dev/alice'
        self.plan['tasks'][3]['owner'] = '/root/qa/alice'
        config = self.cli('members', '--thread-id', 't')['membersFile']['members']
        self.assertIn('/root/dev/alice', config)
        self.assertIn('/root/qa/alice', config)
        cases = [{'id': 'qa', 'path': '/root/qa/alice', 'name': 'alice', 'stageId': 'verify'},
                 {'id': 'dev', 'path': '/root/dev/alice', 'name': 'alice', 'stageId': 'build'}]
        state_path = self.root / 'state.json'
        state_path.write_text(json.dumps({'members': cases}), encoding='utf-8')
        self.assertTrue(self.cli('verify', '--state', 'state.json')['ok'])
        state_path.write_text(json.dumps({'members': [cases[0], dict(cases[0], id='qa2')]}), encoding='utf-8')
        self.assertIn('multiple real members', ' '.join(self.cli('verify', '--state', 'state.json', code=1)['problems']))

    def test_native_id_is_exact_and_aliases_cannot_hide_self_review(self):
        self.plan['tasks'][1]['owner'] = 'native-a'
        state_path = self.root / 'state.json'
        actual = {'id': 'native-a', 'path': '/root/api', 'stageId': 'build'}
        state_path.write_text(json.dumps({'members': [actual]}), encoding='utf-8')
        self.assertTrue(self.cli('verify', '--state', 'state.json')['ok'])
        self.plan['tasks'][3]['owner'] = '/root/api'
        result = self.cli('verify', '--state', 'state.json', code=1)
        self.assertIn('not independent of a', ' '.join(result['problems']))
        other = dict(actual, id='other', path='/root/native-a')
        state_path.write_text(json.dumps({'members': [actual, other]}), encoding='utf-8')
        result = self.cli('verify', '--state', 'state.json', code=1)
        self.assertIn('multiple real members match owner native-a', ' '.join(result['problems']))

    def test_member_reused_across_stages_is_checked_against_its_current_assignment(self):
        self.plan['tasks'][0]['owner'] = 'host-id'
        self.plan['tasks'][1]['owner'] = '/root/lead/api'
        member = {'id': 'host-id', 'path': '/root/lead/api'}
        state = self.root / 'live.json'

        def check(stage, code=0, **fields):
            state.write_text(json.dumps({'members': [dict(member, stageId=stage, **fields)]}), encoding='utf-8')
            return self.cli('verify', '--state', 'live.json', code=code)

        self.assertTrue(check('design')['ok'])
        self.assertTrue(check('build')['ok'])
        self.assertEqual(len(check('verify', code=1)['problems']), 1)
        self.assertIn('stage', check('build', code=1, taskId='d')['problems'][0])
        self.assertTrue(check('build', taskId='a')['ok'])

    def test_live_member_annotation_reaches_verify_and_can_be_removed_on_handoff(self):
        import threading
        from urllib.request import urlopen
        import swarm_board

        self.plan['tasks'][0]['owner'] = '/root/alice'
        events = self.root / 'local-events.jsonl'
        events.write_text('{"type":"member","id":"alice","parent":"native-root"}\n', encoding='utf-8')
        board = swarm_board.EventBoard(events, 'native-root', workspace=self.root)
        board.refresh()
        config = self.cli('members', '--thread-id', 'native-root')['membersFile']
        author = config['members']['/root/alice']
        self.assertNotIn('taskId', author)
        server = swarm_board.DashboardServer(('127.0.0.1', 0), board)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_address[1]}'
        try:
            for current, expected_code in ((None, 0), ('d', 1), ('a', 0), (None, 0)):
                author['stageId'] = 'build'
                author.pop('taskId', None)
                if current:
                    author['taskId'] = current
                board.bus.dashboard_members_file.write_text(json.dumps(config), encoding='utf-8')
                board.refresh()
                for query in ('/api/state', '/api/state?brief=1'):
                    with urlopen(base + query, timeout=3) as response:
                        members = json.load(response)['members']
                    self.assertEqual(next(m for m in members if m['id'] == 'alice').get('taskId'), current)
                self.cli('verify', '--state', base, code=expected_code)
            # The root is present in this live snapshot but has no stage in its control room.
            self.plan['tasks'][0]['owner'] = '/root'
            result = self.cli('verify', '--state', base)
            self.assertFalse(any('owner /root has no real member' in note for note in result['notes']))
            self.plan['tasks'][0]['owner'] = 'root'
            result = self.cli('verify', '--state', base)
            self.assertFalse(any('owner root has no real member' in note for note in result['notes']))
            self.plan['tasks'][3]['owner'] = 'native-root'  # Native ID for the very same coordinator.
            result = self.cli('verify', '--state', base, code=1)
            self.assertTrue(any('not independent' in issue for issue in result['problems']))
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_mixed_write_scopes_and_clean_checkout_inputs(self):
        self.plan['tasks'][2]['writes'] = [str(self.root / 'src/api/routes.py')]
        self.assertIn('parallel', ' '.join(self.cli(code=1)['errors']))
        self.plan['tasks'][2]['writes'] = ['src/ui']
        self.plan['tasks'][3]['reads'] = ['src/api/future.py', str(self.root / 'src/ui/future.py')]
        self.cli('brief', '--task', 'a')
        self.plan['tasks'][3]['reads'] = ['unrelated/src/api/future.py']
        self.assertIn('does not exist', ' '.join(self.cli(code=1)['errors']))

    def test_reports_have_unique_write_exceptions(self):
        text = self.cli('brief', '--task', 'a')
        self.assertIn('另可写下列回报文件', text)
        self.plan['tasks'][1]['report'] = 'evidence/shared.md'
        self.plan['tasks'][2]['report'] = str(self.root / 'evidence/shared.md')
        self.assertIn('report paths overlap', ' '.join(self.cli(code=1)['errors']))
        self.plan['tasks'][2]['report'] = 'evidence/b.md'
        self.plan['tasks'][3]['report'] = 'src/api/output.py'
        self.assertIn('overlaps product writes', ' '.join(self.cli(code=1)['errors']))
        self.plan['tasks'][3]['report'] = 'evidence/review.md'
        self.plan['tasks'][3]['reads'] = ['evidence/shared.md']
        self.assertTrue(self.cli()['ok'])

    def test_rw_hazard_workspace_escape_type_checks_subtree_review_and_helper_verify(self):
        # String acceptance or string reads are rejected at gate check.
        bad = good()
        bad['tasks'][1]['acceptance'] = 'single string'
        self.assertTrue(any('acceptance' in e for e in plan.validate(bad, workspace=self.root)[0]))
        bad2 = good()
        bad2['tasks'][0]['reads'] = 'docs/spec.md'
        self.assertTrue(any('reads must be a list' in e for e in plan.validate(bad2, workspace=self.root)[0]))

        # Writes or report escaping workspace are rejected.
        esc = good()
        esc['tasks'][1]['writes'] = ['../outside']
        self.assertTrue(any('escapes workspace' in e for e in plan.validate(esc, workspace=self.root)[0]))
        esc2 = good()
        esc2['tasks'][1]['report'] = '../outside.md'
        self.assertTrue(any('escapes workspace' in e for e in plan.validate(esc2, workspace=self.root)[0]))

        # Parallel read-write and review-write conflicts in inherit mode are rejected, but allowed when isolated.
        rw = good()
        (self.root / 'src/api').mkdir(parents=True)
        (self.root / 'src/api/spec.py').write_text('x = 1\n', encoding='utf-8')
        rw['tasks'][2]['reads'] = ['src/api/spec.py']
        self.assertTrue(any('reads files written by' in e for e in plan.validate(rw, workspace=self.root)[0]))
        rw['tasks'][1]['workspace'] = 'share'
        rw['tasks'][2]['workspace'] = 'share'
        self.assertEqual(plan.validate(rw, workspace=self.root)[0], [])

        # Author subtree cannot review author's task.
        sub = good()
        sub['tasks'][3]['owner'] = '/root/alice/checker'
        self.assertTrue(any('independent' in e for e in plan.validate(sub, workspace=self.root)[0]))

        # Dynamic helper under a planned member is allowed as a note in verify(), and --workspace works cross-dir.
        (self.root / 'plan.json').write_text(json.dumps(good()), encoding='utf-8')
        state = self.root / 'state.json'
        state.write_text(json.dumps({'members': [
            {'id': 'r', 'isRoot': True},
            {'id': 'arch', 'name': 'architect', 'path': '/root/architect', 'stageId': 'design'},
            {'id': 'a1', 'name': 'alice', 'path': '/root/alice', 'stageId': 'build'},
            {'id': 'h1', 'name': 'helper', 'path': '/root/alice/helper', 'parentId': 'a1', 'stageId': 'build'},
            {'id': 'b1', 'name': 'bob', 'path': '/root/bob', 'stageId': 'build'},
            {'id': 'r1', 'name': 'rita', 'path': '/root/rita', 'stageId': 'verify'},
        ]}), encoding='utf-8')
        proc = subprocess.run(
            [sys.executable, plan.__file__, 'verify', str(self.root / 'plan.json'),
             '--workspace', str(self.root), '--state', str(state)],
            cwd=plan.SKILL_DIR, capture_output=True, encoding='utf-8',
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        verified = json.loads(proc.stdout)
        self.assertTrue(any('scoped helper' in n for n in verified['notes']))


if __name__ == '__main__':
    unittest.main()
