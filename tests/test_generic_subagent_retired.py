# -*- coding: utf-8 -*-
"""「方案指定一个通用子代理模型」整套退役（用户令：通用子代理完全退役，只留内置子代理和自定义的，
并且一定要能兼容）——守它不回潮，并钉住对旧数据的兼容口径。

退役的东西（出现即报）：
  · 配置来源：方案快照与全局 config.json 的 harness_roles 节（没有任何代码再读写它）
  · 算法与下发：subagent_model_for、launch_cfg 的 _subagent_override / global_subagent_model，
    以及 launch_env 替谁写 CLAUDE_CODE_SUBAGENT_MODEL
  · 接口：GET/POST /api/harness/subagent_model、POST /api/harness/agent_model_fix
    （路由清单快照里也不许有）
  · 前端：通用子代理面板与它的宿主入口（managers.js、pop/subagent，文件不许回来）、模型视图、
    接口调用、样式

留下来的（不是漏删；本文件同时钉住它们还在）：
  · CLAUDE_CODE_SUBAGENT_MODEL 作为档位键表的一员：方案快照 env 里自带的照旧透传
  · 内置子代理的手设：状态文件的 fcManualBuiltIn 登记，merge_subagent_state 按它写覆盖，
    /agent_models 的 generic 看它（builtin_override_model）
  · general-purpose 在会话流里的显示名「通用子代理」
  · routes._frontmatter_bounds：管理页读定义文件在用

兼容口径（行为用例）：旧节读得出、不报错、不生效（见 test_session_launch 的
test_a_stale_scheme_subagent_model_is_ignored）；重建方案记录时旧节不跟着过来；旧接口 404；
merge 不收方案值、作用域不收档位；launch_env 里没有那个键的字面量。

每条规则都有变异自检：tmp_path 里造最小坏样本，确认它会报。扫源码一律 utf-8-sig，
解析失败必须报，不许静默跳过。
"""
import ast
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

GONE_ROUTES = ("/api/harness/subagent_model", "/api/harness/agent_model_fix")
GONE_FILES = ("web/js/harness/managers.js", "web/js/harness/pop/subagent.js",
              "web/js/harness/pop/subagent.jsx")
_SUB_KEY = "CLAUDE_CODE_SUBAGENT_MODEL"

# (规则 id, [扫描目标：文件或目录], 只看这些后缀, 不许出现的片段)。只列有明确含义的名字——
# 注释里的来历说明写的是「通用子代理模型」「方案指定」这些词，不列
BANNED = (
    ("backend", ("src",), (".py",),
     ("subagent_model_for", "global_subagent_model", "_subagent_override", "_agent_models_profile",
      '"harness_roles"', "'harness_roles'", "/subagent_model", "/agent_model_fix")),
    ("launch-env", ("src/harness/launch_cfg.py",), (".py",), ('"%s"' % _SUB_KEY,)),
    ("frontend", ("web/js", "web/index.html", "web/screenshot.html"), (".js", ".jsx", ".html"),
     ("/api/harness/subagent_model", "/api/harness/agent_model_fix", "subagentView", "legacyView",
      "legacyText", "openSubagentCfg", "hgSubagentManager", "SubagentCfg", "_fetchSubModel",
      "_saveSubModel", "_subagentQuery", "_agentModelFix", "data-hg-adf-general", "GeneralSection",
      "harness/managers", "pop/subagent")),
    ("frontend", ("web/style",), (".css",), (".hg-subagent", "hg-sa-")),
)
# 路由字符串只认带引号的（注释里的「GET / POST /subagent_model」是说明，不算）
_ROUTE_LIT = re.compile(r"""["']/(subagent_model|agent_model_fix)["']""")

# (规则 id, 文件, 必须出现的片段)——保留件在不在
KEPT = (
    ("kept", "src/harness/model_table.py", '"%s": third}' % _SUB_KEY),
    ("kept", "src/harness/claude_default.py", '("subagent", "%s"' % _SUB_KEY),
    ("kept", "src/harness/ai_providers.py", '("subagent", "%s"' % _SUB_KEY),
    ("kept", "src/harness/zcode_launch_cfg.py", "def builtin_override_model("),
    ("kept", "src/harness/zcode_launch_cfg.py", "def merge_subagent_state(state, provider):"),
    ("kept", "src/harness/zcode_launch_cfg.py", "def frontmatter_bounds("),
    ("kept", "src/harness/routes.py", "def _frontmatter_bounds("),
    ("kept", "web/js/harness/sessions.js", "'general-purpose': '通用子代理'"),
    ("kept", "web/js/harness/pop/agentdefs.jsx", "data-hg-adf-builtin="),
)


def _read(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8-sig")


def _rel(path, root):
    return os.path.relpath(path, root).replace("\\", "/")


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
    for rel in GONE_FILES:
        if os.path.exists(os.path.join(root, *rel.split("/"))):
            problems.append("file:%s 还在" % rel)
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
    for name in ("route_inventory.json", "route_probe_baseline.json"):
        inv = os.path.join(root, "tests", name)
        if os.path.isfile(inv):
            text = _read(inv)
            for r in GONE_ROUTES:
                if r in text:
                    problems.append("route-snapshot:tests/%s 里还有 %s" % (name, r))
    for rule, target, needle in KEPT:
        p = os.path.join(root, *target.split("/"))
        if not os.path.isfile(p) or needle not in _read(p):
            problems.append("%s：保留件不见了（%s 里应有 %s）" % (rule, target, needle))
    return problems


def test_the_retired_mechanism_stays_gone():
    assert scan(ROOT) == []


# ---------------------------------------------------------------- 兼容口径（行为）


def _function(src, name):
    """模块源码里这个顶层函数的节点。解析失败必须报，不许静默跳过。"""
    for n in ast.parse(src).body:
        if isinstance(n, ast.FunctionDef) and n.name == name:
            return n
    raise AssertionError("找不到函数 %s" % name)


def _module(domain, name):
    return _read(os.path.join(ROOT, "src", "harness", name + ".py")) if not domain else \
        _read(os.path.join(ROOT, "src", domain, name + ".py"))


def test_merge_takes_only_the_state_and_the_provider_and_the_scope_has_no_level():
    """merge_subagent_state 只收（状态文件内容, provider），没有默认值也没有仅关键字参数——传方案值的
    第三个参数不许回来；subagent_state_scope 的第二个参数是 background（后台预起让路），不是档位。"""
    src = _module("", "zcode_launch_cfg")
    merge = _function(src, "merge_subagent_state").args
    assert [a.arg for a in merge.args] == ["state", "provider"]
    assert merge.defaults == [] and merge.kwonlyargs == [] and merge.vararg is None and merge.kwarg is None
    scope = _function(src, "subagent_state_scope").args
    assert [a.arg for a in scope.args] == ["prof", "background"]
    assert len(scope.defaults) == 1 and isinstance(scope.defaults[0], ast.Constant) and scope.defaults[0].value is False


def test_launch_env_has_no_literal_for_the_subagent_key():
    """launch_env 不替谁写这个键：函数体里连它的字符串字面量都没有（方案 env 自带的是按键表遍历透传，
    不写字面量）。"""
    fn = _function(_module("", "launch_cfg"), "launch_env")
    strs = {n.value for n in ast.walk(fn)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert _SUB_KEY not in strs
    assert any(k.startswith("ANTHROPIC_") for k in strs), "对照：别的环境键在这里是写字面量的"


def test_rebuilding_a_scheme_record_drops_the_old_section():
    """存当前为方案 / 同步激活方案都是整条重建方案记录：只带 provider / models / default_model / blank，
    旧方案里的 harness_roles 节不跟着过来——旧数据留着不碍事，下次重建自然消失。"""
    from src.harness import claude_default as cd
    old = {"name": "Kimi", "provider": "kimi", "models": [{"id": "k"}], "blank": True,
           "default_model": "k", "harness_roles": {"subagent_model": "kimi-k3"}}
    prof = cd._keep_model_fields(old, {"name": "Kimi", "settings": {"env": {}}})
    assert "harness_roles" not in prof
    assert (prof["provider"], prof["models"], prof["blank"], prof["default_model"]) == \
        ("kimi", [{"id": "k"}], True, "k"), "对照：该带的一个不少"


def test_the_old_routes_answer_404():
    """旧接口不许接回来：真发请求是 404。对照——同一条蓝图上还在的 /agent_models 登记着（管理页在用）。"""
    from flask import Flask
    from src.harness import routes
    app = Flask(__name__)
    app.register_blueprint(routes.harness_bp)
    c = app.test_client()
    assert c.get("/api/harness/subagent_model").status_code == 404
    assert c.post("/api/harness/subagent_model", json={"model": "x"}).status_code == 404
    assert c.post("/api/harness/agent_model_fix", json={}).status_code == 404
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert "/api/harness/agent_models" in rules, "对照：清单接口登记着"
    assert not any(r.endswith(("/subagent_model", "/agent_model_fix")) for r in rules)


# ---------------------------------------------------------------- 变异自检


def _put(root, rel, text):
    p = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


# (应报的规则 id, 往空的假仓库里放什么)
_CASES = [
    ("file", lambda r: _put(r, "web/js/harness/managers.js", "export function hgSubagentManager() {}\n")),
    ("file", lambda r: _put(r, "web/js/harness/pop/subagent.jsx", "export const x = 1;\n")),
    ("backend", lambda r: _put(r, "src/harness/zcode_launch_cfg.py",
                               "def subagent_model_for(prof, thought=None):\n    return None\n")),
    ("backend", lambda r: _put(r, "src/harness/zcode_launch_cfg.py",
                               "sel = (prof.get('harness_roles') or {}).get('subagent_model')\n")),
    ("backend", lambda r: _put(r, "src/harness/launch_cfg.py", "_subagent_override = None\n")),
    ("backend", lambda r: _put(r, "src/harness/launch_cfg.py",
                               "def global_subagent_model():\n    return ''\n")),
    ("backend", lambda r: _put(r, "src/harness/routes.py", "def _agent_models_profile(prof):\n    pass\n")),
    ("backend", lambda r: _put(r, "src/x.py", 'ROUTE = "/subagent_model"\n')),
    ("launch-env", lambda r: _put(r, "src/harness/launch_cfg.py",
                                  'env["%s"] = model\n' % _SUB_KEY)),
    ("frontend", lambda r: _put(r, "web/js/a.js", "fetch('/api/harness/subagent_model')\n")),
    ("frontend", lambda r: _put(r, "web/js/harness/a.jsx", "export const x = () => legacyView(d);\n")),
    ("frontend", lambda r: _put(r, "web/js/harness/managers.js", "export function hgSubagentManager() {}\n")),
    ("frontend", lambda r: _put(r, "web/js/harness/panel.js", "import { openSubagentCfg } from './managers.js';\n")),
    ("frontend", lambda r: _put(r, "web/js/harness/pop/agentdefs.jsx", "<div data-hg-adf-general></div>\n")),
    ("frontend", lambda r: _put(r, "web/index.html", '<script src="js/harness/pop/subagent.js"></script>\n')),
    ("frontend", lambda r: _put(r, "web/style/harness.css", ".hg-subagent { width: 520px; }\n")),
    ("route", lambda r: _put(r, "src/harness/routes.py",
                             '@harness_bp.route("/subagent_model", methods=["GET", "POST"])\n')),
    ("route", lambda r: _put(r, "src/harness/routes.py", '@harness_bp.route("/agent_model_fix")\n')),
    ("route-snapshot", lambda r: _put(r, "tests/route_inventory.json",
                                       '["/api/harness/subagent_model", ["GET", "POST"], "x"]')),
    ("route-snapshot", lambda r: _put(r, "tests/route_probe_baseline.json", '"/api/harness/agent_model_fix"')),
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
    """每个保留件各缺一次都要报：其余保留件都放好（同一文件的句子合成一份），只缺这一个。"""
    by_file = {}
    for _r, t, n in KEPT:
        if (t, n) != (target, needle):
            by_file.setdefault(t, []).append(n)
    for t, ns in by_file.items():
        # 保留件原样放着；Python 文件里用注释占位，不让它们被当成代码
        text = "\n".join(("# " if t.endswith(".py") else "") + n for n in ns)
        _put(str(tmp_path), t, text + "\n")
    got = scan(str(tmp_path))
    kept = [g for g in got if g.startswith("kept")]
    assert len(kept) == 1 and target in kept[0] and needle in kept[0], got


def test_comments_mentioning_the_old_names_are_not_reported(tmp_path):
    """规则只认有明确含义的名字：注释里写「通用子代理模型退役」「方案指定」这些来历说明不报。"""
    _put(str(tmp_path), "src/harness/zcode_launch_cfg.py",
         '# 「方案指定一个通用子代理模型」那一套已退役：残留的 harness_roles 节没有代码再读。\n'
         'X = 1\n')
    _put(str(tmp_path), "web/js/harness/pop/agentdefs.jsx",
         '// 页面上只有内置与自定义（用户拍板「没有所谓的通用子代理」）\nexport const x = 1;\n')
    got = scan(str(tmp_path))
    assert got and all(g.startswith("kept") for g in got), got
