# 对抗审计报告（第 1 轮 · B 域）：判定链与读模型（工作区，相对 eee96a6f）

- **git 版本**：`eee96a6f`（v4.2.0-a019）之后的工作区，未提交
- **审计日期**：2026-12-31
- **行号基准**：工作区当前文件，相对 `eee96a6f`；行号取自当前工作区。涉及文件：`src/harness/subagent_projection.py`、
  `subagent_readmodel.py`、`zcode_translate.py`（`_on_subagent` / `_on_bg_task`）、`session.py`（`_zcode_runtime_gone` /
  `_zcode_runtime_started_ms` / `_zcode_lifecycle` / `_zcode_open` / `note_sub_started`）、`v4feed.py:777` 一带的注释
- **审计方法**：读码（逐块读 diff、沿调用链到 `zcode_subagents.py` / `zcode_subagent_catalog.py` / `routes.py` /
  `registry.js`）+ 定点跑 pytest 五份（见「自验基线」）；未起基座、未连真实实例
- **范围**：README 覆盖文件表 B 域全部四项 + 对抗点 1~8。A 域（hold）、C 域（停止键）不审；插话批次不审

## 结论

**P0 = 0，P1 = 1，P2 = 2，P3 = 2；另有测试与文档问题 T-1 ~ T-4（按 P2 口径、不计修复轮次）。有条件 PASS。**

一句话：判定链把「按时间猜」删干净、代锚点与活性签名的设计扎实、测试对照真实；剩一个洞——**parked（停在半路等自己的
后台工作）的保护只认已落库的 parked 通知**，目录拿不到的那一拍它仍会被上一轮回复带成「完成」（P1-1，推演，条件链见下）。
其余两条 P2 是声明与记录位置的边界，不改也只在极端时序下坏。

## 发现明细

### P1-1【推演】目录缺席的那一拍，停在半路等自己后台工作的子代理被上一轮回复带成「完成」——parked 的保护只认已落库的 parked 通知

- **位置**：
  - `src/harness/subagent_projection.py:527-529`（`_settle_status` 第 4 条调 `_settle_by_tail`）、`:535-539`（`_settle_by_tail`
    的 `_parked` 门槛）、`:514-519`（进程不在那一支同样先走 `_settle_by_tail`）
  - `src/harness/subagent_projection.py:437-442`（`_apply_notifies`——全仓唯一置 `_parked` 的地方，来源是库里 `status=parked`
    的通知事实，见 `src/harness/zcode_subagents.py:227-238`）
  - `src/harness/subagent_readmodel.py:490-491`（90 秒没问到就把目录置 None）、`:495-509`（`_want_catalog` 问不到按退避）
  - `src/harness/zcode_translate.py:646-647` → `:832-834`（parked 中间态事件是后台任务形态、不带 `agentId`，翻译器直接
    `return`——它不进任何通道，读模型只能等通知回合落库）
- **证据**：
  - 判定链第 1 条只在 `catalog` 非 None 时 `return`（压住尾探）；`catalog is None` 时直接落到第 4 条 `_settle_by_tail`：
    `co.terminal` 为真就 `done`。`zs.child_outcome`（`zcode_subagents.py:586-608`）对「子会话上一回合已收尾、最后回复是纯文本」
    给 `terminal=True, status="done"`——这正是子代理 parked 期间的形态（它调完后台工作、回了话、等被唤醒）。
  - `_parked` 门槛只在库里有 `background_notification` 消息且 `status=parked` 时才立。这条消息由基座的通知回合产生，而
    调研结论 A 写明通知回合「主会话忙时在工具批次后吸收」。目录请求「排在基座的普通请求队列里、与发送同队」
    （`_want_catalog` docstring，`subagent_readmodel.py:496-497`），忙时超时 → `_cat_fail` 退避 → 90 秒后缓存作废。
  - 行为本身由现有测试钉住：`tests/test_projection.py:277-279`「子会话落了终局行按它落定」——目录 None + 终局行 = done。
  - 行为面可复现（只读探针 `D:\AI_PROJECT\test\audit_b_status_probe.py`，直接调 `project()`，不写盘）：
    `PYTHONDONTWRITEBYTECODE=1 python D:/AI_PROJECT/test/audit_b_status_probe.py` →
    「目录说在跑·进程活」running；「目录 None·进程活、parked 通知未落库」**done、brief=上一轮的回复**；
    「目录 None·进程不在、parked 通知未落库」**done**；同输入 parked 通知落库后分别 running / interrupted+deadEvi；
    对照「子会话回合没收尾·进程不在」interrupted+deadEvi。
  - 调研报告 B 的 R1 把「超时 1.5s / 90s 没刷新成功」列为这条的触发条件、可达性「高」。本轮只补了「运行时被卸」这一
    子情形（`runtime_gone`），其余目录缺席情形原样保留。
  - 证据等级说明：落点行为【已证实】（上面可复现）；「用户会看到」要目录缺席或通知未落库的窗口出现——这一段是推演，
    没有实测复现时序。
- **触发条件链**（两个面，同一处）：
  1. **进程活、目录缺席**：子代理派出自己的后台工作后回合收尾（parked）→ 主回合继续忙，基座把 parked 通知回合推到工具
     批次之后、目录请求排队超时 → 距上次问到目录超过 90 秒 → `cat=None` → 条目 `done`。直到主回合空闲、parked 通知落库
     才翻回 running。
  2. **进程不在**：子代理 parked → 通知回合还没落库 → 进程 / 运行时没了 → `_settle_by_tail` 的门槛没立 → `done`。
     基座重新续上后目录给的是 lost（C 报告幕 5），两边不一致——与第 24 章「两边一致」的说法相悖。
- **后果**：子代理面板 / 胶囊里这个子代理从「运行中」翻成「已完成」，结论栏是它停在半路之前那一轮的回复；它的后台工作
  其实还在跑、之后还会被唤醒继续。用户实锤原话「明明没有结束的子代理，判成了结束」。
- **修法**（需用户裁定方向）：目录 None 且进程活、运行时在时，子会话终局行不单独定案——至少「后台条目 + 父会话没有它的
  终态通知」时不按尾探落定；或者 90 秒过期只让「已结束」的缓存失效、「说在跑」的缓存保留到有新事实（通知 / 回执 /
  事件标记）为止。配一条定点测试：目录 None + 子会话上一轮收尾 + 没有 parked 通知 → `running`；进程不在 + 同输入 →
  `interrupted`。

### P2-1【已证实】声明「目录说在跑压过前台回执」在代码里不存在：目录说在跑时只有「没有回执」才停在在跑

- **位置**：`src/harness/subagent_projection.py:481-482`（`_settle_status` docstring 第 1 条）、`:499-513`（实现）；
  `docs/规范/工程实现说明.md:1503`
- **证据**：
  ```python
  if aid in catalog["running"]:
      if fg_final is None:
          return              # 停在半路等自己的后台工作、等提问、被挡，基座都算它在跑
  ...
  if fg_final is not None:
      ent["status"], ent["doneAt"], ent["brief"] = fg_final
  ```
  `fg_final is not None` 时不 return，落到前台回执终态。「启程确认不算终态」是 `_settle_ents:580-583` 的 ACK 判定做的，
  与目录无关。探针第 7 行（同上命令）：前台派发 + 非 ACK 回执 + 目录说在跑 → **done、brief=回执正文**，不是 running。
- **后果**：用户看不到错误——当前基座的后台启动确认是 ACK 形态（含 `launched successfully` 与 `agentId:`），在
  `_settle_ents` 就被跳过；能带着回执走到这里的是前台子代理，落回执反而更及时。错的是声明：照声明改代码会让「回执已落库、
  目录快照滞后」的前台子代理多挂几秒。
- **修法**：docstring 与第 24 章第 1 条改成「启程确认（ACK 形态的回执）不算终态；目录说在跑时其余按在跑」。

### P2-2【推演】运行时标志的清位与代锚点的记录都在订阅之后：订阅失败时标志留在「已卸」，锚点也可能晚于本代第一次派发

- **位置**：`src/harness/session.py:859-865`（`_zcode_open`：`session/subscribe` 之后才清 `_zcode_runtime_gone`、记
  `_zcode_runtime_started_ms`）、`:2103-2126`（`_zcode_reopen` 吞异常不重抛）、`:2044-2051`（只有 `-32004` 才重开）
- **证据 / 触发条件链**：
  1. **订阅失败**：运行时被基座卸了 → 发消息回 `-32004` → `_zcode_reopen` → `_zcode_open`：`session/resume` 成功（运行时
     已建）→ `session/subscribe` 抛出（`ZcodeClient.call` 默认等 30 秒，`zcode_proto.py:365`）→ 异常被吞 → `alive` 仍 True、
     `_proc` 仍是它的、`_zcode_runtime_gone` 仍 True、锚点仍是旧值 → 重试 `session/send` 成功（运行时在）→ 新派发的子代理
     落库 → 读模型 `alive=False` → `_mark_dead`。直到下一次 reopen 成功才恢复。
  2. **锚点偏晚**：续上之后基座立刻自起结果回合、回合里很快派发新子代理，而 `session/subscribe` 在基座那头排队超过 1 秒
     → 新子代理的时间戳早于锚点超过 `_is_cur_gen` 的 1 秒容差 → 判前代 → `_mark_dead`。`session/subscribe` 请求是否与
     发送同队没有实证，这一面是推演。
- **后果**：那之后派出的每个后台子代理在面板上一出现就是「已中断」，停止键也不画（`canStop` 只给运行中的）。订阅本身
  失败后事件流收不到是存量，判死是本轮新加的后果。
- **修法**（需用户裁定）：清位与记锚点挪到 `session/resume` / `session/create` 成功之后、订阅之前——锚点只会偏早、不会把本代
  派发判成前代；或 reopen 失败时把 `_zc` 摘掉，让会话走「不在运行」的路而不是「运行时已卸」。

### P3-1【已证实】`_settle_by_tail` 里给 interrupted 补死证的那一支是死代码

- **位置**：`src/harness/subagent_projection.py:544-545`
- **证据**：尾探只出 done / err / stopped——`child_outcome_from_tail:267-337` 只在 `err` / `done` 之间取，
  `zs.child_outcome:524-534,595-607` 只出 `stopped` / `done` / `err`。`co.get("status")` 永远不是 `interrupted`。
- **后果**：无。
- **修法**：删掉，或注明是形态对齐的防御。

### P3-2【已证实】「尾探的时刻吸收进来，前端算『运行了多久』用得上」与前端不符，且目录在不在时 `lastActive` 行为不一

- **位置**：`src/harness/subagent_projection.py:530-532`；对照 `:501-502`（目录说在跑时提前 return，不吸收）
- **证据**：前端运行时长只取 `t0`——`web/js/harness/capsule/model.js:93`「已运行 secs(now - t0)」、
  `taskpane/model.js:86,161`；`lastActive` 在前端只被 `registry.js:32` 的失联闸读，而失联闸被 `deadEvi` 短路
  （`registry.js:52`）。于是同一条在跑的子代理，目录在时 `lastActive` 停在派发时刻、目录 None 时被尾探推进。
- **后果**：无可见后果；`_is_cur_gen` 对本代条目只看 `t0` 已够。
- **修法**：改注释；两支统一吸不吸收（建议都吸收，`_is_cur_gen` 连 `lastActive` 看只会更宽）。

## 测试与文档问题（T-n，按 P2 口径，不计 P0 / P1）

- **T-1**（`tests/test_zcode_translate.py:992-1020`）：`test_subagent_status_is_read_only_from_the_explicit_field` 钉了
  running / parked / completed / stopped / failed / cancelled / lost / interrupted，没钉目录在跑状态 `waiting` / `blocked`
  出现在事件载荷里时的处置——按现在的实现它们会走 `_subagent_result`（`ok=False, stopped=False`，画成失败）。实测没见到
  这两个值出现在事件里（C 报告只列 running / completed / stopped / failed），基座契约里它们只在目录的 running 项
  （`vendor/zcode/packages/shared/src/zcode-protocol/index.ts:2004`）。建议补一条钉住「要么按在跑、要么写明为什么不认」。
- **T-2**（`tests/test_zcode_translate.py:1929-1950`）：`test_the_runtime_flag_follows_the_base_lifecycle` 没验「reopen 时
  subscribe 抛出」与「`not self.alive` 早退」两条边界——正是 P2-2 的两面。建议各补一条（假客户端让 `session/subscribe`
  抛出，断言标志与锚点；`alive=False` 时推 lifecycle，断言标志不动）。
- **T-3**：没有用例覆盖 P1-1——「目录 None + 子会话上一轮收尾 + 没有 parked 通知」。现有用例从两个方向各自钉住了零件
  （`test_stalled_tail_is_not_a_death_sentence:261-279`：目录在→压尾探、目录不在→按尾探），但没把它们合成「停在半路」
  这一个场景。修 P1-1 时必须补。
- **T-4**（`tests/test_zcode_subagent_catalog.py:285-287`）：`_live(alive=True, busy=False, now=NOW)` 的 `now` 参数留着没用
  （函数体不读它），docstring 还在解释它。删参数。
- **文档**：`docs/规范/工程实现说明.md:1503`「目录说在跑压过前台回执」——见 P2-1；`:1510-1511`「parked 之后的那一轮回复
  不算终局」在目录缺席时不成立——见 P1-1，修代码或改声明二选一。

## 已核查无问题

| 项 | 结论 | 手段自检 |
|---|---|---|
| 目录说在跑时提前 return、不吸收 `lastActive` | 无前端后果（见 P3-2）；`_is_cur_gen` 对本代条目靠 `t0` 已够 | grep 前端全部 `lastActive` 消费点，只剩 `registry.js:32` 一处且被 `deadEvi` 短路 |
| 目录 ended 给不出结论（续派过而没给结束时刻 / 不晚于续派）时往下走成 running | 当前基座不可达：`_page` 把非负 int 的 `endedAt` 原样收，C 报告实测 ended 项带 `endedAt`、lost 的等于 resume 时刻附近 | 读 `_catalog_end:455-472` 与 `zcode_subagent_catalog._page:63-90`；续派失败（回执 error）会走前台回执落 err，不是 running |
| 90 秒缓存 + 目录说在跑压尾探，子代理其实早停了 | 最多 90 秒窗口后翻 tail；子代理真完成时通知回合落库即翻 done。是设计代价，不是缺陷——**除了 parked 那一面**（P1-1） | 推演目录在 / 不在两支的落点，逐支对 `child_outcome` 的四种返回 |
| `fg_final` 的 interrupted 只认 `_RE_CANCEL` | 「Tool execution was interrupted」含 `interrupt`，命中；基座前台子代理随主回合被停时工具块多半不结算，落「前台空闲死证」→ interrupted+deadEvi，口径一致 | 读 `_RE_CANCEL:50`、`_settle_ents:584-588`；主停止 = `turn.completed resultType=cancelled`（C 报告幕 4），busy 落假早于回执落库 |
| ZCode 路径下谁置 `_parked` | 只有 `zcode_subagents._notify_facts` 从库里 `background_notification` 消息给出的 parked 通知；旧转写路径同理。**路径存在但只靠通知落库**——缺口即 P1-1 | 全仓 grep `_parked`，置位点唯一（`subagent_projection.py:440`）；翻译器对后台任务形态 `parked:true` 的事件不置任何记号 |
| 前台空闲死证的误判窗口（刚派出 / 回合间隙 / busy 翻假） | 派发块的 `time.start` 晚于 `turn.started`（模型先响应一次才派发），busy 翻真远早于派发落库；`busy` 翻假发生在 result 帧之后，前台回执先落库；pending 条目（块未结算身份）只出现在主回合忙时。ZCode 基座子代理缺省后台（`zcode_subagents.py:24-27`），前台形态本就少见 | 读 `_zcode_turn_begin:1362-1373`、`_zcode_turn_completed` 的收口顺序；「基座写库晚于 turn.completed」没有实证，写进残余风险 |
| 前端 `deadEvi` 落定后能否翻回 | 能：投影每拍从事实表重建（`_build_ents` 新建 dict、`_new_ent` 初值 running），前端 `_hgRegSync` 每次整条重建 `agents`（`registry.js:258-299`），只有 `stopped` 本地单向保留 | 读 `project:743-764`、`registry.js:258-314` |
| `_zcode_runtime_gone`：`not self.alive` 早退 | 早退时不置位，但那时要么是首次启动（还没有子代理）、要么 `_zcode_drop` 已把 `_proc` 置空（`session.py:1186`）、进程已退（`:3087`）——都走 `proc_alive=False` 的判死路，结论一样 | 读 `_zcode_lifecycle:1401-1415`、`_zcode_drop:1177-1198`、`_proc_exit` |
| `stopping` 就置真、在飞子代理还活几秒 | 语义对：运行时在停，在飞子代理必死（调研 A：runtime 关闭时统一停光后台任务）。子代理恰在这几秒完成 → 子会话终局行 → 下一拍翻 done（上一行已证能翻） | 读 `zcode_translate.py:401-404`、A 报告第 9 条 |
| 缓存作废后 `_cat_asked` 等状态自洽 | `_drop_catalog` 把 `_cat_asked / _cat_ok / _cat_fail` 清零，续上后 `_want_catalog` 的 `not self._cat_asked` 立即为真——不会卡退避；`_cat_bad` 对同一个客户端保留、换客户端才清 | 读 `_catalog_client:443-459`、`_drop_catalog:461-464`、`_want_catalog:495-509`；`test_zcode_subagents_wire.py`「续上之后重新问」钉住了 |
| 缓存签名去掉时间后有没有只靠时间变的状态 | 没有：`_gen_anchor` 每拍在签名比较之前跑（`_max_now_ms` 照常推进）；目录过期按 monotonic 每拍算、`zc.key(cat)` 进签名；子会话尾探 stat 进签名；`_settle_status` / `child_outcome` 都不读 now | 逐个枚举 `refresh` 里读时间的地方（`now_ms:227`、`monotonic:473,490`），都在 `sig == self._sig` 之前执行 |
| 翻译器只认显式 status | 实测取值 running / completed / stopped / failed（C 报告）全部按预期落；重放的旧事件由 `_first_time(eventId)` 去重（`zcode_translate.py:424-439`），不会重发起跑镜像；终态事件单独来时不补发 started、登记表没有它——它已终态，不需要停 | 读 `_on_subagent:794-812`、`_subagent_result`、`note_sub_result:2682-2693`；`waiting/blocked` 见 T-1 |
| `interrupted` 一律带 deadEvi、`_mark_dead` 是唯一出口 | 四处写 interrupted（`_apply_notifies:447-449`、`_catalog_end:467-469`、前台回执 `:510-511`、`_mark_dead`）全带；`lost=True` 只在 `_mark_dead` 与目录 lost 两处。前端 `deadEvi === false` 分支无生产路径，注释自己写明「预留」 | 全仓 grep `interrupted` 的赋值点；读 `registry.js:52-57` |
| `_is_cur_gen` 1 秒容差（进程启动 vs 第一次派发） | 正向够：派发只能在 `_zcode_open` 返回、`alive=True` 之后；反向（锚点晚于派发）见 P2-2 | 读 `_zcode_boot:812-821`、`_zcode_open:831-865` |
| 并发：`_bg_tasks` 读线程写 / HTTP 线程读 | `stop_handles:2166-2169`、`stop_work:2184`、`_bg_tasks_sweep:2786` 都先 `dict(...)` / `list(...)` 快照再迭代；`refresh` 持读模型锁期间**不调** `stop_handles`（`routes.py:1711` 先 refresh 返回，`:1714` 再调）；`_zcode_runtime_gone` 是 bool 赋值、GIL 下原子 | 读 `routes.py:1694-1716`、`session.py:2163-2218` |
| 删掉的 `FRESH_WINDOW_MS` / `STALE_RUN_MS` / `_end_unproven` / `saw_receipt` / `child_fresh` / `now_ms` | 全仓无残留引用：`subagent_readmodel.py` 的 import 与三处调用同步改了；测试里 `now=` 只剩 `_live` 的死参数（T-4） | `git grep` 六个名字在 `src/` 下零命中 |
| 第 24 章其余声明 | 代锚点取晚者（`refresh:258-260`）、活性四键（`_settle_ents:556-559`）、起跑信封带 `exec_id` / `task_id`（`zcode_translate.py:809,850`）、`note_sub_started` 存 `exec_id`（`session.py:2678`）、v4feed 注释——逐条对上 | 逐条读实现行 |
| 测试变异对照是否拿掉修复核心 | `_mutated()` 用 `{**SP.__dict__}` 拷贝当 globals、再 `setattr` 回原模块：变异 `_settle_status` 时它内部按拷贝找原版 `_is_cur_gen` 等（未被变异，正确）；变异 `_is_cur_gen` 时原版 `_settle_status` 按原模块找到变异版。四处对照（停更判死 / 前代死证 / 前台空闲死证 / 只比首派）都正对修复点，且都有「变异未生效即红」的断言 | 读 `test_projection.py:36-51` 与四处调用；没有把对照写成源码字符串比对 |

## 未覆盖范围

- **没有实测**：本轮不起基座、不连真实实例。P1-1 / P2-2 的触发时序（主回合忙时目录请求是否连续 90 秒超时、基座在子代理
  parked 时通知回合延迟多久、`session/subscribe` 是否与发送同队）都只有读码与调研报告依据，没有复现。
- **没在基准镜像上复现那 3 条红**（见「自验基线」）：只核实了失败原因是续会话后多出 `session/setModel` +
  `session/setThoughtLevel`，与交接文档第 23 节的存量欠账描述一致。
- **未运行**：结构守卫 12 份、前端工具链与 node 测试、`test_bg_hold.py` / `test_steer.py`（属 A / C 域）。
- **没逐行读**：`session.py` 里 hold 拆除与停止键的段落、`zcode_subagents.py` 的物化文件部分（`_iso` 以后）、
  `zcode_subagent_catalog.py` 的分页预算（只读了投影会碰的 `_page` / `_merge` / `key`）。
- **没查到**：基座事件载荷里子代理形态 `status` 的类型定义（`session.updated` 的 schema 是宽记录），只能以 C 报告实测
  取值为准——T-1 的 `waiting/blocked` 因此停在存疑。

## 残余风险 / 需用户裁定项

1. **P1-1 的修法方向需用户裁定**：是「目录 None 时后台条目不按尾探落定」（偏「宁跑勿完」，代价是做完的后台子代理在通知
   落库前多挂一会），还是「说在跑的缓存不过期、只在有新事实时失效」（偏「以基座最后一次的话为准」，代价是基座内部登记表
   与实际不符时会一直画在跑——但那种情形基座会报 lifecycle，已被 `runtime_gone` 接住）。
2. **P2-2 的修法需裁定**：清位挪到订阅之前最省事，但会让「订阅失败」的会话以 `alive=True、gone=False` 的姿态留在世上
   （订阅失败本身是存量问题，本轮不扩大）。
3. **基座写库晚于 `turn.completed` 的窗口**（没有实证）：若基座先发回合终态、后把工具块终态刷进库，前台子代理在那一拍会
   闪一下 interrupted+deadEvi，下一拍翻 done。前台形态在 ZCode 基座下缺省不出现（子代理缺省后台），影响面小。
4. **事件载荷里出现 `waiting` / `blocked`**（存疑）：按现在的翻译器会被画成失败。实测没出现、契约里只在目录；留作 T-1。
5. **运行时被卸的判定只认 `unloaded / stopping / faulted` 三种状态**：基座若新增别的「运行时没了」的措辞，这里不认——
   老问题随 `_zcode_lifecycle` 一起存在，不是本轮引入。

## 好活点名

- 判定链四条写成「取第一条命中」的纯函数、`_mark_dead` 单一出口，读起来一眼能对回第 24 章；`_settle_ents` 只给四键活性，
  把「时间」从判定里彻底拿掉（`_settle_status` 签名里没有 `now`）——声明「不按时间猜」在代码结构上成立，不是靠自觉。
- 代锚点取「进程启动与运行时重建里晚的那个」用同一套 `_is_cur_gen` 机制解决「续上之后翻回在跑」，没有引入新状态；
  `test_runtime_unloaded_recomputes_as_if_the_process_died` 带了「没有重建时刻就翻回在跑」的输入对照，证明结论是锚点认的。
- `_catalog_client` 在运行时被卸时作废缓存并把 `_cat_asked` 清零——续上后立即重问、不会卡在退避里；wire 测试把「不问 / 续上
  重新问 / 目录对账给 lost」三拍钉住了。
- `_mutated()` 助手的 globals 拷贝 + `setattr` 回模块的做法让「判定链里函数互相按模块全局名找」这句注释是真的，四处变异
  对照各自对准修复点，且「变异未生效」直接红——这是对照测试该有的样子。
- 前端 `registry.js:53-55` 对 `deadEvi === false` 的分支如实标了「预留、生产路径走不到」，没有假装它在工作。

## 自验基线

- 定点 pytest 五份（`tests/test_projection.py` `test_readmodel_liveness.py` `test_zcode_subagent_catalog.py`
  `test_zcode_subagents_wire.py` `test_zcode_translate.py`，`-p no:cacheprovider`、只设 `PYTHONDONTWRITEBYTECODE=1`）：
  **373 过 / 3 红**。3 红全是续会话对齐模型的存量欠账——`test_start_resumes_a_known_session_with_the_same_mcp_servers`
  （`:1481`）、`test_resuming_aligns_the_model_the_session_selected`（`:1511`）、
  `test_an_unexpected_exit_of_the_base_closes_the_session_and_it_comes_back`，断言的都是 `["session/resume", "session/subscribe"]`
  而实际多出 `session/setModel` + `session/setThoughtLevel`；与判定链 / 读模型 / 翻译器子代理段无关。
- 只读探针 `D:\AI_PROJECT\test\audit_b_status_probe.py`（工程外；`PYTHONDONTWRITEBYTECODE=1`，直接调 `project()` 七组输入，
  不写盘、不碰会话库）：输出见 P1-1 / P2-1 的证据段，与读码结论一致。
- 未运行：结构守卫、前端 node、全量。

## 整改情况

主会话整改，源码与测试的改动留在工作区。P1-1 的修法方向是主会话定的（用户尚未裁定），汇报里明说、用户验收可改：

- **P1-1 已修**，取「目录缺席时后台条目不按尾探落定」——与阶段 2「不猜、以基座为准」同口径。`subagent_readmodel.refresh`
  的活性多带一个 `zcode`（会话接的是基座），`_settle_ents` 透传；`_settle_status` 对带 `zcode` 的后台条目在第 3、4 条
  上跳过 `_settle_by_tail`（两个面都改）。没取第二种（说在跑的缓存不过期）：它只在「缓存说在跑」时有用，目录从没
  问到过的那一拍照样落 done。
- **P2-1 已修**：`_settle_status` docstring 第 1 条与《实现说明》第 24 章第 1 条改成「启程确认不算终态；目录说在跑
  时其余按在跑，带结论的回执到了按回执」，代码不动。
- **P2-2 已修**：`_zcode_open` 的清位与记锚点挪到两条建会话路径汇合之后、`session/subscribe` 之前，`_zcode_lifecycle`
  的注释同步。没取「reopen 失败摘掉 `_zc`」：订阅失败本身是存量问题，不在本轮扩大。
- **P3-1 已修**：`_settle_by_tail` 里给 interrupted 补死证的那一支删掉。
- **P3-2 已修**：目录说在跑的那一支也吸收 `lastActive`，注释改成实情（前端算运行时长只看 `t0`）。
- **T-1 已补**：`_on_subagent` 认 `waiting` / `blocked` 为在跑，用例钉住。
- **T-2 已补**：`test_the_runtime_flag_follows_the_base_lifecycle` 追加「reopen 时 subscribe 抛出，标志照样清回、锚点
  照记」与「会话不在运行时通知早退、标志不动」。
- **T-3 已补**：`test_projection.py::test_stalled_tail_is_not_a_death_sentence` 追加「目录缺席 + 子会话上一轮收尾 →
  running」「进程不在 + 同输入 → interrupted + lost + 死证」，带拿掉修复的变异对照；
  `test_a_subagent_the_runtime_forgot_is_lost_by_the_catalog` 的对照组期望同步成 running。
- **T-4 已修**：`_live` 删掉死参数 `now`。
- **文档**：《实现说明》第 24 章第 1、3、4 条与「代锚点」「翻译器只认显式字段」三处声明同步，新增一条「换过基座的
  会话里后台条目的终局只认基座的三样」。

定点：`test_projection.py`、`test_zcode_subagents_wire.py`、`test_zcode_subagent_catalog.py`、
`test_readmodel_liveness.py` 全绿；`test_zcode_translate.py` 205 过 / 3 红（同上的存量欠账）。
