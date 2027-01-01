# -*- coding: utf-8 -*-
"""容量卡速度块的数据：zcode_store.request_stats 与 GET /api/harness/request_stats。

速度读的是基座自己记在会话库 model_usage 里的请求级计时（每个请求的首字时刻、结束时刻、输出数），
不依赖流式帧什么时候到。库在测试沙箱里手搭：tests/helpers/zcode_testdb 建的 model_usage 只有六列，
正好是「计时列不全」的形态；要数据的用例照基座的建表语句把这张表换齐。钉住：
  · 窗口是首字到结束；均速 = 最近 N 条可信请求的 Σ输出 ÷ Σ窗口（不是逐条速度再平均）
  · 只认这条会话自己的、正常完成的、主回合的请求
  · 解码窗口太短的请求不评速度，但首字延迟仍取最近一条请求的
  · 读不到（没起过基座、没会话号、列不全、库坏了）返回 None，不抛
  · 接口：会话在就给（读不到各项为空），会话不在 404；一次进程都不拉
"""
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
from tests.helpers import zcode_testdb as tdb        # noqa: E402

SID, SESS, T0 = tdb.SID, tdb.SESS, tdb.T0
CHILD = "sess_child-0000-4000-8000-000000000001"

# 基座会话库里 model_usage 的建表语句（照 vendor 里基座的 schema 抄，只留读源要用的列；列名不动）
USAGE_DDL = """
drop table if exists model_usage;
create table model_usage (
  id text primary key,
  session_id text not null,
  query_source text not null,
  status text not null check(status in ('running', 'completed', 'error', 'cancelled')),
  started_at integer not null,
  first_token_at integer,
  completed_at integer,
  time_to_first_token_ms integer,
  output_tokens integer not null default 0
);
"""


def _req(started, first, done, out, ttft, sess=SESS, status="completed", source="main_turn"):
    """一条请求行：时刻是 epoch 毫秒，ttft 是基座自己记的首字延迟。"""
    return {"session_id": sess, "query_source": source, "status": status, "started_at": started,
            "first_token_at": first, "completed_at": done, "time_to_first_token_ms": ttft, "output_tokens": out}


# 三条正常完成的请求，一条比一条慢：窗口依次是 4 秒 / 5 秒 / 3 秒，速度依次是 100 / 60 / 50——
# 均速是 Σ输出 ÷ Σ窗口 = 850 ÷ 12 秒，不是三个速度的平均
SLOW = _req(T0 + 1000, T0 + 2000, T0 + 6000, 400, 1000)
MID = _req(T0 + 10000, T0 + 11000, T0 + 16000, 300, 1000)
LAST = _req(T0 + 20000, T0 + 22000, T0 + 25000, 150, 2000)
THREE = [SLOW, MID, LAST]
# 比这三条都新、但解码窗口只有 300 毫秒的请求：按窗口算有 3000，太短评不出速度，不许把均速带飞
SHORT = _req(T0 + 30000, T0 + 30500, T0 + 30800, 900, 300)


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    """本文件写盘（沙箱里搭库），路由那几条还读状态目录：先过隔离闸门。"""


def _fill(con, rows):
    """按表里实际有的列插请求行（有的用例会去掉一列），行里多出来的键不插。"""
    keys = [r[1] for r in con.execute("pragma table_info(model_usage)") if r[1] != "id"]
    for i, row in enumerate(rows):
        ks = [k for k in keys if k in row]
        con.execute("insert into model_usage (id, %s) values (%s)" % (", ".join(ks), ", ".join("?" * (len(ks) + 1))),
                    ["u%d" % i] + [row[k] for k in ks])


def _db(tmp_path, monkeypatch, rows, ddl=USAGE_DDL):
    """建库、换上 model_usage 表、灌请求行。rows 为空就是一张空表。返回库文件路径。"""
    tdb.wire(monkeypatch, tmp_path)
    p = tdb.make_db(str(tmp_path))
    con = sqlite3.connect(p)
    try:
        con.executescript(ddl)
        _fill(con, rows)
        con.commit()
    finally:
        con.close()
    return p


def _three(tmp_path, monkeypatch, extra=(), **kw):
    return _db(tmp_path, monkeypatch, THREE + list(extra), **kw)


def _expect(recent=None, avg=None, n=0, ttft=None):
    return {"recent_tps": recent, "avg_tps": avg, "avg_n": n, "ttft_ms": ttft}


# ---------------------------------------------------------------- 读源

def test_speed_is_output_over_the_decode_window(tmp_path, monkeypatch):
    """最近一条可信请求的速度单独给；均速是 Σ输出 ÷ Σ窗口（70.8，不是三个速度的平均 70.0），
    avg_n 是参与的那几条；首字延迟取最近一条请求的。四个字段，多一个少一个都算错。"""
    _three(tmp_path, monkeypatch)
    got = zs.request_stats(SID, SESS)
    assert got == _expect(recent=50.0, avg=70.8, n=3, ttft=2000)
    assert sorted(got) == ["avg_n", "avg_tps", "recent_tps", "ttft_ms"]


def test_a_request_with_a_short_decode_window_is_not_rated(tmp_path, monkeypatch):
    """解码窗口不足 500 毫秒的请求不评速度、也不进均速（它按窗口算有 3000）；它最新，所以首字延迟
    取它的。对照——同一个请求把窗口拉到刚好够长，它就成了「最近请求」并进均速。"""
    _three(tmp_path, monkeypatch, [SHORT])
    assert zs.request_stats(SID, SESS) == _expect(recent=50.0, avg=70.8, n=3, ttft=300)
    longer = dict(SHORT, completed_at=SHORT["first_token_at"] + 500, output_tokens=250)   # 250 ÷ 0.5 秒 = 500
    _three(tmp_path, monkeypatch, [longer])
    assert zs.request_stats(SID, SESS) == _expect(recent=500.0, avg=88.0, n=4, ttft=300)


def test_only_this_sessions_completed_main_turn_requests_count(tmp_path, monkeypatch):
    """别的会话号下的、出错的、取消的、还在跑的、子代理的、辅助来源的请求——每一条都快得离谱
    （5000），任何一条漏进来均速都会跳。挂在本会话号下的也按来源剔。"""
    def fast(**kw):
        return _req(T0 + 40000, T0 + 40100, T0 + 41100, 5000, 100, **kw)
    _three(tmp_path, monkeypatch, [
        fast(sess=CHILD), fast(status="error"), fast(status="cancelled"), fast(status="running"),
        fast(source="subagent"), fast(source="compact")])
    assert zs.request_stats(SID, SESS) == _expect(recent=50.0, avg=70.8, n=3, ttft=2000)
    _three(tmp_path, monkeypatch, [fast()])
    assert zs.request_stats(SID, SESS) == _expect(recent=5000.0, avg=450.0, n=4, ttft=100), \
        "对照：主回合的正常请求确实进得来"


def test_rows_without_output_or_without_times_are_skipped(tmp_path, monkeypatch):
    """输出是 0 的空响应、首字或结束时刻没记的请求：评不出速度，跳过，不让它们把均速的分母撑大。
    最新的一条没记首字延迟，所以这一项是空。对照——同样的时刻有了输出就进得来。"""
    _three(tmp_path, monkeypatch, [
        _req(T0 + 40000, T0 + 40100, T0 + 50100, 0, 100),
        _req(T0 + 41000, None, T0 + 51000, 5000, None),
        _req(T0 + 42000, T0 + 42100, None, 5000, None)])
    assert zs.request_stats(SID, SESS) == _expect(recent=50.0, avg=70.8, n=3, ttft=None)
    _three(tmp_path, monkeypatch, [_req(T0 + 40000, T0 + 40100, T0 + 50100, 5000, 100)])
    assert zs.request_stats(SID, SESS)["avg_n"] == 4


def test_the_average_looks_at_the_latest_requests_only(tmp_path, monkeypatch):
    """默认看最近 50 条：灌 60 条，最早的 10 条很快、最近的 50 条很慢——均速只认近 50 条。
    对照——同一次读把范围放到 60，快的那些就进来了。"""
    rows = [_req(T0 + i * 10000, T0 + i * 10000 + 500, T0 + i * 10000 + 1500, 1000, 500) for i in range(10)]
    rows += [_req(T0 + 100000 + i * 10000, T0 + 100000 + i * 10000 + 500,
                  T0 + 100000 + i * 10000 + 2500, 100, 500) for i in range(50)]    # 窗口 2 秒 = 50
    _db(tmp_path, monkeypatch, rows)
    assert zs.request_stats(SID, SESS) == _expect(recent=50.0, avg=50.0, n=50, ttft=500)
    assert zs.request_stats(SID, SESS, 60) == _expect(recent=50.0, avg=136.4, n=60, ttft=500)
    assert zs._SPEED_RECENT == 50, "接口不带范围，读源默认看多少条就是这一批的口径"


def test_second_grained_timestamps_are_understood(tmp_path, monkeypatch):
    """时刻按秒记（不是毫秒）的行也认：同三条请求按毫秒灌一份、按秒灌一份，读出来一样。"""
    _three(tmp_path, monkeypatch)
    ms = zs.request_stats(SID, SESS)

    def in_secs(r):
        return dict(r, **{k: r[k] / 1000.0 for k in ("started_at", "first_token_at", "completed_at")})
    _db(tmp_path, monkeypatch, [in_secs(r) for r in THREE])
    assert zs.request_stats(SID, SESS) == ms


def test_a_table_without_the_source_or_delay_column_still_rates(tmp_path, monkeypatch):
    """没有来源列的表：没有来源可剔，子代理来源的行挂在这条会话号下也照算（对照——有来源列的同一条
    被剔掉）。没有首字延迟列的表：这一项给空，速度照算。随包基座从建表起这两列都有，按有无分支只为防
    别的写法的库。"""
    sub = _req(T0 + 30000, T0 + 30500, T0 + 40500, 1000, 500, source="subagent")   # 窗口 10 秒 = 100
    _three(tmp_path, monkeypatch, [sub])
    assert zs.request_stats(SID, SESS) == _expect(recent=50.0, avg=70.8, n=3, ttft=2000)
    no_src = USAGE_DDL.replace("  query_source text not null,\n", "")
    _three(tmp_path, monkeypatch, [sub], ddl=no_src)
    assert zs.request_stats(SID, SESS) == _expect(recent=100.0, avg=84.1, n=4, ttft=500)
    no_tt = USAGE_DDL.replace("  time_to_first_token_ms integer,\n", "")
    _three(tmp_path, monkeypatch, ddl=no_tt)
    assert zs.request_stats(SID, SESS) == _expect(recent=50.0, avg=70.8, n=3, ttft=None)


def test_nothing_believable_reads_as_none(tmp_path, monkeypatch, caplog):
    """没有一条可信请求（表是空的）：速度与均速为空、参与条数是 0。库坏了：整份读不到，返回 None
    并记一条告警；上面的空结果不记——所以「返回 None」不是没走到。"""
    _db(tmp_path, monkeypatch, [])
    assert zs.request_stats(SID, SESS) == _expect()
    assert "读 ZCode 会话库失败" not in caplog.text
    p = _db(tmp_path, monkeypatch, THREE)
    with open(p, "wb") as f:
        f.write(b"SQLite format 3\x00 but then garbage" * 40)
    assert zs.request_stats(SID, SESS) is None
    assert caplog.text.count("读 ZCode 会话库失败") == 1


def test_a_table_without_the_timing_columns_reads_none(tmp_path, monkeypatch, caplog):
    """测试辅助建的 model_usage 只有六列（没有首字 / 结束时刻 / 输出数）：计时列不全就当读不到，
    返回 None、不去查（查了会报错记告警）。对照——同一个库文件把列补齐、灌上同样的行就读得出。"""
    tdb.wire(monkeypatch, tmp_path)
    p = tdb.make_db(str(tmp_path), usage=[("main_turn", T0, 10, SESS)])
    assert zs.request_stats(SID, SESS) is None
    assert "读 ZCode 会话库失败" not in caplog.text, "列不全不靠数据库报错来发现"
    con = sqlite3.connect(p)
    try:
        for col in ("first_token_at integer", "completed_at integer", "time_to_first_token_ms integer",
                    "output_tokens integer not null default 0"):
            con.execute("alter table model_usage add column " + col)
        con.execute("delete from model_usage")            # 辅助灌的那一行占了 u0 这个号
        _fill(con, THREE)
        con.commit()
    finally:
        con.close()
    assert zs.request_stats(SID, SESS) == _expect(recent=50.0, avg=70.8, n=3, ttft=2000)


def test_a_table_without_the_status_column_reads_none(tmp_path, monkeypatch, caplog):
    """有首字 / 结束时刻 / 输出数、唯独没有状态列的表：无从认「正常完成」，整份当读不到——
    不去查（查了会报错记告警）。"""
    no_status = USAGE_DDL.replace(
        "  status text not null check(status in ('running', 'completed', 'error', 'cancelled')),\n", "")
    _db(tmp_path, monkeypatch, THREE, ddl=no_status)
    assert zs.request_stats(SID, SESS) is None
    assert "读 ZCode 会话库失败" not in caplog.text, "缺列不靠数据库报错来发现"


def test_a_table_without_the_session_column_reads_none(tmp_path, monkeypatch, caplog):
    """没有会话号列的表：无从认「这条会话自己的请求」，整份当读不到——不去查（查了会报错记告警）。"""
    no_sess = USAGE_DDL.replace("  session_id text not null,\n", "")
    _db(tmp_path, monkeypatch, THREE, ddl=no_sess)
    assert zs.request_stats(SID, SESS) is None
    assert "读 ZCode 会话库失败" not in caplog.text, "缺列不靠数据库报错来发现"


def test_a_row_whose_output_is_not_a_number_is_skipped(tmp_path, monkeypatch, caplog):
    """输出数不是数值的行（库被别的东西写过）：只跳过这一行，其余照算——不让一行坏数据把整份读数
    变成空，与时刻列的坏值逐行跳过是同一个口径。"""
    bad = dict(LAST, output_tokens="abc")
    _db(tmp_path, monkeypatch, [SLOW, MID, bad])
    # 最新那条坏在输出数上：首字延迟照取（它看的是自己的列），速度落到下一条可信的
    assert zs.request_stats(SID, SESS) == _expect(recent=60.0, avg=77.8, n=2, ttft=2000)
    assert "读 ZCode 会话库失败" not in caplog.text, "坏行逐行跳过，不记告警"


def test_a_session_without_a_base_or_without_a_session_id_reads_none(tmp_path, monkeypatch):
    """会话目录里没有库（还没起过基座）、或者没有基座会话号：不去找别的库，直接读不到。"""
    tdb.wire(monkeypatch, tmp_path)
    assert zs.db_path(SID) is None, "前提：会话目录下没有库文件"
    assert zs.request_stats(SID, SESS) is None
    assert zs.request_stats("sid-not-there", SESS) is None
    _three(tmp_path, monkeypatch)
    assert zs.request_stats(SID, "") is None and zs.request_stats(SID, None) is None
    assert zs.request_stats(SID, SESS)["avg_n"] == 3, "对照：同一个库、给了会话号就读得出"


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
        app = Flask("test_request_stats")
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
        raise AssertionError("读请求级计时不许拉起进程：%r" % (a[:1],))
    monkeypatch.setattr(subprocess, "Popen", boom)


def test_the_route_gives_the_numbers_of_a_live_session(tmp_path, monkeypatch, client):
    _three(tmp_path, monkeypatch, [SHORT])
    _no_process(monkeypatch)
    r = client(_live()).get("/api/harness/request_stats", query_string={"sid": SID})
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "sid": SID, "recent_tps": 50.0, "avg_tps": 70.8,
                            "avg_n": 3, "ttft_ms": 300}


def test_the_route_gives_nulls_when_there_is_nothing_to_show(tmp_path, monkeypatch, client):
    """一条可信请求都没有（表是空的）：接口照样是 ok，几个数给空、条数给 0——界面照「没有的行不出」办。
    还没起过基座（读源整份读不到）也是同一份。"""
    _db(tmp_path, monkeypatch, [])
    nulls = {"ok": True, "sid": SID, "recent_tps": None, "avg_tps": None, "avg_n": 0, "ttft_ms": None}
    r = client(_live()).get("/api/harness/request_stats", query_string={"sid": SID})
    assert (r.status_code, r.get_json()) == (200, nulls)
    tdb.wire(monkeypatch, tmp_path / "elsewhere")
    assert zs.db_path(SID) is None, "前提：换到一个没有库的根"
    assert client(_live()).get("/api/harness/request_stats", query_string={"sid": SID}).get_json() == nulls


@pytest.mark.parametrize("sid", ["", "   ", "sid-not-in-memory"])
def test_an_unknown_session_is_404(tmp_path, monkeypatch, client, sid):
    """没给会话号、或者后端里现在没有这一条：404 加一句原因。不读库，也不替它建会话。"""
    _three(tmp_path, monkeypatch)
    _no_process(monkeypatch)
    r = client(_live()).get("/api/harness/request_stats", query_string={"sid": sid})
    assert r.status_code == 404
    assert r.get_json() == {"ok": False, "err": "会话不存在"}
    from src.harness import consts as CN
    assert sid.strip() not in CN._sessions, "问了不在的会话，后端不替它建对象"


def test_the_route_hands_out_the_reading_untouched(tmp_path, monkeypatch, client):
    """对照：路由不加工——读源给的数原样出去。把读源换坏（均速算大、多算了请求），接口应答跟着变。
    读源断言认不认得出坏答案，由读源那几条各自的对照钉，不在这里。进程桩一被调用就炸。"""
    _three(tmp_path, monkeypatch)
    _no_process(monkeypatch)
    c = client(_live())
    url = "/api/harness/request_stats"
    good = c.get(url, query_string={"sid": SID}).get_json()
    real = zs._read
    monkeypatch.setattr(zs, "_read", lambda p, q: dict(real(p, q), avg_tps=9999.0))
    assert c.get(url, query_string={"sid": SID}).get_json() != good, "均速算错要比得出"
    monkeypatch.setattr(zs, "_read", lambda p, q: dict(real(p, q), avg_n=99))
    assert c.get(url, query_string={"sid": SID}).get_json() != good, "多算了请求要比得出"
    with pytest.raises(AssertionError):
        subprocess.Popen([sys.executable, "-c", "pass"])      # 走不到真起进程：桩先炸
