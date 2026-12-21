# 第 1 轮 · C 路：子代理投影

> **关于原文**：本路子代理回执的原文没有保留下来（主会话上下文压缩时丢失）。下面是主会话收执时
> 逐条回代码核实后的条目、等级与整改结果。编号沿用回执的；分级按 `docs/规范/审计规范.md`。

- **计数**：P0 0 / P1 0 / **P2 2** / P3 0
- **处置**：两条都修掉。

## 发现与整改

| 条目 | 等级 | 发现（核实后） | 证据 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| C-P2-1 续派没有清掉上一轮的「已停止」 | P2 | `web/js/harness/flow/agentfile.js` 的 `resumeAgent` 复活原档时清了 `done` / `err` / `interrupted`，没清 `stopped`。注册表同步对本地「已停止」是单向保留的——留着它，新一轮刚起、后端还在报运行中的那一拍就被压成「已停止 + 已完成」 | 【已证实】 | 复活分支加 `a.stopped = false`，注释写明为什么（注册表同步的单向保留） | `tests/js/flow-ledger.test.mjs` 续派用例的夹具加 `stopped: true`、期望 `stopped: false`；对照是拿掉这一句（`mutant('agentfile', "    a.stopped = false;\n", '')`） |
| C-P2-2 孤儿结稿没有过墙钟回拨的判定 | P2 | `src/harness/v4hub.py` 的 `_finish_if_orphaned`：进程启动时刻晚于此刻（墙钟回拨到了进程启动之前）时，锚点落在回拨前的时间轴上，回拨后写的行都「早于」它——没有依据判是上一代写的，却照样结稿。读模型的代次锚点同此判定，那边已经判了 | 【已证实】（读码；触发条件是系统时钟回拨到当前进程启动之前） | 进程活着时多一条：`started` 晚于此刻就不动（与「拿不到启动时刻」同样处理）；docstring 同步 | `tests/test_v4feed.py` 的 `test_a_child_feed_rebuilt_from_a_dead_process_is_finished_at_once` 加一格「启动时刻晚于此刻：不结稿」，对照是把回拨判定拿掉（源码替换）后同一格被结稿 |

## 核实手段

- `node --test tests/js/flow-ledger.test.mjs` **11 过**。
- `tests/test_v4feed.py` + `tests/test_subagent_chain_state.py` **173 过**。
