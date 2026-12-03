# Zotero PDF2zh 个人分支 · WorkBuddy 开发交接与审核

**给 WorkBuddy**　我日常用 Zotero 读中文译本。官方稳定版修复这些排版问题的节奏跟不上我的阅读需求，所以我从开源项目派生了这个分支。我遇到过好几次同一种情况。一篇论文上的公式修好了，换篇论文，下标、分数线或表格又错位，Zotero 却仍然显示已导入。请独立审查下面的代码和成品，指出能复现的 BUG、现有验收会放过的错误，以及下一轮最值得先补的检查。每轮开发都需要你审到最终的代码提交。

**首轮待审代码为 `b9b5025`，交接日期为 2026-11-28。** 这是开发侧整理的证据，WorkBuddy 的独立结论待填写。建议先跑第 3 节的离线反例，再用第 4 节的论文判断影响。

## 1. 仓库与比较基线

| 对象 | 本次核实的状态 |
| --- | --- |
| 原作者与许可证 | `guaguastandup/zotero-pdf2zh`，仓库附 GNU AGPL v3，插件包声明 `AGPL-3.0-or-later`。Zotero 菜单翻译、双语、裁剪、批处理、多种模型服务来自原项目。[原项目](https://github.com/guaguastandup/zotero-pdf2zh) · [许可证](../../LICENSE) |
| 个人分支起点 | 官方标签 `v4.1.8` 指向源码提交 `5dd2eaf019f71266764c269bbd2104b559ae95cf`。当天查询到原作者远端 `main` 已在 `e0e282b`。下列新增功能均相对于固定标签计算。[原版源码](https://github.com/guaguastandup/zotero-pdf2zh/tree/v4.1.8) |
| 本地审核目标 | `dev/zhaoting.ding` 的代码提交 `b9b502519b723e51dac7aa7176572cefd5345c4f`。相对标签新增 **25 个提交，净差异涉及 54 个文件**，包内版本仍为 `4.1.8`。本交接文档的提交另计。 |
| 个人 GitHub 远端 | 当天用 `git ls-remote` 核实 `origin/dev/zhaoting.ding` 在 `a01c69b`，只包含前 17 个提交。首轮审核请打开维护者的本地源码工作区。异机评审请先确认能取得 `b9b5025`。只收到 XPI 也会缺少 Python 服务端的改动。[个人分支](https://github.com/zhaotingding/zotero-pdf2zh/tree/dev/zhaoting.ding) |

从包含 `AGENTS.md`、`plugin/`、`server/` 的源码根目录运行。以下命令均为只读。

```powershell
git rev-parse --show-toplevel
git rev-parse 'v4.1.8^{commit}'
git rev-parse --verify 'b9b5025^{commit}'
git log --reverse --oneline v4.1.8..b9b5025
git diff --stat v4.1.8 b9b5025
```

## 2. 个人分支加了哪些提交和功能

按时间排序。序号 18–25 是上述远端尚未包含的八个代码与随附说明提交。

| 序号 | 提交 | 相对原版的变动 |
| ---: | --- | --- |
| 1 | `c008944` | 加入本机 Windows 启动脚本，记录个人分支开发约定。 |
| 2 | `b356651` | 导出时沿用原文大纲，缺失时按可识别的章节层级生成，并将目的地映射到译本。 |
| 3 | `d4a069c` | 识别整页原稿图遮住译文的情况，保留正文插图。 |
| 4 | `86233ec` | 结合图像像素与 PDF 绘制顺序处理整页覆盖。 |
| 5 | `3a04a28` | 桌面启动入口指向个人仓库后端，并沿用原部署的数据目录。 |
| 6 | `86629e0` | Zotero 翻译菜单按需启动本机服务，等待健康检查通过。该版启动方式仍依赖桌面快捷方式。 |
| 7 | `6936908` | 保护行内分式下标中的逗号，让分数线跟随译文重排。 |
| 8 | `31b24ca` | 保护带帽变量，并处理分子分母中没有逗号的行内分式。 |
| 9 | `1be72c7` | 结合字形和几何位置保护跨字体的行内公式。 |
| 10 | `56085df` | 隔离 PDF 任务，处理服务断线和进度窗口长期停在 `0/100`。 |
| 11 | `e8439f3` | 将密集结构图的矢量绘制与英文标签整体保留，图题仍可翻译。 |
| 12 | `6234927` | 按源字形基线保护变量的上下标和撇号。 |
| 13 | `0fe95d5` | 同一台机器的翻译任务复用一个可见的服务日志窗口。 |
| 14 | `4d2389f` | 保护完整关系式的等号、同列上下标和字宽。 |
| 15 | `9980e43` | 将复合公式作为整体参与换行，保护数学表格及双语版的原文页。 |
| 16 | `c71caed` | 导出时检测并尝试修复公式错位、色块遮挡及数学表格越列，记录需核对的页码。 |
| 17 | `a01c69b` | 将 Zotero 激活的 API 地址、密钥、模型和额外参数传给对应任务，隔离配置与引擎环境。Windows 个人部署另保留无激活档案时的 OpenAI 专用凭据回退。 |
| 18 | `25a79ef` | 将分数线、带文字的操作数和求和下标一起保护。 |
| 19 | `16f757e` | 清理切断单词的重复正文框，核对残留英文和脚注。 |
| 20 | `65e627e` | 追加“排版待核对”书签时保留原有章节的命名跳转目标。 |
| 21 | `4cc15bf` | 登记本机解释器、后端及数据目录，从 Zotero 直接冷启动，移除桌面快捷方式依赖。 |
| 22 | `3cc43d0` | 将正文填空线作为可重排字形，导出时核对最终绘制位置。 |
| 23 | `68b61cb` | 按原列居中语言方向表头，恢复表内数值脚标的字号与基线。 |
| 24 | `cf52fd7` | 在插件设置中说明本地服务的定位与启动方式。 |
| 25 | `b9b5025` | 在 API 列表、编辑框及密钥历史的显示层遮蔽密钥。 |

**从哪里读代码。** 前端通过 `processSingleFile` 选取附件、提交任务、轮询、导入成品。后端 `translate_pdf_next` 依次保护矢量图、复合公式和行内分式，运行翻译引擎，再恢复字形、矢量图和双语原页，最后调用 `check_output`。该函数检查原生单语及双语输出。后续裁剪、拼接、添加大纲和导入附件还会经过其他代码。旧 `pdf2zh` 引擎有独立路径。定位故障时请记录引擎、输出布局和故障首次出现的阶段。[前端任务入口](../../plugin/src/modules/pdf2zhHelper.ts) · [后端翻译入口](../../server/server.py) · [对象检测](../../server/utils/layout_audit.py) · [成品修复与回读](../../server/utils/layout_repair.py) · [大纲与复核书签](../../server/utils/auto_outline.py)

## 3. 已复现的问题与尚待独立复核的路径

### 成品检查会漏掉三种可见错误

在 `b9b5025` 上给 `check_output(source, output, repair=False)` 各传入一页合成原文和一页候选译文。原文有正文和行内 `x` 下标 `g`。坐标为 PDF 点，从页面顶部起算。用 Poppler 以 144 dpi 另行渲染，下面的“有墨像素”指灰度值小于 230 的像素。

| 候选译文 | 独立观察 | 实际返回 |
| --- | --- | --- |
| 正常中文对照 | `x` 基线 60，`g` 基线 65，有墨像素 886 | `(0, {})` |
| 只把 `g` 抬平 | `g` 基线从 65 变为 60，有墨像素总数仍为 886，同坐标对比有 120 个像素变化 | `(0, {})` |
| 页数正确，正文全部丢失 | 文字提取为空，有墨像素 0 | `(0, {})` |
| 正文仍在，最后绘制白色矩形盖住整页 | 仍能提取中文和变量，实际有墨像素 0 | `(0, {})` |
| 对照组，单独旋转译文页 90° | 坐标映射无法可靠核对 | 第 1 页报告“无法核对该页的译文坐标” |

这里的 `0` 是修复数，空字典是没有记录待核对页。`inspect_page` 从可识别的表格、横线、色块、残词等对象出发。这个例子中的独立下标和整页正文缺失都能绕过现有检查。它证明了**成品检查器能放过损坏结果**。哪一种 PDF 编码、预处理或引擎行为会在真实翻译中制造同样错误，还需沿管线单独归因。

<details>
<summary>离线复现五组结果（PowerShell）</summary>

在仓库的 `server/` 目录运行，使用带项目依赖的 Python。脚本只生成临时 PDF。

```powershell
@'
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
sys.path.insert(0, str(Path.cwd()))
import pymupdf as pdf
from utils.layout_repair import check_output

def make(path, *, chinese=False, case="ok"):
    with pdf.open() as doc:
        page = doc.new_page(width=300, height=150)
        if case != "blank":
            text = "\u4f30\u8ba1\u4f7f\u7528" if chinese else "The estimate uses"
            if chinese:
                page.insert_font(fontname="CJKTest", fontbuffer=pdf.Font("cjk").buffer)
            page.insert_text((30, 60), text, fontname="CJKTest" if chinese else "helv", fontsize=11)
            page.insert_text((135, 60), "x", fontname="tiit", fontsize=12)
            page.insert_text((142, 60 if case == "flat" else 65), "g", fontname="tiit", fontsize=8)
        if case == "covered":
            page.draw_rect(page.rect, color=None, fill=(1, 1, 1), overlay=True)
        if case == "rotated":
            page.set_rotation(90)
        doc.save(path)

with TemporaryDirectory() as tmp:
    root = Path(tmp)
    src = root / "source.pdf"
    make(src)
    for case in ("ok", "flat", "blank", "covered", "rotated"):
        dst = root / (case + ".pdf")
        make(dst, chinese=True, case=case)
        print(case, check_output(src, dst, repair=False))
'@ | python -
```

</details>

### 另有两条可直接定位的行为

| 状态 | 证据及影响 | 交给 WorkBuddy 的验证 |
| --- | --- | --- |
| 从源码追踪到界面提示缺口 | 服务端将待核对页写入 `layoutWarnings`、任务消息和 PDF 书签。Zotero 成功分支在导入后发出 `file-done`，完成窗口只接收成功数和失败数。本轮未对这个提示做实机 UI 重放。 | 以 `status=success` 且 `layoutWarnings.mono` 含第 2 页的回包走一次导入。在最终提示中能否直接看到“第 2 页待核对”？批量两篇时，提示能否对应到正确附件？[后端协议测试](../../server/tests/test_job_worker.py) · [前端导入与完成提示](../../plugin/src/modules/pdf2zhHelper.ts) |
| 已复现单语和双语同时请求、仅产出一份时发生 `IndexError` | 让 `translate_pdf_next` 返回只含 `only.mono.pdf` 的列表，调用 `_execute_translate_job`，在 `retList[1]` 处得到 `IndexError: list index out of range`。实际引擎调用层会过滤缺失文件。这两处行为在官方 `v4.1.8` 已存在。本次用测试替身复现了消费端异常。 | 分别令单语和双语缺失。错误应指出缺了哪一份，已产生的文件应能追溯。由维护者决定部分成功的交付策略。[任务收尾与引擎返回](../../server/server.py) |

## 4. 翻译验收优先改什么

| 顺序 | 要验证的行为 | 怎样判断 |
| --- | --- | --- |
| 1 | 成品页真的显示译文 | 对应原页有实质正文时，渲染最终译侧。交叉核对可见墨迹、正文区域和目标语言片段。加入整页白遮、原图覆盖、中文正文删除的失败样本，另用合法空白页、纯图页、作者姓名和参考文献防误报。先做到能标出可疑页。 |
| 2 | 同一数学对象的关系仍然正确 | 允许公式整体平移或按比例缩放，量 `g` 相对 `x` 的基线、撇号相对主字的位置、分数线两侧的操作数、根号覆盖的范围。加入“只移动一个字形或一条线”的反例，以及整式正确换行的对照。候选位置冲突时，保留成品并报告页码。 |
| 3 | 结构图、数学表格和正文之间有界限 | 在同一份成品中逐项看表头与源列中心、数值与脚标归属、相邻表格线、图中原矢量标签和图题。检查颜色块在公式下面、跨栏和跨行处无覆盖。比较修复区外的正文，防止挪公式时擦掉邻字。 |
| 4 | 审到了用户实际打开的文件 | 记录原文、引擎原始输出、修复输出、最终导入附件的文件摘要或可复现定位。对本轮涉及的单语、左右双语、上下交替及裁剪/拼接布局，核对最终译侧、原文侧、页码与大纲目的地。当前原生输出检查发生在部分派生文件生成之前，应对这些成品做独立回读。 |
| 5 | 用户能区分“已导入”“有页待核对”“任务失败” | 用有告警、无告警、少一种输出、服务中断四种任务检查 Zotero 的最终显示。保留文档名、原文物理页及原因，验证重连、重复点击和批量任务的归属。 |
| 6 | 翻译内容与 API 路由可独立核对 | 抽查否定、数量、比较方向、变量和引文与原段一一对应。请求去向用本地 A/B 模拟端点和占位密钥验证，覆盖同模型换地址/换 Key、额外参数清空和连续任务。用模拟端点实际收到的请求确认路由，缓存命中单独计数。[API 档案测试](../../server/tests/test_api_profiles.py) |

建议每轮先固定一份已知失败页、一份此前未参与调规则的论文，以及一份排版正确的对照。先写下原稿的正确关系，再看两个输出。记录“放入的坏例中报出多少、正常对照中误报多少、多少页无法核对”，并附最小裁片或坐标证据。没有覆盖的布局保留“未测”。上述反例和模拟路由可离线运行。使用付费模型或写入日用文库须另行取得授权。

**可在维护者工作区直接找的历史样本**（页码从 PDF 第一张起算，含封面）。

| 文献 | 物理页与核对点 |
| --- | --- |
| Brown · *Language Models are Few-Shot Learners* | 第 4 页，Alice 示例的填空线紧跟提示。第 6 页，六个翻译方向对准各自数字，`35.0` 的脚注 `b` 位于上标。第 11 页，职业偏差的分式中两项概率分属分子和分母。 |
| Ouyang · *Training language models to follow instructions with human feedback* | 第 6 页，式 (1) 后的正文应只出现一遍，检查 `where` 残片、`θ`、`y_w`、`y_l` 与周围中文。 |
| Mirsky、Lee · *The Creation and Detection of Deepfakes: A Survey* | 第 13 张是图 6（印刷页 `1:12`），核对英文标签、箭头和中文图题。第 16 张（`1:15`）核对 `x_g`、`x_s` 及带撇号的上下标。 |
| Liu · *Suppressing Gradient Conflict for Generalizable Deepfake Detection* | 第 5、6 页的式 (17)、(24) 周围，对照带帽变量、分数线和行内下标。 |
| Ding · 联邦对抗学习的平滑近似论文 | 第 3 页引理 1、第 4 页说明 2、第 5 页定理 4、第 6 页表 1。检查双栏正文中的根号与长分式、求和上下限和表格边线。 |
| *On the Stability and Generalization of Meta-Learning* | 算法 1 与表 2。查彩色背景是否盖住算法行、数学单元格是否越列。 |

本机源码目录的上一级有 `server/translated/`，存放这批原文和历史产物，仓库中只收代码和可分享的测试。换机器可用可获得的同版原文或合成夹具，先核对物理页与锚点文字。

## 5. 每轮怎样审核、怎样交付

1. **锁定审核对象。** 首轮比较 `v4.1.8..b9b5025`。后续填写“上次经 WorkBuddy 审核的业务提交 → 本次最终业务提交”，先确认两个对象均在手边，再查 `git diff`。遇到合入上游的改动，标出上游来源和个人增量。若部署了服务，读 `/health` 的 `serverFile` 与 `sourceRevision`。前端改动另核对实际安装的 XPI。
2. **提出可证伪的问题。** 看用户正常入口、选项、缓存和文件生命周期。按影响走相关路径，包括移除桌面快捷方式后的首次启动、同名并发任务、同模型换档案、批注附件和大纲可跳转。先用隔离目录与测试档案，材料中只用占位凭据。
3. **交回独立结论。** 每条发现写明“严重度｜提交及文件/函数｜触发输入、页码与布局｜期望 / 实际｜复现步骤或裁片｜最小修法及回归例”。标明**已复现、代码可达、待验证**之一。对照始终正常也请写明依据。最后给出**通过、需修复、证据不足**之一，附未覆盖项。阻塞项修正后，由 WorkBuddy 再审修订后的最终提交。

常规验证可从以下命令开始。使用已装好项目依赖的 Python，在 `plugin/` 使用符合 README 要求的 Node。真实论文的像素与内容验收独立于单元测试。[项目开发约定](../../AGENTS.md) · [构建说明](../../README.md) · [后端测试](../../server/tests/) · [插件测试](../../plugin/tests/) · [指定 PDF 和页码的离线排版对照](layout-replay.md)

```powershell
Push-Location server
python -m unittest discover -s tests -p "test_*.py"
Pop-Location
Push-Location plugin
npm test
npm run build
Pop-Location
```

**本轮开发侧证据。** 在本机 `pdf2zh_next 2.10.2 / BabelDOC 0.7.1 / PyMuPDF 1.28.2` 上，以只读模式重查了已有 Brown 修复版的 25 页和 Ouyang 修复版的 15 页，两份均无已知排版告警，各自含 26 和 10 个大纲项。本轮未逐条点击这些书签，也未逐句评价译文。离线反例使用同一个成品检查入口。本轮前端 25 项、后端 55 项测试全部通过，无跳过。后端复测使用测试进程专用的 `NO_PROXY=*` 和模拟 API。复核期间没有向付费模型发请求。此处记录的是审核起点，最终评语请由 WorkBuddy 署明对应提交和证据。
