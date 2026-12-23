# 全审 · C 路（前沿遗留对账）：前四轮未修条目在提交时点（HEAD `a7e2b924`）的现状核对

- **git 版本**：`a7e2b9242fa11e6c641226d3bd495ae92f9b7834`（v4.1.0-a801，分支 `zcode-base`）。对账区间 `92a83700..a7e2b924`（a796 设计文档 → a797 fork 入库 → a798 基础层 → a799 会话层 → a800 接线层 → a801 数据根）。
- **审计日期**：2026-12-23
- **行号基准**：**提交时点**，一律 `git show a7e2b924:<path>`（session.py 在 a799/a800/a801 三提交同一份 `efe71c4d8e7d` / 3592 行）。关键文件提交时点指纹（sha256 前 12 位 / 行数，与第 3 / 4 轮报告所记逐一比对一致）：`data_routes.py` 937440014ef9 / 831、`session.py` efe71c4d8e7d / 3592、`zcode_launch_cfg.py` eb58e99223c4 / 1117、`skills_repo.py` 8738fb4e9fa2 / 1826、`zcode_translate.py` efbaf4cc88d0 / 811、`bridges.py` 5d555a8fbc72 / 240、`askmcp.py` 0d1b2fb307fb / 193、`ai_browser.py` ea1d01b122e8 / 1994、`claude_conn.py` 9ea5bd56ecfe / 178、`routes.py` 588e01d1b548 / 2843、`chatctl.js` d51498cdaac4 / 786、`data_hygiene.py` e0adbe81c94d / 559。
  工作区有 I4 在途改动（`data_routes.py` +360/−142 未提交，其中含工具目录嵌套判定的修复），**不在对账对象内**，只在判定「修复未进提交范围」时引用。
- **审计方法**：白盒读码。只读手段：Read / `git show|grep|diff|log` / `ls` / `wc`；对 fork 源码（`requireSession` / `subscribeSession` / 原生提问参数表 / skills.ts 配置快照 / `session-lineage-invalid` 抛点）抽验了第 3、4 轮引用的关键行。每条遗留都打开提交时点的文件核到行，未照抄旧报告行号。**未运行任何 pytest、未起任何进程、未联网、未 `git add`、未改任何源码；只写本报告一个文件。**

## 结论

**本轮无新发现（对账轮）。遗留条目在提交时点全部未修：P0 = 1，P1 = 1，P2 = 5，P3 = 15（均为前四轮已判、提交范围内仍未修的条目）。FAIL——提交范围内带着一条未修的 P0。**

- **两条 P0 / P1 的现状与第 4 轮判定一致，修复确实在工作区、未进提交**：
  - P0-1（迁移排除 `zcode` 只认顶层名字）：提交时点 `data_routes.py` 的三处嵌套判定（`:311`、`:454`、`:678-679`）全只比新旧两个数据目录，`TOOL_DATA_DIR` 全文件只在 `:405` / `:416` / `:820` 三处出现且都在复制之后；`_MIGRATE_STAY`（`:52`）与清单比对（`:82`）只挡顶层名字。工作区 diff 里已有 `_paths_nested(target, _st.TOOL_DATA_DIR)` 一族修复（+360/−142 未提交），核对确认提交范围内应当仍然成立。
  - P1-1（回退后用旧号订阅 / 绑定）：提交时点 `session.py:656` 取进函数时的 `sid`、`:672` 调回退、`:674` `session/subscribe` 与 `:676` `self._ztr.bind(sid)` 都用这个局部变量；回退内部 `:686` / `:692` 换的是 `self.session_id`，局部 `sid` 不变。fork `subscribeSession` 第一行 `requireSession`（server-operations.ts:2270）对没就绪 / 未登记的会话号抛 `-32004`。工作区已改成 `self.session_id`（session.py:759，未提交）。
- 第 4 轮对账表判「未修」的其余 15 条逐条核到行，**全部确认仍在**，无一已修、无一判错。
- 独立复核第 4 轮判「已修」的 6 处关键条目（见「已核查无问题表」），全部属实，无判错。
- 对前轮判定只有两处行号微调（不改变结论），见「对前轮判定的更正」。

## 逐条对账表（条目 / 原等级 / 提交时点现状 / 现行位置）

| # | 条目（来源） | 原等级 | 现状 | 提交时点位置与现状描述 |
|---|---|---|---|---|
| 1 | 迁移排除 zcode 只认顶层名字；旧数据目录是工具目录本身 / 上级时 `data\zcode` 被拷走又被 rmtree（第 4 轮 P0-1） | P0 | **仍在（未修）** | `src/res/data_routes.py:52`（`_MIGRATE_STAY=("zcode",)` 只挡顶层名）、`:71`/`:82`（`_migrate_subdirs` 合并排除后按顶层名过滤）、`:311` 与 `:454`（预检 / 迁移的嵌套判定只比 `DATA_DIR`/`src_data_dir` 与 target）、`:678-682`（rmtree 前终检同样只比新旧数据目录）、`:405`/`:427`（第①支 `not _same_dir(old, TOOL_DATA_DIR)` → `rmtree(old, ignore_errors=True)`）、`:820-826`（硬闸在删完之后才查工具目录里有没有 config.json）。全文件 `TOOL_DATA_DIR` 仅 `:405`/`:416`/`:820` 三处。测试 `tests/test_data_dir_migrate_guard.py` 提交时点 14 条用例里没有「旧目录 = 工具目录本身 / 上级」现场（`:336`/`:356`/`:379` 是另三种） |
| 2 | 回退建会话后用旧会话号订阅 / 绑定，真基座必拒，整次启动失败（第 4 轮 P1-1） | P1 | **仍在（未修）** | `src/harness/session.py:656`（`sid = self.session_id` 进函数时的值）、`:671-672`（续被拒 → `_zcode_resume_fallback`，其内部 `:686`/`:692` 换 `self.session_id`）、`:674`（`session/subscribe` 带局部旧 `sid`）、`:676`（`self._ztr.bind(sid)` 同）。连带：`:1495-1498`（`-32004` → `_zcode_reopen` → `continue`）、`:1504-1513`（reopen 吞掉重试的异常）、`:1490`（第二次循环 send 用新 `self.session_id`——发出去了但没订阅过，收不到事件）。fork `server-operations.ts:2270`（subscribeSession→requireSession）、`server-types.ts:348-366`（-32004 两形态）。用例 `tests/test_zcode_translate.py:1209-1232` 只断言方法顺序与新号 / 血统链，没有一条断言 subscribe 的会话号（`:1222` `c.order()` 只看顺序）——假绿复核属实 |
| 3 | 只给工具调用的一步（model_complete 无文本块）不出定稿帧、用量进不了 ctx_used_live（第 1 轮核心 P3-4 第 3 条） | P3 | **仍在** | `src/harness/zcode_translate.py:251-279`（`complete`：`:262-273` 遍历只落 reasoning/text、`:274` content 空不补、`:276` `if out` 才 `on_text`）；usage 只在 `_text_frame`（`:532-538`）随文本帧带出，`_tools_frame`（`:540-543`）不带 usage；`last_usage`（`:610`）没有第三条出口。行号与第 1 轮所记一致（797→811 行的改动不在这一段） |
| 4 | `_remove_tree_retry` 的 onexc 对只读文件不清只读位，每个条目空等满 8 秒（第 2 轮 P3-4） | P3 | **仍在** | `src/harness/zcode_launch_cfg.py:916`（`onexc=lambda fn,p,exc: failed.append(p)`，不分 PermissionError、不清只读位）、`:928-940`（退避重试对只读文件每遍同样失败）、`:991-1000`（`_remove_session_data` 每个存在的条目各调一次 `_remove_tree_retry(p, budget)`，各拿满一份预算）、`:1043`/`:1054`（两处各给 `_st.REPLACE_WAIT`）。第 2 轮引的行号（908/920-932/989-992）是当时工作区 1109 行版本，提交时点 1117 行版本整体漂移 +8，内容一致 |
| 5 | 「删会话与技能同步同锁」只在 worker 进程内成立（第 3 轮 P2-1） | P2 | **仍在** | `src/harness/skills_repo.py:1007`（`_ZCODE_CFG_LOCK = threading.Lock()`）、`:1012`（`_ZCODE_RETIRED_HOMES = set()`）——模块级、进程内；`:1148-1152`（同步拿锁、查登记）。进程归属：`plugin.py:76`（harness 插件 `process="worker"`，挂 harness_bp）、`:86`+`:95`（skills_bp 挂在 `process="main"` 的 harness-browser 插件）；`server.py:1192-1201` 转发清单只有 harness/lanzi/proxy/usage/claude/profiles，`/api/skills/*` 不转；`skills_repo.py:991` disable 末尾的全量同步跑主进程；`retire_zcode_home` 的调用方只在 `zcode_launch_cfg.py`（worker 侧） |
| 6 | 技能禁用 / 启用对运行中的会话不生效（基座按建会话时的配置快照判）（第 3 轮 P2-2） | P2 | **仍在** | `skills_repo.py:1192-1200`（`sync_zcode_session_homes` 及其说明）；fork `packages/bootstrap/src/skills.ts:94-101`（`createConfigWithPluginMigrations` 取配置一次）、`:128-137`（`extraRoots` / `disabledPaths` 都取自这份快照、只在创建 skillPort 时算）。区间内 fork 该文件无改动 |
| 7 | 桥指纹 `_bridge_fp` 并段漏三段（TOKEN_RULES、AI 浏览器段、成员版确认段）（第 3 轮 P3-2） | P3 | **仍在** | `src/harness/bridges.py:239-240`（只并 `LANGUAGE_RULES, ask_bridge_text(), confirm_bridge_text(), team_text` 四项）；`session.py:514-527`（`_zcode_prompt_text` 实际写 `TOKEN_RULES`（`:521`）、`ai_browser_bridge_text()`（`:524`）、`_member_confirm_text()`（`:526`）） |
| 8 | 提问段 docstring / 测试名把「header ≤12 字符」「不带 other」说成基座硬约束（第 3 轮 P3-3） | P3 | **仍在** | `bridges.py:14-15`（「入参那几条是基座的硬约束（选项说明必填、标签限长、不许自带「其他」），写错了调用会被拒」）；`tests/test_zcode_mcp.py:474-480`（测试名 `..._rejects_a_call_for_breaking` + docstring 同病）；fork schema `header` 只有 nonEmptyString、只拒英文 other（第 3 轮已核到行，本轮抽验参数表 `zcodeUserInputRequestParamsSchema` 与 `zcodeUserInputQuestionSchema` 无 `.max(12)`） |
| 9 | 提问卡标题一律「模型需要你拍板」（原生提问参数表无 title）（第 3 轮 P3-4） | P3 | **仍在** | `session.py:906`（`self.ask_open(req_id, params.get("title") or "模型需要你拍板", questions)`）；fork `zcodeUserInputRequestParamsSchema`（`vendor/zcode/packages/shared/src/zcode-protocol/index.ts:2907-2921`）`.strict()`、键里没有 `title` |
| 10 | `/mcp` 会话不在内存时清单说明与卡片标题不一致（第 3 轮 P3-5） | P3 | **仍在** | `askmcp.py:171-184`（`:178` docstring 说「没给会话号，或会话不在」两种情形，`:182-183` 正文只写「未指定会话」）；`routes.py:2196-2202`（`session_known=s is not None`，但 sid 原样给前端）；`chatctl.js:375`（标题按 `msid` 非空选「当前会话挂载的」） |
| 11 | `ai_browser._reload` 不作废上一份快照引用号（第 3 轮 P3-6） | P3 | **仍在** | `ai_browser.py:1654-1665`（`_reload` 无 `_refs.reset()`）；对照 `:634`（`_navigate` 换页后 `_refs.reset()`） |
| 12 | 三处过期注释（第 3 轮 P3-7） | P3 | **三条都在** | `claude_default.py:543-544`（「启动会话时 claude_conn._trust_workspace 已做同样的事」——`_trust_workspace` 提交时点产品零调用方：grep 只有定义 `claude_conn.py:148` 与其内部 `:158-160`）；`claude_conn.py:7-9`（「在用」清单没列 `skills_routes.py:244,246` 对 `_resolve_claude_exe` 的真实调用）；`chatctl.js:195`（`/exit` 仍写「退出 claude 进程」，同表 `:194` 的 `/mcp` 已改成现行说法） |
| 13 | 保活状态下唤醒回合提问、静默 120 秒后合成收口把提问撤掉（第 4 轮 P2-1） | P2 | **仍在** | `session.py:2115`（`_BG_IDLE_RELEASE = 120`）、`:2253-2258`（监视线程：`_held and not _bg_tasks` 且 `now - last_active > 120` → `_bg_hold_release("bg_idle")`）、`:2271-2272`（`ask_withdraw(_ZCODE_ASK, why="closed")`）；活跃判据白名单 `:68-79` + `:773-774`（只认 `session/event` 与带 reason 的 `state.updated`——等用户回答期间无白名单帧，`last_active` 不刷）；`:839-850`（唤醒回合并进大回合，`:846-847`）。触发链与第 4 轮一致 |
| 14 | `data_routes.py` 两处说明仍写「旧目录完整保留不删」（第 4 轮 P3-1） | P3 | **仍在** | `:34`（模块头：「旧目录完整保留不删（用户自查后手动删）」）、`:352`（路由 docstring 第 4 条「旧目录完整保留，由用户确认后手动删」）；实现相反：`:423-428`（「用户口径：不要旧目录备份，迁移完自动删」）、`:830`（返回体 `"note": "旧目录已删除"`）。工作区已改、未提交 |
| 15 | 存储占用口径：ZCode 的家算进 DATA_DIR 深扫、迁走后哪栏都不算（第 4 轮 P3-2） | P3 | **仍在** | `data_routes.py:194-203`（`dir_total` 调 `data_dir_total()` 全量深扫）、`:253`（usage 两栏说明「工具数据空间（固定 HOME_DIR）」）；`data_hygiene.py:222-246`（按 `st.DATA_DIR` 深扫、不排除 `zcode`）、`:322`（user 栏 = `st.DATA_DIR`）。默认 DATA_DIR == TOOL_DATA_DIR 时 `data\zcode` 被算进用户数据空间；迁走后 TOOL_DATA_DIR 不在任何一栏 |
| 16 | `_resume_means_gone` 说明把「血统非法」当「库里没有」（第 4 轮 P3-3） | P3 | **仍在** | `session.py:91-100`（docstring「这种会话在库里从来就没有过……没有上下文可丢」）；fork `server-operations.ts:1865-1878`（归属工作目录对不上也抛同一句 `project.session-lineage-invalid`）、`:1749` 注释。行为上到不了：`self.cwd` 提交时点只在 `:202` 赋值一次（第 4 轮写 `:203`，差 1 行） |
| 17a | `zcode_left` 前端不接、无启动补扫（接线 P2-2 后半） | P2 | **仍在** | `git grep zcode_left a7e2b924 -- web/ electron/ skills/` 0 命中；`zcode_launch_cfg.py` / `session.py` 无待清清单、无启动补扫（grep「待清 / 补扫」0 命中）。后端能做的（重试 + 返回 `zcode_left`，`routes.py:1945-1946`）已做，用户仍看不到提示 |
| 17b | 附属会话（工作流子会话、侧边问答）的数据不随删（接线 P2-4 的遗留半条） | P2 | **仍在（限定范围未变）** | `zcode_launch_cfg.py:976-1004`（`_owned_session_ids` 只从磁盘认基座会话号 + 血统链 + `agents\<基座会话号>\` 下铸的子代理子会话号）；侧边问答等附属会话的父子关系只在 ZCode 会话库里，不在扫的范围内 |
| 17c | 五处说明停在旧挂法、`_ask_mcp_cfg_path` 产品零调用点（接线 P3-1） | P3 | **仍在**（askmcp 模块说明已重写、其余四处原样） | `consts.py:28`（「CLI 在 -p 下没有 AskUserQuestion/ExitPlanMode，所以 ask_user 走自建 MCP」——与 a800 起的原生主入口相反）、`team_routes.py:9-10`（「它写在会话的 MCP 配置文件里（askmcp._ask_mcp_cfg_path…）」）、`proc_tree.py:4-6`（「由工程按会话写 --mcp-config」「CLI 拉起来的全局单例」）、`main.py:246`（「会话的 --mcp-config 会改指 `exe --mcp-ask`」）、`main.py:606`（「harness 的 --mcp-config 指过来」）；`askmcp.py:2-9` 已重写成「两种挂法」并列（第 3 轮已注明，复核属实），但 `:7` 所述的 `--mcp-config` 挂法本身已无调用方——`_ask_mcp_cfg_path` 在 `src/` 下只剩注释引用（`:22`/`:156`），真调用只有 `tests/test_harness_ask_mcp.py:102` |
| 17d | `.ssh` 链接优先没标「用户拍板」（接线 P3-2） | P3 | **仍在** | `zcode_launch_cfg.py:675-682`（一节说明）与 `:755-769`（`_entry_ssh_dir` docstring）都没有拍板标注 |
| 17e | `.ssh` 入口三个小边界（接线 P3-5） | P3 | **三条都在** | ① `:764-765`（普通目录直接刷新分支，不再尝试建链接——一次瞬时失败后私钥复制件留到会话删除）；② `:763` `_drop_link(dst)` 后无复查，`:766-769` 复制可顺仍存在的链接写进用户真实目录；③ `:864-875`（`_drop_links` 递归实现，`:875` 自调——超深树 RecursionError，调用方兜住成「目录不删只告警」） |
| 17f | 隐藏清单算在内置技能同步之前（接线 P3-6） | P3 | **仍在** | `session.py:559`（`prepare_session`，内含技能配置同步）早于 `:604`（`_doc_env`） |

## 发现明细（新发现）

本轮是对账轮，按任务范围顺的是遗留条目涉及的文件与函数。**没有发现区间内的新问题。** 顺带核过而没有立为新条目的两处观察：

1. `_zcode_resume_fallback`（session.py:678-695）本身逐行读没有问题（旧号记血统链、`self.session_id` 换新号、告警与 sysnote 都对）；缺陷只在调用方 `_zcode_open` 的 `:674`/`:676` 拿局部旧号——即 P1-1，不另立条目。
2. `data_routes.py` 第②支（旧数据目录就是工具目录\data，`:429-438`）的逐项删保留名单（`config.json*`、`data_backup`、`_MIGRATE_STAY`）在该现场是对的；P0-1 的波及面只在「旧目录 ≠ 工具目录\data」的第①支（`:405-428`），与第 4 轮 P0-1 的描述一致，不扩大。

## 对前轮判定的更正

1. **无实质更正**：第 4 轮对账表判「未修」的 15 条与判「已修」的关键条目，逐条重读提交时点代码后全部维持原判。
2. 两处行号微调（不影响结论）：第 4 轮 P3-3 引 `session.py:203` 为 `self.cwd` 赋值点，提交时点实际是 `:202`；第 2 轮 P3-4 的行号（908 / 920-932 / 989-992）按当时工作区 1109 行版本所记，提交时点 1117 行版本对应 `:916` / `:928-940` / `:991-1000`（漂移 +8，内容一致）。
3. 抽验确认第 3 轮对账表「P3-1 askmcp.py 一处已重写」属实：提交时点 `askmcp.py:2-9` 已是「两种挂法」并列的写法，其余四处说明原样。

## 已核查无问题（第 4 轮判「已修」条目的独立复核，全部属实）

| 条目 | 依据（提交时点行号） |
|---|---|
| 第 2 轮 P2-1 `revive_if_dead` 吞错 → 已修 | `session.py:1095-1132`：`revive_error`（`:1121`）、`log.warning`（`:1122-1123`）、不带 fresh 往会话流说一次（`tell` 锁内定 `:1124-1126`、`emit` 锁外 `:1130-1131`） |
| 第 2 轮 P3-1 `_pending_origin` 成功路径不清 → 已修 | `session.py:1421` |
| 第 2 轮 P3-2 `zcode_conn` 模块说明过期 → 已修 | `zcode_conn.py:17-21`（已写「不被忽略、可以随提交走」） |
| 第 2 轮 P3-3 `_stop_async` 注释说窄 → 已修 | `session.py:1557-1571`（「唤醒回合正在跑的那一拍也不等」已写进 docstring 与注释） |
| 第 2 轮 P2-2 / 第 3 轮复核「真收口撤卡」→ 部分修 | `session.py:2640`（`_dispatch_frame` 收口支）与 `:2272`（`_bg_hold_release`）两处都在；后者带 P2-1 的误撤问题，与第 4 轮「部分修 → 改成别的问题」判定一致 |
| 第 3 轮 P3-1 `_zcode_private_homes` 拼第二份布局 → 已修 | `skills_repo.py:1185-1189`（函数内导入 `zcode_launch_cfg`、走 `tool_root()`，随 a801 入库；指纹 8738fb4e9fa2 与第 4 轮所记一致） |

## 未覆盖范围

- 本轮只核对账清单 17 组条目涉及的文件与函数段，**未通读任何文件的其余部分**；区间 7413 个文件的主体是 `vendor/zcode` fork 源码入库（a797，前轮已审），本轮只抽验了与遗留条目相关的 fork 行（`requireSession`、`subscribeSession`、提问参数表、skills.ts 快照段、`session-lineage-invalid` 抛点），未重审 fork。
- 未复核 `tests/test_data_dir_migrate_guard.py` 与 `tests/test_zcode_translate.py` 的全部用例（只抽了与 P0-1 / P1-1 相关的用例名与断言段）。
- 第 1~3 轮「需用户裁定」与「存疑」各条（档位只剩开关、窗口上限、附件、重试代理、`.ssh` 形态、S-1~S-3 等）本轮不复核，沿用。
- 没有运行 pytest、没有起进程、没有对 P2 级推演条目（#5、#6、#13、#17a）做实跑验证——维持前轮的推演等级。

## 残余风险 / 需用户裁定

- **全部沿用前轮**，本轮只加一句状态：提交范围内 P0-1 / P1-1 仍未修（修复在工作区未提交），随 I4 提交时按工作流应带修复确认与对应测试断言（P1-1 的 subscribe 会话号断言、替身登记表——第 4 轮修法第 2 条）。
- P2-1（#13）的等级仍是「需用户裁定」项（第 4 轮记 P2，按「用户看得见」可到 P1），本轮按原判沿用。

## 好活点名

- 第 4 轮对账表的行号在提交时点**抽查零漂移**（P0-1、P1-1 引的十几处行号逐一与 `git show` 对上），含 P1-1 连带的 `:1490` / `:1495-1498` / `:1504-1513` 三段——引用粒度细到可直接复核。
- 第 2 轮修复的 `revive_if_dead`「说不说在锁里定、帧在锁外发」（`:1126`/`:1130-1131`）与 `_stop_async` 注释补写的「那一拍不是空操作」（`:1568-1569`）是修复质量的实证，本轮独立复核通过。

## 自验基线

| 项 | 结果 |
|---|---|
| pytest | **未运行**（任务纪律：不跑测试、不起进程） |
| 基座进程 / 联网 | 未起、未连 |
| 指纹核对 | 对账涉及的全部 18 个文件 `git show a7e2b924` + sha256 前 12 位 + 行数，与第 3 / 4 轮所记逐一比对一致 |
| 行号核对 | 17 组条目全部 `git show` 读到行；P0-1 / P1-1 的 fork 侧证据（requireSession / 参数表 / skills.ts）抽验到行 |
| 写盘 | 只有本报告一个文件（任务指定路径）；未改任何源码 / 测试 / 文档，未 `git add` / `commit` / `stash` / `checkout` |
| C 盘 | 全程只读，无临时文件落 C 盘 |
| 并行改动 | 工作区 `data_routes.py`（+360/−142）等 I4 在途改动只用于确认「修复未进提交」，未纳入判级 |
