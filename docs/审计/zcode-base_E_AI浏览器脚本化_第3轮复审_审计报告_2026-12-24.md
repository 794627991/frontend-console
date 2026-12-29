# 对抗审计报告（第 3 轮复审·限范围）：第 4 步 E（AI 浏览器脚本化增强）

- **git 版本**：`00e3733bedbf42577a573e44d55b76f222431ccc`（v4.1.0-a802，ZCode 换基座第二阶段收口）
- **审计日期**：2026-12-24
- **行号基准**：工作区，相对 `00e3733b`，未提交改动（`src/harness/ai_browser_script/`、`tests/js/ai-browser-worker.test.mjs` 均为未跟踪文件）。行号取自复审读稿时的工作区文件：
  `worker.cjs` 809 行、sha1 `3220f648cf61c9e7c51b2b98c2e0215cbf841492`、最后修改 09:22:53；
  `ai-browser-worker.test.mjs` 09:35:57；`driver.py` 09:38:44。收尾时复核三者指纹未变。
  「修前」指实施方备份 `D:\AI_PROJECT\test\zcode-stage-e\scratch\worker.before_r2.cjs`（722 行，与第 2 轮报告引用的行号 `:597` / `:602` / `:614` / `:624` / `:634` / `:661` 逐一对得上）。
  工作区同时有 A-1 / A-2 / A-3 的在途改动，不在本报告范围。
- **审计方法**：白盒只读 + 一步探针实跑（任务指令授权）。逐行读现版本 `worker.cjs` 全文、修前备份的桥接函数、实施报告第 10 / 11 节、
  第 1 / 2 轮报告、实施方归档的 5 份探针源码与全部输出、测试第 14~19 条的断言与对照；**亲自复写 8 个只读探针**（纯 `node:vm` 与真运行器各半）。
  **未运行任何产品测试（pytest / node --test）、未起浏览器、未联网、未碰 git**。
- **运行环境**：Node `v24.19.0`、V8 `13.6.233.17-node.51`（本机唯一的 node）。运行器探针带产品同款开关
  `--experimental-vm-modules --disable-warning=ExperimentalWarning --max-old-space-size=256`，**未带 `--permission`**（探针要 `require` 运行器文件，该开关会拒读）。
- **落盘**：探针与输出全部在 `D:\AI_PROJECT\test\zcode-base-audit-e-r3\`（探针自报 `cwd` / `tmpdir` / `TEMP` / `TMP` 都在该目录内，见每份输出首行 `[self]`）。
- **范围**（任务指令限定三件事，未扩大）：
  1. P1-1R 的否定是否成立；实施方探针有没有自证陷阱；
  2. 纵深加固有没有新洞（格式化回调的参数、微任务时序、内建引用记录点、JSON-only 边界）；
  3. 实施报告第 11 节的声明对账，含它自报的两处复审事实不符。
- **基准**：`docs/规范/审计规范.md`（§7 复审协议）；`AGENTS.md`。

## 结论

**P0 0 条、P1 0 条、P2 3 条（其中 2 条是文档类，不计修复轮次）、P3 2 条。判 PASS。**

三件事的答复：

1. **P1-1R 的否定成立。** 修前备份上复审的一步探针原样复跑，结果与实施方归档逐字一致：① `[[null,"script.js","threw ReferenceError"]]`、② `[]`；
   宿主帧（`start` 之后的 `evalmachine` / `runInContext` / `execute` / `run`）的 `getFunction()` / `getThis()` 全部 `undefined`。
   **实施方探针没有自证陷阱**：修前备份里 `prepareStackTrace` 出现 0 次，探针里脚本设的回调确实生效（`typeof new Error().stack` 是 `object`）。
   同一进程里造一条「没有严格函数挡着」的宿主调用链，这套读栈手段报得出 `fn:FOREIGN`——手段有效。
   **但实施方对「为什么没漏」的机制表述是错的**（见 P2-2）：不是「只对当前帧返回值」，而是「从第一个严格模式函数帧起全部截断」。
   结论不变，依据要换。

2. **纵深加固没有新的 P0 / P1。** 锁的 13 种正向写法全不生效；主上下文设 4 种回调 + 开 source maps + 清成 `undefined`，沙箱读栈全是字符串、宿主回调被调 0 次；
   `stackFormat` 对假帧抛 `TypeError` 不污染、不调 `name` / `message` 的取值函数；定时器回调 / 续体 / `toJSON` / 读脚本自己抛的错都在微任务栈上；
   脚本换掉 17 个内建方法与 3 个全局（带手段自检）没有一个在含运行器帧的栈上被调；`__proto__` 作为普通键透传、顶层 `type` 伪造不了。
   **新发现一处声明缺口（P2-1，无能力泄漏）**：`ownData` 对 Proxy 会触发脚本的 `getOwnPropertyDescriptor` trap，脚本代码因此能在宿主调用栈上执行——
   文件头说「时刻只留两个」，实际有三个；但该时刻拿不到任何宿主函数（已实测）。

3. **两处事实更正实施方都对，第 2 轮复审的两处表述都不对。** 主上下文默认值是内建函数 `ErrorPrepareStackTrace`（数据属性，可写可配），不是 `undefined`、不是 accessor；
   取用规矩是「按错误对象创建时所在 context 的 `Error` 取，不是函数就退回主上下文的」，不看子类、不看 `constructor`、不看读栈的人。
   第 11 节其余声明逐条对上，另有两条与实测不符（P2-2、P2-3），都是文档类。

---

## 三件事的明细

### 一、P1-1R 的否定

**复跑结果**（探针 B，`b_probe.cjs <worker 路径>`；修前 / 现版本各一遍，原始输出见文末）：

| 用例 | 修前备份 `worker.before_r2.cjs` | 现版本 `worker.cjs` |
|---|---|---|
| B1-① 同步段（复审原脚本） | `[[null,"script.js","threw ReferenceError"]]` | `[]` |
| B1-② 定时器回调里（复审原脚本） | `[]` | `[]` |
| B2-K 回调生效了吗 | `function / object`（脚本的回调在跑） | `function / string`（跑的是锁定的那个） |
| B2-A 同步段逐帧 | 第 0 帧脚本函数 `fn:sandbox`；`start`、`evalmachine.<anonymous>`、`runInContext`×2、`execute`、`run`、探针两帧全 `undefined` | 栈不是帧数组而是字符串 |
| B2-C 定时器回调逐帧 | `hunt` 是 `fn:sandbox`；`tick`、`execute`、`run` 全 `undefined` | 同上 |
| B2-S 脚本自己写 `"use strict"` | 连第 0 帧也 `undefined` | 赋值抛 `TypeError` |

- 修前 ① 里那一项是脚本自己的 async 函数帧：原脚本的过滤条件是 `f.constructor === Function`，async 函数的构造器是 `AsyncFunction`，过滤不掉，于是留下了它；
  它的两级 `constructor` 是沙箱的 `Function`，`'return process'` 在沙箱里跑，抛沙箱的 `ReferenceError`。与实施方判定一致。
- **手段自检**（探针 B3 / A3-Y11）：同一进程里让一个非严格宿主函数直接调非严格沙箱函数，`hostNonStrict | fn:FOREIGN`；
  主 context 的读栈者也能拿到沙箱 context 的非严格外层函数。读栈手段对「没墙挡着」的跨 context 帧会报。

**真实规则**（探针 A / A2 / A3，纯 `node:vm`，共 40 个调用形态）：

| 情形 | 外层帧的 `getFunction()` | 证据 |
|---|---|---|
| 非严格读栈函数 ← 非严格外层（同脚本） | 返回函数 | A-T1、A3-Y1、A3-Y7 |
| 非严格读栈函数 ← 非严格外层（**不同脚本**、命名函数、方法、箭头、类外的 generator、async、bind / Proxy 包装） | 返回函数 | A2-X1、X2、X5、X6 |
| 非严格读栈函数 ← **严格**外层 | 从严格那一帧起（含）全 `undefined` | A3-Y2、Y5、Y8、A2-X6 classMethod |
| **严格**读栈函数 | 连第 0 帧也 `undefined` | A3-Y3、Y4、Y6、探针 B2-S |
| 主 context 读栈 ← 沙箱 context 的非严格外层 | 返回函数（`fn:FOREIGN`）——**跨 context 不是过滤条件** | A3-Y11、探针 B3 |
| 沙箱读栈 ← 主 context 的非严格宿主函数（中间隔着 node:vm 严格的 `runInContext`） | `undefined` | A2-X8f、A3-Y9、Y10 |

即：**V8 13.6 在第一个严格模式函数帧处截断函数暴露**。修前版本没漏，是因为脚本紧邻的 `fc.start` / `fc.tick`（沙箱六段首行 `'use strict'`）、
node:vm 的 `runInContext`、宿主的 `execute` / `run`（`worker.cjs` 首行 `'use strict'`）都是严格函数——三层墙。
`getThis()` 同规则（A2-X8a：宿主对象的方法，`this` 本应是宿主对象，交回 `undefined`）。

**适用范围**：以上只在 `v24.19.0` / `13.6.233.17-node.51` 上实测，本机没有别的 node。但**加固后的保证不依赖这条规则**——锁之后 CallSite 对象进不了沙箱，
`Object.defineProperty` 不可写不可重配是标准语义。这条规则只解释「修前为什么没漏」，以及为什么文件头 `:25` 那一行 `'use strict'` 比注释写的更要紧。

### 二、纵深加固的绕法

| 面 | 结果 | 证据 |
|---|---|---|
| 锁·正向（赋值、严格赋值、`defineProperty`、定义 accessor、`Reflect.defineProperty`、同值重定义、`delete`、换 `Error` 的原型、子类上设、换全局 `Error`、`captureStackTrace` 到普通对象、`bind`、Proxy 包 `Error`——共 13 种写法；另 7 种内建错误子类、脚本自己写严格模式） | 全部不生效，`new Error().stack` 都是字符串；`setPrototypeOf(Error, …)` 能成但 V8 读的是自有锁定属性 | C-1 |
| 锁·反向（主上下文设「交回宿主对象 / 帧数组 / 带方法的陷阱对象 / `undefined`」、开 source maps、清成 `undefined`） | 沙箱读栈全 `string / no hostBox`，宿主回调被调 **0** 次 | C-8 |
| `stackFormat` 的参数（脚本直接调它） | 假帧（Proxy / 普通对象 / 无原型 / `null` / 不传）全抛 `TypeError`，之后的真实栈没被污染；`name` / `message` 的取值函数与 `toString` 一次没被调 | C-2 |
| `siteToString` 的取样点 | 取样时上下文里没有脚本代码；脚本调 `Error.prepareStackTrace` 塞假帧不顶替 | C-2、测试第 16 条 |
| V8 的 `CallSite.prototype.toString`（Proxy receiver、Proxy 函数、`name` 取值函数、原型是 Proxy 的 receiver） | trap 0 次、getter 0 次 | P-4 |
| 微任务时序 | 定时器回调、续体、`toJSON`、读脚本自己抛的错的 `stack` / `message`：栈上只有 `script.js` / `fc-sandbox.js` | C-3b、C-3c、C-3e |
| 内建引用记录点（换掉 `JSON.parse/stringify`、`Promise.prototype.then/resolve/reject`、`Map.prototype.get/set/delete`、`Array.prototype.push/splice/map/join`、`Date.now`、`Number.isInteger`、`Error.captureStackTrace`、`Object.getPrototypeOf`、`Object.getOwnPropertyDescriptor`、`globalThis.JSON/Date/String`） | 运行器照常完成；换上的函数没有一个在含 `worker.cjs` / `node:vm` 的栈上被调。**手段自检**：同一脚本在同步段里 `selfCheck: "node:vm<node:vm"`，说明检测手段报得出运行器帧 | C-4、C-4b、Q-4 |
| JSON-only 边界 | 参数上的取值函数 / `toJSON` 只在脚本调用链上跑；后端收到的请求原型是宿主 `Object.prototype`；`__proto__` 是普通键、顶层 `type` 伪造不了；循环引用 / BigInt / `ownKeys` 抛错 / 取值函数抛错都报「参数转不成 JSON」，之后运行器照常 | C-5 |
| `caller` 链 | 非严格函数被严格函数调用时读 `caller` 抛 `TypeError`；隔一层的读是 `null`；`globalThis.__start.caller` 抛 `TypeError` | C-7、Q-1、Q-1b |
| `unhandledRejection` 监听器 + 脚本的 Proxy | **脚本代码在宿主调用栈上执行**（见 P2-1）；该时刻拿不到宿主函数 | P-1、Q-1 |
| 脚本超时 + `Error.prototype` 原型链上预埋 Proxy | Node 读超时错的栈时 trap 被触发（纯 vm 同调用序列复现，见 P2-1）；对最终交回的 `sync-loop` 文案没有影响 | P-2、Q-3 |
| 语法错误路径 | `new vm.Script` 抛的 `SyntaxError` 是主 context 造的，读它的栈走主上下文的回调、不进沙箱（见 P2-3） | P-3 |

### 三、两处事实更正的裁决（探针 D，纯 `node:vm`，原始输出见文末）

| 争点 | 第 2 轮复审报告 | 实施报告 | 实测 |
|---|---|---|---|
| 主上下文默认值 | 建议锁成 `undefined`（言下之意默认就是） | 内建函数 `ErrorPrepareStackTrace` | **实施方对**：`typeof=function name=ErrorPrepareStackTrace`，自有属性 `writable:true enumerable:false configurable:true data:function`；新 vm context 里属性 **ABSENT**（`in Error` 也是 false） |
| 更新机制 | 「isolate 级、只经 accessor 的 setter 更新」 | 「普通数据属性，赋值不走什么 setter」 | **实施方对**：D1 是数据属性；D4e 里把它手工定义成 accessor 时行为才不同 |
| 取用规矩 | （未给） | 「错误所属那一套 `Error` 上是函数就用，不是函数就退回主上下文的那一个」 | **实施方对**：D5a 宿主造的错拿到设了回调的沙箱里读 → `string`、沙箱回调 0 次；D5b / D5c 沙箱造的错拿到宿主或不设回调的沙箱里读 → `object`、沙箱回调被调；D6 子类静态回调、`constructor` 换成带回调的函数 → 全 `string`；D4a / D4c 退回的是主上下文的属性，别的沙箱设了不算数；D4b / D4d 主上下文也不是函数就用 V8 默认格式化 |
| 「锁成 `undefined`」够不够 | 建议这么修 | 留着反向通道 | **实施方对**：D4a 沙箱锁 `undefined`、主上下文设回调 → 沙箱拿到 `object`、主上下文回调被调 1 次；C-8 锁沙箱函数 → 0 次 |

补充一条两份报告都没写的：格式化结果缓存在错误对象上（D8：同一个错读两次栈，回调只被调 1 次，换了回调也不重算）。

---

## 发现明细

### P2-1【已证实】`ownData` 对 Proxy 会触发脚本的 trap：文件头「时刻只留两个」与「不读错误对象上的取值函数」各有一个缺口（无能力泄漏）

- **位置**：
  - `src/harness/ai_browser_script/worker.cjs:766-768`（宿主版 `ownData`，`Object.getOwnPropertyDescriptor(o, k)`）、`:801-804`（`unhandledRejection` 监听器，`:803` 调两次）
  - `worker.cjs:80-83`（沙箱版 `ownData`，沿原型链）、`:85-92`（`stackFormat`，`:86` 调它）
  - 声明处：`worker.cjs:17-18`（「宿主在它自己的调用栈上直接执行沙箱代码的时刻只留两个：脚本的同步段，和错误栈的格式化」）、`:22`（「也不读错误对象上的取值函数」）；
    同一声明在 `tests/js/ai-browser-worker.test.mjs:6-8`
  - 实施报告：`impl_E_aibrowser_script.md:741`（「文件头红线 1 改写成如实的口径：时刻只有两个」）、`:752`（「宿主现在不把沙箱对象当 receiver / 参数去触发 trap（`ownData` 只读自有数据属性……）」）
- **证据**：
  - (a)【已证实】探针 P-1 / Q-1：脚本 `Promise.reject(proxy)` 不接住（`proxy` 的 handler 带 `getOwnPropertyDescriptor` trap），脚本正常 `return 'script-done'`。
    监听器 `ownData(e, 'message')` 对这个 Proxy 取描述符，trap 被调 **2 次**，trap 里读到的调用栈是
    `script.js<script.js<script.js<?<worker.cjs<worker.cjs<node:events<promises<promises<promises`——宿主 `worker.cjs` 两帧在栈上。
    对照：reason 是普通对象或无 trap 的 Proxy 时，日志正常（`plain-object` / `silent-proxy`）；reason 的原型链上是 Proxy 而 `message` 自有时，原型上的 trap 不触发（宿主版 `ownData` 只看自有属性）。
  - (b)【推演，条件链完整且同调用序列已在纯 vm 上实测】探针 P-2：脚本同步段 `delete Error.prototype.name; Object.setPrototypeOf(Error.prototype, proxy); while (true) {}`。
    超时异常是沙箱 context 造的（宿主里 `instanceof Error` 为 false）→ Node 在抛出前读它的 `.stack`（沙箱里设的计数回调记到 `sandbox-format-called:3`）→ 走锁定的 `stackFormat` →
    `ownData(e, 'name')`：`name` 不是自有、`Error.prototype.name` 已删、走到 Proxy → trap 被触发（`hits: ["trap:name"]`）。
    真运行器上 trap 是否触发不可直接观察（沙箱随超时不可达）；同调用序列的纯 vm 复现里可达。真运行器上五个变体（计数 / 抛错 / 改 `name` / 改 `prepareStackTrace` / 对照）都正常交回 `sync-loop`（Q-3）。
  - (c)【已证实】该时刻拿不到宿主函数（Q-1，在监听器栈上的 trap 里）：`trap.caller` 抛 `TypeError`；内层函数的 `caller` 为 `null`；`callee.constructor.constructor('return process')` 抛 `ReferenceError`；
    `new Error().stack` 是字符串、`Error.prepareStackTrace` 仍是函数；`process` / `require` / `Buffer` 全 `undefined`；trap 的 `this` 与参数都是脚本自己的对象。
    宿主版 `ownData` 对 trap 抛错有 `try/catch`（P-1「trap 抛错」→ 日志是空串，不崩）。
- **后果**：脚本代码能在文件头没列出的时刻（未接住的 rejection）、或在「格式化」这个已列出的时刻里、于宿主调用栈上执行。**实测拿不到任何宿主对象或函数，红线 1 本身仍成立**；
  正常脚本不触发；刻意构造的脚本只是让自己的 trap 在宿主栈上空跑一遍。说不清用户会看到什么错误现象——按审计规范「P1 必须能说清用户会看到什么」降为 P2。
  这是本轮加固新写的声明与实现不符（不是回归：修前监听器直接读 `e.message`，连原型上的取值函数都会触发；修后收窄到只剩 Proxy）。
- **修法**（三选一，需用户裁定）：
  1. 监听器：`e` 是 Proxy 时不读属性——Node 的 `util.types.isProxy(e)` 能可靠判定（内建模块，`--permission` 下可 `require`），`worker.cjs:803` 前加一道；
  2. `stackFormat` 的 `ownData`（`:80-83`）改成只认自有数据属性、不走原型链：超时错的 `message` 是自有的，`name` 取不到就用默认的 `Error`，输出不变；
  3. 改声明：把 `:17-18` 改成如实的口径（时刻有三个，第三个是「宿主读一个未接住的 rejection 的说明」，并写明该时刻拿不到宿主函数的依据是严格模式那一行），`:22` 补一句「Proxy 的 trap 除外」。
  建议至少 1 + 2：改代码比改声明稳。

### P2-2【已证实】（文档类，不计修复轮次）实施报告把「修前为什么没漏」的机制写错了：不是「只对当前帧返回值」，而是「从第一个严格模式函数帧起截断」

- **位置**：实施报告 `impl_E_aibrowser_script.md:535-537`（11.1 第 1 条：「`CallSite.getFunction()` / `getThis()` **只对当前帧（读 `.stack` 的那个函数自身）返回值**，其余帧……一律 `undefined`」）、`:564-565`、`:600`；
  同一表述写进了测试注释 `tests/js/ai-browser-worker.test.mjs:621`，并被固化成断言 `:627-628`。
- **证据**：探针 A / A2 / A3（上面「真实规则」表）。A3-Y1：非严格读栈函数 ← 非严格外层 `sloppyOuter`，外层返回 `fn:SAME-REALM`；
  A2-X1：外层在另一个脚本里（`S1.js` 的 `outerX`），照样返回；A3-Y11：跨 context 的非严格沙箱函数被主 context 读栈者拿到（`fn:FOREIGN`）。
  实施方的逐帧实测（11.3 的 A / C）没有错，只是那两组里外层帧恰好都是严格函数或顶层帧，看不出区别。
- **后果**：文档与测试注释对防线依据的描述失实。真正的依据是「桥接函数与宿主都是严格模式」——这一行已被测试第 19 条钉住，但那条注释写的理由只有 `caller`。
  断言 `:627-628` 把本版本 V8 的行为写成了预期：换一个 V8 行为不同的 node 版本会在「锁去掉」的对照上假红，而那不是运行器坏了。无用户可见后果。
- **修法**：更正 11.1 与测试注释；在 `worker.cjs:25` 或测试第 19 条的注释里补一句「严格模式这一行同时也是错误栈帧 API 的墙」；
  `:627-628` 两行加注「记录本版本 V8 的行为，不是产品保证」或改成不断言 `fns`。

### P2-3【已证实】（文档类，不计修复轮次）实施报告说语法错误的错「是 V8 在沙箱上下文里造的」，实测是主上下文造的；「可达路径两条」实际只有超时那一条

- **位置**：实施报告 `impl_E_aibrowser_script.md:807-811`（11.8 第 2 条）；对应代码 `worker.cjs:636-650`（`syntaxError`）、`:680-686`。
- **证据**：探针 P-3：`new vm.Script(语法错误的脚本, { filename, lineOffset, importModuleDynamically })`（与运行器同款、不传 `context`）抛的错，在宿主里 `e instanceof Error === true`、
  `Object.getPrototypeOf(e) === Error.prototype` 为 false 是因为直接原型是 `SyntaxError.prototype`、`e.constructor === Error` 为 false 同理；读它的 `.stack` 时**主上下文**的回调被调 1 次、沙箱回调 0 次。
  「栈帧都是 V8 / Node 造的，没有脚本的函数」对超时路径也不成立——脚本正死循环，栈里有它自己的帧（只是 V8 的 `CallSite.toString` 不碰它，P-4：trap 0 次）。
- **后果**：文档失实；对安全结论没有影响（这条路径比声明的更安全，根本不进沙箱）。真正会调沙箱 `stackFormat` 的宿主路径只有脚本超时（P-2）。
- **修法**：把 11.8 第 2 条的「两条」改成「一条（脚本同步段超时）」，语法错误那一条删掉或改注「主上下文造的错，读栈不进沙箱」。

### P3-1【已证实】沙箱内部不在桥接点上的几处用的是内建的当前值：脚本换掉之后伤的是脚本自己（结束消息丢掉、挂到预算），不在宿主栈上

- **位置**：`worker.cjs:242`（`finish` 里 `JSON.stringify(value)`，而 `send` / `fc.call` 用的是记下的 `stringify`）、`:606`（`addTimer` 里 `S.timers.push(t)`）、
  `:132`（`safeStringify`）、`:135-141`（`scriptStack` 的 `String` / `push` / `join`）、`:121`（`isRe`）、`:159-162`（`cap` 的 `Math` / `Number`）、`:537`（`waitForTimeout` 的 `Date.now()`）
- **证据**：C-5 第二条（脚本把全局 `JSON.stringify` 换成返回 `'{'` 的函数，自己的结束消息 `result` 成了 `"{"`）；C-4 第一次（换成返回 `0` 的函数，`result: null`）；
  探针 C 第一组最初一版（脚本换掉 `Array.prototype.push`，`addTimer` 不再登记定时器，promise 永远 pending，直到探针超时）。
- **后果**：只有脚本刻意破坏内建才触发，结果是「脚本不出声 / 预算用完」而不是一句清晰的说明。这些函数都跑在脚本的调用链或微任务栈上，没有宿主帧，不是安全问题。
- **修法**：`:242` 改用记下的 `stringify`；`:606` 改用记下的 `push`。其余在脚本调用链上，可不改。

### P3-2【已证实】锁定的那个属性是 `enumerable: true`

- **位置**：`worker.cjs:93`（`Object.defineProperty(Error, 'prepareStackTrace', { value: stackFormat, writable: false, configurable: false })` 没写 `enumerable`，沿用了 `:77` 赋值创建时的 `true`）
- **证据**：C-1：`prop: function/false/false/true/…`（依次是类型 / 可写 / 可重配 / 可枚举）。主上下文的默认值是 `enumerable: false`（D1）。
- **后果**：`Object.keys(Error)` 里多一个键；无行为影响、无安全影响。
- **修法**：`:93` 补 `enumerable: false`。

---

## 需用户裁定

1. **P2-1 的定级**：本报告按审计规范「说不清用户会看到什么 → P2」判。若用户认为「安全边界的完备性声明与实现不符」本身即 P1，可上调——
   本报告不替用户上调的依据是：红线 1 的保证本身（拿不到任何宿主函数）经实测仍成立，不符的是红线 1 里那句论证性的「只留两个」。
2. **P2-1 怎么修**：改代码（上面修法 1 + 2）还是只改声明（修法 3）。
3. **测试 `:627-628` 那两行**：保留（记录本版本 V8 行为）还是去掉 / 改注。它把平台行为写成了预期。
4. 沿前两轮、本报告不替用户定的两条：P1-1 / P1-1R 是否按 P0 对待；同进程同 isolate 的固有局限（实施报告 11.8 第 1 条，信息泄漏）是否值得拆进程。

---

## 与第 2 轮报告的对账

| 条目 | 对账 | 依据（本轮读到的 / 跑到的） |
|---|---|---|
| P1-1R（推演）`CallSite.getFunction()` 取宿主函数 | **不坐实，撤销**（本机） | 探针 B 修前复跑 `[]` + 一帧脚本自己的；逐帧宿主帧全 `undefined`；手段自检 B3 报得出无墙的宿主帧 |
| P1-1R 的修法 1（锁成 `undefined`） | **复审建议有误，实施方已证伪并改法** | D4a：锁 `undefined` 时主上下文的回调会被调；C-8：锁沙箱函数 0 次 |
| P1-1R 修法依据「isolate 级、只经 accessor 的 setter 更新」「默认 `undefined`」 | **两处都不对** | D1 / D2 / D4e |
| P2-1R（测试类）没有用例验「脚本自造的错栈帧交不出宿主函数」 | **已修** | 测试 `:550-570` 四个时机的行为断言 + 对照（定时器回到运行器栈 → `timer: true`）；`:572-629` 正向 / 反向 / 两道对照；`:631-659`；`:738-757` |
| P3-1R `_runner_died` / `_Retry` 没有「一步都没做」的守卫 | **已修** | `driver.py:485-486` `if why == "option" and not w.seen: raise _Retry()`；`:201-209` `take()` 只在取到消息时置 `seen`；`:508-514` `_budget_out` 同用 |
| 守卫口径不对称（`web/js`、`electron` 不收 `.cjs` / `.mjs`） | **已修** | `tools/js-tooling/fn-length.mjs:34-38` 三处同一个 `EXT`（`src` 不收 `.jsx`），`:94` `.cjs` 按脚本 / `.mjs` 按模块；`tests/test_function_length.py:371-391` 新用例是真调扫描器、断言精确值、超线要红 |
| 残余风险 4：`Function.prototype.caller` 没注释、没测试 | **已修**（注释 + 钉住）；且本轮实测墙有效 | `worker.cjs:25-26`；测试 `:738-757`；Q-1：宿主栈上的 trap 读 `caller` 抛 `TypeError` / `null` |
| 残余风险 4 点到的 Proxy trap receiver | **实施报告判「不触发」，与本轮实测不符** | P-1 / Q-1：Proxy 作为 reason 传进 `ownData` 会触发（P2-1） |
| 残余风险 4 点到的 `toJSON` / `toString` 的 `this` | 核实无问题 | C-5、测试第 18 条：只在脚本调用链上 |
| P2-7 打包、P3-13 设计 §4.12、基线混入并行块差异 | 未动（按用户令 / 待用户定），同前 | 实施报告 11.5、11.8 |

## 对第 2 轮结论的更正

- **第 2 轮 P1-1R 的推演第 3 步在本机 V8 上不成立**，该条撤销。第 2 轮自己写明「撤销条件：两条都返回 `[]` 即撤销」；实测 ② 是 `[]`，① 多出的一帧是脚本自己的函数（原脚本的过滤条件滤不掉 async 函数）。
- **第 2 轮给的修法依据错了两处**（默认值不是 `undefined`；不是 accessor / isolate 级 slot），照它修会把反向通道留下来。实施方用探针发现并换了修法，是对的。
- **第 2 轮残余风险 4 的判断（「`caller` 交不出严格模式的调用者」）实测成立**，但同一个事实还有第 2 轮没写到的作用：它也是错误栈帧 API 的墙（P2-2）。
- 第 2 轮「未覆盖范围」里写「`caller` / `callee`、Proxy trap 的 receiver、`toJSON` 的 `this` 未实跑」——本轮补跑了：`caller` 与 `toJSON` 无问题，**Proxy trap 有一条可达**（P2-1）。

## 实施报告第 11 节声明对账

| 声明（位置） | 对账 | 依据 |
|---|---|---|
| 11.1-1 一步探针修前 ① ②、修后 ① ② 的输出（`:533`、`:567-575`） | **一致** | 探针 B 修前 / 现版本，逐字 |
| 11.1-1「① 里唯一那一项是脚本自己的帧」（`:534`） | **一致** | B2-A 第 0 帧 `fn:sandbox` |
| 11.1-1「`getFunction()` / `getThis()` 只对当前帧返回值」（`:535-537`） | **不符** | P2-2 |
| 11.1-1「第 3 步在 Node 24.19.0 上不成立」（`:535`） | **一致**（仅此版本） | 探针 A / B |
| 11.1-2 锁 `undefined` 留反向通道、锁沙箱函数两个方向都堵（`:538-540`） | **一致** | D4a、C-8、测试第 15 条对照 |
| 11.2「修后连脚本自己的帧也拿不到了……迭代的是字符」（`:575`） | **一致** | 现版本 B2-A：栈是字符串 |
| 11.3 A–J 修前 / 修后输出（`:584-593`、`:611-620`） | A / C / E / F / G 修后**复跑一致**；H / I / J 未单独复跑 | 现版本 B2、C-3f；C-3e（脚本自己抛的错在沙箱微任务里读栈） |
| 11.4.1 主上下文默认值、数据属性、取用规矩 E1–E4（`:647-651`） | **一致** | D1–D6 |
| 11.4.2 取样 / `stackFormat` / 锁（`:675-685`） | **一致**；「碰到取值函数就当没有」成立，但没提 Proxy trap | C-2；P2-1 |
| 11.4.2「格式与 V8 默认逐帧一致」（`:687-697`） | **未复核**（未重跑 `probe_psl_fix.cjs`） | — |
| 11.4.3 宿主→沙箱先 JSON 化（`:733`） | **一致** | `worker.cjs:292-296`、`:312`；C-3c 的 `Object.keys(e)` 是 `name|code|step` |
| 11.4.3 沙箱→宿主每条都是 JSON 文本、按下标取（`:734-735`） | **一致** | `:239`、`:706-708`；C-5 |
| 11.4.3 桥接点只用记下的引用、只记原始值、排进微任务（`:736-738`） | **一致** | C-4、C-4b、测试第 17 条 |
| 11.4.3 三处共用 `ownData`（`:739-740`） | **一致**（`:696`、`:749`、`:803`；`syntaxError` 读的是主上下文造的错，不在其列） | 源码；P-3 |
| 11.4.3「文件头红线 1 改写成如实的口径：时刻只有两个」（`:741`） | **不符** | P2-1 |
| 11.5 P2-1R / P3-1R / 守卫对称 / `caller` 四项（`:748-751`） | **已修** | 见上面对账表 |
| 11.5「Proxy receiver：宿主现在不把沙箱对象当 receiver / 参数去触发 trap」（`:752`） | **不符** | P2-1 |
| 11.6 测试与变异计数（`:762-779`） | **未复核**（任务纪律：不跑产品测试） | 只核了用例数与断言内容 |
| 11.7 改动清单（`:792-797`） | `worker.cjs` 809 行**一致**；其余未逐行数 | — |
| 11.8-1 同 isolate 信息泄漏（`:803-806`） | **一致** | C-1 `sample`：栈字符串含 `fc-sandbox.js`、`node:vm` 的文件名与行号 |
| 11.8-2 可达路径「两条」、语法错误是沙箱 context 造的（`:807-811`） | **不符** | P2-3 |
| 11.8-3 两处复审事实更正（`:812-814`） | **一致** | 探针 D |

## 已核查无问题

| 项 | 结论与手段自检 |
|---|---|
| 实施方一步探针有没有自证陷阱 | 没有。修前备份 `prepareStackTrace` 出现 0 次；探针 B2-K 在它上面跑出 `function / object`（脚本设的回调在跑）。实施方 `probe_psl_worker.cjs` 的两个变异（去锁 / 锁成 `undefined`）都先断言「变异命中」。读过的 5 份探针源码（`probe_p11r.cjs`、`probe_channels.cjs`、`probe_psl.cjs`、`probe_psl_who.cjs`、`probe_psl_worker.cjs`）只取类型 / 归属 / 文件名 / 次数，不调用拿到的函数、不联网、不读文件 |
| 「宿主帧拿不到函数」这个空结果可不可信 | 可信。同一进程里无墙的宿主帧报 `fn:FOREIGN`（B3、Y11）；同 context 非严格外层帧报 `fn:SAME-REALM`（Y1、X1）。undefined 是墙挡的，不是手段瞎了 |
| 「换上的内建没在宿主栈上被调」这个空结果可不可信 | 可信。C-4 的 `selfCheck: "node:vm<node:vm"`——同一脚本在同步段里，同一个检测函数报得出运行器帧。前两版探针的 `hits: []` 不可信（检测函数被自己换掉的内建弄瞎 / 弄成递归），已作废重跑 |
| 锁的属性值是不是沙箱函数 | 是。C-1 `own(d.value) = fn:sandbox`、源码开头是 `function stackFormat(error, sites)`；测试 `:578` `sandboxOwn: true` |
| 脚本能不能经 `stackFormat` 的参数拿到宿主引用 | 不能。真 `CallSite` 数组只由 V8 交给锁定的函数，脚本拿不到它的引用；脚本自己传的假帧 V8 的 `toString` 不认（`TypeError`）；`name` / `message` 的取值函数、`toString`、Proxy 的 `toString` 一次没被调（C-2）。唯一的脚本代码入口是 Proxy 原型链的 `getOwnPropertyDescriptor` trap（P2-1），栈上有没有宿主取决于谁在读栈 |
| V8 的 `CallSite.prototype.toString` 会不会执行脚本代码 | 不会。P-4：Proxy receiver、Proxy 函数、`name` 取值函数、原型是 Proxy 的 receiver，trap 0 次、getter 0 次 |
| 微任务时序：桥接点有没有同步执行脚本的代码 | 没有。`later` 用记下的 `then` + `Promise.resolve`；`resolveP(r)` 收到的永远是 Promise（脚本是 async 函数），不会同步读 thenable。C-3a 里 `then` 取值函数出现在同步段栈上是 async 函数 `return` 的 JS 语义，属已声明的同步段 |
| 内建引用的记录点 | `sbBase` 顶部（`:69-73`）在 `runInContext(SB_SRC)` 时求值，脚本还没编译；`siteToString` 的取样（`:77-78`）在同一时刻。脚本之后换不掉这些引用 |
| JSON-only 边界有没有绕法 | 没找到。沙箱→宿主：`send` / `fc.call` 用记下的 `stringify`，宿主 `drain` 只收字符串、按下标取不调 `splice`；`__proto__` 只是普通键，顶层 `type` / `id` / `op` 脚本控不了。宿主→沙箱：`setup` 两个数、`reply` / `fatal` 是整数与 JSON 字符串 |
| 宿主读沙箱对象的调用点枚举 | `fc.outbox`（自有数据属性）、`box[i]`（自有元素、字符串）、三处 `ownData`（只认自有数据属性）。`syntaxError` 读的是主上下文造的错。没有别处 |
| `unhandledRejection` 的触发条件 | 脚本丢弃的动作 promise（需要动作已发出：`page.title(); return` 时动作被丢，不会触发；`await` 一拍之后才会）。监听器对 trap 抛错有 `try/catch` |
| 超时路径的稳定性 | 真运行器上五个变体（预埋 Proxy 原型 trap：计数 / 抛错 / 改 `name` / 改 `prepareStackTrace` / 对照）都交回 `sync-loop`，约 4 秒（Q-3） |
| 锁的正向有没有漏掉的写法 | 13 种都试了（C-1）。换 `Error` 的原型能成，但 V8 读自有属性 |
| 测试第 14~19 条是不是真行为断言 | 是。主断言都要求具体值，对照都要求主断言那组值变掉（`:569`、`:611-612`、`:614-628`、`:650-658`、`:686-697`、`:722-735`、`:744-756`）；`mutant()` 变异没命中即断言失败（`:31-35`）。唯一保留意见见 P2-2（`:627-628`） |
| `driver.py` P3-1R | `_runner_died` 只在 `why == "option" and not w.seen` 时抛 `_Retry`；已交回过消息再退出的走「意外退出」说明并带已做步数（`:489-497`）；`_Retry` docstring 的「这时一步都没做」现在由代码保证 |
| 守卫扩面 | 三处同一个 `EXT`；`.cjs` 按脚本、`.mjs` 按模块不看目录；新用例在 `tmp_path` 里真调扫描器、断言精确行数与超线报错 |
| 注释卫生（本轮新写的注释有没有来历坐标） | `worker.cjs:8-41`、`:66-93`、`:235-238`、`:262-263`、`:299-300`、`:652-655`、`:765` 通读：没有版本号 / 提交号 / 日期 / 轮次 / 文档章节号。测试文件头 `:4-8` 同。未跑 `test_comment_hygiene.py` |
| 被测文件有没有被我动过 | 没有。收尾复核 `worker.cjs` sha1 `3220f648…`、809 行，与开工时一致；暂存区为空 |
| 仓库里有没有我的落盘 | 没有。`git status` 相对开工多出的 5 项是并行块（`zcode_context_breakdown.py`、`web/style/harness.css` 等）的在途改动，不是本会话的 |

## 范围外观察（不计等级、不进统计；既有问题，非本轮加固引入）

- `worker.cjs:672` 注释「宿主只拿到它交回的那一个对象，沙箱的全局上不留运行器的入口」，与 `:688-689`（把 `fc.start` 挂成 `globalThis.__start`、脚本包装函数挂成 `__fn`，`configurable: true`，从不删除）并存。
  脚本读得到 `__start`（C-6：源码就是 `fc.start`）。能力上无泄漏：`__start.caller` 抛 `TypeError`；重入 `__start(fn2)` 只是同步跑 `fn2()` 再排一条结束消息。
  但在定时器里重入并抛错，最终交回的会是那一条（C-6：主流程的 `'first'` 丢了，结果成了 `second-done`）——脚本自己折腾自己。建议 `:692` 那一句之后删掉这两个全局，或改 `:672` 的注释。
- async 函数 `return` thenable 时，`then` 取值函数在同步段栈上执行（JS 语义）。
- 脚本换掉 `Promise.prototype.then` 后，V8 解析 thenable 时会调到它（C-3f：两次，栈上只有脚本帧；C-4b：换掉后运行器照常）——JS 语义。
- `Error.stackTraceLimit` 脚本可改（Q-1c：设到 100 生效），只影响栈字符串的长度；交给后端的 `scriptStack` 最多取 12 行。

## 未覆盖范围

- **没有运行任何产品测试**（任务纪律）：实施报告 11.6 的 `node --test … 35 / 35`、`73 passed`、`208 passed`、`13 passed` 等计数**未复跑**，只核了用例数与断言内容。`test_comment_hygiene.py`、`test_function_length.py` 未跑。
- **只有一个 node 版本**（`v24.19.0`）。产品运行时用 `find_node()`（PATH 优先）取 node，用户机器上的版本不受控；旧版 V8 上 `getFunction()` 的行为、「不是函数就退回主上下文」的规矩是否相同，**未测**。
- **未带 `--permission`** 跑运行器探针（该开关会拒读被 `require` 的运行器文件）。它管文件 / 子进程，不涉及 V8 栈 API，判断是不影响结论，但未实测。
- 探针都经 `worker.run(cfg, io)` 直接调用，**没走 `main()` 的 stdin / stdout 管道与 Python 驱动**；`unhandledRejection` 监听器写 `process.stdout` 这一步是用替换 `process.stdout.write` 截获的，没在真实管道上复跑。
- 实施方 `probe_psl_rev.cjs`、`probe_psl_fix.cjs` 的源码未读（只看了输出）；「格式与 V8 默认逐帧一致」未复核。
- 实施方通道探针的 H / I / J 三项修后未单独复跑（由 C-3e 间接覆盖）。
- `driver.py` 只读了 P3-1R 涉及的五段（`:140-160`、`:199-222`、`:479-516`）；`take()` 的全部调用点（含 `_settle` / `held`）没有逐个过。
- `fn-length.mjs` / `test_function_length.py` 只核了口径常量与新用例的断言文本；实施报告说的「变异自检：`web/js` 的扩展名退回去红」未复跑。
- `vendor/playwright-injected/`、`web/js/harness/ai-browser.js`、`ai-browser-e2e-host.cjs`、`tests/test_ai_browser_script.py`、`mcp_server.py` / `ai_browser.py` / `ai_browser_locators.py`：不在本轮三件事里，未读。
- P2-1 (b)「真运行器上超时路径的 trap 被触发」是同调用序列的纯 vm 复现，真运行器上不可直接观察。

## 残余风险 / 未竟事项

1. **「宿主帧 `undefined`」与「严格帧是墙」都是本版本 V8 的行为**。现实现的保证不靠它（锁之后 CallSite 进不了沙箱），但测试 `:627-628` 靠它；换 node 版本可能在那一行假红。
2. **文件头 `:17-18` 的「时刻只留两个」目前不成立**（P2-1），该时刻拿不到宿主函数的依据是「桥接函数与监听器都是严格模式」——这比声明的要弱一层。修掉 P2-1 之后这条消失。
3. 同进程同 isolate 的信息泄漏（栈字符串里看得到运行器的文件名、路径、函数名、行号）未变，是否拆进程需用户定（沿第 2 轮）。
4. 沿前两轮：P1-1 / P1-1R 是否按 P0 对待；P2-7 打包（运行器与 Playwright 资产进安装包）；P3-13 设计 §4.12；基线文件混着并行块的差异。
5. 本机 `find_node()` 是 PATH 优先：用户 PATH 上若是旧 node 且工具目录没有候选，`browser_script` 会直接用那个旧 node，本轮所有 V8 行为结论对它都不成立（锁本身是标准语义，仍然有效）。

## 自验基线

- **未运行**：任何 pytest、`node --test`、端到端、全量、产品打包。未起浏览器、未联网、未碰 git（无 `add` / `commit` / `stash` / `checkout`）。
- **跑了 8 个只读探针**（都在 `D:\AI_PROJECT\test\zcode-base-audit-e-r3\`，每份输出首行 `[self]` 是被测进程自报的 `cwd` / `tmpdir` / `TEMP` / `TMP` / `pid`）：
  `a_min.cjs`（10 个调用形态）、`a2_rule.cjs`（19 个）、`a3_factors.cjs`（11 个）、`b_probe.cjs`（修前备份与现版本各一遍）、
  `c_bypass.cjs`、`c_proxy.cjs`、`c_proxy2.cjs`、`d_rule.cjs`。原始输出为同名 `.out`；三个运行器探针另有 `.stdout`（收运行器 `unhandledRejection` 监听器直接写的行，最终版都是空）。
- **进程**：全部前台运行并正常退出。一次 `c_bypass` 首版因探针自身递归超过工具 120 秒时限、被工具转到后台，我随即 `TaskStop` 并确认 pid 33772 已退出。
  收尾 `tasklist` 里剩的 `node.exe` 不是我起的，没动。
- **如实记一笔**：上面那次转后台时，**工具自己**在 C 盘用户临时目录写了一个 0 字节的 stdout 日志
  （`C:\Users\79462\AppData\Local\Temp\zcode-bash-9gL5B3\…\call_62f773bd…-stdout.log`）——探针的输出我当时已重定向到 D 盘，该文件不是探针写的，但由我的命令超时触发。
  之后所有探针都加了逐用例超时与整体兜底退出，没有再发生。按 `AGENTS.md`「测试产生的一切不得落在 C 盘」，这条应报给用户知悉；我没有去动 C 盘上的那个文件。
- **探针自身的返工**（都已在报告里标明、没带进结论）：C-1 首版把类表达式的名字用在类外（探针 bug，不是锁被绕过）；C-3g / C-4 前两版的超时与「栈溢出」是探针的 `files()` 用了被自己换掉的 `push` / `join` 形成递归；
  C-4 第三版把全局 `String` 也换掉，检测函数失明（`hits: []` 不可信），第四版加了手段自检才算数；C-4 第三版还原内建的顺序写反。
- 读稿方式：以源码与断言为准，实施报告只当索引。

## 好活点名

1. **没有照搬复审的修法**。复审建议「锁成 `undefined`」，实施方先照做，再用探针发现它留着反向通道（主上下文设过的回调照样进沙箱），改锁沙箱函数。探针 D 独立复现：D4a 与 C-8。这是实施方用实测推翻审计建议，应当记一笔。
2. **一步探针的「修前」是真修前**。跑在无锁的备份上，回调确实生效，输出可逐字复现，没有自证陷阱。
3. **两处事实更正都对**，而且给的是可复现的实验（E1–E6）；第 2 轮复审那两处是凭印象写的，这轮裁决实施方胜。
4. **桥接点的内建引用做得干净**。全换 17 个内建方法与 3 个全局、带手段自检，没有一个在含运行器帧的栈上被调；测试第 17 条给四个桥接点各配了对照。
5. **测试是真行为断言**：第 15 条两道对照（锁 `undefined` → `object / FOREIGN / object`、被调 2 次；去锁 → 帧数组 + 运行器文件名进得了脚本），第 16 / 18 / 19 条各有对照，`mutant()` 变异没命中即红。
6. **诚实**：11.8 第 1 条如实写了信息泄漏；11.9 把「把锁 `undefined` 那版做完才验出反向通道」记成了自己的失误。

---

## 附：探针原始输出

都在 `D:\AI_PROJECT\test\zcode-base-audit-e-r3\`。下面贴关键几份的原文（长行未删，只省略了与结论无关的用例时注明）。

### A3 `a3_factors.out`（全文）——分离「严格模式」与「跨 context」两个因素

```
[self] {"node":"v24.19.0","v8":"13.6.233.17-node.51","cwd":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3","tmpdir":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TEMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","script":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\a3_factors.cjs","pid":20120}
--- Y1 沙箱：非严格读栈函数 <- 非严格外层函数 ---
    __read | fn=fn:SAME-REALM | this=obj:globalThis
    sloppyOuter | fn=fn:SAME-REALM | this=obj:globalThis
    null | fn=undefined | this=obj:globalThis
--- Y2 沙箱：非严格读栈函数 <- 严格外层函数 ---
    __read | fn=fn:SAME-REALM | this=obj:globalThis
    strictOuter | fn=undefined | this=undefined
    null | fn=undefined | this=undefined
--- Y3 沙箱：严格读栈函数 <- 非严格外层函数 ---
    __read | fn=undefined | this=undefined
    sloppyOuter | fn=undefined | this=undefined
    null | fn=undefined | this=undefined
--- Y4 沙箱：严格读栈函数 <- 严格外层函数 ---
    __read | fn=undefined | this=undefined
    strictOuter | fn=undefined | this=undefined
    null | fn=undefined | this=undefined
--- Y5 沙箱：非严格读栈函数 <- 非严格外层 <- 严格更外层 ---
    __read | fn=fn:SAME-REALM | this=obj:globalThis
    sloppyOuter | fn=fn:SAME-REALM | this=obj:globalThis
    strictOuter | fn=undefined | this=undefined
--- Y6 沙箱：整个脚本首行 "use strict"（读栈函数与外层都成严格） ---
    __read | fn=undefined | this=undefined
    sloppyOuter | fn=undefined | this=undefined
    null | fn=undefined | this=undefined
--- Y7 主 context：非严格读栈函数 <- 非严格外层函数 ---
    __read | fn=fn:SAME-REALM | this=obj:globalThis
    sloppyOuter | fn=fn:SAME-REALM | this=obj:globalThis
    eval | fn=undefined | this=obj:globalThis
--- Y8 主 context：非严格读栈函数 <- 严格外层函数 ---
    __read | fn=fn:SAME-REALM | this=obj:globalThis
    strictOuter | fn=undefined | this=undefined
    eval | fn=undefined | this=undefined
--- Y9 跨 context：沙箱非严格读栈函数 <- 主 context 非严格宿主函数 ---
    __read | fn=fn:SAME-REALM | this=obj:globalThis
    null | fn=undefined | this=obj:globalThis
    runInContext | fn=undefined | this=undefined
--- Y10 跨 context：沙箱非严格读栈函数 <- 主 context 严格宿主函数 ---
    __read | fn=fn:SAME-REALM | this=obj:globalThis
    null | fn=undefined | this=obj:globalThis
    runInContext | fn=undefined | this=undefined
--- Y11 跨 context：主 context 读栈函数 <- 沙箱非严格外层函数 ---
    __read | fn=fn:SAME-REALM | this=obj:globalThis
    sandboxOuter | fn=fn:FOREIGN | this=obj
    null | fn=undefined | this=obj
[done]
```

### A2 `a2_rule.out`（节选）——同 context 不同脚本的命名函数照样交得出；类方法（严格）不交

```
--- X1 同 context 不同脚本：outerX(S1.js) -> __read(S2.js)，从 S3.js 调 outerX() ---
    S2.js:10 | __read | fn=fn:SAME-REALM | this=obj:globalThis
    S1.js:1 | outerX | fn=fn:SAME-REALM | this=obj:globalThis
    S3.js:1 | null | fn=undefined | this=obj:globalThis
    node:vm:149 | runInContext | fn=undefined | this=undefined
    node:vm:301 | runInContext | fn=undefined | this=undefined
    a2_rule.cjs:49 | null | fn=undefined | this=undefined
--- X4 宿主函数 hostHot 跑热 40 万次后读栈 ---
    S6.js:10 | __read | fn=fn:SAME-REALM | this=obj:globalThis
    evalmachine.<anonymous>:1 | null | fn=undefined | this=obj:globalThis
    node:vm:149 | runInContext | fn=undefined | this=undefined
    node:vm:301 | runInContext | fn=undefined | this=undefined
    a2_rule.cjs:68 | hostHot | fn=undefined | this=undefined
    a2_rule.cjs:71 | null | fn=undefined | this=undefined
--- X6 同脚本外层函数·method ---
    evalmachine.<anonymous>:11 | __read | fn=fn:SAME-REALM | this=obj:globalThis
    evalmachine.<anonymous>:23 | m | fn=fn:SAME-REALM | this=obj
    evalmachine.<anonymous>:24 | null | fn=undefined | this=obj:globalThis
--- X6 同脚本外层函数·classMethod ---
    evalmachine.<anonymous>:11 | __read | fn=fn:SAME-REALM | this=obj:globalThis
    evalmachine.<anonymous>:25 | k | fn=undefined | this=undefined
    evalmachine.<anonymous>:26 | null | fn=undefined | this=undefined
--- X8a 宿主对象的方法（this 本应是宿主对象） ---
    S7.js:10 | __read | fn=fn:SAME-REALM | this=obj:globalThis
    evalmachine.<anonymous>:1 | null | fn=undefined | this=obj:globalThis
    node:vm:149 | runInContext | fn=undefined | this=undefined
    node:vm:301 | runInContext | fn=undefined | this=undefined
    a2_rule.cjs:110 | method | fn=undefined | this=undefined
    a2_rule.cjs:111 | null | fn=undefined | this=undefined
    task_queues:104 | processTicksAndRejections | fn=undefined | this=undefined
--- X8f 非严格宿主函数（this 本应是宿主 globalThis） ---
    S7.js:10 | __read | fn=fn:SAME-REALM | this=obj:globalThis
    evalmachine.<anonymous>:1 | null | fn=undefined | this=obj:globalThis
    node:vm:149 | runInContext | fn=undefined | this=undefined
    node:vm:301 | runInContext | fn=undefined | this=undefined
    undefined:3 | sloppyHost | fn=undefined | this=undefined
    a2_rule.cjs:120 | null | fn=undefined | this=undefined
    task_queues:104 | processTicksAndRejections | fn=undefined | this=undefined
```

### B `b_before.out`（全文）——修前备份 `worker.before_r2.cjs`

```
[self] {"node":"v24.19.0","v8":"13.6.233.17-node.51","cwd":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3","tmpdir":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TEMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","script":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\b_probe.cjs","worker":"D:\\AI_PROJECT\\test\\zcode-stage-e\\scratch\\worker.before_r2.cjs","pid":8360}
B1-① 同步段（脚本第一行就能做） => {"ok":true,"result":[[null,"script.js","threw ReferenceError"]]}
B1-② 定时器回调里（第一个 await 之后） => {"ok":true,"result":[]}
B2-A 同步段：各帧 [文件:行 | 函数名 | getFunction 归属 | 抛错 | getThis 归属 | 抛错] => {"ok":true,"result":["script.js:16 |  | fn:sandbox | - | obj:sandbox-global | -","fc-sandbox.js:223 | start | undefined | - | undefined | -","evalmachine.<anonymous>:1 |  | undefined | - | undefined | -","node:vm:149 | runInContext | undefined | - | undefined | -","node:vm:301 | runInContext | undefined | - | undefined | -","worker.before_r2.cjs:624 | execute | undefined | - | undefined | -","worker.before_r2.cjs:597 | run | undefined | - | undefined | -","b_probe.cjs:19 | run | undefined | - | undefined | -","b_probe.cjs:99 |  | undefined | - | undefined | -"]}
B2-C 定时器回调里：各帧 => {"ok":true,"result":[["script.js:17 | hunt | fn:sandbox | - | obj:sandbox-plain | -","fc-sandbox.js:217 | tick | undefined | - | undefined | -","worker.before_r2.cjs:661 | execute | undefined | - | undefined | -","worker.before_r2.cjs:597 | run | undefined | - | undefined | -","b_probe.cjs:19 | run | undefined | - | undefined | -","b_probe.cjs:99 |  | undefined | - | undefined | -"]]}
B2-E 动作答复到达之后的续体里：各帧 => {"ok":true,"result":[["script.js:18 |  | fn:sandbox | - | obj:sandbox-global | -"]]}
B2-K 回调生效了吗：typeof new Error().stack => {"ok":true,"result":"function / object"}
B2-S 脚本自己写 "use strict" 之后同步段：各帧 => {"ok":true,"result":["script.js:17 |  | undefined | - | undefined | -","fc-sandbox.js:223 | start | undefined | - | undefined | -","evalmachine.<anonymous>:1 |  | undefined | - | undefined | -","node:vm:149 | runInContext | undefined | - | undefined | -","node:vm:301 | runInContext | undefined | - | undefined | -","worker.before_r2.cjs:624 | execute | undefined | - | undefined | -","worker.before_r2.cjs:597 | run | undefined | - | undefined | -","b_probe.cjs:19 | run | undefined | - | undefined | -","b_probe.cjs:99 |  | undefined | - | undefined | -"]}
--- B3 手段自检：非严格宿主函数直接调非严格沙箱函数（没有严格函数挡着）---
    sbNonStrict | fn:sandbox
    hostNonStrict | fn:FOREIGN
    selfCheck | undefined
    null | undefined
[done]
```

### B `b_after.out`（全文）——现版本 `worker.cjs`

```
[self] {"node":"v24.19.0","v8":"13.6.233.17-node.51","cwd":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3","tmpdir":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TEMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","script":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\b_probe.cjs","worker":"D:\\AI_PROJECT\\worktrees\\zcode-base\\src\\harness\\ai_browser_script\\worker.cjs","pid":23492}
B1-① 同步段（脚本第一行就能做） => {"ok":true,"result":[]}
B1-② 定时器回调里（第一个 await 之后） => {"ok":true,"result":[]}
B2-A 同步段：各帧 [文件:行 | 函数名 | getFunction 归属 | 抛错 | getThis 归属 | 抛错] => {"ok":true,"result":["栈不是帧数组，而是 string：回调没生效"]}
B2-C 定时器回调里：各帧 => {"ok":true,"result":[["栈不是帧数组，而是 string：回调没生效"]]}
B2-E 动作答复到达之后的续体里：各帧 => {"ok":true,"result":[["栈不是帧数组，而是 string：回调没生效"]]}
B2-K 回调生效了吗：typeof new Error().stack => {"ok":true,"result":"function / string"}
B2-S 脚本自己写 "use strict" 之后同步段：各帧 => {"ok":false,"result":null,"error":[null,"TypeError","Cannot assign to read only property 'prepareStackTrace' of function 'function Error() { [native code"}]}
--- B3 手段自检：非严格宿主函数直接调非严格沙箱函数（没有严格函数挡着）---
    sbNonStrict | fn:sandbox
    hostNonStrict | fn:FOREIGN
    selfCheck | undefined
    null | undefined
[done]
```

### C 第一组 `c_bypass.out`（最终版全文）

```
[self] {"node":"v24.19.0","v8":"13.6.233.17-node.51","cwd":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3","tmpdir":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TEMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","script":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\c_bypass.cjs","worker":"D:\\AI_PROJECT\\worktrees\\zcode-base\\src\\harness\\ai_browser_script\\worker.cjs","pid":5584}
C-1 锁·正向 => {"ok":true,"result":{"assign":"no-throw","stackAfterAssign":"string","strictAssign":"threw TypeError","define":"threw TypeError","defineAccessor":"threw TypeError","reflectDefine":false,"assignSameValue":"threw TypeError","delete":false,"setProtoOfError":"no-throw","subclassStack":"string","subclass":"no-throw","fakeStack":"string","swapGlobalError":"no-throw","plainStack":"string","captureOnPlain":"no-throw","boundStack":"string","boundError":"no-throw","proxyStack":"string","proxyError":"no-throw","subErrors":"string,string,string,string,string,string,string","stackType":"string","stackTypeStrict":"string","prop":"function/false/false/true/fn:sandbox/function stackFormat(error, sites) { var name = ow","protoOfError":"script-object","sample":"Error: x ¦     at script.js:42:25 ¦     at start (fc-sandbox.js:274:17) ¦     at evalmachine.<anonymous>:1:1 ¦     at Script.runInContext (node:vm:149:12) ¦     at Object.runInContext (node:vm:301:6) "}}
C-2 stackFormat·假参数 => {"ok":true,"result":["proxySites:threw TypeError","plainSites:threw TypeError","nullProtoSites:threw TypeError","nullSites:threw TypeError","noArgs:threw TypeError","trap-called-for:name","proxyProtoErr:string(1行)","getterName:string(1行)","getterMessage:string(1行)","objectMessage:string(1行)","proxyName:string(1行)","after:script.js<script.js<fc-sandbox.js<evalmachine.<anonymous>"]}
C-3a 微任务时序·返回值：async 函数 return 时读 then 取值函数；toJSON 在微任务里 => {"ok":true,"result":{"thenGetter":"script.js<script.js<script.js<fc-sandbox.js<evalmachine.<anonymous><node:vm<node:vm","toJSON":"script.js<script.js<?<fc-sandbox.js"}}
C-3b 微任务时序·定时器回调里 => {"ok":true,"result":{"timer":"script.js<script.js<fc-sandbox.js<fc-sandbox.js"}}
C-3c 微任务时序·动作答复之后的续体里 / 后端报失败的错 => {"ok":true,"result":{"afterAwait":"script.js<script.js","backendFail":"cdp | fc-sandbox.js<async script.js | obj:OTHER | name|code|step","argErrSync":"BrowserError: nth 的下 | fc-sandbox.js<fc-sandbox.js<script.js","argErrFill":"fc-sandbox.js<fc-sandbox.js<fc-sandbox.js<fc-sandbox.js<script.js","cycleErr":"动作的参数转不成 JSON（多半 | fc-sandbox.js<fc-sandbox.js<fc-sandbox.js<script.js"}}
C-3e 微任务时序·脚本自己抛的错：读它的 stack / message 时在哪个栈上 => {"r":{"ok":false,"result":null,"error":[null,"Error","m"]},"logs":["msgGetter@script.js<script.js<fc-sandbox.js<fc-sandbox.js<fc-sandbox.js","msgGetter@script.js<script.js<fc-sandbox.js<fc-sandbox.js","stackGetter@script.js<script.js<fc-sandbox.js<fc-sandbox.js<fc-sandbox.js"]}
C-3f 微任务时序·脚本换掉 JSON.parse / splice / Promise.prototype.then / push 之后 => {"r":{"ok":true,"result":"after-timer"},"logs":["then@script.js<script.js thenable=true arg0=anon caller=fn:sandbox","then@script.js<script.js thenable=true arg0=anon caller=fn:sandbox"]}
C-3g 微任务时序·脚本换掉 JSON.parse / splice / push（push 保留原行为） => {"r":{"ok":true,"result":"after-timer"},"logs":["push@script.js<script.js<fc-sandbox.js<fc-sandbox.js<script.js<?<script.js this=array(0) caller=fn:sandbox"]}
C-4 内建引用·全换掉之后（不用定时器） => {"r":{"ok":true,"result":{"hits":[],"url":"{\"echo\":1}","argErr":"S","result":{"a":1},"selfCheck":"node:vm<node:vm"}},"logs":[]}
C-4b 内建引用·换掉桥接点用到的那几个（留着 push） => {"r":{"ok":true,"result":{"then":"script.js<script.js","timer":"ticked","framesAtTimer":"script.js<script.js","result":1}},"logs":[]}
C-5 JSON 边界·参数带取值函数 / toJSON / __proto__ 键：后端收到什么 => {"r":{"ok":true,"result":{"g":"script.js<script.js<?<fc-sandbox.js<script.js<script.js<fc-sandbox.js<script.js<evalmachine.<anonymous>","r1":"{\"echo\":1}","tj":"script.js<script.js<?<fc-sandbox.js<script.js<script.js","r2":"{\"echo\":1}","c":"{\"echo\":1}","deep":"string","protoOfEcho":"string","huge":10}},"seen":["{\"type\":\"call\",\"id\":1,\"op\":\"page_eval\",\"params\":{\"fn\":\"(x) => x\",\"arg\":{\"g\":1}}}","{\"type\":\"call\",\"id\":2,\"op\":\"page_eval\",\"params\":{\"fn\":\"(x) => x\",\"arg\":{\"viaToJSON\":true,\"__proto__\":{\"polluted\":1},\"type\":\"done\",\"ok\":true}}}","{\"type\":\"call\",\"id\":3,\"op\":\"page_eval\",\"params\":{\"fn\":\"(x) => x\",\"arg\":{\"__proto__\":{\"polluted\":1},\"p\":1}}}","{\"type\":\"call\",\"id\":4,\"op\":\"page_eval\",\"params\":{\"fn\":\"(x) => x\",\"arg\":{\"l\":[1,{\"m\":null}],\"e\":{},\"n\":null}}}","{\"type\":\"call\",\"id\":5,\"op\":\"page_eval\",\"params\":{\"fn\":\"(x) => x\",\"arg\":{}}}","{\"type\":\"call\",\"id\":6,\"op\":\"page_eval\",\"params\":{\"fn\":\"(x) => x\",\"arg\":\"xxx\"}}"]}
C-5 JSON 边界·参数循环引用 / BigInt / ownKeys 抛错 / 取值函数抛错：错造在哪 => {"ok":true,"result":{"cycle":"动作的参数转不成 JSON（多半是循环引用）：C | fc-sandbox.js<fc-sandbox.js<fc-sandbox.js<script.js<fc-sandbox.js<evalmachine.<anonymous>","bigint":"动作的参数转不成 JSON（多半是循环引用）：D | fc-sandbox.js<fc-sandbox.js<fc-sandbox.js<script.js","proxy":"动作的参数转不成 JSON（多半是循环引用）：ownKeys-threw | fc-sandbox.js<fc-sandbox.js<fc-sandbox.js<script.js","getter":"动作的参数转不成 JSON（多半是循环引用）：getter-threw | fc-sandbox.js<fc-sandbox.js<fc-sandbox.js<script.js","alive":"{\"echo\":1}"}}
C-6 沙箱全局·__start / __fn 等的归属 => {"ok":true,"result":{"dunder":["__start","__fn"],"desc":["__start:false/true/false/function/fn:sandbox","__fn:false/true/false/function/fn:sandbox"],"startCaller":"caller:threw TypeError","startSrc":"function (fn) { var r; // 同步段就在这一行的调用栈上，受 runInContext 的 timeout 保护；之后","startArity":1,"reenter":"reenter-returned","reenterFrames":"script.js<script.js<fc-sandbox.js<evalmachine.<anonymous><node:vm<node:vm","allGlobals":["__fn","__start"]}}
C-6 沙箱全局·定时器里重入 __start（第二条结束消息） => {"ok":false,"result":null,"error":[null,"Error","second-done"]}
C-6 沙箱全局·同步段里重入 __start 并立刻返回（两条结束消息同一批） => {"ok":true,"result":"first"}
C-7 caller 链·非严格函数读 caller => {"ok":true,"result":{"sync":"fn:sandbox:anon ; threw TypeError","underStrict":"null ; null","calleeOwn":"null","strictFnCaller":"threw TypeError"}}
C-8 锁·反向（主 context 设「交回宿主对象」的回调） => {"r":{"ok":true,"result":"string / no hostBox / string / string / string / false / string"},"hostCallbackCalls":0}
C-8 锁·反向（主 context 设「交回帧数组」的回调） => {"r":{"ok":true,"result":"string / no hostBox / string / string / string / false / string"},"hostCallbackCalls":0}
C-8 锁·反向（主 context 设「交回带方法的陷阱对象」的回调） => {"r":{"ok":true,"result":"string / no hostBox / string / string / string / false / string"},"hostCallbackCalls":0}
C-8 锁·反向（主 context 设「交回 undefined」的回调） => {"r":{"ok":true,"result":"string / no hostBox / string / string / string / false / string"},"hostCallbackCalls":0}
C-8 锁·反向（主 context 开 source maps 期间） => {"r":{"ok":true,"result":"string / function / fn:sandbox"},"hostPropChanged":false,"sameAfter":true,"duringName":"ErrorPrepareStackTrace"}
C-8 锁·反向（主 context 清成 undefined） => {"r":{"ok":true,"result":"string / function"}}
[done]
```

### C 第二组 `c_proxy.out`（全文）——宿主读沙箱对象时的 Proxy trap

```
[self] {"node":"v24.19.0","v8":"13.6.233.17-node.51","cwd":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3","tmpdir":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TEMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","script":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\c_proxy.cjs","worker":"D:\\AI_PROJECT\\worktrees\\zcode-base\\src\\harness\\ai_browser_script\\worker.cjs","pid":32796}
P-1 unhandledRejection 监听器·对照·普通对象 => {"r":{"ok":true,"result":"script-done"},"stdout":["{\"type\":\"log\",\"level\":\"error\",\"text\":\"有一条动作失败了但没有被 await 接住：plain-object\"}"]}
P-1 unhandledRejection 监听器·对照·不可配置的 Proxy（不设 trap） => {"r":{"ok":true,"result":"script-done"},"stdout":["{\"type\":\"log\",\"level\":\"error\",\"text\":\"有一条动作失败了但没有被 await 接住：silent-proxy\"}"]}
P-1 unhandledRejection 监听器·Proxy·getOwnPropertyDescriptor trap => {"r":{"ok":true,"result":"script-done"},"stdout":["{\"type\":\"log\",\"level\":\"error\",\"text\":\"有一条动作失败了但没有被 await 接住：trap-for-__notes ; stack=script.js<script.js<script.js<script.js<script.js<fc-sandbox.js<evalmachine.<anonymous><node:vm<node:vm<worker.cjs ; caller=fn:sandbox ; viaSelfCtor=threw ReferenceError ; stackType=string ; ps=function || trap-for-message ; stack=script.js<script.js<script.js<?<worker.cjs<worker.cjs<node:events<promises<promises<promises ; caller=fn:sandbox ; viaSelfCtor=threw ReferenceError ; stackType=string ; ps=function || trap-for-message ; stack=script.js<script.js<script.js<?<worker.cjs<worker.cjs<node:events<promises<promises<promises ; caller=fn:sandbox ; viaSelfCtor=threw ReferenceError ; stackType=string ; ps=function\"}"]}
P-1 unhandledRejection 监听器·Proxy·只认 message 以外的键（看监听器读的是哪个键） => {"r":{"ok":true,"result":"script-done"},"stdout":["{\"type\":\"log\",\"level\":\"error\",\"text\":\"有一条动作失败了但没有被 await 接住：\"}"]}
P-1 unhandledRejection 监听器·没接住的动作失败（BrowserError） => {"r":{"ok":true,"result":"script-done"},"stdout":[""]}
P-1 unhandledRejection 监听器·原型链上是 Proxy、message 自有 => {"r":{"ok":true,"result":"script-done"},"stdout":["{\"type\":\"log\",\"level\":\"error\",\"text\":\"有一条动作失败了但没有被 await 接住：own-message\"}"]}
P-2 超时路径·沙箱设自己的格式化回调·原型链 Proxy·trap 只计数 => {"timedOut":true,"code":"ERR_SCRIPT_EXECUTION_TIMEOUT","hostInstanceofError":false,"protoIsHostErrorProto":false,"msg":"Script execution timed out after 300ms","stackType":"string","sandbox":"{\"hits\":[],\"notes\":[\"sandbox-format-called:3\"]}"}
P-2 超时路径·沙箱设自己的格式化回调·原型链 Proxy·trap 抛错 => {"timedOut":true,"code":"ERR_SCRIPT_EXECUTION_TIMEOUT","hostInstanceofError":false,"protoIsHostErrorProto":false,"msg":"Script execution timed out after 300ms","stackType":"string","sandbox":"{\"hits\":[],\"notes\":[\"sandbox-format-called:3\"]}"}
P-2 超时路径·沙箱设自己的格式化回调·不动原型（对照） => {"timedOut":true,"code":"ERR_SCRIPT_EXECUTION_TIMEOUT","hostInstanceofError":false,"protoIsHostErrorProto":false,"msg":"Script execution timed out after 300ms","stackType":"string","sandbox":"{\"hits\":[],\"notes\":[\"sandbox-format-called:3\"]}"}
P-2 超时路径·沙箱不设格式化回调（默认）·原型链 Proxy·trap 只计数 => {"timedOut":true,"code":"ERR_SCRIPT_EXECUTION_TIMEOUT","hostInstanceofError":false,"protoIsHostErrorProto":false,"msg":"Script execution timed out after 300ms","stackType":"string","sandbox":"{\"hits\":[],\"notes\":[]}"}
P-2 超时路径·沙箱不设格式化回调（默认）·原型链 Proxy·trap 抛错 => {"timedOut":true,"code":"ERR_SCRIPT_EXECUTION_TIMEOUT","hostInstanceofError":false,"protoIsHostErrorProto":false,"msg":"Script execution timed out after 300ms","stackType":"string","sandbox":"{\"hits\":[],\"notes\":[]}"}
P-2 超时路径·沙箱不设格式化回调（默认）·不动原型（对照） => {"timedOut":true,"code":"ERR_SCRIPT_EXECUTION_TIMEOUT","hostInstanceofError":false,"protoIsHostErrorProto":false,"msg":"Script execution timed out after 300ms","stackType":"string","sandbox":"{\"hits\":[],\"notes\":[]}"}
P-2 超时路径·沙箱像运行器那样锁成沙箱函数·原型链 Proxy·trap 只计数 => {"timedOut":true,"code":"ERR_SCRIPT_EXECUTION_TIMEOUT","hostInstanceofError":false,"protoIsHostErrorProto":false,"msg":"Script execution timed out after 300ms","stackType":"string","sandbox":"{\"hits\":[\"trap:name\"],\"notes\":[]}"}
P-2 超时路径·沙箱像运行器那样锁成沙箱函数·原型链 Proxy·trap 抛错 => {"timedOut":true,"code":"ERR_SCRIPT_EXECUTION_TIMEOUT","hostInstanceofError":false,"protoIsHostErrorProto":false,"msg":"Script execution timed out after 300ms","stackType":"stack-threw undefined","sandbox":"{\"hits\":[\"trap:name\"],\"notes\":[]}"}
P-2 超时路径·沙箱像运行器那样锁成沙箱函数·不动原型（对照） => {"timedOut":true,"code":"ERR_SCRIPT_EXECUTION_TIMEOUT","hostInstanceofError":false,"protoIsHostErrorProto":false,"msg":"Script execution timed out after 300ms","stackType":"string","sandbox":"{\"hits\":[],\"notes\":[]}"}
P-3 语法错误·new vm.Script 抛的错 => {"threw":true,"name":"SyntaxError","hostInstanceofError":true,"protoIsHostErrorProto":false,"stackUses":"script.js:2","sandbox":"{\"notes\":[]}","hostCalls":1}
P-3 语法错误·新上下文里直接编译抛的错归谁 => {"hostInstanceofError":true,"protoIsHostErrorProto":false,"ctorIsHost":false}
P-4 CallSite.toString·对 Proxy receiver / Proxy 函数 / name 取值函数 => {"plain":"read | named | evalmachine.<anonymous>:17:19 | Script.runInContext | Object.runInContext | D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\c_proxy.cjs:183:18","proxyFn":"read | named | evalmachine.<anonymous>:19:21 | Script.runInContext | Object.runInContext | D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\c_proxy.cjs:183:18","objMethod":"read | Object.m | evalmachine.<anonymous>:20:25 | Script.runInContext | Object.runInContext | D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\c_proxy.cjs:183:18","methodOnProxyProto":"read | Object.named [as n] | evalmachine.<anonymous>:21:97 | evalmachine.<anonymous>:21:103 | Script.runInContext | Object.runInContext | D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\c_proxy.cjs:183:18","traps":0,"getters":0}
[done]
```

注：P-1 第三行里前一个 `trap-for-__notes` 的 `caller=fn:sandbox` 是探针在 `probe()` 里读的「`probe()` 自己的调用者」，不是 trap 的；trap 自身的 `caller` 见下面 Q-1。

### C 第三组 `c_proxy2.out`（全文）——trap 自身的 caller 链、未接住的动作失败、超时路径

```
[self] {"node":"v24.19.0","v8":"13.6.233.17-node.51","cwd":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3","tmpdir":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TEMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","script":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\c_proxy2.cjs","worker":"D:\\AI_PROJECT\\worktrees\\zcode-base\\src\\harness\\ai_browser_script\\worker.cjs","pid":31484}
Q-1 监听器栈上的 trap·自身 caller 链 => {"type":"log","level":"error","text":"有一条动作失败了但没有被 await 接住：trap-for-message ; trap.caller=threw TypeError ; trap.caller.caller=threw TypeError ; trap.caller.arguments=threw TypeError ; this=obj:sandbox ; arg0=obj:sandbox ; arg1=string ; stack=script.js<script.js<script.js<?<worker.cjs<worker.cjs<node:events<promises<promises<promises ; fnCallerOfFrames=null ; viaCalleeCtor=threw ReferenceError ; newErrorStackType=string ; ps=function ; globalProcess=undefined ; globalRequire=undefined ; globalBuffer=undefined"}
Q-1 run => {"ok":true,"result":"script-done"}
Q-1b 监听器栈上的 trap·严格函数版 => {"type":"log","level":"error","text":"有一条动作失败了但没有被 await 接住：strictTrap.caller:threw TypeError ; stack=script.js<script.js<?<worker.cjs<worker.cjs<node:events<promises<promises<promises<task_queues"}
Q-1c 监听器栈上的 trap·别的内省 => {"type":"log","level":"error","text":"有一条动作失败了但没有被 await 接住：cap:string ; protoHasStack=false ; limit=100 ; isFrames=false ; assign=ok ; stackAfter=string"}
Q-2 不接住的动作失败（BrowserError） => {"r":{"ok":true,"result":"script-done"},"stdout":["{\"type\":\"log\",\"level\":\"error\",\"text\":\"有一条动作失败了但没有被 await 接住：后端失败\"}"]}
Q-2 不接住的动作失败，且把那个错的 name / message 删掉、原型链上挂 Proxy => {"r":{"ok":true,"result":"script-done chain=obj:OTHER<obj:OTHER<obj:sandbox<obj:sandbox"},"stdout":["{\"type\":\"log\",\"level\":\"error\",\"text\":\"有一条动作失败了但没有被 await 接住：\"}"]}
Q-3 超时路径·对照·只死循环 => {"ok":false,"result":null,"error":["sync-loop","Error","脚本在第一个 await 之前有停不下来的同步代码（多半是死循环），已被打断"]}（4003ms）
Q-3 超时路径·删 name、原型链挂 Proxy（trap 只计数）、死循环 => {"ok":false,"result":null,"error":["sync-loop","Error","脚本在第一个 await 之前有停不下来的同步代码（多半是死循环），已被打断"]}（4008ms）
Q-3 超时路径·同上，trap 抛错 => {"ok":false,"result":null,"error":["sync-loop","Error","脚本在第一个 await 之前有停不下来的同步代码（多半是死循环），已被打断"]}（4014ms）
Q-3 超时路径·同上，trap 把超时错的 name / message 改掉（看最终 done 的文案） => {"ok":false,"result":null,"error":["sync-loop","Error","脚本在第一个 await 之前有停不下来的同步代码（多半是死循环），已被打断"]}（4006ms）
Q-3 超时路径·同上，trap 里改全局的 Error.prepareStackTrace（锁着，预期不成）并读栈 => {"ok":false,"result":null,"error":["sync-loop","Error","脚本在第一个 await 之前有停不下来的同步代码（多半是死循环），已被打断"]}（4003ms）
Q-4 主循环兜底·Object.prototype 上挂 then 取值函数 => {"ok":false,"result":null,"error":[null,"Error","then-getter-threw"]}
Q-4 主循环兜底·换掉 Map.prototype.get / push / Promise.resolve => {"ok":true,"result":{"url":"null"}}
[done]
```

### D `d_rule.out`（全文）——取用规矩（探针的 `say` 不做格式化，`%s` 后面跟的就是值）

```
[self] {"node":"v24.19.0","v8":"13.6.233.17-node.51","cwd":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3","tmpdir":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TEMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","TMP":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\tmp","script":"D:\\AI_PROJECT\\test\\zcode-base-audit-e-r3\\d_rule.cjs","pid":32312}
D1 主 context 的 Error.prepareStackTrace：typeof=%s name=%s 自有属性=[%s] function ErrorPrepareStackTrace writable:true enumerable:false configurable:true data:function
D2 新 vm context 的 Error.prepareStackTrace：typeof=%s 自有属性=[%s] undefined ABSENT
D2b 沙箱里 in / hasOwnProperty： false / false
D3 A（不设）读栈=%s；B（设了）读栈=%s；宿主读栈=%s string object string
D4a 沙箱锁 undefined、主 context 设回调：沙箱读栈=%s；主 context 回调被调=%d 次 object 1
D4b 沙箱锁 undefined、主 context 设%s（非函数）：沙箱读栈=%s 数字 1 string
D4b 沙箱锁 undefined、主 context 设%s（非函数）：沙箱读栈=%s null string
D4b 沙箱锁 undefined、主 context 设%s（非函数）：沙箱读栈=%s 对象 string
D4b 沙箱锁 undefined、主 context 设%s（非函数）：沙箱读栈=%s 字符串 string
D4c A 锁 undefined、另一个沙箱 B 设回调、主 context 不动：A 读栈=%s；B 的回调被调=%d 次 string 0
D4d 沙箱锁 undefined、主 context 把属性 delete 掉：沙箱读栈=%s string
D4e 主 context 把它定义成 accessor（取值函数交回回调）：新沙箱读栈=%s getter 被调=%d；锁 undefined 的沙箱读栈=%s object 2 string
D5a 宿主造的错、拿到设了回调的沙箱里读栈=%s；沙箱回调被调=%d 次 string 0
D5b 沙箱造的错、拿到宿主里读栈=%s；沙箱回调被调=%d 次（再读一次：%s，%d 次） object 1 object 1
D5c 沙箱 C 造的错、拿到不设回调的沙箱 D 里读栈=%s；C 的回调被调=%d 次 object 2
D5d 宿主设回调、沙箱不设：沙箱自己读自己的错=%s；主 context 回调被调=%d 次 object 1
D6 Error.prepareStackTrace 不是函数时，子类上的静态回调用不用得上： {"subclassStatic":"string","subclassField":"string","zStack":"string","viaFakeGlobal":"undefined","protoCtorSwapped":"string","eCtorIsFake":true}
D6b 子类构造器里造的错、子类上有静态回调： {"protoChainOk":true,"xCtor":true,"zStack":"string"}
D7 回调交回对象 / 抛错 / undefined / 数字： {"object":"object","threw":"RangeError","undefined":"undefined","number":"number"}
D8 同一个错读两次栈：第一次=%s（回调 %d 次）；换回调后第二次=%s（回调 %d 次） T1 1 T1 1
[done] 默认值前后是同一个：%s true
```
