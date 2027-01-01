# 对抗审计复审报告（第 3 轮 · 域 B）：工作区，相对 `1c7f9c5d`（v4.2.0-a021）

- **轮次**：第 3 轮 · 域 B 复审（只复审第 2 轮 B P1-1 的修复及其直接牵连面，不扩大范围）
- **git 版本**：`1c7f9c5d80bd948f3afdf8a1a31462cdb73852b7`（v4.2.0-a021）之后的工作区未提交改动
- **审计日期**：2027-01-02
- **行号基准**：工作区，相对 `1c7f9c5d`。修复触到的文件：`src/eventlog/journal.py`（`is_void` / `head_info` / `scan`）、`src/eventlog/store.py`（`journal_is_void`）、
  `src/eventlog/log.py`（`journal_is_void`）、`src/harness/v4rebuild.py`（`_resume_frozen` / `_tail_segment`）、`tests/test_v4freeze.py`（两条新用例 + `_tail_segment` 一条）。
  依赖只读：`src/harness/v4hub.py`（冷建链 / 补投）、`v4feed.py`（`reset_frozen` / `attach_frozen`）、`v4freeze.py`（`Frozen.discard`）、`routes.py`（`/rewind` 失败分支）、
  `tests/test_v4_tail_first.py`（`.void` 既有量具）
- **审计方法**：逐行重读修复处与四个读者的调用链（不读回执）+ 10 条行为探针（隔离闸门 autouse，产物落工程内 `.temp/fc_test_state_<进程号>/`）+
  沙箱变异 10 个（工程内 `.temp/audit_r3/sbx` 副本，被测进程自报 9 条落盘路径都在沙箱内、D 盘）+ 探针自身的变异自检（拿掉修复必红 4 条、只挪判定位置必红 1 条）+
  定点 pytest 四份（沙箱与真实树各一遍）。只审不改。
- **范围**：第 2 轮 B P1-1（`rounds/round-2-b.md`）的修复；派单列的八个核查点 (1)～(8)。

## 结论

**有条件 PASS**：P0 = 0、**P1 = 0**、P2 = 1（存量，HEAD 已如此、不是修复带入）、P3 = 0、T（测试侧，按 P2 报）= 3。

**B P1-1 修干净了**：`_resume_frozen` 在 `frozen_ready` 之后、`journal_set_marks` 之前判作废（`v4rebuild.py:191-193`），两个作废来源（盘上 `.void` 标记、本进程
`VOID_MARK_LOST`）与四个读者（`head_info` / `scan`→`write_failed` / `_tail_segment` / `_resume_frozen`）口径逐项核过、五种状态（只剩标记 / 只剩登记 / 都有 / 都没有 / 没文件）
全一致；同一个账本对象走真 `v4_invalidate_main` → 真 `v4_main_feed`（含尾部先行那条）端到端 **ingest 0 次、回滚前 60 条提问一条不在、盘上冻结区文件清掉、
后台全量 `log_replayed=False`**；两条新用例在「拿掉修复」的变异下必红。改名成功那一路（旧文件成 `.void.jsonl`、原地是新文件）不被误伤。
条件：一条存量 P2（两次换代失败叠出来的孤儿作废状态，让原地新建的 rewound 日志被永久判作废——HEAD 的 `head_info` / `scan` 已如此，修复只是把另两个读者拉齐）
与三条 T 照修即可，不触发复审。

## 对第 2 轮 P1-1 的复审

| 条目 | 结论 | 依据（文件:行号 / 探针 / 变异） |
|---|---|---|
| P1-1 `_resume_frozen` 不认作废标记 | **已修好** | 判定收成 `SessionJournal.is_void()`（`journal.py:91-98`：`os.path.exists(self._path + ".void") or self._path in VOID_MARK_LOST`，读不出按没作废）；门面 `store.py:485-488` / `log.py:79-81`；`_resume_frozen` 在 `frozen_ready` 之后先判（`v4rebuild.py:188-193`），真就回 None，`journal_set_marks` / `journal_read_from` / `attach_frozen` 都不碰。`head_info`（`:241`）/ `scan`（`:355`）改调同一个方法，表达式与 HEAD 的内联写法逐字相同（git diff）。`_tail_segment`（`:286-289`）走门面，取不到门面退回 `os.path.exists(j.path + ".void")`。变异 `resume_ignores_void`（拿掉那 3 行）→ 两条新用例 + 我方 4 条探针必红；`store_void_facade_off` / `log_void_facade_off` → 各红 4；`journal_void_only_marked`（去掉 `VOID_MARK_LOST` 来源）/ `journal_void_only_lost`（去掉标记文件来源）→ 分别红 2 / 红 3。端到端探针 `test_p2e_end_to_end_same_ledger_void_journal_replays_nothing`（见结论段） |

### 对前轮判错之处的更正（不覆盖历史发现）

1. **第 2 轮「`_tail_segment` / `journal_plan` / `head_info` 三个读者对 `.void` 的处理一致、都有量具」对 `_tail_segment` 的 `VOID_MARK_LOST` 那一半不成立**：
   唯一声称钉它的用例 `tests/test_v4_tail_first.py::TestRewindEpochPersistsBeforeTheSwitch::test_void_mark_write_failure_still_voids_within_the_process`
   （HEAD 既有）中段调 `monkeypatch.undo()`（`:737`）把 `box` 夹具用同一个 `monkeypatch` 打的 `ES._JOURNAL_DIR` 补丁（`:50`）一并撤了，之后
   `reborn` 绑到默认目录里一个不存在的文件——`reborn.last_seq == 1`（`:743`）与 `tail_plan(s) == []`（`:747`）看的是那个不存在的文件，
   不管 `VOID_MARK_LOST` 认不认都过。沙箱证据：去掉 `_tail_segment` 的作废判定（`tail_segment_ignores_void`）rw5 红、rw6 **绿**；绕过门面只看盘上标记
   （`tail_segment_mark_only`）rw6 **绿**；调试探针打印 `path_eq_old=False`、`exists(jp)=False`。见 T-1。

## 派单八个核查点逐项结论

| 核查点 | 结论 | 证据 |
|---|---|---|
| (1) 两个来源 × 四个读者口径；`VOID_MARK_LOST` 加 / 清；会不会误判后来新建的日志 | **一致**。加只有一处（`store.py:571`，标记也写不成时）；清两处（`drop_journal` 删文件成功后 `:70`、`_void_old_journal` 摘新代那两个路径 `:581-588`），修复没碰这些行。删会话之后同一路径上再建的日志不背作废 | 探针 `test_p1_four_readers_agree_on_every_void_state`（五种状态四读者逐一打印）、`test_p1_void_mark_lost_is_added_only_on_mark_failure_and_cleared_by_drop`（改名成功不登记；标记写成不登记；标记写不成才登记；`drop_journal` 之后登记摘掉；同路径再建 `is_void=False`）。**但**：不经 `drop_journal` 的路径复用有一路会背作废——两次换代失败叠出来的孤儿状态，见 P2-1 |
| (2) 判定位置；拒绝之后端到端 | **位置对**（`frozen_ready` `:188-190` → 作废 `:191-193` → `set_marks` `:196`），在没扫过日志的冷账本上验：索引里 43 条位置、拒绝之后位置表 0 条。**端到端干净**：同一个账本对象（路由失败分支之后它继续用，epoch 退回旧代、日志仍绑在作废文件上）→ `v4_invalidate_main` → 真 `v4_main_feed`：`_needs_tail_first=False` → 同步 `rebuild_main` → 续放拒绝 → `journal_plan` 判 `write_failed` → `reset_frozen()`（`v4feed.py:2360-2367` → `FZ.Frozen.discard` 删 `.frozen.bin/.json/.tmp`）→ 合成（无转写 → 零产出、不入册、进零产出缓存）；`V4Feed.ingest` 计数 0；后台全量 `rebuild_main(full, s, live_tail=True, tail_broken=True)` → `log_replayed=False`，`_swap_full` 因此不走 `_catch_up`（`v4hub.py:436-449`）。尾部先行那条：日志落后 + 算大 → `_needs_tail_first=True` → `tail_plan` 给 0 条 → `_cold_tail_first` 回 None → 退回同步 | 探针 `test_p2_position_…`、`test_p2e_end_to_end_…`、`test_p2e_tail_first_path_…`；位置探针在「判定挪到 `set_marks` 之后」的变异下必红（其余 9 条绿），在「拿掉修复」下前三条 + 口径探针必红 |
| (3) 改名成功那一路不被误伤 | **不误伤**。改名成功不走写标记的 `except`（`store.py:560-566`），旧文件成 `<sid>.<ep>.void.jsonl`（`:559`），`is_void` 看的是 `<sid>.<ep>.jsonl.void`（`journal.py:96`），两者拼法对不上。新文件 274 字节、`journal_is_void=False`、`head_info.void=False`、`scan` complete + rewound；续放不是靠作废判定拒的——旧冻结区索引还在（epoch 没换）、`frozen_ready` 非 None，是偏移在新文件里落空 → `[]` → None；`rebuild_main` 之后只剩 ⏪ 一行、`user_input` 0 | 探针 `test_p3_rename_succeeded_new_journal_is_not_void`；第 2 轮对照探针同结论 |
| (4) 两条用例真走失败分支、拿掉修复必红 | **真走**。用例 1：`bump_epoch(on_prepare=lambda: False)` → `ok is False` → `RuntimeError` → `_void_old_journal`（`store.py:528-540`），`FZ._st` 与 `store._st` 是同一个模块对象 `src.app_state`，打桩 `replace_retry` 即改名失败 → 落 `.void`；用例 2：`builtins.open` 拒写 `.void` → `VOID_MARK_LOST.add`。**必红**：`resume_ignores_void` → 两条都红。不是空过：用例 2 的 `monkeypatch.undo()` 撤的只是它自己的两个补丁（`test_v4freeze.py` 没有 `box` 那种用 `monkeypatch` 打的夹具），`journal_void_only_marked` 让它红 | 沙箱变异；用例 1 的断言链 `journal_is_void() is True` → `_resume_frozen is None` → `rebuild_main is False` → `ingest 0` → `_frozen is None` → 无 `user_input` 行，每一环在变异下各红 |
| (5) `head_info` / `scan` 改后与改前一致 | **一致**。git diff：两处原先各自内联 `try: … = os.path.exists(self._path + ".void") or self._path in VOID_MARK_LOST except Exception: False`，现在调 `is_void()`，方法体逐字相同。`_broken` 与作废同时成立时 `reason` 仍是 `write_failed`（`journal.py:356-359`，两支同一个值），`head_info` 仍不看 `_broken` | 读码 + 探针 `test_p5_head_info_and_scan_match_is_void_with_broken_flag`、口径探针的「没文件」一支（`exists=False, void=False, reason=missing`） |
| (6) `_tail_segment` 的 `getattr` 写法 | **对**。真账本（有门面）→ 门面 → 两个来源都认；没有门面、但有 `store.journal` 的替身 → 退回只看盘上标记（只有本进程登记时不认——注释 `:286` 写明了「照旧只看盘上」）；没有门面也没有 `store` 的替身（`test_v4_tail_first._FakeLog`）→ `j is None`，整段跳过（HEAD 起如此）。`_resume_frozen` 对无门面的账本：`frozen_ready` 取不到 `journal_path` → None → 在作废判定之前就回了 | 探针 `test_p6_p7_stand_in_ledgers_and_a_missing_journal`；`test_v4freeze.py::test_the_tail_segment_itself_refuses_a_voided_journal` 的 `bare` 替身一支 |
| (7) 门面在 `journal is None` / 关停时不抛 | **不抛**。`store.journal = None` → `(False, False)`；`shutdown_journal()` 之后标记文件在 → `(True, True)`。生产里 `journal` 在 `__init__` 就 `_bind_journal`、不会是 None，这一支只有替身走得到 | 探针同上。无量具：`store_void_facade_no_none_guard`（去掉 `j is not None`）仍绿，见 T-2 |
| (8) 直接相关的其他读者 | **没有该认而不认的**。全仓读日志内容的入口只有六个：`head_info`（`restore`，`store.py:617`，认）、`scan`（`journal_plan`，`v4rebuild.py:114`，认）、`tail`（`tail_plan` → `_tail_segment` 认；`_catch_up` `v4hub.py:509` **不认**，但只在 `log_replayed=True` 时被调（`:439-441`），而作废日志走 `rebuild_main` 必是 `log_replayed=False`——续放拒绝、`journal_plan` 回空、合成段无真实 seq）、`iter_after`（`journal_events`，只有 `_catch_up` `:523` 调，同上）、`last_seq`（`restore`，`head_info` 的 void 挡在前面 `:618-620`）、`tail_seq`（`_needs_tail_first`，只比水位，结果是「不短路 → 同步整份 → 作废判定」）。`journal_marks` / `journal_offset_of` 是冻结写路径用的，不是历史读者 | `git grep` 六个入口的调用方逐一读过；`_catch_up` 的可达性靠 `log_replayed` 的三个赋值点（`v4rebuild.py:249-255`）推演，见残余风险 |

## 发现明细（按等级倒序）

### P2-1【已证实】存量：两次换代失败叠出来的「孤儿作废状态」，让原地新建的 rewound 日志被永久判作废——HEAD 的 `head_info` / `scan` 已如此，修复把 `_resume_frozen` / `_tail_segment` 拉齐到同一口径

- **位置**：`src/eventlog/store.py:547-593`（`_void_old_journal`）：改名成功那一支（`:560-562`）不清 `_p + ".void"`，也不 `_j.VOID_MARK_LOST.discard(_p)`；只有新代那两个路径被摘（`:581-588`）
- **证据**：探针 `test_p3_orphaned_mark_after_a_second_rewind_whose_rename_succeeded`、`…_orphaned_lost_entry_…`。序列：第一次 `/rewind` → `sync_meta` 不成 → `bump_epoch` 抛 → `_void_old_journal` 改名不成（文件被占）→ 落 `.void`（或标记也没写成 → `VOID_MARK_LOST`），`self.epoch` 退回旧代、日志仍绑在 `_p`；路由照报「已回退」（`routes.py:443-447`）。第二次 `/rewind` → `sync_meta` 又不成 → 这次改名成了 → `_p` 挪成 `<sid>.<ep>.void.jsonl`，`epoch` 再退回旧代、下一次 emit 在 `_p` 新建 rewound 文件。此时 **上一轮的 `.void`（或登记）还指着 `_p`**：`is_void=True`、`head_info.void=True`、`scan.void=True reason='write_failed'`、`journal_plan=(0,0,False)`、`_resume_frozen=None`、`tail_plan=0`。盘上：`<ep>.jsonl`（新）、`<ep>.jsonl.void`（孤儿标记）、`<ep>.void.jsonl`（上一轮的作废内容）并存
- **后果**：这份 rewound 日志其实是好的（只覆盖第二次回滚之后），却直到下一次换代成功或删会话之前每次冷建都整份不用：历史走转写合成（精确重放降成合成逼近）、尾部先行也起不来（`_tail_segment` 拒）→ 大会话切回 / 重启后首屏等同步合成。不丢数据（转写是真源）。HEAD 上 `restore` / `journal_plan` / 尾部先行已经这样，修复没有引入、只是多两个读者同口径；触发要两次 `/rewind` 的 meta 都落不成而改名只失败第一次——少见
- **修法**：`_void_old_journal` 里改名成功之后顺手清掉指着的两个旧来源：`_remove(_p + ".void")` 与 `_j.VOID_MARK_LOST.discard(_p)`（改名失败那一支保持现状）。量具：两条探针搬进 `tests/test_v4_tail_first.py`，期望改成 `is_void=False`。**存量、不是本轮修复带入，不计修复轮次**；要不要在本批次顺手修由主会话定

### T-1【已证实】`_tail_segment` 经门面认 `VOID_MARK_LOST` 那一半没有有效量具：唯一声称钉它的用例（HEAD 既有）后半段看错了目录、空过

- **位置**：`tests/test_v4_tail_first.py:712-748`（`test_void_mark_write_failure_still_voids_within_the_process`）：`:737` 的 `monkeypatch.undo()` 把 `box` 夹具（`:41-64`，同一个 `monkeypatch` 实例）打的 `ES._JOURNAL_DIR`（`:50`）一并撤了 → `:741` 的 `reborn` 绑到默认目录、`:743` 的 `reborn.last_seq == 1` 与 `:747` 的 `tail_plan(s) == []` 看的是那里不存在的文件。`:740` 那条 `head_info().get("void") is True` 显式传了目录，是真的
- **证据**：沙箱变异 `tail_segment_ignores_void`（去掉 `_tail_segment` 的作废判定）→ rw5 红、rw6 绿；`tail_segment_mark_only`（绕过门面只看盘上标记）→ 全绿；调试探针在 rw6 形态下打印 `path_eq_old=False exists(jp)=False`（`.temp/audit_r3/` 沙箱内，已删）
- **后果**：测试侧。`v4rebuild.py:286-289` 注释里「只在本进程里记着的都算」对 `_tail_segment` 这一环没人钉；有人改回只看盘上标记不会红。产品行为本身对（探针 `test_p6_p7_…`：只有本进程登记时真账本 `(False, 0)`）
- **修法**：rw6 不在用例体里调 `monkeypatch.undo()`——用 `with pytest.MonkeyPatch.context() as mp:` 给 `builtins.open` 打局部补丁，或只还原 `open` 一个；再在 `test_v4freeze.py`（没有 `box`）补一条「只剩 `VOID_MARK_LOST` → `_tail_segment == (False, 0)`」。`test_v4freeze.py:758-786` 那条新用例也用了 `monkeypatch.undo()`，现在不空过（文件里没有靠 `monkeypatch` 的 autouse 夹具），同样建议换写法防将来

### T-2【已证实】「门面在 `journal is None` 时不抛、回 False」没有量具

- **位置**：`src/eventlog/store.py:485-488`；`tests/` 无对应用例
- **证据**：沙箱变异 `store_void_facade_no_none_guard`（`return bool(j.is_void())`）四份定点全绿。行为本身对（探针：`journal=None → (False, False)`）
- **后果**：测试侧、小。只有替身账本走得到这一支
- **修法**：一行断言：`store.journal = None; assert store.journal_is_void() is False and log.journal_is_void() is False`

### T-3【已证实】`drop_journal` 清 `VOID_MARK_LOST` 这一步没有量具（HEAD 既有那一行，修复没碰）

- **位置**：`src/eventlog/store.py:70`；`tests/test_v4_tail_first.py:750-760` 只钉了 `.jsonl.void` 标记文件被删
- **证据**：沙箱变异 `drop_journal_keeps_void_lost`（去掉 `_j.VOID_MARK_LOST.discard(p)`）全绿。行为本身对（探针：`drop_journal` 之后 `登记在=False`，同路径再建 `is_void=False`）
- **后果**：测试侧、小。漏了也只是登记表多一条死路径（同 sid 再建会换新代、路径不同），不会误判
- **修法**：rw6 或 T-1 补的那条末尾加 `assert jp not in ES._j.VOID_MARK_LOST`（经 `drop_journal`，不是手工 `discard`）

## 已核查无问题

| 项 | 结论 | 怎么核的（含手段自检） |
|---|---|---|
| `is_void()` 的两个来源与异常兜底 | `journal.py:95-98`：`os.path.exists` 不抛、`in set` 不抛，`except Exception: return False` 是防御；与 HEAD 两处内联写法逐字相同 | 读码 + git diff 对照 |
| `_resume_frozen` 拒绝时不留副作用 | 回 None 在 `set_marks` / `read_from` / `attach_frozen` 之前；`rebuild_main` 之后 `journal_marks()` 有 120 条是 `journal_plan → scan()` 扫描时 `note()` 记回的（`journal.py:398-399`），不是索引装回来的；这些回滚前的号不会被回滚后的切点命中（seq 只增），`_resume_after` 的 `journal_offset_of` 对它们恒 None | 位置探针（没扫过的冷账本上 0 条）；「判定挪位」变异只有它红 |
| 作废日志上还能不能冻 | 能：回滚后 22 个回合以上，`_resume_after` 对回滚后的切点找得到位置 → `Frozen.create` 新建（`v4feed.py:2329-2333`，先删旧的）→ 索引 `resume` 指进作废文件；下一次冷建 `_resume_frozen` 仍拒 → `reset_frozen` 删掉 → 合成。白冻一趟，但回滚前的行进不来；HEAD 对作废日志本来也是每次合成 | 读码推演（冻结内容来自投影行、不来自日志） |
| `v4_main_feed` 的三条冷建入口 | 同步整份（`:221`）、尾部先行（`:214-219` → `_cold_tail_first` 回 None 退回同步）、后台全量（`:355`）对作废日志都归到 `rebuild_main` 的拒绝路；零产出走 `_empty_feeds` 不入册（`:243-250`），不入错册 | 端到端两条探针走真注册表 |
| `_swap_full` 补投不读作废日志 | `log_replayed=False` → 只收 `synth_done_ms` 之后的 `_full_live`（`v4hub.py:442-449`），`_catch_up` 不调 | 读码 + 后台全量探针打印 `log_replayed=False` |
| 改名成功的 `.void.jsonl` 与 `is_void` 的 `.jsonl.void` 不串 | 拼法不同（`store.py:559` vs `journal.py:96`）；`drop_journal` 的 `pats` 两个都覆盖（`:65`） | 探针 + 读码 |
| `_tail_segment` 判定挪出 `try` 会不会漏异常 | 真门面 `is_void()` 自带兜底不抛；会抛的只有替身——`tail_plan:329` 在 `try` 里、`:350` 不在但上游 `_cold_tail_first:553` 兜 `Exception → None`（退回同步），结局与拒绝相同 | 读码 |
| 两处门面 docstring 与实现 | `store.py:486`「见 `SessionJournal.is_void`」、`log.py:80`「文件完好、序号连续也不行」与实现一致；`_resume_frozen` docstring（`v4rebuild.py:179-187`）「接得上 = 日志没被作废、…」与代码逐句对得上；`_tail_segment:286` 注释如实写明「没有门面的账本照旧只看盘上」 | 逐句对 |
| 新注释无来历坐标 | `journal.py:92-94`、`store.py:486`、`log.py:80`、`v4rebuild.py:185-187, 286` 无版本号 / 日期 / 轮次 | 人工逐句（`test_comment_hygiene` 未运行，见未覆盖） |
| 函数长度 | `_resume_frozen` 31 行、`_tail_segment` 25 行、`is_void` 7 行 | 读码数过（`test_function_length` 未运行，见未覆盖） |
| 交接文档阶段 J 第一行（B P1-1） | 与实现一致（`is_void` 两来源、门面两处、`_resume_frozen` 先判、`_tail_segment` 走门面退回看标记） | 逐句对 |

## 未覆盖范围

- 第 2 轮 B 域其余条目（P3-1～P3-4、T-1～T-3 的整改）不在本轮派单内，没复审。
- A、C 两域一字未读。
- 带真实转写的端到端（`session_id` 指向会话库）：探针的 `session_id=None`，合成段零产出；「合成出来的历史对不对」是转写合成那条路的事，与本修复无关。
- 跨进程重启后 `VOID_MARK_LOST` 来源的作废状态消失（标记没写成的那一路）——`journal.py:34-35` 注释已写明是设计边界，没探。
- `_catch_up` 在「全量建到一半日志才被作废」的竞窗里会读作废日志的尾：`_swap_full` 必须恰好落在 `_void_old_journal` 与 `v4_invalidate_main` 两条相邻语句之间（`routes.py:427-433`，中间只有一句 `log.warning`），之后 `v4_invalidate_main` 照样摘掉这份全量、下一拍对账重建——【推演】窗口微秒到毫秒级、自愈，存量、没探。
- 结构守卫十份、`test_comment_hygiene`、`test_function_length`、`tests/js/*`、`test_big_session.py`、`test_regression_isolated.py` 未运行（派单只放行四份定点）。
- 真机：文件被占用的真实触发率、两次换代失败叠加的真实概率。

## 残余风险 / 需用户裁定项

- **P2-1 要不要在本批次顺手修**：一行清理 + 两条量具；不修的话两次失败的会话在下次换代成功 / 删会话之前每次冷建都是合成（不丢数据）。
- 沿用交裁定的：`_tail_segment` 要不要信 `_broken` 日志的连续尾段；`read_from` 要不要拿日志锁。

## 自验基线

- **沙箱**（`.temp/audit_r3/sbx`：`src` + `tools` + conftest + 四份定点 + `tests/helpers` + `pytest.ini` 的副本，脚本 `.temp/audit_r3/mut_r3.py`）。**隔离自证**（被测进程自己报，`-s` 打印）：`APP_DIR` / `STATE_DIR` / `DATA_DIR` / `TOOL_DATA_DIR` / `HOME_DIR` / `CONFIG_FILE` / `_JOURNAL_DIR` / `_WSEQ_DIR` / `tempfile.gettempdir()` 9 条全在
  `D:\AI_PROJECT\frontend-console\.temp\audit_r3\sbx\…` 下、D 盘、不在 C 盘。干净基线 **157 过**。
- **沙箱变异 10 个**（旧片段恰好命中 1 次才写；还原后基线绿）：`resume_ignores_void` 红 2 / `journal_void_only_marked` 红 2 / `journal_void_only_lost` 红 3 / `store_void_facade_off` 红 4 / `log_void_facade_off` 红 4 **必红如预期**；
  `tail_segment_ignores_void` 红 2（rw5 + `test_the_tail_segment_itself_refuses_a_voided_journal`；rw6 绿 → T-1）；`tail_segment_mark_only` 仍绿（→ T-1）；
  观察项 `store_void_facade_no_none_guard` / `drop_journal_keeps_void_lost` / `resume_void_check_after_marks` 四份定点全绿（前两条 → T-2 / T-3；第三条由位置探针钉住）。
- **探针**（`tests/test_zz_audit_r3_b.py` 临时入口装入 `.temp/audit_r3/probe_r3.py` 10 条，conftest 隔离闸门 autouse；入口用完即删，探针源与日志 `run1-3.log` 留在 `.temp/audit_r3/`）：**10 过**。
  第一遍 2 条红全是探针自己的错（拿 `journal_marks()` 当「索引没装回」的证据——那是 `scan()` 记回的；删文件前没关原账本的句柄），改正后全绿。**探针自身的变异自检**（装进沙箱跑）：无变异 10 过；`resume_ignores_void` → 4 红（同账本端到端、尾部先行那条、四读者口径、位置）；`resume_void_check_after_marks` → 只红「位置」1 条。
- **定点 pytest（真实树）**（`PYTHONDONTWRITEBYTECODE=1`、`-p no:cacheprovider`，不设 `FC_TEST_TMP` / `TEMP` / `TMP`、不传 `--basetemp`）：`test_v4freeze` / `test_v4rebuild` / `test_eventlog` / `test_v4_tail_first` → **157 过**（`test_v4_tail_first` 那条存量偶发红这一遍没出现）。
- **未运行**：全量、node、结构守卫、`test_comment_hygiene`、`test_function_length`、`test_big_session`、`test_regression_isolated`。
- **空结果自检**：「修复有效」不是靠用例绿——拿掉修复两条用例必红、4 条探针必红；「改名成功不误伤」有对照（同一条探针里 `is_void=False` 且续放仍 None、靠偏移落空）；「四读者一致」五种状态两头都有（正常日志续放接得上）；「位置」靠只有它红的变异钉。
- **过程**：没改任何被测对象；没 `git add` / `commit` / `stash` / `checkout` / `reset`；Bash 里没写内联 Python / heredoc；没读没打印密钥；没派子代理；没连 9222、没起浏览器；没碰 `.temp/mut_v4fz/`。
  收尾 `git status` 仍 45 项、与开工时一致，`tests/` 下无 `test_zz_*` 残留；探针产物只落工程内 `.temp`。

## 好活点名

- 修法把「作废」收成日志自己的一个判定、四个读者共用，比审计建议的「门面里直接摸 `journal.path` + `VOID_MARK_LOST`」干净——`head_info` / `scan` 改调它之后表达式一字不变，没有引入第三种口径。
- 两条新用例走的是真实失败分支（`on_prepare` 回 False + `replace_retry` / `builtins.open` 打桩），不是手工摆状态；`FZ._st` 与 `store._st` 同模块这个细节用对了。用例 2 的 `finally` 摘登记，没把 `VOID_MARK_LOST` 漏给后面的用例。
- `test_the_tail_segment_itself_refuses_a_voided_journal` 把「有门面」与「无门面退回看盘上」两支都钉了，派单 (6) 一半的答案已经在量具里。
- 整改情况表如实写了「没有照审计建议写、判定收在一处」，交接文档阶段 J 那一行与代码逐句对得上。

## 整改情况（主会话，2027-01-02）

三轮之内没有 P0 / P1，不再对抗，直接进终审。本轮的一条 P2 与三条 T 照修（不计修复轮次）；沙箱变异（工程内 `.temp`，被测进程自报路径在沙箱内）每个修复点各一个变异必红、还原后基线绿。

| 条目 | 处置 | 怎么改的 | 量具 |
|---|---|---|---|
| P2-1 | **已修（本批次顺手修，存量）** | `_void_old_journal` 改名成功那一支加 `else`：删掉 `_p + ".void"`、`VOID_MARK_LOST.discard(_p)`——上一回改名没成时留下的作废来源指着的就是这个路径，接下来以 rewound 新开的日志还用它。改名失败那一支保持现状。两次回退叠出来的孤儿状态就此关上，不是只让某几个读者绕开 | `tests/test_v4freeze.py` 新增两条（探针搬进来、期望改成「不作废」）：标记来源 `test_an_orphaned_void_mark_does_not_void_the_next_rewound_journal`（两次真实失败分支：`.void` 落下 → 改名成功 → 标记清掉、门面 / `head_info` / `scan` 都不判作废、尾窗可用）；登记来源 `test_an_orphaned_lost_entry_does_not_void_the_next_rewound_journal`。变异 `orphan_mark_kept` / `orphan_lost_kept` 必红 |
| T-1 | 已修 | `tests/test_v4_tail_first.py` rw6 用例的两个补丁放进 `monkeypatch.context()`，不再整份 `undo()`；补「绑回的还是那份旧代日志」与「`_tail_segment` 自己认本进程的登记」两句，末尾改成经 `drop_journal` 摘登记。`tests/test_v4freeze.py` 里同样写法的那条一并换成局部补丁；登记来源那条顺带钉「只凭本进程的登记，尾段重放这一层就不认」 | 变异 `tail_segment_mark_only`（绕过门面只看盘上标记）必红 |
| T-2 | 已修 | 新增 `test_the_void_facade_of_a_store_without_a_journal_is_false`（绑定着日志回没作废；`journal = None` 不抛、回 False） | 变异 `store_void_facade_no_none_guard` 必红 |
| T-3 | 已修 | 新增 `test_dropping_the_journal_forgets_the_in_process_void_register`（经 `drop_journal`，不是手工 `discard`） | 变异 `drop_keeps_void_lost` 必红 |

沿用交裁定的：`_tail_segment` 要不要信 `_broken` 日志的连续尾段；`read_from` 要不要拿日志锁。
