# -*- coding: utf-8 -*-
"""跨 API 方案兼容（v4.1.0-a590）：只按上下文容量判定，不再按方案名硬拦。

需求（用户拍板）：
  · 小上下文会话 → 切大上下文方案：放行；
  · 大上下文会话 → 切小上下文方案：已用不超过小窗才放行；
  · 已使用不同方案的老会话必须兼容（无 scheme 标记、旧窗口实报）；
  · /compact 是超窗唯一出口，必须无条件放行。

本文件只测纯函数（容量判定 / 模型名对齐），不起进程、不读写用户 settings。
"""
import io
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import session as S  # noqa: E402
from src.harness import launch_cfg as LC  # noqa: E402


class _FakeSession:
    def __init__(self, scheme=None, model=None, live_model=None,
                 last_result=None, model_origin=None, conn=None):
        self.scheme = scheme
        self.model = model
        self.conn = conn
        self.live_model = live_model
        self.last_result = last_result
        self.model_origin = model_origin
        # 压缩换代那一下走真方法：未绑定的 _track_ctx_usage 认的是属性查找
        self.ctx_reset_at = 0
        self._note_context_reset = S.HarnessSession._note_context_reset.__get__(self)


# ---------------------------------------------------------------- 容量判定
def _verdict(used, win, text=""):
    """None=放行，字符串=拦截。"""
    r = S._scheme_capacity_block(_FakeSession(scheme="zhipu"), used, win, text)
    return "allow" if r is None else "block"


def test_small_to_large_allowed():
    """小窗会话（256K）切大窗方案（1M）：100K 用量必须放行。"""
    assert _verdict(100_000, S._CTX_WINDOW_1M) == "allow"
    assert _verdict(200_000, 524_288) == "allow"


def test_large_to_small_fits():
    """大窗会话 450K 切 500K 方案：仍有余量，放行。"""
    assert _verdict(450_000, 524_288) == "allow"


def test_large_to_small_overflow_blocked():
    """450K 切 256K 方案：放不进，必须拦。"""
    assert _verdict(450_000, 262_144) == "block"
    assert _verdict(260_000, 262_144) == "block"      # 超 97% 安全线


def test_boundary_97_percent():
    """97% 安全线两侧：刚好在线上放行，越线拦截。"""
    win = 262_144
    assert _verdict(int(win * 0.96), win) == "allow"
    assert _verdict(int(win * 0.98), win) == "block"


def test_compact_always_allowed():
    """/compact 是超窗唯一出口，任何容量状态下都必须放行（含前置空格）。"""
    assert _verdict(450_000, 262_144, "/compact") == "allow"
    assert _verdict(450_000, 262_144, "  /compact 保留串口配置") == "allow"
    # 其他命令不该有豁免
    assert _verdict(450_000, 262_144, "/rescue") == "block"


def test_unknown_values_fail_open():
    """读不到用量/窗口时放行——探测失败不能把会话锁死。"""
    assert _verdict(0, 262_144) == "allow"
    assert _verdict(450_000, 0) == "allow"
    assert _verdict(-1, 262_144) == "allow"
    assert _verdict(None, 262_144) == "allow"


def test_block_message_mentions_ways_out():
    """拦截文案必须给出可执行出路，而不是只说「不让发」。"""
    s = _FakeSession(scheme="智谱")
    msg = S._scheme_capacity_block(s, 450_000, 262_144)
    assert isinstance(msg, str)
    for kw in ("/compact", "/rescue", "新建会话"):
        assert kw in msg
    assert "450K" in msg          # 已用 450000 tokens
    assert "256K" in msg          # 当前方案窗口


def test_block_message_writes_the_window_as_a_regular_size():
    """窗口写成常规档位（用户令 2026-12-06：常规大小是 256K / 500K / 1M）。

    各家报窗口的进位不统一（智谱 / DeepSeek 报 1000000，豆包 1024000，Kimi 1048576），原来
    按 // 1024 换算，1M 的模型在文案里成了 977K / 1000K，256000 成了 250K。"""
    s = _FakeSession(scheme="智谱", model="glm-5.4", conn="智谱")
    used = 1_040_000          # 1M 窗口的 97% 安全线约 1017K，放不下
    for win, tag in ((1000000, "1M"), (1024000, "1M"), (1048576, "1M"),
                     (256000, "256K"), (262144, "256K"), (500000, "500K")):
        msg = S._scheme_capacity_block(s, used, win)
        assert ("的 %s 窗口" % tag) in msg, msg
        assert "977K" not in msg and "1000K" not in msg and "250K" not in msg, msg
    # 已用量也按同一套写：整十进制的不折算成 1024 进位
    assert "约 990K" in S._scheme_capacity_block(s, 990_000, 1000000)


# ------------------------------------------- 会话模型自带方案（多方案并存）
# 用户令（2026-12-06）：多个会话各用各家；会话的模型自带方案。于是「把会话模型对齐到
# 当前方案」这件事整个退役——只剩一种情况必须动模型：它所属的方案被删了。
_TABLE = {
    "智谱": {"name": "智谱", "settings": {"env": {"ANTHROPIC_MODEL": "glm-4.6"}}},
    "DeepSeek": {"name": "DeepSeek", "settings": {"env": {
        "ANTHROPIC_MODEL": "DeepSeek-V4.1-Flash"}}},
}


def _table(monkeypatch, table=None, active="DeepSeek"):
    table = _TABLE if table is None else table
    monkeypatch.setattr(LC, "find_profile", lambda name, cached=False: (table or {}).get(name))
    monkeypatch.setattr(LC, "active_name", lambda cached=False: active)


def test_setting_another_profile_as_default_leaves_the_session_model_alone(monkeypatch):
    """「设为默认」不再改写已有会话的模型。原实现在这时把不在「当前方案」模型表里的
    名字强切成默认模型——那是全局只有一家的时代的逻辑。"""
    _table(monkeypatch)
    monkeypatch.setattr(S, "available_models",
                        lambda: {"models": ["DeepSeek-V4.1-Flash"],
                                 "default": "DeepSeek-V4.1-Flash"})
    s = _FakeSession(model="glm-4.6", conn="智谱", live_model="glm-4.6-x",
                     last_result={"usage": {"input_tokens": 1}})
    assert S._reconcile_model_with_live(s) is None
    assert s.model == "glm-4.6"            # 别家成了默认，这个会话照旧用自己的模型
    assert s.live_model == "glm-4.6-x"
    assert s.last_result == {"usage": {"input_tokens": 1}}


def test_a_deleted_profile_sends_the_session_back_to_the_default(monkeypatch):
    """会话用的方案被删了：那个端点再也找不到，回落默认方案的默认模型并清掉 conn。"""
    _table(monkeypatch, {"DeepSeek": _TABLE["DeepSeek"]})       # 「智谱」已不在表里
    s = _FakeSession(model="glm-4.6", conn="智谱", live_model="glm-4.6-x",
                     last_result={"usage": {"input_tokens": 1}})
    assert S._reconcile_model_with_live(s) == "glm-4.6"
    assert s.model == "DeepSeek-V4.1-Flash" and s.conn is None
    assert s.live_model is None        # 旧实报作废
    assert s.last_result is None       # 旧窗口/用量口径作废
    assert s.model_origin == "scheme"


def test_a_deleted_profile_keeps_a_model_the_default_also_has(monkeypatch):
    """旧模型名恰好在默认方案的模型表里就留着——同名可用，不该无谓切换。"""
    _table(monkeypatch, {"DeepSeek": {"name": "DeepSeek", "settings": {"env": {
        "ANTHROPIC_MODEL": "DeepSeek-V4.1-Flash",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": "glm-4.6"}}}})
    s = _FakeSession(model="glm-4.6", conn="智谱")
    assert S._reconcile_model_with_live(s) is None
    assert s.model == "glm-4.6" and s.conn is None


def test_reconcile_keeps_compatible_model(monkeypatch):
    """会话的方案还在 → 不动（哪怕别家成了默认）。"""
    _table(monkeypatch)
    s = _FakeSession(model="glm-4.6", conn="智谱")
    assert S._reconcile_model_with_live(s) is None
    assert s.model == "glm-4.6" and s.conn == "智谱"


def test_a_default_profile_session_is_never_touched(monkeypatch):
    """conn 为空 = 默认方案：不管默认方案换成谁都不动它。"""
    _table(monkeypatch)
    s = _FakeSession(model=None, conn=None)
    assert S._reconcile_model_with_live(s) is None
    assert s.model is None and s.conn is None


def test_reconcile_noop_when_unknown(monkeypatch):
    """方案表读不出来 → 不动（fail-open）：不能因为探测失败把用户手选的模型换掉。"""

    def boom(name, cached=False):
        raise RuntimeError("table unreadable")
    monkeypatch.setattr(LC, "find_profile", boom)
    s = _FakeSession(model="glm-4.6", conn="智谱")
    assert S._reconcile_model_with_live(s) is None
    assert s.model == "glm-4.6" and s.conn == "智谱"


# --------------------------------------------- 与既有超窗守卫的口径一致性
def test_legacy_session_without_scheme_still_works():
    """升级前老会话 scheme=None：容量判定不看 scheme，照样按窗口判断。"""
    s = _FakeSession(scheme=None)
    assert S._scheme_capacity_block(s, 100_000, 262_144) is None      # 放行
    assert S._scheme_capacity_block(s, 450_000, 262_144) is not None  # 拦


# ------------------------------------------------- v4.1.0-a590 审计后的回归项
def test_live_window_falls_back_to_reported(monkeypatch):
    """无窗口键时回落网关实报，不再盲判 256K（审计 P1-3）。

    「旧格式方案 + 大窗模型」曾一律按 256K 拒发，直接违反需求第 1 条。
    """
    monkeypatch.setattr(S, "_read_live_env", lambda: {})
    s = _FakeSession(last_result={"modelUsage": {"m": {"contextWindow": 1_000_000}}})
    assert S.live_ctx_window(s) == 1_000_000     # 传会话 → 用实报
    assert S.live_ctx_window() == S._CTX_WINDOW_DEFAULT   # 不传 → 兜底


def test_live_window_prefers_settings_then_1m(monkeypatch):
    """窗口键优先于实报；无键时 [1M] 后缀模型优先于实报。"""
    monkeypatch.setattr(S, "_read_live_env",
                        lambda: {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "500000",
                                 "ANTHROPIC_MODEL": "glm-x[1M]"})
    assert S.live_ctx_window(_FakeSession()) == 500_000
    monkeypatch.setattr(S, "_read_live_env",
                        lambda: {"ANTHROPIC_MODEL": "glm-x[1M]"})
    assert S.live_ctx_window(_FakeSession()) == S._CTX_WINDOW_1M


# ------------------------------------------- 窗口按会话自己的模型算（多方案并存）
_KIMI = {"name": "Kimi", "settings": {"env": {"ANTHROPIC_MODEL": "kimi-k3"}},
         "models": [{"id": "kimi-k3", "ctx": 1048576},
                    {"id": "kimi-k2.6", "ctx": 262144}]}


def test_live_window_prefers_the_sessions_own_model(monkeypatch):
    """多个会话各用各家各模型：全局 settings 里的窗口键只代表默认方案，账本必须按
    会话自己那个模型的窗口算（按模型下发、与进程实际拿到的一致）。"""
    monkeypatch.setattr(S, "_read_live_env",
                        lambda: {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "1000000"})

    class _S(_FakeSession):
        def _session_profile(self, cached=True):
            return _KIMI
    small = _S(model="kimi-k2.6", conn="Kimi")       # 这家的小窗口模型
    big = _S(model="kimi-k3", conn="Kimi")
    assert S._session_model_window(small) == 262144
    assert S.live_ctx_window(small) == 262144      # 不是全局那把 1M
    assert S.live_ctx_window(big) == S._CTX_WINDOW_1M == LC.CLI_WINDOW_MAX   # 也不是实报的旧窗口；表里的 1048576 压到 CLI 的上限
    assert S._session_ctx_window(small) == 262144  # 圆环分母同源
    assert S.live_ctx_window() == 1000000          # 不传会话：仍是全局（原行为）


def test_live_window_without_a_profile_keeps_the_old_chain(monkeypatch):
    """没有方案（从没建过方案、直接手填 settings 的机器）：原来的链一个字不变。"""
    monkeypatch.setattr(S, "_read_live_env", lambda: {})
    s = _FakeSession(last_result={"modelUsage": {"m": {"contextWindow": 1_000_000}}})
    assert S._session_model_window(s) == 0         # 没有方案 → 交给原来的链
    assert S.live_ctx_window(s) == 1_000_000


def test_window_of_meta_follows_the_sessions_own_model(monkeypatch):
    """会话列表里不在内存的会话按档案算窗口：conn + model。"""
    monkeypatch.setattr(LC, "find_profile", lambda name, cached=False: _KIMI if name == "Kimi" else None)
    monkeypatch.setattr(LC, "active_name", lambda cached=False: "Kimi")
    assert LC.window_of_meta({"conn": "Kimi", "model": "kimi-k2.6"}) == 262144
    assert LC.window_of_meta({"conn": "Kimi"}) == LC.CLI_WINDOW_MAX   # 没选模型 = 方案默认（1048576 压到 CLI 的上限）
    assert LC.window_of_meta({"model": "kimi-k2.6"}) == 262144      # conn 空 = 默认方案
    assert LC.window_of_meta({"conn": "没有的方案"}) == 0


def test_block_message_names_the_model_not_the_profile(monkeypatch):
    """拦截文案点名会话自己的模型与窗口（用户定调：方案名对使用者无意义）。"""
    s = _FakeSession(scheme="智谱", model="kimi-k2.6", conn="Kimi")
    msg = S._scheme_capacity_block(s, 450_000, 262_144)
    assert "kimi-k2.6" in msg and "智谱" not in msg and "256K" in msg


def test_ctx_used_source_is_lastresult_without_jsonl():
    """无 jsonl 时 _session_ctx_used 走实时链兜底并打来源标记（P2-4）。

    a591：原测试名是 test_ctx_source_marked_jsonl（说 jsonl），断言却只覆盖
    lastResult 兜底——名字与断言货不对板。改名如实，并补一条 jsonl 分支。
    2026-12-06（用户实锤「容量卡 1.0M/1M（96%）假满」）：兜底值改读 ctx_used_live
    （最近一次主链请求的输入侧），不再读 result.usage——那是整回合各次请求的
    累加值。下面 result.usage 给的是**没超窗**的累加值：旧实现会把它当已用量返回。
    """
    s = _FakeSession(last_result={
        "usage": {"input_tokens": 968000, "cache_read_input_tokens": 0},
        "modelUsage": {"m": {"contextWindow": 1_000_000}}})
    s.ctx_used_live = 507821
    s.session_id = "nonexistent-sid-for-test"
    s._ctx_used_source = "none"
    used, _w, _c = S._session_ctx_used(s)
    # 无 jsonl 时只能走实时链兜底，来源标 lastResult
    assert s._ctx_used_source == "lastResult"
    assert used == 507821
    assert _w == 1_000_000            # last_result 只贡献窗口


def test_turn_total_over_window_is_still_zeroed_as_bad_data():
    """a255 的防线保留：兜底读数超过历史最大实报窗口 → 判坏归零。"""
    s = _FakeSession(last_result={"modelUsage": {"m": {"contextWindow": 1_000_000}}})
    s.ctx_used_live = 1_300_000
    s.session_id = "nonexistent-sid-for-test"
    s._ctx_used_source = "none"
    used, _w, _c = S._session_ctx_used(s)
    assert used == 0 and s._ctx_used_source == "none"


def test_live_ctx_used_reads_the_live_reading_only():
    """_live_ctx_used 只读 ctx_used_live：没有、None、非正数、脏值都是 0。"""
    assert S._live_ctx_used(_FakeSession()) == 0
    assert S._live_ctx_used(None) == 0
    s = _FakeSession()
    s.ctx_used_live = 507821
    assert S._live_ctx_used(s) == 507821
    for bad in (None, 0, -5, "abc", ""):
        s.ctx_used_live = bad
        assert S._live_ctx_used(s) == 0, bad
    s.ctx_used_live = "507821"
    assert S._live_ctx_used(s) == 507821


def test_track_ctx_usage_takes_main_chain_request_input_side():
    """随流记 ctx_used_live（2026-12-06 容量卡假满的根因修复）。

    主链 assistant 行取**这次请求**的输入侧；子代理镜像行不算；result 帧的 usage
    是整回合累加值，不碰读数；自动压缩开始才清零。"""
    track = S.HarnessSession._track_ctx_usage
    s = _FakeSession()
    track(s, {"type": "assistant", "message": {"usage": {
        "input_tokens": 7, "cache_read_input_tokens": 500000,
        "cache_creation_input_tokens": 814, "output_tokens": 99}}})
    assert s.ctx_used_live == 500821
    # 同一回合的 result 帧：累加值不进读数
    track(s, {"type": "result", "usage": {"input_tokens": 1001642}})
    assert s.ctx_used_live == 500821
    # 子代理镜像行（三种标记任一）不算
    for mirror in ({"parent_tool_use_id": "tu1"}, {"isSidechain": True}, {"isMeta": True}):
        row = {"type": "assistant", "message": {"usage": {"input_tokens": 123456}}}
        row.update(mirror)
        track(s, row)
        assert s.ctx_used_live == 500821, mirror
    # message 缺失 / 旧形态 / usage 脏：不改读数、不抛
    track(s, {"type": "assistant"})
    track(s, {"type": "assistant", "message": "legacy"})
    track(s, {"type": "assistant", "message": {"usage": "bad"}})
    assert s.ctx_used_live == 500821
    # 别的 system 状态不动读数；自动压缩开始才清零
    track(s, {"type": "system", "subtype": "status", "status": "requesting"})
    assert s.ctx_used_live == 500821
    track(s, {"type": "system", "subtype": "status", "status": "compacting"})
    assert s.ctx_used_live == 0
    # 换代时刻同时记下：倒扫到的读数行比它早的一律算压缩前的旧值
    assert s.ctx_reset_at > 0


def test_invalidate_ctx_usage_clears_reading_and_report():
    """回退 / 超窗救援之后：网关实报与实时读数一并作废。"""
    s = _FakeSession(last_result={"usage": {"input_tokens": 5}})
    s.ctx_used_live = 5000
    S.HarnessSession.invalidate_ctx_usage(s)
    assert s.last_result is None and s.ctx_used_live == 0


class _Scripted:
    """假的 CLI 子进程 stdout：按剧本逐行吐 stream-json；产出第 i 行**之前**先执行
    挂在那一步的动作（在循环里观察中间读数）。"""

    def __init__(self, rows, before=None):
        self.rows = [(json.dumps(r) + "\n").encode("utf-8") for r in rows]
        self.before, self.i = before or {}, 0

    def __iter__(self):
        return self

    def __next__(self):
        if self.i >= len(self.rows):
            raise StopIteration
        act = self.before.get(self.i)
        if act:
            act()
        row = self.rows[self.i]
        self.i += 1
        return row


def test_the_real_event_loop_tracks_ctx_usage(tmp_path, monkeypatch):
    """事件循环本身（_reader_loop）真跑一遍——循环里那一行调用不是只存在于 AST 里。

    一个回合的剧本：待机 init → 请求一（输入 507620）→ 请求二（输入 507821）→ 子代理
    镜像行（999999，不算）→ 自动压缩开始 → result（整回合累加 1015441）。循环记下的
    必须是最后一次主链请求的输入侧；镜像行与 result 的累加值都不进读数；压缩开始才
    清零。镜像行排在最后一次主链请求**之后**——排在前面会被后面的请求覆盖，过滤删掉
    了也照样绿（变异自检抓到过）。"""
    import threading
    import types
    import src.harness.session as hs

    s = S.HarnessSession.__new__(S.HarnessSession)
    s.sid, s.session_id, s.cwd = "sid-ctx", "sess-ctx", str(tmp_path)
    s.alive, s.busy, s._busy_lock = True, False, threading.RLock()
    s.live_model, s.last_result, s.scheme, s.ctx_used_live = None, None, None, 0
    s._bg_tasks, s._bg_shells, s._bg_tool_desc, s._held = {}, {}, {}, False
    s._init_n = 0
    noop = lambda *a, **k: None      # noqa: E731
    # 循环体里有副作用的外围方法（落元数据、推进度、取证日志）空转；
    # 事件循环与 _track_ctx_usage 是线上那一份
    for name in ("sync_meta", "_turn_start", "_turn_end",
                 "_check_peer_lines", "_emit_task_mirror", "bg_in_flight_clear",
                 "ask_cancel"):        # 进程退出收尾时要撤在途的提问
        monkeypatch.setattr(s, name, noop, raising=False)
    monkeypatch.setattr(s, "emit", noop, raising=False)
    monkeypatch.setattr(hs, "_trace_append", noop)

    marks = []
    rows = [
        {"type": "system", "subtype": "init", "session_id": "sess-ctx"},
        {"type": "assistant", "message": {"model": "m", "usage": {"input_tokens": 507620},
                                          "content": [{"type": "text", "text": "看一眼"}]}},
        {"type": "assistant", "message": {"model": "m", "usage": {"input_tokens": 507821},
                                          "content": [{"type": "text", "text": "好了"}]}},
        {"type": "assistant", "isSidechain": True,
         "message": {"model": "m", "usage": {"input_tokens": 999999}, "content": []}},
        {"type": "system", "subtype": "status", "status": "compacting"},
        {"type": "result", "subtype": "success", "session_id": "sess-ctx",
         "usage": {"input_tokens": 1015441}},
    ]
    s._proc = types.SimpleNamespace(
        stdout=_Scripted(rows, before={4: lambda: marks.append(s.ctx_used_live),
                                       5: lambda: marks.append(s.ctx_used_live)}),
        stderr=io.BytesIO(b""), poll=lambda: 0)
    s._reader_loop()
    assert s.last_result and s.last_result["type"] == "result", "循环要跑完整个剧本"
    assert marks == [507821, 0], (
        "压缩开始前应是最后一次主链请求的输入侧 507821（子代理镜像行 999999 不算），"
        "压缩开始后清零；实际 %r" % marks)
    assert s.ctx_used_live == 0
    assert S._live_ctx_used(s) == 0


def test_rewind_and_rescue_routes_drop_the_live_reading():
    """回退 / 超窗救援两处都必须走 invalidate_ctx_usage（读数与实报一并作废），不许
    再只清 last_result——那会把实时读数留在内存里，当的还是回退 / 压缩之前的上下文。
    两个路由都只做分派（活交给 _rewind_zcode / _rescue_zcode），所以连实现函数一起钉。
    这一条读的是源码文本，只是结构守卫，不当作「读数真的作废了」的行为证据——那在
    tests/test_zcode_session.py 里真跑回退 / 救援的用例上（回退以库为准那几条、救援那几条）。"""
    import ast
    p = os.path.join(os.path.dirname(S.__file__), "routes.py")
    with open(p, "r", encoding="utf-8-sig") as f:
        src = f.read()
    bodies = {n.name: ast.get_source_segment(src, n)
              for n in ast.walk(ast.parse(src)) if isinstance(n, ast.FunctionDef)}
    for route, impl in (("harness_rewind", "_rewind_zcode"), ("harness_rescue", "_rescue_zcode")):
        assert impl + "(s" in bodies[route], route          # 路由确实把活交给了这个实现函数
        for name in (route, impl):
            assert "s.last_result = None" not in bodies[name], name
        assert "s.invalidate_ctx_usage()" in bodies[impl], impl


def test_window_hwm_not_reset_by_smaller_report():
    """实报窗口 hwm 只增不减——大窗切小窗后 450K 不该被判坏（P2-4）。"""
    s = _FakeSession(last_result={"modelUsage": {"m": {"contextWindow": 1_000_000}}})
    assert S._ctx_window_hwm(s) == 1_000_000
    s.last_result = {"modelUsage": {"m": {"contextWindow": 262_144}}}
    assert S._ctx_window_hwm(s) == 1_000_000     # 保留历史最大



# ------------------------------------------------- P0 续命 / P1 skip_capacity
# a591：这两条是本次改动最要害的逻辑，原来一条测试都没有。
def test_remote_bot_over_window_renews_first():
    """P0：超窗时远程小助手**先续命**，不被容量拦截挡下。

    此前拦截在前、续命在后 → 小助手切小窗方案后直接收到拒发文案，任务中断。
    """
    W = 100_000
    # 已用 99% + 小助手 + 续命可用 → renew（而不是 block）
    assert S._capacity_verdict(int(W * 0.99), W, "继续任务", True, True) == "renew"


def test_remote_bot_renew_failure_falls_back_to_block():
    """续命失败不能静默吞消息——落回容量拦截，用户能看见原因。"""
    W = 100_000
    assert S._capacity_verdict(int(W * 0.99), W, "继续任务", True, False) == "block"


def test_non_remote_session_never_renews():
    """GUI 会话（非小助手）绝不续命——换会话要用户知情。"""
    W = 100_000
    assert S._capacity_verdict(int(W * 0.99), W, "继续任务", False, True) == "block"


def test_compact_always_passes_even_over_window():
    """/compact 是超窗唯一出口，满窗也必须放行（否则会话锁死）。"""
    W = 100_000
    for text in ("/compact", "  /compact", "/compact 只留结论"):
        assert S._capacity_verdict(int(W * 0.999), W, text, True, True) == "pass"
        assert S._capacity_verdict(int(W * 0.999), W, text, False, True) == "pass"


def test_under_window_passes():
    W = 100_000
    assert S._capacity_verdict(int(W * 0.5), W, "普通消息", False, True) == "pass"


def test_unknown_usage_or_window_fails_open():
    """读不到用量/窗口时放行——探测失败不能锁死会话。"""
    assert S._capacity_verdict(0, 100_000, "x", False, True) == "pass"
    assert S._capacity_verdict(50_000, 0, "x", False, True) == "pass"
    assert S._capacity_verdict(None, None, "x", False, True) == "pass"


def test_verdict_agrees_with_capacity_block():
    """两个判据必须同口径：_capacity_verdict 说 block 时，
    _scheme_capacity_block 必须给出文案（否则就是两套算术）。"""
    W = 100_000
    s = _FakeSession(scheme="小窗")
    for used in (int(W * 0.97), int(W * 0.99), W, W * 2):
        v = S._capacity_verdict(used, W, "继续", False, True)
        cap = S._scheme_capacity_block(s, used, W, "继续")
        assert v == "block" and cap, "used=%d verdict=%s cap=%r" % (used, v, cap)


def test_skip_capacity_bypasses_verdict_at_call_site():
    """P1：/rescue 裁剪重发必须能绕过容量判定（skip_capacity=True）。

    裁剪不改 _session_ctx_used 的读数（取 jsonl 尾部 assistant usage），
    不跳过的话越需要救援的爆死态越救不回来。
    上一版这条是 inspect.getsource + 字符串 index 比对——同样是签名比对。
    a591 改为调纯函数 _should_run_capacity_check 验行为。
    """
    fn = S._should_run_capacity_check
    # 正常发送：进判定
    assert fn("m", "sid", False) is True
    # 裁剪重发：跳过判定
    assert fn("m", "sid", True) is False
    # 无会话/无模型：不判定（新会话还没起来）
    assert fn("m", None, False) is False
    assert fn(None, "sid", False) is False


# ------------------------------------------------ 会话卡徽章：已用量接近窗口才预警
# 多方案并存（用户令 2026-12-06）：窗口是每个会话自己的模型的属性，没有「当前方案窗口」
# 可比——原来「会话窗口 > 当前方案窗口」标橙 ⇄ 的判据整个退役。判据的真身是
# web/js/harness/base.js 的 _hgBadgeNear（行为由 tests/js/model-menu.test.mjs 直接测），这里
# 钉的是调用处的契约：判据挪了地方、取值链变了，本测试必须红。
def _badge_near(used, win, base=None):
    # 预警线随窗口档位走（model_table.warn_pct）；取整口径与圆环一致：百分比先四舍五入再比。
    # base = 方案自己设的压缩阈值（会话列表随每项下发的 compactPct；None = 默认档 90）
    return used > 0 and win > 0 and math.floor(used / win * 100 + 0.5) >= LC.warn_pct(win, base)


def test_badge_warns_before_the_compact_line():
    """预警线在压缩线前面：到了压缩线 CLI 就自动压缩了，那时再预警没有意义。
    大窗口档的预警线是八成；128K 档的压缩线被 Claude Code 封顶在 74.8%，预警线跟着下移到 69%
    ——不然用量在预警亮起之前就被压缩归零（对抗审计 2026-12-06）。"""
    W = 262_144
    assert _badge_near(W, W) is True                     # 满了
    assert _badge_near(208_405, W) is True               # 79.5%：四舍五入到 80，与圆环同档
    assert _badge_near(208_403, W) is False              # 线下一点
    assert _badge_near(250_000, 1_000_000) is False     # 小会话在大窗口里：不预警
    assert _badge_near(int(W * 0.9) - 1, W) is True     # 压缩线下方一点：早该预警了
    S = 131_072                                          # 128K 档
    assert _badge_near(89_000, S) is False and _badge_near(91_000, S) is True
    assert _badge_near(LC.compact_line(S, LC.compact_pct(S)), S) is True   # 压缩线本身：早就预警了
    # 方案自己设了压缩阈值：压缩线落在那个阈值上，预警线跟着落到它前面 5 个点（收尾审计 2026-12-06）
    assert LC.warn_pct(W, 75) == 70
    assert _badge_near(184_000, W, 75) is True and _badge_near(180_000, W, 75) is False
    assert _badge_near(184_000, W) is False                 # 同样的用量在默认阈值下还没到线


def test_badge_never_warns_without_evidence():
    """读不到已用量或窗口 → 不预警（不制造无依据的标记）。"""
    assert _badge_near(0, 262_144) is False
    assert _badge_near(1000, 0) is False


def test_badge_criteria_contract_with_js():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "web", "js", "harness", "sessions.js"), encoding="utf-8") as f:
        src = f.read()
    # 预警判据：调 base.js 的 _hgBadgeNear（改判据必须同步 _badge_near 与 node 那份行为测试）；
    # 第三个参数 = 方案自己设的压缩阈值（会话列表随每项下发的 compactPct，没有就是默认档）
    assert "const near = _hgBadgeNear(used, sw, s.compactPct);" in src, \
        "sessions.js 的预警判据变了——同步 _badge_near 与 tests/js/model-menu.test.mjs"
    # 会话窗口取值链：后端算好的实际生效窗口（会话自己那个模型的）优先，schemeWindow 兜底
    assert "Number(s.ctxWindow) || Number(s.schemeWindow)" in src, \
        "sessions.js 的 ctxWindow 取值链变了——同步 _badge_near 语义与本契约"
    # 已用量：后端随会话列表下发的便宜读数
    assert "const used = Number(s.ctxUsed) || 0;" in src, \
        "sessions.js 的已用量取值变了——同步 _badge_near 语义与本契约"
    # 不许再拿「当前方案窗口」来比——多家会话各用各家，那个对比没有意义
    assert "Number(_HG.schemeWindow)" not in src, "会话卡徽章不该再对比当前方案窗口"
    with open(os.path.join(root, "web", "js", "harness", "base.js"), encoding="utf-8") as f:
        base = f.read()
    assert "return used > 0 && win > 0 && Math.round(used / win * 100) >= _hgWarnPct(win, base);" in base, \
        "base.js 的 _hgBadgeNear 判据变了——同步 _badge_near 与 tests/js/model-menu.test.mjs"


def test_profile_ctx_window_reads_snapshot():
    """profile_ctx_window 从方案快照读窗口键，未知方案返回 0。"""
    from src.harness.claude_default import profile_ctx_window
    assert profile_ctx_window("__no_such_profile__") == 0
    assert isinstance(profile_ctx_window(""), int)


# ------------------------------------- /ctx 不把压缩前的读数当当前值
# 用户实测「切到会话a，上下文一直显示86%」：CLI 压缩之后主链在等后台子代理，转写被
# 子代理的行撑大，压缩边界早被挤出尾部 1MB——倒扫回来的是压缩前的读数。会话进程在
# 压缩开始时记下 ctx_reset_at，倒扫到的读数行按它自己的时间戳判：早于这一刻的与
# 撞到边界同样处理（归零、标已压缩）。

def _iso_ms(s):
    """与 _ts_ms 同一款换算：ISO-8601（Z 结尾）→ epoch 毫秒。"""
    import datetime
    return int(datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)


def _jsonl_home(monkeypatch, tmp_path):
    """_session_ctx_used 经 expanduser 找转写（隔离管不到的路径，测试自己兜住）：
    把家目录指进沙箱，转写落在 tmp_path（测试身份下钉在工程内的 .temp）。"""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


def _write_transcript(tmp_path, sid, rows):
    """在沙箱家目录下落一份转写。行按 CLI 的紧凑形态序列化——压缩边界的判定是对
    '"isCompactSummary":true' 的原文匹配，json.dumps 的默认分隔符（": "）会让它
    永远匹配不上，归零就永远不触发。"""
    d = os.path.join(str(tmp_path), ".claude", "projects", "proj")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, sid + ".jsonl")
    with open(p, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")
    return p


def _reading(ts, tokens):
    """一条主链读数行：已用 = usage 三项之和（input + cache_read + cache_creation）。"""
    return {"type": "assistant", "timestamp": ts,
            "message": {"usage": {"input_tokens": 500,
                                  "cache_read_input_tokens": tokens - 500,
                                  "cache_creation_input_tokens": 0}}}


def _ctx_session(sid, reset_at=0, last_result=None):
    s = _FakeSession(last_result=last_result)
    s.session_id = sid
    s.ctx_reset_at = reset_at
    return s


def test_ctx_scan_home_stays_in_the_sandbox(tmp_path, monkeypatch):
    """夹具自证：倒扫找转写用的 expanduser 由被测进程（就是本进程）报告——落在
    沙箱里、不在 C 盘。"""
    home = _jsonl_home(monkeypatch, tmp_path)
    got = os.path.realpath(os.path.expanduser("~"))
    assert os.path.normcase(got) == os.path.normcase(os.path.realpath(str(home))), got
    assert not os.path.normcase(got).startswith("c:"), got


def test_reading_before_the_reset_moment_is_zeroed_as_compacted(tmp_path, monkeypatch):
    """读数行的时间戳早于 ctx_reset_at → 归零并标已压缩（前端画「上下文已压缩 ·
    首轮回复后统计」）。剧本就是用户实测的那一种：压缩后主链在等后台子代理，尾部
    1MB 里只剩压缩前的主链读数与子代理行，压缩边界根本不在里面。"""
    _jsonl_home(monkeypatch, tmp_path)
    reset = _iso_ms("2026-12-15T10:05:00Z")
    _write_transcript(tmp_path, "sess-d9a", [
        _reading("2026-12-15T10:00:00.000Z", 881000),     # 压缩前最后一条主链读数
        # 之后转写被子代理的行撑大（880K 级——正是用户看到的那一档）
        {"type": "assistant", "timestamp": "2026-12-15T10:30:00.000Z", "isSidechain": True,
         "message": {"usage": {"input_tokens": 999999}}},
    ])
    used, _w, compacted = S._session_ctx_used(_ctx_session("sess-d9a", reset_at=reset))
    assert used == 0 and compacted is True, (used, compacted)
    # 对照（变异自检）：拿掉时刻判定（reset_at=0，没有 ctx_reset_at 的旧口径）——
    # 同一份转写就会把压缩前的 881000 当当前值报回去。归零确实来自 ctx_reset_at。
    used2, _w2, compacted2 = S._session_ctx_used(_ctx_session("sess-d9a"))
    assert used2 == 881000 and compacted2 is False, (used2, compacted2)


def test_reading_after_the_reset_moment_is_taken_as_current(tmp_path, monkeypatch):
    """压缩之后主链发出的新读数（时间戳晚于 ctx_reset_at）照常取值、不标已压缩。
    倒扫从尾部开始，先遇新读数就取——它前面的旧读数与压缩边界都轮不到看。"""
    _jsonl_home(monkeypatch, tmp_path)
    reset = _iso_ms("2026-12-15T10:05:00Z")
    _write_transcript(tmp_path, "sess-d9b", [
        _reading("2026-12-15T10:00:00.000Z", 881000),     # 压缩前的旧读数
        {"type": "user", "isCompactSummary": True},        # 压缩边界
        _reading("2026-12-15T11:00:00.000Z", 507821),      # 压缩后的新读数（文件尾部）
    ])
    s = _ctx_session("sess-d9b", reset_at=reset,
                     last_result={"modelUsage": {"m": {"contextWindow": 1_000_000}}})
    used, window, compacted = S._session_ctx_used(s)
    assert used == 507821 and compacted is False, (used, compacted)
    assert window == 1_000_000              # last_result 只贡献窗口，不贡献已用
    assert s._ctx_used_source == "jsonl"


def test_without_a_recorded_moment_only_the_boundary_line_zeroes(tmp_path, monkeypatch):
    """没记时刻（ctx_reset_at=0：档案里没有这一项的升级前会话、或这个会话从没压缩过）退回旧口径：
    只有真撞到压缩边界行才归零。从没压缩过的会话文件里只有读数行——读数就是当前值，照取；边界在
    尾部时归零（旧行为不回归）。升级前压缩过、档案里没记时刻的那一批，在它再次压缩之前也只认
    边界行——这个窗口只在升级之后开到该会话下一次压缩为止，登记在案。"""
    _jsonl_home(monkeypatch, tmp_path)
    _write_transcript(tmp_path, "sess-d9c", [
        _reading("2026-12-15T10:00:00.000Z", 881000),
        {"type": "user", "isCompactSummary": True},
    ])
    used, _w, compacted = S._session_ctx_used(_ctx_session("sess-d9c"))
    assert used == 0 and compacted is True, (used, compacted)      # 撞到边界：照旧归零
    _write_transcript(tmp_path, "sess-d9d", [
        _reading("2026-12-15T10:00:00.000Z", 881000),
    ])
    used2, _w2, compacted2 = S._session_ctx_used(_ctx_session("sess-d9d"))
    assert used2 == 881000 and compacted2 is False, (used2, compacted2)


def test_rows_without_a_readable_timestamp_are_not_judged(tmp_path, monkeypatch):
    """读数行读不了时间戳（缺失、空串、坏格式——_ts_ms 一律回 0）时不判：不归零也
    不标已压缩。对照：同一行带上合法且早于时刻的时间戳就归零——「不判」不是
    「时刻判定没在工作」。"""
    _jsonl_home(monkeypatch, tmp_path)
    reset = _iso_ms("2026-12-15T10:05:00Z")
    for bad in (None, "", "not-a-time"):
        row = _reading("2026-12-15T10:00:00.000Z", 881000)
        row["timestamp"] = bad
        _write_transcript(tmp_path, "sess-d9e", [row])
        used, _w, compacted = S._session_ctx_used(_ctx_session("sess-d9e", reset_at=reset))
        assert used == 881000 and compacted is False, (bad, used, compacted)
    _write_transcript(tmp_path, "sess-d9e", [_reading("2026-12-15T09:00:00.000Z", 881000)])
    used, _w, compacted = S._session_ctx_used(_ctx_session("sess-d9e", reset_at=reset))
    assert used == 0 and compacted is True, (used, compacted)
