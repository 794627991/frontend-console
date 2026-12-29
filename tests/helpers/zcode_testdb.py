# -*- coding: utf-8 -*-
"""在测试沙箱里手搭一个 ZCode 会话库：列名、data 里的语义标记、导入消息的来源标记都照实测量
到的样子（tests/test_zcode_store.py 钉着读源怎么读它；会话层与路由的用例也拿它当「基座里确实
有这条会话」的事实源）。

谁在用：tests/test_zcode_store.py、tests/test_zcode_session.py、tests/test_session_launch.py。
库建在 root/zcode/sessions/<sid>/db.sqlite——与真实的布局一致，把 zcode_launch_cfg.tool_root
指到 root/zcode 读源就找得到（wire）。
"""
import json
import os
import sqlite3

SID = "harness00000000000000000000000001"
SESS = "sess_c9f5ec68-b57f-4248-bf0b-bf66b169a850"
T0 = 1797993356000          # 任意一个 epoch 毫秒

SCHEMA = """
create table session (id text primary key, parent_id text, title text not null, directory text not null,
    revert text, time_created integer not null, time_updated integer not null,
    task_type text default 'interactive', title_source text default 'first_input', last_outcome text,
    time_deleted integer);
create table message (id text primary key, session_id text not null, sequence integer,
    time_created integer not null, time_updated integer not null, data text not null);
create table part (id text primary key, session_id text not null, message_id text not null, sequence integer,
    time_created integer not null, data text not null);
create table model_usage (id text primary key, session_id text not null, query_source text not null,
    status text not null, started_at integer not null, input_tokens integer not null default 0);
"""


def user(mid, at, text, imported=False):
    """一条用户消息（真实说的 / 迁移带进来的）。"""
    data = {"role": "user", "time": {"created": at}, "agent": "zcode-agent"}
    if imported:
        data["metadata"] = {"migrationSource": "claudeCode"}
        part = {"type": "text", "text": text, "time": {"start": at, "end": at},
                "metadata": {"migrationSource": "claudeCode"}}
    else:
        data["semantics"] = {"origin": "real_user", "kind": "user_prompt", "uiVisibility": "visible",
                             "providerVisibility": "visible", "transcriptVisibility": "visible"}
        data["anchor"] = {"turnId": "turn_" + mid, "origin": "realUser"}
        part = {"type": "text", "text": text, "time": {"start": at, "end": at}}
    return mid, data, [part]


def reply(mid, at, text, parts=None, completed=None, model="glm-5.3-flash"):
    """一条可见的助手回复。"""
    data = {"role": "assistant", "time": {"created": at, "completed": completed or at + 2000},
            "parentID": "", "modelId": model, "providerId": "fc-x", "mode": "yolo", "agent": "zcode-agent",
            "semantics": {"origin": "agent_runtime", "kind": "assistant_response", "uiVisibility": "visible",
                          "providerVisibility": "visible", "transcriptVisibility": "visible"}}
    ps = parts if parts is not None else [
        {"type": "text", "text": text, "blockIndex": 1, "time": {"start": at, "end": at + 1500}}]
    return mid, data, ps


def imported_reply(mid, at, text):
    """迁移带进来的助手消息：只有一段文本（正文 + 增强档的工具摘要）。"""
    data = {"role": "assistant", "time": {"created": at, "completed": at}, "parentID": "", "modelId": "m",
            "providerId": "fc-x", "mode": "yolo", "agent": "zcode-agent"}
    part = {"type": "text", "text": text, "time": {"start": at, "end": at}}
    return mid, data, [part]


def reminder(mid, at, text="Today's date is 2026-12-23."):
    """基座自己注入的合成行：只给模型看。"""
    data = {"role": "user", "time": {"created": at}, "agent": "zcode-agent", "synthetic": 1,
            "visibility": "model-only",
            "semantics": {"origin": "agent_runtime", "kind": "system_reminder", "uiVisibility": "hidden",
                          "providerVisibility": "visible", "transcriptVisibility": "hidden"}}
    return mid, data, [{"type": "text", "text": text}]


def tool_part(call, name, inp, out, status="completed", at=0):
    return {"type": "tool", "callID": call, "blockIndex": 2, "tool": name,
            "state": {"status": status, "input": inp, "output": out, "title": "",
                      "time": {"start": at, "end": at + 100}}}


def make_db(root, sid=SID, session_id=SESS, msgs=(), usage=(), session=None, extra_sessions=()):
    """在 root/zcode/sessions/<sid>/db.sqlite 建库并灌数据。msgs 是 (id, data, parts) 的序列，
    usage 是 (query_source, started_at, input_tokens, 会话号) 的序列。返回库文件路径。"""
    d = os.path.join(root, "zcode", "sessions", sid)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "db.sqlite")
    if os.path.exists(p):                  # 同一个目录再搭一次：推倒重来
        os.remove(p)
    con = sqlite3.connect(p)
    con.executescript(SCHEMA)
    row = {"id": session_id, "parent_id": None, "title": "标题", "directory": "D:\\work", "revert": None,
           "time_created": T0, "time_updated": T0 + 9000, "task_type": "interactive",
           "title_source": "first_input", "last_outcome": "completed", "time_deleted": None}
    row.update(session or {})
    con.execute("insert into session values (?,?,?,?,?,?,?,?,?,?,?)",
                (row["id"], row["parent_id"], row["title"], row["directory"],
                 json.dumps(row["revert"]) if row["revert"] else None,
                 row["time_created"], row["time_updated"], row["task_type"], row["title_source"],
                 row["last_outcome"], row["time_deleted"]))
    for m in extra_sessions:
        con.execute("insert into session values (?,?,?,?,?,?,?,?,?,?,?)",
                    (m["id"], m.get("parent_id"), m.get("title", ""), m.get("directory", "D:\\work"), None,
                     m.get("time_created", T0), m.get("time_updated", T0),
                     m.get("task_type", "interactive"), "first_input", None, m.get("time_deleted")))
    for i, (mid, data, parts) in enumerate(msgs):
        con.execute("insert into message values (?,?,?,?,?,?)",
                    (mid, session_id, i, data["time"]["created"], data["time"]["created"], json.dumps(data)))
        for j, part in enumerate(parts):
            at = (part.get("time") or {}).get("start") if isinstance(part.get("time"), dict) else None
            con.execute("insert into part values (?,?,?,?,?,?)",
                        ("%s_p%d" % (mid, j), session_id, mid, j, at or data["time"]["created"],
                         json.dumps(part)))
    for n, (source, started, tokens, sess) in enumerate(usage):
        con.execute("insert into model_usage values (?,?,?,?,?,?)",
                    ("u%d" % n, sess, source, "completed", started, tokens))
    con.commit()
    con.close()
    return p


def wire(monkeypatch, root):
    """让读源把 root/zcode 当成工具目录下的 ZCode 根。"""
    from src.harness import zcode_launch_cfg as zl
    monkeypatch.setattr(zl, "tool_root", lambda: os.path.join(str(root), "zcode"))


def rewind(root, kept, target, cut, generation=1, sid=SID, session_id=SESS):
    """在库里记一次回退（真基座执行 /rewind 之后写进 session.revert 的那个形状）：kept 是保留
    的消息号（按序），target 是退到它之前的那条消息号，cut 是切口——本次回退提交前库里
    **全部**消息（含此前被回退掉的旧分支）的最后一条：活动链 = 清单里的 + 切口之后新追加的
    （见 ZCode 源码 session-store.port.ts 的 SessionRevert 注释与 rewind-message.ts 里
    `branchCutAfterMessageId: persistedMessages.at(-1)`）。切口若记在活动链末尾，连退两次时
    第一次退掉的那一轮会落在切口之后、被当成新追加的算回来。用例登记斜杠命令时拿 rewinder
    当 on_call。"""
    revert = {"keptMessageIDs": list(kept), "branchCutAfterMessageID": cut,
              "branchGeneration": generation, "messageID": kept[-1], "kind": "conversation_rewind",
              "scope": "conversation", "targetMessageID": target}
    p = os.path.join(str(root), "zcode", "sessions", sid, "db.sqlite")
    con = sqlite3.connect(p)
    con.execute("update session set revert=? where id=?", (json.dumps(revert), session_id))
    con.commit()
    con.close()
    return revert


def rewinder(root, sid, session_id=SESS):
    """给斜杠命令登记值用的 on_call(text)：基座执行了 /rewind message <消息号> 之后，库里照实记
    一笔。/rewind message 是「退到这条消息之前」：目标得在当前活动链上，保留的是活动链上它之前
    的那些，切口是库里全部消息的最后一条（真基座每次回退还会追加回执消息，所以真库里切口每回
    都不一样；这里库里不追加，切口不变，活动链照样算得对）。"""
    def _land(text):
        from src.harness import zcode_store as zs
        target = str(text).split()[-1]
        chain = [m["id"] for m in zs.messages(sid, session_id)]
        assert target in chain, "活动链上没有这条消息：%s" % target
        everything = [m["id"] for m in zs.messages(sid, session_id, active_only=False)]
        k = chain.index(target)
        rewind(root, kept=chain[:k], target=target, cut=everything[-1], sid=sid, session_id=session_id)
    return _land


def dialog(start_at, turns):
    """一段「问 / 答」交替的对话：turns 是问的文本序列，第 i 问在 start_at + i*10000，答在其后 2 秒。"""
    out = []
    for i, q in enumerate(turns):
        at = start_at + i * 10000
        out += [user("m_u%d" % i, at, q), reply("m_a%d" % i, at + 2000, "答：" + q)]
    return out


def iso(ms):
    import datetime
    return datetime.datetime.fromtimestamp(ms // 1000, tz=datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (ms % 1000)
