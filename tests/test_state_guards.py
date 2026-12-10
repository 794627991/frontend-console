# -*- coding: utf-8 -*-
"""状态层的静态守卫（只扫 web/js，不含 vendor）。

① 带区间头的增量帧（fromSeq / toSeq）只许交给 web/js/core/seqstate.js 判「落不落」：区间衔接、
   序号严格前进、断档转为不可信——这三样各写各的就是花屏与重复累加的来源。判据：fromSeq 或
   toSeq 的同一语句片段内出现比较运算符。
② 会话投影仓库（web/js/harness/v4store.js）的强制重对齐只走 realign()：别处不许置标志、不许
   调它私有的重连。判据：旧的标志名 _forceSnapshot 不许再出现；._scheduleReconnect( 只许出现在
   仓库自己里。

两条都是「直接匹配原文、不做语法分析、宁多报」：注释与字符串里写到的也算，写注释换个说法即可。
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


def _scan_all():
    """两个扫描各扫一遍，每个都先确认不是空转；返回 (自己比较区间头的, 绕过 realign 的)。"""
    out = []
    for scan in (scan_range_frame, scan_realign):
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
    ranged, _ = _scan_all()
    assert not ranged, ("这些地方自己比较了增量帧的区间头（fromSeq / toSeq）——衔接、重复、断档的判定"
                        "各写各的：\n%s\n%s" % (_fmt(ranged), HOW_TO_FIX_RANGE))


def test_v4_store_realign_goes_through_method():
    _, bypass = _scan_all()
    assert not bypass, ("这些地方绕过了仓库的 realign()：置已经删掉的旧标志、或者调它私有的重连：\n%s\n%s"
                        % (_fmt(bypass), HOW_TO_FIX_REALIGN))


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


def test_scan_is_empty_goes_red(tmp_path, monkeypatch):
    """空转对照：web/js 搬走后「没扫到」不是结论。两个扫描器挨个验——只留一个真的去扫空目录，
    其余垫上「文件数够」的假结果；_scan_all 必须因为留下的那一个而红。"""
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    scans = (scan_range_frame, scan_realign)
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
    """对照：沙箱里放一处自己比较区间头的语句、一处绕过 realign 的调用，两条守卫本体都要红；
    改掉之后绿回来；公共件自己与仓库自己里的不算。"""
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    monkeypatch.setattr(mod, "MIN_FILES", 0)
    js = tmp_path / "web" / "js"
    _put(js / "core" / "seqstate.js", "if (fromSeq !== seq) return 'gap';\n")
    _put(js / "harness" / "v4store.js", "V4Store.prototype.realign = function () { this._scheduleReconnect(); };\n")
    _put(js / "ok.js", "const r = cur.advance(f.fromSeq, f.toSeq, apply);\nstore.realign();\n")
    test_range_frames_go_through_seqstate()          # 原样：两条都绿
    test_v4_store_realign_goes_through_method()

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
