# -*- coding: utf-8 -*-
"""installSection.nsh 补丁脚本的守卫（2026-12-03 参照 ZCode）。

打包前 `electron/scripts/patch-nsis-install-section.js` 给 electron-builder 的
模板打一段幂等补丁：详情区 none → listonly，并在四个结构位置插入阶段标记。
不复制整份上游模板（那会在 electron-builder 升级时静默带入旧模板）。

这里钉三件事：
  1. 打补丁真的插进那些位置，且重复打不叠加（幂等）；
  2. restore 能把模板还原成原样（打包中途失败后不留脏）；
  3. **锚点变了必须立即失败**——静默跳过等于「以为有阶段信息、实际什么都没有」，
     是最坏的失败方式（和 a719 那次「样子工程守卫」同一个道理）。
"""
import json
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "electron", "scripts", "patch-nsis-install-section.js")
TEMPLATE = os.path.join(ROOT, "electron", "node_modules", "app-builder-lib",
                        "templates", "nsis", "installSection.nsh")

# 模板原文（真正跑补丁前先读一份干净的；测试不写 node_modules）
_SAMPLE = """!include installer.nsh

InitPluginsDir

${IfNot} ${Silent}
  SetDetailsPrint none
${endif}

StrCpy $appExe "$INSTDIR\\${APP_EXECUTABLE_FILENAME}"

!insertmacro setLinkVars

!insertmacro uninstallOldVersion SHELL_CONTEXT
!insertmacro handleUninstallResult SHELL_CONTEXT

${if} $installMode == "all"
  !insertmacro uninstallOldVersion HKEY_CURRENT_USER
  !insertmacro handleUninstallResult HKEY_CURRENT_USER
${endIf}

SetOutPath $INSTDIR

!insertmacro installApplicationFiles
!insertmacro registryAddInstallInfo
!insertmacro addStartMenuLink $keepShortcuts
!insertmacro addDesktopLink $keepShortcuts
"""


def _node():
    return os.name == "nt" and "node" or "node"


def _run(tmp_path, cmd):
    """真跑那个脚本，但把模板路径指向临时副本（绝不碰 node_modules）。"""
    work = tmp_path / "electron" / "scripts"
    work.mkdir(parents=True, exist_ok=True)
    # 脚本按 __dirname/../node_modules/... 找模板；镜像同样的相对结构
    tdir = tmp_path / "electron" / "node_modules" / "app-builder-lib" \
        / "templates" / "nsis"
    tdir.mkdir(parents=True, exist_ok=True)
    target = tdir / "installSection.nsh"
    if not target.exists():
        target.write_text(_SAMPLE, encoding="utf-8", newline="")
    src = open(SCRIPT, encoding="utf-8").read()
    (work / "patch.js").write_text(src, encoding="utf-8", newline="")
    r = subprocess.run([_node(), str(work / "patch.js"), cmd],
                       cwd=str(tmp_path), capture_output=True, timeout=120)
    return r, target


def test_repo_template_is_still_patchable():
    """仓库里那份真实模板必须还能命中全部锚点——上游一升级就红。

    2026-12-03 修：这条原先拿磁盘上的模板原文直接判「补丁有没有生效」，而模板平时
    就带着补丁——打包.bat 在 electron-builder 之前打、打完不还原（脚本注释写明是
    有意的：模板不入库，重装依赖即恢复）。带补丁时 patchSource 幂等返回原文，
    「打完 == 打之前」恒成立 → 跑过一次打包这条就永远红。现在先还原成干净的再验，
    并把只在真实模板上才验得出的事情一起验：重复打不叠加、还原回原样、
    锚点坏了必须报。全程只读，不写 node_modules。"""
    if not os.path.isfile(TEMPLATE):
        pytest.skip("未装 electron 依赖")
    js = "\n".join([
        "const m=require(%s);" % json.dumps(SCRIPT),
        "const fs=require('fs');",
        "const raw=fs.readFileSync(%s,'utf8');" % json.dumps(TEMPLATE),
        "try {",
        "  const clean=raw.includes(m.MARKER)?m.restoreSource(raw):raw;",
        "  const patched=m.patchSource(clean);",
        "  if(patched===clean){console.error('补丁没生效：干净模板上打完与打之前相同');process.exit(1);}",
        "  if(m.patchSource(patched)!==patched){console.error('补丁不幂等：再打一次结果变了');process.exit(2);}",
        "  if(m.restoreSource(patched)!==clean){console.error('还原不回原样：restoreSource(patch(clean)) !== clean');process.exit(3);}",
        "  let threw=false;",
        "  try { m.patchSource(clean.replace('!insertmacro installApplicationFiles','!insertmacro somethingElse')); }",
        "  catch(e){ threw=true; }",
        "  if(!threw){console.error('对照失败：锚点被改坏却不报错');process.exit(4);}",
        "  console.log(raw.includes(m.MARKER)?'模板当前带补丁（已先还原再验）':'模板当前是干净的');",
        "} catch(e){console.error(String((e&&e.message)||e));process.exit(1);}",
    ])
    # 用脚本自己的校验逻辑（不落盘）
    out = subprocess.run([_node(), "-e", js], capture_output=True, timeout=120)
    assert out.returncode == 0, (
        "真实模板上补丁没生效（锚点变了）/ 不幂等 / 还原不回原样 / 锚点坏了却不报:\n"
        + (out.stdout + out.stderr).decode("utf-8", "replace"))
    assert "模板当前" in out.stdout.decode("utf-8", "replace"), out.stdout


def test_patch_inserts_all_stage_markers(tmp_path):
    r, target = _run(tmp_path, "patch")
    assert r.returncode == 0, (r.stdout + r.stderr).decode("utf-8", "replace")
    s = target.read_text(encoding="utf-8")
    assert "SetDetailsPrint listonly" in s and "SetDetailsPrint none" not in s
    for m in ("customInstallSectionStarted", "customInstallCleanupStarted",
              "customInstallCleanupCompleted", "customInstallExtractStarted",
              "customInstallExtractCompleted", "customInstallShortcutsStarted",
              "customInstallShortcutsCompleted"):
        assert "!insertmacro " + m in s, m


def test_patch_is_idempotent_and_restore_is_exact(tmp_path):
    r, target = _run(tmp_path, "patch")
    assert r.returncode == 0
    once = target.read_text(encoding="utf-8")
    # 再打一次：字节完全不变（幂等）
    r2, _ = _run(tmp_path, "patch")
    assert r2.returncode == 0
    assert target.read_text(encoding="utf-8") == once
    # restore 还原成原样
    r3, _ = _run(tmp_path, "restore")
    assert r3.returncode == 0
    assert target.read_text(encoding="utf-8").replace("\r\n", "\n") == \
        _SAMPLE.replace("\r\n", "\n")


def test_restore_is_exact_on_crlf_template(tmp_path):
    """CRLF 模板也必须还原干净（2026-12-03 对抗审计：原实现只处理 LF）。

    实测当时的后果：marker、注释、7 个宏块全部残留 → main() 看到 MARKER 还在
    就跳过补丁，写回半截模板。阶段信息不会丢（宏块位置本来就对），但 restore
    名不副实，后人会以为它能把模板恢复原状。
    """
    target = (tmp_path / "electron" / "node_modules" / "app-builder-lib"
              / "templates" / "nsis" / "installSection.nsh")
    target.parent.mkdir(parents=True, exist_ok=True)
    crlf = _SAMPLE.replace("\n", "\r\n")   # _SAMPLE 是 LF 写的多行串
    target.write_bytes(crlf.encode("utf-8"))
    r, target = _run(tmp_path, "patch")
    assert r.returncode == 0, (r.stdout + r.stderr).decode("utf-8", "replace")
    r2, _ = _run(tmp_path, "restore")
    assert r2.returncode == 0
    got = target.read_bytes().decode("utf-8")
    assert got == crlf, "CRLF 模板还原后不等于原文：\n" + got[:400]


def test_patch_fails_loudly_when_anchor_moves(tmp_path):
    """锚点没了必须报错退出——静默跳过是最坏的失败。"""
    r, target = _run(tmp_path, "patch")
    assert r.returncode == 0
    # 先把已打的还原掉，再破坏锚点
    _run(tmp_path, "restore")
    s = target.read_text(encoding="utf-8").replace(
        "!insertmacro installApplicationFiles", "!insertmacro somethingElse")
    target.write_text(s, encoding="utf-8", newline="")
    r2, _ = _run(tmp_path, "patch")
    assert r2.returncode != 0, "锚点变了却静默通过——阶段信息会全部消失"
    out = (r2.stdout + r2.stderr).decode("utf-8", "replace")
    assert "缺少预期锚点" in out


def test_packing_hook_runs_the_patch():
    """打包入口必须先打补丁再调 electron-builder，否则阶段信息全无。"""
    bat = open(os.path.join(ROOT, "打包.bat"), "rb").read()
    try:
        text = bat.decode("gbk")
    except UnicodeDecodeError:
        text = bat.decode("utf-8", "replace")
    assert "patch-nsis-install-section.js" in text, (
        "打包.bat 没调用 NSIS 补丁脚本——安装详情窗口会退回「只有静态文案」")
    assert text.index("patch-nsis-install-section.js") < text.index(
        "electron-builder --win nsis"), "补丁必须在 electron-builder 之前跑"
