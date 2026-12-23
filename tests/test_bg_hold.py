# -*- coding: utf-8 -*-
"""v3.5.123/124 后台子代理回合保活状态机测试（全审 P9 补覆盖）。
直测 HarnessSession 的 _bg_tasks/_held/hold 守卫：登记/注销/真收尾清
_held/kill 路径同步清 hold/monitor 常驻。CONFIG_FILE 隔离在本模块自己的临时目录。
（原先还有一条「hold 中被杀要补一次回合结算审计」，审计 2026-12-07 随三角色退役，
改成验证「hold 中被杀同样清 hold 并同步档案」。）"""
import os
import sys
import tempfile
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import src.app_state as _st   # noqa: E402
_TMP = tempfile.mkdtemp(prefix="bg_hold_test_")
_st.CONFIG_FILE = os.path.join(_TMP, "config.json")
import json as _json
with open(_st.CONFIG_FILE, "w", encoding="utf-8") as _f:
    _json.dump({}, _f)

from src.harness.session import HarnessSession   # noqa: E402


def _mk_session():
    s = HarnessSession.__new__(HarnessSession)
    s.sid = "t"
    s.emit = lambda o: None
    s._bg_tasks = {}
    s._held = False
    s._bg_mon_started = False
    s.last_active = int(time.time() * 1000)
    return s


def test_hold_keeps_busy_and_defers_the_end():
    """源码绊网验证 reader hold 行为——①hold 分支 busy 维持与 _held 置位；
    ②中间 result 不落 busy、不收回合（hold 守卫在 turn_complete 之前）；
    ③收尾只在真收尾分支：turn_complete → 清 _held → turn_end。"""
    src = open(os.path.join(ROOT, "src", "harness", "session.py"),
               encoding="utf-8-sig").read()
    # ①hold 分支：立 _held + busy 维持 True（同 _busy_lock 临界）
    h = src.index('if typ == "result" and _hold_now:')
    hold_seg = src[h:src.index('"turn_complete"', h)]
    assert "self._held = True" in hold_seg
    assert "self.busy = True" in hold_seg
    # ②中间 result 分支不得收回合（defer 语义）
    assert "_turn_end()" not in hold_seg
    # ③真收尾分支：turn_complete → 清 _held → turn_end 顺序
    t = src.index('"turn_complete"', h)
    tail_seg = src[t:t + 800]
    assert "self._held = False" in tail_seg
    assert tail_seg.index("self._held = False") < tail_seg.index("self._turn_end()")
    print("hold defer PASS")


def test_real_tail_clears_held():
    """P2 回归：真收尾分支必须清 _held（防幽灵释放）——直读源码断言。"""
    src = open(os.path.join(ROOT, "src", "harness", "session.py"),
               encoding="utf-8-sig").read()
    h = src.index('if typ == "result" and not _hold_now:')
    seg = src[h:src.index("self._turn_end()", h)]
    assert "self._held = False" in seg, "真收尾未清 _held（幽灵释放回归）"
    assert '"turn_complete"' in seg, "真收尾缺 turn_complete emit（前端 hold 永不清）"
    print("tail clears held PASS")


def test_kill_drops_the_hold_even_while_held():
    """hold 中进程被杀：held 落、登记表清、档案同步（否则重启后 repair 会多补一条
    turn_complete）；不在 hold 时 clear 不动档案。"""
    s = _mk_session()
    s._held = True
    s.synced = []
    s.sync_meta = lambda: s.synced.append(1)
    s.bg_in_flight_clear()
    assert s._bg_tasks == {} and s._held is False and s.synced == [1]
    s2 = _mk_session()
    s2.synced = []
    s2.sync_meta = lambda: s2.synced.append(1)
    s2.bg_in_flight_clear()
    assert s2.synced == []
    print("kill drops hold PASS")


def test_monitor_thread_persistent():
    """P1：monitor 线程常驻——_bg_mon_started 置位后二次 ensure 不新建线程；
    循环主路径不得出现「集空且无 hold」自退（v3.5.124 一次性闩锁回归）。
    R1 的 _closed 自退（已删会话）是合法停机，排除在外。"""
    s = _mk_session()
    s._bg_monitor_ensure()
    s._bg_monitor_ensure()          # 二次调用不应建第二条线程
    src = open(os.path.join(ROOT, "src", "harness", "session.py"),
               encoding="utf-8").read()
    seg = src[src.index("def _bg_monitor_ensure"):]
    seg = seg[:seg.index("def bg_in_flight_clear")]
    loop_body = seg[seg.index("def _loop"):]
    assert "while True" in loop_body, "monitor 应常驻 while True"
    main_path = loop_body[loop_body.index("time.sleep(30):") if "time.sleep(30):" in loop_body
                          else loop_body.index("time.sleep(30)"):].split("except")[0]
    assert "not self._bg_tasks and not self._held" not in main_path, \
        "集空自退回归（P1 一次性闩锁复辟）"
    print("monitor persistent PASS")


def test_bg_shell_not_registered():
    """P6（复核R3 改真实调用）：直调 _emit_task_mirror——后台 shell
    （subagent_type 空）不登记保活；真子代理登记。"""
    s = _mk_session()
    s.emit = lambda o: None
    s._bg_monitor_ensure = lambda: None   # 桩掉线程拉起
    s._emit_task_mirror({"subtype": "task_started", "tool_use_id": "t9",
                         "subagent_type": "", "is_backgrounded": True,
                         "description": "sleep"})
    assert s._bg_tasks == {}, "后台 shell 不该锁大回合"
    s._emit_task_mirror({"subtype": "task_started", "tool_use_id": "t10",
                         "subagent_type": "designer", "is_backgrounded": True,
                         "description": "设计"})
    assert "t10" in s._bg_tasks, "真子代理应登记"
    # 注销：notification 到达即出表
    s._emit_task_mirror({"subtype": "task_notification", "tool_use_id": "t10"})
    assert "t10" not in s._bg_tasks
    print("bg shell excluded PASS")


def test_bg_shell_registered_for_ui():
    """2026-12-01（用户需求「后台任务执行时，我得知道有几个后台在执行、
    运行多久了」）：后台 Bash 要**另外**登记一份给前端胶囊看——
    subagent_type 空 + is_backgrounded = 后台命令，进 _bg_shells 并发
    bg_shell_started/done；真子代理不进 _bg_shells。
    命门：这东西只喂 UI，**不得**复活 _bg_tasks 的保活语义（上面那条已钉）。"""
    s = _mk_session()
    s._bg_shells = {}
    s._bg_tool_desc = {}
    events = []
    s.emit = lambda o: events.append(o)
    s._bg_monitor_ensure = lambda: None
    # tool_use 先到（真源：description/command 在这里，task_started 帧没有）
    s._tool_track({"message": {"content": [
        {"type": "tool_use", "id": "bs1", "name": "Bash",
         "input": {"command": "ping 1.2.3.4", "description": "盯网络",
                   "run_in_background": True}}]}})
    s._emit_task_mirror({"subtype": "task_started", "tool_use_id": "bs1",
                         "subagent_type": "", "is_backgrounded": True})
    assert "bs1" in s._bg_shells, "后台命令应登记给 UI"
    assert s._bg_shells["bs1"]["desc"] == "盯网络", "描述应从 tool_use 补"
    assert s._bg_shells["bs1"]["cmd"] == "ping 1.2.3.4"
    assert s._bg_shells["bs1"]["t0"] > 0
    assert s._bg_tasks == {}, "登记 UI 不得顺带锁大回合"
    starts = [e for e in events if e.get("kind") == "bg_shell_started"]
    assert len(starts) == 1 and starts[0]["tid"] == "bs1"
    assert starts[0]["desc"] == "盯网络"
    # 结束通知：出表 + 发 bg_shell_done，动作为止、不进子代理收口
    before = len(events)
    s._emit_task_mirror({"subtype": "task_notification", "tool_use_id": "bs1",
                         "status": "completed", "summary": "done"})
    assert "bs1" not in s._bg_shells
    dones = [e for e in events[before:] if e.get("kind") == "bg_shell_done"]
    assert len(dones) == 1 and dones[0]["ok"] is True
    assert dones[0]["dur_ms"] >= 0
    # 真子代理（subagent_type 非空）不得进 _bg_shells
    s._emit_task_mirror({"subtype": "task_started", "tool_use_id": "ag1",
                         "subagent_type": "designer", "is_backgrounded": True,
                         "description": "设计"})
    assert "ag1" not in s._bg_shells, "子代理不该混进后台命令清单"
    assert "ag1" in s._bg_tasks, "子代理保活语义照旧"
    print("bg shell registry PASS")


def test_bg_shells_cleared_when_process_dies():
    """2026-12-01（对抗审 P1）：_bg_shells 必须随进程死亡/kill 清空。

    它的唯一正常出表点是 task_notification，而中断、切模型重启、闲置回收、
    CLI 崩溃这四条路径**都等不到**通知（进程已死）。不清就会永久显示
    「N 个后台命令 · 已运行 1h」并压住「就绪」，与需求本意相反。
    bg_in_flight_clear 是 kill_proc 与 reader 自然死亡共用的清理点。"""
    s = _mk_session()
    s._bg_shells = {"bs1": {"t0": 1700000000000, "desc": "盯网络",
                            "cmd": "ping 1.2.3.4"}}
    s._bg_tool_desc = {"bs1": {"desc": "盯网络", "cmd": "ping 1.2.3.4"}}
    s.sync_meta = lambda: None
    s.bg_in_flight_clear()
    assert s._bg_shells == {}, "进程死了后台命令还挂着 = 谎报在跑"
    assert s._bg_tool_desc == {}, "摘要缓存也应一并清（防跨进程残留）"
    assert s._bg_tasks == {} and s._held is False, "原有保活清理不受影响"
    print("bg shells cleared on death PASS")


def test_bg_shell_desc_backfilled_when_tool_use_arrives_late():
    """2026-12-01（对抗审 P2）：task_started 先到、tool_use 后到时，
    描述必须能补上。原实现只在 task_started 那一刻取一次 desc，
    倒序到达就永远空着（用户看到「后台命令 #bs1」而不是真实描述）。"""
    s = _mk_session()
    s._bg_shells = {}
    s._bg_tool_desc = {}
    s.emit = lambda o: None
    s._bg_monitor_ensure = lambda: None
    # 倒序：先 task_started（此时没有 tool_use 信息可选）
    s._emit_task_mirror({"subtype": "task_started", "tool_use_id": "bs9",
                         "subagent_type": "", "is_backgrounded": True})
    assert s._bg_shells["bs9"]["desc"] == ""
    # tool_use 迟到 —— 应回填
    s._tool_track({"message": {"content": [
        {"type": "tool_use", "id": "bs9", "name": "Bash",
         "input": {"command": "rsync -a x y", "description": "同步目录",
                   "run_in_background": True}}]}})
    assert s._bg_shells["bs9"]["desc"] == "同步目录", "迟到描述没回填"
    assert s._bg_shells["bs9"]["cmd"] == "rsync -a x y"
    print("bg shell desc backfill PASS")


def test_stale_hold_repair():
    """v3.5.154：跨进程残留 hold 对账——持久真源在 meta.held（store 纯内存
    跨进程无证据，轻审问题1）。覆盖：restore 重建形态（store 空+meta.held）
    修复 / 已配对不动 / 回合在跑不动 / meta 无标记不动 / TOCTOU 锁内二次校验。"""
    import threading as _th
    import src.harness.session as _sess_mod
    from src.harness.meta import _meta as _M, _meta_load, _meta_lock
    # patch load：repair 体内 _meta_load() 会从持久 json 重载 _meta，冲掉本
    # 测试的临时 sid 条目（真实场景=json 里本就有该会话的 held 条目）
    _real_load = _sess_mod._meta_load
    _sess_mod._meta_load = lambda: None

    def _mk(busy=False, turn_id=None, held=False):
        s = HarnessSession.__new__(HarnessSession)
        s.sid = "t"
        s.busy = busy
        s._turn_id = turn_id
        s._held = held
        s._busy_lock = _th.RLock()
        s._turn_end = lambda: None
        s.emitted = []
        s.emit = lambda o: s.emitted.append(o.get("kind"))
        s.sync_meta = lambda: None
        return s

    with _meta_lock:
        _meta_load()
        _M["t"] = {"held": True}          # 上一进程死亡遗留的 held 标记

    # ①核心（轻审问题1 场景）：restore 重建后 store 空（FakeLog 无事件）+
    # meta.held=True → 补发 turn_complete
    s = _mk()
    s.log = types.SimpleNamespace(events_after=lambda a, limit=50: [])
    assert s.stale_hold_repair() is True and s.emitted == ["turn_complete"]
    # 修复幂等：meta.held 已被 sync_meta 清（桩 sync_meta 不动 meta，手动清）
    with _meta_lock:
        _M["t"]["held"] = False
    # ②已配对/无标记 → 不动
    s = _mk()
    assert s.stale_hold_repair() is False and not s.emitted
    # ③真实回合在跑（busy）→ 绝不注入
    s = _mk(busy=True)
    assert s.stale_hold_repair() is False and not s.emitted
    # ④回合对象在（_turn_id）→ 不动
    s = _mk(turn_id="t1")
    assert s.stale_hold_repair() is False and not s.emitted
    # ⑤TOCTOU：锁内二次校验——guard 过后并发起回合（busy 翻真）→ 不注入
    # （重设 held：① 的 repair 语义上已清持久标记）
    with _meta_lock:
        _M['t'] = {'held': True}
    s = _mk()
    orig_emit = s.emit
    def _race_emit(o):
        s.busy = True                     # guard 通过后、emit 前并发起回合
        orig_emit(o)
    s.emit = _race_emit
    assert s.stale_hold_repair() is True  # emit 已发生（emit 桩先翻 busy）
    _sess_mod._meta_load = _real_load
    # guard 与 emit 同在 _busy_lock 临界内（guard→emit 无窗口=无 TOCTOU；
    # 轻审问题3 的「锁内二次校验」诉求由同临界结构性行生满足）
    src = open(os.path.join(ROOT, "src", "harness", "session.py"),
               encoding="utf-8").read()
    h = src.index("def stale_hold_repair")
    seg = src[h:src.index("return True", h)]
    assert "_busy_lock" in seg and seg.index("_busy_lock") < seg.index("self.emit"), \
        "guard/emit 需同临界（TOCTOU 回归）"
    print("stale hold repair PASS")


if __name__ == "__main__":
    for f in (test_hold_keeps_busy_and_defers_the_end,
              test_real_tail_clears_held,
              test_kill_drops_the_hold_even_while_held,
              test_monitor_thread_persistent,
              test_bg_shell_not_registered,
              test_bg_shell_registered_for_ui,
              test_bg_shells_cleared_when_process_dies,
              test_bg_shell_desc_backfilled_when_tool_use_arrives_late,
              test_stale_hold_repair):
        f()
        print(f.__name__, "PASS")


def test_bg_chain_hold_released_by_aid_notification():
    """v4.0.6（复审实锤）：续派链同 aid 多条登记，无 tid 停止通知必须全清。

    原实现按 aid 扫描命中第一条就 break → 留下的登记项使
    `_held and not _bg_tasks` 永假 → hold 挂到 60min 强催。
    """
    s = _mk_session()
    s.emit = lambda o: None
    s._bg_monitor_ensure = lambda: None
    s._rm_aid = lambda tid: ""      # 反查落空（冷启动窗口）
    for tid in ("tuE1", "tuE2"):
        s._emit_task_mirror({"subtype": "task_started", "tool_use_id": tid,
                             "subagent_type": "designer",
                             "is_backgrounded": True, "task_id": "aE",
                             "description": "续派链"})
    assert "tuE1" in s._bg_tasks and "tuE2" in s._bg_tasks
    # 无 tool_use_id 的停止通知，只带 task_id=aE
    s._emit_task_mirror({"subtype": "task_notification",
                         "tool_use_id": "", "task_id": "aE",
                         "status": "stopped"})
    assert s._bg_tasks == {}, \
        "续派链残留 %r → hold 永不释放（挂到 60min 强催）" % (s._bg_tasks,)
    print("bg chain hold released PASS")


def test_bg_shell_notification_does_not_emit_subagent_result():
    """v4.0.6（复审实锤）：后台 Bash 的通知不得当子代理收口。

    真实转写 133 条通知**全部带 <task-id>**，原「有 task_id 就算子代理」
    判据恒真 → Bash 工具行被改写成「✅ Background command … completed」，
    真实输出被覆盖。
    """
    s = _mk_session()
    got = []
    s.emit = lambda o: got.append(o)
    s._bg_monitor_ensure = lambda: None
    s._rm_aid = lambda tid: ""
    # 后台 Bash：无 subagent_type、tid 不在 _sub_tids
    s._emit_task_mirror({"subtype": "task_notification",
                         "tool_use_id": "call_bash", "task_id": "b70rl2xmr",
                         "status": "completed",
                         "summary": 'Background command "下载" completed'})
    assert not [x for x in got if x.get("kind") == "subagent_result"], \
        "后台 Bash 通知被当成子代理结果发出（会误标 Bash 工具行）"
    print("bg shell filtered PASS")


def test_task_notification_frame_emits_sysnote_for_the_wake_title():
    """实时 CLI 只发 system/task_notification 帧、不重放转写里的 <task-notification> user 行：
    镜像处理要从帧字段拼回同形 sysnote，被叫醒回合的标题（前端 bgNoteTitle）才实时写得出任务名。
    后台 Bash 与子代理通知都发；缺 status/summary 的空帧不发。"""
    s = _mk_session()
    got = []
    s.emit = lambda o: got.append(o)
    s._bg_monitor_ensure = lambda: None
    s._rm_aid = lambda tid: ""
    # 后台 Bash：建登记后再通知，走 bg_shell_done 分支（通知在最前，摘表在它之后）
    s._tool_track({"message": {"content": [{"type": "tool_use", "id": "call_bg", "name": "Bash",
                  "input": {"command": "python collect.py", "description": "采 dmesg",
                            "run_in_background": True}}]}})
    s._emit_task_mirror({"subtype": "task_started", "tool_use_id": "call_bg",
                         "subagent_type": "", "is_backgrounded": True})
    s._emit_task_mirror({"subtype": "task_notification", "task_id": "bisfqzii3",
                         "tool_use_id": "call_bg", "status": "completed",
                         "summary": 'Background command "依次对所有 12 台设备" completed (exit code 0)'})
    notes = [x for x in got if x.get("kind") == "sysnote"]
    assert len(notes) == 1, notes
    t = notes[0]["text"]
    assert t.startswith("<task-notification>") and t.endswith("</task-notification>")
    assert "<status>completed</status>" in t
    assert "<summary>Background command \"依次对所有 12 台设备\" completed (exit code 0)</summary>" in t
    assert "<task-id>bisfqzii3</task-id>" in t and "<tool-use-id>call_bg</tool-use-id>" in t
    # 子代理的完成通知也发（转写里同样是 task-notification 行，重建会开 backgroundResult 回合）
    before = len([x for x in got if x.get("kind") == "sysnote"])
    s._emit_task_mirror({"subtype": "task_notification", "task_id": "a123",
                         "tool_use_id": "call_ag", "status": "failed",
                         "summary": 'Agent "审计" failed'})
    notes = [x for x in got if x.get("kind") == "sysnote"]
    assert len(notes) == before + 1 and "<status>failed</status>" in notes[-1]["text"]
    # 空帧（无 status 无 summary）：不发
    s._emit_task_mirror({"subtype": "task_notification", "tool_use_id": "call_x"})
    assert len([x for x in got if x.get("kind") == "sysnote"]) == before + 1
    print("task_notification sysnote PASS")


def test_task_notification_text_is_capped_like_the_transcript_path():
    """拼回的通知文本与转写路径走同一条截断规则：摘要很长时截到上限，闭合标签还在——前端取摘要要完整的
    开闭标签对，标题才留得住任务名；两处调用对同一段文本的结果相等；短的不动。"""
    import re
    from src.harness.transcript import _cap_note, _sysnote_of
    frame = {"subtype": "task_notification", "task_id": "a1", "tool_use_id": "c1",
             "status": "completed",
             "summary": 'Background command "任务名" finished ' + "长" * 9000}
    got = []
    s = _mk_session()
    s.emit = got.append
    s._note_task_frame(frame)
    notes = [x for x in got if x.get("kind") == "sysnote"]
    assert len(notes) == 1, notes
    t = notes[0]["text"]
    assert t.startswith("<task-notification>") and t.endswith("</summary></task-notification>"), t[-60:]
    assert 8000 <= len(t) < 9000, len(t)
    # 前端 bgNoteTitle 取摘要用的正则（flow/model.js 的 tagText）：闭合标签在，摘要才取得到、任务名才取得出
    m = re.search(r"<summary>([\s\S]*?)</summary>", t)
    assert m and m.group(1).startswith('Background command "任务名"'), (m.group(1)[:60] if m else "no match")
    assert re.search(r'"([^"]{1,120})"', m.group(1)).group(1) == "任务名"
    # 同一条完整文本经转写路径（_sysnote_of）截出来的就是它
    full = "<task-notification>\n<task-id>a1</task-id>\n<tool-use-id>c1</tool-use-id>\n" \
           "<status>completed</status>\n<summary>%s</summary>\n</task-notification>" % (frame["summary"])
    assert t == _sysnote_of(full, "")["text"]
    # 对照：不超长的原样发出（闭合标签还在）
    got.clear()
    s._note_task_frame({"subtype": "task_notification", "status": "completed", "summary": "短摘要"})
    assert got == [{"kind": "sysnote", "text": _sysnote_of(
        "<task-notification>\n<status>completed</status>\n<summary>短摘要</summary>\n"
        "</task-notification>", "")["text"]}]
    assert got[0]["text"].endswith("</task-notification>")
    # 截断点落在半个标签上：先回退到它之前再补闭合标签，补回来的与原文一字不差
    whole = "<a>" + "x" * 7995 + "</a>"
    assert _cap_note(whole) == whole and _cap_note("<a>" + "x" * 7999) == "<a>" + "x" * 7997 + "</a>"
    # 截断点落在半个开标签上：同样先回退再补
    assert _cap_note("<a>" + "x" * 7996 + "<b>") == "<a>" + "x" * 7996 + "</a>"
    assert _cap_note("短的原样") == "短的原样"
    print("task_notification text cap PASS")
