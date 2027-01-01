# 对抗审计报告：C 域（前端直达与缺口、导轨两条、量具）

- **git 版本**：工作区，相对 `1c7f9c5d`（v4.2.0-a021）
- **审计日期**：2027-01-02
- **行号基准**：工作区文件当前行号；涉及改动处在条目里注明
- **审计方法**：白盒——逐块读 diff、沿调用链读到 `landing.js` / `scrolling.js` / `v4proto.js` / `convhost.js` / vendor 虚拟器、对每条可疑行为写探针调函数造输入看输出（探针落在 `.temp/audit_r1/c/`，只读产品源码、不写盘）、跑域内 7 个 node 测试文件定点
- **范围**：`web/js/harness/v4store.js`、`flow/convmodel.js`、`flow/model.js`、`flow/timeline.jsx`、`flow/turn.jsx`、`flow/rail.jsx`、`flow/railmodel.js`；转译产物 `rail.js` / `turn.js` / `timeline.js`；`web/style/flow.css` / `harness.css` / `base.css`；`tests/js/dep-graph.json`；量具 `tests/js/v4-jump.test.mjs`、`flow-rail.test.mjs`、`conv-model.test.mjs`、`flow-model.test.mjs`、`flow-sub.test.mjs`、`tests/helpers/big_session.py`、`tests/test_big_session.py`、`tests/regression/big_probe.py`、`tests/test_regression_isolated.py`、`tests/test_js_tooling.py`、`tests/test_v4freeze.py` 的逐行对比

## 结论

**FAIL**。P0 = 0、**P1 = 2**（1 条已证实、1 条推演）、P2 = 1（推演）、P3 = 3、T = 4（测试侧，按 P2 报、不计修复轮次）。

最重要的：直达一次留下缺口之后，再点缺口里的回合刻度，导轨零请求、不跳、不亮（`loadPage` 把缺口内的目标当成「已在手里」，`waitStep` 在 `older=false` 时直接放弃）——这是「导轨直达」最常见的后续操作。

## 发现明细

### P1-1【已证实】目标落在已有缺口内部时，导轨点那一枚刻度没有任何反应

- **位置**：`web/js/harness/v4store.js:470`（`loadPage`）、`web/js/harness/flow/railmodel.js:100`（`waitStep`）；调用链 `rail.jsx:44-49`（`pick`）→ `rail.jsx:54-64`（等历史的 effect）
- **证据**：
  - `v4store.js:470`：`if (at >= this.snap.rows[0].rowId) return Promise.resolve(true); // 要的那一行已经在手里` ——只比投影的第一行，不看 `snap.gaps`。手里是 `[1..200 | gap{200,3001} | 3001..]` 时 `loadPage(1500)` 返回 `true`、零请求、行不动。
  - `railmodel.js:100`：`if (!w.older || tries >= FETCH_TRIES) return 'give';` ——「前头还有没有页」是串行翻页时代的判据。直达第一问之后 `snap.older = !!j.more` 为假（`v4store.js:483`），而缺口还在中间。
  - 探针 `.temp/audit_r1/c/p1_gap_inner.mjs`（真 `V4Store` + 真 `convModel` + 真 `railTarget` / `waitStep`，按 `rail.jsx` 的 effect 规则驱动）输出：
    ```
    [点第一问(行1)] 步骤： fetch(tries→1) → jump ；直达后 older = false ；gaps = [{"after":200,"before":3001}]
    [再点缺口里的那枚(行1500)] railTarget → need=1500
    [再点缺口里的那枚(行1500)] 步骤： give ；新发的请求： [] ；行 1500 在手里？ false
    ```
    另一条路（没直达过头、`older` 仍为真，比如之前翻页到 5000 留下缺口 `{5002, 8000}`）：`waitStep` 给 fetch，`jumpTo(6000)` → `loadPage(6000)` 返回 `true` 不取，三趟之后照样 `give`、零请求。
- **后果**：用户点导轨直达某一枚（最常见是第一问），然后再点中间任意一枚——刻度清单 `snap.turns` 是快照带来的全量清单、直达不动它，缺口里的回合枚枚都在轨上——点下去什么都不发生：不亮、不取页、不跳。两条路都走到 `setWait(null)`，用户得不到任何反馈。
- **修法**：
  1. `loadPage(at)` 先查 `at` 是否落在某道缺口里（`g.after < at && at < g.before`）：在缺口里就取 `[at, at+200)`，页按行号插进那道缺口的位置，缺口拆成两道（`{after, 页末}` 与 `{页首, before}`），哪一侧接上了就合上哪一侧；接在最前面的那条路保持不变。
  2. `waitStep` 的「能不能再取」不能只看 `older`：导轨那一步多给一个「有缺口」的事实（`snap.gaps && snap.gaps.length`），`!older && !hasGap` 才 `give`。
  3. `convmodel.js:126` 的 `want.due(firstRowOf(store))` 同一个口径（`first > w` 就认为在手里），一并改。
  4. `tests/js/v4-jump.test.mjs` 补「直达留下缺口后再点缺口里的目标」——仓库层与导轨链各一条（现在 18 条里没有这个场景，见 T-1）。

### P1-2【推演】有缺口时同页重订阅（`realign` / 重连走到快照）把用户正在读的直达页换成尾窗，落地链不会再直达回去

- **位置**：`web/js/harness/v4store.js:111-117`（`connect` 的订阅参数）、`v4store.js:222-231`（快照整体替换）、`web/js/harness/flow/timeline.jsx:191-205`（`useLand` 只在首屏落定时跑一次）、`timeline.jsx:429-441`（`useAnchor` 只认最前面的前插）、`flow/convhost.js:78`（阅读位置只在 `close()` 时记）
- **证据（触发条件链，每步有代码依据）**：
  1. 用户导轨直达第 5 问 → `loadPage` 接上、登记缺口 → 视口停在第 5 问上（`api.stay()` 已把跟随关掉）。
  2. 之后发生同页重订阅：`markPending` 的看门狗（`v4store.js:342-353`，命令 ACK 后 2 秒投影里没出现这条命令）→ `realign()` → `_cur.distrust()` → `connect()`；或断线重连且服务端裁决走快照（游标越窗、换实例）。
  3. `connect()`：`v4store.js:113` 的条件 `!(this.snap.gaps || []).length` 为假 → 不带 `from`，`v4store.js:115-116` 带 `tail`。探针 `p4_realign_neargap.mjs` 输出：有缺口 + `realign` 的订阅参数是 `{sid, topic, tail:60}`——无 `from`、无水位；对照（没缺口）是 `{sid, topic, from:1}`。
  4. 服务端按 `tail` 出尾窗快照 → `_onFrame` 的 snapshot 分支 `this.snap = f.snapshot`（规则 1 整体替换，新快照没有 `gaps`）→ 直达页与缺口一并没了。
  5. `convModel.onEv` 重算 → `units` 整个换成尾窗的 → `useAnchor`：`prev.current.first` 在新 `units` 里找不到 → `prependShift` 返回 0（`scrolling.js:25`）→ `scrollTop` 不动，视口显示的是尾窗中部的某处。
  6. 落地链不会再跑：`timeline.jsx:192` 的 `if (o.snap.hasSnap && !landed.current)` 首屏已把 `landed.current` 置真；`vm.mem.read` 只在 `convhost.js:78` 的 `close()`（切走）时记，同页重订阅没人记、也没人读。
- **与声明的对照**：`v4store.js:111-112` 注释写「照首屏尾窗要，要回到的位置由视图再直达」——视图再直达只在切走再切回时成立（交接文档阶段 E 也只写了这一条路）；同页重订阅这条路没有实现。`realign` 是命令看门狗的常规出口，不算极端时序。
- **后果**：用户正在读直达页里的某一问，一条命令发出后投影 2 秒没动（或网络抖一下重连），页面瞬间变成最新尾窗的中间某处，读的位置丢了。没有缺口时这条路是「带 `from` 补全、读的行还在快照里」，所以是这一批带出来的退化。
- **修法（需用户裁定取哪一种）**：
  - (a) 快照到达且本地快照带着缺口时，`_onFrame` 之前记下「读在哪个单元」（或在 `realign` / `_scheduleReconnect` 里把 `vm.mem.read` 记上），快照落定后让落地链再跑一次——把 `useLand` 的 `landed` 门从「首屏一次」改成「每份整体替换的快照一次」；
  - (b) 有缺口时仍带 `from`、但服务端按 `gaps` 只补两侧都在手里的段（接口要改，README 已把「后端 `/v4/stream?from=` 仍支持」记在遗留）；
  - (c) 接受这个退化，写进已知限制并在 `realign` 前后给用户一句提示。
- **没实测的部分**：第 5 步视口实际停在哪、tanstack 虚拟器在 items 整体替换时有没有别的修正，要在真页面上看（本轮不起浏览器）。第 1～4、6 步都是读到的代码与探针输出。

### P2-1【推演】滚近缺口自动填：填一页后新缺口条留在原位，仍在触发范围内，会一页页填到合上；视口在缺口下方时每次填入都把读着的内容推走、没人补

- **位置**：`web/js/harness/flow/timeline.jsx:322-331`（`nearGap`）、`timeline.jsx:333-347`（`useOlder` 的 `maybe` 与两个触发点）、`web/js/harness/v4store.js:514-517`（`fillGap` 变窄后的新缺口位置）、`timeline.jsx:439` + `flow/scrolling.js:23-26`（`prependShift` 只认最前面的前插）
- **证据**：
  - `nearGap` 的范围：`y <= scrollTop + viewportHeight + lead && y + 40 >= scrollTop - lead`，`lead` 是两个视口。探针 `p4_realign_neargap.mjs (b)`（视口 800 高、lead 1600、缺口在 3000）：`scrollTop=3200`（缺口在视口上方 160 内）→ 命中；`4500`（上方 1460）→ 命中；`4700`（上方 1660）→ 不命中。缺口在视口**上方**两视口内也触发。
  - `fillGap` 把页插在缺口右侧，新缺口 `{after: gap.after, before: add[0].rowId}`（`v4store.js:516`）的 `start` 与原缺口条相同（都在原位置，页在它下面）——探针 `p2_fillgap.mjs (a)` 里每填一次缺口记录都是这样变的。
  - `maybe` 的两个触发点：滚动事件（`timeline.jsx:343`）与 `useEffect(() => { maybe(); }, [maybe, o.snap.units, o.snap.loading])`（`timeline.jsx:346`）。`fillGap` 收尾 → `publish({loading:false})` → `loading` 变 → `maybe` 再跑 → 新缺口条还在范围内 → 再 `fillGap`。视口不动也一路填到 `more=false` 或接上左侧。
  - 中间插入的锚定：`prependShift(prevFirst, units, atOf)` 在 `units[0].key === prevFirst` 时返回 0（`scrolling.js:25`，探针 `(c)` 输出 0）；vendor 虚拟器只在 `resizeItem`（同一 index 的估高 → 真高）时调 `shouldAdjustScrollPositionOnItemSizeChange`，缺口条整条换掉（`key` 从 `gap:X` 变成别的）不走这条路。视口上方多出 200 行的位移没人补。
- **后果**：
  - 直达第 5 问后（缺口可能几千行），用户往下滚到离缺口两个视口内 → 自动开始填，缺口条一直在原地变窄、下面的内容不断长出来，直到整道缺口填完——几十页请求、几千行进内存，与「直达取一页、中间留缺口」的初衷相反；直达第一问时 `older=false`，`maybe` 的 `olderWanted` 分支拦不住它。
  - 用户从缺口**下方**往上滚近缺口 → 视口上方每填一页就插进 200 行，视口里读着的内容被推走几千像素，再填再推，直到缺口离开范围或合上。
- **修法**：
  1. `nearGap` 只在缺口「在视口里或视口下方」时触发（用户往下读才会遇到它），或者记上一次填的是哪道缺口、要求它离开范围之后才再填；
  2. 中间插入按「缺口右侧那一截此刻排到了多高」补 `scrollTop`——把 `prependShift` 推广成任意锚点（`useAnchor` 记的 `first` 换成「视口顶所在的单元」）。
- **没实测的部分**：跳动量与虚拟器的实际表现要在真页面看。

### P3-1【已证实】`fillGap` 先把缺口记录删掉再查右侧行的下标；`row.removed` 砍行不动 `gaps`

- **位置**：`web/js/harness/v4store.js:510-513`；`web/js/harness/v4proto.js:57-63`
- **证据**：`v4store.js:510` 先 `gaps = gaps.filter(g !== gap)`，`512` 才 `findIndex(rowId === gap.before)`，`513` 的 `if (at < 0) return false` 走到时缺口记录已经没了。探针 `p2_fillgap.mjs (d)`：把 `gap.before` 那行从 rows 里拿掉再 `fillGap(5000)` → 返回 false、发了一个请求、`gaps = []`、行没插进去，再点找不到缺口。
- **后果**：现行基座 `row.removed` 没有生产者（交接文档 2.3），实际走不到；真走到了用户看到缺口条消失、中间的行永远不在手里，直到重订阅。
- **修法**：`findIndex` 挪到删缺口之前，`< 0` 时不动 `gaps` 直接返回；`applyDelta` 的 `row.removed` 分支顺手把 `gaps` 里 `before >= fromRowId` 的摘掉。

### P3-2【已证实】排队单的注释「晚的那一行一路取过去顺带就有了」对直达不成立

- **位置**：`web/js/harness/flow/convmodel.js:43-44`、`convmodel.js:48`（`pendingWant.add` 取 `Math.min`）；`tests/js/flow-rail.test.mjs:425` 同一句
- **证据**：探针 `p3_queue_land.mjs (b)`：`loadOlder` 在途时排 `jumpTo(2000)` 与 `jumpTo(5000)`（相距 3000 > 一页），收尾后 `calls = [loadOlder, loadPage(2000)]`，5000 不在手里。
- **后果**：现在没有调用方会在 `paging` 层排两个目标（导轨在途时走自己的 `wait` 状态、不调 `jumpTo`；落地链重复要的是同一行），所以行为上无害；注释说的是翻页时代的事，读的人会以为排队单能扛住连点。
- **修法**：注释改成「只留一个目标；连点的排队在导轨自己那层」；测试那行注释同步。

### P3-3【已证实】`flex: none` 让高亮那枚刻度的 15 从被压成 14 变成真 15——静止态有 1 像素的变化（需用户裁定）

- **位置**：`web/style/flow.css:157`（`flex: none`）、`flow.css:171`（`.act i { width: 15px }`）、`flow.css:149-152`（按钮 `padding: 2px 5px`，在 24 宽的轨里内容区 14）
- **证据**：`.act` 声明的 15 一直超过内容区的 14，改前被 `flex-shrink: 1` 压回 14；交接文档阶段 H 只说了「原来的悬停 17 也一直没生效到」，没提高亮那枚。静止 9/2 不受影响（9 < 14）。
- **后果**：高亮的那一枚（一直在，不是悬停态）宽 14 → 15。用户约束「你改的导轨，样式没变化吧？我不希望导轨的样式发生改变」；交接文档「静止 9/2 与高亮 15 不动」说的是声明不变，渲染有 1 像素变化。
- **修法**：需用户裁定——(a) 接受（它是山峰 22 能生效的前提，且让声明与渲染一致）；(b) 不接受的话 `.act i` 改 14 保持原渲染。

### T-1【已证实】`v4-jump.test.mjs` 没有覆盖直达留下缺口之后的目标

- **位置**：`tests/js/v4-jump.test.mjs`（18 条）
- **证据**：18 条里 `loadPage` 的目标全在「手里第一行之前、没有缺口」的情形；没有「目标落在已有缺口内」「多道缺口」「取页中途来增量」「在途被快照作废」这四个场景。P1-1 的场景在 18 条里一条都碰不到。
- **后果**：这一批最核心的状态机（缺口登记之后再操作）没有量具；P1-1 这种回归守不住。
- **修法**：补上面四个场景——探针 `p1`～`p3` 的输入可以直接改成用例；每个带一条变异对照。

### T-2【已证实】`rail.jsx:61` 的 `model.jumpTo(ticks[k].at)` 这一行没有 node 测试覆盖

- **位置**：`web/js/harness/flow/rail.jsx:61`；`tests/js/flow-rail.test.mjs` 只测了 `waitStep` 纯函数与 `convModel.jumpTo`，`Rail` 组件级（渲染、点窗口外的刻度、effect 链）没有渲染测试（改动前后都没有）
- **证据**：`grep "mount(Rail\|<Rail\b"` 在 `flow-rail.test.mjs` 零命中；把 61 行改回 `loadOlder`，`flow-rail` 与 `v4-jump` 都不会红。
- **后果**：导轨链路的接线只靠探针 `big_probe.py`（要浏览器）守；node 层改坏了不知道。
- **修法**：用 `reactRig` 渲染 `Rail`（`nav` 给假的 `jump` / `where` / `stay`），点窗口外的一枚、等页到、断言 `jump` 收到的是它；带变异对照。

### T-3【已证实】`timeline.jsx` 的 `nearGap`、`useLand` 的 `older → jumpTo` 分支、`GapBar` 没有测试

- **位置**：`web/js/harness/flow/timeline.jsx:164-169`、`322-331`；`flow/turn.jsx:23-34`
- **证据**：三个都在视图层，`flow-*` / `v4-*` 测试里没有渲染到它们。`nearGap` 与 `useLand` 的 `older` 分支是纯判定，按 AGENTS.md「函数长度」第三条的做法可以抽出来直接测（本轮探针 3c / 4b 就是这样验的）。
- **后果**：P2-1 的两条（触发范围、链式填）没有量具；落地链直达改坏不会红。
- **修法**：`nearGap` 与「`older` 动作取刻度里的行号」抽成纯函数（放 `landing.js` 或 `scrolling.js`），各补行为测试。

### T-4【已证实】`flow-rail.test.mjs:425` 的注释与测试数据只在两枚相距 20 行时成立

- **位置**：`tests/js/flow-rail.test.mjs:421-431`
- **证据**：`jumpTo(50)` 排 `jumpTo(70)`，注释「直达页从它起、晚的那一行顺带就在页里」——50 与 70 相距 20 < 200 才顺带；相距超过一页就不成立（探针 `p3 (b)`）。断言 `[['直达', 50]]` 本身是对的（它验的就是只取更早的那一行）。
- **后果**：注释把一个只在特定数据下成立的巧合写成了规则。
- **修法**：注释改成「只留更早的那一行（连点的排队在导轨自己那层）」。

## 已核查无问题

| 项 | 怎么核的 | 结论 |
|---|---|---|
| 转译产物 `rail.js` / `turn.js` / `timeline.js` 与 `.jsx` 一致 | `node tools/web-build/build.mjs --check`（只读） | 74 个 .jsx 一致；`rail.js` 里 fetch 分支确实调 `model.jumpTo`、山峰四个事件与容器 `onPointerLeave` 都在 |
| 变异串同步有没有把原断言改弱 | 逐条对 `conv-model` 六处、`flow-model` 一处、`flow-sub` 三处的新旧串 | 只是跟着源码换名（`fillLeading()`→`o.fill()`、`disposed` 守卫挪进 `retry`、`unit.turnId`→`unit.key`、`buildUnits` 多一个 `gaps` 参数），变异语义一个没变 |
| `NODE_TEST_FILES` 有没有登记新测试 | 读 `test_js_tooling.py:658-661` | `tests/js/v4-jump.test.mjs` 已登记 |
| `tests/js/dep-graph.json` | 对 diff 四处 | `rail.jsx` / `convmodel.js` 的 `railPeak`、`timeline.jsx` 的 `olderTrigger`、`turn.js` 的 `GapBar` 都对上实际 import / export |
| `buildUnits` 不给 `gaps` 时与原来完全一样 | 读 `model.js:463-511`：`used` 只在同 `tid` 二次 `newUnit` 时命中，而 `byTurn` 只在缺口处重置——没有缺口同一个 `tid` 只会 fresh 一次；`v4-jump` 第 1 条的「不给缺口」对照也钉着 | 声明成立 |
| 后缀键 `tid@rowId` 的 stale 不命中 | `touchedTurns` 对 `row.appended` / `row.upserted` 给的是回合号，`stale.has(unit.key)` 对后缀键为假——但 `v4proto.js:43/51` 这两种都换 `rows` 数组里的对象，`sameRows` 会假、照样重装；`row.delta` 走 `rowUnit` 给的是单元键、命中 | 不是问题 |
| 缺口处的封段（`byTurn` / `last` / `loose` 清空） | 读 `model.js:463-469`；`dropTurn` 回溯 `last` 时跳过 `loose` 的缺口单元 | 缺口后的无回合号标记行不会并进缺口前的回合 |
| `fillGap` 多道缺口 / 相邻缺口合上 / 到头合上 / 取页中途来增量 | 探针 `p2_fillgap.mjs (a)(b)(c)`：两道缺口各自变窄互不干扰；缺口宽 3 一次合上；在途时末尾追加增量、页到达后行序与缺口都对 | 行为正确 |
| 在途的 `loadPage` 被随后到达的快照作废 | 探针 `p2 (e)`：快照先到、页后到 → 返回 false、rows 是新快照的、无缺口 | `_olderGuard.revoke()` 起作用 |
| 有缺口时重订阅的订阅参数 | 探针 `p4 (a)`、`v4-jump` 第 9/10 条 | 有缺口带 `tail`、没缺口带 `from`，与声明一致（后果见 P1-2） |
| 垫片存不下整份退到尾窗时 `gaps` 只留两侧都在尾窗里的 | 探针 `p3d_pad.mjs`：整份 9524 字节存不下 → 60 行 → 20 行 → 10 行存下，两道缺口都被滤掉、`turns` 只留尾窗的 | 与声明一致 |
| 直达在途时又点一枚：最后点的被跳到 | 探针 `p3_queue_land.mjs (a)`：按 `rail.jsx` 的 `pick` + effect 规则驱动，A 在途时点 B → A 页到（B 的 effect 在 `loading` 下等）→ A 收尾 → 为 B 直达 → `jumped = ['t5000']`，A、B 都在手里，两道缺口登记正确 | 行为正确 |
| 「回到读过的老位置」落地链 | 探针 `p3 (c)`：尾窗快照 → `landingStep` 给 `older` → 刻度里有它 → `jumpTo(1)` 一次 → `has` 真 | 行为正确（只在首屏落定时跑，见 P1-2） |
| `leadingTurnCut` 对缺口单元 | 探针 `p3 (e)`：`units[0]` 是缺口 → false；是无头的回合 → true | 不为缺口单元补开头 |
| 单飞与「这一趟是不是过期」 | 读 `v4store.js:445-464`（`_claimPage` 用 `_olderGuard.claim()` / `live(ticket)`）、`v4store.js:224`（快照到达 `revoke`）、`close` / `pause` | 只走 `core/guard.js`，没有手写「最新一次的号」 |
| 一次性定时器 / 帧回调 / 监听 | 读 diff：`v4store.js` 的 `_savePad` 用 `timeout(...)`（存量）；`rail.jsx` / `timeline.jsx` 没有新增原生定时器，帧回调走 `raf` / `rafSlot`，监听都带 `{ signal }` | 不违生命周期铁律 |
| `GapBar` 文本与导轨文本 | 读 `turn.jsx:30-32`、`rail.jsx:123` | 「正在加载更早的内容…」「这里还有更早的内容没加载 · 加载」「跳转到第 N 条提问」——无彩色 emoji，`·` `…` 是单色字符 |
| 山峰的 CSS 优先级 | 逐条算特异性：`:hover i` 与 `.peak i` 同为 (0,3,2) 同声明；`.near:not(.act):not(:hover) i` / `.mid:…` 为 (0,6,2) 但 `:not` 排除了高亮与悬停；`.act i` 在 `.peak i` 之后、同特异性 → 高亮那枚悬停保持 15 蓝（与改前一致）；`.wait i` 只改颜色 | 峰 + 高亮 = 15 蓝（不是 22 琥珀）；邻居 + 高亮 = 15；中位 + 等历史 = 12 宽琥珀；`prefers-reduced-motion` 下 `transition: none` |
| 窄屏让位的 DOM 位置与阈值 | 读 `page/frame.js:95-98`：`.hg-rail` / `.hg-flow` / `.hg-flow-sub` 都是 `.hg-flowwrap` 的直接子元素；`.hg-sub-msgs .fl-col`（子代理窗格）在容器外；`.hg-rail.show { display: flex }` 写在 `@container` 之前 | 容器查询能命中；子代理窗格的留白不受影响（注释成立）；不认容器查询的环境导轨照旧出；窄 → 宽纯 CSS、没有 JS 状态 |
| `big_probe.py` 的导轨判据有没有放松 | 读 diff：等页上限从 `(pages + 1) * MAX_PAGE_MS` 收成 `MAX_PAGE_MS`（一页 2000 ms）；`reach` 取订阅到的**第一个** `older` 事件的首行（`big_probe.py:539/548`），直达后的预取推到后面不看；串行翻页会让 `reach < f` 被判出来 | 收紧，不是放松 |
| `test_regression_isolated.py` 两处 | 读 diff | 文案同步；「第一问」那条变异补 `before = f + 500` 逼判据走进去 |
| `test_v4freeze.py` 的逐行对比 | 读 `:218-222`、`:325-375`、`:79-114` | `plain` 是不分层的独立参照，`rows == [deepcopy(r) for r in plain.snap["rows"]]` 是 dict 全等；`_pages_like_unlayered` 每页与不分层按行号切的页逐行比。真比了 |
| `all_rows()` 的自量自 | 读 `big_session.py:503-523` | 它用被测的 `older_page` 定义「全量」，有循环性；但 `compare(live, cold)` 两路各自经它、`test_v4freeze` 另有独立参照兜着。量具侧记一句，不算问题 |
| `flow-rail` 山峰四条 | 读测试：山峰用 `reactRig` 真触发 `onPointerEnter` / `Leave` / `Focus` / `Blur` / 容器 `Leave`、断言类名分布（行为）；CSS 部分是源码钉，测试名如实写「钉源码」 | 在验行为 |
| 域内 node 测试 | 见「自验基线」 | 337 过 |

**空结果自检**：上表「行为正确」的每一项，探针都在同一份夹具上先跑出一个能区分对错的数（例如 `p2 (a)` 三次填充后 `gaps` 的三个不同形状、`p1 (a)` 直达前后的 `older` 从真变假、`p4 (b)` 六个 `scrollTop` 里四个命中两个不命中）；「变异串没改弱」是对着新旧两串各自的变异体读出来的，不是看测试名。

## 未覆盖范围

- **真页面**：P1-2 的第 5 步（快照后视口停在哪）、P2-1 的跳动量、`container-type` 给 `.hg-flowwrap` 带来的层叠上下文变化（`.hg-rail` z 4 / `.hg-jumpbtm` z 5 与会话页外层兄弟的层叠关系）、山峰过渡动画——本轮不起浏览器，都没看。
- **后端 `/v4/older` / `/v4/stream?tail=` 的实现**：属 A / B 域，只按接口口径用了（页 = `[before-limit, before)` 里存在的行；`more` = 页首 > 全量首行）。
- `tests/helpers/big_session.py` / `tests/test_big_session.py` 的 pytest 没跑（要起子进程、15 分钟一档），只读了 diff。
- `flow/turn.jsx` 的 `Turn` 渲染路径（`GapBar` 之外的分支）没逐行读——diff 只在 `Turn` 开头加了一行分流。
- 没有跑 `tests/regression/big_probe.py`（要 headless Chrome）。

## 残余风险 / 需用户裁定

1. **P3-3**：`flex: none` 带来的高亮刻度 14 → 15，是否算进「导轨样式不变」的约束——需用户裁定。
2. **P1-2 的修法 (a)/(b)/(c)** 取哪一种——需用户裁定。
3. `container: conversation / inline-size` 隐含 layout containment，`.hg-flowwrap` 成为层叠上下文与 fixed 定位的包含块：`.hg-flow` 自己早有 `contain: layout`（存量），受影响的只有 `.hg-flow` 外、`.hg-flowwrap` 内的 `.hg-rail` 与 `.hg-jumpbtm`（都是 absolute）；它们与会话页外层兄弟的层叠关系要在真页面核一眼（有没有被顶栏 / 输入卡的弹层盖住或反过来）。
4. 直达页只有 200 行、`fillGap` 每次取 200 行：遇到一个回合上千行时，直达落在回合中间（目标行不是回合头）的情形没有专门处理——按现在的刻度口径（`t.at` 是回合第一行）走不到，但如果服务端 `turns` 的 `f` 哪天不指回合头，直达页的页首就没有头、`leadingTurnCut` 会为它一路往前翻到头。记一句，不算发现。

## 好活点名

- `_claimPage` 把「这一趟作不作数」收成一个口（`guard` 的 `claim` / `live` + 投影首行没换），`loadPage` / `fillGap` 共用，在途被快照作废、`close` / `pause` 的清理一处不漏。
- `buildUnits` 的 `used` 跨缺口累积而不是随缺口清——阶段 F 抓到的「后半截与前半截同键、记忆会串」修得准，`v4-jump` 第 4 条变异对照也钉得住。
- `fillGap` 的「到头了或接上左侧就合上、不然变窄留在原位」在多道缺口、相邻缺口下都对，探针三组输入各给出不同的 `gaps` 形状。
- `big_probe.py` 的判据改成直达口径之后反而收紧（等页上限按一页给、`reach` 只认第一个 `older` 事件），没有借改口径放水。
- `test_v4freeze.py` 的逐行对比用不分层的投影当独立参照、dict 全等，不是只比数量。
- 交接文档把「冷启动垫片只存尾窗」「有缺口时重订阅不带 `from`」如实写进了已知限制。

## 自验基线

- **node 定点**（只跑域内 7 个文件，`node --test --test-reporter=tap`）：`tests/js/v4-jump.test.mjs`、`flow-rail.test.mjs`、`conv-model.test.mjs`、`flow-model.test.mjs`、`flow-sub.test.mjs`、`v4-store.test.mjs`、`flow-turn.test.mjs` → **337 过 / 0 败**。
- **转译产物**：`node tools/web-build/build.mjs --check` → 74 个 .jsx 一致。
- **探针**（`.temp/audit_r1/c/`，只读产品源码、不写盘、不联网）：`p1_gap_inner.mjs`（P1-1）、`p2_fillgap.mjs`（六组）、`p3_queue_land.mjs`、`p3d_pad.mjs`、`p4_realign_neargap.mjs`。
- **未运行**：pytest（`test_big_session` / `test_regression_isolated` / `test_js_tooling`）、`big_probe.py`、全量工具链。

---

## 整改情况（主会话，2027-01-02）

整改后的定点：读改动前端源码的 node 测试十四份 504 过；工具链 `analyze` / `lint` / `regress` / `shell` / `guards` 绿（lint 0 错）；
转译产物与源一致（74 个 .jsx）；依赖图 / 脚本清单 / 全局表 / 趋势基线四个快照重刷（依赖图只多了新导入名，趋势基线不变）；
读前端源码的 pytest 守卫七份 97 过、函数长度 13 过。每条新用例带变异对照（改坏一处源码再加载，断言必须红）。

| 条目 | 处置 | 怎么改的 | 量具 |
|---|---|---|---|
| P1-1 | **已修** | 仓库：`V4Store._gapAt(at)`（目标落在哪道缺口里）、`_spliceIntoGap`（页插进缺口的位置，缺口拆两道、哪侧接上合哪侧）；`loadPage`（`v4store.js:495`）「在手里」的判定改为「不小于首行**且不在缺口里**」，取回的页按区间过滤后插进缺口或接在最前面。导轨：`waitStep` 多收一个 `gaps`，`!older && !gaps` 才放弃（`railmodel.js:99`）；`rail.jsx` 把 `snap.gaps` 交给它。排队单：`pendingWant.due(first, gaps)`（`convmodel.js:52`）落在缺口里的也取；展示模型 `out.gaps` 报给视图 | `tests/js/v4-jump.test.mjs` 仓库层七条（插进缺口拆两道、页比缺口宽合上、页里没有目标不动、右边那一行不在不插、插过的那页在手里不取）+ 对照三条（当成在手里不取、左侧那道不记、越过两侧的行不过滤）；导轨链 `flow-rail.test.mjs` `waitStep` 的 gaps 两条 + 对照两条（趟数上限拿掉、有缺口也放弃）；`due(first, gaps)` 一条 + 对照一条 |
| P1-2 | **部分修复：取 (a) 的最小版，视口落点未真机验证** | 仓库快照分支（`v4store.js:222`）：换掉的是带着缺口的直达页、新来的没有缺口（重订阅只拿到尾窗）时记 `snap.jumpBack = firstRowId`；展示模型 `out.jumpBack`；视图 `useLand` 的 effect 不只首屏——每份快照见到 `jumpBack && !loading` 就 `model.jumpTo(jumpBack)`，仓库取到那一页时清掉。**做到的**：用户正在读的那一页不会丢（取回来接在最前面、缺口照登记）。**没做的**：视口位置——页到达后视口停在新尾窗的内容上（前插锚定只保证看着的内容不被推走），不是回到原来读的那一问；要回到原位置得在快照到达前记下视口顶所在的回合、页到达后再跳，没有真页面验证手段（审计也没实测第 5 步）。交用户裁定要不要做 | `v4-jump`「换一份快照」三条（记下 / 没有缺口或新来的自己带缺口不记 / 对照：不记）+「仓库记着要直达回去的那一页时报给视图」 |
| P2-1 | **已修（修法 1）** | `scrolling.gapNear` 只认视口里与视口下方的缺口条（上方的不自动填）；`scrolling.gapFillDue`——同一道缺口（按左边那一行认）填过一页、用户没滚动过就不再填，视图 `useOlder` 用一个 ref 记 `{ after, scrolled }`。修法 2（中间插入补 `scrollTop`）没做：视口上方的不触发之后，页只插在视口里或下方，读着的内容不再被推走 | `tests/js/flow-measure.test.mjs`「视口附近的缺口」一条（范围六种、同一道不连填四种）+ 对照两条（连着填、上方也填、没排上位的按 0 算） |
| P3-1 | **已修** | `fillGap`（`v4store.js:535`）：先查缺口右边那一行在不在，不在就不动缺口、不插、不通知、回 false（与 `_spliceIntoGap` 同口径：行没接上就不许合上）；`v4proto.applyDelta` 的 `row.removed` 分支顺手摘掉 `before >= fromRowId` 的缺口 | `v4-jump`「填缺口：右边那一行已经不在了」+ 对照「也把缺口合上」；「后缀被砍」+ 对照 |
| P3-2 | 已修 | `pendingWant` 的 docstring 改成「只留一个目标；连点的排队在导轨自己那层」；`flow-rail.test.mjs` 同一句注释改准 | — |
| P3-3 | **取 (b)，交用户裁定** | `.fl-rail-t.act i { width: 14px }`（`flow.css:173`）保持原来的渲染——用户约束「你改的导轨，样式没变化吧？我不希望导轨的样式发生改变」优先于「声明与渲染一致」。要接受 15 的话改回一行即可 | 源码钉「高亮的那一枚保持原来的 14 像素」 |
| T-1 | 已修 | 见 P1-1 的量具列 | — |
| T-2 | **补了源码钉，组件级 effect 链没做** | 现有测试台 `react-rig` 的 `useEffect` 是空的、工程里没有 jsdom，导轨的 effect 链在 node 里跑不了；真链路由隔离套件 `big_probe.py` 的导轨直达用例守。补一条「钉在源码上」：fetch 那一步调的是 `model.jumpTo(ticks[k].at)`、`waitStep` 收到 `gaps`、导轨自己不再调 `loadOlder`——改回去会红 | `flow-rail.test.mjs`「导轨点了窗口之外的那一枚」 |
| T-3 | 已修 | `nearGap` 与「同一道不连填」抽成 `scrolling.js` 的纯函数并测（见 P2-1）；`useLand` 的直达分支在视图层，仓库层与展示模型层各有用例（见 P1-2） | — |
| T-4 | 已修 | 注释改准（见 P3-2） | — |

整改带出来的同步：四处写死的变异串 / 源码钉跟着源码换名（`v4-jump` 第 11 条、`flow-rail` 趟数对照、`v4-store` 快照作废对照、
`.act` 的像素）；`timeline.jsx` 的本地 `nearGap` 搬进 `scrolling.js` 后转译产物与依赖图重刷。
