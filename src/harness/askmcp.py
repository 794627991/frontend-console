# -*- coding: utf-8 -*-
"""harness 这一个 MCP server（ask_user、团队工具）怎么挂进会话。

两种挂法共用同一份 server 规格（命令、参数、环境变量）——哪个会话带哪些工具
在这里裁剪：团队工具按会话的团队身份给。

  · --mcp-config 文件（_ask_mcp_cfg_path）：每次启动会话覆写一份到状态目录的
    harness_ask/ 下，把文件路径交给 CLI。
  · 协议下发（zcode_mcp_servers）：ZCode 建会话时随 mcpServers 数组给，不落盘。
"""
import json
import os
import sys
import logging
log = logging.getLogger(__name__)
from .. import app_state as _st
from .consts import _SRC_DIR


def _harness_server_spec(sid, perm="auto", team_role=None):
    """harness server 的 (command, args, env)。两种挂法共用这一份，免得两边的
    环境变量各写各的、慢慢漂移。perm / team_role 的含义同 _ask_mcp_cfg_path。"""
    # 打包后 src 不在磁盘上：改用 exe 自己的 --mcp-ask 模式
    if getattr(sys, "frozen", False):
        ask_cmd, ask_args = sys.executable, ["--mcp-ask"]
        _pyroot = ""
    else:
        ask_cmd = (sys.executable or "python")
        ask_args = [os.path.join(_SRC_DIR, "harness", "ask_mcp.py").replace("\\", "/")]
        # server 脚本开头就 `from src import app_state`，而它是以会话的工程目录
        # 为 cwd 被拉起的，脚本模式下 sys.path[0] 只有脚本自己的目录——工具根不在
        # 搜索路径上，import 失败，进程启动即退。宿主对起不来的 MCP 只表现为
        # 「少一个工具」、不报错。所以显式把工具根放进子进程的 PYTHONPATH，别赌 cwd。
        _pyroot = os.path.dirname(_SRC_DIR).replace("\\", "/")
    env = {"HARNESS_SID": sid, "HARNESS_PERM": perm}
    if team_role in ("lead", "member"):
        env["HARNESS_TEAM_ROLE"] = team_role
        if team_role == "member":
            env["HARNESS_ASK"] = "0"
    if _pyroot:
        env["PYTHONPATH"] = _pyroot
    return ask_cmd, ask_args, env


def _ask_mcp_cfg_path(sid, perm="auto", team_role=None):
    """写本会话的 --mcp-config 文件，返回它的路径；写不了返回 None。

    perm：会话权限模式（auto / confirm），经 HARNESS_PERM 传给 ask_user MCP。
    team_role：给了就带团队工具——"lead" 是团队负责人的会话，"member" 是团队成员的会话；
    None 是没开团队的会话，不带。成员会话不提供 ask_user：用户看不到成员的输出，
    成员有要问的写进 team_report，由负责人转达。
    返回的路径用正斜杠：cmd.exe shim 会吞反斜杠转义，JSON 里带 \\ 的 Windows 路径经它
    传递后解析失败；把配置内联到命令行也不行，引号同样被吃掉，所以只能写成文件。
    """
    d = os.path.join(_st.STATE_DIR, "harness_ask")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        return None
    ask_cmd, ask_args, ask_env = _harness_server_spec(sid, perm, team_role)
    servers = {"harness": {"command": ask_cmd, "args": ask_args, "env": ask_env}}
    cfg = {"mcpServers": servers}
    p = os.path.join(d, "%s.json" % sid[:16])
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False)
    except Exception:
        return None
    return p.replace("\\", "/")


def team_tool_names(role):
    """某个角色能用的团队工具名（不带 mcp__harness__ 前缀）；不是团队角色，返回空表。

    调用方拿它拼 --allowedTools：预授权必须列全名，清单从这里出，不手抄。"""
    if role not in ("lead", "member"):
        return []
    from .team import mcp as _team_mcp
    return _team_mcp.tool_names(role)


# ---- ZCode 基座：建会话时经协议下发 MCP server ----

# 本工具本体那一个 server 的名字：与 mcp_server.py 的 serverInfo.name、
# claude_default.MCP_SERVER_NAME 是同一个。模型看到的工具全名 mcp__<server>__<tool>
# 由它拼出来，AI 浏览器的引导词与前端都按这个名字认，改名要同步三处。
TOOL_SERVER_NAME = "serial-console-pro"
# 本体 server 的单次调用上限（毫秒）。它有整段执行的浏览器步骤、动辄几分钟，而宿主
# 默认 30 秒就掐断。这个值同时也是它握手、列工具的超时——起不来时宿主要等这么久
# 才判死，所以只给确实需要的这一个 server；harness 的长等待工具改在工具自己的
# _meta 里声明（ask_mcp.WAIT_TIMEOUT_MS、team.mcp.WAIT_TIMEOUT_MS），握手仍是
# 默认超时。
TOOL_SERVER_TIMEOUT_MS = 600000

# 随下发一并写明的环境变量——防御性的，不改变现状：会话进程的环境里它们是真实值
# （APPDATA / LOCALAPPDATA 原样透传；FC_STATE_DIR 只有后端自己被隔离——测试、沙箱
# 实测——时才设，会话环境也带着它），这两个 server 继承到的已经是对的。它们是本工具
# 自己的进程：按 %APPDATA% 下的锚点 endpoint.json 找后端；后端被隔离时锚点、数据目录、
# 临时目录都该落回后端那个沙箱。写明是为了不依赖「会话环境永远带着它们」：
#   · 漏了 APPDATA（把它指到私有目录是隔离宿主往用户目录写东西的常见做法）：ask_user
#     直接报「连不上后端」，本体 server 更会当成「工具没开」去再拉起一个实例；
#   · 漏了 FC_STATE_DIR：MCP 子进程落到沙箱外，数据目录落回工具目录自己的 data\。
# 下发的 env 盖在继承的环境之上，写明了就不怕。走 --mcp-config 文件的那条路不写：
# 那条路的会话环境就是原样的。
_INHERITED_ENV_VARS = ("APPDATA", "LOCALAPPDATA", "FC_STATE_DIR")


def _text(v):
    return "" if v is None else str(v)


def _tool_server_spec():
    """本工具本体那一个 server 的 (command, args, env)。与 claude_default 写给外部
    Claude Code 的条目同款：源码形态跑 mcp_server.py，打包形态用 exe 的 --mcp。"""
    if getattr(sys, "frozen", False):
        return sys.executable, ["--mcp"], {"PYTHONIOENCODING": "utf-8"}
    return ((sys.executable or "python"),
            [os.path.join(_SRC_DIR, "harness", "mcp_server.py").replace("\\", "/")],
            {"PYTHONIOENCODING": "utf-8"})


def _zcode_stdio(name, spec, base_env=None, timeout_ms=None):
    """协议里的一条 stdio server。字段是协议写死的、多一个键整条请求就被拒：
    没有 type（带 command 就算 stdio）；args 与 env 都不能省，env 是 {name, value}
    的数组而不是对象。base_env 是随下发一并写明的环境变量（见 _INHERITED_ENV_VARS），
    排在 spec 自己的变量后面；同名的以 spec 为准。"""
    command, args, env = spec
    merged = dict(base_env or {})
    merged.update(env)
    server = {"name": name,
              "scope": "user",
              # 两个 server 都只说旧版协议：按 auto 协商时宿主会另起一个探针进程先试
              # 新版握手，白多一个进程
              "protocolVersion": "legacy",
              "command": command,
              "args": list(args),
              "env": [{"name": k, "value": v} for k, v in merged.items()]}
    if timeout_ms:
        server["timeoutMs"] = timeout_ms
    return server


def zcode_mcp_servers(sid, permission=None, team_role=None):
    """ZCode 建会话时 session/create（以及 session/resume）的 mcpServers 数组。

    纯计算：不落盘、不探活，会话基座装没装都不影响。四条口径：
      · 两个 server 一起给。协议下发的 mcpServers 是**整体替换**宿主配置文件里的
        server，只给 harness 的话会话看不到本体的 browser_*，而 AI 浏览器的引导词
        正在教模型用它。
      · scope 一律 "user"。不标的话，用户项目配置里恰有同名条目时这条会被当成
        待信任的项目级 server，连不上。
      · resume 也要带同一份：不带同样算替换成空。
      · 两个 server 的环境里顺带写明后端进程自己的 APPDATA / LOCALAPPDATA /
        FC_STATE_DIR（防御性的，见 _INHERITED_ENV_VARS）。
    permission 是会话权限模式（auto / confirm），不给按 auto；team_role 给了就带
    团队工具（lead / member）、成员会话不提供 ask_user——同 _ask_mcp_cfg_path。
    """
    inherited = {k: os.environ[k] for k in _INHERITED_ENV_VARS if os.environ.get(k)}
    spec = _harness_server_spec(_text(sid), _text(permission) or "auto", team_role)
    return [_zcode_stdio("harness", spec, inherited),
            _zcode_stdio(TOOL_SERVER_NAME, _tool_server_spec(), inherited,
                         TOOL_SERVER_TIMEOUT_MS)]


def _how_it_is_started(server):
    """server 怎么起的，给 /mcp 清单用：脚本名（ask_mcp.py），或 exe 的模式开关（--mcp-ask）。"""
    first = server["args"][0]
    return first if first.startswith("-") else os.path.basename(first)


def mcp_list_lines(sid="", permission=None, team_role=None, session_known=True):
    """/mcp 命令展示的清单：第一行说明，之后每个 server 一行「名字: 怎么起的（有哪些工具）」。

    只列建会话时下发的 server（zcode_mcp_servers 给的那两个），**不报连接状态**：协议的
    mcp/list 查的是设置页那把共享租约，对会话级 server 恒报 disconnected，拿它当健康
    信号是错的；自己去探活又得拉子进程。所以这里如实写「只列清单、不探活」。
    每行第一个冒号在前 40 个字符内——前端按它把一行拆成两列，名字里别带冒号。
    session_known 为假（没给会话号，或会话不在）时 harness 的工具按没开团队的会话列。"""
    if session_known:
        note = "建会话时下发挂载的 MCP server；只列清单，不探活"
    else:
        note = ("建会话时下发挂载的 MCP server；只列清单，不探活。"
                "未指定会话，harness 的工具按没开团队的会话列")
    lines = ["说明: " + note]
    for server in zcode_mcp_servers(sid, permission, team_role):
        if server["name"] == "harness":
            tools = ([] if team_role == "member" else ["ask_user"]) + team_tool_names(team_role)
            what = "%d 个工具：%s" % (len(tools), "、".join(tools))
        else:
            from src.harness import mcp_server as _MS      # 只数工具表，不起进程
            what = "%d 个工具" % len(_MS._TOOLS)
        lines.append("%s: %s，%s" % (server["name"], _how_it_is_started(server), what))
    return lines
