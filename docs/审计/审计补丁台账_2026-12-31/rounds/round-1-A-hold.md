# 对抗审计报告（第 1 轮 · A 域）：拆大回合保活（hold）

- **git 版本**：`eee96a6f`（v4.2.0-a019）之后的工作区，未提交
- **审计日期**：2026-12-31
- **行号基准**：工作区，相对 `eee96a6f`；涉及文件见「范围」。同一工作区叠着「回合中插话」批次，本报告只审
  台账 README「A 拆大回合保活（hold）」那一行的改动块，插话批次与 B / C 域不审（除了追踪本域改动的外溢影响时
  顺带读到的几处，都在条目里写明归域）。
- **审计方法**：白盒读码（逐块 diff 落到行、沿调用链看每一处调用方、从声明反查实现）+ 定点跑测试两份；
  没有真机端到端、没有起基座。
- **范围**：`src/harness/session.py`（hold 拆除部分）、`src/harness/v4feed.py`（`_on_turn_hold` 与表项、state 的
  `held`、result 早退）、`src/harness/routes.py`（`/transcript` 去 `stale_hold_repair()`）、
  `src/harness/transcript.py`（写侧三件）、`src/harness/lifecycle.py`（重建不拉巡检）、前端 `web/js/harness/base.js`
  （删 `hold`）、`v4paint.js`、`panel.js`（删「大回合执行中」占位）、`composer/model.js`（`ctxWaitKind`）、
  `pop/ctxcard.jsx` 与产物 `ctxcard.js`；测试侧读 `tests/test_bg_hold.py` 全文、`tests/test_zcode_translate.py` /
  `test_v4feed.py` / `test_v4stream.py` / `test_v4_tail_first.py` / `test_roles_removed.py` / `tests/regression/big_probe.py`
  / `test_regression_isolated.py` 的改动块与相邻用例、`tests/js/pop-layer.test.mjs` / `v4-paint.test.mjs` /
  `topbar.test.mjs` 的改动块。

## 结论

**P0 = 0，P1 = 0，P2 = 1，P3 = 2；测试与文档侧 T 项 2 条（P2 口径，不计修复轮次）。PASS。**

删干净了、保留的都接得上、五处靠 `bg_busy()` 认「后台还有活」的路都对得上；唯一的产品侧发现是一条很窄的并发窗口
（后台结果回合抢在用户发送的应答之前到达时，回合来源标错、回复分错组），不卡死、不丢数据。

## 发现明细

### P2-1【推演】后台结果回合抢在用户发送的应答之前到达时，被当成用户这一条消息的回合开成 `userInput`，两段回复分进两个都标 `userInput` 的回合

- **位置**：`src/harness/session.py:1362-1373`（`_zcode_turn_begin`，取 `declared or origin` 在 :1373）、
  `src/harness/session.py:1932-1937` 与 `:1942-1955`（`send_message`：发送前记 `_pending_origin`，发送成功**之后**
  才 `_turn_start`）、`src/harness/session.py:2975-2977` 与 `:3017-3021`（`_dispatch_frame`：result 帧一律落忙并收口）、
  `src/harness/zcode_translate.py:480-492`（合成的回合 `origin="backgroundResult"`，发 `turn_start` 动作）
- **证据**（触发条件链，每一步有行号）：
  1. 后台子代理在飞、主回合已收口：`busy=False`、`_turn_id=None`、`_bg_tasks` 非空（`test_zcode_translate.py:2519-2532`
     的 `_bg_in_flight` 助手就是这个现场）。改动前这一段是 hold（`busy=True`），`send_message` 在 :1924 被
     「AI 正在回复中」挡下——这个窗口是 hold 拆除后才打开的。
  2. 用户发消息 M：:1926 置忙、:1935 `_sending=True`、:1936 `_pending_origin="userInput"`；:1942 把 M 交给基座
     （请求在途）；此刻 `_turn_id` 仍是 None（:1955 的 `_turn_start` 要等发送成功）。
  3. 同一瞬间后台子代理完成，基座先开结果回合：`turn.started`（带 `inputSource="background_task"`）先于 M 的应答
     到达。翻译器 :485 给 `origin="backgroundResult"`，:492 发 `turn_start` → `_zcode_turn_begin("backgroundResult")`：
     :1368 取走 `declared="userInput"`，:1369 `_turn_id` 为空不早退，:1373 `_adopt_turn(declared or origin)` →
     **结果回合被开成 `userInput`**。
  4. 结果回合的 sysnote（任务完成通知）、输出、result 帧都归这个回合；result 帧 → :2977 落忙 → :3020-3021
     `turn_complete` + `_turn_end()` → `_turn_id=None`。
  5. M 的应答这才回来：:1955 `_turn_start("userInput")` 开第二个回合，:1964 `_announce_turn_input` 把 M 的气泡发进
     **第二个**回合；基座把 M 排在结果回合之后执行，M 自己的回合正常收口。
  - 既有用例 `tests/test_zcode_translate.py:2460-2487` 钉的正是「起跑事件抢在应答之前 → 用发送时声明的来源」，
  它的前提是抢在前的那一条一定是本条消息自己的回合；hold 拆除后「后台在飞时随时可能有结果回合起跑」，
  这个前提不再恒成立，而反方向的顺序没有用例（见 T-1）。
- **后果**：会话流里出现两个都标「用户输入」的回合头——第一个下面没有用户气泡、只有「任务完成通知 + 一段回复」，
  第二个才是 M 与它的回复；结果回合的来源本该是 `backgroundResult`。不卡死（两个回合都正常收口）、不丢数据；
  `lanzi/bot.py:1415-1427` 的 `_saw_result` 在 `seq0` 之后见到第一条主链 result 就回，这一拍会把结果回合的回复
  当成 M 的回复推给手机（M 的回复不推）。窗口 = M 的 `session/send` 请求在途的那几毫秒内结果回合的 `turn.started`
  恰好先到，且要求后台子代理恰在此刻完成。
- **修法**（需主会话设计，单槽 `_turn_id` 下没有一行改法）：方向一——`_zcode_turn_begin` 在 `self._sending` 为真
  且事件来源是后台来源时不消费 `_pending_origin`、按事件来源 `_adopt_turn(origin)`，同时 `send_message` 在 :1955
  处发现「在途期间被后台回合占了位」就不立即 `_turn_start`，改记一个「等自己的起跑事件」的标记，由 M 自己的
  `turn.started` 到达时再 `_adopt_turn(_pending_origin)`；方向二——更保守：发送在途期间到达的后台回合照常开、
  但 `send_message` 落地后把 `_announce_turn_input` 推迟到 M 自己的回合开起来再发。两个方向都要配一条用例：
  结果回合的 `turn.started` 抢在 `session/send` 的应答之前（写法照 :2467-2479 的 `_slow` 闸）。

### P3-1【已证实】hold 拆除后四处描述性注释过期（其中一处是存量）

- **位置**：
  - `src/harness/v4feed.py:1002-1005`（`_on_marker`）：「emit 与 audit log 保留（警示卡实时可见+审计存档）」——
    `session.py` 已删 `_notice_card`、`transcript.py` 已删 `_notice_log_append`，现在没有任何代码发 `[保活`/`[限流` 卡
    或往 `harness_audit_log.jsonl` 写；这段过滤只对旧日志回放有意义。**本批改动留下的过期**。
  - `src/harness/zcode_translate.py:12`（模块 docstring 的 `act` 一路）：「回合号、忙闲状态、保活登记都在那些方法里」
    ——登记还在、「保活」没了。**本批留下的过期**（文件归 B / C 域改，这一行没人动）。
  - `src/lanzi/bot.py:1317`：「忙（正在回复中，含后台子代理在跑的新语义）→ 入服务端队列」——后台子代理在飞
    不再算忙（`busy=False`，`send_message` 直接放行），括号里的「新语义」已不存在。**本批留下的过期**（文件不在
    改动清单里）。
  - `src/harness/session.py:2748`（`bg_in_flight` docstring）：「机器人等待判定用」——产品源码里全库没有调用方
    （`git grep "bg_in_flight("` 在 `src/` 只命中定义本身，HEAD 同样如此），只有测试在调。**存量**；交接第 23 节
    把它与 `bg_busy()` 并列写成「保留」，但没说它留给谁。
- **证据**：见上；四处都是逐行读到的原文。
- **后果**：无行为影响；读注释的人会去找不存在的发卡方 / 调用方。
- **修法**：前三处按现状改一句话（`v4feed.py:1002-1005` 改成「旧日志里的保活卡回放时不进投影」；
  `zcode_translate.py:12` 的「保活登记」改「后台登记」；`lanzi/bot.py:1317` 去掉括号那半句）；`bg_in_flight`
  要么删（测试里 6 处改用 `bg_busy()`），要么把 docstring 改成实情——**需用户裁定**留不留。

### P3-2【已证实】两张登记表的行注释漏了阶段 3 加进去的字段（归 C 域，仅提示）

- **位置**：`src/harness/session.py:411`（`# tid → {"t0","desc","aid","task_id"}`，登记项现在还有 `"exec_id"`，
  见 :2675-2678）、`src/harness/session.py:421`（`# tid → {"t0","desc","cmd"}`，登记项现在还有 `"task_id"`，
  见 :2701-2702）
- **证据**：`note_sub_started` / `note_bg_started` 写入的键比 :411 / :421 的注释多一个。
- **后果**：无行为影响。
- **修法**：两行注释补上键名。

## 测试与文档问题（T-n，P2 口径，不计 P0 / P1、不计修复轮次）

### T-1 结果回合抢在发送应答之前到达的顺序没有用例（P2-1 的复现缺位）

- **位置**：`tests/test_zcode_translate.py:2460-2487`（`test_a_turn_that_starts_before_the_send_answer_opens_with_the_declared_origin`）、
  `tests/test_zcode_translate.py:1852-1897`（主用例只钉了「用户回合先、结果回合后」的顺序，:1875-1888）
- **证据**：主用例里结果回合 `t2` 在用户回合 `t1b` 收口之后才推；:2460 的用例里抢在前的是续接回合自己。
- **后果**：P2-1 那条路径现在绿着，但没有任何断言会在它坏掉时变红。
- **修法**：按 P2-1 的修法补一条「结果回合的 `turn.started` 抢在 `session/send` 应答之前」的用例，断言
  `turn_started` 的 `origin` 序列与两个回合各自的归属。

### T-2 `tests/test_bg_hold.py` 两处：源码字符串钉、真线程不回收

- **位置**：`tests/test_bg_hold.py:149-166`（`test_monitor_thread_persistent`，读 `session.py` 源码断言
  `"while True" in loop_body`、`loop_body.count("return") == 1`——存量写法，本批把断言改严了，仍是签名比对式，
  不是行为验证）；`tests/test_bg_hold.py:320-328`（`test_registering_a_bg_shell_starts_the_watchdog_thread`，
  `_mk_session` 没有 `_closed` 属性，`note_bg_started` 起的巡检线程在 pytest 进程里常驻空转、30 秒一跳）
- **证据**：:157-165 读源码；:323-326 真调 `note_bg_started` → `_bg_monitor_ensure` → `threading.Thread(...).start()`。
- **后果**：前者在重构改名时会碎、行为改烂照样绿（审计规范 §8 的形态）；后者只是测试进程里多一条空转线程。
- **修法**：前者改成行为级——直接跑 `_bg_monitor_tick` 验两张表的超时摘除（已有 `_bg_shells_sweep` / `_bg_tasks_sweep`
  可直调），线程常驻那一截留一条最小的「二次 ensure 不新建线程」断言即可；后者给 `s._closed = True` 或桩掉
  `_bg_monitor_ensure` 后单独验 `_bg_mon_started`。

## 已核查无问题

| 项 | 结论（含手段自检） |
|---|---|
| 删掉的符号有没有残留读点（后端） | `git grep` 在 `src/ web/js/` 搜 `_held` / `turn_hold` / `stale_hold_repair` / `_notice_card` / `_notice_log_append` / `_bg_hold` / `_bg_alive_probe` / `_BG_PROBE` / `_wake_turn` / `_BG_IDLE_RELEASE` / `_notice_iso_now` / `_NOTICE_LOG_MAX` / `_sub_last_at`：`session.py` / `v4feed.py` / `routes.py` / `transcript.py` / `lifecycle.py` 零命中。手段自检：同一组符号在 HEAD 上分别命中 16 / 6 / 4 / 6 / 5 / 5 / 4 次，工作区 0 次（`_held` 的 14 处命中全是别的语义——`zcode_launch_cfg.py:991-1102` 的模块锁、`lanzi/bot.py:142-207` 的单飞锁、`lanzi/webbridge.py` 的 `ws_held` 缓冲）——搜得到 → 搜不到，手段会报 |
| 删掉的符号有没有残留读点（前端） | `web/js/ web/*.html web/style/` 搜 `hold` / `held`：只剩 `flow/landing.js:26,48` 的 `out('hold', false)`（落地算法的状态词，与保活无关）与 `net/proxy-panel-ctl.js` 的 `_msgHeld`；`大回合执行中` / `等待后台任务` / `后台子代理在跑` 三句文案零命中。`ctxWaitKind` 的消费方只有 `pop/ctxcard.jsx:59`（产物 `ctxcard.js:59` 同步），没有弹层 / 输入卡 / 侧栏状态词残留 |
| `ctxWaitKind` 只返回 `'ask' \| ''` | `composer/model.js:335-340`；`ctxCardView` :308 只剩 `'ask'` 一支。`tests/js/pop-layer.test.mjs:1755-1770` 是行为级（真调函数看返回值）+ 变异体，:1794-1805 钉了 jsx 的接线 |
| 行协议路径（`_reader_loop` → `_read_frame` → `_dispatch_frame`）有无 hold 残留 | `session.py:2908-2962` 逐行读过：没有；两条路在 :2964 的 `_dispatch_frame` 汇合，收口段只剩 :3017-3021 一支。a816 只删了 `_reader_loop` 的分支、这次把汇合点也拆了，没有第三条路 |
| `_dispatch_frame(close=False)` 的调用方是否都自己收口 | 全库只有一个调用方 `_zcode_turn_failed`（:1388），:1389-1392 自己撤提问、落忙、`_zcode_turn_close(err=True)`；翻译器 `turn_failed` 动作带的 `res` 恒为 dict（`zcode_translate.py:526-535`、:547-550），不会给 `o.get` 喂 None |
| `turn_complete` 每回合两条前端幂等 | 后端 :3020（`_dispatch_frame`）+ :3226（`_turn_end`）各一条，基准即如此；`v4feed._on_turn_complete`（:728-749）两条都出 `d_state({"busy": False})`，`seal_streaming` 只封还标 `streaming` 的行（第二条无行可封）、`_reset_live_rate` 幂等，第二条的回合头 upsert 只把 `endedAt` 改晚几毫秒；前端 `v4paint.js:78-85` 用 `mem.lastBusy` 去重，第二条不重复触发 `setBusy` |
| `bg_busy()` 的五处调用方（hold 拆除后只剩它一道闸） | 逐一读过：闲置回收 `lifecycle.py:71`（`not s.busy and not s.bg_busy()`）、切模型 `session.py:1081`（`_bg` 为真则跳过重启并给 note，:1092-1102）、超窗续命 `session.py:1797` 与锁内复检 :1826、发送前热更 `session.py:1980` / :2004（`bg_busy() or busy`）、切方案重启机器人 `claude_default.py:1230-1245`（锁内 `bg_busy()` + `busy` 双判）。前台在跑的那一段都有 `busy` 并列挡着，收口之后靠登记表；登记先于主回合 result 到达（翻译器单队列 `zcode_translate.py:374-380` 按序 drain，`subagent_started` 动作不会排到 result 帧之后） |
| 主停止：前台没回合时点停止 | `interrupt()` :2280-2281 回 `(False, "当前没有进行中的回复")`，不起线程、不收进程；`tests/test_zcode_translate.py:2535-2544` 钉了 `session/stop` 没发、进程没关、登记还在。`_stop_async` :2287-2307 只剩「消息在路上」一种当场收进程的情形，docstring :2289-2291 把这个例外写明了。前端 `composer/foot.jsx:24-27` 的按钮在 `busy=False` 时是「发送」形态，用户在「后台在飞、前台空闲」时点不到停止——后台的停止走 C 域的停止键，口径对得上 |
| `_zcode_turn_stopped` 不再清登记 | :1375-1382 只收前台；`kill_proc` :1495 与 `_proc_exit` :3061 两处进程死亡路径仍清表，`_interrupt_async` :2327 走 `kill_proc`——「只停前台」与「进程死了全清」两段衔接完整 |
| 巡检线程的生命周期 | `_bg_monitor_ensure` :2758-2777 一次性闩锁、`while True` + 只认 `_closed`（:2771）；`_closed` 只在会话删除 `close()` :1576 置真；闲置回收只 `kill_proc`（`lifecycle.py:73`）、对象留在 `_sessions`，线程持有它不算泄漏。本批之前 `lifecycle._get_or_create` 对**每个**重建对象都拉起线程（diff 删掉的 :62-69），现在只在 `note_sub_started` :2679 / `note_bg_started` :2703 写表时拉起——线程数只减不增，没有新的累积路径。重建对象不需要人拉：进程死亡路径都清表（上面一行），重建出来的对象表是空的，下一次写表时自己拉 |
| `_notice_log_read` 的回放 | `transcript.py:41-63` 只依赖 `app_state.STATE_DIR` / `json` / `os`，三样都留着；唯一调用点 :622；`tests/test_big_session.py:271` 的 monkeypatch 不受影响。旧 `[保活` 卡在 `v4feed.py:1006` 与 `v4rebuild.py:717` 两处过滤都保留，回放不进投影 |
| 旧会话回放时残留的 `held` / `turn_hold` | 事件日志纯内存、代码不热更，同进程内不会有旧 `turn_hold`；真有也只是 `v4feed.ingest` :661-662 查不到处理方法静默丢弃。meta 里的旧 `"held": true` 没有任何读点（`git grep 'get("held")'` 在 `src/` 零命中），`sync_meta` 重写时 `to_meta` :463-503 不再写它、自然消失。state 帧不再带 `held`，`v4paint.js` 不读它，旧快照里的键被忽略 |
| 隔离探针是否真同步 | `tests/regression/big_probe.py` 与 `tests/test_regression_isolated.py` 在 HEAD 各有 4 处 `held`，工作区 0 处；diff 里 8 行 lambda / 断言都改成了 `{"busy": False}` 精确匹配，与 `v4feed._on_turn_complete` :748 现在发的帧一致（只改不跑，按指令） |
| 声明核对：交接第 23 节「阶段 1」那一段 | 「删」的十三样逐一在 `session.py` 搜不到（上表第一行）；「保留」的两张表 / `bg_busy()` / 24 小时 sweep / `_turn_end` 落盘（:3228-3235）都在；「`note_bg_started` 也拉起巡检」:2703；「`lifecycle.py` 不再拉起」diff 确认；「`_notice_log_read` 保留」:41；前端五件与 diff 一致；「基座自起的结果回合另开一个回合头（`backgroundResult`）」`zcode_translate.py:485` + `session.py:1373`，`tests/test_zcode_translate.py:1887-1888` 钉了 |
| 声明核对：源码注释与 docstring | 逐条对过：`session.py:405-410`（登记表）、:1363-1365（`_zcode_turn_begin`）、:1375-1377、:2287-2291（`_stop_async`，例外写明）、:2662-2665、:2683、:2793、:2965-2966、:3018；`v4feed.py:170-171`（`_settle_result_usage` 改了说法、逻辑没动——diff 确认只动注释与一行 return 注释）；`transcript.py:31-33`。除 P3-1 的四处外都对得上 |
| `v4feed.py` 的 result 早退分支删掉后账务 | `_settle_result_usage` 只剩 :1354 一处调用，签名去重 :186-189 仍在；`tests/test_v4feed.py` 新写的 `test_a_repeated_result_frame_does_not_settle_again` / `test_result_usage_cache_side_never_feeds_live_ctx` 验的是 tps 账的数值，不是源码字符串 |
| `test_roles_removed.py` 的 kept → BANNED 改钉 | `_notice_card` / `_notice_log_append` 进 BANNED（:54）并各配了变异样本（:220-223，往假仓库放一个同名定义，`scan` 必须报 `notice:`），`_notice_log_read` 仍是 kept（:65）——空结果有自检 |

## 未覆盖范围

- **B 域**（判定链 / 读模型 / 翻译器 `_on_subagent`、`_on_bg_task`）与 **C 域**（停止键）未审；`steer_message` 主体、
  `_steers_drop`、`_steer_fallback`、`_on_steer`、`POST /steer`、`steerMode` 等插话批次未审。只在追本域外溢时读到
  `zcode_translate.py:12` 与 `lanzi/bot.py:1317` 两处注释（P3-1）和 `session.py:411` / :421 两行注释（P3-2）。
- **基座的真实调度没有实测**：「主会话忙时在工具批次后吸收」到底是把通知注入当前回合、还是开一个嵌套回合，
  只读了交接的调研结论，没有起基座验证（见残余风险第 1 条）。`session.updated` 载荷里 `background` 字段的真实
  形态（`bg_busy()` 的登记来源）同样只在代码层核对（`zcode_translate.py:808`），归 B 域。
- **前端三份测试只读了 diff 行、没有跑 node**（未运行）；`pop/ctxcard.js` 产物与 jsx 的一致性只读了两处
  `ctxWaitKind(asks)` 调用点，没有跑转译比对（未运行）。
- `v4rebuild.py` 对同一回合两条 `turn_complete` 的合成逻辑没有逐行读（基准既有行为，与本批无关）。
- `_bg_shells_sweep` / `_bg_tasks_sweep` 的 24 小时兜底只读了代码，没有做时间推进的实跑。
- `lanzi/bot.py` 的等待链（`_saw_result` 之后对结果回合的处理）只读了 :1415-1427 一段，没有审机器人全链路。
- 只跑了 `tests/test_bg_hold.py` 与 `tests/test_v4feed.py` 两份定点；`test_zcode_translate.py` / `test_v4stream.py` /
  `test_v4_tail_first.py` / `test_roles_removed.py` 只读没跑。

## 残余风险 / 未竟事项

1. **【存疑】用户回合进行中基座若开嵌套结果回合，用户回合会收不了口。** 翻译器 `_on_turn_started`
   （`zcode_translate.py:486`）无条件把 `cur_turn` 换成新起跑的回合号，`_on_turn_completed`（:511-512）把号对不上的
   终态当「迟到的旧回合终态」丢掉；`_zcode_turn_begin`（`session.py:1369-1370`）在 `_turn_id` 已占位时直接早退。
   两者合起来：结果回合的 `turn.started` 插在用户回合中间 → 用户回合的 `turn.completed` 被丢 → `busy` 卡 True，
   点停止要等 `_STOP_WAIT_S`（:43，10 秒）超时后由 `_interrupt_async` 收进程，后台工作一起陪葬。前提是基座会在主
   会话忙时开回合而不是只注入通知——交接调研结论 A 的措辞是「主会话忙时在工具批次后吸收」，没有说清。
   **不是本批引入**（改动前用户回合里派出后台子代理、更早的后台子代理此时完成，同样走到这里），但本批让「后台在飞」
   的时间段不再被 hold 遮住，建议真机验一次这个顺序。
2. 三档「[保活]」提示卡随 hold 一起删了，长时运行的后台子代理从此没有任何提示（对齐时已告知用户）；要补的话
   是新需求。
3. **存量、归 C 域 / 前端另议**：主停止的本地收尾 `chatctl.js:694-729`（`stopGen`）先于后端应答无条件执行
   `_hgAgentsSweep(true)`（`panel.js:252-282`，把在跑的后台子代理标成 `err + interrupted`）与 `_subEnd()`
   （`subpane.js:864-873`，tab 停转、窗格收起），再靠 `_hgRegSyncSoon` 2 秒内翻正（`registry.js:71-72` 投影说
   running 就翻回）。改动前 hold 期点停止会收进程、后台真死，这个误标恰好是对的；现在主停止只停前台，它变成
   「先红后翻」的闪烁。a816 的行协议路径上早已如此，不是本批引入。
4. `bg_in_flight()` 去留（P3-1 第四处）需用户裁定。
5. **归插话批次、不计本域**：输入框占位 `panel.js:72-75` 在忙时仍写「继续输入将排队，结束后自动发送」，而
   `chatctl.js:680-687` 在忙时对纯文本的默认行为已是插话（`steerMode === 'steer'`），只有带附件 / 斜杠命令 /
   切成排队才进队列——文案与行为不符。两份插话批次审计报告里搜不到这条（`grep` 零命中），主会话对账时确认一下。

## 好活点名

- `bg_busy()` 的五处调用方都是「`busy` 与登记表并列」的写法，hold 拆掉以后「前台在跑靠 `busy`、收口之后靠登记表」
  两段自然衔接，没有哪一处是只靠 hold 期的 `busy=True` 撑着的——这是本批最该出错却没出错的地方。
- `_dispatch_frame` 的收口段从「两处快照 `_hold_now` 防 TOCTOU」的双分支收成一条直路，连同解释那套竞态的注释一起
  删干净，没有留下半截快照变量。
- 旧会话回放想得周全：`turn_hold` 走未知类型静默丢弃、meta 旧 `held` 键无人读、`[保活` 卡在实时投影与冷重建两处
  过滤都留着、`_notice_log_read` 的读侧一行没动。
- 测试同步是行为级的：`tests/test_bg_hold.py` 与 `tests/test_zcode_translate.py` 的主用例真起会话、假基座推帧，
  钉了「收口 / 能发新消息 / 结果回合另开头且来源是 `backgroundResult` / 登记起停」四件事；两份隔离探针各 4 处
  `held` 都真同步了；`test_roles_removed.py` 的 BANNED 改钉配了变异样本。
- 声明诚实：`_stop_async` 的 docstring 把「消息在路上时仍会当场收进程」这一例外写明了，没有把「只停前台」说满；
  交接第 23 节「阶段 1」那一段的「删」「保留」「顺手修正」三类声明逐条都能在代码里找到对应。

## 自验基线

- `PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/test_bg_hold.py tests/test_v4feed.py -q -p no:cacheprovider`
  → **184 passed / 0 红**（2.94s）。被测进程自报 `tempfile.gettempdir() = D:\AI_PROJECT\frontend-console\.temp\tmp_33824`
  （工程内 `.temp`，非 C 盘；conftest 导入期自隔离）。
- 空结果自检：见「已核查无问题」第一行（同一组符号 HEAD 命中 / 工作区零命中）。
- **未运行**：`tests/test_zcode_translate.py`、`test_v4stream.py`、`test_v4_tail_first.py`、`test_roles_removed.py`；
  `tests/js/pop-layer.test.mjs` / `v4-paint.test.mjs` / `topbar.test.mjs`（node）；两份隔离探针（按指令只改不跑）；
  转译产物一致性比对；结构守卫十二份（主会话自测记录为绿，本审计未复跑）。

## 整改情况

主会话整改，源码与测试的改动留在工作区：

- **P2-1 已修**，取方向一。`session.py` 的 `_zcode_turn_begin`：单槽已被占时直接返回、不动声明；事件来源不是用户
  口径（`origin != "userInput"`）而声明还在时，不拿声明、按事件的来源开回合；声明只被本条消息自己的起跑取走，
  取走时把发送落地时留下的气泡（`_pending_input`）一并画出来。`send_message`：发送落地时若回合的单槽被占而声明
  还在（在途期间被后台回合占了位），不开回合、不画气泡，声明与气泡都留着等本条消息自己的起跑事件；下一轮发送
  开始时与复活重置时清 `_pending_input`。
- **P3-1 已修**：`v4feed.py` 的 `_on_marker`、`zcode_translate.py` 模块 docstring、`lanzi/bot.py` 三处按现状改；
  `bg_in_flight` 的 docstring 改成实情（产品源码无调用方、只有测试在用），**去留留给用户裁定**（残余风险 4）。
- **P3-2 已修**：两张登记表的行注释补上 `exec_id` / `task_id`。
- **T-1 已补**：`tests/test_zcode_translate.py` 两条顺序用例——应答到了结果回合还在跑（气泡等自己的起跑，两个回合头
  的来源是 `backgroundResult` / `userInput`）与结果回合先收口（应答落地当场开）。
- **T-2 已修**：`test_monitor_thread_persistent` 改成行为级——用假的 `threading.Thread` 记下循环体后手动跑它
  （跑完一跳回到睡眠、中间不自退；`_closed` 后睡完一跳就退），巡检那一跳直接调 `_bg_monitor_tick` 验两张表的超时
  摘除；`test_registering_a_bg_shell_starts_the_watchdog_thread` 同样用假线程，不在 pytest 进程里留常驻线程。
- **声明同步**：《实现说明》第 24 章「大回合不锁」补了结果回合抢跑的口径。
- **未处置（遗留，交用户）**：残余风险 1（嵌套结果回合让用户回合收不了口——存量，需真机验这个顺序）、残余风险 3
  （主停止本地收尾「先红后翻」的闪烁——存量）、残余风险 4（`bg_in_flight()` 去留）、残余风险 5（插话批次的输入框
  占位文案与行为不符）。

定点：`tests/test_zcode_translate.py` 205 过 / 3 红（续会话后多出 `session/setModel` 的存量欠账，与本轮无关），
`tests/test_bg_hold.py` 10 过。
