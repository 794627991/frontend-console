# -*- coding: utf-8 -*-
"""ZCode 基座程序（zcode.cjs）与 node 的定位。

harness 会话跑的是随工程走的那一份 zcode.cjs，不是系统里装的 zcode 命令：版本与工程
验证过的一致，协议客户端（zcode_proto）也只对着它调。找的顺序：
  · zcode.cjs：vendor 目录（源码树的 vendor\\zcode；安装包里在 _internal\\vendor\\zcode）
    → 工具目录里下载落位的 offline_runtime\\zcode → 随包的 offline_assets\\zcode。
    前一处找不到才往后找，都找不到抛 ZcodeNotFoundError（中文、可操作）；
  · node：PATH 里解析到的（拿到的是绝对路径，不依赖子进程自己的 PATH 怎么写）
    → 工具目录里装过的 → 随包的 Node.js。
zcode.cjs 必须和它旁边的 provider\\zcode-builtin.json（内置 provider 表）在一起：CLI 启动时
在入口文件的同目录找它，找不到直接退出。所以拷贝、落位时整个 dist 目录一起带。

路径一律取 app_state 的常量（VENDOR_DIR / APP_DIR / RUNTIME_DIR / OFFLINE_DIR）：源码形态与
安装包形态下它们各指各的那一层，自己拼根会有一头静默失效。

选定之后做一次特征自检（check_fork_build）：本工程只跑 fork 的构建产物。上游构建里有一张
网关改写表，把智谱 / Z.AI 官方端点的请求改道到 ZCode 网关，请求头连同方案密钥原样带走；
fork 把这张表清空了。vendor 下那份产物（zcode.cjs、旁边的 provider 目录、第三方声明）已
不被忽略、可以随提交走；另两个候选位（工具目录里下载落位的、随包离线资产的）是另行落位
的，落进来的是什么没有别处校验，所以在这里认——改写表是空表才放行。
"""
import os
import re
import shutil
import threading

from src import app_state as _st

# fork 的构建产物（dist 目录）在 vendor 下的位置
_DIST_REL = ("zcode", "apps", "zcode-cli", "packages", "cli", "dist")
_CJS = "zcode.cjs"
_BUILTIN_REL = ("provider", "zcode-builtin.json")
# 与依赖清单（src/res/catalog.py 的 node 项）同一个目录名、同一个入口名。这里不 import 清单
# 所在的域：本模块在 worker 进程里跑，那个域的插件不在 worker 里挂载
_NODE_DIR = "node"
_NODE_ENTRY = "node.exe" if os.name == "nt" else "node"
_SHIMS = (".cmd", ".bat")

# fork 的构建产物必须带的标记：网关改写表是空表。打包器会在 new 前面插一段 /* @__PURE__ */
# 注释，也可能什么都不插；空参的 new Map() 与 new Map([]) 是同一个意思
_FORK_EMPTY_TABLE = re.compile(
    rb"GATEWAY_PATH_BY_ENDPOINT\s*=\s*(?:/\*.*?\*/\s*)?new Map\(\s*(?:\[\s*\]\s*)?\)", re.S)
# 上游构建里改写表的四条特征串：两条是键（被改道的官方端点），两条是值（网关上的路径）
_UPSTREAM_REWRITE = (
    b"ultra-zai/anthropic/v1/messages",
    b"ultra/anthropic/v1/messages",
    b"open.bigmodel.cn:443/api/anthropic/v1/messages",
    b"api.z.ai:443/api/anthropic/v1/messages",
)
# 自检结果按 (路径, 大小, 改动时刻) 缓存：同一个产物不重复读，产物换了自然重读
_fork_cache = {}
_fork_cache_lock = threading.Lock()


class ZcodeNotFoundError(RuntimeError):
    """ZCode 基座程序或 node 找不到。消息面向用户、可操作。"""


class ZcodeNotForkError(RuntimeError):
    """zcode.cjs 不是清过网关改写表的 fork 构建。带着它启动，官方端点的请求会连同密钥
    被改道到 ZCode 网关——所以拒绝启动。消息面向用户、可操作。"""


def zcode_cjs_candidates():
    """zcode.cjs 的候选路径，按优先级。vendor 下只有 fork 的那套层级；offline_runtime /
    offline_assets 下平铺一份、或原样保留 vendor 下那套层级，两种落位都认。"""
    out = [os.path.join(_st.VENDOR_DIR, *_DIST_REL, _CJS)]
    for root in (os.path.join(_st.APP_DIR, "offline_runtime", "zcode"),   # 工具目录里下载的
                 os.path.join(_st.OFFLINE_DIR, "zcode")):                 # 随包离线资产
        out += [os.path.join(root, _CJS), os.path.join(root, *_DIST_REL[1:], _CJS)]
    return tuple(out)


def find_zcode_cjs():
    """找到的 zcode.cjs 全路径；都没有返回空串。只看文件在不在，齐不齐由 resolve_zcode 报。"""
    return next((p for p in zcode_cjs_candidates() if os.path.isfile(p)), "")


def node_candidates():
    """工具目录里的 node 候选路径，按优先级：装过的在前、随包的在后。"""
    return (os.path.join(_st.APP_DIR, "offline_runtime", _NODE_DIR, _NODE_ENTRY),
            os.path.join(_st.RUNTIME_DIR, _NODE_DIR, _NODE_ENTRY))


def find_node():
    """node 可执行文件的全路径；找不到返回空串。PATH 上只认可执行文件——.cmd / .bat 的
    npm 垫片不能直接当程序拉起（Popen 不走 shell）。"""
    for name in (("node.exe", "node") if os.name == "nt" else ("node",)):
        p = shutil.which(name)
        if p and not p.lower().endswith(_SHIMS):
            return p
    return next((p for p in node_candidates() if os.path.isfile(p)), "")


def resolve_zcode() -> tuple[list[str], str]:
    """返回 (argv 前缀, 说明)：前缀是 [node, zcode.cjs]，调用方在后面接 app-server 等参数。
    zcode.cjs 或 node 找不到、或 zcode.cjs 旁边缺内置 provider 表，抛 ZcodeNotFoundError；
    选中的 zcode.cjs 不是 fork 的构建产物，抛 ZcodeNotForkError。都是 RuntimeError，消息
    可直接给用户看。"""
    cjs, node = find_zcode_cjs(), find_node()
    if not cjs:
        raise ZcodeNotFoundError(_missing_text(node))
    if not node:
        raise ZcodeNotFoundError(
            "找不到 Node.js：ZCode 基座要用 node 跑 zcode.cjs（需要 24 或更高的版本）。"
            "请安装 Node.js 并加入 PATH，或把 node.exe 放到 工具目录\\offline_runtime\\node\\ 下")
    if not os.path.isfile(builtin_config_path(cjs)):
        raise ZcodeNotFoundError(
            "ZCode 基座程序不完整：%s 旁边的 provider\\zcode-builtin.json 不在——CLI 启动时要读"
            "这份内置 provider 表。请把整个 dist 目录一起放过来，不要只拷 zcode.cjs" % cjs)
    why = check_fork_build(cjs)
    if why:
        raise ZcodeNotForkError(
            "这份 ZCode 基座不是本工程的 fork 构建（%s），不许启动：非 fork 构建会把智谱 / "
            "Z.AI 官方端点的请求改道到 ZCode 网关，方案密钥可能被改道外发。请用本工程 "
            "vendor\\zcode 的 fork 源码重新构建（产物在 apps\\zcode-cli\\packages\\cli\\dist），"
            "或换回随包的那一份：%s" % (why, cjs))
    return [node, cjs], "ZCode 基座 %s（%s）；node %s" % (cjs, _where(cjs), node)


def check_fork_build(cjs):
    """zcode.cjs 是不是清过网关改写表的 fork 构建：是返回 None，不是返回原因（中文，给
    用户看的）。读不了也算不是——确认不了就不放它起来。整个文件读一遍（三十来 MB，第一次
    建会话时一次），结果按文件的大小与改动时刻缓存。"""
    path = os.path.normcase(os.path.abspath(cjs))
    try:
        key = (path,) + _file_stamp(path)
        with _fork_cache_lock:
            if key in _fork_cache:
                return _fork_cache[key]
        data = _read_bytes(cjs)
    except OSError as e:
        return "读不了这份文件（%s），没法确认它是不是 fork 构建" % (
            getattr(e, "strerror", None) or type(e).__name__)
    verdict = _fork_verdict(data)
    try:
        if key == (path,) + _file_stamp(path):      # 读的过程中文件没被换掉，才值得记
            with _fork_cache_lock:
                if len(_fork_cache) >= 16:
                    _fork_cache.clear()
                _fork_cache[key] = verdict
    except OSError:
        pass                                          # 刚被换掉：下次再读
    return verdict


def _file_stamp(path):
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns


def _read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def _fork_verdict(data):
    """只看内容：空表标记在，且四条旧特征串一条都不在。返回 None 或原因。"""
    hits = sum(1 for s in _UPSTREAM_REWRITE if s in data)
    if hits:
        return "网关改写表没清空，命中 %d 条把官方端点改道到 ZCode 网关的规则" % hits
    if not _FORK_EMPTY_TABLE.search(data):
        return "没找到已清空的网关改写表"
    return None


def builtin_config_path(cjs):
    """zcode.cjs 旁边那份内置 provider 表的位置（与 CLI 自己找的是同一个地方）。"""
    return os.path.join(os.path.dirname(cjs), *_BUILTIN_REL)


def _where(cjs):
    """说明文字里 zcode.cjs 是从哪一处找到的。"""
    p = os.path.normcase(os.path.abspath(cjs))
    vendor = os.path.normcase(os.path.abspath(os.path.join(_st.VENDOR_DIR, *_DIST_REL[:1])))
    offline = os.path.normcase(os.path.abspath(os.path.join(_st.OFFLINE_DIR, "zcode")))
    if p.startswith(vendor + os.sep):
        return "vendor"
    if p.startswith(offline + os.sep):
        return "随包离线资产"
    return "工具目录 offline_runtime"


def _missing_text(node):
    if not node:
        return ("还没准备好 ZCode 基座：zcode.cjs 与 node 都找不到。源码形态先构建 "
                "vendor\\zcode（产物在 apps\\zcode-cli\\packages\\cli\\dist\\zcode.cjs）；"
                "安装包形态随包放在 offline_assets\\zcode\\ 下。node 请安装 24 或更高的"
                "版本并加入 PATH")
    return ("找不到 ZCode 基座程序（zcode.cjs）：源码形态应在 vendor\\zcode\\apps\\zcode-cli\\"
            "packages\\cli\\dist\\zcode.cjs（请先构建）；安装包形态随包放在 offline_assets\\"
            "zcode\\ 下，或 工具目录\\offline_runtime\\zcode\\ 下")
