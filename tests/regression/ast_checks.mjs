// AST 级静态检查——薄转发（全盘模块化阶段 3.4）。
//
// 原来这里自带一套 espree + eslint-scope 扫描（挂载名 / classic 顶层声明 / 全词
// 启发式白名单），L0 的 M05 靠它。现在同一件事由 tools/js-tooling/analyze-modules.mjs
// 做（与 ESLint 共用同一份外部全局名单，L0 M05 与守卫 tests/test_module_exports.py
// 都消费它的 JSON），本文件只留一个**手工排查用的命令行入口**：
//
//   node tests/regression/ast_checks.mjs            # 精简的问题清单，有问题退出 1
//   node tests/regression/ast_checks.mjs --json     # 分析器的完整输出
import { fileURLToPath } from 'url';

const analyzer = new URL('../../tools/js-tooling/analyze-modules.mjs', import.meta.url);
const { default: r } = await import(analyzer.href);

if (process.argv.includes('--json')) {
  process.stdout.write(JSON.stringify(r) + '\n');
} else {
  const problems = Object.entries(r.problems || {});
  if (!problems.length) {
    console.log(`模块图体检 PASS：${r.files} 个模块（入口 ${r.entry.join(', ')}；可达 ${r.reachable}）；`
      + `域间环 ${r.domainCycles.length}；文件级环 ${r.fileCycles.length}`);
    if ((r.externalUnused || []).length) console.log('外部名单里没被引用的条目：' + r.externalUnused.join(' '));
  } else {
    let n = 0;
    for (const [kind, items] of problems) {
      n += items.length;
      console.log(`${kind}（${items.length}）：`);
      for (const it of items.slice(0, 12)) console.log('  ' + JSON.stringify(it));
      if (items.length > 12) console.log(`  … 还有 ${items.length - 12} 条`);
    }
    console.log(`结论: FAIL（${n} 处）`);
    process.exit(1);
  }
}
