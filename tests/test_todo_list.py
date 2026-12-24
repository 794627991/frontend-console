# -*- coding: utf-8 -*-
"""待办清单读口：zcode_store.todo_list 与 GET /api/harness/todo_list。

清单由基座的 TodoWrite 写进会话库（每次整表替换，position 按清单顺序从 0 起），这里只读。
库在测试沙箱里手搭：tests/helpers/zcode_testdb 建的库没有 todo 表，正好是「这条会话还没用过
待办」的形态；要数据的用例照基座的建表语句补上这张表。钉住：
  · 按 position 排序，每条 content / status / priority / position 四个字段；值域是基座的那几种
  · 同一个库里子会话的清单按会话号分开
  · 库里没有 todo 表、表是空的、会话还没起过基座、库坏了：都是空列表，不报错
  · 只读：读前读后库文件一个字节不差，也不落下附属文件；连接是按只读要的
  · 接口：会话在就给清单（空清单也是 ok），会话不在 404；一次进程都不拉
"""
import hashlib
import os
import sqlite3
import subprocess
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.harness import zcode_store as zs            # noqa: E402
from tests.helpers import zcode_testdb as tdb         # noqa: E402

SID, SESS, T0 = tdb.SID, tdb.SESS, tdb.T0
CHILD = "sess_child-0000-4000-8000-000000000001"

# 基座会话库里 todo 表的建表语句（照 vendor 里基座的 migrations.ts 抄，列名与主键不动）
TODO_DDL = """
create table if not exists todo (
  session_id text not null references session(id) on delete cascade,
  content text not null,
  status text not null,
  priority text not null,
  position integer not null,
  time_created integer not null,
  time_updated integer not null,
  primary key(session_id, position)
);

create index if not exists todo_session_idx on todo(session_id);
"""

# (content, status, priority) 按清单顺序；三种状态、三种优先级各出现一次——值域就是基座
# contracts 的那几种，读口原样透传，不认的值也不改写
LIST = [
    ("看懂会话库的表结构", "completed", "high"),
    ("写读口", "in_progress", "medium"),
    ("补测试", "pending", "low"),
    ("再核对一遍排序", "completed", "low"),
]


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    """本文件写盘（沙箱里搭库），路由那几条还读状态目录：先过隔离闸门。"""


def _items(rows):
    return [{"content": c, "status": st, "priority": pr, "position": i}
            for i, (c, st, pr) in enumerate(rows)]


def _add_todo_table(path, rows):
    """rows：(会话号, content, status, priority, position)。基座是按清单顺序写的；这里故意
    乱序插入，排序得靠读口自己。"""
    con = sqlite3.connect(path)
    try:
        con.executescript(TODO_DDL)
        con.executemany(
            "insert into todo (session_id, content, status, priority, position, time_created, time_updated)"
            " values (?, ?, ?, ?, ?, ?, ?)",
            [(s, c, st, pr, pos, T0, T0) for s, c, st, pr, pos in rows])
        con.commit()
    finally:
        con.close()


def _db_with_list(tmp_path, monkeypatch, rows=None):
    """建库并补上 todo 表；rows 为空就是一张空表。返回库文件路径。"""
    tdb.wire(monkeypatch, tmp_path)
    p = tdb.make_db(str(tmp_path))
    _add_todo_table(p, list(rows if rows is not None else _shuffled()))
    return p


def _shuffled(sess=SESS, rows=LIST):
    """把清单倒着插（position 还是清单里的号）。"""
    return [(sess, c, st, pr, i) for i, (c, st, pr) in reversed(list(enumerate(rows)))]


def _sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


# ---------------------------------------------------------------- 读源

def test_todos_come_back_in_the_order_of_the_list(tmp_path, monkeypatch):
    """按 position 排序，每条四个字段，多一个少一个都算错；值域原样透传。"""
    _db_with_list(tmp_path, monkeypatch)
    got = zs.todo_list(SID, SESS)
    assert got == _items(LIST)
    assert [set(r) for r in got] == [{"content", "status", "priority", "position"}] * len(LIST)
    assert [r["status"] for r in got] == ["completed", "in_progress", "pending", "completed"]
    assert [r["priority"] for r in got] == ["high", "medium", "low", "low"]


def test_a_child_session_keeps_its_own_list(tmp_path, monkeypatch):
    """子会话的清单也在同一个库里，按会话号分开：问哪一条就读哪一条，不串。"""
    child = [("子会话的活", "pending", "high")]
    _db_with_list(tmp_path, monkeypatch, _shuffled() + _shuffled(CHILD, child))
    assert zs.todo_list(SID, SESS) == _items(LIST)
    assert zs.todo_list(SID, CHILD) == _items(child)
    assert zs.todo_list(SID, "sess_nobody-0000-4000-8000-000000000002") == []


def test_a_database_without_the_todo_table_reads_empty(tmp_path, monkeypatch):
    """这条会话没用过待办：库里连表都没建。返回空列表（不是 None）；对照——同一张库补上表
    就读得出，说明上面读的确实是这张表。"""
    tdb.wire(monkeypatch, tmp_path)
    p = tdb.make_db(str(tmp_path), msgs=[tdb.user("msg_u1", T0 + 1000, "问")])
    assert "todo" not in _tables(p), "前提：测试辅助建的库里没有 todo 表"
    got = zs.todo_list(SID, SESS)
    assert got == [] and isinstance(got, list)
    _add_todo_table(p, _shuffled())
    assert zs.todo_list(SID, SESS) == _items(LIST)


def test_an_empty_table_reads_empty(tmp_path, monkeypatch):
    _db_with_list(tmp_path, monkeypatch, [])
    assert zs.todo_list(SID, SESS) == []


def test_a_session_without_a_base_or_without_a_session_id_reads_empty(tmp_path, monkeypatch):
    """会话目录里没有库（还没起过基座）、或者没有基座会话号：不去找别的库，直接空。"""
    tdb.wire(monkeypatch, tmp_path)
    assert zs.db_path(SID) is None, "前提：会话目录下没有库文件"
    assert zs.todo_list(SID, SESS) == []
    assert zs.todo_list("sid-not-there", SESS) == []
    _db_with_list(tmp_path, monkeypatch)
    assert zs.todo_list(SID, "") == [] and zs.todo_list(SID, None) == []
    assert zs.todo_list(SID, SESS) == _items(LIST), "对照：同一个库、给了会话号就读得出"


def test_a_broken_database_reads_empty_and_says_so(tmp_path, monkeypatch, caplog):
    """库文件坏了：不抛，返回空，记一条告警。对照——这条告警平时不响（上面那些正常的空
    清单一条都没记），坏了才响一声，所以「不抛」不是没走到。"""
    tdb.wire(monkeypatch, tmp_path)
    p = tdb.make_db(str(tmp_path))
    quiet = caplog.text.count("读 ZCode 会话库失败")
    assert zs.todo_list(SID, SESS) == []                       # 好库、还没建 todo 表：正常的空
    assert caplog.text.count("读 ZCode 会话库失败") == quiet, "正常的空清单不报读失败"
    with open(p, "wb") as f:
        f.write(b"SQLite format 3\x00 but then garbage" * 40)
    assert zs.todo_list(SID, SESS) == []
    assert caplog.text.count("读 ZCode 会话库失败") == quiet + 1


def test_odd_rows_do_not_raise(tmp_path, monkeypatch):
    """基座的列都是 not null；真遇上空值或不是数字的 position，不让一行坏数据拖垮整张清单：
    文本给空串（不是 None）、读不出数字的位置记 0。"""
    p = _db_with_list(tmp_path, monkeypatch, [])
    con = sqlite3.connect(p)
    try:
        con.executemany(
            "insert into todo (session_id, content, status, priority, position, time_created, time_updated)"
            " values (?, ?, ?, ?, ?, ?, ?)",
            [(SESS, "位置不是数字", "pending", "low", "abc", T0, T0),
             (SESS, "", "pending", "low", 1, T0, T0)])
        con.commit()
    finally:
        con.close()
    got = zs.todo_list(SID, SESS)
    assert {r["content"]: r["position"] for r in got} == {"位置不是数字": 0, "": 1}


def test_reading_never_changes_the_database_file(tmp_path, monkeypatch):
    """读前读后库文件一个字节不差，目录里也不多出 -wal / -shm / -journal。对照——往库里写一行
    之后再算，哈希确实变了（否则上面的「不变」什么也没证明）。"""
    p = _db_with_list(tmp_path, monkeypatch)
    before, files = _sha(p), sorted(os.listdir(os.path.dirname(p)))
    for _ in range(3):
        assert zs.todo_list(SID, SESS) == _items(LIST)
    assert _sha(p) == before
    assert sorted(os.listdir(os.path.dirname(p))) == files
    _add_todo_table(p, [(SESS, "后写的一行", "pending", "low", 99)])
    assert _sha(p) != before, "对照失效：写了一行哈希都没变"


def test_the_connection_is_asked_for_read_only(tmp_path, monkeypatch):
    """连接按只读要（file URL 带 mode=ro）：记录器看得见真的连接调用，参数就是这两样。
    对照——同一个记录器看得见一次不带 mode 的普通连接，证明它不是什么都不记。"""
    p = _db_with_list(tmp_path, monkeypatch)
    seen = []
    real = sqlite3.connect

    def spy(target, *a, **k):
        seen.append((target, k.get("uri")))
        return real(target, *a, **k)

    monkeypatch.setattr(zs.sqlite3, "connect", spy)
    assert zs.todo_list(SID, SESS) == _items(LIST)
    assert len(seen) == 1, seen
    target, uri = seen[0]
    assert uri is True and target.endswith("?mode=ro"), seen[0]
    assert target.startswith("file:"), target
    seen.clear()
    con = zs.sqlite3.connect(p)                  # 这时模块上的 connect 还是记录器
    con.close()
    assert seen == [(p, None)], "记录器对普通连接也记账，上面的「只读」才作数"


def _tables(path):
    con = sqlite3.connect(path)
    try:
        return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
    finally:
        con.close()


# ---------------------------------------------------------------- 接口

@pytest.fixture
def client():
    """只挂 harness 蓝图的测试客户端。给它的会话替身放进内存表，用完摘掉。"""
    from flask import Flask
    from src.harness import consts as CN
    from src.harness import routes as RT
    put = []

    def make(sessions):
        with CN._sessions_lock:
            CN._sessions.update(sessions)
            put.extend(sessions)
        app = Flask("test_todo_list")
        app.register_blueprint(RT.harness_bp)
        app.config["TESTING"] = True
        return app.test_client()

    yield make
    with CN._sessions_lock:
        for sid in put:
            CN._sessions.pop(sid, None)


def _live():
    return {SID: types.SimpleNamespace(sid=SID, session_id=SESS)}


def _no_process(monkeypatch):
    """把 Popen 换成一调就炸的桩：路由要是拉了进程，这里当场红。"""
    def boom(*a, **k):
        raise AssertionError("读待办清单不许拉起进程：%r" % (a[:1],))
    monkeypatch.setattr(subprocess, "Popen", boom)


def test_the_route_gives_the_list_of_a_live_session(tmp_path, monkeypatch, client):
    _db_with_list(tmp_path, monkeypatch)
    _no_process(monkeypatch)
    c = client(_live())
    r = c.get("/api/harness/todo_list", query_string={"sid": SID})
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "sid": SID, "items": _items(LIST)}


def test_an_empty_list_is_still_ok(tmp_path, monkeypatch, client):
    _db_with_list(tmp_path, monkeypatch, [])
    r = client(_live()).get("/api/harness/todo_list", query_string={"sid": SID})
    assert (r.status_code, r.get_json()) == (200, {"ok": True, "sid": SID, "items": []})


def test_a_session_that_never_used_todos_is_still_ok(tmp_path, monkeypatch, client):
    tdb.wire(monkeypatch, tmp_path)
    tdb.make_db(str(tmp_path))
    r = client(_live()).get("/api/harness/todo_list", query_string={"sid": SID})
    assert (r.status_code, r.get_json()["items"]) == (200, [])


@pytest.mark.parametrize("sid", ["", "   ", "sid-not-in-memory"])
def test_an_unknown_session_is_404(tmp_path, monkeypatch, client, sid):
    """没给会话号、或者后端里现在没有这一条：404 加一句原因。不读库，也不替它建会话。"""
    _db_with_list(tmp_path, monkeypatch)
    _no_process(monkeypatch)
    r = client(_live()).get("/api/harness/todo_list", query_string={"sid": sid})
    assert r.status_code == 404
    assert r.get_json() == {"ok": False, "err": "会话不存在"}
    from src.harness import consts as CN
    assert sid.strip() not in CN._sessions, "问了不在的会话，后端不替它建对象"


def test_the_detectors_go_red_on_a_bad_answer(tmp_path, monkeypatch, client):
    """对照：上面几条的断言认得出坏答案。读源少给一条、或者把顺序倒过来，接口就原样给错
    （它不加工，所以读源对不对在这里看得见）；进程桩一被调用就炸。"""
    _db_with_list(tmp_path, monkeypatch)
    _no_process(monkeypatch)
    c = client(_live())
    url = "/api/harness/todo_list"
    assert c.get(url, query_string={"sid": SID}).get_json()["items"] == _items(LIST)
    real = zs._read
    monkeypatch.setattr(zs, "_read", lambda p, q: real(p, q)[:1])
    assert c.get(url, query_string={"sid": SID}).get_json()["items"] != _items(LIST), "少给一条要比得出"
    monkeypatch.setattr(zs, "_read", lambda p, q: list(reversed(real(p, q))))
    assert c.get(url, query_string={"sid": SID}).get_json()["items"] != _items(LIST), "顺序倒了要比得出"
    with pytest.raises(AssertionError):
        subprocess.Popen([sys.executable, "-c", "pass"])      # 走不到真起进程：桩先炸
