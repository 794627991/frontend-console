# 批 01 · 小工具：程序员计算器（bit-calc）React 迁移 — 需求与实现记录

## 需求

- 用户令（2026-12-15）：「我们要全线接入react，其中harness部分有人在做，我们来做其他部分，分模块去搞。」
  「可以，按照你的来，一个一个做」——按 `docs/计划_全线接入React迁移规划_2026-12-15.md` 第 1 批。
- 目标：`web/js/tools/bit-calc.js`（程序员计算器）与 `web/js/tools/bit-calc-hash.js`（文件哈希面板）的渲染层改用 React；
  行为、样式、快捷键、导出表面不变；不碰 `web/js/harness/`；共享文件（`init.js`/`main.js`/`core/`/`web/style/`）不改（本批不需要改）。

## 调研（实现前）

- 入口：`init.js:13,96` 导入并绑定 `buildBitCalcTab` 到 `#btnBitCalc`；`main.js:65` 一 import 就 `addTabDisposed` 登记清理钩子。
- 单例：`buildBitCalcTab` 查 `connections` 里 `meta.kind==='bitcalc'` 已开就 `switchTab`。
- tab 骨架：手建 `.tab`（`ICO16.calc`、标签「程序员计算器」、✕ → `tabClose`）、`.term-area` wrap，`_initTabDrag`、`termArea.appendChild`，`connections[portId]=conn`。
- 内容（全部在 `wrap.innerHTML` 模板 + 闭包事件）：
  1. 工具栏：位宽 select（8/16/32/64）、Swap、Clear、信息行。
  2. 位格：按字节 8 组分色、MSB 在左、64 位按容器宽度 4/2/1 组每行（ResizeObserver `conn._bcRo`）。
  3. 四进制框 HEX/DEC/OCT/BIN（输入解析、失焦格式化）。
  4. 运算条：op2 输入 + AND/OR/XOR/NOT/<< >> + 移位位数框。
  5. 表达式框（`<bc-hex-base>` + `<bc-hex-wire>` 标记段）：HEX 寄存器语义、点按键盘 HEX/DEC 两模式、实时求值 rAF 合并、失焦规范化。
  6. 点按键盘（KEYPADS/KP_SPAN/HEX_KEY/KP_TOK）。
  7. 时间戳/历史双 sheet：时间戳换算、反向 datetime-local；历史 `/api/theme` 读写（GET 启动拉取、POST 保存，合并去重上限 50）。
  8. 文件哈希面板 `bit-calc-hash.js`：`buildHashPanel(wrap, signal)` 返回 `hashFile(path)`（挂 `conn.hashFile` 供 editor.js 拖放分发），
     `/api/hash_file` 请求、过期保护 `guard(signal)`、`pywebview.api.pick_any`、点值复制、拖入高亮。
- 现有测试：`bit-calc-hex.test.mjs`（从真实源码切 `<bit-calc-hex>/<bit-calc-float>/<bc-hex-base>/<bc-hex-wire>` 段放进 vm 跑）、
  `bit-calc-radix.test.mjs`（切 `<bit-calc-int>`）、`guard-gaps.test.mjs` 文件哈希 6 条 + 变异对照 1 条、`test_lifecycle_guards.py`
  里 `js/tools/bit-calc.js` 的原生 rAF 存量 1 处（迁走后应删）、`function_length_baseline.json` 里 `buildBitCalcTab: 906`
  （迁走后超线函数没了，基线要收紧）、`test_regression_isolated.py` 里 M04b 变异往 `tools/bit-calc.js` 末尾追加 window 写。
- React 基建（已有）：`vendor/react`（19）、importmap、`tools/web-build/build.mjs`（`.jsx`→同名 `.js`，产物入库，`--check` 守卫
  `tests/test_web_build.py`）、托管样板 `harness/flow/convhost.js` / `harness/composer/host.js`（`createRoot`、根随宿主拆）。

## 实现阶段记录

### 阶段 1：抽出纯逻辑 `web/js/tools/bitcalc-pure.js`

- 需求：求值器与 HEX 输入文本规则从组件文件里搬出来，测试与组件共用同一份。
- 做了什么：把旧 `bit-calc.js` 的 `<bit-calc-int>`、`<bit-calc-hex>`、`<bit-calc-float>` 三段（原样，含标记）搬进新文件，
  末尾 ES module 导出 13 个函数（`_bcEvalExpr/_bcParseNum/_bcParseRadix/_bcZeroW/_bcHexTok/_bcHexNorm/_bcHexIsPlain/
  _bcHexInsert/_bcHexPush/_bcHexBack/_bcHexFlip/_bcToReg/_bcEvalExprF`）。
- 怎么做的：保留标记段，单测切源码的 `cut(SRC, tag)` 改为读 `bitcalc-pure.js` 即可；不改任何算法。
- 改动文件：新增 `web/js/tools/bitcalc-pure.js`。
- 状态：完成（仅做 `node` 导入语法检查）。

### 阶段 2：控制器与 React 组件

- 需求：把 `buildBitCalcTab` 里 900 行的闭包 DOM 装配拆成「状态与行为（纯 JS）」+「React 组件」两层，行为逐条与旧实现一致。
- 做了什么：
  - 新增 `web/js/tools/bitcalc-ctl.js`：`createBitCalc()` 控制器（`value/bits/kpMode/res/resErr/hist/sheet` 状态 + `subscribe/get`，
    `keydown/input/blur/tap/setMode/doEval/setBits/toggleBit/swap/clear/runOp/onRadixInput/onHistPick/clearHist/loadHist`）；
    纯函数 `applyOp`、`swapBytes`、`parseRadixInput`、`histAddItem`、`histMerge`、`tsConvert`、`tsReverse`、`fmtValue`；
    常量 `EXPR_PH/KEYPADS/KP_SPAN/KP_TOK/HEX_KEY`。`rafSlot` 来自 `core/raf.js`（原 `requestAnimationFrame` 退役）。
    表达式框的规则（`pushHexDigit/feedHexDigit/hexInsert/hexAfterInput/liveEval/syncExprFromValue`）逐条从旧实现搬过来，
    只是把 `conn.value`/`render()` 改成 `emit({value})` + `syncExprFromValue()`。
  - 重写 `web/js/tools/bit-calc-hash.js`：`createHashPanel(signal, opt)` 控制器（`guard(signal)` 过期保护保留、状态
    `file/rows/drag`）+ `dragHandlers(ctl)`；`HASH_NAMES`/`fmtSize` 导出。
  - 新增 `web/js/tools/bit-calc.jsx`（源）→ 转译产物 `bit-calc.js`：`BitCalcApp`（工具栏 / `Bits` 位格 / `RadixInputs` 四进制框 /
    运算条 / 表达式框 / `Keypad` 点按键盘 / `SideBox` 时间戳历史双 sheet / `HashPanel`），位格每行组数用 `ResizeObserver` +
    本地 state（组件卸载自动断开）；`buildBitCalcTab` 保留 tab 骨架与 `connections` 登记、`conn.hashFile = hashCtl.hashFile`，
    内容用 `createRoot(wrap)` 挂 `BitCalcApp`；关 tab 时 `addTabDisposed` 里卸载 `conn._bcRoot`。
  - `init.js:13` 注释标「转译产物（源 bit-calc.jsx）」。旧手写 `bit-calc.js` 删除后由转译重新生成。
- 怎么做的：`bit-calc.jsx` 的 DOM 结构与类名/data-* 逐项照旧模板（`data-bc-*`、`bc-*` 类名不变，base.css 无需改）；
  点按键盘按键映射、错误文案、历史保存/合并、时间戳换算与旧实现同一份算法。
- 改动文件：新增 `web/js/tools/bitcalc-pure.js`、`web/js/tools/bitcalc-ctl.js`、`web/js/tools/bit-calc.jsx`；
  重写 `web/js/tools/bit-calc-hash.js`、`web/js/tools/bit-calc.js`（转译产物）；改 `web/js/init.js`（1 行注释）。
- 状态：完成（`node tools/web-build/build.mjs` 通过）。

### 阶段 3：同步旧测试的源码切分与守卫基线

- 需求：旧单测从 `web/js/tools/bit-calc.js` 按标记段切源码、`guard-gaps` 用 `buildHashPanel(wrap, signal)`；迁移后这些都变了。
- 做了什么：
  - `tests/js/bit-calc-hex.test.mjs`：`PURE` 改读 `web/js/tools/bitcalc-pure.js`；`WIRE`（`<bc-hex-base>`/`<bc-hex-wire>`）等自测阶段改成对
    `bitcalc-ctl.js` 的控制器真跑（见自测记录）。
  - `tests/js/bit-calc-radix.test.mjs`：改读 `bitcalc-pure.js`。
  - `tests/js/guard-gaps.test.mjs`：文件哈希用例改调 `createHashPanel`（见自测记录）。
  - `tests/test_lifecycle_guards.py`：`NATIVE_RAF_LEFT` 删 `"js/tools/bit-calc.js": 1`（旧文件已没有原生 rAF）。
  - `tests/function_length_baseline.json`：`web/js/tools/bit-calc.js` 的 `buildBitCalcTab: 906` 整条删除（函数已拆没）。
  - `tests/test_regression_isolated.py`：M04b 变异往 `tools/bit-calc.js` 末尾追加 window 写（转译产物可追加，仍有效）。
- 改动文件：见上（与阶段 4 自测一起落盘）。

### 阶段 4：自测阶段（记录见《批01_小工具_bitcalc_自测记录.md》）

- 需求：对改动范围统一自测，用例与实现一一对应，最多 3 轮修复。
- 做了什么：
  - 把 `bitcalc-ctl.js` 的 `createBitCalc`（341 行）拆为 `makeCtx / wireValueOps / wireExpr / wireInteract / wireTap / wireHist`，`createBitCalc` 只组装（21 行），行为与导出表面不变；
  - `bit-calc.jsx` 两处 `useSyncExternalStore` 补第三个参数（server 快照），重转译；
  - 新增 `tests/js/bit-calc-react.test.mjs`（19 条：控制器纯函数/行为、组件 SSR 结构、`buildBitCalcTab` 装配），登记 `tests/test_js_tooling.py` 的 `NODE_TEST_FILES`；
  - 刷新 `tests/js/modules.txt`、`tests/js/dep-graph.json`。
- 怎么做的：见自测记录的三轮表。
- 改动文件：`web/js/tools/bitcalc-ctl.js`、`web/js/tools/bit-calc.jsx`、`web/js/tools/bit-calc.js`（转译）、`tests/js/bit-calc-react.test.mjs`（新增）、`tests/js/bit-calc-hex.test.mjs`、`tests/test_js_tooling.py`、`tests/js/modules.txt`、`tests/js/dep-graph.json`。
- 状态：完成（自测 88 条 + 定点守卫全过；`web/js/core/util.js::_hgFadeSb` 210/205 为范围外存量）。
