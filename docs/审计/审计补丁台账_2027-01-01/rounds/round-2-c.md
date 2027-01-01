# 对抗审计报告：C 域第 2 轮复审（前端直达与缺口 / 导轨两条 / 量具）

- **轮次**：第 2 轮 · 域 C 复审（只复审第 1 轮各条的修复、修复触到的调用方、整改新补的测试）
- **git 版本**：工作区，相对 `1c7f9c5d`（v4.2.0-a021）；工作区里只有这一批未提交的改动
- **审计日期**：2027-01-02
- **行号基准**：工作区文件当前行号
- **审计方法**：白盒——重读整改改动面（`v4store.js` / `v4proto.js` / `railmodel.js` / `convmodel.js` / `rail.jsx` / `scrolling.js` / `timeline.jsx` / `flow.css` / `turn.jsx` / `convhost.js` / `landing.js` / `measure.js`）与新补的测试，对每条修复写探针调真函数造输入看输出（探针落 `.temp/audit_r2/c/`，只读产品源码、不写盘、不联网；虚拟器排位用 vendor 里的真 `Virtualizer`），跑域内 8 份 node 测试、协议黄金夹具、依赖图 / 转译 / lint 三个只读检查、四个前端守卫的 pytest 定点
- **范围**：不扩大——第 1 轮「已核查无问题」表里的项没有重审，除非某个修复碰到了它

## 结论

**有条件 PASS**。P0 = 0、**P1 = 0**、P2 = 3（都是修复带出来的）、P3 = 2、T = 4（测试侧，按 P2 报、不计修复轮次）。

第 1 轮的两条 P1：P1-1 已修好；P1-2 的「那一页不丢」做到、「视口落点」未修（交裁定的说明属实），但修复本身带出两条 P2——`jumpBack` 那一页取不回来时视图无限重试（每秒约 70 个请求、没有上限）、连续两份快照把 `jumpBack` 冲掉。P2-1 的连填修了，「读着的内容不再被推走」不成立。三条 P2 不阻塞，照修。

## 第 1 轮各条复审

| 条目 | 结论 | 依据（文件:行号 与证据） |
|---|---|---|
| P1-1 目标落在缺口内部时导轨无反应 | **已修好** | `v4store.js:457-461` `_gapAt` 开区间 `g.after < at && at < g.before`；`:499` 「在手里」= 不小于首行且不在缺口里；`:508-509` 页按 `(gap.after, gap.before)` 过滤；`:481-492` `_spliceIntoGap` 拆两道、接上哪侧合哪侧。探针 `p1_gap.mjs (a)~(e)`：边界行 503 / 600 在手里不取、504 / 599 落在缺口里；相邻缺口 `{503,550}`+`{550,600}` 点 560 拆成三道、点 520 落在第一道；插进缺口后 `firstRowId` / `older` / `total` 不动；稀疏页越过两侧的行（500 / 502 / 600 / 603）被过滤；在途期间末尾追加增量页仍作数、快照到达页作废（返回 false、rows 是新快照的）、缺口右侧行被 `row.removed` 砍掉时行不插。导轨链按现行 `rail.jsx:54-65` 的规则驱动（`p1b_rail.mjs`）：直达过头 `older=false` 之后再点缺口里的那一枚 → `fetch(tMid→0) → jump`，一次往返、缺口拆成 `{200,1500}`+`{1502,3001}`；`older=true` 那条路同样 `fetch → jump`。连点两枚落在不同缺口里：A 在途时点 B → B 等一拍 → A 收尾后为 B 直达 → 跳 B（排队在导轨自己的 `wait` 状态，不经 `pendingWant`）。 |
| P1-2 重订阅把正在读的直达页换成尾窗 | **部分修 + 修复带出新问题** | 做到的：换掉的是带缺口的直达页、新来的没有 → `snap.jumpBack = firstRowId`（`v4store.js:227-229`）；视图 effect 见 `jumpBack && !loading` 就 `jumpTo`（`timeline.jsx:194`）；成功路径只发一次、取到后清零不重复（`p2_jumpback.mjs (c)`：1 次 jumpTo、1 个请求、`jumpBack=0`）。带出来的：取不回来时无限重试（新 P2-1）、连续两份快照冲掉 `jumpBack`（新 P2-2）。**交裁定的说明属实**：视口落点没做——页到达后 `useAnchor` 的 `prependShift` 把 `scrollTop` 挪一个新页的量（`timeline.jsx:436-437`），视口停在新尾窗的内容上；`landed` 已为真，落地链不再跑，不会回到原来读的那一问。切走再切回这条路由落地链兜着（`convhost.js:78` 的 `close()` 记的是那一刻页面上画的——快照落定后就是尾窗里的回合），所以切回后回到的是尾窗里的位置、那一页会被取回（垫片带着 `jumpBack`，`p2 (d)`），但视口不上去。 |
| P2-1 滚近缺口自动填：连填 / 推走 | **部分修** | 连填（视口不动）：已修——`scrolling.js:39-41` `gapFillDue` 按「同一道（左边那一行）填过、没滚动过」拦，`timeline.jsx:326-335` 用 ref 记 `{ after, scrolled }`。视口上方不触发：已修——`scrolling.js:22` 下界 `y + 40 >= scrollTop`。「读着的内容不再被推走」：**不成立**——缺口条一露头就在视口里、仍算附近，页插在条下方，视口里条以下的内容被推走一页（新 P2-3）。`atOf` 给 `undefined` 的担心不成立：真 `Virtualizer` 只要渲染过一轮就按估高给位置，不需要「量到」（`p3_virtual.mjs (3)`）。 |
| P3-1 `fillGap` 先删缺口再查右侧行；`row.removed` 不动 `gaps` | **已修好** | `v4store.js:548-549` 先 `findIndex`，`< 0` 直接返回、缺口不动、不通知（`v4-jump`「右边那一行已经不在了」+ 对照）。`v4proto.js:64` 摘 `before >= fromRowId` 的缺口，与行保留判据 `rowId < fromRowId` 是同一条界——探针 `p3_virtual (2)`：`from=550` 两道都摘、`from=551` 留下 `{503,550}` 且 550 在手里；不留两边都不在的缺口（`after < before` 恒成立，`before` 在则 `after` 必在）。 |
| P3-2 排队单注释 | 已修 | `convmodel.js:43-45` docstring、`flow-rail.test.mjs:433` 注释都改成「只留一个目标；连点的排队在导轨自己那层」。 |
| P3-3 `.act i` 的 15 | 取 (b)，属实 | `flow.css:173` `width: 14px`；逐状态算特异性（见「已核查无问题」）：静止 14 不变；峰 / 悬停 / 等历史叠在高亮上都是 `.act i`（173 行、同特异性 (0,3,2)、后声明）胜出 → 14 蓝。峰叠高亮的高度仍是 3（来自 `.peak i`），与改前一致。 |
| T-1 `v4-jump` 没覆盖缺口之后的目标 | 已修 | 37 条；新补各条的对照变异体逐条读过，都是把修复点改回修前的形态（见「测试侧核查」）。 |
| T-2 `rail.jsx:61` 的 effect 链无 node 覆盖 | 部分修，说明属实 | `tests/js/helpers/react-rig.mjs:43` `useEffect() {}, useLayoutEffect() {}` 是空的；工程里没有 jsdom / happy-dom。补的「钉在源码上」（`flow-rail.test.mjs:594-601`）是签名比对式守卫，测试名如实写明，真链路靠隔离套件。 |
| T-3 `nearGap` / `useLand` 直达分支 / `GapBar` 无测试 | 已修（纯函数那一段） | `nearGap` / `gapFillDue` 抽进 `scrolling.js` 并测（`flow-measure.test.mjs:302-340`）。`useLand` 的 `jumpTo` 分支仍在视图层——仓库层与展示模型层各有用例，但没覆盖「取不到」（见 T-2）。 |
| T-4 注释只在相距 20 行时成立 | 已修 | 同 P3-2。 |

## 新发现明细（修复本身带出来的）

### P2-1【已证实】`jumpBack` 那一页取不回来时视图无限重试：没有上限、没有退避；空页路径仓库把 `jumpBack` 清了却不通知展示模型

- **位置**：`web/js/harness/v4store.js:510`（`loadPage`：`if (!add.length || add[add.length - 1].rowId < at) { self.snap.jumpBack = 0; return false; }`——清零但不 `_notify`）、`:506` / `:512` / `:524-526`（失败三处：不清、不通知）、`:505-510`（`loadPage` 不看 `j.broken`，坏页是 `ok + broken + 空页`，走的就是 510 这一支）；`web/js/harness/flow/convmodel.js:246`（`out.jumpBack` 只在 `rebuild()` 里读）、`:132`（收尾只 `publish({ loading: false })`，不重算）；`web/js/harness/flow/timeline.jsx:194`（effect：`jumpBack && !loading` 就 `jumpTo`）、`:208`（依赖含 `loading`）
- **证据**（探针 `.temp/audit_r2/c/p2_jumpback.mjs (b)`、`p4_empty_loop.mjs`，真 `V4Store` + 真 `convModel`，视图那一行照 `timeline.jsx:194` 的规则驱动，带 300 次硬上限）：
  ```
  [ok:false]              视图发起 jumpTo 300 次（撞上限，没有自己停），请求 299 个；jumpBack 仍 = 501
  [r.json() 抛]           同上
  [断网（fetch reject）]  同上
  [stale]                 同上
  [对照：空页（到头）]     视图发起 jumpTo 300 次，请求 299 个；仓库 jumpBack = 0
  p4：第 1 圈之后：仓库 snap.jumpBack = 0 ；展示模型 out.jumpBack = 501
      1.02 秒里：视图发起 jumpTo 71 次、/v4/older 请求 71 个、视图重画 142 次 → 每秒约 70 个请求
  ```
  循环的环：`jumpTo` → `publish({loading:true})` → 取页失败 / 空页 → `done(false)` → `publish({loading:false})` → 视图重画 → effect 见 `jumpBack && !loading` → 再 `jumpTo`。空页那一支仓库已经把 `snap.jumpBack` 清成 0，但展示模型的 `out.jumpBack` 没重算，视图读的是它。失败那几支仓库也不清。夹具里 `fetch` 同步 resolve 时整条环全是微任务（探针卡死、事件循环不让出）；真实节奏下每圈一次往返。
- **后果**：有缺口 + 同页重订阅之后，那一页取不回来——会话回滚后总行数少于那一页的首行号（回滚是常规操作，换代那一拍正好走这条路）、冻结区读坏（`broken`）、后端 500、断网——后端被每秒几十个 `/v4/older` 轰炸，「正在加载更早的内容…」条每圈闪一下（`timeline.jsx:90` 的 `olderBar` 跟着 `loading` 走），CPU 空转，直到取回或刷新页面；空页时永远取不回。
- **修法**：
  1. `v4store.js:510` 清零之后 `_notify({ kind: 'older', snap: self.snap })`；或 `convmodel.js:132` 收尾的 `publish` 一并重读 `store.snap.jumpBack`。
  2. 给 `jumpBack` 的重试加上限：仓库记试过几次（如 2 次），到数就清零并通知；或只在快照落定那一拍要一次，失败即清。
  3. `loadPage` 开头对 `j.broken` 与 `fillGap` 同口径：不动、回 false。
  4. 需用户裁定：这一条按保守判 P2；「有缺口 + 点回滚」是常规操作组合，若认为请求风暴该升 P1，由用户定。

### P2-2【已证实】连续两份快照把 `jumpBack` 冲掉：第一份记了、取回之前第二份到，在途的页被作废，那一页不取回

- **位置**：`web/js/harness/v4store.js:227-229`——`back` 只认「换掉的那份有缺口」，第一份快照（尾窗、无缺口、带 `jumpBack`）被第二份换掉时 `back = 0`，新快照上没有 `jumpBack`
- **证据**（`p2_jumpback.mjs (a)`）：
  ```
  a1 同步连发两份：jumpBack = 0 ；视图发起直达 0 次；那一页的请求 0 个
  a2 页在途时第二份到：快照 2 后 jumpBack = 0 ；页回来后 rows 首行 = 5001、gaps = []（被 revoke 作废）、视图共发起 1 次、为 501 的请求 1 个
  ```
- **后果**：同页重订阅连续两次——两条命令的看门狗相隔不到一次取页往返（`markPending` 每条各自 2 秒后 `realign`）、或重连之后对账那一拍又换代——用户正在读的那一页不取回，回到第 1 轮修复前的样子。条件窄（两份快照间隔 < 一次取页往返）。
- **修法**：`back` 的判定加一支——换掉的那份没有缺口、但带着还没取回的 `jumpBack`，沿用：`!(f.snapshot.gaps || []).length ? ((this.snap.gaps || []).length ? this.snap.firstRowId : (this.snap.jumpBack || 0)) : 0`。

### P2-3【已证实】（纯函数 + 真虚拟器排位；真页面的渲染没看）缺口条一露头就自动填，页插在条下方，视口里条以下的内容被推走一页——「视口上方的不触发之后，读着的内容不再被推走」不成立

- **位置**：`web/js/harness/flow/scrolling.js:22`（`gapNear` 下界 `y + 40 >= scrollTop`：条露出视口顶即算附近）、`:40`（`gapFillDue`：用户滚过 1 像素就解锁再填）；`web/js/harness/flow/timeline.jsx:332-335`（`maybe` 填）、`:436-437` + `scrolling.js:48-49`（`prependShift` 只认前插：中间插入补 0）
- **证据**（`p3_virtual.mjs (5)`，hist = [A 3000 高, 缺口条 48, B 2000, C 2000]，视口 600）：
  ```
  条露出 10px（scrollTop 3038）：nearGap = gap:8001 ；gapFillDue（头一回）= true
  填一页后：B 的 start 3048 → 8648（下移 5600）；prependShift(prevFirst=A) = 0 → scrollTop 不补
  视口 [3038, 3638] 里原先画的是 B 的顶上 590px；现在那一段是新页的 [-10, 590]，B 整个在视口下方 5010px 处
  对照——视口在 B 中段（条在上方）：nearGap = null
  ```
  整改说明（交接文档阶段 I、round-1-c.md 整改表）写「视口上方的不触发之后，页只插在视口里或下方，读着的内容不再被推走」——「插在视口里」恰恰就是把视口里条以下的内容推走。
- **后果**：用户往上滚到缺口条露头 → 自动填一页 → 正在读的那一截被顶出视口（按估高 5600 像素）；再滚 1 像素又解锁一页，直到缺口合上或滚出范围。往下滚到条进入视口后再滚也一样。
- **修法**（需用户裁定取哪一种）：
  - (a) 做第 1 轮的修法 2：填入之后按「缺口右侧那一截此刻排到了多高」补 `scrollTop`（把 `prependShift` 推广成任意锚点），视口里读着的内容不动；
  - (b) 不做锚定：视口里有缺口条时不自动填——`gapNear` 的下界收成「条顶在视口底之下」，露出视口底边就停，要填点条。

### P3-1【推演】`gapNear` 里的 40 与缺口条的真高对不上

- **位置**：`web/js/harness/flow/scrolling.js:22`；`web/style/flow.css:193`（`.fl-gap` 上下 `padding: 12px`）、`:194-202`（按钮 `padding: 4px 12px`、`font-size: 12px`，没有 `line-height`）
- **证据**：按 CSS 推算真高 ≈ 12 + (12px 字、`line-height: normal` 约 16 + 上下 8) + 12 ≈ 48，没真机量。`p3_virtual (5)` 末三行：`scrollTop = 条顶 + 42`（按 48 条还露着 6px）→ `gapNear` 为假。
- **后果**：条还露 8 像素以内时不填，再往上就整条滚出视口——方向是漏填，影响小。
- **修法**：提成带出处的常量（与 `.fl-gap` 的样式放在一起注明），或挂上后量一次。

### P3-2【已证实】`out.jumpBack` 没有像 `out.gaps` 那样带翻译层守卫

- **位置**：`web/js/harness/flow/convmodel.js:244`（`gaps: !sh && ...`）与 `:246`（`jumpBack: (snap.jumpBack || 0)`）
- **证据**：子投影不会带 `jumpBack`（只有 `_onFrame` 的快照分支会设，它要求旧快照有缺口），走不到；只是相邻两行口径不一。
- **后果**：无行为变化。
- **修法**：`jumpBack: !sh && (snap.jumpBack || 0) ? ... : 0`，或注释一句为什么这里不需要。

### T-1【已证实】`flow-rail.test.mjs:558` 测试名过期

- **位置**：`tests/js/flow-rail.test.mjs:558`——「高亮的那一枚做邻居时保持 15」
- **证据**：`.act i` 已改成 14（`flow.css:173`），619 行钉的也是 14；558 这条的断言体没有验 15，只是名字没跟。
- **修法**：名字改成「保持自己的宽（14）」。

### T-2【已证实】`v4-jump`「仓库清掉就跟着没有」给的是假信心

- **位置**：`tests/js/v4-jump.test.mjs:535-545`
- **证据**：测试直接改 `store.snap` 再 `push({ kind: 'older' })`，验的是 `rebuild()` 会重读 `snap.jumpBack`——这是任何 `older` 事件都成立的事。真实路径里 `loadPage` 的空页一支清零后**不发事件**（新 P2-1），这条量具盖不住。
- **修法**：补「`jumpBack` 取不回来（空页 / `ok:false`）之后视图还报不报」——走真 `V4Store`，收尾后断言 `m.get().jumpBack`。

### T-3【已证实】缺「连续两份快照」的用例

- **位置**：`tests/js/v4-jump.test.mjs:407-439`
- **证据**：三条「换一份快照」都是只到一份；新 P2-2 的场景（第二份在页在途时到）没有量具。
- **修法**：补一条：快照 1 → 页悬着 → 快照 2 → 放行 → 断言那一页被取回、`jumpBack` 清零；带对照。

### T-4【已证实】`flow-measure`「视口附近的缺口」只钉了几何范围

- **位置**：`tests/js/flow-measure.test.mjs:302-340`
- **证据**：断言验的是 `gapNear` / `nearGap` / `gapFillDue` 的数；名字后半句「上方的不自动填，会把读着的内容推走」把推走归因到「上方」，没有钉「填入之后视口内容不动」——那是视图层，node 里跑不到（第 1 轮 T-3 的遗留）。新 P2-3 没有量具。
- **修法**：做 (a) 的话把「中间插入补多少」抽成纯函数再测；做 (b) 的话改 `gapNear` 的下界并补对照。

## 已核查无问题

| 项 | 怎么核的 | 结论 |
|---|---|---|
| `_gapAt` 的开区间、边界行在手里、相邻缺口、稀疏页过滤 | 探针 `p1_gap (a)(b)(d)`，每组给出能区分对错的形状（相邻缺口拆成三道、过滤后 rows 不含 500 / 502 / 603） | 正确 |
| 插进缺口后 `firstRowId` / `older` / `total` | 探针 `p1_gap (c)`：`older=false` 不因 `more=true` 翻真，首行与 `total` 不动 | 正确（`total` 是服务端给的全量数，前端三个取页函数都不动它） |
| `_claimPage` 的「首行换了就不作数」对插进缺口那条路 | 探针 `p1_gap (e)`：末尾追加增量（首行不变）页仍作数；快照到达 revoke；右侧行被砍时 `_spliceIntoGap` 返回 0、行不插 | 正确 |
| 页里越过缺口左侧的行被过滤后的 `first > gap.after + 1` | 读 `v4store.js:487-489`：`first` / `end` 取的是过滤后的首末行 | 正确（过滤掉的行不在这道缺口的区间里） |
| `jumpBack` 在 `loadPage` 里的清零点 | `:510` 空页、`:520` 成功两处清；`!j` / splice 返回 0 / catch 三处不清 | 成功路径对；失败路径见新 P2-1 |
| `waitStep` 多收 `gaps`、`rail.jsx` 传 `snap.gaps`（布尔） | 读 `railmodel.js:99-103`、`rail.jsx:59`；`flow-rail.test.mjs:155-178` 两条 + 对照两条 | `!older && !gaps` 才放弃；有趟数上限，目标不在缺口也不在手里时 3 趟后放弃，不会空转 |
| 连点两枚落在不同缺口里（排队单只留一个） | 探针 `p1b_rail (g)` | 排队在导轨自己的 `wait` 状态；`pendingWant` 只收落地链 / 往前翻在途时的那一次，连点不经它 |
| `due(first, gaps)` | 读 `convmodel.js:52-58`；`v4-jump:507-533` 一条 + 对照 | 落在缺口里的也取 |
| 取到之后清零那一拍 effect 不重复 `jumpTo` | 探针 `p2 (c)`：1 次 jumpTo、1 个请求 | 正确 |
| `jumpTo` 期间 `snap.loading` 的几拍 | 读 `timeline.jsx:194` + 探针 `p2 (c)`：在途拍 `loading=true` 不跳；页到拍 `jumpBack=0`；收尾拍 `jumpBack=0` | 不重复 |
| `gapNear` 的 40 与真高 | 按 CSS 推算 ≈ 48，差 8px，方向是漏填 | 记 P3-1 |
| `nearGap` 按虚拟器排位、`atOf` 给 `undefined` | 探针 `p3_virtual (3)` 用 vendor 真 `Virtualizer`：渲染过一轮后从没挂过行也给 `[5000,"start"]`；只在「count 变大、还没人调 `getVirtualItems`」那一拍给 `undefined`，而 `maybe` 的两个触发点都在渲染之后 | 「刚打开时缺口在视口里却不填」不会因 `undefined` 发生 |
| `getOffsetForIndex` 被夹到可滚动范围 | 同上：`start` 超过 `maxScrollOffset` 的被夹小 | 只在「缺口条之后的内容不到一个视口」时发生，那时条本来就在视口里，不是误判 |
| `gapFillDue` 记 `after`：缺口变窄后 `after` 不变 | 读 `v4store.js:554-556`（新缺口 `{after: gap.after, before: add[0].rowId}`）与 `scrolling.js:40` | 同一道拦得住；两道缺口 `after` 不会相同 |
| 「用户滚动 1 像素就算滚动过」 | 读 `timeline.jsx:339` | 属实——滚动中每收尾一拍填一页，配合新 P2-3 就是每滚一下推走一页 |
| `.act i` 14 的 CSS 优先级 | 逐条算：`.fl-rail-t i` (0,2,2) 静止 9；`:hover i` / `.peak i` / `.wait i` / `.act i` 同为 (0,3,2)，`.act i` 在 173 行、最后声明 → 高亮叠峰 / 悬停 / 等历史都是 14 蓝；`.near` / `.mid` 为 (0,5,2) 但 `:not(.act):not(:hover)` 排除了高亮与悬停 | 静止态与改前渲染一致（14）；峰 + 高亮 = 14 蓝、高 3 |
| `row.removed` 摘缺口会不会留两边都不在的 | 探针 `p3_virtual (2)` 五组 | 不会 |
| 转译产物与 `.jsx` 一致 | `node tools/web-build/build.mjs --check` → 74 个一致；不一致时非零退出并列出（读了 `build.mjs:79-86`） | 一致 |
| `tests/js/dep-graph.json` 与实际 import | `python tools/js_dep_graph.py --check` → exit 0 不说话；一致时返回 0、有差异逐字节比出来打印（读了 `js_dep_graph.py:58-101`，另有「文件节点 < 20 不算一致」的空转自检） | 一致（整改只多了 `timeline.jsx` 对 `gapFillDue` / `nearGap` 的导入名） |
| lint 波及本域 | `node tools/js-tooling/run.mjs lint` → 0 错 51 警告，本域文件零条目 | 干净 |
| `v4proto.js` 的 `row.removed` 改动不破协议黄金夹具 | `node web/js/harness/v4proto.js --golden tests/v4_golden/golden.json` → `GOLDEN OK 11` | 不破 |
| 新注释有没有来历坐标、函数长度、生命周期、状态层 | pytest 四份守卫 48 过 | 绿（手段会报的证据只有守卫自己的基线机制，本轮不能改源码、没做变异） |
| `proto()` 辅助挂回路径 | 读 `v4-jump.test.mjs:391-405`：`mutant` 与 `try` 之间只有对象字面量（`mk` 是纯函数），`mutant` 自己的「变异没命中」断言在挂 `V4P` 之前 | 没有漏挂回的路径 |

**测试侧核查——对照的变异体是否真改坏修复点**：`v4-jump` 新补的 8 个对照（当成在手里 / 左侧那道不记 / 越过两侧不过滤 / 坏页当到头 / 右边不在也合上 / 后缀砍不摘缺口 / 不记 `jumpBack` / 排队行不看缺口）、`flow-rail` 两个（趟数上限 / 有缺口也放弃）、`flow-measure` 三个（没排上位按 0 / 连着填 / 上方也填）逐条对了 `from → to`：都是把修复点改回修前的形态（或删掉那一行），断言验的是行为（返回值、rows / gaps 形状、请求次数），不是签名比对。

**空结果自检**：「P1-1 边界无问题」的每一组探针都先给出能区分对错的输出（例：相邻缺口点 560 拆成三道而点 520 落在第一道；稀疏页过滤后 500 / 603 不在 rows 里），且 `v4-jump` 的对照条证明同一批断言在修前形态下会红；`dep-graph --check` / `build --check` 的报错路径都读了（有差异 → 非零退出 + 打印）；守卫四份本轮没做变异，如实记。

## 对第 1 轮报告的更正

- 第 1 轮「已核查无问题」表「山峰的 CSS 优先级」一行把 `.near:not(.act):not(:hover) i` / `.mid:…` 的特异性写成 (0,6,2)，应为 **(0,5,2)**（`:root` + `.fl-rail-t` + `.near` + 两个 `:not()` 各取参数的 (0,1,0) = 5 个类级）。结论不受影响（`:not` 排除了高亮与悬停，规则对那两态不适用）。

## 未覆盖范围

- **真页面**：新 P2-3 的「视口里条以下的内容被顶走」只在纯函数与真虚拟器排位上证实（`prependShift` 给 0、后续单元下移 5600），真页面上虚拟器对「中间插入」有没有别的修正、跳动量多少，没看（本轮不起浏览器）；缺口条真高（≈ 48）是按 CSS 推算的。
- **新 P2-1 的视图层那一行**（`timeline.jsx:194` 的 effect 在 React 提交后真的每次都跑）是读码 + 按规则模拟；仓库层与展示模型层的环（清零不通知、失败不清、收尾必 `publish`）是探针跑出来的。
- **P1-2 的切走再切回**：只按读码推演（垫片带 `jumpBack` 是探针证的，落地链回到尾窗里的回合是读 `reading.js` / `landing.js` 推的），没有端到端跑。
- **后端 `/v4/older`**：只按接口口径用（`ok:false` 404/400、`stale`、`broken`、500），属 A / B 域。
- **pytest**：`test_js_tooling.py`、`test_big_session.py`、`test_regression_isolated.py` 没跑（隔离套件要起子进程 / 浏览器）；`tests/regression/big_probe.py` 没跑。
- **范围外的存量**（不计本轮 P）：`fetch()` **同步**抛出时（CSP `connect-src` 违规、扩展拦截）单飞锁 `_older` 永久挂着——async IIFE 同步进 `finally` 清成 null 之后才被赋成那张已 reject 的回执，之后三个取页函数都只返回它、再不发请求（探针 `p3_virtual (1)`：`loadPage` / `fillGap` / `loadOlder` 恢复 fetch 后再调都返回 false、请求 0 个、`_older` 仍挂着）。写法是基线 `loadOlder` 就有的，这一批的两个新函数沿用。条件极罕见，记残余风险。

## 残余风险 / 需用户裁定

1. **P1-2 的视口落点**（延续第 1 轮）：数据不丢已做到；视口停在新尾窗的内容上，不回到原来读的那一问——本轮核实说明属实，要不要做仍交裁定。
2. **新 P2-1 的等级**：按保守判 P2。「有缺口 + 点回滚（回滚后总行数少于那一页的首行号）」是常规操作组合，会出现每秒几十个请求的风暴；若认为该按 P1 对待，请用户定。
3. **新 P2-3 的修法**：(a) 中间插入补 `scrollTop`，还是 (b) 条进视口就不自动填。
4. **P3-3**：保持 14（已取 (b)），要接受 15 改回一行。
5. 单飞锁在 `fetch()` 同步抛时卡死（见「未覆盖范围」末条）——存量写法，要不要顺手把 `finally` 的清锁改成「赋值之后清」由主会话定。

## 好活点名

- `_gapAt` 用「行号轴连续、不在手里的行只在缺口里」这一条读码事实把判定收成一行，`loadPage` 的三条路（接最前 / 插缺口 / 在手里）共用同一个页过滤，探针在相邻缺口、稀疏页、在途三种变化下都对。
- `_spliceIntoGap` 与 `fillGap` 统一成「行没接上就不许合上」一个口径（右侧不在 → 不插、不合、不通知），`v4-jump` 两条各带对照。
- `pendingWant` 的 docstring、`flow-rail` 的注释把「连点的排队在导轨自己那层」写准了，探针证实导轨确实靠自己的 `wait` 状态扛住连点两枚落在不同缺口里。
- 新补的 19 条测试每条对照都是真变异（改回修前形态），没有签名比对式的水分；`proto()` 辅助把「变异体挂到假 window、用完挂回」写成了 try/finally。
- 整改表对「没做的」写得诚实：视口落点、T-2 的组件级 effect 链、修法 2 没做，都如实登记在遗留——只是「读着的内容不再被推走」这一句说过头了（新 P2-3）。

## 自验基线

- **node 定点**（`node --test`，域内 8 份分两批）：`tests/js/v4-jump.test.mjs`（37 条）、`flow-measure.test.mjs`、`v4-store.test.mjs` → 134 过；`flow-rail.test.mjs`、`conv-model.test.mjs`、`flow-model.test.mjs`、`flow-sub.test.mjs`、`flow-turn.test.mjs` → 239 过；合计 **373 过 / 0 败**。
- **协议黄金夹具**：`node web/js/harness/v4proto.js --golden tests/v4_golden/golden.json` → `GOLDEN OK 11`。
- **工具链（只读）**：`python tools/js_dep_graph.py --check` → 一致（exit 0）；`node tools/web-build/build.mjs --check` → 74 个 .jsx 一致；`node tools/js-tooling/run.mjs lint` → 0 错、51 条存量警告、本域文件零条目。
- **pytest 定点**：`tests/test_function_length.py`、`test_comment_hygiene.py`、`test_lifecycle_guards.py`、`test_state_guards.py` → **48 过**（`PYTHONDONTWRITEBYTECODE=1`、`-p no:cacheprovider`，未设 `FC_TEST_TMP` / `TEMP` / `TMP`）。
- **探针**（`.temp/audit_r2/c/`，只读产品源码、不写盘、不联网）：`p1_gap.mjs`（P1-1 边界 a～e；其 (f)(g)(h) 三段是夹具写错后作废的，结论以 `p1b_rail.mjs` 为准）、`p1b_rail.mjs`（导轨链两条路 + 连点不同缺口）、`p2_jumpback.mjs`（连续快照 / 四种失败 / 空页 / 成功 / 垫片）、`p4_empty_loop.mjs`（空页循环的真实节奏）、`p3_virtual.mjs`（单飞锁同步抛 / `row.removed` 边界 / 真 `Virtualizer` 排位 / 缺口条估高 / 条露头即填）、`dbg_f1.mjs`（调夹具用）。
- **未运行**：全量测试、`test_js_tooling.py`、`test_big_session.py`、`test_regression_isolated.py`、`big_probe.py`、浏览器。

## 整改情况（主会话，2027-01-02）

整改后的定点：`tests/js/v4-jump.test.mjs` 37 → 49 条、`tests/js/flow-measure.test.mjs` 那条改成新范围，读改动前端源码的 node 测试十五份 453 过；工具链五项绿（lint 0 错）。每条新用例带变异对照（改坏一处源码再加载，对应断言必须红）。

| 条目 | 处置 | 怎么改的 | 量具 |
|---|---|---|---|
| P2-1 | **已修**（按 P2 修，等级不升） | `loadPage` 取不回来的收尾统一成 `bail()`，四种失败（`ok:false` / 空页 / 坏页 / 断网与异常）都走它：只在「这一趟就是为 `jumpBack` 取的、凭据还作数」时计数，到 `JUMP_BACK_TRIES = 2` 清零；每次失败都 `_notify({ kind: 'older' })`，展示模型那一拍重算，`out.jumpBack` 跟着清。坏页与 `fillGap` 同口径。第一次失败留着再试一次，第二次清掉——不再无限要 | `v4-jump`：取不回来四种 + 断网（计数、通知两次、只发两次）、第一次失败第二次取到、取不回来的收尾对普通直达不动账、走真仓库 + 展示模型（要了两次就停、`out.jumpBack` 归零、为它发的直达请求恰好两次）；对照五条：不通知（一拍一要、撞上限）、没有上限（第三次还去取）、坏页当到头（不计数不清）、连续快照不沿用、被快照作废的那趟算失败（去掉 `bail` 里的 `c.live()`） |
| P2-2 | **已修** | 快照分支沿用目标：换掉的那份没有缺口、但带着还没取回的 `jumpBack` → 沿用目标与已试次数（审计给的式子） | 「连续两份快照：第一份记下的目标在页取回之前被第二份换掉，目标沿用；在途那趟作废不算失败」+ 对照「不沿用」 |
| P2-3 | **已修，取 (b)** | `scrolling.gapNear` 的下界收成「条顶在视口底边之下」（`bottom <= y`）——进了视口不自动填，要填点它；提前量照旧。(a)「中间插入补 scrollTop」不做：要把 `prependShift` 推广成任意锚点，真页面没有验证手段。注释改准（不再说「插在视口里」） | `flow-measure`「视口下方快进视口的缺口」改成新范围（条顶 1000 / 2200 填、2201 / 999 / 500 / 100 不填；`nearGap` 在视口下方的提前量里挑第一道、进了视口不算、露头一像素不填、滚在顶上照填、没排上位不算、视口高没量出来不算）+ 对照四个：露头就填 / 提前量拿掉 / 没排上位按 0 算（视口高 0 的形态）/ 连着填 |
| P3-1 | **随 P2-3 消失** | 下界改成视口底边之后，那个 40 不再存在 | — |
| P3-2 | 已修 | `out.jumpBack = (!sh && snap.jumpBack) || 0`，与 `out.gaps` 同口径 | 走真仓库那条 |
| T-1 | 已修 | 测试名改成「保持自己的宽（14）」 | — |
| T-2 | 已修 | 补「走真仓库 + 展示模型：…两次之后 `out.jumpBack` 归零、不再要」+ 对照 | — |
| T-3 | 已修 | 补「连续两份快照」+ 对照 | — |
| T-4 | 已修 | 取 (b)：`gapNear` 下界改、补对照（见 P2-3） | — |
| 残余 5（单飞锁在 `fetch()` 同步抛时永久占住，存量） | **顺手修了** | 三个取页函数都走 `V4Store.prototype._single(run)`：清锁挂在回执上（`p.then(clear, clear)`），fetch 同步抛时不会被那张已拒绝的回执永久占住。原先想把 `fetch` 包进已落定的 promise，请求会晚一个微任务、七条夹具假设「`loadOlder()` 返回时请求已发出」——撤销，换成这个根因修法 | `v4-jump`「fetch 同步抛出（CSP 违规、扩展拦截）不会把单飞锁永久占住：这一趟当没取到，之后照常发请求」+ 对照（去掉 `p.then(clear, clear)`） |

沿用交裁定的：P1-2 的视口落点（第 1 轮遗留，直达回去取了、视口停在新尾窗的内容上）；P3-3 保持 14。真页面没看（`gapNear` 的几何范围在纯函数上钉，虚拟器对中间插入的行为第 1 轮 T-3 已列遗留）。

测试侧自己带出来的三处（记进交接文档「量具同步」）：走真仓库的两条原先用真定时器等拍——`world()` 装的是假时钟，永远等不到，改成 `w.c.advance(0)`；三处断言的期望写错（目标清掉之后再调只是普通直达、为它发的直达请求要按 `before` 数、滚在顶上时下方提前量里的缺口照填、没排上位的对照要换成视口高 0 的形态）。
