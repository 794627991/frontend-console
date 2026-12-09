# -*- coding: utf-8 -*-
"""Agent Teams 任务板的落盘：读、原子写、损坏隔离、落盘未确认。

存储约定：一个 Lead 一块板，<数据目录>/team/<Lead 会话 sid>.json，整板全量重写，
不做内存缓存。这里把目录指到 pytest 的临时目录（测试身份下落在工程内 .temp），
不碰真实数据目录。
"""
import json
import os
import sys
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.harness.team import store as S    # noqa: E402
from src.harness.team import types as T    # noqa: E402
from src.harness.team import service as SV  # noqa: E402


@pytest.fixture
def td(tmp_path, monkeypatch):
    d = str(tmp_path / "team")
    monkeypatch.setattr(S, "board_dir", lambda: d)
    return d


def _read(root):
    with open(os.path.join(S.board_dir(), root + ".json"), "rb") as f:
        return json.loads(f.read().decode("utf-8"))


def _write_raw(root, text):
    os.makedirs(S.board_dir(), exist_ok=True)
    with open(os.path.join(S.board_dir(), root + ".json"), "w", encoding="utf-8") as f:
        f.write(text)


class _FakeSt:
    """save 的替身底座：replace_retry 按测试意愿失败。"""
    REPLACE_WAIT = 0.0

    def __init__(self, fail=False):
        self.fail = fail
        self.calls = 0

    def replace_retry(self, src, dst, budget=None):
        self.calls += 1
        if self.fail:
            raise PermissionError("被占用（测试替身）")
        import os as _o
        _o.replace(src, dst)


LEAD = {"sid": "root1", "lead": True}


# ---- 读 ----

def test_missing_file_is_an_empty_board_and_not_written(td):
    b = S.load("root1")
    assert b == T.new_board("root1")
    assert not os.path.exists(td), "只读不该把空板落盘"


def test_transact_persists_and_reload_sees_it(td):
    SV.create("root1", LEAD, "任务一", "说明")
    again = S.load("root1")
    assert [t["id"] for t in again["tasks"]] == ["task-1"]
    assert again["rev"] == 1 and again["seq"] == 1 and again["next_task_number"] == 2
    # 没有内存缓存：盘上那份就是全部状态，另一个「进程」直接读盘一样看得到
    on_disk = _read("root1")
    assert on_disk["tasks"][0]["subject"] == "任务一"
    assert "harness_ask" not in S.board_dir()


def test_bom_encoded_file_is_accepted(td):
    SV.create("root1", LEAD, "任务一", "说明")
    p = os.path.join(td, "root1.json")
    with open(p, "rb") as f:
        raw = f.read()
    with open(p, "wb") as f:
        f.write(b"\xef\xbb\xbf" + raw)
    assert len(S.load("root1")["tasks"]) == 1


# ---- 损坏：读只报告，写才恢复 ----

def _bad_files(td):
    return sorted(n for n in os.listdir(td) if ".json.bad-" in n)


def _files(d):
    """目录里每个文件的名字与字节内容。断言「没被动过」之前它自己先被验过
    （test_files_helper_notices_a_change）：分不出变化的话，那些断言都是空话。"""
    out = {}
    for dp, _dn, fn in os.walk(d):
        for n in fn:
            p = os.path.join(dp, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, d)] = f.read()
    return out


def test_files_helper_notices_a_change(td):
    """比对函数自检：没动要报相同；改一个字节、多一个文件都要报不同。"""
    _write_raw("root1", "甲")
    a = _files(td)
    assert _files(td) == a, "没动的时候要报相同"
    _write_raw("root1", "乙")
    b = _files(td)
    assert b != a, "内容变了要报不同"
    with open(os.path.join(td, "extra.json"), "w", encoding="utf-8") as f:
        f.write("{}")
    assert _files(td) != b, "多出文件要报不同"


def test_corrupt_json_reads_as_a_rebuilt_board_and_touches_nothing(td):
    """读路径不写盘：坏件原样在、不留 .bad-、不写空板；读到的是重建的空板。"""
    SV.create("root1", LEAD, "任务一", "说明")
    _write_raw("root1", "{这不是 JSON")
    before = _files(td)
    b = S.load("root1")
    assert b["tasks"] == [] and b["members"] == []
    kinds = [e["kind"] for e in b["events"]]
    assert kinds == ["corrupt"], kinds
    assert b["root_sid"] == "root1" and b["rev"] == 0
    assert _files(td) == before, "读一次不该动盘上的任何文件"
    assert _bad_files(td) == [] and os.listdir(td) == ["root1.json"]


def test_reading_a_corrupt_board_twice_gives_the_same_board(td, caplog):
    """面板两秒一轮：同一块坏板读多少次都是同一块重建板，「坏了」只报一次日志。"""
    _write_raw("root1", "坏件")
    with caplog.at_level("ERROR", logger=S.log.name):
        a, b = S.load("root1"), S.load("root1")
    assert a == b and a["events"][0]["kind"] == "corrupt"
    assert len([r for r in caplog.records if r.levelname == "ERROR"]) == 1, "同一块坏板不刷屏"
    assert _files(td) == {"root1.json": "坏件".encode("utf-8")}, "读两次也不许动盘"


def test_corrupt_file_is_quarantined_only_when_someone_writes(td):
    """坏件的改名留档与重写发生在写路径（锁内），读多少次都不发生。"""
    SV.create("root1", LEAD, "任务一", "说明")
    _write_raw("root1", "{这不是 JSON")
    S.load("root1")
    assert _bad_files(td) == [], "读过之后还不许留档"
    SV.create("root1", LEAD, "任务二", "说明")
    bad = _bad_files(td)
    assert len(bad) == 1, "坏件要留档"
    with open(os.path.join(td, bad[0]), "rb") as f:
        assert "这不是" in f.read().decode("utf-8", "replace"), "留档的应当是原来的坏文件"
    b = S.load("root1")
    assert [e["kind"] for e in b["events"]] == ["corrupt", "create"], "从空板起步，先记损坏"
    assert [t["id"] for t in b["tasks"]] == ["task-1"], "编号重新来"


def test_second_corruption_does_not_overwrite_the_first_quarantine(td):
    """两次坏件都要留得住：同一秒内连坏两次，留档不互相覆盖。"""
    _write_raw("root1", "坏件一")
    SV.create("root1", LEAD, "任务一", "说明")
    _write_raw("root1", "坏件二")
    SV.create("root1", LEAD, "任务二", "说明")
    bad = _bad_files(td)
    assert len(bad) == 2, bad
    bodies = []
    for n in bad:
        with open(os.path.join(td, n), "rb") as f:
            bodies.append(f.read().decode("utf-8"))
    assert sorted(bodies) == sorted(["坏件一", "坏件二"])


def _write_bytes(root, data):
    os.makedirs(S.board_dir(), exist_ok=True)
    with open(os.path.join(S.board_dir(), root + ".json"), "wb") as f:
        f.write(data)


def test_a_board_that_is_not_utf8_is_corrupt_not_a_crash(td):
    """文件在、字节读得出来、但不是 UTF-8：确定是坏件，照损坏处理（读返回重建板、不动
    盘；写才隔离留档）。解码错误不是 OSError——当 IO 错误往上抛的话，面板直接 500、
    板上任何改动都做不成，坏件也不留档。"""
    raw = b'{"tasks": "\xff\xfe\xfa"}'
    _write_bytes("root1", raw)
    before = _files(td)
    b = S.load("root1")
    assert b["tasks"] == [] and b["events"][0]["kind"] == "corrupt"
    assert "UTF-8" in b["events"][0]["text"]
    assert _files(td) == before, "读一次不该动盘上的任何文件"
    SV.create("root1", LEAD, "任务一", "说明")
    bad = _bad_files(td)
    assert len(bad) == 1, bad
    assert _files(td)[bad[0]] == raw, "留档的是原来那串字节"
    assert [e["kind"] for e in S.load("root1")["events"]] == ["corrupt", "create"]


def test_the_corruption_is_on_disk_even_if_the_change_fails(td):
    """坏板恢复的那一次改动没成（fn 校验不过抛错）：坏件已经改名、日志已经记了，
    「坏过」这条流水也要已经落盘——否则之后读到的是一块从没坏过的空板。"""
    SV.create("root1", LEAD, "任务一", "说明")
    _write_raw("root1", "{这不是 JSON")
    with pytest.raises(T.TeamError) as ei:
        SV.create("root1", LEAD, "任务一", "说明", archetype="没有这个原型")
    assert ei.value.code == "TEAM_INVALID_ARGUMENT", "是参数没过，不是落盘问题"
    assert len(_bad_files(td)) == 1, "坏件照样留档"
    b = S.load("root1")
    assert b["tasks"] == [] and [e["kind"] for e in b["events"]] == ["corrupt"]
    # 板已经恢复：下一次改动照常，不会再隔离一次
    SV.create("root1", LEAD, "任务二", "说明")
    assert len(_bad_files(td)) == 1
    assert [e["kind"] for e in S.load("root1")["events"]] == ["corrupt", "create"]


def test_discarding_a_corrupt_board_keeps_it_as_evidence(td):
    """删负责人的板：盘上是坏件时先改名留档再删（读路径不隔离，坏件平时一直原样在盘上）。"""
    raw = b"{\xff\xfd"
    _write_bytes("root1", raw)
    assert S.discard("root1") is True
    assert not S.exists("root1")
    bad = _bad_files(td)
    assert len(bad) == 1 and _files(td)[bad[0]] == raw, "坏件原样留档"
    # 好板不留档；文件不在照样算处理过；不像会话标识的名字照拒
    SV.create("root2", {"sid": "root2", "lead": True}, "任务一", "说明")
    assert S.discard("root2") is True and len(_bad_files(td)) == 1
    assert S.discard("root2") is False
    with pytest.raises(T.TeamError):
        S.discard("..\\config")


@pytest.mark.parametrize("mutate", [
    lambda b: b.update(version=99),
    lambda b: b.update(next_task_number=1),                      # 没越过已有编号
    lambda b: b.update(rev=-1),
    lambda b: b["tasks"][0].update(revision=0),
    lambda b: b["tasks"][0].update(status="done-ish"),
    lambda b: b["tasks"][0].update(owner=5),
    lambda b: b["tasks"][0].update(blocked_by="task-1"),
    lambda b: b["tasks"][0].update(blocked_by=["task-9"]),        # 依赖不存在
    lambda b: b["members"].append({"name": "a", "sid": ""}),
    lambda b: b["tasks"].append(dict(b["tasks"][0])),             # 任务 id 重复
    lambda b: b["members"].extend([{"name": "a", "sid": "m1"},    # 成员重名
                                   {"name": "a", "sid": "m2"}]),
    lambda b: b["members"].extend([{"name": "a", "sid": "m1"},    # 成员的会话 sid 重复
                                   {"name": "b", "sid": "m1"}]),
    lambda b: b["events"].append({"seq": b["events"][0]["seq"]}),  # 流水的 seq 不递增
    lambda b: b["events"].append("不成形"),                        # 流水不成形
])
def test_structurally_bad_board_is_quarantined(td, mutate):
    SV.create("root1", LEAD, "任务一", "说明")
    b = _read("root1")
    mutate(b)
    _write_raw("root1", json.dumps(b, ensure_ascii=False))
    loaded = S.load("root1")
    assert loaded["tasks"] == [], "带错账的板不能原样读回"
    assert loaded["events"][0]["kind"] == "corrupt"
    SV.create("root1", LEAD, "任务二", "说明")
    assert len(_bad_files(td)) == 1, "坏件要留档"


def test_clearing_the_journal_is_not_corruption(td):
    """流水只是历史：被清空不算损坏，任务照常读回、不留坏件。"""
    SV.create("root1", LEAD, "任务一", "说明")
    b = _read("root1")
    b["events"].clear()
    _write_raw("root1", json.dumps(b, ensure_ascii=False))
    loaded = S.load("root1")
    assert [t["id"] for t in loaded["tasks"]] == ["task-1"]
    assert [n for n in os.listdir(td)] == ["root1.json"]


def test_dependency_cycle_on_disk_is_quarantined(td):
    b = T.new_board("root1")
    b["tasks"] = [T.new_task("task-1", "a", "d", ["task-2"], [], None, 1),
                  T.new_task("task-2", "a", "d", ["task-1"], [], None, 1)]
    b["next_task_number"] = 3
    _write_raw("root1", json.dumps(b))
    loaded = S.load("root1")
    assert loaded["tasks"] == []
    assert "成环" in loaded["events"][0]["text"]


def test_board_of_another_root_is_quarantined(td):
    """文件名与板里的 root_sid 对不上：认错板的后果是把账记到别人头上，按损坏处理。"""
    SV.create("root1", LEAD, "任务一", "说明")
    _write_raw("root2", json.dumps(_read("root1")))
    loaded = S.load("root2")
    assert loaded["root_sid"] == "root2" and loaded["tasks"] == []
    assert loaded["events"][0]["kind"] == "corrupt"


def test_good_board_survives_repeated_loads(td):
    """对照：合法的板反复读多少次都不会被当成坏件隔离。"""
    SV.create("root1", LEAD, "任务一", "说明")
    SV.create("root1", LEAD, "任务二", "说明", blocked_by=["task-1"])
    for _ in range(3):
        assert len(S.load("root1")["tasks"]) == 2
    assert [n for n in os.listdir(td)] == ["root1.json"]


# ---- 板名只认会话 sid 的样子 ----

@pytest.mark.parametrize("bad", ["", None, ".", "..", "../config", "..\\config", "a/b", "a\\b",
                                 "C:\\Users\\someone\\.claude\\settings", "\\\\host\\share\\x",
                                 "root1.json", "a b", "a\tb", "x" * 65, "root1\x00",
                                 "root1\n", "\nroot1", "root1\r\n", "x" * 64 + "\n"])
def test_board_name_rejects_anything_that_is_not_a_session_id(td, bad):
    """板名会进文件路径：只许会话 sid 的样子（字母数字加 _ -）。带分隔符、盘符、..
    的一律 TEAM_INVALID_ARGUMENT，盘上不留任何东西。结尾的换行也算不合法：正则的 $
    在末尾换行之前同样成立，白名单要写 \\Z 才挡得住。"""
    for call in (S.board_path, S.exists, S.load, S.remove, S.discard):
        with pytest.raises(T.TeamError) as ei:
            call(bad)
        assert ei.value.code == "TEAM_INVALID_ARGUMENT", (call.__name__, bad)
    assert not os.path.exists(td), "被拒的名字不许留下任何文件"


@pytest.mark.parametrize("ok", ["root1", "0f3a9c" * 5 + "b1", "a", "A_b-c", "x" * 64])
def test_board_name_accepts_session_ids_and_stays_inside_the_team_dir(td, ok):
    """对照：会话 sid（uuid4().hex）与测试里的假名都放行，得到的路径一定在 team/ 里。"""
    p = S.board_path(ok)
    assert os.path.dirname(p) == td and os.path.basename(p) == ok + ".json"


# ---- 读不出来的几种情形 ----

def test_unreadable_board_is_store_io_not_an_empty_board(td, monkeypatch):
    """读不出来（权限、占用）既不是「没有板」也不是「坏板」：抛 TEAM_STORE_IO，
    不重建、不写盘——当它没有板的话，下一次写就把读不出来的那份覆盖了。"""
    SV.create("root1", LEAD, "任务一", "说明")
    before = _files(td)
    real_open = open

    def _no_read(p, *a, **kw):
        if os.path.basename(str(p)) == "root1.json":
            raise PermissionError("被占用（测试替身）")
        return real_open(p, *a, **kw)

    with monkeypatch.context() as m:
        m.setattr(S, "open", _no_read, raising=False)
        m.setattr(S, "_READ_WAIT", 0)          # 真被占用：不等，直接看结果
        for call in (lambda: S.load("root1"), lambda: SV.create("root1", LEAD, "任务二", "说明")):
            with pytest.raises(T.TeamError) as ei:
                call()
            assert ei.value.code == "TEAM_STORE_IO"
    assert _files(td) == before and _bad_files(td) == [], "读不出来时不许动盘"


def test_a_board_that_is_held_for_a_moment_is_read_after_a_short_wait(td, monkeypatch):
    """写方刚把新板换上来、别的程序正扫着它：读方等一下再读，不白报一个「读不出来」。"""
    SV.create("root1", LEAD, "任务一", "说明")
    before = _files(td)
    real_open, waits, held = open, [], {"n": 2}

    def _held(p, *a, **kw):
        if os.path.basename(str(p)) == "root1.json" and held["n"] > 0:
            held["n"] -= 1
            raise PermissionError("被占用（测试替身）")
        return real_open(p, *a, **kw)
    monkeypatch.setattr(S, "open", _held, raising=False)
    monkeypatch.setattr(S, "_sleep", lambda s: waits.append(s))
    assert [t["id"] for t in S.load("root1")["tasks"]] == ["task-1"]
    assert waits == [S._READ_WAIT, S._READ_WAIT * 2], "等两次、一次比一次长"
    assert _files(td) == before and _bad_files(td) == [], "只读：不动盘"
    held["n"] = 99
    with pytest.raises(T.TeamError) as ei:
        S.load("root1")
    assert ei.value.code == "TEAM_STORE_IO" and len(waits) == 2 + S._READ_TRIES - 1, \
        "一直被占着：等满了照旧如实报读不出来"
    assert max(waits) <= 0.08


class _FailOnce(_FakeSt):
    """第一次换名失败（坏件被占用着改名不成），之后照常——隔离失败、写回成功。"""

    def replace_retry(self, src, dst, budget=None):
        if self.calls == 0:
            self.calls += 1
            raise PermissionError("坏件被占用（测试替身）")
        return _FakeSt.replace_retry(self, src, dst, budget)


def test_quarantine_failure_does_not_stop_the_write(td, monkeypatch):
    SV.create("root1", LEAD, "任务一", "说明")
    _write_raw("root1", "坏件")
    fake = _FailOnce()
    with monkeypatch.context() as m:
        m.setattr(S, "_st", fake)
        SV.create("root1", LEAD, "任务二", "说明")
    # 三次换名：隔离（失败）、把带损坏流水的重建板先落盘、再写这次改动
    assert fake.calls == 3 and _bad_files(td) == [], "坏件没留成档"
    b = S.load("root1")
    assert [t["id"] for t in b["tasks"]] == ["task-1"], "坏件被新板盖掉，账从空板起步"
    assert [e["kind"] for e in b["events"]] == ["corrupt", "create"]


# ---- 落盘未确认 ----

def test_save_failure_raises_unconfirmed_and_leaves_old_file(td, monkeypatch):
    SV.create("root1", LEAD, "任务一", "说明")
    fake = _FakeSt(fail=True)
    # 用 context 而不是事后 undo：夹具的目录重定向挂在同一个 monkeypatch 上，
    # undo 会把它一并撤掉，之后的写入就绕开了这里指定的临时目录
    with monkeypatch.context() as m:
        m.setattr(S, "_st", fake)
        with pytest.raises(T.TeamError) as ei:
            SV.create("root1", LEAD, "任务二", "说明")
    assert ei.value.code == "TEAM_TASK_PERSISTENCE_UNCONFIRMED"
    assert "重试前先读" in ei.value.message
    assert fake.calls == 1, "带了等待上界的换名只调一次（替身直接抛，不再重试）"
    assert [t["id"] for t in _read("root1")["tasks"]] == ["task-1"], "盘上仍是改动前的内容"
    assert [n for n in os.listdir(td)] == ["root1.json"], "半截的 tmp 文件要清掉"
    # 重试是安全的：没有留在内存里的半截状态
    SV.create("root1", LEAD, "任务二", "说明")
    assert [t["id"] for t in _read("root1")["tasks"]] == ["task-1", "task-2"]


def test_failed_transact_does_not_advance_the_visible_board(td, monkeypatch):
    """落盘失败的那次改动对外不可见：下次读到的还是旧板，编号不会被吃掉。"""
    SV.create("root1", LEAD, "任务一", "说明")
    with monkeypatch.context() as m:
        m.setattr(S, "_st", _FakeSt(fail=True))
        with pytest.raises(T.TeamError):
            SV.create("root1", LEAD, "任务二", "说明")
    assert S.load("root1")["next_task_number"] == 2
    assert SV.overview("root1")["summary"]["total"] == 1


# ---- 锁与清理 ----

def test_locks_are_per_root_and_reused(td):
    assert S._lock_for("a") is S._lock_for("a")
    assert S._lock_for("a") is not S._lock_for("b")
    S.forget("a")
    assert S._lock_for("a") is not None and S._lock_for("a") is S._lock_for("a")


def test_concurrent_transactions_serialize_and_keep_every_task(td):
    """16 个线程各建一条任务：每一条都要落盘，编号不重复、不丢。"""
    errs = []

    def work(i):
        try:
            SV.create("root1", LEAD, "任务 %d" % i, "说明")
        except Exception as e:        # pragma: no cover - 失败信息带回主线程
            errs.append(e)

    ts = [threading.Thread(target=work, args=(i,)) for i in range(16)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert errs == []
    ids = sorted((t["id"] for t in S.load("root1")["tasks"]), key=T.task_number)
    assert ids == ["task-%d" % i for i in range(1, 17)]


def test_remove_deletes_board_and_forgets_lock(td):
    SV.create("root1", LEAD, "任务一", "说明")
    assert S.exists("root1")
    assert S.remove("root1") is True
    assert not S.exists("root1")
    assert S.remove("root1") is False, "文件不在也算处理过"
    with open(os.path.join(td, "config.json"), "w", encoding="utf-8") as f:
        f.write('{"theme": "dark"}')
    with pytest.raises(T.TeamError):
        S.remove("..\\config")
    with open(os.path.join(td, "config.json"), "r", encoding="utf-8") as f:
        assert f.read() == '{"theme": "dark"}', "删板不许删到板目录外面的文件"
    os.remove(os.path.join(td, "config.json"))
    SV.create("root2", {"sid": "root2", "lead": True}, "x", "y")


def test_events_ring_keeps_only_recent(td):
    for i in range(T.EVENTS_MAX + 30):
        SV.create("root1", LEAD, "任务 %d" % i, "说明")
    b = S.load("root1")
    assert len(b["events"]) == T.EVENTS_MAX
    seqs = [e["seq"] for e in b["events"]]
    assert seqs == sorted(seqs) and seqs[-1] == b["seq"]
    assert seqs[0] == b["seq"] - T.EVENTS_MAX + 1


# ---- 输入归一 ----

@pytest.mark.parametrize("bad", ["", "  ", "/etc/passwd", "D:/x", "C:\\x", "~/a", "../a", "a/../b", "./"])
def test_bad_write_scope_is_rejected(bad):
    with pytest.raises(T.TeamError) as ei:
        T.clean_scope(bad)
    assert ei.value.code == "TEAM_INVALID_WRITE_SCOPE"


def test_write_scope_is_normalized_and_deduped():
    assert T.clean_scope("src\\harness\\x.py") == "src/harness/x.py"
    assert T.clean_scope(" ./src/a/ ") == "src/a"
    assert T.clean_scopes(["src/a", "src/a", "src\\a", "b"]) == ["src/a", "b"]
    assert T.clean_scopes(None) == []
    with pytest.raises(T.TeamError) as ei:
        T.clean_scopes("src/a")
    assert ei.value.code == "TEAM_INVALID_ARGUMENT"


@pytest.mark.parametrize("name", ["lead", "LEAD", "", "a b", "x" * 41, "a\tb", "a/b", "a.b", "名字!"])
def test_bad_member_names_are_rejected(name):
    with pytest.raises(T.TeamError):
        T.clean_name(name)


def test_good_member_names():
    assert T.clean_name("reviewer#1") == "reviewer#1"
    assert T.clean_name("探查-甲_1") == "探查-甲_1"
    assert T.clean_name("x" * T.NAME_MAX) == "x" * T.NAME_MAX
    assert T.clean_name("  reviewer#2 \n") == "reviewer#2", "首尾空白修剪掉"


def test_task_number_shape():
    assert T.task_number("task-12") == 12
    for bad in ("task-0", "task-01", "task-", "12", " task-1 ", None):
        assert T.task_number(bad) is None, bad
