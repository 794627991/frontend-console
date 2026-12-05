# 环境说明

本技能的依赖随前端控制台预置，**不需要、也不要自行安装**。

## 怎么确认缺没缺

1. 调 AI 工具 `doc_tools_status`：列出文档运行时、qpdf、Pandoc、Poppler、LibreOffice 的状态，每一项都带「缺了影响什么」。
2. 缺了就在回复里告诉用户：缺哪一项、影响什么。
3. 怎么补，看它属于哪一类：
   - **Pandoc、Poppler、LibreOffice**（可选资源包）：请用户到「设置 → 外部依赖安装」安装（离线资源包或在线安装都行），装好后重试。
   - **Node 运行时**（PATH 上的 `node`，生成脚本要用；不随安装包）：`node` 找不到时，请用户到「设置 → 外部依赖安装」安装 Node.js。
   - **文档运行时（`fc-python`、Python 依赖库、Node 库）与 qpdf**：随安装包提供（源码形态下也能在「设置 → 外部依赖安装」里制作）。安装包形态下缺了说明安装包不完整——如实告诉用户，请用户重新安装前端控制台。

页面顶部的红条也会在缺文档工具时出现，点「去安装」直达那个界面。

**不要自行联网安装**（pip、npm、winget、brew、包管理器都不要）。离线 / 受限网络里这一步会卡住或失败，而且装不装该由用户决定。

## 各项从哪来

| 依赖 | 怎么来的 | 缺了的影响 |
|---|---|---|
| 文档运行时（`fc-python`、Python 依赖库、Node 库） | 随安装包自带 | Word 文档的生成、编辑、读取都做不了 |
| qpdf | 随安装包自带 | PDF 的拆分、合并、加密、修复不可用 |
| LibreOffice | 离线资源包，或在线安装（可选，装后约 1.6GB） | DOCX 转 PDF、旧格式 .doc 转 .docx 做不了；Word 页面也就没法转成图片目检（那一步要先转成 PDF） |
| Pandoc | 离线资源包，或在线安装（可选） | Word 内容提取的 Pandoc 路线不可用 |
| Poppler（pdftoppm） | 离线资源包，或在线安装（可选） | 只有 `pdftoppm` / pdf2image 这条路线不可用；PDF 转图片用预置的 PyMuPDF 就行（命令见 `SKILL.md` 的「Poppler 和 Pandoc」），目检排版不受影响 |

启动 AI 会话时，工具已经把这些工具的目录放到 PATH 最前面，并注入了 `FC_SKILLS_DIR`（共享脚本的位置）、`FC_LIBREOFFICE`（装了 LibreOffice 时才有）等环境变量。

## 字体

前端控制台不随包带字体，也不联网下载，用的是 Windows 系统自带的，都在 `%WINDIR%\Fonts`（通常是 `C:\Windows\Fonts`）。常用的几个：

| 字体 | 文件 |
|---|---|
| 微软雅黑 Microsoft YaHei | `msyh.ttc` |
| 黑体 SimHei | `simhei.ttf` |
| 宋体 SimSun | `simsun.ttc` |
| 西文 Times New Roman | `times.ttf` |

要用别的字体，先列一下 `%WINDIR%\Fonts` 确认那个文件在。matplotlib 画中文图时，`font.sans-serif` 的首选设成 `Microsoft YaHei` / `SimHei`。不要自行下载或安装字体，需要新字体时告诉用户。
