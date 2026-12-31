# 验收后修复 · 简单审计（极小改动档）

- **git 版本**：`eee96a6f`（v4.2.0-a019）之后的工作区，未提交；只审「验收后的修复」七处，两批功能的其余 diff 不在范围内
- **审计日期**：2026-12-31
- **行号基准**：工作区当前文件（相对 `eee96a6f`）；区间性质的地方并列基准提交行号
- **审计方法**：读码 + 定点测试 + `.temp` 沙箱副本上的变异自检；只审不改
- **判级口径**：`docs/规范/审计规范.md`——分级只看产品源码，测试侧记 T、文档侧记 D，不计 P0 / P1

## 一、审了什么

**产品源码（3 个文件）**

| 处 | 文件:行 | 改动 |
|---|---|---|
| A（S-2） | `src/harness/session.py`（基准 `:2672-2674` 的 `bg_in_flight()` 整段删除；现文件 `:2854` 的 `bg_in_flight_clear` 保留） | 删无调用方的方法 |
| B（S-1） | `web/js/harness/panel.js:254-284`（条件在 `:270`） | 本地收尾不再落定后台条目 |
| C（S-3） | `web/js/harness/panel.js:69-83`（`:72`） | 忙时占位后半句随 `_HG.steerMode` 变 |
| D（N-2 + S-3） | `web/js/harness/sessions.js:5,14,327-336,338-343` | `stopWork` 成功后 2 秒 / 6 秒补拉；`setSteerMode` 末尾重算占位 |

**测试（10 个文件 + 两份快照）**：`tests/test_bg_hold.py`、`test_session_launch.py`、`test_zcode_translate.py`（S-2 的 21 处改读）、
`tests/helpers/fake_zcode.py`（S-5）、`tests/test_ai_browser.py`（S-8）、`tests/test_vcs_git_ops.py` 与
`tests/function_length_baseline.json`（S-7）、`tests/test_bg_shells_route.py`（S-7）、`tests/js/flow-live.test.mjs`、
`flow-steer.test.mjs`、`page-shell.test.mjs`、`tests/js/dep-graph.json` 与 `dep-graph-baseline.json`。

**为核调用链读过的**：`web/js/harness/registry.js`（全文件）、`chatctl.js:694-729`、`v4main.js:36-150`、
`flow/convhost.js:95-185`、`flow/agentfile.js`（函数清单）、`base.js:262-310`、`hgstate.js`、`core/store.js`、
`core/guard.js`、`core/timers.js`、`capsule/model.js:18-31`、`taskpanel.js:159-176`；
`src/harness/session.py:1022-1057,1398-1465,1531-1541,3080-3136`、`subagent_projection.py:563-615`、
`subagent_readmodel.py:215-278`、`v4hub.py:793-806`、`v4feed.py:998-1011`、`routes.py:1200-1234`、`lifecycle.py:68-71`；
`tests/conftest.py:25-60,200-262`、`tests/test_zcode_session.py:750-785`、`tests/js/helpers/load-web.mjs`、
`tools/web-build/esbuild.mjs`。基准文档四份（审计规范、交接第 23 节末尾、遗留第八节、实现说明第 24 章三条）。

## 二、发现

### P2-1【推演】进程退出时只有后台子代理在飞，面板上它们会一直画成运行中——修复前这条路会当场落定

- **位置**：`web/js/harness/panel.js:270`（条件）、`:283`（`if (swept) _hgRegSyncSoon(_HG.sid)`）；
  调用点 `web/js/harness/v4main.js:144-148`（`turnAbort`）
- **证据**（触发条件链，逐步有代码依据）：
  1. 基座进程没了（崩溃、`/exit`、被外部结束）：`session.py:3101-3110` 清登记表、`:3128` 发 `exit` 事件；
     `v4hub.py:793-806` 只给**子投影**结稿，主流里的子代理行不动
  2. `exit` 一律成标记行（`v4feed.py:1006-1010`）→ `convhost.js:160-165` 调 `turnAbort` → `_hgAgentsSweep(true)`
  3. 此刻只有后台条目没落定：`panel.js:270` 一条都不收，`swept` 为假，`:283` 不发同步。
     **这一步由现行用例自己断言**：`tests/js/flow-live.test.mjs:384-385`「只有后台在跑：什么都不做，也不触发同步」（`soon: 0`）
  4. `_hgRegSync` 的全部触发点里，这一路一个都不沾：快照（`convhost.js:114`，要切会话 / 重连）、sweep（`panel.js:283`）、
     `stopWork`（`sessions.js:332-333`，要有人点停止）、`_subResolveOpen`（`panel.js:130`，要有人点开它）、
     任务面板 `taskPull`（`taskpanel.js:168`，要面板开着）
  5. 用户接着发消息：进程被拉起、新回合正常收口——`result` / `turn_complete` 都不调 sweep，照旧没人问
- **修复前**：条件是 `!(a.bg && !markErr && !forceBg)`，`markErr=true` 时后台也被收 → 当场落定，`swept` 为真 → 2 秒后权威态纠正
- **后果**：后台子代理在飞时 `/exit`（或基座崩溃）之后，胶囊仍写「子代理后台执行中」、那一行与窗格 tab 继续转、
  任务面板列为运行中、输入框占位仍是「子代理后台执行中——现在输入将开启新回合」，一直挂到用户切一次会话、
  开一次任务面板、或点那一行的停止键（走「它已经停了」收场）为止。这正是本批要治的「意外中断的判成正在运行」，
  只是入口换成了进程退出。
- **为什么只是 P2**：要「进程退出 + 当时恰有后台在飞」，且用户做一次会触发同步的操作就自愈；主停止那条路不收后台是对的
- **修法**：`v4main.js:144` 的 `turnAbort` 在 `row.mkind === 'exit'` 时不论 sweep 收没收到都补一次
  `_hgRegSync(_HG.sid)`（它已经 import 了 `_hgRegSync`）；或 `_hgAgentsSweep` 在「还有后台条目在跑」时也发
  `_hgRegSyncSoon`（主停止那条路多发一次拉取无害）。`panel.js:266-269` 与实现说明第 24 章 `:1563-1566`
  的「进程没了也等基座的终态与投影落定」要补一句「由谁去问」。要不要并入本批，需用户裁定。

### P2-2【已证实（机制）/ 推演（触发）】补拉的定时器对旧会话号照发同步，会作废新会话在途的那一次、且没有重试

- **位置**：`web/js/harness/sessions.js:333`（`timeout(() => _hgRegSync(sid), ms, _sessSignal)`，回调不看 `_HG.sid`）；
  `web/js/harness/registry.js:184`（先 `claim()`）、`:188`（后才比会话号）、`web/js/core/guard.js:36,41`（后来者取号即让前者过期）
- **证据**：沙箱里用真 `core/guard.js` + 从真 `registry.js` 切出的 `_regFetchAgents` 实跑——B 的同步在途时对 A 调一次，
  B 的结果为 `null`（丢弃）；对照不调 A，B 有数据。
- **触发条件链**：在 A 点停止成功 → 6 秒内切到 B → B 的快照到达触发 `_hgRegSync(B)`（`convhost.js:114`）→
  它的 `/agents` 应答还没回来，2 秒 / 6 秒那一拍到点 → B 的结果被丢弃；`_hgRegSync` 失败不重试（`registry.js:195-196`）。
  两拍间隔 4 秒、一次冷查询通常几百毫秒，窗口窄但真实存在
- **后果**：B 的 `_HG.agents` / `_HG.stopHandles` 没被注册表重建（切会话时已置空，`sessions.js:75-76`）→
  任务面板「子智能体」栏空、B 里在跑的后台子代理**没有停止键**，直到下一次触发（再切会话 / 开任务面板 / 有前台被收的回合收尾）。
  修复前只有「POST 应答前切走」那几十毫秒的同类窗口（上一批就有），本批把它放宽到 6 秒、两次机会
- **修法**：回调里先看会话：`timeout(() => { if (_HG.sid === sid) _hgRegSync(sid); }, ms, _sessSignal)`；紧跟的那一次
  （`sessions.js:332`）同理。**不要**在 `_hgRegSync` 开头加 `_HG.sid === sid` 的早退——冷连接那一拍 `_HG.sid` 还没换过去
  （`convhost.js:113` 的注释专门警告过）。

### P3-1【已证实】`forceBg` 是没有调用点的参数

- **位置**：`web/js/harness/panel.js:254,270`；两个调用点 `chatctl.js:712`、`v4main.js:146` 都只传 `true`
- **后果**：无行为影响；注释如实写了「现有调用点都不传」（`panel.js:268-269`）
- **修法**：删或留需用户裁定；留着至少有用例钉着（`flow-live.test.mjs:381-383`）。不建议为了用上它而接线——
  P2-1 要的是一次同步，不是强收

### P3-2【已证实】占位「继续输入将插进当前回合」在带附件 / 斜杠命令时不准

- **位置**：`web/js/harness/panel.js:72`；发送判据 `chatctl.js:681`（那两种照旧排队）
- **后果**：插话模式下贴了图再按回车，实际是排队；占位说不准。空输入时的提示，可接受
- **修法**：用例注释里承认了这一点（`page-shell.test.mjs:731`），产品注释没写；要不要在文案里提一句，需用户裁定

### T-1【已证实】（测试侧，按 P2 报）S-8 把一条超线函数改长了 3 行，函数长度守卫现在是红的

- **位置**：`tests/test_ai_browser.py:1709-1948`（`test_cross_component_contract_literals`，240 行）；
  基线 `tests/function_length_baseline.json:39-41` 仍是 237
- **证据**：`python tests/test_function_length.py` → `test_no_function_grows_past_the_limit` **1 failed / 12 passed**：
  「`test_cross_component_contract_literals` 240 行（基线 237 行，变长了）」。基准提交里该函数 237 行；
  新加的负向断言三行（`:1910-1912`）净增 3 行
- **为什么是问题**：AGENTS.md「超线的存量只许缩短」「改到哪个超线函数，就把要改的那一段搬出来成独立的小函数」；
  且工作区正等着「提交推送」，带着一个红的守卫入库不合适
- **修法**：把 subpane.js 那一段（`:1906-1938`）搬成 `_check_subpane_contract_literals(sub)`，原处留一次调用；
  函数缩到 237 以下，基线随之收紧

### T-2【已证实】（测试侧）`setSteerMode` 用例钉不住「重算发生在写界面状态之后」

- **位置**：`tests/js/flow-steer.test.mjs:400-416`（桩 `_hgInputState` 只数调用次数）
- **证据**：沙箱变异——把 `_hgInputState()` 挪到 `_UI.set(...)` 之前，`flow-steer.test.mjs` 14 过 / 0 红
- **后果**：产品顺序现在是对的（`sessions.js:340-342`），只是测试看不见；将来谁把顺序调换，占位会停在旧选法直到下一次忙闲变化，用例不报
- **修法**：桩里让 `_hgInputState` 读一个由 `_UI.set` 改写的变量、记下调用那一刻看到的值，断言等于新选法

### T-3【已证实】（测试侧，P3）`tests/test_ai_browser.py:143-145` 的注释过期

S-7 修完之后 `test_vcs_git_ops` 已不在导入期改路径，注释仍写「同批别的测试会在导入期把它改走且不恢复（test_vcs_git_ops 就是这样…）」。
防御代码本身留着无妨，注释改成实情即可。

### T-4【已证实】（测试侧，P3）`tests/test_session_launch.py:239` 的断言恒真

`assert not s._bg_tasks, "后台命令不进子代理登记表"`——用例自己先 `_bg_tasks.clear()`、再直接往 `_bg_shells` 写，中间没有任何产品代码经手。
原写法 `s.bg_in_flight() is False` 同样恒真（S-2 只是换了形态）。真正钉住这条的是 `tests/test_zcode_translate.py:1974-1990`
（真基座帧过翻译器）与 `tests/test_bg_hold.py:209-226`（直调 `_emit_task_mirror`）。建议删掉这一句或改成经 `_emit_task_mirror` 走一遍。

### T-5【已证实】（测试侧，P3）`tests/test_vcs_git_ops.py` 两处顺手可修

1. `:167` 直跑时默认落 `%TEMP%`（C 盘）；交接里的「不落 C 盘」是靠临时改 TEMP 达成的。存量问题，但这次正好改到这一行，
   建议默认落 `ROOT\.temp\`（或认 `FC_TEST_TMP`）。
2. `main()`（`:164-337`）没有 try / finally，中途抛异常不还原。按现在的跑法不会污染同进程（模块里没有 `test_` 函数，
   pytest 只导入不执行 `main()`，`:436-437` 只在 `__main__` 下跑），但将来谁把它包成 pytest 用例就会。顺手包一层更稳。

### T-6【已证实】（测试侧，P3）S-8 的负向断言会对注释误报

`tests/test_ai_browser.py:1911-1912` 的 `dead_tab not in sub` 是对整份文件做子串查找，将来注释里一提 `_SUB_DIR` 就红。
现在 `subpane.js` 零出现（`web/js`、`src`、`electron` 全仓也零）。想精确一点就只查 `const _SUB_DIR` 与导出表。

### D-1（文档侧）两处声明与现状对不上

1. 交接文档 `:886`「函数长度 13 过」——现状 1 红 / 12 过（见 T-1）。
2. 交接文档 `:880`、实现说明 `:1563-1566`「进程没了的场合由基座的终态与投影落定」——没说清由谁触发（见 P2-1）。

## 三、八个对抗要点逐条结论

**1. S-1 的落定链**

| 路径 | 谁落定 | 多久 | 与修复前比 |
|---|---|---|---|
| 后台子代理正常完成 / 出错 / 被它自己的停止键停掉 | 基座的终态事件 → `agentFinal` → `closeAgent`；停止另有 `stopWork` 的 1 + 2 次拉取 | 即刻 / 6 秒内 | 不变 |
| 用户点主停止（后台真还在跑） | 不落定——画成运行中是对的 | — | 修掉了「先红后翻」 |
| 进程退出，前台 + 后台都在飞 | 前台被收 → `swept` → 2 秒后 `_hgRegSyncSoon` → 判定链第 3 条（进程不在 → interrupted + deadEvi） | 2 秒内 | 不变 |
| **进程退出，只有后台在飞** | **没人触发同步** | 切会话 / 开任务面板 / 点停止键为止 | **比修复前差**（P2-1） |
| 切会话 | `_HG.agents` 置空 → 快照 → `regSync` | 一次往返 | 不变 |
| 网络断、拉取失败 | `_regFetchAgents` 回 null、档案不动 | 网络回来后的下一次触发 | 修复前本地先落定（红），现在停在运行中；两头都不对，无新问题 |
| 闲置回收 / 切模型 | 不发生——`bg_busy()` 为真时跳过（`lifecycle.py:71`、`session.py:1088`） | — | 不变 |

没有「永远」的路径（用户任一触发即自愈），但 P2-1 那条在用户什么都不做时会一直挂着。`forceBg` 现在没有调用点传，
是死参数（P3-1）；不建议为它接线。

**2. N-2 的边界**

- `_sessSignal` 为 `null`：`timeout(fn, ms, null)` 退化为普通一次性定时器（`core/timers.js:21-27`），回调里的 `_hgRegSync`
  靠应答时的会话号判别兜住；实际页面建起来之前点不到停止，这个情形到不了
- 切会话后 `_hgRegSync(旧 sid)`：应答时 `_HG.sid !== sid` → `null`，**不动界面**（`registry.js:188`）；但取号在判别之前，
  会作废新会话在途的那一次（P2-2）
- 连点多次：每次成功挂 2 个一次性定时器、不跟踪，6 秒内最多 2N 个，不泄漏；同步之间是「后取号者作废先取号者」，
  最新的那一次总会落地（除非撞上 P2-2）
- `_hgRegSync` 内部**没有**在途不叠——每次都发请求，只丢弃过期的结果（`registry.js:184-191`）；交接与实现说明都没声称有，声明相符
- `_hgRegSync` 永不 reject（`registry.js:189-191,385`），回调不会产生未处理的 rejection

**3. S-3 的健壮性**

- `_HG.steerMode` 是受管字段（`base.js:273` 初值、`:278-280` 的 `_uiKey`、`:310` 装上），`_UI.set` 同步（`core/store.js:17-36`），
  所以 `setSteerMode` 里先 set 后重算读到的是新值
- 精简的 `_HG` 桩：缺 `steerMode` → `undefined !== 'queue'` → 按插话说，不炸（`page-shell.test.mjs:736` 有这条）
- `_hgAgentsRunning()` → `runChains(_HG.agents)`：`for (const k in (agents || {}))`（`capsule/model.js:20`），`undefined` 回 `[]`，不抛；
  `nodes.input` 判空在 `panel.js:70`。`setSteerMode` 里不包 try 与 `fx.js:445`、`v4paint.js:10` 的现有用法一致
- import：`sessions.js ↔ panel.js` 的环基准里就有（HEAD `sessions.js:14` ↔ `panel.js:9`），本批只在原有 import 行加一个名字，
  两边顶层都不求值对方；`dep-graph-baseline.json` 只有两处计数下降（`util.js` 75→74、`taskpanel.js` 17→16），没有新增边

**4. S-2 的覆盖**

- `is True / is False` 原本钉的是 `bg_in_flight()` 恰好回 bool；方法删了，没有东西可钉。`_bg_tasks` 是 dict，真值 ≡ 原返回值；
  `bg_busy() is True / is False` 仍钉在 `test_session_launch.py:233,235,238`、`test_zcode_translate.py:1984,1990`
- 「后台命令不进子代理的在飞表」：`test_zcode_translate.py:1974-1990` 推真的 `session.updated`（bash）过翻译器，
  断言 `s.bg_busy() is True and not s._bg_tasks`——钉得住；`test_bg_hold.py:209-226` 直调 `_emit_task_mirror` 也钉
- 全仓 `bg_in_flight()` 调用零（`git grep` src / tests / web / tools / tests / regression）；保留的 `bg_in_flight_clear`
  与场景助手 `_bg_in_flight` / `_bg_in_flight_after_a_result` 都在；「机器人口径」说法零残留
- 一处恒真断言见 T-4

**5. S-5 的副作用**

- 「快照里读不到档位 → 照发 `session/setThoughtLevel`」另有独立用例钉着：`tests/test_zcode_session.py:778-785`，
  自带不含 `thoughtLevel` 的快照，不依赖夹具默认值
- 依赖默认快照仍要对齐的用例，都是模型不同或快照为空（`test_zcode_translate.py:1499-1514`、`:1524-1538`、`:1691-1706`、
  `:3153-3173`、`:3367-3376`），不是靠「无档位」成立的；「相同就不动」的 `:1484`、`:1514`、`:2282` 转绿——与交接所述一致
- 没找到「绿了但语义变了」的用例

**6. S-7 的隔离**

- `test_vcs_git_ops.py`：`main()` 没有 try / finally，但 pytest 不执行它（无 `test_` 函数，只 `__main__` 直跑），
  中途抛异常只影响那个专用进程，不会污染同进程；默认落 `%TEMP%` 是存量问题（T-5）
- `test_bg_shells_route.py`：`harness_sessions`（`routes.py:1201-1223`）与它调的 `_meta_load()` 不读 `CONFIG_FILE`；
  conftest 设 `FC_TEST_CHILD=1` 并在导入期触发 `app_state` 自隔离（`conftest.py:30,48`）。被测进程自报：
  `CONFIG_FILE = <工程>\.temp\fc_test_state_<pid>\data\config.json`、`tempfile.gettempdir() = <工程>\.temp\tmp_<pid>`。
  用例 2 条过
- S-7 真生效：`test_ai_browser.py` 整份 139 过（终审时这条因污染是红的）

**7. S-8 的强度**

五处逐码点比对现行源码全部一致（`POLICY.downloads` = `手动删除（按天数 / 全部清空）`、`NO_POLICY` 带 `ask: true`、
`手动指定（不清理，要删请自己去文件夹）`、导出表正则命中、`_subIsPseudo` 体内三常量齐）。没有改弱：仍是精确字面量，
判据函数体三常量 + `tb.pseudo` 照钉，另加两常量不回潮的负向断言。负向断言对注释会误报（T-6）；但这一改把超线函数改长了（T-1）。

**8. 测试本身**（沙箱变异自检，`.temp` 内真实拷贝，真实源码未动）

| 变异 | 期望 | 实得 |
|---|---|---|
| M1 S-1 条件退回旧写法 | flow-live 红 | **红**（回合收尾那条） |
| M2a S-3 后半句写死成排队 | page-shell 红 | **红**（`_hgInputState` 真跑那条） |
| M2b S-3 `setSteerMode` 不重算 | flow-steer 红 | **红** |
| M2c S-3 重算挪到 `_UI.set` 之前 | 应红 | **绿**（T-2） |
| M3 N-2 不补拉 | flow-steer 红 | **红** |
| M4 N-2 只挂一拍 | flow-steer 红 | **红** |
| M5 N-2 不挂销毁信号 | flow-steer 红 | **红** |

沙箱原样跑 57 / 57 绿（与真实树一致，证明沙箱忠实）；全部还原后 57 / 57 绿；沙箱已删，无残留进程。

## 四、跑过的定点测试与结果

| 命令 | 结果 |
|---|---|
| `node --test tests/js/flow-live.test.mjs tests/js/flow-steer.test.mjs tests/js/page-shell.test.mjs` | 57 过 / 0 红 |
| `python -m pytest tests/test_bg_hold.py tests/test_session_launch.py tests/test_bg_shells_route.py tests/test_ai_browser.py -q -p no:cacheprovider` | 219 过 / 0 红（`test_ai_browser.py` 单跑 139 过） |
| `python tests/test_function_length.py` | **1 红 / 12 过**（T-1） |

隔离自报（被测进程自己报的路径）：`tempfile.gettempdir()`、`CONFIG_FILE`、`FC_STATE_DIR`、`HOME_DIR` 四项都在
`D:\AI_PROJECT\frontend-console\.temp\` 之下，不在 C 盘。

**未运行**（任务没点名）：`test_zcode_session.py`（S-5 对照用例，只读未跑）、`test_vcs_git_ops.py` 直跑（默认落 `%TEMP%`）、
`test_zcode_translate.py` 整份、注释卫生守卫、生命周期守卫、前端工具链五件、快照四件比对、`test_lifecycle_guards.py`。

## 五、总结

**P0 = 0，P1 = 0，P2 = 2，P3 = 2；测试侧 T = 6（T-1 按 P2 报，其余 P3）；文档侧 D = 1。判：有条件 PASS。**

- 产品源码三处修复本身没有 P0 / P1；七处修复的目标都达到了，变异对照 6 条确实钉住了修复点。
- 两条 P2 都是窄时序、改法各一两行：P2-1（进程退出且只有后台在飞时没人去问权威态，比修复前差）与
  P2-2（旧会话号的补拉会作废新会话在途的同步）。按极小改动档口径：直接记入遗留交用户裁定。
- **提交前必须处理**：T-1——函数长度守卫现在红着（S-8 把超线函数 `test_cross_component_contract_literals` 从 237 行改到 240 行），
  交接文档写的「函数长度 13 过」与现状不符。把 subpane.js 那一段搬成小函数即可。

### 已核查无问题（含手段自检）

| 项 | 结论 | 手段在该场景会报吗 |
|---|---|---|
| A 残余引用 | 全仓零调用；`bg_in_flight_clear` 保留 | 同一条 `git grep` 能搜到保留的 `bg_in_flight_clear`（17 处）与场景助手（8 处），范围有效 |
| B 主停止路径 | 只有后台在飞时不收是对的；混合时 2 秒后权威态定 | M1 变异红 |
| C 读桩 / 边界 | `_HG` 精简桩不炸、`runChains(undefined)` 回 `[]`、import 环基准已有 | M2a / M2b 变异红；基线 diff 只减不增 |
| D 定时器 | null 信号退化为普通定时器；换绑信号即取消；连点不堆；永不 reject | M3 / M4 / M5 变异红 |
| S-5 | 「读不到档位照发」另有独立用例；无「绿了但语义变了」 | 用例自带快照，不依赖夹具默认值 |
| S-7 | 路由不读 `CONFIG_FILE`；pytest 不执行 `main()` | 被测进程自报四项路径；`test_ai_browser.py` 139 过 |
| S-8 | 五处逐码点一致，强度未降 | 逐码点比对脚本（非目测） |
| 快照 | 基线只减不增 | `git diff` 两处都是计数下降 |

### 未覆盖范围

- 两批功能的其余 diff（`session.py` 另 580 行等）按指令不审；`tests/test_zcode_translate.py` 的 21 处改读只看了 diff 行与两条关键用例，整份未跑
- `tests/regression/` 下的量具没读（S-6 另立项）
- 真机：停止键端到端、进程崩溃 / `/exit` 后的面板表现（P2-1 的链路是读码 + 现行用例断言，没有真机复现）
- 工具链与快照四件的交接声明未复核（未点名）

### 残余风险 / 需用户裁定

1. P2-1、P2-2 要不要并入本批顺手修（各一两行），还是记遗留。
2. P3-1 `forceBg` 删还是留；P3-2 占位文案要不要提附件 / 斜杠命令的例外。
3. T-5 的 `%TEMP%` 默认值（存量）要不要这次一起改。

### 过程说明

审计过程中有一条诊断命令把一个临时文件重定向到了 Git Bash 的 `/tmp`（即 C 盘用户临时目录），同一条命令里随即删除；
不是测试产物，此后所有沙箱与脚本都放在工程内 `.temp\`。未修改任何被测源码、测试、文档；未 `git add / commit / stash`。

### 好活点名

- S-2 没按原建议换成 `bg_busy()`，而是读 `_bg_tasks`——保住了「后台命令不进子代理登记表」这条覆盖，判断正确。
- S-5 核了产品才改方向（给夹具补档位，而不是给期望补两步），「相同就不动」的覆盖没被删，「读不到档位照发」另有用例钉着。
- S-7 选了把 `main()` 拆短再隔离、基线随之收紧，而不是改名加壳造出新的超线函数。
- S-8 用逐码点比对找出手抄错字，并补了不回潮的负向断言。
- 三条修复都带变异对照且确实会红；`forceBg` 的注释如实写了「现有调用点都不传」。

## 六、整改情况（主会话）

提交前的整改。口径：两条 P2 与 T-1 是这一批修复自己带出来的，照修；P3 / T 里一两行的顺手修，其余记说明。
只跑针对性测试，不跑全量。

| 编号 | 处置 | 怎么改的 | 测试 |
|---|---|---|---|
| P2-1 | 已修 | `web/js/harness/v4main.js` 的 `turnAbort` 认 `row.mkind === 'exit'`，在那一拍补一次 `_hgRegSync(_HG.sid)`；回合被打断（进程还在）不问。`panel.js` 的注释与实现说明第 24 章写明「由谁去问」 | `tests/js/flow-live.test.mjs` 新增「进程退出的痕迹行到达」用例（切出 `turnAbort` 真跑），带「不问」「不分痕迹行都问」两条变异对照 |
| P2-2 | 已修 | `web/js/harness/sessions.js` 的 `stopWork`：紧跟的一次与两拍补拉统一成 `sync = () => { if (_HG.sid === sid) _hgRegSync(sid); }`；没在 `_hgRegSync` 开头加早退 | `tests/js/flow-steer.test.mjs` 补「应答回来时已切走」「到点前切走」两段，带「不看会话就发」的变异对照 |
| P3-1 | 已修（删） | `_hgAgentsSweep(markErr)`：条件 `!a.done && !a.bg`，`forceBg` 连同它的用例一起删 | `tests/js/flow-live.test.mjs` |
| P3-2 | 记说明 | 产品注释与实现说明第 24 章写明「空输入时的提示，带附件 / 斜杠命令的照旧排队」；文案不改 | — |
| T-1 | 已修 | subpane.js 那一段搬成 `_check_subpane_contract_literals(sub)`，主函数 237 → 209 行，基线随之收紧 | 函数长度守卫 13 过 |
| T-2 | 已修 | 重算桩读受管字段，断言读到的是新选法，带「重算挪到写状态之前」的变异对照 | `tests/js/flow-steer.test.mjs` |
| T-3 | 已修 | `tests/test_ai_browser.py` 那处注释改成实情 | — |
| T-4 | 已修（删） | `tests/test_session_launch.py` 的恒真断言删掉（真钉着的是另两处） | — |
| T-5 | (1) 已修；(2) 不改 | 默认落 `ROOT\.temp`，`FC_TEST_TMP` 可另指；`main()` 不包 try / finally——pytest 不执行它、直跑是专用进程，包一层会造出一个新的 170 行函数 | 脚本方式 65 过，落在工程内 `.temp` |
| T-6 | 已修 | 负向断言只查代码行（去掉 `//` 开头的行） | — |
| D-1 | 已修 | 交接文档改成实情（函数长度那一遍是 S-8 之前测的）；「由谁去问」补全 | — |

整改后的定点（只测改动范围）：node 四份 81 过（`flow-live` / `flow-steer` / `page-shell` / `ask-card`）；
pytest 三份 209 过；脚本方式 65 过；函数长度 / 注释卫生 / 生命周期三个守卫 39 过；工具链五件绿
（lint 0 错、52 条存量警告）、转译产物与源一致。
