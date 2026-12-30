# -*- coding: utf-8 -*-
"""子代理定义管理页的后端：GET 清单的解析与分类、四个动作（create/delete/set_state/set_builtin）、
以及 merge_subagent_state 的「手设说了算」语义（内置子代理的模型只认管理页的手设登记；
「方案指定通用子代理模型」已整套退役，残留的旧值不再有任何一级压过手设）。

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


# ====================================================================== merge_subagent_state：手设说了算

SEL = {"providerId": "fc-90fd8f044d", "modelId": "glm-5.3", "options": {"reasoningLevel": "max"}}
OTHER = {"providerId": "fc-90fd8f044d", "modelId": "glm-5.3-flash"}


def test_merge_keeps_a_manual_generic_override(sandbox):
    """手设的 general-purpose 覆盖（fcManualBuiltIn 里存着值本身）：会话启动时写进覆盖、不写跟随标记。"""
    state = {"disabledAgentIds": [], "builtInModelSelectionOverrides": {"general-purpose": dict(SEL)},
             "builtInModelInheritParent": [], "fcManualBuiltIn": {"general-purpose": dict(SEL)}}
    out = zl.merge_subagent_state(state, "fc-90fd8f044d")
    assert out["builtInModelSelectionOverrides"]["general-purpose"] == SEL, "手设的覆盖原样保住"
    assert "general-purpose" not in out["builtInModelInheritParent"], "手设在场时不写跟随标记（基座以覆盖为准）"
    assert out["fcManualBuiltIn"] == {"general-purpose": SEL}, "手设登记原样带着"


def test_merge_treats_a_pre_registry_file_as_projected_default(sandbox):
    """用户令：有冲突就用默认状态。升级前旧文件没有 fcManualBuiltIn 登记（分不清手设还是投影值）：
    盘上的 general-purpose 覆盖按投影值处理——摘掉、回跟随会话，用户可再配置。"""
    old = {"builtInModelSelectionOverrides": {"general-purpose": dict(SEL)}, "builtInModelInheritParent": []}
    out = zl.merge_subagent_state(old, "fc-90fd8f044d")
    assert "general-purpose" not in out["builtInModelSelectionOverrides"], "无登记的旧值按投影值摘掉"
    assert "general-purpose" in out["builtInModelInheritParent"], "回默认状态（跟随会话）"
    assert out["fcManualBuiltIn"] == {}, "不把无来源旧值登记成手设"
    # 上一轮中间形态的名单键同样不算手设（分不清来源，按默认状态）
    state_list = {"builtInModelSelectionOverrides": {"general-purpose": dict(SEL)},
                  "builtInModelInheritParent": [], "fcManualBuiltIn": ["general-purpose"]}
    out2 = zl.merge_subagent_state(state_list, "fc-90fd8f044d")
    assert "general-purpose" not in out2["builtInModelSelectionOverrides"], "名单形态也按默认状态"
    assert out2["fcManualBuiltIn"] == {}, "名单形态不保留"


def test_merge_drops_a_projected_generic_override_without_a_manual_mark(sandbox):
    """带过 fcManualBuiltIn 键、但登记里没有 general-purpose 时，盘上的覆盖是别的来路写进去的旧值
    （退役前按方案指定写进去的、升级前旧版本写的）：摘掉、回跟随。"""
    state = {"builtInModelSelectionOverrides": {"general-purpose": dict(SEL)}, "builtInModelInheritParent": [],
             "fcManualBuiltIn": {}}
    out = zl.merge_subagent_state(state, "fc-90fd8f044d")
    assert "general-purpose" not in out["builtInModelSelectionOverrides"], "旧投影值摘掉"
    assert "general-purpose" in out["builtInModelInheritParent"], "摘了就回跟随主会话"
    assert out["fcManualBuiltIn"] == {}, "登记保持空"


def test_merge_manual_override_survives_a_roundtrip_across_providers(sandbox):
    """跨 provider 往返：手设在方案 A 写下（fc-aaaa）。方案 B 的会话启动时手设对不上 B——不写、
    回跟随，登记不动；回到 A → 手设值还在、恢复。"""
    A = {"providerId": "fc-aaaa", "modelId": "m-a"}
    s1 = zl.merge_subagent_state({"fcManualBuiltIn": {"general-purpose": dict(A)}}, "fc-bbbb")
    assert "general-purpose" not in s1["builtInModelSelectionOverrides"], "A 的手设对不上 B：不写"
    assert "general-purpose" in s1["builtInModelInheritParent"], "B 的会话：回跟随"
    assert s1["fcManualBuiltIn"] == {"general-purpose": A}, "手设值原样留着（不是逐个字段被覆盖）"
    s3 = zl.merge_subagent_state(dict(s1), "fc-aaaa")
    assert s3["builtInModelSelectionOverrides"]["general-purpose"] == A, "回到 A：手设值恢复"
    assert "general-purpose" not in s3["builtInModelInheritParent"]


def test_set_builtin_on_a_pre_registry_file_leaves_unregistered_override_to_default(sandbox, client):
    """升级前旧文件（无 fcManualBuiltIn 键）上 general-purpose 的旧覆盖没有来源：管理页改 Explore
    不会把它登记成手设（旧值按默认状态：merge 摘掉回跟随）；旧旁路键写盘时清掉。"""
    _write_state({"builtInModelSelectionOverrides": {"general-purpose": {"providerId": "fc-90fd8f044d", "modelId": "glm-5.3"}},
                  "builtInModelInheritParent": []})
    r, code = _post(client, {"action": "set_builtin", "name": "Explore", "model": "fc-90fd8f044d/glm-5.4", "thought": ""})
    assert code == 200 and r["ok"] is True
    doc, _ = zl.read_subagent_state()
    assert "general-purpose" not in doc["fcManualBuiltIn"], "无来源旧值不被登记成手设"
    out = zl.merge_subagent_state(doc, "fc-90fd8f044d")
    assert "general-purpose" not in out["builtInModelSelectionOverrides"], "旧值摘掉回跟随（默认状态）"
    assert "general-purpose" in out["builtInModelInheritParent"]
    # 旧旁路键（中间形态）写盘时清掉
    _write_state({"fcManualBuiltInOverrides": {"general-purpose": {"providerId": "fc-90fd8f044d", "modelId": "glm-5.3"}}})
    _post(client, {"action": "set_builtin", "name": "Explore", "model": "fc-90fd8f044d/glm-5.4", "thought": ""})
    doc3, _ = zl.read_subagent_state()
    assert "fcManualBuiltInOverrides" not in doc3, "旧旁路键清掉"


def test_set_builtin_marks_the_manual_override_and_clears_it_on_follow(sandbox, client):
    """管理页手设 set_builtin 在 fcManualBuiltIn 存值；回到跟随会话把登记摘掉、覆盖删掉。"""
    _write_state({})
    r, code = _post(client, {"action": "set_builtin", "name": "general-purpose",
                             "model": "fc-90fd8f044d/glm-5.3", "thought": "high"})
    assert code == 200 and r["ok"] is True
    doc, _ = zl.read_subagent_state()
    assert doc["fcManualBuiltIn"]["general-purpose"] ==         {"providerId": "fc-90fd8f044d", "modelId": "glm-5.3", "options": {"reasoningLevel": "high"}}
    out = zl.merge_subagent_state(doc, "fc-90fd8f044d")
    assert out["builtInModelSelectionOverrides"]["general-purpose"]["modelId"] == "glm-5.3", "手设被 merge 保住"
    _post(client, {"action": "set_builtin", "name": "general-purpose", "model": "", "thought": ""})
    doc, _ = zl.read_subagent_state()
    assert "general-purpose" not in doc.get("fcManualBuiltIn", {}), "回跟随：手设登记摘掉"
    assert "general-purpose" not in doc["builtInModelSelectionOverrides"]


def test_merge_still_drops_a_manual_override_pointing_at_another_provider(sandbox):
    """手设指向别家 provider（这条会话的配置里没有它，留着派子代理就起不来）：照旧摘掉、回跟随。"""
    state = {"builtInModelSelectionOverrides": {"general-purpose": {"providerId": "fc-other", "modelId": "x"}},
             "builtInModelInheritParent": [],
             "fcManualBuiltIn": {"general-purpose": {"providerId": "fc-other", "modelId": "x"}}}
    out = zl.merge_subagent_state(state, "fc-90fd8f044d")
    assert "general-purpose" not in out["builtInModelSelectionOverrides"], "别家的摘掉"
    assert "general-purpose" in out["builtInModelInheritParent"], "摘了就回跟随主会话"
    assert out["fcManualBuiltIn"]["general-purpose"]["providerId"] == "fc-other", "手设登记留着（切回那家方案还在）"


def test_merge_takes_no_scheme_value_at_all(sandbox):
    """「方案指定一个通用子代理模型」已整套退役（用户令「通用子代理完全退役」）：merge 不再收方案
    的值——传了第三个参数就是 TypeError，谁也别想再把那一级接回来。手设登记说了算。"""
    state = {"builtInModelSelectionOverrides": {}, "builtInModelInheritParent": [],
             "fcManualBuiltIn": {"general-purpose": dict(SEL)}}
    out = zl.merge_subagent_state(state, "fc-90fd8f044d")
    assert out["builtInModelSelectionOverrides"]["general-purpose"] == SEL, "手设的值"
    with pytest.raises(TypeError):
        zl.merge_subagent_state(state, dict(OTHER), "fc-90fd8f044d")
    # 状态文件里退役前按方案指定写下的 general-purpose 覆盖（没有手设登记）：按默认状态摘掉、回跟随
    stale = {"builtInModelSelectionOverrides": {"general-purpose": dict(OTHER)}, "builtInModelInheritParent": []}
    out2 = zl.merge_subagent_state(stale, "fc-90fd8f044d")
    assert "general-purpose" not in out2["builtInModelSelectionOverrides"]
    assert "general-purpose" in out2["builtInModelInheritParent"]


def test_merge_explore_overrides_and_the_rest_are_left_alone(sandbox):
    """别的内置子代理（Explore）的覆盖原样保留；禁用清单、插件覆盖、不认识的键都原样带着。"""
    state = {"disabledAgentIds": ["user:user:x"], "builtInModelSelectionOverrides": {"Explore": dict(OTHER)},
             "builtInModelInheritParent": ["Explore"], "pluginAgentModelSelectionOverrides": {"p": dict(OTHER)},
             "futureKey": 1}
    out = zl.merge_subagent_state(state, "fc-90fd8f044d")
    assert out["builtInModelSelectionOverrides"] == {"Explore": OTHER}
    # 盘上没有手设的 general-purpose 覆盖：回跟随；Explore 的跟随标记原样带着
    assert sorted(out["builtInModelInheritParent"]) == ["Explore", "general-purpose"]
    assert out["disabledAgentIds"] == ["user:user:x"]
    assert out["pluginAgentModelSelectionOverrides"] == {"p": OTHER}
    assert out["futureKey"] == 1
    assert out["builtInModelDefaultsRevision"] >= zl.SUBAGENT_STATE_REVISION


def test_merge_restores_a_manual_override_of_another_builtin_from_the_mark(sandbox):
    """管理页给 Explore 手设过的模型登记在 fcManualBuiltIn 里，登记优先于盘上的覆盖：盘上没有它
    （被手改、被别的来路清掉）按登记恢复；盘上留着这一家的别的值也换回登记的。"""
    sel = {"providerId": "fc-90fd8f044d", "modelId": "glm-5.4", "options": {"reasoningLevel": "high"}}
    man = {"fcManualBuiltIn": {"Explore": dict(sel)}}
    out = zl.merge_subagent_state(dict(man), "fc-90fd8f044d")
    assert out["builtInModelSelectionOverrides"] == {"Explore": sel}, "盘上没有：按登记恢复"
    stale = dict(man, builtInModelSelectionOverrides={"Explore": dict(OTHER)})
    assert zl.merge_subagent_state(stale, "fc-90fd8f044d")["builtInModelSelectionOverrides"]["Explore"] == sel, \
        "盘上留着这一家的旧值：换成登记的"
    assert zl.merge_subagent_state(stale, "fc-bbbb000000")["builtInModelSelectionOverrides"] == {}, \
        "登记指向别家 provider：不恢复、盘上那一家的也摘掉"


def test_merge_without_any_override_follows_the_main_model(sandbox):
    """盘上什么都没有：跟随标记写上。"""
    out = zl.merge_subagent_state({}, "fc-90fd8f044d")
    assert out["builtInModelSelectionOverrides"] == {}
    assert "general-purpose" in out["builtInModelInheritParent"]


def test_builtin_override_model_reads_only_the_manual_mark(sandbox, monkeypatch):
    """起跑时的预显示模型（/agent_models 的 generic）：只看管理页的手设登记，且 provider 要对得上这条
    会话的方案——指向别家的登记实际不生效，不显示。窗口后缀剥掉。状态文件读不出不抛，给空串。"""
    monkeypatch.setattr(zl, "provider_id", lambda prof: prof["pid"])
    p = {"pid": "fc-90fd8f044d"}
    _write_state({})
    assert zl.builtin_override_model(p) == "", "没手设：空"
    _write_state({"builtInModelSelectionOverrides": {"general-purpose": dict(SEL)}})
    assert zl.builtin_override_model(p) == "", "盘上有覆盖但没有手设登记（旧来路写的值）：不算"
    _write_state({"fcManualBuiltIn": {"general-purpose": dict(SEL)}})
    assert zl.builtin_override_model(p) == "glm-5.3"
    assert zl.builtin_override_model({"pid": "fc-other"}) == "", "指向别家 provider：不显示"
    assert zl.builtin_override_model(p, "Explore") == "", "别的内置没手设：空"
    _write_state({"fcManualBuiltIn": {"general-purpose": {"providerId": "fc-90fd8f044d",
                                                          "modelId": "glm-5.3[1M]"}}})
    assert zl.builtin_override_model(p) == "glm-5.3", "剥窗口后缀"
    os.remove(_state_path())
    assert zl.builtin_override_model(p) == ""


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
    # 保留名不分大小写（基座按精确名保留，但 explore / GENERAL-PURPOSE 这种同形名容易混淆）
    assert _post(client, {"action": "create", "scope": "user", "name": "explore", "desc": "x"})[1] == 400
    assert _post(client, {"action": "create", "scope": "user", "name": "GENERAL-PURPOSE", "desc": "x"})[1] == 400
    # Windows 保留设备名当文件名写不出来：在入口报 400 文案，而不是写盘时才 500
    assert _post(client, {"action": "create", "scope": "user", "name": "con", "desc": "x"})[1] == 400
    assert _post(client, {"action": "create", "scope": "user", "name": "NUL", "desc": "x"})[1] == 400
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


def test_delete_rejects_path_traversal_and_outside_files(sandbox, client):
    """删除的路径穿越：name 或 file 带 ../ 或目录分隔一律 400，目录外的 .md 文件不许被删（P0）。"""
    agents = zl.agents_dir()
    os.makedirs(agents, exist_ok=True)
    victim = os.path.join(os.path.dirname(agents), "victim.md")
    with open(victim, "w", encoding="utf-8") as f:
        f.write("---\nname: victim\ndescription: 不许删\n---\n")
    # 空名、穿越名、绝对路径、带目录的 file 全拒
    for body in (
        {"action": "delete", "scope": "user", "name": "../victim"},
        {"action": "delete", "scope": "user", "name": "..\\victim"},
        {"action": "delete", "scope": "user", "name": ""},
        {"action": "delete", "scope": "user", "file": "../victim.md"},
        {"action": "delete", "scope": "user", "file": "sub/victim.md"},
        {"action": "delete", "scope": "user", "name": "x", "file": "..\\victim.md"},
    ):
        r, code = _post(client, body)
        assert code in (400, 404) and r["ok"] is False, body
    assert os.path.exists(victim), "故障注入：目录外的 victim.md 必须还在"


def test_delete_by_file_is_case_insensitive_on_the_extension(sandbox, client):
    """按 file 删：.MD 大写后缀也认（Windows 文件系统里是合法定义文件）。"""
    agents = zl.agents_dir()
    os.makedirs(agents, exist_ok=True)
    p = os.path.join(agents, "Upper.MD")
    with open(p, "w", encoding="utf-8") as f:
        f.write("---\nname: upper\ndescription: 大写后缀\n---\n")
    r, code = _post(client, {"action": "delete", "scope": "user", "name": "upper", "file": "Upper.MD"})
    assert code == 200 and r["ok"] is True and not os.path.exists(p)


def test_delete_given_file_never_falls_back_to_another_file(sandbox, client):
    """file 给了就只按 file 删：file 不存在时 404，不许回落按 name 删掉另一个 frontmatter 同名的文件。"""
    agents = zl.agents_dir()
    os.makedirs(agents, exist_ok=True)
    foo = os.path.join(agents, "foo.md")
    with open(foo, "w", encoding="utf-8") as f:
        f.write("---\nname: bar\ndescription: 文件名与名不同\n---\n")
    r, code = _post(client, {"action": "delete", "scope": "user", "name": "bar", "file": "gone.md"})
    assert code == 404 and r["ok"] is False, "file 不在：404"
    assert os.path.exists(foo), "不能删掉另一个文件 foo.md"
    # 对照：不给 file 才按 name 兜底找 frontmatter
    r2, code2 = _post(client, {"action": "delete", "scope": "user", "name": "bar"})
    assert code2 == 200 and r2["ok"] is True and not os.path.exists(foo)


def test_delete_reserved_name_with_file_is_allowed_for_legacy_custom_def(sandbox, client):
    """升级前建成的自定义 explore.md（小写保留名）：按 file 删允许；按 name 删仍拒（内置拒删）。"""
    agents = zl.agents_dir()
    os.makedirs(agents, exist_ok=True)
    p = os.path.join(agents, "explore.md")
    with open(p, "w", encoding="utf-8") as f:
        f.write("---\nname: explore\ndescription: 旧自定义\n---\n")
    assert _post(client, {"action": "delete", "scope": "user", "name": "explore"})[1] == 400
    r, code = _post(client, {"action": "delete", "scope": "user", "name": "explore", "file": "explore.md"})
    assert code == 200 and r["ok"] is True and not os.path.exists(p)


def test_delete_by_file_handles_name_differs_and_same_stem_markdown(sandbox, client):
    """按 file 删：frontmatter 的 name 与文件名不同（foo.md 里 name: bar）也能删；
    同名两份 .md / .markdown 并存时各按自己的 file 删、清单两份都列。"""
    agents = zl.agents_dir()
    os.makedirs(agents, exist_ok=True)
    with open(os.path.join(agents, "foo.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: bar\ndescription: 文件名与名不同\n---\n\n正文\n")
    out, _ = _get(client)
    rows = {(r["name"], r["file"]) for r in out["custom"]}
    assert rows == {("bar", "foo.md")}, "清单按 frontmatter 的 name 显示"
    # 按 name 找（老请求）也能删：按 frontmatter 的 name 找、唯一命中
    r, code = _post(client, {"action": "delete", "scope": "user", "name": "bar"})
    assert code == 200 and r["ok"] is True and not os.path.exists(os.path.join(agents, "foo.md"))
    # 同名 .md 与 .markdown 两份：清单都列出来，按 file 各删各的
    for ext in (".md", ".markdown"):
        with open(os.path.join(agents, "dup" + ext), "w", encoding="utf-8") as f:
            f.write("---\nname: dup\ndescription: 同名\n---\n")
    out2, _ = _get(client)
    dups = [r for r in out2["custom"] if r["name"] == "dup"]
    assert sorted(r["file"] for r in dups) == ["dup.markdown", "dup.md"], "两份都列出来，不隐藏第二份"
    r3, code3 = _post(client, {"action": "delete", "scope": "user", "name": "dup", "file": "dup.markdown"})
    assert code3 == 200 and r3["ok"] is True
    assert not os.path.exists(os.path.join(agents, "dup.markdown")) and os.path.exists(os.path.join(agents, "dup.md"))
    r4, _ = _post(client, {"action": "delete", "scope": "user", "name": "dup", "file": "dup.md"})
    assert r4["ok"] is True and not os.path.exists(os.path.join(agents, "dup.md"))


def test_create_checks_both_suffixes_and_frontmatter_names(sandbox, client):
    """重名检查两个后缀都查：已有 dup.markdown 时 create dup 拒；已有 frontmatter name 为 bar 的文件时
    create bar 也拒（不建出同名两份让基座挑不准）。"""
    agents = zl.agents_dir()
    os.makedirs(agents, exist_ok=True)
    with open(os.path.join(agents, "dup.markdown"), "w", encoding="utf-8") as f:
        f.write("---\nname: dup\ndescription: 已有\n---\n")
    assert _post(client, {"action": "create", "scope": "user", "name": "dup", "desc": "再建一份"})[1] == 400
    assert not os.path.exists(os.path.join(agents, "dup.md")), "不该写出 dup.md"
    with open(os.path.join(agents, "foo.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: bar\ndescription: 已有\n---\n")
    assert _post(client, {"action": "create", "scope": "user", "name": "bar", "desc": "再建一份"})[1] == 400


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
    # 项目级拒（基座只对用户级认禁用）；缺名字拒；名字格式非法拒（不许把任意字符串写进禁用清单）
    assert _post(client, {"action": "set_state", "scope": "project", "name": "x", "enabled": False})[1] == 400
    assert _post(client, {"action": "set_state", "scope": "user", "name": "", "enabled": False})[1] == 400
    assert _post(client, {"action": "set_state", "scope": "user", "name": "../weird name", "enabled": False})[1] == 400
    doc, _ = zl.read_subagent_state()
    assert doc["disabledAgentIds"] == [], "非法名不写进禁用清单"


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


# ====================================================================== b5f3830c..HEAD 全审整改的用例

def test_create_and_delete_reject_names_ending_in_space_or_dot(sandbox, client):
    """名字尾的空格 / 点被正则拒（Windows 路径折叠会把 foo .md 落到 foo.md）。"""
    for bad in ("foo ", "foo.", "foo.."):
        r, code = _post(client, {"action": "create", "scope": "user", "name": bad, "desc": "尾空格/点"})
        assert code == 400 and r["ok"] is False, bad
    # 首尾空格不 strip：「 foo」也拒（不被静默写成 foo）
    r, code = _post(client, {"action": "create", "scope": "user", "name": " foo", "desc": "前空格"})
    assert code == 400 and r["ok"] is False
    agents = zl.agents_dir()
    os.makedirs(agents, exist_ok=True)
    foo = os.path.join(agents, "foo.md")
    with open(foo, "w", encoding="utf-8") as f:
        f.write("---\nname: foo\ndescription: 已有\n---\n")
    for f in ("foo .md", "foo.md.", "foo.md "):
        r, code = _post(client, {"action": "delete", "scope": "user", "file": f})
        assert code in (400, 404) and r["ok"] is False, f
    assert os.path.exists(foo), "尾空格/点的 file 不能折叠删掉 foo.md"


def test_delete_by_file_is_case_insensitive_for_the_whole_name(sandbox, client):
    """file 大小写与磁盘上的不同（Windows 上同一份）：照删。"""
    agents = zl.agents_dir()
    os.makedirs(agents, exist_ok=True)
    p = os.path.join(agents, "foo.md")
    with open(p, "w", encoding="utf-8") as f:
        f.write("---\nname: foo\ndescription: 已有\n---\n")
    r, code = _post(client, {"action": "delete", "scope": "user", "file": "FOO.MD"})
    assert code == 200 and r["ok"] is True and not os.path.exists(p)


def test_agent_project_dir_revives_a_session_from_meta_after_restart(sandbox, client, monkeypatch):
    """重启后还没进入对话流的会话（内存 _sessions 没有、档案里有 cwd）：项目级定义照样找得到。"""
    from src.harness import meta as hm
    from src.harness.lifecycle import _get_or_create
    cwd = sandbox.APP_DIR + "_proj"
    os.makedirs(cwd, exist_ok=True)
    monkeypatch.setattr(rt, "_meta_load", lambda: None)
    monkeypatch.setattr(rt, "_meta", {"revived-sid": {"sid": "revived-sid", "cwd": cwd}})

    def _get_or_create_stub(sid):
        if sid == "revived-sid":
            s = types.SimpleNamespace(sid=sid, cwd=cwd)
            sandbox.sessions[sid] = s
            return s
        return None
    monkeypatch.setattr(rt, "_get_or_create", _get_or_create_stub)
    assert rt._agent_project_dir("revived-sid") == os.path.join(cwd, ".zcode", "agents")
    assert "revived-sid" in sandbox.sessions, "复活一次进了会话表"
    # 未知会话仍返回空
    assert rt._agent_project_dir("nope") == ""


def test_set_state_rejects_reserved_builtin_names(sandbox, client):
    """内置子代理不进禁用清单（不分大小写）。"""
    _write_state({})
    for name in ("general-purpose", "Explore", "explore"):
        r, code = _post(client, {"action": "set_state", "scope": "user", "name": name, "enabled": False})
        assert code == 400 and r["ok"] is False, name
    doc, _ = zl.read_subagent_state()
    assert doc.get("disabledAgentIds", []) == []


# ====================================================================== 编辑自定义定义（update）

def test_update_rewrites_the_fields_and_keeps_unknown_frontmatter_keys(sandbox, client):
    """编辑：按 file 找到原文件、表单字段整份重写、原名不变；原 frontmatter 里表单不管的键
    （如 memory）原样保留；写前留 .bak 备份；清单回读是改后的值。"""
    p = _write_def()
    r, code = _post(client, {"action": "update", "scope": "user", "file": "code-reviewer.md",
                             "name": "code-reviewer", "desc": "改后的描述", "color": "green",
                             "model": "fc-90fd8f044d/glm-5.3-flash", "thought": "low",
                             "tools": "Read", "prompt": "新的正文", "inject": False})
    assert code == 200 and r["ok"] is True, r
    assert r["name"] == "code-reviewer"
    out, _ = _get(client)
    row = out["custom"][0]
    assert [row["desc"], row["color"], row["model"], row["thought"], row["tools"]] == \
        ["改后的描述", "green", "fc-90fd8f044d/glm-5.3-flash", "low", ["Read"]]
    assert row["inject"] is False and row["prompt"] == "新的正文"
    assert row["memory"] == "user", "原文件里手写的 memory 行保留（表单不管它）"
    with open(p, encoding="utf-8-sig") as f:
        assert "memory: user" in f.read().split("---")[1], "memory 行还在 frontmatter 里"
    backups = [n for n in os.listdir(zl.agents_dir()) if ".bak-" in n]
    assert backups, "写前留了备份"


def test_update_rejects_bad_input_and_never_touches_a_builtin_or_outside_file(sandbox, client):
    """编辑的边界：保留名 / 目录外文件 / 坏文件名拒，原文件一字不动；描述必填、模型档位校验同新增。"""
    p = _write_def()
    before = open(p, encoding="utf-8-sig").read()
    for body in (
        {"action": "update", "scope": "user", "name": "general-purpose", "desc": "x"},
        {"action": "update", "scope": "user", "file": "../evil.md", "desc": "x"},
        {"action": "update", "scope": "user", "file": "not-here.md", "desc": "x"},
        {"action": "update", "scope": "user", "file": "code-reviewer.md", "desc": ""},
        {"action": "update", "scope": "user", "file": "code-reviewer.md", "desc": "x", "model": "glm-5.3"},
        {"action": "update", "scope": "user", "file": "code-reviewer.md", "desc": "x", "thought": "max"},
        {"action": "update", "scope": "user", "file": "code-reviewer.md", "desc": "x", "color": "pinkish"},
    ):
        r, code = _post(client, body)
        assert code in (400, 404) and r["ok"] is False, body
    assert open(p, encoding="utf-8-sig").read() == before, "拒掉的编辑不许动原文件"
