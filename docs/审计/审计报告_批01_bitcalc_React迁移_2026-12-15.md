# 审计报告：批 01「全线接入 React」程序员计算器（bit-calc）

- **git 版本**：工作区，HEAD `387a7644`（v4.1.0-a775）
- **审计日期**：2026-12-15
- **行号基准**：工作区，相对 HEAD `387a7644`（修复后提交复审时行号可能漂移）
- **审计方法**：全量读源码与 diff、逐条对照 `git show HEAD:web/js/tools/bit-calc.js` 与旧 `bit-calc-hash.js`、读 vendor React 19 合成事件实现、只读跑指定测试与工具链、只读 node 脚本验证个别行为
- **范围**：`web/js/tools/bitcalc-pure.js`、`bitcalc-ctl.js`、`bit-calc.jsx`、`bit-calc.js`（转译产物）、`bit-calc-hash.js`、`web/js/init.js`（1 行注释）、`tests/js/bit-calc-react.test.mjs`、`tests/js/bit-calc-hex.test.mjs`、`bit-calc-radix.test.mjs`、`guard-gaps.test.mjs`、`tests/test_lifecycle_guards.py`、`tests/function_length_baseline.json`、`tests/test_js_tooling.py`、`tests/js/modules.txt`、`tests/js/dep-graph.json`。工作区并存并行批 04 改动，已识别并排除。

## 结论（第 1 轮）

**FAIL**。计数：**P0 0，P1 3，P2 3，P3 5**。

## 发现明细

### P1-1【已证实】表达式框回车提交（Enter）整条路径丢失

- **位置**：`web/js/tools/bitcalc-ctl.js:362-383`（`onKeydown`）、`web/js/tools/bit-calc.jsx:262`
- **证据**：旧实现 `git show HEAD:web/js/tools/bit-calc.js:949-951` 注册 `if (e.key === 'Enter') { e.preventDefault(); doEval(); }`，新 `onKeydown` 在 `if (e.key.length !== 1) return;` 前没有 Enter 分支，组件只绑这一条 `onKeyDown`。只读 node 实测：表达式 `1+2` 后调 `onKeydown({key:'Enter',...})`，结果 `res:''`、`value:0n`、`prevented:false`。
- **后果**：用户在表达式框按回车不再计算：HEX/DEC 两个模式都不更新位格、不填结果行、不记历史；旧提示「回车计算」与实际不符。
- **修法**：`onKeydown` 加 Enter 分支并补行为测试。

### P1-2【已证实】IME 组合保护失效：React 合成事件没有 `isComposing` 字段

- **位置**：`web/js/tools/bitcalc-ctl.js:365,384-385`；`web/js/tools/bit-calc.jsx:262`
- **证据**：旧代码是原生 `addEventListener`，原生事件有 `e.isComposing`。新组件用 React `onInput`/`onKeyDown` 合成事件；vendor React 19 `client.js` 全文 `isComposing` 0 次，不拷贝原生字段，`e.isComposing` 恒为 `undefined`。测试直接用控制器传 `{isComposing:true}`，未走 React 路径。
- **后果**：中文输入法组合输入过程中，每次半成品 input/keydown 进入 `hexAfterInput()`/`liveEval()`：HEX 模式把拼音改写为满宽 `0x…`、破坏组合与光标。
- **修法**：改读 `e.nativeEvent && e.nativeEvent.isComposing`，测试补 React 事件形态。

### P1-3【推演】位格宽度自适应测量的 ref 挂在 `display: contents` 包裹层上，`clientWidth` 恒为 0

- **位置**：`web/js/tools/bit-calc.jsx:212-224,245`
- **证据**：旧实现 `grid = wrap.querySelector('[data-bc-bits-grid]')`；新实现 `gridRef` 挂在 `<div style={{ display: 'contents' }}>`，其子 `Bits` 才渲染 `.bc-bits[data-bc-bits-grid]`。`display:contents` 元素不生成 CSS 盒，`clientWidth` 返回 0，`ResizeObserver` 也量不到。
- **后果**：触发条件——打开计算器、切 64 位（8 组），窄窗口/侧栏展开/分屏下容器放不下 4 组时，位格不再降到 2 组/1 组一行，`.bc-bit-row` 溢出容器。
- **修法**：`gridRef` 放到 `Bits` 的 `.bc-bits` 根元素；真实浏览器验证 64 位窄容器。

### P2-1【已证实】DEC 模式合帧 `rafSlot(liveEval)` 没带销毁信号，控制器创建处也没收 `tabSignal(conn)`

- **位置**：`web/js/tools/bitcalc-ctl.js:312-316`；`web/js/tools/bit-calc.jsx:320`
- **证据**：`rafSlot(liveEval)` 第二参数未传；`createBitCalc()` 未接收 signal。
- **后果**：DEC 模式敲键后一帧内关掉计算器标签，排着的回调仍会执行。
- **修法**：`createBitCalc({ signal })` 接收 `tabSignal(conn)`，`rafSlot(liveEval, signal)`；`buildBitCalcTab` 同一把 signal 交给两个控制器。

### P2-2【已证实】接线测试把真实 DOM 事件接线降级为控制器直调，组件事件路径基本零测试

- **位置**：`tests/js/guard-gaps.test.mjs:196-218`；`tests/js/bit-calc-react.test.mjs:291-336`
- **证据**：新测试改成直接调 `ctl.setDrag/pickFile/copyValue`，SSR 测试不执行任何 handler；`RadixInputs` 的 `useLayoutEffect`、受控/非受控、ResizeObserver 无测试。P1-1/P1-2 正漏过这一层。
- **后果**：接线回归测试全绿。
- **修法**：补组件挂载/元素树 handler 派发测试，断言控制器与 DOM 状态变化。

### P2-3【已证实】自测记录与需求记录中的测试条数/分类声明与实际不符

- **位置**：`docs/react迁移/批01_小工具_bitcalc_自测记录.md`
- **证据**：radix 写成 18 条（实际 12）；新文件分类条数写错。
- **后果**：审计/交接按记录核对覆盖面会误判。
- **修法**：按实际改写自测记录。

### P3-1【已证实】测试名与断言不一致：标题「DEC 模式键盘 30 键」，断言 28

### P3-2【已证实】测试文件死代码与未还原的全局桩（hex 测试 rAF 桩未 restore；react 测试未用 import/死函数；guard-gaps 未用 `createElement`）

### P3-3【已证实】过期注释、docstring 与死状态字段（`bit-calc-hash.js:14` `dropVisual`；`bitcalc-ctl.js:156` 空标题、`:168` `hasResult`、`:527` 导出名；`bit-calc-hex.test.mjs:14,692`）

### P3-4【已证实】`conn` 上残留不更新的 `bits`/`value` 旧字段；时间戳输入框 Enter 空操作

### P3-5【已证实】`groupsPerRow` 写死几何常量，与 base.css 脱钩

## 已核查无问题

| 项 | 结论 |
|---|---|
| 三段纯逻辑 `bitcalc-pure.js` | 与旧实现逐行 diff 0 行 |
| 表达式求值/HEX 文本规则/点按键盘/±/⌫/CE/粘贴/失焦/模式切换 | 除 P1-1、P1-2 外一致 |
| 历史 GET 合并 POST 保存/上限 50/去重/错误文案 | 等价 |
| 时间戳换算/反向三形态/1970 前补码/复制 | 一致 |
| 哈希面板 `guard(signal)`/过期/失败文案/`pick_any`/复制/拖入高亮/`conn.hashFile` | 一致 |
| tab 骨架、单例、`meta.kind='bitcalc'`、✕、`_initTabDrag`、`refreshSidebar`、`.empty-state` 移除、`addTabDisposed` 卸载根 | 一致 |
| DOM 结构/class/`data-bc-*` 与 base.css | 一致，无需改样式 |
| ResizeObserver 卸载清理 | 正确（P1-3 是挂错元素） |
| `useSyncExternalStore` 第三参数 | 两处均传 |
| 受控/非受控 | 匹配旧行为 |
| `emit` 订阅者抛错/退订、状态引用 | 无问题 |
| 函数长度 | 新文件最长 `wireInteract` 105 行 |
| 注释来历坐标/emoji/window 导出/顶层 await | 通过 |
| 是否碰共享文件/harness | 无 |
| 转译与快照 | `build.mjs --check` 一致；`analyze` PASS |
| `_hgFadeSb` 210/205 | 范围外存量（a775 提交引入） |
| M04b 变异追加 | 仍命中（未实跑） |

## 未覆盖范围

- 真实浏览器交互未实测（点击、物理键盘、中文输入法、拖入文件、ResizeObserver 实测）。
- 未跑 L1/L2/L3、`test_regression_isolated.py`、全量测试。
- 并行批 04 改动不审；工作区混入其改动（`test_lifecycle_guards.py`、`modules.txt`、`test_js_tooling.py`、`dep-graph.json`），提交前需按文件核对，勿带入本批提交。

## 自验基线

- `node --check` ×4 通过；`build.mjs --check` 通过。
- 本批 node 测试 88 pass / 0 fail（第 1 轮审计时点数）。
- `pytest` 定点守卫 70 passed / 1 failed（`_hgFadeSb` 存量）。
- `analyze` PASS；`lint` 0 errors；`regress/guards --check` PASS。

## 第 2 轮复审（修复后）

见本文件末尾或独立复审记录（由复审子代理补写）。

---

# 第 2 轮复审报告：批 01 bit-calc React 迁移

- **git 版本**：工作区，HEAD `387a7644`（v4.1.0-a775）
- **审计日期**：2026-12-15
- **审计方法**：重读源码与测试（不采信回执），逐条对账第 1 轮发现；只读运行检查与 node 诊断脚本

## 结论（第 2 轮）

**PASS**。新发现：**P0 0，P1 0，P2 2，P3 4**。第 1 轮 P1-1、P1-2、P1-3、P2-1、P2-3 均已修；P2-2 基本修；P3-2 部分修；无 P0、无未修 P1。

## 第 1 轮发现逐条对账

| 编号 | 结论 | 依据 |
|---|---|---|
| P1-1 Enter 提交 | 已修 | `bitcalc-ctl.js:360-366` Enter 分支在 composing 之后、修饰键之前，与旧独立 keydown 语义一致；HEX/DEC 行为测试与组件 handler 路径测试 |
| P1-2 IME composing | 已修 | `composing = (e) => !!(e && (e.isComposing || (e.nativeEvent && e.nativeEvent.isComposing)))`，`onKeydown/onInput` 均用；补两种事件形态测试与守卫正则 |
| P1-3 位格测量 ref | 已修 | `bit-calc.jsx:76` ref 挂 `.bc-bits` 本体，无 `display:contents` 包裹；`measureGeo` 边界有兜底；`groupsPerRow(avail, geo)` 缺省回退 `BIT_GEO` |
| P2-1 合帧 signal | 已修 | `createBitCalc({ signal })` → `rafSlot(liveEval, ctx.signal)`；`buildBitCalcTab` 在 `connections[portId]=conn` 后取 `tabSignal(conn)`，同一把给 `createBitCalc` 与 `createHashPanel`；关闭链 abort；测试断言作废后帧不跑 |
| P2-2 事件接线测试 | 部分修 | 真实展开组件元素树并调 handler；仍漏表达式框 `onInput`、整值框 `onInput/onBlur`、`=` 按钮、时间戳「现在」/datetime-local 等 handler |
| P2-3 文档条数 | 已修 | 实测 radix 12、hex 37、react 25、guard-gaps 22，合计 96，与记录一致 |
| P3-1 标题 | 已修 | 「DEC 模式键盘 28 键」 |
| P3-2 死代码/rAF 桩 | 部分修 | hex 测试多次 `makeCalc` 时 `test.after` 还原顺序失效（见本轮 P2-1）；残留 `posts` 死变量与重复键；guard-gaps 残留 `REAL_FETCH` 与未用参数 |
| P3-3 注释/死字段 | 已修 | docstring、`hasResult`、`dropVisual`、导出名、旧标记段说明均已改 |
| P3-4 影子字段/时间戳 Enter | 已修 | 无 `conn.bits/value`；Enter 只 preventDefault |
| P3-5 几何 | 已修 | `measureGeo` + `groupsPerRow(avail, geo)`；常量注释对应 base.css |

## 本轮新发现

### P2-1【已证实】`makeCalc` 多次调用时 `test.after` 还原顺序会把原生 rAF 桩残留在全局

- **位置**：`tests/js/bit-calc-hex.test.mjs:346-360,371,381`
- **证据**：每次 `makeCalc` 各自保存/替换并注册 `test.after(() => restore())`；同用例多次调用时第二次的快照已是第一次的桩，after 按注册顺序先还原真值、再被后一个快照盖回桩。
- **后果**：后续测试在下一次运行仍在桩环境下；不影响产品代码。
- **修法**：rAF 桩移到文件级钩子一次安装/还原。

### P2-2【已证实】组件事件接线测试仍有未覆盖的 handler（`onInput` 等核心输入路径）

- **位置**：`tests/js/bit-calc-react.test.mjs:446-556`；对应 `web/js/tools/bit-calc.jsx:96-97,151-154,162,276,278`
- **证据**：无一处经组件元素树调 `data-bc-expr` 的 `onInput`；整值框 `onInput/onBlur`、`=` 按钮 `onClick`、`data-bc-ts-now`/`data-bc-ts-dt` 未派发；`useState` 桩为 noop setter。
- **后果**：这几处 handler 写错或被删时测试仍绿。
- **修法**：补派发与断言；`useState` 桩记录 setter 实参。

### P3-1【已证实】hex 测试死变量与对象字面量重复键
### P3-2【已证实】guard-gaps 残留死变量 `REAL_FETCH` 与未用参数 `t`
### P3-3【已证实】IME 合成事件测试里的 `synthetic: true` 是无意义的死标记
### P3-4【已证实】`groupsPerRow(avail, geo)` 传入不完整 geo 时 `NaN` 比较恒假、一律落 1 组

- **位置**：`web/js/tools/bit-calc.jsx:29-37`
- **修法**：`geo` 逐字段 `Number.isFinite` 兜底回退 `BIT_GEO` 默认值。

## 已核查无问题（第 2 轮）

| 项 | 结论 |
|---|---|
| `Bits` 的 `ref={gridRef}` 转译产物 | 正确 |
| `measureGeo` 边界 | grid 为 null 早退；getComputedStyle 不存在返回 null；查不到组/行走默认 8/2/10 |
| `groupsPerRow` 旧签名兼容 | 无 geo 回退 `BIT_GEO` |
| `display: contents` 包裹 | 已删净 |
| `tabSignal` 取值时机与关闭链 | 登记后取；关闭链 abort 作废；`rafSlot` abort 即 cancel |
| 关闭时 React 根清理 | unmount + 置空，抛错不影响关标签 |
| 时间戳 Enter | 只 preventDefault，受控 onChange 已实时换算 |
| 删 `conn.bits/value` 后外部引用 | 无；`editor.js` 只读 `meta.kind` 与 `hashFile` |
| 测试重命名后是否漏改 | 实跑 96/96 通过 |
| `composing(e)` 对 Enter 的拦截 | IME 组合中的回车不再误触发提交，属合理改进 |
| 函数长度 | 最长 `wireInteract` 109 行 |
| 注释坐标/emoji/window/顶层 await | 通过 |
| 转译与快照 | `--check` 一致；`analyze` PASS |
| 并行批 04 | 工作区混入批 04 改动与共享文件条目；提交前按文件核对，不带入批 01 提交 |

## 未覆盖范围（第 2 轮）

- 真实浏览器实测未做（物理键盘、中文输入法实况、ResizeObserver 量宽与 64 位窄容器换行、拖入文件、面板观感）。
- 未跑 L1/L2/L3、`test_regression_isolated.py`、全量 pytest。
- 未审并行批 04。

## 第 2 轮发现修复记录（第 3 轮复审前）

- P2-1：`bit-calc-hex.test.mjs` 的 rAF 桩移到文件级 `test.after` 一次还原；`makeCalc` 不再各自装桩。
- P2-2：`bit-calc-react.test.mjs` 主界面用例补表达式框 `onInput`、`=` 按钮、整值框 `onInput/onBlur` 派发与断言；sheet 用例补 `data-bc-ts-now`、`data-bc-ts-dt` 派发；`useState` 桩记录 setter 实参并断言 handler 把值交给 setter。
- P3-1：删 `posts` 无用记录改为断言回车提交的 POST，删重复 `restore` 键。
- P3-2：删 `REAL_FETCH`，`hashRig` 去掉 `t`。
- P3-3：删 `synthetic: true`，注释写清字段形态。
- P3-4：`groupsPerRow` 逐字段 `Number.isFinite` 兜底；补不完整 geo 用例。
- 复跑：本批 4 个测试文件 96/96 过；`build.mjs --check` 一致；`analyze` PASS；`comment_hygiene/web_build/module_exports` 45 条过；lint 本批文件 0 warning。

## 第 3 轮复审（修复后）

第 3 轮按规范复核上述 P2-1/P2-2 与 P3 修复；若通过则本批审计定为 PASS 并进入终审测试。详见本轮核对结论（复审子代理，第 3 轮）。

### 第 3 轮复审结论（最后一轮）：PASS

- **新发现**：P0 0 / P1 0 / P2 0 / P3 4。
- **第 2 轮发现逐条对账**：P2-1 已修；P2-2 已修（附弱断言 P3-2）；P3-1 已修；P3-2 部分修（REAL_FETCH 已删、`hashRig` 去 `t`，残留 8 个用例回调未用 `t` 与 98 行过期注释 → 本轮 P3-3）；P3-3 已修；P3-4 已修（旧/新全扫描行为无差异）。
- **本轮 P3（修复记录）**：
  - P3-1 rAF 桩还原用 `hadRaf ? 赋值 : delete`，不留 `undefined` 自有属性；
  - P3-2 整值框 `onBlur` 断言改为可观察副作用（表达式框被同步成满宽写法）；
  - P3-3 guard-gaps 注释改为「由 opt 注入，不碰全局」，哈希面板块 8 个用例回调去掉未用 `t`；
  - P3-4 hex 测试 `mkEl` 删死字段 `h: {}`。
- **复核基线**：本批 4 个测试文件 96/96 过；`build.mjs --check` 一致；`analyze` PASS；`comment_hygiene` 9 条过；lint 本批文件 0 warning；本批最长函数 142 行（BitCalcApp，转译产物）。
- **未覆盖范围**：真实浏览器交互（物理键盘、中文输入法实况、ResizeObserver 量宽与 64 位窄容器换行、拖入文件、面板观感）未实测；未审并行批 04。
- **最终结论**：三轮审计结束，**PASS**，进入终审测试。
