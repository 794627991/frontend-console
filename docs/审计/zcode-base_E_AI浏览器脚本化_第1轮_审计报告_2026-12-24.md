# 对抗审计报告：第 4 步 E（AI 浏览器脚本化增强）第 1 轮

- **git 版本**：`00e3733bedbf42577a573e44d55b76f222431ccc`（v4.1.0-a802，ZCode 换基座第二阶段收口）
- **审计日期**：2026-12-24
- **收笔时点**：工作区，相对 `00e3733b`，未提交改动。行号取自审计读稿时的工作区文件（E 相关文件最后修改于当日 01:07–03:57）。
  工作区同时有 A-1 / A-2 / A-3 的在途改动（`web/js/harness/flow/*`、`composer/*`、`base.js`、`zcode_*` 等），
  **不在本报告范围**；实施报告提到的 `test_dep_graph_snapshot_matches_disk` 差异按派单口径未计入。
- **审计方法**：白盒只读。读源码、diff、测试、设计、实施报告；`git diff` / `grep` / 清点脚本 / 哈希实测。
  **未运行任何测试、未起浏览器、未联网**（任务约束）。
- **范围**：
  - 新增：`src/harness/ai_browser_script/{__init__.py,driver.py,worker.cjs}`、`src/harness/ai_browser_locators.py`、
    `vendor/playwright-injected/*`、`tests/test_ai_browser_script.py`、`tests/js/ai-browser-worker.test.mjs`、
    `tests/js/ai-browser-e2e-host.cjs`
  - 修改：`src/harness/{ai_browser.py,ai_browser_refs.py,mcp_server.py,bridges.py}`、`skills/ai-browser/SKILL.md`、
    `web/js/harness/ai-browser.js`、`tests/{test_ai_browser.py,test_ai_browser_engine.py,test_js_tooling.py,route_inventory.json,function_length_baseline.json,helpers/import_all_child.py}`
- **基准**：`docs/规范/审计规范.md`；`AGENTS.md`；`docs/设计_AI浏览器增强_脚本化与提速_2026-12-23.md`（含用户拍板 4 项）

## 结论

**P0 0 条、P1 1 条、P2 8 条（其中 1 条为测试类，不计修复轮次）、P3 15 条。判 FAIL。**

唯一的 P1 在安全边界：运行器的 `import()` 拒绝回调把宿主造的 `Error` 对象递进了沙箱，脚本一行就能顺着
`constructor` 拿到宿主 `process`，再往外就是网络与本机调试口——产品源码里「宿主对象一个不进沙箱」「CDP 仍只有
后端一条路」「沙箱里没有网络」的声明不成立。是否按 P0（CDP 铁律 / 凭据通道）对待，需用户裁定（见该条与文末）。

四项拍板的落地情况：① 资产已入库，清单与实测相符；② `browser_script` 的参数、默认与上限全部对上；
③ `browser_run` 清干净，`browser_*` 实数 20、`devtools_*` 4 个未动；④ 方法论已并入 `fc-ai-browser` 技能。

## 发现明细

### P1-1【已证实】`import()` 的拒绝回调把宿主 `Error` 对象递进沙箱，脚本一行即可拿到宿主 `process`，「宿主对象不进沙箱 / CDP 只有一条路」的源码声明不成立

- **位置**：`src/harness/ai_browser_script/worker.cjs:538-545`（`execute` 里 `new vm.Script(...)` 的 `importModuleDynamically` 回调）。
  声明处：`worker.cjs:9-12`（红线 1）、`worker.cjs:16-18`（红线 3）、`src/harness/ai_browser.py:33-34`、
  `src/harness/ai_browser_script/driver.py:13` 与 `:20-22`。
- **证据**：
  1. 回调在**宿主**造错并抛出：`const e = new Error('脚本里不能 import()…'); e.code = 'scope'; e.stack = …; throw e;`（`:541-544`）。
     V8 把同一个异常对象交回沙箱的 `import()` 调用点，不做跨上下文包装。
  2. 这一点由既有测试实测钉住：`tests/js/ai-browser-worker.test.mjs:799` 让脚本 `catch (e)`，`:813-816` 断言
     接到的对象带 `code === 'scope'`、`stack === 'Error: ' + message`——这两个属性正是回调写在宿主对象上的，
     沙箱自己造的 `TypeError` 不可能有。实现者也在 `worker.cjs:72-73` 写明「import() 被拒时交回的那个错是运行器那一侧造的，
     原型不在这个上下文里」。
  3. 宿主 `Error` 实例的原型链属于宿主：`e.constructor` 是宿主 `Error`，`e.constructor.constructor` 是宿主 `Function`，
     `Function('return process')()` 得到宿主 `process`。同一条链在同一用例 `:782-792` 有对照（把宿主 `URL` 类挂进上下文后
     `new URL(…).constructor.constructor('return process')()` 返回 `'object'`）。
  4. `--permission` 只拦文件、子进程、worker、原生模块，**不拦网络**（设计 §4.8.1 自述）。拿到 `process` 后经
     `process.mainModule.require('http' / 'net')`（或宿主 `Function` 内的 `import()`）即可发请求。
- **复现输入**（本审计按约束未实跑，供主会话一步验证）：

  ```js
  let p;
  try { await import('x'); } catch (e) { p = e.constructor.constructor('return process')(); }
  return typeof p;        // 现状预期 'object'（已到宿主）；修后应抛出或得到 'undefined'
  ```

- **后果**：模型写的脚本（或被页面内容诱导写出的脚本）可以从运行器进程直连 `http://127.0.0.1:9222/json`（端口写死），
  接上工具本体页面的调试 WebSocket，在工具本体里执行任意 JS（读设置里的密钥、改界面）；也能从用户机器发任意 HTTP。
  全程不经 AI 浏览器，用户在分屏里看不到任何操作——这正是「CDP 铁律」与「AI 操作时用户能看着」要防的事。
  正常使用不触发：随手写 `import()` 只会得到一句「不许 import」，只有刻意构造 `constructor` 链才出得去。
- **修法**：
  1. 回调不要抛宿主对象。在沙箱上下文里造错再抛，或交回一个在沙箱里被拒的 Promise，例如
     `importModuleDynamically: () => Promise.reject(vm.runInContext('new Error("脚本里不能 import()…")', ctx))`。
  2. 补行为断言：`try { await import('x'); } catch (e) { return e.constructor === Error && e instanceof Error; }`
     必须为 `true`，并带变异对照（现状必为 `false`）。
  3. 顺带复核答复入口：`fc.reply` / `fc.fatal` 对后端 `err` 只做浅拷贝（`worker.cjs:443-459`）。当前后端发出的
     `err` 只有原始值（`driver.py:298-322`、`:329-331`、`:484-487`），安全；建议在运行器侧只取原始值字段，不靠后端自觉。
- **定级说明**：判 P1 的依据是「产品源码注释的声明与实现不符」，且触及 CDP 铁律的结构性保证。没有判 P0，因为不存在既成的
  违规操作或泄露，需要恶意脚本主动走这条链；设计 §4.8.1 也已声明「node:vm 不是安全边界、不追求密码学强度、权限模型不管网络」。
  但设计同时写的是「**不提供**动态 import 回调（`import()` 直接抛错）」——实现为了中文报错提供了回调，正是这一步偏离把宿主
  对象送了进去。是否按 P0 对待，需用户裁定。

### P2-1【已证实】`_Worker.send` 用 `ensure_ascii=False` 加严格 UTF-8 编码：遇到孤代理字符就抛异常，两条路径分别造成进程泄漏与结果丢失

- **位置**：`src/harness/ai_browser_script/driver.py:156-158`（`send`）、`:218-236`（`_start` 末尾 `w.send`）、
  `:496-508`（`run_script` 只接 `RunnerError`）、`:492`（`_drive` 里 `w.send(rep)`）
- **证据**：`(json.dumps(obj, ensure_ascii=False, default=str) + "\n").encode("utf-8")`。Python 的 UTF-8 编码器对
  `\ud800`–`\udfff` 抛 `UnicodeEncodeError`，而 `ensure_ascii=False` 不会把它们转成转义序列。
- **触发与后果**：
  - **路径 A（脚本参数）**：`script` 含孤代理字符时 `_start` 在 `w.send(...)`（`:235`）抛出。此时 node 进程已拉起、
    三条 IO 线程已开，异常不是 `RunnerError`，`run_script` 第一个 `try` 不接，第二个 `try/finally` 没进去，
    **`w.kill()` 不执行**。运行器等不到 stdin 首行，常驻到主进程退出。模型看到「AI 浏览器操作失败：UnicodeEncodeError(…)」。
  - **路径 B（页面文本）**：页面上只要有孤代理字符（被截断的 emoji 昵称、损坏的数据常见），`snapshot` / `innerText` /
    `allInnerTexts` / `evaluate` 的答复就发不出去。`_drive`（`:492`）抛出，`finally` 会杀进程，但**已完成的步骤与日志全部丢失**，
    模型只看到一句编码异常，而不是页面内容。
- **修法**：`send` 改用 `ensure_ascii=True`（或 `.encode("utf-8", "surrogatepass")` 前先 `errors="replace"`）；
  `run_script` 把 `_start` 也放进 `try/finally`，任何异常都杀进程。

### P2-2【已证实】预算判定排在读结束消息之前：最后一步在预算内开始、跨过截止线做完，脚本被报成「超时」，返回值丢失

- **位置**：`src/harness/ai_browser_script/driver.py:452-457`（每轮开头先判 `deadline`）、`:489-493`（`_do` 后送出答复）
- **证据**：`_do` 返回并 `w.send(rep)` 后直接回到循环顶部，此时若已过 `deadline` 就返回 `_budget_out`，
  不再读运行器随后的 `done`。带等待参数的动作不会跨线（`_cap_waits` 压到剩余预算），会跨线的是不带等待的：
  `screenshot`（最坏 `RUN_STEP_WORST` 170 秒）、`snapshot`、`reload`（10 秒，未压）、页面函数等满 CDP 10 秒。
  被替换的 `_run` 是循环走完即返回成功，没有这个问题。
- **触发**：剩余预算小于一步上述动作的耗时。
- **后果**：页面已被改、脚本其实正常结束，模型却收到「脚本超时（预算 N 秒）…先 page.snapshot() 看页面现在什么样，再决定
  接着做哪一段」，拿不到 `return` 值（抓取的数据丢失），可能重跑整段造成重复提交。
- **修法**：送出答复后先非阻塞取走队列里的 `log` / `done`，遇到 `done` 按结果收尾；只有下一条是 `call` 且已过线才报预算。

### P2-3【已证实】「不出声」计时从 `_drive` 起算，把 node 冷启动算在 5 秒里；启动慢时报「脚本有停不下来的同步代码」

- **位置**：`src/harness/ai_browser_script/driver.py:451`（`quiet_since = time.monotonic()`）、`:456-457`、`:52`（`SYNC_MAX = 5.0`）
- **证据**：`quiet_since` 在拉起进程之后才开始计，但运行器要读完首行、建上下文、编译脚本才有第一条输出。
  设计实测空启动 200–245 毫秒，余量约 4.7 秒。
- **触发**：机器高负载、杀毒软件首次扫描 `node.exe`、随包 node 冷读，启动超过 5 秒。
- **后果**：一步没做的脚本被告知「停不下来的同步代码（多半是死循环），已被打断；已做 0 步」，模型去改一段没问题的脚本。
- **修法**：收到运行器第一条消息之前用单独的、更宽的启动上限（如 30 秒）；首条消息到了再起算不出声时间。

### P2-4【已证实】`_fmt_script` 把中途的「动作参数错」一律说成「还没开始做动作就失败」，与同一句后面的「已做完 N 步」自相矛盾

- **位置**：`src/harness/mcp_server.py:832-835`；成因在 `src/harness/ai_browser_script/worker.cjs:89-102` 等处同步抛出的
  `argument` 错（不经过 `fc.call`，没有 `step`，`:395-406`）
- **证据**：`where = "还没开始做动作就失败" if error.get("code") in ("syntax", "argument", "runner") else "脚本"` 只看 `code`，不看步数。
- **触发**：脚本做到一半出现同步参数错——`page.locator('#q').fill('')`、`.nth(-1)`、`selectOption([...])`、
  `filter({ has: 'x' })`、访问 `document`（`scope`）。
- **后果**：模型看到「失败：脚本失败：还没开始做动作就失败：fill 的文字 要给一个非空字符串（code=argument）」，
  紧跟「已做完 2 步：goto、click」。页面已被改了两步却被告知没开始，模型可能从头重跑。
- **修法**：按 `n_steps` 判——大于 0 时写「脚本在第 N 步之后失败」，等于 0 才说「还没开始」；
  `tests/test_ai_browser.py` 的 `test_mcp_browser_script_text_brings_back_the_result_logs_and_where_it_failed` 补这一形态。

### P2-5【已证实】`find_node()` PATH 优先：PATH 上是旧版 node 时 `--permission` 不被识别，模型只看到「运行器意外退出（退出码 9）」

- **位置**：`src/harness/ai_browser_script/driver.py:223-233`（`_start`）、`:391-397`（`_runner_died`）；`src/harness/zcode_conn.py:86-93`
- **证据**：命令行固定带 `--permission`（`driver.py:231`）。该开关 Node 22.13 / 23 起才有，更早的版本启动即报
  `bad option` 并以 9 退出。`find_node()` 先取 PATH 上的 `node.exe`，随包的 `offline_runtime\node\` 排在后。
  可操作文案（「请安装 Node.js（24 或更高）…」）只在 `find_node()` 返回空时出现。
- **触发**：用户机器 PATH 上的 node 低于 22.13（开发机常见的 18 / 20 / 早期 22）。
- **后果**：`browser_script` 每次都失败，报英文技术错；`browser_run` 已退役，这类机器上没有可用的多步工具。
- **修法**：识别「开关不认」（退出码 9 且 stderr 含 `bad option`）并转成 `RunnerError` 文案；或运行器优先用随包 node。

### P2-6【已证实】`worker.cjs` 完全不在函数长度守卫的扫描面内，`sandboxApi` 实测 451 行（上限 200）

- **位置**：`src/harness/ai_browser_script/worker.cjs:43-493`；`tests/test_function_length.py:33`（`PY_DIRS`）、
  `tools/js-tooling/fn-length.mjs:4` 与 `:38`（只扫 `web/js`、`electron` 下的 `.js` / `.jsx`）
- **证据**：守卫的 Python 面是 `src|tools|tests` 下的 `.py`，JS 面不含 `src/`，也不认 `.cjs`。本审计按括号配平量得
  `sandboxApi` 451 行；其余顶层函数 `execute` 78、`main` 28。`driver.py`（35 个函数）与 `ai_browser_locators.py`（40 个函数）无超线。
- **后果**：实施报告「函数 ≤150 行（弹性 200）——守卫绿」属实，但只说明守卫没看到；以后 `src/**/*.cjs` 新增的函数都不受这条纪律约束。
  AGENTS.md「函数长度」是「再长不许」的明令，且「新冒出来的超线函数不许进基线」。
- **修法**：`fn-length.mjs` 把 `src` 下的 `.cjs` / `.mjs` / `.js` 纳入扫描；`sandboxApi` 按沙箱侧的几段源码拆开
  （宿主接力传值、不挂 `globalThis`，与现有约束相容），或登记进基线并写明理由。需用户裁定（见文末）。

### P2-7【推演】运行器与 Playwright 资产是否随包未经证实；实施报告的遗留清单漏了资产

- **位置**：`src/harness/ai_browser_script/driver.py:200-202`（`worker_path`）、`src/harness/ai_browser_locators.py:186-187`
  （`_asset_path` → `VENDOR_DIR`）与 `:200-202`（读不到报 `asset`）；仓库内 `src/build.py`、`electron/`、`tools/` 对这两个路径
  零引用，也没有入库的 spec
- **触发条件链**：安装包的 datas 没带 `src/harness/ai_browser_script/worker.cjs` 与 `vendor/playwright-injected/*` →
  `worker_path()` 指向的文件不在 / `_source()` 读不到。
- **后果**：安装版 `browser_script` 报「脚本运行器的文件不在…安装包可能不完整」；若只带了运行器没带资产，
  `page.locator` / `getByRole` / `waitForSelector` 全部报 `asset` 错。`browser_run` 已删，安装版净减一个多步工具。
- **修法**：打包前把两样都进 spec 的 datas，并加一条守卫比对 datas 与实际文件（设计 §7 风险 6 的对策）；
  遗留清单补上 `vendor/playwright-injected/injectedScript.js`。按用户令打包留到最后，不阻塞本轮。

### P2-8（测试类，不计修复轮次）【已证实】两条安全面的断言只验了一半

- **位置与证据**：
  - (a) `tests/test_ai_browser_script.py:1292-1303` 名为「…keeps the sandbox closed」，对 `import()` 只断言
    `[e.code, e.message]`；`tests/js/ai-browser-worker.test.mjs:751-793` 同样没验接到的错误对象属于沙箱。P1-1 正是从这个缺口漏出去的。
  - (b) `waitForFunction` 的离屏拦截没有任何行为断言：`tests/test_ai_browser_script.py:604-627` 只验基线次数与超时；
    端到端 `:1854-1887` 只覆盖 `page.evaluate` 与 `locator.evaluate`。实现（`ai_browser_locators.py:650-673`）读码是对的。
  - (c) `tests/test_ai_browser_script.py:1376-1383` 的「不留入口」是源码字符串比对；行为面的「仍是 20 个」由
    `tests/test_ai_browser.py:1411-1414` 钉住，本审计另行清点相符。
- **后果**：测试名声称验了沙箱封闭，实际没验；下一个改动若碰坏 `waitForFunction` 的检测不会变红。
- **修法**：随 P1-1 补原型归属断言；补一条「`waitForFunction` 藏元素 → `offscreen`」的行为断言（假 CDP 或端到端）。

### P3-1【已证实】`op_loc_eval` 里 `expr = _fn_expression(d)` 是死赋值

- **位置**：`src/harness/ai_browser_locators.py:492`
- **证据**：随后用的是 `str(d.get("fn"))`（`:505`），`expr` 没有被读。
- **后果**：无行为影响，读起来像要执行它。
- **修法**：只保留「fn 非空」的校验，去掉变量。

### P3-2【已证实】`_BASE_OPS` 里的 `"navigate"` 运行器从不发

- **位置**：`src/harness/ai_browser_script/driver.py:81`
- **证据**：门面发的是 `goto`（`worker.cjs:279`），由 `loc.OPS` 接（`ai_browser_locators.py:708`）。
- **后果**：无；只有伪造协议帧才到得了，且它与 `goto` 的等待口径不同。
- **修法**：从表里去掉。

### P3-3【已证实】两处注释与实现有出入：`_cap_waits` 说「缺省值比剩余还大时也压」，动作类不压；`reload` 的等待不压

- **位置**：`src/harness/ai_browser_script/driver.py:256-258`、`:64`（`_ACTION_TIMEOUT` 的缺省是 `None`）、`:65-75`（无 `reload`）
- **证据**：`if default is None: return`；`_reload` 固定等 `_SLOW_LOAD`。
- **后果**：不带 `timeout` 的动作在预算只剩不到 3 秒时最多多占 3 秒，MCP 余量足够。
- **修法**：改注释，或给动作类补缺省并压。

### P3-4【已证实】失败文案重复：「失败：脚本失败：」；预算用完时成了「失败：脚本失败：脚本：脚本超时」

- **位置**：`src/harness/mcp_server.py:834-835`
- **证据**：`head = "失败：脚本失败：%s：%s"`；`where` 的另一支是「脚本」。`tests/test_ai_browser.py` 把它钉成了预期。
- **后果**：模型多读三个「脚本」，无歧义但难看。
- **修法**：`head = "脚本失败：%s：%s"`，同步测试预期。

### P3-5【已证实】网址协议不对时脚本侧 `code` 是 `page`，技能与工具描述把导航失败写作 `nav`

- **位置**：`src/harness/ai_browser.py:972-978`（`_check_url` 抛 `AiBrowserError`）、`:1046-1047`（只有回执带 `errorText` 才是 `NavError`）
- **证据**：端到端 `tests/test_ai_browser_script.py:1849` 断言 `blocked == ["page 只接受 http/https 网址"] * 3`。
- **后果**：脚本里 `if (e.code === 'nav')` 接不住协议错。
- **修法**：`_goto` 里把 `_check_url` 的错包成 `NavError`，或在技能里写明。

### P3-6【已证实】运行器自身出错时发两条 `done`

- **位置**：`src/harness/ai_browser_script/worker.cjs:593-596` 与 `:606`
- **证据**：`catch` 分支 `done = emit(...)` 已写出一次，`break` 后末尾又 `emit(Object.assign({}, done, …))`。
- **后果**：后端取第一条即返回，第二条无人读，无害。
- **修法**：`catch` 里只赋值不 `emit`。

### P3-7【已证实】MCP 超时公式没计失败现场快照与杀进程等待

- **位置**：`src/harness/mcp_server.py:672-675`
- **证据**：560 = 20 + 41 + 300 + 170 + 29。`_out`（`driver.py:376-379`）在预算用完后再取一次快照，CDP 卡死时每条 `eval`
  等满 10 秒（`devtools_cdp.py:440`）；`kill()` 里 `wait(timeout=5)`。
- **后果**：预算用完 + 最后一步截图等满 + CDP 卡死时，29 秒余量可能被吃穿，MCP 先超时。
- **修法**：公式补上这两项，或给 `_scene` 加总超时。

### P3-8【已证实】`_args_summary` 的异常回退不脱敏

- **位置**：`src/harness/mcp_server.py:195-199`
- **证据**：`except Exception: s = str(args)` 会把脚本原文带回摘要。参数来自 MCP 的 JSON，正常不可达。
- **后果**：当前无；加固项。
- **修法**：回退分支同样先过 `_shown`。

### P3-9【已证实】中间值没有总量上限，运行器没设堆上限

- **位置**：`src/harness/ai_browser_locators.py:540-550`（`ALL_TEXT_FN`：5000 项 × 10000 字符）、`worker.cjs:271-275`（`arg` 任意大）
- **后果**：大列表页上 `allInnerTexts()` 可能让几十 MB 经 CDP → Python → 管道 → node；脚本可在同步段里撑内存到 OOM。
- **修法**：`op_loc_all` 加总量上限；运行器加 `--max-old-space-size`。

### P3-10【已证实】「后端推的每种 op 前端都有文案」的守卫漏扫 `ai_browser_locators.py`

- **位置**：`tests/test_ai_browser.py` 的 `_assert_every_pushed_op_has_text`
- **证据**：只拼了 `ai_browser.py` 与 `driver.py`；`ai_browser_locators.py:479`、`:493`、`:654` 也推帧（`eval` / `wait`，前端都有）。
- **后果**：当前不会坏；以后在定位引擎里新增 op 无人钉。
- **修法**：扫描面加上 `ai_browser_locators.py`。

### P3-11【已证实】`_live["last_ref"]` 现在可能留着定位目标，改变了单步工具的一个边界行为

- **位置**：`src/harness/ai_browser.py:693`、`:528-536`
- **证据**：导航后引用表清空，引用号路径的 `_last_oid` 返回 `None`；定位目标路径按旧选择器在新页面上重新查。
- **后果**：脚本跑完并导航后，不带 `ref` 的 `browser_press` / `browser_type` 会按旧选择器找一个可编辑元素点一下来夺焦点，
  而引用号路径在同样情形下报「拿不到键盘焦点」。
- **修法**：`_refs.reset()` 的三处同时清 `_live["last_ref"]`。

### P3-12【已证实】`ref` 给成非字符串时报错文案变了

- **位置**：`src/harness/ai_browser.py:680-684`、`src/harness/ai_browser_refs.py:426-428`
- **证据**：旧版 `str(ref).strip()` 后报「引用 123 不在最近一份快照里」；新版把数字原样传给 `refs.act`，抛 `AttributeError`。
- **后果**：MCP 的 schema 会拦类型，实际难触发；触发时看到「AI 浏览器操作失败：'int' object has no attribute 'find'」。
- **修法**：`_act` 对既非字符串又无 `find` 的落点报参数错。

### P3-13【已证实】设计 §4.12 的三项提速小项只落了一半

- **证据**：同文档导航识别与 `waitUntil` 只在脚本的 `page.goto`（`ai_browser.py:1032-1055`），单步 `browser_navigate` 仍最多等 10 秒 load；
  第 3 项（单步失败自动附快照）未做。设计标为「可并入」，实施报告未明说未做。
- **后果**：无错误，只是对账差异。
- **修法**：在交接文档里记一笔「未做，待定」。

### P3-14【推演】主进程在「答复发出的 5 秒窗口」内退出时，卡在同步死循环里的运行器没人杀

- **位置**：`src/harness/ai_browser_script/driver.py:210-215`（Windows 用 `CREATE_NO_WINDOW`，无 Job Object）
- **触发条件链**：脚本在 `await` 之后死循环 → 后端正等 5 秒判杀 → 这 5 秒内主进程退出。
- **后果**：一个 node 进程长期占满一个核，直到用户手动结束。
- **修法**：Windows 上把运行器放进 Job Object，或 `atexit` 兜底。

### P3-15【已证实】技能写 `type(text)`「逐字」，对非 ASCII 或超 120 字符不成立

- **位置**：`skills/ai-browser/SKILL.md:85`；`src/harness/ai_browser.py:605-612`
- **后果**：既有行为，模型预期略有落差。
- **修法**：技能补一句。

## 需用户裁定

1. **P1-1 是否按 P0 对待。** 触及两条 P0 判据的边缘：一是「CDP 铁律」（脚本可裸连 9222 操作工具本体），
   二是「泄露凭据」（经调试口可读工具本体里的设置）。本审计判 P1 的理由：无既成事实、需恶意脚本、设计已声明 vm 不是安全边界。
   若用户认为「给模型的工具里不许存在任何裸连通道」是硬线，应改判 P0。
2. **P2-6 是否按违纪升级、`sandboxApi` 能否作为登记在案的例外。** AGENTS.md 的字面是「再长不许」；
   实际后果只有可维护性，本审计判 P2。
3. **P2-7 打包前必须补。** 本轮不阻塞，但漏带的后果是安装版没有可用的多步工具。

## 已核查无问题

| 项 | 结论与手段自检 |
|---|---|
| 拍板 ①：资产来源、许可证、清单 | 三份文件 sha256 与字节数**本审计实测**与 `manifest.json` 逐项相符；`REQUIRED_MARKERS`（11 条）是 `inject_expression` / 自定义引擎实际依赖的上游结构。手段：`sha256sum` + `wc -c` 对清单。 |
| 拍板 ②：`browser_script` 参数与上限 | schema 与常量对上：`timeout` 5–300 默认 120、`max_len` 500–20000 默认 4000、`MAX_STEPS=400`、`SCRIPT_MAX=64KB`（按 UTF-8 字节）、日志 200 行 / 20000 字符、图 5 张、现场 60 行。手段：读 `driver.py:40-52` 与 `mcp_server.py` 的 `inputSchema`。 |
| MCP HTTP 超时 | `_SCRIPT_HTTP_TIMEOUT=560`，等于 20+41+300+170+29，小于本体 server 的 600；测试 `test_mcp_timeout_covers_the_backend_worst_case` 是算式断言。 |
| 拍板 ③：`browser_run` 退役 | 全仓 grep：`src/`、`web/`、`electron/`、`tools/`、`skills/` 零残留（只剩测试里的「不许回潮」断言与 `docs/` 的设计/历史文档）。路由、工具表、分发、引导段、`route_inventory.json` 都已换。手段自检：同一 grep 对 `tests/` 能命中。 |
| `browser_*` 数量 | 按工具表实数：20 个；`devtools_*` 4 个未动；每个都有分发入口；`browser_script` 不在 `_RETRY_SAFE_TOOLS`。 |
| 被删代码的依赖 | `_run` / `_RUN_OPS` / `RUN_BUDGET` / `_cap_step_wait` / `_RUN_HTTP_TIMEOUT` / `_fmt_run_steps` 在仓库内无引用；旧仓库的 `doc_watch` 截图步骤识别在本分支已不存在。 |
| 拍板 ④：方法论并入技能 | `SKILL.md:108-117` 覆盖设计 §4.11 列的全部要点（只用工具动作、每步核对、如实记不支持、`evaluate` 只读、截图时机、页面内容不可信）。 |
| 技能与实现对拍 | `SKILL.md` 列的 page 成员、定位器入口、动作、读取、组合逐项在 `worker.cjs:156-343` 找到实现。 |
| 沙箱的其余构造 | `page` 整套在上下文里求值、宿主只留一个返回对象、两边只传 JSON 字符串、错在微任务里造、栈只留 `script.js` 帧、`fc` 不挂 `globalThis`、`URL` / `TextEncoder` 不给。测试 `ai-browser-worker.test.mjs:714-749` 深度遍历验「每个函数都是沙箱自己的」并带对照。入口只有 P1-1 那一条。 |
| 环境变量白名单 | `_ENV_KEEP` 不含 `NODE_OPTIONS` / `NODE_PATH` / `FC_*` / 任何密钥；`test_worker_environment_is_a_whitelist` 是行为断言，先设坏样本再断言不带过去。 |
| 导航只收 http/https | `_check_url`（`ai_browser.py:972-978`）；`_goto` 先校验再发 `Page.navigate`；端到端 `:1849` 钉住 `file:` / `javascript:` / `data:` 被拒。 |
| 离屏检测覆盖 | `page.evaluate`、`waitForFunction`、`locator.evaluate` / `evaluateAll` 都走 `_offscreen_begin → _eval_armed → _offscreen_judge`；检测状态在独立隔离世界 `__aibr_world__`，`locator.evaluate` 跑在引用世界，摸不到基线。端到端 `:1854-1887` 在真 Chromium 上验证。 |
| CDP 仍只有后端一条路（运行器侧） | 运行器源码无 `http` / `net` / `ws` 引用，不拿地址与端口；白名单 `devtools_cdp._caller_allowed` 按「调用栈里有 `ai_browser` 帧」放行，新模块经 `_script → driver` 的链满足，无需改白名单（与设计一致）。**但见 P1-1。** |
| 调用摘要脱敏 | 脚本原文只经 `_args_summary → _report` 一路上报，无日志旁路（grep `log.*args` 无命中）；`script` 换成「脚本，N 行」有行为断言。技能如实写明「仍然留在会话记录里」。 |
| 真实输入与可见操作 | 动作表是端点原函数（`click → _mouse`、`type → _insert_text`、`press → _key`），`_ui` 帧照推；端到端 `:1697-1708` 钉住 `isTrusted` 与帧序列。 |
| 持锁与会话归属 | `/api/ai_browser/script` 套 `_op`：拿锁后认一次 `sid`，整段脚本期间 `_caller["sid"]` 不变，帧都带它。 |
| 现有 20 个工具行为 | `_act` 只有脚本给了 `timeout` 才透传（有行为断言）；`ActError` 是 `AiBrowserError` 子类，HTTP 响应口径不变；`_eval_api` 的执行路径与 HEAD 逐行等价。差异只有 P3-11、P3-12，以及「表达式抛异常且有软警告时多推一条状态条警告」（无害）。 |
| 前端改动 | 只加一行文案分支，不涉及定时器、`rAF`、`window` 导出。 |
| 协议健壮性 | 非 JSON 行、非 dict、布尔 `id` 一律丢弃；EOF、非零退出、起不来各有文案；步数超限走 `fatal`；`queue.Empty` 续等。 |
| 注释卫生 | 新文件与 E 新增行无日期 / 版本号 / 章节号 / 轮次。手段自检：同一模式对 `ai_browser.py` 全文命中 6 处既有日期。 |
| 后端模块化 | 新子包 `__init__.py` 只放说明、顶层零导入；`_script` 用函数内相对导入避开循环；`import_all_child.py` 已登记三个新模块。 |
| 隔离端到端夹具 | 前置自证落点、被测进程自报八项路径与端口、`inside()` 判定函数自检、`port != 9222`、窗口从未显示、收尾核对无残留进程与 9222 监听状态。符合 AGENTS.md。 |
| `test_role_smoke` 两条红的归因 | worktree 的 `.git` 确为文件；`src/harness/version.py:161` 的 `isdir` 判定会跳过 `git log`，登记项整轮没人尝试。归因成立（实施报告把文件写成了 `src/core/version.py`，应为 `src/harness/version.py`）。 |

## 与实施报告的对账

| 实施报告的说法 | 对账 | 依据 |
|---|---|---|
| 「函数 ≤150 行（弹性 200）——守卫绿」 | **声明不实** | 守卫绿属实，但不覆盖 `worker.cjs`；`sandboxApi` 451 行（P2-6） |
| 「按设计 §4.8 安全边界严格实现——脚本上下文无 require / process / fetch / import」 | **部分属实** | 能力面上成立；`import()` 路径递进宿主对象（P1-1） |
| 「不改既有 20 个工具除 `browser_run` 退役外的行为」 | **基本属实** | 两处边界差异（P3-11、P3-12），均无错误结果 |
| 「既有工具的行为没变…239 条既有用例全绿」 | 未复跑 | 任务约束不跑测试；断言内容与自述相符 |
| 「58 passed / 27 / 27 / 297 passed / 端到端 6 / 6」 | 未复跑 | 同上；端到端 6 条用例存在，断言覆盖自述的各点 |
| 「端到端抓到三个真 bug…各补了一条回归」 | 属实 | `test_the_glue_and_the_custom_engines_query_with_a_root`（`:332`）、`test_node_functions_get_the_element_as_the_first_argument`（`:900`）、`test_a_screenshot_in_a_script_brings_the_image_back`（`:1171`）都在且带对照 |
| 「遗留：打包 spec…`worker.cjs` 要随包」 | **清单不全** | 漏了 `vendor/playwright-injected/injectedScript.js`（P2-7） |
| 「与设计的偏差 6 条」 | 属实 | 逐条在代码里对上 |
| 「第 9 节过程里的误操作如实记」 | 属实 | 自述诚实；未发现夸大 |
| 设计 §4.12 三项提速小项 | 报告未提 | 只落了脚本的 `goto`（P3-13） |

## 未覆盖范围

- **未运行任何测试**（任务约束）。实施报告自述的全部通过数未复跑，只核对了断言内容。
- **P1-1 的后半段未实跑**：`constructor.constructor → process → 联网` 的结论依据是代码行、实现者自述注释、
  既有测试对同型链的对照断言；复现脚本已给出。
- `vendor/playwright-injected/injectedScript.js`（30 万字符的上游解码件）**未逐行读**，只核了清单、标记与注入表达式。
- `tests/test_ai_browser_script.py`：第 5–8 节与第 4 节后部（`:598-1887`）逐条读；第 1–3 节（`:81-597`）只读了用例名与关键断言。
- `tests/js/ai-browser-worker.test.mjs`：只读了 `:1-75` 与 `:665-824`，其余用例按名字与变异对照粗看。
- 真实 Electron 壳 + 9222 + 真实 ZCode 会话 + 真模型写脚本：未验证（实施报告已列遗留）。
- 打包 spec：仓库内无入库 spec，无法核对（P2-7）。
- HTML5 拖放在合成鼠标下的表现、`electron/main.js` 的帧订阅注释：未验证。
- 并行块（A-1 / A-2 / A-3）的在途文件：不在范围。

## 残余风险 / 未竟事项

1. P1-1 修完后必须补原型归属断言，否则同类入口（以后新增的宿主回调）还会漏。
2. P2-1 的同类编码点在 MCP 出口也有（`mcp_server.py` 的 `_send` 用 `ensure_ascii=False` 写 UTF-8 的 stdout）：
   既有的 `browser_snapshot` 把含孤代理字符的页面文本带回时，可能让 MCP 进程抛异常。这是既有路径，不在本次改动范围，
   本审计未深入，记为边界外线索。
3. 打包前：运行器、资产、随包 node 的路径解析三项都要在安装版上验一次。
4. 真模型写脚本的正确率、回合数与墙钟的对比未做（设计 §6 验收标准 2）。

## 自验基线

- **未运行**：任何 pytest / node --test / 端到端 / 全量。
- 只读做了：vendor 三文件 `sha256sum` 与 `wc -c`；`mcp_server._TOOLS` 名单清点；新文件函数行数量取；
  注释卫生 grep（带自检）；`browser_run` 与被删符号的全仓 grep；worktree `.git` 形态与 `version.py` 的触发条件核对。
- 读稿方式：`worker.cjs`、`driver.py`、`ai_browser_locators.py`、`ai_browser.py`、`SKILL.md`、`ai-browser-e2e-host.cjs`
  读了源码全文；`ai_browser_refs.py`、`mcp_server.py`、`bridges.py`、`ai-browser.js` 与各登记文件走 `git diff`
  （`mcp_server.py` 另读了工具表与重试白名单两段原文）。

## 好活点名

1. **沙箱构造的其余部分确实干净**，而且是按「宿主对象一个不进」的红线逐条设防的：整套 API 在上下文里求值、只传 JSON 字符串、
   错在微任务里造、栈过滤、不挂 `globalThis`。测试对 `page` 与全局做深度遍历验「每个函数都是沙箱自己的」，并带对照。
   P1-1 是这条红线上唯一的漏网点，不是因为没想过。
2. **隔离端到端夹具**是 AGENTS.md「隔离由被测进程自己报告」的标准做法：八项路径自报、判定函数自检、端口断言、残留进程核对。
3. **离屏检测的三个新执行点都接上了**，且在真 Chromium 上验证了「只报错不回滚、上轮残留继续拦、真实输入不受影响」。
4. **诚实声明**：技能写明脚本原文「仍然留在会话记录里」、`selectOption` 不是可信事件、一期做不了的三类操作、中途停止没有；
   实施报告如实记了误用快照脚本、占位断言、两次误删等过程失误。
5. **`browser_run` 退役清得干净**，回潮守卫同步更新。
6. **测试以真调函数的行为断言为主**，普遍带变异对照；超线函数的那一段按要求搬成了独立函数。
7. vendor 资产的清单把「上游原件」与「入库件」的哈希分开登记，偏差写清了原因。
