# -*- coding: utf-8 -*-
"""域间能力表（积木 2.0 第 1 批；2026-12-03 用户拍板：能力 = 域对外导出的一个子模块）。

为什么要有它：域 A 写 ``from src.harness import skills_repo``——不管写在模块顶层
还是函数里——都是编译期绑定：把 ``src/harness/`` 目录删掉，A 走到那条路径照样
ImportError。函数内延迟导入只是把错误从启动期挪到运行期，不是解耦。能力表把
「拿别的域的东西」变成一次运行期查表::

    sr = cap.require("harness", "skills_repo")   # 提供方在：拿到的就是那个模块对象
    sr = cap.lookup("harness", "skills_repo")    # 提供方不在：None，调用点自己降级

查表**永远不 import 任何东西**，所以永远不会 ImportError。能力由 ``Plugin.provides``
声明，插件挂载成功后才登记（``plugin.register`` 的最后一步）；域目录不存在、或它
的插件挂载失败 = 能力不在表里。于是「删掉一个域目录」对其余域只表现为「查不到」，
而不是崩溃——这就是积木 2.0 的验收判据。

粒度为什么是子模块而不是函数（用户拍板）：子模块正是现有 ``EXPORTS`` 契约的单位，
``provides`` 必须是 ``EXPORTS`` 的子集；74 处域间导入改写后拿到的仍是同一个模块
对象，语义等价、改动机械。函数级能力（一个名字一个 ``provide``）要为每个被别域
用到的函数 / 类 / 常量单独登记、两边同步，留给真需要「可替换实现」的场合。

两条使用纪律（tests/test_capability.py 静态强制）：
  1. **域间查表只许写在函数 / 方法体内。** 模块顶层查表会让「模块能否导入」
     取决于「挂载走到哪一步」——那是把加载顺序问题换个地方藏起来。
  2. **查表的名字必须是字面量，且在某个插件的 ``provides`` 里**（没有孤儿消费）。

必要依赖不要用能力表：本域缺了对方就根本无法工作的（如 harness 缺 eventlog），
保持顶层 import 并在 plugin.py 写 ``requires``——让失败发生在挂载期、由 registry
接住并级联跳过依赖方，比运行到一半才降级干净。

本模块不依赖 plugin / registry（它们依赖本模块），也不做任何 I/O。
"""
import threading
from typing import Any, Dict, Iterable, Optional, Tuple

_LOCK = threading.RLock()
_IMPL: Dict[str, Any] = {}        # "域/子模块" → 模块对象
_OWNER: Dict[str, str] = {}       # "域/子模块" → 提供它的插件名


class CapabilityMissing(RuntimeError):
    """require() 查不到能力时抛。domain / module 可编程取用。"""

    def __init__(self, domain: str, module: str, present: Tuple[str, ...] = ()):
        self.domain = domain
        self.module = module
        msg = ("能力 %s/%s 未提供：提供方是 %s 域（src/%s/plugin.py 里的插件须声明 "
               "provides=(%r,)）——该域目录不存在、或它的插件挂载失败时就会缺，"
               "插件加载错误见启动日志的 [plugin] 行"
               % (domain, module, domain, domain, module))
        if present:
            msg += "；%s 域当前提供：%s" % (domain, "、".join(present))
        super().__init__(msg)


def key(domain: str, module: str) -> str:
    return domain + "/" + module


def _check_name(domain: Any, module: Any) -> None:
    for what, v in (("域", domain), ("子模块", module)):
        if not isinstance(v, str) or not v.isidentifier():
            raise ValueError("能力的%s名必须是合法标识符，收到 %r" % (what, v))


def provide(domain: str, module: str, impl: Any, owner: str = "") -> None:
    """登记一个能力。同一插件、同一对象重复登记幂等；别的对象或别的插件名抢同一个
    名字 → ValueError（不覆盖——「后挂的赢」等于静默换实现）。owner 是提供它的
    插件名，诊断用。"""
    _check_name(domain, module)
    with _LOCK:
        provide_all(((domain, module, impl),), owner=owner)


def provide_all(items: Iterable[Tuple[str, str, Any]], owner: str = "") -> None:
    """两段式登记：先核对整批都没有冲突，再统一写入——中途出错不留半截。"""
    items = tuple(items)
    with _LOCK:
        for domain, module, _impl in items:
            _check_name(domain, module)
            k = key(domain, module)
            # 同一对象、同一插件重复登记是幂等（同一插件挂到第二个 app 上）；
            # 对象不同 = 别人顶名，插件名不同 = 同一个子模块被两个插件声明——都拒绝
            if k in _IMPL and (_IMPL[k] is not _impl or _OWNER.get(k) != owner):
                raise ValueError("能力 %s 已由插件 %r 提供，插件 %r 不得重复声明"
                                 % (k, _OWNER.get(k), owner))
        for domain, module, impl in items:
            _IMPL[key(domain, module)] = impl
            _OWNER[key(domain, module)] = owner


def withdraw(domain: str = "", module: Optional[str] = None, owner: str = "") -> int:
    """注销能力，返回删掉的条数。
    - 给 (domain, module)：删那一个（同时给了 owner 且对不上登记的提供者 → 不删）
    - 只给 owner：删该插件提供的全部
    - 什么都不给：不删任何东西（防手滑清空整张表；清表请显式调 reset）
    - 只给 domain 不给 module：报错——「删掉一个域的全部能力」没有安全的用法"""
    if domain and not module:
        raise ValueError("withdraw：给了 domain=%r 就必须给 module" % domain)
    n = 0
    with _LOCK:
        for k in list(_IMPL):
            if domain:
                if k != key(domain, module or ""):
                    continue
                if owner and _OWNER.get(k) != owner:
                    continue
            elif owner:
                if _OWNER.get(k) != owner:
                    continue
            else:
                return 0
            del _IMPL[k]
            _OWNER.pop(k, None)
            n += 1
    return n


def lookup(domain: str, module: str, default: Any = None) -> Any:
    """查表：提供方在就返回模块对象，不在返回 default。不 import、不抛错。"""
    with _LOCK:
        return _IMPL.get(key(domain, module), default)


def require(domain: str, module: str) -> Any:
    """查表：提供方不在就抛 CapabilityMissing（带「谁该提供、为什么可能缺」的文案）。
    只在本域缺了对方就无法继续的路径上用；能降级的路径用 lookup 自己处理。"""
    with _LOCK:
        k = key(domain, module)
        if k in _IMPL:
            return _IMPL[k]
        present = tuple(sorted(k.split("/", 1)[1] for k in _IMPL
                               if k.startswith(domain + "/")))
    raise CapabilityMissing(domain, module, present)


def provided() -> Dict[str, Any]:
    """当前全部能力（快照：{"域/子模块": 模块对象}）——诊断与自检用。"""
    with _LOCK:
        return dict(_IMPL)


def owners() -> Dict[str, str]:
    """{"域/子模块": 提供它的插件名}（快照）。"""
    with _LOCK:
        return dict(_OWNER)


def reset() -> None:
    """清空整张表。只给测试与自检用；运行期卸载能力走 withdraw(owner=...)。"""
    with _LOCK:
        _IMPL.clear()
        _OWNER.clear()
