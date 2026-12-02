# 共享板与协作参考索引

本文件是 L1–L4 参考文档的统一目录索引与交接方式路由网关；所有具体协议与状态定义均以单一事实源（SSOT）文档为准，不在本页重复定义。

## 分层目录

| 层级 | 文档 | 职责（SSOT 范围） |
| :--- | :--- | :--- |
| L0 门面 | [SKILL.md](../SKILL.md) · [README.md](../README.md) | 统一宿主无关编排主流程、模式 A/B 选择与长等待纪律 |
| L1 契约 | [host-adapters.md](host-adapters.md) | 通用能力抽象、宿主映射、ZCode 档案与 Codex/ZCode 可选兼容附录 |
| L1 契约 | [event-protocol.md](event-protocol.md) | `events.jsonl` 标准格式、角色枚举对照、4 态控制 vs 6 态遥测 |
| L1 契约 | [solo-mode.md](solo-mode.md) | 无子 agent 能力时的单会话 `--solo` 降级规范 |
| L1 契约 | [host-bridge.md](host-bridge.md) | 可选外置宿主唤醒桥插件、120s 发送超时自愈与队列治理 |
| L2 规划 | [task-planning.md](task-planning.md) | 拆分方法论、七步流程、环节模板与反模式 |
| L2 规划 | [plan-schema.md](plan-schema.md) | `plan.json` 字段契约、`check` 门禁、`prepare`/`from-plan`/`verify` |
| L2 运行 | [swarm-runtime.md](swarm-runtime.md) | 统一控制面 `swarm_ctl.py`、`share`/`branch` 隔离、`model` 热切与 `monitor` |
| L2 交接 | [bus-handoff.md](bus-handoff.md) | SHA-256 交接总线 `swarm_bus.py`、投递状态机与租约释放 |
| L3 治理 | [lifecycle.md](lifecycle.md) | 成员复用原则、验收范围边界、工具变更重审与子代残留回收 |
| L3 读取 | [reading-scope.md](reading-scope.md) | `reads` 清单、局部精读模式 (`focused`) 与命中检索边界 |
| L3 长程 | [long-tasks.md](long-tasks.md) | 长材料分阶段深读、防上下文膨胀与 5 行低上下文交接约定 |
| L3 批次 | [natural-batches.md](natural-batches.md) · [nested-handoff.md](nested-handoff.md) | 自然批次续用、嵌套负责人换批与用量评估边界 |
| L3 脚本 | [batch-scripts.md](batch-scripts.md) · [batch-review.md](batch-review.md) | 固定批次准备、日志 `capture`、断点重审、可选只读封存与用量统计 |
| L4 看板 | [dashboard.md](dashboard.md) | Swarm HQ 看板启停命令、交互面板与排障指南 |
| L4 看板 | [hq-office.md](hq-office.md) · [hq-stages.md](hq-stages.md) | 像素车间舞台、软解雇 (`dismissed`) vs 强杀 (`killed`)、阶段归属诊断 |

## 选哪种交接方式

| 场景 | 推荐机制 | 核心原因 |
| :--- | :--- | :--- |
| 运行时 `@提及` 唤醒 `waiting`/`stopped` 成员、轻量协调通知 | `swarm_ctl.py post`（控制消息板） | 直接推动控制面状态迁移并写事件流，零哈希校验开销 |
| 需持久化、带 SHA-256 校验、跨节点/离线桥投递的交接件 | `swarm_bus.py post`（文件交接总线） | 强保证内容不篡改、`sending` 租约可追踪、支持 `backlog` 排障（[bus-handoff.md](bus-handoff.md)） |
| 全体成员共享的项目规范、边界约束与公共背景 | `work/swarm/packet.md` | 避免重复在每条简报复制背景导致上下文膨胀 |
| 执行产物、长测试日志与结构化复核报告 | 落盘到工作区源码或 `work/swarm/reports/` + 5 行回执 | 聊天窗口与事件流只传路径、结论与关键证据位置 |
| `share` / `branch` 隔离分支写出的代码交付 | `swarm_workspace.py land` | 必须在 `kill` 前将隔离改动干净合入主工作区 |

## 投递状态

共享文件交接总线（`swarm_bus.py`）的完整投递状态流（`queued` → `dispatched` → `received`，以及 `sending` 120s 超时自愈与 `stuck` 排查），统一以 [bus-handoff.md#投递状态](bus-handoff.md#投递状态) 为唯一事实源。
