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

在宿主中调用已安装的技能：

```text
$swarm 实现这个功能，拆分可独立完成的工作，并在交付前独立复核产物。
$swarm 分别调查这些问题，保存报告和支持结论的证据。
$swarm 打开看板。
```

## 命令行

运行 `python3 factory.py --help` 查看工具入口，或用 `python3 factory.py plan --help` 查看计划生成、校验与派发操作。

## Swarm HQ 看板

Swarm HQ 像素工厂以主控室为首格，每个工作阶段对应一间像素车间，展示成员树、运行态、`@提及` 消息板、Token 核算与工位复用状态：

```sh
# 在目标项目目录统一启动看板（默认 --source auto，通用宿主自动走事件流）
python3 <技能目录>/scripts/swarm_board.py start --thread-id "<根成员ID>" [--plan work/swarm/plan.json]
# 停止本工作区看板后台进程
python3 <技能目录>/scripts/swarm_board.py stop
```

![日间工厂看板，展示成员名单、主控室和三个工作环节的像素车间](docs/images/factory-overview.jpg)

### 手动调试与服务启动

```sh
python3 factory.py check
python3 factory.py serve --source events --thread-id 'REAL_ROOT_CHAT_ID' --port 54267
```

监控其他项目时通过 `scripts/swarm_board.py serve --workspace <项目路径> --source events --thread-id '<ID>' --port 0 --runtime-file <项目路径>/work/swarm/dashboard-runtime.json` 启动。看板数据完全留存本机（`127.0.0.1`），运行态、事件流、计划与交接总线均保存在项目的 `work/swarm/` 目录，房间偏好缓存在浏览器本地。

## 开发与发布

打包、发布校验与浏览器视觉自检见[发布指南](PUBLISHING.md)。本项目采用 **Apache License 2.0**（[LICENSE](LICENSE)），内置 **Three.js 0.187.0** 采用 MIT 许可（[第三方说明](THIRD_PARTY_NOTICES.md)）。
