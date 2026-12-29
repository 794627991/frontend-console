# -*- coding: utf-8 -*-
"""冷查询投影单测（test_registry.py 的场景知识换芯迁移 + 磁盘形态集成）。

直跑：python tests/test_projection.py
覆盖（历史实锤场景全保留，API 从钩子调用改为事实表+project）：
bg ACK 不落终态/notify 权威终态/前台 result 终态/cancel 正则→interrupted/
lost 映射（证据不足不装 done）/SendMessage 轮次归链+desc 更新/跨会话纯
续派/wrapper 幻影缺席（无 dispatch 的 task_id 永不成条目）/pending 窗口/
尾探 mid_flight vs 终局/集合进 collect_main_facts 的磁盘形态集成/本代判据与
前代派发的确定性死证（分诊函数 _end_unproven 可直接调，带变异对照）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness.subagent_projection import (  # noqa: E402
    collect_main_facts, child_outcome_from_tail, project, _ts_ms)

_PASS = 0


def ok(name, cond, detail=""):
    global _PASS
    assert cond, "FAIL: %s %s" % (name, detail)
    _PASS += 1
    print("  PASS %s" % name)


# ---- 造行工具（2026-10-19 实测磁盘形态）----

def asst(tid, name, inp, ts="2026-10-19T08:00:00Z"):
    return json.dumps({"type": "assistant", "timestamp": ts,
                       "message": {"content": [
                           {"type": "tool_use", "id": tid, "name": name,
                            "input": inp}]}}, ensure_ascii=False)


def res(tid, text, err=False, ts="2026-10-19T08:01:00Z"):
    return json.dumps({"type": "user", "timestamp": ts,
                       "message": {"content": [
                           {"type": "tool_result", "tool_use_id": tid,
                            "content": text, "is_error": err}]}},
                      ensure_ascii=False)


def notify_xml(tid, task_id, status, summary="", ts="2026-10-19T08:05:00Z"):
    xml = ("<task-notification><task-id>%s</task-id><tool-use-id>%s</tool-use-id>"
           "<status>%s</status><summary>%s</summary></task-notification>"
           % (task_id, tid, status, summary))
    return json.dumps({"type": "user", "timestamp": ts,
                       "origin": {"kind": "task-notification"},
                       "message": {"content": xml}}, ensure_ascii=False)


LV = {"proc_alive": True, "busy": True, "now_ms": 1792374000000,
      "child_fresh": {}}


def test_bg_ack_not_final():
    """A1 根因：后台 ACK（启程确认）不落终态；notify 才是权威终态。"""
    lines = [
        asst("t1", "Task", {"subagent_type": "Explore",
                             "description": "后台探查", "run_in_background": True}),
        res("t1", "Task agentId: exp_bg_0001 (internal ID) started in background"),
    ]
    facts = collect_main_facts(lines)
    p = project(facts, liveness=LV)
    a = p["agents"]["exp_bg_0001"]
    ok("bg回执不落终态", a["status"] == "running" and a["doneAt"] == 0, a)
    ok("bg标记", a.get("bg") is True and a["desc"] == "后台探查", a)
    ok("tidMap", p["tidMap"].get("t1") == "exp_bg_0001", p["tidMap"])
    # notify 到达落终态+brief
    facts2 = collect_main_facts(lines + [
        notify_xml("t1", "exp_bg_0001", "completed", "bg真完成")])
    a2 = project(facts2, liveness=LV)["agents"]["exp_bg_0001"]
    ok("notify权威终态", a2["status"] == "done" and a2["brief"] == "bg真完成", a2)
    # 全审G3补齐：notify(ENDED1)路径同样消费 child usage（常规完成路径）
    a2u = project(facts2, liveness=LV, child_states={"exp_bg_0001": {
        "terminal": True, "status": "done", "summary": "bg真完成",
        "endedAt": 90000, "lastActive": 90000,
        "tokens": 999, "toolN": 3}})["agents"]["exp_bg_0001"]
    ok("G3补齐-notify路径usage", a2u["tokens"] == 999 and a2u["toolN"] == 3, a2u)


def test_fg_result_final():
    """前台 Task：result=真终态（done/err）；cancel 正则→interrupted。"""
    lines = [
        asst("t2", "Task", {"subagent_type": "reviewer", "description": "前台审"}),
        res("t2", '{"agentId":"rev_fg_0001"} 结论 PASS'),
    ]
    a = project(collect_main_facts(lines), liveness=LV)["agents"]["rev_fg_0001"]
    ok("前台回执终态", a["status"] == "done" and a["brief"].find("PASS") >= 0, a)
    lines_e = [
        asst("t3", "Task", {"subagent_type": "reviewer", "description": "前台败"}),
        res("t3", '{"agentId":"rev_fg_0002"} aborted by user', err=True),
    ]
    a2 = project(collect_main_facts(lines_e), liveness=LV)["agents"]["rev_fg_0002"]
    ok("cancel正则interrupted", a2["status"] == "interrupted", a2)
    lines_e2 = [
        asst("t4", "Task", {"subagent_type": "reviewer", "description": "前台败2"}),
        res("t4", '{"agentId":"rev_fg_0003"} TypeError: bad', err=True),
    ]
    a3 = project(collect_main_facts(lines_e2), liveness=LV)["agents"]["rev_fg_0003"]
    ok("非cancel错误err", a3["status"] == "err", a3)


def test_send_rounds_and_name():
    """SendMessage 归链：轮数/翻 running/任务名保持原派发名。

    a93S（用户定调「sendmessage 这种名就不应该存在，就应该是原封不动的
    子代理代理名」）：续派**不改名**——desc 保持首轮派发任务名，消息首行
    只在原档无名时兜底（曾覆写成超长消息首行，顶爆胶囊/目录/卡片）。
    """
    lines = [
        asst("t5", "Task", {"subagent_type": "reviewer", "description": "首轮审"}),
        res("t5", '{"agentId":"rev_sm_0001"} PASS'),
        asst("t6", "SendMessage", {"to": "rev_sm_0001",
                                   "message": "继续审第二轮\n细节"}),
        res("t6", '{"success":true,"resumedAgentId":"rev_sm_0001"}'),
    ]
    p = project(collect_main_facts(lines), liveness=LV)
    a = p["agents"]["rev_sm_0001"]
    ok("续派归链建轮", a["rounds"] == 2 and a["status"] == "running", a)
    ok("任务名保持原派发名", a["desc"] == "首轮审", a)
    ok("sm回执非终态", a["doneAt"] == 0, a)


def test_notify_status_map():
    """notification status 词表：failed→err / stopped→stopped / 未知→done。

    v4.0.4：stopped 原归 interrupted——但 interrupted 在本模块是 **mtime
    启发式的猜测**（转写停更），stopped 是确定性事实（用户主动停）。混一
    会让前端「interrupted 不落定」把已停代理又显示回运行中。
    """
    base = [
        asst("t8", "Task", {"subagent_type": "Explore", "description": "词表",
                            "run_in_background": True}),
        res("t8", "agentId: exp_map_0001 started"),
    ]
    f = collect_main_facts(base)
    for st, want in (("failed", "err"), ("stopped", "stopped"),
                     ("cancelled", "stopped"), ("interrupted", "interrupted"),
                     ("weird_value", "done")):
        a = project(collect_main_facts(base + [notify_xml(
            "t8", "exp_map_0001", st)]), liveness=LV)["agents"]["exp_map_0001"]
        ok("notify词表-%s" % st, a["status"] == want, (st, a))


def test_lost_and_interrupted():
    """证据不足不装 done：进程死→interrupted+lost；前台无 result 且回合越界
    →interrupted+lost（健康 CLI 必写 result，缺失=中断）。"""
    lines = [
        asst("t9", "Task", {"subagent_type": "Explore", "description": "孤儿bg",
                            "run_in_background": True}),
        res("t9", "agentId: exp_lost_001 started"),
    ]
    a = project(collect_main_facts(lines),
                liveness=dict(LV, proc_alive=False))["agents"]["exp_lost_001"]
    ok("进程死interrupted+lost", a["status"] == "interrupted"
       and a.get("lost") is True, a)
    lines2 = [
        asst("t10", "Task", {"subagent_type": "Explore", "description": "前台丢"}),
    ]
    a2 = project(collect_main_facts(lines2),
                 liveness=dict(LV, busy=False))["agents"].get("pending:t10")
    ok("前台缺result越界interrupted", a2 and a2["status"] == "interrupted"
       and a2.get("lost") is True, a2)
    # 同场景进程活+busy → 保持 running（**派发在途**：无任何回执——用户
    # 实锤「活着 12 个」修复后仅剩此形态允许 busy 中 running）
    a3 = project(collect_main_facts(lines2), liveness=LV)["agents"]["pending:t10"]
    ok("busy中派发在途保持running", a3["status"] == "running", a3)


def test_stale_midflight_not_running():
    """用户实锤「活着 12 个」回归网（2026-10-19）：转写尾 [tool_use,
    tool_result]（完成但无终局行——常见落盘形态）+ 转写停更 = 残影，
    进程活/busy 都不得判 running。"""
    # 形态①：ACK 回执（dispatch 未带 bg 但文本自证后台）+ 尾探 mid_flight
    # 停更 → interrupted+lost
    lines = [
        asst("tV", "Task", {"subagent_type": "Explore", "description": "残影"}),
        res("tV", "Async agent launched successfully. (This tool result is "
                  "interim — the agent is still running)"),
    ]
    stale_co = {"terminal": False, "status": "", "summary": "",
                "endedAt": 0, "lastActive": 1}   # lastActive 距今极远=停更
    a = project(collect_main_facts(lines), liveness=LV,
                child_states={"resid_0001": stale_co},
                external_links={"tV": "resid_0001"})["agents"].get("resid_0001")
    ok("残影-ACK回执+尾停更=interrupted",
       a and a["status"] == "interrupted" and a.get("lost") is True, a)
    # 形态②：bg=True + 转写停更（周五 reviewer 形态）→ interrupted
    lines2 = [
        asst("tW", "Task", {"subagent_type": "reviewer", "description": "旧bg",
                            "run_in_background": True}),
        res("tW", "Task agentId: resid_0002 started in background"),
    ]
    a2 = project(collect_main_facts(lines2), liveness=LV,
                 child_states={"resid_0002": stale_co},
                 external_links={"tW": "resid_0002"})["agents"].get("resid_0002")
    ok("残影-bg+转写停更=interrupted",
       a2 and a2["status"] == "interrupted", a2)
    # 形态③：send 续派轮回执已到（send_result）+ 尾停更 → interrupted
    lines3 = [
        asst("tX", "Task", {"subagent_type": "reviewer", "description": "首轮"}),
        res("tX", '{"agentId":"resid_0003"} PASS'),
        asst("tY", "SendMessage", {"to": "resid_0003", "message": "第二轮"}),
        res("tY", '{"resumedAgentId":"resid_0003"}'),
    ]
    a3 = project(collect_main_facts(lines3), liveness=LV,
                 child_states={"resid_0003": stale_co},
                 external_links={"tX": "resid_0003"})["agents"].get("resid_0003")
    ok("残影-续派轮回执+尾停更=interrupted",
       a3 and a3["status"] == "interrupted" and a3["rounds"] == 2, a3)
    # 反向护栏：尾探新鲜（lastActive=now）的 mid_flight 仍 running（真在跑）
    fresh_co = dict(stale_co, lastActive=1792396800000)
    LVf = dict(LV, now_ms=1792396800000 + 30000)
    a4 = project(collect_main_facts(lines), liveness=LVf,
                 child_states={"resid_0004": fresh_co},
                 external_links={"tV": "resid_0004"})["agents"].get("resid_0004")
    ok("护栏-尾探新鲜mid_flight仍running",
       a4 and a4["status"] == "running", a4)


def test_child_tail_outcome():
    """尾探：mid_flight（最后 assistant 带 tool_use）vs 终局 text。"""
    mid = [
        json.dumps({"type": "assistant", "timestamp": "2026-10-19T08:00:01Z",
                    "message": {"content": [
                        {"type": "text", "text": "我先看看"},
                        {"type": "tool_use", "id": "x1", "name": "Read",
                         "input": {}}]}}),
    ]
    co = child_outcome_from_tail(mid)
    ok("尾探mid_flight", not co["terminal"], co)
    done_tail = [
        json.dumps({"type": "user", "timestamp": "2026-10-19T08:00:02Z",
                    "message": {"content": [
                        {"type": "tool_result", "tool_use_id": "x1",
                         "content": "ok"}]}}),
        json.dumps({"type": "assistant", "timestamp": "2026-10-19T08:00:03Z",
                    "message": {"content": [
                        {"type": "text", "text": "探查完成结论"}]}}),
    ]
    co2 = child_outcome_from_tail(done_tail)
    ok("尾探终局", co2["terminal"] and co2["status"] == "done"
       and co2["summary"] == "探查完成结论", co2)
    # 顶层 result 行优先
    resl = done_tail + [json.dumps(
        {"type": "result", "timestamp": "2026-10-19T08:00:04Z",
         "is_error": True, "result": "max turns exceeded"})]
    co3 = child_outcome_from_tail(resl)
    ok("顶层result优先", co3["terminal"] and co3["status"] == "err", co3)
    # 全审S1：主流尾部形态 [tool_asst, user, text_asst]（无顶层 result 行）
    # ——最后一条 assistant 是纯文本=终局 done，不得被更早的 tool assistant
    # 误翻 mid_flight
    main_stream = [
        json.dumps({"type": "assistant", "timestamp": "2026-10-19T08:00:01Z",
                    "message": {"content": [
                        {"type": "tool_use", "id": "y1", "name": "Grep",
                         "input": {}}]}}),
        json.dumps({"type": "user", "timestamp": "2026-10-19T08:00:02Z",
                    "message": {"content": [
                        {"type": "tool_result", "tool_use_id": "y1",
                         "content": "hit"}]}}),
        json.dumps({"type": "assistant", "timestamp": "2026-10-19T08:00:03Z",
                    "message": {"content": [
                        {"type": "text", "text": "探查结论在此"}]}}),
    ]
    co4 = child_outcome_from_tail(main_stream)
    ok("S1-终局text不被早tool翻mid_flight",
       co4["terminal"] and co4["status"] == "done"
       and co4["summary"] == "探查结论在此", co4)
    # 全审G3：顶层 result 行 usage 提取
    resu = main_stream + [json.dumps(
        {"type": "result", "timestamp": "2026-10-19T08:00:05Z",
         "usage": {"total_tokens": 4321, "tool_uses": 17}})]
    co5 = child_outcome_from_tail(resu)
    ok("G3-result行usage", co5["tokens"] == 4321 and co5["toolN"] == 17, co5)


def test_s2_receipt_anchors():
    """全审S2：前台回执正文引用「resumedAgentId: xxx」不得误判成
    SendMessage 回执（前台终态被吞+幻影 running+bg 永跑）；ACK 行首锚
    （散文裸 agentId: 不采）。"""
    lines = [
        asst("tS", "Task", {"subagent_type": "general-purpose",
                            "description": "协议文档"}),
        res("tS", "协议字段说明: resumedAgentId: fake_id_99 与 agentId: "
                  "bare_99xx 语义不同。实测结论：完成。"),
    ]
    p = project(collect_main_facts(lines), liveness=LV)
    a = p["agents"]["pending:tS"]
    ok("S2-前台终态不被吞", a["status"] == "done", a)
    ok("S2-无幻影条目", "fake_id_99" not in p["agents"]
       and "bare_99xx" not in p["agents"], list(p["agents"]))
    # 真·后台 ACK（行首）照常提取
    lines2 = [
        asst("tS2", "Task", {"subagent_type": "Explore",
                             "description": "锚验证",
                             "run_in_background": True}),
        res("tS2", "\nagentId: anchor_ok_001 (internal ID)"),
    ]
    a2 = project(collect_main_facts(lines2), liveness=LV)["agents"]
    ok("S2-行首ACK照常提取", a2.get("anchor_ok_001", {}).get("bg") is True, a2)


def test_g4_notify_before_ack():
    """全审G4：ACK 未落盘窗口（dispatch 已 flush 回执没有）——notify 自带
    task_id 直接迁键落终态（对位旧 registry 迁键语义）。"""
    lines = [
        asst("tG", "Task", {"subagent_type": "Explore",
                            "description": "窗口", "run_in_background": True}),
        notify_xml("tG", "exp_g4_0001", "completed", "窗口期完成"),
    ]
    p = project(collect_main_facts(lines), liveness=LV)
    a = p["agents"].get("exp_g4_0001")
    ok("G4-notify先于ACK迁键落终态",
       a and a["status"] == "done" and a["found"] is True
       and p["tidMap"].get("tG") == "exp_g4_0001", (a, p["tidMap"]))
    ok("G4-pending键已迁走", "pending:tG" not in p["agents"], list(p["agents"]))


def test_fresh_and_bg_liveness():
    """RUNNING 1/2：转写新鲜+进程活=在跑铁证；bg+进程活=宁跑勿完。"""
    lines = [
        asst("t11", "Task", {"subagent_type": "Explore", "description": "新鲜",
                             "run_in_background": True}),
        res("t11", "agentId: exp_fr_0001 started"),
    ]
    f = collect_main_facts(lines)
    a = project(f, liveness=dict(LV, child_fresh={"exp_fr_0001": True},
                                 proc_alive=False))["agents"]["exp_fr_0001"]
    ok("进程死时转写新鲜也不豁免：判 interrupted+死证",
       a["status"] == "interrupted" and a.get("deadEvi") is True, a)
    a_fr = project(f, liveness=dict(LV, child_fresh={"exp_fr_0001": True},
                                    proc_alive=True))["agents"]["exp_fr_0001"]
    ok("进程活且转写新鲜=在跑铁证", a_fr["status"] == "running", a_fr)
    a2 = project(f, liveness=LV)["agents"]["exp_fr_0001"]
    ok("bg进程活宁跑勿完", a2["status"] == "running", a2)
    # 影子对账实锤：进程死后 mid_flight 尾态不可信（历史死代理永停
    # mid_flight——不新鲜+进程死 → interrupted，不得永久 running）
    a3 = project(f, liveness=dict(LV, proc_alive=False),
                 child_states={"exp_fr_0001": {"terminal": False,
                                                "status": "", "summary": "",
                                                "endedAt": 0, "lastActive": 1}}
                 )["agents"]["exp_fr_0001"]
    ok("进程死mid_flight不永跑", a3["status"] == "interrupted", a3)


def test_wrapper_phantom_absent():
    """wrapper 幻影缺席：无 dispatch 事实的 task_id 永不成条目
    （增量法的 F5 病根在无状态投影里构造性消失）。"""
    lines = [notify_xml("unknown_tid_99", "wrap_id_9999", "completed", "x")]
    p = project(collect_main_facts(lines), liveness=LV)
    ok("notify无链不铸条目", "wrap_id_9999" not in p["agents"], list(p["agents"]))
    # 后台 Bash 的 notification（task_id 短 id 非 agentId 形态）同样零条目
    lines2 = [notify_xml("bash_tid_1", "b2gbrm3y6", "completed", "monitor")]
    p2 = project(collect_main_facts(lines2), liveness=LV)
    ok("bash通知零条目", not p2["agents"], p2["agents"])


def test_pending_window_and_links():
    """pending 窗口（dispatch 已 flush、ACK 未 flush）+ meta.json 外链。"""
    lines = [asst("t12", "Task", {"subagent_type": "Explore",
                                  "description": "窗口期"})]
    p = project(collect_main_facts(lines), liveness=LV)
    a = p["agents"]["pending:t12"]
    ok("pending窗口条目", a["status"] == "running" and a["found"] is False, a)
    # external_links（meta.json toolUseId）供 agentId
    p2 = project(collect_main_facts(lines), liveness=LV,
                 external_links={"t12": "exp_meta_001"})
    ok("meta外链迁键", p2["agents"]["exp_meta_001"]["found"] is True, p2)


def test_cross_session_resume():
    """跨会话纯续派：send_result 的 resumedAgentId 独立建条目。"""
    lines = [
        asst("t13", "SendMessage", {"to": "outer_agent_99",
                                    "message": "跨会话继续"}),
        res("t13", '{"resumedAgentId":"outer_agent_99","success":true}'),
    ]
    p = project(collect_main_facts(lines), liveness=LV)
    a = p["agents"].get("outer_agent_99")
    ok("跨会话续派条目", a and a["rounds"] == 1
       and a["status"] == "running" and a["desc"] == "跨会话继续", a)


def test_ts_and_skip_rules():
    """_ts_ms 契约 + 行跳过规则（子代理链内部行/isMeta 不产事实）。"""
    ok("ts解析", _ts_ms("2026-10-19T08:30:00Z") > 1700000000000)
    ok("ts数字透传", _ts_ms(1729000000000) == 1729000000000)
    lines = [
        json.dumps({"type": "assistant", "timestamp": "2026-10-19T08:00:00Z",
                    "parent_tool_use_id": "pp1",
                    "message": {"content": [
                        {"type": "tool_use", "id": "inner1", "name": "Task",
                         "input": {"description": "子代理内部派发"}}]}}),
        json.dumps({"type": "assistant", "isMeta": True,
                    "timestamp": "2026-10-19T08:00:00Z",
                    "message": {"content": [
                        {"type": "tool_use", "id": "meta1", "name": "Task",
                         "input": {"description": "meta行"}}]}}),
        asst("t14", "Bash", {"command": "ls"}, ts="2026-10-19T08:00:05Z"),
    ]
    ok("内部行零事实", collect_main_facts(lines) == [])


def test_t0_watch_continuity():
    """A1 秒表连续：t0 恒为 dispatch 事实 ts（epoch ms），F5 前后同源同值。"""
    lines = [
        asst("t15", "Task", {"subagent_type": "Explore", "description": "秒表",
                             "run_in_background": True},
             ts="2026-10-19T09:15:23.456Z"),
        res("t15", "agentId: exp_t0_0001 started",
            ts="2026-10-19T09:15:24.1Z"),
    ]
    p1 = project(collect_main_facts(lines), liveness=LV)
    p2 = project(collect_main_facts(lines), liveness=dict(
        LV, now_ms=1792375000000))   # 模拟 F5 后重拉
    a1, a2 = p1["agents"]["exp_t0_0001"], p2["agents"]["exp_t0_0001"]
    ok("t0同源连续", a1["t0"] == a2["t0"] and a1["t0"] > 0, (a1["t0"], a2["t0"]))
    ok("两次投影一致", a1["status"] == a2["status"] == "running")


def synth_error_row(flag=True, ts="2026-10-19T08:06:00Z"):
    """API 出错时 CLI 写进转写的合成行（模型名 <synthetic>）。flag=False 是对照用：
    把标志拿掉，模拟旧行为看到的输入——一条普通纯文本行。"""
    o = {"type": "assistant", "timestamp": ts,
         "message": {"model": "<synthetic>", "content": [
             {"type": "text", "text": "API Error: 429 rate limited"}]}}
    if flag:
        o["isApiErrorMessage"] = True
    return json.dumps(o, ensure_ascii=False)


def test_api_error_synthetic_tail_is_err_not_done():
    """尾探：带 isApiErrorMessage 的合成行按出错定案——它虽是纯文本，却不是结论；
    拿掉标志就会落进「最后一条纯文本=成功」，失败的子代理被记成完成。
    判据认的是标志本身：把标志从输入里拿掉，同一组断言必须翻红。"""
    err_ts = "2026-10-19T08:06:00Z"

    def _err_asserts(lines):
        co = child_outcome_from_tail(lines)
        ok("尾探-合成行按出错定案", co["terminal"] and co["status"] == "err", co)
        ok("尾探-出错正文进summary", co["summary"] == "API Error: 429 rate limited", co)
        ok("尾探-定稿时刻取行时刻", co["endedAt"] == _ts_ms(err_ts), co)

    # 常见形态：工具轮之后跟一条出错合成行（转写到这里为止，没有 result 行）
    tail = [
        json.dumps({"type": "assistant", "timestamp": "2026-10-19T08:00:01Z",
                    "message": {"content": [
                        {"type": "tool_use", "id": "ae1", "name": "Grep",
                         "input": {}}]}}),
        json.dumps({"type": "user", "timestamp": "2026-10-19T08:00:02Z",
                    "message": {"content": [
                        {"type": "tool_result", "tool_use_id": "ae1",
                         "content": "hit"}]}}),
        synth_error_row(True, err_ts),
    ]
    _err_asserts(tail)
    # 出错合成行就是转写最后一行（前面什么都没有）：同样按出错定案
    _err_asserts([synth_error_row(True, err_ts)])
    # 对照：拿掉标志 = 旧行为的输入——「最后一条纯文本」按成功定案，
    # 上面的 err 断言必须翻红；不翻红说明判据认的不是这个标志
    try:
        _err_asserts(tail[:-1] + [synth_error_row(False, err_ts)])
    except AssertionError:
        pass
    else:
        raise AssertionError("对照未翻红：无标志的合成行也被记成出错，判据不是标志")


def notify_queue(tid, task_id, status, summary="", ts="2026-10-19T08:05:00Z"):
    xml = ("<task-notification>\n<task-id>%s</task-id>\n<tool-use-id>%s</tool-use-id>\n"
           "<status>%s</status>\n<summary>%s</summary>\n</task-notification>"
           % (task_id, tid, status, summary))
    return json.dumps({"type": "queue-operation", "operation": "enqueue",
                       "timestamp": ts, "sessionId": "s",
                       "content": xml}, ensure_ascii=False)


def notify_attachment(tid, task_id, status, summary="", ts="2026-10-19T08:05:00Z"):
    xml = ("<task-notification>\n<task-id>%s</task-id>\n<tool-use-id>%s</tool-use-id>\n"
           "<status>%s</status>\n<summary>%s</summary>\n</task-notification>"
           % (task_id, tid, status, summary))
    return json.dumps({"type": "attachment", "timestamp": ts,
                       "attachment": {"type": "queued_command", "prompt": xml}},
                      ensure_ascii=False)


def test_notify_queue_and_attachment_shapes():
    """task-notification 的两种新落盘形态也要认：queue-operation(enqueue) 与
    attachment(queued_command)——只认老的 user+origin.kind 会让完成通知整个
    消失、代理永远停在 running。"""
    base = [
        asst("tN", "Task", {"subagent_type": "Explore", "description": "新形态",
                            "run_in_background": True}),
        res("tN", "agentId: exp_new_0001 started"),
    ]
    f_old = collect_main_facts(base)
    ok("新形态-前提：没有通知时保持 running",
       project(f_old, liveness=LV)["agents"]["exp_new_0001"]["status"]
       == "running")
    a_q = project(collect_main_facts(base + [notify_queue(
        "tN", "exp_new_0001", "completed", "完成")]),
        liveness=LV)["agents"]["exp_new_0001"]
    ok("queue-operation形态定终态",
       a_q["status"] == "done" and a_q["brief"] == "完成", a_q)
    a_a = project(collect_main_facts(base + [notify_attachment(
        "tN", "exp_new_0001", "failed", "失败")]),
        liveness=LV)["agents"]["exp_new_0001"]
    ok("attachment形态定终态",
       a_a["status"] == "err" and a_a["brief"] == "失败", a_a)
    # 对照：没认的旧形态还能兜住（现状回归）
    a_o = project(collect_main_facts(base + [notify_xml(
        "tN", "exp_new_0001", "completed", "老形态")]),
        liveness=LV)["agents"]["exp_new_0001"]
    ok("老形态照旧定终态", a_o["status"] == "done", a_o)
    # 变异对照：把 queue/attachment 分支改回不认，同一输入必须停在 running
    # ——证明上面的 done 确实是新分支认出来的，不是别的链路凑巧
    import inspect
    from src.harness import subagent_projection as SP
    src_mut = inspect.getsource(SP.collect_main_facts)
    ns = {}
    exec(compile(src_mut.replace('o.get("operation") == "enqueue"', 'False')
                 .replace('att.get("type") == "queued_command"', 'False'),
                 "<mut>", "exec"), {**SP.__dict__}, ns)
    fm = ns["collect_main_facts"](base + [notify_queue(
        "tN", "exp_new_0001", "completed", "完成")])
    am = project(fm, liveness=LV)["agents"]["exp_new_0001"]
    ok("变异对照：去掉queue识别就停在running",
       am["status"] == "running", am)


def test_proc_started_gen_boundary():
    """本代判据 _gen 的 1 秒容差：jsonl 时间戳整秒落在进程启动同一秒中段时，
    仍算本代（真在跑的不被误判停止）；明显早于启动的前代派发算前代。"""
    lines = [
        asst("tP", "Task", {"subagent_type": "Explore", "description": "代次",
                            "run_in_background": True},
             ts="2026-10-19T08:00:00Z"),
        res("tP", "agentId: exp_gen_0001 started"),
    ]
    t0 = _ts_ms("2026-10-19T08:00:00Z")
    f = collect_main_facts(lines)
    # 启动时刻晚于 t0 400ms（同秒中段）：整秒时间戳不构成「前代」证据
    a_same = project(f, liveness=dict(LV, proc_alive=True, busy=True,
                                      now_ms=t0 + 1000,
                                      child_fresh={"exp_gen_0001": True},
                                      proc_started_ms=t0 + 400)
                     )["agents"]["exp_gen_0001"]
    ok("同秒容差内按本代", a_same["status"] == "running", a_same)
    # 启动时刻晚于 t0 5 秒：前代派发，转写新鲜也不豁免
    a_old = project(f, liveness=dict(LV, proc_alive=True, busy=True,
                                     now_ms=t0 + 10000,
                                     child_fresh={"exp_gen_0001": True},
                                     proc_started_ms=t0 + 5000)
                    )["agents"]["exp_gen_0001"]
    ok("明显早于启动按前代", a_old["status"] == "interrupted"
       and a_old.get("deadEvi") is True, a_old)


def test_cur_gen_uses_gen_with_lastactive():
    """ENDED 4 的本代豁免看 _gen（含续派轮 lastActive）：前代派发、本代续派、
    bg 进程活、转写静默超阈值 → 仍按本代豁免保持 running。回退旧式
    （只比 t0）会把本代续派的代理判死。"""
    lines = [
        asst("tQ", "Task", {"subagent_type": "Explore", "description": "续派",
                            "run_in_background": True},
             ts="2026-10-19T08:00:00Z"),
        res("tQ", "Task agentId: exp_cg_0001 (internal ID) started in background",
            ts="2026-10-19T08:01:00Z"),
        asst("tR", "SendMessage", {"to": "exp_cg_0001", "message": "第二轮"},
             ts="2026-10-19T09:30:00Z"),
        res("tR", '{"resumedAgentId":"exp_cg_0001","success":true}',
            ts="2026-10-19T09:30:05Z"),
    ]
    f = collect_main_facts(lines)
    proc_start = _ts_ms("2026-10-19T09:00:00Z")
    now = _ts_ms("2026-10-19T10:30:00Z")
    lv = dict(LV, proc_alive=True, busy=False, now_ms=now,
              proc_started_ms=proc_start)
    stale = {"terminal": False, "status": "", "summary": "", "endedAt": 0,
             "lastActive": 1}   # 尾探停更：RUNNING 2 的「转写活」不成立
    a = project(f, liveness=lv,
                child_states={"exp_cg_0001": stale})["agents"]["exp_cg_0001"]
    ok("续派到本代按本代豁免", a["status"] == "running", a)
    # 变异对照：_cur_gen 回退成只比 t0 → 同一输入被判 interrupted。直接调分诊函数、
    # 给它 project 走到 ENDED 4 时会给的输入（对实现字面做替换：实现改名会触发「变异未生效」
    # 而红，这是有意的脆弱性——宁可测试红也不要变异静默失效）
    from src.harness import subagent_projection as SP
    ent = {"status": "running", "bg": True, "t0": _ts_ms("2026-10-19T08:00:00Z"),
           "lastActive": _ts_ms("2026-10-19T09:30:00Z")}
    gen = SP._is_cur_gen(ent, proc_start)
    ok("前提：续派晚于进程启动算本代", gen is True, gen)
    ended = SP._end_unproven(ent, "exp_cg_0001", stale, False, True, True, False,
                             proc_start, gen, now)
    ok("本代后台静默不判死", ended is False and ent["status"] == "running", ent)
    mut = _mutant_end_unproven(
        "_cur_gen = bool(proc_alive and proc_start and gen)",
        "_cur_gen = bool(proc_alive and proc_start and "
        "int(ent.get(\"t0\") or 0) >= proc_start)")
    ent_m = dict(ent)
    ended_m = mut(ent_m, "exp_cg_0001", stale, False, True, True, False,
                  proc_start, gen, now)
    ok("变异对照：旧式_cur_gen判死", ended_m is True
       and ent_m["status"] == "interrupted", ent_m)


def _mutant_end_unproven(src_from, src_to):
    """把 _end_unproven 的源码改一处后单独编译出来（变异对照）；没命中就红。"""
    import inspect
    from src.harness import subagent_projection as SP
    origin = inspect.getsource(SP._end_unproven)
    src_mut = origin.replace(src_from, src_to)
    assert src_mut != origin, "变异未生效"
    ns = {}
    exec(compile(src_mut, "<mut>", "exec"), {**SP.__dict__}, ns)
    return ns["_end_unproven"]


def test_prev_gen_foreground_in_flight_is_dead():
    """前代派发、回执没到、转写刚写过、进程活且回合忙——判 interrupted+死证，不保持 running。

    用户实锤「已停止的、明显执行失败的，也被计算了点击并且打开了」：前台子代理运行中点了
    停止（或进程崩溃、切模型），紧接着发下一句——下一句还在跑的这段时间里，旧子代理随旧
    进程死了，但进程活、回合忙、又没有它的 tool_result（前台子代理运行期间主链本就没有），
    以前落进「派发在途」保持 running，胶囊把它算进执行中。前代派发是确定性死证：它随派它
    的那个进程死了，这个进程里没人把它起回来。对照组：本代在途（进程启动早于派发）照旧
    running；进程死、回合空闲、静默超阈各自照旧判死。"""
    from src.harness import subagent_projection as SP
    ts0 = "2026-10-19T08:00:00Z"
    t0 = _ts_ms(ts0)
    now = t0 + 60 * 1000
    aid = "exp_p1_0001"

    def _mid(last_ago_ms):
        return {"terminal": False, "status": "", "summary": "", "endedAt": 0,
                "lastActive": now - last_ago_ms}

    def _run(bg, last_ago, fresh, alive, start_off, busy):
        inp = {"subagent_type": "reviewer", "description": "前代"}
        if bg:
            inp["run_in_background"] = True
        lines = [asst("tP1", "Task", inp, ts=ts0)]
        lv = dict(LV, proc_alive=alive, busy=busy, now_ms=now,
                  proc_started_ms=t0 + start_off,
                  child_fresh={aid: True} if fresh else {})
        return project(collect_main_facts(lines), liveness=lv,
                       child_states={aid: _mid(last_ago)},
                       external_links={"tP1": aid})["agents"][aid]

    a = _run(False, 10000, True, True, 30000, True)
    ok("前代前台·回执未到·转写新鲜·进程活·回合忙 → interrupted+死证",
       a["status"] == "interrupted" and a.get("deadEvi") is True
       and a.get("lost") is True, a)
    ok("前代死证的落定时刻取派发时刻", a.get("doneAt") == t0, a)
    e = _run(True, 10000, True, True, 30000, True)
    ok("前代后台·回执未到·转写新鲜·回合忙 → interrupted+死证",
       e["status"] == "interrupted" and e.get("deadEvi") is True, e)
    c = _run(False, 10000, True, True, -30000, True)
    ok("对照·本代在途（进程早于派发启动）保持 running",
       c["status"] == "running" and "deadEvi" not in c, c)
    b = _run(False, 10000, True, True, 30000, False)
    ok("对照·前代前台·回合空闲 → interrupted", b["status"] == "interrupted", b)
    d = _run(False, 660000, False, True, 30000, True)
    ok("对照·前代前台·静默超阈 → interrupted", d["status"] == "interrupted", d)
    g = _run(False, 10000, True, False, 30000, True)
    ok("对照·进程死 → interrupted", g["status"] == "interrupted", g)
    # 分诊函数直接调：输入同「前代前台在途」，返回落了终态
    ent = {"status": "running", "t0": t0, "lastActive": t0, "tids": ["tP1"]}
    start = t0 + 30000
    ended = SP._end_unproven(ent, aid, _mid(10000), True, False, True, True,
                             start, SP._is_cur_gen(ent, start), now)
    ok("分诊函数：前代在途落终态", ended is True and ent["status"] == "interrupted"
       and ent.get("deadEvi") is True and ent.get("doneAt") == t0, ent)
    # 变异对照：去掉前代死证那一条，同一输入就滑回「派发在途」保持 running——
    # 证明上面的 interrupted 确实是这一条认出来的，不是别的链路凑巧
    mut = _mutant_end_unproven(
        "    if proc_start and not gen:\n        return _dead(ent[\"lastActive\"])\n", "")
    ent_m = {"status": "running", "t0": t0, "lastActive": t0, "tids": ["tP1"]}
    ended_m = mut(ent_m, aid, _mid(10000), True, False, True, True,
                  start, SP._is_cur_gen(ent_m, start), now)
    ok("变异对照：去掉前代死证就停在 running",
       ended_m is False and ent_m["status"] == "running", ent_m)


def test_running3_requires_gen():
    """RUNNING 3（前台无 result、busy、进程活）要求本代：前代派发的残影即使
    转写新鲜也不得被翻回 running（变异去掉 and _gen 就翻回）。"""
    # 前台无 result（docstring 口径）；ACK 形态回执会被判成后台条目，这里不给
    lines = [
        asst("tS3", "Task", {"subagent_type": "Explore", "description": "前代前台"},
             ts="2026-10-19T08:00:00Z"),
    ]
    f = collect_main_facts(lines)
    proc_start = _ts_ms("2026-10-19T09:00:00Z")
    now = _ts_ms("2026-10-19T09:10:00Z")
    lv = dict(LV, proc_alive=True, busy=True, now_ms=now,
              proc_started_ms=proc_start)
    mid = {"terminal": False, "status": "", "summary": "", "endedAt": 0,
           "lastActive": now}   # 尾探 mid_flight 且尾行新鲜
    a = project(f, liveness=lv,
                child_states={"resid_0001": mid},
                external_links={"tS3": "resid_0001"})["agents"].get("resid_0001")
    ok("前代前台+尾新鲜不翻回running",
       a and a["status"] == "interrupted" and a.get("deadEvi") is True, a)
    # 变异对照：去掉 RUNNING 3 的 and _gen → 同一输入停在 running（判定链在 _settle_status 里）
    import inspect
    from src.harness import subagent_projection as SP
    origin_settle = SP._settle_status
    src_mut = inspect.getsource(SP._settle_status).replace(
        "and busy and proc_alive and _gen and recent",
        "and busy and proc_alive and recent")
    assert src_mut != inspect.getsource(SP._settle_status), "变异未生效"
    ns = {}
    exec(compile(src_mut, "<mut>", "exec"), {**SP.__dict__}, ns)
    SP._settle_status = ns["_settle_status"]
    try:
        am = project(f, liveness=lv,
                     child_states={"resid_0001": mid},
                     external_links={"tS3": "resid_0001"})["agents"].get("resid_0001")
    finally:
        SP._settle_status = origin_settle
    ok("变异对照：去掉_gen翻回running", am["status"] == "running", am)


def test_bg_dispatch_without_field_but_ack_receipt():
    """CLI 派发 Agent 常不带 run_in_background 字段，回执是 ACK 文本
    （"Async agent launched successfully…"）——按后台条目判：主回合 busy
    落下后也不得判成 interrupted+deadEvi（前端会当场标已完成）。"""
    lines = [
        asst("tA", "Agent", {"subagent_type": "general-purpose",
                             "description": "复审批4"}),
        res("tA", "Async agent launched successfully. (This tool result is internal "
                  "metadata)\nagentId: ac89282fc14d52d5f (internal ID)\n"
                  "The agent is working in the background."),
    ]
    facts = collect_main_facts(lines)
    # aid 由 meta 链接给（ACK 形态不带 JSON 头）
    a = project(facts, liveness={"proc_alive": True, "busy": False,
                                 "now_ms": 1792374000000, "child_fresh": {}},
                external_links={"tA": "ac89282fc14d52d5f"})[
        "agents"]["ac89282fc14d52d5f"]
    ok("ACK回执形态判后台", a.get("bg") is True, a)
    ok("主回合空闲不判死", a["status"] == "running" and not a.get("deadEvi"), a)
    # 对照：前台回执（JSON 形态）仍按前台条目，busy 落下判 interrupted
    lines_fg = [
        asst("tB", "Agent", {"subagent_type": "general-purpose",
                             "description": "前台"}),
        res("tB", '{"agentId":"fg_plain_0001"} 结论 PASS'),
    ]
    af = project(collect_main_facts(lines_fg), liveness={
        "proc_alive": True, "busy": False, "now_ms": 1792374000000,
        "child_fresh": {}})["agents"]["fg_plain_0001"]
    ok("前台条目不受影响", af.get("bg") is None, af)


if __name__ == "__main__":
    test_bg_dispatch_without_field_but_ack_receipt()
    test_bg_ack_not_final()
    test_fg_result_final()
    test_send_rounds_and_name()
    test_notify_status_map()
    test_notify_queue_and_attachment_shapes()
    test_lost_and_interrupted()
    test_stale_midflight_not_running()
    test_child_tail_outcome()
    test_s2_receipt_anchors()
    test_g4_notify_before_ack()
    test_fresh_and_bg_liveness()
    test_wrapper_phantom_absent()
    test_pending_window_and_links()
    test_cross_session_resume()
    test_ts_and_skip_rules()
    test_t0_watch_continuity()
    test_api_error_synthetic_tail_is_err_not_done()
    test_proc_started_gen_boundary()
    test_cur_gen_uses_gen_with_lastactive()
    test_prev_gen_foreground_in_flight_is_dead()
    test_running3_requires_gen()
    print("========================================================")
    print("projection tests: %d PASS" % _PASS)
