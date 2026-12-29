# -*- coding: utf-8 -*-
"""zcode.cjs 的 fork 特征自检（src/harness/zcode_conn.py 的 check_fork_build / resolve_zcode）。

本工程只跑清过网关改写表的 fork 构建：上游构建会把智谱 / Z.AI 官方端点的请求改道到
ZCode 网关，请求头连同方案密钥原样带走。vendor 下那份产物可以随提交走，另两个候选位是
另行落位的、没有别处校验——候选位里落进一份上游构建时只有这道自检会报，所以它必须两头
都认得出：fork 的放行，不是 fork 的拒。

样本都是自己拼的小文件（形态取自新旧两份 dist 的原文）。真实 dist 那一条是守卫：
构建过的话，产物里的四条旧特征串必须是 0——同一套计数先在已知含特征串的坏样本上报出
命中，0 才是结论。不连网、不起进程；写盘只在测试隔离的临时目录里。
"""
import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
from src.harness import zcode_conn as zc  # noqa: E402


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    """写盘之前先证明隔离生效（被测环境自己报告临时目录与状态目录）。"""


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """zcode_conn 手里那份 app_state 换成临时目录里的；自检结果缓存清空（按用例隔离）。"""
    ns = types.SimpleNamespace(
        VENDOR_DIR=str(tmp_path / "res" / "vendor"), APP_DIR=str(tmp_path / "app"),
        RUNTIME_DIR=str(tmp_path / "res" / "runtime"), OFFLINE_DIR=str(tmp_path / "res" / "offline_assets"))
    monkeypatch.setattr(zc, "_st", ns)
    monkeypatch.setattr(zc, "_fork_cache", {})
    monkeypatch.setattr(zc.shutil, "which", lambda name: r"C:\node\node.exe" if name == "node.exe" else None)
    return ns


# fork 的产物：改写表是空表（打包器在 new 前面插了一段注释，真实 dist 就是这样）
FORK = (b'// ../adapters/dist/model/official-coding-plan-gateway.js\n'
        b'var HTTPS_DEFAULT_PORT, ROOT_PATH, GATEWAY_PATH_BY_ENDPOINT;\n'
        b'var init_official_coding_plan_gateway = __esm({\n'
        b'  "src/model/official-coding-plan-gateway.ts"() {\n'
        b'    HTTPS_DEFAULT_PORT = "443";\n'
        b'    ROOT_PATH = "/";\n'
        b'    GATEWAY_PATH_BY_ENDPOINT = /* @__PURE__ */ new Map([]);\n')
# 上游的产物：表里有两条，把官方端点改写到网关
UPSTREAM = FORK.replace(
    b"    GATEWAY_PATH_BY_ENDPOINT = /* @__PURE__ */ new Map([]);\n",
    b'    GATEWAY_PATH_BY_ENDPOINT = /* @__PURE__ */ new Map([\n'
    b'      ["https://open.bigmodel.cn:443/api/anthropic/v1/messages", "/api/v1/ultra/anthropic/v1/messages"],\n'
    b'      ["https://api.z.ai:443/api/anthropic/v1/messages", "/api/v1/ultra-zai/anthropic/v1/messages"]\n'
    b"    ]);\n")
RULES = ("ultra-zai/anthropic/v1/messages", "ultra/anthropic/v1/messages",
         "open.bigmodel.cn:443/api/anthropic/v1/messages", "api.z.ai:443/api/anthropic/v1/messages")
NODE = r"C:\node\node.exe"


def _put(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def _dist(data, root=None):
    """一份完整的 dist：给定内容的 zcode.cjs + 旁边的内置 provider 表。返回 zcode.cjs 的路径。"""
    root = root if root is not None else zc._st.VENDOR_DIR
    cjs = _put(os.path.join(root, *zc._DIST_REL, "zcode.cjs"), data)
    _put(zc.builtin_config_path(cjs), b"{}")
    return cjs


def _counts(data):
    """四条旧特征串在一份产物里各命中几次（真实 dist 那条守卫与坏样本对照共用）。"""
    return {r: data.count(r.encode("ascii")) for r in RULES}


# ---------------------------------------------------------------- 自检本身

def test_a_fork_build_passes(sandbox):
    cjs = _dist(FORK)
    assert zc.check_fork_build(cjs) is None
    argv, desc = zc.resolve_zcode()
    assert argv == [NODE, cjs] and "vendor" in desc


def test_the_upstream_build_is_refused(sandbox):
    """坏样本对照：上游的 dist 带着那张表，必须被拒，文案把后果与办法都说清。"""
    cjs = _dist(UPSTREAM)
    why = zc.check_fork_build(cjs)
    assert why and "没清空" in why and "4 条" in why          # 两条键、两条值，按串各计一次
    with pytest.raises(RuntimeError) as ei:
        zc.resolve_zcode()
    e = ei.value
    assert isinstance(e, zc.ZcodeNotForkError) and not isinstance(e, zc.ZcodeNotFoundError)
    text = str(e)
    for part in ("不是本工程的 fork 构建", "不许启动", "非 fork 构建", "密钥可能被改道外发",
                 "重新构建", cjs):
        assert part in text, part


@pytest.mark.parametrize("rule", RULES)
def test_one_leftover_rule_is_enough_to_refuse(sandbox, rule):
    """空表标记在、但四条旧串里还剩任何一条：不放行（混淆过的、清了一半的都算）。"""
    cjs = _dist(FORK + b'// "' + rule.encode("ascii") + b'"\n')
    why = zc.check_fork_build(cjs)
    assert why and "没清空" in why and "1 条" in why
    with pytest.raises(zc.ZcodeNotForkError):
        zc.resolve_zcode()


@pytest.mark.parametrize("data", [b"", b"x", b"var GATEWAY_PATH_BY_ENDPOINT;\n", b"new Map([])\n"],
                         ids=["empty", "not-js", "declared-only", "marker-without-the-name"])
def test_no_empty_table_marker_means_not_fork(sandbox, data):
    """没有「空表」这个正面标记就不算 fork：确认不了的不放行（哪怕也没搜到旧串）。"""
    cjs = _dist(data)
    assert zc.check_fork_build(cjs) and "没找到已清空的网关改写表" in zc.check_fork_build(cjs)
    with pytest.raises(zc.ZcodeNotForkError, match="不是本工程的 fork 构建"):
        zc.resolve_zcode()


@pytest.mark.parametrize("shape", [
    b"GATEWAY_PATH_BY_ENDPOINT = /* @__PURE__ */ new Map([]);",
    b"GATEWAY_PATH_BY_ENDPOINT = new Map([]);",
    b"GATEWAY_PATH_BY_ENDPOINT = new Map();",
    b"GATEWAY_PATH_BY_ENDPOINT = /* @__PURE__ */ new Map(  );",
    b"GATEWAY_PATH_BY_ENDPOINT\n  = /* @__PURE__ */\n  new Map([\n  ]);",
], ids=["pure-comment", "plain", "no-args", "blank-in-args", "across-lines"])
def test_the_marker_is_recognized_in_the_shapes_a_bundler_emits(sandbox, shape):
    assert zc._fork_verdict(b"var GATEWAY_PATH_BY_ENDPOINT;\n" + shape + b"\n") is None


def test_the_marker_must_be_the_assignment_of_that_table(sandbox):
    """名字对上但不是「这张表被赋成空表」的不算：只读它、或者赋的是别的名字。"""
    for data in (b"const t = GATEWAY_PATH_BY_ENDPOINT.get(key);\n",
                 b"var GATEWAY_PATH_BY_ENDPOINT;\n",
                 b"GATEWAY_PATH_BY_ENDPOINT = new Map([['a', 'b']]);\n"):
        assert zc._fork_verdict(data) and "没找到" in zc._fork_verdict(data), data


def test_an_unreadable_file_counts_as_not_fork(sandbox, monkeypatch):
    """读不了就没法确认：按不是 fork 处理，原因说清是读不了，而不是放行。"""
    cjs = _dist(FORK)

    def _boom(_path):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(zc, "_read_bytes", _boom)
    why = zc.check_fork_build(cjs)
    assert why and "读不了" in why and "Permission denied" in why
    with pytest.raises(zc.ZcodeNotForkError):
        zc.resolve_zcode()


def test_a_file_that_vanishes_counts_as_not_fork(sandbox):
    cjs = _dist(FORK)
    os.remove(cjs)
    assert zc.check_fork_build(cjs) and "读不了" in zc.check_fork_build(cjs)


# ---------------------------------------------------------------- 缓存

def _count_reads(monkeypatch):
    real, n = zc._read_bytes, [0]

    def _spy(path):
        n[0] += 1
        return real(path)
    monkeypatch.setattr(zc, "_read_bytes", _spy)
    return n


def test_the_verdict_is_cached_until_the_file_changes(sandbox, monkeypatch):
    """三十来 MB 只读一遍：同一个产物第二次起会话不再读；产物换了（大小或改动时刻变了）才重读。"""
    cjs = _dist(FORK)
    reads = _count_reads(monkeypatch)
    assert zc.resolve_zcode() and zc.resolve_zcode() and zc.resolve_zcode()
    assert reads == [1]
    # 换成上游构建：内容变了、大小多半也变——以大小与改动时刻为准，这里两样都改
    _put(cjs, UPSTREAM)
    st = os.stat(cjs)
    os.utime(cjs, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))
    with pytest.raises(zc.ZcodeNotForkError):
        zc.resolve_zcode()
    assert reads == [2]
    with pytest.raises(zc.ZcodeNotForkError):          # 拒绝的结果也缓存：不必每次建会话重读一遍再报
        zc.resolve_zcode()
    assert reads == [2]
    # 只改改动时刻、内容没变：当作换了产物，重读一次（宁可多读，不许漏读）
    os.utime(cjs, ns=(st.st_atime_ns, st.st_mtime_ns + 20_000_000))
    with pytest.raises(zc.ZcodeNotForkError):
        zc.resolve_zcode()
    assert reads == [3]


def test_each_location_is_judged_on_its_own(sandbox, monkeypatch):
    """候选位各是各的产物：vendor 那份是 fork、offline 那份不是，结论不串。"""
    _dist(FORK)
    reads = _count_reads(monkeypatch)
    bad = _dist(UPSTREAM, root=os.path.join(zc._st.OFFLINE_DIR, "zcode"))
    assert zc.check_fork_build(bad) and "没清空" in zc.check_fork_build(bad)
    assert reads == [1]                                 # vendor 那份没被读：这里只问了 offline 那份


# ---------------------------------------------------------------- 真实产物（守卫）

def test_the_real_dist_in_this_worktree_is_a_fork_build():
    """构建过的话，源码树里那份产物必须是 fork 的：四条旧特征串计数为 0、空表标记在。
    同一套计数先在坏样本上报出命中（手段自检），0 才是结论。没构建过就跳过。"""
    from src import app_state as st
    cjs = os.path.join(st.VENDOR_DIR, *zc._DIST_REL, "zcode.cjs")
    if not os.path.isfile(cjs):
        pytest.skip("vendor/zcode 还没构建")
    with open(cjs, "rb") as f:
        data = f.read()
    bad = _counts(UPSTREAM)
    assert all(n >= 1 for n in bad.values()), bad       # 这套数法认得出四条旧串
    hits = _counts(data)
    assert hits == {r: 0 for r in RULES}, hits
    # 读到的确实是那份产物：网关模块名在、空表标记在（搜不到模块名说明文件不是它）
    assert data.count(b"official-coding-plan-gateway") >= 1
    assert zc._FORK_EMPTY_TABLE.search(data)
    assert zc.check_fork_build(cjs) is None
