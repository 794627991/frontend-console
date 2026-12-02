# -*- coding: utf-8 -*-
"""Claude Code 会话转写与技能的读取。

数据源是 ~/.claude/projects/<项目目录名>/<session_id>.jsonl 转写文件，以及
~/.claude/skills 等处的 SKILL.md。留下两样，都有现役调用方：
  · export_session_transcript —— harness 会话导出干净的对话行；
  · list_skills —— harness 的技能列表（harness/routes.py）与技能仓库（skills_repo）。

这个模块原来还有一整套「会话列表」解析（标题 / 摘要 / 首尾两窗读取 / 最后一条
用户消息 / 备注等），只给终端助手的「Claude」页签用。2026-12-01 用户令，那一页
连同 CLI 终端一起退役，那一簇随之删掉。
"""
import os, re, json, glob

def _projects_dir():
    return os.path.join(os.path.expanduser("~"), ".claude", "projects")


# 导出用户行时排除的内容前缀（caveat/斜杠命令回显/系统输出等非真实用户输入）
_SKIP_MSG_RE = re.compile(r"^<(local-command-caveat|local-command-stdout|command-name|command-message|command-args|bash-)")
# 终端染色的命令回显会带 \x1b[1m 这类 ANSI 转义序列，导出前去掉
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


# ============================================================
# 会话转写导出：jsonl → 干净对话文本
# ============================================================
# 调用方：harness 的会话导出（harness/session.py 直接调函数，不走 HTTP）。
# 导出是一次性全量，后端只管把 jsonl 转成尽量小的行数组。行格式：{role, text}
#   role: user / assistant / tool（工具调用一行摘要）/ system（compact 等）
# 文本保留换行（代码块可读），超长块截断到 4000 字符。
# （原来是 CLI 终端「滚轮回看覆盖层」的数据源；2026-12-01 那套退役。）

def _export_text_of(o):
    """行级文本提取（user/assistant 通用）：content 字符串或 text 块列表。
    与卡片摘要不同：不压平换行（覆盖层要按原文展示），tool_use/tool_result
    返回 None（由 _export_tool_line 单独处理）。"""
    msg = o.get("message") or {}
    c = msg.get("content")
    if isinstance(c, str):
        t = _ANSI_RE.sub("", c).strip()
        return t or None
    if isinstance(c, list):
        parts = []
        for b in c:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and b.get("text"):
                parts.append(_ANSI_RE.sub("", b["text"]))
        t = "\n".join(parts).strip()
        return t or None
    return None


def _export_tool_line(o):
    """工具调用/结果 → 一行摘要（覆盖层里压缩展示，展开看 jsonl 原文没必要）。"""
    msg = o.get("message") or {}
    c = msg.get("content")
    if not isinstance(c, list):
        return None
    for b in c:
        if isinstance(b, dict) and b.get("type") == "tool_use":
            name = b.get("name") or "tool"
            inp = b.get("input") or {}
            hint = ""
            if isinstance(inp, dict):
                for k in ("file_path", "path", "command", "url", "pattern", "query", "prompt"):
                    v = inp.get(k)
                    if isinstance(v, str) and v:
                        hint = v[:100]
                        break
            return f"⚙ {name} {hint}".strip()[:160]
    return None


def export_session_transcript(session_id):
    """导出会话对话文本：~/.claude/projects/*/<session_id>.jsonl → 行数组。
    只挑主干消息（user typed 文本、assistant text、工具摘要），跳过系统行、
    caveat、命令回显——覆盖层展示的是用户视角的对话流。
    返回 (lines, cwd)；找不到文件返回 (None, None)。"""
    sid = (session_id or "").strip()
    if not re.fullmatch(r"[0-9a-zA-Z_-]{8,64}", sid):
        return None, None
    path = None
    for cand in glob.glob(os.path.join(_projects_dir(), "*", sid + ".jsonl")):
        path = cand
        break
    if not path:
        return None, None
    cwd = None
    lines = []
    # a238 P3-7（第5轮A3）：护栏——数百 MB 的超长会话转写在单请求内全量
    # IO+解析+jsonify 会阻塞 werkzeug 线程数十秒（内存≈文件 2-3 倍）。
    # 双上限：读满 50MB 或 20 万行即停，头部加截断标记行
    _MAX_BYTES, _MAX_LINES = 50 * 1024 * 1024, 200000
    _read_bytes, _truncated = 0, False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                _read_bytes += len(raw)
                if _read_bytes > _MAX_BYTES or len(lines) >= _MAX_LINES:
                    _truncated = True
                    break
                raw = raw.strip()
                if not raw:
                    continue
                # 行级快速前缀：type 不相关直接跳过（不 json.loads，大会话提速）
                if '"type":"user"' not in raw and '"type":"assistant"' not in raw \
                   and '"type":"system"' not in raw and '"type":"summary"' not in raw:
                    continue
                try:
                    o = json.loads(raw)
                except Exception:
                    continue
                if not cwd and o.get("cwd"):
                    cwd = o.get("cwd")
                typ = o.get("type")
                if typ == "user":
                    # 本工具注入的 /theme 等命令回显不展示
                    msg = o.get("message") or {}
                    c = msg.get("content")
                    is_typed = o.get("promptSource") == "typed"
                    t = _export_text_of(o)
                    if t and (is_typed or (o.get("origin") or {}).get("kind") == "human") \
                       and not _SKIP_MSG_RE.match(t):
                        lines.append({"role": "user", "text": t[:4000]})
                    # tool_result 不展示（量大且非对话内容）
                elif typ == "assistant":
                    t = _export_text_of(o)
                    if t:
                        lines.append({"role": "assistant", "text": t[:4000]})
                    else:
                        tl = _export_tool_line(o)
                        if tl:
                            lines.append({"role": "tool", "text": tl})
                elif typ == "summary":
                    t = (o.get("summary") or "").strip()
                    if t:
                        lines.append({"role": "system", "text": "会话摘要：" + t[:300]})
    except OSError:
        return None, None
    if _truncated:
        lines.append({"role": "system",
                      "text": "……（会话过长，仅导出前 %d 条 / %.0fMB，完整记录请直接看 jsonl）"
                              % (len(lines), _MAX_BYTES / 1024 / 1024)})
    return lines, cwd


# ---- 技能（第 2 期只读列出；第 3 期再做管理） ----
_FM_RE = re.compile(r"^---\s*\n(.*?)\n---", re.S)

def list_skills(cwd=None):
    """扫三来源的技能：user（~/.claude/skills）/ project（<cwd>/.claude/skills）/
    plugin（~/.claude/plugins/*/skills）。frontmatter 正则提 name/description。"""
    roots = []
    home = os.path.expanduser("~")
    roots.append(("user", os.path.join(home, ".claude", "skills")))
    if cwd and os.path.isdir(cwd):
        roots.append(("project", os.path.join(cwd, ".claude", "skills")))
    roots.append(("plugin", os.path.join(home, ".claude", "plugins")))
    out = []
    seen = set()
    for source, root in roots:
        if not os.path.isdir(root):
            continue
        if source == "plugin":
            # plugins/<插件>/skills/<技能>/SKILL.md
            for md in glob.glob(os.path.join(root, "*", "skills", "*", "SKILL.md")):
                _add_skill(md, "plugin", out, seen)
        else:
            for md in glob.glob(os.path.join(root, "*", "SKILL.md")):
                _add_skill(md, source, out, seen)
    out.sort(key=lambda s: (s["source"], s["name"]))
    return out

def _add_skill(md_path, source, out, seen):
    key = (source, os.path.basename(os.path.dirname(md_path)))
    if key in seen:
        return
    seen.add(key)
    name = os.path.basename(os.path.dirname(md_path))
    desc = ""
    try:
        with open(md_path, "r", encoding="utf-8", errors="replace") as f:
            head = f.read(8192)
        m = _FM_RE.match(head)
        if m:
            fm = m.group(1)
            nm = re.search(r"^name:\s*(.+)$", fm, re.M)
            if nm:
                name = nm.group(1).strip()
            # v3.5.310：块标量（description: | 多行折叠）走共享解析——单行正
            # 则只会抓到「|」一个字符（HikLink-claw-cli 实锤）
            from src.harness.skills_repo import _fm_desc
            desc = _fm_desc(fm)
    except OSError:
        pass
    out.append({"name": name, "desc": desc, "source": source})
