# -*- coding: utf-8 -*-
"""文档运行时与内置技能（设计 6.8、6.11；用户决策 D08、D11、D12）。

覆盖三块：
  1. build_env：PATH 的顺序、目录不存在时不加、docenv 没做好时不设 FC_DOC_ENV（AC-4.5）
  2. 技能同步：目标目录的五种情况、被禁用的不重建、中途失败不留半截、换不上就回滚（AC-4.7）
  3. 网页转 PDF 的令牌（设计 6.7.6）

**写盘的隔离**（AGENTS.md 权限铁律：未证明隔离生效，不得运行会写盘的验证）：
  - 技能同步的落点走 expanduser，不受 app_state 的测试隔离机制管。所以每个同步用例都
    显式设 FC_SKILLS_TARGET，并且断言的是**被测代码返回的** target / paths（它实际写入
    的路径），不是测试脚本里设的那个变量。
  - 对用户真实的 ~/.claude/skills 的运行前后指纹比对在 tests/conftest.py（会话级，
    带自检），不只护着这一个文件。
  - 测试身份下没给落点，同步必须拒绝（SyncRefused），一个字节都不写。
"""
import hashlib
import json
import logging
import os
import shutil
import sys
import tempfile
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
# 必须是本文件的第一处 src 导入：app_state 的测试自隔离在**导入期**把 tempfile 与
# FC_STATE_DIR 钉进工程内的 .temp（conftest.py 只设了标记，不触发它）。
import src.app_state as _app_state  # noqa: E402,F401
from src.doc import doc_store as ds  # noqa: E402
from src.doc import doc_tools as dt  # noqa: E402
from src.harness import skills_repo  # noqa: E402

ALL = list(dt.BUILTIN_SKILLS)


def inst(name):
    """内置技能 name 在用户技能目录里的落点名（2026-12-01 用户令：生产技能带
    fc- 前缀，与用户同名技能并存）。测试断言落点路径时统一走它。"""
    return dt.install_name(name)


# ---------------------------------------------------------------------
# 隔离闸门
# ---------------------------------------------------------------------

def _under(root, p):
    """p 是 root 本身或在 root 之下。两边都先解析，大小写按本平台归一。"""
    root = os.path.normcase(os.path.realpath(root))
    p = os.path.normcase(os.path.realpath(p))
    return p == root or p.startswith(root + os.sep)


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    """闸门在 conftest.py（它自己会先自检比对函数，再让被测环境报告临时目录）。
    这里引用一下，表示本模块的每个用例都要求隔离已生效。"""
    yield


# ---------------------------------------------------------------------
# 夹具：一棵假的运行时目录树 + 技能源目录 + 同步落点
# ---------------------------------------------------------------------

def _touch(p, text=""):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    # 固定用 LF 写：Windows 上文本模式会写成 CRLF，按内容算的哈希就对不上了
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _tool_folder(monkeypatch, app):
    """工具目录指到沙箱里。build_env 会把工具目录里的运行时（随包的 Node、自动装进来的
    Git / Claude）前置进会话的 PATH（res_boot.prepend_runtime_paths → res_runtime），
    那里读的是 app_state.APP_DIR / RES_DIR——不指过来，本机工具目录里装了什么就决定
    PATH 最前面是什么，「文档目录排在最前」的断言在装了 Node 的机器上必红
    （2026-12-07 审计：三条用例一直这样红着）。"""
    from src.res import res_runtime
    monkeypatch.setattr(res_runtime, "_st", types.SimpleNamespace(
        APP_DIR=str(app), RES_DIR=str(app / "res")))


@pytest.fixture
def env(tmp_path, monkeypatch):
    base = tmp_path / "app"                 # 假的 BASE_DIR / HOME_DIR
    skills = base / "skills"                # 内置技能的源
    target = tmp_path / "claude_skills"     # 同步的落点
    rt = tmp_path / "offline_runtime"
    for name in ALL:
        _touch(str(skills / name / "SKILL.md"), "---\nname: %s\n---\n# %s\n" % (name, name))
    _touch(str(skills / "docx" / "routes" / "edit.md"), "edit\n")
    _touch(str(skills / "docx" / "LICENSE.txt"), "Apache-2.0\n")
    _touch(str(skills / "_shared" / "fc-page.js"), "// shared\n")
    _touch(str(rt / "pandoc" / "pandoc.exe"))
    _touch(str(rt / "poppler" / "library" / "bin" / "pdftoppm.exe"))
    # LibreOffice 的 program 目录照真实的资源包造：除了 soffice，还自带一个
    # python.exe（LibreOffice 自己的 Python 3.13）。2026-11-30 工具内 AI 实测：
    # 这个目录进 PATH 就会劫持 AI 会话里的裸 `python`。
    _touch(str(rt / "libreoffice" / "program" / "soffice.exe"))
    _touch(str(rt / "libreoffice" / "program" / "python.exe"))
    # 2026-12-02 阶段 1：skills/docenv 基址改走 app_state 的常量，mock 要齐
    monkeypatch.setattr(dt, "_st", types.SimpleNamespace(
        BASE_DIR=str(base), HOME_DIR=str(base),
        SKILLS_DIR=str(skills), DOCENV_DIR=str(base / "docenv")))
    monkeypatch.setattr(dt, "runtime_root", lambda: str(rt))
    _tool_folder(monkeypatch, base)
    monkeypatch.setenv("FC_SKILLS_TARGET", str(target))
    dt.reset_sync_cache()
    yield types.SimpleNamespace(base=base, skills=skills, target=target, rt=rt,
                                tmp=tmp_path)


@pytest.fixture
def runtime(env):
    """把 docenv 做好：Python 入口、库目录、qpdf、三个 Node 库。
    docenv_ready() 现在把这些都看一遍（自审 R-8）。"""
    py = env.base / "docenv" / "python"
    _touch(str(py / "fc-python.exe"))
    os.makedirs(str(py / "Lib" / "site-packages"), exist_ok=True)
    _touch(str(env.base / "docenv" / "qpdf" / "qpdf.exe"))
    for name in dt.NODE_LIBS:
        _touch(str(env.base / "docenv" / "node_modules" / name / "package.json"))
    return env


def _split_path(s):
    return [os.path.normcase(os.path.normpath(x)) for x in s.split(os.pathsep) if x]


# =====================================================================
# build_env（AC-4.5）
# =====================================================================

def test_path_prepends_in_documented_order(runtime):
    base_env = {"PATH": "C:\\windows;C:\\tools", "NODE_PATH": ""}
    e = dt.build_env(base_env=base_env)
    parts = _split_path(e["PATH"])
    want = _split_path(os.pathsep.join([
        str(runtime.base / "docenv" / "python"), str(runtime.base / "docenv" / "qpdf"),
        str(runtime.rt / "pandoc"), str(runtime.rt / "poppler" / "library" / "bin"),
    ]))
    assert parts[:4] == want, parts
    assert parts[4:] == ["c:\\windows", "c:\\tools"]      # 原来的 PATH 原样接在后面
    # LibreOffice 的 program 目录不在这份清单里（见下一个用例）
    lo = os.path.normcase(str(runtime.rt / "libreoffice" / "program"))
    assert lo not in parts, parts


def test_libreoffice_dir_with_its_own_python_never_enters_path(runtime):
    """LibreOffice 自带 python.exe：它的目录进 PATH 就会劫持 AI 会话里的裸 `python`
    （2026-11-30 工具内 AI 实测：`python -c` 跑的是 LibreOffice 的 Python 3.13.18）。
    a712「入口只留 fc-python.exe」的裁定靠这一条才成立。受管版本照旧经
    `FC_LIBREOFFICE` 的绝对路径调用，不受影响。"""
    e = dt.build_env(base_env={"PATH": "C:\\windows"})
    lo_dir = os.path.normcase(str(runtime.rt / "libreoffice" / "program"))
    assert lo_dir not in _split_path(e["PATH"])
    # 按注入后的 PATH 解析裸 python，绝不能落到 LibreOffice 那份上
    hit = shutil.which("python", path=e["PATH"])
    assert not hit or not os.path.normcase(hit).startswith(lo_dir), hit
    # 受管 LibreOffice 的入口照旧给绝对路径
    assert e["FC_LIBREOFFICE"] == str(runtime.rt / "libreoffice" / "program" / "soffice.exe")


def test_runtimes_in_the_tool_folder_go_ahead_of_everything_in_the_session_path(runtime, monkeypatch):
    """工具目录里的运行时（随包的 Node、首启自动装进来的 Git / Claude）排在 AI 会话 PATH
    的最前面：AI 会话里 node / git / bash 都要能用。文档工具的目录排在它们后面、原有的
    PATH 之前；Git 那批与 Windows 同名的小工具追加在最末尾，不遮蔽系统的。
    （2026-12-07 审计：这条接线一直没有用例。）"""
    app = runtime.base
    _tool_folder(monkeypatch, app)
    rt = app / "offline_runtime"
    _touch(str(rt / "node" / "node.exe"))
    _touch(str(rt / "git" / "cmd" / "git.exe"))
    os.makedirs(str(rt / "git" / "mingw64" / "bin"))
    e = dt.build_env(base_env={"PATH": "C:\\windows;C:\\tools", "NODE_PATH": ""})
    parts = _split_path(e["PATH"])
    node = os.path.normcase(str(rt / "node"))
    git_cmd = os.path.normcase(str(rt / "git" / "cmd"))
    mingw = os.path.normcase(str(rt / "git" / "mingw64" / "bin"))
    assert {node, git_cmd} == set(parts[:2]), parts              # 清单顺序在这里不关心
    doc = _split_path(os.pathsep.join([
        str(runtime.base / "docenv" / "python"), str(runtime.base / "docenv" / "qpdf"),
        str(runtime.rt / "pandoc"), str(runtime.rt / "poppler" / "library" / "bin")]))
    assert parts[2:6] == doc, parts
    assert parts[6:8] == ["c:\\windows", "c:\\tools"]
    assert parts[8:] == [mingw], parts
    # 工具目录里什么都没装：PATH 里不多出任何一段（不凭空造键）
    _tool_folder(monkeypatch, runtime.tmp / "empty-app")
    e = dt.build_env(base_env={"PATH": "C:\\windows", "NODE_PATH": ""})
    assert _split_path(e["PATH"]) == doc + ["c:\\windows"]


def test_dir_with_bare_python_entry_is_skipped_with_a_warning(runtime, caplog):
    """其余目录里混进裸 Python 入口：整个目录不进 PATH，并留下告警。"""
    qpdf = runtime.base / "docenv" / "qpdf"
    _touch(str(qpdf / "pythonw.exe"))
    with caplog.at_level("WARNING", logger="src.doc.doc_tools"):
        e = dt.build_env(base_env={"PATH": "X"})
    parts = _split_path(e["PATH"])
    assert os.path.normcase(str(qpdf)) not in parts, parts
    assert os.path.normcase(str(runtime.base / "docenv" / "python")) in parts   # 别的目录照常
    assert any("pythonw.exe" in r.getMessage() for r in caplog.records)


def test_injected_dirs_never_carry_a_bare_python_entry(runtime):
    """不变量：凡是要前置进 AI 会话 PATH 的目录，里面都不能有裸 Python 入口。"""
    for d in dt.path_dirs():
        assert dt._bare_python_in(d) == "", d
    assert dt.path_dirs(), "夹具没造出任何可注入的目录，这条断言就是空的"


def test_missing_dirs_are_not_added_to_path(runtime):
    shutil.rmtree(str(runtime.rt / "pandoc"))
    shutil.rmtree(str(runtime.rt / "libreoffice"))
    e = dt.build_env(base_env={"PATH": "X"})
    parts = _split_path(e["PATH"])
    assert not any("pandoc" in p for p in parts)
    assert not any("libreoffice" in p for p in parts)
    assert "FC_LIBREOFFICE" not in e                  # 没装就不设


def test_no_docenv_no_flag_and_no_python_only_vars(env):
    e = dt.build_env(base_env={"PATH": "X"})
    assert "FC_DOC_ENV" not in e
    assert "NODE_PATH" not in e
    for k in ("MPLBACKEND", "PYTHONUTF8", "PYTHONIOENCODING"):
        # 这几个会改变 AI 跑的任何 Python 脚本的默认行为，没有文档运行时不该往外泼
        assert k not in e


def test_half_built_docenv_is_not_ready(env):
    """只有入口 exe、没有 Node 库目录：不能对外宣称运行时可用。"""
    _touch(str(env.base / "docenv" / "python" / "fc-python.exe"))
    assert dt.docenv_ready() is False
    assert "FC_DOC_ENV" not in dt.build_env(base_env={"PATH": "X"})


def test_ready_docenv_sets_flags(runtime):
    e = dt.build_env(base_env={"PATH": "X"})
    assert e["FC_DOC_ENV"] == "1"
    assert e["MPLBACKEND"] == "Agg"
    assert e["PYTHONUTF8"] == "1" and e["PYTHONIOENCODING"] == "utf-8"
    assert _split_path(e["NODE_PATH"]) == [os.path.normcase(str(runtime.base / "docenv" / "node_modules"))]
    assert e["FC_LIBREOFFICE"] == str(runtime.rt / "libreoffice" / "program" / "soffice.exe")
    assert e["FC_SKILLS_DIR"] == str(runtime.base / "skills")
    assert e["PYTHONDONTWRITEBYTECODE"] == "1"
    # 有 soffice.com 就用它：soffice.exe 是 GUI 子系统程序，不等转换结束、输出也拿不到
    _touch(str(runtime.rt / "libreoffice" / "program" / "soffice.com"))
    assert dt.build_env(base_env={"PATH": "X"})["FC_LIBREOFFICE"].endswith("soffice.com")


def test_build_env_heals_the_libreoffice_runtime_before_handing_it_over(env):
    """安装包自带的 VC++ 运行库解包后落在 System64\\ 下，Windows 不会去那儿找：系统里
    没装过运行库的机器 soffice 起不来（2026-12-07 用户内网机器实锤，退出码
    3221225794）。AI 的技能脚本是自己起 soffice 的，不经本域的转换代码——所以把路径
    交给会话之前先补放（res_boot.applocal_crt，幂等）。"""
    lo = env.rt / "libreoffice"
    _touch(str(lo / "System64" / "msvcp140.dll"), "crt")
    _touch(str(lo / "System64" / "readme.txt"), "x")
    e = dt.build_env(base_env={"PATH": "X"})
    assert e["FC_LIBREOFFICE"] == str(lo / "program" / "soffice.exe")     # 交出去的路径照旧
    assert _read(str(lo / "program" / "msvcp140.dll")) == "crt"
    assert sorted(os.listdir(str(lo / "program"))) == ["msvcp140.dll", "python.exe", "soffice.exe"]


def test_build_env_survives_a_failed_heal(env, monkeypatch):
    """补放是顺带的修复：它坏了不能拖垮会话的环境注入。只把补放那一个换成会炸的，
    其余（算落点用的 app_dir 等）照旧走真实的。"""

    def boom(*_a, **_k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(dt._res_boot(), "applocal_crt", boom)
    e = dt.build_env(base_env={"PATH": "X"})
    assert e["FC_LIBREOFFICE"] == str(env.rt / "libreoffice" / "program" / "soffice.exe")


def test_node_path_keeps_existing_value_after(runtime):
    e = dt.build_env(base_env={"PATH": "X", "NODE_PATH": "D:\\other"})
    a, b = _split_path(e["NODE_PATH"])
    assert b == "d:\\other" and a.endswith("node_modules")


def test_token_and_backend_url(env, monkeypatch):
    monkeypatch.setenv("FC_SKILLS_TARGET", str(env.target))
    _touch(str(env.base / "endpoint.json"), json.dumps({"url": "http://127.0.0.1:54321/"}))
    assert dt.backend_url() == "http://127.0.0.1:54321"    # 去掉末尾斜杠
    e = dt.build_env(token="tok-1", base_env={"PATH": "X"})
    assert e["FC_DOC_TOKEN"] == "tok-1" and e["FC_BACKEND_URL"] == "http://127.0.0.1:54321"
    assert "FC_SKILLS_TARGET" not in e                    # 测试专用的变量不往外传


def test_backend_url_empty_when_no_endpoint(env):
    assert dt.backend_url() == ""
    assert "FC_BACKEND_URL" not in dt.build_env(base_env={"PATH": "X"})


def test_build_env_does_not_touch_process_env(runtime, monkeypatch):
    before = dict(os.environ)
    dt.build_env(token="t", base_env={"PATH": "X"})
    assert dict(os.environ) == before


def test_docenv_dir_shares_base_with_vendor_dir():
    """docenv 与 vendor 用同一个基址变量，没有自己拼路径（设计 6.8.1）。"""
    from src import app_state as st
    from src import server as srv
    assert dt.docenv_dir() == os.path.join(st.BASE_DIR, "docenv")
    assert os.path.dirname(srv.VENDOR_DIR) == os.path.dirname(dt.docenv_dir())


# =====================================================================
# 技能同步（AC-4.7）
# =====================================================================

def test_sync_reports_where_it_wrote(env):
    r = dt.sync_skills()
    # 被测代码自己报告的落点，必须在我们指定的临时目录之下
    assert _under(str(env.tmp), r["target"]) and _under(str(env.tmp), r["src"])
    assert sorted(r["synced"]) == sorted(ALL)
    for name in ALL:
        dst = r["paths"][name]
        assert _under(str(env.target), dst)
        assert os.path.isfile(os.path.join(dst, "SKILL.md"))
        assert os.path.isfile(os.path.join(dst, ".fc-builtin"))
    # 共享脚本只在源目录里，不往用户的技能目录里放（_shared 没有 SKILL.md）
    assert os.path.isdir(str(env.skills / "_shared"))
    assert not os.path.exists(str(env.target / "_shared"))
    assert os.listdir(str(env.target)) and len(os.listdir(str(env.target))) == len(ALL)


def test_marker_records_tool_hash_and_files(env):
    r = dt.sync_skills()
    with open(os.path.join(r["paths"]["docx"], ".fc-builtin"), encoding="utf-8") as f:
        m = json.load(f)
    assert m["tool"] == "前端控制台" and m["skill"] == "docx" and m["synced_at"]
    assert set(m["files"]) == {"SKILL.md", "LICENSE.txt", "routes/edit.md"}
    # 落点 SKILL.md 的 frontmatter name 被改成了带前缀的 fc-docx（见 _rewrite_skill_name）
    assert m["files"]["SKILL.md"] == hashlib.sha256(
        (b"---\nname: fc-docx\n---\n# docx\n")).hexdigest()
    # src_hash 记的是**源**摘要（未改写），据此下次判「源有没有更新」
    assert m["src_hash"] == dt._tree_digest(str(env.skills / "docx"))[0]
    assert m["hash"] != m["src_hash"]        # 落点改写过，两者不同
    # 落点实际内容摘要应等于 fc-docx 改写后的整树（不是源）
    assert m["hash"] == dt._tree_digest(r["paths"]["docx"])[0]


def test_production_skills_install_with_prefix_and_renamed_frontmatter(env):
    """四个生产技能装成 fc- 前缀名（与用户同名技能并存），frontmatter name 也随之
    改名；四个面板说明（viewer）不冲突、保持原名（2026-12-01 用户令：内置优先）。"""
    r = dt.sync_skills()
    # 落点目录名：生产技能带 fc- 前缀，viewer 原名
    for name in ("docx", "pdf", "xlsx", "pptx"):
        assert dt.install_name(name) == "fc-" + name
        assert os.path.dirname(r["paths"][name]).endswith("claude_skills")
        assert os.path.basename(r["paths"][name]) == "fc-" + name
        with open(os.path.join(r["paths"][name], "SKILL.md"), encoding="utf-8") as f:
            first = f.readline()
        assert first.strip() == "---"
        body = open(os.path.join(r["paths"][name], "SKILL.md"), encoding="utf-8").read()
        assert "\nname: fc-%s\n" % name in body, "frontmatter 没改成 fc- 前缀"
    for name in ("docx-viewer", "pdf-viewer", "xlsx-viewer", "pptx-viewer"):
        assert dt.install_name(name) == name
        assert os.path.basename(r["paths"][name]) == name
        body = open(os.path.join(r["paths"][name], "SKILL.md"), encoding="utf-8").read()
        assert "\nname: %s\n" % name in body


def test_user_own_skill_coexists_with_prefixed_builtin(env):
    """用户自己的 docx 技能与内置 fc-docx 并存：用户的原样不动，内置装到 fc-docx。"""
    own = env.target / "docx"
    os.makedirs(str(own))
    with open(str(own / "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: docx\n---\nuser's own\n")
    r = dt.sync_skills()
    # 用户的不被碰、不被记冲突（因为内置装了另一个名字）
    assert r["conflicts"] == []
    with open(str(own / "SKILL.md"), encoding="utf-8") as f:
        assert f.read() == "---\nname: docx\n---\nuser's own\n"
    assert "docx" in r["synced"]
    assert os.path.isdir(str(env.target / "fc-docx"))


# ---- 升级迁移（2026-12-01 对抗审）----
# 改名之前本工具把内置技能装在 docx 这样的名字下。改名后同步只看 fc-docx，旧目录
# 会变成不再更新的孤儿；用户之前对它点的「禁用」也不再被认出来。

def _old_marker(d, name, tool="前端控制台"):
    """给目录 d 写一份「改名之前」格式的本工具标记（没有 src_hash）。files 用落点
    实际摘要——这样它就是「本工具装的、没被用户改过」的。"""
    files = dt._tree_digest(d)[1]
    with open(os.path.join(d, ".fc-builtin"), "w", encoding="utf-8", newline="\n") as f:
        json.dump({"tool": tool, "skill": name, "hash": "0" * 64, "files": files,
                   "synced_at": "2026-11-30 08:00:00"}, f)


def _old_slot(env, name="docx", suffix="", tool="前端控制台"):
    """造一个「改名之前本工具装在无前缀名字下」的落点：旧内容 + 旧格式的标记。
    tool=None 时不写标记（用户自己的技能）。返回落点目录。"""
    d = str(env.target / (name + suffix))
    _touch(os.path.join(d, "SKILL.md"), "---\nname: %s\n---\nold v1\n" % name)
    _touch(os.path.join(d, "routes", "edit.md"), "old edit\n")
    if tool:
        _old_marker(d, name, tool)
    return d


def _read(p):
    # 不做换行规范化：断言的是文件里的原始行尾
    with open(p, encoding="utf-8", newline="") as f:
        return f.read()


def test_upgrade_adopts_the_old_unprefixed_slot(env):
    """旧目录是本工具装的、没被改过 → 在装新落点之前先把它改名成 fc-docx，随后照常
    同步（内容更新成新版、frontmatter 的 name 改写、标记换成新格式）。不留孤儿。"""
    old = _old_slot(env, "docx")
    r = dt.sync_skills()
    assert r["adopted"] == ["docx"] and r["orphans"] == []
    assert not os.path.exists(old), "旧落点被改名走了"
    new = r["paths"]["docx"]
    assert os.path.basename(new) == "fc-docx"
    assert "\nname: fc-docx\n" in _read(os.path.join(new, "SKILL.md"))
    assert "docx" in r["updated"], "旧内容换成新内容，算更新而不是首装"
    assert json.loads(_read(os.path.join(new, ".fc-builtin")))["src_hash"]
    # 状态里带落点名的映射，以及这次迁移的记录（状态说的是「最近一次」同步）
    st = dt.sync_status()
    assert st["names"] == {n: dt.install_name(n) for n in ALL}
    assert st["adopted"] == ["docx"] and st["orphans"] == []
    # 之后就稳定了：不再报迁移，一切跳过
    dt.reset_sync_cache()
    r2 = dt.sync_skills()
    assert r2["adopted"] == [] and r2["orphans"] == [] and "docx" in r2["skipped"]


def test_upgrade_keeps_the_old_slot_when_the_user_changed_it(env):
    """用户在旧目录上改过（多了一个文件）：不碰，但要在状态里说出来——不然用户看到
    技能目录里同时有 docx 和 fc-docx，不知道哪个是哪。"""
    old = _old_slot(env, "docx")
    _touch(os.path.join(old, "mine.md"), "我在旧版上加的\n")
    r = dt.sync_skills()
    assert r["orphans"] == ["docx"] and r["adopted"] == []
    assert _read(os.path.join(old, "mine.md")) == "我在旧版上加的\n"
    assert _read(os.path.join(old, "SKILL.md")).endswith("old v1\n")   # 旧目录原样不动
    assert os.path.basename(r["paths"]["docx"]) == "fc-docx" and "docx" in r["synced"]
    assert dt.sync_status()["orphans"] == ["docx"]


def test_upgrade_adopts_the_old_disabled_slot_and_keeps_it_disabled(env):
    """用户禁用过旧版的 pdf（目录被改成了 pdf.disabled）：改名后这个状态要跟过去，
    不能悄悄给人家重新启用（docstring 写着「用户禁用过的技能不会被重新启用」）。"""
    old = _old_slot(env, "pdf", suffix=".disabled")
    r = dt.sync_skills()
    assert r["adopted"] == ["pdf"] and r["disabled"] == ["pdf"] and "pdf" not in r["synced"]
    assert not os.path.exists(old)
    assert os.path.isdir(str(env.target / "fc-pdf.disabled"))
    assert not os.path.exists(str(env.target / "fc-pdf"))
    # 用户解除禁用（把目录名改回去）之后：同步把它更新成新版
    os.rename(str(env.target / "fc-pdf.disabled"), str(env.target / "fc-pdf"))
    dt.reset_sync_cache()
    r2 = dt.sync_skills()
    assert "pdf" in r2["updated"] and "pdf" not in r2["disabled"]
    assert "\nname: fc-pdf\n" in _read(os.path.join(r2["paths"]["pdf"], "SKILL.md"))


def test_upgrade_never_touches_slots_that_are_not_ours(env):
    """没有本工具标记的（用户自己的）、标记是别的工具写的、是连接点的：一概不碰——
    那正是改名要解决的场景（用户机器实锤：四个名字是指向别处的 junction）。"""
    own = _old_slot(env, "docx", tool=None)             # 没有标记：用户自己的
    other = _old_slot(env, "pdf", tool="别的工具")       # 标记不是本工具的
    outside = env.tmp / "别处"
    _touch(str(outside / "SKILL.md"), "keep\n")
    link = env.target / "xlsx"
    has_link = _mklink_junction(link, outside)           # 指向别处的 junction
    r = dt.sync_skills()
    assert r["adopted"] == [] and r["orphans"] == [] and r["conflicts"] == []
    assert _read(os.path.join(own, "SKILL.md")).endswith("old v1\n")
    assert _read(os.path.join(other, "SKILL.md")).endswith("old v1\n")
    for name in ("docx", "pdf", "xlsx"):
        assert os.path.basename(r["paths"][name]) == "fc-" + name and name in r["synced"]
    if has_link:
        assert os.path.isdir(str(link)) and _read(os.path.join(str(link), "SKILL.md")) == "keep\n"
    # 再一种：连接点指向一份**带着本工具标记**的目录。指向技能根之外的，_safe_skill_dir
    # 那一步就拒了（解析后跑出技能根）；指向技能根之内的，os.walk 不进 junction、摘要对不上
    # 会被判成「改过」；_ours_unmodified 里还有一道写明的「连接点一律不算」。三道防线
    # 一起保证它不被认领——后两道在当前运行时下分不出是谁起的作用，这里只钉行为：
    # 连接点本身、目标里的东西、新落点，三样都不动
    elsewhere = env.target / "_别处那份"
    _touch(str(elsewhere / "SKILL.md"), "---\nname: pptx\n---\nold v1\n")
    _old_marker(str(elsewhere), "pptx")
    link2 = env.target / "pptx"
    if _mklink_junction(link2, elsewhere):
        dt.reset_sync_cache()
        r = dt.sync_skills()
        assert r["adopted"] == [] and r["orphans"] == []
        assert os.path.isdir(str(link2)), "连接点本身没被改名"
        assert _read(str(elsewhere / "SKILL.md")).endswith("old v1\n"), "目标里的东西原样"
        # 新落点 fc-pptx 第一次同步就装好了：这次照常跳过，连接点不影响它
        assert os.path.basename(r["paths"]["pptx"]) == "fc-pptx" and "pptx" in r["skipped"]
        assert os.path.isdir(str(env.target / "fc-pptx"))


def test_upgrade_removes_the_old_slot_when_the_new_one_already_exists(env):
    """新落点已经有了（上次同步装好的），旧目录是更早留下的孤儿：本工具装的、没被
    改过 → 清掉；被用户改过的照样留着。"""
    dt.sync_skills()                                     # fc-docx、fc-pdf 都装好了
    dt.reset_sync_cache()
    plain = _old_slot(env, "docx")
    edited = _old_slot(env, "pdf")
    _touch(os.path.join(edited, "mine.md"), "改过\n")
    r = dt.sync_skills()
    assert not os.path.exists(plain) and r["adopted"] == []
    assert os.path.isfile(os.path.join(edited, "mine.md")) and r["orphans"] == ["pdf"]


def test_upgrade_clears_leftovers_named_with_the_old_prefix_and_they_are_not_skills(env):
    """改名之前中断留下的残留用的是无前缀的名字（docx.fc-old-…）：也要清；清不掉的
    那一轮，技能仓库页不能把它列成一个叫「docx.fc-old-1-1」的技能。"""
    dt.sync_skills()
    dt.reset_sync_cache()
    t = env.target
    _touch(str(t / "docx.fc-old-1-1" / "SKILL.md"))          # 正式位置 fc-docx 在：可清
    _touch(str(t / "fc-pdf.fc-old-2-2" / "SKILL.md"))        # 正式位置 fc-pdf 在：可清
    _touch(str(t / "pptx.fc-tmp-3-3" / "SKILL.md"))          # 写到一半的：一律清
    kept = t / (inst("xlsx") + ".fc-old-4-4")                # 带前缀的旧副本：正式位置没了就先留着
    _touch(str(kept / "SKILL.md"))
    shutil.rmtree(str(t / inst("xlsx")))
    monkey = pytest.MonkeyPatch()
    try:
        monkey.setattr(skills_repo, "_SKILLS_DIR", str(t))
        listed = sorted(s["name"] for s in skills_repo.installed())
    finally:
        monkey.undo()
    assert "docx.fc-old-1-1" not in listed and "fc-xlsx.fc-old-4-4" not in listed
    assert "fc-docx" in listed                                   # 正式落点照常列出来
    dt.sync_skills()
    assert not (t / "docx.fc-old-1-1").exists()
    assert not (t / "fc-pdf.fc-old-2-2").exists() and not (t / "pptx.fc-tmp-3-3").exists()
    assert kept.exists()                                         # 这一轮还留着（与带前缀的规则一致）


def test_rewrite_skill_name_warns_when_it_cannot_rewrite(env, caplog):
    """frontmatter 的 name 改不了的时候要出声（对抗审：原来悄悄返回 None）——落点的
    逻辑名还是旧的，会与用户的同名技能撞名。"""
    import logging
    d = str(env.tmp / "x")
    for body in ("no frontmatter here\n", "---\ndescription: x\n---\n",
                 "---\r\nname: docx\r\n---\r\n"):          # 没有 name 行 / CRLF
        _touch(os.path.join(d, "SKILL.md"), body)
        with caplog.at_level(logging.WARNING, logger="src.doc.doc_tools"):
            got = dt._rewrite_skill_name(d, "fc-x")
        if "name:" not in body:
            assert got is None
            assert any("没改成 fc-x" in rec.getMessage() for rec in caplog.records), body
            assert _read(os.path.join(d, "SKILL.md")) == body   # 文件原样不动
            caplog.clear()
        else:
            # CRLF 的也认得：只改 name 那一行，别的行的行尾不动
            assert got == hashlib.sha256(body.replace("name: docx", "name: fc-x").encode()).hexdigest()
            assert _read(os.path.join(d, "SKILL.md")) == body.replace("name: docx", "name: fc-x")
    # BOM 开头的 frontmatter 也认得
    _touch(os.path.join(d, "SKILL.md"), "\ufeff---\nname: docx\n---\n")
    assert dt._rewrite_skill_name(d, "fc-x") == hashlib.sha256("\ufeff---\nname: fc-x\n---\n".encode()).hexdigest()


def test_source_name_line_change_flows_through_the_prefixed_target(env):
    """源 SKILL.md 的 name 行变了（updated 路径）：落点的内容跟上，name 仍是带前缀的，
    摘要对得上（自审缺口：这条路径原先没有用例）。"""
    dt.sync_skills()
    dt.reset_sync_cache()
    with open(str(env.skills / "docx" / "SKILL.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("---\nname: docx\ndescription: 改过了\n---\n# docx\n")
    r = dt.sync_skills()
    assert r["updated"] == ["docx"]
    p = r["paths"]["docx"]
    assert "\nname: fc-docx\n" in _read(os.path.join(p, "SKILL.md"))
    m = json.loads(_read(os.path.join(p, ".fc-builtin")))
    assert m["files"]["SKILL.md"] == hashlib.sha256(_read(os.path.join(p, "SKILL.md")).encode()).hexdigest()
    assert not dt._user_changed(p, m)                  # 改写后的摘要与落点一致：不算用户改的
    dt.reset_sync_cache()
    assert "docx" in dt.sync_skills()["skipped"]


def test_skill_docs_point_at_prefixed_skills_by_their_install_name():
    """技能文档里指路用的名字（「用 `fc-docx` 技能」、description 里的「优先用本工具
    内置版本（fc-docx）」）是写死的文本，与 BUILTIN_PREFIX 是两份。改前缀时必须一起
    改——这里钉住。另外 viewer 技能不许把 AI 引向无前缀的名字：在用户机器上那是用户
    自己的那份（对抗审：四个 viewer 里原有 9 处「用 `docx` 技能」）。"""
    import glob
    import re
    for n in dt.PREFIXED_SKILLS:
        head = _read(os.path.join(ROOT, "skills", n, "SKILL.md"))[:6000]
        assert "（%s）" % dt.install_name(n) in head, n       # description 里的自述跟常量一致
    bad = []
    for p in glob.glob(os.path.join(ROOT, "skills", "**", "*.md"), recursive=True):
        txt = _read(p)
        for m in re.finditer(r"fc-(docx|pdf|xlsx|pptx)(?![\w-])", txt):
            if dt.install_name(m.group(1)) != m.group(0):
                bad.append("%s：%s 与 install_name 不一致" % (p, m.group(0)))
        for m in re.finditer(r"`(docx|pdf|xlsx|pptx)` 技能", txt):
            bad.append("%s：把 AI 引向无前缀的 %s" % (p, m.group(1)))
    assert not bad, "\n".join(bad)


def test_second_sync_short_circuits_with_same_report(env):
    """进程内第二次同步短路，但返回值的形状要和真同步一致（路径、上次的分类）。"""
    r1 = dt.sync_skills()
    r2 = dt.sync_skills()
    assert r2["short_circuited"] is True
    assert r2["paths"] == r1["paths"] and r2["target"] == r1["target"]
    assert sorted(r2["synced"]) == sorted(ALL)
    dt.reset_sync_cache()                 # 进程重启后：源没变，逐个技能跳过
    r3 = dt.sync_skills()
    assert r3["short_circuited"] is False
    assert sorted(r3["skipped"]) == sorted(ALL)
    assert r3["synced"] == [] and r3["updated"] == [] and r3["paths"] == r1["paths"]


def test_source_change_updates_target(env):
    dt.sync_skills()
    dt.reset_sync_cache()
    with open(str(env.skills / "pdf" / "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("new content\n")
    r = dt.sync_skills()
    assert r["updated"] == ["pdf"]
    with open(os.path.join(r["paths"]["pdf"], "SKILL.md"), encoding="utf-8") as f:
        assert f.read() == "new content\n"


def test_locally_modified_target_is_not_overwritten(env):
    dt.sync_skills()
    dt.reset_sync_cache()
    first = dt.sync_skills()
    user_file = os.path.join(first["paths"]["xlsx"], "routes")
    os.makedirs(user_file)
    with open(os.path.join(user_file, "mine.md"), "w", encoding="utf-8") as f:
        f.write("mine\n")
    # 源也更新了：仍然不覆盖用户改过的
    with open(str(env.skills / "xlsx" / "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("source v2\n")
    dt.reset_sync_cache()
    r = dt.sync_skills()
    assert r["local_modified"] == ["xlsx"] and "xlsx" not in r["updated"]
    assert os.path.isfile(os.path.join(user_file, "mine.md"))
    with open(os.path.join(r["paths"]["xlsx"], "SKILL.md"), encoding="utf-8") as f:
        assert f.read() != "source v2\n"


def test_edited_file_in_target_counts_as_modified(env):
    first = dt.sync_skills()
    with open(os.path.join(first["paths"]["docx"], "SKILL.md"), "a", encoding="utf-8") as f:
        f.write("user edit\n")
    dt.reset_sync_cache()
    r = dt.sync_skills()
    assert r["local_modified"] == ["docx"]


def test_user_owned_skill_with_same_name_is_a_conflict(env):
    os.makedirs(str(env.target / inst("docx")))
    with open(str(env.target / inst("docx") / "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("user's own docx skill\n")
    r = dt.sync_skills()
    assert r["conflicts"] == ["docx"]
    assert "docx" not in r["synced"]
    with open(str(env.target / inst("docx") / "SKILL.md"), encoding="utf-8") as f:
        assert f.read() == "user's own docx skill\n"
    assert not os.path.exists(str(env.target / inst("docx") / ".fc-builtin"))


def test_disabled_skill_is_not_reenabled(env):
    first = dt.sync_skills()
    os.rename(first["paths"]["pptx"], first["paths"]["pptx"] + ".disabled")
    with open(str(env.skills / "pptx" / "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("changed\n")
    dt.reset_sync_cache()
    r = dt.sync_skills()
    assert r["disabled"] == ["pptx"]
    assert not os.path.exists(first["paths"]["pptx"])             # 没有被重新建出来
    assert os.path.isdir(first["paths"]["pptx"] + ".disabled")


def test_failed_sync_leaves_no_half_directory(env, monkeypatch):
    def boom(*_a, **_k):
        raise OSError("disk full")
    monkeypatch.setattr(shutil, "copytree", boom)
    r = dt.sync_skills()
    assert r["synced"] == [] and len(r["errors"]) == len(ALL)
    assert not os.path.exists(str(env.target / inst("docx")))
    assert [n for n in os.listdir(str(env.target)) if ".fc-tmp-" in n] == []


def test_failed_update_keeps_previous_version(env, monkeypatch):
    """源更新了，但复制中途失败：目标里还是上一版，没有半截目录。"""
    first = dt.sync_skills()
    old_text = open(os.path.join(first["paths"]["pdf"], "SKILL.md"), encoding="utf-8").read()
    with open(str(env.skills / "pdf" / "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("v2\n")
    dt.reset_sync_cache()
    monkeypatch.setattr(shutil, "copytree", lambda *_a, **_k: (_ for _ in ()).throw(OSError("x")))
    r = dt.sync_skills()
    assert "pdf" in r["errors"]
    with open(os.path.join(first["paths"]["pdf"], "SKILL.md"), encoding="utf-8") as f:
        assert f.read() == old_text
    assert not [n for n in os.listdir(str(env.target)) if ".fc-tmp-" in n]


def test_replace_failure_rolls_back_old_copy(env, monkeypatch):
    """新内容已经写好、往正式位置换的那一步失败：旧的必须留在原地，备份目录清掉。"""
    first = dt.sync_skills()
    real = skills_repo._replace_retry
    calls = []

    def flaky(src, dst, tries=5):
        calls.append((str(src), str(dst)))
        if ".fc-tmp-" in str(src):
            raise OSError("locked")
        return real(src, dst, tries)
    monkeypatch.setattr(skills_repo, "_replace_retry", flaky)
    with open(os.path.join(first["paths"]["docx"], "SKILL.md"), encoding="utf-8") as f:
        old_text = f.read()
    with open(str(env.skills / "docx" / "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("v2\n")
    dt.reset_sync_cache()
    r = dt.sync_skills()
    assert "docx" in r["errors"]
    # 旧的确实先被挪到备份（成功过一次），换新内容那一步失败
    assert sum(".fc-old-" in d for _s, d in calls) == 1
    assert sum(".fc-tmp-" in s for s, _d in calls) == 1
    with open(os.path.join(first["paths"]["docx"], "SKILL.md"), encoding="utf-8") as f:
        assert f.read() == old_text
    leftovers = [n for n in os.listdir(str(env.target)) if ".fc-old-" in n or ".fc-tmp-" in n]
    assert leftovers == []


def test_failed_rollback_keeps_backup_as_evidence(env, monkeypatch):
    """换不上、连旧的都搬不回去：备份目录必须留着（里面是用户原来的技能）。

    这是和上一个用例唯一能区分「条件清备份」与「无条件清备份」的地方——无条件清
    的话，这里的备份会被删掉，用户原有的技能目录就彻底没了。"""
    first = dt.sync_skills()
    real = skills_repo._replace_retry
    with open(os.path.join(first["paths"]["docx"], "SKILL.md"), encoding="utf-8") as f:
        old_text = f.read()
    with open(str(env.skills / "docx" / "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("v2\n")
    dt.reset_sync_cache()

    def flaky(src, dst, tries=5):
        if ".fc-tmp-" in str(src):
            raise OSError("locked")
        return real(src, dst, tries)
    monkeypatch.setattr(skills_repo, "_replace_retry", flaky)

    real_replace = os.replace

    def no_move_back(src, dst):
        if ".fc-old-" in str(src):                    # 只拦「把旧的搬回去」这一步
            raise OSError("cannot move back")
        return real_replace(src, dst)
    # 回滚现在与正向换名一样带重试、走 os.replace（自审 R-6）。备份那一步也走
    # os.replace，所以不能全拦，只拦源是 .fc-old-* 的调用
    monkeypatch.setattr(os, "replace", no_move_back)
    r = dt.sync_skills()
    assert "docx" in r["errors"]
    assert ".fc-old-" in r["errors"]["docx"]                # 错误里说出旧版本留在哪
    assert not os.path.exists(first["paths"]["docx"])        # 正式位置上确实没有换上去
    kept = [n for n in os.listdir(str(env.target)) if ".fc-old-" in n]
    assert len(kept) == 1, os.listdir(str(env.target))
    with open(os.path.join(str(env.target), kept[0], "SKILL.md"), encoding="utf-8") as f:
        assert f.read() == old_text                        # 用户原来的内容还在备份里


def test_refuses_to_write_without_target_in_test_process(env, monkeypatch):
    """测试身份下没给落点：必须拒绝，不能写用户真实的技能目录。"""
    monkeypatch.delenv("FC_SKILLS_TARGET")
    monkeypatch.setattr(dt, "_is_test_process", lambda: True)
    with pytest.raises(dt.SyncRefused):
        dt.sync_skills()
    assert not os.path.exists(str(env.target))       # 一个目录都没建
    # 用户真实的技能目录没有被碰：由模块级的 _real_skills_untouched 在收尾时比对指纹


def test_skills_root_matches_skills_repo_outside_tests(monkeypatch):
    monkeypatch.delenv("FC_SKILLS_TARGET", raising=False)
    monkeypatch.setattr(dt, "_is_test_process", lambda: False)
    try:
        assert dt._skills_root() == skills_repo._SKILLS_DIR
    finally:
        monkeypatch.setattr(dt, "_is_test_process", lambda: True)


def test_sync_status_lists_outcomes(env):
    os.makedirs(str(env.target / inst("docx")))
    with open(str(env.target / inst("docx") / "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("mine\n")
    dt.sync_skills()
    s = dt.sync_status()
    assert s["conflicts"] == ["docx"]
    assert sorted(s["synced"]) == sorted(x for x in ALL if x != "docx")
    assert _under(str(env.tmp), s["target"])


def test_tree_digest_ignores_marker_file(env):
    a = dt._tree_digest(str(env.skills / "docx"))
    with open(str(env.skills / "docx" / ".fc-builtin"), "w") as f:
        f.write("{}")
    b = dt._tree_digest(str(env.skills / "docx"))
    assert a == b and ".fc-builtin" not in b[1]


# =====================================================================
# 网页转 PDF 的令牌（设计 6.7.6）
# =====================================================================

def test_doc_token_roundtrip():
    ds.reset_all()
    t = ds.register_doc_token("s1")
    assert len(t) >= 32 and ds.check_doc_token(t) == "s1"
    assert ds.check_doc_token("nope") is None
    assert ds.check_doc_token("") is None and ds.check_doc_token(None) is None
    assert ds.check_doc_token(123) is None


def test_doc_token_rotates_per_session_and_revokes():
    ds.reset_all()
    t1 = ds.register_doc_token("s1")
    t2 = ds.register_doc_token("s1")          # 会话重启：旧令牌当场失效
    assert t1 != t2 and ds.check_doc_token(t1) is None and ds.check_doc_token(t2) == "s1"
    ds.revoke_doc_token("s1")
    assert ds.check_doc_token(t2) is None


def test_doc_tokens_are_unpredictable():
    ds.reset_all()
    toks = {ds.register_doc_token("s%d" % i) for i in range(50)}
    assert len(toks) == 50

# =====================================================================
# 进程拓扑：令牌与同步状态的真源在主进程（2026-11-30 自审 R-0 / R-2）
# =====================================================================

def test_token_helpers_in_single_process_mode(env, monkeypatch):
    """单进程形态（CLAUDE_INLINE=1，没有内部密钥）：令牌直接记在本进程的表里，
    撤销时顺带关掉名下的页面会话。"""
    from src.doc import doc_api as api
    ds.reset_all()
    api.reset_page_state()
    monkeypatch.delenv(dt.SECRET_ENV, raising=False)
    assert dt.in_worker() is False
    monkeypatch.setattr(dt, "_bridge", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不该走通道")))
    tok = dt.register_token("s1")
    assert len(tok) == 64 and ds.check_doc_token(tok) == "s1"
    with api._PAGE_META:
        api._PAGE_SESSIONS["x"] = {"sid": "s1", "ts": 0.0, "until": 0.0}
    monkeypatch.setattr(ds, "wait_for", lambda *a, **k: {"ok": True})
    api._PAGE_LOCK.acquire()
    dt.revoke_token("s1")
    assert ds.check_doc_token(tok) is None and api._PAGE_SESSIONS == {}
    assert not api._PAGE_LOCK.locked()
    dt.push_sync_status({"local_modified": ["docx"]})
    assert ds.get_doc_skills_status() == {"local_modified": ["docx"]}


def test_token_helpers_in_worker_mode_go_through_the_bridge(monkeypatch):
    """worker 形态（有主进程注入的密钥）：登记、撤销、同步状态都经内部通道
    送到主进程，本进程的表一个字都不写。"""
    ds.reset_all()
    monkeypatch.setenv(dt.SECRET_ENV, "k1")
    assert dt.in_worker() is True
    calls = []

    def fake_bridge(op, timeout=10.0, **payload):
        calls.append((op, timeout, payload))
        return {"ok": True, "token": "from-main"} if op == "register" else {"ok": True}
    monkeypatch.setattr(dt, "_bridge", fake_bridge)
    assert dt.register_token("s9") == "from-main"
    assert ds._DOC_TOKENS == {}                        # 没写本进程的表
    dt.revoke_token("s9", urgent=True)                # 调用方正持有启动锁：等得短
    assert calls[-1][0] == "revoke" and calls[-1][1] == 3.0 and calls[-1][2] == {"sid": "s9"}
    dt.push_sync_status({"conflicts": ["pdf"]})
    assert calls[-1] == ("sync_status", 10.0, {"status": {"conflicts": ["pdf"]}})
    assert ds.get_doc_skills_status() == {}


def test_bridge_sends_through_real_urlopen(monkeypatch):
    """worker 形态走真 _bridge（只桩 backend_url 与 urllib.request.urlopen）：请求打到主进程
    的内部通道、带内部密钥头；令牌登记拿回主进程的令牌。钉住「_bridge 真能发请求」——
    它依赖的 urllib.request 被误删时这里就会炸。"""
    ds.reset_all()
    monkeypatch.setenv(dt.SECRET_ENV, "k-secret")
    monkeypatch.setattr(dt, "backend_url", lambda: "http://127.0.0.1:9")
    seen = []

    class _Resp:
        def __init__(self, body):
            self._body = body
        def read(self):
            return self._body
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        seen.append((req, timeout))
        return _Resp(json.dumps({"ok": True, "token": "tok-from-main"}).encode("utf-8"))
    monkeypatch.setattr(dt.urllib.request, "urlopen", fake_urlopen)
    assert dt.register_token("s7") == "tok-from-main"
    req, _ = seen[-1]
    assert req.full_url == "http://127.0.0.1:9/api/doc/page/bridge"
    assert req.get_header("X-fc-internal") == "k-secret"
    assert json.loads(req.data.decode("utf-8")) == {"op": "register", "sid": "s7"}
    dt.push_sync_status({"synced": ["docx"]})
    assert json.loads(seen[-1][0].data.decode("utf-8"))["op"] == "sync_status"
    assert ds._DOC_TOKENS == {}


def test_token_registration_failure_is_soft(monkeypatch):
    """主进程没起来：登记失败只返回空串、不抛——会话照常启动，其余环境照常注入。"""
    ds.reset_all()
    monkeypatch.setenv(dt.SECRET_ENV, "k1")

    def boom(*a, **k):
        raise OSError("connection refused")
    monkeypatch.setattr(dt, "_bridge", boom)
    assert dt.register_token("s1") == ""
    dt.revoke_token("s1")                              # 不抛
    dt.push_sync_status({})                            # 不抛
    assert ds._DOC_TOKENS == {}


def test_process_topology_contract():
    """默认形态下登记令牌的 harness 在 worker、校验令牌的路由在主进程，所以
    worker 侧的登记必须经内部通道走，且主进程给的密钥不能传给 AI 的脚本。
    conftest 把测试强制成单进程，这类问题在测试里本来就看不见——只能靠契约。"""
    def read(rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return f.read()
    server, worker = read("src/server.py"), read("src/worker_app.py")
    session, conftest = read("src/harness/session.py"), read("tests/conftest.py")
    assert 'CLAUDE_OFFLOAD = os.environ.get("CLAUDE_INLINE") != "1"' in server
    # 主进程经积木框架挂载 doc_api（process="main"），worker 挂载 harness（process="worker"）：
    # 直接按行为验证双进程拓扑，不再脆弱地钉内部挂载别名
    from src.core.registry import load_all
    from src.doc.plugin import PLUGIN as _doc_plugin
    assert _doc_plugin.process == "main" and "src.doc.doc_api:bp" in _doc_plugin.refs()
    main_names = {p.name for p in load_all(process="main", strict=True)}
    worker_names = {p.name for p in load_all(process="worker", strict=True)}
    assert "doc" in main_names and "doc" not in worker_names
    assert "harness" in worker_names and "harness" not in main_names
    assert "mount_all" in server and "mount_all" in worker
    assert 'env["FC_INTERNAL_SECRET"]' in worker and "set_internal_secret" in worker
    assert "register_token(self.sid)" in session and "_ds.register_doc_token" not in session
    assert "env.pop(_dt.SECRET_ENV, None)" in session
    assert "_dt.revoke_token(self.sid" in session            # close() 与 kill_proc() 里都有
    assert 'os.environ.setdefault("CLAUDE_INLINE", "1")' in conftest
    assert "_ds.get_doc_skills_status()" in read("src/res/res_api.py")   # 设置页读主进程那一份


def test_is_test_process_detector(monkeypatch):
    """防写用户真实技能目录的最后一道闸，它的真实逻辑要有用例。"""
    monkeypatch.delenv("FC_TEST_CHILD", raising=False)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(dt, "_st", types.SimpleNamespace(FC_TEST_ISOLATED=False))
    assert dt._is_test_process() is False
    assert dt._skills_root() == os.path.join(os.path.expanduser("~"), ".claude", "skills")   # 只算路径
    for how in ("FC_TEST_CHILD", "PYTEST_CURRENT_TEST", "FC_TEST_ISOLATED"):
        if how == "FC_TEST_ISOLATED":
            monkeypatch.setattr(dt, "_st", types.SimpleNamespace(FC_TEST_ISOLATED=True))
        else:
            monkeypatch.setenv(how, "1")
        assert dt._is_test_process() is True, how
        monkeypatch.delenv("FC_TEST_CHILD", raising=False)
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        monkeypatch.setattr(dt, "_st", types.SimpleNamespace(FC_TEST_ISOLATED=False))
    monkeypatch.setenv("FC_TEST_CHILD", "1")
    with pytest.raises(dt.SyncRefused):
        dt._skills_root()


def test_session_injects_doc_env_into_the_child_environment(env, runtime, monkeypatch):
    """HarnessSession 给子进程的环境里真的有这些变量（2026-11-30 自审 R-11：
    这段注入链路原来零覆盖）。按 worker 形态走：令牌经通道、密钥不外传。"""
    from src.harness.session import HarnessSession
    monkeypatch.setenv("FC_SKILLS_TARGET", str(env.target))     # 同步真的发生，落在 tmp 里
    monkeypatch.setenv(dt.SECRET_ENV, "leak-me-if-you-can")
    seen = []

    def fake_bridge(op, timeout=10.0, **payload):
        seen.append((op, payload))
        return {"ok": True, "token": "t-from-main"} if op == "register" else {"ok": True}
    monkeypatch.setattr(dt, "_bridge", fake_bridge)
    s = HarnessSession("sid-inject-0001")
    out = s._doc_env({"PATH": "orig"})
    assert out["FC_DOC_ENV"] == "1" and out["PYTHONDONTWRITEBYTECODE"] == "1"
    assert out["PATH"].startswith(str(runtime.base / "docenv" / "python") + os.pathsep)
    assert out["PATH"].endswith(os.pathsep + "orig")
    assert out["NODE_PATH"] == str(runtime.base / "docenv" / "node_modules")
    assert out["FC_SKILLS_DIR"] == str(runtime.base / "skills")
    assert out["FC_DOC_TOKEN"] == "t-from-main" and s._doc_token == "t-from-main"
    assert dt.SECRET_ENV not in out                            # 密钥不传给 AI 的脚本
    assert "FC_INTERNAL_SECRET" not in out
    assert sorted(os.listdir(str(env.target))) == sorted(inst(n) for n in ALL)   # 八个技能都同步过去了
    assert ("register", {"sid": "sid-inject-0001"}) in seen
    assert any(op == "sync_status" for op, _p in seen)
    assert "orig" in out["PATH"] and out["PATH"].count("orig") == 1
    # 会话关闭：令牌经通道撤销
    s.close()
    assert ("revoke", {"sid": "sid-inject-0001"}) in seen and s._doc_token is None


# ---- worker 形态的能力表（2026-12-03 审计 P1 的行为级验收）----
# 能力表按进程隔离：worker 里只有 harness 的 consts / lifecycle / session、lanzi、net/proxy。
# 积木 2.0 批 2 把 doc_tools 对 res_boot / skills_repo 的依赖改成查表——doc_tools 属于 doc
# 域（主进程侧插件），按「文件归属」看是同进程；实际它被 harness/session.py 的 _doc_env()
# （worker 每条会话必经）导入执行，查表全部落空：真实 worker 日志里每条新会话一条
# 「文档运行时的环境注入失败」，8 个内置技能一个不落位。上面的用例全绿是因为 conftest 给
# 测试进程登记了全量能力、env 夹具又把 runtime_root 换成了假的。下面把表换成 worker 的
# 那张，落点仍然隔离在 tmp 里。runtime_root 也换成 tmp 里的：它原先只算路径不写盘，
# 2026-12-07 起 build_env 会在把路径交给会话之前补放 LibreOffice 自带的运行库
# （res_boot.applocal_crt），用真的就写到了用户真实的工具目录里——conftest 的
# tool_dir_write_guard 现在会当场拦下。

@pytest.fixture
def worker_shape(tmp_path, monkeypatch, capability_table):
    """能力表 = 真实 worker 会有的那一张；文档环境注入的落点都在 tmp 里。"""
    from src import app_state as st
    from src.core import capability as cap, registry
    cap.reset()                                   # capability_table 给的是副本，用例后还原
    for p in registry.load_all(process="worker"):
        cap.provide_all(p.provided_modules(), owner=p.name)
    assert not ({"res/res_boot", "harness/skills_repo"} & set(cap.provided()))   # 前提：worker 里查不到
    target = tmp_path / "claude_skills"
    monkeypatch.setattr(dt, "runtime_root", lambda: str(tmp_path / "offline_runtime"))
    _tool_folder(monkeypatch, tmp_path / "app")
    docenv = tmp_path / "docenv"                # 把 docenv 做好（同 runtime 夹具）：
    py = docenv / "python"                      # 没做好时 build_env 本来就不注入 FC_DOC_ENV
    _touch(str(py / "fc-python.exe"))
    os.makedirs(str(py / "Lib" / "site-packages"))
    _touch(str(docenv / "qpdf" / "qpdf.exe"))
    for name in dt.NODE_LIBS:
        _touch(str(docenv / "node_modules" / name / "package.json"))
    monkeypatch.setattr(dt, "_st", types.SimpleNamespace(
        BASE_DIR=st.BASE_DIR, HOME_DIR=st.HOME_DIR,
        SKILLS_DIR=st.SKILLS_DIR, DOCENV_DIR=str(docenv)))
    monkeypatch.setenv("FC_SKILLS_TARGET", str(target))
    # 内部密钥在环境里才算 worker（in_worker）：令牌经通道到主进程登记，不出本进程落盘
    monkeypatch.setenv(dt.SECRET_ENV, "leak-me-if-you-can")
    monkeypatch.setattr(dt, "_bridge",
                        lambda op, timeout=10.0, **payload: {"ok": True, "token": "t-from-main"})
    dt.reset_sync_cache()
    return types.SimpleNamespace(target=target, docenv=docenv)


def _run_doc_env(caplog, sid):
    from src.harness.session import HarnessSession
    with caplog.at_level(logging.WARNING, logger="src.harness.session"):
        s = HarnessSession(sid)
        out = s._doc_env({"PATH": "orig"})
        s.close()
    return out


def test_session_doc_env_works_with_only_the_worker_capabilities(worker_shape, caplog):
    """worker 形态下会话的文档环境注入必须成功：静态守卫（test_capability）管代码形态，
    这条管真实行为——conftest 的全量能力盖不住进程错配。"""
    out = _run_doc_env(caplog, "sid-worker-shape-0001")
    assert not [r for r in caplog.records if "失败" in r.getMessage()], caplog.text
    assert out["FC_DOC_ENV"] == "1" and out["FC_DOC_TOKEN"] == "t-from-main"
    assert dt.SECRET_ENV not in out                 # 密钥只留在 worker 自己手里
    assert out["PATH"].startswith(str(worker_shape.docenv / "python") + os.pathsep)
    assert out["NODE_PATH"] == str(worker_shape.docenv / "node_modules")
    assert sorted(os.listdir(str(worker_shape.target))) == sorted(inst(n) for n in ALL)   # 八个技能都落位


def test_worker_shape_check_catches_lookup_against_main_side_capabilities(worker_shape, caplog, monkeypatch):
    """对照（证明上一条不是恒绿）：把 doc_tools 的两个取法换回「查表」——批 2 的写法——
    上一条用例的断言必须红。"""
    from src.core import capability as cap
    monkeypatch.setattr(dt, "_res_boot", lambda: cap.require("res", "res_boot"))
    monkeypatch.setattr(dt, "_skills_repo", lambda: cap.lookup("harness", "skills_repo"))
    out = _run_doc_env(caplog, "sid-worker-shape-0002")
    assert any("文档运行时的环境注入失败" in r.getMessage() for r in caplog.records), caplog.text
    assert "FC_DOC_ENV" not in out
    assert not os.path.exists(str(worker_shape.target)) or not os.listdir(str(worker_shape.target))


def test_session_env_survives_a_failing_sync(runtime, monkeypatch):
    """同步抛异常（落点建不出来）：令牌与环境照样注入，失败有日志（自审 R-3）。"""
    from src.harness.session import HarnessSession
    monkeypatch.delenv(dt.SECRET_ENV, raising=False)

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(dt, "sync_skills", boom)
    s = HarnessSession("sid-inject-0002")
    out = s._doc_env({})
    assert out["FC_DOC_ENV"] == "1" and out["FC_DOC_TOKEN"] and out["NODE_PATH"]
    s.close()


def test_session_env_when_token_registration_fails(runtime, monkeypatch):
    """令牌登记不上：只是没有 FC_DOC_TOKEN，其余照常。"""
    from src.harness.session import HarnessSession
    monkeypatch.delenv(dt.SECRET_ENV, raising=False)

    def boom(*a, **k):
        raise OSError("no main")
    monkeypatch.setattr(dt, "register_token", boom)
    monkeypatch.setattr(dt, "sync_skills", lambda *a, **k: {})
    out = HarnessSession("sid-inject-0003")._doc_env({})
    assert "FC_DOC_TOKEN" not in out and out["FC_DOC_ENV"] == "1"


def test_ready_docenv_needs_libraries_and_node_packages(runtime):
    """目录建了一半不能算就绪（自审 R-8）。"""
    assert dt.docenv_ready() is True
    shutil.rmtree(str(runtime.base / "docenv" / "python" / "Lib"))
    assert dt.docenv_ready() is False
    os.makedirs(str(runtime.base / "docenv" / "python" / "Lib" / "site-packages"))
    os.remove(str(runtime.base / "docenv" / "node_modules" / "pdf-lib" / "package.json"))
    assert dt.docenv_ready() is False


def test_node_runtime_is_reported_or_empty(monkeypatch):
    monkeypatch.setattr(dt.shutil, "which", lambda n: r"C:\node\node.exe")
    assert dt.node_runtime() == r"C:\node\node.exe"
    monkeypatch.setattr(dt.shutil, "which", lambda n: None)
    assert dt.node_runtime() == ""


# =====================================================================
# 同步：字节码缓存、目标被删、清扫、落位复核、回滚重试（自审 R-1 / R-4 / R-6 / R-7）
# =====================================================================

def test_bytecode_cache_in_the_target_is_not_a_user_change(env):
    """技能脚本被 AI 当库导入一次就会在目标里留下 __pycache__：不算用户改过。"""
    r = dt.sync_skills()
    d = r["paths"]["docx"]
    _touch(os.path.join(d, "scripts", "__pycache__", "x.cpython-312.pyc"), "junk")
    _touch(os.path.join(d, "__pycache__", "y.pyc"), "junk")
    dt.reset_sync_cache()
    r = dt.sync_skills()
    assert "docx" in r["skipped"] and "docx" not in r["local_modified"]
    with open(os.path.join(str(env.skills / "docx"), "SKILL.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("v2\n")
    dt.reset_sync_cache()
    r = dt.sync_skills()
    assert "docx" in r["updated"] and "docx" not in r["local_modified"]


def test_source_bytecode_is_not_content_and_is_not_copied(env):
    """源目录里留着开发机生成的 __pycache__：不算内容，也不同步出去。"""
    _touch(str(env.skills / "docx" / "__pycache__" / "a.pyc"))
    _touch(str(env.skills / "docx" / "scripts" / "__pycache__" / "b.pyc"))
    r = dt.sync_skills()
    assert "docx" in r["synced"]
    assert not (env.target / inst("docx") / "__pycache__").exists()
    assert not (env.target / inst("docx") / "scripts" / "__pycache__").exists()
    assert "scripts/__pycache__/b.pyc" not in dt._read_marker(str(r["paths"]["docx"]))["files"]


def test_deleted_target_is_resynced_in_the_same_process(env):
    """用户删掉一个内置技能目录：同一个进程里再同步就补回来，不用等重启（自审 R-4）。"""
    r = dt.sync_skills()
    assert dt.sync_skills()["short_circuited"] is True
    shutil.rmtree(r["paths"]["pdf"])
    r = dt.sync_skills()
    assert r["short_circuited"] is False and "pdf" in r["synced"]
    assert os.path.isfile(os.path.join(r["paths"]["pdf"], ".fc-builtin"))
    assert "docx" in r["skipped"]                       # 没被动过的不重做


def test_short_circuit_expires_after_a_while(env, monkeypatch):
    dt.sync_skills()
    monkeypatch.setitem(dt._LAST, "at", dt.time.time() - dt._SHORT_CIRCUIT_S - 1)
    assert dt.sync_skills()["short_circuited"] is False


def test_sweep_leftovers(env):
    """上次同步被中断留下的目录：.fc-tmp-* 一律清；.fc-old-* 只在正式位置有
    内容时才清；名字不是内置技能的、不是目录的，一概不碰。"""
    r = dt.sync_skills()
    target = env.target
    dx, pd, xl = inst("docx"), inst("pdf"), inst("xlsx")
    _touch(str(target / (dx + ".fc-tmp-1-1") / "SKILL.md"))     # 写到一半的新内容
    _touch(str(target / (pd + ".fc-old-2-2") / "SKILL.md"))     # 正式位置还在：旧副本可清
    _touch(str(target / "notours.fc-tmp-1-1" / "x"))            # 不认识的名字
    _touch(str(target / (xl + ".fc-old-3-3") / "SKILL.md"))
    shutil.rmtree(str(target / xl))                              # 正式位置没了：旧副本是仅存的一份
    dt.reset_sync_cache()
    dt.sync_skills()
    assert not (target / (dx + ".fc-tmp-1-1")).exists()
    assert not (target / (pd + ".fc-old-2-2")).exists()
    assert (target / "notours.fc-tmp-1-1").exists()
    assert (target / (xl + ".fc-old-3-3")).exists()             # 这一轮还留着
    assert (target / xl / ".fc-builtin").exists()               # 正式位置补回来了
    dt.reset_sync_cache()
    dt.sync_skills()                                            # 下一轮才清
    assert not (target / (xl + ".fc-old-3-3")).exists()


def test_vanished_files_after_install_roll_the_update_back(env, monkeypatch):
    """落位后复核：刚写进去的文件少了（被杀毒隔离）——撤回这次替换，旧的回到
    原位，记一条错误（自审 R-7）。"""
    r = dt.sync_skills()
    first = r["paths"]["docx"]
    with open(os.path.join(first, "SKILL.md"), encoding="utf-8") as f:
        old_text = f.read()
    with open(os.path.join(str(env.skills / "docx"), "SKILL.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("v2\n")
    dt.reset_sync_cache()
    real = dt._tree_digest
    gone = []

    def vanish(root):
        digest, files = real(root)
        if os.path.normcase(root) == os.path.normcase(str(first)) and files and not gone:
            gone.append(1)
            files = dict(files)
            files.pop(next(k for k in files if k != "SKILL.md"))  # 复核时少了一个文件
        return digest, files
    monkeypatch.setattr(dt, "_tree_digest", vanish)
    r = dt.sync_skills()
    assert gone and "docx" in r["errors"] and "复核" in r["errors"]["docx"]
    with open(os.path.join(first, "SKILL.md"), encoding="utf-8") as f:
        assert f.read() == old_text                               # 旧内容回到了原位
    assert os.path.isfile(os.path.join(first, ".fc-builtin"))
    assert not [n for n in os.listdir(str(env.target)) if ".fc-tmp-" in n or ".fc-old-" in n]


def test_first_install_that_loses_files_leaves_nothing(env, monkeypatch):
    real = dt._tree_digest
    gone = []

    def vanish(root):
        digest, files = real(root)
        if os.path.normcase(root) == os.path.normcase(str(env.target / inst("docx"))) and files and not gone:
            gone.append(1)
            files = dict(files)
            files.pop(next(k for k in files if k != "SKILL.md"))
        return digest, files
    monkeypatch.setattr(dt, "_tree_digest", vanish)
    r = dt.sync_skills()
    assert gone and "docx" in r["errors"]
    assert not (env.target / inst("docx")).exists()                    # 半截的目录不留


def test_rollback_retries_then_restores(env, monkeypatch):
    """把旧的搬回去时前两次被占用：带重试的回滚最终成功，不留下 .fc-old-*。"""
    r = dt.sync_skills()
    first = r["paths"]["docx"]
    with open(os.path.join(str(env.skills / "docx"), "SKILL.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("v2\n")
    dt.reset_sync_cache()
    real_replace = os.replace
    blocked = []

    def flaky(src, dst):
        if ".fc-old-" in str(src) and len(blocked) < 2:
            blocked.append(1)
            # 被占用在 Windows 上的真实形态是 PermissionError（WinError 5 / 32）；
            # 底座只对它重试——一般的 OSError（磁盘满之类）不该白等
            raise PermissionError(13, "locked", str(src), 5)
        return real_replace(src, dst)
    monkeypatch.setattr(os, "replace", flaky)
    real_retry = skills_repo._replace_retry

    def failing_new(src, dst, tries=5):
        if ".fc-tmp-" in str(src):
            raise OSError("locked")
        return real_retry(src, dst, tries)
    monkeypatch.setattr(skills_repo, "_replace_retry", failing_new)
    r = dt.sync_skills()
    assert "docx" in r["errors"]
    assert len(blocked) == 2
    with open(os.path.join(first, "SKILL.md"), encoding="utf-8") as f:
        assert f.read() != "v2\n"                                  # 旧内容回到了原位
    assert not [n for n in os.listdir(str(env.target)) if ".fc-old-" in n or ".fc-tmp-" in n]


# =====================================================================
# 同步的边界（2026-11-30 自审 R-11 点名、原先没有用例的几条）
# =====================================================================

def _leftovers(target):
    return [n for n in os.listdir(str(target)) if ".fc-old-" in n or ".fc-tmp-" in n]


def test_copy_that_fails_halfway_leaves_no_half_directory(env, monkeypatch):
    """复制到一半失败（磁盘满、文件被占用）：这个技能报错、目标里没有它的半截目录，
    其余技能照常。原先只测了 copytree 一进门就抛的情况。"""
    real = shutil.copy2
    count = [0]

    def flaky(src, dst, *a, **k):
        if ".fc-tmp-" in str(dst):
            count[0] += 1
            if count[0] == 3:                       # 第三个文件写到一半
                raise OSError("disk full")
        return real(src, dst, *a, **k)
    monkeypatch.setattr(shutil, "copy2", flaky)
    r = dt.sync_skills()
    assert len(r["errors"]) == 1 and "disk full" in next(iter(r["errors"].values()))
    bad = next(iter(r["errors"]))
    assert set(r["synced"]) == set(ALL) - {bad} and not os.path.exists(r["paths"][bad])
    assert _leftovers(env.target) == []


@pytest.mark.parametrize("body", ["", "not json", "[1, 2]", '{"tool": "别的工具"}'])
def test_marker_that_is_broken_or_foreign_is_not_ours(env, body):
    """目标里的 .fc-builtin 坏了、为空、不是字典、或是别的工具写的：说不清是谁的，
    都不覆盖。坏的当作用户自己的同名技能（conflicts）；别的工具写的算被改过
    （local_modified）。"""
    mine = env.target / inst("docx")
    _touch(str(mine / "SKILL.md"), "someone's copy\n")
    _touch(str(mine / ".fc-builtin"), body)
    r = dt.sync_skills()
    assert "docx" not in r["synced"] + r["updated"]
    assert ("docx" in r["conflicts"]) or ("docx" in r["local_modified"])
    with open(os.path.join(str(mine), "SKILL.md"), encoding="utf-8") as f:
        assert f.read() == "someone's copy\n"
    assert set(r["synced"]) == set(ALL) - {"docx"}


def test_missing_source_directory_is_reported_not_a_crash(env):
    shutil.rmtree(str(env.skills / "pptx"))
    r = dt.sync_skills()
    assert "源目录缺 pptx" in r["errors"]["pptx"]
    assert set(r["synced"]) == set(ALL) - {"pptx"} and not os.path.exists(r["paths"]["pptx"])


def test_whole_source_tree_missing_is_one_error(env):
    shutil.rmtree(str(env.skills))
    r = dt.sync_skills()
    assert list(r["errors"]) == ["*"] and "内置技能目录不存在" in r["errors"]["*"]
    assert r["synced"] == [] and r["paths"] == {}


def test_concurrent_syncs_agree(env):
    """四个线程同时同步：谁先拿到锁谁写，其余的看到「内容一致、跳过」。结果互相
    不矛盾，目标目录完好，没有半截目录。"""
    import threading
    out, errs = [], []

    def run():
        try:
            out.append(dt.sync_skills())
        except Exception as e:                      # pragma: no cover - 出错就红
            errs.append(e)
    ts = [threading.Thread(target=run) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert errs == [] and len(out) == 4
    # 后面几轮要么看到「内容一致、跳过」，要么直接短路（把上一轮的结果原样带回）。
    # 不假设是哪一种，只要求互相不矛盾、没有出错
    for r in out:
        assert set(r["synced"]) | set(r["skipped"]) == set(ALL)
        assert r["errors"] == {} and r["target"] == out[0]["target"]
        assert r["conflicts"] == [] and r["local_modified"] == []
    # 磁盘上恰好是完整的一份：每个技能都在、带着标记，没有半截目录
    for name in ALL:
        assert os.path.isfile(os.path.join(out[0]["paths"][name], "SKILL.md"))
        assert os.path.isfile(os.path.join(out[0]["paths"][name], ".fc-builtin"))
    assert sorted(os.listdir(str(env.target))) == sorted(inst(n) for n in ALL)
    assert _leftovers(env.target) == []


def test_target_that_is_a_junction_to_elsewhere_is_not_written_through(env):
    """落点下的技能目录是个连接点、指向落点之外的别处：不顺着它往外写，别处的文件
    一个不动。Windows 的连接点（mklink /J）不需要特权就能建。"""
    import subprocess
    outside = env.tmp / "别处"
    _touch(str(outside / "SKILL.md"), "keep\n")
    env.target.mkdir(parents=True, exist_ok=True)
    link = env.target / inst("docx")
    r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                       capture_output=True)
    if r.returncode != 0:
        pytest.skip("这台机器上建不了连接点")
    try:
        assert os.path.isdir(str(link))              # 看起来就是个普通目录
        assert skills_repo._drop_dangling_link(str(link)) is False   # 目标还在：不是悬空，不拆
        res = dt.sync_skills()
        assert "docx" not in res["synced"] + res["updated"] and "docx" not in res["relinked"]
        assert ("docx" in res["conflicts"]) or ("docx" in res["errors"])
        assert os.path.isdir(str(link))              # 连接点还在：可能是有意建的，没被拆
        assert sorted(p.name for p in outside.iterdir()) == ["SKILL.md"]
        with open(os.path.join(str(outside), "SKILL.md"), encoding="utf-8") as f:
            assert f.read() == "keep\n"              # 没有被内置的版本覆盖
        assert set(res["synced"]) == set(ALL) - {"docx"}
    finally:
        os.rmdir(str(link))                          # 只摘掉连接点本身，不碰它指向的目录


def _mklink_junction(link, target):
    """建一个目录连接点（mklink /J 不需要特权）。建不了返回 False。"""
    import subprocess
    r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(target)],
                       capture_output=True)
    return r.returncode == 0


def test_dangling_link_at_the_slot_is_replaced_by_the_builtin_skill(env):
    """落点上是个**悬空**的连接点（指向的位置已经不存在）：摘掉链接本身，换成内置
    技能。2026-11-30 用户机器实锤：~/.claude/skills/ 下的 docx、pdf、pptx、xlsx 是
    8 月别的工具建的连接点，指向早已不存在的 ~/.agents/skills/ 下同名位置。四个内置
    技能因此同步不出去，AI 会话发现不了它们；报出来的还是句不相干的「技能名不合法」。"""
    gone = env.tmp / "早已不存在"
    gone.mkdir()
    env.target.mkdir(parents=True, exist_ok=True)
    link = env.target / inst("docx")
    if not _mklink_junction(link, gone):
        pytest.skip("这台机器上建不了连接点")
    shutil.rmtree(str(gone))                        # 目标没了 → 连接点悬空
    assert not os.path.exists(str(link)) and os.path.lexists(str(link))
    res = dt.sync_skills()
    assert "docx" in res["relinked"] and "docx" in res["synced"] and res["errors"] == {}
    assert not os.path.islink(str(link)) and not os.path.isjunction(str(link))   # 现在是个真目录
    assert os.path.isfile(os.path.join(res["paths"]["docx"], ".fc-builtin"))
    assert set(res["synced"]) == set(ALL)          # 被卡住的那个连同其余的都同步了


def test_rejected_skill_name_says_the_real_reason(env):
    """名字不合法，与「落点是指向别处的连接点」是两回事，报错不能都叫「技能名不合法」。"""
    for bad in ("", "a/b", "a\\b", ".", ".."):
        assert skills_repo._safe_skill_dir(bad, str(env.target)) is None
        assert skills_repo._why_skill_name_rejected(bad, str(env.target)) == "技能名不合法"
    outside = env.tmp / "别处"
    _touch(str(outside / "SKILL.md"), "keep\n")
    env.target.mkdir(parents=True, exist_ok=True)
    link = env.target / inst("pdf")
    if not _mklink_junction(link, outside):
        pytest.skip("这台机器上建不了连接点")
    try:
        assert skills_repo._safe_skill_dir(inst("pdf"), str(env.target)) is None
        why = skills_repo._why_skill_name_rejected(inst("pdf"), str(env.target))
        assert "连接点" in why and str(outside) in why and "技能名不合法" not in why
    finally:
        os.rmdir(str(link))


def test_empty_original_path_gets_no_empty_entry(runtime):
    """原来的 PATH 是空的：拼出来的路径里没有空项、结尾没有多余的分隔符。"""
    out = dt.build_env(token="t", base_env={})
    parts = out["PATH"].split(os.pathsep)
    assert parts and all(parts) and out["PATH"] == os.pathsep.join(parts)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
