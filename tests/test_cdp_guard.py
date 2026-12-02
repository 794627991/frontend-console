# -*- coding: utf-8 -*-
"""CDP 调用方白名单的行为用例（a706 评审第八节第 4 项）。

评审原话：`tests` 里对 `_isolated_port_set` / `_is_test_process` /
`_caller_allowed` 的引用为零，把豁免改回 `if _is_test_process(): return True`
没有一条用例会红。

四条用例对应评审列的四种情形：
  1. 不设隔离端口 → 拒绝；
  2. **导入前**设隔离端口 → 放行；
  3. 导入**之后**才设环境变量 → 仍拒绝（评审 B1-1 的脱钩正是这个）；
  4. `list_targets` 没有合法调用方时报错。

第 2/3 条要用子进程：`_DEBUG_PORT` 是模块导入时求值的常量，同进程内改不动。
子进程都跑在隔离状态（`FC_TEST_CHILD=1` + 自家 state 目录），不碰真实工具。
"""
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run(code, env_extra=None):
    """在子进程里跑一段代码，返回 stdout。**显式带上测试身份**——
    子进程不导入 app_state 时认不出 pytest（AGENTS.md 点名的边界）。"""
    env = dict(os.environ)
    env["FC_TEST_CHILD"] = "1"
    env["PYTHONPATH"] = ROOT
    env.pop("FC_CDP_PORT", None)
    for k, v in (env_extra or {}).items():
        env[k] = v
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


PROBE = (
    "import sys; sys.path.insert(0, %r)\n"
    "from src.harness import devtools_cdp as cdp\n"
    "print(cdp._DEBUG_PORT)\n"
    "print(cdp._isolated_port_set())\n"
    "print(cdp._caller_allowed())\n"
) % ROOT


def test_no_isolated_port_rejects():
    """不设 FC_CDP_PORT → 连 9222，豁免不成立、无合法调用方 → 拒绝。"""
    out = _run(PROBE).splitlines()
    assert out[0] == "9222"
    assert out[1] == "False", "未设隔离端口时 _isolated_port_set 必须为假"
    assert out[2] == "False", "测试进程也不能裸连真实 9222"


def test_isolated_port_set_before_import_allows():
    """导入前设隔离端口 → `_DEBUG_PORT` 就是它，测试豁免成立。"""
    out = _run(PROBE, {"FC_CDP_PORT": "19999"}).splitlines()
    assert out[0] == "19999", "导入期求值，端口应跟着环境变量"
    assert out[1] == "True"
    assert out[2] == "True"


def test_port_set_after_import_still_rejects():
    """**导入之后**再设环境变量 → 连的仍是 9222，豁免必须不成立。

    这就是评审 B1-1 的洞：旧实现 `_isolated_port_set()` 每次重读环境变量，
    于是「先 import 再 os.environ[...] = 19999」能让豁免成立而 socket 去 9222。
    """
    code = (
        "import sys, os; sys.path.insert(0, %r)\n"
        "from src.harness import devtools_cdp as cdp\n"
        "port_before = cdp._DEBUG_PORT\n"
        "os.environ['FC_CDP_PORT'] = '19999'\n"
        "print(port_before)\n"
        "print(cdp._DEBUG_PORT)\n"
        "print(cdp._isolated_port_set())\n"
        "print(cdp._caller_allowed())\n"
    ) % ROOT
    out = _run(code).splitlines()
    assert out[0] == "9222" and out[1] == "9222"
    assert out[2] == "False", "实际要连的端口还是 9222，豁免必须为假"
    assert out[3] == "False"


def test_list_targets_requires_guard():
    """`list_targets` 没有合法调用方时必须报错（评审 B1-2）。

    旧实现直接 GET /json/list，没有 guard——`tests/regression/cdp_lib.py`
    就是这么在没设端口的情况下访问了真实 9222。"""
    code = (
        "import sys; sys.path.insert(0, %r)\n"
        "from src.harness import devtools_cdp as cdp\n"
        "try:\n"
        "    cdp.list_targets(9222)\n"
        "except cdp.DevtoolsError as e:\n"
        "    print('BLOCKED', '裸连' in str(e))\n"
        "else:\n"
        "    print('NOT-BLOCKED')\n"
    ) % ROOT
    assert _run(code) == "BLOCKED True"


def test_cdp_lib_reads_endpoint_json_not_9222():
    """`tests/regression/cdp_lib.py` 不该硬编码 9222 去发现后端地址。"""
    p = os.path.join(ROOT, "tests", "regression", "cdp_lib.py")
    with open(p, encoding="utf-8") as f:
        src = f.read()
    # 注释 / docstring 里提到 9222 是为解释历史，不算硬编码；只看代码行
    code = "\n".join(l for l in src.splitlines()
                     if not l.lstrip().startswith("#"))
    body = code.split('"""')
    # 奇数下标是 docstring 内文，剔除
    code = "".join(s for i, s in enumerate(body) if i % 2 == 0)
    assert 'list_targets(9222' not in code
    assert '"9222"' not in code, "cdp_lib 仍在代码里硬编码 9222（评审 B1-2）"
    assert 'get("REGRESSION_CDP_PORT", "9222")' not in code


# ---- 2026-11-30 评审 P1-1：豁免必须按**实际要连的端口**判 ----------------

def test_guard_uses_actual_port_not_module_constant():
    """隔离端口指向 19999，但调用方传 9222 → 必须拒绝。

    旧实现 `_guard_caller(what)` 不看参数，豁免只看 `_DEBUG_PORT`；于是
    「测试身份 + FC_CDP_PORT=19999」之后 `list_targets(9222)` 照样放行。
    """
    code = (
        "import sys; sys.path.insert(0, %r)\n"
        "from src.harness import devtools_cdp as cdp\n"
        "print('port', cdp._DEBUG_PORT)\n"
        "print('allowed_19999', cdp._caller_allowed(19999))\n"
        "print('allowed_9222', cdp._caller_allowed(cdp._DEFAULT_CDP_PORT))\n")
    code = code % ROOT
    out = _run(code, {"FC_CDP_PORT": "19999"}).splitlines()
    assert out[0] == "port 19999"
    assert out[1] == "allowed_19999 True"
    assert out[2] == "allowed_9222 False", "传 9222 时豁免必须不成立"


def test_guard_blocks_real_port_even_if_isolated_set():
    """同样条件下 `list_targets(9222)` 必须真报错（端到端，不只是谓词）。"""
    code = (
        "import sys; sys.path.insert(0, %r)\n"
        "from src.harness import devtools_cdp as cdp\n"
        "try:\n"
        "    cdp.list_targets(9222)\n"
        "except cdp.DevtoolsError as e:\n"
        "    print('BLOCKED', '裸连' in str(e))\n"
        "else:\n"
        "    print('NOT-BLOCKED')\n")
    code = code % ROOT
    assert _run(code, {"FC_CDP_PORT": "19999"}) == "BLOCKED True"


def test_guard_allows_isolated_port_when_isolated_set():
    """隔离端口本身仍要放行——否则回归套件连自家 Chrome 都被拒。"""
    code = (
        "import sys; sys.path.insert(0, %r)\n"
        "from src.harness import devtools_cdp as cdp\n"
        "print(cdp._caller_allowed(19999))\n"
        "print(cdp._caller_allowed(29999))\n")
    code = code % ROOT
    out = _run(code, {"FC_CDP_PORT": "19999"}).splitlines()
    assert out == ["True", "True"], out


def test_regression_lib_passes_its_real_port():
    """回归库每个 CDP 调用点都要把**自己的实际端口**传进去。

    否则 guard 只能看到 `_DEBUG_PORT`（可能还是 9222），headless 自起的
    Chrome 会被整体拒绝（评审 P1-1 的第二面）。
    """
    p = os.path.join(ROOT, "tests", "regression", "cdp_lib.py")
    src = open(p, encoding="utf-8").read()
    code = "\n".join(l for l in src.splitlines()
                     if not l.lstrip().startswith("#"))
    body = code.split('"""')
    code = "".join(s for i, s in enumerate(body) if i % 2 == 0)
    assert "dc.list_targets(self.port)" in code, "list_targets 没传实际端口"
    assert "dc.CdpSession(self.port" in code, "CdpSession 没传实际端口"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
