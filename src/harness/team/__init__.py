# -*- coding: utf-8 -*-
"""Agent Teams 的任务板（harness 域内子包，域内私有）。

用户令（2026-12-03）：「三角色不要，完全升级成 Agent Teams，这是更高级的用法」，
审计强制机制全删。形态照 DSH 的 dsh-agent-team，逐文件源码解读见
docs/调研_DSH_AgentTeams_原版深度解读_2026-12-03.md，设计与拍板记录见
docs/设计_AgentTeams替换三角色_2026-12-03.md。

这里只有账本，不管人：
- types.py       数据类型、输入归一、错误码（纯数据）
- graph.py       依赖图校验、就绪与写范围冲突推导、任务视图
- store.py       落盘：<数据目录>/team/<Lead 会话 sid>.json，一个 Lead 一块板
- service.py     八个动作、权限、成员登记、操作流水
- archetypes.py  成员原型（提示词与工具限制）
- mcp.py         给模型用的工具定义、按角色裁剪、结果紧凑化（挂在 ask_mcp 里）

成员的拉起、等待、消息投递要碰 HarnessSession，在 team_routes.py（不在子包里）——
子包顶层不 import session / routes，不给后端导入图添环。
"""
