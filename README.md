<p align="center"><img src="web/smartbox.png" width="84" alt="SmartBox"></p>

# SmartBox

**只记得文件里的一句话，也能找回原件。** SmartBox 在电脑上索引文档、课件和扫描件。找到资料后，还可以把散落在不同文件里的信息汇成 Excel，或带着出处回答问题。

[发布页与校验值](https://github.com/fanzipei/SmartBox/releases/latest) · [图解上手](docs/guide.md) · [安装与模型设置](docs/setup.md) · [版本历史](CHANGELOG.md) · [从源码构建](docs/build.md)

[Windows x64](https://github.com/fanzipei/SmartBox/releases/download/v1.1.0/SmartBox-Setup-1.1.0-x64.exe) · macOS 14+（[Apple 芯片](https://github.com/fanzipei/SmartBox/releases/download/v1.1.0/SmartBox-1.1.0-macOS-arm64.dmg) / [Intel](https://github.com/fanzipei/SmartBox/releases/download/v1.1.0/SmartBox-1.1.0-macOS-x86_64.dmg)）· [Ubuntu 24.04 amd64](https://github.com/fanzipei/SmartBox/releases/download/v1.1.0/smartbox_1.1.0-1_amd64.deb)

## 从一句线索找到文件

哪两次活动见到了白鹭？搜 `白鹭`，再点选 `#观鸟` 和 `#活动记录`。两份报告的文件名都没写鸟名，正文片段却能告诉你在哪儿看到过它。

![搜索白鹭，在湖畔晨观和河口观察两份记录中找到正文线索](docs/screenshots/search.png)

## 新文件进来，表格多一行

给「活动档案」设一次工作流，指定活动、日期、地点和签到人数。已有记录可以批量补齐，新文件会沿用相同规则。遇到缺失值，点来源核对后再导出 Excel。

![五场观鸟活动的台账，其中一条记录缺少人数，等待核实](docs/screenshots/workflow.png)

同样的方法可以整理获奖证书、项目申报材料和专利。专利列表还能将一份 PDF 里的多项专利拆开，按专利号合并重复记录。

## 从答案回到原文

> 5 月办了几场观鸟活动？请按日期列出签到人数和来源。

先预览要发给模型的材料，再生成回答。示例中三场活动合计 **86 人次**，点击表格里的引用编号就能核对每场的原始记录。

![按日期汇总签到人数，每行都带有可以核对的来源编号](docs/screenshots/answer.png)

以上截图均使用模拟数据。[跟着示例试一遍 →](docs/guide.md)

## 先用一个文件夹试试

1. 选一个本地文件夹，放入几份 PDF、Office 文档或照片。正文检索、扫描件 OCR、标签筛选都可在本机运行。
2. 用标签和显示名整理，原文件名保持不变。需要发送时，预览清单后按显示名打包 ZIP。**启用自动归档会移动匹配的原件**，可从通知撤销。
3. 需要智能问答或模型抽取时，配置兼容 OpenAI 的本地或远程服务。**启用远程模型后，相关正文和图片可能发往该服务**。[查看连接与隐私设置](docs/setup.md#文件安全和隐私)
