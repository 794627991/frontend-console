# -*- coding: utf-8 -*-
"""生命周期三条写法的静态守卫（只扫 web/js，不含 vendor）。

① 拖动一律走公共拖动器（web/js/core/drag.js 的 dragable），不许手写「按下置标志、
   document / window 上挂 move」。手写的每处各管各的：漏掉失焦兜底，Alt+Tab 之后光标与
   文字选择就锁死；漏掉合帧，拖一下重排几十次。判据：document 或 window 上挂
   mousemove / pointermove / touchmove。
② 不许给原生的 setTimeout / setInterval 传销毁信号。这个运行环境里它们不认 signal（隔离的
   Electron 里实测：写成第二个参数的对象、第三个参数、delay 不写，作废之后定时器都照跑）——
   写上去看着像随宿主消失，其实不会停。挂在标签页上的定时器走 web/js/core/timers.js 的
   interval / timeout；监听不受这条限制（addEventListener 原生认 signal）。
③ 标签连接出册只走 web/js/core/tabs.js 的 removeConn：它先通知（各域登记的清理 + 作废
   销毁信号）再出册。连接表是各处都拿得到的对象，谁都能自己 delete——漏了通知的那一次，
   就是监听与定时器跟着一个已经不在表里的连接继续活下去。
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = {"vendor", "node_modules", "__pycache__"}
# 扫描器空转的对照：web/js 下有一百多个模块，突然少到下限以下说明路径搬走了——那时
# 「没有手写拖动」不是结论
MIN_FILES = 100
DRAG_OWNED_BY = "js/core/drag.js"        # 拖动器自己就是在 document 上挂 move 的那一个
# 还在手写的拖动，按文件登记处数，只许减少。这里登记的不是「可以照着写的写法」，是
# 没法验证所以不动的存量：
#   core/win-controls.js：旧 pywebview 窗控形态的拖标题栏移窗、拖窗缘缩窗。那个形态的
#   后端窗体与窗控路由已经摘除，这两段是跟着旧壳留下的残留；替换它们既没有能验证的环境，
#   也换不来任何运行时的好处。要不要把这段旧形态整体清掉是砍功能的决定，得用户拍板
HAND_ROLLED_LEFT = {"js/core/win-controls.js": 2}
MOVE_ON_GLOBAL = re.compile(
    r"\b(?:document|window)\.addEventListener\(\s*['\"](?:mousemove|pointermove|touchmove)['\"]")
NATIVE_TIMER = re.compile(r"\bset(?:Timeout|Interval)\(")
# 出册的两种写法都算；注释里写了这句也算——守卫不做语法分析，宁多报，写注释换个说法即可
UNREGISTER = re.compile(r"\bdelete\s+connections\s*\[|Reflect\.deleteProperty\(\s*connections\b")
UNREGISTER_HOME = "js/core/tabs.js"
HOW_TO_FIX_DRAG = ("分隔条、浮动面板的拖动走 core/drag.js 的 dragable（纵向分隔条直接用 "
                   "core/splitter.js 的 vSplitter）")
HOW_TO_FIX_TIMER = ("随宿主消失的定时器走 core/timers.js 的 interval(fn, ms, signal) / "
                    "timeout(fn, ms, signal)；浏览器原生的定时器不认 signal")
HOW_TO_FIX_UNREGISTER = "标签连接出册走 core/tabs.js 的 removeConn(conn)：出册之前一定通知过"


def _files(root):
    base = os.path.join(root, "web", "js")
    out = []
    for dp, dns, fns in os.walk(base):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not d.startswith("."))
        for fn in sorted(fns):
            if fn.endswith(".js"):
                out.append(os.path.join(dp, fn))
    return out


def _rel(path, root):
    return os.path.relpath(path, os.path.join(root, "web")).replace("\\", "/")


def _read(path):
    with open(path, encoding="utf-8-sig") as f:      # 带 BOM 的文件照读
        return f.read()


def _lineno(src, pos):
    return src.count("\n", 0, pos) + 1


def _call_args(src, start):
    """从左括号处取到配对的右括号之间的文本；字符串与注释里的括号不算。取不到返回 None。"""
    i = start
    depth = 0
    n = len(src)
    while i < n:
        c = src[i]
        if c in "'\"`":                              # 字符串 / 模板：跳到收尾（不处理 ${} 里嵌套的复杂情况）
            i += 1
            while i < n and src[i] != c:
                i += 2 if src[i] == "\\" else 1
            i += 1                                   # 收尾的那个引号
        elif src.startswith("//", i):
            i = src.find("\n", i)
            if i < 0:
                return None
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            if j < 0:
                return None
            i = j + 2
        elif c == "(":
            depth += 1
            i += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return src[start + 1:i - 1]
            i += 1
        else:
            i += 1
    return None


def scan_drag(root):
    """({相对路径: [(行号, 片段)]}, 扫到的文件数)——只读扫描，不改任何文件。"""
    found = {}
    files = _files(root)
    for path in files:
        rel = _rel(path, root)
        if rel == DRAG_OWNED_BY:
            continue
        src = _read(path)
        hits = []
        for m in MOVE_ON_GLOBAL.finditer(src):
            hits.append((_lineno(src, m.start()), src[m.start():m.start() + 100].split("\n")[0]))
        if hits:
            found[rel] = hits
    return found, len(files)


def _top_args(args):
    """把实参文本按最外层的逗号切开；括号 / 花括号 / 方括号里的逗号、字符串里的逗号不算。
    返回的每一段已去注释、字符串换成空串——之后只看代码。"""
    out, cur, depth, i, n = [], [], 0, 0, len(args)
    while i < n:
        c = args[i]
        if c in "'\"`":
            i += 1
            while i < n and args[i] != c:
                i += 2 if args[i] == "\\" else 1
            i += 1                                   # 收尾的那个引号
            cur.append("''")
            continue
        if args.startswith("//", i):
            i = args.find("\n", i)
            i = n if i < 0 else i
            cur.append(" ")
            continue
        if args.startswith("/*", i):
            j = args.find("*/", i + 2)
            i = n if j < 0 else j + 2
            cur.append(" ")
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            out.append("".join(cur))
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    out.append("".join(cur))
    return out


def _is_callback(code):
    """这一段实参是不是回调函数（function / 箭头函数）：它里面出现的 signal 是回调自己的事，
    不是传给定时器的。箭头的判定只认最外层的 =>——对象字面量里的 => 不算。"""
    if re.match(r"\s*(?:async\s+)?function\b", code):
        return True
    depth, i = 0, 0
    while i < len(code):
        c = code[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif depth == 0 and code.startswith("=>", i):
            return True
        i += 1
    return False


def _signal_in_timer_args(args):
    """原生定时器的实参里有没有「销毁信号」：只看最外层、且不是回调的那几段。"""
    for seg in _top_args(args):
        if _is_callback(seg):
            continue
        if re.search("signal", seg, re.I):
            return True
    return False


def scan_timer_signal(root):
    """同 scan_drag 的口径：原生 setTimeout / setInterval 的参数里带销毁信号的那些调用。"""
    found = {}
    files = _files(root)
    for path in files:
        src = _read(path)
        hits = []
        for m in NATIVE_TIMER.finditer(src):
            args = _call_args(src, m.end() - 1)
            if args is None:
                raise AssertionError("守卫读不懂这个调用，不能跳过（否则它不设防）："
                                     "%s 第 %d 行" % (path, _lineno(src, m.start())))
            if _signal_in_timer_args(args):
                hits.append((_lineno(src, m.start()), src[m.start():m.start() + 90].split("\n")[0]))
        if hits:
            found[_rel(path, root)] = hits
    return found, len(files)


def scan_unregister(root):
    """同 scan_drag 的口径：自己把标签连接从连接表里删掉的那些地方。"""
    found = {}
    files = _files(root)
    for path in files:
        src = _read(path)
        hits = []
        for m in UNREGISTER.finditer(src):
            hits.append((_lineno(src, m.start()), src[m.start():m.start() + 90].split("\n")[0]))
        if hits:
            found[_rel(path, root)] = hits
    return found, len(files)


def _fmt(d):
    return "\n".join("  %s：%s" % (p, "、".join("第 %d 行" % ln for ln, _ in v))
                     for p, v in sorted(d.items()))


def _scan_all():
    drag, n1 = scan_drag(ROOT)
    timers, n2 = scan_timer_signal(ROOT)
    found, n3 = scan_unregister(ROOT)
    for n in (n1, n2, n3):
        assert n >= MIN_FILES, (
            "扫描器空转：web/js 下只数到 %d 个文件（应不少于 %d）——路径搬走了还是解析坏了？"
            % (n, MIN_FILES))
    return drag, timers, found


# ---- 守卫本体 ----

def test_no_hand_rolled_drag():
    drag, _, _ = _scan_all()
    extra = {p: v for p, v in drag.items() if len(v) > HAND_ROLLED_LEFT.get(p, 0)}
    assert not extra, ("这些地方手写了拖动（document / window 上挂 move）：%s\n%s"
                       % (_fmt(extra), HOW_TO_FIX_DRAG))
    loose = {p: (left, len(drag.get(p, []))) for p, left in HAND_ROLLED_LEFT.items()
             if left > len(drag.get(p, []))}
    assert not loose, ("手写拖动的存量比登记的少了——把 HAND_ROLLED_LEFT 收紧到现状（%s），"
                      "别留着宽松的额度" % loose)


def test_no_signal_on_native_timers():
    _, timers, _ = _scan_all()
    assert not timers, ("这些原生定时器带了销毁信号——这个运行环境里它们不认 signal，"
                        "信号作废之后照跑：%s\n%s" % (_fmt(timers), HOW_TO_FIX_TIMER))


def test_conns_leave_through_remove_conn():
    _, _, found = _scan_all()
    stray = {p: v for p, v in found.items() if p != UNREGISTER_HOME}
    assert not stray, ("这些地方自己把标签连接从连接表里删掉了——出册之前没有人通知："
                      "%s\n%s" % (_fmt(stray), HOW_TO_FIX_UNREGISTER))
    home = found.get(UNREGISTER_HOME, [])
    assert len(home) == 1, ("出册的口子只有 removeConn 一个；%s 里现在有 %d 处删除连接表的语句"
                            % (UNREGISTER_HOME, len(home)))


# ---- 变异自检：扫描器在沙箱样本上「该报的报、不该报的不报」 ----

def _put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _lines(found):
    return {k: [ln for ln, _ in v] for k, v in found.items()}


def test_drag_scan_catches_move_on_global_and_spares_the_rest(tmp_path):
    _put(tmp_path / "web" / "js" / "a.js",
         "document.addEventListener('mousemove', onMove);\n"
         "document.addEventListener(\"pointermove\", onMove);\n"
         "window.addEventListener('pointermove', onMove);\n"
         "document.addEventListener('touchmove', onMove);\n")
    _put(tmp_path / "web" / "js" / "d" / "b.js", "el.addEventListener('mousemove', onMove);\n"
         "document.addEventListener('mouseup', onUp);\n"
         "document.addEventListener('mousedown', onDown);\n")
    _put(tmp_path / "web" / "js" / "core" / "drag.js",
         "document.addEventListener('pointermove', onMove);\n")       # 拖动器自己
    _put(tmp_path / "web" / "js" / "vendor" / "lib.js",
         "document.addEventListener('mousemove', onMove);\n")
    p = tmp_path / "web" / "js" / "bom.js"
    _put(p, "window.addEventListener('mousemove', onMove);\n")
    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())                     # 带 BOM 的照扫
    found, n = scan_drag(str(tmp_path))
    assert n == 4, "vendor 与依赖目录不扫"
    assert _lines(found) == {"js/a.js": [1, 2, 3, 4], "js/bom.js": [1]}
    assert "js/d/b.js" not in found and "js/vendor/lib.js" not in found
    assert "js/core/drag.js" not in found


def test_timer_scan_reads_across_lines_and_spares_comments_and_strings(tmp_path):
    _put(tmp_path / "web" / "js" / "a.js", '''
const a = setInterval(tick, { delay: 1000, signal });         // 该报
const b = setTimeout(fn, 1000, { signal: tabSignal(conn) });  // 该报
const c = setTimeout(fn, {                                   // 该报：跨行
  delay: ms,
  signal,
});
const d = setInterval(tick, 1000);                            // 不报
const e = interval(tick, 1000, signal);                       // 不报：走公共的
const f = el.addEventListener('x', fn, { signal });            // 不报：监听原生认
const g = setTimeout(fn, 1000); // signal 只是出现在注释里      // 不报
const h = setTimeout(function () { return "signal"; }, 10);   // 不报：字符串里
const i = setTimeout(fn, 0);
const j = setTimeout(() => {          // 不报：signal 是回调体里自己的变量（core/timers.js 就是这个形态）
  if (signal) signal.removeEventListener('abort', stop);
  fn();
}, ms);
const k = setTimeout(() => { use(signal); }, ms, { signal });   // 该报：回调里有一处不算，选项里另传了才算
const l = setTimeout(fn, { onDone: () => {}, signal });          // 该报：对象字面量里的 => 不是回调段
const m = setTimeout(fn, 1000, tabSignal(conn));                 // 该报：信号当第三个参数传（同样不生效）
''')
    found, _ = scan_timer_signal(str(tmp_path))
    assert _lines(found) == {"js/a.js": [2, 3, 4, 18, 19, 20]}


def test_timer_scan_refuses_to_skip_what_it_cannot_read(tmp_path):
    _put(tmp_path / "web" / "js" / "bad.js", "setTimeout(fn, (1, {\n")
    try:
        scan_timer_signal(str(tmp_path))
    except AssertionError as e:
        assert "不能跳过" in str(e)
    else:
        raise AssertionError("读不懂的调用被静默跳过了")


def test_unregister_scan_catches_both_spellings(tmp_path):
    _put(tmp_path / "web" / "js" / "a.js",
         "delete connections[pid];\n"
         "Reflect.deleteProperty(connections, pid);\n"
         "const ok = removeConn(conn);\n"
         "delete other[pid];\n")
    _put(tmp_path / "web" / "js" / "core" / "tabs.js", "function removeConn(conn) {\n  delete connections[conn.portId];\n}\n")
    found, n = scan_unregister(str(tmp_path))
    assert n == 2
    assert _lines(found) == {"js/a.js": [1, 2], "js/core/tabs.js": [2]}


def test_scan_is_empty_goes_red(tmp_path, monkeypatch):
    """空转对照：web/js 搬走后「没扫到手写拖动」不是结论。"""
    monkeypatch.setattr(sys.modules[__name__], "ROOT", str(tmp_path))
    try:
        _scan_all()
    except AssertionError as e:
        assert "扫描器空转" in str(e)
    else:
        raise AssertionError("扫描器空转却通过了")


def test_guards_go_red_in_a_sandbox(tmp_path, monkeypatch):
    """对照：沙箱里放一处手写拖动、一处带信号的原生定时器、一处自己出册，三条守卫本体都要红。"""
    monkeypatch.setattr(sys.modules[__name__], "ROOT", str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "MIN_FILES", 0)
    monkeypatch.setattr(sys.modules[__name__], "HAND_ROLLED_LEFT", {})
    js = tmp_path / "web" / "js"
    _put(js / "core" / "tabs.js", "function removeConn(conn) {\n  delete connections[conn.portId];\n}\n")
    _put(js / "ok.js", "const a = interval(tick, 1000, signal);\n")
    test_no_hand_rolled_drag()                      # 原样：三条都绿
    test_no_signal_on_native_timers()
    test_conns_leave_through_remove_conn()

    _put(js / "drag1.js", "document.addEventListener('mousemove', onMove);\n")
    try:
        test_no_hand_rolled_drag()
    except AssertionError as e:
        assert "手写了拖动" in str(e) and "js/drag1.js" in str(e)
    else:
        raise AssertionError("手写拖动没被报出来")
    _put(js / "drag1.js", "const a = 1;\n")
    test_no_hand_rolled_drag()                      # 改掉：绿回来

    _put(js / "t1.js", "const t = setInterval(tick, { delay: 1000, signal });\n")
    try:
        test_no_signal_on_native_timers()
    except AssertionError as e:
        assert "不认 signal" in str(e) and "js/t1.js" in str(e)
    else:
        raise AssertionError("带信号的原生定时器没被报出来")
    _put(js / "t1.js", "const t = interval(tick, 1000, signal);\n")

    _put(js / "u1.js", "delete connections[pid];\n")
    try:
        test_conns_leave_through_remove_conn()
    except AssertionError as e:
        assert "出册之前没有人通知" in str(e) and "js/u1.js" in str(e)
    else:
        raise AssertionError("自己出册没被报出来")
    _put(js / "u1.js", "removeConn(conn);\n")
    # 口子那边多出一处也算：出册只许是 removeConn 里的那一句
    _put(js / "core" / "tabs.js",
         "function removeConn(conn) {\n  delete connections[conn.portId];\n}\n"
         "function dropAll() { delete connections['x']; }\n")
    try:
        test_conns_leave_through_remove_conn()
    except AssertionError as e:
        assert "口子只有 removeConn 一个" in str(e)
    else:
        raise AssertionError("口子那边多出的删除语句没被报出来")


def test_registered_leftovers_may_only_shrink(tmp_path, monkeypatch):
    """存量清单：登记过的文件里处数不许涨；降下去了清单必须跟着收紧。"""
    monkeypatch.setattr(sys.modules[__name__], "ROOT", str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "MIN_FILES", 0)
    _put(tmp_path / "web" / "js" / "old.js",
         "window.addEventListener('mousemove', a);\nwindow.addEventListener('mousemove', b);\n")
    monkeypatch.setattr(sys.modules[__name__], "HAND_ROLLED_LEFT", {"js/old.js": 2})
    test_no_hand_rolled_drag()                      # 正好等于登记的：绿
    _put(tmp_path / "web" / "js" / "old.js",
         "window.addEventListener('mousemove', a);\nwindow.addEventListener('mousemove', b);\n"
         "window.addEventListener('mousemove', c);\n")
    try:
        test_no_hand_rolled_drag()
    except AssertionError as e:
        assert "js/old.js" in str(e), "登记过的文件里多出一处，必须报"
    else:
        raise AssertionError("登记过的文件里多写了拖动却通过了")
    _put(tmp_path / "web" / "js" / "old.js", "window.addEventListener('mousemove', a);\n")
    try:
        test_no_hand_rolled_drag()
    except AssertionError as e:
        assert "收紧" in str(e)
    else:
        raise AssertionError("存量降下去了，清单却留着宽松的额度")
