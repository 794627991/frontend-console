# 批 01 · 小工具：程序员计算器（bit-calc）React 迁移 — 遗留问题与终审记录

## 遗留问题（待用户决策）

| 编号 | 等级 | 内容 | 归属 | 说明 |
|---|---|---|---|---|
| L1 | 存量守卫红 | `tests/test_function_length.py` 报 `web/js/core/util.js::_hgFadeSb` 210 行（基线 205） | 范围外共享文件（a775 已提交改动引入） | 本批未改 `web/js/core/util.js`（`git diff HEAD` 为空），按「共享文件先报再改」未在本批修复；需用户决定是否把 `_hgFadeSb` 中 a775 新增的 `canX/canY` 判断拆成独立小函数并收紧基线（a776 或另行处理） |
| L2 | P3（建议） | 真实浏览器观感未实测：点击位格、物理键盘（含修饰键回车）、中文输入法组合实况（WebView2 的 `nativeEvent.isComposing` 时序）、ResizeObserver 量宽与 64 位窄容器位格换行降到 2/1 组、拖入文件高亮、面板观感 | 用户验收 | 代码层面已按静态/Node 级行为测试覆盖（96 条本批用例），需真机确认 |

## 终审测试记录（仅 1 轮全量）

- **全量 node 测试**（`node tools/js-tooling/run.mjs test`）：1747 pass / 0 fail（`tests/js/*.test.mjs` 全部；含批 01 的 96 条与并行批 04 的测试）。
- **全量 pytest**（`python -m pytest tests -q -p no:cacheprovider --ignore=tests/test_regression_isolated.py --deselect tests/test_function_length.py::test_no_function_grows_past_the_limit`）：3936 passed / 8 skipped / 1 failed（`test_js_tooling.py::test_dep_graph_snapshot_matches_disk`——并行批 04 改动后快照过期；按工具 `python tools/js_dep_graph.py` 刷新后该条单独复跑通过）；另 `test_function_length` 的 `_hgFadeSb` 存量 1 条失败（见 L1）。
- **定点守卫**：`tests/test_function_length.py`（除 L1 存量外全过）、`test_lifecycle_guards.py`、`test_comment_hygiene.py`、`test_web_build.py`、`test_module_exports.py`、`test_css_balance.py` 全过；`run.mjs analyze` PASS（168 模块）；`build.mjs --check` 一致。
- **隔离套件**（`tests/test_regression_isolated.py`）：由用户发起或收口时跑（按《测试用例总结》口径）；本批改动涉及 `tools/bit-calc.js` 的 M04b 变异（往转译产物末尾追加 window 写）——审计已读码确认追加语句可执行且 `buildBitCalcTab` 顶层函数声明存在，仍命中；等待补充结果。

## 归档清单

- 需求与实现记录：`docs/react迁移/批01_小工具_bitcalc_需求与实现记录.md`
- 自测记录：`docs/react迁移/批01_小工具_bitcalc_自测记录.md`
- 审计报告（3 轮）：`docs/审计/审计报告_批01_bitcalc_React迁移_2026-12-15.md`
- 规划：`docs/计划_全线接入React迁移规划_2026-12-15.md`
- 遗留问题：本文件
