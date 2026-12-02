# -*- coding: utf-8 -*-
"""守卫：app_state 的「项目根」公式与测试身份识别必须保持成立。

为什么需要（2026-12-02 全盘模块化前置，铁律级）：
`src/app_state.py` 用 `dirname(dirname(abspath(__file__)))` 推项目根，并用同一个
公式推 `<根>/tests` 来判定「自己是不是被当成测试跑的」。`src/` 一旦下沉一层
（例如把 app_state 挪到 `src/core/`），这个公式会：

  · `BASE_DIR` 变成 `src/` 而不是项目根 → DATA_DIR / RES_DIR / skills / docenv /
    vendor / logs / `.temp` 全部错位；
  · 直跑 `python tests/xxx.py` 不再被认出是测试 → **静默读写真实 %APPDATA% 与
    真实用户数据目录**。

这两件事**都不报错**。所以必须有一条测试把公式本身钉死，并证明它在当前布局下
确实指向项目根。

本文件三段：
  1. 运行时断言：BASE_DIR == 项目根，app_state 在 `src/` 根上；
  2. 源码断言：三处公式都是「两层 dirname」，随便谁改成一层/三层都要显式面对；
  3. 子进程实测：让一个子进程**自己报告**它看到的根、状态目录、临时目录——
     证明测试身份识别与落盘隔离在当前布局下真的成立（AGENTS.md 铁律：
     隔离是否生效，要由被测进程自己报告它看到的路径来证明）。
"""
import ast
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import src.app_state as st  # noqa: E402


def test_app_state_lives_at_src_root():
    """app_state.py 必须在 `src/` 直接下面——它自己靠这个位置推项目根。"""
    expect = os.path.join(ROOT, "src", "app_state.py")
    assert os.path.abspath(st.__file__) == expect, (
        "app_state.py 的位置变了：%s（应为 %s）。\n"
        "它用 dirname(dirname(__file__)) 推项目根；挪位置必须同步改公式，并想清楚"
        "测试身份识别（src/ 下沉后直跑测试会读写真实用户数据）" % (st.__file__, expect))


def test_base_dir_is_project_root():
    """BASE_DIR 必须等于项目根，且根下的关键目录都在。"""
    assert os.path.normcase(os.path.abspath(st.BASE_DIR)) == os.path.normcase(ROOT), (
        "app_state.BASE_DIR = %s，但项目根是 %s。数据目录、.temp、web、skills、"
        "docenv、vendor 全部跟着 BASE_DIR 走——它错位就是全局错位"
        % (st.BASE_DIR, ROOT))
    for d in ("src", "web", "tests"):
        assert os.path.isdir(os.path.join(st.BASE_DIR, d)), (
            "BASE_DIR 下没有 %s/：%s" % (d, st.BASE_DIR))


def test_path_formulas_are_two_level_dirname():
    """源码级：三处「项目根」公式都必须恰好上溯两层。

    2026-12-02 用户令后重写：原来只数「`os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))` 出现 ≥3 次」——把其中一处改成等价的
    `Path(__file__).parent.parent` 会误报；把一处偷偷改成三层 `parent.parent.parent`
    却仍是 3 次、照绿。那不是闸门是装饰。

    现在遍历 AST：找出所有「由 `__file__` 推出目录」的表达式，按实际层数分类：
      · 两层 → 合法（BASE_DIR / 测试身份 / .temp 根 三处）；
      · 一层或三层 → 违规（一层把 src 当根，三层指到项目根的父目录）。
    同时验证「三层确实算错、两层确实算对」——判据本身反向自检。
    """
    path = os.path.join(ROOT, "src", "app_state.py")
    tree = ast.parse(open(path, encoding="utf-8-sig").read(), path)

    def depth_of(node):
        """这个表达式从 __file__ 往上走了几层目录；认不出返回 None。"""
        # 形态 A：os.path.dirname(...) 链
        n, d = node, 0
        while (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == "dirname" and len(n.args) == 1):
            d += 1
            n = n.args[0]
        while (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr in ("abspath", "realpath") and len(n.args) == 1):
            n = n.args[0]
        if isinstance(n, ast.Name) and n.id == "__file__":
            return d
        # 形态 B：Path(__file__)...parent 链
        text = ast.unparse(node).replace(" ", "")
        if "Path(__file__)" in text:
            return text.count(".parent")
        return None

    # 只统计「最外层」的 __file__ 表达式，避免同一个表达式被内层节点重复计数
    parents = {}
    for n in ast.walk(tree):
        for c in ast.iter_child_nodes(n):
            parents[id(c)] = n

    def is_outermost(node):
        p = parents.get(id(node))
        # 只有父节点是「同类上溯调用」时才算内层：
        #   os.path.dirname(<本节点>) / os.path.abspath(<本节点>) /
        #   Path(...).resolve() / Path(...).parent
        # 外层是 os.path.join(tuple) 这类**不属于上溯链**的，本节点仍是最外层。
        if isinstance(p, ast.Call) and isinstance(p.func, ast.Attribute) \
                and p.func.attr in ("dirname", "abspath", "realpath", "resolve"):
            return False
        if isinstance(p, ast.Attribute) and p.attr == "parent":
            return False
        return True

    depths = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Call, ast.Attribute, ast.BinOp)):
            continue
        try:
            text = ast.unparse(node)
        except Exception:
            continue
        if "__file__" not in text:
            continue
        if not is_outermost(node):
            continue
        d = depth_of(node)
        if d:
            depths.append((getattr(node, "lineno", 0), d))

    assert depths, "app_state.py 里一个「从 __file__ 推目录」的表达式都没找到"
    bad = [(ln, d) for ln, d in depths if d != 2]
    assert not bad, (
        "这些位置从 __file__ 上溯的层数不是 2（app_state.py 的「项目根」公式必须是"
        "两层——src/ 下沉或 BASE_DIR 错位会静默写真实用户数据）："
        + ", ".join("第%d行=%d层" % (ln, d) for ln, d in bad))

    # 反向自检：找得到的深度里必须同时出现「恰好 2 层」的多个位置（三处），
    # 且判据对已知的三层表达式确实报 3（证明它真在数层数，不是恒返回 2）
    assert sum(1 for _ln, d in depths if d == 2) >= 3, (
        "只找到 %d 处两层公式（BASE_DIR / 测试身份 / .temp 根 应为 3 处）"
        % sum(1 for _ln, d in depths if d == 2))
    fake = ast.parse("x = os.path.dirname(os.path.dirname(os.path.dirname("
                     "os.path.abspath(__file__))))").body[0].value
    assert depth_of(fake) == 3, "判据失效：三层表达式应返回 3"


_PROBE = r'''
import json, os, sys, tempfile
sys.path.insert(0, %(root)r)
# 模拟「直跑 tests/xxx.py」：把 argv[0] 改成 tests 下的路径，同时清掉全部
# 「测试身份」线索，让 app_state 只能靠 argv 判据来认。
# **PYTEST_CURRENT_TEST 必须一起 pop**（2026-12-02 对抗审计 P1-1）：pytest
# 运行期子进程会继承它，而 app_state 拿它兜底认测试——不 pop 的话，在 pytest
# 下即使 argv 判据被改坏，这条测试也是绿的（结论变成假象）。
for _k in ("FC_TEST_CHILD", "FC_STATE_DIR", "PYTEST_CURRENT_TEST"):
    os.environ.pop(_k, None)
sys.argv[0] = os.path.join(%(root)r, "tests", "probe_virtual_test.py")
import src.app_state as st
print(json.dumps({
    "BASE_DIR": st.BASE_DIR,
    "ISOLATED": bool(st.FC_TEST_ISOLATED),
    "STATE": os.environ.get("FC_STATE_DIR") or "",
    "TMP": tempfile.gettempdir(),
    "SRC_DIR": os.path.dirname(os.path.abspath(st.__file__)),
    "PYTEST_CURRENT_TEST": os.environ.get("PYTEST_CURRENT_TEST"),
}, ensure_ascii=False))
'''


def test_direct_run_is_recognized_as_test_and_stays_in_project():
    """子进程自己报告：直跑形态被认成测试，且落盘全在工程 .temp 内。

    这是「隔离真的生效」的证明，不是靠推断。
    """
    fd, path = tempfile.mkstemp(prefix="pathprobe_", suffix=".py")
    os.close(fd)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(_PROBE % {"root": ROOT})
        env = dict(os.environ)
        env.pop("FC_TEST_CHILD", None)
        env.pop("FC_STATE_DIR", None)
        out = subprocess.run([sys.executable, path], capture_output=True,
                             text=True, encoding="utf-8", timeout=120, env=env)
        assert out.returncode == 0, "探针失败：\n%s\n%s" % (out.stdout, out.stderr)
        got = json.loads(out.stdout.strip().splitlines()[-1])
    finally:
        try:
            os.remove(path)
        except OSError:
            pass

    # 根与位置
    assert os.path.normcase(os.path.abspath(got["BASE_DIR"])) == os.path.normcase(ROOT), got
    assert os.path.normcase(got["SRC_DIR"]) == os.path.normcase(os.path.join(ROOT, "src")), got
    # 身份：直跑必须认得出是测试
    assert got["ISOLATED"], "直跑形态没被认成测试——会读写真实用户数据：%r" % got
    # 前提自检（P1-1）：探针子进程里 PYTEST_CURRENT_TEST 必须已被清掉，
    # 否则上面的 ISOLATED 可能靠它兜底，argv 判据根本没被验到
    assert got["PYTEST_CURRENT_TEST"] is None, (
        "探针没有清掉 PYTEST_CURRENT_TEST，argv 判据会被它兜底、测不出来：%r" % got)
    # 落盘：状态目录与临时目录都必须在工程 .temp 之内，绝不在 C 盘系统临时目录
    temp_root = os.path.normcase(os.path.abspath(os.path.join(ROOT, ".temp")))
    for key in ("STATE", "TMP"):
        v = os.path.normcase(os.path.abspath(got[key] or ""))
        assert v == temp_root or v.startswith(temp_root + os.sep), (
            "推导出的 %s = %r 不在工程 .temp 内：%r" % (key, got[key], got))
