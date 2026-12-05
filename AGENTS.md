# AGENTS.md —— 本工程 AI 会话约束与速览

本文件只写规范、纪律与必须知道的铁律，不记工程往事：日期、提交号、事故与
审计的经过、实验数据、修复历史、实现说明一律不写——那些看代码或提交信息。

## 权限铁律

### 绝对禁止
- **打包/构建**：不执行 `打包.bat` / `python src/build.py` / PyInstaller /
  electron-builder / `npm install` 等任何构建、安装链。AI 只改代码；构建验证一律
  由用户本人执行，有问题用户会反馈。
- **git push**：任何形式的推送一律禁止，也不碰 remote 配置。
- **批量纳入**：永久禁用 `git add .` / `git add -A` / `git commit -a`；即使获准
  提交，也只逐文件点名。
- **提交他人改动**：仓库存在并行会话改动的可能——不属于本会话的改动一律不碰；
  同文件混入他人改动时报用户裁定。
- **在 C 盘跑测试**：测试产生的一切（仓库副本、沙箱、探针脚本、临时文件、缓存、
  日志）不得落在 C 盘——系统临时目录、用户目录都不行。项目的测试自隔离默认落
  工程内 `.temp\`；要另指位置用 `FC_TEST_TMP`，或直接放 `D:\AI_PROJECT\test\`。
  **光把副本换个目录不够**：测试自己还会往系统临时目录写沙箱和临时文件，必须
  让被测进程自报 `FC_STATE_DIR` 与 `tempfile.gettempdir()` 来证明。给子代理派
  测试任务时把落盘位置写死。
- **未证明隔离生效，不得运行任何会写盘/删盘的验证**：
  1. 先弄清被测代码**实际**从哪读路径。本项目已知事实：`APP_DIR`/默认数据目录 =
     被导入的 `app_state.py` 所在的项目根，**不读环境变量**（要隔离就把 `src`
     拷进沙箱再从那里导入）；NSIS 的 `$APPDATA`、`$INSTDIR` 也不读环境变量。
  2. 隔离是否生效，要由**被测进程自己**报告它看到的路径来证明，不能看启动器/
     包装脚本里的变量。自检不通过立即中止。
  3. 「数据没变」的结论必须来自**先自检过会变化**的比对函数（拿两个已知不同的
     东西比一次，确认它报不同）。
  4. 「没出事」≠「被挡住」。结果异常时先排除最坏可能（确实动了真实数据），
     不要先归因于测试脚手架。

### 需用户明确指示才做
- git commit（走下方 aNNN 提交协议）
- 版本号变更（`src/core/version.py` 等版本语义文件）
- 删除 / 整体重写既有文件（常规改代码除外）
- 砍功能 / 降需求（修 bug 不能顺手砍功能）

### 可自主做
- 读代码、搜索、分析、只读诊断（`git status|log|diff`、tasklist、curl 探活、
  `py_compile` 语法检查）
- 修改源码修复问题——改动只留工作区，绝不顺手提交
- 验证性启动应用、清理自己拉起的进程（先说明）；重打包前需关闭运行中实例这类
  操作只提醒用户，不代杀，除非用户明确让做

### 禁止操作用户窗口（事故级）
**绝对禁止 `SetWindowPos(HWND_TOPMOST)`、`ShowWindow(SW_MAXIMIZE)` 等任何改变
用户窗口层级/尺寸/焦点状态的 Win32 调用。**
1. **不得置顶**。需要窗口可见时只提醒用户「请把工具窗口点到前面」（或
   `SetForegroundWindow` 单次聚焦后立即失效，也不做层级的永久改动）。
2. **不得最大化/改尺寸**。窗口几何归用户。
3. 因调试确实必须临时改窗口状态时（极少数）：改完**必须**在同一个工具调用
   序列里撤销，并在回复里明说「已撤销」——不能留到下一轮。
4. 判断「窗口是否可见」用 `document.visibilityState` 读，**不要**靠改窗口状态去
   试探。不可见就如实报告「需要你点一下工具窗口」，让用户决定。

### 操作工具界面的唯一合法通道（CDP 铁律）
**永远不允许直接操作工具本体。任何 CDP 操作都必须用 AI 浏览器完成。**
- **不得裸连 CDP**：禁止 `find_page_target` / `find_cdp` / `CdpSession` /
  `Runtime.evaluate` 等一切直连 9222 的脚本手段。`src/harness/devtools_cdp.py`
  的调用方白名单**只放行 `src.harness.ai_browser`**，随手写的脚本第一次调用就报
  「禁止裸连 CDP」。唯一例外是 `tests/` 里跑在隔离 CDP 口（`FC_CDP_PORT`）上的
  契约测试。
- **`devtools_*` 没有 `target` 参数**：五个工具都只是 `browser_*` 的同义词。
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
5. 提交即止、不 push，把提交号报给用户
6. **一个提交号装完一次授权的全部内容**。同批还有未入库的配套产物（报告、
   文档、截图等）时先收齐再一起提交；补交走 `--amend` 合进同一号，不新开号。

## 语言铁律
- 思考过程和回复全部用中文；代码、命令、专有名词可保留英文原文。

## UI 禁 emoji 铁律
- 前端控制台**渲染到界面的文本**绝对禁止彩色 emoji（⚠❌✅🟢 等）。
- 图标一律用 ICO16 SVG 图标库（`web/js/core/icons.js`，如 ICO16.robot/search/trash）；
  不适合图标的用纯文字。
- 边界：✓ ✗ ⟳ ▾ 等单色文本字形是工程既有风格，允许；代码注释不受限。

## CodeGraph
- 仓库根有 `.codegraph/` 时，优先用 `codegraph explore "<符号/问题>"`
  （或 MCP `codegraph_explore`），先于 grep/find。

## 技能指路
- **改了 `web/` 下任何代码（js/css/html）、要在真实界面验证效果时**，用 AI
  浏览器（见 CDP 铁律）；步骤与坑见内置技能 `fc-ai-browser`（源码
  `skills/ai-browser/SKILL.md`，工具内开过一次 AI 会话后同步到
  `~/.claude/skills/`）。
- 其它常用 skill：`code-review`（评审改动）、`doc-coauthoring`（写设计文档）、
  `data-analysis`（分析数据）、`find-skills`（找有没有现成的）。
- 技能仓库入口是工具内的「技能仓库」按钮（设置里的 `skills.sh` 集成），装的
  技能落在 `~/.claude/skills/`，所有项目的会话共享。

## 工程速览

### 形态与入口
- Electron 壳是**唯一入口**：单实例锁 / 文件关联 / 窗口语义全归壳；后端 exe 只是
  sidecar，由壳以 `--headless` 拉起。
- 源码开发：根目录 `run.bat`（唯一启动入口）。
- 打包入口只有 `打包.bat`（选 `1=正式包 / 2=调试包 / 3=对外发布版本`）。**AI 不执行**。
  用户要去
  打包时：先把本会话手上的改动做完、验证完；**打包期间不要改源码**（makensis
  要等整条链跑完才读 `installer.nsh`，中途改会让构建读到半截版本）。重打包前需
  关闭运行中的实例（PyInstaller 要删重建 dist 目录）——只提醒用户，不代杀。

### 状态布局（不再改——不要加兼容）
- **config.json 永远在 `工具目录\data\config.json`**（源码=项目根\data；安装版
  =exe 旁\data；隔离态=`FC_STATE_DIR\data`）。它是「数据迁到了哪」的唯一记录者，
  所以自己不跟着数据走。不从任何别处读/搬；**没有指针文件、不看历史位置、
  不做兼容**。没有它就空配置起步。
- **数据目录 = config 里记的 `data_dir`（若那个目录存在），否则 `工具目录\data`**。
  实现三步：`_anchor_dir()`（锚点）→ `_selfheal_cfg()`（读 config + 自愈）→
  `_resolve_data_dir()`。
- **config 的备份与本体在一起**：`config.json.bak`（每次保存滚动留底）+
  `工具目录\data\data_backup\config.json`（cred_mirror 镜像）。坏了按 `.bak` →
  镜像 的顺序自动恢复并落盘；都救不了就以空配置起步，坏件留证
  （`.bad-<时间>`）。
- **数据迁移**（设置里改数据目录，`res/data_routes.py 的 _do_data_dir_migrate`）：用户数据全量
  拷到新目录，config 的 `data_dir` 改成新目录；config 本体与备份**不随迁**。旧
  目录就是工具目录 data 时（第一次迁移）**逐项删、config 相关一律留着**，绝不
  整个 rmtree。
- `%APPDATA%\frontend-console-shell\backend\`（锚点，`st.HOME_DIR`）只放
  `endpoint.json`（服务发现，每轮重写）与崩溃取证日志。壳的缓存在
  `%APPDATA%\前端控制台\`。
- 新代码一律用 `st.TOOL_DATA_DIR`（config 的家）/ `st.CONFIG_FILE` / `st.DATA_DIR`
  （数据目录）/ `st.HOME_DIR`（锚点），禁止自己拼路径。

### 测试自隔离（`app_state._fc_test_isolation`，导入期最先执行）
- 以 `python tests/xxx.py` 或 pytest 运行时，`FC_STATE_DIR` 自动指到工程内的
  `.temp\fc_test_state_<进程号>`——锚点、默认数据目录、旧目录、config 全部落沙箱；
  `tempfile` 与 `TMPDIR`/`TEMP`/`TMP` 一并钉进 `.temp\`，所以测试自己起的子进程、
  pytest 的 `tmp_path` 也不去 C 盘。要放别处（如 `D:\AI_PROJECT\test\`）设环境变量
  `FC_TEST_TMP=<目录>`；`.temp\` 建不出来就报错停下，**绝不回退系统临时目录**
  （指进系统临时目录也会被拒绝）。
- 沙箱与 `tmp_<进程号>` 退出即清（进程被强杀时会残留）；`tmp\` 常驻，给还活着
  的子进程用。`.temp\` 已被 `.gitignore` 忽略，可随时整个删除。回归测试
  `tests/test_fc_test_isolation.py`。
- **边界**：测试文件自己不导入 app_state、却用 `python -c` 起子进程时，子进程认
  不出测试身份，会碰真实的 `%APPDATA%`——这类测试必须在文件顶部显式
  `os.environ["FC_TEST_CHILD"] = "1"`（见 `tests/test_harness_version.py`）。
  **隔离是否成立不能靠机制推定，要由子进程自报路径来验证。**
- **隔离管不到的路径，测试自己兜住**：经 `expanduser` 找用户目录的，把 `USERPROFILE`
  指进沙箱；会拉起用户本机外部命令的（`claude --version`、`claude mcp list` 会启动
  用户的 claude 与 MCP 服务器）、会联网的、会敲本机固定端口的（ping 到用户真实运行
  中的代理），冒烟与**收集期**一律对处理函数打桩、不真跑（见 `tests/test_route_smoke.py`
  的 `/mcp_list`）；探活类清单对这类接口登记「不探」并写明原因，登记过期必须报
  （见 `tests/helpers/role_runner.py` 的 `PROBE_SKIP`）。按环境变量直拼的用户目录
  （`APPDATA` / `LOCALAPPDATA`，测试隔离不改它们）同理：顺着它去读用户机器的探测链，
  触发 / 对照前截断——结果不许取决于这台机器装了什么，更不许顺着它去写配置（见
  `tests/helpers/role_triggers.py` 的 `_x_codegraph`）。
- **角色子进程不拉起任何外部命令、不联网**（入口导入期、探活、行为触发都不行）：
  `tests/helpers/role_child.py` 装着两道闸门（外部命令：`Popen` / `os.system` /
  `os.spawn*` / `os.startfile` / `_winapi.CreateProcess`；网络：`connect` / `sendto` /
  `create_connection` / `getaddrinfo` / `gethost*`）——拦下即红并报出调用现场，**闸门
  自检不通过时「清单为空」不算结论**；自检要把每个入口都试一遍，不在自检清单里的入口
  等于不设防。导入全部模块的子进程（`tests/helpers/import_all_child.py`）装同一套。
  「只读接口」不等于不执行外部命令、不等于不联网：`/api/resources/status` 只读，却真跑
  `git --version` 与 `claude.exe --version`；`/api/update_server/status` 只读，却对外网
  地址做一次 connect。所以往 `PROBES` 或触发器里加东西之前，先把它调用链上的外部命令
  与网络调用过一遍；要么打桩，要么登记（`NO_EXEC` / `KNOWN_EXTERNAL`；后者在入口期
  无条件发生，不许过期）。被测进程里的空结果（「没出事」「清单为空」）先问一句：报它
  的那个机制，自己证明过会报吗？
- **探活先审后探**：默认只探基线 `tests/route_probe_baseline.json` 里已有的只读接口
  （= 登记时审过调用链的）。新出现的只读接口由 `tests/test_role_routes.py` 的 R8 报出来、
  **不探**——闸门只拦「起新进程」与网络连接，拦不住写注册表、按 `%APPDATA%` 铺文件。
  审过调用链之后设 `FC_UPDATE_ROUTE_PROBES=1` 跑一轮探它并把状态码写进基线；不过就
  登记 `PROBE_SKIP` 并写明原因。
- **起角色子进程用 `tests/helpers/role_runner.py`，不要自带启动器**：它剥掉
  `FC_STATE_DIR` 与壳注入的实例身份变量。`app_state` 的测试隔离对「已设的
  `FC_STATE_DIR`」尊重不改，子进程一继承就与 pytest 父进程、与彼此共用数据目录，而
  自报检查（在沙箱内、不在 C 盘）照样通过、不报错——每个子进程必须分到自己的
  `fc_test_state_<进程号>`。它还把 `USERPROFILE` / `HOME` 指进沙箱（`expanduser` 不受
  测试隔离管）、不弹控制台窗口。
- **子进程自报的路径要齐**：状态目录、临时目录、数据目录、锚点、`config.json`、
  `expanduser("~")` 六项缺一不可（`role_runner.SELF_REPORTED`），每一项都落在沙箱内、
  不在 C 盘；「在沙箱内」两边先 realpath 再比。
- **沙箱变异的改写与还原走 `role_runner.write_back`**，不裸写：刚写完的文件可能正被
  安全软件扫描。还原写不回去的记进 `POISONED`，之后 `run(src_root=…)` 一见这份副本就
  拒绝出结论——留在坏状态的自变异，会让后面的用例全在跑改坏的代码。
- **行为登记表（`tests/helpers/role_behavior.py` 的 `REG`）的 `caller`** 只能是依赖点
  函数里嵌套定义的函数（依赖点返回闭包时用）：静态核对，不许拿它放水。
- **让子进程从沙箱副本导入 app_state 时，副本不能放在父进程的 `tmp_<进程号>`
  之下**：子进程继承的 TMPDIR 正指向那里，副本里的 `_fc_test_scratch_root()` 把
  「此刻的 `tempfile.gettempdir()`」当系统临时目录做比对，副本工程自己的 `.temp`
  落在其下就被判成「测试落盘目录在系统临时目录里」而拒绝启动。放到与它平级的
  位置（见 `tests/helpers/role_runner.py` 的 `make_workdir`）。

### 发布与安装包
- 安装包是**唯一发布物**：升级 zip 已退役，`_publish()` 打 zip 已删，
  `tests/test_debug_caps.py` 钉着不许回潮。`打包.bat` 出
  `dist\electron_setup\前端控制台-Setup-<版本>.exe`，`build.py --publish` 把它发布
  到 `dist\releases\`（清单 `manifest.json`）。
- **发布说明放 `docs/release-notes/notes-v<版本>.md`**：`build.py --publish` 读对应
  版本的这份写进 manifest，`update_server` 的门户更新日志也从这里读。打包只
  读取、不覆盖——手动维护归档。
- 调试包（`打包.bat` 选 2）出的是**安装包**
  `dist\electron_setup_debug\前端控制台调试版-Setup-*.exe`（配置
  `electron/electron-builder.debug.json`），与正式版同一 NSIS 流程；唯一区别是
  后端 `_internal\src\` 是明文 .py（正式版是 Cython pyd）。行为与正式版逐字节
  一致。不进 releases 分发流。
- 对外发布版本（`打包.bat` 选 3）：正式包的加密管线，裁掉纯内网功能，出
  `dist\electron_setup_public\前端控制台对外版-Setup-*.exe`（后端在
  `dist\前端控制台_public\`，配置 `electron/electron-builder.public.json`）；不进
  releases、不出资源包；安装身份与内部版相同，同机互斥。
- **发行版开关只在一处声明**（`tools/editions.py`：裁哪些域与散文件、帮助手册剔哪些
  章节 / 替换哪些措辞、对外版守卫查哪些标识）。`FC_EDITION` 只有打包脚本设，**运行时
  不读它**——包里有没有一个功能域看目录在不在（`registry.expected_plugins()`、前端
  `OPTIONAL_MODULES`）。新增可裁剪域要同步 `trim_domains` / `registry.TRIMMABLE_PLUGINS`
  / `OPTIONAL_MODULES` 三处。**对外版零残留**：包里工程自己的文件不许有任何内网标识，
  没有登记放行的口子——内网的东西要么挪进被裁的域，要么由域在运行时登记（底座只留
  登记接口），要么换成对外可用的通用缺省；手册里「内网 / SSO / 额度」这类只在内网才
  说得通的词也不许剩。小写的代号 `lanzi` 是开关自身的接线，只许出现在接线处（能力表
  的键、接口前缀、可裁剪域清单、可选模块清单），代码与注释里不得再写。同一道守卫的
  源码树预演在全量测试里跑，壳的源码按对应发行版的打包配置 `files` 清单一起扫
  （`test_trim_internal_features`）；真包在 `build.py` 打包时跑，壳的 asar 由 `打包.bat`
  的 internal 目录守卫把着（内部版必须带 `electron/internal/`，对外版必须不带）。
- **客户端在线升级**（`src/sys/updater.py`，两段式：只提示有新版 → 用户点「下载
  更新」→ 用户点「重启以更新」）的硬规矩：
  - **顺序是关键**：壳必须先走完优雅退出链（后端关串口、停 worker，Job Object
    收割全部子进程），**再拉起安装器**——安装器约 1.3 秒后就会结束还在跑的
    实例，先拉起会截断清理链。
  - **安装向导必须用户可见**：不传静默开关。
  - 只对正式安装包开放（`install_mode()`）：调试版与正式版安装身份相同、升级会
    被正式版覆盖，禁用；源码形态无意义。前端 `web/js/sys/updater-ui.js` 与
    `web/js/sys/settings.js` 共用导出 `FC_UPDATE`。
  - 实测硬约束：安装器 `$INSTDIR` 取自注册表 `InstallLocation`（装在非默认目录
    也会装回去）；不要传 `/allusers`（触发提权）；`/D=` 必须最后且不加引号；
    安装器会把自己复制到
    `%LOCALAPPDATA%\frontend-console-shell-updater\installer.exe`，下载的包别放那。

### 安装器（`electron/build/installer.nsh`）
- **数据保障**：升级/卸载一律保留用户数据目录与离线资源包（`customRemoveFiles`
  接管内置的删光，只保 `resources\backend\data\` 与 `offline_runtime\`）；卸载向导
  的勾选项决定去留，缺省与静默/升级一律保留。
- **安装目录规则一句话：升级原地覆盖，其余一律进产品名子目录。**
- 实现与实测事实全在该文件的注释里（数据保障、目录规则与默认位置的两道守卫、
  `-WX` 下的 warning 6001 / 6010、过程显示），改它之前先读；文件必须保持 UTF-8
  带 BOM；守卫 `tests/test_installer_dir_rule.py`。

### vendor 目录布局
- `vendor/` 只放子目录，**根下不放散落文件**。新加第三方库一律建 `vendor/<库名>/`。
- 改已有库的路径时必须同步五处（漏一处就是静默失效）：`web/index.html` 的
  script/link、`web/screenshot.html`、`src/editor/nav_index.py` 的 `RG_EXE`、
  `src/editor/tree_search.py` 的 `RG_EXE`、`tests/test_editor_binary.py`。
  **特别当心 `editor/nav_index.py`**：它曾用「`ctags/` 的上一级就是 vendor」的隐式
  布局假设拼 rg 路径——挪目录后不报错、只静默返回空结果。

### 后端模块化布局
`src/` 根只剩组装根 `app_state.py`（底座，路径公式按 `__file__` 两层上溯、测试
钉死，不许挪）、入口 `main.py` / `server.py` / `worker_app.py`、`build.py`；其余
全在 11 个域子包里：`core` `term` `net` `vcs` `doc` `editor` `res` `sys` `harness`
`lanzi` `eventlog`（**不设 `claude/` 域**，原 Claude 接入的模块在 `harness`）。归属
清单见 `docs/计划_全盘模块化与功能分目录_2026-12-02.md` 的 3.1。每域三件套：
`__init__.py` **只放说明**（registry.discover 在每个进程里都会执行它）、
`plugin.py`（纯声明：`Plugin` + `EXPORTS`）、域内模块。

**硬规矩**：
- 新代码一律写绝对导入 `from src.<域>.<模块> import X`；域内互引可用相对导入。
  **指向 src 根的 `from . import X` / `from ..X import` 搬进子包后会错位。**
- 跨域只能导入目标域 `plugin.py` 的 `EXPORTS` 里列出的子模块；`src/core/` 不得
  依赖任何业务域。守卫：`tests/test_no_deep_import.py`（含变异自检）。
- **域间调用走能力表**（`src/core/capability.py`，键 `"域/子模块"`）：可选依赖在
  函数 / 方法体内 `lookup`（查不到返回 None，调用点自己降级）或 `require`（查不到
  抛 `CapabilityMissing`），不再写 `from src.<别域> import`——那是编译期绑定，删
  不掉对方的目录。必要依赖（缺了对方本域就无法工作）才保留顶层 import 并写
  `requires`。
- 能力 = 域对外导出的一个子模块（`Plugin.provides ⊆ EXPORTS`）；查表的名字必须是
  字面量且在某个插件的 `provides` 里；模块顶层不许查表。
- **能力表按进程隔离**（主进程 / worker 各一张）：查表点会跑在哪个进程看**调用
  链**，不看文件归属。跨进程的按需依赖（如 worker 会调到主进程侧域的模块）保留
  函数内直接 import + `try/except ImportError`，不走能力表。pytest 进程不挂插件，
  能力表由 `tests/conftest.py` 的 `real_capabilities` 夹具补齐（不分进程）；验
  worker 形态用 `capability_table` 换副本后只登记 worker 的插件。
- 蓝图**只能**经 `src/core/registry.py` 挂载（在域的 `plugin.py` 里声明
  `"模块路径:属性名"` 字符串，不要 import 蓝图对象——discover 会把它拖进每个
  进程）。`server.py` / `worker_app.py` 里不许手写 `register_blueprint`。
  `plugin.py` 顶层零域内导入；新接入一个域要同步 `registry.KNOWN_PLUGINS`（发行版
  可裁剪的域登记在 `registry.TRIMMABLE_PLUGINS`，不进这份必有清单）。
- **底座不认识可裁剪的域**：域自己的东西由域登记、底座只认登记——启动后置钩子
  `registry.register_boot_hook`（钩子自己判该不该在当前进程跑）、数据目录迁移补绑
  `app_state.register_data_dir_rebind`、数据文件名清单 `src/<域>/data_files.json`
  （`app_state.domain_data_files`，凭据镜像与旧数据目录判定读它；清单文件要进 spec
  的 datas 且「源文件在才带」）。组装根与别的域不许按域名写启动、补绑、文件名。
- **组装根（`server.py` / `worker_app.py` / `main.py`）不直接 import 业务域**：模块
  顶层一条都不许有（`if __name__ == "__main__":` 与顶层 `if not CLAUDE_OFFLOAD:`
  两块除外）；其余位置的逐条登记在 `tests/assembly_roots_baseline.json` 并在
  `_notes` 里写明原因，只许缩小。同进程可达的在函数体内走能力表；单进程形态专属
  的放那个 inline 块（能力表按进程隔离，函数内查表会被判成 offload 主进程里查
  不到）；跨进程的按需依赖与入口分派保留直接 import。
- 一个域混多个进程角色就按角色拆插件（`net` 拆 `net` / `claude-proxy`；`harness`
  拆 `harness` / `harness-browser` / `harness-config`），靠
  `process="main"|"worker"|"both"` 过滤；挂载先后有真实依赖用 `requires`，无依赖
  但先后固定用 `order`（harness 是 0，其余默认 100）。
- `harness/` 里有 13 个**主进程侧**模块（以 `tests/helpers/import_all_child.py` 的
  `HOST_SIDE` 为准）；其余 harness / lanzi 模块只在 worker。
- `lanzi` 与 `harness` 互相延迟依赖：`lanzi/bot.py` 对 harness 的导入**必须留在
  函数内**（顶层导入会把两个域焊成强连通分量）。
- `_EXCLUDE`（`tools/cythonize_build.py`）按**纯文件名**排除：子包里别新建
  `main.py` / `update_server.py` / `build.py` / `secure_boot.py`。
- 常驻守卫：`test_core_plugin` / `test_plugin_contract` / `test_backend_import_all`
  / `test_import_targets_exist` / `test_capability` / `test_server_is_pure_assembly`
  （组装根对业务域的直接 import：模块顶层零，其余与基线逐条一致、每条有原因）
  / `test_role_smoke`（在真实进程
  角色里走真实入口：插件 / 能力表 / 蓝图恰好等于声明——pytest 进程是全集形态，
  盖不住进程错配）/ `test_role_routes`（一条 URL 恰好由哪个进程提供：main / worker /
  inline 的规则集合、前端改写清单 ↔ 后端重定向清单、路由清单快照与只读接口探活
  基线）/ `test_role_behavior`（查表点在它可能执行的每个进程里查得到且调得动；跨进程
  直接依赖点逐处在真实进程里触发——登记表在 `tests/helpers/role_behavior.py` 的 `REG`，
  与扫描结果双向对上）/ `test_role_degrade`（移走一个域：入口、插件 / 能力 / 蓝图、
  加载错误、规则、探活恰好等于声明减去该域与级联；登记的降级预期在目标域缺失的真实
  进程里成立——入口崩溃与手写路由 500 两类登记转绿即报过期）。改动导入路径、插件声明
  （`process` / `provides` / 蓝图）、组装根、任何路由、**或任何函数内的域间直接
  import / 查表点**后十个都要绿；路由是有意
  增删 / 改名时快照与基线要显式更新（环境变量入口，见 `tests/test_role_routes.py`）；
  新增一处跨进程直接依赖时在 `REG` 补一条触发方式与降级预期（`lack`），否则
  `test_role_behavior` / `test_role_degrade` 报未登记。

### 前端模块化布局
`web/js` 全部是真 ES module、**单入口** `web/js/main.js`（index.html 只剩两个
web/js 标签：head 里同步 classic 的 `workerbase.js` + `main.js`），**模块导出不上
window**，跨文件引用一律静态 import / export。目录：根只剩 `init.js main.js
regress.js workerbase.js`，其余按功能域（与后端同名同义）——`core`（util icons
theme skin a11y win-controls tabs dialog file-open backend-log ctx-menu sense shell）、
`editor`、`vcs`、`net`（含 downloads）、`term`（含 replay history search analyze
sidebar）、`doc`（office-engine office-viewer + `view/`）、`res`、`sys`（settings
updater-ui）、`tools`（bit-calc）、`harness`、`lanzi`。

**新代码硬规矩**：
- 跨文件用的名字必须真 export、真 import。**不许** `window.X =`、`window['X']`、
  `_g('X')`；共享的可变状态写入经定义方导出的 `set_xxx(v)`（import 绑定只读）。
  排障入口（`__v4dbg`、`__fcDiag` 等）也是模块导出，不上 window。
- 后端 SSE 指令的分派在 `core/sense.js`（指令总线）：各域在自己模块里
  `onUiAction` / `onStreamKind` / `onUiRequest` 登记，不在总线里写 if 链（core 不得
  依赖业务域）。**判据不许放宽**：带 `kind` 的帧才是指令；只有 `kind==='ui_action'`
  才按 action 查表；要回传的请求类指令登记到 `onUiRequest`（判据 `req_id`）。前端
  自己发的请求走 `dispatchUi({action, …})`。
- 壳能力只经 `core/shell.js`（`shell.available` / `shell.has(name)` / `shell.xxx(...)`，
  无壳安全空转）。**不裸摸 `window.fcShell`**，访问形态只有 `shell.xxx`。
- tab 类型注册表（`core/tabs.js`）是「按 tab 类型分派」的唯一出口：
  `registerTabKind` / `extendTabKind` / `tabKindApi`。**扩展的 kind 必须有宿主
  登记**——没有就永远滞留、取到 null、打开那类文件时抛 TypeError。
- **发行版可裁剪的功能模块不静态 import**：纯内网的功能（现为 `lanzi` 域）对外
  发行版要整体裁掉。入口 `web/js/main.js` 把它列进 `OPTIONAL_MODULES` 动态加载
  （目录在就加载、不在就跳过），别的模块不得静态 import 它的文件；界面上属于它的
  东西由它在模块求值时经登记接口放进来，核心不写它的文案、不按模块名判断显不显示：
  页签分组 `registerTabGroup`（`core/tabs.js`，连带排序桶）、类型分派 `registerTabKind`、
  harness 侧栏槽位 `addSideExtras`、技能中文说明 `registerSkillZh`、常见问题
  `addFaqItem`。它的样式放 `web/style/<域>.css`（index.html 不引用，由域模块运行时
  补 link）并列入 `trim_files`；壳的扩展放 `electron/internal/`。后端取它只走能力表；
  打包清单对它的文件写「源文件在才带」。`tests/test_trim_internal_features.py` 钉着
  （发行版开关见「发布与安装包」）。
- **不许顶层 await**：整张图会互相等待、没有任何模块体被执行、**没有任何异常**。
  懒加载写 `import('./x.js').then(...)`，调用方判方法存在。
- 模块顶层（求值期）不要取用别的模块的 const/let 导出：环上被依赖方先求值时它
  还在 TDZ（`typeof` 也是抛）。顶层只做登记与 DOM 布线，取值放进函数。域间环
  基线 2 组（editor↔term、doc↔harness↔net）只许缩小；文件级环只许 harness 内部
  那一簇——判定看**整个环**的域集合（`js_graph.cycle_domains`）。
- **单入口的容错面**：任一模块加载失败或求值期抛错，整页不可操作。`index.html`
  的自愈脚本带 cache-bust 重载一次，仍失败时给出 `#fcBootError` 与「再试一次」。
  启动壳的 uiOk 兜底从 load 起算 3 秒，不能从脚本开始执行起算。
- 探针的就绪等待上限 30 秒是等待上限、不是性能断言。

### 守卫、工具与回归脚本
- **结构变了都要重跑这些工具，否则快照守卫会红**：
  `node tools/js-tooling/run.mjs analyze`（模块图体检，AST 级）/ `lint` / `test` /
  `regress`（生成回归受控入口）/ `shell` / `guards`；`python tools/js_dep_graph.py`、
  `js_script_manifest.py`、`js_collect_globals.py`、`check_graph.py --update-baseline`
  刷新 `tests/js/` 下的快照。常驻守卫：`test_module_exports` / `test_js_tooling` /
  `test_shell_bridge` / `test_ui_action_contract` / `test_guard_meta`。
- **写守卫的纪律**：
  - **变异自检一律在沙箱副本上做**（把 web/、src/ 的 .py 拷进工程内 `.temp`，工具
    经 `FC_FE_ROOT` 指过去）——不就地改真实源码再还原。
  - **守卫不改它看守的对象**：比快照用工具的 `--check`，不调 `main()` 重新生成。
  - 空结果必须变异自检：守卫要拿一个已知该报的坏样本证明它会报——「没抛、没有
    错误项」也是空结果。
  - 扫源码的守卫：读文件用 `utf-8-sig`（仓库里有带 BOM 的 .py），**解析失败必须
    报、不许静默跳过**——跳过等于那个文件完全不设防。
- **分析器的口径**（写前端代码或改分析器前必知）：
  - 「模块导出不上 window」认全部写法（`window` / `globalThis` / 别名 /
    `Object.assign` / `defineProperty` / `Reflect.set` / 变量键 / 解构…），**读**
    `window.<导出名>` 也报。带 `id` 的元素自动成为 window 的命名属性——`tabs` /
    `portList` / `termArea` 三个导出与元素 id 同名。`js_graph.WINDOW_WRITE_NAMES`
    **不许写进 tests/regression/ 下**（回归名单生成器会把那里的字符串字面量当成
    取用）。
  - 壳桥：`shell.X` / `shell.has('X')` / 桥对象别名 / `screenshot.html` 里的
    `fcShell.X` 都对照 preload 两侧。
  - 跨语言指令契约（`tests/test_ui_action_contract.py`）：后端推的 action / kind
    与前端登记必须双向对上；判不了的推送（action 运行期拼）**不许有**。新增 /
    改名一个 action 而另一边没跟上，这里是唯一会报的地方。
  - 形状已知的导出对象上 `X.foo` 的 foo 必须存在（`memberRefs`）。
- **回归脚本**：L1/L2/L3 取用的界面函数名由 `web/js/regress.js` 挂回 window
  （**只在 `?regression=1` 的回归页加载**，名单由 `run.mjs regress` 生成：回归
  脚本的取用 ∩ 模块导出名，`window.X` 字面与裸名调用都扫）。生成器的取用只在
  字符串字面量里找——docstring、`#` 注释里写到 `window.tabs` 不算。页面就绪
  判据 `boot_probe.READY`。
- **L1/L2/L3 会连正在运行的应用后端，只由用户发起**；AI 会话能跑的是冷启动探针
  `python tests/regression/boot_probe.py` 与 L0。
- Windows 上对**刚写完的文件、刚解出或下载完的目录**做改名 / 替换，一律走带上界
  重试的封装：`app_state.replace_retry(src, dst, budget=…)`（目录换位传
  `op=os.rename`；res 域可用 `res_install._rename_wait`；不引用 app_state 的脚本自带
  一份），**不许裸调 `os.rename` / `os.replace`**——安全软件扫描期间报 WinError 5，
  一次失败就放弃会静默丢掉那一次保存 / 落位。请求线程里的保存把预算给短（目标被
  用户用别的程序长期打开时应该尽快报错）。守卫 `tests/test_no_bare_rename.py`（基线
  只许缩小）。

### AI 浏览器
AI 用 CDP 操作网页时，页面显示在 AI 会话右侧分屏（光标 + 点击涟漪 + 操作状态
条），AI 操作时自动展开，收起后仍可后台运行和截图。三处实现：后端
`src/harness/ai_browser.py`（路由 `/api/ai_browser/*`）、前端
`web/js/harness/ai-browser.js`、壳 `electron/main.js` 的「AI 浏览器」段。
- **常驻功能，没有开关**：不许加回设置项或配置键（`tests/test_ai_browser.py`
  钉着不许回潮）。
- **不许违反的实测约束都写在三处实现的注释里**（后台 / 最小化 / 失焦可用、
  截图的三条路、面板收起不能 `display:none`、视口固定与缩放、`_wake_visible`
  只是兜底），改之前先读；别因为官方文档的描述就撤掉某个开关——要动先复测。
- **端到端验证走隔离环境**（独立 CDP 口 `FC_CDP_PORT` + 独立 userData +
  `FC_STATE_DIR`），**不得连真实壳的 9222**；会写盘的场景前必须有隔离闸门：
  后端自报的各路径、接口给出的目录、壳自己报的目录三处都在沙箱内才触发
  （「在沙箱内」= 是根或在根之下，别拿「数组非空」当判定）。
- **用法说明随工具走，不写在这里**：每条会话的系统提示带一段简介
  （`bridges.ai_browser_bridge_text`），完整用法是内置技能 `skills/ai-browser/`
  （落位 `fc-ai-browser`）。两份文本与 `mcp_server` 的工具清单由
  `tests/test_ai_browser.py` 对照。

### 文档面板自动打开
- **AI 在工具内生成或修改了文档，右侧文档面板必须自动打开**——由工具自己做：
  harness 的文档监视（`src/harness/doc_watch.py`）看会话的工具调用、工具返回与最终回复，
  文件一落盘就经 `doc_tools.open_in_panel` 打开。**不靠提示词、常驻、没有开关**；doc 域
  不在时静默关闭。一个回合出了多份只留最新一份（用户令：一个会话通常只改一份文档、
  出一版、接着改）；最终回复点名的文档一定在面板里；回合里出过办公文档的，图片
  （质检图）不顶走它。
- 引导词（`bridges.doc_bridge_text` 与内置技能）只管工具管不了的那一半——文件什么时候
  写出来。**不许改回「请 AI 记得打开」的措辞，不许把铁律收窄成「多页 / 多轮才适用」**：
  `tests/test_doc_watch.py`、`tests/test_doc_live_view.py` 钉着。
- 认的类型以 `doc_tools.PANEL_EXTS` 为准 = `doc_anchor.EXT_KIND` 减去面板渲染不了的
  `PANEL_UNRENDERED`（旧版 doc / xls / ppt 与 csv：锚点归类认它们，面板显示不了），
  含图片与文本类（md / txt / json）。**自动打开分两档**：交付物类型三级都认；过程
  副产物多的类型（`PANEL_NAMED_ONLY_EXTS`，现为 txt / json）只认 AI 在文本里点过名的，
  目录扫描那一级不认——加新类型先想它属于哪一档。交付物（办公文档与 md）优先于图片和
  仅点名文本：同回合已有交付物落盘之后，质检图、点名的 txt / json 都不顶走面板（回复
  里点名了图片的除外：点名里没有交付物时取其中最新的那一个，是图片才切过来）；同一版
  不重开、只留最新一份（前端 AI 文档标签是单例）。
- **「认哪些扩展名」是几份手写的名单，不从同一份底表派生**：后端 `EXT_KIND` 与
  `split_anchor` 的正则、前端 `anchor.js` 的 `EXT_KIND` 与 `splitAnchor` 的正则、
  `linkify.js` 的 `EXT`，加 `/api/office/read` 的白名单（面板读文件走它，漏了就是
  400）。加一种类型几处一起改；名单一致性守卫在 `tests/test_doc_anchor.py`。
- **打开请求带版本号与会话号**（`doc_store.revision_of` 的 `大小:修改时间毫秒`、`sid`）：
  面板里那一份落后了先重载再回传；不是当前会话的只记到那个会话名下，不动当前面板。
  worker 经内部通道、单进程形态在本进程——**两条分流都要带上会话号**。
- **用户主目录及其上级不做目录扫描**：会话目录落在那里时只认工具调用里点名的路径
  （取不到用户主目录时同样不扫）。扫了会把用户自己的文件当产物打开。
- 面板里已是这一份且没变时自动打开不动它（AI 定位过的页面不许被打回第 1 页）。这条
  判定的依据是 `doc_store` 里那份「面板正显示哪份、哪一版」的视图状态，**它全靠前端
  上报**：分屏面板里激活的那一份被关掉时要上报空视图，不在页面上的实例（后台解析用的
  离屏实例）不上报。动了上报点先想这条判定——状态过期，「已经是这一份」就会把该开的
  挡掉。

### 惯例
- 用户拍板 / 用户令的历史一律写进对应代码的注释；提交号 aNNN 递增。
