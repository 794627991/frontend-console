# 第 1 轮 · G 路：横切（纪律、基线、守卫）

> **关于原文**：本路子代理回执的原文没有保留下来（主会话上下文压缩时丢失）。下面是主会话收执时
> 逐条回代码核实后的条目、等级与整改结果。编号沿用回执的；分级按 `docs/规范/审计规范.md`。

- **计数**：P0 0 / P1 0 / P2 0 / **P3 3**
- **处置**：三条都改掉。

## 发现与整改

| 条目 | 等级 | 发现（核实后） | 证据 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| G-P3-1 `AGENTS.md` 精简时删掉了半句规则 | P3 | 出册那一条的行尾「——同一个连接只通知一次」被当作解释性短语删了。它是规则：自己先调过 `runTabDisposed(conn)` 的连接，出册时不得再通知一遍 | 【已证实】 | 补回行尾（行内追加，行数不变，189 行） | —（纪律文件）；验收口径 `wc -l AGENTS.md` 不超过 200 |
| G-P3-2 产物标记写了两处，没有守卫钉住相等 | P3 | `tools/js-tooling/fn-length.mjs` 的 `BUILD_MARK` 与 `tools/web-build/build.mjs` 的 `MARK` 是手写的同一串：转译那边改了、扫描这边没跟上，转译产物就被当成手写源来量（同一个函数计两遍，量的还是剥了注释的那一份） | 【已证实】 | —（只补测试） | `tests/test_function_length.py` 新增 `test_the_build_mark_the_scanner_skips_is_the_one_the_builder_writes`：两处逐字相等；提取不到就报；空串也报（空的 `startsWith` 永远为真） |
| G-P3-3 《实现说明》的名单计数过期 | P3 | 第 13 章还写「八处……两个守卫」，附件类型表纳进来之后名单是十处 | 【已证实】 | 改成「十处……三个守卫各自都报过才算数」——**这一步改错了**：我是照着变异用例说明文字里的「①～⑩」和守卫数组的个数抄的，没有逐项核对变异清单。第 2 轮复审指出清单里没有第 ⑨ 处（给「全功能编辑」按钮的名单），它的守卫也不在被变异的守卫里；已改为给变异用例补上第 ⑨ 处（两边各一条）、把它的守卫加进去，《实现说明》那句同步写准（见 `round-2-F-附件卡片文档.md` 的 R2-F-1） | `tests/test_doc_anchor.py` 的 `test_list_guards_catch_a_name_missing_from_any_single_list`（第 2 轮补） |

## 核实手段

- `tests/test_function_length.py`、`test_comment_hygiene.py`、`test_lifecycle_guards.py`、`test_state_guards.py`
  四个文件 **46 过**（本批整改动了 `webbridge.py` 的 `_buffered`、`tftp-ctl.js` 的 `toggleTftp`、`loads-tip.js`、`cardrefs.js`，
  没有新的超线函数）。
- `node tools/web-build/build.mjs --check`：28 个 `.jsx` 产物与源一致（本批没有改 `.jsx`）。
- `node tools/js-tooling/run.mjs analyze`：PASS（187 模块）。
