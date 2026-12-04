# -*- coding: utf-8 -*-
"""终端连接域（2026-12-02 全盘模块化阶段 2.3）：串口 / SSH / Telnet / 本地 shell。

- base_conn：连接基类（环形 buf / SSE / 日志 / 读循环）
- serial_conn / ssh_conn / telnet_conn / shell_conn：四种连接
- ansi_utils：ANSI 处理 + 行分类 + 全屏检测正则（纯函数）
- routes / ai_api：路由组（/api/ports、/api/connect、send/buffer/stream、cmd_lib、
  AI 的串口遥控 API）——积木 2.0 批 3 从组装根下沉
- plugin：本域对核心的声明

包名用 term 而不是 serial：src/serial/ 会与 pyserial（import serial）同名。

本包的 __init__ 必须保持极薄（只有这段说明）：registry.discover() 为了
加载 plugin.py 会先执行它，任何 import 都会把模块拖进不该在的进程。
"""
