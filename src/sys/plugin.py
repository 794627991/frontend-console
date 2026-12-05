# -*- coding: utf-8 -*-
"""系统域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。"""
from src.core.plugin import Plugin

# 域外公开子模块清单（本域没有内部私有实现，全部对外）：
#   updater      - 客户端升级器（server 的升级路由组）
#   update_server- 发布机升级分发门户（server 热加载开关）
#   secure_boot  - 包内资源自举解密（tools/encrypt_pkg 在 dev 引用）
#   file_assoc   - 文件关联蓝图 /api/assoc/*
#   cred_mirror  - 凭据镜像（server / worker 启动期拉起）
EXPORTS = ("updater", "update_server", "secure_boot", "file_assoc", "cred_mirror")

PLUGIN = Plugin(
    name="sys",
    title="系统（升级与关联）",
    blueprints=("src.sys.file_assoc:assoc_bp",
                "src.sys.update_routes:update_bp"),   # 积木 2.0 批 3：升级路由组下沉
    # updater：res 域经能力表取用；cred_mirror：主进程组装根启动期拉起镜像
    # （server.start_background，积木 2.0 的 B3：组装根不直接 import 业务域）
    provides=("updater", "cred_mirror"),
    process="main",
)
