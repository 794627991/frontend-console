# -*- coding: utf-8 -*-
"""文档目录终态的守卫（2026-12-03 用户令三次整理：闲时审计与审计历史合并为 审计，
archive 取消，规范收进 规范/）。

起因：整理时靠手工同步引用，漏了 4 个文件 5 处（并行审计只抓到其中 1 处）——指向
已搬家文件的路径没有任何东西会报。这里钉两件事：
  1. 目录终态：三个旧目录不存在，五个新目录都在；
  2. 入库的文本文件里，指向旧目录下**某个文件**的路径必须在仓库里存在。

第 2 条按「引用的路径在不在」判定，不是见到旧目录名就报——docs/README.md 里
「闲时审计 与 审计历史 合并为 审计」「archive 取消」这类描述归档动作的历史叙述，
后面不跟文件名，不算坏链。
"""
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OLD_DIRS = ("archive", "闲时审计", "审计历史")
NEW_DIRS = ("审计", "规范", "设计历史", "待办与报告", "release-notes")

# docs/<旧目录>/<文件>：路径到第一个空白或成对的标点为止。前面必须是分隔符——
# 网址中间的同名路径（example.com/docs/archive/…）不是本工程的引用
_BAD_REF = re.compile(
    r"(?<![\w./\\-])docs[\\/](archive|闲时审计|审计历史)[\\/]([^\s`'\"，。；：）(（]+)")
_TEXT_EXT = (".md", ".py", ".js", ".mjs", ".cjs", ".json", ".yaml", ".yml", ".txt",
             ".bat", ".cmd", ".html", ".css", ".nsh", ".spec", ".toml", ".ini", ".cfg")
# 第三方产物不是本工程写的，不替它们守
_SKIP_PREFIX = ("vendor/", "web/vendor/", "offline_assets/", "node_modules/", ".temp/")


def broken_refs(root, files):
    """[(相对路径, 行号, 引用的路径)]：引用了旧目录下的文件，而那个文件在 root 下不存在。"""
    out = []
    for rel in files:
        if rel.startswith(_SKIP_PREFIX) or not rel.lower().endswith(_TEXT_EXT):
            continue
        p = os.path.join(root, rel)
        try:
            if not os.path.isfile(p) or os.path.getsize(p) > 2 * 1024 * 1024:
                continue
            text = open(p, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            for m in _BAD_REF.finditer(line):
                ref = "docs/%s/%s" % (m.group(1), m.group(2).replace("\\", "/"))
                if not os.path.exists(os.path.join(root, *ref.split("/"))):
                    out.append((rel, i, ref))
    return out


def _tracked_files():
    """入库文件的相对路径（正斜杠）。本机没有 git 时返回 None。"""
    try:
        r = subprocess.run(["git", "-C", ROOT, "ls-files", "-z", "--cached"],
                           capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return [x.decode("utf-8", "replace").replace("\\", "/")
            for x in r.stdout.split(b"\0") if x]


def test_doc_dirs_final_state():
    docs = os.path.join(ROOT, "docs")
    for d in OLD_DIRS:
        assert not os.path.exists(os.path.join(docs, d)), "docs/%s 已取消，不许回来" % d
    for d in NEW_DIRS:
        assert os.path.isdir(os.path.join(docs, d)), "docs/%s 必须在" % d


def test_no_tracked_file_points_into_retired_doc_dirs():
    files = _tracked_files()
    if files is None:
        pytest.skip("本机没有 git，取不到入库文件清单")
    # 排除本文件：下面对照用例里必须写完整的坏链字面量才能自检，而本守卫扫的恰好是
    # 入库文件。a725 提交前本文件还未跟踪、扫不到自己，入库后立刻自扫必红
    # （2026-12-03 提交后的第一次全量抓到）——扫入库文件的守卫，写的时候就要想到
    # 自己也会入库
    SELF = "tests/test_doc_paths.py"
    bad = broken_refs(ROOT, [f for f in files if f != SELF])
    assert bad == [], "以下引用指向已取消目录下不存在的文件（文件搬家了，引用没跟）：\n  " + \
        "\n  ".join("%s:%d → %s" % x for x in bad)


def test_broken_refs_detector_is_not_a_noop(tmp_path):
    """对照：检测器要能报坏链、放过历史叙述与真实存在的文件（证明上面不是空转）。"""
    def put(rel, text):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return rel.replace("\\", "/")

    a = put("docs/x/a.md", "见 `docs/archive/梳理_四路实测.md` 的实测\n")
    assert broken_refs(str(tmp_path), [a]) == [(a, 1, "docs/archive/梳理_四路实测.md")]
    # 描述归档动作、后面不跟文件名：不算坏链
    b = put("docs/x/b.md",
            "`闲时审计/` 与 `审计历史/` 合并为 `审计/`；`archive/` 取消。\n"
            "规则自 docs/archive/ 迁入 docs/规范/ （2026-12-03）。\n")
    assert broken_refs(str(tmp_path), [b]) == []
    # 网址中间的同名路径不是本工程的引用（对照测试第一版在这里红过：正则原先
    # 不看前一个字符，example.com/docs/archive/… 也被当成坏链）
    c = put("docs/x/c.md", "https://example.com/docs/archive/thing 与 D:\\x\\archive\\a\n")
    assert broken_refs(str(tmp_path), [c]) == []
    # 紧跟在括号、引号、反引号之后的算（真实的引用写法）
    g = put("docs/x/g.md", "（见 `docs/archive/a.md`、\"docs/闲时审计/b.md\" 与\n`docs/审计历史/c.md`）\n")
    assert [x[2] for x in broken_refs(str(tmp_path), [g])] == [
        "docs/archive/a.md", "docs/闲时审计/b.md", "docs/审计历史/c.md"]
    # 引用的文件真的在那个旧目录下：不断（「旧目录回来了」由 test_doc_dirs_final_state
    # 报，各管各的）。对照用例第一版把文件建在了 docs/审计/ 却引用 docs/闲时审计/——
    # 两个路径，检测器报得对，是用例写错
    put("docs/闲时审计/真实存在.md", "x\n")
    d = put("docs/x/d.md", "见 docs/闲时审计/真实存在.md 与 docs\\闲时审计\\真实存在.md\n")
    assert broken_refs(str(tmp_path), [d]) == []
    # 第三方产物与二进制不扫
    e = put("vendor/lib/big.js", "docs/archive/nope.js\n")
    f = put("docs/x/img.png", "docs/archive/nope.png\n")
    assert broken_refs(str(tmp_path), [e, f]) == []
    sys.stdout.flush()
