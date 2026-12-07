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


# ---- 损坏隔离 ----

def test_corrupt_json_is_quarantined_and_board_restarts_empty(td):
    SV.create("root1", LEAD, "任务一", "说明")
    _write_raw("root1", "{这不是 JSON")
    b = S.load("root1")
    assert b["tasks"] == [] and b["members"] == []
    kinds = [e["kind"] for e in b["events"]]
    assert kinds == ["corrupt"], kinds
    bad = [n for n in os.listdir(td) if n.startswith("root1.json.bad-")]
    assert len(bad) == 1, "坏件要留档"
    with open(os.path.join(td, bad[0]), "rb") as f:
        assert "这不是" in f.read().decode("utf-8", "replace"), "留档的应当是原来的坏文件"


def test_second_corruption_does_not_overwrite_the_first_quarantine(td):
    """两次坏件都要留得住：同一次测试里连坏两次（同一秒内），留档不互相覆盖。"""
    _write_raw("root1", "坏件一")
    S.load("root1")
    _write_raw("root1", "坏件二")
    S.load("root1")
    bad = sorted(n for n in os.listdir(td) if n.startswith("root1.json.bad-"))
    assert len(bad) == 2, bad
    bodies = []
    for n in bad:
        with open(os.path.join(td, n), "rb") as f:
            bodies.append(f.read().decode("utf-8"))
    assert sorted(bodies) == sorted(["坏件一", "坏件二"])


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
])
def test_structurally_bad_board_is_quarantined(td, mutate):
    SV.create("root1", LEAD, "任务一", "说明")
    b = _read("root1")
    mutate(b)
    _write_raw("root1", json.dumps(b, ensure_ascii=False))
    loaded = S.load("root1")
    assert loaded["tasks"] == [], "带错账的板不能原样读回"
    assert loaded["events"][0]["kind"] == "corrupt"
    assert any(n.startswith("root1.json.bad-") for n in os.listdir(td)), "坏件要留档"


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
    assert S.all_roots() == []
    SV.create("root2", {"sid": "root2", "lead": True}, "x", "y")
    assert S.all_roots() == ["root2"]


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
