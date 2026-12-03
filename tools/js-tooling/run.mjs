#!/usr/bin/env node
// JS 工具链统一入口（a647：从项目根迁到 tools/js-tooling/）
//
// 为什么要有这个包装：ESLint 的配置查找从 **cwd** 往上找，而配置里写的
// 匹配路径是相对项目根的（web/js/**）。在 tools/js-tooling/ 里直接跑
// eslint 会找不到配置或匹配不到文件。这里统一 cd 到项目根再执行，让
// 「在哪儿调用都一样」。
//
// 用法（任意目录）：
//   node tools/js-tooling/run.mjs lint
//   node tools/js-tooling/run.mjs lint:baseline
//   node tools/js-tooling/run.mjs test
//   node tools/js-tooling/run.mjs analyze [--json]    前端模块图体检（守卫与依赖图工具共用它）
//   node tools/js-tooling/run.mjs regress [--check]   生成回归受控入口 web/js/regress.js
//   node tools/js-tooling/run.mjs shell               壳桥两侧对照（preload fcShell ↔ core/shell.js）
//   node tools/js-tooling/run.mjs guards [--all|--check|--json]  恒真 import 守卫检测（--check 阻断）
import { spawn } from 'node:child_process';
import fs from 'node:fs';   // 顶层导入：test 任务也要用（原先只在 lint:baseline 分支里块级导入，test 必报 fs is not defined）
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..', '..');
const eslint = path.join(HERE, 'node_modules', 'eslint', 'bin', 'eslint.js');
// 配置在 tools/js-tooling/ 里，但 cwd 必须是项目根（配置的 files 匹配
// 路径相对项目根）。ESLint 只从 cwd 向上找配置，所以显式 --config 指定。
const config = path.join(HERE, 'eslint.config.mjs');

function run(cmd, args, opts = {}) {
  return new Promise((resolve) => {
    const p = spawn(cmd, args, { cwd: ROOT, stdio: 'inherit', shell: false, ...opts });
    p.on('close', (code) => resolve(code ?? 1));
    p.on('error', (e) => { console.error(e.message); resolve(1); });
  });
}

const task = process.argv[2] || 'lint';

if (task === 'lint') {
  const code = await run(process.execPath, [eslint, '--config', config, 'web/js'], {});
  process.exit(code);
} else if (task === 'lint:baseline') {
  const outPath = path.join(ROOT, 'tests', 'js', 'eslint-raw.json');
  const p = spawn(process.execPath, [eslint, '--config', config, 'web/js', '-f', 'json'],
                  { cwd: ROOT, stdio: ['ignore', 'pipe', 'inherit'] });
  const chunks = [];
  p.stdout.on('data', (c) => chunks.push(c));
  p.on('close', () => {
    fs.writeFileSync(outPath, Buffer.concat(chunks));
    console.log('基线快照 →', path.relative(ROOT, outPath));
  });
} else if (task === 'test') {
  // 2026-12-01 对抗审计 P2：原来硬编码只跑 1 个文件——新加的 11 个永远不跑。
  // 跑磁盘上全部 *.test.mjs（与 tests/test_js_tooling.py 的名单互相兜底）。
  const dir = path.join(ROOT, 'tests', 'js');
  const files = fs.readdirSync(dir).filter((n) => n.endsWith('.test.mjs')).sort()
    .map((n) => path.relative(ROOT, path.join(dir, n)));
  const code = await run(process.execPath, ['--test', ...files], {});
  process.exit(code);
} else if (task === 'analyze') {
  // 前端模块图体检（全盘模块化阶段 3.4）。守卫（tests/test_module_exports.py、
  // L0）与依赖图工具经 --json 消费同一份输出，不在各处各写一套解析
  const { default: r } = await import('./analyze-modules.mjs');
  if (process.argv.includes('--json')) {
    process.stdout.write(JSON.stringify(r));
  } else {
    console.log(`模块 ${r.files} 个（入口 ${r.entry.join(', ')}；可达 ${r.reachable}）；域间环 ${r.domainCycles.length}；文件级环 ${r.fileCycles.length} 个`);
    for (const [k, v] of Object.entries(r.problems)) console.log(`  ${k}：${v.length}`), v.slice(0, 6).forEach((x) => console.log('     ' + JSON.stringify(x)));
    if (r.externalUnused && r.externalUnused.length) console.log('  外部名单里没被引用的条目（死条目，不拦）：' + r.externalUnused.join(' '));
    console.log('结论:', r.ok ? 'PASS' : 'FAIL');
  }
  process.exit(r.ok ? 0 : 1);
} else if (task === 'regress') {
  // 生成回归受控入口 web/js/regress.js（--check：只比对，守卫用）
  await import('./gen-regress.mjs');
} else if (task === 'shell') {
  // 壳桥两侧对照：electron/preload.js 的 fcShell ↔ web/js/core/shell.js
  const { fileURLToPath } = await import('node:url');
  const code = await run(process.execPath, [path.join(HERE, 'shell-bridge.mjs')], {});
  process.exit(code);
} else if (task === 'guards') {
  // 恒真的 import 守卫（classic 时代的加载顺序防御，ESM 下恒真）。--check 阻断回潮
  const code = await run(process.execPath, [path.join(HERE, 'dead-guards.mjs'), ...process.argv.slice(3)], {});
  process.exit(code);
} else {
  console.error('未知任务：' + task + '（可用：lint / lint:baseline / test / analyze / regress / shell / guards）');
  process.exit(2);
}
