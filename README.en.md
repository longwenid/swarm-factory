# Swarm Factory

English · [简体中文](README.md)

A **host-agnostic, unified** orchestration skill for coordinating subagents with clear ownership, isolated workspaces, and independent verification. Its core workflow depends only on five portable capabilities (spawn, wait, message, isolated context, shared files) over a single event feed (`events.jsonl`) and control plane (`swarm_ctl.py`), working across Antigravity, Claude Code, Codex, ZCode, and custom agent frameworks. **Swarm HQ** is the companion local 3D pixel-art dashboard.

**Current release · 2.0.0 · 2026-12-02.** Unified host-agnostic orchestration architecture: `/swarm`-aligned workspace isolation (`inherit`/`share`/`branch`), control-plane plan wave bridging (`from-plan`), live model switching (`model`), verifier anti-fork guard, SSOT doc layering, and bilingual architecture flowcharts. [Release notes](docs/releases/v2.0.0.md) · [Changelog](CHANGELOG.md)

## Install and use

You need **Python 3.10+** and Git. Collaboration uses your host's subagent capabilities, or falls back to single-session mode. The dashboard reads the unified `events.jsonl` feed (and optionally Codex logs or ZCode usage via compatibility adapters), rendered locally with bundled Three.js (WebGL browser required).

Clone the repository outside skill discovery directories and run the local installer (builds a checked allowlist snapshot; use `--skill-name swarm-factory` to avoid colliding with a native `/swarm` name):

```sh
git clone 'https://github.com/<owner>/<repo>.git' /path/to/skills/swarm-factory
python3 /path/to/skills/swarm-factory/tools/package_release.py --install-local
# Or install under a separate skill name:
python3 /path/to/skills/swarm-factory/tools/package_release.py --install-local --skill-name swarm-factory
```

Invoke the skill via your host's skill trigger (e.g. `/swarm` or `$swarm`), or point your coordinator at `SKILL.md` and map capabilities via [host adapters](references/host-adapters.md):

```text
$swarm Implement this feature, split independent work, and review the deliverables before handoff.
$swarm Investigate these questions and save a report with supporting evidence.
$swarm Open the dashboard.
```

## Unified capabilities and host integration

| Capability | Portable semantics | Host tool / adapter examples |
| :--- | :--- | :--- |
| Spawn & isolation (`spawn` / `workspace`) | Launch clean or forked members with `inherit`/`share`/`branch` isolation | `invoke_subagent`, Task tool, `swarm`, `spawn_agent` |
| Wait (`wait`) | Long event wait; trigger `monitor` only on sustained stalls | Native event wait, host callbacks, `wait_agent` |
| Control messages & bus (`post` / `bus`) | `@mention` state wakes or SHA-256 verified artifact handoff bus | `swarm_ctl.py post`, `swarm_bus.py` |
| Event & usage telemetry (`events`) | Emit member, status, message, and usage rows via `scripts/swarm_events.py` | Unified `events.jsonl` (Codex/ZCode in [compatibility appendix](references/host-adapters.md#可选宿主兼容附录)) |

See [Host adapters](references/host-adapters.md) · [Event protocol](references/event-protocol.md) · [Single-session mode](references/solo-mode.md).

## Architecture flow

```mermaid
flowchart TD
    HOST["User / Any LLM Host (Antigravity / Claude Code / Codex / ZCode / Native swarm)"] --> COORD["Coordinator /root (SKILL.md triage and wave orchestration)"]

    COORD -->|"Mode A: Dynamic"| CTL["Unified Control Plane swarm_ctl.py (title / add / post / model / monitor)"]
    COORD -->|"Mode B: Gated Plan"| PLAN["Plan Gate swarm_plan.py (init / check / prepare)"]
    PLAN -->|"from-plan wave bridge"| CTL

    CTL --> WS["Workspace Isolation swarm_workspace.py (inherit / share worktree / branch clone)"]
    WS --> WORKER["Worker (scoped writes + work/swarm/packet.md shared packet)"]
    WORKER -->|"Code artifacts and reports/"| VERIFY["Independent Verifier (never forked from author)"]
    CTL <-->|"control post wake / swarm_bus.py SHA-256 bus"| WORKER

    VERIFY -->|"Reject and revise"| WORKER
    VERIFY -->|"Approved"| LAND["Land changes swarm_workspace.py land"]
    LAND --> CLEAN["kill after land + swarm_plan.py verify final handoff"]

    CTL -->|"member / status / message / usage"| EV["Unified Event Feed work/swarm/events.jsonl (swarm_events.py)"]
    WORKER --> EV
    EV -->|"Optional host adapters for logs/usage"| BOARD["Dashboard Server swarm_board.py (--source events / stop)"]
    BOARD --> HQ["Swarm HQ 3D Pixel Dashboard (127.0.0.1)"]
```

## How collaboration works

Two complementary entry paths share the exact same control plane and dashboard feed:

1. **Dynamic or gated planning.** For multi-wave gated deliverables, author and check `work/swarm/plan.json` with `scripts/swarm_plan.py` ([Plan schema & gates](references/plan-schema.md)). For agile collaboration, add members and isolated workspaces dynamically via `scripts/swarm_ctl.py` ([Runtime primitives](references/swarm-runtime.md)).
2. **Isolated execution.** Workers implement and test inside their assigned workspace (`inherit`, `share` worktree, or `branch` clone) and save full reports to files.
3. **File & event handoff.** The coordinator waits for concise updates and evidence paths; on prolonged stalls or offline bus queues, run `swarm_ctl.py monitor` or `swarm_bus.py backlog` once to identify the single unstick target.
4. **Independent review & `land` cleanup.** An independent `verifier` (never `fork`ed from the author session) checks the current version; once approved, run `swarm_workspace.py land` before `kill` and final verification.

See [Skill instructions](SKILL.md) · [Task planning methodology](references/task-planning.md) · [Batch commands](references/batch-scripts.md#固定批次脚本).

## Swarm HQ dashboard

Swarm HQ places the control room first and maps each workflow stage to a pixel workshop, displaying the member tree, runtime state, `@mention` board, token accounting, and workstation reuse:

```sh
# Start the dashboard from the target workspace (unified event feed by default)
python3 <skill-dir>/scripts/swarm_board.py start --source events --thread-id "<ROOT_ID>" [--plan work/swarm/plan.json]
# Stop the running workspace dashboard service
python3 <skill-dir>/scripts/swarm_board.py stop
```

Share the returned `url` as a clickable link before dispatch and keep it in the final reply. See [Dashboard guide](references/dashboard.md).

![Factory dashboard in day mode with the team roster, control room and three pixel-art workshops](docs/images/factory-overview.jpg)

### Manual debug startup

```sh
python3 factory.py check
python3 factory.py serve --source events --thread-id 'REAL_ROOT_CHAT_ID' --port 54267
```

To inspect another project, pass `--workspace <project> --source events --thread-id '<ID>' --port 0 --runtime-file <project>/work/swarm/dashboard-runtime.json`. All data stays local on `127.0.0.1` under `work/swarm/` with UI room layouts cached in browser storage.

## Development and release

Run core checks from the repository root (layout check requires Node.js; use `python` on Windows):

```sh
python3 factory.py --version
python3 factory.py check
python3 tools/package_release.py --check
python3 -m unittest discover -s tests -p 'test_*.py'
node tests/office-layout.mjs
```

Packaging, checks, and optional browser smoke tests are covered in the [Publishing guide](PUBLISHING.md). Distributed under **Apache License 2.0** ([LICENSE](LICENSE)); bundled **Three.js 0.187.0** is MIT-licensed ([Third-party notices](THIRD_PARTY_NOTICES.md)).
