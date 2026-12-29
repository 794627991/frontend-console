# -*- coding: utf-8 -*-
"""按进程号认「是哪个会话的 AI 在调用」。

浏览器那组工具（browser_* / devtools_*）所在的 MCP 进程是工程在建会话时随提问工具的 server
一起下发的（askmcp._tool_server_spec）：它的环境里没有会话号——不像提问工具那个 server 带着
HARNESS_SID——没法从环境变量直接认出是哪个会话。

能认的是进程关系：MCP 进程是基座进程的子进程（中间也许隔着一层启动脚本），基座进程是会话的
进程。MCP 进程发请求时带上自己的父进程号，这里沿着父进程链往上找，命中哪个会话的进程号，
调用就是那个会话发起的。基座换了进程（停止后重拉、换代），MCP 进程随之重启，关系始终成立。

会话表只在 worker 进程里有内容（会话引擎在那一头）；浏览器端点在主进程，那里的表是空的——
所以拆成两步：先拍进程快照得到父进程链（chain_of，哪个进程拍都一样），再拿链去查会话表
（sid_in_chain）。主进程在本进程的表里查不到时，带着链去问 worker（ai_browser._sid_from_worker
→ harness_bp 的 /api/harness/internal/caller_sid，那一头查表用的也是 sid_in_chain）。

认不出的情形如实返回空串，调用方按「不知道是谁发起的」处理：请求来自别的工具里的同一个
MCP（会话表里没有它的祖先），或者系统不是 Windows（没有进程快照）。
"""
import os
import threading

_lock = threading.Lock()
_entry_cls = None       # 进程快照的条目结构（Windows 专有，首次用到才建）


def _snapshot_parents():
    """整张「进程号 → 父进程号」表，取自这一刻的进程快照。取不到、或不在 Windows 上，返回空表。"""
    global _entry_cls
    if os.name != "nt":
        return {}
    try:
        import ctypes
        from ctypes import wintypes

        with _lock:
            if _entry_cls is None:
                class _Entry(ctypes.Structure):
                    _fields_ = (("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                                ("th32ProcessID", wintypes.DWORD),
                                ("th32DefaultHeapID", ctypes.c_size_t),
                                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                                ("th32ParentProcessID", wintypes.DWORD),
                                ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                                ("szExeFile", wintypes.WCHAR * 260))
                _entry_cls = _Entry
            entry_cls = _entry_cls
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # 句柄与指针宽度的声明不能省：64 位上默认按 32 位整数截断，句柄就错了
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        k32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(entry_cls))
        k32.Process32FirstW.restype = wintypes.BOOL
        k32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(entry_cls))
        k32.Process32NextW.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        k32.CloseHandle.restype = wintypes.BOOL
        snap = k32.CreateToolhelp32Snapshot(0x2, 0)          # TH32CS_SNAPPROCESS
        if not snap or snap == wintypes.HANDLE(-1).value:
            return {}
        table = {}
        try:
            e = entry_cls()
            e.dwSize = ctypes.sizeof(entry_cls)
            more = k32.Process32FirstW(snap, ctypes.byref(e))
            while more:
                table[int(e.th32ProcessID)] = int(e.th32ParentProcessID)
                more = k32.Process32NextW(snap, ctypes.byref(e))
        finally:
            k32.CloseHandle(snap)
        return table
    except Exception:
        return {}


def ancestors(pid, limit=8):
    """这个进程和它往上的祖先：[自己, 父, 祖父, …]，最多往上 limit 层。父进程已经不在（或表里
    指回自己、兜成圈）就停在断处。"""
    out = [int(pid)]
    table = _snapshot_parents()
    cur = int(pid)
    for _ in range(limit):
        p = table.get(cur)
        if not p or p == cur or p in out:
            break
        out.append(p)
        cur = p
    return out


def chain_of(raw):
    """raw 这个进程和它往上的祖先（父进程链）；认不了返回空表。raw 是那个进程报来的自己
    （或它上一级）的进程号。调用方拿着链去问持有会话表的进程。"""
    try:
        pid = int(str(raw or "").strip() or 0)
    except ValueError:
        return []
    if pid <= 0:
        return []
    return ancestors(pid)


def sid_in_chain(chain):
    """父进程链命中本进程会话表里的哪个会话：返回会话号；认不出返回空串。"""
    if not chain:
        return ""
    pids = set(int(x) for x in chain)
    from .consts import _sessions, _sessions_lock
    with _sessions_lock:
        for sid, s in list(_sessions.items()):
            if getattr(getattr(s, "_proc", None), "pid", None) in pids:
                return sid
    return ""


def session_sid_of(raw):
    """拉起某个进程的 CLI 属于哪个会话（只查本进程的会话表）：返回会话号；认不出返回空串。"""
    return sid_in_chain(chain_of(raw))
