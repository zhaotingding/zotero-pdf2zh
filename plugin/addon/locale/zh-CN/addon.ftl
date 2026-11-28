startup-begin = 插件加载中
startup-finish = 插件已就绪

prefs-title = PDF2zh

prefs-menu-translate = 翻译PDF
prefs-menu-cut = 裁剪PDF
prefs-menu-compare = 双语对照
prefs-menu-crop-compare = 双语对照(裁剪后拼接)

operation-progress-title = PDF2zh
local-service-waiting = 正在连接本机翻译服务，服务未运行时将自动启动…
local-service-wrong = 本机 8890 端口未返回 PDF2zh 健康状态，请检查占用该端口的服务。
local-service-missing = 尚未选择本地服务。请在 PDF2zh 设置中选择后端的 server.py 和安装时使用的 python.exe。
local-service-select-server = 选择 PDF2zh 后端目录中的 server.py
local-service-select-python = 选择安装 PDF2zh 后端时使用的 python.exe
local-service-invalid = 请从同一版本的后端安装目录选择 server.py，并选择其 Python 解释器。
local-service-timeout = 已从登记的安装位置启动服务，但 90 秒内仍未就绪。请查看翻译服务窗口中的提示。
operation-progress-processing = 正在准备请求...
operation-progress-submitting = 正在提交「{ $fileName }」...
operation-progress-accepted = 已提交，正在{ $action }「{ $fileName }」
operation-progress-running = 正在{ $action }「{ $fileName }」{ $suffix }
operation-progress-importing = 服务器已完成，正在导入「{ $fileName }」的附件...
operation-progress-file-done = 「{ $fileName }」已导入
operation-progress-file-done-review = 请核对原文页码 { $pages } 的排版 · 已导入「{ $fileName }」
operation-batch-review = { $count } 篇文献的排版待核对
operation-progress-file-failed = 「{ $fileName }」失败：{ $message }
operation-progress-waiting = 等待处理「{ $fileName }」
operation-progress-summary = 正在处理 { $done }/{ $total } 个文件
operation-action-translate = 翻译
operation-action-crop = 裁剪
operation-action-compare = 生成双语对照
operation-action-crop-compare = 生成裁剪双语对照
operation-batch-progress = 第 { $current }/{ $total } 个：{ $text }
operation-error-translate = “翻译 PDF”只支持原始 PDF。请选择原文附件或论文条目。
operation-error-crop = 当前文件不能再次裁剪。请选择原文、mono 或 dual 附件。
operation-error-compare = 当前文件不能执行“双语对照”。请选择原文或 dual 附件。
operation-error-crop-compare = 当前文件不能执行“双语对照（裁剪）”。请选择原文、dual 或 dual-cut 附件。
operation-error-crop-compare-terminal = 该 PDF 已经是“双语对照（裁剪）”结果，无需再次处理。请选择原文或 dual 附件。
operation-error-compare-terminal = 该 PDF 已经是“双语对照”结果，无需再次处理。请选择原文或 dual 附件。

operation-error-no-selection = 请先选择一个条目或 PDF 附件。
operation-error-unknown = 未知错误
operation-error-prefix = 错误：{ $message }
operation-error-single-file = 处理文件 { $fileName } 失败：{ $message }
operation-batch-started = 已开始处理 { $count } 个文件，请稍候
operation-batch-completed =
    { $kind ->
        [failed] 处理失败。失败 { $failed } 个
        [mixed] 处理结束。成功 { $succeeded } 个，失败 { $failed } 个
       *[success] 全部完成。成功 { $succeeded } 个
    }
operation-error-no-files = 服务器未返回可导入的文件
operation-error-completed-no-files = 任务已完成，但 Server 未返回任何文件
operation-error-partial-attachments = 仅导入 { $attached }/{ $total } 个附件：{ $message }

task-reconnecting = 与任务状态暂时失去联系，正在重新连接…
task-offline = 翻译服务连接中断，请检查服务后再从原始 PDF 发起翻译。
task-missing = 服务已经没有这项任务的记录，可能刚重启过。请从原始 PDF 重新发起。
task-already-running = 已在处理所选附件，本次点击不会重复提交。
