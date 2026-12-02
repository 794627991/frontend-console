# -*- coding: utf-8 -*-
"""系统域：升级（客户端 + 分发门户）、资源自举加密、文件关联、凭据镜像
（updater / update_server / secure_boot / file_assoc / cred_mirror）。

__init__.py 保持零工程内导入——registry.discover 加载 plugin.py 前会先执行它，
域外可导入的公开子模块清单见 src/sys/plugin.py 的 EXPORTS。

注意：update_server / secure_boot 与 build.py 一样被 tools/cythonize_build.py
的 _EXCLUDE 按**纯文件名**排除、不编译成 pyd——子包里别新建同名文件。
"""
