# 交接：三角色 → Agent Teams（2026-12-08）

> 用户令（2026-12-03）：**「三角色不要，完全升级成 Agent Teams，这是更高级的用法」**；审计强制机制**「不要了，全删」**。
> 用户令（2026-12-08 凌晨）：**「全部改完后，写好交接文档（要求全面），然后立即提交推送。后续工作明天再处理。」**

---

## 0. 接手的人 / 工具内 AI 先读这一节

**一句话现状**：代码与文档全部写完并已提交推送（提交号 `a734`，提交信息 `v4.1.0-a734`）。**没打包、真机一项没验。** 下一步是真机验收。

**接手后按这个顺序做**

1. 读本文第 1 节（现状）与第 2 节（明天要做的事）。
2. 陪测前**先让用户完全退出工具再重新打开**——后端删了三个模块，正在跑的进程里还加载着它们；只刷新页面的话前端是新的、后端还是旧的。
3. 真机验收照 `docs/待办_多方案并存与小白化_真机验收_2026-12-06.md` 走：那份手册的**第 0 节**（工具内 AI 的权限边界与固定流程）与 **M 组**（这一批的 13 项）。A7、D8、L1 三条旧条目已经按退役后的样子改过。
4. 第 5 节列的事**要用户拍板，不要自己定**。

**工具内 AI 的边界（与验收手册第 0 节相同，重申要紧的四条）**

- 你自己就跑在被测的 harness 里。**重启工具会杀掉你**：涉及重启的步骤分「重启前」「重启后」两段做。
- 不打包、不构建、不提交、不推送、不改版本号；用户明确说了才做。
- 密钥不许进对话；后端地址不要写死（`GET /api/ai/mcp_info` 的 `backend_url`）。
- 一次性脚本放工程内 `.temp\` 或 `D:\AI_PROJECT\test\`，不落 C 盘；测试只设 `PYTHONDONTWRITEBYTECODE=1`，不设 `FC_TEST_TMP` / `TEMP` / `TMP`。

---

## 1. 现状

| 项 | 状态 |
|---|---|
| 代码 | 写完，2026-12-07 至 12-08 |
| 提交 | `a734`（提交信息 `v4.1.0-a734`），已推送；提交前 HEAD 是 `a733` |
| 打包 | **没打**。打包只由用户本人执行 `打包.bat` |
| 真机 | **一项没验**。界面只在「真实前端 + 接口替身」的验证页里点过 |
| 自动化 | 后端全量 3191 项通过；前端工具链六项全绿、前端单测 415 条；新面板浏览器实测十条通过 |
| 备份 | 阶段 4 之前的文件在 `D:\AI_PROJECT\test\frontend-console_stage4_backup_20261207\`（保留相对路径，不在仓库里） |

**这一批改了什么（用户视角）**

- **三角色没有了**：左栏的「三角色」按钮、会话动态页里的「三角色」行、`/roles` 命令、AI 气泡上的「重主力 / 中主力 / 轻主力」徽章，全部退役。回合结算审计（「直改超线自动派审」）一并删除。
- **换成团队协作**：会话默认开着团队。对 AI 说「组个团队，把这件事拆开做」，负责人会话在共享任务板上建任务、派成员。每个成员是一个独立会话（实施者 / 设计者 / 审核者 / 探查者四种原型），成员各自认领、干活、汇报，负责人等结果、汇总答复。
- **新增「任务管理」面板**：消息流标题行有成员名条（点谁切谁）和「任务管理」入口；右侧分屏里看成员树、任务板、后台命令。
- **新增团队开关**：输入卡上人群图标的按钮。关掉后这个会话回到单干。
- **左栏的「三角色」变成「子代理模型」**：只剩一个下拉——会话用 Task 派出去、定义里没写 model 的那一类子代理用哪个模型。每个 API 方案一份。
- **内置说明书**（升级服务器页「工具说明书」）与**帮助手册**（根 `README.md` 第十二章）同步更新。

---

## 2. 明天要做的事（按先后）

### 2.1 真机验收（最要紧）

1. 用户**完全退出工具再重新打开**。
2. 照验收手册陪测。先做 M 组（这一批的 13 项），M1–M5 验「退役」、M6 起验「团队协作」。**M1、M2、M6 必做**。
3. A~L 组里结果记录表还空着的项一并做（A7、D8、L1 已按退役后的样子改写）。
4. 结果写回验收手册第 8 节。不通过的把现象与取证写进该项「记录」行，**先别往下做依赖它的项**。

### 2.2 等用户拍板的事（见第 5 节，不要自己定）

### 2.3 验收通过之后

- 打包：**用户本人执行** `打包.bat`。打包期间不改源码。
- 设计稿归档：`docs/设计_AgentTeams替换三角色_2026-12-03.md` 已实施，按 `docs/README.md` 的规则应移入 `docs/设计历史/`，并同步《工程实现说明》第 16 节与验收手册 M 组里的两处引用。**这次没移**（用户只授权了写文档与提交）。

### 2.4 明确不在这一批里做的

来自设计稿第六节与计划「不做」清单：worktree 隔离、写范围硬拦截、任务优先级与标签、多 Team、跨 Team 通信、成员嵌套进成员树（成员自己派的 Task 子代理照常可用但不进任务板）、用户直接在面板上改任务。内置 Task 子代理与现有「子代理目录」没动。

---

## 3. 技术地图

设计与取舍的全量细节在三处，这里只给入口：

- **设计稿**：`docs/设计_AgentTeams替换三角色_2026-12-03.md`——第十三节「实施修订」写明与设计的 15 条出入、用户三条拍板、留下来的通用件、实际规模。
- **实现说明**：`docs/规范/工程实现说明.md` 第 16 节。
- **纪律**：`AGENTS.md`（这次删了一条整句失效的、改了一条的措辞，没有新增条目）。

### 3.1 后端

| 位置 | 内容 |
|---|---|
| `src/harness/team/`（新子包） | `types.py` 数据模型与常量；`graph.py` DAG 校验；`store.py` 任务板落盘（`<数据目录>/team/<负责人会话号>.json`，每负责人一把锁，`app_state.replace_retry` 原子写，坏文件换成 `.bad-<时间戳>`）；`service.py` 八动作（claim / release / edit / set_dependencies / complete / reopen / reassign / delete）与 CAS；`mcp.py` 工具定义、按角色裁剪、结果压缩；`archetypes.py` 四种成员原型的身份说明与禁用工具 |
| `src/harness/team_routes.py`（新） | 蓝图 `harness_team`，前缀 `/api/harness/team`：`/call`（工具调用）、`/poll`（`team_wait` 的短轮询，单次最多 4 秒）、`/overview`（面板数据）、`/mode`（团队开关）。上限常量也在这里：同时在干活的成员 6 个、活着的成员进程 12 个。删会话的级联经 `routes.register_delete_hook` 登记 |
| `src/harness/ask_mcp.py` | 团队工具挂在每个会话现成的 `harness` MCP server 上：`_ask_mcp_cfg_path(..., team_role=)` 给 env 加 `HARNESS_TEAM_ROLE`（`lead` / `member`），按它裁剪 `tools/list`；成员会话 `HARNESS_ASK=0`（不提供 ask_user） |
| `src/harness/bridges.py` | 两段引导词 `team_lead_bridge_text` / `team_member_bridge_text`；`TEAM_NOTE_PREFIX`（`[团队] `，投递给负责人的机器消息前缀）；`_bridge_fp` 多一个 `team_text` 参数——开关团队等于换引导词 |
| `src/harness/session.py` | 成员字段 `team`（默认开）/ `team_locked`（开关不可改，建档时由建会话的域打上；机器人会话用它）/ `team_root` / `team_name` / `team_archetype`；`start()` 按成员 / 负责人 / 开关拼系统提示与 MCP 配置；`_tool_track`（会话级最近工具跟踪，团队面板用）；`_notice_card`（警示卡，原审计卡通用件）；`sweep_launch_files`（worker 起跑时清扫上一代留下的启动文件，替代原 `_audit_settings_cleanup`；仍认旧版的 `_agents.json`）、`_launch_files_cleanup`（只删本进程自己的 `--settings` 文件）；`_is_machine_note` 只认团队前缀 |
| `src/harness/lifecycle.py` | `_get_or_create` 恢复上面几个字段——成员会话被回收后重建时靠 `team_root` 认回负责人 |
| `src/harness/routes.py` | 新路由 `GET / POST /api/harness/subagent_model`；`/sessions` 带成员标记；`/send` 对成员会话返回 400；`/agent_models` 只扫用户自己放进代理定义目录的文件；删了 `/audit_gate`、`/roles` |
| `src/harness/claude_default.py` | `harness_roles` 节只剩 `subagent_model` 一个键：`_subagent_model_read` / `_write` / `_clear_stale_subagent_model` / `sync_active_profile_subagent` / `update_profile_subagent`；`_apply_profile_locked` 切方案时的子代理模型提示 |
| `src/harness/launch_cfg.py` | `global_subagent_model()`；`_subagent_override` → `launch_env` 下发 `CLAUDE_CODE_SUBAGENT_MODEL` |
| `src/harness/transcript.py` | `_notice_log_append` / `_notice_log_read`（文件仍是 `harness_audit_log.jsonl`）；`_AUDIT_MSG_PREFIX`（回放旧会话时跳过审计续发行） |
| `src/harness/skills_repo.py` | `light_model()` 改读全局 settings.json 的轻档（`HARNESS_TIER_SETTINGS` 可重定向，测试隔离用） |
| `src/harness/subagent_readmodel.py`、`subagent_projection.py`、`v4feed.py` | 摘掉角色名归链与审计分支 |
| `src/harness/plugin.py` | `EXPORTS` 去掉 `roles` / `audit_hook`；插件挂两个蓝图（`harness_bp` 与 `team_bp`） |
| `src/main.py` | 删 `--audit-hook` 子模式 |
| `src/lanzi/bot.py` | 机器人会话 `team=False`——不让机器人派成员 |
| `src/sys/update_server.py` | 内置说明书：亮点卡片、第 3 步、提示行换成 Agent Teams 用法 |
| **已删文件** | `src/harness/roles.py`、`src/harness/audit.py`、`src/harness/audit_hook.py` |

### 3.2 前端（`web/js/harness/`，真 ES module，单入口 `main.js`）

| 位置 | 内容 |
|---|---|
| `teampanel.js`（新，865 行） | 标题行成员名条、成员标记条、输入卡的团队开关、右侧分屏的「任务管理」伪 tab（成员树 / 任务板 / 后台任务，只读）。对外只导出 `teamMount` / `teamOpen` / `teamPaint` / `teamToggle`。面板看得见时每 2 秒轮询 `/overview` |
| `main.js` | 成员名条容器 `[data-hg-mtabs]`、成员标记条 `[data-hg-membertag]`、团队开关按钮 `[data-hg-team]`、「子代理模型」按钮 `[data-hg-subagent-cfg]`；布线 |
| `chatctl.js` | 左栏会话列表不列成员；`/roles` 命令与清单项删除 |
| `sessions.js` | `switchTo` 切会话后立刻 `teamPaint(true)` |
| `subpane.js` | 任务管理伪 tab `_SUB_TEAM` 的四个接缝；动态页骨架去掉「三角色」行 |
| `managers.js` | `openSubagentCfg` / `hgSubagentManager`：子代理模型面板（读 `/api/harness/subagent_model`） |
| `panel.js`、`groups.js`、`hgstate.js` | 删三角色行渲染与拉取、角色徽章、`rolesCache` 状态键 |
| `web/style/harness.css` | 团队面板样式（`--hg-team-line` 局部变量）；`.hg-subagent*` 面板样式；删 `.hg-roles*`。**`.h-mmodel` 留着**——它是通用模型徽章样式，三处在用 |

### 3.3 接口

**子代理模型面板** `GET /api/harness/subagent_model?sid=` 或 `?name=`（都不带 = 默认方案）：

| 字段 | 含义 |
|---|---|
| `chosen` | 显式指定的模型（空 = 没指定） |
| `subagent` | 指定值实际解析成的模型（表外回退重档；没指定 = 空串） |
| `fallback` | 留空时会用的：方案快照自带的子代理档位键；空 = 跟随主会话模型 |
| `is_default` | 是不是默认方案——默认方案也有名字，**面板不能按「有没有名字」判** |
| `models` / `default_model` / `name` | 这一家的模型表、默认模型、方案名 |

`POST /api/harness/subagent_model`，body `{subagent_model, name?}`：空串 = 不指定；`name` 是别的方案时只改那一家快照，不带或默认方案时写 config.json 并同步激活方案快照（响应带 `synced` / `sync_err`）。

**团队** `/api/harness/team/overview?sid=`（面板数据）、`/call`、`/poll`（POST）、`/mode`（POST `{sid, on, force?}`；有成员在干活时回 409 要确认）。

### 3.4 测试与守卫

| 文件 | 管什么 |
|---|---|
| `tests/test_team_graph.py` / `_store.py` / `_service.py` | DAG 四条规则、CAS、八动作权限矩阵、落盘与坏文件隔离 |
| `tests/test_team_mcp.py` / `_routes.py` / `_session.py` | 工具定义与裁剪、路由、`team_wait`、拉起成员的参数与上限、级联删除 |
| `tests/js/team-panel.test.mjs` | 面板视图模型（纯函数 + 变异对照）、四个接缝、左栏不列成员、切会话即刷、开关的确认与 force |
| `tests/test_roles_removed.py` | **退役守卫**，两头钉：退役的不回潮（每条规则带变异自检）、保留件的还在（逐个缺一次都要报）。不扫自身 |
| 拆改的既有测试 | `test_session_launch.py`（删 17 条三角色 / 审计用例，新增子代理模型面板接口 6 条）、`test_audit_and_stop.py`（只留停止子代理那组）、`test_bg_hold.py`、`test_doc_watch.py` 等 11 个文件 |
| **已删** | `tests/test_roles_routing.py`、`tests/test_audit_boundary.py` |
| 刷新过的快照 | `route_inventory.json`、`route_probe_baseline.json`、`assembly_roots_baseline.json`、`js/dep-graph.json`、`js/dep-graph-baseline.json`、`js/modules.txt` |

### 3.5 文档

| 文件 | 这次改了什么 |
|---|---|
| `docs/设计_AgentTeams替换三角色_2026-12-03.md` | 文首加实施状态；文末加第十三节「实施修订」 |
| `docs/规范/工程实现说明.md` | 第 8 节两处措辞；新增第 16 节 |
| `docs/待办_多方案并存与小白化_真机验收_2026-12-06.md` | 文首追加本批说明；A7 / D8 / L1 改写；新增 M 组 13 项；第 5 节加第 6~8 条；结果记录表加 M 组行 |
| `docs/README.md` | 整理记录；设计稿状态改为「已实施」；本目录登记本文 |
| `README.md`（帮助手册源） | 第十二章：多方案那条、斜杠命令表、侧栏配置表、新增「团队协作」与「任务管理」说明 |
| `AGENTS.md` | 「AI 配置与多方案」节：删「别的方案的角色定义随进程注入」一条；窗口那条去掉 `--agents` |
| 归位的两份 | `计划_小白化改造_2026-12-05.md` → `设计历史/`；验收手册 → `待办与报告/`（同一天的文档整理，随本批入库；该目录 2026-12-08 已改名 `历史待办与报告/`。验收手册与本文没完成，2026-12-08 按用户令「没完成的搬回来」搬回 docs 顶层） |

---

## 4. 与设计稿的出入（15 条）

全表在设计稿第十三节。最要紧的四条：

1. **设计稿「第七·补 架构降级」被推翻**。降级的前提是「子代理拿不到身份」；实际 `--mcp-config` 按会话生成，成员自己是一个会话，身份在进程级。成员能自己领任务、自己汇报。
2. **团队工具不另起 MCP 进程**，挂在每个会话现成的 `harness` server 上；`team_wait` 是 4 秒一轮的短轮询（后端请求看门狗会转储长请求）。
3. **`harness_roles` 节名保留**，里面只剩 `subagent_model`。改名要迁移 config 与方案快照两处存量数据，不值得。节里的旧键（`light_model` 等）成了死数据，切方案写回时只写 `subagent_model`。
4. **不自动清 `~/.claude/agents/`**。历史上两次误清过用户的真目录。旧版留下的 `designer.md` / `reviewer.md` 只盘点，由用户决定。

---

## 5. 等用户拍板的事

1. **`C:\Users\<你>\.claude\agents\` 下的 `designer.md` 与 `reviewer.md` 删不删**。这两个是三角色旧版 12-06 晚写的，目录里没有别的文件。删掉 = 会话里不再有这两个代理类型；留着 = 终端里的 `claude` 与工具会话里仍能手动派它们，只是工具不再注入、也不再提示 AI 用。**我没删。**
2. **帮助手册头部「当前工具版本 2.4.4」**是存量旧数字（工具早已 v4.1.0）。版本语义文件要用户点头，没动。
3. **内置说明书第 1 步的接入说明**（「在接入引导里填 Base URL + API Token」「左下角 Claude 状态徽章」）在小白化之后可能已过时。不属于这一批，没改。
4. **设计稿要不要现在移入 `docs/设计历史/`**（见 2.3）。

---

## 6. 已知问题、遗留与风险

**这一批带来的**

- **删掉审计后没有机制兜底**：「直改超线自动审计」没有了，靠负责人建审核任务的约定与面板上的未审核计数。这是用户 12-03 的取舍，不是漏了拦截。
- **每个成员是一个 CLI 进程加它的 MCP 子进程**：同时在干活的成员上限 6、活着的成员进程上限 12（超了先回收闲置的，续聊时复活）。
- **退役后的第一次发送**：引导词指纹变了，升级前就在的每个会话，第一条消息发出时会换一次进程。一次性的。对应验收项 M4。
- **成员会话会不会自动压缩是推断**（按「启动方式与普通会话相同」推的），没实测。对应 M12。

**界面上的既有行为（不是这一批引入的，但你会看到）**

- 开「任务管理」面板时浏览器控制台有一条 `ResizeObserver loop completed with undelivered notifications`——开既有的「动态」分屏同样报。
- 分屏宽度在窗口尺寸变化之后不重算。
- 窄态输入卡下，团队开关按钮会被收进 `⋯` 菜单；任务管理面板头部也有开关，是替代入口。

**真机才能验的**：真实拉起成员、MCP 工具全链路、`team_wait`、成员会话在真实壳里的表现、面板观感（悬停 / 拖拽 / 缩放手感 / 窄窗口）。全在验收手册 M 组。

---

## 7. 这一轮踩的坑（对后面有用）

**写代码时**

- **新写的「读取接口 + 面板」两处不一致，单测全绿也看不出来，是浏览器实测抓到的**：默认方案也有名字，前端拿「方案名非空」当「不是默认方案」→ 是不是默认方案要由接口明说；「留空后用什么」与「当前指定的值」是两个数 → 接口分别给。
- **`.h-mmodel` 差点被当成角色徽章专用样式禁掉**：它还有三处当通用「模型徽章」用。把一个名字列进「禁用」之前，先全库看它还有谁在用。
- **我的检索正则带 `\b`，匹配不到 `_role_scope` 这种带下划线前缀的名字**：漏摘一处，被 try/except 吞掉，三条测试才红。找「引用但未定义」的属性要按 AST 找。
- Git Bash 会把命令行参数里 `/roles` 这类片段当路径改写——锚点要写进脚本文件，不经命令行传。
- ZCode 的 Edit 工具：同一个文件的多个 Edit 不能并行发；一批 Edit 之后必做语法检查。

**验证时**

- 路由快照刷新必须分两次：先 `FC_UPDATE_ROUTE_INVENTORY=1` 再 `FC_UPDATE_ROUTE_PROBES=1`，同一次会把新接口写成 `null`。
- ZCode 自带浏览器：全页截图与带 clip 的截图都会出重影；可靠的做法是把视口缩到刚好装下目标、滚到目标、不带参数截图。
- **全量测试对未入库的新文件是盲的**（有的守卫用 `git ls-files` 取清单）。所以本批在新文件 `git add` 之后、提交之前，重跑了 `test_doc_paths` / `test_js_tooling` 这类按入库文件扫描的守卫（125 条通过，见第 8 节）。以后提交带新文件的批次都这样做。

---

## 8. 验证记录

| 时间 | 跑了什么 | 结果 |
|---|---|---|
| 2026-12-07 | 点名的结构守卫（十个）+ 团队模块 + 导入图守卫 | 577 条通过 |
| 2026-12-07 | 退役守卫 `tests/test_roles_removed.py` | 44 条通过（变异 25 + 对照 2 + 保留件 16 + 本体 1） |
| 2026-12-07 | 前端工具链六项（analyze / lint / test / regress / shell / guards） | 全绿；lint 0 错误（76 条警告全是存量）；单测 415 条 |
| 2026-12-07 | 新面板浏览器实测十条 | 通过（默认方案 / 别的方案 / 站在别的方案的会话上打开 / 改选保存 / 改为不指定 / 取消、Esc、点遮罩不发请求 / 读取 404 的报错 / 动态页与 `/help` 清单不再有三角色） |
| 2026-12-08 | 点名的结构守卫批次（22 个文件，含前端工具链的 Python 侧守卫） | 650 条通过 |
| 2026-12-08 | **后端全量** | **3191 条通过，0 失败**（8 分 25 秒，是测试套件在工程内 `.temp` 沙箱里的耗时，不影响工具使用） |
| 2026-12-08 | 会读文档与手册的守卫（8 个文件） | 385 条通过 |
| 2026-12-08 | **提交前**（新文件已 `git add`，守卫能扫到它们）：按入库文件扫描的 8 个守卫文件 | 125 条通过（`test_doc_paths` / `test_roles_removed` / `test_js_tooling` / `test_trim_internal_features` / `test_ui_no_emoji` / `test_no_bare_rename` / `test_vcs_git_ops` / `test_plugin_contract`） |

**全量测试对未入库的新文件是盲的**（有的守卫用 `git ls-files` 取清单），所以最后一行那 8 个文件是在新文件进暂存区之后重跑的，不是拿全量的结果充数。

---

## 9. 文件清单（本批提交的全部内容）

**新增 18 个**

```
src/harness/team/__init__.py        src/harness/team/types.py
src/harness/team/graph.py           src/harness/team/store.py
src/harness/team/service.py         src/harness/team/mcp.py
src/harness/team/archetypes.py      src/harness/team_routes.py
web/js/harness/teampanel.js
tests/test_team_graph.py            tests/test_team_store.py
tests/test_team_service.py          tests/test_team_mcp.py
tests/test_team_routes.py           tests/test_team_session.py
tests/test_roles_removed.py         tests/js/team-panel.test.mjs
docs/历史待办与报告/交接_AgentTeams替换三角色_2026-12-08.md   ← 本文
```

**删除 5 个**

```
src/harness/roles.py                src/harness/audit.py
src/harness/audit_hook.py
tests/test_roles_routing.py         tests/test_audit_boundary.py
```

**改动的后端源码 22 个**

```
src/app_state.py                    src/main.py
src/server.py                       src/worker_app.py
src/sys/update_server.py            src/lanzi/bot.py
src/harness/ai_providers.py         src/harness/ask_mcp.py
src/harness/askmcp.py               src/harness/bridges.py
src/harness/claude_default.py       src/harness/launch_cfg.py
src/harness/lifecycle.py            src/harness/model_table.py
src/harness/plugin.py               src/harness/routes.py
src/harness/session.py              src/harness/skills_repo.py
src/harness/subagent_projection.py  src/harness/subagent_readmodel.py
src/harness/transcript.py           src/harness/v4feed.py
```

**改动的前端 10 个**

```
web/js/harness/main.js              web/js/harness/chatctl.js
web/js/harness/sessions.js          web/js/harness/subpane.js
web/js/harness/managers.js          web/js/harness/panel.js
web/js/harness/groups.js            web/js/harness/hgstate.js
web/js/harness/shell.js             web/style/harness.css
```

**改动的测试与快照 19 个**

```
tests/test_ai_providers.py          tests/test_audit_and_stop.py
tests/test_base_url_shown.py        tests/test_bg_hold.py
tests/test_doc_watch.py             tests/test_fc_test_isolation.py
tests/test_js_tooling.py            tests/test_launch_cfg.py
tests/test_plugin_contract.py       tests/test_projection.py
tests/test_scheme_capacity.py       tests/test_session_launch.py
tests/test_subagent_chain_state.py
tests/assembly_roots_baseline.json  tests/route_inventory.json
tests/route_probe_baseline.json     tests/js/dep-graph.json
tests/js/dep-graph-baseline.json    tests/js/modules.txt
```

**文档 8 项**：`AGENTS.md`、`README.md`、`docs/README.md`、设计稿、《工程实现说明》、验收手册，以及两份归位（`git mv`）。

---

## 10. 回退办法

本批是一个提交（`a734`）。阶段 1 到 3 是纯新增（team 子包、`teampanel.js` 等），阶段 4 是删除。

- **整批回退**：由用户决定 `git revert`，AI 不自己做。
- **只退「删三角色」那一步**（真机验收不通过时）：阶段 4 之前的文件备份在 `D:\AI_PROJECT\test\frontend-console_stage4_backup_20261207\`，可按第 9 节的文件清单对照恢复；但恢复后要重跑十个结构守卫与路由快照（删 `/subagent_model`、加回 `/roles` 与 `/audit_gate`）。

---

## 11. 用户原话索引（纪律的来历）

| 日期 | 原话 | 落在哪 |
|---|---|---|
| 2026-12-03 | 「三角色不要，完全升级成 Agent Teams，这是更高级的用法」；审计机制「不要了，全删」；先出设计不写代码 | 设计稿文首；`bridges.py` 团队约定段注释 |
| 2026-12-07 | 拍板：成员 = 独立会话；designer / reviewer 留作成员原型；团队工具做会话级开关、默认开 | 设计稿 13.2；`session.py`（`team` 默认 True） |
| 2026-12-07 | 批准五阶段实施计划（全部留工作区，不提交、不打包） | 设计稿第十三节 |
| 2026-12-08 | 「全部改完后，写好交接文档（要求全面），然后立即提交推送。后续工作明天再处理。」 | 本文；提交 `a734` |
