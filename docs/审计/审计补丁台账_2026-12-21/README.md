# 审计补丁台账：审计整改（工作区，a786 之后）

- **日期**：2026-12-21
- **行号基准**：工作区，相对 HEAD `2a429ee0`（v4.1.0-a786）。派第 1 轮时涉及 85 个改动文件与 14 个新增文件
  （之后随整改又有增加），清单见 `docs/历史待办与报告/交接_审计整改总览_a779-a786与a786后工作区_2026-12-21.md` 第 1 节。
- **来源**：两份审计报告的全部发现由主会话接管整改——
  `docs/审计/abb6aa85-2a429ee0_a779-a786_审计报告_2026-12-21.md`（P0 1 / P1 5 / P2 22 / P3 38）与
  `docs/审计/工作区_a786后_审计报告_2026-12-21.md`（P0 1 / P1 2 / P2 9 / P3 12）；
  另含用户实锤的 lanz-web 桥接故障（压缩后模型罢工）与用户 15 项裁定带来的补做。
- **基准**：`docs/规范/审计规范.md`。纪律以 `AGENTS.md` 为准。
- **工作流位置**：八步工作流的第 5 步「审计」——必须派子代理做对抗审计，最多 3 轮；P0 / P1 必修，
  P2 / P3 修掉不另开轮；满 3 轮仍有 P0 / P1 的，带着进第 6 步终审对抗。

## 方法

- **全部白盒**：子代理可以读需求、实现、测试与各份交接分片，并互相对照（规范 §2.5 声明核对）。
- **只读**：`auditor-flash` 类型，不改任何文件（含 `.temp`）、不跑测试与构建、不做 git 写操作。
- **分域八路并行**（每路独立出报告，落在 `rounds/`）：

| 路 | 范围 | 覆盖的产品文件 |
|---|---|---|
| A | lanz-web 桥接与 lanzi 面板（后端） | `src/lanzi/webbridge.py`、`webprompt.py`、`webmodels.py`、`api.py`、`gateway.py`、`state.py`、`quota.py`、`src/harness/ai_providers.py`、`claude_default.py` |
| B | 终端建连改异步 | `src/term/*`（`routes.py`、`base_conn.py` 与四种连接）、`src/harness/mcp_server.py`、`web/js/term/terminal-core.js`、`sidebar.jsx` |
| C | 子代理投影 | `src/harness/subagent_projection.py`、`subagent_readmodel.py`、`web/js/harness/flow/agentfile.js`、`panel.js`、`registry.js` |
| D | 网络面板（TFTP / 下载） | `web/js/net/tftp-ctl.js`、`tftp-panel.jsx`、`tftp.js`、`downloads.js` |
| E | 编辑器与计算器 | `web/js/editor/log-viewer-ctl.js`、`log-viewer-pure.js`、`log-viewer.jsx`、`file-tree.jsx`、`web/js/tools/bitcalc-ctl.js` |
| F | 附件卡片与文档面板 | `web/js/harness/flow/cardrefs.js`、`cards.jsx`、`v4main.js`、`web/js/doc/view/harness-pane.js`、`src/doc/doc_api.py`、`doc_store.py` |
| G | 横切：纪律、基线、守卫 | `AGENTS.md`、`tests/function_length_baseline.json`、`tools/js-tooling/fn-length.mjs`、`tests/test_function_length.py`、四份快照、`tools/editions.py`、《实现说明》、注释纪律抽查 |
| H | lanzi 面板与负载悬浮卡（前端） | `web/js/lanzi/loads-tip.js`、`panel.js`、`quota.js` |

- **主会话不采信回执**：每条发现回代码核实后再定级、再修；修完只做针对性测试。
  子代理报「已核查无问题」的，主会话另看它的核对手段是否成立。

## 铁律

- 只审不改：审计子代理不修改被测代码、不改工作树；整改由主会话在回执核实之后做。
- 不碰真实数据：主会话的验证一律走 `python -m pytest` 的测试自隔离，产物落工程内 `.temp\`。
- 空结果必须自检：报告里的「没发现问题」要写明审了哪些函数、用什么手段。
- 分级不混：【已证实】【推演】【存疑】分开；推演写触发条件；不许拿 P3 判 FAIL，也不许把 P3 抬成 P1。
- 分级只看产品源码（用户在第 2 轮中途裁定）：「文档的不算P0/P1 只有源代码才算」「测试代码不算源码，因此如果
  测试代码出问题，不计算P0/P1修复轮次」——说明性文档与测试代码里的问题照修，但不计 P0 / P1、不计修复轮次。

## 目录

- `STATUS.md`：轮次状态与每轮计数。
- `rounds/round-N-<域>.md`：各轮各域的发现与主会话核实结论。**第 1 轮的子代理回执原文没有保留下来**
  （主会话上下文压缩时丢失，回执到达时没有立刻落盘）——`round-1-*.md` 是主会话收执时逐条回代码核实后、
  按回执的编号与等级整理的条目与整改结果，不是原文；第 2 轮起回执到达即落原文
  （`round-2-B-终端.md`、`round-2-F-附件卡片文档.md` 各有「原文」与「主会话核实」两节）。
- `SUMMARY.md`：终版台账（第 5 步结束时写）。
