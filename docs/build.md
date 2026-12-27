# 从源码构建

## Ubuntu

在 Ubuntu 24.04 amd64 上使用稳定版 Rust 和 Python 3.12。需要先安装 [Ubuntu 构建工作流](../.github/workflows/ubuntu.yml) 中列出的系统依赖和 `python3-venv`、`build-essential`。在仓库根目录运行以下命令。

```bash
python3 -m venv build/linux-env
source build/linux-env/bin/activate
python -m pip install -r native/ubuntu/requirements.txt
bash native/package-ubuntu.sh
```

生成的安装包和 SHA-256 文件位于 `dist/`。工作流在临时桌面会话中安装并测试软件，随后卸载。

## macOS

在目标架构的 Mac 上安装 Xcode 命令行工具（含 Swift）、稳定版 Rust 和 Python 3.13。在仓库根目录运行以下命令，脚本会下载并校验 FFmpeg 源码。完成构建、签名、解析和窗口启动测试后，将 DMG 和校验文件写入 `dist/`。窗口测试需要图形会话。

```bash
python3.13 -m venv build/mac-env
source build/mac-env/bin/activate
python -m pip install -r native/macos/requirements.txt
bash native/package-macos.sh
```

## Windows

需要 Windows x64、MSVC C++ 构建工具、支持 Rust 2024 edition 的稳定工具链、Python 3.14 x64、WebView2 和 NSIS 3。请将 `makensis.exe` 加入 PATH。视频辅助程序的首次构建还需要 MSYS2 UCRT64（默认位于 `C:\msys64`）、GCC、binutils、zlib 和常用 Unix 构建工具。构建脚本会下载已固定校验值的 FFmpeg 和工具依赖，后续构建可复用本地结果。在项目根目录运行 PowerShell 命令。

```powershell
py -3.14 -m venv build/.venv
build/.venv/Scripts/python.exe -m pip install -r requirements-dev.txt
.\native\package.ps1
cargo test --locked --release --manifest-path native/service/Cargo.toml
cargo test --locked --release --manifest-path native/parser/Cargo.toml
build/.venv/Scripts/python.exe -B tools/check_parser.py build/native-package/worker
build/.venv/Scripts/python.exe -B tools/check_release.py build/native-package/worker
build/.venv/Scripts/python.exe -B tools/bench_service.py build/native-package/worker
```

输出目录为 `build/native-package` 和 `dist`。

## 运行架构与测试

- `native/src` 是 Rust 桌面程序，负责托盘、快捷键、系统监听及 WebView 窗口。界面沿用 `web` 下的 HTML、CSS 和 JavaScript。
- `native/service` 编译成独立的 `smartbox-service`，只监听本机回环地址。设置、SQLite、调度、增量扫描、文本读取、图片预览、分类与归档、搜索、模型调用、工作流、ZIP 和 Excel 导出由 Rust 执行。关闭窗口并完成待处理任务后，服务可休眠。文件变化或重新打开窗口可将它唤醒。
- `native/parser` 编译成独立的 Rust 程序 `smartbox-parser`，按文件启动，通过临时目录返回结果，完成即退出。调用时不传入桌面会话密钥或模型配置。进程仍具有当前用户权限。
- 安装目录无需 Python 解释器。构建工具使用 Python 生成图标、制作测试样本，并从固定版本的 pypdfium2 安装包取出 PDFium 原生动态库和许可文件。Windows 可用 `.\native\package.ps1 -StageOnly` 仅生成测试目录。
- 旧的 `native/engine` 扩展和 Python 业务代码保留用于开发对照及旧库兼容测试，桌面服务不加载它们。1.0.1 使用旧架构。
- Rust 集成测试在临时目录中直接启动服务，使用模拟模型验证并发更新和问答选材。打包后运行 `tools/check_release.py` 检查旧库兼容、解析器和接口。用 `tools/bench_service.py` 测量 600 个合成文件去重后的本机 HTTP 请求耗时，Windows 另记录服务进程内存。[早期测试数据](../CHANGELOG.md)测量的是业务层调用，不能直接与 HTTP 耗时比较。

### 解析器支持范围

| 内容 | 本地处理方式 |
| --- | --- |
| PDF | PDFium 读取文字和渲染页面，在文字不足时尝试 OCR。记录页码和来源位置，支持封面、证据页及图表预览。受密码保护的文件会提示用户。 |
| Word | DOCX、DOCM 读取段落、表格和图表缓存。旧版 DOC 读取 Word 97–2003 正文。 |
| Excel | XLSX、XLSM 和 XLS 读取工作表、行和已存储的单元格值。保留行号，支持日期，不执行宏或重算公式。 |
| PowerPoint | PPTX、PPTM、PPSX 和 PPSM 按演示顺序提取文字和图表缓存。封面使用内嵌缩略图，不解码幻灯片中的视频。旧式 PPT 和 PPS 按当前版本的幻灯片目录读取标题、正文、文本框及表格文字，跳过备注和母版。受密码保护的旧版演示文稿不能读取。 |
| 图像和独立视频 | 图片按拍摄方向校正，必要时旋转后重试 OCR。视频抽取一帧供 OCR 和视觉模型复用，不转写音频。 |

Windows 先尝试使用系统媒体接口，取帧失败时自动调用随包提供的精简 FFmpeg 9.1。它只能从 Rust 传入的已打开文件读取数据，不包含网络协议。两条取帧路径都使用 Windows 本地 OCR，支持的语言取决于系统语言包。macOS 优先用内置 FFmpeg 取帧，解码失败时再用 AVFoundation。OCR 使用系统 Vision。Ubuntu 通过系统 Tesseract 和 FFmpeg 处理。这些平台使用相同的 Rust 解析器入口。单个文件的入库正文沿用 10 万字符上限。

`tools/check_parser.py` 使用临时生成的文档、旋转图片和短视频，检查图表、原文位置、OCR 及预览。可在命令末尾追加旧版 worker 目录进行同样的测试。测试程序本身使用 Python，在运行时不需要随应用分发。

### 旧版演示文稿与 Windows 视频兼容性

- 升级后首次启动会把只登记了文件信息的 PPT、PPS 和上次解析失败的受支持视频重新加入本地队列。保留手动标签、显示名和置顶状态。已有成功结果不会被强制重建。
- PPT 正文读取遵循 [MS-PPT 对象目录](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-ppt/1fc22d56-28f9-4818-bd45-67c2bf721ccf) 和[幻灯片顺序](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-ppt/cb3376a8-6bd6-4c62-b579-081eef2195b5)。图片里的字、独立备注和内嵌视频不作为幻灯片正文。
- Windows 视频支持 MOV、MP4、M4V、MKV、AVI、WebM、WMV。使用 `build/.venv/Scripts/python.exe -B tools/check_video_windows.py` 可在本地生成 8 种编码的短片，分别验证自动选择和仅使用内置解码器的取帧与 OCR。损坏、受保护或超出解码器支持范围的视频仍可能读取失败。
- [FFmpeg](https://ffmpeg.org/download.html) 构建选项见 [build-video.sh](../native/build-video.sh)，源码和许可说明见 [video-sources.txt](../native/video-sources.txt)。macOS 版本见[构建脚本](../native/build-video-macos.sh)和[许可说明](../native/macos/video-sources.txt)。两个平台日常运行均无需另装 FFmpeg 或 Python。

[返回首页](../README.md)
