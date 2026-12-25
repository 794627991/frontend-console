# 对抗审计报告：工作区（基准 HEAD `0e2e06e1` v4.1.0-a813）—— e487d28f-8d2cb998 区间审计整改 + 子代理 PromptTooLong 修复

- **git 版本**：`0e2e06e1`（v4.1.0-a813），工作区未提交
- **审计日期**：2026-12-26
- **行号基准**：工作区当前文件，相对 HEAD `0e2e06e1`
- **审计方法**：3 路白盒对抗子代理分域（域 A/B 前端 React 整改、域 C 后端与终端、gateway_guard 修复与文档），逐块读 `git diff` + 定点跑测试 + 只读复现脚本；主会话整改并复核
- **范围**：e487 区间整改的全部源码/测试/文档工作区改动 + gateway_guard 20 MB 常量修复 + 对应文档

## 结论

第 1 轮：**P0=0 / P1=1 / P2=12 / P3=15**（P1 在域 A：`_vcsReload` 过期拍校验只覆盖成功分支）。**FAIL（1 条 P1）**。
整改后（本轮内修完 P1 + 全部 P2 + 主要 P3）：P1=0；P2 产品源码 1 条（`gateway_guard` docstring 动机声明）已修；余为文档/测试侧口径，已随批修正。

## 发现明细（第 1 轮，按域汇总）

### P1

- **P1-1【已证实】`web/js/vcs/vcs-panel.js` `_vcsReload` 的过期/作废判定只覆盖成功分支**：`.catch(e => { VCS.busy = false; VCS.data = { err: String(e) }; _vcsPaint(); })` 无 `alive()`/`VCS.root !== root0` 校验——poller 看门狗作废后迟到的失败拍把当前数据覆盖为错误块；手动 `refresh()` / `switchRoot()` 不作废在途 poller 票，旧拍后回覆盖新数据；早退分支无条件 `VCS.busy = false` 误清新一趟忙态。与注释「发起与回来都不作数时不碰界面」、交接口径「加 live/root 校验」不符。
  - **修法（已实施）**：新增 `_vcsReloadReq = guard()` 代次凭据，每趟 `_vcsReload` 开头 `claim()`，`alive() = _vcsReloadReq.live(mine) && (!live || live())`；成功 / 失败 / 早退三条路都先判 `alive()` 与 `root0`；`_vcsBusyMine` 按趟归属忙态。
  - **复核**：`tests/js/vcs-ctl.test.mjs` 新增 2 条（过期失败拍不覆盖、手动刷新与旧拍乱序不覆盖）15 passed。

### P2（域 A/B 前端）

- **P2-1【已证实】`hex-diff.js` `buildHexDiffTab` 挂壳失败无回滚** → 补 `try/catch`：撤 tab/wrap、放回空态（`es || es0`）、`removeConn(conn)`（走公共件，生命周期守卫要求）、`notifyTaskDone` 失败收尾、重抛；`diff-viewer.js` `tohex` 分支 `.catch(showBanner)`。
- **P2-2【已证实】`diff-viewer.js` 挂壳失败不收尾 `notifyTask` 通知，调用方同步 try/catch 捕不到 async 抛错** → catch 内补 `notifyTaskDone`；`vcs-panel.js:202`、`:1006` 两处改 `.catch(showBanner)`。
- **P2-3【已证实】合法「非版本控制目录」被归入错误块，`Head` 的 `!D.vcs` 分支成不可达死代码** → `src/vcs/api.py` `_guard` 对 `_ERR_NOT_WC` 加 `code:"not_wc"`；`vcs-panel.js` 把 `js.code` 落进 `VCS.data`；`vcs-view.jsx` 错误块与 `Head` 条件改按 `D.code !== 'not_wc'`；新增 `tests/test_vcs_guard_code.py` 2 passed 与 `vcs-react.test.mjs` 真实形状用例。
- **P2-4【已证实】测试声明与断言不符**：`vcs-wiring` 第二用例补齐提交确认弹窗（listHtml/newHtml）与展开清单 `CfBlock` 引用稳定断言并删死变量；`vcs-react` / `doc-react` 的源码正则否定匹配改行为断言（渲染结果含 ICO16 SVG 等）。
- **P2-5【已证实】`editor-wiring` 回滚用例断言不足、开关复位无保护、hex-diff 无覆盖** → 用例包 `try/finally`，断言空态放回、连接表无残留，补 hex-diff 挂壳失败与 diff 通知收尾两条。

### P2（域 C 后端/终端）

- **P2-1（产品）【推演】`terminal-core.js` `_termAfterStream` 抛错回滚只撤壳与 DOM**：未清 400ms 滚动条定时器 / resize 定时器、未 dispose xterm/WebGL、未 `runTabDisposed(conn)`、未恢复被移除的 `.empty-state` → catch 内补齐；`buildTerminal` 调用处包 try/catch 放回空态。
- **P2-2/P2-3/P2-4（测试）**：`term-wiring` 补回滚覆盖面用例（含变异对照）；`test_v4rebuild.py` 补 `_rewind_mark` 透传返回值断言 + 独立用例；`test_session_launch.py` 补不 stub `_rewind_mark`、只让 `_trace_append` 返 False 的整链用例；`term-ctl.test.mjs` 补 `_cmdLoadRecent` 四场景。

### P2（gateway_guard 与文档）

- **P2-1（产品源码 docstring）**：`gateway_guard.py` 模块 docstring「字节墙先撞上」在新 20 MB 阈值下不成立 → 改写为「正常文本在 20 MB 前早已由 CLI token 压缩处理；护栏兜底异常字节密度与网关 20 MB 拒绝的翻译」。
- **P2-2（文档）**：交接/调研文档「18.4 MB」口径 → 改 18.0 MiB（18,874,368 字节）并写实际边界三态。
- **P2-3（文档）**：`docs/README.md` 宣称 lanzi 已改 React → 改为「批 02 兰子面板按用户令未做」。
- **P2-4（文档）**：`工程实现说明.md:735` 路径与括注矛盾 → 括注改「因用户令撤销归档，已移入历史待办与报告」。

### P3（已修主要项）

- `vcs-panel.js` 头注释「写操作全显式确认」→「除撤销暂存外」；tick 注释去掉「重新武装」；`_vcsRemoteClose` 早退分支也清 `fields`。
- `transcript.py` 截半失败 `except Exception: pass` → `log.warning` 留痕。
- `docs/README.md` 规范计数 / 节数 / `react迁移` 目录行口径；批 10 文档用例数 15→16、57→61、提交弹窗与远端弹窗过期口径订正。
- `tests/test_lanzi_webbridge.py` docstring 与 `[::1]` 放行一致；删 `_NoLock` 死方法；`role_behavior.py` / `test_role_behavior.py` 注释口径；`tests` 内去掉审计编号引用。
- `tools/check_graph.py` 头 docstring 补 `--help`。
- 调研文档 §8.5 16→17 passed。
- `doc-wiring` 变异对照不依赖缩进格式；`doc/view/core.js` 删只写死字段 `noteEl`。
- `term/cmd-lib.js` `_cmdLoadRecent` 网络失败收敛 `recent:false`（不退在 null 加载态）。

## 已核查无问题

- `useHtml` / `icoObj` 等 `dangerouslySetInnerHTML` 引用稳定（React 19 按引用比较）、`vcsView` 去掉 React 持有被控制器 innerHTML 覆盖的子树、`hero` 历史分页抽取等价、`hex-diff` `_hxdAction` 重构等价、`pane-view` 渲染抛错卸根、`markdown.js` setNote 随销毁信号取消、`gateway_guard` 常量与调用链全查、`_trace_append` 返回语义与三个调用点、`_rewind_mark` 透传、role 行为登记口径、`[::1]` 正向与 lookalike 负向、`regression` 坏样本 `buttons=3` 与判据一致。

## 未覆盖范围

- 未跑全量 pytest / 前端工具链六项（`tools/js-tooling/node_modules` 为空，缺 espree，`test_function_length` 的 JS 扫描跑不起来——环境限制，非本次改动）。
- 未真机 / 真实浏览器验 React 重渲染（AI 不执行打包；真机由用户验收）。
- 非本会话的并行改动（`web/js/sys/*`、`claude_default.py`、`model_table.py`、`flow/model.js`）未审。

## 自验基线（整改后）

- node（改动范围 13 份）：164 passed，0 fail；`build.mjs --check` 78 个 .jsx 一致。
- pytest 定点：`test_lanz_gateway_guard` 17、`test_comment_hygiene` 9、`test_lifecycle_guards` + `test_state_guards` 26、`test_vcs_guard_code` 2、`test_v4rebuild` + `test_session_launch` `-k "rewind or trace"` 17、`test_lanzi_webbridge -k "bridge_accepts... or bridge_rejects... or keepalive"` 5 —— 全过。

## 复审（第 2 轮，1 路白盒子代理）

- **结论**：P0=0 / P1=0 / 新发现 P2=3 / P3=5。上一轮 P1-1 主缺陷已修（成功/早退/失败三路均判 `alive()` 与 `root0`，忙态按趟归属），其余整改项已修。
- **新发现与处置**：
  - P2-A `_vcsTickStart` 的 poller fn 入口 `if (VCS.busy) return` 在看门狗作废票后仍被挡死 → 记录上一拍 `live` 闭包 `_vcsTickLive`，上一拍已作废时清忙态并由新拍接管；补用例「轻拍被看门狗作废后下一拍接管恢复」。**已修**。
  - P2-B `_cmdLoadRecent` 切走 + 旧请求失败停在 `recent:null` → catch 与成功分支同构（切走按当前连接重拉 / 切空置 false / 仍本连接置 false）；补用例。**已修**。
  - P2-C 四个 `mount*` 渲染期同步抛错未卸根 → `diff-viewer-view` / `hex-diff-view` / `editor-view` / `term-shell-view` 的 mount 函数照 `mountDocOpenPane` 包 try/catch 卸根再抛，重转译。**已修**。
  - P3：`vcsPanelTeardown` 补 `_vcsReloadReq.revoke()`；`hex-diff.js` totext 调用加 `.catch(showBanner)`；首次 `/api/bin/diff` 失败放回 `es0`；测试侧去掉审计编号与死变量。**已修**。余下既有小项（`diff-viewer.js` 其余 build 调用点、`vcs-view.jsx:47` 死分支、`_vcsReloadLog` switchRoot 竞态）属存量，不阻塞。
- **终审局部测试**：node 13 份 166 passed / 0 fail；`build.mjs --check` 78 个 .jsx 一致；pytest `test_lanz_gateway_guard` / `test_vcs_guard_code` / `test_comment_hygiene` / `test_lifecycle_guards` / `test_state_guards` / `test_web_build` 67 passed；`test_v4rebuild` + `test_session_launch -k "rewind or trace"` 17 passed；`test_ui_no_emoji` 6 passed。
