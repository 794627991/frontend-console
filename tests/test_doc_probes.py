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
import logging
import os
import shutil
import subprocess
import sys
import time
import types
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
import src.app_state as _app_state  # noqa: E402,F401  触发测试自隔离
from src import build  # noqa: E402
from src.doc import doc_tools as dt  # noqa: E402
from src.res import res_boot  # noqa: E402
from src.res import res_install as ri  # noqa: E402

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
    # 2026-12-02 阶段 1：skills/docenv 基址改走 app_state 的常量，mock 要齐
    monkeypatch.setattr(dt, "_st", types.SimpleNamespace(
        BASE_DIR=str(base), HOME_DIR=str(base),
        SKILLS_DIR=str(base / "skills"), DOCENV_DIR=str(base / "docenv")))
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
    # group 只有文档工具才有（前端按它归到「文档工具」小标题下）。effect 原先与 group
    # 同生同灭；2026-12-05 用户令「一定要尽可能小白」起**每一项都写清缺了影响什么**
    # ——清单从 catalog 派生，缺任何一样时都说人话，不再只有文档工具说
    for m in res_boot.MANIFEST:
        assert m["effect"], m["kind"]
        assert ("group" in m) == (m["kind"] in DOC_KINDS), m["kind"]
    assert by["libreoffice"]["ttl"] == 600                # 冷启动十几秒，缓存 10 分钟


def test_electron_item_is_hidden_in_setup_form(env, monkeypatch):
    """安装包形态（正式包 **与调试包**）自带壳：Electron 运行时这项不探、不进
    列表、不进红条（2026-12-01 用户实测：发布版里它被列成缺失还拉响红条，用户问
    「发布版不需要的话为啥显示」——它的 fix 文案自己都写着「发布版 Setup 不需要」）。
    **2026-12-02 用户更正**：调试包也是同一个 electron-builder 安装包（只是后端
    `_internal\\src\\` 换明文源码），壳一模一样自带——所以 debug 形态同样不列。
    只有源码形态（run.bat 起壳）列出。"""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable",
                        str(env.tmp / "Programs" / "前端控制台" / "前端控制台.exe"))
    assert res_boot.probe_all(kinds=["electron"], use_cache=False)["items"] == []
    # 源码形态照旧
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    items = res_boot.probe_all(kinds=["electron"], use_cache=False)["items"]
    assert [it["kind"] for it in items] == ["electron"]
    assert items[0]["state"] == "missing"                 # env 下四种落位都不在
    # 调试包形态（后端 exe 旁的 _internal\src\main.py 随包）——同样是安装包形态，
    # 壳自带，不列（2026-12-02 用户更正：debug 其它与 release 完全一致）
    backend_dir = env.tmp / "Programs" / "前端控制台" / "resources" / "backend"
    dbg = backend_dir / "_internal" / "src"
    dbg.mkdir(parents=True, exist_ok=True)
    (dbg / "main.py").write_text("# 明文源码随包", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(backend_dir / "前端控制台.exe"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    items = res_boot.probe_all(kinds=["electron"], use_cache=False)["items"]
    assert items == [], "调试包也是安装包形态，壳自带，不该列 Electron 运行时缺失"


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


def test_docenv_with_a_bare_python_entry_is_stale_not_ok(env, monkeypatch):
    """入口目录里混进了裸 python.exe（旧版制作脚本留下的）：探测必须判成过期（missing），
    不能报「已就绪」。doc_tools.path_dirs 会把这个目录整个挡在 AI 会话的 PATH 外（免得
    劫持裸 python），fc-python 也就跟着不在 PATH 上——技能脚本全找不到它；探测若还报
    ok，没人会去重做（2026-12-01 评审）。不起子进程就下结论。

    docenv_ready() 同一判据（2026-12-01 对抗审：探针判了过期，它没跟上——技能仍被告知
    运行时在，注入了环境变量，脚本却找不到 fc-python）。"""
    d = os.path.dirname(env.paths["fc_python"])
    os.makedirs(d)
    _touch(env.paths["fc_python"])
    _docenv_with_node_libs(env)
    os.makedirs(os.path.join(dt.docenv_dir(), "python", "Lib", "site-packages"))
    calls = []
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run(calls, _Run(out='{"py": "3.12.10", "bad": []}')))
    assert dt.docenv_ready() is True
    # 怎么补按形态说：源码形态有制作通道；安装包形态只能重装
    for buildable, how in ((True, "到「设置 → 外部依赖安装」重做一次即可"),
                           (False, "请用户重新安装前端控制台")):
        monkeypatch.setattr(ri, "docenv_buildable", lambda b=buildable: b)
        for bare in ("python.exe", "python3.exe", "pythonw.exe"):
            _touch(os.path.join(d, bare))
            st, ver, detail = res_boot.probe_docenv()
            assert (st, ver) == ("missing", "") and bare in detail and how in detail, (bare, detail)
            assert dt.docenv_ready() is False, bare
            os.remove(os.path.join(d, bare))
    # 同名目录也算（与发布守卫、制作脚本自检同一判据）
    os.mkdir(os.path.join(d, "python.exe"))
    assert res_boot.probe_docenv()[0] == "missing" and dt.docenv_ready() is False
    os.rmdir(os.path.join(d, "python.exe"))
    assert calls == []                                    # 判过期不需要起子进程
    assert res_boot.probe_docenv() == ("ok", "3.12.10", "")   # 删掉之后回到正常探测
    assert dt.docenv_ready() is True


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


def test_git_windows_four_part_version_matches_catalog():
    """Git for Windows 输出 `git version 2.55.0.windows.5`：探到的必须和登记版本 2.55.0.5 一致，
    否则界面按三段比永远判「可升级」。"""
    assert res_boot._parse_ver("git version 2.55.0.windows.5") == "2.55.0.5"
    assert res_boot._parse_ver("git version 2.55.0.WINDOWS.5") == "2.55.0.5"
    assert res_boot._parse_ver("git version 2.55.0.5") == "2.55.0"
    assert res_boot._parse_ver("git version 2.55.0.5", True) == "2.55.0.5"
    assert res_boot._parse_ver("git version 2.55.0") == "2.55.0"
    assert res_boot._parse_ver("v24.19.0") == "24.19.0"
    assert res_boot._parse_ver("pandoc 3.13") == "3.13"
    assert res_boot._parse_ver("LibreOffice 26.8.3.2 d5c1") == "26.8.3"
    from src.res import catalog
    assert catalog.get("git")["version"] == "2.55.0.5"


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


# ---- 安装包自带的运行库要放进程序自己的目录（2026-12-07 用户内网机器实锤）----
#
# LibreOffice 的安装包自带 VC++ 运行库；管理镜像方式解包后它们落在解出树的 System64\
# 下，而 Windows 找 DLL 只看程序自己的目录和系统目录。系统里没装过运行库的机器
# soffice 起不来（退出码 3221225794 = 0xC0000142），装过的机器看不出来——所以内网
# 装完了、界面不报失败、用不了。三处调同一个 applocal_crt：安装落位时（第五节）、
# 探测前（下面）、给会话拼环境前（tests/test_doc_tools.py）。

CRT = ("concrt140.dll", "msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll")


def _crt(env):
    """假的解包树：program 里有入口，System64 里有运行库，外加一个不是 DLL 的文件。"""
    _lo(env)
    root = env.rt / "libreoffice"
    for n in CRT:
        _touch(str(root / "System64" / n), "dll:" + n)
    _touch(str(root / "System64" / "readme.txt"), "not a dll")
    return root


def _program_files(root):
    return sorted(os.listdir(os.path.join(str(root), "program")))


def test_applocal_crt_puts_the_bundled_runtimes_next_to_the_program(env):
    root = _crt(env)
    said = []
    assert res_boot.applocal_crt("libreoffice", str(root), said.append) == list(CRT)
    for n in CRT:
        # 程序自己的目录里有了，内容与包里自带的那份一致；原件留着不动
        assert _read(str(root / "program" / n)) == ("dll:" + n).encode()
        assert _read(str(root / "System64" / n)) == ("dll:" + n).encode()
    assert "readme.txt" not in _program_files(root)          # 只搬 DLL
    assert os.path.isfile(str(root / "System64" / "readme.txt"))
    assert len(said) == 1 and "运行库" in said[0]


def test_applocal_crt_touches_nothing_that_is_already_there(env, monkeypatch):
    """幂等：探测、拼环境都会在每次调用前问一遍，放好了就不能再拷。"""
    root = _crt(env)
    res_boot.applocal_crt("libreoffice", str(root))
    copies, said = [], []
    monkeypatch.setattr(res_boot.shutil, "copy2", lambda *a, **k: copies.append(a))
    assert res_boot.applocal_crt("libreoffice", str(root), said.append) == []
    assert copies == [] and said == []                       # 一个都没重拷
    assert _program_files(root) == sorted(["soffice.exe"] + list(CRT))     # 也没有临时文件


def test_applocal_crt_replaces_a_copy_that_does_not_match(env):
    """程序目录里那一份被安全软件清空成了空壳：大小对不上就重放。"""
    root = _crt(env)
    res_boot.applocal_crt("libreoffice", str(root))
    _touch(str(root / "program" / "msvcp140.dll"))
    assert res_boot.applocal_crt("libreoffice", str(root)) == ["msvcp140.dll"]
    assert _read(str(root / "program" / "msvcp140.dll")) == b"dll:msvcp140.dll"


def test_applocal_crt_does_nothing_when_there_is_nothing_to_move(env):
    root = env.rt / "libreoffice"
    _lo(env)                                                 # 没有 System64：旧包、别的工具
    assert res_boot.applocal_crt("libreoffice", str(root)) == []
    assert _program_files(root) == ["soffice.exe"]           # 程序目录里没多出任何东西
    # 程序目录都不在：这棵树是坏的，不替它造一个出来
    broken = env.tmp / "broken"
    for n in CRT:
        _touch(str(broken / "System64" / n), "dll:" + n)
    assert res_boot.applocal_crt("libreoffice", str(broken)) == []
    assert not os.path.exists(str(broken / "program"))
    # 没登记的项（Pandoc 的运行库本来就在 exe 旁边）：树里有同名的目录也不动
    pandoc = env.rt / "pandoc"
    _touch(str(pandoc / "pandoc.exe"))
    _touch(str(pandoc / "System64" / "msvcp140.dll"), "x")
    assert res_boot.applocal_crt("pandoc", str(pandoc)) == []
    assert sorted(os.listdir(str(pandoc))) == ["System64", "pandoc.exe"]


def test_only_libreoffice_registers_a_runtime_dir_to_move():
    """从哪搬到哪只登记在依赖清单里；别的项没有这个缺口（2026-12-07 逐个读导入表核过：
    Poppler、qpdf 的运行库在 exe 旁边，Pandoc 只依赖 Windows 10 自带的通用运行库）。"""
    c = res_boot._catalog
    assert c.applocal("libreoffice") == (os.path.join("System64"), os.path.join("program"))
    assert [k for k in c.kinds() if c.applocal(k)] == ["libreoffice"]


def test_applocal_crt_keeps_going_when_one_file_is_in_use(env, monkeypatch):
    """有一个文件正被占用（soffice 正跑着）拷不进去：不抛、不留半截的临时文件、
    其余的照放。"""
    root = _crt(env)
    real = res_boot._st.replace_retry

    def busy(src, dst, *a, **k):
        if dst.lower().endswith("vcruntime140_1.dll"):
            raise PermissionError(13, "being used by another process")
        return real(src, dst, *a, **k)
    monkeypatch.setattr(res_boot._st, "replace_retry", busy)
    got = res_boot.applocal_crt("libreoffice", str(root))
    assert got == sorted(n for n in CRT if n != "vcruntime140_1.dll")
    assert not os.path.exists(str(root / "program" / "vcruntime140_1.dll"))
    assert _program_files(root) == sorted(["soffice.exe"] + got)   # 没有 .fc-new- 残留


def test_applocal_crt_sweeps_the_half_written_files_a_killed_run_left_behind(env):
    """上一次补放到一半被打断（进程被杀、断电）：拷到一半的 <目标>.fc-new-<进程>-<线程>
    留在了正式目录里，没人会清。下一次补放顺手清掉——只清放了一会儿的：刚建出来的可能
    是另一个进程正在写。正式的 DLL 不碰。"""
    root = _crt(env)
    prog = str(root / "program")
    old = time.time() - 3600
    stale = os.path.join(prog, "msvcp140.dll.fc-new-1-1")
    fresh = os.path.join(prog, "msvcp140.dll.fc-new-2-2")
    _touch(stale, "half")
    os.utime(stale, (old, old))
    _touch(fresh, "being written by someone else")
    assert res_boot.applocal_crt("libreoffice", str(root)) == list(CRT)
    assert not os.path.exists(stale), "上一次留下的半截文件没清"
    assert os.path.exists(fresh), "别的进程正在写的被当成残留清了"
    assert _read(os.path.join(prog, "msvcp140.dll")) == b"dll:msvcp140.dll"   # 正式的那份没被动
    # 第二次来：那个文件要是还没换名、已经放了很久，就是没人要的了
    os.utime(fresh, (old, old))
    assert res_boot.applocal_crt("libreoffice", str(root)) == []
    assert not os.path.exists(fresh)
    assert _program_files(root) == sorted(["soffice.exe"] + list(CRT))


def test_applocal_crt_says_so_when_the_program_dir_is_missing(env, caplog):
    """程序目录推不出来（清单里的入口改了、这里没跟上）：补放悄悄失效、soffice 起不来却
    查不到原因——所以要留一条日志，也不替它把目录造出来。"""
    broken = env.tmp / "broken"
    for n in CRT:
        _touch(str(broken / "System64" / n), "dll:" + n)
    with caplog.at_level(logging.WARNING, logger="src.res.res_boot"):
        assert res_boot.applocal_crt("libreoffice", str(broken)) == []
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("libreoffice" in m and "没处放" in m for m in msgs), msgs
    assert not os.path.exists(str(broken / "program"))
    # 对照：目录在、只是没东西可搬，不是异常，不留告警
    caplog.clear()
    root = env.rt / "libreoffice"
    _lo(env)
    with caplog.at_level(logging.WARNING, logger="src.res.res_boot"):
        assert res_boot.applocal_crt("libreoffice", str(root)) == []
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING] == []


def test_probe_heals_the_runtime_before_starting_soffice(env, monkeypatch):
    """升级前解包出来的那一份没放过运行库：靠探测自修复，起进程之前就补放，
    所以只起一次 soffice。"""
    root = _crt(env)
    calls = []
    monkeypatch.setattr(res_boot.subprocess, "run",
                        _fake_run(calls, _Run(out="LibreOffice 26.8.3.1 x\n")))
    assert res_boot.probe_libreoffice() == ("ok", "26.8.3", "")
    assert len(calls) == 1
    assert os.path.isfile(str(root / "program" / "msvcp140.dll"))


LOAD_FAILS = [(-1073741502, "VC++ 运行库"),       # 0xC0000142：用户内网机器实测的那个
              (-1073741515, "缺运行库 DLL"),      # 0xC0000135
              (-1073741511, "运行库版本不对")]    # 0xC0000139


@pytest.mark.parametrize("code, words", LOAD_FAILS)
def test_probe_reports_a_process_that_never_started_as_missing(env, monkeypatch, code, words):
    """进程在加载器阶段就失败 = 装了但起不来，是 missing：进红条，装完的验证报失败，
    自动准备不再当成「已安装，跳过」。原来落成 unknown，所以内网机器装完了、界面不报
    失败、其实用不了。"""
    _lo(env)
    monkeypatch.setattr(res_boot.subprocess, "run", _fake_run([], _Run(code=code)))
    st, _v, detail = res_boot.probe_libreoffice()
    assert st == "missing" and words in detail and str(code) in detail
    r = res_boot.probe_all(use_cache=False, kinds=["libreoffice"])
    assert r["soft_missing"] == ["libreoffice"] and r["items"][0]["state"] == "missing"


def test_probe_says_when_the_heal_did_not_help(env, monkeypatch):
    """运行库补放了还是起不来：得说出来，别让人以为没修过。"""
    _crt(env)
    monkeypatch.setattr(res_boot.subprocess, "run", _fake_run([], _Run(code=-1073741502)))
    st, _v, detail = res_boot.probe_libreoffice()
    assert st == "missing" and "已自动补放安装包自带的运行库" in detail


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
    # 每一项都说清能从哪条通道装（D-1 / D-11）。docenv 与 qpdf 不在资源包里；
    # 在线通道按形态分（D29，2026-11-30 用户令）：env 夹具把 app_dir 指到了没有
    # 制作脚本的临时目录，这里两条都是 False——等于安装包形态
    for k in THREE:
        assert (by[k]["offline"], by[k]["online"]) == (True, True), k
    assert ri.docenv_buildable() is False                  # 前提：这台「机器」上做不了
    for k in ("docenv", "qpdf"):
        assert (by[k]["offline"], by[k]["online"]) == (False, False), k
        assert by[k]["fix"] == "随安装包自带"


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
    import src.harness.mcp_server as m
    bundled = dict(_ITEMS[0], ok=False, state="missing")          # 文档运行时缺失
    pkg_only = {"kind": "onlyoffice", "name": "OnlyOffice", "ok": False, "state": "missing",
                "group": "doc", "fix": "离线资源包", "offline": True, "online": False}
    net_only = {"kind": "x", "name": "X", "ok": False, "state": "missing", "group": "doc",
                "fix": "在线安装", "offline": False, "online": True}
    monkeypatch.setattr(m, "_get", lambda *a, **kw: {"ok": True, "items": [bundled, pkg_only, net_only]})
    lines = m.tool_doc_tools_status("http://x", {}).split("\n")
    # 没通道的只剩安装包形态（源码形态有制作通道，D29）：别再让安装包用户去跑脚本
    assert lines[0].endswith("安装包不完整——请用户重新安装前端控制台")
    assert "build_docenv" not in lines[0]
    assert "设置 → 外部依赖安装" not in lines[0] and "所有文档技能都不可用" in lines[0]
    assert lines[1].endswith("怎么补：离线资源包（设置 → 外部依赖安装，用离线资源包）")
    assert lines[2].endswith("怎么补：在线安装（设置 → 外部依赖安装，用在线安装）")


def test_status_points_at_online_make_when_the_source_form_can_make_it(monkeypatch):
    """源码形态：文档运行时有制作通道，「怎么补」说的是这里能做，不再让人重装。"""
    import src.harness.mcp_server as m
    can_make = {"kind": "docenv", "name": "文档运行时", "ok": False, "state": "missing",
                "group": "doc", "fix": "在线制作", "offline": False, "online": True,
                "effect": "所有文档技能都不可用"}
    monkeypatch.setattr(m, "_get", lambda *a, **kw: {"ok": True, "items": [can_make]})
    line = m.tool_doc_tools_status("http://x", {}).split("\n")[0]
    assert line.endswith("怎么补：在线制作（设置 → 外部依赖安装，用在线安装）")
    assert "重新安装" not in line


def test_status_lists_doc_items_one_per_line(monkeypatch):
    import src.harness.mcp_server as m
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
    import src.harness.mcp_server as m
    items = [it for it in _ITEMS if it.get("group") == "doc" and it["ok"]]
    monkeypatch.setattr(m, "_get", lambda *a, **kw: {"ok": True, "items": items})
    assert "\n\n" not in m.tool_doc_tools_status("http://x", {})


def test_status_uses_get_on_the_status_route(monkeypatch):
    """/api/resources/status 只挂了 GET：用 POST 是 405，AI 永远拿不到状态。"""
    import src.harness.mcp_server as m
    seen = []
    monkeypatch.setattr(m, "_get", lambda *a, **kw: seen.append(("GET", a)) or {"ok": True, "items": []})
    monkeypatch.setattr(m, "_post", lambda *a, **kw: seen.append(("POST", a)) or {"ok": True, "items": []})
    m.tool_doc_tools_status("http://x", {})
    assert seen == [("GET", ("http://x", "/api/resources/status"))]


def test_status_reports_unsynced_skills(monkeypatch):
    import src.harness.mcp_server as m
    base = {"ok": True, "items": [], "doc_skills": {
        "local_modified": ["docx"], "conflicts": ["docx-viewer"], "disabled": ["pptx"],
        "errors": {"pdf": "落点不在技能目录之内"}}}
    monkeypatch.setattr(m, "_get", lambda *a, **kw: dict(base))
    out = m.tool_doc_tools_status("http://x", {})
    # 老后端不给 names 映射：原样显示
    assert "被本地修改、未更新的内置技能：docx" in out
    assert "已禁用的内置技能：pptx" in out
    assert "不要自行联网安装" not in out              # 没缺工具就不给安装指引
    # 新后端给了 names：说落点名——AI 在技能列表里看到的是 fc-docx，去 ~/.claude/skills/
    # 找 docx 找到的是用户自己的那份（2026-12-01 对抗审）
    ds = dict(base["doc_skills"], names={"docx": "fc-docx", "pdf": "fc-pdf", "pptx": "fc-pptx",
                                        "docx-viewer": "docx-viewer"},
              orphans=["docx"], adopted=["pptx"])
    monkeypatch.setattr(m, "_get", lambda *a, **kw: dict(base, doc_skills=ds))
    out = m.tool_doc_tools_status("http://x", {})
    assert "被本地修改、未更新的内置技能：fc-docx" in out
    assert "未覆盖：docx-viewer" in out                  # viewer 不带前缀：映射前后一样
    assert "已禁用的内置技能：fc-pptx" in out
    assert "未能同步的内置技能：fc-pdf（落点不在技能目录之内）" in out
    assert "旧版的内置技能还在、被改过所以没动（新版是带 fc- 前缀的那个）：docx" in out
    assert "被本地修改、未更新的内置技能：docx\n" not in out
    for line in out.split("\n"):
        assert not line.endswith("：docx") or "旧版" in line, line   # 只有用来说旧目录的那句不带前缀


def test_status_when_nothing_registered_or_unreadable(monkeypatch):
    import src.harness.mcp_server as m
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
    from src.res import res_api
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
    # 全盘模块化阶段 4：前端按功能域分目录，name 带域前缀（如 "res/resources.js"）
    with io.open(os.path.join(ROOT, "web", "js", *name.split("/")), encoding="utf-8") as f:
        return f.read()


def test_red_bar_button_opens_settings_and_lists_doc_group_separately():
    """D10：红条的按钮引导到设置页的外部依赖安装；文档工具单独成句（D09）。
    红条渲染层在 res/resources.jsx（控制器 res/resources-ctl.js，纯逻辑 res/res-pure.js）。"""
    src = _web("res/resources-ctl.js")
    jsx = _web("res/resources.jsx")
    pure = _web("res/res-pure.js")
    # 全盘模块化阶段 3（M3）：经指令总线发 open_settings（设置页自己登记处理者），
    # 没人登记才退回弹窗——「有人登记才发」与原来的 typeof 守卫同义
    assert "dispatchUi({ action: 'open_settings', section: 'resources' });" in src
    assert "if (hasUiAction('open_settings')) {" in src and "resOpenPanel();" in src
    assert "onUiAction('open_settings', (it) => openSettingsPanel(it && it.section));" in _web("sys/settings.js")
    # 不再挂 window（注释里提到历史写法的不算）
    assert "window.openSettingsPanel" not in "\n".join(
        l for l in src.splitlines() if not l.lstrip().startswith("//"))
    assert ">去安装</button>" in jsx and ">安装资源包</button>" not in jsx
    assert "缺少文档工具：" in pure and "group === 'doc'" in pure
    # 2026-12-05 用户令「所有资源都要自动安装」：前端不再持有自动安装的白名单（原来
    # 不含文档三项——怕 LibreOffice 1.6GB 被悄悄下载）。装哪些由后端的依赖清单定
    # （catalog.AUTO_ORDER，行为在 tests/test_res_prepare.py）；这里只钉「前端没有名单」
    for gone in ("AUTO_KINDS", "DOC_AUTO_KINDS"):
        assert gone not in src and gone not in pure and gone not in jsx, gone + "：装什么由后端的计划定，前端不列名单"


def test_settings_and_dialog_group_doc_items_under_a_heading():
    s = _web("sys/settings-res-ctl.js")
    assert "it.group === 'doc'" in s and "文档工具" in s
    assert "ds.local_modified" in s and "ds.conflicts" in s and "ds.disabled" in s
    assert "it.group === 'doc'" in _web("res/res-pure.js")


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


def test_offline_installer_puts_the_bundled_runtimes_next_to_the_program(tmp_path, env, monkeypatch):
    """落位的就是能起的一份：离线包、在线解包出来的树都经 place_doc_tool，包里自带的
    运行库趁树还在临时目录里就放进程序目录（旧资源包里的那一棵没放过，也在这里补）。"""
    said = []
    _stub_probe(monkeypatch, "libreoffice", ("ok", "26.8.3", ""))
    root, _e = _stage(tmp_path, "libreoffice")
    for n in CRT:
        _touch(str(root / "System64" / n), "dll:" + n)
    assert ri._INSTALLERS["libreoffice"](str(tmp_path / "stage"), said.append, False) is True
    prog = env.rt / "libreoffice" / "program"
    for n in CRT:
        assert _read(str(prog / n)) == ("dll:" + n).encode()
    assert any("运行库" in m for m in said)
    # 临时目录里换完就没了：正式位置旁不留 .new-
    assert not [p for p in os.listdir(str(env.rt)) if ".new-" in p]


def test_a_failed_verify_after_install_says_the_bundled_runtimes_were_already_put_in_place(
        env, monkeypatch):
    """重装完验证还是「起不来」：失败信息里要说清楚「安装包自带的运行库已放进程序目录」。
    落位时补放过，到验证这一步没什么可补的了，探测的提示里不会带「已自动补放」——不说的
    话用户以为没补、去翻安装日志里那一行（2026-12-07 审计）。没登记运行库的项、不是
    「起不来」的失败，不带这句。"""
    def run(kind, label, probe):
        _stub_probe(monkeypatch, kind, probe)
        with pytest.raises(ri.InstallError) as e:
            ri._verify_doc_tool(kind, label, lambda m: None)
        return str(e.value)
    msg = run("libreoffice", "LibreOffice",
              ("missing", "", "soffice 起不来（退出码 -1073741502）（DLL 初始化失败…）"))
    assert "LibreOffice 装完探测未通过" in msg and "退出码 -1073741502" in msg, msg
    assert "安装包自带的运行库已放进程序目录，还是起不来" in msg, msg
    assert "运行库" not in run("pandoc", "Pandoc", ("missing", "", "pandoc.exe 不在"))
    assert "运行库" not in run("poppler", "Poppler", ("missing", "", "pdftoppm.exe 不在"))


def test_poppler_registered_version_with_leading_zero_counts_as_same():
    """poppler 登记 26.09.0、pdftoppm --version 报 26.9.0：同一版要判相同，不能每次重装。"""
    assert ri._ver_same("26.9.0", "26.09.0") is True
    assert ri._ver_same("26.09.0", "26.9.0") is True
    assert ri._ver_same("3.13", "3.13.0") is True
    assert ri._ver_same("3.13", "3.14") is False
    assert ri._ver_same("v26.9.0", "26.09.0") is True
    assert ri._ver_same("V26.9.0", "26.09.0") is True, "大写 V 前缀同样剥掉"
    assert ri._ver_same("2.55.0.windows.5", "2.55.0.5") is False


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


def _stage_electron(tmp_path, sub="stage", name="electron-v45.4.1-win32-x64.zip", files=None):
    """staging/electron/ 下放一个假的 Electron dist zip（install_from 已经把资源解到这里）。"""
    d = tmp_path / sub / "electron"
    d.mkdir(parents=True, exist_ok=True)
    zp = d / name
    with zipfile.ZipFile(str(zp), "w") as z:
        for rel, body in (files or {"electron.exe": b"exe", "resources/default_app.asar": b"asar",
                                    "chrome_100_percent.pak": b"pak"}).items():
            z.writestr(rel, body)
    return str(tmp_path / sub), zp


def test_electron_installs_from_staging_then_skips_then_forces(tmp_path, env):
    """Electron 运行时的离线安装器按安装器的约定写：(staging, say, force)，资源已经在
    staging 里，结果由调用方记。它从 a683 换壳重构起就是半成品、也没有测试——函数体
    用着签名里没有的 force，release 打包在 Cython 编译期就被拦下（2026-12-01 修）。"""
    quiet = lambda m: None                             # noqa: E731
    dst = env.rt / "electron"
    stage, _zp = _stage_electron(tmp_path)
    assert ri._INSTALLERS["electron"] is ri._install_electron
    assert ri._install_electron(stage, quiet, False) is True
    assert _read(str(dst / "electron.exe")) == b"exe" and (dst / "resources" / "default_app.asar").is_file()
    assert (env.rt / ".electron_ok").is_file()
    # 已装：跳过，现有的不动
    _touch(str(dst / "mine.txt"), "keep")
    log = []
    assert ri._install_electron(stage, log.append, False) is False
    assert any("已安装，跳过" in m for m in log) and (dst / "mine.txt").is_file()
    # 强制重装：整个目录换掉，不留 .new- / .old-
    assert ri._install_electron(stage, quiet, True) is True
    assert not (dst / "mine.txt").exists() and _read(str(dst / "electron.exe")) == b"exe"
    assert [n for n in os.listdir(str(env.rt)) if ".new-" in n or ".old-" in n] == []


def test_electron_installer_fails_cleanly_and_keeps_the_working_copy(tmp_path, env):
    """包里没有 zip、或者解出来是坏的：报错，不留半截，原先能用的那一版不动。"""
    quiet = lambda m: None                             # noqa: E731
    with pytest.raises(ri.InstallError, match="包内无 Electron"):
        ri._install_electron(str(tmp_path / "nothing"), quiet, False)   # staging 里没有 zip
    assert not (env.rt / "electron").exists()
    stage, _zp = _stage_electron(tmp_path)
    ri._install_electron(stage, quiet, False)                           # 先装好一版
    bad, _ = _stage_electron(tmp_path, sub="bad", name="electron-v0.0.1-win32-x64.zip",
                             files={"readme.txt": b"not an electron"})
    # 原先的写法是先删掉现有的再解包——解出来是坏的，用户能用的运行时就没了。
    # 现在先解到旁边、验过 electron.exe 才换位
    with pytest.raises(ri.InstallError, match="缺 electron.exe"):
        ri._install_electron(bad, quiet, True)
    assert _read(str(env.rt / "electron" / "electron.exe")) == b"exe"
    assert (env.rt / ".electron_ok").is_file()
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


def test_restoring_the_leftover_backup_waits_out_a_scanner(tmp_path, env, monkeypatch):
    """把备份搬回正式位置也要带上界重试（2026-12-03 全量测试偶发红实锤：用例刚建的
    pandoc.exe 正被安全软件扫，裸调 os.rename 报 WinError 5，被 `except OSError: pass`
    静默吞掉——用户唯一还能用的旧版本就留在了备份里，谁也不知道）。"""
    monkeypatch.setattr(ri, "_SLEEP", lambda s: None)
    old = env.rt / "pandoc.old-111-222"
    _touch(str(old / "pandoc.exe"), "the one that works")
    real_rename, calls = os.rename, []

    def scanned_then_free(src, dst):            # 第一次撞上扫描，再试就放行了
        calls.append(src)
        if len(calls) == 1:
            raise PermissionError(5, "拒绝访问", dst)
        return real_rename(src, dst)

    monkeypatch.setattr(ri.os, "rename", scanned_then_free)
    said = []
    # 反向自检：同一个场景在旧实现（裸调 os.rename、失败即 pass）下就是搬不回去——
    # 这条用例盯的正是那个缺陷，不是恒绿
    stale = env.rt / "git.old-111-222"
    _touch(str(stale / "git.exe"), "still here")
    calls.clear()
    try:
        os.rename(str(stale), str(env.rt / "git"))       # 旧实现的做法：失败即放弃
    except OSError:
        pass
    assert stale.exists() and not (env.rt / "git").exists()
    calls.clear()
    ri._sweep_doc_tool_leftovers("pandoc", said.append)
    assert _read(str(env.rt / "pandoc" / "pandoc.exe")) == b"the one that works"
    assert len(calls) == 2 and not old.exists()
    assert any("先把原来的 pandoc 放回" in m for m in said)
    # 预算内一直失败：备份原样留着（不能清），并且要说一声，不再静默
    old2 = env.rt / "poppler.old-111-222"
    _touch(str(old2 / "pdftoppm.exe"), "still the only one that works")
    monkeypatch.setattr(ri, "_RENAME_WAIT_OLD", 0.05)
    monkeypatch.setattr(ri.os, "rename", _always_denied)
    said = []
    ri._sweep_doc_tool_leftovers("poppler", said.append)
    assert old2.exists() and any("没能放回" in m and "poppler" in m for m in said), said


def _always_denied(src, dst):
    raise PermissionError(5, "拒绝访问", dst)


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


def test_present_but_broken_doc_tool_is_reinstalled_offline(tmp_path, env, monkeypatch):
    """对抗审计（2026-12-06）P1：已装（入口 + 标记都在）但探测说跑不起来。

    原先凭「已装」跳过：自动准备每轮都排它（计划看探测）、每轮都「已安装，跳过」、
    末了报完成，坏着的永远修不好，点「重试」也一样。现在重装；装完探测还不行就报
    失败（次数才会涨）。"""
    flag = env.rt / "pandoc" / "broken.flag"          # 「坏了」的记号：重装会整个目录换掉

    def _probe(detail):                               # 探测桩本体（_stub_probe 只收现成的三元组）
        return lambda: (("missing", "", detail) if flag.exists() else ("ok", "1.2.3", ""))
    monkeypatch.setitem(res_boot._PROBES, "pandoc", _probe("pandoc 可执行文件存在但无法运行"))
    _stage(tmp_path, "pandoc")
    f = ri._install_pandoc
    assert f(str(tmp_path / "stage"), lambda m: None, False) is True
    _touch(str(flag))
    said = []
    assert f(str(tmp_path / "stage"), said.append, False) is True     # 不带 force 也重装
    assert not flag.exists() and any("跑不起来" in m and "无法运行" in m for m in said)
    assert not any("跳过" in m for m in said)
    # 探测一直说不行：重装完如实报失败，不报完成
    monkeypatch.setitem(res_boot._PROBES, "pandoc",
                        lambda: ("missing", "", "pandoc 可执行文件存在但无法运行"))
    with pytest.raises(ri.InstallError, match="装完探测未通过.*无法运行"):
        f(str(tmp_path / "stage"), lambda m: None, False)
    # 探测没跑出结论 ≠ 坏：照旧按已装跳过（与计划同一口径）
    _stub_probe(monkeypatch, "pandoc", ("unknown", "", "slow"))
    said = []
    assert f(str(tmp_path / "stage"), said.append, False) is False
    assert any("跳过" in m for m in said)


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
    """把最小大小降到测试包能过的量级（真实值是为了挡被劫持的下载页）。
    校验值一并拿掉：这些用例造的是假包，测的是解包与落位；校验另有专门的用例。"""
    online.mp.setitem(ri.ONLINE_DOC, kind, dict(ri.ONLINE_DOC[kind], min_size=4, sha256=None))


def _poppler_zip():
    return _zip_bytes({"poppler-26.09.0/Library/bin/pdftoppm.exe": b"MZ",
                       "poppler-26.09.0/Library/bin/libpoppler.dll": b"MZ"})


def test_online_download_failure_is_reported_and_nothing_placed(online, monkeypatch):
    """下载层的异常翻成 InstallError 并把原因带出来（逐个源都试过之后），正式位置不留东西。"""
    online.mp.setattr(ri, "_DL_RETRY_WAIT", 0)          # 两轮之间不等
    online.payload = lambda dst: (_ for _ in ()).throw(OSError("timed out"))
    with pytest.raises(ri.InstallError, match="下载失败.*timed out"):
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


def test_online_rename_that_hits_a_scanner_waits_instead_of_discarding(online, monkeypatch):
    """下载完的 .part 改名撞上安全软件扫描（Windows 上文件被扫时替换报 WinError 5）：
    等它扫完再改名。原来裸调 os.replace，一次失败就落进清理、把校验通过的包删掉——
    用户看到「下载失败」，重下几十上百 MB（2026-12-03 全量测试在制作脚本的同款代码上
    偶发撞上；这里的落位是同一个动作，同病同修）。"""
    _small(online, "poppler")
    online.payload = lambda dst: dst.write_bytes(_poppler_zip())
    monkeypatch.setattr(ri, "_SLEEP", lambda s: None)
    real_replace, calls = os.replace, []

    def scanned_then_free(src, dst):            # 第一次撞上扫描，再试就放行了
        calls.append(os.path.basename(str(src)))
        if len(calls) == 1:
            raise PermissionError(5, "拒绝访问", str(dst))
        return real_replace(src, dst)

    monkeypatch.setattr(ri.os, "replace", scanned_then_free)
    assert ri._online_doc_tool("poppler", str(online.dl), lambda m: None) is True
    part = ri.ONLINE_DOC["poppler"]["file"] + ".part"
    assert calls[:2] == [part, part]            # 同一个 .part 等过一次再改名成功
    assert len(online.downloads) == 1           # 只下了一次：不是靠重下蒙混过去的
    assert (online.dl / ri.ONLINE_DOC["poppler"]["file"]).exists()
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


def test_present_but_broken_doc_tool_is_reinstalled_online(online):
    """对抗审计（2026-12-06）P1：在线通道同样不许凭「已装」跳过——已装但探测说跑不起来
    就重新下载落位（重装会整个目录换掉，「坏了」的记号随旧目录一起没了）。"""
    _small(online, "poppler")
    online.payload = lambda dst: dst.write_bytes(_poppler_zip())
    assert ri._online_doc_tool("poppler", str(online.dl), lambda m: None) is True
    flag = online.env.rt / "poppler" / "broken.flag"
    _touch(str(flag))
    online.mp.setitem(res_boot._PROBES, "poppler", lambda: (
        ("missing", "", "pdftoppm.exe 存在但跑不起来") if flag.exists()
        else ("ok", "26.09.0", "")))
    said = []
    assert ri._online_doc_tool("poppler", str(online.dl), said.append) is True
    assert len(online.downloads) == 1 and not flag.exists()     # 缓存里有校验过的包：不重下，只重装
    assert any("跑不起来" in m and "pdftoppm.exe 存在但跑不起来" in m for m in said)
    assert not any("跳过" in m for m in said)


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


def test_msi_unpack_timeout_ends_msiexec(online, monkeypatch, own_sleep):
    _touch(str(online.tmp / "x.msi"))
    seen, state = _fake_popen(monkeypatch, result_after=10 ** 9)
    clock = {"t": 0.0}
    monkeypatch.setattr(ri.time, "time", lambda: clock["t"])

    def fake_sleep(seconds):
        clock["t"] += seconds
    own_sleep(fake_sleep)       # 只认本线程（原因见 conftest）：别的线程的等待不该推进假时钟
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
    _stub_download_urls(monkeypatch, node=["https://n0/x.zip"], git=["https://g0/x.7z.exe"])
    monkeypatch.setattr(ri, "_mirrors", lambda: types.SimpleNamespace(
        npm_registry_list=lambda: ["https://r0"], pip_index_list=lambda: ["https://p0"]))
    t0 = _t.time()
    out = ri.net_check(["node", "git", "npm"])
    assert _t.time() - t0 < 8
    assert out == {"node": {"ok": True, "code": 200, "err": "", "via": "https://n0/x.zip"},
                   "git": {"ok": True, "code": 200, "err": "", "via": "https://g0/x.7z.exe"},
                   "npm": {"ok": True, "code": 200, "err": "", "via": "https://r0"}}
    assert sorted(calls) == ["https://g0/x.7z.exe", "https://n0/x.zip", "https://r0"]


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
    # 这条测的是别名与直答：文档工具的候选固定成只有官方地址（候选本身另有用例）
    monkeypatch.setattr(ri, "doc_online_urls", lambda k: [ri.ONLINE_DOC[k]["url"]])
    # claude 走的是 npm registry；返回里只有被问到的键
    out = ri.net_check(["claude", "pandoc", "pip", "bili", "nosuch"])
    assert list(out) == ["claude", "pandoc", "pip", "bili", "nosuch"]        # 顺序照问的来
    assert sorted(seen) == sorted(["https://r0", "https://p0", ri.ONLINE_DOC["pandoc"]["url"]])
    assert out["claude"]["code"] == 404 and out["pip"]["code"] == 404       # 都探了，都不可达
    assert out["bili"]["ok"] is False and "离线包" in out["bili"]["err"]
    assert out["nosuch"] == {"ok": False, "code": 0, "via": "", "err": "未知资源"}
    assert out["pandoc"] == {"ok": False, "code": 404, "err": "", "via": ""}


def _stub_download_urls(monkeypatch, **kinds):
    """把指定几项的下载候选换成给定地址，其余的照真实清单走。"""
    real = ri.download_urls
    monkeypatch.setattr(ri, "download_urls", lambda k: kinds.get(k) or real(k))


def test_net_check_probes_the_addresses_the_download_will_really_use(monkeypatch):
    """对抗审计（2026-12-06）RES-P3：node / git / codegraph 的预检原先探的是早前经 MSI /
    Inno 装进系统的安装器地址，真实下载的是免安装包——镜像档位一换，预检说的与下载走的
    就不是同一条。现在从 download_urls 拿（预检与下载同一个来源），探首选与官方兜底。"""
    import urllib.request
    seen = []

    class Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    def open_(req, timeout=None):
        seen.append(req.full_url)
        if req.full_url.startswith("https://mirror/"):
            raise OSError("timed out")                      # 镜像今天不通：换官方兜底
        return Resp()
    monkeypatch.setattr(urllib.request, "urlopen", open_)
    _stub_download_urls(monkeypatch,
                        node=["https://mirror/node.zip", "https://nodejs.org/node.zip"],
                        git=["https://mirror/git.7z.exe", "https://github.com/git.7z.exe"],
                        codegraph=["https://mirror/cg.tgz", "https://github.com/cg.tgz"])
    out = ri.net_check(["node", "git", "codegraph"])
    # 每个地址先 HEAD、被拒再发 Range 小 GET（同一个不通的地址会出现两次）：只看去重后的。
    # 各项是并行探的，项与项之间谁先谁后不定；每一项里面首选在前、官方兜底在后
    uniq = list(dict.fromkeys(seen))
    for first, fallback in (("https://mirror/node.zip", "https://nodejs.org/node.zip"),
                            ("https://mirror/git.7z.exe", "https://github.com/git.7z.exe"),
                            ("https://mirror/cg.tgz", "https://github.com/cg.tgz")):
        assert uniq.count(first) == 1 and uniq.count(fallback) == 1, (first, uniq)
        assert uniq.index(first) < uniq.index(fallback), (first, uniq)
    assert len(uniq) == 6, uniq
    assert [out[k]["via"] for k in ("node", "git", "codegraph")] == [
        "https://nodejs.org/node.zip", "https://github.com/git.7z.exe", "https://github.com/cg.tgz"]
    assert all(out[k]["ok"] for k in ("node", "git", "codegraph"))
    # 安装器地址的那两个转发函数已经没有谁用了：预检不再有第二条口径
    assert not hasattr(ri, "cs_node_candidates") and not hasattr(ri, "cs_git_candidates")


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
                   'from src.res.res_install import ONLINE_DOC as _odo',     # 与在线安装同源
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


# =====================================================================
# 八、调试机的准备链（2026-11-30 用户令 D29）
# =====================================================================
# 调试机是一切资源的源头：安装包里的文档运行时就是这台机器的 docenv\。所以源码
# 形态下它必须能在这里装上，打包前必须自动备好。全部打桩：不起真实进程、不联网。


def _source_form(env):
    """源码形态的调试机：app_dir 下有制作脚本（一个空壳，只为让 isfile 成立）。"""
    script = env.app / "tools" / "build_docenv.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("# fake build script\n", encoding="utf-8")


def test_docenv_channel_is_off_in_packaged_form_and_where_the_script_is_absent(env, monkeypatch):
    """安装包形态（冻结）与没有制作脚本的机器：做不了，两条通道都没有。"""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    try:
        assert ri.docenv_buildable() is False
        for k in ri.DOCENV_KINDS:
            assert res_boot.install_channels(k) == (False, False), k
    finally:
        # 只撤这一个属性。别用 monkeypatch.undo()：它会把 env 夹具打的桩一起撤掉
        monkeypatch.delattr(sys, "frozen", raising=False)
    assert ri.docenv_buildable() is False                 # env 夹具：app_dir 下没有脚本
    assert res_boot.install_channels("docenv") == (False, False)
    assert res_boot.install_channels("qpdf") == (False, False)


def test_docenv_channel_is_on_in_source_form(env, monkeypatch):
    """源码形态：有制作脚本就有「制作」通道；仍然不在资源包里。三项不受影响。"""
    _source_form(env)
    assert ri.docenv_buildable() is True
    for k in ri.DOCENV_KINDS:
        assert res_boot.install_channels(k) == (False, True), k
    assert res_boot.install_channels("pandoc") == (True, True)
    assert res_boot.install_channels("nosuch") == (False, False)


def test_probe_all_says_how_to_make_it_in_source_form(env, monkeypatch):
    """源码形态下「怎么补」从「随安装包自带」变成「在线制作」（AI 工具照它拼话）。"""
    _source_form(env)
    for k in DOC_KINDS:
        monkeypatch.setitem(res_boot._PROBES, k, lambda k=k: ("missing", "", ""))
    by = {it["kind"]: it for it in res_boot.probe_all(use_cache=False)["items"]}
    for k in ri.DOCENV_KINDS:
        assert by[k]["online"] is True and by[k]["offline"] is False, k
        assert by[k]["fix"] == "在线制作", k
    # 三项：首启自动下载免安装版、解压进工具目录（2026-12-05 用户令「所有资源都要
    # 自动安装」「尽可能装工具目录」）——文案里必须能看出「自动」和「工具目录」
    for k in ("pandoc", "poppler", "libreoffice"):
        assert "自动下载" in by[k]["fix"] and "工具目录" in by[k]["fix"], k


def _fake_docenv_proc(monkeypatch, out=(), code=0):
    """把制作脚本换成一个受控的替身：stdout 逐行吐 out，wait() 返回 code。
    返回值记录每次 Popen 的 (argv, kwargs)。"""
    seen = []

    class Proc:
        pid = 777
        returncode = None

        def __init__(self):
            self.stdout = iter([line + "\n" for line in out])

        def wait(self):
            self.returncode = code
            return code

    def popen(argv, **kw):
        seen.append((list(argv), kw))
        return Proc()
    monkeypatch.setattr(ri.subprocess, "Popen", popen)
    return seen


def _mirrors_stub():
    return types.SimpleNamespace(describe=lambda: "镜像", pip_index_list=lambda: ["https://p0"],
                                 npm_registry_list=lambda: ["https://r0"])


def test_build_docenv_runs_the_script_and_streams_its_lines(env, monkeypatch):
    _source_form(env)
    log, progs, probed = [], [], []
    monkeypatch.setattr(ri, "_mirrors", _mirrors_stub)
    monkeypatch.setattr(res_boot, "probe_docenv",
                        lambda: (probed.append("docenv") or ("ok", "3.12.10", "")))
    monkeypatch.setattr(res_boot, "probe_qpdf",
                        lambda: (probed.append("qpdf") or ("ok", "12.4.2", "")))
    monkeypatch.delenv("PIP_INDEX_URL", raising=False)
    monkeypatch.setenv("npm_config_registry", "https://mine")    # 用户自己设过的不动
    monkeypatch.setenv("PYTHONIOENCODING", "gbk")                # 调用方的是 gbk：读管道这边必须强制成 utf-8
    seen = _fake_docenv_proc(monkeypatch, out=["docenv 做于 x", "Python 3.12.10：库都能导入",
                                               "完成：D:/x/docenv"])
    assert ri._build_docenv(log.append, prog=lambda *a: progs.append(a)) is True
    argv, kw = seen[0]
    assert argv == [sys.executable, str(env.app / "tools" / "build_docenv.py")]   # 不带强制
    assert kw["cwd"] == str(env.app)
    assert kw["env"]["PYTHONIOENCODING"] == "utf-8"
    assert kw["env"]["PIP_INDEX_URL"] == "https://p0"             # pip、npm 走当前镜像档位
    assert kw["env"]["NPM_CONFIG_REGISTRY"] == "https://mine"     # 用户自己设过的不动
    # Windows 的环境变量不分大小写：同一个变量不许出现大小写两份
    for name in ("PIP_INDEX_URL", "NPM_CONFIG_REGISTRY", "PYTHONIOENCODING"):
        assert [k for k in kw["env"] if k.upper() == name] == [name]
    # 两个直连下载的候选也传给了脚本（分号分隔、按档位排序），官方恒在最后兜底
    assert kw["env"]["FC_DOCENV_PY_URLS"].split(";")[-1] == (
        "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip")
    assert kw["env"]["FC_DOCENV_QPDF_URLS"].split(";")[-1] == (
        "https://github.com/qpdf/qpdf/releases/download/v12.4.2/qpdf-12.4.2-msvc64.zip")
    # 发起前先说明「制作中途不能打断」（2026-12-01 评审）：点「取消」后界面显示
    # 「正在取消…」，但这一项其实要做到完才停——只写在函数注释里用户看不见
    # 脚本的每一行都进了安装日志；进度是「不确定进度」，标签跟着脚本的最新一行
    assert [l.strip() for l in log if l.startswith("  ")] == [
        "制作中途不能打断（半路杀掉会留下几十 MB 的暂存目录）：现在点「取消」，这一项做完才停",
        "docenv 做于 x", "Python 3.12.10：库都能导入", "完成：D:/x/docenv"]
    assert progs and all(p[:2] == (None, 0) for p in progs)
    assert progs[0][2].startswith("文档运行时 · docenv 做于 x")
    assert probed == ["docenv", "qpdf"]                         # 不以退出码为准，探针确认
    # 强制重做才带 --force
    seen = _fake_docenv_proc(monkeypatch, out=["完成"])
    ri._build_docenv(lambda m: None, force=True)
    assert seen[0][0][-1] == "--force"


def test_docenv_build_env_keeps_what_the_user_set_under_any_case(monkeypatch):
    """用户自己设过的（pip 源、npm 源、下载候选）一律优先，而且不管写成什么大小写，
    传给脚本的只有一份大写的——Windows 的环境变量不分大小写，大小写两份传给子进程
    会让脚本读到哪份看运气。设成空串的当没设：按档位给（下载候选）或不给（编码）。"""
    monkeypatch.setattr(ri, "_mirrors", _mirrors_stub)
    base = {"pip_index_url": "https://mine-pip", "Npm_Config_Registry": "https://mine-npm",
            "Fc_Docenv_Qpdf_Urls": "https://mine/q.zip", "FC_DOCENV_PY_URLS": "",
            "PYTHONIOENCODING": "gbk", "PATH": "x"}
    env = ri.docenv_build_env(base=base, capture=True)
    assert env["PIP_INDEX_URL"] == "https://mine-pip"          # 用户设过的优先，只留一份
    assert env["NPM_CONFIG_REGISTRY"] == "https://mine-npm"
    assert env["FC_DOCENV_QPDF_URLS"] == "https://mine/q.zip"
    py = env["FC_DOCENV_PY_URLS"].split(";")                    # 空串当没设：按档位给
    assert py[0].startswith("https://registry.npmmirror.com/-/binary/python/")
    assert py[-1].startswith("https://www.python.org/ftp/python/")
    assert env["PYTHONIOENCODING"] == "utf-8"                   # 读管道的一方强制成 utf-8
    assert env["PATH"] == "x"                                   # 不相干的原样带过去
    names = [k.upper() for k in env]
    assert len(names) == len(set(names)), "同一个变量出现了大小写两份：%s" % sorted(env)
    # 取不到档位：四个键都不设，脚本用内置的国内镜像在前（对抗审核对过，这里钉住）
    def boom():
        raise RuntimeError("config 读不了")
    monkeypatch.setattr(ri, "_mirrors", boom)
    env = ri.docenv_build_env(base={"PATH": "x"}, capture=False)
    assert env == {"PATH": "x"}


def test_build_docenv_failures_name_the_reason(env, monkeypatch):
    _source_form(env)
    monkeypatch.setattr(ri, "_mirrors", lambda: types.SimpleNamespace(describe=lambda: ""))
    log = []
    _fake_docenv_proc(monkeypatch, out=["没做成：下载失败"], code=1)
    with pytest.raises(ri.InstallError, match="退出码 1"):
        ri._build_docenv(log.append)
    assert "没做成：下载失败" in "".join(log)                    # 脚本说的原因进了日志
    # 退出码是 0、探针没过：不算装上
    _fake_docenv_proc(monkeypatch, out=["完成"], code=0)
    monkeypatch.setattr(res_boot, "probe_docenv", lambda: ("missing", "", "缺 fc-python.exe"))
    with pytest.raises(ri.InstallError, match="探测没通过.*缺 fc-python.exe"):
        ri._build_docenv(log.append)
    # 安装包形态的目录里没有制作脚本
    os.remove(str(env.app / "tools" / "build_docenv.py"))
    with pytest.raises(ri.InstallError, match="找不到"):
        ri._build_docenv(log.append)


def test_install_online_makes_docenv_once_for_both_kinds(online, monkeypatch):
    """文档运行时与 qpdf 是同一次制作的产物：两个都要时只做一次，做完都算装上，
    而且排在三项前面。"""
    calls = []
    # 桩里顺手推一次「不确定进度」：回归 2026-11-30 实锤的 TypeError——done=None 把
    # 「装到第几项」的计数冲成 None，循环末尾的 +1 就炸，还把真实的失败原因盖住
    monkeypatch.setattr(ri, "_build_docenv", lambda say, **kw: calls.append(kw)
                        or kw["prog"](None, 0, "文档运行时 · x") or True)
    monkeypatch.setattr(ri, "_online_doc_tool", lambda k, dl, say, **kw: True)
    _quiet_mirrors(monkeypatch)
    res = ri.install_online(["qpdf", "libreoffice", "docenv", "pandoc"])
    assert len(calls) == 1
    assert res["installed"] == ["qpdf", "docenv", "pandoc", "libreoffice"]
    assert res["errors"] == {}
    # 只要 qpdf：也只做一次；文档运行时随之一起好了，如实都记上
    calls.clear()
    res = ri.install_online(["qpdf"])
    assert len(calls) == 1 and sorted(res["installed"]) == ["docenv", "qpdf"]


def test_install_online_refuses_to_make_docenv_in_packaged_form(online, monkeypatch):
    """安装包形态：函数自己也要挡住（接口层挡了，这里再挡一次，别靠调用方）。"""
    calls = []
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(ri, "_build_docenv", lambda say, **kw: calls.append(kw) or True)
    _quiet_mirrors(monkeypatch)
    res = ri.install_online(["docenv", "qpdf"])
    assert calls == [] and res["installed"] == []
    assert "安装包不完整" in res["errors"]["docenv"]
    # 单 kind 容错：别的项照装
    monkeypatch.setattr(ri, "_online_doc_tool", lambda k, dl, say, **kw: True)
    res = ri.install_online(["docenv", "pandoc"])
    assert res["installed"] == ["pandoc"] and "安装包不完整" in res["errors"]["docenv"]


class _OkResp:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_net_check_probes_the_docenv_downloads_in_source_form(monkeypatch):
    import urllib.request
    seen = []
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=None: (seen.append(req.full_url), _OkResp())[1])
    _stub_download_urls(monkeypatch, node=["https://n0/x.zip"], git=["https://g0/x.7z.exe"])
    monkeypatch.setattr(ri, "_mirrors", _mirrors_stub)
    monkeypatch.setattr(ri, "docenv_buildable", lambda: True)
    out = ri.net_check()
    assert out["docenv"]["ok"] and out["qpdf"]["ok"]
    for k in ri.DOCENV_KINDS:                           # 候选逐个都探，任一可达就算能装
        assert ri.doc_online_urls(k)[0] in seen, k
    # 首选源不通时换下一个候选——只探官方会把能装的报成不可达，只探首选则镜像一挂就全瘫。
    # 对抗审：原来只探首尾两个，主加速站与官方都不通、只有备用前缀通时，预检说不可达
    # 而真实下载其实能成
    for dead, via in (("https://ghproxy.net/", "https://gh-proxy.com/"),
                      ("https://gh", "https://github.com/qpdf/")):
        seen.clear()

        def open_(req, timeout=None, dead=dead):
            seen.append(req.full_url)
            if req.full_url.startswith(dead):
                raise OSError("timed out")                  # 这些站今天不通
            return _OkResp()
        monkeypatch.setattr(urllib.request, "urlopen", open_)
        out = ri.net_check(["qpdf"])
        assert out["qpdf"]["ok"] and out["qpdf"]["via"].startswith(via), (dead, out["qpdf"])
    # 安装包形态：不探（没有这条通道，探了也装不了）
    monkeypatch.setattr(ri, "docenv_buildable", lambda: False)
    assert not (set(ri.DOCENV_KINDS) & set(ri.net_check()))
    # 显式问它：与别的没登记的类别同样如实回答
    assert ri.net_check(["docenv"])["docenv"]["err"] == "未知资源"


def _load_script(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location("d29_" + name, os.path.join(ROOT, "tools", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_docenv_download_candidates_end_with_the_official_urls(monkeypatch):
    """候选里的官方地址就是制作脚本真去下的那两个（两处同源），官方恒在最后兜底；
    docenv_build_env 传给脚本的候选与产品按档位排出来的一致，脚本认的环境变量名
    对得上；没收到候选时脚本自己的内置顺序也是国内镜像在前。"""
    bde = _load_script("build_docenv")
    monkeypatch.setattr(ri, "_mirrors", _mirrors_stub)
    for name in ("FC_DOCENV_PY_URLS", "FC_DOCENV_QPDF_URLS"):
        monkeypatch.delenv(name, raising=False)
    assert ri.doc_online_urls("docenv")[-1] == bde.PY_EMBED["url"]
    assert ri.doc_online_urls("qpdf")[-1] == bde.QPDF["url"]
    assert bde.PY_EMBED["urls_env"] == "FC_DOCENV_PY_URLS"
    assert bde.QPDF["urls_env"] == "FC_DOCENV_QPDF_URLS"
    # 脚本单独运行时的内置国内镜像，指向的也是同一个文件；没收到候选时它排在官方前面
    assert bde._BUILTIN_MIRRORS["python"] + "3.12.10/python-3.12.10-embed-amd64.zip" \
        == ri.doc_online_urls("docenv")[0]
    assert bde._BUILTIN_MIRRORS["qpdf"] + ri.DOCENV_DL["qpdf"] \
        == ri.doc_online_urls("qpdf")[0]
    assert bde._download_candidates(bde.PY_EMBED) == [
        bde._BUILTIN_MIRRORS["python"] + "3.12.10/python-3.12.10-embed-amd64.zip", bde.PY_EMBED["url"]]
    assert bde._download_candidates(bde.QPDF) == [
        bde._BUILTIN_MIRRORS["qpdf"] + ri.DOCENV_DL["qpdf"], bde.QPDF["url"]]
    # 传进去的候选（设置页「制作」与打包前那次都经 docenv_build_env）：首位是国内
    # 镜像、官方在最后，与预检和在线安装用的是同一份；脚本读到它就只试这些
    env = ri.docenv_build_env()
    assert env["FC_DOCENV_PY_URLS"].split(";") == ri.doc_online_urls("docenv")
    assert env["FC_DOCENV_QPDF_URLS"].split(";") == ri.doc_online_urls("qpdf")
    assert env["FC_DOCENV_QPDF_URLS"].split(";")[0].startswith("https://ghproxy.net/")
    monkeypatch.setenv("FC_DOCENV_QPDF_URLS", env["FC_DOCENV_QPDF_URLS"])
    assert bde._download_candidates(bde.QPDF) == ri.doc_online_urls("qpdf")
    # 用户自己设过的优先，不被档位覆盖
    monkeypatch.setenv("FC_DOCENV_QPDF_URLS", "https://mine/q.zip")
    assert ri.docenv_build_env()["FC_DOCENV_QPDF_URLS"] == "https://mine/q.zip"


def test_doc_download_candidates_follow_the_mirror_mode(monkeypatch):
    """候选按设置页的镜像档位排，官方恒在列兜底；没登记校验值的包只走官方直连。"""
    from src.res import mirrors
    real_mode, auto = mirrors.mode, None
    monkeypatch.setattr(mirrors, "mode", lambda: "auto")
    auto = ri.doc_online_urls("qpdf")
    # 首选 ghproxy.net、备用 gh-proxy.com（同一通道的主备前缀），官方恒在最后
    # （2026-12-01 实测：gh-proxy.com 在用户的网络里被深信服解密、证书校验必败。
    # 原先它排在首位，三个 GitHub 文件全回退了官方直连，「优先国内镜像」落空）
    GH = mirrors._OFFICIAL["github_rel"] + "/"              # DOCENV_DL 里已是「仓库/…/文件」
    path = ri.DOCENV_DL["qpdf"]
    official = GH + path
    assert auto == ["https://ghproxy.net/" + GH + path,
                    "https://gh-proxy.com/" + GH + path,
                    official]
    monkeypatch.setattr(mirrors, "mode", lambda: "official")      # 官方优先、加速兜底
    # 官方优先时镜像之间的主备次序不变（不是把整个列表倒过来）
    assert ri.doc_online_urls("qpdf") == [auto[-1]] + auto[:-1]
    monkeypatch.setattr(mirrors, "mode", lambda: "off")           # 纯官方
    assert ri.doc_online_urls("qpdf") == [auto[-1]]
    monkeypatch.setattr(mirrors, "mode", lambda: "ghproxy")       # 指定服务商：主备次序不变
    assert ri.doc_online_urls("qpdf") == auto
    monkeypatch.setattr(mirrors, "mode", lambda: "auto")
    for k in THREE:                                    # 三项也按档位；官方在最后
        c = ri.doc_online_urls(k)
        assert c[-1] == ri.ONLINE_DOC[k]["url"] and len(c) >= 2, k
    # LibreOffice 的首选是腾讯云：清华、中科大、北外这几家高校镜像站对真实下载
    # 返回 403（2026-11-30 实测，不经代理也是 403；只发 HEAD 探测会误判成可用）
    lo = ri.doc_online_urls("libreoffice")
    assert lo[0].startswith("https://mirrors.cloud.tencent.com/libreoffice/")
    assert not any("tuna.tsinghua" in u or "ustc.edu" in u or "bfsu.edu" in u for u in lo)
    assert ri.doc_online_urls("docenv")[0].startswith("https://registry.npmmirror.com/-/binary/python/")
    # 没登记校验值的包：只走官方直连——第三方加速站没有哈希把关，不走
    monkeypatch.setitem(ri.ONLINE_DOC, "poppler", dict(ri.ONLINE_DOC["poppler"], sha256=None))
    assert ri.doc_online_urls("poppler") == [ri.ONLINE_DOC["poppler"]["url"]]
    assert ri.doc_online_urls("nosuch") == []
    monkeypatch.setattr(mirrors, "mode", real_mode)


def test_backfilled_checksums_are_real_hashes():
    """三项现在都登记了校验值（都有官方来源），所以都可以走镜像——值是 64 位十六进制。"""
    for k in THREE:
        v = ri.ONLINE_DOC[k]["sha256"]
        assert isinstance(v, str) and len(v) == 64, k
        int(v, 16)


def test_download_from_sources_switches_then_retries_and_lists_reasons(online, monkeypatch):
    """逐源下载：一个不行换下一个；一轮全败再来一轮；全败时把每个源的原因都列出来；
    取消原样上抛，不当成「这个源不行」。"""
    online.mp.setattr(ri, "_DL_RETRY_WAIT", 0)
    calls, state = [], {"fail_next": 0}

    def dl(url, part, should_cancel=None, say=None):
        calls.append(url)
        if state["fail_next"] > 0:                      # 接下来这几次连接不通
            state["fail_next"] -= 1
            raise OSError("timed out")
        with open(part, "wb") as f:
            f.write(b"x")
    monkeypatch.setattr(ri, "_download_doc_package", dl)
    a, b = "https://a/x.zip", "https://b/x.zip"
    quiet = lambda m: None                             # noqa: E731
    state["fail_next"] = 3                              # 前三次都不行，第四次成
    assert ri._download_from_sources([a, b], str(online.tmp / "p.part"), "X", None, quiet) == b
    assert calls == [a, b, a, b]                        # 第一轮 a、b 都败；第二轮 a 败、b 成
    calls.clear()
    state["fail_next"] = 99                             # 一直不通：两轮全败
    with pytest.raises(ri.InstallError, match="下载失败.*2 个源.*https://a/x.zip.*timed out.*https://b/x.zip"):
        ri._download_from_sources([a, b], str(online.tmp / "q.part"), "X", None, quiet)
    assert calls == [a, b, a, b]

    def cancel(url, part, should_cancel=None, say=None):
        raise ri.InstallCancelled("用户取消安装")
    monkeypatch.setattr(ri, "_download_doc_package", cancel)
    with pytest.raises(ri.InstallCancelled):
        ri._download_from_sources([a, b], str(online.tmp / "r.part"), "X", None, quiet)
    assert not (online.tmp / "r.part").exists()        # 半截的 .part 不留


def test_source_that_fails_certificate_check_is_not_retried(online, monkeypatch, own_sleep):
    """证书校验没过的源第二轮不再试（2026-12-01 实测：用户网络里的深信服上网行为
    管理对一批 GitHub 加速站做了 HTTPS 解密，重签的证书缺 AKI，OpenSSL 3.5 直接拒绝——
    这不是网络不通，同一个源换几次都一样）。别的源照旧再试一轮；全是证书失败时不白等
    那几秒。报错里说的是「证书校验没过」的人话，原始原因也带着。"""
    import ssl
    import urllib.error
    waits, calls, logs = [], [], []
    online.mp.setattr(ri, "_DL_RETRY_WAIT", 7)
    own_sleep(waits.append)      # 只认本线程（原因见 conftest）
    cert = "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Missing Authority " \
           "Key Identifier (_ssl.c:1082)"
    a, b = "https://gh-proxy.com/x.zip", "https://github.com/x.zip"

    def dl(url, part, should_cancel=None, say=None):
        calls.append(url)
        if url == a:                                    # 被解密的那个
            raise urllib.error.URLError(ssl.SSLCertVerificationError(1, cert))
        raise OSError("timed out")                      # 官方直连时通时断
    monkeypatch.setattr(ri, "_download_doc_package", dl)
    with pytest.raises(ri.InstallError, match="下载失败.*证书校验没过.*timed out"):
        ri._download_from_sources([a, b], str(online.tmp / "p.part"), "X", None, logs.append)
    assert calls == [a, b, b]                 # 证书失败的 a 第二轮不再试，超时的 b 照旧
    assert waits == [7]                       # 等一轮再试的几秒还在（给 b）
    assert any("证书校验没过" in m and "上网行为管理" in m and "CERTIFICATE_VERIFY_FAILED" in m
               for m in logs)
    # 全是证书失败：不等那几秒，直接报，每个源只试一次
    calls.clear()
    waits.clear()

    def all_cert(url, part, should_cancel=None, say=None):
        calls.append(url)
        raise urllib.error.URLError(ssl.SSLCertVerificationError(1, cert))
    monkeypatch.setattr(ri, "_download_doc_package", all_cert)
    with pytest.raises(ri.InstallError, match="下载失败.*2 个源.*证书校验没过.*证书校验没过") as info:
        ri._download_from_sources([a, b], str(online.tmp / "q.part"), "X", None, logs.append)
    assert calls == [a, b] and waits == []
    # 指路的那句放在最前面：调用方会把这条消息截到 300 字存进结果，原因多了会把结尾的
    # 指引切掉（对抗审）
    assert info.value.args[0].index("离线资源包") < info.value.args[0].index("各源的原因")
    assert "离线资源包" in str(info.value)[:300]
    # 不是证书问题的异常：原样给出一截，不当成证书失败
    why, bad = ri._dl_err(OSError("[SSL: CERTIFICATE_VERIFY_FAILED] look-alike"))
    assert bad is True                                # 只认这个标记，不管异常是什么类
    assert "多半" in why and "证书过期" in why         # 同一个码也出自证书过期、时间不对：不说死
    why, bad = ri._dl_err(OSError("Connection reset by peer"))
    assert bad is False and why == "Connection reset by peer"
    why, bad = ri._dl_err(urllib.error.URLError(OSError("timed out")))
    assert bad is False and why == "timed out"        # 取 reason 的，不带 <urlopen error …>
    why, bad = ri._dl_err(urllib.error.HTTPError("https://x/y.zip", 404, "Not Found", {}, None))
    assert bad is False and why == "HTTP 404 Not Found"   # 带上状态码，别只说「Not Found」


def test_docenv_download_tries_candidates_then_a_second_round(tmp_path, monkeypatch):
    """制作脚本的下载：一个地址不行换下一个；一轮全败隔一会儿再来一轮；校验不过
    不换源；候选可以经环境变量传进来（换哪个源下到的都该是同一个文件）。"""
    import hashlib
    import urllib.request
    bde = _load_script("build_docenv")
    monkeypatch.setattr(bde, "_RETRY_WAIT", 0)
    body = b"PK" + b"u" * 98
    spec = dict(bde.PY_EMBED, size=len(body), sha256=hashlib.sha256(body).hexdigest())
    seen, box = [], {"payload": body, "left": 0}

    class Body(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout=None):
        seen.append(req.full_url)
        if box["left"] > 0:                             # 接下来这几次连接不通
            box["left"] -= 1
            raise OSError("timed out")
        return Body(box["payload"])
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.delenv("FC_DOCENV_PY_URLS", raising=False)
    official = bde.PY_EMBED["url"]
    mirror = bde._BUILTIN_MIRRORS["python"] + "3.12.10/python-3.12.10-embed-amd64.zip"

    def get(sub):
        return bde.download(spec, str(tmp_path / sub))
    # 没人传候选：内置的国内镜像在前、官方兜底（2026-12-01 用户令「一定优先国内
    # 镜像」，原先是官方在前）；镜像不通就换官方，一次成
    box["left"] = 1
    assert get("a").endswith(spec["file"]) and seen == [mirror, official]
    # 境外直连时通时断：第一轮全败，再来一轮就成
    seen.clear()
    box["left"] = 2
    assert get("b").endswith(spec["file"]) and seen == [mirror, official, mirror]
    # 都不通：报错里把每个地址和原因都列出来，半截文件不留
    seen.clear()
    box["left"] = 99
    with pytest.raises(bde.Fail, match="下载失败.*npmmirror.*timed out.*python.org.*timed out"):
        get("c")
    assert seen == [mirror, official, mirror, official]
    assert os.listdir(str(tmp_path / "c")) == []
    # 校验不过不换源：镜像下到的内容不对，直接报错
    seen.clear()
    box["left"], box["payload"] = 0, body + b"x"
    with pytest.raises(bde.Fail, match="大小不对"):
        get("d")
    assert seen == [mirror]
    # 候选经环境变量传进来（分号分隔；首尾空白不算），就只试这些
    monkeypatch.setenv("FC_DOCENV_PY_URLS", " https://a/x.zip ; https://b/x.zip ")
    seen.clear()
    box["payload"] = body
    box["left"] = 1
    assert get("e").endswith(spec["file"]) and seen == ["https://a/x.zip", "https://b/x.zip"]
    # 设了但为空：回落到内置的
    monkeypatch.setenv("FC_DOCENV_PY_URLS", "")
    seen.clear()
    box["left"] = 0
    assert get("f").endswith(spec["file"]) and seen == [mirror]


def test_status_route_says_whether_to_auto_prepare(client_res, monkeypatch):
    monkeypatch.setattr(ri, "docenv_buildable", lambda: True)
    assert client_res.get("/api/resources/status").get_json()["doc_auto"] is True
    monkeypatch.setattr(ri, "docenv_buildable", lambda: False)
    assert client_res.get("/api/resources/status").get_json()["doc_auto"] is False


def _wait_install_slot(res_api, timeout=10.0):
    import time as _t
    end = _t.time() + timeout
    while res_api._state["running"] and _t.time() < end:
        _t.sleep(0.01)
    assert res_api._state["running"] is False


def test_install_route_takes_docenv_online_only(client_res, monkeypatch):
    """离线包里没有文档运行时：照旧「未知资源」。在线：接受它与 qpdf。"""
    from src.res import res_api
    calls = []
    monkeypatch.setattr(ri, "install_online", lambda kinds, **kw: calls.append(list(kinds)) or
                        {"installed": list(kinds), "skipped": [], "errors": {}, "absent": []})
    r = client_res.post("/api/resources/install", json={"path": "", "kinds": ["docenv"]})
    assert r.status_code == 400 and "未知资源：docenv" in r.get_json()["err"]
    r = client_res.post("/api/resources/install",
                        json={"mode": "online", "kinds": ["docenv", "qpdf"]})
    assert r.status_code == 200 and r.get_json()["ok"] is True
    _wait_install_slot(res_api)
    assert calls == [["docenv", "qpdf"]]
    r = client_res.post("/api/resources/install", json={"mode": "online", "kinds": ["nosuch"]})
    assert r.status_code == 400 and "未知资源：nosuch" in r.get_json()["err"]


def _fake_build_run(monkeypatch, codes):
    """build.py 里 subprocess.run 的替身：codes 给一串退出码，或给 (argv, 第几次) → 退出码。"""
    calls, seq = [], None if callable(codes) else iter(codes)

    def run(argv, **kw):
        calls.append((list(argv), kw))
        return _Run(codes(argv, len(calls)) if callable(codes) else next(seq))
    monkeypatch.setattr(build.subprocess, "run", run)
    return calls


def test_packaging_prepares_docenv_and_never_ships_without_it(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "_test_identity", lambda: False)
    script = os.path.join(build.BASE, "tools", "build_docenv.py")
    # 只跑一次、不带参数：没做过、制作输入变了、自检不过都由脚本自己判断
    # （原先先跑 --check 再决定：它只跑探针、不比对制作输入，过期但还能跑的旧运行时
    # 会被放行——2026-12-01 评审）
    calls = _fake_build_run(monkeypatch, [0])
    monkeypatch.setattr(ri, "_mirrors", _mirrors_stub)
    for name in ("PIP_INDEX_URL", "NPM_CONFIG_REGISTRY", "FC_DOCENV_PY_URLS", "FC_DOCENV_QPDF_URLS"):
        monkeypatch.delenv(name, raising=False)
    build._ensure_docenv_for_packaging()
    assert [c[0] for c in calls] == [[sys.executable, script]]
    assert calls[0][1]["cwd"] == build.BASE
    # 环境变量按镜像档位传，与设置页的「制作」同一份（2026-12-01 用户令「一定优先
    # 国内镜像」）：原先这里什么都不传，脚本官方在前、pip/npm 用默认配置，四个下载
    # 都没优先国内镜像
    env = calls[0][1]["env"]
    assert env["PIP_INDEX_URL"] == "https://p0" and env["NPM_CONFIG_REGISTRY"] == "https://r0"
    q = env["FC_DOCENV_QPDF_URLS"].split(";")
    assert q[0].startswith("https://ghproxy.net/") and q[-1].startswith("https://github.com/qpdf/")
    assert env["FC_DOCENV_PY_URLS"].split(";")[-1].startswith("https://www.python.org/ftp/python/")
    # 打包路径不强制 PYTHONIOENCODING：输出直接进打包窗口，编码跟调用方走。调用方设了
    # 什么就保留什么，没设就不凭空加（对抗审：环境里本来就是 utf-8 时「等于环境值」恒真）
    monkeypatch.setenv("PYTHONIOENCODING", "gbk")
    calls = _fake_build_run(monkeypatch, [0])
    build._ensure_docenv_for_packaging()
    assert calls[0][1]["env"].get("PYTHONIOENCODING") == "gbk"
    monkeypatch.delenv("PYTHONIOENCODING")
    calls = _fake_build_run(monkeypatch, [0])
    build._ensure_docenv_for_packaging()
    assert "PYTHONIOENCODING" not in calls[0][1]["env"]
    # 做不成：停，不出残缺的包，也不再跑第二遍
    _fake_build_run(monkeypatch, [1])
    with pytest.raises(SystemExit, match="禁止发布"):
        build._ensure_docenv_for_packaging()
    # 重做之后自检仍不过（退出码 3）：话要说到安全软件上，不能还是「联网后重跑」
    _fake_build_run(monkeypatch, [3])
    with pytest.raises(SystemExit, match="安全软件"):
        build._ensure_docenv_for_packaging()
    # 连制作脚本都没有
    monkeypatch.setattr(build, "BASE", str(tmp_path))
    with pytest.raises(SystemExit, match="禁止发布"):
        build._ensure_docenv_for_packaging()


def test_offline_package_fills_in_missing_doc_tools(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "_test_identity", lambda: False)
    monkeypatch.setattr(build, "BASE", str(tmp_path))
    script = os.path.join(str(tmp_path), "tools", "fetch_doc_tools.py")
    _touch(script)

    def codes(argv, n):
        if "--check" in argv:
            return 1 if "libreoffice" in argv else 0        # 只有 LibreOffice 没解好
        return 0
    calls = _fake_build_run(monkeypatch, codes)
    build._ensure_doc_tools_cached(None)
    assert [c[0][-1] for c in calls[:3]] == ["pandoc", "poppler", "libreoffice"]   # 三项各查一次
    assert calls[3][0] == [sys.executable, script, "libreoffice"]                 # 只补缺的那项
    # 只要 Claude 生态那一包：与文档工具无关，不查也不补
    calls.clear()
    build._ensure_doc_tools_cached(["claude", "node"])
    assert calls == []
    # 补不成：停（自检说没解好，制作也失败）
    _fake_build_run(monkeypatch, lambda argv, n: 1)
    with pytest.raises(SystemExit, match="禁止发布"):
        build._ensure_doc_tools_cached(None)


def test_packaging_scripts_do_nothing_under_test_identity(monkeypatch, capsys):
    """闸门：测试身份下打包脚本的自检不调制作脚本（它真的会联网）。跳过要说出来
    （2026-12-01 对抗审）：用户自己的终端里若残留着这两个变量，静默跳过之后下面的
    发布守卫只查 docenv 在不在，过期的运行时就原样打进包里。"""
    monkeypatch.setenv("FC_TEST_CHILD", "1")
    calls = _fake_build_run(monkeypatch, [1, 1])
    build._ensure_docenv_for_packaging()
    build._ensure_doc_tools_cached(None)
    assert calls == []
    out = capsys.readouterr().out
    assert "测试身份" in out and "FC_STATE_DIR" in out and "过期的文档运行时会原样进包" in out
    monkeypatch.delenv("FC_TEST_CHILD")
    monkeypatch.setenv("FC_STATE_DIR", "x")
    build._ensure_docenv_for_packaging()
    build._ensure_doc_tools_cached(None)
    assert calls == []
    assert "测试身份" in capsys.readouterr().out


def test_build_guard_requires_docenv_and_offline_entry_fills_in_the_three():
    with io.open(os.path.join(ROOT, "src", "build.py"), encoding="utf-8") as f:
        b = f.read()
    assert "_ensure_docenv_for_packaging()" in b.split("def build():", 1)[1][:400]   # 打包开头
    assert "if not _has_src:" in b and "if not _has_pkg:" in b
    assert "_has_src != _has_pkg" not in b       # 「两边都没有就放行」的那个写法没了
    assert "_ensure_doc_tools_cached(kinds)" in b.split("def offline_main", 1)[1]


def test_frontend_asks_the_backend_to_start_and_holds_no_kind_list():
    """小白化（2026-12-05 用户令：所有资源首启自动装）：前端不再有两条自己列名单的
    自动安装链（核心四项、文档五项），也不再判「安装包形态不装文档工具」——装什么、
    哪个形态装哪些，全在后端的计划里（catalog.auto_order：安装包形态不含 pydeps /
    docenv / qpdf，见 tests/test_res_prepare.py）。前端只做两件事：请后端开始这一轮、
    跟随它。行为由 tests/js/res-follow.test.mjs 测，这里钉调用点与「名单不许回来」。"""
    r = _web("res/resources-ctl.js")
    jsx = _web("res/resources.jsx")
    pure = _web("res/res-pure.js")
    for gone in ("AUTO_KINDS", "DOC_AUTO_KINDS", "autoInstallDoc", "_resAutoChain", "_resDocBusy"):
        assert gone not in r and gone not in jsx and gone not in pure, gone
    boot = r[r.index("function boot()"):][:600]
    assert "return autoStart();" in boot                     # 打开工具时经这一个入口
    auto = r[r.index("function autoStart()"):]
    # 请后端开始，不带任何资源名；带 auto 标记——后端据它识别「这是打开工具时自动发起的、
    # 不是用户点的按钮」，据此过「开关 / 暂停 / 真应用实例」三道门（门只在后端）
    assert "body: JSON.stringify({ action: 'start', auto: true })" in auto
    assert "const model = _resBarModel(st.miss, st.busy);" in jsx
    assert "正在自动准备运行环境" in r
    ended = r[r.index("function _resTaskEnded(s, o)"):]
    # 收尾先刷新状态、读不到就补画红条；不再在这里自己接着发起下一轮
    assert "resRefresh().then(function (st) { if (!st) repaint(); })" in ended


# =====================================================================
# 九、安装界面重开后接回任务、落位改名撞上安全软件（2026-11-30 用户报）
# =====================================================================


@pytest.fixture(autouse=True)
def _fast_rename(monkeypatch):
    """落位改名撞上扫描时的等待，在测试里不真等：睡眠换成空操作、预算缩到几十
    毫秒。专测这个等待的两条用例自己把预算调回去。"""
    monkeypatch.setattr(ri, "_SLEEP", lambda s: None)
    monkeypatch.setattr(ri, "_RENAME_WAIT_NEW", 0.05)
    monkeypatch.setattr(ri, "_RENAME_WAIT_OLD", 0.05)


def _scanner(monkeypatch, hold):
    """os.replace 的替身：新内容就位那一步，头 hold 次（给 forever 就一直）报
    「拒绝访问」——安全软件正在扫描刚落位的 exe。别的调用照常。"""
    real = os.replace
    state = {"held": 0, "tries": 0}

    def rep(src, dst):
        if os.path.basename(str(src)).startswith("pandoc.new-") \
                and os.path.basename(str(dst)) == "pandoc":
            state["tries"] += 1
            if hold is None or state["held"] < hold:
                state["held"] += 1
                raise PermissionError(5, "拒绝访问", src)
        return real(src, dst)
    monkeypatch.setattr(os, "replace", rep)
    return state


def test_place_tool_waits_out_a_scanner_then_lands(tmp_path, env, monkeypatch):
    """新内容就位时撞上安全软件扫描：等它扫完再改名，别把刚解压好的东西删掉
    （2026-11-30 用户机器实锤：Pandoc 下载、解压都成功，就是在这一步装不上的）。"""
    monkeypatch.setattr(ri, "_RENAME_WAIT_NEW", 30)
    state = _scanner(monkeypatch, hold=3)
    root, _e = _stage(tmp_path, "pandoc")
    said = []
    ri.place_doc_tool("pandoc", str(root), said.append)
    assert state == {"held": 3, "tries": 4}           # 三次被占，第四次成
    assert os.path.isfile(str(env.rt / "pandoc" / "pandoc.exe"))
    assert ri.doc_tool_installed("pandoc") is True
    assert any("改名被占用" in l for l in said)       # 等的时候在日志里说一声
    assert sorted(os.listdir(str(env.rt))) == [".pandoc_ok", "pandoc"]   # 不留 .new- / .old-


def test_place_tool_gives_up_when_the_dir_stays_held(tmp_path, env, monkeypatch):
    """一直被占（预算内没等到）：报最后的错，正式位置不留半截目录。"""
    monkeypatch.setattr(ri, "_RENAME_WAIT_NEW", 0.02)
    _scanner(monkeypatch, hold=None)
    root, _e = _stage(tmp_path, "pandoc")
    with pytest.raises(OSError, match="拒绝访问"):
        ri.place_doc_tool("pandoc", str(root), lambda m: None)
    assert not os.path.exists(str(env.rt / "pandoc"))


def test_electron_landing_waits_out_a_scanner_then_lands(tmp_path, env, monkeypatch):
    """Electron 运行时落位撞上安全软件扫描：同样等它扫完再改名。

    2026-12-03 对抗审计 D：机器负载高时「强制重装」那条用例偶发 WinError 5，位置
    正是 electron.new-<进程号> 这一步——这一处原来是裸调 os.replace。Pandoc 那次
    同病根的事故（2026-11-30）修在别的安装器上，这里漏了：用户机器上首次落位
    150MB 的运行时，恰好赶上安全软件扫刚解出的 electron.exe 就会报「拒绝访问」。"""
    monkeypatch.setattr(ri, "_RENAME_WAIT_NEW", 30)
    real = os.replace
    state = {"held": 0, "tries": 0}

    def rep(src, dst):
        if os.path.basename(str(src)).startswith("electron.new-") \
                and os.path.basename(str(dst)) == "electron":
            state["tries"] += 1
            if state["held"] < 3:
                state["held"] += 1
                raise PermissionError(5, "拒绝访问", src)
        return real(src, dst)
    monkeypatch.setattr(os, "replace", rep)
    stage, _zp = _stage_electron(tmp_path)
    said = []
    assert ri._install_electron(stage, said.append, False) is True
    assert state == {"held": 3, "tries": 4}, state       # 三次被占，第四次成
    assert (env.rt / "electron" / "electron.exe").is_file() and (env.rt / ".electron_ok").is_file()
    assert any("改名被占用" in m for m in said)
    assert [n for n in os.listdir(str(env.rt)) if ".new-" in n or ".old-" in n] == []
    assert not [n for n in os.listdir(str(env.rt)) if n.startswith("pandoc.")]
    assert ri.doc_tool_installed("pandoc") is False


def test_poll_says_whether_a_task_ever_ran_and_how_it_went(client_res, monkeypatch):
    """设置页重开时靠这几个字段决定要不要接回任务：从没跑过（开始时刻为 0）就
    什么都不显示；跑过就说得出是在线还是离线、什么时候结束的。"""
    from src.res import res_api
    # 任务状态是后端进程里的单例：别的用例已经跑过任务。先把与「跑没跑过」有关的
    # 字段复位，测完原样放回去
    keys = ("ts", "mode", "ended_at", "running", "done", "ok", "err", "log", "log_seq",
            "cancelled", "result", "note", "phase", "cur", "cancel", "total", "done_bytes",
            "indeterminate")
    with res_api._lock:
        saved = {k: res_api._state.get(k) for k in keys}
        res_api._state.update(ts=0.0, mode="", ended_at=0.0)
    try:
        j = client_res.get("/api/resources/poll").get_json()
        assert j["ts"] == 0 and j["mode"] == "" and j["ended_at"] == 0
        monkeypatch.setattr(ri, "install_online", lambda kinds, **kw:
                            {"installed": list(kinds), "skipped": [], "errors": {}, "absent": []})
        client_res.post("/api/resources/install", json={"mode": "online", "kinds": ["pandoc"]})
        _wait_install_slot(res_api)
        j = client_res.get("/api/resources/poll").get_json()
        assert j["ts"] > 0 and j["mode"] == "online" and j["done"]
        assert j["ended_at"] >= j["ts"]
    finally:
        with res_api._lock:
            res_api._state.update(saved)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
