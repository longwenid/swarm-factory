---
name: swarm
description: 让任何大模型或 agent 宿主用子 agent 分工并行、共享进度和独立复核。用户调用 swarm、要求 swarm 模式、蜂群协作，或要求打开 swarm 看板时使用。
metadata:
  version: "1.8.0"
---

# Swarm

## 1. 启动看板

在目标工作区按当前情况执行一条命令。`<skill-dir>` 为本文件所在目录。

```sh
# 用户给了计划路径，直接把实际路径传给 --plan
python3 "<skill-dir>/scripts/swarm_board.py" start --plan work/swarm/plan.json
# 尚无计划，或只要求打开看板
python3 "<skill-dir>/scripts/swarm_board.py" start
```

Codex 自动使用当前聊天身份。成功后立即把 `url` 作为可点击链接发到当前聊天，最终回复保留此链接。只要求打开看板时到此完成。`registration.status` 为 `registered` 时，直接用下节的 `prepare` 派发；为 `pending` 时，计划就绪后重跑带 `--plan` 的命令。日常启动与派发无需预读计划正文、指南或宿主工具目录，也无需回读成员名单。主会话按自身任务和异常处理需要读取材料。

其他宿主通过 `--source events --thread-id <真实根成员ID>` 接入已有事件流。启动失败时按错误处理，诊断见[看板指南](references/dashboard.md)。

## 2. 拆分与分工

小任务由主会话直接做。并行任务按产物划分责任人、可写范围、依赖、验收条件和独立复核，可用 `swarm_plan.py init` 建计划。运行 `python3 "<skill-dir>/scripts/swarm_plan.py" prepare <计划路径> --thread-id "$CODEX_THREAD_ID"` 校验并准备当前一组简报；其他宿主传真实根成员 ID。把回执给出的简报路径交给对应责任人。若有 `routeFile`，让宿主适配器在本地取完整值，或用 `resolve-route` 取已有成员的短原生 ID。具备原生 `swarm` 工具的宿主直通原生原语；需要无计划轻启动、`--n`/`--tasks` 分片、Worker 拉 Helper、`workspace: share/branch` 隔离、`fork` 或 `model` 保活热切时使用 `swarm_ctl.py` 与 `swarm_workspace.py`，详见[运行原语与工作区隔离](references/swarm-runtime.md)。复杂拆分和交接见[任务拆分指南](references/task-planning.md)。

在计划中声明全部环节，给每个子成员写一个简短的公开职责名 `roleLabel`，例如「接口实现」「回归复核」。协调者用 `start --plan` 登记分工。执行、通信和等待使用宿主已有的子 agent 能力，遵循其并发、模型、权限和停止约束。仅实际派发后报告已使用协作。宿主缺少子 agent 能力时采用[单会话模式](references/solo-mode.md)并说明限制。

- **主会话**：目标、分工、依赖、异常决策、最终汇总；只取短回执和必要证据。
- **执行成员**：各自范围内的实现、整合和完整报告；按计划声明的范围读取原件与必要关联；按依赖与写入范围组成最小团队；重叠写入串行，或隔离后指定整合者。
- **独立复核者**：独立于所审范围的实现与整合；按验收范围和产物版本安排，并发满时分批。

优先续用同职责、上下文相关且可恢复的成员；确有独立性或并行收益时再建新身份，用 `clean-context` 提供干净上下文。成员归属以宿主的任务树为准。详见[生命周期与职责复用](references/lifecycle.md#会话生命周期与职责复用)。

## 3. 派发与等待

1. **父节点派发任务包。** 原件就绪后用 `prepare` 生成该组的材料清单和简报。按空闲名额设 `--limit`，同波后续使用回执的 `nextOffset`，下一波在依赖确实完成后用 `--wave`。成员直接打开简报和任务包，按其中的目标、范围、验收和回报路径执行。背景与成员约定放在共享任务包里，支持成员档案的宿主按角色选用档案。格式见[任务包](references/task-planning.md#任务包与简报)，档案见[成员档案](references/host-adapters.md#成员档案)。
2. **按角色读取。** 协调者读材料路径、版本、验收结论和证据位置。执行者默认读清单中的完整原件。局部验收明确到具体范围时，父节点可在计划中指定 `readMode: "focused"`；成员先读这些单元和关联材料，证据不足再展开原件。清单外检索用命中索引定位原件。复核者独立完整读取受影响范围与必要关联。原件、截图和完整报告由负责判断的成员直接打开，主控以版本、结论和证据位置决定下一步。同一会话复用版本未变的已读材料。
3. **通过宿主事件交付。** 完成回报约五行：状态、产物、实测范围、证据、阻断。常规进度写入已有文件；真实交接、阻塞、范围变化或需决定时才发消息。文件递交与跨成员路由用[共享板](references/bus-handoff.md)。
4. **父节点收齐结果。** 无可推进的工作时用宿主允许的长事件等待，超时无新事件或疑似卡滞时，可用 `swarm_ctl.py monitor` 主动巡检工作区停滞与卡死队列定位唯一解卡目标；普通等待阶段续等前不读进度、不核对看板、不更新清单，短轮询不替代长等待；阶段交接前确认未完成节点的订阅与恢复路径。若桥离线且任务在等共享板交接，恢复、腾出名额或一次长等待超时时用 `backlog --limit 8`（或 `--notice stuck`）核对待处理项。用户要求停止时停止执行并保留产物，终止隔离区成员前先执行 `land` 合并改动。

重试以新证据为依据，同一失败反复出现先定位原因。长材料与多阶段见[长材料与多阶段任务](references/long-tasks.md#长材料与多阶段任务)。

## 4. 复核与交付

1. **对照当前版本复核。** 复核者拿到原始需求、验收标准、当前产物与报告位置，完整审阅并报告范围、版本、问题与结论。
2. **修订后复验。** 缺陷交原责任人修订。原复核者可沿用自己已读的版本，重读变更单元及必要关联，重签当前版本。新复核者、关联不明或上下文丢失时重新获取完整材料。旧批准与失败证据留档。
3. **按证据交付。** 主会话核对当前版本的独立结论和未决项。测试或日志可能很长时用 `python3 <skill-dir>/scripts/swarm_batch.py capture --output <新的日志文件> -- <程序> [参数...]`，收退出状态和证据路径。失败或有分歧时，按失败项、文件与行号定点读。成员对账用 `swarm_plan.py verify <计划> --state <看板地址> --receipt`。未完成则保持待验收。散列只证明机械一致，业务结论以实际复核为准。

## 5. 按需阅读

只在遇到对应场景时打开，不预先通读。

| 场景 | 文件 |
| --- | --- |
| 接入一个新的宿主或模型、安装 ZCode 成员档案 | [宿主适配](references/host-adapters.md) · [成员档案](references/host-adapters.md#成员档案) |
| 统一控制面、`share`/`branch` 隔离、`fork`/切模型与停滞巡检 | [运行原语与工作区隔离](references/swarm-runtime.md) |
| 原件清单、完整检索索引与角色分工 | [读取范围与原件](references/reading-scope.md) |
| 非 Codex 宿主上报进度 | [事件协议](references/event-protocol.md) |
| 宿主没有子 agent 能力 | [单会话模式](references/solo-mode.md) |
| 选用哪种交接方式 | [交接决策表](references/shared-board.md#选哪种交接方式) |
| 文件递交、提及、投递状态 | [共享板交接](references/bus-handoff.md) |
| 工具变更、验收范围 | [生命周期与验收](references/lifecycle.md#验收范围与工具变更) |
| 批次闭合后续用或换主会话 | [自然批次](references/natural-batches.md) |
| 冻结输入、封存、`context-route` | [批次脚本](references/batch-scripts.md) · [断点与封存](references/batch-review.md) |
| 嵌套负责人换批、用户暂停后接续 | [嵌套接续](references/nested-handoff.md) |
| 统计用量或消耗实验 | [统计用量](references/batch-review.md#统计用量) · [用量评估边界](references/natural-batches.md#用量评估边界) |
| 提及自动唤醒（仅 Codex） | [宿主唤醒桥](references/host-bridge.md) |
| 房间、工位、招聘解雇画面 | [动态工作空间](references/hq-office.md) |
