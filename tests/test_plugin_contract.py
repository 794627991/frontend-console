# -*- coding: utf-8 -*-
"""后端积木契约守卫（针对真实 src）。

与 test_core_plugin.py 的分工：那边用临时假包验证「机制本身对」；这里验证
真实工程满足契约——
  1. 每个 src/<域>/plugin.py 的声明合法：字段合法、名字唯一、每条字符串引用
     都能解析（worker 角色的也验——主进程的测试永远不会替它解析）
  2. 模块边界：plugin.py 是纯声明（顶层不 import 域内模块），已接入域的
     __init__ 也不 import 工程内模块——discover 会在每个进程里执行它们
  3. 接线事实：server app / worker app 挂的恰好是本进程该挂的插件，一个不多
     一个不少；已走插件的蓝图不许在 server.py / worker_app.py 里再手写注册
  4. net 域搬家等价性：三处「包在 except Exception 里的延迟导入/路径推导」
     写错不报错、只是静默退化——这里逐个钉住
"""
import ast
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from flask import Flask  # noqa: E402

from src.core import registry  # noqa: E402
from src.core.plugin import ALLOWED_TOP_IMPORTS, mounted_names, register, resolve_ref  # noqa: E402


def _plugins():
    return registry.discover("src", strict=True)


def _by_name():
    return {p.name: p for p in _plugins()}


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8-sig") as f:
        return f.read()


def _code(rel):
    """去掉注释行后的源码（字符串/docstring 保留——查文案字面量时用）。"""
    return "\n".join(l for l in _read(rel).splitlines() if not l.lstrip().startswith("#"))


def _code_tokens(rel):
    """只留代码 token（去掉注释、字符串、docstring、f-string 的文本段），空格连接。

    查「某个名字是否作为代码出现」必须用这个：server.py 文件头的 docstring 里
    就写着 web_proxy——按行去注释会把它当成代码（审查时抓到的误报）。
    """
    import io
    import tokenize
    drop = {tokenize.COMMENT, tokenize.STRING, tokenize.NL, tokenize.NEWLINE,
            tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING}
    for name in ("FSTRING_START", "FSTRING_MIDDLE", "FSTRING_END"):
        if hasattr(tokenize, name):
            drop.add(getattr(tokenize, name))
    with open(os.path.join(ROOT, rel), "rb") as f:
        toks = list(tokenize.tokenize(f.readline))
    return " ".join(t.string for t in toks if t.type not in drop)


# ---------------- 1. 声明合法、引用可解析 ----------------

def test_declarations_are_valid_and_every_ref_resolves():
    plugins = _plugins()
    # 2026-12-02 后端全部模块化完成：11 个域、13 个插件；批 3 起 eventlog-ui 共 14 个
    # （harness 拆三个进程角色、net 拆两个；用户令「没有 claude」）
    # 应有清单按目录在不在算：lanzi 是发行版可裁剪的域，内部版源码树里目录在
    assert sorted(p.name for p in plugins) == sorted(registry.expected_plugins()), [
        p.name for p in plugins]
    names = [p.name for p in plugins]
    assert len(names) == len(set(names)), "插件名重复：%r" % names
    for p in plugins:
        assert p.title.strip(), "Plugin(%s) 缺显示名 title" % p.name
        assert re.fullmatch(r"[a-z][a-z0-9-]*", p.name), p.name
        for ref in p.refs():
            # 每条字符串引用此时真实解析：模块路径或属性名写错在这里就红
            assert resolve_ref(ref) is not None, ref
            assert ref.partition(":")[0].startswith("src."), (
                "%s 引用了工程外的模块：%s" % (p.name, ref))
        for dep in p.requires:
            assert dep in names, "%s 依赖未声明的插件 %s" % (p.name, dep)
    registry.ordered(plugins)                      # requires 无环（有环会抛）


def test_blueprint_names_are_unique_across_plugins():
    seen = {}
    for p in _plugins():
        for bp in p.all_blueprints():
            assert bp.name not in seen, "蓝图名 %s 被 %s 与 %s 重复声明" % (
                bp.name, seen.get(bp.name), p.name)
            seen[bp.name] = p.name


# ---------------- 2. 模块边界 ----------------

def _adopted_domains():
    """已接入（有 plugin 模块）的域名。"""
    src_dir = os.path.join(ROOT, "src")
    return [e for e in sorted(os.listdir(src_dir))
            if registry.has_plugin_module(os.path.join(src_dir, e))]


def _project_imports_outside_functions(path):
    """文件顶层（Module.body 直接子节点）的工程内 import，返回描述列表。"""
    tree = ast.parse(_read(path))
    out = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level or mod == "src" or mod.startswith("src."):
                if not node.level and mod in ALLOWED_TOP_IMPORTS:
                    continue
                out.append("%d: from %s%s import %s" % (
                    node.lineno, "." * node.level, mod,
                    ", ".join(a.name for a in node.names)))
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "src" or a.name.startswith("src."):
                    out.append("%d: import %s" % (node.lineno, a.name))
    return out


def test_plugin_files_are_pure_declarations():
    """plugin.py 顶层只许 import 契约本身。

    任何 `from . import x` / `from src.xxx import y` 都会在 discover 时把业务
    模块拖进每一个进程（主进程因此会加载 worker 专属的 proxy）——v4.0.0 的
    进程隔离就没了。要引用模块就写「模块路径:属性名」字符串。
    """
    domains = _adopted_domains()
    # 空转自检：后端全部模块化完成后 src/ 下每个子包都是已接入的域
    # （用户令「没有 claude」：Claude 接入七模块并入 harness，不存在 claude 域）
    assert sorted(domains) == ["core", "doc", "editor", "eventlog", "harness",
                               "lanzi", "net", "res", "sys", "term", "vcs"], domains
    for d in domains:
        bad = _project_imports_outside_functions("src/%s/plugin.py" % d)
        assert not bad, "src/%s/plugin.py 顶层导入了域内模块：\n  %s" % (d, "\n  ".join(bad))


def test_adopted_package_inits_import_nothing_from_the_project():
    """已接入域的 __init__ 顶层不得 import 工程内模块：discover 加载 plugin
    模块前会先执行它，任何域内导入都会破坏 v4.0.0 进程隔离。

    跨域边界由每域 plugin.py 的 EXPORTS（module-info 风格）与
    tests/test_no_deep_import.py 强制守卫，不再靠 __init__.py 做 re-export。
    """
    for d in _adopted_domains():
        bad = _project_imports_outside_functions("src/%s/__init__.py" % d)
        assert not bad, "src/%s/__init__.py 顶层导入了工程内模块：\n  %s" % (d, "\n  ".join(bad))


# ---------------- 3. 接线事实 ----------------

def test_server_app_mounts_exactly_its_own_plugins():
    import src.server as srv
    app = srv.app
    offload = srv.CLAUDE_OFFLOAD
    mounted = mounted_names(app)
    expect = {p.name for p in registry.load_all(process="main" if offload else None)}
    assert mounted == expect, (sorted(mounted), sorted(expect))
    by_name = _by_name()
    for name in mounted:                        # 该挂的：声明的蓝图都在
        for bp in by_name[name].all_blueprints():
            assert bp.name in app.blueprints, "%s 的蓝图 %s 没挂上" % (name, bp.name)
    for name in set(by_name) - mounted:         # 不该挂的：一个蓝图都不在
        for bp in by_name[name].all_blueprints():
            assert bp.name not in app.blueprints, (
                "%s 不属于本进程（process=%s），蓝图 %s 却挂上了" % (
                    name, by_name[name].process, bp.name))
    worker_only = {"proxy", "proxy_usage", "claude_default", "harness", "lanzi"}
    if offload:
        # 进程隔离（v4.0.0 串口卡顿根治）：offload 形态主进程一个 worker 专属蓝图都不挂
        assert not (worker_only & set(app.blueprints)), sorted(worker_only & set(app.blueprints))
    else:
        # inline 形态（CLAUDE_INLINE=1，排障通道）：全部挂上，与改造前一致
        assert worker_only <= set(app.blueprints), sorted(worker_only - set(app.blueprints))
    # 主进程侧的蓝图两种形态都在
    assert {"ai_browser", "downloads", "doc_api", "editor", "filetree", "nav", "resources",
            "assoc", "vcs", "tftp"} <= set(app.blueprints)
    # setup 真的跑过：蓝图都在不够——若有人改回手写注册却漏了 TFTP 单例注入，
    # 蓝图照样在、上面全绿，HTTP 文件服务却拿不到 TFTP 的 root_dir
    from src.net import httpfile, tftp
    assert httpfile._Handler.tftp is tftp._tftp


def test_worker_app_mounts_worker_plugins_in_the_original_order():
    from src.worker_app import build_app
    app = build_app()
    mounted = mounted_names(app)
    expect = {p.name for p in registry.load_all(process="worker")}
    assert mounted == expect, (sorted(mounted), sorted(expect))
    assert mounted == {"harness", "claude-proxy", "harness-config", "lanzi", "eventlog"}, sorted(mounted)
    # main 角色的插件不进 worker（tftp / httpfile / vcs / AI 浏览器 / 下载中心…都不该被拖进来）
    assert not ({"tftp", "httpfile", "web_proxy", "vcs", "ai_browser", "downloads",
                 "doc_api", "editor", "resources", "assoc"} & set(app.blueprints))
    # 蓝图顺序与改造前逐项一致（order=0 的 harness 最先；usage 在 proxy 之后——
    # usage 导入期 monkeypatch proxy_core，数据面须先就位；lanzi 在 harness 之后）。
    # harness_team 是 harness 插件的第二个蓝图（Agent Teams 的工具后端，2026-12-07），
    # 紧跟 harness_bp
    assert [bp.name for bp in app.iter_blueprints()] == [
        "harness", "harness_team", "proxy", "proxy_usage", "claude_default", "lanzi"]
    # 审计 P2-F 守卫：验证 proxy_usage 的导入期 monkeypatch 在插件化挂载后真实生效
    from src.net import proxy_core
    assert proxy_core.Stats.req_success.__name__ == "_record_success", (
        "worker 挂载后 proxy_usage 未成功包装 proxy_core.Stats.req_success")
    assert proxy_core.Stats.req_failed.__name__ == "_record_failed", (
        "worker 挂载后 proxy_usage 未成功包装 proxy_core.Stats.req_failed")


def test_adopted_blueprints_are_not_registered_by_hand_any_more():
    """组装根（server.py / worker_app.py）里不许再出现任何手写蓝图注册。

    两条路径并存 = 重复注册，或漏挂时互相以为是对方挂的。后端全部模块化完成后
    这两个文件里一次 ``register_blueprint`` 都不该有——全部走 registry。
    """
    var_names = set()
    for p in _plugins():
        for ref in p.refs():
            attr = ref.partition(":")[2]
            if attr != "bp" and not attr.startswith("_"):
                var_names.add(attr)
    # web_proxy / doc_api 的蓝图变量名是通用的 bp（没法按名字查）、web_tabs 没有
    # 蓝图变量（自带 register(app)）：这几个按模块名查
    var_names.update({"web_proxy", "web_tabs", "doc_api"})
    assert {"tftp_bp", "httpfile_bp", "proxy_bp", "usage_bp", "vcs_bp",
            "edit_bp", "hex_bp", "tree_bp", "tree_search_bp", "notes_bp", "nav_bp",
            "res_bp", "harness_bp", "lanzi_bp", "downloads_bp", "assoc_bp",
            "ai_browser_bp", "claude_setup_bp", "claude_default_bp"} <= var_names
    for rel in ("src/server.py", "src/worker_app.py"):
        code = _code_tokens(rel)
        assert "register_blueprint" not in code, (
            "%s 里还有手写的 register_blueprint——全部蓝图都应经 registry 挂载" % rel)
        leaked = sorted(v for v in var_names if re.search(r"\b%s\b" % re.escape(v), code))
        assert not leaked, "%s 还在手写注册已走插件的蓝图/模块：%r" % (rel, leaked)
    # 反向自检：注释/说明里的提及不算代码（server.py 文件头就写着 web_proxy 与
    # 「不再手写 register_blueprint」）
    plain = _code("src/server.py")
    assert "web_proxy" in plain and "register_blueprint" in plain


def test_known_plugins_list_matches_what_is_really_discovered():
    """main._selftest 用的清单与实际发现的必须一致：新增域接入后忘了登记会红。

    清单 = 必有的（KNOWN_PLUGINS）∪ 目录在的可裁剪域的（TRIMMABLE_PLUGINS）：内部版
    源码树里 lanzi 的目录在，所以合起来才等于实际发现的。可裁剪域的插件名不许写进
    必有清单——那样对外发行版（目录被裁掉）的打包自检会把它判成缺失。"""
    from src.core.registry import KNOWN_PLUGINS, TRIMMABLE_PLUGINS, expected_plugins
    assert set(expected_plugins()) == set(_by_name()), (sorted(expected_plugins()), sorted(_by_name()))
    assert set(KNOWN_PLUGINS) <= set(_by_name()), sorted(set(KNOWN_PLUGINS) - set(_by_name()))
    assert set(KNOWN_PLUGINS).isdisjoint(TRIMMABLE_PLUGINS.values()), (
        "可裁剪域的插件写进了必有清单：对外版打包自检会判缺失")


def test_packaged_selftest_checks_plugin_discovery():
    """打包自检里必须有「插件发现」这一项。

    结构性断言：main.py 是入口脚本（导入期有启动逻辑），测试里不能导入它。
    这是打包形态唯一的闸门——正包里插件模块叫 plugin.<ABI标签>.pyd，源码
    形态的所有测试都走不到那个文件名。
    """
    code = _code("src/main.py")
    assert "load_all(strict=True)" in code and "expected_plugins()" in code
    assert '_t("插件发现' in code


def test_real_source_discovers_clean_and_both_mount_points_log_load_errors():
    """真实 src 上发现不得有任何加载错误；两个挂载点都要把 load_errors() 接到
    app.logger——否则坏掉的域只是被跳过，GUI 形态下连一行记录都没有。"""
    from src.core import registry
    before = len(registry.LOAD_ERRORS)
    registry.discover("src", strict=False)
    added = registry.load_errors()[before:]
    del registry.LOAD_ERRORS[before:]
    assert added == [], added
    for rel, hook in (("src/server.py", "_plugin_load_errors()"), ("src/worker_app.py", "load_errors()")):
        code = _code(rel)
        assert hook in code and "app.logger.error(" in code, rel


# ---------------- 4. net 域搬家等价性 ----------------

def test_net_setup_wires_httpfile_to_the_tftp_singleton():
    """TFTP 单例注入（HTTP 文件服务与 TFTP 共用 root_dir）搬进了 setup。"""
    from src.net import httpfile, tftp
    app = Flask("fc_contract_net")
    assert register(app, _by_name()["net"]) is True
    assert httpfile._Handler.tftp is tftp._tftp
    assert {"tftp", "httpfile", "web_proxy", "web_tabs"} <= set(app.blueprints)
    routes = {r.rule for r in app.url_map.iter_rules()}
    for url in ("/api/tftp/status", "/api/httpfile/start", "/api/web/fetch_text",
                "/api/web/tabs/inject", "/api/web/tabs"):
        assert url in routes, url


def test_httpfile_still_reaches_the_tftp_transfer_class():
    """`from .tftp import TftpTransfer` 包在 except Exception 里：写错不报错，
    只是静默退化成「没有传输记录类」——HTTP 下载从此不进最近传输列表。"""
    from src.net import httpfile, tftp
    assert httpfile._make_transfer_cls() is tftp.TftpTransfer


def test_tftp_default_dir_still_reads_the_config(tmp_path, monkeypatch):
    """`from src import app_state` 同样包在 except Exception 里：写错不报错，
    TFTP 默认目录静默回退到桌面。下半段是反向自检（读不到配置确实会回退）。"""
    import src.app_state as st
    from src.net import tftp
    want = tmp_path / "tftproot"
    want.mkdir()
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"tftp_default_dir": str(want)}), encoding="utf-8")
    monkeypatch.setattr(st, "CONFIG_FILE", str(cfg))
    got = tftp.TftpServer._resolve_default_dir()
    assert os.path.normcase(got) == os.path.normcase(str(want))
    monkeypatch.setattr(st, "CONFIG_FILE", str(tmp_path / "no_such.json"))
    fallback = tftp.TftpServer._resolve_default_dir()
    assert os.path.normcase(fallback) != os.path.normcase(str(want))


def test_retry_config_legacy_candidate_still_points_at_the_src_dir(monkeypatch):
    """proxy_core 原先在 src 根，用 __file__ 上溯一层找「旧位置 src/」；搬进
    src/net/ 后还用 __file__ 会错位到 src/net/——那里从来不会有配置文件。"""
    import src.app_state as st
    from src.net import proxy_core
    src_dir = os.path.dirname(os.path.abspath(st.__file__))
    net_dir = os.path.dirname(os.path.abspath(proxy_core.__file__))
    assert os.path.normcase(net_dir) != os.path.normcase(src_dir)       # 前提自检
    asked = []
    monkeypatch.setattr(os.path, "exists",
                       lambda p: (asked.append(os.path.normcase(str(p))), False)[1])
    proxy_core.load_retry_config()
    assert os.path.normcase(os.path.join(src_dir, "retry_config.json")) in asked
    assert not [p for p in asked if p.startswith(os.path.normcase(net_dir))], asked


def test_retry_config_file_follows_the_data_dir(monkeypatch, tmp_path):
    """写入路径归数据目录（函数内导入期读 DATA_DIR）——搬家不改变这一点。"""
    import src.app_state as st
    from src.net import proxy_core
    monkeypatch.setattr(st, "DATA_DIR", str(tmp_path))
    assert os.path.normcase(proxy_core.retry_config_file()) == os.path.normcase(
        os.path.join(str(tmp_path), "retry_config.json"))
