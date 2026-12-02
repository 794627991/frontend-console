# -*- coding: utf-8 -*-
"""网络域（2026-12-02 全盘模块化阶段 2.4）。

- tftp / httpfile：TFTP 服务器 + HTTP 文件共享（共用 root_dir）
- web_proxy / web_tabs：取页转纯文本、网页 tab 的注入脚本后端
- proxy / proxy_core / proxy_usage：Claude 重试代理、压缩引擎、用量统计
  （驻 worker 进程，见 plugin.py 的 process 声明）

本包的 __init__ 必须保持极薄（只有这段说明）：registry.discover() 为了
加载 plugin.py 会先执行它，任何 import 都会把模块拖进不该在的进程。
"""
