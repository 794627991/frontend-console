# -*- coding: utf-8 -*-
"""首启自动准备：打开工具后把还没就绪的外部资源自动装好，用户不用点任何东西。

用户令（2026-12-05）：「所有资源都要自动安装……一定要尽可能小白」。装什么、按什么
顺序，看依赖清单（catalog.auto_order）；怎么装看 res_install（在线下载免安装包、
解压进工具目录）。本模块只管「这一轮该做什么」和「做到哪了」：

  · 计划（snapshot / plan）：逐项看它此刻就绪了没有，没就绪的为什么不做
      ready        已经就绪
      do           这一轮要装
      gave_up      失败太多次，不再自动重试（状态中心里可以手动重试）
      user_skipped 用户说过不装这一项
      unsupported  这个形态下没有安装通道（随安装包自带却缺了 = 安装包不完整）
  · 进度记在 工具目录\\offline_runtime\\.setup_state.json：每项的状态、失败次数、
    最后一次的失败原因。卸载时随工具目录里的其它东西一起保留，升级后不会从头再来
  · 无网静默跳过：要下载而网络不通，这一轮什么都不做、也不记失败——下次打开再试。
    永不阻断启动
  · 失败重试有上限：同一项自动失败 MAX_TRIES 次就不再试（否则每次打开都要白等
    一遍下载超时），等用户在网络好了之后点一下重试
  · 用户能控制：暂停 / 继续 / 跳过某项 / 重试某项，以及总开关（config 的
    auto_prepare，默认开）

真正跑安装的是接口层（res_api，与设置页的手动安装共用一个任务槽和进度通道）。
打开工具时自动开始的那一下由前端页面加载时发起（resources.js 的 autoStart，
请求带 auto 标记）；「暂停了 / 关了开关就不再自动开始」这两道门守在接口层
（res_api 的 start 分支）——发起方可能不止一个，门只认后端这一处。
**不要给它登记启动后置钩子**：默认的双进程形态下主进程不调 start_boot_hooks
（server.py 只在单进程形态调，worker 进程又不导入 res_api），主进程侧的钩子
永远不会执行——对抗评审（2026-12-06）实锤过一次这样的死路径。"""
import json
import os
import threading
import time

from src import app_state as _st
from . import catalog

STATE_NAME = ".setup_state.json"
MAX_TRIES = 3                 # 同一项自动失败这么多次就不再自动重试
_NET_TTL = 300.0              # 「网络通不通」的结论缓存 5 分钟，别每问一次探一次
_LOCK = threading.RLock()
_NET = {"at": 0.0, "ok": None}

READY, DO, GAVE_UP, USER_SKIPPED, UNSUPPORTED = ("ready", "do", "gave_up", "user_skipped", "unsupported")


# ---------------------------------------------------------------- 开关与状态文件

def enabled():
    """设置里的「打开时自动准备环境」；没设过就是开。"""
    try:
        v = _st._load_config().get("auto_prepare")
        return True if v is None else bool(v)
    except Exception:
        return True


def set_enabled(on):
    """写开关（单事务写 config；写不进去返回 False）。"""
    try:
        ok, _err = _st.cfg_commit(lambda d: d.__setitem__("auto_prepare", bool(on)))
        return bool(ok)
    except Exception:
        return False


class PrepareRefused(RuntimeError):
    """测试进程没有指定落点，拒绝写。"""


def state_path():
    from .res_install import runtime_root
    return os.path.join(runtime_root(), STATE_NAME)


def _writable(p):
    """这份状态该不该由当前进程写到路径 p。正常运行的工具：该。测试进程：只有落点
    明确指进了沙箱（测试隔离的数据目录或临时目录之下）才写——没指的话它会落在真实的
    offline_runtime 里，把测试结果记进用户机器（与 doc_tools.SyncRefused 同一道防线）。

    **路径由调用方取好传进来，判的就是写的这一个**：这里要是自己再取一次，判与写
    之间路径就可能变了（测试里 monkeypatch 一还原、后台线程正好卡在中间——真发生过，
    一份测试状态落进了真实的工具目录）。"""
    if not _st.FC_TEST_ISOLATED:
        return True
    import tempfile
    p = os.path.normcase(os.path.realpath(p))
    for root in (_st.STATE_DIR, tempfile.gettempdir()):
        r = os.path.normcase(os.path.realpath(root)).rstrip("\\/")
        if r and (p == r or p.startswith(r + os.sep)):
            return True
    return False


def _empty():
    return {"v": 1, "paused": False, "items": {}, "net_wait": ""}


def read_state():
    p = state_path()
    try:
        with open(p, encoding="utf-8-sig") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("items", {}), dict):
            d["paused"] = bool(d.get("paused"))      # 手改过的文件里可能是 1 / "yes"
            d.setdefault("items", {})
            d["items"] = {k: v for k, v in d["items"].items() if isinstance(v, dict)}
            return d
    except Exception:
        pass
    return _empty()


def write_state(d):
    """原子写（临时文件 + 带等待的换名）。"""
    p = state_path()                       # 只取这一次：判的和写的必须是同一个路径
    if not _writable(p):
        raise PrepareRefused("测试进程没有指定准备状态的落点（%s 在沙箱之外），拒绝写" % p)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = "%s.%d.%d.tmp" % (p, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    _st.replace_retry(tmp, p, budget=_st.REPLACE_WAIT)


def _update(fn, res=None):
    """读-改-写整段上锁；fn(d) 就地改。返回改完的状态（写不进去就返回没改的那份）。

    写不进去有两种，都不往外抛：测试进程没指定落点（PrepareRefused），或工具目录
    真的写不了（只读盘、装在没有写权限的目录——OSError）。调用方里有后台线程
    （装完记结果）和界面请求（暂停 / 跳过），抛出去分别是线程里的未处理异常和 500。
    调用方要知道「到底写上没有」就传一个列表进来，结果回填在 res[0]。"""
    with _LOCK:
        d = read_state()
        fn(d)
        written = True
        try:
            write_state(d)
        except (PrepareRefused, OSError):
            written = False
            d = read_state()
        if res is not None:
            res.append(written)
        return d


def _int(v):
    """状态文件里的失败次数。手改坏的（"abc"、null）当 0——一份坏文件不该让
    状态接口变成 500（read_state 的自愈只管到了「每一项是不是对象」这一层）。"""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return 0
    return max(0, n)


def mark_item(kind, status, err="", by="auto"):
    """一项做完了：ok / failed / skipped。失败次数只在失败时累加，成功与手动重试清零。"""
    def _m(d):
        rec = d["items"].setdefault(kind, {})
        rec.update({"status": status, "err": (err or "")[:400], "by": by,
                    "at": time.strftime("%Y-%m-%d %H:%M:%S")})
        tries = _int(rec.get("tries"))
        rec["tries"] = tries + 1 if status == "failed" else (tries if status == "skipped" else 0)
    return _update(_m)


def set_user(kind, skipped, res=None):
    """用户说这一项不装 / 取消之前的「不装」。res 见 _update。"""
    def _m(d):
        rec = d["items"].setdefault(kind, {})
        if skipped:
            rec["user"] = "skip"
        else:
            rec.pop("user", None)
            rec["tries"] = 0
    return _update(_m, res)


def retry(kind, res=None):
    """手动重试：失败次数清零、上次的失败原因擦掉，这一轮重新排进去。res 见 _update。"""
    def _m(d):
        rec = d["items"].setdefault(kind, {})
        rec["tries"] = 0
        rec.pop("user", None)
        rec.pop("err", None)
        rec["status"] = "pending"
    return _update(_m, res)


def set_paused(on, res=None):
    """res 见 _update。"""
    return _update(lambda d: d.__setitem__("paused", bool(on)), res)


def mark_wait_net():
    return _update(lambda d: d.__setitem__("net_wait", time.strftime("%Y-%m-%d %H:%M:%S")))


def clear_wait_net():
    """这一轮真的开工了：上一次「没有网络」的记录作废。它只写不清的话，之后不管
    下载了多少，状态卡都还说「上次打开时没有网络，这次没有下载」。写不进去不算事。"""
    return _update(lambda d: d.pop("net_wait", None))


# ---------------------------------------------------------------- 计划

def _probe_map(kinds):
    """这些项此刻的探测结论 {kind: ok / unknown / missing}。

    走 res_boot.probe_all（与 /api/resources/status 同一个入口、同一份缓存）：状态中心
    每隔几秒就要一份全貌，每来一次就逐项起子进程（git --version、claude --version…）
    受不了；缓存里没有的才真探，真探也是并行的。没有探测函数的项按 missing；
    没结论（unknown）不算没装。整个探测出异常时返回空表（各项按 missing 走）。"""
    from .res_boot import probe_all, _PROBES
    want = [k for k in kinds if k in _PROBES]
    if not want:
        return {}
    try:
        rep = probe_all(use_cache=True, kinds=want)
    except Exception:
        return {}
    out = {}
    for it in (rep or {}).get("items") or []:
        st = it.get("state")
        out[it.get("kind")] = st if st in ("ok", "unknown") else "missing"
    return out


def probe_state(kind):
    """一项此刻的探测结论：ok / unknown / missing。探测自己出错按 unknown（不把它当没装）。"""
    return _probe_map([kind]).get(kind, "missing")


def snapshot(frozen=None):
    """给界面的一份全貌：开关、是否暂停、每一项此刻的状态与这一轮的动作。

    每项：probe（此刻探到的事实）、action（这一轮对它做什么）、why（一句话说明）、
    err（上一次没装成的原始原因——界面上翻译成能照着做的话，见前端 auto-prepare.js）。"""
    from .res_boot import install_channels, _electron_needed
    st = read_state()
    kinds = []
    for kind in catalog.auto_order(frozen):
        if kind == "electron" and not _electron_needed():
            continue
        kinds.append(kind)
    probes = _probe_map(kinds)
    order = []
    for kind in kinds:
        it = catalog.get(kind) or {}
        rec = st["items"].get(kind) or {}
        probe = probes.get(kind, "missing")
        _off, online = install_channels(kind)
        failed = rec.get("status") == "failed"
        tries = _int(rec.get("tries"))
        if probe in ("ok", "unknown"):
            action, why = READY, "已就绪" if probe == "ok" else "探测没有结论（多半已经装了）"
        elif rec.get("user") == "skip":
            action, why = USER_SKIPPED, "你说过先不装它"
        elif failed and tries >= MAX_TRIES:
            action, why = GAVE_UP, "已经自动试了 %d 次都没装成，不再自动重试" % tries
        elif not online:
            action, why = UNSUPPORTED, "这个版本里装不了它（随安装包自带，缺了请重新安装）"
        else:
            action, why = DO, "上次没装成，这次再试" if failed else "还没装"
        order.append({
            "kind": kind, "name": it.get("name", kind), "effect": it.get("effect", ""),
            "probe": probe, "action": action, "why": why,
            "tries": tries, "err": rec.get("err", ""),
            "status": rec.get("status", ""), "at": rec.get("at", ""),
            "user_skipped": rec.get("user") == "skip",
            "download_mb": round(int(it.get("size") or 0) / 1048576.0),
        })
    return {"enabled": enabled(), "paused": bool(st.get("paused")),
            "net_wait": st.get("net_wait", ""), "max_tries": MAX_TRIES, "order": order}


def plan(frozen=None):
    """这一轮要装的项，按清单的顺序。"""
    return [x for x in snapshot(frozen)["order"] if x["action"] == DO]


# ---------------------------------------------------------------- 网络

def _reach(url, timeout=12.0):
    """对一个真实包文件发 Range 请求（只发 HEAD 会被一些镜像站放行、真下载却 403）。"""
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Range": "bytes=0-0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            ok = r.status in (200, 206, 301, 302)
            r.read(1)
            return ok
    except Exception:
        return False


def _urls_of(kind):
    """这一项开工前拿来探网络的候选地址（首选 + 官方兜底，见 res_install.download_urls）；
    这一项不需要网络就返回空表。每一项都按它**真实要走的网络通道**探——早前对
    源码形态的几项（pip 装的依赖、文档运行时）一律跳过，只剩这几项的一轮就恒报
    「网通」：无网时照装、失败照记次数，三次之后不再自动装（对抗评审 2026-12-06）。
    pip 装的依赖没有「一个包」可探：探它要用的 pip 源。"""
    from .res_install import download_urls, _mirrors
    if kind == "pydeps":
        idx = _mirrors().pip_index_list()
        return [idx[0], idx[-1]] if idx else []
    return list(download_urls(kind))


def net_ok(todo, force=False, alive=None):
    """要下载的话，网络通不通：拿这一轮第一个需要网络的项，试它的首选地址与官方地址，
    有一个能拿到真实字节就算通。结论缓存 5 分钟。

    force：不看缓存、现在就探。**用户手动点的（重试 / 现在开始 / 继续）必须带它**——
    「不通」的结论存 5 分钟，期间用户联上了网再点重试，吃缓存的话瞬间又是「没网络」，
    什么都没下（对抗评审 2026-12-06）。

    alive：等这个结论的人还在不在等（None = 没人盯着，照常）。等的人已经走了（用户在
    探测途中点了取消）就不记缓存：这份结论是十几秒前开探的，记下来会盖掉之后刚探到
    的新结论。见 res_api._probe_net。

    测试进程不探（探就是联网）：直接当通——要测「无网」那条路就把它换掉。"""
    if _st.FC_TEST_ISOLATED:
        return True
    now = time.time()
    if not force and _NET["ok"] is not None and now - _NET["at"] < _NET_TTL:
        return _NET["ok"]
    ok = None
    for x in todo:
        kind = x["kind"] if isinstance(x, dict) else x
        urls = _urls_of(kind)
        if not urls:
            continue
        ok = _reach(urls[0]) or _reach(urls[-1])
        break
    if ok is None:
        ok = True                              # 这一轮没有需要网络的：不需要网络
    if alive is not None and not alive():
        return ok                              # 没人等它了：只把结论交回去，不记
    _NET.update(at=now, ok=ok)
    return ok


def needs_download(todo):
    """这一轮要不要网络：有一项要下载、或要联 pip 源就要。"""
    for x in todo:
        kind = x["kind"] if isinstance(x, dict) else x
        if _urls_of(kind):
            return True
    return False


def runtime_writable():
    """工具目录能不能写——自动准备要把东西装进 offline_runtime。返回 (能不能, 写不了的
    原因)。写不了（只读盘、装在没有写权限的目录）就别开工：下了也落不了位，几百 MB
    白下，失败次数也记不进状态文件。判法与安装器探下载目录同口径：在目标目录里建一个
    临时文件，关掉即删。测试进程沿用 _writable 那道闸——落点不在沙箱里就不去碰它。"""
    from .res_install import runtime_root
    import tempfile
    d = runtime_root()
    if not _writable(os.path.join(d, STATE_NAME)):
        return True, ""
    try:
        os.makedirs(d, exist_ok=True)
        with tempfile.TemporaryFile(prefix="w_", dir=d):
            return True, ""
    except OSError as e:
        return False, str(e)
