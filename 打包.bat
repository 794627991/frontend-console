@echo off
chcp 936 >nul
rem ===== 打包入口（2026-12-02 用户令：两个脚本合并成一个，开工时选打哪种包）=====
rem 本脚本取代原 打包.bat 与 打包_debug.bat，一份管线出三种包：
rem   1 = 正式包：后端 Cython pyd 加密，发布到 dist\releases（同事可在线升级）
rem   2 = 调试包：后端源码明文（HG_NO_ENCRYPT=1），独立目录，不进 releases
rem   3 = 对外发布版本：正式包的加密管线，裁掉纯内网功能（裁哪些、查什么全在
rem       tools\editions.py），独立目录，不进 releases、不出资源包
rem 正式包与调试包的差异只有三处：MSVC 工具链检查（调试包不要）、加密开关、
rem 输出目录与发布步骤；
rem 其余同管线、同一 electron-builder NSIS 流程、同一套 data 保全。
rem 依赖：Python314（+ cython；正式包需 VS BuildTools）+ Node/npm
rem       + electron\node_modules（首次自动 npm install，走国内镜像）。
rem 中途失败窗口停留显示原因。
cd /d "%~dp0"

rem ---- 选择打哪种包（命令行参数优先：/release、/debug 或 /public，便于无人值守）----
set "MODE="
if /i "%~1"=="/release" set "MODE=1"
if /i "%~1"=="/debug" set "MODE=2"
if /i "%~1"=="/public" set "MODE=3"
if defined MODE goto have_mode
echo ==============================================
echo   前端控制台 打包
echo ==============================================
echo   1 = 正式包（加密，可发布，同事在线升级）
echo   2 = 调试包（源码明文，独立安装，自测用）
echo   3 = 对外发布版本（加密，裁掉内网功能，独立安装，不进 releases）
echo.
set /p "MODE=请输入 1、2 或 3 后回车："
:have_mode
if "%MODE%"=="1" goto step_python
if "%MODE%"=="2" goto step_python
if "%MODE%"=="3" goto step_python
echo [失败] 无效选择：%MODE%（应为 1、2 或 3）
pause
exit /b 1

rem ============================================================
rem  公共前置：找 Python + 行尾守卫
rem ============================================================
:step_python
set "PY="
set "PYFALLBACK=%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
where python.exe >nul 2>nul
if not errorlevel 1 for /f "delims=" %%i in ('where python.exe') do if not defined PY set "PY=%%i"
if not defined PY set "PY=%PYFALLBACK%"
if not exist "%PY%" (
  echo [失败] 找不到 python.exe：请安装 Python 或加入 PATH
  pause
  exit /b 1
)

rem ---- line-ending guard (2026-11-23: LF pollution makes cmd split
rem CJK lines into junk commands. Keep this block pure ASCII and
rem blockless: no if-parens, no goto -- python does detect+msg+pause+exit)
"%PY%" -c "import sys,os;b=open(sys.argv[1],'rb').read();bad=b.count(b'\n')!=b.count(b'\r\n');print('[FAIL] This script has LF-only line endings. Convert to CRLF, then rerun.') if bad else None;os.system('pause') if bad else None;sys.exit(1 if bad else 0)" "%~f0"
if errorlevel 1 exit /b 1

rem ---- 公共前置：npm / Node 版本（两种包都要 electron-builder）----
where npm.cmd >nul 2>nul
if errorlevel 1 (
  echo [失败] 找不到 npm：请先安装 Node.js 22.12+
  pause
  exit /b 1
)
rem Electron 45 的 engines 硬要求 node >=22.12.0
node -e "const v=process.versions.node.split('.').map(Number);process.exit(v[0]>22||(v[0]===22&&v[1]>=12)?0:1)"
if errorlevel 1 (
  echo [失败] Electron 45 需要 Node.js 22.12+，当前版本：
  node -v
  pause
  exit /b 1
)

rem ---- 公共前置：electron 运行时（首次安装，走国内镜像）----
if not exist "electron\node_modules\electron\dist\electron.exe" (
  rem electron 44/45 无 postinstall（无 scripts 字段，bin.install-electron
  rem =install.js）——npm install 不会自动下载 dist，须手动跑安装脚本
  echo [首次] 安装 Electron 构建依赖（约 100MB，配国内镜像）...
  pushd electron
  call npm install
  if not exist "node_modules\electron\dist\electron.exe" (
    set "ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/"
    node node_modules\electron\install.js
  )
  popd
)

if "%MODE%"=="1" goto body_release
if "%MODE%"=="3" goto body_public
goto body_debug

rem ============================================================
rem  正式包：MSVC 检查 → 后端正包+资源包 → Setup → asar 守卫 → 发布
rem ============================================================
:body_release
rem 本脚本不 setlocal（沿用全局变量的写法）：同一个 cmd 窗口里上一个包留在环境里的
rem 发行版 / 明文开关会被这一个包继承——旧产物还在，存在性检查拦不住，打出来的就是
rem 另一种包。每种包开头先摆正这两个开关（各自要用的那个由本分支自己设）
set "FC_EDITION="
set "HG_NO_ENCRYPT="
rem ---- MSVC 工具链（pyd 编译必需）：正式包与对外发布版本共用，检查在子程序
rem :check_msvc（找不到 / 不完整时它自己 pause 并返回 1）----
call :check_msvc
if errorlevel 1 exit /b 1

echo ===== [1/3] 后端正包 + 离线资源包（约 4~8 分钟）=====
"%PY%" src\build.py
if errorlevel 1 (
  echo.
  echo [失败] 后端打包未通过（上方有具体原因），未继续出安装包。
  pause
  exit /b 1
)
if not exist "dist\前端控制台\前端控制台.exe" (
  echo [失败] 未找到正式包后端 exe，安装包不出
  pause
  exit /b 1
)
rem ---- 正包自检：真 exe 导入全链路 + pyd 形态下的插件发现 ----
"dist\前端控制台\前端控制台.exe" --selftest
if errorlevel 1 (
  echo [失败] 正式包 selftest 非零退出，安装包不出
  pause
  exit /b 1
)
if not exist "dist\前端控制台\selftest_result.txt" (
  echo [失败] 正式包 selftest 未写出 selftest_result.txt，安装包不出
  pause
  exit /b 1
)
"%PY%" -c "import io,sys; sys.stdout.reconfigure(errors='replace'); print(io.open(r'dist\前端控制台\selftest_result.txt', encoding='utf-8', errors='replace').read(), end='')"
findstr /C:"selftest FAIL" "dist\前端控制台\selftest_result.txt" >nul
if not errorlevel 1 (
  echo [失败] 正式包 selftest 报 FAIL，安装包不出
  pause
  exit /b 1
)
findstr /C:"selftest PASS" "dist\前端控制台\selftest_result.txt" >nul
if errorlevel 1 (
  echo [失败] 正式包 selftest_result.txt 未见 selftest PASS，安装包不出
  pause
  exit /b 1
)
del /q "dist\前端控制台\selftest_result.txt" >nul 2>&1

echo ===== [2/3] electron-builder NSIS（约 2~3 分钟）=====
call :build_setup electron_setup ""
if errorlevel 1 exit /b 1

call :check_asar dist\electron_setup\win-unpacked\resources\app.asar "%TEMP%\fc_asar.txt"
if errorlevel 1 exit /b 1
call :check_tray_internal dist\electron_setup\win-unpacked\resources\app.asar "%TEMP%\fc_asar_int.txt" 1
if errorlevel 1 exit /b 1

echo ===== [3/3] 发布安装包到 dist\releases =====
"%PY%" src\build.py --publish
if errorlevel 1 (
  echo.
  echo [失败] 安装包发布未通过（上方有具体原因）。安装包本身已出，在 dist\electron_setup\
  pause
  exit /b 1
)
echo.
echo ===== 完成（正式包）=====
for %%f in ("dist\electron_setup\前端控制台-Setup-*.exe") do echo 安装包：%%~ff
for %%f in ("dist\releases\前端控制台-资源包.fcpk") do echo 资源包：%%~ff（含 Electron，源码形态离线可用）
echo 同事升级：发布机在 设置 里开启「升级分发服务」，同事在工具里「检查更新」即可在线升级；
echo           也可把安装包发给他们手动安装（装到原目录即覆盖升级，用户数据保留）。
pause
exit /b 0

rem ============================================================
rem  调试包：后端源码明文 → Setup → asar 守卫 → 源码明文守卫
rem ============================================================
:body_debug
echo ==============================================
echo   前端控制台 调试安装包（源码明文）
echo ==============================================
set PYTHONIOENCODING=gbk
set "FC_EDITION="
set HG_NO_ENCRYPT=1

echo ===== [1/3] 打包后端（源码明文，约 3~6 分钟）=====
"%PY%" src\build.py
if errorlevel 1 (
  echo.
  echo [失败] 后端打包未通过（上方有具体原因），未生成安装包
  pause
  exit /b 1
)
if not exist "dist\前端控制台_debug\前端控制台\前端控制台.exe" (
  echo [失败] 未找到后端 exe，安装包不出
  pause
  exit /b 1
)
rem ---- 自检（同正包：启动 + 全部模块 import）----
"dist\前端控制台_debug\前端控制台\前端控制台.exe" --selftest
if errorlevel 1 (
  echo [失败] selftest 非零退出
  pause
  exit /b 1
)
"%PY%" -c "import io,sys; sys.stdout.reconfigure(errors='replace'); print(io.open(r'dist\前端控制台_debug\前端控制台\selftest_result.txt', encoding='utf-8', errors='replace').read(), end='')"
findstr /C:"selftest FAIL" "dist\前端控制台_debug\前端控制台\selftest_result.txt" >nul
if not errorlevel 1 (
  echo [失败] selftest 报 FAIL，安装包不出
  pause
  exit /b 1
)

echo ===== [2/3] electron-builder NSIS（约 2~3 分钟）=====
call :build_setup electron_setup_debug "--config electron-builder.debug.json"
if errorlevel 1 exit /b 1

call :check_asar dist\electron_setup_debug\win-unpacked\resources\app.asar "%TEMP%\fc_asar_dbg.txt"
if errorlevel 1 exit /b 1
call :check_tray_internal dist\electron_setup_debug\win-unpacked\resources\app.asar "%TEMP%\fc_asar_int_dbg.txt" 1
if errorlevel 1 exit /b 1

rem ---- 源码明文守卫：debug 的立身之本，缺了就不是 debug 包 ----
rem 用 Python 搜文件，判据不出现中文、内层用单引号，绕开 GBK 与引号冲突
"%PY%" -c "import os,sys; hit=any('main.py' in fs and os.path.basename(r)=='src' and os.path.basename(os.path.dirname(r))=='_internal' for r,_,fs in os.walk('dist')); sys.exit(0 if hit else 1)"
if errorlevel 1 (
  echo [失败] 后端 _internal\src\main.py 不在场，源码明文丢失，禁止出包
  pause
  exit /b 1
)

echo.
echo ===== 完成（调试包）=====
for %%f in ("dist\electron_setup_debug\前端控制台调试版-Setup-*.exe") do echo 安装包：%%~ff
echo 安装后源码在：^<安装目录^>\resources\backend\_internal\src\
echo 数据保障：升级/卸载保留 ^<安装目录^>\resources\backend\data（与正式版同一套）
>>"dist\打包记录.txt" echo [%date% %time%] 调试安装包 成功
pause
exit /b 0

rem ============================================================
rem  对外发布版本：正式包的加密管线，裁掉纯内网功能（裁哪些、对外版守卫查什么
rem  全在 tools\editions.py），独立目录；不进 releases、不出资源包
rem ============================================================
:body_public
echo ==============================================
echo   前端控制台 对外发布版本安装包（加密，裁掉内网功能）
echo ==============================================
set "HG_NO_ENCRYPT="
set "FC_EDITION=public"
call :check_msvc
if errorlevel 1 exit /b 1

echo ===== [1/2] 后端正包（对外版，约 4~8 分钟）=====
"%PY%" src\build.py
if errorlevel 1 (
  echo.
  echo [失败] 后端打包未通过（上方有具体原因），未继续出安装包。
  pause
  exit /b 1
)
if not exist "dist\前端控制台_public\前端控制台\前端控制台.exe" (
  echo [失败] 未找到对外版后端 exe，安装包不出
  pause
  exit /b 1
)
rem ---- 自检：同正包（真 exe 导入全链路 + pyd 形态下的插件发现）。对外版的插件
rem      清单按「目录在不在」核对（registry.expected_plugins）----
"dist\前端控制台_public\前端控制台\前端控制台.exe" --selftest
if errorlevel 1 (
  echo [失败] 对外版 selftest 非零退出，安装包不出
  pause
  exit /b 1
)
if not exist "dist\前端控制台_public\前端控制台\selftest_result.txt" (
  echo [失败] 对外版 selftest 未写出 selftest_result.txt，安装包不出
  pause
  exit /b 1
)
"%PY%" -c "import io,sys; sys.stdout.reconfigure(errors='replace'); print(io.open(r'dist\前端控制台_public\前端控制台\selftest_result.txt', encoding='utf-8', errors='replace').read(), end='')"
findstr /C:"selftest FAIL" "dist\前端控制台_public\前端控制台\selftest_result.txt" >nul
if not errorlevel 1 (
  echo [失败] 对外版 selftest 报 FAIL，安装包不出
  pause
  exit /b 1
)
findstr /C:"selftest PASS" "dist\前端控制台_public\前端控制台\selftest_result.txt" >nul
if errorlevel 1 (
  echo [失败] 对外版 selftest_result.txt 未见 selftest PASS，安装包不出
  pause
  exit /b 1
)
del /q "dist\前端控制台_public\前端控制台\selftest_result.txt" >nul 2>&1

echo ===== [2/2] electron-builder NSIS（约 2~3 分钟）=====
call :build_setup electron_setup_public "--config electron-builder.public.json"
if errorlevel 1 exit /b 1

call :check_asar dist\electron_setup_public\win-unpacked\resources\app.asar "%TEMP%\fc_asar_public.txt"
if errorlevel 1 exit /b 1
call :check_tray_internal dist\electron_setup_public\win-unpacked\resources\app.asar "%TEMP%\fc_asar_int_public.txt" 0
if errorlevel 1 exit /b 1

echo.
echo ===== 完成（对外发布版本）=====
for %%f in ("dist\electron_setup_public\前端控制台对外版-Setup-*.exe") do echo 安装包：%%~ff
echo 注意：对外版与内部版的安装身份相同（同 appId、同产品名），装在同一台机器上会互相覆盖；
echo       与内部版同一套数据保障，保留 ^<安装目录^>\resources\backend\data。
>>"dist\打包记录.txt" echo [%date% %time%] 对外发布版本安装包 成功
pause
exit /b 0

rem ============================================================
rem  子程序：MSVC 工具链检查（pyd 编译必需；正式包与对外发布版本共用）
rem  用法：call :check_msvc  ——  通过返回 0；找不到 / 不完整时自己 pause 并返回 1
rem ============================================================
:check_msvc
rem ---- MSVC 工具链（pyd 编译必需。2026-11-23 实锤：D 盘 BuildTools 已移除，
rem 本机为 C 盘标准安装）——复审修订后的顺序与口径：
rem   ① 用户预设 FC_MSVC_BT 优先（P2-5）② 缺失则 vswhere 兜底（挪窝场景，
rem   N4：兜底必须排在深检前，否则成死代码）③ 深检对齐 python 侧
rem   cythonize_build._msvc_env：cl.exe 真身 + Windows SDK（Include+Lib，N10）
rem 行内反斜杠为字面量——GBK bat 补丁绝不走 heredoc 转义层（N1-N3 实锤）。
if not defined FC_MSVC_BT set "FC_MSVC_BT=C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools"
if not exist "%FC_MSVC_BT%\VC\Tools\MSVC" for /f "usebackq delims=" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "FC_MSVC_BT=%%i"
if not exist "%FC_MSVC_BT%\VC\Tools\MSVC" (
  echo [失败] 未找到 MSVC BuildTools（含 VC.Tools 组件）——请安装 VS BuildTools
  echo        或设环境变量 FC_MSVC_BT 指向安装根（其下有 VC\Tools\MSVC）。
  pause
  exit /b 1
)
set "FC_CL="
for /d %%v in ("%FC_MSVC_BT%\VC\Tools\MSVC\*") do if not defined FC_CL if exist "%%v\bin\Hostx64\x64\cl.exe" set "FC_CL=1"
if not defined FC_CL (
  echo [失败] MSVC 工具链不完整：VC\Tools\MSVC 下无 Hostx64/x64/cl.exe
  pause
  exit /b 1
)
if not exist "%ProgramFiles(x86)%\Windows Kits\10\Include" (
  echo [失败] 未找到 Windows SDK Include（Windows Kits\10）——pyd 编译必需
  pause
  exit /b 1
)
if not exist "%ProgramFiles(x86)%\Windows Kits\10\Lib" (
  echo [失败] 未找到 Windows SDK Lib（Windows Kits\10）——pyd 链接必需
  pause
  exit /b 1
)
exit /b 0

rem ============================================================
rem  子程序：跑 electron-builder 出 Setup.exe
rem  用法：call :build_setup <输出子目录名> "<额外 --config 参数，可空>"
rem ============================================================
:build_setup
pushd electron
rem 2026-12-02：ELECTRON_MIRROR 必须在这里**无条件**设。原来只在「首次安装
rem dist」分支里 set——dist 已在时 electron-builder 会走 GitHub 官方下载
rem electron 本体，与镜像下载落在不同缓存键（@electron/get 按下载 URL 目录
rem 算 sha256），每换一种形态就重下一份 158MB。两种包共用同一镜像，缓存命中。
set "ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/"
set "ELECTRON_BUILDER_BINARIES_MIRROR=https://npmmirror.com/mirrors/electron-builder-binaries/"
rem 2026-12-02 用户反馈乱码：electron-builder 是 Node 程序，输出 UTF-8；本窗口是
rem chcp 936（bat 文件是 GBK，必须留 936 否则本脚本自己的中文全乱）。只把 npx 这一
rem 行的代码页临时切成 65001（UTF-8），调用完立刻切回 936——两边都正确显示。
rem 2026-12-03：先给 electron-builder 的 installSection.nsh 打补丁（详情区常开 +
rem 七个安装阶段标记），参照 ZCode 的做法。脚本幂等、锚点变了会直接失败。
chcp 65001 >nul
call node scripts\patch-nsis-install-section.js patch
set "FC_PATCH_RC=%errorlevel%"
if not "%FC_PATCH_RC%"=="0" (
  chcp 936 >nul
  echo.
  echo [失败] NSIS 模板补丁未通过（模板结构可能随 electron-builder 升级变了）。
  pause
  popd
  exit /b 1
)
if "%~2"=="" (
  call npx electron-builder --win nsis
) else (
  call npx electron-builder --win nsis %~2
)
set "FC_EB_RC=%errorlevel%"
chcp 936 >nul
if not "%FC_EB_RC%"=="0" (
  echo.
  echo [失败] 安装包构建未通过（上方有具体原因）。
  pause
  exit /b 1
)
popd
exit /b 0

rem ============================================================
rem  子程序：asar 守卫（preload/guest-preload/passwords/pw-ipc 缺一个=装完即瘫）
rem  用法：call :check_asar <app.asar 相对路径> <临时清单文件>
rem ============================================================
:check_asar
rem 先转绝对路径：调用方给的是相对项目根的路径（dist\electron_setup_debug\...），
rem 而下面要 pushd electron——不转绝对就会变成 electron\dist\... 找不到。
for %%a in ("%~1") do set "FC_ASAR=%%~fa"
pushd electron
call npx asar list "%FC_ASAR%" > "%~2"
findstr /C:"\preload.js" "%~2" >nul
if errorlevel 1 (
  popd
  echo [失败] app.asar 里没有 preload.js——package.json files 清单漏了，禁止发布
  pause
  exit /b 1
)
findstr /C:"\guest-preload.js" "%~2" >nul
if errorlevel 1 (
  popd
  echo [失败] app.asar 里没有 guest-preload.js——自动填充/保存会静默失效
  pause
  exit /b 1
)
findstr /C:"\passwords.js" "%~2" >nul
if errorlevel 1 (
  popd
  echo [失败] app.asar 里没有 passwords.js——密码存储无法启动
  pause
  exit /b 1
)
findstr /C:"\pw-ipc.js" "%~2" >nul
if errorlevel 1 (
  popd
  echo [失败] app.asar 里没有 pw-ipc.js——密码 IPC 无法注册
  pause
  exit /b 1
)
del "%~2" >nul 2>nul
popd
exit /b 0

rem ============================================================
rem  子程序：internal 目录守卫（托盘的内部功能扩展 electron\internal\tray-extra.js）
rem  用法：call :check_tray_internal <app.asar 相对路径> <临时清单文件> <1=必须在 | 0=必须不在>
rem  内部版缺了它：托盘里额度那一段静默消失（main.js 按文件在不在加载）；
rem  对外版带了它：内网功能进包。两种都是禁止发布
rem ============================================================
:check_tray_internal
for %%a in ("%~1") do set "FC_ASAR=%%~fa"
pushd electron
call npx asar list "%FC_ASAR%" > "%~2"
findstr /C:"\internal\tray-extra.js" "%~2" >nul
set "FC_INT_HIT=%errorlevel%"
del "%~2" >nul 2>nul
popd
if "%~3"=="1" (
  if not "%FC_INT_HIT%"=="0" (
    echo [失败] app.asar 里没有 internal\tray-extra.js——打包清单 files 漏了 internal/**，托盘的内部功能段会静默消失
    pause
    exit /b 1
  )
) else (
  if "%FC_INT_HIT%"=="0" (
    echo [失败] 对外发布版本的 app.asar 里出现了 internal\tray-extra.js——对外版不许带 internal 目录
    pause
    exit /b 1
  )
)
exit /b 0
