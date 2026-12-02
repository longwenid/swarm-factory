# Publishing guide / 发布指南

Use this guide to prepare a source handoff or publish Swarm Factory from a computer with access to the destination repository.

本指南适用于准备源码交接包，或在能访问目标仓库的电脑上发布 Swarm Factory。

## 1. Confirm ownership and licensing / 确认权属与许可

Confirm the rights to publish the code, documentation and images. The project is distributed under the **Apache License 2.0**; the official text ships as the `LICENSE` file. Changing the license later means replacing that file with the new official text and updating the project documentation. [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0)

先确认代码、文档和图片的发布权。项目采用 Apache License 2.0 发布，正式文本随源码提供于 `LICENSE`。今后更换许可证时，以新许可证的正式文本替换该文件并同步项目文档。

Preserve the bundled Three.js MIT license and third-party notices regardless of the project license.

随附的 Three.js MIT 许可及第三方说明须一并保留。[Three.js license](assets/vendor/three/LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

## 2. Check and package the source / 检查并打包源码

### Validate the source / 验证源码

Install Python 3.10+ and Git. Node.js is required for the layout check. On Windows use `python` in place of `python3`. Run these commands from the directory containing `SKILL.md`.

安装 Python 3.10+ 和 Git。布局检查另需 Node.js。Windows 上用 `python` 代替 `python3`。在 `SKILL.md` 所在目录运行以下命令。

```sh
python3 factory.py --version
python3 factory.py check
python3 tools/package_release.py --check
python3 -m unittest discover -s tests -p 'test_*.py'
node tests/office-layout.mjs
```

These checks cover source completeness, release metadata, batch consistency, stage assignment, task-plan validation and office geometry. Symlink tests are skipped on systems that cannot create symlinks without extra privileges. Native delivery still needs evidence from actual execution. Check the README links and the screenshot when preparing the source handoff: the pixel office shows only stage names and member states.

检查覆盖源码完整性、版本元数据、批次一致性、环节归属、任务计划校验和看板布局。无法免特权创建符号链接的系统会跳过符号链接测试。原生派发与接收以实际执行记录为准。准备交接时也检查 README 链接和截图：像素公司只显示环节名与成员状态。

### Build archives / 生成压缩包

```sh
python3 tools/package_release.py
python3 tools/package_release.py --source
```

The first command creates `dist/swarm-factory-<version>.zip` with a SHA-256 checksum and per-file manifest. The second creates `dist/swarm-factory-<version>-github-source.zip` from the same release allowlist. `<version>` is the content of the `VERSION` file (currently 1.7.9). Keep previous release artifacts.

第一条命令生成 `dist/swarm-factory-<version>.zip`、SHA-256 校验值和逐文件清单。第二条命令按同一白名单生成 GitHub 源码交接包 `dist/swarm-factory-<version>-github-source.zip`。`<version>` 取自 `VERSION` 文件（当前为 1.7.9）。保留旧版本产物。

### Prepare a Ferry release / 准备 Ferry 发布

Copy the verified allowlist into an isolated source directory and include `.ferryignore`. Run `ferry skill lint` there before publishing under the existing `swarm` identity. Schedule upgrades at the appropriate boundary for active tasks and installations.

从已验证的白名单复制出隔离源码目录，额外保留 `.ferryignore`。在该目录运行 `ferry skill lint`，发布时沿用 `swarm` 身份。已有任务和安装按其实际使用情况安排升级。

## 3. Optional browser checks / 可选浏览器检查

Install Playwright and its Chromium in a separate tools directory. Point `PLAYWRIGHT_MODULE` to that installation's `node_modules/playwright`, or make the module discoverable by Node.js. The tests use an isolated browser and fixture data.

在单独的工具目录安装 Playwright 和 Chromium。将 `PLAYWRIGHT_MODULE` 指向该安装下的 `node_modules/playwright`，或让 Node.js 可以直接找到它。检查使用独立浏览器和测试数据。

| Setting / 配置 | Purpose / 用途 |
| --- | --- |
| `CHROME_PATH` | Use another compatible Chromium / 指定其他兼容的 Chromium |
| `SWARM_TEST_OUTPUT` | Select an output directory outside tracked source / 指定版本控制范围之外的输出目录 |
| `SWARM_BASE_URL` | Use a different local server address / 指定其他本机服务地址 |

The default output directory is `work/swarm/browser-checks/`. Serve the repository in one terminal.

默认输出目录为 `work/swarm/browser-checks/`。在一个终端启动本机静态服务。

```sh
python3 -m http.server 54267 --bind 127.0.0.1
```

Run the checks from the repository root in another terminal.

在另一个终端从仓库根目录运行检查。

```sh
node tests/hq-browser.cjs
node tests/hq-employment.cjs
node tests/hq-grid.cjs
node tests/hq-grid-exit.cjs
node tests/hq-control-route.cjs
node tests/hq-delta.cjs
```

The test scripts open `/assets/board.html`, intercept `/api/state` and disable streaming. Stop the temporary server in its own terminal when the checks finish.

脚本会打开 `/assets/board.html`、拦截 `/api/state` 并关闭流式更新。检查结束后在启动服务的终端关闭该临时服务。

## 4. Commit and push / 提交并推送

For a first publication from an unpacked source handoff, create an empty GitHub repository. Replace `<owner>` and `<repo>` in both README examples and the Git remote below. For a repository with an existing history, reconcile the source with that history before pushing.

首次从解包后的源码交接目录发布时，先创建空 GitHub 仓库。将两份 README 和下方远程地址中的 `<owner>`、`<repo>` 替换为真实值。目标仓库已有历史时，先核对并整合历史再推送。

```sh
git init -b main
git add .
git diff --cached --stat
git diff --cached --name-only
```

Review the staged files. Include the selected `LICENSE` and verify the source placeholders. Keep local `work/`, `outputs/`, `archive/`, `dist/`, session records, personal configuration and credentials outside version control. Use the destination computer's Git identity and authentication.

核对暂存文件，确认已包含选定的 `LICENSE`，源码里的待填项均已处理。将本地 `work/`、`outputs/`、`archive/`、`dist/`、会话记录、个人配置和凭据留在版本控制之外。提交和推送使用发布电脑上配置的 Git 身份与认证。

```sh
git commit -m "Release Swarm Factory <version>"
git remote add origin 'https://github.com/<owner>/<repo>.git'
git push -u origin main
```

## 5. Tag the release / 创建发布标签

Tag the verified commit after pushing it.

已核验的提交推送后，创建并推送标签。

```sh
git tag -a v<version> -m "Swarm Factory <version>"
git push origin v<version>
```

Create a GitHub Release from `v<version>` titled **Swarm Factory v<version>**. Use the bilingual release notes for the description. GitHub source downloads represent the tagged commit. The local ZIP files above are separately packaged artifacts. [Release notes](docs/releases/v1.7.9.md)

基于 `v<version>` 创建 GitHub Release，标题使用 **Swarm Factory v<version>**，正文使用对应版本 `docs/releases/v<version>.md` 的双语发布说明。GitHub 的源码下载对应打标签的提交，本地 ZIP 由上述打包命令生成。[当前版本发布说明](docs/releases/v1.7.9.md)
