# 可选宿主唤醒桥与重试机制

本文件记录**可选宿主唤醒桥适配器**的行为约定，隶属于 [host-adapters.md#可选宿主兼容附录](host-adapters.md#可选宿主兼容附录)。仅当运行宿主需要通过后台轮询把离线共享板 `@提及` 自动推回主会话时才涉及本插件；统一控制面日常协作用 `swarm_ctl.py post` 与事件等待即可。

## 唤醒桥与投递职责

- 交接事件由 `swarm_bus.py post` 写入 `work/swarm/board-bus/`（完整投递状态流见 [bus-handoff.md#投递状态](bus-handoff.md#投递状态)）。
- 当宿主桥离线时，发送方只需落盘保存并停止重复通知；恢复在线、释放并发名额或确认持续停滞时，再运行 `swarm_bus.py backlog --limit 8` 核查待处理队列。

## 重试通知

当外置唤醒桥从队列提取待投递通知时，需防止长期卡在中间态或永久丢失通知：

1. **防幽灵占锁（`sending` 超时自愈）**：桥在投递前会把条目标记为发送中并持租约；`swarm_bus.py` 预设 `120` 秒（`SENDING_TIMEOUT_SECONDS`）发送超时阈值。若进程崩掉未回执，超时的 `sending` 条目会自动暴露为 `stuck` 异常态，可由协调者或 `swarm_ctl.py monitor` 检出。
2. **排查卡滞与显式清理**：发现通知迟迟未落入 `received` 时，运行以下命令查看卡住或待处置项，禁止盲目重发同一文本制造重复执行：
   ```sh
   python3 "<技能目录>/scripts/swarm_bus.py" --workspace . --thread-id "<根ID>" --roster-file <roster.json> backlog --notice stuck
   ```
3. **确认不再在途后才可退场 (`retire` / `defer`)**：
   - 若成员已停止且确认无在途派发，协调者带 `--confirm-no-inflight` 调用 `retire`（可带 `--replace-with` 或 `--stopped-receipt`）或 `defer` 延迟提醒；
   - 后续恢复工作时调用 `resume-deferred` 重新放行，禁止直接篡改 `work/swarm/board-bus/` 内部索引文件。
