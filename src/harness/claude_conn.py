# -*- coding: utf-8 -*-
"""claude 可执行文件的查找与几项共享能力。

这个模块原来还是「内嵌终端跑真实 claude CLI」的连接类所在（ClaudeConnection，
pywinpty/ConPTY）。用户令把那种打开方式整个退役，连接类与它专用的
后台会话探测一起删掉。留下的几样都被别处依赖，不能动：
  · _resolve_claude_exe / ClaudeNotFoundError / _exe_cache —— 资源探测（res_boot）、
    安装（res_install）、/api/claude/version 路由（界面已不读，路由留着备用）、技能同步找
    可执行文件（skills_routes）在用；harness 会话起进程走常驻基座（zcode_conn），不再经过这里；
  · _humanize_claude_error —— harness 新建会话失败时的错误翻译；
  · _get_pty —— shell 终端连接（shell_conn）从这里拿 ConPTY；
  · _trust_workspace —— 把 cwd 在旧基座那头的信任位写上；harness 会话走常驻基座之后
    没有调用方了，留着没删。
设计文档：docs/规范/CLAUDE_CODE_INTEGRATION.md（8.8、8.9 记退役）。
"""
import os, shutil


# pywinpty 可选依赖（延迟导入，参照 ssh_conn 的 paramiko 模式——纯串口场景不加载）
# 注意：包的 import 名是 winpty 不是 pywinpty（pip install pywinpty 装 winpty 包）
_pty_mod = None  # 懒加载缓存；False 表示未安装
def _get_pty():
    global _pty_mod
    if _pty_mod is not None:
        return _pty_mod if _pty_mod is not False else None
    try:
        from winpty import ptyprocess as _pp
        _pty_mod = _pp
        return _pp
    except ImportError:
        _pty_mod = False
        return None


class ClaudeNotFoundError(RuntimeError):
    """claude CLI 未安装或找不到。消息面向用户可操作（含安装指引）。"""


# ---- claude 可执行解析（结果缓存；force=True 强制重试） ----
_exe_cache = None  # (path, is_cmd_shim) 或 None

# 工具目录里的那份（首次打开工具时自动下载、解压进 工具目录\offline_runtime\claude）：
# 目录名与入口候选和依赖清单（src/res/catalog.py）一致，由 tests/test_catalog.py 钉着。
# 这里不 import 清单所在的域——本模块在 worker 进程里跑，那个域的插件不在 worker 里挂载。
_TOOL_CLAUDE_DIR = "claude"
_TOOL_CLAUDE_ENTRIES = ("claude.exe", os.path.join("bin", "claude.exe"))


def _tool_dir_entry():
    """工具目录里的 claude 可执行文件；没装返回空串。不依赖 PATH（worker 进程启动的
    那一刻它可能还没装好，PATH 是启动时定下的）。"""
    from src import app_state as _st
    home = os.path.join(_st.APP_DIR, "offline_runtime", _TOOL_CLAUDE_DIR)
    for e in _TOOL_CLAUDE_ENTRIES:
        p = os.path.join(home, e)
        if os.path.isfile(p):
            return p
    return ""


def _resolve_claude_exe(force=False):
    """按序解析 claude 可执行路径。返回 (path, is_cmd_shim)。

    顺序：
    1. 环境变量 SERIAL_CLAUDE_EXE（用户覆盖口）
    1.5 工具目录里的那份（首次打开时自动装进来的）。排在系统 PATH 里的前面：版本与
        工具验证过的一致，卸载工具时随工具目录一起走。系统里自己装的照旧能用
    2. shutil.which("claude.exe")（直接命中最理想）
    3. which("claude") 解析到 claude.CMD → 推导同目录 npm 包内 claude.exe
       （node_modules\\@anthropic-ai\\claude-code\\bin\\claude.exe，npm shim 标准布局）
    4. 兜底：.CMD 路径 + is_cmd_shim=True（spawn 时经 cmd.exe /c 中转）
    """
    global _exe_cache
    if _exe_cache is not None and not force:
        return _exe_cache
    # 1. 环境变量覆盖
    env_p = os.environ.get("SERIAL_CLAUDE_EXE", "").strip()
    if env_p:
        if os.path.isfile(env_p):
            _exe_cache = (env_p, False)
            return _exe_cache
        raise ClaudeNotFoundError(
            f"环境变量 SERIAL_CLAUDE_EXE 指向的文件不存在：{env_p}\n"
            f"请修正该变量，或清除后让工具自动查找 claude。")
    # 1.5 工具目录里的
    tool = _tool_dir_entry()
    if tool:
        _exe_cache = (tool, False)
        return _exe_cache
    p = shutil.which("claude.exe")
    if p and os.path.isfile(p):
        _exe_cache = (p, False)
        return _exe_cache
    # 3. claude.CMD（npm shim）→ 推导包内真身
    p = shutil.which("claude")
    if p and os.path.isfile(p):
        inner = os.path.join(os.path.dirname(p), "node_modules",
                             "@anthropic-ai", "claude-code", "bin", "claude.exe")
        if os.path.isfile(inner):
            _exe_cache = (inner, False)
            return _exe_cache
        # 4. 兜底：cmd shim 中转（多一层进程树，terminate 时实测验证）
        if p.lower().endswith((".cmd", ".bat")):
            _exe_cache = (p, True)
            return _exe_cache
        _exe_cache = (p, False)
        return _exe_cache
    # 4.5 PATH 之外的兜底：npm 全局 bin 标准目录（%APPDATA%\npm）。
    # 注册表 PATH 缺 npm 目录时（桌面快捷方式继承 explorer 的 PATH），
    # which 全空但 CLI 实际装着——用户实锤"用得好好的一夜之间找不到"。
    # npm 装完全局包默认把 bin 加 PATH，但注册表 PATH 被清理/装时漏写就漏了。
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        npm_bin = os.path.join(appdata, "npm")
        p = shutil.which("claude", path=npm_bin) if os.path.isdir(npm_bin) else None
        if p and os.path.isfile(p):
            inner = os.path.join(npm_bin, "node_modules",
                                 "@anthropic-ai", "claude-code", "bin", "claude.exe")
            if os.path.isfile(inner):
                _exe_cache = (inner, False)
                return _exe_cache
            if p.lower().endswith((".cmd", ".bat")):
                _exe_cache = (p, True)
                return _exe_cache
    raise ClaudeNotFoundError(
        "还没准备好 Claude Code CLI。联网状态下打开工具会自动下载安装（不需要管理员权限），"
        "稍等片刻再试；进度与失败原因在顶栏的状态中心里看。也可以手动把 claude.exe 放到 "
        "工具目录\\offline_runtime\\claude\\ 下（或用环境变量 SERIAL_CLAUDE_EXE 指向它的全路径）")


def _humanize_claude_error(e):
    """harness 新建会话时 start() 抛的异常 → 面向用户的一句话（见 harness/routes.py：
    拿它的返回值当 err）。会话基座是常驻的 ZCode：基座没装、协议调用失败、方案配置
    备不齐，这几类异常自带可操作的中文，原样给；剩下的才套一句中性的前缀——前缀里
    再点另一个基座的名字，就与异常自己说的那一个对不上。"""
    if isinstance(e, ClaudeNotFoundError):
        return str(e)
    from .zcode_conn import ZcodeNotFoundError
    from .zcode_proto import ZcodeProtoError
    if isinstance(e, (ZcodeNotFoundError, ZcodeProtoError)):
        return str(e)
    msg = str(e)
    if "winpty" in msg or "pywinpty" in msg or _get_pty() is None and "pty" in msg.lower():
        return "pywinpty 未安装（PTY 支持）。请在工具所用 Python 环境执行：pip install pywinpty"
    return f"会话启动失败：{msg}"


def _trust_workspace(cwd):
    """harness 启动会话前把 cwd 的信任位写成 true（~/.claude.json projects 段）。
    从本工具发起的会话，目录就是用户选定的项目目录 = 用户信任它，不该每次都卡
    trust folder 确认。只动这一个目录，锁内写防并发。
    现在没有调用方：harness 会话走常驻基座之后不再写这个信任位。"""
    if not cwd or not os.path.isdir(cwd):
        return
    try:
        import json
        from threading import Lock, get_ident
        if not hasattr(_trust_workspace, "_lock"):
            _trust_workspace._lock = Lock()
        with _trust_workspace._lock:
            path = os.path.join(os.path.expanduser("~"), ".claude.json")
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            projs = d.setdefault("projects", {})
            key = cwd.replace("\\", "/")
            ent = projs.setdefault(key, {})
            if not ent.get("hasTrustDialogAccepted"):
                ent["hasTrustDialogAccepted"] = True
                # tmp 名带 pid / tid：主进程的启动自注册也写 ~/.claude.json，
                # 固定名会互相踩（同 claude_default._write_settings）
                tmp = "%s.%d.%d.tmp" % (path, os.getpid(), get_ident())
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(d, f, ensure_ascii=False)
                # 换名撞上安全软件扫描时等它放开（同 claude_default._replace_config）
                from src import app_state as _st
                _st.replace_retry(tmp, path, budget=_st.REPLACE_WAIT)
    except Exception:
        pass   # 预信任失败不阻塞启动——大不了弹一次确认，用户手动点 Yes
