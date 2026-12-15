# -*- coding: utf-8 -*-
"""proc_tree：按父进程链认「是哪个会话的 AI 在调用」（并行会话开 AI 浏览器不再弹错会话）。

MCP 进程是 CLI 拉起来的（中间也许隔着一层启动脚本）、CLI 是会话的进程：请求头带来的
进程号沿父进程链往上找，命中会话表里哪个会话的进程号就是它。Windows 的进程快照
（CreateToolhelp32Snapshot）在测试里一律换成假表——不起外部命令、不碰真进程表，
用例钉的是「沿链找、断链停、兜圈不绕、认不出回空」这套纯逻辑。
"""
import os
import sys
import threading
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import consts  # noqa: E402
from src.harness import proc_tree as pt  # noqa: E402


def _with_table(monkeypatch, table):
    """进程快照换假表：{进程号: 父进程号}。真快照要 Windows 的 ctypes 调用，测试
    只钉查找逻辑。"""
    monkeypatch.setattr(pt, "_snapshot_parents", lambda: dict(table))


def _with_sessions(monkeypatch, pids):
    """会话表里放几个假会话（session_sid_of 只看 _proc.pid）；monkeypatch 结束自动
    还原，不污染别的用例。"""
    sess = {("sid-%d" % i): types.SimpleNamespace(_proc=types.SimpleNamespace(pid=p))
            for i, p in enumerate(pids)}
    monkeypatch.setattr(consts, "_sessions", sess)


def test_ancestors_walks_up_the_parent_chain(monkeypatch):
    """链上每一级都在：[自己, 父, 祖父, …]。"""
    _with_table(monkeypatch, {300: 200, 200: 100, 100: 0})
    assert pt.ancestors(300) == [300, 200, 100]


def test_ancestors_stops_at_a_broken_link(monkeypatch):
    """父进程已经不在表里（起快照那一刻已退出）：它报的父号还收进链（子进程手里就
    记着这个号），但号之上查不到条目就停在断处，不再往上猜。"""
    _with_table(monkeypatch, {300: 9999})
    assert pt.ancestors(300) == [300, 9999]


def test_ancestors_stops_at_a_loop(monkeypatch):
    """表里指回自己、或兜成圈：不绕圈跑。"""
    _with_table(monkeypatch, {300: 300})
    assert pt.ancestors(300) == [300]
    _with_table(monkeypatch, {300: 200, 200: 300})
    assert pt.ancestors(300) == [300, 200]


def test_ancestors_respects_the_limit(monkeypatch):
    """最多往上 limit 层（默认 8）：进程表异常时也不至于沿一条坏链走远。"""
    _with_table(monkeypatch, {i: i - 1 for i in range(1, 40)})
    chain = pt.ancestors(39)
    assert chain[0] == 39 and len(chain) == 9, chain          # 自己 + 8 层祖先


def test_session_sid_of_finds_the_session_up_the_chain(monkeypatch):
    """MCP(300) ← 启动脚本(200) ← CLI(100)，CLI 是 sid-0 的进程：隔层报来也一样
    认到 sid-0（进程号在请求头里是字符串）。"""
    _with_table(monkeypatch, {300: 200, 200: 100, 100: 0})
    _with_sessions(monkeypatch, [100, 4242])
    assert pt.session_sid_of(300) == "sid-0"
    assert pt.session_sid_of(200) == "sid-0"
    assert pt.session_sid_of("300") == "sid-0"


def test_session_sid_of_returns_empty_when_no_session_is_on_the_chain(monkeypatch):
    """链上没有任何会话的进程（请求来自别的工具里的同一个 MCP）：认不出，空串。
    报上来的号本身就是会话进程的（链的第一层）也算命中。对照（变异自检）：把父进程
    链拿掉（快照为空，= 非 Windows / 快照失败时的样子），会话表里明明有那个进程号
    也认不出——命中确实来自父进程链，不是会话表自己。"""
    _with_table(monkeypatch, {300: 200, 200: 0})
    _with_sessions(monkeypatch, [4242])
    assert pt.session_sid_of(300) == ""                # 4242 不在这条链上
    _with_sessions(monkeypatch, [300])
    assert pt.session_sid_of(300) == "sid-0"           # 链的第一层就是会话进程：命中
    # 对照（变异自检）：把父进程链拿掉（快照为空，= 非 Windows / 快照失败时的样子）
    # ——链只剩报上来的号本身：够不着上层的会话进程（命中确实靠链往上延伸）；但号
    # 本身就是会话进程时仍命中（链永远先含自己，不靠快照）
    _with_table(monkeypatch, {})
    _with_sessions(monkeypatch, [100])
    assert pt.session_sid_of(200) == ""
    assert pt.session_sid_of(100) == "sid-0"


def test_session_sid_of_rejects_bad_input(monkeypatch):
    """请求头为空、全空白、不是数字、0、负数：一律空串（当「没带」处理，不抛）。
    对照：合法的进程号能认出来。"""
    _with_table(monkeypatch, {100: 0})
    _with_sessions(monkeypatch, [100])
    for bad in ("", "   ", "abc", "12x", None, 0, -5, "0", "-5"):
        assert pt.session_sid_of(bad) == "", bad
    assert pt.session_sid_of(100) == "sid-0"


def test_snapshot_parents_is_empty_off_windows(monkeypatch):
    """不是 Windows：如实返回空表——session_sid_of 随之认不出（文件头承诺的边界）。
    本测试在 Windows 上跑，把 os.name 换掉走的就是那条早退分支。"""
    monkeypatch.setattr(pt.os, "name", "posix")
    assert pt._snapshot_parents() == {}


def test_the_chain_and_the_table_lookup_are_separate_steps(monkeypatch):
    """父进程链与会话表分两步取：进程快照在哪个进程拍都一样，会话表只在 worker 进程里有——
    主进程拍完链、本进程的表里查不到，就带着链去问 worker（那边用同一个 sid_in_chain 查自己
    的表）。"""
    _with_table(monkeypatch, {300: 200, 200: 100, 100: 0})
    _with_sessions(monkeypatch, [4242])                 # 主进程视角：表里没有这条链上的会话
    chain = pt.chain_of("300")
    assert chain == [300, 200, 100]
    assert pt.sid_in_chain(chain) == ""
    _with_sessions(monkeypatch, [100])                  # worker 视角：表里有
    assert pt.sid_in_chain(chain) == "sid-0"            # 同一条链、同一个查法
    assert pt.chain_of("") == [] and pt.chain_of("abc") == [] and pt.sid_in_chain([]) == ""
