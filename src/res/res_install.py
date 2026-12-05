# -*- coding: utf-8 -*-
"""统一离线资源安装执行器（v4.1）。

职责边界（刻意的）：本模块**只做编排**，不重复实现安装动作——具体的
「msiexec 装 Node / Inno 装 Git / 铺 claude-code / pip 补 wheel」全部
复用 claude_setup 里的既有函数（那些逻辑经过多轮实机验证，重写只会引入
回归）。这里负责：

  1. 打开 `.fcpk` → 解到临时 staging（按 kind 只解需要的）
  2. 按「先决条件优先」的顺序调用对应安装器
  3. 进度/日志回调转给调用方（前端安装面板的轮询）
  4. 装完清理 staging

安装顺序（有真实先决依赖）：
  node → git → claude → codegraph → onlyoffice → pydeps

换壳 P4：WebView2/.NET 已随 pywebview 链一起退役，不再属于工具依赖。
"""
import os
import shutil
import subprocess
import tempfile
import threading
import time
from src.core import capability as _cap

# a595：fcpk 不再顶层导入——它带 pycryptodome（Crypto）依赖，顶层 import
# 会让「缺 Crypto 的源码机器」连在线安装都起不来（在线安装根本不碰 .fcpk，
# pydeps 在线装完 Crypto 后离线包功能自愈）。fcpk 改在真正用它读包的
# read_manifest / install_from 内惰性导入。

# 各 kind 在包内的目录前缀（与打包侧一致）
# 对抗审 a206B P3：_KIND_DIRS 全仓无消费（死配置）——包内前缀与释放路径
# 的一致性由打包/安装两侧约定保证（build.py 的 arc 前缀 ↔ 各 installer
# 的落位），此处删除防误导。约定备忘：webview2→webview2/、bili→bili/、
# dotnet/node/git→install/、claude→claude-code/、pydeps→pydeps/

# 安装顺序：先决条件在前
# a407（用户令）：billion-context 移出安装库——内网装不上是常态，
# 唯一入口=代理面板联网下载（proxy.py /api/proxy/bili_install）。旧资源包
# 里的 bili/ 段随 ORDER 摘除而自然跳过（不解包不报错）
# D（2026-11-23 用户拍板）：electron 入列——**源码形态**离线起壳
# （正式包与调试包都是安装包、壳自带；2026-12-02 用户更正）
ORDER = ["node", "electron", "git", "claude", "codegraph", "onlyoffice", "pydeps",
         # D07：文档工具的三项走离线资源包（设计 6.9.2），排在 pydeps 之后
         "pandoc", "poppler", "libreoffice"]
# 文档运行时与 qpdf（2026-11-30 用户令 D29「调试机是一切资源的源头，不允许要手动
# 跑脚本」）：这两项随安装包自带，不在资源包里；可安装包里的它们就是从调试机的
# docenv\ 出的——调试机上装不上，打出来的包就不带。所以源码形态下给一条「制作」
# 通道：安装器就是调 tools/build_docenv.py（它幂等、事务化）。安装包形态没有这条
# 通道：终端用户本来就该在包里，缺了是安装包不完整。
DOCENV_KINDS = ("docenv", "qpdf")
# 在线安装的可装集合与顺序（install_online 按它排）：文档运行时排最前——它是所有
# 文档技能的前提，而且小；LibreOffice 最慢，留在最后
_ONLINE_ORDER = ["docenv", "qpdf"] + ORDER
# 文档运行时的两个下载项在哪（与 tools/build_docenv.py 的 PY_EMBED / QPDF 同源，改一处
# 要同步；tests/test_doc_probes.py 有用例比对候选里的官方地址）。值是相对官方站点的路径
DOCENV_DL = {
    "docenv": "3.12.10/python-3.12.10-embed-amd64.zip",                       # 相对 python.org/ftp/python
    "qpdf": "qpdf/qpdf/releases/download/v12.4.2/qpdf-12.4.2-msvc64.zip",     # 相对 github.com
}


class InstallError(Exception):
    pass


class InstallCancelled(Exception):
    """用户点了进度条取消。外层据此报「已取消」而不是失败。"""


def runtime_root():
    """离线资源解包落点（res_boot.app_dir()/offline_runtime）。"""
    from .res_boot import app_dir
    return os.path.join(app_dir(), "offline_runtime")


def read_manifest(path):
    """只读包内元信息（段表要口令，但这份是公开的包描述）。

    返回 fcpk.FcpkReader.table 的 resources 段；打不开则抛 FcpkError。
    """
    from . import fcpk
    r = fcpk.FcpkReader(path)
    try:
        return {"entries": [e["path"] for e in r.entries],
                "resources": r.table.get("resources") or [],
                "created": r.table.get("created") or ""}
    finally:
        r.close()


def install_from(path, kinds=None, log=None, progress=None, should_cancel=None,
                 force=False):
    """从 `.fcpk` 安装资源。

    path     : 资源包文件
    kinds    : 只装这些（None=全部）。顺序仍按 ORDER。
    log      : callable(str)，阶段日志
    progress : callable(done, total, label)
    should_cancel : callable() -> bool，每个 kind 开始前与解包块之间查询；
                    返回 True 则抛 InstallCancelled（全审 C1：早前进度条的
                    「取消」按钮完全没接线，用户点了安装照跑还自动重启）
    force    : 强制重装（用户需求「一键重装对应依赖」）。只对 node/git 生效：
               它们平时「已存在就跳过」，force 时重跑安装器；
               claude/pydeps 本就恒覆盖/幂等，无需区分。

    返回 {"installed": [...], "skipped": [...], "errors": {kind: msg},
          "absent": [...]}
    其中 absent 是「请求了但包内根本没有」的 kind（与 skipped 里「已存在
    无需安装」的项区分）——调用方必须据此判失败，否则子集包会被误判成功。
    单个资源装失败**不中断**其余——某个装不上（比如无管理员装不了 .NET）
    不该把已经装好的 Node 也回滚。
    """
    say = log or (lambda _m: None)
    from . import fcpk
    # a32x（对抗审 P1）：cs._log 的旧读者（/api/claude/setup_poll）已随 zip
    # 通道退役删除，但 _install_node_from/_install_git_from/_install_pydeps/
    # _download 里 27 处排障日志仍在走 _log。把 say 灌进它的 sink，这些
    # "msiexec 退出码 1603""改用免安装 zip""pip 尾部输出"才会显示在安装面板
    _cs = _cap.require("harness", "claude_setup")
    # a325R（第2轮对抗审 P1）：保存旧值并在 finally 恢复。原来无条件置 None，
    # 且注入点在同 try 之外——inspect 失败 / FcpkReader 构造抛错时 finally 根本
    # 不执行，sink 永久残留指向已结束任务的 say，后续日志全灌进死回调。
    _prev_sink = _cs._log_sink
    _cs._log_sink = say
    cur = [0]

    def prog(done, total, label=""):
        # a355R（第21轮）：done=None 表示「不确定进度」阶段（跑外部安装器、
        # 复制上万小文件），前端显示流动条纹而不是一个不动的百分比。
        if done is not None:
            cur[0] = done
        if progress:
            progress(done, total, label)

    info = fcpk.inspect(path)
    if not info.get("ok"):
        _cs._log_sink = _prev_sink
        raise InstallError(info.get("err") or "资源包无法读取")
    say("资源包：%.0f MB，%d 个文件" % (info["size"] / 1048576.0,
                                       info.get("entries", 0)))

    want = [k for k in ORDER if (kinds is None or k in kinds)]
    res = {"installed": [], "skipped": [], "errors": {}, "absent": []}

    def _ck():
        if should_cancel and should_cancel():
            raise InstallCancelled("用户取消安装")

    try:
        reader = fcpk.FcpkReader(path)
    except Exception:
        _cs._log_sink = _prev_sink
        raise
    staging = None
    try:
        have = {e["kind"] for e in reader.entries}
        plan = [k for k in want if k in have]
        for k in want:
            if k not in have:
                res["skipped"].append(k)
                # a325R：单独记「包内根本没有」，与「已存在无需安装」区分开。
                # 调用方（res_boot 的启动闸门）必须能看出"这个包装不全"，
                # 否则会误判成功 → 重启 → 再拦 → 死循环。
                res["absent"].append(k)
                say("跳过 %s：包内不含该资源" % k)

        # 全审 N5：进度总量必须按**本次要装的子集**算。早前一律用整包
        # plain_len，只装 pydeps（10MB）时分母是 1.07GB → 进度条几乎停在
        # 0%，最后一跳才硬拉满，形同虚设。
        # mode=link 的 entry 不产生进度字节（只做硬链接，见 fcpk.extract_all），
        # 计入分母会让进度永远到不了 100%（实测全量包 link 重复计重 258MB）。
        sub_total = sum(int(e.get("size") or 0) for e in reader.entries
                        if e.get("kind") in set(plan)
                        and e.get("mode") != "link") or 1

        # 对抗审 a206B P2/P3：staging 挪到 exe 同盘——原 %TEMP% 跨盘时
        # claude-code 长路径（实测树内最长 175 字符 + TEMP 前缀 60 = 236/260，
        # 内网默认 LongPaths=0 时再长一点即爆）且任何整目录 move 必跨卷；
        # 同盘短前缀双防。exe 目录不可写时回退 TEMP（降级不阻断）
        try:
            from .res_boot import app_dir as _ad
            _stage_base = os.path.join(_ad(), ".fcpk_stage")
            os.makedirs(_stage_base, exist_ok=True)
            staging = tempfile.mkdtemp(prefix="s_", dir=_stage_base)
        except OSError:
            staging = tempfile.mkdtemp(prefix="fcpk_stage_")
        _ck()
        # 对抗审 a206B P1：staging 在 %TEMP%（常为 C 盘）而工具常解压在
        # D/E 盘——整目录 os.replace 跨卷必炸（WinError 17 实测）。bili 改
        # webview2 同款：直接解到 runtime_root()（arc 前缀 bili/ 天然落
        # offline_runtime/bili/），不经 staging 不 move
        # a407：bili 解包分支移除（移出安装库）
        # 其余资源解到同一 staging（安装器需要同目录，如 node zip 与 msi 同层）
        rest = [k for k in plan]
        if rest:
            say("解包安装资源（%s）…" % "/".join(rest))
            # 从已解出的字节起步——extract_all 内部 done 从 0 计，不加重
            # 基准的话 webview2 解完后再解 rest，进度条会往回跳（N5 实测
            # 4MB → 1MB）
            base = cur[0]
            _rest_pct = [-1]
            def _rest_prog(d, t, p):
                prog(base + d, sub_total, p)
                if t > 0:
                    _p = int(d * 10 // t) * 10
                    if _p > _rest_pct[0] and _p < 100:
                        _rest_pct[0] = _p
                        prog(base + d, sub_total,
                             "解包其余 %d%%（%.0f / %.0f MB）" % (
                                 _p, d / 1048576, t / 1048576))
            reader.extract_all(staging, kinds=rest,
                               progress=_rest_prog,
                               should_cancel=should_cancel)
        total = sub_total or 1
        # 包里声明的各项版本（三项才有，打包侧从取包记录里带进来）：安装器据此
        # 判断「已装且版本一致」才跳过（设计 6.9.2，自审 D-9）。旧包没有这个字段
        pkg_ver = {str(x.get("kind")): str(x.get("version") or "")
                   for x in (reader.table.get("resources") or [])
                   if isinstance(x, dict) and x.get("kind")}
        for k in rest:
            _ck()
            fn = _INSTALLERS.get(k)
            if not fn:
                res["skipped"].append(k)
                continue
            try:
                # a355R（第21轮）：安装器阶段没有字节进度可报（跑外部 exe /
                # 复制上万小文件，几分钟到十几分钟），此前前端进度条一动不动，
                # 形同卡死。这里先推一条「不确定进度」（done=None），装完再
                # 回到字节口径。只有支持回调的安装器才传，其余保持原签名。
                if fn in _PROGRESSIVE:
                    if k in _DOC_TOOLS:
                        ok = fn(staging, say, force, prog=prog,
                                pkg_ver=pkg_ver.get(k, ""))
                    else:
                        ok = fn(staging, say, force, prog=prog)
                else:
                    _beat = _Heartbeat(prog, k)
                    _beat.start()
                    try:
                        ok = fn(staging, say, force)
                    finally:
                        _beat.stop()
                if ok:
                    res["installed"].append(k)
                    say("✓ %s 完成" % k)
                else:
                    res["skipped"].append(k)
                    say("· %s 已存在或无需安装" % k)
            except Exception as e:
                res["errors"][k] = str(e)[:300]
                say("✗ %s 失败：%s" % (k, e))
            finally:
                # 回到字节口径：下个 kind 的进度从真实累计值继续
                prog(cur[0], total, "")
        prog(total, total, "完成")
        writer_state = {"installed_at": _now(),
                        "package": os.path.basename(path),
                        "installed": res["installed"],
                        "skipped": res["skipped"],
                        "errors": res["errors"]}
        _merge_state(writer_state)
        return res
    except fcpk.Cancelled:
        raise InstallCancelled("用户取消安装")
    finally:
        reader.close()
        if staging and os.path.isdir(staging):
            shutil.rmtree(staging, ignore_errors=True)
        # a325R：恢复而不是置 None——嵌套/重复调用时不误摘外层 sink
        _cs._log_sink = _prev_sink


# ------------------------------------------------------------------ 各资源

def _install_electron(staging, say, force=False, prog=None):
    """D（2026-11-23 用户拍板）：Electron 运行时离线落位。

    资源包内是官方 dist zip（electron-v<ver>-win32-x64.zip，~150MB），install_from
    已经把它解到 staging 里。落点 runtime_root()/electron/：解包出 electron.exe
    （run.bat 识别 offline_runtime/electron/electron.exe 直接起壳，免 npm/网络）。
    已装（electron.exe 在、且写了完成标记）默认跳过；force 重解。纯文件操作，无需提权。

    签名对齐安装器的约定 (staging, say, force=False, prog=None)、结果由调用方记
    （2026-12-01 修）：a683 换壳重构把它改了一半——函数体用上了 force，签名却还是
    老约定的 reader/staging/cur/…，还自己再解一遍包、自己写结果。Cython 编译期直接
    报「未声明的名字 force」，release 打包从此出不了包；Python 运行时走到「已装」
    那一行也会 NameError。它一直没有测试，所以此前没被发现。

    落位是事务化的：先解到旁边的 <落点>.new-<进程号>/，验过 electron.exe 才换位；
    换不上把旧的搬回去。原先是先删掉现有的再解包——解出来是坏包时，用户现有的
    运行时就没了。"""
    import zipfile
    root = runtime_root()
    dst = os.path.join(root, "electron")
    marker = os.path.join(root, ".electron_ok")
    if os.path.isfile(os.path.join(dst, "electron.exe")) and os.path.isfile(marker):
        if not force:
            say("· Electron 运行时已安装，跳过（删 offline_runtime/.electron_ok 可重装）")
            return False
    zp = _find(staging, "electron-v", ".zip")
    if not zp:
        raise InstallError("包内无 Electron 运行时 zip")
    say("解出 Electron 运行时 → %s …" % dst)
    os.makedirs(root, exist_ok=True)
    tmp = dst + ".new-%d" % os.getpid()
    shutil.rmtree(tmp, ignore_errors=True)
    bak = ""
    try:
        with zipfile.ZipFile(zp) as z:
            z.extractall(tmp)
        if not os.path.isfile(os.path.join(tmp, "electron.exe")):
            raise InstallError("Electron 解包校验失败（缺 electron.exe）")
        if os.path.isdir(dst):
            # 先把旧的改名让位，而不是删：改不了名（壳正在运行、文件被占用）就停在
            # 这一步，旧的原样；换位失败还能搬回去
            bak = dst + ".old-%d" % os.getpid()
            _rename_wait(dst, bak, _RENAME_WAIT_OLD, say)
        try:
            # 换位走 _rename_wait：刚解出的运行时里是大 exe，安全软件要扫好几秒，
            # 这期间改整个目录的名字报 WinError 5（2026-12-03 对抗审计 D 实测到偶发
            # 的 PermissionError，位置正是 electron.new-<pid> 这一步）。Pandoc 那次
            # 同病根的事故修在别的安装器上，这里当时漏了——裸调 os.replace
            _rename_wait(tmp, dst, _RENAME_WAIT_NEW, say)
        except OSError:
            if bak:
                _rename_wait(bak, dst, _RENAME_WAIT_OLD, say, op=os.rename)
            raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if bak:
        shutil.rmtree(bak, ignore_errors=True)
    try:
        os.remove(marker)
    except OSError:
        pass
    with open(marker, "w", encoding="utf-8") as f:
        f.write("ok")
    return True


def _install_node(staging, say, force=False):
    cs = _cap.require("harness", "claude_setup")
    if not force and (shutil.which("node.exe") or shutil.which("node")):
        say("· Node 已存在，跳过")
        return False
    if force and (shutil.which("node.exe") or shutil.which("node")):
        say("· Node 已存在，强制重装（MSI 就地升级；无权限时退化为解压覆盖）")
    msi = _find(staging, "node-v", ".msi")
    if not msi:
        raise InstallError("包内无 Node 安装器")
    cs._install_node_from(msi)      # 内部含 MSI 1603 → zip 免安装版兜底
    if not (shutil.which("node.exe") or shutil.which("node")):
        raise InstallError("Node 安装失败（MSI 无权限且包内无 zip）")
    return True


def _install_git(staging, say, force=False):
    cs = _cap.require("harness", "claude_setup")
    if not force and cs._git_ok():
        say("· Git 已存在，跳过")
        return False
    if force and cs._git_ok():
        say("· Git 已存在，强制重装（Inno 静默覆盖）")
    exe = _find(staging, "Git-", ".exe")
    if not exe:
        raise InstallError("包内无 Git 安装器")
    cs._install_git_from(exe)
    if not cs._git_ok():
        raise InstallError("Git 安装失败")
    return True


def _install_codegraph(staging, say, force=False, prog=None):
    """a360（用户令工具内置）：codegraph 平台 bundle 铺到 %APPDATA%\\npm\\
    node_modules\\@colbymchenry\\codegraph-win32-x64（npm 标准位——用户日后
    npm install -g 可无缝覆盖升级；bundle 自带 node.exe，零 npm 依赖运行）。
    幂等：版本相同跳过；旧版本先备份成功后删（claude 同款 B4 教训）。"""
    import json
    import time
    src = os.path.join(staging, "codegraph")
    if not os.path.isfile(os.path.join(src, "node.exe")):
        raise InstallError("包内无 codegraph 目录（缺 node.exe）——资源包版本过旧")

    def _ver(d):
        try:
            with open(os.path.join(d, "lib", "package.json"), encoding="utf-8") as f:
                return json.load(f).get("version") or ""
        except Exception:
            return ""

    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        raise InstallError("无 APPDATA 环境变量")
    dst = os.path.join(appdata, "npm", "node_modules", "@colbymchenry",
                       "codegraph-win32-x64")
    if not force and _ver(src) and _ver(src) == _ver(dst):
        say("codegraph %s 已是最新，跳过" % _ver(dst))
        return
    say("复制 codegraph → %s（约 250MB）…" % dst)
    bak = ""
    if os.path.isdir(dst):
        bak = dst + ".old-%d" % int(time.time())
        try:
            _rename_wait(dst, bak, _RENAME_WAIT_OLD, say)    # 挪开撞上扫描时等；真在运行等多久都没用
        except OSError as e:
            raise InstallError("无法替换现有 codegraph（可能正在运行）：%s" % e)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        if prog:
            prog(None, 0, "复制 codegraph（%d 个文件）" % _count_files(src))
        _copy_tree_with_links(
            src, dst,
            progress=(lambda n, t: prog(n, t, "复制 codegraph")) if prog else None)
    except Exception:
        # R34-3R（复验维持实锤：node.exe 是 walk+sorted 复制顺序第一个文件，
        # 多数失败形态它已落盘 →「缺 node.exe」判定恒 False 不还原——残缺
        # 安装被幂等判断读残缺 package.json 误判「已是最新」永久化）。
        # 失败分支无条件清场：有 bak 恒还原；无 bak 清掉残缺 dst（下次
        # 重装全新复制，不落半成品）
        try:
            import shutil as _sh2
            if os.path.isdir(dst):
                _sh2.rmtree(dst, ignore_errors=True)
            if bak and os.path.isdir(bak):
                _rename_wait(bak, dst, _RENAME_WAIT_OLD, say, op=os.rename)   # 失败自动搬回（claude B4 同款）
                say("  安装失败，已还原原有 codegraph")
            else:
                say("  安装失败，已清除残缺副本")
        except OSError:
            pass
        raise
    if bak:
        import shutil as _sh
        try:
            _sh.rmtree(bak)
        except OSError:
            pass
    say("✓ codegraph %s 安装完成" % _ver(dst))


def _install_claude(staging, say, force=False, prog=None):
    """铺 claude-code 包到 %APPDATA%\\npm\\node_modules（npm 标准位）+ shim。

    全审 B4/B5 实锤（严重）两处修正：
    - 早前先 rmtree 目标再 copytree，装出空壳（包内只有 exe）时等于把
      用户**现有可用安装**替换成坏的；改为先搬到 .old-<ts> 备份，成功后
      删，失败自动搬回。
    - 早前经 shutil.copytree 从 staging 复制，硬链接不保留 → claude.exe
      两份 540MB 各自落盘，"省空间"承诺失效。改为自己遍历，按 fcpk 的
      link 语义在同卷用 os.link（跨卷自动退化 copy2）。
    - 补 _verify_claude_runs 硬验证：装上≠能跑，装坏的必须报错而不是报成功。
    """
    cs = _cap.require("harness", "claude_setup")
    src = os.path.join(staging, "claude-code")
    if not os.path.isdir(os.path.join(src, "bin")):
        raise InstallError("包内无 claude-code 目录（或含 bin 子目录）")
    if not os.path.isfile(os.path.join(src, "package.json")):
        raise InstallError("包内 claude-code 不完整（缺 package.json）——"
                           "资源包版本过旧，请用新版工具重新打包")

    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        raise InstallError("无 APPDATA 环境变量")
    dst = os.path.join(appdata, "npm", "node_modules", "@anthropic-ai",
                       "claude-code")

    say("复制 claude-code → %s（几百 MB，需几分钟）…" % dst)
    bak = ""
    if os.path.isdir(dst):
        import time
        bak = dst + ".old-%d" % int(time.time())
        say("  现有安装已备份 → %s" % os.path.basename(bak))
        try:
            _rename_wait(dst, bak, _RENAME_WAIT_OLD, say)    # 挪开撞上扫描时等；真在运行等多久都没用
        except OSError as e:
            raise InstallError("无法替换现有 claude-code（可能正在运行）：%s" % e)
    os.makedirs(os.path.dirname(dst), exist_ok=True)

    try:
        # a355R（第21轮）：复制 685MB / 12000+ 小文件在 Windows 上要几分钟，
        # 此前没有任何反馈。按文件数报进度（字节口径在这里失真：硬链接不
        # 产生字节，剩下几万个 link 会让百分比永远差一截）。
        if prog:
            prog(None, 0, "复制 claude-code（%d 个文件）" % _count_files(src))
        _copy_tree_with_links(
            src, dst,
            progress=(lambda n, t: prog(n, t, "复制 claude-code"))
            if prog else None)
        cs._make_npm_shims(dst)
        cs._ensure_npm_path()
        try:
            cc = _cap.lookup("harness", "claude_conn")
            cc._exe_cache = None
        except Exception:
            pass
        say("  验证 claude --version …")
        cs._verify_claude_runs(os.path.join(dst, "bin", "claude.exe"))
    except Exception:
        # 失败回滚（对抗审 P1）：早前 rmtree(ignore_errors) 后目录非空时
        # os.replace(目录) 必败且被静默吞——现有安装被毁还不报。现：清不净
        # 就把半成品改名让路，恢复失败必须说出来
        shutil.rmtree(dst, ignore_errors=True)
        if bak and os.path.isdir(bak):
            try:
                if os.path.isdir(dst):
                    import time as _t
                    _rename_wait(dst, dst + ".broken-%d" % int(_t.time()),
                                 _RENAME_WAIT_OLD, say)
                _rename_wait(bak, dst, _RENAME_WAIT_OLD, say, op=os.rename)   # 正式位置被占就得失败，不盖
                say("  已回滚到原有安装")
            except OSError as e:
                say("  回滚失败：%s（原备份仍在 %s）" % (e, bak))
        raise
    if bak:
        shutil.rmtree(bak, ignore_errors=True)
    return True


def _count_files(root):
    """目录树里的文件数（进度分母用；数不清按 0 处理，只影响显示）。"""
    n = 0
    try:
        for _r, _d, fs in os.walk(root):
            n += len(fs)
    except OSError:
        pass
    return n


def _copy_tree_with_links(src, dst, progress=None):
    """复制目录树，**保留包内的同内容去重**（fcpk 写入时的 link entry）。

    打包侧对两个字节相同的 claude.exe 只存一份、另一条标 link；解到
    staging 时用 os.link 落地。这里如果直接 copytree 就会把硬链接拆成
    两份独立文件（270MB×2）。做法：先按 size+inode 记录「已复制源」，
    目标树上遇到同 inode 的源就 os.link 到已落地的那个；跨卷失败退
    化 copy2。绝不因链接失败阻断安装。

    a355R（第21轮）：加 progress(n, total)——claude 685MB / 12000+ 小文件
    的复制在 Windows 上要几分钟，此前**零反馈**，用户只能硬等（实锤：
    设置页进度条停在解包完成的位置一动不动）。按文件数推进，不按字节——
    os.link 不产生字节、按字节算末尾几万个链接会让进度永远差一点。
    """
    os.makedirs(dst, exist_ok=True)
    total = _count_files(src)
    done = 0
    seen = {}       # (st_dev, st_ino) -> 已落地的目标路径
    for r, ds, fs in os.walk(src):
        ds.sort()
        rel = os.path.relpath(r, src)
        out_dir = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(out_dir, exist_ok=True)
        for f in sorted(fs):
            sp = os.path.join(r, f)
            dp = os.path.join(out_dir, f)
            done += 1
            try:
                st = os.stat(sp)
            except OSError:
                if progress:
                    progress(done, total)
                continue
            key = (st.st_dev, st.st_ino)
            prev = seen.get(key)
            if prev and os.path.isfile(prev):
                try:
                    os.link(prev, dp)
                    if progress:
                        progress(done, total)
                    continue
                except OSError:
                    pass        # 跨卷/不支持 → 落到下面正常复制
            shutil.copy2(sp, dp)
            seen[key] = dp
            if progress:
                progress(done, total)


def _install_pydeps(staging, say, force=False):
    cs = _cap.require("harness", "claude_setup")
    d = os.path.join(staging, "pydeps")
    if not os.path.isdir(d):
        return False
    before = os.listdir(d)
    if not any(f.endswith((".whl", ".tar.gz")) for f in before):
        return False
    cs._install_pydeps(d)
    return True



def _bili_reprobe(say=None):
    """装完即时重探（对抗审 a206B P2）：proxy 的 BILI_NODE/ENTRY/ERR 是
    模块加载时一次性赋值——不重探则装完仍报"未安装"，需重启工具。"""
    try:
        from src.net import proxy as _px
        _px.bili_reprobe()
        if say: say("· 压缩引擎检测已刷新（无需重启工具）")
    except Exception as e:
        if say: say("· 压缩引擎检测刷新失败（重启工具后生效）：%s" % e)


def _install_onlyoffice(staging, say, force=False):
    """OnlyOffice DS（a309R：word/excel/ppt 全功能编辑）。可选组件——
    已装跳过；包内安装器静默装（Inno /VERYSILENT，弹 UAC 确认框约 10 分钟
    含字体生成）。失败只记 errors 不阻断其余资源（res_install 编排语义）"""
    from .res_boot import probe_onlyoffice
    st, _v, _m = probe_onlyoffice()
    if st == "ok":
        say("· OnlyOffice DS 已安装（localhost:80 在线），跳过")
        return False
    if force:
        say("· OnlyOffice 强制重装（静默覆盖）")
    exe = _find(staging, "onlyoffice-documentserver", ".exe")
    if not exe:
        raise InstallError("包内无 OnlyOffice 安装器")
    import subprocess as _sp
    say("静默安装 OnlyOffice DS（873MB，含字体生成约 10 分钟）…")
    say("  将弹 UAC 提权确认框，请点「是」")
    rc = _sp.call([exe, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                  creationflags=0x08000000, timeout=1800)
    st2, _v2, _m2 = probe_onlyoffice()
    if rc != 0 and st2 != "ok":
        raise InstallError("OnlyOffice 安装失败（退出码 %s）——可手动安装：%s"
                           % (rc, exe))
    return True


# ------------------------------------------------------------------ 工具

def _find(root, *parts):
    """在 staging 里按**文件名片段**找（包内文件名带版本号）。

    全审 A4 实锤（致命）：早前 `pat = "".join(parts)` 把 ("node-v",".msi")
    拼成 `node-v.msi` 再 `*node-v.msi*`——真实文件名 `node-v24.19.0-x64.msi`
    永远不匹配，node/git 离线安装 100% 失败。正确做法是每段都当独立片段
    做 `*片段*` 再串联。"""
    import glob
    pat = "*" + "*".join(parts) + "*"
    hits = [h for h in glob.glob(os.path.join(root, "**", pat),
                                 recursive=True) if os.path.isfile(h)]
    return sorted(hits)[-1] if hits else ""


def _now():
    import datetime
    return datetime.datetime.now().isoformat(timespec="seconds")


def _merge_state(d):
    from . import res_boot
    res_boot._write_state(d)


# ------------------------------------------------- 文档工具（D07，设计 6.9）
# 资源包里的三项：Pandoc、Poppler、LibreOffice。包内是 offline_assets/<kind>/
# 的整树镜像，解到 staging/<kind>/。安装 = 整棵目录落位到
# offline_runtime/<kind>/，入口文件在才算装好，然后写 .<kind>_ok 标记。
# 落位的路径与 res_boot 的探测、doc_tools 的 PATH 注入是同一份
# （doc_tools.tool_paths），三处不会漂。

# kind -> (相对 runtime_root/<kind>/ 的入口文件, 中文名)
_DOC_TOOLS = {
    "pandoc": ("pandoc.exe", "Pandoc"),
    # poppler-windows 的目录是 Library\bin（大写 L）；Windows 不分大小写
    "poppler": (os.path.join("library", "bin", "pdftoppm.exe"), "Poppler"),
    "libreoffice": (os.path.join("program", "soffice.exe"), "LibreOffice"),
}


def _doc_tool_marker(kind):
    return os.path.join(runtime_root(), "." + kind + "_ok")


def doc_tool_installed(kind):
    """入口文件与标记都在才算已装（删掉标记可触发重装，同 electron）。"""
    entry = _DOC_TOOLS.get(kind)
    if not entry:
        return False
    return (os.path.isfile(os.path.join(runtime_root(), kind, entry[0]))
            and os.path.isfile(_doc_tool_marker(kind)))


def _doc_tool_version(kind):
    """已装的版本：装完探测到的版本号写在标记文件里。没装、或当时没探到版本，返回空串。"""
    if not doc_tool_installed(kind):
        return ""
    try:
        with open(_doc_tool_marker(kind), "r", encoding="utf-8") as f:
            v = f.read().strip()
    except OSError:
        return ""
    return "" if v == "ok" else v


def _doc_tool_skip(kind, label, pkg_ver, say):
    """已装的前提下，这次要不要跳过（设计 6.9.2：已装且**版本一致**才跳过）。

    pkg_ver 是资源包 / 在线规格里这一项的版本。任一边没有版本号就当「不知道」，
    按原来的规矩跳过——不凭一个空字符串去覆盖一份能用的安装。
    返回 True 表示跳过。"""
    have = _doc_tool_version(kind)
    if pkg_ver and have and have != pkg_ver:
        say("· %s 已装 %s，这次的是 %s——换过去" % (label, have, pkg_ver))
        return False
    say("· %s 已安装（%s），跳过（删 offline_runtime/.%s_ok 可重装）"
        % (label, have or "版本号没记到", kind))
    return True


def _link_or_copy_tree(src, dst, progress=None):
    """整棵目录落位：同一卷上用硬链接（秒级完成，也不占双倍空间——
    LibreOffice 1.6GB、上万个文件），跨卷退化为复制。staging 随后被删掉时
    只减链接数，落位的文件不受影响。progress(n, total) 按文件数推进。"""
    os.makedirs(dst, exist_ok=True)
    total = _count_files(src)
    done = 0
    for r, ds, fs in os.walk(src):
        rel = os.path.relpath(r, src)
        out_dir = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(out_dir, exist_ok=True)
        for f in sorted(fs):
            sp = os.path.join(r, f)
            dp = os.path.join(out_dir, f)
            done += 1
            try:
                os.link(sp, dp)
            except OSError:
                shutil.copy2(sp, dp)
            if progress:
                progress(done, total)


def _sweep_doc_tool_leftovers(kind, say):
    """清掉 <kind>.new-* / <kind>.old-* 残骸（2026-11-30 自审 D-14）。

    正常路径上它们在 place_doc_tool 里当场清；进程被杀、或回滚失败后才会留下。
    LibreOffice 一份 1.6GB，不清的话 offline_runtime\\ 每中断一次多一份。
      · .new-* 是没落位的新内容，半截的，任何时候都清；
      · .old-* 而**正式位置空着**：上次安装走到一半被打断（旧的挪开了、新的
        没就位），它就是用户唯一还能用的旧安装——先搬回去，不清；
      · .old-* 而正式位置有东西：上一次安装其实成功了，它只是没来得及清。
    删不掉的（正被占用）留着并说一声。"""
    root = runtime_root()
    dst = os.path.join(root, kind)
    if not os.path.isdir(root):
        return
    for name in sorted(os.listdir(root)):
        p = os.path.join(root, name)
        if not (name.startswith(kind + ".new-") or name.startswith(kind + ".old-")):
            continue
        if name.startswith(kind + ".old-") and not os.path.isdir(dst):
            try:
                # 带上界重试，不能裸调：目录里有文件正被安全软件扫（刚落盘的 exe 要扫
                # 好几秒）时改名整个目录报 WinError 5，一次失败就把用户唯一还能用的旧
                # 版本留在了备份里（2026-12-03 全量测试偶发红实锤：刚建的 pandoc.exe
                # 正被扫，rename 失败被静默吞掉）
                _rename_wait(p, dst, _RENAME_WAIT_OLD, say, op=os.rename)
                say("· 上次安装中断了，先把原来的 %s 放回 %s" % (kind, dst))
            except OSError:
                say("· 上次安装中断了，原来的 %s 没能放回 %s（可能正被占用）——"
                    "它还在 %s 里，本次安装照常放进新的" % (kind, dst, p))
            continue
        shutil.rmtree(p, ignore_errors=True)
        if os.path.exists(p):
            say("· 上次安装留下的 %s 没删掉（可能正被占用），不影响本次安装" % name)


_SLEEP = time.sleep
_RENAME_WAIT_NEW = 90.0     # 新内容就位：安全软件扫一个大 exe 可能要几十秒
_RENAME_WAIT_OLD = 8.0      # 旧内容挪开：真在运行的话等多久都没用，只等短暂占用


def _rename_wait(src, dst, budget, say=None, op=None):
    """把一个目录改名到另一个位置，撞上安全软件或索引器扫描新文件时等它扫完。

    Windows 上目录里有文件正被别的进程打开时，改名整个目录报 WinError 5。刚落位
    的大文件 exe 火绒要扫好几秒——裸调 os.replace 一次失败就把刚解压好的东西
    全删了（2026-11-30 用户机器实锤：Pandoc 下载、解压都成功，落位报「拒绝
    访问」；同一流程的 Poppler 文件小、没撞上，就成功了）。预算内一直失败才
    把最后的错误抛出去。op 默认 os.replace；回滚搬回旧版本时传 os.rename——
    正式位置若被占了就得失败，不能盖上去。"""
    op = op or os.replace
    t0, delay, last_note_at = time.time(), 0.2, 0.0
    while True:
        try:
            op(src, dst)
            return
        except OSError:
            waited = time.time() - t0
            if waited >= budget:
                raise
            if say and time.time() - last_note_at >= 5:
                last_note_at = time.time()
                say("  改名被占用（多半是安全软件在扫描刚落位的文件），已等 %.0f 秒，继续等…"
                    % waited)
            _SLEEP(delay)
            delay = min(delay * 1.5, 2.0)


def place_doc_tool(kind, tree_root, say, prog=None):
    """把一棵已经摆好的工具目录落位到 offline_runtime/<kind>/。

    先落到旁边的 .new- 临时目录并验入口，再换到正式位置；旧的先改名备份，
    换不上就搬回去——任何一步失败都不留半截目录，也不会把能用的旧安装
    弄没（LibreOffice 正在运行时目录被占用，就会走到回滚）。
    「已装」的标记最后才写：替换失败、旧的搬回去之后安装是完好的，标记
    不能先没了（自审 D-3：原来在替换之前就删，回滚成功后下一次被当成没装）。
    离线包安装与在线安装共用这一段。"""
    entry, label = _DOC_TOOLS[kind]
    dst = os.path.join(runtime_root(), kind)
    marker = _doc_tool_marker(kind)
    os.makedirs(runtime_root(), exist_ok=True)
    # 名字里带上毫秒：线程号会被系统回收再用，只按「进程号-线程号」起名的话，
    # 这次的备份名可能和上次失败留下的那个相同
    tag = "%d-%d-%d" % (os.getpid(), threading.get_ident(),
                        int(time.time() * 1000) % 1000000)
    staging_dir = "%s.new-%s" % (dst, tag)
    old = "%s.old-%s" % (dst, tag)
    # 先清残骸——上一次没搬回去的旧版本在这一步放回正式位置，然后才开始这次的事
    _sweep_doc_tool_leftovers(kind, say)
    shutil.rmtree(staging_dir, ignore_errors=True)
    shutil.rmtree(old, ignore_errors=True)
    try:
        say("落位 %s → %s …" % (label, dst))
        # 进度按文件数报，并且走「不确定进度」（done=None），文件数写在文案里
        # （自审 D-15：原来把文件数灌进字节口径，设置页显示成「2 / 2 MB」——
        # 实际是两个文件，解包阶段的字节数还接着被它覆盖）。每 5% 报一次：
        # LibreOffice 上万个文件，每个都推一次进度条没必要
        last = [-1]

        def _prog(n, t):
            step = (n * 20 // t) if t else 20
            if step == last[0] and n != t:
                return
            last[0] = step
            prog(None, 0, "落位 %s（%d / %d 个文件）" % (label, n, t))
        _link_or_copy_tree(tree_root, staging_dir, progress=_prog if prog else None)
        if not os.path.isfile(os.path.join(staging_dir, entry)):
            raise InstallError("%s 解出来缺 %s（包不完整或版本不认识）"
                               % (label, entry))
        if os.path.isdir(dst):
            try:
                _rename_wait(dst, old, _RENAME_WAIT_OLD, say)
            except OSError as e:
                raise InstallError("无法替换现有的 %s（可能正在运行）：%s"
                                   % (label, e))
        _rename_wait(staging_dir, dst, _RENAME_WAIT_NEW, say)
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        if os.path.isdir(old) and not os.path.isdir(dst):
            try:
                _rename_wait(old, dst, _RENAME_WAIT_OLD, say, op=os.rename)   # 搬回去了就当没发生过
            except OSError as e:
                say("✗ 回滚失败：原来的 %s 留在 %s，正式位置现在是空的。"
                    "关掉正在用它的程序后，把 %s 改名成 %s 就能恢复（%s）"
                    % (label, old, old, dst, e))
        raise
    # 到这里正式位置上已经是新内容：备份没用了，清掉
    shutil.rmtree(old, ignore_errors=True)
    with open(marker, "w", encoding="utf-8") as f:
        f.write("ok")


def _verify_doc_tool(kind, label, say):
    """装完用探测确认「装上 ≠ 能跑」，并把探到的版本记进标记。探测不是 ok 就报失败。"""
    from . import res_boot
    res_boot._pop_state("last_probe")
    st, ver, detail = res_boot._PROBES[kind]()
    if st == "ok":
        say("✓ %s 完成（%s）" % (label, ver or "版本号没取到"))
        with open(_doc_tool_marker(kind), "w", encoding="utf-8") as f:
            f.write(ver or "ok")        # 版本记下来，下次装的时候才比得了
        return True
    if st == "unknown":
        # 与 claude 同口径：装上了只是 --version 没出结论（杀毒首扫、冷启动慢），
        # 不判失败
        say("· %s 已落位，--version 暂时没出结论（%s），稍后可在资源状态里复查"
            % (label, detail))
        return True
    raise InstallError("%s 装完探测未通过：%s" % (label, detail or st))


def _make_doc_installer(kind):
    def _install(staging, say, force=False, prog=None, pkg_ver=""):
        entry, label = _DOC_TOOLS[kind]
        if doc_tool_installed(kind) and not force:
            if _doc_tool_skip(kind, label, pkg_ver, say):
                return False
        src = os.path.join(staging, kind)
        if not os.path.isdir(src):
            raise InstallError("包内无 %s 目录" % label)
        place_doc_tool(kind, src, say, prog)
        return _verify_doc_tool(kind, label, say)
    return _install


_install_pandoc = _make_doc_installer("pandoc")
_install_poppler = _make_doc_installer("poppler")
_install_libreoffice = _make_doc_installer("libreoffice")


_INSTALLERS = {"node": _install_node, "electron": _install_electron,
               "git": _install_git, "claude": _install_claude,
               "codegraph": _install_codegraph,
               "onlyoffice": _install_onlyoffice,
               "pydeps": _install_pydeps,
               "pandoc": _install_pandoc, "poppler": _install_poppler,
               "libreoffice": _install_libreoffice}
# a355R（第21轮）：支持进度回调的安装器（claude 是逐文件复制，能报真实
# 文件数；其余是跑外部安装器或 pip，只能报「不确定进度」+ 心跳）。
# 文档工具的三项是逐文件落位，同样能报真实进度。
_PROGRESSIVE = {_install_claude, _install_pandoc, _install_poppler,
                _install_libreoffice}

# 安装器名称（前端「不确定进度」提示用）
_INSTALL_LABEL = {"node": "Node.js", "electron": "Electron 运行时",
                  "git": "Git",
                  "codegraph": "Claude 代码图引擎（codegraph）",
                  "onlyoffice": "OnlyOffice（约 10 分钟，请留意 UAC 弹窗）",
                  "pydeps": "Python 依赖",
                  "pandoc": "Pandoc", "poppler": "Poppler",
                  "libreoffice": "LibreOffice",
                  "docenv": "文档运行时"}


def doc_online_urls(kind):
    """一项文档工具的下载候选地址（有序；官方恒在列兜底），按设置页的镜像档位排。
    预检与真实下载都从这一个函数拿——别让「预检说通、下载走另一条」。

    没登记校验值的包**只走官方直连**：GitHub 加速站是第三方中转，没有哈希把关
    不放心（poppler 官方发布页没给校验值；回填之后自动纳入镜像）。"""
    from . import mirrors
    if kind in DOCENV_DL:
        if kind == "docenv":
            ver, fname = DOCENV_DL[kind].split("/")
            return mirrors.docenv_python_urls(ver, fname)
        return mirrors.github_release_urls(DOCENV_DL[kind])
    spec = ONLINE_DOC.get(kind)
    url = spec["url"] if spec else ONLINE_URLS.get(kind)
    if not url:
        return []
    if spec is not None and not spec.get("sha256"):
        return [url]
    for channel, fn in (("github_rel", mirrors.github_release_urls),
                        ("libreoffice", mirrors.libreoffice_urls)):
        base = mirrors._OFFICIAL[channel]
        if url.startswith(base + "/"):
            return fn(url[len(base) + 1:])
    return [url]


def docenv_buildable():
    """文档运行时与 qpdf 能不能在**这台机器上**做（D29）。只在源码形态、且制作
    脚本在，才为真。安装包形态恒为 False——那边的终端用户只该走设置页或离线包，
    缺了是安装包不完整。"""
    import sys
    if getattr(sys, "frozen", False):
        return False
    from .res_boot import app_dir
    return os.path.isfile(os.path.join(app_dir(), "tools", "build_docenv.py"))


def download_cache_dirs():
    """在线安装的下载缓存目录：(主目录, 回退目录)。

    主目录在工具目录下、与 offline_runtime 同卷（自审 D-12）；不可写时回退
    %TEMP%\\fc_online_install。只算路径、不建目录——install_online 负责建，
    设置页「可清理项」只读它（data_hygiene）：装完的安装包留在这里，重装、
    强制重装时免下载，LibreOffice 一个就 350MB。"""
    from .res_boot import app_dir
    return (os.path.join(app_dir(), ".fc_download"),
            os.path.join(tempfile.gettempdir(), "fc_online_install"))


def docenv_build_env(base=None, capture=False):
    """跑 tools/build_docenv.py 要带的环境变量——镜像档位怎么设，制作就怎么下。

    两个调用方共用这一份（2026-12-01 用户令「一定优先国内镜像」）：设置页的
    「制作」（_build_docenv）与打包前的那次自动备齐（build._ensure_docenv_for_
    packaging）。原先只有前者按档位传——打包直接起脚本、什么都没传，嵌入式
    Python 和 qpdf 先走 python.org / github.com（国内直连时通时断），pip 和 npm
    用它们自己的默认配置，四个下载全没优先国内镜像。

    脚本刻意不导入 src（零副作用），所以档位只能这样经环境变量交给它；用户
    自己设过的一律优先（keep_existing），取不到档位就用脚本内置的兜底，不是错。

    capture：调用方按 UTF-8 读它的管道（设置页）时为真——强制 PYTHONIOENCODING=
    utf-8。否则不动这个变量：输出直接进调用方的窗口，编码跟调用方走（打包窗口的
    代码页是 936，打包.bat 调试分支还设了 PYTHONIOENCODING=gbk；强行改成 utf-8 会让
    那个窗口里的中文变成乱码）。"""
    env = dict(os.environ if base is None else base)

    def _set_env(name, value, keep_existing=False):
        """按名字**不分大小写**地设环境变量，设完只留一份大写的。
        Windows 的环境变量不分大小写，而 dict(os.environ) 的键是大写——拿小写名
        去 setdefault 会判断落空，同一个变量出现大小写两份传给子进程（测试抓到）。"""
        had = [k for k in env if k.upper() == name]
        if keep_existing and had and env[had[0]]:
            value = env[had[0]]              # 用户自己设过的优先；空串不算设过（按档位给，
                                             # 否则纯官方档位下脚本会走内置的国内镜像）
        for k in had:
            del env[k]
        if value:
            env[name] = value
    if capture:
        _set_env("PYTHONIOENCODING", "utf-8")   # 脚本逐行打印中文进度，按 UTF-8 读
    try:
        m = _mirrors()
        _set_env("PIP_INDEX_URL", m.pip_index_list()[0], keep_existing=True)
        _set_env("NPM_CONFIG_REGISTRY", m.npm_registry_list()[0], keep_existing=True)
        # 两个直连下载的候选也按同一个档位传给脚本（分号分隔、有序）
        _set_env("FC_DOCENV_PY_URLS", ";".join(doc_online_urls("docenv")), keep_existing=True)
        _set_env("FC_DOCENV_QPDF_URLS", ";".join(doc_online_urls("qpdf")), keep_existing=True)
    except Exception:
        pass                                 # 取不到镜像档位就用脚本内置的兜底，不是错
    return env


def _build_docenv(say, should_cancel=None, force=False, prog=None):
    """制作文档运行时（源码形态的「制作」通道，D29）。整个制作交给
    tools/build_docenv.py：它幂等（做好且输入没变就跳过）、事务化（先做在
    docenv.new-<进程号>/，自检通过才换位）、失败有退出码——这里不重复那套，
    只负责把它接进安装面板：脚本的每一行输出转成安装日志与进度文案。

    **制作中不打断**（should_cancel 只为签名一致）：与 install_from 的取消同一
    语义，只做到 kind 边界。半路杀掉会留下几十 MB 的暂存目录，而脚本自己能干净
    收尾。设置页点了「取消」，这一项做完才停。

    下载源：pip、npm、嵌入式 Python、qpdf 四个下载都走当前镜像档位（设置页能改的
    那个），环境变量见 docenv_build_env。

    测试身份下不会走到这里——闸门在触发点；脚本自己也拒绝测试身份。"""
    import queue
    import sys
    import threading
    from .res_boot import app_dir as _ad
    root = _ad()
    script = os.path.join(root, "tools", "build_docenv.py")
    if not os.path.isfile(script):
        raise InstallError("找不到 tools/build_docenv.py——只有源码形态才有")
    # pip、npm 与两个直连下载都按当前镜像档位（与打包前那次调用同一份，见 docenv_build_env）
    env = docenv_build_env(capture=True)
    argv = [sys.executable, script] + (["--force"] if force else [])
    say("制作文档运行时（嵌入式 Python 3.12、26 个依赖库、qpdf、3 个 Node 库；"
        "首次要下载、跑 pip 和 npm，几分钟到十几分钟）…")
    if force:
        say("  强制重做")
    # 「制作中不打断」要让用户看见（2026-12-01 评审）：点「取消」后界面会显示「正在取消…」，
    # 但这一项其实要做到完才停——之前只写在函数注释里，用户看着像取消没反应
    say("  制作中途不能打断（半路杀掉会留下几十 MB 的暂存目录）：现在点「取消」，"
        "这一项做完才停")
    try:
        proc = subprocess.Popen(
            argv, cwd=root, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1)
    except OSError as e:
        raise InstallError("制作脚本起不来：%s" % e)
    lines = queue.Queue()

    def _pump():
        try:
            for line in proc.stdout:
                lines.put(line.rstrip())
        finally:
            lines.put(None)                  # 结束标记
    threading.Thread(target=_pump, daemon=True, name="fc-docenv-out").start()
    # 首次制作慢网下可能十几分钟；40 分钟还没完就是卡住了（源不通、pip 在等）
    limit, t0, last = 40 * 60, time.time(), 0.0
    while True:
        try:
            line = lines.get(timeout=2.0)
        except queue.Empty:
            line = ""                        # 这两秒没输出：只看超时
        if line is None:
            break
        if time.time() - t0 > limit:
            _kill_tree(proc)
            raise InstallError("制作文档运行时超过 %d 分钟还没结束，已停下——"
                               "上面最后几行输出是卡住的那一步" % (limit // 60))
        if not line:
            continue
        say("  " + line)
        if prog and time.time() - last > 1.0:
            prog(None, 0, "文档运行时 · " + line[:50])   # 脚本的输出就是真实进度
            last = time.time()
    rc = proc.wait()
    if rc != 0:
        raise InstallError("制作文档运行时失败（脚本退出码 %s）——上面几行是它说的原因。"
                           "多半是某个下载源不通：脚本会自动换源重试；网络需要代理的话，"
                           "开代理后再试" % rc)
    # 不以脚本的退出码为准：用运行时同一个探针确认
    from .res_boot import probe_docenv, probe_qpdf
    st, _v, msg = probe_docenv()
    if st != "ok":
        raise InstallError("文档运行时做完，探测没通过：%s" % (msg or st))
    st, _v, msg = probe_qpdf()
    if st != "ok":
        raise InstallError("qpdf 做完，探测没通过：%s" % (msg or st))
    return True


class _Heartbeat:
    """跑外部安装器期间的「心跳」：每 2 秒推一次不确定进度。

    a355R（第21轮）：`subprocess.call(exe, /VERYSILENT)` 会阻塞 10 分钟，
    期间零进度事件，前端进度条静止不动，用户以为卡死。心跳只改文案里的
    秒数，不碰百分比（done=None）。
    """
    def __init__(self, prog, kind):
        self.prog = prog
        self.label = _INSTALL_LABEL.get(kind, kind)
        self._stop = threading.Event()
        self._th = None

    def start(self):
        def _run():
            t0 = time.time()
            while not self._stop.wait(2.0):
                self.prog(None, 0, "%s · 已等待 %d 秒"
                          % (self.label, int(time.time() - t0)))
        self._th = threading.Thread(target=_run, daemon=True)
        self._th.start()

    def stop(self):
        self._stop.set()
        if self._th:
            self._th.join(timeout=2.0)
# 注：bili 不走这张表——它的落点在 runtime_root()（不经 staging/move），
# 由 install_from 单独分支处理（a336R 第7轮 P3-1：原表里的 bili 是死路径）


# ------------------------------------------------------------------ 在线安装
# a322 批2（用户需求：有网时工具内直接装，不强制离线包）。URL 与
# offline_assets/MANIFEST.json 同源；离线包通道不受任何影响。

ONLINE_URLS = {
    "node": "https://nodejs.org/dist/v24.19.0/node-v24.19.0-x64.msi",
    "node_zip": "https://nodejs.org/dist/v24.19.0/node-v24.19.0-win-x64.zip",
    "git": ("https://github.com/git-for-windows/git/releases/download/"
            "v2.55.0.windows.5/Git-2.55.0.5-64-bit.exe"),
}

# 文档工具三项的在线安装规格（D07；设计 6.9.4、6.10.3）。
# **版本以官方渠道当前拿得到的为准**：2026-11-30 逐个核对过发布页——设计
# 文档写的 Poppler 26.10.0 与 LibreOffice 26.8.1 在官方发布处已经不存在
# （前者 tag 不是这个名，后者 stable 目录已被补丁版取代），以这里为准。
# 官方页面换了文件就得同步改这里和 sha256。
ONLINE_DOC = {
    "pandoc": {
        "url": ("https://github.com/jgm/pandoc/releases/download/3.13/"
                "pandoc-3.13-windows-x86_64.zip"),
        "file": "pandoc-3.13-windows-x86_64.zip", "unpack": "zip",
        # 这个包的版本，写法与装完探测得到的版本号一致（设计 6.9.2：已装且
        # 版本一致就跳过；资源包里换了新版，不勾强制重装也会换过去）
        "version": "3.13",
        # 发布页给出的校验值（读自 releases/expanded_assets/3.13，两次独立
        # 读取一致）。登记了就强制比对
        "sha256": "23e1f2e978a3df80db8bf65c9c59534f41a23140480cfb4f783a882ab7dc6a4e",
        "min_size": 20 << 20,
    },
    "poppler": {
        "url": ("https://github.com/oschwartz10612/poppler-windows/releases/"
                "download/v26.09.0-0/Release-26.09.0-0.zip"),
        "file": "Release-26.09.0-0.zip", "unpack": "zip",
        "version": "26.09.0",        # pdftoppm -v 打印的版本号
        # 官方发布页没有给校验值。这个值是 2026-11-30 从 GitHub 官方地址直连下载后
        # 算出来的（43,709,956 字节；与加速站上同一个文件的大小一致）。有了它，经
        # GitHub 加速站下载的包也强制比对——没登记校验值的包不走第三方中转
        "sha256": "7a6f256a0ddf7536182246a5733331bf4677cbcc34f4663774947ad34556c8d0",
        "min_size": 20 << 20,
    },
    "libreoffice": {
        "url": ("https://download.documentfoundation.org/libreoffice/stable/"
                "26.8.3/win/x86_64/LibreOffice_26.8.3_Win_x86-64.msi"),
        "file": "LibreOffice_26.8.3_Win_x86-64.msi", "unpack": "msi",
        "version": "26.8.3",        # soffice --version 打印的版本号
        # 官方发布的校验值文件（…msi.sha256，2026-11-30 取自
        # download.documentfoundation.org，100 字节的文本）。有了它，从腾讯云镜像
        # 下载的包也强制比对。MSI 自身的完整性检查只管包没被改坏，不等于来源可信
        "sha256": "0e6918c273eabbdbbd800ee0dacbbf130a14c13c2e4cec861b06dd59e015bf94",
        "min_size": 100 << 20,
    },
}
ONLINE_URLS.update({k: v["url"] for k, v in ONLINE_DOC.items()})
# 无稳定官方直链的 kind（在线通道明确跳过并指路离线包）
ONLINE_UNSUPPORTED = {"bili", "onlyoffice"}

# msiexec 管理镜像解包的常见退出码（自审 D-13：原先只给一个裸退出码）
_MSIEXEC_RC = {
    1603: "安装过程中出错（常有另一个 msiexec 在跑，或目标目录不可写）",
    1618: "另一个安装正在进行，等它结束再试",
    1619: "安装包打不开（文件不完整）",
    1625: "被系统的安装策略拦下",
    1639: "安装包与系统位数不符",
}


def _sha256_file(p):
    import hashlib
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass


def _kill_tree(proc):
    """结束一个进程连同它的子进程。taskkill 依赖根进程还活着，所以先 /T 再兜底 kill。"""
    try:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       capture_output=True, timeout=15,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def unpack_doc_tool(kind, archive, work, say, should_cancel=None):
    """把下载（或离线资源目录里）的安装包解开，返回**工具根目录**。

    根目录的判定不靠猜压缩包的顶层目录名：按入口文件在解压树里的位置往上
    数——pandoc.exe 就在根下，pdftoppm.exe 在根下的 library/bin，
    soffice.exe 在根下的 program。三种包的顶层目录名各不相同，这样最稳。
    找不到入口返回空串。

    should_cancel：解包期间每半秒查一次，用户点了取消就结束 msiexec 并抛
    InstallCancelled（自审 D-7：原先这里一阻塞最长 30 分钟，进度条上的
    「取消」点了没反应，只能关工具——关掉又留下半截文件，正是 D-2 的诱因）。
    """
    spec = ONLINE_DOC[kind]
    entry = _DOC_TOOLS[kind][0]
    if spec["unpack"] == "zip":
        import zipfile
        say("解压 %s …" % spec["file"])
        try:
            with zipfile.ZipFile(archive) as z:
                z.extractall(work)
        except zipfile.BadZipFile as e:
            err = InstallError("%s 不是完整的 zip（%s）：文件没下完或被改动过"
                               % (spec["file"], e))
            err.bad_package = True
            raise err from e
        if should_cancel and should_cancel():
            raise InstallCancelled("用户取消安装")
    else:
        # LibreOffice：管理镜像方式解包，不装进系统、不写注册表（设计 6.9.4）
        target = os.path.abspath(work).rstrip("\\")
        say("解包 %s（管理镜像方式，几分钟）…" % spec["file"])
        p = subprocess.Popen(["msiexec", "/a", os.path.abspath(archive), "/qn",
                              "TARGETDIR=" + target],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            t0 = time.time()
            while p.poll() is None:
                if should_cancel and should_cancel():
                    raise InstallCancelled("用户取消安装")
                if time.time() - t0 > 1800:
                    raise InstallError("msiexec 解包超过 30 分钟还没结束，已终止——"
                                       "请重试，或改用离线资源包")
                time.sleep(0.5)
        except BaseException:
            # 取消或超时：结束 msiexec。只结束客户端进程时，安装服务那边可能
            # 还在往 work 里写一小会儿，调用方随后清 work 时会留下残片
            _kill_tree(p)
            raise
        if p.returncode != 0:
            err = InstallError("msiexec 解包失败（退出码 %s）%s" % (
                p.returncode,
                "：" + _MSIEXEC_RC[p.returncode] if p.returncode in _MSIEXEC_RC else ""))
            if p.returncode == 1619:            # 包打不开：文件本身的问题
                err.bad_package = True
            raise err
    # 入口文件在解压树里的位置往上数 up 层就是根；同名的文件可能不止一个
    # （包里别处也带一份 pdftoppm.exe），只认「根下确实有这个相对路径」的
    # 候选，并取最浅的一棵。
    want = os.path.normcase(os.path.basename(entry))
    in_dir = os.path.normcase(os.path.basename(os.path.dirname(entry)))
    up = len(os.path.normpath(entry).split(os.sep)) - 1
    best = None
    for r, _ds, fs in os.walk(work):
        if up and os.path.normcase(os.path.basename(r)) != in_dir:
            continue        # 入口不在根下：只看它该在的那个目录
        for f in fs:
            if os.path.normcase(f) != want:
                continue
            d = r
            for _i in range(up):
                d = os.path.dirname(d)
            if not os.path.isfile(os.path.join(d, entry)):
                continue
            if best is None or len(d) < len(best):
                best = d
    return best or ""


def _download_doc_package(url, part, should_cancel=None, say=None):
    """流式下载到 .part：边下边查取消，每 10MB 在日志里报一次。

    下完核对 Content-Length，对不上就当没下完（抛错，.part 由调用方删）。
    与 claude_setup._download_one 分开写：那边的调用方（node/git）不需要
    中途取消，而 LibreOffice 的包 350MB，慢速网络里下十分钟是常事。"""
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    got, last = 0, -1
    with urllib.request.urlopen(req, timeout=60) as resp, open(part, "wb") as f:
        total = int(resp.headers.get("Content-Length") or 0)
        while True:
            if should_cancel and should_cancel():
                raise InstallCancelled("用户取消安装")
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            step = got // (10 << 20)
            if say and total and step != last:
                last = step
                say("  已下载 %d / %d MB" % (got >> 20, total >> 20))
    if total and got != total:
        raise InstallError("下载不完整（%d / %d 字节）：连接中途断了，请重试"
                           % (got, total))
    return got


_DL_RETRY_WAIT = 3      # 逐源下载第一轮全败后、第二轮之前的等待秒数


def _dl_err(e):
    """下载异常的人话，以及它是不是「证书校验没过」。

    证书没过的单列（2026-12-01 实测）：用户网络里的深信服上网行为管理对一批
    GitHub 加速站做了 HTTPS 解密，重签的证书（签发者 SANGFOR-AC）没有 AKI 扩展，
    Python 自带的 OpenSSL 3.5 严格校验直接拒绝。这不是网络不通——同一个源在本
    网络下换几次都一样，所以调用方第二轮不再试它。更不能靠关证书校验解决。
    同一个错误码也出自证书过期、系统时间不对、域名不配，所以文案只说「多半」
    （对抗审）。"""
    import urllib.error
    if isinstance(e, urllib.error.HTTPError):
        return "HTTP %s %s" % (e.code, e.reason), False   # 带上状态码，别只说「Not Found」
    s = str(getattr(e, "reason", e) or e)
    if "CERTIFICATE_VERIFY_FAILED" in s:
        return ("证书校验没过——多半是本网络的上网行为管理设备对这个域名做了 HTTPS 解密"
                "（证书过期、系统时间不对也会报这个），这个源多半用不了（%s）" % s[:60]), True
    return s[:120], False


def _download_from_sources(urls, part, label, should_cancel, say):
    """按候选顺序下载，一个源不行换下一个；一轮全败就隔几秒把其余的源再来一轮
    （境外直连时通时断，2026-11-30 实测同一个地址连续 5 次全败、过一会儿全通）。

    校验不归这里管——下完之后由调用方核对大小与校验值，不对就直接报错、不换源
    （换哪个源都该是同一个文件，对不上说明上游换了东西）。全都不行时把每个源的
    失败原因都列出来，别只说「请重试」；指路的那句放在最前面——调用方会把这条
    消息截到 300 字存进结果，原因多了会把结尾的指引切掉（对抗审）。证书校验没过的
    源第二轮不再试（见 _dl_err）。"""
    import time as _t
    urls = [u for u in (urls or []) if u]
    tried, cert_bad = [], set()
    for rnd in (1, 2):
        for i, u in enumerate(urls):
            if u in cert_bad:
                continue
            if should_cancel and should_cancel():
                raise InstallCancelled("用户取消安装")
            try:
                say("  源 %d/%d：%s" % (i + 1, len(urls), u))
                _download_doc_package(u, part, should_cancel, say)
                return u
            except InstallCancelled:
                raise
            except Exception as e:
                _rm(part)
                why, bad_cert = _dl_err(e)
                if bad_cert:
                    cert_bad.add(u)
                tried.append("%s（%s）" % (u, why))
                say("  这个源没下下来：%s" % why)
        if rnd == 1 and urls and not cert_bad >= set(urls):
            say("  一轮都没下下来，隔 %d 秒把其余的源再试一遍…" % _DL_RETRY_WAIT)
            _t.sleep(_DL_RETRY_WAIT)
    raise InstallError("下载失败：%s 的 %d 个源都没下下来，网络需要代理的话开代理后再试，或改用"
                       "离线资源包。各源的原因：%s" % (label, len(urls), "；".join(tried)))


def _online_doc_tool(kind, dl_dir, say, should_cancel=None, force=False):
    """在线安装一项文档工具：下载 → 校验 → 解到临时目录 → 落位 → 探测确认。

    与 node/git 同口径：不要求提权，失败给人话并指路离线包。任何一步失败
    都不会留下半截的正式目录（落位走 place_doc_tool 的事务）。

    下载的包先落在 .part，大小够、（登记了就）校验值对得上才改成正式文件名
    （2026-11-30 自审 D-2：原来直接写正式文件名，下次只看「存在且不小于
    min_size」——下载到一半关掉工具，之后每次重试都把这半截当好包，解包
    必失败，Poppler / LibreOffice 从此装不上，只能手工清临时目录）。"""
    spec = ONLINE_DOC[kind]
    label = _DOC_TOOLS[kind][1]
    if doc_tool_installed(kind) and not force:
        # 在线拿到的就是当前规格里的版本：与已装的不一致就升级（设计 6.9.2）
        if _doc_tool_skip(kind, label, spec.get("version") or "", say):
            return False
    if should_cancel and should_cancel():
        raise InstallCancelled("用户取消安装")     # 取消了就别开始下载
    dst_file = os.path.join(dl_dir, spec["file"])
    part = dst_file + ".part"
    done = dst_file + ".ok"           # 下载完成标记，里面是当时算出的 sha256
    want = (spec.get("sha256") or "").lower()

    def _whole(p):
        """已经是完整的包。登记了校验值的必须对得上；没登记的认下载完成标记
        （.ok 里的 sha256 与文件一致）。来历不明的文件不算——它可能是旧版本
        直接写正式文件名时中断留下的半截，大小过了 min_size 也一样。"""
        if not (os.path.isfile(p) and os.path.getsize(p) >= spec["min_size"]):
            return False
        got = _sha256_file(p).lower()
        if want:
            return got == want
        try:
            with open(done, "r", encoding="utf-8") as f:
                rec = f.read().strip()
        except OSError:
            return False
        return rec == got

    if _whole(dst_file):
        say("· 已有下载好的 %s，直接用" % spec["file"])
    else:
        _rm(dst_file)
        _rm(done)
        urls = doc_online_urls(kind)
        say("下载 %s…" % label)
        try:
            _download_from_sources(urls, part, label, should_cancel, say)
            size = os.path.getsize(part) if os.path.isfile(part) else 0
            if size < spec["min_size"]:
                raise InstallError("%s 的下载文件太小（%d 字节），不是完整的安装包——"
                                   "网络被劫持或下载中断，请重试或改用离线包"
                                   % (label, size))
            got = _sha256_file(part).lower()
            if want and got != want:
                raise InstallError("%s 的校验值不对（期望 %s…，实得 %s…）——"
                                   "文件已丢弃，请重试或改用离线包"
                                   % (label, want[:12], got[:12]))
            with open(done + ".tmp", "w", encoding="utf-8") as f:
                f.write(got)
            # 带上界重试：刚写完的包可能正被安全软件扫描，裸调 os.replace 报 WinError 5
            # 会落进下面的清理、把校验已经通过的包删掉——用户看到「下载失败」，重下几十上百 MB
            _rename_wait(part, dst_file, _RENAME_WAIT_NEW, say)
            _rename_wait(done + ".tmp", done, _RENAME_WAIT_OLD)
        except BaseException:
            for p in (part, done + ".tmp"):
                _rm(p)                      # 没下完 / 没校验过的不留
            raise
    if not want:
        # 没登记校验值的包下载后没有比对来源（用户裁定：由发布者首次下载后回填）。
        # 把值打出来，回填时照着抄
        say("· 这个包没登记校验值，下载后没有比对来源。发布者可把 sha256=%s 回填到"
            " res_install.ONLINE_DOC「%s」" % (_sha256_file(dst_file), kind))
    if should_cancel and should_cancel():
        raise InstallCancelled("用户取消安装")
    work = tempfile.mkdtemp(prefix="doc_%s_" % kind, dir=dl_dir)
    try:
        root = unpack_doc_tool(kind, dst_file, work, say, should_cancel=should_cancel)
        if not root:
            # 包是完整的，只是结构不认识（上游换了布局）：留着也无妨，下次还是不认识
            raise InstallError("%s 解出来找不到 %s——包的版本不认识，请改用"
                               "离线资源包" % (label, _DOC_TOOLS[kind][0]))
        if should_cancel and should_cancel():
            raise InstallCancelled("用户取消安装")
        place_doc_tool(kind, root, say)
    except InstallError as e:
        if getattr(e, "bad_package", False):
            # 包本身坏了（半截的 zip、打不开的 msi）：留着它下次还是解不开，删掉重下。
            # 环境性的失败（另一个 msiexec 在跑、被策略拦下）不动包——350MB 不白下
            _rm(dst_file)
            _rm(dst_file + ".ok")            # 完成标记指着的是刚才那个坏包
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return _verify_doc_tool(kind, label, say)


def net_check(kinds=None):
    """在线安装预检：**镜像感知**（a595 二批）。

    每个 kind 探「实际会用的候选源」：解析后的首位源（镜像档位决定）+
    官方直链，任一可达即 ok——镜像通、官方被墙的机器不再被误报「源不可
    达」。npm/pip 作为独立键返回（claude/codegraph/pydeps 的真实网络面，
    前端 netOk 据此映射）。缓存 60s，改镜像档时由 mirror 端点清缓存。
    返回 {kind: {"ok": bool, "code": int, "err": str, "via": url}}。

    各项并行探（2026-11-30 自审 D-6）：原来串行，慢速网络里每项 HEAD、GET 各等
    8 秒超时，七项排下来最坏 48 秒——/api/resources/net_check 等满 25 秒就先回
    pending，node、git、npm、pip 明明早探完了也被排在后面的三项拖住。"""
    # 文档工具三项也要探（D07）：设置页勾了它们之后，「在线安装所选」才知道
    # 源通不通。内网里这三项探不通，按钮会提示源不可达，只能走离线包
    want = list(kinds) if kinds else ["node", "git", "npm", "pip",
                                      "pandoc", "poppler", "libreoffice"]
    if kinds is None and docenv_buildable():
        # 源码形态默认也探文档运行时的两个直连下载（D29）：自动准备与设置页的
        # 「在线安装」据它判断。安装包形态没有这项，不探
        want += list(DOCENV_KINDS)
    # 先把每个 kind 的候选源列出来（不联网），再一起探
    tasks, alias, direct, order = {}, {}, {}, []
    for k in want:
        order.append(k)
        if k in ONLINE_UNSUPPORTED:
            direct[k] = {"ok": False, "code": 0, "via": "",
                         "err": "无官方稳定直链——请用离线包安装"}
            continue
        if k == "claude":   # npm registry（走 install 时的 node/npm）
            alias[k] = "npm"
            k = "npm"
        if k == "npm":
            regs = _mirrors().npm_registry_list()
            urls = _dedup([regs[0], regs[-1]])   # 首选源 + 官方兜底
        elif k == "pip":
            urls = _dedup([_mirrors().pip_index_list()[0],
                           _mirrors().pip_index_list()[-1]])
        elif k == "node":
            c = cs_node_candidates()
            urls = _dedup([c[0], c[-1]])
        elif k == "git":
            c = cs_git_candidates()
            urls = _dedup([c[0], c[-1]])
        elif k in DOCENV_KINDS and not docenv_buildable():
            # 安装包形态没有这条通道：按「未知资源」答（探了也装不了）
            direct[k] = {"ok": False, "code": 0, "via": "", "err": "未知资源"}
            continue
        elif k in DOCENV_KINDS or k in _DOC_TOOLS:
            # 文档工具：候选逐个都探，任一可达就算能装。境外直连时通时断
            # （2026-11-30 实测同一个地址连续 5 次全败、过一会儿全通），只探官方会把
            # 能装的报成不可达。对抗审：原来只探首尾两个，主加速站与官方都不通、
            # 只有备用前缀通时，预检说不可达而真实下载其实能成。候选最多三个，并行探
            urls = _dedup(doc_online_urls(k))
        else:
            url = ONLINE_URLS.get(k)
            if not url:
                direct[k] = {"ok": False, "code": 0, "via": "", "err": "未知资源"}
                continue
            urls = [url]
        tasks.setdefault(k, urls)
    got = {}
    if tasks:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8, thread_name_prefix="fcnet") as ex:
            for key, res in zip(tasks, ex.map(_net_one, tasks.values())):
                got[key] = res
    out = {}
    for k in order:
        if k in direct:
            out[k] = direct[k]
        else:
            out[k] = dict(got[alias.get(k, k)])
    return out


def _net_one(urls):
    """探一组候选源：先 HEAD，被拒就换 Range 小 GET；任一可达即返回。"""
    import urllib.request
    ok, code, err, via = False, 0, "", ""
    for u in urls:
        code, err = 0, ""
        try:
            req = urllib.request.Request(
                u, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                code = resp.status
        except Exception:
            # 有些 CDN 拒 HEAD（400/405）——range 小 GET 再判
            try:
                req = urllib.request.Request(
                    u, headers={"Range": "bytes=0-0",
                                "User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    code = resp.status
            except Exception as e2:
                err = str(getattr(e2, "reason", e2) or e2)[:120]
        if code in (200, 206, 302, 301):
            ok, via = True, u
            break
    return {"ok": ok, "code": code, "err": err, "via": via}


def _dedup(seq):
    seen, out = set(), []
    for x in seq:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def cs_node_candidates():
    """node 安装器候选 URL（镜像档位序）——claude_setup 单一真源。"""
    cs = _cap.require("harness", "claude_setup")
    return cs._node_msi_candidates()


def cs_git_candidates():
    cs = _cap.require("harness", "claude_setup")
    return cs._git_exe_candidates()


def _mirrors():
    """src/mirrors 注册表访问（惰性；档位实时读 config，改档即时生效）。"""
    from . import mirrors
    return mirrors


def install_online(kinds, log=None, progress=None, should_cancel=None,
                   force=False):
    """在线安装依赖（有网直接装）。镜像源按 src/mirrors.py 档位
    （默认智能镜像优先），下载失败自动逐源重试。镜像 install_from 的约定：
    log/progress/should_cancel/单 kind 容错/返回结构。

    - node/git：cs._install_*_if_missing（本地 offline_assets 资源优先，
      缺则镜像/官方直链下载；MSI 提权失败自动 zip 兜底）
    - claude/codegraph：确保 node → npm 逐源重试 → 运行/探测验证
    - pydeps：源码形态 pip 逐源装；exe 形态不支持（引导离线包）
    - bili/onlyoffice：无稳定直链，skipped 指路离线包
    """
    cs = _cap.require("harness", "claude_setup")
    say = log or (lambda _m: None)
    # 镜像计划先说清楚（用户定调「优先镜像加速，给出提示」）——安装面板
    # 日志首行即当前下载源策略，改档后这里跟着变
    say(_mirrors().describe())
    cur = [0]

    def prog(done, total, label=""):
        if done is not None:
            # 不确定进度（done=None）只换标签，不动「装到第几项」的计数。原先无条件
            # 覆盖：循环末尾的 cur[0] + 1 就会炸成 TypeError，把真实的失败原因盖住
            # （2026-11-30 制作文档运行时失败时实锤；三项的心跳也有同款的偶发竞态）
            cur[0] = done
        if progress:
            progress(done, total, label)

    def _ck():
        if should_cancel and should_cancel():
            raise InstallCancelled("用户取消安装")

    want = [k for k in _ONLINE_ORDER if k in set(kinds)]
    # 文档运行时与 qpdf 是同一次制作的产物（docenv\python 与 docenv\qpdf）：两个
    # 都要时只做一次，做完两个都算装上（D29）
    _docenv = [k for k in DOCENV_KINDS if k in want]
    want = [k for k in want if k not in DOCENV_KINDS]
    if _docenv:
        want.insert(0, "docenv")
    # a332R（P3-2）：与 install_from 保持同一返回结构（含 absent），
    # 否则调用方要做两套判定。在线通道不存在"包内缺资源"，恒为空。
    res = {"installed": [], "skipped": [], "errors": {}, "absent": []}

    def _writable(d):
        # 探针用 TemporaryFile：关掉即删，这个函数里没有任何删除调用。原先的写法是
        # 建一个文件再 os.remove——会触发「涉及下载目录且调用删除」的静态守卫
        # （tests/test_ai_browser.py），那条守卫守的是用户的下载目录，宽口径是对的，
        # 该改的是这里
        try:
            with tempfile.TemporaryFile(prefix="w_", dir=d):
                return True
        except OSError:
            return False

    # 下载目录放工具目录下，与 offline_runtime 同卷（2026-11-30 自审 D-12）：
    # 原先在 %TEMP%，工具装在非系统盘时落位要跨卷——硬链接用不上，LibreOffice
    # 1.6GB 走复制且没有进度，TEMP 前缀长也更容易撞长路径上限。目录不可写时
    # 回退 %TEMP%（降级不阻断，与 install_from 的 staging 同一处理）
    primary, fallback = download_cache_dirs()
    dl_dir = None
    try:
        os.makedirs(primary, exist_ok=True)
        if _writable(primary):
            dl_dir = primary
    except OSError:
        dl_dir = None
    if not dl_dir:
        dl_dir = fallback
        os.makedirs(dl_dir, exist_ok=True)

    # claude_setup 的日志/下载进度接到本次 say（monkeypatch，finally 还原）
    orig_log = cs._log
    cs._log = say
    try:
        import subprocess as _sp
        total = len(want) or 1
        for k in want:
            _ck()
            try:
                ok = False
                if k == "bili" or k == "onlyoffice":
                    # a325R（第2轮对抗审 P2）：原来只 say 一句，ok=False 又
                    # 被下面的显式排除挡住——三项结果都不记，res.result 里
                    # 凭空消失，落盘的 installed/skipped 与实际不符。
                    say("跳过 %s：官方无稳定直链——请用离线包装（四档预设含该项）" % k)
                    res["skipped"].append(k)
                elif k == "pydeps":
                    if getattr(__import__("sys"), "frozen", False):
                        raise InstallError("exe 形态不支持在线装 pydeps——请用离线包")
                    # a595 二批：装 _TOOL_DEPS_ONLINE（含 pycryptodome，装完
                    # 资源包功能自愈）；index 候选按用户镜像档位排出
                    # （默认清华优先）逐个重试，全部失败才判失败
                    import sys as _sys
                    _pip_base = [_sys.executable, "-m", "pip", "install",
                                 "--no-input", "--timeout", "30"]
                    indexes = _mirrors().pip_index_list()
                    r = None
                    for i, idx in enumerate(indexes):
                        say("pip 安装工具依赖 %s（源 %d/%d：%s）…"
                            % (", ".join(cs._TOOL_DEPS_ONLINE),
                               i + 1, len(indexes), idx))
                        r = _sp.run(_pip_base + ["-i", idx]
                                    + list(cs._TOOL_DEPS_ONLINE),
                                    capture_output=True, text=True, timeout=900)
                        if r.returncode == 0:
                            break
                        say("  该源失败（退出码 %s）%s"
                            % (r.returncode,
                               "，换下一源…" if i < len(indexes) - 1 else "，无更多源"))
                    for line in (r.stdout or "").splitlines()[-5:]:
                        say("  " + line)
                    if r.returncode != 0:
                        raise InstallError("pip 退出码 %s" % r.returncode)
                    ok = True
                elif k == "node":
                    say("在线安装 Node（本地资源优先，缺则官方直链）…")
                    # a325R（对抗审 P2）：_install_node_if_missing 一看到已装就
                    # return True，force 完全无效。force 走 _install_node_from
                    # 真跑安装器。R12-2（实锤：装好却报失败）：不再回头
                    # _find_installer（dl_dir 不在其搜索位且下载名对不上
                    # pattern 必 miss）——本地 miss 直接官方直链下到明确
                    # 路径并用它装
                    if force:
                        say("  强制重装：重跑 Node 安装器（可能弹管理员提示）")
                        _msi = cs._find_installer("node-v*.msi")
                        if not (_msi and os.path.isfile(_msi)):
                            _msi = os.path.join(dl_dir, "node-v24.19.0-x64.msi")
                            if not os.path.isfile(_msi):
                                cs._download(cs._NODE_URL, _msi,
                                             mirrors=cs._node_msi_candidates())
                        cs._install_node_from(_msi)
                        ok = bool(shutil.which("node.exe") or shutil.which("node"))
                    else:
                        ok = bool(cs._install_node_if_missing(dl_dir))
                elif k == "git":
                    say("在线安装 Git（本地资源优先，缺则官方直链）…")
                    if force:
                        say("  强制重装：重跑 Git 安装器（可能弹管理员提示）")
                        # R12-2：同 node——直链兜底，不问 _find_installer
                        _gx = cs._find_installer("Git-*.exe")
                        if not (_gx and os.path.isfile(_gx)):
                            _gx = os.path.join(dl_dir, "Git-64-bit.exe")
                            if not os.path.isfile(_gx):
                                cs._download(cs._GIT_URL, _gx,
                                             mirrors=cs._git_exe_candidates())
                        cs._install_git_from(_gx)
                        ok = bool(cs._git_ok())
                    else:
                        ok = bool(cs._install_git_if_missing(dl_dir))
                elif k == "docenv":
                    # D29：源码形态的制作通道。安装包形态没有这条通道（接口层已挡），
                    # 这里再挡一次——函数自己要自洽，别靠调用方。只看是不是安装包
                    # 形态：制作脚本不在的话，交给 _build_docenv 报它自己的原因
                    if getattr(__import__("sys"), "frozen", False):
                        raise InstallError("文档运行时随安装包自带，这里做不了——缺了说明"
                                           "安装包不完整，请重新安装前端控制台")
                    ok = _build_docenv(say, should_cancel=should_cancel, force=force,
                                       prog=prog)
                    if ok and "qpdf" in _docenv:
                        res["installed"].append("qpdf")
                        say("✓ qpdf 完成（随文档运行时一起做好）")
                elif k in _DOC_TOOLS:
                    # D07：Pandoc / Poppler / LibreOffice 的在线安装（设计 6.10.3）。
                    # 没有可报的百分比（下载的字节、落位的文件数是两种口径），用
                    # 心跳表示「还在跑」：LibreOffice 下载加解包十几分钟，进度条
                    # 停在「0 / n 项」看着像死了（自审 D-8）。下载进度在日志里
                    say("在线安装 %s …" % _DOC_TOOLS[k][1])
                    _beat = _Heartbeat(prog, k)
                    _beat.start()
                    try:
                        ok = _online_doc_tool(k, dl_dir, say,
                                              should_cancel=should_cancel,
                                              force=force)
                    finally:
                        _beat.stop()
                elif k == "claude":
                    # a450：已装则走 npm update（只拉版本差异），不再每次全量
                    # install -g；强制重装才走 install。
                    if force:
                        say("强制重装 Claude CLI：确保 Node → npm install -g …")
                    else:
                        say("在线安装/更新 Claude CLI：确保 Node → npm update -g …")
                    cs._install_node_if_missing(dl_dir)
                    cs._npm_install_global(force=force)
                    # a452（第二轮审计 P2）：清缓存必须放在 install **之后**。
                    # 原来清在 install 之前（分钟级），安装期间任何线程
                    # （server 状态接口、前端打开 Claude 会话）解析一次就把
                    # 旧路径重新填回缓存，装后 probe 复用的还是它。
                    try:
                        _cc = _cap.lookup("harness", "claude_conn")
                        _cc._exe_cache = None
                    except Exception:
                        pass
                    from .res_boot import probe_claude
                    st, v, _m = probe_claude()
                    # a452：unknown=探测没跑出结论（超时/杀毒首扫），不是失败。
                    # 把慢机上的好安装报成 InstallError 会让用户白白重装。
                    if st == "unknown":
                        say("Claude CLI 已装，--version 探测超时（%s）——"
                            "首次运行/杀毒扫描常见，稍后可在资源状态里复查" % _m)
                        ok = True
                    elif st != "ok":
                        raise InstallError("npm 装完但 claude 不可用（%s）"
                                           % (_m or v or "未知原因"))
                    else:
                        ok = True
                elif k == "codegraph":
                    # a595（用户定调「在线安装必须可靠，无条件能装」）：
                    # codegraph=npm 平台包 @colbymchenry/codegraph-win32-x64
                    # （自带 node.exe 的 bundle），npm 全局装即 nav_codegraph
                    # ._cg_argv 命中①位（%APPDATA%\npm\node_modules）。
                    # 此前 install_online 无此分支——勾选后被静默 skip（实锤）。
                    # 免提权同 claude 分支：npm_config_prefix 钉到用户目录。
                    say("在线安装 codegraph：确保 Node → npm install -g 平台包 …")
                    cs._install_node_if_missing(dl_dir)
                    _, npm = cs._node_ok()
                    if not npm:
                        raise InstallError("node/npm 不可用——先装 Node")
                    appdata = os.environ.get("APPDATA", "")
                    env = dict(os.environ)
                    env["npm_config_prefix"] = os.path.join(appdata, "npm")
                    env["npm_config_cache"] = os.path.join(appdata, "npm-cache")
                    # a595 二批：registry 候选按用户镜像档位（默认 npmmirror
                    # 优先）逐个重试；列表循环外定死一次防中途改档漂移
                    regs = _mirrors().npm_registry_list()
                    r = None
                    for i, reg in enumerate(regs):
                        r = _sp.run([npm, "install", "-g",
                                     "@colbymchenry/codegraph-win32-x64",
                                     "--registry=" + reg],
                                    capture_output=True, text=True,
                                    timeout=900, env=env,
                                    creationflags=0x08000000)
                        if r.returncode == 0:
                            break
                        say("  registry %s 失败（退出码 %s）%s"
                            % (reg, r.returncode,
                               "，换下一源…" if i < len(regs) - 1 else "，无更多源"))
                    for line in (r.stdout or "").splitlines()[-3:]:
                        say("  " + line)
                    if r.returncode != 0:
                        raise InstallError(
                            "npm 退出码 %s：%s" % (r.returncode,
                            (r.stderr or r.stdout or "")[-160:]))
                    from .res_boot import _PROBES as _PB
                    st, v, _m = _PB["codegraph"]()
                    if st != "ok":
                        raise InstallError("npm 装完但 codegraph 探测未通过（%s）"
                                           % (_m or v or "未知"))
                    say("✓ codegraph %s" % (v or "安装完成"))
                    ok = True
                if ok:
                    res["installed"].append(k)
                    say("✓ %s 完成" % k)
                elif k not in res["errors"] and k not in ("bili", "onlyoffice"):
                    res["skipped"].append(k)
            except InstallCancelled:
                raise
            except Exception as e:
                res["errors"][k] = str(e)[:300]
                # InstallError 的文案自己带了下一步（重试 / 改用离线包 / 等另一个
                # 安装结束）；一律再追加「无网/被代理拦」会把 msiexec 的退出码
                # 指到网络上去（自审 D-13）。只有下载层抛的 RuntimeError 才补这句
                say("✗ %s 失败：%s%s" % (
                    k, e, "" if isinstance(e, InstallError)
                    else "（无网/被代理拦请改用离线包安装）"))
            prog(min(cur[0] + 1, total), total, k)
        prog(total, total, "完成")
        _merge_state({"installed_at": _now(), "package": "在线安装",
                      "installed": res["installed"],
                      "skipped": res["skipped"],
                      "errors": res["errors"]})
        return res
    finally:
        cs._log = orig_log
        # 下载目录留给后续安装复用：node/git 的安装器几十 MB，LibreOffice 的 MSI
        # 350MB。它在工具目录下（见上），卸载时随工具目录一起清；工具不自动删——
        # 在线装过一次 LibreOffice 的机器，重装时不必再下 350MB

