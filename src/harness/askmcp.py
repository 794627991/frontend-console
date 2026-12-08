# -*- coding: utf-8 -*-
"""给每个会话写 --mcp-config：harness（ask_user、团队工具）与 vision（本地兜底识图）两个 MCP server。

文件落在状态目录的 harness_ask/ 下，每次启动会话覆写。哪个会话带哪些工具在这里裁剪：
团队工具按会话的团队身份给，识图按主会话的模型给。
"""
import json
import os
import sys
import logging
log = logging.getLogger(__name__)
from .. import app_state as _st
from .consts import _SRC_DIR
from .vision import _vision_load


def _ask_mcp_cfg_path(sid, perm="auto", include_vision=True, team_role=None):
    """写本会话的 --mcp-config 文件，返回它的路径；写不了返回 None。

    perm：会话权限模式（auto / confirm），经 HARNESS_PERM 传给 ask_user MCP。
    include_vision：要不要带本地兜底识图（analyze_image）。多模态模型直读图片、不走 MCP
    （用户拍板「多模态模型 MCP 直接不启用」）：主会话模型是多模态时传 False，这个工具从
    清单里整个消失，不留入口比不预授权干净；其余模型传 True。
    team_role：给了就带团队工具——"lead" 是团队负责人的会话，"member" 是团队成员的会话；
    None 是没开团队或识图后台会话，不带。成员会话不提供 ask_user：用户看不到成员的输出，
    成员有要问的写进 team_report，由负责人转达。
    返回的路径用正斜杠：cmd.exe shim 会吞反斜杠转义，JSON 里带 \\ 的 Windows 路径经它
    传递后解析失败；把配置内联到命令行也不行，引号同样被吃掉，所以只能写成文件。
    """
    d = os.path.join(_st.STATE_DIR, "harness_ask")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        return None
    # 打包后 src 不在磁盘上：改用 exe 自己的 --mcp-ask / --mcp-vision 模式
    if getattr(sys, "frozen", False):
        ask_cmd, ask_args = sys.executable, ["--mcp-ask"]
        vis_cmd, vis_args = sys.executable, ["--mcp-vision"]
        _pyroot = ""
    else:
        ask_cmd = vis_cmd = (sys.executable or "python")
        ask_args = [os.path.join(_SRC_DIR, "harness", "ask_mcp.py").replace("\\", "/")]
        vis_args = [os.path.join(_SRC_DIR, "harness", "vision_mcp.py").replace("\\", "/")]
        # 两个 server 脚本开头就 `from src import app_state`，而 claude 是以会话的工程目录
        # 为 cwd 拉起它们的，脚本模式下 sys.path[0] 只有脚本自己的目录——工具根不在搜索
        # 路径上，import 失败，进程启动即退。claude 对起不来的 MCP 只表现为「少一个工具」、
        # 不报错。所以显式把工具根放进子进程的 PYTHONPATH，别赌 cwd。
        _pyroot = os.path.dirname(_SRC_DIR).replace("\\", "/")
    ask_env = {"HARNESS_SID": sid, "HARNESS_PERM": perm}
    if team_role in ("lead", "member"):
        ask_env["HARNESS_TEAM_ROLE"] = team_role
        if team_role == "member":
            ask_env["HARNESS_ASK"] = "0"
    servers = {"harness": {
        "command": ask_cmd,
        "args": ask_args,
        "env": dict(ask_env,
                    **({"PYTHONPATH": _pyroot} if _pyroot else {})),
    }}
    # harness 之外再注入 vision（本地兜底识图）。识图的主通道是网关内置的
    # mcp__4_5v_mcp__analyze_image（服务端执行，无需本地配置）；本地版必须用另一个名字
    # mcp__vision__analyze_image——同名会被网关遮蔽成影子工具，网关失败时模型就没有第二条路。
    # 带不带 vision 随识图开关走，与引导词的开关同步。
    if include_vision and _vision_load()["enabled"]:
        servers["vision"] = {
            "command": vis_cmd,
            "args": vis_args,
            # HARNESS_SID：vision 进程按它认出这个会话用的是哪个方案，识图就用那一家的
            # 端点、密钥与识图模型（vision_mcp._session_source）
            # PYTHONIOENCODING：GBK 控制台下，中文的工具描述会乱码
            "env": dict({"PYTHONIOENCODING": "utf-8", "HARNESS_SID": sid},
                        **({"PYTHONPATH": _pyroot} if _pyroot else {})),
        }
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
