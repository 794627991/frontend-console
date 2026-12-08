# -*- coding: utf-8 -*-
"""测试会话期间的工具目录写盘守卫（conftest.tool_dir_write_guard 用）。

res_boot.applocal_crt 会往工具目录 offline_runtime\\<kind>\\ 里写 DLL（安装包自带、
解包后没放在生效位置的运行库）。它有三处调用：安装落位、探测前、给 AI 会话拼环境
前。测试里后两处的落点常常没人隔离——build_env 原先只算路径不写盘，用例就放心地
用真的 runtime_root。2026-12-07 实锤：tests/test_doc_tools.py 的 worker 形态用例
一路写到了用户真实的 offline_runtime\\libreoffice\\program 里。

所以整个测试会话期间把它包起来：要写的目录不在允许落盘的根里，当场判失败。
失败抛的是 pytest 的 Failed（OutcomeException，不是 Exception 的子类）：被测代码里
「顺带的修复坏了不能拖垮正事」那类 except Exception 兜不住它，守卫的红一定会冒出来。

探测缓存（offline_runtime\\.fcpk.json，res_boot._write_state / _pop_state）同样包：它的落点
按 app_dir() 取工具根，没把 app_dir 指进沙箱的用例会直接刷新用户真实的探测缓存。
（2026-12-08 审计整改时先在一次性沙箱闸里查过：那次 232 次写入全在沙箱内；用户令并进工程。）
"""
import os


def under(root, p):
    """p 是 root 本身或在 root 之下。两边都先解析，大小写按本平台归一。"""
    root = os.path.normcase(os.path.realpath(root))
    p = os.path.normcase(os.path.realpath(p))
    return p == root or p.startswith(root + os.sep)


def guard(real, allowed_roots, fail):
    """把 applocal_crt 包起来。allowed_roots() 每次现算允许落盘的根；fail(msg) 判失败
    （按契约会抛；万一没抛也不许往下写）。"""
    def guarded(kind, root, say=None):
        if not any(under(r, root) for r in allowed_roots()):
            fail("测试要往沙箱之外的工具目录补放文件：%s —— 这条用例没有隔离落点" % root)
            return []
        return real(kind, root, say)
    return guarded


def guard_state(real, allowed_roots, fail, where):
    """把探测缓存的写入与单键删除包起来（res_boot._write_state / _pop_state）。落点由
    where() 现算（res_boot._state_file：按 app_dir() 取工具根、不读环境变量）——要写的
    文件不在允许落盘的根里，当场判失败，真函数一次都不调。"""
    def guarded(*a, **k):
        p = where()
        if not any(under(r, os.path.dirname(p)) for r in allowed_roots()):
            fail("测试要往沙箱之外写探测缓存：%s —— 这条用例没有隔离落点" % p)
            return None
        return real(*a, **k)
    return guarded
