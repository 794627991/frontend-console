# -*- coding: utf-8 -*-
"""子代理冷查询投影（ZCode subagent-session-query.ts 的 Python 版，纯函数零 IO）。

设计定调（用户拍板「全盘抄 ZCode，不要自己造轮子」）：/agents 不再维护增量
状态，每次查询从磁盘持久事实（主会话 jsonl 行 + 子代理转写尾探 + meta.json
父子链接）现算投影。F5/切会话/后端重启的正确性由「唯一真源=磁盘」构造性
保证，而非补丁——历次实锤（bg 假 done/乱序幻影/迁键丢映射/merge 覆写）
所针对的整类问题在无状态投影里不存在。

三层分工（对位 ZCode）：
  collect_main_facts      主 jsonl 行 → 有序事实表（本模块，纯）
  child_outcome_from_tail 子代理转写尾行 → 终局状态（本模块，纯；
                         IO/水位由 subagent_readmodel 负责）
  project                 事实+尾探+活性 → agents/tidMap（本模块，纯，
                         状态判定链=优先级契约，对位 runningStatus/endedStatus）

磁盘事实形态（CLI 2.1.293 实测）：
  · assistant 行 content[].tool_use：name∈{Agent,Task}（派发）/
    SendMessage（续派）；input 带 description/subagent_type/
    run_in_background/to/message
  · user 行 content[].tool_result：前台=结果文本；后台 ACK=纯文本
    "agentId: xxx (internal ID…)"；SendMessage 回执=JSON resumedAgentId
  · task-notification：type=user 行、message.content 为 XML 字符串、
    origin.kind=="task-notification"——<task-id>(=agentId)/<tool-use-id>/
    <status>completed|stopped|failed|cancelled|…</status>/<summary>
  · 子代理独立转写 projects/<主sid>/subagents/agent-<agentId>.jsonl
    （行同构，顶层 agentId+isSidechain:true）+ agent-<agentId>.meta.json
    （toolUseId 父子链接/requestShape=foreground|background）

换过基座的会话（ZCode）没有这些转写：事实由 zcode_subagents 从会话库读出来，形状与上表
一致（派发 / 回执 / 续派 / 续派回执 / 完成通知），投影不区分是谁给的——它多给两样：
派发事实带结构化身份（aid），完成通知的 summary 已经是结论原文。那边的「在跑」同样是
从持久事实加活性推出来的：后台启动的回执一落库就是 completed，所以启动确认不算终态的
判据（下面 project 里的 ACK 形态）对两路一样要紧。通知的 status 还有 parked：子代理停在
半路、自己的后台工作还在跑，之后还会再来终态——它不是终态，条目保持运行中。

基座会话另有一路权威：app-server 的子代理目录（zcode_subagent_catalog 问来的，project 的 catalog）。在跑还是
结束以它为准，排在库里推出来的各条规则之前——任务登记表在基座内存里、不落盘，运行时被回收后重建时光凭库
推不准。它只补两样库给不出的：还没结算的派发是谁（身份走 external_links 进来，这里不另写）、此刻的状态。
拿不到目录（旧会话、进程不在、请求失败、基座正忙）就是 None：判定链只认确定性的东西（通知、前台回执、
进程在不在、是不是前代派发的），其余按在跑画——转写多久没动、回执到没到都不拿来猜生死（_settle_status）。
"""
import json
import re

# ---- 常量（与 ZCode 同源的契约口径）----

_SUBAGENT_TOOLS = ("Agent", "Task")
# cancel 语义正则（ZCode CANCELLATION_PATTERN 对位）
_RE_CANCEL = re.compile(r"abort|cancel|interrupt|stop(?!e)", re.I)
# 后台 ACK 纯文本 agentId（宽松版——仅对 bg=True 回执使用，见
# _agent_id_from_receipt 的形态锚说明）
_RE_ACK_LOOSE = re.compile(r"agentId:\s*([0-9a-zA-Z_-]{8,64})")
# 后台派发回执（ACK）行首锚定：CLI 对 Agent/Task 的派发常不带
# run_in_background 字段、直接回这条「Async agent launched successfully…」
# ——与 v4feed.is_bg_ack 的文本支同口径；JSON 回执不在此层判 ACK（前台 JSON
# 回执自带 agentId 是正常终态，判 ACK 会把终态吞掉）。按字段判后台会把后台
# 子代理当条目 bg=False，主回合 busy 落下时被判「前台条目而回合空闲」→
# interrupted+deadEvi（前端当场标已完成，后台其实还在跑）
_RE_ACK_HEAD = re.compile(
    r"^\s*(?:Async\s+)?agent\s+launched\s+successfully", re.I)
# SendMessage 回执 JSON
_RE_RESUMED = re.compile(r"resumedAgentId[\"'\s:]+([0-9a-zA-Z_-]{8,64})")
_RE_AGENT_JSON = re.compile(r"[\"']agentId[\"'\s:]+([0-9a-zA-Z_-]{8,64})")
_RE_ANY_ID = re.compile(r"^[0-9a-zA-Z_-]{8,64}$")
# task-notification XML 字段
_RE_XML = {
    "task_id": re.compile(r"<task-id>([^<]+)</task-id>"),
    "tid": re.compile(r"<tool-use-id>([^<]+)</tool-use-id>"),
    "status": re.compile(r"<status>([^<]+)</status>"),
    "summary": re.compile(r"<summary>([^<]*)</summary>", re.S),
}
# 尾探：STREAM_RECOVERY 类半截行不算终态（ZCode 防御对位）
_RE_STREAM_RECOVERY = re.compile(r"stream.?recovery", re.I)

_PARKED = "parked"             # 通知的中间态：子代理停在半路，自己的后台工作还在跑
# 基座子代理目录给的终态 → 条目的状态。lost 是「这一次运行没有结束就断了」（进程退出、运行时被
# 回收时它还在跑）；基座重新续上会话时自己把它对成 lost——硬杀之后 metadata.json 还写着 running，
# 只有目录说得清
_END_FROM_CATALOG = {"success": "done", "failed": "err", "cancelled": "stopped",
                     "lost": "interrupted"}


def _ts_ms(v):
    """ISO 时间戳 → epoch ms（与 registry 版同款，前端契约是 ms 数字）。"""
    import datetime
    s = str(v or "").strip()
    if not s:
        return 0
    try:
        s2 = s.replace("Z", "+00:00")
        return int(datetime.datetime.fromisoformat(s2).timestamp() * 1000)
    except Exception:
        try:
            return int(float(s))
        except Exception:
            return 0


def _looks_id(s):
    return bool(s) and bool(_RE_ANY_ID.match(str(s)))


def _content_text(c):
    """tool_result content（list[Block]|str）→ 文本。"""
    if isinstance(c, list):
        return "\n".join(str(b.get("text") or "")
                         for b in c if isinstance(b, dict))
    return str(c or "")


# ---- ① 主 jsonl 行 → 有序事实表 ----

def _notify_fact(xml, ts):
    """task-notification XML → notify 事实（三种落盘形态共用一套字段解析）。"""
    def _g(k):
        m = _RE_XML[k].search(xml)
        return m.group(1).strip() if m else ""
    return {"kind": "notify", "tid": _g("tid"), "task_id": _g("task_id"),
            "status": _g("status"), "summary": _g("summary")[:200], "ts": ts}


def collect_main_facts(lines):
    """行迭代器 → 事实列表（dict，按出现序）。

    五类事实：dispatch / result / notify / send / send_result。
    行门控由 caller 做（子串快筛）；本函数容忍脏行（跳过不炸）。
    跳过：parent_tool_use_id（子代理链内部行）/ isSidechain / isMeta。
    task-notification 有三种落盘形态，都认：老的 type=user + origin.kind；
    新的 queue-operation（operation=enqueue，content 即 XML）与 attachment
    的 queued_command（prompt 即 XML）——只认老形态会让完成通知整个消失。
    """
    facts = []
    for line in lines:
        try:
            o = json.loads(line)
        except Exception:
            continue
        if not isinstance(o, dict):
            continue
        if o.get("parent_tool_use_id") or o.get("isSidechain") or o.get("isMeta"):
            continue
        ts = _ts_ms(o.get("timestamp"))
        typ = o.get("type")
        # task-notification：user 行 + origin.kind（XML content）
        org = o.get("origin") or {}
        if typ == "user" and isinstance(org, dict) and org.get("kind") == "task-notification":
            msg = o.get("message") or {}
            c = msg.get("content") if isinstance(msg, dict) else None
            xml = _content_text(c) if not isinstance(c, str) else c
            if "<task-notification>" not in str(xml):
                continue
            facts.append(_notify_fact(xml, ts))
            continue
        if typ == "queue-operation" and o.get("operation") == "enqueue":
            xml = o.get("content")
            if isinstance(xml, str) and "<task-notification>" in xml:
                facts.append(_notify_fact(xml, ts))
            continue
        if typ == "attachment":
            att = o.get("attachment")
            if isinstance(att, dict) and att.get("type") == "queued_command":
                xml = att.get("prompt")
                if isinstance(xml, str) and "<task-notification>" in xml:
                    facts.append(_notify_fact(xml, ts))
            continue
        if typ not in ("assistant", "user"):
            continue
        msg = o.get("message") or {}
        blocks = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(blocks, list):
            continue
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if typ == "assistant" and b.get("type") == "tool_use":
                n = str(b.get("name") or "")
                inp = b.get("input") or {}
                tid = str(b.get("id") or "")
                if n in _SUBAGENT_TOOLS:
                    facts.append({
                        "kind": "dispatch", "tid": tid,
                        "type": str(inp.get("subagent_type")
                                    or inp.get("agent_type") or "Task"),
                        "desc": str(inp.get("description") or "")[:200],
                        "prompt1": str(inp.get("prompt") or "").strip()
                        .split("\n")[0][:60],
                        "bg": bool(inp.get("run_in_background")),
                        "ts": ts})
                elif n == "SendMessage":
                    m1 = str(inp.get("message") or "").strip().split("\n")[0]
                    facts.append({
                        "kind": "send", "tid": tid,
                        "to": str(inp.get("to") or "").strip(),
                        "msg1": m1[:60], "ts": ts})
            elif typ == "user" and b.get("type") == "tool_result":
                txt = _content_text(b.get("content"))
                tid = str(b.get("tool_use_id") or "")
                err = bool(b.get("is_error"))
                # 内存批：回执文本截断入档——facts 表 append-only 随会话永驻，
                # 旧实现整段保留 tool_result 全文（Bash/Read 输出几十 KB 常态，
                # 多子代理会话主转写几乎全是工具行）。本表全部消费方的取值
                # 都在前缀：_agent_id_from_receipt（ACK/JSON 回执都在头部）、
                # reclassify 的 resumedAgentId（回执形态）、project 的
                # brief [:200] 与 launched successfully 判定（CLI ACK 固定
                # 开头文案）。2000 与 v4feed 的 brief 口径同值。
                facts.append({"kind": "result", "tid": tid,
                              "text": txt[:2000], "is_error": err, "ts": ts})
    # send_result 后置分类——回执文本必须 (a)tid 有对应 send 事实
    # (b)resumedAgentId 命中。前向判定会让「前台回执正文里引用
    # resumedAgentId: xxx」被误判成 SendMessage 回执：前台终态被吞+
    # 幻影条目 running+bg 永跑
    reclassify_send_results(facts)
    for i, f in enumerate(facts):
        f["i"] = i   # 全局事实序（行序）——新轮越界判定的基准
    return facts


def reclassify_send_results(facts):
    """send_result 后置分类（幂等，可对全表重跑）。

    增量读取时 `send` 与它的 tool_result 常分属两批（readmodel 每次只吃
    新增行）——只对**本批**做后置分类的话跨批次永远不成立：续派回执被当
    普通 result，该轮不被计为 send_result，正在跑的子代理被提前标 done 且
    brief 直显一段 JSON。caller 在每批 extend 后对本函数全表重跑一次即可
    （O(n)，且已分类项因 kind 已非 result 自然跳过）。
    """
    send_tids = {f["tid"] for f in facts if f.get("kind") == "send"}
    for f in facts:
        if f.get("kind") != "result" or f.get("tid") not in send_tids:
            continue
        m = _RE_RESUMED.search(f.get("text") or "")
        if m:
            f["kind"] = "send_result"
            f["resumed"] = m.group(1)
            f["ok"] = not f.get("is_error")
            f["text"] = (f.get("text") or "")[:200]


# ---- ② 子代理转写尾探 → 终局状态（ZCode lastChildOutcome 对位） ----

def child_outcome_from_tail(tail_lines):
    """子代理转写尾行（最后 N 行，caller 截取）→ 终局 dict。

    规则（对位 ZCode）：顶层 result 行优先；最后 assistant 含 tool_use
    =mid_flight（在干活）；仅 text/thinking=终局 success+summary；
    STREAM_RECOVERY 半截行不算终态。返回 {terminal, status, summary,
    endedAt, lastActive}（terminal=False 表示仍在飞/无定论）。
    """
    out = {"terminal": False, "status": "", "summary": "",
           "endedAt": 0, "lastActive": 0, "tokens": 0, "toolN": 0}
    for line in reversed(tail_lines or []):
        # 逆序找最顶层结论：先遇 result 行直接定；否则**最后一条 assistant**
        # （ZCode at(-1) 语义——逆序遇第一条 assistant 即定案，不得
        # 越过终局 text 向更早的 tool assistant 探——否则主流尾部形态
        # [tool_asst, user, text_asst] 被误判 mid_flight）
        try:
            o = json.loads(line)
        except Exception:
            continue
        if not isinstance(o, dict):
            continue
        ts = _ts_ms(o.get("timestamp")) or out["lastActive"]
        if ts:
            out["lastActive"] = max(out["lastActive"], ts)
        typ = o.get("type")
        if typ == "result" and not out["terminal"]:
            sub = str(o.get("subtype") or "")
            err = bool(o.get("is_error"))
            txt = str(o.get("result") or "")[:200]
            if _RE_STREAM_RECOVERY.search(sub) or _RE_STREAM_RECOVERY.search(txt):
                continue   # 恢复中半截行，不算终态
            out["terminal"] = True
            out["status"] = "err" if (err or sub in ("error_max_turns",
                                                     "error_during_execution")) else "done"
            out["summary"] = txt
            out["endedAt"] = ts
            # 顶层 result 行带 usage（与主会话 result 同构）——
            # 用量只在此提取（ZCode：在飞的那条还没有账）
            u = o.get("usage") or {}
            try:
                out["tokens"] = int(u.get("total_tokens") or 0) or out["tokens"]
                out["toolN"] = int(u.get("tool_uses") or u.get("num_turns")
                                   or 0) or out["toolN"]
            except Exception:
                pass
            continue
        if typ == "assistant" and not out["terminal"]:
            msg = o.get("message") or {}
            blocks = msg.get("content") if isinstance(msg, dict) else None
            if not isinstance(blocks, list):
                continue
            has_tool = any(isinstance(x, dict) and x.get("type") == "tool_use"
                           for x in blocks)
            # API 出错时 CLI 写的合成行（isApiErrorMessage）是纯文本，但不是结论：这一轮失败告终，按出错定案。
            # 不认它的话下面「纯文本=成功」会把失败的子代理记成完成
            if o.get("isApiErrorMessage"):
                out["terminal"] = True
                out["status"] = "err"
                out["summary"] = "\n".join(str(x.get("text") or "")
                                           for x in blocks if isinstance(x, dict))[:200]
                out["endedAt"] = ts
                return out
            if has_tool:
                # 末条 assistant=SubagentHandback 交付（工坊协议：报告交付即终局，
                # 其后 user(tool_result) 是 CLI 确认回执）——按 generic tool_use
                # 判 mid_flight 的话，notify 又被 last_round 旧轮证据拦截后掉进
                # saw_receipt 兜底误判 interrupted+lost（用户实锤「复审完成的
                # reviewer 显示中断」）。handback 形态
                # 定案 done（summary 取 input 最长字段，与转写 text 化同口径）
                hb = next((x for x in blocks if isinstance(x, dict)
                           and x.get("type") == "tool_use"
                           and x.get("name") == "SubagentHandback"), None)
                if hb is not None:
                    _rep = ""
                    try:
                        for _v in (hb.get("input") or {}).values():
                            if isinstance(_v, str) and len(_v) > len(_rep):
                                _rep = _v
                    except Exception:
                        _rep = ""
                    if _rep.strip():
                        out["terminal"] = True
                        out["status"] = "done"
                        out["summary"] = _rep[:200]
                        out["endedAt"] = ts
                        return out
                # 最后 assistant 在调工具=在干活（ZCode hasToolRound 防御）
                return out
            # 最后 assistant 纯文本=终局 success——立即定案（不再向更早探）
            txt = "\n".join(str(x.get("text") or "")
                            for x in blocks if isinstance(x, dict))
            out["terminal"] = True
            out["status"] = "done"
            out["summary"] = txt[:200]
            out["endedAt"] = ts
            return out
        # 其他行（user/attachment…）继续逆序
    return out


# ---- ③ 投影（状态判定链=优先级契约） ----

def _agent_id_from_receipt(txt, bg=False):
    """回执文本提 agentId（双锚）：
    · bg=True（后台派发的回执=ACK 形态）：任意位置 agentId: 提取——生产
      ACK 实测带 "Task " 前缀（"Task agentId: xxx (internal ID)"），纯
      行首锚会漏；后台回执文本出自 CLI 本体，形态可信
    · bg=False（前台回执）：JSON 形态（strip 后 { 开头且整串 parse 成
      dict）走键提取——前台回执正文里引用 "agentId: xxx" 的散文/协议
      说明不采（按散文提取会让前台终态被吞+幻影 running）"""
    s = str(txt or "")
    if bg:
        m = _RE_ACK_LOOSE.search(s)
        return m.group(1) if m and _looks_id(m.group(1)) else ""
    st = s.strip()
    if st.startswith("{"):
        # 真实前台回执=首个 JSON 对象后跟结论文本——取 {...} 段 parse，
        # 整串 parse 必失败（实测 '{"agentId":...} 结论 PASS'）
        end = st.find("}")
        segs = [st[:end + 1]] if end > 0 else []
        segs.append(st)
        for seg in segs:
            try:
                j = json.loads(seg)
            except Exception:
                continue
            if isinstance(j, dict):
                v = str(j.get("agentId") or "")
                if _looks_id(v):
                    return v
    return ""


def _status_from_notify(st):
    """notification <status> → done/err/stopped/interrupted（未知值保守归 done）。

    `stopped` 与 `interrupted` 必须分开：stopped 是用户 / 系统主动停掉的**确定性事实**，
    interrupted 是「没有正常收尾」（基座自报中断、进程没了、运行时被卸、目录判 lost）。
    混成一个值前端就分不出「被停的」和「断掉的」。
    """
    s = str(st or "").strip().lower()
    if s in ("completed", "success", ""):
        return "done"
    if s in ("failed", "error"):
        return "err"
    if s in ("cancelled", "canceled", "stopped", "killed"):
        return "stopped"
    if s in ("interrupted",):
        return "interrupted"
    return "done"


def _is_cur_gen(ent, proc_start):
    """本代判据：t0/lastActive 在进程代锚点之后才算本代（旧链路 proc_start=0 放行）。
    留 1 秒容差：jsonl 时间戳可能是整秒（毫秒位归零），进程启动落在同秒中段时
    严格比较会把本代派发误判成前代——真在跑的子代理被当场判死。"""
    if not proc_start:
        return True
    return max(int(ent.get("t0") or 0), int(ent.get("lastActive") or 0)) >= proc_start - 1000



def _mark_dead(ent, done_at):
    """没有正常收尾：interrupted + lost + deadEvi。deadEvi 是给前端的确定性死证——前端的失联闸
    只认它当场落定，没有它的 interrupted 要等闸。"""
    ent["status"] = "interrupted"
    ent["lost"] = True
    ent["deadEvi"] = True
    ent["doneAt"] = done_at


def _apply_notifies(notifies, ents, tid_map, last_round_i):
    """通知事实落到条目上（bg 权威；tid 或 task_id 双反查）。parked 是中间态：不定终态，只记一笔时刻。"""
    for n in notifies:
        tid_n = n.get("tid") or ""
        aid = tid_map.get(tid_n) or ""
        if not aid and _looks_id(n.get("task_id") or ""):
            aid = n["task_id"]
        ent = ents.get(aid) if aid else None
        if ent is None:
            # ACK 未落盘窗口（dispatch 已 flush、回执没有）——条目
            # 尚在 pending:tid 键。notify 自带 task_id，直接迁键落终态（对位
            # 旧 registry 迁键语义；ACK 一旦落盘后续投影自然同键收敛）
            pend = ents.get("pending:" + tid_n)
            if pend is not None and _looks_id(aid):
                pend["agentId"] = aid
                pend["found"] = True
                ents[aid] = pend
                ents.pop("pending:" + tid_n, None)
                tid_map[tid_n] = aid
                ent = pend
            else:
                continue
        elif n.get("i", 0) < last_round_i.get(aid, -1):
            continue   # 旧轮通知：新轮已开（更晚的 send），不再定终态
        if str(n.get("status") or "").strip().lower() == _PARKED:
            # 它停在半路、自己的后台工作还在跑，之后还会再来终态。不定终态、不写结论：它上一轮的
            # 回复不是这一趟的结论，尾探却会把它读成「完成」——记下的时刻就是给判定链认这个的
            ent["_parked"] = n.get("ts") or 0
            ent["lastActive"] = max(ent["lastActive"], ent["_parked"])
            continue
        ent.pop("_parked", None)
        st = _status_from_notify(n.get("status"))
        ent["status"] = st
        ent["doneAt"] = n.get("ts") or 0
        if st == "interrupted":
            # CLI notification 自报的中断=确定性证据（区别于静默猜测）
            ent["deadEvi"] = True
        ent["lastActive"] = max(ent["lastActive"], ent["doneAt"])
        if n.get("summary"):
            ent["brief"] = n["summary"]


def _catalog_end(ent, aid, catalog, last_send):
    """基座的子代理目录给的终态 → 写进条目的字段。不给（None）的三种情形：目录里没有它；这个代理续派过而
    目录没给结束时刻（分不出是这一轮的还是上一轮的）；结束时刻不晚于最后一轮续派（上一轮的终态，续派已经
    开了新轮）。目录给不了结论原文时条目自己的 brief 留着。"""
    row = catalog["ended"].get(aid)
    if row is None:
        return None
    at = int(row.get("doneAt") or 0)
    if last_send and (not at or last_send >= at):
        return None
    out = {"status": _END_FROM_CATALOG[row["status"]], "doneAt": at or int(ent["lastActive"])}
    out["lastActive"] = max(int(ent.get("lastActive") or 0), out["doneAt"])   # 与通知、尾探两条路一样推进
    if row["status"] == "lost":
        # 对位本模块判死的口径：interrupted 是「没有正常收尾」，deadEvi 让前端当场落定、不再等失联闸
        out.update(lost=True, deadEvi=True)
    elif row.get("brief") and not ent.get("brief"):
        out["brief"] = row["brief"]     # lost 的那段回复是它停在半路之前那一轮的，不是结论，不补
    return out


def _settle_status(ent, aid, co, fg_final, live, catalog=None, last_send=0):
    """一条条目的状态判定链（优先级契约，ZCode runningStatus/endedStatus 对位）。只认确定性依据，
    不按时间猜——用户实锤「明明没有结束的子代理，判成了结束，结束的或者意外中断的子代理，判成
    正在运行」：以前按转写停更、静默多久猜，长思考、长工具、停在半路等自己后台工作的代理转写
    都可以小时级不动，一猜就错。取第一条命中的：

    1. 基座的子代理目录——任务登记表在它内存里，在跑还是结束它说了算。启程确认（ACK 形态的
       回执）不算终态；目录说在跑时其余按在跑，带结论的回执到了按回执。目录给的终态只接还
       没有终态的条目，且要晚于最后一轮续派（早于它的属于上一轮）。通知已经落下的终态在进
       这里之前就写好了，目录的旧快照翻不回去。进程不在、运行时被卸的那一拍目录不作数：
       能拿到的只是卸之前问到的缓存，说的是过去
    2. 前台回执落下的终态（带代理号的结论 / 出错）
    3. 进程不在——退出、被收、基座卸了这一条会话的运行时：在飞的子代理同进程必死。子会话
       尾探有明确终局（做完 / 断掉）按它；否则 interrupted + lost + deadEvi——基座重新续上
       会话后目录会把它对成 lost，两边一致
    4. 进程活着：前代派发是死证（它随派它的那个进程死了，这个进程里没人把它起回来）；前台
       子代理而回合已空闲、回执没到也是死证（前台调用阻塞主回合到它结束，基座必写回执，
       缺失就是中断）；子会话自己落了终局行的按它。其余一律按在跑画——转写停更多久都不算
       依据，等目录和事件说话

    换过基座的会话且目录这条路在（live 带 zcode）时，后台条目在第 3、4 两条上不按子会话尾探落定：它的
    终局只认基座的三样——目录、通知、回执。子代理停在半路等自己的后台工作时，转写停在它上一轮
    的回复上，和做完了长得一模一样；目录缺席的那一拍（主回合忙、问目录排队超时）按它落定，
    就是「明明没有结束的子代理，判成了结束」。代价是做完的、出错的、被停的后台子代理在通知落库、
    目录问到之前多挂一会儿在跑。基座没有目录方法时 zcode 为假，照旧凭转写。行协议那条路没有
    目录，仍只凭转写。

    live 是活性：proc_alive / runtime_gone（运行时被卸）/ busy / proc_started_ms（进程代锚点）/
    zcode（会话接的是基座、且目录这条路在）。catalog 是基座的子代理目录（没有给 None）；last_send
    是这个代理最后一轮续派的时刻。"""
    if ent["status"] != "running":
        return
    alive = bool(live.get("proc_alive")) and not live.get("runtime_gone")
    by_tail = not (live.get("zcode") and ent.get("bg"))
    if catalog and aid and alive:
        if aid in catalog["running"]:
            # 停在半路等自己的后台工作、等提问、被挡，基座都算它在跑
            if fg_final is None:
                if co:
                    ent["lastActive"] = max(ent["lastActive"], co.get("lastActive") or 0)
                return
        else:
            done = _catalog_end(ent, aid, catalog, last_send)
            if done is not None:
                ent.update(done)
                return
    if fg_final is not None:
        ent["status"], ent["doneAt"], ent["brief"] = fg_final
        if ent["status"] == "interrupted":
            ent["deadEvi"] = True   # 前台 result 自证取消=真证据
        ent["lastActive"] = max(ent["lastActive"], ent["doneAt"])
        return
    if not alive:
        # 在飞的子代理同进程必死：子会话自己写过终局的按它，否则 interrupted + lost + deadEvi——
        # 基座重新续上会话后目录会把它对成 lost，两边一致
        if by_tail and _settle_by_tail(ent, co):
            return
        _mark_dead(ent, int(ent.get("lastActive") or 0))
        return
    proc_start = int(live.get("proc_started_ms") or 0)
    if proc_start and not _is_cur_gen(ent, proc_start):
        _mark_dead(ent, int(ent.get("lastActive") or 0))
        return
    if not ent.get("bg") and not live.get("busy"):
        _mark_dead(ent, int(ent.get("lastActive") or 0))
        return
    # 进程活着、目录没给结论：子会话自己落的终局行算数（目录说在跑的早就在上面压住了）
    if by_tail and _settle_by_tail(ent, co):
        return
    # 其余没有依据：在跑。尾探的时刻只推进 lastActive——前端算运行时长只看 t0，它是给失联闸
    # 看的，这里推进只为口径一致
    if co:
        ent["lastActive"] = max(ent["lastActive"], co.get("lastActive") or 0)


def _settle_by_tail(ent, co):
    """子会话转写自己写的终局落进条目（做完 / 断掉）。parked 之后的不算：那是它停在半路之前
    那一轮的回复，不是这一趟的结论。返回有没有落定。"""
    if not (co and co.get("terminal")) or ent.get("_parked"):
        return False
    ent["status"] = co.get("status") or "done"
    ent["doneAt"] = co.get("endedAt") or 0
    if co.get("summary"):
        ent["brief"] = co["summary"]
    ent["lastActive"] = max(ent["lastActive"], co.get("lastActive") or 0)
    return True


def _settle_ents(ents, tid_map, last_round_i, by, child_states, liveness, catalog):
    """逐条目落定：前台回执的终态、子代理的用量，然后走判定链。by 是 _build_ents 按调用号索引的事实；
    tid_map 是调用号→代理号；catalog 是基座的子代理目录（没有给 None）。"""
    result_by_tid, send_by_tid = by["result"], by["send"]
    dispatch_by_tid = by["dispatch"]
    # 进程代锚点——前代派发是死证；旧会话 / 旧链路没有值，按不判代次办
    live = {"proc_alive": bool(liveness.get("proc_alive")),
            "runtime_gone": bool(liveness.get("runtime_gone")),
            "busy": bool(liveness.get("busy")),
            "proc_started_ms": int(liveness.get("proc_started_ms") or 0),
            "zcode": bool(liveness.get("zcode"))}
    for key, ent in list(ents.items()):
        li = last_round_i.get(key, -1)
        fg_final = None
        # 最后一轮续派的时刻：目录给的终态不晚于它的属于上一轮。跨会话的纯续派条目上没有调用号
        # （事实里没有首派），按 tid_map 反查它那一轮——只取时刻
        own = ent["tids"] or [t for t, a in tid_map.items() if a == ent.get("agentId")]
        last_send = max([int(send_by_tid[t].get("ts") or 0) for t in own if t in send_by_tid] or [0])
        for tid in ent["tids"]:
            r = result_by_tid.get(tid)
            if r is None:
                continue
            if r.get("i", 0) < li:
                continue   # 旧轮回执：新轮已开，不定新轮终态
            # bg ACK（启程确认）不是终态。判据二选一：dispatch 未带
            # run_in_background 但回执文本自证后台
            # ——"Async agent launched successfully" 形态（用户实锤「活着 12 个」
            # 的源头之一）；注意前台 JSON 回执
            # 自带 agentId 是正常终态，不得按提取成功判 ACK——测试实锤误伤）
            d = dispatch_by_tid.get(tid)
            txt = r.get("text") or ""
            if not r.get("is_error") and (
                    (d and d.get("bg") and _RE_ACK_LOOSE.search(txt))
                    or "launched successfully" in txt.lower()):
                continue
            if r.get("is_error"):
                fg_final = ("interrupted" if _RE_CANCEL.search(txt) else "err",
                            r.get("ts") or 0, txt[:200])
            else:
                fg_final = ("done", r.get("ts") or 0, txt[:200])
        aid = ent.get("agentId")
        co = child_states.get(aid) if aid else None
        # usage 统一在此消费——notify/前台 result 落终态的常规路径也要取
        # child 用量（只取尾探异常形态的话条目 tokens 恒 0，被 2s Sync 清零
        # live 值、F5 后永失）。co.terminal
        # 时才有账（在飞的那条还没有账，ZCode 同语义）；条目已有值不覆写
        if co and co.get("terminal"):
            if co.get("tokens") and not ent.get("tokens"):
                ent["tokens"] = co["tokens"]
            if co.get("toolN") and not ent.get("toolN"):
                ent["toolN"] = co["toolN"]
        _settle_status(ent, aid, co, fg_final, live, catalog, last_send)
        ent.pop("_parked", None)   # 只是判定链用的记号，不进契约


def _build_ents(facts, external_links):
    """事实表 → 条目表。返回 (ents, tidMap, 每条目最后一轮的事实序, 按调用号索引的事实)。
    条目的键是代理号；回执还没到、又没人告诉它是谁的派发，先挂在 pending:<调用号> 上。"""
    # 索引：tid → 事实
    dispatch_by_tid = {}
    result_by_tid = {}
    send_by_tid = {}
    sendres_by_tid = {}
    notifies = []
    for f in facts:
        k = f["kind"]
        if k == "dispatch":
            dispatch_by_tid.setdefault(f["tid"], f)
        elif k == "result":
            result_by_tid.setdefault(f["tid"], f)
        elif k == "send":
            send_by_tid.setdefault(f["tid"], f)
        elif k == "send_result":
            sendres_by_tid.setdefault(f["tid"], f)
        elif k == "notify":
            notifies.append(f)

    # agentId 解析（三源：ACK/JSON 回执（形态锚）→ external_links(meta)）
    def _is_bg_dispatch(tid, d):
        """派发是不是后台的：字段 run_in_background 或派发回执是 ACK 形态
        （CLI 派发 Agent 常不带 run_in_background 字段，只回 ACK 文本）。"""
        if d and d.get("bg"):
            return True
        r = result_by_tid.get(tid)
        return bool(r and not r.get("is_error")
                    and _RE_ACK_HEAD.match(str(r.get("text") or "")[:400]))

    def aid_of_dispatch(tid):
        r = result_by_tid.get(tid)
        d = dispatch_by_tid.get(tid)
        if r:
            a = _agent_id_from_receipt(r.get("text") or "",
                                       bg=bool(d and d.get("bg")))
            if a:
                return a
        return external_links.get(tid) or ""

    # 候选构建：dispatch（首轮）+ send_result.resumed（跨会话纯续派）
    ents = {}   # agentId 或 "pending:tid" → 条目
    tid_map = {}

    def _new_ent(aid, etype, desc, t0, bg):
        return {"agentId": aid, "found": bool(aid), "type": etype,
                "desc": str(desc or "")[:200], "status": "running",
                "t0": t0, "doneAt": 0, "rounds": 1,
                "lastActive": t0, "tids": [],
                "tokens": 0, "toolN": 0, "brief": "",
                **({"bg": True} if bg else {})}

    d_order = []
    for tid, d in dispatch_by_tid.items():
        aid = aid_of_dispatch(tid)
        key = aid if aid else "pending:" + tid
        if key in ents:
            ent = ents[key]
            ent["rounds"] += 0   # 同键重放不叠轮（dispatch_by_tid 已去重）
        else:
            ent = _new_ent(aid, d.get("type") or "Task",
                           d.get("desc") or d.get("prompt1"), d.get("ts"),
                           _is_bg_dispatch(tid, d))
            ents[key] = ent
            d_order.append(key)
        if tid not in ent["tids"]:
            ent["tids"].append(tid)
        ent["lastActive"] = max(ent["lastActive"], d.get("ts") or 0)
        if tid and aid:
            tid_map[tid] = aid

    # 跨会话纯续派（无首轮 dispatch）——该轮已在此计数，send 归链不再叠
    cross_tids = set()
    for tid, sr in sendres_by_tid.items():
        aid = sr.get("resumed") or ""
        if not _looks_id(aid) or aid in ents:
            if aid and aid in ents:
                tid_map[tid] = aid
            continue
        sm = send_by_tid.get(tid) or {}
        ents[aid] = _new_ent(aid, "SendMessage",
                             sm.get("msg1") or "", sr.get("ts"), True)
        tid_map[tid] = aid
        cross_tids.add(tid)

    # SendMessage 归链（每条 send 事实=新轮）
    for tid, sm in send_by_tid.items():
        if tid in cross_tids:
            continue   # 轮已由 send_result 侧计数（跨会话新条目）
        to = sm.get("to") or ""
        aid = ""
        if _looks_id(to) and to in ents:
            aid = to
        if not aid:
            sr = sendres_by_tid.get(tid)
            if sr and _looks_id(sr.get("resumed") or ""):
                aid = sr["resumed"]
        if not aid:
            continue   # 归链失败：等回执 flush（<2s 窗口，readmodel 下轮收敛）
        ent = ents.get(aid)
        if ent is None:
            continue   # 目标不在场（跨会话且无回执）——不铸条目
        ent["rounds"] += 1
        ent["status"] = "running"
        ent["doneAt"] = 0
        ent["lastActive"] = max(ent["lastActive"], sm.get("ts") or 0)
        if tid not in ent["tids"]:
            ent["tids"].append(tid)
        tid_map[tid] = aid
        # 续派**不改名**（用户定调「sendmessage 这种名就不应该存在，就应该是
        # 原封不动的子代理代理名」）——desc 保持原派发任务名，消息
        # 首行只在原档无名时兜底（覆写成 msg1 的话超长串顶爆胶囊+目录/卡片
        # 全变消息名）
        if sm.get("msg1") and not ent["desc"]:
            ent["desc"] = sm["msg1"][:200]

    # 每条目「最后一轮」的事实序：终态证据（notify/result）只认新轮之后的
    # ——旧轮的 result/notification 不得覆写续派新翻的 running（send 归链
    # 在先翻正，此处防被旧证据盖回）。对位 ZCode「终态不可逆，除非出现
    # 更晚的 send 开新轮」的时序面。
    last_round_i = {}
    for key, ent in ents.items():
        li = -1
        for tid in ent["tids"]:
            d = dispatch_by_tid.get(tid)
            if d is not None:
                li = max(li, d.get("i", 0))
            sm = send_by_tid.get(tid)
            if sm is not None:
                li = max(li, sm.get("i", 0))
        last_round_i[key] = li

    return (ents, tid_map, last_round_i,
            {"result": result_by_tid, "send": send_by_tid, "sendres": sendres_by_tid,
             "dispatch": dispatch_by_tid, "notify": notifies})


def project(facts, child_states=None, liveness=None, external_links=None, catalog=None):
    """事实表 → {agents:{key→条目}, tidMap, rev}。

    条目字段与旧注册表完全同形（前端零改动契约）：agentId/found/type/
    desc/status/t0/doneAt/rounds/lastActive/tids/bg/tokens/toolN/brief
    （没有正常收尾的 interrupted 另附 lost:true，对位 ZCode lost 终态）。

    参数：
      facts            collect_main_facts 产物（主 jsonl 全量事实，有序）
      child_states     {agentId→child_outcome_from_tail 产物}
      liveness         {proc_alive, runtime_gone, busy, proc_started_ms, zcode}
      external_links   {tid→agentId}（meta.json toolUseId 父子链接、库里块上的结构化身份，
                       基座目录给的在跑派发的身份；readmodel 供）
      catalog          基座的子代理目录（zcode_subagent_catalog.fetch 的产物）；只给基座会话、给的是最近
                       90 秒内问到的那一份，不给就是只凭库判
    """
    ents, tid_map, last_round_i, by = _build_ents(facts, external_links or {})
    # notification 终态（bg 权威；tid 或 task_id 双反查）
    _apply_notifies(by["notify"], ents, tid_map, last_round_i)
    # 前台回执的终态、用量，然后走判定链（在跑还是结束先看基座的目录）
    _settle_ents(ents, tid_map, last_round_i, by, child_states or {}, liveness or {}, catalog)
    return {"agents": ents, "tidMap": tid_map, "rev": len(facts)}
