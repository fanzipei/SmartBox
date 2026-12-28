# 版本历史

[返回项目首页](README.md) · [所有安装包和校验文件](https://github.com/fanzipei/SmartBox/releases)

## [1.1.0](https://github.com/fanzipei/SmartBox/releases/tag/v1.1.0)

- 输入接口地址和密钥即可获取模型列表。文本和视觉模型可以分别选择或手填。连接测试增加短暂故障重试和分项错误提示，Windows 支持读取系统代理。
- Windows、macOS 和 Ubuntu 桌面版使用 Rust 服务和按文件启动的独立解析器。安装包不再携带 Python 运行环境。PDF、OCR 和视频处理仍使用原生库或系统组件。
- 旧式 `.ppt` 和 `.pps` 可按页提取正文、文本框及表格文字，跳过母版和备注。加密课件暂不支持。
- Windows 系统无法取帧时自动尝试内置 FFmpeg。合成测试的 8 种编码中，系统路径成功 5 种，新版成功 8 种，新增通过 FFV1、ProRes 和 WMV2。
- macOS 优先使用内置 FFmpeg 读取短视频，必要时改用 AVFoundation。
- 首次升级自动重试此前只有文件信息的旧课件和解析失败的受支持视频，保留手动标签、显示名和置顶。详见[支持范围和测试方法](docs/build.md#解析器支持范围)。

## 1.0 系列

- [1.0.1](https://github.com/fanzipei/SmartBox/releases/tag/v1.0.1) · 测试连接使用表单中刚填入的模型地址，保存前即可验证。
- [1.0.0](https://github.com/fanzipei/SmartBox/releases/tag/v1.0.0) · 拆分文档解析进程，改进旋转图片 OCR，新增 [macOS](https://github.com/fanzipei/SmartBox/releases/tag/v1.0.0-macos) 和 [Ubuntu](https://github.com/fanzipei/SmartBox/releases/tag/v1.0.0-ubuntu) 测试版。

## 0.x 系列

- [0.9.0](https://github.com/fanzipei/SmartBox/releases/tag/v0.9.0) · 用 Rust 处理工作流纠正、Excel 导出和 ZIP 打包。
- [0.8.0](https://github.com/fanzipei/SmartBox/releases/tag/v0.8.0) · 迁移模型连接和文件归档，加入移动校验与撤销。
- [0.7.0](https://github.com/fanzipei/SmartBox/releases/tag/v0.7.0) · 改进副本合并、排序、父子标签统计与筛选。
- [0.6.1](https://github.com/fanzipei/SmartBox/releases/tag/v0.6.1) · 重新整理资料目录和模型设置页面。
- [0.6.0](https://github.com/fanzipei/SmartBox/releases/tag/v0.6.0) · Windows 桌面版，支持选择资料目录和配置模型连接。

## 性能测试记录

### Windows x64 开发版对照

用 [当时的基准脚本](https://github.com/fanzipei/SmartBox/blob/v1.1.0/tools/bench_service.py) 依次启动本地构建的 Rust 独立服务和上一轮 Python 加 Rust 扩展的开发版。每个服务单独索引 4 个目录下的 600 个临时文本文件，去重后 500 个。关闭 AI，预热一次后取 20 次本机 HTTP 请求的中位数。

| 指标 | 上一轮开发版 | Rust 独立服务 |
| --- | ---: | ---: |
| 索引完成后的工作集 | 43.2 MiB | 11.5 MiB |
| 查询结束后的工作集 | 42.2 MiB | 14.1 MiB |
| 全部文件列表 | 38.53 ms | 37.26 ms |
| 单目录文件列表 | 25.14 ms | 22.86 ms |
| 处理进度 | 16.31 ms | 14.18 ms |
| 中文正文搜索 | 38.86 ms | 32.55 ms |

内存只统计服务进程，不含桌面窗口和按需启动的解析器。这是一轮本机测量，耗时会随机器负载变化。另用临时资料验证了 Office、扫描图片、视频画面和 PDF 的解析及异常恢复。尚未进行多日常驻或真实模型准确率对照。

### Windows x64 历史测试记录

在同一台机器、同一组临时数据上测试。每轮预热后连续执行 20 次，表中为中位耗时，单位为毫秒。列表包括标签统计，检索包括父标签筛选和中文正文匹配。0.6.1 与 1.0.0 在最终对照中连续运行，中间各版在各自发布前运行，机器负载可能不同。

| 版本 | 列表 | 检索 | Python 自动化测试通过数 |
| --- | ---: | ---: | ---: |
| 0.6.1 | 63.58 | 47.44 | 137 |
| 0.7.0 | 56.20 | 71.18 | 137，另行验证标签与副本范围 |
| 0.8.0 | 11.93 | 29.25 | 140 |
| 0.9.0 | 12.78 | 27.49 | 141 |
| 1.0.0 | 10.48 | 25.95 | 144 |

合成数据以无摘要的文本文件为主。测试覆盖业务层查询，不含窗口渲染、真实模型推理或网络耗时。各版均通过文件列表前端测试。1.0.0 另用打包后的服务和解析器验证了图片与 PDF 的 Windows OCR、Word、Excel、PPTX、UTF-8 文本、损坏文件及连续 25 次状态请求。没有进行多日常驻测试。

[返回首页](README.md)
