# Swarm Factory

English · [简体中文](README.md)

A **host-agnostic, unified** orchestration skill for coordinating subagents with clear ownership, isolated workspaces, and independent verification. Its core workflow depends only on five portable capabilities (spawn, wait, message, isolated context, shared files) over a single event feed (`events.jsonl`) and control plane (`swarm_ctl.py`), working across Antigravity, Claude Code, Codex, ZCode, and custom agent frameworks. **Swarm HQ** is the companion local 3D pixel-art dashboard.

**Current release · 2.2.0 · 2026-12-07.** Resumed batches require a status read before writing checkpoints. Final handoffs verify the host delivery reference for the current independent review. [Release notes](docs/releases/v2.2.0.md) · [Changelog](CHANGELOG.md)

## Install and use

You need **Python 3.10+** and Git. Collaboration uses your host's subagent capabilities, or falls back to single-session mode. The dashboard reads the unified `events.jsonl` feed (and optionally Codex logs or ZCode usage via compatibility adapters), rendered locally with bundled Three.js (WebGL browser required).

Clone the repository outside skill discovery directories and run the local installer (builds a checked allowlist snapshot; use `--skill-name swarm-factory` to avoid colliding with a native `/swarm` name):

```sh
git clone 'https://github.com/<owner>/<repo>.git' /path/to/skills/swarm-factory
python3 /path/to/skills/swarm-factory/tools/package_release.py --install-local
# Or install under a separate skill name:
python3 /path/to/skills/swarm-factory/tools/package_release.py --install-local --skill-name swarm-factory
```

The local installer registers Codex SessionStart and Stop hooks. Review and trust both in `/hooks`, then start a new chat in the batch workspace. After issuing or resuming a pending recovery receipt, a final answer missing its review delivery reference returns to the same chat for correction.

Invoke the installed skill in your host:

```text
$swarm Implement this feature, split independent work, and review the deliverables before handoff.
$swarm Investigate these questions and save a report with supporting evidence.
$swarm Open the dashboard.
```

## Command line

Run `python3 factory.py --help` to list tools, or `python3 factory.py plan --help` for plan creation, validation and dispatch.

## Swarm HQ dashboard

Swarm HQ places the control room first and maps each workflow stage to a pixel workshop, displaying the member tree, runtime state, `@mention` board, token accounting, and workstation reuse:

```sh
# Start the dashboard from the target workspace (auto-detects host; universal hosts use events by default)
python3 <skill-dir>/scripts/swarm_board.py start --thread-id "<ROOT_ID>" [--plan work/swarm/plan.json]
# Stop the running workspace dashboard service
python3 <skill-dir>/scripts/swarm_board.py stop
```

![Factory dashboard in day mode with the team roster, control room and three pixel-art workshops](docs/images/factory-overview.jpg)

### Manual debug startup

```sh
python3 factory.py check
python3 factory.py serve --source events --thread-id 'REAL_ROOT_CHAT_ID' --port 54267
```

To inspect another project, pass `--workspace <project> --source events --thread-id '<ID>' --port 0 --runtime-file <project>/work/swarm/dashboard-runtime.json`. All data stays local on `127.0.0.1` under `work/swarm/` with UI room layouts cached in browser storage.

## Development and release

Packaging, checks, and optional browser smoke tests are covered in the [Publishing guide](PUBLISHING.md). Distributed under **Apache License 2.0** ([LICENSE](LICENSE)); bundled **Three.js 0.187.0** is MIT-licensed ([Third-party notices](THIRD_PARTY_NOTICES.md)).
