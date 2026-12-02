# Swarm Factory · 像素工厂

简体中文 · [English](README.en.md)

一个**宿主无关、架构统一**的多成员（Subagent）分工协作与独立验收编排技能。核心编排只依赖五项通用能力（派发、等待、消息、隔离上下文、共享文件），通过统一事件流（`events.jsonl`）与控制面（`swarm_ctl.py`）运行，兼容 Antigravity、Claude Code、Codex、ZCode 及任意自研大模型宿主框架。**Swarm HQ 像素工厂**是配套的本机 3D 实时看板。

**当前版本 · 2.1.0 · 2026-12-02。** 完成代码级 4 层单向 DAG 彻底解耦：抽取 `swarm_core.py` 基础设施层、消除 `swarm_batch`/`swarm_plan` 反向与循环依赖、将看板拆为 `scripts/adapters/` 插件层并默认开启 `--source auto`，新增 AST 静态架构守护测试。[发布说明](docs/releases/v2.1.0.md) · [版本记录](CHANGELOG.md)

## 安装与使用

准备 **Python 3.10+** 与 Git。协作需宿主提供子 agent 调度能力，否则自动退回单会话模式。看板统一消费标准 `events.jsonl` 事件流（亦通过兼容适配器支持 Codex 会话日志与 ZCode 用量统计），内置 Three.js（WebGL 浏览器渲染）。

在技能发现目录之外克隆仓库，运行本地打包安装器（按发布白名单生成只读快照并创建软链；如需与原生 `/swarm` 共存可用 `--skill-name swarm-factory`）：

```sh
git clone 'https://github.com/<owner>/<repo>.git' /path/to/skills/swarm-factory
python3 /path/to/skills/swarm-factory/tools/package_release.py --install-local
# 或指定不冲突的目录名：
python3 /path/to/skills/swarm-factory/tools/package_release.py --install-local --skill-name swarm-factory
```

在支持技能调用的宿主中使用（如 `/swarm` 或 `$swarm`），或让任意宿主协调者直接读取 `SKILL.md` 并按[宿主适配](references/host-adapters.md)映射工具：

```text
$swarm 实现这个功能，拆分可独立完成的工作，并在交付前独立复核产物。
$swarm 分别调查这些问题，保存报告和支持结论的证据。
$swarm 打开看板。
```

## 统一能力抽象与宿主接入

| 通用能力 | 抽象语义 | 常见宿主工具 / 插件示例 |
| :--- | :--- | :--- |
| 派发与隔离 (`spawn` / `workspace`) | 启动干净或分叉子成员，配合 `inherit`/`share`/`branch` 工作区 | `invoke_subagent`、Task 工具、`swarm`、`spawn_agent` |
| 等待 (`wait`) | 长等待子成员结果，超时且疑似停滞时触发 `monitor` | 原生事件等待、宿主回调、`wait_agent` |
| 控制消息与交接 (`post` / `bus`) | `@提及` 唤醒状态迁移，或通过带哈希校验总线交接文件 | 控制面 `swarm_ctl.py post`、文件总线 `swarm_bus.py` |
| 进度与用量上行 (`events`) | 所有宿主统一通过 `scripts/swarm_events.py` 写入事件流 | 统一 `events.jsonl`（Codex/ZCode 见[兼容附录](references/host-adapters.md#可选宿主兼容附录)） |

详见[宿主适配](references/host-adapters.md) · [事件协议](references/event-protocol.md) · [单会话模式](references/solo-mode.md)。

## 架构流程

```mermaid
flowchart TD
    HOST["用户 / 任意大模型宿主 (Antigravity / Claude Code / Codex / ZCode / 原生 swarm)"] --> COORD["协调者 /root (SKILL.md 分诊与波次统筹)"]

    COORD -->|"模式 A: 轻量动态"| CTL["统一控制面 swarm_ctl.py (title / add / post / model / monitor)"]
    COORD -->|"模式 B: 静态门禁"| PLAN["计划门禁 swarm_plan.py (init / check / prepare)"]
    PLAN -->|"from-plan 波次桥接"| CTL

    CTL --> WS["工作区隔离 swarm_workspace.py (inherit / share worktree / branch clone)"]
    WS --> WORKER["执行成员 worker (独立写范围 + work/swarm/packet.md 共享底稿)"]
    WORKER -->|"产出源码与 reports/ 报告"| VERIFY["独立复核 verifier (禁止从作者 fork)"]
    CTL <-->|"control post 唤醒 / swarm_bus.py SHA-256 交接"| WORKER

    VERIFY -->|"驳回返修"| WORKER
    VERIFY -->|"验收通过"| LAND["先落地合入 swarm_workspace.py land"]
    LAND --> CLEAN["先 land 后 kill + swarm_plan.py verify 收口交付"]

    CTL -->|"member / status / message / usage"| EV["统一事件流 work/swarm/events.jsonl (swarm_events.py)"]
    WORKER --> EV
    EV -->|"可选兼容附录适配日志/用量"| BOARD["看板服务 swarm_board.py (--source events / stop)"]
    BOARD --> HQ["Swarm HQ 3D 像素看板 (127.0.0.1)"]
```

## 协作流程

提供轻量动态（模式 A）与静态门禁计划（模式 B）两种方式，共享同一套控制面与看板事件流：

1. **规划或动态组建。** 复杂任务先通过 `scripts/swarm_plan.py`（[计划契约](references/plan-schema.md)）完成波次切分、防并写与独立审稿校验；敏捷任务可直接通过 `scripts/swarm_ctl.py`（[运行原语](references/swarm-runtime.md)）动态增派成员与工作区隔离。
2. **分工与隔离执行。** 执行成员在各自声明的工作区（`inherit`、`share` worktree 或 `branch` clone）内实现与自测，并将报告保存至文件。
3. **文件与事件协同。** 主会话等待返回，短回执上报状态与证据路径；停滞或离线队列堆积时通过 `swarm_ctl.py monitor` 与 `swarm_bus.py backlog` 定位唯一解卡目标。
4. **独立复核与 `land` 收口。** 独立 `verifier`（严禁自作者会话 `fork`）对照当前版本复核，通过后先执行 `swarm_workspace.py land` 合入代码再 `kill` 成员并验证交付清单。

更多细节见[技能说明](SKILL.md) · [任务拆分方法论](references/task-planning.md) · [批次命令](references/batch-scripts.md#固定批次脚本)。

## Swarm HQ 看板

Swarm HQ 像素工厂以主控室为首格，每个工作阶段对应一间像素车间，展示成员树、运行态、`@提及` 消息板、Token 核算与工位复用状态：

```sh
# 在目标项目目录统一启动看板（默认 --source auto，通用宿主自动走事件流）
python3 <技能目录>/scripts/swarm_board.py start --thread-id "<根成员ID>" [--plan work/swarm/plan.json]
# 停止本工作区看板后台进程
python3 <技能目录>/scripts/swarm_board.py stop
```

协调者在派发前把返回的本地 `url` 发到聊天窗口并在总结中保留。[看板详细指南](references/dashboard.md)

![日间工厂看板，展示成员名单、主控室和三个工作环节的像素车间](docs/images/factory-overview.jpg)

### 手动调试与服务启动

```sh
python3 factory.py check
python3 factory.py serve --source events --thread-id 'REAL_ROOT_CHAT_ID' --port 54267
```

监控其他项目时通过 `scripts/swarm_board.py serve --workspace <项目路径> --source events --thread-id '<ID>' --port 0 --runtime-file <项目路径>/work/swarm/dashboard-runtime.json` 启动。看板数据完全留存本机（`127.0.0.1`），运行态、事件流、计划与交接总线均保存在项目的 `work/swarm/` 目录，房间偏好缓存在浏览器本地。

## 开发与发布

在仓库根目录执行全套校验（布局校验依赖 Node.js，Windows 请用 `python`）：

```sh
python3 factory.py --version
python3 factory.py check
python3 tools/package_release.py --check
python3 -m unittest discover -s tests -p 'test_*.py'
node tests/office-layout.mjs
```

打包、发布校验与浏览器视觉自检见[发布指南](PUBLISHING.md)。本项目采用 **Apache License 2.0**（[LICENSE](LICENSE)），内置 **Three.js 0.187.0** 采用 MIT 许可（[第三方说明](THIRD_PARTY_NOTICES.md)）。
