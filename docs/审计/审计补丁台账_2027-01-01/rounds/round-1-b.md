# 对抗审计报告（第 1 轮 · B 域）：工作区，相对 `1c7f9c5d`（v4.2.0-a021）

- **git 版本**：`1c7f9c5d`（v4.2.0-a021）之后的工作区未提交改动——「投影分层 + 直达取页 + 导轨两条」
- **审计日期**：2027-01-02
- **行号基准**：工作区，相对 `1c7f9c5d`。本域文件：`src/eventlog/journal.py`、`src/eventlog/store.py`、`src/eventlog/log.py`、
  `src/harness/v4hub.py`、`src/harness/routes.py`、`src/harness/v4rebuild.py`；依赖只读：`src/harness/v4freeze.py`（新）、
  `src/harness/v4feed.py`、`web/js/harness/v4store.js`（`/v4/older` 契约）
- **审计方法**：逐块读 diff + 沿调用链读调用方 + 18 条行为探针（隔离闸门生效，产物落工程内 `.temp/audit_r1/b/`）+
  名字可见性反射探针（带变异自检）+ 定点 pytest 六份 176 过。只审不改。
- **范围**：B 冷建续放 / 日志位置表 / 保留窗 / 路由。A、C 两域只读到能回答本域问题的深度。

## 结论

**有条件 PASS**：P0 = 0、P1 = 0、**P2 = 4**、P3 = 5、**T（测试与文档，按 P2 报）= 4**。

主链（续放接得上就只放冻结点之后、接不上回整份重放并把位置表补齐；读坏 → 路由层在锁外请注册表重建；对账换代那一拍的
计数退还与游标交接）经探针实证成立，没有丢数据、没有把历史弄错的路径。四条 P2 都是「正常路径能用、特定场景下声明
与实现对不上」：保留窗字节硬上限在折叠发生过之后失效（账少记）、日志写失败时的估算按字符不按字节、冻结区索引自洽但
续放接不上时冷建跳过了尾部先行、`fillGap` 对 `broken` 的处理与路由说明不符（瞬态）。不阻塞验收，建议修。

## 发现明细

### P2-1【已证实】折叠过的事件被逐出时按原始大小摘账，字节账少记、8MB 硬上限在折叠发生过的会话里失效

- **位置**：`src/eventlog/store.py:306-309`（`append` 窗满摘账）、`:345`（`_cap_bytes` 摘账）、`:409-413`（`_maybe_compact`
  折叠后只减 `_bytes`、不改 `_wlen`）
- **证据**：`_maybe_compact` 就地把旧回合的大 `cli_stream` 折小，`self._bytes = max(0, self._bytes - saved)`，但 `_wlen[i]`
  仍是原大小。那条之后被挤出去（deque 满或 `_cap_bytes`）时 `self._bytes -= self._wlen[0]` 按原大小减。探针
  `test_the_byte_ceiling_is_defeated_after_folds_evict`：六回合各一条 1.8MB 中文 cli_stream（每回合开头折上一条，折叠 5 次），
  再追加六条折不动的 raw → `turn_started`：**账 7.20MB、窗真实 10.81MB、`byte_dropped=4` 就停了**；对照（不折叠的同样内容）
  账 7.20MB = 真实 7.20MB。小样本 `test_a_folded_event_leaves_its_old_size_on_the_ledger…`：折一条再逐出，`_bytes=258`、
  `sum(_wlen)=1254`、真实 1254——既有用例 `test_byte_account_drops_what_the_full_window_evicts` 钉的 `_bytes == sum(_wlen)`
  只在没折叠过时成立。
- **后果**：折叠在重度会话里是常态（窗超 1.5MB、新回合开始就折），正是硬上限要管的那类会话；之后保留窗的真实大小
  可以超 8MB（少记量 = 每条被折叠又逐出的事件原大小减折叠后大小，随会话累加），`stats()["bytes"]` 也偏低。注释
  `store.py:307-308`「它的字节从账上摘掉——账只增不减的话硬上限会被高估的账误触发」声明账是准的，折叠路径上不准。
- **修法**：`_maybe_compact` 折叠某条后同步把 `_wlen` 里那条改成折叠后的字节数（按 `zip(self._events, self._wlen)`
  的下标改，或折叠后重新 `len(json.dumps(env, separators=(",",":")) + 1)`）；顺手把 `_fold_text` 返回的 `drop` 改成实际省下的量
  （现在返回原文全长，每条多减约 1.3KB——存量口径，折叠后 `_bytes=364` 而真实 1706）。补一条「折叠 + 逐出」用例（见 T-2）。

### P2-2【已证实】日志写不成的条目按字符数估算入账，中文内容只记了真实字节的三分之一

- **位置**：`src/eventlog/store.py:315-323`（`append` 里 `journal.append` 返回 None 的分支）
- **证据**：`written = len(_json.dumps(env, ensure_ascii=False))`——是字符数，不是 UTF-8 字节数。探针
  `test_estimate_when_the_journal_is_down_counts_chars_not_bytes`：关停日志后追加十条 30 万字节的事件，**账 1.00MB、真实
  3.00MB、比值 3.00**；同内容在日志正常时账 3001321 = 真实 3001321。估算式本身是存量，但这一批把它存进 `_wlen` 并当作
  字节硬上限的判据，不准就有了后果。
- **后果**：日志写失败（盘满、文件句柄出问题——恰是最该省内存的时候）之后，中文重的会话要涨到约 24MB 真实字节才会触发
  8MB 硬上限。ASCII 重的反过来略高估。只在日志写失败这条路上。
- **修法**：`written = len(_json.dumps(env, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1`（与
  `journal.append` 落盘的字节同一口径）。

### P2-3【推演】冻结区索引自洽但续放接不上时，冷建跳过了「尾部先行」、同步整份重放或整份合成

- **位置**：`src/harness/v4rebuild.py:382-384`（`_needs_tail_first` 见 `frozen_ready` 即返回 False）、`:166-176`
  （`frozen_ready` 只看索引：读得出、代际一致、带冻结点）、`:218-224`（`rebuild_main`：`_resume_frozen` 回 None 后
  走 `journal_plan`）、`src/harness/v4hub.py:214-221`（`v4_main_feed` 先问 `_needs_tail_first` 再同步 `rebuild_main`）
- **证据**：`frozen_ready` 与 `_resume_frozen` 的判据不等——后者还要 `read_from` 成功、冻结点那条事件在位、之后逐条连续
  到文件尾、不落后水位。两者之间那段缝里，`_needs_tail_first` 已经答了「不走尾部先行」，`rebuild_main` 接不上就同步整份走。
  探针 `test_resume_frozen_returns_none_for_behind…` 实证了 behind 时 `_resume_frozen` 回 None、`rebuild_main` 落到
  `journal_plan`（整份扫描）。
- **触发条件链**：(1) 会话已建出冻结区（正常使用即有）；(2) 盘满 → `journal.append` 写失败（`_last_seq` 已发号、文件没那条
  或残行）；(3) 主 feed 被回收（5 分钟无订阅无落账）；(4) 用户切回 → `_needs_tail_first` 因 `frozen_ready` 为真返回 False →
  `rebuild_main` → `_resume_frozen` 回 None（behind / seq 对不上）→ `journal_plan` → `write_failed` → 历史全走转写合成，
  **同步**做完才出首屏。这一批之前同样的盘满之后 `_needs_tail_first` 按日志大小会返回 True，首屏先给尾部。
- **后果**：大会话（转写几十 MB）在盘满之后切回来，首屏要等几秒整份合成，而不是尾部先行的亚秒；没丢数据，是慢。
- **修法**：需用户裁定。两个方向：① `_needs_tail_first` 的短路条件提到与续放同强（多读一行核对冻结点那条事件的 seq，
  代价一次小读）；② `v4_main_feed` 在 `rebuild_main` 续放失败、且日志 / 转写够大时退回 `_cold_tail_first`（要在同步路径
  里再分叉，改动面大一些）。

### P2-4【已证实】`/v4/older` 的 `broken` 约定只对 `loadOlder` / `loadPage` 成立，`fillGap` 对空页是「合上缺口」

- **位置**：`src/harness/routes.py:893`（说明：「前端照『没取到』停在这一页」，只点名 `loadPage` / `loadOlder`）；
  `web/js/harness/v4store.js:497-529`（`fillGap`：「没取到行也算合上」）
- **证据**：读坏时服务端回 `{ok: True, broken: True, rows: [], more: False}`。`loadOlder`（:413）空页 → `more=false` 停住、
  `loadPage`（:479）`add` 为空 → 回 false，两条符合说明；`fillGap`（:508-510）拿到 `ok` 的空页 → 先 `snap.gaps` 里把这道
  缺口摘掉，再 `add.length` 为空不插行 → 缺口条消失、两侧直接相邻。
- **后果**：冻结区某块读坏 + 用户点缺口条（或滚近它）→ 缺口条没了、被切开的两截并排画出来（与「缺口两侧同一个回合不
  并成一个单元」的定稿相反）；同一拍 `/v4/older` 已 `v4_invalidate_main`，订阅循环下一拍对账（≤5 秒）重发整窗快照，
  `this.snap = f.snapshot` 整个换掉，视图回到窗里——所以是 ≤5 秒的瞬态，不是永久。
- **修法**：`fillGap` 里把「`j.ok && !rows.length && !j.more && j.broken`」或干脆 `j.broken` 当没取到——不动 `snap.gaps`、
  回 false（等对账重发快照）。文件在 C 域，锚在路由说明；或路由说明改准「`fillGap` 例外」。

### P3-1【已证实】`WINDOW_BYTES_MAX` 与 `_cap_bytes` 的注释说「越窗订阅者照旧走整窗快照（floor_seq 同步推进）」，store 的 `floor_seq` 没有读方

- **位置**：`src/eventlog/store.py:96-98`、`:338-340`；另 `:147`「`byte_dropped`（stats/测试观测）」而 `stats()` 不含它
- **证据**：`grep` 全 `src/`：`log.floor_seq` 门面没有调用方；v4 SSE 续传走 `V4Feed` 自己的帧缓存与 `_floor_seq`（`v4feed.py:2026-2081`），
  与 store 的 deque 无关；store 保留窗唯一的读者是 lanzi 机器人的 `get_events_after` 轮询，它没有快照路。
- **后果**：无行为变化；注释描述了一个没接上的机制，下一轮读的人会以为 v4 订阅者靠它自愈。
- **修法**：注释改成「floor 跟着推进（给 `events_after` 的轮询者）」；`byte_dropped` 要么进 `stats()` 要么注释去掉 stats。

### P3-2【已证实】`_resume_frozen` 不查 `_broken` / `.void`，与 docstring「与 journal_plan 同口径」不完全一致

- **位置**：`src/harness/v4rebuild.py:182-183`（声明）、`:185-203`（实现）
- **证据**：探针 `test_resume_frozen_ignores_a_journal_marked_write_failed`：`j._broken = True` 而文件完好 → `journal_plan`
  判 `write_failed` 整份不信，`_resume_frozen` 照样接上（252 条）；`live_tail=True` 且文件尾缺一条时 `_resume_frozen` 放行
  （末号 420 < 水位 421）而 `journal_plan(live_tail=True)` 拒绝。实际上安全：seq 逐条连续的检查比 `_broken` 严，文件真坏了
  它自己回 None；`live_tail=True` 与冻结区并存不可达（尾部先行被跳过才有冻结区）。只是声明过了头。
- **后果**：无。
- **修法**：`_resume_frozen` 开头加 `if getattr(j, "_broken", False) or void: return None`（几行，让声明成立），或把 docstring
  改成「behind 的口径与 journal_plan 同；`_broken` 靠 seq 连续性兜」。

### P3-3【已证实】删会话不清冻结区索引的临时文件 `.frozen.json.tmp`

- **位置**：`src/eventlog/store.py:64`（glob 名单）、`:71-74`（`left` 只查 `*.jsonl`）
- **证据**：`Frozen._write_idx`（`v4freeze.py:272-276`）先写 `idx_path + ".tmp"` 再原子替换，崩在替换之前留下 `.tmp`。
  `drop_journal` 的名单是 `*.jsonl / *.jsonl.void / *.frozen.bin / `.frozen.json`，匹配不到 `.frozen.json.tmp`。探针
  `test_drop_journal_leaves_a_crashed_index_tmp_behind`：造一个 `.tmp` 再 `drop_journal` → 它还在（探针自己清掉了）。
  `Frozen.create` / `drop` 倒会顺手删它，所以只有「崩 + 删会话」这一路漏。
- **后果**：数据目录里留一个小孤儿文件；`left` 的告警也看不见它。
- **修法**：名单加 `"%s.*.frozen.json.tmp"`；`left` 的检查把冻结区两种也带上。

### P3-4【已证实】`frozen_ready` 与 `_journal_path` 穿透门面摸 `store.journal.path`

- **位置**：`src/harness/v4rebuild.py:169-173`（新）、`src/harness/v4feed.py:2129-2131`（新）；存量同写法 `v4rebuild.py:276`
- **证据**：`getattr(getattr(st, "store", None), "journal", None)` → `.path`。不是 import（守卫 `test_no_deep_import` 只看 import），
  但交接文档说「跨域只经门面方法」；位置表四个方法确实都走了门面，只有取路径这一处没走。
- **后果**：无行为变化；门面内部结构多两处被外面摸。
- **修法**：`SessionEventLog` 加 `journal_path()`，三处改用它。

### P3-5【已证实】`WINDOW_BYTES_MAX` 的注释把「单个回合就很大」列进硬上限兜底的范围，实际当前回合不丢

- **位置**：`src/eventlog/store.py:96-97`
- **证据**：探针 `test_cap_bytes_keeps_the_running_turn_even_if_it_alone_is_huge`：单回合 9.83MB → `byte_dropped=0`、
  `floor_seq` 不动。注释后半句「当前回合的不丢」是对的，前半句「单个回合就很大由它兜底」要等下一回合开始才成立。
  交接文档「保留窗的字节硬上限不是投影内存的硬界」已如实声明。
- **后果**：无。
- **修法**：注释改成「当前回合自己超限时等它收口、下一回合开始再丢」。

### T-1【已证实】既有用例断言的字段名在源码里不存在，断言是空的

- **位置**：`tests/test_v4freeze.py:830`——`assert all("_wbytes" not in e for e in st2.events_after(0))`
- **证据**：`grep _wbytes src/` 为空（deque 叫 `_wlen`，信封上折叠后的大小叫 `folded_bytes`）。真有人把 `_wlen` 写到信封上
  这句照旧绿。
- **后果**：测试侧；「信封不带账本私有字段」这条没有量具。
- **修法**：改成断言真实的（如事件键集合里没有 `_wlen` / `wlen`），或比对 `journal.append` 落盘的行与 `events_after` 给的
  信封序列化结果相等。

### T-2【已证实】没有用例走「折叠 + 逐出」这条字节账的路

- **位置**：`tests/test_v4freeze.py:804-830`（用 raw，折不動）、`:833-842`（小事件，不折叠）
- **证据**：P2-1 正是这条路；两份既有用例一条用折不动的 raw、一条不到折叠阈值，都碰不到 `_wlen` 与折叠的交错。
- **修法**：补一条：>4KB 的旧回合 cli_stream + `turn_started`（折叠）+ 逐出 → `assert st._bytes == sum(st._wlen)`。

### T-3【已证实】交接文档写的 `_wbytes` 与代码的 `_wlen` 对不上

- **位置**：`docs/交接_投影分层与直达取页_改动与功能清单_2027-01-01.md:99`
- **修法**：文档改名。

### T-4【已证实】交接文档对「对账端到端为什么钉不住换代那一拍」的解释与现行代码不符

- **位置**：同上文档「阶段 G」末条（:146）——「换成新实例之后旧游标必然低于它帧缓存里最老一条，循环随即走『越窗补快照』」
- **证据**：探针 `test_after_a_swapped_recheck_the_cursor_follows_and_no_resnapshot_follows`：`_v4_main_recheck` 换代后
  `sent` 接上新快照的游标，`poll(sent)=None`、`can_resume(sent)=True`——不走越窗。越窗只在回调炸了、游标没接上时兜底
  （另一条探针）。`TestRecheck` 两条路都过，所以它分不清哪条发的第二份，但它的用途（对账整条失效就红）成立。
- **修法**：文档那句改成「两条路都能发出第二份，端到端分不清；换代那一拍由函数级用例钉」。

## 已核查无问题

| 项 | 结论 | 怎么核的 |
|---|---|---|
| `_resume_frozen` 回 None 时位置表被换成索引那份——会丢吗 | 不丢。`rebuild_main` 回 None 后必走 `journal_plan` → `scan()`，把全文件的回合起点都记上；且 `read_from` 紧跟 `set_marks`，冻结点之后的当场补齐，索引那份只是子集 | 探针：回 None 后 72 条（索引 43 + 路上 29），整份重放后 120 = 全部起点；接得上时 72 条、冻结点之前 48 个不在（设计使然：之后的冻结点只会落在热区） |
| 位置表顺序 | 整份重放后表不再按 seq 升序（冻结点之前的由 `scan` 补在表尾）。索引只存冻结点之后、过滤后升序；`offset_of` 线性找首个匹配、seq 唯一——顺序不影响行为 | 探针输出 + 读 `_freeze_step` 的过滤（`v4feed.py:2255`） |
| `scan` / `read_from` / 写入路 `mark` 三条路记的位置一致吗 | 全同（16/16/16） | 探针 `test_scan_and_read_from_record_the_same_positions` |
| 同一号两条读路交错只记一次 | 成立（scan 后再 read_from 条数不变） | 同上 |
| `_pos` 在 `O_APPEND` 下按文件大小算 | 句柄关掉重开后新回合起点记在重开前的文件大小（9092），`read_from` 读到它自己那一行 | 探针 `test_mark_position_is_right_after_the_handle_is_reopened` |
| `read_from` 读到半行 / 偏移落在行中间 | 半行跳过、不记位置；偏移落在行中间 → 续放回 None | 探针 `test_read_from_skips_a_torn_tail…`、`test_resume_frozen_with_an_offset_inside_a_line_is_refused` |
| 换代（`bump_epoch` / `_void_old_journal`）后旧位置表 | 两处都 `_wlen.clear()`；旧代文件改名后同名新文件的 seq 严格大于旧号，过期条目查不到 | 读码 `store.py:523-527 / 571-575`、`:529-575` |
| `MARK_TYPES` 选 `turn_started` / `user_echo` 对不对 | 真实会话 `turn_started` 先于 `user_echo`（`session.py:1986-1998`），都在回合边界 | 读码 |
| 续放接得上时只放冻结点之后、不扫日志、页与实时那份逐行相等 | 252 / 420 条，不调 `journal_scan` | 探针 + 既有 `test_cold_build_resumes…` |
| `_cap_bytes` 与 `_maybe_compact` 的先后 | 先折后丢；当前回合不丢；`floor_seq` 跟着推进 | 读码 `store.py:328-330`、探针 |
| `_wlen` 与 `_events` 的对齐（append 内） | 先按窗满摘 `_wlen[0]` 再 append；`_wlen.append` 紧跟 `journal.append`，都在 `_maybe_compact` / `_cap_bytes` 之前；`retention=1` 时 `len>1` 不进循环 | 读码 `store.py:302-335` |
| `_v4_main_recheck` 换代：计数退还与游标 | `acquire=True` +1 归新实例、旧的 `sub_release`、`cell["feed"]` 换新、`sent` 接新快照；下一拍不走越窗 | 探针 `test_after_a_swapped_recheck…` |
| `_v4_main_recheck` 回调炸 | 异常穿出去被循环吞；`cell["feed"]` 已是新（带着计数）、旧的已退；循环用旧游标 `poll=None`、`can_resume=False` → 越窗补快照自愈 | 探针 `test_recheck_releases_the_old_feed_even_if_the_snapshot_call_blows_up` |
| `frozen_broken` 那一拍：摘注册表在投影锁外、同拍按换代处理 | `older_page` 在锁内 `_frozen_fail` 只标坏；`/v4/older` 放锁后 `v4_invalidate_main`；对账 `cell["recheck"]=0.0` 越过间隔 | 读码 + 真实链路探针 |
| 读坏之后谁请重建（真实注册表） | `/v4/older` 坏页 → `_main_feeds` 里没了 → 对账 `v4_main_feed(acquire=True)` 真建出好的那份（冻结区重建 2 块、索引不再标坏）→ 快照来自新实例 | 探针 `test_broken_page_really_retires…`（真 `v4hub`，只换 `_get_or_create` / `_warm_old_session`） |
| `/v4/older` 参数边界 | `limit` -5→1、1e8→200、abc→60、0→60、200→200、201→200；`before` 0→400；`tailOnly` 与 feed 不对回 `stale` | 探针 `test_older_route_limit_edges` |
| 宽限 900 → 300 的几处用法 | 四处都在 `v4_reap_idle`（主 feed 候选、二次校验、零产出临时 feed 两处），都该跟着变；重连宽限 120 不动；子 feed 600 不动 | 读码 `v4hub.py:896-935`；探针 4 分钟不收、6 分钟收 |
| 「搬出去的名字」 | 九个模块 207 个模块级函数，函数树里引用的全局名全部在模块级或 builtins 可见 | 反射探针（symtable 递归 + 嵌套作用域局部名排除）；变异自检：抹掉 `_v4_main_recheck` 的 `from . import v4hub` → 探针报 `v4hub`、运行期 `NameError` |
| 跨域边界 | harness 没有 import `eventlog.journal`；位置表四个方法全走 `SessionEventLog` 门面；`routes` 与 `v4hub` 互引只在函数内 | grep |
| 回收 → 冷建续放链 | 5 分钟回收后切回：续放接得上，不整份扫 | 探针 `test_reap_after_a_long_idle_then_cold_build_resumes` |
| `drop_journal` 带走冻结区 | `.frozen.bin` / `.frozen.json` 删掉（`.tmp` 除外，见 P3-3） | 既有用例 + 探针 |
| 对账与「越窗补快照」的主次 | 对账那一拍是主（游标接上、不走越窗）；越窗只在游标没接上时兜底——循环里注释没说反 | 探针两条对照 |

## 未覆盖范围

- A 域内部（`v4feed` 的冻结步、游离行、迟到事件、`_page` 合并取页、`v4proto` 的刻度账）只作依赖读，没按 A 的标准审。
- C 域前端除 `/v4/older` 契约外的部分（`jumpTo` 排队、`GapBar`、`buildUnits`、导轨两条）。
- 后台全量建（`_start_full_build` / `_swap_full`）与冻结区并存的情形只推演没探（按判据不可达）。
- `read_from` 与并发 `journal.append` 的竞窗（没拿 `journal._lock`，可能读到半行 → 回整份重放，是代价不是损坏）——
  `scan()` 存量同样不拿锁，没量概率。
- 两个 `Frozen` 对象指向同一对文件（被回收的旧 feed 有在途 ingest + 新 feed）时 `truncate` 可能截掉对方刚写的块——
  需要回收后还有在途 ingest，没观察到，列残余风险。
- 真机：SSE 在负载下的时延、真实内存数、盘满的真实表现、Windows 下文件占用导致的删除失败。
- 结构守卫十份（`test_core_plugin` … `test_role_degrade`）、`tests/js/*`、`test_big_session.py`、
  `test_regression_isolated.py` 未运行（本批没动导入 / 路由注册；交接文档自测栏记了它们跑绿，本轮没复核）。

## 残余风险 / 未竟事项

- P2-3 的修法要用户裁定方向（短路条件加强 vs 同步路径里退回尾部先行）。
- `read_from` 要不要拿 `journal._lock`：拿了消掉半行竞窗但写线程会被一次大读拖住；不拿就是现状（代价是慢一次）。需裁定。
- `_v4_main_recheck` 在 `_tail_give_up` 置位期间（后台全量三次失败）会同步整份建、SSE 线程期间无心跳；存量路径，这一批
  把读坏重建也接到它上面，量没变。
- 本轮一处过程偏差：为了改自己的探针文件在 Bash 里用了一次 heredoc（指令要求探针一律用写文件方式）；只动了
  `.temp/audit_r1/b/probe_behav.py`，没碰任何被测对象，之后全用 Write / Edit。

## 自验基线

- **探针**（`tests/test_zz_audit_r1_b.py` 装入 `.temp/audit_r1/b/probe_behav.py`，conftest 隔离闸门 autouse；跑完已删
  `tests/` 下的入口，探针源留在 `.temp/audit_r1/b/`）：**18 过**。每条断言都先跑出实际值再写（五条第一遍红是我的
  假设错，逐条定性后改准——其中「接不上回 None 后位置表是 72 条不是 43 条」「换代后不走越窗」两条推翻了我原先的怀疑）。
- **隔离自证**（`probe_isolation.py`，被测进程自己报）：`DATA_DIR` / `STATE_DIR` / `_JOURNAL_DIR` / `_WSEQ_DIR` 全在
  `D:\AI_PROJECT\frontend-console\.temp\fc_test_state_<进程号>\data` 之下、D 盘、工程内 `.temp`；C 盘用户目录下没有探针的
  sid 文件。探针写出的日志、冻结区、wseq 都落在那里。
- **名字可见性**：`probe_names.py` 九个模块 0 处；`probe_names_mut.py` 变异自检过（探针报 `v4hub`，变异体运行期 `NameError`）。
- **定点 pytest**：`tests/test_v4freeze.py tests/test_v4_older.py tests/test_eventlog.py tests/test_mem_reap.py
  tests/test_v4stream.py tests/test_v4rebuild.py` → **176 过**，15 秒（`PYTHONDONTWRITEBYTECODE=1`、`-p no:cacheprovider`，
  不设 `FC_TEST_TMP` / `TEMP` / `TMP`、不传 `--basetemp`）。
- **未运行**：全量、`test_regression_isolated.py`、`test_big_session.py`、node 测试、结构守卫十份。
- **空结果自检**：名字探针拿历史缺陷的形态（抹掉函数内 import）试过会报；字节账探针有不折叠的对照（账与窗平行）证明
  「不平行」是折叠带来的而不是探针写错；续放探针既有「接得上」也有「接不上」两头；真实链路探针先用好页确认注册表没被动、
  再弄坏块。

## 好活点名

- `_v4_main_recheck` 把出快照的回调当参数传进来、配函数级 + 真订阅循环两层用例——两层各抓过一个真缺陷（函数里的名字导不到、
  调用处少传回调），历史失败模式（顺序依赖被外层 except 吞）这一批真的被堵住了。
- 读坏 → 标坏不碰注册表 → 路由层在锁外请重建：锁序（注册表锁会进投影锁，不能反过来）在三条路上都守住，真注册表探针走通。
- `_resume_frozen` 的 seq 逐条连续检查比 `_broken` 标志严——文件真坏了它自己回 None，不靠标志也安全（P3-2 只是声明过头）。
- 交接文档如实写了「整份重放只对新建投影成立」「游离行永远游离」「字节硬上限不是内存硬界」这些限制，没有把已知限制写成功能。
- 续放不整份扫日志实测成立（252 / 420），`frozen_ready` 的短路确实免掉了「先给尾部再整窗换上来」的白折腾。

---

## 整改情况（主会话，2027-01-02）

整改后的定点：读改动源码的 pytest 十份（`test_v4freeze` / `test_v4_older` / `test_v4_tail_first` / `test_v4_unify` /
`test_eventlog` / `test_mem_reap` / `test_v4stream` / `test_v4rebuild` / `test_v4proto` / `test_v4feed`）437 过（含 14 个
subtests）；沙箱变异每个修复点各一个变异全必红、还原后基线绿。

| 条目 | 处置 | 怎么改的 | 量具 |
|---|---|---|---|
| P2-1 | **已修** | `SessionEventStore._measure(env)`（UTF-8 字节 + 1，与 `journal.append` 落盘同口径）；`_maybe_compact` 折叠某条后同步把 `_wlen[i]` 改成折叠后的大小、`_bytes` 按实际省下的量减 | `test_a_folded_event_is_debited_by_its_folded_size_when_it_leaves`（折一条再逐出：`_bytes == sum(_wlen)`）；变异 `fold_no_debit` 必红 |
| P2-2 | **已修** | `append` 里日志写不成的分支改用 `_measure`（字节，不再按字符数） | 同上用例与 `test_byte_account_drops_what_the_full_window_evicts` |
| P2-3 | **已修，取①的轻量版** | `_needs_tail_first`（`v4rebuild.py:386`）的短路多一个条件：`SessionEventLog.journal_tail_seq()`（新门面，读日志末尾 256KB 里最后一条完整行的序号）要等于账本水位——盘满写失败时文件尾没有那条，照旧看日志大小走尾部先行。审计说的缝里只补了「写失败」这一条最常见的；文件中段损坏而尾部完好的情形仍会同步整份（极少见，如实记） | `test_frozen_ready_skips_tail_first` 补「日志落后水位 → True、追平 → False」；变异 `tail_first_ignores_tail`（短路不看日志尾）与 `tail_first_despite_frozen`（整个短路拿掉）各必红 |
| P2-4 | **已修（文件在 C 域）** | `v4store.fillGap`：`j.broken` 当没取到——不动 `snap.gaps`、不通知、回 false，等对账那一拍重发整窗快照；路由说明不用改（三条取页路现在都对得上） | `tests/js/v4-jump.test.mjs`「填缺口：读到坏的那一页（broken）不动缺口」+ 变异对照「坏页也当到头了合上」 |
| P3-1 | 已修 | `WINDOW_BYTES_MAX` / `_cap_bytes` 的注释改成「floor 跟着推进（给 `events_after` 的轮询者）」；`byte_dropped` 的注释去掉 stats | — |
| P3-2 | **已修** | `_resume_frozen` 拿到冻结区之后查日志的 `_broken` 标志，标了就回 None。端到端上 `journal_plan` 在更前面就把写坏的日志判成不可信、改走转写合成，走不到这一层——所以用例是函数级的 | `test_resume_frozen_refuses_a_journal_marked_write_failed`；变异 `resume_ignores_broken` 必红 |
| P3-3 | **已修** | `drop_journal` 的名单收成 `pats`、加 `"%s.*.frozen.json.tmp"`；`left` 按 `pats` 查 | `test_dropping_the_session_journal_drops_the_frozen_area_too` 补 `.tmp`；变异 `drop_keeps_tmp` 必红 |
| P3-4 | **已修** | `SessionEventLog.journal_path()` 门面；`v4rebuild.frozen_ready` 与 `v4feed._journal_path` 改用它。两处都保留 `getattr` 防御——既有测试里有不带 `journal_path` 的假账本，直接调门面会红五条 | 既有 `test_v4rebuild` / `test_v4freeze` |
| P3-5 | 已修 | 注释改成「当前回合自己超限时等它收口、下一回合开始再丢」 | — |
| T-1 | 已修 | 断言改成 `all(not k.startswith("_") ...)`，真有人把 `_wlen` 写到信封上会红 | `test_byte_account_drops_what_the_full_window_evicts` |
| T-2 | 已修 | 见 P2-1 的量具 | — |
| T-3 / T-4 | 已修（文档） | 交接文档 `_wbytes` 改成 `_wlen`；对账端到端那句改成「两条路都能发出第二份，端到端分不清；换代那一拍由函数级用例钉」；变异脚本里同一句注释一并改准 | — |

未修、交用户裁定：`read_from` 要不要拿 `journal._lock`（拿了消掉半行竞窗但写线程会被一次大读拖住）——保持现状。
