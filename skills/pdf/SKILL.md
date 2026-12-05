---
name: pdf
metadata:
  author: Z.AI
  version: "1.1"
description: "Professional PDF toolkit with three workflows: reports (ReportLab), creative visuals / posters (HTML), and existing-PDF processing (extract, merge, split, forms, metadata). Use for any conversion whose output is a PDF: Office → PDF (.docx/.pptx/.xlsx/.odt → PDF), HTML → PDF; also PDF → images, text and tables. Trigger when the user asks to convert, export, render or turn a file into a PDF, or to merge/split/extract — including 'Word转PDF', 'PPT转PDF', 'Excel转PDF', 'html转pdf', '导出为PDF', 'save as PDF', 'PDF转图片', 'PDF转文字', 报告, 海报, 简历, 合并, 拆分, 提取, 填表. 优先用本工具内置版本（fc-pdf），它已预置文档运行时与共享脚本。"
license: Proprietary. LICENSE.txt has complete terms
---

# PDF - Document Production Workbench

## 运行环境（动手前先查）

先调 AI 工具 `doc_tools_status`：它列出文档运行时（Python、依赖库、Node 库）、qpdf、Pandoc、Poppler、LibreOffice 的就绪状态，以及每一项缺了影响什么。缺哪项，就在回复里告诉用户，并按来源指到对应的补法：**随安装包自带的**（`fc-python` 运行时、Python 依赖库、Node 库、qpdf）源码形态下可在设置页制作，安装包形态装不了，缺失说明安装包不完整，请用户重新安装前端控制台（或联系发布者）；**其余的**（Node、Pandoc、Poppler、LibreOffice）请用户到「设置 → 外部依赖安装」安装（离线资源包或在线安装都行）。**不要自行联网安装**——离线 / 受限网络里这一步会卡住或失败。

启动 AI 会话时，工具已经把运行时的目录放到 PATH 最前面，并注入了下面这些环境变量，直接用：

| 入口或变量 | 用途 |
|---|---|
| `fc-python`（在 PATH 上） | 文档运行时的 Python 入口，依赖库都已装好 |
| `NODE_PATH` | Node 库的位置，`require("docx")`、`require("pptxgenjs")`、`require("pdf-lib")` 直接可用 |
| `FC_SKILLS_DIR` | 内置技能的根目录，共享脚本在 `${FC_SKILLS_DIR}/_shared/` |
| `FC_LIBREOFFICE` | 资源包装了 LibreOffice 时才有，是 `soffice.com` 的绝对路径（控制台入口；没有 `.com` 时才退回 `soffice.exe`） |
| 系统 PATH 上的 `node` | 网页转 PDF 的脚本（`html2pdf-next.js`、`html2poster.js`、`cover_validate.js`）要用。**Node 运行时不随安装包**：缺了请用户到「设置 → 外部依赖安装」装 Node |

Poppler（`pdftoppm`、`pdftotext`、`pdfimages`、`pdfinfo`）与 qpdf 保持原名。qpdf 随安装包提供（源码形态下能在「设置 → 外部依赖安装」里制作）——安装包形态下找不到它说明安装包不完整，请用户重新安装前端控制台；Poppler 是资源包里的可选项——没装时只是 `pdftoppm` 这些命令和依赖它的 pdf2image 用不了，把 PDF 页渲染成图片用预置的 PyMuPDF 就行（`page.get_pixmap(dpi=…)`），不必停下来；确实要用 Poppler 命令时再请用户到「设置 → 外部依赖安装」装，不要自己装。

做转换或重算之前先跑一次 `fc-python "${FC_SKILLS_DIR}/_shared/fc_libreoffice.py" check`。启动器先用资源包里的 LibreOffice，再用用户系统里装的；受管版本失败时会报告原因，并用系统版本重试一次。两个都用不了时，保留已完成的文件，把原因告诉用户，请用户到「设置 → 外部依赖安装」装 LibreOffice（可选，装后约 1.6GB）。装好之后继续用启动器，它每次调用都会重新找。启动器的完整约定见 `${FC_SKILLS_DIR}/_shared/LIBREOFFICE-README.md`。

## Quick Setup

不需要自己安装：运行时与 qpdf 随安装包自带，Node 用系统 PATH 上的（缺了请用户到设置页装），Poppler / LibreOffice 是可选资源包。想自己核对一遍：

```bash
fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf.py" env.check   # 依赖状态（加 -j 输出 JSON）
source "${FC_SKILLS_DIR}/pdf/env_setup/env_check.sh"                                                     # 只检查、不安装
```

`env.fix` 不再自动安装，只列出缺什么。完整的就绪状态（含 Poppler、qpdf）用 AI 工具 `doc_tools_status` 查。

> **Core vs optional.** 开箱即用的是核心依赖：Python 3 加 `reportlab`、`pypdf`、`PyMuPDF`、`pikepdf`、`pdfplumber`，它们覆盖 Report 路线和全部封面（ReportLab 渲染），都随安装包提供（源码形态下能在「设置 → 外部依赖安装」里制作）——安装包形态下缺了说明安装包不完整，请用户重新安装前端控制台。Creative / poster / HTML→PDF 路线还要 Node：它**不随安装包**，用的是系统 PATH 上的 `node`，缺了请用户到「设置 → 外部依赖安装」装 Node；渲染走工具自带的网页引擎，不用另装浏览器。Poppler（`pdftotext` / `pdftoppm` 等 CLI）与 LibreOffice（Office 转 PDF）是资源包里的可选项：LibreOffice 没装时 `convert.office` 做不了，要告诉用户；Poppler 没装时只是 Poppler 命令和 pdf2image 用不了，PDF 转图片改用预置的 PyMuPDF。各路线的前置检查见 `briefs/creative.md`、`briefs/poster.md`、`briefs/process.md`。

> **Local-font-first.** Inspect fonts available in the user's local environment and prefer a suitable
> installed font. Use bundled or downloaded fonts only as fallbacks; do not install fonts without the
> user's confirmation.

## Triage

Determine task weight to control how much context to load:

| Weight | Triggers | What to Load |
|--------|----------|--------------|
| **Light** | Format conversion, form fill, text extract, merge/split, simple certificate | SKILL.md + `briefs/process.md` only |
| **Standard** | Multi-page report, poster, resume, reformat - any document with design decisions | SKILL.md + matched brief + typesetting assets on demand |

Light tasks skip typesetting files entirely. Standard tasks load them on demand per the brief's instructions.

### ⚠️ Pre-Routing Checks (run BEFORE matching brief)

1. **Emoji Check** - Scan user content for intentional emoji (decorative 📊🎯🔥, not OS-level emoji input). If found → **force Creative brief** regardless of document type. ReportLab renders emoji as □ squares.
2. **CJK Check** - Chinese/Japanese/Korean content needs font coverage. Use the fonts installed on the user's machine — no downloads, and no web fonts by default. Report brief: call `register_builtin_fonts()` (it registers the Windows system fonts as `Microsoft YaHei`, `SimHei`, `Times New Roman`, …; see `briefs/report.md`). Creative brief: `design_engine.py` emits a local font stack (微软雅黑 / 黑体 / 宋体 / Segoe UI / Times New Roman); hand-written HTML uses the same names. Web fonts only when the user explicitly asks for them and the machine is online (`convert.blueprint --web-fonts`).
3. **Size Check** - Non-standard page sizes (not A4/Letter/A3) → prefer Creative brief (HTML handles any dimension). ReportLab can do custom sizes but pagination is manual.
4. **Character Safety Check** - Before writing any content string, scan for Japanese kana (の、が、は etc.), unusual Unicode symbols, or non-CJK characters that may corrupt during encoding transit ( Especially when code is written via heredoc/base64/LLM output). Replace with plain Chinese equivalents: `の`→`之/的/缔`, `々`→omit or write full character. **If content must preserve Japanese, use only standard CJK Unified Ideographs (U+4E00-U+9FFF) and common kana; avoid rare/private-use codepoints.**

---

## Briefing

Match the user's intent to a production brief. Each brief contains the full workflow, tech stack specifics, and references to shared typesetting assets.

```
User Request
│
├─ Work with existing PDF? ─────────────┬─ Extract/merge/split/fill/convert → briefs/process.md
│                                       ├─ Reformat/redesign → briefs/process.md (extract) → delegate to report or creative brief
│                                       └─ User provides a PDF template/reference to match style
│                                          → briefs/process.md "Template-Guided Reformat" → delegate to matched brief
│
├─ Report / proposal / white paper / contract / analysis?
│  └─ ────────────────────────────────── → briefs/report.md   (ReportLab)
│
├─ Poster / invitation / infographic / dashboard / creative layout?
│  └─ ────────────────────────────────── → briefs/creative.md  (HTML)
│
├─ Document needs complex embedded diagrams (flowcharts, architecture, neural nets)?
│  └─ Route by target brief:
│     ├─ Report → HTML/CSS → single-page PDF → PNG → ReportLab Image() flowable
│     └─ Creative → directly in HTML (CSS flexbox/grid + connectors)
│
└─ Resume / CV?
   ├─ ATS-safe / corporate ─────────── → briefs/report.md     (resume sub-section)
   └─ Creative / design industry ────── → briefs/creative.md   (resume sub-section)
```

### Detection Keywords

| Brief | Keywords |
|-------|----------|
| Report | 报告, report, 分析, analysis, 白皮书, white paper, 提案, proposal, 合同, contract, 方案, 规划, 发票, invoice, 收据, receipt, 试卷, exam, quiz, test paper, 练习, exercise, worksheet, 考试, 测验 |
| Creative | 海报, poster, 邀请函, invitation, 信息图, infographic, 仪表盘, dashboard, 传单, flyer, 证书, certificate, 菜单, menu, 名片, business card, 奖状, award, 标签, label, 信封, envelope, 贺卡, greeting card |
| Creative (Poster) | 海报, poster, 传单, flyer, 宣传页, 宣传单 → additionally load `briefs/poster.md` scene layer rules |
| Report (papers) | 论文, paper, 学术, academic, 研究, research, 开题报告, 学位, dissertation | 没有单独的学术排版路线（用户决策 D13 去掉了），按 Report 路线做 |
| Process | 提取, extract, 合并, merge, 拆分, split, 填写, fill, 转换, convert, OCR, 重排, reformat, 重新排版, redesign, 模板, template, 参照, 照着这个做, match this style, 压缩, compress, 水印, watermark, 加密, encrypt, 签名, sign |

### Complete Scenario Routing Matrix

Below is an exhaustive map of every known PDF request type to its handling strategy. If a scenario is not listed, route to the closest match or ask the user.

#### 📄 Creation (Generate PDF from scratch)

| Scenario | Route | Notes |
|----------|-------|-------|
| Report / white paper / analysis | report.md | ReportLab structured document |
| Report with emoji | **creative.md** | 🚨 Emoji rule override |
| Business proposal | report.md | Structured + data tables |
| Contract / legal document | report.md | Add signature placeholders (dotted line + label) |
| Invoice / receipt | report.md | Table-heavy, precision alignment |
| Exam / quiz / test paper / worksheet | report.md | Indented options, answer space reservation, structured numbering (see Exam Paper Rules in report.md) |
| Math exam / math worksheet (with formulas/equations) | report.md | Formulas as text, or as images rendered with matplotlib's mathtext (preinstalled). See §Exam Paper Rules in report.md |
| Poster / flyer | creative.md + **poster.md** | Visual design + poster density/sizing rules |
| Invitation / greeting card | creative.md | Non-standard size, decorative |
| Certificate / award | creative.md | Single page, centered layout, decorative border |
| Business card | creative.md | Tiny size (90×54mm), native HTML support |
| Envelope / label | creative.md | Non-standard size, simple layout |
| Menu / price list | creative.md | Visual layout + may contain emoji |
| Resume (ATS) | report.md | Plain text structure |
| Resume (creative) | creative.md | Visual design |
| Presentation / PPT-style | creative.md | Landscape (1280×720), one topic per page |
| Book / long document | report.md | Add TOC + chapter numbering, validate with toc_validate.py |
| CJK vertical text | creative.md | HTML `writing-mode: vertical-rl` + `text-orientation: upright` + `white-space: nowrap` + HTML |
| RTL document (Arabic/Hebrew) | creative.md | HTML `dir="rtl"` |
| Batch generation (mail merge) | report.md | Python loop + template variable substitution |
| Infographic | creative.md | Data visualization + design |
| Calendar / schedule | creative.md | Grid layout + custom dimensions |

#### 🔧 Processing (Manipulate existing PDF)

| Scenario | Route | Command / Method |
|----------|-------|------------------|
| Merge multiple PDFs | process.md | `pages.merge a.pdf b.pdf -o out.pdf` |
| Split PDF | process.md | `pages.split input.pdf -o ./output/` |
| Extract text | process.md | `extract.text input.pdf` |
| Extract tables | process.md | `extract.table input.pdf` |
| Extract images | process.md | `extract.image input.pdf` |
| Fill forms | process.md | `form.fill input.pdf` |
| Office → PDF | process.md | `convert.office input.docx` |
| HTML → PDF (documents) | process.md | `convert.html input.html` or `node "${FC_SKILLS_DIR}/pdf/scripts/html2pdf-next.js" input.html` |
| HTML → PDF (posters) | poster.md | `node "${FC_SKILLS_DIR}/pdf/scripts/html2poster.js" poster.html` |
| Image → PDF | process.md | pikepdf: one image per page, embed as XObject |
| PDF → image | process-advanced.md | pypdfium2 render each page to PNG |
| Encrypt / decrypt | process-advanced.md | pikepdf encryption |
| Add watermark | process.md | pikepdf overlay: create watermark page → merge onto each page |
| Compress PDF | SKILL.md (this row) | **Ghostscript is NOT preset in this tool — unavailable, do not install it.** Preset alternative (lossless only): PyMuPDF `doc.save(out, garbage=4, deflate=True, deflate_images=True, deflate_fonts=True)`; tell the user savings are modest |
| OCR scanned PDF | process-advanced.md | **ocrmypdf / Tesseract are NOT preset — unavailable, do not install them.** Tell the user OCR-based steps cannot run; a text layer cannot be added |
| Rotate pages | process.md | `pages.rotate input.pdf 90 -o out.pdf` |
| Crop pages | process.md | `pages.crop input.pdf l,b,r,t -o out.pdf` |
| Remove blank pages | process.md | `pages.clean input.pdf` |
| Reformat by template | process.md → delegate | Extract content → regenerate via report/creative |
| PDF diff / compare | process.md | Preset alternative: per-page text comparison with `pdfplumber` / PyMuPDF (the `diff-pdf` CLI is NOT preset) |
| Digital signature | SKILL.md (this row) | **`pyhanko` is NOT preset — digital signing is unavailable, do not install it.** Say so honestly; the preset `qpdf --encrypt` only adds password protection |
| Edit metadata | process.md | `meta.set input.pdf -o out.pdf -d '{...}'` |

### Special Routing Rules

**🚨 Emoji rule (CRITICAL - check FIRST)**: Content with intentional emoji (📊🎯🔥💡 etc.) → force **briefs/creative.md** regardless of document type. ReportLab renders emoji as □ squares. This rule overrides all other routing. Even if the user says "report" - if the content has emoji, use Creative pipeline.

**Non-standard page size rule**: Dimensions other than A4/Letter/A3 → strongly prefer **briefs/creative.md**. HTML handles any arbitrary page size natively. ReportLab requires manual pagination math.

**Paper / thesis request**: there is no separate academic typesetting route (removed by user decision D13). Use the Report brief. If the user explicitly needs a typesetting engine for a paper, say so honestly instead of improvising.

**Template-guided rule**: When the user uploads a PDF and says "match this template" / "follow this style" / "reformat like this" → **briefs/process.md** Template-Guided Reformat section. This is a Standard triage (not Light), because it involves design decisions.

**Resume routing**: Default to Report brief (ATS-safe). Creative industry → Creative brief. Academic CV with publications → Report brief (same structure, plus a publications section).

---

## Shared Assets

These are referenced by multiple briefs. **Do not load upfront** - each brief tells you when and what to load.

| Asset | Path | Used By | Purpose |
|-------|------|---------|---------|
| Palette & Typography | `typesetting/palette.md` | Report, Creative | Color system, font rules, anti-patterns, spacing |
| Cover Engine V4.0 | `typesetting/cover.md` | **Report** | 9 ReportLab templates (01–05 report/light, 06–08 academic/dark, 09 institutional), absolute anchor grid, layer order, typography weight system, mandatory Summary block, host-detected style-driven fonts. **Pure ReportLab via `scripts/cover_render.py` — no HTML/the built-in web engine.** (Creative composes its cover inside its own HTML.) |
| Chart Styling & Anti-Stacking | `typesetting/charts.md` | Report, Creative | Chart defaults, collision prevention, axis/grid/legend rules |
| Overflow Prevention | `typesetting/overflow.md` | Report, Creative | Bounding box system, text/image/table overflow prevention, fallback strategies |
| **Fill Engine (Anti-Void)** | `typesetting/fill-engine.md` | **Report, Creative** | **Anti-Void Engine V2.0: font floor enforcement, fill ratio calculation, paragraph inflation, component elevation, Y-axis golden-ratio anchoring** |
| Pagination & Flow Control | `typesetting/pagination.md` | Report, Creative | Cross-page integrity, orphan/widow control, CJK punctuation rules |
| Typography System | `typesetting/typography.md` | Report, Creative | Font size scale, line-height, spacing hierarchy |
| Geometric Anchors | `typesetting/geometry.md` | Creative + Report | Decorative geometric elements, anchor placement rules |
| Cover Backgrounds | `typesetting/cover-backgrounds.md` | **Report, Creative** | Cover background rendering, transparency constraints |
| Visual Framework | `configs/visual_framework.md` | Creative | Palette mode, color harmony, SVG background params |
| Components Library | `configs/components.md` | Creative | Non-grid composition components (floating cards, oversized text, etc.) |
| Font Stacks | `configs/fonts.md` | All pipelines | Font families per pipeline (local system fonts by default, optional web fonts, ReportLab registered fonts) |

---

## Content Rules

- **Language**: Match user's query language. Chinese query → Chinese PDF.
- **Page/word count**: Respect explicit constraints (±20%). Unspecified → completeness over brevity.
- **Outline**: User-provided outlines are sacred. No reordering without asking.
- **Citations**: No fabrication. Chinese → GB/T 7714, English → APA. Search to verify.
- **Multi-part requests**: Generate ALL parts - never silently drop a component.
- **Original file preserved**: User-provided input files are read-only by default. Deliverables go to new files (`<stem>_updated.pdf` next to the input); edit an original in place only when the user explicitly asks — and then first copy it to `<stem>_backup.pdf` next to it, never into a system directory. Every `-o` target must be a new path; never pass the input path to `-o`. Temporary files go under the session's working directory — delete them when done, never write to system directories. See `briefs/process.md`.

### HTML Image Source Path Rules

When embedding images in HTML documents (Creative pipeline, HTML-rendered diagrams, or any HTML→PDF flow):

| Image location | `<img src>` value | Example |
|---|---|---|
| **Local file** | **Relative path** from the HTML file's directory | `<img src="images/chart.png">` or `<img src="./diagram.png">` |
| **Remote URL** | Only on explicit request — needs network at render time (rule 3) | `<img src="https://example.com/photo.jpg">` |

**Iron rules:**
1. **NEVER use absolute paths** for local files in HTML `<img>`, `<source>`, CSS `url()`, or any other asset reference (e.g. `/Users/alice/project/img.png`). Absolute paths break portability across machines and environments.
2. **Always use relative paths** anchored to the HTML file's own directory. If the image lives in a subdirectory, use `images/foo.png` or `./images/foo.png`.
3. **Remote URLs (`http://` / `https://`) only when the user explicitly asked for them and the machine is online.** The built-in web engine loads the page from a local file; anything the page pulls from the network — remote images, web fonts, CDN scripts such as Mermaid / KaTeX — makes the load fail or time out on an intranet (the shell gives up after about 20 s). Default to local files. A remote URL the user asked for is left as-is (do not convert it to a local path).
4. When generating HTML from a script or blueprint, ensure all referenced assets are either (a) in the same directory as the output HTML, or (b) in a clearly named subdirectory (e.g. `assets/`, `images/`), and referenced with relative paths.
5. If a build script needs to resolve paths programmatically, compute relative paths at generation time (e.g. `os.path.relpath(image_path, html_dir)`) rather than embedding absolute filesystem paths.

---

## Figure & Diagram Embedding (All Briefs)

### Iron Rule: Figures Are Block-Level

Figures, diagrams, and charts MUST be independent block elements occupying full width. **Never** float/wrap figures alongside body text - this causes the text-diagram overlap badcase.

| Brief | Correct embedding | Forbidden |
|-------|-------------------|-----------|
| Report (ReportLab) | `story.append(Image(...))` as standalone Flowable | Placing images inside Paragraph text, simulating float |
| Creative (HTML) | `<figure style="display:block; width:100%; margin:2em auto">` | `float:right`, `display:flex` with text, `wrapfigure`-style CSS |

### Complex Diagram Strategy

When a diagram has **>12 nodes, >3 subgroups, or intricate connections**, do NOT try to render it as one giant figure. Instead:

1. **Table for details** - structured data (phases, components, specs) goes into a proper table
2. **Simplified overview diagram** - a stripped-down flowchart/Mermaid showing only the top-level flow (≤8 nodes)
3. **Cross-reference** - table caption + diagram caption reference each other

This "table + simple diagram" pattern prevents:
- Diagrams overflowing page boundaries
- Text becoming unreadably small to fit everything
- Layout engines mishandling oversized graphics

### Diagram Content Quality Rules (Cross-reference: `typesetting/charts.md`)

The rules above handle **how** to embed diagrams in PDF. For **what the diagram itself looks like** (node layout, connector routing, color, readability), follow the rules below together with the chart styling rules in `typesetting/charts.md` (this tool has no separate `charts` skill):

**Before generating ANY flowchart/diagram for PDF embedding, check these:**

1. **Connectors must not pass through nodes** - If 3+ layers exist, connect adjacent layers only (top→mid, mid→bottom). Never draw top→bottom lines through middle nodes. Use detour paths if cross-layer links are needed.
2. **Multiple arrows into one node must not pile up** - Distribute entry points evenly along target edge, or use merge-then-enter pattern (sources converge to a vertical merge line, then single arrow to target).
3. **Low-saturation fills only** - Node backgrounds must be pale (`#EFF6FF`, `#F0FDF4`). High-saturation colors (`#3B82F6`, `#10B981`) only for borders or small accents. No children's-art color schemes.
4. **Phase titles vs sub-steps must be visually distinct** - Different background color, font size, and font weight. Never same-style boxes for both.
5. **Font sizes must be readable at final output size** - Sizes depend on the embedding context:
   | Output context | Node title min | Description min | Label min |
   |---------------|----------------|-----------------|-----------|
   | Standalone PNG (web/presentation, ≥1200px wide) | 14px | 12px | 11px |
   | Embedded in A4 PDF (ReportLab or HTML→PDF, ~450pt content width) | 10pt | 8pt | 7pt |
   | Embedded in slide deck (landscape, ~720pt wide) | 12pt | 10pt | 9pt |

   **Principle**: After embedding, the smallest text in the diagram must still be legible when the document is viewed at 100% zoom. If the diagram is scaled down to fit page width, recalculate: `effective_size = original_size × (display_width / canvas_width)`. If effective size drops below the minimum, either increase original font size or reduce diagram complexity.
6. **Legend/annotations must not overlap content** - Separate container, ≥ 40px gap from last node, fully within canvas bounds.

**For HTML-rendered diagrams**: Use low-saturation fills (`#EFF6FF`, `#F0FDF4`), CSS flexbox/grid for node layout, SVG `<line>`/`<path>` for connectors, and verify no overlap at final render size.
**For ReportLab-drawn diagrams**: Same principles apply - use `Drawing()` with explicit coordinates, check node bounding boxes for overlap before finalizing.

### Diagram Generation Strategy (Per-Brief)

Diagram rendering depends on the target brief:

| Target Brief | Diagram Method | Rationale |
|---|---|---|
| **Report** (ReportLab) | HTML/CSS → single-page PDF → PNG → `Image()` | HTML/CSS handles any layout natively |
| **Creative** (HTML) | Directly in HTML (CSS flexbox/grid + SVG connectors) | Already in the HTML document |

**HTML/CSS diagram pipeline (Report brief).** The page is rendered by the tool's built-in web engine
(user decision D14: no separate browser). There is no screenshot interface, so render the diagram to a
single-page PDF first and rasterize that with PyMuPDF (preinstalled in the document runtime):

```bash
# 1. Write diagram HTML (CSS grid/flexbox + SVG connectors); the page is the diagram's own size
cat > diagram.html << 'EOF'
<!-- LLM generates: nodes as divs, arrows as SVG lines/paths -->
EOF

# 2. Export a single-page PDF with the built-in engine (must run inside the tool's AI session)
node "${FC_SKILLS_DIR}/pdf/scripts/html2poster.js" diagram.html --output diagram.pdf --width 720px

# 3. Rasterize at 300dpi (PyMuPDF ships with the document runtime)
fc-python -c "import pymupdf; d = pymupdf.open('diagram.pdf'); d[0].get_pixmap(dpi=300).save('diagram.png')"

# 4. Embed in ReportLab (Report brief)
from reportlab.platypus import Image
img = Image('diagram.png', width=450)  # auto height via aspect ratio
story.append(img)
```

---

## Vector Rendering Iron Rule

**The final PDF MUST be generated by `html2pdf-next.js` / `html2poster.js` (the built-in web engine's native PDF output) or ReportLab — NEVER via screenshot-to-PDF.**

| Scenario | Correct Method | Forbidden |
|----------|---------------|-----------|
| Creative pipeline (single/multi-page) | `page.pdf()` via `convert.blueprint` or `html2pdf-next.js` | `page.screenshot()` → image → wrap as PDF |
| Report cover (ReportLab) | `cover_render.py` → merge via pypdf | Screenshot cover → embed as image |
| Cover pages (Report route) | `cover_render.py` → merge via pypdf | Exporting the cover as an image and embedding that |
| Full-page posters/infographics | `html2poster.js` (auto overflow:hidden + height measurement + `page.pdf()`) | Any raster pipeline for the final output |

**Why:** `page.pdf()` produces vector text + vector shapes. Text remains selectable, sharp at any zoom, and file size is smaller. Screenshot-based PDFs are raster images - blurry when zoomed, unsearchable, and 3-5× larger.

**The ONLY place screenshot/PNG embedding is acceptable:**
- **Diagrams** embedded as sub-elements inside a larger document (e.g., flowcharts in a Report). Export the diagram HTML as a single-page PDF with `html2poster.js`, rasterize it at 300dpi with PyMuPDF (`get_pixmap(dpi=300)`), then embed via `Image()` (ReportLab). There is no screenshot interface; see § Diagram embedding in SKILL.md.
- **Chart images** generated by matplotlib/plotly saved as PNG, then embedded.

These are sub-elements, not the document itself. The document-level PDF output must always be vector.

**Quick test:** Open the generated PDF, zoom to 400%. If text is blurry, you used a screenshot pipeline. Fix it.

### HTML→PDF Engine Selection Rules

There are **two dedicated scripts** for HTML→PDF. Choose based on document type:

| Document type | Script | Reason |
|---------------|--------|--------|
| **Posters, infographics, long-image single-page designs** | `html2poster.js` | Auto overflow:hidden, auto height measurement, zero margin, single-page output |
| **Cover pages (Report route)** | *(none — use ReportLab)* | Covers now render with `scripts/cover_render.py` (pure ReportLab). Do NOT use HTML for Report covers. |
| **Multi-page documents, reports, resumes** | `html2pdf-next.js` | A4/custom pagination, 20mm margin fallback, cover adaptation, pdf-lib metadata |
| **Creative pipeline (Blueprint → HTML → PDF)** | `html2pdf-next.js` via `convert.blueprint` | Called internally by design_engine pipeline |

#### Poster / Single-Page Long-Image → `html2poster.js`

```bash
node "${FC_SKILLS_DIR}/pdf/scripts/html2poster.js" poster.html --output poster.pdf --width 720px
```

`html2poster.js` automatically:
- Forces `overflow: hidden` on `.poster` / `.page` containers (clips decorative overflow)
- Injects `@page { margin: 0 }` (zero margins always)
- Syncs `html/body` background with poster background color
- Measures `.poster` scrollHeight and uses it as PDF height
- Generates a single-page vector PDF with exact content dimensions

**Use this for ANY fixed-width, dynamic-height, single-page design.**

#### Documents / Multi-Page → `html2pdf-next.js`

```bash
node "${FC_SKILLS_DIR}/pdf/scripts/html2pdf-next.js" input.html --output output.pdf --width 210mm --height 297mm
# Or via pdf.py wrapper:
fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf.py" convert.html input.html --output output.pdf
```

Pre-render hooks auto-handle @page injection, overflow detection, cover adaptation, font waiting, and pdf-lib metadata.

**Mermaid and KaTeX are NOT bundled.** Mermaid has to be loaded by the HTML itself (usually from a public CDN); KaTeX is auto-injected from jsdelivr only when the page contains raw math but no KaTeX. Offline both fall back to the raw source text after a short timeout (Mermaid up to 30 s, KaTeX up to 15 s; the script then reports「公式按原文显示」). Do not make them required steps — for formulas prefer plain text, ReportLab `<super>`/`<sub>`, or a matplotlib mathtext PNG.

#### ⚠️ Iron Rule: No Hand-Written Rendering Scripts

Common issues with hand-written Python `page.pdf()` (the dedicated scripts handle these automatically):
1. **Missing `@page` rule** → browser default margin causes content overflow to second page or white edges
2. **Oversized elements not fixed** → large elements with `break-inside: avoid` block pagination, content gets truncated
3. **Rendering before fonts are loaded** → Chinese text displays as squares or falls back to wrong font
4. **No overflow detection** → content exceeds page boundary without awareness
5. **No metadata** → PDF title, author, and other info missing

**Iron rule: Posters and cover pages use `html2poster.js`, multi-page documents use `html2pdf-next.js`. Do not write your own rendering scripts: the page object in `_shared/fc-page.js` reaches the tool's shell through the backend, and only the dedicated scripts know how to drive it.**

> **⚠️ Cover page note:** Report covers are rendered with ReportLab (`scripts/cover_render.py`), NOT HTML — so this gotcha no longer applies to them. It remains relevant only if you hand-author a full-page fixed HTML layout (rare): such a layout uses `position: absolute`, which `html2pdf-next.js` would convert to `static` flow and break — use `html2poster.js` for that case.

### No overflow:hidden on Fixed-Size Pages (html2pdf-next.js only)

When using `html2pdf-next.js` for documents, **NEVER set `overflow: hidden` on `html`, `body`, or the main page container**.

> **Note:** This rule does NOT apply to posters rendered via `html2poster.js` — that script automatically adds `overflow: hidden` to `.poster`/`.page` containers to clip decorative overflow. You don't need to add or remove it manually.

| Problem | Cause | Fix |
|---------|-------|-----|
| Browser preview cuts off bottom content, can't scroll | `overflow: hidden` on container + viewport < design height | Remove `overflow: hidden` |
| html2pdf-next.js "Fixed vertical overflow" warning, layout may break | Pre-render detects `scrollHeight > clientHeight` + hidden overflow, force-expands container | Remove `overflow: hidden` |

**Always pair fixed-size pages with `@media screen` auto-scale** so the full page is visible in any browser window without scrolling. See `briefs/creative.md` § 0.5 for the CSS pattern.

### Full-Bleed Rule (No White Margins)

When generating HTML for HTML→PDF, the content **MUST fill the entire page** with zero margins. White side margins = broken layout.

**Mandatory CSS for any HTML → PDF:**
```css
@page {
  size: <width> <height>;  /* e.g., 720px 960px, or A4 */
  margin: 0;
}
html, body {
  margin: 0;
  padding: 0;
}
```

**Common causes of white margins:**
1. Missing `@page { margin: 0 }` - browser default margins kick in (~1cm each side)
2. Content width doesn't match page width - e.g., canvas is 720px but page is A4 (794px)
3. Missing `@page { size }` declaration in the HTML
4. Content has explicit `max-width` that's narrower than the page

**For blueprint pipeline:** `design_engine.py` now injects `@page { size: var(--canvas-w) var(--canvas-h); margin: 0; }` automatically.
**For raw HTML:** YOU must include the `@page` rule. No exceptions.
**For direct HTML→PDF:** Pass `margin: { top: 0, right: 0, bottom: 0, left: 0 }` to `page.pdf()` (`html2poster.js` and `html2pdf-next.js` already do).

### Background Color Consistency (No Color Mismatch)

**`html` / `body` background color must match the content canvas background color.**

HTML→PDF with `printBackground: true` (the default in both scripts) renders the body background color. If body is white while the content area is gray/colored, color-inconsistent borders/gaps will appear in the PDF.

#### Single-color documents (all pages same background)

```css
/* MANDATORY: body background = content background */
html, body {
  margin: 0;
  padding: 0;
  background: var(--c-bg);  /* Same color as content canvas */
}
```

#### Multi-page documents with mixed backgrounds (e.g. dark cover + white body pages)

**Root cause:** The print engine resolves `.page { width: 210mm }` and `@page { size: 210mm }` to slightly different sub-pixel values (e.g. 793.688px vs 793.701px). This creates a <1px gap at the right/bottom edge of each `.page` div where `body`'s background shows through. On dark pages, a white `body` background makes this gap visible as a white edge.

**Fix — set `body` background to the document's dominant dark color:**

```css
:root {
  --primary: #0f172a;  /* darkest page background */
}
html, body {
  margin: 0;
  padding: 0;
  width: 210mm;  /* match @page size */
  background: var(--primary);  /* fallback for sub-pixel gaps */
}
```

**Why this works and doesn't break white pages:**
- Dark pages: sub-pixel gap reveals dark `body` → gap invisible.
- White pages: `.page-white { background: #ffffff }` fully covers `body` → dark body never visible.
- The gap is <1px — even on white pages, the dark body at the extreme pixel edge is imperceptible after anti-aliasing.

**Rule: when generating multi-page HTML with mixed backgrounds, always set `html, body { background }` to the darkest page's background color.** If all pages are light/white, use the lightest content background (e.g. `#f8fafc`). Never leave `body` background unset (browser default = white = guaranteed white edges on dark pages).

### Content Centering (No Left/Right Drift)

**After HTML-to-PDF conversion, content must be centered, no left or right drift allowed.**

Common drift causes:
1. `@page { margin }` not 0 — browser default margin causes drift
2. `.safe-zone` or content container `inset` / `padding` left-right asymmetric
3. Content container has `max-width` but no `margin: 0 auto`
4. Grid components only occupy partial column width (e.g. `1/1 → X/7` only uses left half)
5. **Decorative elements overflow page boundary** — elements with `width > 100%` or negative offsets (e.g. glow circles, gradient overlays) inflate `scrollWidth` beyond page width. the print engine shrinks all content to fit, causing left-shift. **Fix: add `overflow: hidden` to `.page` containers.** See `typesetting/overflow.md` §3.5 for horizontal flex overflow rules.

### Anti-Void Edges (No Large Blank Margins)

**Content should not have large meaningless whitespace at page edges, top, or bottom.**

- Content should make full use of page area; do not cram all content in the top half while leaving the bottom blank
- For multi-page documents, each page's fill rate should be ≥ 60% (see `pagination.md` last page ≥ 40% rule)
- For single-page posters/infographics, fill rate should be ≥ 70%

---

## Preflight (Quality Assurance)

Every PDF must pass preflight checks before delivery. Each brief specifies the exact commands.

### HTML Pre-Render Validation (MANDATORY for ALL HTML→PDF paths)

**Before** calling `html2pdf-next.js`, `html2poster.js`, `convert.blueprint`, or any HTML→PDF, run:

```bash
fc-python "${FC_SKILLS_DIR}/pdf/scripts/poster_validate.py" check-html <your_file>.html
```

| Result | Action |
|--------|--------|
| **PASS** (no errors) | Proceed to PDF generation |
| **ERROR** items | Must fix before generating PDF. Use `--fix --output <file>.html` for auto-repair |
| **WARNING** items | Review; non-blocking but should be addressed |

**Key checks:**
- `OVERFLOW_HIDDEN_CONTAINER` (error): `overflow:hidden` on html/body/.page clips content in browser preview and triggers html2pdf-next.js auto-fix that may break layout
- `FIXED_SIZE_NO_SCREEN_ADAPT` (warning): fixed-size page without `@media screen` auto-scale — browser preview requires scrolling
- `SCREEN_ADAPT_NO_SCALE` (warning): `@media screen` exists but lacks scale/transform/zoom
- `FONT_NO_FALLBACK` (error): font-family without generic fallback
- `COLOR_CONTRAST` (warning): text/background contrast ratio < 3:1
- Plus: remote images, absolute paths, missing margin reset, tiny fonts, background mismatch, etc.

This applies to **all three HTML routes**: Creative blueprint pipeline, Report HTML covers, and bypass/custom HTML.

### Overflow Prevention System

**→ Full spec: `typesetting/overflow.md`** - read it for any document with tables, images, or multi-column layouts.

Core principles:
1. **Measure first, draw second** - never render content without pre-calculating its dimensions
2. **Bounding Box constraint** - every element's width ≤ its parent container's `Max_Width`
3. **Text: use font metrics**, not character count, for width calculation
4. **Images: proportional scaling** - never insert at original size
5. **Tables: weight-based column width** + `Paragraph()` wrapping (never plain strings)
6. **Fallback ladder**: wrap → shrink font (max -3pt) → reduce padding → split element → log warning
7. **Vertical: KeepTogether** for heading+body, chart+caption; `repeatRows=1` for long tables

### Table Overflow Prevention (ReportLab)
**Most common layout bug: table columns exceed page margins.**

Before building any ReportLab Table:
1. Calculate `available_width = page_width - left_margin - right_margin`
2. Use proportional colWidths (`[0.25, 0.40, 0.20, 0.15]` × available_width) or fixed+flex pattern
3. `sum(colWidths)` must be ≤ `available_width` - **verify this in code**
4. Long text columns must use `Paragraph()` wrapping, not plain strings (plain strings don't wrap)
5. CJK text is wider: budget ~12pt per character at 10pt font size

See `briefs/report.md` § "Table Width Management" for code patterns.

### HTML→PDF CSS Blacklist
These CSS properties **silently break** in the engine's PDF renderer:
- `backdrop-filter` / `-webkit-backdrop-filter` - **drops entire element content**. Use solid `rgba()` backgrounds.
- `overflow: hidden` on content containers - clips content. Only safe on small decorative elements (< 200px).

After generating any HTML→PDF, **verify every page has content** (pypdf text extraction, check non-empty).

### PDF Metadata (all briefs)
Every PDF must have a **Title** (usually what the generating script already writes: `SimpleDocTemplate(title=…)` in ReportLab, `<title>` / `--title` for `html2pdf-next.js`). Set Author / Creator / Subject only when the user asked for them or the content itself provides them (a named author, a company, a one-line subject) — never write a tool, library or vendor name into these fields.

### Delivery Summary (all briefs)
Report to user: file path, size, page count. Creative adds per-page verification.

**HTML→PDF route deliverables (MANDATORY — applies to ALL briefs that use HTML to generate PDF):**
Whenever the HTML→PDF pipeline is used (Creative route, Report cover bypass, Direct HTML Flow posters, or any HTML→PDF path), you MUST deliver **both files** to the user:
1. **HTML** — the source HTML file, so the user can edit and reuse the design
2. **PDF** — the final vector PDF (`page.pdf()` output)

Optionally also provide:
3. **Image** — an optional preview (PNG or JPG) of a page, for quick sharing. There is no screenshot interface: render it from the finished PDF with the preinstalled PyMuPDF — `fc-python -c "import pymupdf; d = pymupdf.open('output.pdf'); d[0].get_pixmap(dpi=150).save('preview.png')"`

All file paths must be reported to the user. **Never deliver only the PDF without the HTML source.**

---

## Tooling Reference

### CLI: `fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf.py" <command>`

```bash
# Environment
env.check                    # Check deps
env.fix                      # List missing core dependencies (installs nothing)

# Quality
code.sanitize <script>       # Sanitize forbidden Unicode
content.sanitize <file> [--apply]  # Fix content issues (CJK, encoding)
meta.brand <pdf> [-t title]  # Normalise the Title only — see the note below before using it
font.check <pdf>             # Scan for missing glyphs
toc.check <pdf>              # Validate TOC

# Conversion
convert.blueprint <llm_json_response.md> -o final.pdf  # CRITICAL FOR CREATIVE: Auto-extracts JSON, compiles, and renders PDF.
convert.blueprint <llm_json_response.md> -o final.pdf --web-fonts  # only when the user explicitly wants Google Fonts and the machine is online
convert.html <html>          # HTML → PDF (built-in web engine)
convert.office <file>         # Office → PDF (LibreOffice)

# Processing
extract.text <pdf>            # Extract text
extract.table <pdf>           # Extract tables
extract.image <pdf>           # Extract images
pages.merge a.pdf b.pdf -o out.pdf
pages.split <pdf>
pages.clean <pdf>             # Remove blank pages
form.info <pdf>               # Inspect form fields
form.fill <pdf>               # Fill form
form.annotate <pdf>           # Fill via annotations
meta.get <pdf>
meta.set <pdf> -o out.pdf -d '{"Title": "..."}'
```

**About `meta.brand` (not a mandatory step):** it only normalises the Title — Author / Creator / Producer are written solely when you pass `--author` / `--creator` / `--producer`, and it never writes a tool or vendor name. It rebuilds the PDF page by page with pypdf, so everything that is not a page gets dropped: bookmarks/outline, named destinations (internal anchor links may rely on them), AcroForm, XMP metadata. Set the metadata when the document is generated; to change it afterwards on a finished document use `meta.set … -o out.pdf` (pikepdf — keeps the rest of the document intact).

### Poster/HTML Validator: `fc-python "${FC_SKILLS_DIR}/pdf/scripts/poster_validate.py`
```bash
check-html <html>                              # Pre-render validation (overflow:hidden, @media screen, fonts, contrast, etc.)
check-html <html> --fix --output <fixed.html>  # Auto-fix errors (remove overflow:hidden, add font fallback)
check-pdf <pdf> --source-html <html>           # Post-render validation
check-pdf <pdf> --poster                       # Poster mode: suppress ORPHAN_PAGE warning
```

**check-html checks include:**
- `OVERFLOW_HIDDEN_CONTAINER` (error): overflow:hidden on html/body/.page/.poster — clips content
- `FIXED_SIZE_NO_SCREEN_ADAPT` (warning): fixed-size page without @media screen auto-scale
- `SCREEN_ADAPT_NO_SCALE` (warning): @media screen exists but lacks scale/transform/zoom
- `FONT_NO_FALLBACK` (error): font-family without generic fallback (sans-serif/serif)
- `COLOR_CONTRAST` (warning): text/background contrast ratio < 3:1
- `BG_COLOR_MISMATCH` (warning): body background differs from .canvas/.poster background
- `SCREEN_BG_MISMATCH` (warning): @media screen html background differs from body/canvas background
- `MULTIPAGE_BODY_BG_MISSING` (warning): multi-page document with dark `.page` backgrounds but no `html/body` background color. Sub-pixel gaps at page edges reveal white body, causing visible white edges on dark pages. Resolves `var()` references via `:root` variables.
- `SCREEN_NO_BG` (warning): fixed-size page's @media screen block lacks html background color
- `OVERFLOW_DECORATION` (warning): negative position values may cause black edges
- `NO_PAGE_SIZE` / `MISSING_MARGIN_RESET` / `WHITE_BACKGROUND` / `TINY_FONT` / etc.


### Design Engine: `fc-python "${FC_SKILLS_DIR}/pdf/scripts/design_engine.py"`
```bash
compile --blueprint <json_file> --output poster.html [--web-fonts]  # CRITICAL: Compile JSON blueprint to HTML (local fonts by default; --web-fonts = Google Fonts, needs internet)
derive "document title or description"         # Auto-derive intent from content
palette --intent calm --mode dark               # Generate HSL-locked palette
palette-cascade --intent cold --mode minimal    # Generate role-based cascade palette (V2, preferred)
svg --svg-type flow --dimensions 720x960        # Generate SVG background (--svg-type: flow / grid / noise / supergraphic / ordered_texture)
full --intent energy --mode dark --dimensions 720x960 --output-dir ./assets/
audit --palette-json palette.json              # Check palette constraints
```

### Palette Generator (for Report route): `fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf.py" palette.generate`
```bash
palette.generate --title "document title" --mode minimal   # Output: ready-to-paste ReportLab Python code
palette.generate --title "..." --format json               # Output: raw JSON
palette.generate --title "..." --format css                # Output: CSS custom properties
palette.generate --title "..." --mode dark --harmony complementary --seed 42
```

### Cascade Palette (V2 - Preferred): `fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf.py" palette.cascade`
```bash
palette.cascade --title "document title" --mode minimal    # Output: summary table with all 12 roles
palette.cascade --title "..." --format json                # Full structured JSON (roles + cover + body + charts + semantic)
palette.cascade --title "..." --format css                 # CSS custom properties by tier
palette.cascade --title "..." --format reportlab           # Ready-to-paste ReportLab Python code
```
**⚠️ Cascade palette is the preferred palette system.** It enforces area ∝ 1/saturation (larger areas = lower saturation) and outputs unified color subsets for cover, body, and charts from one base hue. Use `palette.cascade` instead of `palette.generate` for new documents.

**⚠️ Report route MUST call `palette.cascade` (or `palette.generate`) before writing any ReportLab code.** The output is copy-paste ready - no manual hex picking allowed.

> **Note**: `design_engine.py compile` produces **HTML** from a JSON blueprint. To get a **PDF**, use `pdf.py convert.blueprint` which internally calls `compile` → built-in web engine render → PDF output. In the Creative pipeline, always use `convert.blueprint` for the final PDF. Both reference no web font by default (local system fonts only); add `--web-fonts` to either only when the user explicitly asks for Google Fonts and the machine is online.

### Tech Stack per Brief

| Brief | Primary Tool | Secondary | Emoji Support | Custom Page Size |
|-------|-------------|-----------|---------------|-----------------|
| Report | ReportLab + pypdf | **ReportLab cover (`cover_render.py`)** | ❌ (tofu □) | Manual pagination |
| Creative | the built-in web engine *(ships with the tool; needs Node from the system PATH — not bundled)* | html2pdf-next.js (pdf-lib for post-processing) | ✅ native | ✅ any size |
| Process | pikepdf, pdfplumber | LibreOffice (soffice) *(optional resource pack — the user installs it from 设置 → 外部依赖安装; not substitutable)* | N/A | N/A |

> **Cover System (V4.0)**: Report covers are rendered with **ReportLab** via
> `scripts/cover_render.py` (templates 01–05 light, 06–08 dark, 09 institutional) and
> merged as page 1 via pypdf — **no HTML needed**. Creative composes its cover inside
> its own HTML document. Fonts are auto-detected from the host and chosen by cover style (see
> `typesetting/cover.md` Part 3).
>
> **LibreOffice:** always go through the unified launcher; its contract is in `${FC_SKILLS_DIR}/_shared/LIBREOFFICE-README.md`. If no usable LibreOffice is found, retain the existing files and follow [env_setup/libreoffice-unmanaged.md](env_setup/libreoffice-unmanaged.md): tell the user which steps cannot run and ask the user to install it from 设置 → 外部依赖安装 (never install it yourself). Continue through the launcher afterwards.
>
> **Fallback**: If Report brief content has emoji → reroute to Creative.

---

## File Map

```
SKILL.md                            ← You are here
briefs/
  report.md                         ← Report production: ReportLab workflow + API + resume(ATS)
  creative.md                       ← Creative production: 5-phase generative design workflow
  poster.md                          ← Poster scene rules: density, font sizing, fill constraints (overlay on creative.md)
  process.md                        ← PDF processing: extract/merge/split/form/convert/reformat
  process-advanced.md               ← Advanced reference (encrypted/corrupted/OCR/batch/perf) - load on demand
configs/
  visual_framework.md               ← Palette mode, color harmony, SVG background params
  components.md                     ← Non-grid composition components (floating cards, etc.)
  fonts.md                          ← Font stacks per pipeline (Creative/Report)
typesetting/
  palette.md                        ← Color system + typography + anti-patterns + spacing
  cover.md                          ← ReportLab cover engine V4.0 (templates 01–09) + selection matrix + font strategy + color rules
  cover-backgrounds.md              ← Cover background rendering rules + transparency constraints
  charts.md                         ← Chart styling + anti-stacking rules + axis/grid/legend treatment
  overflow.md                       ← Bounding box system, text/image/table overflow prevention
  pagination.md                     ← Cross-page integrity, orphan/widow control, CJK punctuation
  typography.md                     ← Font size scale, line-height, spacing system
  geometry.md                       ← Geometric anchor system (decorative elements, lines, shapes)
  fill-engine.md                    ← Adaptive anti-void layout engine V2.0
scripts/
  pdf.py                            ← CLI tool (30 subcommands)
  cover_render.py                   ← ReportLab cover engine (templates 01–09, host font detection). Report covers.
  pdf_qa.py                         ← PDF quality checker (metadata, fonts, overflow, margins, tables, formulas)
  design_engine.py                  ← Generative SVG + palette engine (palette/svg/compile/derive/audit)
  poster_validate.py                ← HTML/PDF validator
  toc_validate.py                   ← TOC validator
  html2pdf-next.js                  ← HTML→PDF converter for documents (built-in web engine + pdf-lib; no Paged.js)
  html2poster.js                    ← HTML→PDF converter for posters/single-page (built-in web engine; auto overflow:hidden, dynamic height)
  cover_validate.js                 ← (legacy) HTML cover overlap detection — NOT used by the ReportLab cover engine; kept only for hand-authored HTML covers.
```

### Loading Protocol

1. **Always read**: This file (SKILL.md)
2. **Read ONE brief**: The matched brief file - it contains the complete workflow
3. **Read typesetting on demand**: Only when the brief says to (standard tasks)
4. **Never load all files upfront** - briefs reference what they need

### Script Path Setup (MANDATORY before any script call)

All paths are relative to `${FC_SKILLS_DIR}/pdf` — the skill's root, provided by the tool as an environment variable (nothing to resolve or assign):

```bash
# All commands use ${FC_SKILLS_DIR}/pdf:
fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf.py" code.sanitize generate_pdf.py
fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf.py" meta.get output.pdf
fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf.py" font.check output.pdf
fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf.py" toc.check output.pdf
fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf.py" pages.clean output.pdf -o output_clean.pdf
fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf_qa.py" output.pdf
fc-python "${FC_SKILLS_DIR}/pdf/scripts/poster_validate.py" check-html page.html
fc-python "${FC_SKILLS_DIR}/pdf/scripts/poster_validate.py" check-pdf output.pdf
```

**For Python imports** (when generation code needs to import skill modules):

```python
import sys, os
_scripts = os.path.join(os.environ["FC_SKILLS_DIR"], "pdf", "scripts")
if _scripts not in sys.path:
    sys.path.insert(0, _scripts)
```

**⚠️ NEVER use bare `fc-python scripts/pdf.py ...`** - it only works if cwd happens to be the skill directory. Always use `${FC_SKILLS_DIR}/pdf/scripts/` as the absolute prefix.

---

## 8. Quality Checklist (Mandatory after every PDF generation)

> The following checks come from the `typesetting/` spec files and are **mandatory** quality gates.

### Automated Detection (Must Run)

```bash
fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf_qa.py" <output.pdf>
fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf_qa.py" --poster <output.pdf>   # poster mode: skip content fill ratio, check all pages for full-bleed
fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf_qa.py" --skip-cover --formulas <output.pdf>   # skip cover for margin check, enable formula overflow
fc-python "${FC_SKILLS_DIR}/pdf/scripts/pdf_qa.py" --no-tables <output.pdf>   # creative mode: skip table centering check
```

> **Dependency**: Requires `pymupdf`, which ships with the document runtime. If it is missing, the installation is incomplete — tell the user to reinstall 前端控制台 (the settings page cannot install it) — and use the manual checklist below.

Run `pdf_qa.py` after generating a PDF. It auto-detects: metadata completeness, page size consistency, blank pages, CJK punctuation placement, color count, font embedding status, content overflow, content fill ratio, cover full-bleed, margin symmetry, table centering, formula overflow.
- **`--poster` mode**: skips content fill ratio check (poster last page naturally has less content), checks ALL pages for full-bleed (not just cover)
- **`--skip-cover`**: skips page 1 when checking margin symmetry (for documents with separately-generated covers)
- **`--no-tables`**: disables table centering check (for creative/poster documents that rarely have traditional tables)
- **`--formulas`**: enables formula overflow detection (checks if formula-like content extends past right content margin)
- Result PASS → deliver directly
- Result WARN → evaluate whether fix is needed, non-blocking
- Result FAIL → **must fix and regenerate**

### Pagination & Layout (pagination.md)

- [ ] **Last page fill ratio ≥ 40%**: No large blank areas on the final page. If insufficient, backtrack to compress spacing/line-height/font-size
- [ ] **Major section 3/4 threshold**: H1-level headings must NOT start in the bottom 25% of a page. If remaining space < 25%, force page break and start on fresh page. Use `CondPageBreak(available_height * 0.25)` in ReportLab
- [ ] **Tables don’t split across pages**: Table header and data rows must stay together. Small tables: `break-inside: avoid`. Large tables: `thead { display: table-header-group }`
- [ ] **Punctuation placement rules**: Commas, periods, etc. must not appear at line start. Set `line-break: strict` in CSS
- [ ] **No orphan headings**: Headings must not appear alone at page bottom. Use `break-after: avoid`
- [ ] **Cards/images not cut**: `break-inside: avoid`

### Overflow Prevention (overflow.md)

- [ ] **All table cells use Paragraph() wrapping** (ReportLab): Never plain strings - they don't wrap and overflow
- [ ] **sum(colWidths) ≤ available_width**: Verified in code, not assumed
- [ ] **Images/charts proportionally scaled**: Never inserted at original dimensions; always `fit_image()` or `max-width: 100%`
- [ ] **Long tables have repeatRows=1**: Table header repeats on every page when table breaks across pages
- [ ] **Heading + first paragraph in KeepTogether**: Prevents orphan headings at page bottom
- [ ] **Chart + caption in KeepTogether**: Prevents chart on one page, caption on next
- [ ] **CJK text uses wordWrap='CJK'**: Required for proper line-breaking of Chinese/Japanese/Korean
- [ ] **URLs/long strings have word-break**: `overflow-wrap: break-word` (HTML) or manual splitting (ReportLab)
- [ ] **Font degradation fallback**: Tight columns can shrink font by up to 3pt before clipping

### Color (palette.md) - Report & Creative only

- [ ] **Entire document ≤ 5 colors**: Primary + secondary + accent + neutral + background
- [ ] **All colors traceable to primary**: Secondary and accent derived via lightness/saturation/micro-hue shift
- [ ] **Sibling elements not differentiated by different hues**: Use opacity/lightness/borders instead
- [ ] **Gradient endpoints hue difference < 20°**: No warm-to-cool gradients
- [ ] **No high-saturation color blocks**: Avoid eye strain

### Cover V2 (cover.md)

- [ ] **Evaluate whether a cover is needed**: Reports, proposals, analysis, white papers, manuals ≥ 3 pages → **always add cover (default ON)**. Skip cover ONLY for: resumes, CVs, letters, memos, forms, checklists, invoices, internal notes, or documents ≤ 2 pages
- [ ] **Single PDF output**: Cover is merged into the final PDF as page 1. **Report**: cover rendered by `cover_render.py` (ReportLab) → merged as page 1 via pypdf. **Creative**: cover is part of the same HTML document. NEVER deliver a separate cover file
- [ ] **Page isolation**: Cover NEVER shares a page with TOC or body content. **Report**: inherent via pypdf merge (separate PDFs). **Creative**: CSS page-break ensures isolation
- [ ] **Absolute Anchor Grid**: All elements use percentage Y-anchors (Part 0, A0.1). NO flow-based layout
- [ ] **Z-Index Layers**: Render in strict order: Layer 0 (bg fill) → Layer 1 (decorative, CLIPPED) → Layer 2 (structure lines) → Layer 3 (text)
- [ ] **Typography Weight System**: Use weight/spacing/opacity hierarchy per A0.2 (Kicker: 16pt+3pt spacing+60% opacity; Hero: 45-65pt Heavy; Meta: 20-22pt; Summary: 16-18pt Regular line-height 1.6)
- [ ] **Mandatory Summary Block** 🆕: Every cover MUST include a Summary/Description drawer (2-4 lines). If user provides none, auto-generate placeholder text (S3.5)
- [ ] **Safety checks**: Hero title overflow (max 3 lines, auto-reduce font S3.1); Zone collision detection (S3.2); Uppercase lock for Latin kickers/footers/watermarks (S3.3); Hard width boundary enforcement (S3.4); Summary auto-generation (S3.5); **Background watermark full-display enforcement (S3.6)**
- [ ] **Background watermark complete** 🆕: All background layer watermark text (year, document type, sidebar text) must be 100% visible within page bounds - auto-shrink font if needed, NEVER clip/truncate
- [ ] **Data binding correct** 🆕: Hero Title = company/entity name (biggest, heaviest text); Kicker = report type/subtitle (small decorative text). NEVER reverse this mapping
- [ ] **Fill Engine applied** 🆕: Font floor enforced (body ≥ 14pt single-col / 12pt dual-col, H1 ≥ 32pt, H2 ≥ 24pt, H3 ≥ 18pt); Fill Ratio calculated; inflation triggered when < 65%; Y-axis golden-ratio anchor when < 40%
- [ ] **Selected one of templates 01–09**: Report templates 01–05 (light) + 06–08 (dark) + Institutional 09. Autonomously select the best-fit template by analyzing document intent (Calm/Tension/Energy/Authority/Warmth) and document type per Part 2 Intent × Type matrix. Thesis proposals/dissertations/institutional submissions → **default Template 09**. No global default - every selection must be a deliberate design decision
- [ ] **Typography weight hierarchy**: Hero 45-65pt Heavy, Meta 20-22pt Regular, Kicker/Footer 16pt with 3pt letter-spacing + 60% opacity, Summary 16-18pt Regular
- [ ] **Base spacing unit**: `U = W * 0.05` - all spacing should be multiples of U
- [ ] **Bounding box via absolute anchors**: Each block anchored to fixed Y%, grows only within its own zone, never pushes adjacent blocks
- [ ] **Safe zone margin**: 8-12% on all sides per template spec (corner marks for Template 04 at 8%)
- [ ] **Cover whitespace ≥ 60%**: Restraint > clutter (but Summary block fills mid-page void intentionally)
- [ ] **Cover colors consistent with body**: No independent color scheme; white/light backgrounds only
- [ ] **Clip-path on Layer 1**: All background decorative elements must be clipped to page bounds
- [ ] **Clip scope = Layer 1 ONLY** �F: `saveState()`/`clipPath()` must `restoreState()` BEFORE rendering Layer 2 lines and Layer 3 text. Text rendered inside clip scope = text gets cut off
- [ ] **No page border/frame** �F: Cover page must have `showBoundary=0`, no `canvas.rect(0,0,W,H)`, no CSS border/outline on cover container
- [ ] **Line-to-text minimum gap** �F: Decorative lines (Layer 2) must be at least `U` (= `W * 0.05`) away from any text content
- [ ] **No dark/gradient backgrounds**: No dark fills, no gradients, no high-saturation schemes
- [ ] **Hard width enforcement**: Text wraps vertically at zone boundary, NEVER bleeds horizontally past assigned width
- [ ] **✅ Report covers use ReportLab** — render via `scripts/cover_render.py` (templates 01–09) and merge as page 1 via pypdf. Do NOT build Report covers with HTML. (Creative composes its cover inside its own HTML document.) Pick a template per `typesetting/cover.md` Part 2; pass a palette from `palette.cascade`.
- [ ] **Line-length alignment (S3.7)**: Vertical lines match text block height (± 1U); horizontal lines ≥ widest text element width (never shorter than text)
- [ ] **Vertical balance (S3.8)**: No >40% dead whitespace at bottom; sparse content uses centered distribution; CJK titles 15-20% larger than Latin equivalent
- [ ] **Percentage positioning safety (S3.9)**: Every element with `top: XX%` must have a containing block with deterministic height (`height: 100%`, `inset: 0`, or `top+bottom` pair). Wrappers without explicit height + percentage-positioned children = overlap bug. Prefer px values over percentages
- [ ] **Cover colors from palette system**: All `:root` CSS variables populated by `palette.cascade` output. Template HTML uses `--c-bg`, `--c-accent`, `--c-text`, `--c-muted` — no hardcoded hex values in generated HTML

### Geometric Anchors (geometry.md)

- [ ] **Anchors use only the primary color**: Layer via opacity, don't mix colors
- [ ] **Strokes over fills**: Solid elements ≤ 30%
- [ ] **Ultra-thin lines**: stroke-width 0.3-0.8px
- [ ] **Asymmetric placement**: Offset creates tension
- [ ] **Elements ≤ 8**: Restraint, don't clutter

### Charts (charts.md)

- [ ] **No text stacking/overlap**: All chart labels, values, and legends must be collision-free
- [ ] **Chart-to-text separation**: Minimum 24pt gap above and below charts; 8pt between chart and caption; 30pt between consecutive charts
- [ ] **Legend-to-chart non-overlap**: Legend MUST NOT overlap chart data area. Use `bbox_to_anchor` or external placement
- [ ] **Value label anti-collision**: Adjacent value labels that overlap must be staggered, rotated, or selectively hidden
- [ ] **Pie charts → Donut by default**: hole_ratio 60-70%, center shows total/core metric
- [ ] **Small pie slices handled**: Slices < 5% use leader lines, < 3% merge to "Others", or strip labels to rich legend
- [ ] **Bar chart auto-rotation**: If X-axis labels avg > 5 CJK chars (or 10 Latin), auto-convert to horizontal bars
- [ ] **Line chart labeling**: Only label start, end, max, min points - NOT every data point
- [ ] **Axis cleanup**: Top/right spines deleted, grid lines dashed at 0.5pt/20% opacity (or hidden if values labeled)
- [ ] **Bar micro-rounding**: Top border-radius 2-4px, bar-to-gap ratio 1.5:1 or 2:1
- [ ] **Legend de-boxed**: No border on legend, horizontal layout, small circle markers
- [ ] **Chart title hierarchy**: Bold main title left-aligned above chart, lighter subtitle below it

### Global Layout

- [ ] **Margin symmetry**: `left_margin == right_margin` - asymmetric margins cause off-center content (ReportLab and HTML both checked)
- [ ] **Full-bleed enforcement (HTML)**: HTML includes `@page { size: <w> <h>; margin: 0; }` and `html,body { margin:0; padding:0; }`. No white side margins in the output PDF
- [ ] **Background color consistency (HTML)**: `html, body { background }` set explicitly. Single-color docs: match content canvas. Multi-page mixed docs: use the darkest page's background color. Mismatch or missing = sub-pixel white edges on dark pages
- [ ] **Content centering (HTML)**: Content is centered in PDF, not drifting left or right. Check: symmetric inset/padding, full-width grid columns, no unbalanced max-width
- [ ] **Anti-void edges**: No large meaningless blank areas at top, bottom, or sides. Content fills ≥ 60% of page (multi-page) or ≥ 70% (single-page poster/infographic)
- [ ] **Fill Engine applied**: Pages with < 80% fill ratio trigger the fill engine (see `fill-engine.md`)
- [ ] **Table centering**: ALL tables must be horizontally centered on the page. ReportLab: use `hAlign='CENTER'` on Table flowable. HTML: use `margin: 0 auto` on table element. NEVER let tables float left with right-side whitespace
- [ ] **Table column width**: Table total width should be 85-100% of content area width. Avoid narrow tables (< 60% width) that look lost on the page. If table is narrow, expand column widths proportionally or use `colWidths` to fill available space

### Exam / Quiz / Test Paper Rules

- [ ] **Question numbering**: Use hierarchical numbering (一、二、三 for sections; 1. 2. 3. for questions; (1)(2)(3) or A B C D for sub-questions/options)
- [ ] **Option indentation**: Multiple-choice options MUST be indented relative to the question stem. Minimum `leftIndent = 24pt` (2em). Options must NEVER start at the same X position as the question number
- [ ] **Option layout**: ≤4 short options (≤4 chars each) → 2×2 grid or single row. >4 options or long text → vertical list, one per line. Each option on its own line gets consistent indentation
- [ ] **Answer space reservation**: MUST reserve blank space for handwritten answers. Calculation: short answer = 2-3 blank lines (40-60pt); paragraph/essay = 8-15 blank lines (160-300pt); math work = 6-10 blank lines (120-200pt); fill-in-the-blank = inline underline (min 80pt width). Use `Spacer(1, height)` in ReportLab
- [ ] **Answer line style**: Use light gray dashed or dotted horizontal lines for answer areas, NOT solid black lines. Line weight ≤ 0.5pt, color = #cccccc or lighter
- [ ] **Score marking area**: Each question should have a score indicator in the margin or after the question number, e.g., “(10分)” or “[10 pts]”
- [ ] **Page density**: Exam papers should NOT be cramped. Minimum `spaceBefore=12pt` between questions. Section headers get `spaceBefore=24pt`

### Design Restraint (Anti-Gaudy)

- [ ] **Decorative elements ≤ 3 per page**: Maximum 3 decorative/non-functional visual elements per page (lines, shapes, icons, patterns). Cover page exempt
- [ ] **No gratuitous icons/emoji in headers**: Section headers should use typography hierarchy (size, weight, color) for emphasis — NOT emoji, icons, or decorative bullets unless the user explicitly requested them
- [ ] **No rainbow/multi-color schemes**: Stick to the single-family palette system. If you find yourself using 4+ distinct hue families in one document, STOP and simplify
- [ ] **No decorative borders on body pages**: Body content pages must NOT have decorative borders, corner ornaments, or page frames. Clean margins only. (Cover template 09 border is the sole exception)
- [ ] **No texture/pattern backgrounds on body pages**: Body pages use solid white or ultra-light tinted backgrounds only. No dot grids, crosshatch, diagonal lines, or any pattern fills
- [ ] **Whitespace is design**: Empty space between elements is intentional and valuable. Do NOT fill every gap with decorative elements, horizontal rules, or filler content
- [ ] **Typography over decoration**: Create visual hierarchy through font size, weight, spacing, and color — not through adding more visual elements. If a design looks busy, REMOVE elements rather than rearranging them
- [ ] **2-typeface maximum**: Entire document uses at most 2 font families (one serif, one sans-serif). No mixing 3+ fonts for “variety”
- [ ] **🚫 NO stock images / clipart / AI-generated decorations**: NEVER embed watercolor flowers, floral borders, gold frames, stock photos, clipart illustrations, or AI-generated artwork for decoration. Use geometric shapes (CSS/SVG from geometry.md) + typography for all visual design. Only user-provided content images (photos, logos, diagrams) are allowed. See `visual_framework.md` Stock Image Ban

### Output Cleanliness (All Pipelines)

- [ ] **No process artifacts in output**: NEVER include version numbers ("V3"), iteration markers, draft labels ("DRAFT"), "CONFIDENTIAL"/"机密" stamps, "Generated by AI"/"本文档由AI生成", or internal comments in the final PDF unless the user explicitly requested them
- [ ] **No auto-generated boilerplate labels**: Do not add ANY watermarks, generation notices, version numbers, timestamps, or tool names that the user didn't ask for
- [ ] **No debug output in content**: Console logs, file paths, generation timestamps, tool names, or error messages must never appear in the PDF body
- [ ] **Clean metadata only**: PDF metadata (author, title, subject) should reflect the document content, not the generation process
- [ ] **Original input untouched**: the user's original input file is untouched at its original path (unless the user explicitly asked for in-place editing); any backup you created stays next to it — these are NOT temp/retry artifacts
- [ ] **Deliverable is a new file** (`<stem>_updated.pdf`), not the input path overwritten; intermediates from chained operations are cleaned up

## 在回复里引用文件

聊天里的文档路径是可以点的——Markdown 链接、行内代码里的路径、裸路径都行，用户点一下就在 AI 会话右侧的文档分屏里打开。

- **生成了或改了文件**：每个最终文件在回复里给一次**绝对路径**，例如 `已生成 D:\docs\launch-plan.docx`，再概括主要改动。用户的源文件没有改动时，也照样给出它的路径。不要另附一份重复的文件名或路径清单。
- **边做边看（铁律）**：不要攒到最后才交。你在工具内生成或修改了文档，工具检测到文件落盘就会自动在 AI 会话右侧的文档面板打开——所以用户什么时候看到，取决于你什么时候把文件写出来。先落一版能看的（小文档一次写完就是第一版；篇幅大的，把已经写好的前几页先存出来，哪怕只有标题和骨架），然后接着往下做，每改一轮就再落盘一次，不要攒到最后一次写出，也不必停在半路等用户点头（用户的话要到这一轮结束才送得到，想改方向会在下一轮说；用户明确让你先停下确认的除外）；一次写出全部内容才交，在用户那里等于「边做边看」失败。面板正显示别的文档时用 `open_document` 切回这一份，要定位到某一页用 `show_in_viewer`。
- **只是回答问题、不改文件**：不要重新导出或另存。
- 不要引用中间产物（渲染出来的 PNG、临时文件、质检用的图），除非用户要。

要和用户一起看文档的某一处，用面板工具，不要靠文字描述位置：

| 工具 | 用途 |
|---|---|
| `open_document` | 把文档在右侧分屏打开，返回大纲和可用的位置写法 |
| `read_document` | 读某一处的文本，长内容分页 |
| `search_document` | 在文档里搜，返回位置和片段 |
| `show_in_viewer` | 滚动并高亮到指定位置，可以附一句说明 |
| `get_view` | 用户当前在看哪里、选中了什么 |

位置的写法：`page:N`（第 N 页）、`page:N-M`（页范围）。链接也可以带位置：`[看这一页](D:/docs/report.pdf#page:4)`
