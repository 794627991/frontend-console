# Font System

本工具不随包带字体，也不联网下载字体。默认一律用用户系统里已经装好的字体：Windows 在 `%WINDIR%\Fonts`（列出这个目录看有什么）。网络字体（Google Fonts 等）只在用户明确要求、且机器能联网时才用。

## Font Stacks (by pipeline)

### Creative Pipeline (HTML)

By default `design_engine.py compile` and `pdf.py convert.blueprint` emit a **local font stack** and reference no web font, so the HTML renders offline:

```css
--font-sans: 'Segoe UI', 'Microsoft YaHei', 'SimHei', 'PingFang SC', 'Hiragino Sans GB', 'Noto Sans SC', 'Helvetica Neue', Arial, 'Apple Color Emoji', 'Segoe UI Emoji', 'Noto Color Emoji', sans-serif;
--font-serif: 'Playfair Display', Georgia, 'Times New Roman', 'Songti SC', 'SimSun', 'Noto Serif SC', 'Cormorant Garamond', 'Apple Color Emoji', 'Segoe UI Emoji', serif;
--font-mono: 'SF Mono', 'Cascadia Mono', 'Consolas', 'Menlo', 'Courier New', 'Apple Color Emoji', 'Segoe UI Emoji', monospace;
```

The first family that is installed wins; a name the machine lacks is skipped. Hand-written HTML (bypass scenarios) should use the same names and must end with a generic family — `poster_validate.py check-html` reports a missing generic fallback as the `FONT_NO_FALLBACK` error.

| Variable | What it resolves to on Windows | Usage |
|----------|-------|-------|
| `--font-sans` | Segoe UI for Latin, Microsoft YaHei for CJK | Body text, UI elements, stats |
| `--font-serif` | Georgia / Times New Roman for Latin, SimSun for CJK | Hero text, editorial headlines |
| `--font-mono` | Consolas | Floating meta, timestamps, codes |

#### Optional: web fonts (`--web-fonts`)

Only when the user explicitly asks for web fonts and the machine is online. The engine then loads the upstream families from Google Fonts — a render-blocking request that times out on an intranet:

```html
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;900&family=Noto+Sans+SC:wght@300;400;500;700;900&family=Playfair+Display:ital,wght@0,400;0,700;0,900;1,400&display=swap" rel="stylesheet">
```

and switches the stacks to `Inter, Noto Sans SC, Helvetica Neue, …` (`--font-sans`), `Playfair Display, Noto Serif SC, Cormorant Garamond, …` (`--font-serif`) and `SF Mono, Consolas, …` (`--font-mono`).

#### Variable Font (for Tension Typesetting)

When `tension_score` is used on `Glass_Canvas`, the engine maps it to a font weight of 300–900 and writes it as both `font-weight` and `font-variation-settings: 'wght'`. With a variable font — Inter Variable, loaded from Google Fonts when `--web-fonts` is set and tension is active, or one installed locally — the weight changes continuously; with the default local stack the browser snaps each value to the nearest installed weight.

### Report Pipeline (ReportLab)

ReportLab can only use fonts that have been registered. Do not hardcode font file paths and do not fall back to the non-embedded CID fonts (`STSong-Light` and the like): call the skill's `register_builtin_fonts()`, which registers the OS fonts by name — on Windows from `%WINDIR%\Fonts`:

```python
import os, sys
sys.path.insert(0, os.path.join(os.environ["FC_SKILLS_DIR"], "pdf", "scripts"))
from pdf import register_builtin_fonts
register_builtin_fonts()
# Registered name   → file on Windows      Usage
#   Microsoft YaHei → msyh.ttc              Chinese headings
#   SimHei          → simhei.ttf            Chinese body text
#   SarasaMonoSC    → consola.ttf           Chinese code blocks (monospace)
#   Times New Roman → times.ttf             English text, numbers, tables (+ -Bold / -Italic / -BoldItalic)
#   Calibri         → calibri.ttf           English alternative (+ -Bold)
#   DejaVuSans      → a monospace face      formulas, symbols, code
```

Then use these names, e.g. `fontName="Microsoft YaHei"` (headings), `"SimHei"` (body), `"Times New Roman"` (English). The full table and `install_font_fallback()` for mixed Chinese-English text are in `briefs/report.md` § Font Setup.

> **⚠️ ReportLab CANNOT render emoji.** If content has emoji, route to Creative pipeline.

## Emoji Font Fallback

The Creative pipeline font stacks end with the platform emoji font, so colour emoji render natively in the tool's built-in web engine — no download and no extra configuration:
- **Windows**: `Segoe UI Emoji`
- **macOS**: `Apple Color Emoji`
- **Linux**: `Noto Color Emoji` (only if it is already installed on that system — this tool does not install fonts)

## CJK Font Weight Guide

System fonts come in fixed weights — on Windows Microsoft YaHei has Regular (400) and Bold (700) only (its Light face is a separate family, `Microsoft YaHei Light`), Segoe UI spans 300–900 — so the browser snaps whatever you request to the nearest available weight:

| Requested | Microsoft YaHei renders as | Segoe UI renders as | Usage |
|-------------|------------------|-------------------|-------|
| 300 | Regular | Light | Subtitles, captions, meta text |
| 400 | Regular | Regular | Body text |
| 500 / 600 | Bold | Semibold | Medium emphasis |
| 700 | Bold | Bold | Headlines, emphasis |
| 900 | Bold | Black | Hero text, stat numbers |

> **Tip**: Keep to 400 (body) and 700 (emphasis) — those exist in every Windows CJK face. Lighter or heavier values only make a visible difference with a variable font (see `--web-fonts` above).

## Font Size Scale

Recommended type scale (base: 16px body):

| Role | Size | Weight | Line-Height |
|------|------|--------|-------------|
| Page Ghost Number | 240px | 900 | 1.0 |
| Hero (large) | clamp(48px, 10vw, 110px) | 900 | 0.88 |
| Hero (serif thin) | clamp(48px, 10vw, 110px) | 100 | 0.88 |
| Stat Number | clamp(32px, 5vw, 56px) | 900 | 0.9 |
| Section Title | 24px | 800 | 1.2 |
| Subsection | 20px | 700 | 1.3 |
| Body | 16px | 400 | 1.6–1.7 |
| Caption | 14px | 400 | 1.5 |
| Floating Meta | 10px | 400 (mono) | 1.4 |
| Stat Label | 11px | 400 | 1.2 |
