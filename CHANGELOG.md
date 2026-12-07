# 版本记录 / Changelog

## 2.2.0 · 2026-12-07

批次恢复和独立复核新增可执行门禁，本地 Codex 安装自动登记最终交接钩子。源码包可离线重放五组回执。[发布说明](docs/releases/v2.2.0.md)

## 2.1.0 · 2026-12-02

完成代码级 4 层单向 DAG 解耦：抽取 `swarm_core.py` 基础设施、消除反向与循环依赖、拆分看板为 `scripts/adapters/` 插件层并默认 `--source auto`，补充 AST 静态架构守护测试。[发布说明](docs/releases/v2.1.0.md)

## 2.0.0 · 2026-12-02

全面收敛为宿主无关的统一编排架构：新增 `swarm_ctl.py from-plan` 计划波次桥接、复核者禁分叉守卫、`monitor` 自动挂载与全量 SSOT 文档分层解耦，并在双语 README 中补充架构流程图。[发布说明](docs/releases/v2.0.0.md)

## 1.8.0 · 2026-12-02

对齐原生 `/swarm` 工作区隔离（`inherit`/`share`/`branch`）、统一控制面（`swarm_ctl.py`、`model` 保活热切、`monitor` 停滞巡检），并修复事件锁、总线卡死、`ZCodeUsage` 与计划门禁漏洞。[发布说明](docs/releases/v1.8.0.md)

## 1.7.9 · 2026-12-02

看板和 3D 车间采用像素印刷厂主题。桌面侧栏显示最近动态，手机端支持展开成员名单。[发布说明](docs/releases/v1.7.9.md)

## 1.7.8 · 2026-12-01

交接动画跟随收件人的当前位置。两个子 Agent 可以在走廊碰面交接，递完后各自返回工位。[发布说明](docs/releases/v1.7.8.md)

## 1.7.7 · 2026-12-01

Token 用量置顶，支持白天和夜间模式。房牌文字随视角平滑缩放，暗色侧边采用纯色哑光材质。[发布说明](docs/releases/v1.7.7.md)

## 1.7.6 · 2026-12-01

一条命令启动看板并登记责任人。并发启动复用地址，回看历史任务时保留当前名册。[发布说明](docs/releases/v1.7.6.md)

## 1.7.5 · 2026-12-01

主控分组接收短回执。HQ 子成员可打开会话侧栏。[发布说明](docs/releases/v1.7.5.md)

## 1.7.4 · 2026-12-01

修正用量归属、交接和材料版本。HQ 支持首屏全景、拖动和成员会话。[发布说明](docs/releases/v1.7.4.md)

## 1.7.3 · 2026-12-01

修复材料串用、自审误判、路径与报告冲突、交接重复或漏发、作者返修断点。支持按范围读原件、按版本复验和目录分页。样例复验回显由 10,393 降至 148 token。[发布说明](docs/releases/v1.7.3.md)

## 1.7.2 · 2026-12-01

- 项目首页 README 默认使用简体中文，保留英文入口。
- 看板在工牌、成员列表、消息和提及菜单统一显示子 agent 的职责名。工作状态单独显示，同名成员可在选择器中区分。

[发布说明](docs/releases/v1.7.2.md)

## 1.7.1 · 2026-12-01

- 看板就绪后先在聊天里发链接，派发前声明全部环节，最终回复保留入口。
- `ready` 核对会话、时间和页面，并显示实际界面版本。

[发布说明](docs/releases/v1.7.1.md)

## 1.7.0 · 2026-12-01

- 按角色交接原件。执行者与复核者读取完整材料，协调者接收路径、版本和结论。
- 材料清单记录原件路径，检索索引保留全部命中。移除材料字符预算、检索上限和自动切片。旧计划的行段用作定位提示。
- 发布范围检查识别 Finder 生成的 `.DS_Store`。

[发布说明](docs/releases/v1.7.0.md)

## 1.6.1 · 2026-12-01

- 文档拆分：「读取范围与切片」从 `task-planning.md`（加入 1.6.0 的一节后已到 12 KB 上限的九成）拆成独立的 `references/reading-scope.md`，按声明、切片、清单外取证、复核者与协调者、边界分节；`SKILL.md` 按需阅读表、`long-tasks.md` 与参考索引的链接改指新文件。规则与脚本不变。

[发布说明](docs/releases/v1.6.1.md)

## 1.6.0 · 2026-12-01

- 执行者的读取范围改为数据：有写入的执行任务必须在 `reads` 声明路径或 `路径#L起-L止`，`check` 对缺失、路径不存在（上游产物除外）和行段越界直接拒绝。新增 `scripts/swarm_materials.py`：`materials` 把声明范围切成带源行号的切片（默认预算 120,000 字符，超出报错），`extract` 提供清单外的有界关键词检索（命中行 ±2 行、跨调用去重、截断明示、写入 `scope.log`，`verify` 汇总），`map` 只打印行号、标题与各节体量。复核者不切片、不限预算，只得到结构图。
- 约束成员的规则改放成员读得到的地方：任务包模板的共同背景预填「成员约定」（独立读取成组发出或脚本一次取回、回显限长且引用前回读全文、长报告分节写、进度工具不单独占一轮、落盘后必须回信正文），简报只指向它；任务包缺这段时 `check` 给出警告。依据是一次真实协作里 8 个成员会话都没有打开过技能文档。
- ZCode 成员档案：新增 `agents/zcode/swarm-executor.md` 与 `swarm-reviewer.md`（工具白名单、不再注入技能清单，正文只复述成员约定），`swarm_plan.py agents` 安装到项目或用户目录，`profiles` / `profile` 字段让简报给出 `subagent_type`，未安装时 `check` 报错。`host-adapters.md` 增加 `profile` 能力与「成员档案」一节。
- 主控等待规则上移到 `SKILL.md`：等待超时后续等前不读进度、不核对看板、不更新清单，短轮询不替代长等待；`long-tasks.md` 的合并操作与回显限长约定扩展到成员；`host-bridge.md` 的同义句改为链接。
- 新增 `tests/test_swarm_materials.py`，`tests/test_swarm_plan.py` 增加读取范围闸门、任务包约定、成员档案与简报用例。

[发布说明与验证范围](docs/releases/v1.6.0.md)

## 1.5.3 · 2026-11-30

- 事件来源的看板可直接读取 ZCode 会话记录的 token 用量：ZCode 会话内启动时自动绑定当前会话，也可用 `--zcode-session` 指定，会话须属于本工作区。该会话及其子会话的每次成功模型请求对应到成员，作为权威用量显示；没覆盖到的成员仍用 `usage` 事件，`--usage events` 可关闭读取；启动时用量库暂时读不到则保留绑定并在每次刷新时重试。只读会话归属、标题和逐次请求计数，不读消息正文。
- 成员对应规则：子会话标题里的任务 ID 直接对上成员，或经 `plan.json` 的 `owner` 归属；嵌套子会话归最近的成员祖先；协调者自己派生、未对应到成员的子会话计入主控，数量和 token 在 `warnings` 中说明。
- 房间标题改为常规字重：三维房牌与房间导航卡不再加粗。
- README 的像素公司示例图换为新版夜间外观的场景图，取自一次真实协作，只显示环节名与成员状态；旧的共享消息板截图移除，截图来源说明同步更新。
- 新增 `tests/test_zcode_usage.py`，覆盖会话树对应、嵌套子会话、失败与取消的请求、时间窗口、绑定校验与命令行参数。

[发布说明与验证范围](docs/releases/v1.5.3.md)

## 1.5.2 · 2026-11-30

- 看板增量推送：SSE 在连续版本之间只发 `delta`（变化的成员、新增消息、变化的字段），掉队或首次连接的页面仍收到完整 `state`；增量不明显小于完整快照时自动退回完整快照。页面按版本号校验，版本对不上时自动重新读取完整状态。
- `company.js` 按职责拆分：样式 `office-styles.js`、家具与房间布置 `office-props.js`、角色模型 `office-actor.js`，主文件从约 1250 行降到约 1080 行；静态资源白名单与发布清单同步。
- 新增 `tests/test_delta_push.py` 与 `tests/hq-delta.cjs`；现有 5 个浏览器回归测试在拆分前后均通过。

## 1.5.1 · 2026-11-30

- `swarm_events.py wrap`：包住一条命令，自动上报 working、completed 或 error（按退出码），透传输出与退出码；事件协议新增“自动上报”一节与宿主钩子示例。
- 事件 `usage` 新增 `source`：`provider` 按权威用量显示，缺省或 `estimate` 继续提示含估算。
- `swarm_plan.py init`：生成能通过 `check` 的计划骨架和任务包模板，不覆盖已有文件。
- `batch-scripts.md`、`batch-review.md`、`host-bridge.md` 的长段落改写为短列表，约束内容不变。

## 1.5.0 · 2026-11-30

- 技能目标从 Codex 扩展为任何大模型或 agent 宿主：`SKILL.md` 与规则改用能力名（`spawn`、`message`、`wait`、`clean-context`），新增宿主适配 (`references/host-adapters.md`)说明 Codex、Antigravity、Claude Code 与自研框架的映射和接入步骤。
- 新增宿主无关的事件流：事件协议 (`references/event-protocol.md`)、`scripts/swarm_events.py` 写入脚本，看板新增 `--source events`（`factory.py serve` 同步支持），不再依赖 Codex 会话日志；默认仍为 `--source codex`，Codex 用法不变。
- Codex 专属内容（工具名、在线唤醒桥）在相关页面顶部标明，并指向适配表；README、发布元数据与第三方说明同步为宿主无关的表述。

## 1.4.6 · 2026-11-30

- 新增单会话模式 (`references/solo-mode.md`)：宿主没有原生子 agent 工具时，按计划串行执行、明确标注“自检，非独立”，并给出升级到多成员的路径；`swarm_plan.py check --solo` 把独立性类错误降为警告并输出串行 `order`。
- `lifecycle.md`、`nested-handoff.md`、`bus-handoff.md`、`natural-batches.md` 的长段落改写为短列表与分步说明，语义不变，独立性规则在 `lifecycle.md` 中标明唯一权威位置。

## 1.4.5 · 2026-11-30

- `SKILL.md` 精简为核心流程加「按需阅读」表，批次续接、统计用量等进阶内容只在对应场景下才读取参考文档。
- 去除重复规则：短报格式、独立复核与复验、重试边界各保留一个权威位置，其余文件改为链接；新增「选哪种交接方式」决策表。
- 派发简报改为「共享任务包 + 路径」：`swarm_plan.py brief` 生成约 6–8 行简报，成员只读共同背景与自己那一节。
- 新增 `swarm_plan.py verify`，用真实成员对账计划；看板新增 `/api/state?brief=1` 精简状态，并按版本缓存 SSE 与 `/api/state` 的序列化结果。

## 1.4.4 · 2026-11-30

- 文档分层解耦：`shared-board.md`（约 39 KB）与 `dashboard.md` 按主题拆为 `references/` 下的小文件（交接、协作约定、批次工具、接续、宿主、看板），`shared-board.md` 改为索引，`SKILL.md` 补参考索引，正文逐行保留。
- 新增 `tests/test_docs.py`：每个 Markdown ≤ 12 KB、LF、单 H1、围栏闭合，相对链接与锚点有效。

- 新增任务拆分指南 (`references/task-planning.md`)与只读校验脚本 `scripts/swarm_plan.py`：按产物切分任务、依赖分波、先声明环节、复核者独立性与复核覆盖在首次派发前机械校验；`SKILL.md`「确定分工」指向该指南。
- Swarm HQ 像素公司外观重做：夜间霓虹配色、瓦片地板、发光灯带与窗带、书架/饮水机/白板等房间细节、更清晰的房间门牌、角色服饰与发型细节；修复睡觉趴桌穿模；点击空白处、页面其他区域或按 Esc 可取消选中，详情卡同步复位。
- 修复 Windows 默认编码下读取 UTF-8 的 JSON/会话日志、配置文件的问题；无法创建符号链接的系统自动跳过符号链接测试。
- 发布指南的打包产物名、标签与发布说明链接改为按 `VERSION` 取值，不再写死旧版本号；README 补充 Windows 命令说明。

更早版本见[历史版本记录](docs/changelog-archive.md)。
