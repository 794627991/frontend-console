# 批 01 · 小工具：程序员计算器（bit-calc）React 迁移 — 自测记录

> 范围：只测本批改动（`web/js/tools/bitcalc-pure.js`、`bitcalc-ctl.js`、`bit-calc-hash.js`、`bit-calc.jsx` 及转译产物 `bit-calc.js`、`web/js/init.js` 注释）与受影响的守卫/快照；未跑全量。

## 用例 ↔ 实现对应表

| 用例（文件） | 对应实现 | 断言要点 |
|---|---|---|
| `tests/js/bit-calc-radix.test.mjs`（12 条） | `bitcalc-pure.js` 的 `<bit-calc-int>` 段（`_bcEvalExpr`/`_bcParseNum`） | 主进制贯穿输入（HEX 88=0x88）、DEC 模式 A–F 报错、前缀优先、优先级、位宽截断、除零、操作数框进制 |
| `tests/js/bit-calc-hex.test.mjs`（37 条） | `bitcalc-pure.js` 的 `<bit-calc-hex>`/`<bit-calc-float>` 段 + `bitcalc-ctl.js` 的 `createBitCalc` 控制器真跑 + `bit-calc.jsx` 的 `addTabDisposed` 卸载钩子 | 规范写法、HEX 寄存器语义（并入/写满拒收/占位/退格/±/CE/粘贴/输入法/失焦）、回车提交（HEX/DEC）、IME 组合（原生 `isComposing` 与 React `nativeEvent.isComposing` 两种形态）、DEC 模式浮点转寄存器、键盘/点按同源、接线守卫（提示语单一来源、`_bcToReg` 三处出口、无原生 rAF、`hexInsert` 走运算符分支、退回 `rafSlot`、导出表面）、提示语例子可敲出 |
| `tests/js/bit-calc-react.test.mjs`（25 条，本批新增） | ① 控制器纯函数 5 条（`applyOp/parseRadixInput/fmtValue+swapBytes/histAddItem+histMerge/tsConvert+tsReverse+relTime`）；② 控制器行为 7 条（值操作、整值框、运算条入口、历史写入与 POST、启动拉取历史、sheet 切换与回填、表达式框同步）；③ 组件 SSR 4 条（初始态、64/8 位位格、DEC 模式键盘 28 键与 sheet、哈希面板结果与拖入高亮）；④ `groupsPerRow` 1 条 + 哈希纯函数 1 条（`fmtSize/HASH_NAMES/dragHandlers`）；⑤ `buildBitCalcTab` 装配 1 条（骨架、单例、`conn.hashFile`、`conn._bcRoot`、切换/关闭回调、空状态移除）；⑥ 组件事件接线 3 条（哈希面板拖放/打开/复制；主界面位格/位宽/Swap/Clear/Enter/点按键盘/模式/运算条/失焦；sheet 切换/回填/清空/时间戳 Enter）；⑦ 位格测量 ref 落点 1 条、`groupsPerRow` 实测几何 1 条、DEC 合帧销毁信号 1 条 | 逐条一一对应（见文件内 test 名） |
| `tests/js/guard-gaps.test.mjs`（22 条） | `bit-calc-hash.js` 的 `createHashPanel`（`guard(signal)` 过期保护 6 条 + 面板控制器接线 1 条 + 变异对照） | 连拖两个文件、连拖的失败晚到、关标签后回来不动界面、打开文件/复制/拖入高亮 |
| `tests/test_lifecycle_guards.py`（全过） | 删 `NATIVE_RAF_LEFT` 的 `js/tools/bit-calc.js: 1` | 本批迁移后无原生 rAF |
| `tests/test_function_length.py`（除存量 1 条外全过） | `createBitCalc` 拆为 `makeCtx/wireValueOps/wireExpr/wireInteract/wireTap/wireHist`；基线删 `bit-calc.js` 的 `buildBitCalcTab: 906` | 所有新函数 ≤ 200 行 |
| `tests/test_web_build.py`（13 条） | `bit-calc.jsx` → `bit-calc.js` 转译一致 | `--check` 一致 |
| 守卫 `test_module_exports.py` / `test_css_balance.py` / `test_comment_hygiene.py` | 新模块导出不上 window、无顶层 await；CSS 花括号平衡；注释无来历坐标 | 全过（与上面两条合跑 70 通过 1 存量失败） |
| 工具链：`run.mjs analyze` / `regress --check` / `guards --check` / `lint` | 模块图、回归受控入口、恒真 import 守卫、ESLint | PASS（168 模块，可达 168；0 errors）；本批文件 0 warning |
| 快照：`tools/js_script_manifest.py`、`tools/js_dep_graph.py`、`check_graph.py --check` | `tests/js/modules.txt`、`tests/js/dep-graph.json`（含并行批 04 条目） | PASS |

## 轮次记录

### 第 1 轮（实现收尾后首跑）

- 跑：`node --test tests/js/bit-calc-hex.test.mjs tests/js/bit-calc-radix.test.mjs tests/js/guard-gaps.test.mjs`、`pytest tests/test_function_length.py`。
- 发现：
  1. `createBitCalc` 341 行超 200 硬上限（`test_function_length` 红）。
  2. `bit-calc.jsx` 的 `useSyncExternalStore(ctl.subscribe, ctl.get)` 缺第三个参数（server 快照），SSR 渲染直接抛「getServerSnapshot 缺失」。
  3. `bitcalc-ctl.js` 拆分时残留 `el` 未定义、`onHistPick` 的 `!el` 引用错误。
- 修复：
  1. 拆成 `makeCtx`（上下文/订阅/emit/表达式框同步）、`wireValueOps`、`wireExpr`、`wireInteract`、`wireTap`、`wireHist`，`createBitCalc` 只组装；行为与导出表面不变。拆分后把 `bit-calc-hex.test.mjs` 守卫里的 `state.kpMode/state.bits` 正则同步成 `st().kpMode/st().bits`。
  2. `useSyncExternalStore(ctl.subscribe, ctl.get, ctl.get)`（两处：`HashPanel` 与 `BitCalcApp`），重转译。
  3. 修正残留 `el`→`exprEl`。
- 结果：bit-calc-hex 35、bit-calc-radix 12、guard-gaps 22 全过；`test_function_length` 仅剩 `web/js/core/util.js::_hgFadeSb` 210 行（基线 205）一条存量差异（非本批改动）。

### 第 2 轮（补新自测）

- 新增 `tests/js/bit-calc-react.test.mjs`（首版 19 条），登记进 `tests/test_js_tooling.py` 的 `NODE_TEST_FILES`。
- 发现（测试自身，非实现）：时间戳负秒期望值写错（实际按 32 位补码）、HEX 回填后规范写法是满宽 `0x00000010+0x00000001`、DEC 键盘有效键 28 个、React style 输出无空格、`conn.tab.onclick` 属性名、单例切换计数。
- 修复：期望值照实现校正。
- 结果：19/19 过。

### 第 3 轮（守卫与工具链收口）

- 跑：`pytest tests/test_lifecycle_guards.py tests/test_css_balance.py tests/test_comment_hygiene.py tests/test_web_build.py tests/test_module_exports.py`（74 条全过）；`run.mjs analyze/regress --check/guards --check/lint`；`js_script_manifest.py`、`js_dep_graph.py`、`check_graph.py --check`。
- 发现：ESLint 1 条 warning：`wireHist` 解构的 `syncExprFromValue` 未用。
- 修复：删掉该解构；lint 本批文件 0 warning。
- 结果：绿（`test_function_length` 的 `_hgFadeSb` 存量除外）。

### 第 4 轮（审计第 1 轮 FAIL 后的修复与补测）

审计第 1 轮（白盒对抗）判 FAIL：P0 0 / P1 3 / P2 3 / P3 5（报告见 `docs/审计/`）。修复与补测：

- **P1-1 回车提交丢失**：`onKeydown` 补 `if (e.key === 'Enter') { e.preventDefault(); doEval(); return; }`；`bit-calc-hex.test.mjs` 加 HEX/DEC 两模式回车用例、`bit-calc-react.test.mjs` 事件接线用例经组件 Enter 提交。
- **P1-2 IME 保护失效**（React 合成事件无顶层 `isComposing`）：`onKeydown/onInput` 改走 `composing(e)`（`e.isComposing || e.nativeEvent.isComposing`）；补 React 合成事件形态用例（顶层无标志置 `nativeEvent.isComposing`），守卫正则同步。
- **P1-3 位格测量 ref 挂在 `display:contents` 上**：`gridRef` 改传到 `Bits` 的 `.bc-bits` 根元素，删掉 `display:contents` 包裹层；`groupsPerRow(avail, geo)` 支持实测几何，`measureGeo(grid)` 从 computed style 读 padding/组宽/行 gap；补「ref 落在 .bc-bits 上」与实测几何用例。
- **P2-1 DEC 合帧无销毁信号**：`createBitCalc({ signal })` → `rafSlot(liveEval, signal)`；`buildBitCalcTab` 里 `sig = tabSignal(conn)` 同时交给控制器与哈希面板；补「作废后那一帧不跑」用例。
- **P2-2 组件事件路径零测试**：新增 `loadTree()`（jsx-runtime 与 hooks 最小桩 + 展开函数组件）断言 `{...dh}` 拖放与按钮/值点击、位格点击、位宽选择、Swap/Clear、表达式框 Enter/失焦、点按键盘、模式切换、运算条、sheet 切换/回填/清空、时间戳 Enter。
- **P2-3 自测记录条数与分类不实**：本文件按实测改写（radix 12、hex 37、react 25、guard-gaps 22）。
- **P3**：测试标题「30 键」改「28 键」；删死代码与未还原的 rAF 桩（`makeCalc` 用 `test.after` 还原）；修 `bit-calc-hash.js` docstring、`bitcalc-ctl.js` 空注释/死字段 `hasResult`/docstring 导出名；删 `conn.bits/value` 影子字段与时间戳 Enter 空操作；`groupsPerRow` 几何常量注释注明对应 base.css 规则并支持实测覆盖。
- 结果：本批 4 个测试文件 96/96 过（37+25+12+22）；`test_web_build --check` 一致；定点守卫 70 通过、1 存量失败（`_hgFadeSb`）。

## 未覆盖点与后续

- `web/js/core/util.js::_hgFadeSb` 210 行 / 基线 205：该文件是本批范围外、已提交（a775）的共享文件；`git diff HEAD -- web/js/core/util.js` 为空，行数变化非本会话所为。不在本批修复（共享文件先报再改），待用户决定。
- 真实浏览器观感（点击位格、物理键盘、中文输入法组合、拖入文件、64 位窄容器位格换行降到 2/1 组）未在真机操作：由终审阶段/用户验收确认。

### 第 5 轮（审计第 2 轮复审 PASS 后的新发现修复）

- 复审新发现 P2-1（hex 测试 rAF 桩多次 `makeCalc` 还原顺序失效）、P2-2（组件事件接线仍漏 `onInput` 等）、P3-1~P3-4：
  - rAF 桩改文件级 `test.after` 一次还原；删 `posts` 改断言回车提交的 POST；删重复 `restore` 键。
  - 组件事件接线补表达式框 `onInput`、`=` 按钮、整值框 `onInput/onBlur`、`data-bc-ts-now`/`data-bc-ts-dt`；`useState` 桩记录 setter 实参。
  - `guard-gaps` 删 `REAL_FETCH`、`hashRig` 去 `t`；IME 用例删 `synthetic` 装饰键。
  - `groupsPerRow` 逐字段兜底（不完整 geo 不再 NaN 落 1 组），补用例。
- 结果：本批 4 个测试文件 96/96 过；`build.mjs --check` 一致；`analyze` PASS；`comment_hygiene/web_build/module_exports` 45 条过；lint 本批文件 0 warning。

### 第 6 轮（审计第 3 轮复审的 P3 清理）

- rAF 桩还原改 `hadRaf ? 赋值 : delete`；整值框 `onBlur` 断言补表达式框同步的可观察副作用；`guard-gaps` 注释与 `async ()` 回调清理；hex 测试删死字段 `h`。
- 结果：本批 4 个测试文件 96/96 过。
