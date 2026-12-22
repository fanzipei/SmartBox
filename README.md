# SmartBox

SmartBox 是一个支持 Windows、macOS 和 Ubuntu 桌面的文件整理和检索工具。选择一个本地文件夹后，可以用文件正文、标签、图片文字和 AI 摘要查找文件，也可以把一批材料中的固定字段整理成表格。

[下载 Windows x64 安装包](https://github.com/fanzipei/SmartBox/releases/latest) · [下载 macOS 测试版](https://github.com/fanzipei/SmartBox/releases/tag/v1.0.1) · [下载 Ubuntu 测试版](https://github.com/fanzipei/SmartBox/releases/tag/v1.0.1) · [查看发布记录](https://github.com/fanzipei/SmartBox/releases)

[图解上手](#图解上手) · [安装](#安装) · [第一次使用](#第一次使用) · [连接设置](#连接设置) · [文件安全和隐私](#文件安全和隐私) · [从源码构建](#从源码构建)

## 图解上手

下面用虚构的「城市观鸟」项目演示一次月报整理。截图使用 SmartBox 桌面端的实际界面，文件、检索结果、台账和问答均为模拟数据。

![SmartBox 文件页，顶部切换目录，左侧按标签浏览，中间显示文件摘要和操作](docs/screenshots/library.png)

### 1. 建好目录，让新文件归位

首次启动时选一个本地文件夹。点击文件页顶部的 **新建目录**，填入目录名和用途。已有目录时，从 **管理目录** 进入。

例如，给「活动档案」写上“保存每场活动的签到统计、活动纪要和复盘记录”。检查自动生成的归档关键词，再决定是否勾选 **自动接收匹配的文件**。开启后，SmartBox 会把根目录中匹配明确的文件移进去。想自己决定放在哪里，可以像图中的「运营资料」一样使用手动整理。

<details>
<summary>查看三个示例目录的用途和归档方式</summary>

<img src="docs/screenshots/folders.png" alt="目录管理中，自然课堂和活动档案自动归档，运营资料仅手动整理" width="560">

</details>

### 2. 只记得正文里的一个词，怎么找文件？

想找“哪两次活动见到了白鹭”，可以这样查。

1. 切换到 **活动档案**，依次点选 `#观鸟` 和 `#活动记录`，保留 **同时满足**。
2. 输入 `白鹭`，点击 **本地查找**。两份文件名里都没有“白鹭”，但结果中的正文片段显示了观测记录。
3. 点击文件名看详情，或点 **打开** 查看原件。如果只记得大意，可在配置模型后试用 **智能搜索**。

![组合两个标签搜索白鹭，命中湖畔晨观和河口观察两条记录](docs/screenshots/search.png)

想扩大范围，切换到 **满足任一**。发现漏标的文件时，把左侧标签拖到文件名上，或从文件右侧的 **⋯ → 编辑名称 / 标签** 手动修改。

### 3. 让每场活动自动填入同一张表

打开 **工作流 → 自定义**。已有工作流时，先点 **新建工作流**。将所在目录设为「活动档案」，标签填 `观鸟`，提取字段填 `活动名称，日期，地点，签到人数`。勾选 **同时处理已有的匹配文件** 并保存，旧记录和以后新增的匹配文件就能用同一套规则整理。

<details>
<summary>查看「观鸟活动台账」的规则填写示例</summary>

<img src="docs/screenshots/rule.png" alt="新建工作流，选择活动档案和观鸟标签，设置四个提取字段，并勾选同时处理已有文件" width="500">

</details>

![观鸟活动台账列出五场活动、签到人数、来源文件和核对状态](docs/screenshots/workflow.png)

例子里有 5 条记录，其中「候鸟追踪」缺少签到人数。点 **待核对** 找到这行，打开 **来源文件** 核实，再点 **编辑** 补充。确认后点 **导出全部 Excel**。如果原件也没写人数，先保留空值，别把它当成 0。

### 4. 汇总月报，逐条核对出处

打开 **知识助手**，选择 `#观鸟`，输入问题并点 **预览可用资料**。

> 5 月一共举办了几场观鸟活动？请按日期列出地点、签到人数和来源，并汇总总人次。

<details>
<summary>查看发送前的本地预览</summary>

![发送前的三份候选资料，展开第一份可阅读即将发送的原文](docs/screenshots/preview.png)

</details>

展开候选片段，取消勾选无关或不适合外发的内容，再点 **发送所选资料并生成回答**。示例中三场签到数相加为 **86 人次**。如果同一个人参加了多场，就不能把这个数直接写成 86 位参与者。

![知识助手按日期列出三场活动，表格中的每一行都带有来源编号](docs/screenshots/answer.png)

<details>
<summary>点击回答里的 [1]，核实“32 人”来自哪里</summary>

引用窗口会显示原文位置和本次回答用到的片段。要看上下文，点 **打开原文件**。

![引用窗口高亮第一段中的现场签到 32 人，并提供打开原文件按钮](docs/screenshots/citation.png)

</details>

### 5. 用易读的文件名打包，保留原件

回到 **文件**，清空搜索，勾选 5 月的三份记录，点 **打包所选**。逐项对照「包内文件名」和「原始来源」，移除不需要的文件后点 **保存 ZIP**。

下图中，硬盘上的 `记录_0524.docx` 在压缩包里叫 `湖畔晨观 · 活动记录.docx`。要改包内名称，先在文件的 **编辑名称 / 标签** 中设置显示名称。

![ZIP 清单对照三份文档的包内文件名、原始路径和大小，支持逐项移除](docs/screenshots/zip.png)

## 安装

### Ubuntu 24.04 LTS 桌面版（amd64）

在 [Ubuntu 发布页](https://github.com/fanzipei/SmartBox/releases/tag/v1.0.1) 下载 `.deb` 包和配套的 `.sha256` 文件。适用于 Intel 和 AMD 的 64 位 x86 电脑。在下载目录运行以下命令，确认校验结果为 OK 后安装。

```bash
sha256sum -c smartbox_1.0.1-1_amd64.deb.sha256
sudo apt install ./smartbox_1.0.1-1_amd64.deb
```

从应用程序菜单打开 SmartBox，或以普通用户运行 `smartbox`。安装时 APT 会从系统软件源补齐 WebKitGTK、Tesseract 中英文识别数据和 GNOME 密钥环等依赖。无需另外安装 Python。首次保存 API Key 时可能需要解锁登录密钥环。

- 关闭主窗口后，程序继续在后台运行。再次启动 SmartBox 可唤出窗口。托盘显示取决于桌面是否支持 AppIndicator。退出可用托盘菜单或 `smartbox --quit`。
- X11 下默认快捷键为 Ctrl + Shift + Alt + B。Wayland 下请在系统「键盘」设置中为命令 `smartbox` 自行绑定快捷键。
- 退出程序后，运行 `sudo apt remove smartbox` 卸载。原始资料和用户索引会保留。此测试版提供 SHA-256 校验文件，未配置签名软件源。

### macOS 14 及以上

1. 在「关于本机」查看芯片。在 [Mac 发布页](https://github.com/fanzipei/SmartBox/releases/tag/v1.0.1) 选择 Apple 芯片用的 `arm64` 或 Intel 用的 `x86_64` 镜像，配套的 `.sha256` 文件用于校验。把两个文件放在同一目录，进入该目录运行 `shasum -a 256 -c 文件名.dmg.sha256`。
2. 打开 DMG，将 **SmartBox** 拖到 **Applications**，推出镜像，再从「应用程序」启动。已内置解析器，图片与扫描 PDF 使用系统 Vision 识别。
3. 测试版仅做了本地签名（ad hoc），未经 Apple Developer ID 签名或公证。若系统拦截，确认下载来源和校验值后可参阅 [Apple 的打开说明](https://support.apple.com/zh-cn/guide/mac-help/mh40616/mac)。请保留系统安全设置。
4. 根据需要授权访问所选文件夹。关闭窗口后可从菜单栏或程序坞重新打开。要随登录启动，可自行添加到系统的「登录项」。

### Windows x64

在 Releases 下载 `SmartBox-Setup-1.0.1-x64.exe`。安装前可用 PowerShell 的 `Get-FileHash` 核对同页的 SHA-256 文件。安装包未签名。需要可用的 Microsoft Edge WebView2 Runtime。

## 第一次使用

1. 启动后确认默认的「文档」下的 SmartBox 文件夹，或点「浏览」选择其他位置。建议先用少量非敏感文件试用。新安装时不预建分类目录。
2. 在「设置与连接」填写大模型 API 并保存。勾选「启用 AI」后才允许自动发送文件片段和图片。暂时关闭 AI 时仍可使用本地索引、标签和关键词搜索。
3. 在「管理目录」添加工作区，写明用途和关键词。例如创建「教学」，填写“存放授课课件、课程讲义和实验指导书”。已有一级子目录也能作为工作区切换。
4. 将文件放进工作区，查看「处理进度」。第一次索引或处理扫描件可能需要一些时间。关闭窗口后仍在后台运行。Windows、macOS 和 X11 下可按 **Ctrl + Shift + Alt + B** 唤出窗口（Mac 上 Alt 为 Option），也可在设置中更改。Wayland 用户请在系统键盘设置中绑定快捷键。

升级前请先退出旧版。Windows 安装程序为当前用户创建桌面快捷方式和登录启动项。

## 连接设置

使用兼容 OpenAI Chat Completions 的 API。Base URL 填到服务根路径，如 `https://example.com/v1`，程序会追加 `/chat/completions`。模型名称要与服务端提供的标识一致。

| 设置 | 用途 |
| --- | --- |
| 大模型 API（必填） | 填写 Base URL、模型名称、API Key。未启用小模型时，所有需要模型的请求都走此连接。要分析图片，请使用支持图文输入的模型。 |
| 小模型（可选） | 勾选后独立填写地址、文本模型和密钥。短文本、信息抽取等优先使用小模型。长输入、复杂问答使用大模型。 |
| 小模型的视觉模型（可选） | 填写同一服务提供的视觉模型名称。留空时图片交给大模型。 |

- 在大模型或小模型旁点击 **测试连接**，立即使用当前填写的 Base URL、文本模型和密钥发送一条简短测试消息。测试不发送资料，也不验证识图能力。确认显示的地址和模型正确后，点 **保存设置** 才会用于后续任务。
- 本机免密服务可以填写 `http://127.0.0.1:8080/v1` 并留空密钥。远程服务请使用 HTTPS。同一地址下密钥留空会保留原值。更换地址时请填写新密钥，或确认新地址可信后选择复用已保存的密钥。切换至本机免密服务时可选择保存时移除旧密钥。
- 软件不预置个人模型地址或 API Key。Windows 版使用当前用户的 DPAPI 保护已保存的密钥。macOS 版将加密 API Key 的密钥保存在登录钥匙串中。Ubuntu 版通过 Secret Service 保存加密密钥。请勿把密钥写进目录说明、截图或公开仓库。

## 常用功能

- **搜索与浏览**　按名称、路径、正文或多个标签筛选，支持联想建议、最近访问、置顶和缩略图。智能搜索从本地候选中筛选相关内容。
- **文档处理**　解析常见 Office 文件、PDF、图片和 ZIP。扫描件会尝试本地 OCR，识别结果受清晰度和本机可用的 OCR 语言影响。
- **虚拟整理**　可以修改显示名、手动加标签和拖拽整理。相同内容的多个副本合并展示，保留原始路径。导出 ZIP 前可以预览清单，导出使用虚拟名称。
- **工作流**　在工作流中指定范围和字段，例如专利号、发明人、专利类型。可以回填已有文件，查看来源、修改或核对结果、导出 Excel。专利流程支持拆分多项专利和按专利号去重。正式填报前请复核原件。
- **知识助手**　基于当前工作区的材料生成答案或填报草稿，结合引用定位原文。

## 文件安全和隐私

- 标签和虚拟名称不会改动原文件。**自动归档会移动文件**。按目录规则归档根目录的文件时，或启用自动整理「文档」顶层文件后，请注意右下角的移动通知和撤销按钮。文档顶层整理默认关闭。
- 工作区的 `README/` 存放目录描述、`config.json` 及 `tags.md`、`search.md`、`ask.md` 等规则，不作为资料索引。系统文件、临时文件和旧的顶层「文献」目录也会跳过。
- 文件夹断开时会暂停处理，提示重连或改选目录。也可在「设置与连接」修改路径。切换目录不会搬移旧目录中的文件。原有索引和部分配置会留在本机，切换工作区不提供用户间的安全隔离。
- Windows 本地数据保存在 `%APPDATA%\SmartBox`，macOS 保存在 `~/Library/Application Support/SmartBox`，Ubuntu 默认保存在 `~/.local/share/smartbox`（遵循 XDG_DATA_HOME）。索引可能含有正文、识别文本和工作流结果，请保护该目录。备份时先从托盘退出，再分别备份资料和应用数据。
- 使用外部模型时，选取的文本、文件名、图像或问题可能发送到所配置的服务。请确认服务的数据处理方式和文件的使用权限。关闭 AI 可停止新的自动模型分析。

## 从源码构建

### Ubuntu

在 Ubuntu 24.04 amd64 上使用稳定版 Rust 和 Python 3.12。需要先安装 [Ubuntu 构建工作流](.github/workflows/ubuntu.yml) 中列出的系统依赖和 `python3-venv`、`build-essential`。在仓库根目录运行以下命令。

```bash
python3 -m venv build/linux-env
source build/linux-env/bin/activate
python -m pip install -r native/ubuntu/requirements.txt
bash native/package-ubuntu.sh
```

生成的安装包和 SHA-256 文件位于 `dist/`。工作流在临时桌面会话中安装并测试软件，随后卸载。

### macOS

在目标架构的 Mac 上安装 Xcode 命令行工具（含 Swift）、稳定版 Rust 和 Python 3.13。在仓库根目录运行以下命令，脚本完成构建、签名、解析和窗口启动测试后，将 DMG 和校验文件写入 `dist/`。窗口测试需要图形会话。

```bash
python3.13 -m venv build/mac-env
source build/mac-env/bin/activate
python -m pip install -r native/macos/requirements.txt
bash native/package-macos.sh
```

### Windows

需要 Windows x64、MSVC C++ 构建工具、支持 Rust 2024 edition 的稳定工具链、Python 3.14 x64、WebView2 和 NSIS 3。请将 `makensis.exe` 加入 PATH。在项目根目录运行 PowerShell 命令。

```powershell
py -3.14 -m venv build/.venv
build/.venv/Scripts/python.exe -m pip install -r requirements-dev.txt pyinstaller
.\native\package.ps1
$env:PYTHONPATH = "$PWD\build\engine"
build/.venv/Scripts/python.exe -B -m unittest discover -s tests
```

输出目录为 `build/rust-package` 和 `dist`。桌面版不再打包旧素材库使用的 TinyCLIP 和 ONNX Runtime。

`native/src` 管理托盘、快捷键、系统监听及 WebView2、WebKit 或 WebKitGTK 窗口。`native/engine` 负责本机 HTTP 传输、公开设置、SQLite、任务调度、增量扫描、文件校验与归档、文件分组、关键词评分、多标签筛选、模型 HTTP 请求、工作流候选与纠正规则、ZIP 和 Excel 导出。桌面版只监听本机回环地址。关闭窗口并完成待处理任务后，处理服务可休眠，文件变化或打开窗口时唤醒。


## 1.0 进程与测试

- SmartBox.exe 是 Rust 托盘和窗口程序。smartbox-service.exe 运行 Python 业务层与 Rust 扩展，处理工作区策略、端点编排、模型选择、缩略图和字段抽取。打开界面时仍需该服务。
- Rust 直接读取常用 UTF-8 文本。PDF、Office、图片 OCR、视频抽帧及模型需要的画面由独立的 smartbox-parser.exe 按文件处理，结束后退出。解析器与服务共享安装目录中的运行库。通过临时目录交换结果，不传入桌面会话密钥或模型配置。进程隔离用于故障恢复，解析器仍具有当前 Windows 用户权限。
- 运行 tools/bench_release.py 可用 600 个临时文件记录做离线列表和中文检索性能测试。运行 tools/check_release.py 可检查已打包服务和独立解析器。测试均使用临时目录，无需真实模型密钥。

### Windows x64 本机测试记录

在同一台机器、同一组临时数据上测试。每轮预热后连续执行 20 次，表中为中位耗时，单位为毫秒。列表包括标签统计；检索包括父标签筛选和中文正文匹配。0.6.1 与 1.0.0 在最终对照中连续运行，中间各版在各自发布前运行，机器负载可能不同。

| 版本 | 列表 | 检索 | Python 自动化测试通过数 |
| --- | ---: | ---: | ---: |
| 0.6.1 | 63.58 | 47.44 | 137 |
| 0.7.0 | 56.20 | 71.18 | 137，另行验证标签与副本范围 |
| 0.8.0 | 11.93 | 29.25 | 140 |
| 0.9.0 | 12.78 | 27.49 | 141 |
| 1.0.0 | 10.48 | 25.95 | 144 |

合成数据以无摘要的文本文件为主。测试覆盖业务层查询，不含窗口渲染、真实模型推理或网络耗时。各版均通过文件列表前端测试。1.0.0 另用打包后的服务和解析器验证了图片与 PDF 的 Windows OCR、Word、Excel、PPTX、UTF-8 文本、损坏文件及连续 25 次状态请求。没有进行多日常驻测试。
