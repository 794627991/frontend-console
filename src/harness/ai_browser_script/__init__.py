# -*- coding: utf-8 -*-
"""AI 浏览器的脚本工具 browser_script（harness 域内子包，域内私有）。

路由不在这里：/api/ai_browser/script 在 ai_browser.py，套它的 _op（操作锁、发起会话、错误转换）。
这里放跑一段脚本要用的两样：
- driver.py    后端驱动：拉起一次性进程、逐条执行动作、预算与步数、结果与失败现场
- worker.cjs   运行器：随包 node 带权限模型起的单文件进程，脚本在它的受限上下文里跑

选择器引擎是 ai_browser_locators.py（ai_browser_refs 的延伸），不在这个包里。

这里顶层零导入，与域包的 __init__ 同一个口径：本包在主进程随 harness-browser 插件加载，
在 __init__ 里 import 业务模块等于把加载顺序交给它。"""
