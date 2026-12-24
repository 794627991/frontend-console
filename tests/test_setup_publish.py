# -*- coding: utf-8 -*-
"""发布链与分发门户（2026-12-01 用户令：升级 zip 退役，发布与在线升级全部走安装包）。

  1. build.py --publish：把 electron-builder 出的安装包发布到 dist/releases/——清单登记
     安装包 + sha256、分版说明归档、旧的升级 zip 清掉
  2. 分发门户：只列安装包、版本从 -Setup- 后截、最新版带 sha256；文案里没有 zip 语义
  3. 前端两处升级界面与后端对得上

写盘只在 tmp_path（测试身份下在工程内的 .temp）：build.BASE 指到 tmp，
update_server._releases_dir 指到 tmp。不联网、不碰 dist/。
"""
import hashlib
import io
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
import src.app_state as _app_state  # noqa: F401  触发测试自隔离（必须是第一处 src 导入）
from src import build  # noqa: E402
from src.sys import update_server as us  # noqa: E402
from src.core.version import APP_VERSION  # noqa: E402

APP = "前端控制台"
SETUP = "%s-Setup-%s.exe" % (APP, APP_VERSION)


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    yield


def _read(rel):
    with open(os.path.join(ROOT, *rel.split("/")), encoding="utf-8") as f:
        return f.read()


def _strip_comments(src):
    """去掉整行的双斜线注释与 JSX 里花括号包着的块注释：注释里提到的写法不算数。"""
    import re
    return re.sub(r"\{/\*.*?\*/\}", "",
                  "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("//")), flags=re.S)


@pytest.fixture
def base(tmp_path, monkeypatch, capsys):
    """假的工程根：安装包在 dist/electron_setup，发布说明在 docs/release-notes。
    返回 (根, releases 目录, 安装包字节)。"""
    b = tmp_path / "工程"
    (b / "dist" / "electron_setup").mkdir(parents=True)
    (b / "dist" / "releases").mkdir()
    (b / "docs" / "release-notes").mkdir(parents=True)
    body = b"MZ" + bytes(range(256)) * 40
    (b / "dist" / "electron_setup" / SETUP).write_bytes(body)
    # 2026-12-02 用户令：说明统一放 docs/release-notes/notes-v<版本>.md
    (b / "docs" / "release-notes" / ("notes-v%s.md" % APP_VERSION)).write_text(
        "## v%s 说明\n\n修了东西\n" % APP_VERSION, encoding="utf-8")
    monkeypatch.setattr(build, "BASE", str(b))
    return b, b / "dist" / "releases", body


def test_publish_copies_the_setup_and_writes_the_manifest(base, capsys):
    b, rel, body = base
    build._publish_setup()
    pkg = rel / SETUP
    assert pkg.read_bytes() == body                                # 复制到发布目录
    m = json.loads((rel / "manifest.json").read_text(encoding="utf-8"))
    assert m["version"] == APP_VERSION and m["file"] == SETUP and m["format"] == "setup"
    assert m["edition"] == "internal"        # 清单记着发行版：客户端的发行版闸拿它比对
    assert m["sha256"] == hashlib.sha256(body).hexdigest() and m["sha1"] == hashlib.sha1(body).hexdigest()
    assert m["size"] == len(body) and m["notes"].startswith("## v")
    # 说明不再由打包落盘到 releases（用户手动维护归档，打包只读取）
    assert not (rel / ("notes-v%s.md" % APP_VERSION)).exists()
    out = capsys.readouterr().out
    assert "[已发布] v%s" % APP_VERSION in out and m["sha256"] in out
    assert "同事升级地址: http://" in out and ":%d/" % us.PORT in out
    assert "手动下载安装包安装一次" in out                         # 老客户端的过渡提示
    assert not list(rel.glob(APP + "-v*.zip"))


def test_publish_removes_the_old_upgrade_zip(base):
    b, rel, _ = base
    old = rel / (APP + "-v2.4.3.zip")
    old.write_bytes(b"PK\x03\x04old")
    (rel / (APP + "-资源包.fcpk")).write_bytes(b"fcpk")            # 资源包不是升级 zip：不动
    build._publish_setup()
    assert not old.exists()                                        # 升级 zip 已退役：清掉
    assert (rel / (APP + "-资源包.fcpk")).exists()


def test_publish_refuses_without_a_matching_setup(base):
    b, rel, _ = base
    (b / "dist" / "electron_setup" / SETUP).unlink()
    with pytest.raises(SystemExit, match="找不到安装包"):
        build._publish_setup()
    assert not (rel / "manifest.json").exists()                    # 没发布成功就不写清单
    # 版本对不上：目录里只有别的版本的安装包也不发（否则同事端会升到一个「假新版」）
    (b / "dist" / "electron_setup" / (APP + "-Setup-0.0.1.exe")).write_bytes(b"MZ")
    with pytest.raises(SystemExit, match="找不到安装包"):
        build._publish_setup()
    assert not (rel / "manifest.json").exists()


def test_publish_refuses_the_public_edition(base, monkeypatch):
    """对外发布版本不进发布流：环境里残留 FC_EDITION=public 时不发布、不写清单——
    发布端的清单只给内部版的在线升级用，两个发行版本不能互相覆盖安装。"""
    b, rel, _ = base
    monkeypatch.setenv("FC_EDITION", "public")
    with pytest.raises(SystemExit, match="对外发布版本不进发布流"):
        build._publish_setup()
    assert not (rel / "manifest.json").exists() and not (rel / SETUP).exists()
    monkeypatch.setenv("FC_EDITION", "internal")
    build._publish_setup()
    assert json.loads((rel / "manifest.json").read_text(encoding="utf-8"))["edition"] == "internal"


def test_publish_is_reachable_from_the_command_line():
    src = _read("src/build.py")
    assert '"--publish" in sys.argv' in src and "_publish_setup()\n        sys.exit(0)" in src
    # build() 自己不再发布：安装包要到 打包.bat 第 2 步才存在
    i = src.index("def build():")
    assert "_publish_setup()" not in src[i:src.index("def _sync_electron_version")]


def test_portal_lists_only_setups_newest_first(tmp_path, monkeypatch):
    rel = tmp_path / "releases"
    rel.mkdir()
    notes_dir = tmp_path / "release-notes"
    notes_dir.mkdir()
    for n in (APP + "-Setup-2.4.5.exe", APP + "-Setup-2.4.4.exe", APP + "-Setup-2.3.9.exe"):
        (rel / n).write_bytes(b"MZ" * 10)
    (rel / (APP + "-v2.4.5.zip")).write_bytes(b"PK")               # 退役的升级 zip
    (rel / (APP + "-资源包.fcpk")).write_bytes(b"f")               # 资源包走它自己的通道
    (rel / (APP + "-Setup-2.4.5.exe.blockmap")).write_bytes(b"b")
    # 2026-12-02 用户令：说明归档在 docs/release-notes/，门户从那里读
    (notes_dir / "notes-v2.4.4.md").write_text("2.4.4 的说明", encoding="utf-8")
    (rel / "manifest.json").write_text(json.dumps(
        {"version": "2.4.5", "file": APP + "-Setup-2.4.5.exe", "format": "setup",
         "sha256": "ab" * 32, "sha1": "cd" * 20}), encoding="utf-8")
    monkeypatch.setattr(us, "_releases_dir", lambda: str(rel))
    monkeypatch.setattr(us, "_notes_dir", lambda: str(notes_dir))
    items = us._versions()
    assert [it["version"] for it in items] == ["2.4.5", "2.4.4", "2.3.9"]   # 降序，只认安装包
    top = items[0]
    assert top["file"] == APP + "-Setup-2.4.5.exe" and top["latest"] is True
    assert items[1]["latest"] is False
    assert top["url"].startswith("/") and top["url"].endswith(".exe")
    assert top["notes"] == "" and items[1]["notes"] == "2.4.4 的说明"      # 分版说明跟着版本
    # 纯说明条目（有归档、没安装包的早期版本）照旧进日志
    assert not any(it["file"].endswith(".zip") or it["file"].endswith(".fcpk") for it in items)
    # 大小写不敏感：Windows 上 .EXE 同样列得出（a333R）
    (rel / (APP + "-Setup-2.5.0.EXE")).write_bytes(b"MZ")
    assert us._versions()[0]["version"] == "2.5.0"


def test_portal_api_adds_sha256_to_the_latest(monkeypatch):
    # /api/versions 给最新版补校验值的那段：处理器要整个 HTTP 服务器才跑得起来，
    # 这里钉它读的字段（行为部分由上面的 _versions 用例覆盖）
    src = _read("src/sys/update_server.py")
    i = src.index('if name == "api/versions":')
    block = src[i:src.index('if name == "manifest.json":', i)]
    assert 'it["sha256"] = str(m.get("sha256") or "")' in block
    assert 'it["sha1"] = str(m.get("sha1") or "")' in block


def test_portal_text_speaks_installer_not_zip():
    html = us._PORTAL_HTML
    for gone in ("解压即用", "下载整包", ".bak", "zip 解压"):
        assert gone not in html, gone
    for want in ("下载安装包", "运行即安装", "重启以更新", "v2.4.4 及更早", "手动下载安装包安装一次"):
        assert want in html, want
    assert "下载后解压即完成安装" not in html and "运行它就是升级" in html
    # 下载路由对 .exe 放行（安装包进了发布目录就能下）
    assert '.exe", ".fcpk"))' in _read("src/sys/update_server.py")


def test_frontend_update_ui_matches_the_backend():
    # 升级界面拆成控制器 updater-ctl.js 与 React 渲染层 updater-ui.jsx（产物 updater-ui.js）；
    # FC_UPDATE 由渲染层模块导出，设置页经 import 取用（不挂 window）
    ctl = _read("web/js/sys/updater-ctl.js")
    jsx = _read("web/js/sys/updater-ui.jsx")
    built = _read("web/js/sys/updater-ui.js")
    # 设置页「关于与升级」分区的控制器（设置页入口 settings.js 只做收口）
    settings = _read("web/js/sys/settings-misc-ctl.js")
    for src, name in ((ctl, "updater-ctl.js"), (jsx, "updater-ui.jsx"), (settings, "settings-misc-ctl.js")):
        for gone in ("黑窗", ".bak", "立即升级", "apply_update"):
            assert gone not in src, (name, gone)
    # 两段式的四个接口都对得上后端的路由
    for route in ("/api/update/state", "/api/update/check", "/api/update/apply",
                  "/api/update/cancel", "/api/update/run"):
        assert route in ctl, route
    assert "FC_UPDATE = {" in jsx and "export { FC_UPDATE };" in jsx
    assert "export { FC_UPDATE };" in jsx and "export {\n  FC_UPDATE," in built
    # 不再挂 window（注释里提到历史写法的不算）
    for src in (ctl, jsx, built):
        assert "window.FC_UPDATE" not in "\n".join(
            l for l in src.splitlines() if not l.lstrip().startswith("//"))
    # 设置页有两处挂载点：检查更新之后、打开面板时已下载——哪一处被改坏都要红
    assert "import { FC_UPDATE } from './updater-ui.js';" in settings
    assert settings.count("FC_UPDATE.mount(") == 2 and "window.FC_UPDATE" not in settings
    assert "下载更新" in jsx and "重启以更新" in jsx
    assert "调试版不支持在线升级" in settings and "源码形态不支持在线升级" in settings
    assert "st.mode !== 'setup'" in ctl                           # 非正式安装包不自动弹
    assert "30 * 60 * 1000" in ctl and "snoozed" in ctl           # 30 分钟轮询；关过就不再弹
    # 清单里的字段（版本、日期、说明、错误）按 React 文本渲染（自动转义），不经 innerHTML 拼串：
    # 控制器里不许出现 innerHTML；渲染层里每一处 dangerouslySetInnerHTML 都只能是原样放图标库的
    # SVG 常量——按出现次数逐处认形态（换成变量、别的表达式、拆行写都拦）
    import re
    assert "innerHTML" not in _strip_comments(ctl), "updater-ctl.js"
    code = _strip_comments(jsx)
    uses = len(re.findall(r"dangerouslySetInnerHTML", code))
    icon_only = re.findall(r"dangerouslySetInnerHTML\s*=\s*\{\s*\{\s*__html:\s*ICO16\.\w+\s*\}\s*\}", code)
    assert len(icon_only) == uses, (uses, len(icon_only))
