# -*- coding: utf-8 -*-
"""提交号守卫单测。

撞号是手工取号的老毛病：看一眼最大号 → 写代码 → 几分钟后提交，
期间别的会话已经用掉同一号。这里钉住守卫的三条核心行为：
  1. 取号 = 全仓库已用最大号 + 1（--all，含其他分支）
  2. 标题号错/旧/跳/撞 → 改写成提交瞬间的下一个可用号
  3. 正文里**等于原标题号**的版本引用同步改写，别号（a002 这类历史引用）保留
"""
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import version_guard as V  # noqa: E402


def _git(repo, *a, **kw):
    return subprocess.run(["git"] + list(a), cwd=repo, check=True,
                          capture_output=True, **kw).stdout.decode()


def _v(num, ver="4.2.0"):
    """运行时拼版本号（避免字面 aNNN 被本仓库的 pre-commit 钩子当未来号改写）。"""
    return "v%s-a%03d" % (ver, num)


@pytest.fixture
def repo(tmp_path):
    r = str(tmp_path / "r")
    os.makedirs(r)
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    for num in (10, 11, 12):
        _git(r, "commit", "-q", "--allow-empty", "-m", "%s x" % _v(num))
    return r


def test_next_is_max_plus_one(repo):
    assert V.next_version(repo) == 13


def test_next_counts_other_branches(repo):
    """别的分支已用掉的号也要算——并发会话正是靠这条不撞号。"""
    _git(repo, "checkout", "-q", "-b", "side")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "%s side" % _v(20))
    _git(repo, "checkout", "-q", "master")
    assert V.next_version(repo) == 21


@pytest.mark.parametrize("old_num,expect_num", [
    (11, 13),      # 写旧了
    (99, 13),      # 跳号（未来号）
    (12, 13),      # 就是 HEAD 号（撞号）
])
def test_retitle_rewrites_to_next(repo, old_num, expect_num):
    msg = "%s 做点事\n\n说明" % _v(old_num)
    new, _o = V._retitle(msg, "4.2.0", V.next_version(repo))
    assert new.split("\n")[0].startswith("v4.2.0-a%03d " % expect_num)


def test_retitle_keeps_foreign_refs_and_updates_own():
    """正文里等于原标题号的引用跟着改；别的号这类历史引用必须保留。"""
    t640, t641, t629, t645 = ("a%d" % n for n in (640, 641, 629, 645))
    msg = ("%s 删区块\n\n"
           "%s 删内容、%s 删入口；同时 %s 那次洗白测试也一并改判。"
           % (_v(640), t640, t641, t629))
    new, old = V._retitle(msg, "4.2.0", 645)
    assert old == 640
    assert new.split("\n")[0].startswith(_v(645))
    assert "%s 删内容" % t645 in new    # 本号引用跟着改
    assert t629 in new                 # 历史引用保留
    assert t641 in new                 # 但别的号 → 保留


def test_retitle_ignores_unversioned_message():
    msg = "Merge branch 'x'"
    new, old = V._retitle(msg, "4.2.0", 645)
    assert new == msg and old is None


def _run_msg_hook(repo, msg):
    """跑一次 commit-msg 钩子，返回改写后的消息。"""
    p = os.path.join(repo, ".git", "MSG")
    with open(p, "w", encoding="utf-8") as f:
        f.write(msg)
    rc = V.hook_commit_msg(p, repo)
    with open(p, encoding="utf-8") as f:
        return rc, f.read()


def test_amend_keeps_head_number(repo):
    """用户令：--amend 是改写同一条提交，**不**提升版本号。

    原实现一律取「全仓库最大号 + 1」，导致 amend 的 a12 被顶成 a13，
    凭空吃掉一个号。标题号等于 HEAD 当前号时应原样保留。
    """
    rc, out = _run_msg_hook(repo, "%s 追加一点东西\n\n正文\n" % _v(12))
    assert rc == 0
    assert out.startswith(_v(12) + " "), out


def test_amend_keeps_head_number_when_body_mentions_it(repo):
    """amend 保留原号时，正文里对同号的引用也一并保持。"""
    rc, out = _run_msg_hook(
        repo, "%s 追加\n\n这次把 a12 的 P1 修掉了\n" % _v(12))
    assert rc == 0
    assert "把 a12 的" in out, out


def test_new_commit_still_bumps(repo):
    """非 amend（标题号 ≠ HEAD 号）仍照旧纠正——别把守卫改废了。"""
    rc, out = _run_msg_hook(repo, "%s 写了个旧号\n\n正文\n" % _v(5))
    assert rc == 0
    assert out.startswith(_v(13) + " "), out


def test_amend_with_wrong_version_still_bumps(repo):
    """版本段不一致（HEAD 是 v4.2.0，消息写 v4.3.0）不算 amend，仍纠正。"""
    rc, out = _run_msg_hook(repo, "%s 想改大版本\n" % _v(12, "4.3.0"))
    assert rc == 0
    assert out.startswith(_v(13) + " "), out


def test_pre_commit_bumps_future_num_only(repo):
    """暂存的新增行里出现未来号 → 改成本次号并重新 add；小号引用不动。

    未来号用运行时拼出来（`"a%d" % 700`）而不是字面量：否则本文件自身的
    新增行会被 pre-commit 钩子改写成当前号，测试自我矛盾。
    """
    fut = "a%d" % 700
    p = os.path.join(repo, "f.py")
    with open(p, "w", encoding="utf-8") as f:
        f.write("# a5 历史引用\nX = 1  # " + fut + " 笔误\n")
    _git(repo, "add", "f.py")
    V.hook_pre_commit(repo)
    s = open(p, encoding="utf-8").read()
    assert "a5 " in s, s
    assert fut not in s, s
    assert s.count("a%03d" % V.next_version(repo)) == 1, s


def test_install_uninstall_roundtrip(repo):
    assert V.install(repo) == 0
    for n in ("commit-msg", "pre-commit"):
        assert os.path.isfile(os.path.join(repo, ".git", "hooks", n))
    V.uninstall(repo)
    for n in ("commit-msg", "pre-commit"):
        assert not os.path.exists(os.path.join(repo, ".git", "hooks", n))


def test_install_refuses_foreign_hook(repo):
    p = os.path.join(repo, ".git", "hooks", "pre-commit")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\necho mine\n")
    assert V.install(repo) == 3
    with open(p, encoding="utf-8") as f:
        assert "echo mine" in f.read(), "别人的钩子不能被覆盖"
