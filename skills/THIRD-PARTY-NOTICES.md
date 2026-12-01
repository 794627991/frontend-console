# 第三方来源与改动声明

本目录里的文档技能搬自 ZCode，并按前端控制台的实际情况做了适配。

## 来源

| 项 | 内容 |
|---|---|
| 上游仓库 | `zai-org/ZCode` |
| 版本与提交 | v4.0.0，提交 `a4b44451` |
| 取用位置 | `resources/glm/packages/{documents,pdf,spreadsheets,presentations}-plugin/skills/`，以及各插件根目录的 `scripts/zcode_libreoffice.py`、`scripts/libreoffice-profile/`、`scripts/README.md` |
| 取用日期 | 2026-11-30 |

用户决策 D12：把 ZCode 里必要的文档 skill 搬进工具。

## 许可

上游仓库根目录的 `LICENSE` 与每个技能目录里的 `LICENSE.txt` 都是 Apache-2.0，版权声明
`Copyright (c) 2026 Z.ai`。分发时保留这些 `LICENSE.txt`（docx、pdf、xlsx、pptx 各一份，原样未动）。

**上游自身的一处不一致**：四个生产技能的 `SKILL.md` 头部写着
`license: Proprietary. LICENSE.txt has complete terms`，与同目录 `LICENSE.txt` 的 Apache-2.0 不一致。
这是上游自己的矛盾。头部原文没有改动，在此如实注明。

## 目录对照

| 本目录 | 上游 | 说明 |
|---|---|---|
| `docx/`、`pdf/`、`xlsx/`、`pptx/` | 同名技能目录 | 生产技能 |
| `docx-viewer/`、`pdf-viewer/`、`xlsx-viewer/`、`pptx-viewer/` | 同名技能目录 | 面板说明，整份重写 |
| `_shared/fc_libreoffice.py` | `scripts/zcode_libreoffice.py` | 四份内容相同，取一份 |
| `_shared/libreoffice-profile/` | `scripts/libreoffice-profile/` | 宏模板 |
| `_shared/LIBREOFFICE-README.md` | `scripts/README.md` | 整份重写 |
| `_shared/fc-page.js` | 无 | 新写：网页转 PDF 的页面对象 |
| `_shared/requirements-doc.txt` | 无 | 新写：文档运行时的 Python 依赖约束 |

## 改动清单

### 一、删除（12 个文件）

| 文件 | 依据 |
|---|---|
| `pdf/briefs/academic.md`、`pdf/references/resume-academic.tex`、`pdf/references/resume-altacv.tex` | D13：LaTeX 排版的学术论文路线不要 |
| `{docx,xlsx}/setup.sh`、`pdf/scripts/setup.sh` | A12：不自行联网安装 |
| `{docx,pdf,xlsx}/env_setup/setup_windows.ps1`、`setup_mac_linux.sh` | A12，以及 U04（非 Windows 平台的指引不要） |

设计写的是「安装脚本保留检测、去掉自动安装」。这里改成整份删除：这几个脚本去掉安装之后，剩下的只是
与 `env_check.sh` 重复的前置检查。检测的入口是 AI 工具 `doc_tools_status` 和各技能的 `env_check.sh`。

### 二、按规则替换

由 `tools/adapt_zcode_skills.py` 在第一次引入时执行了一次。**之后 `skills/` 是手工维护的**，
不要再重跑那个脚本——它会重写三个 `env_check.sh`、对已经手改过的文档再跑一遍术语替换。

| 规则 | 处数 |
|---|---|
| `zcode-python` → `fc-python` | 234 |
| 启动器路径 `$X_SKILL_DIR/../../scripts/zcode_libreoffice.py` 等四种写法 → `${FC_SKILLS_DIR}/_shared/fc_libreoffice.py` | 35 + 11 |
| `zcode_libreoffice` → `fc_libreoffice`（模块名） | 3 |
| `ZCODE_PREINSTALLED_TOOLS_AVAILABLE` → `FC_DOC_ENV` | 17 |
| `zcode-libreoffice-` → `fc-libreoffice-`（隔离配置目录前缀） | 1 |
| 宏名 `Standard.ZCode.RecalculateAndSave` → `Standard.FcDoc.RecalculateAndSave`，模块名、库清单、模板文件名 `ZCode.xba` → `FcDoc.xba` 同步改 | 4 |
| 宏占位符 `__ZCODE_INPUT_URI__`、`__ZCODE_RECEIPT_URI__` → `__FC_*_URI__` | 4 |
| 解释器入口去回退：`"$(command -v fc-python \|\| command -v python3)"` → `fc-python`（含表格里的 `\|\|` 写法、Python 字符串里的 `\"` 写法） | 约 180 |
| 技能根变量统一成工具注入的 `FC_SKILLS_DIR`：命令里 `"$PDF_SKILL_DIR/…"` → `"${FC_SKILLS_DIR}/pdf/…"`，`"$DOCX_SCRIPTS/…"` → `"${FC_SKILLS_DIR}/docx/scripts/…"`（xlsx 同理）；四个 `SKILL.md` 的「Script Path Setup」与 Python 导入教法改写，不再让 AI 填 `<skill_directory>` | 约 120 |

**一处有意不替换**：`zcode-soffice`（3 处，都在已被重写的段落里）。上游靠 PATH 上的这个入口
shim 找受管的 LibreOffice；本工具没有对应物，受管版本直接读 `FC_LIBREOFFICE` 给的绝对路径。
早先的规则把它换成了一个不存在的名字 `fc-soffice`，已去掉。

替换之后全目录搜 `zcode`，除本声明文件外零命中（本文件里的是来源声明）。

### 三、环境检查：只检查、不安装（A12）

| 文件 | 改动 |
|---|---|
| `{docx,pdf,xlsx}/env_check.sh` | 由 `tools/adapt_zcode_skills.py` 的模板生成。解释器只认 `fc-python`；不定义、不导出各技能自己的 `*_SKILL_DIR`；字体目录按平台取（Windows 没有 `fc-list`，改看系统字体目录里有没有常见的中文字体文件）；`fc-python` 缺失时提示它随安装包提供、请用户重新安装前端控制台（源码形态下可在设置页制作，安装包形态装不了它）；结尾把其余缺的项指向「设置 → 外部依赖安装」 |
| `pdf/scripts/pdf.py` 的 `env.check` | 删掉 Tectonic 与浏览器引擎的探测；输出末尾改成「缺了怎么补」 |
| `pdf/scripts/pdf.py` 的 `env.fix` | 不再自动 `pip install`，只列出缺什么 |
| 各脚本里「缺某个库时提示 pip install」的报错文案 | 改成指向外部依赖安装 |
| `{docx,pdf,xlsx,pptx}/env_setup/setup.md` | 整份重写：怎么确认缺没缺、各项从哪来、缺了影响什么 |
| `{docx,pdf,xlsx,pptx}/env_setup/libreoffice-unmanaged.md` | 整份重写。上游要求「必须安装 LibreOffice，不是选择，立即下载」，与 D09、D10、A12 冲突；改成 LibreOffice 是可选项，由用户决定 |

### 四、剔除 LaTeX 排版路线（D13）

- `pdf/scripts/pdf.py`：删除 `convert.latex` 子命令及只被它使用的辅助函数（两段共 233 行，其中藏着一处自动 `pip install`）。
- `pdf/scripts/poster_validate.py`：删除 `check_tex` 与 `check-tex` 子命令（289 行）。
- pdf 技能的文档：删除 14 个 LaTeX 小节、2 个 LaTeX 代码块；路由表、场景表、检查清单里学术路线的条目删除；
  论文类请求改指向 Report 路线，并说明没有单独的学术排版路线。

**有意保留的 `latex` 一词**：`docx/references/math-formulas.md`、`docx/SKILL.md`、
`docx/routes/create.md`、`docx/scenes/exam.md` 里共 21 处。这些说的是「用 LaTeX 语法写数学公式，
内部转成 Word 的公式对象」，是公式的记法，不是 LaTeX 排版路线，与 D13 无关。清掉会让这份参考失真，
所以保留。设计文档验收项 AC-4.9「搜 latex 只允许出现在声明文件里」对这四个文件不适用。

### 五、网页转 PDF 改走工具自带的引擎（D14）

上游用 Playwright 拉起浏览器。前端控制台不随包带浏览器，渲染走 Electron 壳的隐藏窗口（设计 6.7）。

| 文件 | 改动 |
|---|---|
| `_shared/fc-page.js` | 新写。实现脚本用到的 `goto`、`evaluate`、`pdf`、`addScriptTag`、`addStyleTag`、`waitForFunction`、`close` |
| `pdf/scripts/html2pdf-next.js`、`html2poster.js`、`cover_validate.js` | 删掉查找 Playwright 与浏览器的代码，改用页面对象；页面地址改成规范的 file URL（原来的 `'file://' + 路径` 在 Windows 上不合法）；失败时先关页面再退出（原来直接 `process.exit`，会跳过关窗） |

**一处设计没有覆盖到的情况**：`cover_validate.js` 有一处 `page.evaluate` 传的是拼好的表达式字符串，
不是函数。页面对象对字符串做了兼容（包成函数再发）。

**图表转 PNG 的替代路线**：上游文档教 AI 临场写 Playwright 截图脚本把图表 HTML 转成 PNG
（`pdf/SKILL.md`、`briefs/report.md`、`docx/references/decorations.md`）。前端控制台没有截图接口。
这三处改成一条可行的路线：用 `html2poster.js` 把图表导出成单页 PDF，再用预置的 PyMuPDF 渲染成
300dpi 的 PNG。顺带发现上游示例命令 `convert.blueprint … --device-scale-factor 2 --output x.png`
在它自己的代码里并不支持这些参数（输出的是 PDF，不是 PNG）。

**上游的一处遗留问题，已修**：`pdf.py` 的 `convert.html` 与 `convert.blueprint` 调用的是
`html2pdf.js`，而这个文件并不存在。两处改指向实际存在的 `html2pdf-next.js`。

### 六、pdf 文档里渲染引擎的名称

pdf 技能的文档里提到 Playwright 的地方，按语义换成「工具自带的网页引擎」或「HTML」（约 117 处，
由 `tools/adapt_zcode_skills.py` 的 `rewrite_pdf_docs()` 执行）。其中几段「探测 Playwright、问用户
装不装」的流程说明整段重写。替换之后搜 `playwright`、`chromium`，零命中。

### 七、在回复里引用文件

四个生产技能的 `SKILL.md` 原来教 AI 用 ZCode 专有的文件引用指令。改成本工具的机制：给出绝对路径
（聊天里的文档路径可以点，在 AI 会话右侧的文档分屏打开），需要时用 `open_document`、
`show_in_viewer` 等面板工具。

### 八、面板说明四个

`docx-viewer`、`pdf-viewer`、`xlsx-viewer`、`pptx-viewer` 整份重写：参数对齐本工具的六个文档工具；
去掉本工具没有的 `capture_view` 与「添加到对话」；「ZCode Desktop 的工作区」改成绝对路径或相对
会话目录的路径。之后又补了几处（2026-11-30 自审）：旧格式 `.doc` / `.ppt` / `.xls` 写明怎么转换
（装了 LibreOffice 时用启动器，否则请用户另存）；把页转成图片改用预置的 PyMuPDF，不再说依赖
Poppler；`slide:N/shape:M` 是合法的位置写法，但分屏只高亮到幻灯片这一级。

### 九、LibreOffice 启动器

`_shared/fc_libreoffice.py`：受管版本原来靠在 PATH 上找上游的入口 shim，改成读 `FC_LIBREOFFICE`
（资源包装了 LibreOffice 时由工具注入，给的是控制台入口 `soffice.com`）；两段提示文案里的上游菜单
路径改成「设置 → 外部依赖安装」。`--version` 探测的上限从 10 秒放到 30 秒（每次调用都新建配置
目录，Windows 上冷启动十几秒是常事）。`_shared/LIBREOFFICE-README.md` 整份重写，超时与 Windows
上的限制（启动器被强杀时 `soffice.bin` 可能残留）如实写明。

### 十、依赖清单与预置不一致的地方

上游文档里提到、但预置清单（`_shared/requirements-doc.txt`、三个 Node 库、qpdf）里没有的依赖。
一律不自行安装（A12）；文档里要么注明「未预置、不可用」并给出预置范围内的替代，要么把路线改到预置范围内：

| 依赖 | 出现在 | 处理 |
|---|---|---|
| `markitdown` | `pptx/SKILL.md` 的技能简介里提过一句（读取已有 PPT） | 没有任何脚本使用，正文读 PPT 用的是预置的 `python-pptx`。简介里的这个名字已改成 `python-pptx` |
| `sharp` | `pptx/SKILL.md` 原来的依赖清单 | 没有任何脚本使用，清单重写后已不出现（别处出现的 `sharp` 是英文单词） |
| `adjustText` | `pdf/typesetting/charts.md` 的示例 | 示例保留，注明它不在预置清单里，导入失败就手动偏移标签 |
| Ghostscript、ocrmypdf 与 Tesseract OCR | `pdf/SKILL.md` 的依赖清单，`pdf/briefs/process-advanced.md` | A04：不带。注明未预置；PDF 转图片、拆分合并改用预置的 PyMuPDF、pikepdf、qpdf |
| diff-pdf、pyhanko | `pdf/SKILL.md`（表单填写与校对） | 注明未预置；表单路线只保留预置库能做的部分 |
| charts skill | `pdf/SKILL.md`、`xlsx/SKILL.md` 引用的另一个技能 | 本工具没有搬它。pdf 改指自己的 `typesetting/charts.md`，xlsx 改为用预置的 matplotlib 出图 |
| bun | `docx/routes/create.md` | 不带。生成脚本只用系统 PATH 上的 `node` |
| `python-docx-ng` | `docx/routes/comment.md` 的批注方法 | 不带。注明未预置、不要装；批注走直接改 XML 的方法（预置的 python-docx 对批注的支持随版本变化，文档里如实写了） |
| `image-size` | `docx/references/chart-templates.md`、`design-system.md` 读取图片宽高 | 不带，也不加进预置清单（那要重做运行时）。改用预置的 Pillow：保存图表后读回像素尺寸写成同名 `.json`，生成脚本用 `fs` 读 |
| `fc-list`、Linux 字体目录 | pdf、docx、xlsx 的 `font_list.txt` 与各处字体说明 | 本工具不随包带字体、也不联网下载，三份 `font_list.txt` 已删除。各处改成系统字体目录 `%WINDIR%\Fonts` 与 `pdf.py` 的 `register_builtin_fonts()` 注册的名字；封面配方里的 `Noto Sans SC` 换成微软雅黑，公文用的小标宋保留为首选但注明 Windows 不自带 |
| Poppler（`pdftoppm`） | 各技能的「PDF 转图片」路线 | 它是可选资源包，不随包。各处改成如实的说法：缺了只是 pdf2image / `pdftoppm` 这条路线不可用，把页转成图片用预置的 PyMuPDF |

### 十一、2026-11-30 自审后的修订

落地后做了一次只读审计（报告在 `docs/闲时审计/ae851205_a711及工作区_Step4自审报告_2026-11-30.md`，
逐条的修复记录在该文件第 10 节）。除上面各节已写进去的，技能目录里成类的修订：

- **解释器与技能根目录**：入口只写 `fc-python`，不回退；根目录用工具注入的 `FC_SKILLS_DIR`（见第二节）。
- **不往用户的交付物里写上游品牌**：`pdf.py` 的 `meta.brand` 默认不改作者类字段（要改须显式传参）；
  `docx/scripts/document.py` 的默认批注作者从 `Z.AI` 改为「AI 助手」；各文档里「作者写成某某」的强制要求删掉。
  四个 `SKILL.md` frontmatter 的 `author: Z.AI` 与各 `LICENSE.txt` 的版权声明是来源署名，保留。
- **截图**：页面对象没有截图接口。仍教 AI 截图的地方改成「导出 PDF 后用 PyMuPDF 渲染成图」或用 `evaluate` 读布局数据。
- **网络资源**：默认用本机字体栈，不引 Google Fonts（`compile --web-fonts` 才加载）；海报路线只用用户提供的图片或
  纯 CSS/SVG，不搜图不下载；Mermaid / KaTeX 靠外网 CDN，文档写明内网下退回原文显示，不再列为必备步骤。
  KaTeX 注入失败后把标签摘掉。
- **脚本的行为**：`xlsx.py` 的 `pivot` 把自己的目录加进 `sys.path`，导入失败明确报错而不是静默降级；`audit` 与
  `chart-verify` 只重算临时目录里的副本，不再就地改写用户的工作簿；重算与探测的超时放宽到 120 / 30 秒；
  Excel 与 matplotlib 的字体链在 Windows 上首选微软雅黑；`pdf.py` 未知子命令非零退出；`html2pdf-next.js`
  的 `.tmp.html` 成功失败都清理；`html2poster.js` 补齐视口宽度单位换算；`cover_render.py` 的字体目录取
  `%WINDIR%`、封面文本先转义；删掉无人调用的旧检查函数。
- **缺项的指引**：随安装包自带的（`fc-python` 运行时与它带的库、qpdf）缺失时提示安装包不完整、请用户重新安装
  前端控制台——源码形态下可在设置页制作，安装包形态装不了它们；LibreOffice、Node.js、Pandoc、Poppler 是可选项，请用户到设置页。
  `FC_LIBREOFFICE` 的说明与实际注入的 `soffice.com` 对齐。
- **各 `SKILL.md` 的 description** 压到 600 字符以内（工具列表会截断），顺带补了中文触发词；
  LaTeX 路线删除后的悬空引用、孤立代码围栏、重复行、与示例不符的注释一并清理。
- **面板说明**：见第八节。
- **emoji 不清洗**（用户裁定：只约束工具自己的界面）。

### 没有改动的部分

字体优先用本机的原则、场景与路线文档的正文、`docx/scenes/academic.md`（用 docx-js 生成学术
风格的 Word 文档，不是 LaTeX 路线）。与上游原版逐字相同的几处「文本损坏」（`pdf/SKILL.md` 的「�F:」、
`creative.md:664`、`creative-fixed-canvas.md:662`）按原样保留。`pdf.py` 的 `form.render` 仍走 pdf2image
（缺 Poppler 时会失败，文档已如实写明），改用 PyMuPDF 留待后续。
