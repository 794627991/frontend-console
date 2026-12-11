# -*- coding: utf-8 -*-
"""生命周期五条写法的静态守卫（只扫 web/js，不含 vendor）。

① 拖动一律走公共拖动器（web/js/core/drag.js 的 dragable），不许手写「按下置标志、挂 move」。
   手写的每处各管各的：漏掉失焦兜底，Alt+Tab 之后光标与文字选择就锁死；漏掉合帧，拖一下
   重排几十次。判据：挂 mousemove / pointermove / touchmove 的地方——不认接收者，裸调用
   （模块里等于挂在 window 上）与挂在某个元素上的都算。
② 不许给原生的 setTimeout / setInterval 传销毁信号。这个运行环境里它们不认 signal（隔离的
   Electron 里实测：写成第二个参数的对象、第三个参数、delay 不写，作废之后定时器都照跑）——
   写上去看着像随宿主消失，其实不会停。挂在标签页上的定时器走 web/js/core/timers.js 的
   interval / timeout；监听不受这条限制（addEventListener 原生认 signal）。
③ 标签连接出册只走 web/js/core/tabs.js 的 removeConn：它先通知（各域登记的清理 + 作废
   销毁信号）再出册。连接表是各处都拿得到的对象，谁都能自己 delete——漏了通知的那一次，
   就是监听与定时器跟着一个已经不在表里的连接继续活下去。
④ 原生的周期定时器（setInterval）只许出现在 web/js/core/timers.js：周期性向后端要数据走
   web/js/core/poll.js 的 poller（可见才发、在途不叠、过期的那一拍不作数、随销毁信号停），
   不发请求的界面计时走 timers.js 的 interval。各处自己写 setInterval 的，在途保护、
   可见性、销毁清理全凭各处自己记得——关一次开一次就多挂一份。
⑤ 原生的一帧回调（requestAnimationFrame）只许出现在两个公共件里：web/js/core/raf.js（等帧）
   与 web/js/core/drag.js（拖动器自己的合帧）。浏览器的一帧回调不认销毁信号，排下去就一定
   会在某个渲染帧里执行，标签页关了也照跑；窗口在后台时帧不发，排着的能挂到回前台才跑。
   「下一帧再做」走 raf(fn, signal) / rafSlot(fn, signal)，挂在标签页上的带上 tabSignal(conn)。
"""
import os
import re
import sys

from tests.helpers import fe_scan

# 列模块、读文件、算行号的口径与其他守卫共用一份（tests/helpers/fe_scan.py）
_files, _rel, _read, _lineno = fe_scan.files, fe_scan.rel, fe_scan.read, fe_scan.lineno

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 扫描器空转的对照：web/js 下有一百多个模块，突然少到下限以下说明路径搬走了——那时
# 「没有手写拖动」不是结论
MIN_FILES = 100
# 拖动器自己就是在 document 上挂 move 的那一个：按处数钉死（它同时只有一次拖动在进行），多一处即红
DRAG_MOVE_HOMES = {"js/core/drag.js": 1}
# 手写拖动的存量清单，按文件登记处数，只许减少。登记的这两处都是「按下置标志 + 元素上挂 move +
# 指针捕获」：迁到 dragable 要在真实界面上拖过才算数（合成事件测不了指针捕获），还没迁——
#   js/harness/main.js      排队条目的拖动排序
#   js/editor/hex-viewer.js 十六进制画布上按住拖选
# 再有手写拖动不许进这张表，改用 dragable
HAND_ROLLED_LEFT = {"js/editor/hex-viewer.js": 1, "js/harness/main.js": 1}
# 不认接收者：带 document. / window. 前缀的、裸调用的、挂在某个元素上的，只要事件名是 move 就算。
# 注释与字符串里写到的也算（宁多报，写注释换个说法即可）
MOVE_LISTENER = re.compile(r"\baddEventListener\s*\(\s*['\"](?:mousemove|pointermove|touchmove)['\"]")
NATIVE_TIMER = re.compile(r"\bset(?:Timeout|Interval)\(")
# 出册的两种写法都算；注释里写了这句也算——守卫不做语法分析，宁多报，写注释换个说法即可
UNREGISTER = re.compile(r"\bdelete\s+connections\s*\[|Reflect\.deleteProperty\(\s*connections\b")
UNREGISTER_HOME = "js/core/tabs.js"
NATIVE_INTERVAL = re.compile(r"\bsetInterval\s*\(")
# 周期定时器的公共件只有 timers.js 的 interval 这一处用原生 setInterval（poller 是拿
# setTimeout 自己排下一拍的）；别的文件一律不许新写
INTERVAL_HOME = "js/core/timers.js"
# 还在自己用原生周期定时器的，按文件登记处数，只许减少（改到哪换哪）。这里登记的不是
# 「可以照着写的写法」：其中向后端发请求的该换成 poller，不发请求的该换成 timers.js 的 interval
NATIVE_INTERVAL_LEFT = {
    "js/core/backend-log.js": 1,
    "js/core/tabs.js": 1,
    "js/core/util.js": 2,
    "js/doc/office-viewer.js": 1,
    "js/doc/view/core.js": 1,
    "js/editor/editor.js": 1,
    "js/editor/nav.js": 3,
    "js/harness/fx.js": 3,
    "js/harness/groups.js": 3,
    "js/harness/histcache.js": 1,
    "js/harness/main.js": 1,
    "js/harness/mcp-pop.js": 1,
    "js/harness/readonly.js": 1,
    "js/harness/relay.js": 1,
    "js/harness/sessions.js": 1,
    "js/harness/shell.js": 1,
    "js/harness/subpane.js": 1,
    "js/harness/teampanel.js": 2,
    "js/harness/tools.js": 2,
    "js/harness/v4bridge.js": 3,
    "js/harness/v4store.js": 1,
    "js/init.js": 4,
    "js/lanzi/bot-button.js": 1,
    "js/lanzi/loads-tip.js": 1,
    "js/lanzi/panel.js": 1,
    "js/net/downloads.js": 1,
    "js/net/proxy-panel.js": 1,
    "js/net/tftp.js": 4,
    "js/net/web-panel.js": 3,
    "js/res/resources.js": 3,
    "js/sys/settings.js": 1,
    "js/sys/updater-ui.js": 2,
    "js/term/terminal-core.js": 1,
    "js/vcs/vcs-panel.js": 1,
}
HOW_TO_FIX_DRAG = ("分隔条、浮动面板的拖动走 core/drag.js 的 dragable（纵向分隔条直接用 "
                   "core/splitter.js 的 vSplitter）；自绘滚动条的拇指走 core/scroll-thumb.js")
HOW_TO_FIX_TIMER = ("随宿主消失的定时器走 core/timers.js 的 interval(fn, ms, signal) / "
                    "timeout(fn, ms, signal)；浏览器原生的定时器不认 signal")
HOW_TO_FIX_UNREGISTER = "标签连接出册走 core/tabs.js 的 removeConn(conn)：出册之前一定通知过"
HOW_TO_FIX_INTERVAL = ("周期性向后端要数据走 core/poll.js 的 poller(fn, { ms, signal, … })；"
                       "不发请求的界面计时走 core/timers.js 的 interval(fn, ms, signal)")
# 一帧回调的两个公共件，各许几处原生排帧：raf.js 是 raf 的首排、隔帧的重排、槽的排；drag.js
# 是拖动器的合帧（它松手时要当场撤销并补上最后一下，不经过 raf.js）
NATIVE_RAF = re.compile(r"\brequestAnimationFrame\s*\(")
RAF_HOMES = {"js/core/raf.js": 3, "js/core/drag.js": 1}
# 还在自己排原生帧的，按文件登记处数，只许减少（改到哪换哪）。这里登记的不是「可以照着写
# 的写法」：挂在标签页连接上的该换成 raf / rafSlot 并带上 tabSignal(conn)；常驻面板的换成
# 不带信号的 raf / rafSlot。注释与字符串里写到的也算（宁多报，写注释换个说法即可）
NATIVE_RAF_LEFT = {
    "js/core/tabs.js": 1,
    "js/doc/office-viewer.js": 2,
    "js/doc/view/core.js": 2,
    "js/editor/file-tree.js": 1,
    "js/editor/hex-diff.js": 1,
    "js/harness/ai-browser.js": 1,
    "js/harness/chatctl.js": 1,
    "js/harness/hist.js": 2,
    "js/harness/input-fx.js": 2,
    "js/harness/main.js": 14,
    "js/harness/panel.js": 2,
    "js/harness/sessions.js": 1,
    "js/harness/subpane.js": 1,
    "js/harness/teampanel.js": 3,
    "js/harness/v4bridge.js": 3,
    "js/net/tftp.js": 3,
    "js/net/web-panel.js": 5,
    "js/sys/updater-ui.js": 1,
    "js/term/replay.js": 3,
    "js/term/search.js": 1,
    "js/term/terminal-core.js": 1,
    "js/tools/bit-calc.js": 1,
}
HOW_TO_FIX_RAF = ("「下一帧再做」走 core/raf.js 的 raf(fn, signal, frames) / rafSlot(fn, signal)，"
                  "挂在标签页上的带上 tabSignal(conn)；浏览器原生的一帧回调不认销毁信号")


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
    """({相对路径: [(行号, 片段)]}, 扫到的文件数)——只读扫描，不改任何文件。公共件也照扫：
    它里面的处数由守卫本体钉死。"""
    found = {}
    files = _files(root)
    for path in files:
        src = _read(path)
        hits = []
        for m in MOVE_LISTENER.finditer(src):
            hits.append((_lineno(src, m.start()), src[m.start():m.start() + 100].split("\n")[0]))
        if hits:
            found[_rel(path, root)] = hits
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


def scan_native_interval(root):
    """同 scan_drag 的口径：原生 setInterval 的调用，注释与字符串里写到的也算。不做语法分析：
    试着「只留代码」再数的话，数的人得先会读 JS——正则字面量里的引号会让它错位，后面整段
    代码被当成字符串跳过，真调用就漏了（宁可多报，不能漏报）。"""
    found = {}
    files = _files(root)
    for path in files:
        src = _read(path)
        hits = []
        for m in NATIVE_INTERVAL.finditer(src):
            hits.append((_lineno(src, m.start()), src[m.start():m.start() + 90].split("\n")[0].strip()))
        if hits:
            found[_rel(path, root)] = hits
    return found, len(files)


def scan_native_raf(root):
    """同 scan_drag 的口径：原生一帧回调（requestAnimationFrame）的调用，注释与字符串里写到的也算。"""
    found = {}
    files = _files(root)
    for path in files:
        src = _read(path)
        hits = []
        for m in NATIVE_RAF.finditer(src):
            hits.append((_lineno(src, m.start()), src[m.start():m.start() + 90].split("\n")[0].strip()))
        if hits:
            found[_rel(path, root)] = hits
    return found, len(files)


def _fmt(d):
    return "\n".join("  %s：%s" % (p, "、".join("第 %d 行 %s" % (ln, text) for ln, text in v))
                     for p, v in sorted(d.items()))


def _scan_all():
    """五个扫描各扫一遍，每个都先确认不是空转；返回 (拖动, 带信号的原生定时器, 自己出册,
    原生周期定时器, 原生一帧回调)。"""
    out = []
    for scan in (scan_drag, scan_timer_signal, scan_unregister, scan_native_interval, scan_native_raf):
        found, n = scan(ROOT)
        assert n >= MIN_FILES, (
            "扫描器空转：%s 在 web/js 下只数到 %d 个文件（应不少于 %d）——路径搬走了还是解析坏了？"
            % (scan.__name__, n, MIN_FILES))
        out.append(found)
    return tuple(out)


# ---- 守卫本体 ----

def test_no_hand_rolled_drag():
    """拖动：公共件里的处数钉死，别处只剩登记过的存量。"""
    drag, _, _, _, _ = _scan_all()
    for home, want in sorted(DRAG_MOVE_HOMES.items()):
        got = len(drag.get(home, []))
        assert got == want, ("拖动的公共件 %s 里该有 %d 处挂 move，现在有 %d 处——"
                             "多出来的收进已有的那几个函数里" % (home, want, got))
    left = {p: v for p, v in drag.items() if p not in DRAG_MOVE_HOMES}
    extra = {p: v for p, v in left.items() if len(v) > HAND_ROLLED_LEFT.get(p, 0)}
    assert not extra, ("这些地方手写了拖动（自己挂 move）：\n%s\n%s"
                       % (_fmt(extra), HOW_TO_FIX_DRAG))
    loose = {p: (n, len(left.get(p, []))) for p, n in HAND_ROLLED_LEFT.items()
             if n > len(left.get(p, []))}
    assert not loose, ("手写拖动的存量比登记的少了——把 HAND_ROLLED_LEFT 收紧到现状（%s），"
                      "别留着宽松的额度" % loose)


def test_no_signal_on_native_timers():
    _, timers, _, _, _ = _scan_all()
    assert not timers, ("这些原生定时器带了销毁信号——这个运行环境里它们不认 signal，"
                        "信号作废之后照跑：\n%s\n%s" % (_fmt(timers), HOW_TO_FIX_TIMER))


def test_conns_leave_through_remove_conn():
    _, _, found, _, _ = _scan_all()
    stray = {p: v for p, v in found.items() if p != UNREGISTER_HOME}
    assert not stray, ("这些地方自己把标签连接从连接表里删掉了——出册之前没有人通知："
                      "\n%s\n%s" % (_fmt(stray), HOW_TO_FIX_UNREGISTER))
    home = found.get(UNREGISTER_HOME, [])
    assert len(home) == 1, ("出册的口子只有 removeConn 一个；%s 里现在有 %d 处删除连接表的语句"
                            % (UNREGISTER_HOME, len(home)))


def test_periodic_timers_live_in_core():
    """原生周期定时器：公共件里一处，别处只剩登记过的存量。"""
    _, _, _, native, _ = _scan_all()
    home = len(native.get(INTERVAL_HOME, []))
    assert home == 1, ("周期定时器的公共件只有 %s 里的一处用原生 setInterval，现在那里有 %d 处——"
                       "多出来的搬进 poller 或 interval" % (INTERVAL_HOME, home))
    left = {p: v for p, v in native.items() if p != INTERVAL_HOME}
    extra = {p: v for p, v in left.items() if len(v) > NATIVE_INTERVAL_LEFT.get(p, 0)}
    assert not extra, ("这些地方自己用了原生周期定时器（setInterval）：\n%s\n%s"
                       % (_fmt(extra), HOW_TO_FIX_INTERVAL))
    loose = {p: (n, len(left.get(p, []))) for p, n in NATIVE_INTERVAL_LEFT.items()
             if n > len(left.get(p, []))}
    assert not loose, ("原生周期定时器的存量比登记的少了——把 NATIVE_INTERVAL_LEFT 收紧到现状（%s），"
                      "别留着宽松的额度" % loose)


def test_frame_callbacks_live_in_core():
    """原生一帧回调：只在两个公共件里，别处只剩登记过的存量。"""
    _, _, _, _, native = _scan_all()
    for home, want in sorted(RAF_HOMES.items()):
        got = len(native.get(home, []))
        assert got == want, ("一帧回调的公共件 %s 里该有 %d 处原生排帧，现在有 %d 处——"
                             "多出来的收进已有的那几个函数里" % (home, want, got))
    left = {p: v for p, v in native.items() if p not in RAF_HOMES}
    extra = {p: v for p, v in left.items() if len(v) > NATIVE_RAF_LEFT.get(p, 0)}
    assert not extra, ("这些地方自己排了原生的一帧回调（requestAnimationFrame）：\n%s\n%s"
                       % (_fmt(extra), HOW_TO_FIX_RAF))
    loose = {p: (n, len(left.get(p, []))) for p, n in NATIVE_RAF_LEFT.items()
             if n > len(left.get(p, []))}
    assert not loose, ("原生一帧回调的存量比登记的少了——把 NATIVE_RAF_LEFT 收紧到现状（%s），"
                      "别留着宽松的额度" % loose)


# ---- 变异自检：扫描器在沙箱样本上「该报的报、不该报的不报」 ----

def _put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _lines(found):
    return {k: [ln for ln, _ in v] for k, v in found.items()}


def test_drag_scan_reads_every_spelling(tmp_path):
    """挂 move 的几种写法都要认：带前缀的、括号前有空格的、裸调用的、挂在元素上的。只认带前缀的
    那两种的话，自绘滚动条的拇指拖动（裸调用，等于挂在 window 上）就漏在守卫外面。"""
    _put(tmp_path / "web" / "js" / "a.js", '''
document.addEventListener('mousemove', onMove);          // 该报：挂在 document 上
window.addEventListener ("pointermove", onMove);         // 该报：括号前有空格
globalThis.addEventListener('touchmove', onMove);        // 该报：同一个的第三种写法
addEventListener('mousemove', onMove);                   // 该报：裸调用，模块里等于挂在 window 上
sb.addEventListener('pointermove', onMove);              // 该报：挂在元素上的同样各管各的收场
// 以前这里是 el.addEventListener('touchmove', onMove)   // 该报：注释里写到的也算
const s = "addEventListener('mousemove', f)";            // 该报：字符串里的也算（宁多报）
const a = document.addEventListener('mouseup', onUp);    // 不报：只有 move 归这条管
const b = document.addEventListener('mousedown', onDown);
const c = el.addEventListener('pointerdown', onDown);
const d = el.addEventListener('pointercancel', onCancel);
const e = el.addEventListener('mousemoveend', x);        // 不报：别的事件名
const f = el.removeEventListener('mousemove', onMove);    // 不报：摘监听不算
''')
    _put(tmp_path / "web" / "js" / "core" / "drag.js",
         "document.addEventListener('pointermove', onMove);\n")       # 公共件也照扫
    _put(tmp_path / "web" / "js" / "vendor" / "lib.js",
         "document.addEventListener('mousemove', onMove);\n")
    p = tmp_path / "web" / "js" / "bom.js"
    _put(p, "addEventListener('pointermove', onMove);\n")
    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())                     # 带 BOM 的照扫
    found, n = scan_drag(str(tmp_path))
    assert n == 3, "vendor 与依赖目录不扫"
    assert _lines(found) == {"js/a.js": [2, 3, 4, 5, 6, 7, 8], "js/bom.js": [1], "js/core/drag.js": [1]}
    assert "js/vendor/lib.js" not in found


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
    """空转对照：web/js 搬走后「没扫到」不是结论。五个扫描器挨个验——只留一个真的去扫空目录，
    其余垫上「文件数够」的假结果；_scan_all 必须因为留下的那一个而红。"""
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    scans = (scan_drag, scan_timer_signal, scan_unregister, scan_native_interval, scan_native_raf)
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
    """对照：沙箱里放一处手写拖动、一处带信号的原生定时器、一处自己出册，三条守卫本体都要红。"""
    monkeypatch.setattr(sys.modules[__name__], "ROOT", str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "MIN_FILES", 0)
    monkeypatch.setattr(sys.modules[__name__], "HAND_ROLLED_LEFT", {})
    js = tmp_path / "web" / "js"
    _put(js / "core" / "drag.js", "document.addEventListener('pointermove', onMove);\n")   # 公共件里的一处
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

    _put(js / "thumb.js", "addEventListener('mousemove', move);\n")     # 不带接收者：自绘滚动条拇指原来的写法
    try:
        test_no_hand_rolled_drag()
    except AssertionError as e:
        assert "手写了拖动" in str(e) and "js/thumb.js" in str(e)
    else:
        raise AssertionError("裸调用（等于挂在 window 上）的手写拖动没被报出来")
    _put(js / "thumb.js", "bindThumbDrag(el, thumb, track, {});\n")
    test_no_hand_rolled_drag()                      # 换成公共件：绿回来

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
    _put(tmp_path / "web" / "js" / "core" / "drag.js", "document.addEventListener('pointermove', onMove);\n")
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


def test_drag_guard_pins_the_public_piece(tmp_path, monkeypatch):
    """对照：往拖动公共件里再塞一处挂 move 的，守卫本体要红（它不整文件豁免，按处数钉死）；
    公共件里一处不剩、登记过的存量涨了，同样要红。"""
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    monkeypatch.setattr(mod, "MIN_FILES", 0)
    monkeypatch.setattr(mod, "HAND_ROLLED_LEFT", {"js/old.js": 1})
    js = tmp_path / "web" / "js"
    home = "document.addEventListener('pointermove', onMove);\n"
    _put(js / "core" / "drag.js", home)
    _put(js / "old.js", "queueEl.addEventListener('pointermove', onMove);\n")
    test_no_hand_rolled_drag()                      # 公共件一处、存量一处：绿

    _put(js / "core" / "drag.js", home + "addEventListener('pointermove', other);\n")
    try:
        test_no_hand_rolled_drag()
    except AssertionError as e:
        assert "拖动的公共件" in str(e) and "js/core/drag.js" in str(e), e
    else:
        raise AssertionError("拖动公共件里多出的那处没被报出来")
    _put(js / "core" / "drag.js", "const a = 1;\n")
    try:
        test_no_hand_rolled_drag()
    except AssertionError as e:
        assert "拖动的公共件" in str(e), e
    else:
        raise AssertionError("拖动公共件里一处挂 move 的都不剩了，守卫却没发现")

    _put(js / "core" / "drag.js", home)
    _put(js / "old.js", "queueEl.addEventListener('pointermove', onMove);\n"
                        "canvas.addEventListener('mousemove', onMove);\n")
    try:
        test_no_hand_rolled_drag()
    except AssertionError as e:
        assert "js/old.js" in str(e), "登记过的文件里多出一处，必须报"
    else:
        raise AssertionError("登记过的文件里多写了拖动却通过了")


def test_native_interval_scan_reads_every_spelling(tmp_path):
    _put(tmp_path / "web" / "js" / "a.js", '''
const a = setInterval(tick, 1000);             // 该报
const b = window.setInterval(tick, 1000);      // 该报：挂在 window 上的同一个
const c = globalThis.setInterval (tick, 1);    // 该报：括号前有空格
// 以前这里是 setInterval(tick, 1000)           // 该报：注释里写到的也算
/* 换掉的是 setInterval(tick, 1000) */          // 该报
const d = setInterval (tick, 1); /* setInterval(x, 1) */
const e = clearInterval(a);                    // 不报
const f = interval(tick, 1000, signal);        // 不报：走公共的
const g = poller(tick, { ms: 1000 });          // 不报
const h = setTimeout(tick, 1000);              // 不报：一次性的不归这条管
const s = 'setInterval(tick, 1)';              // 该报：字符串里的也算（宁多报）
''')
    _put(tmp_path / "web" / "js" / "vendor" / "lib.js", "setInterval(tick, 1);\n")
    p = tmp_path / "web" / "js" / "bom.js"
    _put(p, "setInterval(tick, 1);\n")
    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())                     # 带 BOM 的照扫
    found, n = scan_native_interval(str(tmp_path))
    assert n == 2, "vendor 不扫"
    assert _lines(found) == {"js/a.js": [2, 3, 4, 5, 6, 7, 7, 12], "js/bom.js": [1]}


def test_periodic_timer_guard_goes_red_in_a_sandbox(tmp_path, monkeypatch):
    """对照：沙箱里放一处原生周期定时器，守卫本体要红；换成 poller 之后绿回来。公共件里多出
    一处、登记过的存量涨了都要红，降了要提示收紧。"""
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    monkeypatch.setattr(mod, "MIN_FILES", 0)
    monkeypatch.setattr(mod, "NATIVE_INTERVAL_LEFT", {})
    js = tmp_path / "web" / "js"
    home = "export function interval(fn, ms) {\n  const t = setInterval(fn, ms);\n}\n"
    _put(js / "core" / "timers.js", home)
    _put(js / "ok.js", "const p = poller(fn, { ms: 1000, signal });\nconst t = interval(fn, 1000, signal);\n")
    test_periodic_timers_live_in_core()            # 原样：绿

    _put(js / "p1.js", "const t = setInterval(tick, 1000);\n")
    try:
        test_periodic_timers_live_in_core()
    except AssertionError as e:
        assert "原生周期定时器" in str(e) and "js/p1.js" in str(e)
    else:
        raise AssertionError("原生周期定时器没被报出来")
    _put(js / "p1.js", "const p = poller(tick, { ms: 1000, signal });\n")
    test_periodic_timers_live_in_core()            # 改掉：绿回来

    _put(js / "core" / "timers.js", home + "export function other(fn, ms) { return setInterval(fn, ms); }\n")
    try:
        test_periodic_timers_live_in_core()
    except AssertionError as e:
        assert "公共件只有" in str(e)
    else:
        raise AssertionError("公共件里多出的那处没被报出来")
    _put(js / "core" / "timers.js", home)
    test_periodic_timers_live_in_core()

    two = "const a = setInterval(a, 1);\nconst b = setInterval(b, 1);\n"
    monkeypatch.setattr(mod, "NATIVE_INTERVAL_LEFT", {"js/old.js": 2})
    _put(js / "old.js", two)
    test_periodic_timers_live_in_core()            # 正好等于登记的：绿
    _put(js / "old.js", two + "const c = setInterval(c, 1);\n")
    try:
        test_periodic_timers_live_in_core()
    except AssertionError as e:
        assert "js/old.js" in str(e), "登记过的文件里多出一处，必须报"
    else:
        raise AssertionError("登记过的文件里多写了周期定时器却通过了")
    _put(js / "old.js", "const a = setInterval(a, 1);\n")
    try:
        test_periodic_timers_live_in_core()
    except AssertionError as e:
        assert "收紧" in str(e)
    else:
        raise AssertionError("存量降下去了，清单却留着宽松的额度")
    _put(js / "old.js", "const a = 1;\n")
    try:
        test_periodic_timers_live_in_core()
    except AssertionError as e:
        assert "收紧" in str(e), "登记的文件里一处都不剩了，这条也该从清单里删掉"
    else:
        raise AssertionError("存量清零了，清单却还留着这一条")


def test_frame_scan_reads_every_spelling(tmp_path):
    _put(tmp_path / "web" / "js" / "a.js", '''
const a = requestAnimationFrame(tick);          // 该报
const b = window.requestAnimationFrame (tick);  // 该报：挂在 window 上的同一个，括号前有空格
// 以前这里是 requestAnimationFrame(tick)        // 该报：注释里写到的也算
const c = cancelAnimationFrame(a);              // 不报：撤销不归这条管
const d = raf(tick, tabSignal(conn));           // 不报：走公共的
const e = rafSlot(tick).ask();                  // 不报
const f = setTimeout(tick, 16);                 // 不报：定时器归②
const s = 'requestAnimationFrame(tick)';        // 该报：字符串里的也算（宁多报）
''')
    _put(tmp_path / "web" / "js" / "vendor" / "lib.js", "requestAnimationFrame(tick);\n")
    p = tmp_path / "web" / "js" / "bom.js"
    _put(p, "requestAnimationFrame(tick);\n")
    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())                     # 带 BOM 的照扫
    found, n = scan_native_raf(str(tmp_path))
    assert n == 2, "vendor 不扫"
    assert _lines(found) == {"js/a.js": [2, 3, 4, 9], "js/bom.js": [1]}


def test_frame_callback_guard_goes_red_in_a_sandbox(tmp_path, monkeypatch):
    """对照：沙箱里放一处原生帧回调，守卫本体要红；换成 raf 之后绿回来。两个公共件里多出一处、
    登记过的存量涨了都要红，降了要提示收紧。"""
    mod = sys.modules[__name__]
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    monkeypatch.setattr(mod, "MIN_FILES", 0)
    monkeypatch.setattr(mod, "NATIVE_RAF_LEFT", {})
    js = tmp_path / "web" / "js"
    raf_home = ("export function raf(fn) { return requestAnimationFrame(step); }\n"
                "export function step(fn) { return requestAnimationFrame(fn); }\n"
                "export function slot(fn) { return { ask() { requestAnimationFrame(fn); } }; }\n")
    drag_home = "export function dragable(h) { return requestAnimationFrame(flush); }\n"
    _put(js / "core" / "raf.js", raf_home)
    _put(js / "core" / "drag.js", drag_home)
    _put(js / "ok.js", "const a = raf(tick, tabSignal(conn));\nconst s = rafSlot(tick);\n")
    test_frame_callbacks_live_in_core()            # 原样：绿

    _put(js / "f1.js", "requestAnimationFrame(tick);\n")
    try:
        test_frame_callbacks_live_in_core()
    except AssertionError as e:
        assert "原生的一帧回调" in str(e) and "js/f1.js" in str(e)
    else:
        raise AssertionError("原生帧回调没被报出来")
    _put(js / "f1.js", "const a = raf(tick, tabSignal(conn));\n")
    test_frame_callbacks_live_in_core()            # 改掉：绿回来

    # 公共件里多出一处也算：排帧的口子只有那几个函数
    for home in ("raf.js", "drag.js"):
        base = raf_home if home == "raf.js" else drag_home
        _put(js / "core" / home, base + "export function other(fn) { return requestAnimationFrame(fn); }\n")
        try:
            test_frame_callbacks_live_in_core()
        except AssertionError as e:
            assert "js/core/" + home in str(e), "红是因为别的文件：%s" % e
        else:
            raise AssertionError("%s 里多出的那处没被报出来" % home)
        _put(js / "core" / home, base)
        test_frame_callbacks_live_in_core()

    two = "const a = requestAnimationFrame(a);\nconst b = requestAnimationFrame(b);\n"
    monkeypatch.setattr(mod, "NATIVE_RAF_LEFT", {"js/old.js": 2})
    _put(js / "old.js", two)
    test_frame_callbacks_live_in_core()            # 正好等于登记的：绿
    _put(js / "old.js", two + "const c = requestAnimationFrame(c);\n")
    try:
        test_frame_callbacks_live_in_core()
    except AssertionError as e:
        assert "js/old.js" in str(e), "登记过的文件里多出一处，必须报"
    else:
        raise AssertionError("登记过的文件里多写了帧回调却通过了")
    _put(js / "old.js", "const a = requestAnimationFrame(a);\n")
    try:
        test_frame_callbacks_live_in_core()
    except AssertionError as e:
        assert "收紧" in str(e)
    else:
        raise AssertionError("存量降下去了，清单却留着宽松的额度")
    _put(js / "old.js", "const a = 1;\n")
    try:
        test_frame_callbacks_live_in_core()
    except AssertionError as e:
        assert "收紧" in str(e), "登记的文件里一处都不剩了，这条也该从清单里删掉"
    else:
        raise AssertionError("存量清零了，清单却还留着这一条")
