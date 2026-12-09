# -*- coding: utf-8 -*-
"""Agent Teams 的任务板（harness 域内子包，域内私有）。

用户令：「三角色不要，完全升级成 Agent Teams，这是更高级的用法」，
审计强制机制全删。形态照 DSH 的 dsh-agent-team；设计与拍板记录见
《工程实现说明》。

这里只有账本，不管人：
- types.py       数据类型、输入归一、错误码（纯数据）
- graph.py       依赖图校验、就绪与写范围冲突推导、任务视图
- store.py       落盘：<数据目录>/team/<Lead 会话 sid>.json，一个 Lead 一块板
- service.py     八个动作、权限、成员登记、操作流水
- archetypes.py  成员原型（提示词与工具限制）
- roster.py      编队（岗位表）：默认值、归一、成员用哪个方案与模型的推导（纯数据）
- mcp.py         给模型用的工具定义、按角色裁剪、结果紧凑化（挂在 ask_mcp 里）

成员的拉起、等待、消息投递要碰 HarnessSession，在 team_routes.py（不在子包里）——
子包顶层不 import session / routes，不给后端导入图添环。编队的存取（config.json）也在
子包外（claude_default），子包只认传进来的值。
"""
