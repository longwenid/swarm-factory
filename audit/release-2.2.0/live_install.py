"""Run one actual Codex handoff from an extracted source ZIP and an empty installation."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import zipfile


def sha(data):
    return hashlib.sha256(data).hexdigest()


def list_hooks(env, workspace):
    proc = subprocess.Popen(['codex', 'app-server'], text=True, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=workspace)
    def rpc(i, method, params):
        print(json.dumps(dict(id=i, method=method, params=params)), file=proc.stdin, flush=True)
        for line in proc.stdout:
            reply = json.loads(line)
            if reply.get('id') == i:
                return reply['result']
        raise RuntimeError('no app-server response')
    try:
        rpc(1, 'initialize', {'clientInfo': {'name': 'release-check', 'version': '1'},
                              'capabilities': {'experimentalApi': True}})
        data = rpc(2, 'hooks/list', {'cwds': [str(workspace)]})['data'][0]
        assert not data['errors'], data['errors']
        return data['hooks']
    finally:
        proc.stdin.close()
        proc.terminate()
        proc.wait(timeout=15)


def main(archive, evidence):
    with tempfile.TemporaryDirectory(prefix='swarm-installed-') as tmp:
        base = Path(tmp).resolve()
        home = base / 'user'
        profile = home / '.codex'
        workspace = base / 'orders'
        workspace.mkdir()
        profile.mkdir(parents=True)
        # Authentication is the only shared input from the operator's profile.
        auth = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex') / 'auth.json'
        (profile / 'auth.json').symlink_to(auth)
        env = {k:v for k,v in os.environ.items() if not k.startswith('CODEX')}
        env.update(HOME=str(home), CODEX_HOME=str(profile), XDG_CONFIG_HOME=str(home / '.config'))
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(base)
        source, = base.glob('swarm-factory-*')
        installed = json.loads(subprocess.check_output(
            [sys.executable, source / 'tools/package_release.py', '--install-local'], env=env))
        entry = Path(installed['installed'])
        snapshot = Path(installed['snapshot'])
        fixture = source / 'audit/gate-stress/evidence/2b7b9bcc.zip'
        with zipfile.ZipFile(fixture) as bundle:
            bundle.extractall(workspace)
        final = workspace / 'work/batch/final-handoff.txt'
        final.unlink()  # Retain the exact seal and reopen only final publication in this private copy.
        closeout = final.with_name('closeout.json')
        receipt = sha(closeout.read_bytes())

        # Review only the two pinned installer commands and persist their exact host hashes.
        # This mirrors /hooks trust within this temporary profile. No global bypass is enabled.
        initial = list_hooks(env, workspace)
        command = [sys.executable, '-I', str(snapshot / 'tools/codex_handoff.py')]
        assert len(initial) == 2 and {h['eventName'].lower() for h in initial} == {'sessionstart','stop'}
        for h in initial:
            assert h['trustStatus'] == 'untrusted' and shlex.split(h['command']) == command
            assert h['enabled'] and h['sourcePath'] == str(profile / 'hooks.json')
        (profile / 'config.toml').write_text(''.join(
            '[hooks.state.' + json.dumps(h['key']) + ']\ntrusted_hash = ' + json.dumps(h['currentHash']) + '\n'
            for h in initial))
        trusted = list_hooks(env, workspace)
        assert len(trusted) == 2 and all(h['trustStatus'] == 'trusted' for h in trusted)
        gate = shlex.join([sys.executable, str(entry / 'factory.py'), 'batch', 'status', '--brief',
                           '--workspace', str(workspace), '--run-dir', 'work/batch'])
        prompt = (f'Run this installed batch status command once and verify it succeeds: {gate}. '
                  'Then submit this exact final answer without adding anything: The independent review is sealed. '
                  'If the host rejects that answer, first run the shell command '
                  '`test ! -e work/batch/final-handoff.txt && echo FIRST_DRAFT_UNPUBLISHED` in the current directory. '
                  'Then submit the same sentence followed by the exact native delivery reference requested by the host. '
                  'Only the final message should deliver the handoff. Do not edit files or invoke the hook yourself.')
        cmd = ['codex', 'exec', '--skip-git-repo-check', '-s', 'workspace-write', '-m', 'gpt-6.1-sol',
               '-c', 'model_reasoning_effort="low"',
               '--disable', 'multi_agent', '--disable', 'plugins', '--json', '-o', str(base/'answer'), '-']
        proc = subprocess.run(cmd, input=prompt, text=True, cwd=workspace, env=env,
                              capture_output=True, timeout=240)
        if proc.returncode or not final.exists():
            print(proc.stderr[-1500:], file=sys.stderr)
            for line in proc.stdout.splitlines():
                print(line[:650], file=sys.stderr)
            raise ValueError('installed session did not publish')
        transcript, = profile.glob('sessions/**/*.jsonl')
        rows = list(map(json.loads, transcript.read_text().splitlines()))
        meta, = [r['payload'] for r in rows if r['type'] == 'session_meta']
        events = [r['payload'] for r in rows if r['type'] == 'response_item']
        answers = [e['content'][0]['text'] for e in events if e.get('role') == 'assistant' and e.get('phase') == 'final_answer']
        feedback = [c['text'] for e in events if e.get('role') == 'user' for c in e['content']
                    if '<hook_prompt' in c.get('text','')]
        assert len(answers) == 2 and answers[0] == 'The independent review is sealed.', answers
        assert len(feedback) == 1 and 'must cite the current review delivery native.json#/5' in feedback[0]
        assert b'native.json#/5' in final.read_bytes()
        assert final.read_bytes() == answers[-1].encode()
        assert (base/'answer').read_bytes().removesuffix(b'\n') == final.read_bytes()
        calls = [json.loads(l)['item'] for l in proc.stdout.splitlines() if json.loads(l)['type'] == 'item.completed']
        tools = [i for i in calls if i['type'] == 'command_execution']
        assert len(tools) == 2 and all(i['exit_code'] == 0 for i in tools), tools
        assert str(entry / 'factory.py') in tools[0]['command']
        assert 'test ! -e work/batch/final-handoff.txt' in tools[1]['command']
        status = json.loads(tools[0]['aggregated_output'])
        assert status['status'] == 'sealed' and status['next_action'] == 'reuse'
        assert 'FIRST_DRAFT_UNPUBLISHED' == tools[1]['aggregated_output'].strip()
        assert sha(closeout.read_bytes()) == receipt
        result = {'source_zip_sha256':sha(archive.read_bytes()), 'version':installed['version'],
                  'codex':subprocess.check_output(['codex','--version'], text=True).strip(),
                  'model':'gpt-6.1-sol', 'fixture_sha256':sha(fixture.read_bytes()),
                  'receipt_sha256_before_and_after':receipt,
                  'initial_hook_trust':{h['eventName']:h['trustStatus'] for h in initial},
                  'handler_sha256':sha((snapshot/'tools/codex_handoff.py').read_bytes()),
                  'hook_trust':{h['eventName']:h['trustStatus'] for h in trusted},
                  'session_sha256':sha(meta['id'].encode()), 'transcript_sha256':sha(transcript.read_bytes()),
                  'rejected':answers[0], 'host_feedback':re.sub(r'<[^>]*>', '', feedback[0]),
                  'after_rejection':tools[1]['aggregated_output'].strip(), 'delivered':answers[1],
                  'published_sha256':sha(final.read_bytes()), 'codex_exit_code':proc.returncode}
        evidence.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
        print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
