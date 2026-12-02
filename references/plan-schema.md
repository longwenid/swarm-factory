# 任务计划契约与门禁 (plan.json)

本文件是 `work/swarm/plan.json` 的静态契约、校验闸门与统一控制面衔接的唯一事实源（SSOT）。拆分方法论见 [task-planning.md](task-planning.md)，运行时动态控制面见 [swarm-runtime.md](swarm-runtime.md)。

所有计划校验与准备命令统一使用 `python3` 调用 `<技能目录>/scripts/swarm_plan.py`。

## 任务卡

`plan.json` 由顶层字段与 `tasks` 数组构成：

| 顶层字段 | 说明 |
| :--- | :--- |
| `goal` | 本轮 Swarm 的总目标（非空字符串） |
| `packet` | 共享任务包路径，默认 `work/swarm/packet.md` |
| `stages` | 有序阶段列表，每项含 `id` 与 `title` |
| `models` | 可选，按角色映射默认模型（如 `{"executor": "...", "reviewer": "..."}`） |
| `profiles` | 可选，按角色映射宿主成员档案名 |
| `tasks` | 任务卡数组，决定波次拓扑与文件所有权 |

每张任务卡字段如下：

| 字段 | 必填 | 说明 |
| :--- | :---: | :--- |
| `id` | 是 | 任务唯一标识（文件名安全字符，用于材料索引与报告命名） |
| `stage` | 是 | 所属阶段 `id`，必须已声明在 `stages` 中 |
| `owner` | 是 | 归属路径：`/root`（协调者自领）、`/root/<name>` 或 `/root/<parent>/<child>` |
| `brief` | 是 | 简洁行动指令，不含长背景；长背景统一放入 `packet.md` |
| `acceptance` | 是 | 非空字符串列表，定义可观测的通过标准（参见 [lifecycle.md](lifecycle.md#验收范围与工具变更)） |
| `role` | 否 | `executor`（默认，映射控制面 `worker`）或 `reviewer`（映射 `verifier`） |
| `roleLabel` | 否 | 1–40 字符单行角色显示标签 |
| `depends_on` | 否 | 前置任务 `id` 列表，决定波次 DAG |
| `reads` | 否 | 必读文件列表，支持行号范围 hints（如 `src/app.py#10-40`） |
| `readMode` | 否 | `default`（默认）或 `focused`（精读索引裁剪，参见 [reading-scope.md](reading-scope.md)） |
| `keywords` | 否 | 材料检索关键词（仅非 `reviewer` 自动扩搜） |
| `writes` | 否 | 允许写入的文件或目录前缀列表 |
| `reviews` | 否 | `reviewer` 必填或推荐声明其验收的上游有写操作任务 `id` |
| `read_only` | 否 | 布尔值；只读任务设为 `true` |
| `workspace` | 否 | `inherit`（默认）\| `share` \| `branch`（隔离语义见 [swarm-runtime.md](swarm-runtime.md)） |
| `model` | 否 | 单行模型名，覆盖顶层 `models` 默认值 |
| `fork` | 否 | 上下文分叉来源成员名或 `"coordinator"`；**严禁**对 `reviewer` 从被审查作者会话分叉 |
| `report` | 否 | 产出报告路径，默认 `work/swarm/reports/<key>/<task>.md` |

## 派发前闸门

正式派发前，必须在项目根目录执行：

```bash
python3 "<技能目录>/scripts/swarm_plan.py" check work/swarm/plan.json
```

单人自检模式追加 `--solo`（参见 [solo-mode.md](solo-mode.md)）。闸门强制阻断以下错误：

1. **结构与引用合法性**：缺失必填字段、未声明的 `stage`、`depends_on` 存在环或悬空 ID、`role` / `workspace` / `model` / `fork` / `roleLabel` 格式非法。
2. **并写冲突检测**：同一波次中，使用共享工作区（`inherit` 或同路径隔离副本）的任务若声明重叠 `writes` 路径则直接报错；跨目录并行改动需拆波次或开启 `share`/`branch` 隔离。
3. **工作区越界防护**：`reads`、`writes`、`report` 路径不得通过 `..` 或绝对路径逃逸工作区根目录。
4. **独立验收守卫**：凡声明 `writes` 的 `executor` 任务，非 `--solo` 下必须有独立 `reviewer` 在 `reviews` 中覆盖；且 `reviewer` 不得与被审任务共用同一 `owner` 或父子同子树（防止自产自审），也不得拥有重叠 `writes`。
5. **共享约束提示**：若 `packet.md` 缺少 `## 成员约定` 小节，`check` 会给出告警，提示成员规则尚未注入背景包。

## 准备与统一控制面衔接

| 命令 | 用途 |
| :--- | :--- |
| `python3 "<技能目录>/scripts/swarm_plan.py" init --goal "<目标>"` | 生成初始 `work/swarm/plan.json` 与 `work/swarm/packet.md` 骨架 |
| `python3 "<技能目录>/scripts/swarm_plan.py" prepare work/swarm/plan.json --wave 1 --offset 0 --limit 4` | **派发前首选准备命令**：校验计划、生成 `work/swarm/materials/` 精读索引，并按限额（1–8）输出紧凑简报与路由路径 |
| `python3 "<技能目录>/scripts/swarm_ctl.py" from-plan work/swarm/plan.json --wave 1` | 将已通过闸门的波次桥接到统一运行时控制面，批量建工作区、写简报、写事件流并复用活跃成员 |
| `python3 "<技能目录>/scripts/swarm_plan.py" brief work/swarm/plan.json --task <id>` | 打印单张任务卡的派生简报（`focused` 模式要求先运行过 `prepare`） |
| `python3 "<技能目录>/scripts/swarm_plan.py" resolve-route <route_file> --state <board_url\|state.json>` | 将脱敏外置路由解析为宿主真实成员 ID，避免把底层成员表回灌协调者上下文 |
| `python3 "<技能目录>/scripts/swarm_plan.py" members work/swarm/plan.json --thread-id <rootId>` | 生成供看板读取的阶段/成员元数据 `dashboard-members.json` |
| `python3 "<技能目录>/scripts/swarm_plan.py" verify work/swarm/plan.json --state <board_url\|state.json> --receipt` | 收口对账：校验任务产出报告、独立审稿关系与成员事件归属 |

> 若宿主具备原生 `/swarm`（或等价 `add` / `post` 工具）且团队通过 `from-plan` 协同，`from-plan` 会为每个非 `/root` 任务创建 `work/swarm/runs/<runId>/briefs/<member>.md`，并在 `coordinatorTasks` 中返回需由协调者亲自完成的任务；跨波次复用同一 `owner` 时自动更新状态并追加 `@<member>` 指派消息，无需重复建人。

## 执行中重排与对账

- **范围变更与重排**：中途需要拆分大任务、补充紧急性复核或取消冗余任务时，先更新 `work/swarm/plan.json` 并重新执行 `swarm_plan.py check`；已完成波次的 `work/swarm/reports/` 报告保留不动，仅用下一波次或新成员承接新增任务。
- **隔离工作区收口对账**：若任务使用了 `share` 或 `branch` 模式，在标记最终验收通过与执行 `swarm_ctl.py kill` 前，必须先运行 `swarm_workspace.py land` 合入代码并通过 `swarm_ctl.py status` 确认无 `unlanded` 变更，最后执行 `swarm_plan.py verify` 完成终态对账。
