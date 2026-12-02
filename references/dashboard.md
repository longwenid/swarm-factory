# 本地 Swarm 看板

Swarm HQ 读取当前会话及其子 agent 的进度，展示像素公司、成员、消息和协作关系。进度有两种来源：Codex 本机会话日志（`--source codex`，默认），或任何宿主通过[事件协议](event-protocol.md)上报的事件流（`--source events`）。服务只绑定本机 `127.0.0.1`，会话数据留在本机。Three.js 随技能提供，刷新与动画由本地程序执行。

[启动](#启动) · [数据与交互](#数据与交互) · [验证](#验证)

深入主题：[动态工作空间](hq-office.md) · [环节与成员归属](hq-stages.md)

## 启动

在目标工作区运行下面的命令，`<skill-dir>` 是 `SKILL.md` 所在目录。已有计划时在末尾加 `--plan work/swarm/plan.json`，启动时即可登记全部环节和计划责任人。

```sh
python3 "<skill-dir>/scripts/swarm_board.py" start
```

`start` 负责选择或启动服务，并检查当前主会话与页面。把回执的 `url` 立即发到聊天，正式派发、长时间等待和大批材料读取随后进行。最终回复保留同一链接。宿主提供直接打开链接的能力时也可打开一次。

- 首次启动时计划尚未就绪，`registration.status` 为 `pending`，看板链接已可用。计划就绪后运行 `start --plan <计划路径>` 在同一看板登记。
- `registered` 表示计划已经登记，`plannedOwners` 是计划中去重后的责任人数。实际成员和活动来自宿主记录。
- Codex 默认使用当前环境的真实主会话 ID 和当前工作目录。事件来源宿主传入 `--source events --thread-id <真实根成员ID>`，并按[事件协议](event-protocol.md)记录根及子成员事件。指定项目用 `--workspace <项目路径>`。需要固定时间下界用 `--since <ISO时间>`。
- ZCode 会话内启动事件来源时自动关联本工作区的用量。其他情况下可传 `--zcode-session <ZCode会话ID>`。只采集上报的用量事件可加 `--usage events`。

### 排查启动或复用失败

先看 `start` 的错误原因。需要观察服务前台日志或指定旧服务的运行记录时，使用两个低层入口。

```sh
python3 "<skill-dir>/scripts/swarm_board.py" serve --workspace "<项目路径>" --thread-id "<真实主会话ID>" --port 0 --runtime-file "<运行记录路径>"
```

在另一终端校验上面的服务。

```sh
python3 "<skill-dir>/scripts/swarm_board.py" ready --runtime-file "<运行记录路径>" --thread-id "<真实主会话ID>"
```

`serve` 在前台运行，按 Ctrl+C 关闭该服务。由 `start` 派生的后台服务可用 `python3 "<skill-dir>/scripts/swarm_board.py" stop --workspace "<项目路径>" [--thread-id <ID> | --all]` 停止并清理运行记录。事件来源可在 `serve` 中指定 `--source events`。固定时间范围时给这两个命令传入同一 `--since`。`ready` 校验会话、时间范围、精简状态和页面，返回链接、成员数、环节数和页面的 `uiVersion`。核实特定界面版本可加 `--ui-version <版本>`。

## 数据与交互

- **刷新。** 自动增量读取会话 JSONL，约每 1.5 秒检查变化，仅在状态变化时推送快照，序列化结果按版本缓存。暂停跟随只影响滚动，不会停止数据接收。
- **精简状态。** 排查服务或登记差异时，`/api/state?brief=1` 提供成员、环节、总计、`membersFile` 与桥状态。完整快照供页面和需要消息明细的场景使用。
- **进度。** 刷新、SSE 等待和动画由程序执行。常规进度记录在约定的文件里，看板按本节所列数据源生成状态。协调者通过原生完成、阻塞和交接事件推进任务。[按事件等待](../SKILL.md#3-派发与等待)
- **成员状态。** 成员来自真实会话及父子关系。工作、等待、完成和中止等状态来自生命周期记录。完成表示当前轮结束，后续派发可以再次进入工作态。
- **消息。** 展示可见的 assistant 消息与工具动作摘要。加密的跨 agent 正文显示为“正文未向本地看板开放”。
- **关系和回放。** 连线来自真实派发、消息目标及会话父子关系。回放按已记录的事件展示关系。
- **用量。** token 按响应生成时间归入窗口，沿完整父链发现成员并按响应 ID 去重。缓存输入包含在输入内。只有累计快照的成员使用估算值，缺项会在看板提示。事件来源绑定 ZCode 会话后，用量取自 ZCode 本地记录的每次成功模型请求，失败和取消的请求不计：子会话按标题里的任务 ID 对应成员，归属以计划里的 `owner` 为准，协调者自己派生、未对应到成员的子会话计入主控并在 `warnings` 中说明；绑定成员的记录覆盖事件里的估算值。
- **共享板。** 原生记录只读。共享板支持发布消息、保存交接文件和请求提及唤醒。HTTP 接口限于同源共享板提交和受限交接文件读取。审批与停止通过宿主的原生工具处理。

### 成员会话

办公室占据首屏，房间导航位于画布下方。拖动画布可平移。点击子成员的人物、工牌或左侧名单，或用键盘激活姓名按钮，可打开该成员的会话侧栏。按 Escape 关闭。主会话的人物、工牌和名单行展示主控状态。角色头顶最多六个可见字符，子成员详情保留全名、任务、模型与用量。

抽屉按时间从新到旧展示本轮公开对话，包括成员的可见回复、定向派发与交接。Codex 日志中可见的用户输入只进入对应会话。加密正文显示占位，能识别的认证头和密钥赋值在展示时遮盖。工具参数、原始输出和内部推理不进入对话。每个发送会话保留最近 500 条可见记录，单条超过 32,000 字符时界面会标明截取。通过同源 `GET /api/conversation?member=<原生成员ID>` 按需读取。下一页传回响应的 `next` 作为 `before`，默认每页 40 条。

## 验证

修改实现后检查实际 `/api/state`、SSE 更新、成员与图关系。在浏览器中验证筛选、切换视图、查看详情和回放。普通任务可复用已经验证的服务。

### 只读画面审计

复用 `?audit=1&exclude=<本次参与者真实ID,...>`，从 `#officeStage.dataset.liveAudit` 读取累计帧摘要。`rooms`、`deskHandoffCount` 记录动态房间与工位交接；`recruitmentCount/departureCount` 与 `arriving/leaving` 记录本次页面会话的招聘和离场，`#officeStage.dataset.arrivingCount/departingCount` 提供当前进出人数；参与者保留 `room`、实际位置、个人 `target`、`slotKind`。`#officeStage.dataset.rooms` 包含房间归属和边界，`lastDeskHandoff` 包含交接事件、发件人、收件人、房间和工位坐标。旧 meeting/phone/pickup 计数兼容保留为零；旧 `insideBoss/rootOutsideCommandFrames` 名称现对应主控第一格的边界；主控审计同时提供工作/休息目标和当前位置。审计只观察画面。原生接收以目标成员的实际回执为准。
