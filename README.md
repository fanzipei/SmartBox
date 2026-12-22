# SmartBox

SmartBox 是一个常驻 Windows 托盘的文件整理和检索工具。选择一个本地文件夹后，可以用文件正文、标签、图片文字和 AI 摘要查找文件，也可以把一批材料中的固定字段整理成表格。

[下载 Windows x64 安装包](https://github.com/fanzipei/SmartBox/releases/latest) · [查看发布记录](https://github.com/fanzipei/SmartBox/releases)

## 第一次使用

1. 在 Releases 下载 `SmartBox-Setup-0.7.0-x64.exe`。安装前可用 PowerShell 的 `Get-FileHash` 核对同页的 SHA-256 文件。安装包未签名。需要可用的 Microsoft Edge WebView2 Runtime。
2. 启动后确认默认的「文档」下的 SmartBox 文件夹，或点「浏览」选择其他位置。建议先用少量非敏感文件试用。新安装时不预建分类目录。
3. 在「设置与连接」填写大模型 API 并保存。勾选「启用 AI」后才允许自动发送文件片段和图片。暂时关闭 AI 时仍可使用本地索引、标签和关键词搜索。
4. 在「管理目录」添加工作区，写明用途和关键词。例如创建「教学」，填写“存放授课课件、课程讲义和实验指导书”。已有一级子目录也能作为工作区切换。
5. 将文件放进工作区，查看「处理进度」。第一次索引或处理扫描件可能需要一些时间。关闭窗口后仍在托盘运行，双击托盘图标或按 **Ctrl + Shift + Alt + B** 唤出窗口。快捷键可在设置中更改。

升级前请在系统托盘退出旧版。安装程序为当前用户创建桌面快捷方式和登录启动项。

## 连接设置

使用兼容 OpenAI Chat Completions 的 API。Base URL 填到服务根路径，如 `https://example.com/v1`，程序会追加 `/chat/completions`。模型名称要与服务端提供的标识一致。

| 设置 | 用途 |
| --- | --- |
| 大模型 API（必填） | 填写 Base URL、模型名称、API Key。未启用小模型时，所有需要模型的请求都走此连接。要分析图片，请使用支持图文输入的模型。 |
| 小模型（可选） | 勾选后独立填写地址、文本模型和密钥。短文本、信息抽取等优先使用小模型。长输入、复杂问答使用大模型。 |
| 小模型的视觉模型（可选） | 填写同一服务提供的视觉模型名称。留空时图片交给大模型。 |

- 先保存，再分别点击测试连接。测试发送简短文本，无法验证模型的识图能力。
- 本机免密服务可以填写 `http://127.0.0.1:8080/v1` 并留空密钥。远程服务请使用 HTTPS。更换服务地址时需重新输入密钥，避免将旧密钥发送给新服务。
- 软件不预置个人模型地址或 API Key。Windows 版使用当前用户的 DPAPI 保护已保存的密钥。请勿把密钥写进目录说明、截图或公开仓库。

## 常用功能

- **搜索与浏览**　按名称、路径、正文或多个标签筛选，支持联想建议、最近访问、置顶和缩略图。智能搜索从本地候选中筛选相关内容。
- **文档处理**　解析常见 Office 文件、PDF、图片和 ZIP。扫描件会尝试本地 OCR，识别结果受清晰度和本机可用的 OCR 语言影响。
- **虚拟整理**　可以修改显示名、手动加标签和拖拽整理。相同内容的多个副本合并展示，保留原始路径。导出 ZIP 前可以预览清单，导出使用虚拟名称。
- **工作流**　在工作流中指定范围和字段，例如专利号、发明人、专利类型。可以回填已有文件，查看来源、修改或核对结果、导出 Excel。专利流程支持拆分多项专利和按专利号去重。正式填报前请复核原件。
- **知识助手**　基于当前工作区的材料生成答案或填报草稿，结合引用定位原文。

## 文件安全和隐私

- 标签和虚拟名称不会改动原文件。**自动归档会移动文件**。按目录规则归档根目录的文件时，或启用「自动整理 Windows 文档顶层的文件」后，请注意右下角的移动通知和撤销按钮。文档顶层整理默认关闭。
- 工作区的 `README/` 存放目录描述、`config.json` 及 `tags.md`、`search.md`、`ask.md` 等规则，不作为资料索引。系统文件、临时文件和旧的顶层「文献」目录也会跳过。
- 文件夹断开时会暂停处理，提示重连或改选目录。也可在「设置与连接」修改路径。切换目录不会搬移旧目录中的文件。原有索引和部分配置会留在本机，切换工作区不提供用户间的安全隔离。
- 本地数据保存在 `%APPDATA%\SmartBox`。索引可能含有正文、识别文本和工作流结果，请保护该目录。备份时先从托盘退出，再分别备份资料和应用数据。
- 使用外部模型时，选取的文本、文件名、图像或问题可能发送到所配置的服务。请确认服务的数据处理方式和文件的使用权限。关闭 AI 可停止新的自动模型分析。

## 从源码构建

需要 Windows x64、MSVC C++ 构建工具、支持 Rust 2024 edition 的稳定工具链、Python 3.14 x64、WebView2 和 NSIS 3。请将 `makensis.exe` 加入 PATH。在项目根目录运行 PowerShell 命令。

```powershell
py -3.14 -m venv build/.venv
build/.venv/Scripts/python.exe -m pip install -r requirements-dev.txt pyinstaller onnx tokenizers numpy
build/.venv/Scripts/python.exe -m tools.prepare_vision
.\native\package.ps1
$env:PYTHONPATH = "$PWD\build\engine"
build/.venv/Scripts/python.exe -B -m unittest discover -s tests
```

视觉资源准备脚本会下载 TinyCLIP 模型，并生成本地运行资源。输出目录为 `build/rust-package` 和 `dist`。模型来源见 [prepare_vision.py](tools/prepare_vision.py)，分发包附带 TinyCLIP 许可文件。

`native/src` 管理托盘、快捷键、系统监听及 WebView2 窗口。`native/engine` 负责本机 HTTP 传输、SQLite、任务调度、增量扫描、文件校验、关键词评分和工作流候选筛选。`smartbox` 保留 Python 的文档解析、模型调用、业务接口和字段抽取。桌面版只监听本机回环地址。关闭窗口并完成待处理任务后，处理服务可休眠，文件变化或打开窗口时唤醒。
