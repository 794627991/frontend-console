# -*- coding: utf-8 -*-
"""文档工具的探测、安装器与就绪状态（设计 6.9、6.10；用户决策 D07、D09、D10）。

覆盖：
  1. res_boot 里五个新探测函数在「有」和「没有」两种情况下的结果，detail 里写了
     缺了影响什么；探测全部打桩（AC-4.6）
  2. probe_all 把 group 与 effect 带进了返回；按条目的 ttl 走缓存
  3. AI 工具 doc_tools_status 的输出格式，以及它用 GET（那个路由只挂了 GET）
  4. 三项（Pandoc / Poppler / LibreOffice）的离线安装器：落位、跳过、重装、
     不留半截、失败时旧版本不动
  5. 三项的在线安装：下载失败、文件太小、校验值不符、中途取消——都不碰正式位置

不联网：下载与外部进程全部打桩。
"""
import datetime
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
import src.app_state as _app_state  # noqa: E402,F401  触发测试自隔离
from src import build  # noqa: E402
from src import doc_tools as dt  # noqa: E402
from src import res_boot  # noqa: E402
from src import res_install as ri  # noqa: E402

DOC_KINDS = ("docenv", "qpdf", "pandoc", "poppler", "libreoffice")
THREE = ("pandoc", "poppler", "libreoffice")
# kind -> 入口相对 runtime_root/<kind>/ 的路径，以及它在压缩包里的位置
LAYOUT = {
    "pandoc": ("pandoc.exe", "pandoc-3.13/pandoc.exe"),
    "poppler": (os.path.join("library", "bin", "pdftoppm.exe"), "poppler-26.09.0/Library/bin/pdftoppm.exe"),
    "libreoffice": (os.path.join("program", "soffice.exe"), "LibreOffice/program/soffice.exe"),
}


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    """闸门在 conftest.py：它自己先自检比对函数，再让被测环境报告临时目录。"""
    yield


@pytest.fixture
def env(tmp_path, monkeypatch):
    """一棵假的运行时目录树。路径全部由 doc_tools.tool_paths() 统一给出。"""
    app = tmp_path / "app"            # app_dir()/offline_runtime 在这下面
    base = tmp_path / "base"          # BASE_DIR：docenv 在这下面
    rt = app / "offline_runtime"
    monkeypatch.setattr(res_boot, "app_dir", lambda: str(app))
    monkeypatch.setattr(dt, "_st", types.SimpleNamespace(BASE_DIR=str(base), HOME_DIR=str(base)))
    return types.SimpleNamespace(tmp=tmp_path, app=app, base=base, rt=rt, paths=dt.tool_paths())


def _touch(p, text=""):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _read(p):
    with open(p, "rb") as f:
        return f.read()


class _Run:
    """subprocess.run 的返回值替身。"""

    def __init__(self, code=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = code, out, err


def _fake_run(calls, result):
    def run(argv, **kw):
        calls.append((list(argv), kw))
        return result(argv) if callable(result) else result
    return run


def _only_probe(kind, result):
    """把探测换成桩，其余种类的探测不动。"""
    return {kind: (lambda: result)}


# =====================================================================
# 一、五个探测函数（AC-4.6）
# =====================================================================

def test_doc_kinds_are_in_manifest_with_group_and_effect():
    by = {m["kind"]: m for m in res_boot.MANIFEST}
    assert len(by) == len(res_boot.MANIFEST)              # 没有重复登记
    for k in DOC_KINDS:
        assert by[k]["group"] == "doc", k
        assert by[k]["effect"] and by[k]["fix"], k
        assert by[k]["hard"] is False, k                  # 都是可选项
    assert set(res_boot._PROBES) >= set(DOC_KINDS)
    # group 与 effect 要么都有，要么都没有
    for m in res_boot.MANIFEST:
        assert ("effect" in m) == ("group" in m), m["kind"]
    assert by["libreoffice"]["ttl"] == 600                # 冷启动十几秒，缓存 10 分钟


# ---- docenv ----

def test_docenv_missing_when_no_entry(env, monkeypatch):
    calls = []
    monkeypatch.setattr(res_boot.subprocess, "run", _fake_run(calls, _Run()))
    assert res_boot.probe_docenv() == ("missing", "", "缺 fc-python.exe（文档运行时没做好）")
    assert calls == []                                   # 入口都不在，不起子进程


def test_docenv_probe_script_reports_missing_modules():
    """探针脚本本身用当前解释器真跑一遍：只导入标准库里一定有和一定没有的模块。
    缺的每一项带异常类名与消息（D-16）：缺库、DLL 加载失败、被安全软件拦掉，
    在设置页上得分得开。"""
    code = res_boot._DOCENV_PROBE % (["json", "no_such_module_xyz_fc"],)
    r = subprocess.run([sys.executable, "-B", "-E", "-c", code], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["bad"] == [["no_such_module_xyz_fc", "ModuleNotFoundError",
                           "No module named 'no_such_module_xyz_fc'"]]
    assert out["py"].count(".") == 2
    # 异常消息里的换行不许带出来（detail 是一行）：导入成功的那个模块后面直接抛一个
    code2 = (res_boot._DOCENV_PROBE % (["json"],)).replace(
        "importlib.import_module(m)", "importlib.import_module(m)\n        raise ImportError('a\\nb')")
    r = subprocess.run([sys.executable, "-B", "-E", "-c", code2], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    assert json.loads(r.stdout.strip().splitlines()[-1])["bad"] == [["json", "ImportError", "a b"]]


def test_docenv_detail_says_why_each_library_failed(env, monkeypatch):
    """「没装」和「装了但导不进来」在 detail 里是两种说法（D-16）。"""
    os.makedirs(os.path.dirname(env.paths["fc_python"]))
    _touch(env.paths["fc_python"])
    _docenv_with_node_libs(env)
    bad = [["numpy", "ModuleNotFoundError", "No module named 'numpy'"],
           ["matplotlib", "ImportError", "DLL load failed while importing _c_internal_utils"],
           "fitz",                                     # 旧探针的格式：只有模块名
           ["pikepdf", "OSError", ""]]                # 有异常类、没有消息
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run([], _Run(out=json.dumps({"py": "3.12.10", "bad": bad}))))
    st, _v, detail = res_boot.probe_docenv()
    assert st == "missing"
    assert detail == ("缺 Python 库：numpy（没装）、matplotlib（ImportError：DLL load failed while "
                      "importing _c_internal_utils）、fitz、pikepdf（OSError）")


def test_docenv_probe_imports_every_library_and_the_alias_skills_use():
    """探针导入的模块名与登记的 26 个库逐一对应，外加技能脚本用的旧别名。"""
    names = [imp for _n, imp in dt.PY_LIBS]
    assert len(names) == len(set(names)) == 26
    assert dt.probe_imports() == names + ["fitz"]         # 技能脚本写的全是 import fitz
    code = res_boot._DOCENV_PROBE % (dt.probe_imports(),)
    assert "importlib.import_module(m)" in code and "'fitz'" in code and "'pymupdf'" in code


def _docenv_with_node_libs(env):
    os.makedirs(env.paths["node_modules"])
    for n in dt.NODE_LIBS:
        _touch(os.path.join(env.paths["node_modules"], n, "package.json"))


def test_docenv_ok_when_all_imports_succeed(env, monkeypatch):
    os.makedirs(os.path.dirname(env.paths["fc_python"]))
    _touch(env.paths["fc_python"])
    _docenv_with_node_libs(env)
    calls = []

    def result(argv):
        assert argv[0] == env.paths["fc_python"] and argv[1] == "-E"   # 交给入口、忽略 PYTHON* 变量
        # 实际交给子进程的代码里：26 个库 + 技能脚本用的旧别名，都要导入
        assert "'fitz'" in argv[3] and "'pymupdf'" in argv[3] and "'pikepdf'" in argv[3]
        assert "importlib.import_module(m)" in argv[3]
        return _Run(out='{"py": "3.12.10", "bad": []}')
    monkeypatch.setattr(res_boot.subprocess, "run", _fake_run(calls, result))
    assert res_boot.probe_docenv() == ("ok", "3.12.10", "")
    assert calls[0][1]["env"].get("MPLBACKEND") == "Agg"  # 嵌入式 Python 没有 tkinter
    assert calls[0][1]["timeout"] == 40      # MCP 的 doc_tools_status 只等 45 秒，探测不能比它久


def test_docenv_missing_lists_what_is_absent(env, monkeypatch):
    os.makedirs(os.path.dirname(env.paths["fc_python"]))
    _touch(env.paths["fc_python"])
    _touch(os.path.join(env.paths["node_modules"], "docx", "package.json"))
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run([], _Run(out='{"py": "3.12.10", "bad": ["numpy", "pandas", "fitz"]}')))
    assert res_boot.probe_docenv() == (
        "missing", "3.12.10",
        "缺 Python 库：numpy、pandas、fitz；缺 Node 库：pptxgenjs、pdf-lib")


def test_docenv_missing_alias_only(env, monkeypatch):
    """pymupdf 在、旧别名 fitz 不在：也算缺——技能脚本全都 import fitz。"""
    os.makedirs(os.path.dirname(env.paths["fc_python"]))
    _touch(env.paths["fc_python"])
    _docenv_with_node_libs(env)
    monkeypatch.setattr(res_boot.subprocess, "run", _fake_run([], _Run(out='{"py": "3.12.10", "bad": ["fitz"]}')))
    st, _v, detail = res_boot.probe_docenv()
    assert st == "missing" and detail == "缺 Python 库：fitz"


@pytest.mark.parametrize("result, want_st, want_detail", [
    (_Run(code=1, err="Traceback\nFatal Python error"), "missing", "fc-python 异常退出：Fatal Python error"),
    (_Run(code=2), "missing", "fc-python 异常退出：退出码 2"),
    (_Run(out="not json at all"), "unknown", "fc-python 的探测输出无法解析"),
])
def test_docenv_abnormal_exit_or_output(env, monkeypatch, result, want_st, want_detail):
    os.makedirs(os.path.dirname(env.paths["fc_python"]))
    _touch(env.paths["fc_python"])
    monkeypatch.setattr(res_boot.subprocess, "run", _fake_run([], result))
    st, _v, detail = res_boot.probe_docenv()
    assert st == want_st and detail.startswith(want_detail)


def test_docenv_timeout_is_unknown_not_missing(env, monkeypatch):
    """起不来或超时 ≠ 缺失（a452 的口径）。"""
    os.makedirs(os.path.dirname(env.paths["fc_python"]))
    _touch(env.paths["fc_python"])

    def boom(*_a, **_k):
        raise subprocess.TimeoutExpired(cmd="fc-python", timeout=40)
    monkeypatch.setattr(res_boot.subprocess, "run", boom)
    st, _v, detail = res_boot.probe_docenv()
    assert st == "unknown" and "TimeoutExpired" in detail


# ---- qpdf / pandoc / poppler ----

@pytest.mark.parametrize("kind, flag", [("qpdf", "--version"), ("pandoc", "--version")])
def test_simple_probes_missing_then_ok(env, monkeypatch, kind, flag):
    probe, key = res_boot._PROBES[kind], kind
    calls = []
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run(calls, _Run(out="%s version 12.4.2\n" % kind)))
    st, got, detail = probe()
    assert st == "missing" and calls == [] and key + ".exe" in detail
    os.makedirs(os.path.dirname(env.paths[key]))
    _touch(env.paths[key])
    assert probe() == ("ok", "12.4.2", "")
    assert calls[-1][0] == [env.paths[key], flag]
    assert calls[-1][1]["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)   # 不弹黑窗


def test_version_probe_reads_stderr_only_when_asked():
    """pdftoppm -v 的输出在标准错误里：默认不读，显式要求才读。"""
    py = [sys.executable, "-B", "-c", "import sys; print('pdftoppm version 26.9.0', file=sys.stderr)"]
    assert res_boot._run_ver(py) == ""
    assert res_boot._run_ver(py, use_stderr=True) == "26.9.0"
    assert res_boot._cli_ver(py, "pdftoppm", use_stderr=True, rc0=False) == ("ok", "26.9.0", "")


def test_poppler_probe_uses_stderr_and_tolerates_its_exit_code(env, monkeypatch):
    """pdftoppm -v 把版本打在标准错误里，并且正常就返回 99：两项都要照顾到。"""
    os.makedirs(os.path.dirname(env.paths["poppler"]))
    _touch(env.paths["poppler"])
    calls = []
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run(calls, _Run(code=99, err="pdftoppm version 26.9.0\n")))
    assert res_boot.probe_poppler() == ("ok", "26.9.0", "")
    assert calls[0][0] == [env.paths["poppler"], "-v"]


@pytest.mark.parametrize("kind", ["pandoc", "poppler", "qpdf"])
def test_binary_present_but_broken_is_missing(env, monkeypatch, kind):
    """可执行文件在、跑通了却一个字都不输出：是坏了（missing），不是「探测超时」。

    2026-11-30 自审 D-4：缺 DLL（退出码 0xC0000135）、被安全软件抽走一个文件的安装
    都是这个样子。原来归成 unknown——设置页显示「? 探测超时」，不进红条，装完的
    验证还报成功。"""
    os.makedirs(os.path.dirname(env.paths[kind]))
    _touch(env.paths[kind])
    monkeypatch.setattr(res_boot.subprocess, "run", _fake_run([], _Run(code=0xC0000135)))
    st, _v, detail = res_boot._PROBES[kind]()
    assert st == "missing" and "没有输出" in detail and "缺运行库 DLL" in detail


@pytest.mark.parametrize("kind", ["pandoc", "qpdf"])
def test_nonzero_exit_with_no_version_is_missing(env, monkeypatch, kind):
    os.makedirs(os.path.dirname(env.paths[kind]))
    _touch(env.paths[kind])
    monkeypatch.setattr(res_boot.subprocess, "run", _fake_run([], _Run(code=1, err="error while loading")))
    st, _v, detail = res_boot._PROBES[kind]()
    assert st == "missing" and "退出码 1" in detail


@pytest.mark.parametrize("kind", ["pandoc", "poppler", "qpdf"])
def test_binary_present_but_probe_timed_out_is_unknown(env, monkeypatch, kind):
    """起不来、超时才是「没跑出结论」：不报成缺失，不触发红条。"""
    os.makedirs(os.path.dirname(env.paths[kind]))
    _touch(env.paths[kind])

    def boom(*_a, **_k):
        raise subprocess.TimeoutExpired(cmd=kind, timeout=8)
    monkeypatch.setattr(res_boot.subprocess, "run", boom)
    st, _v, detail = res_boot._PROBES[kind]()
    assert st == "unknown" and "超时" in detail
    r = res_boot.probe_all(use_cache=False, kinds=[kind])
    assert r["soft_missing"] == [] and r["items"][0]["state"] == "unknown"


# ---- libreoffice ----

def _lo(env, with_com=False):
    prog = os.path.dirname(env.paths["libreoffice"])
    os.makedirs(prog)
    _touch(env.paths["libreoffice"])
    if with_com:
        _touch(os.path.join(prog, "soffice.com"))


def test_libreoffice_missing(env, monkeypatch):
    calls = []
    monkeypatch.setattr(res_boot.subprocess, "run", _fake_run(calls, _Run()))
    st, _v, detail = res_boot.probe_libreoffice()
    assert st == "missing" and "soffice.exe 不在" in detail and calls == []


def test_libreoffice_prefers_console_entry(env, monkeypatch):
    """Windows 上 soffice.exe 是图形程序，--version 的输出经管道不一定拿得到；
    有控制台入口 soffice.com 就用它。探测带私有的配置目录：一次「看看装没装」
    不该去动用户自己的 LibreOffice 配置，探完临时目录要清掉。"""
    import tempfile
    import urllib.parse
    _lo(env, with_com=True)
    calls = []
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run(calls, _Run(out="LibreOffice 26.8.3.2 d5c1\n")))
    assert res_boot.probe_libreoffice() == ("ok", "26.8.3", "")   # 版本号最多取三段
    argv, kw = calls[0]
    assert argv[0] == os.path.join(os.path.dirname(env.paths["libreoffice"]), "soffice.com")
    assert argv[-1] == "--version" and kw["timeout"] == 30          # 冷启动可能十几秒
    prof = argv[1][len("-env:UserInstallation="):]
    assert prof.startswith("file:///") and "%3A" not in prof        # 盘符里的冒号不编码
    local = urllib.parse.unquote(prof[len("file:///"):].replace("/", os.sep))
    # 临时目录是 conftest 钉在工程内的那一个：被测代码报的配置目录就在它下面，探完已清
    assert os.path.normcase(os.path.realpath(os.path.dirname(local))) == \
        os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    assert not os.path.exists(local)                                  # 探完就清


def test_libreoffice_silent_success_counts_as_installed(env, monkeypatch):
    """进程正常退出但没有输出也算就绪：装完要靠这条确认，不能把好安装判成失败。"""
    _lo(env)
    monkeypatch.setattr(res_boot.subprocess, "run", _fake_run([], _Run()))
    assert res_boot.probe_libreoffice() == ("ok", "", "已安装（版本号没取到）")


def test_libreoffice_nonzero_exit_is_unknown(env, monkeypatch):
    _lo(env)
    monkeypatch.setattr(res_boot.subprocess, "run", _fake_run([], _Run(code=1, err="no display")))
    assert res_boot.probe_libreoffice() == ("unknown", "", "soffice --version 退出码 1")


# =====================================================================
# 二、probe_all：分组、影响、缓存
# =====================================================================

def _run_ok(out="x version 1.0\n"):
    return _fake_run([], _Run(out=out))


def test_probe_all_carries_group_and_effect(env, monkeypatch):
    monkeypatch.setattr(res_boot.subprocess, "run", _run_ok())
    os.makedirs(os.path.dirname(env.paths["qpdf"]))
    _touch(env.paths["qpdf"])
    r = res_boot.probe_all(use_cache=False, kinds=DOC_KINDS)
    by = {it["kind"]: it for it in r["items"]}
    assert set(by) == set(DOC_KINDS)
    for k in DOC_KINDS:
        assert by[k]["group"] == "doc" and by[k]["effect"], k
        assert not by[k]["hard"] and k not in r["hard_missing"]
    # 就绪时不带「缺了影响什么」
    assert by["qpdf"]["state"] == "ok" and by["qpdf"]["detail"] == ""
    # 缺失时并进 detail：两个前端列表显示的都是 detail || fix
    assert by["pandoc"]["state"] == "missing"
    effect = "Word 内容提取的 Pandoc 路线不可用；面板的 read_document 不受影响"
    assert by["pandoc"]["detail"] == "pandoc.exe 不在；" + effect
    assert set(r["soft_missing"]) == set(DOC_KINDS) - {"qpdf"}
    assert r["ok"] is True                                # 都是可选项，不影响顶层 ok
    # 每一项都说清能从哪条通道装（D-1 / D-11）：docenv 与 qpdf 只随安装包自带
    for k in THREE:
        assert (by[k]["offline"], by[k]["online"]) == (True, True), k
    for k in ("docenv", "qpdf"):
        assert (by[k]["offline"], by[k]["online"]) == (False, False), k


def test_install_channels_cover_every_manifest_entry():
    """清单里每一项都有明确的通道结论；设置页据此决定一项能不能勾。"""
    kinds = [m["kind"] for m in res_boot.MANIFEST] + list(ri.ORDER)
    for k in set(kinds):
        off, on = res_boot.install_channels(k)
        assert isinstance(off, bool) and isinstance(on, bool)
    assert res_boot.install_channels("onlyoffice") == (True, False)     # 只能离线包
    assert res_boot.install_channels("claude") == (True, True)          # 在线走 npm
    assert res_boot.install_channels("nosuch") == (False, False)


def test_probe_all_keeps_what_is_missing_then_appends_effect(env, monkeypatch):
    os.makedirs(os.path.dirname(env.paths["fc_python"]))
    _touch(env.paths["fc_python"])
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run([], _Run(out='{"py": "3.12.10", "bad": ["numpy"]}')))
    by = {it["kind"]: it for it in res_boot.probe_all(use_cache=False, kinds=["docenv"])["items"]}
    assert by["docenv"]["detail"] == (
        "缺 Python 库：numpy；缺 Node 库：docx、pptxgenjs、pdf-lib；所有文档技能都不可用")


def test_unknown_is_not_missing_for_doc_tools(env, monkeypatch):
    os.makedirs(os.path.dirname(env.paths["pandoc"]))
    _touch(env.paths["pandoc"])
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run([], _Run(out="pandoc 3.13\n", code=1)))
    r = res_boot.probe_all(use_cache=False, kinds=["pandoc"])
    it = r["items"][0]
    assert it["state"] == "missing" and "不可用" in it["detail"]
    assert r["soft_missing"] == ["pandoc"]                  # 坏了就是缺，要触发红条

    def boom(*_a, **_k):
        raise subprocess.TimeoutExpired(cmd="pandoc", timeout=8)
    monkeypatch.setattr(res_boot.subprocess, "run", boom)
    r = res_boot.probe_all(use_cache=False, kinds=["pandoc"])
    it = r["items"][0]
    assert it["state"] == "unknown" and "不可用" not in it["detail"]
    assert r["soft_missing"] == []                          # 没跑出结论不触发红条


def test_probe_all_uses_per_entry_ttl(env, monkeypatch):
    """LibreOffice 给了 10 分钟缓存，别的还是 60 秒：到期之前不重新拉起 soffice。"""
    _lo(env)
    calls = []
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run(calls, _Run(out="LibreOffice 26.8.3\n")))
    res_boot.probe_all(use_cache=True, kinds=["libreoffice"])
    assert len(calls) == 1

    def age_cache(seconds, kind="libreoffice"):
        st = json.load(io.open(res_boot._state_file(), encoding="utf-8"))
        ts = (datetime.datetime.now() - datetime.timedelta(seconds=seconds)).isoformat(timespec="seconds")
        st["last_probe"][kind]["ts"] = ts
        res_boot._write_state(st)
        return ts
    ts = age_cache(300)                                # 5 分钟前
    assert res_boot.time_ok(ts) is False                          # 60 秒口径下过期
    assert res_boot.time_ok(ts, 600) is True                       # 10 分钟口径下没过期
    r = res_boot.probe_all(use_cache=True, kinds=["libreoffice"])
    assert len(calls) == 1 and r["items"][0]["ver"] == "26.8.3"
    age_cache(660)                                     # 11 分钟前：重新探测
    res_boot.probe_all(use_cache=True, kinds=["libreoffice"])
    assert len(calls) == 2
    # 没给 ttl 的条目还是 60 秒：5 分钟前的缓存已经过期，要重新探测
    seen = []
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run(seen, _Run(out="pandoc 3.13\n")))
    _touch(str(env.paths["pandoc"]))
    res_boot.probe_all(use_cache=True, kinds=["pandoc"])
    res_boot.probe_all(use_cache=True, kinds=["pandoc"])
    assert len(seen) == 1                               # 第一次重探，第二次命中 60 秒内的缓存
    ts = age_cache(300, "pandoc")                  # pandoc 的缓存改到 5 分钟前
    res_boot.probe_all(use_cache=True, kinds=["pandoc"])
    assert len(seen) == 2 and len(calls) == 2           # pandoc 重探了，libreoffice 没有（10 分钟内）


def test_unknown_result_is_not_cached_for_long(env, monkeypatch):
    """探测没出结论的条目只缓存 15 秒（自审 D-5）：LibreOffice 刚装完首扫超时一次，
    原先按清单的 10 分钟缓存——期间界面一直是「?」，等到期才会变。"""
    _lo(env)
    calls = []

    def slow(*_a, **_k):
        calls.append(1)
        raise subprocess.TimeoutExpired(cmd="soffice", timeout=30)
    monkeypatch.setattr(res_boot.subprocess, "run", slow)
    assert res_boot.probe_all(use_cache=True, kinds=["libreoffice"])["items"][0]["state"] == "unknown"
    st = json.load(io.open(res_boot._state_file(), encoding="utf-8"))
    assert st["last_probe"]["libreoffice"]["ttl"] == 15  # 只缓存 15 秒，不是 10 分钟
    ts = (datetime.datetime.now() - datetime.timedelta(seconds=20)).isoformat(timespec="seconds")
    st["last_probe"]["libreoffice"]["ts"] = ts
    res_boot._write_state(st)
    assert res_boot.time_ok(ts, 600) is True           # 按原来的 10 分钟口径它还没过期
    res_boot.probe_all(use_cache=True, kinds=["libreoffice"])
    assert len(calls) == 2                               # 按 15 秒口径已经过期：重探
    # 探出 ok 之后按清单的 10 分钟缓存
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run([], _Run(out="LibreOffice 26.8.3\n")))
    assert res_boot.probe_all(use_cache=True, refresh=True, kinds=["libreoffice"])["items"][0]["state"] == "ok"
    st = json.load(io.open(res_boot._state_file(), encoding="utf-8"))
    assert st["last_probe"]["libreoffice"]["ttl"] == 600


def test_refresh_reprobes_and_updates_the_cache(env, monkeypatch):
    """refresh=True：跳过缓存重探，并把新结果写回缓存（设置页「重新检测」）。"""
    _lo(env)
    calls = []
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run(calls, _Run(out="LibreOffice 26.8.3\n")))
    assert res_boot.probe_all(use_cache=True, kinds=["libreoffice"])["items"][0]["state"] == "ok"
    res_boot.probe_all(use_cache=True, refresh=True, kinds=["libreoffice"])   # 缓存有效也重探
    assert len(calls) == 2
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run(calls, _Run(out="LibreOffice 26.8.4\n")))
    it = res_boot.probe_all(use_cache=True, refresh=True, kinds=["libreoffice"])["items"][0]
    assert it["ver"] == "26.8.4" and len(calls) == 3
    it = res_boot.probe_all(use_cache=True, kinds=["libreoffice"])["items"][0]
    assert it["ver"] == "26.8.4" and len(calls) == 3    # 新结果进了缓存


def test_status_route_fresh_parameter_reprobes(client_res, monkeypatch):
    """/api/resources/status?fresh=1 把 refresh 传给探测；不带参数照常走缓存。"""
    seen = []
    monkeypatch.setattr(res_boot, "probe_all",
                        lambda **kw: seen.append(kw) or {"ok": True, "items": [], "doc_skills": {}})
    client_res.get("/api/resources/status")
    client_res.get("/api/resources/status?fresh=1")
    client_res.get("/api/resources/status?fresh=true")
    assert [k.get("refresh") for k in seen] == [False, True, True]
    assert all(k["use_cache"] is True for k in seen)


def test_expired_probes_run_in_parallel(env, monkeypatch):
    """过期了的探测并行跑（自审 D-17）：一个慢探测不再把其它项的结果拖在后面。"""
    import threading
    import time as _t
    for k in ("pandoc", "poppler", "qpdf"):
        os.makedirs(os.path.dirname(env.paths[k]))
        _touch(env.paths[k])
    gate = threading.Barrier(3, timeout=10)             # 三个都到了才放行：串行的话必然超时

    def run(argv, **kw):
        gate.wait()
        return _Run(out="x version 1.0\n")
    monkeypatch.setattr(res_boot.subprocess, "run", run)
    t0 = _t.time()
    r = res_boot.probe_all(use_cache=False, kinds=["qpdf", "pandoc", "poppler"])
    assert _t.time() - t0 < 8 and all(it["state"] == "ok" for it in r["items"])
    assert [it["kind"] for it in r["items"]] == ["qpdf", "pandoc", "poppler"]   # 顺序仍按清单


def test_probe_function_raising_is_unknown_not_a_crash(env, monkeypatch):
    def boom():
        raise RuntimeError("probe blew up")
    monkeypatch.setitem(res_boot._PROBES, "pandoc", boom)
    r = res_boot.probe_all(use_cache=False, kinds=["pandoc"])
    assert r["items"][0]["state"] == "unknown" and "probe blew up" in r["items"][0]["detail"]


def test_probe_cache_file_stays_inside_sandbox(env):
    """探测缓存写的是 app_dir()/offline_runtime/.fcpk.json——被测代码自己报的位置。"""
    p = res_boot._state_file()
    assert p == os.path.join(str(env.app), "offline_runtime", ".fcpk.json")
    assert os.path.normcase(os.path.realpath(p)).startswith(
        os.path.normcase(os.path.realpath(str(env.tmp))) + os.sep)


# =====================================================================
# 三、AI 工具 doc_tools_status
# =====================================================================

_ITEMS = [
    {"kind": "docenv", "name": "文档运行时（Python、依赖库、文档生成库）", "ok": True,
     "state": "ok", "ver": "3.12.10", "detail": "", "fix": "随安装包自带",
     "group": "doc", "effect": "所有文档技能都不可用", "offline": False, "online": False},
    {"kind": "qpdf", "name": "qpdf", "ok": True, "state": "ok", "ver": "12.4.2",
     "detail": "", "fix": "随安装包自带", "group": "doc", "effect": "PDF 的拆分、合并、加密、修复不可用",
     "offline": False, "online": False},
    {"kind": "pandoc", "name": "Pandoc", "ok": False, "state": "missing", "ver": "",
     "detail": "Word 内容提取的 Pandoc 路线不可用；面板的 read_document 不受影响",
     "fix": "离线资源包，或在线安装", "group": "doc",
     "effect": "Word 内容提取的 Pandoc 路线不可用；面板的 read_document 不受影响",
     "offline": True, "online": True},
    {"kind": "libreoffice", "name": "LibreOffice", "ok": False, "state": "unknown", "ver": "",
     "detail": "", "fix": "离线资源包，或在线安装", "group": "doc", "effect": "x",
     "offline": True, "online": True},
    {"kind": "node", "name": "Node.js / npm", "ok": True, "state": "ok", "ver": "24.19.0",
     "detail": "", "fix": "x", "hard": False},
]


def test_status_how_to_fix_follows_the_install_channels(monkeypatch):
    """怎么补按这一项的安装通道说（自审 D-1、F-17）：随安装包自带的项设置页装不了，
    缺了是安装包不完整——别把 AI 引到设置页去点一个必然报「未知资源」的按钮。"""
    import src.mcp_server as m
    bundled = dict(_ITEMS[0], ok=False, state="missing")          # 文档运行时缺失
    pkg_only = {"kind": "onlyoffice", "name": "OnlyOffice", "ok": False, "state": "missing",
                "group": "doc", "fix": "离线资源包", "offline": True, "online": False}
    net_only = {"kind": "x", "name": "X", "ok": False, "state": "missing", "group": "doc",
                "fix": "在线安装", "offline": False, "online": True}
    monkeypatch.setattr(m, "_get", lambda *a, **kw: {"ok": True, "items": [bundled, pkg_only, net_only]})
    lines = m.tool_doc_tools_status("http://x", {}).split("\n")
    assert lines[0].endswith("请用户重新安装前端控制台（源码形态运行的话，由用户本人运行 "
                             "tools/build_docenv.py 制作）")
    assert "设置 → 外部依赖安装" not in lines[0] and "所有文档技能都不可用" in lines[0]
    assert lines[1].endswith("怎么补：离线资源包（设置 → 外部依赖安装，用离线资源包）")
    assert lines[2].endswith("怎么补：在线安装（设置 → 外部依赖安装，用在线安装）")


def test_status_lists_doc_items_one_per_line(monkeypatch):
    import src.mcp_server as m
    monkeypatch.setattr(m, "_get", lambda url, path, **kw: {"ok": True, "items": _ITEMS})
    lines = m.tool_doc_tools_status("http://x", {}).split("\n")
    assert lines[0] == "文档运行时（Python、依赖库、文档生成库）：已就绪（3.12.10）"
    assert lines[1] == "qpdf：已就绪（12.4.2）"
    assert lines[2] == ("Pandoc：缺失。缺了影响：Word 内容提取的 Pandoc 路线不可用；面板的 read_document 不受影响。"
                        "怎么补：离线资源包，或在线安装（设置 → 外部依赖安装）")
    assert lines[3] == "LibreOffice：探测没有结论（可能已装，稍后复查）"
    assert lines[4] == "" and lines[5].startswith("缺的工具请告诉用户到「设置 → 外部依赖安装」安装")
    assert lines[-1] == ("缺的工具请告诉用户到「设置 → 外部依赖安装」安装（离线包或"
                        "在线安装都行）。不要自行联网安装。")
    assert "Node.js" not in "\n".join(lines)          # 不属于文档工具的不列


def test_status_no_trailing_hint_when_everything_ready(monkeypatch):
    import src.mcp_server as m
    items = [it for it in _ITEMS if it.get("group") == "doc" and it["ok"]]
    monkeypatch.setattr(m, "_get", lambda *a, **kw: {"ok": True, "items": items})
    assert "\n\n" not in m.tool_doc_tools_status("http://x", {})


def test_status_uses_get_on_the_status_route(monkeypatch):
    """/api/resources/status 只挂了 GET：用 POST 是 405，AI 永远拿不到状态。"""
    import src.mcp_server as m
    seen = []
    monkeypatch.setattr(m, "_get", lambda *a, **kw: seen.append(("GET", a)) or {"ok": True, "items": []})
    monkeypatch.setattr(m, "_post", lambda *a, **kw: seen.append(("POST", a)) or {"ok": True, "items": []})
    m.tool_doc_tools_status("http://x", {})
    assert seen == [("GET", ("http://x", "/api/resources/status"))]


def test_status_reports_unsynced_skills(monkeypatch):
    import src.mcp_server as m
    monkeypatch.setattr(m, "_get", lambda *a, **kw: {"ok": True, "items": [], "doc_skills": {
        "local_modified": ["docx"], "conflicts": ["xlsx"], "disabled": ["pptx"]}})
    out = m.tool_doc_tools_status("http://x", {})
    assert "被本地修改、未更新的内置技能：docx" in out
    assert "与自己安装的同名技能冲突、未覆盖：xlsx" in out
    assert "已禁用的内置技能：pptx" in out
    assert "不要自行联网安装" not in out              # 没缺工具就不给安装指引


def test_status_when_nothing_registered_or_unreadable(monkeypatch):
    import src.mcp_server as m
    monkeypatch.setattr(m, "_get", lambda *a, **kw: {"ok": True, "items": [{"kind": "node"}]})
    assert "没有登记任何组件" in m.tool_doc_tools_status("http://x", {})

    def boom(*_a, **_k):
        raise OSError("refused")
    monkeypatch.setattr(m, "_get", boom)
    assert m.tool_doc_tools_status("http://x", {}).startswith("失败：无法读取资源状态")


@pytest.fixture
def client_res(monkeypatch, env):
    """只挂资源蓝图的最小应用，探测换成桩。"""
    from flask import Flask
    from src import res_api
    app = Flask(__name__)
    app.register_blueprint(res_api.res_bp)
    app.config["TESTING"] = True
    monkeypatch.setattr(res_boot, "probe_all", lambda **kw: {
        "ok": True, "items": [], "hard_missing": [], "soft_missing": []})
    return app.test_client()


def test_status_route_exposes_doc_skills_and_manifest_entries(client_res):
    j = client_res.get("/api/resources/status").get_json()
    assert {m["kind"] for m in j["manifest"]} >= set(DOC_KINDS)
    assert j["doc_skills"]["builtin"] == list(dt.BUILTIN_SKILLS)


def test_install_route_accepts_the_three_kinds_and_rejects_unknown(client_res):
    """只打会在后台线程起来**之前**返回的校验分支，不触发真实安装。"""
    r = client_res.post("/api/resources/install", json={"path": "", "kinds": ["pandoc"]})
    assert r.status_code == 400 and "请选择" in r.get_json()["err"]     # pandoc 是合法类别
    r = client_res.post("/api/resources/install", json={"path": "", "kinds": ["nosuch"]})
    assert r.status_code == 400 and "未知资源：nosuch" in r.get_json()["err"]


# =====================================================================
# 四、三项的登记与前端
# =====================================================================

def test_three_kinds_are_registered_consistently():
    order = ri.ORDER
    for k in THREE:
        assert k in order and k in ri._INSTALLERS and k in ri._INSTALL_LABEL, k
        assert ri._INSTALLERS[k] in ri._PROGRESSIVE            # 文件多，要报真实进度
        assert k in ri.ONLINE_URLS and k in ri.ONLINE_DOC
        assert k not in ri.ONLINE_UNSUPPORTED                  # 有官方直链，可以在线装
        assert ri.ONLINE_URLS[k] == ri.ONLINE_DOC[k]["url"]    # 两处同源
        assert k in {m["kind"] for m in res_boot.MANIFEST} and k in res_boot._PROBES
        # 安装器认的入口 = 探测与 PATH 注入认的入口：相对落位目录的完整路径逐一相等
        # （自审：原来只比文件名，目录那一段对不上也看不出来）
        assert os.path.normcase(os.path.relpath(dt.tool_paths()[k], ri.runtime_root())) \
            == os.path.normcase(os.path.join(k, ri._DOC_TOOLS[k][0])), k
    assert order.index("pydeps") < order.index("pandoc") < order.index("poppler") < order.index("libreoffice")


def test_online_specs_point_at_official_sources():
    for k, spec in ri.ONLINE_DOC.items():
        assert spec["url"].startswith("https://") and k in spec["url"].lower(), k
        assert spec["url"].endswith("/" + spec["file"]) and spec["min_size"] > 0
        assert spec["unpack"] in ("zip", "msi")
        assert spec["version"] and spec["version"] in spec["file"], k    # 与包名里的版本对得上
        if spec["sha256"]:                                    # 登记了校验值就得是 64 位十六进制
            assert len(spec["sha256"]) == 64 and int(spec["sha256"], 16) > 0


def _web(name):
    with io.open(os.path.join(ROOT, "web", "js", name), encoding="utf-8") as f:
        return f.read()


def test_red_bar_button_opens_settings_and_lists_doc_group_separately():
    """D10：红条的按钮引导到设置页的外部依赖安装；文档工具单独成句（D09）。"""
    src = _web("resources.js")
    assert "window.openSettingsPanel('resources')" in src
    assert ">去安装</button>" in src and ">安装资源包</button>" not in src
    assert "缺少文档工具：" in src and "m.group === 'doc'" in src
    line = [l for l in src.splitlines() if "var AUTO_KINDS" in l][0]
    for k in THREE:        # 自动在线安装的白名单不含这三项：LibreOffice 1.6GB 不能悄悄下载
        assert k not in line, k


def test_settings_and_dialog_group_doc_items_under_a_heading():
    s = _web("settings.js")
    assert "it.group === 'doc'" in s and "文档工具" in s
    assert "ds.local_modified" in s and "ds.conflicts" in s and "ds.disabled" in s
    assert "it.group === 'doc'" in _web("resources.js")


# =====================================================================
# 五、离线安装器
# =====================================================================

def _stage(tmp_path, kind, with_entry=True):
    """在 staging/<kind>/ 下摆一棵目录树。返回 (根, 入口路径)。"""
    root = tmp_path / "stage" / kind
    entry = root / LAYOUT[kind][0]
    if with_entry:
        _touch(str(entry))
    _touch(str(root / "data" / "x.bin"), "payload")
    return root, entry


def _stub_probe(monkeypatch, kind, result):
    monkeypatch.setitem(res_boot._PROBES, kind, lambda: result)


@pytest.mark.parametrize("kind", THREE)
def test_offline_installer_places_tree_and_writes_marker(tmp_path, env, monkeypatch, kind):
    said, prog = [], []
    _stub_probe(monkeypatch, kind, ("ok", "1.2.3", ""))
    root, _e = _stage(tmp_path, kind)
    f = ri._INSTALLERS[kind]
    assert f(str(tmp_path / "stage"), said.append, False, prog=lambda *a: prog.append(a)) is True
    dst = env.rt / kind
    entry, _z = LAYOUT[kind]
    assert os.path.isfile(str(dst / entry))                      # 入口在
    assert _read(str(dst / "data" / "x.bin")) == b"payload"      # 整棵树都在
    assert ri.doc_tool_installed(kind) is True                  # 标记也在
    assert ri._doc_tool_version(kind) == "1.2.3"                # 探到的版本记在标记里
    # 落位的进度走「不确定进度」：文件数写在文案里，不灌进字节口径（自审 D-15：
    # 原来是 prog(文件数, 文件数)，设置页显示成「2 / 2 MB」）
    assert prog and prog[-1] == (None, 0, "落位 %s（2 / 2 个文件）" % ri._DOC_TOOLS[kind][1])
    assert all(p[0] is None for p in prog)
    assert any("落位" in m for m in said) and any("1.2.3" in m for m in said)
    assert f(str(tmp_path / "stage"), said.append, False) is False   # 已装：跳过


def test_installer_skips_only_when_the_version_matches(tmp_path, env, monkeypatch):
    """设计 6.9.2：已装且**版本一致**才跳过。资源包里换了新版，不勾强制重装也要换
    过去（自审 D-9：原来只看「已装」，旧版本的机器永远停在旧版）。"""
    said = []
    _stub_probe(monkeypatch, "pandoc", ("ok", "3.13", ""))
    root, _e = _stage(tmp_path, "pandoc")
    f = ri._install_pandoc
    assert f(str(tmp_path / "stage"), said.append, False, pkg_ver="3.13") is True
    assert f(str(tmp_path / "stage"), said.append, False, pkg_ver="3.13") is False     # 同一版本：跳过
    _stub_probe(monkeypatch, "pandoc", ("ok", "3.14", ""))
    assert f(str(tmp_path / "stage"), said.append, False, pkg_ver="3.14") is True      # 新版：重装
    assert ri._doc_tool_version("pandoc") == "3.14"
    assert any("已装 3.13，这次的是 3.14" in m for m in said)
    # 任一边没有版本号：不知道是否一致，按原来的规矩跳过，不凭空字符串覆盖能用的安装
    assert f(str(tmp_path / "stage"), said.append, False) is False
    _touch(str(env.rt / ".pandoc_ok"), "ok")                   # 旧版安装器写的标记：只有 ok
    assert f(str(tmp_path / "stage"), said.append, False, pkg_ver="9.9") is False


@pytest.mark.parametrize("kind", ["pandoc", "libreoffice"])
def test_offline_installer_force_reinstalls(tmp_path, env, monkeypatch, kind):
    _stub_probe(monkeypatch, kind, ("ok", "9.9", ""))
    root, _e = _stage(tmp_path, kind)
    f = ri._INSTALLERS[kind]
    f(str(tmp_path / "stage"), lambda m: None, False)
    stale = env.rt / kind / "stale.txt"
    _touch(str(stale))
    assert f(str(tmp_path / "stage"), lambda m: None, True) is True    # force 重装
    assert not stale.exists()                                           # 旧目录整体换掉


@pytest.mark.parametrize("kind", ["pandoc", "poppler"])
def test_installer_fails_cleanly_when_package_is_bad(tmp_path, env, monkeypatch, kind):
    """包里缺目录或缺入口：报错，不留半截，之前能用的版本不动。"""
    _stub_probe(monkeypatch, kind, ("ok", "1.0", ""))
    f = ri._INSTALLERS[kind]
    with pytest.raises(ri.InstallError):
        f(str(tmp_path / "stage"), lambda m: None, False)             # staging 里什么都没有
    assert not (env.rt / kind).exists() and not ri.doc_tool_installed(kind)
    # 先装好一版
    root, entry = _stage(tmp_path, kind)
    f(str(tmp_path / "stage"), lambda m: None, False)
    os.remove(str(entry))                                            # 新包缺入口
    with pytest.raises(ri.InstallError):
        f(str(tmp_path / "stage"), lambda m: None, True)
    assert _read(str(env.rt / kind / "data" / "x.bin")) == b"payload"  # 旧版本的内容还在
    assert os.path.isfile(str(env.rt / kind / LAYOUT[kind][0]))
    assert ri.doc_tool_installed(kind) is True                        # 仍然算已装
    assert [n for n in os.listdir(str(env.rt)) if ".new-" in n or ".old-" in n] == []


def _fail_only(needle):
    """让 os.replace 只在路径含 needle 的那一步失败，其余照常。"""
    real = os.replace

    def repl(src, dst):
        if needle in str(src) or needle in str(dst):
            raise OSError("locked")
        return real(src, dst)
    return repl


def test_marker_survives_a_rolled_back_replace(tmp_path, env, monkeypatch):
    """换不上、旧的搬了回去：安装完好，「已装」的标记也必须在（自审 D-3：原来在
    替换之前就把标记删了，回滚成功后安装是好的，下一次却被当成没装）。"""
    _stub_probe(monkeypatch, "pandoc", ("ok", "1.0", ""))
    root, _e = _stage(tmp_path, "pandoc")
    ri._install_pandoc(str(tmp_path / "stage"), lambda m: None, False)
    _touch(str(env.rt / "pandoc" / "old.txt"), "the installed version")
    assert _read(str(env.rt / ".pandoc_ok")) == b"1.0"
    monkeypatch.setattr(ri.os, "replace", _fail_only(".new-"))   # 新内容那一步换不上
    with pytest.raises(OSError):
        ri._install_pandoc(str(tmp_path / "stage"), lambda m: None, True)
    assert ri.doc_tool_installed("pandoc") is True
    assert _read(str(env.rt / "pandoc" / "old.txt")) == b"the installed version"   # 原来的那份
    assert [n for n in os.listdir(str(env.rt)) if ".new-" in n or ".old-" in n] == []


def test_place_tool_keeps_backup_when_rollback_fails(tmp_path, env, monkeypatch):
    """换不上、连旧的都搬不回去：备份目录必须留着（里面是之前能用的版本）。

    这是唯一能区分「条件清备份」与「无条件清备份」的地方——无条件清的话，之前能用的
    版本会在这里被删掉。失败要说出来，指明怎么恢复（自审 D-3：原来是静默的）。"""
    real_replace, real_rename = os.replace, os.rename
    _stub_probe(monkeypatch, "pandoc", ("ok", "1.0", ""))
    root, _e = _stage(tmp_path, "pandoc")
    ri._install_pandoc(str(tmp_path / "stage"), lambda m: None, False)
    monkeypatch.setattr(ri.os, "replace", _fail_only(".new-"))
    monkeypatch.setattr(ri.os, "rename", lambda *a: (_ for _ in ()).throw(OSError("cannot move back")))
    said = []
    with pytest.raises(OSError):
        ri._install_pandoc(str(tmp_path / "stage"), said.append, True)
    kept = [n for n in os.listdir(str(env.rt)) if ".old-" in n]
    assert len(kept) == 1, os.listdir(str(env.rt))
    assert os.path.isfile(os.path.join(str(env.rt), kept[0], "pandoc.exe"))   # 旧版本还在备份里
    assert not (env.rt / "pandoc").exists()
    assert any("回滚失败" in m and kept[0] in m and "改名" in m for m in said)
    # 下一次装同一项：先把留在备份里的旧版本放回去（它是用户唯一还能用的），再换成新的
    monkeypatch.setattr(ri.os, "replace", real_replace)
    monkeypatch.setattr(ri.os, "rename", real_rename)
    said = []
    assert ri._install_pandoc(str(tmp_path / "stage"), said.append, True) is True
    assert ri.doc_tool_installed("pandoc") is True
    assert [n for n in os.listdir(str(env.rt)) if ".new-" in n or ".old-" in n] == []
    assert any("先把原来的 pandoc 放回" in m for m in said)


def test_leftovers_from_a_killed_install_are_swept(tmp_path, env, monkeypatch):
    """进程在落位途中被杀会留下 .new- / .old-（自审 D-14，LibreOffice 一份 1.6GB）：
    下一次装同一项时清掉。"""
    _stub_probe(monkeypatch, "pandoc", ("ok", "1.0", ""))
    _touch(str(env.rt / "pandoc.new-111-222" / "half.bin"), "half")
    _touch(str(env.rt / "poppler.new-111-222" / "half.bin"), "other kind: 不动")
    root, _e = _stage(tmp_path, "pandoc")
    assert ri._install_pandoc(str(tmp_path / "stage"), lambda m: None, False) is True
    assert not (env.rt / "pandoc.new-111-222").exists()
    assert (env.rt / "poppler.new-111-222").exists()          # 别的项的残骸不归这次管


def test_leftover_backup_with_empty_slot_is_restored_first(tmp_path, env, monkeypatch):
    """旧目录挪开了、新的没就位，进程就没了：正式位置空着，备份里是唯一还能用的
    版本——下一次安装先把它搬回去，而不是清掉。"""
    said = []
    old = env.rt / "pandoc.old-111-222"
    _touch(str(old / "pandoc.exe"), "the one that works")
    _touch(str(env.rt / ".pandoc_ok"), "1.0")
    assert ri.doc_tool_installed("pandoc") is False            # 入口不在：不算已装
    ri._sweep_doc_tool_leftovers("pandoc", said.append)
    assert _read(str(env.rt / "pandoc" / "pandoc.exe")) == b"the one that works"
    assert not old.exists() and any("先把原来的 pandoc 放回" in m for m in said)
    # 正式位置有东西之后，残留的备份才清得掉
    _touch(str(old / "pandoc.exe"), "a leftover from an earlier success")
    ri._sweep_doc_tool_leftovers("pandoc", said.append)
    assert not old.exists()
    assert _read(str(env.rt / "pandoc" / "pandoc.exe")) == b"the one that works"   # 正式位置的不动


def test_doc_tool_installed_needs_both_entry_and_marker(env):
    assert ri.doc_tool_installed("pandoc") is False
    assert ri.doc_tool_installed("nosuch") is False
    _touch(str(env.rt / "pandoc" / "pandoc.exe"))
    assert ri.doc_tool_installed("pandoc") is False            # 没有标记：说不清是哪一版
    _touch(str(env.rt / ".pandoc_ok"))
    assert ri.doc_tool_installed("pandoc") is True


def test_installed_tool_fails_probe_reported_as_error(tmp_path, env, monkeypatch):
    """装上 ≠ 能跑：探测不是 ok 就报失败，而不是报成功。"""
    _stub_probe(monkeypatch, "pandoc", ("missing", "", "起不来"))
    root, _e = _stage(tmp_path, "pandoc")
    with pytest.raises(ri.InstallError) as ei:
        ri._install_pandoc(str(tmp_path / "stage"), lambda m: None, False)
    assert "起不来" in str(ei.value)


def test_installed_tool_unknown_probe_is_not_failure(tmp_path, env, monkeypatch):
    """装上了只是 --version 暂时没出结论（杀毒首扫）：不判失败，与 claude 同口径。"""
    _stub_probe(monkeypatch, "pandoc", ("unknown", "", "slow"))
    root, _e = _stage(tmp_path, "pandoc")
    said = []
    assert ri._install_pandoc(str(tmp_path / "stage"), said.append, False) is True
    assert any("没出结论" in m for m in said)


def test_links_or_copies_do_not_depend_on_source(tmp_path):
    """同一卷上用硬链接落位：源目录删掉后目标还能读。"""
    src = tmp_path / "srcdir"
    _touch(str(src / "a" / "big.bin"), "x" * 100000)
    seen = []
    # 同一卷：走的是硬链接，不是复制——落位前后是同一个文件（同 inode）。
    # 跨卷时 os.link 失败才退回复制（自审：原来分不出走的是哪条）
    ri._link_or_copy_tree(str(src), str(tmp_path / "dst"), progress=lambda n, t: seen.append((n, t)))
    assert os.stat(str(src / "a" / "big.bin")).st_ino == \
        os.stat(str(tmp_path / "dst" / "a" / "big.bin")).st_ino, \
        "同一卷上应该用硬链接（1.6GB 的 LibreOffice 走复制会占双倍空间）"
    shutil.rmtree(str(src))
    assert _read(str(tmp_path / "dst" / "a" / "big.bin")) == b"x" * 100000
    assert seen == [(1, 1)]


# =====================================================================
# 六、在线安装
# =====================================================================

def _zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for rel, data in files.items():
            z.writestr(rel, data)
    return buf.getvalue()


@pytest.fixture
def online(tmp_path, env, monkeypatch):
    """把下载与三项探测换成桩。在线安装的落盘都在 tmp_path 下：
    下载目录在 app_dir()/.fc_download（env 夹具把 app_dir 指进了 tmp_path）。"""
    import pathlib
    dl = tmp_path / "app" / ".fc_download"
    box = types.SimpleNamespace(tmp=tmp_path, env=env, dl=dl, downloads=[], probed=[],
                               payload=None, mp=monkeypatch)
    # 下载函数的替身：实现调用它时传 (url, .part 路径, should_cancel, 日志)
    def fake_download(url, part, should_cancel=None, say=None):
        box.downloads.append(url)
        p = pathlib.Path(part)
        p.parent.mkdir(parents=True, exist_ok=True)
        box.payload(p)                                   # 落的是 .part，实现自己改名
    monkeypatch.setattr(ri, "_download_doc_package", fake_download)
    for k in THREE:
        monkeypatch.setitem(res_boot._PROBES, k,
                            lambda k=k: (box.probed.append(k) or ("ok", ri.ONLINE_DOC[k]["version"], "")))
    return box


def _small(online, kind):
    """把最小大小降到测试包能过的量级（真实值是为了挡被劫持的下载页）。"""
    online.mp.setitem(ri.ONLINE_DOC, kind, dict(ri.ONLINE_DOC[kind], min_size=4))


def _poppler_zip():
    return _zip_bytes({"poppler-26.09.0/Library/bin/pdftoppm.exe": b"MZ",
                       "poppler-26.09.0/Library/bin/libpoppler.dll": b"MZ"})


def test_online_download_failure_is_reported_and_nothing_placed(online):
    online.payload = lambda dst: (_ for _ in ()).throw(OSError("timed out"))
    with pytest.raises(OSError):
        ri._online_doc_tool("pandoc", str(online.dl), lambda m: None)
    assert not (online.env.rt / "pandoc").exists() and online.probed == []
    assert not online.dl.exists() or os.listdir(str(online.dl)) == []     # 没留下 .part


def test_online_rejects_tiny_or_hijacked_download(online):
    """被代理劫持回来的错误页又小于下限：当坏文件处理，不落位。"""
    online.mp.setitem(ri.ONLINE_DOC, "poppler",
                      dict(ri.ONLINE_DOC["poppler"], min_size=1000))
    online.payload = lambda dst: dst.write_bytes(b"<html>blocked</html>")
    with pytest.raises(ri.InstallError) as ei:
        ri._online_doc_tool("poppler", str(online.dl), lambda m: None)
    assert "太小" in str(ei.value) and "Poppler" in str(ei.value)
    assert not (online.env.rt / "poppler").exists() and online.probed == []
    assert os.listdir(str(online.dl)) == []                # 太小的 .part 也删了


def test_online_rejects_checksum_mismatch_and_deletes_file(online):
    online.mp.setitem(ri.ONLINE_DOC, "pandoc", dict(
        ri.ONLINE_DOC["pandoc"], min_size=4, sha256="0" * 64))
    online.payload = lambda dst: dst.write_bytes(_zip_bytes({LAYOUT["pandoc"][1]: b"MZ" * 100}))
    with pytest.raises(ri.InstallError) as ei:
        ri._online_doc_tool("pandoc", str(online.dl), lambda m: None)
    assert "校验值不对" in str(ei.value)
    assert os.listdir(str(online.dl)) == []               # 校验不过的文件已删除


def test_online_installs_from_zip_and_confirms_with_probe(online, monkeypatch):
    _small(online, "poppler")
    online.payload = lambda dst: dst.write_bytes(_poppler_zip())
    said = []
    assert ri._online_doc_tool("poppler", str(online.dl), said.append) is True
    assert ri.doc_tool_installed("poppler") and online.probed == ["poppler"]
    entry, _z = LAYOUT["poppler"]
    assert os.path.isfile(str(online.env.rt / "poppler" / os.path.dirname(entry) / "libpoppler.dll"))
    assert not [n for n in os.listdir(str(online.dl)) if n.startswith("doc_")]   # 解包的临时目录清掉了
    # Poppler 没登记校验值：日志里给出回填要用的那一行（用户裁定 D-10）
    assert any("没登记校验值" in m and "sha256=" in m for m in said)
    names = os.listdir(str(online.dl))
    assert ri.ONLINE_DOC["poppler"]["file"] in names and (ri.ONLINE_DOC["poppler"]["file"] + ".ok") in names
    assert not [n for n in names if n.endswith(".part")]


def test_online_cancel_before_download_starts_nothing(online):
    asks = []

    def should_cancel():
        asks.append(1)
        return True                                   # 一上来就是已取消
    online.payload = lambda dst: dst.write_bytes(b"x" * 5000)
    with pytest.raises(ri.InstallCancelled):
        ri._online_doc_tool("pandoc", str(online.dl), lambda m: None, should_cancel=should_cancel)
    assert online.downloads == [] and not (online.env.rt / "pandoc").exists()


def test_online_cancel_after_unpack_leaves_nothing(online):
    _small(online, "poppler")
    state = {"n": 0}

    def should_cancel():
        state["n"] += 1
        return state["n"] >= 3                 # 下载前、解包前放行，解压完就取消
    online.payload = lambda dst: dst.write_bytes(_poppler_zip())
    with pytest.raises(ri.InstallCancelled):
        ri._online_doc_tool("poppler", str(online.dl), lambda m: None, should_cancel=should_cancel)
    assert state["n"] == 3 and not (online.env.rt / "poppler").exists()
    rt = online.env.rt              # 取消在落位之前：连运行时目录都没被建出来
    assert not rt.exists() or [n for n in os.listdir(str(rt)) if ".new-" in n or ".old-" in n] == []
    assert not [n for n in os.listdir(str(online.dl)) if n.startswith("doc_")]


def test_online_cancel_during_download_drops_the_part_file(online):
    """下载途中点取消（自审 D-7）：立刻停，.part 删掉，不留任何半截文件。"""
    _small(online, "poppler")
    online.payload = lambda dst: (_ for _ in ()).throw(ri.InstallCancelled("用户取消安装"))
    with pytest.raises(ri.InstallCancelled):
        ri._online_doc_tool("poppler", str(online.dl), lambda m: None, should_cancel=lambda: False)
    assert len(online.downloads) == 1
    assert os.listdir(str(online.dl)) == []             # .part 删了，目录里什么都没留
    assert not (online.env.rt / "poppler").exists()


def test_online_redownloads_a_half_downloaded_file(online):
    """半截的文件不再被当成完整安装包（自审 D-2）：没登记校验值的项认「下载完成
    标记」，来历不明的文件——旧版本直接写正式文件名时中断留下的——一律重下。"""
    _small(online, "poppler")
    online.payload = lambda dst: dst.write_bytes(_poppler_zip())
    online.dl.mkdir(parents=True)
    name = ri.ONLINE_DOC["poppler"]["file"]
    # 旧版本留下的半截：大小过了下限，但没有完成标记
    (online.dl / name).write_bytes(b"x" * 5000)
    assert ri._online_doc_tool("poppler", str(online.dl), lambda m: None) is True
    assert len(online.downloads) == 1                 # 没有拿半截文件去解包：重新下载了
    # 下载完整之后的文件带着完成标记：复用，不再下载
    assert ri._online_doc_tool("poppler", str(online.dl), lambda m: None, force=True) is True
    assert len(online.downloads) == 1
    # 完成标记与文件对不上（文件被改动过）：也重下
    (online.dl / (name + ".ok")).write_text("0" * 64, encoding="utf-8")
    assert ri._online_doc_tool("poppler", str(online.dl), lambda m: None, force=True) is True
    assert len(online.downloads) == 2
    assert not [n for n in os.listdir(str(online.dl)) if n.endswith(".part")]


def test_online_registered_checksum_beats_the_done_marker(online):
    """登记了校验值的项只认校验值：.ok 写得再像，对不上就是重下。"""
    online.mp.setitem(ri.ONLINE_DOC, "poppler", dict(ri.ONLINE_DOC["poppler"], min_size=4, sha256="1" * 64))
    online.payload = lambda dst: dst.write_bytes(_poppler_zip())
    online.dl.mkdir(parents=True)
    name = ri.ONLINE_DOC["poppler"]["file"]
    (online.dl / name).write_bytes(b"x" * 5000)
    (online.dl / (name + ".ok")).write_text(ri._sha256_file(str(online.dl / name)), encoding="utf-8")
    with pytest.raises(ri.InstallError) as ei:         # 新下载的那个也对不上登记值
        ri._online_doc_tool("poppler", str(online.dl), lambda m: None)
    assert "校验值不对" in str(ei.value)
    assert len(online.downloads) == 1                 # 那个「完整」的文件没有登记的校验值：没拿来用
    assert os.listdir(str(online.dl)) == []           # 旧文件、.ok、.part 一个不留


def test_online_bad_archive_shape_is_reported(online):
    """包能下载、能解开，但里面没有入口：给指引，不落位。包是完整的，留着。"""
    _small(online, "poppler")
    online.payload = lambda dst: dst.write_bytes(_zip_bytes({"readme.txt": b"nothing useful"}))
    with pytest.raises(ri.InstallError) as ei:
        ri._online_doc_tool("poppler", str(online.dl), lambda m: None)
    assert "找不到" in str(ei.value) and "离线资源包" in str(ei.value)
    assert not (online.env.rt / "poppler").exists()
    assert not [n for n in os.listdir(str(online.dl)) if n.startswith("doc_")]
    assert (online.dl / ri.ONLINE_DOC["poppler"]["file"]).exists()    # 包没坏，不删


def test_online_broken_zip_is_deleted_so_the_next_try_downloads_again(online):
    """解不开的 zip（半截、被改动）下次还是解不开：删掉，让下一次重新下载（D-2）。"""
    _small(online, "poppler")
    online.payload = lambda dst: dst.write_bytes(b"PK\x03\x04 not really a zip, truncated")
    with pytest.raises(ri.InstallError) as ei:
        ri._online_doc_tool("poppler", str(online.dl), lambda m: None)
    assert "不是完整的 zip" in str(ei.value)
    assert os.listdir(str(online.dl)) == []            # 坏包删了，指着它的 .ok 也不留
    assert not (online.env.rt / "poppler").exists()


def test_online_skips_when_already_installed(online):
    _small(online, "poppler")
    online.payload = lambda dst: dst.write_bytes(_poppler_zip())
    assert ri._online_doc_tool("poppler", str(online.dl), lambda m: None) is True
    assert ri._online_doc_tool("poppler", str(online.dl), lambda m: None) is False   # 已装：不下载
    assert len(online.downloads) == 1


def test_online_upgrades_when_the_spec_version_is_newer(online, monkeypatch):
    """在线规格换了新版本：已装的旧版会被换掉，不必勾强制重装（设计 6.9.2）。"""
    _small(online, "poppler")
    online.payload = lambda dst: dst.write_bytes(_poppler_zip())
    assert ri._online_doc_tool("poppler", str(online.dl), lambda m: None) is True
    said = []
    assert ri._online_doc_tool("poppler", str(online.dl), lambda m: None, force=True) is True
    monkeypatch.setitem(res_boot._PROBES, "poppler", lambda: ("ok", "26.09.0", ""))
    assert ri._doc_tool_version("poppler") == "26.09.0"
    online.mp.setitem(ri.ONLINE_DOC, "poppler", dict(ri.ONLINE_DOC["poppler"], version="26.10.0"))
    assert ri._online_doc_tool("poppler", str(online.dl), said.append) is True    # 不是强制也重装
    assert any("已装 26.09.0，这次的是 26.10.0" in m for m in said)


def _fake_popen(monkeypatch, result_after=None, code=0):
    """把 msiexec 换成受控的替身：记录参数，返回指定的退出码。"""
    seen = []
    state = types.SimpleNamespace(polls=0, killed=[])

    class P:
        pid = 4242
        returncode = None

        def poll(self):
            state.polls += 1
            if result_after is not None and state.polls < result_after:
                return None                     # 还在跑
            self.returncode = code
            if result_after is not None:
                target = [a for a in seen[-1][0] if a.startswith("TARGETDIR=")][0][len("TARGETDIR="):]
                _touch(os.path.join(target, "LibreOffice", "program", "soffice.exe"))   # 模拟产物
            return code

    def popen(argv, **kw):
        seen.append((list(argv), kw))
        return P()
    monkeypatch.setattr(ri.subprocess, "Popen", popen)
    monkeypatch.setattr(ri, "_kill_tree", lambda p: state.killed.append(p.pid))
    return seen, state


def test_msi_unpack_runs_admin_image_not_system_install(online, monkeypatch):
    """管理镜像方式解包（/a + TARGETDIR），不是装进系统（/i）。"""
    msi = online.tmp / "LibreOffice_x.msi"
    _touch(str(msi))
    work = online.tmp / "work"
    work.mkdir()
    seen, state = _fake_popen(monkeypatch, result_after=4)
    root = ri.unpack_doc_tool("libreoffice", str(msi), str(work), lambda m: None)
    assert os.path.normcase(root) == os.path.normcase(str(work / "LibreOffice"))
    argv, kw = seen[0]
    assert argv[:4] == ["msiexec", "/a", str(msi), "/qn"]
    assert argv[4] == "TARGETDIR=" + str(work) and not argv[4].endswith("\\")
    assert state.polls == 4 and state.killed == []     # 轮询到结束，没有杀进程


def test_msi_unpack_failure_stops_with_a_readable_reason(online, monkeypatch):
    _touch(str(online.tmp / "x.msi"))
    seen, state = _fake_popen(monkeypatch, code=1618)
    with pytest.raises(ri.InstallError) as ei:
        ri.unpack_doc_tool("libreoffice", str(online.tmp / "x.msi"), str(online.tmp), lambda m: None)
    assert "1618" in str(ei.value) and "另一个安装正在进行" in str(ei.value)
    assert not getattr(ei.value, "bad_package", False)      # 环境性的失败：包没坏


def test_msi_unpack_cancel_ends_msiexec(online, monkeypatch):
    """解包期间点取消：结束 msiexec 进程树并停下（自审 D-7：原先一阻塞最长
    30 分钟，进度条上的「取消」点了没反应）。"""
    _touch(str(online.tmp / "x.msi"))
    seen, state = _fake_popen(monkeypatch, result_after=10 ** 9)      # 一直在跑
    asks = []

    def should_cancel():
        asks.append(1)
        return len(asks) >= 3
    with pytest.raises(ri.InstallCancelled):
        ri.unpack_doc_tool("libreoffice", str(online.tmp / "x.msi"), str(online.tmp),
                           lambda m: None, should_cancel=should_cancel)
    assert state.killed == [4242]


def test_msi_unpack_timeout_ends_msiexec(online, monkeypatch):
    _touch(str(online.tmp / "x.msi"))
    seen, state = _fake_popen(monkeypatch, result_after=10 ** 9)
    clock = {"t": 0.0}
    monkeypatch.setattr(ri.time, "time", lambda: clock["t"])

    def fake_sleep(seconds):
        clock["t"] += seconds
    monkeypatch.setattr(ri.time, "sleep", fake_sleep)
    with pytest.raises(ri.InstallError) as ei:
        ri.unpack_doc_tool("libreoffice", str(online.tmp / "x.msi"), str(online.tmp), lambda m: None)
    assert "超过 30 分钟" in str(ei.value) and state.killed == [4242]


def test_msi_package_that_cannot_be_opened_is_marked_bad(online, monkeypatch):
    _touch(str(online.tmp / "x.msi"))
    seen, state = _fake_popen(monkeypatch, code=1619)
    with pytest.raises(ri.InstallError) as ei:
        ri.unpack_doc_tool("libreoffice", str(online.tmp / "x.msi"), str(online.tmp), lambda m: None)
    assert getattr(ei.value, "bad_package", False) is True


def test_unpack_finds_root_by_entry_location(tmp_path):
    """根目录按入口文件在解压树里的位置往上数，不猜压缩包的顶层目录名。
    包里别处还有同名文件时（真的放了一份进去），只认「根下确实有这个相对路径」
    的候选，并取最浅的一棵。"""
    work = tmp_path / "work"
    work.mkdir()
    z = tmp_path / "pandoc.zip"
    z.write_bytes(_zip_bytes({
        "pandoc-3.13/pandoc.exe": b"MZ",
        "pandoc-3.13/share/doc/README.md": b"x",
        "pandoc-3.13/sdk/pandoc.exe": b"MZ",              # 别处的同名文件：更深，不算
    }))
    root = ri.unpack_doc_tool("pandoc", str(z), str(work), lambda m: None)
    assert os.path.normcase(root) == os.path.normcase(str(work / "pandoc-3.13"))
    z2 = tmp_path / "poppler.zip"
    z2.write_bytes(_zip_bytes({"poppler-26.09.0/Library/bin/pdftoppm.exe": b"MZ",
                               "poppler-26.09.0/sdk/Library/bin/pdftoppm.exe": b"MZ"}))
    root2 = ri.unpack_doc_tool("poppler", str(z2), str(work), lambda m: None)
    assert os.path.normcase(root2) == os.path.normcase(str(work / "poppler-26.09.0"))
    # 只有一份、且不在顶层目录的正下方：根就是它往上数出来的那层
    work2 = tmp_path / "work2"
    work2.mkdir()
    z3 = tmp_path / "p2.zip"
    z3.write_bytes(_zip_bytes({"pkg/tools/pandoc.exe": b"MZ"}))
    assert os.path.normcase(ri.unpack_doc_tool("pandoc", str(z3), str(work2), lambda m: None)) \
        == os.path.normcase(str(work2 / "pkg" / "tools"))


def test_unpack_cannot_escape_work_dir(tmp_path):
    """压缩包里的条目写着 ../ 或绝对路径，也落不到解包目录外面去。"""
    work = tmp_path / "work"
    work.mkdir()
    z = tmp_path / "evil.zip"
    z.write_bytes(_zip_bytes({"../escape.txt": b"x", "/abs.txt": b"y",
                              LAYOUT["pandoc"][1]: b"MZ"}))
    root = ri.unpack_doc_tool("pandoc", str(z), str(work), lambda m: None)
    assert not (tmp_path / "escape.txt").exists() and not (tmp_path / "abs.txt").exists()
    assert os.path.isfile(os.path.join(root, "pandoc.exe"))


def _quiet_mirrors(monkeypatch):
    monkeypatch.setattr(ri, "_mirrors",
                        lambda: types.SimpleNamespace(describe=lambda: "镜像"))


def test_install_online_dispatches_the_three_kinds(online, monkeypatch):
    calls, beats = [], []
    monkeypatch.setattr(ri, "_online_doc_tool",
                        lambda k, dl, say, **kw: calls.append((k, dl)) or True)
    _quiet_mirrors(monkeypatch)

    class Beat:
        def __init__(self, prog, kind):
            beats.append(("new", kind))
        def start(self):
            beats.append(("start",))
        def stop(self):
            beats.append(("stop",))
    monkeypatch.setattr(ri, "_Heartbeat", Beat)
    res = ri.install_online(["libreoffice", "pandoc"], log=lambda m: None)
    assert [k for k, _dl in calls] == ["pandoc", "libreoffice"]   # 按安装顺序，不是按传入顺序
    assert set(res["installed"]) == {"pandoc", "libreoffice"} and res["errors"] == {}
    # 下载目录在工具目录下、与 offline_runtime 同卷（自审 D-12：原先是 %TEMP%，工具
    # 装在非系统盘时落位要跨卷）。env 夹具把 app_dir 指进了 tmp_path
    assert {dl for _k, dl in calls} == {str(online.env.app / ".fc_download")}
    assert os.path.isdir(str(online.env.app / ".fc_download"))
    # 三项没有可报的百分比：跑的时候起心跳（自审 D-8），装完停
    assert beats == [("new", "pandoc"), ("start",), ("stop",),
                     ("new", "libreoffice"), ("start",), ("stop",)]


def test_install_online_download_dir_falls_back_to_temp_when_not_writable(online, monkeypatch):
    """工具目录下建不出可写的目录：退回临时目录（降级不阻断，与 staging 同一处理）。"""
    blocker = online.tmp / "not-a-dir"
    _touch(str(blocker))
    monkeypatch.setattr(res_boot, "app_dir", lambda: str(blocker))      # 在文件下面建不了目录
    monkeypatch.setattr(ri.tempfile, "gettempdir", lambda: str(online.tmp / "t"))
    seen = []
    monkeypatch.setattr(ri, "_online_doc_tool",
                        lambda k, dl, say, **kw: seen.append(dl) or True)
    _quiet_mirrors(monkeypatch)
    ri.install_online(["pandoc"], log=lambda m: None)
    assert seen == [str(online.tmp / "t" / "fc_online_install")]
    assert (online.tmp / "t" / "fc_online_install").is_dir()


def test_install_online_failure_hint_matches_the_kind_of_failure(online, monkeypatch):
    """自审 D-13：InstallError 的文案自己带了下一步，不再一律追加「无网/被代理拦」
    ——那会把 msiexec 的退出码指到网络上去。"""
    _quiet_mirrors(monkeypatch)
    said = []

    def msi(k, dl, say, **kw):
        raise ri.InstallError("msiexec 解包失败（退出码 1618）：另一个安装正在进行，等它结束再试")
    monkeypatch.setattr(ri, "_online_doc_tool", msi)
    res = ri.install_online(["pandoc"], log=said.append)
    text = "\n".join(said)
    assert "无网" not in text and "1618" in text and "pandoc" in res["errors"]

    def net(k, dl, say, **kw):
        raise RuntimeError("下载失败（timed out）")
    monkeypatch.setattr(ri, "_online_doc_tool", net)
    said = []
    ri.install_online(["pandoc"], log=said.append)
    assert "无网/被代理拦请改用离线包安装" in "\n".join(said)


def test_net_check_probes_in_parallel(monkeypatch):
    """自审 D-6：各项并行探。三个源都挂住 8 秒才回，串行的话 /api/resources/net_check
    等满 25 秒就先回 pending，前面的结果被后面的拖住。"""
    import threading
    import time as _t
    import urllib.request
    gate = threading.Barrier(3, timeout=10)             # 三个都到了才放行：串行必然超时
    calls = []

    class Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=None: (calls.append(req.full_url), gate.wait(), Resp())[-1])
    monkeypatch.setattr(ri, "cs_node_candidates", lambda: ["https://n0/x.msi"])
    monkeypatch.setattr(ri, "cs_git_candidates", lambda: ["https://g0/x.exe"])
    monkeypatch.setattr(ri, "_mirrors", lambda: types.SimpleNamespace(
        npm_registry_list=lambda: ["https://r0"], pip_index_list=lambda: ["https://p0"]))
    t0 = _t.time()
    out = ri.net_check(["node", "git", "npm"])
    assert _t.time() - t0 < 8
    assert out == {"node": {"ok": True, "code": 200, "err": "", "via": "https://n0/x.msi"},
                   "git": {"ok": True, "code": 200, "err": "", "via": "https://g0/x.exe"},
                   "npm": {"ok": True, "code": 200, "err": "", "via": "https://r0"}}
    assert sorted(calls) == ["https://g0/x.exe", "https://n0/x.msi", "https://r0"]


def test_net_check_aliases_and_direct_answers(monkeypatch):
    import urllib.request
    seen = []

    class Resp:
        status = 404

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=None: (seen.append(req.full_url), Resp())[1])
    monkeypatch.setattr(ri, "_mirrors", lambda: types.SimpleNamespace(
        npm_registry_list=lambda: ["https://r0"], pip_index_list=lambda: ["https://p0"]))
    # claude 走的是 npm registry；返回里只有被问到的键
    out = ri.net_check(["claude", "pandoc", "pip", "bili", "nosuch"])
    assert list(out) == ["claude", "pandoc", "pip", "bili", "nosuch"]        # 顺序照问的来
    assert sorted(seen) == sorted(["https://r0", "https://p0", ri.ONLINE_DOC["pandoc"]["url"]])
    assert out["claude"]["code"] == 404 and out["pip"]["code"] == 404       # 都探了，都不可达
    assert out["bili"]["ok"] is False and "离线包" in out["bili"]["err"]
    assert out["nosuch"] == {"ok": False, "code": 0, "via": "", "err": "未知资源"}
    assert out["pandoc"] == {"ok": False, "code": 404, "err": "", "via": ""}


# =====================================================================
# 七、资源包的收集与声明
# =====================================================================

def test_offline_sources_collect_the_three_trees(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "BASE", str(tmp_path))
    for kind in THREE:
        _touch(str(tmp_path / "offline_assets" / kind / LAYOUT[kind][0]), "bin")
    _touch(str(tmp_path / "offline_assets" / "libreoffice" / "program" / "x.dll"), "bin")
    _touch(str(tmp_path / "offline_assets" / "libreoffice" / "program" / "x.rdb"), "bin")
    got = build._offline_sources(list(THREE))
    arcs = sorted(a for _p, a, _k, _m, _l in got)
    assert arcs == ["libreoffice/program/soffice.exe", "libreoffice/program/x.dll",
                    "libreoffice/program/x.rdb", "pandoc/pandoc.exe",
                    "poppler/" + LAYOUT["poppler"][0].replace("\\", "/")]
    assert {k for _p, _a, k, _m, _l in got} == set(THREE)
    modes = {a: m for _p, a, _k, m, _l in got}
    assert modes["libreoffice/program/x.dll"] == "deflate"     # exe / dll 值得压
    assert modes["libreoffice/program/x.rdb"] == "raw"
    assert build._offline_sources(["node"]) == []              # 只收指定类别


def test_build_declares_the_three_kinds_and_spec_includes_skills():
    with io.open(os.path.join(ROOT, "src", "build.py"), encoding="utf-8") as f:
        b = f.read()
    for needle in ('"onlyoffice", "pydeps", "electron",\n                 "pandoc", "poppler", "libreoffice"):',  # 资源包声明
                   'for kind in ("pandoc", "poppler", "libreoffice"):',   # 清单条目
                   'from src.res_install import ONLINE_DOC as _odo',     # 与在线安装同源
                   'rec["version"] = _doc_ver[kind]',                    # 三项的版本号进包（设计 6.9.2）
                   '"offline_assets", ".doc_tools.json"'):              # 来源是取包脚本的完成记录
        assert needle in b, needle
    with io.open(os.path.join(ROOT, "前端控制台.spec"), encoding="utf-8") as f:
        spec = f.read()
    assert "('skills', 'skills')" in spec
    assert "if os.path.isdir(os.path.join(SPECPATH, 'skills')) else []" in spec   # 没做的不收，打包不报错
    # docenv 不进 Analysis(datas=…)（自审 G-0：里面的 exe / pyd / dll 会被改判成二进制并
    # 平铺到 _internal\ 顶层），分析完之后追加到 a.datas
    assert "('docenv', 'docenv')" not in spec
    assert "a.datas.append((os.path.join('docenv'" in spec


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
