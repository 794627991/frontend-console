# -*- coding: utf-8 -*-
"""工程内资源目录常量的唯一真源（阶段 1：路径收拢，2026-12-02）。

背景：搬家前把「谁去哪找资源」先钉成 `app_state` 的常量，否则搬一个文件漏改
一处拼接就是**静默失效**（AGENTS.md 记着 nav_index 的 RG_EXE 就这么栽过）。

本文件三段：
  1. 源码形态下各常量指向真实的目录；
  2. 打包形态（模拟 frozen + _MEIPASS）下依然指向 `_internal`（= RES_DIR），
     而不是 exe 所在目录（那是用户数据，a594）；
  3. 源码里不许再出现「从 `__file__` 上溯两层拼 vendor/skills/docenv/web/ico」
     的写法——新增的必须走常量。

反向自检：伪造一个「用 APP_DIR 拼资源」的错误口径，确认第 2 段确实能分辨。
"""
import ast
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import src.app_state as st  # noqa: E402

NAMES = ["WEB_DIR", "ICO_DIR", "VENDOR_DIR", "SKILLS_DIR", "DOCENV_DIR", "OFFLINE_DIR",
         "RUNTIME_DIR"]


def test_constants_point_at_real_dirs_in_source_form():
    """源码形态：每个常量的**路径**都必须是 BASE_DIR 下该名字的那一层。

    不断言 isdir（2026-12-02 对抗审计 P1-4）：`docenv/` 不入库
    （.gitignore:76 `/docenv/`），靠 tools/build_docenv.py 或打包自动生成。
    干净检出的机器上它本来就不存在——若断言 isdir，测试会红在环境上而不是
    代码上。web/ico/vendor/skills 入库、offline_assets 入库，可断言存在。
    """
    in_repo = {"WEB_DIR", "ICO_DIR", "VENDOR_DIR", "SKILLS_DIR"}
    for n in NAMES:
        assert hasattr(st, n), "app_state 缺常量 %s（阶段 1 路径收拢的约定）" % n
        p = getattr(st, n)
        assert os.path.normcase(os.path.dirname(p)) == os.path.normcase(st.BASE_DIR), (
            "%s 不在 BASE_DIR 下：%s" % (n, p))
        base = os.path.basename(p)
        assert p == os.path.join(st.BASE_DIR, base), "%s 路径形状不对：%s" % (n, p)
        if n in in_repo:
            assert os.path.isdir(p), "%s = %s 不是目录（该目录入库，应当存在）" % (n, p)
    # 反向自检：拿一个已知不存在的名字，确认 hasattr 逻辑不是恒真
    assert not hasattr(st, "NO_SUCH_DIR_CONSTANT_XYZ")


def test_constants_follow_meipass_in_frozen_form():
    """打包形态：`_MEIPASS` 是 `_internal`，资源在那里；exe 旁的 APP_DIR 不是。

    **真的模拟 frozen**（2026-12-02 对抗审计 P1-1 修）：第一版只建了假目录却没设
    `sys.frozen` / `sys._MEIPASS`，子进程跑的还是源码形态，断言恒真。现在在子
    进程里先设 `sys.frozen=True`、`sys._MEIPASS=<fake>`、`sys.executable=<fake_exe>
    \\app.exe` 再导入 app_state。反向自检：假容器与源码根必须是不同的路径，
    否则「常量都在 fake 下」这条根本没区分能力。
    """
    import shutil
    fake = os.path.join(ROOT, ".temp", "_fake_meipass")
    exe_dir = os.path.join(ROOT, ".temp", "_fake_exe_dir")
    for sub in ("web", "ico", "vendor", "skills", "docenv", "offline_assets", "runtime"):
        os.makedirs(os.path.join(fake, sub), exist_ok=True)
    os.makedirs(exe_dir, exist_ok=True)
    assert os.path.normcase(fake) != os.path.normcase(ROOT), "假容器不能是源码根"
    try:
        env = dict(os.environ)
        env["FC_TEST_CHILD"] = "1"
        env["FC_STATE_DIR"] = os.path.join(ROOT, ".temp", "fc_test_state_paths")
        code = (
            "import json, os, sys\n"
            "sys.frozen = True\n"
            "sys._MEIPASS = %r\n"
            "sys.executable = %r\n"
            "sys.path.insert(0, %r)\n"
            "import src.app_state as st\n"
            "print(json.dumps({'dirs': {n: getattr(st, n) for n in %r},"
            "'RES_DIR': st.RES_DIR, 'APP_DIR': st.APP_DIR}))\n"
        ) % (fake, os.path.join(exe_dir, "app.exe"), ROOT, NAMES)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, encoding="utf-8", env=env, timeout=120)
        assert out.returncode == 0, out.stderr
        got = json.loads(out.stdout.strip().splitlines()[-1])
    finally:
        shutil.rmtree(fake, ignore_errors=True)
        shutil.rmtree(exe_dir, ignore_errors=True)

    # 前提成立：frozen 形态下 RES_DIR（_MEIPASS）与 APP_DIR（exe 旁）确实不同
    assert os.path.normcase(got["RES_DIR"]) == os.path.normcase(fake), got
    assert os.path.normcase(got["APP_DIR"]) == os.path.normcase(exe_dir), got
    assert os.path.normcase(got["RES_DIR"]) != os.path.normcase(got["APP_DIR"]), (
        "模拟没有生效：RES_DIR 与 APP_DIR 相同，冻结态守卫会恒真：%r" % got)
    # 六常量全部落在 _MEIPASS（_internal）下，且**不在** exe 旁
    for n in NAMES:
        p = os.path.normcase(os.path.abspath(got["dirs"][n]))
        assert p.startswith(os.path.normcase(fake) + os.sep), (
            "%s = %s 不在 _MEIPASS 下（打包后资源会找不到）：%r" % (n, p, got))
        assert not p.startswith(os.path.normcase(exe_dir) + os.sep), (
            "%s 落到了 exe 旁（用户数据目录，a594）：%s" % (n, p))

    # 口径断言：六常量必须由 RES_DIR 派生，而不是 APP_DIR（逐常量覆盖，
    # 2026-12-02 对抗审计 P1-2 修：原来切片到 OFFLINE_DIR 之前，漏了它）
    src = open(os.path.join(ROOT, "src", "app_state.py"), encoding="utf-8-sig").read()
    for n in NAMES:
        m = re.search(r"^%s\s*=\s*(.+)$" % n, src, re.M)
        assert m, "app_state.py 里找不到 %s 的定义" % n
        line = m.group(1)
        assert "RES_DIR" in line, "%s 必须由 RES_DIR 派生：%s" % (n, line)
        assert "APP_DIR" not in line, (
            "%s 不得由 APP_DIR 派生——那是 exe 所在目录（a594）：%s" % (n, line))


_TARGET_DIRS = ("vendor", "skills", "docenv", "web", "ico", "offline_assets", "runtime")
# 豁免文件：构建期 / 启动期脚本。它们本来就在源码树上跑，不随打包形态变化；
# 也有的是**故意**要拿源码根（例如 build.py 从项目根往下推 dist/）。
_EXEMPT = {
    "src/app_state.py",       # 常量的家
    "src/build.py",           # 构建脚本
    "src/main.py",            # 启动期解密 / 自检，按源码布局走
    "src/res/deps_bootstrap.py",  # 引导期，早于 app_state
    "src/harness/mcp_server.py",      # 独立 stdio 子进程，按源码树定位
    "src/harness/snip.py",            # 独立子进程入口
    "src/worker_app.py",      # worker 子进程入口
    "src/sys/update_server.py",   # 独立发布门户进程，按源码树定位（两处都是 fallback 候选）
}


def _ast_uses_file_anchor(node):
    """这个表达式节点是否用了 `__file__` 上溯两层的锚点。

    认四种等价写法（2026-12-02 对抗审计 P1-3）：
      dirname(dirname(abspath(__file__)))
      dirname(dirname(__file__))
      Path(__file__).resolve().parent.parent
      Path(__file__).parent.parent
    """
    src = ast.unparse(node)
    flat = src.replace(" ", "")
    # 注意 ast.unparse 的形态是 `os.path.dirname(os.path.dirname(...))`，
    # 两个 dirname 之间夹着 `os.path.`——正则必须允许这段前缀，否则
    # `dirname\(dirname\(` 永远匹配不上（变异测试实测抓到的盲区）。
    if re.search(r"dirname\((?:os\.path\.)?dirname\(", flat):
        return True
    if re.search(r"Path\(__file__\)(\.resolve\(\))?\.parent\.parent", flat):
        return True
    return False


def _scan_manual_dir_joining(root=None):
    """返回违规列表。root 可注入（变异测试用），默认扫真实项目根。"""
    import ast as _ast
    root = root or ROOT
    bad = []
    for r, ds, fs in os.walk(os.path.join(root, "src")):
        ds[:] = [d for d in ds if d != "__pycache__"]
        for f in sorted(fs):
            if not f.endswith(".py"):
                continue
            p = os.path.join(r, f)
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            if rel in _EXEMPT:
                continue
            try:
                tree = _ast.parse(open(p, encoding="utf-8-sig").read(), p)
            except (OSError, SyntaxError) as e:
                bad.append("%s  解析失败：%s" % (rel, e))
                continue
            for node in _ast.walk(tree):
                if not isinstance(node, (_ast.Call, _ast.Subscript, _ast.BinOp)):
                    continue
                try:
                    text = _ast.unparse(node)
                except Exception:
                    continue
                if "__file__" not in text:
                    continue
                if not _ast_uses_file_anchor(node):
                    continue
                lits = {n.value for n in _ast.walk(node)
                        if isinstance(n, _ast.Constant) and isinstance(n.value, str)}
                hit = sorted(set(_TARGET_DIRS) & lits)
                if hit:
                    bad.append("%s:%d  拼 %s——%s" % (
                        rel, getattr(node, "lineno", 0), hit,
                        " ".join(text.split())[:90]))
    return bad


def test_no_new_manual_resource_dir_joining():
    """源码里不许再从 `__file__` 上溯两三层拼 vendor/skills/docenv/web/ico。

    用 AST 而不是逐行正则（2026-12-02 对抗审计 P1-3：逐行匹配漏掉了少 abspath、
    Path.parent.parent、跨行拼接三种形态，而 nav_codegraph.py / update_server.py
    正是跨行拼接）。

    判据：一个 Call/Subscript 表达式的源码里同时出现 ①「__file__ 上溯两层」的
    锚点，② 目标目录名的字符串字面量。两者在同一个表达式内即判违规。
    """
    bad = _scan_manual_dir_joining()
    assert not bad, (
        "这些地方从 __file__ 上溯拼资源目录——改用 app_state 的常量"
        "（WEB_DIR/ICO_DIR/VENDOR_DIR/SKILLS_DIR/DOCENV_DIR/OFFLINE_DIR），"
        "或在 _EXEMPT 里登记豁免：\n" + "\n".join(bad))


def test_mutation_each_join_form_is_caught():
    """变异测试（2026-12-02 用户令：阶段 0 不许是样子工程）。

    对每一种「等价写法」各造一个假文件，扫描必须都能报出来。这条直接证明
    守卫不是只认一种字面量——第一版逐行正则就是在这里栽的（漏掉 3 种形态）。
    """
    cases = {
        "dirname_dirname_abspath": (
            "import os\n"
            "X = os.path.join(os.path.dirname(os.path.dirname("
            "os.path.abspath(__file__))), 'vendor')\n"),
        "dirname_dirname_no_abspath": (
            "import os\n"
            "X = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'skills')\n"),
        "path_parent_parent": (
            "from pathlib import Path\n"
            "X = Path(__file__).resolve().parent.parent / 'ico'\n"),
        "path_parent_parent_no_resolve": (
            "from pathlib import Path\n"
            "X = Path(__file__).parent.parent / 'web'\n"),
        "multiline_join": (
            "import os\n"
            "X = os.path.join(os.path.dirname(os.path.dirname(\n"
            "    os.path.abspath(__file__))), 'offline_assets')\n"),
    }
    with tempfile.TemporaryDirectory(dir=os.path.join(ROOT, ".temp")) as d:
        src = os.path.join(d, "src")
        os.makedirs(src)
        for name, body in cases.items():
            with open(os.path.join(src, name + ".py"), "w", encoding="utf-8") as f:
                f.write(body)
        bad = _scan_manual_dir_joining(d)
        caught = {ln.split(":")[0] for ln in bad}
        for name in cases:
            assert "src/%s.py" % name in caught, (
                "写法 %s 没被扫描抓到（守卫有盲区）：bad=%r" % (name, bad))
    # 反向自检：干净内容不许误报
    with tempfile.TemporaryDirectory(dir=os.path.join(ROOT, ".temp")) as d:
        src = os.path.join(d, "src")
        os.makedirs(src)
        with open(os.path.join(src, "ok.py"), "w", encoding="utf-8") as f:
            f.write("from src.app_state import VENDOR_DIR\n"
                    "X = os.path.join(VENDOR_DIR, 'rg')\n")
        assert _scan_manual_dir_joining(d) == [], "干净写法被误报"


# 单元模块里「用 SimpleNamespace 冒充 app_state」时，读到的 `_st.X` 必须全在
# mock 里。漏一个 = 该测试文件整体 AttributeError（2026-12-02 实测：doc_tools /
# doc_probes 各 58/90 条，全量回归从 1784 掉到 1701+90 errors）。
_UNIT_ATTR = {
    "src/doc/doc_tools.py": ["BASE_DIR", "HOME_DIR", "SKILLS_DIR", "DOCENV_DIR"],
}


def test_app_state_mocks_cover_every_attribute_used():
    """凡是把 `_st` 换成 SimpleNamespace 的测试，必须提供被测模块读的全部属性。"""
    import re

    def _ns_args(text, start):
        """从 `types.SimpleNamespace(` 的 `(` 之后做括号配平，返回内部文本。"""
        depth = 1
        i = start
        while i < len(text) and depth:
            if text[i] == "(":
                depth += 1
            elif text[i] == ")":
                depth -= 1
            i += 1
        return text[start:i - 1]

    problems = []
    for rel, need in _UNIT_ATTR.items():
        text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        used = set(re.findall(r"_st\.([A-Za-z_][\w]*)", text))
        missing = sorted(used - set(need))
        if missing:
            problems.append("%s 读了 _st.%s，但 _UNIT_ATTR 没登记"
                            % (rel, missing))
    # 测试侧：按**文件**聚合所有 `monkeypatch.setattr(<mod>, "_st",
    # types.SimpleNamespace(...))` 提供的字段并集，必须覆盖被测模块读的全部
    # 属性。不逐个 mock 检查——有些用例只走局部路径，故意只给一两个字段
    # （如 test_doc_tools.py:858 只测 FC_TEST_ISOLATED）。
    for fn in os.listdir(os.path.join(ROOT, "tests")):
        if not fn.endswith(".py"):
            continue
        p = os.path.join(ROOT, "tests", fn)
        src = open(p, encoding="utf-8", errors="replace").read()
        provided = set()
        hit_mods = set()
        for m in re.finditer(
                r'monkeypatch\.setattr\(\s*(\w+)\s*,\s*"_st"\s*,\s*'
                r'types\.SimpleNamespace\(', src):
            mod_var = m.group(1)
            args = _ns_args(src, m.end())
            if "**" in args:
                provided |= {"**"}
            provided |= set(re.findall(r"([A-Za-z_]\w*)\s*=", args))
            # 该文件里 `dt` 指向哪个模块：`from pkgs import name as var` 优先
            # （否则 `import name as var` 会把 `from src import doc_tools as dt`
            # 误解析成顶层 `doc_tools`）
            mod_path = None
            mf = re.search(r"from\s+([\w.]+)\s+import\s+([\w.]+)\s+as\s+%s\b"
                           % re.escape(mod_var), src)
            if mf:
                mod_path = (mf.group(1).replace(".", "/") + "/"
                            + mf.group(2) + ".py")
            else:
                mm = (re.search(r"^\s*%s\s*=\s*import\s+([\w.]+)" % re.escape(mod_var),
                                src, re.M)
                      or re.search(r"^\s*import\s+([\w.]+)\s+as\s+%s\b"
                                   % re.escape(mod_var), src, re.M))
                if mm:
                    mod_path = mm.group(1).replace(".", "/") + ".py"
            if mod_path and mod_path in _UNIT_ATTR:
                hit_mods.add(mod_path)
        for mod_path in hit_mods:
            need = set(_UNIT_ATTR[mod_path])
            gap = sorted(need - provided)
            if gap:
                problems.append("tests/%s 的 _st mock 并集缺 %s（%s 会读到）"
                                % (fn, gap, mod_path))
    assert not problems, "app_state 的 mock 不完整：\n" + "\n".join(problems)
