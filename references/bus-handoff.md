# 共享板交接与原生派发

本文件规范跨成员文件交接总线 `scripts/swarm_bus.py`（存储于 `work/swarm/board-bus/`）。日常轻量 `@提及` 唤醒优先使用统一控制面 `swarm_ctl.py post`；仅当需要 SHA-256 校验、持久化投递回执或离线宿主桥队列时才启用本交接总线（选型对比见 [shared-board.md#选哪种交接方式](shared-board.md#选哪种交接方式)）。

## 发布与读取

统一使用 `python3` 调用 `<技能目录>/scripts/swarm_bus.py`。

### 发布交接文件

1. 先把交接的正文或产物写入工作区具体文件，然后将简明附言写入文本文件 `--text-file`。
2. 调用 `post` 发布事件与 `@提及`（可附带 `--attach` 自动记录文件 SHA-256 校验值；传入 `--client-id` 可确保重试幂等）：
   ```sh
   python3 "<技能目录>/scripts/swarm_bus.py" --workspace . --thread-id "<根ID>" --roster-file <roster.json> \
     post --sender "<发送方ID>" --text-file <note.txt> --mention "<目标成员>" [--attach <文件>] [--native-dispatch]
   ```

### 投递状态

| 状态 | 含义 | 后续动作 |
| :--- | :--- | :--- |
| `queued` | 事件已写入总线磁盘与 SQLite 待办索引 | 等待目标读取、控制面唤醒或宿主桥接管 |
| `sending` | （中间租约态）外置宿主桥已取出通知并正在推送 | 超过 `120` 秒未落入下一态时自动暴露为 `stuck`（见 [host-bridge.md#重试通知](host-bridge.md#重试通知)） |
| `dispatched` | 宿主原生派发/唤醒调用已返回成功 | 等待目标成员拉取交接内容并确认收到 |
| `received` | 目标成员已读完对应交接件并通过 `ack` 回执确认 | 该投递条目结清出队 |

### 读取交接与确认状态

- **接收方拉取与确认**：通过 `inbox --member "<成员ID>" --limit 10` 分页读取与自己相关的交接事件（按指引打开附带文件并验证散列），读取完毕立即执行：
  ```sh
  python3 "<技能目录>/scripts/swarm_bus.py" --workspace . --thread-id "<根ID>" --roster-file <roster.json> \
    ack --event <eventId> --target "<成员ID>" --status received
  ```
- **仅看积压概览**：停滞或名额腾出时调用 `backlog --limit 8` 或 `backlog --notice stuck` 定位阻塞条目。

## 原生派发

### 认领与派发回执

- 对直接拥有的在运行/待命子成员，必要修订优先通过宿主原生**消息/续派能力 (`message`)** 或 `swarm_ctl.py post` `@提及` 唤醒继续推进；
- 需要全新干净上下文的自然批次（如换新负责人或独立审查者），由真实父节点使用宿主的**派发能力 (`spawn` / `clean-context`)** 创建新身份，不能把所有 `queued` 事件机械转成旧成员续聊；
- 若在 `post` 时显式声明了 `--native-dispatch`（原子认领直接子节点的原生派发租约），随后在原生派发失败或确认取消时应写回状态：派发成功改 `ack --status dispatched`，取消或回滚则调用 `release-native --event <id> --target <target> --sender <sender>` 释放租约。

### 认领过期与释放

`--native-dispatch` 默认持短时租约（上限 `MAX_NATIVE_LEASE`）；超时未升级为 `dispatched`/`received` 时锁自动失效，允许后续控制流安全接管。

### 退场后的结清与替换

若待交接目标成员已自然停机或被永久终止（`killed`），且父节点确认已无在途调用：

```sh
python3 "<技能目录>/scripts/swarm_bus.py" --workspace . --thread-id "<根ID>" --roster-file <roster.json> \
  retire --event <eventId> --target <旧成员ID> --owner <当前父节点> --reason "<原因>" --confirm-no-inflight [--replace-with <新成员ID>] [--stopped-receipt <receipt.json>]
```

### 限量对账与延期

- 并发名额满或需推迟响应时，用 `defer --event <id> --target <target> --owner <root-or-parent> --reason <why> --confirm-no-inflight` 记录延期；
- 名额释放后调用 `resume-deferred --event <id> --target <target> --owner <root-or-parent> --confirm-no-inflight` 恢复投递资格，桥在线或下次对账时自动重新检出；
- 宿主调用结果不明确时，始终通过 [host-bridge.md#重试通知](host-bridge.md#重试通知) 核实状态后再决定重发还是结清，避免制造双写幻觉。
