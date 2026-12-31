# -*- coding: utf-8 -*-
"""子代理冷查询读模型（IO 层，对位 ZCode subagent-observation.ts）。

每会话一只（get_model 注册表）：主会话 jsonl 按字节水位增量吸收成事实表，
子代理转写三源候选尾探（mtime 门控），meta.json 一次性读父子链接——
全部喂 subagent_projection.project 现算投影。真源=磁盘：F5/切会话/后端
重启的正确性由数据源决定而非内存（designer 方案，用户拍板「全盘抄
ZCode」）。

事实有两路来处，投影不区分：旧会话（归 CLI 管）的从 ~/.claude 的转写 jsonl 来；
换过基座的会话从 ZCode 会话库来（zcode_subagents：父会话的调用块给出派发、续派与
完成通知，子会话给出终局）。一条旧会话惰性迁移之后两路都有——迁移前的那段
只在 jsonl 里（迁移带进库的历史是压成的文本，没有结构化的工具块），两路按先后接起来。

换过基座的会话另问基座要子代理目录（zcode_subagent_catalog：app-server 的
session/subagents）。在跑还是结束以它为准，光凭库推不准（任务登记表在基座内存里、
不落盘）；还没结算的派发是谁也从它来。它是查询的快照，不进事实表；问不到就没有这一路。

性能口径（方案第五节）：稳态 refresh = N 次 stat + 未变文件零读盘 +
增量尾读；首查全扫一次（55MB≈0.23s 实证同款子串门控）。fact 表
append-only 随会话生灭（内存），不入盘。问目录按节流（见 _want_catalog）。
"""
import glob
import io
import json
import logging
import os
import re
import threading
import time

from .subagent_projection import (collect_main_facts, child_outcome_from_tail,
                                  project, _agent_id_from_receipt, _looks_id)

log = logging.getLogger(__name__)

_TAIL_BYTES = 65536        # 子代理转写尾探窗口（覆盖几十行足够）
_FACT_GATE = ('"tool_use"', '"tool_result"', 'task-notification')
_CATALOG_RUN_S = 3.0       # 目录里有在跑的子代理：最少隔这么久问一次
_CATALOG_IDLE_S = 30.0     # 有子会话、没有在跑的
_CATALOG_EVENT_S = 0.5     # 有新事实或事件标记：距上一次至少隔这么久（一拍里连来几条只问一次）
_CATALOG_STALE_S = 90.0    # 目录这么久没刷新成功就不再当权威（是「不在跑」那个间隔的三倍）
_CATALOG_BACKOFF_S = (1.0, 2.0, 4.0, 8.0, 16.0, 30.0)   # 没问到了，下一次隔多久再问
_CATALOG_TOOLS = ("Agent", "Task", "subagent", "SendMessage")   # 父会话上与子代理有关的调用


def _tail_lines(path, size):
    """读子代理转写尾部**完整行**（至少约 _TAIL_BYTES，超长行整行读入）。

    窗口起点常落在某一行中间：SubagentHandback 交付行单行几十 KB（中文三字节更过
    64KB），起点半截行解析失败被丢掉，逆序首条 assistant 就没了——尾探判不出终局。
    起点落在行中间时退到本行行首，把这行整条读进来。"""
    start = max(0, size - _TAIL_BYTES)
    try:
        with open(path, "rb") as f:
            if start > 0:
                f.seek(start - 1)
                if f.read(1) != b"\n":
                    end = start - 1
                    step = 65536
                    start = 0
                    while end > 0:
                        lo = max(0, end - step)
                        f.seek(lo)
                        nl = f.read(end - lo).rfind(b"\n")
                        if nl >= 0:
                            start = lo + nl + 1
                            break
                        end = lo
            f.seek(start)
            buf = f.read(size - start)
    except OSError:
        return None
    return buf.decode("utf-8", errors="replace").split("\n")


def _line_chunks(path, offset):
    """从 offset 起读增量完整行（最后换行边界；半行留下次）。

    返回 (lines, new_offset)；文件缩水/不存在 → (None, 0)=caller 重扫。"""
    try:
        st = os.stat(path)
    except OSError:
        return None, 0
    size = st.st_size
    if size < offset:
        return None, 0
    if size == offset:
        return [], offset
    with open(path, "rb") as f:
        f.seek(offset)
        buf = f.read(size - offset)
    cut = buf.rfind(b"\n")
    if cut < 0:
        return [], offset        # 半行：等下一批
    lines = buf[:cut].decode("utf-8", errors="replace").split("\n")
    return [ln for ln in lines if ln.strip()], offset + cut + 1


class SubagentReadModel(object):

    def __init__(self, sid, projects_root=None):
        self._sid = sid
        self._projects_root = projects_root or os.path.join(
            os.path.expanduser("~"), ".claude", "projects")
        self._lock = threading.Lock()
        self._last_refresh_at = 0.0   # 内存批：最近 refresh 时刻（闲置回收的新鲜度护栏）
        self._main_wm = {}       # path → offset（缩水重扫由 _line_chunks 报）
        self._facts = []
        self._meta_links = {}    # tid → agentId（meta.json toolUseId）
        self._meta_dir_sig = None
        self._child = {}         # agentId → {path, mtime, size, outcome}
        self._proj = None        # 缓存投影
        self._sig = None         # 缓存签名：文件 stat + 活性 + 目录的键（未变直接回缓存）
        self._max_now_ms = 0     # 见过的最大墙钟（毫秒）：墙钟回拨靠它认
        self._anchor_bad = None  # 锚点不作数的那一代进程的启动时刻（见 _gen_anchor）
        self._zsrc = None        # 基座会话的库事实源（zcode_subagents.ParentFacts；旧会话没有）
        self._zfacts = []        # 库里的事实（与 _facts 同形，投影时接在它之后）
        self._zchild = {}        # 基座子会话：agentId → {"mark": 签名, "outcome": 终局}
        self._cat = None         # 基座的子代理目录（最近问到的那一份；旧会话、没问到都是 None）
        self._cat_client = None  # 这份目录是问哪个协议客户端要的：换了他就不作数
        self._cat_bad = None     # 回过「没有这个方法」的客户端：不再问他
        self._cat_asked = 0.0    # 上一次去问的时刻（问没问到都算）
        self._cat_ok = 0.0       # 上一次问到的时刻
        self._cat_fail = 0       # 连续没问到的次数（退避用）
        self._cat_dirty = False  # 事件流里见过子代理的起停或状态变化、还没去问过

    # ---- 主 jsonl 定位（lineage 全链，旧→新） ----

    def _main_paths(self, s):
        ids = [x for x in (list(getattr(s, "lineage", None) or [])
                           + [s.session_id]) if x]
        seen, ordered = set(), []
        for i in ids:
            if i not in seen:
                seen.add(i)
                ordered.append(i)
        out = []
        for i in ordered:
            hits = glob.glob(os.path.join(self._projects_root, "*", i + ".jsonl"))
            out.extend(hits)
        return out, ordered

    # ---- meta.json 父子链接（subagents 目录，签名门控重扫） ----

    def _meta_scan(self, s, main_dir):
        if not main_dir:
            return
        ids = [x for x in (list(getattr(s, "lineage", None) or [])
                           + [s.session_id]) if x]
        sig_parts = []
        for i in ids:
            d = os.path.join(main_dir, i, "subagents")
            try:
                sig_parts.append((d, os.stat(d).st_mtime_ns))
            except OSError:
                pass
        sig = tuple(sig_parts)
        if sig == self._meta_dir_sig:
            return
        links = {}
        for d, _ in sig:
            for p in glob.glob(os.path.join(d, "agent-*.meta.json")):
                try:
                    m = json.loads(io.open(p, encoding="utf-8",
                                           errors="replace").read())
                except Exception:
                    continue
                tid = str(m.get("toolUseId") or "")
                aid = os.path.basename(p)[len("agent-"):-len(".meta.json")]
                if tid and _looks_id(aid):
                    links[tid] = aid
        self._meta_links = links
        self._meta_dir_sig = sig

    # ---- 子代理转写三源候选（与 transcript.py 同序） ----

    def _child_candidates(self, main_dir, csids, aid):
        out = []
        if main_dir:
            out.append(os.path.join(main_dir, aid + ".jsonl"))
        la = os.environ.get("LOCALAPPDATA")
        if la and main_dir:
            for c in csids:
                out.append(os.path.join(la, "Temp", "claude",
                                        os.path.basename(main_dir), c,
                                        "tasks", aid + ".output"))
        if main_dir:
            for c in csids:
                out.append(os.path.join(main_dir, c, "subagents",
                                        "agent-" + aid + ".jsonl"))
        return out

    # ---- 进程代锚点（投影据它分本代 / 前代） ----

    def _gen_anchor(self, now_ms, started_ms):
        """交给投影的进程代锚点（毫秒）；这一代的锚点不作数时给 0（投影按「不判代次」办）。

        代次锚点是进程启动那一刻的墙钟，之后事实的时间戳也是墙钟。墙钟回拨以后，本代才写
        的派发带着比锚点还早的时间戳，会被投影当成前代——而前代是确定性死证，真在跑的子
        代理会被判停。回拨看得出来的两种情形：这一拍比这只读模型之前见过的时刻还早 1 秒
        以上（两次刷新之间回拨了）；进程的启动时刻晚于此刻（回拨到了启动之前）。只作废看
        得出来的那一代：宁可这一代少判一次前代，也不把在跑的判死；下一代进程的锚点落在
        回拨后的时间轴上，照常生效。"""
        if not started_ms:
            return 0
        if (self._max_now_ms and now_ms < self._max_now_ms - 1000) \
                or started_ms > now_ms:
            self._anchor_bad = started_ms
            self._max_now_ms = now_ms     # 回拨之后的时间轴从这一拍重新起算
        elif now_ms > self._max_now_ms:
            self._max_now_ms = now_ms
        return 0 if self._anchor_bad == started_ms else started_ms

    # ---- refresh（HTTP 线程独占；reader 不碰） ----

    def refresh(self, s, force=False):
        with self._lock:
            self._last_refresh_at = time.time()   # 内存批：回收护栏的「在用」证据
            paths, csids = self._main_paths(s)
            main_dir = os.path.dirname(paths[-1]) if paths else None
            sig_parts, child_states = [], {}
            main_changed = self._absorb_main(paths, force, sig_parts)
            changed = main_changed
            # ② meta 链接（签名门控）
            self._meta_scan(s, main_dir)
            now_ms = int(time.time() * 1000)
            changed |= self._probe_children(main_dir, csids, sig_parts, child_states)
            facts, links = self._facts, dict(self._meta_links)
            zcode = self._zcode_of(s)
            catalog = None
            if zcode is not None:
                # 换过基座的会话：库里的派发事实接在转写事实之后（迁移前的那段只在转写里），
                # 子会话另算终局；读完库再问基座要目录
                z_changed, parent_changed = self._absorb_store(
                    zcode, force, sig_parts, child_states, links)
                changed |= z_changed
                # 问目录的 0.5 秒那一档只认父会话的新事实：子会话的过程内容不改变目录
                catalog = self._absorb_catalog(s, zcode[1], force, main_changed or parent_changed,
                                               sig_parts)
                # 目录给的在跑派发的身份：库里块上的结构化身份在先，它只补还没结算的那些
                for tid, aid in ((catalog or {}).get("by_tool") or {}).items():
                    links.setdefault(tid, aid)
                base = len(self._facts)
                # 事实自带的序号是它在整张表里的先后，投影靠它认「旧轮证据 / 新轮」；两路各从 0 起号，
                # 接起来时给库里的接在后面，不然重号、先后就乱了
                facts = self._facts + [dict(f, i=base + f["i"]) for f in self._zfacts]
            # 活性必须进缓存签名：进程被收、基座卸了运行时、回合忙闲翻动时主 jsonl 与子转写
            # 常不再新增行，只认文件 stat 的话投影会停在旧状态上
            proc_alive = False
            try:
                p = getattr(s, "_proc", None)
                proc_alive = bool(p is not None and p.poll() is None)
            except Exception:
                pass
            runtime_gone = bool(getattr(s, "_zcode_runtime_gone", False))
            # 代锚点取进程启动与运行时重建里晚的那个：卸过运行时再续上等于换了一代
            started = max(int(getattr(s, "_proc_started_ms", 0) or 0),
                          int(getattr(s, "_zcode_runtime_started_ms", 0) or 0))
            proc_started_ms = self._gen_anchor(now_ms, started)
            busy = bool(getattr(s, "busy", False))
            sig = tuple(sig_parts) + (proc_alive, runtime_gone, busy, proc_started_ms)
            if not changed and self._proj is not None and sig == self._sig:
                return self._proj
            self._sig = sig
            # ⑤ liveness（session 活内存；死会话退化为空）
            proj = project(facts, child_states=child_states,
                           liveness={"proc_alive": proc_alive,
                                     "runtime_gone": runtime_gone,
                                     "busy": busy,
                                     # 进程代锚点——前代派发是死证
                                     "proc_started_ms": proc_started_ms,
                                     # 接的是基座、而且目录这条路在：后台条目的终局只认基座（目录 / 通知 /
                                     # 回执）。基座没有目录方法时这一键为假，后台条目退回凭子会话的终局行
                                     "zcode": zcode is not None and self._cat_bad is None},
                           external_links=links, catalog=catalog)
            self._proj = proj
            return proj

    def _absorb_main(self, paths, force, sig_parts):
        """① 主转写 jsonl 增量吸收，文件的 stat 记进 sig_parts。返回有没有读到新东西。"""
        # 全审G1：任一文件缩水——/rewind 物理截断是
        # 必然路径——整体清空重吸收，被回退回合的旧事实不留驻）
        changed = force
        for p in paths:
            try:
                st = os.stat(p)
            except OSError:
                continue
            if st.st_size < self._main_wm.get(p, 0):
                self._facts = []
                self._main_wm = {}
                self._child = {}
                changed = True
                break
        for p in paths:
            try:
                st = os.stat(p)
            except OSError:
                continue
            sig_parts.append((p, st.st_size, st.st_mtime_ns))
            off = self._main_wm.get(p, 0)
            if st.st_size == off and p in self._main_wm:
                continue
            lines, new_off = _line_chunks(p, off)
            if lines is None:     # 增量读失败（异态）：全量重扫
                lines, new_off = _line_chunks(p, 0)
                if lines is None:
                    continue
            if lines:
                gated = [ln for ln in lines
                         if any(g in ln for g in _FACT_GATE)]
                if gated:
                    base = len(self._facts)
                    new = collect_main_facts(gated)
                    for k, f in enumerate(new):
                        f["i"] = base + k   # 全局事实序（跨增量批单调）
                    self._facts.extend(new)
                    # send 与它的回执常分属两批，必须对
                    # 全表重跑后置分类（幂等），否则跨批次 never 成立
                    try:
                        from .subagent_projection import \
                            reclassify_send_results
                        reclassify_send_results(self._facts)
                    except Exception:
                        pass
            self._main_wm[p] = new_off
            changed = True
        return changed

    def _probe_children(self, main_dir, csids, sig_parts, child_states):
        """③④ 转写侧的子代理：候选 agentId 取回执与 meta 链接，再对三源候选做尾探
        （mtime/size 门控）。返回有没有子代理的尾探重算了。"""
        aids = set()
        # 后台判据与 subagent_projection._is_bg_dispatch 同口径：字段或 ACK 回执形态
        # （CLI 派发常不带 run_in_background 字段，只回 ACK 文本）
        _res_txt = {f["tid"]: (f.get("text") or "", bool(f.get("is_error")))
                    for f in self._facts if f["kind"] == "result"}
        dispatch_bg = {}
        for f in self._facts:
            if f["kind"] != "dispatch":
                continue
            _t = _res_txt.get(f["tid"])
            dispatch_bg[f["tid"]] = bool(f.get("bg")) or bool(
                _t and not _t[1]
                and re.match(r"^\s*(?:Async\s+)?agent\s+launched\s+successfully",
                             _t[0][:400], re.I))
        for f in self._facts:
            if f["kind"] == "result":
                a = _agent_id_from_receipt(
                    f.get("text") or "",
                    bg=dispatch_bg.get(f["tid"], False))
                if a:
                    aids.add(a)   # S2 形态锚：前台散文裸 id 不采
            elif f["kind"] == "send_result":
                if _looks_id(f.get("resumed") or ""):
                    aids.add(f["resumed"])
        aids.update(self._meta_links.values())
        touched = False
        for aid in aids:
            cur = self._child.get(aid)
            pick = None
            for cand in self._child_candidates(main_dir, csids, aid):
                try:
                    st = os.stat(cand)
                except OSError:
                    continue
                if st.st_size <= 0:
                    continue   # 0 字节占位（不是真转写）
                pick = (cand, st.st_size, st.st_mtime_ns)
                break
            if pick is None:
                # 转写不存在（历史被清理/未 flush）——保留旧 outcome
                if cur and cur.get("outcome"):
                    child_states[aid] = cur["outcome"]
                continue
            path, size, mtime = pick
            sig_parts.append((path, size, mtime))
            if cur and cur.get("path") == path and cur.get("size") == size:
                if cur.get("outcome"):
                    child_states[aid] = cur["outcome"]
                continue
            tail_lines = _tail_lines(path, size)
            if tail_lines is None:
                continue
            outcome = child_outcome_from_tail(tail_lines)
            self._child[aid] = {"path": path, "size": size,
                                "outcome": outcome}
            child_states[aid] = outcome
            touched = True
        return touched

    @staticmethod
    def _zcode_of(s):
        """这条会话的子代理事实在 ZCode 会话库里：返回（本工程会话号, 基座会话号）。
        归 CLI 管的旧会话、还没拿到基座会话号的，都是 None——它们只走转写那一路。"""
        from .zcode_store import ZCODE, engine_of
        sid = str(getattr(s, "sid", "") or "")
        base = str(getattr(s, "session_id", "") or "")
        try:
            engine = getattr(s, "engine", None) or engine_of(base)
        except Exception:
            return None
        return (sid, base) if (engine == ZCODE and sid and base) else None

    def _absorb_store(self, zcode, force, sig_parts, child_states, links):
        """换过基座的会话：库里的派发事实（增量）与子会话的终局（签名没变不重算）。
        库读不到时两样都留住上一份——读源坏了不等于子代理没了。返回（有没有新东西, 父会话的事实
        有没有新东西）：后者不含子会话的过程内容，问目录按它认「有新事实」。"""
        from . import zcode_subagents as zs
        sid, base = zcode
        src = self._zsrc
        if src is None or (src.sid, src.session_id) != (sid, base):
            src = self._zsrc = zs.ParentFacts(sid, base)
        self._zfacts, parent_changed = src.refresh(force=force)
        changed = parent_changed
        links.update(src.links())
        kids = zs.children(sid, base)
        if kids is None:
            for aid, v in self._zchild.items():
                child_states[aid] = v["outcome"]
            return changed, parent_changed
        seen = set()
        for k in kids:
            aid = k["agent_id"]
            if not _looks_id(aid):
                continue
            seen.add(aid)
            mark = (k["updated"], k["turns"])
            sig_parts.append(("store", k["id"]) + mark)
            cur = self._zchild.get(aid)
            if cur is not None and cur["mark"] == mark:
                child_states[aid] = cur["outcome"]
                continue
            outcome = zs.child_outcome(sid, k["id"], k["updated"])
            self._zchild[aid] = {"mark": mark, "outcome": outcome}
            child_states[aid] = outcome
            changed = True
        for aid in [a for a in self._zchild if a not in seen]:
            self._zchild.pop(aid, None)
            changed = True
        return changed, parent_changed

    # ---- 基座的子代理目录（在跑还是结束以它为准；只有换过基座的会话去问） ----

    def _catalog_client(self, s):
        """问目录该用的协议客户端：会话接上了、进程是它的、运行时在、它没说过没有这个方法才给，
        否则 None。换了客户端或基座卸了运行时，上一份目录说的是另一代运行时的事，先作废。"""
        client = getattr(s, "_zc", None)
        proc = getattr(s, "_proc", None)
        if (client is None or not getattr(s, "alive", False)
                or not getattr(client, "alive", False)
                or proc is None or proc is not client.proc
                or getattr(s, "_zcode_runtime_gone", False)):
            self._drop_catalog()
            return None
        if client is not self._cat_client:
            if self._cat_bad is not None and self._cat_bad is not client:
                self._cat_bad = None      # 说没有这个方法的那个客户端已经换掉了
            self._drop_catalog()
            self._cat_client = client
        return None if client is self._cat_bad else client

    def _drop_catalog(self):
        self._cat = self._cat_client = None
        self._cat_asked = self._cat_ok = 0.0
        self._cat_fail = 0

    def _absorb_catalog(self, s, base, force, parent_changed, sig_parts):
        """按节流问基座要子代理目录，返回这一拍能用的（没有是 None），并把它的键记进缓存签名。
        真去问的那一拍，目录的快照不早于库的；被节流挡住的那一拍用的是 90 秒内问到的最近一份——库里
        已经落下的终态（通知、前台回执）不靠它翻回，见判定链。parent_changed 是父会话的事实有没有新东西。"""
        from . import zcode_subagent_catalog as zc
        client = self._catalog_client(s)
        if client is not None:
            now = time.monotonic()
            need = self._catalog_need()
            if self._want_catalog(now, force, parent_changed, self._cat_dirty, need["pending"]):
                self._cat_dirty = False       # 问了才清：这一拍被节流挡住的话，标记留给下一拍
                self._cat_asked = now
                cat, why = zc.fetch(client, base, need)
                # 问的途中换了进程（会话对象上已经不是这个客户端了）：这份是上一代的，不留
                if cat is not None and client is self._cat_client and client is getattr(s, "_zc", None):
                    self._cat, self._cat_ok, self._cat_fail = cat, now, 0
                else:
                    self._cat_fail += 1
                    if why == "unsupported":
                        self._cat_bad, self._cat, self._cat_client = client, None, None
                        # 这个客户端之后不再问了，这一条就是它退回只凭会话库判的唯一痕迹
                        log.warning("这版基座没有 %s：子代理在跑还是结束只凭会话库里的通知与回执判 sid=%s",
                                    zc.METHOD, base)
        cat = self._cat
        if cat is not None and time.monotonic() - self._cat_ok > _CATALOG_STALE_S:
            cat = None           # 太久没问到了：它说的是过去，这一拍只凭库判
        sig_parts.append(("catalog", zc.key(cat)))
        return cat

    def _want_catalog(self, now, force, changed, dirty, pending):
        """这一拍去不去问目录。目录请求在基座那头排在普通请求队列里、与发送同队（停止是插队的），所以有节流：
        目录里有在跑的子代理、或者有派发还没认到代理号（它在跑，库里此刻还给不出它的身份，只能问目录）3 秒一次，
        只有子会话的 30 秒一次；父会话有新事实（派发 / 回执 / 通知 / 续派）或事件标记的 0.5 秒一次（一拍里连来
        几条事件只问一次）。上一次没问到按退避重试，新事实也不插队——否则事实一多每拍都去撞。"""
        gap = now - self._cat_asked
        if force or not self._cat_asked:
            return True
        if self._cat_fail:
            return gap >= _CATALOG_BACKOFF_S[min(self._cat_fail, len(_CATALOG_BACKOFF_S)) - 1]
        if (changed or dirty) and gap >= _CATALOG_EVENT_S:
            return True
        if pending or (self._cat and self._cat["running"]):
            return gap >= _CATALOG_RUN_S
        return bool(self._zchild) and gap >= _CATALOG_IDLE_S

    def _catalog_need(self):
        """这一拍必须从目录里裁定到的条目：还在跑、还没认到代理号的派发（启动就失败的那条已经有了结论，
        不算），上一拍判成中断的，结论是目录给的那些。已结束的那一段是分页给的，没覆盖到它们就得接着翻——
        这些条目没有目录可依就会跳回只凭库的判定。pending：有没有这样的派发（它一定在跑）。

        目录里只会有带代理号的、或者在跑的子会话。没有代理号又不是推断判死的（启动就失败：回执落了终态，
        子会话没建起来）不在里面，不为它翻页。上一拍目录里已经有它的（在跑的或已结束的有它）只认代理号、不收
        它的调用号：裁定由它那一行给出，而目录每个代理只带最新一轮的调用号，多轮条目的旧轮调用号永远对不上，
        收了就每一拍都翻到上限。"""
        tids, aids, pending = set(), set(), False
        cat = self._cat or {}
        running, ended = cat.get("running") or {}, cat.get("ended") or {}
        for key, ent in (self._proj or {}).get("agents", {}).items():
            aid = str(ent.get("agentId") or "")
            if ent.get("status") == "running":
                if key.startswith("pending:"):
                    tids.add(key[len("pending:"):])
                    pending = True
                continue
            if not aid and not ent.get("lost"):
                continue
            if aid and ent.get("status") != "interrupted" and aid not in ended:
                continue
            if aid:
                aids.add(aid)
                if aid in running or aid in ended:
                    continue
            tids.update(ent.get("tids") or [])
        return {"tids": tids, "aids": aids, "pending": pending}

    def note_catalog_event(self, method, params, session_id):
        """基座的一条通知里有没有子代理的起停或状态变化（见 catalog_event）：有就记一笔，下一拍刷新去问
        基座的目录。事件线程上调，只置一个标记。"""
        try:
            if catalog_event(method, params, session_id):
                self._cat_dirty = True
        except Exception:
            pass

    def tid_to_aid(self, tid):
        with self._lock:
            return (self._proj or {}).get("tidMap", {}).get(str(tid or "")) or ""

    def aids_to_tids(self, aid):
        """agentId → 全部派发 tid（tidMap 反向 + agents.tids）。

        用途：停止子代理的 task-notification 只带 <task-id>（=agentId），
        **不带 tool-use-id**——镜像侧要拿到投影行键（tid）才能把 SUB 行
        从 running 翻终态。

        返回**全部** tid：续派链（SendMessage 多轮）里同一 agentId 对应多个
        tid，当前在跑的是**最新**那个——只返回最早一个会关错行（关到早已终态
        的旧行），而真在跑的行继续假运行（复审实锤）。由投影层按「仍是
        running 的那行」自行挑（v4feed 按 childTopic 归并是主路，本反查只作
        兜底）。"""
        k = str(aid or "")
        if not k:
            return []
        with self._lock:
            out = []
            m = (self._proj or {}).get("tidMap", {}) or {}
            for t, a in m.items():
                if a == k and t not in out:
                    out.append(str(t))
            ag = ((self._proj or {}).get("agents") or {}).get(k) or {}
            for t in (ag.get("tids") or []):
                if t and str(t) not in out:
                    out.append(str(t))
            return out

    def aid_to_tid(self, aid):
        """兼容旧调用：取**最后一个** tid（续派链里最新=当前轮），无则空串。"""
        r = self.aids_to_tids(aid)
        return r[-1] if r else ""


_models = {}
_models_lock = threading.Lock()


def catalog_event(method, params, session_id=""):
    """基座的一条通知是不是子代理的起停或状态变化。这些只以事件的形式经过父会话的事件流、不落库（停在半路、
    被挡、起停都是 session.updated，载荷原样透传、没有子类型字段），所以只认载荷的形状：子代理的起停带
    agentId 与 childSessionId，后台任务带 taskKind，派发与续派是父会话上的工具事件。子代理自己的工具调用
    在父流上是镜像（source 是 subagent，带的是它调的那个工具名）——哪怕它调的也是 Agent，那是子会话的
    目录，不在此列。"""
    if method != "session/event" or not isinstance(params, dict):
        return False
    sid = params.get("sessionId")
    if sid and session_id and sid != session_id:
        return False
    typ, p = params.get("type"), params.get("payload")
    p = p if isinstance(p, dict) else {}
    if typ == "session.updated":
        return ("agentId" in p and "childSessionId" in p) or p.get("taskKind") == "subagent"
    return (typ == "tool.updated" and p.get("source") != "subagent"
            and p.get("toolName") in _CATALOG_TOOLS)


def note_catalog_event(sid, method, params, session_id=""):
    """事件线程上的入口：是子代理的起停或状态变化就给这条会话的读模型记一笔（没有读模型的不建——它还没被
    查询过，头一回查询本来就会去问）。"""
    if not catalog_event(method, params, session_id):
        return
    m = _models.get(str(sid or ""))
    if m is not None:
        m._cat_dirty = True


def poke_catalog(sid):
    """用户刚停了一个后台子代理：让这一条会话的读模型下一拍一定去问目录。基座回「它已经停了」的
    那一路本工程不合成终态（在跑还是结束以基座为准），面板上那一行要等目录把它挪到已结束才收场；
    这里把节流清开，紧跟的那一次查询就问到，不必等常规间隔（没有读模型的不建，理由同上）。"""
    m = _models.get(str(sid or ""))
    if m is not None:
        with m._lock:
            m._cat_dirty = True
            m._cat_asked = 0.0


def get_model(sid, projects_root=None):
    with _models_lock:
        m = _models.get(sid)
        if m is None:
            m = _models[sid] = SubagentReadModel(sid,
                                                 projects_root=projects_root)
        return m
