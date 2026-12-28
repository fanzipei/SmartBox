# 从源码构建

当前主分支的运行、打包和原生测试都不需要安装 Python 或 pip。旧版开发工具与历史测试仍可在 [v1.1.0 标签](https://github.com/fanzipei/SmartBox/tree/v1.1.0) 查看。

所有命令均在仓库根目录执行。需要稳定版 Rust（支持 2024 edition）、平台编译工具链和 `curl`。首次打包会联网获取依赖。安装包输出到 `dist/`。

| 平台 | 额外准备 | 打包命令 |
| --- | --- | --- |
| Windows x64 | MSVC C++ 构建工具、WebView2、NSIS 3（`makensis.exe` 在 PATH 中）、MSYS2 UCRT64（默认 `C:\msys64`，含 GCC、binutils、zlib 和 Unix 构建工具） | `.\native\package.ps1` |
| macOS 14+ | Xcode 命令行工具、Swift、图形会话。在目标架构的 Mac 上运行 | `bash native/package-macos.sh` |
| Ubuntu 24.04 amd64 | `build-essential` 和 [Ubuntu 工作流](../.github/workflows/ubuntu.yml) 里列出的系统依赖 | `bash native/package-ubuntu.sh` |

Windows 加 `-StageOnly` 可以只生成测试目录。macOS 脚本会对应用作本地签名并运行测试。Ubuntu 工作流在临时桌面会话中检查安装、启动、密钥环和卸载。

## 源码与依赖

- [桌面](../native/src) 管理托盘、快捷键、目录监听和 WebView。界面位于 [web](../web)。
- [本地服务](../native/service/src) 负责 SQLite、任务调度、搜索、模型调用和工作流。数据库基础结构在 [index.sql](../native/service/src/index.sql)。
- [解析器](../native/parser/src) 按文件启动，完成后退出。它在当前用户权限下运行，不接收桌面会话密钥和模型配置。
- [打包工具](../native/service/examples/stage.rs) 生成图标并收集运行文件。为沿用已验证的 PDFium 版本，它把 pypdfium2 的 wheel 当作 ZIP 读取，按 [SHA-256 清单](../native/pdfium.sha256) 校验，只复制原生库和许可证。不会安装或执行其中的 Python 模块。

## 测试

前两条命令不需要打包。最后一条针对 Windows 上已生成的 `build/native-package`，也可以通过 `SMARTBOX_TEST_WORKER` 和 `SMARTBOX_TEST_APP` 指定其他平台的工作目录和桌面程序绝对路径。

```sh
cargo test --locked --release --manifest-path native/parser/Cargo.toml
cargo test --locked --release --manifest-path native/service/Cargo.toml --test desktop
cargo test --locked --release --manifest-path native/service/Cargo.toml --test desktop packaged:: -- --ignored --nocapture --test-threads=1
```

打包测试使用临时资料库、模拟模型服务和[合成样本](../native/service/tests/fixtures)，检查旧数据库升级、文件解析、来源定位、连接设置和窗口启动。基准测试导入 600 份文本，去重后保留 500 份，预热后测量 20 次本机 HTTP 请求。另可使用 Node.js 运行 `node tools/test-answer.cjs` 和 `node tools/test-connections.cjs` 检查前端。

## 解析器支持范围

| 内容 | 本地处理方式 |
| --- | --- |
| PDF | PDFium 读取文字和渲染页面，在文字不足时尝试 OCR。记录页码和来源位置，支持封面、证据页及图表预览。受密码保护的文件会提示用户。 |
| Word | DOCX、DOCM 读取段落、表格和图表缓存。旧版 DOC 读取 Word 97–2003 正文。 |
| Excel | XLSX、XLSM 和 XLS 读取工作表、行和已存储的单元格值。保留行号，支持日期，不执行宏或重算公式。 |
| PowerPoint | PPTX、PPTM、PPSX 和 PPSM 按演示顺序提取文字和图表缓存。封面使用内嵌缩略图，不解码幻灯片中的视频。旧式 PPT 和 PPS 按当前版本的幻灯片目录读取标题、正文、文本框及表格文字，跳过备注和母版。受密码保护的旧版演示文稿不能读取。 |
| 图像和独立视频 | 图片按拍摄方向校正，必要时旋转后重试 OCR。视频抽取一帧供 OCR 和视觉模型复用，不转写音频。 |

Windows 先尝试使用系统媒体接口，取帧失败时自动调用随包提供的精简 FFmpeg 9.1。它只能从 Rust 传入的已打开文件读取数据，不包含网络协议。两条取帧路径都使用 Windows 本地 OCR，支持的语言取决于系统语言包。macOS 优先用内置 FFmpeg 取帧，解码失败时再用 AVFoundation。OCR 使用系统 Vision。Ubuntu 通过系统 Tesseract 和 FFmpeg 处理。这些平台使用相同的 Rust 解析器入口。单个文件的入库正文沿用 10 万字符上限。

### 旧版演示文稿与 Windows 视频兼容性

- 升级后首次启动会把只登记了文件信息的 PPT、PPS 和上次解析失败的受支持视频重新加入本地队列。保留手动标签、显示名和置顶状态。已有成功结果不会被强制重建。
- PPT 正文读取遵循 [MS-PPT 对象目录](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-ppt/1fc22d56-28f9-4818-bd45-67c2bf721ccf) 和[幻灯片顺序](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-ppt/cb3376a8-6bd6-4c62-b579-081eef2195b5)。图片里的字、独立备注和内嵌视频不作为幻灯片正文。
- Windows 视频支持 MOV、MP4、M4V、MKV、AVI、WebM、WMV。打包测试用 8 种编码的短片，分别验证自动选择和仅使用内置解码器的取帧与 OCR。损坏、受保护或超出解码器支持范围的视频仍可能读取失败。
- [FFmpeg](https://ffmpeg.org/download.html) 构建选项见 [build-video.sh](../native/build-video.sh)，源码和许可说明见 [video-sources.txt](../native/video-sources.txt)。macOS 版本见[构建脚本](../native/build-video-macos.sh)和[许可说明](../native/macos/video-sources.txt)。两个平台日常运行均无需另装 FFmpeg 或 Python。

[返回首页](../README.md)
