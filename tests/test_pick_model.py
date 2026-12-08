# -*- coding: utf-8 -*-
"""会话建/切模型时「方案 · 模型」的配对（src/harness/routes.py 的 _pick_model）。

用户实锤 2026-12-08：新建会话后芯片留着上次的模型名、方案字段为空，发消息时
model=Lanz-Medium-V、conn=''；两家方案都有这个模型，原来「好几家都有就拒」，
用户明明没得选（本来就该用默认方案）却被挡下。

规则：同名模型好几家都有时，默认方案里有它就取默认方案；默认方案没有，才要求
指明是哪一家。不联网、不写盘，方案表用替身。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.harness import launch_cfg as lc  # noqa: E402
from src.harness import routes as rt  # noqa: E402


def _table(monkeypatch, profiles, active):
    monkeypatch.setattr(lc, "_profiles",
                        lambda cached=False: {"profiles": profiles, "active": active})


def test_same_named_model_in_several_schemes_takes_the_default_one(monkeypatch):
    _table(monkeypatch, [
        {"name": "甲", "models": [{"id": "Same-Model", "ctx": 100000}]},
        {"name": "乙", "models": [{"id": "Same-Model", "ctx": 200000}]},
    ], "乙")
    prof, ent, err = rt._pick_model(None, "Same-Model")
    assert err == ""
    assert prof["name"] == "乙"
    assert ent["ctx"] == 200000


def test_default_scheme_without_the_model_still_asks_which_one(monkeypatch):
    _table(monkeypatch, [
        {"name": "甲", "models": [{"id": "Same-Model", "ctx": 100000}]},
        {"name": "乙", "models": [{"id": "Same-Model", "ctx": 200000}]},
        {"name": "丙", "models": [{"id": "Only-C", "ctx": 100000}]},
    ], "丙")
    prof, ent, err = rt._pick_model(None, "Same-Model")
    assert prof is None and ent is None
    assert "选具体是哪一家" in err


def test_scheme_given_wins_over_the_default(monkeypatch):
    _table(monkeypatch, [
        {"name": "甲", "models": [{"id": "Same-Model", "ctx": 100000}]},
        {"name": "乙", "models": [{"id": "Same-Model", "ctx": 200000}]},
    ], "乙")
    prof, ent, err = rt._pick_model("甲", "Same-Model")
    assert err == ""
    assert prof["name"] == "甲" and ent["ctx"] == 100000
