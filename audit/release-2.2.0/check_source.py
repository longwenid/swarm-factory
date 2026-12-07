"""Run the shipped CI commands and optional browser suite from an extracted release."""
from functools import partial
from hashlib import sha256
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import re
import shlex
import subprocess
import sys
import tempfile
import threading
from zipfile import ZipFile


class QuietFiles(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def verify(archive, evidence):
    with tempfile.TemporaryDirectory(prefix='source-check-') as tmp:
        with ZipFile(archive) as bundle:
            bundle.extractall(tmp)
            assert bundle.testzip() is None
        root, = Path(tmp).resolve().iterdir()
        checksum = sha256(archive.read_bytes()).hexdigest()
        manifest = json.loads(archive.with_suffix('.manifest.json').read_bytes())
        assert manifest['sha256'] == checksum and manifest['files'] == {
            f.relative_to(root).as_posix(): sha256(f.read_bytes()).hexdigest()
            for f in root.rglob('*') if f.is_file()}
        node = os.environ.get('NODE_BINARY', 'node')
        env = os.environ.copy()
        rows = []
        def run(argv):
            cmd = [{'python': sys.executable, 'node': node}.get(argv[0], argv[0]), *argv[1:]]
            proc = subprocess.run(cmd, cwd=root, env=env, text=True, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=300)
            log = proc.stdout.replace(str(root), '<source>').replace(str(Path.home()), '<home>')
            rows.append({'command': shlex.join(argv), 'exit': proc.returncode, 'output': log.strip()})
            print(shlex.join(argv), proc.returncode, flush=True)
            if proc.returncode:
                raise RuntimeError(log)
        # Fail if the shipped workflow gains an unhandled step.
        workflow = (root / '.github/workflows/check.yml').read_text()
        cmds = re.findall(r'^\s*(?:- )?run: (.+)$', workflow, re.MULTILINE)
        assert cmds.pop(0) == '|' and len(cmds) == workflow.count('working-directory: ${{ steps.source.outputs.root }}')
        for cmd in cmds:
            run(shlex.split(cmd))
        for flag in ('--check', '--source', ''):
            run(['python', 'tools/package_release.py'] + ([flag] if flag else []))
        assert sha256((root/'dist'/archive.name).read_bytes()).hexdigest() == checksum
        release, = [f for f in (root/'dist').glob('*.zip') if f.name != archive.name]
        with ThreadingHTTPServer(('127.0.0.1', 0), partial(QuietFiles, directory=str(root))) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            env['SWARM_BASE_URL'] = f'http://127.0.0.1:{server.server_port}/'
            try:
                for script in sorted((root/'tests').glob('hq-*.cjs')):
                    run(['node', str(script.relative_to(root))])
            finally:
                server.shutdown()
        data = {'source_zip':archive.name, 'source_sha256':checksum, 'source_files':len(manifest['files']),
                'release_zip':release.name, 'release_sha256':sha256(release.read_bytes()).hexdigest(),
                'reproduced_source_zip':True, 'python':platform.python_version(),
                'node':subprocess.check_output([node,'--version'], text=True).strip(), 'os':platform.system(),
                'checks':rows}
        evidence.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n')


if __name__ == '__main__':
    verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
