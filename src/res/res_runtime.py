# -*- coding: utf-8 -*-
"""工具目录里的外部工具：在哪、怎么让程序找得到。

用户令（2026-12-05）：所有资源尽可能装进工具目录，卸载时随用户数据一起保留。
下载来的东西都解压进 工具目录\\offline_runtime\\<dir>，随安装包自带的在
_internal\\runtime\\<dir>（落位见 catalog）。本模块只回答两件事：

  · home(kind) / entry(kind)：一项此刻在工具目录的哪里（装过的优先于随包的）
  · prepend(env)：把这些目录按清单前置进 PATH，让 shutil.which 与子进程都找得到

优先级：工具目录里装过的 → 随包的 → 系统里本来就有的（PATH 的其余部分）。
不再往用户的 PATH 注册表里写东西——以前装 Node 会改 HKCU\\Environment\\Path，
卸载工具后还留着；现在只改本进程的环境，子进程靠继承。

只管运行时类（Node / Git / Claude CLI / codegraph）。文档工具（Pandoc / Poppler /
LibreOffice / 文档运行时）的 PATH 注入归 doc 域的 doc_tools.build_env，那边还要
连带设 NODE_PATH 等一整组变量，这里不重复管。
"""
import logging
import os

from src import app_state as _st
from . import catalog

_LOG = logging.getLogger("res.runtime")


def homes(kind):
    """一项可能的落位目录，按优先级：offline_runtime 里装过的在前，随包的在后。"""
    it = catalog.get(kind)
    if not it or not it.get("dir") or not it.get("entry"):
        return ()
    return (catalog.installed_dir(kind, _st.APP_DIR),
            catalog.bundled_dir(kind, _st.RES_DIR))


def home(kind):
    """一项此刻所在的目录（入口文件在才算；两种布局的入口都认，见 catalog.entries）；
    都没有返回空串。"""
    for d in homes(kind):
        if catalog.entry_in(kind, d):
            return d
    return ""


def entry(kind):
    """一项的入口文件完整路径；没装返回空串。"""
    return catalog.entry_in(kind, home(kind))


def path_plan():
    """(要前置进 PATH 的目录, 要追加到 PATH 末尾的目录)。按清单顺序，只列此刻存在的。
    文档工具不在这里（见模块说明）。"""
    front, back = [], []
    for it in catalog.items():
        if it.get("group") == "doc":
            continue
        h = home(it["kind"])
        if not h:
            continue
        f, b = catalog.path_dirs(it["kind"], h)
        front += [d for d in f if os.path.isdir(d)]
        back += [d for d in b if os.path.isdir(d)]
    return front, back


def _same(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def prepend(env=None):
    """把工具目录里的运行时目录按清单前置进 PATH。幂等：已经在前面的不动。

    env 省略 = 改本进程的环境（之后起子进程自动继承）；给一份 env 时只改那一份
    （给子进程现拼环境用）。返回这次新加进去的目录数。
    Windows 的环境变量名不分大小写，用户机器上 PATH 可能写成 Path。"""
    E = os.environ if env is None else env
    key = next((k for k in E if k.upper() == "PATH"), "PATH")
    cur = E.get(key, "")
    parts = [p for p in cur.split(os.pathsep) if p]
    front, back = path_plan()
    have = [os.path.normcase(os.path.normpath(p)) for p in parts]
    add_front = [d for d in front if os.path.normcase(os.path.normpath(d)) not in have]
    add_back = [d for d in back if os.path.normcase(os.path.normpath(d)) not in have]
    if not add_front and not add_back:
        return 0
    E[key] = os.pathsep.join(add_front + parts + add_back)
    return len(add_front) + len(add_back)


def setup(_app):
    """res 插件的 setup 钩子：主进程挂载本域时同步跑一次。此后所有 shutil.which 都能
    命中工具目录里的运行时，不用每个查找点各自记一遍。装完一项之后安装器会再调
    prepend()。失败只记日志——PATH 前置是便利，不是启动的前提。"""
    try:
        n = prepend()
        if n:
            _LOG.info("工具目录里的运行时已前置进 PATH（%d 个目录）", n)
    except Exception as e:          # noqa: BLE001
        _LOG.warning("前置工具目录运行时进 PATH 失败（不影响启动）：%r", e)
