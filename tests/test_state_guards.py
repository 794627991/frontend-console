# -*- coding: utf-8 -*-
"""状态层的静态守卫（只扫 web/js，不含 vendor）。

① 带区间头的增量帧（fromSeq / toSeq）只许交给 web/js/core/seqstate.js 判「落不落」：区间衔接、
   序号严格前进、断档转为不可信——这三样各写各的就是花屏与重复累加的来源。判据：fromSeq 或
   toSeq 的同一语句片段内出现比较运算符。
② 会话投影仓库（web/js/harness/v4store.js）的强制重对齐只走 realign()：别处不许置标志、不许
   调它私有的重连。判据：旧的标志名 _forceSnapshot 不许再出现；._scheduleReconnect( 只许出现在
   仓库自己里。
③ 异步回来时认「这一趟是不是已经过期」只走 web/js/core/guard.js：别处不许自己维护「最新一次
   的号」。判据：一个标识符被自增（取号），名字像号（最后一个词段以 seq / gen / epoch / token /
   ticket / lseq 结尾），并且同一个文件里有严格相等比较的那一行出现过它（回来认过期）。

三条都是「直接匹配原文、不做语法分析、宁多报」：注释与字符串里写到的也算，写注释换个说法即可。
"""
import os
import re
import sys

from tests.helpers import fe_scan

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 扫描器空转的对照：web/js 下有一百多个模块，突然少到下限以下说明路径搬走了——那时
# 「没有手写判定」不是结论
MIN_FILES = 100
SEQSTATE_HOME = "js/core/seqstate.js"
# 运算符长的在前；前面紧挨等号的 > 是箭头函数、不算；「同一语句片段」以分号与换行为界，且
# 相距不超过 12 个字符
_CMP = r"(?:!==|===|!=|==|<=|>=|<|(?<!=)>)"
RANGE_FRAME = re.compile(
    r"\b(?:fromSeq|toSeq)\b(?=[^;\n]{0,12}?" + _CMP + ")|" + _CMP + r"[^;\n]{0,12}?\b(?:fromSeq|toSeq)\b")
V4STORE_HOME = "js/harness/v4store.js"
OLD_FLAG = re.compile(r"\b_forceSnapshot\b")
PRIVATE_RECONNECT = re.compile(r"\._scheduleReconnect\s*\(")
HOW_TO_FIX_RANGE = ("带区间头的增量帧交给 core/seqstate.js：cur.advance(fromSeq, toSeq, apply) 判衔接、"
                    "重复与断档；快照 cur.land(toSeq)；重订阅带不带水位看 cur.resumable()")
HOW_TO_FIX_REALIGN = "强制重对齐走仓库的 realign()：不置标志、不调私有的重连"
GUARD_HOME = "js/core/guard.js"
# 取号的几种写法：++X / X++ / X += n / X = (X || 0) + n / X = ++X / X = X + n
_IDENT = r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*"
TICKET_INCR = tuple(re.compile(p) for p in (
    r"\+\+\s*(" + _IDENT + r")",
    r"(" + _IDENT + r")\s*\+\+",
    r"(" + _IDENT + r")\s*\+=\s*\d+",
    r"(" + _IDENT + r")\s*=\s*\(\s*\1\s*\|\|\s*0\s*\)\s*\+\s*\d+",
    r"(" + _IDENT + r")\s*=\s*\+\+\s*\1(?![\w$])",
    r"(" + _IDENT + r")\s*=\s*\1\s*\+\s*\d+",
))
TICKET_SUFFIX = ("seq", "gen", "epoch", "token", "ticket", "lseq")
_WORD_IN_LINE = re.compile(r"(?<![\w$.])(" + _IDENT + r")(?![\w$])")
HOW_TO_FIX_TICKET = ("异步回来认过期走 core/guard.js：发起前 const mine = g.claim()，回来 if (!g.live(mine)) return；"
                     "宿主会销毁的建 guard(tabSignal(conn))")
# 自己维护「最新一次的号」的存量，按文件登记处数，只许减少（改到哪换哪）。这里登记的不是
# 「可以照着写的写法」。扫描器认不出的四种写法不在这个数里：拿定时器句柄当号、按路径分键的号、
# 拿 Symbol 当凭据、比较放在后端做的号
HAND_TICKET_LEFT = {
    "js/core/backend-log.js": 4,
    "js/doc/view/core.js": 1,
    "js/doc/view/harness-pane.js": 1,
    "js/editor/editor.js": 1,
    "js/editor/file-tree.js": 1,
    "js/editor/log-viewer.js": 6,
    "js/editor/nav.js": 5,
    "js/editor/tree-search.js": 1,
    "js/harness/chatctl.js": 1,
    "js/harness/readonly.js": 4,
    "js/harness/registry.js": 1,
    "js/harness/sessions.js": 1,
    "js/harness/teampanel.js": 2,
    "js/net/web-panel.js": 1,
    "js/sys/settings.js": 1,
    "js/vcs/vcs-panel.js": 10,
}


def _scan(root, pattern, home=None):
    """({相对路径: [(行号, 片段)]}, 扫到的文件数)。home 是这个写法唯一许出现的地方。"""
    found = {}
    files = fe_scan.files(root)
    for path in files:
        src = fe_scan.read(path)
        hits = []
        for m in pattern.finditer(src):
            hits.append((fe_scan.lineno(src, m.start()), src[m.start():m.start() + 90].split("\n")[0].strip()))
        if hits:
            found[fe_scan.rel(path, root)] = hits
    return found, len(files)


def scan_range_frame(root):
    """同生命周期守卫的口径：自己比较区间头的那些语句（公共件自己豁免）。"""
    found, n = _scan(root, RANGE_FRAME)
    found.pop(SEQSTATE_HOME, None)
    return found, n


def scan_realign(root):
    """同上：旧标志名的任何出现，与仓库之外对私有重连的调用。"""
    flag, n = _scan(root, OLD_FLAG)
    call, n2 = _scan(root, PRIVATE_RECONNECT)
    assert n == n2, "同一棵目录树数出了两个文件数（%d / %d）——扫描器坏了" % (n, n2)
    call.pop(V4STORE_HOME, None)                    # 仓库自己调它，不算
    return {p: sorted(flag.get(p, []) + call.get(p, [])) for p in sorted(set(flag) | set(call))}, n


def _named_like_ticket(name):
    """名字像不像号：点号后那一段的某个词段（驼峰分词）以 seq / gen 等结尾。
    _edOutlineGen → gen、_ro.dgen → dgen、rseq → rseq、_seqA → seq。"""
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]*|[a-z0-9]+", name.split(".")[-1])
    return any(w.lower().endswith(TICKET_SUFFIX) for w in words)


def scan_hand_ticket(root):
    """同上：自己取号的那些语句（公共件自己豁免）。"""
    found = {}
    files = fe_scan.files(root)
    for path in files:
        lines = fe_scan.read(path).split("\n")
        compared = set()                            # 严格相等比较那一行里出现过的名字（按点号后一段）
        for line in lines:
            if "!==" not in line and "===" not in line:
                continue
            for m in _WORD_IN_LINE.finditer(line):
                compared.add(m.group(1).split(".")[-1])
        hits = []
        for no, line in enumerate(lines, 1):
            if "++" not in line and "+=" not in line and "+ 1" not in line:
                continue
            names = set()
            for rx in TICKET_INCR:
                for m in rx.finditer(line):
                    names.add(m.group(1))
            hits.extend((no, line.strip()[:90]) for name in sorted(names)
                        if name.split(".")[-1] in compared and _named_like_ticket(name))
        if hits:
            found[fe_scan.rel(path, root)] = hits
    found.pop(GUARD_HOME, None)
    return found, len(files)


def _scan_all():
    """三个扫描各扫一遍，每个都先确认不是空转；返回 (自己比较区间头的, 绕过 realign 的, 自己取号的)。"""
    out = []
    for scan in (scan_range_frame, scan_realign, scan_hand_ticket):
        found, n = scan(ROOT)
        assert n >= MIN_FILES, (
            "扫描器空转：%s 在 web/js 下只数到 %d 个文件（应不少于 %d）——路径搬走了还是解析坏了？"
            % (scan.__name__, n, MIN_FILES))
        out.append(found)
    return tuple(out)


def _fmt(d):
    return "\n".join("  %s：%s" % (p, "、".join("第 %d 行 %s" % (ln, text) for ln, text in v))
                     for p, v in sorted(d.items()))


# ---- 守卫本体 ----

def test_range_frames_go_through_seqstate():
    ranged = _scan_all()[0]
    assert not ranged, ("这些地方自己比较了增量帧的区间头（fromSeq / toSeq）——衔接、重复、断档的判定"
                        "各写各的：\n%s\n%s" % (_fmt(ranged), HOW_TO_FIX_RANGE))


def test_v4_store_realign_goes_through_method():
    bypass = _scan_all()[1]
    assert not bypass, ("这些地方绕过了仓库的 realign()：置已经删掉的旧标志、或者调它私有的重连：\n%s\n%s"
                        % (_fmt(bypass), HOW_TO_FIX_REALIGN))


def test_stale_tickets_live_in_core():
    hand = _scan_all()[2]
    extra = {p: v for p, v in hand.items() if len(v) > HAND_TICKET_LEFT.get(p, 0)}
    assert not extra, ("这些地方自己维护「最新一次的号」来丢弃过期的异步结果——取号、比较、作废各写各的，\n"
                       "漏一处就是「切得快一点显示的还是上一份」：\n%s\n%s" % (_fmt(extra), HOW_TO_FIX_TICKET))
    loose = {p: (left, len(hand.get(p, []))) for p, left in HAND_TICKET_LEFT.items()
             if left > len(hand.get(p, []))}
    assert not loose, ("手写代次号的存量比登记的少了——把 HAND_TICKET_LEFT 收紧到现状（%s），"
                       "别留着宽松的额度" % loose)


# ---- 变异自检：扫描器在沙箱样本上「该报的报、不该报的不报」 ----

def _put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _lines(found):
    return {k: [ln for ln, _ in v] for k, v in found.items()}


def test_range_frame_scan_reads_comparisons_only(tmp_path):
    _put(tmp_path / "web" / "js" / "a.js", '''
const ok1 = cur.advance(f.fromSeq, f.toSeq, apply);
cur.land(f.toSeq);
const fromSeq = f.fromSeq;
cur.advance(f.fromSeq, f.toSeq, () => { apply(); });   // 不报：=> 不是比较
if (f.fromSeq !== seq) return;          // 该报
if (!(f.toSeq > seq)) return;           // 该报
if (seq === f.fromSeq) return;          // 该报
if (n <= f.toSeq) return;               // 该报：带属性前缀
// fromSeq === seq 才落                   // 该报：注释里写到的也算
const s = 'toSeq > x';                  // 该报：字符串里的也算
''')
    _put(tmp_path / "web" / "js" / "core" / "seqstate.js", "if (fromSeq !== seq) return 'gap';\n")
    _put(tmp_path / "web" / "js" / "vendor" / "lib.js", "if (fromSeq !== seq) return;\n")
    p = tmp_path / "web" / "js" / "bom.js"
    _put(p, "if (toSeq < seq) return;\n")
    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())                     # 带 BOM 的照扫
    found, n = scan_range_frame(str(tmp_path))
    assert n == 3, "vendor 不扫"
    assert _lines(found) == {"js/a.js": [6, 7, 8, 9, 10, 11], "js/bom.js": [1]}
    assert "js/core/seqstate.js" not in found


def test_realign_scan_catches_flag_and_private_call(tmp_path):
    _put(tmp_path / "web" / "js" / "a.js",
         "store._forceSnapshot = true;\n"
         "self.store._scheduleReconnect();\n"
         "self.store.realign();\n")
    _put(tmp_path / "web" / "js" / "harness" / "v4store.js",
         "V4Store.prototype.realign = function () {\n  this._cur.distrust();\n  this._scheduleReconnect();\n};\n"
         "// 旧写法是 this._forceSnapshot = true\n")
    found, n = scan_realign(str(tmp_path))
    assert n == 2
    assert _lines(found) == {"js/a.js": [1, 2], "js/harness/v4store.js": [5]}, \
        "仓库自己调私有重连不算；旧标志名在哪里出现都算"


def test_hand_ticket_scan_reads_increments_and_comparisons(tmp_path):
    _put(tmp_path / "web" / "js" / "a.js", '''let n = 0;
n++;                                     // 不报：名字不像号
const a = ++_seqA;                       // 该报
if (_seqA !== a) return;
_b.seq = (_b.seq || 0) + 1;              // 该报：同一个属性经不同的变量访问也认得出
if ((_b.seq || 0) === 1) return;
this._token = ++this._token;             // 该报（同一行同一名字只算一处）
const t = this._token; if (t !== this._token) return;
const g = (c._x.gen = (c._x.gen || 0) + 1);   // 该报
if (c._x.gen !== g) return;
_old = _old + 1;                         // 不报：名字不像号
if (_old === 3) return;
const c2 = ++_cacheGen;                  // 不报：只有取号，没有拿它做严格比较
''')
    _put(tmp_path / "web" / "js" / "core" / "guard.js", "let cur = 0; const c = ++cur;\nif (c === cur) {}\n")
    _put(tmp_path / "web" / "js" / "vendor" / "lib.js", "let _s = 0;\nconst my = ++_s;\nif (my !== _s) return;\n")
    found, n = scan_hand_ticket(str(tmp_path))
    assert n == 2, "vendor 不扫"
    assert _lines(found) == {"js/a.js": [3, 5, 7, 9]}
    assert "js/core/guard.js" not in found


def test_loose_ticket_baseline_goes_red(tmp_path, monkeypatch):
    """对照：登记的存量额度比实际宽松——守卫要红并提示收紧，别留着额度让人往回加。"""
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    monkeypatch.setattr(mod, "MIN_FILES", 0)
    monkeypatch.setattr(mod, "HAND_TICKET_LEFT", {"js/a.js": 2})
    _put(tmp_path / "web" / "js" / "a.js", "const my = ++_sSeq;\nif (my !== _sSeq) return;\n")
    try:
        test_stale_tickets_live_in_core()
    except AssertionError as e:
        assert "收紧到现状" in str(e) and "{'js/a.js': (2, 1)}" in str(e)
    else:
        raise AssertionError("登记的额度比实际宽松，守卫没报")


def test_scan_is_empty_goes_red(tmp_path, monkeypatch):
    """空转对照：web/js 搬走后「没扫到」不是结论。三个扫描器挨个验——只留一个真的去扫空目录，
    其余垫上「文件数够」的假结果；_scan_all 必须因为留下的那一个而红。"""
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    scans = (scan_range_frame, scan_realign, scan_hand_ticket)
    for alone in scans:
        for real in scans:                           # 上一轮垫过假的，先都恢复成真的
            monkeypatch.setattr(mod, real.__name__, real)
        for other in scans:
            if other is not alone:
                monkeypatch.setattr(mod, other.__name__, lambda root: ({}, MIN_FILES))
        try:
            _scan_all()
        except AssertionError as e:
            assert alone.__name__ in str(e), "红是因为别的扫描器：%s" % e
        else:
            raise AssertionError("%s 扫了空目录却通过了" % alone.__name__)


def test_guards_go_red_in_a_sandbox(tmp_path, monkeypatch):
    """对照：沙箱里放一处自己比较区间头的语句、一处绕过 realign 的调用、一处自己取号的写法，三条
    守卫本体都要红；改掉之后绿回来；公共件自己与仓库自己里的不算。"""
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    monkeypatch.setattr(mod, "MIN_FILES", 0)
    monkeypatch.setattr(mod, "HAND_TICKET_LEFT", {})
    js = tmp_path / "web" / "js"
    _put(js / "core" / "seqstate.js", "if (fromSeq !== seq) return 'gap';\n")
    _put(js / "core" / "guard.js", "let cur = 0; const c = ++cur;\nif (c === cur) {}\n")
    _put(js / "harness" / "v4store.js", "V4Store.prototype.realign = function () { this._scheduleReconnect(); };\n")
    _put(js / "ok.js", "const r = cur.advance(f.fromSeq, f.toSeq, apply);\nstore.realign();\n")
    test_range_frames_go_through_seqstate()          # 原样：三条都绿
    test_v4_store_realign_goes_through_method()
    test_stale_tickets_live_in_core()

    _put(js / "r1.js", "if (f.fromSeq !== this.seq) return;\n")
    try:
        test_range_frames_go_through_seqstate()
    except AssertionError as e:
        assert "自己比较了增量帧的区间头" in str(e) and "js/r1.js" in str(e)
    else:
        raise AssertionError("自己比较区间头没被报出来")
    _put(js / "r1.js", "const r = cur.advance(f.fromSeq, f.toSeq, apply);\n")
    test_range_frames_go_through_seqstate()          # 改掉：绿回来

    _put(js / "u1.js", "store._forceSnapshot = true;\nstore._scheduleReconnect();\n")
    try:
        test_v4_store_realign_goes_through_method()
    except AssertionError as e:
        assert "绕过了仓库的 realign()" in str(e) and "js/u1.js" in str(e)
    else:
        raise AssertionError("绕过 realign 没被报出来")
    _put(js / "u1.js", "store.realign();\n")
    test_v4_store_realign_goes_through_method()

    _put(js / "t1.js", "async function go() { const my = ++_sSeq; await fetch('/x'); if (my !== _sSeq) return; }\n")
    try:
        test_stale_tickets_live_in_core()
    except AssertionError as e:
        assert "自己维护「最新一次的号」" in str(e) and "js/t1.js" in str(e)
    else:
        raise AssertionError("手写代次号没被报出来")
    _put(js / "t1.js", "async function go() { const my = g.claim(); await fetch('/x'); if (!g.live(my)) return; }\n")
    test_stale_tickets_live_in_core()                # 改掉：绿回来
