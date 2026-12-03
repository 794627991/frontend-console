# -*- coding: utf-8 -*-
"""网络域对核心的声明（纯声明、零域内导入——原因见 src/core/plugin.py）。

两个插件、两个进程：
- net          main  ：TFTP / HTTP 文件共享 / 取页转纯文本 / 网页 tab 注入脚本
- claude-proxy worker：Claude 重试代理 + 用量统计。v4.0.0 串口卡顿根治——
  proxy 的 json 解析/转发烧 worker 的 GIL，主进程不挂（CLAUDE_OFFLOAD）；
  CLAUDE_INLINE=1 时主进程用 load_all(None) 全部挂上。
"""
from src.core.plugin import Plugin


# 域外公开子模块清单：proxy / proxy_usage 被跨模块调用；downloads（下载中心）
# 被 AI 浏览器复用——2026-12-02 用户定：downloads 归 net（主要是网络下载）。
# tftp / httpfile / web_proxy / web_tabs / proxy_core 均为域内私有实现
EXPORTS = ("downloads", "proxy", "proxy_usage")


def _setup(app):
    """装配（先于蓝图挂载）：HTTP 文件服务注入 TFTP 单例（二者共用
    root_dir，切目录互相跟随）；web_tabs 的蓝图在它自己的 register() 里
    创建，也只能在那里挂。"""
    from . import httpfile, tftp, web_tabs
    httpfile._Handler.tftp = tftp._tftp
    web_tabs.register(app)


PLUGINS = [
    Plugin(
        name="net",
        title="网络工具",
        blueprints=("src.net.tftp:tftp_bp",
                    "src.net.httpfile:httpfile_bp",
                    "src.net.web_proxy:bp",
                    "src.net.downloads:downloads_bp"),   # 下载中心 /api/downloads/*
        process="main",
        setup="src.net.plugin:_setup",
    ),
    Plugin(
        name="claude-proxy",
        title="Claude 代理",
        # 顺序沿用原 worker_app.build_app：proxy_bp 先于 usage_bp（usage 在
        # 自己的导入期 monkeypatch proxy_core 的统计入口，数据面须先就位）
        blueprints=("src.net.proxy:proxy_bp",
                    "src.net.proxy_usage:usage_bp"),
        # 积木 2.0：harness / lanzi 经能力表取代理（切换方案的上锁、代理没起时恢复直连、
        # 读上游）。不给 harness 插件写 requires——worker 的蓝图顺序钉死 harness 最先，
        # 代理对 harness 是可选的（查不到就走直连）
        provides=("proxy",),
        process="worker",
    ),
]
