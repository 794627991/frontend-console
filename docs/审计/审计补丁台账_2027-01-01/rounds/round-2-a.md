# 对抗审计复审报告（第 2 轮 · 域 A 复审）：工作区 `1c7f9c5d` 之后（v4.2.0-a021）

- **轮次**：第 2 轮 · 域 A「冻结区与投影分层」复审——只复审第 1 轮各条的修复、修复触到的调用方、整改新补的测试；不扩大范围。
- **git 版本**：`1c7f9c5d`（v4.2.0-a021 流式重复根治 + 容量卡速度块重做 + 接管并行会话三批 + 隔离套件量具修复）
- **审计日期**：2027-01-02
- **行号基准**：工作区，相对 `1c7f9c5d`。涉及文件：`src/harness/v4freeze.py`（新文件，未跟踪，`_VERSION = 3`）、`src/harness/v4feed.py`、
  `src/harness/v4proto.py`、`tests/test_v4freeze.py`（新文件，未跟踪，47 条）；只读核对：`src/harness/v4rebuild.py`、`src/harness/routes.py`、
  `web/js/harness/flow/railmodel.js`、`web/js/harness/flow/convmodel.js`。本轮没有改动任何源码 / 测试 / 文档（`src/` `tests/` `web/` 下没有比本轮
  开工更新的文件），只写本报告与 `.temp/audit_r2/a/` 下的探针。
- **审计方法**：重读整改后的代码（不读回执定结论）；重跑第 1 轮探针 1～4 的场景并按任务往前推一步（续放之后再冻一块、第三次冷建、第二次切点前
  再造游离行、旧版本索引、`hot_first=0` 的外部改坏索引、整批索引写失败、`write_loose` 失败、标坏之后经投影再冻）；按「冻结 → 实时路又结算 →
  再冻 → 再冷建」链路逐键比账（均匀与不均匀用量、带子代理 tokens）；沿调用链核读 `_hot_first` 的五处（`_cut_row` / `older_page` / `_page` /
  `_meta` / `_touched_loose`）与 `_usage_note` 的累加覆盖面；在工程内 `.temp` 的沙箱副本上独立做 16 个变异 + 3 个覆盖缺口的手段自检，并用主会话
  的沙箱变异脚本复跑本轮没覆盖的 12 个变异点；定点 pytest + 三个守卫。
- **范围**：第 1 轮 P1-1 / P1-2 / P2-1 / P2-2 / P3-1～P3-5 / T-1～T-4 / S-3 的修复；未修交裁定的 P3-3、S-1 / S-2 / S-4 只核「未修」的说明是否属实。

## 结论

**P0 = 0，P1 = 0，P2 = 1，P3 = 2，T = 2，存疑 = 0。有条件 PASS。**

第 1 轮两条 P1、两条 P2 都真修好了，修复本身没有带出 P0 / P1：续放之后与实时路、不分层路**逐行（全字段）相等**，累计账在「冻结 → 续放 →
再冻 → 再冷建 → 再冻 → 第三次冷建」链路上**逐键相等**。带出来的是一条极端场景的 P2（`_usage_log` 按条数截断，窗口内结算超过 4000 条时回退
不全）、两条 P3、两条测试侧覆盖缺口（T，不计修复轮次）。P2 / P3 / T 不阻塞，修掉直接进下一步。

---

## 第 1 轮各条复审

| 条目 | 复审结论 | 依据（文件:行号 + 证据） |
|---|---|---|
| **P1-1** 续放吞掉窗口第一个回合的头 | **已修好** | 切点存进索引：`v4freeze.py:40-43`（`_empty_idx` 加 `hot_first`）、`:264`（`append` 写 `hot_first`）、`v4feed.py:2304`（`_freeze_step` 传 `hot_first=cut`）；`attach_frozen`（`v4feed.py:2319-2320`）`_hot_first = fz.hot_first`、`_row_id = _hot_first - 1`。四条路探针 `.temp/audit_r2/a/p1_hot_first.py` + `p1b_second_cut_loose.py`：**实时冻结**（k=24：`hot_first(内存)=265 hot_first(索引)=265`，游离行 `[264]`，续放后 660 行与实时路、不分层路逐行相等）、**attach 装回**（`_loose_now()=[264]`、`_touched_loose(游离行)=True / (热区首行)=False`、`_meta().win_row=420`、索引 loose `[264]`）、**之后再冻一块**（续放路再冻 `hot_first=786(索引 786)`、960 行逐行相等；索引 `hot_first` 与第一次的 265 无关，等于新切点）、**用续放路产出的索引第三次冷建**（`_hot_first=786`、960 行逐行相等）、**第二次切点前再造一个游离行**（k2=25：`last_row=784 hot_first=786 游离行=[785]`，第三次冷建 960 行逐行相等）、**旧版本索引**（写成 v=2、无 `hot_first`：`Frozen.open → None`，整份重放 420 条 = 账本 `last_seq`，新索引 v=3 `hot_first=265`，660 行逐行相等）。新用例 `test_an_interrupted_tool_right_before_the_cut_survives_the_resume`（`tests/test_v4freeze.py:306-326`）断言比的是全字段行（`after == before == plain`），变异 `attach_row_id_last_row` / `append_hot_first_zero` / `freeze_hot_first_last_plus_one` 各必红 |
| **P1-2** 续放之后累计账算了两次 | **已修好** | 按账本序号记增量：`v4feed.py:170`（`_USAGE_LOG_MAX`）、`:173-183`（`_usage_note`）、`:206` + `:265`（`_settle_result_usage` 结算前快照、结算后记一条）、`:859-862`（`_on_subagent_result` 的 `before` 取在 `+=` 之前）、`:2199-2220`（`_carry_out(resume_seq)` 只减 `seq >= resume_seq` 的）。累加覆盖面：`_tps["all"]` 只在 `:211`、`_rated_out` `:225`、`_all_gen_ms` `:226`、`_cache_r` `:251`、`_cache_n` `:252`、`_tps["sub"]` 只在 `:861`——六个累加点全在两处 `_usage_note` 的区间里。探针 `.temp/audit_r2/a/p2_carry_chain.py`（每回合 result 帧带用量、每 3 回合一条带 tokens 的子代理结果）：实时 60 回合 `all=6000 sub=133`，索引 `carry all=2400 sub=49`，冷建 C1 `6000 / 133` 逐键等于实时与不分层；实时路再喂 30 回合再冻一块（`carry all=4800 sub=112`，回退的 54 条比第一次 48 条多、比例正确）→ 冷建 C2 逐键相等；C2 路再喂 30 回合再冻（`carry all=9600 sub=203`）→ 第三次冷建 C3 逐键相等（`all=12000`）。不均匀用量（`p2b_nonuniform.py`：每回合 output / cache_read / ttft 都不同）两次冷建 `hit / avg / ttft / all` 全等。第 1 轮探针 2 重跑：`续放 − 实时 = 全 0`。新用例 `test_cold_build_resumes…`（`tests/test_v4freeze.py:437-469`）改成真用量帧，`_book(cold) == _book(feed)`、`all == 6000`、再喂 30 回合 `all == 9000`；变异 `usage_note_zero_deltas` / `result_no_usage_note` / 主会话的 `carry_no_rollback` 各必红 |
| **P2-1** 切点行自己迟到时前面事件号更大的行被冻进去 | **已修好** | `_resume_after(cut, going=())`（`v4feed.py:2178-2197`）：窗口检查之后再把 `going` 扫一遍，`at >= seq` 就不冻；`_freeze_step:2295` 传 `going`。第 1 轮探针 3 重跑：`冻结区行数=276，其中 atSeq >= 冻结点 seq 的有 0 行`，`实时路行数=661 续放后行数=661 不分层=661`，「上下文压缩」marker 只有 `(265, 170)` 一份。`going` 行没有 `atSeq`（at=0）时放行是对的：主投影归约器建的行 `mk_row` 必带 `atSeq`（`v4proto.py:54-58`），at=0 的行只来自转写合成（`v4rebuild.synthesize_history` 的信封 `seq=0`，排在全部真实事件之前），冻进去续放也不会再建。返回 None 之后 `_freeze_step` 直接 `return False`，行留在内存、下一次 `_commit` 再判；`_maybe_freeze` 这时只可能刷游离行。新用例 `test_a_turn_start_that_arrives_late_at_the_cut_stops_that_freeze`（`:675-700`）真造乱序（账本 `turn_started` seq 在前、到达在后），断言冻结区里没有 `atSeq >= resume.seq` 的行且续放后逐行相等；主会话变异 `resume_ignores_going` 必红 |
| **P2-2** 索引替换失败后内存里的索引已换 | **已修好** | `Frozen.append`（`v4freeze.py:265-272`）：先 `_write_idx(idx)` 成功再换 `self.idx` / `self._firsts`；失败把数据文件截回 `int(self.idx["data_len"])` 再抛——此时 `self.idx` 还是旧的，截回值与函数开头的 `off` 恒等。`write_loose`（`:279-283`）同款。探针 `.temp/audit_r2/a/p4_append_fail.py` A（整批 51 次写索引全失败）：`内存索引 n=264（冻前 264）data_len=68816（68816）_firsts 长度=2（2）`，`数据文件实长=68816 索引 data_len=68816 相等=True`，`失败那批写的块还在数据文件里吗=0`，`内存行数=696（冻前 396）`，失败期间取页 960 行 0 重复；恢复后再喂一批 `fz.n=1115`、1260 行 0 重复、盘上=内存、冷建 1260 行逐行相等。第 1 轮探针 4 重跑：`既在内存 rows 又在冻结区的行号数：0`、`重复行号=0`。`write_loose` 失败（`p4b_loose_fail.py`）：盘上 `running`、内存 `success`，下一次成功写入刷成 `success`——`self.idx["loose"]` 里存的是 `snap["rows"]` 的行引用，实盘上只有 `attach_frozen` 经新开的 `Frozen` 读，无后果。`mark_broken` 之后再 `append`：经投影走不到（`_frozen_fail` 置 `_frozen=None`、`frozen_broken` 拦 `_freeze_step`，探针 C：再喂 120 回合 `feed._frozen=None`、盘上 open → None）；直接对那只 `Frozen` 调会把标坏盖成自洽的一份（无调用方，不计）。新用例 `test_a_failed_index_replace_leaves_that_batch_in_memory`（`:599-621`）钉住了换序（主会话变异 `append_swaps_before_write` 必红），**没钉住失败即刻截回**（见 T-2） |
| **P3-1** `wire_snapshot` 注释说的是修前的行为 | **已修好** | `v4proto.py:420-421`：「分了层的主投影：窗口起点由调用方的 `meta.win_row` 给（在热区上算的提问行，与在全量行上算的一样）；窗口第一个回合的头留在热区里不出线，翻页时取得到」——与实现（`start = meta["win_row"]`）一致 |
| **P3-2** `_resume_after` docstring 列少了 | **已修好** | `v4feed.py:2179-2183`：三种不冻条件（位置没记到 / 窗口里有事件号更小的行 / `going` 里有事件号不比冻结点小的行）列全 |
| **P3-3** 带 `since_row` 重订阅时锁内读盘 | **未修，交用户裁定——说明属实** | `snapshot_wire` 在 `v4feed.py:2421` 拿 `self._lock`，`:2431` 调 `_frozen_since`，`:2409` `fz.rows_between(...)` 读盘在锁内；本批没动。交接文档第 6 节已登记 |
| **P3-4** `Frozen.open` 自洽校验不够 | **已修好** | `_well_formed`（`v4freeze.py:46-76`）补五条：`carry` 是字典（`:54-56`）、`loose` / `marks` 是列表（`:57-58`）、`hot_first` 是非负整数（`:59-60`）、块首行号严格比上一块末行大（`:67-68`）、`n == sum(b["n"])`（`:74-75`）。无误拒：空索引（`blocks=[] n=0 hot_first=0`）第一次 `Frozen.create` 就能 open（用例 `:837`），之后每次真实冻结写出的索引都经冷建 `Frozen.open` 装回（47 条里 12 条续放用例全过）；`marks` 是 `[[int,int]]`、`loose` 是 list、`carry` 是 dict（`append :262` `None → {}`）。主会话的五个 `well_formed_*` 变异本轮复跑各必红 |
| **P3-5** 游离 `turn_header` 让刻度顺序与行序不同 | **已修好** | `TurnLedger.items()`（`v4proto.py:370-373`）`sorted(self.m.items(), key=lambda kv: kv[1][0])` 按第一行行号排再过滤；`turn_index(rows)`（`:328-333`）走同一个 `TurnLedger`，两条路出的序一致。前端约定仍是「服务端给序」：`railmodel.js:31-33` `railTicks` 照 `turns` 顺序 `.map()`，`railActive`（`:66-72`）靠 `ticks[i].at` 单调往前扫；`convmodel.js:253-260` 只把快照之后新到的提问接在末尾。新用例 `test_turn_ledger_lists_turns_by_first_row_even_when_a_header_is_fed_late`（`:916-922`）把游离头喂在最后、断言 `["t0","t3",…]` 且存进索引再读回顺序不变；变异 `ledger_items_unsorted` 必红 |
| **T-1** 续放账本用例恒等 | **已修好** | `_usage_steps`（`tests/test_v4freeze.py:83-92`）每回合 `turn_complete` 前落一条带 `usage` 的 result 帧；断言 `_book(cold) == _book(feed)`、`all == 6000`、`0 < carry0["all"] < 6000`。带出 T-1（新）：没有子代理 tokens |
| **T-2** 游离行紧邻切点没覆盖 | **已修好** | `:306-326`，断言 `after == before == plain`（全字段） |
| **T-3** 迟到行只测了在窗口里 | **已修好** | `:675-700`，真乱序到达 |
| **T-4** 没有索引替换失败的用例 | **已修好（部分钉住）** | `:599-621` 钉住了「先写后换」；失败即刻截回那一步没钉住（见 T-2（新）） |
| **S-3** `_freeze_step` 不查 `frozen_broken` | **已修好** | `v4feed.py:2272-2273` `if self.frozen_broken: return False`。探针 C：标坏后喂 120 回合，`feed._frozen=None`、盘上 open → None（标坏那份没被盖）、掉出窗口的行全留内存（996 行 vs 不分层 1260）。重建链：`routes._v4_main_recheck`（`routes.py:933-934`）见 `frozen_broken` 即 `v4_invalidate_main`，订阅循环每拍对账都会走到；`/v4/older` 取到坏页也请重建（`routes.py:913`）。没有订阅者时这份投影在注册表里留到 `v4_reap_idle` 回收或下一次订阅的第一拍——与分层之前「行全在内存」同一量级，不是回退。新用例 `test_a_feed_whose_frozen_area_broke_never_freezes_again_until_it_is_rebuilt`（`:645-654`）真喂 60 回合后断言 `_frozen is None`、盘上 open → None；变异 `freeze_after_broken` / 本轮 `freeze_after_broken_removed` 必红 |
| **S-1 / S-2 / S-4** | **不修——说明属实** | `attach_frozen`（`v4feed.py:2317-2325`）仍只装回 `_turn_rows`、游离行、累计账；`_on_subagent_started` 的镜像扫描、`_exit_marker_row` 两处本批 diff 没碰（diff 的 hunk 只落在 `_settle_result_usage` / `_reset` / `ingest` / `_on_subagent_result` 的用量段 / `_reduce_cli` 一行 / `_commit` 一行 / 冻结区整段 / `snapshot_wire`） |

---

## 新发现明细（修复本身带出来的）

### P2-1【推演】`_usage_log` 按条数截断，窗口内结算超过 4000 条时冻结点之后那一段回退不全，冷建后累计输出偏大

- **位置**：`src/harness/v4feed.py:170`（`_USAGE_LOG_MAX = 4000`，注释「冻结点之后那一段的结算都在里面」）、`:182-183`（`_usage_note` 超限 `del log[:len(log) - _USAGE_LOG_MAX]`，截的是最早的）、`:2207-2212`（`_carry_out` 只能减掉日志里还留着的 `seq >= resume_seq` 的增量）。
- **证据**：截断按条数、不按序号；回退要的是「冻结点之后（窗口 21 回合内）的全部结算」，恰好是最近的那一段。机制用探针证实——`.temp/audit_r2/a/p2_carry_chain.py` 第 5 段把 `F._USAGE_LOG_MAX` 压到 10、同一剧本冻结：
  ```
  usage_log 条数=10  冻结点 seq=200  log 里 >= 冻结点的 10 条
  实时 all=6000  索引 carry all=3900（冻结点之前真实是 25 条 × 100 = 2500）
  冷建后 all=7500  实时 all=6000  差=1500     ← 被截掉的 15 条回退不到，续放再结算一遍
  ```
  **触发条件链**：连续 21 个回合（窗口）内 result 帧 + 带 tokens 的 `subagent_result` 合计超过 4000 条（每回合约 190 条）→ 最早的（正是冻结点之后那一段的开头）被截掉 → `carry` 多带它们 → 续放重放再结算 → 容量卡「累计输出」「子代理 token」在刷新 / 切回之后比刷新前大。剧本里每回合约 1.3 条，实际要 150 倍的密度（大规模并行子代理且每个都带 tokens 才可能），**极难触发，不阻塞**。
- **后果**：极端会话刷新后累计输出偏大；下一次冻结的 `carry` 从实时全程账重算，不累积。
- **修法**：二选一——(a) `_usage_note` 截断时不截「还在窗口里」的条：按下标只截 `seq` 小于 `snap["rows"]` 窗口首行 `atSeq` 的（更早的永远在「保留」一侧，截了只影响 `ttft` 的回退值）；(b) 每次冻结成功之后把 `seq < resume_seq` 的条折成一条（它们永远不会再被减），日志里只剩冻结点之后的。`_USAGE_LOG_MAX` 的注释同时改准。

### P3-1【已证实】`attach_frozen` 的 `or (fz.last_row + 1)` 兜底把修好的 P1-1 原样放回来，`_well_formed` 又放这种形状过关

- **位置**：`src/harness/v4feed.py:2319`（`self._hot_first = fz.hot_first or (fz.last_row + 1)`）；`src/harness/v4freeze.py:59-60`（只查 `hot_first` 是非负整数，`0` 也算）。
- **证据**：v3 代码写不出「块表非空且 `hot_first == 0`」的索引（`_freeze_step` 恒传 `hot_first=cut`、`cut > 0`；空索引不会被装回——`frozen_ready` 要求 `resume` 非空）。只有外部改坏才会出现。探针 `.temp/audit_r2/a/p1b_second_cut_loose.py` 末段：
  ```
  open → 认了  hot_first → 0  last_row+1 → 264
  续放 → True  _hot_first=264 _row_id=659
  [hot_first=0 续放 vs 不分层] 不同：第 263 位 (264, 'turn_024', 'tool_call', 'running', 'success', 164) → (…, 'running', None, 164)（长度 659 / 660）
  ```
- **后果**：仅外部改坏的索引——续放后窗口第一个回合的头被吞、行号错位（第 1 轮 P1-1 的原形态）。
- **修法**：`attach_frozen` 去掉兜底、只用 `fz.hot_first`；`_well_formed` 加一条「`blocks` 非空则 `hot_first > last_row`」（冻结时切点恒在已冻行之后）。两行。

### P3-2【已证实】`carry` 里的 chars/token 校准值带的是冻结那一刻的现值，续放再校准一次等于多平滑一遍

- **位置**：`src/harness/v4feed.py:2217`（`"c2t": dict(self._c2t_by_model), "cur": self._c2t`，没按序号回退）、`:234-245`（`_settle_result_usage` 的校准是指数平滑 `_C2T_ALPHA = 0.35`）。
- **证据**：探针 `p2_carry_chain.py`：实时 `c2t={'m': 5.639927317223284}`，冷建 C2 `5.639927311657514`，第三次冷建 C3 `5.639946157090689`——每次续放把最近那次校准再平滑一次。差在有效数字第 6 位之后（剧本里每回合字 / token 比相同）。
- **后果**：流式「实时速率」的换算比在刷新后有极小偏差；累计数字不受影响。
- **修法**：可不做。要做的话把校准也记进 `_usage_note` 的增量（按模型记校准前的值），回退时还原。

### T-1【已证实】新补的续放账本用例没有子代理 tokens，`_on_subagent_result` 那一处 `_usage_note` 没有用例盯

- **位置**：`tests/test_v4freeze.py:83-92`（`_usage_steps` 只落 result 帧）、`:437-469`。
- **证据**：沙箱变异 `subagent_no_usage_note`（删掉 `v4feed.py:862` 的 `_usage_note`）与 `carry_sub_no_rollback`（`_carry_out` 不减 `sub`）在 47 条上**仍绿**；把一条带 `subagent_result`（`tokens=7`）的用例放进沙箱，两个变异都必红（`test_subagent_tokens_cross_the_freeze_point` 红）、还原绿。实现本身对（探针 `sub=133` 三次冷建全等）。
- **修法**：`_usage_steps` 每 3 个回合再落一条 `{"kind": "subagent_result", "tokens": 7, …}`，`_book` 里已有 `sub`。沙箱里那条用例可直接搬（`.temp/audit_r2/a/mut.py` 的 `GAP_TEST`）。

### T-2【已证实】`append` 失败即刻截回数据文件这一步没有用例钉住

- **位置**：`tests/test_v4freeze.py:618`（`assert os.path.getsize(fz.data_path) == fz.idx["data_len"]`）。
- **证据**：断言在「再喂 60 回合、之后的冻结已成功」之后才查——下一次 `append` 开头的 `f.truncate(off)`（`v4freeze.py:239`）把差异抹平了。沙箱变异 `append_no_truncate_on_fail`（删掉 `:267-270` 的截回）与 `append_truncate_wrong_len`（截回长度 +1）在 47 条上**仍绿**；补一条「整批写索引都失败后立刻查实长 == data_len」的用例，两个变异必红、还原绿（`.temp/audit_r2/a/mut.py` 的 `GAP_TEST2`）。实现本身对（探针 A：51 次全失败后 `实长=68816=data_len`、孤儿块 0 字节）。
- **修法**：把 `flaky` 改成「这一批里全失败」，喂完立刻断言 `getsize == data_len` 与 `fz.n == n0`，再恢复 `replace_retry` 喂第二批。这一步与下一次 `append` 开头的截断在行为上冗余（孤儿块本来就无害），用例的价值在钉住「失败那批当没写过」这句声明。

---

## 对第 1 轮结论的更正

- **P1-2 推荐的修法 (a)「续放期间不计用量」单独用是错的**：`carry` 是冻结那一刻的全程账，冻结之后、冷建之前实时路上结算的用量不在它里面，续放再不计就丢了那一段。主会话不取 (a)、改成按序号记增量是对的；本轮用「冻结之后实时路又结算一批（36～48 条）再冷建」验证 `6000 = 6000`。第 1 轮说的「偏差随冷建次数累积」在修后不成立（C3 与不分层逐键相等）。
- 第 1 轮「残余风险」里建议的 `if self.frozen_broken: return False` 已落地（`v4feed.py:2272`），用例与变异都有。

## 已核查无问题

| 项 | 结论 | 怎么核的（空结果带自检） |
|---|---|---|
| `_hot_first` 的读处装回之后拿到的值 | 核实 | 探针 A：`_loose_now()=[264]`（与冻结时的游离行一致）、`_touched_loose` 对游离行 True / 对热区首行 False（两边都试，不是只试一边）、`_meta().win_row=420`、`older_page` / `_page` 翻到头 660 行逐行相等 |
| `_usage_note` 两处调用点覆盖全部累加点 | 核实 | grep `_tps["all"] +=` / `_rated_out` / `_all_gen_ms` / `_cache_r` / `_cache_n` / `_tps["sub"] +=` 六个累加点全在 `:211`～`:252` 与 `:861`；`before` 快照在 sig 判重之后、累加之前（重复帧不记空条） |
| 没有账本序号的结算（seq=0） | 核实无害 | 主投影的信封都带账本号（`store.append` 发号）；转写合成的信封 `seq=0` 但「没有 CLI 的 usage 读数」（`v4rebuild.py:19`），不产结算。探针第 6 段直接喂一条无 seq 的 result：`all=50 usage_log=[]`，不抛；这种增量回退不掉，但它只可能在冻结点之前（合成段在全部真实事件之前），属于「保留」一侧 |
| 第二次 `_carry_out` 的 `resume_seq` 更大、回退更少 | 核实 | 探针：第一次回退 48 条、第二次 54 条（窗口内结算数随回合变短而变多，不是单调变少——但两次都恰是「冻结点之后的全部」）；`carry all` 2400 → 4800 → 9600 严格对应冻结点之前的真值 |
| `_carry_out` 对 ttft / hit / avg 的取值 | 核实 | 不均匀用量探针：两次冷建 `hit=26.3 avg=87.1 ttft=763` 与实时、不分层全等；`ttft` 取冻结点之前最后一次结算留下的（`:2207-2212` 的 `last`），续放的结算再覆盖 |
| `_usage_log` 上限截到冻结点**之前**的条 | 核实无影响 | 之前的条只用于 `ttft` 的 `last`；截掉后 `last=None` 退回现值（`:2218`），续放第一条结算就覆盖。有影响的只有截到冻结点**之后**的（P2-1） |
| `Frozen.append` 截回值与 `off` 恒等、`_firsts` 旧值 | 核实 | `self.idx` 只在 `_write_idx` 成功后换（`:271-272`），失败时 `int(self.idx["data_len"])` 就是开头的 `off`；探针 A `_firsts 长度=2（2）` |
| `write_loose` 失败 | 核实无后果 | 盘上 `running`、内存 `success`，下一次成功写入刷平；`self.idx["loose"]` 是行引用，实盘只有 `attach_frozen` 经新开的 `Frozen` 读 |
| `mark_broken` 之后再 `append` | 核实走不到 | `_frozen_fail`：`frozen_broken=True`、`_frozen=None`；`_freeze_step:2272` 短路；`_maybe_freeze` 的 `write_loose` 分支要求 `_frozen is not None`。探针 C 喂 120 回合 `feed._frozen=None` |
| `_well_formed` 五条校验误拒正常索引 | 核实 | 47 条里 12 条续放用例每条都经 `Frozen.open` 装回真实冻结写出的索引（含游离行、多块、`marks`、`carry`）；空索引 open 得到（`:837`） |
| `items()` 排序与前端约定 | 核实 | `railmodel.js:31-33` `.map()` 不另排序；`railActive:66-72` 要求 `at` 单调；`convmodel.js:253-260` 只在末尾接新到的提问；`turn_index` 与 `_meta` 同一个 `TurnLedger`。第一行行号唯一（一行只属一个回合），排序确定 |
| S-3 短路之后窗口外的行 | 核实不是回退 | 行留内存（探针 C：996 vs 1260），有订阅者时下一拍对账就重建（`routes.py:933`）；没有订阅者时与分层之前同一量级 |
| P3-3 / S-1 / S-2 / S-4「未修」的说明 | 核实属实 | 见复审表 |
| 整改有没有把超线函数改长 | 核实 | `v4feed.py` / `v4freeze.py` / `v4proto.py` 没有超过 150 行的函数（AST 逐函数算）；基线里没有这三个文件的条目。动过的：`_settle_result_usage` 79 → 81、`_on_subagent_result` 110 → 113、`_reduce_cli` 109 → 109；`_freeze_step` 42 行（从来不是超线函数） |
| 注释里的来历坐标 | 核实没有 | diff 的 `+` 行与 `v4freeze.py` 全文 grep 审计轮次 / 日期 / 版本号 / 条目编号，0 命中；`test_comment_hygiene` 过 |
| 新补 7 条的断言比的是数据 | 核实 | 逐条读：`after == before == plain`（全字段）、`_book(cold) == _book(feed)`、`fz.rows_before` 里 `atSeq >= resume.seq` 的行为空且续放逐行相等、`[t["t"] for t in led.items()] == [...]`、`Frozen.open(jp) is None, bad` 逐样本、`feed._frozen is None and frozen_broken` 且盘上 open → None、`_resume_frozen(...) is None`。没有签名比对式断言，没有被改弱的对照 |
| 第 1 轮「已核查无问题」里被修复碰到的项 | 重核无问题 | `_carry_out` / `_carry_in` 字段仍一一对齐（11 键）；`attach_frozen` 装回的东西除热区起点外没动 |

## 未覆盖范围

- **B 域的「接得上」判据**（`_resume_frozen` 的位置核对、逐条连续、`behind` 放行、`journal_plan`）只读了与 A 域修复相交的部分，没有审它的边界；`v4rebuild.py` 本轮的改动（`_broken` 标志、`journal_tail_seq`）归第 2 轮 B 域。
- **转写合成 + 冻结区**：合成段（`seq=0`）的行被冻进冻结区之后，若转写在冻结与冷建之间被重写（压缩 / 回退换代），续放跳过合成直接用冻结区——这条路的正确性依赖「冻结区随换代作废」（`epoch` 一致才接），本轮只核了 `hot_first` 与 `at=0` 放行，没有构造换代时序。
- **并发**：`_usage_log` / `_hot_first` / `_frozen` 的读写都在投影锁内（`ingest` 持锁调 `_commit` → `_maybe_freeze`），四个 `_commit` 调用点的持锁情况沿用第 1 轮结论，没有做并发探针。
- **`FrozenBroken` 从 `append` 抛出**（数据文件被外部截短）走的是 `_maybe_freeze` 的 `except Exception`（按写失败处理），不经 `_frozen_fail`：投影继续在内存里攒行、盘上索引不变，冷建时 `Frozen.open` 判 `getsize < data_len` → 整份重放。存量行为，本轮没深究。
- **冻结之后才到、序号却在冻结点之前的结算**：它的用量进不了索引里的 `carry`（行同理，但结算不占行、要晚 21 个回合才落空），没有构造时序，记残余。
- **前端真页面**：`railTicks` 顺序、游离行 `row.upserted` 到前端的表现没有起浏览器验证（C 域）。
- **`tests/test_big_session.py` / `tests/test_regression_isolated.py`** 按指令不跑；`test_v4stream` / `test_v4_inc` / `test_eventlog` / `test_mem_reap` 本轮没跑（不读 A 域改动的函数）。

## 残余风险 / 需用户裁定

- **P3-3 锁内读盘**（第 1 轮遗留，未修）：交用户裁定，本轮只核了说明属实。
- **P2-1 `_usage_log` 截断**：极难触发、不阻塞；修法 (a) / (b) 见上。
- **P3-1 `hot_first=0` 兜底**：两行就能关上，建议顺手。
- **P3-2 c2t 多平滑**：可不做。
- **T-1 / T-2**：两条用例的现成写法在 `.temp/audit_r2/a/mut.py`（`GAP_TEST` / `GAP_TEST2`），搬进 `tests/test_v4freeze.py` 即可。
- 以下六个变异在 47 条上仍绿，但**不建议补用例**（可辨析度极低、行为上不可见）：`carry_ttft_current` / `carry_hit_no_recompute` / `carry_avg_no_recompute`（续放的第一条结算就会用减剩的分子分母重算覆盖）、`resume_going_strict_greater_only`（`going` 行与切点行同事件号不存在）、`items_sort_by_user_row`、`write_loose_swaps_first`。

## 自验基线

- `tests/test_function_length.py` + `tests/test_comment_hygiene.py` + `tests/test_no_bare_rename.py`：**29 过**（28.25 s）。
- `tests/test_v4freeze.py`：**47 过**（10.17 s）。
- `tests/test_v4proto.py` + `tests/test_v4feed.py` + `tests/test_v4_older.py` + `tests/test_v4rebuild.py` + `tests/test_v4_tail_first.py` + `tests/test_v4_unify.py`：**330 过 + 14 subtests**（10.89 s）。
- 命令：`PYTHONDONTWRITEBYTECODE=1 python -m pytest <文件> -q -p no:cacheprovider`，不设 `FC_TEST_TMP` / `TEMP` / `TMP`，不传 `--basetemp`；conftest 的 `isolation_gate` autouse。
- 探针（`.temp/audit_r2/a/`，不入库；每个开头让被测进程自报 `STATE_DIR` 与 `tempfile` 都在工程内 `.temp`、不在 C 盘）：`p1_hot_first.py`（P1-1 四条路 + 旧索引）、`p1b_second_cut_loose.py`（第二次切点前的游离行 + `hot_first=0` 改坏索引）、`p2_carry_chain.py`（账链路 + 上限 + seq=0）、`p2b_nonuniform.py`（不均匀用量）、`p4_append_fail.py`（整批索引写失败 / `write_loose` 失败 / 标坏后再冻）、`p4b_loose_fail.py`（`write_loose` 失败时盘上与内存）、`mut.py`（沙箱变异）。第 1 轮探针 1～4 原样重跑。
- **沙箱变异**（`.temp/audit_r2/sbx`，被测进程自报 7 条路径都在沙箱内、不在 C 盘，用完已删）：本轮 16 个变异——钉住 6 个（`attach_row_id_last_row` / `append_hot_first_zero` / `freeze_hot_first_last_plus_one` / `usage_note_zero_deltas` / `result_no_usage_note` / `freeze_after_broken_removed`）；仍绿 10 个，其中 4 个是覆盖缺口（`subagent_no_usage_note` / `carry_sub_no_rollback` → T-1，`append_no_truncate_on_fail` / `append_truncate_wrong_len` → T-2；各自补一条用例后必红、还原绿）、6 个是可辨析度极低的预期项。主会话脚本 `.temp/mut_v4fz.py` 复跑 12 个（`resume_ignores_going` / `append_swaps_before_write` / `ledger_items_unsorted` / 五个 `well_formed_*` / `well_formed_version` / `attach_no_hot_first` / `carry_no_rollback` / `freeze_after_broken`）全红、还原后基线绿。
- **空结果自检**：「续放后逐行相等」的手段在第 1 轮探针 1（修前）报过 `659 vs 660`、在本轮 `hot_first=0` 改坏索引上又报一次 `659 / 660`——同一个比对函数既会放过也会报；「账逐键相等」的手段在 `carry_no_rollback` / `usage_note_zero_deltas` 变异上会报（沙箱里红）；「`_well_formed` 不误拒」用五个 `well_formed_*` 变异证明坏样本它真会拒。
- **未运行**：`test_regression_isolated.py`、`test_big_session.py`（按指令）；`test_v4stream` / `test_v4_inc` / `test_eventlog` / `test_mem_reap` / 角色冒烟四份 / 其余结构守卫（不读 A 域改动的函数）。

## 好活点名

- **P1-2 没有照审计的推荐修**：审计推荐的「续放期间不计用量」有洞（会丢冻结之后、冷建之前那一段），主会话想清楚了改成按账本序号记增量——本轮用「冻结之后实时路又结算一批再冷建」与三次续放链路证明它是对的，而且第二次、第三次冻结的 `carry` 不累积偏差。
- **`hot_first` 存进索引而不是按续放的第一条事件反推**：四条路（实时冻结 / 装回 / 再冻 / 旧索引整份重放）与第二次切点前的游离行全部逐行相等；`Frozen.hot_first` 的 docstring 把「为什么不能从末行接着编」写在了正确的地方。
- **`Frozen.append` 的失败路径**：先写索引成功再换内存、失败把数据文件退回——截回值与开头 `off` 恒等这一点靠的是「`self.idx` 只在成功后换」的结构，不是另存一份长度；探针 51 次全失败之后盘上、内存、数据文件三者一致。
- **`_well_formed` 的五条校验各有一个变异必红**，没有一条是签名比对式断言；`test_frozen_store_rejects…` 末尾还给了「改回来就认」的反向对照（`:879-880`）。
- **`test_a_turn_start_that_arrives_late_at_the_cut_stops_that_freeze`** 用真账本造乱序（`turn_started` 先发号后到达），不是往 `rows` 里塞一行假的——比第 1 轮 T-3 建议的写法扎实。
- **主会话的沙箱变异脚本**（`.temp/mut_v4fz.py`）把「旧片段恰好命中一次、写后内容变了、收集期倒不算抓住」都做成了闸门，本轮直接复用验证了 12 个点。

## 整改情况（主会话，2027-01-02）

整改后的定点：`tests/test_v4freeze.py` 54 条全过（本轮三域共新补 6 条；本域相关 3 条：账本不截窗口内的、索引替换失败立刻截回、日志关停时字节账按 UTF-8 字节）；沙箱变异（工程内 `.temp`，被测进程自报路径在沙箱内）每个修复点各一个变异必红、还原后基线绿。

| 条目 | 处置 | 怎么改的 | 量具 |
|---|---|---|---|
| P2-1 | **已修，(a)(b) 两个都做** | 按条数截最早的确实会截掉窗口内那一段的开头。截断改成只截窗口外的：`_usage_trim(red, log)` 以窗口首行的账本序号（`V4Feed._window_first_seq()`）为界，序号在它之前的才截（只影响首字延迟的回退值）；冻结成功之后 `_usage_fold(resume_seq)` 把冻结点之前的折成一条（它们永远不会再被减），账本里只剩冻结点之后的。上限是防泄漏的、不是硬界——窗口内的结算本身就超限时照留 | `test_the_usage_log_never_trims_what_a_later_freeze_still_has_to_roll_back`（上限压到 10、60 回合：冷建后的账与实时路相等、行逐行相等、冻结点之前最多剩折成的那一条）；变异 `usage_trim_earliest` 必红。折叠的量具在不超限的那条——`test_cold_build_resumes…` 加「没到上限、账本里只剩冻结点之后的」断言（压了上限的用例里截断会遮住折叠），变异 `usage_fold_off` 必红 |
| P3-1 | **已修** | `attach_frozen` 去掉 `or (fz.last_row + 1)`——索引里的切点是唯一来源；`_well_formed` 加一条「块表非空则 `hot_first > last_row`」。两条校验各留一个只有它能拦的坏样本：能转成整数的字符串（非 int）归第一条，`0` / 等于末行归新加的那条 | `test_frozen_store_rejects_what_does_not_line_up` 坏样本 `{"hot_first": "99"}` / `{"hot_first": 0}` / `{"hot_first": 10}`；变异 `well_formed_hot_first` / `well_formed_hot_first_after_last` 各必红；`attach_no_hot_first` 的变异串换成现行源码（钉「只认切点、不按末行算」） |
| P3-2 | **不做** | 差在有效数字第 6 位之后、累计数字不受影响；要做 得把校准前的值按模型记进增量——收益太小。记进交接文档遗留 | — |
| T-1 | 已修 | `_usage_steps` 每 3 个回合再落一条带 `tokens=7` 的 `subagent_result`；`test_cold_build_resumes…` 断言 `sub == 140` 与 `0 < carry 的 sub < 140`（冻结点之后确实有子代理结算被回退） | 变异 `subagent_no_usage_note`（删掉 `_on_subagent_result` 那一处记账）/ `carry_sub_no_rollback`（`_carry_out` 不减 `sub`）必红 |
| T-2 | 已修 | 新增 `test_a_failed_index_replace_truncates_the_data_file_right_away`：整批索引替换都抛、喂完立刻断言实长 == `data_len`、`fz.n` 不变 | 变异 `append_no_truncate` 必红 |

沿用交裁定的：P3-3 锁内读盘（第 1 轮遗留）。审计说的六个「仍绿但不建议补用例」的变异不补。
