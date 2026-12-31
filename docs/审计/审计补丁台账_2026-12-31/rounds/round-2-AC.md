# 对抗复审报告（第 2 轮 · A 域拆 hold + C 域停止键）：工作区，相对 eee96a6f（v4.2.0-a019）

- **git 版本**：`eee96a6f`（v4.2.0-a019 通用子代理模型整条链路退役 + …）；复审对象是工作区里叠在它之上的
  未提交改动中、第 1 轮 A / C 两域的整改部分（行号取自工作区）。
- **审计日期**：2026-12-31
- **范围**：只做两件事——验证第 1 轮 A 域（`rounds/round-1-A-hold.md`）与 C 域（`rounds/round-1-C-stop.md`）
  的 P1 / P2 是否真修好；把修复本身当新改动再审一遍。涉及 `src/harness/session.py`（`stop_work` /
  `stop_handles` / `_catalog_poke` / `note_sub_started` / `note_sub_result` / `_zcode_turn_begin` / `send_message` /
  `kill_proc` / `_stop_async`）、`src/harness/subagent_readmodel.py`（`refresh` / `_absorb_catalog` / `_want_catalog` /
  `poke_catalog` 的被调用面）、`src/harness/subagent_projection.py`（`_catalog_end` / `_settle_status` 的被调用面）、
  `src/harness/zcode_subagent_catalog.py`（`fetch` / `key`）、`src/harness/routes.py`（`/agents` / `/work_stop`）、
  `web/js/harness/sessions.js`（`stopWork` / 切会话清场）、`web/js/harness/registry.js`（`_hgRegSync` /
  `_regFetchAgents`）、`web/js/core/util.js`（`apiPost`）、`src/harness/zcode_translate.py`（`_on_turn_started`）、
  四处注释与两张登记表行注释；测试侧 `tests/test_steer.py`、`test_zcode_translate.py`、
  `test_zcode_subagents_wire.py`、`test_bg_hold.py`、`test_bg_shells_route.py`、`tests/js/flow-steer.test.mjs`
  的新用例。**不扩大范围**：第 1 轮「已核查无问题」的项没有重审；B 域（`_settle_status` 的判定链、`refresh`
  的活性签名）没有审。
- **审计方法**：按 `docs/规范/审计规范.md` §7 复审——不读回执，逐行重读改动后的代码与调用链，从声明
  （`stop_work` docstring、《实现说明》第 24 章、两份报告的「整改情况」、测试名）反查实现；对照基座源码
  （`vendor/zcode/apps/zcode-cli/packages/bootstrap/src/zcode-protocol/subagent-session-query.ts`）；
  定点跑测试。只审不改，只写本报告。

## 结论

**P0 = 0，P1 = 0，P2 = 2，P3 = 1。PASS（有条件）。**

第 1 轮 A / C 两域的 P1 / P2 / P3 共 6 条逐条核过：**全部已修**，声明与实现逐条对得上，新用例是行为级的。
把修复本身当新改动再审，出两条 P2（都是推演、都是窄时序）与一条 P3：两条 P2 不阻塞，修法在条目里，
要不要动、往哪个方向动请主会话 / 用户定。没有 P0 / P1，本轮不开修复轮次。

## 逐条复审结论

| 条目 | 结论 | 证据（`文件:行号`） |
|---|---|---|
| **C-P1-1** 基座回「已经停了」面板行不收场 | **已修** | 后端 `session.py:2239-2247`：`accepted` 与 `not_running` / `not_found` 两条成功路径都调 `_catalog_poke()`（`:2252-2255` → `subagent_readmodel.poke_catalog:622-630`，持 `m._lock` 置 `_cat_dirty=True`、`_cat_asked=0.0`）。`poke_catalog` **同步在 `stop_work` 返回之前**，前端 `sessions.js:326-333` 的 `_hgRegSync(sid)` 在 HTTP 应答之后才发——时序上没有孔。`/agents`（`routes.py:1709-1714`）→ `refresh`（`subagent_readmodel.py:217`）在缓存签名比较（`:262-264`）**之前**调 `_absorb_catalog`（`:239`），`_want_catalog:503-504` 对 `_cat_asked == 0` 无条件回真，必去问；新目录的键进签名（`:494`），目录变了就重算。目录那一行停了之后：基座 `ended` 按 `endedAt` 倒序（基座 `subagent-session-query.ts:718-722`）、一页 100（`zcode_subagent_catalog.py:31`），刚停的在第一页最前；`endedAt` 恒有值（基座 `:699-710` 回落到 `childSession.time.updated`）；`cancelled` → `stopped`（`subagent_projection.py:80-81`）→ `_catalog_end:455-472` 给得出终态 → 前端 `_hgRegToLocal`（`registry.js:71-72,90`）`done=true`、`canStop=false`。docstring（`session.py:2203-2206`）与第 24 章（`工程实现说明.md:1540-1543`）的声明已改成「靠目录收场」，「终态事件不来也不让它挂在面板上」已删。 |
| **C-P2-1** 同号两条登记取到旧的 | **已修** | `note_sub_started`（`session.py:2711-2716`）登记新轮前摘掉同 `aid` 的旧条；`stop_work:2214-2221` 在命中条目里取 `max(有执行号优先, t0)`。`t0` 口径：登记写 `time.time()`（秒，`:2717`），`stop_work` 取 `float(kv[1].get("t0") or 0)`（`:2219`），`_bg_tasks_sweep:2829` 也是秒的 float——三处一致。`stop_handles:2193-2194` 只列有 `task_id` 且有 `exec_id` 的，`stop_work:2220-2221` 无号回「停不了」，口径一致。用例 `tests/test_steer.py:961-990` 真调 `stop_work` 断言发出的 `executionId`。修复引入的一处新问题见 **新 P2-1**。 |
| **C-P3-1** `stopHandles` 不随切会话清场 | **已修** | `sessions.js:76` `_HG.stopHandles = null;`，紧挨 `_HG.agents = null`。 |
| **C-P3-2** `steer_message` 残留 import | **已修** | `session.py:2257-2287` 函数体内已无 `_uuid`；`_v4_command:2179` 与 `queue_admit:2376` 两份是各自在用的，该留。 |
| **A-P2-1** 结果回合抢在发送应答之前 | **已修** | `_zcode_turn_begin:1375-1389`：单槽被占先返回（`:1377-1378`）、`origin != "userInput"` 且声明还在时不拿声明（`:1379-1383`）、取走声明时把 `_pending_input` 的气泡画出来（`:1384-1389`）。`send_message:1966-1978`：落地时单槽被占而声明还在 → 存气泡、`_sending=False`、不开回合；发送开始 `:1954` 与复活重置 `:812-814` 清 `_pending_input`；`__init__:299-305` 初始化。读线程与 HTTP 线程的交错逐对推过（读线程判完槽位、HTTP 线程先开了回合 → 读线程 `_adopt_turn` 早退，无害）。两条顺序用例（`tests/test_zcode_translate.py:2511-2586`）真起会话、假基座推帧，断言 `turn_started` 的来源序列、气泡有无、`_pending_origin` / `_pending_input` 的清空。修复留下的一个没有兜底的口子见 **新 P2-2**。 |
| **A-P3-1** 四处过期注释 | **已修** | `v4feed.py:1002`「旧日志里的保活卡…回放时不进投影——那套卡已经不发」；`zcode_translate.py:11-12`「后台登记」；`lanzi/bot.py:1317-1318`「后台子代理在飞不算忙，那种时候发送直接放行」；`bg_in_flight:2789-2791`「产品源码里没有调用方，只有测试在用」——`git grep "bg_in_flight(" -- src` 只命中定义本身，属实。去留已记遗留，不再议。 |
| **A-P3-2** 两张登记表行注释漏键 | **已修** | `session.py:414` 带 `exec_id`，`:424` 带 `task_id`。 |
| **A-T-1** 顺序用例缺位 | **已补** | 见 A-P2-1 行；断言是行为级（见「测试侧核查」）。 |
| **A-T-2** `test_bg_hold.py` 两处 | **已补** | `tests/test_bg_hold.py:171-205`：假 `threading.Thread` 记下循环体、手动跑；断言 `ticks == [1] and len(sleeps) == 2`（循环体跑完一跳不自退会红）、`_closed` 后 `sleeps` 长度为 1 且 `ticks` 不再长（已删会话仍巡检会红）；`_bg_monitor_tick` 直调验两张表超时摘除。不是恒真（见「测试侧核查」的手段自检）。 |
| **C-T-1 / C-T-2 / C-T-3** | **已补** | `test_steer.py:940-956`（`not_found` 与「不合成终态帧」）、`test_odd_answers_do_not_raise`、两条登记的取法；`test_bg_shells_route.py:80-82` 断言 `tid` 与键集恰是 `{tid, t0, desc, cmd}`；交接 `:840` 补了「前端要等注册表同步…停止成功后那一次」。 |

## 修复本身当新改动审：发现明细

### P2-1【推演】`note_sub_result` 的「精确未命中就按代理号摘全部」与新口径打架：上一轮的终态事件晚于续派起跑到达时，把在跑那一轮的登记也摘掉

- **位置**：`src/harness/session.py:2731-2734`（`note_sub_result`）；与之冲突的是 `:2711-2716`（`note_sub_started` 登记新轮前摘同 `aid` 的旧条）。
- **证据**（条件链，每步有行号）：
  1. 首派登记 `_bg_tasks[A] = {aid: X, exec: E1}`（`:2717`）。
  2. 续派起跑（`tid=B`）先到：`note_sub_started` 的循环把 A 摘掉，登记 B（`:2713-2720`）。此刻表里只有 B。
  3. 上一轮的终态事件（`tid=A`）后到：`note_sub_result` 的 `_bg_tasks.pop(A, None)` 回 None → `not (False)` 为真 → 进按 `aid` 摘全部的循环（`:2731-2734`）→ **B 被摘**。
  4. 改动前同一步是安全的：A 还在表里，精确命中只删 A、不碰 B——`note_sub_result` docstring（`:2725-2726`）写的「精确 tid 命中就只删它」正是给这个顺序的保护；新口径把 A 提前摘了，这层保护落空。docstring 的前提「tid 没命中 = 通知不带 tid = 续派链已整体结束」在 `:2731` 上多了一个成因。
  5. **触发条件**：「上一轮的终态事件晚于续派起跑到达」。父会话的 `session.updated` 是同一条订阅流、按序投递，正常顺序下终态先到；本轮没有找到让它们倒序的现实路径（真机续派场景仍未实测，见第 1 轮 C 域残余风险 2）。
- **后果**：续派中的子代理其实还在跑，登记却没了——`bg_busy()`（`:2798`）回假，闲置回收（`lifecycle.py:71` 认它）到点会把会话进程收掉、在跑的子代理陪葬（正是 `bg_busy` 要防的）；`stop_handles()` 不再列它，停止键不画 / 消失。
- **修法**（需主会话核对一处口径）：`note_sub_result` 里 `tid` 非空而精确未命中时直接返回、不按 `aid` 摘——「按 `aid` 摘全部」只留给不带 `tid` 的通知形态（`_note_task_notification` 的 `_t_final` 为空那一路）。前提是起跑信封的 `tid` 与终态事件 / 通知带的 `tool-use-id` 同一口径（本轮没有逐行核 `_on_subagent` 终态分支的 `tid` 取法，归 B 域）；若口径不保证一致，改成在 `note_sub_started` 摘旧时把旧 `tid` 记进「已翻篇」集合、`note_sub_result` 命中它就返回。配一条用例：起跑 B → 推终态 A → 断言 B 还在表里。

### P2-2【推演】`_pending_input` 等的是「本条消息自己的起跑」，起跑不来时没有任何兜底——用户这条消息在实时会话流里不出气泡，直到下一次发送被清掉

- **位置**：`src/harness/session.py:1377-1378`（单槽被占直接返回，声明与气泡都留着）、`:1379-1383`（非用户来源不拿声明、不清）、`:1969-1974`（落地时存气泡）、`:1954`（下一次发送开始时清）、`:1518`（`kill_proc` 只清声明）。
- **证据**（三条到不了「自己的起跑」的路，殊途同归）：
  1. **本条消息的起跑被判成非用户来源**：翻译器 `_on_turn_started`（`zcode_translate.py:484-485`）只认 `inputSource` / 任务通知 / `backgroundSource` 三样判 synthetic；用户亲手发的消息按注释（`:475-478`）不带来源标记 → 现实里不触发，列出来是因为这条路上气泡**永远**等不到（它的起跑就是刚才那一条，被开成 `backgroundResult` 了，`:1379-1383` 又不清声明）。
  2. **基座在结果回合忙时嵌套开本条消息的回合**（第 1 轮 A 域残余风险 1 的存量窗口，是否发生未实证）：本条消息的 `turn.started`（`userInput`）到达时 `_turn_id` 已占 → `:1377` 直接返回 → 声明与气泡都留着；结果回合收口后本条消息的内容帧靠 `_adopt_turn()`（`:3001-3003`）兜底开成 `backgroundResult`（无气泡、来源也不对），声明继续挂到下一次发送才被 `:1952` 覆盖。**与改动前相比**：改动前这一步先取走声明再判槽，气泡照画（落进结果回合里，是第 1 轮指出的另一种错）；改动后气泡不画。两者都错，「用户消息不回显」比「回显落错回合」更扎眼一点。
  3. **起跑事件丢**：同上，气泡挂到下一次发送。
  - 正常路径（基座把本条消息排在结果回合之后、收口后才起跑）有两条用例钉着（`test_zcode_translate.py:2544` 明确钉的是「收口也不替它开」）——这是主会话有意的取舍，但取证的另一面是：收口那一拍是最后一个能替它开的确定时机，过了就没有兜底。
- **后果**：用户发出的消息（基座已收到、回合照跑）在实时会话流里没有回显，像没发出去；刷新或重建后才从转写回放出来。不丢数据（消息已交给基座、转写里有）。
- **修法**（需主会话定方向）：(a) `_turn_end` 收口时若 `_pending_input` 还在且 `_sending` 为假，当场用声明开本条消息的回合并画气泡（基座一定先结束结果回合再执行排队的消息，收口后开是安全的；本条消息的起跑事件随后到了只是 `_turn_start` 早退）——要同步改 `:2544` 那条断言；(b) 保守一点：给 `_pending_input` 加一个超时兜底，等不到起跑就把气泡画进当前回合。两者都要配「嵌套 / synthetic」其中一条的用例。

### P3-1【已证实】`kill_proc` 清声明不清气泡，与复活重置、发送开始两处的口径不一致

- **位置**：`src/harness/session.py:1518`（`self._pending_origin = None`，旁边没有 `_pending_input`）；对照 `:813`（复活重置清）与 `:1954`（发送开始清）。
- **证据**：三处清理点里只有 `kill_proc` 漏了气泡。残留只在「收进程之后、下一次发送之前」这一段；唯一的读点 `_zcode_turn_begin:1375` 首行 `if not self.alive: return`，复活时 `:813` 已清——没有行为影响。
- **后果**：无。
- **修法**：`:1518` 旁边加一行 `self._pending_input = None`。

## 必须对抗的点：逐条结论

| # | 对抗点 | 结论 |
|---|---|---|
| C① | 闭环真通不通；`refresh` 被签名挡住时 poke 有没有用 | **通**。poke 同步先于应答（上面 C-P1-1 行）；`_absorb_catalog` 在签名比较之前跑（`subagent_readmodel.py:239` 对 `:262-264`），签名里含目录键（`:494`），poke 之后必问、问到的变了必重算。`_models` 里没有这个 sid 时 poke 不建（`:626-627`），但那一拍是首次查询、`_cat_asked` 为 0 照样问。 |
| C② | 目录给不给得出终态 | **给得出**：`endedAt` 恒有值且晚于续派；`_catalog_end:463` 的 `last_send >= at` 只在「上一轮的终态」上成立，停止的是当前轮。分页：`_catalog_need:525-531` 对带代理号的在跑条目不进 `need`，只靠第一页——基座倒序 + 一页 100，刚停的必在第一页；会话里已结束的超过 100 条时更早的那条才可能翻不到（与本修复无关，属 B 域分页语义，见未覆盖范围）。 |
| C③ | `accepted` 那一路立刻问目录拿到的还是 running，之后靠什么翻 | 靠两样：**SSE 终态帧**（基座推 `session.updated` → `note_sub_result` 摘登记 + `emit` → 前端档案当场 `done`，`canStop` 跟着假）与**事件标记**（`session.py:1273-1274` → `note_catalog_event` 置 `_cat_dirty`，下一次 `/agents` 查询按 0.5 秒档 `:507-508` 去问）。前端没有周期性拉 `/agents`（`taskpanel.js:135` 的 `poller` 是待办轮询；`_hgRegSync` 的触发点仍是第 1 轮列的那几处），**终态事件丢了的话面板不会自己翻**，要等用户再点一次停止（→ `not_running` 路径收场）或切会话 / 开面板触发同步。这是「以基座为准」口径的代价，与第 1 轮残余风险同族，不单列。 |
| C④ | 基座说不在跑但目录里根本没有它 | `_catalog_end:459-461` 回 None → `fg_final` 为 None → 进程活着、后台条目 → `:540-546` 按在跑画。结果：行仍「运行中」，登记已摘、`stop_handles` 不列 → 停止键消失、再点不了。条件是「基座说不跑了 + 目录里既不在 running 也不在 ended」：基座目录按代理号一行、停掉的进 `ended`（`cancelled`），同进程内不成立；进程换过则登记已清、本来就没有键。本批路径上不触发，记残余风险。 |
| C⑤ | 前端 `_hgRegSync` 不 await 的异常；`apiPost` 对 400 | `_hgRegSync`（`registry.js:193-386`）是 async 函数：`_regFetchAgents` 内部 `try/catch` 回 null（`:189-191`），主体整段在 `try { … } catch (_) {}` 里（`:197,385`），不会 reject，不 await 也没有未处理 rejection。`apiPost`（`util.js:588-591`）对非 `ok` 弹「停止失败：…」并回 `{ok:false, j}`；`/work_stop` 对 `ok=False` 一律 400 带 `err`（`routes.py:1732-1736`）；`stopWork:328` `if (!res.ok) return res;` 不拉——与「失败不拉」一致，用例 `flow-steer.test.mjs:378-381` 钉了。 |
| C⑥ | 摘旧登记会不会误伤在跑的（并行续派） | 不会：基座目录按代理号一行、续派是恢复同一子会话并换新执行号，同一代理号不会两轮同时在飞。摘旧只在 `aid` 非空时做（`:2713`），新登记缺 `aid` 时不摘、与旧条并存——那时 `stop_work` 只命中旧条（新条 `aid` 空），极端形态，不单列。与 `note_sub_result` 的冲突 → **新 P2-1**。 |
| C⑦ | `stop_handles()` 与 `stop_work` 口径 | 一致（见逐条表 C-P2-1 行）。 |
| A① | 声明的生命周期——泄漏路径 | 三条到不了「自己的起跑」的路 → **新 P2-2**；`kill_proc` 漏清气泡 → **新 P3-1**。泄漏的声明对「基座自开的回合」无害（`:1379-1383` 那一支不拿声明）、对下一次发送无害（`:1952` 先覆盖）；唯一有害的是下一次发送之前来了别的 `userInput` 起跑——会把旧气泡画进那个回合。 |
| A② | `_pending_input` 存着气泡期间点停止 | `_sending` 已是假（`:1974`）→ `_wait_send_settled:2354` 回 False → `_stop_async:2338-2343` 走「等终态」那一路，`session/stop` 停的是当前活动回合——**后台结果回合**；它按「已停止」收口后本条消息的起跑照常到、回合照跑。用户看到「停止」把结果回合停了、自己的消息接着跑起来。**不是修复引入**：改动前落地即 `_sending=False`、同一时序同样停结果回合，行为一样；算第 1 轮残余风险 1 的同族窗口，并入新 P2-2 的修法考虑。 |
| A③ | 「单槽被占先返回」之后嵌套行为有没有更糟 | 有变化：声明从「被取走」变成「留着」、气泡从「画进别人的回合」变成「不画」——见新 P2-2 第 2 条路。前提（基座是否在主回合忙时嵌套开回合）仍是未实证的存量窗口。 |
| A④ | `origin == "userInput"` 却不是本条消息的起跑 | 会把声明与气泡给那个回合（`:1384-1389`）。现实里 `userInput` 只给不带来源标记的起跑（`zcode_translate.py:484-485`），本条消息自己的 `/compact` 这类维护命令也是用户口径——那条本来就是本条消息。没有找到「别的 userInput 起跑」的现实来源，不单列。 |
| A⑤ | `_announce_turn_input` 在读线程上调用 | 内部只有纯函数与 `self.emit`（`:2163-2174`）；读线程本来就在 `emit`（`note_sub_started:2722`、`_dispatch_frame:3058,3062`），`_busy_lock` 从来不保护 `emit`。无新增风险。 |

## 测试侧核查

| 项 | 结论（断言实际验的是什么） |
|---|---|
| `test_steer.py:940-956` `test_an_already_stopped_one_counts_as_done_and_unregisters` | 真调 `stop_work`，断言返回 `(True, None, "它已经停了")`、`bg_in_flight()` 为假、事件流里没有 `subagent_result`（不合成终态帧）、`pokes == [sid]`；`not_found` 同形再验一次。docstring 已改成现口径。 |
| `test_steer.py:961-990` `test_a_resumed_agent_keeps_only_its_newest_round_and_stops_by_it` | 真推续派事件断言表里只剩 `call_new`；停 `call_old` 回「停不了」；停代理号发出的载荷 `executionId == "exec_new"`；两条并存时取新的、摘的是发出去的那条。对着修复点。 |
| `test_zcode_subagents_wire.py:476-500` `test_a_poke_makes_the_next_beat_ask_the_catalog` | 真调 `refresh` 数客户端调用：没戳 0.2 秒不问（`calls == 1`）；戳了下一拍问（`calls == 2`）且当拍落 `done`；不存在的会话不建不抛。对着修复点。 |
| `test_bg_hold.py:171-205` | 手段自检：循环体若跑完一跳自退，第二次 `sleep` 不会发生 → `len(sleeps) == 2` 红；若跳内不跑巡检 → `ticks == [1]` 红；`_closed` 后仍巡检 → `ticks` 变 `[1, 1]` 红。不是恒真。 |
| `test_bg_shells_route.py:80-82` | 断言 `tid` 值与键集恰是四键——基座的号不发前端这条有了行为钉。 |
| `flow-steer.test.mjs:360-382` | 桩 `apiPost` / `_hgRegSync` / `showBanner`：成了拉一次、带 note 也拉且弹横幅、`ok:false` 不拉也不再弹。对着修复点。 |
| `test_zcode_translate.py:2511-2586` 两条顺序用例 | 用 `_slow` 闸把 `session/send` 的应答压到结果回合起跑之后 / 收口之后；断言 `turn_started` 的来源序列、`user_echo` 有无与文本、两个等待变量的清空。对着修复点。 |

## 已核查无问题

| 项 | 结论（手段自检） |
|---|---|
| `poke_catalog` 与 `refresh` 同持 `m._lock` | `stop_work` 的 HTTP 线程在另一线程正问目录时要等锁：`zc.fetch` 单次最多 1.5 秒（`TIMEOUT_S`）、预算 1 秒后不再翻页（`BUDGET_S`），停止的应答最坏晚约 1.5 秒，无错误结果。 |
| `_catalog_client:445-461` 在进程不在 / 运行时被卸时作废缓存 | poke 之后那一拍若 `_catalog_client` 回 None，`_drop_catalog` 已把目录清了、`_absorb_catalog` 不问，投影只凭库判——与「这一拍目录不作数」的声明一致，poke 不会拿旧目录冒充新的。 |
| 切会话清场 | `sessions.js:76` 与 `_HG.agents` 并列；`_regFetchAgents:188` 在 fetch 之后比 `_HG.sid`，切走的那次回不来。 |
| 读线程与 HTTP 线程在 `_pending_origin` / `_pending_input` 上的交错 | 四种交错逐对推过：HTTP 线程落地段持 `_busy_lock`，读线程 `_zcode_turn_begin` 不持锁但单线程；最坏是读线程 `_adopt_turn` 早退或 HTTP 线程 `_turn_start` 早退，两个等待变量不会半清。 |
| `_turn_end` 被重复调用（result 帧 + 收口）时 `_pending_input` 不被动 | `_turn_end:3249-3286` 不读写它。 |
| 两份 jsx 产物 | 本轮没有改 jsx，未读产物。 |
| 对外版零残留 / 注释来历坐标 | 本轮改动的注释与 docstring（`stop_work` / `_catalog_poke` / `note_sub_started` / `_zcode_turn_begin` / `send_message` / `bg_in_flight`）没有版本号 / 提交号 / 日期 / 轮次；没有内网标识。 |

## 未覆盖范围

- **真机端到端没做**：派后台子代理 → 点停止 → 看目录与面板收场；续派后再停；新 P2-1 的「终态晚于续派起跑」与新 P2-2 的「嵌套回合」两个时序都要真起基座 + 模型请求，留给用户验收。
- **B 域没有审**：`_settle_status` 的判定链、`refresh` 的活性签名、`_catalog_need` 的分页语义（带代理号的在跑条目不进 `need`、只靠第一页——会话里已结束的超过 100 条时的收场没有推）、`last_send` 与 `endedAt` 的单位一致性（只读到 `send_by_tid[t]["ts"]`，没有追到库里事实的写入口径）。
- `_on_subagent` 终态分支的 `tid` 取法与 `_note_task_notification` 的 `_t_final` 口径没有逐行核（新 P2-1 的修法前提）。
- `_hgRegSync` 之后任务面板的重画全链（`renderSideStatus` → `capsuleDirty` → `pane.jsx` 的 memo）没有逐行读，沿用第 1 轮 C 域第 6 点的结论。
- 没有重跑：结构守卫 12 份、前端工具链 `analyze` / `lint` / `regress` / `shell` / `guards`、读 `sessions.js` 的其余十份 node 测试、`tests/test_v4feed.py` / `test_v4stream.py` / `test_readmodel_liveness.py` / `test_zcode_subagent_catalog.py`。
- 第 1 轮 A / C 两域「已核查无问题」表里的项按指令没有重审；第 1 轮 B 域报告没有读。

## 残余风险 / 需用户裁定

1. **新 P2-1 的修法要不要动 `note_sub_result`**：动之前要先核起跑信封的 `tid` 与终态 / 通知的 `tool-use-id` 是否同一口径（本轮未核）；不动的代价是「终态晚于续派起跑」这个时序下续派登记被误摘、闲置回收可能收掉在跑的会话。建议真机续派一次看事件顺序再定。
2. **新 P2-2 的兜底方向**：(a) 收口时替它开，还是 (b) 超时兜底——`(a)` 要改一条现有断言（`test_zcode_translate.py:2544`），两条都要配用例。
3. 终态事件丢失时 `accepted` 路径的面板不会自己翻（要用户再点一次或切会话）——「以基座为准」的口径代价，是否接受请用户确认。
4. 第 1 轮遗留（嵌套回合让用户回合收不了口、主停止「先红后翻」的闪烁、`bg_in_flight()` 去留、插话批次的输入框占位文案、真机端到端停止）原样保留，本轮没有新证据。

## 对上一轮结论的更正

- 第 1 轮 C 域 P1-1 给的修法 (a) 原文只说「让 `stopWork` 在 `note` 回来后调一次 `_hgRegSync` 把停止键摘掉」——只做这一步不够：登记摘了、投影不重算，行还是运行中。主会话整改时加了 `poke_catalog` 才闭环。这不是判错（第 1 轮把「面板上不挂」判为不成立是对的），是修法不完整，记在这里备查。
- 其余条目没有发现第 1 轮判错的。

## 好活点名

- `poke_catalog` 做成同步的（持锁置两个量）而不是「发个信号」：poke 一定在 `stop_work` 返回之前生效，紧跟的那次 `/agents` 必问，时序上没有孔。
- `_absorb_catalog` 放在缓存签名比较之前、目录键进签名——poke 之后「问到的新目录」天然触发重算，不用另加 force 参数。
- 新用例全是行为级：真推事件、真调 `refresh` 数客户端调用次数、假线程手动跑循环体并用 `sleeps` 长度证「不自退」——没有签名比对。
- `_zcode_turn_begin` 的 docstring 把「单槽被占就开不了、声明与气泡都留着」这一 limitation 写明了，没有把修复说满。
- 第 1 轮报告末尾的「整改情况」逐条对得上实现，`bg_in_flight` 去留如实写「交用户」，没有含糊。

## 自验基线

- 隔离自检：`PYTHONDONTWRITEBYTECODE=1 python -c "import tests.conftest …; print(tempfile.gettempdir())"` → 被测进程自报 `D:\AI_PROJECT\frontend-console\.temp\tmp_30692`（`conftest` 导入期自隔离；工程内、非 C 盘）。只设了 `PYTHONDONTWRITEBYTECODE`，未设 `FC_TEST_TMP` / `TEMP` / `TMP`，未传 `--basetemp`。
- `PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/test_steer.py tests/test_bg_shells_route.py tests/test_zcode_subagents_wire.py -q -p no:cacheprovider`：**131 过 / 0 红**（12.5 秒）。
- `PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/test_zcode_translate.py tests/test_bg_hold.py -q -p no:cacheprovider`：**215 过 / 3 红**（16.5 秒）。3 红是 `test_start_resumes_a_known_session_with_the_same_mcp_servers` / `test_resuming_aligns_the_model_the_session_selected` / `test_an_unexpected_exit_of_the_base_closes_the_session_and_it_comes_back`，都是 `At index 1 diff: 'session/setModel' != 'session/subscribe'`——任务指令点名的续会话对齐存量欠账，与本轮无关。
- `node --test tests/js/flow-steer.test.mjs`：**14 过 / 0 红**。
- 未运行：全量 pytest / 全量 node、结构守卫 12 份、前端工具链、转译产物比对（见「未覆盖范围」）。
- 没有连 9222、没有碰运行中的实例、没有打印任何密钥、没有派子代理；工程内除本报告外没有写入任何文件。

## 整改情况

主会话整改，源码与测试的改动留在工作区。本轮无 P0 / P1，按工作流不开新的对抗轮次；两条 P2 与一条 P3 照修。

- **P2-1 已修**：`note_sub_result` 带调用号的终态只摘它自己那一条，精确没命中就不再按代理号摘；按代理号摘全部只留给
  不带调用号的通知形态。修法的前提核过：起跑信封与终态事件的调用号都是 `_on_subagent` 里同一个 `parentToolCallId`。
  用例 `tests/test_steer.py::test_a_late_result_of_the_previous_round_spares_the_running_one`（起跑 B → 推终态 A → B
  还在、`bg_busy()` 仍真；不带调用号的通知按代理号摘全部）。
- **P2-2 已修**，取 (a) 并收窄：只在当前回合**正常收口**时替等着的本条消息开回合（`_turn_end`，`not err and not
  stopped`）；被停止、出错的收口不替它开——排队的那条会不会跟着取消没有保证，声明与气泡留给它自己的起跑。画气泡
  的那三行抽成 `_flush_pending_input()`。收口链核过：每个回合只收口一拍（`turn.completed` → 合成 result 帧 →
  `_turn_end`），不会被第二拍误收口。用例：`test_a_background_result_turn_that_starts_before_the_send_answer_keeps_its_own_origin`
  的断言改成「正常收口就替它开」；新增 `test_a_message_waiting_for_its_own_turn_is_not_opened_when_the_turn_ends_stopped`。
- **P3-1 已修**：`kill_proc` 清声明时一并清 `_pending_input`。
- **整改带出来的一处、已修**：`send_message` 落地时「单槽被占就等自己的起跑」原先把「发送之前就占着槽的旧回合号」
  也算占位——收进程之后 `_turn_id` 不清（存量），下一条消息会被误判成在途被占，气泡留到下一次收口替开、`busy` 又
  翻真（既有用例 `test_killing_the_process_while_the_notice_turn_runs_clears_the_registry` 报出）。判据收紧为只认在途
  期间新开的那个回合（发送前记下 `sent_turn`）。
- **未处置（遗留，交用户）**：残余 3（`accepted` 路径终态事件丢失时面板不会自己翻，要再点一次停止或切会话——
  「以基座为准」的口径代价）、C④（基座说不跑了但目录里没有它——本批路径不触发）、A②（气泡在等的时候点停止，
  停的是结果回合——不是修复引入）。第 1 轮的五条遗留原样保留。

定点：`test_zcode_translate.py` / `test_steer.py` / `test_zcode_subagents_wire.py` / `test_projection.py` / `test_bg_hold.py` /
`test_subagent_chain_state.py` / `test_readmodel_liveness.py` / `test_zcode_subagent_catalog.py` / 函数长度 / `test_v4feed.py` /
`test_bg_shells_route.py`——657 过 / 3 红（续会话对齐的存量欠账）。变异自检（工程内 `.temp` 沙箱副本）N1 带调用号未命中
仍按代理号摘、N2 正常收口不替开、N3 被停止的收口也替开、N4 旧回合号也算占位——全红，还原后基线 358 过。
