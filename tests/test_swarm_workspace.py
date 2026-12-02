"""Isolated workspace (inherit / share / branch) and land-before-kill regression tests."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'swarm_workspace.py'


def git(cwd, *args):
    proc = subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise AssertionError(f'git {" ".join(args)} failed: {proc.stderr}')
    return proc.stdout.strip()


def init_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    git(path, 'init')
    git(path, 'config', 'user.name', 'Test User')
    git(path, 'config', 'user.email', 'test@example.com')
    (path / 'app.txt').write_text('base\n', encoding='utf-8')
    git(path, 'add', 'app.txt')
    git(path, 'commit', '-m', 'init')


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / 'repo'
        init_repo(self.repo)

    def cli(self, *args, ok=True):
        proc = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)
        if ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)
        self.assertNotEqual(proc.returncode, 0)
        return json.loads(proc.stderr)

    def test_inherit_share_and_branch_isolation_and_land_before_kill(self):
        inh = self.cli('create', '--workspace', str(self.repo), '--run-id', 'r1', '--member', 'reader', '--mode', 'inherit')
        self.assertEqual(Path(inh['path']).resolve(), self.repo.resolve())

        sh = self.cli('create', '--workspace', str(self.repo), '--run-id', 'r1', '--member', 'dev-a', '--mode', 'share')
        br = self.cli('create', '--workspace', str(self.repo), '--run-id', 'r1', '--member', 'dev-b', '--mode', 'branch')
        sh_path, br_path = Path(sh['path']), Path(br['path'])
        self.assertTrue(sh_path.is_dir())
        self.assertTrue(br_path.is_dir())

        (sh_path / 'a.txt').write_text('from a\n', encoding='utf-8')
        # Dirty worktree blocks cleanup until committed and landed.
        blocked = self.cli('cleanup', '--workspace', str(self.repo), '--run-id', 'r1', '--member', 'dev-a', ok=False)
        self.assertIn('unlanded', blocked['error'])
        # Dirty worktree also blocks landing so uncommitted edits are never lost.
        dirty_land = self.cli('land', '--workspace', str(self.repo), '--run-id', 'r1', '--member', 'dev-a', ok=False)
        self.assertIn('uncommitted', dirty_land['error'])

        git(sh_path, 'add', 'a.txt')
        git(sh_path, 'commit', '-m', 'add a')
        # Committed but unmerged branch still blocks cleanup.
        blocked2 = self.cli('cleanup', '--workspace', str(self.repo), '--run-id', 'r1', '--member', 'dev-a', ok=False)
        self.assertIn('unlanded', blocked2['error'])

        landed_a = self.cli('land', '--workspace', str(self.repo), '--run-id', 'r1', '--member', 'dev-a')
        self.assertTrue(landed_a['landed'] and landed_a['changed'])
        self.assertEqual((self.repo / 'a.txt').read_text(encoding='utf-8'), 'from a\n')
        self.cli('cleanup', '--workspace', str(self.repo), '--run-id', 'r1', '--member', 'dev-a')
        self.assertFalse(sh_path.exists())

        (br_path / 'b.txt').write_text('from b\n', encoding='utf-8')
        git(br_path, 'add', 'b.txt')
        git(br_path, 'commit', '-m', 'add b')
        landed_b = self.cli('land', '--workspace', str(self.repo), '--run-id', 'r1', '--member', 'dev-b')
        self.assertTrue(landed_b['landed'])
        self.assertEqual((self.repo / 'b.txt').read_text(encoding='utf-8'), 'from b\n')
        self.cli('cleanup', '--workspace', str(self.repo), '--run-id', 'r1', '--member', 'dev-b')
        self.assertFalse(br_path.exists())

    def test_land_conflict_aborts_cleanly_and_invalid_member_names_are_rejected(self):
        for bad in ('all', 'coordinator', 'coordinator-1', 'BadUpper', 'a' * 25):
            with self.subTest(bad=bad):
                res = self.cli('create', '--workspace', str(self.repo), '--run-id', 'r2', '--member', bad, ok=False)
                self.assertFalse(res['ok'])

        w1 = self.cli('create', '--workspace', str(self.repo), '--run-id', 'r2', '--member', 'w1', '--mode', 'share')
        w2 = self.cli('create', '--workspace', str(self.repo), '--run-id', 'r2', '--member', 'w2', '--mode', 'share')
        (Path(w1['path']) / 'app.txt').write_text('one\n', encoding='utf-8')
        git(w1['path'], 'add', 'app.txt')
        git(w1['path'], 'commit', '-m', 'one')
        (Path(w2['path']) / 'app.txt').write_text('two\n', encoding='utf-8')
        git(w2['path'], 'add', 'app.txt')
        git(w2['path'], 'commit', '-m', 'two')

        self.cli('land', '--workspace', str(self.repo), '--run-id', 'r2', '--member', 'w1')
        conflict = self.cli('land', '--workspace', str(self.repo), '--run-id', 'r2', '--member', 'w2', ok=False)
        self.assertIn('conflicts', conflict['error'])
        self.assertEqual((self.repo / 'app.txt').read_text(encoding='utf-8'), 'one\n')
        self.assertEqual(git(self.repo, 'status', '--porcelain', '--untracked-files=no'), '')


if __name__ == '__main__':
    unittest.main()
