# 交接：AI 同屏终端 + MCP run_script 代码执行模式（2026-12-23）

## 需求来源
用户原话：
- 「新增功能：AI操作ssh或者串口等终端时，在侧边打开让我看到，现在已经有的：工具能够操作我已经打开的串口或者ssh或者telnet，但是不是同屏的，要求是类似AI浏览器，要同屏，它操作啥我就能看到啥，如果我已经打开，就是同步映射一下，如果是我没打开的，那就直接在侧边和终端里同步打开，相当于后端直接开的，前端也要能同步出来，前端同步出来还不够，AI同屏的侧边也要同步。就是这么个需求……按照新需求，走完整工作流」
- 对齐拍板（ask_user）：分屏终端**可接管**输入；AI 建出的左侧终端 tab **后台建出不切走**；**AI 建连成功 / 首次操作就弹**；覆盖**所有终端类型**（串口 / SSH / Telnet / 本地 shell）。
- 用户补充：「并且要对MCP超级加强，现在的MCP太死板，我想要增加MCP直接能够运行脚本的更自由的能力，我希望你能去找一找有没有更好的MCP接入技术」→ 对齐拍板：**代码执行模式**（参考 Anthropic Code execution with MCP：把工具暴露成脚本 API，在独立子进程里跑 AI 写的 Python 脚本，只把最终结果回给模型）。

## 根因 / 现状
- 现有 MCP 终端工具（connect_serial / connect_ssh / send_command / send_raw / send_burst）直接打后端 HTTP（/api/ai/send 等），前端左侧终端 tab 由用户手动打开才看得到；AI 建连后前端不弹任何东西，AI 建的连接在用户界面上不可见（不是同屏）。
- AI 浏览器（ai_browser.py + ai-browser.js）已有「会话右侧分屏 + 按会话号分流 + 舞台」一整套模式可以照搬。
- MCP 只有单步工具，没有循环/等待/匹配/分支能力；复杂排查要模型来回很多轮。

## 怎么改的
### 一、AI 同屏终端
- `src/harness/ai_term.py`（新）：Blueprint `/api/ai_term/show`（POST {port_id, force?}）、`/api/ai_term/forget`（POST {port_id}）。`show_for` 按连接身份（`_conn_meta`：kind/label/baud/host/user/shell/cwd/gen）做推送去重，推 `ui_action: ai_term_open {port_id, tid, meta, sid?}`；会话号走 `ai_browser._request_sid()`（X-MCP-Parent 父进程链）。`/forget` 由前端关掉分屏伪 tab / 切会话清场时回报，清掉去重项。
- `src/harness/plugin.py`：harness-browser 插件 blueprints 加 `src.harness.ai_term:ai_term_bp`（main 进程）。
- `src/harness/mcp_server.py`：新增 `_notify_term(url, port_id)`（POST /api/ai_term/show，失败不影响工具结果），在 `connect_serial` / `connect_ssh` 成功后、`send_command` / `send_raw` / `send_burst` 发送前调用。
- `web/js/term/terminal-core.js`：新增观察者机制 `addTermWatcher(portId, {raw, state})` / `_notifyWatchers` / `_termWatchers`；合并流 SSE 的 raw / connstate 帧同时转给观察者（左侧连接不存在时也转，供只有分屏同屏终端的场景）；`_termWatcherPorts` 参与流的保活（`_streamWanted` / `closeTermStreamIfIdle`），观察者存在时左侧关闭不关流。导出 `addTermWatcher`。
- `web/js/harness/ai-term.js`（新）：`onUiAction('ai_term_open')` → `open(d)`：
  - `_ensureLeftTab(portId, meta)`：左侧终端 tab 不存在时后台 `buildTerminal` 并登记 `connections` + `refreshSidebar / refreshGlobalStatus`，不 switchTab（用户拍板「后台建 tab，不切走」）；已存在就复用。
  - 别的会话发起（`sid && sid !== _HG.sid`）：只建左侧 tab，不在当前会话分屏里弹。
  - 当前会话 / 认不出会话号：`buildClaudeHarnessTab` → `_ensurePane` 建 `__aiterm__<portId>__<sid前8>` 伪 tab（xterm + 头 + 状态条；/api/buffer 历史上限 500 行打底 + watcher 实时 raw；输入走 `termSendRaw`，telnet 回车转换与左侧同一入口；FitAddon + ResizeObserver + rafSlot 合帧；状态帧按 gen 过滤；主题热调跟随 onThemeApplied）→ `_subShow` + `_subActivate` + `_sub.manual = true`（回合终结不自动收）→ `_subPseudoOnRebuild(tid, ...)` 登记切回会话时重建；`onDestroy = _destroy` 在用户 ✕ 关闭时删登记并 `/forget`，`_sub.resetting` 切会话清场时保留登记供重建。
- `web/js/main.js`：引入 `./harness/ai-term.js`；`web/style/harness.css`：`.hg-aiterm-*` 样式（头/终端区/状态条，与 AI 浏览器同款）。

### 二、MCP run_script（代码执行模式）
- `src/harness/mcp_script.py`（新）：脚本子进程。`script_main()` 读 stdin 一行 JSON `{url, script}` → `run_script()` 在独立作用域 `exec` 脚本 → stdout 一行 JSON `{ok, result, stdout}`。脚本可用：`term.observe / list_ports / connect_serial / connect_ssh / send_command / send_raw / send_burst / get_buffer / disconnect / list_open_logs / read_log / log_count / search_log / compare_files / diff_logs / tftp_*`、`api.get / api.post`、`sleep`、`re / json / os / time`；终端类方法操作时同样调 `/api/ai_term/show`（同屏）。print 收集进 stdout（上限 20000 字符），result JSON 化（上限 60000 字符）。HTTP 带 `FC_MCP_PARENT` → `X-MCP-Parent`。
- `src/harness/mcp_server.py`：`tool_run_script(url, script, timeout=180)` 起子进程（源码形态 `python mcp_script.py`，冻结形态 `--mcp-script`），硬超时、stdin/stdout JSON、崩溃/非 JSON 回错误文本、`_format_script_result` 排版；`_TOOLS` 增 `run_script`（描述列全可用名字与示例）；`_dispatch` 分派。不在 `_RETRY_SAFE_TOOLS`（有副作用，不自动重试）。
- `src/main.py`：新增 `_run_mcp_script_mode()` 与 `--mcp-script` 分支（与 `--mcp` 合成一个 if，保持 `main` 不超函数长度基线）。
- 守卫基线/快照：`tests/assembly_roots_baseline.json`（main.py 的 `from src.harness import mcp_script` 入口分派登记）、`tests/helpers/import_all_child.py`（HOST_SIDE 加 ai_term / mcp_script）、`tests/route_inventory.json`（两条新路由）、`tests/js/dep-graph.json`（235 模块）、`tests/js/modules.txt`、`tests/test_js_tooling.py`（NODE_TEST_FILES 登记 ai-term.test.mjs）。

### 测试
- `tests/test_ai_term.py`（9 条）：推送去重 / force / forget、各类型 meta、未知端口、/show /forget 路由、MCP 终端工具调用顺序（/show 先于发送；connect 后弹）、/show 失败不挡命令、run_script 工具清单与分派、脚本子进程真跑（result/stdout/异常/超时）、格式化。
- `tests/js/ai-term.test.mjs`（6 条）：labelOf、当前会话展开链、别的会话只建左侧 tab、无会话号照旧展开、同 tid 复用、变异对照。
- `tests/test_mcp_connect_wait.py`：同步断言「建成后多一条 /api/ai_term/show」。

## 自测
- `python -m pytest tests/test_ai_term.py tests/test_mcp_connect_wait.py -q` 21 passed。
- `node --test tests/js/ai-term.test.mjs tests/js/term-stream.test.mjs tests/js/term-wiring.test.mjs` 61 passed；`node tools/js-tooling/run.mjs test` 2245 passed。
- 守卫：`test_ui_action_contract` / `test_plugin_contract` / `test_backend_import_all` / `test_import_targets_exist` / `test_capability` / `test_server_is_pure_assembly` 61 passed；`test_role_routes` 19 passed（快照已按新路由更新）；`test_js_tooling` 19 passed（modules.txt 重生成 + NODE_TEST_FILES 登记）；`test_comment_hygiene` 9 passed；`test_function_length` 11 passed；`test_lifecycle_guards` / `test_state_guards` 26 passed。
- 前端工具链：`analyze` PASS（235 模块、域间环 2 未增）、`lint` 0 error、`guards` 通过、`regress` / `shell` PASS；`python tools/js_dep_graph.py` 快照已重算（235 模块）。
- 自查修正：`_fromOther` 与 AI 浏览器同口径（欢迎页 `_HG.sid` 空时带会话号算别的会话）；重建面板不删登记、旧壳拆除同步清 ResizeObserver/rafSlot；shell 首开 `shell:cmd:1` 不显示序号；`main.py` 的 `--mcp-script` 与 `--mcp` 合并为一个 if 保持 `main` 不超函数长度基线（416→414）。

## 未做 / 待用户
- 未在真实桌面壳里点过（源码运行的旧后端实例并未加载新路由，需重启工具后再验同屏弹窗与 xterm 显示）；未打包、真机未验。
- 无沙箱的 run_script 为「代码执行模式」的用户拍板产物（同本机 Claude Code Bash 能力级）；如需限制需另提需求。

## 对抗审计第 1 轮（1 子代理，白盒）→ FAIL：P0 0 / P1 4 / P2 4 / P3 3
整改（全部已修）：
- P1-1 `test_no_deep_import` 红：`src/main.py` 入口分派导入了不在 EXPORTS 的 `mcp_script` → `src/harness/plugin.py` EXPORTS 补 `mcp_script`（同 ask_mcp 类）。
- P1-2 冻结形态 `--mcp-script` 的 stdout 在 `backend_log.install()` 之后才重开，被 `_TeeStream(None)` 吃掉 → `src/main.py` 的 `backend_log.install()` 排除名单加 `--mcp-script`（顺带补 `--mcp`，同属 stdio 协议子进程，原先也漏了）。
- P1-3 观察者注销走 `closeTermStreamIfIdle(portId)` 会把左侧终端还在用的 `_termStreamPorts.delete(portId)`，左侧终端断流 → `terminal-core.js` 拆出 `_closeTermStream()`，观察者注销只判 `_streamWanted()`，不动左侧登记。
- P1-4 去重表只按 `port_id` 记、跨会话同一连接被吞 → `ai_term.py` 改为按 `(port_id, sid)` 分键，`/forget {port_id}` 清该连接全部会话条目；补测试 `test_show_for_same_port_from_another_session_is_not_deduped`。
- P2-1 声明与实现不符（get_buffer 不弹）→ `tool_get_buffer` 与 `mcp_script._Term.get_buffer` 加通知，声明成立。
- P2-2 `tool_run_script(timeout="abc")` 抛 ValueError → try/except 回落默认再钳制；补测试。
- P2-3 用户关掉伪 tab 后 `_subPseudoRebuild[tid]` 残留 → `subpane._subPseudoOnRebuild(tid, null)` 支持注销，`ai-term._destroy` 非清场路径调它。
- P2-4 `retrying` 状态分屏状态条仍写「已连接」→ `state()` 加 retrying 分支显示「连接已断开（自动重连中）」。
- P3-1 注释乱码；P3-2/P3-3 注释/docstring 与实现对齐。
修复后复跑：`tests/test_ai_term.py` 12 passed、`test_no_deep_import` / `test_mcp_connect_wait` / `test_ui_action_contract` / `test_function_length` / `test_capability` / `test_server_is_pure_assembly` / `test_plugin_contract` 全过；`test_backend_import_all` / `test_core_plugin` 39 passed；`test_role_smoke` 39 passed；前端 `ai-term / term-stream / term-wiring / side-memo / sub-tabs` 93 passed；`analyze` PASS、dep-graph 未变、`test_comment_hygiene` 9 passed。

## 对抗审计第 2 轮（复审第 1 轮 P0/P1）→ PASS：P0 0 / P1 0
第 1 轮 4 条 P1 全部核实已修；新发现的不阻塞项已顺手修掉：
- P2-A `tool_run_script(timeout=1e400/inf)` 抛 OverflowError → except 扩到 `(TypeError, ValueError, OverflowError)`；补测试。
- P2-B 观察者与合并流互不误关无测试 → `tests/js/term-stream.test.mjs` 新增 4 条（左侧+观察者同挂注销不关流、仅观察者、先关左侧留流、变异对照）。
- P2-C docstring 写「源码形态 python mcp_server.py --mcp-script」与实现不符 → 改为「冻结 exe --mcp-script；源码 python src/harness/mcp_script.py」（`mcp_server.py` / `mcp_script.py` 头部）。
- P2-D 脚本侧 `term.connect_*` 超时不取消后端建连 → `mcp_script._Term._connect` 带 conn_token、超时/失败 finally 里 POST /api/connect/cancel（与 mcp_server 的建连工具同款）；补两条测试。
- P3-A `plugin.py` 私有清单注释补 `ai_term`；P3-B `dispatchStreamItem` 的存在性判据保留（测试切片跑单段的兼容，已注记原因）。
复跑：`tests/test_ai_term.py` 14 passed；相关后端守卫 91 passed；`test_comment_hygiene` 9 passed；前端 `term-stream / term-wiring / ai-term / side-memo` 79 passed；`analyze` PASS、`js_dep_graph --check` 与 `js_script_manifest --check` 一致。
