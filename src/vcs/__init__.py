# -*- coding: utf-8 -*-
"""版本控制域（2026-12-02 全盘模块化阶段 2.2）：git / svn 工作副本查看与常用写。

- api：Flask 蓝图 /api/vcs/* 与全部解析逻辑（原 src/vcs.py）
- remote：把 svn/git 命令挪到构建机上执行的远端层（原 src/vcs_remote.py）
- plugin：本域对核心的声明

原 vcs.py 的实现放在 __init__.py 里也能跑，但 discover 加载 plugin.py 前会
先执行 __init__——那样每个进程（包括 worker）都会连带导入 app_state、
file_tree。所以实现单独成模块，__init__ 保持极薄（只有这段说明）。
"""
