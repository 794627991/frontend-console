# -*- coding: utf-8 -*-
"""终端连接域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。

连接类（serial/ssh/telnet/shell）由 routes.py 的 /api/connect 路由实例化；
积木 2.0 批 3 起路由本身也挂在本域（term_bp，server.py 不再直挂）。
"""
from src.core.plugin import Plugin

# 域外公开子模块清单：
#   routes      - 终端路由组（/api/ports、/api/connect、send/buffer/stream、cmd_lib）；
#                 close_all_ports 的调用方是 main.py 的退出链（src/main.py）
#   其余为连接类与 ANSI 工具，供域内 routes 与 harness 的 AI 会话取用
EXPORTS = (
    "ansi_utils",
    "base_conn",
    "routes",
    "serial_conn",
    "shell_conn",
    "ssh_conn",
    "telnet_conn",
)

PLUGIN = Plugin(
    name="term",
    title="终端连接",
    blueprints=("src.term.routes:term_bp",
                "src.term.ai_api:ai_bp"),   # 积木 2.0 批 3：AI 的串口遥控 API 下沉
    provides=("routes",),
    process="main",
)
