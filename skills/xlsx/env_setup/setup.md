# 环境说明

本技能的依赖不用、也不要自行安装：文档运行时和 qpdf 随前端控制台预置，LibreOffice、Poppler 等是可选资源包，装不装由用户决定。

## 怎么确认缺没缺

1. 调 AI 工具 `doc_tools_status`：列出文档运行时、qpdf、Pandoc、Poppler、LibreOffice 的状态，每一项都带「缺了影响什么」。
2. 缺了就在回复里告诉用户：缺哪一项、影响什么。
3. 按来源处理，说法不一样：
   - **随安装包自带的**（文档运行时、qpdf）：源码形态下可在设置页制作，安装包形态装不了。缺了说明安装包不完整，请用户重新安装前端控制台。
   - **可选资源包**（Pandoc、Poppler、LibreOffice）：请用户到「设置 → 外部依赖安装」安装（离线资源包或在线安装都行），装好后重试。

页面顶部的红条也会在缺文档工具时出现，点「去安装」直达那个界面。

**不要自行联网安装**（pip、npm、winget、brew、包管理器都不要）。离线 / 受限网络里这一步会卡住或失败，而且装不装该由用户决定。

## 各项从哪来

| 依赖 | 怎么来的 | 缺了的影响 |
|---|---|---|
| 文档运行时（`fc-python`、Python 依赖库、Node 库） | 随安装包自带，源码形态下可在设置页制作，安装包形态装不了 | 表格的生成、编辑、分析都做不了；缺了请用户重新安装前端控制台 |
| qpdf | 随安装包自带，源码形态下可在设置页制作，安装包形态装不了 | PDF 的拆分、合并、加密、修复不可用；缺了请用户重新安装前端控制台 |
| LibreOffice | 离线资源包，或在线安装（可选，装后约 1.6GB） | 公式重算、.xlsx 转 PDF 做不了（.csv 转 .xlsx 用 pandas，不需要它）；没装时公式先不重算，交给 Excel 打开时计算 |
| Poppler（pdftoppm） | 离线资源包，或在线安装（可选） | 只影响 `pdftoppm` / pdf2image 这条路线；PDF 转图片用预置的 PyMuPDF 就行 |

启动 AI 会话时，工具已经把这些工具的目录放到 PATH 最前面，并注入了 `FC_SKILLS_DIR`（共享脚本的位置）、`FC_LIBREOFFICE`（装了 LibreOffice 时才有）等环境变量。

## 字体

前端控制台不随包带字体，也不联网下载，用的都是 Windows 系统自带的，在 `%WINDIR%\Fonts`（一般是 `C:\Windows\Fonts`）：微软雅黑 `msyh.ttc`、黑体 `simhei.ttf`、宋体 `simsun.ttc`、Times New Roman `times.ttf` 等。表格单元格首选微软雅黑（中文）和 Calibri / Arial（英文）；matplotlib 画中文图把 `font.sans-serif` 设成 `Microsoft YaHei` / `SimHei`。不要替用户装字体。
