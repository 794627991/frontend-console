# AGENTS.md —— 本工程 AI 会话的铁律与纪律

**本文件只收铁律与 AI 必须遵守的纪律**，每条都是「必须 / 不许 / 只能」的做法；拿不准一条
算不算纪律，就不进这里。系统怎么设计、怎么实现、为什么这样、有哪些流程与产物——写进
`docs/规范/工程实现说明.md`（下称《实现说明》）。不记工程往事（日期、提交号、事故与
审计的经过、实验数据、修复历史），那些看提交信息。

## 权限铁律

### 绝对禁止
- **打包 / 构建**：不执行 `打包.bat`、`python src/build.py`、PyInstaller、
  electron-builder。AI 只改代码；构建、打包由用户本人执行，有问题用户会反馈。
- **git remote 配置**：不碰。
- **批量纳入**：永久禁用 `git add .` / `git add -A` / `git commit -a`；即使获准
  提交，也只逐文件点名。
- **提交他人改动**：仓库存在并行会话改动的可能——不属于本会话的改动一律不碰；
  同文件混入他人改动时报用户裁定。
- **在 C 盘跑测试**：测试产生的一切（仓库副本、沙箱、探针脚本、临时文件、缓存、
  日志）不得落在 C 盘——系统临时目录、用户目录都不行。项目的测试自隔离默认落
  工程内 `.temp\`；要另指位置用 `FC_TEST_TMP`，或直接放 `D:\AI_PROJECT\test\`。
  给子代理派测试任务时把落盘位置写死。
- **未证明隔离生效，不得运行任何会写盘 / 删盘的验证**：
  1. 先弄清被测代码**实际**从哪读路径。`APP_DIR` / 默认数据目录 = 被导入的
     `app_state.py` 所在的项目根，**不读环境变量**——要隔离就把 `src` 拷进沙箱再
     从那里导入；NSIS 的 `$APPDATA`、`$INSTDIR` 同样不读环境变量。
  2. 隔离是否生效，要由**被测进程自己**报告它看到的路径来证明，不能看启动器 /
     包装脚本里的变量；自检不通过立即中止。光把副本换个目录不够——被测进程自己
     还会往系统临时目录写沙箱和临时文件。
  3. 「数据没变」的结论必须来自**先自检过会变化**的比对函数（拿两个已知不同的
     东西比一次，确认它报不同）。
  4. 「没出事」≠「被挡住」。结果异常时先排除最坏可能（确实动了真实数据），
     不要先归因于测试脚手架。

### 需用户明确指示才做
- git commit（走下方 aNNN 提交协议）
- git push（用户让推才推）
- 版本号变更（`src/core/version.py` 等版本语义文件）
- 删除 / 整体重写既有文件（常规改代码除外）
- 砍功能 / 降需求（修 bug 不能顺手砍功能）

### 可自主做
- 读代码、搜索、分析、只读诊断（`git status|log|diff`、tasklist、curl 探活、
  `py_compile` 语法检查）
- 修改源码修复问题——改动只留工作区，绝不顺手提交
- `npm install`、联网下载、安装脚本——**前提是安全**：来源只用官方源或工程登记的
  镜像通道，带校验值的先核对，不跑来路不明的脚本
- 验证性启动应用、清理自己拉起的进程（先说明）；需要关闭用户正在运行的实例时
  （如重打包前）只提醒用户，不代杀，除非用户明确让做

### 禁止操作用户窗口（事故级）
**绝对禁止 `SetWindowPos(HWND_TOPMOST)`、`ShowWindow(SW_MAXIMIZE)` 等任何改变
用户窗口层级 / 尺寸 / 焦点状态的 Win32 调用。**
1. **不得置顶**。需要窗口可见时只提醒用户「请把工具窗口点到前面」。
2. **不得最大化 / 改尺寸**。窗口几何归用户。
3. 因调试确实必须临时改窗口状态时（极少数）：改完**必须**在同一个工具调用
   序列里撤销，并在回复里明说「已撤销」——不能留到下一轮。
4. 判断「窗口是否可见」用 `document.visibilityState` 读，**不要**靠改窗口状态去
   试探。不可见就如实报告「需要你点一下工具窗口」，让用户决定。

### 操作工具界面的唯一合法通道（CDP 铁律）
**永远不允许直接操作工具本体。任何 CDP 操作都必须用 AI 浏览器完成。**
- **不得裸连 CDP**：禁止 `find_page_target` / `find_cdp` / `CdpSession` /
  `Runtime.evaluate` 等一切直连 9222 的脚本手段。唯一例外是 `tests/` 里跑在
  隔离 CDP 口（`FC_CDP_PORT`）上的契约测试。
- **想操作工具界面？它就是网页**：`http://127.0.0.1:<后端端口>/`，用
  `browser_navigate` 打开，之后全程 `browser_*`。端口从 `GET /api/ai/mcp_info`
  的 `backend_url` 或锚点 `endpoint.json` 取，**不要记忆**（每次启动会变）。
- 改完前端代码必须 `location.reload()` 再验证——不重载时页面跑的仍是旧模块，
  任何结论都不成立。合成事件测不了 OS 拖放，拖拽类改动请用户实际拖一次。

## aNNN 提交协议（获准提交时逐条执行）
1. `git log --oneline` 查最近提交，取最大 aNNN → 新号 = 最大 + 1
2. `git status` + `git diff` 逐文件核对，确认每处改动确属本会话所为
3. 逐个点名 `git add <自己的文件>`，其余一律不动
4. 提交信息沿用项目格式：`v4.1.0-aNNN 中文摘要`（结论开头风格）
5. 提交即止、不顺手 push（用户让推才推），把提交号报给用户
6. **一个提交号装完一次授权的全部内容**。同批还有未入库的配套产物（报告、
   文档、截图等）时先收齐再一起提交；补交走 `--amend` 合进同一号，不新开号。

## 语言铁律
- 思考过程和回复全部用中文；代码、命令、专有名词可保留英文原文。

## 代码注释
- 注释**只写代码自己说不出来的东西**：为什么这样做、为什么不是另一种、动了会坏什么、
  代码外的事实。讲现在的规则，不讲改动的经过；代码已经说清的不写。
- **不写来历坐标**：本工程的版本号、提交号、日期、审计与评审轮次、文档章节号、内部编号
  ——哪次改的看 git。守卫 `tests/test_comment_hygiene.py`（存量基线只许缩小）。
- **用户拍板的产品行为**在对应代码处一句话注明并带原话短语——（用户拍板「…」）；不写
  日期，不写成历史。
- **改代码时改注释**，不在旁边追加一段；代码删了、改名了，注释跟着删、跟着改。
- **被测试或工具读取的注释不当普通注释改**：切分标记、`noqa`、`eslint-disable`、编码声明。
- 细则、对照示例、存量怎么清：`docs/规范/代码注释规范.md`。

## 改动记录
- **做过的每一处改动都要记录在案，随做随记、不攒到收尾**（用户拍板「所有做过的内容，改过的东西，也要记录在案，
  后续审计或者排查问题，有迹可循」）：记在交接文档的改动与功能清单里；一条改动写清**需求来源**（谁要的、原话）、
  **为什么这么改**（根因、为什么不那样改）、**怎么改的**（改在哪、测试在哪），详略得当——小改一行，大改一条
  （用户拍板「需求来源是什么，为什么这么改，怎么改的等等。详略得当」）。修 bug 时顺手改掉的、探针现场与测试的
  同步、验证带出来的修正，一样要记。

## 函数长度
- **单个函数不超过 150 行；确实拆不开的可以到 200 行，再长不许**（用户拍板「函数行数
  上限取 150，弹性到 200 都可以，再长就不行」）。行数算函数首行到末行；文件长不要紧，
  函数长不行。
- **超线的存量只许缩短**：守卫 `tests/test_function_length.py`（前后端一份，基线
  `tests/function_length_baseline.json`）；拆短了就 `--update-baseline` 收紧，新冒出来的
  超线函数不许进基线。
- **改到哪个超线函数，就把要改的那一段搬出来**成独立的小函数（依赖显式传参、能直接
  调用），原处只留一次调用；测试直接调用它，不靠剪源码。

## 生命周期
- 拖动、随宿主消失的东西、标签页的关闭与出册，各有**唯一的公共写法**（用户拍板「生命周期
  统一 … 都搞」）。
- **拖动只走 `web/js/core/drag.js` 的 `dragable`**，不许手写「按下置标志、挂 move」（挂在
  哪个对象上都算：裸调用等于挂在 window 上，挂在元素上的也一样）；纵向分隔条直接用
  `core/splitter.js` 的 `vSplitter`，自绘滚动条的拇指直接用 `core/scroll-thumb.js` 的
  `bindThumbDrag`。把手里面还有可点的东西（卡片、按钮）时**必须 `capture: false`**——指针
  捕获会把点击的目标改成把手本身。
- **随宿主消失的监听与定时器靠销毁信号，不靠各处自己记得清**：监听写
  `addEventListener(…, { signal: tabSignal(conn) })`；定时器走 `core/timers.js` 的
  `interval` / `timeout`（周期性向后端要数据的见下一条）。**浏览器原生的 setTimeout /
  setInterval 不认 signal，不许给它传**。
- **等渲染帧只走 `core/raf.js`**，不许直接调 `requestAnimationFrame`（拖动器自己的合帧
  除外）：下一帧（或隔一帧）做一次用 `raf(fn, signal, frames)`，连续事件合帧用
  `rafSlot(fn, signal)` 的 `ask()` / `cancel()`。原生的一帧回调不认销毁信号——排下去的帧
  标签页关了也照跑，窗口在后台时能挂到回前台才执行；挂在标签页上的带上 `tabSignal(conn)`。
- **周期性向后端要数据只走 `core/poll.js` 的 `poller`**，不许自己「`setInterval` + fetch」：
  可见才发、在途不叠、过期的那一拍不作数、随销毁信号停——这四项由公共件负责，各处不许
  再各写一套；请求回来时 `live()` 为 false 的那一拍不许动界面。
- **标签连接出册只走 `core/tabs.js` 的 `removeConn(conn)`**（出册之前一定通知过：各域登记的
  清理 + 作废销毁信号）；别处不许 `delete connections[…]`。要在拆 DOM 之前就让各域收尾的
  关闭链，自己先调 `runTabDisposed(conn)`——同一个连接只通知一次。
- 守卫 `tests/test_lifecycle_guards.py`：原生 `setInterval` 只许出现在 `core/timers.js`，原生
  `requestAnimationFrame` 只许出现在 `core/raf.js` 与 `core/drag.js`；手写拖动、原生周期
  定时器、原生一帧回调的存量清单在守卫里，只许减少。

## 状态层
- 后端推来的帧怎么落成前端状态，公共写法在 `web/js/core/`，各处不许再各写一套（用户拍板
  「状态层统一 … 都搞」）。
- **带区间的状态推进只走 `core/seqstate.js` 的 `seqState()`**：快照整体替换（`land`）、增量
  只在区间衔接时才落（`advance`——区间头对不上游标的一律按断档处理，转为不可信，不猜、不
  缓存补偿；头对上了但区间不前进的空区间、倒退区间直接丢弃）、先落状态后走游标；重订阅带
  不带水位看 `resumable()`。别处不许自己比较 `fromSeq` / `toSeq`。只带尾序号的推进（`x.seq >
  lastSeq` 这种）是登记在案的存量，见《实现说明》第 21 章，不在这一条里。
- **会话投影仓库（`harness/v4store.js`）的强制重对齐只走 `realign()`**：别处不置标志、不调
  它私有的重连。
- **异步回来时认「这一趟是不是已经过期」只走 `core/guard.js` 的 `guard()`**：发起前 `claim()`
  取凭据，回来 `live()` 还作数才动界面；只作废在途的、自己不开始新的一趟走 `revoke()`；同一代
  界面里交出去的几个回调都要有效的走 `stamp()`（按代取，界面重建时 `revoke()`）；给了销毁
  信号（`tabSignal(conn)`）宿主销毁即全不作数。一个凭据空间只用一种取法。
  别处不许自己维护「最新一次的号」（自增一个数再比较）。这一趟属于哪个会话、哪个选中项不归
  它管——调用方在 `live()` 之外自己比。手写号没有存量，守卫里一处都不许登记回来。
- 守卫 `tests/test_state_guards.py`。

## UI 禁 emoji 铁律
- 前端控制台**渲染到界面的文本**绝对禁止彩色 emoji（⚠❌✅🟢 等）。
- 图标一律用 ICO16 SVG 图标库（`web/js/core/icons.js`）；不适合图标的用纯文字。
- 边界：✓ ✗ ⟳ ▾ 等单色文本字形是工程既有风格，允许；代码注释不受限。

## CodeGraph
- 仓库根有 `.codegraph/` 时，优先用 `codegraph explore "<符号/问题>"`
  （或 MCP `codegraph_explore`），先于 grep / find。

## 技能指路
- **改了 `web/` 下任何代码（js / css / html）、要在真实界面验证效果时**，用 AI
  浏览器（见 CDP 铁律）；步骤与坑见内置技能 `fc-ai-browser`（源码
  `skills/ai-browser/SKILL.md`）。
- 要找有没有现成技能用 `find-skills`。

## 打包与发布纪律
- 源码启动入口只有根目录 `run.bat`；打包入口只有 `打包.bat`，**AI 不执行**。
- 用户要打包时：先把手上的改动做完、验证完；**打包期间不改源码**。
- 安装包是唯一发布物，升级 zip 不许回潮（`tests/test_debug_caps.py`）。
- 发布说明放 `docs/release-notes/notes-v<版本>.md`，打包只读取、不覆盖。
- **发行版开关只在一处声明**（`tools/editions.py`）：新增可裁剪域要同步
  `trim_domains` / `registry.TRIMMABLE_PLUGINS` / 前端 `OPTIONAL_MODULES` 三处；
  `FC_EDITION` **运行时不读**——有没有一个功能域看目录在不在。
- **对外版零残留**：包里工程自己的文件不许有任何内网标识（含代码与 CSS 注释、
  帮助手册），没有登记放行的口子；小写的代号 `lanzi` 只许出现在接线处。
- **在线升级**：壳先走完优雅退出链，**再**拉起安装器；安装向导必须用户可见
  （不传静默开关）；只对正式安装包开放；不传 `/allusers`，`/D=` 必须最后且
  不加引号；下载的更新包别放
  `%LOCALAPPDATA%\frontend-console-shell-updater\`（安装器会把自己复制到那里）。
- **安装器**（`electron/build/installer.nsh`）：升级 / 卸载一律保留用户数据目录
  与离线资源包；安装目录规则「升级原地覆盖，其余一律进产品名子目录」；文件必须
  保持 UTF-8 带 BOM，改它之前先读文件内注释。守卫 `tests/test_installer_dir_rule.py`。

## 状态与路径
- `config.json` 永远在 `工具目录\data\config.json`，不从任何别处读 / 搬；
  **没有指针文件、不看历史位置、不做兼容**。这套布局不再改。
- 新代码取路径只用 `st.TOOL_DATA_DIR` / `st.CONFIG_FILE` / `st.DATA_DIR` /
  `st.HOME_DIR`，禁止自己拼路径。
- 数据目录迁移：config 本体与备份不随迁；旧目录是工具目录 data 时**逐项删、
  config 相关一律留着，绝不整个 rmtree**。

## 测试纪律
- **不许随便跑全量**（用户令 2026-12-08）：小范围改动**改哪里测哪里**；只有架构变动、
  多处文件修改才许跑全量。审计在最后跑一次全量——**一次审计只许一次**：先把该改的
  都改完、定点测完，再跑那一次；跑完之后又改了代码的，按改动面补定点。
- 测试文件自己不导入 `app_state`、却用 `python -c` 等方式起子进程时，子进程认不
  出测试身份、会碰真实的 `%APPDATA%`——文件顶部必须显式
  `os.environ["FC_TEST_CHILD"] = "1"`。
- **隔离管不到的路径，测试自己兜住**：经 `expanduser` 找用户目录的，把
  `USERPROFILE` 指进沙箱；会拉起用户本机外部命令的（如 `claude --version`、
  `claude mcp list`）、会联网的、会敲本机固定端口的，冒烟与收集期一律打桩、
  不真跑；按 `APPDATA` / `LOCALAPPDATA` 直拼的用户目录同理。结果不许取决于
  这台机器装了什么，更不许顺着它写配置。
- **角色子进程不拉起任何外部命令、不联网**（入口导入期、探活、行为触发都不
  行）。「只读接口」不等于不执行外部命令：往探活清单或触发器里加东西之前，先
  把它调用链上的外部命令与网络调用过一遍——要么打桩，要么登记。闸门自检不
  通过时「清单为空」不算结论。
- 被测进程里的空结果（「没出事」「清单为空」）先问一句：报它的那个机制，自己
  证明过会报吗？
- **探活先审后探**：默认只探基线里已有的只读接口；新接口审过调用链才入基线，
  不过就登记不探并写明原因；登记过期必须报。
- 起角色子进程用 `tests/helpers/role_runner.py`，不自带启动器；子进程自报的六项
  路径必须齐全、都在沙箱内且不在 C 盘（「在沙箱内」两边先 realpath 再比）。
- 沙箱变异的改写与还原走 `role_runner.write_back`，不裸写；让子进程导入的沙箱
  副本不放在父进程的 `tmp_<进程号>` 之下。
- **进程级的假实现只认本线程**：把 `time.sleep`、`os.replace` 这类进程级函数换成
  假实现，一律用 `tests/conftest.py` 的 `own_sleep` 夹具；别的线程走真实现，不拦
  不记账。
- 行为登记表（`tests/helpers/role_behavior.py` 的 `REG`）的 `caller` 只能是依赖点
  函数里嵌套定义的函数，不许拿它放水。

## 目录与依赖纪律
- `vendor/` 根下不放散落文件；新加第三方库一律建 `vendor/<库名>/`。
- 改已有库的路径必须同步五处（漏一处是静默失效）：`web/index.html` 的
  script/link、`web/screenshot.html`、`src/editor/nav_index.py` 的 `RG_EXE`、
  `src/editor/tree_search.py` 的 `RG_EXE`、`tests/test_editor_binary.py`。
- 外部依赖的唯一清单是 `src/res/catalog.py`，安装规格从它派生，别处不许再手写
  一份。
- **全部走国内镜像**：新加一个下载项必须同时登记它的镜像通道。
- 要改首启自动准备的范围，改清单（`catalog.AUTO_ORDER` / `DEV_EXTRA`），不改
  调用方。
- 运行时类工具的路径取 `res_runtime`（跨域经能力表），不自己拼。
- 一轮装什么由后端定：**前端不许自己列名单**，只做「请后端开始、跟随任务」。
- 「不再自动开始」的门只在后端；**不许给自动准备登记启动后置钩子**。
- 逐项探测只走缓存入口（`res_boot.probe_all`），不让被轮询的接口直接调探测
  函数。
- 测试不往真实的工具目录写准备状态。
- 安装任务全应用只有一个轮询器；别的界面订阅 `ResPanel.onPoll`，不自己轮询。

## AI 配置与多方案
- AI 配置只收提供 Anthropic 兼容端点的国内服务商；连接前先验证密钥，**验证
  不过一个字不写**（唯一例外：用户在网络不通时自己点「跳过验证」，如实标
  `verified=false`）。
- 方案表与 `settings.json` 一样，读不出来就不写；切方案只走
  `_apply_profile_locked`；harness 里不许出现内网字样。
- **多方案并存**：会话进程的端点、密钥、档位、窗口一律由 `launch_cfg` 算出、
  经 `--settings` 下发——**不许让会话去读全局 `settings.json` 的端点，不许按
  「当前方案」改写已有会话的模型**。
- 重试代理**逐请求**按方案标签路由——会话切换不许重指上游、重启代理。
- 窗口必须按模型下发；带 `[1M]` 后缀的模型名进 env / argv 前剥掉
  后缀；一个进程只能带一个 `--settings`。
- **界面与接口里的 `base_url` 永远是上游的真实地址**：重试代理的入口不上界面；
  新加一处显示 base_url 的地方照现有的还原函数办理。代理面板里地址只放在正文
  「上游地址」一块，顶部状态行与底部备注不放。守卫
  `tests/test_base_url_shown.py`。
- **模型窗口不超过 1000000**（`model_table.CLI_WINDOW_MAX`）：模板表、模型表
  出口、设置页手填都不许超过。守卫 `tests/test_launch_cfg.py`、
  `tests/test_session_launch.py`。
- **代理发给上游的请求一律 `Accept-Encoding: identity`**。守卫
  `tests/test_proxy_route.py`。
- **CLI `result` 帧的 usage 是整回合各次请求的累加，不许当「当前已用」**；当前已用
  只取单次请求（assistant 帧 / jsonl 的 assistant 行）的输入侧。守卫
  `tests/test_v4feed.py`、`tests/test_scheme_capacity.py`。

## 后端模块化
- `src/` 根只留组装根 `app_state.py`（底座，不许挪）与入口 `main.py` /
  `server.py` / `worker_app.py`、`build.py`，其余全在域子包里；不设 `claude/`
  域（原 Claude 接入在 `harness`）。
- 每域三件套：`__init__.py` **只放说明**、`plugin.py`（纯声明，顶层零域内
  导入）、域内模块。
- 新代码一律写绝对导入 `from src.<域>.<模块> import X`；域内互引可用相对
  导入。
- 跨域只能导入目标域 `plugin.py` 的 `EXPORTS` 里列出的子模块；`src/core/` 不
  得依赖任何业务域。守卫 `tests/test_no_deep_import.py`。
- **域间调用走能力表**（`src/core/capability.py`）：可选依赖在函数体内
  `lookup` 或 `require`，不写跨域的顶层 import；必要依赖才保留顶层 import 并
  写 `requires`。查表的名字必须是字面量且在某个插件的 `provides` 里；模块
  顶层不许查表。
- **能力表按进程隔离**：查表点跑在哪个进程看**调用链**，不看文件归属；跨进程
  的按需依赖保留函数内直接 import + `try/except ImportError`，不走能力表。
- 蓝图**只能**经 `src/core/registry.py` 挂载；`server.py` / `worker_app.py` 里
  不许手写 `register_blueprint`；新接入一个域同步 `registry.KNOWN_PLUGINS`。
- **底座不认识可裁剪的域**：域自己的东西由域登记，组装根与别的域不许按域名
  写启动、补绑、文件名。
- 组装根不直接 import 业务域：模块顶层一条都不许有，其余位置的每一条登记在
  `tests/assembly_roots_baseline.json`，只许缩小。
- 一个域混多个进程角色就按角色拆插件（`process="main"|"worker"|"both"`）。
- `lanzi/bot.py` 对 harness 的导入**必须留在函数内**。
- 子包里别新建 `main.py` / `update_server.py` / `build.py` / `secure_boot.py`。
- 改动导入路径、插件声明、组装根、任何路由、**或任何函数内的域间直接 import /
  查表点**后，这些守卫都要绿：`test_core_plugin` / `test_plugin_contract` /
  `test_backend_import_all` / `test_import_targets_exist` / `test_capability` /
  `test_server_is_pure_assembly` / `test_role_smoke` / `test_role_routes` /
  `test_role_behavior` / `test_role_degrade`。路由是有意增删 / 改名时显式更新
  快照与基线；新增跨进程直接依赖要在 `REG` 补登记。

## 前端模块化
- `web/js` 是真 ES module、**单入口** `main.js`；**模块导出不上 window**：不许
  `window.X =` / `window['X']` / `_g('X')`，也不读 `window.<导出名>`；跨文件
  一律静态 import / export，共享的可变状态经定义方导出的 `set_xxx(v)` 写入。
- 后端指令的分派在 `core/sense.js`：各域在自己模块里用 `onUiAction` /
  `onStreamKind` / `onUiRequest` 登记，不在总线里写 if 链。**判据不许放宽**：
  带 `kind` 的帧才是指令，只有 `kind==='ui_action'` 才按 action 查表，要回传的
  登记到 `onUiRequest`。
- 壳能力只经 `core/shell.js`（`shell.xxx`），**不裸摸 `window.fcShell`**。
- 按 tab 类型分派只经 `core/tabs.js` 的注册表；扩展的 kind **必须有宿主登记**。
- **发行版可裁剪的模块不静态 import**：列进 `main.js` 的 `OPTIONAL_MODULES`
  动态加载；界面上属于它的东西由它经登记接口放进来，核心不写它的文案、不按
  模块名判断显不显示。
- **不许顶层 await**；懒加载写 `import('./x.js').then(...)`，调用方判方法存在。
- 模块顶层不取用别的模块的 const / let 导出；顶层只做登记与 DOM 布线。域间环
  基线只许缩小。
- 可点的文字动作用 `<button>`，不用 `<a href="#">`（带 href 的链接会被全局
  拦截器截停）。
- 跨语言指令契约：后端推的 action / kind 与前端登记必须双向对上，**判不了的
  推送（action 运行期拼）不许有**。守卫 `tests/test_ui_action_contract.py`。
- `js_graph.WINDOW_WRITE_NAMES` 不许写进 `tests/regression/` 下。

## 守卫与工具
- **守卫、闸门、测试只针对源码**（用户令 2026-12-08）：代码与测试对 `docs/` 下的文档
  **不做任何引用与断言**——目前可引用的只有发布目录 `docs/release-notes/`。文档不加
  守卫：文档删了、改名了、挪动了，都不许让测试变红，更不许影响工具使用。代码要用的
  规则文件放代码侧（如 `tools/architecture-policy.yaml`），不放 `docs/`。
- **结构变了都要重跑**前端工具链（`node tools/js-tooling/run.mjs analyze` /
  `lint` / `test` / `regress` / `shell` / `guards`）与快照刷新脚本
  （`tools/js_dep_graph.py`、`js_script_manifest.py`、`js_collect_globals.py`、
  `check_graph.py --update-baseline`），否则快照守卫会红。
- **写守卫的纪律**：
  - 变异自检一律在沙箱副本上做（拷进工程内 `.temp`，工具经 `FC_FE_ROOT` 指
    过去），不就地改真实源码再还原。
  - 守卫不改它看守的对象：比快照用工具的 `--check`，不调 `main()` 重新生成。
  - 空结果必须变异自检：拿一个已知该报的坏样本证明它会报——「没抛、没有
    错误项」也是空结果。
  - 扫源码的守卫读文件用 `utf-8-sig`；解析失败必须报，不许静默跳过。
- **L1 / L2 / L3 回归会连正在运行的应用后端，只由用户发起**；AI 会话能跑的是
  冷启动探针 `python tests/regression/boot_probe.py` 与 L0。
- Windows 上对刚写完的文件、刚解出或下载完的目录做改名 / 替换，一律走
  `app_state.replace_retry(…)`，**不许裸调 `os.rename` / `os.replace`**。守卫
  `tests/test_no_bare_rename.py`（基线只许缩小）。

## AI 浏览器
- **常驻功能，没有开关**：不许加回设置项或配置键。
- 三处实现（`src/harness/ai_browser.py`、`web/js/harness/ai-browser.js`、
  `electron/main.js` 的「AI 浏览器」段）注释里的实测约束不许违反；**别因为
  官方文档的描述就撤掉某个开关**——要动先复测。
- 端到端验证走隔离环境（独立 CDP 口 `FC_CDP_PORT` + 独立 userData +
  `FC_STATE_DIR`），**不得连真实壳的 9222**；会写盘的场景前必须有隔离闸门——
  后端自报的路径、接口给出的目录、壳自报的目录三处都在沙箱内才触发。
- **用法说明随工具走，不写在这里**：完整用法是内置技能 `fc-ai-browser`。

## 文档面板自动打开
- **AI 在工具内生成或修改了文档，右侧文档面板必须自动打开**：由工具自己做，
  **不靠提示词、常驻、没有开关**；**不许改回「请 AI 记得打开」的措辞，不许把
  铁律收窄成「多页 / 多轮才适用」**。守卫 `tests/test_doc_watch.py`、
  `tests/test_doc_live_view.py`。
- 自动打开的类型：办公文档、图片、md；面板渲染不了的与纯文本类（txt / json）
  **一律不自动打开**。加一种类型先想它属不属于这两类。
- 「认哪些扩展名」是几份手写名单：加一种类型几处一起改（名单见《实现说明》）。
  守卫 `tests/test_doc_anchor.py`。
- **用户主目录及其上级不做目录扫描**：会话目录落在那里时只认工具调用里点名
  的路径。
- 打开请求带版本号与会话号，worker 与单进程两条分流都要带。
- 面板里已是这一份且没变时不动它（AI 定位过的页面不许被打回第 1 页）。这条
  判定靠前端上报的视图状态：分屏面板里激活的那一份被关掉时要上报空视图，不在
  页面上的实例不上报。
- 同一版不重开；一个回合出过多份只留最新一份；办公文档与 md 优先于质检图。

## 惯例
- 提交号 aNNN 递增。用户拍板怎么写进代码注释，见「代码注释」。
- 纪律的来历、实现细节、设计结论一律写《实现说明》或对应的设计文档，不往
  本文件加。
