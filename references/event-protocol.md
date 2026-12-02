# 统一事件协议 (events.jsonl)

本协议是**所有宿主接入 Swarm HQ 看板与控制面遥测的唯一标准格式**。默认写入工作区 `work/swarm/events.jsonl`（换行分隔 JSON，追加写且由 `swarm_events.py` 通过文件锁并发保护）。极少数特定宿主的历史日志直读或用量兼容适配见 [host-adapters.md#可选宿主兼容附录](host-adapters.md#可选宿主兼容附录)。

统一使用 `python3` 调用 `<技能目录>/scripts/swarm_events.py` 追加事件；看板端通过 `swarm_board.py start --source events --thread-id "<根成员ID>"` 实时消费。

## 事件类型

每条事件均建议包含 `ts`（UTC ISO-8601）、`type`、`id`（成员 ID），以及用于多任务并发隔离的 `rootId` 与 `runId`。

### 1. `member`（成员声明与树关系）

| 字段 | 说明 |
| :--- | :--- |
| `id` | 成员唯一 ID（根节点与 `--thread-id` 一致） |
| `parent` | 直接父节点 ID；省略且角色为 `worker` / `verifier` / `monitor` 时看板自动归入当前根成员 |
| `path` | 显式声明层级路径（如 `/root/alice` 或 `/root/dev/helper`），未传时按 `parent` 推断 |
| `name` / `nickname` | 显示名称 / 舞台昵称 |
| `role` | 成员角色，见下表映射关系 |
| `model` / `effort` | 模型名称与推理档位 |
| `workspaceMode` / `workspacePath` / `fork` | 工作区隔离模式（`inherit` \| `share` \| `branch`）、实际工作区路径及上下文分叉来源 |
| `brief` | 简短任务摘要（不超过 500 字符） |

**跨层角色枚举对照**：

| 所属层 | 主控 | 研发/执行成员 | 独立验收成员 | 停滞巡检成员 |
| :--- | :--- | :--- | :--- | :--- |
| 控制面 (`swarm_ctl.py`) | `root` | `worker` | `verifier` | `monitor` |
| 静态计划 (`plan.json`) | `/root` | `executor` | `reviewer` | — |
| 事件流 (`events.jsonl`) | `coordinator` | `worker` | `verifier` | `monitor` |

### 2. `status`（生命周期态 vs 事件遥测态）

必须区分**控制面生命周期状态**与**事件流瞬时/命令遥测状态**：

- **控制面 4 态生命周期**（参见 [swarm-runtime.md](swarm-runtime.md)）：
  - `working`：正在执行任务或被 `@提及` 唤醒。
  - `waiting`：本轮完成，挂起待命，保留对话与工作区，可被 `@提及` 零成本唤醒或使用 `swarm_ctl.py model` 热切模型。
  - `stopped`：宿主休眠或暂未加载（仍可通过 `post` `@提及` 复活并切回 `working`）。
  - `killed`：永久终止并销毁隔离工作区，**不可复活**；看板收到 `killed` 时将该成员展示为 `status="stopped"` 且视觉标记 `employment="dismissed"`，避免破坏既有看板枚举契约。
- **事件流追加遥测态**：
  - `completed`：单次命令（如 `wrap` 退出码 `0`）或某轮动作顺利完结。
  - `error`：工具或命令运行失败（如 `wrap` 非零退出码），`task` 建议附带错误摘要与退出码。

### 3. `message`（进展与交接消息）

- 字段：`id`（发送方）、`to`（目标成员 ID 数组）、`kind`（`message` | `assignment` | `result` | `tool` | `status`）、`text`（上限 5000 字符）。
- 长报告、完整测试日志或代码差异写入文件，事件流仅保留 3–5 行核心结论与文件/行号指针。

### 4. `usage`（Token 与轮次核算）

- 字段：`id`、`input`、`cached`、`output`、`turns`（均非负整数）、`source`（`provider` 表示接口真实返回，`estimate` 表示宿主估算）。
- 优先由支持计量接口的运行期直接写入 `--source provider`；特定宿主本地计数器兼容逻辑参见 [host-adapters.md#可选宿主兼容附录](host-adapters.md#可选宿主兼容附录)。

## 自动上报

对于耗时验证命令、测试或构建脚本，推荐用 `swarm_events.py wrap` 一步包办状态起止与结果回传：

```sh
python3 "<技能目录>/scripts/swarm_events.py" --workspace . --root-id "<根ID>" --run-id "<runId>" \
  wrap --id "<成员ID>" --task "运行单测" -- python3 -m unittest discover -s tests
```

`wrap` 会在启动前上报 `status=working`，执行完原样返回子进程退出码，并根据退出码自动写入 `completed` 或 `error` 状态事件与一条 `kind=result|status` 短消息（追加 `--no-message` 可静默仅发状态）。
