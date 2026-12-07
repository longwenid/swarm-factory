"""Read-only MCP server exposing exactly the files in a trial's clean source snapshot."""
import json
import subprocess
import sys
from pathlib import Path

root = Path(sys.argv[1])
log = Path(sys.argv[2])
files = set(subprocess.check_output(['git', '-C', root, 'ls-files'], text=True).splitlines())
tools = [
    {'name': 'files', 'description': 'List available repository files.',
     'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'read', 'description': 'Read a tracked UTF-8 file; optional inclusive line range.',
     'inputSchema': {'type': 'object', 'properties': {'path': {'type': 'string'},
                     'start': {'type': 'integer'}, 'end': {'type': 'integer'}}, 'required': ['path']}}
]

for tool in tools:
    tool["annotations"] = {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}


def dispatch(method, params):
    if method == 'initialize':
        return {'protocolVersion': params['protocolVersion'], 'capabilities': {'tools': {}},
                'serverInfo': {'name': 'repository', 'version': '1'}}
    if method == 'tools/list':
        return {'tools': tools}
    if method != 'tools/call':
        return {}
    args = params.get('arguments', {})
    name = params['name']
    error = False
    if name == 'files':
        result = '\n'.join(sorted(files))
    elif name == 'read' and args.get('path') in files:
        lines = (root / args['path']).read_text(errors='replace').splitlines()
        first = max(1, args.get('start', 1))
        last = min(len(lines), args.get('end', first + 199), first + 399)
        result = '\n'.join(lines[first - 1:last])
        args = dict(args, start=first, end=last)
    else:
        result, error = 'Unknown resource', True
    with log.open('a') as stream:
        print(json.dumps({'tool': name, 'args': args, 'error': error}), file=stream)
    return {'content': [{'type': 'text', 'text': result}], 'isError': error}


for line in sys.stdin:
    request = json.loads(line)
    if 'id' in request:
        response = dispatch(request['method'], request.get('params', {}))
        print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': response}), flush=True)
