# -*- coding: utf-8 -*-
r"""AI 浏览器（Flask Blueprint 路由 /api/ai_browser/*）——AI 用 CDP 操作网页时，
页面显示在 harness 会话右侧分屏里，用户看着 AI 操作。

背景（2026-11-24 用户需求）：此前 AI 用 CDP 的唯一入口是 mcp_server 的
devtools_* 五件套，而它们一律先找「工具自己的主页面」——AI 实际操作的是
前端控制台界面本身，用户看不到「AI 在控制网页」。本模块给 AI 一个**可见
的、内嵌的受控浏览器**（参考 ZCode 的 Browser Use：内嵌 <webview> + 右侧
分屏；用户拍板四项：会话右侧分屏 / devtools_* 默认目标改为 AI 浏览器 /
光标+点击涟漪+状态条 / 自动展开且收起后仍可后台运行和截图）。
**2026-11-26 用户令（最终版）**：永远不允许直接操作工具本体，任何 CDP 操作
都必须用 AI 浏览器完成——target="app" 已从工具面删除，本模块是唯一的 CDP
通道。工具界面本身就是 http://127.0.0.1:<port>/ 网页，导航过去即可操作。

链路：
  1. AI 调 browser_*（或 devtools_* 默认目标）→ MCP 进程 HTTP 打到本模块；
  2. 视图未就绪 → _broadcast_to_ai(ui_action: ai_browser_open) 让前端展开
     分屏、建 <webview>（partition=persist:fc-ai-browser）；
  3. 前端 dom-ready 后经壳 IPC 交出 webContentsId；壳用
     webContents.debugger 取该 guest 的 CDP targetId，POST /attach 登记。
     **精确映射**：9222 的 /json/list 里多个 webview 只凭「取第一个」有
     歧义（find_webtab_target 的老问题）；映射法实测一一对应；
  4. 本模块按 targetId 直连（复用 devtools_cdp.CdpSession：无状态用完即弃）
     发 Page.navigate / Input.dispatch* / Runtime.evaluate /
     Page.captureScreenshot——鼠标键盘全是真实事件，页面上看得见；
  5. 每次操作再推一条 ui_action: ai_browser_op，前端画光标/涟漪/状态条。

实测约束（Electron 45.4.1，隔离实验）：
  - 取 guest 的 webContentsId 必须等 dom-ready（did-attach 里取会抛错）；
  - 面板 display:none 时 Page.captureScreenshot 挂死不返回——前端收起用
    「近乎透明」的后台态（opacity .001，ZCode 同款手法），不隐藏；
  - targetId 在同一 guest 的多次导航间不变；guest 销毁重建才换；
  - 页面刚加载完的瞬间发鼠标事件偶发迟迟不 ack——点击前先让前端把光标
    移过去（顺带成了「看得见移过去再点」的效果），再发事件；
  - **别用 CDP Page 域的导航类命令**（Page.reload / Page.navigateToHistoryEntry）：
    guest 的框架挂在宿主页面的框架树上，端到端实测 Page.reload 把宿主页面
    （整个前端控制台界面）一起重载。后退/前进/重载一律在网页内部用
    history.back()/forward()/location.reload()。
"""
import base64
import functools
import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict, deque

from flask import Blueprint, jsonify, request

from src import app_state as _st
from src import devtools_cdp as _cdp
from src import downloads as _downloads      # 下载中心（AI 浏览器与网页标签页共用）
from src.app_state import _broadcast_to_ai
from src.devtools_cdp import CdpError, DevtoolsError

log = logging.getLogger(__name__)

ai_browser_bp = Blueprint("ai_browser", __name__)

# 前端 <webview partition>、壳 will-attach-webview 的判据、本模块——三处对齐
PARTITION = "persist:fc-ai-browser"
ATTACH_TIMEOUT = 12.0        # 等前端展开 + 建视图 + 壳上报的最长时间（秒）
_LISTEN_MAX = 200            # console / network 环形缓冲上限
_SLOW_LOAD = 20.0            # navigate 等 loadEventFired 的上限（秒）

_lock = threading.RLock()
_state = {"target_id": None, "wc_id": None, "ts": 0.0, "gen": 0}    # None = 视图未就绪
_op_lock = threading.Lock()   # 操作串行化：输入事件交错会互抢焦点


class AiBrowserError(Exception):
    """message 即给 AI 看的中文文案。"""


def _enabled():
    """总开关（config.json ai_browser_enabled，缺省开；设置面板可关）。"""
    try:
        return bool(_st._load_config().get("ai_browser_enabled", True))
    except Exception:
        return True


def _ui(action, **kw):
    """推一条 ui_action 给前端（/api/ai/stream，sense.js 分发）。"""
    d = {"kind": "ui_action", "action": action}
    d.update(kw)
    try:
        _broadcast_to_ai(d)
    except Exception:
        pass


def _target_alive(tid, port=None):
    """登记的 targetId 是否还在壳的 target 列表里（壳重启/guest 崩溃会过期）。"""
    try:
        port = port or _cdp.find_cdp()
        return any(t.get("id") == tid for t in _cdp.list_targets(port))
    except DevtoolsError:
        return False


def _ensure_target(timeout=None):
    """返回就绪的 targetId；未就绪则让前端展开并等壳上报。抛 AiBrowserError。"""
    timeout = ATTACH_TIMEOUT if timeout is None else timeout
    if not _enabled():
        raise AiBrowserError("AI 浏览器已在设置里关闭——它是**唯一**的 CDP 通道，请到设置里打开 ai_browser_enabled")
    try:
        port = _cdp.find_cdp()
    except DevtoolsError as e:
        # CDP 端口本身不通：等前端也没用，直接报（否则每次操作都空等满超时）
        raise AiBrowserError(str(e))
    with _lock:
        tid = _state["target_id"]
    if tid and _target_alive(tid, port):
        return tid
    with _lock:
        _state["target_id"] = None
    _ui("ai_browser_open")
    deadline = time.time() + timeout
    while time.time() < deadline:
        with _lock:
            tid = _state["target_id"]
        if tid:
            _wait_listen()     # 等监听线程接上这个视图（没接上就导航，早期事件会漏）
            return tid
        time.sleep(0.15)
    raise AiBrowserError("AI 浏览器视图没有及时就绪（等了 %ds）——工具窗口可能"
                         "没开着 harness 页；稍后重试" % int(timeout))


_OP_QUEUE_WAIT = 20.0      # 等前一个操作让出锁的上限（秒）；超了快速失败，不让调用方干等


def _op(fn):
    """操作端点统一包装：解析 JSON → 排队（有上限）→ 开关/就绪检查 → 串行 →
    异常转 {ok:False}。"""
    @functools.wraps(fn)
    def wrap(*a, **kw):
        d = request.get_json(force=True, silent=True)
        if not isinstance(d, dict):
            d = {}
        # 等锁有上限：调用方（MCP 进程）的 HTTP 超时是有限的，等太久会变成
        # 「调用方先放弃报失败、后端这边拿到锁后照做」。宁可快速失败让 AI 稍后重试
        if not _op_lock.acquire(timeout=_OP_QUEUE_WAIT):
            return jsonify({"ok": False,
                            "err": "前一个浏览器操作还没结束（已等 %d 秒）——稍后重试"
                                   % int(_OP_QUEUE_WAIT)})
        try:
            try:
                tid = _ensure_target()
                with _cdp.CdpSession(_cdp.find_cdp(), tid) as cs:
                    r = fn(cs, d)
                return jsonify(dict({"ok": True}, **(r or {})))
            except (AiBrowserError, DevtoolsError) as e:
                return jsonify({"ok": False, "err": str(e)})
            except ValueError as e:
                return jsonify({"ok": False, "err": "参数错误：%s" % e})
            except Exception as e:
                log.warning("ai_browser %s 失败: %r", fn.__name__, e)
                return jsonify({"ok": False, "err": "AI 浏览器操作失败：%r" % e})
        finally:
            _op_lock.release()
    return wrap


# ---- CDP 输入（真实鼠标键盘事件）----

# 2026-11-25 用户令「仿照 zcode：AI 浏览器要能后台 / 最小化 / 失焦下继续控制」。
# 背景：Chromium 对不可见页面暂停出帧、丢弃输入事件，这是「可见 patch 窗口」
# 架构的硬约束（与 ZCode 用无头浏览器完全不同——它压根没有可见窗口可失去）。
# 三条自救手段，按代价从小到大：
#   1. Emulation.setFocusEmulationEnabled(true) —— 让页面认为窗口有焦点
#      （恢复键盘事件与部分 rAF）
#   2. Page.setWebLifecycleState('active') —— 把被冻结的页面叫回 active
#      （最小化久了 Chromium 会 freeze 标签页）
#   3. Emulation.setVisibleSize + setDeviceMetricsOverride —— 强制给一个视口
#      尺寸，让 Page.captureScreenshot 有帧可出
# （实测被遮挡/失焦场景唤醒后输入是通的）。**注意**：这只保证「能操作」，用户
# 此时看不到画面（窗口本来就不可见）——这正是 ZCode 无头模式的行为，用户令接受。


def _wake_visible(cs, force=False):
    """尝试把不可见页面唤醒到「能收输入、能出帧」的状态。

    返回 (ok, state, errs)。ok=True 表示后续输入/截图大概率可用；
    errs 是失败的唤醒命令短名（诊断用，失败时随提示一起给调用方）。

    force=True：跳过「已经 visible 就不用唤醒」的早退，强制重发唤醒链。
    **截图必须用 force**——端到端实锤：焦点模拟是粘性的，一旦做过，页面就
    永远自报 visible（合成器却可能仍是 hidden）。此时按 visibilityState 早退
    会漏掉「生命周期激活」这一步，截图随即挂满超时。
    """
    errs = []

    def _try(tag, fn):
        try:
            return fn()
        except Exception as e:
            errs.append("%s:%s" % (tag, str(e)[:60]))
            return None

    state = ""
    try:
        state = str(_cdp.eval_on(cs, "document.visibilityState",
                                max_len=20)).strip().lower()
    except Exception:
        state = ""
    if not force and state and state != "hidden":
        return True, state, []
    # 1. 焦点模拟：恢复键盘事件分发与部分定时器
    _try("focusEmu", lambda: cs.send("Emulation.setFocusEmulationEnabled",
                                     {"enabled": True}))
    # 2. 生命周期叫醒：被冻结的标签页回到 active（**这两步是把截图从「挂死 20s」
    #    变成「86ms 出图」的关键**——WebView guest 实测，见 AGENTS.md）
    _try("lifecycle", lambda: cs.send("Page.setWebLifecycleState",
                                      {"state": "active"}))
    # 3. 强制视口：给出尺寸，截图/布局有依据
    def _vis():
        vs = cs.send("Page.getLayoutMetrics") or {}
        if not isinstance(vs, dict):
            vs = {}
        css = vs.get("cssLayoutViewport")
        if not isinstance(css, dict):
            css = vs.get("layoutViewport")
        if not isinstance(css, dict):
            css = {}
        w = int(css.get("clientWidth") or 0)
        h = int(css.get("clientHeight") or 0)
        if w > 0 and h > 0:
            cs.send("Emulation.setVisibleSize", {"width": w, "height": h})
    _try("visibleSize", _vis)
    # 复查：唤醒后页面可能已经改口（焦点模拟会让 visibilityState 变成
    # visible；端到端实锤），必须**重读**——开头那个值只用来决定要不要唤醒。
    try:
        after = str(_cdp.eval_on(cs, "document.visibilityState",
                                max_len=20)).strip().lower()
    except Exception:
        after = ""
    if after:
        state = after
    try:
        ok = str(_cdp.eval_on(cs, "document.readyState", max_len=20)).strip()
        return bool(ok), state, errs
    except Exception as e:
        return False, state, errs + ["dom:%s" % str(e)[:60]]


def _check_visible(cs):
    """窗口不可见时先尝试唤醒（2026-11-25 用户令：后台 / 最小化 / 失焦也能用）。

    返回 (提示尾巴, 是否真的唤醒过)。可见时返回 ("", False)。

    三种情况：
      · 读到 visible：不唤醒，无提示（正常路径）
      · 读到 hidden：跑唤醒链；唤醒后仍 hidden 才给提示（硬隐藏）
      · **读失败**（页面导航中/忙/超时）：不知道是否 hidden，按「可能不可见」
        处理——照样跑唤醒链（幂等、对可见页面无副作用，实测），但不给
        「窗口不可见」的提示（不知道的事不能瞎说），只把失败原样带上。
        原实现读失败就静默早退：一条唤醒命令都不发、什么提示都没有，
        页面正忙恰是最需要唤醒、也最该告诉 AI「这次可能没生效」的时刻。

    第二项「是否真的唤醒过」供截图判断要不要再补一次（见 _screenshot）。
    """
    before, read_err = "", ""
    try:
        before = str(_cdp.eval_on(cs, "document.visibilityState",
                                 max_len=20)).strip().lower()
    except Exception as e:
        read_err = str(e)[:80]
    if before and before != "hidden":
        return "", False                  # 明确可见：不动手、不提示
    woke, state, errs = _wake_visible(cs)
    # 判据是**唤醒后重读的 state**，不是 _wake_visible 的 woke：后者只说明
    # 「还能取到 DOM」，页面仍是 hidden 时它也返回真。唤醒后仍 hidden（或读不
    # 到）= 确实是硬隐藏，如实提示。
    if before == "hidden" and state != "visible":
        tail = ("\n（注意：工具窗口当前不可见（%s）——已尝试焦点模拟与生命周期激活，"
                "若这次操作或截图失败，请让窗口可见后重试" % (state or "unknown"))
        if errs:
            tail += "；唤醒命令失败：" + " | ".join(errs)
        return tail + "）", True
    if read_err:
        # 没读到状态但唤醒链跑过：不声称「不可见」，只如实说这次没测准
        tail = "\n（注意：没读到页面可见性（%s）——已按可能不可见做了唤醒" % read_err
        if errs:
            tail += "；唤醒失败：" + " | ".join(errs)
        return tail + "）", True
    return "", True


_KEYS = {
    "enter": ("Enter", 13), "tab": ("Tab", 9), "escape": ("Escape", 27),
    "esc": ("Escape", 27), "backspace": ("Backspace", 8), "delete": ("Delete", 46),
    "del": ("Delete", 46), "arrowup": ("ArrowUp", 38), "arrowdown": ("ArrowDown", 40),
    "arrowleft": ("ArrowLeft", 37), "arrowright": ("ArrowRight", 39),
    "home": ("Home", 36), "end": ("End", 35), "pageup": ("PageUp", 33),
    "pagedown": ("PageDown", 34), "space": (" ", 32),
}
for _i in range(1, 13):                 # F1–F12
    _KEYS["f%d" % _i] = ("F%d" % _i, 111 + _i)
# CDP Input.dispatchKeyEvent 的 modifiers 位（协议定义）：Alt=1、Ctrl=2、
# Meta/Command=4、Shift=8。对抗审计实锤：此前 Alt 误写成 4（那是 Meta）
_MODS = {"alt": 1, "ctrl": 2, "control": 2, "shift": 8,
         "meta": 4, "cmd": 4, "command": 4, "win": 4, "super": 4}
# Shift + 可打印字符必须带 text 才输得进去（rawKeyDown 加 Shift 不产生文本）：
# 主键盘的上档符号
_SHIFTED = {"1": "!", "2": "@", "3": "#", "4": "$", "5": "%", "6": "^", "7": "&",
            "8": "*", "9": "(", "0": ")", "`": "~", "-": "_", "=": "+", "[": "{",
            "]": "}", "\\": "|", ";": ":", "'": '"', ",": "<", ".": ">", "/": "?"}
# 数字 / 标点 / 空格的 KeyboardEvent.code（字母是 Key<X>，命名键与键名同名）
_KEY_CODES = {" ": "Space", ",": "Comma", ".": "Period", "/": "Slash", ";": "Semicolon",
              "'": "Quote", "[": "BracketLeft", "]": "BracketRight", "\\": "Backslash",
              "-": "Minus", "=": "Equal", "`": "Backquote"}
# 上档字符 → 物理键（? 的物理键是 /，< 是 ,，% 是 5）：KeyboardEvent.code 永远按物理键算
_UNSHIFTED = {v: k for k, v in _SHIFTED.items()}


def _key_code(ch):
    """可打印字符的 KeyboardEvent.code（按没按修饰键时的物理键算）；取不到给
    None。个别字母大写后会变长（ß → SS），拼不出 Key<X>，就别硬拼。"""
    if len(ch) != 1:
        return None
    if ch.isalpha():
        return ("Key" + ch.upper()) if len(ch.upper()) == 1 else None
    if ch.isdigit():
        return "Digit" + ch
    return _KEY_CODES.get(_UNSHIFTED.get(ch, ch))


def _mouse(cs, x, y, button="left"):
    for t, extra in (("mouseMoved", {"button": "none"}),
                     ("mousePressed", {"button": button, "clickCount": 1}),
                     ("mouseReleased", {"button": button, "clickCount": 1})):
        cs.send("Input.dispatchMouseEvent",
                dict({"type": t, "x": float(x), "y": float(y)}, **extra))


def _key(cs, combo):
    """按键组合（"Enter" / "Control+a" / "Shift+Tab"）。"""
    raw = str(combo)
    if raw == " ":                    # 单个空格 = 空格键（下面的过滤会把它当空丢掉）
        parts = [" "]
    else:
        parts = [p.strip() for p in raw.split("+") if p.strip()]
        if not parts:
            raise AiBrowserError("按键名不能为空")
    mods = 0
    for m in parts[:-1]:
        v = _MODS.get(m.lower())
        if v is None:
            raise AiBrowserError("不认识的修饰键：%s（可用 Ctrl / Shift / Alt）" % m)
        mods |= v
    main = parts[-1]
    named = main.lower() in _KEYS
    if named:
        key, vk = _KEYS[main.lower()]
    elif len(main) == 1:
        key = main
        # 个别字符大写后会变长（ß → SS），ord() 会炸：取不到虚拟键码就按 0
        vk = ord(main.upper()) if len(main.upper()) == 1 else 0
    else:
        raise AiBrowserError("不认识的按键：%s（如 Enter / Tab / Escape / ArrowDown / F5 / Ctrl+a）" % main)
    base = {"key": key, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk,
            "modifiers": mods}
    # code 按「没按修饰键时的物理键」算，所以要在改 key 之前定下来
    if key == " ":
        base["code"] = "Space"
    elif named:
        base["code"] = key             # 其余命名键 code 同名（Enter / Tab / F5 / ArrowUp…）
    else:
        code = _key_code(key)
        if code:
            base["code"] = code
    text = None
    if len(key) == 1:                  # 可打印字符：带 text 才会输入
        if not mods:
            text = key
        elif mods == 8:                # 仅 Shift：输上档字符（大写字母 / 上档符号）
            text = key.upper() if key.isalpha() else _SHIFTED.get(key, key)
    if text is not None:
        if mods == 8:
            base["key"] = text         # DOM 的 key 值随修饰键变：Shift+a 的 key 是 "A"
        cs.send("Input.dispatchKeyEvent",
                dict(base, type="keyDown", text=text, unmodifiedText=key))
    else:
        cs.send("Input.dispatchKeyEvent", dict(base, type="rawKeyDown"))
    cs.send("Input.dispatchKeyEvent", dict(base, type="keyUp"))


def _insert_text(cs, text, cps=45):
    """整段文本走 Input.insertText（非 ASCII / 长文本）。换行处改按键：
    insertText 会把 \\n 当文本塞进去、不会回车——工具描述承诺的是「\\n 表示
    回车」，不能只有逐字路径兑现（对抗审计实锤）"""
    for i, seg in enumerate(text.split("\n")):
        if i:
            _key(cs, "Enter")
            time.sleep(1.0 / cps)
        if seg:
            cs.send("Input.insertText", {"text": seg})


def _type_text(cs, text, cps=45):
    """逐字键入——页面上看得见输入过程。非 ASCII 整段或超 120 字符改
    Input.insertText（逐字 keyDown 对中文等不可靠；长了也太慢）。"""
    if not text:
        return
    if len(text) > 120 or any(ord(c) > 127 for c in text):
        _insert_text(cs, text, cps)
        return
    for ch in text:
        if ch == "\n":
            _key(cs, "Enter")
        elif ch == "\t":
            _key(cs, "Tab")
        else:
            up = ch.upper()
            vk = ({"windowsVirtualKeyCode": ord(up)}
                  if ch.isalpha() and len(up) == 1 else {})   # ß.upper() 变长，ord 会炸
            code = {"code": _key_code(ch)} if _key_code(ch) else {}   # 与 _key 同口径
            cs.send("Input.dispatchKeyEvent", dict(
                {"type": "keyDown", "key": ch, "text": ch, "unmodifiedText": ch,
                 "modifiers": 0}, **vk, **code))
            cs.send("Input.dispatchKeyEvent", dict(
                {"type": "keyUp", "key": ch, "modifiers": 0}, **vk, **code))
        time.sleep(1.0 / cps)


# 元素定位：scrollIntoView 后取中心点 + 人话标签（「搜索」按钮之类，给状态条用）。
# behavior:'instant' 是必须的：页面若设了 scroll-behavior:smooth，默认滚动是动画，
# 紧接着取到的是滚动前的坐标（对抗审计指出）
_ELEM_JS = r"""(function(){
var els = document.querySelectorAll(%s); var e = els[%d];
if (!e) return JSON.stringify({ok:false, count: els.length});
e.scrollIntoView({block:'center', inline:'center', behavior: 'instant'});
var r = e.getBoundingClientRect();
var cx = r.left + r.width/2, cy = r.top + r.height/2;
var txt = (e.getAttribute('aria-label') || e.getAttribute('placeholder') ||
  e.getAttribute('title') || (e.innerText || e.textContent || '') || e.value ||
  e.getAttribute('name') || e.id || '').replace(/\s+/g, ' ').trim().slice(0, 40);
return JSON.stringify({ok:true, x:cx, y:cy,
  inView: cx >= 0 && cy >= 0 && cx <= innerWidth && cy <= innerHeight,
  label: e.tagName.toLowerCase() + (txt ? '「' + txt + '」' : '')});
})()"""


def _locate(cs, d, need=True):
    """解析目标：selector（+index）或坐标 x/y。返回 (x, y, label, 中心是否在
    网页可视区内) 或 None（坐标点击时第三项之后的可见性不判，给 None）。"""
    sel = d.get("selector")
    if sel:
        idx = int(d.get("index") or 0)
        info = json.loads(_cdp.eval_on(
            cs, _ELEM_JS % (json.dumps(str(sel)), idx)))
        if not info.get("ok"):
            if not need:
                return None
            raise AiBrowserError("页面上没找到元素 %s（匹配 %s 个，index=%d）"
                                 % (sel, info.get("count", 0), idx))
        return (float(info["x"]), float(info["y"]),
                info.get("label") or str(sel), bool(info.get("inView")))
    try:
        x, y = float(d.get("x")), float(d.get("y"))
    except (TypeError, ValueError):
        if not need:
            return None
        raise AiBrowserError("需要 selector（CSS 选择器）或 x、y 坐标")
    return x, y, "(%s, %s)" % (d.get("x"), d.get("y")), None


# ---- 操作端点 ----

@ai_browser_bp.route("/api/ai_browser/navigate", methods=["POST"])
@_op
def _navigate(cs, d):
    url = str(d.get("url") or "").strip()
    if url != "about:blank" and not re.match(r"^https?://", url, re.I):
        raise AiBrowserError("只接受 http/https 网址（或 about:blank）：%s" % url[:120])
    _ui("ai_browser_op", op="navigate", text=url)
    cs.send("Page.enable")
    res = cs.send("Page.navigate", {"url": url}, timeout=15)
    if res.get("errorText"):
        raise AiBrowserError("打不开 %s：%s" % (url[:100], res["errorText"]))
    # 等加载的上限夹到 1–60 秒：AI 把秒当毫秒传（30000）且页面迟迟不 load 时，
    # 会一直占着操作锁和整个 MCP 进程（单线程——串口工具也跟着不响应）
    try:
        wait_s = float(d.get("timeout") or _SLOW_LOAD)
    except (TypeError, ValueError):
        wait_s = _SLOW_LOAD
    wait_s = min(60.0, max(1.0, wait_s))
    loaded = cs.wait_event("Page.loadEventFired", timeout=wait_s) is not None
    href = _cdp.eval_on(cs, "location.href", max_len=300)
    title = _cdp.eval_on(cs, "document.title || ''", max_len=200)
    return {"url": href, "title": title, "loaded": loaded,
            "text": "已打开：%s%s%s" % (
                href, ("  «%s»" % title) if title else "",
                "" if loaded else "\n（%d 秒内没等到加载完成——页面可能还在加载，"
                "可用 browser_wait 等元素出现）" % int(wait_s))}


@ai_browser_bp.route("/api/ai_browser/click", methods=["POST"])
@_op
def _click(cs, d):
    _warn, _ = _check_visible(cs)
    x, y, label, in_view = _locate(cs, d)
    button = "right" if str(d.get("button") or "left").lower() == "right" else "left"
    _ui("ai_browser_op", op="click", x=x, y=y, label=label)
    time.sleep(0.3)       # 让前端先把光标移过去——「看得见移过去、再点」
    _mouse(cs, x, y, button)
    note = ("" if in_view is not False else
            "\n（注意：该元素的中心不在网页可视区内，这一下可能没点中——可先用 "
            "browser_eval 把它滚进可视区，或改用坐标点击）")
    return {"x": x, "y": y, "label": label, "in_view": in_view,
            "text": "已点击 %s%s%s" % (label, note, _warn)}


@ai_browser_bp.route("/api/ai_browser/type", methods=["POST"])
@_op
def _type(cs, d):
    text = str(d.get("text") or "")
    if not text:
        raise AiBrowserError("text 不能为空")
    _warn, _ = _check_visible(cs)
    label = "当前焦点元素"
    # 显式给了 selector：没找到就报错（与 click 一致），不悄悄改成输给当前焦点元素
    loc = _locate(cs, d, need=bool(d.get("selector")))
    if loc:
        x, y, label, _iv = loc
        _ui("ai_browser_op", op="click", x=x, y=y, label=label)
        time.sleep(0.25)
        _mouse(cs, x, y)
        if d.get("clear", True):
            _key(cs, "Control+a")
            _key(cs, "Delete")
    _ui("ai_browser_op", op="type", text=text[:80], label=label)
    _type_text(cs, text)
    enter = bool(d.get("enter"))
    if enter:
        _key(cs, "Enter")
    return {"label": label,
            "text": "已向 %s 输入%s：%s%s" % (label, "（回车确认）" if enter else "",
                                            text[:80], _warn)}


@ai_browser_bp.route("/api/ai_browser/press", methods=["POST"])
@_op
def _press(cs, d):
    # 不能先 strip：单个空格就是空格键（纯空白的报错交给 _key 判）
    combo = str(d.get("key") or "")
    _warn, _ = _check_visible(cs)
    _ui("ai_browser_op", op="press", text=combo)
    _key(cs, combo)
    return {"text": "已按键 %s%s" % (combo, _warn)}


# ================================================================
# 离屏造物的拦截（2026-11-27 用户令）
#
# 用户原话：「绝对禁止，AI 浏览器作用不就是你操作同时，让用户能直观感受到嘛，
# 务必在源码内禁止掉，必须让用户看得到」。
#
# 起因：AI 为了「不影响用户界面」把验证容器写在 `position:fixed; left:-9999px`，
# 结果 eval 全部成功、用户屏幕上什么也没发生。AI 浏览器存在的意义就是让用户
# 看着 AI 操作——藏起来等于把这道保障废掉，而且让 AI 的「已验证」无法被用户
# 复核。
#
# **判据是结果，不是写法**（2026-11-27 评审 P1-4 后改的方向）。原来用正则拦
# 代码里的 `left:-9999px` 之类，两头都不可靠：
#   · 拦不住刻意：`el.hidden=true`、`display:'none'`、`scale(0)`、
#     `translateX(-200vw)`、`calc(-100vw)`、`(-9999)+'px'` 都能过；
#   · 误伤正常代码：`marginLeft:'-200px'`（常见居中）、`chart.options.opacity=0`。
# 现在改成：eval **之后**比对 DOM，看**本次操作新建的元素**有没有落到视口外
# 或被藏起来。不管用什么写法，藏起来了就是藏起来了。
# ================================================================

# ================================================================
# 离屏检测的改造（2026-11-30 第二轮评审后的定论）
#
# 上一版的四类判据修好了漏检，但引入三个更严重的问题，都实测复现过：
#   1. **命中后会删元素**，而「内联 display:none」被当成 AI 自己藏的——界面
#      模板里 `style="display:none"` 有 45 处（会话输入卡就有 9 处）。
#      一次 eval 触发页面重建，清理步骤把界面控件删光。
#   2. 状态容器里 `before` / `stuck` 仍可写，一句
#      `__AIBR.before=new Set(document.querySelectorAll('*'))` 即放行；
#      反向还能把 `before` 钉成 null 让所有 eval 永远报违规。
#   3. AI 的表达式自己抛异常时，检测与清理都不执行——「先造元素再 throw」照样过。
#
# 这一版的三条原则：
#   · **状态放隔离世界**（`Page.createIsolatedWorld` 的 contextId）：页面里
#     的表达式摸不到那份状态，改全局、改原型都没用。
#   · **不删任何元素**。命中只报错，让 AI 自己改。误删用户界面的代价远大于
#     多一次重试。防「两步法」靠**历史违规清单**（仍留在隔离世界里，页面改
#     不掉），不再靠清理。
#   · **表达式抛异常也要检测**：先求值、无论成败都比对，再决定抛什么。
# ================================================================

_ISO_WORLD_NAME = "__aibr_world__"


# eval 期间在主世界包装 document.createElement，给 AI 亲手造的元素打标记
# （2026-11-30 第四轮评审，用户选定方案 B）。
#
# 归因依据：本工具界面全走 `innerHTML` 模板字符串渲染，不经过 createElement；
# AI 手写隐藏容器几乎都走 `createElement` + append。所以「带标记 + 不可见」
# 对工具界面零误报，对 AI 手写隐藏容器高检出。
#
# 实现：把表达式用 JSON 编码后交给**间接 eval** `(0, eval)(...)` 执行，
# 前后夹上武装/还原。`finally` 保证任何写法都还原。用间接 eval 而不是
# `return (...)`，是因为后者只认单表达式，AI 常见的多语句写法会语法错误、
# 回退后不归因（2026-11-30 第五轮评审）。已知局限：
#   · 顶层 `await`（CDP 允许）在间接 eval 里是语法错误——调用方捕获
#     SyntaxError 后**回退到不包装执行**，此时无标记，判定照常。
#   · 多语句里的 `let`/`const` 不成为全局绑定（间接 eval 的作用域语义）。
#   · 定时器 / Promise 回调里造的元素赶不上标记（还原已发生）。这类归因
#     失准只会少拦，不会误报——没标记就不硬拦。
#   · AI 存一份原始 createElement 的引用再调就绕开了。那是刻意绕，防呆不
#     追求密码学强度：硬拦是给无心的写法一个明确「不行」信号，不是安全边界。
_DOM_ARM_FMT = r"""(function(){
  var __D = document, __orig = __D.createElement;
  __D.createElement = function(){
    var __el = __orig.apply(__D, arguments);
    try { __el.setAttribute('data-fc-ai-made', ''); } catch (e) {}
    return __el;
  };
  try {
    return (0, eval)(%s);
  } finally { __D.createElement = __orig; }
})()"""


def _arm(expr):
    """把表达式包进 createElement 标记 IIFE。

    **用间接 eval `(0, eval)(...)` 而不是 `return (...)`**（2026-11-30 第五轮
    评审）：`return (...)` 只对**单表达式**成立，AI 最常见的多语句写法
    `var d = document.createElement('div'); d.style.display='none'; 'ok'` 包进去
    就是语法错误，回退到不包装执行、元素不带标记，`display:none` 那一档只剩
    警告。间接 eval 能跑任意语句序列（返回值 = 最后一条语句的值），包装面
    从「单表达式」扩大到「全部不带顶层 await 的写法」。

    表达式用 `json.dumps` 编码成字符串字面量再塞进去，`%` 替换值不参与解析，
    表达式里的反斜杠 / 引号 / `%` 都不会出事。

    **顶层 `await` 仍会回退**：间接 eval 里不允许顶层 await，包装版报
    SyntaxError，调用方回退到裸表达式（Runtime.evaluate 的 awaitPromise 那边
    才支持）。代价是这类写法不归因，判定照常。
    """
    return _DOM_ARM_FMT % json.dumps(expr)


def _iso_world_id(cs):
    """建/取隔离世界的执行上下文 id。**取不到就抛**，不降级回主世界。

    2026-11-30 第三轮评审：原来 `except: return None` 静默降级——而隔离世界
    正是整个方案的唯一防线（状态在它里面，页面表达式改不到）。降级后上一轮
    所有绕过（改 `__AIBR.before`、把它钉成 null）原样复活，而且没有任何日志。
    如果它在 Electron 的 webview 里其实一直失败，生产就恒走降级路径、没人
    会知道。宁可报错让人发现，也不要静默失效。
    """
    from src.devtools_cdp import CdpError, DevtoolsError
    try:
        r = cs.send("Page.createIsolatedWorld", {
            "frameId": _main_frame_id(cs),
            "worldName": _ISO_WORLD_NAME,
        }, timeout=10.0)
    except DevtoolsError as e:
        raise AiBrowserError(
            "建不了隔离执行环境（Page.createIsolatedWorld 失败：%s）。"
            "离屏检测依赖它把状态放在页面改不到的地方——没有它就无法确认用户"
            "看得见，这次操作没有执行。" % str(e)[:160])
    cid = (r or {}).get("executionContextId")
    if not cid:
        raise AiBrowserError(
            "建不了隔离执行环境（Page.createIsolatedWorld 没返回 contextId）。"
            "这次操作没有执行。")
    return int(cid)


def _main_frame_id(cs):
    try:
        r = cs.send("Page.getFrameTree", {}, timeout=10.0)
        return ((r or {}).get("frameTree") or {}).get("frame", {}).get("id") or ""
    except Exception:
        return ""


# 状态容器（**在隔离世界里跑**）。不可重定义 + 字段用定义器锁死。
#
# 老元素「可见 → 不可见」的变化靠 MutationObserver 记进 `S.hidOld`
# （2026-11-30 第四轮评审）：此前只查本次新建的元素，AI 用
# `document.querySelector('.x').style.display='none'` 藏已有内容是完全零检测。
# 观察器只挂一次，且**只记录**、不做任何拦截——真正的判定仍在比对脚本里。
#
# **时序说明（别把它当强保证）**：MutationObserver 回调走微任务，而
# `Runtime.evaluate` 的返回值序列化发生在同一任务里，回调赶不上——真机实测
# 「改 style 隐藏老元素」下一轮什么也看不到（2026-11-30）。所以比对脚本里
# **同步** `takeRecords()` 手动取一次，不依赖微任务调度。它仍不是本方案的
# 防线（防线是 ①硬拦 + ②历史清单），只是让最常见的老元素藏匿至少触发一次警告。
_DOM_STATE_INIT_JS = r"""(function(){
  try {
    var cur = self.__AIBR;
    if (cur && cur.__fcSealed) return '1';       // 已加固
    var S = { gen: 0, before: null, stuck: [], hidOld: [], mo: null, __fcSealed: true };
    try {
      Object.defineProperty(self, '__AIBR', {
        value: S, writable: false, configurable: false, enumerable: false });
    } catch (e) {
      self.__AIBR = S;
    }
    try {
      S.moOn = function (muts) {
        for (var i = 0; i < muts.length; i++) {
          var m = muts[i];
          // 只认 style 变化：class 变化常伴随可见性改动，但也会在本工具界面的
          // 正常重绘（tab 切换、状态类）里大量发生，全算会噪声太大
          if (m.attributeName && m.attributeName !== 'style') continue;
          var el = m.target;
          if (!el || !el.isConnected) continue;
          var nx = getComputedStyle(el);
          var off = nx.display === 'none' || nx.visibility === 'hidden';
          if (!off) continue;
          // **用 oldValue 判「之前是可见的」**（2026-11-30 真机实测）：原来拿
          // `offsetWidth > 2` 判，但回调执行时元素已经隐藏、offset 全是 0，
          // 永远记不上。oldValue 是改动前的内联 style 串，判它不含隐藏写法。
          var ov = String(m.oldValue || '');
          var wasHidey = /(^|;)\s*display\s*:\s*none/i.test(ov) ||
                         /(^|;)\s*visibility\s*:\s*hidden/i.test(ov);
          if (!wasHidey) {
            if (S.hidOld.indexOf(el) < 0) S.hidOld.push(el);
          }
        }
      };
      S.mo = new MutationObserver(S.moOn);
      S.mo.observe(document.documentElement, {
        attributes: true, attributeOldValue: true,
        attributeFilter: ['style'], subtree: true });
    } catch (e2) {}
    return '1';
  } catch (e) { return '0'; }
})()"""

_DOM_SNAPSHOT_JS = r"""(function(){
  try {
    var S = self.__AIBR;
    if (!S || !S.__fcSealed) return '0';
    S.gen = (S.gen || 0) + 1;
    // 基线前清掉积压的观察记录：两次 eval 之间页面自己隐藏元素的记录，
    // 不该算到本轮头上（2026-11-30 第五轮评审）。
    try { if (S.mo) S.mo.takeRecords(); } catch (e1) {}
    S.hidOld = [];
    S.before = new Set(document.querySelectorAll('*'));
    return '1';
  } catch (e) { return '0'; }
})()"""

# 比对：本次新建的元素里，哪些用户看不见。
#
# **判据分两档**（2026-11-30 第二轮评审后的定论）。我原想按「谁藏的」区分
# ——查内联还是样式表——实测两边都错：界面上 `style="display:none"` 有 45 处
# （会话输入卡 9 处：附件区、mention 下拉、子面板、「⋯」菜单…），全按「AI
# 自己藏的」处理会把界面控件报掉、上一版甚至把元素删了；反过来 `classList.add`
# 或注入 `<style>` 的藏法又被漏掉。DOM 里没有「谁创建的」这个字段，这个区分
# 做不到。
#
# 但 2026-11-30 第四轮评审补了一条**确实可靠的**归因：本工具界面全走
# `innerHTML` 模板字符串渲染，不经过 `document.createElement`；AI 手写隐藏
# 容器几乎都走 `createElement` + append。所以 eval 期间在主世界临时包装
# `createElement`，给产物打 `data-fc-ai-made` 标记（见 `_DOM_ARM_JS`）：
#   · 带标记 + 不可见 → **硬拦**（对工具界面零误报）
#   · 不带标记 + 不可见 → 警告
# 对 React / Vue 页面仍可能误报（它们也调 createElement），且 AI 存一份原始
# createElement 的引用就能绕——那是刻意绕，防呆不追求密码学强度。
#
# **判据用文档坐标，不是视口坐标**（2026-11-30 第四轮评审的核心修正）。
# 上一版用视口坐标判「脱流 + 越界」，两头都错：
#   · `absolute` 是随文档滚动的，长下拉底部选项、虚拟列表里绝对定位的列表项
#     全都长期在视口外，被当成「藏起来」，还进历史清单变成永久「上轮残留」；
#   · 反过来流内 `translateX(-9999px)` / 负 margin 把元素挪到**文档**左边界外，
#     用户根本滚不到，这是真藏，上一版却放行了。
# 现在：`fixed` 用视口坐标四向；其它定位用**文档坐标**，且只在「左边/上边
# 越出文档」时算藏（右边/下边越界是长内容的正常延伸）；已经被祖先
# `overflow` 裁掉的属于正常视觉裁剪（轮播 `left:-100%`、超出容器宽度），放行。
#
# 三档：
#   · **硬拦（bad）**：被压扁 / 越出文档（未被裁剪）/ 零尺寸脱流容器装内容 /
#     AI 用 createElement 造且不可见。
#   · **警告（warn）**：display:none / visibility:hidden / opacity:0。
#     在页面模板里大量存在，硬拦会把「AI 点一下按钮、页面重建」也拦掉。
#     警告随成功结果一并回给 AI，也推到用户的状态条。
#   · 老元素「可见 → 不可见」的变化另给警告（MutationObserver，见
#     `_DOM_STATE_INIT_JS` 里的说明；微任务时序所限是 best-effort）。
#
# ⚠ **不删任何元素**。上一版命中后从页面摘掉元素，误报的代价是界面功能区
# 静默失效。防「两步法」靠历史违规清单（在隔离世界里，页面改不掉）。
_DOM_OFFSCREEN_JS = r"""(function(){
  try {
    var S = self.__AIBR;
    if (!S || !S.__fcSealed)
      return JSON.stringify({err: '检测状态不可用（隔离世界被重置）'});
    var bad = [], warn = [];
    function num(v) { return Math.round(v || 0); }
    function mk(e, why) {
      var r = e.getBoundingClientRect ? e.getBoundingClientRect() : {};
      return { tag: String(e.tagName || '?'),
               cls: String((e.className && e.className.baseVal !== undefined
                            ? e.className.baseVal : e.className) || '').slice(0, 40),
               x: num(r.left), y: num(r.top), w: num(r.width), h: num(r.height),
               why: why };
    }
    // 元素是否被某个祖先的 overflow 裁掉（被裁掉 = 正常的视觉裁剪，
    // 不是「藏起来」：轮播非当前页、超出容器宽度的表格列都靠这个）。
    //
    // **html / body 不算**（2026-11-30 真机实测）：单页应用普遍在根上写
    // `overflow:hidden` 来禁止页面滚动，它**不裁剪**子元素。把它算进裁剪祖先，
    // 等于给「任何越界元素」都开了豁免——实测 `margin-left:-30000px` 被放行。
    function clipped(e, r) {
      // **AI 亲手造的元素不享受裁剪豁免**（2026-11-30 第五轮评审）：把带标记
      // 的隐藏容器塞进 overflow:hidden 的面板里，就能被当成「正常裁剪」放行
      // ——那正是「藏起来」的典型写法，豁免不该覆盖它。
      if (aiMade(e)) return false;
      var p = e.parentElement;
      while (p) {
        if (p !== document.body && p !== document.documentElement) {
          var ps = getComputedStyle(p);
          if (ps.overflowX !== 'visible' || ps.overflowY !== 'visible') {
            var pr = p.getBoundingClientRect();
            if (r.right <= pr.left || r.left >= pr.right ||
                r.bottom <= pr.top || r.top >= pr.bottom) return true;
          }
        }
        p = p.parentElement;
      }
      return false;
    }
    // 返回 ['bad'|'warn'|'', 理由]
    function judge(e) {
      var cs = getComputedStyle(e);
      var r = e.getBoundingClientRect();
      var lw = e.offsetWidth || 0, lh = e.offsetHeight || 0;
      var styleHidden = cs.display === 'none' || cs.visibility === 'hidden' ||
                        parseFloat(cs.opacity) === 0;
      var pos = cs.position || 'static';
      // ① 被压扁：布局盒子还在、画出来是零（transform:scale(0)）。
      //    display:none 的元素 offsetWidth 是 0，进不了这条。
      if (lw > 2 && lh > 2 && !(r.width > 2 && r.height > 2))
        return ['bad', '被压扁成零尺寸'];
      if (r.width > 2 && r.height > 2) {
        if (pos === 'fixed') {
          // fixed 钉在视口上：视口坐标四向越界都是藏
          if (r.right <= 0)   return ['bad', 'fixed 钉在视口左侧外'];
          if (r.bottom <= 0)  return ['bad', 'fixed 钉在视口上方外'];
          if (r.left >= self.innerWidth)  return ['bad', 'fixed 钉在视口右侧外'];
          if (r.top >= self.innerHeight)  return ['bad', 'fixed 钉在视口下方外'];
        } else {
          // 其余定位随文档滚动 → 用**文档坐标**。只看左/上越界：
          // 右侧/下方越界是长内容的正常延伸，不算藏。
          var dx = r.left + (self.pageXOffset || 0);
          var dy = r.top + (self.pageYOffset || 0);
          if (dx + r.width <= -1 || dy + r.height <= -1) {
            if (!clipped(e, r))
              return ['bad', '定位到文档' + (dx + r.width <= -1 ? '左侧' : '上方') + '外'];
          }
        }
      }
      // ② 零尺寸脱流容器里装着内容：纯遮蔽/藏匿用的壳。
      //    display:none 的容器也说「有子元素」，但它下面 ③ 就报 warn 了，
      //    这里必须先排除，否则界面模板里 45 处隐藏容器全被硬拦。
      if (!styleHidden && (pos === 'fixed' || pos === 'absolute') &&
          lw <= 2 && lh <= 2 && (e.childElementCount || 0) > 0)
        return ['bad', '零尺寸脱流容器里装着内容'];
      // ③ 样式级隐藏：只警告（页面模板里大量存在，见上面的说明）。
      if (cs.display === 'none') return ['warn', 'display:none'];
      if (cs.visibility === 'hidden') return ['warn', 'visibility:hidden'];
      if (parseFloat(cs.opacity) === 0) return ['warn', 'opacity:0'];
      return ['', ''];
    }
    // AI 用 createElement 造的元素（eval 期间打了标记）：不可见即硬拦。
    function aiMade(e) {
      try { return !!(e.hasAttribute && e.hasAttribute('data-fc-ai-made')); }
      catch (_) { return false; }
    }
    function klass(e) {
      var v = judge(e);
      if (v[0] === 'warn' && aiMade(e))
        return ['bad', v[1] + '（AI 新建的元素）'];
      return v;
    }
    // 历史违规清单（防两步法）。
    //
    // **必须同时满足两个条件才继续报**（2026-11-30 第三轮评审）：元素仍看不见
    // **且** 它仍处在「只可能是 AI 造的状态」。上一版只判「仍看不见」，于是流内
    // 的正常元素一旦被误报一次，就永远钉在清单里，之后每次 eval（哪怕只是
    // `1+1`）都被「上轮残留」拦下，而 AI 没有办法移除页面自己的内容。
    var keep = [];
    var stuck = S.stuck || [];
    for (var k = 0; k < stuck.length; k++) {
      var se = stuck[k];
      if (!se || !se.isConnected) continue;
      var w2 = klass(se);
      if (w2[0] === 'bad') {
        bad.push(mk(se, w2[1] + '（上轮残留）'));
        keep.push(se);
      }
      // warn 级不进清单：display:none 的界面控件本来就长期存在，
      // 记下来只会让后续 eval 一直带警告。
    }
    // 老元素「可见 → 不可见」的变化（MutationObserver 在 _DOM_STATE_INIT_JS 里
    // 注册，记进 S.hidOld）。回调走微任务、赶不上本轮返回值，所以**同步取一次**
    // 待处理记录（真机实测：不 takeRecords 就永远看不到）。仍属 best-effort。
    try {
      if (S.mo) {
        var recs = S.mo.takeRecords();
        if (recs && recs.length && S.moOn) S.moOn(recs);   // 手动喂回回调
      }
    } catch (e3) {}
    var hid = S.hidOld || [];
    for (var h = 0; h < hid.length && h < 4; h++) {
      var he = hid[h];
      if (he && he.isConnected) warn.push(mk(he, '原本可见的元素被改成了不可见'));
    }
    S.hidOld = [];
    var before = S.before;
    S.before = null;
    var now = document.querySelectorAll('*');
    for (var i = 0; i < now.length; i++) {
      var e = now[i];
      if (before && before.has(e)) continue;      // 本轮之前就在的元素不管
      if (!e.isConnected) continue;
      var v = klass(e);
      if (!v[0]) continue;
      (v[0] === 'bad' ? bad : warn).push(mk(e, v[1]));
      if (v[0] === 'bad' && keep.length < 6) keep.push(e);
    }
    // 去重：同一个元素只记一次（同一个父容器重建时子元素是新的，但父容器
    // 可能重复命中）
    var uniq = [];
    for (var m = 0; m < keep.length; m++) {
      if (uniq.indexOf(keep[m]) < 0) uniq.push(keep[m]);
    }
    S.stuck = uniq.slice(0, 6);
    return JSON.stringify({bad: bad.slice(0, 6), warn: warn.slice(0, 4)});
  } catch (ex) {
    return JSON.stringify({err: '离屏检测脚本异常：' +
      String(ex && ex.message || ex).slice(0, 100)});
  }
})()"""


def _offscreen_after(cs, ctx=None):
    """eval 之后比对。返回 (硬拦说明, 警告说明, 检测失败说明)，三者至多一个非空。

    **检测失败 ≠ 确认违规**（2026-11-30 第二轮评审）：原来两者混成一个字符串，
    调用方一律拦下——页面一旦让脚本抛异常，eval 就永远不可用。现在分开：
      · 硬拦：元素被挪出视口/被压扁（页面自身渲染不会有这两种状态）；
      · 警告：display:none / visibility:hidden / opacity:0（页面模板里大量
        存在，硬拦会误伤界面重建），随成功结果一并返回给 AI；
      · 检测失败：状态被重置、脚本抛异常、返回不可解析——只提示，不拦。

    `ctx`：隔离世界的执行上下文 id，检测状态在那边，页面表达式看不到。
    """
    try:
        raw = _cdp.eval_on(cs, _DOM_OFFSCREEN_JS, max_len=8000, context_id=ctx)
    except Exception as e:
        return "", "", "离屏检测没能执行（%s）" % str(e)[:120]
    try:
        j = json.loads(raw or "{}")
    except Exception:
        return "", "", "离屏检测返回了无法解析的结果"
    if not isinstance(j, dict):
        return "", "", "离屏检测返回了无法识别的数据结构"
    if j.get("err"):
        return "", "", str(j["err"])

    def fmt(items):
        parts = []
        for b in items or []:
            if not isinstance(b, dict):
                continue
            parts.append("<%s class=%s> %s（x=%s y=%s %sx%s）" % (
                b.get("tag"), b.get("cls") or "-", b.get("why"),
                b.get("x"), b.get("y"), b.get("w"), b.get("h")))
        return "；".join(parts)

    return fmt(j.get("bad")), fmt(j.get("warn")), ""


@ai_browser_bp.route("/api/ai_browser/eval", methods=["POST"])
@_op
def _eval_api(cs, d):
    expr = str(d.get("expression") or "")
    if not expr:
        raise AiBrowserError("缺少必填参数 expression")
    max_len = max(500, min(20000, int(d.get("max_len") or 4000)))
    _ui("ai_browser_op", op="eval", text=expr.lstrip().split("\n")[0][:60])
    # 隔离世界 → 打基线 → 执行 → 比对。
    #
    # **检测状态放隔离世界**（2026-11-30 第二轮评审 P0）：上一版状态挂在
    # `window.__AIBR`，表达式一句 `__AIBR.before = new Set(...)` 就放行，
    # 反向还能把它钉成 null 让所有 eval 永远报违规。`Page.createIsolatedWorld`
    # 给的 global 与页面主世界隔离，页面里的表达式看不到、改不了。
    ctx = _iso_world_id(cs)
    try:
        ini = str(_cdp.eval_on(cs, _DOM_STATE_INIT_JS, max_len=10, context_id=ctx)).strip()
        snap = str(_cdp.eval_on(cs, _DOM_SNAPSHOT_JS, max_len=10, context_id=ctx)).strip()
        if ini != "1" or snap != "1":
            raise AiBrowserError(
                "无法建立离屏检测的基线（页面拒绝了基线初始化或快照），"
                "这次操作没有执行。连续失败请重启该标签页。")
    except AiBrowserError:
        raise
    except Exception as e:
        raise AiBrowserError(
            "无法建立离屏检测的基线（%s），这次操作没有执行——"
            "没有基线就无法确认你能看见结果。" % str(e)[:120])

    # **表达式抛异常也要检测**（2026-11-30 第二轮评审 P0）：「先造元素、再
    # throw」原来能整条绕过——eval_on 先抛，检测与清理都不执行。现在无论成败
    # 都比对，最后再决定抛什么。
    #
    # **createElement 归因**（2026-11-30 第四轮评审，方案 B）：先包一层标记
    # IIFE 执行。包装可能破坏语法（顶层 `await`、顶层 `return`），此时才回退到
    # 裸表达式重跑一次。
    #
    # **只认 SyntaxError**：语法错误发生在解析期，表达式没执行过，重跑安全。
    # 运行时异常（表达式自己 throw）**绝不重跑**——那会让带副作用的表达式执行
    # 两次（「先造元素再 throw」正好落在这里）。这类异常照常进下面的检测。
    err = None
    out = ""
    try:
        out = _cdp.eval_on(cs, _arm(expr), max_len=max_len)
    except Exception as e:
        err = e
        if "SyntaxError" in str(e):
            try:
                out = _cdp.eval_on(cs, expr, max_len=max_len)
                err = None     # 不包装才跑得动：确实只是包装破坏了语法
            except Exception as e2:
                err = e2      # 真错（两种写法都挂）；报真错，不是包装的
                out = ""
    hard, soft, det = _offscreen_after(cs, ctx)
    if hard:
        # **不删任何被报的元素**（2026-11-30 第二轮评审 P0 的定论）：上一版
        # 命中后把元素从页面摘掉，而「内联 display:none」被当成 AI 自己藏的
        # ——界面上 45 处 `style="display:none"`（会话输入卡 9 处）都会被误删。
        # 防两步法改由隔离世界里的历史违规清单承担：元素还在，下一轮照样报。
        #
        # **表达式已经执行了**（2026-11-30 第三轮评审）：这是事后检测，报错时
        # 副作用已经发生，文案必须说清——否则 AI 会以为没执行、直接重试。
        # 原始异常也要保留：表达式自己抛错时，那条错才是真正要修的东西。
        extra = ""
        if err is not None:
            extra = "\n（另外，表达式本身也抛了异常：%s）" % str(err)[:200]
        # 状态条：硬拦也要让用户看到 AI 试过藏东西（用户令「透明比拦截更贴近精神」）
        _ui("ai_browser_op", op="eval", offscreen=hard[:200])
        raise AiBrowserError(
            "本次操作把元素挪到了用户看不见的地方（2026-11-27 用户令）：%s。\n"
            "**注意：表达式已经执行过了**，这些副作用不会自动撤销；请直接把布局"
            "改成用户看得见的形式，不要原样重试。\n"
            "AI 浏览器的意义就是「你操作的时候用户能看见」——把元素藏到屏幕外，"
            "eval 会成功但用户屏幕上什么也没有。\n"
            "改用真实可见路径：browser_navigate 打开真实页面，或用 open_document "
            "把文档真正打开（用户能看见的标签页），再对它操作。%s" % (hard, extra))
    if err is not None:
        raise err
    res = {"text": out}
    notes = []
    if soft:
        # 只警告不拦下：display:none / visibility:hidden / opacity:0 在页面模板
        # 里大量存在（界面重建时会被当成「新建」），硬拦会把正常操作拦掉。
        notes.append("注意：本次新建的元素中这些不可见——%s。如果那是你创建的，"
                     "请改成用户看得见的形式。" % soft)
    if det:
        notes.append("（离屏检测未完成：%s。若你把元素藏到了屏幕外，请自行改成"
                     "用户可见。）" % det)
    if notes:
        res["note"] = " ".join(notes)
    # 状态条：用户必须能在界面上看到「AI 造的东西用户看不见」，否则那道保障
    # 只是一句口号。警告级推上去（前端 _warn），检测失败不推（那是我们自己的
    # 问题，不该算在 AI 头上吓用户）。
    if soft:
        _ui("ai_browser_op", op="eval", offscreen=soft[:200])
    return res


_DOM_JS = r"""(function(){
var els = document.querySelectorAll(%s); var items = [];
for (var i = 0; i < Math.min(els.length, %d); i++) {
  var e = els[i], r = e.getBoundingClientRect();
  items.push({tag: e.tagName, id: e.id || '', cls: String(e.className || '').slice(0, 100),
    text: (e.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 150),
    w: Math.round(r.width), h: Math.round(r.height), vis: r.width > 0 && r.height > 0});
}
return JSON.stringify({url: location.pathname, title: document.title,
  ready: document.readyState, count: els.length, items: items});
})()"""


@ai_browser_bp.route("/api/ai_browser/dom", methods=["POST"])
@_op
def _dom(cs, d):
    sel = str(d.get("selector") or "")
    if not sel:
        raise AiBrowserError("缺少必填参数 selector")
    limit = max(1, min(50, int(d.get("limit") or 20)))
    _ui("ai_browser_op", op="dom", text=sel[:60])
    out = _cdp.eval_on(cs, _DOM_JS % (json.dumps(sel), limit), max_len=20000)
    try:
        j = json.loads(out)
    except Exception:
        return {"text": out}
    lines = ["页面: %s %s [%s]" % (j.get("title", ""), j.get("url", ""), j.get("ready", "")),
             "命中 %s 个" % j.get("count", 0)]
    for it in j.get("items", []):
        sz = (" [%sx%s]" % (it.get("w"), it.get("h"))) if it.get("vis") else " [隐藏]"
        lines.append("<%s id=%s class=%s> %s%s" % (
            it.get("tag"), it.get("id") or "-", (it.get("cls") or "-")[:40],
            (it.get("text") or "")[:80], sz))
    if j.get("count", 0) > len(j.get("items", [])):
        lines.append("（仅列前 %d 个）" % len(j.get("items", [])))
    return {"text": "\n".join(lines)}


@ai_browser_bp.route("/api/ai_browser/screenshot", methods=["POST"])
@_op
def _screenshot(cs, d):
    _warn, _was_hidden = _check_visible(cs)
    _ui("ai_browser_op", op="screenshot", text="（整页）" if d.get("full") else "")
    cs.send("Page.enable")
    # 整页截图按内容尺寸裁剪（视口之外也截进来）
    clip = None
    if d.get("full"):
        try:
            m = cs.send("Page.getLayoutMetrics") or {}
            c = m.get("cssContentSize") or m.get("contentSize") or {}
            w, h = float(c.get("width") or 0), float(c.get("height") or 0)
            if w > 0 and h > 0:
                clip = {"x": 0, "y": 0, "width": min(w, 16384),
                        "height": min(h, 16384), "scale": 1}
        except Exception:
            clip = None
    params = {"format": "png"}
    if clip:
        params["clip"] = clip
        params["captureBeyondViewport"] = True
    # 2026-11-25 用户令（后台 / 最小化 / 失焦也能用）。受控实验（真实最小化 +
    # WebView guest）实测的固定事实，别再猜：
    #   · 未唤醒的 hidden 页 captureScreenshot 会挂到超时（8s 都不回）
    #   · 焦点模拟 + Page.setWebLifecycleState('active') 之后，**普通**
    #     captureScreenshot 66~86ms 就出图，尺寸正常
    #   · 同一状态下 fromSurface:false 反而挂死（比真帧更差），只能最后兜底
    #   · **焦点模拟是粘性的**：做过一次，页面就永远自报 visible（合成器却可能
    #     仍是 hidden）——所以**不能**按 visibilityState 决定跳过唤醒。
    # 因此这里**无条件**跑一次唤醒链（上面的 _check_visible 在可见时不动手，
    # 唤醒链由这一句负责；不可见时它已经跑过一遍，这里绝不再跑第二遍——每跑
    # 一遍最坏多花 30s，能把 MCP 侧的 100s HTTP 超时烧穿）。
    if not _was_hidden:
        _wake_visible(cs, force=True)
    res, errs = None, []

    def _attempt(tag, p, timeout=20):
        nonlocal res
        try:
            res = cs.send("Page.captureScreenshot", p, timeout=timeout)
            return True
        except Exception as e:
            errs.append("%s:%s" % (tag, str(e)[:80]))
            return False

    # 第一段超时：可见窗口真帧 66~86ms 就回，但整页截图（clip 到 16384 +
    # captureBeyondViewport）要渲染整页——实测 40 万次 canvas 填充的慢页
    # 首次也要 654ms，重页面可能更多。所以整页给 8s、普通视口给 3s；
    # 不可见时这一必然挂死，短超时是为了不让它白等满 20 秒。
    _attempt("原始", params, timeout=8 if clip else 3)
    if res is None:
        w = h = 0
        try:
            m = cs.send("Page.getLayoutMetrics") or {}
            c = m.get("cssLayoutViewport") or m.get("layoutViewport") or {}
            w = int(c.get("clientWidth") or 0)
            h = int(c.get("clientHeight") or 0)
        except Exception:
            pass
        if w <= 0 or h <= 0:
            w, h = 1280, 800       # 视口也量不出来：给一个安全尺寸
        try:
            cs.send("Emulation.setDeviceMetricsOverride",
                    {"width": w, "height": h, "deviceScaleFactor": 1,
                     "mobile": False})
        except Exception as e:
            errs.append("metrics:%s" % str(e)[:60])
        _attempt("强制视口", params)
        if res is None:
            # 离屏兜底必须把 clip 一起丢掉：captureBeyondViewport=False 时
            # clip 超出视口的部分是**空白**，会得到一张 1280x16384 大部空白的
            # 废图还当成功返回（AI 会照着它误判页面长什么样）。离屏只截视口。
            alt = {"format": "png", "fromSurface": False}
            _attempt("离屏", alt, timeout=8)     # 它挂死的概率很高：给短超时
        try:
            cs.send("Emulation.clearDeviceMetricsOverride")
        except Exception:
            pass
        if res is None:
            raise AiBrowserError(
                "截图失败（窗口不可见时 Chromium 可能不出帧）：%s"
                "。可让工具窗口可见后重试" % "；".join(errs))
    data = base64.b64decode(res.get("data", ""))
    if not data:
        raise AiBrowserError("截图没有拿到数据")
    folder = os.path.join(_st.DATA_DIR, "ai_browser")   # 项目约定：数据目录只认 st.DATA_DIR
    os.makedirs(folder, exist_ok=True)
    fp = os.path.join(folder, time.strftime("shot_%Y%m%d_%H%M%S")
                      + "_%03d.png" % (int(time.time() * 1000) % 1000))
    with open(fp, "wb") as f:
        f.write(data)
    return {"path": fp,
            "text": "已保存: %s (%.1f KB)%s" % (fp, len(data) / 1024, _warn)}


_HIST_JS = r"""(function(){
var nav = window.navigation;
if (nav && !nav.canGo%s) return false;
history.%s();
return true;
})()"""


def _history_move(cs, delta):
    """在网页内部走历史（后退 / 前进）。返回是否真的走了。
    不用 CDP Page 域的导航命令（navigateToHistoryEntry / reload）：guest 的框架
    挂在宿主页面的框架树上，端到端实测 Page.reload 把宿主页面（整个前端控制台
    界面）一起重载了。壳的 guest 右键菜单同样是网页内 history.back()/forward()
    （electron/main.js web-contents-created 段注释：guest 内 Navigation API
    判态 + history 实测可靠）。"""
    how, can = ("back", "Back") if delta < 0 else ("forward", "Forward")
    return str(_cdp.eval_on(cs, _HIST_JS % (can, how))).strip() == "true"


@ai_browser_bp.route("/api/ai_browser/back", methods=["POST"])
@_op
def _back(cs, d):
    if _history_move(cs, -1):           # 真走了才推指示帧（状态条：正在后退…）
        _ui("ai_browser_op", op="navigate", text="后退")
        return {"text": "已后退"}
    return {"text": "没有更早的页面"}


@ai_browser_bp.route("/api/ai_browser/forward", methods=["POST"])
@_op
def _forward(cs, d):
    if _history_move(cs, 1):
        _ui("ai_browser_op", op="navigate", text="前进")
        return {"text": "已前进"}
    return {"text": "没有更靠后的页面"}


@ai_browser_bp.route("/api/ai_browser/reload", methods=["POST"])
@_op
def _reload(cs, d):
    _ui("ai_browser_op", op="navigate", text="重新加载")
    cs.send("Page.enable")
    try:
        _cdp.eval_on(cs, "location.reload()")     # 同 _history_move：不用 Page.reload
    except CdpError:
        pass        # 页面立刻开始重载、这条的回包没等到——正常
    loaded = cs.wait_event("Page.loadEventFired", timeout=_SLOW_LOAD) is not None
    return {"loaded": loaded, "text": "已重新加载" + ("" if loaded else "（没等到加载完成）")}


@ai_browser_bp.route("/api/ai_browser/wait", methods=["POST"])
@_op
def _wait(cs, d):
    ms = d.get("ms")
    if ms is not None:     # 固定等待
        sec = min(10.0, max(0.0, float(ms) / 1000.0))
        _ui("ai_browser_op", op="wait", text="%d ms" % int(sec * 1000))
        time.sleep(sec)
        return {"found": True, "text": "已等待 %d ms" % int(sec * 1000)}
    sel = d.get("selector")
    if not sel:
        raise AiBrowserError("wait 需要 selector（等元素出现）或 ms（固定等待，毫秒，≤10000）")
    _ui("ai_browser_op", op="wait", text=str(sel)[:60])
    timeout = min(30.0, max(1.0, float(d.get("timeout") or 15)))
    probe = "!!document.querySelector(%s)" % json.dumps(str(sel))
    deadline = time.time() + timeout
    while True:
        if str(_cdp.eval_on(cs, probe)).strip() == "true":
            return {"found": True, "text": "元素已出现：%s" % sel}
        if time.time() >= deadline:
            break
        time.sleep(0.2)
    return {"found": False,
            "text": "%d 秒内没等到元素出现：%s" % (int(timeout), sel)}


# ---- console / network：监听线程 + 环形缓冲 ----
# 视图里加载的是外部网页，没有工具主页面的 window.__consoleBuf——历史只能
# 自己收：后台线程挂一条常驻 CDP 会话订阅 Runtime/Log/Network 事件入缓冲，
# 工具来读缓冲（操作仍走各自的临时会话，两条连接互不影响）。

_hist_lock = threading.RLock()
_console_buf = deque(maxlen=_LISTEN_MAX)
_net_buf = OrderedDict()            # requestId → 行（插入序，超上限删最旧）
_wake = threading.Event()
_thr = None
_thr_lock = threading.Lock()
# 监听线程是否已接上当前登记的视图：[当前视图代次, 已接上的代次]（-1 = 没接上）。
# 视图每次换登记代次 +1；没接上就导航的话，新页面早期的 console / 网络事件会漏
_listen_cv = threading.Condition()
_listen_gen = [0, -1]


def _hist_clear():
    with _hist_lock:
        _console_buf.clear()
        _net_buf.clear()


def _listen_mark(gen):
    with _listen_cv:
        _listen_gen[1] = gen
        _listen_cv.notify_all()


def _wait_listen(timeout=3.0):
    """等监听线程接上当前登记的视图（接不上也放行，只是早期事件会漏）。"""
    with _lock:
        tid, gen = _state["target_id"], _state["gen"]
    if not tid:
        return False
    with _listen_cv:
        return _listen_cv.wait_for(lambda: _listen_gen[1] == gen, timeout)


def _listener_kick():
    _wake.set()


def _listener_start():
    """登记变化后调用：确保监听线程在跑（幂等）。"""
    global _thr
    _wake.set()
    with _thr_lock:
        if _thr is None or not _thr.is_alive():
            _thr = threading.Thread(target=_listener_loop,
                                    name="ai-browser-cdp", daemon=True)
            _thr.start()


def _next_backoff(cur):
    """监听线程重连退避：0.5s 起每次翻倍，5s 封顶。"""
    return min(5.0, cur * 2)


def _listener_loop():
    """监听线程主循环。退避等待必须是「可被打断」的：登记一变（新视图 attach /
    detach）就要立刻去接新的，不能还睡在退避里——否则新视图最多晚 5 秒才被接上，
    超过 _wait_listen 的等待，首次导航的网络事件会漏（对抗复审实锤：第一版用
    time.sleep，叫不醒）。"""
    backoff = 0.5
    while True:
        with _lock:
            cur = _state["target_id"]
        if not cur:
            _wake.wait()              # 没有登记：等 attach 来叫
            _wake.clear()
            backoff = 0.5
            continue
        if _listener_tick():          # 连接断了 / 连不上，但这个视图仍是登记中的
            if _wake.wait(backoff):   # 退避重连；attach / detach 来了立刻醒
                _wake.clear()
                backoff = 0.5
            else:
                backoff = _next_backoff(backoff)
        else:
            backoff = 0.5             # 登记换掉了：立刻去接新的，不等


def _listener_tick():
    """连上当前登记的视图收事件，直到登记换掉或连接断开。
    返回真 = 这个视图仍是登记中的（需要再来一轮）。"""
    with _lock:
        tid = _state["target_id"]
        gen = _state["gen"]
    if not tid:
        return False
    try:
        with _cdp.CdpSession(_cdp.find_cdp(), tid) as cs:
            cs.send("Runtime.enable")
            cs.send("Log.enable")
            cs.send("Network.enable")
            _listen_mark(gen)        # 接上了：此后新导航的早期事件不会漏
            while cs.collect(60.0, _on_evt, stop=lambda: (
                    _state["target_id"], _state["gen"]) != (tid, gen)) == "done":
                pass
    except Exception as e:
        log.debug("ai_browser 监听线程：连接断开或失败（%r），稍后重连", e)
    with _listen_cv:                 # 这条连接断了：下次导航前要等重新接上
        if _listen_gen[1] == gen:
            _listen_gen[1] = -1
    with _lock:
        return _state["target_id"] == tid


def _arg_text(a):
    if not isinstance(a, dict):
        return ""
    if a.get("value") is not None:
        return str(a["value"])
    return str(a.get("description") or a.get("type") or "")


def _console_item(msg):
    """console / 未捕获异常 / 浏览器日志事件 → 缓冲条目；不是这类返回 None。"""
    m = msg.get("method", "")
    pm = msg.get("params", {}) or {}
    if m == "Runtime.consoleAPICalled":
        lv = pm.get("type", "log")
        return {"t": time.time(), "lv": "warn" if lv == "warning" else lv,
                "text": " ".join(_arg_text(a) for a in pm.get("args", []))}
    if m == "Runtime.exceptionThrown":
        det = pm.get("exceptionDetails", {}) or {}
        return {"t": time.time(), "lv": "error", "text": (
            (det.get("exception") or {}).get("description")
            or det.get("text") or "未捕获异常")}
    if m == "Log.entryAdded":
        en = pm.get("entry", {}) or {}
        lv = "warn" if en.get("level") == "warning" else (en.get("level") or "info")
        return {"t": time.time(), "lv": lv, "text": en.get("text") or ""}
    return None


def _on_evt(msg):
    it = _console_item(msg)
    if it is not None:
        with _hist_lock:
            _console_buf.append(it)
        return
    m = msg.get("method", "")
    pm = msg.get("params", {}) or {}
    rid = pm.get("requestId", "")
    with _hist_lock:
        if m == "Network.requestWillBeSent":
            req = pm.get("request") or {}
            _net_buf[rid] = {"t": time.time(), "url": req.get("url", ""),
                             "method": req.get("method", ""),
                             "type": pm.get("type", ""), "status": None,
                             "size": None, "done": False}
            while len(_net_buf) > _LISTEN_MAX:
                _net_buf.popitem(last=False)
            return
        r = _net_buf.get(rid)
    if r is None:
        return
    if m == "Network.responseReceived":
        r["status"] = (pm.get("response") or {}).get("status")
        r["type"] = pm.get("type") or r["type"]
    elif m == "Network.loadingFinished":
        r["done"] = True
        r["size"] = pm.get("encodedDataLength")
    elif m == "Network.loadingFailed":
        r["done"] = True
        r["status"] = "FAIL:" + str(pm.get("errorText", "err"))


def _console_text(items, tail, level):
    shown, n_err, n_warn = [], 0, 0
    for it in items:
        lv = it.get("lv", "log")
        if lv == "error":
            n_err += 1
        elif lv == "warn":
            n_warn += 1
        if level == "error" and lv != "error":
            continue
        if level == "warn" and lv not in ("warn", "error"):
            continue
        shown.append(it)
    lines = ["统计: error %d, warn %d（缓冲起点=视图最近一次连接）" % (n_err, n_warn)]
    drop = len(shown) - tail
    if drop > 0:
        lines.append("（已省略最早 %d 条，显示最新 %d 条）" % (drop, tail))
    for it in shown[-tail:]:
        lines.append("[%s][%s] %s" % (
            time.strftime("%H:%M:%S", time.localtime(it.get("t") or 0)),
            it.get("lv"), (it.get("text") or "")[:300]))
    return lines


@ai_browser_bp.route("/api/ai_browser/console", methods=["POST"])
@_op
def _console(cs, d):
    tail = max(1, min(200, int(d.get("tail") or 50)))
    level = d.get("level") or "all"
    live = max(0.0, min(30.0, float(d.get("live_seconds") or 0)))
    _ui("ai_browser_op", op="console", text="")
    with _hist_lock:
        items = list(_console_buf)
    lines = _console_text(items, tail, level)
    if live > 0:
        got = []

        def _on(msg):
            if msg.get("method") == "_cdp_disconnected":
                got.append({"t": time.time(), "lv": "error", "text": "〔窗口期内页面断连〕"})
                return
            it = _console_item(msg)
            if it is None:
                return
            got.append(it)
            # 写不写历史，看常驻监听线程此刻接没接上这个视图：接上了，它已经收了
            # 同一条（两条 CDP 会话各收一份事件），再写统计就翻倍；没接上（退避
            # 重连中），这条临时会话就是唯一的来源，不写就丢了（对抗复审实锤）
            with _lock:
                gen = _state["gen"]
            with _listen_cv:
                covered = _listen_gen[1] == gen
            if not covered:
                with _hist_lock:
                    _console_buf.append(it)

        cs.send("Runtime.enable")
        cs.send("Log.enable")
        cs.collect(live, _on)
        lines.append("—— 实时窗口 %ds 收到 %d 条 ——" % (int(live), len(got)))
        lines.extend(_console_text(got, 30, level)[1:])    # [1:]：统计行只留头部那条
    return {"text": "\n".join(lines[:235])}


def _network_text(rows, seconds):
    fail = [r for r in rows if str(r.get("status", "")).startswith("FAIL")]
    bad = [r for r in rows if isinstance(r.get("status"), int) and r["status"] >= 400]
    lines = ["最近 %ds，共 %d 请求 | 失败 %d | 4xx/5xx %d" % (
        int(seconds), len(rows), len(fail), len(bad))]
    fb = fail + bad
    for r in fb[:15]:
        lines.append("  !! %s %s" % (r.get("status"), r["url"][:120]))
    if len(fb) > 15:
        lines.append("  （另有 %d 条失败/异常略）" % (len(fb) - 15))
    fb_ids = {id(r) for r in fb}
    body = [r for r in rows if id(r) not in fb_ids][-40:]
    for r in body:
        st = r.get("status")
        if not r.get("done"):
            st = "[stream]"
        elif not st:
            st = "?"
        sz = ("%dk" % (r["size"] // 1024)) if r.get("size") else ""
        lines.append("%s %s %s %s %s" % (st, r.get("method", ""), r["url"][:120],
                                         r.get("type", ""), sz))
    more = len(rows) - len(fb) - len(body)
    if more > 0:
        lines.append("（另有 %d 条更早的略）" % more)
    return lines


@ai_browser_bp.route("/api/ai_browser/network", methods=["POST"])
@_op
def _network(cs, d):
    seconds = max(1, min(300, int(d.get("seconds") or 10)))
    flt = str(d.get("filter") or "")
    _ui("ai_browser_op", op="network", text=flt[:60])
    since = time.time() - seconds
    with _hist_lock:
        rows = [r for r in _net_buf.values()
                if r["t"] >= since and (not flt or flt in r["url"])]
    return {"text": "\n".join(_network_text(rows, seconds))}


# ---- 登记 / 状态（壳与前端调用）----

@ai_browser_bp.route("/api/ai_browser/attach", methods=["POST"])
def _attach():
    """壳调用：{wc_id, target_id, partition}——主进程对该 guest 取到的 CDP targetId。"""
    d = request.get_json(force=True, silent=True)
    if not isinstance(d, dict):
        d = {}
    tid = str(d.get("target_id") or "").strip()
    if not tid:
        return jsonify({"ok": False, "err": "缺少 target_id"})
    # 分区名必须是 AI 浏览器的：用户自己开的网页 tab 也是 type=webview，只看类型
    # 拦不住。壳凭分区名认视图，这里按同一个名字再核一遍（三处对齐的第三处）
    if str(d.get("partition") or "") != PARTITION:
        return jsonify({"ok": False, "err": "partition 不是 AI 浏览器的分区"})
    # 还得是壳里现存的网页视图（type=webview）：防把工具自己的主页面 target
    # 登记进来。2026-11-26 用户令：所有 CDP 操作都必须用 AI 浏览器完成，
    # 不允许直接操作工具本体——工具界面要操作也得由 AI 浏览器导航到
    # http://127.0.0.1:<port>/ 这个网页上去做。
    try:
        port = _cdp.find_cdp()
        if not any(t.get("id") == tid and t.get("type") == "webview"
                   for t in _cdp.list_targets(port)):
            return jsonify({"ok": False,
                            "err": "target_id 不是现存的网页视图（type=webview）"})
    except DevtoolsError as e:
        return jsonify({"ok": False, "err": "CDP 端口连不上：%s" % e})
    with _lock:
        changed = _state["target_id"] != tid
        _state.update(target_id=tid, wc_id=d.get("wc_id"), ts=time.time())
        _state["gen"] = _state["gen"] + 1 if changed else _state["gen"]
    if changed:
        _hist_clear()       # 换了视图：旧视图的 console/网络历史不再对应
    _listener_start()
    # 下载目录不在这里交给壳：普通网页标签页的下载也走同一套（2026-11-24 用户令），
    # 壳统一向下载中心（src/downloads.py）取，与登记无关
    return jsonify({"ok": True})


@ai_browser_bp.route("/api/ai_browser/detach", methods=["POST"])
def _detach():
    """视图销毁时调用（页面卸载 / guest destroyed）。wc_id 不符 = 迟到的旧
    视图通知，不动新登记。"""
    d = request.get_json(force=True, silent=True)
    if not isinstance(d, dict):
        d = {}
    with _lock:
        wc = d.get("wc_id")
        if (wc is not None and _state.get("wc_id") is not None
                and str(wc) != str(_state["wc_id"])):
            return jsonify({"ok": True, "stale": True})
        _state.update(target_id=None, wc_id=None, ts=0.0)
    _listener_kick()
    return jsonify({"ok": True})


@ai_browser_bp.route("/api/ai_browser/state", methods=["GET"])
def _state_api():
    with _lock:
        on = bool(_state["target_id"])
    return jsonify({"ok": True, "enabled": _enabled(), "attached": on})


# ---- 下载的状态条显示 ----
# 下载登记已独立成模块 src/downloads.py（2026-11-24 用户令：AI 浏览器与普通网页
# 标签页共用的下载中心）。这里只保留一件事：AI 浏览器里的下载要在它的状态条上
# 显示出来（用户看着 AI 操作时能看见「在下载 / 存好了」）。
def _dl_status(rec, event):
    if rec.get("source") != "ai_browser" or event == "updated":
        return      # 普通网页标签页的下载不进 AI 浏览器的状态条；进度帧只给下载面板
    name = rec["filename"]
    if rec["state"] == "completed":
        text = "下载完成：%s（%s）→ 已存到下载目录" % (name, _downloads._fmt_bytes(rec["received"]))
    elif rec["state"] == "cancelled":
        text = "下载已取消：" + name
    elif rec["state"] == "interrupted":
        text = "下载失败：%s（%s）" % (name, rec["error"] or "原因未知")
    else:
        text = "开始下载：" + name
    _ui("ai_browser_op", op="download", text=text)


_downloads.subscribe(_dl_status)
