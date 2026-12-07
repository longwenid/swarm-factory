"""Unified /swarm control plane regression tests."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CTL = ROOT / 'scripts' / 'swarm_ctl.py'
WS_SCRIPT = ROOT / 'scripts' / 'swarm_workspace.py'
BUS_SCRIPT = ROOT / 'scripts' / 'swarm_bus.py'


def git(cwd, *args):
    proc = subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)


class SwarmCtlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ws = Path(self.temp.name) / 'repo'
        self.ws.mkdir()
        git(self.ws, 'init')
        git(self.ws, 'config', 'user.name', 'Test User')
        git(self.ws, 'config', 'user.email', 'test@example.com')
        (self.ws / 'README.md').write_text('init\n', encoding='utf-8')
        git(self.ws, 'add', 'README.md')
        git(self.ws, 'commit', '-m', 'init')

    def ctl(self, *args, run_id='run-1', ok=True):
        proc = subprocess.run(
            [sys.executable, str(CTL), '--workspace', str(self.ws), '--run-id', run_id, '--thread-id', 'root', *args],
            capture_output=True, text=True,
        )
        if ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)
        self.assertNotEqual(proc.returncode, 0)
        return json.loads(proc.stderr)

    def test_title_models_sharded_add_worker_helper_and_post_wake_revive(self):
        self.ctl('title', '--title', 'API Split', '--goal', 'Build and review API')
        models = self.ctl('models', '--suggest', 'fast-model', '--register', 'pro-model', '--default', 'fast-model')
        self.assertEqual(models['models'], ['fast-model'])
        self.assertEqual(set(self.ctl('models', '--all')['models']), {'fast-model', 'pro-model'})

        sharded = self.ctl('add', '--name', 'api', '--brief', 'Build module', '--workspace-mode', 'share',
                           '--tasks', 'routes', 'auth')
        self.assertEqual([m['name'] for m in sharded['added']], ['api-1', 'api-2'])
        self.assertEqual(sharded['added'][0]['model'], 'fast-model')

        # Worker adds a helper inheriting its own isolated workspace.
        helper = self.ctl('add', '--caller', 'api-1', '--name', 'helper-1', '--brief', 'Check types', '--fork', 'api-1')
        self.assertEqual(helper['added'][0]['parent'], 'api-1')
        self.assertEqual(Path(helper['added'][0]['workspacePath']).resolve(),
                         Path(sharded['added'][0]['workspacePath']).resolve())

        self.ctl('set-status', '--name', 'api-1', '--status', 'waiting')
        self.ctl('set-status', '--name', 'api-2', '--status', 'stopped')
        note = self.ws / 'note.txt'
        note.write_text('spec\n', encoding='utf-8')
        posted = self.ctl('post', '--sender', 'coordinator', '--text', 'Check @api-1 and @api-2', '--attach', str(note))
        wakes = {item['name']: item for item in posted['wakeTargets']}
        self.assertEqual(wakes['api-1']['action'], 'wake')
        self.assertFalse(wakes['api-1']['revived'])
        self.assertEqual(wakes['api-2']['action'], 'revive')
        self.assertTrue(wakes['api-2']['revived'])

    def test_model_hotswap_permissions_and_non_cascading_kill_with_land_guard(self):
        self.ctl('models', '--default', 'm1', '--register', 'm2')
        added = self.ctl('add', '--name', 'dev', '--brief', 'Code', '--workspace-mode', 'share')
        dev_path = Path(added['added'][0]['workspacePath'])
        self.ctl('add', '--caller', 'dev', '--name', 'sub', '--brief', 'Assist')
        self.ctl('add', '--name', 'other', '--brief', 'Other')

        # Working member cannot switch model until waiting.
        self.ctl('model', '--caller', 'coordinator', '--name', 'dev', '--to', 'm2', '--reason', 'quota', ok=False)
        self.ctl('set-status', '--name', 'dev', '--status', 'waiting')
        # Unrelated worker cannot switch another worker's model or kill it.
        self.ctl('model', '--caller', 'other', '--name', 'dev', '--to', 'm2', '--reason', 'quota', ok=False)
        self.ctl('kill', '--caller', 'other', '--name', 'dev', ok=False)
        # Worker can switch its own helper when waiting.
        self.ctl('set-status', '--name', 'sub', '--status', 'waiting')
        swapped = self.ctl('model', '--caller', 'dev', '--name', 'sub', '--to', 'm2', '--reason', 'capacity')
        self.assertTrue(swapped['preservedConversation'])

        # Unlanded worktree blocks kill; landing unlocks kill; killing dev leaves helper alive.
        (dev_path / 'feat.py').write_text('x = 1\n', encoding='utf-8')
        git(dev_path, 'add', 'feat.py')
        git(dev_path, 'commit', '-m', 'feat')
        self.ctl('kill', '--caller', 'coordinator', '--name', 'dev', ok=False)
        land = subprocess.run(
            [sys.executable, str(WS_SCRIPT), 'land', '--workspace', str(self.ws), '--run-id', 'run-1', '--member', 'dev'],
            capture_output=True, text=True,
        )
        self.assertEqual(land.returncode, 0, land.stderr)
        killed = self.ctl('kill', '--caller', 'coordinator', '--name', 'dev')
        self.assertEqual(killed['survivingHelpers'], ['sub'])
        # Killed member cannot be revived or mentioned.
        self.ctl('set-status', '--name', 'dev', '--status', 'waiting', ok=False)
        self.ctl('post', '--sender', 'coordinator', '--text', '@dev hello', ok=False)

    def test_monitor_detects_stalled_workers_unlanded_workspaces_and_bus_backlog(self):
        added = self.ctl('add', '--name', 'slow', '--brief', 'Work', '--workspace-mode', 'share')
        (Path(added['added'][0]['workspacePath']) / 'out.txt').write_text('uncommitted\n', encoding='utf-8')
        mon = self.ctl('monitor', '--stall-seconds', '0')
        self.assertTrue(mon['stalled'])
        self.assertEqual(mon['nudgeTarget'], 'slow')
        self.assertIn('slow', mon['unlandedWorkspaces'])

        self.ctl('set-status', '--name', 'slow', '--status', 'waiting')
        mon2 = self.ctl('monitor', '--stall-seconds', '300')
        self.assertTrue(mon2['stalled'])
        self.assertEqual(mon2['nudgeTarget'], 'coordinator')

        # Bus backlog also triggers monitor when no workers are active.
        roster = self.ws / 'roster.json'
        roster.write_text(json.dumps([
            {'id': 'root', 'path': '/root', 'parentId': None},
            {'id': 'slow', 'path': '/root/slow', 'parentId': 'root'},
        ]), encoding='utf-8')
        note = self.ws / 'msg.txt'
        note.write_text('please resume\n', encoding='utf-8')
        post = subprocess.run(
            [sys.executable, str(BUS_SCRIPT), '--workspace', str(self.ws), '--thread-id', 'root',
             '--roster-file', str(roster), 'post', '--sender', 'human', '--text-file', str(note), '--mention', 'slow'],
            capture_output=True, text=True,
        )
        self.assertEqual(post.returncode, 0, post.stderr)
        mon3 = self.ctl('monitor', '--stall-seconds', '300')
        self.assertEqual(mon3['busReady'], 1)

    def test_from_plan_imports_waves_and_reuses_live_members(self):
        plan_path = self.ws / 'work' / 'swarm' / 'plan.json'
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        (self.ws / 'work' / 'swarm' / 'packet.md').write_text('# packet\n', encoding='utf-8')
        plan = {
            'goal': 'Unified Plan Bridge',
            'stages': [{'id': 'build', 'title': '开发'}, {'id': 'verify', 'title': '验收'}],
            'models': {'executor': 'model-dev', 'reviewer': 'model-rev'},
            'tasks': [
                {
                    'id': 'impl',
                    'stage': 'build',
                    'owner': '/root/alice',
                    'role': 'executor',
                    'workspace': 'share',
                    'writes': ['app.py'],
                    'reads': ['README.md'],
                    'acceptance': ['tests pass'],
                    'brief': 'Implement app feature',
                },
                {
                    'id': 'check',
                    'stage': 'verify',
                    'owner': '/root/bob',
                    'role': 'reviewer',
                    'depends_on': ['impl'],
                    'reviews': ['impl'],
                    'reads': ['app.py'],
                    'acceptance': ['no regressions'],
                    'brief': 'Review app feature',
                },
            ],
        }
        plan_path.write_text(json.dumps(plan), encoding='utf-8')

        w1 = self.ctl('from-plan', 'work/swarm/plan.json', '--wave', '1')
        self.assertEqual(w1['totalWaves'], 2)
        self.assertEqual([a['name'] for a in w1['added']], ['alice'])
        self.assertEqual(w1['added'][0]['model'], 'model-dev')
        self.assertEqual(w1['added'][0]['workspaceMode'], 'share')
        self.assertEqual(w1['added'][0]['role'], 'worker')

        w2 = self.ctl('from-plan', 'work/swarm/plan.json', '--wave', '2')
        self.assertEqual([a['name'] for a in w2['added']], ['bob'])
        self.assertEqual(w2['added'][0]['model'], 'model-rev')
        self.assertEqual(w2['added'][0]['workspaceMode'], 'inherit')
        self.assertEqual(w2['added'][0]['role'], 'verifier')

        # Re-importing wave 1 reuses existing alice instead of failing.
        self.ctl('set-status', '--name', 'alice', '--status', 'waiting')
        w1_again = self.ctl('from-plan', 'work/swarm/plan.json', '--wave', '1')
        self.assertEqual(w1_again['added'], [])
        self.assertEqual([r['name'] for r in w1_again['reused']], ['alice'])

        # A clean plan cannot silently reuse an already forked or differently tasked host identity.
        self.ctl('add', '--name', 'priorreview', '--role', 'verifier', '--fork', 'coordinator', '--brief', 'Review')
        for owner in ('priorreview', 'newworker'):
            if owner == 'newworker':
                self.ctl('add', '--name', owner, '--brief', 'Implementation')
            plan['tasks'][1]['owner'] = '/root/' + owner
            plan_path.write_text(json.dumps(plan), encoding='utf-8')
            self.ctl('from-plan', 'work/swarm/plan.json', '--wave', '2', '--clean-review', ok=False)
        plan['tasks'][1]['owner'] = '/root/bob'

        self.ctl('add', '--name', 'observer', '--role', 'monitor', '--fork', 'alice', '--brief', 'Observe')
        self.ctl('add', '--name', 'indirect', '--role', 'verifier', '--fork', 'observer', '--brief', 'Review', ok=False)
        plan['tasks'][1]['fork'] = 'alice'
        plan_path.write_text(json.dumps(plan), encoding='utf-8')
        self.ctl('from-plan', 'work/swarm/plan.json', '--wave', '2', ok=False)

        # Verifier cannot fork from an author worker session.
        self.ctl('add', '--name', 'bad_rev', '--role', 'verifier', '--fork', 'alice', '--brief', 'Try fork', ok=False)


if __name__ == '__main__':
    unittest.main()
