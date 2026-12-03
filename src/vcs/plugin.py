# -*- coding: utf-8 -*-
"""版本控制域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。"""
from src.core.plugin import Plugin

# 域外公开子模块清单：vcs 完全自封闭，不对外暴露内部模块
EXPORTS = ()

PLUGIN = Plugin(
    name="vcs",
    title="版本控制",
    blueprints=("src.vcs.api:vcs_bp",),   # 路由 /api/vcs/*
    # 积木 2.0：vcs/api.py 顶层 import editor.file_tree（工程根目录门卫）——缺了 editor
    # 本域的蓝图模块根本导入不了。写明 requires，让失败发生在挂载期、由 registry
    # 接住并记成「依赖缺失」，而不是一个裸 ImportError
    requires=("editor",),
    process="main",
)
