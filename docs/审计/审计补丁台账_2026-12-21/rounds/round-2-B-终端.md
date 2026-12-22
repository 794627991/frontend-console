# 第 2 轮 · B 路：终端两条 P1 的修复（复审）

> **原文**：下面「一、子代理回执原文」是该路子代理（只读、白盒）最终回复的原文，回执到达即落盘，
> 未改动。主会话的核实与处置在「二、主会话核实」。

- **轮次范围**：只复审第 1 轮 P1 的修复（B-P1-1、B-P1-2）并审修复本身；顺带看同一片代码上两条 P2 的修复。
- **回执计数**：P0 0 / P1 0 / **P2 1** / **P3 3**，结论 PASS。
- **主会话核实后的处置**：见第二节。

## 一、子代理回执原文

**计数：P0 0 / P1 0 / P2 1 / P3 3 —— 结论 PASS（两条 P1 修复均成立，未发现修复引入的新问题）**

行号基准：工作区未提交改动（终端异步建连改造与本轮修复同在工作区），相对 HEAD `2a429ee0`。审计方法：只读读码（逐函数读修复点、调用链、配套测试与夹具），未运行任何测试与工具。

### （一）两条 P1 修复的验证（均成立）

**B-P1-1 前端 catch 补发取消 —— 已修【已证实】**

- **位置**：`web/js/term/sidebar.jsx:118-128`（`_connectStart` 的 `catch` 分支）
- **验证手段**：逐行读源码 + 转译产物 + 测试三方对照。
  - 源码 119-122 行：catch 开头补发 `fetch('/api/connect/cancel', …{conn_token: token}).catch(() => {})`，fire-and-forget，在 `if (st.byNotice) return {ok:false, err:'已取消'}`（123 行）**之前**执行——点取消与请求超时两个来路都补发；点取消的照旧回「已取消」。
  - 转译产物 `web/js/term/sidebar.js:120-126` 与源一致（catch 内补发两处齐全，另一处在 144-150 行的 buildTerminal catch，属既有）；产物 13 行有 `notifyPop` 导入，与源 `sidebar.jsx:11` 一致。
  - 测试 `tests/js/term-wiring.test.mjs:332-346`：两条来路（通知条取消 `byNotice`、请求超时 `byTimeout`）各断言「补发恰好一次、token 与发起请求相同、没建终端」。
- **测试不是假绿，依据**：
  1. 夹具 `connectRig`（214-249 行）的 `hold` 用真实 `AbortController` + `signal.addEventListener('abort')` 挂住请求，直到被掐才 reject——验的是行为不是签名。
  2. 变异对照（344-345 行）用 `CATCH_CANCEL`（313-316 行）做**精确源码替换**，逐字符比对过与源码 119-122 行一致；`mutant` 失配即抛错（`tests/js/helpers/async-rig.mjs:21-24`），将来注释改了对照会自己红，不会静默失效。
  3. 对照用例证明主用例敏感：变异体断言 `cancels == 0`，主用例断言 `cancels == 1`——去掉补发主用例必红。
  4. 夹具注入的名字与 `_connectStart` / `_connectDone` 用到的自由变量逐一核对：`notifyTask / notifyTaskDone / notifyPop / timeout / clearTimeout / fetch / AbortController / buildTerminal / connections / switchTab / refreshSidebar / refreshGlobalStatus / _recentAdd / closeConnection / $` 全部在注入清单里；缺 import 的兜底是 `analyze` 的 freeRefs（上一轮抓过一次，本轮**未运行** analyze，见「未覆盖范围」）。

**B-P1-2 MCP 发起请求挪进 try —— 已修【已证实】**

- **位置**：`src/harness/mcp_server.py:293-324`（`_connect_wait_result`）
- **验证手段**：逐分支读 + 读配套测试。
  - 发起请求在 `try` 内（302 行）；当场回绝先置 `settled = True` 再返回（303-305 行）——取消只针对「没拿到结果的那一次」。
  - `settled` 六条来路全部核对：发起失败（异常传播，settled=False → finally 补 cancel）、当场回绝（settled=True，不 cancel）、拿到终态（312-314，settled=True，不 cancel）、查询回 4xx（309-311，settled=False → cancel，正确：查不到不等于没建成）、查询网络失败（异常 → cancel）、等到 130 秒到点（315-317 → cancel）。无一错置。
  - finally 里 cancel 包在 `try/except Exception`（321-324 行）——补发失败**不会替换** try 体抛出的原异常。
  - `_CONNECT_HTTP = 15` 与 130 秒上限未被改坏：15 秒仍是一次请求/一次查询的 HTTP 超时，130 秒总窗由 `deadline` 控制（307 行）。
  - 测试 `tests/test_mcp_connect_wait.py:158-187`：行为断言（TimeoutError 传播 + `cancelled` 恰为那次 token + 无查询）+ 源码替换对照（挪回 try 外 → `cancelled` 空），变异命中自带 `assert inside in src`（177 行）——对照失效会自己红。

### （二）新发现

**R2-B-1（P2）【推演】MCP worker 进程在建连等待中死亡时，那次建连无人取消**

- **位置**：`src/harness/mcp_server.py:319-324`（`_connect_wait_result` 的 `finally`）
- **现象与触发条件**：AI 经 MCP 工具发起 `connect_ssh` / `connect_serial` 后、最长 130 秒的等待窗口内，MCP worker 进程被宿主杀掉或崩溃（如宿主对工具调用的超时处理、用户停止会话连带停 worker）——进程死亡时 `finally` 不执行，没有任何一方对那个 `mcp-…` token 发 cancel。
- **依据**：后端对一次建连的取消来路只有三个——cancel 路由（`src/term/routes.py:497-531`）、整页清场 `close_all_ports`（868-880 行，仅由前端 pagehide 的 sendBeacon 触发，`web/index.html:14-17`）、建连线程自查标记（`routes.py:413`）。worker 之死三者都不沾；后端没有「无主建连回收」。每一步有代码依据，未实测进程击杀。
- **后果**：连接建成后挂在 `_ports`，设备上留一条没人用的会话、占串口/SSH 连接数上限，直到后端重启——与第 1 轮 B-P1-1/2 的后果同类，只是触发更偏（需进程恰好死在 130 秒窗口内）。
- **建议修法**：给 MCP 建连登记进程级的「等结果中」清单，worker 优雅退出链里补发一次 cancel；或后端给 `mcp-` 前缀 token 的 pending 建连设最长存活期。需用户裁定是否本轮处理。

**R2-B-2（P3）【已证实】取消标记对「从未登记的 token」无人清理，缓慢积累**

- **位置**：`src/term/routes.py:514`（`api_connect_cancel` 的 `_mark_cancelled`）；清除点只在 `_connect_wind_up`（382 行）与 `_cancel_finished_job`（551 行），两处都以「存在对应建连任务」为前提。
- **现象与触发条件**：前端在请求**尚未到达后端**时就放弃（浏览器排队中 abort、MCP `_post` 在连接阶段抛错），补发的 cancel 打到一个永不登记的 token 上——标记留在 `_cancelled_tokens` 进程级 set 里，无人消费也无人清除。
- **依据**：`_mark_cancelled` 无条件写入（910-914 行）；wind_up 没有建连线程不会跑，`_cancel_finished_job` 对无 job 的 token 直接返回 None。
- **后果**：每次这种取消泄漏约几十字节，后端重启清零。量级无害，纯卫生问题。
- **建议修法**：cancel 路由对「token 映射为空且无对应 job」的未知 token 不入表，或给 set 设上限/定期清理。

**R2-B-3（P3）【推演】整页清场与建连受理之间的毫秒级窗口**

- **位置**：`src/term/routes.py:868-880`（`close_all_ports` 只扫已登记的 pending）与 56-73 行（`api_connect` 的 make/refused 检查到 `_connect_spawn` 之间）。
- **现象与触发条件**：connect 请求已进 Flask 处理但尚未 `_connect_spawn` 时，pagehide 的 beacon 到达——清场扫不到这条，随后 spawn、建成、无人认领。
- **依据**：`close_all_ports` 按 `_connect_jobs` 快照打标记；`_mark_cancelled` 只对快照里扫到的 job 打。窗口为毫秒级且要求用户恰在那一刻刷新。
- **建议修法**：spawn 时（锁内）再查一次 `_was_cancelled` 的「清场纪元」之类的粗标记，需用户裁定值不值得。

**R2-B-4（P3）【已证实】交接文档对 `pendingRig` 的描述与实现口径不符**

- **位置**：`docs/历史待办与报告/交接_审计整改_终端合流_2026-12-21.md:408`、`docs/审计/审计补丁台账_2026-12-21/rounds/round-1-B-终端.md:14`（「`pendingRig` 接受源码函数」）
- **依据**：实现是「接受**查询结果回调**」——`tests/js/term-wiring.test.mjs:427` `if (typeof src === 'function') { reply = src; src = CONNECT_SRC; }`，传函数时它当 reply 用，源码仍是 `CONNECT_SRC`。
- **后果**：读者可能误解夹具签名，无行为后果；夹具能力本身存在且被用例使用。
- **建议修法**：两处措辞改成「`pendingRig` 接受查询结果函数」。

### （三）对抗问题的逐条结论

| 对抗点 | 结论 | 依据 |
|---|---|---|
| 除 `_connectStart` 的 catch 外还有没有「在途放弃」没补取消 | **有一条：MCP worker 进程死亡**（R2-B-1）。其余全覆盖 | `_connectDone` 超时分支：terminal-core.js:852-856 `cancelConnect` 先 `_connectCancel` 再结算，测试 608-621；通知条取消且终端已建：102 行走 `conn.cancelConnect`；终端标签关闭：840-844 行 `onAbort` → `_connectCancel`，测试 642-662；页面刷新/关闭：index.html:14-17 sendBeacon → `reload_disconnect` → `close_all_ports` 给 pending 打 cancelled 标记，测试 311-321 |
| 补发取消会不会误取消别的建连 | **不会** | token 逐次随机生成（sidebar.jsx:89-90），一次建连一个；后端只按 token 精确查（routes.py:470-473、917-921），明确不按 port_id 遍历（497-509 行 docstring）；重复取消幂等：`set.add` 幂等、`_cancel_finished_job` 二次调用无连接可摘且再清标记（551 行） |
| 补发请求失败 / 抛在 catch 里会不会吞掉原结果 | **不会** | 补发是 fire-and-forget + `.catch(() => {})`（sidebar.jsx:121-122），常量 URL 不可能同步抛，后续 `return` 照常；MCP 侧 finally 的 cancel 包 `try/except`（mcp_server.py:321-324）。该分支无专门测试用例（结构安全，登记在案） |
| `_connect_settle` 三项挪进锁内有没有死锁 / 锁顺序问题 | **没有** | `_connect_jobs_lock` 临界区内只调 `_connect_forget_locked`（routes.py:332-336，不再拿锁）；`_ports_lock → _cancel_guard` 单向嵌套（412-419 行锁内查标记/绑映射，反向无）；`job.done.set()` 与 `push_conn_state` 在锁外（448-449 行） |
| `finished_at` 判据会不会让正常记录永不回收 | **不会** | `_connect_settle` 同锁必写非 0 时刻（445 行）；TTL 回收与上限回收有行为测试（test_term_connect_async.py:586-609，606 行设过期时刻后 prune 只剩 running） |
| `_connectRecheck` 返回 Promise 后「在途不叠」是否生效 | **生效** | poll.js:68-69 `Promise.resolve(r).then(done, done)`——fn 返回的 Promise settle 才排下一拍；`_connectRecheck` 的 Promise 因 `.catch(() => {})` 恒 resolve（terminal-core.js:935），`done` 必被调；挂死由 maxWait 12 秒兜底（poll.js:37），过期一拍回来 `live()` 为 false 不动界面（929 行），测试 590-597 |

### （四）声明核对（round-1-B 与 9.8 节 vs 代码）

| 声明 | 与代码一致性 |
|---|---|
| B-P1-1「catch 开头补发一次 cancel」「发不出去就算了」「点了取消的照旧回已取消」 | 一致（sidebar.jsx:121-123） |
| B-P1-1 测试名「请求还没回话就放弃……除了掐掉请求，还告诉后端别建了」 | 一致（term-wiring.test.mjs:332） |
| B-P1-2「发起请求挪进 try」「回绝路径先置 settled 再返回」、测试名 | 一致（mcp_server.py:300-305；test_mcp_connect_wait.py:158） |
| B-P2-1「三项都在锁内写，时刻先于状态」「回收条件加有结束时刻」、测试名、`_connect_wind_up` docstring 改现行规则 | 一致（routes.py:443-447、344-345；test_term_connect_async.py:612；routes.py:376-381） |
| B-P2-2「改成 return fetch(…).then(…).catch(() => {})」、既有用例加 Promise 断言 | 一致（terminal-core.js:925-936；term-wiring.test.mjs:480-482） |
| 「`connectRig` 加 `hold` 参数」 | 一致（214 行） |
| 「`pendingRig` 接受源码函数」 | **口径不符**（实为查询结果回调）→ R2-B-4 |
| 「已重新转译」 | 产物与源人工比对一致（sidebar.js 的 `_connectStart` 全函数与 import 行），未跑转译复核 |

### （五）核查无问题的范围

| 范围 | 手段 |
|---|---|
| `sidebar.jsx` 的 `_connectStart` / `_connectDone` 全函数 | 逐行读；在途窗口的取消来路枚举（onCancel / reqTimer / 网络错 / buildTerminal 抛出）与 `await` 微任务时序推演——`r.json()` 挂起期间 abort 会进 catch 补发；fetch 已 settle 后的插入点不存在（同步块一口气执行完，宏任务插不进） |
| `terminal-core.js` 的 `_termConnecting` / `cancelConnect` / `_connectSettled` / `_connectClosed` / `_connectRecheck` / `handleConnState` | 逐行读；超时/遮罩取消/标签关闭三条来路都先发 cancel；`_frameStale` 代次判断有变异对照测试（529-543） |
| `routes.py` 的 `api_connect` / `_connect_spawn` / `_connect_jobs_prune` / `_connect_settle` / `_connect_register` / `_connect_run` / `_connect_wind_up` / `api_connect_cancel` / `_cancel_finished_job` / `close_all_ports` | 逐行读；cancel 到达的六种时序（未达/spawn 前/握手中/已注册/已终态/标记被清前）逐一推演，均有兜底；spawn 失败清理（63-69 行）在锁外调 `_connect_forget` 无再入 |
| `mcp_server.py` 的 `_connect_wait_result` / `tool_connect_serial` / `tool_connect_ssh` / `_post` / `_get_status` | 逐行读；settled 六分支、异常路径、`dict(body, conn_token=token)` 不改原 body |
| 两份前端测试（term-wiring.test.mjs 全文 700 行左右）与后端两份测试的关键用例 | 全文读；`mutant` 失配即抛错（自守）、`run` 的 new Function 引用未注入名会抛 ReferenceError（非严格模式同样抛）、夹具注入清单与被测函数自由变量逐一对上 |
| `_cancelled_tokens` / `_conn_token_ports` 辅助函数（routes.py:899-948） | 逐行读；锁不嵌套反向 |

### 未覆盖范围

- **未运行**任何测试、`analyze`、转译与快照工具（只读纪律）——round-1 自报的「前端 81 过 / 后端 165 过 / analyze PASS」未复核；analyze 的 freeRefs 兜底依据是上一轮抓到过 `notifyPop` 缺 import 的历史记录（机制被证明会报）。
- 《实现说明》第 23 章的 B-P2-3 限定声明未逐句核对（超出本轮范围）。
- 合并流 `push_conn_state` 的下游（SSE 推送链）未深审，只核了它在 `_connect_settle` 的调用位置与锁外性。
- MCP worker 进程击杀场景未实测（R2-B-1 为推演，触发条件已写明）。

### 残余风险

- 512 条已结束记录的上限挤掉 job 后，MCP 晚到 cancel 找不到记录但连接仍在的缝隙：需 130 秒窗口内后端发生 512 次建连，极极端，属 `_CONNECT_JOBS_MAX` 的既定容量权衡，未单列。

## 二、主会话核实

回执不采信、逐条回代码核实。**两条 P1 的修复成立**这一结论与回执一致：`sidebar.jsx` 的 catch 补发在
`byNotice` 判断之前、产物与源一致；`_connect_wait_result` 的 `settled` 六条来路逐条对过。四条新发现
全部核实成立，处置如下（分级按用户在本轮中途的裁定：只有产品源码的问题才计 P0 / P1）：

| 条目 | 回执等级 | 核实 | 证据 | 处置 | 测试 |
|---|---|---|---|---|---|
| R2-B-1 MCP worker 进程在建连等待中死亡，那次建连无人取消 | P2 | **成立，但不是异步化引入的**：`_cancelled_tokens` 的三个取消来路确实都不沾 worker 之死。可 MCP 建的连接本来就设计成跨多次工具调用保留（`connect_ssh` 之后 AI 用 `send_command` / `get_buffer` / `disconnect` 操作同一条连接），worker 死后连接留在后端，同步时代完全一样——那时建连在请求线程里做完就注册进 `_ports`，同样没人断。worker 的优雅退出链（`/worker_shutdown` → `_shutdown_fin`）现在不停代理以外的东西，进程被杀时什么清理都不会跑 | 【推演】（未实测进程击杀） | **不在本轮修，列遗留交裁定**：要堵只能加新机制——worker 退出链补发取消（只覆盖优雅退出），或后端给「无主连接」设回收（先要定「谁算无主」，是产品定义） | — |
| R2-B-2 取消标记对从未登记的令牌无人清理 | P3 | 成立：`_mark_cancelled` 无条件写入，清除点只有建连收尾与 `_cancel_finished_job`，都以「有对应建连任务」为前提 | 【已证实】 | **修，但不按回执建议的修法**。「未知令牌不入表」会破坏「取消先于建连请求到达」的时序——取消先到时任务还没登记，标记留在表里，随后的建连线程靠它自杀；不入表就取消不了。改成：标记带打上的时刻（单调钟），积到 4096 个时丢掉最旧的一半（表里留着的都是没人认领的，要被消费的都是刚打上的）；不做定时清理 | `tests/test_term_connect_async.py` 新增 `test_cancel_marks_nobody_will_claim_are_capped_at_the_oldest_half`（行为断言 + 源码替换的对照：上限那一道拿掉则只增不减） |
| R2-B-3 整页清场与建连受理之间的窗口 | P3 | 成立：`close_all_ports` 扫的是建连表的快照，请求进了处理、还没 `_connect_spawn` 的那一条扫不到 | 【推演】（毫秒级窗口） | **修**：加「清场次数」（`_clear_epoch`，`close_all_ports` 在建连表的锁里加一）；`_ConnectJob` 记下创建时的次数，`_connect_spawn` 登记时对不上就按被清场作废办（与清场扫到的是同一个标记，建好即关）。只堵「请求已进处理、还没登记」这一段；「请求比清场晚到」的窗口同步时代同样存在，要堵得设宽限期，会误杀刷新后立刻发起的连接，不动 | 同文件新增 `test_a_build_requested_just_before_a_page_clear_is_still_cancelled`（含「没清过场的请求不受影响」与对照：登记时不看清场次数则连接留下） |
| R2-B-4 文档对 `pendingRig` 的描述与实现不符 | P3 | 成立：第一个参数传函数时它当查询结果用，源码仍是默认那一份。回执说两处，实际只有终端分片 9.8 节一处（本文件第 1 轮那行没有这句） | 【已证实】 | 措辞改成「接受查询结果函数」 | —（文档） |

- 顺带：`test_a_record_whose_end_time_is_not_written_yet_is_never_treated_as_expired` 里重复的 `import inspect` 去掉一个。
- **定点**：终端域十个文件 + 文档锚点守卫 **188 过**（`.temp/selftest/r2_term.log`）；点名 `AGENTS.md` 的守卫、
  模块化守卫、函数长度 / 注释卫生 / 无裸改名 / 裁剪 **639 过**（`.temp/selftest/r2_guards.log`）。
- **本路结论**：两条 P1 的修复成立；新发现里没有产品源码的 P0 / P1。
