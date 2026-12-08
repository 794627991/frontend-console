# -*- coding: utf-8 -*-
"""测试会话期间「不许往真实的工具目录补放文件」这道守卫本身要靠得住。

来历（2026-12-07）：res_boot.applocal_crt 由安装落位、探测前、给 AI 会话拼环境前三处
调用；tests/test_doc_tools.py 的 worker 形态用例没隔离落点，一路写到了用户真实的
offline_runtime\\libreoffice\\program 里。conftest.tool_dir_write_guard 从此在整个
测试会话期间把它包起来。守卫自己必须有对照（AGENTS.md：空结果必须变异自检）——
这里证明它该报时会报、不该报时不拦。
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
import src.app_state as _app_state  # noqa: E402,F401  触发测试自隔离
import conftest as _cf  # noqa: E402
from src.res import res_boot  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    """守卫判「在不在沙箱里」用的就是隔离闸门放行的那几个根：闸门得先生效。"""
    yield


def _guard():
    import importlib.util as iu
    spec = iu.spec_from_file_location("_sandbox_guard_t", os.path.join(ROOT, "tests", "helpers", "sandbox_guard.py"))
    mod = iu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# =====================================================================
# 一、判断本身（带自检）
# =====================================================================

def test_under_tells_inside_from_outside(tmp_path):
    under = _guard().under
    root = tmp_path / "sand"
    inside = root / "a" / "b"
    assert under(root, inside) and under(root, root)
    # 「在外」挑同前缀的兄弟目录与上层：少了分隔符、只比字符串前缀的写法会把它们判成在内
    for outside in (str(root) + "-evil", tmp_path / "sandx", tmp_path):
        assert not under(root, outside), outside
    # 自检：拿已知不同的两个路径比一次，必须报「不在」
    assert under(root, inside) != under(root, str(root) + "-evil")


def test_guard_fails_before_touching_a_dir_outside_the_sandbox(tmp_path):
    g = _guard()
    calls, failed = [], []
    real = lambda kind, root, say=None: calls.append((root, say))   # noqa: E731
    guarded = g.guard(real, lambda: [str(tmp_path / "sand")], failed.append)
    # 在外：判失败，真函数一次都没被调到（fail 这个替身故意不抛——守卫不许指望它会抛）
    guarded("libreoffice", str(tmp_path / "sand-evil"))
    assert len(failed) == 1 and "没有隔离落点" in failed[0] and calls == []
    # 在内：放行，不再判失败，原样转给真函数（连 say 一起）
    said = []
    guarded("libreoffice", str(tmp_path / "sand" / "libreoffice"), said.append)
    assert len(failed) == 1
    assert calls == [(str(tmp_path / "sand" / "libreoffice"), said.append)]


# =====================================================================
# 二、conftest 装上的那道守卫，对着真实的被测代码走一遍
# =====================================================================

def test_the_guard_is_installed_around_the_real_function():
    assert res_boot.applocal_crt.__name__ == "guarded"
    assert _cf.tool_dir_write_guard.__name__ == "tool_dir_write_guard"


def test_a_call_aimed_at_the_real_tool_dir_fails_and_writes_nothing(tmp_path):
    """对着真实落点的位置调一次（只算路径：守卫在调真函数之前就判失败）。失败抛的是
    pytest 的 Failed——不是 Exception 的子类，被测代码里的 except Exception 兜不住。"""
    target = os.path.join(ROOT, "offline_runtime", "never-created-" + str(os.getpid()))
    with pytest.raises(pytest.fail.Exception) as e:
        res_boot.applocal_crt("libreoffice", target)
    assert "没有隔离落点" in str(e.value)
    assert not os.path.exists(target)


def test_a_dir_inside_the_sandbox_goes_through_to_the_real_function(tmp_path):
    root = tmp_path / "libreoffice"
    prog = root / "program"
    os.makedirs(str(prog))
    os.makedirs(str(root / "System64"))
    with open(str(prog / "soffice.exe"), "wb") as f:
        f.write(b"x")
    with open(str(root / "System64" / "msvcp140.dll"), "wb") as f:
        f.write(b"crt")
    assert res_boot.applocal_crt("libreoffice", str(root)) == ["msvcp140.dll"]
    assert os.path.isfile(str(prog / "msvcp140.dll"))


# =====================================================================
# 三、探测缓存那道守卫（同一个闸门里多包的 _write_state / _pop_state）
# =====================================================================

def test_guard_state_fails_before_writing_outside_the_sandbox(tmp_path):
    g = _guard()
    calls, failed = [], []
    where = [str(tmp_path / "tool" / "offline_runtime" / ".fcpk.json")]
    guarded = g.guard_state(lambda d=None: calls.append(d), lambda: [str(tmp_path / "sand")],
                           failed.append, lambda: where[0])
    guarded({"last_probe": {}})                    # 在外：判失败，真函数一次都没被调到
    assert len(failed) == 1 and "没有隔离落点" in failed[0] and calls == []
    where[0] = str(tmp_path / "sand" / "offline_runtime" / ".fcpk.json")   # 在内：放行
    guarded({"res_ignore": ["x"]})
    assert len(failed) == 1 and calls == [{"res_ignore": ["x"]}]


def test_the_state_guard_is_installed_around_the_real_functions():
    assert res_boot._write_state.__name__ == "guarded"
    assert res_boot._pop_state.__name__ == "guarded"


def test_a_probe_cache_write_aimed_at_the_real_tool_dir_fails(tmp_path, monkeypatch):
    """对着真实的落点、真实的允许根、真实的 fail 判一次：源码形态下 app_dir() 就是项目根，
    它不在允许落盘的根里——判失败。真函数换成记录器：这条用例自己绝不写探测缓存（守卫
    要是失效，被判失败的是它，而不是用户的 .fcpk.json）。"""
    calls = []
    guarded = _guard().guard_state(lambda d: calls.append(d), _cf.allowed_temp_roots,
                                  pytest.fail, res_boot._state_file)
    monkeypatch.setattr(res_boot, "app_dir", lambda: ROOT)          # 真实的工具根
    with pytest.raises(pytest.fail.Exception) as e:
        guarded({"never": "written"})
    assert "没有隔离落点" in str(e.value) and calls == []
    monkeypatch.setattr(res_boot, "app_dir", lambda: str(tmp_path))  # 指进沙箱：放行
    assert guarded({"res_ignore": ["x"]}) is None and calls == [{"res_ignore": ["x"]}]
