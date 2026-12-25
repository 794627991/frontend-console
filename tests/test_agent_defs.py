# -*- coding: utf-8 -*-
"""子代理定义管理页的后端：GET 清单的解析与分类、四个动作（create/delete/set_state/set_builtin）、
以及 merge_subagent_state 的「手设保留」语义（管理页给内置子代理手设的模型在方案没指定时持续生效）。

沙箱：agents_dir / subagent_state_path 都从 tool_root() 推（zcode_launch_cfg），夹具把两个模块手里
的 app_state 换成临时目录里的（与 test_zcode_launch_cfg 同一份做法）——真实的数据目录一个字节不碰。
项目级定义跟着会话工作目录走，routes._sessions 换成测试自己的表。
动作走 Flask test_client（蓝图只挂 harness_bp；路由壳一并测到）；一次进程都不拉。
"""
import json
import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.harness import zcode_launch_cfg as zl     # noqa: E402
from src.harness import routes as rt               # noqa: E402


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    """本文件写盘：先过隔离闸门。"""


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """换掉两个模块手里那份 app_state（同 test_zcode_launch_cfg）：工具目录的数据目录、数据目录
    都在临时目录里。routes 的会话表也换成测试自己的。"""
    from src import app_state as st
    tool = tmp_path / "tool" / "data"
    tool.mkdir(parents=True)
    data = tmp_path / "data"
    data.mkdir()
    ns = types.SimpleNamespace(
        TOOL_DATA_DIR=str(tool), DATA_DIR=str(data), REPLACE_WAIT=st.REPLACE_WAIT,
        replace_retry=st.replace_retry, VENDOR_DIR=str(tmp_path / "res" / "vendor"),
        APP_DIR=str(tmp_path / "app"), RUNTIME_DIR=str(tmp_path / "res" / "runtime"),
        OFFLINE_DIR=str(tmp_path / "res" / "offline_assets"))
    monkeypatch.setattr(zl, "_st", ns)
    monkeypatch.setattr(rt, "_st", ns)
    sessions = {}
    monkeypatch.setattr(rt, "_sessions", sessions)
    ns.sessions = sessions
    return ns


@pytest.fixture
def client(sandbox):
    """test_client（同 test_session_launch 的做法）：只挂 harness_bp。"""
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(rt.harness_bp)
    app.config["TESTING"] = True
    return app.test_client()


def _post(client, body):
    r = client.post("/api/harness/agent_defs", json=body)
    return r.get_json(), r.status_code


def _get(client, q=""):
    r = client.get("/api/harness/agent_defs" + q)
    return r.get_json(), r.status_code


DEF_MD = """---
name: code-reviewer
description: 审代码的
color: blue
model: fc-90fd8f044d/glm-5.3
thoughtLevel: high
memory: user
tools: Read, Grep
injectAgentsMd: true
---

你是一个审代码的助手，只看不改。
"""


def _state_path():
    return zl.subagent_state_path()


def _write_state(doc):
    os.makedirs(os.path.dirname(_state_path()), exist_ok=True)
    with open(_state_path(), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)


def _write_def(text=DEF_MD, name="code-reviewer.md"):
    d = zl.agents_dir()
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return p


# ====================================================================== merge_subagent_state：手设保留

SEL = {"providerId": "fc-90fd8f044d", "modelId": "glm-5.3", "options": {"reasoningLevel": "max"}}
OTHER = {"providerId": "fc-90fd8f044d", "modelId": "glm-5.3-flash"}


def test_merge_keeps_a_manual_generic_override_when_the_scheme_picks_nothing(sandbox):
    """手设的 general-purpose 覆盖：方案没指定通用子代理模型时保留（不被投影摘掉）、不写跟随标记。"""
    state = {"disabledAgentIds": [], "builtInModelSelectionOverrides": {"general-purpose": dict(SEL)},
             "builtInModelInheritParent": []}
    out = zl.merge_subagent_state(state, None, "fc-90fd8f044d")
    assert out["builtInModelSelectionOverrides"]["general-purpose"] == SEL, "手设的覆盖原样保住"
    assert "general-purpose" not in out["builtInModelInheritParent"], "手设在场时不写跟随标记（基座以覆盖为准）"


def test_merge_still_drops_a_manual_override_pointing_at_another_provider(sandbox):
    """手设指向别家 provider（这条会话的配置里没有它，留着派子代理就起不来）：照旧摘掉、回跟随。"""
    state = {"builtInModelSelectionOverrides": {"general-purpose": {"providerId": "fc-other", "modelId": "x"}},
             "builtInModelInheritParent": []}
    out = zl.merge_subagent_state(state, None, "fc-90fd8f044d")
    assert "general-purpose" not in out["builtInModelSelectionOverrides"], "别家的摘掉"
    assert "general-purpose" in out["builtInModelInheritParent"], "摘了就回跟随主会话"


def test_merge_the_scheme_value_still_wins_over_a_manual_override(sandbox):
    """方案指定了通用子代理模型：投影照旧写方案的值，手设让位（方案指定优先）。"""
    state = {"builtInModelSelectionOverrides": {"general-purpose": dict(SEL)}, "builtInModelInheritParent": []}
    out = zl.merge_subagent_state(state, dict(OTHER), "fc-90fd8f044d")
    assert out["builtInModelSelectionOverrides"]["general-purpose"] == OTHER, "方案的值赢"
    assert "general-purpose" not in out["builtInModelInheritParent"]


def test_merge_explore_overrides_and_the_rest_are_left_alone(sandbox):
    """别的内置子代理（Explore）的覆盖原样保留；禁用清单、插件覆盖、不认识的键都原样带着。"""
    state = {"disabledAgentIds": ["user:user:x"], "builtInModelSelectionOverrides": {"Explore": dict(OTHER)},
             "builtInModelInheritParent": ["Explore"], "pluginAgentModelSelectionOverrides": {"p": dict(OTHER)},
             "futureKey": 1}
    out = zl.merge_subagent_state(state, None, "fc-90fd8f044d")
    assert out["builtInModelSelectionOverrides"] == {"Explore": OTHER}
    # 盘上没有手设的通用子代理覆盖、方案也没指定：general-purpose 回跟随（原语义）；Explore 的跟随标记原样带着
    assert sorted(out["builtInModelInheritParent"]) == ["Explore", "general-purpose"]
    assert out["disabledAgentIds"] == ["user:user:x"]
    assert out["pluginAgentModelSelectionOverrides"] == {"p": OTHER}
    assert out["futureKey"] == 1
    assert out["builtInModelDefaultsRevision"] >= zl.SUBAGENT_STATE_REVISION


def test_merge_without_any_override_follows_the_main_model(sandbox):
    """盘上什么都没有、方案也没指定：跟随标记写上（原语义不变）。"""
    out = zl.merge_subagent_state({}, None, "fc-90fd8f044d")
    assert out["builtInModelSelectionOverrides"] == {}
    assert "general-purpose" in out["builtInModelInheritParent"]


# ====================================================================== 清单解析

def test_listing_reads_builtin_overrides_and_custom_defs(sandbox, client):
    """清单：内置两项带当前覆盖与跟随标记；自定义解析出各键；模型下拉的选项由后端拼好。"""
    _write_state({"builtInModelSelectionOverrides": {"general-purpose": dict(SEL)},
                  "builtInModelInheritParent": ["Explore"]})
    _write_def()
    out, code = _get(client)
    assert code == 200 and out["ok"] is True
    bp = {b["name"]: b for b in out["builtin"]}
    assert set(bp) == {"general-purpose", "Explore"}
    assert bp["general-purpose"]["model"] == "glm-5.3" and bp["general-purpose"]["thought"] == "max"
    assert bp["Explore"]["model"] == "" and bp["Explore"]["follow"] is True
    row = out["custom"][0]
    assert row["name"] == "code-reviewer" and row["scope"] == "user"
    assert row["desc"] == "审代码的" and row["color"] == "blue"
    assert row["model"] == "fc-90fd8f044d/glm-5.3" and row["thought"] == "high"
    assert row["tools"] == ["Read", "Grep"] and row["inject"] is True
    assert row["disabled"] is False and row["model_void"] is False
    assert row["prompt_chars"] == len("你是一个审代码的助手，只看不改。")


def test_listing_marks_a_disabled_user_def_and_ignores_state_file_errors(sandbox, client):
    """停用的自定义项 disabled=True；状态文件坏掉时内置降级、自定义清单照给（路由壳给 warn）。"""
    _write_def()
    _write_state({"disabledAgentIds": ["user:user:code-reviewer"]})
    out, _ = _get(client)
    assert out["custom"][0]["disabled"] is True
    # 状态文件坏掉：不 500，内置照给（值为空）、带上 warn
    with open(_state_path(), "w", encoding="utf-8") as f:
        f.write("{not json")
    out2, code2 = _get(client)
    assert code2 == 200
    assert [b["name"] for b in out2["builtin"]] == ["general-purpose", "Explore"]
    assert out2["builtin"][0]["model"] == ""
    assert out2["custom"][0]["name"] == "code-reviewer", "自定义清单不受状态文件影响"
    assert "warn" in out2, "坏了要如实说"


def test_listing_project_scope_needs_a_session_and_is_per_cwd(sandbox, client):
    """项目级定义：会话的 .zcode/agents 下的也算；没有会话就没有项目级。"""
    ns = sandbox
    cwd = os.path.join(str(ns.DATA_DIR), "proj")
    d = os.path.join(cwd, ".zcode", "agents")
    os.makedirs(d)
    with open(os.path.join(d, "proj-x.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: proj-x\ndescription: 项目级的\n---\n\n正文\n")
    out, _ = _get(client)
    assert out["custom"] == [], "没有会话：没有项目级"
    ns.sessions["s1"] = types.SimpleNamespace(cwd=cwd)
    out2, _ = _get(client, "?sid=s1")
    assert [r["name"] for r in out2["custom"]] == ["proj-x"]
    assert out2["custom"][0]["scope"] == "project"
    assert out2["custom"][0]["disabled"] is False, "项目级基座不停用（禁用清单只对用户级生效）"


# ====================================================================== 动作

def test_create_writes_a_readable_def_and_rejects_bad_input(sandbox, client):
    """新增：写出的文件能被清单读回；保留名、重名、非法名、缺描述、模型写法、档位没有模型都拒。"""
    r, code = _post(client, {"action": "create", "scope": "user", "name": "my-agent", "desc": "干活的",
                             "color": "blue", "model": "fc-90fd8f044d/glm-5.3", "thought": "high",
                             "tools": "Read, Grep", "prompt": "只做这件事", "inject": True})
    assert code == 200 and r["ok"] is True
    out, _ = _get(client)
    row = out["custom"][0]
    assert [row["name"], row["desc"], row["model"], row["thought"], row["color"]] == \
        ["my-agent", "干活的", "fc-90fd8f044d/glm-5.3", "high", "blue"]
    assert row["tools"] == ["Read", "Grep"] and row["inject"] is True
    assert os.path.basename(row["file"]) == "my-agent.md"
    # 作用域不写进 memory 行：基座的 memory 是持久记忆的存放层级（在场即启用持久记忆），
    # 表单的「作用域」只是定义文件的位置——两个概念。变异对照：恢复写 memory 行这条就红
    assert row["memory"] == "user", "清单读侧仍显示 scope 缺省（文件没写 memory 行，user 是读侧缺省）"
    with open(os.path.join(zl.agents_dir(), row["file"]), encoding="utf-8-sig") as f:
        fm_src = f.read()
    assert not any(line.strip().startswith("memory:") for line in fm_src.splitlines()),         "文件里不该有 memory 行（作用域只由文件目录表达）"
    # 重名
    assert _post(client, {"action": "create", "scope": "user", "name": "my-agent", "desc": "另一个"})[1] == 400
    # 保留名（基座的 RESERVED_AGENT_NAMES）
    assert _post(client, {"action": "create", "scope": "user", "name": "general-purpose", "desc": "x"})[1] == 400
    assert _post(client, {"action": "create", "scope": "user", "name": "Explore", "desc": "x"})[1] == 400
    # 名字非法（路径字符、空）
    assert _post(client, {"action": "create", "scope": "user", "name": "../evil", "desc": "x"})[1] == 400
    assert _post(client, {"action": "create", "scope": "user", "name": "", "desc": "x"})[1] == 400
    # 缺描述（基座没有描述的定义不加载）
    assert _post(client, {"action": "create", "scope": "user", "name": "no-desc", "desc": ""})[1] == 400
    # 模型写法：要完整的「供应方/模型名」；档位要跟着模型
    assert _post(client, {"action": "create", "scope": "user", "name": "m1", "desc": "x", "model": "glm-5.3"})[1] == 400
    assert _post(client, {"action": "create", "scope": "user", "name": "m2", "desc": "x", "model": "a/b$c"})[1] == 400
    assert _post(client, {"action": "create", "scope": "user", "name": "m3", "desc": "x", "thought": "max"})[1] == 400
    assert _post(client, {"action": "create", "scope": "user", "name": "m4", "desc": "x", "model": "a/b", "thought": "ultra"})[1] == 400
    # 未知动作
    assert _post(client, {"action": "wat"})[1] == 400


def test_create_project_scope_writes_into_the_session_cwd(sandbox, client):
    """项目级新增：写进会话工作目录的 .zcode/agents；没有会话拒。"""
    ns = sandbox
    assert _post(client, {"action": "create", "scope": "project", "name": "p1", "desc": "x"})[1] == 400
    cwd = os.path.join(str(ns.DATA_DIR), "proj2")
    ns.sessions["s1"] = types.SimpleNamespace(cwd=cwd)
    r, code = _post(client, {"action": "create", "scope": "project", "sid": "s1", "name": "p1", "desc": "x"})
    assert code == 200 and r["ok"] is True
    assert os.path.exists(os.path.join(cwd, ".zcode", "agents", "p1.md"))


def test_delete_removes_the_file_and_refuses_builtin(sandbox, client):
    """删除：内置拒；文件删掉；找不到如实报 404。"""
    p = _write_def()
    assert _post(client, {"action": "delete", "scope": "user", "name": "general-purpose"})[1] == 400
    r, code = _post(client, {"action": "delete", "scope": "user", "name": "code-reviewer"})
    assert code == 200 and r["ok"] is True
    assert not os.path.exists(p)
    assert _post(client, {"action": "delete", "scope": "user", "name": "code-reviewer"})[1] == 404


def test_delete_clears_a_leftover_disabled_entry(sandbox, client):
    """停用过的定义删掉后，禁用清单里它的 ID 一并摘掉——不摘的话重建同名会被旧登记一建就停掉
    （基座按 ID 挡，不看文件还在不在）。"""
    _write_state({})
    _write_def()
    _post(client, {"action": "set_state", "scope": "user", "name": "code-reviewer", "enabled": False})
    doc, _ = zl.read_subagent_state()
    assert doc["disabledAgentIds"] == ["user:user:code-reviewer"]
    r, code = _post(client, {"action": "delete", "scope": "user", "name": "code-reviewer"})
    assert code == 200 and r["ok"] is True and "warn" not in r
    doc, _ = zl.read_subagent_state()
    assert doc["disabledAgentIds"] == [], "删了就清登记"
    # 对照：没停过的删除不动清单（也不写修订标记之外的东西）
    _write_def()
    r2, _ = _post(client, {"action": "delete", "scope": "user", "name": "code-reviewer"})
    assert r2["ok"] is True


def test_set_state_toggles_the_builtin_format_id(sandbox, client):
    """启停：写的是基座 createAgentStateId 口径的 ID（user:user:<小写>）；启用摘掉。"""
    _write_state({})
    r, code = _post(client, {"action": "set_state", "scope": "user", "name": "Code-Reviewer", "enabled": False})
    assert code == 200 and r["ok"] is True
    doc, _ = zl.read_subagent_state()
    assert doc["disabledAgentIds"] == ["user:user:code-reviewer"], "名字小写、前缀 user:user:"
    assert doc["builtInModelDefaultsRevision"] >= zl.SUBAGENT_STATE_REVISION, "修订标记抬高"
    _post(client, {"action": "set_state", "scope": "user", "name": "Code-Reviewer", "enabled": True})
    doc, _ = zl.read_subagent_state()
    assert doc["disabledAgentIds"] == []
    # 项目级拒（基座只对用户级认禁用）；缺名字拒
    assert _post(client, {"action": "set_state", "scope": "project", "name": "x", "enabled": False})[1] == 400
    assert _post(client, {"action": "set_state", "scope": "user", "name": "", "enabled": False})[1] == 400


def test_set_builtin_writes_override_or_back_to_follow(sandbox, client):
    """内置模型档位：手设写覆盖并摘跟随标记；清掉删覆盖、回跟随；只认两个内置名。"""
    _write_state({})
    r, code = _post(client, {"action": "set_builtin", "name": "Explore",
                             "model": "fc-90fd8f044d/glm-5.3", "thought": "high"})
    assert code == 200 and r["ok"] is True
    doc, _ = zl.read_subagent_state()
    assert doc["builtInModelSelectionOverrides"]["Explore"] == \
        {"providerId": "fc-90fd8f044d", "modelId": "glm-5.3", "options": {"reasoningLevel": "high"}}
    assert "Explore" not in doc["builtInModelInheritParent"]
    _post(client, {"action": "set_builtin", "name": "Explore", "model": "", "thought": ""})
    doc, _ = zl.read_subagent_state()
    assert "Explore" not in doc["builtInModelSelectionOverrides"], "清掉手设"
    assert "Explore" in doc["builtInModelInheritParent"], "回到跟随会话"
    # 档位与模型的各种不对；内置名只认两个
    assert _post(client, {"action": "set_builtin", "name": "Explore", "model": "", "thought": "max"})[1] == 400
    assert _post(client, {"action": "set_builtin", "name": "Explore", "model": "a/b", "thought": "ultra"})[1] == 400
    assert _post(client, {"action": "set_builtin", "name": "custom-x", "model": "b/c"})[1] == 400
    assert _post(client, {"action": "set_builtin", "name": "Explore", "model": "a$b/c"})[1] == 400


def test_state_write_fails_soft_when_the_file_is_broken(sandbox, client):
    """状态文件坏掉时动作如实报（500），不把坏文件盖上、也不落半截。"""
    os.makedirs(os.path.dirname(_state_path()), exist_ok=True)
    with open(_state_path(), "w", encoding="utf-8") as f:
        f.write("{broken")
    r, code = _post(client, {"action": "set_state", "scope": "user", "name": "x", "enabled": False})
    assert code == 500 and r["ok"] is False
    with open(_state_path(), encoding="utf-8") as f:
        assert f.read() == "{broken", "坏文件原样留着（等用户修），没有被盖"
