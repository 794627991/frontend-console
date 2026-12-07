# -*- coding: utf-8 -*-
"""文档服务状态：等待前端回传、索引缓存、视图状态（设计文档 6.4 的 6.4.3–6.4.5）。

三条约束落在本文件里：

1. **等待前端回传**（6.4.3）。后端不能直接调页面，只能经 SSE 广播一条
   `ui_action`，再用 threading.Event 等前端 `POST /api/doc/report_*` 回来。
   超时和成功都要把 `_pending` 里的条目清掉——不清理就是内存泄漏，而且
   前端迟到回传会写进一个已经不存在的等待者。

2. **索引缓存**（6.4.4）。前端解析完回传 {outline, units, revision}，按
   规范化路径缓存在内存。最多 16 个文档，按 revision（大小:修改时间）失效。

3. **视图状态**（6.4.5）。全局一份——应用是单窗口的。

【规模上限】回传的 units 文本总量超过 8MiB 时只收大纲，不收分页文本；
之后对这份文档调 read_document / search_document 会返回「文档过大」。
"""

import os
import secrets
import threading
import time
import uuid

from .doc_anchor import kind_of_path, EXT_KIND, KIND_MD, KIND_TEXT

# ---------- 限制 ----------
WAIT_OPEN = 30.0        # 打开文档：等前端回传大纲
WAIT_SHOW = 15.0        # 定位并高亮
MAX_INDEX_DOCS = 16     # 索引缓存的文档数
MAX_UNITS_BYTES = 8 * 1024 * 1024   # 分页文本总量上限
MAX_FILE_BYTES = 100 * 1024 * 1024  # 单个文件上限（6.4.2 第 5 步）
# 文本类（md / txt / json）单独一道更小的上限。Office 类是整包解析，文本类是整份解码后
# 显示——8MiB 的纯文本已经有几十万行；而分页文本总量过了 MAX_UNITS_BYTES，索引里就只收
# 大纲，再大的文本面板显示了 AI 也读不全。数值与 MAX_UNITS_BYTES 相同是巧合，两个概念
# 各管各的。**面板读文件的那个接口不经过这里**（office_routes 的 /api/office/read 文本
# 分支自己查大小），两边引的是同一个常量——别在任何一边另写一个数字
MAX_TEXT_BYTES = 8 * 1024 * 1024
MAX_OUTLINE_ITEMS = 200
MAX_AT_LEN = 300
MAX_SELECTION_LEN = 2000
MAX_SID_LEN = 128

_PENDING = {}           # req_id -> {"ev": Event, "res": None}
_PENDING_LOCK = threading.Lock()

_INDEX = {}             # 规范化路径 -> {"revision", "info", "units", "ts", "text_ok"}
_INDEX_LOCK = threading.Lock()

# 视图状态：面板正显示哪份、在哪（6.4.5）。sid = 这一份记在哪个会话名下，见 view_set
_VIEW = {"path": "", "kind": "", "at": "", "selection": {"text": ""}, "sid": ""}
_VIEW_LOCK = threading.Lock()


# ================================================================
# 等待前端回传（6.4.3）
# ================================================================

class DocError(Exception):
    """带错误码的失败（6.4.2 的错误码表）。"""

    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code
        self.msg = msg


def new_req_id():
    return uuid.uuid4().hex


def push_ui(action, payload):
    """广播一条 ui_action，**不等回传**。

    用途：`open_document` 命中索引缓存时，前端仍需建标签并定位（a706 评审
    B5：原来直接返回缓存，面板纹丝不动）。没有等待方，但 `sense.js` 的
    分发判据是 `if (item.req_id && ...)`——空串为假会被跳过，所以给一个
    **非空的哨兵 req_id**。前端 `_report` 拿着它回传时后端 `deliver` 找不到
    槽位、返回 404「已超时」，前端本来就忽略这种结果（6.4.3）。
    """
    from src.app_state import _broadcast_to_ai
    d = {}
    d.update(payload or {})
    d["kind"] = "ui_action"
    d["action"] = action
    d["req_id"] = "push-" + new_req_id()
    _broadcast_to_ai(d)


def wait_for(action, payload, timeout, timeout_err=None):
    """推一条 ui_action 给前端，等它回传。

    返回前端回传的 dict；超时返回 {"ok": False, "code": "timeout", ...}。
    **无论成功还是超时都清掉 _pending**——泄漏的条目会让下一次同名请求
    收不到自己的结果（前端回传的 req_id 对不上已超时的条目时就忽略）。
    timeout_err：超时文案，默认是文档面板的那句；网页转 PDF 传自己的。
    """
    from src.app_state import _broadcast_to_ai   # 延迟导入：避免循环依赖

    req_id = new_req_id()
    ev = threading.Event()
    slot = {"ev": ev, "res": None}
    with _PENDING_LOCK:
        _PENDING[req_id] = slot
    try:
        # **先铺 payload 再写固定字段**：payload 里带 kind（文档类型 docx/pdf…），
        # 反过来 update 会把信封的 kind="ui_action" 覆盖成 "docx" —— 前端
        # sense.js 按 kind 分发，帧从此被静默丢弃（实测：广播到了浏览器，
        # 但 AI 侧等满 15 秒超时）。信封字段必须最后写，且这几项不接受覆盖。
        d = {}
        d.update(payload or {})
        d["kind"] = "ui_action"
        d["action"] = action
        d["req_id"] = req_id
        _broadcast_to_ai(d)
        if ev.wait(timeout):
            return slot.get("res") or {}
        # 等满超时了：在锁里再确认一次。deliver 取 slot、写结果、set 现在都在
        # 锁内完成，这里和它互斥——回传恰好赶在这一瞬间的话能拿到结果，以成功
        # 为准（2026-11-30 自审 B-9：原来两边各判各的，后端判超时而前端与壳
        # 认为成功，init / pdf 的副作用已经发生）
        with _PENDING_LOCK:
            late = _PENDING.pop(req_id, None)
        if late and late.get("res") is not None:
            return late["res"]
        return {"ok": False, "code": "timeout", "req_id": req_id,
                "err": timeout_err or
                "文档面板没有响应。请确认 AI 会话页处于打开状态"}
    finally:
        with _PENDING_LOCK:
            _PENDING.pop(req_id, None)


def deliver(req_id, result):
    """前端回传时调。req_id 对不上（已超时被清理）返回 False。

    取 slot、写结果、唤醒，三步都在锁内：与 wait_for 超时路径的清理互斥，
    两边不会同时对同一个槽位各做各的（2026-11-30 自审 B-9）。"""
    with _PENDING_LOCK:
        slot = _PENDING.get(req_id)
        if not slot:
            return False
        slot["res"] = result
        slot["ev"].set()
        return True


# ================================================================
# 网页转 PDF 的令牌（设计 6.7.6）
# ================================================================
# /api/doc/page/* 是给本机的技能脚本调的。别的进程不该能借壳开隐藏窗口跑
# 脚本，所以要求请求头 X-FC-Token 带上会话启动时发的令牌。

_DOC_TOKENS = {}             # token -> {"sid": ..., "ts": ...}
_DOC_TOKEN_LOCK = threading.Lock()


def register_doc_token(sid):
    """给一个 AI 会话发一枚令牌（注入它子进程的 FC_DOC_TOKEN），返回令牌。

    同一会话再次启动进程会换新令牌，旧的当场失效。"""
    tok = secrets.token_hex(32)
    with _DOC_TOKEN_LOCK:
        for t in [t for t, v in _DOC_TOKENS.items() if v.get("sid") == sid]:
            _DOC_TOKENS.pop(t, None)
        _DOC_TOKENS[tok] = {"sid": sid, "ts": time.time()}
    return tok


def revoke_doc_token(sid):
    """会话关闭时作废它的令牌。"""
    with _DOC_TOKEN_LOCK:
        for t in [t for t, v in _DOC_TOKENS.items() if v.get("sid") == sid]:
            _DOC_TOKENS.pop(t, None)


def check_doc_token(token):
    """令牌对不对。对得上返回所属会话 id，否则 None。"""
    if not token or not isinstance(token, str):
        return None
    with _DOC_TOKEN_LOCK:
        v = _DOC_TOKENS.get(token)
    return (v.get("sid") or "") if v else None


# ---------------------------------------------------------------------
# worker → 主进程的内部通道（2026-11-30 自审 R-0）
# ---------------------------------------------------------------------
# 后端默认是双进程：登记令牌的 harness（AI 会话）在 worker，校验令牌的
# /api/doc/page/* 在主进程，而上面那张令牌表是进程内的。真源放在主进程：
# worker 经 /api/doc/page/bridge 把「登记 / 撤销令牌、技能同步状态」送过来。
# 鉴权用主进程拉起 worker 时注入的随机密钥（worker_app._spawn_cmd），
# 主进程自己只留在这一个变量里，不进环境变量。

_INTERNAL_SECRET = ""


def set_internal_secret(secret):
    """主进程拉起 worker 之前调一次。"""
    global _INTERNAL_SECRET
    _INTERNAL_SECRET = str(secret or "")


def check_internal_secret(given):
    """worker 侧通道的鉴权。没设密钥（没有 worker）时一律拒。"""
    if not _INTERNAL_SECRET or not isinstance(given, str):
        return False
    import hmac
    try:
        return hmac.compare_digest(_INTERNAL_SECRET.encode("utf-8"), given.encode("utf-8"))
    except UnicodeEncodeError:
        return False


# 内置技能的同步状态（本地修改 / 冲突 / 禁用 / 未能同步）。同步在 worker 里
# 跑，读它的是主进程的 /api/resources/status，所以同样经 bridge 送过来。

_DOC_SKILLS_STATUS = {}
_DOC_SKILLS_LOCK = threading.Lock()


def set_doc_skills_status(status):
    global _DOC_SKILLS_STATUS
    clean = dict(status) if isinstance(status, dict) else {}
    with _DOC_SKILLS_LOCK:
        _DOC_SKILLS_STATUS = clean


def get_doc_skills_status():
    with _DOC_SKILLS_LOCK:
        return dict(_DOC_SKILLS_STATUS)


def pending_count():
    with _PENDING_LOCK:
        return len(_PENDING)


# ================================================================
# 路径校验（6.4.2，五步，任一步失败立即抛出）
# ================================================================

def validate_path(path, base_dir=None):
    """校验并返回规范化后的绝对路径。失败抛 DocError。"""
    from src.app_state import reject_win_devpath

    p = (path or "").strip()
    if not p:
        raise DocError("invalid_path", "路径为空")
    if reject_win_devpath(p):       # ① Windows 保留设备名（CON 等会永久阻塞）
        raise DocError("invalid_path", "路径包含 Windows 保留设备名")
    # ② 网络路径拒绝（a706 评审 B6 残留：/api/doc/open|show|search|read 的
    #    路径直接来自 AI，`os.path.isfile` 会去建 SMB 连接、带凭据试探）。
    #    `/api/file_info` 那侧早已拒，这里补齐同一口径。
    # 分隔符先归一再判：`/\server\share` 这种混用写法要到 normpath 之后才
    # 显出是 UNC，等到那时已经过了这道检查（2026-11-30 自审 B-2）
    q = p.replace("/", "\\")
    if q.startswith("\\\\") or q.lower().startswith("\\\\?\\"):
        raise DocError("invalid_path", "不支持网络路径（UNC）")
    # ② 相对路径按会话的项目目录补全（MCP 进程的当前目录就是会话目录，
    #    但工具参数里的相对路径要显式补——进程 cwd 不可靠）
    if not os.path.isabs(p):
        base = base_dir or os.getcwd()
        p = os.path.join(base, p)
    p = os.path.normpath(p)
    if p.startswith("\\\\"):       # 补全、规范化之后再判一次
        raise DocError("invalid_path", "不支持网络路径（UNC）")
    # ③ 绝对 + 是文件
    if not os.path.isabs(p):
        raise DocError("invalid_path", "路径不是绝对路径：%s" % path)
    if not os.path.isfile(p):
        raise DocError("not_found", "文件不存在：%s" % p)
    # ④ 扩展名白名单
    kind = kind_of_path(p)
    if not kind:
        ext = os.path.splitext(p)[1].lower().lstrip(".")
        raise DocError("unsupported_type", "不支持的文档类型：.%s" % ext)
    # ⑤ 体积上限（文本类更小，见 MAX_TEXT_BYTES）
    try:
        size = os.path.getsize(p)
    except OSError as e:
        raise DocError("not_found", "无法读取文件：%s" % e)
    if size > max_file_bytes(kind):
        if kind in (KIND_MD, KIND_TEXT):
            raise DocError("too_large", "文本文件超过 8MB 上限，请用编辑器打开")
        raise DocError("too_large", "文件超过 100MB 上限")
    return p, kind


def max_file_bytes(kind):
    """这种类型的单文件上限（validate_path 第 ⑤ 步的判据）。要按类型问上限的地方调这里，
    不要把 MAX_FILE_BYTES 当成对所有类型都成立的那个数。"""
    return MAX_TEXT_BYTES if kind in (KIND_MD, KIND_TEXT) else MAX_FILE_BYTES


def revision_of(path):
    """`大小:修改时间毫秒`（6.1.8）。取不到返回空串。"""
    try:
        st = os.stat(path)
        return "%d:%d" % (st.st_size, int(round(st.st_mtime * 1000)))
    except OSError:
        return ""


# ================================================================
# 索引缓存（6.4.4）
# ================================================================

def _key(path):
    return os.path.normcase(os.path.abspath(path))


def index_store(path, revision, info, units):
    """存前端回传的解析结果。units 超预算时只收大纲。"""
    units = units or []
    # 估一下分页文本的体量（UTF-8 字节）
    total = 0
    for u in units:
        t = u.get("text") or ""
        total += len(t.encode("utf-8", "replace"))
        if total > MAX_UNITS_BYTES:
            break
    text_ok = total <= MAX_UNITS_BYTES
    # **截断要留痕**（a706 评审 B5：原来 8000 条以上静默切掉，AI 读到的
    # 是残缺文档却毫不知情）。记下原始条数与是否被截，read_document 据此
    # 在文末如实提示。
    units_raw_count = len(units)
    _cap = MAX_OUTLINE_ITEMS * 40
    units_truncated = units_raw_count > _cap
    if units_truncated:
        units = units[:_cap]
    entry = {
        "revision": revision or "",
        "info": info or {},
        "units": units if text_ok else [],
        "units_raw_count": units_raw_count,
        "units_truncated": units_truncated,
        "ts": time.time(),
        "text_ok": text_ok,
    }
    k = _key(path)
    with _INDEX_LOCK:
        _INDEX[k] = entry
        # 超过上限：淘汰最久没被用的（按 ts）
        if len(_INDEX) > MAX_INDEX_DOCS:
            order = sorted(_INDEX.items(), key=lambda kv: kv[1].get("ts", 0))
            for kk, _ in order[:len(_INDEX) - MAX_INDEX_DOCS]:
                _INDEX.pop(kk, None)
    return entry


def index_get(path, revision=None):
    """取缓存。给了 revision 且与缓存不符时视为失效（顺手清掉）。"""
    k = _key(path)
    with _INDEX_LOCK:
        e = _INDEX.get(k)
        if not e:
            return None
        if revision is not None and e.get("revision") != revision:
            _INDEX.pop(k, None)
            return None
        e["ts"] = time.time()
        return dict(e)


def index_drop(path):
    with _INDEX_LOCK:
        _INDEX.pop(_key(path), None)


def index_count():
    with _INDEX_LOCK:
        return len(_INDEX)


# ================================================================
# 视图状态（6.4.5）
# ================================================================

def view_get():
    with _VIEW_LOCK:
        return dict(_VIEW)


def view_set(path, kind, at, selection, sid=""):
    """整份覆写。``sid``：面板里正显示的这一份记在哪个会话名下——前端上报时的当前
    会话（主界面文档标签不属于任何会话，是空串）。自动打开判「面板里已经是这一份」
    要用它：面板里那一份属于别的会话时，不算「发起这次打开的那个会话的面板里已经
    有了」。path 与 sid 永远来自同一次上报，不传就是空串。"""
    with _VIEW_LOCK:
        _VIEW["path"] = path or ""
        _VIEW["kind"] = kind or ""
        _VIEW["at"] = (at or "")[:MAX_AT_LEN]
        sel = (selection or {}).get("text") if isinstance(selection, dict) else ""
        _VIEW["selection"] = {"text": (sel or "")[:MAX_SELECTION_LEN]}
        _VIEW["sid"] = str(sid or "")[:MAX_SID_LEN]


def reset_all():
    """测试用：清空全部进程内状态（等待表、索引、视图、令牌、内部密钥、同步状态）。"""
    global _INTERNAL_SECRET
    with _PENDING_LOCK:
        _PENDING.clear()
    with _INDEX_LOCK:
        _INDEX.clear()
    with _VIEW_LOCK:
        _VIEW.update({"path": "", "kind": "", "at": "", "selection": {"text": ""}, "sid": ""})
    with _DOC_TOKEN_LOCK:
        _DOC_TOKENS.clear()
    with _DOC_SKILLS_LOCK:
        _DOC_SKILLS_STATUS.clear()
    _INTERNAL_SECRET = ""
