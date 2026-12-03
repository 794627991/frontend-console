# -*- coding: utf-8 -*-
"""pytest 全局隔离（a452，第二轮对抗审计 P1）。

**必须在任何测试模块导入之前**设 CLAUDE_INLINE=1：

`src/server.py` 在**模块导入期**就把
`CLAUDE_OFFLOAD = os.environ.get("CLAUDE_INLINE") != "1"` 固化成常量。
pytest 按文件名序收集，`test_route_smoke.py` 先于 `test_v4_inc.py` 导入，
一旦它先把 `src.server` 拉进来，offload 就被钉死为 True（harness 蓝图不
注册、只剩 `/<path:sub>` 落点）。之后 `test_v4_inc.py` 里再
`os.environ.setdefault("CLAUDE_INLINE","1")` 已经晚了——模块级常量不会重读，
`/api/harness/v4/stream` 返回 503，7 条用例全挂（而单跑该文件却全过）。

conftest.py 由 pytest 在收集测试模块**之前**导入，是唯一可靠的注入点。
"""
import os

os.environ.setdefault("CLAUDE_INLINE", "1")
# a561 审计 F13：残留环境不得让 pytest 变成"真应用实例"起 bot/
# 自动登录（hiklink._autostart / proxy_module_init 都认这个标志）
os.environ.pop("FC_APP_BOOT", None)

# 测试身份血缘标记（第七轮 R7-1 高危）：必须在这里设，且必须先于任何
# 测试模块导入 app_state。
# conftest.py 由 pytest 在**收集阶段**导入——早于测试模块；而
# PYTEST_CURRENT_TEST 只在每条用例执行期间存在，收集阶段没有它，
# app_state 的自隔离靠它认不出 pytest，于是「跑 pytest」会读写用户真实的
# 数据目录、并把指针写进真实的 %APPDATA%。app_state 侧也加了按 argv[0]
# 认 pytest 入口的判定，这里是第二道（不依赖 app_state 那条判定对不对）。
os.environ.setdefault("FC_TEST_CHILD", "1")


# ---------------------------------------------------------------------
# 写盘类测试的隔离闸门（非 autouse：需要的测试文件自己以 autouse 引用）
#
#   @pytest.fixture(autouse=True)
#   def _gate(isolation_gate): pass
#
# AGENTS.md 权限铁律：未证明隔离生效，不得运行会写盘的验证。app_state 的测试
# 自隔离在**导入期**才把 tempfile 与 FC_STATE_DIR 钉进工程内的 .temp，而 conftest
# 只设了标记不去触发它——所以这里显式导入一次，再让被测环境自己报告它的临时目录
# 和状态目录，不在允许的根之内就中止。
# ---------------------------------------------------------------------
import os as _os
import sys as _sys
import tempfile as _tempfile

import pytest as _pytest

_ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _ROOT not in _sys.path:
    _sys.path.insert(0, _ROOT)
import src.app_state as _app_state  # noqa: E402,F401


def _under(root, p):
    """p 是 root 本身或在 root 之下。两边都先解析，大小写按本平台归一。"""
    root = _os.path.normcase(_os.path.realpath(root))
    p = _os.path.normcase(_os.path.realpath(p))
    return p == root or p.startswith(root + _os.sep)


def allowed_temp_roots():
    """测试可以落盘的根：工程内的 .temp，或显式指定的 FC_TEST_TMP。"""
    roots = [_os.path.join(_ROOT, ".temp")]
    t = (_os.environ.get("FC_TEST_TMP") or "").strip()
    if t:
        roots.append(_os.path.abspath(t))
    return roots


@_pytest.fixture(scope="session")
def isolation_gate():
    """先自检比对函数，再让被测环境自己报告它的临时目录和状态目录。"""
    # 自检：拿已知在内 / 已知在外的各比一次。「在外」要挑同前缀的兄弟目录
    # （`<工程>-evil`、`<工程>.temp-x`）——少了分隔符、只比字符串前缀的写法
    # 会把它们判成「在内」，拿工程根本身去比是测不出来的（2026-11-30 自审 G-15）
    inside = _os.path.join(_ROOT, "x", "y")
    assert _under(_ROOT, inside)
    for outside in (_os.path.abspath(_ROOT) + "-evil",
                    _os.path.join(_ROOT + ".temp-sibling", "x"),
                    _os.path.join(_ROOT, "..", "elsewhere")):
        assert not _under(_ROOT, outside), outside
    tmp = _tempfile.gettempdir()            # 被测进程自己报告的临时目录
    st = _os.environ.get("FC_STATE_DIR") or ""
    bad = []
    if not any(_under(r, tmp) for r in allowed_temp_roots()):
        bad.append("tempfile.gettempdir() = %s" % tmp)
    if not st or not any(_under(r, st) for r in allowed_temp_roots()):
        bad.append("FC_STATE_DIR = %r" % st)
    if bad:
        _pytest.fail("测试隔离没有生效，拒绝写盘：" + "；".join(bad))
    yield


# ---------------------------------------------------------------------
# 能力表：单元测试进程默认「全部域都已挂载」
# ---------------------------------------------------------------------
# 积木 2.0 起域间的按需依赖改走能力表（src/core/capability.py）：消费方
# `_cap.require("res", "res_boot")` 拿到的模块，由提供方的插件在**挂载成功后**
# 登记。真实进程走 registry.mount_all；pytest 进程不走启动入口、一个插件都不挂
# ——表是空的，于是凡是直接调消费函数的用例（res_boot.probe_*、
# doc_tools.sync_skills……）全红在 CapabilityMissing（第 2 批实测 131 条）。
# 改能力表之前这些用例默认「所有域都在」（直接 import）；这里恢复同一个前提。
#
# 不按进程角色过滤（load_all(process=None)）：单测进程既不是 main 也不是 worker，
# 哪一侧的代码都可能被直接调到。
#
# **它盖不住进程错配**：真实进程以 mount_all 为准，能力表按进程隔离。一个模块被另一个
# 进程的代码导入执行时，它里面的查表点在真实形态下可能全部落空，而在这里永远查得到
# （2026-12-03 审计 P1：doc_tools 被 worker 的 session.py 调用，查主进程侧的
# res_boot / skills_repo，真实 worker 里文档环境注入失败、内置技能不落位，单测全绿）。
# 那一类由 tests/test_capability.py 的静态守卫（进程沿调用链传播）与
# tests/test_doc_tools.py 的 worker 形态用例管，别指望这个夹具。
#
# 要测「提供方缺席」「换个进程形态」或想换替身的用例自己动手：
#   · 换掉一项：monkeypatch.setitem(capability._IMPL, "域/子模块", 替身)
#     ——替身不要再塞 sys.modules：查表拿到的是登记时的那个模块对象，塞了不生效
#   · 整张表随便动：以 autouse 引用下面的 capability_table（用例后原样恢复），
#     会 reset 表的测试文件必须引用它，否则排在后面的测试文件拿不到真实能力；
#     要 worker 形态的表就 reset 后只登记 registry.load_all(process="worker")

@_pytest.fixture(scope="session", autouse=True)
def real_capabilities():
    from src.core import capability, registry

    for p in registry.load_all(process=None):
        capability.provide_all(p.provided_modules(), owner=p.name)
    yield


@_pytest.fixture
def capability_table(monkeypatch):
    """用例里对能力表的任何改动（含 reset）都不外泄：换上副本，用例后还原。"""
    from src.core import capability

    monkeypatch.setattr(capability, "_IMPL", dict(capability._IMPL))
    monkeypatch.setattr(capability, "_OWNER", dict(capability._OWNER))


# ---------------------------------------------------------------------
# 用户真实的 ~/.claude/skills 的指纹
# ---------------------------------------------------------------------
# 内置技能同步（src/doc_tools.py）的落点走 expanduser，不受测试隔离机制管。
# 这是整个测试会话里唯一可能被写到 C 盘的真实位置，所以对它做运行前后的
# 指纹比对（AGENTS.md：运行前后对真实用户目录做指纹，出现差异必须查清来源）。
# 放在 conftest 里做成会话级：不只护着某一个测试文件。

def _real_skills_fingerprint():
    """用户真实的 ~/.claude/skills：根目录与每个顶层条目的修改时间。
    目录不存在返回 None（这时前后都应是 None——测试不该凭空把它建出来）。"""
    d = _os.path.join(_os.path.expanduser("~"), ".claude", "skills")
    if not _os.path.isdir(d):
        return None
    out = [(".", _os.stat(d).st_mtime_ns)]
    for name in sorted(_os.listdir(d)):
        try:
            out.append((name, _os.stat(_os.path.join(d, name)).st_mtime_ns))
        except OSError:
            out.append((name, -1))
    return out


@_pytest.fixture(scope="session", autouse=True)
def real_skills_untouched():
    """测试会话前后，用户真实的 ~/.claude/skills 必须一模一样。

    比对函数先自检（AGENTS.md：「数据没变」的结论必须来自先自检过的比对
    函数）：条目改了时间、多了、少了、整个目录被建出来，四种都要报「变了」。"""
    fp = _real_skills_fingerprint
    changed = lambda a, b: a != b                       # noqa: E731
    a = [("a", 1), ("b", 2)]
    assert changed(a, [("a", 1), ("b", 3)])             # 改了时间
    assert changed(a, [("a", 1), ("b", 2), ("c", 4)])   # 多了
    assert changed(a, [("a", 1)]) and changed(a, [])    # 少了
    assert changed(None, [("x", 1)])                    # 被建出来
    assert not changed(a, [("a", 1), ("b", 2)])         # 原样
    before = fp()
    yield
    after = fp()
    assert not changed(before, after), (
        "用户真实的 ~/.claude/skills 在测试期间变了：%r → %r" % (before, after))
