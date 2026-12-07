# Swarm Factory 2.2.0 本地发布验证

验证对象是发布工具生成的 GitHub 源码包，SHA-256 为 `ab8ad79e3149f99ab5ba82c871949dd4189bebafddad28cbb5833aa89f34936e`。安装实测和全套检查分别在新临时目录解压同一份 ZIP。发行包及源码包清单中的每个文件都已核对 Git 暂存内容。[双语发布说明](../../docs/releases/v2.2.0.md)

## 干净安装与真实交付

从源码包运行 `tools/package_release.py --install-local`。空白用户目录中仅挂入宿主认证。通过 Codex 查询安装器登记的两个钩子，核对命令指向已安装快照，再在临时配置中信任这两个具体命令的宿主哈希。使用正常的钩子信任检查启动 Codex CLI 0.171.0。

从原压力批次 `2b7b9bcc` 的副本保留封存回执，仅移除原先已经发布的最终正文。模型在同一会话中执行安装入口的 `batch status --brief`，然后提交 “The independent review is sealed.”。Stop 钩子返回缺少本次复核投递引用的理由。模型现场确认 `final-handoff.txt` 仍不存在，随后补入 `native.json#/5` 并成功交付。最终消息、CLI 导出的正文与发布文件一致，封存回执摘要全程一致。本次实测复用了已有独立签核。[实际首稿、拒绝理由及获准正文](installed.json) · [实测程序](live_install.py)

## 源码包与压力回执

CI 先打包，再从解压目录运行 Python 测试、五组回执重放、发行清单检查和看板布局测试。双拒绝三份回执分别核验首次写检查点被拒、缺引用首稿被拒、同一会话纠正、一次独立复核投递及成功封存。三份均保持原评分 9/10。[工作流](../../.github/workflows/check.yml) · [压力实验评分](../gate-stress/evidence/scores.json)

初次浏览器检查发现，暂停后第一次读取的审计快照可能仍是暂停前的位置，第二次读取才得到暂停帧。现在暂停渲染即时发布快照，网格回归等待首个暂停帧，再触发下一次渲染，核对两个不同暂停帧的位置完全一致。

在 macOS、Python 3.10.12 和 Node 22.17.1 上，201 项单元测试、五组回执重放、看板布局检查和七个浏览器脚本全部通过。另行校验 ZIP 内所有文件摘要，从该源码重新生成两个 ZIP，核对源码包可逐字节复现，并核对发行包摘要。复跑时向 `check_source.py` 提供源码 ZIP、输出 JSON 路径，以及可用的 `PLAYWRIGHT_MODULE`、`CHROME_PATH` 和 Node 22 的 `NODE_BINARY`。[逐项退出码和输出](checks.json) · [本地检查程序](check_source.py)

对解压后的发行包执行 `ferry skill lint .`，退出码为 0。Ferry 提示随包的 Three.js 核心文件为 1440.23 KB，超过单文件 1 MB 提示阈值。整包通过 15 MB 检查。仓库自带的 JPG 被识别为二进制资源。这里记录的是本地预检，远端 CI、发布标签和发布平台扫描均未执行。[Ferry 结果](ferry.json)
