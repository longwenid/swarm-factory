# Swarm Factory

English · [简体中文](README.md)

A host-agnostic skill for coordinating subagents on work that benefits from clear ownership and independent review. Any LLM agent host can use it: Codex, Antigravity, Claude Code or your own framework. Use it to split a feature across modules, investigate several questions in parallel, or have a separate reviewer check a deliverable. **Swarm HQ** is the companion local dashboard.

Inspired by the Gemini Swarm workflow. The rules depend only on a few capabilities (spawn, wait, message, clean context, shared files), so each host maps its own tools to them; with none of them the skill falls back to a single-session mode.

**Current release · 1.8.0 · 2026-12-02.** Aligned `/swarm` workspace isolation, unified control plane, live model switching and stall monitoring, plus core bus, event, usage and gate fixes. [Release notes](docs/releases/v1.8.0.md) · [Changelog](CHANGELOG.md)

## Install and use

You need **Python 3.10+** and Git. Collaboration needs the host's subagent tools, or the single-session fallback. The dashboard reads Codex session logs or a host-neutral event feed and uses bundled Three.js. Its 3D view requires a WebGL-capable browser.

Clone the repository outside the skill discovery directories. The installer creates a snapshot from the release allowlist and points the local `swarm` skill to it. Run the installer again after updating the source.

```sh
git clone 'https://github.com/<owner>/<repo>.git' /path/to/skills/swarm-factory
python3 /path/to/skills/swarm-factory/tools/package_release.py --install-local
```

Invoke the skill with your host's skill mechanism (in Codex, `$swarm`). Other hosts: point the coordinator at `SKILL.md` and map the tools with the [host adapters](references/host-adapters.md).

```text
$swarm Implement this feature, split independent work, and review the deliverables before handoff.
$swarm Investigate these questions and save a report with supporting evidence.
$swarm Open the dashboard.
```

## Supported hosts

| Capability | Codex | Antigravity | Claude Code | Other |
| --- | --- | --- | --- | --- |
| Spawn and wait | `spawn_agent`, `wait_agent` | `invoke_subagent` | Task tool | framework subagents |
| Progress for the dashboard | session logs | event feed | event feed | event feed |

The examples are illustrative; use whatever tools your host provides. Non-Codex hosts report progress with `scripts/swarm_events.py`, and the board reads it with `--source events`. [Host adapters](references/host-adapters.md) · [Event protocol](references/event-protocol.md) · [Single-session mode](references/solo-mode.md)

## How collaboration works

1. **Plan the split.** Before the first dispatch, the main chat clarifies the goal and acceptance criteria, cuts tasks by deliverable, orders them into dependency waves, declares every stage up front and checks the plan with `scripts/swarm_plan.py`. [Task planning guide](references/task-planning.md)
2. **Assign work.** The main chat chooses workers based on dependencies and file ownership and arranges independent review around the agreed acceptance criteria.
3. **Hand off evidence.** Workers save complete deliverables and reports to files. The main chat waits for native events and handles decisions, blockers and completion using short updates and file paths.
4. **Review the current version.** Independent reviewers read the actual materials. After a revision, the original reviewer rechecks the affected scope and binds their approval to the current version.

The detailed workflow covers teammate reuse, event waits, safe handoffs and usage accounting. Optional batch scripts can freeze inputs, bind reviews to a version and seal deliverables. [Skill instructions](SKILL.md) · [Batch commands](references/batch-scripts.md#固定批次脚本)

## Swarm HQ dashboard

Swarm HQ shows activity, members, relationships and the shared message board for a selected session and its subagents. The control room comes first in the pixel factory, followed by one workshop per workflow stage. Workstations stay available for reuse when a member leaves.

From the project directory, run `python3 <skill-dir>/scripts/swarm_board.py start --plan work/swarm/plan.json` to get the dashboard URL and member registration result. If the plan is still being drafted, omit `--plan` to get the URL, then run the same command with the plan when it is ready. The coordinator shares the link before dispatch and includes it in the final reply. [Dashboard guide](references/dashboard.md)

![Factory dashboard in day mode with the team roster, control room and three pixel-art workshops](docs/images/factory-overview.jpg)

### Start the dashboard manually

To monitor the skill repository itself, run these commands from its root.

```sh
python3 factory.py check
python3 factory.py serve --thread-id 'REAL_ROOT_CHAT_ID' --port 54267
```

For another project, pass its workspace explicitly.

```sh
python3 /path/to/skills/swarm-factory/scripts/swarm_board.py serve \
  --workspace /path/to/your/project --thread-id 'REAL_ROOT_CHAT_ID' --port 0 \
  --runtime-file /path/to/your/project/work/swarm/dashboard-runtime.json
```

Use the actual main chat ID and open the URL printed by the service. The default address for `factory.py serve` is [the local dashboard](http://127.0.0.1:54267/). With `--port 0`, the service selects a free port. If you omit `--thread-id`, verify the chat selected from local configuration or discovered for the workspace. Use `--since` with an ISO timestamp for a specific time window. Keep the service session running and use Ctrl+C in that session to stop it.

### Data and delivery states

- **Local data.** The service binds to `127.0.0.1`. Native records are read-only and stay local. Shared-board files live under the workspace's `work/swarm/` directory, while room and workstation inventory is cached in the browser.
- **Delivery states.** `queued` means the handoff was saved, `dispatched` means the native dispatch call succeeded, and `received` means the member read and acknowledged it. An online Codex host bridge forwards mentions to the coordinator. Offline mentions stay queued. [Shared board and host bridge](references/shared-board.md)

## Development and release

Run the core checks from the repository root. The layout check also requires Node.js. On Windows use `python` in place of `python3`.

```sh
python3 factory.py --version
python3 factory.py check
python3 tools/package_release.py --check
python3 -m unittest discover -s tests -p 'test_*.py'
node tests/office-layout.mjs
```

The checks cover packaging, batch consistency, stage assignment and office geometry. The publishing guide covers optional browser checks, packaging and release steps. [Publishing guide](PUBLISHING.md)

This project is distributed under the **Apache License 2.0** (see [LICENSE](LICENSE)). The bundled **Three.js 0.187.0** is distributed under its MIT license. [Third-party notices](THIRD_PARTY_NOTICES.md)
