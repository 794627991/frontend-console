# 对抗审计报告：工作区（HEAD `92a83700`，v4.1.0-a795）——ZCode 换基座 · 核心层

- **git 版本**：`92a837004fc0d7c7e490567bd94d37ecc3bca076`（v4.1.0-a795 待办全量盘点与文档结案）
- **审计日期**：2026-12-23
- **行号基准**：工作区，相对 `92a83700`。被审文件在审计期间未被改动（最后修改时间均早于 04:00），指纹如下（sha256 前 12 位 / 行数）：
  `zcode_proto.py` 0149b921fd73 / 633；`zcode_conn.py` 901a848765f5 / 111；`zcode_launch_cfg.py` 68e07381bc15 / 944；
  `zcode_translate.py` 71c4bca68d83 / 797；`session.py` 9711e4ea022e / 3351；`routes.py` c654f9f22ba5 / 2831。
  `vendor/zcode/` 未入库，涉及 fork 的结论核对的是 worktree 里源码与 dist 的现状。
- **审计方法**：读码（四个新文件全文、`session.py` 相对 HEAD 的全部 diff 块与被它牵连的未改代码、调用方）；
  对照 fork 源码与协议 schema；用四份 `-p` 真实事件样例与 app-server 实跑帧日志喂翻译器逐帧对账；
  三类内存内小段核实（真函数 + 内存流 / 替身对象，挂「拦截一切写盘、起进程、联网」的审计钩子，未落任何文件）；
  用守卫自带的扫描函数核对函数长度。**未跑 pytest、未起基座进程、未联网、未改任何源码。**
- **范围**：`src/harness/zcode_proto.py`、`zcode_conn.py`、`zcode_launch_cfg.py`、`zcode_translate.py`（新）、
  `src/harness/session.py`（改，+894 / −587）、相关测试 `tests/test_zcode_proto.py`、`test_zcode_launch_cfg.py`、
  `test_zcode_translate.py`、`tests/helpers/fake_zcode.py`、`tests/conftest.py` 的改动。
  为核调用链顺带读了 `routes.py` 的改动（+7）、`lifecycle.py`、`v4feed.py` 的相关段、`lanzi/bot.py` 的两个读帧函数。

## 结论

**P0 = 0，P1 = 1，P2 = 5，P3 = 5。FAIL。**

主路径（建会话 → 发消息 → 流式 → 定稿 → 收口 → 中断不杀进程 → 续会话 → 删会话）的协议、翻译、用量口径与设计 §1–§3
逐条对得上，也经得起真实事件样例的对账；没有发现丢数据或泄密的路径。唯一的 P1 是一条被新架构放大的老写法：
会话对基座发来的**任何**通知都刷新「活跃时刻」，而基座空闲时每 60 秒必发一帧资源采样，于是「闲置 15 分钟回收」
对所有基座会话永远不成立，连带会话列表的活跃时间与排序、保活的 120 秒兜底一起失真。

## 发现明细

### P1-1【已证实】闲置回收对基座会话完全失效：空闲进程每分钟刷新一次活跃时刻，15 分钟阈值永远到不了

- **位置**：`src/harness/session.py:647`（`HarnessSession._on_zcode_event`）；连带 `src/harness/lifecycle.py:80-83`
  （`_idle_reap_sessions`）、`src/harness/session.py:2055-2060`（`_bg_monitor_ensure` 的集空放 hold）、
  `src/harness/routes.py:1446,1467`（`harness_sessions`）。
- **证据**：
  1. `_on_zcode_event` 第一件事就是对**任何方法**的通知写 `self.last_active = int(time.time() * 1000)`（session.py:647），
     在交给翻译器之前，不看 method。
  2. 基座进程只要活着就无条件每 60 秒往 stdout 发一帧 `{"method":"process/resourceSample", …}`：
     fork `bootstrap/src/zcode-protocol-entrypoint.ts:500` 在 `connection.start()` 之后立刻起采样器；
     `zcode-protocol/resource-sampler.ts:29-33` 的 `onSample` 直接 `send(...)`；
     `bootstrap/src/process-resource-sampler.ts:178-192` 是裸 `setInterval(sample, 60_000)`，没有「有会话或有活动才发」的门控；
     周期常量在 `packages/shared/src/processResourceTelemetry.ts:29`（`60_000`）。
     实跑样本 `D:\AI_PROJECT\test\zcode-stage0-appserver\runs\002331_subagent_desktop.jsonl:334`：进程空闲时第 61.967 秒收到这一帧
     （`rssKb:255664`，单个基座进程常驻约 250MB）。
  3. 回收判据只有这一条：`s.alive and not s.busy and not s.bg_busy() and (now - s.last_active) > _IDLE_KILL_S * 1000`
     （lifecycle.py:81-83；`_IDLE_KILL_S = 15 * 60`，`consts.py:14`），GC 每 60 秒一轮（lifecycle.py:102）。
     活跃时刻每 60 秒被刷新一次，这个差值最多在 0～60 秒之间，永远到不了 900 秒。
  4. 内存内复现（真函数、替身对象）：给 `_on_zcode_event` 分别喂 `process/resourceSample`、`v4/telemetry/event`、
     `startup/storageState`、`process/mcpTelemetry`，`last_active` 的年龄都从「16 分钟前」变成 0.0 秒。
- **后果**：
  1. 用过的每个会话，基座进程加它拉起的两个 MCP python 子进程永远不回收，直到用户删会话或退出工具。
     开过 20 个会话就是 60 个常驻进程、约 5GB 的 node 常驻内存。类说明写的「闲置被回收、切回自动复活」
     （session.py:119）对基座会话不成立。
  2. 会话列表把活对象的 `last_active` 取进条目（routes.py:1446）并按它从新到旧排序（routes.py:1467）；
     前端 `web/js/harness/main.js:754` 把它显示成相对时间（`base.js:198-207`，不到 60 秒显示「刚刚」），
     `composer/side-model.js:21-25` 用它给项目分组排序。结果是闲置会话一律显示「刚刚」，项目分组按采样节拍的相位来回跳，
     真正的最近活跃被淹没。
  3. 「集空但 hold 未放」的 120 秒兜底（session.py:2055-2060）读的也是 `last_active`，同样永远不触发；
     唤醒回合缺席的大回合会一直挂到强催。
  4. 旧行协议下进程一回合一退，闲置回收很少真用上；换成常驻基座后它是唯一能约束常驻进程数量的机制，这条写法把它整个抵消了。
- **修法**：`_on_zcode_event` 不再无条件刷新；只在翻译器真有输出（`_zcode_take` 里取到了东西）时刷新，或只认
  `session/event` 与带 `reason` 的 `state.updated` 这类归属本会话活动的通知，`process/*`、`startup/*`、`v4/telemetry/*`、
  `session/lifecycle/changed` 一律不刷。`_bg_monitor_ensure` 的集空计时改用不受采样影响的时刻（`_held` 置位时刻或最近一次
  result 的时刻）。补用例：给替身连发 `process/resourceSample`，断言 `last_active` 不变、`_idle_reap_sessions` 到点会回收
  （现有 `test_session_launch.py:263` 只测回收函数本身，没有喂过通知）。

### P2-1【已证实】发送路径声明的「回合来源」没有接到开回合上：`_pending_origin` 只写不读

- **位置**：`src/harness/session.py:1224-1229`（`send_message`）、`712-721`（`_zcode_turn_begin`）。
- **证据**：注释写「回合起跑事件可能抢在发送的应答之前到：先把这一回合的来源记下，那一刻开回合用的是它，而不是按事件猜的」。
  `_pending_origin` 在 session.py 出现 6 处（162、518、718、836、1227、1238），全是赋值，读取 0 处；三份测试里 0 处。
  `_zcode_turn_begin` 把它清成 None 之后，用的是事件给出的 `origin`（718-721 → `_adopt_turn(origin)`，2685-2692）。
- **后果**：若 `turn.started` 抢在 `session/send` 应答之前被派发，团队通知叫醒的回合、超窗续接的回合会按事件判成
  `userInput` 开回合，1252 行声明的 `team_notice` / `renew` 因回合号已占位而作废，回合头没有来源标识——用户拍板的
  「独立回合，带来源头」在这一时序下不成立。16 份实跑帧日志里应答全部先于 `turn.started`（早 50～100 毫秒），
  目前没有观察到；属产品源码里的声明与实现不符，外加一个潜在时序缺口。
- **修法**：`_zcode_turn_begin` 里取 `self._pending_origin or origin`（事件来源为 `userInput` 而有声明值时以声明值为准），
  并补一条「先推 `turn.started`、再让 `session/send` 返回」的用例；或者删掉这个变量与那句注释，如实写「来源取自事件」。

### P2-2【已证实】首次启动失败的会话目录没人清：明文密钥、凭据复制件和指向用户 `.ssh` 的联接永久留在数据目录

- **位置**：`src/harness/session.py:475`（`start` 调 `prepare_session`）、`504-507`、`524-527`；
  `src/harness/zcode_launch_cfg.py:920-924`（建目录、写 provider 配置、并入技能配置、建用户配置入口）。
- **证据**：`prepare_session` 在拉进程之前就把 `data/zcode/sessions/<sid>/` 建齐——`provider_config.json`（明文密钥）、
  `.gitconfig` / `.npmrc` / `.git-credentials` 的复制件、指向用户真实 `.ssh` 的联接。此后 `client.start()` 抛错走 505-507，
  `_zcode_open` 抛错走 526，两条路都只抛、不删目录。新会话的 `start()` 失败时 `routes.py:75-80` 直接返回，
  会话没进 `_sessions`、没进 `_meta`；而唯一的删除点是 `routes._delete_one`（routes.py:1934-1935），它只处理有档案的会话。
  没有任何启动期清扫。
- **后果**：每次「建会话失败」（基座无响应、反向请求超时、续不上会话库等）都在 `data/zcode/sessions/` 下多留一个目录，
  里面有这一家的明文 API 密钥、用户 `.npmrc` / `.git-credentials` 里令牌的副本、一个指进用户真实 `.ssh` 的联接；
  界面上找不到它、也没人能删。数据目录本来就有同级别的明文密钥（方案表），所以不是新的暴露面，但这是凭据副本的无主累积。
- **修法**：`start()` 的两条失败分支在抛之前调 `remove_session_dir(self.sid)`——仅当这个 sid 此前没有基座会话号
  （`session_id` 为空且 `_meta` 里没有它）；或在 `_gc_loop` 起步处扫 `data/zcode/sessions/*`，把不在 `_meta` 里的目录经
  `remove_session_dir` 清掉（走它，不裸 rmtree）。

### P2-3【推演】回合被停止或出错收口时不撤销这一回合的原生提问，提问卡片最长挂 15 分钟

- **位置**：`src/harness/session.py:723-731`（`_zcode_turn_stopped`）、`733-741`（`_zcode_turn_failed`）、
  `1388-1402`（`_stop_async`）；`ask_cancel` 全文件唯一的调用点是 `kill_proc` 里的 834 行。
- **触发条件链**：(1) 模型经基座内置的 AskUserQuestion 发问 → `_zcode_user_input` 在处理器线程里 `ask_open` 并每秒
  `ask_poll` 等答（761-799，上限 `_ASK_WAIT_S` = 15 分钟）；(2) 用户点停止 → `session/stop` → 基座推
  `turn.completed{cancelled}` → `_zcode_turn_stopped` 收口，进程不死；(3) 这条路径不调 `ask_cancel`，`self.ask` 仍是未答状态，
  处理器线程继续空转轮询。
- **后果**：回合已经显示「已停止」，提问卡片还留在面板上，会话列表的 `ask_pending`（routes.py:1434,1454）照样报「待回答」；
  点它提交的答案发给一个已被基座取消的交互，没有任何效果；要等满 15 分钟、下一次被新提问替换、或下一次 `kill_proc` 才消失。
  旧的 MCP 提问路径下停止等于杀进程，`ask_cancel` 当场收卡，没有这个现象。
- **修法**：`_zcode_turn_stopped` / `_zcode_turn_failed` 收口时，若 `self.ask` 未答且 `req_id` 以 `zq-` 开头，调 `ask_cancel()`
  （处理器线程随即从轮询里退出并回绝）；补用例：提问在途时推取消终态，断言 `ask_snapshot()` 报无待答。

### P2-4【推演】保活（hold）期间点停止要干等 10 秒，然后仍然靠杀进程收口

- **位置**：`src/harness/session.py:1388-1402`（`_stop_async`）；`_STOP_WAIT_S = 10.0`（41 行）。
- **触发条件链**：(1) 后台子代理在飞、主回合已出 result → `_held = True`、`busy = True`、`_turn_id` 仍在（2418-2420）；
  (2) 此时前台没有活动回合，`interrupt()` 能过 busy 闸（1371-1373）；(3) `session/stop` 对空闲会话是空操作
  （06 §7.2：`activeAbortController` 为空即 no-op），不会有 cancelled 终态；(4) 等待循环因 `_turn_id` 不为 None 等满 10 秒；
  (5) 落到 `_interrupt_async` → `kill_proc`。
- **后果**：用户在「等后台子代理」的状态下点停止，界面先停 10 秒才收口，之后基座进程被收掉、后台子代理陪葬。
  停止能停，但比旧行为（立即杀）慢了 10 秒，设计 §1.1「中断不杀进程」在这一状态下落空。
- **修法**：`_stop_async` 先判 `self._held`：是 hold 就不等终态，直接走收进程的分支（或先逐个 `session/cancelBackgroundTask`）。

### P2-5【推演】消息还在交给基座的路上时点停止，这次停止被吞掉

- **位置**：`src/harness/session.py:1215-1219`（`busy` 先占位）、`1234`（锁外 `_zcode_send`）、`1252`（发成功后才 `_turn_start`）、
  `1388-1402`。
- **触发条件链**：(1) `send_message` 在 1218 置 `busy = True`，此刻 `_turn_id` 还是 None；(2) `_zcode_send` 在途
  （`session/send` 往返，或撞上 −32010 在重试，最长约 3 秒）；(3) 用户或队列的「立即发送」调 `interrupt()`，过 busy 闸；
  (4) `_stop_async` 发 `session/stop`（基座此时还没有活动回合，或取消了刚起跑的回合），随后因 `_turn_id is None` 直接
  `return`（1400-1401）；(5) 发送随后成功，`_turn_start` 开回合，模型照常回复。
- **后果**：点了停止、停止也返回成功，回复却来了。旧实现是直接杀进程，发送会失败，不会出现「停了还回」。
  窗口通常在百毫秒量级，重试时可到数秒。
- **修法**：`busy` 占位时记一个「在途发送」标志；`_stop_async` 发现 `_turn_id is None` 且在途时等发送返回
  （成功就再发一次 `session/stop`，失败即收），而不是直接返回。

### P3-1【已证实】关闭开始后到达的重发应答会在读线程里抛出未捕获异常，读线程提前收尾、后面的帧丢失

- **位置**：`src/harness/zcode_proto.py:497-500`（`_on_reverse` 的补发分支直接调 `_send`）、`415-416`（`_send` 在
  `_closed` / `_eof` 后抛 `ZcodeProtoError`）、`426-440`（`_read_loop` 的兜底 `except Exception`）。
- **证据**（内存内复现，真 `ZcodeClient` 类 + 内存流）：首发反向请求已答 → 置 `_closed = True` → 读到同一 `requestId`
  的新 id 重发帧，后面紧跟一条 `session/event`。对照组（未置 `_closed`）：重发被补发应答，`session/event` 送达 `on_event`。
  实验组：`on_event` 一条都没收到——`_send` 抛出的异常只在 `_read_loop` 的兜底里被记成「读输出流出错」，随后进 `finally`
  置 EOF，剩余 stdout 不再读。
- **后果**：`close()` 文档写的「把 stdout 里还排着的通知派发完再返回」在这个时序下不成立。生产上 `close()` 只在
  `_zcode_drop` 里、会话已摘掉之后调用，丢的帧本来也不进会话流，目前没有用户可见现象；但 `ZcodeClient` 是对外接口，
  单独使用时收尾帧会丢。
- **修法**：补发分支包一层 `try / except ZcodeProtoError`（记一行 warning）；或在 `_on_reverse` 入口判
  `self._closed or self._eof` 直接返回。

### P3-2【已证实】基座的启动错误被冠以「claude 启动失败」

- **位置**：`src/harness/routes.py:15,75-77`；`src/harness/claude_conn.py:131-139`。
- **证据**：`_humanize_claude_error` 只对 `ClaudeNotFoundError` 原样返回，其余一律 `"claude 启动失败：%s"`。
  `start()` 现在抛的是 `ZcodeNotFoundError`、`ZcodeProtoError`、`RuntimeError`（无方案、工作目录不存在）。
- **后果**：基座没装、没有方案时，用户看到「claude 启动失败：找不到 ZCode 基座程序……」——名字错、办法对。
- **修法**：`_humanize_claude_error` 里对 `RuntimeError`（`ZcodeNotFoundError` 是它的子类）原样返回。

### P3-3【已证实】`HarnessSession.__init__` 从 158 行涨到 168 行，与实施报告「没动它的长度」不符

- **位置**：`src/harness/session.py:125-292`；`impl_I2.md` §4。
- **证据**：`git show HEAD:src/harness/session.py` 里该函数 158 行，工作区 168 行（守卫口径：`session.py` 唯一超 150 行的函数）。
  新增的是 154-162 行四个属性及注释。守卫只拦 200 行的硬线，所以是绿的。
- **后果**：无行为变化。但它是工程纪律「改到哪个超线函数，就把要改的那一段搬出来」「超线的存量只许缩短」所指的弹性区存量；
  I2 对 `_reader_loop`（187 行）照此办理了，对 `__init__` 没有照办，报告的说法也不准确。
- **修法**：把 `__init__` 里「运行时状态」那一段抽成 `_init_runtime_state()`，`__init__` 只留一次调用。

### P3-4【已证实】翻译层三处边界取值不对（生产路径上均未观察到触发）

- **位置与证据**（均为内存内小段核实）：
  1. `zcode_translate.py:432-434,458`：两个控制轮交错时 `ctrl_turn` 被后一个覆盖，前一个控制轮的 `turn.completed`
     被当成普通回合，发出一帧 `result`（对照：单个控制轮不出帧）。会话层会拿它当一次收口。
  2. `zcode_translate.py:442,506-507`：没见到 `turn.started` 就有流式片段时 `turn_t0 = 0`，`ttft_stream_ms` 成了纪元毫秒
     （实测 1797956200001，正常路径 900）。
  3. `zcode_translate.py:251-279`：思考关闭、模型只给工具调用的一步，`model_complete` 的 `content` 为空、块表里只有工具，
     不出定稿帧，这一步的单次用量进不了 `ctx_used_live`（实测该步输出为空）。纯文本回复前有工具步时读数滞后一步。
- **后果**：1）凭空多一次 result 帧的记账；2）首字延迟显示成天文数字；3）上下文读数比真实值晚一步。
- **修法**：1）`ctrl_turn` 改成集合，终态命中集合里任一个即丢；2）`turn_t0` 为 0 时不写 `ttft_stream_ms`；
  3）没有文本块时也发一帧 `content: []` 只带 `usage` 的 assistant，或把用量记在工具帧上。

### P3-5【已证实】续会话后落实模型失败只记日志，会话可能在旧模型上继续跑

- **位置**：`src/harness/session.py:574-589`（`_zcode_align_model`）。
- **证据**：`session/setModel` / `session/setThoughtLevel` 抛错被 `except Exception` 吞掉，只 `log.warning`，`start()` 照常成功。
- **后果**：切模型后重启，若基座拒了 setModel，界面上会话标着新模型、实际还是旧模型在答，没有任何提示。
- **修法**：失败时发一条 `sysnote`（「模型未能切换到 X，仍在用 Y」）。

## 需用户裁定

1. **思考档位只剩开 / 关**：low / medium / high / max 都映射到 `enabled`（`zcode_launch_cfg.py:203-235`，模块说明已如实写）。
   界面的档位选择器对基座会话只有「关」有效。是接受，还是按 I1 冒烟 v3 的结果放开档位（需 DeepSeek 实测）。
2. **窗口上限**：AGENTS.md「模型窗口不超过 1000000」；基座路径取方案原值不钳（`zcode_launch_cfg.py:180-181`，
   glm-5.3-flash 为 1048576），设计 §1.4 写「无上限约束解除」。规则文字要不要改，或基座路径也钳。
3. **只手填 `~/.claude/settings.json`、没建方案的机器**：以前会话照常起，现在 `start()` 直接抛「还没有可用的 AI 配置方案」
   （`zcode_launch_cfg.py:241-243`）。要不要给这类用户一条迁移提示。
4. **图片与文件只以路径附录下发**（`session.py:47-56`）：模型要用 Read 去看（fork 的 `core/src/tool/handlers/read-image.ts`
   支持读图）。`session/send` 的 `attachments[]` 形状未实测，是否现在就接。
5. **重试代理没有接到基座会话**：`start()` 调 `prepare_session` 不传 `via / entry`，一律直连，也不再提示「这个会话暂时直连，
   没有自动重试」。设计写的是「后续」，确认 M1 接受。
6. **`.git-credentials` / `.npmrc` 是复制件、`.ssh` 是活联接**：令牌与私钥入口随会话目录散布（用户拍板的形态），
   配合 P2-2 的无主目录一起看。

## 存疑（不进结论统计）

- **S-1 基座 stderr 逐行进事件日志**（`session.py:616-626`，每行截 2000 字符）：I1 的模块说明写「stderr 里可能有上游报错详情，
  别整段打进日志」，会话层却把非良性行原样发进会话流并落事件日志。fork 里 app-server 的 stderr 只有进程级诊断
  （未捕获异常的名字 / 消息 / 堆栈，`cli/src/process-errors.ts:84-116`）与 console 改道输出；我没有找到会打印鉴权头的代码路径，
  实跑留下的 stderr 样本都是 0 字节。是否含敏感内容没有证据。
- **S-2 应答发往旧 id 的接受情况**：处理器算完应答与重发帧在途交叠时，应答会发到上一个 id（`_respond` 取的是那一刻的
  `inter.rid`，`zcode_proto.py:564-576`）。CLI 是否接受任一已发 id 的应答未实测，冒烟里没有慢交互。
- **S-3 ZCode 首启访问自家 CDN 刷内置表、往共享的 `ZCODE_STORAGE_DIR` 种约 35MB 官方插件**（I1 §6.7 已记）。
  请求里带不带本机信息没有核实。

## 已核查无问题

| 可疑点 | 结论与手段自检 |
|---|---|
| 智谱直连会不会把密钥发往 ZCode 自家网关 | 无。dist 实物：`zcode.cjs:212051` 是 `GATEWAY_PATH_BY_ENDPOINT = new Map([])`；四个特征串（`ultra-zai/anthropic/v1/messages` 等）在 dist 里 0 命中，同一 grep 对 `official-coding-plan-gateway` 命中 2 处（手段有效）。fork 源码 `official-coding-plan-gateway.ts:8-11` 与之对应。注意 `vendor/zcode/` 未入库 |
| 用量减法口径 | 对四份真实样例逐帧对账：`input_tokens + cache_read + cache_creation == inputTokens` 全部成立（如 `20498 + 192 + 0 = 20690`；`13585 + 13184 = 26769`）；`snake_usage`（`zcode_translate.py:53-74`）与设计 §1.5 一致 |
| 上下文窗口的来源 | 只读 `model_complete.contextWindow`（`zcode_translate.py:593-602`），`modelSelection` 与 `session.created` 只做兜底；result 帧的 `modelUsage` 取它（508-509）。翻译表 `_MAIN`（701-710）没有进程级 `result` 行，读不到 `projection.contextWindow` |
| `timing` 键与投影的认领口径 | 翻译器用定稿 content 的下标（`zcode_translate.py:272`），`v4feed._assistant_deltas` 用 `enumerate(content)` 的下标取（`v4feed.py:1260-1272`），一致；`_stream_take` 按 kind 与块序认领（1302-1309），定稿块序 = 流式块序 |
| `session.updated` 的形状分派会不会误判 | 拿四份真实样例里出现过的 27 种载荷键组合逐个算分支：模型请求 / 完成、工具执行状态、后台任务、子代理派生与停止、出错重试各归各位；`_is_compact` 对所有非压缩载荷为 False |
| 子代理的 hold 链 | 真实话样本里 `subagent_stopped` 先于唤醒回合的 `turn.completed`，result 到达时 `_hold_now` 为假、真收口；结论取自通知里的 `<result>` |
| 中断与被拒权限两条路径 | app-server 实跑帧：`turn.completed{cancelled}` 只出 `turn_stopped`、不出 result 帧；`permission.resolved{deny}` 出 `is_error` 的 tool_result |
| 反向请求默认处理器 | 与设计 §1.2 逐字段一致（`zcode_proto.py:60-106`），`askUserQuestionAutoResolutionEnabled: False`；未知方法回 −32601（543-546）；参数形状对照 fork schema：`index.ts:2467-2484`（setModel / setThoughtLevel，`options.reasoningLevel` 合法）、`2907-2920`（requestUserInput 含 `toolName`）、`2889-2904`（题目与选项，选项对象带 `label`，与本工程提问卡兼容）、`interaction-broker.ts:625-653`（答案按问题原文取键） |
| 重发请求的去重 | `_touch` 按 `(method, requestId)` 归并（507-520），应答取最新 id（564-576），答过之后补发（497-500）——对照组复现里行为正确（缺陷只在关闭之后，见 P3-1） |
| 会话号进路径 | `_check_sid` 白名单（`zcode_launch_cfg.py:69,140-145`）；工程内 harness 会话号全是 `uuid4().hex`（routes.py:53,2138；team_routes.py:404；bot.py:1075） |
| 删会话会不会顺着联接进用户目录 | `remove_session_dir` 先递归拆掉所有重解析点（854-865），`_is_link` 认 `FILE_ATTRIBUTE_REPARSE_POINT`（815-824），不走 `os.walk`；Python 3.14 的 `shutil.rmtree` 对联接本身也安全（I6 的变异自检记为等价变异） |
| 数据目录迁移会不会被联接带偏 | `_legacy_data_sources` 只从旧位置往 `DATA_DIR` 搬（`app_state.py:865-913`），不搬当前数据目录；`_merge_log_dir` 只管日志目录 |
| 密钥会不会进日志 / 异常文案 / 档案 | 指纹是 sha256 前 16 位（`launch_cfg.py:279-283`）；异常文案只带方案名（`zcode_launch_cfg.py:307-310, 244-251`）；入口建不成的告警只报异常类型（725-728） |
| env 白名单 | `_PASS_ENV`（93-100）不含 `HOME` / `HOMEDRIVE` / `HOMEPATH`、代理、`NODE_*`、`ZCODE_*`、`FC_USER_HOME`；`HOME` / `USERPROFILE` 指私有 home（635-646） |
| confirm 权限模式是不是丢了硬闸 | 没丢——HEAD 的 confirm 本来就只有引导词（`--permission-mode auto` 对所有会话 + `confirm_bridge_text`），新实现同一套（`session.py:431-443`）。I2 §6.1 第 9 条把它写成缺口，是表述问题，不是回归 |
| Windows 上 `0600` | 设计 §1.3 写 0600；`os.open(..., 0o600)`（`zcode_launch_cfg.py:349`）在 Windows 上不起作用，代码注释如实写了「真正的保护是目录的 ACL」 |
| 落盘与改名 | 原子落盘走 `app_state.replace_retry`（352）；四个新文件里裸 `os.rename / os.replace` 0 命中（同一 grep 在 `app_state.py` 命中 1 处，手段有效） |
| 注释里的来历坐标 | 四个新文件 0 命中（同一正则在设计文档里命中日期 2 处，手段有效）；`session.py` 新增行 0 命中 |
| 模块化导入 | 新代码用 `from src import app_state` 与域内相对导入；`session.start()` 里的跨模块导入都在函数内 |
| 测试卫生 | `test_zcode_proto.py:17` 设 `FC_TEST_CHILD`；conftest 把临时目录钉进工程内 `.temp`；`real_user_home()` 在测试身份下返回空串（`zcode_launch_cfg.py:682-683`），不碰用户真实目录 |
| 测试断言的成色 | 抽读的接线用例（发送重试、−32004 重续、取消、停止回落、后台子代理 hold）断言的是事件序列与状态，不是源码字符串；`_pending_origin`、`last_active` 被通知刷新这两处没有用例（见 P1-1、P2-1） |
| 被删代码的依赖方 | `_write_launch_file`、`_resolve_claude_exe` / `_trust_workspace` 的导入、`_launch_plan` 的调用都随主路径退役；`_launch_plan` / `_live_config_fp` / `_on_cli_init` 成了无调用方的存量（I2 §6.2 已列）；`claude_conn.py` 的改动只有 docstring |
| `state.updated` 尾信号（I6 §8.2） | 无害：`_zcode_idle` 每次发送前重置（1226），迟到的上一回合信号只会让一次 −32010 重试提前，而那一拍本就该放行 |
| `HarnessSession` 对外签名 | `start / send_message / interrupt / kill_proc / revive_if_dead / close / ask_*` 未变；`routes.py` 的会话路由没改行为 |

## 规格 vs 实现（设计文档 §1–§3）

| 设计条目 | 实现情况 |
|---|---|
| §1.1 spawn、最小序列、create 参数、顶层 thoughtLevel、会话号取 `result.session.sessionId`、resume、stop 不杀进程、close + 关 stdin | 做到（`session.py:452-528` 建、`530-556` 续、`590-606` 关、`1388-1402` 停） |
| §1.2 五类反向请求的默认应答 | 做到；`requestUserInput` 非成员接提问卡，成员与其余交互一律 decline |
| §1.3 工具级 `data` / `storage`、每会话 `db.sqlite` / `provider_config.json` / 私有 home、`AGENTS.md` | 做到；`APPDATA` / `LOCALAPPDATA` / `TEMP` 透传真实值、另有用户配置入口（I1 / I6 追加，已如实声明）；0600 在 Windows 上无效 |
| §1.4 三方案 baseUrl 复用、平铺模型 + 每模型窗口、`[1M]` 废弃、完整 defaultModelSelection、thoughtLevel 映射、fork 清表 | 做到；档位只剩开关（需裁定）；重试代理未接（设计写「后续」） |
| §1.5 turn.started 认回合、流式切块、model_complete 定稿、用量减法、窗口取 model_complete、tool.updated、取消不出 result、session.updated 子类 | 做到，经真实样例对账；镜像事件直接丢弃、改由 `session.updated` 的子代理生命周期出镜像信封（结果等价）；`message.upserted` / `turn.steer*` / `permission.requested` 不翻译（08 已列为缺口） |
| §1.5 子代理原始事件 → 子投影 | 代码在（`_SubTranslator`），但 app-server 不推子会话事件（06 §5.5、11 §11），这条通道在主路径上收不到数据；I2 §6.1 第 11 条已声明 |
| §1.6 MCP、yolo、AGENTS.md 的六段提示词 | `mcpServers` 与 `mode: "yolo"` 下发、`toolDenylist` 给成员（`session.py:445-464`）、提示词六段齐（431-443）；MCP 与技能的实现在 I3，不在本轮范围 |
| §3 接口签名 | 全部一致，另有向后兼容的关键字参数；`prepare_session` 另给 `model` / `thought_level` |

## 对实施报告的对账

| 报告里的说法 | 对账 |
|---|---|
| I2 §4「超过 150 行的只有 `HarnessSession.__init__`（168 行，没动它的长度）」 | **不符**：HEAD 是 158 行，涨了 10 行（P3-3）。「超绝对上限且不在基线里的是 0」属实 |
| I2 §3「先把这一回合的来源记下，那一刻开回合用的是它」 | **不符**：只记不用（P2-1） |
| I2 §6.1 第 9 条「confirm 的确认卡没接到基座上」 | **表述更正**：HEAD 的 confirm 本来就只有引导词，没有硬闸，不构成回归 |
| I2 §6.4 第 4 条「routes 的错误翻译到不了用户面前」 | **未修**：文案其实到了，只是冠了「claude」（P3-2） |
| I6 §8.2「`state.updated` 是上一回合的尾信号」 | **核实无害** |
| I6 §8.5「孤儿会话目录没有启动清扫」 | **未修**，且补上了具体触发：首次 `start()` 失败（P2-2） |
| I1 §3「stderr 里可能有上游报错详情，别整段打进日志」 | **与实现不一致**：会话层把 stderr 发进了事件日志（S-1） |
| I5「改写表已清空并重建」 | **属实**：dist 实物核对一致 |

## 未覆盖范围

- **没有运行任何 pytest**：实施报告里的通过数（I1 134、I2 77、I6 474 等）未复核；`test_role_*` 等守卫未跑。
- **没有起真实基座进程**。下列真实 CLI 行为只做了源码 / schema 层面的核对，没有实跑：原生 AskUserQuestion 端到端
  （探针里 0 次出现）、慢交互下重发与应答的接受情况（S-2）、压缩事件的载荷形状、−32010 重试与 −32004 重续在真基座上的表现、
  DeepSeek 与 Kimi。
- 三份新测试只抽读了用例名与一部分断言（发送、停止、hold、重发、回收函数），**没有逐行读完**：`test_zcode_translate.py`
  1661 行、`test_zcode_launch_cfg.py` 898 行、`test_zcode_proto.py` 631 行。
- `session.py` 共 3351 行，逐块读的是 diff 与被它牵连的函数；未改动的部分（输入账本与泵、超窗续命、回滚、团队回显等）没有通读。
- I3 的文件（`askmcp.py`、`ask_mcp.py`、`team/mcp.py`、`bridges.py`、`skills_repo.py`）、`tests/test_zcode_mcp.py`、
  `tests/fixtures/zcode/` 两份夹具的裁剪是否忠实，不在本轮范围。
- fork（`vendor/zcode/`）只读了与本轮结论相关的几处（网关改写表、采样器、协议 schema、交互代理、进程错误边界），
  没有审它的构建与打包；前端只 grep 了 `last_active` 的消费点。
- M1 验收第 3、4 条（起 worktree 后端经接口建会话、C 盘无新写入）没有验证。

## 残余风险 / 未竟事项

1. 上下文读数的持久真源没了：`_session_ctx_used` 仍读 `~/.claude/projects/*/<session_id>.jsonl`（`session.py:3222-3226`），
   基座会话没有这个文件，工具重启或闲置回收后重建的会话读数归零，要等下一次带文本的回复才回来。I4（SQLite 换源）落地前一直如此。
2. 团队回传气泡、子代理窗格冷建、标题跟随（`session.titleUpdated`）在基座模式下没有数据源（I2 §6.1 第 10、11、8 条）。
3. 基座拉起的后台命令若脱离进程树，会话收尾时可能留下孤儿；退出工具时由主进程的 Job 对象兜底。
4. 进程意外死亡时不调 `ask_cancel`（`_proc_exit`，`session.py:2450-2505`），在途的原生提问卡片会留在已死的会话上。
5. worktree 的 AGENTS.md 新增了「本 worktree 专属纪律」一节，写明只适用于本 worktree；合回主仓时要不要带走，由用户定。

## 好活点名

- **翻译层是纯函数、不认识会话、不做 IO**，拿四份真实事件样例和 app-server 实跑帧喂进去，块序、工具帧、结果帧、
  子代理 hold 链、用量减法逐项都对得上；`timing` 的键刻意用定稿下标而不是流式块号，正好接上投影的认领逻辑。
- **协议客户端的线程模型想清楚了**：读线程只读与分派、处理器各自一线程、通知交派发线程，`on_event` 与处理器里都能再 `call`；
  EOF 时在途请求立即失败而不是各等各的超时；交互类请求按 `(method, requestId)` 归并、应答回最新 id。
- **声明诚实**：模块说明把没验证的东西逐条写明（DeepSeek / Kimi 没跑、压缩载荷形状未实测、档位为什么只有开关、
  0600 在 Windows 上无效），I1 / I2 / I6 三份报告的「遗留」一节与本轮发现基本对得上。
- **凭据卫生**：指纹是摘要、异常文案不带密钥、入口建不成的告警只报异常类型；删会话目录先拆联接且认得出目录联接，
  还给 `_checked` 加了「建完核对指向」防 cmd 元字符与 `%变量%`。
- **fork 的网关改写表清得干净**，有新旧 dist 的探针对照，dist 里特征串清零。
- **测试成色**：接线用例验的是事件序列与状态；I6 给新增用例做了 8 个变异体的自检，还如实记了一个等价变异。

## 自验基线

| 项 | 结果 |
|---|---|
| pytest | **未运行** |
| 导入期副作用核查 | 挂审计钩子导入被测模块：拦下的写盘尝试全部发生在执行前，未落盘；其中 `app_state` 导入期的写探针与不可写时尝试建 `%APPDATA%\frontend-console-shell\backend` 属既有行为（`app_state.py` 未改，该目录 12-22 23:20 已存在） |
| `last_active` 被通知刷新 | 内存内复现成立（四种通知，年龄均归零） |
| 读线程被重发应答打断 | 内存内复现成立，对照组正常 |
| 翻译层对账 | 四份 `-p` 样例 + 两份 app-server 帧：用量、窗口、块序、hold、取消、拒绝权限均一致 |
| 翻译层三处边界 | 内存内复现成立（P3-4） |
| 函数长度（守卫口径） | 空转自检：src 153 个文件、9700 个函数；四个新文件最长 48 行；`session.py` 唯一超 150 行的是 `__init__`（168） |
| 空结果自检 | 裸改名 grep 在 `app_state.py` 命中 1 处；来历坐标正则在设计文档命中 2 处；函数长度 `_diff` 对 999 行坏样本会报 |
