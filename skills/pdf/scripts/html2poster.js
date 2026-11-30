#!/usr/bin/env node
/**
 * html2poster.js — Single-page poster/long-image HTML → PDF converter
 *
 * Purpose: Convert a fixed-width, dynamic-height HTML poster into a single-page
 * vector PDF with zero margins. This script is PURPOSE-BUILT for posters and
 * infographics — it does NOT handle multi-page documents, A4 pagination, or
 * document-style margins. For those, use html2pdf-next.js.
 *
 * Usage:
 *   node html2poster.js poster.html
 *   node html2poster.js poster.html --output out.pdf
 *   node html2poster.js poster.html --width 720px
 *   node html2poster.js poster.html --width 720px --max-height 8000
 *
 * What it does (in order):
 *   1. Load HTML in the tool's built-in web engine
 *   2. Force overflow:hidden on .poster/.page containers (clip decorative overflow)
 *   3. Inject @page { margin: 0 } (override any existing margin)
 *   4. Ensure html/body have margin:0, padding:0, matching background
 *   5. Measure .poster scrollHeight (actual content height)
 *   6. Generate single-page PDF with exact dimensions
 *
 * What it does NOT do:
 *   - No pagination / page breaks
 *   - No A4 fallback
 *   - No margin injection (always zero)
 *   - No cover adaptation
 *   - No pdf-lib post-processing
 *   - No continuous-canvas detection
 *   - No vertical overflow expansion (posters WANT overflow:hidden)
 *
 * 渲染引擎（用户决策 D14）：不随包带独立的浏览器，复用 Electron 壳的。页面
 * 对象来自 _shared/fc-page.js，每个方法是一次到后端的往返（设计 6.7）。
 */

const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');

// ── 页面对象 ──

// 优先按工具注入的 FC_SKILLS_DIR 找；没有就是仓库源目录形态
// （skills/<技能>/scripts/ → skills/_shared）
function loadLaunchPage() {
  const shared = process.env.FC_SKILLS_DIR
    ? path.join(process.env.FC_SKILLS_DIR, '_shared')
    : path.resolve(__dirname, '..', '..', '_shared');
  const { launchPage } = require(path.join(shared, 'fc-page.js'));
  return launchPage;
}

// ── CLI parsing ──

// --width 的单位换算（2026-11-30 自审 P3：原来 parseInt 只认 px，写 210mm 会被当成 210px
// 的视口去量版式，导出时壳却按 210mm 算纸宽，两头对不上）。认 px / pt / in / cm / mm，
// 统一换算成 96dpi 的像素；不带单位按 px。换算不了的直接报错，不再悄悄退回 720。
const UNIT_TO_PX = { px: 1, pt: 96 / 72, in: 96, cm: 96 / 2.54, mm: 96 / 25.4 };

function widthToPx(width) {
  const m = /^\s*(\d+(?:\.\d+)?)\s*(px|pt|in|cm|mm)?\s*$/i.exec(String(width == null ? '' : width));
  if (!m || !(parseFloat(m[1]) > 0)) {
    throw new Error(`--width 的值不合法：${width}。只能写数字加 px / pt / in / cm / mm（例如 720px、210mm、8.5in）`);
  }
  return Math.round(parseFloat(m[1]) * UNIT_TO_PX[(m[2] || 'px').toLowerCase()]);
}

function parseArgs(argv) {
  const tokens = argv.slice(2);
  let input = null, output = null, width = '720px', maxHeight = 16000;

  for (let i = 0; i < tokens.length; i++) {
    const t = tokens[i];
    if (t === '--output' || t === '-o') output = tokens[++i];
    else if (t === '--width') width = tokens[++i];
    else if (t === '--max-height') maxHeight = parseInt(tokens[++i], 10);
    else if (t === '--help' || t === '-h') {
      console.log(`
Usage: node html2poster.js <input.html> [options]

Options:
  --output, -o    Output PDF path (default: input with .pdf extension)
  --width         Poster width: number + px / pt / in / cm / mm (default: 720px)
  --max-height    Maximum allowed height in px (default: 16000, safety limit)
  -h, --help      Show this help
`);
      process.exit(0);
    }
    else if (!input) input = t;
    else if (!output) output = t;
  }

  if (!input) {
    console.error('Error: No input HTML file specified.');
    process.exit(1);
  }

  if (!output) {
    output = input.replace(/\.html?$/i, '.pdf');
    if (output === input) output = input + '.pdf';
  }

  return { input, output, width, maxHeight };
}

// ── Main ──

async function main() {
  const { input, output, width, maxHeight } = parseArgs(process.argv);
  const absIn = path.resolve(input);
  const absOut = path.resolve(output);

  if (!fs.existsSync(absIn)) {
    console.error(`Error: File not found: ${absIn}`);
    process.exit(1);
  }

  console.log(`\n🖼  html2poster — Single-page poster PDF generator`);
  console.log(`   Input:  ${absIn}`);
  console.log(`   Output: ${absOut}`);
  console.log(`   Width:  ${width}`);

  // 用宽视口，内容才不会意外折行（同原渲染器的做法）。视口和导出的纸宽都按换算后的像素，
  // 两头才一致（mm / in 等单位在 widthToPx 里换算）
  let widthPx;
  try {
    widthPx = widthToPx(width);
  } catch (e) {
    console.error(`Error: ${e.message}`);
    process.exit(1);
  }
  const launchPage = loadLaunchPage();
  const page = await launchPage({ viewport: { width: widthPx, height: 1200 } });

  try {
    // 必须是规范的 file URL：'file://' + 'D:\a.html' 在 Windows 上不合法
    await page.goto(pathToFileURL(absIn).href, { waitUntil: 'networkidle' });
    console.log(`\n   ✓ HTML loaded`);

    // ── Step 1: Force overflow:hidden on page containers ──
    // Decorative elements with negative offsets or width>100% inflate scrollWidth,
    // causing the print engine to shrink content to fit. overflow:hidden clips them.
    const overflowFixed = await page.evaluate(() => {
      const selectors = ['.poster', '.page', '#poster', '#page'];
      let fixed = 0;
      for (const sel of selectors) {
        const el = document.querySelector(sel);
        if (!el) continue;
        const computed = getComputedStyle(el);
        if (computed.overflow !== 'hidden') {
          el.style.overflow = 'hidden';
          fixed++;
        }
      }
      return fixed;
    });
    if (overflowFixed > 0) {
      console.log(`   ✓ Added overflow:hidden to ${overflowFixed} container(s)`);
    }

    // ── Step 2: Inject @page { margin: 0 } — override any existing @page rule ──
    await page.evaluate(() => {
      const s = document.createElement('style');
      // Use !important-equivalent: place at end so it wins cascade
      s.textContent = `@page { margin: 0 !important; size: auto; }`;
      document.head.appendChild(s);
    });

    // ── Step 3: Ensure html/body have zero margin/padding ──
    const bgSync = await page.evaluate(() => {
      const html = document.documentElement;
      const body = document.body;
      html.style.margin = '0';
      html.style.padding = '0';
      body.style.margin = '0';
      body.style.padding = '0';

      // Sync body background with poster background to avoid color gaps
      const poster = document.querySelector('.poster') || document.querySelector('.page');
      if (poster) {
        const posterBg = getComputedStyle(poster).backgroundColor;
        if (posterBg && posterBg !== 'rgba(0, 0, 0, 0)' && posterBg !== 'transparent') {
          body.style.backgroundColor = posterBg;
          html.style.backgroundColor = posterBg;
          return posterBg;
        }
      }
      return null;
    });
    if (bgSync) {
      console.log(`   ✓ Synced body background: ${bgSync}`);
    }

    // ── Step 4: Measure actual content height ──
    const measurement = await page.evaluate(() => {
      const poster = document.querySelector('.poster') || document.querySelector('.page') || document.body;
      return {
        scrollHeight: poster.scrollHeight,
        scrollWidth: poster.scrollWidth,
        offsetWidth: poster.offsetWidth,
        selector: poster.className ? '.' + poster.className.split(' ')[0] : poster.tagName,
      };
    });

    console.log(`   ✓ Measured: ${measurement.selector} = ${measurement.scrollWidth}×${measurement.scrollHeight}px`);

    if (measurement.scrollWidth > widthPx + 2) {
      console.log(`   ⚠ WARNING: scrollWidth (${measurement.scrollWidth}px) > width (${widthPx}px)`);
      console.log(`     Decorative elements may still overflow. Check for position:absolute elements with negative offsets.`);
    }

    let contentHeight = measurement.scrollHeight;
    if (contentHeight > maxHeight) {
      console.log(`   ⚠ Content height ${contentHeight}px exceeds max ${maxHeight}px, clamping.`);
      contentHeight = maxHeight;
    }
    if (contentHeight < 100) {
      console.log(`   ⚠ Content height ${contentHeight}px seems too small, using 960px fallback.`);
      contentHeight = 960;
    }

    // ── Step 5: Generate PDF ──
    console.log(`\n   📄 Generating PDF: ${widthPx} × ${contentHeight}px`);
    await page.pdf({
      path: absOut,
      width: widthPx + 'px',
      height: contentHeight + 'px',
      printBackground: true,
      margin: { top: '0', right: '0', bottom: '0', left: '0' },
    });

    console.log(`\n   ✅ Done: ${absOut}`);
    console.log(`      Size: ${(fs.statSync(absOut).size / 1024).toFixed(1)} KB`);

  } finally {
    await page.close();
  }
}

main().catch(err => {
  console.error(`\n✗ Fatal: ${err.message}`);
  process.exit(1);
});

