# -*- coding: utf-8 -*-
"""harness 域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。

用户令「没有 claude，全部靠到 harness 中去」：原 src/claude/ 域的七个模块
（ai_browser / claude_conn / claude_default / claude_sessions / claude_setup /
devtools_cdp / mcp_server）并入本域。本域因此横跨两个进程，按角色拆三个插件：

- harness          worker  会话引擎（harness_bp，/api/harness/*）。order=0：worker 的
                            蓝图注册顺序沿用改造前 worker_app.build_app 的手写顺序
                            （harness 最先，然后 proxy 系、claude_default，再是可选域）。
- harness-browser  main    AI 浏览器（CDP 操作网页，/api/ai_browser/*）+ Claude 安装
                            引导（claude_setup_bp，已无端点、保留注册仅为兼容）。
- harness-config   worker  Claude 默认环境 / API 配置（/api/claude/api_config|…）。
                            它的 re-point 队列与重试代理同进程才通（进程隔离），
                            且必须排在 claude-proxy 之后——见 requires。

CLAUDE_INLINE=1 时主进程用 load_all(None) 全部挂上（排障通道）。
mcp_server / devtools_cdp / claude_conn / claude_sessions 是能力模块，没有 HTTP 面。

积木 2.0（能力按子模块登记——用户拍板）：别的域不再直接 import 本域，
改走能力表 ``capability.require("harness", "<子模块>")``；本域挂载成功后才登记，
harness 目录不在时消费方查不到、各自降级。两张能力表按进程隔离，所以——
- 主进程侧的能力模块（claude_conn / claude_setup / skills_repo）由 harness-browser
  登记（它是本域唯一的主进程插件，不另起插件）；
- worker 侧的（consts / lifecycle / session）由 harness 登记，机器人（可裁剪域）在同进程取用。
requires 是「缺了本域就无法工作」的依赖，失败发生在挂载期：harness 的 session.py
顶层 import eventlog（会话日志），harness-browser 的 ai_browser.py 顶层 import
net.downloads（下载中心）。对代理 / 机器人所在的域只是可选依赖，不写 requires。
"""
from src.core.plugin import Plugin

# 域外公开子模块清单（按域外 src 代码的实际导入；tests 不受此约束）：
#   consts            - 会话表与上传目录等常量（内网域 / res / 主进程迁移补绑）
#   lifecycle         - 会话的建立/回收（内网域的机器人）
#   session           - HarnessSession（内网域的机器人）
#   meta              - 会话元数据（editor/file_tree 取历史 cwd）
#   routes            - harness_bp
#   ask_mcp           - main.py 的子进程入口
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
#   mcp_script        - mcp_server 的 run_script 脚本子进程入口（--mcp-script，同 ask_mcp 类）
#   mcp_server        - main.py 的 --mcp 入口、server 的工具清单
# devtools_cdp 不对外导出：调用方白名单只放 ai_browser（铁律：禁止裸连 CDP），
# 两者必须留在同一目录（闸门按同目录文件 + 模块名末段判）。
# 其余（ai_term / askmcp / bridges / models / transcript / v4feed /
# v4hub / v4proto / subagent_projection / subagent_readmodel / team_routes /
# team 子包）为域内私有实现。
EXPORTS = (
    "ai_browser", "ask_mcp", "claude_conn", "claude_default",
    "claude_sessions", "claude_setup", "consts", "lifecycle", "mcp_script", "mcp_server", "meta",
    "routes", "session", "skills_repo", "snip", "subagent_watch",
    "version",
)

PLUGINS = [
    Plugin(
        name="harness",
        title="Claude Harness 会话",
        # team_routes（Agent Teams 的工具后端、面板数据、团队开关）紧跟 harness_bp：
        # 它是会话引擎的一部分，跑在同一个 worker 里
        blueprints=("src.harness.routes:harness_bp",
                    "src.harness.team_routes:team_bp"),
        # session.py 顶层 import eventlog：会话日志是会话引擎的基座，缺了它本插件
        # 整个导入不了。声明出来，eventlog 目录不在时由 registry 记「依赖缺失」并
        # 级联跳过依赖它的可选域（它 requires harness），而不是裸 ImportError
        requires=("eventlog",),
        provides=("consts", "lifecycle", "session", "subagent_watch"),
        # consts/lifecycle/session 给机器人所在的域取用（同在 worker）；
        # subagent_watch 给 worker_app.main 启动期预热子代理 watcher
        order=0,
        process="worker",
    ),
    Plugin(
        name="harness-browser",
        title="AI 浏览器",
        # 顺序沿用改造前 server.py 的手写注册：ai_browser → claude_setup；
        # 积木 2.0 批 3 又把 server.py 的 skills / snip 路由组下沉进本插件
        # （skills_routes / snip_routes，路由原文在各自模块的 docstring）
        blueprints=("src.harness.ai_browser:ai_browser_bp",
                    "src.harness.ai_term:ai_term_bp",
                    "src.harness.claude_setup:claude_setup_bp",
                    "src.harness.skills_routes:skills_bp",
                    "src.harness.snip_routes:snip_bp",
                    "src.harness.mcp_routes:mcp_bp"),
        # ai_browser.py 顶层 import net.downloads（AI 浏览器与网页标签页共用下载中心）
        requires=("net",),
        # 本域主进程侧的能力模块由这里登记：res 安装器（claude_setup / claude_conn）、
        # 内置技能落位与 term 的本地 shell（skills_repo / claude_conn）经能力表取用；
        # snip 给主进程组装根的 /api/theme（设置截图热键）
        provides=("claude_conn", "claude_setup", "skills_repo", "snip"),
        process="main",
    ),
    Plugin(
        name="harness-config",
        title="Claude 默认环境与 API 配置",
        blueprints=("src.harness.claude_default:claude_default_bp",),
        # requires 只为挂载顺序：worker 蓝图注册顺序与改造前逐项一致
        # （harness, proxy, proxy_usage, claude_default，再是可选域）。claude_default 的
        # re-point 队列与代理同进程协作，跟在它后面也合语义；对 proxy 只有函数内
        # 延迟导入，不存在导入期依赖。
        requires=("claude-proxy",),
        process="worker",
    ),
]
