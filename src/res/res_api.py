# -*- coding: utf-8 -*-
"""离线资源状态 / 安装 API（v4.1）。

前端启动后 GET /api/resources/status 拿统一检测结果：
- 换壳 P4 起全部资源均为可选（Node/Git/Claude/OnlyOffice/pydeps 等）——
  hard_missing 恒为空，保留字段只为前端旧结构兼容
- soft_missing 非空 → 常驻红条「缺少 X —— 相关功能不可用 [安装资源包]」

安装走后台线程 + 轮询（与 claude_setup 的任务状态机同款形态，但状态
对象独立——两套安装互不阻塞）。
"""
import os
import threading
import time

from flask import Blueprint, jsonify, request
from src import app_state as _st
from src.core import capability as _cap
from . import catalog as _catalog

res_bp = Blueprint("resources", __name__)

_lock = threading.Lock()
_state = {"running": False, "phase": "", "log": [], "done": False,
          "ok": False, "err": "", "ts": 0.0, "result": None,
          "cancel": False, "total": 0, "done_bytes": 0, "cur": "",
          "cancelled": False, "log_seq": 0,
          # 给「重开设置页时接回任务」用的（2026-11-30）：模式决定进度怎么显示，
          # 结束时刻决定刚跑完的那次还值不值得翻出来给人看
          "mode": "", "ended_at": 0.0,
          # 首启自动准备（2026-12-05）：auto=这一轮是自动触发的；cur_* 是当前这一项的
          # 字节级进度（下载几十上百 MB 时让用户看见在动）；no_net=没网络、静默跳过了
          "auto": False, "cur_kind": "", "cur_bytes": 0, "cur_total": 0, "no_net": False}

# 包预检缓存：FcpkReader 要跑 PBKDF2 30 万轮（0.1~0.3s），设置页每次
# 选包/重检测都会问一次，按 (path, mtime, size) 缓存
_pkg_cache = {}


def _deps_err():
    """源码模式缺 pycryptodome（Crypto）时的人话降级。fcpk/res_install 靠它
    做包解密；exe 版 PyInstaller 已打包永不进这里。源码分发按 deps_bootstrap
    a356 定调不进自举表（非命脉库——无外网的机器不能卡首启页），缺了在调用
    点给人话，而不是裸 500 让前端 r.json() 炸天书 SyntaxError（用户实锤）。"""
    return jsonify({"ok": False,
                    "err": "本机 Python 缺 pycryptodome 模块，资源包功能不可用。"
                           "请在工具所用 Python 环境执行：pip install pycryptodome"
                           "（装完无需重启，直接重试）"}), 503


def _log(msg):
    # a325R（第2轮对抗审 P2）：原来只截到 400 条，前端用**数组下标**做游标
    # （`for (; seen < lg.length; seen++)`）——一旦超过 400 行，数组长度恒为
    # 400，`seen` 已 ≥ 400 就永不投递，最需要看的尾部（pip 输出、claude
    # --version 失败原因）全部消失，面板像卡死。改为每条带单调 seq，前端按
    # seq 增量投递，绕开"数组被裁剪导致下标失效"。
    _state["log_seq"] = _state.get("log_seq", 0) + 1
    _state["log"].append({"t": time.time(), "seq": _state["log_seq"],
                          "msg": str(msg)})
    if len(_state["log"]) > 400:
        del _state["log"][:-400]


@res_bp.route("/api/resources/status")
def res_status():
    """统一资源检测（60s 缓存，不会每次轮询都起子进程）。

    ?fresh=1：跳过缓存重探一遍，并把结果写回缓存。设置页的「重新检测」用它
    （2026-11-30 自审 D-5：原先它也走缓存，探测超时留下的「?」要等缓存到期
    才会变，点重新检测没有反应）。"""
    from .res_boot import probe_all, MANIFEST, _read_state
    d = probe_all(use_cache=True, refresh=request.args.get("fresh") in ("1", "true"))
    st = _read_state()
    d["ignored"] = st.get("res_ignore") or []
    d["installed_at"] = st.get("installed_at") or ""
    d["manifest"] = MANIFEST
    # 源码形态才自动准备文档工具（2026-11-30 用户令 D29）：前端 resources.js 的
    # autoInstallDoc 据它决定要不要发起；安装包形态为假
    try:
        from .res_install import docenv_buildable as _docenv_buildable
        d["doc_auto"] = bool(_docenv_buildable())
    except Exception:
        d["doc_auto"] = False
    # 内置技能的同步状态（D12；设计 6.11.4）：冲突、被本地修改、被禁用的技能
    # 各占一档，设置页的「文档工具」小标题下面各列一行。
    # 同步在 worker 进程里跑，三档状态是它经内部通道送来的那一份（2026-11-30 自审
    # R-2：原来直接调 doc_tools.sync_status()，默认的双进程形态下那是另一个进程的
    # 表，永远读到空的）。后端启动后第一次 AI 会话之前还没有人送过，此时三档是空的。
    # builtin 与 src 不依赖同步结果，主进程自己算得出来——设置页要靠它们知道
    # 「内置技能有哪些、装在哪」（之前跟着一起读空表，这里也丢了）
    try:
        _ds = _cap.lookup("doc", "doc_store")
        _dt = _cap.lookup("doc", "doc_tools")
        merged = {"builtin": list(_dt.BUILTIN_SKILLS), "src": _dt.skills_src_dir()}
        merged.update(_ds.get_doc_skills_status())
        d["doc_skills"] = merged
    except Exception:
        d["doc_skills"] = {}
    return jsonify({"ok": True, **d})


@res_bp.route("/api/resources/ignore", methods=["POST"])
def res_ignore():
    """用户点「忽略」后不再提示这些软资源。body: {kinds: [...]}"""
    from .res_boot import _read_state, _write_state
    d = request.get_json(force=True, silent=True) or {}
    kinds = [str(k) for k in (d.get("kinds") or []) if k]
    # 保留硬资源不可忽略的防线（换壳 P4 后 _HARD 为空，规则对空集无操作）
    from .res_boot import _HARD
    bad = [k for k in kinds if k in _HARD]
    if bad:
        return jsonify({"ok": False,
                        "err": "必需资源不能忽略：%s（下次启动仍会检测）"
                               % ",".join(bad)}), 400
    cur = _read_state().get("res_ignore") or []
    _write_state({"res_ignore": sorted(set(cur) | set(kinds))})
    return jsonify({"ok": True, "ignored": sorted(set(cur) | set(kinds))})


@res_bp.route("/api/resources/package")
def res_package():
    """包预检：告诉设置页这个 .fcpk 里有哪些资源、多大、何时打的。

    query: ?path=...
    返回 {ok, name, size, plain_len, created, kinds:{kind:文件数}, err}
    前端据此把包内没有的 kind 行置灰（选了也装不上）。
    """
    import os as _os
    try:
        from . import fcpk
    except ImportError:
        return _deps_err()
    path = (request.args.get("path") or "").strip()
    if not path:
        return jsonify({"ok": False, "err": "缺少 path 参数"}), 400
    if not fcpk.is_fcpk(path):
        return jsonify({"ok": False, "err": "不是资源包（.fcpk）"}), 400
    try:
        st = _os.stat(path)
        key = "%s|%d|%d" % (path, int(st.st_mtime), st.st_size)
    except OSError:
        return jsonify({"ok": False, "err": "文件不存在或不可读"}), 400
    hit = _pkg_cache.get(key)
    if hit:
        return jsonify(hit)
    try:
        import collections
        r = fcpk.FcpkReader(path)
        try:
            entries = list(r.entries)
            kinds = collections.Counter(
                e.get("kind") or "" for e in entries if e.get("kind"))
            plain = sum(int(e.get("size") or 0) for e in entries)
            created = str(r.table.get("created") or "")
            declared = r.table.get("resources") or []
        finally:
            r.close()
        # 声明段优先（打包侧写入），缺失则退回按 entries 的 kind 统计
        if declared:
            kinds = {str(x.get("kind")): int(x.get("files") or 0)
                     for x in declared if x.get("kind")}
        out = {"ok": True, "name": _os.path.basename(path),
               "size": st.st_size, "plain_len": plain,
               "created": created, "entries": len(entries),
               "kinds": dict(kinds)}
        _pkg_cache.clear()          # 只留最近一个，别让缓存无限长
        _pkg_cache[key] = out
        return jsonify(out)
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)[:200]}), 400


@res_bp.route("/api/resources/cancel", methods=["POST"])
def res_cancel():
    """请求取消当前安装。只做到 kind 边界——正在跑的 msiexec/Inno 中断不
    可靠（强杀留半成品），与 install_from 的 should_cancel 语义一致。
    开工前的网络探测例外：那一段还没开始装任何东西，等它的时候点取消立即收尾
    （见 _probe_net）。"""
    with _lock:
        if not _state["running"]:
            return jsonify({"ok": False, "err": "没有正在运行的安装任务"}), 409
        if not _state["cancel"]:              # 连点几下只算一次，日志别刷屏
            _log("已请求取消：不等网络检测了，马上停" if _state.get("probing")
                 else "已请求取消，当前步骤结束后停止")
        _state["cancel"] = True
    return jsonify({"ok": True})


@res_bp.route("/api/resources/install", methods=["POST"])
def res_install_api():
    """后台装资源包。body: {path, kinds?, force?, mode?: 'online'}

    a322 批2：mode='online' 走在线安装（有网直接装，不要求 path/离线包）；
    在线安装不碰 .fcpk——a595 起它不要求 pycryptodome（res_install 已把
    fcpk 改惰性导入），缺 Crypto 的源码机器靠这条路径装 pydeps 自愈。
    默认（无 mode 或 'offline'）维持原离线包流程不变。两者共用同一任务槽
    与 poll 通道——正在跑时任一模式再点都 409。
    """
    d = request.get_json(force=True, silent=True) or {}
    path = str(d.get("path") or "").strip()
    online = str(d.get("mode") or "offline") == "online"
    try:
        if online:
            from . import res_install
        else:
            from . import fcpk, res_install
    except ImportError:
        return _deps_err()
    # 全审 N4：kinds 的语义必须区分「没传/传 null」和「传了空数组」。
    # `d.get("kinds") or None` 会把 [] 归成 None → 装全部六项，任何误传
    # 空数组的调用方都会得到「全量覆盖」这个最重后果。
    # 注意判定必须是 `is not None` 而不是 `"kinds" in d`：
    # 红条/安装弹窗（resources.js 的 startInstall）恒带 `kinds: null` 表示「全装」，
    # 用 in 判定会把这条并列主路径整个打成 400（复审实打复现）。
    kinds = d.get("kinds")
    if kinds is not None:
        from .res_install import ORDER as _ORDER, _ONLINE_ORDER
        if not isinstance(kinds, list) or not kinds:
            return jsonify({"ok": False, "err": "未选择任何资源"}), 400
        # 在线模式多认文档运行时与 qpdf（源码形态的制作通道，2026-11-30 用户令
        # D29）；离线包里没有它们，照旧不认。install_online 自己还会再按形态挡一次
        _known = set(_ORDER) | (set(_ONLINE_ORDER) if online else set())
        # 未知 kind 安静滤掉会让用户「点了安装、日志说完成、什么都没装」
        bad = [k for k in kinds if k not in _known]
        if bad:
            return jsonify({"ok": False,
                            "err": "未知资源：%s" % ",".join(map(str, bad))}), 400
    elif online:
        # 在线模式没有「全装」默认（各 kind 网络可用性不一）——必须显式勾选
        return jsonify({"ok": False, "err": "在线安装必须指定 kinds"}), 400
    force = bool(d.get("force"))
    if not online:
        if not path or not fcpk.is_fcpk(path):
            return jsonify({"ok": False, "err": "请选择 .fcpk 资源包"}), 400
        info = fcpk.inspect(path)
        if not info.get("ok"):
            return jsonify({"ok": False, "err": info.get("err") or "资源包无法读取"}), 400
        total0 = info.get("plain_len") or 0
    else:
        # 在线安装：与首启自动准备共用同一个启动器（任务槽、进度、准备状态都一样）。
        # 设置页里点的：网络现在就重探，不吃「没网络」的缓存（见 res_prepare.net_ok）
        if not _start_online_task(kinds, force=force, auto=False, net_force=True):
            return jsonify({"ok": False, "err": "已有安装任务在运行"}), 409
        return jsonify({"ok": True})
    with _lock:
        if _state["running"]:
            return jsonify({"ok": False, "err": "已有安装任务在运行"}), 409
        _state.update(running=True, phase="准备", log=[], done=False, ok=False,
                      err="", ts=time.time(), result=None, cancel=False,
                      total=total0, done_bytes=0, cur="",
                      indeterminate=False,
                      cancelled=False, log_seq=0, note="",
                      mode="offline", ended_at=0.0,
                      auto=False, cur_kind="", cur_bytes=0, cur_total=0, no_net=False)

    def should_cancel():
        return bool(_state.get("cancel"))

    def on_prog(done_b, total_b, label):
        # a355R（第21轮）：done_b=None 表示不确定进度（跑外部安装器/复制
        # 上万小文件）——百分比没意义，前端按 indeterminate 渲染。
        indet = done_b is None
        _state.update(done_bytes=(0 if indet else int(done_b or 0)),
                      total=(0 if indet else int(total_b or _state["total"] or 0)),
                      cur=label or "",
                      indeterminate=indet,
                      # R8-4：完成态不走「安装 %s」模板（否则显示「安装 完成」）
                      phase=(label if label == "完成" else "安装 %s" % (label or "")))

    def work():
        try:
            _state["phase"] = "解包安装"
            res = res_install.install_from(
                path, kinds=kinds, log=_log, progress=on_prog,
                should_cancel=should_cancel, force=force)
            _settle(res)
        except res_install.InstallCancelled:
            _finish_cancelled()
        except Exception as e:
            _finish_failed(e)
        finally:
            _finish()

    threading.Thread(target=work, daemon=True).start()
    return jsonify({"ok": True})


# ---------------------------------------------------------------- 任务收尾（离线包与在线共用）

def _settle(res):
    """一轮安装结束：把结果写进任务状态（含「资源包不完整」的如实告知）。"""
    errs = dict(res.get("errors") or {})
    # a332R（第3轮对抗审 P2-1）：absent 只接进了启动闸门（res_boot），
    # 设置页这条路径没接——选了子集包时 hard 项缺失、errors 为空，
    # 界面照弹"资源包安装完成"，红条刷新后仍在，用户以为装好了。
    # a333R（第4轮 P2-1）：判据从「只看 hard」放宽为「本次请求的项」——
    # 原来只勾 pydeps/node 而两者都 absent 时仍报"完成"；红条全装路径
    # 也会漏掉 soft 项。现在按 MANIFEST 里被请求的 kind 求交集，
    # 文案区分硬/软（硬=装不全不能用，软=相关功能不可用）。
    # a328（第5轮 P1-1，实锤盲区）：全集必须用 res_install.ORDER 而不是
    # MANIFEST——bili 在 ORDER 里但不在 MANIFEST 里（红条也不探测它），
    # 只按 MANIFEST 求交集会把 bili 缺失彻底静默，恰好是本条要修的
    # "一句完成盖过去"。MANIFEST 只用来取中文名，缺名的用 kind 兜底。
    try:
        from .res_boot import MANIFEST as _MF
        from .res_install import ORDER as _ORDER
        _absent = set(res.get("absent") or [])
        _name = {m.get("kind"): (m.get("name") or m.get("kind"))
                 for m in _MF}
        _hard = {m.get("kind") for m in _MF if m.get("hard")}
        _absent_all = [k for k in _ORDER if k in _absent]
        _hard_absent = [_name.get(k, k) for k in _absent_all
                        if k in _hard]
        _soft = "、".join(_name.get(k, k) for k in _absent_all
                          if k not in _hard)
        if _hard_absent:
            # a335R（第6轮 P2-1）：hard 与 soft 同时缺失时原来只报 hard，
            # 用户换包后仍不知道 bili/node 等也没进包。软项信息一并带上。
            _msg = ("所选资源包不含以下必需资源：%s。请换完整的"
                    "「前端控制台-资源包.fcpk」（子集包装不全）"
                    % "、".join(_hard_absent))
            if _soft:
                _msg += "；另外也缺（相关功能将不可用）：%s" % _soft
            errs["资源包不完整"] = _msg
            _log(_msg)
        elif _soft:
            # 软项缺失不判失败（非必需，用户可能只想装其中几项），
            # 但必须如实告知，不能一句"完成"盖过去
            _state["note"] = "以下资源包内没有，相关功能不可用：%s" % _soft
            _log(_state["note"])
    except Exception:
        pass
    _state.update(done=True, ok=not errs, result=res,
                  err="; ".join("%s: %s" % kv for kv in errs.items()),
                  phase="完成" if not errs else "部分失败")


def _finish_cancelled():
    _state.update(done=True, ok=False, err="已取消安装", phase="已取消",
                  cancelled=True)
    _log("用户取消安装")


def _finish_failed(e):
    _state.update(done=True, ok=False, err=str(e)[:400], phase="失败")
    _log("失败：%s" % e)


def _finish():
    _state["running"] = False
    _state["cancel"] = False
    _state["ended_at"] = time.time()
    # 装完清探测缓存——下一次 status 立刻反映真实状态。
    # 对抗审 P2：早前绕过 _write_state 整写文件，与并发 /status 的
    # read-modify-write 互相覆盖（陈旧 last_probe 复活、红条多挂 60s）
    try:
        from . import res_boot
        res_boot._pop_state("last_probe")
    except Exception:
        pass


# ---------------------------------------------------------------- 首启自动准备
# 用户令（2026-12-05）：所有资源首启自动装，用户不用点任何东西；无网静默跳过、永不
# 阻断启动；失败重试有上限；可以暂停 / 跳过 / 重试。装什么、顺序、每项的状态在
# res_prepare；真正装的是 res_install.install_online，与设置页的在线安装同一套。

def _auto_gate():
    """页面加载时自动发起的那一下，该不该被挡住。True = 挡。三道门：
      · 测试进程、临时实例（不是 main.py / 壳拉起的真应用）不自动联网下载几十上百 MB
        ——与别的启动期自动动作（机器人自恢复、自动登录）同一道 FC_APP_BOOT 门
      · 设置里的总开关关了
      · 上次按过暂停（直到用户点「继续」）
    用户手点的「现在开始」不过这里：那是他的明确意思。"""
    from . import res_prepare
    return bool(_st.FC_TEST_ISOLATED
                or os.environ.get("FC_APP_BOOT") != "1"
                or not res_prepare.enabled()
                or res_prepare.read_state().get("paused"))


def _probe_net(kinds, force, should_cancel):
    """开工前的「网络通不通」探测，等它的时候随时能被取消打断。True = 通（或这一轮
    不需要网络）。

    探测对两个地址各发一次请求、各最长等 12 秒（res_prepare._reach），中间没有取消
    检查点。原先任务线程就这么干等：无网或被代理拦着时点了取消，界面停在「正在取消…」
    直到探测自己超时（半分钟上下）；探测完判定无网，这一轮还按「等待网络」收了尾——
    用户点的取消像没生效。现在探测跑在它自己的线程里，任务线程只等到「有结论」与
    「要取消」先来的那个：要取消就不等了，按取消收尾。那个请求只读，让它自己跑到
    超时；它的结论不记进缓存（net_ok 的 alive）。"""
    from . import res_install, res_prepare
    waiting = {"on": True}           # 等的人还在不在（任务线程改，探测线程读）
    box = {}

    def probe():
        try:
            box["ok"] = res_prepare.net_ok(kinds, force=force, alive=lambda: waiting["on"])
        except Exception as e:       # 交回任务线程，由它按失败收尾
            box["err"] = e

    _state.update(phase="检测网络", probing=True)   # 界面上看得出这几秒在等什么；取消接口据此说准话
    t = threading.Thread(target=probe, daemon=True, name="res-net-probe")
    t.start()
    try:
        while True:
            t.join(0.25)
            # 先看用户、再看探测。反过来的话，探测刚好在这 0.25 秒里出了结论、用户也
            # 刚好点了取消：醒来看见探测已结束就照常返回「不通」，这一轮按「等待网络」
            # 收了尾（任务还标成成功）——用户点的取消像没生效，只是窗口从「整个探测期」
            # 缩到了「一个等待间隔」。用户的取消优先于探测的结论。
            if should_cancel():
                waiting["on"] = False
                raise res_install.InstallCancelled("用户取消安装")
            if not t.is_alive():
                break
    finally:
        # 取消 / 探测出错也走到这里：阶段与标志由后面的收尾（已取消 / 失败）接着写
        _state.update(phase="在线安装", probing=False)
    if "err" in box:
        raise box["err"]
    return box["ok"]


def _start_online_task(kinds, force=False, auto=False, net_force=False):
    """起一个在线安装任务（后台线程）。首启自动准备与设置页的在线安装都走它：
    同一个任务槽、同一份进度（/api/resources/poll）、同一份准备状态
    （offline_runtime/.setup_state.json）。已有任务在跑返回 False。

    net_force：开工前不看「网络通不通」的缓存、现在就探。用户手动点的都带它
    （见 res_prepare.net_ok）；页面加载时自动发起的不带（每次打开都探太吵）。"""
    from . import res_install, res_prepare
    kinds = [k for k in (kinds or []) if _catalog.get(k)]
    if not kinds:
        return False
    with _lock:
        if _state["running"]:
            return False
        _state.update(running=True, phase="在线安装", log=[], done=False, ok=False,
                      err="", ts=time.time(), result=None, cancel=False,
                      total=len(kinds), done_bytes=0, cur="",
                      indeterminate=False,
                      cancelled=False, log_seq=0, note="",
                      mode="online", ended_at=0.0, probing=False,
                      auto=bool(auto), cur_kind="", cur_bytes=0, cur_total=0, no_net=False)
    _log("%s：%s" % ("首启自动准备" if auto else "在线安装",
                     "、".join(_catalog.name(k) for k in kinds)))

    def should_cancel():
        return bool(_state.get("cancel"))

    def on_prog(done_b, total_b, label):
        indet = done_b is None
        _state.update(done_bytes=(0 if indet else int(done_b or 0)),
                      total=(0 if indet else int(total_b or _state["total"] or 0)),
                      cur=label or "",
                      indeterminate=indet,
                      phase=(label if label == "完成" else "安装 %s" % (label or "")))

    def on_bytes(kind, got, total):
        _state.update(cur_kind=_catalog.name(kind), cur_bytes=int(got or 0),
                      cur_total=int(total or 0))

    def work():
        # 字节回调经模块级变量交给 install_online：它的调用签名不变（测试里的替身
        # 还是旧的参数表），任务结束撤掉
        res_install.BYTE_PROGRESS = on_bytes
        try:
            # 工具目录写不了就别开工：下了也落不了位，几百 MB 白下（测试进程不判——
            # 它的落点由 res_prepare._writable 那道闸管）
            if not _st.FC_TEST_ISOLATED:
                _ok, _why = res_prepare.runtime_writable()
                if not _ok:
                    _note = ("工具目录不可写，组件装不进去——把工具装在有写权限的目录，"
                             "或以管理员身份运行一次")
                    _log("%s（%s）。这一轮没有开始" % (_note, _why or "没有权限"))
                    _state.update(done=True, ok=False, err="工具目录不可写，没有开始安装",
                                  result=None, phase="没有开始", note=_note)
                    return
            if res_prepare.needs_download(kinds) and not _probe_net(kinds, net_force, should_cancel):
                # 没网络：这一轮什么都不做，也不给任何一项记失败——下次打开再自动试
                _log("网络不通，或下载源暂时都连不上：这一轮先不装，下次打开工具时自动重试。"
                     "需要代理的话，连上后在状态中心点「重试」")
                res_prepare.mark_wait_net()
                _state.update(done=True, ok=True, no_net=True, result=None,
                              phase="等待网络",
                              note="网络不通，这次没有下载；联网后再打开工具会自动继续")
                return
            try:
                res_prepare.clear_wait_net()     # 真开工了：上一次「没网络」的记录作废
            except Exception:
                pass
            res = res_install.install_online(kinds, log=_log, progress=on_prog,
                                             should_cancel=should_cancel, force=force)
            _settle(res)
            _record_online(res, auto)
        except res_install.InstallCancelled:
            _finish_cancelled()
            if auto:
                # 自动准备途中按了「暂停」：记住，之后的启动不再自动开始，等用户点继续。
                # 状态写不进去（工具目录只读）也不能让异常跑出线程——任务已经停了
                try:
                    res_prepare.set_paused(True)
                except Exception:
                    pass
        except Exception as e:
            _finish_failed(e)
        finally:
            res_install.BYTE_PROGRESS = None
            _finish()

    threading.Thread(target=work, daemon=True).start()
    return True


def _record_online(res, auto):
    """把这一轮每一项的结果记进准备状态：装好了清零，失败累加次数（自动准备据此
    决定下次还试不试）。写不进去（测试进程没指定落点）不影响安装结果。"""
    try:
        from . import res_prepare
        for k in res.get("installed") or []:
            res_prepare.mark_item(k, "ok")
        for k, msg in (res.get("errors") or {}).items():
            res_prepare.mark_item(k, "failed", str(msg), by="auto" if auto else "user")
    except Exception:
        pass


@res_bp.route("/api/resources/prepare")
def res_prepare_get():
    """首启自动准备的全貌：开关、每一项此刻的状态与这一轮的动作、此刻有没有任务在跑。
    探测会起子进程（git --version 等），与 /api/resources/status 同类。"""
    from . import res_prepare
    snap = res_prepare.snapshot()
    with _lock:
        snap["running"] = bool(_state["running"]) and _state.get("mode") == "online"
        snap["auto_running"] = bool(_state["running"]) and bool(_state.get("auto"))
    return jsonify({"ok": True, **snap})


@res_bp.route("/api/resources/prepare", methods=["POST"])
def res_prepare_post():
    """控制首启自动准备。body: {action: start|pause|resume|retry|skip|unskip, kind?, auto?}

    start / resume：把这一轮该装的排进去（resume 同时解除「暂停」）。
    pause：暂停——正在进行的这一项马上停下（已下载的部分不保留），之后的不再开始；
           之后的启动不再自动开始，点「继续」才接着装。
    retry：重试某一项（kind 必填）——失败次数清零，马上装。
    skip / unskip：这一项先不装 / 取消「先不装」。
    auto=true：这一下是页面加载时自动发起的（不是用户点的按钮）。只有这种 start
    受「开关关了 / 上次按过暂停」两道门约束——门守在这里，因为发起方只认后端这一处
    （res_prepare 的模块说明：不要用启动钩子，那在双进程形态下是死路径）。用户点的
    「现在开始」不带 auto：那是他的明确意思，照办。
    """
    from . import res_prepare
    from .res_boot import install_channels
    d = request.get_json(force=True, silent=True) or {}
    action = str(d.get("action") or "").strip()
    kind = str(d.get("kind") or "").strip()
    auto = bool(d.get("auto"))

    def _not_saved():
        # 状态写不进工具目录（只读盘 / 没有写权限）：如实说「这一下没有生效」，
        # 别回一份没变的状态装作成功（界面上的开关会弹回去，用户不知道为什么）
        return jsonify({"ok": False,
                        "err": "准备状态没有保存上（没有权限写入工具目录）——这一下没有生效。"
                               "把工具装在有写权限的目录，或以管理员身份运行一次"}), 500

    written = []
    if action in ("retry", "skip", "unskip") and kind not in _catalog.kinds():
        return jsonify({"ok": False, "err": "不认识这项资源：%s" % (kind or "(空)")}), 400
    if action in ("skip", "unskip"):
        res_prepare.set_user(kind, action == "skip", written)
        if not written[0]:
            return _not_saved()
        return jsonify({"ok": True, **res_prepare.snapshot()})
    if action == "pause":
        res_prepare.set_paused(True, written)
        if not written[0]:
            return _not_saved()
        with _lock:
            if _state["running"]:
                _state["cancel"] = True
                _log("已请求暂停：正在进行的这一项马上停下，之后的不再开始")
        return jsonify({"ok": True, **res_prepare.snapshot()})
    if action in ("start", "resume", "retry"):
        if action == "start" and auto and _auto_gate():
            # 自动发起的那一下过三道门（见 _auto_gate）：用户说了别自动装就不动
            return jsonify({"ok": True, "started": False, **res_prepare.snapshot()})
        if action == "resume":
            res_prepare.set_paused(False, written)
            if not written[0]:
                return _not_saved()
        if action == "retry":
            # 没有在线安装通道的项（装进系统的 OnlyOffice 等）：起了任务也只会「跳过」
            # 完事，末了报「完成」——什么都不装还说什么完成了
            if not install_channels(kind)[1]:
                return jsonify({"ok": False, "err": "这一项不支持在线安装：%s" % _catalog.name(kind)}), 400
            res_prepare.retry(kind, written)
            if not written[0]:
                return _not_saved()
            kinds = [kind]
        else:
            kinds = [x["kind"] for x in res_prepare.plan()]
        if not kinds:
            return jsonify({"ok": True, "started": False, "msg": "都已就绪，没有要装的",
                            **res_prepare.snapshot()})
        # 手动点的一律现在就探网络（不吃「没网络」的 5 分钟缓存）；自动发起的吃缓存
        started = _start_online_task(kinds, auto=(action != "retry"), net_force=not auto)
        if not started:
            return jsonify({"ok": False, "err": "已有安装任务在运行，等它结束再试"}), 409
        return jsonify({"ok": True, "started": True, **res_prepare.snapshot()})
    return jsonify({"ok": False, "err": "不认识的操作：%s" % (action or "(空)")}), 400


@res_bp.route("/api/resources/auto_prepare", methods=["POST"])
def res_auto_prepare_set():
    """设置里的「打开时自动准备环境」开关。body: {on: bool}"""
    from . import res_prepare
    d = request.get_json(force=True, silent=True) or {}
    on = d.get("on")
    if not isinstance(on, bool):
        return jsonify({"ok": False, "err": "需要 on（true / false）"}), 400
    if not res_prepare.set_enabled(on):
        return jsonify({"ok": False, "err": "配置写入失败"}), 500
    return jsonify({"ok": True, "enabled": on})


# 这里曾经给首启自动准备登记过一个启动后置钩子（延迟 10 秒）。删了：默认的双进程
# 形态下它永远不会执行（原因见 res_prepare 的模块说明），留着只会让人以为「后端会
# 自己发起」。现在打开工具时的那一下由前端页面加载时发起（带 auto 标记），门在
# res_prepare_post 的 start 分支。


@res_bp.route("/api/resources/net_check")
def res_net_check():
    """a322 批2：在线安装预检——前端禁用态依据。缓存 60s。

    a595R（审计 #4）：镜像感知后探测面变宽（6 kind × 候选首尾），全断
    网络最坏 ~2 分钟——不能再在 Flask handler 里同步跑。改 singleflight：
    首个请求起后台线程探测，并发请求等同一轮（≤25s）；没跑完回 pending
    空表（autoInstall 据此跳过本次、下次打开再试）。世代号防旧档结果
    覆盖改档后的缓存（mirror POST 递增）。
    """
    import time as _t
    with _lock:
        cached = _state.get("net_check")
        if cached and _t.time() - cached[0] < 60:
            return jsonify({"ok": True, "net": cached[1], "cached": True})
        th = _state.get("net_check_th")
        if not (th and th.is_alive()):
            th = threading.Thread(target=_net_check_worker, daemon=True)
            _state["net_check_th"] = th
            th.start()
    th.join(timeout=25)
    with _lock:
        cached = _state.get("net_check")
    if cached:
        return jsonify({"ok": True, "net": cached[1], "cached": False})
    return jsonify({"ok": True, "net": {}, "pending": True, "cached": False})


def _net_check_worker():
    """后台探测一轮 net_check（singleflight 专用）。世代号不匹配（探测
    途中镜像档被改）则丢弃结果，防旧档口径污染新档缓存。"""
    import time as _t
    try:
        from .res_install import net_check as _nc
    except ImportError:
        return
    with _lock:
        gen = _state.get("net_check_gen", 0)
    net = _nc()
    with _lock:
        if _state.get("net_check_gen", 0) == gen:
            _state["net_check"] = (_t.time(), net)


@res_bp.route("/api/resources/mirror", methods=["GET"])
def res_mirror_get():
    """当前镜像档位 + 可选清单（设置页「镜像加速」下拉的数据源）。"""
    from . import mirrors
    return jsonify({"ok": True, "mode": mirrors.mode(),
                    "desc": mirrors.describe(), "options": mirrors.options()})


@res_bp.route("/api/resources/mirror", methods=["POST"])
def res_mirror_set():
    """切换镜像档位（用户自选镜像加速）。body: {mode}
    保存进 config.json 的 online_mirror 键，在线安装/net_check 下一次调用
    即按新档解析（无需重启）；net_check 的 60s 缓存当场作废。"""
    from . import mirrors
    from src.app_state import _load_config, _save_config
    d = request.get_json(force=True, silent=True) or {}
    m = str(d.get("mode") or "").strip()
    if m not in mirrors.mode_ids():
        return jsonify({"ok": False,
                        "err": "未知镜像档位：%s" % (m or "(空)")}), 400
    try:
        _save_config({**_load_config(), "online_mirror": m})
    except Exception as e:
        return jsonify({"ok": False, "err": "保存配置失败：%s" % e}), 500
    with _lock:
        _state.pop("net_check", None)
        # 世代号递增：在跑的旧档探测线程收尾时自检不匹配 → 丢弃结果
        _state["net_check_gen"] = _state.get("net_check_gen", 0) + 1
    return jsonify({"ok": True, "mode": m, "desc": mirrors.describe()})


@res_bp.route("/api/resources/latest")
def res_latest():
    """a322 批3：claude 在线升级检查。npm registry JSON 直查（不依赖 npm
    命令，秒回）；current 零进程开销读本机 package.json（d05df34 同款）。
    upgradable = latest 严格大于 current（semver 分段数字比较）。"""
    kind = request.args.get("kind", "claude")
    if kind != "claude":
        return jsonify({"ok": False, "err": "暂只支持 claude 的在线升级检查"}), 400
    _capm = _cap.require("harness", "claude_setup")
    _pkg_version, _claude_pkg_dir = _capm._pkg_version, _capm._claude_pkg_dir
    import os as _os
    import subprocess as _sp
    # R8-3（实锤：current 读到打包镜像）：_claude_pkg_dir 优先 offline_assets
    # 离线镜像——升级判断必须以「本机 npm 实装」为基准（实装已新仍弹升级/
    # 实装落后却显示已是最新，双向误判）。镜像只在实装缺失时兜底
    current = ""
    for c in (_os.path.join(_os.environ.get("APPDATA", ""), "npm",
                            "node_modules", "@anthropic-ai", "claude-code"),):
        v = _pkg_version(c)
        if v:
            current = v
            break
    if not current:
        try:   # npm prefix 自定义过的机器
            out = _sp.check_output(["npm", "root", "-g"], text=True,
                                   stderr=_sp.DEVNULL, timeout=15).strip()
            if out:
                v = _pkg_version(_os.path.join(out, "@anthropic-ai",
                                               "claude-code"))
                if v:
                    current = v
        except Exception:
            pass
    if not current:
        current = _pkg_version(_claude_pkg_dir())
    latest, err = "", ""
    try:
        import json as _json
        import urllib.request
        req = urllib.request.Request(
            "https://registry.npmjs.org/@anthropic-ai/claude-code/latest",
            headers={"User-Agent": "fc-upgrade-check"})
        with urllib.request.urlopen(req, timeout=10) as r:
            latest = (_json.load(r) or {}).get("version") or ""
    except Exception as e:
        err = "查询 npm registry 失败（%s）——无网/被拦时请用离线包升级" % str(e)[:100]

    def _vt(v):
        try:
            return tuple(int(x) for x in v.split(".") if x.isdigit())
        except Exception:
            return ()

    upgradable = bool(latest and current and _vt(latest) > _vt(current))
    return jsonify({"ok": not err, "kind": kind, "current": current,
                    "latest": latest, "upgradable": upgradable, "err": err})


@res_bp.route("/api/resources/poll")
def res_poll():
    return jsonify({"ok": True,
                    "running": _state["running"], "phase": _state["phase"],
                    "log": _state["log"], "done": _state["done"],
                    "ok_done": _state["ok"], "err": _state["err"],
                    "result": _state["result"],
                    "total": _state["total"], "bytes": _state["done_bytes"],
                    "indeterminate": bool(_state.get("indeterminate")),
                    "cur": _state["cur"], "cancelling": _state["cancel"],
                    "cancelled": _state["cancelled"],
                    "log_seq": _state.get("log_seq", 0),
                    "note": _state.get("note", ""),
                    "mode": _state.get("mode", ""),
                    "ended_at": _state.get("ended_at", 0.0),
                    "ts": _state.get("ts", 0.0),
                    # 首启自动准备：这一轮是不是自动触发的、当前项的字节进度、是否因无网跳过
                    "auto": bool(_state.get("auto")),
                    "cur_kind": _state.get("cur_kind", ""),
                    "cur_bytes": _state.get("cur_bytes", 0),
                    "cur_total": _state.get("cur_total", 0),
                    "no_net": bool(_state.get("no_net"))})
