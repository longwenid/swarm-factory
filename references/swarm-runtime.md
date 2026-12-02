# 运行原语与工作区隔离

本指南定义统一运行时控制面（`scripts/swarm_ctl.py`）与隔离工作区原语（`scripts/swarm_workspace.py`），使任意宿主的协调者都能以一套标准化命令驱动动态增员、`@提及` 唤醒、计划波次桥接、工作区隔离、模型热切与停滞巡检。

## 统一控制面

当宿主原生具备等价 `/swarm` 工具时可直接映射下述动作；不具备时由 `swarm_ctl.py` 在本地落盘协调状态并同步写入 `work/swarm/events.jsonl` 与控制面消息板（`work/swarm/runs/<runId>/board.jsonl`）。

```sh
# 1. 命名目标、查询可用模型、注册动态成员（支持 --n 拷贝或 --tasks 分片）
python3 "<skill-dir>/scripts/swarm_ctl.py" title --title "接口重构" --goal "完成拆分并独立复核"
python3 "<skill-dir>/scripts/swarm_ctl.py" models --suggest model-fast model-pro --default model-fast
python3 "<skill-dir>/scripts/swarm_ctl.py" add --name worker --tasks "模块 A" "模块 B" \
  --workspace-mode share --role worker --brief "实现并单测分配模块"

# 2. 也可将静态 plan.json 的指定波次一键桥接到统一控制面运行
python3 "<skill-dir>/scripts/swarm_ctl.py" from-plan work/swarm/plan.json --wave 1

# 3. 成员或协调者通过控制面消息板 @提及 唤醒与续传（或 @all 广播）
python3 "<skill-dir>/scripts/swarm_ctl.py" post --sender coordinator --text "@worker-1 请补充边界测试"
```

> 控制面消息板 `swarm_ctl.py post` 用于运行时 `@提及` 唤醒与轻量协同指令；需附带 SHA-256 校验、长件落盘投递回执或离线宿主桥排队时，使用 `swarm_bus.py`（见 [shared-board.md#选哪种交接方式](shared-board.md#选哪种交接方式) 与 [bus-handoff.md](bus-handoff.md)）。

## 工作区隔离与落地

并发执行成员修改同一仓库时，必须在 `add` 或 `plan.json` 中显式声明工作区隔离模式（避免互相覆盖脏工作区）：

| 模式 | 隔离实现 | 适用场景 | 退出前动作 |
| :--- | :--- | :--- | :--- |
| `inherit` | 共用协调者当前工作区 | 只读调研、互不重叠的 `writes` 或串行任务 | 无需合入 |
| `share` | 基于 `git worktree` 创建共享对象库的独立工作目录 | **默认并发开发首选**：低磁盘占用，可独立编译提交 | 先 `land` 再 `kill` |
| `branch` | 克隆完整本地仓库并检出独立分支 | 需完全隔离 Git 对象/配置或破坏性分支实验 | 先 `land` 再 `kill` |

工作树产出验收合格后，先合并回主工作区，再释放资源：

```sh
# 查看是否有未合入改动或超前提交
python3 "<skill-dir>/scripts/swarm_workspace.py" status --workspace . --run-id default
# 干净合入目标成员改动（自动校验冲突并合入主分支）
python3 "<skill-dir>/scripts/swarm_workspace.py" land --workspace . --run-id default --member worker-1
```

## 控制态生命周期与权限

必须区分**控制面 4 态生命周期**与**事件流瞬时遥测状态**（完整对照见 [event-protocol.md#事件类型](event-protocol.md#事件类型)）：

- **控制面 4 态**：`waiting`（待命可 `@提及` 零成本唤醒或热切模型）、`working`（运行中）、`stopped`（休眠可被 `@提及` 复活）、`killed`（**永久终结且不可复活**，删除隔离工作区并从看板视觉转为 `stopped` + `dismissed` 离岗状态，详见 [hq-office.md#招聘在职与解雇](hq-office.md#招聘在职与解雇)）。
- **权限矩阵**：只有 `coordinator` 可以 `title` 与 `kill` 任意成员；`worker` 可通过 `add --caller <自身名称>` 拉起自己的 Helper 并报告回父节点，且仅可切换或 `kill` 自己添加的 Helper；`kill` 对下属为**非级联操作**——保留在跑 Helper 未保存成果，并由 `coordinator` 自动接管其存活子树监督与最终 `land` / `kill` 收口。
- **先落地再终结（Land-Before-Kill）**：`swarm_ctl.py kill` 默认拦截未 `land` 的 `share`/`branch` 工作区，必须先合入后再清理（除非显式 `--force` 放弃改动）。

## 模型热切与分叉

- **保活热切模型**：仅当成员因限流、配额不足、任务复杂度跃升或用户明确要求时，在成员处于 `waiting` 态通过 `swarm_ctl.py model --name <成员> --to <新模型> --reason "<原因>"` 原地切换，保留完整历史对话；禁止通过 `kill` 再 `add` 模拟换模型。
- **上下文分叉 (`fork`)**：新建成员默认使用 `clean-context` 隔离先验偏差；只有明确需要延续前序调试或调研上下文时，才可显式传入 `--fork coordinator|<成员名>`。**严禁任何 `verifier` / `reviewer` 从被审查作者会话 `fork`**。

## 停滞巡检

仅当连续多次等待超时超过停滞阈值（默认 300s）、疑有成员静默卡死、或怀疑存在未合入工作区/总线积压时，运行一次监控巡检（普通单次长等待超时直接恢复等待，禁止高频轮询）：

```sh
python3 "<skill-dir>/scripts/swarm_ctl.py" monitor --workspace . --run-id default --stall-seconds 300
```

`monitor` 返回 `stalled`、`nudgeTarget`（优先锁定唯一停滞成员、卡死队列或待合入收口的 `coordinator`）、`unlandedWorkspaces` 与 `busStuck`。
