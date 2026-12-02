# 宿主适配：让任何大模型接入

Swarm 的规则只依赖几项**能力**，不依赖某个具体产品或模型。宿主（Codex、Antigravity、Claude Code、自研 agent 框架等）把自己的工具映射到这些能力即可接入。

[能力模型](#能力模型) · [常见宿主映射](#常见宿主映射) · [成员档案](#成员档案) · [进度数据从哪来](#进度数据从哪来) · [接入新宿主](#接入新宿主)

## 能力模型

| 能力 | 含义 | 缺失时 |
| --- | --- | --- |
| `files` | 成员共享的工作区读写 | 无法使用，必须具备 |
| `spawn` | 创建子 agent 并交付任务 | 走[单会话模式](solo-mode.md) |
| `wait` | 等待子 agent 完成事件，或在其完成后被通知 | 改为轮询产物文件，或走单会话模式 |
| `message` | 给已存在的成员续派任务或发消息 | 用 `spawn` 新建成员，并只传路径 |
| `clean-context` | 以不带父对话历史的干净上下文创建成员 | 在简报里明确“不要读父对话”，仅传路径 |
| `profile` | 按角色声明成员的工具集与技能清单 | 成员继承主会话的全部工具与技能清单，每次请求都要重发 |
| `shell` | 运行 `scripts/` 下的校验与记录脚本 | 手写 `plan.json` 与事件文件，跳过机械校验并说明 |

最小可用组合：`files` 加 `spawn` 加 `wait`。只有 `files` 时用单会话模式。

## 常见宿主映射

下表是示例，以宿主实际提供的工具为准；规则文档里出现的 `spawn_agent`、`followup_task`、`wait_agent`、`send_message`、`fork_turns` 是 Codex 的叫法，按本表换成对应工具即可。

| 能力 | Codex | Antigravity（原生 / 非原生） | Claude Code | 其他 |
| --- | --- | --- | --- | --- |
| `spawn` | `spawn_agent` | 原生 `swarm` (`add`) / `invoke_subagent` + `swarm_ctl.py add` | Task 工具（子 agent） | 框架自带的子 agent 或函数调用 |
| `message` | `followup_task` / `send_message` | 原生 `@mention` 唤醒 / `send_message` + `swarm_ctl.py post` | 对同一子 agent 续派，或新建 | 视框架而定 |
| `wait` | `wait_agent` | 原生事件唤醒 / 子 agent 完成通知 + `swarm_ctl.py monitor` | Task 调用同步返回 | 回调或轮询产物文件 |
| `clean-context` | `fork_turns="none"` | 原生默认新上下文（支持 `fork`） / 新子 agent 默认独立上下文 | 新子 agent 默认独立上下文 | 新建会话即可 |
| `workspace` / `model` | `swarm_workspace.py` | 原生 `workspace`/`model` / `swarm_workspace.py` + `swarm_ctl.py model` | `swarm_workspace.py` | `swarm_workspace.py` |
| `profile` | 以宿主文档为准 | 以宿主文档为准 | `.claude/agents/*.md` | ZCode：`.zcode/agents/*.md` |
| 进度数据 | 会话日志（`--source codex`） | 原生看板 / 事件流（`--source events`） | 事件流 | 事件流 |

> 提示：在已有原生 `/swarm` 命令的宿主（如 Antigravity）中安装本技能时，可用 `python3 tools/package_release.py --install-local --skill-name swarm-factory` 避免与原生 `/swarm` 名称冲突；统一运行原语见[运行原语与工作区隔离](swarm-runtime.md)。

## 成员档案

成员默认继承主会话的工具表、技能清单和推理档位：每次请求都要重发这些定义，与任务无关的技能清单也跟着进上下文。支持 `profile` 的宿主可以按角色收窄。ZCode 的档案用 `python <skill-dir>/scripts/swarm_plan.py agents` 安装：

- 默认写入当前项目的 `.zcode/agents/`，`--scope user` 写入 `~/.zcode/agents/`；只覆盖带 swarm-factory 标记的自有文件，`--force` 才替换别的文件，`--no-agents-md` 同时停止向成员注入项目 `AGENTS.md`。
- `swarm-executor`（Bash、Read、Edit、Write、WebFetch、WebSearch、TodoWrite）与 `swarm-reviewer`（不含 Edit）：正文只复述技能已有的成员约定（按简报的范围读原件、只写产品范围和指定报告、报告落盘后回信），不再注入技能清单。
- 档案在会话启动时加载：安装后重开会话再派发。在 `plan.json` 顶层写 `profiles: {"executor": "swarm-executor", "reviewer": "swarm-reviewer"}`（或给单个任务写 `profile`），`brief` 会在简报里给出 `subagent_type`，`check` 在档案未安装时报错。
- 成员因此失去 MCP 工具、向用户提问和等待工具等能力，需要这些能力的任务不要用档案。档案不设推理档位：降档是否省耗尚未实测，按[用量评估边界](natural-batches.md#用量评估边界)先测再定。

## 进度数据从哪来

Swarm HQ 看板只需要“成员、状态、消息、用量”四类信息：

- **Codex**：看板可直接读取本机会话日志，成员关系、状态和用量自动生成，不需要额外上报。
- **其他宿主**：由协调者（或每个成员）在关键节点调用 `scripts/swarm_events.py` 追加事件，看板用 `--source events` 读取。格式见[事件协议](event-protocol.md)。
- **ZCode**：进度同样走事件流，但 token 用量不必手写。事件来源的看板直接读取 ZCode 本地的用量记录，把会话及其子会话的用量对应到成员，见[看板指南](dashboard.md#启动)。它只读取会话归属、标题和逐次请求计数，不读消息正文。
- 两种来源共用同一套界面、环节配置（`membersFile`）和共享板；用量只在来源提供时才显示，缺项会在看板提示。

## 接入新宿主

1. 对照能力表，写下本宿主的 `spawn`、`wait`、`message`、`clean-context` 对应工具，支持 `profile` 的宿主一并记下档案目录。缺哪项就按“缺失时”一列降级。
2. 在会话开头让协调者读 `SKILL.md`，把规则里的工具名换成本宿主的工具名；不需要改任何规则正文。
3. 协调者每次派发、状态变化和收到回报时调用 `swarm_events.py`；优先用 `wrap` 或宿主钩子自动上报，见[自动上报](event-protocol.md#自动上报)。
4. 用 `python scripts/swarm_board.py serve --source events --workspace <项目>` 启动看板，`swarm_plan.py verify --state <看板地址>` 可对账计划与成员。
5. 宿主独有的能力（如 Codex 的在线唤醒桥、ZCode 的成员档案）只在对应宿主启用，见[宿主唤醒桥](host-bridge.md)与[成员档案](#成员档案)。

模型本身不受限制：任何能读文件、按文本规则行事并调用上述能力的模型都可以担任协调者、执行者或复核者。独立复核要求不同身份，不要求不同厂商的模型，但换用不同模型能降低相关性错误。
