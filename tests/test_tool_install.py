# -*- coding: utf-8 -*-
"""「下载免安装包 → 校验 → 解压 → 落进工具目录」这条链（src/res/res_install.py 的
_online_tool 一族 + src/res/res_runtime.py）。

用户令（2026-12-05）：所有资源首启自动装，尽可能装进工具目录，卸载时随用户数据保留；
每项都有官方校验值。这里钉的是：
  · 下下来的包必须先过校验值才解压，对不上就丢弃、正式位置一个字节都不动；
  · 包本身有问题才换清单里登记的兜底包，网络不行不换；
  · 落进的是 工具目录\\offline_runtime\\<dir>，不是用户目录、不是系统；
  · 工具目录里的运行时优先于系统 PATH 里的，PATH 前置幂等且只认真实存在的目录。

不联网：下载、自解压进程、探测全部打桩；假包在测试里现做，清单里的校验值临时换成假包的。"""
import hashlib
import io
import os
import subprocess
import sys
import tarfile
import types
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
import src.app_state as _app_state  # noqa: E402,F401  触发测试自隔离
from src import app_state as _st  # noqa: E402
from src.res import catalog, res_boot  # noqa: E402
from src.res import res_install as ri  # noqa: E402
from src.res import res_runtime as rt  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    """闸门在 conftest.py：它自己先自检比对函数，再让被测环境报告临时目录。"""
    yield


@pytest.fixture
def env(tmp_path, monkeypatch):
    """一棵假的工具目录：app\\offline_runtime 是落位根，res\\runtime 是随安装包自带的。
    本进程的 PATH 由 monkeypatch 记着旧值——被测代码直接改 os.environ， teardown 也还原。"""
    app = tmp_path / "app"
    res = tmp_path / "res"
    rt_root = app / "offline_runtime"
    dl = tmp_path / "dl"
    for d in (rt_root, res, dl):
        d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(res_boot, "app_dir", lambda: str(app))
    monkeypatch.setattr(_st, "APP_DIR", str(app))
    monkeypatch.setattr(_st, "RES_DIR", str(res))
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))
    monkeypatch.setattr(ri, "download_cache_dirs", lambda: (str(dl), str(dl)))
    return types.SimpleNamespace(tmp=tmp_path, app=app, res=res, rt=rt_root, dl=dl)


def _touch(p, data=b""):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)


def _members(*names):
    """{(包内路径): 字节}。"""
    return {n: (b"MZ" + n.encode("utf-8") + b"\0" * 40) for n in names}


def _tgz(path, members):
    with tarfile.open(path, "w:gz") as t:
        for name, data in members.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))
    return open(path, "rb").read()


def _zip(path, members):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return open(path, "rb").read()


def _pin(monkeypatch, spec, blob, alg):
    """把清单里一条规格的大小与校验值临时换成这个假包的。"""
    monkeypatch.setitem(spec, "size", len(blob))
    monkeypatch.setitem(spec, "min_size", len(blob))
    monkeypatch.setitem(spec, alg, hashlib.new(alg, blob).hexdigest())


def _fake_download(monkeypatch, blobs, calls, fail_urls=(), cancel_at=None):
    """按地址给包：blobs = {地址或地址片段: 字节}；fail_urls 里的地址抛网络错误。"""
    state = {"n": 0, "cancelled": False}

    def dl(url, part, should_cancel=None, say=None, on_bytes=None):
        state["n"] += 1
        calls.append(url)
        if any(u in url for u in fail_urls):
            raise OSError("[WinError 10054] 远程主机强迫关闭了一个现有的连接。")
        blob = next(b for u, b in blobs.items() if u in url)
        _touch(part, blob)
        if on_bytes:
            on_bytes(len(blob) // 2, len(blob))
            on_bytes(len(blob), len(blob))
        if cancel_at is not None:
            state["cancelled"] = True

    monkeypatch.setattr(ri, "_download_doc_package", dl)
    return state


def _probe_ok(monkeypatch, kind, ver="9.9.9"):
    monkeypatch.setitem(res_boot._PROBES, kind, lambda: ("ok", ver, ""))


class _FakeProc:
    def __init__(self, code=0, after=3, on_run=None):
        self.returncode, self._left, self._on_run = code, after, on_run
        self.pid = 4242

    def poll(self):
        if self._left > 0:
            self._left -= 1
            if self._on_run and self._left == 1:
                self._on_run()
            return None
        return self.returncode

    def kill(self):
        pass


def _home(env, kind):
    return os.path.join(str(env.rt), kind)


# ------------------------------------------------------------------ 在线安装（通用安装器）

def test_online_tool_downloads_verifies_and_places_into_tool_dir(env, monkeypatch):
    blob = _tgz(str(env.tmp / "claude.tgz"), _members("package/claude.exe", "package/package.json"))
    _pin(monkeypatch, catalog.get("claude"), blob, "sha512")
    calls = []
    _fake_download(monkeypatch, {"claude-code-win32-x64": blob}, calls)
    _probe_ok(monkeypatch, "claude", "2.1.337 (Claude Code)")
    assert ri._online_tool("claude", str(env.dl), lambda _m: None) is True
    # 落进的是工具目录，入口在根下（平台包的布局），临时解压目录已清
    assert os.path.isfile(os.path.join(_home(env, "claude"), "claude.exe"))
    assert ri.doc_tool_installed("claude")
    assert ri._doc_tool_version("claude") == "2.1.337 (Claude Code)"
    assert [d for d in os.listdir(str(env.dl)) if d.startswith("tool_")] == []
    # 下下来的包留在缓存里（重装免下载），旁边有完成标记
    assert os.path.isfile(os.path.join(str(env.dl), catalog.get("claude")["file"]))
    assert os.path.isfile(os.path.join(str(env.dl), catalog.get("claude")["file"] + ".ok"))
    assert len(calls) == 1
    # 候选地址里国内镜像排在官方前面
    assert "registry.npmmirror.com" in calls[0]


def test_installed_tool_is_skipped_until_forced(env, monkeypatch):
    _touch(os.path.join(_home(env, "claude"), "claude.exe"), b"MZ")
    open(os.path.join(str(env.rt), ".claude_ok"), "w").close()
    _probe_ok(monkeypatch, "claude", "2.1.337 (Claude Code)")   # 跳不跳过先问探测
    calls = []
    _fake_download(monkeypatch, {}, calls)
    said = []
    assert ri._online_tool("claude", str(env.dl), said.append) is False
    assert calls == [] and any("已安装" in m for m in said)
    blob = _tgz(str(env.tmp / "c.tgz"), _members("package/claude.exe"))
    _pin(monkeypatch, catalog.get("claude"), blob, "sha512")
    _probe_ok(monkeypatch, "claude")
    _fake_download(monkeypatch, {"claude-code-win32-x64": blob}, calls)
    assert ri._online_tool("claude", str(env.dl), lambda _m: None, force=True) is True
    assert len(calls) == 1


def test_a_tool_that_is_present_but_broken_is_repaired_instead_of_skipped(env, monkeypatch):
    """对抗审计（2026-12-06）P1：入口文件与标记都在、探测却说跑不起来（npm 更新到一半的
    半成品、入口被安全软件换成空壳、同目录的 npm.cmd 被删）。

    「这一轮该不该装」看探测（res_prepare 把它排进计划），「装的时候跳不跳过」原来只看
    「入口 + 标记」——于是自动准备每轮都排它、每轮都「已安装，跳过」、末了报「完成」，
    准备状态里既不记成功也不记失败，点「重试」也一样（不带 force）。两头用同一把尺：
    探测说跑不起来就重装，装好了才算装上。"""
    exe = os.path.join(_home(env, "claude"), "claude.exe")
    _touch(exe, b"MZ")                                     # 坏的：只有文件头
    open(os.path.join(str(env.rt), ".claude_ok"), "w").close()

    def probe():                                           # 坏着探成 missing，换好了才 ok
        if os.path.getsize(exe) <= 3:
            return "missing", "", "claude 可执行文件存在但无法运行（可能安装不完整）"
        return "ok", "2.1.337 (Claude Code)", ""
    monkeypatch.setitem(res_boot._PROBES, "claude", probe)
    blob = _tgz(str(env.tmp / "c.tgz"), _members("package/claude.exe", "package/package.json"))
    _pin(monkeypatch, catalog.get("claude"), blob, "sha512")
    calls = []
    _fake_download(monkeypatch, {"claude-code-win32-x64": blob}, calls)
    monkeypatch.setattr(ri, "_mirrors", lambda: types.SimpleNamespace(describe=lambda: "镜像"))
    said = []
    res = ri.install_online(["claude"], log=said.append)
    assert res["installed"] == ["claude"] and res["skipped"] == [] and res["errors"] == {}
    assert len(calls) == 1 and os.path.getsize(exe) > 3
    assert any("跑不起来" in m and "可能安装不完整" in m for m in said)
    assert not any("跳过" in m for m in said)
    # 修好了：下回才轮到「已安装，跳过」
    said.clear()
    res = ri.install_online(["claude"], log=said.append)
    assert res["installed"] == [] and res["skipped"] == ["claude"]
    assert len(calls) == 1 and any("已安装" in m for m in said)


def test_a_repair_that_still_fails_is_reported_as_failed_not_done(env, monkeypatch):
    """重装完还是跑不起来：报失败（准备状态里次数才会涨，自动准备才停手），不报「完成」。"""
    exe = os.path.join(_home(env, "claude"), "claude.exe")
    _touch(exe, b"MZ")
    open(os.path.join(str(env.rt), ".claude_ok"), "w").close()
    monkeypatch.setitem(res_boot._PROBES, "claude",
                        lambda: ("missing", "", "claude 可执行文件存在但无法运行（可能安装不完整）"))
    blob = _tgz(str(env.tmp / "c.tgz"), _members("package/claude.exe"))
    _pin(monkeypatch, catalog.get("claude"), blob, "sha512")
    calls = []
    _fake_download(monkeypatch, {"claude-code-win32-x64": blob}, calls)
    monkeypatch.setattr(ri, "_mirrors", lambda: types.SimpleNamespace(describe=lambda: "镜像"))
    res = ri.install_online(["claude"], log=lambda _m: None)
    assert res["installed"] == [] and res["skipped"] == []
    assert "装完探测未通过" in res["errors"]["claude"] and len(calls) == 1


def test_probe_unknown_still_skips_like_the_plan_does(env, monkeypatch):
    """探测没跑出结论（--version 超时、杀毒首扫）≠ 坏：计划不排它，安装也不重装。"""
    _touch(os.path.join(_home(env, "claude"), "claude.exe"), b"MZ")
    open(os.path.join(str(env.rt), ".claude_ok"), "w").close()
    monkeypatch.setitem(res_boot._PROBES, "claude", lambda: ("unknown", "", "claude 存在但 --version 探测超时"))
    calls = []
    _fake_download(monkeypatch, {}, calls)
    said = []
    assert ri._online_tool("claude", str(env.dl), said.append) is False
    assert calls == [] and any("已安装" in m for m in said)


def test_leftover_unpack_dirs_from_a_killed_install_are_swept_at_the_next_round(env, monkeypatch):
    """对抗审计（2026-12-06）P2：解压临时目录只在 finally 里删，进程被强杀就留在下载
    缓存里（LibreOffice 解开后 1.6GB）；占用统计与手动清理只认第一层的普通文件，子文件夹
    不统计、不删——没人清。下一次在线安装开工时清掉，别的子文件夹与文件一律不碰。"""
    def _left(name):
        return os.path.join(str(env.dl), name)
    _touch(os.path.join(_left("tool_claude_ab12cd34"), "half.bin"), b"half")
    _touch(os.path.join(_left("doc_libreoffice_zz99zz99"), "program", "soffice.bin"), b"half")
    os.chmod(os.path.join(_left("doc_libreoffice_zz99zz99"), "program", "soffice.bin"), 0o444)   # 只读的也清得掉
    keep = {"mine": ("x.txt", b"x"),                                # 用户自己的子文件夹
            "tool_notes": b"x",                                       # 同前缀的普通文件
            "tool_claude_short": b"x",                                # 后缀不是 8 位随机：不认
            "tool_claude_ab12cd34.extra": ("y.txt", b"y")}
    for name, val in keep.items():
        if isinstance(val, tuple):
            _touch(os.path.join(_left(name), val[0]), val[1])
        else:
            _touch(_left(name), val)
    said = []
    monkeypatch.setattr(ri, "_online_tool", lambda kind, dl, say, **kw: True)
    monkeypatch.setattr(ri, "_mirrors", lambda: types.SimpleNamespace(describe=lambda: "镜像"))
    res = ri.install_online(["git"], log=said.append)
    assert res["installed"] == ["git"]
    assert not os.path.exists(_left("tool_claude_ab12cd34"))
    assert not os.path.exists(_left("doc_libreoffice_zz99zz99"))
    assert sorted(os.listdir(str(env.dl))) == sorted(keep)
    assert sum("解压目录" in m for m in said) == 2
    # 没有残留时不多说一句
    said.clear()
    ri.install_online(["git"], log=said.append)
    assert not any("解压目录" in m for m in said)


def test_a_package_the_user_kept_is_never_deleted_when_unpacking_fails(env, monkeypatch):
    """对抗审计（2026-12-06）RES-P3：用户自己备在 offline_assets 下的包（校验值对得上）
    解不开时，原先当成坏包删掉——那是用户的东西，删了下次还是重下同一个包。只清下载
    缓存里的那份。"""
    spec = catalog.get("claude")
    blob = b"this is not an archive at all"            # 内容不是压缩包，却按它的校验值登记
    _pin(monkeypatch, spec, blob, "sha512")
    kept = os.path.join(str(env.app), "offline_assets", "install", spec["file"])
    _touch(kept, blob)
    calls = []
    _fake_download(monkeypatch, {}, calls)
    said = []
    with pytest.raises(ri.InstallError) as ei:
        ri._online_tool("claude", str(env.dl), said.append)
    assert getattr(ei.value, "bad_package", False) and any("不用下载" in m for m in said)
    with open(kept, "rb") as f:
        assert f.read() == blob                         # 用户备的包原样还在
    assert calls == []
    # 下载缓存里的同一种坏包照旧删掉（留着下次还是解不开）
    _touch(os.path.join(str(env.dl), spec["file"]), blob)
    os.remove(kept)
    with pytest.raises(ri.InstallError) as ei:
        ri._online_tool("claude", str(env.dl), lambda _m: None)
    assert getattr(ei.value, "bad_package", False)
    assert not os.path.exists(os.path.join(str(env.dl), spec["file"]))


def test_checksum_mismatch_discards_the_download_and_places_nothing(env, monkeypatch):
    good = _members("package/claude.exe")
    real = _tgz(str(env.tmp / "good.tgz"), good)
    _pin(monkeypatch, catalog.get("claude"), real, "sha512")
    hijacked = _tgz(str(env.tmp / "bad.tgz"), dict(good, **{"package/claude.exe": b"MZ" + b"evil" * 30}))
    calls = []
    _fake_download(monkeypatch, {"claude-code-win32-x64": hijacked}, calls)
    with pytest.raises(ri.InstallError) as e:
        ri._online_tool("claude", str(env.dl), lambda _m: None)
    assert getattr(e.value, "bad_package", False) and "校验值不对" in str(e.value)
    # 正式位置没有东西，缓存里也不留坏包与半截文件
    assert not os.path.exists(_home(env, "claude"))
    assert os.listdir(str(env.dl)) == []
    # 校验不过就不换源重下——换哪个源都该是同一个文件
    assert len(calls) == 1


def test_tiny_download_is_rejected_before_hashing(env, monkeypatch):
    blob = _tgz(str(env.tmp / "c.tgz"), _members("package/claude.exe"))
    _pin(monkeypatch, catalog.get("claude"), blob, "sha512")
    monkeypatch.setitem(catalog.get("claude"), "size", len(blob) * 10)
    calls = []
    _fake_download(monkeypatch, {"claude-code-win32-x64": blob}, calls)
    with pytest.raises(ri.InstallError) as e:
        ri._online_tool("claude", str(env.dl), lambda _m: None)
    assert "太小" in str(e.value) and not os.path.exists(_home(env, "claude"))


def test_network_failure_lists_every_source_and_does_not_try_the_fallback(env, monkeypatch):
    """Git 有兜底包（MinGit）。主规格是网络下不下来——那不是包的问题，换包也没用；
    错误里要把每个源的失败原因都列出来。"""
    calls = []
    _fake_download(monkeypatch, {}, calls, fail_urls=("PortableGit",))
    with pytest.raises(ri.InstallError) as e:
        ri._online_tool("git", str(env.dl), lambda _m: None)
    msg = str(e.value)
    assert "下载失败" in msg and "WinError 10054" in msg
    assert not getattr(e.value, "bad_package", False)
    assert calls and all("PortableGit" in u for u in calls)      # 没去下 MinGit
    assert len(set(calls)) >= 2                                  # 逐源重试了
    assert not os.path.exists(_home(env, "git"))


def test_broken_main_package_falls_back_to_the_zip(env, monkeypatch):
    """PortableGit 是自解压包，要运行那个 exe；被安全软件拦下（退出码非 0）就换 MinGit。"""
    sfx = b"MZ" + b"sfx" * 50
    _pin(monkeypatch, catalog.get("git"), sfx, "sha256")
    fb = catalog.get("git")["fallback"]
    zblob = _zip(str(env.tmp / "mingit.zip"), _members("cmd/git.exe", "usr/bin/sh.exe"))
    _pin(monkeypatch, fb, zblob, "sha256")
    calls = []
    _fake_download(monkeypatch, {"PortableGit": sfx, "MinGit": zblob}, calls)
    ran = []

    def popen(argv, **kw):
        ran.append(list(argv))
        return _FakeProc(code=2)
    monkeypatch.setattr(ri.subprocess, "Popen", popen)
    _probe_ok(monkeypatch, "git", "git version 2.55.0.5")
    said = []
    assert ri._online_tool("git", str(env.dl), said.append) is True
    assert [u.split("/")[-1] for u in calls] == ["PortableGit-2.55.0.5-64-bit.7z.exe",
                                                 "MinGit-2.55.0.5-64-bit.zip"]
    # 自解压：静默、解到临时目录（开关是 "-o" 紧跟目录，整个当成一个参数传）
    assert len(ran) == 1
    target = ran[0][2]
    assert target.startswith("-o") and os.path.basename(os.path.dirname(target[2:])) == "dl"
    assert os.path.basename(target[2:]).startswith("tool_git_")
    # 运行的是刚下载、校验过的那个包（不是别处的同名文件）
    assert os.path.basename(ran[0][0]) == "PortableGit-2.55.0.5-64-bit.7z.exe"
    assert os.path.dirname(ran[0][0]) == str(env.dl)
    assert any("换另一种包" in m for m in said)
    assert os.path.isfile(os.path.join(_home(env, "git"), "cmd", "git.exe"))
    # 自解压失败后缓存里的那个包被删掉重下过（MinGit 是另下的）
    assert not os.path.exists(os.path.join(str(env.dl), catalog.get("git")["file"]))


def test_sfx_extraction_works_when_the_archive_runs(env, monkeypatch):
    sfx = b"MZ" + b"sfx" * 50
    _pin(monkeypatch, catalog.get("git"), sfx, "sha256")
    monkeypatch.setitem(catalog.get("git"), "fallback", None) if False else None
    specs = catalog.specs("git")
    monkeypatch.setattr(catalog, "specs", lambda kind, _s=specs: _s[:1])
    calls = []
    _fake_download(monkeypatch, {"PortableGit": sfx}, calls)

    def popen(argv, **kw):
        target = argv[2][2:]
        _touch(os.path.join(target, "cmd", "git.exe"), b"MZ")
        _touch(os.path.join(target, "bin", "bash.exe"), b"MZ")
        return _FakeProc(code=0, after=2)
    monkeypatch.setattr(ri.subprocess, "Popen", popen)
    _probe_ok(monkeypatch, "git", "git version 2.55.0.windows.5")
    assert ri._online_tool("git", str(env.dl), lambda _m: None) is True
    assert os.path.isfile(os.path.join(_home(env, "git"), "bin", "bash.exe"))
    assert len(calls) == 1


def test_cached_package_is_reused_and_a_half_downloaded_one_is_not(env, monkeypatch):
    blob = _zip(str(env.tmp / "n.zip"), _members("node-v24.19.0-win-x64/node.exe",
                                                 "node-v24.19.0-win-x64/npm.cmd"))
    _pin(monkeypatch, catalog.get("node"), blob, "sha256")
    calls = []
    _fake_download(monkeypatch, {"node-v24.19.0-win-x64.zip": blob}, calls)
    _probe_ok(monkeypatch, "node", "v24.19.0")
    name = catalog.get("node")["file"]
    # 缓存里有一个半截的同名文件：不算数，重下
    _touch(os.path.join(str(env.dl), name), blob[:100])
    assert ri._online_tool("node", str(env.dl), lambda _m: None) is True
    assert len(calls) == 1
    assert os.path.isfile(os.path.join(_home(env, "node"), "node.exe"))
    # 落位后工具目录里的它优先于系统里的；PATH 也前置了它所在的目录
    assert rt.home("node") == os.path.normpath(_home(env, "node"))
    assert os.environ["PATH"].split(os.pathsep)[0] == os.path.normpath(_home(env, "node"))
    import shutil
    assert os.path.normcase(shutil.which("node.exe") or "") == os.path.normcase(
        os.path.join(_home(env, "node"), "node.exe"))
    # 缓存里的包现在是完整的：再来一次不下载，直接落位（强制重装）
    shutil.rmtree(_home(env, "node"))
    assert ri._online_tool("node", str(env.dl), lambda _m: None, force=True) is True
    assert len(calls) == 1


def test_local_package_in_offline_assets_needs_no_download(env, monkeypatch):
    blob = _zip(str(env.tmp / "n.zip"), _members("node-v24.19.0-win-x64/node.exe",
                                                 "node-v24.19.0-win-x64/npm.cmd"))
    _pin(monkeypatch, catalog.get("node"), blob, "sha256")
    _touch(os.path.join(str(env.app), "offline_assets", "install", catalog.get("node")["file"]), blob)
    calls = []
    _fake_download(monkeypatch, {}, calls)
    _probe_ok(monkeypatch, "node", "v24.19.0")
    said = []
    assert ri._online_tool("node", str(env.dl), said.append) is True
    assert calls == [] and any("现成的" in m for m in said)
    assert os.path.isfile(os.path.join(_home(env, "node"), "node.exe"))


def test_local_package_with_another_checksum_is_ignored(env, monkeypatch):
    blob = _zip(str(env.tmp / "n.zip"), _members("node-v24.19.0-win-x64/node.exe"))
    _pin(monkeypatch, catalog.get("node"), blob, "sha256")
    _touch(os.path.join(str(env.app), "offline_assets", "install", catalog.get("node")["file"]),
           blob + b"tampered")
    calls = []
    _fake_download(monkeypatch, {"node-v24.19.0-win-x64.zip": blob}, calls)
    _probe_ok(monkeypatch, "node", "v24.19.0")
    assert ri._online_tool("node", str(env.dl), lambda _m: None) is True
    assert len(calls) == 1                                   # 本地那个不可信，照常下载


def test_cancel_during_download_places_nothing(env, monkeypatch):
    """下载途中取消：正式位置一个字节不动，缓存里不留半截文件。"""
    blob = _zip(str(env.tmp / "n.zip"), _members("node-v24.19.0-win-x64/node.exe"))
    _pin(monkeypatch, catalog.get("node"), blob, "sha256")
    calls = []

    def dl(url, part, should_cancel=None, say=None, on_bytes=None):
        calls.append(url)
        _touch(part, blob[:50])                              # 下到一半
        raise ri.InstallCancelled("用户取消安装")
    monkeypatch.setattr(ri, "_download_doc_package", dl)
    _probe_ok(monkeypatch, "node", "v24.19.0")
    with pytest.raises(ri.InstallCancelled):
        ri._online_tool("node", str(env.dl), lambda _m: None)
    assert not os.path.exists(_home(env, "node"))
    assert os.listdir(str(env.dl)) == []


def test_cancel_after_a_verified_download_keeps_the_package_for_next_time(env, monkeypatch):
    """包已经下完、校验也过了，这时用户点取消：不落位，但完整的包留在缓存里——
    下次不用重下几十上百 MB。"""
    blob = _zip(str(env.tmp / "n.zip"), _members("node-v24.19.0-win-x64/node.exe"))
    _pin(monkeypatch, catalog.get("node"), blob, "sha256")
    state = _fake_download(monkeypatch, {"node-v24.19.0-win-x64.zip": blob}, [])
    _probe_ok(monkeypatch, "node", "v24.19.0")
    with pytest.raises(ri.InstallCancelled):
        ri._online_tool("node", str(env.dl), lambda _m: None,
                        should_cancel=lambda: state["n"] > 0)
    assert not os.path.exists(_home(env, "node"))
    assert open(os.path.join(str(env.dl), catalog.get("node")["file"]), "rb").read() == blob


def test_wrong_layout_is_reported_and_the_bad_cache_removed(env, monkeypatch):
    """包完整、校验值也对，但解出来没有登记的入口文件（上游换了布局）：报清楚，
    不留半截目录。"""
    blob = _tgz(str(env.tmp / "c.tgz"), _members("package/whatever/claude.exe"))
    _pin(monkeypatch, catalog.get("claude"), blob, "sha512")
    calls = []
    _fake_download(monkeypatch, {"claude-code-win32-x64": blob}, calls)
    with pytest.raises(ri.InstallError) as e:
        ri._online_tool("claude", str(env.dl), lambda _m: None)
    assert "入口文件" in str(e.value) and getattr(e.value, "bad_package", False)
    assert not os.path.exists(_home(env, "claude"))
    assert os.listdir(str(env.dl)) == []                    # 解不开的包不留在缓存里


def test_a_failed_replacement_keeps_the_previous_install(env, monkeypatch):
    """重装时解出来的新内容是坏的：用户原来能用的那份必须还在。"""
    _touch(os.path.join(_home(env, "claude"), "claude.exe"), b"MZ-old")
    blob = _tgz(str(env.tmp / "c.tgz"), _members("package/claude.exe"))
    _pin(monkeypatch, catalog.get("claude"), blob, "sha512")
    _fake_download(monkeypatch, {"claude-code-win32-x64": blob}, [])
    _probe_ok(monkeypatch, "claude", "2.1.337")

    def boom(root, kind, *a, **kw):
        raise OSError("WinError 5 拒绝访问")
    monkeypatch.setattr(ri, "_link_or_copy_tree", boom)
    with pytest.raises(OSError):
        ri._online_tool("claude", str(env.dl), lambda _m: None, force=True)
    assert open(os.path.join(_home(env, "claude"), "claude.exe"), "rb").read() == b"MZ-old"


def test_install_online_routes_runtime_kinds_through_the_generic_installer(env, monkeypatch):
    seen = []
    monkeypatch.setattr(ri, "_online_tool",
                        lambda kind, dl, say, **kw: seen.append((kind, kw)) or True)
    monkeypatch.setattr(ri, "_mirrors", lambda: types.SimpleNamespace(describe=lambda: "镜像"))
    monkeypatch.setattr(ri, "docenv_buildable", lambda: False)
    got = []
    res = ri.install_online(["git", "claude", "codegraph", "node"], log=lambda _m: None,
                            byte_progress=lambda k, g, t: got.append((k, g, t)))
    assert res["installed"] == ["node", "git", "claude", "codegraph"] and res["errors"] == {}
    assert sorted(k for k, _kw in seen) == ["claude", "codegraph", "git", "node"]
    assert all(kw.get("on_bytes") is not None for _k, kw in seen)
    # 没有给字节回调时不传（给测试替身保持旧签名）
    seen.clear()
    ri.install_online(["git"], log=lambda _m: None)
    assert seen[0][1].get("on_bytes") is None


def test_every_item_announces_itself_and_doc_tools_report_bytes_too(env, monkeypatch):
    """界面靠字节回调知道「现在在装哪一项、下到多少」。每一项开工先报一帧（没有字节进度
    的也说得出是哪一项）；文档三项的下载也接上字节回调——300MB 的 LibreOffice 没有进度
    的那十几分钟，界面最像死了。回归（对抗评审 2026-12-06）：文档三项不接回调，装它们的
    整个过程中 cur_kind 停在上一项、各行全是「排队中」。"""
    got = []
    spy = lambda k, g, t: got.append((k, g, t))  # noqa: E731
    seen = []

    def doc(kind, dl, say, **kw):
        seen.append(kw.get("on_bytes"))
        if kw.get("on_bytes"):
            kw["on_bytes"](30, 300)
        return True
    monkeypatch.setattr(ri, "_online_tool",
                        lambda kind, dl, say, **kw: seen.append(kw.get("on_bytes")) or True)
    monkeypatch.setattr(ri, "_online_doc_tool", doc)
    monkeypatch.setattr(ri, "_mirrors", lambda: types.SimpleNamespace(describe=lambda: "镜像"))
    monkeypatch.setattr(ri, "docenv_buildable", lambda: False)
    assert ri.install_online(["pandoc"], log=lambda _m: None, byte_progress=spy)["installed"] == ["pandoc"]
    assert got == [("pandoc", 0, 0), ("pandoc", 30, 300)]
    assert seen[0] is not None and seen[0] is not spy       # 经一层转接：回调里带上是哪一项
    got.clear()
    assert ri.install_online(["git"], log=lambda _m: None, byte_progress=spy)["installed"] == ["git"]
    assert got == [("git", 0, 0)]                            # 这一项开始了
    got.clear()
    ri.install_online(["git"], log=lambda _m: None)
    assert got == [] and seen[-1] is None                    # 没有字节回调：什么都不报


def test_a_spec_without_a_checksum_checks_the_size_instead_of_crashing(env, monkeypatch):
    """清单里的每一项现在都有官方校验值（test_catalog 钉着），但安装器自己也要站稳：
    一条规格没登记校验值时只验大小——与缓存判定、文档工具同口径。回归：早前它走到
    hashlib.new("")，抛的是裸 ValueError，不是 InstallError：「包有问题」的语义就丢了。"""
    blob = _tgz(str(env.tmp / "c.tgz"), _members("package/claude.exe"))
    spec = catalog.get("claude")
    _pin(monkeypatch, spec, blob, "sha512")
    monkeypatch.setitem(spec, "sha512", "")
    assert catalog.hash_spec(spec) == ("", "")
    calls = []
    _fake_download(monkeypatch, {"claude-code-win32-x64": blob}, calls)
    _probe_ok(monkeypatch, "claude")
    assert ri._online_tool("claude", str(env.dl), lambda _m: None) is True
    assert os.path.isfile(os.path.join(_home(env, "claude"), "claude.exe"))
    # 没登记校验值的包只从官方直连下（加速站是第三方中转，没有哈希把关）
    assert len(calls) == 1 and calls[0] == catalog.official_url(spec)
    # 完成标记里照记一个 sha256：下次认缓存用
    assert open(os.path.join(str(env.dl), spec["file"] + ".ok")).read() == hashlib.sha256(blob).hexdigest()
    # 太小的照样拦下，而且是「包有问题」
    monkeypatch.setitem(spec, "size", len(blob) * 10)
    monkeypatch.setitem(spec, "min_size", len(blob) * 10)
    _touch(os.path.join(str(env.dl), spec["file"]), blob)
    with pytest.raises(ri.InstallError) as e:
        ri.verify_download("claude", spec, os.path.join(str(env.dl), spec["file"]))
    assert getattr(e.value, "bad_package", False) and "太小" in str(e.value)


def test_a_fallback_spec_without_a_checksum_only_downloads_from_the_official_source(env, monkeypatch):
    """兜底规格走的是另一条取地址的路：没登记校验值时同样只许官方直连。回归：早前它
    直接取全部镜像，漏了这道防护。"""
    sfx = b"MZ" + b"sfx" * 50
    _pin(monkeypatch, catalog.get("git"), sfx, "sha256")
    fb = catalog.get("git")["fallback"]
    zblob = _zip(str(env.tmp / "mingit.zip"), _members("cmd/git.exe"))
    _pin(monkeypatch, fb, zblob, "sha256")
    monkeypatch.setitem(fb, "sha256", "")
    monkeypatch.setattr(ri.subprocess, "Popen", lambda argv, **kw: _FakeProc(code=2))
    _probe_ok(monkeypatch, "git")
    calls = []
    _fake_download(monkeypatch, {"PortableGit": sfx, "MinGit": zblob}, calls)
    assert ri.spec_urls("git", fb) == [catalog.official_url(fb)]
    assert ri._online_tool("git", str(env.dl), lambda _m: None) is True
    mingit = [u for u in calls if "MinGit" in u]
    assert mingit == [catalog.official_url(fb)] and not any("mirror" in u or "huawei" in u for u in mingit)
    assert os.path.isfile(os.path.join(_home(env, "git"), "cmd", "git.exe"))
    # 登记了校验值的兜底规格：镜像照用（国内镜像在前）
    monkeypatch.setitem(fb, "sha256", hashlib.sha256(zblob).hexdigest())
    assert ri.spec_urls("git", fb)[-1] == catalog.official_url(fb) and len(ri.spec_urls("git", fb)) >= 2


def test_the_bundled_runtime_counts_as_installed_for_the_online_installer(env, monkeypatch):
    """安装包自带的 Node 已经就绪：手动点「安装」不该再下载几十 MB 落一份重复的。
    已装的判据与离线安装器同用 _tool_ready（工具目录里装过的，或随包的）。"""
    bundled = env.res / "runtime" / "node"
    _touch(str(bundled / "node.exe"), b"MZ")
    _touch(str(bundled / "npm.cmd"), b"@echo off")
    _probe_ok(monkeypatch, "node", "v24.19.0")             # 跳不跳过先问探测
    calls = []
    _fake_download(monkeypatch, {}, calls)
    said = []
    assert ri._online_tool("node", str(env.dl), said.append) is False
    assert calls == [] and any("随安装包自带" in m for m in said)
    assert not os.path.exists(_home(env, "node"))
    # 用户明确要重装（force）：照装，落进工具目录
    blob = _zip(str(env.tmp / "n.zip"), _members("node-v24.19.0-win-x64/node.exe",
                                                 "node-v24.19.0-win-x64/npm.cmd"))
    _pin(monkeypatch, catalog.get("node"), blob, "sha256")
    _fake_download(monkeypatch, {"node-v24.19.0-win-x64.zip": blob}, calls)
    _probe_ok(monkeypatch, "node", "v24.19.0")
    assert ri._online_tool("node", str(env.dl), lambda _m: None, force=True) is True
    assert len(calls) == 1 and os.path.isfile(os.path.join(_home(env, "node"), "node.exe"))


# ------------------------------------------------------------------ 解包

def test_unpack_peels_the_top_directory_and_accepts_both_git_packages(env, monkeypatch):
    z = _zip(str(env.tmp / "n.zip"), _members("node-v24.19.0-win-x64/node.exe"))
    open(str(env.dl / "n.zip"), "wb").write(z)
    work = str(env.tmp / "w1")
    os.makedirs(work)
    root = ri.unpack_tool("node", catalog.get("node"), str(env.dl / "n.zip"), work, lambda _m: None)
    assert os.path.normpath(root) == os.path.normpath(os.path.join(work, "node-v24.19.0-win-x64"))
    z2 = _zip(str(env.tmp / "m.zip"), _members("cmd/git.exe"))
    open(str(env.dl / "m.zip"), "wb").write(z2)
    work2 = str(env.tmp / "w2")
    os.makedirs(work2)
    fb = dict(catalog.get("git")["fallback"], unpack=catalog.UNPACK_ZIP)
    root = ri.unpack_tool("git", fb, str(env.dl / "m.zip"), work2, lambda _m: None)
    assert os.path.normpath(root) == os.path.normpath(work2)


def test_unpack_rejects_a_truncated_archive_as_a_bad_package(env):
    _touch(str(env.dl / "n.zip"), b"PK" + b"\0" * 200)          # 不是完整的 zip
    work = str(env.tmp / "w")
    os.makedirs(work)
    with pytest.raises(ri.InstallError) as e:
        ri.unpack_tool("node", catalog.get("node"), str(env.dl / "n.zip"), work, lambda _m: None)
    assert getattr(e.value, "bad_package", False) and "不是完整的压缩包" in str(e.value)


def test_unpack_refuses_an_archive_whose_top_level_is_ambiguous(env):
    z = _zip(str(env.tmp / "n.zip"), _members("a/node.exe", "b/npm.cmd"))
    open(str(env.dl / "n.zip"), "wb").write(z)
    work = str(env.tmp / "w")
    os.makedirs(work)
    with pytest.raises(ri.InstallError) as e:
        ri.unpack_tool("node", catalog.get("node"), str(env.dl / "n.zip"), work, lambda _m: None)
    assert "顶层应该只有一个目录" in str(e.value)


# ------------------------------------------------------------------ 离线资源包里的安装器

def test_offline_installer_places_claude_and_codegraph_into_the_tool_dir(env, monkeypatch):
    staging = env.tmp / "staging"
    _touch(str(staging / "claude-code" / "bin" / "claude.exe"), b"MZ")
    _touch(str(staging / "claude-code" / "package.json"), b'{"name":"@anthropic-ai/claude-code"}')
    _touch(str(staging / "codegraph" / "node.exe"), b"MZ")
    _touch(str(staging / "codegraph" / "lib" / "package.json"), b'{"version":"1.6.7"}')
    ran = []
    cs = types.SimpleNamespace(_verify_claude_runs=lambda p: ran.append(p))
    monkeypatch.setattr(ri._cap, "require", lambda *a, **k: cs)
    _probe_ok(monkeypatch, "claude", "2.1.325 (Claude Code)")
    _probe_ok(monkeypatch, "codegraph", "1.6.7")
    assert ri._install_claude(str(staging), lambda _m: None) is True
    assert ri._install_codegraph(str(staging), lambda _m: None) is True
    # npm 布局的那种：入口在 bin\下，也认
    assert os.path.isfile(os.path.join(_home(env, "claude"), "bin", "claude.exe"))
    assert ran and os.path.normcase(ran[0]).endswith(os.path.normcase(os.path.join("claude", "bin", "claude.exe")))
    assert ri.doc_tool_installed("claude") and ri.doc_tool_installed("codegraph")
    assert os.path.normcase(rt.entry("claude")) == os.path.normcase(
        os.path.join(_home(env, "claude"), "bin", "claude.exe"))
    # 安装器不再往用户目录 %APPDATA%\npm 铺东西、不改用户的 PATH：cs 替身只带
    # _verify_claude_runs，安装器要是调了 _make_npm_shims / _ensure_npm_path 就会 AttributeError
    src = open(ri.__file__, encoding="utf-8-sig").read()
    for name in ("_make_npm_shims", "_ensure_npm_path", "_npm_install_global",
                 "_install_node_if_missing", "_install_git_if_missing"):
        assert name not in src, name


def test_offline_installer_skips_when_already_installed(env, monkeypatch):
    staging = env.tmp / "staging"
    _touch(str(staging / "claude-code" / "bin" / "claude.exe"), b"MZ")
    _touch(str(staging / "claude-code" / "package.json"), b"{}")
    _touch(os.path.join(_home(env, "claude"), "claude.exe"), b"MZ")
    open(os.path.join(str(env.rt), ".claude_ok"), "w").close()
    monkeypatch.setattr(ri._cap, "require", lambda *a, **k: types.SimpleNamespace())
    assert ri._install_claude(str(staging), lambda _m: None) is False


def test_offline_installers_repair_a_tool_that_is_present_but_broken(env, monkeypatch):
    """收尾审计（2026-12-06）：「坏了就重装」原先只接了在线安装与离线资源包的 Node，离线
    资源包里的 Git / Claude CLI / codegraph 三个安装器照旧「已存在，跳过」——同一件事的
    判据只是换了个通道就不齐。探测说跑不起来就重装；资源包里没有可装的就如实报。"""
    staging = env.tmp / "staging"
    monkeypatch.setattr(ri._cap, "require", lambda *a, **k: types.SimpleNamespace(
        _verify_claude_runs=lambda p: None, _git_ok=lambda: False))
    # Claude CLI：入口与标记都在，探测说跑不起来
    _touch(str(staging / "claude-code" / "bin" / "claude.exe"), b"MZ-good")
    _touch(str(staging / "claude-code" / "package.json"), b'{"name":"@anthropic-ai/claude-code"}')
    _touch(os.path.join(_home(env, "claude"), "claude.exe"), b"MZ")
    open(os.path.join(str(env.rt), ".claude_ok"), "w").close()
    monkeypatch.setitem(res_boot._PROBES, "claude",
                        lambda: ("missing", "", "claude 可执行文件存在但无法运行（可能安装不完整）"))
    said = []
    assert ri._install_claude(str(staging), said.append) is True
    assert any("跑不起来" in m and "可能安装不完整" in m for m in said)
    assert not any("跳过" in m for m in said)
    # Git：不再「已存在，跳过」——资源包里没有安装器就如实报
    _touch(os.path.join(_home(env, "git"), "cmd", "git.exe"), b"MZ")
    monkeypatch.setitem(res_boot._PROBES, "git",
                        lambda: ("missing", "", "git 的 --version 没有输出（退出码 3221225781）"))
    said = []
    with pytest.raises(ri.InstallError) as e:
        ri._install_git(str(staging), said.append)
    assert any("跑不起来" in m for m in said) and "包内无 Git 安装器" in str(e.value)
    # codegraph：版本一样也不跳过，落位后探测通过才算装上
    cg = os.path.join(_home(env, "codegraph"), "node.exe")
    _touch(cg, b"MZ")
    _touch(os.path.join(_home(env, "codegraph"), "lib", "package.json"), b'{"version":"1.6.7"}')
    open(os.path.join(str(env.rt), ".codegraph_ok"), "w").close()
    _touch(str(staging / "codegraph" / "node.exe"), b"MZ-good")
    _touch(str(staging / "codegraph" / "lib" / "package.json"), b'{"version":"1.6.7"}')

    def cg_probe():
        if os.path.getsize(cg) <= 3:
            return "missing", "", "codegraph 的 --version 没有输出（退出码 3221225781）"
        return "ok", "1.6.7", ""
    monkeypatch.setitem(res_boot._PROBES, "codegraph", cg_probe)
    said = []
    assert ri._install_codegraph(str(staging), said.append) is True
    assert os.path.getsize(cg) > 3 and not any("跳过" in m for m in said)


def test_offline_installer_rejects_a_package_file_the_catalog_does_not_know(env):
    _touch(str(env.dl / "node-v99.0.0-win-x64.zip"), b"PK")
    with pytest.raises(ri.InstallError) as e:
        ri._place_archive("node", str(env.dl / "node-v99.0.0-win-x64.zip"), lambda _m: None)
    assert "依赖清单" in str(e.value)


def test_offline_node_installer_prefers_the_zip_and_only_then_the_msi(env, monkeypatch):
    staging = env.tmp / "staging"
    blob = _zip(str(env.tmp / "n.zip"), _members("node-v24.19.0-win-x64/node.exe",
                                                 "node-v24.19.0-win-x64/npm.cmd"))
    _pin(monkeypatch, catalog.get("node"), blob, "sha256")
    _touch(str(staging / "install" / catalog.get("node")["file"]), blob)
    _touch(str(staging / "install" / "node-v24.19.0-x64.msi"), b"MSI")
    used = []
    monkeypatch.setattr(ri._cap, "require",
                        lambda *a, **k: types.SimpleNamespace(_install_node_from=lambda p: used.append(p)))
    _probe_ok(monkeypatch, "node", "v24.19.0")
    monkeypatch.setenv("PATH", r"C:\Windows")            # 系统里没有 Node：才轮到资源包装
    assert ri._install_node(str(staging), lambda _m: None) is True
    assert used == [] and os.path.isfile(os.path.join(_home(env, "node"), "node.exe"))


def test_offline_installers_skip_when_the_system_already_has_it(env, monkeypatch):
    """系统里已经有 Node / Git（用户自己装的）：不往工具目录重复装一份。"""
    staging = env.tmp / "staging"
    _touch(str(staging / "install" / "node-v24.19.0-x64.msi"), b"MSI")
    _touch(str(staging / "install" / "Git-2.55.0.5-64-bit.exe"), b"exe")
    monkeypatch.setattr(ri._cap, "require", lambda *a, **k: types.SimpleNamespace(
        _git_ok=lambda: True, _install_node_from=None, _install_git_from=None))
    fake = env.tmp / "sysbin"
    _touch(str(fake / "node.exe"), b"MZ")
    monkeypatch.setenv("PATH", str(fake))
    assert ri._install_node(str(staging), lambda _m: None) is False
    assert ri._install_git(str(staging), lambda _m: None) is False
    assert not os.path.exists(_home(env, "node")) and not os.path.exists(_home(env, "git"))


# ------------------------------------------------------------------ 运行时查找与 PATH

def test_runtime_home_prefers_downloaded_then_bundled(env):
    assert rt.home("node") == "" and rt.entry("node") == ""
    bundled = env.res / "runtime" / "node"
    _touch(str(bundled / "node.exe"), b"MZ")
    assert os.path.normcase(rt.home("node")) == os.path.normcase(str(bundled))
    _touch(os.path.join(_home(env, "node"), "node.exe"), b"MZ-new")
    assert os.path.normcase(rt.home("node")) == os.path.normcase(_home(env, "node"))
    # 文档运行时在 docenv 目录下，不进 runtime
    _touch(str(env.res / "docenv" / "qpdf" / "qpdf.exe"), b"MZ")
    assert os.path.normcase(rt.home("qpdf")).endswith(os.path.normcase(os.path.join("docenv", "qpdf")))


def test_prepend_puts_runtime_dirs_in_front_and_shadowing_tools_at_the_end(env, monkeypatch):
    monkeypatch.setenv("PATH", os.pathsep.join([r"C:\Windows", r"D:\tools"]))
    _touch(os.path.join(_home(env, "git"), "cmd", "git.exe"), b"MZ")
    _touch(os.path.join(_home(env, "git"), "bin", "bash.exe"), b"MZ")
    _touch(os.path.join(_home(env, "git"), "usr", "bin", "find.exe"), b"MZ")
    _touch(os.path.join(_home(env, "git"), "mingw64", "bin", "git.exe"), b"MZ")
    _touch(os.path.join(_home(env, "claude"), "claude.exe"), b"MZ")
    # 文档工具不归这里管（doc 域的 build_env 负责）
    _touch(os.path.join(_home(env, "pandoc"), "pandoc.exe"), b"MZ")
    assert rt.prepend() == 5
    parts = os.environ["PATH"].split(os.pathsep)
    g = os.path.normpath(_home(env, "git"))
    want_front = [os.path.normpath(_home(env, "claude")), os.path.join(g, "cmd"), os.path.join(g, "bin")]
    want_front = [os.path.normcase(os.path.normpath(p)) for p in want_front]
    got_front = [os.path.normcase(os.path.normpath(p)) for p in parts[:3]]
    assert got_front == want_front, parts
    assert parts[3:5] == [r"C:\Windows", r"D:\tools"]
    tail = {os.path.normcase(os.path.normpath(p)) for p in parts[5:]}
    assert tail == {os.path.normcase(os.path.normpath(os.path.join(g, d))) for d in ("usr/bin", "mingw64/bin")}
    assert not any("pandoc" in p for p in parts)
    # 幂等：再调不加不减
    before = os.environ["PATH"]
    assert rt.prepend() == 0 and os.environ["PATH"] == before
    # 给一份 env 时只改那一份
    child = {"Path": r"C:\Windows"}
    assert rt.prepend(child) == 5 and list(child) == ["Path"]
    assert child["Path"].split(os.pathsep)[:3] == parts[:3]
    assert os.environ["PATH"] == before


def test_prepend_tolerates_a_missing_path_variable(env):
    _touch(os.path.join(_home(env, "claude"), "claude.exe"), b"MZ")
    child = {}
    assert rt.prepend(child) == 1 and child["PATH"] == os.path.join(_home(env, "claude"))


def test_probe_node_and_git_find_the_bundled_one_without_path(env, monkeypatch):
    bundled = env.res / "runtime" / "node"
    _touch(str(bundled / "node.exe"), b"MZ")
    _touch(str(bundled / "npm.cmd"), b"@echo off")
    _touch(os.path.join(_home(env, "git"), "cmd", "git.exe"), b"MZ")
    monkeypatch.setenv("PATH", r"C:\Windows")
    seen = []
    monkeypatch.setattr(res_boot.subprocess, "run", lambda argv, **kw: (
        seen.append(list(argv)) or types.SimpleNamespace(stdout="v24.19.0\n", stderr="", returncode=0)))
    assert res_boot.probe_node() == ("ok", "24.19.0", "")
    assert os.path.normcase(seen[-1][0]) == os.path.normcase(str(bundled / "node.exe"))
    assert res_boot.probe_git() == ("ok", "24.19.0", "")
    assert os.path.normcase(seen[-1][0]) == os.path.normcase(os.path.join(_home(env, "git"), "cmd", "git.exe"))
    # 有 node.exe 没有 npm：如实报「缺 npm」
    os.remove(str(bundled / "npm.cmd"))
    monkeypatch.setenv("PATH", r"C:\Windows")
    assert res_boot.probe_node() == ("missing", "", "缺 npm")


def test_a_bundled_node_or_git_that_cannot_run_is_reported_broken(env, monkeypatch):
    """收尾审计（2026-12-06）：Node / Git 的探测原先只要入口文件在就报 ok——被安全软件换成
    空壳、同目录的 DLL 被抽走时，自动准备的计划里它永远是「已就绪」，永远没人修（claude
    与文档工具早就是三态）。对齐：跑通了没输出 / 非零退出 = 坏了（missing），起不来或
    超时 = 没结论（unknown，不误伤刚装好被杀毒首扫的那一下）。"""
    bundled = env.res / "runtime" / "node"
    _touch(str(bundled / "node.exe"), b"MZ")
    _touch(str(bundled / "npm.cmd"), b"@echo off")
    _touch(os.path.join(_home(env, "git"), "cmd", "git.exe"), b"MZ")
    monkeypatch.setenv("PATH", r"C:\Windows")
    monkeypatch.setattr(res_boot.subprocess, "run", lambda argv, **kw: (
        types.SimpleNamespace(stdout="", stderr="", returncode=0xC0000135)))
    state, _ver, detail = res_boot.probe_node()
    assert state == "missing" and "node" in detail and "损坏" in detail and "DLL" in detail
    state, _ver, detail = res_boot.probe_git()
    assert state == "missing" and "git" in detail and "损坏" in detail

    def cannot_start(argv, **kw):
        raise FileNotFoundError("dll")
    monkeypatch.setattr(res_boot.subprocess, "run", cannot_start)
    assert res_boot.probe_node()[0] == "unknown" and res_boot.probe_git()[0] == "unknown"
    # 缺 npm 仍是「缺 npm」，不去跑 node
    monkeypatch.setattr(res_boot.subprocess, "run", lambda argv, **kw: (_ for _ in ()).throw(
        AssertionError("有 node.exe 没有 npm.cmd 时不该去跑它")))
    os.remove(str(bundled / "npm.cmd"))
    assert res_boot.probe_node() == ("missing", "", "缺 npm")


def test_setup_hook_prepends_and_never_raises(env, monkeypatch):
    _touch(os.path.join(_home(env, "node"), "node.exe"), b"MZ")
    monkeypatch.setenv("PATH", r"C:\Windows")
    rt.setup(None)
    assert os.path.normcase(os.environ["PATH"].split(os.pathsep)[0]) == os.path.normcase(_home(env, "node"))
    monkeypatch.setattr(rt, "prepend", lambda env=None: (_ for _ in ()).throw(RuntimeError("boom")))
    rt.setup(None)                                          # 不抛


# ------------------------------------------------------------------ 会话侧的查找
# worker 进程启动之后再装进来的东西，PATH 里没有它——所以查找不能只靠 PATH。

def test_claude_conn_prefers_the_tool_dir_copy_over_the_system_one(env, monkeypatch):
    import shutil
    from src.harness import claude_conn as cc
    monkeypatch.delenv("SERIAL_CLAUDE_EXE", raising=False)
    sysbin = env.tmp / "sysbin"
    _touch(str(sysbin / "claude.exe"), b"MZ-sys")
    monkeypatch.setenv("PATH", str(sysbin))
    monkeypatch.setattr(cc, "_exe_cache", None)
    got = cc._resolve_claude_exe()
    assert os.path.normcase(got[0]) == os.path.normcase(str(sysbin / "claude.exe")) and got[1] is False
    # 工具目录里装进来一份：优先用它，版本与工具验证过的一致
    _touch(os.path.join(_home(env, "claude"), "claude.exe"), b"MZ-tool")
    got = cc._resolve_claude_exe(force=True)
    assert os.path.normcase(got[0]) == os.path.normcase(os.path.join(_home(env, "claude"), "claude.exe"))
    assert got[1] is False
    # npm 布局的那种（可执行文件在 bin\ 下）也认
    shutil.rmtree(_home(env, "claude"))
    _touch(os.path.join(_home(env, "claude"), "bin", "claude.exe"), b"MZ-npm-layout")
    got = cc._resolve_claude_exe(force=True)
    assert os.path.normcase(got[0]) == os.path.normcase(os.path.join(_home(env, "claude"), "bin", "claude.exe"))
    # 用户用环境变量指定的永远最优先
    _touch(str(env.tmp / "override.exe"), b"MZ")
    monkeypatch.setenv("SERIAL_CLAUDE_EXE", str(env.tmp / "override.exe"))
    got = cc._resolve_claude_exe(force=True)
    assert os.path.normcase(got[0]) == os.path.normcase(str(env.tmp / "override.exe"))
    # 哪里都没有：一句人话，说的是「会自动装」，不再让用户去敲 npm
    # （APPDATA 也指到空目录：第 4.5 步会去 %APPDATA%\npm 兜底，这台机器上可能真装着）
    monkeypatch.delenv("SERIAL_CLAUDE_EXE")
    shutil.rmtree(_home(env, "claude"))
    monkeypatch.setenv("PATH", r"C:\Windows")
    monkeypatch.setenv("APPDATA", str(env.tmp / "noappdata"))
    with pytest.raises(cc.ClaudeNotFoundError) as e:
        cc._resolve_claude_exe(force=True)
    assert "自动下载安装" in str(e.value) and "npm install" not in str(e.value)


def test_codegraph_argv_prefers_the_tool_dir_copy(env, monkeypatch):
    from src.editor import nav_codegraph as ncg
    monkeypatch.delenv("APPDATA", raising=False)
    root = _home(env, "codegraph")
    _touch(os.path.join(root, "node.exe"), b"MZ")
    _touch(os.path.join(root, "lib", "dist", "bin", "codegraph.js"), b"// js")
    argv = ncg._cg_argv()
    assert argv is not None
    assert os.path.normcase(argv[0]) == os.path.normcase(os.path.join(root, "node.exe"))
    assert os.path.normcase(argv[-1]) == os.path.normcase(os.path.join(root, "lib", "dist", "bin", "codegraph.js"))
    assert ncg.available() is True


def test_ai_session_env_gets_the_tool_dir_runtimes(env, monkeypatch):
    """AI 会话的环境：工具目录里的 Node、Git 在 PATH 前面；Git 那批与 Windows 同名的
    小工具在最后。每次起会话现算，不依赖 worker 进程启动时的 PATH。"""
    from src.doc import doc_tools as dt
    _touch(os.path.join(_home(env, "node"), "node.exe"), b"MZ")
    _touch(os.path.join(_home(env, "git"), "cmd", "git.exe"), b"MZ")
    _touch(os.path.join(_home(env, "git"), "usr", "bin", "find.exe"), b"MZ")
    monkeypatch.setenv("PATH", r"C:\Windows")
    nodoc = env.tmp / "nodocenv"
    monkeypatch.setattr(dt, "_st", types.SimpleNamespace(
        BASE_DIR=str(nodoc), HOME_DIR=str(nodoc), SKILLS_DIR=str(nodoc / "skills"),
        DOCENV_DIR=str(nodoc / "docenv")))
    monkeypatch.setattr(dt, "backend_url", lambda: "")
    out = dt.build_env()
    parts = [os.path.normcase(os.path.normpath(p)) for p in out["PATH"].split(os.pathsep)]
    g = os.path.normcase(os.path.normpath(_home(env, "git")))
    assert parts[:3] == [os.path.normcase(os.path.normpath(_home(env, "node"))),
                         os.path.join(g, "cmd"), os.path.normcase(os.path.normpath(r"C:\Windows"))]
    assert parts[3:] == [os.path.join(g, "usr", "bin")]
    # 调用方自己的 PATH 没被动
    assert os.environ["PATH"] == r"C:\Windows"
    # 这份 out 会整个盖到子进程环境上：写进去的 PATH 必须是完整的。一个运行时目录都
    # 没有时不该出现 PATH 键——出现一个残缺的就等于把子进程的 PATH 弄丢
    for d in ("node", "git"):
        __import__("shutil").rmtree(_home(env, d))
    assert "PATH" not in dt.build_env(base_env={})
    assert "PATH" not in dt.build_env(base_env={"PATH": r"C:\Windows"})


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
