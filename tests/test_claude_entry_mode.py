# -*- coding: utf-8 -*-
"""CLI 终端那种 Claude 用法整体退役（2026-12-01 用户令，两轮）。

第一轮：「cli 方式的 claude 完全退役，彻底不需要了，这个选项也不要了」，并限定
「只是去掉这种方式，不能影响现有 harness 功能」——去掉设置里的「Claude 打开方式」，
顶栏 Claude 按钮固定开 harness。
第二轮：「看看有没有死代码？关于 CLI 的。去掉」「侧栏『最近』里的遗留 Claude 条目
去掉」「整个终端助手中的 claude 部分去掉」「MCP 部分看看怎么合并到 harness 中」。

这里钉三件事：
  · 退役的那套不许回来——设置选项、/api/theme 的 claude_ui_mode、CLI 连接类与
    connect 分支、Claude 面板（claude.js 与终端助手页签）、六个专用路由、
    会话列表与备注、「最近」里的 claude 条目、终端核心里的 CLI 分支。
  · harness 依赖的共享能力不许被当成死代码顺带删掉。这是真实险情：实施时差一点
    把 harness 在用的 _humanize_claude_error 删了——查它的引用方时只搜了后端顶层
    目录，漏了 src/harness/。所以这里既查源码，也把 harness 的模块真实导入一遍。
  · MCP 子页迁到了 harness 输入卡「技能」旁的弹层，数据源没变。

真执行的那一半在 tests/js/claude-entry.test.mjs（顶栏按钮、「最近」的过滤）与
tests/js/mcp-pop.test.mjs（MCP 弹层）。
"""
import importlib
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def _code_lines(rel):
    """去掉整行注释之后的代码行（说明历史的地方会提到这些名字，那不算引用）。"""
    out = []
    for ln in _read(rel).splitlines():
        s = ln.strip()
        if s.startswith("//") or s.startswith("#") or s.startswith("*") or s.startswith("<!--"):
            continue
        out.append(ln)
    return out


def _live(rel, needle):
    return [ln.strip() for ln in _code_lines(rel) if needle in ln]


# ---------------- 后端：/api/theme 不再读写打开方式 ----------------

@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    """写 config 的用例必须走隔离闸门自证（conftest 的 2026-11-23 规则）——
    由 app_state 的测试自隔离把 FC_STATE_DIR 钉进工程 .temp（审计 P2 补齐）。"""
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
        resp = S.api_theme()
    return resp


def test_theme_api_does_not_expose_the_entry_mode(restore_config):
    """用过「内嵌终端」的用户：config 里留着 claude_ui_mode=cli，接口也不该再吐出来。"""
    S = restore_config
    S._save_config({**S._load_config(), "claude_ui_mode": "cli"})
    j = _theme(S, "GET").get_json()
    assert j["ok"] is True
    assert "claude_ui_mode" not in j
    # 别的键照常给（去掉一项不该连坐整页设置）
    assert "close_to_tray" in j


def test_theme_api_ignores_the_retired_key_on_save(restore_config):
    """缓存未刷新的旧设置页还会发这个键过来：不 400、不落盘，同批别的键照常保存。"""
    S = restore_config
    S._save_config({k: v for k, v in S._load_config().items() if k != "claude_ui_mode"})
    resp = _theme(S, "POST", {"close_to_tray": False, "claude_ui_mode": "cli"})
    assert resp.status_code == 200, resp.get_data(as_text=True)[:300]
    cfg = S._load_config()
    assert "claude_ui_mode" not in cfg
    assert cfg.get("close_to_tray") is False


def test_theme_api_drops_the_retired_ai_browser_switch(restore_config):
    """同款退役（2026-12-03 用户令：AI 浏览器是常驻功能，不需要额外配置和控制）。

    关过它的用户：config 里留着 ai_browser_enabled=false，接口同样不该再吐出来
    ——残留的 false 没有任何代码再看，功能自动回到常驻。"""
    S = restore_config
    S._save_config({**S._load_config(), "ai_browser_enabled": False})
    j = _theme(S, "GET").get_json()
    assert j["ok"] is True
    assert "ai_browser_enabled" not in j
    assert "close_to_tray" in j and "term_keys" in j          # 整页设置照常


def test_theme_api_ignores_the_retired_ai_browser_switch_on_save(restore_config):
    """旧设置页（缓存未刷新）保存时还会带上这个键：不 400、不落盘、不连坐别的键。"""
    S = restore_config
    S._save_config({k: v for k, v in S._load_config().items() if k != "ai_browser_enabled"})
    resp = _theme(S, "POST", {"close_to_tray": False, "ai_browser_enabled": False})
    assert resp.status_code == 200, resp.get_data(as_text=True)[:300]
    cfg = S._load_config()
    assert "ai_browser_enabled" not in cfg
    assert cfg.get("close_to_tray") is False


# ---------------- 后端：CLI 连接与 Claude 面板专用的路由都没了 ----------------

RETIRED_ROUTES = {"/api/claude_theme", "/api/claude/sessions", "/api/claude/skills",
                  "/api/claude/transcript", "/api/claude/note", "/api/claude/status"}


def test_retired_routes_are_gone():
    from src import server as S
    rules = {r.rule for r in S.app.url_map.iter_rules()}
    assert not (RETIRED_ROUTES & rules), sorted(RETIRED_ROUTES & rules)
    # 留下来的那几个——各有现役调用方，别顺手一起删
    for keep in ("/api/claude/version", "/api/claude/profiles", "/api/resize",
                 "/api/connect", "/api/ai/mcp_info", "/api/theme"):
        assert keep in rules, keep


def test_connect_no_longer_starts_a_cli_terminal():
    """kind=claude 落到默认的串口分支：没有 port/baud 当场 400，不会去起 CLI。"""
    from src import server as S
    from src.term import routes as TR   # 积木 2.0 批 3：connect 下沉 term 域
    with S.app.test_request_context("/api/connect", method="POST", json={"kind": "claude"}):
        ret = TR.api_connect()
    resp, code = ret if isinstance(ret, tuple) else (ret, ret.status_code)
    assert int(code) == 400
    assert "port" in resp.get_json()["err"]


def test_connect_source_has_no_cli_branch():
    assert _live("src/term/routes.py", 'kind == "claude"') == []
    assert _live("src/term/routes.py", "ClaudeConnection") == []
    assert _live("src/server.py", "claude_ui_mode") == []
    # 2026-12-01 对抗审计 P2：`getattr(self, "kind", "") == "claude"` 这类形态躲过了
    # 上面的字面量断言——放宽成「同一行里 kind 与 "claude" 同时出现的活代码」。
    hits = [ln.strip() for ln in _code_lines("src/server.py")
            if "kind" in ln and '"claude"' in ln]
    assert hits == [], hits


# ---------------- harness 依赖的共享能力还在 ----------------

def test_harness_modules_import_for_real():
    """把 harness 的模块真实导入一遍：被删名字若还有人在导入，这里当场 ImportError。"""
    for name in ("src.harness.session", "src.harness.routes", "src.term.shell_conn",
                 "src.res.res_boot", "src.res.res_install", "src.harness.skills_repo"):
        assert importlib.import_module(name) is not None


def test_shared_helpers_survive():
    from src.harness import claude_conn as cc, claude_sessions as cs
    assert callable(cc._resolve_claude_exe)
    assert callable(cc._get_pty)
    # 会话起进程走常驻基座之后它没有调用方了（不再写旧基座的工作目录信任位）；函数留着
    assert callable(cc._trust_workspace)
    assert callable(cc._humanize_claude_error)    # harness/routes.py 新建会话失败时调
    assert issubclass(cc.ClaudeNotFoundError, RuntimeError)
    assert callable(cs.list_skills)               # harness 技能列表 + 技能仓库
    assert callable(cs.export_session_transcript)  # harness 会话导出
    # 退役的确实没了
    assert not hasattr(cc, "ClaudeConnection")
    assert not hasattr(cc, "_bg_sessions_running")
    assert not hasattr(cs, "list_sessions")
    assert not hasattr(cs, "set_session_note")


def test_a_start_failure_keeps_the_error_own_words():
    """建会话失败时的文案跟着现在的基座走：基座没装、协议调用失败、方案配置备不齐，
    异常自己带的中文原样给；兜底前缀不点基座的名字——前缀点的是另一个基座时，
    一句话里两个名字对不上。"""
    from src.harness import claude_conn as cc
    from src.harness.zcode_conn import ZcodeNotFoundError
    from src.harness.zcode_proto import ZcodeProtoError
    assert cc._humanize_claude_error(ZcodeNotFoundError("基座程序没找到，请到设置里重试")) \
        == "基座程序没找到，请到设置里重试"
    proto = ZcodeProtoError(-32022, "boom", method="session/create")
    assert cc._humanize_claude_error(proto) == "session/create 失败：[-32022] boom"
    said = cc._humanize_claude_error(
        RuntimeError("方案「智谱」没有可用的密钥，没法为 ZCode 会话生成 provider 配置"))
    assert said == "会话启动失败：方案「智谱」没有可用的密钥，没法为 ZCode 会话生成 provider 配置"
    assert "claude" not in said.lower()


def test_harness_still_uses_those_helpers():
    """钉住依赖关系本身——将来有人清理「死代码」时，这几行 import 就是它在用的证据。
    会话起进程走常驻基座：定位用 zcode_conn，不再解析旧基座的可执行文件、也不写工作
    目录的信任位。"""
    assert "from .zcode_conn import resolve_zcode" in _read("src/harness/session.py")
    routes = _read("src/harness/routes.py")
    # 路由只留错误文案那一个：代跑旧基座命令的那段已经不在了，解析可执行文件的导入跟着走
    imports = [ln for ln in routes.splitlines() if ln.startswith("from src.harness.claude_conn import")]
    assert len(imports) == 1 and "_humanize_claude_error" in imports[0]
    assert "_humanize_claude_error(e)" in routes
    assert "_resolve_claude_exe" not in routes
    # shell 终端的 ConPTY（阶段 2.3 搬进 src/term/）。积木 2.0 起经能力表取——
    # claude_conn 由 harness-browser 插件登记；查不到时抛一句人话（本地终端
    # 需要 harness 域的 ConPTY 支持），不是裸 None
    shell = _read("src/term/shell_conn.py")
    assert 'cc = _cap.lookup("harness", "claude_conn")' in shell and "cc._get_pty()" in shell
    assert "本地 shell 终端需要 harness 域的 ConPTY 支持" in shell


# ---------------- 前端：面板、页签、脚本都没了 ----------------

def test_claude_panel_is_gone():
    assert not os.path.exists(os.path.join(ROOT, "web", "js", "claude.js"))
    html = _read("web/index.html")
    for needle in ('data-pane="claude"', "claude-pane", "claude-sheet", 'id="claudeRunning"',
                   'id="claudeSessions"', 'id="claudeSkills"', 'id="mcpStatusDot"',
                   'id="mcpTools"', 'id="mcpCalls"', 'id="mcpBackendUrl"',
                   "web/js/claude.js"):
        assert needle not in html, needle
    # 终端助手的页签只剩三个（命令 / 感知 / 分析）
    tabs = re.findall(r'class="panel-tab(?: active)?" data-pane="([^"]+)"', html)
    assert tabs == ["cmd", "sense", "analyze"], tabs
    assert "js/claude.js" not in _read("tests/js/modules.txt")


@pytest.mark.parametrize("rel", [
    "web/js/harness/shell.js", "web/js/sys/settings.js", "web/js/init.js", "web/js/term/replay.js",
    "web/js/term/sidebar.js", "web/js/core/theme.js",
    # 原 web/js/sense.js 在全盘模块化阶段 3 拆成两处：MCP 弹层（harness/mcp-pop.js）
    # 与指令总线（core/sense.js）——两处后继都要盯
    "web/js/harness/mcp-pop.js", "web/js/core/sense.js",
    # 2026-12-01 对抗审计 P2：补后端与其余高风险文件（退役名字重新出现要能抓到）
    "src/server.py", "web/js/core/util.js", "web/js/harness/main.js",
    "web/js/harness/base.js", "web/js/term/terminal-core.js",
])
def test_no_live_reference_to_retired_names(rel):
    names = ("claude_ui_mode", "claudeUiMode", "cuMode", "ClaudeUiMode",
             "connectClaude", "refreshClaudePanel", "_claudeTitleMap", "claude-sheet",
             "api/claude_theme")
    hits = [ln for ln in _code_lines(rel) if any(n in ln for n in names)]
    assert hits == [], "%s 里还在引用退役的东西：%r" % (rel, hits)


def test_settings_page_has_no_entry_mode_ui():
    hits = [ln.strip() for ln in _code_lines("web/js/sys/settings.js")
            if "Claude 打开方式" in ln or "内嵌终端" in ln]
    assert hits == [], hits


def test_top_bar_button_opens_harness_only():
    src = _read("web/js/harness/shell.js")
    a = src.index("function claudeButtonAction() {")
    body = src[a:src.index("\n}\n", a)]
    assert "buildClaudeHarnessTab({})" in body
    assert "connectClaude" not in body
    assert "fetch(" not in body          # 不再为分派去读配置
    assert "window.setClaudeUiMode" not in src


def test_terminal_core_only_treats_shell_as_tui():
    """终端核心里原来一批「claude 或 shell」并列的分支收窄成只剩 shell；shell 的处理没丢。"""
    assert _live("web/js/term/terminal-core.js", "kind === 'claude'") == []
    assert _live("web/js/term/terminal-core.js", "kind !== 'claude'") == []
    src = _read("web/js/term/terminal-core.js")
    assert "const _noTb = (meta.kind === 'shell');" in src          # 不渲染工具栏
    assert "scrollback: meta.kind === 'shell' ? 10000 : 100000," in src
    assert "if (meta.kind !== 'shell') {" in src                     # 不建全屏遮罩
    assert "_wheelAcc" not in src                                    # CLI 滚轮翻页已删


def test_dropped_file_no_longer_feeds_a_cli_terminal():
    """拖文件到终端 tab：CLI 分支删了，harness 对话 tab 的「加为附件」留着。

    全盘模块化阶段 3 起拖放按 tab 类型分发：editor.js 只认 tab 注册表里的
    onDropFiles 钩子，「加为附件」由 harness/main.js 自己登记（editor 不再认识 harness）。"""
    ed = _read("web/js/editor/editor.js")
    assert "meta.kind === 'claude'" not in ed
    assert "connections[activePortId].meta.kind === 'harness'" not in ed     # 不再写死 harness
    assert "spec.onDropFiles(ac, [path]) !== false" in ed                    # 单文件：钩子接住就不再往下分
    assert "await _dropSpec.onDropFiles(_dropConn, paths) !== false" in ed   # 多文件
    hm = _read("web/js/harness/main.js")
    assert "registerTabKind('harness', {" in hm and "return harnessAddFilesByPath(paths);" in hm
    # 不再挂 window（注释里提到历史写法的不算）
    assert not any("window.harnessAddFilesByPath" in ln for ln in _code_lines("web/js/editor/editor.js"))
    assert not any("window.harnessAddFilesByPath" in ln for ln in _code_lines("web/js/harness/main.js"))
    lv = _read("web/js/editor/log-viewer.js")
    assert "if (kind === 'claude')" not in lv
    assert "松开添加为 Claude 对话附件" in lv


# ---------------- 前端：「最近」里不再有 claude 条目 ----------------

def test_recent_list_drops_legacy_items_at_every_assignment():
    """存量 recent 里可能还有旧的 claude 条目：三处给 _recentList 赋值的地方都过
    _recentDropClaude；点击处理里没有 claude 分支。"""
    src = _read("web/js/term/sidebar.jsx")
    # 赋值处不算声明（let _recentList = []）
    assigns = [ln for ln in _code_lines("web/js/term/sidebar.jsx")
               if "_recentList = " in ln and not ln.strip().startswith("let ")]
    assert len(assigns) == 4, assigns
    # removeRecentItem 的 kept 来自已经过滤过的 _recentList，其余三处都显式过滤
    assert sum("_recentDropClaude(" in ln for ln in assigns) == 3, assigns
    assert "function _recentDropClaude(list)" in src
    a = src.index("function openRecentItem(it) {")
    body = src[a:src.index("\n}\n", a)]
    assert "it.type === 'claude'" not in body
    assert "connectClaude" not in body
    assert "claude: '<span class=\"claude-ico\"></span>'" not in src   # 类型图标表里的项
    assert "claude: 'Claude 会话'" not in src


# ---------------- MCP：迁到 harness 输入卡「技能」旁 ----------------

def test_mcp_button_sits_next_to_the_skill_button():
    # 输入卡的底部一行由 React 画：.jsx 是源，同名 .js 是转译产物
    foot = _read("web/js/harness/composer/foot.jsx")
    sk = foot.index('<button className="hg-chip hg-chip-ico" data-hg-skill ')
    mc = foot.index('<button className={\'hg-chip hg-chip-ico\' + (mcpUp ? \'\' : \' off\')} data-hg-mcp ')
    assert sk < mc < foot.index('<span className="hg-flex1" />', sk)
    # 窄窗口下左侧控件收进「⋯」菜单——MCP 也在里面
    assert "item('mcp', ICO.plug + ' MCP')" in foot
    main = _read("web/js/harness/main.js")
    # 全盘模块化阶段 3 起 mcpPopOpen 是 harness/mcp-pop.js 的导出，经 import 调用（不再挂 window）
    assert "import { mcpPoll, mcpPopOpen, mcpStateRefresh } from './mcp-pop.js';" in main
    # 点击是组件的事件：点开哪个弹层由 main.js 交给 composerMount 的那张表决定
    assert "mcp: (el) => mcpPopOpen(el)," in main
    assert "window.mcpPopOpen" not in main


def test_mcp_popup_renders_from_the_same_source():
    # 弹层的内容是 React 画的（pop/mcp.jsx），数据由 mcp-pop.js 拉（mcpPoll：弹层挂着时轮询；
    # mcpStateRefresh：输入卡那颗钮的状态）——两处读同一个接口
    sense = _code_lines("web/js/harness/mcp-pop.js")
    joined = "\n".join(sense)
    assert "fetch('/api/ai/mcp_info')" in joined          # 数据源没变
    assert joined.count("fetch('/api/ai/mcp_info')") == 2, '弹层与按钮状态读同一个接口'
    for fn in ("function mcpPopOpen(anchor)", "function mcpPoll(on)", "async function mcpStateRefresh()"):
        assert fn in joined, fn
    for gone in ("function mcpPopHtml()", "function refreshMcpInfo(", "setInterval("):
        assert gone not in joined, gone + ' 已退役'
    pop = _code_lines("web/js/harness/pop/mcp.jsx")
    assert any("on.mcpPoll(true)" in ln for ln in pop) and any("on.mcpPoll(false)" in ln for ln in pop), '弹层挂着才拉、卸掉就停'
    # 不再往已删的 Claude 页签的固定 DOM 里填
    for old in ("mcpStatusDot", "mcpStatusText", "mcpBackendUrl", "$('mcpTools')",
                "$('mcpCalls')", "claude-sheet-tab"):
        assert old not in joined, old
    init = _code_lines("web/js/init.js")
    assert any("setInterval(mcpStateRefresh, 30000)" in ln for ln in init)
    assert not any("refreshMcpInfo" in ln for ln in init)   # 改由弹层打开时自己拉


def test_mcp_styles_survived_the_move():
    harn = _read("web/style/harness.css")
    base = _read("web/style/base.css")
    assert ".hg-pop.mcp {" in harn
    for cls in (".mcp-sheets", ".mcp-sheet-tab", ".mcp-sheet-pane"):
        assert cls in harn, cls
    for cls in (".mcp-head", ".mcp-section", ".mcp-mono", ".mcp-tools", ".mcp-tool",
                ".mcp-calls", ".mcp-call", ".mcp-empty"):
        assert cls in base, cls
    # Claude 面板的样式整段删了；星形图标留着（顶栏按钮与 harness 欢迎页在用）
    assert ".claude-pane" not in harn and ".claude-sess" not in harn
    assert ".claude-ico {" in harn and ".claude-ico.big" in harn
    assert ".claude-sess" not in _css_rules(base)     # 无 GPU 那条规则里的会话卡也去掉了
    # 2026-12-01 对抗审计 P2：只由已删 claude.js 创建的死样式也清掉
    assert "#claudeNoteModal" not in (_css_rules(base)
                                      + _css_rules(_read("web/style/terminal.css")))
    assert ".mcp-pane" not in _css_rules(base)        # 弹层复用的是其它 .mcp-* 类


def _css_rules(text):
    """去掉 /* */ 注释后的样式文本（说明历史的注释里会提到旧类名）。"""
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)
