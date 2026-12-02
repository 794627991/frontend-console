# -*- coding: utf-8 -*-
"""后端积木插件契约（2026-12-02 设计_积木框架与插件接口）。

每个后端功能域用 ``src/<域>/plugin.py`` 里的 ``PLUGIN``（或 ``PLUGINS``）声明：
- name / title：唯一标识与显示名
- blueprint / blueprints：要挂载的 Flask 蓝图（可为空——纯能力插件，无 HTTP 面）
- actions：该域会向前端推送的指令名（供静态一致性守卫核对）
- requires：依赖的其他插件名（决定挂载顺序；成环即报错并列出环路径）
- process：承载进程——"main"（主进程）| "worker"（worker 进程）| "both"。
  兼容 CLAUDE_OFFLOAD 双进程：主进程按 "main" 过滤，worker 按 "worker" 过滤，
  CLAUDE_INLINE=1 单进程形态下不过滤（全部挂载）。
- setup：装配函数 ``f(app)``，在蓝图挂载**之前**调用（单例注入、自带
  ``register(app)`` 的模块都放这里）。
- order：同层内的挂载先后（小的先；默认 100）。只在「没有依赖关系、但历史
  上有固定先后」时才用——例如 worker 进程里 harness 蓝图一直排在 proxy 系
  蓝图之前。有真实依赖请用 requires，别拿 order 代替依赖声明。

**声明式：蓝图与 setup 一律写 ``"模块路径:属性名"`` 字符串，plugin.py 顶层
不 import 本域模块。** 这是实施时相对设计稿（``Plugin(blueprint=vcs_bp)``
对象引用）的修正，原因是进程隔离：registry.discover() 会 import 每个域的
plugin.py——若 plugin.py 顶层就拿蓝图对象，主进程 discover 时会把 worker
专属的 proxy、乃至 harness/lanzi 全家拖进来，正好破坏 v4.0.0 的进程隔离
（CLAUDE_OFFLOAD，串口卡顿根治）。字符串引用在 register() 确认「该插件属于
本进程」之后才解析、才导入；不属于本进程的插件永远不碰它的模块。

``register(app, plugin)`` 是核心唯一的插件挂载入口：幂等（同一 app 上同一
name 只挂一次）、失败不留半截状态（引用全部解析成功后才开始动 app）。

**跨域出口（module-info 风格）**：每个已接入域的 ``plugin.py`` 还须声明
``EXPORTS: Tuple[str, ...]``，列出允许被域外代码导入的子模块名（不含扩展名；
纯自封闭域写空元组 ``()``）。``__init__.py`` 保持零导入，确保 discover 不破坏
进程隔离；``tests/test_no_deep_import.py`` 静态强制域外代码不得越界导入未
导出子模块，且 ``src/core/`` 不得依赖任何业务域。
"""
import importlib
from dataclasses import dataclass
from typing import Any, Callable, Tuple


# core 底座对外公开的子模块清单（同 module-info 约定）
EXPORTS = ("version", "pkgname", "perf_boost", "watchdog", "plugin", "registry", "backend_log",
           "log_index")


VALID_PROCESSES = ("main", "worker", "both")

# 允许 plugin.py 顶层导入的工程内模块（只有契约本身；其余一律走字符串引用）
ALLOWED_TOP_IMPORTS = ("src.core.plugin",)


def is_ref(value: Any) -> bool:
    return isinstance(value, str)


def check_ref(ref: str, what: str) -> None:
    """声明期的格式校验：必须是「模块路径:属性名」，属性只支持一级。"""
    mod, sep, attr = ref.partition(":")
    if not sep or not mod.strip() or not attr.strip():
        raise ValueError(
            "%s 的字符串引用须写成「模块路径:属性名」，收到 %r" % (what, ref))
    if "." in attr:
        raise ValueError(
            "%s 的字符串引用只支持一级属性（模块路径:属性名），收到 %r" % (what, ref))


def resolve_ref(ref: Any) -> Any:
    """解析引用：对象原样返回；字符串此时才导入模块并取属性。

    属性不存在抛 ImportError（带完整引用串）——plugin.py 里的路径写错时
    一眼能看出是哪一条，而不是一个裸 AttributeError。
    """
    if not is_ref(ref):
        return ref
    check_ref(ref, "插件引用")
    mod_name, _, attr = ref.partition(":")
    mod = importlib.import_module(mod_name)
    try:
        return getattr(mod, attr)
    except AttributeError as e:
        raise ImportError("插件引用的属性不存在：%s（%s）" % (ref, e)) from e


@dataclass(frozen=True)
class Plugin:
    """一个后端功能域对核心的声明。"""
    name: str
    title: str = ""
    blueprint: Any = None
    blueprints: Tuple[Any, ...] = ()
    actions: Tuple[str, ...] = ()
    requires: Tuple[str, ...] = ()
    process: str = "main"
    setup: Callable[[Any], None] = None
    order: int = 100

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Plugin.name 必须是非空字符串")
        if self.process not in VALID_PROCESSES:
            raise ValueError(
                "Plugin(%s).process=%r 非法，须为 %r 之一"
                % (self.name, self.process, VALID_PROCESSES))
        if isinstance(self.order, bool) or not isinstance(self.order, int):
            raise ValueError("Plugin(%s).order=%r 须为整数" % (self.name, self.order))
        # 容忍传入 list，统一归一为 tuple（frozen 数据类，经 object.__setattr__）。
        # 传成 str 多半是漏了逗号（blueprints="a:b"）——tuple(str) 会拆成单个字符，
        # 报出来的错没法看，这里直接说清楚
        for field in ("blueprints", "actions", "requires"):
            val = getattr(self, field)
            if isinstance(val, str):
                raise ValueError(
                    "Plugin(%s).%s 须为元组/列表；单个蓝图请用 blueprint=" % (self.name, field))
            if not isinstance(val, tuple):
                object.__setattr__(self, field, tuple(val))
        # 声明期就校验字符串引用的格式：写错在 import plugin.py 时即暴露，
        # 不等到 register()
        for ref in ((self.blueprint,) if self.blueprint is not None else ()) + self.blueprints:
            if is_ref(ref):
                check_ref(ref, "Plugin(%s).blueprint(s)" % self.name)
        if is_ref(self.setup):
            check_ref(self.setup, "Plugin(%s).setup" % self.name)

    def refs(self) -> Tuple[str, ...]:
        """本插件引用的模块（去重、按声明顺序）——契约守卫用：逐条真实解析。"""
        out = []
        for ref in ((self.blueprint,) if self.blueprint is not None else ()) + self.blueprints + (
                (self.setup,) if self.setup is not None else ()):
            if is_ref(ref) and ref not in out:
                out.append(ref)
        return tuple(out)

    def all_blueprints(self) -> Tuple[Any, ...]:
        """解析并返回该插件声明的全部蓝图（按声明顺序，去重）。"""
        out, seen = [], set()
        items = ((self.blueprint,) if self.blueprint is not None else ()) + self.blueprints
        for bp in (resolve_ref(x) for x in items):
            if bp is None or id(bp) in seen:
                continue
            seen.add(id(bp))
            out.append(bp)
        return tuple(out)


def mounted_names(app: Any) -> set:
    """某个 app 上已挂载的插件名集合（挂在 app.extensions["fc_plugins"]）。"""
    exts = getattr(app, "extensions", None)
    if exts is None:
        exts = {}
        setattr(app, "extensions", exts)
    return exts.setdefault("fc_plugins", set())


def register(app: Any, plugin: Plugin) -> bool:
    """核心唯一的插件挂载入口。首次挂载返回 True，重复调用返回 False。

    顺序：解析全部引用（蓝图对象 + setup 函数）→ setup(app) → 逐个挂蓝图。
    解析失败时 app 尚未被改动，不会留下「装了一半」的状态。
    """
    if not isinstance(plugin, Plugin):
        raise TypeError("register() 需要 Plugin 实例，收到 %r" % (type(plugin).__name__,))
    mounted = mounted_names(app)
    if plugin.name in mounted:
        return False
    setup_fn = resolve_ref(plugin.setup) if plugin.setup is not None else None
    bps = plugin.all_blueprints()          # 引用解析失败在这里抛，app 未动
    if setup_fn is not None:
        setup_fn(app)
    have = getattr(app, "blueprints", {})
    for bp in bps:
        if bp.name in have:
            # 与 Flask 自己的断言同语义：同一个对象重复挂载可以跳过，同名却是
            # 另一个对象必须报错——静默跳过等于「插件记为已挂载、蓝图却不是它」
            if have[bp.name] is not bp:
                raise ValueError(
                    "插件 %s 的蓝图 %s 与 app 上已挂的同名蓝图不是同一个对象" % (
                        plugin.name, bp.name))
            continue
        app.register_blueprint(bp)
    mounted.add(plugin.name)
    return True
