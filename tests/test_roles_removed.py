# -*- coding: utf-8 -*-
"""三角色与回合结算审计整套退役（2026-12-07 用户令：换成 Agent Teams）——守它不回潮。

退役的东西（出现即报）：
  · 后端模块 roles / audit / audit_hook（原在 harness 域），以及对它们的任何导入或路径字符串
  · 路由 /api/harness/audit_gate、/api/harness/roles（路由清单快照里也不许有）
  · 入口参数 --audit-hook（main.py 的子进程分派）
  · 会话里的角色定义注入（--agents）、审计钩子、回合结算审计、角色配置作用域
  · 插件出口里的 roles / audit_hook
  · 前端的三角色配置面板、/roles 命令、角色徽章与样式

留下来的（不是漏删；本文件同时钉住它们还在）：
  · 通用子代理模型：config.json 与方案快照的节里只有 subagent_model 一个键——节名是历史
    遗留（改名要迁移两处存量数据，不值得）；面板接口是 /api/harness/subagent_model，
    入口面板是 managers.js 的 openSubagentCfg
  · 警示卡 session._notice_card（事件 kind='audit'，名字同样是历史遗留）与它的落盘、回放
    ——后台保活的探活提示在用
  · 旧会话转写里审计卡的只读回放，与审计续发 user 行的跳过判定（transcript._AUDIT_MSG_PREFIX）
  · /api/harness/agent_models：扫用户自己放进代理定义目录的文件
  · 样式 .h-mmodel：模型徽章（回复的实跑模型、子代理的模型，三处在用）——当年的角色
    徽章只是借用它，徽章删了样式要留

每条规则都有变异自检：tmp_path 里造最小坏样本，确认它会报。扫源码一律 utf-8-sig，
解析失败必须报，不许静默跳过。本文件不扫自己（它写着变异样本）。
"""
import ast
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SELF = os.path.abspath(__file__)

GONE_MODULES = ("roles", "audit", "audit_hook")
GONE_ROUTES = ("/api/harness/audit_gate", "/api/harness/roles")
_ROLE_SECTION = "harness_roles"       # 留下来的节名（见模块说明），不查它

# (规则 id, [扫描目标：文件或目录], 只看这些后缀, 不许出现的片段)。只列有明确含义的名字
# ——「审计」「三角色」这些词在注释里是来历说明（对抗审计 P1、三角色退役……），不列
BANNED = (
    ("entry", ("src/main.py",), (".py",),
     ("--audit-hook", "_run_audit_hook_mode", "harness_audit_hook")),
    ("session", ("src/harness/session.py",), (".py",),
     ("_role_scope", "install_roles_agents", "roles_bridge_text", "agents_definitions",
      "ensure_roles_ready", "_audit_settle", "_audit_tally", "_audit_state",
      "audit_hook_settings", "_audit_lock", "_injected_agents", "_agents_path",
      '"--agents"')),
    ("plugin", ("src/harness/plugin.py",), (".py",), ('"roles"', '"audit_hook"')),
    ("frontend", ("web/js", "web/index.html", "web/screenshot.html"), (".js", ".jsx", ".html"),
     ("/api/harness/roles", "/api/harness/audit_gate", "openRolesCfg", "_hgRolesFetch",
      "rolesCache", "data-hg-roles-cfg", "data-hg-d-roles", "data-hg-r-designer",
      "data-hg-r-reviewer", "_hgPeerPending", "_hgPeerLines", "_hgLocalResendPeer",
      "data-hg-peer-row")),
    ("frontend", ("web/style",), (".css",), (".hg-roles",)),
)
# 路由字符串只认带引号的（注释里的「GET / POST /roles」是说明，不算）
_ROUTE_LIT = re.compile(r"""["']/(audit_gate|roles)["']""")

# (规则 id, 文件, 必须出现的片段)——保留件在不在
KEPT = (
    ("kept", "src/harness/session.py", "def _notice_card("),
    ("kept", "src/harness/session.py", "def _tool_track("),
    ("kept", "src/harness/session.py", "def _launch_files_cleanup("),
    ("kept", "src/harness/session.py", "return t.startswith(TEAM_NOTE_PREFIX)"),
    ("kept", "src/harness/transcript.py",
     '_AUDIT_MSG_PREFIX = "[审计] 本回合检测到:"'),
    ("kept", "src/harness/transcript.py", "def _notice_log_append("),
    ("kept", "src/harness/transcript.py", "def _notice_log_read("),
    ("kept", "src/harness/launch_cfg.py", "def global_subagent_model("),
    ("kept", "src/harness/launch_cfg.py", "def _subagent_override("),
    ("kept", "src/harness/claude_default.py", "def _subagent_model_read("),
    ("kept", "src/harness/claude_default.py", "def sync_active_profile_subagent("),
    ("kept", "src/harness/routes.py", '@harness_bp.route("/subagent_model")'),
    ("kept", "src/harness/bridges.py",
     'def _bridge_fp(team_text=""):'),
    ("kept", "tests/route_inventory.json", '"/api/harness/subagent_model"'),
    ("kept", "web/js/harness/managers.js", "async function openSubagentCfg("),
    ("kept", "web/style/harness.css", ".h-mmodel {"),
)

_MODULE_TEXT = re.compile(r"\bsrc\.harness\.(roles|audit|audit_hook)\b")


def _read(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8-sig")


def _rel(path, root):
    return os.path.relpath(path, root).replace("\\", "/")


def _py_files(root):
    for base in ("src", "tools", "tests", "electron"):
        top = os.path.join(root, base)
        for dp, dns, fns in os.walk(top):
            dns[:] = [d for d in dns if d not in ("node_modules", "__pycache__")]
            for fn in fns:
                if fn.endswith(".py"):
                    yield os.path.join(dp, fn)
    if os.path.isdir(root):
        for fn in sorted(os.listdir(root)):
            if fn.endswith(".py"):
                yield os.path.join(root, fn)


def _gone_import_lines(path, src):
    """这个文件里导入已退役模块的行号；解析失败抛 SyntaxError（调用方报出来，不跳过）。"""
    tree = ast.parse(src)
    out = []
    d = os.path.normpath(os.path.dirname(path))
    in_harness = d.endswith(os.sep + "harness") or d.endswith(os.sep + os.path.join("harness", "team"))
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            parts = (n.module or "").split(".") if n.module else []
            names = [a.name for a in n.names]
            absolute = n.level == 0 and (
                (parts[:2] == ["src", "harness"] and parts[-1] in GONE_MODULES)
                or (parts == ["src", "harness"] and any(x in GONE_MODULES for x in names)))
            relative = n.level >= 1 and in_harness and (
                (bool(parts) and parts[-1] in GONE_MODULES)
                or (not n.module and any(x in GONE_MODULES for x in names)))
            if absolute or relative:
                out.append(n.lineno)
        elif isinstance(n, ast.Import):
            for a in n.names:
                p = a.name.split(".")
                if len(p) >= 3 and p[:2] == ["src", "harness"] and p[2] in GONE_MODULES:
                    out.append(n.lineno)
    return out


def _files(target, exts):
    if os.path.isfile(target):
        if target.endswith(exts):
            yield target
        return
    for dp, dns, fns in os.walk(target):
        dns[:] = [x for x in dns if x != "node_modules"]
        for fn in fns:
            if fn.endswith(exts):
                yield os.path.join(dp, fn)


def scan(root):
    """返回问题列表（空 = 干净）。每条以规则 id 开头。"""
    root = os.path.abspath(root)
    problems = []
    for name in GONE_MODULES:
        if os.path.exists(os.path.join(root, "src", "harness", name + ".py")):
            problems.append("module:src/harness/%s.py 还在" % name)
    for p in _py_files(root):
        if os.path.abspath(p) == SELF:
            continue                      # 本文件写着变异样本，不扫自己
        src = _read(p)
        try:
            lines = _gone_import_lines(p, src)
        except SyntaxError as e:
            problems.append("syntax:%s（%s）——解析失败必须报，不许静默跳过" % (_rel(p, root), e.msg))
            continue
        for ln in lines:
            problems.append("import:%s:%d 导入了已退役模块" % (_rel(p, root), ln))
        for m in _MODULE_TEXT.finditer(src):
            problems.append("import:%s:%d 引用了已退役模块的路径字符串" % (
                _rel(p, root), src.count("\n", 0, m.start()) + 1))
    for rule, targets, exts, needles in BANNED:
        for target in targets:
            for p in _files(os.path.join(root, *target.split("/")), exts):
                for i, line in enumerate(_read(p).split("\n"), 1):
                    for needle in needles:
                        if needle in line:
                            problems.append("%s:%s:%d 出现 %r" % (rule, _rel(p, root), i, needle))
    routes_py = os.path.join(root, "src", "harness", "routes.py")
    if os.path.isfile(routes_py):
        for i, line in enumerate(_read(routes_py).split("\n"), 1):
            if _ROUTE_LIT.search(line):
                problems.append("route:src/harness/routes.py:%d 出现已退役路由 %s" % (i, line.strip()))
    inv = os.path.join(root, "tests", "route_inventory.json")
    if os.path.isfile(inv):
        text = _read(inv)
        for r in GONE_ROUTES:
            if r in text:
                problems.append("route-snapshot:tests/route_inventory.json 里还有 %s" % r)
    for rule, target, needle in KEPT:
        p = os.path.join(root, *target.split("/"))
        if not os.path.isfile(p) or needle not in _read(p):
            problems.append("%s：保留件不见了（%s 里应有 %s）" % (rule, target, needle))
    return problems


def test_the_retired_mechanism_stays_gone():
    assert scan(ROOT) == []


# ---------------------------------------------------------------- 变异自检


def _put(root, rel, text):
    p = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


# (应报的规则 id, 往空的假仓库里放什么)
_CASES = [
    ("module", lambda r: _put(r, "src/harness/roles.py", "")),
    ("module", lambda r: _put(r, "src/harness/audit.py", "")),
    ("module", lambda r: _put(r, "src/harness/audit_hook.py", "")),
    ("import", lambda r: _put(r, "src/x.py", "from src.harness import roles\n")),
    ("import", lambda r: _put(r, "src/x.py", "from src.harness.audit import _audit_lines\n")),
    ("import", lambda r: _put(r, "src/harness/session.py", "from .roles import roles_cfg\n")),
    ("import", lambda r: _put(r, "src/harness/team/mcp.py", "from ..audit import x\n")),
    ("import", lambda r: _put(r, "src/harness/x.py", "from . import audit_hook\n")),
    ("import", lambda r: _put(r, "src/x.py", "import src.harness.audit_hook as h\n")),
    ("import", lambda r: _put(r, "src/y.py", 'M = "src.harness.audit_hook"\n')),
    ("import", lambda r: _put(r, "tests/x.py", "from src.harness import roles as hr\n")),
    ("syntax", lambda r: _put(r, "src/bad.py", "def (:\n")),
    ("entry", lambda r: _put(r, "src/main.py", "if '--audit-hook' in sys.argv:\n    pass\n")),
    ("session", lambda r: _put(r, "src/harness/session.py",
                               "    def _role_scope(self):\n        pass\n")),
    ("session", lambda r: _put(r, "src/harness/session.py", '    argv += ["--agents", p]\n')),
    ("session", lambda r: _put(r, "src/harness/session.py", '        self._audit_settle("result")\n')),
    ("plugin", lambda r: _put(r, "src/harness/plugin.py", 'EXPORTS = ("roles",)\n')),
    ("frontend", lambda r: _put(r, "web/js/a.js", "fetch('/api/harness/roles')\n")),
    ("frontend", lambda r: _put(r, "web/js/harness/a.js", "openRolesCfg()\n")),
    ("frontend", lambda r: _put(r, "web/js/harness/a.jsx", "export const x = () => openRolesCfg();\n")),
    ("frontend", lambda r: _put(r, "web/js/harness/a.js", "HgState.get('rolesCache')\n")),
    ("frontend", lambda r: _put(r, "web/index.html", '<button data-hg-roles-cfg></button>\n')),
    ("frontend", lambda r: _put(r, "web/style/harness.css", ".hg-roles-slot{}\n")),
    ("route", lambda r: _put(r, "src/harness/routes.py",
                             '@harness_bp.route("/roles", methods=["POST"])\n')),
    ("route", lambda r: _put(r, "src/harness/routes.py", '@harness_bp.route("/audit_gate")\n')),
    ("route-snapshot", lambda r: _put(r, "tests/route_inventory.json",
                                       '["/api/harness/audit_gate", ["GET"], "x"]')),
]


@pytest.mark.parametrize("rule, make", _CASES,
                         ids=["%02d-%s" % (i, r) for i, (r, _m) in enumerate(_CASES)])
def test_scan_reports_each_kind_of_leftover(tmp_path, rule, make):
    """规则自己会报：坏样本放进一个空的假仓库，scan 必须报出对应的那一类。"""
    make(tmp_path)
    got = scan(str(tmp_path))
    assert any(g.startswith(rule + ":") for g in got), (rule, got)


def test_a_clean_fake_repo_reports_only_missing_kept_files(tmp_path):
    """对照：什么都没放的假仓库，除了「保留件不见了」不报别的——上面每条变异报的都是
    它自己放进去的那个坏样本引起的。"""
    got = scan(str(tmp_path))
    assert got and all(g.startswith("kept") for g in got), got


@pytest.mark.parametrize("rule, target, needle", KEPT,
                         ids=[t.replace("/", "_").replace(".", "_") + "::" + n[:24] for _r, t, n in KEPT])
def test_each_kept_piece_is_missed_when_it_is_gone(tmp_path, rule, target, needle):
    """每个保留件各缺一次都要报：其余保留件都放好（同一文件的句子合成一份，以注释形式
    放着它那一句），只缺这一个。"""
    by_file = {}
    for _r, t, n in KEPT:
        if (t, n) != (target, needle):
            by_file.setdefault(t, []).append(n)
    # 保留件以它那一句放着：源码文件里当注释，JSON / CSS 原样；只缺要验的这一个
    for t, ns in by_file.items():
        verbatim = t.endswith((".json", ".css"))
        text = "\n".join(n if verbatim else "# " + n for n in ns)
        _put(str(tmp_path), t, text + "\n")
    got = scan(str(tmp_path))
    kept = [g for g in got if g.startswith("kept")]
    assert len(kept) == 1 and target in kept[0] and needle in kept[0], got


def test_comments_mentioning_the_old_names_are_not_reported(tmp_path):
    """规则只认有明确含义的名字：注释里写「三角色退役」「对抗审计」不报；留着的那一节
    （通用子代理模型）名字里带 roles 也不报。"""
    _put(str(tmp_path), "src/harness/session.py",
         "# 三角色 2026-12-07 退役；旧的 GET / POST /roles 随之删除（对抗审计）\n"
         "SECTION = '%s'\n" % _ROLE_SECTION)
    got = scan(str(tmp_path))
    assert got and all(g.startswith("kept") for g in got), got
