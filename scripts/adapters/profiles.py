#!/usr/bin/env python3
"""Host member profile adapters (installs agent definitions and formats brief hints)."""
from dataclasses import dataclass
from pathlib import Path
import sys

_SCRIPTS_DIR = str(Path(__file__).resolve().parents[1])
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

SKILL_DIR = Path(__file__).resolve().parents[2]
PROFILE_MARKER = '<!-- managed by swarm-factory: swarm_plan.py agents -->'
PROFILE_NAMES = ('swarm-executor', 'swarm-reviewer')


@dataclass(frozen=True)
class ProfileAdapter:
    name: str
    agents_subdir: tuple[str, ...]
    source_subdir: tuple[str, ...]
    hint_prefix: str
    disable_agents_md_replace: tuple[str, str] | None = None


PROFILE_ADAPTERS = {
    'zcode': ProfileAdapter(
        name='zcode',
        agents_subdir=('.zcode', 'agents'),
        source_subdir=('agents', 'zcode'),
        hint_prefix='档案：subagent_type=',
        disable_agents_md_replace=('tools: [', 'injectAgentsMd: false\ntools: ['),
    ),
    'generic': ProfileAdapter(
        name='generic',
        agents_subdir=('.swarm', 'agents'),
        source_subdir=('agents', 'zcode'),
        hint_prefix='档案：profile=',
        disable_agents_md_replace=None,
    ),
}
HOST_AGENT_DIRS = frozenset(cfg.agents_subdir[0] for cfg in PROFILE_ADAPTERS.values())
DEFAULT_PROFILE_ADAPTER = 'zcode'
PROFILE_ADAPTER_NAMES = tuple(PROFILE_ADAPTERS)


def get_profile_adapter(adapter='zcode'):
    key = adapter or 'zcode'
    if key not in PROFILE_ADAPTERS:
        raise ValueError(f'unknown profile adapter: {key}')
    return PROFILE_ADAPTERS[key]


def profile_file(name, workspace=None, adapter='zcode'):
    """Locate an installed host profile; workspace scope precedes user home scope."""
    cfg = get_profile_adapter(adapter)
    ws_root = Path(workspace or Path.cwd()).joinpath(*cfg.agents_subdir)
    home_root = Path.home().joinpath(*cfg.agents_subdir)
    for base in (ws_root, home_root):
        candidate = base / f'{name}.md'
        if candidate.is_file():
            return candidate
    return None


def format_profile_hint(profile, adapter='zcode'):
    cfg = get_profile_adapter(adapter)
    return f'{cfg.hint_prefix}{profile}'


def install_profiles(workspace, scope='workspace', no_agents_md=False, force=False, adapter='zcode'):
    """Install skill-managed member profiles for the requested host adapter."""
    cfg = get_profile_adapter(adapter)
    root = Path(workspace or Path.cwd()) if scope == 'workspace' else Path.home()
    base = root.joinpath(*cfg.agents_subdir)
    source = SKILL_DIR.joinpath(*cfg.source_subdir)
    base.mkdir(parents=True, exist_ok=True)
    written, skipped = [], []
    for name in PROFILE_NAMES:
        text = (source / f'{name}.md').read_text(encoding='utf-8')
        if no_agents_md and cfg.disable_agents_md_replace:
            old, new = cfg.disable_agents_md_replace
            text = text.replace(old, new, 1)
        target = base / f'{name}.md'
        if target.exists() and PROFILE_MARKER not in target.read_text(encoding='utf-8') and not force:
            skipped.append(target.as_posix())
            continue
        target.write_text(text, encoding='utf-8', newline='\n')
        written.append(target.as_posix())
    return {
        'ok': True,
        'adapter': cfg.name,
        'installed': written,
        'skipped': skipped,
        'profilesField': {'executor': PROFILE_NAMES[0], 'reviewer': PROFILE_NAMES[1]},
        'next': 'add profiles (or a per-task profile) to plan.json; profiles load when a session starts, so reopen the session before dispatching',
    }
