# -*- coding: utf-8 -*-
"""资源与依赖域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。"""
from src.core.plugin import Plugin

# 域外公开子模块清单：
#   res_api        - 蓝图本体（/api/resources/*）
#   res_boot       - app_dir / 探测函数，被 doc / net / claude 等多处复用
#   res_install    - 在线/离线安装原语，build.py 与 tools/fetch_doc_tools.py 复用
#   fcpk           - 资源包格式（vcs/remote 取口令）
#   mirrors        - 镜像源注册表（claude_setup 复用）
#   deps_bootstrap - main.py 引导期依赖自检
#   data_hygiene   - 数据卫生（server / harness / downloads 调用）
# _fcpk_key 为构建期生成的密钥模块，不对外（fcpk._password 包内取用）。
EXPORTS = ("res_api", "res_boot", "res_install", "fcpk", "mirrors",
           "deps_bootstrap", "data_hygiene")

PLUGIN = Plugin(
    name="res",
    title="资源与依赖",
    blueprints=("src.res.res_api:res_bp",),
    process="main",
)
