"""Release boundaries, version agreement and archive content must remain verifiable."""
import importlib.util
import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('package_release', PROJECT / 'tools/package_release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def _can_symlink():
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        try:
            (Path(folder) / 'l').symlink_to(Path(folder), target_is_directory=True)
            return True
        except (OSError, NotImplementedError):
            return False


CAN_SYMLINK = _can_symlink()


class ReleasePackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'source'
        for name in release.release_file_names(PROJECT):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(PROJECT / name, target)

    def test_complete_deterministic_archive_ignores_local_data(self):
        for name in ('work/private.json', 'outputs/private.txt', 'archive/old.md',
                     'dist/old.zip', 'tests/__pycache__/private.pyc', '.local-config.json',
                     '.git/config', '.env', 'token.txt', '.DS_Store', 'assets/vendor/three/.DS_Store'):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('not distributable')
        a = release.build_release(self.root, Path(self.temp.name) / 'first')
        b = release.build_release(self.root, Path(self.temp.name) / 'second')
        self.assertEqual(a['sha256'], b['sha256'])
        self.assertEqual(a['files'], len(release.release_file_names(self.root)))
        manifest = json.loads(Path(a['archive']).with_suffix('.manifest.json').read_text())
        self.assertEqual(set(manifest['files']), set(release.release_file_names(self.root)))
        self.assertFalse(any(Path(name).name == '.DS_Store' for name in manifest['files']))
        self.assertEqual(manifest['sha256'], a['sha256'])
        self.assertIn('assets/vendor/three/LICENSE', manifest['files'])
        self.assertIn('README.en.md', manifest['files'])
        self.assertIn('README.zh-CN.md', manifest['files'])
        self.assertIn('scripts/swarm_batch.py', manifest['files'])
        self.assertIn('tests/test_swarm_batch.py', manifest['files'])
        self.assertIn('docs/releases/v' + a['version'] + '.md', manifest['files'])

    def test_ferry_scope_matches_source_and_includes_complete_vendor_bundle(self):
        declared = set(release.release_file_names(PROJECT))
        rules = (PROJECT / '.ferryignore').read_text(encoding='utf-8').splitlines()
        self.assertIn('*', rules)
        allowed_files = {line[2:] for line in rules
                         if line.startswith('!/') and not line.endswith('/')}
        self.assertEqual(allowed_files, declared)
        vendor_files = {p.relative_to(PROJECT).as_posix()
                        for p in (PROJECT / 'assets/vendor').rglob('*')
                        if p.is_file() and p.name != '.DS_Store'}
        self.assertTrue(vendor_files)
        self.assertEqual(vendor_files - declared, set())

    def test_source_handoff_name_and_outer_directory(self):
        result = release.build_release(self.root, Path(self.temp.name) / 'source-export', source=True)
        self.assertTrue(result['archive'].endswith('-github-source.zip'))
        manifest = json.loads(Path(result['archive']).with_suffix('.manifest.json').read_text())
        self.assertEqual(manifest['kind'], 'github-source')
        with zipfile.ZipFile(result['archive']) as archive:
            self.assertTrue(all(name.startswith('swarm-factory-' + result['version'] + '/') for name in archive.namelist()))

    @unittest.skipUnless(CAN_SYMLINK, 'creating symlinks needs extra privileges on this OS')
    def test_local_install_replaces_only_owned_link_and_excludes_archived_skills(self):
        base = Path(self.temp.name)
        old = self.root / 'work/archive/SKILL.md'
        old.parent.mkdir(parents=True)
        old.write_text('older copy')
        entry = base / 'agents/skills/swarm'
        entry.parent.mkdir(parents=True)
        entry.symlink_to(self.root, target_is_directory=True)
        store = base / 'managed'
        source_skill = (self.root / 'SKILL.md').read_bytes()
        result = release.install_local(self.root, entry, store)
        self.assertEqual(entry.resolve(), Path(result['snapshot']))
        self.assertEqual(result['skillName'], 'swarm')
        self.assertIn('\nname: "swarm"\n', (entry / 'SKILL.md').read_text(encoding='utf-8'))
        self.assertEqual(list(entry.rglob('SKILL.md')), [entry / 'SKILL.md'])
        self.assertEqual(release.install_local(self.root, entry, store), result)
        self.assertTrue(old.is_file())
        unrelated = entry.parent / 'elsewhere'
        unrelated.mkdir()
        with self.assertRaises(ValueError):
            release.install_local(self.root, unrelated, store)
        custom_entry = base / 'agents/skills/swarm-factory'
        custom_res = release.install_local(self.root, custom_entry, store)
        self.assertEqual(custom_entry.resolve(), Path(custom_res['snapshot']))
        self.assertEqual(custom_res['skillName'], 'swarm-factory')
        self.assertNotEqual(custom_res['snapshot'], result['snapshot'])
        custom_skill_text = (custom_entry / 'SKILL.md').read_text(encoding='utf-8')
        self.assertIn('\nname: "swarm-factory"\n', custom_skill_text)
        self.assertEqual((self.root / 'SKILL.md').read_bytes(), source_skill)
        self.assertEqual(release.install_local(self.root, custom_entry, store), custom_res)
        with self.assertRaises(ValueError):
            release.install_local(self.root, custom_entry, store, skill_name='../bad')
        import subprocess, sys
        help_out = subprocess.check_output(
            [sys.executable, str(PROJECT / 'tools/package_release.py'), '--help'], encoding='utf-8'
        )
        self.assertIn('--skill-name', help_out)

    def test_skill_name_rewrite_preserves_crlf_and_quotes_yaml_scalars(self):
        original = b'---\r\nname: swarm\r\n---\r\nname: example\r\n'
        for alias in ('true', '123'):
            with self.subTest(alias=alias):
                expected = original.replace(b'name: swarm', f'name: "{alias}"'.encode(), 1)
                self.assertEqual(release._rewrite_skill_name(original, alias), expected)

    def test_manifest_entrypoint_routes_public_tools_from_another_workspace(self):
        import subprocess, sys
        entry = json.loads((self.root / 'RELEASE.json').read_text())['entrypoint']
        self.assertIn(f'  entrypoint: {entry}\n', (self.root / 'SKILL.md').read_text())
        for command in ('plan', 'board', 'ctl', 'workspace', 'bus', 'events', 'materials', 'batch'):
            with self.subTest(command=command):
                output = subprocess.check_output([sys.executable, self.root / entry, command, '--help'],
                                                 cwd=self.temp.name, text=True)
                self.assertIn(f'swarm_{command}.py', output)

    def test_owner_can_replace_license_candidate(self):
        candidate = self.root / 'LICENSE.example'
        if candidate.exists():
            candidate.rename(self.root / 'LICENSE')
        _, _, _, payload = release.release_payload(self.root)
        self.assertIn('LICENSE', payload)
        self.assertNotIn('LICENSE.example', payload)

    def test_missing_required_resource_fails_before_publication(self):
        (self.root / 'README.en.md').unlink()
        target = Path(self.temp.name) / 'dist'
        with self.assertRaises((OSError, ValueError)):
            release.build_release(self.root, target)
        self.assertFalse(target.exists())

    def test_each_displayed_version_is_checked(self):
        replacements = {'SKILL.md': ('version: "', 'version: "9'),
                        'assets/board.html': ('application-version" content="', 'application-version" content="9'),
                        'CHANGELOG.md': ('## ' + release.validate_release(self.root)[0], '## 9.9.9')}
        for name, (before, after) in replacements.items():
            path = self.root / name
            original = path.read_text(encoding='utf-8')
            with self.subTest(name=name):
                path.write_text(original.replace(before, after, 1), encoding='utf-8')
                with self.assertRaises(ValueError):
                    release.validate_release(self.root)
                path.write_text(original, encoding='utf-8')
        path = self.root / 'assets/board.html'
        path.write_text(path.read_text(encoding='utf-8').replace('共享协作 · v', '共享协作 · v9', 1), encoding='utf-8')
        with self.assertRaises(ValueError):
            release.validate_release(self.root)

    def test_archive_extra_or_modified_files_are_rejected(self):
        payload = {'VERSION': b'0.0.0\n'}
        path = Path(self.temp.name) / 'test.zip'
        for entries in ({'sample/VERSION': b'9.0.0'},
                        {'sample/VERSION': payload['VERSION'], 'sample/work/private': b'private'}):
            with self.subTest(entries=list(entries)):
                with zipfile.ZipFile(path, 'w') as archive:
                    for name, data in entries.items():
                        archive.writestr(name, data)
                with self.assertRaises(ValueError):
                    release.verify_archive(path, 'sample', payload)

    @unittest.skipUnless(CAN_SYMLINK, 'creating symlinks needs extra privileges on this OS')
    def test_symlinked_release_resource_is_rejected(self):
        path = self.root / 'README.md'
        path.unlink()
        path.symlink_to(PROJECT / 'README.md')
        with self.assertRaises(ValueError):
            release.collect_files(self.root)


if __name__ == '__main__':
    unittest.main()
