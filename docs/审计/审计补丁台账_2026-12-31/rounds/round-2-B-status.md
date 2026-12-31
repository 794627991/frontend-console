# 对抗复审报告（第 2 轮 · B 域）：判定链与读模型——第 1 轮 P1 / P2 的修复（工作区，相对 eee96a6f）

- **git 版本**：`eee96a6f`（v4.2.0-a019）之后的工作区，未提交
- **审计日期**：2026-12-31
- **行号基准**：工作区当前文件，相对 `eee96a6f`；行号取自当前工作区。涉及文件：`src/harness/subagent_projection.py`、
  `subagent_readmodel.py`、`zcode_translate.py`（`_on_subagent`）、`session.py`（`_zcode_open` / `_zcode_lifecycle` /
  `_zcode_reopen` / `stop_work` / `stop_handles` / `_catalog_poke` / `note_sub_started`）、`routes.py`（`/agents`、`/work_stop`
  两处只读调用链）；对照读：`zcode_subagent_catalog.py`、`zcode_subagents.py`、基座源码 `vendor/zcode/apps/zcode-cli/…/subagent-session-query.ts`
  与 `subagent/runner.ts`、调研结论 `D:\AI_PROJECT\test\research\bg-subagents\C_隔离实测结论.md`
- **审计方法**：读码（逐条从代码重得结论，不采信「整改情况」的回执；沿调用链到路由、翻译器、登记表、基座源码）+
  定点跑 pytest 六份 + 内存内变异探针（不写盘）；未起基座、未连真实实例
- **范围**：只验第 1 轮 B 域 P1 / P2 / P3 / T 与 C-P1-1 的后端一半（`poke_catalog` / `stop_work` / `_catalog_poke`）是否修好，
  并把修复本身当新改动审。第 1 轮「已核查无问题」的项不重审；A 域与 C 域前端不审；插话批次不审

## 结论

**P0 = 0，P1 = 0，P2 = 1，P3 = 1；另有测试与文档问题 T-1 ~ T-4（按 P2 口径、不计修复轮次）。PASS。**

一句话：第 1 轮 B 域的 P1 与两条 P2 都真修好了——判定链在「目录缺席」的两个面上不再按子会话终局行落定（代码、
测试、变异抽查三面一致），运行时标志与代锚点挪到订阅之前后没有带出新的竞态；修复本身审出**一条代价面没被声明**：
基座这版没有 `session/subagents`（目录永久拿不到）时，换过基座的会话里做完的后台子代理在通知丢失的情形下会从
「已完成」退化成「挂在跑、进程退出后已中断」（P2-1，推演；当前基座支持该方法，不触发），方向需用户裁定。

## 逐条复审结论

| 条目 | 结论 | 证据（`文件:行号`） |
|---|---|---|
| B-P1-1 目录缺席的那一拍，停在半路的后台子代理被上一轮回复带成「完成」 | **已修复** | `subagent_projection.py:507` `by_tail = not (live.get("zcode") and ent.get("bg"))`；`:529` 进程不在一支 `if by_tail and _settle_by_tail(...)` 才按尾探，否则 `_mark_dead`；`:541` 进程活着一支同样受 `by_tail` 门控。活性键 `subagent_readmodel.py:273-274` `"zcode": zcode is not None`，`subagent_projection.py:572` 透传。两个面：进程活 + 目录缺席 → running；进程不在 → interrupted + lost + deadEvi。内存内探针实跑（见「自验基线」）修复版 `running` / `interrupted`，拿掉修复的变异版 `done` / `done`——与测试断言 `tests/test_projection.py:290-293` 正好相反。对抗点①~⑤逐条见「已核查无问题」表 |
| B-P2-1 声明「目录说在跑压过前台回执」与代码不符 | **已修**（改声明，代码不动） | docstring `subagent_projection.py:481-482`「启程确认（ACK 形态的回执）不算终态；目录说在跑时其余按在跑，带结论的回执到了按回执」；《实现说明》`:1503-1504` 同句。代码 `:509-525`：目录说在跑且 `fg_final is None` 才停在在跑，`fg_final` 有值落到 `:520-525` 按回执——声明与实现一致 |
| B-P2-2 运行时标志的清位与代锚点在订阅之后 | **已修复** | `session.py:863-867`：两条建会话路径汇合之后（`:857-862`）、`session/subscribe`（`:868-869`）之前清 `_zcode_runtime_gone`、记 `_zcode_runtime_started_ms`；注释 `:863-865` 与 `_zcode_lifecycle:1424-1427`、《实现说明》`:1519-1521` 一致。对抗点逐条见「已核查无问题」表 |
| B-P3-1 `_settle_by_tail` 给 interrupted 补死证是死代码 | **已修** | `subagent_projection.py:549-559` 现在只落 `co.status`（done / err / stopped），无补死证分支；被删的是函数内部的局部分支，无外部依赖（`git grep` `_settle_by_tail` 只有 `:529`、`:541` 两个调用点） |
| B-P3-2 目录在不在时 `lastActive` 口径不一、注释与前端不符 | **已修** | 目录说在跑那一支 `subagent_projection.py:512-513` 也吸收 `co.lastActive`；注释 `:543-544`「前端算运行时长只看 `t0`，它是给失联闸看的，这里推进只为口径一致」——前端消费点只剩 `registry.js:32` 的失联闸（第 1 轮已核，本轮未重查） |
| B-T-1 `waiting` / `blocked` 出现在事件载荷里会被画成失败 | **已修** | `zcode_translate.py:806` `status in ("running", "parked", "waiting", "blocked") or p.get("parked")` 按在跑；用例 `tests/test_zcode_translate.py:1015-1017` 行为级断言（真跑翻译器取动作）。重发起跑信封对登记表的副作用见「已核查无问题」表 |
| C-P1-1 后端一半：停止有了结果让读模型紧跟的那一次查询去问目录 | **已修复** | `subagent_readmodel.py:622-630` `poke_catalog`：`_cat_dirty = True`、`_cat_asked = 0.0`；`session.py:2240`（收下）、`:2246`（已经停了）两条路都调 `_catalog_poke`（`:2252-2255`）；`_want_catalog:503-504` `not self._cat_asked` 即问。用例 `tests/test_zcode_subagents_wire.py:476-500` 行为级（没戳 0.2 秒不问、戳了下一拍问、当拍落 done）。前端一半（`stopWork` 成了拉注册表）归 C 域复审，本轮不审 |

上一轮判错的地方：没有需要更正的条目。

## 修复本身当新改动审：发现明细

### P2-1【推演】基座这版没有 `session/subagents` 时，换过基座的会话里做完的后台子代理不再落定——修复把「目录一时缺席」与「目录永远没有」当成同一回事

- **位置**：`src/harness/subagent_projection.py:507`（`by_tail` 只看 `live.zcode` 与 `ent.bg`，不看目录这条路在不在）、
  `:541-546`；`src/harness/subagent_readmodel.py:461`（`_cat_bad` 的客户端不再问）、`:486-490`（回 `-32601` 即记 `_cat_bad`）
- **证据 / 触发条件链**：
  1. 基座对 `session/subagents` 回「没有这个方法」→ `subagent_readmodel.py:486-487` 记 `_cat_bad`、目录置 None，此后
     `:461` 一直返回 None——这条会话的目录**永久**缺席（代码自己考虑了这种基座：`:489` 的告警「这版基座没有 …：子代理在跑
     还是结束退回只凭会话库判」）。
  2. 会话是 ZCode 会话（`live.zcode` 真）、条目是后台的（`ent.bg` 真）→ `by_tail` 假 → 第 3、4 条都不看子会话终局行。
  3. 子代理做完、完成通知的结果回合没落库（通知丢失——第 1 轮 B 报告十三处根因里列过的「终态事件丢失」）→ 没有通知、
     没有目录、回执只有启动确认 → 条目一直 running。
  4. 进程退出 → `:526-532` `_mark_dead` → interrupted + lost + deadEvi。
  修复前同一输入：第 4 条尾探落 done。
  当前基座支持该方法（C 报告 `:28` 实测目录可问），所以这版基座上不触发；条件成立要换到一个没有该方法的基座版本。
- **后果**：那种基座上，做完的后台子代理在面板与胶囊里一直「运行中」，进程重启后翻成「已中断」（带死证、不再等失联闸）；
  修复前是「已完成」。与它要修的「没结束的判成结束」正相反的那一头——「结束的判成正在运行」。
- **修法**（需用户裁定方向）：(a) 目录永久不可用的会话让尾探回来——`refresh` 给投影的 `zcode` 键改成「接的是基座**且**目录
  这条路在」（`_cat_bad is not None` 时给假），`by_tail` 随之为真；(b) 接受这个退化、在《实现说明》第 24 章「后台条目的终局
  只认基座的三样」后面写明「基座不提供目录时退回凭子会话终局行 / 只凭通知与回执」，并把 `:489` 的告警文案改准。
  两条都要配一条定点测试：`_cat_bad` 的会话 + 后台条目 + 子会话终局行 + 无通知 → 期望值。

### P3-1【已证实】三处声明过期（其中两处是这次修复带出来的）

- **位置**：
  - `src/harness/subagent_projection.py:766`（`project` docstring 的参数说明 `liveness {proc_alive, runtime_gone, busy, proc_started_ms}`——
    没有这次新加的 `zcode`；`:501-503` `_settle_status` 的 docstring 列了，这里漏了）
  - `src/harness/subagent_readmodel.py:489`（告警文案「子代理在跑还是结束退回只凭会话库判」——修复后后台条目不再凭库里
    的子会话终局行判，只凭通知与回执）
  - `src/harness/subagent_readmodel.py:114`（`_sig` 的注释「缓存签名：文件 stat + liveness + 秒数」——签名里的秒数阶段 2
    就去掉了，`:262` 现在是四键活性；存量漏改，不是这次修复引入，顺手记在这里）
- **证据**：三处各读一行即得（见上）。
- **后果**：无行为变化；下一轮审计会照着「只凭会话库判」去找一条不存在的路。
- **修法**：`:766` 补 `zcode`；`:489` 改成「子代理在跑还是结束只凭会话库里的通知与回执判」；`:114` 去掉「+ 秒数」。

### 测试与文档问题（T-n，按 P2 口径，不计 P0 / P1、不计修复轮次）

- **T-1**（`tests/test_zcode_translate.py:1963`）：`assert s._zcode_runtime_started_ms >= t_before`「锚点也记了」是一条弱断言——
  `t_before` 是重开之前的旧锚点，时间单调，`>=` 恒真；把清位与记锚点挪回订阅之后（拿掉修复）时订阅一抛锚点不更新，
  这条照样过。用例整体仍会红（前一条 `:1962` 标志断言会红），所以变异自检没漏，但「锚点在订阅之前记」这半边没有断言
  兜着。建议在调 `_zcode_reopen` 之前取 `t_call = int(time.time() * 1000)`，断言 `_zcode_runtime_started_ms >= t_call`。
- **T-2**（`tests/test_zcode_subagents_wire.py:497`）：`rm.poke_catalog("no-such-session")  # 没有读模型的会话不建、不抛`——只验了
  不抛，没验不建。后面补一句 `assert "no-such-session" not in rm._models`。
- **T-3**（文档 `docs/规范/工程实现说明.md`）：`:1517`「代价是做完的后台子代理在通知落库、目录问到之前多挂一会儿在跑」——
  出错的、被停的后台子代理在通知落库前同样多挂（同一个 `by_tail` 门控，分不出做完还是出错），代价声明只写了「做完的」；
  `:1511-1513` 判定链第 4 条没写「子会话自己落了终局行的按它」，而 `:1515` 的括号引用了「判定链第 3、4 条上的『子会话
  自己写过终局行的按它』」——文档内部引用悬空（`_settle_status` 的 docstring `:490-493` 是写了的）。
- **T-4**（`tests/test_projection.py:280-298`）：新加的 zcode 段只钉了后台条目；「ZCode 会话里**前台**条目仍按子会话终局行
  落定」「行协议会话不带 `zcode` 时行为不变」这两条是修复的边界（对抗点④），前者没有用例、后者靠上面 `:277-279` 的旧
  断言间接钉住。建议补一行：`liveness=dict(LV, zcode=True, busy=True)` + 前台 dispatch + `done_co` → `done`。

## 已核查无问题

| 项 | 结论 | 手段自检 |
|---|---|---|
| B-P1-1 对抗点①：两个面是否真堵住 | 堵住。进程活 + 目录缺席 → `by_tail` 假 → 跳过 `:541` → `:545-546` 在跑；进程不在 → 跳过 `:529` → `:531` `_mark_dead` | 内存内探针实跑七组（修复版 / 变异版对照，见「自验基线」）；变异版（`by_tail = True`）两面都回到 `done`——证明断言对着修复点、不是签名比对 |
| 对抗点②：做完的后台子代理挂在跑之后能不能落定 | 三条路都通：目录回来——基座目录的已结束段按 `endedAt` **倒序**排（`vendor/…/subagent-session-query.ts:718-722`），新结束的必在首页 100 条内，`_catalog_end`（`subagent_projection.py:455-472`）落 done；通知落库——`_apply_notifies:437-452` 在进判定链之前写终态，`:504` 首行即返回；前台回执——`:520-525` 在 `by_tail` 判定之前，不受影响。「永远挂在跑」只剩 P2-1 那一条路 | 读基座源码的排序与分页（`:749-775`）；探针「目录回来说 success → done」实跑；翻页需求 `_catalog_need:525-541` 对 running 条目不翻页——因首页倒序，新结束的不会被挤出 |
| 对抗点③：`ent["bg"]` 的来源 | ZCode 会话里 `bg` 取自调用块的 `metadata.background`（`zcode_subagents.py:195`），后备是回执行首的 ACK 形态（`subagent_projection.py:640-647`）。`bg` 为假却实际后台的条目仍走尾探（`by_tail` 真），且先撞 `:537-539` 的前台死证（主回合空闲即 `_mark_dead`）——这是修复前就在的行为，不是这次带出来的；当前基座起跑事件带 `background:true`（C 报告 `:23`） | 读三处 bg 判定（`:593-595` 子串、`:647` 行首、`subagent_readmodel.py:345` 行首）；真机库里的块 `metadata` 没验，写进未覆盖 |
| 对抗点④：前台条目、行协议会话行为不变 | 不变。行协议 `zcode=None` → `live.zcode` 假 → `by_tail` 真，与修复前逐行等价（`:529`、`:541` 两处 `by_tail and` 短路成原式；P3-1 删的是死分支；P3-2 的吸收只在 `catalog` 非 None 时走到）；前台条目 `bg` 假 → `by_tail` 真 | 探针实跑：行协议 bg 目录缺席 → `done`（同 `test_projection.py:277-279`）；ZCode 前台 + 主回合忙 + 终局行 → `done`，未收尾 → `running`；前代派发 → `interrupted` |
| 对抗点⑤：条目挂在跑却带着终局用量 | 无副作用。`zs.child_outcome`（`zcode_subagents.py:578-579`）不管终局与否都给累计 `tokens` / `toolN`，`_settle_ents:608-612` 只在 `co.terminal` 时吸收——运行中的条目显示的是它到目前为止的累计用量；前端只拿来显示（`taskpane/model.js:90` `tokText(a.tokens)`、`registry.js:88` 透传），没有拿 `tokens > 0` 推断完成 | grep 前端 `tokens` / `toolN` 的全部消费点；探针实跑 `running 6181 0` |
| B-P2-2 对抗点：锚点提前后有没有新竞态 | 锚点记在建会话返回之后、`_zcode_align_model`（`:860` / `:896`）之后；`_zcode_align_model` 自己吞异常不抛（`:1046-1057`），两趟本地往返毫秒级。锚点偏晚的窗口 = 这段耗时，窗口里要有「本代派发」得基座在续上后的这一瞬自起回合并让模型回完一次话才派发（秒级）——够不着 `_is_cur_gen` 的 1 秒容差。本工程的用户消息要等 `_zcode_open` 返回、`alive=True`（`:825`）才发得出去，落在锚点之后 | 读 `_zcode_boot:816-825`、`_zcode_open:845-872`、`_zcode_align_model:1039-1057`；迁移路径建成后的 `_note_context_reset` / `sync_meta` / `zm.backup`（`:967-975`）是本地落盘，新建会话没有后台任务可自起回合 |
| `_zcode_reopen` 吞异常时标志停在什么状态 | 三种：订阅抛出——标志已清、锚点已记（这正是修复要的，`:866-867` 在 `:868` 之前）；`session/resume` 抛出（运行时没建成）——没走到清位，标志仍「已卸」，与事实一致（运行时确实没回来）；`_zcode_session_extra` 抛出同理。吞异常后 `alive` 仍真、目录可问（`_catalog_client:448-453` 四个条件都满足）——订阅失败的会话以目录为准，比修复前「标志留在已卸、目录作废、新派发一出现就判死」好 | 读 `_zcode_reopen:2142-2154`、`_zcode_open_plain:889-896`；用例 `test_zcode_translate.py:1954-1963` 钉了第一种 |
| `_zcode_open_migrated` 抛 MigrateError 的路径上标志是什么 | 只在 `_migrate_give_up:998` 抛。strict（后台预起）→ `_zcode_open:853-854` 重抛 → 没走到清位，标志停在初值假、锚点 0 → `_zcode_boot:822-823` `_zcode_drop` 把 `_proc` 摘空、`alive` 落假（`:1192-1195`）→ 走 `proc_alive=False` 的判死路，不靠标志。非 strict → `:855-856` 接着走 `_zcode_open_plain` → 建成后清位记锚点 | 读 `:849-862`、`:914-977`、`:989-998`；`_migrate_give_up` 一定抛，`:938` 的 `if not imp` 不会在 except 之后带着未定义的 `imp` 执行 |
| `_zcode_lifecycle` 的注释说的是不是实情 | 是。「翻译器只在卸了 / 正在停 / 出错这三种状态上报动作」——`zcode_translate.py:401-404`；「`_zcode_open` 续上 / 建成时清回 False、记下新运行时的时刻」——`session.py:866-867` | 读两处原文 |
| B-P2-1 / B-P3-2 注释与声明 | 见逐条表；P3-2 注释 `:543-544` 与前端的消费点相符 | 读码 |
| B-T-1：waiting / blocked 认作在跑，重发起跑信封对登记表的副作用 | 不可达。中间态（parked）在基座走 `enqueueBackgroundNotification`（`runner.ts:1834-1852`，后台任务形态），不走 `announceSubagentStart`；子代理形态的起跑公告 `status` 固定 `"running"`（`:1520-1536`、`:391`、`:791`），waiting / blocked 只是目录在跑项的取值（`index.ts:2004`）。若将来事件里真出现且不带 `executionId`：`note_sub_started:2711-2720` 会摘同号旧登记、写一条 `exec_id=""` 的新登记 → `stop_handles:2193-2194` 不再列它、停止键消失——状态判定不受影响 | 读基座三个公告入口与 parked 的发出点；`tests/test_zcode_translate.py:997` 的 `bare` 载荷正是不带 `executionId` 的形态，所以这条隐患只靠「基座不发这种事件」挡着，记进残余风险 |
| `poke_catalog` 拿读模型锁会不会死锁 | 不会。`poke_catalog:628-630` 锁内只有两个赋值；`refresh:218-277` 持锁期间不调任何会再拿 `_lock` 的入口（`tid_to_aid` / `aids_to_tids` 另拿锁，但 `refresh` 内不调）；`note_catalog_event:612-619`（事件线程）不拿锁、只置标记；`_on_zcode_event:1272-1276` 是唯一调用点。阻塞上限 = 一次 `refresh` 持锁时长：`zc.fetch` 单页 1.5 秒（`zcode_subagent_catalog.py:30`）+ 翻页预算 1 秒（`:33`），最坏约 2.5 秒——停止请求的应答最多晚这么多 | 逐个列 `_lock` 的持有点（`:218`、`:553`、`:571`、`:628`）与锁内调用；`/work_stop`（`routes.py:1732`）在 `refresh` 之外 |
| `_cat_asked` 清零后 `_want_catalog` 各分支是否都会去问 | 退避中（`_cat_fail` 非 0）——`:503-504` 的 `not self._cat_asked` 排在 `:505-506` 之前，立即问；`not self._cat_asked` 本身就是首次问的判据；`_cat_bad` 的客户端——`_catalog_client:461` 返回 None、不问，合理（问了也是 `-32601`），这种会话靠事件标记与通知落库收场 | 读 `_want_catalog:497-511` 的分支顺序；用例 `test_zcode_subagents_wire.py:488-496` 钉了「刚问过 0.2 秒不问 → 戳了下一拍问」 |
| 没有读模型的会话不建实例是否合理 | 合理。新读模型 `_cat_asked = 0.0`，首查 `not self._cat_asked` 即问（`:503-504`）；`poke_catalog:626-627` 与 `note_catalog_event:617-618` 都只 `_models.get`、不 `get_model`，docstring `:613-614`、`:625` 写明理由 | 读码；T-2 记了用例没验「不建」 |
| `stop_handles()` 与 `stop_work` 取条的口径是否一致 | 正常路径一致：清单 = 有 `task_id` 且有 `exec_id` 的登记的代理号（`:2193-2194`），停止在同号 / 同 aid / 同 `task_id` 的登记里取有执行号、`t0` 最新的一条再要两个号都有（`:2214-2221`）。唯一的分歧在「同号两条并存且新的那条没有执行号」：清单列了、停止却拿旧号的去发——基座回 `not_running`、报「它已经停了」而新一轮没停。前提不可达：`note_sub_started:2711-2716` 同号只留最新，两条并存只在登记被别处直接写入时出现；续派公告必带 `executionId`（`runner.ts:1526`）。`tests/test_steer.py:979-993` 钉的是反过来的形态（旧的没号 → 取新的） | 读两处的判据；`max(..., key=(bool(exec_id), t0))` 的四种组合逐个推 |
| `stop_work` 两条路的并发与异常 | 两处都先 `dict(...)` 快照再迭代；`table.pop(key)` 在快照之后对原表摘；`_v4_command` 抛出回「基座没应答」不摘登记（`:2234-2235`）；`_catalog_poke` 自身不抛（`poke_catalog` 只做赋值） | 读码；用例 `test_steer.py:1009-1028` 钉了拒绝与没应答 |
| 修复后 `_catalog_need` 的翻页需求有没有被带偏 | 没被带偏反而变少：停在 running 的条目不进 `aids`（`:527-531`）；判成 interrupted 的照旧进（`:534-537`），续上后为它翻页取回 lost | 读 `_catalog_need`；用例 `:959` `test_a_dispatch_judged_dead_before_it_got_an_agent_id_is_still_ruled_by_the_catalog` |
| 修复对惰性迁移会话里 CLI 时代的旧后台条目 | 不变：旧条目 `t0` 早于代锚点，`:533-536` 的前代判死排在尾探之前，修复前也不走尾探（通知落了库的在 `_apply_notifies` 就落定） | 读判定顺序；锚点为 0（墙钟回拨作废）时修复前凭尾探落 done、修复后挂 running——极窄，记残余风险 |
| 删掉的「给 interrupted 补死证」分支有没有人依赖 | 没有：`_settle_by_tail` 只被 `:529`、`:541` 调，两处都不读它补的字段；`co.status` 只出 done / err / stopped（`child_outcome_from_tail:267-337`、`zs.child_outcome:524-607`） | `git grep` 调用点；读两个产出函数的全部赋值 |

## 未覆盖范围

- **没有实测**：本轮不起基座、不连真实实例。P2-1 的条件链第一步（基座回 `-32601`）在这版基座上不成立，无法实测；
  「目录缺席持续多久」（主回合忙时目录请求是否连续超时）仍是第 1 轮的推演，没有新的证据。
- **没有在真机库上验证**调用块的 `metadata.background` 稳定为真（对抗点③的前提）——依据是测试夹具 `tests/test_zcode_subagents.py:54`
  `AGENT_META` 与 C 报告 `:23` 的事件载荷。
- **没有验证**「子代理形态的 `session.updated` 事件载荷里会不会出现 waiting / blocked」——只读到基座三个起跑公告入口
  `status` 固定 `"running"`，没有穷举基座里所有发子代理形态 `session.updated` 的地方（只读了 `runner.ts`）。
- **没审**：C-P1-1 的前端一半（`stopWork` 成了拉注册表、`canStop` 随清单消失）——归第 2 轮 A / C 复审；A 域 hold 拆除；
  `_zcode_turn_begin` 与 `send_message` 的两条 A-P2 整改。
- **没重审**第 1 轮「已核查无问题」表里的 18 项（只对其中与本次修复直接相交的 6 项做了复核，见上表）。
- **未运行**：结构守卫 12 份、函数长度守卫、前端工具链与 node 测试、`test_bg_hold.py` / `test_subagent_chain_state.py` /
  `test_v4feed.py`、全量。新改的函数行数只目测（`_settle_status` 71 行、`stop_work` 52 行、`_zcode_open` 38 行、`refresh` 61 行，
  都在 150 以内），没有跑守卫确认。
- **没逐行读**：`session.py` 里 hold 拆除与 `_zcode_turn_begin` 的段落、`zcode_subagents.py` 物化文件部分、
  `zcode_subagent_catalog.py` 的 `_page` / `_merge`（第 1 轮读过，本轮没重读）。

## 残余风险 / 需用户裁定项

1. **P2-1 的方向需用户裁定**：基座没有目录方法时，后台条目是「宁跑勿完」（现状）还是「退回凭子会话终局行」。与第 1 轮遗留的
   裁定项同源——B-P1-1 的修法方向本来就是主会话定的、用户尚未裁定；本轮复审确认修法成立，方向仍待验收。
2. **代价面的措辞**：第 24 章只说了「做完的」多挂一会儿；出错 / 被停的在通知落库前同样多挂（T-3）。正常路径下通知由基座的
   结果回合落库，延迟到主回合的下一个工具批次间隙；通知丢了就挂到目录问到为止。
3. **子代理形态事件若将来带 waiting / blocked 且不带 `executionId`**：登记表的执行号会被空串覆盖、停止键消失（上表 B-T-1 行）。
   当前基座不发这种事件；`_on_subagent` 对中间态重发起跑信封是存量设计（parked 也在列）。
4. **锚点为 0 的那一代**（墙钟回拨被 `_gen_anchor` 认出来之后）：修复后旧后台条目从「凭尾探落 done」变成「挂 running」——
   与「宁可这一代少判一次前代」是同一个权衡，不是新问题。
5. **`stop_handles` 与 `stop_work` 的口径分歧**只在「同号两条并存且新的无执行号」时出现，当前不可达（上表）；若将来基座的
   续派公告不带 `executionId`，它会变成「清单说停得了、点了报它已经停了」。

## 好活点名

- 修复取的是「后台条目不按尾探落定」而不是「说在跑的缓存不过期」——后者在目录从没问到过的那一拍照样落 done；`by_tail` 一个
  布尔把两个面（进程活 / 进程不在）一起收口，没有引入新状态，行协议与前台条目逐行等价（探针七组对照）。
- `_zcode_open` 的清位挪位最小：只动两行的位置，注释把「为什么不等订阅」的两条理由写清（订阅失败 → 标志留已卸 → 新派发判死；
  排队 → 锚点晚于本代头几次派发 → 判前代）；用例把「订阅抛出」与「会话不在运行早退」两条边界都钉住了，前一条是行为级。
- `poke_catalog` 没有另起一套节流状态，只是把 `_cat_asked` 清回「从没问过」——复用 `_want_catalog` 里现成的首问分支，
  退避中的会话也能立即问；没有读模型的不建，理由（「头一回查询本来就会去问」）在代码里成立（`:503-504`）。
- 第 1 轮报告末尾的「整改情况」如实写了「P1-1 的修法方向是主会话定的（用户尚未裁定）」，没有把主会话的决定写成已获授权。

## 自验基线

- 定点 pytest（`-p no:cacheprovider`、只设 `PYTHONDONTWRITEBYTECODE=1`、不设 `FC_TEST_TMP` / `TEMP` / `TMP`、不传 `--basetemp`）：
  - `tests/test_projection.py` `test_zcode_subagents_wire.py` `test_zcode_subagent_catalog.py` `test_readmodel_liveness.py`
    `test_steer.py` 五份一跑：**236 过 / 0 红**。
  - 点名用例单跑（`test_the_runtime_flag_follows_the_base_lifecycle`、`test_subagent_status_is_read_only_from_the_explicit_field`、
    `test_a_subagent_the_runtime_forgot_is_lost_by_the_catalog` 两参、`test_a_poke_makes_the_next_beat_ask_the_catalog`）：**5 过**。
  - `tests/test_zcode_translate.py` 整份：**205 过 / 3 红**；3 红与主会话所述的存量欠账同名
    （`test_start_resumes_a_known_session_with_the_same_mcp_servers`、`test_resuming_aligns_the_model_the_session_selected`、
    `test_an_unexpected_exit_of_the_base_closes_the_session_and_it_comes_back`），按派单不查。
- 被测进程自报的隔离路径（导入 `tests/conftest.py` 后由它自己打印）：`tempfile.gettempdir() = D:\AI_PROJECT\frontend-console\.temp\tmp_16856`、
  `FC_STATE_DIR = D:\AI_PROJECT\frontend-console\.temp\fc_test_state_16856`——都在工程内 `.temp`、不在 C 盘。
- 内存内变异探针（`python -c` 内联，`PYTHONDONTWRITEBYTECODE=1`，借 `tests/test_projection.py` 的 `_mutated` 在进程里换掉
  `_settle_status`，不写盘；输入 = 后台 dispatch + ACK 回执 + 子会话终局行 `done`）：

  | 情形 | 修复版 | 变异版（`by_tail = True`） |
  |---|---|---|
  | ZCode 会话·后台·目录缺席·进程活 | running | **done** |
  | ZCode 会话·后台·目录缺席·进程不在 | interrupted + lost + deadEvi | **done** |
  | ZCode 会话·后台·目录缺席·运行时被卸 | interrupted + lost + deadEvi | — |
  | ZCode 会话·后台·目录说在跑 | running | — |
  | ZCode 会话·后台·目录回来说 success | done | — |
  | 行协议（无 zcode）·后台·目录缺席 | done（不变） | — |
  | ZCode 会话·前台·主回合忙·终局行 done / 未收尾 | done / running | interrupted（对照组同） |
  | ZCode 会话·后台·前代派发（锚点晚于 t0） | interrupted | — |

  变异版前两行与 `tests/test_projection.py:290-293` 的断言值正好相反——那两条断言对着修复点。
- 变异自检的抽查：主会话报「10 条变异全红」，本轮抽了两条——`by_tail`（实跑，见上表）与 `_zcode_open` 清位挪位（读码：
  `test_zcode_translate.py:1962` 必红；`:1963` 是弱断言，见 T-1）；其余 8 条没有复核。
- 未运行：结构守卫、函数长度、前端工具链与 node、全量。

## 整改情况

主会话整改，源码与测试的改动留在工作区。P2-1 的方向是主会话定的（用户尚未裁定），汇报里明说、用户验收可改：

- **P2-1 已修**，取 (a)：读模型给投影的 `zcode` 键改成「接的是基座**且**目录这条路在」（`self._cat_bad is None`）——
  基座没有目录方法时目录永久缺席，没有权威目录可认，后台条目退回凭子会话的终局行；否则「结束的」会一直画成
  「在跑」。用例 `test_a_base_without_the_catalog_method_falls_back_to_the_child_transcript`（`-32601` → 记下没有这个
  方法 → done；换了有目录方法的基座 → 目录说在跑 → running）。
- **P3-1 已修**：`project` docstring 补 `zcode`；`-32601` 的告警文案改成「只凭会话库里的通知与回执判」；`_sig` 的注释
  去掉「+ 秒数」。`_settle_status` docstring 同步（目录这条路在才带 zcode；代价写全）。
- **T-1 已修**：锚点断言改成确定性的——重开之前把旧锚点置成 1，断言被重记。审计建议的 `>= t_call` 在这台机器上不够强
  （两次取值落在同一个时钟刻度里，变异后照样过——沙箱副本上实测过，锚点与参照值恰好相等）。
- **T-2 已修**：`assert "no-such-session" not in rm._models`。
- **T-3 已修**：《实现说明》第 24 章代价措辞写全（做完的、出错的、被停的），判定链第 3、4 条补回「子会话自己写过
  终局行的按它」的限定写法，消掉悬空引用；并写明没有目录方法时退回凭转写。
- **T-4 已补**：`test_projection.py` 加一行「基座会话·前台条目·主回合忙·子会话落了终局行：按它落定」（dispatch
  不带 bg、回执未到）。

定点：`test_projection` / `test_zcode_subagents_wire` / `test_zcode_subagent_catalog` / `test_readmodel_liveness` 全绿。
变异自检（工程内 `.temp` 沙箱副本）N5 目录方法缺席也让后台条目只认目录、N6 只把锚点挪回订阅之后——都红，还原后
基线 358 过。
