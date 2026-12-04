# -*- coding: utf-8 -*-
"""文档域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。"""
from src.core.plugin import Plugin

# 域外公开子模块清单：doc_store（状态/内部密钥）、doc_tools（工具链探测与 PATH 注入）；
# doc_anchor 与 doc_api 为域内私有实现，域外只通过 /api/doc/* 路由访问。
EXPORTS = ("doc_store", "doc_tools")

PLUGIN = Plugin(
    name="doc",
    title="文档预览与工具链",
    blueprints=("src.doc.doc_api:bp",             # 路由 /api/doc/*
                "src.doc.office_routes:office_bp"),   # 积木 2.0 批 3：/api/office/* 下沉
    provides=("doc_store", "doc_tools"),   # 积木 2.0：res 域经能力表取用
    process="main",
)
