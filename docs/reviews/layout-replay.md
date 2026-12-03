# 用同一份原稿对比两次 PDF 排版

从仓库根目录运行 `tools/replay_layout.py`。工具从两个本地 Git 修订分别导出已跟踪的 `server/`，在独立进程中执行各自的公式预处理、原生 BabelDOC 排版、字体和矢量图恢复以及成品检查。固定文本回调把普通英文替换为确定的中文，保留公式和样式占位符，适合判定版面是否退化。实际模型的措辞和 API 路由需要另行验证。

使用同时装有 `server/requirements.txt` 和项目 `pdf2zh_next` 引擎的 Python 3.12 环境。第六轮验证使用 `pdf2zh-next 2.10.2`、`BabelDOC 0.7.1` 和 `PyMuPDF 1.28.2`。BabelDOC 的版面模型和字体须已缓存在本机。回放不需要 API Key，工作进程只允许 Python 回环网络连接。`git` 需要在 PATH 中，两个修订需要已在本地。候选修订须包含 `visual_math` 和成品几何检查，即 `83250ee` 或后续兼容修订。

## 三种常用运行方式

没有现成论文时，先跑自带的合成原稿。其中包含加法、嵌套乘除和条件概率式，变量和运算符分批绘制。

```sh
python tools/replay_layout.py --demo --baseline 83250ee --candidate HEAD
```

对任意本地原稿，`--pages` 使用阅读器的物理页序，从 1 开始。可以给 `3,5-7`，也可以给 `all`。页码会去重并按原稿顺序处理。`--layout lr` 同时生成单语和左右对照 PDF。下面这条命令可用于重做第六轮 AlphaGo 对照，把 `paper.pdf` 换成自己的本地原稿路径。

```sh
python tools/replay_layout.py --pdf "paper.pdf" --pages 3,4 --layout lr --baseline 01f60cc --candidate 83250ee
```

对预期应当保持原排版的对照页加 `--expect-identical`。任一选中页的像素或提取文字不同，命令以状态码 1 退出并保留报告。新旧算法应当产生不同排版的目标页可省略该参数。候选左右双语 PDF 的原文侧文字校验失败时也返回 1。环境或输入错误返回 2。

```sh
python tools/replay_layout.py --pdf "control.pdf" --pages 2,6 --baseline 83250ee --candidate HEAD --expect-identical --out dist/layout-replays
```

## 怎样读结果

每次运行都会新建目录并打印 `report.json` 的位置。目录里有选定的原稿页，以及 `baseline/` 和 `candidate/` 下可直接打开的成品 PDF。请把它们和报告放在一起复核。

审查数学修复时加 `--require-complete-math`。至少要测到一组源公式。未验证的公式、译侧残留空分句、相对基线新增的告警页码或类别，以及新增的同页正文叠印都会让严格回放返回 1。已有告警仍列在两侧的 `warnings` 中。单语没有坏例、源页没有识别出公式时，左右双语的译侧也会独立检查。

- `input` 记录原文件名、完整 SHA-256、选中页序和选页 PDF 的 SHA-256。同一论文有多个译本时，依据指纹区分。
- `sides` 记录基线和候选的 Git 对象、`server` 目录树、每份成品的 SHA-256、固定回调次数，以及各自后端返回的原文物理页码告警。`versions` 和 `fixture` 记录运行环境及回放脚本的指纹。
- `pages[].layouts` 比较对应成品页的 144 dpi 渲染像素及原始提取文字。左右双语还核对原文侧的文字，比较时忽略空白。PDF 元数据可能因生成时间而不同，请按页比较渲染和文字。
- `pages[].source_formulas` 列出源公式、坐标和边界告警。`formula_issues` 和 `overlapping_prose` 用同一候选检查器重读两边的单语成品，可核对整式缺失、边界不确定以及叠印。对原稿旋转或裁切坐标无法可靠对应的页，用 `geometry_skipped` 说明原因，仍比较成品的像素和文字。`different_pages` 汇总渲染或文字有差异的页码。

- `pages[].candidate.line_clearance` 给出单语成品中可测的公式邻行位置、字形框净空与同一横坐标的可见墨迹净空，单位为 pt。负值表示纵向侵入。`min_ink_gap_pt` 是所测邻行的最小值，`null` 表示该页没有取得可比较的墨迹对。`regressions` 汇总新增的布局告警及叠印。

先锁定输入和页码，再分别测已知坏例、原先正常的版式和未参与调整的样本。一次回放的结论限于记录的原稿、修订、参数与页码。
