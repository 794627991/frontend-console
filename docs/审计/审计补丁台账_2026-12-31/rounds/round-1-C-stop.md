# 对抗审计报告（第 1 轮 · C 域 停止键）：工作区，相对 eee96a6f（v4.2.0-a019）

- **git 版本**：`eee96a6f`（v4.2.0-a019 通用子代理模型整条链路退役 + …）；审计对象是工作区里叠在它之上的未提交改动，只审 C 域（阶段 3 停止键）。
- **审计日期**：2026-12-31
- **行号基准**：工作区，相对 `eee96a6f`。涉及文件：`src/harness/session.py`（`stop_work` / `stop_handles` / `_v4_command` / `note_bg_started` / 常量改名）、`src/harness/routes.py`（`POST /work_stop`、`/agents` 的 `stop`、`/sessions` 的 `bg_shells`）、`web/js/harness/registry.js`、`sessions.js`、`taskpanel.js`、`taskpane/model.js`、`taskpane/pane.jsx(+js)`、`flow/items.jsx(+js)`、`flow/agtlive.js`、`flow/convhost.js`、`v4main.js`、`web/style/flow.css`。两份 jsx 的产物只做了一致性校验（`node tools/web-build/build.mjs --check`：74 个 .jsx 一致），没有逐行读。
- **审计方法**：读码（逐块 diff + 调用链 + 声明反查）+ 对照基座源码（`vendor/zcode/apps/zcode-cli`）与实测报告（`D:\AI_PROJECT\test\research\bg-subagents\C_隔离实测结论.md`）+ 定点跑测试。不改任何被测文件。
- **范围**：任务指令列的 11 个对抗点；A 域（拆 hold）与 B 域（判定链）不在本轮。

## 结论

P0 = 0，**P1 = 1**，P2 = 1，P3 = 2；测试与文档问题 T = 3（按 P2 口径报，不计修复轮次）。**FAIL**（一条 P1：`stop_work` 的 docstring 与实现说明都承诺「基座说它已经停了就顺手摘登记，终态事件不来也不让它挂在面板上」，实现只摘了后端登记表，面板「子智能体」行的状态不读登记表，行照旧显示运行中；同一路径前端也不再同步，停止键留在行上、再点报「停不了」）。

停止命令的参数、应答三形态的处理、`bg_shells` 改形态的消费方、`_v4_command` 抽取的前后等价、`canStop` 从后端清单到三处渲染的闭环，逐条核过没有问题（见「已核查无问题」）。

## 发现明细

### P1-1【已证实】基座回「已经停了」时只摘了后端登记表，面板上子代理行照旧运行中、停止键也不消失——docstring 与实现说明承诺的「不让它挂在面板上」对子代理没有实现

- **位置**：`src/harness/session.py:2172-2177`（`stop_work` docstring：「只有基座说它已经不在跑的那一种顺手摘掉（终态事件不来也不让它挂在面板上）」）、`2211-2215`（`not_running` / `not_found` 分支：`table.pop(key, None)` 后 `return True, None, "它已经停了"`，不发任何事件）；`web/js/harness/sessions.js:323-327`（`stopWork`：成功且带 `note` 只 `showBanner`，不触发注册表同步）；`docs/规范/工程实现说明.md:1531-1532` 同一句声明。
- **证据**：
  - 面板「子智能体」栏的行来自 `_HG.agents` 档案（`taskpanel.js:193-199` `agentsView` → `agentRows(_HG.agents)`），档案状态来自 `/agents` 投影（`registry.js:_hgRegToLocal` 的 `done` 取投影 `status`）与 SSE 起跑帧；读模型与判定链不读登记表（`grep _bg_tasks|_bg_shells|stop_handles` 在 `subagent_readmodel.py` / `subagent_projection.py` / `zcode_store.py` / `v4feed.py` 零命中）。
  - `stop_work` 的 `not_running` 分支被测试钉死为「不在这里合成终态帧」（`tests/test_steer.py:947-948`）——前端拿不到任何状态变化。
  - 摘登记只改变下一次 `_hgRegSync` 带回的 `stop` 清单（`canStop` 变假），而 `stopWork` 成功后不调 `_hgRegSync`；注册表同步的触发点只有四处：会话流快照到达（`convhost.js:114`，切会话 / 切回时）、回合收尾的 sweep（`panel.js:281`，要有 `swept`）、面板打开或面板在场时回合结束（`taskpanel.js:162-168,186-187`）、`panel.js:128` 的强制重查。后台子代理在飞时主回合已收口（A 域拆了 hold），`not_running` 这一路又没有终态事件可扫——下一次同步要等用户切会话再切回、重开面板，或下一个回合结束。
  - 后台命令那半边成立：`bg_shells` 的真源就是 `_bg_shells`，随 `/sessions` 轮询下发（`panel.js:54-66`、`capsule/model.js:36-45`），摘了登记下一拍条目就没了。
- **后果**（触发条件：基座对停止命令回 `…not_running` / `…not_found`——实测里「已停的再停」「不存在的 workId」都是这个形态，终态事件丢失时用户点的第一次停止也会落到这里）：用户点「停止」→ 横幅「它已经停了」→ 面板「子智能体」栏那一行仍「运行中」、转圈、行尾「停止」键还在 → 再点 → 横幅「停止失败：这个子代理停不了：只有本次运行派出的后台子代理才有停止的凭据」。同一个行两次点击两种说法，行一直挂到基座推来终态或进程退出。
- **修法**：二选一，需用户裁定——(a) 保留「不合成终态帧、以基座为准」的口径，把 docstring 与实现说明里「终态事件不来也不让它挂在面板上」改成「只摘登记表，面板上的状态仍等基座的终态」，并让 `stopWork` 在 `note` 回来后调一次 `_hgRegSync(sid)` 把停止键摘掉（`sessions.js:325` 处）；(b) 真做到「不挂面板」：`not_running` 分支对子代理也走 `note_sub_result` 合成一条带 `stopped` 的终态信封——但这与阶段 2「不猜、以基座为准」冲突，且 B 域判定链「进程活着其余按在跑画」会把它翻回来，不建议。

### P2-1【推演】同一代理号在登记表里有两条时，`stop_work` 取遍历到的第一条——取到陈旧的那条就把「没停掉」报成「它已经停了」

- **位置**：`src/harness/session.py:2184-2187`（`stop_work` 子代理分支：`for k, v in dict(...).items(): if v and (k == ident or v.get("aid") == ident or v.get("task_id") == ident): key, row = k, v; break`）。
- **证据**（条件链）：
  1. 基座续派（SendMessage 恢复）会给**新的** `executionId`，并在父会话写一条与首跑同形的 `SubagentSpawned`（`background: true`、`parentToolCallId` 为续派的调用号、`resumed: true`）：`vendor/zcode/apps/zcode-cli/packages/core/src/subagent/runner.ts:1300-1310`（`executionId: crypto.randomUUID()` 在 resume 路径）、`:1520-1533`（`announceSubagentStart` 载荷 `background: true`）；订阅面上它落 `session.updated`（`bootstrap/src/zcode-protocol/session-mapper.ts:1556-1557` 的 default 分支，首跑实测形态就是这条映射的产物）。本工程 `_on_subagent`（`zcode_translate.py:803-810`）照常发 `subagent_started`，`note_sub_started`（`session.py:2675-2678`）以新调用号新登记一条——**同 `aid` 两条并存**。
  2. 首派那条靠首派轮的 `completed` 事件摘（`note_sub_result:2689`，`tid` 精确命中只删它）。正常顺序下它在续派之前就摘了；**首派轮终态事件丢失**（订阅断线期间完成）时它留在表里，排在新登记之前（dict 插入序）。
  3. 此时 `stop_handles()` 仍列出该代理号（`2166-2167` 取集合），前端画键；用户点停止 → `stop_work` 遍历到首派那条 → 发 `stopSubagent {taskId, executionId: 首派的号}` → 基座 `task.executionId !== options.expectedExecutionId` 一律回 `background_task_not_running`（`vendor/.../core/src/runtime/methods/background.ts:100-102`）→ 本工程按「它已经停了」回成功、摘掉首派那条（`2211-2215`）→ **续派那一轮仍在跑**，面板上停止键再点一次才停掉它。
  4. 另一形态：第一条是无执行号的旧登记（`exec_id` 为空）→ 回「基座没给这个子代理的执行号，停不了」（`2190-2191`），而清单说它停得了。
- **后果**：用户看到「它已经停了」，子代理还在跑；停止键还在，再点一次才真停。触发条件「首派终态事件丢失 + 续派」不常见，故 P2。
- **修法**：`2184-2187` 改成在同 `aid` / 同 `task_id` 的条目里取 `t0` 最大且 `exec_id` 非空的那条（或对每条都发一次命令，取最后一次应答）；`stop_handles()` 的判据与它保持同一口径。需真机复现一次续派场景（见残余风险）。

### P3-1【已证实】`_HG.stopHandles` 不随会话切换清场，与 `_HG.agents` / `_HG.dyn` 的口径不一致

- **位置**：`web/js/harness/sessions.js:75-76`（切会话 `_HG.agents = null; _HG.dyn = null;`）、`web/js/harness/registry.js:200`（`_HG.stopHandles` 只在 `_hgRegSync` 回来时整份换）。
- **证据**：`tidMap` / `aidKey` 同样不清（存量口径）；`stopHandles` 是本批新增字段，沿用了「只在 Sync 时换」。
- **后果**：切会话后、新会话首次同步之前，`_HG.stopHandles` 带着上一个会话的清单。代理号与调用号都是基座给的全局唯一号，不会与 新会话的档案键撞上——实际不画错键，只是口径不一致。
- **修法**：`sessions.js:75` 旁边加一行 `_HG.stopHandles = null;`。

### P3-2【已证实】`steer_message` 里残留一个没人用的 `import uuid as _uuid`

- **位置**：`src/harness/session.py:2238`（`steer_message` 体内；命令号改由 `_v4_command:2152,2158` 生成）。
- **证据**：函数体内再无 `_uuid` 引用。
- **后果**：无行为变化；死代码。
- **修法**：删掉这一行。

## 测试与文档问题（T-n，按 P2 口径报，不计 P0 / P1、不计修复轮次）

- **T-1** `tests/test_steer.py:901-1057` 停止相关 9 条：`code.endswith("not_found")` 这一半（`session.py:2211`）没有任何用例——只钉了 `not_running`；应答不是字典、`status` / `reasonCode` / `message` 不是字符串的边界（`2206-2208`）没有用例；同一代理号两条登记的取法（P2-1）没有用例。另外 `test_an_already_stopped_one_counts_as_done_and_unregisters`（`:940-948`）的 docstring 写「终态事件不来也不让它挂在面板上」，断言验的是后端登记摘除与「不合成终态帧」——「面板上不挂」这半句没有对应断言（它验的其实是对的，是产品 docstring 错了，见 P1-1）。
- **T-2** `/sessions` 的 `bg_shells` 新形态（每条 `{tid, t0, desc, cmd}`、不再带 `task_id`）没有路由层测试：`tests/test_bg_shells_route.py:76-80` 只验 `desc` / `cmd` / `t0` / 条数 / 截 20，`tid` 字段与「基座的号不发前端」都没钉。建议在 `test_bg_shells_route.py` 补一条：登记带 `task_id`，断言应答每条有 `tid` 且 `task_id` 不在键集里。
- **T-3** `docs/交接_…_2026-12-23.md:840`「清单由后端登记表给，派出的那一拍就有」说的是后端；前端要等注册表同步（回合收尾 2 秒后的 sweep，或面板打开 / 切回会话）才拿到，这之前面板与会话流都不画键。建议补一句，免得下一轮当成缺陷重查。

## 必须对抗的点：逐条结论

| # | 对抗点 | 结论 |
|---|---|---|
| 1 | 停止命令的参数对不对；续派后停得掉吗 | **参数正确**：`_on_subagent` 取 `agentId` → 信封 `task_id`/`aid`，`executionId` → `exec_id`（`zcode_translate.py:808-809`）→ `note_sub_started` 存进 `_bg_tasks[tid]`（`session.py:2675-2678`）→ `stop_work` 发 `{taskId: row["task_id"], executionId: row["exec_id"]}`（`2192`）。`_on_bg_task` 取 `taskId`（`exec_…`）→ `task_id`，`toolCallId` 只当登记键（`zcode_translate.py:835,850`）→ `note_bg_started` 存 `_bg_shells[tid]["task_id"]`（`session.py:1353-1355,2701-2702`）→ 发 `{workId: row["task_id"]}`（`2199`）。与 C 报告 §2 / §3 一致。**续派**：基座源码证实续派产生新 `executionId` 且写同形 `SubagentSpawned`（`background: true`），本工程会新登记一条、停得掉；但同代理号两条并存时取第一条 → **P2-1**（事件顺序正常时不触发）。 |
| 2 | 应答三形态 | `code.endswith("not_running")` / `("not_found")` 对实测的 `fault.command.subagentStopRejected.not_running` / `fault.command.backgroundWorkCancelRejected.not_running` / `…not_found` 成立；基座源码里带 `expectedExecutionId` 的停止只有 `not_found` / `not_running` 两种拒绝（`background.ts:96-102`），其余（能力缺席、`proto.invalidPayload`）原话透出。`ack` 非字典 → `{}` → 「没说原因」；三个字段非字符串被 `str()` 兜住；`call` 超时 / 错误帧抛 `ZcodeProtoError` → 「基座没应答（…）」（`zcode_proto.py:365-392`）。无问题。 |
| 3 | 摘登记的并发；`key` 对不对 | `stop_work` 遍历前 `dict(...)` 快照、`note_sub_result` 用 `list(items())` 快照、各自 `pop(k, None)`——CPython 下单条 `dict.pop` 与 `dict()` / `list(d.items())` 拷贝都在 C 层一次完成、不释放 GIL，两线程交错最坏是一方 pop 到 None，不抛「dictionary changed size」。`bg_in_flight_clear` 换的是新对象，`stop_work` 在 pop 前重新取 `self._bg_tasks`（`2212`），不会写进旧表。`key`：bash 分支 = `ident`（strip 后的调用号 = `_bg_shells` 的键）；子代理分支 = 登记表的键（调用号）。都对。 |
| 4 | `bg_shells` 改形态 | 值一定是 dict：唯一写入口 `note_bg_started:2701` 写 dict，`bg_in_flight_clear` / `__init__` 置 `{}`，`_bg_shells_sweep` 只 pop。消费方全查：前端 `capsule/model.js:36-45`（只读 `t0`）、`panel.js:62-66`（原样交给 `jobsView`）、`sessions.js:229`；测试 `test_bg_shells_route.py` / `capsule.test.mjs` / `test_session_launch.py` / `test_scheme_capacity.py` / `test_v4stream.py` / `role_triggers.py` 只用 `t0` / `desc` / `cmd`；探针 `big_probe.py:2000` 只回 `/agents`，不读 `bg_shells`。`[:20]` 截断是基准就有的，新形态下被截掉的那条不在面板上、也不在 `canStop` 清单的消费面里，不产生「清单有、面板无」的可见差异。无问题。 |
| 5 | `canStop` 数据流闭环 | 后端 `stop_handles()` → `/agents.stop`（`routes.py:1714`）→ `_hgRegSync` 在凭据检查之后写 `_HG.stopHandles`（`registry.py:188,200`）→ `_hgRegToLocal` 的 `canStop = !_done && _stopsHas(stops,'subagent',e.agentId)`（`:90`）→ `agentRowView`（`st==='run' && !!a.canStop`）→ `SubRow`；后台命令：`/sessions.tid` → `jobsView(…,_HG.stopHandles)` → `JobRow`；会话流：`agentHooks.agentStops`（代理号 + `tidMap` 归链的调用号）→ `convhost.syncSettled` → `agtlive.stopAll` → `AgentRow`。**首个同步之前**两处都不画（`stopHandles` 为 undefined、`stops` 为空），与声明一致。**同步完成的回调**：`_hgRegSync` 末尾 `notifyAgentFiles()`（`registry.js:383`）→ `syncSettled`，会话流跟着清单走。**切会话**：`_regFetchAgents` 在 fetch 之后比 `_HG.sid !== sid` 与凭据（`:188`），切走的那次回不来；`_HG.stopHandles` 不清场但无害 → P3-1。**pending 条目**不带 `canStop`（`registry.js:281-291`），稀疏档没有代理号、`_stopsHas` 也判 `!!id`，不会误命中。闭环成立。 |
| 6 | `jobsView` 的 key；`TaskPane` 的 memo 依赖 | key 改为调用号（无调用号回退 `t0#i`），`JobRow` 是无状态的直接函数调用、React 按 key 复用不丢东西。`useMemo` 依赖 `[on, active, now, rev, sessions]`（`pane.jsx:173`）不含 `_HG.stopHandles`，但有运行中的行或后台命令时 `ticking` 为真、`now` 每秒变（`:176-180`），清单变化最多 1 秒后体现；`rev` 在非 quiet 的 `_hgRegSync` 后经 `renderSideStatus()` → `capsuleDirty()` 也变。**摘登记之后**（`not_running` 路径）没有同步来源 → 键不消失，并入 P1-1。 |
| 7 | `.fl-agent` 改横排 | `fl-agent` 全库只有 `AgentRow` 一处用（`items.jsx:284`），派生选择器只有 `.fl-agent.fail .fl-tstate`（在 `.fl-arow` 内，不受影响）；`.fl-arow` 只在 `.fl-agent` 下，`flex:1; width:auto; min-width:0` 无停止键时占满，`.fl-atext` `flex: 0 1 auto` + ellipsis 能给 `.fl-astop`（`flex:none`）让位。子代理窗格用的也是 `AgentRow`，但每个 `mountConversation` 各建一个 `agentLive()`（`convhost.js:43`），子窗格的 `stops` 永远为空、不画键，布局与原来等价（单子元素 `flex:1` = `width:100%`）。只读了规则，没在真实界面看效果。 |
| 8 | `steer_message` 抽助手前后等价 | 基准提交里没有 `steer_message`（插话批次也未提交），对照的是插话批次的审计记录与现有测试：`_v4_command` 的信封 `workspace{workspacePath,workspaceKey}` / `commandId` / `clientId` / `sessionId` / `type` / `payload` / `issuedAt` / `timeout` 与 `tests/test_steer.py:455-458` 钉的一致。`_v4_command` 的 `raise RuntimeError("基座不在运行")` 落在 `steer_message` 的 `except Exception as e` 里 → `_steer_fallback(text, "基座没应答（基座不在运行）")`（`:2242-2243`），「回落排队」不变，没有抛出去的窗口。`_STEER_CLIENT` / `_STEER_TIMEOUT_S` 全库源码与测试零残留（只在两份历史文档里被引用）。 |
| 9 | 路由 | `_get_or_create`（`lifecycle.py:16-25`）只对元数据里已存在的 sid 重建对象，不存在的返回 None → `/work_stop` 回 404、**不会顺手建会话**。`kind` 不在 `subagent|bash` → 400，缺 body → `{}` → 400；`ok=False` 一律 400 且带 `err`，`apiPost` 把 `err` 弹成「停止失败：…」（`core/util.js:588-591`）。`route_inventory.json` 已含 `/work_stop`（`:328`）；`big_probe.py` 对 `/agents` 回固定应答、不读 `stop`，前端 `agentStops` 对形态不对的按空算。无问题。 |
| 10 | 声明核对 | 实现说明第 24 章「停止后台工作」八条：命令形态、号从哪来、`stop_handles` → `/agents.stop`、前端单入口 `stopWork`、三样数据源——逐条对上；**「顺手把登记摘掉——…终态事件不来也不让它挂在面板上」对子代理不成立 → P1-1**。`stop_work` / `stop_handles` / `_v4_command` 三个 docstring：`stop_handles`「前端照这份清单决定画不画停止键」属实（P2-1 的取法问题不影响清单本身）；`_v4_command` 属实。第 23 节「为什么停止键不是运行中就画」属实（T-3 建议补一句前端时序）。 |
| 11 | 测试侧 | 七份 node 测试里停止相关用例都是行为级：`task-panel`（真渲染 `SubRow` / `JobRow`、变异体把 `r.canStop ?` 换成 `true ?`、把 `canStop: st === 'run' && …` 换成 `canStop: true`）、`flow-turn`（react-rig 真点、代理号交给入口）、`flow-live`（`stopAll` 变了才通知）、`flow-ledger`（切 `v4main` 源码真跑 `agentStops`、变异体去掉调用号归并）、`guard-harness`（切 `_hgRegToLocal` 源码、变异体去掉清单判定）、`flow-steer`（切 `stopWork` 源码）。没发现「名字说验了、断言没验」。`flow-delegate` 的钩子对账守卫（`:592-596`）：`called` 只抓字面量 `call(hooks, '名'`，豁免集 `AGENT_HOOKS` 从 `agentHooks` 源码字面量取——组件调了不存在的名字仍不在集合里、仍会报；只多豁免了真实存在的钩子，没有把该报的漏掉。缺口见 T-1 / T-2。 |

## 已核查无问题

| 项 | 结论（手段自检） |
|---|---|
| `stopSubagent` / `cancelBackgroundWork` 的载荷字段 | 沿 `_on_subagent` → `note_sub_started` → `stop_work` 与 `_on_bg_task` → `note_bg_started` → `stop_work` 两条链逐行读；`tests/test_steer.py:931,996` 真调 `stop_work` 并断言发出的载荷（不是签名比对），变异掉 `taskId`/`executionId` 任一字段会红 |
| `code.endswith` 对实测原因码 | 把 C 报告 §2 / §3 的三个原因码代入 `2211`：前缀不同、后缀都是 `not_running` / `not_found`；基座 `background.ts` 里带 `expectedExecutionId` 的拒绝只有这两种 reason |
| `dict.pop` 两线程并发 | 三处写入点（`stop_work` HTTP 线程、`note_sub_result` 协议读线程、`_bg_tasks_sweep` 巡检线程）都先 `dict()` / `list()` 快照再 `pop(k, None)`；没有「遍历中改大小」的路径 |
| `bg_shells` 消费方 | `grep -rln "bg_shells\|bgShells"` 全库（web / tests / src）命中 16 个文件逐个看字段用法：读形态的只用 `t0` / `desc` / `cmd`（`capsule/model.js:36-45`、`capsule.test.mjs`、`test_bg_shells_route.py:76-80`、`test_session_launch.py:238-257`）；`test_launch_cfg.py:45` / `test_fc_test_isolation.py:56` 只在注释里提到文件名，`test_audit_and_stop.py` / `test_subagent_chain_state.py` 命中的是别的名字（`bgShells…`），不读形态 |
| `_hgRegSync` 回来时会话已切走 | `_regFetchAgents:188` 在 `r.json()` 之后比 `_HG.sid !== sid` 与 `_regSyncReq.live`，切走的那次返回 null、`_hgRegSync` 第一行就 return，不会把 A 的清单写进 B |
| `agents.canStop` 在子代理窗格里会不会缺 | `mountConversation` 每个视图各建一个 `agentLive()`（`convhost.js:43`），`canStop` 处处存在；子窗格走 `createSubSide` 不调 `stopAll`，`stops` 恒空、不画键 |
| 会话流停止键的同步时机 | `convhost.js:114` 先发起 `regSync`（不等）、`:122` 的 `syncSettled` 用的是旧清单，但 `_hgRegSync` 完成后 `notifyAgentFiles()`（`registry.js:383`）→ `syncSettled` 再对一遍；`flow-live.test.mjs:183-186` 切源码钉了这一拍 |
| `apiPost` 对 400 的处理 | `core/util.js:588-591`：非 `ok` 弹「停止失败：<err>」并 resolve `{ok:false}`，`stopWork` 的 `.then` 不会变成未处理 rejection |
| 重复点击停止 | 第二次落到基座 `not_running` → 摘登记 + 「它已经停了」横幅；`accepted` 那次基座立刻推终态，无害 |
| `/work_stop` 对空 `id` / 非字符串 `kind` | `stop_work` 两分支都不命中 → 400 原话；`kind not in (...)` → 400 |
| 行协议那条路的后台命令 | `session.py:2600` 的 `note_bg_started(tid, desc, cmd, 0)` 不带号 → `stop_handles` 不列、`stop_work` 回「基座没给这条后台命令的号，停不了」，前端不画键（`tests/test_steer.py:1001-1003` 钉了） |
| 两份 jsx 产物与源一致 | `node tools/web-build/build.mjs --check`：「转译产物与源一致（74 个 .jsx）」 |
| UI 禁 emoji | 新增按钮文案「停止」、`aria-label`「停掉子代理 …」「停止后台命令」、`.fl-astop` 无图标；`⇢` 属插话批次（SteerRow），不在本轮 |
| 注释里的来历坐标 | `_v4_command` / `stop_work` / `stop_handles` / `agentStops` / `stopAll` / `jobsView` 的新注释里没有版本号 / 提交号 / 日期 / 轮次（`用户令「…」` 带原话短语，合规） |
| 对外版零残留 | 本域 `+` 行里没有内网标识；`clientId` 仍是 `frontend-console` |

## 未覆盖范围

- **真机端到端没做**：派后台子代理 → 点停止 → 看基座推来的终态与面板收场；派后台 Bash → 点停止；续派（SendMessage）后再点停止。都要真起基座 + 模型请求，留给用户验收。P2-1 的条件链里「首派终态事件丢失」没有实测；续派事件到订阅面只读到 `announceSubagentStart` 的载荷与 `session-mapper.ts` 的 default 分支（落到 `session.updated`），payload 是否原样透传没有逐行读——首跑实测形态带全 `agentId` / `taskId` / `executionId` / `parentToolCallId` / `background`，续派同形是据此推得。
- `pane.js` / `items.js` 两份产物只做了一致性校验，没有逐行读。
- `flow.css` 的横排只读了规则与类名用法，没有在真实界面看效果（窄宽下 `.fl-arow` 与 `.fl-astop` 的实际换行）。
- 没有重跑与登记表间接相关、但不读 `bg_shells` 形态的测试（`test_bg_hold.py` / `test_session_launch.py` / `test_scheme_capacity.py` / `test_v4stream.py` 等）；只跑了任务指令点名的定点。
- `_hgRegSync` 以 `quiet: true` 调用的那一次（`panel.js:128`）之后面板靠 `now` 每秒重算，没有逐行核 `taskpanel.js` 的 `taskPull` / `taskTurnEnd` 全链。
- `note_sub_result`（`session.py:2682-2693`）按代理号摘全部登记的行为不在 C 域改动内，只在推演 P2-1 时读到它，没有对它单独审（通知迟到于续派起跑时会不会误删续派登记，属 B 域）。

## 残余风险 / 需用户裁定

1. **P1-1 的修法要用户裁定**：是改口径（摘键、改 docstring）还是真合成终态（与「不猜、以基座为准」冲突）。
2. **P2-1 需真机复现一次续派场景**再决定改不改：派后台子代理 → 等它完成 → 续派 → 点停止，看基座应答是 `accepted` 还是 `not_running`。按代码推演正常顺序下会取到续派那条、应答 `accepted`；只有首派终态丢失时才踩到。
3. C 报告 §8 留的待办「目录拿不到时停止键怎么处置」本轮没有正面回答：现在只认登记表，目录拿不到不影响（登记表在起跑事件那一拍就写了）；若起跑事件本身丢了，键不画、用户没有别的入口停它——与「不骗人」的口径一致，但是不是用户要的，请用户确认。

## 好活点名

- 后端测试真调 `stop_work` 断言发出的载荷与登记表的去留，前端用 react-rig 真点停止键、变异对照真改条件（`r.canStop ?` → `true ?`），不是签名比对。
- 停止命令的形态有实测 + 基座源码双重依据，`code.endswith` 的两种后缀与基座 `background.ts` 的拒绝集合一一对上。
- `bg_shells` 改形态前把消费方收得很干净：只读 `t0` / `desc` / `cmd`，基座的号不往前端发，`tid` 只做停止时的认领键。
- `canStop` 的三处渲染只认后端清单，前台子代理、进程重启后的旧条目、行协议的后台命令都不画键——「画了点了报错不如不画」执行得彻底。
- 会话流的「停得了吗」做成独立数据源，与实况、结束状态各有各的订阅者，不把只关心「能不能停」的行拉着跟实况重画。

## 自验基线

- `PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/test_steer.py -q -p no:cacheprovider`：**63 过 / 0 红**（只设了 `PYTHONDONTWRITEBYTECODE`，未设 `FC_TEST_TMP` / `TEMP` / `TMP`，未传 `--basetemp`）。
- `node --test` 七份：`task-panel` 33、`flow-turn` 28、`flow-live` 16、`flow-ledger` 8、`guard-harness` 14、`flow-steer` 14、`flow-delegate` 11，合计 **124 过 / 0 红**。
- `PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/test_bg_shells_route.py -q -p no:cacheprovider`：**2 过 / 0 红**（它用 `tempfile.mkdtemp`，`tests/conftest.py` 的自隔离在导入期把 `tempfile` 钉进工程内 `.temp`，不落 C 盘）。
- `node tools/web-build/build.mjs --check`：74 个 .jsx 产物与源一致。
- 未运行：全量 pytest / 全量 node、`tests/test_bg_hold.py`、结构守卫 12 份、前端工具链 `analyze` / `lint` / `regress` / `shell` / `guards`。
- 没有连 9222、没有碰运行中的实例、没有打印任何密钥；没有写入工程内除本报告之外的任何文件。

## 整改情况

主会话整改，源码与测试的改动留在工作区。P1-1 取修法 (a) 的加强版（不合成终态、以基座为准）；方向是主会话定的
（用户尚未裁定），汇报里明说、用户验收可改：

- **P1-1 已修**。后端 `subagent_readmodel.poke_catalog(sid)` 清开目录节流（`_cat_dirty` 置真、`_cat_asked` 清零），
  `stop_work` 在 `accepted` 与 `not_running` / `not_found` 两条成功路径上都调它——紧跟的那一次 `/agents` 查询就去问
  目录，那一行由目录挪到已结束；前端 `stopWork` 成了（带不带 note 都算）拉一次 `_hgRegSync(sid)`，失败不拉。
  `stop_work` 的 docstring 与《实现说明》第 24 章的声明改成现在的做法，「终态事件不来也不让它挂在面板上」删掉。
- **P2-1 已修**：`note_sub_started` 对同一个代理号只留最新一轮的登记（续派进来时摘掉上一轮的）；`stop_work` 在命中
  的条目里取「有执行号优先、再取最新」的那条。`stop_handles()` 的判据不变（有号才列），两边口径一致。
- **P3-1 已修**：`sessions.js` 切会话清场处加 `_HG.stopHandles = null`。
- **P3-2 已修**：`steer_message` 里残留的 `import uuid as _uuid` 删掉。
- **T-1 已补**：`not_found` 分支、应答不是字典 / 字段不是字符串（`test_odd_answers_do_not_raise`）、两条登记的取法
  （`test_a_resumed_agent_keeps_only_its_newest_round_and_stops_by_it`）；
  `test_an_already_stopped_one_counts_as_done_and_unregisters` 的 docstring 改成现在的口径。
- **T-2 已补**：`test_bg_shells_route.py` 断言每条带 `tid`、键集恰是 `{tid, t0, desc, cmd}`（基座的号不发前端）。
- **T-3 已补**：交接第 23 节补了前端时序一句。
- **新用例**：`test_zcode_subagents_wire.py::test_a_poke_makes_the_next_beat_ask_the_catalog`（在跑的 3 秒间隔内戳一下，
  下一拍就问、当拍落定；没有读模型的会话不建不抛）；`tests/js/flow-steer.test.mjs` 的 `stopWork` 用例桩上
  `_hgRegSync`，断言成了拉、已经停了也拉、失败不拉。

定点：`tests/test_steer.py`、`test_bg_shells_route.py`、`test_zcode_subagents_wire.py` 全绿；读 `sessions.js` 的十一份
node 测试 248 过。真机端到端停止仍留给用户验收。
