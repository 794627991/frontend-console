# D 路审计报告：测试断言成色与守卫基线（a795..a801 区间，提交时点）

- **git 版本**：`a7e2b924`（v4.1.0-a801 ZCode 换基座二阶段第 1 步…），分支 `zcode-base`
- **审计日期**：2026-12-23
- **行号基准**：**提交时点 `a7e2b924`**（`git show a7e2b924:<path>`）。工作区在途改动（I4：zcode_migrate / zcode_store / 新测试与 fake_zcode、test_zcode_translate 等）**不在本报告内**，引用时注明。
- **审计方法**：纯读码（Read / git show / git diff）；函数长度用 `python -I` + ast 对提交时点内容统计（脚本在 `D:\AI_PROJECT\test\audit_d\`，未落 C 盘）；**未运行任何 pytest**。
- **范围**：`git diff 92a83700..a7e2b924 --stat -- tests/` 的 25 个文件（新增 10、改动 15，计 +6499/−241，不含 vendor），逐文件定位，改动块逐块读，新测试文件按任务指定比例抽样。

## 结论

**测试侧 P2 = 1，P3 = 2**（按《审计规范》§1：测试代码问题不计 P0 / P1、不计修复轮次）。整体：**PASS（测试侧不触发必修）**——四个 zcode 新测试文件与新增守卫普遍是行为断言、坏样本对照与变异自检齐全，成色高于工程平均；唯一实质问题是第 4 轮点名的**替身宽松 + 两条回退用例假绿在提交时点仍未修**（工作区已修，不在本区间），它关联的产品缺陷即第 4 轮 P1-1，判级随产品线走。

## 发现明细

### 测试-1（P2）【已证实】提交时点的替身对未编排请求一律回 `{}` 且不校验参数，两条回退用例假绿——「先建后订阅」顺序错乱测不出来

- **位置**：`tests/helpers/fake_zcode.py:43-54`（`FakeZcode.call`）；`tests/test_zcode_translate.py:1196-1207`（`test_a_resume_that_is_refused_falls_back_to_a_new_session`）、`:1209-1238`（`test_an_empty_session_the_base_never_stored_is_rebuilt_on_revive`）
- **证据**：
  - 提交时点替身（126 行版，sha256 前 12 位 fc04874e7437）`call()`：`if method not in self.script:` 之下 `session/create` 恒回 `{"sessionId": self.new_session}`、`session/resume` 恒回 `self.resumed`、**其余一切方法回 `{}`**——不建会话登记表，`session/subscribe` 带哪个 sessionId 都放行，`session/prompt`、`session/send` 同理。
  - 两条回退用例的断言只有：调用顺序 `["session/resume", "session/create", "session/subscribe"]`、`s.session_id`、`s.lineage`、sysnote 文本、meta 落盘。**没有一条**断言 `session/subscribe` 的参数或 `s._ztr.parent_sid`（对照 `:1078-1080` 建会话路径断言了 `sub == {"sessionId": "zc-new-1", …}`、`:1164-1176` 正常续会话路径断言了 `sub == {"sessionId": "zc-old-9", …}`——同一文件内风格一致，回退两条漏了）。
  - 变异推演（读码实证，非猜测）：提交时点 `src/harness/session.py:670-689` 的 `_zcode_resume_fallback` 只改 `self.session_id`（新建号），`_zcode_open`（:654-688）里 **subscribe 与 `self._ztr.bind(sid)` 用的是局部变量 `sid`——回退路径上它仍是旧会话号**。把这条真实缺陷放进提交时点代码，`:1196-1238` 两条用例**照样全绿**：假绿与缺陷同时存在于提交时点，互相印证。
  - 同文件里弱钉（不列为本条独立发现，随本条一并修）：`:1345-1365`（send 中重开链）与 `:1840-1861`（意外退出后 fresh 重续）同样只断言 order 序列、不断言 subscribe 的会话号，靠替身兜底放行；它们的主断言（重发一次、报失败 / 复活成功）不受 subscribe 号影响。
- **后果**：谁把回退后的订阅/绑定改回旧会话号（这正是真实发生过的缺陷），这四条用例全部不红；回归只有真机才能暴露——空会话切回来仍报「会话已失效」。
- **修法**：即第 4 轮 P1-1 第 2 条（替身加建会话/续会话登记表、`session/subscribe` 遇未登记号抛 `-32004`；两条用例补 `sub["sessionId"]` 与 `_ztr.parent_sid` 硬断言）。**工作区在途改动已按此修**（fake_zcode 与 translate 均在工作区修改清单里），但不在提交时点之内——按任务指令仅确认提交时点现状：未修。随产品侧 P1-1 一并复审即可。

### 测试-2（P3）【已证实】`test_bg_shells_route.py` 导入期改写 `st.CONFIG_FILE` 进程级不还，隔离闸门对这类污染仍不报——第 3 轮测试-1 只根治了一半

- **位置**：`tests/test_bg_shells_route.py:22-24`（模块顶层 `_st.CONFIG_FILE = os.path.join(_TMP, "config.json")`）；`tests/test_fc_test_isolation.py:56-59`（`cfg_ok = st._fc_under(st.CONFIG_FILE, iso) or st._fc_under(st.CONFIG_FILE, root)`）
- **证据**：该文件在 `92a83700..a7e2b924` 区间**零改动**（`git diff --stat` 为空）；提交时点 22-24 行与第 3 轮描述一致。同期 `tests/test_bg_hold.py` 已夹具化（autouse `_own_config_file`，直跑块自钉自还——修得对），`test_fc_test_isolation.py` 与 `test_launch_cfg.py`、`test_session_launch.py` 的注释同步把 `test_bg_hold` 从「导入期污染者」名单里摘掉，只剩 `test_bg_shells_route`；但闸门判据没有按第 3 轮修法加「`st.CONFIG_FILE` 在 `FC_STATE_DIR` 之下」这一条，「落盘根内任何位置都算 config 合法家」仍在。
- **后果**：同批全量时 `test_bg_shells_route` 的导入期改写仍会把后续测试文件的 `st.CONFIG_FILE` 基准改走（`_own_config` 型夹具钉住自己的文件，但「沙箱自证」类判据在改走后仍放行）；污染本身不丢数据，属测试卫生。
- **修法**：同款夹具化 `test_bg_shells_route.py`；`test_fc_test_isolation.py` 的闸门加一条「`st.CONFIG_FILE` 在 `FC_STATE_DIR` 之下」。

### 测试-3（P3）【已证实】AI 浏览器「常驻注入」用例的核心断言是源码字符串比对——行为改烂它照样绿（存量风格延续）

- **位置**：`tests/test_ai_browser.py:3172-3188`（提交时点，`test_ai_browser_brief_is_injected_into_every_session`）
- **证据**：断言主体是 `inspect.getsource(session.HarnessSession._zcode_prompt_text)` 里找 `"parts = ["` 与 `"ai_browser_bridge_text()"`，再验 `start()` 的源码含 `"self._zcode_boot("`、`_zcode_boot` 的源码含 `"self._zcode_prompt_text()"`。这是「钉拼装点」的结构守卫：把注入改成条件分支（`if False and ai_browser_bridge_text() in parts`）它照样绿。旧版（92a83700 时点）同函数对 `HarnessSession.start` 就是同款写法，本区间只是把盯的目标从 `start()` 换到 `_zcode_prompt_text()` / `_zcode_boot()`——非新退步；同文件的收尾文本断言（`txt.startswith("【AI 浏览器】")` 等）是实文断言。`tests/test_claude_entry_mode.py:189-206` 的 import 行钉法同类（第 2 轮复审已登记为既有风格）。
- **后果**：无直接用户后果；守卫强度弱于其名字（「有人把它从 parts 拿掉这条就红」成立，「注入被改成有条件的」不红）。
- **修法**：可接受为存量结构守卫；若要收紧，给 `_zcode_prompt_text()` 补一条直调断言（返回全文含 `ai_browser_bridge_text()`），不必动结构钉。

## 替身与夹具成色结论表

| 替身/夹具（提交时点） | 对未编排请求的行为 | 依赖其兜底的用例 | 结论 |
|---|---|---|---|
| `fake_zcode.FakeZcode.call`（:43-54） | 未编排方法回 `{}`；`session/create` 恒回 `zc-new-1`、`session/resume` 恒回 resumed 常量，均不看 params | `:1196-1207`、`:1209-1238` **假绿**（测试-1）；`:1345-1365`、`:1840-1861` 弱钉 | 宽松兜底只伤回退链这四条；`script` 可编程（可抛 ZcodeProtoError），编排过的剧本用例（`-32004/-32603/-32000` 三组、send 重试、模型对齐）都走得通 |
| `fake_zcode.install`（:97-126） | 替换 `resolve_zcode` / `prepare_session` / `write_agents_md` / `ZcodeClient` 四点，`ns.calls/argv/envs/prepares/written` 记录完整 | translate、session_launch、subagent_model_panel 共用 | 覆盖会话启动全部外部触点；env 记录让「密钥不进进程环境」这类负向断言成为可能 |
| `test_zcode_proto._FAKE`（内嵌假 app-server） | 真 python 子进程、同线格式应答；`fake/hang`、`fake/die`、`ignore_eof`、`fake/garbage`、`fake/stderr_flood` 全是**故意做坏**的剧本 | 全文件 36 条 | 成色最高的一份：真管道真线程，坏样本内置 |
| `test_zcode_launch_cfg.sandbox`（:64-92） | `_st` 整体换路径常量；**TOOL_DATA_DIR 与 DATA_DIR 刻意分开** | 全文件 | 路径推错一处断言就落空，设计即防假绿 |
| `wired`（translate :997-1027） | fake_zcode.install + 收尾真 `kill_proc` 清看守线程、清 `_meta` | translate 接线段 | 干净，无跨用例泄漏 |

## 守卫基线核对表

| 基线/设施 | 区间改动 | 核对结果 |
|---|---|---|
| `tests/function_length_baseline.json` | +1/−1：仅 `_do_data_dir_migrate` 433→391 | **一致**。ast 统计提交时点源码：19 条 py 条目（含 `harness_v4_stream` 266、`_do_data_dir_migrate` 391、`_walk_files` 805、`build` 1377 等）基线值与实测值**全部相等**，无夹带、无放宽。js 条目未逐条核（区间未动 js 基线行） |
| `tests/route_probe_baseline.json` | +1：`"/api/harness/mcp_list": 200` | **符合「探活先审后探」**。同时 `role_runner.py:68` 从 worker 的 PROBE_SKIP 删掉同一路由（原跳过理由「真跑 claude mcp list」随基座更换消失）；调用链第 3 轮已审（`routes.py → askmcp.py` 纯计算，`tests/test_zcode_mcp.py:420-448` 专门断言路由处理期间零次起进程），审计在先、探活在后 |
| `tests/conftest.py` | +26：`fake_zcode` 夹具（按路径加载 helpers/fake_zcode.py，进程内单例） | 无放水：只注册夹具，不动闸门；`isolation_gate` 原样（比对函数自检带同前缀兄弟目录反例） |
| `tests/helpers/role_runner.py` | −1：删 worker SKIP 里的 `/api/harness/mcp_list` | 依赖方即 route_probe_baseline 的新条目，两处同步；SKIP 里其余条目（proxy 判活、SSE、SSO 联网）原样 |
| `tests/test_fc_test_isolation.py` | ±1：注释里污染者名单 `test_bg_hold`→`test_bg_shells_route` | 注释与现状对齐（bg_hold 已夹具化）；判据本身没收紧（测试-2） |

## 测试与实现的对应抽查（变异思路读码推演，未真改文件）

| 抽查 | 变异 | 结果 |
|---|---|---|
| `test_what_counts_as_activity`（12 组）+ `test_heartbeats…`（:1925-1965） | 实现把 `process/resourceSample` 计入活动 | 红：False 组断言与 `s.last_active == old` 都会炸（`session.py:68-80` 实现与参数化一一对应） |
| `test_an_idle_session_is_reaped…`（:1947-1965） | `session/close` 带错会话号 | 红：`c.called("session/close") == [{"sessionId": s.session_id}]` 是精确参数断言 |
| `test_what_counts_as_the_session_being_gone` + `test_any_other_resume_failure…` | `_resume_means_gone` 丢掉 -32603 血统分支（`session.py:91-101`） | 红：参数化两组分别命中 |
| `test_zcode_home_is_the_tool_data_dir…`（launch_cfg:184-212） | `prepare_session` 任何一处从 DATA_DIR 推路径或往 DATA_DIR 落文件 | 红：夹具两目录刻意分开 + `os.listdir(DATA_DIR) == []` 负向断言 |
| `test_close_kills_the_whole_tree`（proto:549-560） | 实现改成只杀父进程 | 红：真子进程 `_pid_alive(child)` 迟迟为真，`_until(..., 10)` 超时 |
| **反例**：`test_a_resume_that_is_refused…`（:1196-1207） | subscribe/bind 用旧会话号（提交时点真实存在的缺陷） | **不红**（测试-1 的假绿） |

## 已核查无问题

| 项 | 结论 |
|---|---|
| `test_zcode_translate.py` 抽读 18 条（回退链、保活 hold 两种时序、活跃判据、原生提问、成员 decline、用量窗口、send 重试、模型对齐、真实录音对照） | 行为断言为主：给基座的回执形状精确到 dict 全等（`box[0] == ("result", {"action": "accept", "content": {"answers": …}}`）、decline 理由整句比对、hold 事件序列计数、usage 公式边界（负数钳 0、全零 None、坏类型 None）；`test_untrimmed_recordings` 用裁剪副本做结构对照（shape 函数比对），正反都有 |
| `test_zcode_proto.py` 抽 7 条 | 超时后迟到响应留 `late_responses` 不乱配、并发 8×15 互不串且 id 计数精确（`{8*15+1}`）、关内 close 不死锁、杀树真查孤儿、stderr 8MB 不憋死——全部真进程行为 |
| `test_zcode_conn.py` 全 12 条 | 坏样本对照齐全（上游原文、四条旧串各剩一条、空文件/非 JS/只声明不赋值/读不了/文件没了都拒），错误类型区分 `ZcodeNotForkError` vs `ZcodeNotFoundError`，另有一条真实产物守卫（`test_the_real_dist_in_this_worktree_is_a_fork_build`） |
| `test_zcode_mcp.py` 抽 8 条 | `test_it_only_returns_a_structure_and_writes_nothing` 做「空结果自检」的对照路（换会落盘的路径列表必须变）；`_host_timeout` 对断言工具自身做坏形态自检；超时声明是常量关系断言（`WAIT_TIMEOUT_MS >= (WAIT_MAX+15+10)*1000`）。第 3 轮测试-3 的 `PROTO_KEYS` 镜像（:32-33）属已登记存量，本区间未恶化 |
| `test_data_dir_migrate_guard.py` 新增 128 行（ZCode 家不随迁 + LOG_DIR 守卫） | 比对函数先自证会报（`before != _snapshot(data_backup)`）；三种现场各一条 + 目标已有 zcode + 迁移窗口写入，全部带对照；LOG_DIR AST 守卫带 6 坏写法 + 3 合法写法对照，解析失败抛异常不静默 |
| `tests/js/mcp-list-card.test.mjs`（新增 135 行） | 从真实源码切函数配假请求真跑，且带 **3 个变异对照用例**（不带会话、换会话也画、标题写回旧文案）证明断言会红——守卫纪律「空结果必须变异自检」的直接落实 |
| `test_ai_browser_engine.py` +26（接口漂移守卫） | 先自证正则扫得到（`{"send","fire"} <= used`），再对真实类属性表断言零缺失，并配缺方法坏样本自检 |
| `test_session_launch.py` 401 行改动（CLI→app-server 迁移，201+/200−） | 断言强度保持：`toolDenylist` 精确 `==`、env 全集精确、prompt 文本正反包含；新增两条 HTTP 用例断言精确（sysnote `==`、错误 JSON 全量 `==` + 会话不留在表里）；boot 收尾补真 `kill_proc` 收看守线程（修泄漏）。第 4 轮未逐行读的 `/api/harness/send` 用例（`test_a_message_to_a_session_that_cannot_come_back…`，:414-434）已补读，无问题 |
| `test_bg_hold.py` 夹具化 | 导入期改写移入 autouse 夹具（monkeypatch 还原）；`__main__` 直跑块自钉自还——污染者根治正确 |
| `test_scheme_capacity.py` / `test_v4stream.py`（各 1 处 noop 补名） | 随收尾链新增 `ask_cancel` / `ask_withdraw` 的同步，`raising=False` 的 noop 外围与测试主旨无冲突 |
| `test_subagent_model_panel.py`（11 行） | 夹具改走 fake_zcode.install，收尾真 kill——与其他文件同款，无断言弱化 |
| `tests/fixtures/zcode/` 两份夹具 | 真实 app-server 录像裁剪（19 行 / 115 行）：无密钥、无内网 IP、无用户路径、无 token 值（`sk-` 命中仅 `sk-id` 类事件 id 前缀）；baseURL 为公开 API 端点；与 `test_the_real_recording_reduces_in_the_real_projection`、`test_untrimmed_recordings` 的断言（行内容、子代理用量 6900 等）强对应 |

## 未覆盖范围

- **抽样比例**：`test_zcode_translate.py`（2585 行）抽读约 400 行（含点名的 1196-1238 全文）；`test_zcode_launch_cfg.py`（1206 行）抽读夹具与约 10 条用例；`test_zcode_proto.py`（661 行）抽约 130 行；`test_zcode_mcp.py`（938 行）抽约 150 行；`test_zcode_conn.py` 226 行抽约 90 行。各文件未抽到的用例按同段风格推断，未逐条断言核。
- `function_length_baseline.json` 的 js 条目（21 个 js 文件）未核——区间内该基线的 diff 只有 py 一行；`src/net/proxy_core.py` 首次 ast 解析报错是我脚本解码问题（文件非 UTF-8），修正后核过、基线一致，非源码问题。
- `tests/fixtures/zcode/subagent_mixed.jsonl` 115 行只做了敏感字段扫描与用法核对，未逐行读全。
- 未运行任何测试（纪律禁止跑 pytest）；替身兜底行为的影响面是读码推演 + 提交时点实现比对，未做真变异实跑。
- 区间内**无改动**的存量测试文件（如 `test_team_*`、`test_roles_removed.py` 等）未审——不在 diff 内。
- 工作区在途改动（fake_zcode 已修版、test_zcode_session.py、test_zcode_migrate.py 等）全部未审，按任务指令排除。

## 残余风险 / 需用户裁定项

- 测试-1 的修复已落在工作区（不在提交时点），最终判定应随**产品侧 P1-1 的修复**一起由下一轮复审对账；若 I4 收笔时替身登记表与硬断言没进提交，本条维持未修。
- 测试-2 的另一半（`test_bg_shells_route.py` 夹具化 + 闸门加 config 检查）尚无在途改动迹象（该文件工作区也不在修改清单），建议随下一批测试卫生一并做。

## 对前轮结论的对账

| 前轮条目 | 对账 | 依据 |
|---|---|---|
| 第 4 轮 P1-1（产品：回退后订阅/绑定用旧会话号） | **未修（提交时点）** | `git show a7e2b924:src/harness/session.py` :654-688：`_zcode_resume_fallback` 改 `self.session_id`，`_zcode_open` 的 `session/subscribe` 与 `_ztr.bind` 用局部 `sid`（旧号）；工作区已改、不在本基准 |
| 第 4 轮 测试-1（fake_zcode 宽松 + 两用例假绿） | **未修（提交时点）** | 本报告测试-1：替身 126 行版 `call()` 兜底原样，`:1196-1238` 无订阅号断言 |
| 第 3 轮 测试-1（test_bg_shells_route 导入期改写 + 闸门不报） | **部分修** | `test_bg_hold.py` 已夹具化（根治一个污染者）；`test_bg_shells_route.py` 区间零改动原样；闸门判据未加 config 检查 |
| 第 3 轮 测试-3（`PROTO_KEYS` 手抄镜像） | **未修（存量维持）** | 提交时点 `test_zcode_mcp.py:32-33` 原样；第 3 轮已定性「可接受，不当协议认得的证据」，无恶化 |
| 第 2 轮「新增测试成色：行为断言为主」的正面评价 | **抽验属实** | 本轮抽 60+ 条用例印证；但第 1/2 轮的正面评价未覆盖 fake_zcode 兜底这一角——第 4 轮抓到的假绿恰在评价盲区，两说并行不矛盾 |
| 第 4 轮「`test_session_launch.py` 新加的 /api/harness/send、`test_v4stream.py` 一行没有逐行读」 | **本轮已补读** | 见「已核查无问题」表：断言精确，无问题 |
| 第 4/5 轮说的基线收紧（`_do_data_dir_migrate` 433→391、`harness_v4_stream` 266 等） | **属实** | ast 全量核对 19 条 py 条目基线=实测，diff 只动声称的一行 |

## 好活点名

- `test_zcode_launch_cfg.sandbox` 夹具「TOOL_DATA_DIR 与 DATA_DIR 刻意分开」——路径推错一处就红，是防假绿的结构性设计。
- `test_zcode_proto.py` 用真子进程做坏剧本（hang/die/garbage/stderr_flood/ignore_eof），替身松紧拿捏在对的地方。
- `tests/js/mcp-list-card.test.mjs` 与 `test_ai_browser_engine.py` 的新守卫都先证明「自己会报」再上岗，`test_data_dir_migrate_guard.py` 的比对函数自检同理——「空结果必须变异自检」在提交时点被普遍执行。
- `test_bg_hold.py` 的修复没有只改受害用例：根治污染者、直跑块自钉自还，注释把「为什么不能放导入期」写清。
- `fake_zcode.install` 的 `written` / `prepares` / `envs` 记录面设计，让「密钥不进进程环境」「指令文件写进私有 home」这类负向断言成为可能。

## 自验基线

- 未运行 pytest（任务纪律：不跑测试）。全部结论来自读码与 ast 静态统计。
- ast 核对脚本 `D:\AI_PROJECT\test\audit_d\fl_check2.py`（python -I 运行，读 `git show a7e2b924:` 内容）：19 条 py 基线条目全部「基线 = 实测」。
- 写盘仅本报告一个文件（任务指定路径，新建）；未改动任何源码、测试、文档；无 `git add` / `commit` / `stash` / `checkout`；未联网、未起进程（除本机 python 脚本自身）；临时脚本在 `D:\AI_PROJECT\test\audit_d\`，未落 C 盘。
