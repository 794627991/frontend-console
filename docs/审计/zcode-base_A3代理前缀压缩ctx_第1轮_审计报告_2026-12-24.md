# 对抗审计报告（第 1 轮）：A-3 重试代理接入 / 模型名还原 / 压缩实跑 / `/ctx` 重启读数 / 历史侧栏 + A-1 三项路由修复

- **git 版本**：`00e3733b`（v4.1.0-a802 ZCode 换基座第二阶段收口）；分支 `zcode-base`
- **审计日期**：2026-12-24
- **行号基准**：**工作区，相对 `00e3733b`**（A-3 改动未提交；`session.py` / `routes.py` / `zcode_translate.py` 等文件里同时有 A-2 的改动块）。并行会话审计期间仍在改文件，本报告取了三次指纹：
  - 04:34:34 首次取指纹；04:59:11 复核时 `session.py`、`routes.py`、`zcode_launch_cfg.py`、`subagent_watch.py` 已被并行块改过；05:03:45 收笔再取，`routes.py` 又变了一次（A-3 的锚点行没漂）。
  - **本报告 `session.py` 行号取 04:59 那一份（md5 `62f1c719`，4295 行），`routes.py` 行号取 05:03 那一份（md5 `0fa71f7e`，2850 行）**；其余被引文件三次一致：`zcode_translate.py` `b0c9ad32`、`zcode_store.py` `0962d558`、`zcode_subagents.py` `0b161d64`、`v4feed.py` `2c90e822`、`net/proxy.py` `523f33b4`、`net/proxy_core.py` `a94801d5`、`base.js` `1fba8a61`、`v4paint.js` `b138d76e`、`chatctl.js` `b9412170`、`flow/convhost.js` `d2739976`、`flow/bits.jsx` `4b3e3bf2`、`flow/items.jsx` `17d4f028`、`flow/subflow.jsx` `7ccb6f20`、`composer/model.js` `3390cfec`。两份还在动的文件请按函数名定位。
  - 两次指纹之间 A-3 的块逐块重读过：只有三处有变，都不是 A-3 收笔时写的——`_zcode_plan` 的序列化换成等价的 `_stable_json`、`_zcode_switch_live` 记指纹那几行、`start()` 里的 `scope = None`（见 P3-2 第三条与「已核查无问题」末行）。
- **审计方法**：只读审码。逐块读 A-3 的全部 diff（后端 4 个文件、前端 9 个物理文件、新增测试文件与抽读的用例改动）；把实现押注的基座事实逐条对照 `vendor/zcode` 源码（压缩时间线持久化、协议映射、重试策略、`setModel`）；走调用链到 `net/proxy` / `proxy_core`、`v4feed` / `v4rebuild`、`lifecycle`、前端 `_HG.model` 的全部读写点。**未运行任何测试、未起浏览器、未跑真机、未联网。**
- **基准**：`docs/规范/审计规范.md`。分级只看产品源码；测试与文档里的问题不计 P0 / P1。

## 结论

**P0 × 0，P1 × 1，P2 × 1，P3 × 6。FAIL**（有 1 条 P1：旧会话回放把带供应方标识的模型名写进前端 `_HG.model`，新建会话原样发给后端被拒）。

重试代理这一块做得扎实：入口与令牌只落到会话自己的 provider 配置，界面、接口、帧、档案、日志都没有；走哪条路进了启动指纹，代理起停在下一条消息前自愈；逐请求路由、`Accept-Encoding: identity`、关基座重试三条约束都没破。A-1 的三项路由修复修法正确、用例是行为断言。

问题集中在两处接缝：**模型名还原只做了「显示」，没做「状态」**——`_HG.model` 仍可能带着供应方标识，新建会话时它被当模型名发出去（P1-1，基线即有、A-3 的「六处使用点」漏了这一处）；**压缩没成时翻译层认了、投影与前端不认**（P2-1，实施报告 L1 已如实披露）。

另有 3 条存疑未计数（其中 1 条请 A-2 顺带验）、5 项需用户 / 协调者裁定。

## 发现明细

### P1-1【推演】旧会话回放把带供应方标识的模型名写进前端 `_HG.model`，新建会话原样发给 `/connect` 被拒

- **位置**：`web/js/harness/v4paint.js:108`（`paintSessionState`）；`web/js/harness/flow/convhost.js:164-168`（`onFrame` 快照分支）；`web/js/harness/chatctl.js:37-46`（`_hgConnForModel`）、`:58-67`（`_hgSessionNew`）；后端 `src/harness/routes.py:33-62`（`harness_connect`）、`:85-119`（`_pick_model`）；上游 `src/harness/v4feed.py:1194-1196`、`src/harness/v4rebuild.py:152-153`
- **证据**（触发条件链，每步均已读到行）：
  1. A-3 之前落盘的事件日志里，状态帧 `message.model` 是 `fc-<标签>/<模型名>`（基线 `git show HEAD:src/harness/zcode_translate.py` 的 `_set_model` 用 `model_ref`，原样出帧）。A-3 只改了此后新出的帧（`zcode_translate.py:658`），旧帧没有也不会被改写。
  2. 打开这种会话：`rebuild_main` 把日志尾段重放进投影（`v4rebuild.py:152-153`），`system` 帧经 `v4feed.py:1194-1196` 落成 `state.model`，值带供应方标识。
  3. 前端收到快照：`convhost.js:166-168` → `paintSessionState(o.store, state, true, …)` → `v4paint.js:108` `if (patch.model) _HG.model = patch.model`，原样写入。A-3 的还原只在显示处（`composer/model.js:38` 的 `modelText`、`base.js:342-377`）；`_HG.model` 本身没有还原。
  4. 点「新建会话」：`sessions.js:89` 新建时保留芯片的模型与方案（用户要求的行为）；`chatctl.js:62` `_hgConnForModel(_HG.model)` 按整串相等找方案，找不到 → `conn: ''`；`:64` 把 `model: _HG.model` 原样 POST `/api/harness/connect`。
  5. 后端 `harness_connect` → `_pick_model`（`routes.py:59`）→ `catalog_entry` 用 `same_model` 整名比（`model_table.py:258-266`），带标识的名字不在任何方案里 → `routes.py:102` 或 `:119` 报错。
- **后果**：红横幅「模型「fc-xxxxxxxxxx/glm-5.3-flash」不在方案「…」里」或「没有模型「fc-…/glm-5.3-flash」——先到设置 → API 配置里把它加进某个方案」，会话没建成；而芯片上显示的是正常的 `glm-5.3-flash`，用户看不出是哪来的。**触发面**：升级到含 A-3 的版本之后，打开一条此前没在新版下发过消息的基座会话（启动时默认进上次那条会话，就是这个动作），再点新建。在旧会话里发一条消息、或在模型菜单里重选一次即可恢复。同根的小面：`/status` 系统卡的「模型」行（`chatctl.js:470`，直接写 `_HG.model`）、容量环按名取记忆分母失配（`fx.js:232`，等 `/ctx` 才校正）、「先压缩再切」回退横幅里的旧名（`chatctl.js:245`、`:262`）。`base.js:336` 的注释写的是「显示模型名的地方都从这里取」，`/status` 卡那一行没有。
- **归属**：基线即有且当时更重（实时帧也带标识，所有基座会话都会中），不算 A-3 回归；但 A-3 的任务是「前缀显示还原」并声称「后端出口只此一处、前端规则只此一处、使用点六处」，这一处状态消费是漏网的。
- **修法**：在写入口还原一次——`v4paint.js:108` 改成 `_HG.model = _hgModelName(patch.model)`（该文件已从 `base.js` 引 `_HG`），`/status`、`fx.js`、回退横幅一并带上；`chatctl.js:470` 同样过 `_hgModelName`。补一条前端用例：快照 `state.model` 带标识 → `_HG.model` 是裸名。验证建议：真界面上打开一条旧基座会话后点新建（AI 浏览器）。

### P2-1【推演】压缩没成时投影照落「上下文已压缩」分割线、前端照报「压缩完成」，并接力「先压缩再切」

- **位置**：`src/harness/v4feed.py:1095-1099`（`_compact_status_deltas`）、`:1190`（调用处只传 `status`）；`web/js/harness/flow/convhost.js:260-275`（`compactPaint`）。对照：`src/harness/zcode_translate.py:718-722`（收尾帧已带 `compact:"failed"`）、`src/harness/session.py:3104-3105`（会话这头认了）
- **证据**（触发条件链）：
  1. 压缩开始：翻译层出 `compacting`（`zcode_translate.py:685-690`）→ 投影置 `compacting`（`v4feed.py:1084-1094`）→ 前端 `_HG.compacting = true`（`convhost.js:253-259`）。
  2. 压缩失败或被打断：翻译层出 `requesting`，帧上带 `compact:"failed"`（`zcode_translate.py:694-697`）。
  3. `v4feed.py:1190` 只把 `data.get("status")` 传进 `_compact_status_deltas` → `:1095-1099` 清状态并落一行 `COMPACT_MARK_TEXT`（「上下文已压缩（/compact 摘要已并入模型记忆）」，`transcript.py:36`）。
  4. 前端收到的状态补丁只有 `compacting: False` → `convhost.js:260-264` 弹「上下文压缩完成 · 用时 N」；`:267-275` 把 `_HG.onIdle` 排下去——那是「先压缩再切」留下的 `applyModel` 重试（`chatctl.js:251-255`）。
- **后果**：用户在压缩途中点停止、或上游出错时，会话流里依次出现「上下文已压缩（/compact 摘要已并入模型记忆）」分割线 → 横幅「上下文压缩完成」→ 系统行「上下文压缩没有完成：…」→「已停止」。从事件日志重放时分割线还会回来（读会话库合成的那段没有，`zcode_store.py:512-513`），同一段历史两种画法。读数本身是对的（会话这头已还原，`session.py:3129-3143`）。「先压缩再切」会多走一趟注定失败的切换：后端再回 409 → 「压缩后仍放不进」横幅（`chatctl.js:235-240`），不会循环。
- **定级说明**：只有失败路径才走到，紧跟着有如实的一句，读数与读库回放都对，按「正常用没问题、特定时序下会坏」记 P2；要不要按用户可见错误升 P1 请裁定（U-2）。
- **修法**：`v4feed.py:1190` 把 `data.get("compact")` 传进 `_compact_status_deltas`，`failed` 时只发 `{"compacting": False, "compactFailed": True}`、不落线；前端 `convhost.js:260` 见 `compactFailed` 不弹「完成」、不接力 `onIdle`。`v4feed.py` 不在 A-3 所有权内，需协调者分派。

### P3-1【已证实】翻译层判压缩只看 `display == "separator"`，不看 `timelineType`

- **位置**：`src/harness/zcode_translate.py:634-637`（`_is_compact`，基线代码，A-3 重写了 `_on_compact` 但没动它）。读源那一侧是对的：`src/harness/zcode_store.py:509-513`
- **证据**：基座给别的时间线也用同一个 display——目标校验 `events.ts:481-486`、回退检查点 `workspace-checkpoints.ts:294`、会话分叉 `session-fork.ts:253`、换模型 `timeline-persistence.ts:61-66`（路径前缀 `vendor/zcode/apps/zcode-cli/packages/core/src/runtime/` 与其下 `methods/`）。这类事件经 `session.updated` 进 `_on_updated`（`session-mapper.ts:1557` 的默认分支），`_is_compact` 为真 → `_on_compact`，`status` 是 `completed` 或 `started` → 走 `:685-707` → 出「压缩中 → 请求中」一对状态帧 → 分割线与读数清零。
- **当前可达性**：主会话 `session/setModel` 不登记换模型时间线（`bootstrap/src/app/session-facade.ts:657-705` 只调 `markContextCompositionChanged`；打包产物 `cli/dist/zcode.cjs` 里 `recordPendingModelChange` 只有子会话那一处调用），回滚尚未接线，本工程没有设目标的入口——眼下走不到。
- **后果**：眼下无。等回滚 / 目标类功能接上，每触发一次多一条假「已压缩」并清一次读数。
- **修法**：`_is_compact` 加一条 `p.get("timelineType") in (None, "context_compaction")`；补一条「别的 `separator` 时间线不出压缩帧」的用例。

### P3-2【已证实】同一组改动里三处声明与实现对不上（均无行为影响）

- **位置与证据**：
  1. `session.py:639-645`（`_zcode_plan` docstring）「只算不落盘」：它经 `_zcode_route` 调 `route_entry`，后者自带 ensure——没起会拉起代理（`net/proxy.py:1210` → `:1173-1191`），首次还会把入口令牌写进 `proxy_state.json`（`:1163-1166`）。`_reload_before_send`（`session.py:1999-2036`）每条消息前都走到这，读者容易当成纯计算。
  2. `session.py:658-662`（`_zcode_prepare` docstring）「plan 算不出来是 None（照直连备，指纹也记不下）」：`_zcode_boot`（`:817-823`）在 `plan is None` 时现算一份并记下 `_env_fp`（`:835`）——指纹记下了，而且可能与刚写出的直连配置不是同一次决定。
  3. `session.py:1173-1175` 的注释「配置文件里写的入口 / 直连与记下的指纹出自同一次取路」：并行块已把 `:1187-1191` 改成按启动时那份方案重算 `_zcode_plan`，与 `:1176` 那次 `_zcode_prepare` 是两次取路。
- **后果**：眼下无行为影响；第 2 条那条异常路径里配置与指纹可能各说各话，但 `_zcode_plan` 自身已兜住取路异常，实际走不到。
- **修法**：三处注释照实改。

### P3-3【已证实】压缩失败的 `error` 分支按基座源码走不到；真实文案是 `api_error` 这类记号

- **位置**：`src/harness/zcode_translate.py:709-716`（`_compact_failed_note`）；`tests/test_zcode_translate.py:3102-3106`（`failed()` 夹具）
- **证据**：基座失败时写的是 `reason: compactFailureReasonFromError(error)`（`compact-persistence.ts:174-181`），协议映射出的时间线载荷没有 `error` 字段（`bootstrap/src/zcode-protocol/message-mapper.ts:163-200`）；`compactFailureReasonFromError` 对核心错误返回 `error.type`（`core/src/runtime/helpers/compact.ts:68-73`），即 `api_error` / `prompt_too_long` / `no_summary` 这类记号（`contracts/src/compact/index.ts:79-88`）。夹具喂的是 `{"error": {"message": "摘要请求超时"}}`。
- **后果**：真机压缩失败时用户看到「上下文压缩没有完成：api_error」——说得通但生硬；用例里那句「摘要请求超时」在真机上不会出现。
- **修法**：删掉 `error` 分支；`reason` 命中基座那几个记号时换成人话（`api_error` → 「摘要请求失败」）；夹具改成 `reason`。实施报告 L4 录到真实事件后顺手核一遍。

### P3-4【已证实】`/subagent_tail` 只读基础物化文件，换代后的 `.N.jsonl` 读不到

- **位置**：`src/harness/routes.py:1558-1564`；`src/harness/zcode_subagents.py:842-855`（`_rotate`）
- **证据**：`materialized_path` 只给 `agent-<号>.jsonl`；库里行与文件已有前缀对不上时 `sync` 另起 `agent-<号>.2.jsonl`，旧文件不再动（`zcode_subagents.py:875-880`）。
- **后果**：换过代的子代理，主窗那一行实时摘要停在换代前的内容；窗格与回放走投影、按 uuid 去重，不受影响。A-1 已把行计算挪进锁里，换代只在子会话消息被删过时发生。
- **修法**：候选里把同号的最大一代文件一并带上，或由 `zcode_subagents` 给一个「当前这一代文件」的查询。

### P3-5【已证实】换模型分割线的悬浮全文仍带供应方标识

- **位置**：`web/js/harness/flow/bits.jsx:68-75`
- **证据**：行文字两头还原了（`:69`），`title={clipChars(raw, 8000)}`（`:75`）还是原文；注释写明「悬浮里的全文照原样」。新帧两头都是裸名，只有历史行带标识。
- **后果**：旧会话里鼠标悬停「已切换模型」那一条，看到 `fc-…/glm-5.3-flash → fc-…/glm-5.4`。
- **修法**：`model_switched` 行的 `title` 同样过 `_hgModelArrow`。

### P3-6【已证实】侧栏行的容量读数不读会话库：后端重启后没点开的会话 `ctxUsed` 恒 0

- **位置**：`src/harness/routes.py:1142-1143`、`:1248-1250`（`harness_sessions`）；对照 `src/harness/session.py:4116-4159`（`/ctx` 读库）、`src/harness/lifecycle.py:44-48`（对象重建时才垫）
- **证据**：列表的读数只取内存对象的 `ctx_used_live`；重启后 `_sessions` 是空的，列表每 10 秒一轮，没被 `/ctx` 或 `_get_or_create` 碰过的会话没有对象。
- **后果**：重启后会话卡的「窗口快满了」预警要等点开过那条会话才亮。与旧 Claude 会话同一取舍，实施报告 L3 已披露。规划 A 块第一条写的是「`/api/harness/sessions` 列表、标题、时间、容量读数」读库（`docs/计划_ZCode换基座_第二阶段规划_2026-12-23.md:17-19`）。
- **修法**：需用户裁定（U-1）。要读的话，基座会话的 `context_used` 是一条带索引的单行查询，可以只在没有活对象时读。

## 对实施报告的对账

| 实施报告的说法 | 对账 | 依据 |
|---|---|---|
| 重试代理已接：常态经代理，给不出入口就直连并在会话流里说一次，下一条消息前自动接回 | 成立 | `session.py:610-673`、`:711-748`；指纹含经路与入口（`:651-656`）；见「已核查无问题」1~10 |
| 入口地址与入口令牌只交给基座，界面与接口一律上游真实地址 | 成立（查到的面）；基座错误原文那一路存疑 | S-2 |
| 模型名还原：后端出口只此一处、前端规则只此一处、使用点六处 | **部分成立**：显示面成立；`_HG.model` 这个状态的消费方漏了一处 | P1-1 |
| 压缩四种情形已修通翻译、回放、读数；遗留 L1 投影仍落分割线 | 成立；L1 定 P2 | P2-1 |
| `failed` 分支按形状推演实现 | 形状与基座源码不符（走了 `error`，基座写 `reason`） | P3-3 |
| `/ctx` 重启后首条消息前读库：基线已对，只补用例 | 成立 | 「已核查无问题」13 |
| 侧栏：回放 / 用量 / 子代理数据读库，列表行读档案，没有改源码 | 属实；与规划字面有差，需拍板 | P3-6、U-1 |
| A-1 的 P2-1 / P2-9 / P2-8 已修 | 三条均已修，修法正确 | 下表 |
| `/v4/stream` 主题校验放宽连字符，拼不得路径的照旧拒 | 成立，没有扩大面 | 「已核查无问题」16 |
| 快照刷新带进了并行块的变化 | 属实；4.8 说 `function_length_baseline.json`「只此一处」与实际 diff 不符（共 4 处，另 3 处是并行块的） | U-3 |
| 670 / 280 / 77 / 162 passed、23 个变异 | 未运行，无法复核 | 抽读的用例均为行为断言，见「自验基线」 |
| `test_role_smoke.py` 2 条红是 worktree 环境红 | 未运行，未复核 | — |

### 对 A-1 第 1 轮审计三项的复审对账

| A-1 的条目 | 对账 | 依据 |
|---|---|---|
| P2-1 子窗格冷开首帧空白约 5 秒 | **已修** | `routes.py:837-893`（`_v4_sub_feed_for_stream`：没有真转写时先对账再取投影）、`:986`（`_gen` 首行用生成器原子重取的那个实例）；`tests/test_zcode_subagent_routes.py:142-183` 在冷现场断言首帧行与 `state.final`。有真转写的旧会话顺序不变（同文件 `:200-229`） |
| P2-9 `/subagent_tail` 对基座会话恒 `found:false` | **已修** | `routes.py:1553-1564`；同文件 `:239-265` 断言首读、无新增、续读三段。留下 P3-4 |
| P2-8 物化记录表只增不减 | **已修** | `routes.py:1660-1666`（`_delete_one` 里 `forget(sid)`）；同文件 `:304-319` |

## 已核查无问题

| 项 | 结论 | 手段在该场景会报吗 |
|---|---|---|
| 1 入口与令牌只落到会话自己的 provider 配置 | `prepare_session` 经代理时 `apiKey` 是入口令牌、配置里没有上游密钥（`zcode_launch_cfg.py:322-366`）；交回的 `prepared` 只有环境、路径、模型、指纹（`:1653-1663`），环境里没有令牌；指纹是摘要 | `tests/test_base_url_shown.py` 新用例把 `prepare_session` 的返回整份序列化后断言不含入口与令牌 |
| 2 界面与接口的 `base_url` 仍是上游 | `_zcode_route` 不碰方案表与 `settings.json`；代理状态、设置页、方案列表三处照旧 | 同一用例逐处断言，并比对了调用前后的两份文件原文 |
| 3 基座请求通知里的 `baseURL` 不进会话流 | `_on_updated`（`zcode_translate.py:617-632`）只挑认得的键；`_MAIN` 表（`:785-794`）没有透传项 | `test_a_request_event_carries_the_entry_address_but_nothing_forwards_it` 两支参数化，断言事件日志与档案里都没有入口 |
| 4 日志不带令牌 | `session.py:632`、`:667`、`:763` 三处新日志只带会话号与固定文案；`route_entry` 这条路上的异常文案不含令牌（`net/proxy.py:1144-1191`） | 读码；另查了 `zcode_launch_cfg.py` 全部日志语句与自检文案（只写字段名，不写值） |
| 5 逐请求路由、不重指上游、不重启代理 | `_zcode_route` 只调 `route_entry`（`net/proxy.py:1194-1218`），标签取 `profile_tag`；没有调 `set_mode`、re-point、`stop` | 读码；`test_base_url_shown.py` 新用例断言解析回调登记上 |
| 6 `Accept-Encoding: identity` | 代理转发时统一改写（`net/proxy_core.py:842-852`），与基座发什么头无关；两种鉴权头里的入口令牌都被换掉（`:855-860`） | 读码；基座经代理的请求形状由实施报告 I7 实测（未复核） |
| 7 `ZCODE_MODEL_RETRY_MAX_RETRIES=0` 只在经代理时下发 | `zcode_launch_cfg.py:1651`；基座 `0` → `maxAttempts = 1`（`adapters/src/model/retry-policy.ts:18`、`:76-80`） | 读码 |
| 8 能力表查表点 | `_capability.lookup("net", "proxy")` 字面量在 `claude-proxy` 的 `provides` 里（`src/net/plugin.py`），该插件与 harness 同在 worker | 读码 |
| 9 指纹 | 经路、入口地址、令牌任一变化指纹即变；`why` 不进指纹，直连原因文字抖动不会引发重启（`session.py:651-656`） | `tests/test_zcode_translate.py:2942-2957` 逐一换标签、换令牌、换回去 |
| 10 直连回退提示 | 只在「上一次不是直连」时说一次，锁外说（`session.py:744-747`；`:1933`、`:2042`、`revive_if_dead` 末尾）；攒下的提示按文去重 | `tests/test_zcode_translate.py:2960-2996`，其中一条断言说提示时启动锁是空着的 |
| 11 `bare_model` 与后端出口 | 锚定开头的 `fc-<1~64 个标签字符>/`，与标签正则（`model_table.py:63`）同一字母表；模型名里别的斜杠不碰（`fc-a/x/y` → `x/y`），`fc-/x`、`FC-abc/x`、超长标签原样。`model_ref(` 全仓只剩 `_set_model`、`_SubTranslator.feed`、`sel_ref` 三处消费，其余比对走 `sel_ref`；读库回放的行本来就只带 `modelId`（`zcode_store.py:500`、`:549`），`/ctx` 的 `model` 也是裸名（`:168-171`） | `tests/js/model-menu.test.mjs` 正反各一组；`test_small_helpers` 的 `bare_model` |
| 12 前端六处使用点 | 一处规则（`base.js:342-377`），五个文件引用：`composer/model.js:38`、`:114-126`，`flow/items.jsx:161`，`flow/subflow.jsx:36`，`flow/bits.jsx:69`，`flow/convhost.js:302`；转译产物与源一致。`base.js` 只依赖 `core/icons.js` 与 `core/store.js`，flow 层引它不成环（`cards`、`ledger`、`toolmeta`、`work` 原本就引） | `tests/js/model-menu.test.mjs` 的对照用例在内存里改坏那一段、断言必红 |
| 13 `/ctx` 重启后读数 | 结论站得住：`_session_ctx_used`（`session.py:4116-4159`）对基座会话走 `_store_ctx_scan` → `zcode_store.context_used`（`zcode_store.py:407-434`，只认 `query_source = 'main_turn'` 且 `started_at >= 重置时刻`）；`lifecycle.py:44-48` 重建对象时带上重置时刻并垫读数 | `tests/test_zcode_session.py:500-553` 从路由打进去，断言 `usedSource`，带「没发过消息」的对照 |
| 14 压缩四种形状的翻译与读数 | `_on_compact`（`zcode_translate.py:669-707`）对照基座六个时间线状态（`contracts/src/compact/index.ts:60-67`）逐一走过：`skipped` 一帧不出；`started` / `retrying` 开；`failed` / `interrupted` 收尾带标记；`completed` 只落一条；同一 `operationId` 的乱序尾巴不重复说。会话这头压缩开始先存后清、没成原样还回并落盘（`session.py:3097-3143`）；读源回放只认 `completed`。`/compact` 的 `model-only` 不再回显系统行、来源记用户（`zcode_translate.py:460-481`） | `tests/test_zcode_translate.py:3114-3223` 按实跑序列喂事件，断言状态帧、系统行、读数、档案 |
| 15 A-1 三项的修法 | 见复审对账；两道防线互为冗余的说明与变异结论自洽 | 新用例在冷现场断言首帧 |
| 16 `/v4/stream` 主题校验放宽 | 正则只多了 `.` 与 `-`；代理号在拼路径处都带 `agent-` 前缀、无分隔符（`routes.py:866-873` 的兜底 glob、转写候选），物化路径另有 `_looks_id`（`subagent_projection.py:51`、`:86-87`）与会话号闸；`/subagent_tail` 自带 `^[0-9a-zA-Z_-]{8,64}$`（`routes.py:1534`） | `tests/test_zcode_subagent_routes.py:165-168`：先断言旧正则确实拒这种号，再断言新正则放行且 6 个坏样本照旧 400 |
| 17 越所有权的两处 | `zcode_store._timeline_row` 的改法与压缩回放同源，读源一侧只认 `completed`，与翻译层口径一致；`fake_zcode.py` 的 `route_entry` 替身避免了测试真起 37349。排查了全部涉及基座且带 `start` 类调用的用例文件：起 `HarnessSession` 的三份都装了替身，其余的 `start()` 是线程或测试服务 | 只读脚本列清单（不导入工程） |
| 18 并行改动没有动到 A-3 的块 | 见报告头「行号基准」末条 | 两次指纹之间逐块重读 |

## 未覆盖范围

- **没有运行任何测试、变异、守卫**，没有起浏览器，没有跑真基座。实施报告的 670 / 280 / 77 / 162 与 23 个变异、真机 7 步都没有复核，也不采信。用例只抽读了 `tests/test_zcode_subagent_routes.py` 全文、`tests/test_zcode_translate.py:2860-3223`、`tests/test_zcode_session.py:455-553`、`tests/test_base_url_shown.py` 与 `tests/test_zcode_store.py` 的新增段、`tests/js/model-menu.test.mjs` 的新增段；其余新增用例只看了名字。
- **真机日志**（`D:\AI_PROJECT\test\zcode-a3-probe\logs\`）没有逐条对；沙箱里的工程副本与状态目录已被实施方删除。
- **界面层**（实施报告 L7 自己也记了没在真实界面实测）：前端只读了改动到的五个文件与 `_HG.model` 的全部读写点；`pop/*`、`capsule/*`、`teampane/*`、`subpane/*` 没有逐行读。
- **A-2 的改动块**没有审：`zcode_launch_cfg.py` 的子代理状态那 265 行、`session.py` 的 `switch_model` 一族、`routes.py` 后半的子代理模型段。审到的只是它们与 A-3 块的接缝。
- **`v4feed.py`** 只读了压缩状态那一段；**`net/proxy_core.py`** 只读了路由解析与转发头那一段，重试与用量统计对基座请求形状的解析没有验证。
- **基座源码**只读了压缩持久化、时间线、重试策略、`setModel`、注册表刷新的调用链相关段；`registryService.refresh` 是否把 provider 的地址与凭据一起重读并作用到在跑的会话，没有读到实现（S-1）。`runner.ts` 等未读。
- **性能**：`/subagent_tail` 在子会话还没出行时每 2 秒读一次库，未压测。

## 残余风险 / 需用户裁定

**存疑（不进统计）**

- **S-1 当场换模型遇上代理起停，进程不重启**（`session.py:1167-1191`；用例 `tests/test_zcode_translate.py:2999-3016` 把「不重启」钉住了）：代理停了之后做的当场换模型，只重写配置文件加 `provider/refreshRegistry`，指纹按新路记。成立的前提是基座刷新注册表时连 provider 的 `baseUrl` / `apiKey` 一起重读并作用到已在跑的会话；A-2 的真机 S4 只证了模型表热加载（`impl_A2_model_switch.md:82`），没证这一条。不成立时：代理停了之后当场换过模型的会话会一直打已失效的入口（基座自己不重试），而下一条消息前指纹对得上、不再重启。**验证**：真基座下经代理起会话 → 停代理 → 当场换模型 → 发一条，看请求落到哪。不成立的话，`_zcode_switch_live` 里比一下新旧经路，变了就走重启那一条。
- **S-2 基座错误原文可能带本机入口地址**：请求失败时 `turn.failed` 的 `message` 会原样进会话流，连接被拒一类的文案可能带 `http://127.0.0.1:37349/r/<标签>`。入口地址不是密钥，但与「入口不上界面」的口径有出入；旧 CLI 路径同样如此。未实测。
- **S-3（提给 A-2）当场换模型可能出两条「已切换模型」**：路由发一条「方案-模型」，翻译层在下一条带 `modelSelection` 的更新上还会出一条「旧 → 新」（`zcode_translate.py:620-621`、`:666-667`）。重启换模型的旧路径没有这一条（新翻译器还没有旧模型名）。请 A-2 实测时看一眼。

**需用户裁定**

1. **U-1 侧栏数据源的口径**：规划 A 块第一条写的是列表、标题、时间、容量读数都读库，实现是回放 / 用量 / 子代理数据读库，列表行读档案。三个点请拍板：① 标题用档案里的用户首句（本工程「会话标题 = 首句」的既有约定）还是基座生成的那份；② 基座每个新会话为生成标题多发一次模型请求，而工具不用它（A-2 报告 `:96-97`、A-3 的 L6）——要不要关掉；③ 列表行的容量读数在重启后读不读库（P3-6）。
2. **U-2 P2-1 的定级与归属**：按「失败路径 + 紧跟如实一句 + 读数正确」记了 P2；若按「用户能看见错误结果」的字面，可以升 P1。`v4feed.py` 与 `flow/convhost.js` 的 `compactPaint` 不在 A-3 所有权内，谁来修需协调者分派。
3. **U-3 共享快照与基线文件的提交次序**：`tests/function_length_baseline.json` 本轮 diff 共 4 处，A-3 的只有 `harness_v4_stream` 266 → 222，另 3 处是并行块的（`subagent_projection.project` 条目删除、`test_ai_browser.py` 267 → 264、`main.js` 702 → 698）；`tests/js/dep-graph.json`、`dep-graph-baseline.json` 同样混有 A-2 的 `applyThink` 与 `core/shell.js`、`core/util.js`、`harness/panel.js`、`net/web-panel.js`、`ask-md.js`、`managers.js`、`sidelist.js` 的扇出扇入变化。基线比源码更紧而对应源码不同批入库时，`test_function_length` 会红：这几份要在各块源码齐了之后统一重生成再提交，不随 A-3 单独提交。
4. **U-4 L8 契约**：`zcode_subagents._model_of` 仍出「供应方/模型名」。前端的规则接住了显示（P3-5 的悬浮除外），但它该出模型名本身，属 A-1 所有权。
5. **U-5 分档与终审口径**：A-3 自报约 469 行、10 个逻辑文件，按「更小改动」是对抗 1 轮；本轮出了 1 条 P1，修完在终审再对抗 1 轮，只验 P1-1（及顺带的 P2-1）是否修好。

**残余**：实施报告的 L2（同一回合两条 `turn_complete`，基线即有）、L4（自动压缩真实完成、`failed` 两种原始事件没录到）、L5（换方案且模型同名时不出换模型分割线）、L7（界面层没在真实界面实测）如实成立；L4 建议在终审的真机一步里顺带录到。

## 自验基线

- **运行过的**：只读手段——Read / Grep / `git diff` / `git show` / `md5sum` / `wc`，另有一段只读的 `python -I` 脚本扫 `tests/` 目录列出哪些用例文件会起会话（不导入工程、不落盘）。
- **未运行**：`tests/test_zcode_translate.py`、`tests/test_zcode_session.py`、`tests/test_zcode_store.py`、`tests/test_session_launch.py`、`tests/test_zcode_launch_cfg.py`、`tests/test_base_url_shown.py`、`tests/test_zcode_subagent_routes.py`、变异自检、前端单测与转译核对，以及审计规范 §11 点名的全部守卫。实施报告的计数**未采信、未复跑**。

## 好活点名

下一轮不必重复怀疑这些面：

- **重试代理没有另写一套判活**：借现成的 `route_entry`（自带 ensure、用户手动停过不替他拉起），走哪条路进启动指纹，代理起停在下一条消息前自愈；直连原因只在切换那一下说一次、在启动锁外说，用例连「说提示时锁是空着的」都钉了。
- **取路与备配置出自同一次决定**（`_zcode_prepare`），起进程与当场换模型共用，不会一个说经代理、文件里是直连。
- **压缩是实跑出来的**：四种形状照真基座录到的事件修，`skipped` 这条不实跑不会发现；读数还原连档案一起落。
- **P2-1 的两道防线**互为冗余并用变异证实，新用例在冷现场断言首帧、带反向对照。
- **遗留如实列**（L1~L8），越所有权的改动与快照混脏主动上报，没有把没做的说成做了；`/ctx` 与侧栏两项核下来没有改源码，也没有为了交差硬改。
