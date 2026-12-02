#!/usr/bin/env python3
"""Layer 0 core primitives: file locking, atomic writes, path guards, constants, and shared plan/usage helpers."""
from collections import Counter
import contextlib
from datetime import datetime, timezone
try:
    import fcntl
except ImportError:  # Windows: emulate exclusive file lock with msvcrt
    fcntl = None
    import msvcrt
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)

CONTROL_STATUSES = ('waiting', 'working', 'stopped', 'killed')
EVENT_STATUSES = ('working', 'waiting', 'completed', 'stopped', 'killed', 'error')
MEMBER_ROLES = ('worker', 'verifier', 'monitor')
PLAN_ROLES = ('executor', 'reviewer')
WORKSPACE_MODES = ('inherit', 'share', 'branch')

STATUS_TEXT = {
    'working': '正在处理任务',
    'waiting': '等待中',
    'completed': '当前任务已完成',
    'stopped': '执行已中止',
    'killed': '成员已终止',
    'error': '运行记录报告错误',
}
POST_KINDS = {'message', 'assignment', 'result', 'tool', 'status'}
COUNTERS = ('input_tokens', 'cached_input_tokens', 'output_tokens', 'total_tokens')

MATERIALS_DIR = 'work/swarm/materials'
DEFAULT_PLAN = 'work/swarm/plan.json'
READ_SPEC = re.compile(r'^(.+?)(?:#L(\d+)(?:-L?(\d+))?)?$')
TASK_TITLE = re.compile(r'(?:^|\n)\s*任务\s+([^\s（(]+)\s*[（(]')
BRIEF_REF = re.compile(r'\b(brief-[0-9a-f]{24}\.md)\b')
TASK_FLAG = re.compile(r'--task\s+([^\s\'"]+)')

AUTH_HEADER = re.compile(r"""(?i)(\bauthorization\b["']?\s*[:=]\s*["']?(?:bearer|basic)\s+)[A-Za-z0-9._~+/=-]+""")
CREDENTIAL_FIELD = re.compile(
    r"""(?ix)(\b(?:api[-_]?key|access[-_]?token|refresh[-_]?token|client[-_]?secret|password)\b["']?\s*[:=]\s*)"""
    r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s,;}&]+)""")
PRIVATE_KEY = re.compile(r'-----BEGIN ([A-Z0-9 ]*PRIVATE KEY)-----.*?(?:-----END \1-----|\Z)', re.S)


class UsageReadError(RuntimeError):
    """Host-agnostic error raised when an optional usage provider cannot read records."""


@contextlib.contextmanager
def exclusive_file_lock(path):
    """Acquire an exclusive advisory lock on `path` without following symlinks."""
    lock_path = Path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | NOFOLLOW, 0o600)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        else:  # Windows: byte-range lock; closing the fd releases it
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
        yield
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def atomic_file(target, data):
    """Atomically publish immutable bytes to `target` without replacing existing files."""
    target_path = Path(target)
    fd, name = tempfile.mkstemp(prefix='.prepare-', dir=target_path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(name, target_path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def atomic_write_json(path, value, *, indent=2, compact=False, mode=0o600):
    """Atomically write JSON to `path` with strict permissions and fsync."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = (
        json.dumps(value, ensure_ascii=False, separators=(',', ':'))
        if compact
        else json.dumps(value, ensure_ascii=False, indent=indent)
    ) + '\n'
    fd, temp_name = tempfile.mkstemp(prefix='.' + target.name + '-', dir=target.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            os.chmod(temp_name, mode)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, target)
    finally:
        Path(temp_name).unlink(missing_ok=True)


def now_iso(z_suffix=False):
    value = datetime.now(timezone.utc).isoformat()
    return value.replace('+00:00', 'Z') if z_suffix else value


def parse_timestamp(value):
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError, AttributeError):
        return 0


def same_directory(path):
    return os.path.normcase(os.path.abspath(str(path)))


def normalize_owner_path(owner):
    name = str(owner or '').strip()
    if not name:
        return ''
    if name == 'root':
        return '/root'
    rooted = name if name.startswith('/') else '/root/' + name
    return '/' + '/'.join(part for part in rooted.split('/') if part and part != '.')


def annotation_hash(data):
    return hashlib.sha256(
        json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    ).hexdigest()


def public_text(value):
    value = PRIVATE_KEY.sub('[已遮盖]', value)
    value = AUTH_HEADER.sub(r'\1[已遮盖]', value)
    return CREDENTIAL_FIELD.sub(r'\1[已遮盖]', value)


def run_key(plan, plan_path=DEFAULT_PLAN, workspace=None):
    """Bind a dispatch to this plan file and its semantic revision."""
    path = (Path(workspace or '.') / plan_path).resolve()
    binding = json.dumps([str(path), plan], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(binding.encode('utf-8')).hexdigest()[:32]


def task_filename(task_id):
    if (not isinstance(task_id, str) or not task_id.strip() or task_id != task_id.strip()
            or task_id in ('.', '..') or any(c in task_id for c in '/\\:\x00')):
        raise ValueError('task id must be a single filename component')
    return task_id


def material_index_name(task_id, key):
    return f'{MATERIALS_DIR}/{key}/{task_filename(task_id)}.sources.json'


def report_name(task, key):
    return task.get('report', f'work/swarm/reports/{key}/{task_filename(task["id"])}.md')


def owner_path(owner):
    name = owner.strip()
    if name == 'root':
        return '/root'
    rooted = name if name.startswith('/') else '/root/' + name
    return '/' + '/'.join(part for part in rooted.split('/') if part and part != '.')


def plan_workspace_path(path, workspace):
    return (Path(workspace or '.') / path).resolve()


def parse_read(entry):
    """Parse a source path and an optional navigation hint from existing plans."""
    text = str(entry).strip()
    match = READ_SPEC.match(text)
    if not match or not match.group(1).strip() or ('#' in text and not match.group(2)):
        return None
    path = match.group(1).strip()
    start = int(match.group(2)) if match.group(2) else None
    end = int(match.group(3)) if match.group(3) else start
    if start is not None and (start < 1 or (end is not None and end < start)):
        return None
    return path, start, end


def line_count(path):
    with open(path, encoding='utf-8', errors='replace') as handle:
        return sum(1 for _ in handle)


def read_mode(task):
    mode = task.get('readMode', 'full')
    if mode not in ('full', 'focused') or (mode == 'focused' and task.get('role', 'executor') != 'executor'):
        raise ValueError('readMode must be full, or focused for an executor')
    if mode == 'focused' and not isinstance(task.get('reads'), list):
        raise ValueError('focused mode requires a reads list')
    return mode


def load_json(path):
    with open(path, encoding='utf-8') as handle:
        return json.load(handle)


def plan_owners(workspace, plan_path=None):
    """Map task id -> owner from the coordinator plan."""
    if not workspace:
        return {}
    candidates = []
    if plan_path:
        candidates.append(Path(plan_path))
    else:
        bus_dir = Path(workspace) / 'work' / 'swarm' / 'board-bus'
        if bus_dir.is_dir():
            regs = sorted(
                bus_dir.glob('*/dashboards/*/registration.json'),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for reg in regs:
                try:
                    recorded = json.loads(reg.read_text(encoding='utf-8')).get('planPath')
                except (OSError, ValueError, TypeError):
                    recorded = None
                if recorded:
                    candidates.append(Path(recorded))
                    break
    candidates.append(Path(workspace) / DEFAULT_PLAN)
    for candidate in candidates:
        try:
            plan = json.loads(candidate.read_text(encoding='utf-8'))
        except (OSError, ValueError, TypeError):
            continue
        tasks = plan.get('tasks') if isinstance(plan, dict) else None
        if isinstance(tasks, list):
            return {
                str(task['id']).lower(): str(task['owner'])
                for task in tasks
                if isinstance(task, dict) and isinstance(task.get('id'), str) and isinstance(task.get('owner'), str)
            }
    return {}


def brief_task_index(workspace):
    """Map generated brief-<hash>.md filenames to their task IDs."""
    index = {}
    if not workspace:
        return index
    materials_dir = Path(workspace) / MATERIALS_DIR
    if not materials_dir.is_dir():
        return index
    for brief in materials_dir.glob('*/coordinator/brief-*.md'):
        try:
            with brief.open(encoding='utf-8') as stream:
                head = ''.join(stream.readline() for _ in range(4))
        except OSError:
            continue
        match = TASK_TITLE.search(head)
        if match:
            index[brief.name] = match[1].lower()
    return index


def extract_task_key(title, brief_map=None):
    text = str(title or '')
    match = TASK_TITLE.search(text)
    if match:
        return match[1].lower()
    if brief_map:
        brief_match = BRIEF_REF.search(text)
        if brief_match and brief_match[1] in brief_map:
            return brief_map[brief_match[1]]
    flag_match = TASK_FLAG.search(text)
    if flag_match:
        return flag_match[1].lower()
    return ''


def tokens(value):
    if not isinstance(value, dict):
        raise ValueError('per-response usage missing; snapshots cannot be aggregated')
    names = ('input_tokens', 'cached_input_tokens', 'output_tokens', 'reasoning_output_tokens')
    counts = [value.get(n) for n in names]
    if any(type(n) is not int or n < 0 for n in counts):
        raise ValueError('usage counts missing or invalid')
    inp, cache, out, reasoning = counts
    if cache > inp or reasoning > out or value.get('total_tokens', inp + out) != inp + out:
        raise ValueError('inconsistent per-response usage')
    return {
        'input': inp,
        'cache': cache,
        'noncache': inp - cache,
        'output': out,
        'reasoning': reasoning,
        'total': inp + out,
    }


def response_entry(payload):
    rid = payload.get('response_id')
    if not isinstance(rid, str) or not rid.strip():
        raise ValueError('unreliable usage: authority response_id missing')
    primary = payload.get('usage')
    counts = tokens(primary if primary is not None else payload.get('last_token_usage'))
    return rid, (counts, int(primary is not None))


def merge_response(responses, rid, entry):
    previous = responses.get(rid)
    if previous and previous[1] == entry[1] and previous[0] != entry[0]:
        raise ValueError('unreliable usage: conflicting duplicate response_id')
    if previous is None or entry[1] > previous[1]:
        responses[rid] = entry
        return True
    return False


class UsageCoverage:
    """Compare observed mirror activity to response signatures without adding mirrors to usage."""

    def __init__(self):
        self.mirrors = Counter()
        self.previous_total = None
        self.before = None

    @staticmethod
    def signature(raw):
        if not isinstance(raw, dict) or 'input_tokens' not in raw or 'output_tokens' not in raw:
            return None
        return (raw['input_tokens'], raw.get('cached_input_tokens', 0), raw['output_tokens'])

    def snapshot(self, info, in_window):
        total = info.get('total_token_usage')
        if isinstance(total, dict) and total != self.previous_total:
            self.previous_total = total
            key = self.signature(info.get('last_token_usage'))
            if in_window and key != (0, 0, 0):
                self.mirrors[key] += 1

    def status(self, entries):
        available = Counter((v['input'], v['cache'], v['output']) for v, _ in entries.values())
        if self.before is not None:
            available[self.before] += 1
        missing = any(key is not None and count > available[key] for key, count in self.mirrors.items())
        if missing or sum(self.mirrors.values()) > sum(available.values()):
            return 'partial' if entries else 'snapshot_only'
        return 'responses' if entries else 'no_activity'
