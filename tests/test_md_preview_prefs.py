# -*- coding: utf-8 -*-
"""md 预览的布局偏好走 /api/theme 兼职通道（键 md_preview_mode）。

用户需求「md 的预览方式……工具关闭，重新打开，也要记忆用户的选择方式」。它原先记在
localStorage：页面地址带着后端的端口、端口每次启动都变，本地存储按地址隔离，上一次存的
读不到。这里钉住后端这一份——GET 默认与脏配置都给 both、POST 只认三个值并落盘、存布局
不动别的键；前端下拉与前端校验认的三个值必须和后端白名单一致。
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MODES = ("both", "src", "pv")
# 形状不对的值：不在三个之内的字符串、空白、非字符串、容器
BAD = ["wide", "BOTH", "", "  ", None, 123, 0, True, False, ["pv"], {"mode": "pv"}]


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    """用例会写 config：必须走隔离闸门自证（conftest 的规则）。"""
    yield


@pytest.fixture
def restore_config():
    """用例会往沙箱 config 里写东西，结束时原样写回，不连坐别的用例。"""
    from src import server as S
    before = S._load_config()
    yield S
    S._save_config(before)


def _theme(S, method, payload=None):
    kw = {"json": payload} if payload is not None else {}
    with S.app.test_request_context("/api/theme", method=method, **kw):
        return S.api_theme()


@pytest.mark.parametrize("dirty", [None] + BAD, ids=lambda v: repr(v))
def test_get_gives_both_when_config_has_no_usable_mode(restore_config, dirty):
    """没用过这个功能（键不在）、或 config 被手工改坏：接口给默认值，不连坐整页设置。"""
    S = restore_config
    cfg = {k: v for k, v in S._load_config().items() if k != "md_preview_mode"}
    if dirty is not None:
        cfg["md_preview_mode"] = dirty
    S._save_config(cfg)
    resp = _theme(S, "GET")
    assert resp.status_code == 200
    j = resp.get_json()
    assert j["ok"] is True and j["md_preview_mode"] == "both"
    assert "md_preview_theme" in j and "close_to_tray" in j      # 别的键照常给


@pytest.mark.parametrize("mode", MODES)
def test_post_saves_the_mode_and_get_reads_it_back(restore_config, mode):
    S = restore_config
    assert _theme(S, "POST", {"md_preview_mode": mode}).status_code == 200
    assert S._load_config()["md_preview_mode"] == mode           # 真落盘：关了工具再开读的就是它
    assert _theme(S, "GET").get_json()["md_preview_mode"] == mode


@pytest.mark.parametrize("bad", BAD, ids=lambda v: repr(v))
def test_post_ignores_values_outside_the_three(restore_config, bad):
    S = restore_config
    S._save_config({**S._load_config(), "md_preview_mode": "pv"})
    assert _theme(S, "POST", {"md_preview_mode": bad}).status_code == 200
    assert S._load_config()["md_preview_mode"] == "pv"           # 原值不动


def test_post_takes_the_value_with_spaces_around_it_trimmed(restore_config):
    S = restore_config
    assert _theme(S, "POST", {"md_preview_mode": "  src\n"}).status_code == 200
    assert S._load_config()["md_preview_mode"] == "src"


def test_saving_the_mode_leaves_the_other_keys_alone(restore_config):
    """整量替换的写法最怕把别的键抹掉：存布局之后配色、别的偏好都得还在。"""
    S = restore_config
    S._save_config({**S._load_config(), "md_preview_theme": "github", "md_preview_mode": "both"})
    assert _theme(S, "POST", {"md_preview_mode": "pv"}).status_code == 200
    cfg = S._load_config()
    assert cfg["md_preview_theme"] == "github" and cfg["md_preview_mode"] == "pv"
    j = _theme(S, "GET").get_json()
    assert j["md_preview_theme"] == "github"


def test_frontend_offers_exactly_the_modes_the_backend_accepts():
    """前后端两份白名单：下拉的三个选项、前端校验用的那张表，都得是后端认的三个值。
    少一个，那个选项选了也不会被存下来；多一个，存下去的值下次读回来就回落 both。"""
    with open(os.path.join(ROOT, "web", "js", "editor", "editor.js"), encoding="utf-8-sig") as f:
        src = f.read()
    offered = tuple(re.findall(r'<option value="(\w+)">☐ (?:同步显示|只显示原文|只显示预览)</option>', src))
    assert offered == MODES, offered
    m = re.search(r"const _MD_MODES = \[([^\]]*)\];", src)
    assert m, "editor.js 里找不到 _MD_MODES"
    assert tuple(re.findall(r"'(\w+)'", m.group(1))) == MODES, m.group(1)
