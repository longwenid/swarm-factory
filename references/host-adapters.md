# 宿主适配与兼容附录

本技能为**宿主无关**编排框架：所有核心流程只依赖统一能力语义与统一控制面（`swarm_ctl.py` + `work/swarm/events.jsonl`）。任何大模型或 Agent 宿主只需按能力表映射自身工具即可运行；仅特定历史宿主需要额外适配时，才启用文末的[可选宿主兼容附录](#可选宿主兼容附录)。

## 能力模型

| 能力 | 便携语义 |
| :--- | :--- |
| **派发 (`spawn`)** | 启动子成员执行切片；默认 `clean-context` 干净上下文，显式 `fork` 时继承目标会话上下文 |
| **工作区隔离 (`workspace`)** | `inherit`（共享主目录）、`share`（同仓独立 Git worktree）、`branch`（独立 clone 分支）；退出前先 `land` 再 `kill` |
| **等待 (`wait`)** | 原生事件长等待，不以频繁短轮询替代；连续超时疑似卡死时用 `swarm_ctl.py monitor` 巡检 |
| **控制消息与总线 (`post` / `bus`)** | 用控制面 `swarm_ctl.py post` 发送 `@提及` 唤醒；用 `swarm_bus.py` 承载大件与跨节点 SHA-256 交接 |
| **模型热切 (`model`)** | 成员等待期间通过 `swarm_ctl.py model` 原地切换模型并保留对话历史，不销毁重建 |
| **事件上行 (`events`)** | 统一调用 `scripts/swarm_events.py` 追加写入 `work/swarm/events.jsonl`，驱动看板实时状态与用量统计 |
| **共享文件 (`shared-files`)** | 通过 `work/swarm/packet.md`、`plan.json`、`reports/` 交付完整内容，聊天回执仅留摘要与路径 |

## 常见宿主映射

不同宿主工具名称不同，能力语义完全等价；按当前宿主实际可用的工具映射下表（若宿主无子 agent 工具，见 [solo-mode.md](solo-mode.md)）：

| 抽象能力 | 原生 `/swarm` | Antigravity | Claude Code | Codex | ZCode / 自研框架 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 派发 (`spawn`) | `swarm` (`action: "add"`) | `invoke_subagent` | Task / Subagent 工具 | `spawn_agent` | 宿主子会话 API |
| 通信 (`message`) | 共享消息板 `@提及` | `send_message` | 消息回传 / 共享文件 | `send_message` | 消息通道 / `swarm_ctl.py post` |
| 等待 (`wait`) | 面板挂起唤醒 | 停止调工具等通知 | 等待子任务返回 | `wait_agent` | 事件循环等待 |
| 上下文分叉 (`fork`) | `fork: "<member>"` | 会话派生参数 / 简报注入 | 分叉会话选项 | `fork_turns` / 会话派生 | 宿主分叉接口或禁用（`clean-context`） |
| 工作区隔离 (`workspace`) | `workspace: share\|branch` | `Workspace: share\|branch` | `isolation: worktree` + `swarm_workspace.py` | 搭配 `swarm_workspace.py` | 搭配 `swarm_workspace.py` |
| 看板数据源 | `events.jsonl` | `events.jsonl` | `events.jsonl` | `events.jsonl` 或[日志兼容](#可选宿主兼容附录) | `events.jsonl` +[用量适配器](#可选宿主兼容附录) |

## 统一接入看板（事件流默认）

所有宿主均以事件流作为主接入路径（格式见 [event-protocol.md](event-protocol.md)）：

1. 启动看板时显式指定 `--source events` 与真实主会话 ID：
   ```sh
   python3 "<技能目录>/scripts/swarm_board.py" start --source events --thread-id "<根成员ID>" [--plan work/swarm/plan.json]
   ```
2. 协调者与成员优先使用 `swarm_ctl.py`（动态维护 `events.jsonl`、`board.jsonl` 与工作区），或在关键节点调用 `swarm_events.py` 上报 `member`、`status`、`message`、`usage` 与 `wrap` 命令。
3. 成员停止后保持等待区可用；需永久回收并清除隔离工作区时执行 `swarm_ctl.py kill`（务必先 `land`）。

## 成员档案

若宿主支持角色预设档案（如 ZCode `.zcode/agents/`），可通过以下命令一键安装与仓库同步的只读/写权限隔离档案，安装后重开会话生效：

```sh
python3 "<技能目录>/scripts/swarm_plan.py" agents --workspace . [--scope workspace|user]
```

默认安装 `swarm-executor`（拥有完整读写与命令能力）与 `swarm-reviewer`（去除 `Edit` 工具，专职独立只读审稿）；若在 `plan.json` 的 `profiles` 或单卡 `profile` 中指定对应档案名，准备阶段会自动在简报中透传 `subagent_type=<档案名>`。档案内部约束仍要求：**审查者严禁从作者会话分叉**。

## 可选宿主兼容附录

以下机制仅为历史宿主提供向后兼容，**不是统一架构的必选路径**；新接入宿主一律采用前文统一事件流与 `swarm_ctl.py` 控制面。

### 1. Codex 会话日志直读与唤醒桥

- **日志直读**：在 Codex 宿主内不带 `--source` 运行 `swarm_board.py start` 时，脚本默认解析 Codex 本地会话树与 `$CODEX_THREAD_ID`，无需手动运行 `swarm_events.py`；但若需要跨控制面的 `share`/`branch`、`from-plan` 与统一状态机，仍建议叠加 `swarm_ctl.py` 或统一使用 `--source events`。
- **唤醒桥插件**：当宿主依赖后台进程轮询 `work/swarm/board-bus/` 将离线 `@提及` 注入主会话时，可启用宿主唤醒桥（状态机、120s 发送超时自愈与投递回执见 [host-bridge.md](host-bridge.md)）。

### 2. ZCode 宿主用量适配器 (`ZCodeUsage`)

- 当通过 ZCode 启动且未设置独立按成员精确上报的 `usage` 事件时，`swarm_board.py` 的 `EventBoard` 可挂载 `ZCodeUsage` 适配器补充读取底层会话累计 Token（按活跃窗口切分计数）。
- 若成员已显式通过 `swarm_events.py usage --source provider` 上报，事件源优先级高于本地估算补充，避免重复统计。
