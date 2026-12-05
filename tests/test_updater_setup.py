# -*- coding: utf-8 -*-
"""客户端升级器（安装包形态，src/updater.py）与升级路由。

2026-12-01 用户令：升级 zip 退役，发布与在线升级全部走安装包。流程参照 ZCode 的
两段式：检查 → 只提示 → 「下载更新」（进度、可取消）→「重启以更新」（最终校验后起壳的
第二实例，由它收尾后拉起安装器）。

不联网：urlopen 换成受控的假响应。所有落盘都在 tmp_path（测试身份下在工程内的
.temp）：假的安装目录 <tmp>/Programs/前端控制台/ 与它同级的暂存目录
<tmp>/Programs/前端控制台.update/。不碰 config：_cfg_url 换成桩。
"""
import hashlib
import io
import json
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
import src.app_state as _app_state  # noqa: F401  触发测试自隔离（必须是第一处 src 导入）
from src.sys import updater as up  # noqa: E402

APP = "前端控制台"


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    yield


class _Resp(io.BytesIO):
    """urlopen 的返回值：read() 可分块、带 Content-Length。slow=True 时每次 read 之前
    回调一次 on_read（用来在下载途中取消）。"""

    def __init__(self, body, on_read=None):
        super().__init__(body)
        self.headers = {"Content-Length": str(len(body))}
        self._on_read = on_read

    def read(self, n=-1):        # noqa: N802  urllib 的响应对象就是这个名字
        if self._on_read:
            self._on_read()
        return super().read(n)


def _manifest(version="2.4.5", body=b"PK" + b"s" * 3000, **kw):
    return dict({"version": version, "file": "%s-Setup-%s.exe" % (APP, version),
                 "format": "setup", "sha256": hashlib.sha256(body).hexdigest(),
                 "size": len(body), "date": "2026-12-01", "notes": "说明"}, **kw)


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """假装自己是正式安装包：frozen、壳 exe 在 <tmp>/Programs/前端控制台/、配置了升级地址。"""
    inst = tmp_path / "Programs" / APP
    inst.mkdir(parents=True)
    shell = inst / (APP + ".exe")
    shell.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(inst / "resources" / "backend" / (APP + ".exe")))
    monkeypatch.setenv("FC_SHELL_EXE", str(shell))
    monkeypatch.setattr(up, "APP_VERSION", "2.4.4")
    monkeypatch.setattr(up, "_cfg_url", lambda new_url=None: "http://pub:8765/")
    monkeypatch.setattr(up, "_STATE", dict(up._STATE, kind="idle"))
    return type("E", (), {"inst": inst, "staging": inst.parent / (APP + ".update"),
                          "shell": shell})()


def _serve(monkeypatch, manifest, body=None, on_read=None):
    """假发布机：manifest.json 与安装包都由它回。记录请求过的 URL。"""
    seen = []

    def urlopen(req, timeout=None):
        url = req.full_url
        seen.append(url)
        if url.endswith("manifest.json"):
            return _Resp(json.dumps(manifest, ensure_ascii=False).encode("utf-8"))
        import urllib.parse
        assert url == "http://pub:8765/" + urllib.parse.quote(manifest["file"]), url
        return _Resp(body if body is not None
                     else bytes.fromhex("504b") + b"s" * 3000, on_read=on_read)
    monkeypatch.setattr(up.urllib.request, "urlopen", urlopen)
    return seen


def _wait_settled(timeout=10):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if up.download_state()["kind"] != "download-progress":
            return up.download_state()
        time.sleep(0.02)
    raise AssertionError("下载没有结束：%r" % up.download_state())


# ---- 形态与清单 ----

def test_install_mode_three_forms(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert up.install_mode() == "dev"                           # 源码运行
    dbg = tmp_path / "backend"
    (dbg / "_internal" / "src").mkdir(parents=True)
    (dbg / "_internal" / "src" / "main.py").write_text("# 明文源码随包", encoding="utf-8")
    exe = dbg / (APP + ".exe")
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    assert up.install_mode() == "debug"                         # 调试版：_internal\src\main.py 在场
    (dbg / "_internal" / "src" / "main.py").unlink()
    assert up.install_mode() == "setup"                         # 正式包：那里只有 pyd


def test_fetch_manifest_accepts_setup_and_rejects_everything_else(monkeypatch):
    good = _manifest()
    monkeypatch.setattr(up.urllib.request, "urlopen",
                        lambda req, timeout=None: _Resp(json.dumps(good).encode()))
    assert up._fetch_manifest("http://x/") == good
    for bad, why in (
            (dict(good, format="zip", file=APP + "-v2.4.5.zip"), "旧发布端的 zip 清单"),
            (dict(good, format="zip"), "format 不对"),
            (dict(good, file="../evil.exe"), "路径分量"),
            (dict(good, file="C:\\evil.exe"), "绝对路径"),
            (dict(good, file=APP + "-Setup-2.4.5.zip"), "不是安装包"),
            (dict(good, sha256=""), "没有校验值"),
            (dict(good, version=""), "没有版本号")):
        monkeypatch.setattr(up.urllib.request, "urlopen",
                            lambda req, timeout=None, b=bad: _Resp(json.dumps(b).encode()))
        with pytest.raises(ValueError):
            up._fetch_manifest("http://x/")
    # 清单本身不是 JSON
    monkeypatch.setattr(up.urllib.request, "urlopen",
                        lambda req, timeout=None: _Resp(b"not json"))
    with pytest.raises(ValueError):
        up._fetch_manifest("http://x/")


def test_staging_dir_is_next_to_the_install_dir(installed):
    # 安装目录同级（安装器删不到的地方），不装进安装目录
    assert os.path.normcase(up._staging_dir()) == os.path.normcase(str(installed.staging))
    assert not os.path.normcase(up._staging_dir()).startswith(os.path.normcase(str(installed.inst) + os.sep))


def test_check_update_reports_available_then_downloaded_after_restart(installed, monkeypatch):
    m = _manifest()
    body = b"PK" + b"d" * 4000
    m = _manifest(body=body)
    _serve(monkeypatch, m, body=body)
    j = up.check_update()
    assert j["has_update"] and j["downloaded"] is False and j["mode"] == "setup"
    assert j["latest"] == "2.4.5" and j["file"] == m["file"] and j["notes"] == "说明"
    assert up.download_state()["kind"] == "update-available"
    ok, err = up.start_download()
    assert ok and err is None
    st = _wait_settled()
    assert st["kind"] == "update-downloaded", st
    assert st["got"] == st["total"] == len(body)
    pkg = installed.staging / m["file"]
    assert pkg.read_bytes() == body
    info = json.loads((installed.staging / "update-info.json").read_text(encoding="utf-8"))
    assert info == {"fileName": m["file"], "sha256": m["sha256"], "version": "2.4.5",
                    "edition": "internal"}                # 内部版的发布端写的清单
    assert sorted(p.name for p in installed.staging.iterdir()) == ["update-info.json", m["file"]]
    # 重启之后（状态清零）再检查：暂存包与清单一致 → 直接报「已下载」
    monkeypatch.setattr(up, "_STATE", dict(up._STATE, kind="idle"))
    j = up.check_update()
    assert j["has_update"] and j["downloaded"] is True
    assert up.download_state()["kind"] == "update-downloaded"
    # 再点「下载更新」：已经下好了，不重复下
    assert up.start_download() == (False, "安装包已下载好了，直接重启安装即可")


def test_check_update_cleans_stale_packages_but_keeps_the_matching_one(installed, monkeypatch):
    m = _manifest()
    stale = installed.staging
    stale.mkdir()
    (stale / (APP + "-Setup-2.4.1.exe")).write_bytes(b"old")     # 上次没装成的旧版本
    (stale / "update-info.json").write_text('{"fileName": "x", "sha256": "y"}', encoding="utf-8")
    (stale / (m["file"] + ".part")).write_bytes(b"half")           # 下了一半的
    (stale / "别的.txt").write_text("不在清理范围", encoding="utf-8")
    _serve(monkeypatch, m)
    j = up.check_update()
    assert j["has_update"] and j["downloaded"] is False           # 记录对不上：不算已下载
    assert sorted(p.name for p in stale.iterdir()) == ["别的.txt"]
    # 已是最新版时：待装包也清
    monkeypatch.setattr(up, "APP_VERSION", "2.4.5")
    up.check_update()
    assert sorted(p.name for p in stale.iterdir()) == ["别的.txt"]


def test_download_verifies_sha256_and_drops_a_bad_package(installed, monkeypatch):
    m = _manifest()
    # 大小与清单一致（3002 字节）、内容不同：这才轮得到 sha256（大小先判）
    _serve(monkeypatch, m, body=b"PK" + b"c" * 3000)
    up.check_update()
    assert up.start_download()[0] is True
    st = _wait_settled()
    assert st["kind"] == "update-available" and "sha256" in st["err"], st
    assert list(installed.staging.iterdir()) == []                 # 坏包与半截文件都不留
    assert not (installed.staging / "update-info.json").exists()
    # 大小不对的包也过不了：半截文件照样清掉
    _serve(monkeypatch, m, body=b"PK" + b"short")
    up.check_update()
    up.start_download()
    st = _wait_settled()
    assert st["kind"] == "update-available" and "下载不完整" in st["err"], st
    assert list(installed.staging.iterdir()) == []


def test_download_can_be_cancelled(installed, monkeypatch):
    m = _manifest(body=b"PK" + b"x" * 200000)
    hits = []

    def tick():
        hits.append(1)
        if len(hits) == 3:
            up.cancel_download()
    _serve(monkeypatch, m, body=b"PK" + b"x" * 200000, on_read=tick)
    up.check_update()
    up.start_download()
    st = _wait_settled()
    assert st["kind"] == "update-available" and st["err"] == "", st
    assert not (installed.staging / m["file"]).exists()
    assert not (installed.staging / (m["file"] + ".part")).exists()


def test_download_refuses_without_an_available_update(installed, monkeypatch):
    assert up.start_download() == (False, "没有可下载的更新（先检查更新）")
    _serve(monkeypatch, _manifest())
    up.check_update()
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert "只有正式安装包支持在线升级" in up.start_download()[1]


def test_check_update_is_silent_for_other_forms(installed, monkeypatch):
    _serve(monkeypatch, _manifest())
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    j = up.check_update()
    assert j == {"ok": True, "current": "2.4.4", "configured": True, "mode": "dev"}
    seen = _serve(monkeypatch, _manifest())                      # 没有网络请求
    up.check_update()
    assert seen == []


def test_check_update_reports_unreachable_server(installed, monkeypatch):
    def boom(req, timeout=None):
        raise OSError("refused")
    monkeypatch.setattr(up.urllib.request, "urlopen", boom)
    j = up.check_update()
    assert j["ok"] and j["unreachable"] and "refused" in j["err"]


def test_run_update_hands_the_package_to_the_shell(installed, monkeypatch):
    m = _manifest()
    _serve(monkeypatch, m)
    up.check_update()
    up.start_download()
    assert _wait_settled()["kind"] == "update-downloaded"
    calls = []
    monkeypatch.setattr(up.subprocess, "Popen",
                        lambda argv, **kw: calls.append((list(argv), kw)))
    assert up.run_update() == (True, None)
    argv, kw = calls[0]
    assert argv == [str(installed.shell), "--fc-install-update",
                    str(installed.staging / m["file"])]
    assert kw["stdin"] == kw["stdout"] == kw["stderr"] == up.subprocess.DEVNULL
    assert kw["close_fds"] is True
    flags = kw["creationflags"]
    assert flags & up.subprocess.DETACHED_PROCESS and flags & up.subprocess.CREATE_NEW_PROCESS_GROUP


def test_run_update_refuses_when_the_package_is_missing_or_tampered(installed, monkeypatch):
    m = _manifest()
    _serve(monkeypatch, m)
    up.check_update()
    monkeypatch.setattr(up.subprocess, "Popen", lambda *a, **k: pytest.fail("不该起壳"))
    assert "还没下载" in up.run_update()[1]
    up.start_download()
    _wait_settled()
    pkg = installed.staging / m["file"]
    pkg.write_bytes(pkg.read_bytes() + b"tampered")              # 下好之后被改过
    ok, err = up.run_update()
    assert ok is False and "sha256" in err
    assert not pkg.exists() and not (installed.staging / "update-info.json").exists()   # 丢弃
    assert up.download_state()["kind"] == "update-available"


def test_run_update_missing_package_resets_a_stuck_downloaded_state(installed, monkeypatch):
    """审计 P2：包没了（被安全软件隔离/手动删除）但状态卡在 update-downloaded 时，
    点「下载更新」被拒、点「重启以更新」报「还没下载」——两个按钮互相顶死。
    修复：缺包分支把状态回退成 update-available，用户能重新下载。"""
    m = _manifest()
    _serve(monkeypatch, m)
    monkeypatch.setattr(up.subprocess, "Popen", lambda *a, **k: pytest.fail("不该起壳"))
    up._set(kind="update-downloaded", version="2.4.5", sha256=m["sha256"],
            file=m["file"], size=m["size"], got=0, total=0, err="")
    ok, err = up.run_update()
    assert ok is False and "还没下载" in err
    assert up.download_state()["kind"] == "update-available", "状态没回退——按钮互相顶死"


def test_run_update_falls_back_to_local_info_when_server_unreachable(installed, monkeypatch):
    """审计 P2：发布机不在线（常态）时，已下载的包也必须能装。
    清单拿不到 → 退回 update-info.json 的本地记录，校验口径不放松（sha256 必对）。"""
    m = _manifest()
    _serve(monkeypatch, m)
    up.check_update()
    up.start_download()
    assert _wait_settled()["kind"] == "update-downloaded"

    def boom(req, timeout=None):
        raise OSError("refused")
    monkeypatch.setattr(up.urllib.request, "urlopen", boom)
    calls = []
    monkeypatch.setattr(up.subprocess, "Popen",
                        lambda argv, **kw: calls.append(list(argv)))
    assert up.run_update() == (True, None), "清单不可达时没退回本地记录"
    assert calls and calls[0][1] == "--fc-install-update"


def test_run_update_local_fallback_still_rejects_a_tampered_package(installed, monkeypatch):
    """本地兜底不放松校验：文件与 update-info 记录的 sha256 对不上就拒绝。"""
    m = _manifest()
    _serve(monkeypatch, m)
    up.check_update()
    up.start_download()
    assert _wait_settled()["kind"] == "update-downloaded"
    pkg = installed.staging / m["file"]
    pkg.write_bytes(pkg.read_bytes() + b"tampered")

    def boom(req, timeout=None):
        raise OSError("refused")
    monkeypatch.setattr(up.urllib.request, "urlopen", boom)
    monkeypatch.setattr(up.subprocess, "Popen", lambda *a, **k: pytest.fail("不该起壳"))
    ok, err = up.run_update()
    assert ok is False and "升级信息" in err


def test_fetch_manifest_tolerates_bad_size_and_notes(installed, monkeypatch):
    """审计 P2：畸形清单（size 非数字、notes 是对象）不能让 check_update 抛 500。"""
    m = _manifest(size="abc", notes={"x": 1})
    _serve(monkeypatch, m)
    j = up.check_update()
    assert j["ok"] and j["has_update"] and j["size"] == 0 and j["notes"] == ""


def test_run_update_refuses_for_debug_and_dev(installed, monkeypatch):
    monkeypatch.setattr(up.subprocess, "Popen", lambda *a, **k: pytest.fail("不该起壳"))
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert "开发模式" in up.run_update()[1]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    d = installed.inst / "resources" / "backend"
    (d / "_internal" / "src").mkdir(parents=True)
    (d / "_internal" / "src" / "main.py").write_text("", encoding="utf-8")
    assert "调试版" in up.run_update()[1]


def test_run_update_refuses_without_the_shell_exe(installed, monkeypatch):
    m = _manifest()
    _serve(monkeypatch, m)
    up.check_update()
    up.start_download()
    _wait_settled()
    monkeypatch.delenv("FC_SHELL_EXE")
    monkeypatch.setattr(up.subprocess, "Popen", lambda *a, **k: pytest.fail("不该起壳"))
    ok, err = up.run_update()
    assert ok is False and "找不到壳程序" in err and str(installed.staging / m["file"]) in err


# ---- 发行版闸：内部版与对外发布版本安装身份相同，不能互相覆盖安装 ----

def test_self_edition_follows_the_package_not_the_env(monkeypatch):
    """本安装是哪个发行版只看包里还带不带可裁剪的域，不看环境变量（FC_EDITION 是打包时的事）。"""
    from src.core import registry
    assert registry.any_trimmable_present() is True, "真实源码树里可裁剪域的目录在"
    monkeypatch.setenv("FC_EDITION", "public")
    monkeypatch.setattr(registry, "any_trimmable_present", lambda: True)
    assert up._self_edition() == "internal"
    monkeypatch.setattr(registry, "any_trimmable_present", lambda: False)
    assert up._self_edition() == "public"
    monkeypatch.delenv("FC_EDITION", raising=False)
    assert up._self_edition() == "public"


def test_check_update_refuses_a_manifest_of_another_edition(installed, monkeypatch):
    """发布端是另一个发行版：检查这一步就拦下（不进「有新版本」，状态与暂存收回），
    前端拿 edition_mismatch + err 给用户看。对照：同发行版、老清单（没有字段）照常。"""
    installed.staging.mkdir()
    (installed.staging / "old.exe").write_bytes(b"old")
    monkeypatch.setattr(up, "_STATE", dict(up._STATE, kind="update-available", file="old.exe"))
    _serve(monkeypatch, _manifest(edition="public"))
    j = up.check_update()
    assert j["ok"] and j["edition_mismatch"] is True and not j.get("has_update")
    assert "对外发布版本" in j["err"] and "内部版" in j["err"]
    assert up.download_state()["kind"] == "idle" and not (installed.staging / "old.exe").exists()
    for same in (_manifest(edition="internal"), _manifest()):
        _serve(monkeypatch, same)
        j = up.check_update()
        assert j["has_update"] and not j.get("edition_mismatch"), same
        assert up.download_state()["kind"] == "update-available"


def test_public_install_refuses_an_internal_manifest(installed, monkeypatch):
    """反方向：对外版的安装指到了内部版的发布端——清单标着内部版、或老清单没有字段
    （此前只有内部版走过发布流），都拦。"""
    from src.core import registry
    monkeypatch.setattr(registry, "any_trimmable_present", lambda: False)
    monkeypatch.setattr(up.subprocess, "Popen", lambda *a, **k: pytest.fail("不该起壳"))
    for m in (_manifest(edition="internal"), _manifest()):
        _serve(monkeypatch, m)
        assert up.check_update()["edition_mismatch"] is True
        ok, err = up.run_update()
        assert ok is False and "内部版" in err


def test_download_and_install_refuse_when_the_publisher_changed_edition(installed, monkeypatch):
    """检查通过之后升级地址被指到另一个发行版的发布端：下载前重新核对清单拦下；直接点
    安装（清单指向另一个发行版）也拦下；本地兜底路径（发布端不可达、暂存记录写着另一个
    发行版）不装，连包带记录丢弃。"""
    m = _manifest()
    _serve(monkeypatch, m)
    assert up.check_update()["has_update"]
    other = dict(m, edition="public")                 # 同版本、同文件名：只有发行版不同
    _serve(monkeypatch, other)
    monkeypatch.setattr(up.subprocess, "Popen", lambda *a, **k: pytest.fail("不该起壳"))
    ok, err = up.start_download()
    assert ok is False and "对外发布版本" in err
    assert up.download_state()["kind"] == "idle"
    ok, err = up.run_update()
    assert ok is False and "对外发布版本" in err
    installed.staging.mkdir()
    (installed.staging / m["file"]).write_bytes(b"PK" + b"s" * 3000)
    (installed.staging / "update-info.json").write_text(json.dumps(
        {"fileName": m["file"], "sha256": m["sha256"], "version": "2.4.5", "edition": "public"}),
        encoding="utf-8")

    def boom(req, timeout=None):
        raise OSError("refused")
    monkeypatch.setattr(up.urllib.request, "urlopen", boom)
    ok, err = up.run_update()
    assert ok is False and "对外发布版本" in err
    assert not (installed.staging / m["file"]).exists()
    assert not (installed.staging / "update-info.json").exists()


def test_download_rechecks_the_manifest_before_starting(installed, monkeypatch):
    """同发行版但发布端的清单变了（检查之后发布端换过版本）：不拿旧状态去下载，
    提示重新检查；清单没变才下。"""
    m = _manifest()
    _serve(monkeypatch, m)
    assert up.check_update()["has_update"]
    _serve(monkeypatch, _manifest(version="2.4.6"))
    ok, err = up.start_download()
    assert ok is False and "清单变了" in err and up.download_state()["kind"] == "idle"
    assert up.check_update()["latest"] == "2.4.6"
    assert up.start_download() == (True, None)
    assert _wait_settled()["kind"] == "update-downloaded"


# ---- 路由 ----

def _client():
    from src.server import app
    app.config["TESTING"] = True
    return app.test_client()


def test_update_routes_expose_mode_and_download_state(installed, monkeypatch):
    c = _client()
    j = c.get("/api/update/state").get_json()
    assert j["ok"] and j["mode"] == "setup" and j["url"] == "http://pub:8765/"
    assert j["dl"]["kind"] == "idle" and j["current"] == "2.4.4"
    # 包太小的话取消到达前就下完了——让假服务器在吐第一块数据之前先等取消信号到达，
    # 确保测的是取消路径。检查与下载必须是同一份清单（下载前会重新核对：校验值变了就拒）
    big = _manifest(body=b"PK" + b"x" * 200000)
    _serve(monkeypatch, big)
    j = c.post("/api/update/check").get_json()
    assert j["has_update"] and j["mode"] == "setup"
    def wait_cancel():
        t0 = time.time()
        while not up._CANCEL.is_set() and time.time() - t0 < 5:
            time.sleep(0.01)
    _serve(monkeypatch, big, on_read=wait_cancel)
    j = c.post("/api/update/apply").get_json()
    assert j == {"ok": True, "err": None}                       # 立即返回，不等下完
    assert c.post("/api/update/cancel").get_json() == {"ok": True}
    st = _wait_settled()
    assert st["kind"] == "update-available", st                 # 取消了：回到可下载
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert c.get("/api/update/state").get_json()["mode"] == "dev"


def test_update_state_route_is_safe_before_any_download(monkeypatch):
    monkeypatch.setattr(up, "_STATE", {"kind": "idle"})
    assert _client().get("/api/update/state").get_json()["dl"] == {"kind": "idle"}
