# -*- coding: utf-8 -*-
"""资源与依赖域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。"""
from src.core.plugin import Plugin

# 域外公开子模块清单：
#   catalog        - 外部依赖的唯一清单（纯常量 + 纯函数；打包脚本与 worker 进程可直接导入）
#   res_runtime    - 工具目录里自带 / 装进来的运行时：在哪、PATH 怎么前置
#   res_api        - 蓝图本体（/api/resources/*）
#   res_boot       - app_dir / 探测函数，被 doc / net / claude 等多处复用
#   res_install    - 在线/离线安装原语，build.py 与 tools/fetch_doc_tools.py 复用
#   fcpk           - 资源包格式（vcs/remote 取口令）
#   mirrors        - 镜像源注册表（claude_setup 复用）
#   deps_bootstrap - main.py 引导期依赖自检
#   data_hygiene   - 数据卫生（server / harness / downloads 调用）
# _fcpk_key 为构建期生成的密钥模块，不对外（fcpk._password 包内取用）。
EXPORTS = ("res_api", "res_boot", "res_install", "fcpk", "mirrors", "catalog", "res_runtime",
           "deps_bootstrap", "data_hygiene")

PLUGIN = Plugin(
    name="res",
    title="资源与依赖",
    blueprints=("src.res.res_api:res_bp",
                "src.res.data_routes:data_bp"),   # 积木 2.0 批 3：数据目录迁移下沉
    # 挂载时同步把工具目录里的运行时（随包的 Node、装进来的 Git / Claude CLI）前置进
    # 本进程的 PATH——要在任何探测之前生效，所以不放启动后置钩子（那是延迟线程）
    setup="src.res.res_runtime:setup",
    # 积木 2.0：别的域经能力表取用的子模块——capability.require("res", "<名>")。
    # 挂载成功后才登记，res 目录不在时消费方查不到、走各自的降级（不是 ImportError）。
    # **不含 fcpk**：它顶层 import pycryptodome，缺这个依赖时会让整个 res 插件挂载
    # 失败（原来是资源包功能 503、其余照常）；vcs/remote 因此保留直接 import + try
    provides=("res_boot", "mirrors", "catalog", "res_runtime", "deps_bootstrap", "data_hygiene"),
    process="main",
)
