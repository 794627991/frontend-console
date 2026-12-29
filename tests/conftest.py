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


def check_temp_root(root):
    """一个允许落盘的根要满足的硬条件：不在 C 盘；不是盘根、也不是工程根本身。
    不满足直接抛——带着这种根跑下去，写在 C 盘上 / 写得工程里到处都是的正是测试。"""
    real = _os.path.normcase(_os.path.realpath(_os.path.abspath(root)))
    drive = _os.path.splitdrive(real)[0]
    assert drive and drive != "c:", (
        "测试落盘根在 C 盘（用户令：不允许在 C 盘跑任何测试）：%s" % root)
    project = _os.path.normcase(_os.path.realpath(_ROOT))
    assert real != project and real.rstrip(_os.sep) != drive, (
        "测试落盘根不该是盘根或工程根本身：%s" % root)
    return real


def allowed_temp_roots():
    """测试可以落盘的根：工程内的 .temp，或显式指定的 FC_TEST_TMP（先过 check_temp_root）。"""
    roots = [_os.path.join(_ROOT, ".temp")]
    t = (_os.environ.get("FC_TEST_TMP") or "").strip()
    if t:
        check_temp_root(t)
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
# 内置技能同步（src/doc/doc_tools.py）的落点走 expanduser，不受测试隔离机制管。
# 这是整个测试会话里最可能被写到 C 盘的真实位置，所以对它做运行前后的定点比对：
# 变了就让测试直接红，不用人事后去归因。放在 conftest 里做成会话级：不只护着某一个
# 测试文件。
#
# 看三层：根目录、每个顶层条目、每个顶层目录的**直接子项**。前两层只看得到「多了 /
# 少了 / 改名」；同步落位改写的是 <技能名>/SKILL.md 与 <技能名>/.fc-builtin 这一层，
# 覆盖已有的文件不改目录的修改时间——只看前两层，一次覆盖式改写是指纹里看不见的
# （2026-12-04 对抗审计）。只再往下走一层：同步的落点就在这一层；再深的话，目录大的
# 机器上每次会话首尾都要多扫成千上万个文件。

_MAX_SKILLS_ENTRIES = 5000       # 指纹条目数的硬上限：真实的目录远到不了，到了说明跟进了链接


def _is_link(p):
    """符号链接或目录联结点（联结点在 Python 3.12+ 有 isjunction；更早的版本只认得出
    符号链接）。"""
    if _os.path.islink(p):
        return True
    isj = getattr(_os.path, "isjunction", None)
    return bool(isj and isj(p))


def _real_skills_fingerprint():
    """用户真实的 ~/.claude/skills：根目录、顶层条目、每个顶层目录的直接子项的修改时间。
    目录不存在返回 None（这时前后都应是 None——测试不该凭空把它建出来）。
    读不了的条目记 -1：条目在而读不了，也是一种要看见的状态。"""
    d = _os.path.join(_os.path.expanduser("~"), ".claude", "skills")
    if not _os.path.isdir(d):
        return None

    def mtime(p):
        try:
            return _os.stat(p).st_mtime_ns
        except OSError:
            return -1

    out = [(".", mtime(d))]
    for name in sorted(_os.listdir(d)):
        p = _os.path.join(d, name)
        out.append((name, mtime(p)))
        # 顶层目录再往下一层；链接与联结点不跟进（它们指向哪里不由这里决定）
        if len(out) < _MAX_SKILLS_ENTRIES and _os.path.isdir(p) and not _is_link(p):
            for sub in sorted(_os.listdir(p)):
                out.append((name + "/" + sub, mtime(_os.path.join(p, sub))))
    return out


@_pytest.fixture(scope="session", autouse=True)
def real_skills_untouched():
    """测试会话前后，用户真实的 ~/.claude/skills 必须一模一样。

    比对函数先自检（AGENTS.md：「数据没变」的结论必须来自先自检过的比对函数）：
    条目改了时间、多了、少了、整个目录被建出来、深层文件被改写，五种都要报「变了」。"""
    fp = _real_skills_fingerprint
    changed = lambda a, b: a != b                       # noqa: E731
    a = [("a", 1), ("b", 2)]
    assert changed(a, [("a", 1), ("b", 3)])             # 改了时间
    assert changed(a, [("a", 1), ("b", 2), ("c", 4)])   # 多了
    assert changed(a, [("a", 1)]) and changed(a, [])    # 少了
    assert changed(None, [("x", 1)])                    # 被建出来
    assert not changed(a, [("a", 1), ("b", 2)])         # 原样
    deep = [(".", 1), ("fc-docx", 5), ("fc-docx/.fc-builtin", 7), ("fc-docx/SKILL.md", 9)]
    assert changed(deep, deep[:-1] + [("fc-docx/SKILL.md", 11)])     # 深层文件被改写
    assert not changed(deep, list(deep))
    # 指纹真的走到了那一层：真实目录里至少有一个顶层目录带着条目（没有的话那一层是空转）
    real = fp()
    assert real is None or any("/" in rel for rel, _m in real), "指纹没有走到第二层——深层改写又看不见了"
    before = fp()
    yield
    after = fp()
    assert not changed(before, after), (
        "用户真实的 ~/.claude/skills 在测试期间变了：%r → %r" % (before, after))


# ---------------------------------------------------------------------
# 测试不许往真实的工具目录补放文件（整个会话期间的前置拦截）
#
# res_boot.applocal_crt 会往工具目录 offline_runtime\<kind>\ 里写 DLL（安装包自带、
# 解包后没放在生效位置的运行库）。安装落位、探测前、给 AI 会话拼环境前三处都会调
# 它，而测试里后两处的落点常常没人隔离——build_env 原先只算路径不写盘，用例就放心
# 地用真的 runtime_root。2026-12-07 实锤：tests/test_doc_tools.py 的 worker 形态用例
# 一路写到了用户真实的 offline_runtime\libreoffice\program 里（10 个运行库，与原件
# 逐字节相同、无害，但这是测试动了真实工具目录）。
#
# 所以整个测试会话期间把它包起来：要写的目录不在允许落盘的根里，当场判失败。判断在
# tests/helpers/sandbox_guard.py，tests/test_sandbox_guard.py 证明它该报时会报。
# ---------------------------------------------------------------------
@_pytest.fixture(scope="session", autouse=True)
def tool_dir_write_guard():
    import importlib.util as _iu
    from src.res import res_boot
    spec = _iu.spec_from_file_location(
        "_sandbox_guard", _os.path.join(_ROOT, "tests", "helpers", "sandbox_guard.py"))
    mod = _iu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    real = res_boot.applocal_crt
    res_boot.applocal_crt = mod.guard(real, allowed_temp_roots, _pytest.fail)
    # 探测缓存（offline_runtime\.fcpk.json）的写入与单键删除一并包起来：落点按 app_dir()
    # 取工具根、不读环境变量，没隔离落点的用例会直接刷新用户真实的探测缓存
    real_write, real_pop = res_boot._write_state, res_boot._pop_state
    res_boot._write_state = mod.guard_state(real_write, allowed_temp_roots, _pytest.fail,
                                            res_boot._state_file)
    res_boot._pop_state = mod.guard_state(real_pop, allowed_temp_roots, _pytest.fail,
                                          res_boot._state_file)
    try:
        yield
    finally:
        res_boot.applocal_crt = real
        res_boot._write_state, res_boot._pop_state = real_write, real_pop


# ---------------------------------------------------------------------
# 角色化测试共用：三个角色的子进程报告，整次 pytest 只起一次
# ---------------------------------------------------------------------
# 设计：docs/设计历史/设计_角色化测试_2026-12-04.md。main / worker / inline 各起一个子进程走真实
# 入口、自报隔离（tests/helpers/role_child.py + role_runner.py）。结构不变式
# （test_role_smoke.py）、URL 归属（test_role_routes.py）……读的是同一份报告，不各自
# 起进程。做成会话级的前提：会话期间真实源码不变（变异自检一律在沙箱副本上做）。

_ROLE_RUNNER = None


def role_runner():
    """按路径加载 tests/helpers/role_runner.py（不依赖 pytest 的 import 模式）。"""
    global _ROLE_RUNNER
    if _ROLE_RUNNER is None:
        import importlib.util as _iu
        spec = _iu.spec_from_file_location(
            "_role_runner", _os.path.join(_ROOT, "tests", "helpers", "role_runner.py"))
        mod = _iu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _ROLE_RUNNER = mod
    return _ROLE_RUNNER


# ---------------------------------------------------------------------
# ZCode 基座的替身：会话启动类测试共用
# ---------------------------------------------------------------------
_FAKE_ZCODE = None


def fake_zcode_module():
    """按路径加载 tests/helpers/fake_zcode.py（不依赖 pytest 的 import 模式）。"""
    global _FAKE_ZCODE
    if _FAKE_ZCODE is None:
        import importlib.util as _iu
        spec = _iu.spec_from_file_location(
            "_fake_zcode", _os.path.join(_ROOT, "tests", "helpers", "fake_zcode.py"))
        mod = _iu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _FAKE_ZCODE = mod
    return _FAKE_ZCODE


@_pytest.fixture
def fake_zcode():
    """tests/helpers/fake_zcode.py：FakeZcode（协议客户端替身）、install（换掉会话启动要用的
    三样）、refused（「基座回错误帧」的剧本）。"""
    return fake_zcode_module()


@_pytest.fixture(scope="session")
def role_workdir():
    """角色子进程的落盘根（沙箱内、与 tmp_<进程号> 平级，见 role_runner.make_workdir）。"""
    rr = role_runner()
    d = rr.make_workdir()
    yield d
    rr.remove_workdir(d)


@_pytest.fixture(scope="session")
def role_results(role_workdir):
    """{角色: 子进程报上来的事实}；任何一个角色的自报不通过，依赖它的用例直接失败。

    子进程顺带走一遍行为阶段（第 3 层：查表 + 触发，清单由 role_behavior.py 算出）——
    结构、URL 归属、行为链三层读同一批子进程的报告，不各自起进程。"""
    rr = role_runner()
    return rr.run_all(role_workdir, behavior=rr.behavior_plan())


@_pytest.fixture
def own_sleep(monkeypatch):
    """把 time.sleep 换成「只认本线程」的假实现；返回安装函数 own_sleep(fake)。

    装它的线程调 time.sleep(秒) 走 fake(秒)、不真睡；别的线程照常真睡。
    time.sleep 是进程级的：直接换成一个不真睡的实现，别的线程也会拿到——它立刻
    空转，记账里还会混进它的调用。全量里 src/core/watchdog.py 的请求看门狗（2 秒
    一醒）就这样把 test_config_write_wait.py 的等待记账灌进过 41 万个 2。
    回归用例：test_config_write_wait.py::test_own_sleep_leaves_other_threads_alone。"""
    import threading as _threading
    import time as _time

    def install(fake):
        real, tid = _time.sleep, _threading.get_ident()

        def sleep(seconds):
            if _threading.get_ident() != tid:
                return real(seconds)
            return fake(seconds)

        monkeypatch.setattr(_time, "sleep", sleep)
        return sleep
    return install
