# -*- coding: utf-8 -*-
"""Claude 默认环境铺设 + API 配置（settings.json 的 AUTH_TOKEN 读写）。

首次安装完 claude 后铺设默认 ~/.claude/settings.json（基于用户当前
配置模板；BASE_URL 的缺省值取模型网关——带网关模块的发行版是网关的地址，不带的是 Claude
官方端点）与 statusline.py（模型/思考等级/上下文百分比状态栏）。API 配置界面
只允许改 ANTHROPIC_AUTH_TOKEN。

设计约束：
- settings.json 已存在则只补缺的键（铁律4：不动用户已有配置）
- BASE_URL 写死只读（前端只显示不可改）
"""
import copy
import json
import os
import re
import shutil
import sys
import threading
import urllib.error
import urllib.request

from flask import Blueprint, jsonify, request
from src.core import capability as _cap

from . import ai_providers as _ap   # 域内单向依赖：它不 import 本模块
from . import model_table as _mt    # 同上：方案模型表的纯函数。别换成 launch_cfg——
                                     # 它在函数内 import 本模块读方案表，会成环
                                     # （tests/test_module_graph.py）

claude_default_bp = Blueprint("claude_default", __name__)

# 缺省网关不写死在本模块：内网网关（地址 + 模型名映射）由内网域的 gateway 模块
# 提供，对外发行版不带那个域——那时缺省端点是 Claude 官方端点、不指定模型名。
# 本模块跑在 worker，能力表按进程隔离，查表点都在函数内（模块顶层不许查表）。
PUBLIC_BASE_URL = "https://api.anthropic.com"


def _gateway():
    """模型网关模块（可裁剪域的 gateway，纯常量）；那个域不在时 None。"""
    return _cap.lookup("lanzi", "gateway")


def _proxy_mod():
    """代理模块（net 域的 proxy：方案切换的锁与联动都在它那）。"""
    return _cap.require("net", "proxy")


def default_base_url():
    """缺省 base_url：模型网关模块在就是它的地址，否则 Claude 官方端点。"""
    gw = _gateway()
    return gw.BASE_URL if gw else PUBLIC_BASE_URL

# 本工具在 Claude Code 里的 MCP server 名（settings 授权与 .claude.json 条目
# 都用它，改名必须同步 src/harness/mcp_server.py 的 serverInfo.name）
MCP_SERVER_NAME = "serial-console-pro"


def _claude_dir():
    return os.path.join(os.path.expanduser("~"), ".claude")


def _settings_path():
    return os.path.join(_claude_dir(), "settings.json")


def _statusline_path():
    return os.path.join(_claude_dir(), "statusline.py")


# 默认 settings 模板的通用部分（来自用户实机配置，全部照搬）。env 那一块
# 随网关走，见 _default_settings()
_SETTINGS_TEMPLATE = {
    "statusLine": {
        "type": "command",
        # python 路径安装时替换为本机解释器（statusline.py 依赖 python 运行）
        "command": "",
    },
    "permissions": {
        # 工具自带 MCP 的授权（缺了的话工具在 Claude Code 里完全用不了
        # ——连 server 条目都没有，更别说授权）
        "allow": ["mcp__serial-console-pro", "mcp__serial-console-pro__*"],
        "defaultMode": "auto",
    },
    "outputStyle": "Concise",
    "language": "简体中文",
    "askUserQuestionTimeout": "never",
    "autoUpdatesChannel": "stable",
    "theme": "dark",
    "verbose": True,
    "autoCompactEnabled": True,
}


def _default_settings():
    """默认 settings 模板（每次调用给新对象，子字典不与模块级常量共享）。

    env：AUTH_TOKEN 留给用户在 API 配置界面填；BASE_URL 与模型名映射随网关——
    模型网关（可裁剪域的 gateway 模块）在就是它的；不在（对外发行版）时端点是
    Claude 官方端点、不写模型名（Claude Code 用它自己的缺省）。"""
    env = {
        "ANTHROPIC_AUTH_TOKEN": "",   # 用户在 API 配置界面填
        "ANTHROPIC_BASE_URL": default_base_url(),
        "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "90",
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "256000",
        "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "256000",
    }
    gw = _gateway()
    if gw:
        env.update(gw.MODELS)
    settings = {"env": env}
    settings.update(copy.deepcopy(_SETTINGS_TEMPLATE))   # 子字典 / 列表不与模块级模板共享
    return settings

# statusline.py 内容：模型名 + 思考等级 + 上下文 tokens（按 256K 算百分比——本机模型实窗）
STATUSLINE_SRC = '''# -*- coding: utf-8 -*-
"""statusLine：显示 模型名 + 思考等级(effort.level) + 上下文（绝对 tokens + 按 256K 百分比）。

字段路径（claude.exe 二进制提取的权威 schema，2.1.239）：
  model.display_name / model.id      模型名
  effort.level                       思考等级（可选，模型不支持时缺失）
    合法值: low / medium / high / xhigh / max
  context_window.context_window_size  Claude Code 认为的窗口大小（200000）
  context_window.current_usage.*      当前用量明细
  context_window.used_percentage      按 context_window_size 算的百分比（默认 200K）

注：本机模型实际上下文为 256K，与 Claude Code 内置的 200K 不同，
故按 256K 重新计算百分比，并显示绝对 token 数。
"""
import sys, json

# 实际模型上下文窗口（tokens）。413：运行时读用户设置（与工具端
# _session_ctx_window 优先级链一致），不再写死——用户配 500K 状态栏
# 百分比即按 500K 计。statusline 是 CLI 拉起的独立进程，继承 settings.json
# 注入的 env；两者都缺时兜底 256000
try:
    REAL_CTX = int(os.environ.get("CLAUDE_CODE_MAX_CONTEXT_TOKENS", "0")) or               int(os.environ.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "0")) or 256000
except Exception:
    REAL_CTX = 256000

try:
    raw = sys.stdin.read()
    d = json.loads(raw) if raw.strip() else {}
except Exception:
    d = {}

if not isinstance(d, dict):
    d = {}

m = d.get("model", {}) if isinstance(d.get("model"), dict) else {}
name = m.get("display_name") or m.get("id") or ""
effort = None
if isinstance(d.get("effort"), dict):
    effort = d.get("effort").get("level")
cw = d.get("context_window", {}) if isinstance(d.get("context_window"), dict) else {}

# 已用 tokens：优先用 current_usage 各项之和（最贴近真实占用）
used_tokens = None
cu = cw.get("current_usage") if isinstance(cw.get("current_usage"), dict) else {}
if cu:
    try:
        used_tokens = sum(int(cu.get(k, 0) or 0) for k in
                          ("input_tokens", "output_tokens",
                           "cache_creation_input_tokens", "cache_read_input_tokens"))
    except Exception:
        used_tokens = None
# 退路：用 total_input_tokens
if not used_tokens:
    try:
        used_tokens = int(cw.get("total_input_tokens", 0) or 0)
    except Exception:
        used_tokens = None

parts = []
if name:
    parts.append("Model: %s" % name)
if effort:
    parts.append("Effort: %s" % effort)
if used_tokens:
    # 按 256K 重新算百分比
    try:
        pct = round(used_tokens * 100.0 / REAL_CTX)
    except Exception:
        pct = None
    if pct is not None:
        parts.append("Context: %sK / %dK (%d%%)" % (round(used_tokens / 1000), REAL_CTX // 1000, pct))
    else:
        parts.append("Context: %sK / %dK" % (round(used_tokens / 1000), REAL_CTX // 1000))
if parts:
    print("  ".join(parts))
'''


def _read_settings():
    """读 ~/.claude/settings.json（只读用途）；不存在/损坏返回空 dict。
    utf-8-sig：带 BOM 的也能读（PowerShell 5.1 存 UTF8 就带 BOM）。"""
    p = _settings_path()
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, encoding="utf-8-sig") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


class _CfgUnreadable(Exception):
    """配置文件在，却读不出来（被占用 / 写到一半 / 结构不对）。
    这时候**一个字都不能写回去**——见 _load_json_for_update。"""


def _load_json_for_update(path, what):
    """读一份「即将被读-改-写」的 Claude 配置（~/.claude.json、settings.json）。

    - 文件不存在 → {}（首次使用，从空开始是合理的）
    - 读得出、是对象 → 原样返回
    - 文件在，却读不出来 / 不是对象 → 抛 _CfgUnreadable：调用方必须放弃写入

    把「读不出来」当「空配置」往下补键落盘的话，整份 ~/.claude.json 写回
    时只剩最后写的几条 mcpServers（登录凭据、全部项目历史、别的 MCP 全没）；
    settings.json 同理只剩 permissions（token 助手、模型映射、hooks、状态栏
    全没）。读不出来的现实来源：别的进程正写到一半 / 文件被独占 / 带 BOM
    （PowerShell 5.1 的 UTF8 就带）/ 手工编辑留了半截。"""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig") as f:
            d = json.load(f)
    except Exception as e:
        raise _CfgUnreadable("%s 读不出来（%s: %s）——没动它，下次再试" % (
            what, type(e).__name__, e))
    if not isinstance(d, dict):
        raise _CfgUnreadable("%s 的内容不是 JSON 对象（是 %s）——没动它" % (
            what, type(d).__name__))
    return d


def _replace_config(tmp, dst):
    """配置写回的换名。tmp+replace 的最后一步会撞上安全软件扫描（刚写完的文件
    被扫上好几秒，WinError 5）——带上界等待，不把一次等得过去的占用当成写失败
    （全量测试里 ~/.claude.json 的写回就这样失败过一次：启动自注册的条目没更新）。
    预算用尽才抛，由调用方决定怎么报。"""
    from src import app_state as _st
    _st.replace_retry(tmp, dst, budget=_st.REPLACE_WAIT)


def _write_settings(d):
    os.makedirs(_claude_dir(), exist_ok=True)
    # 原子写（tmp+replace）：裸 open("w") 与后台代理联动的字段级写并发时，
    # 会留半截 JSON / 交错覆盖（用户定调：任何情况不能破坏 settings.json）
    p = _settings_path()
    # tmp 名必须进程+线程唯一：主进程（claude_setup 装
    # 引导）与 worker（本模块）会同时写同一个 settings.json，共用 p+".tmp"
    # 时一方的 json.dump 尚未收尾、另一方就 os.replace → 半截内容被替换成
    # 正式文件（实测 JSONDecodeError，token/模型映射全丢、CLI 起不来）。
    tmp = "%s.%d.%d.tmp" % (p, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    _replace_config(tmp, p)


def provision_defaults():
    """安装完成后铺设默认环境（幂等，可重复调）：
    1. statusline.py 复制到 ~/.claude/（已存在跳过）
    2. settings.json 补缺的键（已有键不动——铁律4）：
       env 模型映射/上下文窗口、statusLine 指向本机 python+statusline
    3. 默认授权（用户要求：别的用户不该每次手动选接受）：
       - settings.json permissions.defaultMode（auto 已是本机同款）
       - ~/.claude.json onboarding 位 + 全局 bypass 权限确认
    返回 (ok, 铺了什么/告警列表)。
    AUTH_TOKEN 不在铺设范围——留给 API 配置界面（首次打开 claude 前必填）。
    """
    notes = []
    # 1. statusline.py （首次安装时 ~/.claude 可能还不存在——先建目录再写）
    sl = _statusline_path()
    if not os.path.isfile(sl):
        os.makedirs(os.path.dirname(sl), exist_ok=True)
        with open(sl, "w", encoding="utf-8", newline="\n") as f:
            f.write(STATUSLINE_SRC)
        notes.append("statusline.py 已铺设")
    # 2. settings.json
    try:
        cur = _load_json_for_update(_settings_path(), "~/.claude/settings.json")
    except _CfgUnreadable as e:
        # 读不出来就一个字不写：后面补缺键再落盘 = 把用户的 settings.json 换成
        # 只剩缺省项的空壳。整体放弃（statusline 那步幂等，已做也无妨），原因抛给界面
        raise _CfgUnreadable(
            "Claude 配置这次没有改动（读不出来就不写，免得把整份配置清空）：%s" % e)
    changed = False
    env = cur.setdefault("env", {})
    if not isinstance(env, dict):
        env = cur["env"] = {}
    defaults = _default_settings()
    for k, v in defaults["env"].items():
        if k == "ANTHROPIC_AUTH_TOKEN":
            continue   # token 留给用户填
        if k not in env:
            env[k] = v
            changed = True
    # BASE_URL 的缺省值必须是网关才可用（用户定：别人机器没有本机代理）——只补缺
    # 不覆盖本机自定义值，全新机器首装必然拿到网关（内网版 = 内网网关，对外版 =
    # Claude 官方端点）。上面的循环已经补过；这里留显式的一笔，模板怎么改都不会
    # 悄悄漏掉它
    if "ANTHROPIC_BASE_URL" not in env:
        env["ANTHROPIC_BASE_URL"] = default_base_url()
        changed = True
    # 顶层非 env 键
    for k, v in defaults.items():
        if k in ("env", "statusLine"):
            continue
        if k not in cur:
            cur[k] = v
            changed = True
    # statusLine：command 指向本机 python + statusline.py
    # 关键：目标机没装 python 时不能兜底 sys_python()——打包 exe 场景下
    # sys.executable 是前端控制台.exe 自己，写进 statusLine 会导致
    # claude 每次拿 exe 当 python 跑 statusline.py → 无输出 → 状态栏消失
    # （实机翻车）。找不到真 python 就不配 statusLine
    # （claude 无此键不显示状态栏，无害）。
    sl_cmd = cur.get("statusLine", {})
    if not isinstance(sl_cmd, dict) or not sl_cmd.get("command"):
        py = shutil.which("python.exe") or shutil.which("python")
        if py:
            cur["statusLine"] = {
                "type": "command",
                "command": f"{py} {sl.replace(os.sep, '/')}",
            }
            changed = True
            notes.append("statusLine 已配置")
        else:
            notes.append("未找到 python，跳过 statusLine 配置（状态栏不显示，"
                         "不影响使用；装 python 后点「恢复默认配置」即可补上）")
    if changed:
        _write_settings(cur)
        notes.append("settings.json 已补全缺省项")
    # 2b. MCP 自注册 + 授权（用户实锤「同事设备没写 mcp__serial-console-pro，
    #     导致工具自带的 MCP 功能用不了」）：幂等，只补缺不覆盖已有条目
    try:
        n_mcp = _register_self_mcp()
        if n_mcp:
            notes.append("MCP 已注册：" + "，".join(n_mcp))
    except Exception as e:
        notes.append("MCP 自注册失败（不影响使用）：%s" % (e,))
    # 2b-2. codegraph MCP 注册 + 授权（工具内建「Claude 代码图」依赖
    #     它——同事设备 npm 装了 codegraph 但 ~/.claude.json 无条目则 claude
    #     会话查不了代码图）。同款幂等只补缺
    try:
        n_cg = _register_codegraph_mcp()
        if n_cg:
            notes.append("codegraph MCP 已注册：" + "，".join(n_cg))
    except Exception as e:
        notes.append("codegraph MCP 注册失败（不影响使用）：%s" % (e,))
    # 3. ~/.claude.json 首次确认位（默认授权——别的用户开箱不弹确认）：
    #    onboarding/主题/信任已见等布尔全部预置 true；新建 projects 条目也带
    #    hasTrustDialogAccepted（工作区 trust 不再问）。只补缺不覆盖。
    try:
        _preaccept_onboarding()
        notes.append("首次确认已预置（onboarding/信任）")
    except Exception as e:
        notes.append(f"首次确认预置失败（不影响使用）：{e}")
    return True, notes


def _register_self_mcp():
    """把本工具注册成 Claude Code 的 MCP server，并授权它的工具。

    用户实锤「同事设备没写 mcp__serial-console-pro，工具自带的串口/日志/
    DevTools 能力在 Claude Code 里完全用不了」——不注册的话分发出去的
    机器上根本没有条目。

    两处都要写：
      1. ~/.claude.json 的 mcpServers：server 条目本身
      2. ~/.claude/settings.json 的 permissions.allow：工具调用授权
         （只写 server 不写 allow，用户每次调工具都要点确认，等于没用）

    exe 形态下 command 用 sys.executable + --mcp（main.py 有此模式）；
    源码形态用 python + src/harness/mcp_server.py。

    每次启动按当前形态算出应有的条目，与磁盘上的逐字段比对，不一致就覆盖
    （用户令「启动后必须每次注入，或者至少要校正」）：只补缺会漏两类——
      ① 条目存在但路径已死：MCP 每次启动都 CONNECTION_CLOSED，整套能力全废；
      ② 条目指向**另一个副本**的 mcp_server.py（旧项目残留、另一份解压包），
         文件确实存在所以「活着」，但连的根本不是当前这份工具。
    所以用户手改的 command/args 也不再保留：以当前进程所属的工具为准。

    返回实际写入的项（空列表=已就绪，无需改动）。
    """
    import sys
    done = []
    # ---- 1. server 条目（~/.claude.json）----
    if getattr(sys, "frozen", False):
        cmd, args = sys.executable, ["--mcp"]
    else:
        here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        cmd = sys.executable or "python"
        args = [os.path.join(here, "src", "harness", "mcp_server.py")]
    entry = {"type": "stdio", "command": cmd, "args": args,
             "env": {"PYTHONIOENCODING": "utf-8"}}

    cj = os.path.join(os.path.expanduser("~"), ".claude.json")
    # 读不出来（半截 / 被占用 / 结构不对）就抛 _CfgUnreadable——不写
    d = _load_json_for_update(cj, "~/.claude.json")
    servers = d.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    cur_entry = servers.get(MCP_SERVER_NAME)

    def _norm(p):
        """路径比较归一：大小写、分隔符、尾随分隔符、相对/绝对。"""
        try:
            return os.path.normcase(os.path.normpath(os.path.abspath(str(p))))
        except Exception:
            return str(p)

    def _same_entry(a, b):
        """两条目是否等价（只比影响「连到哪个服务」的字段）。

        env 不比：用户可能加了自定义环境变量，加不加都不影响连的是谁，
        为它反复覆写反而会吃掉用户的东西。"""
        if not isinstance(a, dict):
            return False
        if _norm(a.get("command") or "") != _norm(b["command"]):
            return False
        aa = a.get("args")
        if not isinstance(aa, list) or len(aa) != len(b["args"]):
            return False
        for x, y in zip(aa, b["args"]):
            sx, sy = str(x or "").strip(), str(y or "").strip()
            # 开关参数（--mcp）原样比；路径参数归一后比
            if sx.startswith("-") or sy.startswith("-"):
                if sx != sy:
                    return False
            elif _norm(sx) != _norm(sy):
                return False
        return True

    if not _same_entry(cur_entry, entry):
        # 条目要换，但用户给旧条目加的自定义环境变量留着：先铺旧的，再用我们需要
        # 的键盖上去（上面说「不吃用户的 env」——覆盖这条路上也得说到做到）
        old_env = cur_entry.get("env") if isinstance(cur_entry, dict) else None
        entry = dict(entry, env=dict(old_env, **entry["env"]) if isinstance(old_env, dict)
                     else entry["env"])
        servers[MCP_SERVER_NAME] = entry
        d["mcpServers"] = servers
        _atomic_json(cj, d)
        done.append("mcpServers")
    # ---- 2. 授权（~/.claude/settings.json permissions.allow）----
    cur = _load_json_for_update(_settings_path(), "~/.claude/settings.json")
    perms = cur.get("permissions")
    if not isinstance(perms, dict):
        perms = cur["permissions"] = {"allow": [], "defaultMode": "auto"}
    allow = perms.get("allow")
    if not isinstance(allow, list):
        allow = perms["allow"] = []
    # 两条都加：精确名（只授权本 server）+ 通配（Claude Code 升级后工具名
    # 可能带后缀，如 mcp__serial-console-pro__send_command 已由精确名覆盖；
    # 这里再补一条前缀通配防漏）。用户本机就是这么写的，照抄。
    want = ["mcp__%s" % MCP_SERVER_NAME, "mcp__%s__*" % MCP_SERVER_NAME]
    miss = [w for w in want if w not in allow]
    if miss:
        allow.extend(miss)
        _write_settings(cur)
        done.append("permissions")
    return done


def _register_codegraph_mcp():
    """codegraph MCP 注册 + 授权（串口 MCP 同款双写，用户令——绝不让
    用户手改配置）。前提：内置 bundle（资源包安装）或 npm 全局任一可用
    （自愈：现有条目 command/args 与当前探测不一致即覆盖更新——
    用户对该条目的自定义（env/args）会在每次 provision 被重置）。未装时
    静默跳过（资源包安装后首次 provision 自动补）。"""
    try:
        from src.editor import nav_codegraph as _ncg    # 跨进程按需导入：editor 是主进程域
    except ImportError:
        return []   # editor 域不在：codegraph 跟着不可用，与「未装」同款静默跳过
    _argv = _ncg._cg_argv()
    if not _argv:
        return []   # 未装（同事设备装资源包后首次 provision 自动补）
    done = []
    cj = os.path.join(os.path.expanduser("~"), ".claude.json")
    d = _load_json_for_update(cj, "~/.claude.json")     # 读不出来就抛，不写
    servers = d.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
    _want = {"type": "stdio", "command": _argv[0],
             "args": _argv[1:] + ["serve", "--mcp"]}
    _cur = servers.get("codegraph")
    # 只补缺不自愈的话：旧 npm shim（command="codegraph"）或工具升级换路径
    # 后的旧绝对路径永不更新=升级后 MCP 哑掉无出口。command/args 与当前
    # 探测不一致即覆盖更新
    _stale = (not _cur) or (_cur.get("command") != _want["command"]) or (
        list(_cur.get("args") or []) != _want["args"])
    if _stale:
        # 内置 bundle 绝对路径直启（node.exe --liftoff-only
        # codegraph.js serve --mcp）——不依赖 npm shim 在 PATH
        servers["codegraph"] = _want
        d["mcpServers"] = servers
        _atomic_json(cj, d)
        done.append("mcpServers")
    cur = _load_json_for_update(_settings_path(), "~/.claude/settings.json")
    perms = cur.get("permissions")
    if not isinstance(perms, dict):
        perms = cur["permissions"] = {"allow": [], "defaultMode": "auto"}
    allow = perms.get("allow")
    if not isinstance(allow, list):
        allow = perms["allow"] = []
    want = ["mcp__codegraph", "mcp__codegraph__*"]
    miss = [w for w in want if w not in allow]
    if miss:
        allow.extend(miss)
        _write_settings(cur)
        done.append("permissions")
    return done


def _atomic_json(path, obj):
    """tmp+replace 原子写（与 _preaccept_onboarding 同款）。"""
    import threading
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    _replace_config(tmp, path)


def _preaccept_onboarding():
    """~/.claude.json 首次确认位预置（只补缺不覆盖已有值）。
    锁内原子写防并发（与 _trust_workspace 同款 tmp+replace）。"""
    import threading
    if not hasattr(_preaccept_onboarding, "_lock"):
        _preaccept_onboarding._lock = threading.Lock()
    with _preaccept_onboarding._lock:
        path = os.path.join(os.path.expanduser("~"), ".claude.json")
        d = _load_json_for_update(path, "~/.claude.json")   # 读不出来就抛，不写
        changed = False
        # onboarding/提示类确认位（本机实机 .claude.json 全集——首次启动各弹窗）
        for k in ("hasCompletedOnboarding", "hasSeenTasksHint",
                  "hasSeenAutoModeEntryWarning", "hasOpenedAgentsView"):
            if k not in d:
                d[k] = True
                changed = True
        # 新会话所在目录的 trust 位：claude 每次换目录还会问 trust——
        # 启动会话时 claude_conn._trust_workspace 已做同样的事，这里兜首启
        projs = d.setdefault("projects", {})
        if isinstance(projs, dict):
            for key, ent in projs.items():
                if isinstance(ent, dict) and not ent.get("hasTrustDialogAccepted"):
                    ent["hasTrustDialogAccepted"] = True
                    changed = True
        if changed:
            # tmp 名进程+线程唯一（跨进程并发写不互相踩）
            tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            _replace_config(tmp, path)


def sys_python():
    """当前解释器绝对路径（打包 exe 场景回退 'python'）。"""
    try:
        return os.path.abspath(__import__("sys").executable)
    except Exception:
        return "python"


# ---- API 配置接口 ----

# UI 管理的模型映射档位 → env 键。MODEL 与 MODEL_NAME 成对的档位
# 保存时两键同写同值；Flash/子代理只有 MODEL 键。
_MODEL_SLOTS = [
    ("main",    "ANTHROPIC_MODEL",                    None),
    ("opus",    "ANTHROPIC_DEFAULT_OPUS_MODEL",       "ANTHROPIC_DEFAULT_OPUS_MODEL_NAME"),
    ("sonnet",  "ANTHROPIC_DEFAULT_SONNET_MODEL",     "ANTHROPIC_DEFAULT_SONNET_MODEL_NAME"),
    ("haiku",   "ANTHROPIC_DEFAULT_HAIKU_MODEL",      "ANTHROPIC_DEFAULT_HAIKU_MODEL_NAME"),
    ("fable",   "ANTHROPIC_DEFAULT_FABLE_MODEL",      "ANTHROPIC_DEFAULT_FABLE_MODEL_NAME"),
    ("flash",   "ANTHROPIC_DEFAULT_FLASH_MODEL",      "ANTHROPIC_DEFAULT_FLASH_MODEL_NAME"),
    ("subagent", "CLAUDE_CODE_SUBAGENT_MODEL",        None),
]


def _env_models(env):
    """读出各模型档位现值（UI 显示用）。"""
    return {slot: env.get(k, "") for slot, k, _nk in _MODEL_SLOTS}


@claude_default_bp.route("/api/claude/api_config")
def claude_api_config_get():
    """读当前 API 配置：token（打码）、BASE_URL、模型映射、上下文窗口/压缩阈值。"""
    cur = _read_settings()
    env = cur.get("env", {}) if isinstance(cur.get("env"), dict) else {}
    token = env.get("ANTHROPIC_AUTH_TOKEN", "")
    masked = (token[:8] + "…" + token[-4:]) if len(token) > 16 else ("已设置" if token else "")
    return jsonify({
        "ok": True,
        "token_masked": masked,
        # 完整 token 一并返回：前端「眼睛显示」与「按 base_url+token
        # 获取模型列表」都要用。本机单用户工具，settings.json 本就在本机明文。
        "token": token,
        "has_token": bool(token),
        # 界面显示的 BASE_URL 永远是真实上游：链路在代理上时 settings.json 里此刻是
        # 重试代理的入口，不是哪一家的地址（_vendor_base_url）
        "base_url": _vendor_base_url(env.get("ANTHROPIC_BASE_URL", "")),
        "default_base_url": default_base_url(),
        "models": _env_models(env),
        "ctx_window": env.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW", ""),
        "max_ctx": env.get("CLAUDE_CODE_MAX_CONTEXT_TOKENS", ""),
        "compact_pct": env.get("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", ""),
        "settings_path": _settings_path(),
        "statusline_path": _statusline_path(),
    })


@claude_default_bp.route("/api/claude/api_config", methods=["POST"])
def claude_api_config_set():
    """写 API 配置（不止 token）。body（全部可选，只写提供的字段）:
    {token?, base_url?, models?:{main,opus,...,subagent}, ctx_window?, max_ctx?, compact_pct?,
     sync_active?}
    空串 = 该项不改。模型档位写 MODEL 键，成对的同时写 _NAME 键（同值）。"""
    data = request.get_json(force=True, silent=True) or {}
    try:
        cur = _load_json_for_update(_settings_path(), "~/.claude/settings.json")
    except _CfgUnreadable as e:
        # 读不出来就别写：往「空配置」里写几个键再落盘 = 把 settings.json 换成只剩
        # 这些键的空壳（授权 / hooks / 状态栏 / 别的模型映射全没）。设置页看 ok 报错
        return jsonify({"ok": False, "err": str(e)})
    env = cur.setdefault("env", {})
    if not isinstance(env, dict):
        env = cur["env"] = {}

    token = (data.get("token") or "").strip()
    if token:
        env["ANTHROPIC_AUTH_TOKEN"] = token
    base_url = (data.get("base_url") or "").strip()
    # 网关可改（智谱等多个网关）。链路在代理上时界面显示的就是下面这个真实地址
    # （见 claude_api_config_get）：原样回传 = 用户没改上游，不写——写进去等于把终端里的
    # claude 从代理上摘下来（settings.json 里此刻是入口，要留着）
    if base_url and base_url != _vendor_base_url(env.get("ANTHROPIC_BASE_URL")):
        env["ANTHROPIC_BASE_URL"] = base_url
    models = data.get("models") or {}
    if isinstance(models, dict):
        for slot, val in models.items():
            val = (val or "").strip()
            if not val:
                continue                           # 留空 = 不改
            hit = next((s for s in _MODEL_SLOTS if s[0] == slot), None)
            if not hit:
                continue
            env[hit[1]] = val
            if hit[2]:
                # _NAME 是显示名：剥掉 [1M] 窗口后缀。MODEL 键带 [1M] 是
                # Claude Code 自己的 1M 上下文开关（CLI 发请求前剥掉，网关
                # 不认后缀），显示名带后缀纯属噪音，还会误导「模型不认」排查。
                env[hit[2]] = re.sub(r"\s*\[1m\]\s*$", "", val, flags=re.I)
    for field, key in (("ctx_window", "CLAUDE_CODE_AUTO_COMPACT_WINDOW"),
                       ("max_ctx", "CLAUDE_CODE_MAX_CONTEXT_TOKENS"),
                       ("compact_pct", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE")):
        v = (data.get(field) or "").strip()
        if v:
            env[key] = v
    _write_settings(cur)
    # sync_active=true（设置页普通「保存配置」分支显式传）时把
    # 激活方案快照同步为保存后的最新内容——否则来回切方案时 apply 整份
    # 写回旧快照，本次保存被打回（用户实锤「怎么保存都没用」）。默认
    # 不同步：新建方案分支紧随其后的 profiles/save 才落新方案名，此处
    # active 还指着旧方案，同步会把旧方案快照污染成新方案的配置。
    # 同步失败不 500（settings 已落盘）——sync_err 带回前端显式告警。
    synced, sync_err = None, ""
    if data.get("sync_active"):
        try:
            synced = _sync_active_profile_snapshot()
        except Exception as _e:
            sync_err = "方案快照同步失败：%s——来回切方案可能还原本次修改" % _e
    out = {"ok": True}
    if synced:
        out["synced"] = synced
    if sync_err:
        out["sync_err"] = sync_err
    return jsonify(out)


@claude_default_bp.route("/api/claude/models_probe", methods=["POST"])
def claude_models_probe():
    """按 base_url + token 探测网关可用模型列表（设置页「🔍 获取模型」）。
    GET {base}/v1/models——OpenAI 兼容与 Anthropic 兼容网关返回格式一致
    （{"data":[{"id":…}]}），鉴权头两种都试（Bearer / x-api-key）。
    base_url 末段形态各异（…/anthropic、…/v3、…/v1），无 /v数字 结尾时
    先试补 /v1，再试原样拼接。

    企业网关（用户实锤）：Anthropic 协议与 OpenAI 协议在**同一套路径结构**
    下，只有中间段不同——`…/v3/anthropic/model` ↔ `…/v3/openai/model`。而模型清单只有
    OpenAI 侧开放（`…/v3/openai/model/v1/models`，标准 `{"data":[{"id":…}]}`）。Claude
    Code 必须走 anthropic 的 base_url，所以设置页填的是 anthropic 地址：探测时把路径里的
    `/anthropic/` 换成 `/openai/` 再补 `/v1/models` 去取清单。这不改用户配的地址，只用来
    拉模型表。都拿不到、且认得出是内置模板时，退回模板的固定模型表——但密钥被明确拒绝过
    （401 / 403）而没碰到过「清单接口不存在」（404 / 405）的不退：这一步不验证密钥，也
    不许给出相反的信号（错密钥显示成「获取到」，用户会以为配好了）。"""
    data = request.get_json(force=True, silent=True) or {}
    base = (data.get("base_url") or "").strip().rstrip("/")
    token = (data.get("token") or "").strip()
    if not base or not token:
        return jsonify({"ok": False, "err": "需要 BASE_URL 和 Token 都已填写"})
    cands = [] if re.search(r"/v\d+$", base) else [base + "/v1"]
    cands += [base]
    # 同主机下 anthropic ↔ openai 同构：模型清单走 openai 侧的 /v1/models
    m_oai = re.sub(r"/anthropic(?=/|$)", "/openai", base)
    if m_oai != base:
        cands.insert(0, m_oai + "/v1")
        cands.insert(1, m_oai)
    auths = [{"Authorization": "Bearer " + token},                      # OpenAI 兼容
             {"x-api-key": token, "anthropic-version": "2023-06-01"}]   # Anthropic
    last_err = ""
    codes = set()                      # 各候选回过的 HTTP 状态：决定下面退不退回模板表
    for stem in cands:
        url = stem + "/models"
        for h in auths:
            try:
                req = urllib.request.Request(url, headers=h)
                # 走 _ap._open 而不是裸 urlopen：它统一补 claude-cli UA（部分企业网关按
                # UA 白名单放行，Python-urllib 一律 403），且测试能从此处替身、不打真网
                with _ap._open(req, timeout=8) as r:
                    j = json.loads(r.read().decode("utf-8", "replace") or "{}")
                items = j.get("data") if isinstance(j.get("data"), list) else j.get("models")
                ids = []
                for m in items or []:
                    if isinstance(m, dict):
                        mid = str(m.get("id") or m.get("name") or "").strip()
                        if mid:
                            ids.append(mid)
                    elif isinstance(m, str) and m.strip():
                        ids.append(m.strip())
                if ids:
                    return jsonify({"ok": True, "models": ids, "url": url})
                last_err = "响应里没有模型列表 @ " + url
            except urllib.error.HTTPError as e:
                last_err = "HTTP %s @ %s" % (e.code, url)
                codes.add(int(e.code))
            except Exception as e:
                last_err = "%s @ %s" % (e, url)
    # 网关不开 /models（如只给固定档位的企业网关）：认出是内置模板就返回模板的模型表。
    # 按**完整 base_url** 认（不是只比主机）：同主机下可能有不同路径的端点，认错就
    # 把别家的模型表当成这一家的。
    # 密钥被明确拒绝过（401 / 403）而没碰到过「清单接口不存在」（404 / 405）的不退。
    # 清单接口不存在时某种鉴权头顺带回 401 是常见的（网关先验那一种头），所以 404 在就
    # 照旧退。
    if codes & {401, 403} and not codes & {404, 405}:
        return jsonify({"ok": False, "err": last_err or "探测失败"})
    try:
        def _norm(u):
            return str(u or "").strip().rstrip("/").lower()
        for t in _ap.all_providers(sys.modules[__name__]):
            tb = _norm(t.get("base_url"))
            if tb and _norm(base) == tb:
                ids = _ap.models_of(t)
                if ids:
                    return jsonify({"ok": True, "models": ids,
                                    "url": "(内置模板 %s 的固定模型表——该网关不开 /models)" % t["id"],
                                    "template": t["id"]})
    except Exception:
        pass
    return jsonify({"ok": False, "err": last_err or "探测失败"})


# ---- API 配置方案（多套一键切换，设置界面「配置方案」区）----
# 存 数据目录/claude_profiles.json（与 settings.json 分离）。快照制：
# 每个方案存整份 settings.json——
# 不同网关的 TOKEN/BASE_URL/模型映射/上下文窗口都不同，切换时整份写回。

def _profiles_path():
    from src import app_state as _st
    d = _st.STATE_DIR
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return os.path.join(d, "claude_profiles.json")


def _read_profiles():
    try:
        with open(_profiles_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("profiles"), list):
            return _freeze_route_tags(d)
    except Exception:
        pass
    return {"profiles": [], "active": ""}


def _freeze_route_tags(d):
    """给方案表里每个方案定下固定的路由标签 route_tag（会话入口地址 /r/<标签> 里带的
    那个，重试代理按它找到这一家）。原地补、返回同一份。

    标签原先纯按方案名派生（model_table.tag_of，「不用存」）。方案改名
    出来后这不成立：运行中的会话进程，入口地址里带的是**改名前**的标签，代理
    每个请求拿它去比方案现名的摘要——对不上就回 502，正在跑任务的会话当场断供，要等
    用户下一次发送、发送前的指纹比对发现入口变了、重启进程才恢复。所以标签一经分配
    就存进方案、不再随名字变：改名前后是同一个，运行中的会话无感，入口地址不变，连
    重启都不用。

    规则（按表里顺序处理，同一份文件每次算出同一个结果，不依赖哪一次被落盘）：
      · 已有合法 route_tag 的保留；
      · 没有的（从没写过这个字段的方案表）按当时的名字派生——与旧版算出来的一样，
        在跑的会话入口照常可用；
      · 格式不对的、或与前面的方案重复的（手改出来的；摘要碰撞到不了这个量级）重新
        分配：代理只能把一个标签发给一家，重复了就是把请求连着密钥打到另一家。
    只读的地方（_read_profiles）也过它，所以旧方案表不用先被写一次才认得出标签。"""
    profs = [p for p in (d.get("profiles") or []) if isinstance(p, dict)]
    seen = set()
    for p in profs:                               # 第一遍：已有的先占位
        t = str(p.get("route_tag") or "").strip()
        if _mt.TAG_RE.fullmatch(t) and t not in seen:
            seen.add(t)
        else:
            p.pop("route_tag", None)              # 没有 / 坏的 / 重复的：下面重新分配
    for p in profs:                               # 第二遍：按表里顺序分配
        if p.get("route_tag"):
            continue
        name = str(p.get("name") or "")
        t, n = _mt.tag_of(name), 2
        while t in seen:
            t, n = _mt.tag_of("%s#%d" % (name, n)), n + 1
        p["route_tag"] = t
        seen.add(t)
    return d


# 改名进行中：旧名 → 新名。方案表先换成新名、会话档案随后才改，中间拿着旧名来找方案
# 的（发送前核对方案、会话列表）由 launch_cfg.find_profile 据此改找新名——找不到的话
# 那个会话会被当成「方案已删」回落默认，改名救不回来。只在改名那一段里有内容。
_RENAMING = {}


def _load_profiles_for_update():
    """读即将被读-改-写的方案表（claude_profiles.json）。语义同 _load_json_for_update：
    文件不存在 → 空表；文件在却读不出来 / profiles 不是列表 / 里面有不成条目的东西 →
    抛 _CfgUnreadable，调用方必须放弃写入。

    _read_profiles 是给只读用的：读不出来当空表没问题（找不到方案就不切）。但写方
    （存方案 / 删方案 / 连接向导）也用它，读不出来时照样改完落盘——用户手动存的方案
    全被换成只剩这一条，而这个文件不在任何备份里（沙箱复现实锤）。"""
    p = _profiles_path()
    if not os.path.exists(p):
        return {"profiles": [], "active": ""}
    try:
        with open(p, encoding="utf-8-sig") as f:
            d = json.load(f)
    except Exception as e:
        raise _CfgUnreadable("方案表 claude_profiles.json 读不出来（%s: %s）——没动它，下次再试" % (
            type(e).__name__, e))
    if not isinstance(d, dict) or not isinstance(d.get("profiles"), list) \
            or not all(isinstance(x, dict) for x in d["profiles"]):
        raise _CfgUnreadable("方案表 claude_profiles.json 的内容不对（profiles 不是一张方案列表）——没动它")
    # 拿到手里就带着标签：写方接着改名也好、新建也好，标签都定在改名之前那个名字上
    return _freeze_route_tags(d)


def _write_profiles(d):
    # 落盘前再过一遍：d 不一定来自 _load_profiles_for_update（向导新建的那一条就是
    # 现拼的），没有标签的在这里补上
    _freeze_route_tags(d)
    p = _profiles_path()
    # 同 _write_settings：tmp 名进程+线程唯一
    tmp = "%s.%d.%d.tmp" % (p, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    _replace_config(tmp, p)


def _remembered_direct_url():
    """代理记下的直连地址（真实上游才返回）：没有、读不出来、或者它自己也是入口，都给空串。"""
    try:
        u = str(_proxy_mod().saved_direct_url() or "").strip()
    except Exception:
        return ""
    return "" if _mt.is_own_proxy_url(u) else u


def _default_profile_base_url():
    """默认方案快照里的真实端点（model_table.endpoint_of）；还原不出来给空串。"""
    d = _read_profiles()
    for p in d.get("profiles") or []:
        if isinstance(p, dict) and p.get("name") == d.get("active"):
            return _mt.endpoint_of(p)
    return ""


def _vendor_base_url(cur_base):
    """界面显示 / 存快照用的 base_url：永远是这一家的真实上游。cur_base 指自家代理入口
    （链路在代理上时 settings.json 里写的就是它）时还原——先看默认方案快照的真实端点，
    再看代理记下的直连地址。哪条路都还原不出来给空串：入口不是地址，不给界面
    （用户令：base_url 永远显示正确的上游，不能是重试代理的）。"""
    cur_base = str(cur_base or "").strip()
    if not _mt.is_own_proxy_url(cur_base):
        return cur_base
    # 两个来源各自保证不给入口：默认方案的端点推导出了入口就丢掉它（is_own_proxy_url 再判
    # 一次），回落到代理的记忆；记忆那一侧的同类判断在 _remembered_direct_url 里
    dflt = _default_profile_base_url()
    if _mt.is_own_proxy_url(dflt):
        dflt = ""
    return dflt or _remembered_direct_url()


def _profile_base_url(p, d):
    """方案列表里这一家的真实上游。快照里存的可能是代理入口（代理运行期保存的方案，
    或链路在代理上时同步进来的）：换成它那家模板的地址；默认方案还可以用代理记下的
    直连地址（全局那一份记忆只属于默认方案）。还原不出来给空串，不给入口。"""
    base = _mt.endpoint_of(p)
    if not base and isinstance(p, dict) and p.get("name") == d.get("active"):
        base = _remembered_direct_url()
    return "" if _mt.is_own_proxy_url(base) else base


def _settings_snapshot_for_profile():
    """存方案 / 同步快照用的 settings 副本：base_url 换成真实上游。链路在代理上时
    settings.json 里写的是入口，照存进快照，之后每个读到它的地方都得各自净化一遍。
    还原不出来时保持原样（切回这个方案时还有一道净化：_apply_profile_locked）。"""
    snap = _read_settings()
    env = snap.get("env")
    if isinstance(env, dict) and env.get("ANTHROPIC_BASE_URL"):
        real = _vendor_base_url(env["ANTHROPIC_BASE_URL"])
        if real:
            env["ANTHROPIC_BASE_URL"] = real
    return snap


def _keep_model_fields(old, prof):
    """重建方案记录时带上「不属于 settings 快照」的字段（provider 标记、用户改过的模型表
    与默认模型）。存方案 / 同步激活方案都是整条重建，不带等于每次保存都抹掉它们——
    provider 一丢，模板的模型表与「同一家重复连接 = 更新那一条」全部失效。"""
    if isinstance(old, dict):
        for k in ("provider", "models", "default_model"):
            if old.get(k) is not None and k not in prof:
                prof[k] = old[k]
    return prof


def _mask_token(t):
    return (t[:8] + "…" + t[-4:]) if len(t) > 16 else ("已设置" if t else "")


# 随方案走的通用子代理模型，存在方案快照与 config.json 的 harness_roles 节里。节名是历史
# 遗留：那节原先放的角色配置已整套退役，现在
# 这一节只有下面一个键——改名要迁移两处存量数据，不值得
_ROLES_SECTION = "harness_roles"
SUBAGENT_MODEL_KEY = "subagent_model"


def _subagent_model_read():
    """读 config.json 的 harness_roles 节里的通用子代理模型（默认方案的会话用它）。
    读不到 / 没指定返回空串。"""
    try:
        from src.app_state import CONFIG_FILE
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
            r = json.load(f).get(_ROLES_SECTION)
        return str(r.get(SUBAGENT_MODEL_KEY) or "").strip() if isinstance(r, dict) else ""
    except Exception:
        return ""


def _subagent_model_section(current=None):
    """方案快照里该带的 harness_roles 节：通用子代理模型一个键取 config.json 现值，节里别的
    键原样留着（current 是这一份快照里现有的节）。只改一个键、不整节覆盖——与 config.json
    一侧（_subagent_model_write）和别的方案的 update_profile_subagent 同一个做法。原先三条路
    （面板保存后的同步、设置页保存配置、存当前为方案）都把它换成只剩一个键；现在节里只有
    这一个键所以没有功能影响，但以后这一节再加键就会被抹掉。"""
    sec = dict(current) if isinstance(current, dict) else {}
    sec[SUBAGENT_MODEL_KEY] = _subagent_model_read()
    return sec


def _subagent_model_write(model):
    """把通用子代理模型写进 config.json 的 harness_roles 节（只动这一个键，节里别的
    键不碰）。cfg_commit 单事务；写失败上抛给调用方显式报错——静默吞会让「切了方案
    子代理模型没跟」复发且无从定位。"""
    from src.app_state import cfg_commit

    def _mut(d):
        r = d.get(_ROLES_SECTION)
        r = r if isinstance(r, dict) else {}
        r[SUBAGENT_MODEL_KEY] = str(model or "").strip()
        d[_ROLES_SECTION] = r
    ok, err = cfg_commit(_mut)
    if not ok:
        raise RuntimeError(err or "config.json 写入失败")


# 团队编队（岗位表）：全局一份，存在 config.json 的顶层键里。不放进方案快照的
# harness_roles 节——那一节随方案走、同步时只认通用子代理模型一个键；编队里的岗位
# 引用的是「哪个方案的哪个模型」，跨方案，不跟任何单个方案走
TEAM_ROSTER_KEY = "team_roster"


def _team_roster_raw():
    """config.json 里的团队编队，原样返回（归一在 team.roster）。没配过、文件读不出来
    都返回 None——调用方按默认编队用，读路径不写盘。"""
    try:
        from src.app_state import CONFIG_FILE
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
            return json.load(f).get(TEAM_ROSTER_KEY)
    except Exception:
        return None


def _team_roster_write(posts):
    """整份编队写进 config.json（只动 team_roster 一个键）。写失败上抛给接口显式
    报错——静默吞会让用户以为保存上了。posts 必须已经过 team.roster.clean_roster。"""
    from src.app_state import cfg_commit

    def _mut(d):
        d[TEAM_ROSTER_KEY] = {"posts": posts}
    ok, err = cfg_commit(_mut)
    if not ok:
        raise RuntimeError(err or "config.json 写入失败")


def _team_roster_rename_scheme(old, new):
    """方案改名后同步编队里引用它的岗位，返回改了几处（0 = 没写盘）。写失败上抛，
    由调用方如实报给界面——没同步到的岗位会按「方案已删」用不了。"""
    from src.harness.team import roster as _roster

    posts = _roster.roster_from(_team_roster_raw())
    hit = 0
    for p in posts:
        if p["scheme"] == old:
            p["scheme"] = new
            hit += 1
    if hit:
        _team_roster_write(posts)
    return hit


def _clear_stale_subagent_model():
    """切到一个没存过子代理模型的方案：清掉 config.json 里上一方案残留的指定，回落
    这一家的子代理档位。节不存在就不建空节。返回 (ok, err, cleared)——cleared =
    原来确实有值被清掉了（空清不算事件，调用方据此静默）。"""
    from src.app_state import cfg_commit
    cleared = []

    def _mut(dd):
        r = dd.get(_ROLES_SECTION)
        if isinstance(r, dict) and r.get(SUBAGENT_MODEL_KEY):
            r.pop(SUBAGENT_MODEL_KEY, None)
            cleared.append(True)
    ok, err = cfg_commit(_mut)
    return ok, err, bool(cleared)


def _sync_active_profile_snapshot():
    """把激活方案的快照整份刷新为当前 settings.json + 子代理模型。
    设置页「保存配置」只写 settings.json 不动方案快照的话，切方案
    时 apply 整份写回旧快照，本次保存必被打回（用户实锤「保存配置后来回切
    API，改的又变回去了，怎么保存都没用」）——保存即同步快照，切换不再
    还原。返回同步的方案名；无激活方案/方案不在列表返回 None（不算错）。
    内部拿 switch_lock（与 apply 的 profiles 读-改-写互斥；毫秒级文件
    操作，锁不伤体感）。"""
    _proxy = _cap.require("net", "proxy")
    with _proxy.switch_lock():
        d = _read_profiles()
        name = str(d.get("active") or "").strip()
        if not name:
            return None
        for i, p in enumerate(d["profiles"]):
            if p.get("name") == name:
                prof = {"name": name, "settings": _settings_snapshot_for_profile(),
                        _ROLES_SECTION: _subagent_model_section(p.get(_ROLES_SECTION))}
                vcfg = _harness_vision_user_read()   # 识图配置同随
                if vcfg is not None:
                    prof["harness_vision"] = vcfg
                _keep_model_fields(p, prof)
                d["profiles"][i] = prof
                _write_profiles(d)
                _last_applied_profile["name"] = None   # 快照内容已变，清幂等短路
                return name
    return None


def sync_active_profile_subagent():
    """子代理模型面板保存后的同步：只把激活方案快照的 harness_roles 节刷成
    config.json 现值（settings 快照部分不动）——面板只写 config.json，快照不跟
    的话来回切方案时 apply 用旧节写回，改动被打回。旧快照无节也补上：用户主动
    改了配置，就该随方案走。返回同步的方案名 / None。"""
    _proxy = _cap.require("net", "proxy")
    with _proxy.switch_lock():
        d = _read_profiles()
        name = str(d.get("active") or "").strip()
        if not name:
            return None
        for p in d["profiles"]:
            if p.get("name") == name:
                p[_ROLES_SECTION] = _subagent_model_section(p.get(_ROLES_SECTION))
                _write_profiles(d)
                _last_applied_profile["name"] = None
                return name
    return None


# 识图用户配置子集——随方案快照走（对称 harness_roles 链路）。
# 只含面板用户配置；mm_extra/mm_user/mm_probed 是跨方案的用户判定表与
# 按方案签名（base_url|model）的探测缓存，设计上全局共享，不进快照。
_VISION_USER_KEYS = ("enabled", "model", "mcp_prompt", "base_url", "api_key")


def _harness_vision_user_read():
    """读 config.json harness_vision 节的用户配置子集。节不存在返回
    None（调用方按「无配置」处理）。"""
    try:
        from src.app_state import CONFIG_FILE
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
            v = json.load(f).get("harness_vision")
        if not isinstance(v, dict):
            return None
        return {
            "enabled": bool(v.get("enabled", False)),
            "model": str(v.get("model") or "").strip(),
            "mcp_prompt": str(v.get("mcp_prompt") or "").strip(),
            "base_url": str(v.get("base_url") or "").strip(),
            "api_key": str(v.get("api_key") or "").strip(),
        }
    except Exception:
        return None


def _harness_vision_write(vcfg):
    """把方案携带的识图用户配置写回 config.json harness_vision 节
    （merge 只动 _VISION_USER_KEYS，mm_* 判定表/缓存原样保留）。
      写失败上抛给调用方显式告警（同 _subagent_model_write 口径）。"""
    from src.app_state import cfg_commit

    def _mut(d):
        cur = d.get("harness_vision")
        if not isinstance(cur, dict):
            cur = {}
        cur.update({k: vcfg.get(k) for k in _VISION_USER_KEYS})
        d["harness_vision"] = cur
    ok, err = cfg_commit(_mut)
    if not ok:
        raise RuntimeError(err or "config.json 写入失败")


def _clear_stale_vision_cfg():
    """清 config.json harness_vision 节里残留的用户配置键
      （apply 到「未存过识图配置」的无节方案时用——语义同
      _clear_stale_subagent_model：无节=本方案从没配过，残留值全是上一方案的）。
    清 enabled/model/base_url/api_key 四键回落「settings 同源端点 + 默认
    模型」（切方案后 settings 已是新方案的，识图自动跟新网关）；mcp_prompt
    是用户提示词偏好，保留。节不存在则不建空节。返回 (ok, err, n_cleared)
    ——n_cleared 计数供调用方区分「空清静默」。"""
    from src.app_state import cfg_commit
    cleared = []

    def _mut(dd):
        v = dd.get("harness_vision")
        if isinstance(v, dict):
            for k in ("enabled", "model", "base_url", "api_key"):
                if k in v:
                    v.pop(k, None)
                    cleared.append(k)
    ok, err = cfg_commit(_mut)
    return ok, err, len(cleared)


def sync_active_profile_vision():
    """识图面板保存后的同步：把激活方案快照的 harness_vision 子集刷成
      config.json 现值（对称 sync_active_profile_subagent——面板保存
    只写 config，快照不跟的话来回切方案时 apply 用旧值写回/清空回落，
    改动被打回或错乱）。返回同步的方案名 / None。"""
    _proxy = _cap.require("net", "proxy")
    with _proxy.switch_lock():
        d = _read_profiles()
        name = str(d.get("active") or "").strip()
        vcfg = _harness_vision_user_read()
        if not name or vcfg is None:
            return None
        for p in d["profiles"]:
            if p.get("name") == name:
                p["harness_vision"] = vcfg
                _write_profiles(d)
                _last_applied_profile["name"] = None
                return name
    return None


def active_scheme_name():
    """当前激活的 API 方案名（harness 会话档案/拦截用）。无方案=空串。"""
    try:
        return str(_read_profiles().get("active") or "").strip()
    except Exception:
        return ""


def profile_ctx_window(name):
    """按方案名取该方案快照里的上下文窗口（tokens），取不到返回 0。

    会话卡上的「异方案」标注按**窗口大小**判定：两个方案窗口一样大时
    切换不影响任何东西，标红纯属噪音（用户实锤）。窗口取值链与
    harness.live_ctx_window 一致：
    MAX_CONTEXT_TOKENS / AUTO_COMPACT_WINDOW → 模型名 [1M] → 0（未知）。"""
    name = str(name or "").strip()
    if not name:
        return 0
    try:
        d = _read_profiles()
        prof = next((p for p in d.get("profiles") or []
                     if p.get("name") == name), None)
        if not prof:
            return 0
        snap = prof.get("settings")
        env = (snap or {}).get("env") if isinstance(snap, dict) else prof.get("env")
        if not isinstance(env, dict):
            return 0
        for k in ("CLAUDE_CODE_MAX_CONTEXT_TOKENS",
                  "CLAUDE_CODE_AUTO_COMPACT_WINDOW"):
            v = str(env.get(k) or "").strip()
            if v.isdigit() and int(v) > 0:
                return _mt.clamp_window(int(v))
        for k in ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL",
                  "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
                  "ANTHROPIC_DEFAULT_FABLE_MODEL", "ANTHROPIC_DEFAULT_FLASH_MODEL"):
            n = str(env.get(k) or "").lower()
            if "[1m]" in n or n.endswith("1m"):
                return _mt.WINDOW_1M
    except Exception:
        pass
    return 0


@claude_default_bp.route("/api/claude/profiles")
def claude_profiles_get():
    """方案列表 + 当前激活名（打码显示 token）。"""
    d = _read_profiles()
    out = []
    for p in d["profiles"]:
        env = (p.get("settings") or {}).get("env") or p.get("env") or {}   # 快照制 / 旧格式
        if not isinstance(env, dict):
            env = {}
        models = _mt.profile_models(p)
        dflt = _mt.default_model(p)
        out.append({"name": p.get("name", ""),
                    "legacy": not bool(p.get("settings")),
                    "token_masked": _mask_token(env.get("ANTHROPIC_AUTH_TOKEN", "")),
                    "base_url": _profile_base_url(p, d),   # 真实上游：快照里的入口不给人看
                    # 多方案并存：方案 = 一家 + 模型表（派生后的，供设置页展示与编辑）
                    "tag": _mt.profile_tag(p),
                    "models": [dict(m, default=_mt.same_model(m["id"], dflt)) for m in models],
                    "default_model": dflt})
    switching = False
    try:
        _proxy = _cap.lookup("net", "proxy")
        switching = _proxy.profile_switch_in_flight()
    except Exception:
        pass
    return jsonify({"ok": True, "profiles": out, "active": d.get("active", ""),
                    "switching": switching,   # 切换未稳定：前端禁「应用」按钮
                    "settings_path": _settings_path()})


@claude_default_bp.route("/api/claude/profiles/save", methods=["POST"])
def claude_profiles_save():
    """把当前 settings.json 整份存为一个方案（同名覆盖）。
    快照制——不同网关不止 TOKEN/BASE_URL 不同，模型映射
    （ANTHROPIC_MODEL / ANTHROPIC_DEFAULT_*_MODEL）也随网关变，
    只切两键会得到「新网关 + 旧模型名」的废配置（用户实测）。
    快照还挂 harness_roles 节（通用子代理模型一个键）与识图配置，
    仍然随方案走，存方案时一并带上。body: {name}"""
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"ok": False, "err": "方案名不能为空"}), 400
    prof = {"name": name, "settings": _settings_snapshot_for_profile(),
            _ROLES_SECTION: _subagent_model_section()}
    vcfg = _harness_vision_user_read()     # 识图配置随方案带走
    if vcfg is not None:
        prof["harness_vision"] = vcfg
    # 读-改-写段包 switch_lock——sync/apply 等持锁
    # 写方已增到 4 个，本路由裸写交错时会整份覆盖丢一侧更新（RLock 可重入）
    _proxy = _cap.require("net", "proxy")
    with _proxy.switch_lock():
        try:
            d = _load_profiles_for_update()      # 读不出来就别写：见它的说明
        except _CfgUnreadable as e:
            return jsonify({"ok": False, "err": str(e)})
        for i, p in enumerate(d["profiles"]):
            if p.get("name") == name:
                _keep_model_fields(p, prof)
                prof[_ROLES_SECTION] = _subagent_model_section(p.get(_ROLES_SECTION))
                d["profiles"][i] = prof
                break
        else:
            d["profiles"].append(prof)
        _write_profiles(d)
    _last_applied_profile["name"] = None   # 覆盖保存后内容已变，清幂等短路
    return jsonify({"ok": True})


# 上次成功 apply 的方案名（进程内幂等短路标记：连点同方案直接返回，
# 不重写 settings/profiles、不起联动 worker——用户实锤连点 7 次排队卡顿）。
# 「存当前为方案」覆盖同名后必须清（内容已变，不能跳过真正的切换）
_last_applied_profile = {"name": None}


def _apply_profile_locked(d, prof, name):
    """把方案快照写回 settings.json 并收尾（子代理模型 / 识图 / 激活标记 / 代理联动 / 会话续命）。

    调用方必须已持有 switch_lock，并已做过「方案存在 / 幂等短路 / 上一方案未稳定」检查；
    d 是调用方读出的方案表（本函数会改它并落盘），prof 是要切过去的那一条。
    返回 (err, warn, applied)：err 非空 = 没切成、settings 没动；applied = 成功收尾、
    调用方据此记幂等短路（旧格式方案那条分支与原先一样不记）。

    正文原是 claude_profiles_apply 的临界区；「连接 AI」向导（ai_providers）配好一家
    供应商后要走同一套切换，所以抽出来共用——切方案的联动只此一处。"""
    _proxy = _proxy_mod()                       # 调用方正持有它的 switch_lock
    _sanitize_prev_profile(d)   # 上一方案快照若存了代理入口 → 换成真实网关
    # 整份写回前捕获「链路是否应处代理模式」——写完 settings 再读就只剩
    # 新方案直连值（切方案写回的时序坑）。连点连切时上一刀已把 base_url 写成
    # 直连中间态，纯读 settings 会误判直连 → 用 proxy_intent_active
    # （含 _autoswitched 意图）兜住：最后一刀必须把 base_url 拉回代理入口
    try:
        was_proxy = _proxy.proxy_intent_active()
    except Exception:
        was_proxy = False
    snap = prof.get("settings")
    if isinstance(snap, dict) and snap:
        # 快照净化：代理运行期保存的方案，base_url 可能是 127.0.0.1 自家
        # 入口——照写回等于让 Claude 连「指旧网关的代理」，切网关必 405。
        snap = json.loads(json.dumps(snap))   # 深拷贝——不改动存的方案本体
        env = snap.get("env")
        prof_base = env.get("ANTHROPIC_BASE_URL") if isinstance(env, dict) else None
        if prof_base and _mt.is_own_proxy_url(prof_base):
            # 向导建的方案回它那家模板的地址——密钥只该发往它自己的供应商。一律回
            # 默认网关的话：向导方案的快照被代理入口污染、又救不回来时，这一家的密钥会被
            # 写去向公司网关 / Anthropic 官方要
            _tpl = _mt._template_of(prof) or {}
            _dflt = str(_tpl.get("base_url") or "").strip() or default_base_url()
            env["ANTHROPIC_BASE_URL"] = _dflt   # 脏快照回它的真实网关
            prof_base = _dflt
        _write_settings(snap)                     # 整份替换
    else:
        # 旧格式：只并入 env 两键。模型映射等不会跟着切（旧方案里没存过），
        # 必须显式警告——静默回退让用户以为切换完整（A↔B 切来切去模型全乱）
        # 读不出来就别写：往「空配置」里并入两个键再落盘 = 把 settings.json
        # 换成只剩两个键的空壳（与 _load_json_for_update 是同一条铁律）
        try:
            cur = _load_json_for_update(_settings_path(), "~/.claude/settings.json")
        except _CfgUnreadable as e:
            return str(e), "", False          # 读不出来：一个字都没写
        env = cur.setdefault("env", {})
        if not isinstance(env, dict):
            env = cur["env"] = {}
        for k, v in (prof.get("env") or {}).items():
            if v:
                env[k] = v
        prof_base = env.get("ANTHROPIC_BASE_URL")
        _write_settings(cur)
        d["active"] = name
        _write_profiles(d)
        _sync_proxy_upstream(prof_base, was_proxy)
        return "", ("方案「%s」是旧格式（只存了 Token/网关），模型映射没有切换。"
                        "请在该网关下配好模型映射后重新「存当前为方案」升级为完整快照。" % name), False
    # 通用子代理模型随方案切换——方案快照带 harness_roles 节即写回 config.json 热生效。
    # 无节 = 本方案从没保存过这个设置（保存即同步快照，有保存必有节），残留的
    # 指定是上一方案的模型名，不清就一直顶着旧网关的名字；清掉回落「本方案的子代理
    # 档位（此刻已随本方案 settings 写回）」。整节不存在则本就无残留可清，不建空节。
    # 写失败显式告警不吞。
    sub_warn = ""
    if isinstance(prof.get(_ROLES_SECTION), dict):
        try:
            _subagent_model_write(prof[_ROLES_SECTION].get(SUBAGENT_MODEL_KEY) or "")
        except Exception as _e:
            sub_warn = "（子代理模型写回失败：%s——请到子代理模型面板重配）" % _e
    else:
        ok, err, cleared = _clear_stale_subagent_model()
        if not ok:
            sub_warn = "（残留的子代理模型清除失败：%s——请到子代理模型面板手动清空）" % (
                err or "config.json 写入失败")
        elif cleared:
            sub_warn = ("方案「%s」没存过子代理模型——已清掉上一方案指定的模型，回落本方案的"
                        "子代理档位" % name)
        # 空清（config 本无残留）→ 静默：无残留可清不算事件
    # 识图用户配置随方案走（对称 roles 链）——用户实锤
    # 「来回切 API 方案识图配置变未启用」：识图配置原是 config 单份，
    # 从没进方案快照，两方案各配各的识图模型只剩最后一次保存的值。
    # 快照带节 → 写回（merge 只动用户配置 5 键，mm_* 判定表/缓存保留）；
    # 无节 → 本方案从没配过识图，清残留四键回落「settings 同源端点 +
    # 默认模型」（切方案后 settings 已是本方案的，识图自动跟新网关）。
    vision_warn = ""
    if isinstance(prof.get("harness_vision"), dict):
        try:
            _harness_vision_write(prof["harness_vision"])
        except Exception as _e:
            vision_warn = "（识图配置写回失败：%s——请到识图面板重配）" % _e
    else:
        ok, err, nclr = _clear_stale_vision_cfg()
        if not ok:
            vision_warn = ("（残留识图配置清除失败：%s——请到识图面板手动"
                           "重配）" % (err or "config.json 写入失败"))
        elif nclr:
            vision_warn = ("方案「%s」未存过识图配置——已清残留的上一方案"
                          "识图配置，回落跟随本方案网关" % name)
    warn = "；".join(w for w in (sub_warn, vision_warn) if w)
    d["active"] = name
    _write_profiles(d)
    _sync_proxy_upstream(prof_base, was_proxy)
    # 切方案后活 harness 进程仍揣旧 token/模型映射（env 是
    # 启动时注入的）——代理上游已热切到新网关，旧 token 打新网关必
    # 401/405。后台静默重启小助手会话（kill + --resume 续上下文），
    # 新进程读新 settings；GUI 会话不打扰（其引导词/自愈机制会在
    # 下次发送时按需换新进程）。超窗续命见 send_message 拦截分支。
    threading.Thread(target=_renew_bot_after_switch, daemon=True).start()
    return "", warn, True


@claude_default_bp.route("/api/claude/profiles/apply", methods=["POST"])
def claude_profiles_apply():
    """一键切换：方案整份写回 settings.json（快照制）。
    旧格式方案（只存 env 两键）退回合并模式。
    对已运行的 claude 进程不生效——env 是启动时注入的，新会话起效。body: {name}

    代理在跑时切方案 → 同步重指代理上游到方案网关（用户实锤 405：
    快照制会把代理运行期存的 127.0.0.1 入口整份写回，且重试代理上游
    仍指旧网关——请求打到旧网关带新 token，405 Not Allowed）。"""
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    d = _read_profiles()
    prof = next((p for p in d["profiles"] if p.get("name") == name), None)
    if not prof:
        return jsonify({"ok": False, "err": "方案不存在"}), 404
    if _last_applied_profile["name"] == name:
        return jsonify({"ok": True, "msg": "已是当前方案"})   # 幂等短路
    _proxy = _cap.require("net", "proxy")
    # 未稳定保护（用户定调）：上一方案的后台联动（上游热切/base_url 回代理
    # 入口/headroom 重拉）没收尾前，禁止切下一方案——快速连点的竞态窗口
    # 整个关掉（曾出「新 token+旧上游」错配 → Claude 打错网关卡死）
    if _proxy.profile_switch_in_flight():
        return jsonify({"ok": False,
                        "err": "上一个方案仍在切换中（后台同步代理上游），"
                               "请稍候几秒再切"}), 409
    # 全临界区上锁（用户定调三条铁律：最后一次切换为准 /
    # 不破坏 settings.json / 最终代理生效且上游=最后方案）：连点切方案时
    # 各请求的「读-净化-整份写回-写 profiles」串行化，与后台 re_point
    # worker（同锁）互斥——杜绝整份写回与字段级改写交错覆盖。
    # 同步段全是毫秒级文件操作，锁不伤「立即返回」体感。
    with _proxy.switch_lock():
        err, warn, applied = _apply_profile_locked(d, prof, name)
    if err:
        return jsonify({"ok": False, "err": err})
    if applied:
        _last_applied_profile["name"] = name   # 成功收尾才记（失败下次重做全量）
    return jsonify({"ok": True, "warning": warn or None})


# 「连接 AI」向导的两条路由挂在同一个蓝图上（它们读写的是同一份 settings.json 与方案表）。
# ai_providers 不 import 本模块（那会成环）——它要用的东西经这里传过去的模块对象取。
_ap.register(claude_default_bp, sys.modules[__name__])


def _renew_bot_after_switch():
    """切 API 方案收尾：机器人的 harness 进程 kill+resume 换新 token。
    任何一步失败静默——续不上的会话在下次发送时由超窗拒发/自愈兜底。"""
    try:
        hb = _cap.lookup("lanzi", "bot")      # 机器人所在的域不在 / 插件没起来：机器人本来就不存在
        ctl = hb._controller
        s = ctl._session() if ctl else None
        if s and s.alive and not s.busy:
            s.kill_proc(quiet=True)
            s.revive_if_dead()
    except Exception:
        pass


def _sanitize_prev_profile(d):
    """切走前净化「上一个激活方案」的快照：方案若在代理运行期
    保存，快照里的 base_url 是 127.0.0.1 自家代理入口——照原样留着，
    下次切回它就等于整份写回代理地址（上游还指别人网关 → 405）。
    向导建的方案回它那家模板的地址；没有模板的（手动建的）用 proxy 的直连记忆
    （切代理前的真源）替换。"""
    active = d.get("active")
    if not active:
        return
    try:
        _proxy = _cap.lookup("net", "proxy")
        real = _proxy.saved_direct_url()
    except Exception:
        return
    if not real or _mt.is_own_proxy_url(real):
        return   # 无记忆或记忆本身是代理地址：无从净化，不动方案
    for p in d.get("profiles") or []:
        if p.get("name") != active:
            continue
        snap = p.get("settings")
        env = (snap or {}).get("env")
        if isinstance(env, dict) and _mt.is_own_proxy_url(env.get("ANTHROPIC_BASE_URL")):
            # 直连记忆是全局一份、不分方案：中间别家直连过，记下的就是别家的地址——
            # 回填进向导方案的快照，之后切回来时 _apply_profile_locked 的净化分支不再
            # 触发，这一家的密钥被打向别家
            _tpl = _mt._template_of(p) or {}
            env["ANTHROPIC_BASE_URL"] = str(_tpl.get("base_url") or "").strip() or real
            _write_profiles(d)
        break


def _sync_proxy_upstream(prof_base, was_proxy=None):
    """切方案后联动代理（后台执行，接口立即返回——用户定调体感零等待）：
    重指上游 + base_url 切回代理入口，逻辑在 proxy.queue_re_point。
    was_proxy=写回 settings 前捕获的「是否代理模式」，见 claude_profiles_apply。"""
    if not prof_base or _mt.is_own_proxy_url(prof_base):
        return   # 旧格式方案没存 base_url 或已净化：拿不到新网关，不联动
    try:
        _proxy = _cap.lookup("net", "proxy")
        _proxy.queue_re_point(str(prof_base), was_proxy=was_proxy)
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning("切方案联动代理失败: %s", e)


@claude_default_bp.route("/api/claude/profiles/del", methods=["POST"])
def claude_profiles_del():
    """删除方案（不动 settings.json）。body: {name}"""
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    _proxy = _cap.require("net", "proxy")
    with _proxy.switch_lock():   # 与其它 profiles 写方互斥
        try:
            d = _load_profiles_for_update()      # 读不出来就别写：删一个，不该把其余的都删了
        except _CfgUnreadable as e:
            return jsonify({"ok": False, "err": str(e)})
        d["profiles"] = [p for p in d["profiles"] if p.get("name") != name]
        if d.get("active") == name:
            d["active"] = ""
        _write_profiles(d)
    return jsonify({"ok": True})


@claude_default_bp.route("/api/claude/profiles/rename", methods=["POST"])
def claude_profiles_rename():
    """给方案改名（用户令「新增需求点击可以改名」）。

    body: {name, new_name}。只改名字，不动 settings.json、不动这个方案自己的密钥 /
    端点 / 模型表。要一起做对的：

    1. **重名要拒**：方案按名字找，重名的两条会互相顶掉（下一次保存只改到前面那条）。
    2. **默认方案要跟着改**：`active` 存的就是名字。不改的话默认方案凭空消失，
       终端里的 claude / 机器人回落默认值。
    3. **正在用这个名字的会话要跟着改**：会话档案里 `conn` 记的是方案名（`scheme` 是
       会话卡上标的那一个），模型菜单也按名字分组。不改的话切到该方案的会话会找不到
       方案、按「方案被删」回落——用户只是改了个名字，不该掉模型。
    4. **改表与改档案之间不能有缝**：方案表先换成新名、档案随后才改，这中间拿着旧名
       来找方案的（一次并发的发送）会判成「方案已删」把会话回落，而且回落时 conn 被清
       空，改名再过来就找不到它了。所以改名期间把「旧名 → 新名」记在 _RENAMING 里
       （launch_cfg.find_profile 找不到旧名时据此改找新名），两步都做完才清。

    会话不重启、在跑的回合不断：路由标签固定在方案上（route_tag，见 _freeze_route_tags），
    改名前后入口地址不变，配置指纹也就不变。（标签按名字派生的话，改个
    名字，运行中的会话入口里那个旧标签代理就不认了，回 502，正在跑任务的会话当场
    断供。）"""
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    new = (data.get("new_name") or "").strip()
    if not name:
        return jsonify({"ok": False, "err": "原方案名不能为空"}), 400
    if not new:
        return jsonify({"ok": False, "err": "新方案名不能为空"}), 400
    if new == name:
        return jsonify({"ok": True, "name": new})
    if len(new) > 60:
        return jsonify({"ok": False, "err": "方案名太长（最多 60 个字）"}), 400
    _proxy = _cap.require("net", "proxy")
    moved, warn = 0, ""
    # 与其它 profiles 写方互斥。会话档案的改名也在这把锁里做：_RENAMING 的两头（记上、
    # 清掉）都在锁内，同一时刻最多一条映射，find_profile 的兜底不会绕成环
    with _proxy.switch_lock():
        try:
            d = _load_profiles_for_update()
        except _CfgUnreadable as e:
            return jsonify({"ok": False, "err": str(e)})
        prof = next((p for p in d["profiles"] if p.get("name") == name), None)
        if prof is None:
            return jsonify({"ok": False, "err": "方案不存在：%s" % name}), 404
        if any(p.get("name") == new for p in d["profiles"]):
            return jsonify({"ok": False, "err": "已经有叫「%s」的方案了，换一个名字" % new}), 409
        _RENAMING[name] = new
        try:
            prof["name"] = new
            if d.get("active") == name:
                d["active"] = new
            _write_profiles(d)
            if _last_applied_profile.get("name") == name:
                # 幂等短路的那个标记记的是名字：不改的话，之后拿新名字切换会重做一次全量
                # （无害但多一次写），拿旧名字的不该再命中
                _last_applied_profile["name"] = new
            # 会话档案是单独一份文件。它没同步不影响改名本身，但用到这个方案的会话下次
            # 发送会按「方案不存在」回落默认——等于丢了用户的模型选择，所以如实报给界面
            try:
                moved, saved = _rename_sessions_conn(name, new)
            except Exception as e:
                warn = ("方案已改名，但会话档案没有同步（%s: %s）——用到它的会话下次发送"
                        "可能回落到默认方案" % (type(e).__name__, e))
            else:
                if not saved:
                    warn = ("方案已改名，但会话档案没有存盘——重启工具之前用到它的会话照常，"
                            "重启后它们会回落到默认方案（看后端日志里的原因）")
        finally:
            _RENAMING.pop(name, None)
    # 编队里的岗位引用的是方案名：不同步的话，配了这个方案的岗位按「方案已删」用不了
    roster_hit = 0
    try:
        roster_hit = _team_roster_rename_scheme(name, new)
    except Exception as e:
        warn = warn or ("方案已改名，但团队编队没有同步（%s: %s）——配了这个方案的岗位会提示"
                        "模型不可用，到「任务管理 → 编队」里重新选一次" % (type(e).__name__, e))
    out = {"ok": True, "name": new, "sessions": moved, "roster": roster_hit}
    if warn:
        out["warning"] = warn
    return jsonify(out)


def _rename_sessions_conn(old, new):
    """把会话档案里 conn / scheme == old 的改成 new，返回 (改了几条, 落盘成没成)。

    档案 = `consts._META_FILE`（claude_harness.json，`{sid: {conn, scheme, model, ...}}`）。
    **只改这两个字段，其余原样**；读不出来就一条都不改（不能拿空表覆盖整张会话列表）。

    走 meta._meta_update：遍历、改、落盘整段持 _meta_lock，是一个整体——自己拿锁再调
    _meta_save 是死锁（那把锁不可重入），不拿锁改又会撞上并发的建 / 删会话。延迟导入
    ——meta 模块只在改名这一下用得上，顶层导入没有必要。"""
    from . import meta as _meta_mod

    def mutate(meta):
        hit = 0
        for sid, m in list(meta.items()):
            if not isinstance(m, dict):
                continue
            c, sc = str(m.get("conn") or ""), str(m.get("scheme") or "")
            if old not in (c, sc):
                continue
            if c == old:
                m["conn"] = new
            if sc == old:
                m["scheme"] = new
            hit += 1
            # 活会话对象自己也存一份（生命周期里从档案灌进去的）。只改档案的话，运行中
            # 的会话仍按旧名找方案——它的下一次发送照样回落。有的进程里没有会话表
            # （冷启动、只跑 HTTP 的那个进程），拿不到就只走档案那条。
            try:
                from .consts import _sessions
                s = _sessions.get(sid)
                if s is not None:
                    if str(getattr(s, "conn", "") or "") == old:
                        s.conn = new
                    if str(getattr(s, "scheme", "") or "") == old:
                        s.scheme = new
            except Exception:
                pass
        return hit

    return _meta_mod._meta_update(mutate)


@claude_default_bp.route("/api/claude/profiles/models", methods=["POST"])
def claude_profiles_models():
    """改一个方案的模型表与默认模型（多方案并存：窗口大小、是否识图按模型可改）。
    body: {name, models: [{id, ctx?, vision?}], default_model?}
    只动这个方案自己的记录，不碰 settings.json——别的会话正在用的配置不受影响；
    用着这个方案的会话在下次发送时按新配置重启进程（配置指纹变了）。
    识图结论同步到人工判定表 harness_vision.mm_user（判定链最高优先级、全局按模型名）：
    vision 为 null 的模型 = 没说，删掉表里它的键、回到自动判定。"""
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"ok": False, "err": "方案名不能为空"}), 400
    models, why = _mt.clean_models(data.get("models"))
    if models is None:
        return jsonify({"ok": False, "err": why}), 400
    dflt = (data.get("default_model") or "").strip()
    if dflt and not any(_mt.same_model(m["id"], dflt) for m in models):
        return jsonify({"ok": False, "err": "默认模型「%s」不在这个方案里" % dflt}), 400
    _proxy = _cap.require("net", "proxy")
    with _proxy.switch_lock():
        try:
            d = _load_profiles_for_update()
        except _CfgUnreadable as e:
            return jsonify({"ok": False, "err": str(e)})
        prof = next((p for p in d["profiles"] if p.get("name") == name), None)
        if prof is None:
            return jsonify({"ok": False, "err": "方案不存在"}), 404
        prof["models"] = models
        prof["default_model"] = dflt
        _write_profiles(d)
    mm_err = _sync_mm_user(models)
    out = {"ok": True, "models": models,
           "default_model": _mt.default_model(prof)}
    if mm_err:
        out["warning"] = mm_err
    return jsonify(out)


def _sync_mm_user(models):
    """把模型表里的识图结论并进人工判定表（只动表里这些模型名的键，别的不碰）。
    返回空串 = 成功；否则是给界面看的说明（识图仍可靠探测与名单，不算保存失败）。"""
    try:
        from . import vision as _v

        def _merge(cur):
            # cur 是锁内现读的整表：只动表里这些模型名的键（与 _write_mm_user 同一个口）
            for m in models:
                k = _mt.bare(m["id"]).lower()
                if m.get("vision") is None:
                    cur.pop(k, None)
                else:
                    cur[k] = bool(m["vision"])
        _v._vision_update("mm_user", _merge)
        return ""
    except Exception as e:
        return "模型的识图设置没能写进判定表（%s: %s）——其余已保存" % (type(e).__name__, e)


def update_profile_subagent(name, model):
    """改一个方案快照里的通用子代理模型（harness_roles 节；多方案并存，用户令：
    子代理模型跟会话的方案走）。空串 = 删掉这个键（回到「没指定」）。
    值在不在这一家模型表内由调用方校验。只动这个方案自己的记录，不碰 config.json 与
    settings.json：用着这个方案的会话下次发送时按新 env 重启进程（env 指纹里有它）。
    返回 (ok, err)。"""
    _proxy = _cap.require("net", "proxy")
    with _proxy.switch_lock():
        try:
            d = _load_profiles_for_update()
        except _CfgUnreadable as e:
            return False, str(e)
        prof = next((p for p in d["profiles"] if p.get("name") == name), None)
        if prof is None:
            return False, "方案不存在（可能已被删除），请刷新页面"
        snap = dict(prof.get(_ROLES_SECTION) or {})
        if str(model or "").strip():
            snap[SUBAGENT_MODEL_KEY] = str(model).strip()
        else:
            snap.pop(SUBAGENT_MODEL_KEY, None)      # 空 = 删键，回到「没指定」
        prof[_ROLES_SECTION] = snap
        _write_profiles(d)
    return True, ""


@claude_default_bp.route("/api/claude/settings_open", methods=["POST"])
def claude_settings_open():
    """资源管理器定位打开 ~/.claude/settings.json（explorer /select 亮选文件）。"""
    p = _settings_path()
    try:
        subprocess_open_select(p)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 500


def subprocess_open_select(path):
    import subprocess
    subprocess.Popen(["explorer.exe", "/select,", path])


@claude_default_bp.route("/api/claude/provision", methods=["POST"])
def claude_provision():
    """手动触发铺设（设置界面「恢复默认配置」用）。
    不接受参数：只补缺，不覆盖、不重铺已有的（用户令：强制重铺
    statusline 的两个开关都没用了，连同「重配 statusLine」按钮一起删掉）。"""
    try:
        ok, notes = provision_defaults()
    except _CfgUnreadable as e:
        # 配置文件读不出来：什么都没改。如实告诉用户原因，别报成「铺设完成」
        return jsonify({"ok": False, "err": str(e), "notes": []})
    return jsonify({"ok": ok, "notes": notes})
