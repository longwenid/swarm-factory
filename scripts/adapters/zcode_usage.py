#!/usr/bin/env python3
"""Optional ZCode SQLite token-usage provider for events-source dashboards."""
import os
from pathlib import Path
import sqlite3
import sys
from urllib.parse import quote

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1])
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from adapters.board_base import UsageProvider  # noqa: E402
from swarm_core import UsageReadError, extract_task_key, same_directory  # noqa: E402

ZCODE_DB = Path.home() / '.zcode' / 'cli' / 'db' / 'db.sqlite'


def extract_zcode_task_key(title, brief_map=None):
    return extract_task_key(title, brief_map)


class ZCodeUsage(UsageProvider):
    """Model-API token counters of one ZCode session tree, read from ZCode's local usage tables."""

    source_name = 'zcode'
    overlap_label = 'ZCode'
    read_errors = (sqlite3.Error, UsageReadError, OSError)
    unavailable_note = 'ZCode 用量记录暂时读不到，所示用量可能滞后。'
    empty_note = '未读取 ZCode 用量：该 ZCode 会话不属于本工作区或没有记录；需要时用 --zcode-session 指定会话。'

    SESSION_USAGE = '''
        WITH RECURSIVE tree(id, parent, title, depth) AS (
            SELECT id, parent_id, title, 0 FROM session
            WHERE id = ? AND (directory = ? COLLATE NOCASE OR path = ? COLLATE NOCASE)
            UNION ALL
            SELECT s.id, s.parent_id, s.title, t.depth + 1 FROM session s JOIN tree t ON s.parent_id = t.id
            WHERE t.depth < 16
        )
        SELECT t.id, t.parent, t.title, COUNT(m.id),
               COALESCE(SUM(m.input_tokens), 0), COALESCE(SUM(m.cache_read_input_tokens), 0),
               COALESCE(SUM(m.output_tokens), 0)
        FROM tree t LEFT JOIN model_usage m
             ON m.session_id = t.id AND m.status = 'completed' AND (m.started_at >= ? OR (m.started_at IS NULL AND ? = 0))
             AND (? IS NULL OR m.started_at < ?)
        GROUP BY t.id'''

    def __init__(self, session_id, workspace, db=None):
        self.session_id, self.workspace, self.db = session_id, workspace, Path(db or ZCODE_DB)
        self.folder = os.path.abspath(str(workspace or ''))
        self.problem = None

    def query(self, sql, params):
        connection = sqlite3.connect('file:' + quote(self.db.as_posix(), safe=':/') + '?mode=ro', uri=True, timeout=2)
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def check(self):
        """'ok', 'mismatch' (not a session of this workspace) or 'unavailable'; `problem` explains the latter two."""
        try:
            row = self.query('SELECT directory, path FROM session WHERE id = ?', (self.session_id,))[0]
        except IndexError:
            self.problem = 'ZCode 本地记录中没有这个会话'
            return 'mismatch'
        except sqlite3.Error as exc:
            self.problem = f'ZCode 用量库不可用（{type(exc).__name__}）'
            return 'unavailable'
        if not any(same_directory(path) == same_directory(self.workspace) for path in row if path):
            self.problem = '该 ZCode 会话不属于本工作区'
            return 'mismatch'
        return 'ok'

    def read(self, since_ms, until_ms=None):
        """(session, parent, title, calls, input, cached, output) for the session and every descendant."""
        return [
            (row[0], row[1], row[2], *(int(value) for value in row[3:]))
            for row in self.query(
                self.SESSION_USAGE,
                (self.session_id, self.folder, self.folder, since_ms, since_ms, until_ms, until_ms),
            )
        ]

    def extract_task_key(self, title, brief_map=None):
        return extract_zcode_task_key(title, brief_map)


def resolve_zcode_usage(args, db_path=None):
    """Build ZCodeUsage and startup notes when `--usage zcode` is requested."""
    if getattr(args, 'usage', 'events') != 'zcode':
        return None, []
    session_id = getattr(args, 'zcode_session', None) or os.environ.get('ZCODE_SESSION_ID')
    if not session_id:
        return None, []
    usage = ZCodeUsage(session_id, args.workspace, db=db_path)
    verdict = usage.check()
    if getattr(args, 'zcode_session', None) and verdict != 'ok':
        raise ValueError(usage.problem + '；请核对 --zcode-session')
    if verdict == 'mismatch':
        return None, ['未读取 ZCode 用量：' + usage.problem + '；需要时用 --zcode-session 指定会话。']
    return usage, []
