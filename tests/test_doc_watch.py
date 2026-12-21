# -*- coding: utf-8 -*-
"""文档监视：AI 生成的文档自动在右侧面板打开（2026-12-04 用户令）。

被测三块：
  1. src/harness/doc_watch.py 的 DocWatch——纯逻辑：候选抽取、文件系统核实（三级时刻：
     这次调用期间落盘的 / 回合内落盘的只看回合候选 / 回合兜底：点名文档切回面板，没点名
     看回合候选再按回合起点扫一次）、目录扫描（家目录不扫）、交付物优先于次要类型
     （图片）、txt / json 一律不自动打开、同一版不重复开、回合边界、串行打开、各项上限。
  2. HarnessSession 的接线——喂事件真的会打开；doc 域不在时整块关闭；结构守卫钉住事件
     循环里的三处调用与回合边界（含变异自检）。
  3. doc 域——doc_tools.open_in_panel 的两种分流、内部通道的 op=open（含「面板里已经
     是这一份且没变则不动」）。

「不打开」的结论每条都带对照：同一套流程在应当打开的条件下确实打开了——「opener
一次没调」本身不是结论，要先证明这条链路会调。

写盘：只在 tmp_path（测试身份下钉在工程内的 .temp）里建文件。不起 CLI、不碰真前端、
不连内部通道（open_in_panel 的 worker 分流把 _bridge 换成记录器，bridge 路由用 Flask
的测试客户端、把等前端回传的那一步换成桩）。

第 8 节例外，是整条链的真实跑法：线程里起一个只听回环临时端口的真实 HTTP 服务器承载
doc 蓝图，「前端」是挂在 AI 流上的一条队列并真实回传——监视线程 → 钩子 → bridge 分流
→ 内部通道 → 等待与回传全是线上那一份代码。不起子进程、不起外部命令、不联网。
"""
import ast
import builtins
import io
import json
import os
import queue
import sys
import threading
import time
import types
import urllib.error
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
# 必须是本文件的第一处 src 导入：app_state 的测试自隔离在导入期把临时目录钉进
# 工程内的 .temp（conftest.py 只设了标记，不触发它）
import src.app_state as _app_state  # noqa: E402,F401
from src.harness import doc_watch as dw  # noqa: E402
from src.harness.session import HarnessSession  # noqa: E402
from src.doc import doc_store as st  # noqa: E402
from src.doc import doc_tools as dt  # noqa: E402
from src.doc.doc_anchor import EXT_KIND, KIND_IMAGE, KIND_TEXT  # noqa: E402
import src.doc.doc_api as api  # noqa: E402

OFFICE = ("pptx", "docx", "pdf", "xlsx")
IMAGES = ("png", "jpg")
BRIDGE = "/api/doc/page/bridge"
OLD = time.time() - 3600          # 一个小时前：怎么算都在容差之外


# ---------------------------------------------------------------------
# 隔离闸门
# ---------------------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    """闸门在 conftest.py：先自检比对函数，再让被测环境自己报告临时目录。"""


@pytest.fixture(scope="module", autouse=True)
def _home_in_sandbox(tmp_path_factory):
    """expanduser 不受测试隔离管（AGENTS.md：隔离管不到的路径，测试自己兜住）：把家目录
    指进沙箱。DocWatch 判「会话目录是不是家目录」取的是 _user_home()，用例各自替换它；
    这里兜的是绕过它的那条路——万一哪处直接 expanduser，读到的也是沙箱里的空目录，
    不是用户真实的 C:\\Users\\<用户>。

    必须与各用例的 tmp_path **平级**（同一个 tmp_<进程号> 之下的兄弟目录）：指到某个
    tmp_path 自己身上，那个用例的会话目录就成了「家目录」，DocWatch 按规矩不扫，
    所有依赖扫描的用例一起失败。"""
    home = tmp_path_factory.mktemp("home")
    mp = pytest.MonkeyPatch()             # 函数级的 monkeypatch 夹具不能给模块级夹具用
    mp.setenv("USERPROFILE", str(home))
    mp.setenv("HOME", str(home))
    try:
        yield home
    finally:
        mp.undo()


def test_the_home_directory_the_tests_see_is_in_the_sandbox(_home_in_sandbox, tmp_path):
    """夹具生效的证据由被测进程（就是本进程）报告：expanduser 落在沙箱里、不在 C 盘、
    就是夹具建的那个目录；而且它与用例的 tmp_path 平级——用例的会话目录不在家目录
    之下，也不是家目录的上级。"""
    home = os.path.realpath(os.path.expanduser("~"))
    assert os.path.normcase(home) == os.path.normcase(os.path.realpath(str(_home_in_sandbox))), home
    assert os.path.isdir(home) and not os.path.normcase(home).startswith("c:"), home
    assert os.path.dirname(str(_home_in_sandbox)) == os.path.dirname(str(tmp_path))
    assert dw._user_home() and os.path.normcase(dw._user_home()) == os.path.normcase(home)


# ---------------------------------------------------------------------
# 夹具与辅助
# ---------------------------------------------------------------------

class Recorder:
    """打开入口的记录器：记下传来的原样路径。result 是 (ok, 说明) 或要抛的异常。"""

    def __init__(self, result=(True, "")):
        self.paths = []
        self.lock = threading.Lock()
        self.result = result

    def __call__(self, path):
        with self.lock:
            self.paths.append(path)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _watch(cwd, rec, **kw):
    # exts 是自动打开认的全部类型，image_exts 是其中图片的那部分（真实接线传的是
    # doc_tools.AUTO_OPEN_EXTS / AUTO_OPEN_IMAGE_EXTS，同一个形状）
    return dw.DocWatch(str(cwd), OFFICE + IMAGES, IMAGES, rec, **kw)


def _write(path, mtime=None, size=1):
    """建一个文件（连带目录），可指定修改时间。"""
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with open(str(path), "wb") as f:
        f.write(b"x" * size)
    if mtime is not None:
        os.utime(str(path), (mtime, mtime))
    return str(path)


def _norm(paths):
    return [os.path.normcase(os.path.abspath(p)) for p in paths]


def _touch(path):
    """改一下内容（修改时间随之变）。

    **再把修改时间显式拨到旧值之后**：Windows 的文件修改时间不是连续的，取自系统时钟的
    离散节拍（实测约 1 毫秒一跳）——两次写入挨得比这近就会拿到一模一样的修改时间
    （实测 4000 轮里 1850 轮）。监视判「同一份、同一版：不重复开」，靠「改一下再靠
    扫描开一次」的用例就间歇失败
    （test_missing_unsupported_and_oversized_files_are_not_opened /
    test_a_file_keeps_one_spelling_for_the_turn，2026-12-04 查到的根因）。显式设时间不受
    节拍限制（对照实测：前拨 5 毫秒读回来就是 5.000 毫秒）。拨的值不早于「现在」——
    用例要的是「回合内刚改的」。"""
    old = os.path.getmtime(str(path))
    with open(str(path), "ab") as f:
        f.write(b"y")
    t = max(time.time(), old + 0.02)
    os.utime(str(path), (t, t))


def _age(path, seconds=30):
    """把修改时间拨回一阵（刚写的文件落在 2 秒容差里，看起来还像新的）。"""
    t = time.time() - seconds
    os.utime(str(path), (t, t))


# ---------------------------------------------------------------------
# 1. 候选抽取（纯文本，不落盘）
# ---------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    # Python 源码里的 r"" 字面量、转义形态、相对路径
    ('prs.save(r"D:\\work\\deck.pptx")', "D:\\work\\deck.pptx"),
    ('OUT = "D:\\\\work\\\\a b.pptx"', "D:\\\\work\\\\a b.pptx"),
    ("open('out/v1.pptx', 'wb')", "out/v1.pptx"),
    ('prs.save("deck.pptx")', "deck.pptx"),
    # Markdown 反引号、含空格的绝对路径、中文文件名
    ("已生成：`out/v2.pptx`", "out/v2.pptx"),
    ("已生成：D:/x/y/方案 v3.docx", "D:/x/y/方案 v3.docx"),
    ("输出在 C:\\Users\\San Zhang\\a b.pptx", "C:\\Users\\San Zhang\\a b.pptx"),
    # 命令行里连着两个盘符路径：取最近的那个，不把前面的吞进来
    ("python D:\\tools\\build.py --out D:\\out\\x.pptx", "D:\\out\\x.pptx"),
    # 等号 / 逗号包着的文件名（CLI 参数、key=value）；相对路径的两种写法
    ("a=x.pptx,y=b.docx", "x.pptx"),
    ("a=x.pptx,y=b.docx", "b.docx"),
    ("python build.py --out=v1.pptx", "v1.pptx"),
    ("../out/a.pdf", "../out/a.pdf"),
    (".\\out\\b.docx", ".\\out\\b.docx"),
    # 家目录与 Git Bash 的盘符形态
    ('OUT = "~/Documents/out/plan.docx"', "~/Documents/out/plan.docx"),
    ("soffice --convert-to pdf --outdir /c/Users/me/out /c/Users/me/deck.pptx", "/c/Users/me/deck.pptx"),
    ("已生成 /d/work/deck-final.pptx", "/d/work/deck-final.pptx"),
    ("file:///D:/x/a.pptx", "D:/x/a.pptx"),          # 本地文件的 URL：指的就是那个文件
    # 自然语言紧贴 ASCII 文件名：去掉前缀的变体也要有（中文文件名分不出前缀，不在这里）
    ("已生成deck.pptx", "deck.pptx"),
    # 大小写不敏感
    ("Saved Deck.PPTX", "Deck.PPTX"),
    # 行首的绝对路径（前面没有别的字符）
    ("D:\\out\\first.pptx 已生成", "D:\\out\\first.pptx"),
])
def test_extraction_shapes(tmp_path, text, expected):
    w = _watch(tmp_path, Recorder())
    assert expected in w._extract([text]), w._extract([text])


@pytest.mark.parametrize("text", [
    "report.pptx.bak",            # 受支持的扩展名后面还挂着别的
    "deck.pptx1",
    "python-pptx",                # 包名
    "import pptx",
    "from pptx.util import Emu",  # pptx.util：点后面不是扩展名
    "https://example.com/a.png",  # URL 路径段：不是本机文件
    "http://127.0.0.1:8000/x.pdf",
    "https://h/c/x.pdf",          # URL 里的 /c/x.pdf 不是 Git Bash 的盘符形态
    "v1.2 notes",                 # 根本没有受支持的扩展名
    "a.zip b.md c.txt",           # 不在这个夹具的自动打开类型里（md 只是不在夹具的类型里）
])
def test_extraction_ignores_non_paths(tmp_path, text):
    w = _watch(tmp_path, Recorder())
    assert w._extract([text]) == [], w._extract([text])


def test_extracted_strings_resolve_to_real_absolute_paths(tmp_path):
    """抽出来的是字符串，还得能落成真路径：源码转义形态折叠、相对路径按会话目录。"""
    w = _watch(tmp_path, Recorder())
    raws = w._extract(['OUT = "D:\\\\work\\\\a b.pptx"', "created out/v1.pptx"])
    assert "D:\\\\work\\\\a b.pptx" in raws and "out/v1.pptx" in raws
    assert w._resolve("D:\\\\work\\\\a b.pptx", None) == [os.path.join("D:\\", "work", "a b.pptx")]
    assert w._resolve("out/v1.pptx", None) == [os.path.join(str(tmp_path), "out", "v1.pptx")]


def test_home_and_git_bash_drive_forms_resolve_but_env_vars_do_not(tmp_path):
    """`~/out/a.pptx` 与 Git Bash 的 `/c/out/a.pptx` 是 AI 文本里的常见写法，要能落成
    真路径。**环境变量不展开**：文本里若出现 %变量%，拼进路径的可能是这个进程的
    密钥，而路径是会进日志的。"""
    w = _watch(tmp_path, Recorder())
    assert w._resolve("~/Documents/out/plan.docx", None) == [
        os.path.normpath(os.path.expanduser("~")) + os.sep + os.path.join("Documents", "out", "plan.docx")]
    assert w._resolve("/c/Users/me/out/x.pdf", None) == [os.path.join("C:\\", "Users", "me", "out", "x.pdf")]
    assert w._resolve("/d/work/deck-final.pptx", None) == [os.path.join("D:\\", "work", "deck-final.pptx")]
    assert w._resolve("deck.pptx", None) == [os.path.join(str(tmp_path), "deck.pptx")]      # 普通相对路径不受影响
    # /tmp、/usr 之类不是「单字母目录」：不当盘符形态。没有盘符的根相对写法在本机不算
    # 绝对路径，按相对路径的拼接规则落到会话所在盘的根下——多半不存在，不会误开
    home = os.path.expanduser("~")
    got = w._resolve("/tmp/x.pdf", None)
    assert got == [os.path.normpath(os.path.join(str(tmp_path), "/tmp/x.pdf"))]
    assert len(got) == 1 and not os.path.exists(got[0]) and home not in got[0]
    assert w._extract(["cd %USERPROFILE% && python build.py --out %TEMP%/a.pptx"]) == ["%TEMP%/a.pptx"]
    got = w._resolve("%TEMP%/a.pptx", None)
    assert got == [os.path.join(str(tmp_path), "%TEMP%", "a.pptx")] and home not in got[0]


def test_extraction_keeps_letter_case_for_display(tmp_path):
    """去重用小写键、打开传原样路径——传小写过去面板标题就是 d:\\...\\deck.pptx。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    doc = _write(tmp_path / "Out" / "Deck.PPTX")
    w.on_tool_use("t1", "Bash", ["python build.py"])
    w.on_tool_result("t1", "ok")
    assert w.wait_idle()
    assert rec.paths == [doc] and doc.endswith("Out\\Deck.PPTX")


def test_extraction_skips_oversized_text(tmp_path, monkeypatch):
    monkeypatch.setattr(dw, "MAX_TEXT", 10)
    w = _watch(tmp_path, Recorder())
    assert w._extract(["x" * 11 + " a.pptx"]) == []          # 超长段整段跳过
    assert w._extract(["xx a.pptx"]) == ["a.pptx"]           # 对照：短的照抽
    assert w._extract([None, 5, "", b"bytes"]) == []         # 不是字符串的不崩


@pytest.mark.parametrize("text", [
    "D:\\a " * 45000 + "end",                       # 几万个盘符开头、没有扩展名
    ("D:\\" + "a" * 700 + " ") * 280,               # 每个起点都要走到上界
    ('"' + "a" * 1200) * 160,                       # 引号起点同理
    "a/b/" * 40000 + "a",                           # 相对路径的段数极多
], ids=["drive_flood", "long_no_space", "quote_flood", "many_segments"])
def test_extraction_stays_fast_on_hostile_lines(tmp_path, text):
    """量词带上界、可含空格的绝对路径以扩展名为锚向前找——之前从盘符向后匹配，
    这些行是平方级（一条超长的压缩 JS 输出就能拖住会话的事件循环）。实测都在
    0.15 秒以内，上限留十倍余量。

    输入都在 MAX_TEXT 以内（再大就整段跳过，测不到抽取本身）：上限收到 256KB 时
    这里同步缩小，别让它们变成空转。"""
    assert len(text) <= dw.MAX_TEXT, "用例输入超过了 MAX_TEXT——整段被跳过，这条用例是空转"
    w = _watch(tmp_path, Recorder())
    t0 = time.perf_counter()
    assert w._extract([text]) == []
    took = time.perf_counter() - t0
    assert took < 1.5, "抽取耗时 %.2f 秒（%d 字符）" % (took, len(text))


@pytest.mark.parametrize("text, expected", [
    ("a.png " * 30000, ["a.png"]),                  # `ls` 出三万个 .png：全是扩展名锚、没有盘符
    ("D:\\a.png " * 22000, ["D:\\a.png"]),          # 同样多的锚，每个前面都有一个盘符起点
], ids=["ext_flood", "ext_and_drive_flood"])
def test_extraction_stays_fast_on_an_extension_flood(tmp_path, text, expected):
    """可含空格的绝对路径以扩展名为锚、向前找最近的盘符起点。原来每个锚各切一段
    600 字符的窗口、各跑一遍 finditer——线性变成锚数 × 窗口，这种一行输出就能把
    会话的事件线程拖住十几秒。现在盘符起点整段只找一遍（找不到就停），每个锚二分。

    输入在 MAX_TEXT 以内（见上）；按长度线性外推，2MB 时这一条约 1.4 秒。"""
    assert len(text) <= dw.MAX_TEXT, "用例输入超过了 MAX_TEXT——整段被跳过，这条用例是空转"
    w = _watch(tmp_path, Recorder())
    t0 = time.perf_counter()
    assert w._extract([text]) == expected
    took = time.perf_counter() - t0
    assert took < 1.0, "扩展名洪水抽取耗时 %.2f 秒（%d 字符）" % (took, len(text))


def test_the_text_limit_bounds_the_worst_case_on_the_event_thread(tmp_path):
    """MAX_TEXT 是「一次抽取最长卡会话事件线程多久」的来源（抽取按长度线性）。原来
    2MB：一条全是扩展名锚的输出要 1.4 秒（2026-12-04 并行会话实测，据此建议收紧）。
    钉在 256KB：以内最坏零点几秒，与目录扫描的预算同量级；以外的整段跳过、不花
    时间、不产生候选——那条输出里的路径由回合候选与目录扫描兜底。"""
    assert dw.MAX_TEXT <= 256_000, ("MAX_TEXT 又涨回去了：%d——事件线程上一次抽取的上限跟着涨"
                                    % dw.MAX_TEXT)
    w = _watch(tmp_path, Recorder())
    unit = len("D:\\a.png ")                             # 9 个字符
    flood = "D:\\a.png " * (dw.MAX_TEXT // unit + 1)     # 刚好超过上限的洪水
    assert len(flood) > dw.MAX_TEXT
    t0 = time.perf_counter()
    assert w._extract([flood]) == []                    # 整段跳过：一个候选都没有
    assert time.perf_counter() - t0 < 0.05
    # 对照：同一种洪水、长度在上限以内——真的扫了、抽出来了
    inside = "D:\\a.png " * (dw.MAX_TEXT // unit - 2)
    assert len(inside) <= dw.MAX_TEXT
    t0 = time.perf_counter()
    assert w._extract([inside]) == ["D:\\a.png"]
    took = time.perf_counter() - t0
    assert 0.005 < took < 0.8, "上限以内的洪水抽取耗时 %.3f 秒" % took


# ---------------------------------------------------------------------
# 2. 文件系统核实：这次调用期间落盘的
# ---------------------------------------------------------------------

def test_absolute_path_in_tool_output_opens(tmp_path):
    rec = Recorder()
    w = _watch(tmp_path, rec)
    w.on_tool_use("t1", "Bash", ["python build.py"])
    doc = _write(tmp_path / "out" / "Deck.pptx")
    w.on_tool_result("t1", "Saved %s" % doc)
    assert w.wait_idle()
    assert rec.paths == [doc]


def test_relative_path_resolves_against_the_session_dir(tmp_path):
    rec = Recorder()
    w = _watch(tmp_path, rec)
    w.on_tool_use("t1", "Bash", ["python build.py"])
    doc = _write(tmp_path / "out" / "v1.pptx")
    w.on_tool_result("t1", "created out/v1.pptx")
    assert w.wait_idle()
    assert rec.paths == [doc]


def test_candidates_from_the_tool_input_count_too(tmp_path):
    """Bash 命令里写着输出路径（heredoc 脚本），返回里一个字不提。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    cmd = "python - <<'EOF'\nopen('Out.pptx', 'wb')\nEOF"
    w.on_tool_use("t1", "Bash", [cmd, "生成第一版"])
    doc = _write(tmp_path / "Out.pptx")
    w.on_tool_result("t1", "")
    assert w.wait_idle()
    assert rec.paths == [doc]


def test_directory_scan_finds_output_whose_name_never_appears(tmp_path):
    """`soffice --convert-to pdf a.pptx` 的产物名在命令行里根本不出现——只能扫。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    _write(tmp_path / "out" / "a.pptx", mtime=OLD)             # 源文件是旧的
    w.on_tool_use("b1", "Bash", ["soffice --convert-to pdf --outdir out out/a.pptx"])
    pdf = _write(tmp_path / "out" / "a.pdf")
    w.on_tool_result("b1", "convert ... ok")
    assert w.wait_idle()
    assert rec.paths == [pdf]


def test_scan_reaches_first_level_subdirectories_but_not_deeper_or_hidden(tmp_path):
    rec = Recorder()
    w = _watch(tmp_path, rec)
    found_ok = [_write(tmp_path / "top.pptx"), _write(tmp_path / "sub" / "in_sub.docx")]
    deep = _write(tmp_path / "sub" / "deep" / "too_deep.pdf")
    hidden = _write(tmp_path / ".cache" / "hidden.xlsx")
    skip = _write(tmp_path / "node_modules" / "dep.pptx")     # 一级子目录：挡住它的只能是「不进的目录」
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "done")
    assert w.wait_idle()
    assert len(rec.paths) == 1 and _norm(rec.paths)[0] in _norm(found_ok)
    assert deep not in rec.paths and hidden not in rec.paths and skip not in rec.paths
    # 扫描本身的结果恰好是那两个（开的是其中最新的一个；另一个还没轮到）
    assert set(_norm(p for p, _m in w._scan(w._turn_t0))) == set(_norm(found_ok))
    # 对照：上面被挡在外面的三个确实存在、类型也支持——挡住它们的是「扫不进去」
    for p in (deep, hidden, skip):
        assert os.path.isfile(p) and os.path.splitext(p)[1].lstrip(".") in OFFICE


def test_scan_skips_lock_files_hidden_files_and_build_output(tmp_path):
    """不是 AI 产物的三类：Office 打开文档时放的锁文件（比正文件还新）、带隐藏属性的
    文件、构建输出目录（`npm run build` 出来的图标截图）。对照：同一次扫描里正常
    的产物照常找到。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    keep = _write(tmp_path / "out" / "deck.pptx")
    lock = _write(tmp_path / "out" / "~$deck.pptx")
    dist = [_write(tmp_path / "dist" / n) for n in ("logo.svg", "shot.png", "cover.jpg")]
    sneaky = _write(tmp_path / "out" / "sneaky.pdf")
    import ctypes
    assert ctypes.windll.kernel32.SetFileAttributesW(sneaky, 0x2)         # 隐藏属性
    try:
        found = _norm(p for p, _m in w._scan(w._turn_t0))
        assert found == [os.path.normcase(os.path.abspath(keep))]
        for p in [lock, sneaky] + dist:
            assert os.path.isfile(p) and os.path.normcase(os.path.abspath(p)) not in found
        w.on_tool_use("b1", "Bash", ["build"])
        w.on_tool_result("b1", "done")
        assert w.wait_idle() and rec.paths == [keep]
    finally:
        ctypes.windll.kernel32.SetFileAttributesW(sneaky, 0x80)            # 还原：不给清理添麻烦


def test_the_home_directory_is_never_scanned(tmp_path, monkeypatch):
    """新建会话不选项目时工作目录就是用户主目录：扫它等于盯着桌面 / 文档 / 下载——
    用户自己存的、浏览器刚下载的一份文件会被当成 AI 的产物打开。会话目录是主目录
    （或是它的上级）就不扫；文本候选那几级照常。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(dw, "_user_home", lambda: os.path.normcase(str(home)))
    rec = Recorder()
    w = dw.DocWatch(str(home), OFFICE + IMAGES, IMAGES, rec)
    assert w._enabled                                   # 没有整块关闭：只是不扫
    _write(home / "Desktop" / "report.docx")
    _write(home / "a.xlsx")
    assert w._scan(w._turn_t0) == []
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "done")
    assert w.wait_idle() and rec.paths == []
    named = _write(home / "out" / "deck.pptx")
    w.on_tool_use("b2", "Bash", ["python build.py --out out/deck.pptx"])
    w.on_tool_result("b2", "saved out/deck.pptx")
    assert w.wait_idle() and rec.paths == [named]       # 对照：文本里给了路径照常开
    above = dw.DocWatch(str(tmp_path), OFFICE + IMAGES, IMAGES, Recorder())   # 主目录的上级
    _write(home / "Downloads" / "x.pdf")
    assert above._scan(above._turn_t0) == []
    other = tmp_path / "elsewhere"
    other.mkdir()
    _write(other / "y.pdf")
    assert len(dw.DocWatch(str(other), OFFICE + IMAGES, IMAGES, Recorder())._scan(0)) == 1   # 别处照扫


def test_an_unknown_home_directory_also_means_no_directory_scan(tmp_path, monkeypatch):
    """取不到用户主目录（expanduser 失败）时同样不扫：「会话目录是不是家目录」这条
    判定的前提是知道家在哪，不知道就等于不设防。宁可少开——文本里点了名的路径照常开。"""
    monkeypatch.setattr(dw, "_user_home", lambda: None)
    rec = Recorder()
    w = _watch(tmp_path, rec)
    assert w._enabled and w._home is None                  # 没有整块关闭：只是不扫
    _write(tmp_path / "a.xlsx")
    assert w._scan(0) == []                               # 传 0：不管回合起点，也不扫
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "done")
    assert w.wait_idle() and rec.paths == []
    named = _write(tmp_path / "out" / "deck.pptx")
    w.on_tool_use("b2", "Bash", ["python build.py --out out/deck.pptx"])
    w.on_tool_result("b2", "saved out/deck.pptx")
    assert w.wait_idle() and rec.paths == [named]         # 对照：点名照常开
    # 对照的对照：同一个目录，知道家在哪（而它不在会话目录之下、也不是它的上级）就照扫
    monkeypatch.setattr(dw, "_user_home", lambda: os.path.normcase(str(tmp_path.parent / "nowhere-home")))
    assert len(dw.DocWatch(str(tmp_path), OFFICE + IMAGES, IMAGES, Recorder())._scan(0)) == 2


def test_old_files_are_not_opened(tmp_path):
    """工具开始之前就在的文件不算「刚生成的」——AI 读一份旧文档时不能把它顶开。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    old = _write(tmp_path / "old.pptx", mtime=OLD)
    w.on_tool_use("b1", "Bash", ["cat old.pptx > nul"])
    w.on_tool_result("b1", "old.pptx")
    assert w.wait_idle()
    assert rec.paths == []
    # 对照：同一套流程换成刚写的文件就开（夹具用写盘类的命令：只读命令的输出不算产出，
    # 见下面「只读的调用」一组）
    new = _write(tmp_path / "new.pptx")
    w.on_tool_use("b2", "Bash", ["build"])
    w.on_tool_result("b2", "old.pptx new.pptx")
    assert w.wait_idle()
    assert rec.paths == [new] and os.path.isfile(old)


def test_mtime_tolerance_is_two_seconds_each_way(tmp_path):
    """容差两头都钉：FAT 卷的 2 秒精度之内算，之外不算。上界不钉紧的话，容差被改成
    20 秒也不会红——用户 20 秒前自己存的文件就成了「AI 刚生成的」。"""
    clock = [time.time()]
    w = _watch(tmp_path, Recorder(), now=lambda: clock[0])
    t0 = clock[0]
    assert dw.MTIME_EPS == 2.0
    assert w._mtime(_write(tmp_path / "within.pptx", mtime=t0 - 1.5)) >= t0 - 1.5
    assert w._fresh([dw.Cand("within.pptx", None)], t0)          # 早 1.5 秒：在容差内
    _write(tmp_path / "edge.pptx", mtime=t0 - 1.9)
    assert w._fresh([dw.Cand("edge.pptx", None)], t0)            # 早 1.9 秒：仍在容差内
    _write(tmp_path / "beyond.pptx", mtime=t0 - 3)
    assert not w._fresh([dw.Cand("beyond.pptx", None)], t0)       # 早 3 秒：不算
    _write(tmp_path / "later.pptx", mtime=t0 + 30)
    assert w._fresh([dw.Cand("later.pptx", None)], t0)           # 晚于起点：算（时钟略慢的盘）


def test_size_limit_matches_the_panel(tmp_path):
    """监视放行的文件面板得收得下：两边的上限是同一个数，面板改小了这里要跟着红。"""
    assert dw.MAX_BYTES == st.MAX_FILE_BYTES


def test_scan_stops_at_its_budget(tmp_path, monkeypatch):
    """扫描跑在会话的事件线程上，限时必须有牙：预算为零时一个文件都不看（对照：
    正常预算下全都看得到）。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    made = [_write(tmp_path / ("f%d.pptx" % i)) for i in range(20)]
    assert len(w._scan(0)) == len(made)
    monkeypatch.setattr(dw, "SCAN_BUDGET", 0.0)
    assert w._scan(0) == []


def test_missing_unsupported_and_oversized_files_are_not_opened(tmp_path, monkeypatch):
    rec = Recorder()
    w = _watch(tmp_path, rec)
    monkeypatch.setattr(dw, "MAX_BYTES", 10)
    _write(tmp_path / "out" / "a.zip")
    _write(tmp_path / "out" / "notes.md")
    big = _write(tmp_path / "out" / "big.pptx", size=100)
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "out/a.zip out/notes.md out/big.pptx out/nope.pptx")
    assert w.wait_idle()
    assert rec.paths == []
    w.on_tool_use("b1b", "Bash", ["build"])
    _touch(big)
    w.on_tool_result("b1b", "done")                # 文本里没有路径：靠扫描——扫描也查体积
    assert w.wait_idle()
    assert rec.paths == []
    # 对照：体积上限恢复之后，同一个文件文本里给了路径、没给路径（扫描）都开
    monkeypatch.setattr(dw, "MAX_BYTES", 100 * 1024 * 1024)
    w.on_tool_use("b2", "Bash", ["build"])
    w.on_tool_result("b2", "out/big.pptx")
    assert w.wait_idle()
    assert rec.paths == [big]
    w.on_tool_use("b3", "Bash", ["build"])
    _touch(big)
    w.on_tool_result("b3", "done")
    assert w.wait_idle()
    assert rec.paths == [big, big]


def test_network_paths_and_device_names_are_never_touched(tmp_path, monkeypatch):
    """`os.path.isfile` 对 UNC 会去连 SMB、对 CON 这类设备名会打开设备——访问前就得挡。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    unc = "\\\\srv\\share\\a.pptx"
    assert unc in w._extract(['"%s"' % unc])          # 对照：候选确实抽到了
    assert w._resolve(unc, None) == []
    assert w._resolve("//srv/share/b.pptx", None) == []
    assert w._resolve("NUL.pptx", None) == [] and w._resolve("con.docx", None) == []
    assert w._resolve("ok\\CON.pptx", None) == []              # 文件名是设备名
    assert w._resolve("ok\\CON\\a.pptx", None) == []           # 中间组件是设备名：也不碰
    assert w._resolve("ok\\console\\a.pptx", None)             # 对照：只是长得像的不误伤
    assert w._resolve("D:\\out\\a.pptx", None) == ["D:\\out\\a.pptx"]   # 盘符冒号不是设备名
    stated = []
    real = os.path.isfile
    monkeypatch.setattr(os.path, "isfile", lambda p: stated.append(p) or real(p))
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", '"%s" "//srv/share/b.pptx" NUL.pptx' % unc)
    assert w.wait_idle()
    assert rec.paths == []
    assert not any(os.path.normcase(p).startswith("\\\\") for p in stated), stated
    assert not any(os.path.basename(os.path.normcase(p)).startswith("nul.") for p in stated)
    local = _write(tmp_path / "local.pptx")
    w.on_tool_result("b2", '"%s"' % local)
    assert w.wait_idle()
    assert os.path.normcase(local) in _norm(stated) and rec.paths == [local]   # 对照


def test_mixed_separator_unc_is_never_touched(tmp_path):
    r"""`_net` 的字面前缀看不出来的 UNC：`/\srv\share\a.pptx`、`\/srv/share/a.pptx`——Windows
    一样认，normpath 之后就是 UNC，os.path.isfile 会去连 SMB（doc_store.validate_path 的
    老教训）。映射的网络盘另有用例：那是照常核实的，只是不占着事件线程。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    mixed = "/\\srv\\share\\a.pptx"
    assert mixed in w._extract(['"%s"' % mixed])        # 对照：候选确实抽到了
    assert w._resolve(mixed, None) == []
    assert w._resolve("\\/srv/share/a.pptx", None) == []
    assert dw._remote_drive("deck.pptx") is False and dw._remote_drive("out/a.png") is False
    assert dw._remote_drive("C:relative.pptx") is False  # 盘符相对路径：没有分隔符，不算


def _fake_drive(monkeypatch, letter="Z"):
    """把一个盘符当成映射的网络盘（DRIVE_REMOTE）。本机未必有映射盘，测试也不许去映射
    一个：换成判定的函数。"""
    pre = letter + ":"
    monkeypatch.setattr(dw, "_remote_drive", lambda p: str(p).upper().startswith(pre))
    return pre


def test_net_place_groups_paths_by_location(tmp_path, monkeypatch):
    """同一个网络位置上的访问一起等、超时了一起记：映射盘按盘符，UNC 按共享根，本地路径没有。"""
    _fake_drive(monkeypatch)
    assert dw._net_place("Z:\\out\\a.pptx") == "z:\\"
    assert dw._net_place("z:/x/y.docx") == "z:\\"
    assert dw._net_place("\\\\Srv\\Share\\x\\a.pptx") == "\\\\srv\\share"
    assert dw._net_place(str(tmp_path / "a.pptx")) is None
    assert dw._net_place("deck.pptx") is None and dw._net_place(None) is None


def test_a_document_on_a_mapped_drive_is_opened_and_stated_off_the_event_thread(tmp_path, monkeypatch):
    r"""映射的网络盘（盘符形态）照常核实、照常打开（用户令「无条件在旁边使用AI文件打开让
    用户看到」——项目常就放在网络盘上，整个关掉等于那儿永远不自动打开）。stat 放在后台线程
    里：盘符断了它会等满一轮 SMB 超时，而核实跑在会话的事件线程上。本地盘的还是当场做。"""
    _fake_drive(monkeypatch)
    rec = Recorder()
    w = _watch(tmp_path, rec)
    deck = "Z:\\out\\deck.pptx"
    assert w._resolve(deck, None) == [deck]                 # 对照：不再当成不碰的网络路径
    stated, real = [], w._mtime

    def mtime(path):
        low = os.path.normcase(path)
        stated.append((low, threading.current_thread().name))
        return time.time() if low.startswith("z:") else real(path)
    monkeypatch.setattr(w, "_mtime", mtime)
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", '"%s"' % deck)
    assert w.wait_idle()
    assert rec.paths == [deck]
    assert [t for p, t in stated if p == os.path.normcase(deck)] == ["doc-watch-net"], stated
    local = _write(tmp_path / "local.pptx")
    w.on_tool_result("b2", '"%s"' % local)
    assert w.wait_idle()
    assert rec.paths == [deck, local]                      # 对照：本地盘的照常
    assert [t for p, t in stated if p == os.path.normcase(local)] == [threading.current_thread().name]


def test_a_working_directory_on_a_mapped_drive_is_watched(tmp_path, monkeypatch):
    """会话目录在映射盘上：监视不再整块关闭；目录扫描也放到后台线程里做。命令行里没有
    产物路径（soffice --convert-to …），只有目录扫描能发现它。"""
    _fake_drive(monkeypatch)
    monkeypatch.setattr(dw, "_user_home", lambda: os.path.normcase(str(tmp_path.parent / "nowhere-home")))
    rec = Recorder()
    w = dw.DocWatch("Z:\\proj", OFFICE + IMAGES, IMAGES, rec)
    assert w._enabled                                   # 对照：以前这里是整块关闭
    threads, deck = [], "Z:\\proj\\deck.pptx"

    def scan(since):
        threads.append(threading.current_thread().name)
        return [(deck, time.time())]
    monkeypatch.setattr(w, "_scan_dir", scan)
    w.on_tool_use("b1", "Bash", ["soffice --convert-to pdf a.pptx"])
    w.on_tool_result("b1", "convert done")
    assert w.wait_idle()
    assert rec.paths == [deck] and threads == ["doc-watch-net"], threads


def test_a_hanging_network_location_is_abandoned_without_holding_the_event_thread(tmp_path, monkeypatch):
    """盘符断了：stat 会卡到 SMB 超时。事件线程只等一小会儿就放手，这一级算没核实到，并给
    那个位置记一笔——一阵子内再来的候选不等、也不再去碰它。别的盘上的照常。"""
    _fake_drive(monkeypatch)
    clock = [1000.0]
    rec = Recorder()
    w = _watch(tmp_path, rec, now=lambda: clock[0])
    w._net_wait = 0.05
    stated, real = [], w._mtime

    def mtime(path):
        low = os.path.normcase(path)
        stated.append((low, threading.current_thread().name))
        if low.startswith("z:"):
            time.sleep(1.0)                  # 模拟断开的盘符：这一下要等很久才返回
            return None
        return real(path)
    monkeypatch.setattr(w, "_mtime", mtime)
    deck = "Z:\\out\\deck.pptx"
    w.on_tool_use("b1", "Bash", ["build"])
    z_calls = lambda: sum(1 for p, _t in stated if p.startswith("z:"))    # noqa: E731
    t0 = time.perf_counter()
    w.on_tool_result("b1", '"%s"' % deck)
    took = time.perf_counter() - t0
    assert took < 0.6, "事件线程被占住了 %.2f 秒" % took   # 慢机器上线程起停也远到不了卡住的那 1 秒
    assert w._net_down("z:\\") and rec.paths == []
    assert [t for p, t in stated if p.startswith("z:")] == ["doc-watch-net"]
    # 对照：不是这条链路本来就打不开——同一个位置应答的时候它是开的（上面那条用例）
    t0 = time.perf_counter()
    w.on_tool_result("b2", '"%s"' % deck)            # 还在熔断里：不等
    assert time.perf_counter() - t0 < 0.02 and z_calls() == 1, "熔断里还去碰了"
    w.on_result_text("已生成 %s" % deck)             # 回合兜底的点名同理
    assert z_calls() == 1
    local = _write(tmp_path / "local.pptx")
    w.on_tool_result("b3", '"%s" "%s"' % (deck, local))
    assert w.wait_idle() and rec.paths == [local]     # 同一条结果里本地盘的照常开
    assert w._net_down("z:\\") and z_calls() == 1


def test_backoff_grows_while_a_network_location_keeps_hanging_and_clears_once_it_answers(
        tmp_path, monkeypatch):
    """连续超时：2 秒、10 秒、60 秒内不再去碰；到点了再试；应答一次就清零，下次从头数。"""
    _fake_drive(monkeypatch)
    clock = [1000.0]
    w = _watch(tmp_path, Recorder(), now=lambda: clock[0])
    w._net_wait = 0.25
    hanging, tries, real = [True], [], w._mtime

    def mtime(path):
        if not os.path.normcase(path).startswith("z:"):
            return real(path)
        tries.append(clock[0])
        if hanging[0]:
            time.sleep(1.0)
        return None if hanging[0] else 1234.0
    monkeypatch.setattr(w, "_mtime", mtime)
    deck = "Z:\\out\\deck.pptx"

    def ping():
        w.on_tool_result("n", '"%s"' % deck)
        return len(tries)

    assert ping() == 1 and w._net_down("z:\\")             # 第 1 次：卡 → 2 秒
    clock[0] += 1.0
    assert ping() == 1                                    # 还没到点：不碰
    clock[0] += 1.5
    assert ping() == 2 and w._net_bad["z:\\"][0] == 2     # 到点了再试，又卡 → 10 秒
    clock[0] += 5.0
    assert ping() == 2
    clock[0] += 5.5
    assert ping() == 3 and w._net_bad["z:\\"][0] == 3     # → 60 秒
    clock[0] += 30.0
    assert ping() == 3
    clock[0] += 30.5
    hanging[0] = False
    assert ping() == 4 and w._net_bad == {}               # 应答了：记录清零
    hanging[0] = True
    assert ping() == 5 and w._net_bad["z:\\"][0] == 1     # 再卡：从第一档重新数
    clock[0] += 2.5
    assert ping() == 6


def test_a_hanging_scan_of_a_network_working_directory_is_abandoned_too(tmp_path, monkeypatch):
    """会话目录在映射盘上、盘符断了：列目录同样会卡，同样只等一小会儿。"""
    _fake_drive(monkeypatch)
    monkeypatch.setattr(dw, "_user_home", lambda: os.path.normcase(str(tmp_path.parent / "nowhere-home")))
    clock = [1000.0]
    rec = Recorder()
    w = dw.DocWatch("Z:\\proj", OFFICE + IMAGES, IMAGES, rec, now=lambda: clock[0])
    w._net_wait = 0.05
    calls = []

    def scan(since):
        calls.append(threading.current_thread().name)
        time.sleep(1.0)
        return []
    monkeypatch.setattr(w, "_scan_dir", scan)
    w.on_tool_use("b1", "Bash", ["build"])
    t0 = time.perf_counter()
    w.on_tool_result("b1", "done")
    assert time.perf_counter() - t0 < 0.6 and calls == ["doc-watch-net"]
    assert w._net_down("z:\\") and rec.paths == []
    w.on_result_text("done")                               # 回合兜底的扫描也在熔断里：不再去列
    assert len(calls) == 1


def test_mapped_drive_lookup_matches_windows(tmp_path):
    """_remote_drive 真的去问系统：本机系统盘不是远程盘。只认「盘符 + 分隔符」开头。"""
    import ctypes
    sysroot = os.environ.get("SystemDrive", "C:") + "\\"
    assert ctypes.windll.kernel32.GetDriveTypeW(sysroot) != 4       # 前提：系统盘不是 DRIVE_REMOTE
    assert dw._remote_drive(sysroot + "out\\a.pptx") is False


# ---------------------------------------------------------------------
# 3. 文件系统核实：本回合内落盘的（后台任务）与回合兜底
# ---------------------------------------------------------------------

def _background_run(w, tmp_path, clock):
    """后台 Bash：启动即返回，文档之后才落盘；时钟拨过容差，让「按调用起点」的
    那一级明确看不到它。"""
    T = clock[0]
    w.on_tool_use("b1", "Bash", ["python build.py"])
    w.on_tool_result("b1", "Background task started")
    clock[0] = T + 10


def test_later_tool_results_pick_up_background_output_whose_path_was_in_a_script(tmp_path):
    clock = [time.time()]
    rec = Recorder()
    w = _watch(tmp_path, rec, now=lambda: clock[0])
    scripts = tmp_path / "tools" / "scripts"          # 三级目录：目录扫描进不去
    w.on_tool_use("w1", "Write", [str(scripts / "build.py"), 'OUT = "build/late.pptx"\n'],
                  script_dir=str(scripts))
    _background_run(w, tmp_path, clock)
    doc = _write(scripts / "build" / "late.pptx", mtime=clock[0] - 9.5)   # b1 之后、b2 之前落盘
    w.on_tool_use("b2", "Read", [str(tmp_path / "notes.txt")])
    w.on_tool_result("b2", "hello")
    assert w.wait_idle()
    assert rec.paths == [doc]                         # 按脚本所在目录解析的


def test_a_relative_output_in_a_deep_script_dir_is_verified_before_the_directory_scan(tmp_path):
    """写文件类工具的正文里点名了相对脚本目录的产物，工具返回时它已经落盘：**先**按
    「这次调用的输入 + 脚本所在目录」核实到它，轮不到目录扫描。在飞表里的候选原先
    没带脚本目录，只按会话目录解析、找不到——于是退到扫描：扫描只进一级子目录，
    进不去这个三层下的脚本目录，却在会话根下撞见同时落盘的截图，打开它、就此返回，
    回合候选那一级走不到。脚本产物不开，面板停在截图上。"""
    clock = [time.time()]
    rec = Recorder()
    w = _watch(tmp_path, rec, now=lambda: clock[0])
    scripts = tmp_path / "tools" / "scripts"          # 三级目录：目录扫描进不去
    w.on_tool_use("w1", "Write", {"file_path": "tools/scripts/build.py",
                                  "content": 'OUT = "build/late.pptx"\n'},
                  script_dir="tools/scripts")
    out = _write(scripts / "build" / "late.pptx")     # 这次调用期间就落盘了
    shot = _write(tmp_path / "shot.png")              # 同一时刻会话根下还落了一张图：扫描只看得到它
    w.on_tool_result("w1", "ok")
    assert w.wait_idle()
    assert rec.paths == [out]                         # 开的是脚本里点名的那一份，不是截图


def test_later_tool_results_pick_up_background_output_whose_path_was_in_the_command(tmp_path):
    clock = [time.time()]
    rec = Recorder()
    w = _watch(tmp_path, rec, now=lambda: clock[0])
    w.on_tool_use("b1", "Bash", ["python - <<'EOF'\nopen('Out.pptx', 'wb')\nEOF",
                                 "run_in_background"]),
    w.on_tool_result("b1", "Background task started")
    clock[0] += 10
    doc = _write(tmp_path / "Out.pptx", mtime=clock[0] - 9.5)
    w.on_tool_use("b2", "Read", [str(tmp_path / "notes.txt")])
    w.on_tool_result("b2", "hello")
    assert w.wait_idle()
    assert rec.paths == [doc]


def test_second_level_does_not_scan_and_the_turn_end_does(tmp_path):
    """文本里一个路径都没有的后台任务：之后的工具返回**不**扫目录（那会把用户自己
    存的文档也算进来），回合结束时才按回合起点扫一次。"""
    clock = [time.time()]
    rec = Recorder()
    w = _watch(tmp_path, rec, now=lambda: clock[0])
    _background_run(w, tmp_path, clock)
    doc = _write(tmp_path / "late.pptx", mtime=clock[0] - 9.5)
    w.on_tool_use("b2", "Read", [str(tmp_path / "notes.txt")])
    w.on_tool_result("b2", "hello")
    assert w.wait_idle()
    assert rec.paths == []
    w.on_result_text("任务已在后台运行")              # 回合兜底
    assert w.wait_idle()
    assert rec.paths == [doc]


def test_final_reply_is_the_fallback(tmp_path):
    """产物在二级目录、任何文本里都没给路径：工具返回时抽不到也扫不到，最终回复
    给出绝对路径才补开。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    deep = tmp_path / "out" / "deep" / "a.pptx"
    w.on_tool_use("b1", "Bash", ["python build.py"])
    _write(deep)
    w.on_tool_result("b1", "done")
    assert w.wait_idle()
    assert rec.paths == []
    w.on_result_text("已生成：%s" % deep)
    assert w.wait_idle()
    assert rec.paths == [str(deep)]


def test_final_reply_only_opens_what_this_turn_actually_produced(tmp_path):
    rec = Recorder()
    w = _watch(tmp_path, rec)
    old = _write(tmp_path / "old.pptx", mtime=OLD)
    w.on_result_text("参考了 %s" % old)
    assert w.wait_idle()
    assert rec.paths == []
    w.on_tool_use("b1", "Bash", ["build"])
    new = _write(tmp_path / "new.pptx")
    w.on_tool_result("b1", "done")
    assert w.wait_idle()
    w.on_result_text("已生成 %s" % new)
    assert w.wait_idle()
    assert rec.paths == [new]                        # 同一版：兜底不再开一次


def test_result_for_a_call_the_watch_never_saw_does_not_scan(tmp_path):
    rec = Recorder()
    w = _watch(tmp_path, rec)
    doc = _write(tmp_path / "new.pptx")
    w.on_tool_result("never-seen", "")
    assert w.wait_idle()
    assert rec.paths == []
    w.on_tool_result("never-seen", "new.pptx")      # 对照：文本里给了路径就开
    assert w.wait_idle()
    assert rec.paths == [doc]


def test_final_reply_brings_the_named_deliverable_back(tmp_path):
    """质检链的收尾：存盘 → 转质检 PDF（面板切到 PDF）→ 清掉中间物 → 回复点名交付物。
    最后一步没有新文件落盘，回合兜底得把面板切回交付物。时钟注入：交付物在回合内、
    但明确早于转 PDF 那次调用（否则它会被算成「这次调用期间落盘的」而混进来）。"""
    clock = [time.time()]
    rec = Recorder()
    w = _watch(tmp_path, rec, now=lambda: clock[0])
    deck = _write(tmp_path / "deck.pptx", mtime=clock[0] + 0.5)
    w.on_tool_use("b1", "Bash", ["python build.py"])
    w.on_tool_result("b1", "deck.pptx")
    assert w.wait_idle() and rec.paths == [deck]
    clock[0] += 10
    qa = _write(tmp_path / "out" / "deck.pdf", mtime=clock[0] + 0.5)
    w.on_tool_use("b2", "Bash", ["soffice --convert-to pdf --outdir out deck.pptx"])
    w.on_tool_result("b2", "convert deck.pptx -> out/deck.pdf")
    assert w.wait_idle() and rec.paths == [deck, qa]  # 面板被质检 PDF 顶走了
    os.remove(qa)                                     # 中间物照技能要求清掉
    w.on_result_text("演示文稿已完成：%s" % deck)
    assert w.wait_idle() and rec.paths == [deck, qa, deck]


def test_final_reply_does_not_disturb_the_panel_when_it_already_shows_the_deliverable(tmp_path):
    """回合中途没被别的文档顶走：回复点名它也不再排一次（用户自己切到别处去看时
    不该被拽回来）。对照：被顶走过才切回。"""
    clock = [time.time()]
    rec = Recorder()
    w = _watch(tmp_path, rec, now=lambda: clock[0])
    deck = _write(tmp_path / "deck.pptx", mtime=clock[0] + 0.5)
    w.on_tool_use("b1", "Bash", ["python build.py"])
    w.on_tool_result("b1", "deck.pptx")
    assert w.wait_idle() and rec.paths == [deck]
    w.on_result_text("演示文稿已完成：%s" % deck)
    assert w.wait_idle() and rec.paths == [deck]


def test_final_reply_catches_a_new_version_across_turns(tmp_path):
    """上一回合最后开的是 deck 的旧版；这一回合它改了版、却没被中途核实到（后台
    落盘、返回里没有路径），回复点名它——要补开新版。「面板里就是它」认的是路径
    加版本：只比路径的话，新版会被当成「已开过」漏掉。"""
    clock = [time.time()]
    rec = Recorder()
    w = _watch(tmp_path, rec, now=lambda: clock[0])
    deck = _write(tmp_path / "deck.pptx", mtime=clock[0] + 0.5)
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "deck.pptx")
    assert w.wait_idle() and rec.paths == [deck]
    w.on_result_text("第一版好了：%s" % deck)
    assert w.wait_idle() and len(rec.paths) == 1
    clock[0] += 100
    w.on_boundary()                                   # 用户：继续改
    _write(deck, mtime=clock[0] + 0.5)                # 改了版；没有任何事件核实到它
    w.on_result_text("改好了：%s" % deck)
    assert w.wait_idle() and rec.paths == [deck, deck]
    w.on_result_text("改好了：%s" % deck)              # 同一版：不再排
    assert w.wait_idle() and len(rec.paths) == 2


def test_final_reply_opens_an_image_when_it_is_the_only_thing_named(tmp_path):
    """回复只点名了图片：交付物就是它——本回合已有办公文档落盘，也照样切过来
    （「先做一份 PPT，再出一张海报 / 架构图」）。中途的那一步是对照：路径不在任何
    文本里时图片照旧不切走文档，放开它的只有「回复点名」这一步。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    deck = _write(tmp_path / "deck.pptx")
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "deck.pptx")
    assert w.wait_idle() and rec.paths == [deck]
    poster = _write(tmp_path / "poster.png")
    w.on_tool_result("b1", "")
    assert w.wait_idle() and rec.paths == [deck]
    w.on_result_text("架构图已生成：%s" % poster)
    assert w.wait_idle() and rec.paths == [deck, poster]


def test_final_reply_keeps_the_document_when_images_are_named_alongside(tmp_path):
    """文档和图片一起点名（预览图 + 演示文稿）：文档优先，更新的图片不抢面板。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    deck = _write(tmp_path / "deck.pptx")
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "deck.pptx")
    assert w.wait_idle() and rec.paths == [deck]
    png = _write(tmp_path / "slide-1.png")              # 比文档新
    w.on_result_text("预览：%s；演示文稿：%s" % (png, deck))
    assert w.wait_idle() and rec.paths == [deck] and os.path.isfile(png)


# ---------------------------------------------------------------------
# 4. 只留一份：交付物优先于次要类型（图片）、同一版不重复开
# ---------------------------------------------------------------------

def test_image_opens_when_no_office_document_was_made_this_turn(tmp_path):
    rec = Recorder()
    w = _watch(tmp_path, rec)
    png = _write(tmp_path / "slide-1.png")
    w.on_tool_use("b1", "Bash", ["soffice --convert-to png a.pptx"])
    w.on_tool_result("b1", "slide-1.png")
    assert w.wait_idle()
    assert rec.paths == [png]


@pytest.mark.parametrize("first, second", [("slide-1.png", "deck.pptx"), ("deck.pptx", "slide-1.png")])
def test_office_document_wins_over_images_found_together(tmp_path, first, second):
    """同一次返回里图片与办公文档都有：开办公文档，不管谁更新。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    _write(tmp_path / first)
    time.sleep(0.02)
    _write(tmp_path / second)
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "%s %s" % (first, second))
    assert w.wait_idle()
    assert rec.paths == [str(tmp_path / "deck.pptx")]


def test_images_do_not_take_the_panel_over_after_an_office_document(tmp_path):
    """一份 PPT 做完，质检渲染出几张图——面板得停在 PPT 上，不能停在最后一张质检图。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    deck = _write(tmp_path / "deck.pptx")
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "deck.pptx")
    assert w.wait_idle()
    png = _write(tmp_path / "slide-1.png")
    w.on_tool_use("b2", "Bash", ["soffice --convert-to png deck.pptx"])
    w.on_tool_result("b2", "slide-1.png")
    assert w.wait_idle()
    assert rec.paths == [deck] and os.path.isfile(png)
    _touch(deck)                                    # 对照：PPT 出了新一版 → 开
    w.on_tool_use("b3", "Bash", ["build"])
    w.on_tool_result("b3", "done")
    assert w.wait_idle()
    assert rec.paths == [deck, deck]


def test_office_document_replaces_an_image(tmp_path):
    rec = Recorder()
    w = _watch(tmp_path, rec)
    png = _write(tmp_path / "slide-1.png")
    w.on_tool_use("b1", "Bash", ["render"])
    w.on_tool_result("b1", "slide-1.png")
    deck = _write(tmp_path / "deck.pptx")
    w.on_tool_use("b2", "Bash", ["build"])
    w.on_tool_result("b2", "deck.pptx")
    assert w.wait_idle()
    assert rec.paths == [png, deck]


def test_a_new_image_replaces_the_previous_one(tmp_path):
    """只有图片的回合（画图、出图表）：后一张换掉前一张，面板始终是最新那份。
    「本回合已有办公文档」那一位只能由办公文档置上——图片自己去置的话，第一张
    图之后后面的图就全不显示了。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    a = _write(tmp_path / "v1.png")
    w.on_tool_use("b1", "Bash", ["plot"])
    w.on_tool_result("b1", "v1.png")
    assert w.wait_idle() and rec.paths == [a]
    time.sleep(0.02)
    b = _write(tmp_path / "v2.png")
    w.on_tool_use("b2", "Bash", ["plot"])
    w.on_tool_result("b2", "v2.png")
    assert w.wait_idle() and rec.paths == [a, b] and w._turn_office is False


# ---------------------------------------------------------------------
# 4b. txt / json 一律不自动打开（面板能显示；2026-12-06 用户令「太容易误报」）
# ---------------------------------------------------------------------

def _wired_watch(cwd, rec, **kw):
    """按真实接线构造：类型集合与图片集合都取自 HarnessSession 的钩子（下面的夹具 _watch
    只带办公文档与图片，测不了 md，也测不了「面板能显示但不自动打开」的 txt / json）。"""
    s = HarnessSession.__new__(HarnessSession)
    s.sid = "sid-wired"
    exts, images, _opener = HarnessSession._doc_panel_hook(s)
    return dw.DocWatch(str(cwd), exts, images, rec, **kw)


def test_text_files_are_never_opened_even_when_named_and_just_written(tmp_path):
    """txt / json：面板能显示，但一律不自动打开（2026-12-06 用户令「json 和 txt 不要打开
    了，太容易误报，没用的 json 也被打开了」）。原来它们是「只认点名」的一档——AI 用 Write
    写的、编辑工具改的、回复里点名的照常开；实际上 AI 顺手改一个配置、脚本里写一个输出
    路径，面板就被顶到一份没人要看的文件上。这里走的是置信度最高的那一级：这次调用期间
    落盘、文本里点了名。对照：同一套喂法换成 md 照常打开——打开入口是活的。"""
    rec = Recorder()
    w = _wired_watch(tmp_path, rec)
    req = _write(tmp_path / "requirements.txt")
    w.on_tool_use("b1", "Edit", [str(req)])
    w.on_tool_result("b1", "ok")
    assert w.wait_idle() and rec.paths == [] and os.path.isfile(req)
    pkg = _write(tmp_path / "package.json")
    w.on_tool_use("b2", "Write", [str(pkg)])
    w.on_tool_result("b2", "ok")
    assert w.wait_idle() and rec.paths == [] and w._turn_office is False
    report = _write(tmp_path / "report.md")              # 对照：md 是交付物本身，照常开
    w.on_tool_use("b3", "Write", [str(report)])
    w.on_tool_result("b3", "ok")
    assert w.wait_idle() and rec.paths == [report] and w._turn_office is True
    notes = _write(tmp_path / "notes.txt")               # 交付物已在面板上：之后点名的 txt 也不排
    w.on_tool_use("b4", "Write", [str(notes)])
    w.on_tool_result("b4", "ok")
    assert w.wait_idle() and rec.paths == [report]
    _touch(report)                                       # 对照：报告出了新一版 → 开
    w.on_tool_use("b5", "Edit", [str(report)])
    w.on_tool_result("b5", "ok")
    assert w.wait_idle() and rec.paths == [report, report]


def test_text_files_stay_out_of_the_turn_candidates_and_the_final_reply(tmp_path):
    """后两级也不开：后台任务往 txt / json 里写（路径在本回合的命令里点过名、之后才落盘，
    按回合起点再核实才找得到），回合结束时回复里又点名了另一份。对照：md 走同一套时序，
    照常开。"""
    rec = Recorder()
    w = _wired_watch(tmp_path, rec)
    w.on_tool_use("b1", "Bash", ["start_job > out/run.txt"])
    w.on_tool_result("b1", "started")                    # 这一刻还没有文件落盘
    log = _write(tmp_path / "out" / "run.txt")           # 后台任务这才写出来
    w.on_tool_use("b2", "Bash", ["sleep 1"])
    w.on_tool_result("b2", "done")
    assert w.wait_idle() and rec.paths == [] and os.path.isfile(log)
    data = _write(tmp_path / "out" / "result.json")      # 回合内落盘，哪条命令里都没给过路径
    w.on_result_text("做完了，结果在 %s" % data)          # 回合结束：回复点名 + 兜底扫描
    assert w.wait_idle() and rec.paths == [] and os.path.isfile(data)
    # 对照：md 走同一套时序——命令里点过名、之后才落盘
    rec2 = Recorder()
    w2 = _wired_watch(tmp_path, rec2)
    w2.on_tool_use("b1", "Bash", ["start_job > out/plan.md"])
    w2.on_tool_result("b1", "started")
    plan = _write(tmp_path / "out" / "plan.md")
    w2.on_tool_use("b2", "Bash", ["sleep 1"])
    w2.on_tool_result("b2", "done")
    assert w2.wait_idle() and rec2.paths == [plan]


def test_a_deliverable_wins_over_text_files_found_with_it(tmp_path):
    """同一次返回里交付物与 txt / json 都有：只开交付物，不管谁更新（装依赖顺带出了表）。
    txt / json 根本不进候选——不是「交付物赢了它们」，是面板自始至终没考虑过它们。"""
    rec = Recorder()
    w = _wired_watch(tmp_path, rec)
    req = _write(tmp_path / "requirements.txt")
    time.sleep(0.02)
    book = _write(tmp_path / "data.xlsx")
    time.sleep(0.02)
    _write(req, size=2)                                # 让 txt 最新：照样与它无关
    w.on_tool_use("b1", "Bash", ["pip install -r requirements.txt"])
    w.on_tool_result("b1", "%s %s" % (req, book))
    assert w.wait_idle()
    assert rec.paths == [book]


def test_final_reply_naming_a_text_file_does_not_open_it(tmp_path):
    """回合结束，回复里点名了 txt / json：不开——这个回合没有交付物时也不开（原来这时
    照常开）。对照：点名交付物照旧切回面板。"""
    rec = Recorder()
    w = _wired_watch(tmp_path, rec)
    notes = _write(tmp_path / "notes.txt")                 # 回合内落盘，中途没被核实到
    w.on_result_text("已记录：%s" % notes)
    assert w.wait_idle() and rec.paths == [] and w._last is None
    deck = _write(tmp_path / "deck.pptx")
    w.on_result_text("演示文稿已完成：%s" % deck)
    assert w.wait_idle() and rec.paths == [deck]


def test_final_reply_naming_an_image_and_a_text_file_picks_the_image(tmp_path):
    """回复同时点名了图片与 txt / json、没有交付物，而本回合已有交付物落盘：点名的图片
    多半就是交付物，切过来。txt / json 点了名也不算数——比图片晚落的 txt 不再能把图片
    比下去（原来「选中谁」看修改时间，文本更晚就谁都不切）。"""
    rec = Recorder()
    w = _wired_watch(tmp_path, rec)
    deck = _write(tmp_path / "deck.pptx")
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "deck.pptx")
    assert w.wait_idle() and rec.paths == [deck]
    notes = _write(tmp_path / "notes.txt")
    poster = _write(tmp_path / "poster.png")
    _touch(notes)                                      # 比图片晚落盘
    w.on_result_text("架构图：%s；说明：%s" % (poster, notes))
    assert w.wait_idle() and rec.paths == [deck, poster]
    # 对照：只点名 txt / json、本回合已有交付物——面板不动
    rec2 = Recorder()
    w2 = _wired_watch(tmp_path, rec2)
    deck2 = _write(tmp_path / "deck2.pptx")
    w2.on_tool_use("b1", "Bash", ["build"])
    w2.on_tool_result("b1", "deck2.pptx")
    assert w2.wait_idle() and rec2.paths == [deck2]
    notes2 = _write(tmp_path / "notes2.txt")
    w2.on_result_text("顺便更新了说明：%s" % notes2)
    assert w2.wait_idle() and rec2.paths == [deck2]


def test_text_files_stay_out_of_the_directory_scan(tmp_path):
    """目录扫描那一级：装一次依赖落下的 package-lock.json、工具自己写的配置 json，任何
    文本里都没给过路径——扫到就把面板顶走。txt / json 不在自动打开的类型里，扫描根本
    看不见它们（不再靠一份「跳过名单」）。对照一：面板能显示它们（打开入口的校验认这两
    种类型），挡住它们的只能是「不在类型里」；对照二：同一个目录里新落的 md 扫得到。"""
    rec = Recorder()
    w = _wired_watch(tmp_path, rec)
    junk = [_write(tmp_path / n) for n in ("package-lock.json", "notes.txt")]        # 顶层
    junk += [_write(tmp_path / "data" / n) for n in ("config.json", "state.txt")]    # 一级子目录
    w.on_tool_use("b1", "Bash", ["npm install"])
    w.on_tool_result("b1", "added 12 packages")
    assert w.wait_idle() and rec.paths == []
    w.on_result_text("装好了")                          # 回合结束的兜底扫描同样看不见
    assert w.wait_idle() and rec.paths == []
    assert all(st.kind_of_path(p) == KIND_TEXT for p in junk)
    report = _write(tmp_path / "docs" / "报告.md")
    w.on_tool_use("b2", "Bash", ["python build.py"])
    w.on_tool_result("b2", "ok")
    assert w.wait_idle() and rec.paths == [report]


def test_the_same_version_is_opened_once_and_a_new_version_again(tmp_path):
    rec = Recorder()
    w = _watch(tmp_path, rec)
    doc = _write(tmp_path / "deck.pptx")
    for tid in ("b1", "b2"):
        w.on_tool_use(tid, "Bash", ["build"])
        w.on_tool_result(tid, "deck.pptx")
    assert w.wait_idle()
    assert rec.paths == [doc]                       # 第二次：同一版，不重开
    _touch(doc)
    w.on_tool_use("b3", "Bash", ["build"])
    w.on_tool_result("b3", "deck.pptx")
    assert w.wait_idle()
    assert rec.paths == [doc, doc]                  # 改了：再开，用户看到的是当时那一版


def test_several_documents_in_one_turn_leave_the_last_one_in_the_panel(tmp_path):
    """一个回合里先后出几份：面板先后显示，最终停在最新那一份（用户口径「只打开
    最后一个」）。每份等它开完再落下一份——挤在一起落盘的情形见下一条。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    made = []
    for i in (1, 2, 3):
        w.on_tool_use("b%d" % i, "Bash", ["build"])
        made.append(_write(tmp_path / ("v%d.pptx" % i)))
        w.on_tool_result("b%d" % i, "v%d.pptx" % i)
        assert w.wait_idle()
    assert rec.paths == made


# ---------------------------------------------------------------------
# 4c. 只读的调用不算产出（2026-12-08 用户报的 bug）
# ---------------------------------------------------------------------
# 用户原话：「这个文档实际上应该是审计会话的，但是弹出在我当前看的迭代会话中来了」。
# 另一个会话刚改过的文档，被这个会话里一条 ls / grep 的输出开到了当前面板上：监视原先把
# 工具**输出**里出现的路径与输入里点名的路径同等当成产出线索，只凭「修改时间落在这次
# 调用期间」就认了。纯读的调用不可能产出文档——它们的输入与输出里出现的路径只算「读到
# 过」。会写盘的命令（产物路径只在脚本输出里打印的 python build.py、soffice）一律照旧：
# 下面每条的前半段换成写盘命令就是对照。


def _other_sessions_report(tmp_path, mtime=None):
    """「别的会话刚改过的一份文档」：放在二级目录里，目录扫描够不着它，只可能从文本里来。"""
    return _write(tmp_path / "docs" / "审计" / "报告.md", mtime=mtime)


def test_listing_a_document_another_session_just_changed_does_not_open_it(tmp_path):
    """截图的场景：AI 在整理文档目录，ls / grep 的输出里列出了别的会话刚改过的文档。"""
    clock = [time.time()]
    rec = Recorder()
    w = _wired_watch(tmp_path, rec, now=lambda: clock[0])
    w.on_tool_use("l1", "Bash", {"command": "ls docs/审计", "description": "列出审计目录"})
    report = _other_sessions_report(tmp_path, clock[0] + 0.5)     # 调用期间别的会话改了它
    w.on_tool_result("l1", "报告.md")
    w.on_tool_use("g1", "Grep", {"pattern": "待办与报告", "path": "docs", "output_mode": "files_with_matches"})
    w.on_tool_result("g1", "docs/审计/报告.md")
    assert w.wait_idle() and rec.paths == []
    # 对照：同样的输出、同样的时序，换成会写盘的命令——照常开
    rec2 = Recorder()
    w2 = _wired_watch(tmp_path, rec2)
    w2.on_tool_use("b1", "Bash", {"command": "python build.py", "description": "生成报告"})
    _touch(report)
    w2.on_tool_result("b1", "docs/审计/报告.md")
    assert w2.wait_idle() and rec2.paths == [report]


def test_a_read_only_commands_input_is_not_a_turn_candidate(tmp_path):
    """`cat` 一份文档不等于「点名了要写它」：它的路径不进回合候选。否则本回合里它被别人
    改了，之后任何一次工具返回都会把它当成本会话的产物打开。对照：会写盘的命令点名了
    它，之后才落盘的照常开（第 2 级：后台任务的产物）。"""
    rec = Recorder()
    w = _wired_watch(tmp_path, rec)
    w.on_tool_use("c1", "Bash", {"command": "cat docs/审计/报告.md", "description": "读报告"})
    report = _other_sessions_report(tmp_path)
    w.on_tool_result("c1", "（内容）")
    _touch(report)                                   # 之后又被改了一版
    w.on_tool_use("r1", "Read", [str(tmp_path / "notes.txt")])     # 之后的工具返回：核实回合候选
    w.on_tool_result("r1", "hello")
    assert w.wait_idle() and rec.paths == []
    rec2 = Recorder()
    w2 = _wired_watch(tmp_path, rec2)
    plan = _write(tmp_path / "docs" / "审计" / "说明.md", mtime=OLD)
    w2.on_tool_use("b1", "Bash", {"command": "python update.py docs/审计/说明.md", "description": "更新说明"})
    w2.on_tool_result("b1", "started")
    _touch(plan)
    w2.on_tool_use("r1", "Read", [str(tmp_path / "notes.txt")])
    w2.on_tool_result("r1", "hello")
    assert w2.wait_idle() and rec2.paths == [plan]


def test_the_turn_end_skips_what_was_only_read_this_turn(tmp_path):
    """回合结束的两个入口同理：最终回复点名了它、或者目录扫描扫到了它——本回合只在只读
    调用里见过、本会话从没写过它的名字、而且它这一版落在本会话这回合第一次写盘**之前**：
    不是本会话的。对照一：本会话先写了盘，产物是脚本生成的、输出里没打印路径，之后被只读
    命令列了出来——回复点名它照常开（落盘在第一次写盘之后，分不清是谁的就照旧）。
    对照二：上一回合本会话写过它的名字（后台任务，之后才落盘），这一回合只读命令读到它、
    回复点名它——照常切回面板。"""
    clock = [time.time()]
    rec = Recorder()
    w = _wired_watch(tmp_path, rec, now=lambda: clock[0])
    w.on_tool_use("l1", "Bash", {"command": "ls docs/审计", "description": "列出审计目录"})
    report = _other_sessions_report(tmp_path)        # 别的会话这一回合改的
    w.on_tool_result("l1", "docs/审计/报告.md")
    w.on_result_text("顺带一提，%s 有了更新" % report)   # 这一回合到这儿只读过
    assert w.wait_idle() and rec.paths == []
    # 目录扫描那一级：一级子目录里的。本会话后来才开始写盘——在那之前落盘的不是它的
    readme = _write(tmp_path / "docs" / "README.md", mtime=OLD)
    w.on_tool_use("g1", "Grep", {"pattern": "待办与报告", "path": "docs", "output_mode": "files_with_matches"})
    _touch(readme)                                   # 别的会话改了它
    w.on_tool_result("g1", "docs/README.md")
    clock[0] += 10
    w.on_tool_use("b1", "Bash", {"command": "python build.py", "description": "重新生成"})
    w.on_tool_result("b1", "ok")
    w.on_result_text("文档：%s" % readme)             # 点名的被去掉 → 落到回合结束的扫描 → 同样去掉
    assert w.wait_idle() and rec.paths == []
    # 对照一（另起目录：前半段留下的文档才落盘几毫秒，在容差里）。产物放在二级目录：
    # 扫描够不着，只能靠回复点名打开——钉的才是点名那一级的判据
    rec2 = Recorder()
    base = tmp_path / "own"
    w2 = _wired_watch(base, rec2)
    w2.on_tool_use("b1", "Bash", {"command": "python build.py", "description": "生成"})
    made = _write(base / "out" / "deep" / "成果.md")
    w2.on_tool_result("b1", "ok")                    # 脚本没打印路径：这一级认不出来
    w2.on_tool_use("g1", "Grep", {"pattern": "成果", "path": "out", "output_mode": "files_with_matches"})
    w2.on_tool_result("g1", "out/deep/成果.md")
    assert w2.wait_idle() and rec2.paths == []
    w2.on_result_text("已生成：%s" % made)
    assert w2.wait_idle() and rec2.paths == [made]
    # 对照二：上一回合写过它的名字，后台任务这一回合才落盘
    rec3 = Recorder()
    base3 = tmp_path / "inflight"
    w3 = _wired_watch(base3, rec3)
    mine = _write(base3 / "docs" / "方案.md", mtime=OLD)
    w3.on_tool_use("w1", "Write", {"file_path": str(mine), "content": "第一版"})
    w3.on_tool_result("w1", "ok")
    w3.on_boundary()                                 # 用户：好了吗？
    w3.on_tool_use("l1", "Bash", {"command": "ls docs/", "description": "列出文档目录"})
    _touch(mine)                                     # 后台任务这时才写出新一版
    w3.on_tool_result("l1", "docs/方案.md")
    assert w3.wait_idle() and rec3.paths == []
    w3.on_result_text("方案已更新：%s" % mine)
    assert w3.wait_idle() and rec3.paths == [mine]


def test_a_turn_with_nothing_but_read_only_calls_does_not_scan_at_the_end(tmp_path):
    """这一回合只读了没写（AI 只是看了一眼改动）：回合结束不扫目录——用户自己这时候存进
    会话目录的文件、别的会话落的盘，都不是本会话的产出（输出里没点名它，_own 那一层
    也拦不住，靠的就是这一道）。对照：回合里有过写盘的调用，或者还有在飞的写盘调用，
    回合结束照常扫。"""
    rec = Recorder()
    w = _wired_watch(tmp_path, rec)
    w.on_tool_use("l1", "Bash", {"command": "git status --short", "description": "看改动"})
    theirs = _write(tmp_path / "docs" / "新文档.md")
    w.on_tool_result("l1", " M src/main.py")         # 看的是代码的改动，输出里没有这份文档
    assert w.wait_idle() and rec.paths == []
    w.on_result_text("看完了")
    assert w.wait_idle() and rec.paths == []
    # 对照各自另起目录（理由同上一条）
    rec2 = Recorder()
    base2 = tmp_path / "wrote"
    w2 = _wired_watch(base2, rec2)
    w2.on_tool_use("b1", "Bash", {"command": "python build.py", "description": "生成"})
    w2.on_tool_result("b1", "ok")
    mine = _write(base2 / "docs" / "我的.md")
    w2.on_result_text("好了")
    assert w2.wait_idle() and rec2.paths == [mine]
    rec3 = Recorder()
    base3 = tmp_path / "inflight"
    w3 = _wired_watch(base3, rec3)
    w3.on_tool_use("b1", "Bash", {"command": "python build.py", "description": "还在跑"})
    late = _write(base3 / "docs" / "在飞.md")        # 调用还没返回，回合先结束了
    w3.on_result_text("done")
    assert w3.wait_idle() and rec3.paths == [late]


_READ_ONLY_CALLS = [
    # 只读的工具
    ("Read", {"file_path": "D:\\x\\a.md"}, True),
    ("Grep", {"pattern": "x", "path": "docs"}, True),
    ("Glob", {"pattern": "**/*.md"}, True),
    ("LS", {"path": "docs"}, True),
    ("NotebookRead", {"notebook_path": "a.ipynb"}, True),
    ("WebSearch", {"query": "x"}, True),
    ("WebFetch", {"url": "https://h/a.md"}, True),
    ("TodoRead", {}, True),
    ("AskUserQuestion", {"question": "?"}, True),
    # Bash：整条都是纯读命令（前三条是那会儿日志里的原样形态）
    ("Bash", {"command": 'ls docs/ && echo "=== docs 根下 md 文件:" && ls docs/*.md'}, True),
    ("Bash", {"command": 'timeout 60 grep -rln "待办与报告" --include=*.md --include=*.py --include=*.js .'}, True),
    ("Bash", {"command": 'timeout 90 grep -rn "待办与报告" docs/README.md AGENTS.md'}, True),
    ("Bash", {"command": "git status --short && git log --oneline -5"}, True),
    ("Bash", {"command": "git --no-pager log -3"}, True),
    ("Bash", {"command": "cat docs/README.md | grep -n 索引"}, True),
    ("Bash", {"command": r'cat "D:\AI\前端控制台\docs\README.md"'}, True),
    ("Bash", {"command": "cat 'docs/审计/报告.md' 2>&1 | head -n 20"}, True),
    ("Bash", {"command": "find . -name '*.md' -newer x"}, True),
    ("Bash", {"command": "sort x.md"}, True),
    ("Bash", {"command": "sed -n '1,20p' docs/README.md"}, True),
    ("Bash", {"command": "sed -ne '1,20p' docs/README.md"}, True),
    ("Bash", {"command": "cd docs && ls"}, True),
    ("Bash", {"command": r'cd "D:\AI\前端控制台" && ls'}, True),
    ("Bash", {"command": "LANG=C grep -rn x docs/"}, True),
    ("Bash", {"command": "sleep 1"}, True),
    ("Bash", {"command": "ls docs/ # 列一下 > 别当真"}, True),
    ("Bash", {"command": r"ls docs/待办\ 与报告/"}, True),
    ("Bash", {"command": "ls | grep x | head -n 3 | sort | uniq"}, True),
    ("Bash", {"command": "ls >&2"}, True),                 # 输出转到标准错误：不写文件
    ("Bash", {"command": "grep.exe -n x docs/README.md"}, True),
    ("Bash", {"command": "tree docs/"}, True),
    ("Bash", {"command": "rg -n x docs/"}, True),
    ("Bash", {"command": "rg --pre cat x docs/"}, False),       # --pre 会拿它当命令去执行
    ("Bash", {"command": "rg --pre-glob *.md cat docs/"}, False),
    ("Bash", {"command": "rg --pager less x"}, False),
    ("Bash", {"command": "sort --compress-program gzip x"}, False),
    ("Bash", {"command": "git log --oneline -3"}, True),
    ("Bash", {"command": "git log --output=log.txt"}, False),   # 写进文件
    ("Bash", {"command": "git diff --output=x.patch"}, False),
    ("Bash", {"command": "file x.pptx"}, True),
    ("Bash", {"command": "file -C magic"}, False),
    ("Bash", {"command": "less docs/README.md"}, False),        # 交互式分页器：不必认
    ("Bash", {"command": "ag -n x docs/"}, False),
    ("Bash", {"command": "ls", "description": "把 a.md 挪到 b.md > c.md"}, True),   # 只看 command
    ("Bash", ["ls"], True),
    # 会写盘的，与拿不准的
    ("Write", {"file_path": "docs/a.md", "content": "x"}, False),
    ("Edit", {"file_path": "docs/a.md", "old_string": "x"}, False),
    ("Task", {"description": "x", "prompt": "y"}, False),
    ("Bash", {"command": "cat docs/README.md > docs/README2.md"}, False),
    ("Bash", {"command": "echo done >> out.md"}, False),
    ("Bash", {"command": "echo done &> out.md"}, False),
    ("Bash", {"command": "ls >& out.md"}, False),
    ("Bash", {"command": "find . -name '*.md' -exec rm {} ;"}, False),
    ("Bash", {"command": "find . -name '*.md' -delete"}, False),
    ("Bash", {"command": "find . -name a.md -ok rm {} ;"}, False),
    ("Bash", {"command": "sort -o x.md y.md"}, False),
    ("Bash", {"command": "sort --output=x.md y.md"}, False),
    ("Bash", {"command": "sed -i s/a/b/ docs/README.md"}, False),
    ("Bash", {"command": "sed -ni s/a/b/ docs/README.md"}, False),
    ("Bash", {"command": "sed --in-place s/a/b/ docs/README.md"}, False),
    ("Bash", {"command": "sed -i.bak s/a/b/ docs/README.md"}, False),
    ("Bash", {"command": "tree docs/ -o out.txt"}, False),
    ("Bash", {"command": "python build.py"}, False),
    ("Bash", {"command": "python -c 'print(1)'"}, False),
    ("Bash", {"command": "ls $(pwd)"}, False),
    ("Bash", {"command": "ls `pwd`"}, False),
    ("Bash", {"command": "echo \"$(date)\""}, False),
    ("Bash", {"command": "ls | xargs cat"}, False),
    ("Bash", {"command": "awk '{print}' x.md"}, False),
    ("Bash", {"command": "timeout -k 5 60 grep x"}, False),
    ("Bash", {"command": "timeout 60 python x.py"}, False),
    ("Bash", {"command": "timeout 60"}, False),
    ("Bash", {"command": "rm -rf out/ # 清理"}, False),
    ("Bash", {"command": "mv a.md b.md"}, False),
    ("Bash", {"command": "ls docs/ && mv a.md b.md"}, False),
    ("Bash", {"command": "(cd docs && ls)"}, False),
    ("Bash", {"command": 'for f in *.md; do cat "$f"; done'}, False),
    ("Bash", {"command": "cat docs/a.md <> docs/b.md"}, False),
    ("Bash", {"command": "ls 'docs"}, False),              # 引号没闭合：bash 也执行不了
    ("Bash", {"command": "ls -e" + chr(92) + "xec"}, False),   # 引号外的 \x 就是 x：拼出来是 -exec
    ("Bash", {"command": "/usr/bin/grep -n x docs/README.md"}, False),
    ("Bash", {"command": "powershell -Command Get-ChildItem"}, False),
    ("Bash", {"command": "git commit -m x"}, False),
    ("Bash", {"command": "git -C docs status"}, False),
    ("Bash", {"command": 'l"s"'}, False),
    ("Bash", {"command": "mv a.md b.md", "description": "just ls"}, False),
    ("Bash", {"command": ""}, False),
    ("Bash", {"command": 123}, False),
    ("Bash", None, False),
    ("Bash", ["python build.py"], False),
    ("Bash", ["python - <<'EOF'\nopen('Out.pptx', 'wb')\nEOF", "run_in_background"], False),
]


@pytest.mark.parametrize("name, texts, expected", _READ_ONLY_CALLS)
def test_which_calls_count_as_read_only(name, texts, expected):
    assert dw.is_read_only_call(name, texts) is expected


def test_session_listing_documents_does_not_open_them(tmp_path, monkeypatch):
    """整链：事件入口 → 监视。别的会话刚落盘的文档出现在 ls 的输出里，面板不动；对照：
    写盘命令的输出里出现它，照常开。"""
    s, rec = _session(tmp_path, monkeypatch)
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "l1", "name": "Bash",
         "input": {"command": "ls docs", "description": "列出文档目录"}}]}})
    doc = _write(tmp_path / "docs" / "Deck.pptx")
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "l1", "content": "Deck.pptx"}]}})
    assert s._doc_watch_inst.wait_idle() and rec.paths == []
    _touch(doc)
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "python build.py"}}]}})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b1", "content": "docs/Deck.pptx"}]}})
    assert s._doc_watch_inst.wait_idle() and rec.paths == [doc]


# ---------------------------------------------------------------------
# 5. 回合边界、关闭、打开线程
# ---------------------------------------------------------------------

def test_boundary_starts_a_new_turn(tmp_path):
    rec = Recorder()
    w = _watch(tmp_path, rec)
    deck = _write(tmp_path / "deck.pptx")
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "deck.pptx")
    assert w.wait_idle() and rec.paths == [deck]
    scripts = tmp_path / "tools" / "scripts"
    w.on_tool_use("w1", "Write", [str(scripts / "build.py"), 'OUT = "build/x.pptx"\n'],
                  script_dir=str(scripts))
    w.on_boundary()
    _age(deck)                                           # 上一回合的文档：修改时间拉开容差
    w.on_tool_use("b2", "Bash", ["build"])
    w.on_tool_result("b2", "deck.pptx")            # 上一回合的文档：不再开
    late = _write(scripts / "build" / "x.pptx")          # 上一回合的脚本候选：清掉了
    w.on_tool_use("b3", "Read", [str(tmp_path / "n.txt")])
    w.on_tool_result("b3", "hello")
    assert w.wait_idle()
    assert rec.paths == [deck]
    png = _write(tmp_path / "slide-9.png")               # 新回合里图片又可以开
    w.on_tool_use("b4", "Bash", ["render"])
    w.on_tool_result("b4", "slide-9.png")
    assert w.wait_idle()
    assert rec.paths == [deck, png]
    _touch(deck)                                        # 对照：旧文档出了新一版 → 开
    w.on_tool_use("b5", "Bash", ["build"])
    w.on_tool_result("b5", "done")
    assert w.wait_idle()
    assert rec.paths == [deck, png, deck]


def test_disabled_without_types_or_opener(tmp_path):
    """doc 域不在（exts 为空）整块关闭：三种事件都喂、文件照写，opener 一次不调。"""
    def feed(w, tag):
        w.on_tool_use("b1", "Bash", ["build"])
        _write(tmp_path / ("off-%s.pptx" % tag))
        w.on_tool_result("b1", "off-%s.pptx" % tag)
        w.on_result_text("done")
        w.wait_idle()                                    # 打开是异步的：等它做完再数

    off = Recorder()
    w = dw.DocWatch(str(tmp_path), (), IMAGES, off)
    assert not w._enabled
    feed(w, "a")
    assert off.paths == [] and w._thread is None
    off2 = Recorder()
    w2 = dw.DocWatch(str(tmp_path), OFFICE, IMAGES, None)
    assert not w2._enabled
    feed(w2, "b")
    assert off2.paths == []
    on = Recorder()                                      # 对照：同一套喂法在启用时开了
    feed(_watch(tmp_path, on), "c")
    assert _norm(on.paths) == _norm([tmp_path / "off-c.pptx"])   # 兜底遇到同一版不重开


def test_a_unc_working_directory_is_watched_but_nothing_on_it_is_touched(tmp_path, monkeypatch):
    r"""会话目录是 UNC（\\主机\共享）：监视照常开着——本地盘上的文档还是要开——但 UNC 上
    的一样不碰：不列目录、相对路径不往上拼、UNC 的绝对路径不 stat（面板那一侧本来也
    不收，doc_store.validate_path）。"""
    rec = Recorder()
    w = _watch("\\\\srv\\share\\proj", rec)
    assert w._enabled
    touched, real_file, real_dir = [], os.path.isfile, os.scandir
    monkeypatch.setattr(os.path, "isfile", lambda p: touched.append(os.path.normcase(p)) or real_file(p))
    monkeypatch.setattr(os, "scandir", lambda p: touched.append(os.path.normcase(p) + os.sep) or real_dir(p))
    assert w._resolve("deck.pptx", None) == []          # 相对路径按 UNC 的会话目录拼出来：不碰
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", '"deck.pptx" "\\\\srv\\share\\x.pptx" "//srv/share/y.pptx"')
    w.on_result_text("done")
    assert w.wait_idle()
    assert rec.paths == []
    assert not any(p.startswith("\\\\") for p in touched), touched
    local = _write(tmp_path / "local.pptx")
    w.on_tool_result("b2", '"%s"' % local)
    assert w.wait_idle() and rec.paths == [local]       # 对照：本地盘的照常开


def test_opener_errors_do_not_propagate(tmp_path, caplog):
    """打开入口抛了、或者回一个失败：都不冒泡、不拖累下一个。时钟注入——不靠「2 秒
    窗口内」的真实时间，机器一卡窗口过了结论就变。重试的次数由专门用例钉。"""
    clock = [time.time()]
    rec = Recorder(result=RuntimeError("boom"))
    w = _watch(tmp_path, rec, now=lambda: clock[0])
    doc = _write(tmp_path / "deck.pptx", mtime=clock[0] + 0.5)
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "deck.pptx")
    assert w.wait_idle()
    assert rec.paths == [doc] and w._thread is not None    # 调了、抛了、没冒泡，线程还在
    rec.result = (False, "面板不在")
    doc2 = _write(tmp_path / "deck2.pptx", mtime=clock[0] + 0.6)
    w.on_tool_use("b2", "Bash", ["build"])
    w.on_tool_result("b2", "deck2.pptx")
    assert w.wait_idle()
    assert rec.paths == [doc, doc2]                     # 失败不影响下一个
    # 两份都没开成：之后再碰到，最新那份（deck2）按「每一版多给一次」再试一回；
    # 再往后就不再纠缠——这里只钉「不越试越多」
    w.on_tool_use("b3", "Bash", ["build"])
    w.on_tool_result("b3", "deck.pptx deck2.pptx")
    assert w.wait_idle()
    assert rec.paths == [doc, doc2, doc2]
    w.on_tool_use("b4", "Bash", ["build"])
    w.on_tool_result("b4", "deck.pptx deck2.pptx")
    assert w.wait_idle()
    assert rec.paths == [doc, doc2, doc2]


def _taken_by_thread(watch):
    """等打开线程把队首取走（它正卡在 opener 上）。不等这一步的话，「后入队的把
    队首挤掉」与「队首已被取走、只是排队的那份被换掉」分不出来。"""
    deadline = time.time() + 5
    while time.time() < deadline:
        with watch._lock:
            if watch._busy:
                return True
        time.sleep(0.01)
    return False


def test_the_queue_keeps_only_the_newest_while_an_open_is_stuck(tmp_path):
    """第一份还卡着（页面不响应，要等满一轮超时）的时候又落了两版：排在后面的只留
    最新那一版。逐个开过去的话，页面恢复后用户先看到一场旧版幻灯片；页面一直不
    响应的话每份再各等一轮超时，越积越多。"""
    order = []
    gate = threading.Event()

    def opener(path):
        gate.wait(5)
        order.append(path)
        return True, ""

    w = _watch(tmp_path, opener)
    w.on_tool_use("b0", "Bash", ["build"])
    made = [_write(tmp_path / "v0.pptx")]
    w.on_tool_result("b0", "v0.pptx")
    assert _taken_by_thread(w)                          # v0 已经在开（卡着）
    for i in (1, 2):
        w.on_tool_use("b%d" % i, "Bash", ["build"])
        made.append(_write(tmp_path / ("v%d.pptx" % i)))
        w.on_tool_result("b%d" % i, "v%d.pptx" % i)
    assert w.wait_idle(0.3) is False                    # 第一份还卡着，最新那版在排队
    gate.set()
    assert w.wait_idle()
    assert order == [made[0], made[2]]                  # 中间那版被更新的挤掉了


def test_registers_are_bounded(tmp_path, monkeypatch):
    w = _watch(tmp_path, Recorder())
    monkeypatch.setattr(dw, "MAX_CALLS", 3)
    for i in range(6):
        w.on_tool_use("t%d" % i, "Bash", [])
    assert list(w._calls) == ["t3", "t4", "t5"]         # 淘汰最旧的
    monkeypatch.setattr(dw, "MAX_TURN_PATHS", 2)
    for i in range(5):
        w.on_tool_use("w%d" % i, "Write", ["f%d.pptx" % i])
    assert len(w._turn_paths) == 2 and list(w._turn_paths)[-1].endswith("f4.pptx")
    w.on_tool_use("dup", "Write", ["f9.pptx"])
    w.on_tool_use("dup", "Write", ["f9.pptx"])          # 同一个块流式重复到达：以第一次为准
    assert list(w._calls).count("dup") == 1
    w.on_tool_use("", "Write", ["f8.pptx"])            # 没有 id 的块：不进在飞表，只记回合候选
    assert "" not in w._calls and any(k.endswith("f8.pptx") for k in w._turn_paths)


def test_nested_input_strings_count_and_relative_script_dirs_resolve_against_the_session(tmp_path):
    """输入的两处取法。(1) MultiEdit 的正文在 edits[].new_string 里，只取顶层字符串
    会整段漏掉——后台产物的路径多半就写在正文里。(2) file_path 写成相对路径时，脚本
    所在目录要按**会话目录**补全，不是按本进程的工作目录（那是安装目录）。"""
    clock = [time.time()]
    rec = Recorder()
    w = _watch(tmp_path, rec, now=lambda: clock[0])
    scripts = tmp_path / "tools" / "scripts"            # 三级目录：目录扫描进不去
    w.on_tool_use("m1", "MultiEdit", {
        "file_path": "tools/scripts/build.py",
        "edits": [{"old_string": "x", "new_string": 'OUT = "build/late.pptx"\n'}]},
        script_dir="tools/scripts")                    # 会话层从相对的 file_path 推出来的目录（相对的）
    want = os.path.normcase(str(scripts / "build" / "late.pptx"))
    assert want in list(w._turn_paths)                  # 按脚本所在目录解析出来的那一个
    assert dw._strings({"a": [{"b": "x.pdf"}, 5, None], "c": "y.docx"}) == ["x.pdf", "y.docx"]
    assert dw._strings("s.pdf") == ["s.pdf"] and dw._strings([None, 3, b"b"]) == []
    w.on_tool_result("m1", "ok 2 edits")                # 调用期间没落盘
    assert w.wait_idle() and rec.paths == []
    clock[0] += 10
    late = _write(scripts / "build" / "late.pptx", mtime=clock[0] - 9.5)   # 之后才落盘（后台）
    w.on_tool_use("r1", "Read", [str(tmp_path / "n.txt")])
    w.on_tool_result("r1", "hello")
    assert w.wait_idle() and rec.paths == [late]        # 第二级按脚本所在目录认出来了


def test_a_thread_that_cannot_start_does_not_wedge_the_watch(tmp_path, monkeypatch):
    """线程起不来（线程数到了上限）：这一条撤回，下次再试。原先 _thread 上留着一个
    没启动的线程对象——这个会话再也起不了线程，队列只进不出，之后永远不打开。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    doc = _write(tmp_path / "deck.pptx")

    class CannotStart(object):
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(dw, "threading", types.SimpleNamespace(
        Thread=CannotStart, RLock=threading.RLock, Condition=threading.Condition))
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "deck.pptx")
    assert w._thread is None and not w._pending and w._busy == 0
    assert rec.paths == []
    # 「面板里现在应该是这一版」的记录也撤了：留着它，回合兜底会以为面板里已经有了
    assert w._last is None
    monkeypatch.setattr(dw, "threading", threading)     # 对照：线程能起了，同一版照常开
    w.on_tool_use("b2", "Bash", ["build"])
    w.on_tool_result("b2", "deck.pptx")
    assert w.wait_idle() and rec.paths == [doc]
    assert w._last and w._last[0] == os.path.normcase(doc) and abs(w._last[1] - os.path.getmtime(doc)) < 1e-6
                                                                      # 开成了才记


def test_a_failed_open_is_not_mistaken_for_already_opened_by_the_final_reply(tmp_path, monkeypatch):
    """打开没成，「最后排进队列的是这一版」的记录要跟着撤：留着它，回合兜底（最终
    回复点名它、要把它切回面板）以为面板里已经有了、不再补开——面板里其实是空的。
    日志也要据实：「面板里已经是这一份、没有动」不能记成「打开了」。"""
    rec = Recorder(result=(False, "面板不在"))
    w = _watch(tmp_path, rec)
    doc = _write(tmp_path / "deck.pptx")
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "deck.pptx")
    assert w.wait_idle() and rec.paths == [doc] and w._last is None   # 试了、没成、记录撤了
    rec.result = (True, "")
    w.on_result_text("已生成 deck.pptx")               # 回合兜底：点名它 → 补开
    assert w.wait_idle() and rec.paths == [doc, doc]
    # 打开入口说「面板里已经是这一份、没有动」：日志不记成「打开了」
    # （直接换掉 info：不依赖日志处理器有没有接上 propagate）
    said = []
    monkeypatch.setattr(dw.log, "info", lambda msg, *a: said.append(msg % a if a else msg))
    rec.paths.clear()
    w.on_boundary()
    rec.result = (True, "面板里已经是这一份且没变，没有动")
    _touch(doc)                                       # 新一版
    w.on_tool_use("b2", "Bash", ["build"])
    w.on_tool_result("b2", "deck.pptx")
    assert w.wait_idle() and rec.paths == [doc]
    opened = [m for m in said if m.startswith("文档面板自动打开：")]
    assert len(opened) == 1 and "没有动" in opened[0], said


def test_a_file_keeps_one_spelling_for_the_turn(tmp_path):
    """同一个文件这一回合始终用第一次那种写法：AI 文本里写的与目录里扫出来的大小写
    可以不同，前端按字符串比路径——换了写法它就把标签销毁重建，用户正看着的那一页
    被顶回第 1 页。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    real = _write(tmp_path / "Out" / "Deck.PPTX")
    upper = str(tmp_path / "out" / "deck.pptx").upper()
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", upper)                       # AI 文本里写的是全大写
    assert w.wait_idle() and rec.paths == [upper]
    _touch(real)
    w.on_tool_use("b2", "Bash", ["build"])
    w.on_tool_result("b2", "done")                      # 这次靠目录扫描：拿到的是磁盘上的大小写
    assert w.wait_idle() and rec.paths == [upper, upper] and real != upper
    w.on_boundary()
    _touch(real)
    w.on_tool_use("b3", "Bash", ["build"])
    w.on_tool_result("b3", "done")
    assert w.wait_idle() and rec.paths[-1] == real      # 新的回合：按这一回的写法


def test_several_results_in_one_event_scan_the_directory_once(tmp_path, monkeypatch):
    """并行调用的几个结果同时返回（同一个事件）：会话目录只扫一次。原先每个块各扫
    一遍——十个结果就是十次扫描，事件线程被占住十份预算。对照：逐个到达时各扫一次。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    scans = []
    real_scan = w._scan
    monkeypatch.setattr(w, "_scan", lambda since: scans.append(since) or real_scan(since))
    for tid in ("a", "b", "c", "d"):
        w.on_tool_use(tid, "Bash", ["build"])
    doc = _write(tmp_path / "late.pptx")
    w.on_tool_results([(tid, "") for tid in ("a", "b", "c", "d")])
    assert w.wait_idle() and rec.paths == [doc] and len(scans) == 1
    scans.clear()
    _touch(doc)
    for tid in ("e", "f"):
        w.on_tool_use(tid, "Bash", ["build"])
        w.on_tool_result(tid, "")                       # 逐个到达：各自收尾、各扫一次
        assert w.wait_idle()
    assert len(scans) == 2


def test_the_open_thread_exits_when_idle_and_comes_back(tmp_path, monkeypatch):
    """打开线程空闲够久自己退出——常驻的话它握着会话对象，整个会话回收不掉；下次
    要用再懒启动一条。"""
    monkeypatch.setattr(dw, "IDLE_EXIT", 0.05)
    rec = Recorder()
    w = _watch(tmp_path, rec)
    doc = _write(tmp_path / "deck.pptx")
    w.on_tool_use("b1", "Bash", ["build"])
    w.on_tool_result("b1", "done")
    assert w.wait_idle() and rec.paths == [doc]
    first = w._thread
    assert first is not None                            # 不看它此刻活没活：空闲 50 毫秒就自退，
    first.join(5)                                       # 读到它的时候可能已经退了
    assert not first.is_alive() and w._thread is None
    doc2 = _write(tmp_path / "deck2.pptx")
    w.on_tool_use("b2", "Bash", ["build"])
    w.on_tool_result("b2", "done")
    assert w.wait_idle() and rec.paths == [doc, doc2] and w._thread is not first


def test_session_close_stops_the_watch(tmp_path):
    """会话关闭：监视不再打开，打开线程被叫醒并退出。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    w.on_tool_use("b1", "Bash", ["build"])
    doc = _write(tmp_path / "deck.pptx")               # 先让它真开一次，线程才起来
    w.on_tool_result("b1", "done")
    assert w.wait_idle() and rec.paths == [doc]
    thread = w._thread
    assert thread is not None and thread.is_alive()
    w.close()
    thread.join(5)
    assert not thread.is_alive()
    w.on_tool_use("b2", "Bash", ["build"])
    late = _write(tmp_path / "late.pptx")
    w.on_tool_result("b2", "late.pptx")
    w.on_result_text("late.pptx")
    assert w.wait_idle(0.5) and rec.paths == [doc]       # 关了之后那份 late 没开
    rec2 = Recorder()                                  # 对照：没关的监视，同一套喂法会开
    w2 = _watch(tmp_path, rec2)
    w2.on_tool_use("b2", "Bash", ["build"])
    w2.on_tool_result("b2", "late.pptx")
    assert w2.wait_idle() and rec2.paths == [late]


def test_a_failed_open_gets_one_more_chance_per_version(tmp_path):
    """打开没成多半是暂时的（面板正在重载）：之后核实再碰到同一版就再试一次；每一版
    只多给这一次——持久性的失败不值得之后每次核实都再等一轮超时。"""
    rec = Recorder(result=(False, "面板不在"))
    w = _watch(tmp_path, rec)
    doc = _write(tmp_path / "out" / "deck.pptx")
    w.on_tool_use("w1", "Write", [str(tmp_path / "build.py"), 'OUT = "out/deck.pptx"\n'])
    w.on_tool_use("b1", "Bash", ["python build.py"])
    w.on_tool_result("b1", "done")
    assert w.wait_idle() and rec.paths == [doc]       # 试了、没成
    w.on_tool_use("b2", "Read", [str(tmp_path / "n.txt")])
    w.on_tool_result("b2", "hello")
    assert w.wait_idle() and rec.paths == [doc, doc]  # 第二级按回合起点再碰到它：重试
    w.on_tool_use("b3", "Read", [str(tmp_path / "n.txt")])
    w.on_tool_result("b3", "hello")
    assert w.wait_idle() and len(rec.paths) == 2      # 这一款的机会用完了：不再纠缠
    _touch(doc)                                       # 出了新一版：重新有两回
    for tid in ("b4", "b5", "b6"):
        w.on_tool_use(tid, "Read", [str(tmp_path / "n.txt")])
        w.on_tool_result(tid, "hello")
        assert w.wait_idle()                          # 「失败后撤记录」在打开线程里做：等它做完再喂下一条
    assert len(rec.paths) == 4
    rec.result = (True, "")                           # 对照：面板回来了就真能开成
    _touch(doc)
    w.on_tool_use("b7", "Read", [str(tmp_path / "n.txt")])
    w.on_tool_result("b7", "hello")
    assert w.wait_idle() and len(rec.paths) == 5


# ---------------------------------------------------------------------
# 6. HarnessSession 的接线
# ---------------------------------------------------------------------

def _session(tmp_path, monkeypatch, hook=None):
    s = HarnessSession.__new__(HarnessSession)          # 不跑 __init__（不起 CLI 进程）
    s.sid = "sid-test"
    s.cwd = str(tmp_path)
    s._doc_watch_inst = None
    rec = Recorder()
    # 钩子的形状：(自动打开认的类型, 其中图片的, 打开入口)——与真实的 _doc_panel_hook 同形
    monkeypatch.setattr(HarnessSession, "_doc_panel_hook",
                        hook or (lambda self: (OFFICE, IMAGES, rec)))
    return s, rec


def test_session_feeds_tool_events_to_the_watch(tmp_path, monkeypatch):
    s, rec = _session(tmp_path, monkeypatch)
    script = tmp_path / "build.py"
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "text", "text": "我先生成第一版"},
        {"type": "tool_use", "id": "w1", "name": "Write",
         "input": {"file_path": str(script), "content": 'OUT = "out/Deck.pptx"\n'}},
        {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "python build.py"}},
    ]}})
    doc = _write(tmp_path / "out" / "Deck.pptx")
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "w1", "content": "File created successfully"},
        {"type": "tool_result", "tool_use_id": "b1", "content": [{"type": "text", "text": "ok"}]},
    ]}})
    assert s._doc_watch_inst.wait_idle()
    assert rec.paths == [doc]                            # 路径保留大小写：Out\Deck.PPTX


def test_session_tolerates_odd_event_shapes(tmp_path, monkeypatch):
    s, rec = _session(tmp_path, monkeypatch)
    s._doc_watch_tool_use({"message": "legacy 字符串"})
    s._doc_watch_tool_use({})
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "x1", "name": "Bash"},            # 没有 input
        {"type": "tool_use", "id": "x2", "name": "Bash", "input": "不是对象"},
        "not-a-block", 42,
    ]}})
    s._doc_watch_tool_result({"message": "legacy"})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "x1"},                # 没有 content
        {"type": "tool_result", "tool_use_id": "x2", "content": {"a": 1}},
        {"type": "tool_result", "tool_use_id": "x1", "content": [
            {"type": "image", "data": "…", "source": {"type": "base64"}},   # 图片块不算文本
            {"type": "text", "text": ""},
        ]},
    ]}})
    s._doc_watch_result({})
    s._doc_watch_result({"result": None})
    s._doc_watch_result({"result": {"structured": True}})
    assert s._doc_watch_inst.wait_idle()
    assert rec.paths == []
    doc = _write(tmp_path / "Deck.pptx")                              # 对照：正常事件照开
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "y1", "name": "Bash", "input": {"command": "build"}}]}})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "y1", "content": [
            {"type": "text", "text": "done"}]}]}})
    assert s._doc_watch_inst.wait_idle()
    assert rec.paths == [doc]


def test_session_hands_over_results_with_no_text(tmp_path, monkeypatch):
    """Bash 没有输出时 tool_result 的内容是空串：这种返回也要交给监视。按「内容非空
    才交」的话，这次调用在监视那里永远收不了尾——登记不清、按调用起点的目录扫描
    不做，那次运行里落的盘只能等回合兜底。产物名不在任何文本里，只有按调用起点的
    目录扫描能发现它。"""
    s, rec = _session(tmp_path, monkeypatch)
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b1", "name": "Bash",
         "input": {"command": "soffice --headless --convert-to pdf a.pptx"}}]}})
    pdf = _write(tmp_path / "a.pdf")
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b1", "content": ""}]}})       # 空输出
    assert s._doc_watch_inst.wait_idle() and rec.paths == [pdf]
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b2", "name": "Bash", "input": {"command": "build"}}]}})
    doc2 = _write(tmp_path / "b.docx")
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b2"}]}})                       # 没有 content
    assert s._doc_watch_inst.wait_idle() and rec.paths == [pdf, doc2]
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b3", "name": "Bash", "input": {"command": "build"}}]}})
    doc3 = _write(tmp_path / "c.xlsx")
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b3",
         "content": [{"type": "image", "data": "…"}]}]}})                      # 只有非文本块
    assert s._doc_watch_inst.wait_idle() and rec.paths == [pdf, doc2, doc3]
    assert "" not in s._doc_watch_inst._calls                           # 在飞表里没留下收不了尾的


def test_session_passes_the_whole_input_and_the_script_dir(tmp_path, monkeypatch):
    """会话层把整个 input（嵌套的也算）与脚本所在目录交给了监视。后台产物的路径写在
    脚本正文里、脚本在目录扫描进不去的三级目录：少交任何一样，这份产物都开不了。
    会话层的其余用例产物都在一级目录、都在调用期间落盘——目录扫描能兜住，钉不住
    这两样。"""
    clock = [time.time()]
    rec = Recorder()
    s, _r = _session(tmp_path, monkeypatch)
    s._doc_watch_inst = dw.DocWatch(str(tmp_path), OFFICE + IMAGES, IMAGES, rec, now=lambda: clock[0])
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "w1", "name": "Edit",
         "input": {"file_path": "tools/scripts/build.py",
                   "new_string": 'OUT = "build/late.pptx"\n'}},
        {"type": "tool_use", "id": "b1", "name": "Bash",
         "input": {"command": "python tools/scripts/build.py", "run_in_background": True}}]}})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "w1", "content": "ok"},
        {"type": "tool_result", "tool_use_id": "b1", "content": "Background task started"}]}})
    clock[0] += 10
    late = _write(tmp_path / "tools" / "scripts" / "build" / "late.pptx", mtime=clock[0] - 9.5)
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "r1", "name": "Read", "input": {"file_path": str(tmp_path / "n.txt")}}]}})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "r1", "content": "hello"}]}})
    assert s._doc_watch_inst.wait_idle() and rec.paths == [late]


def test_subagent_events_count_too(tmp_path, monkeypatch):
    """文档是子代理生成的也要打开（审计那边排除子代理是因为只追主会话的纪律，
    与这里无关）。"""
    s, rec = _session(tmp_path, monkeypatch)
    s._doc_watch_tool_use({"parent_tool_use_id": "p1", "message": {"content": [
        {"type": "tool_use", "id": "sub1", "name": "Bash", "input": {"command": "build"}}]}})
    doc = _write(tmp_path / "sub.pptx")
    s._doc_watch_tool_result({"parent_tool_use_id": "p1", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "sub1", "content": "done"}]}})
    assert s._doc_watch_inst.wait_idle()
    assert rec.paths == [doc]


def test_boundary_resets_the_watch_only_if_one_exists(tmp_path, monkeypatch):
    s, rec = _session(tmp_path, monkeypatch)
    s._doc_watch_boundary()                       # 还没建过监视：不建、不崩
    assert s._doc_watch_inst is None
    deck = _write(tmp_path / "deck.pptx")
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "build"}}]}})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b1", "content": "done"}]}})
    assert s._doc_watch_inst.wait_idle() and rec.paths == [deck]
    s._doc_watch_boundary()
    _age(deck)
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b2", "name": "Bash", "input": {"command": "build"}}]}})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b2", "content": "deck.pptx"}]}})
    assert s._doc_watch_inst.wait_idle()
    assert rec.paths == [deck]                    # 新回合里旧文档不再开
    fresh = _write(tmp_path / "v2.pptx")          # 对照：新回合里新落的文档照常开
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b3", "name": "Bash", "input": {"command": "build"}}]}})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b3", "content": "v2.pptx"}]}})
    assert s._doc_watch_inst.wait_idle() and rec.paths == [deck, fresh]


def test_reset_stops_the_old_watch_before_starting_a_new_one(tmp_path, monkeypatch):
    """进程重新拉起时换新监视：旧的先叫停——它的打开线程还握着旧回合的状态，留着
    不关（原先 start() 只是把引用置空）就是两条线程各自往面板推。"""
    s, rec = _session(tmp_path, monkeypatch)
    deck = _write(tmp_path / "deck.pptx")
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "build"}}]}})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b1", "content": "done"}]}})
    assert s._doc_watch_inst.wait_idle() and rec.paths == [deck]
    old, thread = s._doc_watch_inst, s._doc_watch_inst._thread
    s._doc_watch_reset()
    thread.join(5)
    assert not thread.is_alive() and old._stopping is True and s._doc_watch_inst is None
    deck2 = _write(tmp_path / "deck2.pptx")       # 对照：只置空、不叫停的话旧线程还活着
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b2", "name": "Bash", "input": {"command": "build"}}]}})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b2", "content": "done"}]}})
    assert s._doc_watch_inst.wait_idle()
    old2, thread2 = s._doc_watch_inst, s._doc_watch_inst._thread
    s._doc_watch_inst = None
    assert thread2.is_alive() and not old2._stopping
    old2.close()


def test_boundary_hook_swallows_errors(tmp_path, monkeypatch):
    """它排在 stdin 写成功之后：抛了会跳过后面定标题、画面气泡那一段（紧挨着的审计
    边界那处自带 try，这里同一个口径）。"""
    s, _rec = _session(tmp_path, monkeypatch)

    class Boom:
        def on_boundary(self):
            raise RuntimeError("boom")

    s._doc_watch_inst = Boom()
    s._doc_watch_boundary()                       # 不抛


def test_session_close_stops_the_watch_and_start_resets_it(tmp_path, monkeypatch):
    """close() 关监视（它的打开线程握着会话对象）；start() 换新的——复活后的会话不许
    接着用一个已经停了的监视（那会再也不自动打开）。"""
    s, rec = _session(tmp_path, monkeypatch)
    monkeypatch.setattr(HarnessSession, "kill_proc", lambda self, quiet=False: None)
    s._inbox_lock, s._closed, s._pump_timer, s._doc_token = threading.Lock(), False, None, None
    deck = _write(tmp_path / "deck.pptx")
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "build"}}]}})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b1", "content": "done"}]}})
    assert s._doc_watch_inst.wait_idle() and rec.paths == [deck]
    watch, thread = s._doc_watch_inst, s._doc_watch_inst._thread
    s.close()
    thread.join(5)
    assert not thread.is_alive() and watch._stopping is True
    s._doc_watch_reset()                             # start() 做的就是这一句（结构守卫钉着它在）
    assert s._doc_watch_inst is None
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b2", "name": "Bash", "input": {"command": "build"}}]}})
    deck2 = _write(tmp_path / "deck2.pptx")
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b2", "content": "done"}]}})
    assert s._doc_watch_inst is not watch and s._doc_watch_inst.wait_idle()
    assert rec.paths == [deck, deck2]
    # 对照：不换新监视的话，同一个会话对象再也不打开了（文件确实落盘了）
    s._doc_watch_inst = watch
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b3", "name": "Bash", "input": {"command": "build"}}]}})
    deck3 = _write(tmp_path / "deck3.pptx")
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b3", "content": "deck3.pptx"}]}})
    assert watch.wait_idle(0.5) and rec.paths == [deck, deck2]


def test_the_real_hook_hands_over_the_panel_types_and_the_opener(tmp_path, monkeypatch):
    """自动打开认的类型取自 doc 域（doc_tools.AUTO_OPEN_EXTS）——面板多支持一种格式，这边
    自动跟上。它是底表 doc_anchor.EXT_KIND 减去两类：面板渲染不了的（PANEL_UNRENDERED：
    旧格式与 CSV），与纯文本类（txt / json：面板能显示，但一律不自动打开——2026-12-06
    用户令）。md 在里面，它就是 AI 的交付物本身。打开入口就是 open_in_panel，带会话号。"""
    s = HarnessSession.__new__(HarnessSession)
    s.sid = "sid-x"
    exts, images, opener = HarnessSession._doc_panel_hook(s)
    text = {e for e, k in EXT_KIND.items() if k == KIND_TEXT}
    expected = tuple(sorted(e for e, k in EXT_KIND.items()
                            if e not in dt.PANEL_UNRENDERED and k != KIND_TEXT))
    assert text == {"json", "txt"}                       # 底表里的纯文本类就这两种
    assert tuple(sorted(exts)) == expected == dt.AUTO_OPEN_EXTS
    assert {"doc", "xls", "csv", "ppt"} == set(dt.PANEL_UNRENDERED) <= set(EXT_KIND)   # 都是底表里的
    assert not set(dt.PANEL_UNRENDERED) & set(exts)     # 面板渲染不了的不认
    assert not text & set(exts)                         # txt / json：一律不自动打开
    assert tuple(sorted(images)) == tuple(sorted(e for e, k in EXT_KIND.items() if k == KIND_IMAGE))
    assert dt.AUTO_OPEN_IMAGE_EXTS == tuple(sorted(images))
    # 办公文档、图片与 md 在名单里；真不在名单里的仍不认。宏启用 / 模板 / 放映的变体
    # （用户原话「允许打开xlsm 以及其他类似的拓展文件」）面板能渲染，所以也在里面
    assert {"pptx", "docx", "pdf", "png", "svg", "md"} <= set(exts)
    assert {"xlsm", "xltx", "xltm", "docm", "dotx", "dotm",
            "pptm", "potx", "potm", "ppsx", "ppsm"} <= set(exts)
    assert not {"py", "zip", "csv", "txt", "json"} & set(exts)
    assert set(images) <= set(exts)
    seen = []
    monkeypatch.setattr(dt, "open_in_panel", lambda path, sid=None: seen.append((path, sid)) or (True, ""))
    assert opener("D:\\x\\Deck.pptx") == (True, "")
    assert seen == [("D:\\x\\Deck.pptx", "sid-x")]
    # 不自动打开 ≠ 面板显示不了：打开入口的校验认的是整张类型表，txt / json 照常放行
    # （AI 主动打开走的就是它）
    _p, kind = st.validate_path(str(_write(tmp_path / "notes.txt")))
    assert kind == KIND_TEXT


def test_the_watch_error_note_is_capped_per_time_window_not_forever(monkeypatch):
    """接线点的异常按时间窗限流：一个窗口内每个接线点只报前几次（带栈），窗口过了
    重新计。原来只按次数封顶、计数又是进程级的——头一个会话就能把额度用光，之后
    任何会话的同类异常都永远静默，正是这条日志要防的「静默失效」。"""
    from src.harness import session as hs
    said = []
    monkeypatch.setattr(hs, "_doc_watch_errs", {})
    monkeypatch.setattr(hs.log, "warning", lambda msg, *a, **k: said.append(msg % a if a else msg))
    clock = [1000.0]
    monkeypatch.setattr(hs, "_doc_watch_now", lambda: clock[0])
    for _ in range(hs._DOC_WATCH_ERR_MAX + 2):
        hs._doc_watch_note("回合结束")
    assert len(said) == hs._DOC_WATCH_ERR_MAX and "本时间窗第 1 次" in said[0]
    hs._doc_watch_note("工具返回")
    assert len(said) == hs._DOC_WATCH_ERR_MAX + 1                 # 另一个接线点各算各的
    clock[0] += hs._DOC_WATCH_ERR_WINDOW - 1
    hs._doc_watch_note("回合结束")
    assert len(said) == hs._DOC_WATCH_ERR_MAX + 1                 # 窗口还没过：仍静默
    clock[0] += 1
    hs._doc_watch_note("回合结束")
    assert len(said) == hs._DOC_WATCH_ERR_MAX + 2 and "本时间窗第 1 次" in said[-1]   # 过了：重新报


def test_types_the_panel_cannot_render_are_not_opened(tmp_path, monkeypatch):
    """数据分析的常见流程：先落一个中间 CSV，再出图。CSV 在锚点底表里（read_document
    当表格读），但面板渲染不了（字节流直接喂给只认 xlsx 的引擎）——认了它，面板停在
    渲染失败的 CSV 上，之后的图按「办公文档优先」永远不显示。类型用真实接线的那一份。"""
    s = HarnessSession.__new__(HarnessSession)
    s.sid = "sid-csv"
    exts, images, _opener = HarnessSession._doc_panel_hook(s)
    rec = Recorder()
    w = dw.DocWatch(str(tmp_path), exts, images, rec)
    _write(tmp_path / "out" / "data.csv")
    w.on_tool_use("b1", "Bash", ["python clean.py"])
    w.on_tool_result("b1", "wrote out/data.csv")
    assert w.wait_idle() and rec.paths == [] and w._turn_office is False
    png = _write(tmp_path / "out" / "chart.png")
    w.on_tool_use("b2", "Bash", ["python plot.py"])
    w.on_tool_result("b2", "out/chart.png")
    assert w.wait_idle() and rec.paths == [png]
    rec2 = Recorder()                                  # 对照：同一种流程换成面板认的类型
    w2 = dw.DocWatch(str(tmp_path), exts, images, rec2)
    book = _write(tmp_path / "out" / "data.xlsx")
    w2.on_tool_use("b1", "Bash", ["python clean.py"])
    w2.on_tool_result("b1", "wrote out/data.xlsx")
    assert w2.wait_idle() and rec2.paths == [book]
    png2 = _write(tmp_path / "out" / "chart2.png")
    w2.on_tool_use("b2", "Bash", ["python plot.py"])
    w2.on_tool_result("b2", "out/chart2.png")
    assert w2.wait_idle() and rec2.paths == [book] and os.path.isfile(png2)   # 表格不被图顶走


def test_hook_degrades_when_the_doc_domain_is_missing(tmp_path, monkeypatch):
    """doc 域不在：钩子返回空，监视随之关闭——事件照喂、文件照写，打开入口一次不调。"""
    real = builtins.__import__

    def no_doc(name, *a, **k):
        if name == "src.doc" or name.startswith("src.doc."):
            raise ImportError("No module named %r" % name)
        return real(name, *a, **k)

    s = HarnessSession.__new__(HarnessSession)
    s.sid = "sid-y"
    monkeypatch.setattr(builtins, "__import__", no_doc)
    # 三项都是空 / None：(自动打开认的类型, 其中图片的, 打开入口)——监视只认 exts 与
    # opener，但形状必须与域在时一致，调用处是按位置解包的
    assert HarnessSession._doc_panel_hook(s) == ((), (), None)
    s.cwd = str(tmp_path)
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "build"}}]}})
    doc = _write(tmp_path / "Deck.pptx")
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b1", "content": "done"}]}})
    s._doc_watch_result({"result": "done %s" % doc})
    assert s._doc_watch_inst._enabled is False
    monkeypatch.undo()                             # 对照：doc 域回来之后——换一个会话、钩子换成
    s2, rec = _session(tmp_path, monkeypatch)      # 记录器——同一套喂法照开
    s2._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "build"}}]}})
    s2._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b1", "content": "done"}]}})
    assert s2._doc_watch_inst.wait_idle()
    assert rec.paths == [doc]


# ---- 结构守卫：事件循环真的会喂 ----

def _session_source():
    with open(os.path.join(ROOT, "src", "harness", "session.py"), encoding="utf-8-sig") as f:
        return f.read()


def _self_calls(fn, attr):
    return [n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == attr and isinstance(n.func.value, ast.Name) and n.func.value.id == "self"]


def _attr_calls(fn, attr):
    return [n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == attr]


def _in_if_body(if_node, node):
    """node 在这个 if 为真的分支里（elif / else 分支不算）。"""
    return any(x is node for stmt in if_node.body for x in ast.walk(stmt))


def _guarded_call(call, parents):
    """调用是一条表达式语句，这条语句直接位于某个 try 的 body 里，且这个 try 有
    接 Exception 的 except（裸 except 也算）。沿父链判——事件循环整体还包在一个大
    try 里，按「在不在某个 try 的子树里」判的话，把这里的小 try 去掉也不报。
    只看「在不在 try 里」也不够：把 except 改窄、或者换成 try/finally，监视抛出来
    的运行期错误照样拦不住，守卫却都不报。"""
    stmt = parents.get(id(call))
    if not isinstance(stmt, ast.Expr):
        return False
    holder = parents.get(id(stmt))
    if not isinstance(holder, ast.Try) or not any(s is stmt for s in holder.body):
        return False
    for h in holder.handlers:
        if h.type is None:
            return True
        if any(isinstance(t, ast.Name) and t.id in ("Exception", "BaseException") for t in ast.walk(h.type)):
            return True
    return False


def _assigns_none_to(fn, attr):
    """fn 里有 `self.<attr> = None` 这句赋值。"""
    return any(isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and n.value.value is None
               and any(isinstance(t, ast.Attribute) and t.attr == attr and isinstance(t.value, ast.Name)
                       and t.value.id == "self" for t in n.targets)
               for n in ast.walk(fn))


def _is_watch_read(node):
    """`getattr(self, "_doc_watch_inst", …)` 或 `self._doc_watch_inst`。"""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" \
            and len(node.args) >= 2:
        a0, a1 = node.args[0], node.args[1]           # (self, "_doc_watch_inst", …)
        return (isinstance(a0, ast.Name) and a0.id == "self"
                and isinstance(a1, ast.Constant) and a1.value == "_doc_watch_inst")
    return (isinstance(node, ast.Attribute) and node.attr == "_doc_watch_inst"
            and isinstance(node.value, ast.Name) and node.value.id == "self")


def _closes_watch(fn):
    """fn 里把 self._doc_watch_inst 取进一个局部变量，再对**那个变量**调 close()。
    不按「函数里有没有 `.close(`」判——close() 里关别的东西也算数的话，把监视那两行
    删掉守卫照样绿。"""
    names = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Assign) and _is_watch_read(n.value):
            names.update(t.id for t in n.targets if isinstance(t, ast.Name))
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "close"
               and isinstance(n.func.value, ast.Name) and n.func.value.id in names
               for n in ast.walk(fn))


def wiring_problems(src):
    """事件循环的三处调用、发消息处的回合边界、五个接线方法——少一处 / 挪了分支 /
    没包 try（或 except 不接 Exception）都报。解析失败直接抛（不许静默跳过）。"""
    tree = ast.parse(src)
    parents = {id(c): p for p in ast.walk(tree) for c in ast.iter_child_nodes(p)}
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "HarnessSession")
    methods = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}
    problems = []
    # 事件循环按「调 self._tool_track 的方法」定位（Agent Teams 的会话级工具跟踪——
    # 原先按 _audit_tally 定位，审计随三角色退役）
    loop = [m for m in methods.values() if _self_calls(m, "_tool_track")]
    if len(loop) != 1:
        return ["事件循环定位不到：调用 self._tool_track 的方法有 %d 个" % len(loop)]
    loop = loop[0]
    for attr, needle in (("_doc_watch_tool_use", "typ == 'assistant'"),
                         ("_doc_watch_tool_result", "typ == 'user'"),
                         ("_doc_watch_result", "typ == 'result'")):
        sites = _self_calls(loop, attr)
        if len(sites) != 1:
            problems.append("事件循环里 self.%s(…) 应恰好 1 处，现有 %d 处" % (attr, len(sites)))
            continue
        guards = [ast.unparse(i.test) for i in ast.walk(loop)
                  if isinstance(i, ast.If) and _in_if_body(i, sites[0])]
        if not any(needle in g for g in guards):
            problems.append("self.%s(…) 不在「%s」分支里（外层条件：%s）" % (attr, needle, guards))
        if not _guarded_call(sites[0], parents):
            problems.append("self.%s(…) 没有 try/except Exception 直接包着——它一抛就打断会话的事件循环" % attr)
    # 发消息的方法按「调 _is_machine_note 的方法」定位（原先按 _audit_boundary_reset）
    senders = [m for m in methods.values()
               if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                      and n.func.id == "_is_machine_note" for n in ast.walk(m))]
    if len(senders) != 1:
        problems.append("发消息的方法定位不到：调用 _is_machine_note 的方法有 %d 个" % len(senders))
    else:
        sites = _self_calls(senders[0], "_doc_watch_boundary")
        if len(sites) != 1:
            problems.append("发消息的方法里 self._doc_watch_boundary() 应恰好 1 处，现有 %d 处" % len(sites))
    for method, entry in (("_doc_watch_tool_use", "on_tool_use"), ("_doc_watch_tool_result", "on_tool_results"),
                          ("_doc_watch_result", "on_result_text"), ("_doc_watch_boundary", "on_boundary")):
        m = methods.get(method)
        if m is None:
            problems.append("缺 HarnessSession.%s" % method)
        elif not _attr_calls(m, entry):
            problems.append("HarnessSession.%s 里没有调 DocWatch.%s" % (method, entry))
    # 生命周期：close() 关监视（它的打开线程握着会话对象，不关整个会话回收不掉）；
    # start() 经 _doc_watch_reset 换新的，旧的先叫停（close() 叫停过的监视被复活后的
    # 会话接着用的话，再也不自动打开；旧的不叫停，两条打开线程各自往面板推）
    close_fn, start_fn, reset_fn = methods.get("close"), methods.get("start"), methods.get("_doc_watch_reset")
    if close_fn is None or not _closes_watch(close_fn):
        problems.append("HarnessSession.close 没有关文档监视——它的打开线程握着会话对象，整个会话回收不掉")
    if start_fn is None or not _self_calls(start_fn, "_doc_watch_reset"):
        problems.append("HarnessSession.start 没有换新的文档监视——close() 叫停过的那个会被复活后的会话接着用")
    if reset_fn is None or not _closes_watch(reset_fn):
        problems.append("HarnessSession._doc_watch_reset 没有关旧的文档监视——两条打开线程会各自往面板推")
    if reset_fn is None or not _assigns_none_to(reset_fn, "_doc_watch_inst"):
        problems.append("HarnessSession._doc_watch_reset 没有把文档监视置空")
    return problems


def test_event_loop_is_wired_to_the_watch():
    assert wiring_problems(_session_source()) == []


def _swap(src, old, new):
    """按源码文件自己的行尾替换一次；返回 (新源码, 换到了没有)。"""
    for nl in ("\r\n", "\n"):
        a, b = old.replace("\n", nl), new.replace("\n", nl)
        if a in src:
            return src.replace(a, b, 1), True
    return src, False


_RESULT_TRY = ("                    try:\n"
               "                        self._doc_watch_result(o)\n"
               "                    except Exception:\n"
               "                        _doc_watch_note(\"回合结束\")\n")
_TOOL_RESULT_TRY = ("                    try:\n"
                    "                        self._doc_watch_tool_result(o)\n"
                    "                    except Exception:\n"
                    "                        _doc_watch_note(\"工具返回\")\n")
_TOOL_USE_TRY = ("                    try:\n"
                 "                        self._doc_watch_tool_use(o)\n"
                 "                    except Exception:\n"
                 "                        _doc_watch_note(\"工具调用\")\n")

# (短 id, 要换掉的源码片段, 换成, 守卫应当报的那一句)
_WIRES = [
    ("result_call_removed", _RESULT_TRY, "                    pass\n",
     "self._doc_watch_result(…) 应恰好 1 处，现有 0 处"),
    ("tool_use_call_removed", _TOOL_USE_TRY, "                    pass\n",
     "self._doc_watch_tool_use(…) 应恰好 1 处，现有 0 处"),
    ("tool_result_call_removed", _TOOL_RESULT_TRY, "                    pass\n",
     "self._doc_watch_tool_result(…) 应恰好 1 处，现有 0 处"),
    ("boundary_removed",
     "            if boundary:\n"
     "                self._doc_watch_boundary()\n",
     "            if boundary:\n"
     "                pass\n",
     "self._doc_watch_boundary() 应恰好 1 处，现有 0 处"),
    # 这两个样本只认代码那一行：`if typ == "…":` 在 session.py 里各只出现一次，不必拿
    # 下一行的注释当锚点——锚点一碰注释，那条注释就永远改不了了
    ("moved_out_of_user_branch",
     '                if typ == "user":\n',
     '                if typ == "user_never":\n',
     "不在「typ == 'user'」分支里"),
    ("moved_out_of_result_branch",
     '                if typ == "result":\n',
     '                if typ == "result_never":\n',
     "不在「typ == 'result'」分支里"),
    # 小 try 去掉之后调用仍在外层的大 try 里——按「在不在某个 try 的子树里」判的守卫
    # 这里不报，样本专门钉住这一点
    ("tool_use_try_removed",
     _TOOL_USE_TRY,
     "                    self._doc_watch_tool_use(o)\n",
     "没有 try/except Exception 直接包着"),
    ("result_try_replaced_by_if",
     _RESULT_TRY,
     "                    if True:\n"
     "                        self._doc_watch_result(o)\n",
     "没有 try/except Exception 直接包着"),
    ("tool_result_try_without_except",
     _TOOL_RESULT_TRY,
     "                    try:\n"
     "                        self._doc_watch_tool_result(o)\n"
     "                    finally:\n"
     "                        pass\n",
     "没有 try/except Exception 直接包着"),
    ("tool_use_except_narrowed",
     _TOOL_USE_TRY,
     "                    try:\n"
     "                        self._doc_watch_tool_use(o)\n"
     "                    except KeyError:\n"
     "                        pass\n",
     "没有 try/except Exception 直接包着"),
    ("tool_use_no_longer_reaches_the_watch",
     "w.on_tool_use(", "w._never(",
     "HarnessSession._doc_watch_tool_use 里没有调 DocWatch.on_tool_use"),
    ("tool_result_no_longer_reaches_the_watch",
     ".on_tool_results(", "._never(",
     "HarnessSession._doc_watch_tool_result 里没有调 DocWatch.on_tool_results"),
    ("boundary_no_longer_reaches_the_watch",
     "w.on_boundary()", "w._never()",
     "HarnessSession._doc_watch_boundary 里没有调 DocWatch.on_boundary"),
    ("start_no_longer_resets_the_watch",
     "        self._doc_watch_reset()\n        self.alive = True\n", "        self.alive = True\n",
     "HarnessSession.start 没有换新的文档监视"),
    ("reset_no_longer_closes_the_old_watch",
     "            try:\n"
     "                w.close()\n"
     "            except Exception:\n"
     "                _doc_watch_note(\"旧监视的关闭\")\n",
     "            pass\n",
     "HarnessSession._doc_watch_reset 没有关旧的文档监视"),
    ("reset_no_longer_clears_the_watch",
     "                _doc_watch_note(\"旧监视的关闭\")\n"
     "        self._doc_watch_inst = None\n",
     "                _doc_watch_note(\"旧监视的关闭\")\n"
     "        self._doc_watch_inst = self\n",
     "HarnessSession._doc_watch_reset 没有把文档监视置空"),
    ("close_no_longer_stops_the_watch",
     "            if w is not None:\n                w.close()\n",
     "            if w is not None:\n                pass\n",
     "HarnessSession.close 没有关文档监视"),
]


@pytest.mark.parametrize("old, new, expect", [row[1:] for row in _WIRES], ids=[row[0] for row in _WIRES])
def test_wiring_guard_goes_red_on_mutated_copies(old, new, expect):
    """守卫会报：把源码字符串在内存里改坏（不落盘、不碰真实文件），逐项确认报的
    就是那一处。样本对不上源码时「变异没换到」先红——守卫不许对着过期的样本空转。"""
    src = _session_source()
    bad, hit = _swap(src, old, new)
    assert hit, "变异没对上源码——样本过期了"
    problems = wiring_problems(bad)
    assert any(expect in p for p in problems), problems


def test_wiring_guard_reports_source_that_does_not_parse():
    with pytest.raises(SyntaxError):
        wiring_problems("def broken(:\n")


# ---------------------------------------------------------------------
# 7. doc 域：统一打开入口与内部通道
# ---------------------------------------------------------------------

class _Resp:
    """_open_or_refetch 失败时返回的响应：只需要 get_json()（不依赖 Flask 的应用上下文）。"""

    def __init__(self, data):
        self._data = data

    def get_json(self):
        return self._data


def test_open_in_panel_single_process(monkeypatch, tmp_path):
    doc = _write(tmp_path / "Deck.pptx")
    monkeypatch.setattr(dt, "in_worker", lambda: False)
    seen = []
    monkeypatch.setattr(api, "_open_or_refetch",
                        lambda p, at, sid=None: seen.append((p, at, sid)) or (p, "pptx", {"units": [1]}, None))
    # 会话号必须一路带到打开流程：单进程形态下所有会话都在本进程里，这里漏了它就
    # 没有任何会话分流——后台会话落的文件会顶掉用户正在看的那一页
    assert dt.open_in_panel(doc, "sid-1") == (True, "")
    assert seen == [(doc, "", "sid-1")]
    # 路径校验在进入打开流程之前、不依赖应用上下文（本用例就不在任何应用上下文里，
    # 单进程形态下的监视线程同样不在）：文件不存在 / 类型不支持给的是干净的说明
    seen.clear()
    ok, why = dt.open_in_panel(str(tmp_path / "nope.pptx"), "sid-1")
    assert ok is False and why.startswith("文件不存在") and seen == []
    ok, why = dt.open_in_panel(_write(tmp_path / "a.zip"), "sid-1")
    assert ok is False and "不支持的文档类型" in why and seen == []
    # 打开流程自己报的错：文案带出来
    monkeypatch.setattr(api, "_open_or_refetch",
                        lambda p, at, sid=None: (p, "", None, (_Resp({"ok": False, "err": "文档面板没有响应"}), 504)))
    assert dt.open_in_panel(doc, "sid-1") == (False, "文档面板没有响应")
    # 等前端回传失败时 _open 用 jsonify 构造错误响应——在应用上下文之外那一步会抛，
    # 真实原因不能被「Working outside of application context」遮掉
    def no_ctx(p, at, sid=None):
        raise RuntimeError("Working outside of application context.\n\nThis typically means …")

    monkeypatch.setattr(api, "_open_or_refetch", no_ctx)
    assert dt.open_in_panel(doc, "sid-1") == (False, "文档面板没有响应")

    def boom(p, at, sid=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(api, "_open_or_refetch", boom)
    ok, why = dt.open_in_panel(doc, "sid-1")
    assert ok is False and why == "RuntimeError: boom"         # 别的异常：原样带出，不冒泡


def test_open_in_panel_in_worker_goes_through_the_bridge(monkeypatch):
    monkeypatch.setattr(dt, "in_worker", lambda: True)
    seen = []
    monkeypatch.setattr(dt, "_bridge",
                        lambda op, timeout=10.0, **payload: seen.append((op, timeout, payload)) or {"ok": True})
    assert dt.open_in_panel("D:\\x\\Deck.pptx", "sid-1") == (True, "")
    assert seen == [("open", st.WAIT_OPEN + 10.0, {"sid": "sid-1", "path": "D:\\x\\Deck.pptx"})]
    assert dt.open_in_panel("D:\\x\\Deck.pptx", "sid-1", timeout=3)[0] is True
    assert seen[-1][1] == 13.0                                       # 自定等待也留出通道余量
    # 主进程判定「面板里已经是这一份且没变」时没有推打开请求：说明里据实带出来，
    # 监视线程的日志才不会把「没动」记成「打开了」
    monkeypatch.setattr(dt, "_bridge",
                        lambda op, timeout=10.0, **payload: {"ok": True, "shown": True, "path": payload["path"]})
    ok, why = dt.open_in_panel("D:\\x\\Deck.pptx", "sid-1")
    assert ok is True and why == "面板里已经是这一份且没变，没有动"

    def rejected(op, timeout=10.0, **payload):
        raise urllib.error.HTTPError("u", 400, "BAD REQUEST", {}, io.BytesIO(
            '{"ok": false, "err": "文件不存在：D:\\\\x\\\\nope.pptx"}'.encode("utf-8")))

    monkeypatch.setattr(dt, "_bridge", rejected)
    assert dt.open_in_panel("D:\\x\\nope.pptx", "sid-1") == (False, "文件不存在：D:\\x\\nope.pptx")

    def down(op, timeout=10.0, **payload):
        raise RuntimeError("读不到后端地址（endpoint.json）")

    monkeypatch.setattr(dt, "_bridge", down)
    assert dt.open_in_panel("D:\\x\\Deck.pptx", "sid-1") == (False, "RuntimeError: 读不到后端地址（endpoint.json）")


@pytest.fixture
def client():
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(api.bp)
    st.reset_all()
    yield app.test_client()
    st.reset_all()


def _internal(client, body, secret="s3cret"):
    return client.post(BRIDGE, json=body, headers={"X-FC-Internal": secret})


def test_bridge_open_needs_the_secret_and_a_path(client):
    assert _internal(client, {"op": "open", "sid": "s", "path": "x"}, secret="").status_code == 403
    st.set_internal_secret("s3cret")
    assert _internal(client, {"op": "open", "sid": "s"}).status_code == 400
    assert _internal(client, {"op": "open", "sid": "s", "path": ""}).status_code == 400


def test_bridge_opens_through_the_same_channel_as_open_document(client, monkeypatch, tmp_path):
    st.set_internal_secret("s3cret")
    doc = _write(tmp_path / "Deck.pptx")
    monkeypatch.setattr(api, "request_base_dir", lambda: str(tmp_path))
    seen = []

    def fake_open(p, at, sid=None):
        seen.append((p, at, sid))
        return p, "pptx", {"units": [1]}, None

    monkeypatch.setattr(api, "_open_or_refetch", fake_open)
    r = _internal(client, {"op": "open", "sid": "sid-W", "path": doc})
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "path": doc, "kind": "pptx"}
    assert seen == [(doc, "", "sid-W")]               # 发起它的会话号跟着往下走


def test_bridge_open_rejects_what_the_panel_cannot_show(client, monkeypatch, tmp_path):
    st.set_internal_secret("s3cret")
    monkeypatch.setattr(api, "request_base_dir", lambda: str(tmp_path))
    monkeypatch.setattr(api, "_open_or_refetch", lambda p, at, sid=None: pytest.fail("不该走到打开"))
    assert _internal(client, {"op": "open", "sid": "s", "path": str(tmp_path / "nope.pptx")}).status_code == 400
    assert _internal(client, {"op": "open", "sid": "s", "path": _write(tmp_path / "a.zip")}).status_code == 400
    assert _internal(client, {"op": "open", "sid": "s", "path": "\\\\srv\\share\\a.pptx"}).status_code == 400
    doc = _write(tmp_path / "b.docx")                   # 对照：能显示的走到打开
    monkeypatch.setattr(api, "_open_or_refetch", lambda p, at, sid=None: (p, "docx", {"units": [1]}, None))
    assert _internal(client, {"op": "open", "sid": "s", "path": doc}).status_code == 200


def test_bridge_leaves_the_panel_alone_when_it_already_shows_this_version(client, monkeypatch, tmp_path):
    """AI 主动 open_document / show_in_viewer 打开并定位过的文档，不该被自动打开顶回
    第 1 页：面板显示的就是这一份、文件也没变 → 不动。"""
    st.set_internal_secret("s3cret")
    monkeypatch.setattr(api, "request_base_dir", lambda: str(tmp_path))
    seen = []

    def fake_open(p, at, sid=None):
        seen.append((p, at))
        return p, "pptx", {"units": [1]}, None

    monkeypatch.setattr(api, "_open_or_refetch", fake_open)
    doc = _write(tmp_path / "Deck.pptx")
    assert _internal(client, {"op": "open", "sid": "sid-W", "path": doc}).get_json()["ok"] is True
    assert seen == [(doc, "")]
    st.view_set(doc, "pptx", "slide-3", {"text": "x"})          # AI 刚定位过
    st.index_store(doc, st.revision_of(doc), {"path": doc}, [{"t": "x"}])
    seen.clear()
    r = _internal(client, {"op": "open", "sid": "sid-W", "path": doc})
    assert r.status_code == 200 and r.get_json()["shown"] is True
    assert seen == [] and st.view_get()["at"] == "slide-3"
    _touch(doc)                                                # 对照 1：文件变了 → 重新打开
    r = _internal(client, {"op": "open", "sid": "sid-W", "path": doc})
    assert "shown" not in r.get_json() and seen == [(doc, "")]
    other = _write(tmp_path / "Other.pptx")
    st.view_set(other, "pptx", "", {"text": ""})               # 对照 2：面板在看别的 → 打开
    seen.clear()
    r = _internal(client, {"op": "open", "sid": "sid-W", "path": doc})
    assert "shown" not in r.get_json() and seen == [(doc, "")]
    st.view_set(doc, "pptx", "", {"text": ""})                 # 对照 3：显示着它但索引里没有 → 打开
    st.index_drop(doc)
    seen.clear()
    r = _internal(client, {"op": "open", "sid": "sid-W", "path": doc})
    assert "shown" not in r.get_json() and seen == [(doc, "")]


def test_bridge_still_pushes_when_the_panel_belongs_to_another_session(client, monkeypatch, tmp_path):
    """「面板里已经是这一份、不动」只对发起这次打开的那个会话成立。面板里这一份记在
    别的会话名下（视图状态带着那个会话号）时照常推帧——前端对别的会话的打开只记到那个
    会话名下、不动当前面板。原先一律在这里判「不动」，切到后台会话时面板里没有它。"""
    st.set_internal_secret("s3cret")
    monkeypatch.setattr(api, "request_base_dir", lambda: str(tmp_path))
    seen = []

    def fake_open(p, at, sid=None):
        seen.append((p, at, sid))
        return p, "pptx", {"units": [1]}, None

    monkeypatch.setattr(api, "_open_or_refetch", fake_open)
    doc = _write(tmp_path / "Deck.pptx")
    st.view_set(doc, "pptx", "slide-3", {"text": ""}, "sid-A")   # 会话 A 的面板里开着它，AI 定位过
    st.index_store(doc, st.revision_of(doc), {"path": doc}, [{"t": "x"}])
    r = _internal(client, {"op": "open", "sid": "sid-B", "path": doc})    # 后台会话 B 也要开它
    assert r.status_code == 200 and "shown" not in r.get_json()
    assert seen == [(doc, "", "sid-B")]                # 照常走打开，发起它的会话号跟着往下走
    assert st.view_get()["at"] == "slide-3"            # 这一层不碰视图状态：面板里 A 定位过的页面没动
    seen.clear()
    r = _internal(client, {"op": "open", "sid": "sid-A", "path": doc})    # 对照：就是 A 自己的 → 不动
    assert r.get_json()["shown"] is True and seen == []
    st.view_set(doc, "pptx", "slide-3", {"text": ""})                      # 对照：视图状态没带会话号
    r = _internal(client, {"op": "open", "sid": "sid-C", "path": doc})     # 分不出是谁的 → 沿用旧口径：不动
    assert r.get_json()["shown"] is True and seen == []


# ---------------------------------------------------------------------
# 8. 真实链路：会话的接线方法 → 监视 → 钩子的打开入口 → open_in_panel（worker 分流）
#    → 真实 HTTP 内部通道 → 主进程真实打开流程（等前端回传）→ doc_open 帧推上 AI 流
#    → 回传唤醒等待方。doc 这条链路上没有替身；只有「前端」是一条队列（它回传的是
#    一份固定的解析结果）。跑真实事件循环的用例另把循环体里 8 个有副作用的外围方法
#    换成空转（见 _loop_session）。
# ---------------------------------------------------------------------

@pytest.fixture
def two_sides(tmp_path, monkeypatch):
    """三个角色各就各位，全在 pytest 进程里（不起子进程）：
    「主进程」= 线程里的真实 HTTP 服务器，只听回环的临时端口，挂着 doc 蓝图与内部密钥；
    「前端」  = 挂在 AI 流上的一条队列（SSE 路由给每个客户端的就是一条队列），收到
               doc_open 就按 onOpenRequest 的样子真实回传（live.mute 为真时不回传）；
    「worker」 = 当前线程——设了内部密钥，open_in_panel 走 bridge 分流。"""
    from flask import Flask
    from werkzeug.serving import make_server
    import urllib.request
    import src.app_state as app_state

    # 不走系统代理：urllib 在 Windows 上优先读注册表里的代理设置，带密钥头的回环请求
    # 若被发给本机代理进程，结果就取决于这台机器配了什么。换成一个不带代理的 opener
    # （被测代码用的是全局那一个；用例后还原）
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    monkeypatch.setattr(urllib.request, "_opener", direct)

    st.reset_all()
    st.set_internal_secret("s3cret")
    monkeypatch.setenv(dt.SECRET_ENV, "s3cret")
    app = Flask(__name__)
    app.register_blueprint(api.bp)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    base = "http://127.0.0.1:%d" % server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    live = types.SimpleNamespace(frames=[], done=queue.Queue(), q=queue.Queue(), mute=False)
    try:
        endpoint = tmp_path / "endpoint.json"             # 锚点在沙箱里，不碰真实的那个
        endpoint.write_text(json.dumps({"url": base}), encoding="utf-8")
        monkeypatch.setenv("FC_ENDPOINT_FILE", str(endpoint))
        assert dt.in_worker() and dt.backend_url() == base, "前提不成立：没走 worker 分流 / 读不到后端地址"

        def front():
            while True:
                try:
                    f = live.q.get(timeout=30)
                    live.frames.append(f)
                    if f.get("action") != "doc_open" or f.get("cached"):
                        continue
                    if live.mute:
                        continue                            # 页面卡住：收到了，不回传
                    body = json.dumps({"req_id": f["req_id"], "ok": True,
                                       "document": {"path": f["path"], "kind": f.get("kind"),
                                                    "revision": f.get("revision"),
                                                    "units": [{"at": "p:1", "text": "x"}]}}
                                      ).encode("utf-8")
                    req = urllib.request.Request(base + "/api/doc/report_open", data=body, method="POST",
                                                 headers={"Content-Type": "application/json"})
                    with direct.open(req, timeout=10) as r:
                        live.done.put(r.status)
                except queue.Empty:
                    return
                except Exception as e:                    # 线程里的异常没人接：交给断言那一侧
                    live.done.put(e)

        app_state._ai_clients.append(live.q)
        threading.Thread(target=front, daemon=True).start()
        yield live
    finally:
        if live.q in (getattr(app_state, "_ai_clients", None) or []):
            app_state._ai_clients.remove(live.q)
        server.shutdown()
        server.server_close()
        st.reset_all()


def test_the_whole_chain_from_the_watch_to_the_panel(two_sides, tmp_path, monkeypatch):
    """整条链一次跑通，没有一处替身：监视、钩子、bridge 分流、内部通道路由、打开流程、
    等待与回传都是线上那一份。AI 没有调任何工具——只是文件落了盘。"""
    real_hook = HarnessSession._doc_panel_hook              # 真钩子（_session 默认会换成假的）
    s, _rec = _session(tmp_path, monkeypatch, hook=real_hook)
    doc = tmp_path / "out" / "Deck.pptx"
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "python build.py"}}]}})
    _write(doc)                                             # 工具返回之前文件落盘
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b1", "content": "done"}]}})
    assert s._doc_watch_inst.wait_idle(20), "打开没有在时限内做完"
    frame = next(f for f in two_sides.frames if f.get("action") == "doc_open")
    assert frame["path"] == str(doc) and frame["req_id"]     # 面板要打开的就是刚落盘的那一份
    assert "silent" not in frame and "cached" not in frame and "at" not in frame   # 真·打开，不是静默取内容
    assert frame["sid"] == "sid-test"                       # 是哪个会话的：前端据此不动别的会话的面板
    assert frame["revision"] == st.revision_of(str(doc))    # 后端认定的那一版：前端据此决定要不要重载
    assert two_sides.done.get(timeout=10) == 200            # 前端回传被等待方接住了
    assert st.view_get()["path"] == str(doc)                # 面板视图指向它
    entry = st.index_get(str(doc))
    assert entry is not None and entry.get("revision") == frame["revision"]   # 索引登记的是前端回传的那一版
    assert not any(f.get("action") == "doc_open" and "sid" not in f for f in two_sides.frames)


def test_an_unresponsive_panel_reports_failure_to_the_worker(two_sides, tmp_path, monkeypatch):
    """对照：前端不回传（页面卡住）。主进程等满 WAIT_OPEN 就回失败，worker 这边拿到
    False 和中文原因——路由里「打开失败就原样回错误」那一句要是删了（前端超时也回
    ok），worker 会以为打开了。"""
    monkeypatch.setattr(st, "WAIT_OPEN", 0.5)
    two_sides.mute = True
    doc = _write(tmp_path / "Deck.pptx")
    n = len(two_sides.frames)
    ok, why = dt.open_in_panel(doc, "sid-e2e")
    assert ok is False and "面板" in why, (ok, why)
    assert len(two_sides.frames) == n + 1 and st.view_get()["path"] == ""
    assert st.index_get(doc) is None                       # 失败的打开不留索引
    two_sides.mute = False                                 # 对照：前端回来了就真能开成
    assert dt.open_in_panel(doc, "sid-e2e") == (True, "")
    assert two_sides.done.get(timeout=10) == 200 and st.view_get()["path"] == doc


def test_the_panel_is_not_disturbed_while_it_shows_the_same_version(two_sides, tmp_path):
    """同一个文件再打开：面板里已是这一份且没变 → 不推帧、不顶回第 1 页；出了新一版
    → 重新推帧（用户看到的是当时那一版）。"""
    doc = _write(tmp_path / "Deck.pptx")
    assert dt.open_in_panel(doc, "sid-e2e") == (True, "")
    assert two_sides.done.get(timeout=10) == 200
    assert st.view_get()["path"] == doc
    n = len(two_sides.frames)
    st.view_set(doc, "pptx", "slide-3", {"text": ""})       # AI 用 show_in_viewer 定位过
    # 返回值据实说「没有动」：监视线程的日志不把它记成「打开了」
    assert dt.open_in_panel(doc, "sid-e2e") == (True, "面板里已经是这一份且没变，没有动")
    time.sleep(0.3)
    assert len(two_sides.frames) == n and st.view_get()["at"] == "slide-3"    # 没动
    _touch(doc)                                             # 新一版
    assert dt.open_in_panel(doc, "sid-e2e") == (True, "")
    assert two_sides.done.get(timeout=10) == 200 and len(two_sides.frames) == n + 1


def test_a_background_session_still_gets_its_document_on_record(two_sides, tmp_path):
    """后台会话要开的恰好是当前面板里那一份的同一版：照常推帧。推的是缓存命中的那一条
    （不等回传），带的是后台会话自己的会话号——前端据此只记到它名下、不动当前面板。
    原先主进程在这里判「面板里已经是这一份、不推」，那个会话名下什么都没记下。"""
    doc = _write(tmp_path / "Deck.pptx")
    assert dt.open_in_panel(doc, "sid-e2e") == (True, "")          # 先由前台会话开一次：索引里有了
    assert two_sides.done.get(timeout=10) == 200
    st.view_set(doc, "pptx", "slide-3", {"text": ""}, "sid-front")  # 前台会话的面板里开着它，AI 定位过
    n = len(two_sides.frames)
    assert dt.open_in_panel(doc, "sid-bg") == (True, "")           # 后台会话也要开它
    time.sleep(0.3)
    pushed = two_sides.frames[n:]
    assert len(pushed) == 1 and pushed[0]["sid"] == "sid-bg"
    assert pushed[0].get("cached") is True                         # 索引里已有这一版：不等回传
    v = st.view_get()
    assert v["at"] == "slide-3" and v["sid"] == "sid-front"        # 当前面板没动，还是前台会话的
    # 对照：前台会话自己再开同一版 → 不推帧
    n = len(two_sides.frames)
    assert dt.open_in_panel(doc, "sid-front") == (True, "面板里已经是这一份且没变，没有动")
    time.sleep(0.3)
    assert len(two_sides.frames) == n


def test_a_missing_document_reports_why_without_touching_the_panel(two_sides, tmp_path):
    """对照：文件不在了，worker 这边拿到的是主进程给的中文原因，面板不受影响。"""
    n = len(two_sides.frames)
    ok, why = dt.open_in_panel(str(tmp_path / "nope.pptx"), "sid-e2e")
    assert ok is False and why.startswith("文件不存在"), (ok, why)
    assert len(two_sides.frames) == n and st.view_get()["path"] == ""


class _Script:
    """假的 CLI 子进程的 stdout：按剧本逐行吐 stream-json；在产出第 i 行**之前**
    先执行挂在那一步的动作（让文件恰好在 tool_use 之后、tool_result 之前落盘）。"""

    def __init__(self, rows, before=None):
        self.rows, self.before, self.i = rows, before or {}, 0

    def __iter__(self):
        return self

    def __next__(self):
        if self.i >= len(self.rows):
            raise StopIteration
        act = self.before.get(self.i)
        if act:
            act()
        row = (json.dumps(self.rows[self.i], ensure_ascii=False) + "\n").encode("utf-8")
        self.i += 1
        return row


def _loop_session(tmp_path, monkeypatch, rows, before=None):
    """能跑真实 _reader_loop 的最小会话：循环体里**有副作用的外围方法**（落元数据、
    推进度、取证日志）换成空转，事件循环与文档监视是线上那一份。"""
    import src.harness.session as hs
    s = HarnessSession.__new__(HarnessSession)
    s.sid, s.session_id, s.cwd = "sid-loop", "sess-loop", str(tmp_path)
    s.alive, s.busy, s._busy_lock = True, False, threading.RLock()
    s.live_model, s.last_result, s.scheme = None, None, None
    s._bg_tasks, s._bg_shells, s._bg_tool_desc, s._held = {}, {}, {}, False
    s._init_n = 0
    s._doc_watch_inst = None
    emitted = []
    noop = lambda *a, **k: None      # noqa: E731
    for name in ("sync_meta", "_turn_start", "_turn_end", "_check_peer_lines",
                 "_emit_task_mirror", "bg_in_flight_clear"):
        monkeypatch.setattr(s, name, noop, raising=False)
    monkeypatch.setattr(s, "emit", lambda o: emitted.append(o), raising=False)
    monkeypatch.setattr(hs, "_trace_append", noop)                     # 不落取证日志
    s._proc = types.SimpleNamespace(stdout=_Script(rows, before), stderr=io.BytesIO(b""), poll=lambda: 0)
    return s, emitted


def _loop_script(tmp_path, doc):
    """一个回合的剧本：待机 init → AI 调 Bash 生成文档 → 返回 → 回复里给出路径 → result。"""
    return [
        {"type": "system", "subtype": "init", "session_id": "sess-loop"},
        {"type": "assistant", "message": {"model": "m", "content": [
            {"type": "text", "text": "我先生成第一版"},
            {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "python build.py"}}]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "b1", "content": "done"}]}},
        {"type": "assistant", "message": {"model": "m", "content": [
            {"type": "text", "text": "已生成 %s" % doc}]}},
        {"type": "result", "subtype": "success", "session_id": "sess-loop", "result": "已生成 %s" % doc},
    ]


def test_the_real_event_loop_drives_the_watch(two_sides, tmp_path, monkeypatch):
    """事件循环本身（_reader_loop）真跑一遍：假的子进程按 stream-json 的约定吐一个
    回合的事件，AI 没有调任何打开工具，只是文件落了盘。证明的是「真实链路里 AI 这么
    走一遍，面板会被打开」——循环里那三处调用不只是存在于 AST 里。

    **工具返回时就打开**要单独钉：只看最终帧数的话，循环里「工具返回」那一处走不到也
    一样绿——回合兜底会打开同一份，帧数相同。所以在 result 行处理之前等帧到达。"""
    doc = tmp_path / "out" / "Deck.pptx"
    real_tool_result, real_result_hook = (HarnessSession._doc_watch_tool_result,
                                          HarnessSession._doc_watch_result)   # 换掉之前先留底
    marks = []
    opens = lambda: [f["path"] for f in two_sides.frames if f.get("action") == "doc_open"]  # noqa: E731

    def frame_before_result():                          # 跑在事件循环线程里：等打开线程把帧推出来
        deadline = time.time() + 15
        while time.time() < deadline and not opens():
            time.sleep(0.02)
        marks.append("frame" if opens() else "no-frame")

    s, emitted = _loop_session(tmp_path, monkeypatch, _loop_script(tmp_path, doc),
                               before={2: lambda: _write(doc), 4: frame_before_result})
    s._reader_loop()
    assert s._doc_watch_inst is not None and s._doc_watch_inst.wait_idle(20)
    assert marks == ["frame"]                           # result 之前帧就到了：来自「工具返回」那一处
    assert opens() == [str(doc)]                        # 工具返回时打开；回合兜底遇到同一版不重开
    assert two_sides.done.get(timeout=10) == 200
    assert s.last_result and s.last_result["type"] == "result" and s.alive is False   # 循环跑完了整个剧本
    assert any(e.get("kind") == "turn_complete" for e in emitted)

    # 对照：循环里「工具返回」那一处换成空转——到 result 之前一直是空的（帧不是从别的
    # 路径来的）；回合兜底那一处仍会打开它。上面那段要是退化成「回合结束才开」，这里
    # 与它的观察结果就一样了，所以上面等的是「result 之前」
    marks[:] = []
    doc2 = tmp_path / "out" / "Deck2.pptx"
    monkeypatch.setattr(HarnessSession, "_doc_watch_tool_result", lambda self, o: None)
    s2, _e = _loop_session(tmp_path, monkeypatch, _loop_script(tmp_path, doc2),
                           before={2: lambda: _write(doc2), 4: lambda: marks.append(len(opens()))})
    s2._reader_loop()
    assert s2._doc_watch_inst.wait_idle(20)
    assert marks == [1] and opens() == [str(doc), str(doc2)]
    for p in (doc, doc2):
        _age(p)                                       # 前几个回合的文件拨出 2 秒容差：别被后面回合的扫描算进去

    # 对照：AI 到最后才落盘、只在最终回复里给出路径——靠的是「回合兜底」那一处。
    # 把它换成空转就没有帧；换回来帧就有了
    monkeypatch.setattr(HarnessSession, "_doc_watch_tool_result", real_tool_result)
    late = tmp_path / "out" / "Late.pptx"
    monkeypatch.setattr(HarnessSession, "_doc_watch_result", lambda self, o: None)
    s3, _e = _loop_session(tmp_path, monkeypatch, _loop_script(tmp_path, late), before={4: lambda: _write(late)})
    s3._reader_loop()
    assert s3._doc_watch_inst.wait_idle(20)
    assert opens() == [str(doc), str(doc2)] and os.path.isfile(str(late))
    monkeypatch.setattr(HarnessSession, "_doc_watch_result", real_result_hook)
    _age(late)
    late2 = tmp_path / "out" / "Late2.pptx"
    s4, _e = _loop_session(tmp_path, monkeypatch, _loop_script(tmp_path, late2), before={4: lambda: _write(late2)})
    s4._reader_loop()
    assert s4._doc_watch_inst.wait_idle(20)
    assert opens() == [str(doc), str(doc2), str(late2)]


# ---------------------------------------------------------------------
# 9. 截图调用不算产出：AI 浏览器截图生成的 png 不自动打开（按调用认，不按目录认）
# ---------------------------------------------------------------------
# 用户令「浏览器截图就不要AI自动打开了」「应该拦截的是：AI浏览器截图本身生成的 png，
# 不被自动打开，而不是依靠白名单文件夹」。
# 截图有两份 png 会在工具返回文本里出现路径：工具自己保存的 shot_*.png，以及 CLI 把图
# 回给模型时在 tool-results 下落的那份 blob png（[Image: source: …]）。发起调用是截图
# 工具（browser_screenshot / devtools_screenshot / 带 screenshot 步骤的 browser_run，
# 工具名带不带 MCP 前缀都一样）的，结果里的路径就不算产出；不是截图调用的照常。


@pytest.mark.parametrize("via", ["named", "scan", "reply"])
def test_a_png_named_by_a_screenshot_call_never_opens(tmp_path, via):
    """截图调用产出的 png，三条来路都不开进面板：工具返回里点名的路径、目录扫描
    （返回文本里一个路径都没有）、回合兜底（最终回复点名）。每条来路都带对照（变异
    自检：同样的剧本换成写盘命令 / 不经过截图调用，同一个文件就开）。"""
    png = _write(tmp_path / "shots" / "shot_1.png")

    def run(tool, args):
        rec = Recorder()
        w = _watch(tmp_path, rec)
        if via == "named":
            w.on_tool_use("t1", tool, args)
            w.on_tool_result("t1", "已保存: %s" % png)
        elif via == "scan":
            w.on_tool_use("t1", tool, args)
            w.on_tool_result("t1", "")       # 文本里一个路径都没有：轮到扫目录
        else:
            # 回合兜底：截图调用先发生过（返回里点了名），最终回复又点名它
            w.on_tool_use("t1", tool, args)
            w.on_tool_result("t1", "已保存: %s" % png)
            w.on_result_text("截图已保存：%s" % png)
        assert w.wait_idle()
        return rec.paths

    assert run("mcp__serial-console-pro__browser_screenshot", {}) == [], via
    assert run("devtools_screenshot", {}) == [], via
    assert run("mcp__serial-console-pro__browser_run", {"steps": [{"op": "navigate", "url": "x"},
                                                                 {"op": "screenshot"}]}) == [], via
    # 对照：换成会写盘的命令，同一个文件照常开（回复兜底那条对照另起一份没写过盘的监视：
    # 本会话没写过盘时不扫目录；写盘调用之后回复点名照常开）
    rec = Recorder()
    w = _watch(tmp_path, rec)
    w.on_tool_use("t1", "Bash", {"command": "python shot.py"})
    if via == "named":
        w.on_tool_result("t1", "已保存: %s" % png)
    elif via == "scan":
        w.on_tool_result("t1", "")
    else:
        w.on_tool_result("t1", "")
        w.on_result_text("截图已保存：%s" % png)
    assert w.wait_idle() and rec.paths == [png], via


def test_the_cli_blob_png_from_a_screenshot_result_never_opens(tmp_path):
    """截图结果里除了「已保存: …shot_*.png」还有一行 CLI 的
    `[Image: source: …/tool-results/mcp-serial-console-pro-blob-….png]`（图回给模型时
    落的那份，在 CLI 的项目目录下、修改时间就在这次调用期间）。按调用认：截图调用的
    返回里两条路径都记作截图产物，不按目录排除。对照：不是截图调用的返回里带同样
    一行，照常按候选走。"""
    shot = _write(tmp_path / "ai_browser" / "shot_20261216_091631_758.png")
    blob = _write(tmp_path / "tool-results" / "mcp-serial-console-pro-blob-1797383791761-2zd8q7.png")
    result = "已保存: %s (53.6 KB)\n[Image: source: %s]" % (shot, blob)
    rec = Recorder()
    w = _watch(tmp_path, rec)
    w.on_tool_use("s1", "mcp__serial-console-pro__browser_screenshot", {})
    w.on_tool_result("s1", result)
    assert w.wait_idle() and rec.paths == []
    # 之后的回复点名那一份 blob / 目录扫描扫到它：仍不开（记的是「截图产物」）
    w.on_result_text("看这张 %s" % blob)
    assert w.wait_idle() and rec.paths == []
    # 对照：非截图调用的返回里带同一行，照常开（blob 与 shot 都在调用期间落盘）
    rec2 = Recorder()
    w2 = _watch(tmp_path, rec2)
    w2.on_tool_use("b1", "Bash", {"command": "python build.py"})
    _touch(shot)
    w2.on_tool_result("b1", result)
    assert w2.wait_idle() and rec2.paths, '非截图调用照常成为候选'


def test_screenshot_paths_do_not_become_candidates_but_a_real_doc_still_opens(tmp_path):
    """截图调用之后，同一会话里正常写出的文档照常打开（截图调用不设「本回合写过盘」、
    不影响 _first_write / 回合候选）；截图调用里的某个临时 png 不进回合候选。"""
    rec = Recorder()
    w = _watch(tmp_path, rec)
    w.on_tool_use("s1", "mcp__serial-console-pro__browser_screenshot", {})
    shot = _write(tmp_path / "ai_browser" / "shot_2.png")
    w.on_tool_result("s1", "已保存: %s" % shot)
    assert w.wait_idle() and rec.paths == []
    assert w._first_write is None, '截图调用不算写盘'
    assert not w._turn_paths, '截图调用的路径不进回合候选'
    w.on_boundary()
    doc = _write(tmp_path / "out" / "Deck.pptx")
    w.on_tool_use("b1", "Bash", {"command": "python build.py"})
    w.on_tool_result("b1", "ok")
    assert w.wait_idle() and rec.paths == [doc], '正常文档照常开'


@pytest.mark.parametrize("name, texts, expected", [
    ("browser_screenshot", {}, True),
    ("mcp__serial-console-pro__browser_screenshot", {"full": True}, True),
    ("devtools_screenshot", {}, True),
    ("mcp__serial-console-pro__browser_run", {"steps": [{"op": "screenshot"}]}, True),
    ("browser_run", {"steps": '[{"op":"navigate","url":"x"},{"op":"screenshot"}]'}, True),
    ("browser_run", {"steps": [{"op": "navigate", "url": "x"}]}, False),
    ("browser_run", {"steps": "不是 JSON"}, False),
    ("browser_run", {}, False),
    ("Bash", {"command": "python shot.py"}, False),
    ("mcp__serial-console-pro__browser_click", {"ref": "e1"}, False),
    ("browser_snapshot", {}, False),
    ("", {}, False),
])
def test_which_calls_count_as_screenshots(name, texts, expected):
    assert dw.is_screenshot_call(name, texts) is expected


def test_session_screenshot_call_wiring_end_to_end(tmp_path, monkeypatch):
    """整链：事件入口 → 监视。截图工具结果里带保存的 png 与 CLI 的 blob，面板不动；
    对照：普通写盘调用的输出里带文档照常开。"""
    s, rec = _session(tmp_path, monkeypatch)
    shot = _write(tmp_path / "ai_browser" / "shot_3.png")
    blob = _write(tmp_path / "tool-results" / "blob.png")
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "s1", "name": "mcp__serial-console-pro__browser_screenshot", "input": {}}]}})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "s1", "content": [
            {"type": "text", "text": "已保存: %s (53.6 KB)" % shot},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "…"}},
            {"type": "text", "text": "[Image: source: %s]" % blob}]}]}})
    assert s._doc_watch_inst.wait_idle() and rec.paths == []
    doc = _write(tmp_path / "out" / "Deck.pptx")
    s._doc_watch_tool_use({"message": {"content": [
        {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "python build.py"}}]}})
    s._doc_watch_tool_result({"message": {"content": [
        {"type": "tool_result", "tool_use_id": "b1", "content": "ok"}]}})
    assert s._doc_watch_inst.wait_idle() and rec.paths == [doc]

def test_scan_dir_skips_registered_screenshot_paths(tmp_path):
    """_scan_dir 过滤 _shot_paths：截图产物登记之后，同回合里正常写盘触发的目录扫描
    也不会把它开出来。截图比对照更新（不滤的话必然选中它），变异删掉过滤这行必红。"""
    other = _write(tmp_path / "shots" / "other.png")
    shot = _write(tmp_path / "shots" / "shot_scan.png")       # 后写、mtime 较新：未过滤时会被选中
    rec = Recorder()
    w = _watch(tmp_path, rec)
    w.on_tool_use("s1", "mcp__serial-console-pro__browser_screenshot", {})
    w.on_tool_result("s1", "已保存: %s" % shot)
    assert w.wait_idle() and rec.paths == []
    w._opened.clear()
    w.on_tool_use("b1", "Bash", {"command": "python build.py"})
    w.on_tool_result("b1", "")
    assert w.wait_idle()
    assert rec.paths == [other], rec.paths


def test_scan_dir_filter_removed_would_open_the_shot(tmp_path):
    """对照（变异自检）：不用过滤直接挑最该开的那个——更新的截图会被选中。"""
    other = _write(tmp_path / "shots" / "other.png")
    shot = _write(tmp_path / "shots" / "shot_scan.png")
    rec = Recorder()
    w = _watch(tmp_path, rec)
    # 走 _scan 但不登记截图身份：证明「不滤 _shot_paths 时 _scan 会给出截图并开它」
    with w._lock:
        w._open_best(w._scan(time.time() - 60))
    assert w.wait_idle() and rec.paths == [shot], rec.paths
    assert other not in rec.paths


def test_mixed_browser_run_only_filters_image_paths(tmp_path):
    """browser_run 混合步骤（navigate + screenshot）：截图 png 不进候选，页面文本里点名的
    文档路径照常走。"""
    shot = _write(tmp_path / "shots" / "mixed.png")
    rec = Recorder()
    w = _watch(tmp_path, rec)
    w.on_tool_use("r1", "mcp__serial-console-pro__browser_run",
                  {"steps": [{"op": "navigate", "url": "x"}, {"op": "screenshot"}]})
    # navigate 步骤的输出点名了一个本机文档路径：不该被这一调用的截图身份一并吞掉
    doc = _write(tmp_path / "out" / "Report.pdf")
    w.on_tool_result("r1", "已保存: %s\\n文档在 %s" % (shot, doc))
    assert w.wait_idle()
    assert shot not in rec.paths, rec.paths
    assert doc in rec.paths, rec.paths

def test_screenshot_without_tool_use_id_still_filtered(tmp_path):
    """截图调用与结果都不带 tool_use_id（旧形态 / 截断）：按到达顺序一一配对，
    输出的 png 不打开。"""
    shot = _write(tmp_path / "shots" / "anon.png")
    rec = Recorder()
    w = _watch(tmp_path, rec)
    w.on_tool_use("", "mcp__serial-console-pro__browser_screenshot", {})
    w.on_tool_result("", "已保存: %s" % shot)
    assert w.wait_idle()
    assert shot not in rec.paths, rec.paths


def test_unreturned_anon_screenshot_does_not_swallow_next_round(tmp_path):
    """无 id 截图调用未返回（截断）→ 下一回合边界清掉配对队列，之后普通无 id 写盘
    的文档照常打开（不能让残留计数把正常结果当截图产物吞掉）。"""
    shot = _write(tmp_path / "shots" / "ghost.png")
    rec = Recorder()
    w = _watch(tmp_path, rec)
    w.on_tool_use("", "mcp__serial-console-pro__browser_screenshot", {})   # 结果永远没来
    w.on_boundary()
    doc = _write(tmp_path / "out" / "Deck.pptx")
    w.on_tool_use("", "Bash", {"command": "python build.py"})
    w.on_tool_result("", "已保存: %s" % doc)
    assert w.wait_idle()
    assert doc in rec.paths and shot not in rec.paths, rec.paths


def test_anon_mixed_and_write_pair_in_order(tmp_path):
    """无 id 混着 混合截图 / 普通写盘 两个调用并行：结果按到达顺序配对——混合截图的
    png 不打开、它输出里点名的文档照常开；普通写盘结果不当截图产物。"""
    shot = _write(tmp_path / "shots" / "mixed_anon.png")
    doc1 = _write(tmp_path / "out" / "Report1.pdf")
    doc2 = _write(tmp_path / "out" / "Report2.pdf")
    rec = Recorder()
    w = _watch(tmp_path, rec)
    w.on_tool_use("", "mcp__serial-console-pro__browser_run",
                  {"steps": [{"op": "navigate", "url": "x"}, {"op": "screenshot"}]})
    w.on_tool_use("", "Bash", {"command": "python build.py"})
    w.on_tool_result("", "已保存: %s 文档在 %s" % (shot, doc1))
    assert w.wait_idle() and rec.paths == [doc1], rec.paths
    w.on_tool_result("", "已保存: %s" % doc2)
    assert w.wait_idle()
    assert doc2 in rec.paths and shot not in rec.paths, rec.paths
