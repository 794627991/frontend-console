; 前端控制台 NSIS 定制（2026-11-23 用户令：安装包升级/卸载必须保住用户数据；
; 安装器要有过程显示。经三轮对抗审计修订）
;
; 过程显示：官方模板 ShowInstDetails nevershow（common.nsh）且其解析在
; 自定义 include 之后——属性后写覆盖先写（makensis 双 OutFile 实验实证）。
; 改用运行时指令 SetDetailsView show（NSIS 文档 4.8.1.39 背书）：
;   ① 本文件在生成脚本里位于模板之前 → 这里的隐藏 section 是第 0 个
;      section，在 InstFiles 页一打开就执行、抢在解包之前展开详情窗口
;   ② 卸载侧在 customRemoveFiles 开头同款强开
;
; 数据保障（Setup 形态真实数据目录 = $INSTDIR\resources\backend\data——
; 后端 frozen 的 _app_dir()=exe 旁=resources\backend，对抗审计实锤）：
;   customRemoveFiles 接管内置「删光 $INSTDIR」：顶层全清但跳过 resources；
;   resources\backend 下只保 data\ 与 offline_runtime\——升级链路与卸载一律
;   幸存用户数据与已下载的离线资源包。
;   offline_runtime\ 是 res_install.runtime_root()（app_dir()/offline_runtime）
;   ——Pandoc / Poppler / LibreOffice / Electron 运行时 / bili 等资源包都解在
;   这里，是用户花时间下载的资产，与程序版本无关（2026-12-02 用户问「升级后
;   这些资源包是什么状态」——当时被当程序文件连带删掉，用户毫不知情）。
;   只有「卸载不保留数据」才连它一起清。
;   customUnWelcomePage 取代卸载欢迎页：两个勾选项（默认都不勾=全保留）——
;                      「□ 删除用户数据」「□ 删除离线资源包」。用户令 2026-12-02：
;                      卸载不许用弹窗问，改成勾选项（勾选=删除）。
;                      静默（/S）/升级（--updated）不出现该页，等价于两项都保留。
; customUnInstall   只兜底：某条路径没经过勾选页时（旧卸载器 / 非向导形态）
;                      把两路开关都填「保留」，绝不默认清数据。
; 配套：package.json nsis.deleteAppDataOnUninstall=false（默认不动 APPDATA——
; 只在用户勾选「删除用户数据」时由本文件清除）。
; 本文件必须保持 UTF-8 带 BOM（手工 makensis 对无 BOM 的中文 .nsh 报
; Bad text encoding，实测；electron-builder 流程两者皆可，BOM 防手工踩坑）。
;
; 改本文件前先通读各段注释——数据保障（上）、默认安装位置与两道守卫、安装目录
; 规则、-WX 下的 warning 6001 / 6010、过程显示与各处实测事实都写在对应代码旁。
; 两条总纪律：安装过程只给真实信息，不写固定文案；修 bug 不能顺手砍功能。

!ifdef BUILD_UNINSTALLER
; Var 只在卸载器趟被引用——安装器趟不展开本文件的宏，无条件声明会触发
; warning 6001（未引用变量），-WX 下直接构建失败（对抗审计实证）
Var fcKeepUserData     ; "1"=保留（缺省/静默/升级/没勾） "0"=用户勾选了删除
Var fcKeepOffline      ; 同上，只管离线资源包 offline_runtime 目录
Var fcPageCheckData    ; 勾选框句柄（卸载勾选页）——注意：注释别以反斜杠结尾，
                       ; NSIS 会把下一行也续成注释（实测吞掉一条 Var 声明）
Var fcPageCheckOffline
Var fcPageDialog
; 卸载器把「正在删什么」写进这份日志；新安装器升级时读回来打进详情窗口。
; 跨进程回放是 ZCode 的做法（2026-12-03 用户要求照做）：旧卸载器是另一个
; 进程，它的 DetailPrint 到不了新安装器的窗口，只能落文件再读回。
Var fcUnconsoleLogUnavailable
!else
; 反过来：这两个只在安装器趟用——卸载器趟的日志**写方**在下面（带 un. 前缀），
; 它自己那份 fcUnconsoleLogUnavailable 在上面那个 BUILD_UNINSTALLER 分支里。
Var fcT0               ; 安装开始的 GetTickCount（毫秒），各阶段据此报用时
Var fcUnconsoleLogShown ; 旧卸载器明细是否已回放过（两处调用点只打一次）
!endif

; ---- 旧卸载器日志规约（两趟共用；2026-12-03 参照 ZCode）----
; 升级链路里旧卸载器是**另一个进程**（installUtil.nsh 的 uninstallOldVersion 用
; ExecWait 起它）。它的 DetailPrint 到不了新安装器的详情窗口，所以它把进度落进
; 这个文件，新安装器清理阶段结束后逐行读回来重打。路径放 $TEMP（两进程共享），
; 文件名带产品名避免与别的安装器打架。
!ifndef FC_UNCONSOLE_LOG
  !define FC_UNCONSOLE_LOG "$TEMP\frontend-console-uninstaller.log"
!endif

; ---- LogicLib 必须在此显式引入（第五轮 K1 阻断，实测）----
; 本文件在模板的 common.nsh **之前**解析，而 LogicLib 是 common.nsh 经
; x64.nsh / WinVer.nsh 间接带进来的。以前的 ${If} 都在 !macro 体内，展开时
; LogicLib 早已就绪；现在下面的 un.fcRmTree 是**立即解析**的 Function，
; 用到 ${If} 时 LogicLib 还没定义 → `Invalid command: "${If}"`，两趟编译
; 全挂。LogicLib.nsh 自带 include guard，与模板重复包含无害。
!include LogicLib.nsh

; ---- 过程显示 ----
; 官方模板 ShowInstDetails nevershow（common.nsh）且其解析在自定义 include
; 之后——属性后写覆盖先写（makensis 双 OutFile 实验实证）。改用运行时指令
; SetDetailsView show（NSIS 文档 4.8.1.39 背书）。
;
; 【模板把详情打印关死了】installSection.nsh:5-7——非静默安装一进主 section 就
; SetDetailsPrint none；之后它做的事（检查进程、卸旧版、解包、注册表、快捷方式）
; 一行都不往详情里写。解包本身也没有逐文件输出：extractAppPackage.nsh:92-108
; 是「Nsis7z::Extract 解到 $PLUGINSDIR\7z-out → CopyFiles 整体复制到 $INSTDIR」
; 两步插件调用，中间插不进任何指令。所以能给出真实过程信息的位置只有三处：
;   ① 下面的隐藏 section（"-"前缀不进组件页；本文件先于模板解析 → 它是第 0 个
;      section，InstFiles 页一开就执行，抢在解包之前）：安装位置、覆盖还是全新、
;      解压后多大。2026-12-01 用户两次指出固定文案是废话——这里只放随机器和
;      安装形态变化的事实。
;   ② customFiles_x64（模板解压并复制到安装目录之后）
;   ③ customInstall（模板写完注册表、建完快捷方式之后）
; ②③ 在 SetDetailsPrint none 之后执行，打印前要自己 SetDetailsPrint listonly。
; 最耗时的解压那一两分钟只剩进度条，这是上游设计；要逐文件信息得整套替换
; 上游脚本（nsis.script），不值当。
;
; 【必须包在 !ifndef BUILD_UNINSTALLER 里】electron-builder 26.18 对安装包
; 先跑一趟 `-DBUILD_UNINSTALLER` 编译（同一个 sharedHeader，含本文件）。
; 该趟 `Var fcT0` 不声明（见文件头的 !else 分支），而 Section/Function 是
; **立即解析**的——引用未声明变量会让 makensis 直接中止（2026-12-01 实锤：
; `StrCpy $fcT0 $0` 报「Usage: StrCpy …」、Error in script installer.nsh
; on line 64，正式 Setup 与调试 Setup 都出不来）。以下两个顶层块只供安装器趟。
!ifndef BUILD_UNINSTALLER
Section "-fcShowDetails"
  SetDetailsView show
  SetDetailsPrint listonly
  System::Call 'kernel32::GetTickCount()i.r0'
  StrCpy $fcT0 $0
  DetailPrint "安装位置：$INSTDIR"
  ; 此 section 最先跑，旧 exe 还在——用 ${FileExists} 在运行时判覆盖/全新。
  ; 不用 ${isUpdated}：那是生成器加的编译期宏，在本文件（先于模板解析）里
  ; 直接展开有宏定义顺序的风险
  ${if} ${FileExists} "$INSTDIR\前端控制台.exe"
    DetailPrint "检测到旧版本：原地覆盖，用户数据与设置将原样保留"
  ${endif}
  ; 解压后大小取自生成器的 APP_64_UNPACKED_SIZE（KB，NsisTarget.js 算的）
  !ifdef APP_64_UNPACKED_SIZE
    IntOp $0 ${APP_64_UNPACKED_SIZE} / 1024
    DetailPrint "开始解压程序文件到安装目录（解压后约 $0 MB；先落到临时目录再复制到位，这一步最耗时，请等进度条走完）"
  !else
    DetailPrint "开始解压程序文件到安装目录（先落到临时目录再复制到位，这一步最耗时，请等进度条走完）"
  !endif
SectionEnd

; 调用后 $0 = 自安装开始起经过的秒数。GetTickCount 是 32 位毫秒、49.7 天回绕，
; NSIS 把它读成有符号数——安装期间正好跨过回绕点时差值为负，补一圈即可
Function fcElapsedSec
  System::Call 'kernel32::GetTickCount()i.r1'
  IntOp $0 $1 - $fcT0
  IntOp $0 $0 / 1000
  ${If} $0 < 0
    IntOp $0 $0 + 4294967
  ${EndIf}
FunctionEnd
!endif   ; !ifndef BUILD_UNINSTALLER（只供安装器趟的两个顶层块到此为止）

; 下面的 FC_STAGE / 安装阶段标记 / 日志回放全只在安装器趟有意义（引用
; fcElapsedSec、customInstall 等安装器侧符号）。必须整段包在 !ifndef
; BUILD_UNINSTALLER 里——卸载器趟展开它们会得到「引用未定义函数」的
; warning 6010，-WX 下直接构建失败（2026-12-03 实测踩过）。
!ifndef BUILD_UNINSTALLER
; FC_STAGE <事实> <用时前缀>：在 ②③ 两处打印一行真实进度 + 实际用时
!macro FC_STAGE TEXT LABEL
  SetDetailsPrint listonly
  Call fcElapsedSec
  DetailPrint "${TEXT}（${LABEL} $0 秒）"
!macroend

; ---- 安装阶段标记（2026-12-03 参照 ZCode）----
; 由 electron/scripts/patch-nsis-install-section.js 在打包前打补丁，
; 插进模板 installSection.nsh 的四个结构位置。模板一进安装段就把详情打印关死
; （SetDetailsPrint none），解包又是两次插件调用、中间插不进指令——能做的只有
; 在**阶段边界**打标记，让漫长的解压前后有真实时间感。
; 补丁脚本用 !ifmacrodef 守卫，所以这里的宏在没打补丁时也无害。
!macro customInstallSectionStarted
  !insertmacro FC_STAGE "开始安装" "第"
!macroend

!macro customInstallCleanupStarted
  ; 清空上一轮留下的旧卸载器日志（升级链路：旧卸载器马上要往里写）
  ClearErrors
  FileOpen $R0 "${FC_UNCONSOLE_LOG}" w
  IfErrors fcInitLogDone
    FileClose $R0
  fcInitLogDone:
  ; 有旧安装才会真的走到清理（全新安装这一步瞬间返回）
  ${if} ${FileExists} "$INSTDIR\${APP_EXECUTABLE_FILENAME}"
    !insertmacro FC_STAGE "正在移除旧版本程序文件（旧卸载器逐个删除，明细稍后显示）" "第"
  ${endif}
  SetDetailsPrint listonly
  DetailPrint "［前端控制台］旧版本清理开始（若为全新安装则此步瞬间完成）"
!macroend

!macro customInstallCleanupCompleted
  !insertmacro FC_STAGE "旧版本清理完成" "第"
  Call fcShowUnconsoleLog
!macroend

!macro customInstallExtractStarted
  SetDetailsPrint listonly
  DetailPrint "［前端控制台］开始解压程序文件（7z 解到临时目录再复制到位；这一步最耗时，期间只有进度条）"
!macroend

!macro customInstallExtractCompleted
  !insertmacro FC_STAGE "程序文件解压完成" "第"
!macroend

!macro customInstallShortcutsStarted
  SetDetailsPrint listonly
  DetailPrint "［前端控制台］正在写注册表信息、创建快捷方式"
!macroend

!macro customInstallShortcutsCompleted
  !insertmacro FC_STAGE "快捷方式与卸载信息已就绪" "第"
!macroend

; 把旧卸载器写的日志逐行读回来打进详情窗口（跨进程回放）。
; 读不到不报错：全新安装没有旧卸载器，静静跳过即可。
;
; 只回放一次：两处调用点（customInstallCleanupCompleted 与模板原生的
; customInstall）都会走到这里——不加这个标志，明细会完整打印两遍
; （2026-12-03 对抗审计实测确认）。
Function fcShowUnconsoleLog
  Push $R0
  Push $R1
  StrCmp $fcUnconsoleLogShown "1" fcShowLogDone
  StrCpy $fcUnconsoleLogShown "1"
  ClearErrors
  FileOpen $R0 "${FC_UNCONSOLE_LOG}" r
  IfErrors fcShowLogDone
  fcShowLogLoop:
    ClearErrors
    FileRead $R0 $R1
    IfErrors fcShowLogClose
    StrCmp $R1 "" fcShowLogLoop
    ; FileRead 读回的行自带结尾 $\r$\n，直接 DetailPrint 会多出空行
    StrCpy $R1 $R1 -2
    StrCmp $R1 "" fcShowLogLoop
    SetDetailsPrint listonly
    DetailPrint "［旧卸载器］$R1"
    Goto fcShowLogLoop
  fcShowLogClose:
    FileClose $R0
  fcShowLogDone:
  Pop $R1
  Pop $R0
FunctionEnd

!endif   ; !ifndef BUILD_UNINSTALLER（安装阶段标记 / 日志回放）

; 模板解压并复制到安装目录之后（extractAppPackage.nsh:16 的 custom_files_post_decompression）
!macro customFiles_x64
  !insertmacro FC_STAGE "程序文件已解压到位" "第"
!macroend

; 模板写完注册表、建完快捷方式之后（installSection.nsh:81）。快捷方式按磁盘上
; 是否真有 .lnk 说——模板会按配置和 keep-shortcuts 决定建不建
!macro customInstall
  ; 旧卸载器日志回放挂在这里（customFiles_x64 之后、收尾阶段）——这是模板原生
  ; 钩子，不依赖 installSection 补丁是否打上；补丁版的 customInstallCleanupCompleted
  ; 里还有一处更早的回放，两处都读同一个文件，先到的那次把内容打出来，
  ; 后到的那次读到的也是同一份（FileOpen 从头读），不丢信息。
  Call fcShowUnconsoleLog
  !insertmacro FC_STAGE "已登记卸载信息（可在「设置 → 应用」里卸载）" "第"
  ${if} ${FileExists} "$newStartMenuLink"
    !insertmacro FC_STAGE "开始菜单快捷方式：$newStartMenuLink" "第"
  ${endif}
  ${if} ${FileExists} "$newDesktopLink"
    !insertmacro FC_STAGE "桌面快捷方式：$newDesktopLink" "第"
  ${endif}
  !insertmacro FC_STAGE "安装完成" "总用时"
!macroend

; ---- 默认安装位置（2026-12-01 用户建议：D:\App\frontend-console-shell）----
; 上游默认是 %LOCALAPPDATA%\Programs\<产品名>（C 盘）。只换「全新安装的默认值」：
; 由 customInit 宏先排除「有旧安装（注册表 InstallLocation 非空）」与「/D= 指定」，
; 才调到这里；函数内再确认 $INSTDIR 恰是上游默认串（双保险）且 D 盘是本地固定硬盘
; （光盘/U 盘/网络盘保持上游默认）。旧安装的升级/静默安装一律原地不动——否则旧
; 卸载器在旧目录保留 data、新装到 D 盘空配置起步，数据成孤儿（审计 P1 实锤）。
; 实验时可用 -DFC_DEFAULT_DRIVE=Q: 模拟「盘不存在」。
!ifndef FC_DEFAULT_DRIVE
  !define FC_DEFAULT_DRIVE "D:"
!endif

; 【2026-12-01 对抗审计 P1 修复】改默认目录前必须先排除三类「有旧安装/ 显式指定」
; 的场景——否则旧数据成孤儿（实锤推演：旧版默认装在 C 盘的用户升级/静默安装时，
; initMultiUser 已把 $INSTDIR 设成旧路径（恰等于 C 默认串），fcDefaultInstDir 只看
; 「$INSTDIR == 上游默认」就改成 D 盘，旧卸载器按注册表在 C 卸载并保留 data，新装
; 却在 D 盘空配置起步——用户从界面看就是数据丢了，文件还留在 C 盘原处）：
;   ① 注册表 InstallLocation 非空 = 有旧安装 → 原地不动（--updated 升级也走这条）；
;   ② 命令行带 /D= → 尊重显式指定；
;   ③ 两条都不碰 → Call fcDefaultInstDir 做「全新安装的默认值」替换。
; 注：${INSTALL_REGISTRY_KEY} / GetDParameter 由模板在 .onInit 展开时才就绪，所以
; 必须写在 customInit 宏体里（本文件先于模板解析，放顶层函数会引用未定义宏）。
; 另：向导形态下安装模式页的 LEAVE 会按模板重算默认目录（multiUser.nsh 的
; setInstallModePerUser），全新安装的目录页默认显示 C 盘——这是上游行为，本文件
; 无法在「模式页 LEAVE 之后、目录页显示之前」插入。这是上游行为不是 bug，别修。
!macro customInit
  Push $R0
  Push $R1
  ReadRegStr $R0 HKCU "${INSTALL_REGISTRY_KEY}" InstallLocation
  !insertmacro GetDParameter $R1
  ${If} $R0 == ""
  ${AndIf} $R1 == ""
    Call fcDefaultInstDir
  ${EndIf}
  Pop $R1
  Pop $R0
!macroend

; 同前：卸载器趟不调用它（宏 customInit 只在安装器趟展开），函数若仍被定义
; 会触发 warning 6010（install function not referenced），-WX 下构建失败。
!ifndef BUILD_UNINSTALLER
Function fcDefaultInstDir
  ; System 插件的变量名只认 r0~r9（对应 $0~$9）——写成 .r1 期望落到 $R1 是不生效的，
  ; 返回值不会写进去（makensis 实跑踩过：$R1 一直是哨兵值）
  Push $0
  Push $1
  ${If} $INSTDIR == "$LOCALAPPDATA\Programs\${APP_FILENAME}"
    StrCpy $0 "${FC_DEFAULT_DRIVE}\"
    System::Call 'kernel32::GetDriveTypeW(w r0) i .r1'
    ${If} $1 == 3             ; DRIVE_FIXED
      StrCpy $INSTDIR "${FC_DEFAULT_DRIVE}\App\${APP_FILENAME}"
    ${EndIf}
  ${EndIf}
  Pop $1
  Pop $0
FunctionEnd
!endif   ; !ifndef BUILD_UNINSTALLER（fcDefaultInstDir 到此为止）


; ---- 安装目录规则（2026-12-01 用户拍板）----
; 约定：所选目录下永远建产品名子目录（选 D:\AI\test → 装到
; D:\AI\test\frontend-console-shell），数据也一直在那里。用户的原话：
;   全新安装选 D:\AI\test      → 装到 D:\AI\test\frontend-console-shell
;   升级                       → 在 D:\AI\test\frontend-console-shell 中覆盖资源
;   卸载后重装、选回 D:\AI\test → 在 D:\AI\test\frontend-console-shell 中覆盖资源
; 这三条 electron-builder 模板原生行为就满足（assistedInstaller.nsh:22-39 的
; instFilesPre：目录页之后、安装页之前，所选目录不含产品名就追加一层）——
; 只要安装全程走向导。本文件只补一条模板漏掉的情形：
;   升级 / 覆盖安装必须原地覆盖，哪怕旧安装目录不带产品名。
; 否则：旧安装在裸目录（如 D:\AI\test）的机器一点「重启以更新」，$INSTDIR
; （--updated 时目录页被跳过，取自注册表）就被追加成子目录——程序进了子目录，
; 裸目录里的用户数据成了孤儿。2026-12-01 实锤过一次：那次是 AI 实测时用静默
; /S /D=D:\AI\test 把程序装到了裸目录（静默不跑页面回调，所以不追加），造出了
; 正常流程不会出现的安装形态；但用 /S /D= 批量部署的机器同样会落在裸目录。
; 规则一句话：**升级原地覆盖，其余一律进产品名子目录。**
; 【不要再加「目录里留着旧数据就不追加」之类的回退】那会让「卸载后重装选
; D:\AI\test」在两种历史下结果不同，违背上面的一致性（2026-12-01 第一版犯过，
; 已去掉。留着这段是提醒：同一个输入必须永远得到同一个安装位置。
; 修法：借模板自己的官方插入点 customPageAfterChangeDir（目录页之后、安装页
; 之前）把安装页的 PRE 重新绑到 fcInstFilesPre。MUI2 的回调绑定是「逐页读取、
; 用完即清」（Pages.nsh:105-112），模板给目录页绑 skipPageIfUpdated、给安装页
; 绑 instFilesPre 用的正是这个机制，这里再绑一次即接管。
; fcInstFilesPre 先照常 Call 模板的 instFilesPre，再按上面那一条决定要不要改回。
; 【模板的 instFilesPre 必须仍被调用】直接绕开它会报
;   warning 6010: install function "instFilesPre" not referenced
; -WX 下构建直接失败（makensis 实跑实锤）。
; 【函数体必须定义在本宏内】本文件先于模板解析，instFilesPre（模板定义、内部
; 用 StrContains.nsh）在这里的顶层还不存在；放进宏体、由模板展开时才就绪。
; 整个宏体包在 allowToChangeInstallationDirectory 里：没有目录页时模板既不
; 定义 instFilesPre 也不会追加，无需接管。
; 【目录选择页不许砍】package.json 的 allowToChangeInstallationDirectory 不许
; 关——修 bug 不能顺手砍功能。上面的目录规则、默认位置与两道守卫由
; tests/test_installer_dir_rule.py 静态钉着，改这几处的接线前先看它。
; 读的是 HKCU：本工程 perMachine=false、allowElevation=false，只有「当前用户」
; 一种安装身份（与 multiUser.nsh 的 setInstallModePerUser 同一个键）。
!macro customPageAfterChangeDir
  !ifdef allowToChangeInstallationDirectory
    !ifdef MUI_PAGE_CUSTOMFUNCTION_PRE
      !undef MUI_PAGE_CUSTOMFUNCTION_PRE
    !endif
    !define MUI_PAGE_CUSTOMFUNCTION_PRE fcInstFilesPre

    Function fcInstFilesPre
      Push $R1
      ReadRegStr $R1 HKCU "${INSTALL_REGISTRY_KEY}" InstallLocation
      Call fcApplyInstDirRule
      Pop $R1
    FunctionEnd

    ; $R1 = 旧安装目录（"" = 没有旧安装），只读；原地改写 $INSTDIR；$R0 $R2 进出恢复。
    ; 注意模板的 instFilesPre 自己用 $0 且不恢复——那是模板原有行为，这里不替它管
    Function fcApplyInstDirRule
      Push $R0
      Push $R2
      ; 先去掉末尾的反斜杠（盘符根 D:\ 除外），否则模板会拼出
      ; D:\AI\test\\frontend-console-shell 这种双斜杠路径；$R2 记下这个原值。
      ; 另：NSIS 给 $INSTDIR 赋值时会自动去掉末尾反斜杠。
      StrCpy $R2 $INSTDIR
      StrLen $R0 $INSTDIR
      ${If} $R0 > 3
        StrCpy $R0 "$INSTDIR" 1 -1
        ${If} $R0 == "\"
          StrCpy $INSTDIR "$INSTDIR" -1
          StrCpy $R2 $INSTDIR
        ${EndIf}
      ${EndIf}
      Call instFilesPre
      ; 升级（--updated）或覆盖安装（目录页没改）：所选目录就是旧安装目录 → 原地覆盖
      ${If} $R1 != ""
      ${AndIf} $R2 == $R1
        StrCpy $INSTDIR $R2
      ${EndIf}
      Pop $R2
      Pop $R0
    FunctionEnd
  !endif
!macroend

; ---- junction 守卫（第四轮 J1 高危，makensis 实跑实证）----
; NSIS 的 RMDir /r 会**穿透**目录联接/符号链接，把链接指向的安装目录外的
; 真实数据整棵删掉——用户把 data\ 或日志目录迁到别的盘后留个链接是常见
; 做法，于是「保留用户数据」分支照样删光外部数据。
;
; 实测量到的事实（每次都是独立受害目录，报告与磁盘现场交叉验证）：
;   GetFileAttributesW：联接=1040、普通目录=16、悬空联接=1040、不存在=-1
;   RMDir /r 作用于联接本身        ：穿透，受害文件 DELETED
;   非递归 RMDir 作用于联接        ：只摘链接，受害文件 ALIVE
;   RMDir /r 作用于**普通目录**    ：其中任意深度套着的联接照样被穿透
; 最后一行是关键：只判断「被删路径自己是不是链接」是不够的——普通目录
; 里面的链接防不住。所以不能用 RMDir /r，必须自己逐层枚举、遇到链接只
; 摘链接。下面的 fcRmTree 就是这个递归。
;
; 另外两个实测得到的坑，改这里之前务必知道：
;   ① -1（0xFFFFFFFF）与 0x400 按位与为真——路径不存在必须显式排除。
;   ② 宏里不能用相对跳转（+2 / Goto 标签）做条件分支：展开后的层数无法
;      靠推演保证，首版宏因此把普通目录/文件/不存在全判成了链接。
;      条件一律走 LogicLib。
;
; fcRmTree 终验 13/13 PASS（嵌套/深层/顶层/带空格括号的联接目标全部幸存；
; 含链接目录、纯目录树、悬空联接、自指环目录、普通文件全部删净；栈平衡；
; 不存在的路径不崩）。改这个函数后必须重跑同款实跑验证——只看编译通过
; 不算数，本会话里「编译通过但行为全错」的版本出现过不止一次。

!macro _FC_ISLINK PATH OUTVAR
  System::Call 'kernel32::GetFileAttributesW(w "${PATH}") i .r0'
  StrCpy ${OUTVAR} 0
  ${If} $0 != -1
    IntOp $R9 $0 & 0x400
    ${If} $R9 != 0
      StrCpy ${OUTVAR} 1
    ${EndIf}
  ${EndIf}
!macroend

; ---- 卸载专用的递归删除函数 ----
; 【必须包在 !ifdef BUILD_UNINSTALLER 里】（第五轮 K3 阻断，实测）
;   函数名带 un. 前缀 → 属于「卸载器代码」。安装器趟不定义 BUILD_UNINSTALLER，
;   若照样解析到它，makensis 报 warning 6020（Uninstaller script code found
;   but WriteUninstaller never used），-WX 下直接失败。
; 【函数名必须带 un. 前缀】（第五轮 K2 阻断，实测）
;   它在卸载段被 Call——NSIS 规定卸载段只能调用 un. 开头的函数，否则
;   `Call must be used with function names starting with "un."`。
; un.fcRmTree：自实现递归删除，全程不出现 RMDir /r。
; 协议：调用方 Push 路径 / Call un.fcRmTree / Pop 一次，栈净效果为零。
;   Exch $R7 取参（$R7 旧值落到栈顶）……结尾 Pop $R7 取回旧值，此时栈顶
;   正是调用方 Push 的那个槽，再 Push "" 放返回值，调用方 Pop 一次即平。
; 占用 $R7 $R8 $R9 $0-$3，进出全部恢复，可重入；调用方需自行保存这几个。
!ifdef BUILD_UNINSTALLER
Function un.fcRmTree
  Exch $R7
  Push $R8
  Push $R9
  Push $0
  Push $1
  Push $2
  Push $3
  !insertmacro _FC_ISLINK "$R7" $R8
  ${If} $R8 == 1
    RMDir "$R7"                 ; 链接（含悬空）：非递归，只摘链接本身
  ${ElseIf} ${FileExists} "$R7\*.*"
    FindFirst $1 $2 "$R7\*.*"
    fcTreeLoop:
      StrCmp $2 "" fcTreeDone
      StrCmp $2 "." fcTreeNext
      StrCmp $2 ".." fcTreeNext
      Push "$R7\$2"
      Call un.fcRmTree           ; 下钻：目录则递归，链接则只摘链接
      Pop $3
    fcTreeNext:
      FindNext $1 $2
      Goto fcTreeLoop
    fcTreeDone:
      FindClose $1
      RMDir "$R7"                ; 此时已空，非递归
  ${Else}
    Delete "$R7"                 ; 文件，或不存在（空操作）
  ${EndIf}
  Pop $3
  Pop $2
  Pop $1
  Pop $0
  Pop $R9
  Pop $R8
  Pop $R7
  Push ""
FunctionEnd

; ---- 卸载器进度日志（跨进程回放给新安装器，2026-12-03 参照 ZCode）----
; 升级链路：新安装器 ExecWait 起**旧版卸载器**（另一个进程）。旧卸载器的
; DetailPrint 只到它自己的窗口（还是静默的，根本看不见），所以把「删了什么」
; 追加进 $TEMP 下的日志文件；新安装器在清理阶段结束后读回并重打进详情窗口，
; 用户面前就是一片真实明细，而不是一句静态文案。
;
; 写失败绝不能影响卸载结果：置位 fcUnconsoleLogUnavailable 之后所有写入变空操作
; （磁盘满 / 权限 / 被杀毒锁住时才走这条）。
!macro FC_UNCON_LOG MESSAGE
  Push "${MESSAGE}"
  Call un.fcWriteUnconsoleLog
!macroend

Function un.fcWriteUnconsoleLog
  Exch $R9
  Push $R0
  Push $R1
  StrCmp $fcUnconsoleLogUnavailable "1" fcUnconsoleLogDone
  ClearErrors
  FileOpen $R1 "${FC_UNCONSOLE_LOG}" a
  IfErrors fcUnconsoleLogFailed
    FileSeek $R1 0 END
    System::Call 'kernel32::GetCurrentProcessId() i .R0'
    FileWrite $R1 "[pid=$R0] $R9$\r$\n"
    FileClose $R1
    Goto fcUnconsoleLogDone
  fcUnconsoleLogFailed:
    StrCpy $fcUnconsoleLogUnavailable "1"
    ClearErrors
  fcUnconsoleLogDone:
  Pop $R1
  Pop $R0
  Pop $R9
FunctionEnd
!endif

; _FC_RMTREE <路径>：对外统一入口（链接/目录/文件/不存在 四种都处理）
; 自己保存/恢复 $3（第五轮 K4）：返回值用 Pop $3 接，而清除分支里的调用
; 发生在 customRemoveFiles 的寄存器恢复**之后**，不自带保存就会把调用方的
; $3 冲成空串。
!macro _FC_RMTREE PATH
  Push $3
  Push "${PATH}"
  Call un.fcRmTree
  Pop $3
  Pop $3
!macroend

; ---- 卸载数据去留：勾选页（2026-12-02 用户令：不许弹窗，改成两个勾选项）----
; 插入点 assistedInstaller.nsh:67 的 customUnWelcomePage —— 有它就不再插
; MUI_UNPAGE_WELCOME，卸载向导第一页即本页。逐页回调由宏内 PageEx 自绑
; （对齐模板 multiUserUi.nsh 的 PAGE_INSTALL_MODE 写法）。
; 静默（/S，升级链路走它）不渲染任何页 → 开关保持缺省的「全部保留」。
;
; 【两个回调函数必须定义在宏体内】本文件在 installer.nsi:9 的 MUI2.nsh
; **之前**解析，顶层的 Function 是立即解析的——这时 MUI_HEADER_TEXT /
; nsDialogs 的 ${NSD_*} 都还没定义（实测：`macro named "MUI_HEADER_TEXT"
; not found`）。宏体在页面声明区展开，那时 MUI2 已就绪（多轮踩坑同款）。
;
; 【字符串不能跨行】NSIS 的续行只在字符串内部有效，**参数位置的 `\` 不续行**
; ——`${NSD_CreateLabel} 0u 0u 300u 56u \` 会把 `\` 当第 7 个参数、下一行
; 字符串变成野命令（实测报 `Usage: Pop $(user_var: output)`，误导性极强）。
; 所以控件文本一律写成单行字符串（中文长句用空串拼接可读性太差，直接长行）。
;
; 【控件必须排在 300u × 140u 以内】nsDialogs::Create 1018 建出的内层对话框就是
; 这么大（2026-12-03 自安装包的界面模板实读：NSIS 3.0.4 默认界面，简体中文·宋体
; 9pt，内层对话框 300×140 对话单位；主框架里它的占位在 (15,45)、下边界 185，再往
; 下就是分隔线与左下角版本文字）。用户实锤「太靠下了」——第一版说明标签占 56u 高、
; 文字只有两行，中间空出一大块，提示标签排到 134u+40u=174u：最后一行被裁掉，还和
; 版本文字叠在一起。坐标是写死的，动之前先数 y+cy ≤ 140
; （tests/test_uninstall_options_layout.py 钉着）。
!macro customUnWelcomePage
  Function un.fcOptsShow
    !insertmacro MUI_HEADER_TEXT "卸载选项" "程序文件会被移除；下面的内容可以选择保留"
    nsDialogs::Create 1018
    Pop $fcPageDialog
    ${if} $fcPageDialog == error
      Abort                          ; 建不出对话框就跳过本页（开关保持保留）
    ${endif}
    ${NSD_CreateLabel} 0u 0u 300u 26u "默认全部保留：重装到同一目录后，数据、配置、已下载的资源包都还在。$\n勾选表示删除，删除后无法恢复。"
    Pop $0
    ${NSD_CreateCheckBox} 6u 32u 290u 26u "删除用户数据：配置、会话记录、串口日志、登录态与已存密码、文件关联图标缓存，以及旧版本遗留的数据目录"
    Pop $fcPageCheckData              ; 默认不勾 = 保留（勾选才删）
    ${NSD_CreateCheckBox} 6u 62u 290u 26u "删除离线资源包（Pandoc、Poppler、LibreOffice、Electron 运行时等，重新安装需重新下载）"
    Pop $fcPageCheckOffline           ; 同上，默认不勾
    ${NSD_CreateLabel} 6u 96u 290u 40u "提示：若你把数据目录迁到了别处（如 D 盘），那里的数据不会被删除，但「数据在哪」的记录会随用户数据一起清掉，重装后需在设置里重新指定。"
    Pop $0
    nsDialogs::Show
  FunctionEnd

  Function un.fcOptsLeave
    ; 只有「显式勾选」才置 0（删除）；任何意外（句柄失效）都退回保留
    StrCpy $fcKeepUserData "1"
    StrCpy $fcKeepOffline "1"
    ${NSD_GetState} $fcPageCheckData $0
    ${if} $0 == ${BST_CHECKED}
      StrCpy $fcKeepUserData "0"
    ${endif}
    ${NSD_GetState} $fcPageCheckOffline $0
    ${if} $0 == ${BST_CHECKED}
      StrCpy $fcKeepOffline "0"
    ${endif}
  FunctionEnd

  UninstPage custom un.fcOptsShow un.fcOptsLeave
!macroend

!macro customUnInstall
  ; 2026-12-02 用户令：卸载不再弹窗问，去留由卸载向导第一页的两个勾选项决定
  ; （见 customUnWelcomePage）。这里只做兜底：任何没经过勾选页的路径（旧卸载器
  ; 残留、非向导调用）一律当「全部保留」，绝不让缺省值落到删除分支。
  ; 用 StrCmp 而非 ${if}：空串比较在 LogicLib 下不可靠（缺省值就是空串）
  StrCmp $fcKeepUserData "" 0 +2
    StrCpy $fcKeepUserData "1"
  StrCmp $fcKeepOffline "" 0 +2
    StrCpy $fcKeepOffline "1"
!macroend

!macro customRemoveFiles
  ; ---- 卸载过程显示 ----
  SetDetailsView show
  SetDetailsPrint listonly
  !insertmacro FC_UNCON_LOG "cleanup-started dir=$INSTDIR"
  DetailPrint "［前端控制台］正在移除程序文件（保留用户数据 resources\backend\data 与离线资源包 offline_runtime）"

  ; ---- 替换内置 RMDir /r $INSTDIR：顶层除 resources 外全清 ----
  ; 寄存器约定：$R1/$R2 = resources 层的 FindFirst 句柄与枚举变量；
  ; $R3/$R4 = backend 子循环的句柄与枚举变量（独立于外层，子循环内不必
  ; 再 Push/Pop 外层的值）。
  ; fcRmTree 占用 $R7 $R8 $R9 $0 $1 $2 $3，且 _FC_RMTREE 用 Pop $3 接返回值
  ; ——这八个全部在此保存/恢复：官方模板在本宏之后还要继续用寄存器。
  ; 循环变量刻意选在 $R1-$R4，与 fcRmTree 的占用集不相交。
  ; 宏已自带「链接/目录/文件/不存在」四分流，调用点不再写 IfFileExists 分支。
  Push $R1
  Push $R2
  Push $R3
  Push $R4
  Push $R7
  Push $R8
  Push $R9
  Push $0
  Push $1
  Push $2
  Push $3
  FindFirst $R1 $R2 "$INSTDIR\*.*"
  fcRmLoop:
    StrCmp $R2 "" fcRmDone
    StrCmp $R2 "." fcRmNext
    StrCmp $R2 ".." fcRmNext
    StrCmp $R2 "data" fcRmNext        ; 复审 N5:旧 zip 布局的顶层 data\ 也保
    StrCmp $R2 "resources" fcRmNext   ; ↓ 下一循环单独处理（内含用户数据目录）
    !insertmacro FC_UNCON_LOG "cleanup-item $INSTDIR\$R2"
    !insertmacro _FC_RMTREE "$INSTDIR\$R2"
    fcRmNext:
      FindNext $R1 $R2
      Goto fcRmLoop
  fcRmDone:
    FindClose $R1

  ; ---- resources\：backend\（后端 extraResources）下只保 data\ 与
  ;      offline_runtime\，其余照删；resources\ 其他项（app.asar / exe 等）照删 ----
  FindFirst $R1 $R2 "$INSTDIR\resources\*.*"
  fcResLoop:
    StrCmp $R2 "" fcResDone
    StrCmp $R2 "." fcResNext
    StrCmp $R2 ".." fcResNext
    StrCmp $R2 "backend" 0 fcResRm
      ; backend\ 下仅保 data\（Setup 形态默认数据目录）与 offline_runtime 目录
      ; （离线资源包，2026-12-02 用户令：升级不得删用户下载的资源包）
      FindFirst $R3 $R4 "$INSTDIR\resources\backend\*.*"
      fcBeLoop:
        StrCmp $R4 "" fcBeDone
        StrCmp $R4 "." fcBeNext
        StrCmp $R4 ".." fcBeNext
        StrCmp $R4 "data" fcBeNext      ; 用户数据目录：无条件保留
        StrCmp $R4 "offline_runtime" fcBeNext  ; 离线资源包：无条件保留
        !insertmacro FC_UNCON_LOG "cleanup-item $INSTDIR\resources\backend\$R4"
        !insertmacro _FC_RMTREE "$INSTDIR\resources\backend\$R4"
        fcBeNext:
          FindNext $R3 $R4
          Goto fcBeLoop
      fcBeDone:
        FindClose $R3
      Goto fcResNext
    fcResRm:
      !insertmacro FC_UNCON_LOG "cleanup-item $INSTDIR\resources\$R2"
      !insertmacro _FC_RMTREE "$INSTDIR\resources\$R2"
    fcResNext:
      FindNext $R1 $R2
      Goto fcResLoop
  fcResDone:
    FindClose $R1
  Pop $3
  Pop $2
  Pop $1
  Pop $0
  Pop $R9
  Pop $R8
  Pop $R7
  Pop $R4
  Pop $R3
  Pop $R2
  Pop $R1

  ; 两个数据目录一律无条件保（见上）；这里按勾选结果分别清除。
  ; per-machine 安装时卸载段运行在 all 语境——$APPDATA 会指向公共目录，
  ; 切到 current 删完再切回（对齐官方模板 uninstaller.nsh:232-248）
  ; 这几处同样走 _FC_RMTREE：data\ 若是指向外部的链接，只摘链接，
  ; 不去删链接指向的真实数据（范围不超出用户明确同意的"本工具数据"）
  ${if} $fcKeepUserData == "0"
    DetailPrint "［前端控制台］按勾选清除用户数据与配置……"
    !insertmacro FC_UNCON_LOG "delete-user-data"
    ${if} $installMode == "all"
      SetShellVarContext current
    ${endif}
    !insertmacro _FC_RMTREE "$INSTDIR\resources\backend\data"
    !insertmacro _FC_RMTREE "$APPDATA\frontend-console-shell"
    !insertmacro _FC_RMTREE "$APPDATA\前端控制台"
    ; 文件关联解压的图标缓存（后端 file_assoc.py 建的，属于本工具）
    !insertmacro _FC_RMTREE "$LOCALAPPDATA\SerialConsolePro"
    ${if} $installMode == "all"
      SetShellVarContext all
    ${endif}
    ; 复审②:用户勾了删除 → 顶层 legacy data\(旧 zip 布局)也清,
    ; 文案承诺才成立(保留分支仍无条件保它——升级/保留场景的安全侧)
    !insertmacro _FC_RMTREE "$INSTDIR\data"
  ${else}
    DetailPrint "［前端控制台］用户数据已保留：resources\backend\data"
  ${endif}
  ${if} $fcKeepOffline == "0"
    DetailPrint "［前端控制台］按勾选清除离线资源包 offline_runtime……"
    !insertmacro FC_UNCON_LOG "delete-offline-runtime"
    !insertmacro _FC_RMTREE "$INSTDIR\resources\backend\offline_runtime"
  ${else}
    DetailPrint "［前端控制台］离线资源包已保留：resources\backend\offline_runtime"
  ${endif}
  ; 复审 N7+①:两个目录都没留东西时回收空壳(非递归 RMDir 仅空目录生效)。
  ; SetOutPath 先移出 $INSTDIR——un.onInit 把进程 CWD 设在了那里,不挪走
  ; RMDir $INSTDIR 会被自己锁死(官方模板同款处理)
  ${if} $fcKeepUserData == "0"
  ${andIf} $fcKeepOffline == "0"
    SetOutPath $TEMP
    RMDir "$INSTDIR\resources\backend"
    RMDir "$INSTDIR\resources"
    RMDir "$INSTDIR"
  ${endif}
  !insertmacro FC_UNCON_LOG "cleanup-completed"
!macroend
