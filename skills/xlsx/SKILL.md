---
name: xlsx
metadata:
  author: Z.AI
  version: "1.1"
description: "Use this skill whenever a spreadsheet file is the primary input or output (.xlsx, .xlsm, .csv, .tsv): open, read, edit, or fix an existing file; create a spreadsheet from scratch; analyze data and output an Excel file with charts; convert tabular file formats (CSV/TSV/JSON/PDF-table → XLSX, XLSX → CSV/JSON); clean, merge, pivot, or transform tabular data. Trigger when the user names a spreadsheet file, says 'make a table/report/model', mentions Excel/CSV/数据分析/报表/汇总, asks to convert or export one (e.g. 'csv转excel', 'json转表格', 'export as CSV'), or wants charts inside a spreadsheet. 优先用本工具内置版本（fc-xlsx），它已预置文档运行时与共享脚本。"
license: Proprietary. LICENSE.txt has complete terms
---

# XLSX — Scene-Driven Spreadsheet Workbench

## 运行环境（动手前先查）

先调 AI 工具 `doc_tools_status`：它列出文档运行时（Python、依赖库、Node 库）、qpdf、Pandoc、Poppler、LibreOffice 的就绪状态，以及每一项缺了影响什么。缺了哪项，就在回复里告诉用户，并按来源分两种说法：**文档运行时和 qpdf 随安装包自带，源码形态下可在设置页制作，安装包形态装不了**——缺了说明安装包不完整，请用户重新安装前端控制台；**Pandoc、Poppler、LibreOffice 是可选资源包**——请用户到「设置 → 外部依赖安装」安装（离线资源包或在线安装都行）。**不要自行联网安装**——离线 / 受限网络里这一步会卡住或失败。

启动 AI 会话时，工具已经把运行时的目录放到 PATH 最前面，并注入了下面这些环境变量，直接用：

| 入口或变量 | 用途 |
|---|---|
| `fc-python`（在 PATH 上） | 文档运行时的 Python 入口，依赖库都已装好 |
| `NODE_PATH` | Node 库的位置（三个库随包），`require("docx")`、`require("pptxgenjs")`、`require("pdf-lib")` 直接可用；`node` 可执行文件不随包，用系统 PATH 上的，缺了请用户到「设置 → 外部依赖安装」装 |
| `FC_SKILLS_DIR` | 内置技能的根目录，共享脚本在 `${FC_SKILLS_DIR}/_shared/` |
| `FC_LIBREOFFICE` | 资源包装了 LibreOffice 时才有，是 `soffice.com`（控制台入口；没有它时是 `soffice.exe`）的绝对路径 |

做转换或重算之前先跑一次 `fc-python "${FC_SKILLS_DIR}/_shared/fc_libreoffice.py" check`。启动器先用资源包里的 LibreOffice，再用用户系统里装的；受管版本失败时会报告原因，并用系统版本重试一次。两个都用不了时，保留已完成的文件，把原因告诉用户，请用户到「设置 → 外部依赖安装」装 LibreOffice（可选，装后约 1.6GB）。装好之后继续用启动器，它每次调用都会重新找。启动器的完整约定见 `${FC_SKILLS_DIR}/_shared/LIBREOFFICE-README.md`。

## Environment Setup

不用、也不要自行安装：文档运行时和 qpdf 随工具预置，LibreOffice 等可选资源包装不装由用户决定。想自己核对一遍：

```bash
source "${FC_SKILLS_DIR}/xlsx/env_setup/env_check.sh"
```

它只检查、不安装，并导出 `FONT_DIR`。检查不过时，把缺的项告诉用户，并按来源说清楚：`fc-python` 和它带的库随安装包自带，源码形态下可在设置页制作，安装包形态装不了——缺了说明安装包不完整，请用户重新安装前端控制台；中文字体是 Windows 系统自带的（见下表 `FONT_DIR`），缺了请用户自己补装，不要替用户装；LibreOffice 是可选项，请用户到「设置 → 外部依赖安装」安装。

> **LibreOffice:** 需要重算公式或 Office 格式转换时，一律走启动器。受管版本失败时报告原因，并用可用的系统版本；都没有时告诉用户，由用户决定装不装。装好之后继续走启动器，并完成要求的校验。

| 变量 | 由谁设置 | 含义 |
|---|---|---|
| `${FC_SKILLS_DIR}/xlsx` | 工具（AI 会话启动时注入） | 本技能的根目录（本文件的上一级） |
| `FONT_DIR` | env_check.sh | Windows：`C:\Windows\Fonts`（即 `%WINDIR%\Fonts`），系统自带的中英文字体都在这里 |

> **Local-font-first.** 前端控制台不随包带字体，也不联网下载字体：一律用用户系统里已经装好的字体。
> Windows 自带微软雅黑（`msyh.ttc`）、黑体（`simhei.ttf`）、宋体（`simsun.ttc`）、Times New Roman
> （`times.ttf`）等，都在 `C:\Windows\Fonts`；表格单元格首选微软雅黑（中文）、Calibri / Arial（英文）。
> 不要替用户装字体。
## Pre-Flight: Intent Gate

Before touching any code, confirm the user actually needs a spreadsheet:

- Report / analysis summary (述职, 调研报告) → **fc-docx skill**
- Presentation (汇报, 演示, pitch deck) → **fc-pptx skill**
- Formal print document (合同, 证书, "PDF") → **fc-pdf skill**
- Charts only, no data table needed → a standalone chart image with the preinstalled matplotlib (see "Matplotlib Charts" in `engines/chart-templates.md`); there is no separate charts skill
- User explicitly says a format → respect it

If confirmed xlsx → proceed to Scene Router below.

**Request Decomposition** (do this every time):
- **Explicit needs**: sheets, columns, formulas, metrics the user stated
- **Implicit needs**: business context, downstream use (filter? sort? input?)
- **Multi-part requests**: generate ALL parts — never silently drop a component

**Multi-Intent Detection** — some requests combine multiple scenes:

```
"Create a financial model with charts and export a PDF summary"
 → scenes/finance.md + engines/chart.md + (hand off PDF to the fc-pdf skill)

"Analyze this CSV, build a dashboard, and make it look professional"
 → scenes/analyze.md + engines/chart.md + engines/design.md

"Edit this budget file, add a new quarter column, and create a pivot"
 → scenes/edit.md + quality/pipeline.md (pivot command)

"Convert these 5 CSVs into one xlsx with a summary sheet"
 → scenes/convert.md + scenes/create.md (for summary)
```

When multiple intents detected, load all matching files and execute in logical order: data preparation → analysis → visualization → styling → QA.

---

## File Loading Rules (MANDATORY)

**Always load ALL matched files. No shortcuts, no lazy loading, no "on demand".**

```
User Request
│
├─ 1. Read SKILL.md (this file) — always
├─ 2. Route to scene file(s) via Scene Router below — read COMPLETELY
├─ 3. If scene involves charts → ALSO read engines/chart.md
├─ 4. If scene produces styled output → ALSO read engines/design.md
├─ 5. If scene is analyze → ALSO read scenes/analyze-recipes.md
├─ 6. If scene is edit → ALSO read scenes/edit-patterns.md
├─ 7. If scene is VBA → ALSO read engines/vba-templates.md
└─ 8. QA: always run full pipeline (quality/pipeline.md)
```

**Rule: when in doubt, read the file.** The cost of reading an extra file is a few hundred tokens. The cost of NOT reading it is a broken output that needs to be redone.

**Chart + Design engines are loaded by default** unless the task is purely read-only (inspect/validate with no output file). If you are creating or editing an xlsx, you MUST read `engines/design.md`.

---

## Scene Router

```
User Request
│
├─ Involves an existing file?
│  ├─ Yes → Modify content or structure?
│  │         ├─ Yes ──────────────────── → scenes/edit.md
│  │         └─ No (read/analyze only) ─ → scenes/analyze.md
│  │
│  └─ Format conversion (CSV↔XLSX, JSON, PDF tables)?
│     └─ Yes ────────────────────────── → scenes/convert.md
│
├─ Create from scratch?
│  ├─ Financial / budget / forecast / cost tracking?
│  │  ├─ Complex (DCF / LBO / three-statement linkage (三表联动) / sensitivity / IB model)?
│  │  │  └─ Yes ─────────────────────── → scenes/finance.md
│  │  └─ Simple (budget table (预算表) / expense report (费用报表) / revenue vs cost (收支对比) / project cost (项目成本) / personal finance (个人记账))?
│  │     └─ Yes ─────────────────────── → scenes/finance_lite.md
│  └─ General table / report / template
│     └─ ──────────────────────────── → scenes/create.md
│
├─ Batch processing / large files / protection / validation?
│  └─ Yes ───────────────────────────── → scenes/advanced.md
│
├─ VBA / macros / automation inside Excel?
│  └─ Yes ───────────────────────────── → scenes/vba.md + engines/vba-templates.md
│
├─ Needs charts or data visualization?
│  └─ Yes ───────────── append ────────→ engines/chart.md
│
└─ Needs styling / design system?
   └─ Yes ───────────── append ────────→ engines/design.md
```

**Mixed requests**: load all matching files. Engine files always **append** to a scene.

**Finance detection**:
- **finance.md** (complex): DCF, LBO, P&L, 利润表, 资产负债, valuation, 估值, IRR, 三表联动, sensitivity, scenario
- **finance_lite.md** (simple): 预算, budget, 费用, expense, 收支, 记账, 项目成本, cost tracking, 报销, ROI

**VBA detection**: 宏, macro, VBA, 自动化, automation, .xlsm, 按钮, button, auto-run, 批量处理脚本

---

## Design Principles

### 1. Live Formula Guarantee
Every derived value SHOULD be an Excel formula so the spreadsheet stays dynamic.

**Exception — Programmatic Verification**: When the output file will be verified by Python (not opened in Excel), TOTAL/SUM rows should write **computed values** instead of formulas, because openpyxl cannot evaluate formulas and `data_only=True` returns `None` for newly-written formulas. Optionally add the formula as a cell comment for reference.

### 2. Zero Error Tolerance
Deliverables must have zero formula errors. All divisions wrapped with `IFERROR` or `IF(denom=0,...)`. Absolute references (`$C$42`) for shared denominators.

### 3. Compatibility First
No dynamic array functions (`FILTER`, `UNIQUE`, `XLOOKUP`, `SORT`, `SORTBY`, `XMATCH`, `SEQUENCE`, `LET`, `LAMBDA`, `RANDARRAY`). No implicit array formulas — use `SUMPRODUCT` alternatives.

### 4. Preserve & Match
When editing existing files: study and exactly match format, style, conventions. Existing patterns always override defaults. Text starting with `=` must be prefixed with `'`.

### 5. Language Mirror
Output language (sheet names, headers, labels) matches user's input language.

### 6. Data Consistency Over Instructions
When user instructions conflict with the actual data patterns in the existing file:
- **First priority**: match the existing data pattern (e.g., if existing data uses `0` for empty, don't switch to `-`)
- **Second priority**: follow user instructions literally
- Always flag the conflict to the user

Example: User says "show hyphen for zero" but existing data and answer key use numeric `0` → Use `0` and notify user of the discrepancy.

### 7. Original File Preserved
User-provided input files are read-only by default. Deliverables go to new
files; edit an original in place only when the user explicitly asks.

---

## Toolchain

### Script Path Setup (MANDATORY before any script call)

All CLI tools are referenced by absolute path under `FC_SKILLS_DIR` — the tool's built-in-skills root, already in the environment when an AI session starts (nothing to resolve or assign). For this skill the script is `${FC_SKILLS_DIR}/xlsx/xlsx.py`, directly in the skill root (there is no `scripts/` folder):

```bash
fc-python "${FC_SKILLS_DIR}/xlsx/xlsx.py" inspect data.xlsx --pretty
fc-python "${FC_SKILLS_DIR}/xlsx/xlsx.py" pivot data.xlsx output.xlsx --source Sheet1!A1:F100 --rows Region --values Revenue:sum
fc-python "${FC_SKILLS_DIR}/xlsx/xlsx.py" validate output.xlsx
```

**For Python imports** (when generation code needs to import skill modules):

```python
import sys, os
XLSX_ROOT = os.path.join(os.environ["FC_SKILLS_DIR"], "xlsx")
for sub in [XLSX_ROOT, os.path.join(XLSX_ROOT, "templates")]:
    if sub not in sys.path:
        sys.path.insert(0, sub)
```

**⚠️ NEVER use bare `fc-python xlsx.py ...`** — it only works if cwd happens to be the skill directory. Always use the absolute path.

### Tool Reference

| Tool | Use |
|------|-----|
| **openpyxl** | Formulas, formatting, charts, cell-level control |
| **pandas** | Data analysis, bulk operations, CSV/TSV |
| `load_workbook(read_only=True)` | Large file reads |
| `Workbook(write_only=True)` | Large file writes |
| **templates/base.py** | Design tokens, font resolution, style factories, utilities (single source of truth) |
| **xlsx.py** | QA commands (see `quality/pipeline.md`) |

Workbook metadata: leave `wb.properties.creator` unset unless the user asks for a specific author

> **All code MUST import from `templates/base.py`** for colors, fonts, and style helpers. Never hardcode hex values or font names.

---

## Quality Gate

Every deliverable must pass the full integrity pipeline before delivery.

→ **Load `quality/pipeline.md` for the role-based integrity workflow.**

Quick reference:
```
Blueprint → Build & Self-check (per-sheet) → Inspect → Pivot (if needed) → Release
```

### LibreOffice execution

Use the [unified launcher](${FC_SKILLS_DIR}/_shared/LIBREOFFICE-README.md) for all LibreOffice steps. Its lookup order is the managed installation, then any system version (including older and development builds). Report its version and why the managed program was not used. A managed execution failure retries once on the system program after cleanup; cancellation never retries.
If neither program is usable, keep existing files and report the reason, and ask the user to install LibreOffice from 设置 → 外部依赖安装 (an optional resource pack, about 1.6GB). Never install it yourself. Do not skip required validation.
After the user installs it, follow [setup guidance](env_setup/libreoffice-unmanaged.md), then retry the unified launcher. Always use the launcher after installation; it rechecks for a managed program on every call.

## Capability Matrix

| Capability | Supported | Scene/Engine |
|-----------|-----------|-------------|
| Create from scratch | ✅ | scenes/create |
| Edit existing file | ✅ | scenes/edit |
| Data analysis & EDA | ✅ | scenes/analyze |
| Format conversion | ✅ | scenes/convert |
| Financial models (DCF/LBO/P&L) | ✅ | scenes/finance |
| Simple budgets & expenses | ✅ | scenes/finance_lite |
| VBA macros & automation | ✅ | scenes/vba + engines/vba-templates |
| Batch processing | ✅ | scenes/advanced |
| Embedded charts | ✅ | engines/chart |
| Smart chart recommendation | ✅ | engines/chart |
| Design system & styling | ✅ | engines/design |
| PivotTable creation | ✅ | quality/pipeline (pivot cmd) |
| Formula validation | ✅ | quality/pipeline |
| Structural validation | ✅ | quality/pipeline |
| Data provenance tracking | ✅ | scenes/analyze |
| Large file handling | ✅ | scenes/advanced |
| Data protection & locking | ✅ | scenes/advanced |

## 在回复里引用文件

聊天里的文档路径是可以点的——Markdown 链接、行内代码里的路径、裸路径都行，用户点一下就在 AI 会话右侧的文档分屏里打开。

- **生成了或改了文件**：每个最终文件在回复里给一次**绝对路径**，例如 `已生成 D:\docs\launch-plan.docx`，再概括主要改动。用户的源文件没有改动时，也照样给出它的路径。不要另附一份重复的文件名或路径清单。
- **边做边看（铁律）**：不要攒到最后才交。你在工具内生成或修改了文档，工具检测到文件落盘就会自动在 AI 会话右侧的文档面板打开——所以用户什么时候看到，取决于你什么时候把文件写出来。先落一版能看的（小文档一次写完就是第一版；篇幅大的，把已经写好的前几张工作表先存出来，哪怕只有标题和骨架），然后接着往下做，每改一轮就再落盘一次，不要攒到最后一次写出，也不必停在半路等用户点头（用户的话要到这一轮结束才送得到，想改方向会在下一轮说；用户明确让你先停下确认的除外）；一次写出全部内容才交，在用户那里等于「边做边看」失败。面板正显示别的文档时用 `open_document` 切回这一份，要定位到某处用 `show_in_viewer`。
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

位置的写法：`Sheet`（整张表）、`Sheet!A1`（单元格）、`Sheet!A1:B2`（范围）；表名带空格或特殊字符时加单引号，如 `'Q3 data'!A1`。链接也可以带位置：`[看这个单元格](D:/docs/book.xlsx#Sheet1!C27)`（表名或范围里带空格、引号等字符时，请用行内代码或链接，不要用裸路径）
