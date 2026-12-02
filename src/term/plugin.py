# -*- coding: utf-8 -*-
"""终端连接域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。

纯能力插件、没有 HTTP 面：串口 / SSH / Telnet / 本地 shell 四种连接由
server.py 的 /api/connect 路由直接实例化（src.term.serial_conn 等）。
登记在这里是为了「有哪些积木」一眼可数，以及 requires 可引用它。
"""
from src.core.plugin import Plugin

# 域外公开子模块清单：终端连接能力供 server.py 路由直接实例化
EXPORTS = (
    "ansi_utils",
    "base_conn",
    "serial_conn",
    "shell_conn",
    "ssh_conn",
    "telnet_conn",
)

PLUGIN = Plugin(
    name="term",
    title="终端连接",
    process="main",
)
