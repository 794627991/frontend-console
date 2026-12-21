# 第 1 轮 · B 路：终端建连改异步

> **关于原文**：本路子代理回执的原文没有保留下来（主会话上下文压缩时丢失）。下面是主会话收执时
> 逐条回代码核实后的条目、等级与整改结果。编号沿用回执的（收执时记下了）；分级按
> `docs/规范/审计规范.md`，证据等级是主会话核实后的认定。

- **计数**：P0 0 / **P1 2** / **P2 3** / P3 1
- **处置**：全部修掉（P3 那条改声明与注释，代码不动）。两条 P1 的修复进第 2 轮复审。

## 发现与整改

| 条目 | 等级 | 发现（核实后） | 证据 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| B-P1-1 前端在请求在途时放弃，只掐请求、不告诉后端 | P1 | `web/js/term/sidebar.jsx` 的 `_connectStart`：`POST /api/connect` 还没回话时用户点取消 / 请求超时 / 网络出错，只 abort 了 fetch。后端可能已经受理并起了建连线程——建成了没人认领：串口被占死，设备上留一条没人用的会话 | 【已证实】 | `catch` 开头补发一次 `POST /api/connect/cancel {conn_token}`（发不出去就算了，不吞掉原来的取消结果）；用户点了取消的照旧回「已取消」 | `tests/js/term-wiring.test.mjs` 新增「请求还没回话就放弃……除了掐掉请求，还告诉后端别建了」（点了取消、请求超时两种来路；fetch 替身对扣住的请求等到 abort 才 reject；对照是去掉补发）；连带 `batch3-react.test.mjs` 的宿主替身补 `notifyPop` 导出 |
| B-P1-2 MCP 工具的发起请求在 `try` 之外 | P1 | `src/harness/mcp_server.py` 的 `_connect_wait_result`：发起 `POST /api/connect` 那一句在 `try` 外面，它自己超时 / 断连时不走「没等到结果就取消」——后端可能已经受理，那次建连没人取消，同上 | 【已证实】 | 发起请求挪进 `try`；回绝路径先置 `settled` 再返回（取消只针对没拿到结果的那一次） | `tests/test_mcp_connect_wait.py` 新增 `test_connect_ssh_cancels_the_build_when_the_request_itself_cannot_get_through`（行为断言 + 源码替换的对照：挪回 `try` 之外则取消记录为空） |
| B-P2-1 结果落库的写序与回收判据 | P2 | `src/term/routes.py` 的 `_connect_settle` 在锁外写 `result` / `state`，`finished_at` 又晚于 `state` 写——查询接口按 `state` 决定带不带 `result`，中间那一瞬能读到「已结束但没有结果」；`_connect_jobs_prune` 的条件只看「不是 pending 且超过保留期」，`finished_at` 还是 0 的记录被 `now - 0` 判成早已过期 | 【已证实】（读码；触发条件是查询恰好落在两次写之间 / 记录刚翻状态还没写时刻） | 三项都在 `_connect_jobs_lock` 内写，时刻先于状态；回收条件加「有结束时刻」 | `tests/test_term_connect_async.py` 新增 `test_a_record_whose_end_time_is_not_written_yet_is_never_treated_as_expired`（行为断言 + 源码替换的对照） |
| B-P2-2 终端页的复查不把请求交回轮询器 | P2 | `web/js/term/terminal-core.js` 的 `_connectRecheck` 里 `fetch(...).then(…)` 没有返回 Promise：`poller` 的「在途不叠」看不到这一趟，慢后端上一拍叠一拍 | 【已证实】 | 改成 `return fetch(…).then(…).catch(() => {})`（交回轮询器；失败不冒成没人接的拒绝） | 既有「等建连结果的终端」用例加断言：登记给轮询器的函数返回的是 Promise |
| B-P2-3 声明写得太绝对 | P2 | 《实现说明》第 23 章与 `base_conn.py` 的注释把「同目标并发只保留一条」「控制帧不丢」写成了无条件成立 | 【已证实】（声明与实现不符） | 声明加限定；注释改成讲现行规则 | —（文档与注释） |
| B-P3-1 控制帧满队列的声明与实现不符 | P3 | `base_conn.py` 的控制帧队列满了会丢帧，注释却说不会丢 | 【已证实】 | 改注释与声明：「才丢控制帧——覆盖同端口同类型的上一条，本车道没有上一条时丢全局最旧的一条」。代码不动（丢帧策略本身是有意的） | —（注释） |

## 核实手段

- 前端：`tests/js/term-wiring.test.mjs` 等点名了改动源的文件 **81 过**；`analyze` PASS
  （它查出 `sidebar.jsx` 用了 `notifyPop` 却没有 import——测试替身注入了这个名字所以单测全绿，已补 import 并重新转译）。
- 后端：终端域定点（`test_term_connect_async`、`test_mcp_connect_wait`、`test_ssh_conn` 等）**165 过**。
