# 对抗审计报告（第 1 轮 · 域 A）：工作区 `1c7f9c5d` 之后（v4.2.0-a021）

- **git 版本**：`1c7f9c5d`（v4.2.0-a021 流式重复根治 + 容量卡速度块重做 + 接管并行会话三批 + 隔离套件量具修复）
- **审计日期**：2027-01-02
- **行号基准**：工作区，相对 `1c7f9c5d`。涉及文件：`src/harness/v4freeze.py`（新文件，未跟踪）、`src/harness/v4feed.py`、
  `src/harness/v4proto.py`、`tests/test_v4freeze.py`（新文件，未跟踪）；跨域调用方只读核对：`src/harness/v4rebuild.py`、
  `src/harness/routes.py`、`src/harness/v4hub.py`。
- **审计方法**：逐块读 diff 与新文件全文；沿调用链读 `rebuild_main` / `_resume_frozen` / `harness_v4_older` / `_v4_main_recheck` /
  `v4_main_feed` / `v4_invalidate_main`；从注释与 docstring 反查实现；锁序推演；六个探针脚本（`.temp/audit_r1/a/probe1～6`，
  真账本 + 真归约器，被测进程自报路径在工程内 `.temp`）造输入看输出；定点 pytest 三份。
- **范围**：域 A「冻结区与投影分层」——冻结时机与条件、游离行、合并取页、出线快照全量统计、冻结点、损坏路径、累计账、
  `attach_frozen` / `reset_frozen`、`v4freeze.py` 存储模块。

## 结论

**P0 = 0，P1 = 2，P2 = 2，P3 = 5，T = 4，存疑 = 4。FAIL。**

两条 P1 都在冷建续放这条路上，且都是「每次续放都会发生」或「用户点过停止的大会话里很常见」：

1. **续放后容量卡的累计输出偏大**——`_carry_out` 带走的是冻结那一刻的全程账（已含冻结点之后那些事件的用量），续放又把
   冻结点之后的事件经真 reducer 重放一遍，那一段的用量算了两次。探针：6000 → 8200。
2. **续放吞掉窗口第一个回合的头、把游离行改写成别的**——冻结时 `_hot_first = cut`，`attach_frozen` 却设成 `last_row + 1`；
   两者之间若有游离行，续放建的第一行与它同号、被 `_apply_appended` 的幂等判重吞掉，`_turn_rows` 记下那个游离行的号，
   收口时 `_upsert` 把回合头的终态字段盖到游离行上，其后所有行号错位。触发条件：切点前一回合末尾有没到终态的行
   （被中断的回合里正在跑的工具行是常态）。

两条都是 P1 而非 P0：数据在日志里没丢（整份重放会恢复），用户每次冷建看到的投影缺行 / 数字错。

---

## 发现明细

### P1-1【已证实】续放吞掉窗口第一个回合的头、把游离行改写成回合头的终态，其后所有行号错位

- **位置**：`src/harness/v4feed.py:2269-2270`（`attach_frozen`：`self._hot_first = fz.last_row + 1` / `self._row_id = fz.last_row`），
  对照 `v4feed.py:2259`（`_freeze_step`：`self._hot_first = cut`）；吞行点 `src/harness/v4proto.py:144-146`（`_apply_appended`
  的 `if row_at(...) >= 0: return snap`）；记错号 `v4feed.py:720`（`_on_turn_started`：`self._turn_rows[turn] = rid`，不看 apply
  是否成功）；改写点 `v4feed.py:750`（`_on_turn_complete` 的 `_upsert(rid, state="success", endedAt=ts)`）。
- **证据**：冻结后 `(fz.last_row, cut)` 区间里的行全是游离行（`_freeze_step` 2235-2240：`rowId < cut` 且 unsettled 的进 `loose`、
  留在内存）。`attach_frozen` 把热区起点设成 `last_row + 1` 而不是冻结时的 `cut`，行号计数器也从 `last_row` 接着编——续放的
  第一条事件（切点回合的 `turn_started`）建的头行 `rowId = last_row + 1`，正好撞上 `fz.loose_rows()` 装回内存的那个游离行。
  探针 `.temp/audit_r1/a/probe1_attach_rowid_clash.py`（60 回合，第 24 回合——第一次冻结的切点前一回合——最后一个工具不出结果）：
  ```
  k=24  last_row=263  hf(freeze)=265  last_row+1=264  (last_row,hf) 区间行数=1  running=[(264, 'turn_024', 'tool_call', 'running')]
     rebuild_main=True  attach 后 _hot_first=264
     实时路行数=660  续放后行数=659
     续放丢了 181 行：[(264, 'turn_024', 'tool_call', 'running', None, 164), (265, 'turn_025', 'turn_header', None, 'success', 168), ...]
     续放多出 180 行：[(264, 'turn_024', 'tool_call', 'running', 'success', 164), (265, 'turn_025', 'user_input', ...), ...]
     第一个不同在第 263 位：实时 (264, 'turn_024', 'tool_call', 'running', None)  →  续放 (264, 'turn_024', 'tool_call', 'running', 'success')
  ```
  k = 22 / 23 / 25 / 26（游离行不在区间里）时续放后逐行相等——反证手段有效、定位准确。
- **后果**：刷新 / 切回会话之后，窗口第一个回合没有回合头（前端按 `user_input` 切轮，组头缺失）；那个被中断的工具行被盖上
  `state=success, endedAt`；其后每一行的行号都往前错 1。触发条件 = 某次冻结批次的最后一行之后、切点之前有未到终态的行：
  用户点过停止的回合里正在跑的工具行（`_on_interrupted` 只翻回合头、不翻工具行）、回合末尾派出的后台子代理 / 后台 Bash。
  大会话里冻结多次发生，每次切点的前一回合都可能是一个被中断过的回合。
- **修法**：`attach_frozen` 里热区起点与行号计数器都要回到冻结时的切点，而不是 `last_row`。切点得存进索引（`resume` 旁边
  记一个 `hot_first`），或者按 `resume.seq` 在装回后由续放的第一条事件反推——前者稳。`fz.loose_rows()` 装回后
  `_hot_first = fz.idx["hot_first"]`、`_row_id = hot_first - 1`。测试侧补「游离行紧邻切点」的续放用例（见 T-2）。

### P1-2【已证实】续放之后会话累计账把冻结点到冻结那一刻之间的用量算了两次

- **位置**：`src/harness/v4feed.py:2170-2174`（`_carry_out`）、`v4feed.py:2256`（`_freeze_step` 调 `self._carry_out()`）、
  `v4feed.py:2177-2189`（`_carry_in`）；累加点 `v4feed.py:195`（`_tps["all"] += ot`）、`209-211`、`235-237`、`244`
  （`_settle_result_usage`）；续放经真 reducer `src/harness/v4rebuild.py:234-235`（`for env in tail: feed.ingest(env)`）。
- **证据**：`_carry_out` 带的是 `_tps["all"]` 等**此刻**的全程账——冻结发生在 T1，账已含 T1 之前所有事件的用量，其中就有
  冻结点 seq 之后那些事件的。`_resume_frozen` 装上它之后，`rebuild_main` 从冻结点 seq 起把事件再喂一遍 reducer，
  `_settle_result_usage` 对每条 result 帧再累加一次。探针 `.temp/audit_r1/a/probe2_carry_double_count.py`
  （60 回合、每回合一条 `output_tokens=100` 的 result 帧）：
  ```
  实时路账   ：{'all': 6000, 'avg': 20.0, 'hit': 33.3, 'ttft': 300, 'rated': 6000, 'gen': 300000, 'cr': 30000, 'cn': 90000}
  索引里 carry：{'all': 4600, ...}          ← 冻结那一刻：前 46 个回合
  续放后账   ：{'all': 8200, ...}          ← carry 4600 + 续放重放第 39～60 回合的 22 条 result
  续放 − 实时 ：{'all': 2200, 'rated': 2200, 'gen': 110000, 'cr': 11000, 'cn': 33000}
  整份重放后账：{'all': 6000, ...}          ← 接不上冻结区走的那条路是对的
  ```
  `avg` / `hit` 是比值、分子分母同比膨胀所以看不出来；`all`（累计输出）多出 37%。若续放过程中又冻一块（T-1 的那条用例
  验的场景），膨胀后的账会作为新的 `carry` 固化进索引——偏差随冷建次数累积。
- **后果**：容量卡「累计输出」在刷新 / 切回之后比刷新前大；有冻结区的会话每次冷建都发生。
- **修法**：`carry` 只带「冻结点之前的事件」的用量。账是按 reducer 全程累加的，拆不到 seq——两条路可选：(a) 续放时
  给 reducer 一个「不计用量」的开关，让续放那段只建行不结算（`_carry_in` 恢复的就是全程账）；(b) 冻结那一刻把账按
  「冻结点之后那段」回退再存——需要按回合记用量，改动大。推荐 (a)：`V4Feed` 加一个 `_usage_carry_only` 标记，
  `rebuild_main` 续放期间置真，`_settle_result_usage` 见它就只记 `_result_sigs` 不累加。

### P2-1【已证实】切点回合的回合头自己就是迟到行时，它前面事件号更大的行会被冻进冻结区，续放再建一遍

- **位置**：`src/harness/v4feed.py:2162-2165`（`_resume_after` 只查 `self.snap["rows"][i:]`——窗口内 `rowId >= cut` 的行），
  对照 `v4feed.py:2235-2240`（`_freeze_step` 收集 `going`：`rowId < cut` 的行，不看 `atSeq`）。
- **证据**：`_resume_after` 的判据是「窗口里没有 `atSeq` 比冻结点小的行」。切点行自己迟到（同回合一个不建头但建行的事件
  先到）时，那个事件的行 `rowId < cut`、`atSeq > seq(cut)`——不在检查范围，照常进 `going` 冻进去；冻结点是 `seq(cut)`，
  续放从它起会把那个事件再放一次。探针 `.temp/audit_r1/a/probe3_late_cut_row.py`（第 25 回合的 `turn_started` seq=169 先
  emit、`renew` seq=170 后 emit；先喂 `renew` 再喂 `turn_started`）：
  ```
  冻结点 resume={'seq': 169, 'off': 74051}
  冻结区行数=265，其中 atSeq >= 冻结点 seq 的有 1 行：[(265, 'marker', '上下文压缩', 170)]
  实时路行数=661  续放后行数=662
  「上下文压缩」marker：实时 [(265, 170)] → 续放 [(265, 170), (267, 170)]
  ```
  乱序到达的来源：`v4hub._drain_pending` 的「单条失败回队、下轮再投」（`v4hub.py:104-115`）、多线程并发 emit 时 seq 分配与
  ingest 的顺序倒挂——`_commit` 的注释与 `_resume_after` 本身都是按「迟到事件存在」设计的。
- **后果**：刷新 / 切回后那条分割线（或工具行 / 子代理行）出现两份，其后所有行号错位 1。触发条件窄：乱序到达恰好落在
  切点回合、且那个行到冻结时已到终态。
- **修法**：`_resume_after` 的检查范围从「窗口内」扩到「这一轮要冻的 `going` 行 + 窗口内」——任一行 `atSeq >= seq` 就不冻。
  检查放在 `going` 收集之后（`_freeze_step` 2240 后），对 `going + rows[i:]` 一起扫。

### P2-2【已证实】索引替换失败后 `Frozen` 对象已换上内存里的新索引，那批行被当成游离行、又同时在块里

- **位置**：`src/harness/v4freeze.py:244-246`（`Frozen.append`：`self.idx = idx` / `self._firsts = [...]` 在 `self._write_idx()`
  **之前**）；`v4feed.py:2233`（`_freeze_step`：`last = self._frozen.last_row`）；`v4freeze.py:272-276`（`_write_idx` 的
  `replace_retry` 会抛）。
- **证据**：`append` 顺序是「写块数据 → 组新 idx → 换 `self.idx` → 写索引」。最后一步抛（Windows 上 `.json` 被杀毒 / 索引器
  占用超过 `replace_retry` 的重试窗、盘满）时 `_maybe_freeze` 吞掉异常、行留在内存——但 `self._frozen.idx` 已经是新的
  （`last_row` / `n` / `ledger` / `user` 都含那批行）。下一次 `_freeze_step` 拿 `last = last_row`（新值），那批还留在内存的行
  `rowId <= last` 全进 `loose`；再下一次 `append` 成功时孤儿块被索引认回，它们就既在块里又在 `loose` 里。探针
  `.temp/audit_r1/a/probe4_idx_write_fail.py`（第一次 `replace_retry` 打失败）：
  ```
  第一次冻结后：n=264 last_row=264
  第二次喂完后：fz.n=785  last_row=785  _hot_first=786   ← 第一次失败的那批（265～528）被当成了游离行
  turnsTotal：分层=144  不分层=120                      ← fz.user 与 rows 里的 user 行各算一遍
  既在内存 rows 又在冻结区的行号数：264
  第三次喂完后：合并取页行数=1524 不分层=1260  重复行号=264 个：[265, 266, 267, ...]
  索引 loose 行数=264
  ```
- **后果**：索引写失败一次之后，往上翻页在那一段看到 264 行重复；归档条「前 N 轮」的 N 偏大；那 264 行永远留在内存里
  当游离行。直到整份重放重建。
- **修法**：`append` 里先 `_write_idx()` 成功再换 `self.idx` / `self._firsts`（索引写不了就把数据文件 `truncate` 回 `off`，
  那批块也当没写过）；或者 `_write_idx` 抛时回滚 `self.idx`。`write_loose` 同款顺序，后果轻（loose 内存是对的）。

### P3-1【已证实】`wire_snapshot` 里关于分了层的主投影的注释说的是修掉之前的行为

- **位置**：`src/harness/v4proto.py:419-420`
- **证据**：注释「分了层的主投影：热区从窗口第一个回合的回合头起（冻结时就切在头上），窗口直接取整个热区——比从提问行
  起多带一行头」。实现是 `start = meta["win_row"]`，而 `_meta`（`v4feed.py:2315`）给的 `win_row = wire_first(rows, 21)`——
  倒数第 22 个**提问行**，不多带头。交接文档阶段 F 第二条与测试 `test_wire_snapshot_carries_the_whole_session_numbers_from_the_index`
  第 245 行的注释都说的「起点还是提问行」，只有这处注释没跟着改。
- **后果**：无行为变化；读注释的人会以为出线窗口比实际多一行头。
- **修法**：注释改成「分了层的主投影：窗口起点由调用方的 `meta.win_row` 给（在热区上算的提问行），头留在热区里不出线」。

### P3-2【已证实】`_resume_after` 的 docstring 把不冻的条件列少了

- **位置**：`src/harness/v4feed.py:2156-2158`
- **证据**：docstring 列了「位置没记到；或者窗口里有『事件排在冻结点之前、行却在窗口里』的行」。P2-1 证实的第三种
  （切点行自己迟到、前面有事件号更大的行要冻）没列。
- **后果**：无行为变化（修 P2-1 时一并改）。
- **修法**：随 P2-1 的修法同步。

### P3-3【已证实】带 `since_row` 重订阅时在投影锁内把整段冻结区读出来、解析、深拷

- **位置**：`src/harness/v4feed.py:2359`（`_frozen_since`：`fz.rows_between(since_row, self._hot_first)`，调用方
  `snapshot_wire` 持 `self._lock`）。
- **证据**：探针 `.temp/audit_r1/a/probe5_lock_disk_read.py`（200 回合，冻结区 1848 行 / 481 KB）：
  ```
  since_row=1 全量出线：不分层 11 ms（锁内只深拷）  分层 22 ms（锁内读盘 + 解析 + 深拷）
  出线 24 ms 期间到达的一条事件被挡了 20 ms 才落账
  ```
  按比例，目标会话（约 2 万行 / 53 MB）约 2.4 秒 vs 1.2 秒。不分层时也在锁内深拷全量行（存量就慢），分层多出的是读盘 +
  `json.loads` 那一倍。
- **后果**：前端已经翻到头的会话重订阅带 `from=1`，这一次出线期间所有 `ingest` 被挡住的时间翻倍。
- **修法**：`_frozen_since` 的读盘挪到锁外（先在锁内取 `since_row` / `hot_first` 与 `fz` 引用，出锁读块，回锁合并）；
  或者前端翻到头之后重订阅不带 `from`、改带 `tail`（有缺口时已经是这么做的）。

### P3-4【已证实】`Frozen.open` 的自洽校验没覆盖块间行号单调、`n` 与块表一致、`loose` / `marks` 的形状

- **位置**：`src/harness/v4freeze.py:46-64`（`_well_formed`）、`v4freeze.py:152-153`（`marks`）、`249-251`（`loose_rows`）
- **证据**：`_well_formed` 查版本、块表首尾相接、`len > 0`、`n > 0`、`first <= last`、`data_len`、`ledger` / `heads` 是字典。
  `rows_before` / `rows_between` 用 `bisect` 在 `_firsts`（块首行号）上找块，依赖它单调；`idx["n"]`（`attach_frozen` 拿它算
  `snap["total"]`）、`idx["user"]`（`turnsTotal`）没有与块表对账；`loose` 若是 dict，`list(...)` 得到键列表、`attach_frozen`
  里 `r["rowId"]` 对字符串抛 `TypeError`——不在 `FrozenBroken` 之列，会从 `rebuild_main` 一路抛到 `v4_main_feed` 的
  `except Exception`（`v4hub.py:222-227`）换一只空投影、按零产出处理。
- **后果**：索引文件被外部改坏但形状恰好自洽时，读页找错块或冷建零产出。概率极低（索引是原子替换写的）。
- **修法**：`_well_formed` 补三条：块首行号严格递增且本块 `first >` 上块 `last`；`n == sum(b["n"])`；`loose` / `marks` 是
  list、`carry` 是 dict。

### P3-5【推演】游离的 `turn_header`（state=running）会让导轨刻度的顺序与行序不同

- **位置**：`src/harness/v4proto.py:370-372`（`TurnLedger.items()` 按 `self.m` 的插入序）、`src/harness/v4feed.py:2314`
  （`_meta`：`fz.ledger().feed(rows)`——冻结区的账先入、热区行后入）；前端 `web/js/harness/flow/railmodel.js:31-32`
  （`railTicks` 按服务端 `turns` 数组顺序 `.map()`，不另排序）。
- **证据**：游离行行号 `< hf`、排在 `rows` 最前面。它的 `turnId` 若不在冻结区的账里（回合头自己就是那游离行），会插在
  `m` 末尾——排在所有冻结区回合之后，哪怕按行号它在中某些回合之前。原 `turn_index(rows)` 在全量行上按行序首次出现排，
  没有这个问题。
- **触发条件链**：回合头停在 `running`（收口事件没到）且掉出窗口（`_unsettled` 对 `turn_header` 返回 `state == "running"`
  → 游离）→ 该回合号不在冻结区账里 → 该行号之前已有别的回合冻进冻结区 → 出线快照。正常流程里回合收口时头翻终态，
  这条路要收口事件丢过。
- **后果**：导轨上那一枚刻度排在错误的位置。
- **修法**：`items()` 按 `f`（第一行行号）排序再返回。

### T-1【已证实】续放账本的用例只在「合成事件没有用量」下成立，用量重复累加抓不到

- **位置**：`tests/test_v4freeze.py:392-419`（`test_cold_build_resumes_after_the_frozen_point_without_scanning_the_journal`）
- **证据**：第 394 行注释「合成事件里没有用量，不塞值的话续放前后都是 0」，于是往 `_tps` 里手工塞了常数再比
  `book(cold) == book(feed)`。合成器 `steps_from_turns` 不产 result 帧，续放那段没有东西可累加，断言恒等。P1-2 的探针
  每回合加一条 result 帧就红。
- **修法**：剧本里每个回合 `turn_complete` 前插一条带 `usage` 的 `result` 帧，再比 `book(cold) == book(feed)`。

### T-2【已证实】游离行续放的用例里游离行离切点几十个回合，「游离行紧邻切点」没有覆盖

- **位置**：`tests/test_v4freeze.py:325-375`（`test_unsettled_rows_stay_in_memory_and_still_get_their_final_state`）
- **证据**：起跑事件插在第 3 回合、冻结点在第 39 回合附近，`(last_row, cut)` 区间没有游离行——`attach_frozen` 的
  `_hot_first = last_row + 1` 恰好等于 `cut`，P1-1 不触发。探针 1 把游离行挪到第 24 回合（切点前一回合）就丢行。
- **修法**：补一条用例：切点前一回合的最后一个工具不出结果，续放后 `_all_rows(cold)` 与不分层逐行相等。

### T-3【已证实】迟到行不冻的用例只测了「迟到行在窗口里」，没测「切点行自己迟到」

- **位置**：`tests/test_v4freeze.py:554-569`（`test_a_late_row_inside_the_window_stops_the_freeze`）
- **证据**：往 `rows` 末尾塞一行 `atSeq=1` 的——它在窗口内（`rowId >= cut`），`_resume_after` 报 None。P2-1 的情形是
  `rowId < cut` 的行 `atSeq` 更大，没覆盖。
- **修法**：补一条：切点回合的 `turn_started` 后喂、同回合一个 `renew` 先喂，断言冻结区里没有 `atSeq >= resume.seq` 的行。

### T-4【已证实】没有「索引替换失败」的用例

- **位置**：`tests/test_v4freeze.py` 全文
- **证据**：grep `replace_retry` / `OSError` 在测试里没有针对 `Frozen.append` 的失败注入。P2-2 的探针 monkeypatch 一次
  `replace_retry` 就红。
- **修法**：补一条：第一次 `replace_retry` 抛 `OSError`，再喂一批，断言 `_all_rows` 与不分层逐行相等、`fz.n` 不含那批。

### 存疑（不进结论统计）

- **S-1**：`attach_frozen`（`v4feed.py:2262-2275`）只装回 `_turn_rows`，不装回 `_pending_tools` / `_pending_agents` /
  `_steer_rows` / `_edit_inp`。游离的 running 行若在续放后收到配对事件：`subagent_result` 路径有按 tid / aid 扫 `snap["rows"]`
  的兜底（`v4feed.py:884-891`、`923-925`），游离行在内存能找到；`tool_result` 路径只认 `_pending_tools`
  （`v4feed.py:1273-1275`：`rid is None → continue`，无兜底）。正常流程里这些配对都在同一回合内、不跨冻结点，续放经过
  不到——只有「被中断回合的工具结果迟到并挂到后续回合」才落空。没有构造出这条时序，不计数。
- **S-2**：`_on_subagent_started` 的「镜像不复活终态链」（`v4feed.py:792-795`）扫 `snap["rows"]` 找该 tid 的终态行；终态行
  冻进冻结区后扫不到，同 tid 的起跑镜像再到达会新建一行 running 的。交接文档说「所有现有的找行、改行、扫描兜底逻辑一行
  不用改就仍然正确」——这一处不成立。但镜像重发是 2 秒内的事，终态行掉出 21 回合窗口之后不会再有重发；`_seen_seq`
  判重也挡着同一 seq。没找到真实触发路径，不计数。
- **S-3**：`_freeze_step` 不检查 `frozen_broken`——读坏标坏之后、路由层请重建之前，若这份投影再收到事件且 `< cut` 的行够
  一块，会拿只剩热区的行新建一份自洽索引、盖掉标坏的那份，下次冷建就接上这份残缺的冻结区。探针
  `.temp/audit_r1/a/probe6_broken_then_refreeze.py`（40 个大回合、热区 1550 行，读坏后 ingest 到收口）：
  `回合收口之后再 ingest：_frozen=False`，冷建 `frozen_ready=None`、整份重放 962 条——**探针否定**：`_frozen is None` 时
  `last = 0`，但内存里 `< cut` 的行只有「21 回合之外的零头」，不够一块。正常流程下零头一够一块上一次收口就冻了，
  「读坏那一刻零头 ≥ 256 且 `_resume_after` 通过」的前提不成立。记残余风险：修 `_freeze_step` 开头加一句
  `if self.frozen_broken: return False` 零成本。
- **S-4**：`_exit_marker_row`（`v4feed.py:544`、`1019`）指向的 exit marker 行若已冻，`_on_interrupted` 的
  `_upsert(rid_ex, mkind="interrupted")` 找不到行、中断行不画。要 exit 之后 21 个回合内不开新回合（开新回合即清锚），
  时序不成立，不计数。

---

## 已核查无问题

| 项 | 结论 | 怎么核的 |
|---|---|---|
| 冻结时机：回合进行中 / 流式中不冻 | 核实 | `_freeze_step` 首行查 `busy` 与 `_stream`；`_commit` 的四个调用点（`ingest` 683、流式批 1499、`finish_stopped` 1715、`hydrate` 1858）逐个看过——流式批落在回合内 `busy` 为真、后两处是子投影 `_freeze_ready` 为假。`test_freezing_waits_for_the_turn_to_settle` 的断言真在验 `_frozen is None`（开口那一刻）→ `is not None`（收口后） |
| 子投影 / 尾部快建不冻 | 核实 | `_freeze_ready` 三条判据（有账本、`epoch != "sub"`、非 `tail_only`）；`test_sub_feeds_and_tail_builds_do_not_freeze` 真调 `_maybe_freeze` 后断言 `_frozen is None` |
| 合并取页与不分层逐行相等、`more` 标志、游离行占名额 | 核实 | `_page` 两条分支（热区够 limit / 不够从冻结区补）手推；测试用 60 / 200 / 7 三种页宽翻到第 1 行逐行比 `P.older_rows(whole, …)`、游离行场景再用 200 与质数 37 逐页比——`_pages_like_unlayered` 的断言比的是 rowId 列表与 `more`，不是签名。探针 1 的 k=22/23/25/26 四组续放后也逐行相等 |
| 出线快照 `win_row` 与不分层一致 | 核实 | `_meta` 的 `win_row = wire_first(rows, 21, ix)` 在热区（含游离行，不含 user_input）上算，与 `wire_start_row` 在全量上算同一个 heads 序列；`test_wire_snapshot_carries_the_whole_session_numbers_from_the_index` 比 `w["rows"] == pw["rows"]` |
| `TurnLedger` 与前端展示模型同一规则 | 核实 | 逐条对 `web/js/harness/flow/model.js:87-96` 的 `continuedTurns`：第一条非头行是续接总结且再无非头行 ↔ `e[1] == 1 and e[2]`；第一条 `user_input` 的行号 ↔ `unit.user`；`CONTINUED` 正则同。`test_turn_ledger_fed_in_batches_is_the_same_as_fed_once` 还对照了「按批拼会多一枚」的反例 |
| `_carry_out` / `_carry_in` 字段一一对齐 | 核实（对齐本身） | 11 个键 all / sub / rated / gen / cr / cn / c2t / cur / ttft / hit / avg 逐个对，读写的默认值也一致。账**值**的问题是 P1-2，不是字段漏 |
| `FrozenBroken` → `_frozen_fail`：标坏、脱钩、不在投影锁内碰注册表 | 核实 | `_frozen_fail` 只写索引、置标志、摘引用；锁序核了三处：`harness_v4_older` 在 `older_page` 返回（锁已放）后才调 `v4_invalidate_main`；`_v4_main_recheck` 不持投影锁调 hub；`v4_main_feed(acquire=True)` 在 hub 锁内进 `sub_acquire`——方向一致（hub → 投影），无反向嵌套 |
| `mark_broken` 写失败不抛 | 核实 | `except Exception: pass`；非原子写（直写 `idx_path`），写到一半崩会让索引 JSON 读不出 → `open` 返 None → 整份重放，与设计一致 |
| `_rows_removed` 砍进冻结区 | 核实 | `from_row <= last_row` 才作废；砍热区不动。`test_removing_rows_inside_the_frozen_area_invalidates_it` 两边都验 |
| `attach_frozen` 装回的东西 | 核实（除 P1-1 的热区起点） | `_turn_rows.update(fz.heads())` 修掉了「同回合号二次起跑多一个头」——`test_a_turn_that_restarts_with_the_same_id_grows_no_second_header_after_resume` 用真数据形态（压缩后沿用回合号）验的；`snap["total"] = fz.n + len(rows)` 含游离行，对 |
| 第三条路把带冻结区的投影送去整份重放 | 未找到 | `rebuild_main` 全仓只有两处调用（`v4hub.py:221`、`:355`），传进去的都是刚 `V4Feed(...)` 新建的；`reset_frozen` 只在 `rebuild_main` 整份路径调。与交接文档第 6 节一致 |
| `_journal_path` / `_freeze_ready` / `Frozen.open` / `frozen_ready` 只读 | 核实 | 四个函数无写盘、无改传入对象 |
| `v4freeze.py` 的跨域导入 | 核实 | `from src import app_state as _st`——组装根，`v4feed.py` 同款（`_boot_path` 里）；`replace_retry` 存在（`app_state.py:1148`）。不碰 `eventlog` 域 |
| `Frozen.create` 的 `drop` 在 Windows 上删不掉被占用的文件 | 核实自洽 | `drop` 静默；随后 `open(data_path, "wb")` 截空、`replace_retry` 换索引。若 replace 也失败：数据文件空 + 旧索引 → `open` 的 `getsize < data_len` 判 None → 下次整份重放。不留「新索引 + 旧数据」的半截 |
| `seal_streaming` / `_relocate_edits` / `_on_interrupted` 扫 `snap["rows"]` 碰到冻结行 | 核实无害 | 冻结条件 `_stream` 为空 → 冻结时无 streaming 行；`_relocate_edits` 只保留 `row_at >= 0` 的行（注释也写了）；`_on_interrupted` 的 `_upsert` 找不到行返回 `(None, None)` 不发 delta |
| `_touched_loose` 用原始 ds（coalesce 前） | 核实 | `ingest` 把 `ds` 原样传 `_commit` → `_maybe_freeze(ds)`，游离行的 upsert / delta 都在 |
| 空会话 / 没冻过的会话 | 核实 | `_frozen is None` → `_meta` 返 None → `wire_snapshot` 走原路；`_page` 的 `not fz` 分支与原 `older_rows` 等价；`_frozen_since` 直接返回 `w` |

## 未覆盖范围

- **`v4rebuild.py` 的 `frozen_ready` / `_resume_frozen` / `rebuild_main` 续放段**只读了调用关系与锁序（它们是 B 域），没审
  「接得上」判据本身的边界（换代、截断、落后水位）。
- **`eventlog` 域**（`journal.py` / `store.py` / `log.py` 的位置表、字节账、`drop_journal`）没读——B 域。`_resume_frozen` 调的
  `journal_set_marks` / `journal_read_from` 对坏形状 `marks` 的容错没核。
- **`routes.py` 的 `_v4_main_recheck`** 只核了它与 `frozen_broken` 相关的那几行与锁序；回调 `snap` 的计数退还顺序属 B 域。
- **前端 `v4store.js` 收到游离行 `row.upserted`（它手里没有这一行）时的行为**没读——`_apply_upserted` 未加载即追加到末尾是
  存量行为，不分层时窗口外的 running 行也这样，本批没改；但分层后游离行更多，C 域值得看一眼。
- **`_page` 在 `frozen_broken` 之后、重建之前的短暂窗口**：`_frozen is None` 但 `_hot_first` 不变，游离行取不到——投影马上
  整个重建，没深究。
- **`Frozen` 的多线程读**：`rows_before` / `rows_between` 不加锁，注释说「投影在它自己的锁里调」——核了 `older_page` /
  `snapshot_wire` / `_freeze_step` 都持锁，`frozen_ready` 是冷建前只读索引。没做并发探针。
- **`v4feed.py` 其余 ~2000 行与 `v4proto.py` 的 `apply` / `coalesce`**不在本批 diff 里，没重读。

## 残余风险 / 未竟事项

- P1-1 与 P1-2 的修法都要动索引形状或续放流程，修完 B 域的「冷建续放」用例要跟着跑；两条都建议在探针脚本的基础上
  固化成用例（T-2 / T-1）。
- S-3 的 `_freeze_step` 开头加 `if self.frozen_broken: return False`——零成本，建议顺手加，不给它单开一条。
- P3-3 的锁内读盘：目标会话实测（调研文档）是 53 MB / 2 万行，按探针比例约 2.4 秒；不分层时存量就是 1.2 秒，本批让它翻倍。
  要不要修需用户裁定（前端已翻到头的会话重订阅本身少见）。
- `_unsettled` 对 `subagent` 的终态取值（`cancelled` / `success` / `failed`）都落在 settled 一侧——核过；若将来加新终态字面量，
  默认是 settled（白名单是 running 一侧），方向安全。

## 自验基线

- `tests/test_v4freeze.py`：**40 过**（9.07 s）。
- `tests/test_v4proto.py` + `tests/test_v4feed.py` + `tests/test_v4_older.py`：**201 过 + 14 subtests**（7.84 s）。
- 命令：`PYTHONDONTWRITEBYTECODE=1 python -m pytest <文件> -q -p no:cacheprovider`，不设 `FC_TEST_TMP` / `TEMP` / `TMP`，
  不传 `--basetemp`；conftest 的 `isolation_gate` autouse。
- 探针六个（`.temp/audit_r1/a/`，不入库），每个开头让被测进程自报 `STATE_DIR` 与 `tempfile` 都在工程内 `.temp`：
  `probe1_attach_rowid_clash.py`（P1-1）、`probe2_carry_double_count.py`（P1-2）、`probe3_late_cut_row.py`（P2-1）、
  `probe4_idx_write_fail.py`（P2-2）、`probe5_lock_disk_read.py`（P3-3）、`probe6_broken_then_refreeze.py`（S-3，否定）。
- **空结果自检**：探针 1 的 k=22/23/25/26 四组「续放后逐行相等」证明比对手段在游离行不在区间时会放过、在区间里时会报；
  探针 2 的「整份重放后账 = 6000 = 实时路」证明账本比对手段在不走续放时会过；探针 6 证明「推演过的缺陷」也会被手段否定。
- **未运行**：`test_v4rebuild` / `test_v4_tail_first` / `test_v4stream` / `test_v4_unify` / `test_v4_inc` / 结构守卫
  （`test_no_deep_import` / `test_no_bare_rename` / 函数长度 / 注释卫生）——B 域或主会话的终审范围；`test_regression_isolated.py`
  按指令不跑。

## 好活点名

- **锁序处理正确**：`_frozen_fail` 的 docstring 把「注册表拿它的锁时会进投影的锁」写明了，`harness_v4_older` 与
  `_v4_main_recheck` 都在锁外请重建；三处 hub → 投影的取锁方向一致，没找到反向嵌套。
- **`_page` 的「游离行占名额」是对的**：按行号轴往前数 N 个还存在的行，与不分层时切出来的一模一样；测试拿质数页宽逐页
  对比，断言真在比 rowId 列表与 `more`。
- **`TurnLedger` 把规则收进一处**：docstring 写清了为什么不能按批拼，`test_turn_ledger_fed_in_batches_is_the_same_as_fed_once`
  还给了「按批拼会多一枚」的反向对照；与前端 `continuedTurns` 逐条对得上。
- **「冻结区随时可以整个丢掉重建」的设计诚实**：`Frozen.open` 校验不过一律返 None 走整份重放，`mark_broken` 记不上也不抛，
  `drop_journal` 连带删——没给冻结区任何「事实来源」的地位。
- **`attach_frozen` 装回 `_turn_rows`**：自测抓到的「刷新 / 重启后多出一个回合头」是真数据形态（压缩后沿用回合号），
  用例 `test_a_turn_that_restarts_with_the_same_id_grows_no_second_header_after_resume` 实时路与续放路都验了。
- **交接文档第 6 节的已知限制写得诚实**：游离行永远游离、整份重放只对新建投影成立——两条都核过，与代码一致。

---

## 整改情况（主会话，2027-01-02）

整改后的定点：`tests/test_v4freeze.py` 47 过（含本轮新补 7 条）；连同 `test_v4_older` / `test_v4_tail_first` / `test_v4_unify` 四份 126 过。
沙箱变异（工程内 `.temp`，被测进程自报路径在沙箱内）每个修复点各一个变异全必红、还原后基线绿。

| 条目 | 处置 | 怎么改的 | 量具 |
|---|---|---|---|
| P1-1 | **已修** | 切点存进索引：`v4freeze._VERSION` 升到 3，索引加 `hot_first`（`_freeze_step` 冻结时记 `cut`）；`attach_frozen`（`v4feed.py:2319`）用它当热区起点、`_row_id = _hot_first - 1`；旧版本索引被 `_well_formed` 拒掉、整份重放重建，`or last_row + 1` 只是 `hot_first` 为 0 时的兜底 | `test_an_interrupted_tool_right_before_the_cut_survives_the_resume`（切点前一回合最后一个工具不出结果，续放后与不分层逐行相等）；变异 `attach_no_hot_first` 必红 |
| P1-2 | **已修，不取推荐的 (a)** | 「续放期间不计用量」有洞：`carry` 是冻结那一刻的全程账，冻结之后、冷建之前实时路上结算的用量不在它里面，续放再不计就丢了那一段。改成按账本序号记增量：`V4Feed._usage_log`（`_usage_note` 在两处累加点各记一条 `(seq, 增量, 首字延迟)`，上限 4000），`_carry_out(resume_seq)`（`v4feed.py:2199`）只把 `seq < resume_seq` 的留下——索引里的 `carry` 是「冻结点之前」那一段，续放照常结算，总账 = carry + 重放 = 全程 | `test_cold_build_resumes_after_the_frozen_point_without_scanning_the_journal`（剧本每回合带 `usage` 的 result 帧：`_book(cold) == _book(feed)`、`all == 6000`；续放后再喂 30 回合 `all == 9000`）；变异 `carry_no_rollback` 必红 |
| P2-1 | **已修** | `_resume_after(cut, going)`（`v4feed.py:2188-2195`）：窗口检查之后再把这一轮要冻的 `going` 行扫一遍，任何一行 `atSeq >= seq` 就不冻 | `test_a_turn_start_that_arrives_late_at_the_cut_stops_that_freeze`；变异 `resume_ignores_going` 必红 |
| P2-2 | **已修** | `Frozen.append`（`v4freeze.py:264`）：先 `_write_idx` 成功再换 `self.idx` / `self._firsts`；写失败把数据文件截回 `self.idx["data_len"]` 再抛（那批块当没写过）；`write_loose` 同款顺序 | `test_a_failed_index_replace_leaves_that_batch_in_memory`（第一次 `replace_retry` 抛 `OSError`，再喂一批：不重不漏、盘上与内存一致）；变异 `append_swaps_before_write`（换回修前的顺序）必红 |
| P3-1 | 已修 | `wire_snapshot` 的注释改成「窗口起点由调用方的 `meta.win_row` 给（在热区上算的提问行）」 | — |
| P3-2 | 已修 | `_resume_after` 的 docstring 列全三种不冻的条件 | — |
| P3-3 | **未修，交用户裁定** | 带 `since_row` 重订阅时在投影锁内读盘：挪到锁外要改 `snapshot_wire` 的锁序（出锁期间冻结区可能被换代 / 标坏，回锁要合并），改动面与风险都不小；触发场景是「前端翻到头的会话重订阅带 `from`」，有缺口时本批前端已改带 `tail`。记进交接文档遗留 | — |
| P3-4 | **已修** | `_well_formed`（`v4freeze.py:46`）补五条：`carry` 是字典、`loose` / `marks` 是列表、`hot_first` 是非负整数、块首行号严格比上一块的末行大、`n == sum(b["n"])` | `test_frozen_store_rejects_what_does_not_line_up` 补五种坏形状与两块索引的两种不自洽；变异 `well_formed_tables` / `well_formed_lists` / `well_formed_hot_first` / `well_formed_monotonic` / `well_formed_n_sum` 各必红 |
| P3-5 | **已修** | `TurnLedger.items()`（`v4proto.py:370`）按第一行行号排序再出 | `test_turn_ledger_lists_turns_by_first_row_even_when_a_header_is_fed_late`；变异 `ledger_items_unsorted` 必红 |
| T-1～T-4 | 已修 | 四条各补成用例，见上表 P1-2 / P1-1 / P2-1 / P2-2 的量具列 | — |
| S-3 | 已修 | `_freeze_step` 开头 `if self.frozen_broken: return False`（`v4feed.py:2272`） | `test_a_feed_whose_frozen_area_broke_never_freezes_again_until_it_is_rebuilt`；变异 `freeze_after_broken` 必红 |
| S-1 / S-2 / S-4 | 不修 | 审计自己没构造出触发时序；与本批无关的存量边界，不动 | — |

整改带出来的测试侧修正：`test_cold_build_resumes…` 原先往 `_tps` 手工塞常数再比（T-1 说的恒等断言）换成真用量帧；`test_frozen_store_rejects_what_does_not_line_up` 里 `import json` 从 `with` 块里提到函数作用域。
