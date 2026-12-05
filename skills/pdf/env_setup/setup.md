# 环境说明

本技能的依赖要么随前端控制台预置，要么由用户在设置页安装，**不需要、也不要自行安装**。

## 怎么确认缺没缺

1. 调 AI 工具 `doc_tools_status`：列出文档运行时、qpdf、Pandoc、Poppler、LibreOffice 的状态，每一项都带「缺了影响什么」。
2. 缺了就在回复里告诉用户：缺哪一项、影响什么。
3. 按来源补：
   - 文档运行时（`fc-python`、Python 依赖库、Node 库）和 qpdf **随安装包自带**，源码形态下能在「设置 → 外部依赖安装」里制作；安装包形态装不了，缺了说明安装包不完整：请用户重新安装前端控制台（或联系发布者）。
   - `node`、Pandoc、Poppler、LibreOffice 不随包：请用户到「设置 → 外部依赖安装」安装（离线资源包或在线安装都行），装好后重试。

页面顶部的红条也会在缺文档工具时出现，点「去安装」直达那个界面。

**不要自行联网安装**（pip、npm、winget、brew、包管理器都不要）。离线 / 受限网络里这一步会卡住或失败，而且装不装该由用户决定。

## 各项从哪来

| 依赖 | 怎么来的 | 缺了的影响 |
|---|---|---|
| 文档运行时（`fc-python`、Python 依赖库、Node 库） | 随安装包自带 | PDF 的生成和处理都做不了；请用户重新安装前端控制台 |
| qpdf | 随安装包自带 | PDF 的拆分、合并、加密、修复不可用；请用户重新安装前端控制台 |
| `node` | 系统 PATH 上的，**不随安装包** | 网页转 PDF（`html2pdf-next.js`、`html2poster.js`、`cover_validate.js`、`convert.html`）不可用；请用户到设置页装 Node |
| LibreOffice | 离线资源包，或在线安装（可选，装后约 1.6GB） | Office 文档转 PDF（`convert.office`）不可用 |
| Poppler（`pdftoppm` 等） | 离线资源包，或在线安装（可选） | 只影响 Poppler 命令和依赖它的 pdf2image（`form.render`）；PDF 转图片用预置的 PyMuPDF 照样能做 |
| Pandoc | 离线资源包，或在线安装（可选） | 本技能的路线不依赖它（docx 等技能会用到） |

启动 AI 会话时，工具已经把这些工具的目录放到 PATH 最前面，并注入了 `FC_SKILLS_DIR`（共享脚本的位置）、`FC_LIBREOFFICE`（装了 LibreOffice 时才有，指向 `soffice.com`；没有 `.com` 时才是 `soffice.exe`）等环境变量。

## 字体

本工具不随包带字体，也不联网下载：用的是用户系统里已经装好的字体，Windows 在 `%WINDIR%\Fonts`（列出这个目录看有什么）。Report 路线用 `pdf.py` 的 `register_builtin_fonts()` 注册（`Microsoft YaHei`、`SimHei`、`Times New Roman` 等），网页路线用本机字体栈。未经用户同意不要装字体；缺了合适的字体就告诉用户，由用户决定。
