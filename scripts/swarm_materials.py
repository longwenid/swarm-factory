#!/usr/bin/env python3
"""Prepare source references and complete keyword indexes for /swarm tasks.

Writes only under work/swarm/materials/ inside the workspace. It never starts agents, reads host
databases or touches the board, and stdout stays short so the caller's context stays small.

    python swarm_materials.py map <file> [...]                                   # sizes and path to full section index
    python swarm_materials.py read <plan.json> --task <id> [--full]             # original text for this reading scope
    python swarm_materials.py materials <plan.json> --task <id>                  # write references to the original files
    python swarm_materials.py extract <plan.json> --task <id> --patterns-file <f> [--files ...]

`materials` writes source paths and any navigation hints. `extract` indexes every matching line
in the selected files and records the lookup in the scope log. Members read the original files.
"""
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from contextlib import contextmanager
from itertools import islice
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
from adapters.profiles import HOST_AGENT_DIRS  # noqa: E402
from swarm_core import (  # noqa: E402
    DEFAULT_PLAN,
    MATERIALS_DIR,
    exclusive_file_lock,
    line_count,
    load_json as load,
    material_index_name,
    parse_read,
    read_mode,
    run_key,
    task_filename,
)

HEADING = re.compile(r'^(#{1,6})\s+(.*)$')
TEXT_SUFFIXES = {'.md', '.txt', '.json', '.py', '.js', '.ts', '.mjs', '.cjs', '.jsx', '.tsx', '.html', '.css',
                 '.yaml', '.yml', '.csv', '.toml', '.ini', '.cfg', '.xml', '.sql', '.sh', '.java', '.kt', '.kts',
                 '.swift', '.m', '.mm', '.go', '.rs', '.c', '.cc', '.cpp', '.cxx', '.h', '.hh', '.hpp', '.hxx',
                 '.gradle', '.groovy', '.cmake', '.rb', '.properties', '.proto', '.ets'}
SKIP_DIRS = {'.git', 'node_modules', '__pycache__', '.gradle', '.build', '.cxx', '.venv', '.next',
             'build', 'dist', 'out', 'target', 'DerivedData', 'cmake-build-debug', 'cmake-build-release'} | set(HOST_AGENT_DIRS)


def resolve(path, workspace):
    target = Path(path)
    return target if target.is_absolute() else Path(workspace) / target


def relpath(path, workspace):
    try:
        return Path(path).resolve().relative_to(Path(workspace).resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def file_map(path, workspace, legacy_eof=False):
    """Sizes and headings only: enough to plan line ranges without reading the body."""
    with open(path, encoding='utf-8', errors='replace') as handle:
        lines = handle.read().split('\n')
    if not legacy_eof and lines[-1] == '':
        lines.pop()
    sections, open_sections, chars = [], [], [0]
    for number, line in enumerate(lines, 1):
        chars.append(chars[-1] + len(line))
        heading = HEADING.match(line)
        if heading:
            level = len(heading.group(1))
            while open_sections and open_sections[-1][0] >= level:
                _, previous = open_sections.pop()
                previous['lines'][1] = number - 1
            section = {'heading': f'L{number} {heading.group(2).strip()}', 'lines': [number, len(lines)]}
            sections.append(section)
            open_sections.append((level, section))
    for section in sections:
        first, last = section['lines']
        section['chars'] = chars[last] - chars[first - 1]
    return {'path': relpath(path, workspace), 'lines': len(lines), 'chars': chars[-1], 'sections': sections}


def map_receipt(files, workspace, limit, offset, full):
    if not 0 <= limit <= 50 or offset < 0:
        raise ValueError('map --limit must be 0–50 and --offset must be nonnegative')
    index = [file_map(resolve(name, workspace), workspace, legacy_eof=full) for name in files]
    if full:
        return index
    digest = hashlib.sha256(json.dumps(index, ensure_ascii=False).encode('utf-8')).hexdigest()[:32]
    output = Path(workspace) / MATERIALS_DIR / 'maps' / f'{digest}.json'
    write_index(output, index)
    receipt = {'files': len(index), 'sections': sum(len(f['sections']) for f in index),
               'lines': sum(f['lines'] for f in index), 'chars': sum(f['chars'] for f in index),
               'output': output.as_posix()}
    if limit:
        entries = ({'path': file['path'], **s, 'heading': s['heading'][:160]}
                   for file in index for s in file['sections'])
        receipt['preview'] = list(islice(entries, offset, offset + limit))
    return receipt


def write_index(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        with temporary.open('w', encoding='utf-8', newline='\n') as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write('\n')
        temporary.replace(path)


def task_of(plan, task_id):
    task_filename(task_id)
    tasks = {t['id']: t for t in plan.get('tasks', [])}
    if task_id not in tasks:
        raise ValueError(f'unknown task {task_id}')
    return tasks[task_id]


def sources_of(plan, task, given, workspace):
    """Explicit search arguments take precedence; otherwise include both source roots and task inputs."""
    chosen = given or [*(plan.get('sourceRoots') or []), *(task.get('reads') or [])]
    if not chosen:
        raise ValueError('no sources: pass --files, or declare reads / sourceRoots in plan.json')
    paths, unsupported, ignored_dirs = set(), set(), set()
    generated = {(Path(workspace) / name).resolve() for name in (MATERIALS_DIR, 'work/swarm/reports')}
    for entry in chosen:
        parsed = parse_read(entry)
        if parsed is None:
            raise ValueError(f'source must be a path or path#L<start>-L<end>: {entry}')
        target = resolve(parsed[0], workspace).resolve()
        if target.is_dir():
            for base, directories, filenames in os.walk(target):
                directory = Path(base)
                for name in directories.copy():
                    child = directory / name
                    if name in SKIP_DIRS or child in generated:
                        directories.remove(name)
                        ignored_dirs.add(child)
                for name in filenames:
                    candidate = directory / name
                    if candidate.is_file():
                        accepted = candidate.suffix.lower() in TEXT_SUFFIXES or name in ('Makefile', 'Dockerfile')
                        (paths if accepted else unsupported).add(candidate.resolve())
        elif target.is_file():
            paths.add(target)
        else:
            raise ValueError(f'source does not exist: {entry}')
    extensions = {}
    for path in unsupported - paths:
        suffix = path.suffix.lower() or '(no extension)'
        extensions[suffix] = extensions.get(suffix, 0) + 1
    return sorted(paths), {'types': extensions, 'directories': sorted(p.as_posix() for p in ignored_dirs), 'binary': []}


def extract(plan, task_id, patterns, files, workspace, plan_path=DEFAULT_PLAN, expected=None):
    """Index all matching line locations in the selected source files."""
    task = task_of(plan, task_id)
    out_dir = Path(workspace) / MATERIALS_DIR / run_key(plan, plan_path, workspace)
    paths, skipped = sources_of(plan, task, files, workspace)
    keywords = {p.strip().lower() for p in patterns if p.strip() and not p.strip().startswith('#')}
    if not keywords:
        raise ValueError('patterns file has no keywords (one per line; # starts a comment)')

    sources, scanned = [], []
    for path in paths:
        # Hash and search the same bytes, including CRLF and files rewritten during the scan.
        with tempfile.TemporaryFile() as snapshot:
            digest = source_hash(path, snapshot)
            if expected and path.as_posix() in expected and expected[path.as_posix()] != digest:
                raise ValueError(f'source changed during materials preparation: {path}; regenerate materials')
            snapshot.seek(0)
            lines = []
            try:
                with io.TextIOWrapper(snapshot, encoding='utf-8') as handle:
                    for lineno, line in enumerate(handle, 1):
                        if '\x00' in line:
                            raise UnicodeError('binary material')
                        lowered = line.lower()
                        if any(keyword in lowered for keyword in keywords):
                            lines.append(lineno)
            except UnicodeError:
                skipped['binary'].append(path.as_posix())
                continue
        version = {'path': path.as_posix(), 'sha256': digest}
        scanned.append(version)
        if lines:
            sources.append({**version, 'lines': lines})

    out_dir.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(out_dir / f'{task_id}.extract.lock'):
        pattern = re.compile(rf'{re.escape(task_id)}\.extract-(\d+)\.(?:json|md)')
        previous = (int(match[1]) for item in out_dir.iterdir() if (match := pattern.fullmatch(item.name)))
        output = out_dir / f'{task_id}.extract-{max(previous, default=0) + 1}.json'
        fingerprint = source_version(scanned)
        write_index(output, {'task': task_id, 'sources': sources, 'scannedFiles': scanned, 'sourceVersion': fingerprint,
                             'keywords': sorted(keywords), 'skipped': skipped})
        summary = {'task': task_id, 'hits': sum(len(source['lines']) for source in sources),
                   'scanned': len(scanned), 'sources': len(sources), 'sourceVersion': fingerprint,
                   'skipped': {'types': sum(skipped['types'].values()), 'binary': len(skipped['binary']),
                               'directories': len(skipped['directories'])}, 'output': output.as_posix()}
        with (out_dir / f'{task_id}.scope.log').open('a', encoding='utf-8', newline='\n') as handle:
            handle.write(json.dumps({'at': datetime.now().isoformat(timespec='seconds'), **summary},
                                    ensure_ascii=False) + '\n')
    return summary


def source_references(task, workspace, check_bounds=True):
    """Resolve all inputs and check hints. A bare path overrides a range for focused reads."""
    mode = read_mode(task)
    sources = {}
    whole = set()
    for entry in task.get('reads') or []:
        parsed = parse_read(entry)
        if parsed is None:
            raise ValueError(f'invalid source path or line hint: {entry}')
        path, first, last = parsed
        target = resolve(path, workspace).resolve()
        if not target.is_file():
            raise ValueError(f'reads path is not a file: {path} (upstream products must exist before dispatch)')
        source = sources.setdefault(target, {'path': target.as_posix()})
        if first is None:
            whole.add(target)
        else:
            hints = source.setdefault('focus', [])
            if [first, last] not in hints:
                hints.append([first, last])
    for path, source in sources.items():
        hints = source.get('focus')
        if hints:
            first, last = max(hints, key=lambda bounds: bounds[1])
            if check_bounds:
                total = line_count(path)
                if last > total:
                    raise ValueError(f'reads range L{first}-L{last} exceeds {path} ({total} lines)')
            if mode == 'focused' and path in whole:
                del source['focus']
    return list(sources.values())


def source_hash(path, snapshot=None):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
            if snapshot is not None:
                snapshot.write(block)
    return digest.hexdigest()


def source_version(sources):
    data = json.dumps(sources, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


@contextmanager
def source_text(path, expected, focused):
    if expected is None:
        with path.open(encoding='utf-8', newline='') as text:
            yield text
        return
    # Return ranges from precisely the bytes checked, even if the original changes during dispatch.
    with tempfile.TemporaryFile() as snapshot:
        if source_hash(path, snapshot) != expected:
            label = 'focused' if focused else 'prepared'
            raise ValueError(f'{label} source changed: {path}; check the originals and regenerate materials')
        snapshot.seek(0)
        with io.TextIOWrapper(snapshot, encoding='utf-8', newline='') as text:
            yield text


def write_source(text, source, focused):
    path = Path(source['path'])
    intervals = []
    for first, last in sorted(source.get('focus', []) if focused else []):
        if intervals and first <= intervals[-1][1] + 1:
            intervals[-1][1] = max(intervals[-1][1], last)
        else:
            intervals.append([first, last])
    position = text.tell()
    try:
        with source_text(path, source.get('sha256'), focused) as original:
            text.write(f'\n{path}\n')
            cursor = 1
            for first, last in intervals or [(1, None)]:
                if last is not None:
                    text.write(f'\n#L{first}-L{last}\n')
                lines = islice(original, first - cursor, None if last is None else last - cursor + 1)
                count = 0
                for line in lines:
                    if '\x00' in line:
                        raise UnicodeError('binary material')
                    text.write(line)
                    count += 1
                if last is not None:
                    if count != last - first + 1:
                        raise ValueError(f'reads range L{first}-L{last} no longer exists in {path}')
                    cursor = last + 1
    except UnicodeError as error:
        if intervals:
            raise ValueError(f'ranged source must be UTF-8 text: {path}') from error
        text.seek(position)
        text.truncate()
        text.write(f'\n须用相应阅读器完整打开原件：{path}\n')


def read_task(plan, task_id, workspace, full, plan_path, expected_sources=None):
    """Emit the selection atomically; an invalid later file must not yield a partial account."""
    task = task_of(plan, task_id)
    focused = task.get('readMode') == 'focused' and not full
    sources = source_references(task, workspace, check_bounds=not full)
    if not full:
        manifest = Path(workspace) / material_index_name(task_id, run_key(plan, plan_path, workspace))
        if expected_sources or manifest.is_file():
            if not manifest.is_file():
                raise ValueError('prepared materials missing; regenerate the dispatch brief')
            index = load(manifest)
            if (expected_sources and index.get('sourceVersion') != expected_sources) or (focused and not index.get('sourceVersion')):
                raise ValueError('materials changed since dispatch; review the sources and use the new brief')
            # Legacy full-mode manifests contained paths only.
            if index.get('sourceVersion'):
                versions = {s['path']: s['sha256'] for s in index['sources']}
                for source in sources:
                    if source['path'] not in versions:
                        raise ValueError(f'source path changed since dispatch: {source["path"]}')
                    source['sha256'] = versions[source['path']]
    with tempfile.TemporaryFile(mode='w+', encoding='utf-8', newline='') as text:
        for source in sources:
            write_source(text, source, focused)
        text.seek(0)
        shutil.copyfileobj(text, sys.stdout)


def materials(plan, task_id, workspace, plan_path=DEFAULT_PLAN):
    """Prepare references to files and any explicitly requested reading units."""
    task = task_of(plan, task_id)
    sources = source_references(task, workspace)
    index = {'task': task_id, 'sources': sources}
    if task.get('readMode') == 'focused':
        index['readMode'] = 'focused'
    for source in sources:
        source['sha256'] = source_hash(source['path'])
    index['sourceVersion'] = source_version(sources)
    result = {'task': task_id, 'sources': len(sources), 'sourceVersion': index['sourceVersion']}
    output = Path(workspace) / material_index_name(task_id, run_key(plan, plan_path, workspace))
    if task.get('role', 'executor') != 'reviewer' and task.get('keywords'):
        expected = {s['path']: s['sha256'] for s in sources}
        result['evidence'] = extract(plan, task_id, task['keywords'], None, workspace, plan_path, expected)
        index['evidence'] = result['evidence']['output']
    write_index(output, index)
    result['output'] = output.as_posix()
    return result


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    mapping = sub.add_parser('map', help='save the complete heading index and print a short receipt')
    mapping.add_argument('files', nargs='+')
    mapping.add_argument('--workspace', default='.')
    view = mapping.add_mutually_exclusive_group()
    view.add_argument('--full', action='store_true', help='print the complete legacy index array')
    view.add_argument('--limit', type=int, default=0, help='include up to 50 heading previews')
    mapping.add_argument('--offset', type=int, default=0, help='number of headings to skip in the preview')
    read = sub.add_parser('read', help='read declared source text; focused tasks receive selected lines and related originals')
    read.add_argument('plan')
    read.add_argument('--task', required=True)
    read.add_argument('--workspace', default='.')
    read.add_argument('--expect-run', help='require the plan revision named in the dispatch brief')
    read.add_argument('--expect-sources', help='require the prepared source versions for a focused dispatch')
    read.add_argument('--full', action='store_true', help='read every referenced file in full')
    mat = sub.add_parser('materials', help='write a list of original source files for one task')
    mat.add_argument('plan')
    mat.add_argument('--task', required=True)
    mat.add_argument('--expect-run', help='require the plan revision named in the dispatch brief')
    mat.add_argument('--workspace', default='.')
    # Existing launchers may still send these options. Indexes are always complete.
    mat.add_argument('--max-chars', type=int, help=argparse.SUPPRESS)
    mat.add_argument('--allow-large', action='store_true', help=argparse.SUPPRESS)
    ext = sub.add_parser('extract', help='index every matching line in the selected sources')
    ext.add_argument('plan')
    ext.add_argument('--task', required=True)
    ext.add_argument('--expect-run', help='require the plan revision named in the dispatch brief')
    ext.add_argument('--patterns-file', required=True, help='one keyword per line; # starts a comment')
    ext.add_argument('--files', nargs='*', help="sources to search; default is plan sourceRoots plus the task's reads")
    ext.add_argument('--workspace', default='.')
    ext.add_argument('--context', type=int, help=argparse.SUPPRESS)
    ext.add_argument('--max-hits', type=int, help=argparse.SUPPRESS)
    ext.add_argument('--max-chars', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        if args.command == 'map':
            print(json.dumps(map_receipt(args.files, args.workspace, args.limit, args.offset, args.full),
                             ensure_ascii=False, indent=1))
            return 0
        plan = load(args.plan)
        plan_path = Path(args.plan).resolve()
        if args.expect_run and args.expect_run != run_key(plan, plan_path, args.workspace):
            raise ValueError('plan changed since dispatch; request a current brief')
        if args.command == 'read':
            if hasattr(sys.stdout, 'reconfigure'):
                sys.stdout.reconfigure(newline='')
            read_task(plan, args.task, args.workspace, args.full, plan_path, args.expect_sources)
            return 0
        if args.command == 'materials':
            print(json.dumps(materials(plan, args.task, args.workspace, plan_path), ensure_ascii=False, indent=1))
            return 0
        with open(args.patterns_file, encoding='utf-8') as handle:
            patterns = handle.read().splitlines()
        result = extract(plan, args.task, patterns, args.files, args.workspace, plan_path)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result['hits'] else 3
    except (OSError, ValueError) as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    sys.exit(main())
