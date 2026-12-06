# -*- coding: utf-8 -*-
"""Node.js / npm 随安装包自带（2026-12-05 用户令「安装包里自带 npm」）。

三处接线，缺一处就打出「首启连 Node 都没有」的包，或者把 node.exe 的依赖平铺到
_internal\\ 顶层：
  · tools/fetch_runtime.py：打包前把 runtime\\node 备好（下载 → 核对官方校验值 → 解压 →
    验版本 → 换位）。**这里只在沙箱里用假包验它的编排**；
  · 前端控制台.spec：分析完再把 runtime\\ 原样追加进包（与 docenv 同一个道理）；
  · src/build.py：打包开头自动备好，发布守卫核对包里的那份在、完整、版本对、没被平铺。

不联网：下载与 node --version 都换成替身；假包在测试里现做。"""
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import types
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
import src.app_state as _app_state  # noqa: E402,F401  触发测试自隔离
from src import build  # noqa: E402
from src.res import catalog  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    yield


def _load():
    """把 tools/fetch_runtime.py 当模块加载（它的 ROOT 指向真实工程，测试里会换掉）。"""
    spec = importlib.util.spec_from_file_location(
        "fetch_runtime_under_test", os.path.join(ROOT, "tools", "fetch_runtime.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def env(tmp_path, monkeypatch):
    fr = _load()
    project = tmp_path / "project"                  # 假的工程根：offline_assets 与 runtime 都在这下面
    (project / "offline_assets" / "install").mkdir(parents=True)
    monkeypatch.setattr(fr, "ROOT", str(project))
    buf = io.StringIO()
    monkeypatch.setattr(fr, "say", lambda m: print(m, file=buf))
    return types.SimpleNamespace(fr=fr, project=project, runtime=project / "runtime", out=buf)


def _zip_with_node(version, top="node-v9.9.9-win-x64"):
    """一个假的 Node 免安装包：node.exe 的内容就是它的版本串，npm.cmd 是个空壳。"""
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(top + "/node.exe", version)
        z.writestr(top + "/npm.cmd", "@echo off")
        z.writestr(top + "/node_modules/npm/bin/npm-cli.js", "// npm")
    return b.getvalue()


def _spec(blob, version="9.9.9", **over):
    it = dict(catalog.get("node"))
    it.update({"file": "node-v%s-win-x64.zip" % version, "version": version, "size": len(blob),
               "min_size": len(blob), "sha256": hashlib.sha256(blob).hexdigest(), "sha512": None})
    it.update(over)
    return it


def _version_of(node_exe):
    """替身：不真跑 node，直接读假 node.exe 的内容当版本。"""
    with open(node_exe, "r", encoding="utf-8") as f:
        return f.read().strip()


def _downloader(blob, calls):
    def dl(urls_, dst):
        calls.append(list(urls_))
        with open(dst, "wb") as f:
            f.write(blob)
        return urls_[0]
    return dl


def _node(env):
    return env.runtime / "node"


# ------------------------------------------------------------------ 备好脚本的编排

def test_ensure_downloads_verifies_and_extracts_into_runtime(env):
    blob = _zip_with_node("v9.9.9")
    it = _spec(blob)
    calls = []
    rc, why = env.fr.ensure(str(env.runtime), it=it, downloader=_downloader(blob, calls),
                            version_of=_version_of)
    assert rc == 0 and why == "v9.9.9"
    assert (_node(env) / "node.exe").read_text(encoding="utf-8") == "v9.9.9"
    assert (_node(env) / "npm.cmd").is_file()
    assert (_node(env) / "node_modules" / "npm" / "bin" / "npm-cli.js").is_file()
    # 压缩包的顶层目录被剥掉；包留在 offline_assets/install 里（下次免下载）；
    # 临时目录与备份都没留下
    assert sorted(p.name for p in env.runtime.iterdir()) == [".node_meta.json", "node"]
    assert (env.project / "offline_assets" / "install" / it["file"]).read_bytes() == blob
    meta = json.loads((env.runtime / ".node_meta.json").read_text(encoding="utf-8"))
    assert meta["version"] == "9.9.9" and meta["sha256"] == it["sha256"] and meta["kind"] == "node"
    # 候选地址来自镜像表：国内镜像在前、官方在最后
    assert "registry.npmmirror.com" in calls[0][0] and calls[0][-1].startswith("https://nodejs.org/dist/")


def test_ready_runtime_is_skipped_and_check_does_not_write(env):
    blob = _zip_with_node("v9.9.9")
    it = _spec(blob)
    calls = []
    env.fr.ensure(str(env.runtime), it=it, downloader=_downloader(blob, calls),
                  version_of=_version_of)
    before = sorted(str(p) for p in env.runtime.rglob("*"))
    rc, why = env.fr.ensure(str(env.runtime), it=it, downloader=_downloader(blob, calls),
                            version_of=_version_of)
    assert rc == 0 and len(calls) == 1 and "跳过" in env.out.getvalue()
    assert sorted(str(p) for p in env.runtime.rglob("*")) == before
    # --check：好了 0；没好 1，且不下载不写盘
    assert env.fr.ensure(str(env.runtime), check=True, it=it, version_of=_version_of)[0] == 0
    empty = env.project / "elsewhere"
    calls.clear()
    assert env.fr.ensure(str(empty), check=True, it=it, downloader=_downloader(blob, calls),
                         version_of=_version_of)[0] == 1
    assert calls == [] and not empty.exists()
    # --dry-run：打印计划，不写盘
    calls.clear()
    env.fr.ensure(str(empty), dry_run=True, it=it, downloader=_downloader(blob, calls),
                  version_of=_version_of)
    assert calls == [] and not empty.exists() and "计划" in env.out.getvalue()


def test_a_package_already_in_offline_assets_is_reused(env):
    blob = _zip_with_node("v9.9.9")
    it = _spec(blob)
    (env.project / "offline_assets" / "install" / it["file"]).write_bytes(blob)
    calls = []
    rc, _ = env.fr.ensure(str(env.runtime), it=it, downloader=_downloader(blob, calls),
                          version_of=_version_of)
    assert rc == 0 and calls == [] and (_node(env) / "node.exe").is_file()


def test_a_package_with_another_checksum_in_offline_assets_is_replaced(env):
    blob = _zip_with_node("v9.9.9")
    it = _spec(blob)
    (env.project / "offline_assets" / "install" / it["file"]).write_bytes(blob + b"x")
    calls = []
    rc, _ = env.fr.ensure(str(env.runtime), it=it, downloader=_downloader(blob, calls),
                          version_of=_version_of)
    assert rc == 0 and len(calls) == 1
    assert (env.project / "offline_assets" / "install" / it["file"]).read_bytes() == blob


def test_a_hijacked_download_stops_before_anything_is_placed(env):
    good = _zip_with_node("v9.9.9")
    it = _spec(good)
    bad = _zip_with_node("v9.9.9").replace(b"npm-cli", b"evil-cli")
    calls = []
    with pytest.raises(env.fr.Fail) as e:
        env.fr.ensure(str(env.runtime), it=it, downloader=_downloader(bad, calls),
                      version_of=_version_of)
    assert "sha256 对不上" in str(e.value)
    assert not _node(env).exists() and not (env.runtime / ".node_meta.json").exists()
    assert sorted(p.name for p in env.runtime.iterdir()) == []


def test_a_runtime_with_another_version_is_replaced_and_the_old_one_survives_failure(env):
    """清单换版本后重跑：旧的先让位、新的验过才换上；新的是坏的，旧的还在。"""
    old = _zip_with_node("v9.9.8")
    env.fr.ensure(str(env.runtime), it=_spec(old, "9.9.8"), downloader=_downloader(old, []),
                  version_of=_version_of)
    new = _zip_with_node("v9.9.9")
    it = _spec(new)
    # --check 报没就绪（版本对不上）
    assert env.fr.ensure(str(env.runtime), check=True, it=it, version_of=_version_of)[0] == 1
    # 拿到的包被改动过：校验值这一关就拦下，走不到解压；旧的留着
    wrong = _zip_with_node("v9.9.7")
    with pytest.raises(env.fr.Fail) as e:
        env.fr.ensure(str(env.runtime), it=it, downloader=_downloader(wrong, []),
                      version_of=_version_of)
    assert "sha256 对不上" in str(e.value)
    assert (_node(env) / "node.exe").read_text(encoding="utf-8") == "v9.9.8"
    # 清单登记的版本写错了（包是完整的、校验值也对得上，解出来却不是清单说的那个版本）：
    # 验版本那一关拦下，不把版本不对的东西换上去；旧的还在
    with pytest.raises(env.fr.Fail) as e:
        env.fr.ensure(str(env.runtime), it=_spec(wrong), downloader=_downloader(wrong, []),
                      version_of=_version_of)
    assert "不可用" in str(e.value) and "版本是 v9.9.7" in str(e.value)
    assert (_node(env) / "node.exe").read_text(encoding="utf-8") == "v9.9.8"
    assert sorted(p.name for p in env.runtime.iterdir()) == [".node_meta.json", "node"]
    # 缓存里那个版本不对的包与清单的校验值对不上：重下，不拿它再试一遍
    calls = []
    assert env.fr.ensure(str(env.runtime), it=it, downloader=_downloader(new, calls),
                         version_of=_version_of)[0] == 0
    assert len(calls) == 1
    assert (_node(env) / "node.exe").read_text(encoding="utf-8") == "v9.9.9"
    assert sorted(p.name for p in env.runtime.iterdir()) == [".node_meta.json", "node"]


def test_leftovers_from_an_interrupted_run_are_cleaned_up(env):
    """上次中断：.new-* 是半截的新内容，清掉；.old-* 而正式位置空着，里面是唯一还能用的，搬回。"""
    env.runtime.mkdir(parents=True)
    (env.runtime / "node.new-111").mkdir()
    (env.runtime / "node.new-111" / "node.exe").write_text("v0")
    (env.runtime / "node.old-222").mkdir()
    (env.runtime / "node.old-222" / "node.exe").write_text("v9.9.8")
    (env.runtime / "node.old-222" / "npm.cmd").write_text("")
    blob = _zip_with_node("v9.9.9")
    rc, _ = env.fr.ensure(str(env.runtime), it=_spec(blob), downloader=_downloader(blob, []),
                          version_of=_version_of)
    assert rc == 0
    assert (_node(env) / "node.exe").read_text(encoding="utf-8") == "v9.9.9"
    assert not (env.runtime / "node.new-111").exists() and not (env.runtime / "node.old-222").exists()


def test_main_refuses_to_download_under_test_identity(env, monkeypatch):
    monkeypatch.setenv("FC_TEST_CHILD", "1")
    blob = _zip_with_node("v9.9.9")
    calls = []
    monkeypatch.setattr(env.fr, "ensure",
                        lambda *a, **k: env.fr.ensure.__wrapped__(*a, **k) if False else (_ for _ in ()).throw(
                            AssertionError("测试身份下不该走到 ensure")))
    assert env.fr.main([]) == 3
    assert "测试身份" in env.out.getvalue()
    # --check 在测试身份下是允许的（只读）
    monkeypatch.setattr(env.fr, "ensure", lambda *a, **k: (1, "还没有"))
    assert env.fr.main(["--check"]) == 1
    # 失败退出码：Fail → 2，其它异常 → 2，都带原因
    monkeypatch.delenv("FC_TEST_CHILD")
    monkeypatch.delenv("FC_STATE_DIR", raising=False)
    monkeypatch.setattr(env.fr, "ensure", lambda *a, **k: (_ for _ in ()).throw(env.fr.Fail("下载失败")))
    assert env.fr.main([]) == 2 and "下载失败" in env.out.getvalue()
    monkeypatch.setattr(env.fr, "ensure", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    assert env.fr.main([]) == 2 and "OSError" in env.out.getvalue()


# ------------------------------------------------------------------ 打包脚本的接线

def test_packaging_prepares_the_runtime_before_packing_and_stops_when_it_cannot(monkeypatch, capsys):
    monkeypatch.setattr(build, "_test_identity", lambda: False)
    ran = []

    def ok(argv, **kw):
        ran.append((list(argv), kw))
        return types.SimpleNamespace(returncode=0)
    monkeypatch.setattr(build.subprocess, "run", ok)
    build._ensure_bundled_runtime()
    argv, kw = ran[-1]
    assert argv[0] == sys.executable
    assert os.path.normcase(os.path.normpath(argv[1])).endswith(
        os.path.normcase(os.path.join("tools", "fetch_runtime.py")))
    assert os.path.normcase(os.path.normpath(kw.get("cwd", ""))) == os.path.normcase(os.path.normpath(build.BASE))
    # 备不好就停：不出首启连 Node 都没有的包
    monkeypatch.setattr(build.subprocess, "run",
                        lambda argv, **kw: types.SimpleNamespace(returncode=2))
    with pytest.raises(SystemExit) as e:
        build._ensure_bundled_runtime()
    assert "Node 运行时没能自动备好" in str(e.value) and "退出码 2" in str(e.value)
    # 脚本不在也停
    monkeypatch.setattr(build.os.path, "isfile", lambda p: False)
    with pytest.raises(SystemExit) as e:
        build._ensure_bundled_runtime()
    assert "找不到 tools/fetch_runtime.py" in str(e.value)


def test_packaging_does_nothing_under_test_identity(monkeypatch):
    monkeypatch.setattr(build, "_test_identity", lambda: True)
    ran = []
    monkeypatch.setattr(build.subprocess, "run", lambda *a, **k: ran.append(a))
    build._ensure_bundled_runtime()
    assert ran == []


def _fake_pkg(tmp_path, version="v24.19.0", files=("node.exe", "npm.cmd"), leak=()):
    app = tmp_path / "app"
    d = app / "_internal" / "runtime" / "node"
    d.mkdir(parents=True)
    for n in files:
        (d / n).write_text(version if n == "node.exe" else "")
    for n in leak:
        (app / "_internal" / n).write_text("")
    return app


def _version_run(out):
    def run(argv, **kw):
        assert argv[1:] == ["--version"]
        return types.SimpleNamespace(stdout=out + "\n")
    return run


def test_release_guard_requires_the_runtime_in_the_package(tmp_path, monkeypatch):
    app = _fake_pkg(tmp_path)
    monkeypatch.setattr(build.subprocess, "run", _version_run("v" + catalog.get("node")["version"]))
    build._check_bundled_runtime(str(app))            # 全对：放行
    # 缺 npm.cmd / 缺整个目录
    (app / "_internal" / "runtime" / "node" / "npm.cmd").unlink()
    with pytest.raises(SystemExit) as e:
        build._check_bundled_runtime(str(app))
    assert "缺 runtime\\node\\npm.cmd" in str(e.value)
    app2 = tmp_path / "app2"
    (app2 / "_internal").mkdir(parents=True)
    with pytest.raises(SystemExit) as e:
        build._check_bundled_runtime(str(app2))
    assert "没有随安装包自带的 Node 运行时" in str(e.value)


def test_release_guard_rejects_a_flattened_runtime(tmp_path, monkeypatch):
    app = _fake_pkg(tmp_path, leak=("node.exe",))
    monkeypatch.setattr(build.subprocess, "run", _version_run("v24.19.0"))
    with pytest.raises(SystemExit) as e:
        build._check_bundled_runtime(str(app))
    assert "平铺到了 _internal" in str(e.value)


def test_release_guard_rejects_a_version_the_catalog_does_not_list(tmp_path, monkeypatch):
    app = _fake_pkg(tmp_path)
    monkeypatch.setattr(build.subprocess, "run", _version_run("v22.0.0"))
    with pytest.raises(SystemExit) as e:
        build._check_bundled_runtime(str(app))
    assert "v22.0.0" in str(e.value) and catalog.get("node")["version"] in str(e.value)
    # 跑不起来也不放行
    monkeypatch.setattr(build.subprocess, "run",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("拒绝访问")))
    with pytest.raises(SystemExit) as e:
        build._check_bundled_runtime(str(app))
    assert "跑不起来" in str(e.value)


def test_the_three_wires_are_connected():
    """文本接线：备好在打包开头、守卫在发布检查里、spec 原样收 runtime、目录不入库。"""
    b = open(os.path.join(ROOT, "src", "build.py"), encoding="utf-8-sig").read()
    head = b.split("def build():", 1)[1][:900]
    assert "_ensure_docenv_for_packaging()" in head
    assert "_ensure_bundled_runtime()" in head
    assert head.index("_ensure_docenv_for_packaging()") < head.index("_ensure_bundled_runtime()")
    calls = [ln for ln in b.split("\n") if "_check_bundled_runtime(app_dir)" in ln
             and not ln.lstrip().startswith("def ")]
    assert len(calls) == 1
    assert b.index("def build():") < b.index(calls[0])
    spec = open(os.path.join(ROOT, "前端控制台.spec"), encoding="utf-8-sig").read()
    i = spec.index("_runtime = os.path.join(SPECPATH, 'runtime')")
    assert "if os.path.isdir(_runtime):" in spec[i:i + 200]
    assert "a.datas.append((os.path.join('runtime'," in spec
    # 分析完才追加：runtime 段在 docenv 段之后、COLLECT 之前；不进 Analysis(datas=…)
    assert spec.index("_docenv = os.path.join(SPECPATH, 'docenv')") < i < spec.index("coll = COLLECT(")
    assert not re.search(r"datas\s*=\s*[^)]*runtime", spec)
    assert "node.new-" in spec and "node.old-" in spec
    assert "_name == '.node_meta.json'" in spec
    # 目录常量与清单说的是同一个地方；目录不入库
    import src.app_state as st
    assert os.path.normcase(st.RUNTIME_DIR) == os.path.normcase(os.path.join(st.RES_DIR, "runtime"))
    assert os.path.dirname(os.path.normcase(catalog.bundled_dir("node", st.RES_DIR))) == \
        os.path.normcase(st.RUNTIME_DIR)
    ignore = open(os.path.join(ROOT, ".gitignore"), encoding="utf-8").read().split("\n")
    assert "/runtime/" in ignore


def test_real_download_helper_reports_every_source_and_keeps_nothing(env, monkeypatch):
    """真下载那一层（不联网）：每个源都失败时把各源原因列出来，.part 不留。"""
    class _Err(Exception):
        pass

    def boom(*a, **k):
        raise _Err("[WinError 10054] 连接被重置")
    monkeypatch.setattr(env.fr.urllib.request, "urlopen", boom)
    dst = str(env.project / "offline_assets" / "install" / "x.zip")
    with pytest.raises(env.fr.Fail) as e:
        env.fr._download(["https://a.invalid/x.zip", "https://b.invalid/x.zip"], dst)
    assert "a.invalid" in str(e.value) and "b.invalid" in str(e.value)
    assert not os.path.exists(dst) and not os.path.exists(dst + ".part")


def test_replace_retry_waits_for_a_scanner_and_gives_up_after_the_budget(env, monkeypatch, own_sleep):
    """改名撞上安全软件扫描：等它扫完；预算用尽才把错误抛出去（不裸调 os.replace）。"""
    import time as _t
    import threading
    slept = []
    own_sleep(slept.append)      # 只认本线程（原因见 conftest）
    src = env.project / "a.txt"
    src.write_text("x")
    dst = env.project / "b.txt"
    tries = {"n": 0}
    real, tid = os.replace, threading.get_ident()

    def flaky(a, b):
        if threading.get_ident() != tid:      # 别的线程的换名：不拦、不记
            return real(a, b)
        tries["n"] += 1
        if tries["n"] < 3:
            raise PermissionError(5, "拒绝访问")
        real(a, b)
    monkeypatch.setattr(env.fr.os, "replace", flaky)
    env.fr._replace_retry(str(src), str(dst), budget=30.0)
    assert tries["n"] == 3 and dst.read_text() == "x" and len(slept) == 2
    # 一直失败：到预算就抛
    monkeypatch.setattr(env.fr.os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError(5, "拒绝访问")))
    clock = iter([0.0, 100.0])
    real_time = env.fr.time.time

    def fake_time():                           # 这个假时钟只有两个值：别的线程来读不能把它耗掉
        return next(clock) if threading.get_ident() == tid else real_time()
    monkeypatch.setattr(env.fr.time, "time", fake_time)
    with pytest.raises(PermissionError):
        env.fr._replace_retry(str(dst), str(src), budget=30.0)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
