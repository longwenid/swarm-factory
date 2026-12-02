# 本地 Swarm 看板

Swarm HQ 是本机只读像素工厂可视化看板，默认消费项目工作区的 `work/swarm/events.jsonl`（由 `swarm_ctl.py`、`swarm_events.py` 自动写入），展示成员树、运行状态、消息板、阶段房间与用量核算。特定历史宿主的兼容日志源见 [host-adapters.md#可选宿主兼容附录](host-adapters.md#可选宿主兼容附录)。

统一使用 `python3` 调用 `<技能目录>/scripts/swarm_board.py`。

## 启动

在项目根目录按需求执行：

```sh
# 1. 标准统一启动（默认事件流 + 自动选空闲端口）
python3 "<技能目录>/scripts/swarm_board.py" start --source events --thread-id "<根成员ID>"

# 2. 带静态计划拓扑启动（同时校验并登记阶段车间与成员位置）
python3 "<技能目录>/scripts/swarm_board.py" start --source events --thread-id "<根成员ID>" --plan work/swarm/plan.json

# 3. 停止本工作区正在运行的看板服务
python3 "<技能目录>/scripts/swarm_board.py" stop
```

`start` 返回 JSON（含 `url`、`pid`、`registration.status`）。拿到 `url` 后立即发给用户，并在最终总结保留可点击链接。仅查看看板状态时运行到 `start` 成功即可结束。

### 排查启动或复用失败

- **找不到运行数据 / 面板空白**：核对 `--source events` 与 `--thread-id` 是否同 `events.jsonl` 中的 `rootId` 一致；若先启看板后派发成员，先发任意 `member` 声明根成员或后续触发 `swarm_ctl.py` 后看板会自动接入首个同名 `runId`。
- **计划登记状态为 `pending`**：说明传入的 `--plan` 暂未通过基本语法或尚未创建；补齐 `plan.json` 后重跑带 `--plan` 的 `start` 即可刷新成员阶段拓扑。
- **端口冲突或僵尸进程**：先执行 `swarm_board.py stop` 清理当前工作区的 `work/swarm/dashboard-runtime.json` 对应进程，再重新 `start`。
- **特定宿主旧日志模式排障**：如显式省略 `--source` 读取 Codex 本地记录，确认 `$CODEX_THREAD_ID` 与本地记录权限无误（详见 [host-adapters.md#可选宿主兼容附录](host-adapters.md#可选宿主兼容附录)）。

## 数据与交互

- **本机纯离线隐私**：HTTP 服务仅监听 `127.0.0.1`，不外发代码或对话；工作区记录写入 `work/swarm/`，车间家具与视角偏好保存在浏览器 `localStorage`。
- **房间与工位视角**：主控室恒在首格，其后按 `stages` 顺序映射为像素车间；可通过面板筛选 `runId`、`--since <ISO时间>` 窗口，或点击工位切换视角。

### 成员会话

点击界面中的任意成员（包括离岗 `dismissed` 历史成员），右侧检查器展示其 `path`、`role`、`workspaceMode`/`workspacePath`、`model` 变更历史、最新简报摘要、`usage` 明细（标注 `provider` 实测或 `estimate` 估算）与最近消息往来。

## 验证

开发或排查看板前端与后端状态接口时，在技能仓库根目录执行：

```sh
python3 -m unittest discover -s tests -p 'test_events_source.py'
node tests/office-layout.mjs
```

### 只读画面审计

若需在无头浏览器截图验收面板布局，请先通过 `swarm_board.py serve --workspace <ws> --source events --thread-id <id> --port 0` 拉起本地只读服务，截图校验后及时关闭测试服务，不在面板运行期间人工写死假数据。
