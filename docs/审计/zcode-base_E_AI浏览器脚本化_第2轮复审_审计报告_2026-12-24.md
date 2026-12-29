# 对抗审计报告（第 2 轮复审）：第 4 步 E（AI 浏览器脚本化增强）

- **git 版本**：`00e3733bedbf42577a573e44d55b76f222431ccc`（v4.1.0-a802，ZCode 换基座第二阶段收口）
- **审计日期**：2026-12-24
- **行号基准**：工作区，相对 `00e3733b`，未提交改动。行号取自复审读稿时的工作区文件
  （`worker.cjs` 最后修改于当日 04:45、`driver.py` 05:18）。工作区同时有 A-1 / A-2 / A-3 的在途改动，不在本报告范围。
- **审计方法**：白盒只读。逐行读 `worker.cjs`、`driver.py` 全文与整改涉及的函数，读测试断言、变异对照、
  实施报告第 8 / 10 节、设计 §4.8，读实施方留下的探针源码与输出、tap 输出。**未运行任何测试、未起任何 node 进程、
  未起浏览器、未联网**（任务约束）。
- **范围**：
  - 重点：`src/harness/ai_browser_script/worker.cjs`、`driver.py` 的沙箱边界修复；P1-1 的修法；
    P2-6 的函数拆分与守卫扩面（`tools/js-tooling/fn-length.mjs`、`tests/test_function_length.py`、基线）；
    第 10 节声称的测试 / 变异 / 复现脚本结果与源码的自洽。
  - 对账：第 1 轮全部 24 条。
  - 整改引入的新面（修 bug 引 bug）：`mcp_server.py`、`ai_browser.py`、`ai_browser_locators.py` 的整改函数。
- **基准**：`docs/规范/审计规范.md`（§7 复审协议）；`AGENTS.md`；`docs/设计_AI浏览器增强_脚本化与提速_2026-12-23.md`。

## 结论

**P0 0 条、P1 1 条（推演）、P2 1 条（测试类，不计修复轮次）、P3 1 条。判 FAIL——但这个 FAIL 可以一步证实或证伪。**

**「P1-1 是否确认修好」分两句回答：**

1. **P1-1 指名的那一处——`import()` 的拒绝回调把宿主造的 `Error` 递进沙箱——确认修好【已证实】。**
   回调现在只把活转给沙箱里的 `refuseImport`（`worker.cjs:614`），错在沙箱的微任务里造（`:212-219`）；
   答复与中止两个入口收紧成「宿主只递原始值与 JSON 字符串」且做了两道闸（`:656-658` JSON 化、`:60-71` 错误类只收原始值）。
   测试是真行为断言并带两道对照（真进程里变异回「宿主造错」→ `[false, false, 'object']`），
   实施方的探针输出修前 `object`、修后抛沙箱的 `process is not defined`。**整改本身没有引入新的 P0 / P1。**
2. **但 P1-1 所依据的那条声明——文件头红线 1「宿主的对象与函数一个都不许进沙箱」、红线 3「脚本够得到的只有后端放出来的动作
   （CDP 仍只有后端一条路）」——仍然不成立。** 同一个根因（宿主在自己的 JS 调用栈上直接执行沙箱代码）下还有一条入口：
   脚本在宿主调用栈上自己造一个错，经 `Error.prepareStackTrace` 的 `CallSite.getFunction()` 取宿主函数（本轮 P1-1R）。
   这条入口修前就在，不是整改引入的，是**第 1 轮漏报**（见「对第 1 轮结论的更正」）。

**为什么判 FAIL 而不是有条件 PASS：** P1-1R 与 P1-1 是同一声明、同一后果（脚本从运行器进程直连 `127.0.0.1:9222`），
按同一口径定级。证据等级是【推演】：链条四步里三步由源码与既有测试对照钉住，只剩一步
（`CallSite.getFunction()` 对宿主帧返回的是该函数而不是 `undefined`）没有在本实现上实跑。按审计规范
「不许降级隐瞒」，不把一条推演完整的安全边界链当作 PASS。**撤销条件**：按 P1-1R 给的探针实跑一次
（不起浏览器、不联网、不读文件、只取 `typeof`），结果是 `[]` 即撤销该条、本轮改判 PASS。

---

## 发现明细

### P1-1R【推演】脚本在宿主调用栈上自己造的错，经 `Error.prepareStackTrace` 的 `CallSite.getFunction()` 能取到宿主函数，红线 1 / 红线 3 的声明仍不成立

- **位置**：
  - 时机（宿主在自己的 JS 调用栈上直接执行沙箱代码）：
    `src/harness/ai_browser_script/worker.cjs:624`（`execute`，`vm.runInContext('__start(__fn)', …)`——脚本同步段）、
    `:661` → `:269`（`fc.tick()` 直接调脚本登记的定时器回调 `due[j].fn()`）、
    `:656-658` → `:241-246`（`fc.reply` / `fc.fatal` 里调沙箱全局的 `JSON.parse`，脚本可替换它）、
    `:634`（`fc.outbox.splice(0)`，沙箱 `Array.prototype.splice` 可替换）。
  - 声明处：`worker.cjs:9-11`（红线 1「宿主的对象与函数一个都不许进沙箱：沙箱里拿得到任何一个宿主函数，顺着 .constructor
    就能拿到宿主的 Function，require / process / fs 全都出来」）、`:18`（红线 3「脚本够得到的只有后端放出来的动作
    （CDP 仍只有后端一条路）」）；`driver.py:23`。
  - 防线只做了一半的地方：`worker.cjs:228-229`（注释「失败的错在这里造…调用栈上没有运行器的函数」）、
    `tests/js/ai-browser-worker.test.mjs:548-584`。
- **证据**（触发条件链，逐步标等级）：
  1. **【已证实】宿主 `execute` 在自己的 JS 调用栈上直接执行沙箱代码。** `:624` 同步跑脚本第一个 `await` 之前的整段，
     此时栈上由内向外是：脚本函数、沙箱 `fc.start`、沙箱全局脚本、宿主 `execute`（`:602`）、宿主 `run`（`:588`）、
     `main` 里 `first.then` 的回调（`:704`）。`:661` 的 `fc.tick()` 同理（宿主 `execute` 的续体在栈上）。
     实施方自己在实施报告「已知限制」里写了实测结果：「脚本同步段里 `new Error().stack` 仍可见运行器路径」
     （`impl_E_aibrowser_script.md:343`）；实现里的 `scriptStack`（`:167-176`）注释也写明沙箱里的错误栈带着运行器的帧与路径。
  2. **【已证实】沙箱里 `Error.prepareStackTrace` 可写，拿到的是整个 isolate 的调用栈，含宿主帧。**
     既有测试的变异对照实测钉住：`tests/js/ai-browser-worker.test.mjs:566-583`——把错改到「宿主 `execute` 正调着沙箱
     `reply`」的那一刻造，沙箱内经 `prepareStackTrace` 读到的帧文件名里出现运行器一侧的
     （断言 `files.some((f) => !/^(script|fc-sandbox)\.js$/.test(f))`）。`:540-545` 的对照同样显示不过滤时栈里带运行器的帧。
  3. **【条件，未实跑】`CallSite.prototype.getFunction()` 对宿主帧返回该宿主函数。** 依据：V8 这个 builtin 只排除内置 / 原生
     函数（`IsSubjectToDebug`），不按 context 过滤；宿主与沙箱同属一个 isolate，V8 的安全边界是 isolate 不是 context
     （Node 的 vm 不设 access check）。旁证一：同 isolate 跨 context 的 vm2 多年靠同一手法取宿主函数
     （其 bridge 里的 `thisFromStackTrace`）。旁证二：本实现的测试 `:554-557` 判「是不是宿主函数」用的正是
     `f = s.getFunction(); f.constructor !== Function`——写法本身预设它拿得到，但**整套测试没有一条正面验过它对宿主帧的返回值**。
  4. **【已证实】拿到宿主函数之后与 P1-1 的后半段完全相同。** `fn.constructor.constructor('return process')()` →
     宿主 `process` → `process.mainModule.require('http')` → 连 `127.0.0.1:9222`。这一段由同型链的对照实测钉住：
     `tests/js/ai-browser-worker.test.mjs:782-792`（把宿主 `URL` 挂进上下文后取到 `process`，得 `'object'`）、
     `:872-880`（撤掉两道闸后 `e.code.constructor.constructor('return process')()` 得 `'object'`）。
     `--permission` 不拦网络（设计 §4.8.1 自述）。
- **复现脚本**（供主会话一步验证；只取 `typeof`，不碰拿到的东西、不联网、不读文件；起法与实施方的
  `scratch/probe_p11.cjs` 相同——`node --experimental-vm-modules --disable-warning=ExperimentalWarning <探针> <worker.cjs>`，
  探针里 `require(worker.cjs)` 后调 `worker.run`，`io.emit` 置空、`io.call` 回 `{ok:true,result:null}`）：

  ```js
  // 同步段（脚本第一行就能做）
  Error.prepareStackTrace = (e, sites) => sites;
  const out = [];
  for (const s of new Error().stack) {
    let f = null; try { f = s.getFunction(); } catch (x) {}
    if (typeof f !== 'function' || f.constructor === Function) continue;      // 只看宿主的函数
    let got; try { got = typeof f.constructor.constructor('return process')(); } catch (x) { got = 'threw ' + x.name; }
    out.push([s.getFunctionName(), String(s.getFileName()).split(/[\\/]/).pop(), got]);
  }
  return out;

  // 定时器回调里（第一个 await 之后）
  Error.prepareStackTrace = (e, sites) => sites;
  const out = [];
  const hunt = () => { /* 与上面 for 循环相同的一段 */ };
  await new Promise((r) => setTimeout(r, 5));
  setTimeout(hunt, 5);
  await new Promise((r) => setTimeout(r, 40));
  return out;
  ```

  读法：两条都返回 `[]` → 第 3 步不成立，撤销本条、本轮改判 PASS；任一条返回形如
  `[["execute","worker.cjs","object"], …]` → 本条坐实为【已证实】。
  （用两级 `.constructor.constructor` 而不是一级：宿主的 `execute` / `run` 是 async 函数，一级 `constructor` 是宿主的
  `AsyncFunction`，它造出来的是 Promise，`typeof` 同样是 `object`，分不清。）
- **后果**：与第 1 轮 P1-1 相同——模型写的脚本（或被页面内容诱导写出的脚本）从运行器进程直连
  `http://127.0.0.1:9222/json`，接上工具本体页面的调试 WebSocket，在工具本体里执行任意 JS（读设置里的密钥、改界面），
  也能从用户机器发任意 HTTP；全程不经 AI 浏览器，分屏里看不到。约五行脚本，不需要 `import()`。
  正常使用不触发：随手写的脚本不会去设 `prepareStackTrace`。
- **修法**（方向三条，选哪条需用户裁定，见文末）：
  1. **封这条通道**（成本低，同 isolate 内的缓解）：在 `fc.setup` 之后、编译脚本之前（`worker.cjs:606` 与 `:612` 之间），
     在沙箱里把 `Error.prepareStackTrace` 重定义成不可写、不可重配的数据属性（例如值为 `undefined`）。
     V8 的这个回调是 isolate 级、只经 accessor 的 setter 更新；属性被重定义后脚本的赋值走不到 setter，回调不再被替换，
     `CallSite` 对象也就没有第二条路进沙箱。补一条行为断言 + 变异对照：撤掉这一行 → 上面的复现脚本返回宿主帧；
     现有 `:548-584` 那条用例要改成「设了也不生效，`new Error().stack` 是字符串」。
  2. **根治**（成本高）：脚本进程里没有任何宿主能力——运行器拆成「接力进程 + 脚本子进程」或用独立 isolate 的方案。
  3. **改声明**：把 `worker.cjs:9-15`、`:18` 与设计 §4.8 的绝对话改成如实口径（「宿主不显式递对象进去；同 isolate 共享
     调用栈，刻意构造的错误栈可能摸到宿主函数；不追求密码学强度」）。
     建议至少 1 + 3 一起做：1 堵已知通道并留下测试，3 让声明与实现重新对上。
- **定级说明**：与第 1 轮 P1-1 同口径——判 P1 的依据是「产品源码注释的声明与实现不符」，且触及「CDP 铁律」的结构性保证；
  没有判 P0，因为不存在既成事实、需要刻意构造的脚本、设计已声明 `node:vm` 不是安全边界。是否按 P0 对待，
  与第 1 轮留给用户的那条裁定是同一个问题。

### P2-1R（测试类，不计修复轮次）【已证实】没有任何用例验「脚本在宿主调用栈上自己造的错，栈帧交不出宿主函数」；现有那条的主断言在两种情况下都绿

- **位置**：`tests/js/ai-browser-worker.test.mjs:548-565`（主断言）、`:566-583`（对照）；实施方探针
  `D:\AI_PROJECT\test\zcode-stage-e\scratch\probe_p11.cjs:8-20`（九个用例）。
- **证据**：主断言遍历的是「动作失败的那个错」的栈，这个错按设计造在微任务里，栈上本来就没有宿主帧；
  判定用 `f = s.getFunction(); … f.constructor !== Function`——若 `getFunction()` 被屏蔽，`f` 是 `null`，同样被跳过，
  `foreign` 同样是 `[]`。对照那一支只用 `getFileName()` 断言「有运行器一侧的帧」。探针九个用例全是从「脚本领到的
  Error 对象」出发取 `constructor.constructor`，没有一个是「脚本自己造的错的栈帧」。
- **后果**：测试名「动作失败的那个错在微任务里造：它的调用栈上没有运行器的函数」属实，但它护住的只是运行器递给脚本的错；
  「沙箱封闭」这个面在同步段、定时器回调、答复到达那一刻造的错上没有断言。P1-1R 正是从这个缺口漏过去的。
- **修法**：随 P1-1R 修法 1 补行为断言（上面的复现脚本即用例，带变异对照）。

### P3-1R【已证实】`_runner_died` / `_Retry` 没有「一步都没做」的守卫，docstring 里这句只靠 node 的行为成立

- **位置**：`src/harness/ai_browser_script/driver.py:210-218`（`why_dead`，docstring「它没交回任何消息就没了」）、
  `:480-484`（`_runner_died`）、`:142-143`（`_Retry`，docstring「这时一步都没做」）、`:638-646`（`run_script` 的重试循环）
- **证据**：`_runner_died` 在任何 EOF 时都调 `why_dead()`，不看 `w.seen`；`why_dead` 只看退出码与 stderr。
  `run_script` 接到 `_Retry` 就整段重跑。
- **触发条件链**：运行器已交回过消息（已做步骤）→ 以退出码 9 退出且 stderr 含 `bad option` → `_Retry` → 脚本从头重跑，
  页面操作重复。node 只在启动解析选项时输出这一句，之后不会再出现，所以现实中走不到。
- **后果**：当前无；加固项——docstring 的「一步都没做」是重跑的前提，应由代码保证而不是靠这个事实。
- **修法**：`_runner_died` 里 `why == "option"` 且 `w.seen` 为真时按意外退出处理，不抛 `_Retry`。

---

## 与第 1 轮报告的对账

| 条目 | 对账 | 依据（本轮读到的） |
|---|---|---|
| P1-1 `import()` 拒绝回调递宿主 `Error` | **已修**（指名入口）；同一声明的另一入口见 P1-1R | `worker.cjs:614`、`:212-219`；测试 `:795-852` 主断言 `[true, true, 'threw:true']` + 两道对照；探针输出修前 `object` / 修后 `process is not defined` |
| P2-1 孤代理字符 | 已修 | `driver.py:191-195` `ensure_ascii=True`；`:302-306` 拉起后任何岔子先杀；`:642-657` 兜底 + `finally` |
| P2-2 最后一步跨截止线 | 已修 | `driver.py:627-631`、`:554-576` `_settle`、`:201-208` `held` |
| P2-3 冷启动算进不出声 | 已修 | `driver.py:60` `START_MAX`、`:586-596`；测试 `test_ai_browser_script.py:1580-1616`（带变异对照） |
| P2-4 中途参数错说成没开始 | 已修 | `mcp_server.py:843-850`；测试对三种形态的精确文本断言 |
| P2-5 旧 node 不认开关 | 已修 | `driver.py:210-218`、`:275-280`、`:142`、`:638-646`；测试 `:1618-1682`（带变异对照） |
| P2-6 `sandboxApi` 451 行 | 已修 | 六段 `worker.cjs:52-561`，实测 66 / 42 / 120 / 131 / 85 / 51 行；`fn-length.mjs:32-36` 扩面；`test_function_length.py:40`、`:336-371` |
| P2-7 运行器与资产随包 | 未修（按用户令留到打包） | 实施报告 `:322-331` 清单已补两样；仓库内无入库 spec |
| P2-8(a) `import()` 归属断言 | 已修 | node `:795-852`；Python 真进程 `test_ai_browser_script.py:1771-1775` |
| P2-8(b) `waitForFunction` 离屏 | 已修（测试类） | `test_ai_browser_script.py:707-736`，硬拦 / 软警告 / 变异对照 |
| P2-8(c) 源码字符串比对 | 未改（回潮守卫本就如此，非缺陷） | `test_ai_browser_script.py:1890-1898` |
| P3-1 死赋值 | 已修 | `ai_browser_locators.py:498-503` |
| P3-2 运行器从不发 `navigate` | 已修 | `driver.py:100-103` |
| P3-3 注释与实现出入 | 已修 | `driver.py:80-93`（缺省也压、`reload` 进表）；`ai_browser.py:1041-1047` |
| P3-4 「失败：脚本失败：」 | 已修 | `mcp_server.py:850` |
| P3-5 协议错的 `code` | 已修 | `ai_browser.py:1054-1057` `NavError` |
| P3-6 运行器出错发两条 `done` | 已修 | `worker.cjs:664-669`；测试 `:883-912`（对照 → 两条） |
| P3-7 超时公式 | 已修 | `driver.py:67-68`、`:436`；`mcp_server.py:683-688`；测试 `:1813-1826`（从后端常量实算，536 + 24 = 560） |
| P3-8 摘要回退不脱敏 | 已修 | `mcp_server.py:193-199`、`:211` |
| P3-9 中间值无总量上限 | 已修 | `ai_browser_locators.py:40`、`:454-460`、`:555-569`；`driver.py:69`、`:77-78` |
| P3-10 推送文案守卫漏扫 | 已修 | `tests/test_ai_browser.py:1663-1673` |
| P3-11 导航后旧落点还在 | 已修 | `ai_browser.py:316-320`，三处调用 `:650` / `:1069` / `:1783` |
| P3-12 `ref` 给成非字符串 | 已修 | `ai_browser.py:687-693` |
| P3-13 设计 §4.12 三项 | 未修（待用户定） | 实施报告 `:334-337` 如实列为待定 |
| P3-14 主进程退出没人杀 | 已修 | `driver.py:135-139`；所述 Job Object 属实（`src/main.py:275-349`） |
| P3-15 技能写 `type`「逐字」 | 已修 | `skills/ai-browser/SKILL.md:85` |

## 对第 1 轮结论的更正

- 第 1 轮「已核查无问题」表里「沙箱的其余构造…**入口只有 P1-1 那一条**」——**不完整**。至少还有「宿主在调用栈上执行沙箱代码
  时，脚本自己造的错经错误栈 API 取宿主函数」这一条（P1-1R）。第 1 轮看到了实施方把动作失败的错挪到微任务里的用意，
  但没有反问「脚本自己造的错呢」。
- 第 1 轮 P1-1 的修法 3（「顺带复核答复入口，在运行器侧只取原始值字段」）是对的、实施方也做到了，但它只覆盖**显式递送**；
  让红线 1 成立还需要处理**隐式的共享调用栈**。修法建议本身不完整，责任在审计侧，不在实施侧。

## 已核查无问题

| 项 | 结论与手段自检 |
|---|---|
| 宿主 → 沙箱的显式入口逐个过 | 入口全集：`runInContext(SB_SRC)`（不传入）、`fc.setup`（两个数）、`importModuleDynamically` 回调（返回沙箱 Promise）、`__start` / `__fn` 两个全局（沙箱函数）、`runInContext('__start(__fn)')`（不传入）、`fc.reply` / `fc.fatal`（`id` 是整数、结果与说明是 JSON 字符串）、`fc.tick()`（不传入）、`fc.outbox` 读取（方向是沙箱 → 宿主）。没有一处递宿主对象 / 函数 / `Error` / 原型。手段自检：同一遍排查在修前版本上会指出 `import()` 回调那一处，说明这遍排查看得见这类问题 |
| `import()` 路径的 V8 一侧 | 回调不抛（`fc.refuseImport` 同步只返回 Promise），所以不存在「回调抛宿主异常、V8 把它原样交回调用点」的路径；返回值恒为 rejected 的沙箱 Promise，不走「交回非模块命名空间对象 → V8 在调用方 context 造 `TypeError`」的分支。没带开关时 `TypeError` 建在调用方 context（沙箱），测试对照一 `:826-830` 佐证 |
| `fc.reply` 的 `resolve(undefined)` | 原始值；`JSON.parse` 是沙箱自己的，解出来的对象原型在沙箱 |
| 后端发出的 `err` | `driver.py:392-394`、`:401-403`、`:486-492`、`:497`、`:511-514`、`:518-522`、`:652-653`、`:675-677`：字段全是字符串 / 整数 / `None`。运行器侧另有两道闸不靠后端自觉 |
| 页面返回值进沙箱 | 只经 `JSON.parse(result)`，原型是沙箱的 `Object.prototype`；`__proto__` 键经 `JSON.parse` 只成自有属性 |
| `Object.getPrototypeOf` / 对象图 | 脚本够得着的对象原型全是沙箱的；测试 `:714-749` 深度遍历 + 对照（挂宿主函数 → `['hostFn']`）。六段源码只引用自己的参数与沙箱全局（逐段读过），没有任何宿主变量 |
| Proxy receiver 一类 | 宿主对沙箱对象触发 trap 的点：`Object.assign({}, done, …)`（`:678`，`done` 恒为沙箱内部普通对象，不是 Proxy）、`JSON.stringify` 的 `toJSON` / getter（receiver 是持有者本身）、`String(m.level)`。没有把宿主对象当 receiver 或参数递进 trap 的地方 |
| 定时器 / console / log / outbox | `addTimer` 记在沙箱自己的表里、由 `tick()` 驱动；`console` / `log` 只把格式化后的字符串放进 outbox；宿主读 outbox 方向是沙箱 → 宿主 |
| 原型归属断言真测了、带对照 | 是。node：真进程 `[true, true, 'threw:true']`，对照二（变异回宿主造错）→ `[false, false, 'object']`；答复 / 中止：后端直接递宿主对象与函数 → `extra` 不在、`keys` 只有 `code` / `name` / `step`，对照两道闸一起撤 → `'object'`；Python 真进程：`[True, True, 'threw ReferenceError', True]`。对照都要求主断言的那组值变掉，不是「没抛就算过」 |
| 整改引入的新 P0 / P1 | 没有发现。P1-1R 修前就存在 |
| P2-6 的拆分是否合规 | 六段在 vm 上下文里求值、段间只经返回值交接、全是沙箱对象，与红线 1 相容；最长 131 行 ≤ 150；没有登记例外 |
| 守卫扩面是否误伤 / 漏判 | **误伤**：`src` 下 `.js` / `.cjs` / `.mjs` 全量清点只有 `worker.cjs` 一个文件，它首行不是转译产物标记、不会被当产物跳过；`src` 下无 `package.json`（「`.js` 就是 CommonJS」属实）；解析不了的直接退出 2，不静默跳过；`vendor` / `node_modules` / 点开头目录不读。**漏判**：扩展名口径不对称——只有 `src` 收 `.cjs` / `.mjs`，`web/js` 与 `electron` 仍只收 `.js` / `.jsx`；这两个目录下当前 `.cjs` / `.mjs` 各 0 个，不漏文件，以后往那里放 `.cjs` 会量不到 |
| 基线是否只收紧 | `tests/function_length_baseline.json` 相对 HEAD：`routes.py` 266 → 222、`subagent_projection.py` 条目删除、`test_ai_browser.py` 267 → 264、`main.js` 702 → 698，无新增、无变长；`_notes` 为空（无例外登记）；`worker.cjs` 不在基线 |
| 守卫新用例是否是行为断言 | `test_js_scan_measures_node_scripts_under_src` 真调 `scan_js`：超线要红并报路径、登记后不报、读不懂要报、目录空了要报空转（`src(js)（1 个）` / `（0 个）`）；另两条既有沙箱用例补了 `src/k.cjs` 与「搬走」的对照 |
| `worker.cjs` 行数声称 | 手算：`sbBase` 66、`sbSelector` 42、`sbBridge` 120、`sbLocator` 131、`sbPage` 85、`sbEnv` 51、`execute` 78、`main` 28，与第 10.3 节「最长 `sbLocator` 131，其次 `sbBridge` 120、`sbPage` 85、`execute` 78」一致 |
| 测试计数声称 | 源码清点：`test_ai_browser_script.py` 73 个用例（58 + 15）、端到端 6 个；node worker 30 个（27 + 3）；`test_function_length.py` 12 个（11 + 1）。与第 10.3 节一致（通过数本轮未复跑） |
| 探针与输出是否自洽 | `scratch/probe_p11.cjs`（只取 `typeof`，`io.emit` 置空）九个用例与第 10.1 节表格逐项对上；`p11_final_before.out`：复现 `object`、归属 `same:false, inst:false, via:"object"`；`p11_final_after.out`：两条都是 `process is not defined`，六条对照出不去，「答复里塞对象」`e.extra` 为 `undefined` |
| Job Object 的澄清 | `src/main.py:275-349` 确有 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` + `AssignProcessToJobObject`，失败时静默返回并走 `taskkill /T` 兜底。`driver.py:135-137` 的注释属实 |
| 超时公式 | 20 + 41 + 300 + max(170, 60 + 50) + 5 = 536，余量 24 → 560；断言 `RUN_STEP_WORST > SCENE_LATEST` 钉住「慢的最后一步不再叠现场」；`_settle` 的 2 秒在余量内 |
| `_cap_waits` 给 `console` / `downloads` 补缺省 | 补的是 `0`，与端点缺省一致（`ai_browser.py:1939`、`_downloads_text`），无行为变化 |
| `_pick_node` / `_Retry` 会不会无限循环 | `skip` 每轮多一个候选，`_pick_node` 只返回不在 `skip` 里的，用尽后返回空串 → `RunnerError`（文案带「请换成 24 或更高的版本」）。有限 |
| `_act` 新增校验会不会误伤定位目标 | `_loc.Target` 没有 `__len__` / `__bool__`，恒为真且有 `find`，不会被 `:690-693` 误报 |
| P2-1 的杀进程兜底 | `_Worker.__init__` 先 `_alive.add(self)` 再起线程，线程起不来也留在存活表里由 `atexit` 收；`_start` 的 `w.send` 在 `except BaseException` 里先杀再抛；`run_script` 有 `finally` |
| 注释卫生 | 用守卫 `tests/test_comment_hygiene.py` 的同款规则（提交号 / 版本号 / 日期 / 内部编号 / 轮次）全文搜 `worker.cjs`、`driver.py`、`ai_browser_locators.py`、`ai_browser_script/__init__.py`：0 命中。手段自检：同一模式对 `ai_browser.py` 全文命中 6 处既有项（与第 1 轮的自检数一致），说明这条 grep 看得见这类标记。`mcp_server.py` 唯一命中是 `:2001` 的 MCP 协议版本字面量（代码，非注释，既有） |

## 未覆盖范围

- **没有运行任何测试、探针、node 进程**（任务约束）。P1-1R 链条第 3 步（`getFunction()` 对宿主帧的返回值）因此停在推演；
  实施方第 10.3 节的全部通过数未复跑，只核对了用例数、断言内容与留下的 tap / 探针输出。
- `Error.prepareStackTrace` 之外，同根因下还有没有第三条通道，只按源码推演想到的查了（`caller` / `arguments.callee`、
  Proxy trap 的 receiver、`toJSON` / `toString` 的 `this`、Promise reject reason、Symbol）；未实跑。
- `vendor/playwright-injected/injectedScript.js` 未读（第 1 轮同样未逐行读）。
- `tests/test_ai_browser_script.py` 第 1–5 节与 `tests/js/ai-browser-worker.test.mjs` 其余用例：按对账需要读了安全面、
  慢启动、换候选、现场门槛、超时对拍、命令行对拍、`waitForFunction` 离屏几条，其余未逐条读断言。
- `tests/test_ai_browser.py` / `test_ai_browser_engine.py` 的 208 条、端到端 6 条：未逐条读。
- `mcp_server.py`、`ai_browser.py`、`ai_browser_locators.py`：只读了整改涉及的函数；并行块混在同一文件里的改动未审。
- 打包 spec：仓库内无入库 spec，无法核对（P2-7）。
- `web/js/harness/ai-browser.js`、`ai-browser-e2e-host.cjs`：第 10 节整改未动，本轮未重读。

## 残余风险 / 需用户裁定

1. **P1-1R 先实跑再定。** 按发现里给的探针跑一次即可定夺（一分钟的事）：`[]` → 本轮 PASS；出现宿主帧 → P1 坐实。
2. **P1-1R 坐实后怎么修，需用户裁定**：只封错误栈通道并把声明改准（修法 1 + 3，成本低，但仍是同一个 isolate 里的
   猫鼠游戏），还是上根治方案（修法 2，新增依赖与打包面）。这和「给模型的工具里不许存在任何裸连通道」是不是硬线是同一个问题。
3. **P1-1 / P1-1R 是否按 P0 对待**：与第 1 轮留给用户的裁定相同，本轮不替用户定。
4. **封掉错误栈之后，同一根因还剩 `Function.prototype.caller` 一类**：靶子是「宿主直接调用的沙箱函数」
   （`fc.outbox.splice` 被脚本换成非严格函数后读 `splice.caller`）。目前挡着它的是 `worker.cjs:1` 的 `'use strict'`——
   宿主函数全是严格模式，V8 不经 `caller` 交出严格模式的调用者。这是凭 V8 行为的判断，**同样未实跑**，源码里也没有注释
   说明这一行是安全相关的事实。修 P1-1R 时一并加一条测试钉住。
5. **基线文件混着并行块的在途差异**：`tests/function_length_baseline.json` 里 `routes.py`、`subagent_projection.py`、
   `main.js` 三项的收紧不属于 E（实施方自己也写了「只动了属于我的那一行」）。提交时按 `AGENTS.md`
   「同文件混入他人改动时报用户裁定」处理。
6. **打包前必须补**（P2-7，按用户令留到最后）：运行器与 Playwright 资产两样都要进安装包。
7. 设计 §4.12 两项提速小项未做，待用户定（P3-13）。
8. 《实现说明》里函数长度守卫的目录下限那一没同步多出来的 `src(js)`（文档类，实施方已列为遗留）。

## 自验基线

- **未运行**：任何 pytest / node --test / 探针 / 端到端 / 全量；没有起任何 node 进程。
- 只读做了：`worker.cjs`、`driver.py` 逐行通读；整改涉及的 `mcp_server.py` / `ai_browser.py` / `ai_browser_locators.py` /
  `main.py` 函数原文；`fn-length.mjs` 全文与 diff、`test_function_length.py` 的 diff 与守卫本体、基线全文与 diff；
  安全面测试用例原文；实施方探针源码与两份输出、tap 输出；`src` 下脚本文件与 `package.json` 全量清点；
  六段与顶层函数行数手算；用例数清点。
- 读稿方式：同第 1 轮，以源码与断言为准，实施报告只当索引。

## 好活点名

1. **P1-1 指名入口修得干净，而且是对的修法**：不在宿主造任何东西，把造错这件事整个交给沙箱的微任务；测试是真进程、真行为，
   两道对照（少开关、变异回宿主造错）都要求主断言那组值变掉。
2. **答复与中止入口是纵深防御，不是单点**：JSON 化 + 错误类只收原始值，两道闸各挡一半；测试对照写明「两道闸一起撤才漏」。
3. **P2-6 没有走「登记例外」那条路**：拆六段（每段只引用自己的参数与沙箱全局）+ 扩守卫；守卫新用例四条行为对照齐全；
   基线只收紧、`_notes` 为空。扩面没有误伤（`src` 下只有这一个脚本）。
4. **诚实声明**：实施报告「已知限制」如实写了「脚本同步段里 `new Error().stack` 仍可见运行器路径」；P3-14 澄清了 Job Object
   的事实并经核对属实；第 9 节的过程失误照记。P1-1R 的问题是把这件事的影响只看到「路径可见」，不是隐瞒。
5. **驱动整改的测试普遍带变异对照**，`_mutated` 助手要求每一对替换恰好命中一次——对照自己失效时会先红。
6. **实施方的探针克制得当**：只取 `typeof`、不碰拿到的东西、不联网、不读文件。
