# 事件协议：宿主无关的进度数据

任何宿主都可以追加一行 JSON 到事件文件，让 Swarm HQ 显示成员、状态、消息和用量。默认文件为 `<项目>/work/swarm/events.jsonl`，只追加、不改写。

[格式](#格式) · [事件类型](#事件类型) · [写入方式](#写入方式) · [自动上报](#自动上报) · [读取规则](#读取规则)

## 格式

每行一个 JSON 对象，必须以换行结尾，编码 UTF-8。公共字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `type` | 字符串 | `member`、`status`、`message`、`usage` 之一 |
| `id` | 字符串 | 成员的稳定 ID；根成员（协调者）的 ID 默认为 `root` |
| `rootId`、`runId` | 可选字符串 | 分别标记根成员和本次运行。共享文件、重复使用成员 ID 或同一根分多轮执行时，每条记录使用相同的这对标记。 |
| `ts` | ISO 时间 | 事件时间；缺省时由看板用读取时间 |

## 事件类型

**`member`**：登记或更新成员。

| 字段 | 说明 |
| --- | --- |
| `parent` | 父成员 ID；根成员无父，其他成员用明确的父 ID 登记；带 `rootId` 的直接成员可省略父 ID |
| `path` | 可选稳定成员路径（默认按 `<父路径>/<id>` 生成，避免中文显示名破坏归属） |
| `name`、`nickname` | 显示名与昵称 |
| `role` | `coordinator`、`worker`、`verifier` |
| `model`、`effort` | 模型与推理档位，仅作展示 |
| `workspaceMode`、`workspacePath`、`fork` | 可选工作区模式（`inherit`/`share`/`branch`）、隔离路径与分叉来源 |
| `brief` | 公开简报，最多 500 字 |

**`status`**：`status` 为 `working`、`waiting`、`completed`、`stopped`、`killed`、`error` 之一；可带 `task`（当前任务一句话，最多 150 字）。`killed` 会同步在看板将成员标为已停用/退场。

**`message`**：成员发出的消息。`kind` 为 `message`、`assignment`、`result`、`tool`、`status`；`text` 最多 5000 字；`to` 是接收成员 ID 数组，用于画关系线。

**`usage`**：成员的累计用量，字段 `input`、`cached`、`output`、`turns`，均为非负整数。指定时间窗时，各字段按窗前最后一次累计快照计算增量，计数器归零后从新值继续累加。已知窗前存在的成员缺少某字段基线时，从窗内首次快照开始计算可确认的增量，并标记用量不完整。可带 `source`：`provider` 表示来自模型 API 的返回值，看板按权威用量显示；缺省或 `estimate` 表示宿主自己估算，看板会提示用量含估算。在 ZCode 里不必手写：事件来源的看板可以直接读取会话记录的用量，没覆盖到的成员才用这里的事件，见[看板指南](dashboard.md#启动)。

示例：

```json
{"type":"member","id":"root","role":"coordinator","model":"your-model"}
{"type":"member","id":"alice","parent":"root","name":"alice","role":"worker","brief":"实现接口层"}
{"type":"status","id":"alice","status":"working","task":"编写 src/api"}
{"type":"message","id":"alice","to":["root"],"kind":"result","text":"完成，报告见 work/swarm/reports/api.md"}
{"type":"usage","id":"alice","input":1200,"cached":800,"output":300,"turns":2,"source":"provider"}
```

## 写入方式

用 `scripts/swarm_events.py`，自动补时间并校验字段，不需要手写 JSON：

```sh
python3 <skill-dir>/scripts/swarm_events.py --workspace <project> member --id alice --parent root --path /root/alice --name alice --role worker
python3 <skill-dir>/scripts/swarm_events.py --workspace <project> status --id alice --status working --task "编写 src/api"
python3 <skill-dir>/scripts/swarm_events.py --workspace <project> message --id alice --to root --kind result --text-file work/swarm/reports/api.md
python3 <skill-dir>/scripts/swarm_events.py --workspace <project> usage --id alice --input 1200 --cached 800 --output 300 --turns 2
```

同一项目多轮运行时，在每条写入命令的子命令前加 `--root-id <根ID> --run-id <运行ID>`。这些参数也作用于 `wrap` 生成的所有记录。启动看板时用 `--thread-id <根ID> --event-run <运行ID>` 精确选择轮次；可用 `--since <ISO时间>` 在轮次内取窗口。未显式选轮时，启动时选择指定根最近开始的已标记轮次；有时间窗时按窗口起点选择。

写事件是机械操作，应合并到成员已有的工具调用里，不要为它单独增加一轮模型调用。`message --text-file` 只放短摘要，完整报告仍写文件并给路径。

## 自动上报

手动调用容易漏，优先让工具替你上报。

**包住一条命令。** `wrap` 在命令前后自动写 `working` 和 `completed`（非零退出码写 `error`），并附一条短结果消息；命令的输出和退出码原样透传，写事件失败不会让命令失败。

```sh
python3 <skill-dir>/scripts/swarm_events.py --workspace <project> wrap --id alice --task "运行测试" -- python -m pytest -q
```

**接到宿主钩子。** 宿主提供“子 agent 开始或结束”“会话结束”之类的钩子时，把下面的命令填进去即可，具体钩子名与配置以宿主文档为准：

```sh
# 子 agent 开始时
python3 <skill-dir>/scripts/swarm_events.py --workspace <project> member --id <member-id> --parent root --name <name> --role worker
python3 <skill-dir>/scripts/swarm_events.py --workspace <project> status --id <member-id> --status working
# 子 agent 结束时
python3 <skill-dir>/scripts/swarm_events.py --workspace <project> status --id <member-id> --status completed
```

没有钩子的宿主，在成员简报里加一句“开始与结束时各运行一次上面的命令”，并把事件写入并入成员已有的工具调用。

## 读取规则

- 看板用 `swarm_board.py serve --source events` 增量读取，行不完整（缺换行）时等待下次读取。
- 无法解析的行、缺少 `id` 或 `type` 的行被忽略，不会中断读取。
- 文件被截断时看板清空成员并从头重读。
- 旧事件按根 ID 和登记的父链归属，成员可先于父节点上报。多根流里未能归属的事件会暂缓，后续登记可恢复；含糊的重复成员 ID 会提示并跳过。传统单根 `root` 流继续兼容未登记发件人。
- 窗外记录仅用于确认成员父链和累计基线。独立运行仅取同一 `runId` 的记录。ZCode 在可区分的运行时间段内读取宿主用量，运行重叠或缺少边界时仅使用本次运行的用量事件。
- 事件流只用于展示；真实的派发与完成以宿主的原生回执为准，事件不代表目标成员已执行。
