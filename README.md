# Swarm Factory · 像素工厂

简体中文 · [English](README.en.md)

一个与宿主无关的 Skill，用子 agent 分工并独立复核；任何大模型或 agent 宿主都可以接入，包括 Codex、Antigravity、Claude Code 和自研框架。适合跨模块开发、多条线索并行调查，以及需要单独审阅的交付任务。**Swarm HQ 像素工厂**是配套的本机看板。

协作设计以 Gemini Swarm 为蓝本。规则只依赖几项能力（派发、等待、消息、干净上下文、共享文件），各宿主把自己的工具映射过来即可；完全没有这些能力时退回单会话模式。

**当前版本 · 1.8.0 · 2026-12-02。** 对齐原生 `/swarm` 工作区隔离、统一控制面、模型保活热切与停滞巡检，并修复总线、事件流、用量归属与计划门禁漏洞。 [发布说明](docs/releases/v1.8.0.md) · [版本记录](CHANGELOG.md)

## 安装与使用

准备 **Python 3.10+** 和 Git。协作需要宿主的子 agent 工具，或使用单会话降级模式。看板读取 Codex 会话日志或宿主无关的事件流，Three.js 随项目提供。三维画面需要支持 WebGL 的浏览器。

在技能发现目录之外克隆仓库。安装命令按发布白名单生成快照，并让本机的 `swarm` 技能指向该快照。更新源码后重新执行安装命令即可。

```sh
git clone 'https://github.com/<owner>/<repo>.git' /path/to/skills/swarm-factory
python3 /path/to/skills/swarm-factory/tools/package_release.py --install-local
```

用宿主的技能机制调用（Codex 中是 `$swarm`）。其他宿主：让协调者读取 `SKILL.md`，并按[宿主适配](references/host-adapters.md)映射工具。

```text
$swarm 实现这个功能，拆分可独立完成的工作，并在交付前独立复核产物。
$swarm 分别调查这些问题，保存报告和支持结论的证据。
$swarm 打开看板。
```

## 支持的宿主

| 能力 | Codex | Antigravity | Claude Code | 其他 |
| --- | --- | --- | --- | --- |
| 派发与等待 | `spawn_agent`、`wait_agent` | `invoke_subagent` | Task 工具 | 框架自带子 agent |
| 看板进度 | 会话日志 | 事件流 | 事件流 | 事件流 |

表中只是示例，以宿主实际提供的工具为准。非 Codex 宿主用 `scripts/swarm_events.py` 上报进度，看板用 `--source events` 读取。[宿主适配](references/host-adapters.md) · [事件协议](references/event-protocol.md) · [单会话模式](references/solo-mode.md)

## 协作流程

1. **拆分计划。** 首次派发前，主会话澄清目标与验收，按产物切分任务、排出依赖波次、先声明全部环节，并用 `scripts/swarm_plan.py` 校验计划。[任务拆分指南](references/task-planning.md)
2. **确定分工。** 主会话按任务依赖和文件所有权选择执行者，再按约定的验收标准安排独立复核。
3. **通过文件交接。** 执行者将完整产物和报告写入文件。主会话等待原生事件，通过短回报和证据路径处理决定、阻塞与完成。
4. **复核当前版本。** 独立复核者读取实际材料。产物修订后，由原复核者检查受影响范围，并将批准绑定到当前版本。

成员复用、事件等待、安全接续和用量核算见技能说明。固定批次脚本可按需冻结输入、绑定复核版本和封存产物。[技能说明](SKILL.md) · [批次命令](references/batch-scripts.md#固定批次脚本)

## Swarm HQ 看板

Swarm HQ 展示选定会话及其子 agent 的成员、活动、关系和共享消息板。像素工厂首格是主控室，每个工作环节对应一间车间。成员离开后，工位可供后续成员复用。

在项目目录运行 `python3 <技能目录>/scripts/swarm_board.py start --plan work/swarm/plan.json`，即可取得看板地址和成员登记结果。计划稍后就绪时，先省略 `--plan` 取得地址，再用同一入口登记。协调者在派发前分享链接，最终回复保留入口。[看板指南](references/dashboard.md)

![日间工厂看板，展示成员名单、主控室和三个工作环节的像素车间](docs/images/factory-overview.jpg)

### 手动启动看板

如果要监控技能仓库本身，在仓库根目录运行以下命令。

```sh
python3 factory.py check
python3 factory.py serve --thread-id 'REAL_ROOT_CHAT_ID' --port 54267
```

监控其他项目时，显式传入工作区路径。

```sh
python3 /path/to/skills/swarm-factory/scripts/swarm_board.py serve \
  --workspace /path/to/your/project --thread-id 'REAL_ROOT_CHAT_ID' --port 0 \
  --runtime-file /path/to/your/project/work/swarm/dashboard-runtime.json
```

填入真实主聊天 ID，打开服务返回的 URL。`factory.py serve` 使用的默认地址是[本机看板地址](http://127.0.0.1:54267/)。`--port 0` 选择空闲端口。省略 `--thread-id` 时需核对配置或自动选中的聊天。用 `--since` 加 ISO 时间戳指定时间窗口。保留服务会话，关闭时在该会话中按 Ctrl+C。

### 数据和交付状态

- **本机数据。** 服务绑定 `127.0.0.1`。原生会话记录只读并保存在本机，共享板文件写入项目的 `work/swarm/`，房间和工位库存保存在浏览器缓存中。
- **交付状态。** `queued` 表示已保存，`dispatched` 表示原生派发调用成功，`received` 表示目标成员已阅读并确认。在线 Codex 宿主桥将提及转给协调者，离线时提及保留在队列中。[共享板与宿主桥](references/shared-board.md)

## 开发与发布

在仓库根目录运行核心检查。布局检查另需 Node.js。Windows 上用 `python` 代替 `python3`。

```sh
python3 factory.py --version
python3 factory.py check
python3 tools/package_release.py --check
python3 -m unittest discover -s tests -p 'test_*.py'
node tests/office-layout.mjs
```

检查覆盖打包、批次一致性、环节归属和看板布局。可选浏览器检查、打包与发布步骤见[发布指南](PUBLISHING.md)。

本项目采用 **Apache License 2.0** 发布（见 [LICENSE](LICENSE)）。随附的 **Three.js 0.187.0** 采用 MIT 许可。[第三方说明](THIRD_PARTY_NOTICES.md)
