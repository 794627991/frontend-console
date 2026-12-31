# 审计补丁台账：不锁大回合 + 子代理状态根治 + 停止键（2026-12-31）

- **行号基准**：工作区，相对 `eee96a6f`（v4.2.0-a019）。工作区里同时叠着两批未提交的改动——
  「回合中插话」批次与本题这一批；**本轮只审本题这一批**，插话批次已另行审计
  （`docs/审计/工作区_回合中插话_对抗审计_2026-12-31.md` 与 `…_终审对抗_…`，PASS）。
- **需求来源**：用户原话「要改，改成和zcode原版一样，不锁死大回合！这样插话也和原版一样了。再就是之前版本子代理
  的状态总是误判，明明没有结束的子代理，判成了结束，结束的或者意外中断的子代理，判成正在运行，切换基座后能否根治？
  再就是增加子代理停止的按键，因为锁死大回合功能取消了，后台任务或者子代理都要有专门的停止，让用户能够按需停下来」。
- **需求 / 实现 / 测试的记录**：`docs/交接_ZCode基座接入_改动与功能清单_2026-12-23.md` 第 23 节（三个阶段各有一段
  「怎么改的」「行为变化」「测试」）；设计与规则：`docs/规范/工程实现说明.md` 第 24 章；实测依据（停止协议的应答形态、
  硬杀后的冷恢复、事件面）：`D:\AI_PROJECT\test\research\bg-subagents\C_隔离实测结论.md`（工程外，不入库）。
- **分档**：涉及面广（源码改动文件 ≥ 6 且改动行数 ≥ 1000）——对抗审计最多 3 轮，每轮 ≤ 3 个 `code-reviewer`，
  只审不改；P2 / P3 不阻塞、P0 / P1 必修；分级只看产品源码（测试与文档里的问题按 P2 报、不计修复轮次）。

## 覆盖文件表（本题这一批的产品源码）

| 域 | 文件 | 阶段 | 注意：同文件里**不属于本轮**的改动块 |
|---|---|---|---|
| A 拆大回合保活（hold） | `src/harness/session.py`（hold 拆除部分：`_held` / `_wake_turn` / `turn_hold` / `stale_hold_repair` / `_bg_hold_*` / `_bg_alive_probe` / `_notice_card` / `_dispatch_frame` 的收口段 / `_zcode_turn_failed` / `_zcode_turn_stopped` / `_stop_async` / `_bg_monitor_tick` / `bg_in_flight_clear` / `note_bg_started`） | 1 | 插话批次：`steer_message`（本轮把它内联的 `v4/command` 调用抽成了 `_v4_command`——**这一处抽助手属本轮 C 域**）、`_steers_drop`、`_steer_fallback` |
| | `src/harness/v4feed.py`（`_on_turn_hold` 与表项、state 的 `held`、result 早退） | 1 | 插话批次：`_on_steer`、`steer_input` 行种类 |
| | `src/harness/routes.py`（`/transcript` 去掉 `stale_hold_repair()`） | 1 | 插话批次：`POST /steer` |
| | `src/harness/lifecycle.py`、`src/harness/transcript.py`（写侧三件） | 1 | — |
| | `web/js/harness/base.js`（删 `hold`）、`v4paint.js`、`panel.js`、`composer/model.js`（`ctxWaitKind`）、`pop/ctxcard.jsx`（含产物） | 1 | `base.js` 的 `steerMode`、`panel.js` 的其余 |
| B 判定链与读模型 | `src/harness/subagent_projection.py`（`_settle_status` / `_mark_dead` / `_settle_by_tail` / `_settle_ents` / `_catalog_end` / 删 `FRESH_WINDOW_MS` `STALE_RUN_MS` `_end_unproven`） | 2 | — |
| | `src/harness/subagent_readmodel.py`（`refresh` 的签名与代锚点、`_catalog_client`、`_probe_children`、`_absorb_store`） | 2 | — |
| | `src/harness/zcode_translate.py`（`_on_subagent`、`_on_bg_task` 的起跑信封） | 2 | 插话批次：`turn.steerQueued` / `turn.steerDrained` |
| | `src/harness/session.py`（`_zcode_runtime_gone`、`_zcode_runtime_started_ms`、`_zcode_open` 末尾、`_zcode_lifecycle`、`note_sub_started` 的 `exec_id`） | 2 | 见上 |
| | `src/harness/v4feed.py:777` 一带的注释 | 2 | — |
| C 停止键 | `src/harness/session.py`（`stop_work` / `stop_handles` / `_v4_command` / `note_bg_started` 的 `task_id` / 常量改名 `_CMD_CLIENT` `_CMD_TIMEOUT_S`） | 3 | 见上 |
| | `src/harness/routes.py`（`POST /work_stop`、`/agents` 应答加 `stop`、`/sessions` 的 `bg_shells` 每条带 `tid`） | 3 | `POST /steer` |
| | `web/js/harness/registry.js`（`_hgRegToLocal` 的 `canStop` / `_stopsHas`、`_hgRegSync` 存 `_HG.stopHandles`）、`sessions.js`（`stopWork`）、`taskpanel.js`、`taskpane/model.js`、`taskpane/pane.jsx`（含产物）、`flow/items.jsx`（含产物，`AgentRow`）、`flow/agtlive.js`、`flow/convhost.js`、`v4main.js`（`agentHooks`） | 3 | `sessions.js` 的 `steerPush` / `setSteerMode`；`flow/items.jsx` 的 `SteerRow`；`v4main.js` 的其余 |

## 方法与铁律（给审计子代理）

- 按 `docs/规范/审计规范.md`：逐块读 diff、沿调用链看每一处调用方、逐个 `try` 看它吞了什么、从声明（注释 / docstring /
  测试名）反查实现；每条发现标【已证实】/【推演】/【存疑】，带 `文件:行号`、证据、后果、修法；「已核查无问题」与
  「未覆盖范围」两节必写；空结果要做自检。
- **只审不改**：不改任何源码 / 测试 / 文档（只写自己的报告），不 `git add` / `commit` / `stash` / `checkout`。
- **不跑全量测试**；要跑只跑与自己域相关的定点，且测试产物不得落 C 盘（pytest 只设 `PYTHONDONTWRITEBYTECODE=1`，
  不设 `FC_TEST_TMP` / `TEMP` / `TMP`、不传 `--basetemp`，默认落工程内 `.temp`）；不碰用户正在运行的工具实例、
  不连 9222；不打印任何密钥 / token。
- 子代理不许再派子代理。

## 轮次

见 `STATUS.md`；各轮报告在 `rounds/`。
