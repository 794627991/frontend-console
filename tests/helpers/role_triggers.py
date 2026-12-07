# -*- coding: utf-8 -*-
"""角色子进程里的行为触发器与哨兵（角色化测试第 3 层：行为链）。

由 tests/helpers/role_child.py 在**真实入口走完之后**按路径加载；清单由父进程下发
（tests/test_role_behavior.py 从源码扫描算出），这里只负责「照着做、报事实、不下结论」。

两件事：

1. 查表（B1）：对清单里的每个能力做 ``capability.lookup``，报「查没查到、缺哪些属性」。
   P1 的形态是「同一次查表只在 worker 里落空」，所以判断必须在这个进程里做。
2. 触发（B2）：调用跨进程直接依赖点所在的函数，观察它有没有真的连到目标模块。

第 2 件的证据分两层，缺一不可：

- **哨兵命中**。触发之前把目标模块上「该函数实际会调用的名字」换成记录器：被调到就记
  一次，然后照原样转调（或按登记截断、返回指定值）。函数内的 ``from X import y`` 取的
  是模块属性的**当前值**，所以拿到的就是记录器——命中即证明「这个点连到了真实模块上的
  那个名字」。它与机器上装没装某个资源无关：``_detect_bili_cmd`` 在内置运行时没装时，
  依赖点走通与坏掉的返回值一模一样，只看返回值分不出来；看命中分得出来。
- **行为判别**。透传记录器下函数照常跑完，观察值（令牌有没有注销、上传成没成功、
  返回的目录在不在沙箱内）由父进程的登记表判。

常量（``from X import _UPLOAD_DIR``）没法记录「被读取」，换成哨兵串，由观察值带回。

这里的触发器一律不拉起外部命令：会走到用户本机 node / npm 的路径，触发前把
``shutil.which`` 指成找不到（找不到就不执行任何命令）；role_child 顶部另有硬闸门兜底。

**目标域不在时**（角色化测试第 4 层 D6，清单的 ``d6`` 段）：把依赖点所在的函数原样再
调用一次，报原始观察值，怎么判留给父进程（登记表每条的 lack）。不复用上面的触发器——
它们自己要 import 目标域的模块（登记令牌、塞会话元数据），目标域没了就先崩在触发器里。
"""

import base64
import functools
import importlib
import os
import shutil
import sys
import tempfile
import threading
import types

SENTINEL_PREFIX = "@@fc-sentinel:"
# D6 的桩会话手里塞的假令牌：doc 不在时没法经 doc_store 登记，直接塞串
LACK_TOKEN = "fc-lack-token"


def sentinel_value(module, name):
    """常量哨兵串：父进程的判别函数用同一个式子拼出来比对。"""
    return "%s%s.%s@@" % (SENTINEL_PREFIX, module, name)


def _note(hits, callers, key):
    """记一次命中，连「是谁调的」一起记：帧 0 是本函数、1 是记录器、2 是调用方。"""
    hits[key] = hits.get(key, 0) + 1
    callers.setdefault(key, set()).add(sys._getframe(2).f_code.co_name)


def plant(sentinels):
    """把清单里的名字换成记录器。返回 (hits, callers, noncallable, skipped, restore)。

    sentinels: [{"module": "src.x.y", "names": ["a", "b"], "block": {"a": 返回值}}]
    - block 里有的名字：记一次命中、返回给定值、不调原函数（原函数有不该在这里发生的
      副作用：写配置、起清理线程、重探外部命令）
    - 其余可调用的名字：记一次命中、转调原函数
    - 不可调用的名字：换成哨兵串，记进 noncallable
    skipped：目标模块上不存在的名字（源码改了、清单没跟上——由父进程报）

    callers 记的是**直接调用记录器的函数名**。证据要精确到这一步：session.close() 与
    kill_proc() 都调 doc_tools.revoke_token 撤同一个令牌——只看「命中过至少一次」，
    close() 里那条依赖坏没坏根本分不出来（kill_proc 紧接着会把令牌撤掉，行为完全等价）。"""
    hits, callers, noncallable, skipped, undo = {}, {}, [], [], []
    for s in sentinels:
        mod = importlib.import_module(s["module"])
        block = s.get("block") or {}
        for name in s["names"]:
            key = "%s.%s" % (s["module"], name)
            if not hasattr(mod, name):
                skipped.append(key)
                continue
            orig = getattr(mod, name)
            if name in block:
                val = block[name]

                def rec(*a, _k=key, _v=val, **k):
                    _note(hits, callers, _k)
                    return _v
            elif callable(orig):
                @functools.wraps(orig)
                def rec(*a, _o=orig, _k=key, **k):
                    _note(hits, callers, _k)
                    return _o(*a, **k)
            else:
                def rec(_mod=mod, _name=name, _key=key):
                    setattr(_mod, _name, sentinel_value(s["module"], _name))
                    noncallable.append(_key)
                rec()
                undo.append((mod, name, orig))
                continue
            setattr(mod, name, rec)
            undo.append((mod, name, orig))

    def restore():
        for mod, name, orig in reversed(undo):
            try:
                setattr(mod, name, orig)
            except Exception:
                pass
    return hits, callers, noncallable, skipped, restore


# ---------------------------------------------------------------- 触发器
# 签名统一 (st, app, client) → 可 JSON 化的观察值。判断留给父进程的登记表。

def _no_external_node():
    """``shutil.which`` 临时指成找不到 node / npm（见模块说明）。用法：
    orig = _no_external_node() … finally: shutil.which = orig"""
    import shutil
    orig = shutil.which
    shutil.which = lambda *a, **k: None
    return orig


def t_doc_deps(st, app, client):
    """doc/doc_tools.py::_res_boot、_skills_repo：两个函数原样返回模块对象。"""
    from src.doc import doc_tools as dt
    rb = dt._res_boot()
    sr = dt._skills_repo()
    return {"res_boot": {"is_module": rb is sys.modules.get("src.res.res_boot"),
                         "app_dir": rb.app_dir() if rb is not None else None},
            "skills_repo": {"is_module": sr is sys.modules.get("src.harness.skills_repo")}}


def _stub_session(hs, sid, token=None):
    """用 ``__new__`` 造桩会话而不是 ``__init__``：构造函数会建事件日志、读配置，那不是
    这些方法依赖的东西；它们要的属性一个个点名写在这里，缺一个就是 AttributeError
    （比「构造函数将来多做了什么」稳定）。本进程没有内部密钥，``in_worker()`` 为假，
    令牌登记 / 撤销走本进程的表。token 直接塞，不经 doc_store。"""
    s = hs.HarnessSession.__new__(hs.HarnessSession)
    s.sid, s.session_id, s._doc_token = sid, None, token
    s._start_lock = threading.RLock()
    s._busy_lock = threading.RLock()
    s._inbox_lock = threading.Lock()
    s.ask_lock, s.ask = threading.Lock(), None
    s.alive, s.busy, s._proc = True, False, None
    s._held, s._bg_tasks = False, {}
    s._bg_shells, s._bg_tool_desc = {}, {}
    s._closed, s._pump_timer = False, None
    return s


def t_session_doc_chain(st, app, client):
    """harness/session.py::_doc_env、kill_proc、close：令牌的一生。

    三个点的观察**互不依赖**：kill_proc / close 用的令牌直接在令牌表里登记，不经
    _doc_env。串成一条链（先 _doc_env 注册、再 kill、再 close）的话，_doc_env 那一点
    坏了会连带让另两点的前置条件不成立——沙箱变异就分不清红的是哪一个。

    给会话拼文档环境会把离线资源的落点算进去，2026-12-07 起还会在把路径交给会话之前补放
    LibreOffice 自带的运行库（res_boot.applocal_crt）：落点指到沙箱里——不去碰机器上真实
    的工具目录，结果也不取决于这台机器装没装（子进程默认从真实工程导入，它眼里的工具
    目录就是用户那个；漏了这一步由 role_child 的工具目录闸门报出来）。"""
    from src.doc import doc_store as ds
    from src.doc import doc_tools as dt
    from src.harness import session as hs

    def armed(sid):
        """带着一枚有效令牌的桩会话。"""
        return _stub_session(hs, sid, token=ds.register_doc_token(sid))

    def after(tok, s):
        """tok 是动作之前会话手里的令牌（动作之后 _doc_token 已被清空，只能先取）。"""
        return {"had_token": bool(tok), "cleared": s._doc_token is None,
                "revoked": bool(tok) and ds.check_doc_token(tok) is None}

    out = {}
    s = _stub_session(hs, "role-behavior-docenv")
    real_root = dt.runtime_root
    dt.runtime_root = lambda: os.path.join(st.STATE_DIR, "fc-runtime-%d" % os.getpid())
    try:
        env = s._doc_env({})
    finally:
        dt.runtime_root = real_root
    tok = s._doc_token
    out["doc_env"] = {"token": bool(tok),
                      "env_token": bool(tok) and env.get("FC_DOC_TOKEN") == tok,
                      "valid": bool(tok) and ds.check_doc_token(tok) == s.sid}
    s = armed("role-behavior-kill")
    tok = s._doc_token
    s.kill_proc()
    out["kill"] = after(tok, s)
    s = armed("role-behavior-close")
    tok = s._doc_token
    s.close()
    out["close"] = after(tok, s)
    return out


def t_doc_panel_hook(st, app, client):
    """harness/session.py::_doc_panel_hook：自动打开认的类型与打开入口。

    ``open_in_panel`` 被换成记录器（转调原函数）：钩子返回的闭包 ``panel_opener`` 亲自
    调到它才有调用者证据。传一个不存在的路径——真实的 open_in_panel 走到路径校验就
    返回 False，不推前端、不等回传（这个进程里没有页面）。路径取在沙箱里（带进程号，
    必然不存在）：不去碰机器上任何真实位置，结果也不取决于这台机器有没有哪个盘。"""
    from src.harness import session as hs
    s = _stub_session(hs, "role-behavior-panelhook")
    exts, images, opener = s._doc_panel_hook()
    nope = os.path.join(st.STATE_DIR, "fc-no-such-dir-%d" % os.getpid(), "x.pptx")
    res = opener(nope) if callable(opener) else None
    return {"panel_hook": {"exts": sorted(exts), "images": sorted(images),
                           "opener": callable(opener),
                           "rejected": isinstance(res, tuple) and res[0] is False
                           and "文件不存在" in str(res[1])}}


def t_proxy_deps(st, app, client):
    """net/proxy.py::_bili_runtime_dir、_detect_bili_cmd。"""
    from src.net import proxy as px
    d = px._bili_runtime_dir()
    orig = _no_external_node()
    try:
        node, entry, err = px._detect_bili_cmd()
    finally:
        import shutil
        shutil.which = orig
    return {"runtime_dir": d, "detect": {"ok": bool(node and entry), "err": err}}


def t_bili_reprobe(st, app, client):
    """res/res_install.py::_bili_reprobe（主进程里）。``bili_reprobe`` 被截断，不重探。"""
    from src.res import res_install as ri
    msgs = []
    orig = _no_external_node()
    try:
        ri._bili_reprobe(msgs.append)
    finally:
        import shutil
        shutil.which = orig
    return {"msgs": msgs}


def t_harness_upload(st, app, client):
    """harness/routes.py::harness_upload：经 test client 走一次真实路由。"""
    r = client.post("/api/harness/upload", json={
        "name": "role-behavior.txt",
        "data_b64": base64.b64encode(b"role-behavior").decode("ascii")})
    j = r.get_json(silent=True) or {}
    path = j.get("path") or ""
    root = os.path.normcase(os.path.realpath(st.STATE_DIR)) + os.sep
    return {"status": r.status_code, "ok": j.get("ok") is True,
            "inside": bool(path) and os.path.normcase(os.path.realpath(path)).startswith(root)}


def t_codegraph_mcp(st, app, client):
    """harness/claude_default.py::_register_codegraph_mcp。``_cg_argv`` 被截断成
    「未装」：函数就此返回，不写 ~/.claude.json 与 settings.json。"""
    from src.harness import claude_default as cd
    return {"done": cd._register_codegraph_mcp()}


def t_project_roots(st, app, client):
    """editor/file_tree.py::_project_roots（主进程里）。``_meta_load`` 被截断：不重读
    盘面，内存里的元数据表就是数据源——先塞一条 cwd 指向沙箱内的临时目录。"""
    from src.editor import file_tree as ft
    from src.harness import meta as hm
    d = tempfile.mkdtemp(prefix="role-behavior-root-")     # 本进程的 tmp_<进程号> 下（沙箱内）
    try:
        hm._meta["role-behavior-sid"] = {"sid": "role-behavior-sid", "cwd": d}
        out = ft._project_roots()
    finally:
        hm._meta.pop("role-behavior-sid", None)
        st._fc_test_rmtree(d)
    return {"roots": out, "probe": d, "exists": os.path.isdir(d)}


def t_uploads_dir(st, app, client):
    """res/data_hygiene.py::uploads_dir（主进程里）。返回值应是把哨兵串原样带回来。"""
    from src.res import data_hygiene as dh
    return {"dir": dh.uploads_dir()}


# 迁移补绑的读回：(模块, 属性名) → 该属性在迁移后应指向的新文件/目录名。
# （文件名来自 data_routes.py 各条补绑的赋值；DATA_DIR 类直接指向 new 本身。）
_MIGRATE_REBIND = (
    ("src.harness.meta", "_META_FILE", "claude_harness.json"),
    ("src.harness.consts", "_UPLOAD_DIR", "harness_uploads"),
    ("src.harness.routes", "_UPLOAD_DIR", "harness_uploads"),
    ("src.net.proxy", "DATA_DIR", ""),
    ("src.net.proxy_usage", "DATA_DIR", ""),
)
# 可裁剪域（lanzi）的补绑不由迁移函数直接 import，走 app_state.register_data_dir_rebind
# 登记：该域的模块**已在本进程加载**（= 导入时已登记）才会发生、也才要求发生。
# 模块在不在由触发器如实上报（optional_loaded），判定两头都查（该发生没发生 /
# 没加载却凭空出现）。
_MIGRATE_REBIND_OPTIONAL = (
    ("src.lanzi.state", "CRED_PATH", "lanz_credentials.json"),
    ("src.lanzi.state", "MARKS_PATH", "lanz_login_marks.json"),
    ("src.lanzi.bot", "DATA_DIR", ""),
    ("src.lanzi.bot", "SESSION_PATH", "hiklink_session.json"),
)


def _resp_json(resp):
    """迁移的返回：成功是 Response，失败分支是 (Response, 状态码) 的 tuple。统一解出来。"""
    if isinstance(resp, tuple):
        code = resp[1] if len(resp) > 1 else 200
        raw = resp[0].get_data(as_text=True) if hasattr(resp[0], "get_data") else ""
    else:
        code = getattr(resp, "status_code", 200)
        raw = resp.get_data(as_text=True)
    import json as _json
    try:
        return code, _json.loads(raw or "{}")
    except Exception as _e:
        return code, {"_raw": str(raw)[:200], "_parse_err": "%s: %s" % (type(_e).__name__, str(_e)[:120])}


def _rebound_names(new, table=_MIGRATE_REBIND):
    """迁移跑完后读回：哪些 (模块.属性) 已指向 new（= 那条补绑发生了）。
    目标域被挪走时模块都不在 sys.modules，rebind 为空。"""
    out = []
    for mod, attr, fname in table:
        m = sys.modules.get(mod)
        if m is None:
            continue
        want = os.path.join(new, fname) if fname else new
        if getattr(m, attr, None) == want:
            out.append("%s.%s" % (mod, attr))
    return out


def t_data_migrate_rebind(st, app, client):
    """res/data_routes.py::_do_data_dir_migrate（主进程里）。搭一个最小迁移现场
    （沙箱里的旧数据目录 → 新目录），把 worker 重拉的钩子换成记录桩（子进程即弃），
    报迁移结果 + 每个目标模块的补绑读回值——哨兵串被迁移的赋值覆盖 = 该条补绑发生了。"""
    import importlib, json, os
    from src import app_state as _st
    from src import worker_app as wa
    from src.res import data_routes as DR
    wa.manage_restart = lambda: "restarted"      # 子进程即弃：不真碰 worker
    tool = _st.DATA_DIR
    os.makedirs(os.path.join(tool, "files"), exist_ok=True)
    with open(os.path.join(tool, "cmdlib.json"), "w", encoding="utf-8") as f:
        json.dump([{"name": "a", "cmd": "ls"}], f)
    with open(os.path.join(tool, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"theme": "dark"}, f)
    import time as _tm
    new = os.path.join(os.path.dirname(tool), "migrated-%d-%d" % (os.getpid(), int(_tm.time() * 1000)))
    # 迁移函数返回 jsonify(...)——构造响应需要应用上下文；成功是 Response、
    # 失败分支是 (Response, 状态码) 的 tuple，统一经 _resp_json 解出来
    with app.app_context():
        code, body = _resp_json(DR._do_data_dir_migrate(new))
    # 读回补绑的证据：迁移把「哨兵串」覆盖成了新目录下的对应路径——哪个模块的
    # 属性指向 new 了，哪条补绑就发生了（目标域被挪走时模块都不在，rebind 为空）。
    rebind = _rebound_names(new)
    # 可裁剪域：只读回「已在本进程加载」的模块（加载 = 导入时已向 app_state 登记补绑）；
    # 域被挪走时模块不在，两项都为空
    optional_rebind = _rebound_names(new, _MIGRATE_REBIND_OPTIONAL)
    optional_loaded = sorted({mod for mod, _a, _f in _MIGRATE_REBIND_OPTIONAL
                              if sys.modules.get(mod) is not None})
    return {"code": code, "ok": body.get("ok"), "err": str(body.get("err") or "")[:150],
            "rebind": rebind, "optional_rebind": optional_rebind,
            "optional_loaded": optional_loaded}


TRIGGERS = {
    "t_doc_deps": t_doc_deps,
    "t_session_doc_chain": t_session_doc_chain,
    "t_doc_panel_hook": t_doc_panel_hook,
    "t_proxy_deps": t_proxy_deps,
    "t_bili_reprobe": t_bili_reprobe,
    "t_harness_upload": t_harness_upload,
    "t_codegraph_mcp": t_codegraph_mcp,
    "t_project_roots": t_project_roots,
    "t_uploads_dir": t_uploads_dir,
    "t_data_migrate_rebind": t_data_migrate_rebind,
}


def run_plan(plan, st, app, client):
    """照清单执行，报事实：{"b1": {"域/子模块": {...}}, "b2": {触发器名: {...}},
    "d6": {"文件::函数": {...}}}。"""
    from src.core import capability
    out = {"b1": {}, "b2": {}}
    for it in plan.get("b1") or ():
        key = "%s/%s" % (it["dom"], it["mod"])
        try:
            m = capability.lookup(it["dom"], it["mod"])
            out["b1"][key] = {
                "found": m is not None,
                "missing": list(it["attrs"]) if m is None else
                [a for a in it["attrs"] if not hasattr(m, a)],
                "error": None}
        except BaseException as e:            # 查表不许抛；抛了本身就是结论
            out["b1"][key] = {"found": False, "missing": [], "error": "%s: %s" % (type(e).__name__, e)}
    for t in plan.get("b2") or ():
        name = t["trigger"]
        try:
            hits, callers, noncallable, skipped, restore = plant(t.get("sentinels") or ())
        except BaseException as e:
            # 目标模块导入不了：对直接依赖点而言这就是「走不通」，照样报出来
            out["b2"][name] = {"crashed": "目标模块导入失败：%s: %s" % (type(e).__name__, e),
                               "hits": {}, "callers": {}, "noncallable": [], "skipped": []}
            continue
        err, obs = None, None
        try:
            obs = TRIGGERS[name](st, app, client)
        except BaseException as e:
            err = "%s: %s" % (type(e).__name__, str(e)[:400])
        finally:
            restore()
        out["b2"][name] = {"obs": obs, "hits": hits,
                           "callers": {k: sorted(v) for k, v in callers.items()},
                           "noncallable": noncallable, "skipped": skipped, "crashed": err}
    if plan.get("d6"):
        out["d6"] = run_lack(plan["d6"], st, app, client)
    return out


# ---------------------------------------------------------------- 目标域不在时（第 4 层 D6）
# 按依赖点的 (文件, 函数) 把它原样调用一次，报原始观察值。清单与判别在父进程
# （tests/test_role_degrade.py；每条的降级预期登记在 role_behavior.REG 的 lack）。
#
# 调用它的时候目标域已经被挪走，所以这里不能依赖目标域的模块。有三处例外——D6 的
# 反向自检要把同一批调用放到**域都在**的进程里再跑一遍，那时降级预期必须不成立（否则
# 判别恒真）；而这三处「走了降级分支」与「没走」在返回值上本来就同值，所以目标模块在
# 的时候先把该点要取的名字换成一个能分辨的值（哨兵串 / 截断 / 预置数据），不在就跳过。

def _ret(v):
    """返回值可 JSON 化：模块对象记成 "module"，其余（None / str / list）原样。"""
    return "module" if isinstance(v, types.ModuleType) else v


def _x_res_boot(st, app, client):
    from src.doc import doc_tools as dt
    return {"ret": _ret(dt._res_boot())}


def _x_skills_repo(st, app, client):
    from src.doc import doc_tools as dt
    return {"ret": _ret(dt._skills_repo())}


def _x_doc_env(st, app, client):
    from src.harness import session as hs
    s = _stub_session(hs, "role-lack-docenv")
    return {"ret": s._doc_env({"FC_LACK_PROBE": "1"}), "token": s._doc_token}


def _x_kill(st, app, client):
    from src.harness import session as hs
    s = _stub_session(hs, "role-lack-kill", token=LACK_TOKEN)
    s.kill_proc()
    return {"token": s._doc_token}


def _x_close(st, app, client):
    from src.harness import session as hs
    s = _stub_session(hs, "role-lack-close", token=LACK_TOKEN)
    s.close()
    return {"token": s._doc_token}


def _x_doc_panel_hook(st, app, client):
    """钩子返回空 → 监视整块关闭。喂三种事件、文本里带着一个受支持类型的路径名：
    域都在时这不会打开任何东西（那个文件不存在，目录扫描只读沙箱的数据目录），
    所以对照与降级两种形态调的是同一份代码，差别只在钩子的返回值。"""
    from src.harness import session as hs
    s = _stub_session(hs, "role-lack-panelhook")
    s.cwd = st.STATE_DIR                      # 监视拿它当会话目录（沙箱内）
    exts, images, opener = s._doc_panel_hook()
    w = s._doc_watch()
    w.on_tool_use("b1", "Bash", ["fc-lack-probe.pptx"])
    w.on_tool_result("b1", "fc-lack-probe.pptx")
    w.on_result_text("done fc-lack-probe.pptx")
    return {"exts": list(exts), "images": list(images), "opener": callable(opener),
            "enabled": w._enabled, "queued": len(w._pending), "thread": w._thread is not None}


def _x_bili_runtime_dir(st, app, client):
    from src.net import proxy as px
    return {"ret": px._bili_runtime_dir(), "const": px.BILI_RUNTIME}


def _x_detect(st, app, client):
    from src.net import proxy as px
    orig = _no_external_node()
    try:
        return {"ret": list(px._detect_bili_cmd())}
    finally:
        shutil.which = orig


def _x_reprobe(st, app, client):
    """域都在时把 bili_reprobe 截断成不重探（同第 3 层）：say 收到的就是「已刷新」。"""
    try:
        from src.net import proxy as px                  # 目标域在：只是对照用
    except ImportError:
        px = None
    undo = None
    if px is not None and hasattr(px, "bili_reprobe"):
        undo = (px, px.bili_reprobe)
        px.bili_reprobe = lambda *a, **k: None
    msgs = []
    orig = _no_external_node()
    try:
        from src.res import res_install as ri
        ri._bili_reprobe(msgs.append)
    finally:
        shutil.which = orig
        if undo:
            px.bili_reprobe = undo[1]
    return {"msgs": msgs}


def _x_codegraph(st, app, client):
    """域都在时把 nav_codegraph._cg_argv 截断成「未装」（同第 3 层）：不让测试去注册 MCP、
    写 claude 的配置。第一版没截，对照子进程真的注册了（写在沙箱的 expanduser("~") 下，
    没碰用户真实的配置）——codegraph 的安装位在用户真实的 %APPDATA%\\npm，测试隔离管不到
    那里，装没装这台机器说了算：既不该写，结果也不能取决于机器环境。"""
    try:
        from src.editor import nav_codegraph as ncg       # 目标域在：只是对照用
    except ImportError:
        ncg = None
    undo = None
    if ncg is not None and hasattr(ncg, "_cg_argv"):
        undo = (ncg, ncg._cg_argv)
        ncg._cg_argv = lambda *a, **k: []
    try:
        from src.harness import claude_default as cd
        return {"ret": _ret(cd._register_codegraph_mcp())}
    finally:
        if undo:
            ncg._cg_argv = undo[1]


def _x_upload(st, app, client):
    """经 test client 走一次真实的上传路由（同 t_harness_upload）。"""
    r = client.post("/api/harness/upload", json={
        "name": "role-lack.txt",
        "data_b64": base64.b64encode(b"role-lack").decode("ascii")})
    j = r.get_json(silent=True) or {}
    path = j.get("path") or ""
    root = os.path.normcase(os.path.realpath(st.STATE_DIR)) + os.sep
    return {"status": r.status_code, "ok": j.get("ok") is True,
            "inside": bool(path) and os.path.normcase(os.path.realpath(path)).startswith(root)}


def _x_project_roots(st, app, client):
    """域都在时先塞一条会话元数据、并截断 _meta_load（同第 3 层）：返回值里就有那个目录。"""
    try:
        from src.harness import meta as hm                # 目标域在：只是对照用
    except ImportError:
        hm = None
    d = tempfile.mkdtemp(prefix="role-lack-root-")     # 本进程的 tmp_<进程号> 下（沙箱内）
    undo = None
    if hm is not None:
        hm._meta["role-lack-sid"] = {"sid": "role-lack-sid", "cwd": d}
        undo = (hm, hm._meta_load)
        hm._meta_load = lambda *a, **k: None
    try:
        from src.editor import file_tree as ft
        return {"ret": ft._project_roots(), "probe": d}
    finally:
        if undo:
            hm._meta_load = undo[1]
            hm._meta.pop("role-lack-sid", None)
        st._fc_test_rmtree(d)


def _x_data_migrate(st, app, client):
    """域被挪走时调数据目录迁移：报迁移结果 + 各目标模块的补绑读回值
    （模块不在 = 那条补绑被逐条 try 跳过，rebind 为空；迁移本身照常成功）。"""
    import json, os
    from src import app_state as _st
    from src.res import data_routes as DR
    from src import worker_app as wa
    wa.manage_restart = lambda: "restarted"      # 沙箱进程即弃：不真碰 worker
    tool = _st.DATA_DIR
    os.makedirs(os.path.join(tool, "files"), exist_ok=True)
    with open(os.path.join(tool, "cmdlib.json"), "w", encoding="utf-8") as f:
        json.dump([{"name": "a", "cmd": "ls"}], f)
    with open(os.path.join(tool, "config.json"), "w", encoding="utf-8") as f:
        json.dump({"theme": "dark"}, f)
    # 同一个子进程里多个 D6 组合会连续触发：目录名带上毫秒，不然第二次的组合
    # 造出的目标与上一轮迁移改写过的 DATA_DIR 同名，预检报「目标与当前目录相同」
    import time as _tm
    new = os.path.join(os.path.dirname(tool), "migrated-d6-%d-%d" % (os.getpid(), int(_tm.time() * 1000)))
    with app.app_context():
        code, body = _resp_json(DR._do_data_dir_migrate(new))
    rebind = _rebound_names(new)
    return {"code": code, "ok": body.get("ok"), "err": str(body.get("err") or "")[:200],
            "rebind": rebind, "tool": tool, "new": new}


def _x_uploads_dir(st, app, client):
    """域都在时先把 consts._UPLOAD_DIR 换成哨兵串：降级分支拼出的路径与它同值，不换分不出。"""
    try:
        from src.harness import consts as hc             # 目标域在：只是对照用
    except ImportError:
        hc = None
    undo = None
    if hc is not None and hasattr(hc, "_UPLOAD_DIR"):
        undo = (hc, hc._UPLOAD_DIR)
        hc._UPLOAD_DIR = sentinel_value("src.harness.consts", "_UPLOAD_DIR")
    try:
        from src.res import data_hygiene as dh
        return {"ret": dh.uploads_dir(), "state_dir": st.STATE_DIR}
    finally:
        if undo:
            hc._UPLOAD_DIR = undo[1]


# (文件, 函数) → 调用器。第 3 层登记表里的每个依赖点都必须在这里有一份——父进程双向核对
CALLERS = {
    ("doc/doc_tools.py", "_res_boot"): _x_res_boot,
    ("doc/doc_tools.py", "_skills_repo"): _x_skills_repo,
    ("harness/session.py", "_doc_env"): _x_doc_env,
    ("harness/session.py", "kill_proc"): _x_kill,
    ("harness/session.py", "close"): _x_close,
    ("harness/session.py", "_doc_panel_hook"): _x_doc_panel_hook,
    ("net/proxy.py", "_bili_runtime_dir"): _x_bili_runtime_dir,
    ("net/proxy.py", "_detect_bili_cmd"): _x_detect,
    ("harness/claude_default.py", "_register_codegraph_mcp"): _x_codegraph,
    ("harness/routes.py", "harness_upload"): _x_upload,
    ("editor/file_tree.py", "_project_roots"): _x_project_roots,
    ("res/data_hygiene.py", "uploads_dir"): _x_uploads_dir,
    ("res/res_install.py", "_bili_reprobe"): _x_reprobe,
    ("res/data_routes.py", "_do_data_dir_migrate"): _x_data_migrate,
}


def run_lack(items, st, app, client):
    """第 4 层 D6：清单里的每个依赖点原样调用一次，报原始观察值——不下结论。
    返回 {"<文件>::<函数>": {"obs": …, "raised": None 或 "Type: msg"}}；调用抛了本身就是结论。"""
    out = {}
    for it in items:
        key = "%s::%s" % (it["file"], it["func"])
        try:
            out[key] = {"obs": CALLERS[(it["file"], it["func"])](st, app, client), "raised": None}
        except BaseException as e:
            out[key] = {"obs": None, "raised": "%s: %s" % (type(e).__name__, str(e)[:400])}
    return out
