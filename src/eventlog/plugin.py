# -*- coding: utf-8 -*-
"""eventlog 域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。

会话事件溯源层：契约层、零耦合（只用 app_state 的数据目录），没有 HTTP 面。
harness 会话（worker 进程）写事件，主进程在数据目录迁移等场景读它——所以是
两个进程都加载的纯能力插件（process="both"）。
"""
from src.core.plugin import Plugin

# 域外公开子模块清单：四个模块全部对外（域外 src 代码与 tests 都按子模块导入，
# 见 __init__.py 的说明——「唯一公开入口」的封装由本清单表达）。
EXPORTS = ("log", "store", "truncate", "types")

PLUGIN = Plugin(
    name="eventlog",
    title="会话事件溯源",
    process="both",
)
