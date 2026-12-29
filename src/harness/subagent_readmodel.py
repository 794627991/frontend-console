# -*- coding: utf-8 -*-
"""子代理冷查询读模型（IO 层，对位 ZCode subagent-observation.ts）。

每会话一只（get_model 注册表）：主会话 jsonl 按字节水位增量吸收成事实表，
子代理转写三源候选尾探（mtime 门控），meta.json 一次性读父子链接——
全部喂 subagent_projection.project 现算投影。真源=磁盘：F5/切会话/后端
重启的正确性由数据源决定而非内存（designer 方案，用户拍板「全盘抄
ZCode」）。

性能口径（方案第五节）：稳态 refresh = N 次 stat + 未变文件零读盘 +
增量尾读；首查全扫一次（55MB≈0.23s 实证同款子串门控）。fact 表
append-only 随会话生灭（内存），不入盘。
"""
import glob
import io
import json
import os
import re
import threading
import time

from .subagent_projection import (collect_main_facts, child_outcome_from_tail,
                                  project, _agent_id_from_receipt,
                                  _looks_id, FRESH_WINDOW_MS)

_TAIL_BYTES = 65536        # 子代理转写尾探窗口（覆盖几十行足够）
_FACT_GATE = ('"tool_use"', '"tool_result"', 'task-notification')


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
        self._sig = None         # 缓存签名：文件 stat + liveness + 秒数（未变直接回缓存）
        self._max_now_ms = 0     # 见过的最大墙钟（毫秒）：墙钟回拨靠它认
        self._anchor_bad = None  # 锚点不作数的那一代进程的启动时刻（见 _gen_anchor）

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
            # ① 主文件增量吸收（全审G1：任一文件缩水——/rewind 物理截断是
            # 必然路径——整体清空重吸收，被回退回合的旧事实不留驻）
            sig_parts = []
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
            # ② meta 链接（签名门控）
            self._meta_scan(s, main_dir)
            # ③ 候选 agentId：dispatch 回执提取 + meta 链接值
            aids = set()
            # 后台判据与 project._is_bg 同口径：字段或 ACK 回执形态（CLI 派发
            # 常不带 run_in_background 字段，只回 ACK 文本）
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
            # ④ 子代理尾探（mtime/size 门控 + child_fresh）
            now_ms = int(time.time() * 1000)
            child_states, child_fresh = {}, {}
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
                if now_ms - int(mtime // 1_000_000) < FRESH_WINDOW_MS:
                    child_fresh[aid] = True   # st_mtime_ns（纳秒）→ms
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
                changed = True
            # liveness 必须进缓存签名：停止（强杀 CLI）或进程异常退出时主 jsonl 与
            # 子转写常不再新增行（但转写 mtime 常仍在近 120s 新鲜窗内），只认文件 stat
            # 的话投影会永远停在旧的 running
            proc_alive = False
            try:
                p = getattr(s, "_proc", None)
                proc_alive = bool(p is not None and p.poll() is None)
            except Exception:
                pass
            proc_started_ms = self._gen_anchor(
                now_ms, int(getattr(s, "_proc_started_ms", 0) or 0))
            busy = bool(getattr(s, "busy", False))
            sig = tuple(sig_parts) + (proc_alive, busy, proc_started_ms,
                                      now_ms // 1000)
            if not changed and self._proj is not None and sig == self._sig:
                return self._proj
            self._sig = sig
            # ⑤ liveness（session 活内存；死会话退化为空）
            proj = project(self._facts, child_states=child_states,
                           liveness={"proc_alive": proc_alive,
                                     "busy": busy,
                                     # 进程代锚点——本代派发的代理
                                     # 静默不判死（守望型实锤误杀）
                                     "proc_started_ms": proc_started_ms,
                                     "now_ms": now_ms,
                                     "child_fresh": child_fresh},
                           external_links=self._meta_links)
            self._proj = proj
            return proj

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


def get_model(sid, projects_root=None):
    with _models_lock:
        m = _models.get(sid)
        if m is None:
            m = _models[sid] = SubagentReadModel(sid,
                                                 projects_root=projects_root)
        return m
