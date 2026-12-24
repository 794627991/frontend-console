# -*- coding: utf-8 -*-
"""eventlog 域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。

会话事件溯源层：契约层、零耦合（只用 app_state 的数据目录）。harness 会话
（worker 进程）写事件，主进程在数据目录迁移等场景读它——store/log/truncate/types
两个进程都加载，是纯能力插件（process="both"）。

日志查看族（/api/log*、/api/replay*、
/api/backend_log*、/api/file_info 等 23 条）下沉进本域的 ui_routes.py，按角色拆
第二个插件 eventlog-ui（main 侧——worker 不需要日志查看界面；清单里这些 URL 也
只在 main 出现）。它对 term / editor 的依赖走能力表（见 ui_routes 的 docstring）。
"""
from src.core.plugin import Plugin

# 域外公开子模块清单：四个模块全部对外（域外 src 代码与 tests 都按子模块导入，
# 见 __init__.py 的说明——「唯一公开入口」的封装由本清单表达）。
# ui_routes 为域内私有实现，域外只通过 /api/log* 等路由访问。
EXPORTS = ("log", "store", "truncate", "types")

PLUGINS = [
    Plugin(
        name="eventlog",
        title="会话事件溯源",
        # store 给 res 的数据目录迁移补绑经能力表取用（两个进程都挂）
        provides=("store",),
        process="both",
    ),
    Plugin(
        name="eventlog-ui",
        title="日志查看",
        blueprints=("src.eventlog.ui_routes:log_bp",),
        process="main",
    ),
]
