---
name: swarm
description: 让任何大模型或 agent 宿主用子 agent 分工并行、共享进度和独立复核。用户调用 swarm、要求 swarm 模式、蜂群协作，或要求打开 swarm 看板时使用。
metadata:
  version: "2.1.0"
---

# Swarm

本技能为**宿主无关**的多成员（Subagent）协作与独立验收编排框架。所有规则仅依赖**派发、等待、消息、隔离上下文、共享文件**五项基础能力，底层默认通过统一控制面（`swarm_ctl.py`）与统一事件流（`work/swarm/events.jsonl`）协作，兼容任何支持子 agent 的宿主或大模型（原生 `/swarm`、Antigravity、Claude Code、Codex、ZCode 及自研框架）；无子 agent 时退回[单会话模式](references/solo-mode.md)。

`<skill-dir>` 为本文件所在目录，统一使用 `python3` 执行脚本（Windows 用 `python`）。

## 1. 启动看板与接入事件流

在目标工作区按需执行一条命令。默认统一使用 `--source auto`（通用宿主自动走 `events` 事件流，无需手动加参；仅明确需要时可指定 `--source events|codex`），已有特定宿主兼容性要求时见[可选宿主兼容附录](references/host-adapters.md#可选宿主兼容附录)。

```sh
# 通用启动（默认 --source auto，自动走事件流与默认 root/runId）
python3 "<skill-dir>/scripts/swarm_board.py" start --thread-id "<根成员ID>"
# 若采用静态计划（模式 B），直接登记阶段与成员拓扑
python3 "<skill-dir>/scripts/swarm_board.py" start --thread-id "<根成员ID>" --plan work/swarm/plan.json
# 关闭本工作区当前看板服务
python3 "<skill-dir>/scripts/swarm_board.py" stop
```

启动成功后立即把返回的 `url` 作为可点击链接发到当前聊天，并在最终回复中保留此链接。只要求打开看板时到此完成。日常启动与派发无需预读参考手册或重读全部成员列表；主会话只在按需决策或异常排查时读取对应文档。启动失败时的诊断见[看板指南](references/dashboard.md#启动)。

## 2. 编排模式与分工原则

支持两种互补启动方式，按任务复杂度任选其一，不再区分特定宿主分支：

- **模式 A（轻量动态编排 · 适合敏捷协同）**：任务边界清晰或需要动态追派、`--n` / `--tasks` 批量分片、Worker 自拉 Helper、工作区隔离（`share` / `branch`）、上下文分叉（`fork`）或模型保活热切（`model`）时，使用宿主原生派发能力配合统一控制面：
  - `python3 "<skill-dir>/scripts/swarm_ctl.py" title --title "<标题>" --goal "<目标>"`
  - `python3 "<skill-dir>/scripts/swarm_ctl.py" add --name <成员> --workspace-mode share|branch --role worker|verifier|monitor --brief "<指令>"`
  - 详见[运行原语与工作区隔离](references/swarm-runtime.md)。
- **模式 B（静态计划与门禁 · 适合多波次重交付）**：需强制校验波次依赖、并写防冲突和独立审稿覆盖时，先通过 `swarm_plan.py init/check` 建立并校验 `work/swarm/plan.json`（见[计划契约与门禁](references/plan-schema.md)），再用 `prepare` 生成精读包或用 `swarm_ctl.py from-plan work/swarm/plan.json --wave 1` 一键桥接到控制面运行。

### 职责与上下文原则

- **主会话（`/root` 协调者）**：负责目标澄清、分工、波次推进、异常裁决、`land` 合入监督与最终汇总；只取短回执、状态与证据路径，不抢写一线代码。
- **执行成员（`worker` / `executor`）**：在限定工作区与 `writes` 范围内实现、整合与自测，产出完整产物与报告。并写同一仓库时优先使用 `share`（worktree）或 `branch`（clone）隔离，避免互相覆盖。
- **独立验证者（`verifier` / `reviewer`）**：独立读取受影响范围、验收标准与实测证据。凡涉及产物写入的任务，默认由不同 `owner`、不同子树的成员独立验收。
- **上下文规则**：新建成员默认使用干净上下文（`clean-context`）；仅当明确需要延续上下文时显式传入 `fork`（**严禁让验收者从被审查作者会话 `fork`**）。优先续用同职责、可恢复的既有成员，详见[生命周期与职责复用](references/lifecycle.md#会话生命周期与职责复用)。

## 3. 派发与等待

1. **派发短简报与共享底稿。** 把公共背景和`## 成员约定` 写入 `work/swarm/packet.md`；派发给成员的简报只写职责切片、工作区路径、最小必读清单、验收标准和回报路径。模式 B 下先运行 `prepare --wave <N> --limit 4..8`（使用 `nextOffset` 延续同波次，或 `from-plan --wave <N>` 同步登记控制面与简报文件）。简报结构见[任务拆分指南](references/task-planning.md#任务包与简报)。
2. **按角色精准读取。** 协调者仅读路线图、摘要结论与证据路径；执行者读取指派原件（局部任务可设 `readMode: "focused"`，先读命中片段与关联，不足再展开）；复核者独立打开当前版本的修改产物、实测日志与相关上下文；同一会话复用版本号未变的已读材料。
3. **基于文件与事件推进。** 完成回报保持在五行左右：状态、产物、实测范围、证据路径、阻断项。常规进展写入控制面状态或既有报告；真实跨成员交接、阻塞或需决策时，使用控制面 `post`（`@提及` 唤醒控制消息板）或交接总线 `swarm_bus.py`（带 SHA-256 校验的大件/跨节点交接）。交接方式选择见[交接决策表](references/shared-board.md#选哪种交接方式)。
4. **长等待与停滞巡检规则。** 无可本地推进项时进入宿主原生等待，**正常单次等待超时且无异常信号时直接恢复等待——禁止顺手读成员进度、核对看板或微管理轮询**；仅当连续多次等待超时（超过停滞阈值，默认 300s）、疑有静默卡死，或离线桥正在等待共享板交接时，才运行一次巡检命令定位唯一解卡目标：
   - 控制面停滞 / 未合入工作区 / 卡死队列巡检：`python3 "<skill-dir>/scripts/swarm_ctl.py" monitor --stall-seconds 300`
   - 离线交接队列核对：`python3 "<skill-dir>/scripts/swarm_bus.py" backlog --limit 8`（或 `--notice stuck`）
5. **终止顺序（先合入后清理）。** 对使用 `share` 或 `branch` 隔离的成员，永久终结（`kill`）会删除其工作区并不可复活（注意与仅视觉退场的软解雇 `dismissed` 区分），因此**必须先运行 `swarm_workspace.py land` 将变更并回主工作区，再执行 `swarm_ctl.py kill`**。若被 `kill` 的父成员仍留有在跑的 helper 子树，由协调者接管监督并负责最终合入与清理。

重试必须以新证据为依据；同一失败重复出现时先定位根因。长材料分阶段策略见[长材料与多阶段任务](references/long-tasks.md#长材料与多阶段任务)。

## 4. 复核与交付

1. **绑定当前版本复核。** 独立验收者对照原始目标、验收清单与最新文件/报告版本，给出通过/驳回结论、覆盖范围、问题列表与可核查证据。
2. **缺陷回流原责任人。** 驳回项交原执行者修改；修订后由原复核者仅复核变更单元及相关受影响范围，并在报告中重新签名绑定最新版本；换人复核或上下文失效时重新完整审阅。
3. **长日志采样与终态对账。** 测试或构建日志较长时使用 `python3 "<skill-dir>/scripts/swarm_batch.py" capture --output <日志文件> -- <命令> [参数...]`，仅向主会话返回退出码与日志路径，按失败位置定点读取。收口前：
   - 确认所有隔离工作区无 `unlanded` 变更（`swarm_ctl.py status`）；
   - 模式 B 下运行 `python3 "<skill-dir>/scripts/swarm_plan.py" verify work/swarm/plan.json --state <看板URL|state.json> --receipt` 对账报告与独立性；
   - 文件散列仅证明内容一致，业务逻辑闭环以独立复核实测结论为准。

## 5. 按需阅读索引

仅在遇到对应场景时按需打开，不预先通读：

| 场景 | 文档 |
| :--- | :--- |
| 统一控制面、`share`/`branch` 隔离、`fork`/切模型与 `monitor` | [运行原语与工作区隔离](references/swarm-runtime.md) |
| 任务拆解方法论与模式 A/B 选型 | [任务拆分指南](references/task-planning.md) |
| `plan.json` 字段契约、`check` 门禁、`from-plan` 与 `verify` | [计划契约与门禁](references/plan-schema.md) |
| 宿主工具映射、成员档案及 Codex/ZCode 可选兼容附录 | [宿主适配与兼容附录](references/host-adapters.md) |
| 统一事件流格式与成员/状态语义上报 | [事件协议](references/event-protocol.md) |
| 无子 agent 能力时的单人降级流程 | [单会话模式](references/solo-mode.md) |
| 控制消息板 vs 文件交接总线选型与目录导航 | [共享板选型与导航](references/shared-board.md) |
| 文件递交、SHA-256 校验与投递状态迁移 | [共享板交接总线](references/bus-handoff.md) |
| 工具/验收变更、工作树复用与子代残留处理 | [生命周期与验收](references/lifecycle.md#验收范围与工具变更) |
| 原件清单、精读模式 (`focused`) 与命中索引 | [读取范围与原件](references/reading-scope.md) |
| 固定批次封存、输入冻结与 `context-route` | [批次脚本](references/batch-scripts.md) · [断点与封存](references/batch-review.md) |
| 自然批次重用、断点接续与用量边界 | [自然批次](references/natural-batches.md) · [嵌套接续](references/nested-handoff.md) |
| 看板启停、静态服务与异常排查 | [看板指南](references/dashboard.md) |
| 工厂车间、房间阶段与软解雇 (`dismissed`) 视觉模型 | [动态工作空间](references/hq-office.md) · [阶段与车间](references/hq-stages.md) |
