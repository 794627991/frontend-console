# -*- coding: utf-8 -*-
"""编辑器与代码导航域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。"""
from src.core.plugin import Plugin

# 域外公开子模块清单：
#   editor_files  - server.py 的迁移补绑与文本扩展名判定
#   file_tree     - vcs/api 与 data_hygiene 复用的根目录门卫与回收站
#   nav_index     - data_hygiene 清理导航库
#   nav_codegraph - claude_default / res_boot 探测与图谱注入
# hex_files / tree_search / notes_index / nav_api 均为域内私有实现。
EXPORTS = ("editor_files", "file_tree", "nav_codegraph", "nav_index")

PLUGIN = Plugin(
    name="editor",
    title="编辑器与代码导航",
    blueprints=(
        "src.editor.editor_files:edit_bp",
        "src.editor.hex_files:hex_bp",
        "src.editor.file_tree:tree_bp",
        "src.editor.tree_search:tree_search_bp",
        "src.editor.notes_index:notes_bp",
        "src.editor.nav_api:nav_bp",
    ),
    provides=("editor_files", "file_tree", "nav_index", "nav_codegraph"),
    # res 域经能力表取用 provides 里的模块；editor_files 另被 eventlog 的日志
    # 查看族取用（文件类型判定 _text_kind / _EXT_TEXT / _ext_of）
    process="main",
)
