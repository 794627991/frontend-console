# 审计补丁台账：投影分层 + 直达取页 + 导轨两条（2027-01-01）

- **行号基准**：工作区，相对 `1c7f9c5d`（v4.2.0-a021）。工作区里只有这一批未提交的改动，没有并行批次。
- **需求来源**：用户原话「我想既要又要！…我接受跳转没有现在这么快，但是绝对不接受跳转超过200ms以上人类能够体感感觉的卡顿」
  「往上翻阅也不能卡，不止导轨跳转」，令「一步做完，然后用合成的大会话作为测试材料。进行验证。按工作流实现该优化」；
  中途约束「你改的导轨，样式没变化吧？我不希望导轨的样式发生改变」；中途新增「zcode的导轨条，靠近时，选中的导轨变高，
  两边渐变，有点山峰的感觉，很好看，参考一下。还有在主窗口缩小时，导轨本体隐藏，让位给主窗的文字，也做一下」。
- **需求 / 实现 / 测试的记录**：`docs/交接_投影分层与直达取页_改动与功能清单_2027-01-01.md`（阶段 A～H 各有「需求来源 /
  为什么 / 怎么改的」；第 3 节阶段 F 是自测抓到并修掉的 8 个产品缺陷；第 4 节测试清单；第 5 节验证；第 6 节遗留）；
  调研依据：`docs/调研_投影内存优化与跳转流畅_2027-01-01.md`。
- **分档**：涉及面广（源码改动文件 20 个、约 1400 行）——对抗审计最多 3 轮，每轮 ≤ 3 个 `code-reviewer`，只审不改；
  P2 / P3 不阻塞、P0 / P1 必修；分级只看产品源码（测试与文档里的问题按 P2 报、不计修复轮次）。

## 这一批做了什么（一段话）

主投影的行不再全留在内存里：掉出热区窗口的行按块存进「冻结区」（日志旁边的块数据 + 索引），内存只留窗口里的行；
没到终态的行不冻、当游离行留在内存。往上翻页与导轨直达都走 `/v4/older`，由冻结区与热区合并着取。冷建（切回会话、
刷新）接得上冻结区时只放冻结点之后的事件。前端导轨点窗口外的回合改成「直达取一页」（不再一页页串行翻），直达页
接不上已有第一行的地方登记一道缺口、画缺口条。顺带：刻度改成增量账、出线快照的全量统计从索引拼、会话累计账随
索引持久化、保留窗加字节硬上限并做准字节账、主 feed 宽限从 15 分钟收到 5 分钟。另有用户中途加的两条样式：导轨
悬停成「山峰」、主区变窄时导轨让位。

## 覆盖文件表（产品源码）

| 域 | 文件 | 这一域里要盯的 |
|---|---|---|
| A 冻结区与投影分层 | `src/harness/v4freeze.py`（新文件）、`src/harness/v4feed.py`（`_unsettled` / `_cut_row` / `_resume_after` / `_carry_out` / `_carry_in` / `_loose_now` / `_touched_loose` / `_maybe_freeze` / `_freeze_step` / `attach_frozen` / `reset_frozen` / `_frozen_fail` / `_rows_removed` / `_meta` / `_page` / `older_page` / `_frozen_since` / `snapshot_wire` / `wire_snapshot(meta=)` 的接线）、`src/harness/v4proto.py`（`TurnLedger` / `turn_index` / `head_rows` / `wire_snapshot` 的 `meta` 分支） | 冻结时机与条件；先写块数据后原子替换索引；读块对不上索引的判定；游离行的去留与状态翻新；合并取页的正确性（游离行占名额）；出线快照的全量统计；锁序（投影锁内不碰注册表）；`_commit` 之后所有改行路径在分层后是否仍正确；冻结点定不下来的那些路 |
| B 冷建续放、日志位置表、保留窗、路由 | `src/harness/v4rebuild.py`（`frozen_ready` / `_resume_frozen` / `rebuild_main` / `_needs_tail_first`）、`src/eventlog/journal.py`（`mark` / `note` / `marks` / `set_marks` / `offset_of` / `read_from`、二进制逐行 `scan`、`_pos` / `_last_off`）、`src/eventlog/store.py`（`append` 记位置、`drop_journal`、`_cap_bytes`、`_wlen`）、`src/eventlog/log.py`（门面四个方法）、`src/harness/v4hub.py`（`_MAIN_FEED_GRACE_S`）、`src/harness/routes.py`（`/v4/older`、`_v4_main_recheck` 及订阅循环里的调用处） | 接得上 / 接不上的判据；位置表在换代、截断、重启、落后水位时的样子；字节账与硬上限（当前回合不丢、floor 推进）；宽限缩短后的回收—再冷建链；对账那一拍的锁序与回调 |
| C 前端直达与缺口、导轨两条 | `web/js/harness/v4store.js`（`loadPage` / `fillGap` / 缺口登记 / 有缺口重订阅带 `tail` / 垫片）、`web/js/harness/flow/convmodel.js`（`paging()` / `jumpTo` / `fillGap` / `leadingTurnCut`）、`flow/model.js`（`buildUnits` 的缺口单元与键后缀、`used` 跨缺口累积）、`flow/timeline.jsx`（`nearGap`、落地链直达）、`flow/turn.jsx`（`GapBar`）、`flow/rail.jsx` + `railmodel.js`（山峰、`waitStep` 改调 `jumpTo`）；转译产物 `rail.js` / `turn.js` / `timeline.js`；样式 `web/style/flow.css` / `harness.css` / `base.css` | 单飞与排队；页接不上时缺口的状态机（变窄、合上、到头）；重订阅带 `tail` 之后回到老位置的链；缺口两侧同一回合不并成一个单元；山峰的事件与样式优先级；窄屏让位在窄→宽来回时的样子；生命周期 / 状态层铁律（不许手写定时器、拖动、原生 rAF、自己比序号） |
| 量具（测试侧，不计 P0 / P1） | `tests/test_v4freeze.py`（新）、`tests/js/v4-jump.test.mjs`（新）、`tests/js/flow-rail.test.mjs`、`tests/js/conv-model.test.mjs`、`flow-model.test.mjs`、`flow-sub.test.mjs`、`tests/helpers/big_session.py`、`tests/test_big_session.py`、`tests/regression/big_probe.py`、`tests/test_regression_isolated.py`、`tests/test_v4_older.py`、`tests/test_js_tooling.py` | 逐行对比是不是真比了；变异串同步有没有把原断言改弱；探针判据改成直达口径之后有没有放水（等页上限、没多取）；新测试文件登记 |

## 自测已经抓到并修掉的（审计时把每一处的修复本身当新改动审）

| 问题 | 修法 | 审计要盯的 |
|---|---|---|
| 主会话对账整条失效：对账那段从订阅循环搬成模块级函数时带出来两处只在循环里有的名字（函数内导入的 `v4hub`、嵌套的 `_snap_pair`），既有测试没有一条走这条支路，全绿 | `routes._v4_main_recheck` 函数内导入；加回调参数 `snap`，循环把自己的 `_snap_pair` 传进去 | 同文件里还有没有别的「搬出去的名字」；回调拿到的新实例的计数退还与 `cell["feed"]` 的替换顺序；换代那一拍与循环里「越窗补快照」的关系 |
| 取页时游离行的处理叠了一层冗余（三轮回稳循环与末尾截断等价） | 拿掉循环，合并排序后取末尾 limit 个 | 有没有别的「修 bug 时顺手叠上去、行为上等价」的补丁 |
| 整份重放只对新建的投影成立（装回过的回合头表、行号计数器、累计账不跟着 `reset_frozen` 清） | 现调用链两处都传新建投影，不动；记进已知限制 | 有没有第三条路会把带着冻结区的投影送去整份重放 |

## 方法与铁律（给审计子代理）

- 按 `docs/规范/审计规范.md`：逐块读 diff、沿调用链看每一处调用方、逐个 `try` 看它吞了什么、从声明（注释 / docstring /
  测试名）反查实现；每条发现标【已证实】/【推演】/【存疑】，带 `文件:行号`、证据、后果、修法；「已核查无问题」与
  「未覆盖范围」两节必写；空结果要做自检。
- **只审不改**：不改任何源码 / 测试 / 文档（只写自己的报告），不 `git add` / `commit` / `stash` / `checkout`。
- **不跑全量测试**；要跑只跑与自己域相关的定点，且测试产物不得落 C 盘（pytest 只设 `PYTHONDONTWRITEBYTECODE=1`，
  不设 `FC_TEST_TMP` / `TEMP` / `TMP`、不传 `--basetemp`，默认落工程内 `.temp`）；不碰用户正在运行的工具实例、
  不连 9222；不打印任何密钥 / token；Bash 里不写内联 Python / heredoc，脚本用写文件的方式落 `.temp\` 再跑。
- 子代理不许再派子代理。

## 轮次

见 `STATUS.md`；各轮报告在 `rounds/`。
