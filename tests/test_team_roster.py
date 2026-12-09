# -*- coding: utf-8 -*-
"""团队编队（岗位表）：归一、启动选择的推导、存取。

编队由用户在界面上配，全局一份，存在 config.json 的顶层键里。这里钉住：

  · 默认编队四个岗位（审核 / 设计 / 执行 / 探查），没配的模型都跟负责人；执行默认
    只在点名时动，其余三个默认自动接
  · 归一：缺的触发方式按原型补、缺的 id 自动起；不合法的一律拒，消息里指明第几个岗位
  · 读出来就用的入口：没配过给默认、值坏了给默认、用户删光了是空
  · 成员用哪个方案与模型的推导顺序（点名岗位 → 同原型岗位 → 编队没规定）
  · 存取只动 team_roster 一个键；方案改名时同步编队里引用它的岗位

不起任何进程、不碰真实的 config.json（本文件用自己的那一份）。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import app_state as st                              # noqa: E402
from src.harness import claude_default as CD                 # noqa: E402
from src.harness.team import roster as R                     # noqa: E402
from src.harness.team import types as T                      # noqa: E402


@pytest.fixture(autouse=True)
def cfg(tmp_path, monkeypatch):
    """本文件用自己的 config.json，不读也不写别人的。"""
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(st, "CONFIG_FILE", str(path))
    return path


def _post(name, arch="worker", **kw):
    p = {"name": name, "archetype": arch}
    p.update(kw)
    return p


def _read(path):
    with open(str(path), encoding="utf-8-sig") as f:
        return json.load(f)


def _two_configured():
    """审核配了方案A的 m1；执行没配；另有一个也配了的审核岗排在后面。已归一。"""
    return R.clean_roster([_post("审核", "reviewer", id="rev", scheme="方案A", model="m1"),
                           _post("执行", "worker", id="wk"),
                           _post("安全审核", "reviewer", id="rev2", scheme="方案B", model="m2")])


# ================================================================ 默认编队

def test_the_default_roster_is_four_posts_that_follow_the_lead():
    posts = R.default_roster()
    assert [(p["name"], p["archetype"], p["trigger"]) for p in posts] == [
        ("审核", "reviewer", "task"), ("设计", "designer", "task"),
        ("执行", "worker", "named"), ("探查", "explorer", "task")]
    assert all(p["scheme"] == "" and p["model"] == "" and p["brief"] == "" for p in posts)
    assert [p["id"] for p in posts] == ["reviewer", "designer", "worker", "explorer"]


def test_the_default_roster_is_a_fresh_copy_every_time():
    R.default_roster()[0]["name"] = "改坏了"
    assert R.default_roster()[0]["name"] == "审核"


def test_the_default_roster_is_a_valid_roster():
    assert R.clean_roster({"posts": R.default_roster()}) == list(R.DEFAULT_POSTS)


# ================================================================ 归一

def test_missing_fields_are_filled_in_and_everything_is_trimmed():
    posts = R.clean_roster({"posts": [
        _post(" 审核 ", "reviewer", id=" rev ", brief="  看得细一点  "),
        _post("执行"), _post("执行二")]})
    assert posts == [
        {"id": "rev", "name": "审核", "archetype": "reviewer", "trigger": "task",
         "scheme": "", "model": "", "brief": "看得细一点"},
        {"id": "post-1", "name": "执行", "archetype": "worker", "trigger": "named",
         "scheme": "", "model": "", "brief": ""},
        {"id": "post-2", "name": "执行二", "archetype": "worker", "trigger": "named",
         "scheme": "", "model": "", "brief": ""}]


def test_a_given_trigger_wins_over_the_one_for_the_archetype():
    posts = R.clean_roster([_post("执行", trigger="task"), _post("审核", "reviewer", trigger="named")])
    assert [p["trigger"] for p in posts] == ["task", "named"]


def test_new_ids_skip_the_ones_already_taken():
    posts = R.clean_roster([_post("甲", id="post-1"), _post("乙"), _post("丙")])
    assert [p["id"] for p in posts] == ["post-1", "post-2", "post-3"]


def test_the_longest_accepted_values_pass():
    posts = R.clean_roster([_post("甲", scheme="s" * R.SCHEME_MAX, model="m" * R.MODEL_MAX,
                                  brief="长" * R.BRIEF_MAX)])
    assert posts[0]["scheme"] and posts[0]["model"] and len(posts[0]["brief"]) == R.BRIEF_MAX


@pytest.mark.parametrize("value, where", [
    ("不是对象", None),
    ({"posts": "不是列表"}, None),
    ({}, None),                                   # 有键但没有 posts：不是编队的形状
    ([_post("岗%d" % i) for i in range(R.POST_MAX + 1)], "岗位太多"),
    (["不是对象"], "第 1 个岗位"),
    ([{"archetype": "worker"}], "第 1 个岗位"),
    ([{"name": "甲"}], "第 1 个岗位没有原型"),       # 没给原型不是「按缺省补」，原型是必填
    ([{"name": "甲", "archetype": ""}], "第 1 个岗位没有原型"),
    ([_post("甲", "没有这个原型")], "第 1 个岗位"),
    ([_post("甲"), {"archetype": "worker"}], "第 2 个岗位"),
    ([_post("带 空格")], "第 1 个岗位"),
    ([_post("执行#1")], "第 1 个岗位"),
    ([_post("lead")], "第 1 个岗位"),
    ([_post("User")], "第 1 个岗位"),
    ([_post("甲"), _post("甲")], "第 2 个岗位"),
    ([_post("Rev"), _post("rev")], "第 2 个岗位"),
    ([_post("甲", model="m")], "第 1 个岗位"),
    ([_post("甲", scheme="s" * (R.SCHEME_MAX + 1))], "第 1 个岗位"),
    ([_post("甲", model="m" * (R.MODEL_MAX + 1))], "第 1 个岗位"),
    ([_post("甲", brief="长" * (R.BRIEF_MAX + 1))], "第 1 个岗位"),
    ([_post("甲", id="带 空格")], "第 1 个岗位"),
    ([_post("甲", id="x"), _post("乙", id="x")], "第 2 个岗位"),
    ([_post("甲", trigger="随时")], "第 1 个岗位"),
])
def test_an_unusable_roster_is_refused_and_says_which_post(value, where):
    with pytest.raises(T.TeamError) as e:
        R.clean_roster(value)
    assert e.value.code == "TEAM_ROSTER_INVALID", e.value.message
    if where:
        assert where in e.value.message, e.value.message


def test_an_empty_roster_is_allowed():
    assert R.clean_roster({"posts": []}) == [] and R.clean_roster([]) == []


def test_the_post_limit_counts_posts_not_distinct_names():
    """上限这一条要单独盯：名字各不相同的超长编队，别的检查都挑不出毛病，只能由上限拒。"""
    full = [_post("岗%d" % i) for i in range(R.POST_MAX)]
    assert len(R.clean_roster(full)) == R.POST_MAX, "刚好到上限是可以的"
    with pytest.raises(T.TeamError) as e:
        R.clean_roster(full + [_post("多出来的")])
    assert e.value.code == "TEAM_ROSTER_INVALID"
    assert "岗位太多" in e.value.message and str(R.POST_MAX) in e.value.message, e.value.message


def test_post_names_follow_the_member_name_rules():
    assert R.clean_post_name("审核") == "审核"
    for bad in ("带 空格", "lead", "user", "执行#1", ""):
        with pytest.raises(T.TeamError) as e:
            R.clean_post_name(bad)
        assert e.value.code == "TEAM_INVALID_ARGUMENT", bad


# ================================================================ 读出来就用

@pytest.mark.parametrize("value", [None, {"posts": "坏的"}, {"没有": "posts"}, [42]])
def test_roster_from_falls_back_to_the_default(value):
    assert R.roster_from(value) == list(R.DEFAULT_POSTS)


def test_roster_from_keeps_an_empty_roster_and_a_good_one():
    assert R.roster_from({"posts": []}) == []
    assert [p["name"] for p in R.roster_from([_post("甲"), _post("审核", "reviewer")])] == ["甲", "审核"]


# ================================================================ 找岗位

def test_posts_are_found_by_id_and_by_exact_name():
    posts = R.default_roster()
    assert R.post_by_id(posts, "worker")["name"] == "执行"
    assert R.post_by_id(posts, "没有") is None and R.post_by_id(posts, None) is None
    assert R.post_by_name(posts, " 审核 ")["id"] == "reviewer", "首尾的空白不算名字：模型给 owner 时常带上"
    assert R.post_by_name(posts, "审 核") is None and R.post_by_name(posts, "") is None


def test_post_names_are_matched_case_sensitively():
    """岗位名可以全是字母：按名找是精确匹配——「Rev」是岗位，「rev」「REV」都不是它
    （编队里不许有只差大小写的两个岗位，所以小写的那个要么是临时成员、要么是写错了）。"""
    posts = R.clean_roster([_post("Rev", "reviewer"), _post("执行", "worker")])
    assert R.post_by_name(posts, "Rev")["id"] == "post-1"
    assert R.post_by_name(posts, "rev") is None and R.post_by_name(posts, "REV") is None
    with pytest.raises(T.TeamError) as e:
        R.clean_roster([_post("Rev"), _post("rev")])
    assert "重名" in e.value.message


def test_reserved_names_are_all_the_post_names():
    assert R.reserved_names(R.default_roster()) == {"审核", "设计", "执行", "探查"}
    assert R.reserved_names([]) == set()


# ================================================================ 用哪个方案与模型

def test_launch_follows_the_named_post_first():
    posts = _two_configured()
    assert R.launch_choice(posts, "reviewer", post_id="rev") == ("方案A", "m1", "post", posts[0])
    # 排在前面那个同原型岗位配的是 m1：点名了 rev2 就用 rev2 的
    assert R.launch_choice(posts, "reviewer", post_id="rev2")[:3] == ("方案B", "m2", "post")


def test_a_named_post_that_is_not_configured_falls_through_to_its_archetype():
    """点名的是没配的岗位：按原型找配了的那个——只取方案与模型，来源是 archetype。"""
    posts = R.clean_roster([_post("审核", "reviewer", id="rev"),
                            _post("复审", "reviewer", id="rev2", scheme="方案B", model="m2")])
    assert R.launch_choice(posts, "reviewer", post_id="rev") == ("方案B", "m2", "archetype", posts[1])
    # 同原型也没有配的：编队没规定
    assert R.launch_choice(_two_configured(), "worker", post_id="wk") == ("", "", "", None)


def test_launch_takes_the_first_configured_post_of_the_archetype_in_roster_order():
    posts = _two_configured()
    assert R.launch_choice(posts, "reviewer")[2:] == ("archetype", posts[0])
    assert R.launch_choice(posts, "worker") == ("", "", "", None)
    assert R.launch_choice(posts, "没有这个原型") == ("", "", "", None)
    assert R.launch_choice([], "reviewer") == ("", "", "", None)


def test_a_post_with_only_a_scheme_means_that_schemes_default_model():
    posts = R.clean_roster([_post("审核", "reviewer", scheme="方案A")])
    assert R.launch_choice(posts, "reviewer")[:3] == ("方案A", "", "archetype")


# ================================================================ 给负责人的摘要与界面视图

def test_the_lead_summary_lists_every_post_with_its_model_and_trigger():
    text = R.lead_summary_text(_two_configured())
    assert text.split("\n") == [
        "- 审核（审核者）：方案A / m1 / 自动接任务",
        "- 执行（实施者）：跟负责人 / 点名才动",
        "- 安全审核（审核者）：方案B / m2 / 自动接任务"]
    assert R.lead_summary_text([]) == "（用户没有配岗位）"
    assert R.trigger_title("task") == "自动接任务" and R.trigger_title("named") == "点名才动"


def test_public_post_keeps_the_roster_fields_and_attaches_the_resolved_launch():
    post = _two_configured()[0]
    resolved = {"scheme": "方案A", "model": "m1", "ok": True, "why": ""}
    assert R.public_post(post, resolved) == dict(post, configured=True, resolved=resolved)
    plain = _two_configured()[1]
    assert R.public_post(plain) == dict(plain, configured=False)
    assert "resolved" not in R.public_post(plain)


# ================================================================ 存取

def test_reading_a_config_without_a_roster_gives_none_and_never_writes(cfg):
    assert CD._team_roster_raw() is None
    assert _read(cfg) == {}
    assert CD.TEAM_ROSTER_KEY == "team_roster"


def test_writing_touches_only_the_roster_key(cfg):
    def _seed(d):
        d["别的设置"] = 42
        d["harness_roles"] = {"subagent_model": "m"}
    assert st.cfg_commit(_seed)[0]
    CD._team_roster_write([_post("甲"), _post("审核", "reviewer")])
    d = _read(cfg)
    assert d["别的设置"] == 42 and d["harness_roles"] == {"subagent_model": "m"}
    assert [p["name"] for p in d[CD.TEAM_ROSTER_KEY]["posts"]] == ["甲", "审核"]
    assert len(CD._team_roster_raw()["posts"]) == 2


def test_a_broken_config_reads_as_no_roster(cfg):
    cfg.write_text("{不是 json", encoding="utf-8")
    assert CD._team_roster_raw() is None


def test_renaming_a_scheme_updates_the_posts_that_point_at_it(cfg):
    CD._team_roster_write([_post("审核", "reviewer", scheme="旧名", model="m1"),
                           _post("执行", "worker", scheme="别的"), _post("探查", "explorer")])
    assert CD._team_roster_rename_scheme("旧名", "新名") == 1
    posts = R.clean_roster(CD._team_roster_raw())
    assert [(p["scheme"], p["model"]) for p in posts] == [("新名", "m1"), ("别的", ""), ("", "")]


def test_renaming_a_scheme_nobody_uses_writes_nothing(cfg):
    CD._team_roster_write([_post("执行", "worker", scheme="别的")])
    before = cfg.read_text(encoding="utf-8")
    assert CD._team_roster_rename_scheme("旧名", "新名") == 0
    assert cfg.read_text(encoding="utf-8") == before


def test_renaming_with_no_roster_configured_writes_nothing(cfg):
    assert CD._team_roster_rename_scheme("旧名", "新名") == 0
    assert _read(cfg) == {}


def test_a_failed_write_raises_instead_of_staying_silent(cfg, monkeypatch):
    monkeypatch.setattr(st, "cfg_commit", lambda _mut: (False, "config.json 暂时不可读，本次未写入"))
    with pytest.raises(RuntimeError) as e:
        CD._team_roster_write([_post("甲")])
    assert "本次未写入" in str(e.value)
    assert _read(cfg) == {}


def test_renaming_raises_when_the_scheme_is_used_and_the_write_fails(cfg, monkeypatch):
    CD._team_roster_write([_post("审核", "reviewer", scheme="旧名", model="m")])
    monkeypatch.setattr(st, "cfg_commit", lambda _mut: (False, "占用"))
    with pytest.raises(RuntimeError):
        CD._team_roster_rename_scheme("旧名", "新名")


# ================================================================ 负责人引导词里的编队

def test_the_lead_rules_pick_up_the_configured_roster_and_the_fingerprint_follows(cfg):
    from src.harness import bridges as B
    plain = B.team_lead_bridge_text()
    assert "- 审核（审核者）：跟负责人 / 自动接任务" in plain, "没配过：按默认编队写"
    CD._team_roster_write([_post("审核", "reviewer", scheme="方案A", model="m-a")])
    text = B.team_lead_bridge_text()
    assert "- 审核（审核者）：方案A / m-a / 自动接任务" in text
    assert "- 设计（设计者）" not in text, "编队里删掉的岗位不再出现"
    assert B._bridge_fp("m", "m", team_text=plain) != B._bridge_fp("m", "m", team_text=text), \
        "编队一改指纹就变：活着的负责人会话在下一条消息前换进程带上新词"


def test_a_roster_that_cannot_be_read_still_gives_a_lead_rules_text(cfg, monkeypatch):
    """引导词拼在每条消息发送前算指纹的路上：读编队出任何岔子都不能让它抛。"""
    from src.harness import bridges as B
    monkeypatch.setattr(CD, "_team_roster_raw", lambda: (_ for _ in ()).throw(OSError("占用")))
    assert "读不到编队" in B.team_lead_bridge_text()


# ================================================================ 成员名与板上的岗位标记

def test_a_member_named_after_a_reserved_word_is_refused():
    for bad in ("lead", "LEAD", "user", "User"):
        with pytest.raises(T.TeamError) as e:
            T.clean_name(bad)
        assert e.value.code == "TEAM_INVALID_ARGUMENT", bad
    assert T.RESERVED_NAMES == ("lead", "user")


def test_a_seat_member_carries_its_post_and_a_temporary_one_does_not():
    assert T.new_member("审核", "s1", "reviewer", post="rev", now=7) == {
        "name": "审核", "sid": "s1", "archetype": "reviewer", "created_at": 7, "post": "rev"}
    assert "post" not in T.new_member("worker#1", "s2", "worker", now=7)
    assert "post" not in T.new_member("worker#1", "s2", "worker", post=None, now=7)


# ================================================================ 用户 @ 岗位的写法

def _by_name(posts, *names):
    return [next(p for p in posts if p["name"] == n) for n in names]


@pytest.mark.parametrize("text, names, body", [
    ("@审核 帮我看下刚才的改动有没有越界", ["审核"], "帮我看下刚才的改动有没有越界"),
    ("@设计 @执行 接口按 v2 来", ["设计", "执行"], "接口按 v2 来"),
    ("@审核 @张三 再看一眼", ["审核"], "@张三 再看一眼"),
    ("@审核\n帮我看看", ["审核"], "帮我看看"),
    ("@审核\u3000全角空格也算空白", ["审核"], "全角空格也算空白"),
    ("   @审核 前后有空白   ", ["审核"], "前后有空白"),
    ("@审核 @审核 重复点名只算一次", ["审核"], "重复点名只算一次"),
    ("@审核", ["审核"], ""),
    ("@设计 @不存在正文紧挨着它", ["设计"], "@不存在正文紧挨着它"),
    ("你好 @审核", [], "你好 @审核"),
    ("叫审核 看一下", [], "叫审核 看一下"),          # 没有 @：头一个字去掉恰好是岗位名也不算
    ("@x.y 是配置文件", [], "@x.y 是配置文件"),
    ("@审核审核 帮我", [], "@审核审核 帮我"),
    ("@审 核 帮我", [], "@审 核 帮我"),
    ("@张三 @审核 你看", [], "@张三 @审核 你看"),
    ("", [], ""),
    ("@@审核 帮我", [], "@@审核 帮我"),
    # 名字到第一个不能出现在岗位名里的字符为止：中文输入法里名字后面直接跟标点是常态，
    # 读到空白为止的话这几句会整句落空、悄悄发给负责人
    ("@审核，帮我把这段改一下", ["审核"], "帮我把这段改一下"),
    ("@审核：帮我看下", ["审核"], "帮我看下"),
    ("@设计 @执行，接口按 v2 来", ["设计", "执行"], "接口按 v2 来"),
    ("@设计、执行 接口按 v2 来", ["设计"], "执行 接口按 v2 来"),   # 顿号后面不是 @：那是正文（每个岗位都要带 @）
    ("@审核，", ["审核"], ""),
    ("@审核：：连着几个分隔标点都算", ["审核"], "连着几个分隔标点都算"),
    ("@审核,半角标点不替用户删", ["审核"], ",半角标点不替用户删"),
    ("@设计 ::before 怎么写", ["设计"], "::before 怎么写"),
    ("@审核#2 看看", ["审核"], "#2 看看"),            # 岗位名不许带 #：它一定是名字的结尾
    ("@审核2 名字后面还是名字字符", [], "@审核2 名字后面还是名字字符"),
    ("@张三，你看看", [], "@张三，你看看"),
    ("@，审核 前面没有名字", [], "@，审核 前面没有名字"),
    ("@审核\U00020000 看一下", [], "@审核\U00020000 看一下"),     # CJK 扩展区的汉字也是名字字符：记号读成「审核𠀀」
    ("\u001c@审核 看一下", ["审核"], "看一下"),                  # 后端算空白的控制字符开头，也是 @ 开头
])
def test_a_message_whose_first_token_is_a_post_goes_to_that_post(text, names, body):
    """规则只有这一份：trim 后以 @ 开头才算直达；逐个吃开头的 @岗位 记号，名字到第一个
    不能出现在岗位名里的字符为止（空白、标点都算）、要与岗位名精确相符，紧跟在名字后面的
    全角逗号 / 顿号 / 分号 / 冒号当分隔；第一个记号就不是岗位 → 整条照常发给负责人；
    后面的记号对不上 → 从它开始全是正文。"""
    posts = R.default_roster()
    assert R.parse_direct(text, posts) == (_by_name(posts, *names), body)


def test_direct_parsing_never_crashes_on_odd_input():
    posts = R.default_roster()
    assert R.parse_direct(None, posts) == ([], "")
    assert R.parse_direct(42, posts) == ([], "42")
    assert R.parse_direct("@审核 帮我", []) == ([], "@审核 帮我"), "编队是空的：没有直达这回事"
    assert R.parse_direct("@审核 帮我", None) == ([], "@审核 帮我")


def test_a_post_whose_name_is_ascii_is_still_matched_exactly():
    posts = R.clean_roster([_post("Rev", "reviewer"), _post("审核", "designer"),
                            _post("ui-review", "explorer")])
    assert [p["name"] for p in R.parse_direct("@Rev 看一下", posts)[0]] == ["Rev"]
    assert R.parse_direct("@rev 看一下", posts) == ([], "@rev 看一下"), "大小写精确"
    # 连字符是岗位名能有的字符：记号要整个读完，不能读到 - 就断开
    assert [p["name"] for p in R.parse_direct("@ui-review，看一下", posts)[0]] == ["ui-review"]
    assert R.parse_direct("@ui-reviewer 看一下", posts) == ([], "@ui-reviewer 看一下"), "名字要整个对上"


def test_a_post_name_may_contain_a_character_outside_the_basic_plane():
    """CJK 扩展区的汉字后端照样认（按码点），岗位名可以带；在 JS 那边它是两个码元。"""
    posts = R.clean_roster([_post("\U00020000号", "worker")])
    assert [p["name"] for p in R.parse_direct("@\U00020000号 看一下", posts)[0]] == ["\U00020000号"]
    assert R.parse_direct("@\U00020000 看一下", posts) == ([], "@\U00020000 看一下"), "只打到名字的一半不算"


# ================================================================ 岗位自动接的范围

def _board(tasks, members=(), events=()):
    return {"tasks": list(tasks), "members": list(members), "events": list(events)}


def _task(tid, arch=None, status="pending", owner=None, blocked_by=()):
    t = T.new_task(tid, "任务" + tid, "说明", list(blocked_by), [], arch)
    if status != "pending":
        t["status"], t["started_at"] = status, 5
    t["owner"] = owner
    return t


def _ev(kind, task=None, actor="lead"):
    e = {"seq": 1, "at": 1, "kind": kind, "actor": actor}
    if task:
        e["task"] = task
    return e


def _names(plan):
    return [(p["name"], t["id"]) for p, t in plan]


def test_a_ready_unowned_task_marked_for_an_auto_post_is_taken_by_it():
    posts = R.default_roster()
    board = _board([_task("task-1", "reviewer")])
    assert _names(R.due_posts(board, posts, lambda name: False)) == [("审核", "task-1")]
    assert _names(R.due_posts(board, posts, lambda name: True)) == [("审核", "task-1")], \
        "成员在忙照常指派：消息排进它的收件箱"


@pytest.mark.parametrize("task, why", [
    (_task("task-1", "reviewer", status="in_progress", owner="worker#1"), "已有人持有"),
    (_task("task-1", "reviewer", status="completed"), "已完成"),
    (_task("task-1", None), "没标原型"),
    (_task("task-1", "worker"), "执行岗默认点名才动"),
    (_task("task-1", "reviewer", blocked_by=["task-9"]), "依赖没完成"),
])
def test_anything_else_is_left_alone(task, why):
    posts = R.default_roster()
    assert R.due_posts(_board([task]), posts, lambda name: False) == [], why


def test_a_task_becomes_due_when_its_blocker_completes():
    posts = R.default_roster()
    done = dict(_task("task-1", "worker", status="completed"), completed_at=9)
    review = _task("task-2", "reviewer", blocked_by=["task-1"])
    assert _names(R.due_posts(_board([done, review]), posts, lambda name: False)) == [("审核", "task-2")]


def test_a_task_put_back_or_reopened_is_not_taken_again_until_someone_touches_it():
    """成员做不了把任务放回去，岗位转头又接走就成了自己转圈的循环；要它重新自动接，
    得有人在流水里再动它一下。"""
    posts = R.default_roster()
    task = _task("task-1", "reviewer")
    for kind in ("release", "reopen"):
        assert R.due_posts(_board([task], events=[_ev("create", "task-1"), _ev(kind, "task-1")]),
                           posts, lambda name: False) == [], kind
    # 动过之后（改说明、改依赖——指派给别人的 reassign 会让任务有人持有，本来就不接）
    # 重新算该接的
    for kind in ("edit", "set_dependencies"):
        board = _board([task], events=[_ev("release", "task-1"), _ev(kind, "task-1")])
        assert _names(R.due_posts(board, posts, lambda name: False)) == [("审核", "task-1")], kind
    # 别的任务的流水不算动它
    board = _board([task], events=[_ev("release", "task-1"), _ev("complete", "task-2")])
    assert R.due_posts(board, posts, lambda name: False) == []


def test_a_task_the_lead_unassigned_is_not_taken_back():
    """负责人取消指派 = 把任务放回没人持有：多半是不想让这个岗位做（要派给别人）。
    接回去的话「先取消指派、再 team_spawn 派给别人」这条路永远走不通。"""
    posts = R.default_roster()
    task = _task("task-1", "reviewer")
    board = _board([task], events=[_ev("create", "task-1"),
                                   _ev("reassign", "task-1"), _ev("reassign", "task-1")])
    assert R.due_posts(board, posts, lambda name: False) == [], "最后一下是取消指派：不接"
    # 之后有人动过它（改说明）就重新算该接的
    board = _board([task], events=[_ev("reassign", "task-1"), _ev("edit", "task-1")])
    assert _names(R.due_posts(board, posts, lambda name: False)) == [("审核", "task-1")]
    # 流水里最后一条是「指派给某人」的 reassign 时任务有人持有，本来就不该接——不被上一条误伤
    held = dict(task, status="in_progress", owner="worker#1")
    assert R.due_posts(_board([held], events=[_ev("reassign", "task-1")]), posts,
                       lambda name: False) == []


def test_the_post_is_chosen_in_roster_order_preferring_one_that_is_free():
    posts = R.clean_roster([_post("复审甲", "reviewer"), _post("复审乙", "reviewer")])
    members = [T.new_member(p["name"], "s%d" % i, "reviewer", now=1, post=p["id"])
               for i, p in enumerate(posts)]
    busy = {"复审甲"}
    is_busy = lambda name: name in busy
    task = _task("task-1", "reviewer")
    assert _names(R.due_posts(_board([task], members), posts, is_busy)) == [("复审乙", "task-1")], \
        "甲正忙、乙空着：给乙"
    busy.add("复审乙")
    assert _names(R.due_posts(_board([task], members), posts, is_busy)) == [("复审甲", "task-1")], \
        "都在忙：给编队顺序最前的那个"
    busy.clear()
    assert _names(R.due_posts(_board([task], members), posts, is_busy)) == [("复审甲", "task-1")]


def test_one_post_takes_one_task_a_round_and_two_posts_take_two():
    posts = R.clean_roster([_post("复审甲", "reviewer"), _post("复审乙", "reviewer")])
    members = [T.new_member(p["name"], "s%d" % i, "reviewer", now=1, post=p["id"])
               for i, p in enumerate(posts)]
    tasks = [_task("task-1", "reviewer"), _task("task-2", "reviewer"), _task("task-3", "reviewer")]
    assert _names(R.due_posts(_board(tasks, members), posts, lambda name: False)) == [
        ("复审甲", "task-1"), ("复审乙", "task-2")], "第三件留着，等谁做完手上的再接"
    assert _names(R.due_posts(_board(tasks), posts, lambda name: False)) == [
        ("复审甲", "task-1"), ("复审乙", "task-2")], "岗位还没就位的照样算它接（调用方补建之后再指派）"


def test_a_post_whose_member_still_holds_a_task_waits_until_that_is_done():
    """一次建两件、分两次建两件，结果要一样：岗位手上同时只有一件。"""
    posts = R.clean_roster([_post("复审甲", "reviewer"), _post("复审乙", "reviewer")])
    members = [T.new_member(p["name"], "s%d" % i, "reviewer", now=1, post=p["id"])
               for i, p in enumerate(posts)]
    doing = _task("task-1", "reviewer", status="in_progress", owner="复审甲")
    waiting = _task("task-2", "reviewer")
    assert _names(R.due_posts(_board([doing, waiting], members), posts, lambda name: False)) == [
        ("复审乙", "task-2")], "甲手上有一件：给乙"
    doing2 = _task("task-3", "reviewer", status="in_progress", owner="复审乙")
    assert R.due_posts(_board([doing, doing2, waiting], members), posts, lambda name: False) == [], \
        "两个手上都有活：等着，不往任何人的收件箱里压"
    done = dict(doing, status="completed")
    assert _names(R.due_posts(_board([done, doing2, waiting], members), posts, lambda name: False)) == [
        ("复审甲", "task-2")], "甲做完了：它接"
    # 是别人（临时成员）拿着进行中的任务，不算这个岗位忙
    others = _task("task-1", "reviewer", status="in_progress", owner="worker#1")
    assert _names(R.due_posts(_board([others, waiting], members), posts, lambda name: False)) == [
        ("复审甲", "task-2")]


def test_whether_a_seated_member_is_busy_is_asked_by_its_member_name():
    posts = R.clean_roster([_post("复审甲", "reviewer"), _post("复审乙", "reviewer")])
    asked = []
    members = [T.new_member("甲", "s1", "reviewer", now=1, post=posts[0]["id"])]

    def is_busy(name):
        asked.append(name)
        return True
    task = _task("task-1", "reviewer")
    assert _names(R.due_posts(_board([task], members), posts, is_busy)) == [("复审乙", "task-1")]
    assert asked == ["甲"], "问的是席位成员的成员名；乙还没就位，不用问、也不在忙"
    asked.clear()
    assert _names(R.due_posts(_board([task], []), posts, is_busy)) == [("复审甲", "task-1")]
    assert asked == [], "一个都还没就位：都算不忙"


def test_an_empty_roster_or_board_dispatches_nothing():
    assert R.due_posts(_board([]), R.default_roster(), lambda name: False) == []
    assert R.due_posts(_board([_task("task-1", "reviewer")]), [], lambda name: False) == []
