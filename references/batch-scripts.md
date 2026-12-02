# 固定批次脚本：准备与接续

`scripts/swarm_batch.py` 的冻结准备、规格、接续评估。断点、复核与封存见[批次断点与封存](batch-review.md)。

[固定批次脚本](#固定批次脚本) · [批次规格与路径](#批次规格与路径) · [评估接续并准备下一批](#评估接续并准备下一批)

## 固定批次脚本

`scripts/swarm_batch.py` 是可选的标准库工具，完成不需要模型的冻结准备、机械核验、封存，以及用户要求或异常定位所需的有界统计。

- 它不是必经流程，也不是调度引擎，不执行 spec 中的命令。
- 批次记录写入显式的工作区相对 `run-dir`。单独使用 `capture` 时，用 `--output` 指定本轮证据文件。
- 稳定合同由责任成员复用，root 可直接运行固定命令，不为每批重新派模型开发或审计统计流程。

> 本模块（`swarm_batch.py prepare/check/seal`）为**可选高合规封存插件**：默认协同只需使用统一控制面 `swarm_ctl.py` 与 `swarm_plan.py`；仅当任务需要冻结输入散列、绑定不可变审稿回执并封存整批字节时启用。

```sh
python3 <skill-dir>/scripts/swarm_batch.py prepare --workspace <project> --run-dir work/<batch> --spec work/<batch>/spec.json
python3 <skill-dir>/scripts/swarm_batch.py check --workspace <project> --run-dir work/<batch>
python3 <skill-dir>/scripts/swarm_batch.py seal --workspace <project> --run-dir work/<batch> --approval approvals/review.json
python3 <skill-dir>/scripts/swarm_batch.py usage --log /explicit/native.jsonl --since 2026-11-28T00:00:00Z --until 2026-11-29T00:00:00Z
```

### 长命令的回执

当主会话只需判断检查是否通过时，在项目目录运行：

```sh
python3 <skill-dir>/scripts/swarm_batch.py capture --output work/swarm/regression-01.log -- python3 -m unittest discover -s tests -v
```

`capture` 把所给程序的标准输出和错误直接写入同一文件，返回前台程序退出时的状态、字节数和绝对路径。运行器若启动后台任务，应等待它们完成后退出，才能取得最终日志大小和检查结论。上层工具能从退出码识别失败。日志目录须已存在，每次尝试使用新文件。失败时用对应检查名或错误位置定位原文；需要语义复核的成员仍按验收范围实读证据。

### 批次规格与路径

- `sources` 使用工作区相对路径，源文件须位于批次目录之外。
- 产物放在批次目录的 `candidates/` 下。其他文件路径以批次目录为基准。
- 批次路径只接受符合范围的相对路径，排除绝对路径、符号链接和 `..`。

下例中的检查名由项目定义。

```json
{"schema":1,"required_checks":["requirements","consistency"],"sources":["inputs/requirements.md"],"artifacts":[{"path":"candidates/result.md","author":"worker-a","format":"md"}]}
```

**`required_checks`。** 必填、非空、去重，按原任务验收设定并冻结。示例检查名不是公共必填；项目语义标准来自当前需求与既有规范，可记录在项目约定文件。

**`prepare`。** 写入 `prepared.json`，冻结 spec 和源文件的 SHA-256。

- 只有相同输入可幂等重跑；源或 spec 变化须开新的隔离 run。

**产物格式检查。**

- `md`、`txt`、`utf8`：检查非空、UTF-8、无 NUL。
- `json`：另检查可解析。
- 可选 `sha256` 固定预期散列。
- `equivalent`：只做换行归一化，以及去除 Markdown 标题前缀、强调分隔符、代码围栏标记后的文本等价检查，不是通用渲染器。标题文字必须完整保留，不能删除整行标题；例如 Markdown 的 `# 结果` 对应 TXT 的 `结果`，TXT 也要保留相同标题文字。

### 评估接续并准备下一批

**评估是否沿用主会话。** 已具备安全接续条件时，宿主在模型调用之前执行：

```sh
python3 <skill-dir>/scripts/swarm_batch.py context-route --log <absolute-native-log> --thread-id <current-root-id>
```

- 历史检查点可加 `--through <ISO-time>`，避免纳入检查点以后的记录；脚本只使用归属该主会话的去重响应。
- 输入长度以最新一次响应为代理；最近三次按输入量加权的命中率、最后一次命中率和观测时间共同决定是否温热。
- 默认：输入不超过 24,000 沿用；超过 72,000 换新；中间区间在 300 秒内且两种命中率均至少 90% 时沿用。这些是可调的经验值，分别用 `--fresh-input`、`--max-reuse-input`、`--max-idle`、`--min-hit` 覆盖。
- 无归属计数时结果标明未知，沿用现有主会话。
- 路由结果只是候选建议。宿主还须考虑预期剩余往返、冷启动及旧主控交接读取量，再在获授权的自然边界执行；不会因此自动新建会话或中断活动任务。

**准备下一批（任务事实都在文件内）。** 上一批自然闭合、下一批尚无候选或批准时：

1. 宿主先确认旧成员已结束、写入权唯一，并取得开启新主会话的授权。
2. 仅向新主会话传工作区、批次目录和规格路径。
3. 新主会话执行 `prepare --dispatch --workspace <project> --run-dir work/<batch> --spec work/<batch>/spec.json`。同一次调用冻结输入、写 `handoff.json`，并返回已验证的规格和散列，可直接按原文中的作者、源文件、候选路径和验收项派发。
4. 作者与独立复核者仍分别实读必要全文。候选已在写、存在批准或冻结输入变化时会报错，须按实际进度接续，不能重开。

**需要传递旧主会话独有的决定或跨批依赖时。**

- 由原责任人在已有交付轮次写入简报；`prepare --handoff --brief <workspace-relative-source>` 可引用已声明的需求文件。
- `handoff.json` 只证明新批输入已冻结，旧树是否闭合由宿主核实。
- 计量包含真实发生的全部交接响应和新主会话的准备响应。
