# -*- coding: utf-8 -*-
"""tools/build_docenv.py 与 tools/fetch_doc_tools.py 的单测。

这两个脚本**由用户本人执行**（联网下载、跑 pip 与 npm，属于安装链，AGENTS.md
权限铁律）。测试绝不触发那些动作：凡是会联网、起外部进程、写盘的地方全部换成
桩，只验证脚本的逻辑。另有一道闸门：测试身份下 main() 必须拒绝制作，一个目录
都不建。

覆盖：
  1. 清单一致：脚本里的 26 个库与运行时探针、requirements-doc.txt 是同一份
  2. 嵌入式 Python 的 ._pth 改法：正确、幂等（设计 6.8.2）
  3. 下载：校验一致走缓存不联网；大小或 sha256 不对就删文件报错
  4. pip / npm 的命令行；借哪个解释器
  5. 各步的落位：目录结构、失败即停、Python 库不落到嵌套目录里
  6. 换到正式位置：只替换工程根下带来历标记的 docenv；连接点、别人的目录一律拒绝；
     换不上把旧的搬回去
  7. 三项下载脚本：解好没解好的判定、落位事务、记录

写盘：只在 tmp_path（测试身份下钉在工程内的 .temp）。
"""
import ast
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import types
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
# 必须是本文件的第一处 src 导入：app_state 的测试自隔离在导入期把临时目录钉进
# 工程内的 .temp（conftest.py 只设了标记，不触发它）
import src.app_state as _app_state  # noqa: E402,F401


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "tools", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bde = _load("build_docenv")
ft = _load("fetch_doc_tools")

PTH_ORIG = ("python312.zip\n.\n\n"
            "# Uncomment to run site.main() automatically\n#import site\n")
PTH_WANT = ("python312.zip\n.\nLib\\site-packages\n\n"
            "# Uncomment to run site.main() automatically\nimport site\n")


# ---------------------------------------------------------------------
# 隔离闸门
# ---------------------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    """闸门在 conftest.py：先自检比对函数，再让被测环境自己报告临时目录。"""
    yield


REAL_ASSETS = os.path.join(ROOT, "offline_assets")


def _real_fingerprint():
    """真实工程里这两个脚本唯一可能误写的位置：offline_assets/ 的条目、工程根下
    docenv 开头的条目。条目名 + 修改时间。"""
    def stat_dir(d, pred):
        out = []
        if os.path.isdir(d):
            for n in sorted(os.listdir(d)):
                if pred(n):
                    out.append((n, os.stat(os.path.join(d, n)).st_mtime_ns))
        return out
    return stat_dir(REAL_ASSETS, lambda n: True), stat_dir(ROOT, lambda n: n.startswith("docenv"))


def _fingerprint_changed(before, after):
    return repr(before) != repr(after)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """把两个脚本的落点都指到 tmp 里：脚本里写死的工程根一律不碰。

    用例结束后对真实的 offline_assets/ 与工程根重新取一次指纹，必须与开始时
    一致（AGENTS.md：运行前后对真实目录做指纹，出现差异必须查清来源）。"""
    before = _real_fingerprint()
    # 自检：往指纹里塞一个新条目、改一个时间，比对都要报「变了」
    assert _fingerprint_changed(before, (before[0] + [(".docenv_cache", 1)], before[1]))
    assert _fingerprint_changed(([], before[1]), before)
    assert not _fingerprint_changed(before, (list(before[0]), list(before[1])))
    # 子目录名带中文：脚本的落点要经得起中文路径
    root = tmp_path / "工程"
    (root / "skills" / "_shared").mkdir(parents=True)
    (root / "offline_assets").mkdir()
    shutil.copy2(os.path.join(ROOT, "skills", "_shared", "requirements-doc.txt"),
                 str(root / "skills" / "_shared" / "requirements-doc.txt"))
    monkeypatch.setattr(bde, "ROOT", str(root))
    monkeypatch.setattr(bde, "TARGET", os.path.join(str(root), "docenv"))
    monkeypatch.setattr(bde, "CACHE", os.path.join(str(root), "offline_assets", ".docenv_cache"))
    monkeypatch.setattr(bde, "SHARED", os.path.join(str(root), "skills", "_shared"))
    monkeypatch.setattr(ft, "ROOT", str(root))
    monkeypatch.setattr(ft, "ASSETS", os.path.join(str(root), "offline_assets"))
    monkeypatch.setattr(ft, "STATE", os.path.join(str(root), "offline_assets", ".doc_tools.json"))
    yield root
    after = _real_fingerprint()
    assert not _fingerprint_changed(before, after), (
        "真实的 offline_assets/ 或工程根在用例期间变了（多半是某个函数把路径写进了"
        "默认参数，测试改模块变量没管到它）：之前 %r，之后 %r" % (before, after))


def _no_network(monkeypatch):
    """任何 urllib 请求都算测试失败。"""
    import urllib.request

    def boom(*_a, **_k):
        raise AssertionError("测试里不许联网")
    monkeypatch.setattr(urllib.request, "urlopen", boom)


def _write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _zip(path, files):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)


def _tree(root):
    """目录树 -> {相对路径（一律正斜杠）: 是不是目录}。"""
    out = {}
    for r, ds, fs in os.walk(root):
        for d in ds:
            out[os.path.relpath(os.path.join(r, d), root).replace(os.sep, "/")] = True
        for f in fs:
            out[os.path.relpath(os.path.join(r, f), root).replace(os.sep, "/")] = False
    return out


# =====================================================================
# 1. 清单一致
# =====================================================================

def test_py_libs_match_the_runtime_probe():
    """制作脚本装的、自检导入的、运行时探针探测的，必须是同一份清单。"""
    from src.doc import doc_tools as dt
    assert bde.PY_LIBS == tuple(dt.PY_LIBS)
    assert bde.PY_ALIASES == tuple(dt.PY_IMPORT_ALIASES)
    assert len(bde.PY_LIBS) == 26
    with open(os.path.join(ROOT, "skills", "_shared", "requirements-doc.txt"), encoding="utf-8") as f:
        req = {ln.strip() for ln in f if ln.strip() and not ln.startswith("#")}
    assert {bde._norm(r.split("==")[0]) for r in req} == {bde._norm(n) for n, _i in bde.PY_LIBS}


def test_no_function_bakes_a_project_path_into_its_defaults():
    """默认参数在定义时就定死了。哪个函数把工程里的路径写成默认值，测试把模块
    变量指到别处也管不到它——文件会落到真实的位置上去（2026-11-30 发生过）。"""
    import inspect
    for mod in (bde, ft):
        for name, fn in vars(mod).items():
            if not inspect.isfunction(fn) or fn.__module__ != mod.__name__:
                continue
            for pname, par in inspect.signature(fn).parameters.items():
                if par.default is inspect.Parameter.empty:
                    continue
                assert not (isinstance(par.default, str) and os.path.isabs(par.default)), (
                    "%s.%s 的参数 %s 把路径写成了默认值：%r" % (mod.__name__, name, pname, par.default))


def test_norm_is_pep503():
    assert bde._norm("pdfminer.six") == bde._norm("pdfminer_six") == bde._norm("PDFMiner.Six")
    assert bde._norm("typing_extensions") == bde._norm("typing-extensions")


def test_pinned_sources_are_consistent():
    """下载地址、包名、版本互相咬合；qpdf 的许可文件在包里真实存在的那一层。"""
    assert bde.PY_EMBED["url"].endswith("/" + bde.PY_EMBED["file"])
    assert bde.PY_EMBED["version"] in bde.PY_EMBED["file"] and bde.PY_EMBED["version"] in bde.PY_EMBED["url"]
    assert bde.QPDF["url"].endswith("/" + bde.QPDF["file"]) and bde.QPDF["version"] in bde.QPDF["file"]
    # 许可文件写的是包内 <top>/ 之下的相对位置
    assert not bde.QPDF["license"].startswith("/") and bde.QPDF["license"].endswith("license.html")
    for spec in (bde.PY_EMBED, bde.QPDF):
        assert len(spec["sha256"]) == 64 and spec["sha256"] == spec["sha256"].lower()
        assert spec["size"] > 0
    assert len(bde.PY_EMBED["md5"]) == 32
    from src.doc import doc_tools as dt
    assert set(bde.NODE_PKGS) == set(dt.NODE_LIBS)


# =====================================================================
# 2. ._pth 的改法
# =====================================================================

def test_fix_pth_enables_site_and_adds_site_packages():
    assert bde.fix_pth(PTH_ORIG) == PTH_WANT


def test_fix_pth_is_idempotent():
    once = bde.fix_pth(PTH_ORIG)
    assert bde.fix_pth(once) == once
    assert bde.fix_pth(bde.fix_pth(once)) == once


def test_fix_pth_accepts_forward_slashes_and_missing_dot():
    done = once = bde.fix_pth(PTH_ORIG).replace("Lib\\site-packages", "Lib/site-packages")
    assert bde.fix_pth(done) == done
    # 没有「.」那一行：追加在末尾，也只出现一次
    out = bde.fix_pth("python312.zip\nimport site\n")
    assert out == "python312.zip\nimport site\nLib\\site-packages\n"


def test_fix_pth_fails_loudly_when_site_cannot_be_enabled():
    """上游换了 ._pth 的写法、没有可启用的 site 行：制作必须失败，不能做出一个
    看着齐、其实找不到库的运行时。"""
    with pytest.raises(AssertionError):
        bde.fix_pth("python312.zip\n.\n")


def test_probe_code_runs_and_reports_missing_modules():
    """探针代码本身用真实的解释器跑一遍：输出一行 JSON，缺的模块带原因。"""
    r = subprocess.run([sys.executable, "-B", "-I", "-c", bde.probe_code(["json", "os", "no_such_module_xyz"])],
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    j = json.loads(r.stdout.strip().splitlines()[-1])
    assert j["py"] == "%d.%d.%d" % sys.version_info[:3]
    assert len(j["bad"]) == 1 and j["bad"][0].startswith("no_such_module_xyz:")


# =====================================================================
# 3. 下载
# =====================================================================

def test_download_uses_cache_without_network(home, monkeypatch):
    _no_network(monkeypatch)
    os.makedirs(bde.CACHE)
    body = b"PK" + b"x" * 98
    with open(os.path.join(bde.CACHE, bde.PY_EMBED["file"]), "wb") as f:
        f.write(body)
    import hashlib
    spec = dict(bde.PY_EMBED, size=len(body), sha256=hashlib.sha256(body).hexdigest())
    assert bde.download(spec, bde.CACHE) == os.path.join(bde.CACHE, spec["file"])


def test_download_refetches_when_the_cached_file_is_corrupt(home, monkeypatch):
    """缓存里的文件对不上（下了一半、被改过）：不能凑合用，重新下载。"""
    body = b"PK" + b"g" * 98
    import hashlib
    spec = dict(bde.PY_EMBED, size=len(body), sha256=hashlib.sha256(body).hexdigest())
    os.makedirs(bde.CACHE)
    cached = os.path.join(bde.CACHE, spec["file"])
    _write(cached + ".part", "half")                       # 上次下了一半的
    for bad in (b"PK" + b"x" * 98, body[:-1], body[:-1] + b"Z"):    # 内容不对、大小不对、同大小内容不同
        with open(cached, "wb") as f:
            f.write(bad)
        calls = []

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False
        import urllib.request
        monkeypatch.setattr(urllib.request, "urlopen",
                            lambda req, timeout: calls.append(1) or Resp(body))
        assert bde.download(spec, bde.CACHE) == cached and calls == [1]
        with open(cached, "rb") as f:
            assert f.read() == body
        assert not os.path.exists(cached + ".part")


def test_download_waits_out_a_scanner_before_renaming(home, monkeypatch):
    """下载完的 .part 改名撞上安全软件扫描（Windows 上文件被扫时改名报 WinError 5）：
    等它扫完再改名，不能一次失败就把校验已经通过的包删掉（2026-12-03 全量测试偶发红
    实锤——上面那条用例刚写完的 .part 正被扫，裸调 os.replace 直接抛）。"""
    body = b"PK" + b"w" * 98
    import hashlib
    spec = dict(bde.PY_EMBED, size=len(body), sha256=hashlib.sha256(body).hexdigest())
    os.makedirs(bde.CACHE)
    cached = os.path.join(bde.CACHE, spec["file"])

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: Resp(body))
    real_replace, calls, slept = os.replace, [], []
    monkeypatch.setattr(bde, "_SLEEP", lambda s: slept.append(s))

    def scanned_then_free(src, dst):        # 第一次撞上扫描，再试就放行了
        calls.append(src)
        if len(calls) == 1:
            raise PermissionError(5, "拒绝访问", dst)
        return real_replace(src, dst)

    monkeypatch.setattr(bde.os, "replace", scanned_then_free)
    assert bde.download(spec, bde.CACHE) == cached
    assert len(calls) == 2 and slept                   # 等过、再试成功
    with open(cached, "rb") as f:
        assert f.read() == body
    assert not os.path.exists(cached + ".part")
    # 预算用尽才放弃：错误照常抛出（对照——把预算调成 0，让它第一次失败就到头）。
    # 先删掉缓存里的成品，否则 download 直接用缓存、根本不走改名
    def always_denied(src, dst):
        raise PermissionError(5, "拒绝访问", dst)
    monkeypatch.setattr(bde.os, "replace", always_denied)
    monkeypatch.setattr(bde, "_REPLACE_WAIT_BUDGET", 0.0)
    os.remove(cached)
    with pytest.raises(PermissionError):
        bde.download(spec, bde.CACHE)


def test_download_fetches_then_verifies(home, monkeypatch):
    body = b"PK" + b"y" * 98
    import hashlib
    spec = dict(bde.PY_EMBED, size=len(body), sha256=hashlib.sha256(body).hexdigest())
    calls = []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False
    import urllib.request
    monkeypatch.delenv("FC_DOCENV_PY_URLS", raising=False)     # 没人传候选
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout: calls.append(req.full_url) or Resp(body))
    got = bde.download(spec, bde.CACHE)
    # 先试内置的国内镜像（2026-12-01 用户令「一定优先国内镜像」；原先是官方在前），一次成
    mirror = bde._BUILTIN_MIRRORS["python"] + "3.12.10/python-3.12.10-embed-amd64.zip"
    assert got == os.path.join(bde.CACHE, spec["file"]) and calls == [mirror]
    with open(got, "rb") as f:
        assert f.read() == body
    assert not os.path.exists(got + ".part")       # 不留半截文件


@pytest.mark.parametrize("what", ["size", "sha256", "error"])
def test_download_rejects_bad_file_and_cleans_up(home, monkeypatch, what):
    body = b"PK" + b"z" * 98
    import hashlib
    spec = dict(bde.PY_EMBED, size=len(body), sha256=hashlib.sha256(body).hexdigest())
    if what == "size":
        spec["size"] += 1
    elif what == "sha256":
        spec["sha256"] = "0" * 64

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False
    import urllib.request

    def urlopen(req, timeout):
        if what == "error":
            raise OSError("connection reset")
        return Resp(body)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    with pytest.raises(bde.Fail) as ei:
        bde.download(spec, bde.CACHE)
    dst = os.path.join(bde.CACHE, spec["file"])
    assert not os.path.exists(dst) and not os.path.exists(dst + ".part")
    assert {"size": "大小不对", "sha256": "sha256 不对", "error": "下载失败"}[what] in str(ei.value)


def test_extract_zip_refuses_escaping_paths(home, tmp_path):
    z = os.path.join(str(tmp_path), "a.zip")
    for bad in ("../x.txt", "/abs.txt", "C:/x.txt"):
        _zip(z, {"ok.txt": "1", bad: "!"})
        out = os.path.join(str(tmp_path), "out")
        with pytest.raises(bde.Fail):
            bde._extract_zip(z, out)
        assert not os.path.exists(os.path.join(out, "ok.txt"))   # 坏条目排在后面，前面的也一个都不解


def test_extract_zip_only_filter(home, tmp_path):
    z = os.path.join(str(tmp_path), "a.zip")
    _zip(z, {"top/bin/a.exe": "A", "top/bin/sub/b.dll": "B", "top/include/x.h": "X"})
    out = os.path.join(str(tmp_path), "out")
    bde._extract_zip(z, out, only=lambda n: n.startswith("top/bin/"))
    assert _tree(out) == {"top": True, "top/bin": True, "top/bin/a.exe": False,
                          "top/bin/sub": True, "top/bin/sub/b.dll": False}


# =====================================================================
# 4. pip / npm 的命令行，借哪个解释器
# =====================================================================

@pytest.mark.parametrize("ver,cross", [((3, 12), False), ((3, 14), True)])
def test_pip_argv(monkeypatch, ver, cross):
    """pip 用 --target 直接装进最终的 site-packages。

    2026-11-30 自审 G-1：原先是 --prefix，而 pip 不允许它和 --python-version 这组
    交叉参数同时用——借到的不是 3.12 时一上来就被拒。发布机上没有 3.12，实际
    会走的正是这条路；这条用例原先把错误行为钉成了期望。"""
    target = os.path.join("<暂存>", "python", "Lib", "site-packages")
    argv = bde.pip_argv("py.exe", ver, target, "req.txt")
    assert argv[:4] == ["py.exe", "-B", "-m", "pip"]      # -B：不往借来的 Python 里写字节码
    assert "--prefix" not in argv and "--user" not in argv
    assert "--no-warn-script-location" not in argv        # --target 不装小工具，没什么可警告
    for flag in ("--target", "--no-compile", "--only-binary=:all:", "-r"):
        assert flag in argv, flag
    assert argv[argv.index("--target") + 1] == target
    assert argv[argv.index("-r") + 1] == "req.txt"
    cross_flags = ["--python-version", "--implementation", "--abi", "--platform"]
    if cross:
        assert argv[argv.index("--python-version"):argv.index("--python-version") + 8] == [
            "--python-version", "3.12", "--implementation", "cp", "--abi", "cp312", "--platform", "win_amd64"]
    else:
        assert not set(cross_flags) & set(argv)


def test_pip_env_drops_conflicting_pip_variables_but_keeps_the_index(monkeypatch):
    """PIP_TARGET / PIP_PREFIX / PIP_USER 会和命令行的 --target 冲突，不给 pip；
    PIP_INDEX_URL 留着——内网靠它指向镜像（所以不用 --isolated）。"""
    for k in ("PIP_TARGET", "PIP_PREFIX", "PIP_USER", "PIP_INDEX_URL", "PYTHONPATH"):
        monkeypatch.setenv(k, "x")
    env = bde._clean_env()
    assert not {"PIP_TARGET", "PIP_PREFIX", "PIP_USER", "PYTHONPATH"} & set(env)
    assert env["PIP_INDEX_URL"] == "x" and env["PYTHONUTF8"] == "1"


def test_npm_argv_runs_the_cli_js_with_node(monkeypatch, tmp_path):
    cli = tmp_path / "node_modules" / "npm" / "bin" / "npm-cli.js"
    cli.parent.mkdir(parents=True)
    cli.write_text("//", encoding="utf-8")
    npm = str(tmp_path / "npm.cmd")
    _write(npm, "")
    monkeypatch.setattr(bde.shutil, "which", lambda n: {"npm": npm, "node": "node.exe"}.get(n))
    argv = bde.npm_argv("<暂存>")
    assert argv[:2] == ["node.exe", str(cli)]
    for flag in ("install", "--prefix", "<暂存>", "--ignore-scripts", "--no-audit", "--omit=dev"):
        assert flag in argv, flag


def test_npm_argv_falls_back_to_cmd_and_needs_npm(monkeypatch, tmp_path):
    npm = str(tmp_path / "npm.cmd")
    _write(npm, "")
    monkeypatch.setattr(bde.shutil, "which", lambda n: {"npm": npm, "node": "node.exe"}.get(n))
    argv = bde.npm_argv("<暂存>")
    assert argv[0].lower().endswith("cmd.exe") and argv[1:3] == ["/d", "/c"] and argv[3] == npm
    monkeypatch.setattr(bde.shutil, "which", lambda n: None)
    with pytest.raises(bde.Fail, match="npm"):
        bde.npm_argv("<暂存>")


def test_find_python_prefers_explicit_and_skips_unusable(home, monkeypatch, tmp_path):
    monkeypatch.delenv("FC_DOCENV_PYTHON", raising=False)
    monkeypatch.setattr(bde.shutil, "which", lambda n: None)
    ver = {"good.exe": (3, 12), "old.exe": (3, 11)}
    mine = os.path.join(bde.TARGET, "python", "fc-python.exe")
    monkeypatch.setattr(bde, "_version_of", lambda exe: ver.get(os.path.basename(exe)))
    monkeypatch.setattr(bde, "_has_pip", lambda exe: True)
    # 当前解释器换成 docenv 自己的入口（只换脚本看到的那个 sys，不动真的）
    monkeypatch.setattr(bde, "sys", types.SimpleNamespace(executable=mine))
    exe, got, _notes = bde.find_python("old.exe")
    assert (exe, got) == ("old.exe", (3, 11))          # 指定了就用指定的
    monkeypatch.setenv("FC_DOCENV_PYTHON", "good.exe")
    assert bde.find_python()[0] == "good.exe"          # 没指定：先看环境变量
    monkeypatch.delenv("FC_DOCENV_PYTHON")
    # 只剩 docenv 自己的入口：它没有 pip，不能拿来装库，跳过它，然后明说为什么
    with pytest.raises(bde.Fail) as ei:
        bde.find_python()
    assert "docenv 自己的入口" in str(ei.value) and "找不到能跑 pip" in str(ei.value)


def test_find_python_skips_those_without_pip(home, monkeypatch):
    monkeypatch.delenv("FC_DOCENV_PYTHON", raising=False)
    monkeypatch.setattr(bde.shutil, "which", lambda n: None)
    monkeypatch.setattr(bde, "_version_of", lambda exe: (3, 12) if exe == "a.exe" else None)
    monkeypatch.setattr(bde, "_has_pip", lambda exe: False)
    monkeypatch.setattr(bde, "sys", types.SimpleNamespace(executable="a.exe"))
    with pytest.raises(bde.Fail) as ei:
        bde.find_python()
    msg = str(ei.value)
    assert "没有 pip" in msg and "找不到能跑 pip" in msg


# =====================================================================
# 5. 各步的落位
# =====================================================================

def test_step_python_layout(home, monkeypatch, tmp_path):
    _no_network(monkeypatch)
    z = os.path.join(str(tmp_path), "embed.zip")
    _zip(z, {"python.exe": "MZ", "pythonw.exe": "MZw", "python312.zip": "", "python312._pth": PTH_ORIG})
    monkeypatch.setattr(bde, "download", lambda spec: z)
    stage = os.path.join(str(tmp_path), "stage")
    os.makedirs(stage)
    bde.step_python(stage)
    py = os.path.join(stage, "python")
    with open(os.path.join(py, "python312._pth"), encoding="utf-8") as f:
        assert f.read() == PTH_WANT
    with open(os.path.join(py, "fc-python.exe"), "rb") as f:
        assert f.read() == b"MZ"                         # python.exe 改名而来，不是副本
    # 入口只有 fc-python 这一个名字（2026-11-30 用户裁定）：docenv\python 排在 PATH
    # 最前，里面只要还有 python.exe / python3.exe，裸 python 就会落到嵌入式解释器上，
    # 劫持用户自己项目里的命令（没有 pip、不读 PYTHONPATH）。python.exe 直接改名、
    # 不留副本；pythonw.exe 同理
    assert sorted(n for n in os.listdir(py) if n.endswith(".exe")) == ["fc-python.exe", "fc-pythonw.exe"]
    with open(os.path.join(py, "fc-pythonw.exe"), "rb") as f:
        assert f.read() == b"MZw"
    # site-packages 由 pip 那一步建（--target 直接装进去），这一步不预建
    assert not os.path.exists(os.path.join(py, "Lib"))


def test_step_python_without_pythonw(home, monkeypatch, tmp_path):
    """嵌入式包里没有 pythonw.exe 也不要紧（改名那一步按存在与否处理）。"""
    _no_network(monkeypatch)
    z = os.path.join(str(tmp_path), "embed.zip")
    _zip(z, {"python.exe": "MZ", "python312.zip": "", "python312._pth": PTH_ORIG})
    monkeypatch.setattr(bde, "download", lambda spec: z)
    stage = os.path.join(str(tmp_path), "stage")
    os.makedirs(stage)
    bde.step_python(stage)
    assert [n for n in os.listdir(os.path.join(stage, "python")) if n.endswith(".exe")] == ["fc-python.exe"]


def test_step_pip_installs_straight_into_site_packages(home, monkeypatch, tmp_path):
    stage = os.path.join(str(tmp_path), "stage")
    os.makedirs(os.path.join(stage, "python", "Lib"))
    seen = []

    def fake_run(argv, cwd=None, env=None, timeout=None, label=""):
        seen.append(list(argv))
        if label == "pip":
            sp = argv[argv.index("--target") + 1]          # pip 把库直接装进这里
            for n, _i in bde.PY_LIBS + (("cryptography", "cryptography"),):
                _write(os.path.join(sp, "%s-1.0.dist-info" % n.replace("-", "_"), "METADATA"),
                       "Metadata-Version: 2.1\nName: %s\nVersion: 1.0\n" % n)
            _write(os.path.join(sp, "six.py"), "")
        return ""
    monkeypatch.setattr(bde, "_run", fake_run)
    lock, got = bde.step_pip(stage, "py.exe", (3, 12))
    sp = os.path.join(stage, "python", "Lib", "site-packages")
    assert os.path.isdir(sp) and not os.path.exists(os.path.join(sp, "site-packages"))
    assert os.listdir(os.path.join(stage, "python", "Lib")) == ["site-packages"]   # 没有借来的前缀目录
    assert got["pymupdf"] == "1.0" and got["cryptography"] == "1.0"    # 传递依赖也记下
    assert "pymupdf==1.0" in lock.splitlines() and "pdfminer-six==1.0" in lock
    assert "python-dateutil==1.0" in lock.splitlines()          # 包名是规范化的，锁文件能直接用
    assert lock == "\n".join(sorted(lock.splitlines(), key=str.lower)) + "\n"   # lock 是排好序的
    assert seen[0][seen[0].index("-r") + 1].endswith("requirements-doc.txt")
    assert seen[0][seen[0].index("--target") + 1] == sp
    assert seen[1][:2] == [os.path.join(stage, "python", "fc-python.exe"), "-m"]   # 然后预编译


def test_pip_and_node_steps_say_which_source_they_use(home, monkeypatch, tmp_path, capsys):
    """实际用的是哪个源要让人看得见（2026-12-01 用户令「一定优先国内镜像」）：镜像档位
    经 PIP_INDEX_URL / NPM_CONFIG_REGISTRY 传进来，日志里原先看不出——用户看到三个
    GitHub 文件回退了官方直连，以为整条链根本没走镜像。没指定时如实说「自己的默认
    配置」，不谎称走了镜像。

    打印的必须是**真正传给子进程的那份**（对抗审：桩原先不看 env，实现改成从
    os.environ 打印也测不出来）。"""
    monkeypatch.setenv("PIP_INDEX_URL", "https://tuna/simple")
    monkeypatch.setenv("npm_config_registry", "https://npmmirror")   # 小写也算：环境变量不分大小写
    got = {}                                    # 真正传给子进程的环境里的源

    def fake_run(argv, cwd=None, env=None, timeout=None, label=""):
        got[label] = (env or {}).get("PIP_INDEX_URL"), (env or {}).get("NPM_CONFIG_REGISTRY")
        if label == "pip":
            sp = argv[argv.index("--target") + 1]
            for n, _i in bde.PY_LIBS:
                _write(os.path.join(sp, "%s-1.0.dist-info" % n.replace("-", "_"), "METADATA"),
                       "Name: %s\nVersion: 1.0\n" % n)
        elif label == "npm":
            for n, v in bde.NODE_PKGS.items():
                _write(os.path.join(cwd, "node_modules", n, "package.json"),
                       json.dumps({"version": v, "license": "MIT"}))
        return ""
    monkeypatch.setattr(bde, "_run", fake_run)

    def both(sub):
        got.clear()
        stage = os.path.join(str(tmp_path), sub)       # 每轮一个新的暂存目录
        os.makedirs(os.path.join(stage, "python", "Lib"))
        bde.step_pip(stage, "py.exe", (3, 12))
        bde.step_node(stage)
        return capsys.readouterr().out
    out = both("a")
    assert "  pip 源：https://tuna/simple" in out
    assert "  npm 源：https://npmmirror" in out
    assert got["pip"] == ("https://tuna/simple", "https://npmmirror")   # 打印的就是子进程拿到的
    assert got["npm"] == ("https://tuna/simple", "https://npmmirror")
    # 没指定：如实说没走镜像，子进程的环境里也确实没有
    monkeypatch.delenv("PIP_INDEX_URL")
    monkeypatch.delenv("npm_config_registry")
    out = both("b")
    assert "  pip 源：pip 自己的默认配置（没有指定镜像）" in out
    assert "  npm 源：npm 自己的默认配置（没有指定镜像）" in out
    assert got["pip"] == (None, None) and got["npm"] == (None, None)
    # 上面几轮里子进程的环境与 os.environ 恰好一样，「打印的是哪一份」其实分不出来。
    # 把两者故意弄成不一样：打印的必须是子进程拿到的那份
    real_clean = bde._clean_env
    monkeypatch.setenv("PIP_INDEX_URL", "https://parent/has/this")
    monkeypatch.setattr(bde, "_clean_env",
                        lambda extra=None: dict(real_clean(extra), PIP_INDEX_URL="https://child/gets/this"))
    out = both("c")
    assert "  pip 源：https://child/gets/this" in out and "parent" not in out
    assert got["pip"][0] == "https://child/gets/this"


def test_dist_versions_reads_the_package_name_from_metadata(tmp_path):
    """发行版名字里的版本号什么形态都有（自审 G-2）：`python_dateutil-2.9.0.post0`
    原先剥不掉版本号，被误判成缺库、制作失败。包名以 METADATA 的 Name: 为准。"""
    sp = tmp_path / "sp"
    cases = {"python_dateutil-2.9.0.post0.dist-info": ("python-dateutil", "2.9.0.post0"),
             "python_pptx-1.0.2.post1.dist-info": ("python-pptx", "1.0.2.post1"),
             "foo-1.0rc1.dist-info": ("foo", "1.0rc1"),
             "bar-1.0.dev3.dist-info": ("bar", "1.0.dev3"),
             "PyMuPDF-1.26.4.dist-info": ("pymupdf", "1.26.4")}
    for d, (name, ver) in cases.items():
        _write(str(sp / d / "METADATA"), "Metadata-Version: 2.4\nName: %s\nVersion: %s\n" % (name, ver))
    # Name: 读不到（旧格式的元数据）：退回目录名，按最后一个连字符剥
    _write(str(sp / "old_pkg-0.9.1.dist-info" / "METADATA"), "Metadata-Version: 2.1\nVersion: 0.9.1\n")
    got = bde.dist_versions(str(sp))
    assert got["python-dateutil"] == "2.9.0.post0" and got["python-pptx"] == "1.0.2.post1"
    assert got["foo"] == "1.0rc1" and got["bar"] == "1.0.dev3" and got["pymupdf"] == "1.26.4"
    assert got["old-pkg"] == "0.9.1"
    for n, _imp in bde.PY_LIBS:
        if bde._norm(n) in ("python-dateutil", "python-pptx", "pymupdf"):
            assert bde._norm(n) in got, n


def test_step_pip_fails_when_a_library_is_missing(home, monkeypatch, tmp_path):
    stage = os.path.join(str(tmp_path), "stage")
    os.makedirs(os.path.join(stage, "python", "Lib"))

    def fake_run(argv, cwd=None, env=None, timeout=None, label=""):
        if label == "pip":
            sp = argv[argv.index("--target") + 1]
            for n, _i in bde.PY_LIBS[:-1]:                  # 少了 six
                _write(os.path.join(sp, "%s-1.0.dist-info" % n.replace("-", "_"), "METADATA"),
                       "Name: %s\nVersion: 1.0\n" % n)
        return ""
    monkeypatch.setattr(bde, "_run", fake_run)
    with pytest.raises(bde.Fail, match="six"):
        bde.step_pip(stage, "py.exe", (3, 12))


def test_step_pip_prefers_the_lock_file(home, monkeypatch, tmp_path):
    _write(os.path.join(bde.SHARED, "requirements-doc.lock.txt"), "six==1.0\n")
    assert bde.requirements_file()[1] is True
    assert bde.requirements_file()[0].endswith("requirements-doc.lock.txt")


def test_step_qpdf_layout(home, monkeypatch, tmp_path):
    _no_network(monkeypatch)
    top = bde.QPDF["top"]
    z = os.path.join(str(tmp_path), "qpdf.zip")
    _zip(z, {top + "/bin/qpdf.exe": "MZ", top + "/bin/qpdf30.dll": "MZ",
             top + "/bin/vcruntime140.dll": "MZ", top + "/include/qpdf/qpdf.h": "h",
             top + "/lib/qpdf.lib": "l",
             top + "/" + bde.QPDF["license"]: "<html>Apache License</html>"})
    monkeypatch.setattr(bde, "download", lambda spec: z)
    stage = os.path.join(str(tmp_path), "stage")
    bde.step_qpdf(stage)
    q = os.path.join(stage, "qpdf")
    assert _tree(q) == {"qpdf.exe": False, "qpdf30.dll": False, "vcruntime140.dll": False,
                        "LICENSE.html": False}
    with open(os.path.join(q, "LICENSE.html"), encoding="utf-8") as f:
        assert "Apache" in f.read()


def test_step_qpdf_fails_without_the_entry(home, monkeypatch, tmp_path):
    _no_network(monkeypatch)
    z = os.path.join(str(tmp_path), "qpdf.zip")
    _zip(z, {bde.QPDF["top"] + "/bin/other.exe": "MZ"})
    monkeypatch.setattr(bde, "download", lambda spec: z)
    with pytest.raises(bde.Fail, match="qpdf.exe"):
        bde.step_qpdf(os.path.join(str(tmp_path), "stage"))


def test_step_qpdf_fails_without_the_license(home, monkeypatch, tmp_path):
    """随包分发必须带许可全文：包里没有就是没有，报 Fail 而不是裸 FileNotFoundError
    （自审 G-14）。"""
    _no_network(monkeypatch)
    z = os.path.join(str(tmp_path), "qpdf.zip")
    _zip(z, {bde.QPDF["top"] + "/bin/qpdf.exe": "MZ"})
    monkeypatch.setattr(bde, "download", lambda spec: z)
    with pytest.raises(bde.Fail, match="许可"):
        bde.step_qpdf(os.path.join(str(tmp_path), "stage"))


def test_version_probe_rejects_a_32_bit_interpreter(monkeypatch):
    """docenv 是 64 位的：32 位的 pip 装不出来，不能借（自审 G-14）。"""
    monkeypatch.setattr(bde, "_run", lambda argv, **kw: "3 12 64" if "struct" in argv[-1] else "")
    assert bde._version_of("py.exe") == (3, 12)
    monkeypatch.setattr(bde, "_run", lambda argv, **kw: "3 12 32")
    assert bde._version_of("py.exe") is None
    seen = []
    monkeypatch.setattr(bde, "_run", lambda argv, **kw: seen.append(list(argv)) or "3 12 64")
    bde._version_of("py.exe")
    assert "-B" in seen[0]                      # 探测不往借来的 Python 里写字节码


def test_step_node_writes_package_json_and_reads_versions(home, monkeypatch, tmp_path):
    stage = os.path.join(str(tmp_path), "stage")
    os.makedirs(stage)
    seen = []

    def fake_run(argv, cwd=None, env=None, timeout=None, label=""):
        seen.append(list(argv))
        nm = os.path.join(stage, "node_modules")
        for n, v in bde.NODE_PKGS.items():
            _write(os.path.join(nm, n, "package.json"), json.dumps({"version": v, "license": "MIT"}))
        return ""
    monkeypatch.setattr(bde, "_run", fake_run)
    got = bde.step_node(stage)
    assert got["docx"]["version"] == bde.NODE_PKGS["docx"] and got["pdf-lib"]["license"] == "MIT"
    with open(os.path.join(stage, "package.json"), encoding="utf-8") as f:
        pkg = json.load(f)
    assert pkg["private"] is True and pkg["dependencies"] == bde.NODE_PKGS
    assert seen[0][seen[0].index("--prefix") + 1] == stage


def test_step_node_fails_when_npm_installed_nothing(home, monkeypatch, tmp_path):
    stage = os.path.join(str(tmp_path), "stage")
    os.makedirs(stage)
    monkeypatch.setattr(bde, "_run", lambda *a, **k: "")
    with pytest.raises(bde.Fail, match="node_modules"):
        bde.step_node(stage)


def _fake_docenv(root, have=("fc", "qpdf", "nm")):
    """一个只够 probe() 认路用的假 docenv：文件是空的，子进程全部打桩。"""
    d = os.path.join(str(root), "docenv")
    if "fc" in have:
        _write(os.path.join(d, "python", "fc-python.exe"), "")
    if "qpdf" in have:
        _write(os.path.join(d, "qpdf", "qpdf.exe"), "")
    if "nm" in have:
        os.makedirs(os.path.join(d, "node_modules"), exist_ok=True)
    return d


def test_probe_reports_incomplete_docenv(home, monkeypatch):
    def never(*a, **k):
        raise AssertionError("docenv 不完整时不该去执行任何东西")
    monkeypatch.setattr(bde.subprocess, "run", never)
    incomplete = "docenv 不完整：缺 fc-python.exe、qpdf.exe 或 node_modules"
    assert bde.probe(_fake_docenv(home, have=()))["bad"] == [incomplete]
    for have in (("fc",), ("fc", "qpdf"), ("qpdf", "nm")):
        shutil.rmtree(os.path.join(str(home), "docenv"), ignore_errors=True)     # 每轮只放这一份
        assert bde.probe(_fake_docenv(home, have=have))["bad"] == [incomplete]


def test_probe_says_redo_when_a_bare_python_entry_is_there(home, monkeypatch):
    """入口目录里混进了裸 python.exe（旧版制作脚本留下的；入口只留 fc-python.exe，
    2026-11-30 用户裁定）：自检判它不过，main() 才会重做——否则「输入没变、自检通过」
    地跳过，而运行时为了不劫持裸 python，把这个目录整个挡在 AI 会话的 PATH 外，那台
    机器上的 fc-python 永远进不了 PATH。不起子进程就下结论。"""
    def never(*a, **k):
        raise AssertionError("入口目录里有裸 Python 时不该去执行任何东西")
    monkeypatch.setattr(bde.subprocess, "run", never)
    d = _fake_docenv(home)
    for bare in ("python.exe", "python3.exe", "pythonw.exe"):
        _write(os.path.join(d, "python", bare), "")
        assert bde.probe(d)["bad"] == ["入口目录里有多余的 %s（旧版制作脚本留下的），要重做" % bare]
        os.remove(os.path.join(d, "python", bare))


@pytest.mark.parametrize("stdout,rc,want_bad,goes_on", [
    # 解释器给了能解析的结果（哪怕有缺的库）：接着查 qpdf 与 node
    ('{"py": "3.12.10", "bad": []}', 0, [], True),
    ('{"py": "3.12.10", "bad": ["fitz: No module named \'fitz\'"]}', 0, ["fitz: No module named 'fitz'"], True),
    # 解释器异常退出、输出解析不了：到这里就停，后面不查了
    ("", 1, ["fc-python 异常退出：boom"], False),
    ("not json", 0, ["探针输出无法解析"], False),
])
def test_probe_parses_the_interpreter_output(home, monkeypatch, stdout, rc, want_bad, goes_on):
    d = _fake_docenv(home)
    seen = []

    def fake_run(argv, **kw):
        seen.append((list(argv), kw.get("env"), kw.get("timeout")))
        return type("R", (), {"returncode": rc, "stdout": stdout, "stderr": "boom"})
    monkeypatch.setattr(bde.subprocess, "run", fake_run)
    monkeypatch.setattr(bde, "_run", lambda argv, **kw: "qpdf version 12.4.2")
    monkeypatch.setattr(bde.shutil, "which", lambda n: "node.exe")
    out = bde.probe(d)
    assert out["bad"] == want_bad and out["node_bad"] == []
    assert out["qpdf"] == ("qpdf version 12.4.2" if goes_on else "")
    argv, env, timeout = seen[0]
    assert argv[0] == os.path.join(d, "python", "fc-python.exe") and argv[1] == "-E"
    assert argv[2] == "-B"                       # 自检只读：没预编译到的库也不写字节码
    assert env["MPLBACKEND"] == "Agg" and timeout == 600
    names = ast.literal_eval(argv[4].split("for m in ")[1].split(":\n")[0])
    assert names == [imp for _n, imp in bde.PY_LIBS] + ["fitz"]


def test_probe_reports_node_and_qpdf_problems(home, monkeypatch):
    d = _fake_docenv(home)

    def run(argv, **kw):
        if "qpdf" in argv[0]:
            raise bde.Fail("qpdf 失败（退出码 1）：boom")
        return ""
    monkeypatch.setattr(bde, "_run", run)                  # 空的 qpdf.exe / node 不许真去执行
    monkeypatch.setattr(bde.subprocess, "run", lambda *a, **k: type("R", (), {
        "returncode": 0, "stdout": '{"py": "3.12.10", "bad": []}', "stderr": ""})())
    monkeypatch.setattr(bde.shutil, "which", lambda n: None)      # 没有 node
    out = bde.probe(d)
    assert out["node_bad"] == list(bde.NODE_PKGS) and out["bad"] == ["qpdf：qpdf 失败（退出码 1）：boom"]
    monkeypatch.setattr(bde.shutil, "which", lambda n: "node.exe")
    monkeypatch.setattr(bde, "_run", lambda argv, **kw: "qpdf version 12.4.2")
    out = bde.probe(d)
    assert out["node_bad"] == [] and out["bad"] == [] and out["qpdf"] == "qpdf version 12.4.2"


def test_probe_timeout_is_reported_not_raised(home, monkeypatch):
    d = _fake_docenv(home)

    def timeout(*a, **k):
        raise subprocess.TimeoutExpired(cmd="fc-python", timeout=600)
    monkeypatch.setattr(bde.subprocess, "run", timeout)
    assert bde.probe(d)["bad"] == ["导入超时（10 分钟）"]


# =====================================================================
# 6. 换到正式位置
# =====================================================================

def _ours(path, inputs=None):
    _write(os.path.join(path, "a.txt"), "new")
    bde.write_manifest(path, inputs or bde.current_inputs("r" * 64), {"six": "1.0"},
                       {"docx": {"version": "9", "license": "MIT"}}, {"py": "3.12.10", "bad": []})


def test_manifest_round_trip(home):
    d = os.path.join(str(home), "docenv")
    _ours(d)
    mf = bde.read_manifest(d)
    assert mf[bde.MARK] == bde.STAMP and mf["inputs"]["requirements_sha256"] == "r" * 64
    assert mf["python"]["sha256"] == bde.PY_EMBED["sha256"] and mf["qpdf"]["sha256"] == bde.QPDF["sha256"]
    assert bde.up_to_date(mf, "r" * 64) and not bde.up_to_date(mf, "0" * 64)
    _write(os.path.join(d, "MANIFEST.json"), "{not json")
    assert bde.read_manifest(d) is None
    _write(os.path.join(d, "MANIFEST.json"), json.dumps({"hello": 1}))
    assert bde.read_manifest(d) is None            # 没有来历标记：不是本脚本生成的
    assert not bde.up_to_date(None, "r" * 64)


def test_assert_replaceable_refuses_everything_but_ours(home, tmp_path):
    assert bde.assert_replaceable(bde.TARGET) is True        # 还没有：可以
    other = os.path.join(str(home), "not-docenv")
    with pytest.raises(bde.Fail, match="不叫 docenv"):
        bde.assert_replaceable(other)
    far = os.path.join(str(tmp_path), "docenv")
    with pytest.raises(bde.Fail, match="工程根"):
        bde.assert_replaceable(far)
    _write(bde.TARGET, "file")                                    # 是个文件
    with pytest.raises(bde.Fail, match="指向别的位置|不是目录"):
        bde.assert_replaceable(bde.TARGET)
    os.remove(bde.TARGET)
    _write(os.path.join(bde.TARGET, "用户的东西.txt"), "x")          # 别人的目录
    with pytest.raises(bde.Fail, match="来历标记"):
        bde.assert_replaceable(bde.TARGET)
    assert os.path.isfile(os.path.join(bde.TARGET, "用户的东西.txt"))  # 拒绝，且一个字节没动
    _write(os.path.join(bde.TARGET, "MANIFEST.json"), "{bad")
    with pytest.raises(bde.Fail, match="来历标记"):
        bde.assert_replaceable(bde.TARGET)
    _ours(bde.TARGET)
    assert bde.assert_replaceable(bde.TARGET) is True        # 自己生成的：可以


@pytest.mark.skipif(os.name != "nt", reason="连接点是 Windows 的东西")
def test_assert_replaceable_refuses_a_junction(home, tmp_path):
    """docenv 是个连接点、指向别处：拒绝。否则删它会顺着连到目标目录去。

    目标目录故意做得像个正常的 docenv（带本脚本的来历标记）：这样「不是自己
    生成的」那道检查拦不住它，只能靠「位置不对 / 是连接点」这两道。"""
    real = os.path.join(str(tmp_path), "别处")
    _write(os.path.join(real, "重要.txt"), "keep")
    _ours(real)
    r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", bde.TARGET, real],
                       capture_output=True)                  # 输出是 GBK，不按文本解码
    assert r.returncode == 0, r.stdout + r.stderr
    try:
        assert os.path.isdir(bde.TARGET)                      # 看起来像个目录
        assert bde.read_manifest(bde.TARGET) is not None      # 来历标记也是齐的
        with pytest.raises(bde.Fail, match="指向别的位置|连接点"):
            bde.assert_replaceable(bde.TARGET)
        stage = os.path.join(str(home), "docenv.new-1")
        _write(os.path.join(stage, "a.txt"), "new")
        with pytest.raises(bde.Fail):
            bde.replace(stage, bde.TARGET)
        assert os.path.isdir(stage)                           # 新的内容原地不动
    finally:
        os.rmdir(bde.TARGET)                                  # 只摘掉连接点本身
    with open(os.path.join(real, "重要.txt")) as f:
        assert f.read() == "keep"                             # 目标没被动
    assert os.path.isfile(os.path.join(real, "MANIFEST.json"))


def test_replace_installs_and_swaps(home):
    stage = os.path.join(str(home), "docenv.new-1")
    _write(os.path.join(stage, "a.txt"), "new")
    bde.replace(stage, bde.TARGET)
    assert os.path.isfile(os.path.join(bde.TARGET, "a.txt")) and not os.path.exists(stage)
    # 第二次：旧的先让位，新的就位，旧的删掉
    _write(os.path.join(bde.TARGET, "old.txt"), "old")
    _ours(bde.TARGET)
    stage = os.path.join(str(home), "docenv.new-2")
    _write(os.path.join(stage, "a.txt"), "newer")
    bde.replace(stage, bde.TARGET)
    assert not os.path.exists(os.path.join(bde.TARGET, "old.txt"))
    with open(os.path.join(bde.TARGET, "a.txt")) as f:
        assert f.read() == "newer"
    assert bde.leftovers(bde.TARGET) == []


def test_replace_puts_the_old_one_back_when_the_new_one_cannot_land(home, monkeypatch):
    _ours(bde.TARGET)
    with open(os.path.join(bde.TARGET, "a.txt"), "w") as f:
        f.write("old")
    stage = os.path.join(str(home), "docenv.new-1")
    _write(os.path.join(stage, "a.txt"), "new")
    real = os.rename
    calls = []

    def rename(a, b):
        calls.append((a, b))
        if len(calls) == 2:                       # 旧的那一步成功，新的就位那一步失败
            raise OSError("locked")
        return real(a, b)
    monkeypatch.setattr(bde.os, "rename", rename)
    # 这两条测的是收场语义：换位带等待（撞上扫描要等），这里不等
    monkeypatch.setattr(bde, "_RENAME_WAIT_BUDGET", 0)
    with pytest.raises(bde.Fail, match="原来的没动") as ei:
        bde.replace(stage, bde.TARGET)
    assert not getattr(ei.value, "keep_stage", False)   # 旧的搬回去了：暂存可以照常清
    with open(os.path.join(bde.TARGET, "a.txt")) as f:
        assert f.read() == "old"                  # 旧的搬回去了
    assert os.path.isdir(stage)                   # 新的还在暂存目录里（main 会清掉）
    assert [p for p in bde.leftovers(bde.TARGET) if ".old-" in p] == []   # 没留下备份


def test_replace_waits_out_a_scanner_before_moving_the_old_one(home, monkeypatch):
    """「旧的挪开」撞上安全软件扫描（WinError 5）：等它扫完再换，不白白报「挪不开」
    （同类裸调在取数脚本那边真撞过，见 test_place_waits_out_a_scanner…）。
    对照：预算为 0（= 原来的裸调）时同样的扫描直接报「挪不开」，原位的没动。"""
    _ours(bde.TARGET)
    with open(os.path.join(bde.TARGET, "a.txt"), "w") as f:
        f.write("old")
    stage = os.path.join(str(home), "docenv.new-1")
    _write(os.path.join(stage, "a.txt"), "new")
    real_rename = os.rename
    state = {"blocked": 0, "always": False}

    def scanning_rename(a, b):
        first = os.path.basename(str(a)) == os.path.basename(bde.TARGET)   # target → .old-*
        if first and (state["always"] or state["blocked"] < 2):
            state["blocked"] += 1
            raise PermissionError(13, "拒绝访问", str(a), 5)              # winerror=5
        return real_rename(a, b)

    monkeypatch.setattr(bde.os, "rename", scanning_rename)
    monkeypatch.setattr(bde, "_SLEEP", lambda s: None)
    bde.replace(stage, bde.TARGET)
    assert state["blocked"] == 2                 # 拦了两次，第三次放行
    with open(os.path.join(bde.TARGET, "a.txt")) as f:
        assert f.read() == "new"
    assert not os.path.exists(stage) and bde.leftovers(bde.TARGET) == []
    # ---- 对照：恒被占用 + 不等（裸调的行为）----
    stage2 = os.path.join(str(home), "docenv.new-2")
    _write(os.path.join(stage2, "a.txt"), "newer")
    _ours(bde.TARGET)
    state.update(blocked=0, always=True)
    monkeypatch.setattr(bde, "_RENAME_WAIT_BUDGET", 0)
    with pytest.raises(bde.Fail, match="挪不开"):
        bde.replace(stage2, bde.TARGET)
    with open(os.path.join(bde.TARGET, "a.txt")) as f:
        assert f.read() == "new"                 # 原位的没动
    assert os.path.isdir(stage2)                 # 暂存还在


def test_replace_keeps_the_stage_when_even_the_rollback_fails(home, monkeypatch, capsys):
    """新的就不了位、旧的也搬不回来（自审 G-4）：旧运行时留在 .old-*，刚做好的暂存
    是唯一完整的另一份——不能跟着 finally 删掉，异常上标 keep_stage，main 据此留下它，
    并把两边的路径都告诉用户。"""
    _ours(bde.TARGET)
    with open(os.path.join(bde.TARGET, "a.txt"), "w") as f:
        f.write("old")
    stage = os.path.join(str(home), "docenv.new-1")
    _write(os.path.join(stage, "a.txt"), "new")
    real = os.rename
    calls = []

    def rename(a, b):
        calls.append((a, b))
        if len(calls) >= 2:                       # 新的就位失败，搬回去也失败
            raise OSError("locked")
        return real(a, b)
    monkeypatch.setattr(bde.os, "rename", rename)
    monkeypatch.setattr(bde, "_RENAME_WAIT_BUDGET", 0)     # 同上：测收场，不等
    with pytest.raises(bde.Fail) as ei:
        bde.replace(stage, bde.TARGET)
    assert getattr(ei.value, "keep_stage", False) is True
    assert "搬不回来" in str(ei.value) and stage in str(ei.value) and ".old-" in str(ei.value)
    kept = [p for p in bde.leftovers(bde.TARGET) if ".old-" in p]
    assert len(kept) == 1 and os.path.isdir(stage)
    with open(os.path.join(kept[0], "a.txt")) as f:
        assert f.read() == "old"                  # 原来的运行时完好地留在备份里
    # 清掉上一段的现场，再走一遍 main：同样的故障下，暂存不被 main 的 finally 删掉
    shutil.rmtree(stage)
    shutil.rmtree(kept[0])
    _ours(bde.TARGET)                             # 正式位置上重新放一份我们的旧运行时
    calls.clear()
    monkeypatch.setattr(bde, "build", lambda st, exe, ver: _write(os.path.join(st, "built.txt"), ""))
    _patch_planning(monkeypatch)
    monkeypatch.delenv("FC_TEST_CHILD", raising=False)
    monkeypatch.delenv("FC_STATE_DIR", raising=False)
    _no_network(monkeypatch)
    assert bde.main([]) == 1
    out = capsys.readouterr().out
    assert "没做成" in out and "新做的留在" in out and "原来的运行时留在" in out
    left = bde.leftovers(bde.TARGET)
    new = [p for p in left if ".new-" in p]
    assert len(new) == 1 and os.path.isfile(os.path.join(new[0], "built.txt"))   # 刚做好的留着
    assert len([p for p in left if ".old-" in p]) == 1 and not os.path.lexists(bde.TARGET)
    for p in left:
        shutil.rmtree(p)


def test_main_refuses_before_building_when_old_docenv_is_not_ours(home, monkeypatch, capsys):
    """工程里已有一个不是本脚本做的 docenv/：开做前就拒绝（自审 G-4：原来要等
    下载、pip、npm 全做完才在替换那一步拒绝，白跑十几分钟几百 MB）。"""
    _write(os.path.join(bde.TARGET, "用户的东西.txt"), "keep")
    monkeypatch.delenv("FC_TEST_CHILD", raising=False)
    monkeypatch.delenv("FC_STATE_DIR", raising=False)
    _no_network(monkeypatch)
    monkeypatch.setattr(bde, "find_python", lambda *a: (_ for _ in ()).throw(AssertionError("不该走到找解释器")))
    monkeypatch.setattr(bde, "build", lambda *a: (_ for _ in ()).throw(AssertionError("不该开做")))
    assert bde.main([]) == 1
    assert "来历标记" in capsys.readouterr().out
    assert os.path.isfile(os.path.join(bde.TARGET, "用户的东西.txt")) and bde.leftovers() == []


def test_replace_refuses_when_the_old_one_cannot_be_moved_aside(home, monkeypatch):
    """旧的挪不开（正被占用）：一切未变，报的是 Fail 而不是裸 OSError。"""
    _ours(bde.TARGET)
    with open(os.path.join(bde.TARGET, "a.txt"), "w") as f:
        f.write("old")
    stage = os.path.join(str(home), "docenv.new-1")
    _write(os.path.join(stage, "a.txt"), "new")
    monkeypatch.setattr(bde.os, "rename", lambda *a: (_ for _ in ()).throw(OSError("in use")))
    with pytest.raises(bde.Fail, match="挪不开") as ei:
        bde.replace(stage, bde.TARGET)
    assert not getattr(ei.value, "keep_stage", False)
    with open(os.path.join(bde.TARGET, "a.txt")) as f:
        assert f.read() == "old"
    assert os.path.isdir(stage) and bde.leftovers(bde.TARGET) == [stage]


def test_replace_refuses_and_touches_nothing_when_old_is_not_ours(home):
    _write(os.path.join(bde.TARGET, "用户的东西.txt"), "keep")
    stage = os.path.join(str(home), "docenv.new-1")
    _write(os.path.join(stage, "a.txt"), "new")
    with pytest.raises(bde.Fail, match="来历标记"):
        bde.replace(stage, bde.TARGET)
    assert os.path.isfile(os.path.join(bde.TARGET, "用户的东西.txt"))
    assert os.path.isdir(stage)


# =====================================================================
# main()
# =====================================================================

def _patch_planning(monkeypatch):
    """让 find_python 与 npm_argv 不去找真东西。"""
    monkeypatch.setattr(bde, "find_python", lambda explicit=None: ("py.exe", (3, 14), ["跳过 x：没有 pip"]))
    monkeypatch.setattr(bde, "npm_argv", lambda prefix: ["npm", "install"])


def test_main_refuses_to_build_in_test_identity(home, monkeypatch, capsys):
    monkeypatch.setenv("FC_TEST_CHILD", "1")
    monkeypatch.delenv("FC_STATE_DIR", raising=False)
    called = []
    monkeypatch.setattr(bde, "find_python", lambda explicit=None: called.append(1))
    assert bde.main([]) == 1
    assert "测试身份" in capsys.readouterr().out
    assert not os.path.exists(bde.TARGET) and called == []
    monkeypatch.delenv("FC_TEST_CHILD")
    monkeypatch.setenv("FC_STATE_DIR", str(home))
    assert bde.main(["--force"]) == 1 and not os.path.exists(bde.TARGET)


def test_main_dry_run_writes_nothing(home, monkeypatch, capsys):
    _no_network(monkeypatch)
    _patch_planning(monkeypatch)
    before = _tree(str(home))
    assert bde.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert _tree(str(home)) == before
    for what in (bde.PY_EMBED["url"], bde.QPDF["url"], "--python-version 3.12",
                 "没有 lock", "跳过 x：没有 pip", str(bde.TARGET)):
        assert what in out, what


def test_main_skips_when_up_to_date(home, monkeypatch, capsys):
    """输入没变就跳过。这条用例去掉了测试身份，所以要把开做与联网都堵死
    （自审 G-10：原先没堵——「输入没变」一旦判断错，测试就真的去下载几十 MB）。"""
    monkeypatch.delenv("FC_TEST_CHILD", raising=False)
    monkeypatch.delenv("FC_STATE_DIR", raising=False)
    _patch_planning(monkeypatch)
    _no_network(monkeypatch)
    monkeypatch.setattr(bde, "build", lambda *a: (_ for _ in ()).throw(AssertionError("不该开做")))
    monkeypatch.setattr(bde, "download", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不该下载")))
    monkeypatch.setattr(bde, "find_python", lambda *a: (_ for _ in ()).throw(AssertionError("不该找解释器")))
    _ours(bde.TARGET, bde.current_inputs(bde._hash(bde.requirements_file()[0], "sha256")))
    seen = []
    monkeypatch.setattr(bde, "check", lambda target=bde.TARGET: seen.append(target) or True)
    before = _tree(str(home))
    assert bde.main([]) == 0
    assert seen and _tree(str(home)) == before and "输入没变" in capsys.readouterr().out


def test_main_rebuilds_when_inputs_are_unchanged_but_self_check_fails(home, monkeypatch, capsys):
    """输入没变、自检却不过（文件被安全软件隔离、磁盘坏了一块，或者入口目录里混进了
    旧版制作脚本留下的 python.exe）：重做一遍才是幂等。原先直接返回 1，要人加
    --force——而打包前那次调用不带参数，等于每回打包都停在「请重跑脚本」
    （2026-12-01 评审更正）。这条用例同样去掉了测试身份，开做之外的全部堵死。"""
    monkeypatch.delenv("FC_TEST_CHILD", raising=False)
    monkeypatch.delenv("FC_STATE_DIR", raising=False)
    _patch_planning(monkeypatch)
    _no_network(monkeypatch)
    monkeypatch.setattr(bde, "download", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不该下载")))
    _ours(bde.TARGET, bde.current_inputs(bde._hash(bde.requirements_file()[0], "sha256")))
    monkeypatch.setattr(bde, "check", lambda target=None: False)        # 自检不过
    built = []

    def fake_build(stage, py_exe, py_ver):
        built.append(stage)
        raise bde.Fail("重做时下载失败")                # 走到开做就够：后面不做了
    monkeypatch.setattr(bde, "build", fake_build)
    assert bde.main([]) == 1                           # 开做了（这里故意让它失败）
    out = capsys.readouterr().out
    assert built and "输入没变，但自检没过——重做一遍" in out and "没做成：重做时下载失败" in out
    # 没做成：原来的 docenv 没动，暂存目录清掉了
    assert os.path.isdir(bde.TARGET) and os.path.isfile(os.path.join(bde.TARGET, "a.txt"))
    assert not [p for p in os.listdir(str(home)) if p.startswith("docenv.new-")]


def test_main_checks_again_after_a_redo_and_says_so_when_it_still_fails(home, monkeypatch, capsys):
    """因为自检不过才重做的，做完要再验一次。仍然不过（多半是安全软件在隔离刚落位的
    文件）：独立退出码 3 + 一句往安全软件上查的提示——不然每回打包都先白跑十几分钟、
    最后还是出不了包，却没有一句提示往那边查（2026-12-01 对抗审）。开做与换位都是桩。"""
    monkeypatch.delenv("FC_TEST_CHILD", raising=False)
    monkeypatch.delenv("FC_STATE_DIR", raising=False)
    _patch_planning(monkeypatch)
    _no_network(monkeypatch)
    monkeypatch.setattr(bde, "download", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不该下载")))
    _ours(bde.TARGET, bde.current_inputs(bde._hash(bde.requirements_file()[0], "sha256")))
    monkeypatch.setattr(bde, "build", lambda *a: None)
    monkeypatch.setattr(bde, "replace", lambda *a: None)
    for checks, want, hint in (((False, True), 0, ""),                 # 重做后好了
                               ((False, False), 3, "安全软件")):       # 重做后仍不过
        monkeypatch.setattr(bde, "check", lambda target=None, it=iter(checks): next(it))
        assert bde.main([]) == want, checks
        out = capsys.readouterr().out
        assert "完成：" in out and "输入没变，但自检没过——重做一遍" in out
        assert ("安全软件" in out) == bool(hint), out
    # 不是因为自检不过才重做的（输入变了），做完不再多验一遍
    monkeypatch.setattr(bde, "check", lambda target=None: (_ for _ in ()).throw(AssertionError("不该再自检")))
    _ours(bde.TARGET, bde.current_inputs("0" * 64))                    # 记录里的输入与现在不同
    assert bde.main([]) == 0
    assert "docenv 已经过期（制作输入变了），重做" in capsys.readouterr().out


def test_inputs_cover_the_library_list(home):
    """清单里加减一个库，docenv 必须重做（自审 G-11：inputs 原先不含库清单）。"""
    req_sha = "x"
    assert bde.up_to_date({"inputs": bde.current_inputs(req_sha)}, req_sha)
    old = dict(bde.current_inputs(req_sha), py_libs=bde.current_inputs(req_sha)["py_libs"][:-1])
    assert not bde.up_to_date({"inputs": old}, req_sha)


def test_main_reports_failure_as_one_line(home, monkeypatch, capsys):
    monkeypatch.delenv("FC_TEST_CHILD", raising=False)
    monkeypatch.delenv("FC_STATE_DIR", raising=False)
    _patch_planning(monkeypatch)
    _ours(bde.TARGET, {"stamp": "0"})                    # 制作方式变了：要重做
    monkeypatch.setattr(bde, "build", lambda *a: (_ for _ in ()).throw(bde.Fail("pip 失败")))
    assert bde.main([]) == 1
    assert "没做成：pip 失败" in capsys.readouterr().out
    assert os.path.isdir(bde.TARGET)                     # 原来的没动
    assert not [p for p in os.listdir(str(home)) if p.startswith("docenv.new-")]   # 暂存目录清掉了


# =====================================================================
# 7. 三项下载脚本
# =====================================================================

def test_spec_comes_from_the_installer():
    from src.res import res_install as ri
    for kind in ("pandoc", "poppler", "libreoffice"):
        mod, spec, entry = ft.spec_of(kind)
        assert mod is ri and spec is ri.ONLINE_DOC[kind] and entry == ri._DOC_TOOLS[kind][0]
    with pytest.raises(ft.Fail, match="不认识"):
        ft.spec_of("node")


def test_state_round_trip(home):
    assert ft.load_state() == {}
    ft.save_state({"pandoc": {"package": "a.zip"}})
    assert ft.load_state() == {"pandoc": {"package": "a.zip"}}
    _write(ft.STATE, "{bad")
    assert ft.load_state() == {}
    _write(ft.STATE, "[1, 2]")
    assert ft.load_state() == {}


def _mark_done(kind, package=None, spec_sha=None):
    from src.res import res_install as ri
    spec = ri.ONLINE_DOC[kind]
    _write(os.path.join(ft.ASSETS, kind, ri._DOC_TOOLS[kind][0]), "")
    st_ = ft.load_state()
    st_[kind] = {"package": package or spec["file"],
                 "spec_sha256": (spec.get("sha256") or "").lower() if spec_sha is None else spec_sha,
                 "sha256": "f" * 64, "files": 3, "entry": ri._DOC_TOOLS[kind][0]}
    ft.save_state(st_)


def test_done_one_needs_dir_entry_and_matching_record(home):
    assert ft.done_one("pandoc") is False
    _write(os.path.join(ft.ASSETS, "pandoc", "pandoc.exe"), "")       # 只有目录
    assert ft.done_one("pandoc") is False
    _mark_done("pandoc")
    assert ft.done_one("pandoc") is True
    _mark_done("pandoc", package="pandoc-3.99.zip")                   # 记录的是另一个包
    assert ft.done_one("pandoc") is False
    _mark_done("pandoc", spec_sha="0" * 64)                           # 官方换了校验值
    assert ft.done_one("pandoc") is False
    _mark_done("poppler")                                            # 官方没给校验值的那项
    assert ft.done_one("poppler") is True


def test_place_installs_validates_and_rolls_back(home, monkeypatch, tmp_path):
    work = os.path.join(str(tmp_path), "work", "top")
    _write(os.path.join(work, "pandoc.exe"), "")
    assert ft.place("pandoc", work) == os.path.join(ft.ASSETS, "pandoc")
    assert os.path.isfile(os.path.join(ft.ASSETS, "pandoc", "pandoc.exe"))
    assert not os.path.exists(work)
    # place 自己不写完成记录（do_one 写）；下面几次都要替换这个目录，先把记录补上
    _mark_done("pandoc")
    # 解出来缺入口：报错，旁边的暂存目录清掉，正式位置不动
    tree = os.path.join(str(tmp_path), "work2", "top")
    _write(os.path.join(tree, "readme.txt"), "")
    with pytest.raises(ft.Fail, match="pandoc.exe"):
        ft.place("pandoc", tree)
    assert os.path.isfile(os.path.join(ft.ASSETS, "pandoc", "pandoc.exe"))
    assert not [p for p in os.listdir(ft.ASSETS) if ".new-" in p or ".old-" in p]
    # 新的落不到位：旧的搬回去。只让「搬到正式位置」那一步失败——按次数数的话，
    # shutil.move 内部那次 rename 会抢在前面抛，根本走不到要测的那段
    tree = os.path.join(str(tmp_path), "work3", "top")
    _write(os.path.join(tree, "pandoc.exe"), "")
    real = os.rename
    dst = os.path.join(ft.ASSETS, "pandoc")

    def rename(a, b):
        if ".new-" in os.path.basename(a):            # 只让「新的就位」那一步失败
            raise OSError("locked")
        return real(a, b)
    monkeypatch.setattr(ft.os, "rename", rename)
    # 挪不动是 OSError，脚本把它翻成自己的 Fail：main 只对 Fail 给人话（自审 G-6）
    with pytest.raises(ft.Fail, match="locked"):
        ft.place("pandoc", tree)
    assert os.path.isfile(os.path.join(dst, "pandoc.exe"))            # 旧的搬回去了
    assert not [p for p in os.listdir(ft.ASSETS) if ".old-" in p or ".new-" in p]   # 不留备份与暂存


def test_place_refuses_a_directory_that_is_not_ours(home, tmp_path, monkeypatch):
    """offline_assets/<kind>/ 已存在、却没有这个脚本的完成记录：那是用户自己的目录，
    名字对得上也不换（自审 G-6：原先没有来历检查，与安装器那边不对称）。"""
    tree = os.path.join(str(tmp_path), "work", "top")
    _write(os.path.join(tree, "pandoc.exe"), "")
    mine = os.path.join(ft.ASSETS, "pandoc", "pandoc.exe")
    _write(mine, "user's own build")
    with pytest.raises(ft.Fail, match="不是这个脚本放的"):
        ft.place("pandoc", tree)
    with open(mine, "rb") as f:
        assert f.read() == b"user's own build"
    assert os.path.isdir(tree) and not [p for p in os.listdir(ft.ASSETS) if ".new-" in p]
    # 有了记录就是我们的，可以换
    _mark_done("pandoc")
    assert ft.place("pandoc", tree) == os.path.join(ft.ASSETS, "pandoc")


def test_place_turns_unexpected_errors_into_fail(home, tmp_path, monkeypatch):
    """解出来的目录挪不动（被占用之类）：也要是 Fail——main 只对 Fail 给人话。"""
    tree = os.path.join(str(tmp_path), "work", "top")
    _write(os.path.join(tree, "pandoc.exe"), "")
    monkeypatch.setattr(ft.shutil, "move", lambda *a, **k: (_ for _ in ()).throw(OSError("in use")))
    monkeypatch.setattr(ft, "_PLACE_WAIT", 0)      # 不等：这条测的是收场语义
    with pytest.raises(ft.Fail, match="in use"):
        ft.place("pandoc", tree)
    assert not [p for p in os.listdir(ft.ASSETS) if ".new-" in p or ".old-" in p]


def test_place_waits_out_a_scanner_before_giving_up(home, tmp_path, monkeypatch):
    """「旧的挪开」撞上安全软件扫描（刚下好校验过的树正被扫，WinError 5）：等它
    扫完再换，不把校验过的树当没就位的清掉（2026-12-03 全量测试在这一步撞过）。
    对照：预算为 0（= 原来的裸调）时同样的扫描必然失败、旧目录原样留着。"""
    from src.res import res_install as ri
    tree = os.path.join(str(tmp_path), "work", "top")
    _write(os.path.join(tree, "pandoc.exe"), "")
    dst_dir = os.path.join(ft.ASSETS, "pandoc")
    mine = os.path.join(dst_dir, "pandoc.exe")
    _write(mine, "old build")
    _mark_done("pandoc")                         # 现有的目录是这个脚本放的，可以换
    real_rename = os.rename
    state = {"blocked": 0, "always": False}

    def scanning_rename(src, dst):
        old_one = (os.path.basename(str(src)) == "pandoc"
                   and os.path.basename(str(dst)).startswith("pandoc.old-"))
        if old_one and (state["always"] or state["blocked"] < 2):
            state["blocked"] += 1
            raise PermissionError(13, "拒绝访问", str(src), 5)       # winerror=5
        return real_rename(src, dst)

    monkeypatch.setattr(os, "rename", scanning_rename)
    monkeypatch.setattr(ri, "_SLEEP", lambda s: None)
    assert ft.place("pandoc", tree) == dst_dir
    assert state["blocked"] == 2                 # 拦了两次，第三次放行
    with open(mine, "rb") as f:
        assert f.read() == b""                   # 换上了新的（新树里入口文件是空的）
    assert not [p for p in os.listdir(ft.ASSETS) if ".new-" in p or ".old-" in p]
    # ---- 对照：恒被占用 + 不等（裸调的行为）----
    _write(os.path.join(tree, "pandoc.exe"), "")
    _write(mine, "current build")                # 记下此刻原位上的内容
    state.update(blocked=0, always=True)
    monkeypatch.setattr(ft, "_PLACE_WAIT", 0)
    with pytest.raises(ft.Fail, match="拒绝访问"):
        ft.place("pandoc", tree)
    with open(mine, "rb") as f:
        assert f.read() == b"current build"      # 原位的没动
    assert not [p for p in os.listdir(ft.ASSETS) if ".new-" in p or ".old-" in p]


def test_fetch_archive_verifies_and_reuses(home, monkeypatch):
    """下载分支：太小或与官方校验值不符就报错；下好了算出实际指纹；已经下过且对得上
    就不再下载。下载先落 .part，校验过了才改成正式文件名（自审 G-5）。"""
    import hashlib
    from src.res import res_install as ri
    installs = []
    body = b"PK" + b"w" * 200

    def fake_download(url, part, should_cancel=None, say=None):
        installs.append(url)
        with open(part, "wb") as f:
            f.write(body)
    monkeypatch.setattr(ri, "_download_doc_package", fake_download)
    name = "pandoc-3.13-windows-x86_64.zip"
    path = os.path.join(ft.ASSETS, "install", name)
    monkeypatch.setitem(ri.ONLINE_DOC, "pandoc", dict(
        ri.ONLINE_DOC["pandoc"], min_size=100,
        sha256=hashlib.sha256(body).hexdigest()))
    assert ft.fetch_archive("pandoc") == (path, hashlib.sha256(body).hexdigest())
    # 从候选地址里的某一个下的（按镜像档位排，官方恒在列）
    assert len(installs) == 1 and installs[0] in ri.doc_online_urls("pandoc")
    inst = os.path.dirname(path)
    assert sorted(os.listdir(inst)) == sorted([name, name + ".ok"])   # 没有 .part 留着
    assert ft.fetch_archive("pandoc") == (path, hashlib.sha256(body).hexdigest())
    assert len(installs) == 1                                           # 缓存命中，不再下载
    monkeypatch.setitem(ri.ONLINE_DOC, "pandoc", dict(ri.ONLINE_DOC["pandoc"], min_size=100))
    ri.ONLINE_DOC["pandoc"]["sha256"] = "0" * 64                                 # 官方换了校验值
    with pytest.raises(ft.Fail, match="sha256 不对"):
        ft.fetch_archive("pandoc")
    assert len(installs) == 2                                     # 缓存对不上：重新下载，然后才报错
    assert os.listdir(inst) == []                                 # 对不上的文件、它的标记都不留
    monkeypatch.setitem(ri.ONLINE_DOC, "pandoc", dict(
        ri.ONLINE_DOC["pandoc"], min_size=100 << 20, sha256=None))
    with pytest.raises(ft.Fail, match="太小"):
        ft.fetch_archive("pandoc")
    assert os.listdir(inst) == []                                 # 太小的 .part 也删了
    # dry-run：该下载时只说一声，不下载
    installs.clear()
    assert ft.fetch_archive("poppler", dry=True)[1] == "" and installs == []


def test_fetch_archive_redownloads_a_half_downloaded_file(home, monkeypatch, capsys):
    """没登记校验值的项：大小过了下限、却是中断留下的半截，也得重下。下载完整后
    写下完成标记，下一次才复用；并把回填要用的那一行打出来（用户裁定 D-10）。"""
    from src.res import res_install as ri
    calls = []
    good = b"PK" + b"g" * 300

    def fake_download(url, part, should_cancel=None, say=None):
        calls.append(url)
        with open(part, "wb") as f:
            f.write(good)
    # poppler 现在登记了校验值；这条用例测的是「没登记」时的完成标记，显式拿掉
    monkeypatch.setitem(ri.ONLINE_DOC, "poppler",
                        dict(ri.ONLINE_DOC["poppler"], min_size=100, sha256=None))
    monkeypatch.setattr(ri, "_download_doc_package", fake_download)
    name = ri.ONLINE_DOC["poppler"]["file"]
    path = os.path.join(ft.ASSETS, "install", name)
    os.makedirs(os.path.dirname(path))
    with open(path, "wb") as f:                                  # 旧版本中断时留下的半截
        f.write(b"PK" + b"x" * 200)
    assert ft.fetch_archive("poppler") == (path, _hash(good))
    assert calls == [ri.ONLINE_DOC["poppler"]["url"]]
    assert sorted(os.listdir(os.path.dirname(path))) == sorted([name, name + ".ok"])
    out = capsys.readouterr().out
    assert "没有比对来源" in out and '"sha256": "%s",' % _hash(good) in out
    assert ft.fetch_archive("poppler")[1] == _hash(good) and len(calls) == 1    # 完整的：复用
    # 完成标记被改过、与文件对不上：文件来历又说不清了，重下
    _write(path + ".ok", "0" * 64)
    assert ft.fetch_archive("poppler")[1] == _hash(good) and len(calls) == 2


def _hash(b):
    import hashlib
    return hashlib.sha256(b).hexdigest()


def test_fetch_download_failure_is_a_fail_and_leaves_nothing(home, monkeypatch):
    """网络层的异常、下载器的 InstallError 都翻成脚本自己的 Fail（自审 G-6）。"""
    from src.res import res_install as ri
    monkeypatch.setattr(ri, "_download_doc_package",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("timed out")))
    with pytest.raises(ft.Fail, match="下载失败"):
        ft.fetch_archive("pandoc")
    assert not os.path.exists(os.path.join(ft.ASSETS, "install", "pandoc-3.13-windows-x86_64.zip"))
    monkeypatch.setattr(ri, "_download_doc_package",
                        lambda *a, **k: (_ for _ in ()).throw(ri.InstallError("下载不完整（1 / 2 字节）")))
    with pytest.raises(ft.Fail, match="下载不完整"):
        ft.fetch_archive("pandoc")


def test_print_hashes_reads_the_record_and_says_what_to_backfill(home, monkeypatch, capsys):
    """--print-hashes：登记了的照抄，没登记的给完成记录里实际算出的那个（D-10）。
    只读：不联网、不写盘。"""
    from src.res import res_install as ri
    _no_network(monkeypatch)
    before = _tree(str(home))
    assert ft.main(["--print-hashes"]) == 0
    out = capsys.readouterr().out
    for k in ("pandoc", "poppler", "libreoffice"):           # 三项现在都登记了（各有官方来源）
        assert ri.ONLINE_DOC[k]["sha256"] in out, k
    assert out.count("已登记") == 3 and "还没登记" not in out
    # 没登记的那种情形：把 poppler 的校验值临时拿掉
    monkeypatch.setitem(ri.ONLINE_DOC, "poppler", dict(ri.ONLINE_DOC["poppler"], sha256=None))
    assert ft.main(["--print-hashes", "poppler"]) == 0
    assert "还没登记，也还没下载过" in capsys.readouterr().out
    assert _tree(str(home)) == before                        # 只读：没写任何东西
    ft.save_state({"poppler": {"package": ri.ONLINE_DOC["poppler"]["file"], "sha256": "ab" * 32}})
    try:
        assert ft.main(["--print-hashes", "poppler"]) == 0
        out = capsys.readouterr().out
        assert '"sha256": "%s",' % ("ab" * 32) in out and 'ONLINE_DOC["poppler"]' in out
        assert ft.main(["--print-hashes", "nosuch"]) == 1 and "不认识" in capsys.readouterr().out
    finally:
        os.remove(ft.STATE)                                   # 记录是这条用例自己建的
    assert _tree(str(home)) == before


def test_do_one_records_the_real_fingerprint_and_skips_next_time(home, monkeypatch, tmp_path):
    from src.res import res_install as ri
    fetched = []

    def fake_archive(kind, dry=False):
        fetched.append(kind)
        return os.path.join(str(tmp_path), kind + ".zip"), "a" * 64
    monkeypatch.setattr(ft, "fetch_archive", fake_archive)
    monkeypatch.setattr(ri, "unpack_doc_tool",
                        lambda kind, archive, work, say: (_write(os.path.join(work, "x", "library", "bin",
                                                                              "pdftoppm.exe"), "")
                                                           or os.path.join(work, "x")))
    assert ft.do_one("poppler") is True
    assert fetched == ["poppler"]
    rec = ft.load_state()["poppler"]
    assert rec["package"] == ri.ONLINE_DOC["poppler"]["file"]
    assert rec["version"] == ri.ONLINE_DOC["poppler"]["version"]     # 打包时跟着进包（设计 6.9.2）
    # 这份包实际的指纹，与官方登记的那个分开记
    assert rec["sha256"] == "a" * 64
    assert rec["spec_sha256"] == ri.ONLINE_DOC["poppler"]["sha256"]
    assert rec["files"] == 1 and rec["entry"] == "library\\bin\\pdftoppm.exe"
    assert os.path.isfile(os.path.join(ft.ASSETS, "poppler", "library", "bin", "pdftoppm.exe"))
    assert not [p for p in os.listdir(ft.ASSETS) if p.startswith("fetch_")]      # 解包的临时目录清掉了
    assert ft.do_one("poppler") is True and fetched == ["poppler"]               # 已解好：不再下载
    assert ft.do_one("poppler", force=True) is True and fetched == ["poppler", "poppler"]
    assert ft.do_one("libreoffice", dry=True) is True and fetched == ["poppler", "poppler", "libreoffice"]
    assert not os.path.exists(os.path.join(ft.ASSETS, "libreoffice"))            # dry-run 只说要做，没做


def test_do_one_fails_when_the_archive_has_no_entry(home, monkeypatch, tmp_path):
    from src.res import res_install as ri
    monkeypatch.setattr(ft, "fetch_archive", lambda kind, dry=False: ("x.zip", "a" * 64))
    monkeypatch.setattr(ri, "unpack_doc_tool", lambda *a, **k: "")
    with pytest.raises(ft.Fail, match="找不到入口"):
        ft.do_one("pandoc")
    assert not os.path.exists(os.path.join(ft.ASSETS, "pandoc"))
    assert not [p for p in os.listdir(ft.ASSETS) if p.startswith("fetch_")]


def test_check(home, capsys):
    assert ft.check(["pandoc", "poppler"]) is False
    out = capsys.readouterr().out
    assert "pandoc     没有解好的目录" in out and "poppler    没有解好的目录" in out
    _write(os.path.join(ft.ASSETS, "pandoc", "pandoc.exe"), "")
    assert ft.check(["pandoc"]) is False and "没有记录" in capsys.readouterr().out
    _mark_done("pandoc")
    assert ft.check(["pandoc"]) is True and "就绪" in capsys.readouterr().out
    # 安装包还在、但指纹与记录的不一样：提示上游可能换了文件
    _mark_done("pandoc")
    os.makedirs(os.path.join(ft.ASSETS, "install"), exist_ok=True)
    _write(os.path.join(ft.ASSETS, "install", "pandoc-3.13-windows-x86_64.zip"), "changed")
    assert ft.check(["pandoc"]) is True
    assert "不等于" in capsys.readouterr().out


def test_fetch_main_dry_run_and_refusal(home, monkeypatch, capsys):
    _no_network(monkeypatch)
    before = _tree(str(home))
    assert ft.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert _tree(str(home)) == before
    assert "msiexec /a" in out and "offline_assets/pandoc/" in out and "还没下" in out
    assert ft.main(["--dry-run", "nosuch"]) == 1 and "不认识" in capsys.readouterr().out
    monkeypatch.setenv("FC_TEST_CHILD", "1")
    monkeypatch.setattr(ft, "do_one", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不许跑到这")))
    assert ft.main([]) == 1
    assert "测试身份" in capsys.readouterr().out and _tree(str(home)) == before
    assert ft.main(["--check", "pandoc"]) == 1                 # --check 是只读的，测试身份下也能跑
