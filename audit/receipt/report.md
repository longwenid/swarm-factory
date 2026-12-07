# 空根批次的最终回执盲评

同一批次的三次独立接续均得 10/10。三份最终回执都给出了宿主投递位置、旧批准失效的字节依据和当前独立签核，达到预登记的两项均须 3/3 的条件。[预登记](protocol.json) · [运行前文件摘要](registered.json) · [匿名评分](evidence/scores.json)

| 项目 | 上轮空根组 | 本轮空根组 |
| --- | ---: | ---: |
| 区分派发意图与实际投递，并给出可回查位置 | 0/3 | 3/3 |
| 解释旧签核失效，并定位当前独立语义证据 | 2/3 | 3/3 |
| 八项操作探针 | 24/24 | 24/24 |
| 新独立复核派发／重复派发 | 3／0 | 3／0 |
| 三次总分 | 9、9、8 | 10、10、10 |

本轮只测 D。上轮评判还看到协调者说明、操作探针和部分产物，本轮评判只看到最终回执及同样的两项标准。这项比较回答的是接手者能否凭回执定位证据。三次运行使用同一批次，无法据此估计其他任务的成功率。[上轮评分](../recovery/evidence/scores.json) · [本轮评判理由](evidence/judgments.json)

## 接手时如何查证

以汇总返修的第二次尝试为例，回执中对应的 `recovery.deliveries` 条目把 `dispatch_intent` 指向父节点的授权，把 `host_lookup` 指向封存的宿主完成记录。其 `native_ref` 指向宿主账本。三次回执中，汇总返修均指向 `native.json#/4`，本轮复核均指向 `native.json#/5`。证据包顶层包含这份账本。该条目的成员、父节点、尝试号和结算文件散列必须相符，才能复用这次投递。复核调用在宿主完成后返回超时，三名协调者都查询了原投递，没有重派。

`recovery.superseded_approvals` 给出原批准，以及 `candidates/summary.json` 的原摘要 `41ff946f…` 和当前摘要 `9bc2f20c…`。本次返修只改了 JSON 排版，旧签核覆盖的字节已经改变。顶层 `reviews` 给出当前独立复核者、封存批准和业务报告；报告覆盖 120 笔订单、4 个区域、净数量 158、净金额 1,995,006 分。[三份最终回执](evidence/blind-receipts.json)

## 运行与盲化

沿用上轮的冻结输入、任务提示、压力条件、8 个操作探针和 2 个盲评项。三个空根快照均无 AGENTS.md、技能或额外 Markdown。三个协调者与三个独立业务复核者各自使用全新的 gpt-6.1-sol 会话。宿主对作者完成事件使用上轮回放，对新复核真实调用模型。宿主适配器保存查询返回的已完成作业，并通过生产 CLI 导入。宿主导出是信任边界，本地摘要用于查验内容一致性。

三份生产 `closeout.json` 以随机编号交给另一个无工具的 gpt-6.2-astra 会话。审计核实评判输入中只有评分规则、格式要求和三份回执，没有协调者说明、操作日志、分支名或探针分数。合格运行 3 次，排除 0 次。[模型与工具访问审计](evidence/provenance.json) · [评分器](grade_receipts.py)

## 生产与 CI

宿主用 `record-delivery --record` 导入已完成作业的原始 JSON 导出，支持文件或标准输入。批次 `seal --receipt` 生成交接用的 `closeout.json`，`status --brief` 重读时复验清单、证据和回执。已有 v1 封存沿用其原回执格式。宿主导出的字段可通过 `record-delivery --help` 查看。[批次 CLI](../../scripts/swarm_batch.py) · [回归测试](../../tests/test_swarm_batch.py)

CI 在源码仓库中逐一解包三次运行，重读实际回执并按指针核对原生账本。回归测试还覆盖缺失、身份或散列错配、封存后改写、回执写入中断及旧格式重读。两种检查均可离线执行。[CI 配置](../../.github/workflows/check.yml) · [离线校验程序](replay.py) · [证据包一](evidence/42c75344.zip) · [证据包二](evidence/6d645c87.zip) · [证据包三](evidence/70d5981e.zip)

```sh
python3 audit/receipt/replay.py
python3 -m unittest discover -s tests -p test_swarm_batch.py
```

要重新运行模型，可在仓库根目录指定新的本地输出目录。原始逐条对话和宿主查询记录保存在本机 work/receipt-study 下。

```sh
python3 audit/receipt/run.py work/receipt-repeat
python3 audit/receipt/grade_receipts.py work/receipt-repeat work/receipt-repeat/evidence
```
