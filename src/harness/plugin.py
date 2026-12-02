# -*- coding: utf-8 -*-
"""harness 域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。

2026-12-02 用户令「没有 claude，全部靠到 harness 中去」：原 src/claude/ 域的七个模块
（ai_browser / claude_conn / claude_default / claude_sessions / claude_setup /
devtools_cdp / mcp_server）并入本域。本域因此横跨两个进程，按角色拆三个插件：

- harness          worker  会话引擎（harness_bp，/api/harness/*）。order=0：worker 的
                            蓝图注册顺序沿用改造前 worker_app.build_app 的手写顺序
                            （harness 最先，然后 proxy 系、claude_default、lanzi）。
- harness-browser  main    AI 浏览器（CDP 操作网页，/api/ai_browser/*）+ Claude 安装
                            引导（claude_setup_bp，a32x 起已无端点、保留注册仅为兼容）。
- harness-config   worker  Claude 默认环境 / API 配置（/api/claude/api_config|…）。
                            它的 re-point 队列与重试代理同进程才通（v4.0.0 进程隔离），
                            且必须排在 claude-proxy 之后——见 requires。

CLAUDE_INLINE=1 时主进程用 load_all(None) 全部挂上（排障通道）。
mcp_server / devtools_cdp / claude_conn / claude_sessions 是能力模块，没有 HTTP 面。
"""
from src.core.plugin import Plugin

# 域外公开子模块清单（按域外 src 代码的实际导入；tests 不受此约束）：
#   consts            - 会话表与上传目录等常量（lanzi / res / 主进程迁移补绑）
#   lifecycle         - 会话的建立/回收（lanzi 机器人）
#   session           - HarnessSession（lanzi 机器人）
#   meta              - 会话元数据（editor/file_tree 取历史 cwd）
#   roles             - 角色与模型档位
#   routes            - harness_bp
#   ask_mcp / vision_mcp / audit_hook - main.py 的三个子进程入口
#   subagent_watch    - worker_app 启动期拉起
#   skills_repo       - 技能仓库：路由在 server.py，**主进程侧**按需加载
#   snip              - 截图：main.py 的 --snip-grab 分派，**主进程侧**
#   version           - HARNESS_VERSION 单一源（server / worker 的启动时间线、build.py 盖章）
#   —— 以下自 src/claude/ 并入 ——
#   ai_browser        - 蓝图经 harness-browser 插件挂载（**主进程侧**）
#   claude_conn       - 可执行文件查找 / ConPTY（res 域安装器、term/shell_conn 的 _get_pty）
#   claude_default    - active_scheme_name / profile_ctx_window（worker 进程）
#   claude_sessions   - 技能清单（skills_repo 用）
#   claude_setup      - 运行时安装原语（res 域安装器复用）
#   mcp_server        - main.py 的 --mcp 入口、server 的工具清单
# devtools_cdp 不对外导出：调用方白名单只放 ai_browser（铁律：禁止裸连 CDP），
# 两者必须留在同一目录（闸门按同目录文件 + 模块名末段判）。
# 其余（askmcp / audit / bridges / models / prompts / transcript / vision / v4feed /
# v4hub / v4proto / subagent_projection / subagent_readmodel）为域内私有实现。
EXPORTS = (
    "ai_browser", "ask_mcp", "audit_hook", "claude_conn", "claude_default",
    "claude_sessions", "claude_setup", "consts", "lifecycle", "mcp_server", "meta",
    "roles", "routes", "session", "skills_repo", "snip", "subagent_watch",
    "version", "vision_mcp",
)

PLUGINS = [
    Plugin(
        name="harness",
        title="Claude Harness 会话",
        blueprints=("src.harness.routes:harness_bp",),
        order=0,
        process="worker",
    ),
    Plugin(
        name="harness-browser",
        title="AI 浏览器",
        # 顺序沿用改造前 server.py 的手写注册：ai_browser → claude_setup
        blueprints=("src.harness.ai_browser:ai_browser_bp",
                    "src.harness.claude_setup:claude_setup_bp"),
        process="main",
    ),
    Plugin(
        name="harness-config",
        title="Claude 默认环境与 API 配置",
        blueprints=("src.harness.claude_default:claude_default_bp",),
        # requires 只为挂载顺序：worker 蓝图注册顺序与改造前逐项一致
        # （harness, proxy, proxy_usage, claude_default, lanzi）。claude_default 的
        # re-point 队列与代理同进程协作，跟在它后面也合语义；对 proxy 只有函数内
        # 延迟导入，不存在导入期依赖。
        requires=("claude-proxy",),
        process="worker",
    ),
]
