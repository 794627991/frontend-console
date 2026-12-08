# -*- coding: utf-8
"""harness 域的包说明。

旧引用入口 src/claude_harness.py 兼容 shim 已退役，
一律 from src.harness.xxx import ...。各模块职责见各自 docstring。

**本文件只放说明**：registry.discover 在每个进程
里 import 本包的 plugin.py 前会先执行这里，所以不能有任何工程内导入、也
不能有导入期副作用——
  · 版本推导（HARNESS_VERSION，导入期可能起 git）在 src/harness/version.py；
  · re-export 门面不留（全仓没有任何调用方，域外
    一律按子模块深导入，正是本包 docstring 一直声明的约定）。
域外可导入的公开子模块清单见 src/harness/plugin.py 的 EXPORTS。
"""
