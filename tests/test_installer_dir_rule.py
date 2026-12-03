# -*- coding: utf-8 -*-
"""安装目录规则（electron/build/installer.nsh 的 customPageAfterChangeDir）的守卫。

约定（2026-12-01 用户拍板）：所选目录下永远建产品名子目录，数据也一直在那里。
  全新安装选 D:\\AI\\test       → 装到 D:\\AI\\test\\frontend-console-shell
  升级                          → 在 D:\\AI\\test\\frontend-console-shell 中覆盖资源
  卸载后重装、选回 D:\\AI\\test  → 在 D:\\AI\\test\\frontend-console-shell 中覆盖资源
这三条 electron-builder 模板原生行为就满足（assistedInstaller.nsh:22-39 的
instFilesPre：所选目录不含产品名就追加一层），只要安装全程走向导。installer.nsh
只补一条：升级 / 覆盖安装必须原地覆盖，哪怕旧安装目录不带产品名——否则用静默
/S /D= 装在裸目录的机器一点「重启以更新」就被挪进子目录、裸目录里的用户数据成
孤儿（2026-12-01 实锤过一次：AI 实测时用静默 /D= 装到了裸目录。静默不跑页面回调，
所以不追加；makensis 对照组实跑）。规则一句话：升级原地覆盖，其余一律进产品名子目录。

两层：
  1. 静态（总是跑）：配置里的目录选择页不许再砍（a682 起就有的功能，2026-12-01
     被误删过一次后恢复）；installer.nsh 的接线齐全；不得再长出「目录里留着旧数据
     就不追加」之类的回退（第一版犯过，它让同一个输入在两种历史下结果不同）。
  2. 编译（机器上有 makensis 才跑）：installer.nsh + 模板页面段的复刻，在 -WX 下
     必须编过——接线错一步就是 warning 6010「instFilesPre not referenced」这类
     构建失败，而完整打包要跑到最后的 NSIS 阶段才暴露。预处理输出里安装页的 PRE
     必须绑到 fcInstFilesPre，模板的 instFilesPre 仍被引用。只编译、不运行产物；
     产物落在测试自隔离的临时目录（工程内 .temp\\）。
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NSH = os.path.join(ROOT, "electron", "build", "installer.nsh")
CONFIGS = ("electron/package.json", "electron/electron-builder.debug.json")
TEMPLATES = os.path.join(ROOT, "electron", "node_modules", "app-builder-lib",
                         "templates", "nsis")

# 复刻 electron-builder 26.18.0 assistedInstaller.nsh 22-46 的页面段（有目录选择页时）
_PAGES_WITH_DIR_PAGE = r"""
!macro skipPageIfUpdated
  !define UniqueID ${__LINE__}
  Function skipPageIfUpdated_${UniqueID}
    ${if} ${Silent}
      Abort
    ${endif}
  FunctionEnd
  !define MUI_PAGE_CUSTOMFUNCTION_PRE skipPageIfUpdated_${UniqueID}
  !undef UniqueID
!macroend

  !include StrContains.nsh

  !insertmacro skipPageIfUpdated
  !insertmacro MUI_PAGE_DIRECTORY

  !define MUI_PAGE_CUSTOMFUNCTION_PRE instFilesPre
  Function instFilesPre
    ${StrContains} $0 "${APP_FILENAME}" $INSTDIR
    ${If} $0 == ""
      StrCpy $INSTDIR "$INSTDIR\${APP_FILENAME}"
    ${EndIf}
  FunctionEnd

  !ifmacrodef customPageAfterChangeDir
    !insertmacro customPageAfterChangeDir
  !endif

  !insertmacro MUI_PAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"
"""

# 没有目录选择页时模板只剩插入点 + 安装页（不引入 StrContains.nsh、不定义 instFilesPre）
_PAGES_WITHOUT_DIR_PAGE = r"""
  !ifmacrodef customPageAfterChangeDir
    !insertmacro customPageAfterChangeDir
  !endif

  !insertmacro MUI_PAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"
"""

# 自定义 installer.nsh 在生成脚本里位于模板之前（NsisTarget.computeCommonInstallerScriptHeader）
_SCRIPT_HEAD = r"""Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
OutFile "probe.exe"
RequestExecutionLevel user

; 真实打包由模板 multiUser.nsh 提供 GetDParameter 宏（本 probe 不加载完整
; 多用户脚本，按同一签名给桩：把输出变量置空 = 没有 /D= 参数）
!macro GetDParameter outVar
  StrCpy ${outVar} ""
!macroend

!include "installer_real.nsh"
"""

# 页面段之后：照真实模板的方式展开另外三处钩子，让它们对模板变量的引用也被 -WX 检查到
#   customInit       ← installer.nsi .onInit，initMultiUser 之后
#   customFiles_x64  ← extractAppPackage.nsh:16，解压并复制到安装目录之后
#   customInstall    ← installSection.nsh:81，写完注册表、建完快捷方式之后
_SCRIPT_TAIL = r"""
Var newStartMenuLink
Var newDesktopLink

; 真实构建由 common.nsh 定义（APP_EXECUTABLE_FILENAME = PRODUCT_FILENAME + .exe）
!define APP_EXECUTABLE_FILENAME "frontend-console-shell.exe"

Function .onInit
  !ifmacrodef customInit
    !insertmacro customInit
  !endif
FunctionEnd

Section "install"
  StrCpy $newStartMenuLink "$TEMP\fc_probe_start.lnk"
  StrCpy $newDesktopLink "$TEMP\fc_probe_desktop.lnk"
  ; 照真实模板打补丁后的形态展开七个阶段标记（2026-12-03 参照 ZCode）。
  ; 不展开它们的话，`fcShowUnconsoleLog` 之类只在补丁宏里被调用的函数
  ; 会触发 warning 6010（not referenced），-WX 下直接失败。
  !ifmacrodef customInstallSectionStarted
    !insertmacro customInstallSectionStarted
  !endif
  !ifmacrodef customInstallCleanupStarted
    !insertmacro customInstallCleanupStarted
  !endif
  !ifmacrodef customInstallCleanupCompleted
    !insertmacro customInstallCleanupCompleted
  !endif
  !ifmacrodef customInstallExtractStarted
    !insertmacro customInstallExtractStarted
  !endif
  !ifmacrodef customInstallExtractCompleted
    !insertmacro customInstallExtractCompleted
  !endif
  !ifmacrodef customFiles_x64
    !insertmacro customFiles_x64
  !endif
  !ifmacrodef customInstallShortcutsStarted
    !insertmacro customInstallShortcutsStarted
  !endif
  !ifmacrodef customInstallShortcutsCompleted
    !insertmacro customInstallShortcutsCompleted
  !endif
  !ifmacrodef customInstall
    !insertmacro customInstall
  !endif
SectionEnd
"""


def _text(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8-sig") as f:
        return f.read()


def _hook_macro():
    s = _text("electron/build/installer.nsh")
    start = s.index("!macro customPageAfterChangeDir")
    return s[start:s.index("!macroend", start)]


# ---- 1. 静态守卫 ----

def test_directory_page_stays_enabled_in_both_configs():
    # package.json 的构建配置在 "build" 下；electron-builder.debug.json 顶层扁平无 build 包裹
    for rel in CONFIGS:
        cfg = json.loads(_text(rel))
        nsis = cfg.get("build", cfg)["nsis"]
        assert nsis["allowToChangeInstallationDirectory"] is True, (
            "%s 里的目录选择页被砍了：它是 a682 起就有的功能，2026-12-01 被误删过"
            "一次（用户令：全新安装凭什么只能装到默认位置）" % rel)


def test_installer_nsh_takes_over_the_instfiles_page_pre():
    raw = open(NSH, "rb").read()
    assert raw.startswith(b"\xef\xbb\xbf"), "installer.nsh 必须保持 UTF-8 带 BOM"
    m = _hook_macro()
    body = m[m.index("!ifdef allowToChangeInstallationDirectory"):]
    # 官方插入点里重新绑定：MUI2 的回调绑定逐页读取、用完即清
    assert "!undef MUI_PAGE_CUSTOMFUNCTION_PRE" in body
    assert "!define MUI_PAGE_CUSTOMFUNCTION_PRE fcInstFilesPre" in body
    # 模板的 instFilesPre 必须仍被调用——绕开它 = warning 6010，-WX 下构建失败
    assert "Call instFilesPre" in body
    # 唯一的例外：升级 / 覆盖安装——所选目录就是注册表里的旧安装目录 → 原地覆盖
    assert 'ReadRegStr $R1 HKCU "${INSTALL_REGISTRY_KEY}" InstallLocation' in body
    assert "${AndIf} $R2 == $R1" in body
    # 顺序：先跑模板规则，再决定改不改回；改回的是调用模板之前的原值
    assert body.index("Call instFilesPre") < body.index("StrCpy $INSTDIR $R2")
    assert "StrCpy $R2 $INSTDIR" in body
    assert body.count("StrCpy $INSTDIR $R2") == 1
    # 除「升级原地」外不许再有别的回退：第一版的「目录里留着旧数据就不追加」会让
    # 「卸载后重装选 D:\AI\test」在两种历史下结果不同，违背「同一个输入同一个位置」
    # （数据保障那段的 resources\backend\data 在 customRemoveFiles 里，不在本宏）
    assert "resources\\backend\\data" not in body, (
        "安装目录规则里又出现了按数据目录回退的逻辑——只允许「升级原地覆盖」这一条例外")
    assert "${ElseIf}" not in body[body.index("Function fcApplyInstDirRule"):]
    # 模板先于本文件解析：规则函数只能定义在宏体内（instFilesPre 那时才存在）
    full = _text("electron/build/installer.nsh")
    assert full.count("Function fcInstFilesPre") == 1
    assert full.count("Function fcApplyInstDirRule") == 1


def test_offline_runtime_survives_upgrade():
    """离线资源包目录必须在升级/保留卸载里幸存（2026-12-02 用户令）。

    资源包解包落点 = res_install.runtime_root() = app_dir()/offline_runtime，
    Setup 形态下就是 $INSTDIR\\resources\\backend\\offline_runtime。Pandoc /
    Poppler / LibreOffice / Electron 运行时 / bili 都在这里，是用户花时间下载
    的资产、与程序版本无关。customRemoveFiles 曾经的 backend 子循环「只保
    data\\，其余全删」会把它们连带清掉，且用户毫不知情（2026-12-02 用户发现）。
    """
    s = _text("electron/build/installer.nsh")
    rm = s[s.index("!macro customRemoveFiles"):s.index("!macroend", s.index("!macro customRemoveFiles"))]
    # 保留分支（升级与「保留」卸载）：backend 子循环里必须放过 offline_runtime
    be = rm[rm.index('FindFirst $R3 $R4 "$INSTDIR\\resources\\backend\\*.*"'):]
    be = be[:be.index("FindClose $R3")]
    assert 'StrCmp $R4 "offline_runtime" fcBeNext' in be, (
        "customRemoveFiles 的 backend 子循环又只保 data\\ 了——升级会删掉用户下载的离线资源包")
    # 但「彻底清除」分支必须连它一起删，否则「不保留」的承诺不成立
    wipe = rm[rm.index('$fcKeepUserData == "0"'):]
    assert '!insertmacro _FC_RMTREE "$INSTDIR\\resources\\backend\\offline_runtime"' in wipe
    # 落点口径与后端一致：runtime_root() 就是 app_dir()/offline_runtime
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from src.res import res_install
    assert res_install.runtime_root().endswith(os.path.join("offline_runtime"))


def test_default_install_dir_is_d_app():    # 2026-12-01 用户建议：默认装到 D:\App\frontend-console-shell（上游默认在 C 盘的
    # %LOCALAPPDATA%\Programs\）。只换「默认值」本身——有旧安装、/D= 指定、升级时不动
    s = _text("electron/build/installer.nsh")
    assert '!define FC_DEFAULT_DRIVE "D:"' in s
    assert "!macro customInit" in s and "Call fcDefaultInstDir" in s
    fn = s[s.index("Function fcDefaultInstDir"):s.index("FunctionEnd", s.index("Function fcDefaultInstDir"))]
    assert '${If} $INSTDIR == "$LOCALAPPDATA\\Programs\\${APP_FILENAME}"' in fn
    assert 'StrCpy $INSTDIR "${FC_DEFAULT_DRIVE}\\App\\${APP_FILENAME}"' in fn
    assert "kernel32::GetDriveTypeW" in fn and "${If} $1 == 3" in fn, "只认本地固定硬盘"
    # System 插件的变量名只认 r0~r9（对应 $0~$9）：写成 .r1 却想落到 $R1 是不生效的，
    # 返回值不会写进去（makensis 实跑踩过：$R1 一直是哨兵值，D 盘判定永远失败）
    assert ".R" not in fn
    for reg in ("Push $0", "Push $1", "Pop $1", "Pop $0"):
        assert reg in fn, reg


def test_progress_info_is_real_not_fixed_text():
    # 2026-12-01 用户两次指出安装详情是「写死的」废话。模板一进主 section 就
    # SetDetailsPrint none（installSection.nsh:5-7），解包又是两次插件调用、没有逐文件
    # 输出——能给出真实过程信息的位置只有三处钩子，这里钉住它们给的都是动态事实
    s = _text("electron/build/installer.nsh")
    sec = s[s.index('Section "-fcShowDetails"'):s.index("SectionEnd")]
    assert 'DetailPrint "安装位置：$INSTDIR"' in sec, (
        "升级向导没有目录页，这一行是用户唯一能看到的位置")
    assert "GetTickCount" in sec and "StrCpy $fcT0 $0" in sec, "解压前记下计时起点"
    assert "${APP_64_UNPACKED_SIZE}" in sec and "解压后约 $0 MB" in sec, "解压后大小取自生成器的宏"
    assert "正在安装 前端控制台" not in sec, "固定文案对用户没有信息量"
    for hook in ("!macro customFiles_x64", "\n!macro customInstall\n", "!macro FC_STAGE"):
        assert hook in s, hook
    # 用 "\n!macro customInstall\n" 定位：`!macro customInstall` 前缀还会命中
    # customInstallSectionStarted / customInstallExtractStarted 等 7 个阶段宏
    start = s.index("\n!macro customInstall\n")
    ci = s[start:s.index("!macroend", start)]
    assert "安装完成" in ci and "总用时" in ci
    # 快捷方式按磁盘上是否真有 .lnk 说——模板会按配置和 keep-shortcuts 决定建不建
    assert '${FileExists} "$newStartMenuLink"' in ci
    assert '${FileExists} "$newDesktopLink"' in ci
    assert s.count("Function fcElapsedSec") == 1 and "4294967" in s, "GetTickCount 回绕修正"
    # 变量声明按趟分开：卸载器趟报 6001 的是 fcKeepUserData，安装器趟报的是 fcT0
    head = s[:s.index("!include LogicLib.nsh")]
    un, inst = head.split("!else", 1)
    assert "Var fcKeepUserData" in un and "Var fcT0" not in un
    assert "Var fcT0" in inst and "Var fcKeepUserData" not in inst


# ---- 2. 编译检查（有 makensis 才跑；只编译、不运行）----

def _makensis():
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        return None
    hits = glob.glob(os.path.join(base, "electron-builder", "Cache",
                                  "nsis-*", "*", "Bin", "makensis.exe"))
    return sorted(hits)[-1] if hits else None


def _compile(mk, cwd, script, with_dir_page, preproc_only=False):
    args = [mk, "-V1", "-PPO" if preproc_only else "-V2", "-WX", "-INPUTCHARSET", "UTF8",
            "-DAPP_FILENAME=frontend-console-shell",
            "-DINSTALL_REGISTRY_KEY=Software\\fc_probe_not_exist",
            "-DAPP_64_UNPACKED_SIZE=898048"]      # 真实构建由 NsisTarget.js 传入（KB）
    if with_dir_page:
        args.append("-DallowToChangeInstallationDirectory")
    args.append(script)
    r = subprocess.run(args, cwd=cwd, capture_output=True, timeout=180)
    # makensis 的输出（含 -PPO 吐出的脚本）是系统代码页，不是 UTF-8
    out = (r.stdout + r.stderr).decode("mbcs", errors="replace")
    r.stdout, r.stderr = out, ""
    return r


def test_installer_nsh_compiles_in_uninstaller_pass(tmp_path):
    """-DBUILD_UNINSTALLER 趟也必须能编过。

    2026-12-01 实锤（用户真跑打包）：electron-builder 26.18 先跑一趟
    `-DBUILD_UNINSTALLER` 编译（同一个 sharedHeader，含本文件），该趟
    `Var fcT0` 不声明；而 `Section "-fcShowDetails"` / `Function fcElapsedSec`
    是立即解析的，引用未声明变量 → makensis 报 StrCpy 用法错误、Error in
    script installer.nsh line 64，正式 Setup 与调试 Setup 都出不来。
    守卫方式：只编自定义文件的最小脚本（模板宏不展开 → 6001/6020 类
    warning 属预期，这里不带 -WX、只钉「没有 Error」——尤其不能出现
    unknown variable / 用法错误）。
    """
    mk = _makensis()
    if mk is None:
        pytest.skip("本机没有 makensis（未装 electron 依赖）")
    temp_root = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    here = os.path.normcase(os.path.realpath(str(tmp_path)))
    assert here == temp_root or here.startswith(temp_root + os.sep), (
        "tmp_path 不在测试临时目录里：%s（tempfile.gettempdir=%s）" % (here, temp_root))
    tmp = str(tmp_path)
    shutil.copy(NSH, os.path.join(tmp, "installer_real.nsh"))
    script = os.path.join(tmp, "probe_uninst.nsi")
    with open(script, "w", encoding="utf-8", newline="\n") as f:
        f.write("!define BUILD_UNINSTALLER\n")
        f.write('!addincludedir "%s"\n' % tmp)
        f.write('!include "installer_real.nsh"\n')
        f.write('OutFile "%s"\n' % os.path.join(tmp, "probe_uninst.exe"))
        f.write('Section "probe"\nSectionEnd\n')
    r = subprocess.run(
        [mk, "-V1", "-INPUTCHARSET", "UTF8", script],
        cwd=tmp, capture_output=True, timeout=180)
    out = (r.stdout + r.stderr).decode("mbcs", errors="replace")
    assert r.returncode == 0, "卸载器趟编译失败：\n%s" % out
    assert "error" not in out.lower(), out
    assert os.path.isfile(os.path.join(tmp, "probe_uninst.exe"))
    os.remove(os.path.join(tmp, "probe_uninst.exe"))


def test_uninstall_options_page_compiles(tmp_path):
    """卸载勾选页必须真的展开编译过一遍（2026-12-02 用户令：卸载不弹窗，改勾选项）。

    上面那条只 include 宏定义、不展开宏体——宏体里的错（MUI_HEADER_TEXT 未定义、
    ${NSD_*} 拼错、变量未声明）它一条都发现不了。这里按模板 assistedInstaller.nsh
    卸载分支的真实位置展开 customUnWelcomePage 与 customRemoveFiles，-WX 编译：
    顶层 Function 引用 MUI2 宏会报 `macro named "MUI_HEADER_TEXT" not found`
    （实测踩过，所以两个回调必须定义在宏体内）。
    """
    mk = _makensis()
    if mk is None:
        pytest.skip("本机没有 makensis（未装 electron 依赖）")
    temp_root = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    here = os.path.normcase(os.path.realpath(str(tmp_path)))
    assert here == temp_root or here.startswith(temp_root + os.sep)
    tmp = str(tmp_path)
    shutil.copy(NSH, os.path.join(tmp, "installer_real.nsh"))
    script = os.path.join(tmp, "probe_unopts.nsi")
    with open(script, "w", encoding="utf-8", newline="\n") as f:
        f.write(r"""Unicode true
!define BUILD_UNINSTALLER
!define PRODUCT_NAME "fc_probe"
!define PRODUCT_FILENAME "fc_probe"
!define VERSION "1.0.0"
!define APP_FILENAME "frontend-console-shell"
!define INSTALL_REGISTRY_KEY "Software\fc_probe_not_exist"
; 真实构建由模板 multiUser.nsh 声明 $installMode（customRemoveFiles 里要用）。
; 这里给桩，不引入整套多用户脚本——那套内部还 include UAC.nsh / FileFunc.nsh，
; 且裸名 `multiUser.nsh` 会先命中 NSIS 自带的同名库（另一个库，无此变量）。
Var installMode
!addincludedir "%s"
!include "installer_real.nsh"
!include "MUI2.nsh"
OutFile "%s"
InstType "full"
!insertmacro MUI_UNPAGE_INIT
!ifmacrodef customUnWelcomePage
  !insertmacro customUnWelcomePage
!endif
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
Section "install"
  StrCpy $installMode "CurrentUser"     ; 桩变量的赋值（见上面的 Var 说明）
  WriteUninstaller "$TEMP\probe_unopts_uninst.exe"
SectionEnd
Section "un.probe"
  SectionIn RO
  !ifmacrodef customUnInstall
    !insertmacro customUnInstall
  !endif
  !ifmacrodef customRemoveFiles
    !insertmacro customRemoveFiles
  !endif
SectionEnd
""" % (tmp, os.path.join(tmp, "probe_unopts.exe")))
    r = subprocess.run([mk, "-V2", "-WX", "-INPUTCHARSET", "UTF8", script],
                       cwd=tmp, capture_output=True, timeout=180)
    out = (r.stdout + r.stderr).decode("mbcs", errors="replace")
    assert r.returncode == 0, "卸载勾选页 -WX 编译失败：\n%s" % out
    assert "warning" not in out.lower(), out
    assert os.path.isfile(os.path.join(tmp, "probe_unopts.exe"))
    os.remove(os.path.join(tmp, "probe_unopts.exe"))


@pytest.mark.parametrize("with_dir_page", [True, False])
def test_installer_nsh_compiles_under_wx(tmp_path, with_dir_page):
    mk = _makensis()
    src = os.path.join(TEMPLATES, "include", "StrContains.nsh")
    if mk is None or not os.path.isfile(src):
        pytest.skip("本机没有 makensis / app-builder-lib 模板（未装依赖）")
    # 隔离闸门：产物只能落在测试自隔离的临时目录里（工程内 .temp\），不在 C 盘
    temp_root = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    here = os.path.normcase(os.path.realpath(str(tmp_path)))
    assert here == temp_root or here.startswith(temp_root + os.sep), (
        "tmp_path 不在测试临时目录里：%s（tempfile.gettempdir=%s）" % (here, temp_root))
    assert os.path.basename(temp_root).startswith(".temp") or os.sep + ".temp" + os.sep in temp_root, (
        "测试临时目录没被钉进工程内 .temp\\：%s" % temp_root)
    tmp = str(tmp_path)
    shutil.copy(NSH, os.path.join(tmp, "installer_real.nsh"))
    shutil.copy(src, os.path.join(tmp, "StrContains.nsh"))
    pages = _PAGES_WITH_DIR_PAGE if with_dir_page else _PAGES_WITHOUT_DIR_PAGE
    script = os.path.join(tmp, "probe_real.nsi")
    with open(script, "w", encoding="utf-8", newline="\n") as f:
        f.write(_SCRIPT_HEAD + pages + _SCRIPT_TAIL)

    r = _compile(mk, tmp, "probe_real.nsi", with_dir_page)
    assert r.returncode == 0, "makensis -WX 编译失败：\n%s\n%s" % (r.stdout, r.stderr)
    assert "warning" not in (r.stdout + r.stderr).lower(), r.stdout + r.stderr
    exe = os.path.join(tmp, "probe.exe")
    assert os.path.isfile(exe)
    os.remove(exe)  # 只编译、不运行

    r = _compile(mk, tmp, "probe_real.nsi", with_dir_page, preproc_only=True)
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    # 三处过程信息钩子都真的被展开了（引用模板变量的那种展开，编译过才算数）
    assert "Call fcDefaultInstDir" in out, ".onInit 里的 customInit 没展开"
    # 2026-12-01 对抗审计 P1：改默认目录前必须先查注册表（有旧安装不动）——
    # 这条守卫没了，旧版默认装在 C 盘的用户升级时会被搬到 D 盘、数据成孤儿
    assert "ReadRegStr $R0 HKCU" in out, "customInit 的旧安装检查被删了（数据孤儿风险）"
    # 用时行：原 5 处（解压到位 + 卸载信息/两个快捷方式/安装完成）＋ 2026-12-03
    # 照 ZCode 新增的 5 个阶段标记（开始安装 / 旧版本清理前后 / 解压完成 /
    # 快捷方式就绪）。数量写死是刻意的——少一个说明某段宏没被模板展开。
    assert out.count("Call fcElapsedSec") == 10, (
        "用时行数变了：7 个安装阶段标记里有宏没被展开。当前 %d 次"
        % out.count("Call fcElapsedSec"))
    for stage in ("开始安装", "旧版本清理完成", "程序文件解压完成", "快捷方式与卸载信息已就绪"):
        assert stage in out, "阶段标记没被展开：" + stage
    assert "安装完成" in out and "程序文件已解压到位" in out
    # 旧卸载器回放：函数必须被真正调用（模板原生 customInstall 里那次，
    # 不依赖 installSection 补丁），且必须有「只回放一次」的守卫——
    # 没有它，明细会在升级时完整打印两遍（2026-12-03 对抗审计实测确认）。
    # 注意：不要写「某串不在 out 里」这类靠注释词判断的断言——-PPO 会剥离
    # 注释，那种断言恒真（本文件曾有一条，已按审计意见删除）。
    assert "Call fcShowUnconsoleLog" in out, "旧卸载器回放没接进 customInstall"
    assert "fcUnconsoleLogShown" in out, "回放缺少一次性守卫，明细会重复打印"
    assert "［旧卸载器］" in out, "回放行的固定前缀变了"
    if with_dir_page:
        assert 'Call "fcInstFilesPre"' in out, "安装页的 PRE 没有绑到 fcInstFilesPre"
        assert re.search(r'Call\s+"?instFilesPre"?', out), (
            "模板的 instFilesPre 不再被引用 → warning 6010，-WX 下构建失败")
        assert 'Call "skipPageIfUpdated_' in out, "目录页的 PRE 仍应是 skipPageIfUpdated"
    else:
        assert "fcInstFilesPre" not in out, "没有目录选择页时不应展开规则函数"
