# -*- coding: utf-8 -*-
"""扫前端源码的几个公共动作（只读），多个守卫共用——口径只留这一份：
web/js 下的模块怎么列、文件怎么读、行号怎么算。"""
import os

SKIP_DIRS = {"vendor", "node_modules", "__pycache__"}


def files(root):
    """web/js 下的全部 .js（不含 vendor 与点开头的目录），按路径排序。"""
    base = os.path.join(root, "web", "js")
    out = []
    for dp, dns, fns in os.walk(base):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS and not d.startswith("."))
        for fn in sorted(fns):
            if fn.endswith(".js"):
                out.append(os.path.join(dp, fn))
    return out


def rel(path, root):
    """相对 web/ 的路径，正斜杠。"""
    return os.path.relpath(path, os.path.join(root, "web")).replace("\\", "/")


def read(path):
    with open(path, encoding="utf-8-sig") as f:      # 带 BOM 的文件照读
        return f.read()


def lineno(src, pos):
    return src.count("\n", 0, pos) + 1
