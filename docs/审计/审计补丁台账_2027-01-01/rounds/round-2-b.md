# 对抗审计复审报告（第 2 轮 · 域 B）：工作区，相对 `1c7f9c5d`（v4.2.0-a021）

- **轮次**：第 2 轮 · 域 B 复审（只复审第 1 轮 B 域各条的修复与整改带进来的新改动，不扩大范围）
- **git 版本**：`1c7f9c5d80bd948f3afdf8a1a31462cdb73852b7`（v4.2.0-a021）之后的工作区未提交改动——「投影分层 + 直达取页 + 导轨两条」
  第 1 轮审计后的整改
- **审计日期**：2027-01-02
- **行号基准**：工作区，相对 `1c7f9c5d`。本域整改触到的文件：`src/eventlog/store.py`、`src/eventlog/journal.py`、`src/eventlog/log.py`、
  `src/harness/v4rebuild.py`、`src/harness/v4feed.py`（`_journal_path` 一处）、`tests/test_v4freeze.py`；依赖只读：`src/harness/v4hub.py`、
  `routes.py`、`v4freeze.py`、`web/js/harness/v4store.js`（`/v4/older` 契约）、交接文档阶段 I、`.temp/mut_v4fz.py`
- **审计方法**：逐条重读修复处的代码与调用方（不读回执）+ 20 条行为探针（隔离闸门 autouse，产物落工程内 `.temp/audit_r2/b/`）+
  沙箱变异 10 个（工程内 `.temp/audit_r2/b/sbx` 副本，被测进程自报路径在沙箱内）+ HEAD 对照沙箱（`git archive`）+ 定点 pytest 六份。
  只审不改。
- **范围**：第 1 轮 B 域报告（`rounds/round-1-b.md`）P2-1～P2-4、P3-1～P3-5、T-1～T-4 的修复、它们触到的调用方、整改新补的测试；
  未修交裁定项只核说明是否属实。A、C 两域只读到能回答本域问题的深度。

## 结论

**FAIL**：P0 = 0、**P1 = 1**、P2 = 0、P3 = 4、T（测试与文档，按 P2 报）= 3。

第 1 轮 13 条里 10 条已修好且量具钉得住（字节账两条、`.tmp`、门面、三条注释、T-1～T-4），P2-3 只修好重启后那一半
（同进程写失败仍同步整份，HEAD 也如此，见更正）。**审 P3-2 的修复时发现它只修了标题里的 `_broken`、没修 `.void`，而 `.void`
那半不是「声明过头」而是真缺陷**：`_resume_frozen` 是唯一不认作废标记的读者，`/rewind` 换代失败且日志改名失败时，冷建把
回滚前的历史整份接回来（P1-1）。另有两处修复没有量具（T-1 / T-2）。

## 第 1 轮各条复审

| 条目 | 结论 | 依据（文件:行号 / 探针 / 变异） |
|---|---|---|
| P2-1 折叠后逐出多摘账 | **已修好** | 探针 `test_p2_1_six_folded_turns_then_cap_bytes_account_equals_truth`：第 1 轮同一样本（六回合各一条 1.8MB 中文 cli_stream、折 5 次，再六条折不动的 raw → 硬上限逐出）现在 **账 7200679 == sum(_wlen) == 真实 7200679**（第 1 轮：账 7.20MB、真实 10.81MB）。`_measure`（`store.py:117`）与 `journal.append` 落盘（`journal.py:172-173`、`:182`）同一口径：`ensure_ascii=False`、`separators=(",", ":")`、末尾换行 +1。`_maybe_compact` 遍历期间不从 deque pop（`_cap_bytes` 在它返回之后才跑，`store.py:336-338`）；58 条逐条核对 `_wlen[i]` == 该条此刻的序列化大小，0 条不符。变异 `fold_no_debit`、`fold_no_wlen_sync`（后者是我加的：只拿掉 `self._wlen[i] = now`）各必红 |
| P2-2 日志写不成按字符估 | **已修好，无量具（T-1）** | 探针 `test_p2_2_journal_down_counts_bytes`：关停日志后十条 300KB 中文事件 **账 3001291 == 真实 3001291**（第 1 轮比值 3.00）；日志正常时同内容 3001301 == 真实，两条路只差 sid 长度。但改回按字符数的变异在 `test_v4freeze` / `test_v4rebuild` / `test_eventlog` 全绿——整改情况表记的两条量具都不走日志写不成的路 |
| P2-3 续放接不上时跳过尾部先行 | **部分修好** | 重启后写失败（`_broken` 随进程消失、文件尾缺那条、meta 水位在前）：`_needs_tail_first=True` → 尾部先行成立（660 行、63ms）→ 后台全量**是续放**（装上冻结区、396 行、`log_replayed=True`）✓。同进程写失败（第 1 轮触发链原样）：`_needs_tail_first` 现在返回 True 了，但 `_cold_tail_first` → `tail_plan` → `_tail_segment`（`v4rebuild.py:279-280`）拒绝 `_broken` 日志 → 尾部先行起不来 → 退回同步整份；叠加 P3-2 的修复 `_resume_frozen` 也拒绝 → 整份合成。探针 `test_p2_3_same_process_write_failure_still_goes_sync_full`。HEAD 上 `_tail_segment` 同样拒绝（`git show HEAD:src/harness/v4rebuild.py` 第 217 行），所以这不是回退、是没修到的那一半（见更正 1） |
| P2-4 `/v4/older` 的 `broken` 约定 | **已修好**（文件在 C 域，只核路由说明与三条取页路） | `routes.py:893`「前端照『没取到』停在这一页」：`loadOlder`（`v4store.js:417` 空页 → `more=false` 停住）、`loadPage`（`:510` `add` 空 → 回 false）、`fillGap`（`:545` `j.broken` → 不动缺口、回 false）三条现在都符合 |
| P3-1 `floor_seq` 注释 | **已修好** | `store.py:98-100`、`:347-348`、`:159` 三处与 `_cap_bytes` / `events_after` 对得上 |
| P3-2 `_resume_frozen` 不查 `_broken` / `.void` | **部分修好 → P1-1、P3-1、T-3** | `_broken` 这一半已修：位置对（`frozen_ready` 之后、`journal_set_marks` 之前，拒绝时不动位置表，`v4rebuild.py:184-191`），变异 `resume_ignores_broken` 必红。**`.void` 这一半没修**，且第 1 轮「实际上安全」的判断对它不成立（P1-1）。`_broken` 这一半带出 P3-1 |
| P3-3 `drop_journal` 漏 `.tmp` | **已修好** | `.tmp` 的名字就是 `idx_path + ".tmp"`（`v4freeze.py:301`）= `<sid>.<epoch>.frozen.json.tmp`，与 `pats` 第五项对上；`left` 按同一份 `pats` 查（`store.py:74`）。探针：`.tmp` 删掉；文件被占用时 `left` 的告警里报得出它；sid 前缀相近的另一个会话的冻结区不动（`_safe_name` 不含点号，`%s.*` 不跨会话）。变异 `drop_keeps_tmp` 必红 |
| P3-4 穿透门面取路径 | **已修好** | 门面 `log.py:70-73` / `:75-77`；`frozen_ready`（`v4rebuild.py:169`）与 `_journal_path`（`v4feed.py:2152-2154`）都走门面。「直接调会红五条」**属实**：沙箱变异 `frozen_ready` 改成 `s.log.journal_path()`，`test_v4_tail_first` 新红正好 5 条（`_FakeLog` 没有 `journal_path`） |
| P3-5 「单个回合就很大」注释 | **已修好** | `store.py:98-99` 与 `_cap_bytes` 的行为对得上（当前回合不丢、下一回合开始再判） |
| T-1 `_wbytes` 空断言 | **已修好** | `test_v4freeze.py:991` 断言验的是「信封上没有下划线开头的键」，真有人把 `_wlen` 写到信封上会红。注意它只在不折叠的小窗上成立——折叠会把 `_folded` 写到信封上（存量设计，探针 `test_t1_…` 确认键集合就是 `['_folded']`） |
| T-2 缺「折叠 + 逐出」用例 | **已修好** | `test_a_folded_event_is_debited_by_its_folded_size_when_it_leaves`（`:1006-1026`）两半各被一个变异钉住 |
| T-3 文档 `_wbytes` | **已修好** | 交接文档第 99 / 180 行已是 `_wlen`，全文无 `_wbytes` |
| T-4 对账端到端的解释 | **已修好** | 交接文档第 146 行「两条路都能发出第二份，端到端分不清；换代那一拍由函数级用例钉」与代码一致：`_v4_main_recheck` 换代后 `sent` 接新快照（`routes.py:946-949`），循环 `sent = _sent`（`:1221`）；越窗补快照只在 `poll=None` 且 `can_resume` 为假时兜底（`:1175-1185`） |
| 未修交裁定：`read_from` 要不要拿 `journal._lock` | **说明属实** | `read_from`（`journal.py:145-161`）单独开句柄逐行读、不拿锁；读到半行 `_decode` 为 None 被跳过 → seq 断 → `_resume_frozen` 回 None → 整份重放，慢一次、不丢数据。拿锁的话 `append`（在 `store._lock` 内调 `journal.append`，`store.py:325`）会被整段读拖住，整个会话的 emit 跟着等。两头都如实 |

### 对第 1 轮判错之处的更正（不覆盖历史发现）

1. **P2-3 的触发条件写宽了**：「这一批之前同样的盘满之后 `_needs_tail_first` 按日志大小会返回 True，首屏先给尾部」——同进程里
   `_tail_segment` 在 HEAD 就拒绝 `_broken` 日志，首屏同样是同步整份；只有**重启之后**（`_broken` 随进程消失）才先给尾部。
   本轮探针把两种都跑了。结论不变（是慢不是坏）。
2. **P3-2「实际上安全」只对 `_broken` 成立**：seq 逐条连续的检查比 `_broken` 严，但作废日志（`.void` / `VOID_MARK_LOST`）
   完好又连续，连续性检查拦不住。标题点到了 `.void`，正文没探、判成了 P3——它是 P1-1。
3. **T-1 证据句「信封上折叠后的大小叫 `folded_bytes`」不准**：`folded_bytes` 是「折掉了多少字节」（修前 = 原文全长，
   修后 = 原记账 − 折后大小），且全仓没有读方（`git grep folded_bytes` 只有 `store.py:416` / `:418` 两处写）。

## 发现明细（修复本身带出来的，按等级倒序）

### P1-1【已证实】`_resume_frozen` 不认作废标记：`/rewind` 换代失败且日志改名失败时，冷建把回滚前的历史整份接回来

- **位置**：`src/harness/v4rebuild.py:184-204`（`_resume_frozen`，只有 `_broken` 判定、没有 `.void` 判定）；对照三处认 void 的读者：
  `journal.py:257`（`head_info`，docstring `:253-254`「调用方不得采信这份日志」）、`:374-380`（`scan` → `write_failed`）、
  `v4rebuild.py:282-283`（`_tail_segment`）。被违反的声明：`routes.py:422-425`（`/rewind` 失败分支「下一次对账按已截断的转写
  重新合成（不然 realign 拿回的还是回滚前的全量快照）」）与 `store.py:542-547`（`_void_old_journal`「回滚历史不靠改名成功才守得住」）
- **证据**：探针 `.temp/audit_r2/b/probe_void.py`，走**真实的** `bump_epoch` 失败分支（`on_prepare` 回 False；改名失败用
  `replace_retry` 打桩模拟文件被占用），再按路由失败分支之后的动作补一条 ⏪ 提示行，然后用另一个进程形态（`_cold`：新
  `SessionEventLog` + `restore`）冷建。改名失败、`.void` 标记落在旧文件旁、文件原地不动时：
  `scan.void=True reason=write_failed`；`journal_plan=(0,0,False)`，带 `live_tail` / `tail_broken` 也是 `(0,0,False)`；
  `tail_plan`（尾部先行的读者）给出 0 条；`_needs_tail_first=False`（日志尾 == 水位，短路）；**而 `_resume_frozen` 返回 253 条、
  装上冻结区**；`rebuild_main` 整条路 **661 行 = 回滚前 660 行 + ⏪，回滚前的提问全在**。连 `.void` 标记也没写成
  （`VOID_MARK_LOST`）那一路一样：`_resume_frozen` 返回 252 条。对照：改名成功（旧文件成了 `.void.jsonl`、原地是新文件）→
  续放接不上（偏移落空）→ 整份合成，只剩 1 行——说明「接上」不是探针假阳。
- **触发条件链**：(1) 会话有冻结区（约 22 个回合以上，正常使用即有）；(2) `/rewind` → `sync_meta` 落盘不成 → `bump_epoch`
  抛 `RuntimeError`（`store.py:526-535`）；(3) `_void_old_journal` 改名旧日志不成（Windows：文件被杀毒 / 索引器 / 并发读者占着，
  `store.py:555-558`）→ 落 `.void` 标记（或标记也没写成 → `VOID_MARK_LOST`，`:559-566`）；(4) 路由 `v4_invalidate_main`
  （`routes.py:431-433`）→ 下一拍对账冷建 → `_needs_tail_first` 短路 → 同步 `rebuild_main` → `_resume_frozen` 读原地那份作废日志，
  seq 连续 → 接上。重启后同样：`restore` 虽然不采信它的末号（`store.py:613-616`），日志仍绑回同一路径（`:626`），冷建照旧接上。
  两次失败叠在一起，少见；但这正是 `.void` 机制为之设计的场景，其余三个读者都认它。
- **后果**：用户点了回退、界面提示「已回退 N 个回合」，切回 / 重连之后那几个回合原样都在（基座的上下文已是回退后的），
  并且每次冷建都如此，直到会话删除。就是 `_void_old_journal` 与 `/rewind` 失败分支明写要防的「回滚掉的历史随旧代日志复活」。
- **修法**：`_resume_frozen` 在 `frozen_ready` 之后加作废判定，为真回 None（随后 `rebuild_main` 走 `journal_plan` →
  `write_failed` → `reset_frozen()` 清掉回滚前的冻结区 → 转写合成）。harness 不 import `eventlog.journal`，经门面取：
  `SessionEventLog.journal_is_void()` → `store.journal` → `os.path.exists(j.path + ".void") or j.path in _j.VOID_MARK_LOST`
  （`store.py` 已 import `_j`），替身账本用 `getattr` 防。量具：探针第二条搬进 `tests/test_v4freeze.py`（真实 `bump_epoch`
  失败分支 + `replace_retry` 打桩），变异「拿掉 void 判定」必红。

### P3-1【已证实】P3-2 的修法让「日志标坏但冻结点之后完好」的会话从精确续放退成同步整份合成

- **位置**：`src/harness/v4rebuild.py:187-188`
- **证据**：探针 `test_p3_2_the_broken_check_is_reachable_end_to_end`（真 `v4_main_feed`）：`_broken` 置位、文件完好 →
  `frozen=False rows=0`（零产出临时实例、不入册；真实环境里是转写合成）；不置位 → `frozen=True rows=396`。第 1 轮已指出
  seq 连续性检查比 `_broken` 严——这个判定对正确性没有贡献。
- **后果**：同进程写失败（盘满 / 事件序列化不了）且失败的那条在冻结点**之前**（之后又聊了 22 个回合以上才闲置回收）→ 切回时
  首屏等同步合成（大会话数秒）、历史从精确重放降成合成逼近。相对 HEAD（那时没有冻结区、`_tail_segment` 同样拒绝）不是回退，
  相对第 1 轮时点丢了续放。附带：这一行 `getattr(getattr(s.log.store, "journal", None), "_broken", False)` 穿透门面直摸
  `eventlog` 内部，与同一轮 P3-4 的方向相反（`_tail_segment` 同写法是存量）。
- **修法**：需用户裁定。(a) 去掉 `_broken` 判定、把 docstring 改成「behind 的口径与 journal_plan 同；`_broken` 靠 seq 连续性兜」
  （第 1 轮给的第二选项）；(b) 保留则经门面方法取（与 P1-1 的 `journal_is_void` 同处加一个）。

### P3-2【已证实】`tail_seq` 三处 docstring 说「末尾是残行返回 None」，实现返回残行之前最后一条完整行的序号

- **位置**：`src/eventlog/journal.py:87-88`、`src/eventlog/store.py:481`、`src/eventlog/log.py:76`；实现 `journal.py:102-111`
- **证据**：探针 `test_tail_seq_edges`：文件尾手工接半行 → `tail_seq()` = 4（最后一条完整行的序号），不是 None。
- **后果**：无行为影响——None 与「小于水位」都让 `_needs_tail_first` 不短路；声明不符。
- **修法**：三处改成「末尾的残行不认，取它之前最后一条完整行；读到的这一段里没有完整行返回 None」。

### P3-3【已证实】`tail_seq` 只读末尾 256KB：最后一条事件自己超过 256KB 时读不到完整行，`_needs_tail_first` 照旧走尾部先行

- **位置**：`src/eventlog/journal.py:97`（`max(0, size - 262144)`）；`src/harness/v4rebuild.py:386-389`，docstring `:383`
  「日志也没落后账本水位的会话不走」
- **证据**：探针 `test_tail_seq_last_event_bigger_than_the_window`：末条 293KB → `tail_seq()` 为 None；再追加一条小的 → 4。
  探针 `test_p2_3_a_huge_last_event_defeats_the_short_circuit`：有冻结区、日志没落后、末条 300KB → 日志尾 None、水位 421 →
  `_needs_tail_first=True`；追加一条小的之后 → 422 → False。
- **后果**：末条是一个大工具结果（>256KB）且紧接着闲置 5 分钟被回收的会话，切回时走「先给尾部、再整窗换上来」的白折腾
  （后台全量仍是续放，不会慢几秒）——比第 1 轮 P2-3 的后果轻一档。另：`tail_seq()` 的调用没像同函数另三处探测那样兜
  `try`（`_path` 为 None 之类抛的是 TypeError，不是它自己接的 OSError）。
- **修法**：窗口里第一条完整行之前还有被切断的片段时按块往前再读一块（照 `last_seq()` 的块回读写法），或 docstring 写明
  「末条超过 256KB 时按大小判」；调用处与另三处一样包 `try/except Exception`。

### P3-4【已证实】`store.py:138` 的注释「写不成的那条按字符数粗估」在 P2-2 修复后过期

- **位置**：`src/eventlog/store.py:138`；另 `:132`「每条落盘的字节数」——折叠后 `_wlen[i]` 记的是折完之后的大小（`:421`），
  不再是落盘那个数
- **证据**：`store.py:327` 已是 `written = _measure(env)`（UTF-8 字节 + 1）。
- **后果**：无。
- **修法**：`:138` 改「写不成的那条按它本来会落盘的字节数记」；`:132` 改「每条此刻的大小（字节账摘账用；折叠后按折完的改）」。

### T-1【已证实】P2-2 的修复没有量具

- **位置**：`tests/test_v4freeze.py`（没有任何用例走日志写不成的路并核字节账）；`round-1-b.md` 整改情况表 P2-2 行
- **证据**：沙箱变异 `p2_2_chars_not_bytes`（`written = _measure(env)` 改回 `len(json.dumps(env, ensure_ascii=False))`）在
  `test_v4freeze` + `test_v4rebuild` + `test_eventlog` 全绿。整改情况表把它记在「同上用例与
  `test_byte_account_drops_what_the_full_window_evicts`」名下，两条用的都是正常日志。
- **修法**：补一条「关停日志 → 追加中文事件 → `_bytes == sum(_wlen) == 真实 UTF-8 字节`」（探针
  `test_p2_2_journal_down_counts_bytes` 可直接搬进 `tests/test_v4freeze.py`）。

### T-2【已证实】`_needs_tail_first` 的「`tail_seq()` 读不到（None）→ 不短路」分支没有量具

- **位置**：`src/harness/v4rebuild.py:388`；`tests/test_v4freeze.py:484-489`（只用 monkeypatch 给整数返回值）
- **证据**：沙箱变异 `tail_first_none_short_circuits`（None 当作与水位相等）全绿。
- **后果**：测试侧。残行 / 没有文件 / 末条超 256KB 时若有人改成「读不到就短路」，第 1 轮 P2-3 的形态回潮而没人红。
- **修法**：补「日志尾真接半行 → `_needs_tail_first` 仍按大小判」（真写半行，不 monkeypatch 返回值）。

### T-3【已证实】用例 docstring 与交接文档说「端到端走不到这一层 / journal_plan 在更前面拦」不属实

- **位置**：`tests/test_v4freeze.py:636-637`；交接文档阶段 I 第 182 行
- **证据**：`rebuild_main`（`v4rebuild.py:219-225`）里 `_resume_frozen` **先于** `journal_plan`；探针走真 `v4_main_feed`，
  正是靠这一层拦（置位 → 零产出；不置位 → 396 行续放）。端到端走得到，而且可以钉（`feed._frozen` 是否为 None 就分得开）。
- **后果**：用例本身钉得住（变异必红），说明写反了；按它去补量具会漏掉端到端那一层。
- **修法**：两句改成「端到端也走得到（`_resume_frozen` 在 `journal_plan` 之前），这里钉函数级判定；端到端由 P1-1 的用例一并钉」。

## 已核查无问题

| 项 | 结论 | 怎么核的（含手段自检） |
|---|---|---|
| `_measure` 与 `journal.append` 同口径 | 同：`ensure_ascii=False`、紧凑分隔符、换行 +1、`os.write` 返回的就是 `len(blob)` | 读两处逐字比；探针 58 条逐条 `_wlen[i]` == 序列化大小、0 条不符 |
| `_wlen[i]` 与 `_events[i]` 对齐 | 对齐：`_wlen.append` 紧跟 `journal.append` / `mark`（`store.py:325-330`），`mark` 不抛（`journal.py:114-123`）；`_maybe_compact` 遍历中不 pop；`_cap_bytes` / `_evict_transient` / 两处 `clear` 成对 | 探针 `test_p2_1_folded_wlen_is_measured_once_and_aligned` |
| 折叠后 `folded_bytes` 的口径 | 现在是「折掉了多少字节」（样本 1798664 ≈ 原大小 − 折后），与 `now` 两次量的差只是那几位数字；全仓没有读方 | `git grep folded_bytes`；探针打印 |
| `_cap_bytes` 与窗满摘账减的量 = 真实释放量 | 等于：硬上限后账 == 真实（7200679），deque 逐出后 1248 == 1248 == 1248 | 探针两条，含第 1 轮的坏样本 |
| `tail_seq` 的边界 | 没有文件 / 空文件 / 只有标记行 → None；<256KB 正常；JSON 字符串里的换行是转义的两个字符（探针检查含 `\n` 的那一行里没有裸换行字节）；`seq` 是字符串也认；换代后 `path` 指向新代文件（没写 → None，写一条 → 3，旧文件还在） | 探针 `test_tail_seq_*` 四条 |
| 「日志尾 > 水位」可能吗 | 进程内不可能（`append` 先发号再写盘，`store.py:314-325`）；重启后 rewound 日志不采信盘上末号、meta 陈旧时可能，后果只是不短路（保守） | 读码；rewound + meta 陈旧这一路没实测，列未覆盖 |
| 「getattr 取不到门面照旧短路」 | 代码 `v4rebuild.py:387-388` 如此；只有测试替身走得到（真实账本都有门面） | 读码；无量具，不单列 |
| P3-2 修复的顺序 | `frozen_ready` 之后、`journal_set_marks` 之前 ✓：拒绝时位置表不被索引那份换掉 | 读码 `v4rebuild.py:184-191` |
| 作废日志改名成功的那一路 | `_resume_frozen` 接不上（偏移在新文件里落空 → 空 → None）→ 整份合成，回滚保留 | 探针对照 |
| P3-3 `pats` / `left` / `.tmp` 名 | 对上；占用时告警里报得出 `.tmp` | 探针两条 + 变异 |
| P3-4 门面 | `journal_path()` / `journal_tail_seq()` 直通；`store.journal` 为 None 时回 None | 探针 `test_p3_4_facades` |
| 整改新写的注释 | 无来历坐标（版本号 / 日期 / 审计轮次）；逐句对过代码；`store.py:138` 那句过期（P3-4） | `test_comment_hygiene` 绿 + 人工逐句 |
| 函数长度 | 整改碰到的函数最长 64 行（`_maybe_compact`），基线只缩（`harness_v4_stream` 220 → 204） | `test_function_length` 绿 + `ast` 量过（`.temp/audit_r2/b/fnlen.py`） |
| 交接文档「原 40 → 47 条」 | 属实 | `pytest --collect-only`：47 |
| `/v4/older` 说明与三条取页路 | 对得上（见复审表 P2-4） | 读码 |

## 未覆盖范围

- A 域（`v4feed` 冻结步、`v4freeze` 存储）与 C 域（`fillGap` 的 JS 实现、`tests/js/v4-jump.test.mjs`）只读到能回答本域问题。
- rewound 日志 + meta 陈旧时「日志尾 > 水位」及其后的续号（存量路径，没探）。
- `_tail_segment` 要不要放宽对 `_broken` 日志的拒绝（设计裁定，见残余）。
- 真机：盘满、改名失败的真实触发率；256KB 尾读在真实日志上的耗时。
- `read_from` 与并发 `append` 的竞窗（第 1 轮已列，本轮没重探）。
- 结构守卫十份、`tests/js/*`、`test_big_session.py`、`test_regression_isolated.py` 未运行。
- `test_v4_tail_first.py` 整份跑时 `TestTailFirstColdBuild::test_live_events_during_the_background_build_are_caught_up`
  **偶发红**：现工作区整份 5 跑 4 红、HEAD 源码 + 同一份测试（该文件本批未改）9 跑 2 红、单跑 4/4 绿。原因是测试直接
  `log.emit` 绕过 `v4_ingest_main` 的 `_full_live` 副本，只靠换表后 `_catch_up` 读日志尾，与后台线程赛跑——存量、不是本批
  带入，不计 T；主会话整改情况里「437 过」含这份，应是没碰上。

## 残余风险 / 需用户裁定项

- **P3-1**：`_resume_frozen` 的 `_broken` 判定留不留（留则经门面取）。真正拦不住的是 `.void`（P1-1），`_broken` 有 seq 连续性兜。
- **`_tail_segment` 要不要信 `_broken` 日志的连续尾段**：同进程写失败时尾部先行才起得来；现状（HEAD 起）是拒绝、同步整份。
- `read_from` 要不要拿 `journal._lock`（沿用第 1 轮，说明属实）。
- `_measure` 的 `+1`（换行那一个字节）没有量具：变异 `measure_no_plus_one` 仍绿，用例容差 16 盖住了它；每条差 1 字节，不单列。
- `v4feed._journal_path` 那处的 `getattr` 防御没有量具（变异 `journal_path_direct_feed` 0 红），无害。

## 自验基线

- **探针**（`tests/test_zz_audit_r2_b.py` 临时入口装入 `.temp/audit_r2/b/probe_r2.py` 17 条 + `probe_void.py` 3 条，conftest 隔离
  闸门 autouse；入口用完即删，探针源与日志留在 `.temp/audit_r2/b/`）：**20 过**。第一遍 5 条红全是探针自己的错（把工程根
  当落盘路径、格式串少参数、两个 store 的 sid 长度不同、告警里路径是 repr、假 store 缺方法），逐条改正后全绿。
- **隔离自证**（被测进程自己报）：`STATE_DIR` / `DATA_DIR` / `_JOURNAL_DIR` / `_WSEQ_DIR` / `tempfile.gettempdir()` / 日志路径
  全在 `D:\AI_PROJECT\frontend-console\.temp\fc_test_state_<进程号>\…`，D 盘、工程内 `.temp`；进程退出后状态目录自行清掉。
  沙箱变异里被测进程自报的 6 条落盘路径都在 `.temp/audit_r2/b/sbx/` 下、不在 C 盘。
- **沙箱变异**（`.temp/audit_r2/b/mut_r2.py`，只动 `.temp/audit_r2/b/sbx` 副本；还原后基线绿）10 个：`fold_no_debit` /
  `fold_no_wlen_sync` / `tail_first_ignores_tail` / `resume_ignores_broken` / `drop_keeps_tmp` **必红** ✓；`p2_2_chars_not_bytes` /
  `tail_first_none_short_circuits` 仍绿（T-1 / T-2）；`measure_no_plus_one` 仍绿（不单列）；`journal_path_direct_rebuild` 在
  `test_v4freeze` / `test_v4rebuild` / `test_eventlog` 0 红、在 `test_v4_tail_first`（`.temp/audit_r2/b/mut_r2_tf.py`）新红 5 条；
  `journal_path_direct_feed` 0 红。
- **HEAD 对照**：`git archive HEAD src tools tests/conftest.py tests/test_v4_tail_first.py tests/helpers …` 解到
  `.temp/audit_r2/b/sbx_head`（只读仓库），整份 `test_v4_tail_first` 跑 9 次；用完连同 `sbx` 一起删。
- **定点 pytest**（`PYTHONDONTWRITEBYTECODE=1`、`-p no:cacheprovider`，不设 `FC_TEST_TMP` / `TEMP` / `TMP`、不传 `--basetemp`）：
  `test_v4freeze` / `test_v4rebuild` / `test_eventlog` / `test_v4_older` / `test_function_length` / `test_comment_hygiene` → **145 过**；
  `test_v4_tail_first` 整份 → 40 过 1 红（偶发，见未覆盖）。
- **未运行**：全量、node、结构守卫十份、`test_big_session`、`test_regression_isolated`。
- **空结果自检**：字节账探针用的是第 1 轮的坏样本（折叠 + 逐出）——修复前它报 7.20MB vs 10.81MB，现在报相等，说明手段量得出那条缝；
  续放探针「接得上 / 接不上」两头都有；作废日志探针有对照（改名成功 → 续放拒绝），「接上」不是假阳；沙箱变异里预期必红的 5 个
  都红，证明沙箱链路有效；`test_v4_tail_first` 的偶发拿 HEAD 源码复现，证明不是本批带入。
- **过程**：没改任何被测对象，没 `git add` / `commit` / `stash` / `checkout`；Bash 里没写内联 Python / heredoc；没读没打印密钥；
  收尾时 `git status` 仍是 44 项、与开工时一致，`tests/` 下无残留。

## 好活点名

- P2-1 的修法把 `_wlen[i]` 与 `_bytes` 一起改、口径收成 `_measure` 一处，与 `journal.append` 的序列化逐字相同；两半各有变异钉住。
- P2-2 / P2-3 / P3-3 / P3-4 / T-1～T-4 的整改都如实：交接文档阶段 I 把 P2-3 写成「只补写失败这一条最常见的；文件中段损坏而尾部完好的
  情形仍会同步整份」，没有把没修到的说成修了；「直接调门面会红五条」用沙箱变异核了，正好 5 条。
- P2-3 的轻量版在重启后的写失败上真的成立：尾部先行 + 后台全量走续放，探针走的是真 `v4_main_feed` 与真注册表。
- `_tail_segment` / `journal_plan` / `head_info` 三个读者对 `.void` 的处理一致、都有量具——P1-1 的修法照它们写就行，不用新设计。

## 整改情况（主会话，2027-01-02）

整改后的定点：`tests/test_v4freeze.py` 54 条全过（本轮三域共新补 6 条；本域相关 4 条：作废日志不续放两种形态、`_tail_segment` 这一层单独也不认作废日志、日志尾读不出 / 落后水位 / 读的时候抛 / 末条超大都不短路）；沙箱变异（工程内 `.temp`，被测进程自报路径在沙箱内）每个修复点各一个变异必红、还原后基线绿。P1-1 修完进第 3 轮，只复审这一条。

| 条目 | 处置 | 怎么改的 | 量具 |
|---|---|---|---|
| P1-1 | **已修** | 把「作废」收成日志自己的判定 `SessionJournal.is_void()`（旁边有 `.void` 标记、或在本进程的 `VOID_MARK_LOST` 里；读不出按没作废）；门面 `SessionEventStore.journal_is_void()` / `SessionEventLog.journal_is_void()`，`head_info` / `scan` 改用同一个方法。`_resume_frozen` 拿到冻结区之后先判作废、真就回 None——随后的 `journal_plan` → `write_failed` → `reset_frozen()` 清掉回滚前的冻结区 → 转写合成。没有照审计建议的「门面里直接摸 `journal.path` + `VOID_MARK_LOST`」写，判定收在一处、四个读者共用。`_tail_segment` 的判定是第二道门（端到端被 `scan` 拦在前面、不可见），单独补了函数级量具 | `test_a_voided_journal_is_never_resumed_even_when_the_rename_failed`（走真 `bump_epoch` 失败分支 + `replace_retry` 打桩：`.void` 落在旧文件旁、`journal_is_void()` 真、`_resume_frozen` 回 None、`rebuild_main` 回 False、一条都不重放、回滚前的冻结区不装、没有 user_input 行）；`test_a_journal_whose_void_mark_was_never_written_is_still_void_in_this_process`（`open` 打桩拒写 `.void` → `VOID_MARK_LOST`，用完摘掉）；`test_the_tail_segment_itself_refuses_a_voided_journal`（直接调：没作废的尾窗可用、作废的不可用、没有门面的账本退回看盘上的标记）；变异 `resume_ignores_void` / `tail_segment_ignores_void` / `store_void_facade_off` / `log_void_facade_off` / `journal_void_only_marked` 必红 |
| P3-1 | **已修，取 (a)** | 去掉 `_resume_frozen` 的 `_broken` 判定——它对正确性没有贡献（逐条核 seq 更严），却让「日志标坏但冻结点之后完好」的会话从精确续放退成同步整份；docstring 改准（`behind` 的口径与 `journal_plan` 同，写失败的靠逐条核 seq 兜） | `test_resume_frozen_judges_by_seq_not_by_the_write_failed_flag`（`_broken=True` 仍接得上；截掉文件尾最后一条 → 同步整份回 None、`live_tail=True` 放行）；变异 `resume_refuses_broken`（把判定加回去）必红 |
| P3-2 | 已修 | `journal.tail_seq` 与两处门面的 docstring 改准（残行不认、取它之前最后一条完整行；读不出回 None） | — |
| P3-3 | **已修** | `tail_seq` 改成 `last_seq()`——按块往前读直到读到那条完整行，不再只看末尾 256 KB；`_needs_tail_first` 的调用包 `try/except Exception`，读不出当落后 | `test_a_missing_or_torn_journal_tail_never_short_circuits_tail_first`（真写半行、末条 450 KB、删掉文件、读的时候抛异常四种形态都不短路）；变异 `tail_seq_small_only`（改回只认 256 KB 以内）/ `tail_first_no_try` / `tail_first_ignores_missing`（调用结果是 None 当没落后）必红 |
| P3-4 | 已修 | `store.py` 的 `_wlen` / `_bytes` 两条注释改准 | — |
| T-1 | 已修 | 新增 `test_the_byte_account_counts_utf8_bytes_when_the_journal_is_down`（关停日志 → 追加中文事件 → 账 == 逐条之和 == 真实 UTF-8 字节） | 变异 `measure_chars_not_bytes` 必红 |
| T-2 | 已修 | 同 P3-3 那条（真写半行，不 monkeypatch 返回值） | 变异 `tail_first_ignores_missing` 必红 |
| T-3 | 已修 | 用例 docstring 改准（端到端也走得到、`_resume_frozen` 先于 `journal_plan`）；交接文档阶段 I 那一行同步改准 | — |

沿用交裁定的：`_tail_segment` 要不要信 `_broken` 日志的连续尾段（现状拒绝、同步整份，HEAD 起如此）；`read_from` 要不要拿日志锁（第 1 轮遗留）。`_measure` 的 `+ 1` 没有量具（容差盖住）不单列。
