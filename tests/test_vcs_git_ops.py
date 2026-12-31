# -*- coding: utf-8 -*-
"""a650 版本面板全功能一期的后端断言：
  ① _git_ref_ok 非法名拦截  ② _log_plan 的 graph/all/rev  ③ 分支分类
  （feature/x 这种带斜杠的必须在本地列表）④ 脏工作区切换分支 409
  ⑤ discard 未跟踪文件走「删文件」而非 checkout（并落快照）
  ⑥ 提交列表的增减数字按提交配对  ⑦ 旧版 git 不认 --diff-merges 时去掉重拉
全程 monkeypatch _run，不碰真实仓库。直接 `py tests/test_vcs_git_ops.py`。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import src.app_state as _st

from src.vcs import api as vcs

_PASS, _FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        _PASS.append(name)
        print("  PASS  %s" % name)
    else:
        _FAIL.append(name)
        print("  FAIL  %s  %s" % (name, detail))


def _client():
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(vcs.vcs_bp)
    return app.test_client()


class _Fake(object):
    """把 _run 换成按 argv 关键字分派的假 git/svn。"""

    def __init__(self, table):
        self.table = table
        self.calls = []

    def __call__(self, argv, cwd, to):
        self.calls.append(list(argv))
        for key, resp in self.table:
            if all(k in argv for k in key):
                return resp
        return (0, "", "")

    def hit(self, *words):
        return [c for c in self.calls if all(w in c for w in words)]


def _patch_run(fake, guard_root="D:\\fake"):
    vcs._run = fake
    vcs._guard = lambda root, need_tool=False: ("git", guard_root, None, True)


def _check_merge_first_parent(client):
    """第 12 组：合并提交按第一父展开（-m --first-parent），不出组合 diff 两列状态。"""
    _e, g, _c, _sv, _sk, _lim = vcs._log_plan("git", {"limit": 5})
    # 合并提交 --shortstat 默认不出数，列表的 +增 -删 按第一父展开
    check("log 带 --diff-merges=first-parent", "--diff-merges=first-parent" in g, str(g))
    print("== 12. 合并提交按第一父展开（-m --first-parent），不出组合 diff 两列状态 ==")
    ns12 = "A\tdocs/x.md\nM\tsrc/a.py\n"
    num12 = "1\t0\tdocs/x.md\n2\t1\tsrc/a.py\n"
    fake = _Fake([(("--name-status",), (0, ns12, "")),
                  (("--numstat",), (0, num12, ""))])
    _patch_run(fake)
    j = client.post("/api/vcs/commit_files",
                       json={"root": "D:\fake", "rev": "088752b4"}).get_json()
    fl = j.get("files") or []
    check("合并提交清单照常解析", len(fl) == 2, str(j)[:160])
    check("name-status 调了 -m 与 --first-parent",
          len(fake.hit("--name-status", "-m", "--first-parent")) == 1, str(fake.calls))
    check("numstat 调了 -m 与 --first-parent",
          len(fake.hit("--numstat", "-m", "--first-parent")) == 1, str(fake.calls))


def _check_numstat_binary(client):
    """第 10 组：二进制文件（numstat 给 -）不画 0/0。"""
    print("== 10. 二进制文件（numstat 给 -）不画 0/0 ==")
    ns2 = "M\tbin.dat\n"
    num2 = "-\t-\tbin.dat\n"
    fake = _Fake([(("--name-status",), (0, ns2, "")),
                  (("--numstat",), (0, num2, ""))])
    _patch_run(fake)
    j = client.post("/api/vcs/commit_files",
                    json={"root": "D:\\fake", "rev": "abc123"}).get_json()
    f0 = (j.get("files") or [{}])[0]
    check("二进制 ins/del 为 None", f0.get("ins") is None and f0.get("del") is None, str(f0))


# git log --pretty=format:… --shortstat 的样子：每条提交一行字段（\x1f 分隔），紧跟一行增减统计
_LOG_OUT = (
    "1111111111111111111111111111111111111111\x1f1111111\x1fgaoyi\x1f"
    "2026-11-18T10:00:00+08:00\x1f普通提交\x1f\n"
    " 2 files changed, 10 insertions(+), 3 deletions(-)\n"
    "\n"
    "2222222222222222222222222222222222222222\x1f2222222\x1fgaoyi\x1f"
    "2026-11-18T11:00:00+08:00\x1f合并分支 dev\x1f (HEAD -> master)\n"
    " 1 file changed, 40 insertions(+), 5 deletions(-)\n")


def _check_log_list(client):
    """第 13 组：提交列表的增减数字各归各的提交；旧版 git 不认 --diff-merges 时去掉它重拉。"""
    print("== 13. 提交列表的增减数字与旧版 git 降级 ==")
    fake = _Fake([(("log", "--diff-merges=first-parent"), (0, _LOG_OUT, "")),
                  (("rev-list",), (0, "7", "")),
                  (("rev-parse",), (0, "1111111111111111111111111111111111111111", ""))])
    _patch_run(fake)
    j = client.post("/api/vcs/log", json={"root": "D:\\fake", "limit": 5}).get_json()
    cs = j.get("commits") or []
    check("普通提交与合并提交都解析出来", j.get("ok") and len(cs) == 2, str(j)[:200])
    check("普通提交 +10 -3", cs and (cs[0].get("ins"), cs[0].get("del")) == (10, 3),
          str(cs[:1]))
    check("合并提交 +40 -5、装饰保留",
          cs and (cs[1].get("ins"), cs[1].get("del")) == (40, 5)
          and cs[1].get("deco") == "(HEAD -> master)", str(cs[1:2]))
    check("总数与 HEAD 指纹照常带回", j.get("total") == 7
          and j.get("head") == "1111111111111111111111111111111111111111", str(j)[:200])

    # 旧版 git 不认 --diff-merges=<style>：带它的那一次整条失败，去掉重拉后清单照出
    old_err = ("error: unknown option `diff-merges=first-parent'\n"
               "usage: git log [<revision-range>] [[--] <path>...]\n")
    fake = _Fake([(("log", "--diff-merges=first-parent"), (129, "", old_err)),
                  (("log",), (0, _LOG_OUT, "")),
                  (("rev-list",), (0, "7", "")),
                  (("rev-parse",), (0, "2222222222222222222222222222222222222222", ""))])
    _patch_run(fake)
    j = client.post("/api/vcs/log", json={"root": "D:\\fake", "limit": 5}).get_json()
    cs = j.get("commits") or []
    check("旧版 git 报未知选项：去掉它重拉，清单照出",
          j.get("ok") and len(cs) == 2 and cs[1].get("ins") == 40, str(j)[:200])
    logs = fake.hit("log")
    check("先带参数试一次，重拉那一次只少这一个参数",
          len(logs) == 2 and "--diff-merges=first-parent" in logs[0]
          and "--diff-merges=first-parent" not in logs[1]
          and sorted(logs[0]) == sorted(logs[1] + ["--diff-merges=first-parent"]), str(logs))
    check("重拉不换成 --first-parent（那会改遍历范围）",
          all("--first-parent" not in c for c in logs), str(logs))
    # 别的原因失败（修订不存在）不降级：log 只调一次
    fake = _Fake([(("log",), (128, "", "fatal: bad revision 'zzz'"))])
    _patch_run(fake)
    j = client.post("/api/vcs/log", json={"root": "D:\\fake", "rev": "zzz"}).get_json()
    check("别的原因失败不降级重拉",
          len(fake.hit("log")) == 1 and not (j.get("commits") or []), str(fake.calls))
    # 超时（rc=-1，中文文案）与空仓库都不命中关键字：log 只调一次
    fake = _Fake([(("log",), (-1, "", "命令超时（20s）——仓库过大或命令行假死"))])
    _patch_run(fake)
    client.post("/api/vcs/log", json={"root": "D:\\fake", "limit": 5}).get_json()
    check("超时不降级重拉", len(fake.hit("log")) == 1, str(fake.calls))
    fake = _Fake([(("log",), (128, "",
                            "fatal: your current branch 'master' does not have any commits yet"))])
    _patch_run(fake)
    j = client.post("/api/vcs/log", json={"root": "D:\\fake", "limit": 5}).get_json()
    check("空仓库不降级重拉，回空清单",
          len(fake.hit("log")) == 1 and j.get("ok") is True and j.get("commits") == [], str(j)[:200])



def main():
    # 这个家只在 main() 跑的这一段里生效、跑完还原：pytest 收集期会把每个测试模块导入一遍，
    # 顶层改了不还原的话，同进程里排在后面的测试全在这个临时家下跑。直跑时默认落工程内的
    # .temp（测试产物不落系统临时目录），要另指位置给 FC_TEST_TMP
    _TMP = os.path.join(os.environ.get("FC_TEST_TMP") or os.path.join(ROOT, ".temp"), "vcs_gitops_test_home")
    os.makedirs(_TMP, exist_ok=True)
    _saved = (_st.HOME_DIR, _st.DATA_DIR, _st._HOME_CFG)
    _st.HOME_DIR = _TMP
    _st.DATA_DIR = os.path.join(_TMP, "data")
    _st._HOME_CFG = {"data_dir": _st.DATA_DIR}
    print("== 1. _git_ref_ok 拦截 ==")
    bad = ["", "-x", "a b", "a..b", "a~1", "a^", "a:b", "a?b", "a*b",
           "a[b", "a\\b", "a/", "/a", "a//b", "x" * 201]
    check("非法名全拒", all(not vcs._git_ref_ok(x) for x in bad),
          str([x for x in bad if vcs._git_ref_ok(x)]))
    # a650 审计 P1-1：+ 开头是强制推送 refspec
    check("+ 开头被拒（强推前缀）", not vcs._git_ref_ok("+main"))
    check("reflog / 保留名被拒",
          all(not vcs._git_ref_ok(x) for x in ("@{1}", "@", ".hidden", "a.", "a.lock")))
    good = ["master", "feature/x", "release-1.0", "v1.0.0", "深/分支"]
    check("正常名全放行", all(vcs._git_ref_ok(x) for x in good),
          str([x for x in good if not vcs._git_ref_ok(x)]))

    print("== 2. _log_plan graph / all / rev ==")
    e, g, c, sv, skip, lim = vcs._log_plan("git", {"limit": 5, "graph": True, "all": True})
    check("graph+all 落到 argv", e is None and "--graph" in g and "--all" in g, str(g))
    e, g, c, sv, skip, lim = vcs._log_plan("git", {"limit": 5})
    check("默认不带 graph/all", "--graph" not in g and "--all" not in g, str(g))
    e, g, c, sv, skip, lim = vcs._log_plan("git", {"limit": 5, "rev": "master"})
    check("rev 目标追加", e is None and g[-1] == "master", str(g))
    check("rev 非法 400", vcs._log_plan("git", {"rev": "a..b"})[0][1] == 400)
    # a650 审计 P3：--all 压过 rev，两者同给时不该把 rev 塞进 argv；
    # 计数也要同口径（--all 时不能按 HEAD 数）
    e, g, c, sv, skip, lim = vcs._log_plan("git",
                                           {"limit": 5, "all": True, "rev": "master"})
    check("all+rev 互斥（rev 不追加）", "--all" in g and "master" not in g, str(g))
    check("all 时总数按 --all 计", "--all" in c and "HEAD" not in c, str(c))
    e, g, c, sv, skip, lim = vcs._log_plan("git", {"limit": 5, "rev": "dev"})
    check("指定 rev 时总数同口径", "dev" in c and "HEAD" not in c, str(c))
    check("字符串 '0' 不当真", not vcs._truthy("0") and vcs._truthy("1")
          and not vcs._truthy("false") and vcs._truthy(True))
    e, g, c, sv, skip, lim = vcs._log_plan("git", {"limit": 5, "graph": "0"})
    check("graph='0' 不启用", "--graph" not in g, str(g))

    print("== 3. 分支分类（refs/heads 的斜杠名不当事远程）==")
    fmt_out = ("feature/x\x1fabc123\x1forigin/feature/x\x1f[ahead 2]\x1fdo x\n"
               "master\x1fdef456\x1forigin/master\x1f\x1fmain line")
    fake = _Fake([
        (("symbolic-ref",), (0, "master", "")),
        (("rev-parse",), (0, "master", "")),
        (("for-each-ref", "refs/heads"), (0, fmt_out, "")),
        (("for-each-ref", "refs/remotes"),
         (0, "origin/master\x1fdef456\x1f\x1f\x1fmain line\n"
             "origin/HEAD\x1fdef456\x1f\x1f\x1fmain line\n"
             "origin/dev\x1f999\x1f\x1f\x1fdev work", "")),
    ])
    _patch_run(fake)
    r = _client().post("/api/vcs/branches", json={"root": "D:\\fake"})
    j = r.get_json()
    names = [b["name"] for b in (j.get("local") or [])]
    check("带斜杠的本地分支在 local", j.get("ok") and "feature/x" in names, str(j)[:200])
    check("当前分支标记", any(b["current"] for b in (j.get("local") or [])
                              if b["name"] == "master"), str(j.get("local"))[:200])
    check("ahead 解析", [b["ahead"] for b in (j.get("local") or [])
                          if b["name"] == "feature/x"] == [2], str(j.get("local"))[:200])
    rn = [b["name"] for b in (j.get("remote") or [])]
    check("远程列表剔除 origin/HEAD", "origin/HEAD" not in rn and "origin/dev" in rn, str(rn))
    check("detached=false", j.get("detached") is False and j.get("current") == "master",
          str(j.get("current")))

    print("== 4. 脏工作区切换分支 → 409 + 文件清单 ==")
    fake = _Fake([
        (("status",), (0, " M src/a.py\x1e?? new.txt", "")),
        (("switch",), (0, "", "")),
    ])
    _patch_run(fake)
    r = _client().post("/api/vcs/branch/switch", json={"root": "D:\\fake", "name": "dev"})
    j = r.get_json()
    check("脏 → 409", r.status_code == 409 and j.get("dirty") is True, str(j)[:200])
    check("附脏文件清单", "src/a.py" in (j.get("files") or []), str(j.get("files")))
    check("未真执行 switch", not fake.hit("switch"), str(fake.calls)[:200])
    r2 = _client().post("/api/vcs/branch/switch",
                        json={"root": "D:\\fake", "name": "dev", "dirty": "ignore"})
    check("dirty=ignore 才执行", fake.hit("switch") and r2.get_json().get("ok"),
          str(r2.get_json())[:200])

    _check_discard(_TMP)

    print("== 7. --graph 行首连线列不污染 rev ==")
    g = ("* \x1fa1b2c3d\x1fa1b2c\x1fgaoyi\x1f2026-11-18\x1fa650 版本面板\x1f"
         " (HEAD -> master)\n"
         "| * \x1f9f8e7d\x1f9f8e7\x1fgaoyi\x1f2026-11-17\x1f并行会话\x1f (origin/dev)")
    fake = _Fake([(("log",), (0, g, ""))])
    _patch_run(fake)
    j = _client().post("/api/vcs/log",
                       json={"root": "D:\\fake", "limit": 5, "graph": 1, "all": 1}).get_json()
    cs = j.get("commits") or []
    check("两条都解析出来", len(cs) == 2, str(j)[:200])
    check("rev 无连线前缀", cs and cs[0]["rev"] == "a1b2c3d", str(cs[:1]))
    check("graph 列保留", cs and cs[1]["graph"].strip() == "| *", str(cs[:2]))
    check("subject 完整", cs and cs[0]["msg"] == "a650 版本面板", str(cs[:1]))
    j2 = _client().post("/api/vcs/log",
                        json={"root": "D:\\fake", "limit": 5}).get_json()
    check("不带 graph 时不剥首段（保持既有解析）",
          (j2.get("commits") or [{}])[0].get("rev") == "* ", str(j2)[:160])

    print("== 8. commit_files 带回每文件增删行数 ==")
    # 2026-11-24 用户实锤「只能看到总的，看不到每个具体文件改了多少」
    ns = "M\tAGENTS.md\nM\tsrc/a.py\nA\tsrc/b.py\n"
    num = "38\t0\tAGENTS.md\n12\t34\tsrc/a.py\n928\t0\tsrc/b.py\n5\t1\tbinary.bin\n"
    fake = _Fake([(("--name-status",), (0, ns, "")),
                  (("--numstat",), (0, num, ""))])
    _patch_run(fake)
    j = _client().post("/api/vcs/commit_files",
                       json={"root": "D:\\fake", "rev": "abc123"}).get_json()
    fl = j.get("files") or []
    by = {f["path"]: f for f in fl}
    check("三个文件都在", len(fl) == 3, str(fl))
    check("AGENTS.md +38 -0", by.get("AGENTS.md", {}).get("ins") == 38
          and by.get("AGENTS.md", {}).get("del") == 0, str(by.get("AGENTS.md")))
    check("src/a.py +12 -34", by.get("src/a.py", {}).get("ins") == 12
          and by.get("src/a.py", {}).get("del") == 34, str(by.get("src/a.py")))
    check("新增文件 src/b.py +928 -0", by.get("src/b.py", {}).get("ins") == 928, str(by.get("src/b.py")))
    check("状态字母仍正确", by.get("src/b.py", {}).get("st") == "A", str(by.get("src/b.py")))

    print("== 9. numstat 失败时行数为 null（不许画成 0/0）==")
    fake = _Fake([(("--name-status",), (0, ns, "")),
                  (("--numstat",), (1, "", "boom"))])
    _patch_run(fake)
    j = _client().post("/api/vcs/commit_files",
                       json={"root": "D:\\fake", "rev": "abc123"}).get_json()
    fl = j.get("files") or []
    check("清单仍返回", len(fl) == 3, str(fl))
    check("行数为 None 而非 0", all(f.get("ins") is None and f.get("del") is None
                                    for f in fl), str(fl[:1]))

    _check_numstat_binary(_client())

    print("== 11. svn 分支按 Index: 分段数 +/- ==")
    svn_sum = "M       src/x.py\nA       src/y.py\n"
    svn_diff = ("Index: src/x.py\n"
                "===================================================\n"
                "--- src/x.py\t(revision 10)\n"
                "+++ src/x.py\t(revision 11)\n"
                "@@ -1,2 +1,3 @@\n"
                " keep\n"
                "-gone\n"
                "+new1\n"
                "+new2\n"
                "Index: src/y.py\n"
                "===================================================\n"
                "--- src/y.py\t(revision 0)\n"
                "+++ src/y.py\t(revision 11)\n"
                "@@ -0,0 +1,1 @@\n"
                "+only line\n")
    fake = _Fake([(("--summarize",), (0, svn_sum, "")),
                  (("diff", "-c"), (0, svn_diff, ""))])
    vcs._run = fake
    vcs._guard = lambda root, need_tool=False: ("svn", "D:\\fake", None, True)
    j = _client().post("/api/vcs/commit_files",
                       json={"root": "D:\\fake", "rev": "11"}).get_json()
    by = {f["path"]: f for f in (j.get("files") or [])}
    check("svn 两文件都在", len(by) == 2, str(j)[:200])
    check("svn x.py +2 -1", by.get("src/x.py", {}).get("ins") == 2
          and by.get("src/x.py", {}).get("del") == 1, str(by.get("src/x.py")))
    check("svn y.py +1 -0", by.get("src/y.py", {}).get("ins") == 1
          and by.get("src/y.py", {}).get("del") == 0, str(by.get("src/y.py")))
    _check_merge_first_parent(_client())
    _check_log_list(_client())
    print("=" * 56)
    print("通过 %d / 失败 %d" % (len(_PASS), len(_FAIL)))
    for x in _FAIL:
        print("  -", x)
    _st.HOME_DIR, _st.DATA_DIR, _st._HOME_CFG = _saved
    return 1 if _FAIL else 0


def _check_discard(home):
    """discard 的几种形态与快照：在 home 下现搭一个工作区（从 main 里搬出来的那一段）。"""
    print("== 5. discard 未跟踪文件 ==")
    d = os.path.join(home, "wc")
    os.makedirs(d, exist_ok=True)
    newp = os.path.join(d, "new.txt")
    with open(newp, "w", encoding="utf-8") as f:
        f.write("hello")
    fake = _Fake([
        (("ls-files",), (0, "new.txt", "")),
    ])
    _patch_run(fake, guard_root=d)
    r = _client().post("/api/vcs/discard",
                       json={"root": d, "paths": ["new.txt"], "confirm": True})
    j = r.get_json()
    check("未跟踪文件被删", j.get("ok") and not os.path.exists(newp), str(j)[:200])
    check("回报 removed", "new.txt" in (j.get("removed") or []), str(j)[:200])
    check("不调用 checkout", not fake.hit("checkout", "--"), str(fake.calls))
    check("不用裸 checkout --（P1-2 老 git 回退语义）",
          not [c for c in fake.calls if c[1:3] == ["checkout", "--"]], str(fake.calls))
    snaps = j.get("snapshot") or ""
    check("丢弃前落快照", bool(snaps) and os.path.isfile(
        os.path.join(snaps, "new.txt")), snaps)

    print("== 6. discard 必须显式确认 ==")
    fake = _Fake([])
    _patch_run(fake, guard_root=d)
    r = _client().post("/api/vcs/discard", json={"root": d, "paths": ["x"]})
    check("缺 confirm → 400", r.status_code == 400 and not fake.calls, str(r.get_json()))

    print("== 6.5 discard 已暂存 / 未纳管目录（审计 P2-1 / P2-2）==")
    t1 = os.path.join(d, "staged.txt")
    with open(t1, "w", encoding="utf-8") as f:
        f.write("staged content")
    fake = _Fake([(("restore",), (0, "", ""))])
    _patch_run(fake, guard_root=d)
    j = _client().post("/api/vcs/discard",
                       json={"root": d, "paths": ["staged.txt"], "confirm": True}).get_json()
    rs = fake.hit("restore")
    check("已跟踪文件走 restore --source=HEAD 清 index+工作区",
          rs and "--source=HEAD" in rs[0] and "--staged" in rs[0]
          and "--worktree" in rs[0], str(rs)[:200])
    check("不再用裸 checkout --", not [c for c in fake.calls
                                       if c[1:3] == ["checkout", "--"]], str(fake.calls))

    ud = os.path.join(d, "udd")
    os.makedirs(os.path.join(ud, "sub"), exist_ok=True)
    for rel in ("udd/a.txt", "udd/sub/b.txt"):
        with open(os.path.join(d, *rel.split("/")), "w", encoding="utf-8") as f:
            f.write("x")
    fake = _Fake([
        (("ls-files", "--others"), (0, "udd/a.txt\0udd/sub/b.txt\0", "")),
        (("ls-files", "-z"), (0, "", "")),
    ])
    _patch_run(fake, guard_root=d)
    j = _client().post("/api/vcs/discard",
                       json={"root": d, "paths": ["udd"], "confirm": True}).get_json()
    check("未纳管目录整体删除", j.get("ok") and not os.path.exists(ud), str(j)[:200])
    check("目录记入 removed", "udd" in (j.get("removed") or []), str(j)[:200])

    print("== 6.6 快照：同秒不覆盖 + 目录留底 + 失败如实回报（P2-4/P2-5/P2-6）==")
    f1 = os.path.join(d, "snap1.txt")
    with open(f1, "w", encoding="utf-8") as f:
        f.write("v1")
    fake = _Fake([(("restore",), (0, "", ""))])
    _patch_run(fake, guard_root=d)
    s1 = _client().post("/api/vcs/discard",
                        json={"root": d, "paths": ["snap1.txt"], "confirm": True}).get_json()
    with open(f1, "w", encoding="utf-8") as f:
        f.write("v2")
    s2 = _client().post("/api/vcs/discard",
                        json={"root": d, "paths": ["snap1.txt"], "confirm": True}).get_json()
    check("两次快照目录不同", s1.get("snapshot") and s2.get("snapshot")
          and s1["snapshot"] != s2["snapshot"], "%s / %s" % (
              s1.get("snapshot"), s2.get("snapshot")))
    try:
        v1 = open(os.path.join(s1["snapshot"], "snap1.txt"), encoding="utf-8").read()
        v2 = open(os.path.join(s2["snapshot"], "snap1.txt"), encoding="utf-8").read()
        check("快照内容各是本轮之前的状态", v1 == "v1" and v2 == "v2", v1 + "|" + v2)
    except OSError as e:
        check("快照内容各是本轮之前的状态", False, str(e))

    os.makedirs(os.path.join(d, "snapdir"), exist_ok=True)
    with open(os.path.join(d, "snapdir", "in.txt"), "w", encoding="utf-8") as f:
        f.write("deep")
    fake = _Fake([
        (("ls-files", "--others"), (0, "snapdir/in.txt\0", "")),
        (("ls-files", "-z"), (0, "", "")),
    ])
    _patch_run(fake, guard_root=d)
    j = _client().post("/api/vcs/discard",
                       json={"root": d, "paths": ["snapdir"], "confirm": True}).get_json()
    check("目录内容进快照", bool(j.get("snapshot")) and os.path.isfile(
        os.path.join(j["snapshot"], "snapdir", "in.txt")), str(j.get("snapshot")))


if __name__ == "__main__":
    sys.exit(main())
