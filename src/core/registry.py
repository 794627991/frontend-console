# -*- coding: utf-8 -*-
"""后端积木插件注册表与发现器（2026-12-02 设计_积木框架与插件接口）。

- add()/get()/all_plugins()：进程内登记（给测试与手工装配用）
- ordered()：按 requires 拓扑排序；缺失依赖、成环都明确抛错并列出环路径
- discover()：找出 ``src/<域>/plugin.py`` 里的全部声明
- load_all(process=...)：发现 + 拓扑排序 + 按进程角色过滤，返回待挂载列表

**发现方式（2026-12-02 实施时定稿，三条都踩过坑，别改回去）**：
1. 「该域有没有 plugin 模块」用 import 机制自己的文件查找回答
   （FileFinder.find_spec，不导入任何东西）——**不能看文件名**：正包里是
   ``plugin.cp314-win_amd64.pyd``，``isfile("plugin.py")`` 在源码形态全绿、
   打包版一个插件都发现不了、所有蓝图静默消失。
2. **只对确实有 plugin 模块的域才 import**。不能用「试一下 import，报
   ModuleNotFoundError 就当没有」——import 子模块会先执行该域的 ``__init__``，
   对尚未接入的 harness 等域等于把它们拖进主进程，破坏进程隔离。
3. 有 plugin 模块却 import 失败 = 坏了，**大声报错**（strict 时抛出），不存在
   「正常跳过」；一个插件都没发现同样报错。

**根目录的来源**：已导入的 ``src`` 包的 ``__path__``，不从本文件的 ``__file__``
上溯——后者在打包形态下不可靠，前者只要包能导入就对。

**进程隔离**：discover 只 import 各域的 plugin.py（纯声明、零域内导入，见
plugin.py 的说明），不会把任何域的业务模块拖进本进程。
"""
import importlib
import os
import sys
from typing import Dict, Iterable, List, Optional

from src.core.plugin import Plugin, VALID_PROCESSES

_registry: Dict[str, Plugin] = {}

# 每个发行版都必须在的插件名（打包自检 main._selftest 与契约测试共用）。新增域接入后
# 要同步——test_plugin_contract 钉着「清单与实际发现的必须一致」，忘了会红。
# 2026-12-02 后端全部模块化完成：11 个域、13 个插件；积木 2.0 批 3 起 eventlog
# 按角色拆出 eventlog-ui（14 个）——harness 按进程角色拆三个
# （harness / harness-browser / harness-config），net 拆两个（net / claude-proxy）。
# 用户令「没有 claude」：不存在 claude 域，Claude 接入的模块全在 harness 下。
KNOWN_PLUGINS = ("claude-proxy", "doc", "editor", "eventlog", "eventlog-ui", "harness",
                 "harness-browser", "harness-config", "net", "res", "sys", "term", "vcs")

# 发行版可裁剪的功能域：域名 → 它的插件名。对外发行版把纯内网功能的域整个裁掉
# （2026-12-05 用户拍板；裁哪些的唯一声明在 tools/editions.py，这里是它在注册表里的
# 对应物——两边的域名集合由 tests/test_trim_internal_features.py 钉着一致，registry
# 不 import tools）。这些域的插件「目录在就该有、不在就不该有」，所以不进
# KNOWN_PLUGINS，由 expected_plugins() 按目录在不在现算。
TRIMMABLE_PLUGINS = {"lanzi": "lanzi"}

# 本进程至今的插件加载错误。report_load_error 写 stderr + backend_log，但 stderr
# 在 GUI 形态下是 None、backend_log 要 main 先 install 才生效——这份列表不依赖
# 任何日志设施是否就绪，调用方（server.py / worker_app.py）挂载后自己取去落盘。
LOAD_ERRORS: List[str] = []


def load_errors() -> List[str]:
    """本进程至今的插件加载错误（副本）。"""
    return list(LOAD_ERRORS)


def clear() -> None:
    _registry.clear()


def add(plugin: Plugin) -> Plugin:
    if not isinstance(plugin, Plugin):
        raise TypeError("add() 需要 Plugin 实例，收到 %r" % (type(plugin).__name__,))
    if plugin.name in _registry and _registry[plugin.name] is not plugin:
        raise ValueError("插件名重复注册: %s" % plugin.name)
    _registry[plugin.name] = plugin
    return plugin


def get(name: str) -> Optional[Plugin]:
    return _registry.get(name)


def all_plugins() -> List[Plugin]:
    return [_registry[k] for k in sorted(_registry)]


def ordered(plugins: Optional[Iterable[Plugin]] = None) -> List[Plugin]:
    """按 requires 拓扑排序；缺失依赖或循环依赖时抛 ValueError。

    同层内先按 order（小的先）、再按名字典序，保证结果确定（挂载顺序可复现）。
    order 只在「无依赖关系但历史上先后固定」时用（如 worker 里 harness 蓝图
    先于 proxy 系蓝图）；有真实依赖的插件之间由 requires 决定先后，order 管不到
    （依赖永远排在被依赖者之前）。
    """
    items = list(all_plugins() if plugins is None else plugins)
    by_name: Dict[str, Plugin] = {}
    for p in items:
        if p.name in by_name:
            raise ValueError("插件名重复: %s" % p.name)
        by_name[p.name] = p

    def rank(name: str):
        return (by_name[name].order, name)

    for name in sorted(by_name, key=rank):
        for dep in by_name[name].requires:
            if dep not in by_name:
                raise ValueError("插件 %s 依赖未注册的插件 %s" % (name, dep))

    state: Dict[str, int] = {}       # 0=未访问 1=访问中 2=已完成
    stack: List[str] = []
    result: List[Plugin] = []

    def visit(name: str) -> None:
        st = state.get(name, 0)
        if st == 2:
            return
        if st == 1:
            idx = stack.index(name)
            raise ValueError("插件依赖存在环: %s" % " -> ".join(stack[idx:] + [name]))
        state[name] = 1
        stack.append(name)
        for dep in sorted(by_name[name].requires, key=rank):
            visit(dep)
        stack.pop()
        state[name] = 2
        result.append(by_name[name])

    for name in sorted(by_name, key=rank):
        visit(name)
    return result


def report_load_error(where: str, exc: BaseException) -> None:
    """大声报错：stderr + backend_log + 进程内列表。绝不能静默——少一个插件用户
    看不出来。前两条都可能失效（GUI 形态 stderr 为 None；backend_log 未 install
    时 log() 直接丢弃），所以错误同时进 LOAD_ERRORS，由调用方落盘。"""
    msg = "[plugin] 加载 %s 失败: %s: %s" % (where, type(exc).__name__, exc)
    LOAD_ERRORS.append(msg)
    try:
        print(msg, file=sys.stderr)
    except Exception:
        pass
    try:
        from src.core import backend_log
        backend_log.error("plugin", msg)
    except Exception:
        pass


def _dir_finder(pkg_dir: str):
    """目录对应的查找器（走 sys.path_hooks，与 import 用的是同一套）。"""
    for hook in sys.path_hooks:
        try:
            return hook(pkg_dir)
        except ImportError:
            continue
    return None


def has_plugin_module(domain_dir: str) -> bool:
    """域目录里有没有名为 plugin 的模块文件。

    交给 import 机制自己的文件查找判断（不导入任何东西）：.py、.pyc、
    ``plugin.<ABI标签>.pyd`` 全形态都认。**不要改成 isfile("plugin.py")**。
    """
    if not os.path.isdir(domain_dir):
        return False
    try:
        finder = _dir_finder(domain_dir)
        if finder is None:
            return False
        spec = finder.find_spec("plugin")
    except Exception:
        return False
    # 命名空间包的 spec.loader 为 None：域目录下若有个叫 plugin/ 的目录（没有
    # plugin.py），find_spec 也会给出 spec——那不是插件模块，不能算（Python
    # 3.14 实测，test_core_plugin 的反向自检抓到）
    return spec is not None and spec.loader is not None


def _extract_plugins(mod, mod_name: str) -> List[Plugin]:
    out: List[Plugin] = []
    single = getattr(mod, "PLUGIN", None)
    many = getattr(mod, "PLUGINS", None)
    for p in ([single] if single is not None else []) + (list(many) if many is not None else []):
        if not isinstance(p, Plugin):
            raise TypeError("%s 的 PLUGIN/PLUGINS 元素须为 Plugin 实例，收到 %r"
                            % (mod_name, type(p).__name__))
        # 记下「属于哪个域包」（src.harness.plugin → src.harness）：provides 要靠它
        # 把子模块名拼成可导入的路径、并取该域的 EXPORTS 核对。同一个 Plugin 实例
        # 可能被 discover 多次（测试），重复赋同值无妨
        object.__setattr__(p, "domain", mod_name[: -len(".plugin")]
                           if mod_name.endswith(".plugin") else mod_name)
        out.append(p)
    if not out:
        raise ValueError("%s 必须定义 PLUGIN 或 PLUGINS" % mod_name)
    return out


def discover(package: str = "src",
             strict: bool = False,
             skip: Iterable[str] = ("core",)) -> List[Plugin]:
    """找出 ``<package>/<域>/plugin.py`` 里的全部声明。

    strict=False：单个域坏了记错误并跳过（其余域照常挂载）；
    strict=True：任何一处坏都抛出（契约守卫用）。
    skip：不参与发现的域（core 是框架本身）。
    """
    skip = set(skip)
    pkg = importlib.import_module(package)
    search_paths = [p for p in (getattr(pkg, "__path__", None) or []) if os.path.isdir(p)]
    if not search_paths:
        report_load_error(package, RuntimeError(
            "包 %s 没有可枚举的 __path__，无法发现插件" % package))
        return []
    found: List[Plugin] = []
    seen_names = set()
    for root in search_paths:
        for entry in sorted(os.listdir(root)):
            if entry in skip or entry.startswith((".", "_")):
                continue
            domain_dir = os.path.join(root, entry)
            if not has_plugin_module(domain_dir):
                continue                # 该域尚未接入（没有 plugin 模块）
            mod_name = "%s.%s.plugin" % (package, entry)
            try:
                mod = importlib.import_module(mod_name)
                plugins = _extract_plugins(mod, mod_name)
            except Exception as e:
                report_load_error(mod_name, e)
                if strict:
                    raise
                continue
            for p in plugins:
                if p.name in seen_names:
                    msg = "插件名重复：%s（%s 与更早发现的插件同名）" % (p.name, mod_name)
                    report_load_error(mod_name, ValueError(msg))
                    if strict:
                        raise ValueError(msg)
                    continue
                seen_names.add(p.name)
                found.append(p)
    if not found:
        # 一个插件都没有：只可能是发现机制坏了。strict=False 时不抛（让 server
        # 还能起来），但必须留下错误记录；strict=True（自检/契约守卫）直接抛出。
        err = RuntimeError(
            "未发现任何插件（%s 下没有一个 <域>/plugin 模块被导入成功）" % search_paths[0])
        report_load_error(package, err)
        if strict:
            raise err
    return found


def expected_plugins() -> set:
    """这份源码（这个包）里应当发现的插件名 = 必有的 ∪ 目录确实在的可裁剪域的。

    内部版（域目录在）与对外版（域目录被裁掉）用的是同一条自检：清单按目录在不在
    算，两种包都必须恰好对上。只看目录、不 import 任何东西（与 discover 同一判据）。"""
    names = set(KNOWN_PLUGINS)
    pkg = importlib.import_module("src")
    for root in (getattr(pkg, "__path__", None) or []):
        for domain, name in TRIMMABLE_PLUGINS.items():
            if has_plugin_module(os.path.join(root, domain)):
                names.add(name)
    return names


def any_trimmable_present() -> bool:
    """这个包里是否还带着可裁剪的域（目录在）：带着 = 内部版那样的全量包，一个都不在 =
    对外版。只看目录、不 import（与 expected_plugins 同一判据）。运行时要判「本安装是
    哪个发行版」只认它——FC_EDITION 是打包时的事，运行时不读。"""
    pkg = importlib.import_module("src")
    for root in (getattr(pkg, "__path__", None) or []):
        for domain in TRIMMABLE_PLUGINS:
            if has_plugin_module(os.path.join(root, domain)):
                return True
    return False


def _safe_ordered(cands: List[Plugin], other_names: set) -> List[Plugin]:
    """非 strict 容错排序：过滤掉悬空依赖与成环插件并记错，保留健康子集。

    other_names：已发现、但归属其他进程角色的插件名集合——跨进程 requires
    指向它们不算缺失（排序时只对同进程内依赖建边）。
    """
    by_name: Dict[str, Plugin] = {p.name: p for p in cands}

    # 1. 迭代剔除悬空依赖（依赖既不在本进程候选，也不在其他进程已发现集合里）
    changed = True
    while changed:
        changed = False
        for name in sorted(by_name):
            p = by_name[name]
            missing = [d for d in p.requires if d not in by_name and d not in other_names]
            if missing:
                report_load_error(
                    name,
                    ValueError("插件 %s 依赖缺失（已跳过）: %s" % (name, ", ".join(missing))),
                )
                del by_name[name]
                changed = True

    # 2. 用本进程内部边尝试拓扑排序；若局部有环，剔除环涉及的插件再排
    while by_name:
        def rank(n: str):
            return (by_name[n].order, n)

        state: Dict[str, int] = {}
        stack: List[str] = []
        result: List[Plugin] = []
        cycle: List[str] = []

        def visit(n: str) -> bool:
            st = state.get(n, 0)
            if st == 2:
                return True
            if st == 1:
                idx = stack.index(n)
                cycle.extend(stack[idx:])
                return False
            state[n] = 1
            stack.append(n)
            for dep in sorted((d for d in by_name[n].requires if d in by_name), key=rank):
                if not visit(dep):
                    return False
            stack.pop()
            state[n] = 2
            result.append(by_name[n])
            return True

        ok = True
        for name in sorted(by_name, key=rank):
            if not visit(name):
                ok = False
                break
        if ok:
            return result
        cyc_desc = " -> ".join(cycle + [cycle[0]])
        for cname in sorted(set(cycle)):
            report_load_error(cname, ValueError("插件依赖存在环（已跳过）: %s" % cyc_desc))
            by_name.pop(cname, None)
        # 剔环后可能产生新的悬空依赖，再过一遍
        changed = True
        while changed:
            changed = False
            for name in sorted(by_name):
                missing = [d for d in by_name[name].requires
                           if d not in by_name and d not in other_names]
                if missing:
                    report_load_error(
                        name,
                        ValueError("插件 %s 依赖缺失（已跳过）: %s" % (name, ", ".join(missing))),
                    )
                    del by_name[name]
                    changed = True
    return []


def load_all(process: Optional[str] = None,
             package: str = "src",
             strict: bool = False) -> List[Plugin]:
    """发现全部插件，按 process 过滤后返回拓扑有序列表。

    process：
      - None：不过滤，返回全部（CLAUDE_INLINE=1 单进程形态与契约校验用）
      - "main"：process 为 main/both 的插件
      - "worker"：process 为 worker/both 的插件

    strict=True：在全集上校验全部 requires 与环，任何异常立即抛出（契约守卫用）。
    strict=False：按 process 先筛选本进程候选，再做容错拓扑排序——worker 专属域
    损坏或悬空依赖绝不会拖垮主进程；本进程内的坏依赖/成环只跳过故障插件并记错。
    """
    if process is not None and process not in VALID_PROCESSES:
        raise ValueError("process=%r 非法，须为 None 或 %r" % (process, VALID_PROCESSES))
    found = discover(package=package, strict=strict)
    if strict:
        full = ordered(found)
        if process is None:
            return full
        return [p for p in full if p.process in (process, "both")]
    if process is None:
        return _safe_ordered(found, set())
    cands = [p for p in found if p.process in (process, "both")]
    other_names = {p.name for p in found if p.process not in (process, "both")}
    return _safe_ordered(cands, other_names)


def mount_all(app,
              process: Optional[str] = None,
              package: str = "src",
              strict: bool = False) -> List[Plugin]:
    """发现、排序并逐个挂载插件到 app，返回实际成功挂载的插件列表。

    strict=False（生产启动入口用）：单个插件在引用解析、setup 或挂蓝图时抛错，
    只记录到 LOAD_ERRORS / stderr / backend_log 并跳过（依赖它的下游插件同步
    跳过），其余健康域照常挂载——避免一个坏引用让整条启动链全军覆没。
    strict=True：任何异常直接抛出。
    """
    from src.core.plugin import register as plugin_register

    plugins = load_all(process=process, package=package, strict=strict)
    mounted: List[Plugin] = []
    failed = set()
    for p in plugins:
        bad_deps = [d for d in p.requires if d in failed]
        if bad_deps:
            exc = RuntimeError(
                "插件 %s 依赖的插件挂载失败（已跳过）: %s" % (p.name, ", ".join(bad_deps)))
            report_load_error(p.name, exc)
            failed.add(p.name)
            if strict:
                raise exc
            continue
        try:
            plugin_register(app, p)
        except Exception as e:
            report_load_error(p.name, e)
            failed.add(p.name)
            if strict:
                raise
            continue
        mounted.append(p)
    return mounted


# ---- 启动后置钩子 ----
# 有些功能要等「进程起来、端口/网络就绪」之后才做自己的事（重连、自恢复）。各域在
# 模块导入时把回调登记到这里，组装根在启动序列的固定位置调 start_boot_hooks()：
# 每个钩子一条守护线程、带自己的延迟；单个钩子抛错只记日志，不影响其余。
# 组装根因此不认识任何具体的域——域不在（发行版裁掉）就没有登记，不必写
# 「按域名点名、查得到就调」的那种启动代码。钩子自己负责「该不该在当前进程跑」
# （测试 / 临时实例不跑），登记时别指望调用方替你挡。
_BOOT_HOOKS: List[tuple] = []
# 已经起过线程的钩子名：start_boot_hooks 对它们只起一次
_BOOT_HOOKS_RUN: set = set()


def register_boot_hook(name: str, fn, delay: float = 0.0) -> None:
    """登记一个启动后置钩子：fn() 在 start_boot_hooks() 之后约 delay 秒被调
    （守护线程）。同名重复登记 = 覆盖（模块重载 / 测试里换桩）。

    **谁调 start_boot_hooks 决定你的钩子会不会执行**：默认的双进程形态下只有
    worker_app.main 调它（server.py 只在单进程形态、且 FC_APP_BOOT=1 时调）。所以只有
    worker 进程会导入的模块登记的钩子才会跑；主进程侧的域（process="main"）登记的
    钩子永远不会执行——那种域要在启动后自动做事，得自己另找发起方（资源域的首启
    自动准备就是由前端页面加载发起、门守在接口层）。"""
    if not callable(fn):
        raise TypeError("register_boot_hook 要一个可调用对象")
    _BOOT_HOOKS[:] = [h for h in _BOOT_HOOKS if h[0] != name]
    _BOOT_HOOKS.append((name, fn, max(0.0, float(delay))))
    _BOOT_HOOKS_RUN.discard(name)      # 重新登记 = 允许再起一次


def boot_hooks() -> List[tuple]:
    """已登记的钩子快照：[(名字, 回调, 延迟秒)]（登记顺序）。"""
    return list(_BOOT_HOOKS)


def clear_boot_hooks() -> None:
    _BOOT_HOOKS.clear()
    _BOOT_HOOKS_RUN.clear()


def start_boot_hooks() -> List[str]:
    """给每个已登记的钩子起一条守护线程（线程名 boot-<名字>）后立刻返回；
    返回本次起了线程的钩子名（登记顺序）。每个钩子在一个进程里只起一次：已经
    起过的再调不重起（返回里没有它）——组装根被重复调用时同一批钩子会起两遍，
    带副作用的（拉起外部进程、登录）不幂等。同名重新登记 / clear_boot_hooks()
    之后才解除。"""
    import logging
    import threading
    import time
    started = []
    for name, fn, delay in list(_BOOT_HOOKS):
        if name in _BOOT_HOOKS_RUN:
            logging.getLogger("registry").warning(
                "启动后置钩子 %s 已经起过，不重复起", name)
            continue
        def _run(fn=fn, delay=delay, name=name):
            try:
                if delay > 0:
                    time.sleep(delay)
                fn()
            except Exception as e:
                logging.getLogger("registry").warning(
                    "启动后置钩子 %s 失败：%r", name, e)
        threading.Thread(target=_run, daemon=True, name="boot-" + name).start()
        _BOOT_HOOKS_RUN.add(name)
        started.append(name)
    return started
