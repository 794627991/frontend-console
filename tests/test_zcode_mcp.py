# -*- coding: utf-8 -*-
"""ZCode 基座的接线：长等待工具的超时声明、建会话时下发的 MCP server、以脚本方式起
harness server 时团队工具仍在、/mcp 清单如实列下发的 server、引导词让提问走基座自带的
AskUserQuestion、ZCode 怎么看到本工程的技能与禁用标记。

不起 ZCode、不连后端，不碰真实的 ~/.claude 与 ~/.zcode：落盘都在隔离沙箱里。
"""
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.harness import ask_mcp as AM          # noqa: E402
from src.harness import askmcp as AK           # noqa: E402
from src.harness import bridges as BR          # noqa: E402
from src.harness import skills_repo as SR      # noqa: E402
from src.harness.team import mcp as TM         # noqa: E402

# 宿主（ZCode）认可的工具级超时区间（毫秒）：低于下限的声明被丢弃，高于上限截到上限
HOST_TIMEOUT_MIN_MS = 1000
HOST_TIMEOUT_MAX_MS = 30 * 60 * 1000
# 协议里一条 stdio server 认的全部键——多一个键整条建会话请求就被拒
PROTO_KEYS = {"name", "scope", "protocolVersion", "command", "cwd", "args", "env",
              "isolation", "alwaysLoad", "timeoutMs"}


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    """本文件写盘：先过隔离闸门。"""


def _host_timeout(tool):
    """照宿主的读法取工具声明的单次调用上限（毫秒）：_meta.timeoutMs 必须是有限
    数字，字符串、布尔、低于下限的一律当作没声明；高于上限截到上限。"""
    meta = tool.get("_meta")
    if not isinstance(meta, dict):
        return None
    v = meta.get("timeoutMs")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    if v < HOST_TIMEOUT_MIN_MS:
        return None
    return min(int(v), HOST_TIMEOUT_MAX_MS)


def _env_dict(server):
    """协议里 env 是数组；转成对象便于比对。"""
    return {e["name"]: e["value"] for e in server["env"]}


# 随下发一并写明的变量（防御性的：后端进程看到什么就写什么）
_INHERITED = ("APPDATA", "LOCALAPPDATA", "FC_STATE_DIR")


def _own_env(server):
    """server 自己的环境变量：去掉上面那几个。"""
    return {k: v for k, v in _env_dict(server).items() if k not in _INHERITED}


def _run_main(mod, lines):
    """喂几行 stdin 给一个 MCP server 的主循环，收它的输出（每行一条 JSON-RPC）。"""
    out = io.StringIO()
    real_in, real_out = sys.stdin, sys.stdout
    sys.stdin, sys.stdout = io.StringIO("".join(l + "\n" for l in lines)), out
    try:
        mod.main()
    finally:
        sys.stdin, sys.stdout = real_in, real_out
    return [json.loads(x) for x in out.getvalue().splitlines()]


# ---------------------------------------------------------------- 长等待的超时声明
# 宿主对 MCP 工具的单次调用默认 30 秒就掐断；ask_user 等用户作答要等满 15 分钟、
# team_wait 最长等 900 秒，不各自声明的话必死在中途。

def test_ask_user_declares_a_timeout_that_covers_its_whole_wait():
    tool = AM._TOOLS[0]
    assert tool["name"] == "ask_user"
    assert _host_timeout(tool) == AM.WAIT_TIMEOUT_MS == 1000000
    # 等满 WAIT_MAX 之外还得容得下首尾两次请求的超时（发起 15 秒、每次轮询 10 秒）
    assert AM.WAIT_TIMEOUT_MS >= (AM.WAIT_MAX + 15 + 10) * 1000
    assert AM.WAIT_TIMEOUT_MS > AM.WAIT_MAX * 1000


def test_team_wait_declares_a_timeout_that_covers_its_whole_wait():
    lead = {t["name"]: t for t in TM.tools_for("lead")}
    assert _host_timeout(lead["team_wait"]) == TM.WAIT_TIMEOUT_MS == 1000000
    # 最后一圈从截止前开始，还能再挂完一次请求（最多 POLL_WAIT + 8 秒）
    assert TM.WAIT_TIMEOUT_MS >= (TM.WAIT_MAX + TM.POLL_WAIT + 8) * 1000


def test_only_the_two_long_waiters_declare_a_timeout():
    """别的工具走宿主默认：精确等于这两个名字，多一个少一个都算错。"""
    declared = [t["name"] for t in AM._TOOLS if _host_timeout(t) is not None]
    assert declared == ["ask_user"]
    lead = [t["name"] for t in TM.tools_for("lead") if _host_timeout(t) is not None]
    assert lead == ["team_wait"]
    # 成员没有 team_wait，一个都不该声明
    assert [t["name"] for t in TM.tools_for("member") if _host_timeout(t) is not None] == []


def test_the_host_reading_tells_a_missing_or_malformed_declaration_apart():
    """上面那些断言靠 _host_timeout 取值：它对「没声明」「声明得不对」必须报 None，
    否则漏写也看不出来。"""
    assert _host_timeout({"name": "x"}) is None
    assert _host_timeout({"name": "x", "_meta": {}}) is None
    assert _host_timeout({"name": "x", "_meta": {"timeoutMs": "1000000"}}) is None
    assert _host_timeout({"name": "x", "_meta": {"timeoutMs": True}}) is None
    assert _host_timeout({"name": "x", "_meta": {"timeoutMs": 500}}) is None
    assert _host_timeout({"name": "x", "_meta": {"timeoutMs": 10 ** 9}}) == HOST_TIMEOUT_MAX_MS


def test_the_declarations_go_out_on_a_real_tools_list(monkeypatch):
    monkeypatch.setattr(AM, "TEAM_ROLE", "lead")
    monkeypatch.setattr(AM, "ASK_ON", True)
    msgs = _run_main(AM, [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})])
    tools = msgs[0]["result"]["tools"]
    assert {t["name"]: _host_timeout(t) for t in tools if _host_timeout(t) is not None} == {
        "ask_user": AM.WAIT_TIMEOUT_MS, "team_wait": TM.WAIT_TIMEOUT_MS}
    assert len(tools) == 1 + len(TM.tool_names("lead"))


# ---------------------------------------------------------------- 建会话时下发的 MCP server
# 协议下发的 mcpServers 是整体替换宿主配置文件里的 server，所以本体的那一个也要
# 一起给；stdio 条目的字段是协议写死的。

def test_two_servers_in_a_fixed_order():
    servers = AK.zcode_mcp_servers("sid-1")
    assert [s["name"] for s in servers] == ["harness", "serial-console-pro"]


@pytest.mark.parametrize("perm,role", [(None, None), ("auto", "lead"), ("confirm", "member"),
                                       ("", "worker"), ("auto", "LEAD")])
def test_every_entry_is_exactly_what_the_protocol_accepts(perm, role):
    for s in AK.zcode_mcp_servers("sid-1", perm, role):
        assert set(s) <= PROTO_KEYS
        assert "type" not in s, "协议的 stdio 条目没有 type（带 command 就算 stdio），带了被拒"
        assert s["scope"] == "user", "不标 user：用户项目里有同名条目时会被当成待信任的项目级 server"
        assert s["protocolVersion"] == "legacy"
        assert isinstance(s["command"], str) and s["command"]
        assert isinstance(s["args"], list) and all(isinstance(a, str) for a in s["args"])
        assert isinstance(s["env"], list)
        for e in s["env"]:
            assert set(e) == {"name", "value"}
            assert isinstance(e["name"], str) and isinstance(e["value"], str)


def test_only_the_tool_server_carries_a_server_level_timeout():
    harness, tool = AK.zcode_mcp_servers("sid-1")
    assert "timeoutMs" not in harness, "harness 的长等待在工具自己身上声明，握手保持宿主默认"
    assert tool["timeoutMs"] == AK.TOOL_SERVER_TIMEOUT_MS == 600000


@pytest.mark.parametrize("perm,role,want", [
    (None, None, {"HARNESS_SID": "sid-9", "HARNESS_PERM": "auto"}),
    ("", None, {"HARNESS_SID": "sid-9", "HARNESS_PERM": "auto"}),
    ("confirm", "lead", {"HARNESS_SID": "sid-9", "HARNESS_PERM": "confirm",
                         "HARNESS_TEAM_ROLE": "lead"}),
    ("auto", "member", {"HARNESS_SID": "sid-9", "HARNESS_PERM": "auto",
                        "HARNESS_TEAM_ROLE": "member", "HARNESS_ASK": "0"}),
    ("auto", "worker", {"HARNESS_SID": "sid-9", "HARNESS_PERM": "auto"}),
])
def test_harness_env_names_the_session_the_mode_and_the_team_role(perm, role, want):
    env = _own_env(AK.zcode_mcp_servers("sid-9", perm, role)[0])
    assert {k: v for k, v in env.items() if k != "PYTHONPATH"} == want
    assert env.get("PYTHONPATH") == ROOT.replace(os.sep, "/"), "源码形态把工具根给 server"


def test_both_servers_get_the_dirs_the_backend_itself_sees(monkeypatch):
    """下发时把后端进程自己看到的 APPDATA / LOCALAPPDATA / FC_STATE_DIR 随两个 server
    写明。APPDATA 那两个是防御：会话环境里它们本来就是真实值、server 继承到的已经是对的；
    写明是为了哪天会话环境把它们指到私有 home 时，MCP 子进程不会跟着继承——那样就找不到
    后端锚点（按 %APPDATA% 找 endpoint.json），本体 server 更会当成「工具没开」去再拉起
    一个实例。FC_STATE_DIR 只有后端自己被隔离时才设：不带它，MCP 子进程就落到沙箱外。"""
    monkeypatch.setenv("APPDATA", r"D:\for-real\Roaming")
    monkeypatch.setenv("LOCALAPPDATA", r"D:\for-real\Local")
    monkeypatch.setenv("FC_STATE_DIR", r"D:\for-real\state")
    harness, tool = AK.zcode_mcp_servers("sid-1")
    for server in (harness, tool):
        env = _env_dict(server)
        assert env["APPDATA"] == r"D:\for-real\Roaming"
        assert env["LOCALAPPDATA"] == r"D:\for-real\Local"
        assert env["FC_STATE_DIR"] == r"D:\for-real\state"
    assert set(_env_dict(tool)) == {"PYTHONIOENCODING", "APPDATA", "LOCALAPPDATA", "FC_STATE_DIR"}


def test_an_inherited_var_the_backend_does_not_have_is_not_made_up(monkeypatch):
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("FC_STATE_DIR", raising=False)
    for server in AK.zcode_mcp_servers("sid-1"):
        assert not set(_INHERITED) & set(_env_dict(server))


def test_the_servers_own_variables_win_over_the_inherited_ones():
    server = AK._zcode_stdio("x", ("cmd", [], {"A": "自己的"}), {"A": "继承的", "B": "继承的"})
    assert _env_dict(server) == {"A": "自己的", "B": "继承的"}


def test_sid_and_permission_are_always_strings():
    assert _env_dict(AK.zcode_mcp_servers(None, None)[0])["HARNESS_SID"] == ""
    assert _env_dict(AK.zcode_mcp_servers(12345, "confirm")[0])["HARNESS_SID"] == "12345"


def test_source_form_points_at_the_real_scripts():
    harness, tool = AK.zcode_mcp_servers("sid-1")
    assert harness["command"] == sys.executable == tool["command"]
    for server, script in ((harness, "ask_mcp.py"), (tool, "mcp_server.py")):
        arg = server["args"][0]
        assert arg.endswith("/src/harness/" + script) and "\\" not in arg
        assert os.path.isfile(arg), arg
    pyroot = _env_dict(harness)["PYTHONPATH"]
    assert os.path.isfile(os.path.join(pyroot, "src", "harness", "ask_mcp.py")), pyroot
    assert _own_env(tool) == {"PYTHONIOENCODING": "utf-8"}


def test_packaged_form_uses_the_exe_modes(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    harness, tool = AK.zcode_mcp_servers("sid-1")
    assert harness["args"] == ["--mcp-ask"] and tool["args"] == ["--mcp"]
    assert harness["command"] == sys.executable == tool["command"]
    assert "PYTHONPATH" not in _env_dict(harness), "exe 自带入口，不需要工具根"


def test_it_only_returns_a_structure_and_writes_nothing(tmp_path, monkeypatch):
    """纯计算：调一次，状态目录下面不许多出任何东西。盯的是一个空的状态目录——
    真实的那个里已经有别的用例落下的文件，同名覆写、先落之后才看，都发现不了。"""
    from src import app_state as st
    empty = tmp_path / "state"
    empty.mkdir()
    monkeypatch.setattr(st, "STATE_DIR", str(empty))
    monkeypatch.setattr(st, "DATA_DIR", str(empty))
    AK.zcode_mcp_servers("no-file-for-me", "auto", team_role="lead")
    assert os.listdir(str(empty)) == []
    # 对照：同一套看法能看见文件多出来——直接往这个目录落一个文件，列表必须变
    (empty / "a-file-does-land.json").write_text("{}", encoding="utf-8")
    assert os.listdir(str(empty))


def test_it_survives_a_json_round_trip():
    servers = AK.zcode_mcp_servers("sid-中文", "confirm", team_role="lead")
    assert json.loads(json.dumps(servers, ensure_ascii=False)) == servers


def test_the_tool_server_name_is_the_same_in_all_three_places():
    """模型看到的工具全名 mcp__<server>__<tool> 由这个名字拼出来：下发用的名字、
    写给外部 Claude Code 的名字、server 自己握手时报的名字必须是同一个。"""
    from src.harness import claude_default as CD
    from src.harness import mcp_server as MS
    assert AK.TOOL_SERVER_NAME == CD.MCP_SERVER_NAME
    hello = _run_main(MS, [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"})])
    assert hello[0]["result"]["serverInfo"]["name"] == AK.TOOL_SERVER_NAME


def test_the_session_env_passes_the_isolation_dir_but_not_the_test_marker():
    """会话进程是 MCP 子进程和 AI 所跑命令的共同祖先：后端被隔离（测试、沙箱实测）时
    它也得带着隔离目录，后代才跟后端落同一个沙箱。测试血缘标记不传：会话进程是产品
    进程。后端没被隔离时这个变量不存在，正常运行零变化。"""
    from src.harness import zcode_launch_cfg as ZL
    env = ZL.spawn_env("h", "d", "s", "db", "cfg", src={
        "PATH": "p", "FC_STATE_DIR": r"D:\box\state", "FC_TEST_CHILD": "1", "FC_ENDPOINT_FILE": "x"})
    assert env["FC_STATE_DIR"] == r"D:\box\state"
    assert "FC_TEST_CHILD" not in env and "FC_ENDPOINT_FILE" not in env
    assert "FC_STATE_DIR" not in ZL.spawn_env("h", "d", "s", "db", "cfg", src={"PATH": "p"})


# ---------------------------------------------------------------- 宿主是把 ask_mcp.py 当脚本起的
# python …/src/harness/ask_mcp.py：那时它不属于任何包。把它当模块导入再调 main() 看不出
# 「按包的相对写法取团队工具」在脚本方式下会失败——工具清单会悄悄退回只剩 ask_user。

_SELF_REPORT = (
    "import tempfile; from src import app_state as st; "
    "print(st.HOME_DIR); print(st.DATA_DIR); print(st.TOOL_DATA_DIR); print(st.CONFIG_FILE); "
    "print(tempfile.gettempdir())")
_CHILD_SYS_ENV = ("SYSTEMROOT", "PATH", "PATHEXT", "COMSPEC", "WINDIR", "SYSTEMDRIVE",
                  "TEMP", "TMP")
LEAD = ["team_task_create", "team_task_list", "team_task_get", "team_task_update",
        "team_spawn", "team_send", "team_wait"]
MEMBER = ["team_task_create", "team_task_list", "team_task_get", "team_task_update", "team_report"]


def _realpath(p):
    return os.path.normcase(os.path.realpath(p))


def _run_child(argv, env, cwd, stdin_text=None):
    return subprocess.run(argv, input=stdin_text, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", cwd=cwd, env=env, timeout=120)


def _child_env(monkeypatch, tmp_path, role):
    """照宿主的方式给 MCP 子进程备环境：系统必需的变量 + 下发的 env（走真实的下发
    产物）。主目录类变量与 AppData 先指进沙箱再算下发。返回 (harness server, env, cwd)。"""
    for k, sub in (("APPDATA", "roaming"), ("LOCALAPPDATA", "local"),
                   ("USERPROFILE", "home"), ("HOME", "home")):
        (tmp_path / sub).mkdir(exist_ok=True)
        monkeypatch.setenv(k, str(tmp_path / sub))
    harness = AK.zcode_mcp_servers("sid-script", "auto", role)[0]
    env = {k: os.environ[k] for k in _CHILD_SYS_ENV if os.environ.get(k)}
    env.update(_env_dict(harness))
    env["FC_TEST_CHILD"] = "1"              # 血缘标记：这个子进程是测试起的
    proj = tmp_path / "proj"                # 会话的工作目录：故意不是工具根
    proj.mkdir()
    return harness, env, str(proj)


@pytest.mark.parametrize("role,want", [("lead", ["ask_user"] + LEAD), ("member", MEMBER)])
def test_started_as_a_script_the_server_still_lists_the_team_tools(monkeypatch, tmp_path, role, want):
    from src import app_state as st
    harness, env, cwd = _child_env(monkeypatch, tmp_path, role)
    # 隔离自证：用与拉起 server 完全相同的环境起一个探针，让它报告自己看到的路径。光在
    # 工程内的 .temp 下还不够——拿不到后端的 FC_STATE_DIR 时，测试身份的子进程会自己另起
    # 一个沙箱，非测试身份的会落到工具目录的 data\。必须是跟后端同一处。
    gate = _run_child([sys.executable, "-c", _SELF_REPORT], env, cwd)
    seen = [ln.strip() for ln in gate.stdout.splitlines() if ln.strip()]
    temp_root = _realpath(os.path.join(ROOT, ".temp"))
    if not (gate.returncode == 0 and len(seen) == 5
            and all(_realpath(x).startswith(temp_root + os.sep) for x in seen)):
        pytest.fail("隔离没有生效，不起真正的 server 进程：rc=%s 自报=%r stderr=%s" % (
            gate.returncode, seen, gate.stderr[-400:]))
    # 期望按 st.DATA_DIR 推导、不读全局 st.CONFIG_FILE 现状：全局值可能被同一 pytest
    # 进程里别的测试文件的夹具改走，拿它当基准会跟着误红。隔离态下 CONFIG_FILE 与
    # DATA_DIR 同源（同一 FC_STATE_DIR 下的 data\config.json），子进程自报的也是它
    # 自己的 app_state 从同一处推导的值，两边等价。
    assert [seen[0], seen[1], seen[3]] == [st.HOME_DIR, st.DATA_DIR,
                                           os.path.join(st.DATA_DIR, "config.json")], \
        "MCP 子进程没有跟后端落在同一个沙箱"

    hello = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                                   "clientInfo": {"name": "t", "version": "1"}}})
    note = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
    listing = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    # 团队工具在 _tools() 与 _call() 里各取一次：列得出不等于调得动，所以也真调一次。
    # 沙箱里没有后端、锚点也不在——取到了模块就该是「后端不可达」；没取到是「调用失败」
    call = json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                       "params": {"name": "team_task_list", "arguments": {}}})
    p = _run_child([harness["command"]] + harness["args"], env, cwd,
                   stdin_text="\n".join([hello, note, listing, call]) + "\n")
    assert p.returncode == 0, p.stderr[-400:]
    assert "团队工具加载失败" not in p.stderr, p.stderr[-400:]
    msgs = {m["id"]: m for m in (json.loads(x) for x in p.stdout.splitlines() if x.strip())}
    assert msgs[1]["result"]["serverInfo"]["name"] == "harness-ask"
    assert [t["name"] for t in msgs[2]["result"]["tools"]] == want
    called = msgs[3]["result"]
    assert called["isError"] is True
    assert called["content"][0]["text"] == (
        "无法连接前端控制台后端，团队工具暂时不可用。请如实告诉用户，不要编造任务板内容。")


# ---------------------------------------------------------------- /mcp 命令的清单

def test_mcp_list_says_what_is_mounted_and_admits_it_does_not_probe():
    """/mcp 列的是建会话时下发的 server；协议的 mcp/list 对会话级 server 恒报
    disconnected，拿它当连接状态是错的——清单里不许出现任何连接状态。"""
    from src.harness import mcp_server as MS
    lines = AK.mcp_list_lines("sid-1", "auto", "lead")
    assert lines[0] == "说明: 建会话时下发挂载的 MCP server；只列清单，不探活"
    assert [ln.split(":")[0] for ln in lines[1:]] == ["harness", AK.TOOL_SERVER_NAME]
    assert lines[1] == "harness: ask_mcp.py，8 个工具：%s" % "、".join(["ask_user"] + LEAD)
    assert lines[2] == "%s: mcp_server.py，%d 个工具" % (AK.TOOL_SERVER_NAME, len(MS._TOOLS))
    for not_there in ("Connected", "disconnected", "claude mcp list", "√"):
        assert not_there not in "\n".join(lines), not_there


@pytest.mark.parametrize("role,tools", [
    (None, ["ask_user"]), ("lead", ["ask_user"] + LEAD), ("member", MEMBER)])
def test_mcp_list_follows_the_sessions_team_role(role, tools):
    lines = AK.mcp_list_lines("sid-1", "auto", role)
    assert lines[1] == "harness: ask_mcp.py，%d 个工具：%s" % (len(tools), "、".join(tools))


def test_mcp_list_without_a_known_session_says_so():
    lines = AK.mcp_list_lines("", None, None, session_known=False)
    assert "未指定会话" in lines[0]
    assert lines[1] == "harness: ask_mcp.py，1 个工具：ask_user"


def test_every_line_of_the_mcp_list_splits_where_the_frontend_splits():
    """前端把每行按第一个冒号拆成两列，冒号要在前 40 个字符内。"""
    for lines in (AK.mcp_list_lines("s", "auto", "lead"),
                  AK.mcp_list_lines("", None, None, session_known=False)):
        for ln in lines:
            i = ln.find(":")
            assert 0 < i < 40 and ln[:i].strip(), ln


def _popen_spy(monkeypatch):
    """把 subprocess.Popen 换成只认本线程的记录器：本线程起的子进程都记下来，别的线程
    照常走真实现。"""
    real, tid, calls = subprocess.Popen, threading.get_ident(), []

    class Spy(real):
        def __init__(self, *a, **k):
            if threading.get_ident() == tid:
                calls.append(a[0] if a else k.get("args"))
            super().__init__(*a, **k)

    monkeypatch.setattr(subprocess, "Popen", Spy)
    return calls


def test_the_mcp_list_route_starts_no_process_and_follows_the_session(monkeypatch):
    """/mcp 不再代跑 CLI：列的是本会话下发挂载的 server，一次外部命令都不拉。"""
    from flask import Flask
    from src.harness import consts as CN
    from src.harness import routes as RT
    calls = _popen_spy(monkeypatch)
    subprocess.run([sys.executable, "-c", "pass"], check=True)     # 对照：记录器看得见
    assert len(calls) == 1, "记录器看不见本线程起的子进程，下面的「零次」不作数"
    calls.clear()

    app = Flask(__name__)
    app.register_blueprint(RT.harness_bp)
    app.config["TESTING"] = True
    c = app.test_client()
    sid = "sid-mcp-list-probe"
    with CN._sessions_lock:
        CN._sessions[sid] = types.SimpleNamespace(sid=sid, permission="confirm",
                                                  _team_role=lambda: "lead")
    try:
        with_session = c.get("/api/harness/mcp_list", query_string={"sid": sid}).get_json()
        without = c.get("/api/harness/mcp_list").get_json()
        gone = c.get("/api/harness/mcp_list", query_string={"sid": "sid-not-in-memory"}).get_json()
    finally:
        with CN._sessions_lock:
            CN._sessions.pop(sid, None)
    assert with_session["ok"] and without["ok"] and gone["ok"]
    assert with_session["output"] == "\n".join(AK.mcp_list_lines(sid, "confirm", "lead"))
    assert "8 个工具" in with_session["output"]
    assert with_session["session_known"] is True, "会话在：前端照这个选标题"
    assert "未指定会话" in without["output"] and "1 个工具" in without["output"]
    assert without["session_known"] is False
    # 带了会话号、后端里现在没有这一条（刚重启、还没连上）：标志如实，说明写的是这一种，
    # 不是「未指定会话」——前端标题照它选，才不会说成「当前会话挂载的」
    assert gone["session_known"] is False
    assert "这条会话后端里现在没有" in gone["output"] and "未指定会话" not in gone["output"]
    assert "1 个工具" in gone["output"]
    assert calls == [], "列 MCP 清单不许再拉起外部命令：%r" % (calls,)


# ---------------------------------------------------------------- 引导词
# 提问的主入口换成基座自带的 AskUserQuestion（宿主转成同一张卡、自动继续已关）；自建的
# mcp__harness__ask_user 留作后备。

_ASK_LINES = [
    "【交互式提问】",
    "你需要用户在若干方案中拍板、或关键决策需要确认时，用内置工具 AskUserQuestion 向用户提问，而不是把"
    "选项写成纯文本让他回复。用户在界面上会看到可点击的选项卡片，点选并提交后，工具的返回值就是用户的选择。",
    "- 什么时候用：方案取舍（「用 A 还是 B」）、实现路径分叉、需要用户补充偏好或约束、动手前需要授权"
    "的高风险操作。",
    "- 什么时候不用：纯知识问答、你自己能查证的事实、无意义的「要不要继续」式确认。",
    "- 一次 1-4 个问题；每个问题 2-4 个可选项，每项的 label 是简短的选项文字、description 是一句说明（必填，"
    "用户看说明做判断）；header 是不超过 12 个字符的短标签。不要自己加「其他」选项，界面上会自动有。",
    "- 调用后你会停在那里等，不要在同一轮里又自己把方案做了。",
    "- AskUserQuestion 调用报错时，改用自建的 mcp__harness__ask_user：问题与选项照原样填进去，到用户那里是"
    "同一张卡片。",
]


def test_the_ask_bridge_sends_questions_to_the_builtin_tool():
    assert BR.ask_bridge_text().split("\n") == _ASK_LINES


def test_the_ask_bridge_tells_the_rules_the_builtin_tool_really_rejects():
    """基座对工具入参真正会拒的几条（AskUserQuestionSchema）：description 缺失、选项不在
    2-4 个、问题不在 1-4 个。自建 ask_user 里说明是可选的，不写明模型会照旧习填、调用被拒。"""
    text = BR.ask_bridge_text()
    for must in ("description 是一句说明（必填", "1-4 个问题", "2-4 个可选项"):
        assert must in text, must


def test_the_ask_bridge_also_tells_two_suggestions_the_builtin_tool_does_not_enforce():
    """另两条不是基座会拒的，是这边的用法建议：header 的长度（基座不校验）、不自带「其他」
    （基座只拒英文的 other）。引导词照样要写——不写模型不知道怎么做。"""
    text = BR.ask_bridge_text()
    for must in ("不超过 12 个字符", "不要自己加「其他」选项"):
        assert must in text, must


def test_our_own_ask_user_is_only_the_fallback_now():
    text = BR.ask_bridge_text()
    assert "AskUserQuestion 调用报错时，改用自建的 mcp__harness__ask_user" in text
    for gone in ("一律且只能", "不要用基座自带", "不存在", "禁令"):
        assert gone not in text, gone


def test_the_confirm_bridge_asks_with_the_builtin_tool():
    text = BR.confirm_bridge_text()
    assert text.startswith("【变更前确认】\n")
    assert ("执行前必须先用 AskUserQuestion 向用户简述将要做的变更（改哪个文件、执行什么命令）并征得同意"
            in text)
    assert "用户拒绝或取消时不要绕过" in text
    assert "mcp__harness__ask_user" not in text, "确认也走原生，后备入口只在提问段里交代一次"


def test_members_are_told_not_to_ask_the_user():
    """成员会话的提问不会被受理：原生 AskUserQuestion 被宿主拒，也没有 ask_user 工具。
    要用户拍板的事走 team_report。其余纪律一条不少。"""
    text = BR.team_member_bridge_text()
    assert ("- 不向用户提问：成员会话的提问不会被受理——AskUserQuestion 会被拒，也没有 ask_user 工具。"
            "需要用户拍板或确认的事写进 team_report，由负责人转达；确认没下来之前不要做要确认的操作。"
            ) in text
    for kept in ("- 不 git commit / push。", "- 不直接和用户对话：", "例外是消息开头带【用户直接指示】",
                 'team_task_update(action="complete")'):
        assert kept in text, kept
    assert "【交互式提问】" not in text, "成员会话不带提问段"


def test_the_bridge_fingerprint_follows_the_question_and_confirm_bridges(monkeypatch):
    """指纹是热更的依据（发消息前比一次，变了就在下一条消息前换进程）：提问段、确认段改了词，
    指纹必须跟着变——不变的话升级后活着的会话一直按旧词做（旧词还在说「提问只能用自建的
    ask_user」）。指纹只拿得到团队段、分不出会话带没带哪一段，所以这两段不分身份、都并入。"""
    real_ask, real_confirm = BR.ask_bridge_text, BR.confirm_bridge_text
    before = BR._bridge_fp(team_text="团队提示")
    assert before == BR._bridge_fp(team_text="团队提示"), "词没变，指纹不变"
    monkeypatch.setattr(BR, "ask_bridge_text", lambda: real_ask() + "\n（提问段改了）")
    after_ask = BR._bridge_fp(team_text="团队提示")
    assert after_ask != before, "提问段改了，指纹没变"
    monkeypatch.setattr(BR, "confirm_bridge_text", lambda: real_confirm() + "\n（确认段改了）")
    after_both = BR._bridge_fp(team_text="团队提示")
    assert after_both != after_ask, "确认段改了，指纹没变"
    assert after_both != BR._bridge_fp(team_text=""), "团队段照旧并入"
    assert after_both == BR._bridge_fp(team_text="团队提示"), "词没再变，指纹不变"


@pytest.mark.parametrize("name,changed", [
    ("TOKEN_RULES", BR.TOKEN_RULES + "\n（珍惜 token 段改了）"),
    # 默认参数在定义时绑住原函数：打桩之后再按名字取，取到的是这个替身自己
    ("ai_browser_bridge_text",
     lambda _f=BR.ai_browser_bridge_text: _f() + "\n（AI 浏览器段改了）"),
    ("member_confirm_bridge_text",
     lambda _f=BR.member_confirm_bridge_text: _f() + "\n（成员版确认段改了）"),
])
def test_the_bridge_fingerprint_follows_every_bridge_it_writes(monkeypatch, name, changed):
    """写进指令文件的每一段都在指纹里。这里盯的是曾经漏掉的三段：珍惜 token、AI 浏览器、
    成员版的变更前确认——漏了哪段，改了那段老会话就不换进程、一直按旧词做。"""
    before = BR._bridge_fp(team_text="甲")
    monkeypatch.setattr(BR, name, changed)          # 常量给改过的文本，函数给返回改过文本的函数
    assert BR._bridge_fp(team_text="甲") != before, "%s 改了，指纹没变" % name


# ---------------------------------------------------------------- ZCode 怎么看到技能与禁用
# ZCode 不认 ~/.claude/skills，只认用户配置里的 skills.roots；它的禁用开关是同一份
# 配置里 skill.<SKILL.md 的绝对路径>.enable = false。

def _skill_dir(path, name_in_frontmatter=None):
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text(
        "---\nname: %s\ndescription: 测试用\n---\n正文\n"
        % (name_in_frontmatter or path.name.split(".")[0]), encoding="utf-8")


def _sandbox(monkeypatch, tmp_path):
    """技能根与数据目录指进临时目录；ZCode 的数据根跟着指到 数据目录/zcode。真实环境里那个根
    固定在工具目录的数据目录下、与数据目录是两回事——要让两边分开的用例见
    test_the_private_homes_are_looked_up_under_the_zcode_root_not_the_data_dir。"""
    from src.harness import zcode_launch_cfg as ZL
    skills, data = tmp_path / "skills", tmp_path / "data"
    skills.mkdir()
    monkeypatch.setattr(SR, "_SKILLS_DIR", str(skills))
    monkeypatch.setattr(SR, "DATA_DIR", str(data))
    monkeypatch.setattr(ZL, "tool_root", lambda: str(data / "zcode"))
    # skills_repo 找私有 home 的根直接读 app_state.TOOL_DATA_DIR（与 ZL.tool_root 同一个位置，
    # 不 import zcode_launch_cfg——两边都在函数里导入会成延迟边环）
    monkeypatch.setattr("src.app_state.TOOL_DATA_DIR", str(data))
    return skills, data


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def test_merge_points_zcode_at_our_skills_root_and_nothing_else():
    new, changed = SR.merge_zcode_user_config({}, "/skills", [])
    assert new == {"skills": {"roots": [os.path.abspath("/skills")]}}
    assert changed == ["skills"], "没有禁用的技能时不凭空写出一个空的 skill 段"


def test_merge_writes_a_disable_switch_for_every_hidden_skill():
    hidden = [os.path.join("/skills", "foo.disabled", "SKILL.md")]
    new, changed = SR.merge_zcode_user_config({}, "/skills", hidden)
    assert new["skills"] == {"roots": [os.path.abspath("/skills")]}
    assert new["skill"] == {hidden[0]: {"enable": False}}
    assert changed == ["skills", "skill"]


def test_merge_keeps_what_the_user_already_has():
    root = os.path.abspath("/skills")
    off_by_user = os.path.join(root, "bar", "SKILL.md")
    mine = os.path.join(root, "foo.disabled", "SKILL.md")
    current = {"permission": {"mode": "build"},
               "mcp": {"servers": {"theirs": {"type": "stdio", "command": "x"}}},
               "skills": {"enabled": True, "roots": ["/elsewhere/skills"]},
               "skill": {off_by_user: {"enable": False}}}
    snapshot = json.dumps(current, sort_keys=True)
    new, changed = SR.merge_zcode_user_config(current, "/skills", [mine])
    assert new["permission"] == current["permission"]
    assert new["mcp"] == current["mcp"]
    assert new["skills"] == {"enabled": True, "roots": ["/elsewhere/skills", root]}
    assert new["skill"] == {off_by_user: {"enable": False}, mine: {"enable": False}}
    assert changed == ["skills", "skill"]
    assert json.dumps(current, sort_keys=True) == snapshot, "纯函数：不许改调用方手里的配置"


def test_merge_does_not_switch_back_what_the_user_turned_off_in_zcode():
    """用户在 ZCode 设置页里自己关掉的技能，与本工程管理的禁用标记在同一个段里、
    分不出是谁写的：不在隐藏清单里的一律不动。"""
    off_by_user = os.path.join(os.path.abspath("/skills"), "bar", "SKILL.md")
    current = {"skills": {"roots": ["/skills"]},
               "skill": {off_by_user: {"enable": False}}}
    new, changed = SR.merge_zcode_user_config(current, "/skills", [])
    assert new == current and changed == []


@pytest.mark.parametrize("spelling", ["/skills", "/skills/", "/SKILLS", "/other/../skills"])
def test_merge_adds_our_root_once_whichever_way_it_is_already_spelt(spelling):
    current = {"skills": {"roots": [spelling]}}
    new, changed = SR.merge_zcode_user_config(current, "/skills", [])
    assert new == current and changed == [], "已有的根原样留着，不重复加、不改用户的写法"


def test_merge_drops_disable_switches_whose_file_is_gone():
    root = os.path.abspath("/skills")
    gone = os.path.join(root, "foo.disabled", "SKILL.md")
    stale = os.path.join(root, "docx.fc-old-7", "SKILL.md")
    old_copy = os.path.join(root, "pdf.old-4242-17", "SKILL.md")
    current = {"skills": {"roots": ["/skills"]}, "skill": {gone: {"enable": False},
                                                           stale: {"enable": False},
                                                           old_copy: {"enable": False}}}
    new, changed = SR.merge_zcode_user_config(current, "/skills", [])
    assert "skill" not in new and changed == ["skill"], "清光了就不留一个空段"


def test_merge_keeps_an_empty_section_the_user_started_with():
    """用户自己的空段不是「清光了」：原样留着。"""
    current = {"skill": {}}
    want = dict(current, skills={"roots": [os.path.abspath("/skills")]})
    assert SR.merge_zcode_user_config(current, "/skills", []) == (want, ["skills"])


def test_merge_reuses_the_existing_key_and_forces_the_switch_off():
    mine = os.path.join(os.path.abspath("/skills"), "foo.disabled", "SKILL.md")
    spelt_differently = mine.replace(os.sep, "/")
    current = {"skill": {spelt_differently: {"enable": True, "note": "用户的批注"}}}
    new, _ = SR.merge_zcode_user_config(current, "/skills", [mine])
    assert new["skill"] == {spelt_differently: {"enable": False, "note": "用户的批注"}}


def test_merge_only_treats_our_own_entries_as_ours():
    """认得出「本工程写的条目」是清理的前提：只在技能根的下一层、且指向禁用目录或
    残留的暂存 / 旧副本里的 SKILL.md 的才算；根之外的、更深一层的、指向正常技能
    目录或别的文件的都不算。"""
    root = SR._path_key("/skills")
    inside = os.path.join("/skills", "foo.disabled", "SKILL.md")
    assert SR._zcode_managed_key(inside, root)
    assert SR._zcode_managed_key(inside.replace(os.sep, "/"), root), "分隔符的写法不影响"
    assert SR._zcode_managed_key(os.path.join("/skills", "docx.fc-tmp-3", "SKILL.md"), root)
    assert SR._zcode_managed_key(os.path.join("/skills", "docx.fc-old-3", "SKILL.md"), root)
    # 技能仓库自己安装留下的暂存 / 旧副本，与隐藏清单同一个判据
    assert SR._zcode_managed_key(os.path.join("/skills", "pdf.old-4242-17", "SKILL.md"), root)
    assert SR._zcode_managed_key(os.path.join("/skills", "docx.tmp-1000-2000", "SKILL.md"), root)
    for not_ours in (os.path.join("/skills", "foo", "SKILL.md"),
                     os.path.join("/skills", "foo.disabled", "notes.md"),
                     os.path.join("/skills", "foo.disabled", "sub", "SKILL.md"),
                     os.path.join("/skills", "pdf.old-4242-17", "sub", "SKILL.md"),
                     os.path.join("/skills", "pdf.old-4242-17", "notes.md"),
                     os.path.join("/skills-other", "foo.disabled", "SKILL.md"),
                     os.path.join("/elsewhere", "foo.disabled", "SKILL.md"),
                     # 只差大小写也不是本工程写的：那种条目可能是用户在 ZCode 里自己关的
                     os.path.join("/skills", "foo.DISABLED", "SKILL.md"),
                     os.path.join("/skills", "docx.FC-OLD-3", "SKILL.md"),
                     os.path.join("/skills", "pdf.OLD-4242-17", "SKILL.md"),
                     # 名字里只有 .old- / .tmp- 、后面不是进程号-线程号的：可能是用户自己的技能
                     os.path.join("/skills", "cleanup.old-scripts", "SKILL.md"),
                     os.path.join("/skills", "sheet.tmp", "SKILL.md")):
        assert not SR._zcode_managed_key(not_ours, root), not_ours


def test_merge_leaves_alone_an_entry_that_only_looks_like_ours():
    """后缀大小写不同的条目不是本工程写的：哪怕它的文件已经不在，也不许当死条目清掉。"""
    root = os.path.abspath("/skills")
    theirs = os.path.join(root, "foo.DISABLED", "SKILL.md")
    current = {"skills": {"roots": ["/skills"]}, "skill": {theirs: {"enable": False}}}
    assert SR.merge_zcode_user_config(current, "/skills", []) == (current, [])


def test_the_hidden_list_names_disabled_and_leftover_directories_as_they_are_on_disk(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    _skill_dir(skills / "enabled")
    _skill_dir(skills / "Foo.disabled")          # 磁盘上的真实写法是大写开头的
    _skill_dir(skills / "docx.fc-old-7")         # 内置技能同步被中断留下的
    _skill_dir(skills / "pdf.fc-tmp-9")
    _skill_dir(skills / "pdf.old-4242-17")       # 技能更新时换下来的旧副本没删掉
    _skill_dir(skills / "docx.tmp-1000-2000")    # 技能安装下到一半被中断
    # 不是本工程写的那种：名字里只有 .old- / .tmp-、后面不是「进程号-线程号」的，写法只差
    # 大小写的——都可能是用户自己的技能，不许当成残留。（磁盘不分大小写：大写写法的
    # 那两个得另起名字，才与小写的那个不是同一个目录）
    for nm in ("cleanup.old-scripts", "sheet.tmp", "pdf.new-4242-17",
               "xlsx.OLD-7-8", "ppt.TMP-9-9"):
        _skill_dir(skills / nm)
    (skills / "empty.disabled").mkdir()
    (skills / "notes.disabled").mkdir()
    (skills / "notes.disabled" / "readme.txt").write_text("x", encoding="utf-8")
    (skills / "pdf.old-1-2").mkdir()             # 残留目录但没有 SKILL.md：没什么可加载的
    want = ["Foo.disabled", "docx.fc-old-7", "docx.tmp-1000-2000",
            "pdf.fc-tmp-9", "pdf.old-4242-17"]
    assert SR._zcode_hidden_skill_files(str(skills)) == [
        str(skills / n / "SKILL.md") for n in want]
    # 目录名取磁盘上的写法：哪怕传进来的根是另一种大小写，拼出来的也得对得上
    assert SR._zcode_hidden_skill_files(str(skills).upper()) == [
        str(skills).upper() + os.sep + n for n in ("Foo.disabled" + os.sep + "SKILL.md",
                                                   "docx.fc-old-7" + os.sep + "SKILL.md",
                                                   "docx.tmp-1000-2000" + os.sep + "SKILL.md",
                                                   "pdf.fc-tmp-9" + os.sep + "SKILL.md",
                                                   "pdf.old-4242-17" + os.sep + "SKILL.md")]
    assert SR._zcode_hidden_skill_files(str(tmp_path / "no-such-root")) == []


def test_merge_switches_off_the_copies_an_interrupted_install_left_behind(tmp_path):
    """技能仓库自己安装留下的旧副本、暂存目录带着完整的 SKILL.md，frontmatter 里的名字
    还是原名；ZCode 发现技能时按路径去重不按名字，不写禁用开关，会话里同一个技能就有
    两份。隐藏清单与死条目清理用的是同一个判据：残留清掉之后开关跟着撤。"""
    skills = tmp_path / "skills"
    skills.mkdir()
    for nm in ("pdf", "pdf.old-4242-17", "docx.tmp-1000-2000", "cleanup.old-scripts"):
        _skill_dir(skills / nm)
    hidden = SR._zcode_hidden_skill_files(str(skills))
    assert [os.path.basename(os.path.dirname(h)) for h in hidden] == [
        "docx.tmp-1000-2000", "pdf.old-4242-17"], "名字里只有 .old- 的那个不是残留：不开关"
    new, changed = SR.merge_zcode_user_config({}, str(skills), hidden)
    assert new["skill"] == {h: {"enable": False} for h in hidden}
    assert changed == ["skills", "skill"]
    for nm in ("pdf.old-4242-17", "docx.tmp-1000-2000"):
        shutil.rmtree(skills / nm)
    new, changed = SR.merge_zcode_user_config(new, str(skills),
                                              SR._zcode_hidden_skill_files(str(skills)))
    assert "skill" not in new and changed == ["skill"], "残留清掉了，开关一并撤"


def test_discarding_an_old_copy_that_cannot_be_removed_leaves_a_trace(tmp_path, monkeypatch, caplog):
    """更新技能时换下来的旧副本删不掉（目录被占）不许静默：它留在技能根下，要有一条
    告警。删掉了就不报——证明这条告警不是逢删必报。"""
    import logging
    old = tmp_path / "skills" / "pdf.old-4242-17"
    old.mkdir(parents=True)
    (old / "SKILL.md").write_text("---\nname: pdf\n---\n正文\n", encoding="utf-8")
    monkeypatch.setattr(SR.shutil, "rmtree", lambda p, **kw: None)      # 目录被占着：删不动
    with caplog.at_level(logging.WARNING):
        SR._discard_old_copy(str(old))
    assert "旧副本没删掉" in caplog.text and str(old) in caplog.text
    assert "正文" not in caplog.text, "只报路径，不带文件内容"
    logged = len(caplog.records)
    monkeypatch.undo()
    with caplog.at_level(logging.WARNING):
        SR._discard_old_copy(str(old))          # 真删：删掉了就不报
    assert not os.path.lexists(str(old)) and len(caplog.records) == logged


def _abspath(p):
    return os.path.abspath(str(p))


def test_sync_lands_the_config_under_a_private_home_and_is_idempotent(monkeypatch, tmp_path):
    skills, _ = _sandbox(monkeypatch, tmp_path)
    _skill_dir(skills / "foo.disabled")
    home = tmp_path / "home"
    cfg = home / ".zcode" / "cli" / "config.json"
    assert SR.sync_zcode_user_config(str(home)) == ["skills", "skill"]
    first = _read(cfg)
    assert json.loads(first.decode("utf-8")) == {
        "skills": {"roots": [_abspath(skills)]},
        "skill": {_abspath(skills / "foo.disabled" / "SKILL.md"): {"enable": False}}}
    assert first[:3] != b"\xef\xbb\xbf", "写出的配置不带 BOM"
    assert SR.sync_zcode_user_config(str(home)) == [], "已经一致就不再写"
    assert _read(cfg) == first


def test_sync_merges_into_a_config_that_is_already_there(monkeypatch, tmp_path):
    skills, _ = _sandbox(monkeypatch, tmp_path)
    home = tmp_path / "home"
    cfg = home / ".zcode" / "cli" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_bytes(b"\xef\xbb\xbf" + json.dumps({      # 带 BOM 的合法配置也要读得出来
        "permission": {"mode": "yolo"},
        "skills": {"roots": ["/theirs/skills"], "enabled": True},
        "mcp": {"servers": {"harness": {"type": "stdio", "command": "old"}}},
    }).encode("utf-8"))
    assert SR.sync_zcode_user_config(str(home)) == ["skills"]
    d = json.loads(_read(cfg).decode("utf-8"))
    assert d["permission"] == {"mode": "yolo"}
    assert d["skills"] == {"roots": ["/theirs/skills", _abspath(skills)], "enabled": True}
    assert d["mcp"]["servers"]["harness"]["command"] == "old", "协议下发之外的东西不动"


def test_sync_rebuilds_a_key_whose_shape_is_wrong_only_when_it_has_something_to_write(
        monkeypatch, tmp_path):
    skills, _ = _sandbox(monkeypatch, tmp_path)
    home = tmp_path / "home"
    cfg = home / ".zcode" / "cli" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"skills": "oops", "skill": [], "permission": {"mode": "yolo"}}),
                   encoding="utf-8")
    # skills 段的类型不对：重建成只有根的那一段。skill 段的类型也不对，但没有东西
    # 要写：不动它
    assert SR.sync_zcode_user_config(str(home)) == ["skills"]
    assert json.loads(_read(cfg).decode("utf-8")) == {
        "skills": {"roots": [_abspath(skills)]}, "skill": [], "permission": {"mode": "yolo"}}
    # 有了要写的禁用开关，坏掉的 skill 段才被换成有效的
    _skill_dir(skills / "foo.disabled")
    assert SR.sync_zcode_user_config(str(home)) == ["skill"]
    assert json.loads(_read(cfg).decode("utf-8")) == {
        "skills": {"roots": [_abspath(skills)]},
        "skill": {_abspath(skills / "foo.disabled" / "SKILL.md"): {"enable": False}},
        "permission": {"mode": "yolo"}}


@pytest.mark.parametrize("broken", [b"{", b"", b"[1, 2, 3]", b"\xff\xfe garbage"])
def test_sync_writes_nothing_when_it_cannot_read_the_config(monkeypatch, tmp_path, broken):
    """读不出来就一个字不写：否则往下补键落盘，等于把用户的配置换成只剩这两项的空壳。"""
    skills, _ = _sandbox(monkeypatch, tmp_path)
    _skill_dir(skills / "foo.disabled")            # 有该写的东西，也不许写
    home = tmp_path / "home"
    cfg = home / ".zcode" / "cli" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_bytes(broken)
    assert SR.sync_zcode_user_config(str(home)) is None
    assert _read(cfg) == broken
    assert sorted(os.listdir(cfg.parent)) == ["config.json"], "不留临时文件"


def test_disabling_a_skill_switches_it_off_for_zcode_too(monkeypatch, tmp_path):
    skills, data = _sandbox(monkeypatch, tmp_path)
    _skill_dir(skills / "foo")
    home = data / "zcode" / "sessions" / "s1" / "home"       # 会话私有 home
    assert SR.sync_zcode_user_config(str(home)) == ["skills"], "铺会话环境时落的"
    cfg = home / ".zcode" / "cli" / "config.json"
    assert SR.disable("foo", True) == {"ok": True}
    assert not (skills / "foo").exists() and (skills / "foo.disabled" / "SKILL.md").is_file()
    assert json.loads(_read(cfg).decode("utf-8")) == {
        "skills": {"roots": [_abspath(skills)]},
        "skill": {_abspath(skills / "foo.disabled" / "SKILL.md"): {"enable": False}}}
    assert SR.disable("foo", False) == {"ok": True}
    assert json.loads(_read(cfg).decode("utf-8")) == {
        "skills": {"roots": [_abspath(skills)]}}, "启用之后那个开关跟着撤"


def test_disabling_still_works_when_no_private_home_exists_yet(monkeypatch, tmp_path):
    skills, data = _sandbox(monkeypatch, tmp_path)
    _skill_dir(skills / "foo")
    assert SR.disable("foo", True) == {"ok": True}
    assert (skills / "foo.disabled" / "SKILL.md").is_file()
    assert not (data / "zcode").exists(), "没有已铺的私有 home 就什么都不建"


def test_a_broken_private_home_does_not_stop_the_others(monkeypatch, tmp_path):
    skills, data = _sandbox(monkeypatch, tmp_path)
    _skill_dir(skills / "foo.disabled")
    homes = []
    for sid in ("s1", "s2"):
        home = data / "zcode" / "sessions" / sid / "home"
        home.mkdir(parents=True)
        homes.append(home)
    (homes[0] / ".zcode" / "cli").mkdir(parents=True)
    (homes[0] / ".zcode" / "cli" / "config.json").write_bytes(b"{")
    (data / "zcode" / "sessions" / "s3").mkdir(parents=True)
    (data / "zcode" / "sessions" / "s3" / "home").write_text("不是目录", encoding="utf-8")
    assert sorted(map(os.path.normcase, SR._zcode_private_homes())) == sorted(
        os.path.normcase(str(h)) for h in homes)
    assert SR.sync_zcode_session_homes() == 1, "坏掉的那个跳过，好的那个照刷"
    assert _read(homes[0] / ".zcode" / "cli" / "config.json") == b"{"
    assert json.loads(_read(homes[1] / ".zcode" / "cli" / "config.json").decode("utf-8")) == {
        "skills": {"roots": [_abspath(skills)]},
        "skill": {_abspath(skills / "foo.disabled" / "SKILL.md"): {"enable": False}}}


def test_a_home_being_deleted_is_left_alone_by_the_sync(monkeypatch, tmp_path):
    """删会话删到一半时，技能启停触发的全量同步不许把配置写回这个 home：建出来的目录
    挡住删除，留下带着令牌复制件的半截目录。登记过的 home 同步一律跳过——连目录都
    不建；撤销只有「删干净了」与「又铺成了活会话的」两个时刻。"""
    monkeypatch.setattr(SR, "_ZCODE_RETIRED_HOMES", set())
    skills, data = _sandbox(monkeypatch, tmp_path)
    _skill_dir(skills / "foo.disabled")
    dying = data / "zcode" / "sessions" / "s1" / "home"
    live = data / "zcode" / "sessions" / "s2" / "home"
    for h in (dying, live):
        h.mkdir(parents=True)
    assert SR.sync_zcode_session_homes() == 2, "对照：没登记的两个都刷"
    cfg = dying / ".zcode" / "cli" / "config.json"
    before = _read(cfg)
    _skill_dir(skills / "bar.disabled")            # 这下有该写进去了
    SR.retire_zcode_home(str(dying))
    assert SR.sync_zcode_session_homes() == 1, "登记过的那个不刷，另一个照刷"
    assert _read(cfg) == before and SR.sync_zcode_user_config(str(dying)) is None
    assert sorted(os.listdir(dying)) == [".zcode"], "一个字不写，也不多建什么"
    SR.revive_zcode_home(str(dying))
    assert SR.sync_zcode_user_config(str(dying)) == ["skill"], "撤销登记之后照常对齐"
    # 没删干净的样子：home 这一层已经不在了。登记不许因此作废——不然同步立刻把它建回来
    SR.retire_zcode_home(str(dying))
    shutil.rmtree(dying)
    assert SR.sync_zcode_user_config(str(dying)) is None and not dying.exists()
    assert SR.sync_zcode_session_homes() == 1, "另一个还在：它照常"


def test_the_retirement_waits_for_a_sync_in_progress(tmp_path):
    """登记与同步走同一把锁：登记之前开始的同步已经做完，登记之后开始的才会被挡住。
    不然同步读到一半、删除已经开始，写回去的那份正好落在删到一半的 home 里。"""
    home = str(tmp_path / "home")
    done = []
    t = threading.Thread(target=lambda: (SR.retire_zcode_home(home), done.append(1)))
    SR._ZCODE_CFG_LOCK.acquire()
    try:
        t.start()
        t.join(0.3)
        assert not done, "锁在别人手里：登记必须等着"
    finally:
        SR._ZCODE_CFG_LOCK.release()
        t.join(5)
    assert done == [1] and SR.sync_zcode_user_config(home) is None


# ---------------------------------------------------------------- 删会话与技能同步：跨进程
# 删会话在 worker，技能启停触发的全量同步在主进程：两个进程各有一张登记表、各有一把
# threading.Lock。这件事在单进程里怎么测都是绿的，所以用真子进程扮演另一边的那个进程。

_PEER = r'''
import os, sys
from src.harness import skills_repo as SR
home, what = sys.argv[1], sys.argv[2]
fd = None
if what == "retire":                     # 扮演 worker：登记这个 home 正在删
    SR.retire_zcode_home(home)
elif what == "hold":                     # 扮演「另一个进程正持着同步的锁」
    fd = SR._xlock(os.path.join(SR._zcode_sessions_dir(), SR._ZCODE_SYNC_LOCK), 5)
    assert fd is not None and fd >= 0, "子进程没拿到锁：%r" % fd
print("ready", flush=True)               # 这一行之前该做的都做完了
sys.stdin.readline()                     # 等父进程验证完再退
if fd is not None:
    SR._xunlock(fd)
'''


class _Peer:
    """另一个进程：做完该做的打印 ready，然后停在 stdin 上等放行；with 结束时放行并收掉。"""

    def __init__(self, p):
        self.p = p

    def release(self):
        try:
            self.p.stdin.write("\n")
            self.p.stdin.flush()
        except (OSError, ValueError):
            pass

    def close(self):
        self.release()
        try:
            self.p.wait(30)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait(10)
        return self.p.stderr.read()


def _start_peer(home, what):
    """起「另一个进程」。它与本进程共用同一个沙箱（FC_STATE_DIR 相同）——两个进程要看到
    同一份标记与同一把锁。起之前用相同的环境让一个探针自报路径：都在工程 .temp 之下、
    且与本进程是同一个沙箱才起。"""
    from src import app_state as st
    env = {k: os.environ[k] for k in _CHILD_SYS_ENV if os.environ.get(k)}
    env.update({"FC_TEST_CHILD": "1",             # 血缘标记：这个子进程是测试起的
                # 与本进程同一个沙箱：FC_STATE_DIR 是隔离根本身（HOME_DIR 就是它），不是数据目录
                "FC_STATE_DIR": os.environ.get("FC_STATE_DIR") or st.HOME_DIR,
                "PYTHONPATH": ROOT, "PYTHONIOENCODING": "utf-8"})
    seen = [ln.strip() for ln in _run_child([sys.executable, "-c", _SELF_REPORT], env, ROOT).stdout.splitlines()
            if ln.strip()]
    temp_root = _realpath(os.path.join(ROOT, ".temp"))
    mine = [st.HOME_DIR, st.DATA_DIR, st.CONFIG_FILE]
    if not (len(seen) == 5 and all(_realpath(x).startswith(temp_root + os.sep) for x in seen)
            and [seen[0], seen[1], seen[3]] == mine):
        pytest.fail("隔离没有生效，不起另一个进程：自报=%r（本进程 %r）" % (seen, mine))
    p = subprocess.Popen([sys.executable, "-c", _PEER, home, what], cwd=ROOT, env=env,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", errors="replace")
    line = []
    t = threading.Thread(target=lambda: line.append(p.stdout.readline()), daemon=True)
    t.start()
    t.join(90)
    if not line or line[0].strip() != "ready":
        p.kill()
        pytest.fail("另一个进程没有就绪：stdout=%r stderr=%s" % (line, p.stderr.read()[-600:]))
    return _Peer(p)


def test_another_process_sees_that_a_home_is_being_deleted(monkeypatch, tmp_path):
    """worker 登记的「正在删」，主进程的同步必须看得到——两边各有一张进程内的表，只靠它
    的话主进程那张永远是空的。登记落在磁盘上（被删的会话目录之外）；没删干净就一直留着，
    连 worker 自己重启过之后仍然挡得住。"""
    monkeypatch.setattr(SR, "_ZCODE_RETIRED_HOMES", set())
    skills = tmp_path / "skills"
    _skill_dir(skills / "foo")
    monkeypatch.setattr(SR, "_SKILLS_DIR", str(skills))
    dying, live = str(tmp_path / "sess-dying" / "home"), str(tmp_path / "sess-live" / "home")
    peer = _start_peer(dying, "retire")
    try:
        assert SR._ZCODE_RETIRED_HOMES == set(), "本进程的表是空的：下面靠的不可能是它"
        assert SR.sync_zcode_user_config(dying) is None and not os.path.exists(dying), \
        "另一个进程正在删的 home 被同步建了回来"
        assert SR.sync_zcode_session_homes() == 0
        assert os.path.isfile(SR._retire_mark(dying))
    finally:
        err = peer.close()
    assert not err, err[-600:]
    # 登记的那个进程已经退了，它的表跟着没了：磁盘上的标记还在，照样挡
    assert SR.sync_zcode_user_config(dying) is None and not os.path.exists(dying)
    # 对照：没登记的 home 同一套同步写得进去——比对函数会报不同
    assert SR.sync_zcode_user_config(live) == ["skills"]
    assert os.path.isfile(os.path.join(live, ".zcode", "cli", "config.json"))
    SR.revive_zcode_home(dying)
    assert not os.path.exists(SR._retire_mark(dying))
    assert SR.sync_zcode_user_config(dying) == ["skills"], "撤销登记之后照常对齐"


def test_the_config_write_waits_while_another_process_holds_the_lock(monkeypatch, tmp_path):
    """同步的「查登记—读—改—写」与登记共用一把跨进程的锁：另一个进程持着的时候不写
    （登记是「先查后写」的两步，不互斥的话查完之后那一边刚登记，写回去的正是要挡的）。
    等不到只是这一次不对齐，没有后果；那一边松了锁就照常写。"""
    monkeypatch.setattr(SR, "_XLOCK_WAIT_SYNC", 0.4)
    skills = tmp_path / "skills"
    _skill_dir(skills / "foo")
    monkeypatch.setattr(SR, "_SKILLS_DIR", str(skills))
    home = str(tmp_path / "sess-x" / "home")
    peer = _start_peer(home, "hold")
    try:
        assert SR.sync_zcode_user_config(home) is None and not os.path.exists(home), \
        "另一个进程持着锁，同步还是写了"
    finally:
        err = peer.close()
    assert not err, err[-600:]
    assert SR.sync_zcode_user_config(home) == ["skills"], "锁松开之后照常写"


def test_retiring_takes_the_same_lock_as_the_sync(monkeypatch, tmp_path):
    """登记走的是同一把锁：另一个进程持着时它会等；等不到就如实抛（本进程的表已经记上），
    由调用方决定要不要继续删——不许悄悄当成登记成功了。"""
    monkeypatch.setattr(SR, "_ZCODE_RETIRED_HOMES", set())
    monkeypatch.setattr(SR, "_XLOCK_WAIT_RETIRE", 0.4)
    home = str(tmp_path / "sess-y" / "home")
    peer = _start_peer(home, "hold")
    try:
        with pytest.raises(OSError):
            SR.retire_zcode_home(home)
    finally:
        err = peer.close()
    assert not err, err[-600:]
    assert SR._ZCODE_RETIRED_HOMES and not os.path.exists(SR._retire_mark(home)), \
        "等不到锁：本进程的表记上了，磁盘上的标记没放成"
    SR.retire_zcode_home(home)
    assert os.path.isfile(SR._retire_mark(home))


def test_the_private_homes_are_looked_up_under_the_zcode_root_not_the_data_dir(monkeypatch, tmp_path):
    """会话私有 home 在 ZCode 的数据根下，那个根固定在工具目录的数据目录、不从数据目录推
    （zcode_launch_cfg.tool_root）。用户把数据目录改到别处之后两边是分开的：要找的是前者的；
    数据目录下碰巧长得一样的目录不算。找错的后果不是「少个清单」——技能启停后要靠它把新的
    技能根 / 禁用标记写进已有会话的配置，找错了地方那些会话再也对不齐。"""
    from src.harness import zcode_launch_cfg as ZL
    tool, moved = tmp_path / "tool-data", tmp_path / "moved-data"
    # 只换 zcode_launch_cfg 手里那份 app_state：两个目录刻意分开，谁也不在谁之下
    monkeypatch.setattr(ZL, "_st", types.SimpleNamespace(TOOL_DATA_DIR=str(tool)))
    # skills_repo 找私有 home 直接读 app_state.TOOL_DATA_DIR（同一个根，不 import zcode_launch_cfg）
    monkeypatch.setattr("src.app_state.TOOL_DATA_DIR", str(tool))
    monkeypatch.setattr(SR, "DATA_DIR", str(moved))
    skills = tmp_path / "skills"
    _skill_dir(skills / "foo.disabled")
    monkeypatch.setattr(SR, "_SKILLS_DIR", str(skills))
    real = tool / "zcode" / "sessions" / "s1" / "home"       # 铺会话时落在 ZCode 数据根下
    decoy = moved / "zcode" / "sessions" / "s9" / "home"     # 数据目录下碰巧一样的布局
    for h in (real, decoy):
        h.mkdir(parents=True)
    found = [os.path.normcase(p) for p in SR._zcode_private_homes()]
    assert found == [os.path.normcase(str(real))], "找到的是 ZCode 数据根下那个，数据目录下的不算"
    assert found == [os.path.normcase(os.path.join(ZL.tool_root(), "sessions", "s1", "home"))], \
        "与 zcode_launch_cfg 铺会话用的是同一个根"
    # 找到了才会同步：ZCode 数据根下那个被刷，数据目录下那个一个字不动
    assert SR.sync_zcode_session_homes() == 1
    assert json.loads(_read(real / ".zcode" / "cli" / "config.json").decode("utf-8")) == {
        "skills": {"roots": [_abspath(skills)]},
        "skill": {_abspath(skills / "foo.disabled" / "SKILL.md"): {"enable": False}}}
    assert os.listdir(decoy) == [], "数据目录下那个没被当成会话的 home"


def test_the_sandbox_this_file_writes_to_is_off_the_c_drive(tmp_path):
    """上面这些用例都往 tmp_path 写：它自己报出来的位置不能在 C 盘。"""
    assert os.path.splitdrive(str(tmp_path))[0].lower() != "c:", tmp_path
