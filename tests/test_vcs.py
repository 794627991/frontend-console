# -*- coding: utf-8 -*-
"""vcs.py 单元测试（v3.5.117，designer P1 测试段）：
①git porcelain -z 解析（普通/Rename/untracked/分支行）②svn status/info/log
XML 解析 ③_dec 三跳 ④门卫与临时件清理。全程 monkeypatch 临时目录，
绝不触碰真实 ~/.serialconsole_pro。直接 `py tests/test_vcs.py` 运行。
"""
import io
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import src.app_state as _st

import time as _time
from src.vcs import api as vcs
from src.editor import file_tree as _ft

_PASS, _FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        _PASS.append(name)
        print("  PASS  %s" % name)
    else:
        _FAIL.append(name)
        print("  FAIL  %s  %s" % (name, detail))


def main():
    # 沙箱只在这一段生效（第 6 段真落盘）：放在 import 之外——模块被 pytest 全量收集时
    # 顶层改 app_state 不还原，会污染同进程里后面的测试（截图目录、子进程隔离闸门看到两套路径）
    _TMP = os.path.join(os.environ.get("FC_TEST_TMP") or os.path.join(ROOT, ".temp"), "vcs_test_home")
    os.makedirs(_TMP, exist_ok=True)
    _saved = (_st.HOME_DIR, _st.DATA_DIR, _st._HOME_CFG)
    _st.HOME_DIR = _TMP
    _st.DATA_DIR = os.path.join(_TMP, "data")
    _st._HOME_CFG = {"data_dir": _st.DATA_DIR}
    try:
        return _main_body()
    finally:
        _st.HOME_DIR, _st.DATA_DIR, _st._HOME_CFG = _saved


def _main_body():
    print("== 1. _dec 三跳 ==")
    check("utf-8 严格命中", vcs._dec("中文abc".encode("utf-8")) == "中文abc")
    check("GBK 兜底", vcs._dec("中文".encode("gbk")) == "中文")
    check("脏字节 replace 不炸", "\ufffd" in vcs._dec(b"\xff\xfe\xfa"))

    print("== 2. git porcelain -z 解析 ==")
    z = (b"## main...origin/main [ahead 1, behind 2]\x00"
         b" M src/a.py\x00"
         b"?? new.txt\x00"
         b"R  new_name.py\x00old_name.py\x00"
         b"D  gone.c\x00")
    import subprocess as _sp
    orig_run = vcs._run
    vcs._run = lambda argv, cwd, to: (
        (0, "a1b2c3d", "") if argv[1] == "rev-parse" else (0, z.decode("utf-8"), ""))
    try:
        res, e = vcs._git_status("D:\\fake")
        check("porcelain 无异常", e is None, str(e))
        check("分支/ahead/behind", res["branch"] == "main"
              and res["ahead"] == 1 and res["behind"] == 2, str(res)[:120])
        sts = {f["rel"]: f["st"] for f in res["files"]}
        check("M/?/D 三态", sts.get("src/a.py") == "M"
              and sts.get("new.txt") == "?" and sts.get("gone.c") == "D", str(sts))
        rn = [f for f in res["files"] if f["st"] == "R"]
        check("rename 记录 old_rel", len(rn) == 1
              and rn[0]["old_rel"] == "old_name.py"
              and rn[0]["rel"] == "new_name.py", str(rn))
    finally:
        vcs._run = orig_run

    print("== 3. svn XML 解析 ==")
    sx = (b'<?xml version="1.0" encoding="UTF-8"?>\n<status>\n<target path=".">\n'
          b'<entry path="src main.c"><wc-status item="modified" revision="10">'
          b'</wc-status></entry>\n'
          b'<entry path="build.log"><wc-status item="unversioned"></wc-status>'
          b'</entry>\n'
          b'<entry path="old.c"><wc-status item="deleted"></wc-status></entry>\n'
          b'</target>\n</status>')
    vcs._run = lambda argv, cwd, to: (0, sx.decode("utf-8"), "")
    ix = (b'<?xml version="1.0" encoding="UTF-8"?>\n<info>\n'
          b'<entry path="."><url>https://svn/svn/proj/branches/dev</url>'
          b'<commit revision="188"><author>zhang</author></commit></entry>\n</info>')
    orig_run2 = vcs._run
    # v3.5.268（复核）：mock 按命令名分派——旧「第1/第2响应」计数与
    # _svn_status 调用序耦合，v3.5.264 拆分后失配（两红）
    def _svn_run(argv, cwd, to):
        is_info = any(a == "info" for a in argv)
        return (0, (ix if is_info else sx).decode("utf-8"), "")
    vcs._run = _svn_run
    try:
        res, e = vcs._svn_status("D:\\fake")
        check("svn status 无异常", e is None, str(e))
        sts = {f["rel"]: f["st"] for f in res["files"]}
        check("svn M/?/D 映射", sts.get("src main.c") == "M"
              and sts.get("build.log") == "?" and sts.get("old.c") == "D", str(sts))
        check("svn rev/branch 取自 info --xml", res["rev"] == "188"
              and res["branch"] == "dev", "%s/%s" % (res["rev"], res["branch"]))
    finally:
        vcs._run = orig_run2

    print("== 4. svn log XML ==")
    lx = (b'<?xml version="1.0"?>\n<log>\n'
          b'<logentry revision="188"><author>zhang</author>'
          b'<date>2026-10-12T08:00:00.000000Z</date><msg>fix bug</msg></logentry>\n'
          b'<logentry revision="187"><author>li</author>'
          b'<date>2026-10-11T08:00:00.000000Z</date><msg>init</msg></logentry>\n'
          b'</log>')
    vcs._run = lambda argv, cwd, to: (0, lx.decode("utf-8"), "")
    _real_wcr = vcs._wc_root
    vcs._wc_root = lambda p: ("svn", "D:\\fake_svn", None)   # 门卫放行（路由解析专用）
    try:
        from src.server import app
        c = app.test_client()
        r = c.post("/api/vcs/log", json={"root": "D:\\fake_svn"})
        j = r.get_json()
        check("svn log 路由解析", j.get("ok") and len(j.get("commits") or []) == 2
              and j["commits"][0]["rev"] == "188"
              and j["commits"][0]["msg"] == "fix bug", str(j)[:150])
    finally:
        vcs._run = orig_run2
        vcs._wc_root = _real_wcr                           # 还原真门卫

    print("== 5. 门卫与 status 路由 ==")
    vcs._run = orig_run2
    from src.server import app as _app
    c = _app.test_client()
    r = c.post("/api/vcs/status", json={"root": "D:\\not_registered_at_all"})
    j = r.get_json()
    check("未登记根 → 400 + 中文 err", r.status_code == 400
          and not j.get("ok") and "文件树" in (j.get("err") or ""), str(j))

    print("== 5.5 _git_add_missing 真实 porcelain 字节（v3.5.118 轻审 P1 回归锚）==")
    z2 = (b" M tracked.py\x00"
          b"?? untracked.txt\x00")
    captured = []
    orig2 = vcs._run
    def _fake_run(argv, cwd, to):
        captured.append(list(argv))
        if "status" in argv:
            return 0, z2.decode("utf-8"), ""
        return 0, "", ""
    vcs._run = _fake_run
    try:
        vcs._git_add_missing("D:\\fake", ["tracked.py", "untracked.txt"])
        add_calls = [a for a in captured if a[1] == "add"]
        check("untracked 识别并自动 add（?? 前缀解析）",
              len(add_calls) == 1 and add_calls[0][-1] == "untracked.txt"
              and "tracked.py" not in add_calls[0], str(add_calls))
    finally:
        vcs._run = orig2
    check("rel 校验拒盘符穿越", all(vcs._bad_rel(x) for x in
          ("C:/etc/passwd", "c:\\x", "a/../b", "/abs", "")))
    check("rel 校验放行正常相对路径", not any(vcs._bad_rel(x) for x in
          ("src/main.c", "a b.txt", "x[1].c", "深/目录/文件.py")))

    print("== 6. 临时件物化与清理 ==")
    vcs._TMP_KEEP_S = 0           # 全部视为过期
    p1 = vcs._tmp_materialize(b"AAA", "a.txt")
    time.sleep(0.02)
    p2 = vcs._tmp_materialize(b"BBB", "b.txt")
    d = os.path.dirname(p1)
    left = os.listdir(d)
    check("过期件被清理", os.path.basename(p1) not in left
          and os.path.basename(p2) in left, str(left))
    vcs._TMP_KEEP_S = 24 * 3600

    print("=" * 56)
    print("通过 %d / 失败 %d" % (len(_PASS), len(_FAIL)))
    if _FAIL:
        print("失败项：")
        for x in _FAIL:
            print("  -", x)
    return 1 if _FAIL else 0


# ---- v3.5.138R（全审P7）：_log_plan 参数矩阵断言组（V2 S1 落库）----
def t_log_plan():
    P = vcs._log_plan
    e, g, c, sv, skip, lim = P("git", {"limit": 50})
    check("git 基础 argv", e is None and g[3] == "50" and c is not None)
    e, g, c, sv, skip, lim = P("git", {"skip": 100, "limit": 20})
    check("skip 翻页", skip == 100 and "--skip" in g and c is None)
    check("超深 400", P("git", {"skip": 4990, "limit": 20})[0][1] == 400)
    e, g, c, sv, skip, lim = P("git", {"text": "fix(x) 网络"})
    i = g.index("--fixed-strings")
    check("关键字 fixed-strings/-i/all-match", g[i:i + 3] == ["--fixed-strings", "-i", "--all-match"])
    gi = [j for j, x in enumerate(g) if x == "--grep"]
    check("关键字分词 AND 字面量", len(gi) == 2 and g[gi[0] + 1] == "fix(x)" and g[gi[1] + 1] == "网络")
    check("count 同套过滤", c.count("--grep") == 2)
    e, g, c, sv, skip, lim = P("git", {"author": "gao.yi*"})
    check("作者 BRE 六元转义", g[g.index("--author") + 1] == r"gao\.yi\*")
    check("日期格式 400", P("git", {"since": "2026-13-01"})[0][1] == 400)
    check("日期区间 400", P("git", {"since": "2026-10-10", "until": "2026-10-01"})[0][1] == 400)
    e, g, c, sv, skip, lim = P("git", {"since": "2026-10-01", "until": "2026-10-10"})
    check("日期边界 T00/T23:59", g[g.index("--since") + 1] == "2026-10-01T00:00:00"
          and g[g.index("--until") + 1] == "2026-10-10T23:59:59")
    e, g, c, sv, skip, lim = P("svn", {"text": "关键词"})
    check("svn --search 整串", sv[sv.index("-r") + 1] == "HEAD:1"
          and sv[sv.index("--search") + 1] == "关键词")
    e, g, c, sv, skip, lim = P("svn", {"before_rev": "88", "since": "2026-10-01"})
    check("svn 游标+日期", sv[sv.index("-r") + 1] == "88:{2026-10-01T00:00:00}")
    check("svn 游标数字校验", P("svn", {"before_rev": "abc"})[0][1] == 400)
    check("控制符滤除", P("git", {"text": "ab"})[1] is not None
          and "ab" not in " ".join(P("git", {"text": "ab"})[1]))


def t_changes_shallow():
    """v3.5.275（对抗审 F1）：端点→_svn_changes 的 shallow→depth 透传断言
    （272 首笔端点未接线、分层加载端到端失效的事故回归哨）。"""
    import json as _json
    from flask import Flask
    captured = {}
    orig = vcs._svn_changes
    orig_guard, orig_tool = vcs._guard, vcs._tool
    def _cap(wc, depth=None):
        captured["depth"] = depth
        return ({"files": [], "truncated": 0, "shallow": bool(depth)}, None)
    vcs._svn_changes = _cap
    vcs._guard = lambda root: ("svn", "D:\fake", None, True)
    vcs._tool = lambda v: True
    try:
        app = Flask(__name__)
        app.register_blueprint(vcs.vcs_bp)
        c = app.test_client()
        c.post("/api/vcs/changes", data=_json.dumps({"root": "x", "shallow": 1}),
               content_type="application/json")
        check("changes端点 shallow=1→depth=empty", captured.get("depth") == "empty",
              str(captured))
        captured.clear()
        c.post("/api/vcs/changes", data=_json.dumps({"root": "x"}),
               content_type="application/json")
        check("changes端点 无shallow→depth=None", captured.get("depth") is None,
              str(captured))
    finally:
        vcs._svn_changes = orig
        vcs._guard, vcs._tool = orig_guard, orig_tool


if __name__ == "__main__":
    rc1 = main()          # R1：恢复原有 16 项断言执行（v3.5.138 误改为恒 0）
    t_log_plan()
    t_changes_shallow()
    sys.exit(1 if (_FAIL or rc1) else 0)
