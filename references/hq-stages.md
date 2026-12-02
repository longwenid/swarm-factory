# 环节与成员归属

每个 `stage` 在看板上映射为一间像素车间，`owner` 的层级路径决定成员在工作空间中的部门归属与父子连线。

## 环节与成员归属

- **阶段 (`stages`)**：`plan.json` 中的 `stages` 数组或 `swarm_ctl.py add --stage <id>` 决定有哪些工作车间；未分配任务但已声明的阶段保持为空车间展示。
- **层级路径 (`path`)**：协调者固定在 `/root`（主控室）；直属子成员为 `/root/<name>`；`worker` 拉起的 Helper 为 `/root/<worker>/<helper>`，以此类推形成嵌套任务树。
- **跨层角色一致性**：`executor`/`worker`、`reviewer`/`verifier`、`monitor` 统一在事件流中保留真实 `role` 与 `parentId`；若事件缺省 `parent` 但角色属于 `worker` / `verifier` / `monitor`，看板会自动挂载到当前 `rootId` 下，防止成为悬浮孤儿节点。

### 排查成员归属

若发现成员未出现在预期车间或未挂在父节点下：

1. 检查事件流中该成员的 `rootId`、`runId` 是否与主会话一致，避免被多个并发 `runId` 隔离到不同运行窗口。
2. 检查 `member` 事件是否显式传了 `parent` 或 `path`；`swarm_ctl.py status` 可直接核对控制面实际登记的 `path`、`parent` 与 `addedBy`。
3. 检查静态计划是否运行过 `swarm_board.py start --plan ...` 或 `swarm_plan.py members` 同步 `dashboard-members.json`；若中途改动过阶段划分，重跑一次 `start --plan` 即可刷新映射。

成员之间的运行时通信请按 [shared-board.md#选哪种交接方式](shared-board.md#选哪种交接方式) 选用控制消息板 `swarm_ctl.py post` 或文件交接总线 `swarm_bus.py`，不再假设特定宿主消息 API。
