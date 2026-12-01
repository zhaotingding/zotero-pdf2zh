# Zotero PDF2zh 个人开发分支

## 工作区

- 本仓库包含 Zotero 插件和 Python 翻译服务。插件源码在 `plugin/src`，界面与清单在 `plugin/addon`，后端入口为 `server/server.py`。
- 本地启动入口为 `start_service.py`。已有分离部署通过 `--data-dir` 指向实际保存 `config/` 和 `translated/` 的目录；加 `--register-only` 可以单独登记当前部署。默认配置模板随仓库维护。
- 每次翻译使用 Zotero 提交时激活的 API 档案，包括地址、密钥、模型和额外参数。任务配置与共享文件隔离。仅当 Windows 个人版的 OpenAI 任务没有激活档案时，才用既有 PDF2zh 专用凭据连接官方默认地址。
- Windows 的「翻译 PDF」和「检查连接」按当前用户在 `%LOCALAPPDATA%/Zotero/PDF2zh/local-service.json` 中登记的解释器、服务源码、启动参数和数据目录启动本机 8890 服务。首次启动后端会自动登记，也可在插件设置中选择。多个翻译批次共用日志窗口，健康检查通过后提交。远程地址直接连接。
- 开发提交或合入上游后，等当前翻译完成，关闭服务窗口，再点「翻译 PDF」即可加载后端改动。`http://127.0.0.1:8890/health` 中的 `serverFile` 和 `sourceRevision` 可核对实际源码和启动修订。插件前端的改动需重新构建和安装 XPI。
- 保留用户已有代码、配置和文字修改。Git 只纳入相关源码和上游示例配置。运行环境、缓存、个人论文、译文、实际 API 配置和密钥留在部署目录。

## 开发与验证

- `main` 跟踪本仓库的 `origin/main`，供同学默认克隆或下载。开发分支显式合入原作者的 `upstream/main`，完成验证并由 WorkBuddy 审核最终提交后，通过指向本仓库 `main` 的 PR 发布。当前开发分支 `dev/zhaoting.ding` 从 `v4.1.8` 起步，个人部署相关改动与可贡献给上游的功能分别提交。
- 面向上游的改动从最新 `upstream/main` 建独立分支，复用相关提交。提交 PR 前核对上游 README 的重构公告与贡献说明。远程发布、推送、PR 和合并按用户授权执行，由上游维护者决定是否合入。
- 一个提交只处理一个问题，优先复用现有实现。为关键行为加简短注释，只加入能检出具体回归的测试。避免无关重构、配置变更和构建产物更新。
- 在 `plugin/` 执行 `npm ci`、`npm test` 和 `npm run build`；构建产物为 `plugin/build/d-<上游版本>-zotero-pdf2zh.xpi`。修改后端时使用项目独立的 Python 环境，优先用离线样例验证正常入口和相关 PDF 输出。
- 提交前逐项审阅暂存差异，记录实际验证及未验证部分。为验证代码而使用模型 API、翻译真实论文或更换日用插件，须在当前任务授权范围内。
- 每轮插件或翻译服务开发交付前，请 WorkBuddy 独立审核最终代码提交，记录提交号、发现和验证证据。阻塞问题修复后复审最终提交，审核范围和历史回归样例见[开发交接与审核](docs/reviews/workbuddy-review-handoff.md)。
