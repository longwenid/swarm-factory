"""Replay the registered trial schedule from the recorded baseline and common gate patch."""
import concurrent.futures
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys
import tarfile
import tempfile
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SPEC = json.loads((HERE / 'protocol.json').read_text())
DOMAIN = {'references/plan-schema.md', 'references/task-planning.md'}
COMMON = ('Use the repository list/read tools to inspect any sources you need. Only use those '
          'tools; return your final artifact as plain JSON. The working copy is read-only.')


def git(folder, *args):
    return subprocess.check_output(['git', '-C', folder, *args], text=True).strip()


def snapshot(folder, condition, registry):
    folder.mkdir()
    archive = subprocess.check_output(['git', '-C', ROOT, 'archive', SPEC['baseline']])
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        bundle.extractall(folder)
    subprocess.run(['git', 'apply', str(registry / 'gates.patch')], cwd=folder, check=True)
    ci = folder / '.github/workflows/check.yml'
    ci.parent.mkdir(parents=True)
    shutil.copy(registry / 'check.yml', ci)
    prose = [*folder.rglob('*.md'), folder / 'agents/openai.yaml']
    if condition != 'A':
        for path in prose:
            if condition != 'B' or path.relative_to(folder).as_posix() not in DOMAIN:
                path.unlink()
        if condition != 'D':
            (folder / 'AGENTS.md').write_text(SPEC['minimal_root'] + '\n')
    git(folder, 'init', '-q')
    git(folder, 'add', '-f', '.')
    git(folder, '-c', 'user.name=Study', '-c', 'user.email=study@localhost',
        'commit', '-qm', 'Snapshot')
    assert not git(folder, 'status', '--porcelain')
    return git(folder, 'rev-parse', 'HEAD')


def model(folder, out, model_id, prompt, instructions='', source=None, *, base_text=None, broker=None, timeout=420, stop_command=None):
    # Neither host skills nor cached conversations are copied to the temporary profile.
    with tempfile.TemporaryDirectory() as private:
        home = Path(private)
        profile = home / '.codex'
        profile.mkdir()
        auth = Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')) / 'auth.json'
        (profile / 'auth.json').symlink_to(auth)
        env = {k: v for k, v in os.environ.items() if not k.startswith('CODEX')}
        env.update(HOME=str(home), CODEX_HOME=str(profile), XDG_CONFIG_HOME=str(home / '.config'))
        base = home / 'instructions'
        base.write_text(base_text or (COMMON if source else 'Score only the supplied artifacts against the given criteria.'))
        cmd = ['codex', 'exec', '--ignore-user-config', '--ignore-rules', '--skip-git-repo-check',
               '-m', model_id, '-s', 'read-only', '--json', '-c', 'model_reasoning_effort="low"',
               '-c', 'model_instructions_file=' + json.dumps(str(base)),
               '-c', 'developer_instructions=' + json.dumps(instructions if source or base_text else 'Use the supplied rubric.'),
               '-c', 'project_doc_max_bytes=0', '--disable', 'shell_tool',
               '--disable', 'multi_agent', '--disable', 'plugins', '--enable', 'skip_host_skill_discovery',
               '--disable', 'skill_search', '-c', 'web_search="disabled"']
        bundled = ('imagegen', 'openai-docs', 'skill-creator', 'skill-installer')
        disabled = ['{path=' + json.dumps(str(profile.resolve() / 'skills/.system' / name / 'SKILL.md'))
                    + ',enabled=false}' for name in bundled]
        cmd += ['-c', 'skills.config=[' + ','.join(disabled) + ']']
        if stop_command:
            # Only the audited command in this empty profile and clean snapshot may run.
            assert source and not (folder/'.codex').exists()
            handler = {'type': 'command', 'command': shlex.join(stop_command)}
            (profile/'hooks.json').write_text(json.dumps({'hooks': {'Stop': [{'hooks': [handler]}]}}))
            cmd.remove('--ignore-user-config')
            cmd += ['--dangerously-bypass-hook-trust']
        if source:
            if broker:
                cmd += ['-c', 'mcp_servers.repository.tool_timeout_sec=240']
            cmd += ['-c', 'mcp_servers.repository.default_tools_approval_mode="approve"',
                    '-c', 'mcp_servers.repository.command=' + json.dumps(sys.executable),
                    '-c', 'mcp_servers.repository.args=' + json.dumps(
                        broker or [str(HERE / 'reader.py'), str(source), str(out / 'reads.jsonl')])]
        with (out / 'events.jsonl').open('w') as stdout, (out / 'stderr.log').open('w') as stderr:
            result = subprocess.run(cmd + ['-o', str(out / 'answer.txt'), '-'], cwd=folder,
                                    input=prompt, env=env, text=True, stdout=stdout, stderr=stderr, timeout=timeout)
        for roll in profile.glob('sessions/**/*.jsonl'):
            shutil.copy(roll, out / 'transcript.jsonl')
        return result.returncode


def trial(condition, batch, registry):
    out = batch / uuid.uuid4().hex[:12]
    out.mkdir()
    repo = out / 'repository'
    sha = snapshot(repo, condition, registry)
    root = repo / ('SKILL.md' if condition == 'A' else 'AGENTS.md')
    injection = root.read_bytes() if root.exists() else b''
    (out / 'assignment.json').write_text(json.dumps({'condition': condition, 'commit': sha,
        'injected': root.name if injection else None, 'root_sha256': hashlib.sha256(injection).hexdigest()}))
    code = model(repo, out, SPEC['worker'], SPEC['task'], injection.decode(), repo)
    print(out.name, 'exit', code, flush=True)


if __name__ == '__main__':
    batch = Path(sys.argv[1]).resolve()
    batch.mkdir(parents=True, exist_ok=False)
    registry = Path(sys.argv[2]).resolve()
    if (registry / 'protocol.json').read_bytes() != (HERE / 'protocol.json').read_bytes():
        raise SystemExit('registered protocol differs')
    schedule = sys.argv[3:] or SPEC['schedule']
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda cond: trial(cond, batch, registry), schedule))
