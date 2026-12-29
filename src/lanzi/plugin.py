# -*- coding: utf-8 -*-
"""lanzi 域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。

Lanzi 专栏（登录 / 额度 / SSO）与 HikLink 机器人，worker 进程承载
（进程隔离：机器人与 harness 会话同进程直调，主进程只挂 307 兜底重定向）。
requires harness：lanzi_bp 一直挂在 harness_bp 之后；机器人复用 harness 的
会话（lanzi/bot.py 的 _session() 延迟导入——两个域互相延迟依赖，顶层互不导入）。
CLAUDE_INLINE=1 时主进程用 load_all(None) 原位挂上。
"""
from src.core.plugin import Plugin

# 域外公开子模块清单（按域外 src 代码的实际导入；tests 不受此约束）：
#   api      - 对外稳定门面：net/proxy 取上游判定 / 额度状态一律走它
#   bot      - HikLink 机器人（harness / claude / worker_app / 主进程自恢复）
#   routes   - lanzi_bp
#   state    - 凭据与登录态（数据目录迁移时经 app_state 的补绑登记改指新目录）
#   gateway  - 内网模型网关的缺省值（纯常量：harness 的方案体系、net 的代理兜底取它）
#   gateway_guard - 网关请求体护栏（纯函数：net 的代理发往网关前按字节瘦身——
#                   把最旧的图片/超大块换成占位文本，避免撞网关 20 MB 死线；网关
#                   仍回 400 so-large 时再瘦一次重发）
# config / menu / quota / sso / worker 为域内私有实现。
EXPORTS = ("api", "bot", "routes", "state", "gateway", "gateway_guard")

PLUGIN = Plugin(
    name="lanzi",
    title="Lanzi 专栏与 HikLink 机器人",
    blueprints=("src.lanzi.routes:lanzi_bp",),
    requires=("harness",),
    # 积木 2.0：harness / net 经能力表取机器人、门面与网关缺省值（harness ⇄ lanzi 互相
    # 延迟依赖，那一侧对 lanzi 是可选的：查不到就当机器人没在跑、缺省端点用通用值）
    provides=("api", "bot", "gateway", "gateway_guard"),
    process="worker",
)
