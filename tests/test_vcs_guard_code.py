# -*- coding: utf-8 -*-
"""vcs 路由门卫的错误分类：非工作副本（not_wc）带 code 字段，其余门卫错误不带
——前端据此把「本来就不是版本库」渲染成中性提示，把真正失败渲染成错误块 + 重试。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask  # noqa: E402

from src.vcs import api as vcs  # noqa: E402


def _client():
    app = Flask(__name__)
    app.register_blueprint(vcs.vcs_bp)
    return app.test_client()


def test_not_wc_error_carries_code(monkeypatch):
    monkeypatch.setattr(vcs, "_wc_root", lambda p: (None, None, vcs._ERR_NOT_WC))
    r = _client().post("/api/vcs/status", json={"root": "D:/some_dir"})
    j = r.get_json()
    assert r.status_code == 400 and j["ok"] is False
    assert j["code"] == "not_wc" and j["err"] == vcs._ERR_NOT_WC


def test_other_guard_errors_have_no_code(monkeypatch):
    monkeypatch.setattr(vcs, "_wc_root", lambda p: (None, None, "仓库根（D:/repo）在文件树登记根之外"))
    r = _client().post("/api/vcs/status", json={"root": "D:/some_dir"})
    j = r.get_json()
    assert r.status_code == 400 and j["ok"] is False
    assert "code" not in j
