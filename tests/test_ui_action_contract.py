# -*- coding: utf-8 -*-
"""跨语言指令契约守卫：后端推给前端 `/api/ai/stream` 的每一条指令，前端必须有人接。

后端经 `src.app_state._broadcast_to_ai` 往前端推帧，前端 `web/js/core/sense.js`
的指令总线按 kind / action 查表分派。两边各写各的字符串，没有编译器帮忙对齐：

  · 后端新增 / 改名一个 action，前端没登记 → 帧到了总线，查表查不到，**静默丢弃**；
  · 后端推一个新的 kind（下载中心用 kind="download"），前端没有 onStreamKind → 同上；
  · 前端登记了一个后端永不推送、前端自己也不派发的 action → 死登记，看代码以为
    功能在、其实永远不会触发。

2026-12-03 对抗审计 D：这三件事此前都没有守卫——把 `onUiAction('open_file')` 或
`onStreamKind('download')` 删掉，只有一处字符串断言会红，其余全绿。

做法（两边都是 AST；不导入任何后端模块、不跑任何应用代码）：

  后端  扫 src/**/*.py 里 `_broadcast_to_ai(…)` 实参中的 action / kind 字面量。
        「信封函数」自动识别——函数体里广播的变量，它的 action 键取自本函数的形参
        （doc_store.push_ui / wait_for 是 `d["action"] = action`，ai_browser._ui 是
        `d = {"action": action}`），再去收它们调用点的那个字符串实参。模块限定调用
        经 import 别名表解析（`from . import doc_store as st` → st.push_ui）。
  前端  模块图分析器的 `uiHandlers`：onUiAction / onUiRequest / onStreamKind 的名字，
        与前端自己经 dispatchUi({action}) 发出的 action。

判不了的推送（action 是运行期拼的、实参是别处构造的）单独列出并且**不许有**——
契约守卫的价值就在「全覆盖」，留一个「判不了」等于留一个洞。唯一的例外是
`dict(rec, kind="download", …)` 这种已知键是字面量、其余键来自形参的流式广播
（下载记录），记进 opaque 给人看，不拦。

变异自检在沙箱副本上做（src/ 的 .py 与 web/ 拷进工程内 .temp），不碰真实源码。
"""
import ast
import glob
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)
import js_graph  # noqa: E402

needs_node = pytest.mark.skipif(not js_graph.available(), reason="本机没有 node（前端名单靠分析器）")
BROADCAST = "_broadcast_to_ai"
UI_ACTION = "ui_action"


# =====================================================================
# 后端：AST 扫描（只读源码）
# =====================================================================

def _leaf(func):
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def _str(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _items(expr):
    """Dict 字面量 / dict(…) 调用的 (键, 值) 对；位置实参与 **展开记作 ('**', 值)。不是则 None。"""
    if isinstance(expr, ast.Dict):
        return [(_str(k) if k is not None else "**", v) for k, v in zip(expr.keys, expr.values)]
    if isinstance(expr, ast.Call) and _leaf(expr.func) == "dict":
        return [("**", a) for a in expr.args] + [(kw.arg or "**", kw.value) for kw in expr.keywords]
    return None


def _is_fn(node):
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))


def _params(fn):
    return [a.arg for a in fn.args.posonlyargs + fn.args.args]


def _mod_path(path, root):
    rel = os.path.relpath(path, root).replace(os.sep, ".")
    return rel[:-3]


def _envelopes(trees, root):
    """信封函数：函数体里 `_broadcast_to_ai(x)`，而 x 的 action 键取自本函数的某个形参。

    返回 {(模块, 函数名): {"param": 形参名, "pos": 它是第几个位置参数, "var": 承载 action 的变量}}。"""
    out = {}
    for path, tree in trees.items():
        for fn in ast.walk(tree):
            if not _is_fn(fn):
                continue
            bcast = {c.args[0].id for c in ast.walk(fn) if isinstance(c, ast.Call)
                     and _leaf(c.func) == BROADCAST and c.args and isinstance(c.args[0], ast.Name)}
            if not bcast:
                continue
            params = _params(fn)
            found = None
            for node in ast.walk(fn):
                if not isinstance(node, ast.Assign):
                    continue
                # 形态一：x = {"action": <形参>} / x = dict(action=<形参>)，x 随后被广播
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id in bcast:
                        for key, val in _items(node.value) or ():
                            if key == "action" and isinstance(val, ast.Name) and val.id in params:
                                found = (val.id, t.id)
                # 形态二：x["action"] = <形参>
                if isinstance(node.value, ast.Name):
                    for t in node.targets:
                        if (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id in bcast
                                and _str(t.slice) == "action" and node.value.id in params):
                            found = (node.value.id, t.value.id)
            if found:
                out[(_mod_path(path, root), fn.name)] = {
                    "param": found[0], "pos": params.index(found[0]), "var": found[1]}
    return out


def _aliases(tree, mod):
    """模块的 {本地名: 完整限定名}。相对导入按当前模块所在的包上溯。"""
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.asname:
                    out[a.asname] = a.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                pkg = ".".join(mod.split(".")[:-node.level])
                base = pkg + "." + node.module if node.module else pkg
            else:
                base = node.module or ""
            for a in node.names:
                out[a.asname or a.name] = (base + "." + a.name) if base else a.name
    return out


def _consts(tree):
    """模块级 `NAME = "字符串"`。"""
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            v = _str(node.value)
            if v is not None:
                out[node.targets[0].id] = v
    return out


class _Scan(ast.NodeVisitor):
    def __init__(self, path, tree, envelopes, root):
        self.root = root
        self.mod = _mod_path(path, root)
        self.rel = os.path.relpath(path, root).replace(os.sep, "/")
        self.aliases = _aliases(tree, self.mod)
        self.consts = _consts(tree)
        self.env = envelopes
        self.env_names = {k[1] for k in envelopes}      # 已知信封函数的函数名（不带模块）
        self.stack = []            # [(函数节点, {本层赋值的变量: 表达式})]
        self.actions = {}          # action → ["file:line", …]
        self.kinds = {}            # kind → ["file:line", …]
        self.unresolved = []       # ["file:line 说明", …]
        self.opaque = []           # ["file:line 说明", …]
        self.pushes = 0            # 识别出的推送调用数（空转自检用）

    # -- 作用域：知道当前在哪个函数里、局部变量最近被赋成了什么 --
    def visit_FunctionDef(self, fn):
        assigns = {}
        for node in fn.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                assigns[node.targets[0].id] = node.value
        self.stack.append((fn, assigns))
        self.generic_visit(fn)
        self.stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def _lookup(self, name):
        for _fn, assigns in reversed(self.stack):
            if name in assigns:
                return assigns[name]
        return None

    def _loc(self, node):
        return "%s:%d" % (self.rel, node.lineno)

    def visit_Call(self, call):
        leaf = _leaf(call.func)
        target = None
        if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
            m = self.aliases.get(call.func.value.id)
            if m and (m, leaf) in self.env:
                target = ("envelope", (m, leaf))
            elif not m and leaf in self.env_names and call.args and _str(call.args[0]) is not None:
                # 长得像一条指令的 `x.push_ui("name", …)`，却解析不出 x 是哪个模块——不许静默跳过。
                # （threading.Condition.wait_for(lambda…) 这类同名的第一个实参不是字符串，不算）
                self.unresolved.append("%s 调了 %s.%s(…) 但解析不出 %s 是哪个模块——这条推送没被核对"
                                       % (self._loc(call), call.func.value.id, leaf, call.func.value.id))
                return self.generic_visit(call)
        elif isinstance(call.func, ast.Name):
            if leaf == BROADCAST or (self.aliases.get(leaf) or "").endswith("." + BROADCAST):
                target = ("raw", None)
            else:
                full = self.aliases.get(leaf, "")
                if "." in full and tuple(full.rsplit(".", 1)) in self.env:
                    target = ("envelope", tuple(full.rsplit(".", 1)))   # from x import push_ui
                elif (self.mod, leaf) in self.env:
                    target = ("envelope", (self.mod, leaf))             # 同模块裸调用
        if target is None:
            return self.generic_visit(call)
        self.pushes += 1
        if target[0] == "envelope":
            spec = self.env[target[1]]
            pos = spec["pos"]
            arg = call.args[pos] if len(call.args) > pos else next(
                (k.value for k in call.keywords if k.arg == spec["param"]), None)
            name = _str(arg) if arg is not None else None
            if name is None and isinstance(arg, ast.Name):
                name = self.consts.get(arg.id)
            if name:
                self.actions.setdefault(name, []).append(self._loc(call))
            else:
                self.unresolved.append("%s 信封函数 %s 的 action 不是字符串字面量" % (self._loc(call), target[1][1]))
            return self.generic_visit(call)

        # 直接广播
        expr = call.args[0] if call.args else None
        cur = self.stack[-1][0] if self.stack else None
        spec = self.env.get((self.mod, cur.name)) if cur is not None else None
        if spec and isinstance(expr, ast.Name) and expr.id == spec["var"]:
            return self.generic_visit(call)          # 信封函数定义内部的广播：由它的调用点代表
        self._raw(expr, call, 0)
        self.generic_visit(call)

    def _raw(self, expr, call, depth):
        loc = self._loc(call)
        pairs = _items(expr)
        if pairs is None:
            if isinstance(expr, ast.Name) and depth < 8:
                src = self._lookup(expr.id)
                if src is None:
                    self.unresolved.append("%s 广播的变量 %s 在本函数里找不到赋值" % (loc, expr.id))
                else:
                    self._raw(src, call, depth + 1)
            else:
                self.unresolved.append("%s 广播的实参静态判不了（%s）" % (loc, type(expr).__name__))
            return
        action = kind = None
        for key, val in pairs:
            if key in ("action", "kind"):
                v = _str(val) or (self.consts.get(val.id) if isinstance(val, ast.Name) else None)
                if v is None:
                    self.unresolved.append("%s 广播的 %s 不是字符串字面量" % (loc, key))
                elif key == "action":
                    action = v
                else:
                    kind = v
        for key, val in pairs:
            if key != "**":
                continue
            src = self._lookup(val.id) if isinstance(val, ast.Name) else None
            if src is not None and _items(src) is not None:      # dict(x, …) 的 x 是本函数拼的字面量
                for k2, v2 in _items(src):
                    if k2 == "action" and action is None:
                        action = _str(v2)
                    if k2 == "kind" and kind is None:
                        kind = _str(v2)
            elif action is not None or kind is not None:
                self.opaque.append("%s 其余键来自 %s（已知 kind=%s action=%s）"
                                   % (loc, getattr(val, "id", type(val).__name__), kind, action))
            else:
                self.unresolved.append("%s 整条广播都来自 %s，静态判不了"
                                       % (loc, getattr(val, "id", type(val).__name__)))
        if action:
            self.actions.setdefault(action, []).append(loc)
        if kind and kind != UI_ACTION:
            self.kinds.setdefault(kind, []).append(loc)


def scan_backend(root=None):
    """扫一个工程根的 src/（不传 = 本工程），返回后端的推送契约。只读源码，不导入任何模块。"""
    root = root or ROOT
    trees, errors = {}, []
    for p in sorted(glob.glob(os.path.join(root, "src", "**", "*.py"), recursive=True)):
        try:
            with open(p, encoding="utf-8-sig") as f:      # 有的文件带 BOM（core/version.py、net/proxy.py）
                trees[p] = ast.parse(f.read(), filename=p)
        except (SyntaxError, UnicodeDecodeError, ValueError) as e:
            errors.append("%s: %s" % (os.path.relpath(p, root).replace(os.sep, "/"), e))
    env = _envelopes(trees, root)
    out = {"actions": {}, "kinds": {}, "unresolved": [], "opaque": [], "pushes": 0, "parse_errors": errors,
           "files": len(trees), "envelopes": sorted("%s.%s" % k for k in env)}
    for p, tree in trees.items():
        s = _Scan(p, tree, env, root)
        s.visit(tree)
        out["pushes"] += s.pushes
        out["unresolved"] += s.unresolved
        out["opaque"] += s.opaque
        for k in ("actions", "kinds"):
            for name, locs in getattr(s, k).items():
                out[k].setdefault(name, []).extend(locs)
    return out


# =====================================================================
# 契约判定（纯函数：沙箱里扫出来的也能调）
# =====================================================================

K_MISSING_ACTION = "后端推了、前端没人登记的 action"
K_MISSING_KIND = "后端推了、前端没人登记的 kind"
K_DEAD_ACTION = "前端登记了、但后端从不推送的 action"
K_DEAD_KIND = "前端登记了、但后端从不推送的 kind"
K_ORPHAN_INTERNAL = "前端 dispatchUi 发了、但没人登记的 action"
K_UNRESOLVED = "静态判不了的推送"


def problems(be, fe):
    """返回 {问题类别: 明细}；空字典 = 契约成立。"""
    out = {}
    miss = sorted(set(be["actions"]) - set(fe["action"]) - set(fe["request"]))
    if miss:
        out[K_MISSING_ACTION] = {m: be["actions"][m] for m in miss}
    missk = sorted(set(be["kinds"]) - set(fe["kind"]))
    if missk:
        out[K_MISSING_KIND] = {k: be["kinds"][k] for k in missk}
    dead = sorted((set(fe["action"]) | set(fe["request"])) - set(be["actions"]) - set(fe["internal"]))
    if dead:
        out[K_DEAD_ACTION] = dead
    deadk = sorted(set(fe["kind"]) - set(be["kinds"]))
    if deadk:
        out[K_DEAD_KIND] = deadk
    orphan = sorted(set(fe["internal"]) - set(fe["action"]))
    if orphan:
        out[K_ORPHAN_INTERNAL] = orphan
    if be["unresolved"]:
        out[K_UNRESOLVED] = be["unresolved"]
    if be.get("parse_errors"):
        out["解析不了的后端源码文件（里面的推送等于没查）"] = be["parse_errors"]
    return out


def contract(root=None):
    return scan_backend(root), js_graph.analyze(str(root) if root is not None else None)["uiHandlers"]


# =====================================================================
# 守卫
# =====================================================================

@needs_node
def test_scan_is_not_empty():
    """空转自检：两边都要扫出实质内容才下结论（扫描根搬走 / 解析坏了会得到两个空集、
    「契约成立」）。"""
    be, fe = contract()
    assert be["files"] >= 60, "src 下只解析出 %d 个 .py" % be["files"]
    assert be["pushes"] >= 20 and len(be["actions"]) >= 6, be
    assert {"push_ui", "wait_for", "_ui"} <= {e.rsplit(".", 1)[1] for e in be["envelopes"]}, be["envelopes"]
    assert len(fe["action"]) >= 5 and len(fe["request"]) >= 3 and len(fe["kind"]) >= 1, fe
    assert fe["internal"], "前端经 dispatchUi 发的 action 一个都没扫到"


@needs_node
def test_every_backend_push_has_a_frontend_handler():
    be, fe = contract()
    p = problems(be, fe)
    assert not p, json_dump(p)
    assert be["files"] >= 60 and not be["parse_errors"], (be["files"], be["parse_errors"])
    assert be["opaque"] and all("kind=download" in x for x in be["opaque"]), be["opaque"]   # 下载记录：已知例外


def json_dump(p):
    import json
    return json.dumps(p, ensure_ascii=False, indent=1)


@pytest.fixture
def sandbox(tmp_path):
    """src/ 的 .py 与 web/ 的副本（不拷密钥文件 _fcpk_key.py——扫描用不到）。"""
    def only_py(d, names):
        return [n for n in names if not (os.path.isdir(os.path.join(d, n)) or n.endswith(".py"))
                or n == "_fcpk_key.py"]
    shutil.copytree(os.path.join(ROOT, "src"), tmp_path / "src", ignore=only_py)
    shutil.copytree(os.path.join(ROOT, "web", "js"), tmp_path / "web" / "js")
    shutil.copy2(os.path.join(ROOT, "web", "index.html"), tmp_path / "web" / "index.html")
    return tmp_path


def _append(p, code):
    with open(p, "a", encoding="utf-8") as f:
        f.write("\n\n" + code + "\n")


def _drop_line(p, line):
    src = p.read_text(encoding="utf-8")
    assert src.count(line + "\n") == 1, "%s 里找不到（或找到多处）要删的那一行 %r" % (p, line)
    p.write_text(src.replace(line + "\n", "", 1), encoding="utf-8")


@needs_node
def test_mutation_contract_breaks_are_reported(sandbox):
    """把契约往每个方向各打破一次，判定都必须点名（2026-12-03 对抗审计 D：删掉
    onUiAction('open_file') / onStreamKind('download') 原来没有任何守卫会红）。"""
    be, fe = contract(sandbox)
    assert problems(be, fe) == {}, json_dump(problems(be, fe))        # 对照：副本本身契约成立

    # —— 后端侧 ——
    _append(sandbox / "src" / "net" / "downloads.py", "\n".join([
        '_broadcast_to_ai({"kind": "ui_action", "action": "open_nobody"})',
        '_broadcast_to_ai(dict(rec, kind="toast", event="x"))',
        '_broadcast_to_ai({"kind": "ui_action", "action": "open_" + name})',
        'st.push_ui("pushed_unresolved", {})',          # 这个模块里没有 st 别名：不许静默跳过
    ]))
    _append(sandbox / "src" / "doc" / "doc_api.py", 'st.push_ui("pushed_nobody", {})')
    be, fe = contract(sandbox)
    p = problems(be, fe)
    assert list(p.get(K_MISSING_ACTION, {})) == ["open_nobody", "pushed_nobody"], json_dump(p)
    assert list(p.get(K_MISSING_KIND, {})) == ["toast"], json_dump(p)
    unresolved = p.get(K_UNRESOLVED, [])
    assert any("action 不是字符串字面量" in x for x in unresolved), json_dump(p)
    assert any("st.push_ui" in x and "解析不出" in x for x in unresolved), json_dump(p)
    assert "pushed_unresolved" not in be["actions"], "解析不出模块的调用被当成了已核对：%r" % be["actions"]

    # —— 前端侧 ——
    _drop_line(sandbox / "web" / "js" / "editor" / "editor.js",
               "onUiAction('open_file', (it) => openFileSmart(it.path, 'auto'));")
    _drop_line(sandbox / "web" / "js" / "net" / "downloads.js",
               "onStreamKind('download', (it) => { if (DL) DL.onEvent(it); });")
    _append(sandbox / "web" / "js" / "core" / "a11y.js",
            "import { onUiAction } from './sense.js';\nonUiAction('nobody_sends_this', () => {});")
    be, fe = contract(sandbox)
    p = problems(be, fe)
    assert "open_file" in p.get(K_MISSING_ACTION, {}), json_dump(p)
    assert list(p.get(K_MISSING_KIND, {})) == ["download", "toast"], json_dump(p)
    assert "nobody_sends_this" in p.get(K_DEAD_ACTION, []), json_dump(p)
