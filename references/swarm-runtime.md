# 运行原语与工作区隔离

本页说明 Swarm Factory 与原生 `/swarm` 对齐的运行时原语：工作区隔离（`inherit` / `share` / `branch`）、统一控制面 `swarm_ctl.py`、模型保活热切与停滞巡检。具备原生 `swarm` 工具的宿主优先直通宿主原生能力；其他宿主可用本页脚本获得一致语义，并自动向看板推送事件流。

[统一控制面](#统一控制面) · [工作区隔离与落地](#工作区隔离与落地) · [四态生命周期与权限](#四态生命周期与权限) · [模型热切与分叉](#模型热切与分叉) · [停滞巡检](#停滞巡检)

## 统一控制面

`scripts/swarm_ctl.py` 提供与 `/swarm` 一一对应的轻量运行原语，无需预先编写 `plan.json` 即可启动团队，并同步向 `work/swarm/events.jsonl` 写入进度：

```sh
# 命名、查询模型、动态派发（支持 --n 拷贝或 --tasks 分片）
python3 <skill-dir>/scripts/swarm_ctl.py --workspace <project> --run-id <run> title --title "接口重构" --goal "完成拆分与复核"
python3 <skill-dir>/scripts/swarm_ctl.py --workspace <project> --run-id <run> models --suggest model-a model-b --default model-a
python3 <skill-dir>/scripts/swarm_ctl.py --workspace <project> --run-id <run> add --name builder --brief "实现接口" --workspace-mode share --tasks api ui
python3 <skill-dir>/scripts/swarm_ctl.py --workspace <project> --run-id <run> status
```

- **公开发帖与提及唤醒**：`post --sender <member> --text "@builder-1 请查收" [--attach file]` 写入运行消息板和事件流；`waiting` 成员被提及后进入 `working`，`stopped` 成员（如宿主重启后）会被标记复活（`revived: true`），严禁提及已 `killed` 成员。
- **Helper 嵌套派发**：在职 Worker 可通过 `--caller <worker-name>` 拉起自己的 Helper；若调用者本身处于隔离工作区，Helper 默认从该工作区派生。

## 工作区隔离与落地

`scripts/swarm_workspace.py` 提供三种工作区模式，并在 `plan.json` 的 `workspace` 字段和 `swarm_ctl.py add --workspace-mode` 中通用：

| 模式 | 适用角色 | 机制 |
| --- | --- | --- |
| `inherit` | 读者、复核者、串行任务 | 直接共用父工作区，不建副本 |
| `share` | 并发作者（编辑/构建/单测） | 通过 `git worktree` 分配独立工作目录与分支 |
| `branch` | 需要完全独立仓状态的作者 | 通过 `git clone --local` 分配独立克隆 |

**先落地再终止（Land-Before-Kill）**：隔离工作区产出的代码必须先提交并合并回主工作区，才允许 `kill` 或 `cleanup`：

```sh
python3 <skill-dir>/scripts/swarm_workspace.py status --workspace <project> --run-id <run>
python3 <skill-dir>/scripts/swarm_workspace.py land --workspace <project> --run-id <run> --member builder-1
python3 <skill-dir>/scripts/swarm_ctl.py --workspace <project> --run-id <run> kill --name builder-1
```

隔离区存在未提交改动或未合并提交时，`cleanup` 与 `kill` 会拒绝销毁并保护现场（仅显式传 `--force` 时强制清理）；`land` 遇到合并冲突会自动 `git merge --abort` 并返回冲突文件列表。

## 四态生命周期与权限

成员只使用四种运行状态：`waiting`（空闲等待）、`working`（执行中）、`stopped`（已停止/未加载，可被 `@mention` 复活）与 `killed`（永久终止）。

- **`killed` 不可复活**：已终止的成员不能通过 `set-status` 或 `post @mention` 恢复；需要继续工作时用 `add` 分配新名字（1–24 字符 `[a-z0-9_-]`，排除 `all`、`coordinator`、`coordinator-*`）。
- **权限边界与非级联结束**：`coordinator` 可管理自身和所有成员；Worker 仅可调整或终止自己通过 `--caller` 拉起的 Helper（`addedBy == caller`）。终止某成员不会连带杀死它已拉起的 Helper。

## 模型热切与分叉

- **上下文分叉（`fork`）**：`add --fork coordinator` 或 `--fork <member>`（以及 `plan.json` 的 `fork` 字段）记录从协调者或指定成员继承上下文，缺省为全新上下文。
- **保活切模型（`model`）**：配额/容量受限或需要换档时，严禁 `kill` 后重建，应等待目标 Worker 处于 `waiting` 后执行热切，保留完整对话历史与工作区状态：

```sh
python3 <skill-dir>/scripts/swarm_ctl.py --workspace <project> --run-id <run> model --caller coordinator --name builder-1 --to model-b --reason "quota fallback"
```

## 停滞巡检

遇到长时间无回执、疑似死锁或等待恢复时，使用 `monitor` 主动巡检工作区与共享板队列（替代盲等）：

```sh
python3 <skill-dir>/scripts/swarm_ctl.py --workspace <project> --run-id <run> monitor --stall-seconds 300
```

`monitor` 会识别超时卡在 `working` 的成员、未落地的隔离工作区以及共享板中的 `ready` / `stuck`（过期 `sending`、`unknown`、`exhausted`）投递，并给出唯一建议唤醒目标 `nudgeTarget` 与原因清单。
