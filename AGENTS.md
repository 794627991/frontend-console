# AGENTS.md —— 本工程 AI 会话约束与速览

<!-- 权限铁律（2026-11-23 用户设定，任何会话必须遵守） -->

## 权限铁律

### 绝对禁止
- **打包/构建**：不执行 `打包.bat` / `python src/build.py` /
  PyInstaller / electron-builder / `npm install` 等任何构建、安装链。
  AI 只改代码；构建验证一律由用户本人执行，有问题用户会反馈。
- **git push**：任何形式的推送一律禁止，也不碰 remote 配置。
- **批量纳入**：永久禁用 `git add .` / `git add -A` / `git commit -a`；
  即使获准提交，也只逐文件点名。
- **提交他人改动**：仓库存在并行会话改动的可能——不属于本会话的改动一律
  不碰；同文件混入他人改动时报用户裁定。
- **在 C 盘跑测试**（2026-11-26 用户令「以后不允许放C盘跑任何测试」）：
  测试产生的一切——仓库副本、沙箱、探针脚本、临时文件、缓存、日志——都
  不得落在 C 盘（系统临时目录、用户目录都不行）。项目的测试自隔离默认落
  工程内 `.temp\`（见工程速览）；要另指位置用 `FC_TEST_TMP`，或直接放
  `D:\AI_PROJECT\test\`。**光把副本换个目录不够**：测试自己还会往系统临时
  目录写沙箱和临时文件，必须让被测进程自报 `FC_STATE_DIR` 与
  `tempfile.gettempdir()` 来证明。给子代理派测试任务时把落盘位置写死。
  起因：AI 让子代理把仓库副本导出到系统临时目录做验证，副本里的
  `src\server.py` 被火绒连着隔离。
- **未证明隔离生效，不得运行任何会写盘/删盘的验证**（2026-11-23 事故
  铁律）。起因：AI 跑卸载器实验，以为 `set APPDATA=沙箱` 就能引开 NSIS
  的 `$APPDATA`——实测它走 Windows 已知文件夹接口，**不读环境变量**，
  重定向从第一次起就没生效；同时用的「数据指纹」函数有 bug、永远返回
  一致。两道防护同时失效却都信了，结果删掉了用户真实的锚点配置。
  规则：
  1. 先弄清被测代码**实际**从哪读路径。本项目已知事实：`APP_DIR`/默认
     数据目录 = 被导入的 `app_state.py` 所在的项目根，**不读环境变量**
     （要隔离就把 `src` 拷进沙箱再从那里导入）；NSIS 的 `$APPDATA`、
     `$INSTDIR` 不读环境变量。
  2. 隔离是否生效，要由**被测进程自己**报告它看到的路径来证明，不能看
     启动器/包装脚本里的变量。自检不通过立即中止。
  3. 「数据没变」的结论必须来自**先自检过会变化**的比对函数（拿两个已知
     不同的东西比一次，确认它报不同）。
  4. 「没出事」≠「被挡住」。结果异常时先排除最坏可能（确实动了真实
     数据），不要先归因于测试脚手架。
  5. 运行前后对真实用户目录做指纹，出现差异必须查清来源再继续。

### 需用户明确指示才做
- git commit（走下方 aNNN 提交协议）
- 版本号变更（`src/core/version.py` 等版本语义文件）
- 删除 / 整体重写既有文件（常规改代码除外）

### 可自主做
- 读代码、搜索、分析、只读诊断（`git status|log|diff`、tasklist、
  curl 探活、`py_compile` 语法检查）
- 修改源码修复问题——改动只留工作区，绝不顺手提交
- 验证性启动应用、清理自己拉起的进程（先说明）；重打包前需关闭运行中
  实例这类操作只提醒用户，不代杀，除非用户明确让做

### 禁止操作用户窗口（2026-11-25 用户令，事故级）
**绝对禁止 `SetWindowPos(HWND_TOPMOST)`、`ShowWindow(SW_MAXIMIZE)` 等任何
改变用户窗口层级/尺寸/焦点状态的 Win32 调用。**

起因：AI 为了「让 Chromium 判定页面可见、好截图」反复给自己和工具窗口设
TOPMOST + 最大化，事后有的撤销了、有的没撤——用户被置顶窗口压在下面，
「点开什么都不显示」，连别的软件都看不了，只能强行中断会话。

规则：
1. **不得置顶**。需要窗口可见时只提醒用户「请把工具窗口点到前面」（或
   `SetForegroundWindow` 单次聚焦后立即失效，也不做层级的永久改动）。
2. **不得最大化/改尺寸**。窗口几何归用户。
3. 因调试确实必须临时改窗口状态时（极少数）：改完**必须**在同一个工具调用
   序列里撤销，并在回复里明说「已撤销」——不能留到下一轮。
4. 判断「窗口是否可见」用 `document.visibilityState` 读，**不要**靠改窗口
   状态去试探。不可见就如实报告「需要你点一下工具窗口」，让用户决定。

## aNNN 提交协议（获准提交时逐条执行）
1. `git log --oneline` 查最近提交，取最大 aNNN → 新号 = 最大 + 1
2. `git status` + `git diff` 逐文件核对，确认每处改动确属本会话所为
3. 逐个点名 `git add <自己的文件>`，其余一律不动
4. 提交信息沿用项目格式：`v4.1.0-aNNN 中文摘要`（结论开头风格）
5. 提交即止、不 push，把提交号报给用户
6. **一个提交号装完一次授权的全部内容**（2026-11-26 用户令：能一次提交的
   不要提 2 次，完全没必要占两个号）。同批还有未入库的配套产物（报告、
   文档、截图等）时，先收齐再一起提交；补交走 `--amend` 合进同一号，不新开号。

<!-- 语言铁律（2026-11-03 用户设定，同 ~/.claude/CLAUDE.md） -->

## 语言铁律
- 思考过程和回复全部用中文；代码、命令、专有名词可保留英文原文。

<!-- UI 禁 emoji 铁律（2026-11-05 用户设定，同 ~/.claude/CLAUDE.md） -->

## UI 禁 emoji 铁律
- 前端控制台**渲染到界面的文本**绝对禁止彩色 emoji（⚠❌✅🟢 等）。
- 图标一律用 ICO16 SVG 图标库（`web/js/core/icons.js`，如 ICO16.robot/search/trash）；
  不适合图标的用纯文字。
- 边界：✓ ✗ ⟳ ▾ 等单色文本字形是工程既有风格，允许；代码注释不受限。

## CodeGraph
- 仓库根有 `.codegraph/` 时，优先用 `codegraph explore "<符号/问题>"`
  （或 MCP `codegraph_explore`），先于 grep/find。

## 技能指路（动手前先读对应 skill）

**改了 `web/` 下任何代码（js/css/html），要在真实界面验证效果时——先读
`serial-console-pro` skill 的「验证前端控制台的界面改动」一节。**

那节的核心是铁律与流程：**永远不允许直接操作工具本体，所有 CDP 操作只走
AI 浏览器**；工具界面本身就是 `http://127.0.0.1:<port>/` 网页，用
`browser_navigate` 打开它；`devtools_*` 的 `target` 参数已删除；改完代码先
`location.reload()` 再验证（不重载时 window 上还是旧函数，结论全不成立）；
合成事件测不了 OS 拖放；裸连 CDP 的禁令。不读会重走 2026-11-26 踩过的坑
（AI 拿 `target="app"` 执行 `location.reload()` 重载了用户的工具窗口）。

**为什么写在那里而不是这里**：方法是通用的（任何项目的会话都可能要验证
前端），本工程只是触发场景之一；而 skill 只在命中时加载，不占每个会话的
常驻上下文。

其它常用 skill：`code-review`（评审改动）、`doc-coauthoring`（写设计文档）、
`data-analysis`（分析数据）、`find-skills`（找有没有现成的）。
技能仓库入口是工具内的「技能仓库」按钮（设置里的 `skills.sh` 集成），
装的技能落在 `~/.claude/skills/`，所有项目的会话共享。

<!-- 工程速览（形态与入口，帮助新会话快速对齐） -->

## 工程速览
- **P4（2026-11-22 用户拍板）**：Electron 壳是唯一入口——单实例锁/文件
  关联/窗口语义全归壳；后端 exe 只是 sidecar，由壳以 `--headless` 拉起。
- **状态布局（用户令 2026-11-23 最终版，不再改——不要加兼容）**：
  - **config.json 永远在 `工具目录\data\config.json`**（源码=项目根\data；
    安装版=exe 旁\data；隔离态=`FC_STATE_DIR\data`）。它是「数据迁到了哪」
    的唯一记录者，所以自己不跟着数据走。不从任何别处读/搬；**没有指针文件、
    不看历史位置、不做兼容**。没有它就空配置起步。
  - **数据目录 = config 里记的 `data_dir`（若那个目录存在），否则
    `工具目录\data`**。实现就三步：`_anchor_dir()`（锚点）→
    `_selfheal_cfg()`（读 config + 自愈）→ `_resolve_data_dir()`。
  - **config 的备份与本体在一起**：`config.json.bak`（每次保存滚动留底）+
    `工具目录\data\data_backup\config.json`（cred_mirror 镜像）。坏了按
    `.bak` → 镜像 的顺序自动恢复并落盘；都救不了就以空配置起步，坏件留证
    （`.bad-<时间>`）。`_selfheal_cfg()` / `_mirror_config()`。
  - **数据迁移功能保留**（设置里改数据目录，`server._do_data_dir_migrate`）：
    用户数据全量拷到新目录，config 的 `data_dir` 改成新目录；config 本体与
    备份**不随迁**。旧目录就是工具目录 data 时（第一次迁移）**逐项删、config
    相关一律留着**，绝不整个 rmtree。
  - `%APPDATA%\frontend-console-shell\backend\`（锚点，`st.HOME_DIR`）只放
    `endpoint.json`（服务发现，每轮重写）与崩溃取证日志。壳的缓存在
    `%APPDATA%\前端控制台\`。
  - 新代码一律用 `st.TOOL_DATA_DIR`（config 的家）/ `st.CONFIG_FILE` /
    `st.DATA_DIR`（数据目录）/ `st.HOME_DIR`（锚点），禁止自己拼路径。
- **测试自隔离**（`app_state._fc_test_isolation`，导入期最先执行）：
  以 `python tests/xxx.py` 或 pytest 运行时，app_state 自动把 `FC_STATE_DIR`
  指到工程内的 `.temp\fc_test_state_<进程号>`——锚点、默认数据目录、旧目录、
  config 全部落沙箱（`FC_STATE_DIR` 一个开关管全部路径）；**临时文件一并钉
  进工程内**：`tempfile` 与 `TMPDIR`/`TEMP`/`TMP` 指到 `.temp\` 下，所以
  测试自己起的子进程、pytest 的 `tmp_path` 也不去 C 盘（2026-11-26 用户令：
  不允许在 C 盘跑任何测试）。要放别处（如 `D:\AI_PROJECT\test\`）设环境
  变量 `FC_TEST_TMP=<目录>`；`.temp\` 建不出来就报错停下，**绝不回退系统
  临时目录**（指进系统临时目录也会被拒绝）。沙箱与 `tmp_<进程号>` 退出即清
  （`_fc_test_rmtree`：先关日志句柄和常开文件句柄、去掉只读再删；进程被强杀时
  会残留）；`tmp\` 常驻，给还活着的子进程用。`.temp\` 已被 `.gitignore` 忽略，
  可随时整个删除。正常运行零影响。回归测试 `tests/test_fc_test_isolation.py`。
  **边界（受控实验的实话）**：测试文件**自己不导入 app_state**、却用
  `python -c` 起子进程时，子进程认不出测试身份，会碰真实的 `%APPDATA%`。
  这类测试必须**在文件顶部显式 `os.environ["FC_TEST_CHILD"] = "1"`**
  （见 `tests/test_harness_version.py`）。隔离是否成立不能靠机制推定，
  要由子进程自报路径来验证。
- 源码开发：根目录 `run.bat`（唯一启动入口；Electron 运行时三级兜底）
- **打包入口只有一个（2026-12-02 用户令：两脚本合并，开工选打哪种包）**：
  根目录 `打包.bat` 开头让用户选 `1=正式包 / 2=调试包`（也可 `/release`
  或 `/debug` 参数直接指定，便于无人值守）。两份原脚本已删（`打包_debug.bat`
  退役），逻辑合并进同一份，靠 `goto body_release` / `goto body_debug` 分叉；
  公共前置（找 Python、行尾守卫、npm/Node 检查、electron 首次安装）只写一份。
  `ELECTRON_MIRROR` 在 electron-builder 调用前**无条件**设（原来只在「首次装
  dist」分支里 set，dist 已在时走 GitHub 官方、与镜像下载落在不同缓存键
  ——@electron/get 按下载 URL 目录算 sha256——每换一种形态就重下一份 158MB）。
- 调试包（2026-11-24 用户令，旧 zip 形态退役）：`打包.bat` 选 2 出
  **安装包** `dist\electron_setup_debug\前端控制台调试版-Setup-*.exe`，
  与正式版同一 electron-builder NSIS 流程（配置 `electron/electron-builder.debug.json`，
  顶层扁平无 `build` 包裹）；唯一区别=后端 `_internal\src\` 是明文 .py
  （正式版是 Cython pyd）。data 保全、安装/升级/卸载行为与正式版逐字节一致。
  旧 `dist\前端控制台_debug\electron-shell`+`ico`+`前端控制台_debug-v*.zip`
  构建时自动清理（残留会让后端直启分支误拉旧壳）。调试包不进 releases。
- **正式发布与在线升级都走安装包（2026-12-01 用户令：升级 zip 这个不要，需要
  完全被安装包替换掉）**：`打包.bat` 三步——①后端正包 + 离线资源包 → ②electron-builder
  出 `dist\electron_setup\前端控制台-Setup-<版本>.exe` → ③`build.py --publish` 把安装包
  发布到 `dist\releases\`（清单 `manifest.json` 登记 `format:"setup"` + `sha256`，分版
  说明照旧；顺手清掉旧的升级 zip）。安装包是唯一发布物；`_publish()` 打 zip 已删，
  `tests/test_debug_caps.py` 钉着不许回潮。**发布说明放 `docs/release-notes/notes-v<版本>.md`**
  （2026-12-02 用户令：从 `dist/releases/` 与根目录 `RELEASE_NOTES.md` 一起迁到 docs；
  `build.py --publish` 读对应版本的这份写进 manifest，`update_server` 的门户更新日志
  也从这里读。打包只读取、不覆盖——用户手动维护归档）。调试包不进 releases 分发流。
  `tests/test_debug_caps.py` 钉着不许回潮。调试包不进 releases 分发流。
- **客户端在线升级（`src/sys/updater.py`，参照 ZCode 的两段式）**：检查 → 只提示有新版
  → 用户点「下载更新」（进度、可取消；下到安装目录**同级**的 `<安装目录名>.update\`，
  sha256 校验，写 `update-info.json`，重启后仍认「已下载」）→ 用户点「重启以更新」：
  后端最终校验后起壳的**第二实例**并带 `--fc-install-update <安装包>`；壳在
  `second-instance` 里认出它（只认暂存目录里、名字像 `前端控制台-Setup-<版本>.exe`），
  **先走完优雅退出链（后端关串口、停 worker，Job Object 收割全部子进程），再拉起
  安装器（`--updated`：沿用注册表原目录、跳过许可/目录页；旧卸载器仍静默跑并保留
  data），然后壳退出**。顺序是关键：安装器约 1.3 秒后就会结束还在跑的实例，
  先拉起会截断清理链。**安装向导必须用户可见（2026-12-01 用户令：不要静默安装——
  安装过程用户看不到像话吗）：不传静默开关，解包进度与完成页都看得到，完成页
  「运行前端控制台」默认勾选、点「完成」即启动新版。** 只对正式安装包开放
  （`install_mode()`：调试版与正式版安装身份相同、升级会被正式版覆盖，禁用；
  源码形态无意义）。前端两处界面（`web/js/sys/updater-ui.js` 的启动
  弹窗 + 30 分钟轮询、`web/js/sys/settings.js` 的面板）共用该模块的导出
  `FC_UPDATE`（全盘模块化阶段 3 起不再挂 window）。装着旧版（zip
  升级器）的同事读新清单会报「连不上升级服务器」——按门户提示手动装一次即可。
  **实测硬约束**：安装器 `$INSTDIR` 取自注册表 `InstallLocation`（装在非默认目录也会
  装回去）；不要传 `/allusers`（触发提权）；`/D=` 必须最后且不加引号；安装器会把自己
  复制到 `%LOCALAPPDATA%\frontend-console-shell-updater\installer.exe`，下载的包别放那。
  **安装目录约定（2026-12-01 用户拍板）**：所选目录下永远建产品名子目录，数据一直在
  那里——同一个输入永远得到同一个安装位置：
  · 全新安装选 `D:\AI\test` → 装到 `D:\AI\test\frontend-console-shell`
  · 升级 → 在 `D:\AI\test\frontend-console-shell` 中覆盖资源
  · 卸载后重装、选回 `D:\AI\test` → 在 `D:\AI\test\frontend-console-shell` 中覆盖资源
  这三条 electron-builder 模板原生行为就满足（`assistedInstaller.nsh:22-39` 的
  `instFilesPre`：目录页之后、安装页之前，所选目录不含产品名就追加一层），只要安装
  全程走向导。`electron/build/installer.nsh` 的 `customPageAfterChangeDir`（模板自己
  的官方插入点）只补一条：**升级 / 覆盖安装必须原地覆盖，哪怕旧安装目录不带产品名**
  （所选目录就是注册表 `InstallLocation` → 改回模板追加之前的原值）。规则一句话：
  **升级原地覆盖，其余一律进产品名子目录。**
  **默认安装位置 = `D:\App\frontend-console-shell`**（2026-12-01 用户建议；上游默认在
  C 盘 `%LOCALAPPDATA%\Programs\<产品名>`）。`customInit`（模板 `.onInit` 里
  `initMultiUser` 之后的官方插入点）里只换「全新安装的默认值」本身：
  **先查注册表 `InstallLocation`（有旧安装 → 不动）与 `/D=`（显式指定 → 不动）**，
  两条都不存在且 `$INSTDIR` 仍等于上游默认值才换；D 盘不存在或不是本地固定硬盘
  （`GetDriveType == DRIVE_FIXED`）也保持上游默认。盘符来自 `FC_DEFAULT_DRIVE`（默认 `D:`）。
  **口径必须知道的两点（2026-12-01 对抗审计 P1 修复后）**：
  ① 旧版默认装在 C 盘的用户升级/静默安装时，`initMultiUser` 已把 `$INSTDIR` 设成旧
  路径（恰等于 C 默认串）——只看「等于上游默认」就换会把人搬到 D 盘、旧数据成孤儿；
  所以必须有注册表/`/D=` 两道守卫（丢一道就是数据丢失事故，有对抗审计记录）。
  ② **向导形态下**，上一步的安装模式页 LEAVE 会按模板重算默认目录（`multiUser.nsh`
  的 `setInstallModePerUser`）——全新安装的目录页默认仍显示 C 盘，这是上游行为，本
  文件无法在「模式页 LEAVE 之后、目录页显示之前」插入；D 默认只在没有模式页参与
  的路径（静默安装、无旧安装）生效。
  **安装过程信息**（用户两次指出固定文案是废话）：能给出真实过程信息的位置只有三处
  钩子——解压前的隐藏 section（安装位置、覆盖还是全新、解压后大小 `APP_64_UNPACKED_SIZE`）、
  `customFiles_x64`（解压到位）、`customInstall`（卸载信息、快捷方式、完成）；每处带
  实际用时（`GetTickCount`，起点记在 `$fcT0`）。最耗时的解压那一两分钟只剩进度条——
  这是上游设计，见下面的实测事实。
  **别再踩的实测事实**：
  - **2026-12-01 那次「重装被挪进子目录、旧数据成孤儿」是 AI 实测造成的**：AI 用静默
    `/S /D=D:\AI\test` 把程序装到了裸目录，造出正常流程不会出现的安装形态；之后的
    向导升级才把它追加进子目录。AI 当时还把它定性成「安装器不分场景的 bug」，并给
    用户列了「先静默装到裸目录」的自测清单——是在让人重走自己制造的人造场景。
    **实测安装器要用向导形态，别用静默 `/D=` 制造用户到不了的状态。**
  - **静默安装（`/S`）不跑页面回调**（makensis 对照组实跑）——所以每轮静默实测落点
    都精确，一换成可见向导才不一样；排查安装落点问题要用向导模式复现。
  - **模板把详情打印关死了**：`installSection.nsh:5-7` 非静默安装一进主 section 就
    `SetDetailsPrint none`。解包也没有逐文件输出：`extractAppPackage.nsh:92-108` 是
    「`Nsis7z::Extract` 解到 `$PLUGINSDIR\7z-out` → `CopyFiles` 整体复制到 `$INSTDIR`」
    两次插件调用（**先落系统临时目录再复制：C 盘临时目录要腾得出解压后的大小，耗时
    也翻倍**）。想逐文件显示得整套替换上游脚本（`nsis.script`），不值当。钩子里打印前
    要自己 `SetDetailsPrint listonly`。
  - **System 插件的变量名只认 `r0`~`r9`（对应 `$0`~`$9`）**：写成 `i .r1` 却期望落到
    `$R1` 是不生效的，返回值不会写进去、也不报错（2026-12-01 实跑踩过：D 盘判定永远
    失败）。要保存寄存器就 `Push $0`/`Push $1`。
  - **NSIS 给 `$INSTDIR` 赋值时自动去掉末尾的反斜杠**（实跑：`StrCpy $INSTDIR "…\"` 之后
    就是 `…`）。所以「带尾斜杠的 `$INSTDIR`」这种输入在 NSIS 里不存在。
  - **打包期间不要改源码**：makensis 要等整条链（Cython、Electron）跑完才读
    `installer.nsh`，中途改它会让构建读到半截版本（2026-12-01 实锤：改到一半的三处
    多余 `}` 让一次打包失败）。所有改动做完、验证完再启动 `打包.bat`。
  - **不许再加「目录里留着旧数据就不追加」之类的回退**：那会让「卸载后重装选
    `D:\AI\test`」在两种历史下结果不同（第一版犯过，已去掉，有守卫钉着）。
  - **模板的 `instFilesPre` 必须仍被调用**：直接绕开它 = `warning 6010: install function
    "instFilesPre" not referenced`，`-WX` 下构建直接失败。
  - **目录选择页不许砍**（`allowToChangeInstallationDirectory`，a682 起就有）。
    2026-12-01 AI 为了让追加行为消失把它删了，被用户否决（「全新安装装到系统默认
    位置 凭什么？」）——修 bug 不能顺手砍功能。
  - MUI2 的回调绑定是「逐页读取、用完即清」（`Pages.nsh:105-112`），模板给目录页绑
    `skipPageIfUpdated`、安装页绑 `instFilesPre` 用的是同一机制，在插入点再绑一次即接管。
  - 规则函数只能定义在 `!macro customPageAfterChangeDir` 体内（本文件先于模板解析，
    `instFilesPre` 那时还不存在），且整段包在 `!ifdef allowToChangeInstallationDirectory` 里。
    变量声明要按趟分开：`Var fcKeepUserData` 只在 `BUILD_UNINSTALLER` 趟、`Var fcT0` 只在
    安装器趟——另一趟声明会报 `warning 6001`（未引用变量），`-WX` 下失败。
  - 守卫 `tests/test_installer_dir_rule.py`：静态接线 + 有 makensis 时 `-WX` 编译一遍
    （几秒，省得等整条打包链跑到最后的 NSIS 阶段才发现编不过；夹具照模板的方式展开
    四处钩子，对模板变量的引用也一并检查）。
- **重打包前必须先关掉运行中的调试包实例**（PyInstaller 要删重建 dist 目录）
- **安装包数据保障 + 过程显示（2026-11-23 用户令，经对抗审计修订）**：
  `electron/build/installer.nsh` 定制 NSIS——升级/卸载一律保留真实数据目录
  `$INSTDIR\resources\backend\data`（Setup 形态后端 _app_dir=resources\backend；
  customRemoveFiles 接管内置 RMDir /r：顶层跳过 resources，backend 下只保
  data\）；交互卸载弹「是否保留用户数据」（静默/升级默认保留；选清除时连
  两处 userData：frontend-console-shell 锚点 + 前端控制台壳目录一起删）；
  安装/卸载过程详情强开（隐藏 section 抢跑 `SetDetailsView show`——官方
  ShowInstDetails 属性被模板后置覆盖，实测后写胜，只能走运行时指令）。
  **该文件必须保持 UTF-8 带 BOM**（手工 makensis 对无 BOM 中文 .nsh 报
  Bad text encoding；electron-builder 流程两者皆可，BOM 防手工踩坑）；
  `Var fcKeepUserData` 必须包在 `!ifdef BUILD_UNINSTALLER` 里（否则安装器趟
  warning 6001 × -WX 构建失败）。
- **AI 浏览器（2026-11-24 用户需求 + 四项拍板）**：AI 用 CDP 操作网页时，页面
  显示在 AI 会话右侧分屏，用户看着 AI 操作（此前 `devtools_*` 默认操作的是
  工具自己的界面）。实现三处：后端 `src/harness/ai_browser.py`（路由 `/api/ai_browser/*`；
  MCP 的 `browser_*` 与 `devtools_*` 默认目标）、前端 `web/js/harness/ai-browser.js`
  （分屏伪 tab + 挂 body 的常驻舞台）、壳 `electron/main.js` 的「AI 浏览器」段
  （视图标识交接）。拍板：会话右侧分屏 / `devtools_*` 默认=AI 浏览器、显式
  `target=app` 才操作工具自身界面 / 光标 + 点击涟漪 + 状态条 / AI 操作时自动
  展开、收起后仍可后台运行和截图。总开关 `ai_browser_enabled`（缺省开）。
  **实测硬约束（端到端踩出来的，别再踩）**：
  - 分区名 `persist:fc-ai-browser` 在前端 / 壳 `will-attach-webview` / 后端三处
    对齐；壳凭它认出视图并取消密码填充 guest-preload。
  - 网页视图的 CDP targetId 由壳用 `webContents.debugger` 精确映射后 POST
    `/api/ai_browser/attach` 登记——**不取 `/json/list` 第一个 webview**（多个
    视图时有歧义）。`getWebContentsId()` / `getURL()` 必须等 `dom-ready` 才能调。
  - **别用 CDP Page 域的导航类命令**（`Page.reload` / `Page.navigateToHistoryEntry`）：
    guest 的框架挂在宿主页面的框架树上，实测会把整个前端控制台界面一起重载。
    后退 / 前进 / 重载一律在网页内 `history.*` / `location.reload()`。
  - **后台 / 最小化 / 失焦可用（2026-11-25 用户令，仿照 zcode）**：AI 浏览器
    不再因为「窗口看不见」就拒绝操作。三层配合：
      1. 壳启动期 `appendSwitch` 关掉 `disable-backgrounding-occluded-windows`
         + `disable-renderer-backgrounding`，**外加
        `--disable-features=CalculateNativeWinOcclusion`**——Windows 的原生
        遮挡计算会在窗口被别的软件盖住时判定 occluded → webContents 转
        hidden → 停帧停输入，这正是「用户看别的软件、AI 点不动」的真凶。
        `disable-features` 同名开关只能 append 一次（后写覆盖先写），将来别处
        要用必须合并成逗号列表。
      2. 壳 `will-attach-webview` 里**只对 AI 浏览器视图**
        （`if (aibrPending)`）设 `backgroundThrottling = false`。
        **故意不开全局 `disable-background-timer-throttling`**：受控实验实测
        （guest 里跑 100ms 定时器，最小化后数 3 秒的 tick 数）——
        · 两开关全关：30 次（正常）、visibilityState=visible
        · **只关 guest 节流：30 次（正常）、visibilityState=visible** ←采用
        · 只开全局开关：30 次（正常）、visibilityState=**hidden**
        · 两者都不关：**3 次（被节流）**、hidden   ←对照组，证明测量有效
        全局开关会把工具自己主界面 2s/5s/10s/30s 的轮询在最小化时也全速跑；
        只关 guest 这一条效果更好（连 visibilityState 都保持 visible）。
        **注意 electron.d.ts 对 backgroundThrottling 的描述**（「同窗口里只要有
        一个 webContents 关了，整窗的帧合成都不再节流」）容易误读成「主界面也会
        全速」——实测**不会**：同一窗口里主界面的 setInterval 仍只有 3 次/3s、
        rAF 0 次，只有 guest 是 30 次/3s。别因为那句描述就把这个设置撤掉，先复测。
      3. 后端 `ai_browser.py` 的 `_wake_visible` / `_check_visible`：hidden 时
        先 `Emulation.setFocusEmulationEnabled` + `Page.setWebLifecycleState
        ('active')` + `Emulation.setVisibleSize` 唤醒，**仍 hidden 也不拒绝**，
        照常下发输入/截图，只在返回文案里如实提示风险。
    **最小化**：Windows 层语义会让 Chromium 判 hidden，但第 2 层（guest 关节流）
    实测能把 `visibilityState` 保持为 **visible**——真实最小化 + 连续 5 次点击全部
    送达（15~17ms），25 秒深冻结后点击仍是 1ms。所以第 3 层是**兜底**（页面被
    遮挡、被冻结、或读不到状态时才真正用上），不是常态路径。只保证「能操作」，
    用户此时看不到画面——与 zcode 无头模式同款行为，用户已接受。
    **受控实验的实测数字（真实最小化 + WebView guest，别再凭猜测写兜底）**：
    - 未唤醒的 hidden 页 `Page.captureScreenshot` 会**挂到超时**（8 秒都不回）
    - 先 `Emulation.setFocusEmulationEnabled` + `Page.setWebLifecycleState
      ('active')`，再普通 `captureScreenshot` → **66~86 ms 出图，尺寸正常**
    - 同一状态下 `fromSurface:false` **反而挂死**（别把它当成银弹；只能最后兜底）
    - `Input.dispatchKeyEvent` / 页面内 `canvas.toDataURL` 在 hidden 下本来就通
    - `Page.printToPDF` 在 Electron 的 guest 上**不存在**（`wasn't found`）
    - 慢页（40 万次 canvas 填充）首次截图 654 ms；导航中截图 51~67 ms
    因此后端截图逻辑：`_check_visible` 在读不到状态时会先唤醒一次（见下），
    截图自身在**未唤醒过**时补一次唤醒链，然后试真帧（整页 8s / 普通视口 3s）；
    失败才强制视口重截，最后退离屏（**不带 clip**，否则得到底部大片空白的废图）。
    三条都失败才报错，报错里列出每一步的原因。
    **每张截图最多跑一遍唤醒链**：跑两遍最坏多 80s（8 条 CDP 命令 × 10s 默认
    超时），叠加截图兜底与排队会烧穿 MCP 侧 100s 的 HTTP 超时
    （`_AIBR_HTTP_SLACK`），AI 那边先超时、后端还在傻跑。
    `_check_visible` 的三种情况：读到 visible → 不动手、不提示；读到 hidden →
    唤醒，唤醒后重读仍是 hidden 才提示；**读失败**（页面导航中/忙/超时）→ 照跑
    唤醒链并如实说「没读到可见性」（**不**谎称窗口不可见）。旧实现读失败就静默
    早退、一条唤醒命令都不发，页面正忙时反而毫无提示——已修，有回归测试。
    旧描述（「不可见就直接报错挡住」）已废弃。
    **审查 a699 时的复测更正（2026-11-25，隔离环境，Electron 45.4.1 / Chromium 156）**——
    上面「先唤醒再普通 captureScreenshot → 66~86ms 出图」在复测里**一次都没出现**，别照它推：
      - 最小化后页面活着（eval 2~4ms、rAF 照常、点击送达），但**帧呈现不出来**。唤醒链三步
        都不产生帧（5 种组合后立刻截图全部 6 秒无回应）；真帧那一步 5 次观测 5 次 3 秒超时，
        全靠 `setDeviceMetricsOverride` 兜底，而且**点过页面之后兜底也失效**：最小化 30 秒后
        「点击 → 截图」三条路全挂、共 31 秒（2/2）。
      - 修法在壳（`aibrRegister`）：AI 浏览器 guest **挂载即常驻 `beginFrameSubscription`**
        （按 id 只挂一次——did-attach-webview 对同一个 guest 会触发不止一次），之后最小化时
        截图 50~170ms；崩溃两次、舞台回收后重建、还原后再最小化都复测通过。
      - 订阅**必须在那次隐藏之前就在**：藏下去之后才挂约三成活（约 60 轮统计），所以不能
        跟着最小化状态挂 / 摘。代价实测：被控页 570x342、约 62 帧/秒动画时主进程 +2~4%
        单核，静止页面为 0；`incrementCapturerCount` 在这个版本已不存在。
      - **已知限制（没找到解法）**：窗口不可见期间 guest 一旦导航，截图就挂到窗口可见一次
        为止（还原后再最小化即恢复，页面不是白屏）。重挂订阅 8 次仍 0 帧、壳侧
        `capturePage` 直接 UnknownVizError、改订宿主页一样挂——别重复试。
      - 做这类实验的教训：窗口被真人还原会污染结论（一张挂了 28 秒的截图就是这样「成功」
        的），下结论前先核对截图前窗口仍是 hidden；「订阅收到几帧」在隐藏态导航之后不再是
        可靠的活 / 死判据，以产品截图的耗时为准。
  - 面板收起用近乎透明的后台态（`opacity: .001`），**不能 `display:none`**
    （实测此时截图挂死不返回）。面板被整个移除（关 tab / 切会话清场 / 被逐出）
    时 ResizeObserver **不报告**——必须另盯分屏 body 的子节点增删，否则网页层
    会以不透明、吃鼠标的前台态盖住窗格。
  - **视口预设与显示缩放（2026-12-01 用户需求：「zcode 的 AI 浏览器是自动缩放的，
    但是我们的 AI 浏览器是整个铺开了」）**。对齐 ZCode 的 Browser Viewport——它有
    两套口径：AI 打开的页面固定 1280×720 + 适应窗口（不可调）；用户手动打开的页面
    默认「桌面 1440×900」+ 适应窗口，工具栏可改。**共同点是视口固定、整体缩放**
    （我第一版做成「宽固定、高填满」，还错说成与 ZCode 口径一致，被用户指出）。
    我们的做法（用户定）：默认 **1280×720 + 适应窗口**；AI 浏览器地址栏下加
    「预设」「缩放」两个下拉，选择经 `/api/theme` 存进 config 的 `aibr_view`
    `{mode, w, h}`。三种缩放（`ai-browser.js` 的 `_fit`）：
      · 适应窗口（`fit`）—— 视口固定为预设尺寸，缩到刚好放进占位框（四周留 16、
        只缩不放）；放得下时居中，**放不下时贴左上角**（2026-12-01 隔离实测：
        150% 下居中会把页面左上角（内容起点）挤出可视区、按钮点不到）；
      · 平铺（`fill`）—— 网页视图 = 占位框，1:1（2026-11-24 起的原行为）；
      · 百分比 —— 视口固定为预设尺寸，按固定倍数显示；放得下时居中，
        **放不下时贴左上角**（超出部分被舞台裁掉）。
    **后台态（面板收起）的视口同样钉在预设尺寸**（2026-12-01 对抗审计 P1）：
    原来清回样式表的固定 1280×800——用户选了手机预设后收起分屏，AI 的
    click/screenshot 会跑在用户没见过的桌面布局上。「视口固定」在前台后台都必须成立。
    做法是给 `<webview>` 加 CSS `transform: translate(dx,dy) scale(k)`。隔离的
    Electron 45.4.1 上实测过三件事都成立：网页视口 = webview 的布局尺寸（不随缩放
    变）、缩放后截图清晰（重绘而非缩位图）、点击坐标被浏览器逆变换回网页坐标
    （点 (94,70) → 网页收到 (200,150)）。所以**后端的 CDP 操作不用管缩放**（它用的
    是网页视口坐标）；光标 / 涟漪层与 webview 同尺寸同变换，自身大小用 `--aibr-ik`
    （缩放的倒数）补回来。缩放原点必须左上角。前后端各有一份偏好校验
    （`_validView` / `server._aibr_view_ok`），**口径必须一致**（`tests/test_ai_browser.py`
    钉住）：前端放宽了会后端拒收，用户以为记住了其实没有。
  - CDP 会话：`send(timeout=N)` 的 N 现在对齐单次等待（原先被建连超时 3s 封顶，
    截图 / 导航的 15~20s 名存实亡）；`wait_event` / `collect` 返回后必须恢复
    socket 超时。`Input.dispatchKeyEvent` 的 modifiers 位：Alt=1、Ctrl=2、Meta=4、
    Shift=8（Alt 曾误写成 4）。
  - 壳：`will-attach-webview` 凭分区名认出视图、紧随其后的 `did-attach-webview`
    认领进集合（**挂载即登记**，弹窗改道从这一刻起生效）；attach 只认登记过的
    视图；后端没明确回 `ok` 就算登记失败（不能默认成功，否则徽标谎报「已连接」）。
    后端 attach 只认现存的 `type=webview` target。
  - AI 自动展开**不是用户动作**：`_subShow(tid, false)`，不许把会话记成「想让
    分屏开着」（a638：否则用户亲手关掉的分屏切回会话时会自己弹出来）。
  - **下载中心（2026-11-24 用户令；起因：工具内 AI 点「下载资源包」后照页面文案
    说「浏览器下载列表可见」，而壳里根本没有下载列表；用户自己在网页标签页里下载
    更是点了保存就没下文）**——独立模块 `src/net/downloads.py`（蓝图
    `/api/downloads/{report,list,config,forget,open}`），**AI 浏览器与普通网页
    标签页的下载共用**：
    · 不弹保存框，直接存进下载目录；网页标签页工具栏的「下载」钮
      （`web/js/net/downloads.js`，密码钥匙右边；2026-11-25 起顶栏钮已删）
      是浮层面板：进度条 / 完成 / 打开 / 所在文件夹 / 取消 / 移除记录；面板没开着
      时下载结束弹横幅。AI 用 `browser_downloads` 拿真实路径。
    · 下载目录（用户令：默认跟随数据目录，可手动另行指定）= `st.download_dir()`：
      config 的 `download_dir` 非空就用它，否则 `数据目录\download`。默认那个跟
      数据目录走：迁移时随「全部子目录」一起迁、卸载时随 data 整目录保留。**别放
      工具目录下**——卸载器会连它一起删，而且 `APP_DIR` 不认隔离开关（测试会写进
      真实目录）。配置接口 `_check_custom_dir` 拒绝：相对路径 / 磁盘根 / 数据目录、
      工具目录、锚点、用户主目录本身 / 系统目录 / 建不出或写不进的位置。
    · 壳：两个分区的 session 都挂 `will-download`（`DL_SOURCES`：AI 浏览器与网页
      标签页 `persist:webtabs`）；目录**只认**下载中心 `GET /api/downloads/config`
      给的、且 `usable` 才接管（壳不自算；否则退回弹保存框）。后端地址一有就取
      一次、每笔下载结束后重取、30s 轮询兜底、界面改了配置经 IPC `fc:dl-refresh`
      立刻重取。`setSavePath`（同名加 `(n)` 不覆盖；文件名清洗：去路径分隔符 /
      尾随的点 / 保留设备名）→ 每个阶段 POST `/api/downloads/report`。工具自己的
      主界面用默认 session，不在接管之列（导出 / 另存为照旧）。
    · **Electron 的 `updated` 事件带的 state 是 `'progressing'`，不是文档写的
      `'in_progress'`**——按后者过滤会把进度帧全吃掉，面板上的进度条从头到尾是
      0（2026-11-24 端到端旁听实锤；此前的单测是直接往接口灌进度，绕过了壳这段，
      一直没发现）。「还没结束」以 `dlItems` 为准。
      `test_shell_takeover_reports_progress_whatever_the_event_state_word_is` 用 Node
      真执行壳的 `dlTakeOver`，并按实测的那个词去触发事件（做过反向验证：改回
      旧写法它会红）。
    · 硬约束：**「完成」后端必须自己到磁盘核实**文件在下载目录里才给路径（AI 会
      照着它去读文件）；只有 AI 浏览器来源的下载才推 `ai_browser_op`（状态条）——
      普通网页的下载若推，`op()` 开头会把分屏给展开。SSE `kind="download"` 由
      指令总线（`web/js/core/sense.js`）转给 `net/downloads.js` 用 `onStreamKind`
      登记的处理者，不进感知流。`open` 只认下载目录本身与它第一层
      现存的条目。记录只在内存。HTTP 头里的文件名优先于 `<a download>`（写测试页
      别两个都给）。下载落盘后调 `data_hygiene.invalidate_usage_cache()`。
    **删除入口（2026-11-24 用户令）**：统一在 设置→数据目录→「可清理项」里，且
    **只在那里**删，且**只对默认目录开放**——用户手动指定的下载目录工具只往里存、
    不提供清理（`download_dir_is_default()`：那里面可能有用户自己的文件）。
    `downloads` 是 `_CLEANABLE` 的一员，但与串口日志同款：后台
    不删、`policy` 不删、AI 不删（`browser_downloads` 只读），只认用户的手动
    「按天数（7/30/90）」或「全部清空」。只碰下载目录**第一层**的普通文件
    （`_download_files`：进行中的 `*.crdownload`、子文件夹、符号链接都不动）；
    占用与清理共用这一份口径（统计多少 = 能删多少）。想删别的只能用户自己去
    文件夹。**删法是移入系统回收站**（`_dl_recycle`，与文件树删除同一实现）：
    下载的是用户的文件，删错能找回；回收站不可用或失败就**不删**，绝不退回
    `_try_rm`。只有本地固定硬盘才有回收站（`_dl_recyclable`）——网络位置 / U 盘
    上的删除是永久的，界面据 `targets.downloads.trash` 如实警告、成功提示不说成
    「释放」。静态守卫：`test_no_code_deletes_downloads_outside_manual_clean`
    （照串口日志「后台永不删除」的写法；另钉下载分支不走 `_try_rm`）。
  - **对抗审计第二轮后的约束（a693）**：监听线程的退避必须能被 `_wake` 打断；
    `_observeSlot()` 幂等（建舞台 / 面板已存在 / 面板新建三条路径都调）；回收
    计时只在三处重置（转前台 / 转后台 / AI 的每步操作），`_sync` 末尾不许无条件
    续命；壳认领 guest 首选分区判据 `aibrIsAiGuest`，`aibrPending` 只做兜底
    （两个 webview 的挂载事件会交错）；操作锁排队有上限（`_OP_QUEUE_WAIT`），超了
    快速失败；MCP 侧的等待必须夹限（HTTP 超时是按它算的）。
  - **铁律·操作工具界面的唯一合法通道（2026-11-26 用户令，最终版）**：
    **永远不允许直接操作工具本体。任何 CDP 操作都必须用 AI 浏览器完成。**

    **不得裸连 CDP**：禁止 `find_page_target` / `find_cdp` / `CdpSession` /
    `Runtime.evaluate` 等一切直连 9222 的脚本手段。`src/harness/devtools_cdp.py` 的
    调用方白名单**只放行同目录的 `ai_browser`（`src.harness.ai_browser`）**，随手写的脚本第一次调用就报
    「禁止裸连 CDP」。唯一例外是 `tests/` 里跑在隔离 CDP 口（`FC_CDP_PORT`）
    上的契约测试——那是契约测试，不是拿 CDP 当遥控器操作真实工具。

    **`devtools_*(target="app")` 已删除**（2026-11-26 用户令）。它曾直连工具
    本体的 CDP，等于 AI 能 eval / reload / 派发事件直接改用户界面——实锤：AI
    用它执行 `location.reload()` 重载了用户的工具窗口。那不是诊断，是操作本体。
    现在 `devtools_*` 五个工具都只是 `browser_*` 的同义词，`target` 参数整个移除。

    **想操作工具界面？它就是网页**：`http://127.0.0.1:<后端端口>/`。
    `browser_navigate` 打开它，之后全程 `browser_*`。端口从
    `GET /api/ai/mcp_info` 的 `backend_url` 或锚点 `endpoint.json` 取，
    **不要记忆**（每次启动会变）。

    改完前端代码必须 `location.reload()` 再验证——不重载时 window 上还是旧
    函数，任何结论都不成立。合成事件测不了 OS 拖放，拖拽类改动请用户实际拖一次。

  - **铁律·禁止改用户窗口状态（2026-11-25 用户令，事故级）**：见上文「禁止
    操作用户窗口」——不得 `SetWindowPos(HWND_TOPMOST)`、不得最大化/改尺寸。
    调试要窗口可见就**请用户点一下**，不许自己去置顶。
  - 验证：单测 `tests/test_ai_browser.py`（含三端契约字面量）；端到端走隔离
    环境（独立 CDP 口 `FC_CDP_PORT` + 独立 userData + `FC_STATE_DIR`，壳的
    三段代码从真实 main.js 切出），**不得连真实壳的 9222**。会写盘的场景（下载）
    前必须有隔离闸门：后端自报的各路径、接口给出的目录、**壳自己报的**它实际
    拿到的目录三处都在沙箱内才触发；比对函数先拿已知在内 / 已知在外的各比一次
    （「在沙箱内」= 是根或在根之下；别拿「数组非空」当判定，那是恒真的假明细）。
    实验窗口被遮挡时浏览器暂停 rAF、点击被拒，会整批出环境性失败——先看编排
    打印的「宿主可见性」观察行再下结论。脚手架要可重复运行：上一轮若在「改下载
    目录」之后异常中断，沙箱 config 里会留着自定义目录，闸门会（正确地）拦下——
    只有确认那个目录也在沙箱内时才替它恢复默认；同名文件的残留会让下一轮的下载
    带序号（同名不覆盖），场景开头先清。
- **vendor 目录布局（2026-11-27 用户令「按功能都归纳到文件夹中」）**：
  `vendor/` 只放子目录，**根下不放散落文件**。新加第三方库一律建
  `vendor/<库名>/`。服务端 `/vendor/<path:fn>` 直通该目录，加子目录无需改后端。
  改已有库的路径时，必须同步这五处（漏一处就是静默失效）：
  `web/index.html` 的 script/link、`web/screenshot.html`、
  `src/editor/nav_index.py` 的 `RG_EXE`、`src/editor/tree_search.py` 的 `RG_EXE`、
  `tests/test_editor_binary.py`。
  **特别当心 `editor/nav_index.py`**：它曾用「`ctags/` 的上一级就是 vendor」这个隐式
  布局假设拼 rg 路径（三处），挪目录后不报错、只静默返回空结果。
- **后端模块化布局（2026-12-02 全部完成；归属由用户拍板，清单与理由见
  `docs/计划_全盘模块化与功能分目录_2026-12-02.md` 的 3.1）**：`src/` 根只剩
  组装根 `app_state.py`（底座，路径公式按 `__file__` 两层上溯、测试钉死，不许挪）、
  `main.py` / `server.py` / `worker_app.py`（入口）、`build.py`；其余全在 11 个域
  子包里：`core` `term` `net` `vcs` `doc` `editor` `res` `sys` `harness`
  `lanzi` `eventlog`（**不设 `claude/` 域**，原 Claude 接入 7 个模块并入 `harness`）。
  每域三件套：`__init__.py` **只放说明**（registry.discover 在
  每个进程里都会执行它）、`plugin.py`（纯声明：`Plugin` + `EXPORTS`）、域内模块。
  **硬规矩**：
  - 新代码一律写绝对导入 `from src.<域>.<模块> import X`；域内互引可用相对导入。
    **指向 src 根的 `from . import X` / `from ..X import` 搬进子包后会错位**——
    历史上 `claude_setup` / `harness` / `skills_repo` 都栽过。
  - 跨域只能导入目标域 `plugin.py` 的 `EXPORTS` 里列出的子模块；
    `src/core/` 不得依赖任何业务域（`backend_log` 因此在 core 而不是 sys）。
    守卫：`tests/test_no_deep_import.py`（含变异自检）。
  - 蓝图**只能**经 `src/core/registry.py` 挂载（在域的 `plugin.py` 里声明
    `"模块路径:属性名"` 字符串，不要 import 蓝图对象——discover 会把它拖进每个
    进程）。`server.py` / `worker_app.py` 里不许手写 `register_blueprint`。
    `plugin.py` 顶层零域内导入；新接入一个域要同步 `registry.KNOWN_PLUGINS`。
  - 一个域混多个进程角色就按角色拆插件（`net` 拆 `net` / `claude-proxy`；
    `harness` 拆 `harness` / `harness-browser` / `harness-config`），
    靠 `process="main"|"worker"|"both"` 过滤；挂载先后有真实依赖用 `requires`，
    无依赖但历史上先后固定用 `order`（harness 是 0，其余默认 100）。
  - `harness/` 里有 9 个**主进程侧**模块（`ai_browser`、`devtools_cdp`、
    `claude_setup`、`claude_conn`、`claude_sessions`、`mcp_server`、`skills_repo`、
    `snip`、`version`，以 `tests/helpers/import_all_child.py` 的 `HOST_SIDE` 为准）；
    其余 harness / lanzi 模块只在 worker。
  - `lanzi` 与 `harness` 互相延迟依赖：`lanzi/bot.py` 对 harness 的导入**必须留在
    函数内**（顶层导入会把两个域焊成强连通分量）。
  - `_EXCLUDE`（`tools/cythonize_build.py`）按**纯文件名**排除：子包里别新建
    `main.py` / `update_server.py` / `build.py` / `secure_boot.py`。
  - 四个常驻守卫：`test_core_plugin`（机制）/ `test_plugin_contract`（契约+接线+
    路由顺序）/ `test_backend_import_all`（子进程真实导入全部模块 + 进程隔离）/
    `test_import_targets_exist`（静态：引用目标必须存在，延迟导入写错会被 try 吞）。
    改动导入路径后四个都要绿。
- **前端模块化布局（2026-12-03 全部完成；计划与拍板记录见
  `docs/计划_全盘模块化与功能分目录_2026-12-02.md`）**：`web/js` 全部是真 ES
  module、**单入口** `web/js/main.js`（index.html 只剩两个 web/js 标签：head 里
  同步 classic 的 `workerbase.js` + `main.js`），**模块导出不上 window**，跨文件
  引用一律静态 import / export。目录：根只剩 `init.js main.js regress.js
  workerbase.js`，其余按功能域（与后端同名同义）——`core`（util icons theme
  skin a11y win-controls tabs dialog file-open backend-log ctx-menu sense shell）、
  `editor`、`vcs`、`net`（含 downloads）、`term`（含 replay history search analyze
  sidebar）、`doc`（office-engine office-viewer + `view/`）、`res`、`sys`
  （settings updater-ui）、`tools`（bit-calc）、`harness`、`lanzi`。四项归属经
  用户拍板：replay/history/search/analyze 归 term、downloads 归 net、sense.js
  （指令总线）留 core、bit-calc 单设 tools。
  **新代码硬规矩**：
  - 跨文件用的名字必须真 export、真 import。**不许** `window.X =`、
    `window['X']`、`_g('X')`——这些形态在 ESM 下取不到模块里的东西，分析器
    （`dynRefs` / `windowWrites`）直接拦。共享的可变状态写入经定义方导出的
    `set_xxx(v)`（import 绑定只读，赋值运行期抛 TypeError；ESLint
    `no-import-assign` + 分析器 `importWrites` 都拦）。
  - 后端 SSE 指令的分派在 `core/sense.js`（指令总线）：各域在自己模块里
    `onUiAction('action', handler)` / `onStreamKind('kind', handler)` 登记，
    不在总线里写 if 链（总线零业务依赖；它是 core，core 不得依赖业务域）。
    **判据不许放宽**（2026-12-03 对抗审计 C）：带 `kind` 的帧才是指令，无 kind
    的帧（哪怕带 `action` 键）是输出汇总、进感知流；只有 `kind==='ui_action'`
    才按 action 查表。要回传的请求类指令（`doc_open` / `doc_show` / `html2pdf`）
    登记到 `onUiRequest`（判据 `req_id`——信封的 kind 曾被文档类型名覆盖）。
    前端自己发的请求走 `dispatchUi({action, …})`（自动补 ui_action 信封）。
    `tests/js/doc-dispatch.test.mjs` 钉着。
  - 壳能力只经 `core/shell.js`：`shell.available`（形态分支）/ `shell.has(name)`
    （preload 版本不匹配的防御）/ `shell.xxx(...)`（无壳安全空转：同步返回
    undefined、Promise 类返回已解决的 undefined）。**不裸摸 `window.fcShell`**
    （分析器 `fcShellRefs`）。方法清单与 `electron/preload.js` 两侧一致由
    `tests/test_shell_bridge.py` 钉着（`node tools/js-tooling/run.mjs shell`）。
  - tab 类型注册表（`core/tabs.js`）是「按 tab 类型分派」的唯一出口：
    `registerTabKind(kind, hooks)` 由宿主登记；查看器 / 笔记这类扩展用
    `extendTabKind(kind, key, api)` 挂到宿主类型上，宿主用 `tabKindApi(kind, key)`
    取。**扩展的 kind 必须有宿主登记**——没有就永远滞留、取到 null、打开那类
    文件时抛 TypeError，此前没有任何测试会报。分析器 `tabKindExt` 钉着（循环
    变量登记的清单会展开，L0 的 M12），运行期语义在
    `tests/js/tab-registry.test.mjs`（2026-12-03 对抗审计 A）。
  - **排障入口也不上 window**：`__v4dbg`、`__fcDiag`、`__backendLogToggle`、
    `__dragDbg` / `__dragProbe` 都是模块导出。要在工具界面 console 里读，用动态
    import：`import('./web/js/harness/v4bridge.js').then(m => m.__v4dbg)`（同一个
    URL 只有一个模块实例，读到的是现场那份）。
  - **不许顶层 await**：被静态 import 的模块顶层 await 会让「等它的」与「它等的」
    互相等待，整张图不再有模块体被执行、**没有任何异常**（docview 懒加载
    harness-pane 那次：冷启动探针的启动标志永不置位才看出来）。懒加载写
    `import('./x.js').then(...)`，调用方判方法存在（`doc/view/index.js`）。
  - 模块顶层（求值期）不要取用别的模块的 const/let 导出：环上被依赖方先求值时
    它还在 TDZ（`typeof` 也是抛、不是 undefined）。顶层只做登记与 DOM 布线，
    取值放进函数。域间环基线 2 组（editor↔term、doc↔harness↔net）只许缩小；
    文件级环只许 harness 内部那一簇（`tools/js_graph.py` 的基线）——判定看**整个
    环**的域集合（`js_graph.cycle_domains`），不是排序后首文件的域。
  - **单入口的容错面**（2026-12-03 对抗审计 B）：入口只有一个模块图，任一模块
    加载失败或求值期抛错，后面的模块（含 `init.js`）都不执行，整页不可操作——
    全盘模块化之前 index.html 的 81 个 web/js 标签（7 个同步 classic + 74 个
    module）各自是独立的根，同样的故障只坏一个功能。`index.html` 的自愈脚本
    （a664）带 cache-bust 重载一次，仍失败时给出 `#fcBootError` 与「再试一次」
    （原来是静默死页，重载后点什么都毫无反应）。`tests/regression/test_l1_boot.py`
    的 M04c 钉着（探针让一个模块返回坏脚本）。**没做的**：把业务域改成各自
    `import()` 并隔离失败——那是架构取舍，待用户定。
  - **启动壳的 uiOk 兜底从 load 起算 3 秒**（同上审计）：入口不阻塞解析，壳脚本
    在 HTML 解析到 body 尾就开始计时；按 t0+3s 退场会抢在界面可用之前（每请求
    150ms 时余量只剩 21~102ms），慢机器 / 满载下用户面对一段按钮无响应的静态
    界面。module 脚本推迟 load，load 时模块图一定已求值完——兜底只在其失败时
    才真正起作用。M04d 钉着（每个静态请求延迟 300ms，比较两个时刻）。
  - 探针的就绪等待上限 30 秒：空载实测就绪最大 3.3 秒，满载 / 两个沙箱并行时观测过
    22 秒才就绪——别把它当性能断言。
  **工具与守卫**（结构变了都要重跑，否则快照守卫会红）：
  `node tools/js-tooling/run.mjs analyze`（模块图体检，AST 级；`--json` 给工具
  消费）/ `lint` / `test` / `regress`（生成回归受控入口）/ `shell` / `guards`
  （列出恒真的 import 守卫，不阻断）；`python tools/js_dep_graph.py`、
  `js_script_manifest.py`、`js_collect_globals.py`、`check_graph.py
  --update-baseline` 刷新 `tests/js/` 下的快照（`js_script_manifest.py --check`
  只比对不写）。常驻守卫：`test_module_exports`
  （依赖图 + **变异自检**：把 web/ 拷进工程内沙箱改坏一处，分析器必须报）、
  `test_js_tooling`（快照与磁盘一致、ESLint 门禁变异、回归入口一致、node 测试
  全绿）、`test_shell_bridge`（两侧 + 调用点）、`test_ui_action_contract`
  （后端推送 ↔ 前端登记）、`test_guard_meta`（各门禁的空转自检）。
  **对抗审计 D 之后的守卫口径**（2026-12-03，子代理用 90 多个变异实测「守卫拦不
  拦得住」；下面每条都是它实测全绿过的洞，修完各自有变异用例）：
  - **模块导出不上 window**：静态（分析器 `windowWrites`）认全部写法——`window` /
    `globalThis` / 一层别名（`const root = window`）/ `Object.assign` /
    `defineProperty(ies)` / `Reflect.set` / 变量键 / 解构 / `for…of` 目标 / 逻辑与
    复合赋值；**读** `window.<导出名>` 也报（`windowExportRef`，读到的是
    undefined）。运行期（L1 的 M04b / M05r）查**全部导出名**、与写法无关：基线取
    一个 about:blank 的隐藏 iframe，出现在 window 上、干净全局上没有的才算。带
    `id` 的元素自动成为 window 的命名属性（`window.tabs` 就是 `<div id="tabs">`）
    ——`tabs` / `portList` / `termArea` 三个导出与元素 id 同名，值是该元素的算
    命名访问。L0 的 M01 是 node 不可用时的正则兜底，名单在
    `js_graph.WINDOW_WRITE_NAMES`（不许写进 tests/regression/ 下：回归名单生成器
    会把那里的字符串字面量当成取用）。
  - **壳桥对照覆盖调用点**：`shell.X` 的 X 必须是壳桥成员、`shell.has('X')` 的 X
    必须是 preload 的方法、桥对象一层别名（`const sh = shell.raw`）上的成员名同样
    要存在、`web/screenshot.html` 内联脚本里的 `fcShell.X` 也是。按作用域解析
    （`term/sidebar.js` 的形参 `shell` 不算）。约定的访问形态只有 `shell.xxx`，
    解构 / 传参 / 起别名本身就报。
  - **跨语言指令契约**（`tests/test_ui_action_contract.py`）：后端
    `_broadcast_to_ai` 推给 `/api/ai/stream` 的 action / kind 必须有前端登记
    （`onUiAction` / `onUiRequest` / `onStreamKind`），前端登记的也必须有来源
    （后端推送或前端自己 `dispatchUi`）——两边都是 AST，信封函数（`push_ui` /
    `wait_for` / `_ui`）自动识别。判不了的推送（action 运行期拼、`x.push_ui(…)`
    解析不出 x）**不许有**，唯一例外是 `dict(rec, kind="download", …)` 这种已知
    键是字面量的流式广播。新增 / 改名一个 action 而另一边没跟上，这里是唯一会
    报的地方（总线查不到表是静默丢弃）。
  - **导出对象的方法名**：形状已知的导出对象（对象字面量、键全静态、只有一处
    整体赋值、全工程没人往上面挂成员）上 `X.foo` 的 foo 必须存在（分析器
    `memberRefs`：`ResPanel.installX` 这类拼错）。定义后再补成员的对象
    （`DocView` 的分屏方法）静态看不出最终形状，不查——有残余盲区，所以只报不进
    `ok`，由守卫测试钉住当前为零。
  - **变异自检一律在沙箱副本上做**（web/、src/ 的 .py 拷进工程内 .temp，工具经
    `FC_FE_ROOT` 指过去）：不就地改真实源码再还原——并行会话与构建随时在读它。
    **守卫不改它看守的对象**：比快照用工具的 `--check`，不调 `main()` 重新生成
    （过期时磁盘上的清单会被悄悄改成新内容，下次跑就绿）。
  - **回归名单生成器**的取用（含 `window.X` 字面）只在字符串字面量里找：
    docstring、`#` 注释里写到 `window.tabs` 不算（在 tests/regression/ 的 docstring
    里举例要注意）。
  - **踩过的坑**（写分析器时）：espree 把 `import('x')` 解析成 `ImportExpression`
    （节点本身就是那次调用，没有 callee）；espree 的 AST 节点上**没有** `parent`
    （要自己建映射）；eslint-scope 需要 `range: true`，形参是定义不是引用
    （`Parameter` 定义的 `node` 是函数、`name` 才是形参）；AST 里同一标识符的两处
    出现是两个节点，不能用节点对象比相等；跨文件的形状要先扫完全部模块再查
    （使用方排在定义方之前会漏）；`in` 运算符对 Set 查的是键不是值。这些每一条
    都是「检查恒不命中、全绿」被变异自检抓出来的。
  **回归脚本怎么取界面函数**：`tests/regression` 的 L1/L2/L3 经 CDP 取用的名字
  由 `web/js/regress.js` 挂回 window（**只在 `?regression=1` 的回归页加载**，
  名单 = 回归脚本对界面函数的取用 ∩ 模块导出名，`run.mjs regress` 生成）。取用
  两种形态都扫：`window.X` 字面，与 classic 时代留下的裸名调用
  （`if(typeof _vcsHistOpen==='function')_vcsHistOpen()`，含经 Python 变量 `%s`
  拼进 JS 的）——裸名取用了**没导出**的模块内函数时生成器直接点名报错（2026-12-03
  对抗审计 C：第一版只扫字面，`test_l2_vcs.py` 的 6 个函数漏在外面，回归页上是
  undefined，VCS-4/5/6/7 从没打开过弹窗却报 PASS）。
  页面就绪判据 `boot_probe.READY`（`__FC_BOOTED__ && __FC_REGRESS_READY__`）。
  L1/L2/L3 会连**正在运行的应用后端**，只由用户发起；AI 会话能跑的是冷启动探针
  `python tests/regression/boot_probe.py`（静态服务 + headless，不依赖应用）与 L0。
  **踩过的坑**：import 写入检测遍历错作用域恒报 0（从此「空结果必须变异自检」）；
  classic 时代的全局词法绑定（`connections`）不是 window 属性，ESM 下不存在，
    cdp_lib 的就绪判据照原样写会永远不就绪；
  渲染器回依赖入口会成环（pdf.js 一条从未生效的兜底分支，已删）；
  Bash 工具每次调用都是新 shell——备份/还原必须在**同一条命令**里用工程内绝对
    路径（2026-12-03 一次变异验证把备份写进了系统 TEMP，已清理）。
  **打包形态**：web/ 由 spec datas 明文整目录随包（资源加密已随换壳退役），ESM
  的 import 不走 `window.fetch`、也不需要；后端 `/web/<path:fn>` 任意深度、
    `.js` 钉死 `text/javascript`——真包上的加载仍待用户打包验证。
  **Electron 运行时的离线落位**（`res_install._install_electron`）换位走
  `_rename_wait`：刚解出的 150MB 里是大 exe，安全软件扫描期间改目录名报
  WinError 5——Pandoc 那次同病根的事故修在别的安装器上，这一处当时漏了
  （2026-12-03 对抗审计 D 在负载下实测到偶发的 PermissionError）。
- 惯例：用户拍板/用户令的历史一律写进对应代码的注释；提交号 aNNN 递增
