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
from src import doc_store as ds  # noqa: E402
from src import doc_tools as dt  # noqa: E402
from src import skills_repo  # noqa: E402

ALL = list(dt.BUILTIN_SKILLS)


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
    monkeypatch.setattr(dt, "_st", types.SimpleNamespace(BASE_DIR=str(base), HOME_DIR=str(base)))
    monkeypatch.setattr(dt, "runtime_root", lambda: str(rt))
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


def test_dir_with_bare_python_entry_is_skipped_with_a_warning(runtime, caplog):
    """其余目录里混进裸 Python 入口：整个目录不进 PATH，并留下告警。"""
    qpdf = runtime.base / "docenv" / "qpdf"
    _touch(str(qpdf / "pythonw.exe"))
    with caplog.at_level("WARNING", logger="src.doc_tools"):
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
    assert m["files"]["SKILL.md"] == hashlib.sha256(
        (b"---\nname: docx\n---\n# docx\n")).hexdigest()
    assert m["hash"] == dt._tree_digest(str(env.skills / "docx"))[0]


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
    os.makedirs(str(env.target / "docx"))
    with open(str(env.target / "docx" / "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("user's own docx skill\n")
    r = dt.sync_skills()
    assert r["conflicts"] == ["docx"]
    assert "docx" not in r["synced"]
    with open(str(env.target / "docx" / "SKILL.md"), encoding="utf-8") as f:
        assert f.read() == "user's own docx skill\n"
    assert not os.path.exists(str(env.target / "docx" / ".fc-builtin"))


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
    assert not os.path.exists(str(env.target / "docx"))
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
    os.makedirs(str(env.target / "docx"))
    with open(str(env.target / "docx" / "SKILL.md"), "w", encoding="utf-8") as f:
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
    from src import doc_api as api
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
    assert "app.register_blueprint(doc_bp)" in server        # 主进程无条件注册 page 路由
    assert 'env["FC_INTERNAL_SECRET"]' in worker and "set_internal_secret" in worker
    assert "register_token(self.sid)" in session and "_ds.register_doc_token" not in session
    assert "env.pop(_dt.SECRET_ENV, None)" in session
    assert "_dt.revoke_token(self.sid" in session            # close() 与 kill_proc() 里都有
    assert 'os.environ.setdefault("CLAUDE_INLINE", "1")' in conftest
    assert "_ds.get_doc_skills_status()" in read("src/res_api.py")   # 设置页读主进程那一份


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
    assert sorted(os.listdir(str(env.target))) == sorted(ALL)   # 八个技能都同步过去了
    assert ("register", {"sid": "sid-inject-0001"}) in seen
    assert any(op == "sync_status" for op, _p in seen)
    assert "orig" in out["PATH"] and out["PATH"].count("orig") == 1
    # 会话关闭：令牌经通道撤销
    s.close()
    assert ("revoke", {"sid": "sid-inject-0001"}) in seen and s._doc_token is None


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
    assert not (env.target / "docx" / "__pycache__").exists()
    assert not (env.target / "docx" / "scripts" / "__pycache__").exists()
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
    _touch(str(target / "docx.fc-tmp-1-1" / "SKILL.md"))        # 写到一半的新内容
    _touch(str(target / "pdf.fc-old-2-2" / "SKILL.md"))         # 正式位置还在：旧副本可清
    _touch(str(target / "notours.fc-tmp-1-1" / "x"))            # 不认识的名字
    _touch(str(target / "xlsx.fc-old-3-3" / "SKILL.md"))
    shutil.rmtree(str(target / "xlsx"))                          # 正式位置没了：旧副本是仅存的一份
    dt.reset_sync_cache()
    dt.sync_skills()
    assert not (target / "docx.fc-tmp-1-1").exists()
    assert not (target / "pdf.fc-old-2-2").exists()
    assert (target / "notours.fc-tmp-1-1").exists()
    assert (target / "xlsx.fc-old-3-3").exists()                 # 这一轮还留着
    assert (target / "xlsx" / ".fc-builtin").exists()            # 正式位置补回来了
    dt.reset_sync_cache()
    dt.sync_skills()                                            # 下一轮才清
    assert not (target / "xlsx.fc-old-3-3").exists()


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
        if os.path.normcase(root) == os.path.normcase(str(env.target / "docx")) and files and not gone:
            gone.append(1)
            files = dict(files)
            files.pop(next(k for k in files if k != "SKILL.md"))
        return digest, files
    monkeypatch.setattr(dt, "_tree_digest", vanish)
    r = dt.sync_skills()
    assert gone and "docx" in r["errors"]
    assert not (env.target / "docx").exists()                    # 半截的目录不留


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
            raise OSError("locked")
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
    mine = env.target / "docx"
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
    assert sorted(os.listdir(str(env.target))) == sorted(ALL)
    assert _leftovers(env.target) == []


def test_target_that_is_a_junction_to_elsewhere_is_not_written_through(env):
    """落点下的技能目录是个连接点、指向落点之外的别处：不顺着它往外写，别处的文件
    一个不动。Windows 的连接点（mklink /J）不需要特权就能建。"""
    import subprocess
    outside = env.tmp / "别处"
    _touch(str(outside / "SKILL.md"), "keep\n")
    env.target.mkdir(parents=True, exist_ok=True)
    link = env.target / "docx"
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
    link = env.target / "docx"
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
    link = env.target / "pdf"
    if not _mklink_junction(link, outside):
        pytest.skip("这台机器上建不了连接点")
    try:
        assert skills_repo._safe_skill_dir("pdf", str(env.target)) is None
        why = skills_repo._why_skill_name_rejected("pdf", str(env.target))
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
