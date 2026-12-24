# -*- coding: utf-8 -*-
"""旧团队机制的接口层已退役：/api/harness/team/* 一条都不许再有（用户令「team 原先的 mcp 必须全删」
「全部干掉」）。

这里只守「不回潮」，不起进程、不连后端、不写盘：把 harness 蓝图挂在干净的 Flask 应用上逐条打。
钉住：

  · 原先登记在这个前缀之下的七条路由（call / poll / overview / roster 读写 / direct / mode）都是 404；
  · 蓝图的规则表里没有任何一条落在团队前缀之下；
  · 后端里不再有那个模块（源文件删了），harness 插件也只挂自己那一张蓝图；
  · 对照：同一个客户端打一条确实还在的路由不是 404——证明上面的 404 是「路由没了」，
    不是客户端没挂好；判定函数拿一条明知该报的假路由喂进去也确实会报。
"""
import importlib.machinery
import os

import pytest
from flask import Flask, Blueprint

from src.harness import plugin as HP
from src.harness import routes as RT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "/api/harness/team"
# 退役前登记在这个前缀之下的全部路由
RETIRED = (
    ("POST", "/call"), ("POST", "/poll"), ("GET", "/overview"),
    ("GET", "/roster"), ("POST", "/roster"), ("POST", "/direct"), ("POST", "/mode"),
)
LIVE = "/api/harness/mcp_list"       # 还在的一条只读路由：纯计算，不写盘、不起进程


@pytest.fixture
def client():
    app = Flask("test_team_routes")
    app.register_blueprint(RT.harness_bp)
    return app.test_client()


def rules_of(bp):
    """一张蓝图的规则表：蓝图自己不持有规则（注册到应用上才有），挂到一个干净的 Flask
    应用上再取。"""
    app = Flask("rules_of_" + bp.name)
    app.register_blueprint(bp)
    return list(app.url_map.iter_rules())


def stray_team_rules(rules):
    """规则表里落在团队前缀之下的那些：[(规则, 方法集)]，空表 = 一条都没有。
    HEAD / OPTIONS 是 Flask 自动加的，不算。"""
    return sorted((r.rule, tuple(sorted(r.methods - {"HEAD", "OPTIONS"})))
                  for r in rules if r.rule == BASE or r.rule.startswith(BASE + "/"))


def test_no_team_route_remains_under_the_harness_blueprint():
    rules = rules_of(RT.harness_bp)
    assert stray_team_rules(rules) == []
    # 对照：这张蓝图上确实有别的规则，空结果不是因为它根本没有规则、或规则表没取到
    assert any(r.rule == LIVE for r in rules), [r.rule for r in rules][:20]


@pytest.mark.parametrize("method,path", RETIRED)
def test_every_retired_endpoint_answers_404(client, method, path):
    resp = client.open(BASE + path, method=method, json={"sid": "lead-session-0001"})
    assert resp.status_code == 404, (method, path, resp.status_code, resp.get_data(as_text=True)[:200])


def test_the_same_client_still_reaches_a_live_route(client):
    """对照：404 是「路由没了」，不是这个客户端没挂好蓝图。"""
    resp = client.get(LIVE)
    assert resp.status_code == 200
    assert resp.get_json()["ok"] is True


def test_the_detector_goes_red_on_a_stray_team_route():
    """判定函数自证：拿一条明知该报的假路由喂进去，要报出来并点名；规则在别的前缀之下的不报。"""
    stray = Blueprint("stray", __name__)

    @stray.route(BASE + "/poll", methods=["POST"])
    def _poll():
        return "x"

    @stray.route(BASE, methods=["GET"])
    def _overview():
        return "x"

    @stray.route("/api/harness/other", methods=["GET"])
    def _other():
        return "x"

    got = stray_team_rules(rules_of(stray))
    assert got == [(BASE, ("GET",)), (BASE + "/poll", ("POST",))], got


def test_the_backend_module_is_gone():
    """按导入机制找：harness 包下既没有那个路由模块，也没有团队子包。对照——同一个查法
    找得到还留着的 routes 子模块。"""
    where = [os.path.join(ROOT, "src", "harness")]
    find = importlib.machinery.PathFinder.find_spec
    assert find("team_routes", where) is None
    assert find("team", where) is None
    assert find("routes", where) is not None, "对照：查法本身找得到还在的模块"
    assert not os.path.exists(os.path.join(where[0], "team_routes.py"))
    assert not os.path.isdir(os.path.join(where[0], "team"))


def test_the_harness_plugin_mounts_only_its_own_blueprint():
    harness = next(p for p in HP.PLUGINS if p.name == "harness")
    assert tuple(harness.blueprints) == ("src.harness.routes:harness_bp",)
