#!/usr/bin/env python3
"""Build and verify a source-only release from an explicit file allowlist."""
import argparse
import hashlib
import json
import os
import re
import tempfile
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE_FILES = (
    'PUBLISHING.md', 'LICENSE.example', 'THIRD_PARTY_NOTICES.md',
    'docs/releases/v1.1.0.md', 'docs/releases/v1.2.0.md', 'docs/releases/v1.3.0.md', 'docs/releases/v1.3.1.md', 'docs/releases/v1.4.0.md', 'docs/releases/v1.4.1.md', 'docs/releases/v1.4.2.md', 'docs/releases/v1.4.3.md', 'docs/releases/v1.4.4.md', 'docs/releases/v1.4.5.md', 'docs/releases/v1.4.6.md', 'docs/releases/v1.5.0.md', 'docs/releases/v1.5.1.md', 'docs/releases/v1.5.2.md',
    'docs/releases/v1.5.3.md', 'docs/releases/v1.6.0.md', 'docs/releases/v1.6.1.md',
    'docs/releases/v1.7.0.md', 'docs/releases/v1.7.1.md', 'docs/releases/v1.7.2.md', 'docs/releases/v1.7.3.md', 'docs/releases/v1.7.4.md', 'docs/releases/v1.7.5.md', 'docs/releases/v1.7.6.md', 'docs/releases/v1.7.7.md',
    'docs/releases/v1.7.8.md', 'docs/releases/v1.7.9.md', 'docs/releases/v1.8.0.md', 'docs/releases/v2.0.0.md', 'docs/releases/v2.1.0.md',
    'scripts/swarm_events.py', 'tests/test_events_source.py', 'tests/test_delta_push.py', 'tests/hq-delta.cjs', 'tests/test_zcode_usage.py', 'docs/changelog-archive.md', '.ferryignore',
    'tests/browser-support.cjs', 'tests/hq-browser.cjs', 'tests/hq-employment.cjs',
    'tests/hq-grid.cjs', 'tests/hq-grid-exit.cjs', 'tests/hq-control-route.cjs', 'tests/hq-scene-interaction.cjs',
    'VERSION', 'RELEASE.json', 'README.md', 'README.en.md', 'README.zh-CN.md', 'CHANGELOG.md',
    'tools/codex_handoff.py', 'docs/releases/v2.2.0.md', 'SKILL.md', 'factory.py', '.gitignore', 'tools/package_release.py',
    'agents/openai.yaml', 'assets/board.html', 'assets/company.js',
    'assets/office-layout.js', 'assets/office-styles.js', 'assets/office-props.js', 'assets/office-actor.js', 'assets/vendor/three/three.core.js',
    'assets/vendor/three/three.module.js', 'assets/vendor/three/version.json',
    'assets/vendor/three/LICENSE', 'assets/vendor/three/addons/controls/OrbitControls.js',
    'references/host-wake-bridge.js',
    'scripts/swarm_board.py', 'scripts/swarm_bus.py', 'scripts/swarm_dispatch.py',
    'scripts/swarm_batch.py', 'tests/test_swarm_batch.py', 'tests/test_runtime_recovery.py',
    'docs/images/factory-overview.jpg',
    'tests/test_stage_metadata.py', 'tests/office-layout.mjs', 'tests/test_release_package.py',
    'scripts/swarm_plan.py', 'tests/test_swarm_plan.py',
    'tests/test_docs.py',
    'agents/zcode/swarm-executor.md', 'agents/zcode/swarm-reviewer.md',
    'scripts/swarm_materials.py', 'tests/test_swarm_materials.py',
    'scripts/swarm_workspace.py', 'scripts/swarm_ctl.py',
    'scripts/swarm_core.py',
    'scripts/adapters/__init__.py', 'scripts/adapters/board_base.py',
    'scripts/adapters/codex_source.py', 'scripts/adapters/events_source.py',
    'scripts/adapters/profiles.py', 'scripts/adapters/zcode_usage.py',
    'tests/test_swarm_workspace.py', 'tests/test_swarm_ctl.py', 'tests/test_architecture.py',
)


# Only the GitHub source handoff carries CI and its offline replay corpus.
REPLAY_TRIALS = {
    'receipt': ('42c75344', '6d645c87', '70d5981e'),
    'dispatch': ('1ded28bb', '90c07c99', 'd89544e4'),
    'handoff': ('900ee0ec', 'c992029f', 'd70ade1c'),
    'submission': ('03f01225', '9406aa13', 'ad0427fe'),
    'gate-stress': ('2b7b9bcc', '4f397d40', 'a31a75f1'),
}


def source_check_files():
    yield from ('.github/workflows/check.yml', 'audit/receipt/replay.py',
                'audit/dispatch/verify.py', 'audit/handoff/replay_handoffs.py',
                'audit/submission/verify_publication.py', 'audit/gate-stress/verify_stress.py',
                'audit/recovery/normalize.py', 'audit/recovery/protocol.json', 'audit/gate-stress/protocol.json')
    for stage, trials in REPLAY_TRIALS.items():
        base = f'audit/{stage}/evidence/'
        yield base + 'blind-receipts.json'
        for trial in trials:
            yield base + trial + '.zip'
        if stage == 'receipt':
            continue
        for name in ('blind', 'scores', 'provenance', 'judgments', 'requests'):
            yield base + name + '.json'
        if stage in ('submission', 'gate-stress'):
            yield base + 'submissions.json'
        journals = ['client', 'host']
        if stage == 'gate-stress':
            yield base + 'continuations.json'
            journals += ['checkpoint-observations', 'publication-observations']
        for trial in trials:
            for journal in journals:
                yield f'{base}journals/{trial}.{journal}.jsonl.gz'


def release_file_names(root=ROOT):
    """Accept the owner's chosen LICENSE after replacing the unadopted candidate."""
    names = list(RELEASE_FILES)
    if (Path(root) / 'LICENSE').is_file():
        names[names.index('LICENSE.example')] = 'LICENSE'
    return tuple(names)


def collect_files(root=ROOT, *, source=False):
    """Require every declared resource; never recursively harvest local files."""
    root = Path(root).resolve()
    files = []
    for name in (*release_file_names(root), *(source_check_files() if source else ())):
        path = root / name
        if not path.is_file() or any(p.is_symlink() for p in [path, *path.parents] if p != root.parent):
            raise ValueError(f'Required release file is missing or uses a symlink: {name}')
        if not path.resolve().is_relative_to(root):
            raise ValueError(f'Release file escapes project: {name}')
        files.append(path)
    return sorted(files)


def validate_release(root=ROOT):
    root = Path(root)
    version = (root / 'VERSION').read_text(encoding='utf-8').strip()
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise ValueError('VERSION must contain a semantic version')
    metadata = json.loads((root / 'RELEASE.json').read_text(encoding='utf-8'))
    if metadata.get('name') != 'swarm-factory' or metadata.get('version') != version:
        raise ValueError('RELEASE.json name/version does not match this release')
    if metadata.get('channel') != 'stable':
        raise ValueError('RELEASE.json channel must be stable')
    released = date.fromisoformat(metadata['released'])
    if metadata.get('entrypoint') != 'factory.py' or metadata.get('skill') != 'SKILL.md':
        raise ValueError('RELEASE.json entrypoint/skill does not match release files')
    checks = {
        'SKILL.md': rf'^  version: [\"\']{re.escape(version)}[\"\']$',
        'assets/board.html': rf'<meta name="application-version" content="{re.escape(version)}">',
        'CHANGELOG.md': rf'^## {re.escape(version)} · {released.isoformat()}$',
    }
    for name, pattern in checks.items():
        if not re.search(pattern, (root / name).read_text(encoding='utf-8'), re.MULTILINE):
            raise ValueError(f'Release version/date missing or inconsistent: {name}')
    board = (root / 'assets/board.html').read_text(encoding='utf-8')
    if not re.search(rf'共享协作 · v{re.escape(version)}<', board):
        raise ValueError('Sidebar release version does not match VERSION')
    for name in ('README.md', 'README.en.md'):
        text = (root / name).read_text(encoding='utf-8')
        if not re.search(rf'(?<!\d){re.escape(version)}(?!\d)', text):
            raise ValueError(f'{name} must identify the current release')
        for archive_version in re.findall(r'swarm-factory-(\d+\.\d+\.\d+)\.(?:zip|manifest\.json|sha256)', text):
            if archive_version != version:
                raise ValueError(f'{name} references a different release archive')
    return version, metadata, released


def release_payload(root=ROOT, *, source=False):
    version, metadata, released = validate_release(root)
    payload = {}
    for path in collect_files(root, source=source):
        name = path.relative_to(Path(root).resolve()).as_posix()
        data = path.read_bytes()
        if path.suffix in {'.py', '.js', '.mjs', '.md', '.html', '.json', '.yaml', '.cjs'}:
            # Real local home directories and Codex run IDs must never leak into releases.
            text = data.decode('utf-8')
            if re.search(r'/(?:Users|home)/[A-Za-z0-9_.-]+/', text):
                raise ValueError(f'Machine-specific home path in release: {name}')
            if re.search(r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b', text):
                raise ValueError(f'Private run/chat ID in release: {name}')
        payload[name] = data
    return version, metadata, released, payload


def verify_archive(output, prefix, payload):
    with zipfile.ZipFile(output) as archive:
        expected = {f'{prefix}/{name}' for name in payload}
        actual = archive.namelist()
        if len(actual) != len(set(actual)) or set(actual) != expected:
            raise ValueError('ZIP file list differs from the explicit release scope')
        if archive.testzip() is not None:
            raise ValueError('ZIP integrity check failed')
        for name, data in payload.items():
            if archive.read(f'{prefix}/{name}') != data:
                raise ValueError(f'ZIP content mismatch: {name}')


def build_release(root=ROOT, output_dir=None, source=False):
    root = Path(root).resolve()
    version, metadata, released, payload = release_payload(root, source=source)
    prefix = f'swarm-factory-{version}'
    target = Path(output_dir) if output_dir else root / 'dist'
    target.mkdir(parents=True, exist_ok=True)
    artifact = prefix + ('-github-source' if source else '')
    output = target / f'{artifact}.zip'
    # Complete and validate temporary output before replacing any final artifacts.
    with tempfile.TemporaryDirectory(prefix='.swarm-release-', dir=target) as temporary:
        temp = Path(temporary)
        archive_path = temp / output.name
        with zipfile.ZipFile(archive_path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for name, data in payload.items():
                info = zipfile.ZipInfo(f'{prefix}/{name}', (released.year, released.month, released.day, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (0o100755 if name.endswith('.py') else 0o100644) << 16
                archive.writestr(info, data)
        verify_archive(archive_path, prefix, payload)
        digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
        manifest = {'name': metadata['name'], 'version': version, 'channel': metadata['channel'],
                    'released': metadata['released'], 'kind': 'github-source' if source else 'release', 'sha256': digest,
                    'files': {name: hashlib.sha256(data).hexdigest() for name, data in payload.items()}}
        (temp / f'{artifact}.sha256').write_text(f'{digest}  {output.name}\n', encoding='utf-8')
        (temp / f'{artifact}.manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        for suffix in ('.zip', '.manifest.json', '.sha256'):
            (temp / f'{artifact}{suffix}').replace(target / f'{artifact}{suffix}')
    return {'version': version, 'archive': str(output), 'files': len(payload),
            'bytes': output.stat().st_size, 'sha256': digest}


def _validate_skill_name(skill_name):
    if not isinstance(skill_name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', skill_name):
        raise ValueError('skill-name must match [A-Za-z0-9][A-Za-z0-9_-]{0,63}')
    return skill_name


def _rewrite_skill_name(skill_bytes, skill_name):
    text = skill_bytes.decode('utf-8')
    match = re.match(r'\A---\r?\n(.*?)^---(?:\r?\n|\Z)', text, re.MULTILINE | re.DOTALL)
    if not match:
        raise ValueError('SKILL.md frontmatter is missing')
    updated_body, count = re.subn(
        r'^name:[^\r\n]*',
        'name: ' + json.dumps(skill_name),
        match.group(1),
        count=1,
        flags=re.MULTILINE,
    )
    if count != 1:
        raise ValueError('SKILL.md frontmatter is missing name')
    return (text[:match.start(1)] + updated_body + text[match.end(1):]).encode('utf-8')


def install_local(root, destination, store, skill_name=None, *, codex_profile=None):
    root, destination, store = Path(root).resolve(), Path(destination), Path(store).resolve()
    resolved_name = _validate_skill_name(skill_name if skill_name is not None else destination.name)
    version, _, _, payload = release_payload(root)
    payload['SKILL.md'] = _rewrite_skill_name(payload['SKILL.md'], resolved_name)
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in sorted(payload.items())}
    fingerprint = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    snapshot = store / (version + '-' + fingerprint[:20])
    if destination.is_symlink():
        previous = destination.resolve()
        if previous != root and previous.parent != store:
            raise ValueError('existing skill link belongs to another installation')
    elif destination.exists():
        raise ValueError('existing skill directory belongs to another installation')
    store.mkdir(parents=True, exist_ok=True)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not snapshot.exists():
        with tempfile.TemporaryDirectory(dir=store) as temp:
            staged = Path(temp) / 'skill'
            for name, data in payload.items():
                file = staged / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(data)
                if name.endswith('.py'):
                    file.chmod(0o755)
            try:
                staged.rename(snapshot)
            except OSError:
                if not snapshot.is_dir():
                    raise
    if (release_payload(snapshot)[3] != payload
            or set(snapshot.rglob('SKILL.md')) != {snapshot / 'SKILL.md'}):
        raise ValueError('installed snapshot differs from the checked skill')
    hook_config = {}
    if codex_profile is not None:
        import sys
        sys.path.insert(0, str(ROOT / 'tools'))
        from codex_handoff import register
        hook_config['codexHooks'] = register(snapshot, store, codex_profile)
    # Do not expose a second discoverable skill while preparing the new link.
    with tempfile.TemporaryDirectory(dir=destination.parent.parent) as temp:
        link = Path(temp) / 'entry'
        link.symlink_to(snapshot, target_is_directory=True)
        os.replace(link, destination)
    return {'installed': str(destination), 'snapshot': str(snapshot), 'version': version, 'skillName': resolved_name, **hook_config}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', action='store_true', help='Export a GitHub-ready source handoff without Git history or local data')
    parser.add_argument('--check', action='store_true', help='Validate the complete source scope without publishing files')
    parser.add_argument('--install-local', action='store_true', help='Install a checked single-entry skill snapshot')
    parser.add_argument('--skill-name', default='swarm', help='Target skill directory under ~/.agents/skills and SKILL.md name (e.g. swarm-factory)')
    args = parser.parse_args()
    if args.install_local:
        skill_name = _validate_skill_name(args.skill_name)
        print(json.dumps(install_local(ROOT, Path.home() / '.agents/skills' / skill_name,
                                       Path.home() / '.local/share/swarm-factory/installs',
                                       skill_name=skill_name, codex_profile=Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')), ensure_ascii=False))
    elif args.check:
        version, _, _, payload = release_payload()
        print(json.dumps({'version': version, 'files': len(payload), 'ready': True}))
    else:
        print(json.dumps(build_release(source=args.source), ensure_ascii=False))


if __name__ == '__main__':
    main()
