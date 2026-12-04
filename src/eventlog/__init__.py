# -*- coding: utf-8 -*-
"""eventlog —— 会话事件溯源层（v3.0，方案对照 ZCode 事件溯源架构）。

契约层、零耦合（architecture-policy.yaml：requires 为空，只用 app_state 的数据目录）。
积木 2.0 批 3 起 ui_routes（日志查看族路由）经能力表取 term/routes 与
editor/editor_files（可选依赖，域不在时降级）。

公开子模块（2026-12-02 接入积木框架后由 src/eventlog/plugin.py 的 EXPORTS
统一登记，tests/test_no_deep_import.py 强制）：
  types       SessionEventType 事件类型常量清单（契约单一源）
  store       SessionEventStore
  truncate    PROTOCOL_LIMITS / ToolOutputStash / truncate_tool_output
  log         SessionEventLog 每会话门面（HarnessSession 对接点）

本文件只放说明：registry.discover 在每个进程里 import 本包的 plugin.py 前
会先执行这里，re-export 会把本域全部模块拖进每一个进程。原先这里的门面
（`from src.eventlog import X`）全仓只剩一处测试在用；「唯一公开入口」的
封装意图由 EXPORTS 接管。
"""
