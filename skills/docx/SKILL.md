---
name: docx
metadata:
  author: Z.AI
  version: "1.1"
description: "Complete DOCX creation, editing, and analysis: tracked changes (revisions), comments, formatting, and text extraction. Word format conversion: .doc → .docx, DOCX → PDF, DOCX → images (PNG/JPG) for visual review, DOCX → Markdown/plain text. Use for creating new documents, modifying content, handling revisions, adding comments, other Word document tasks, or when the user asks to convert, export, or render a Word document (e.g. 'Word转PDF', 'doc转docx', '导出PDF或图片', '写一份Word', '生成Word文档', '写报告、合同、简历、论文、公文、试卷', '修改或排版这份文档', '调整格式、页边距、字体', '加批注', '留痕修订', '提取Word里的文字'). 优先用本工具内置版本（fc-docx），它已预置文档运行时与共享脚本。"
license: Proprietary. LICENSE.txt has complete terms
---

# DOCX Creation, Editing, and Analysis

## 运行环境（动手前先查）

先调 AI 工具 `doc_tools_status`：它列出文档运行时（Python、依赖库、Node 库）、qpdf、Pandoc、Poppler、LibreOffice 的就绪状态，以及每一项缺了影响什么。缺哪项，就在回复里告诉用户；怎么补分三类：

- **Pandoc、Poppler、LibreOffice**：可选资源包。请用户到「设置 → 外部依赖安装」安装（离线资源包或在线安装都行）。
- **Node 运行时**（PATH 上的 `node`，docx-js 全靠它）：不随安装包。`node` 找不到时请用户到「设置 → 外部依赖安装」安装 Node.js。
- **文档运行时（`fc-python`、依赖库、Node 库）与 qpdf**：随安装包提供（源码形态下也能在「设置 → 外部依赖安装」里制作）。安装包形态下缺了说明安装包不完整——如实告诉用户，请用户重新安装前端控制台。

**不要自行联网安装**——离线 / 受限网络里这一步会卡住或失败；除 Node 运行时外，这些依赖都随安装包或资源包预置。

启动 AI 会话时，工具已经把运行时的目录放到 PATH 最前面，并注入了下面这些环境变量，直接用：

| 入口或变量 | 用途 |
|---|---|
| `fc-python`（在 PATH 上） | 文档运行时的 Python 入口，依赖库都已装好 |
| `NODE_PATH` | Node 库的位置，`require("docx")`、`require("pptxgenjs")`、`require("pdf-lib")` 直接可用 |
| `FC_SKILLS_DIR` | 内置技能的根目录，共享脚本在 `${FC_SKILLS_DIR}/_shared/` |
| `FC_LIBREOFFICE` | 资源包装了 LibreOffice 时才有，是 `soffice.com`（控制台入口）的绝对路径；那个文件不存在时才是 `soffice.exe` |

做转换或重算之前先跑一次 `fc-python "${FC_SKILLS_DIR}/_shared/fc_libreoffice.py" check`。启动器先用资源包里的 LibreOffice，再用用户系统里装的；受管版本失败时会报告原因，并用系统版本重试一次。两个都用不了时，保留已完成的文件，把原因告诉用户，请用户到「设置 → 外部依赖安装」装 LibreOffice（可选，装后约 1.6GB）。装好之后继续用启动器，它每次调用都会重新找。启动器的完整约定见 `${FC_SKILLS_DIR}/_shared/LIBREOFFICE-README.md`。

## Quick Setup

不需要安装——依赖随工具预置。想自己核对一遍，跑检测脚本（只检查、不安装）：

```bash
source "${FC_SKILLS_DIR}/docx/env_setup/env_check.sh"    # 检测依赖，只检查、不安装
```

> **Local-font-first.** This tool bundles no fonts and never downloads any: use the Windows system fonts
> in `%WINDIR%\Fonts` (Microsoft YaHei `msyh.ttc`, SimHei `simhei.ttf`, SimSun `simsun.ttc`, Times New Roman
> `times.ttf`). List that directory before relying on a less common one; do not download or install fonts yourself.

## Overview

A .docx file is a ZIP archive containing XML files. This skill provides tools for creating, editing, reading, and reviewing Word documents.

### Original File Preserved

User-provided input files are read-only by default. Deliverables go to new files
(`<stem>_updated.docx` next to the input); edit an original in place only when the user explicitly
asks — and then copy it to `<stem>_backup.docx` next to it (never the system temp dir) first. See
`routes/edit.md` for the full workflow.

## Quick Route — Read This First

**Step 1**: Determine task type → load the corresponding route file
**Step 2**: Determine business scene → load the corresponding scene file (if applicable)
**Step 3**: Load `references/design-system.md` for cover recipes, palettes, and chart colors
**Step 4**: Load `references/common-rules.md` for shared layout, font, and quality rules
**Step 5**: Execute per route instructions
**Step 6**: Run the post-generation checklist

⚠️ **MANDATORY — Cover Recipe Enforcement (Step 3):**
When creating a document that needs a cover page, you MUST use one of the 7 validated cover recipes (R1–R7) from `design-system.md`. **Free-form cover code is FORBIDDEN.** The recipe provides the wrapper table, background, layout structure, border settings, and spacing — do not reinvent any of these.

Workflow: (1) Call `selectCoverRecipe(docType, industry)` to get recipe + palette → (2) Use the corresponding `buildCoverRX()` function code from `design-system.md` → (3) Pass your `config` (title, subtitle, metaLines, etc.) into the recipe builder. If you skip this and write cover code from scratch, the cover WILL have compatibility issues (blank pages in MS Office, missing borders, overflow, etc.).

### Script Path Setup (MANDATORY before any script call)

All CLI tools live in `${FC_SKILLS_DIR}/docx/scripts/` — `FC_SKILLS_DIR` is the tool's built-in-skills root, already in the environment when an AI session starts (nothing to resolve or assign):

```bash
fc-python "${FC_SKILLS_DIR}/docx/scripts/postcheck.py" output.docx
fc-python "${FC_SKILLS_DIR}/docx/scripts/add_toc_placeholders.py" output.docx --auto
```

**For Python imports** (when generation code needs to import skill modules):

```python
import os, sys
sys.path.insert(0, os.path.join(os.environ["FC_SKILLS_DIR"], "docx"))   # makes `scripts` importable
from scripts.document import Document
```

Launch scripts through `fc-python` with the absolute `${FC_SKILLS_DIR}/docx/scripts/` prefix so the command works from any working directory.

### Task Router

| User Intent | Route | Files to Load |
|-------------|-------|---------------|
| Create/write/generate (no attachment) | **Create** | `routes/create.md` + `references/docx-js-core.md` |
| Edit/modify/revise (has attachment) | **Edit** | `routes/edit.md` + `references/ooxml.md` |
| Format/layout/font/margin | **Format** | `routes/format.md` |
| Comment/annotate/review | **Comment** | `routes/comment.md` |
| Read/analyze/extract | **Read** | `routes/read.md` |

### Scene Router (Optional — load after route)

| User Keywords | Scene | File |
|---------------|-------|------|
| thesis, academic, research, paper, dissertation, abstract, journal | Academic | `scenes/academic.md` |
| report, analysis, experiment, testing, survey, review, summary, proposal, feasibility, competitor, industry, operations | Report | `scenes/report.md` |
| contract, agreement, terms, transfer, NDA, confidential, framework, cooperation, service terms, user agreement, procurement | Contract | `scenes/contract.md` |
| resume, CV, job application | Resume | `scenes/resume.md` |
| exam, test, quiz, paper (exam context), lesson plan | Exam | `scenes/exam.md` |
| official document, notice, letter, reply, minutes, red header, government, issuance | Official | `scenes/official-doc.md` |
| broadcast script, product copy, livestream, speech, presentation script, video script | Copywriting | `scenes/copywriting.md` |
| plan, proposal (if not report context) | Report | `scenes/report.md` |
| policy, regulation, standard, management rules | Official | `scenes/official-doc.md` |

**If no scene matches**, use default design rules from `references/design-system.md` and `references/common-rules.md`.

## Formatting Standards (Always Apply)

→ See `references/common-rules.md` for full font profiles, spacing, indent, and layout rules.

**Key rules (quick reference):**
- **Line spacing**: 1.3x (`line: 312`) — MANDATORY. Exceptions: resume 1.15x, official doc 28pt fixed, copywriting `400`, contract 1.5x
- **CJK body**: Justified + 2-char indent (`firstLine: 480` SimSun / `420` YaHei)
- **Tables**: `margins` set, `ShadingType.CLEAR`, `tableHeader: true`, `cantSplit: true`, title `keepNext: true`
- **Images**: `type` parameter required, preserve aspect ratio (real pixel size comes from the `<name>.png.json` sidecar written by `save_chart()` — `image-size` is not preinstalled), PageBreak inside Paragraph
- **Full-page Table row**: `rule: "exact"` with 1200 twips safety margin

## Unit Quick Reference

| Unit | Value |
|------|-------|
| 1 cm | 567 twips |
| 1 inch | 1440 twips |
| 1 pt | 20 half-points |
| A4 | 11906 × 16838 twips |

For Chinese font size table and common margins, see `references/common-rules.md`.

## Post-Generation — Two-Layer Verification

### Layer 1: Manual Checklist (self-check during generation)

#### Basic Format
- [ ] Line spacing is 1.3x (`line: 312`) or scene-specific override
- [ ] CJK body has 2-char indent (`firstLine: 480` or `420`)
- [ ] Tables have margins set
- [ ] Images preserve aspect ratio (read the real pixel size from the Pillow-written JSON sidecar, never `image-size`) — NEVER hardcode both width and height
- [ ] PageBreak inside Paragraph
- [ ] ShadingType uses CLEAR
- [ ] Each numbered list uses unique `reference`
- [ ] **⚠️ CRITICAL — Quotation marks in JS strings properly escaped.** Chinese curly quotes (`""` `''`) MUST use Unicode escapes (`\u201c` `\u201d` `\u2018` `\u2019`); straight quotes (`"` `'`) use `\"` `\'` or alternate delimiters. **This is the #1 most common code generation bug.** Chinese text frequently contains `""` for emphasis or proper nouns (e.g., "双11", "前低后高", "618") — every occurrence MUST be escaped. Failure to escape produces JS syntax errors that silently break document generation.
- [ ] ImageRun includes `type` parameter
- [ ] Header/footer present (unless scene says otherwise)

#### Heading Styles
- [ ] All body chapter headings use `heading: HeadingLevel.HEADING_X` (never simulate with bold + large font)
- [ ] Cover title may skip Heading style (not in TOC), but body headings MUST use Heading style

#### Page Break & Blank Page Prevention
- [ ] Cover/content in separate sections
- [ ] Three rules to prevent blank pages:
  - ① When using section(NEXT_PAGE), previous section must NOT end with PageBreak (double break = blank page)
  - ② PageBreak paragraph SHOULD contain visible text — **exception**: section-ending empty para + PageBreak is allowed (normal section separator, e.g., after cover page)
  - ③ No more than 3 consecutive empty paragraphs
- [ ] Full-page Table row height uses `rule: "exact"` (never `"atLeast"` for tall tables)
- [ ] No unwanted blank pages (check each section ending)

#### TOC
→ See `references/toc.md` for the complete TOC reference and checklist.
- [ ] If TOC title exists → `TableOfContents` element must be present
- [ ] **⚠️ MANDATORY PageBreak after TableOfContents** — a Paragraph containing PageBreak MUST immediately follow the `TableOfContents` element; without it, TOC and body content will render on the same page. This is the #1 TOC formatting failure — never omit it
- [ ] `add_toc_placeholders.py --auto` runs after generation; exit code = 0
- [ ] **TOC MUST be in its own section** — body section sets `page: { pageNumbers: { start: 1, formatType: NumberFormat.DECIMAL } }` so page numbers start from the first body page, not from the TOC pages
- [ ] **Page number API nesting** — `pageNumbers` MUST be inside `page: {}`, NOT at properties top level (see toc.md § Page Number API)
- [ ] **3-section page numbering** — Cover (no page#) → Front matter (Roman i,ii,iii, start=1) → Body (Arabic 1,2,3, start=1)
- [ ] **Post-process footers** — Roman section footer instrText must contain `PAGE \* ROMAN \* MERGEFORMAT`; Arabic section `PAGE \* arabic \* MERGEFORMAT` (WPS ignores pgNumType fmt). **⚠️ NEVER use `\* decimal` in instrText** — `decimal` is a docx-js API enum value (`NumberFormat.DECIMAL`), NOT a valid Word field format switch; using it causes page numbers to render as "1decimal", "2decimal". The correct Word field switch for Arabic numerals is `\* arabic`.
- [ ] **Remove empty pgNumType** — Post-process to strip `<w:pgNumType/>` from cover section (docx-js emits empty element that confuses WPS)
- [ ] **⚠️ TOC Refresh Hint MANDATORY** — between `TableOfContents` element and the PageBreak, MUST add an italic gray note paragraph telling users to right-click TOC → "Update Field" to refresh page numbers (see toc.md § TOC Refresh Hint)

#### Table Cross-Page
- [ ] Header rows: `tableHeader: true`
- [ ] All rows: `cantSplit: true`
- [ ] Title paragraph: `keepNext: true`

#### Cover
- [ ] **Cover MUST use a validated recipe (R1–R7)** from `design-system.md` — free-form cover code is forbidden
- [ ] Cover recipe matches document type (per `selectCoverRecipe()` in `design-system.md`)
- [ ] Cover uses the 16838 outer wrapper table with `allNoBorders` (all recipes provide this)
- [ ] Cover title uses `calcTitleLayout()` — never hardcoded font size above 40pt
- [ ] Cover spacing uses `calcCoverSpacing()` — never hardcoded large spacing values
- [ ] Cover content does not overflow (total height ≤ 15638 twips, Table uses `rule: "exact"`)
- [ ] Every TextRun on dark/colored background has explicit `color` set (Rule 9 — never rely on default black)
- [ ] Cover section has no trailing PageBreak or empty paragraphs
- [ ] Title lines split at semantic boundaries (no mid-word breaks, no single-char orphan lines)
- [ ] No text-character decorative lines (`───`, `━━━`) — use paragraph borders only

#### Output Files
- [ ] The user's original input file is untouched at its original path (unless the user explicitly asked for in-place editing); any backup you created stays next to it — these are NOT temp/retry artifacts
- [ ] Deliverable is a new file (`<stem>_updated.docx`), not the input path overwritten
- [ ] Working directories from unpack/pack are cleaned up; only expected deliverables remain

### Layer 2: Automated Post-Check Script

```bash
fc-python "${FC_SKILLS_DIR}/docx/scripts/postcheck.py" output.docx
```

Automatically checks 14 business rules: blank pages, **cover overflow (font size/spacing/trailing content)**, line spacing consistency, table margins, table cross-page control (cantSplit/tblHeader), image overflow, image aspect ratio distortion, font fallback, CJK indent, heading hierarchy, ShadingType misuse, TOC quality, document cleanliness (placeholder text/Markdown/HTML residuals), report content quality (abstract presence/heading specificity/vague conclusion detection).

⚠️ **After generating any document, MUST run postcheck.py and fix all ❌ errors.**

## Math Formulas

Formula input uses **LaTeX syntax**, internally converted to docx-js Math objects.

- **Basic formulas** (fractions, sub/superscript, roots, summation) → docx-js Math components
- **Complex formulas** (3+ nesting, matrices, piecewise functions) → matplotlib PNG fallback

See `references/math-formulas.md`.

## Charts

Default: **matplotlib template library** generates PNG for embedding.

6 ready-to-use templates: bar, line, pie, box, radar, heatmap.
Colors auto-derived from document palette.accent for style consistency.
Default palette: Morandi low-saturation (see design-system.md).

See `references/chart-templates.md`.

## Dependencies

不用自己装。开工前用 AI 工具 `doc_tools_status` 确认；缺了怎么补见上面「运行环境」一节：可选资源包请用户到「设置 → 外部依赖安装」装，文档运行时与 qpdf 随安装包自带、源码形态下可在设置页制作，安装包形态装不了（缺失说明安装包不完整，请用户重新安装前端控制台）。

| 依赖 | 怎么来的 | 用途 |
|---|---|---|
| docx（Node 库） | 文档运行时，`NODE_PATH` 已注入 | 生成 .docx |
| Node.js 运行时（`node`） | 不随安装包，用系统 PATH 上的；没有就请用户到「设置 → 外部依赖安装」装 | 运行 docx-js 生成脚本 |
| python-docx、defusedxml | 文档运行时 | 批注等简单操作、安全解析 XML |
| LibreOffice | 离线资源包，或在线安装（可选） | 转 PDF、旧格式 .doc 的转换、重算 |
| Pandoc | 离线资源包，或在线安装（可选） | 提取 Word 的文本 |
| Poppler（pdftoppm） | 离线资源包，或在线安装（可选） | `pdftoppm` 这条命令行路线；没装时用预置的 PyMuPDF 转图片，见下 |

### Poppler 和 Pandoc

`pandoc` 和 `pdftoppm` 保持原名。用到而没装时，告诉用户缺的是哪一项、影响什么。不要自己装。

- **Pandoc 没装**：Word 文本提取的 Pandoc 路线不可用（面板的 `read_document` 不受影响）。请用户到「设置 → 外部依赖安装」安装。
- **Poppler 没装**：只是 `pdftoppm` / pdf2image 这条路线不可用，不装也行——把 PDF 页渲染成图片用预置的 PyMuPDF 就可以：

  ```bash
  fc-python -c "import sys, pymupdf; d = pymupdf.open(sys.argv[1]); [p.get_pixmap(dpi=200).save('%s-%d.png' % (sys.argv[2], i)) for i, p in enumerate(d, 1)]" input.pdf page
  # -> page-1.png, page-2.png, ...  (same names as `pdftoppm -png -r 200 input.pdf page`)
  ```

  路线文档里的 `pdftoppm …` 换成这一条即可。要目检的是 Word 文档时，先用启动器把它转成 PDF（见 `routes/read.md`）。

## 在回复里引用文件

聊天里的文档路径是可以点的——Markdown 链接、行内代码里的路径、裸路径都行，用户点一下就在 AI 会话右侧的文档分屏里打开。

- **生成了或改了文件**：每个最终文件在回复里给一次**绝对路径**，例如 `已生成 D:\docs\launch-plan.docx`，再概括主要改动。用户的源文件没有改动时，也照样给出它的路径。不要另附一份重复的文件名或路径清单。
- **边做边看（铁律）**：不要攒到最后才交。你在工具内生成或修改了文档，工具检测到文件落盘就会自动在 AI 会话右侧的文档面板打开——所以用户什么时候看到，取决于你什么时候把文件写出来。先落一版能看的（小文档一次写完就是第一版；篇幅大的，把已经写好的前几节先存出来，哪怕只有标题和骨架），然后接着往下做，每改一轮就再落盘一次，不要攒到最后一次写出，也不必停在半路等用户点头（用户的话要到这一轮结束才送得到，想改方向会在下一轮说；用户明确让你先停下确认的除外）；一次写出全部内容才交，在用户那里等于「边做边看」失败。面板正显示别的文档时用 `open_document` 切回这一份，要定位到某处用 `show_in_viewer`。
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

位置的写法：`p:N`（第 N 段）、`p:N-M`（一段范围）、`t:N`（第 N 个表格）、`t:N/rRcC`（表格里的单元格）。链接也可以带位置：`[看这一段](D:/docs/plan.docx#p:12)`
