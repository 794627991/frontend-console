# -*- coding: utf-8 -*-
"""文档监视：AI 在工具内生成了文档，工具自己把它在右侧面板打开（用户令）。

用户原话：「只要是在工具内生成任何相关文档，必须侧边栏打开，给用户看！否则我们的
AI 文件就失去了一半的价值，不可能让用户每次手动开吧？边做边看是关键使用场景」
「能打开显示的都要，甚至图片都可以」「只打开最后一个」。

为什么不能靠提示词：同日实测——系统提示与八个内置技能都写了「边做边看」，AI 做一份
18 页 PPT 仍然全部做完才回复、面板一次都没开。提示词管「说了什么」，管不了「做没
做」。所以「必须」落在工具身上：harness 看得见 AI 的每一次工具调用与返回（claude 的
stream-json），文档一落盘就由这里发现并打开。AI 主动调 open_document 只负责「面板正
显示别的文档时切回这一份」，show_in_viewer 负责定位给人看。

怎么认定「AI 刚生成了一份文档」——不猜，用文件系统核实。候选来自文本：这次的输入、
输出，以及本回合早先写入的脚本正文（Write / Edit 的内容、Bash 命令里的 heredoc——
输出路径多半写在脚本里）。三级时刻：

1. **这次调用期间落盘的**（高置信）：工具调用到达时记下 t0，返回到达时候选的修改
   时间不早于 t0。这一级没核实到新的，再对会话目录及其一级子目录限时扫一遍
   （`soffice --convert-to pdf a.pptx` 的产物名在命令行里根本不出现）；同一个事件里
   几个结果同时到达只扫一次。
2. **本回合内落盘的**（后台任务的产物）：`run_in_background` 的 Bash 启动即返回，
   文档几十秒后才落盘——按调用起点永远扫不到。所以本回合的脚本 / 命令里出现过的
   路径留一份，之后每次工具返回都按**回合起点**再核实一次。这一级只看这些路径、
   不扫目录：按回合起点扫会把用户自己这段时间存进会话目录的文件也算进来。
3. 回合结束兜底：AI 最终回复里点名了回合内落盘的文档——把它切回面板（中途的质检
   PDF 会把面板从交付物身上切走，最后一步往往只是清理、没有新文件落盘）；没点名的
   看回合候选，再按回合起点扫一次目录（产物在二级目录、任何文本里都没给路径的，
   只有这一步能发现）。

**只读的调用不算产出**（用户报的 bug：另一个会话刚改过的文档，被这个会话里
一条 `ls` / `grep` 的输出开到了当前面板上）。能**确定**这次调用只读的——Read / Grep / Glob
这类只读工具；Bash 里整条命令都是 ls / cat / grep / find / git log 这类纯读命令（按白名单
判，带重定向、命令替换、拿不准的一律不算）——它的输入与输出里出现的路径只记作「本回合
读到过」：不当产出候选、不进回合候选、不触发目录扫描；它的返回只做一件事——把本回合
写类调用点过名的路径按回合起点再核实一次（后台任务的产物，第 2 级）。目录扫描与最终
回复点名这两级都跳过「本回合读到过、本会话的写类文本里从没点过名、而且这一版落盘在本
回合第一次写盘**之前**」的路径（在那之后落盘的分不清是谁的，照旧——脚本生成了文档而输出
里没打印路径、AI 随后 find 看到它并在回复里点名的，就是本会话的产物）；这一回合没有写盘
的调用（在飞的也算有）时，回合结束不扫目录。判不准的调用一律照旧（宁可多开，不漏开）。
残余：别的会话在本会话这一回合**开始写盘之后**才改的文档，本会话又恰好在回复里点了它的
名、或它在会话目录的一级子目录里被回合结束的扫描扫到——分不清是谁落的盘，照旧会开。
要根治得另做「文档归属记录」。

**会话目录就是用户主目录时不扫目录**（新建会话不选项目时就是这样）——那等于盯着
桌面 / 文档 / 下载，用户自己存的文件会被当成 AI 的产物打开。Office 锁文件、隐藏
文件、构建输出目录（dist 等）也不算。

**截图调用不算产出**（用户令「浏览器截图就不要AI自动打开了」「应该拦截的是：AI浏览器截图本身
生成的 png，不被自动打开，而不是依靠白名单文件夹」）：AI 浏览器截图是工具自己落盘的 png，
每张都是新文件——工具返回里的「已保存: …shot_*.png」、以及 CLI 把图回给模型时在 tool-results
下落的那份 blob png（文本里的 `[Image: source: …]`）都会被当成「刚生成的文档」打开。认的是
**发起调用本身**：`browser_screenshot` / `devtools_screenshot`（带 mcp 前缀也算），以及
`browser_run` 里带了 screenshot 步骤的——它们的输入与输出里出现的路径只记作「本回合读到过」
（与只读调用同一路，不进候选、不进回合候选、不扫目录），不写盘调用也要记；AI 要给人看就
自己调 open_document（那一条路不经过这里）。

候选必须存在、体积在面板上限内。UNC 写法（反斜杠双斜开头的主机共享路径）与设备名不碰。
**映射的网络盘（盘符形态）照常核实**（用户令「无条件在旁边使用AI文件打开让用户看到」
——项目常就放在网络盘上，整个关掉等于那儿永远不自动打开）：只是访问它的那一下放到后台
线程里做，事件线程只等一小会儿——盘符断了，stat 会等满一轮 SMB 超时，而核实跑在会话的
事件线程上。超时就当这一级没核实到，并给那个位置记一笔、一阵子内不再去碰（连续超时
越久不碰得越久，跑成一次就清零）；UNC 不放是因为面板那一侧本来就不收（doc_store.validate_path）。
只认 doc 域
说的自动打开的类型（注入的 exts：`doc_tools.AUTO_OPEN_EXTS`——底表 doc_anchor.EXT_KIND
减去面板渲染不了的旧格式与 CSV，再减去纯文本类 txt / json：面板能显示它们，但一律不
自动打开，用户令「太容易误报」）。类型里没有的，这里从抽路径到扫目录都
不会成为候选——不存在「点了名就开」的旁路。

「只打开一个」：前端 AI 文档标签是单例，后到的换掉先到的——面板里始终是最新那一份。
三条细化：

- **交付物优先于次要产物**：同一回合里已有交付物（Word / PPT / Excel / PDF / Markdown）
  落盘之后，图片不把面板切走——否则一份 PPT 做完，面板停在最后一张质检图上
  （用户令：「收窄成『同回合已有交付物文档时不顶走』」）。回复里点名了图片
  的除外：点名的图片多半就是交付物。
- 同一份文件每改一次就再打开一次（修改时间变了才算），用户看到的是当时那一版。
  面板那边对同一路径只复用已装好的实例，所以打开请求带着版本号，前端据此重新装载
  （doc/view/core.js 的 syncTo）；这里改了版而面板不重载，「边做边看」就是空的。
- 待打开的只留最新的一份：面板本来就只显示最新那一份，旧版逐个开过去，用户回来
  看到的是一场旧版幻灯片。

常驻、没有开关；doc 域不在（exts 为空）时整块静默关闭。打开由一条懒启动的 daemon
线程做：不挡会话的事件循环。那条线程空闲够久自己退出、会话关闭时被叫停——常驻的
话它会把整个会话对象拖在内存里回收不掉。打不开只记日志，不许打断会话；没开成多半
是暂时的（面板正在重载），之后再碰到同一版会再试一次，每一版只多给这一次——
持久性的失败不值得每次核实都再等一轮超时。本模块**不 import doc 域的任何东西**：
扩展名集合与打开入口都由 HarnessSession 注入（harness → doc 是跨进程按需依赖，见
src/doc/doc_tools.py 文件头的说明）。纯逻辑、可注入时钟，单测在 tests/test_doc_watch.py。

路径有两种形态，别混：**键**是 `os.path.normcase` 后的小写（去重、比对用），**原样
路径**保留大小写（传给面板显示——传小写过去，面板标题就是 `d:\\...\\deck.pptx`）。
"""
import bisect
import collections
import json
import ctypes
import functools
import logging
import os
import re
import threading
import time

from src.app_state import reject_win_devpath

log = logging.getLogger(__name__)

# 单段工具文本的抽取上限（字符）：再大就整段跳过。抽取跑在会话的事件线程上，这个数
# 就是「一次抽取最长卡多久」的来源——按扩展名为锚的扫描与长度成正比：实测
# 2MB 全是 `a.png ` 的洪水要 1.4 秒，256KB 以内最坏约 0.2 秒，
# 与目录扫描的预算同量级。粒度是「一段文本」：写文件工具的路径字段与正文是两个字符串，
# 超长的正文被跳过不影响路径字段；被跳过的那一段里若真写了产物路径，还有回合候选与
# 目录扫描两级兜底。
MAX_TEXT = 256_000
MAX_CANDS = 200             # 单段文本抽出的候选上限
MAX_CALLS = 256             # 在飞的工具调用登记上限（后台任务长期不返回时防无界增长）
MAX_TURN_PATHS = 400        # 本回合脚本 / 命令里出现过的候选路径上限（淘汰最旧的）
MTIME_EPS = 2.0             # 修改时间的容差（FAT 卷 2 秒精度）
MAX_BYTES = 100 * 1024 * 1024    # 与面板的单文件上限一致（doc_store.MAX_FILE_BYTES）。这是**预筛**：
                                 # 文本（md）的上限更小（doc_store.MAX_TEXT_BYTES），
                                 # 这里不细分——预筛放过的由打开入口再判一次（doc_tools.open_in_panel
                                 # → validate_path），判不上只记日志、不动面板。本模块不 import doc 域，
                                 # 别为了这件事去读那边的常量
SCAN_BUDGET = 0.25          # 会话目录限时扫描的秒数
NET_WAIT = 0.6              # 事件线程等一次网络位置访问最多多久（秒）
NET_BACKOFF = (2.0, 10.0, 60.0)   # 网络位置连续超时之后不再去碰它的时长：第 1、2、3 次起
# 不进的目录：依赖与版本库（名字原样）、构建输出（dist / coverage——`npm run build` 出来的
# 图标与截图不是给用户看的产物）。以点开头的隐藏目录另判
SKIP_DIRS = frozenset(("node_modules", "__pycache__", "venv", ".venv", ".svn", ".hg",
                       "dist", "coverage"))
MAX_SPAN = 600               # 一条路径样的串最长认多少字符（向前找盘符起点的窗口）
IDLE_EXIT = 60.0            # 打开线程空闲多少秒自己退出
# 把文件内容写进磁盘的工具：正文里多半写着输出路径，相对路径按脚本所在目录再解析一次
EDIT_TOOLS = frozenset(("Write", "Edit", "MultiEdit", "NotebookEdit"))

Cand = collections.namedtuple("Cand", "raw bases")     # bases：相对路径的额外解析基准（脚本所在目录）

# ---- 只读的调用（文件头「只读的调用不算产出」）----
# 这些工具只读不写：输入与输出里出现的路径一律只是「读到过」
READ_ONLY_TOOLS = frozenset(("Read", "Grep", "Glob", "LS", "NotebookRead", "WebSearch",
                             "WebFetch", "TodoRead", "AskUserQuestion"))
# 截图调用：自己的输出只是截图文件与 CLI 的 blob，不是给用户看的文档（文件头「截图调用不算产出」）
SCREENSHOT_TOOLS = frozenset(("browser_screenshot", "devtools_screenshot", "browser_run"))
# Bash 的命令整条都是这些时才算只读：它们只把结果打到标准输出、没有写文件的选项（带选项
# 会写 / 会执行别的命令的几个另判，见 _read_only_simple）。**拿不准的不列**：python / node /
# awk / tee / xargs 都算写盘，行为与从前一样。`cd` / `echo` / `sleep` 在列是因为 AI 常拿它们
# 与读命令连写。sed 的 `w` 命令（往文件里写）这里不判：真用它写了文档，漏开的正是那份文档
READ_ONLY_CMDS = frozenset((
    "ls", "dir", "cat", "tac", "head", "tail", "wc", "nl", "grep", "egrep", "fgrep", "findstr",
    "rg", "find", "stat", "file", "diff", "cmp", "comm", "pwd", "which", "where", "whereis",
    "type", "tree", "du", "df", "basename", "dirname", "realpath", "readlink", "echo", "printf",
    "true", "false", "test", "[", "date", "whoami", "hostname", "uname", "id", "sort", "uniq",
    "cut", "tr", "fold", "fmt", "rev", "paste", "join", "expand", "unexpand", "column", "od",
    "xxd", "hexdump", "strings", "md5sum", "sha1sum", "sha256sum", "cksum", "printenv", "seq",
    "sleep", "cd", "jq", "ps", "tasklist", "netstat", "ipconfig", "systeminfo", "git", "sed",
))
GIT_READ_ONLY = frozenset(("status", "log", "diff", "show", "blame", "rev-parse", "ls-files",
                           "ls-tree", "cat-file", "describe", "grep", "shortlog"))
# 带 `-o` / `--output` 就把结果写进文件的
_OUTPUT_OPT_CMDS = frozenset(("sort", "tree"))
# 这些选项会执行别的命令、或把结果写进文件：带着它就不算只读（按前缀认，`--pre-glob` 也挡）
_RUN_OR_WRITE_OPTS = {
    "rg": ("--pre", "--hostname-bin", "--pager"),
    "sort": ("--compress-program",),
    "git": ("--output",),          # git log / diff --output=<文件>
    "file": ("--compile", "-C"),   # 把 magic 规则编译成文件
}
_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_DURATION = re.compile(r"\d+(?:\.\d+)?[smhd]?", re.I)
_TIMEOUT_OPTS = frozenset(("--preserve-status", "--foreground", "-v", "--verbose", "-n",
                           "--no-notify"))


def _steps_of(texts):
    """从 texts（input 字典 / JSON 字符串 / 步骤列表）里取 browser_run 的 steps。取不到返回 None。"""
    if isinstance(texts, dict):
        steps = texts.get("steps")
    elif isinstance(texts, str):
        try:
            obj = json.loads(texts)
        except ValueError:
            return None
        steps = obj.get("steps") if isinstance(obj, dict) else obj
    elif isinstance(texts, (list, tuple)):
        steps = texts
    else:
        return None
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except ValueError:
            return None
    return steps if isinstance(steps, list) else None


def _is_screenshot_step(st):
    return isinstance(st, dict) and str(st.get("op") or "") == "screenshot"


def is_screenshot_call(name, texts):
    """这次调用是不是 AI 浏览器的截图（文件头「截图调用不算产出」）。工具名可能带
    MCP 前缀（mcp__serial-console-pro__browser_screenshot）：取最后一段。browser_run
    只有步骤里有 screenshot 才算。texts 可以是 input 那个字典、JSON 字符串、或步骤列表。"""
    short = str(name or "").rsplit("__", 1)[-1]
    if short not in SCREENSHOT_TOOLS:
        return False
    if short != "browser_run":
        return True
    steps = _steps_of(texts)
    if not steps:
        return False
    return any(_is_screenshot_step(st) for st in steps)


def is_mixed_screenshot_call(name, texts):
    """browser_run 里既有 screenshot 又有别的步骤：只把截图产物当图片过滤，
    不能因为带了截图就把整次调用的页面文本里的文档路径全当截图产物。"""
    short = str(name or "").rsplit("__", 1)[-1]
    if short != "browser_run":
        return False
    steps = _steps_of(texts)
    if not steps:
        return False
    has_shot = any(_is_screenshot_step(st) for st in steps)
    has_other = any(isinstance(st, dict) and not _is_screenshot_step(st) for st in steps)
    return has_shot and has_other


def is_read_only_call(name, texts):
    """这次工具调用能不能确定是只读的（文件头「只读的调用不算产出」）。只认两种：只读的
    工具；Bash 且整条命令都是纯读命令。texts 是 input 那个字典时只看它的 `command`
    （`description` 是自然语言，掺进来判不了）；测试里直接给字符串或字符串列表也行。
    拿不准、判不了 → False（照旧当写盘的看）。"""
    if name in READ_ONLY_TOOLS:
        return True
    if name != "Bash":
        return False
    if isinstance(texts, dict):
        cmd = texts.get("command")
    elif isinstance(texts, str):
        cmd = texts
    else:
        cmd = "\n".join(_strings(texts)[:3])
    if not isinstance(cmd, str) or not cmd.strip():
        return False
    try:
        parts = _split_shell(cmd)
        return parts is not None and all(_read_only_simple(p) for p in parts)
    except Exception:
        return False


def _split_shell(cmd):
    """一条 shell 命令切成简单命令：引号外的 && || ; | & 与换行是边界，引号里的一切原样
    留着。引号外的重定向到文件（`>` `>>` `<>`，`>&` 后面不是描述符的也算）、命令替换与
    进程替换（`$(`、反引号、`<(`、`>(`）、没闭合的引号、拿不准的转义 → None：不能
    确定只读。注释（引号外的 #）到行尾不要。"""
    out, cur = [], []
    i, n = 0, len(cmd)
    quote = None                     # 当前在哪种引号里：' "
    while i < n:
        c = cmd[i]
        if quote == "'":             # 单引号里全是字面，连反斜杠也是
            if c == "'":
                quote = None
            cur.append(c)
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            nxt = cmd[i + 1]
            if nxt == "\n":          # 续行
                i += 2
                continue
            if quote != '"' and nxt not in " \t'\"\\":
                return None          # 引号外的 \c 是「c」：`-e\xec` 就是 -exec
            cur.append(c)
            cur.append(nxt)
            i += 2
            continue
        if c == "`" or cmd.startswith("$(", i) or cmd.startswith("<(", i) or cmd.startswith(">(", i):
            return None
        if quote == '"':
            if c == '"':
                quote = None
            cur.append(c)
            i += 1
            continue
        if c in "'\"":
            quote = c
            cur.append(c)
            i += 1
            continue
        two = cmd[i:i + 2]
        if two in ("&&", "||", "|&", ";;", ";&", ";;&"):
            out.append("".join(cur))
            cur = []
            i += 2
            continue
        if c in ";|&\n":
            out.append("".join(cur))
            cur = []
            i += 1
            continue
        if c == "#" and (not cur or cur[-1] in " \t"):
            j = cmd.find("\n", i)
            if j < 0:
                break
            i = j                    # 换行留给下一轮当边界
            continue
        if c == "<" and two == "<>":  # 以读写方式打开：会建出空文件
            return None
        if c == ">":
            if two != ">&":
                return None          # 写文件（>> 与 &> 也在这支里）
            j = i + 2
            while j < n and cmd[j] in " \t":
                j += 1
            k = j
            while k < n and cmd[k].isdigit():
                k += 1
            if k == j or (k < n and (cmd[k].isalnum() or cmd[k] in "_-./\\")):
                return None          # `>&file` 也是写文件
            cur.append(cmd[i:k])     # `2>&1`：描述符之间复制，不碰文件
            i = k
            continue
        cur.append(c)
        i += 1
    if quote:
        return None                  # 引号没闭合
    out.append("".join(cur))
    return out


def _words(s):
    """一条简单命令按空白切词（引号里的空白不算），引号原样留着。_split_shell 已经挡掉
    了命令替换与没闭合的引号，这里只剩引号与转义；转义掉的引号 / 空格去掉反斜杠直接
    进词（不再当引号看）。"""
    out, cur, quote = [], [], None
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if quote == "'":
            if c == "'":
                quote = None
            cur.append(c)
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            nxt = s[i + 1]
            if nxt == "\n":
                i += 2
                continue
            if quote == '"':         # 双引号里 \c 多半原样留着（Windows 路径里的反斜杠）
                cur.append(c)
            cur.append(nxt)
            i += 2
            continue
        if quote == '"':
            if c == '"':
                quote = None
            cur.append(c)
            i += 1
            continue
        if c in "'\"":
            quote = c
            cur.append(c)
            i += 1
            continue
        if c.isspace():
            if cur:
                out.append("".join(cur))
                cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    out.append("".join(cur))
    return out


def _unquote(word):
    """去掉外层引号；里面还夹着引号的词（`l"s"`、`"-exe"c`）拼出来是什么说不准 → None。"""
    if len(word) >= 2 and word[0] == word[-1] and word[0] in "'\"":
        word = word[1:-1]
    return None if ("'" in word or '"' in word) else word


def _read_only_simple(s):
    """一条简单命令（_split_shell 切出来的，没有管道 / && / 重定向）是不是只读的。"""
    words = _words(s)
    i = 0
    while i < len(words):            # 环境变量赋值前缀：`LANG=C grep …`
        w = _unquote(words[i])
        if w is None or not _ASSIGN.match(w):
            break
        i += 1
    if i >= len(words):
        return True                  # 只有赋值，什么也不执行
    head = _unquote(words[i])
    if head == "timeout":
        i += 1
        timed = False
        while i < len(words):
            w = _unquote(words[i])
            if w in _TIMEOUT_OPTS:
                i += 1
                continue
            if w is not None and not timed and _DURATION.fullmatch(w):
                timed = True
                i += 1
                continue
            break
        if not timed:
            return False             # 没给时长：后面的词是什么说不准
    elif head in ("nohup", "command"):
        i += 1
    if i >= len(words):
        return False
    name = _unquote(words[i])
    if name is None:
        return False
    low = name.lower()
    if low.endswith(".exe"):
        low = low[:-4]
    if low not in READ_ONLY_CMDS:
        return False
    args = [_unquote(w) for w in words[i + 1:]]
    if any(a is None for a in args):
        return False
    if any(a.startswith(o) for o in _RUN_OR_WRITE_OPTS.get(low, ()) for a in args):
        return False                 # 先于下面各支：它们各有提前返回
    if low == "git":                 # 第一个不是选项的词才是子命令；-C / -c 的参数会被当成它，落在名单外
        return next((a in GIT_READ_ONLY for a in args if not a.startswith("-")), True)
    if low == "find":
        return not any(a.startswith(("-exec", "-ok", "-delete", "-fprint", "-fls")) for a in args)
    if low in _OUTPUT_OPT_CMDS:
        return not any(a == "-o" or a.startswith(("-o", "--output")) for a in args)
    if low == "sed":                 # 就地改写是写盘：-i、-i.bak、合写的 -ni、--in-place
        return not any(a.startswith("--in-place") or
                       (a.startswith("-") and not a.startswith("--") and "i" in a[1:].split(".", 1)[0])
                       for a in args)
    return True


@functools.lru_cache(maxsize=4)
def _patterns(exts):
    """几种写法各一个正则。exts 是元组，按它缓存。可含空格的绝对路径不在这里——
    从盘符向后匹配的话，一行里几十万个 `D:\\` 开头却没有受支持扩展名时是平方级
    （非贪婪也要一路试到上界）；改在 _extract 里以扩展名为锚向前找，见那里。"""
    e = "|".join(re.escape(x) for x in sorted(exts, key=len, reverse=True))
    end = r"(?![A-Za-z0-9]|\.[A-Za-z0-9])"      # report.pptx.bak 不算；a.pptx1 也不算
    bare = r"(?<![\w./\\:\-])"                  # 路径起点：前面不是标识符 / 分隔符 / 冒号
    # 扩展名锚：一处受支持的扩展名到此为止
    ext_at = re.compile(r"\.(?:%s)%s" % (e, end), re.I)
    # 带引号 / 反引号的（可含空格）：整段引号内容就是路径
    quoted = re.compile(r"""["'`]([^"'`\r\n]{1,1000}?\.(?:%s))["'`]""" % e, re.I)
    # 带盘符、不含空格的绝对路径（遇到空白即停，所以每个起点只有几步）
    absolute = re.compile(bare + r"[A-Za-z]:[\\/][^\s\"'`<>|*?]{0,600}?\.(?:%s)%s" % (e, end), re.I)
    # Git Bash 的盘符形态 /c/out/a.pptx：只认「斜杠 + 单字母 + 斜杠」开头的那一种。URL 的
    # 路径段（https://h/c/x.pdf 里的 /c/x.pdf）前面是字母，被起点断言挡在外面
    msys = re.compile(bare + r"/[A-Za-z]/[^\s\"'`<>|*?()\[\]{},;=]{1,400}?\.(?:%s)%s" % (e, end), re.I)
    # 不带盘符、不含空格的：相对路径，或被引号 / 空格包着的文件名（prs.save("deck.pptx")）。
    # 段内不许反斜杠、也不许正斜杠（分隔符只在段之间）——否则 `a\b.pptx` 会被当成
    # 一个文件名、`http://h/x.pdf` 整串成了一个「相对路径」；不许等号——
    # `--out=v1.pptx` 整段吞成一个文件名就找不到真路径了；不许冒号——Windows 文件名
    # 本来就没有冒号，`127.0.0.1:8000/x.pdf` 里的 `8000/x.pdf` 不是路径
    seg = r"[^\s\"'`<>|*?()\[\]{},;=:/\\]+"
    relative = re.compile(bare + r"(?:\.{1,2}[\\/])?%s(?:[\\/]%s)*\.(?:%s)%s" % (seg, seg, e, end), re.I)
    return ext_at, quoted, absolute, msys, relative


_DRIVE_AT = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]")
_SPLIT = re.compile(r"[\\/]")
_MSYS = re.compile(r"^/([A-Za-z])/(.*)$", re.S)
# 开头的一串非 ASCII 字符：自然语言紧贴文件名时（「已生成deck.pptx」）去掉它才是文件名。
# 中文文件名（「已生成方案.pptx」）分不出哪段是前缀，那种靠目录扫描兜底
_NON_ASCII_HEAD = re.compile(r"^[^\x00-\x7f]+")


class DocWatch:
    """一个会话一个。方法只在会话的事件线程与发消息线程里调，内部有锁。"""

    def __init__(self, cwd, exts, image_exts, opener, now=time.time):
        self._cwd = os.path.abspath(cwd or ".")
        self._exts = tuple(sorted(set(exts or ())))
        self._ext_set = frozenset(self._exts)
        self._images = frozenset(image_exts or ())
        self._opener = opener
        self._now = now
        self._lock = threading.RLock()
        self._idle = threading.Condition(self._lock)
        # 在飞的工具调用：tool_use_id → {"t0": 开始时刻, "cands": [Cand]}
        self._calls = collections.OrderedDict()
        # 本回合脚本 / 命令里出现过的候选：小写键 → 原样路径
        self._turn_paths = collections.OrderedDict()
        self._turn_t0 = now()          # 本回合（两条用户消息之间）的起点
        self._turn_office = False      # 本回合已有交付物落盘：之后的次要类型不切走面板
        # 在飞的只读调用（文件头「只读的调用不算产出」）：tool_use_id → 返回时认出它、不看它的输出
        self._ro_ids = collections.OrderedDict()
        # 在飞的截图调用（文件头「截图调用不算产出」）：tool_use_id 在表里就认、返回时的路径记进 _shot_paths
        self._shot_ids = collections.OrderedDict()
        # 无 tool_use_id 的调用：按到达顺序记种类（shot / mixed / ro / write），
        # 返回也没 id 时从队头配对——截图/混合/只读不落候选，混着别的无 id 调用也不串
        self._anon_kind = collections.deque()
        # 截图调用产出的路径：小写键。跨回合留着（截图与回复兜底之间隔着更多调用），
        # 上限同上、淘汰最旧的
        self._shot_paths = collections.OrderedDict()
        self._seen_read = collections.OrderedDict()   # 本回合只在只读调用里见过的路径：小写键
        self._mine = collections.OrderedDict()        # 本会话写类调用的输入 / 输出里见过的路径：小写键，跨回合
        # 本回合第一次写盘调用的开始时刻（判不准的调用也算写盘；None：这一回合还没写过盘）。
        # 「一份文档是不是本会话这一回合产出」看它：在这一刻之前就落盘的那一版不可能是——
        # 之后落盘的分不清是谁的，照旧
        self._first_write = None
        self._opened = {}              # 小写键 → 打开它时的修改时间
        self._retries = {}             # 小写键 → 已经替它重试过的那一版（修改时间）
        self._pending = collections.deque()    # 待打开的那一份 (原样路径, 修改时间)：只留最新的
        # 最后排进队列的那一份 (小写键, 修改时间)：回合兜底据此判断面板里是不是它的这一版
        self._last = None
        self._cased = {}               # 小写键 → 这一回合第一次见到的原样写法
        self._busy = 0
        self._thread = None
        self._stopping = False         # 会话已关闭：不再打开
        # doc 域不在（exts 为空）、没有打开入口：整块关闭，零成本空转。会话目录在映射的
        # 网络盘上照常监视（文件头「映射的网络盘」）；UNC 写法在 _resolve 与 _scan 里各挡一道
        self._enabled = bool(self._exts) and callable(opener)
        self._net_wait = NET_WAIT
        self._net_bad = {}           # 网络位置 → [连续超时的次数, 到什么时候不再去碰]
        self._patterns = _patterns(self._exts) if self._exts else ()
        # 用户主目录：会话目录就是它（新建会话不选项目时是这样）时不扫目录，见 _scan
        self._home = _user_home()

    # ---- 事件入口（HarnessSession 调）----

    def on_tool_use(self, tool_use_id, name, texts, script_dir=None):
        """assistant 事件里的一个 tool_use 块到达：记下开始时刻、抽输入里的候选。
        Write / Edit 的正文与 Bash 的命令另留一份到本回合候选（之后每次工具返回都会
        按回合起点再核实——后台任务的产物靠它）。texts：这次调用的输入——字符串、
        字符串列表、或 input 那个字典都行，嵌套的字符串值也收（MultiEdit 的正文在
        edits[].new_string 里，只看顶层会整段漏掉）；script_dir：写文件类工具的目标
        所在目录——输入里相对它的产物路径，这次调用的在飞候选与本回合候选都带着它。
        id 为空的块（流式未完成）只记回合候选。只读的调用（is_read_only_call）另走一路：
        不登记在飞、不进回合候选，输入里的路径只记作「读到过」。"""
        if not self._enabled or self._stopping:
            return
        with self._lock:
            raws = self._extract(_strings(texts))
            if is_screenshot_call(name, texts):
                mixed = is_mixed_screenshot_call(name, texts)
                if tool_use_id:
                    self._shot_ids[tool_use_id] = 'mixed' if mixed else None
                    while len(self._shot_ids) > MAX_CALLS:
                        self._shot_ids.popitem(last=False)
                else:
                    self._anon_kind.append('mixed' if mixed else 'shot')
                    while len(self._anon_kind) > MAX_CALLS:
                        self._anon_kind.popleft()
                self._note_read(raws)
                return
            if is_read_only_call(name, texts):
                if tool_use_id:
                    self._ro_ids[tool_use_id] = None
                    while len(self._ro_ids) > MAX_CALLS:
                        self._ro_ids.popitem(last=False)
                else:
                    self._anon_kind.append('ro')
                    while len(self._anon_kind) > MAX_CALLS:
                        self._anon_kind.popleft()
                self._note_read(raws)
                return
            if self._first_write is None:
                self._first_write = self._now()
            # 相对 file_path 按会话目录补全（不是本进程的工作目录——那是安装目录）；
            # 其余工具没有额外的解析基准
            bases = ((os.path.normpath(os.path.join(self._cwd, script_dir or "")),)
                     if name in EDIT_TOOLS else None)
            if tool_use_id and tool_use_id not in self._calls:
                # 在飞表里的候选**也要带着脚本目录**：工具返回时先按「这次调用的输入」
                # 核实，核实不到才轮到目录扫描——扫描只进一级子目录，进不去深层脚本
                # 目录，而且扫到别的文档就打开它、就此返回。不带的话深层脚本里点名的
                # 产物这一级永远认不出来，同一时刻会话根下落了别的文档，面板就停在
                # 那份上
                self._calls[tool_use_id] = {"t0": self._now(), "cands": [Cand(r, bases) for r in raws]}
                while len(self._calls) > MAX_CALLS:
                    self._calls.popitem(last=False)
            if not tool_use_id:
                self._anon_kind.append('write')
                while len(self._anon_kind) > MAX_CALLS:
                    self._anon_kind.popleft()
            if not raws:
                return
            self._note_mine(raws, bases)
            if bases is None and name != "Bash":
                return
            for r in raws:
                for p in self._resolve(r, bases):
                    self._turn_paths[os.path.normcase(p)] = p
            excess = len(self._turn_paths) - MAX_TURN_PATHS
            for k in list(self._turn_paths)[:max(excess, 0)]:
                del self._turn_paths[k]

    def on_tool_result(self, tool_use_id, text):
        """一个 tool_result 块；同一个事件里的几个块走 on_tool_results（只扫一次目录）。"""
        self.on_tool_results([(tool_use_id, text)])

    def on_tool_results(self, items):
        """user 事件里的 tool_result 块到达（一批）：每个块先看它那次调用期间有没有
        文档落盘；一批里一个都没核实到，才对会话目录扫**一次**——原先每个块各扫一遍，
        并行调用的十个结果同时返回就是十次扫描、事件线程被占住十份预算。还没有，再看
        各块的文本候选与本回合候选里回合内落盘的（后台任务的产物）。没见过的调用
        （监视中途启用、或事件里缺块）只有后两级。只读调用的返回（凭 id 认）也走后两级
        里的**后一级**：不看它的输出、不扫目录，只把回合候选按回合起点核实一次。扫出来
        的与本会话没关系的文档由 _own 去掉。"""
        if not self._enabled or self._stopping or not items:
            return
        with self._lock:
            rest = []
            for tid, text in items:
                cands = [Cand(r, None) for r in self._extract([text])]
                if tid and tid in self._shot_ids:
                    _sv = self._shot_ids.pop(tid, None)
                    if _sv == 'mixed':
                        # 混合步骤的 browser_run：只把图片当截图产物，页面文本里的文档照常走
                        self._note_shot([c.raw for c in cands if self._is_image(c.raw)])
                        rest.append((None, [c for c in cands if not self._is_image(c.raw)]))
                        continue
                    self._note_shot([c.raw for c in cands])
                    continue
                if not tid and self._anon_kind:
                    _ak = self._anon_kind.popleft()
                    if _ak == 'shot':
                        self._note_shot([c.raw for c in cands])
                        continue
                    if _ak == 'mixed':
                        self._note_shot([c.raw for c in cands if self._is_image(c.raw)])
                        rest.append((None, [c for c in cands if not self._is_image(c.raw)]))
                        continue
                    if _ak == 'ro':
                        self._note_read([c.raw for c in cands])
                        rest.append((None, []))
                        continue
                    # 'write'：落到下面的普通写类分支
                if tid and tid in self._ro_ids:
                    self._ro_ids.pop(tid, None)
                    self._note_read([c.raw for c in cands])
                    rest.append((None, []))
                    continue
                call = self._calls.pop(tid, None) if tid else None
                if call is None and self._first_write is None:
                    self._first_write = self._turn_t0    # 没见过的调用：说不准它什么时候开始的，按最早算
                self._note_mine([c.raw for c in cands], None)
                found = self._fresh(call["cands"] + cands, call["t0"]) if call else []
                if found:
                    self._open_best(found)
                else:
                    rest.append((call, cands))
            if not rest:
                return
            since = min((c["t0"] for c, _k in rest if c), default=None)
            found = self._own(self._scan(since)) if since is not None else []
            if found:
                self._open_best(found)
                return
            turn = [Cand(p, None) for p in self._turn_paths.values()]
            for _c, cands in rest:
                found = self._fresh(cands + turn, self._turn_t0)
                if found:
                    self._open_best(found)

    def on_result_text(self, text):
        """result 事件（AI 的最终回复）：兜底。
        回复里点名了回合内落盘的文档（多半就是交付物）：把它切回面板——中途的质检
        PDF、渲染图会把面板从它身上切走，最后一步往往只是清理、没有新文件落盘，面板
        就停在中间物上。点名的里有交付物就取其中最新的；没有交付物时也取其中最新的
        那一个，但只有它是**图片**才强行切过来（点名的图片多半就是交付物，不受「本
        回合已有交付物则次要类型不切走」的限制（用户令「同回合已有交付物
        文档时不顶走」）。只在本回合后来
        排过别的文档时才做：最后排的就是它的**这一版**，面板里多半已是它，不动（用户
        自己切到别处去看时不该被拽回来；版本不同就不算——上一回合开过旧版，这一回合
        改了版却没被中途核实到的，要在这里补开）。没点名的：回合候选里回合内落盘
        的，再看目录里回合内落盘的。点名的与扫出来的都先过 _own：本回合只在只读调用里
        见过、本会话从没写过它的名字、而且这一版落在本回合第一次写盘之前的，不算（文件头
        「只读的调用不算产出」）。这一回合没有写盘的调用（在飞的也算有）时，目录不扫——
        里面新落的盘不是本会话的。"""
        if not self._enabled or self._stopping:
            return
        with self._lock:
            named = self._own(self._fresh([Cand(r, None) for r in self._extract([text])],
                                          self._turn_t0))
            if named:
                deliver = [f for f in named if not self._is_minor(f[0])]
                best = max(deliver or named, key=lambda f: (f[1], f[0]))
                if self._last != (os.path.normcase(best[0]), best[1]):
                    self._opened.pop(os.path.normcase(best[0]), None)   # 同一版也再开：要的是切回来
                    # 点名的里没有交付物：选中的只能是图片（次要类型里只有它），强行切过来
                    self._open_best([best], force=not deliver)
                return
            cands = [Cand(p, None) for p in self._turn_paths.values()]
            found = self._fresh(cands, self._turn_t0)
            if not found and self._first_write is not None:
                found = self._own(self._scan(self._turn_t0))
            self._open_best(found)

    def _note_read(self, raws):
        """只读调用的输入 / 输出里出现的路径：记作「本回合读到过」（调用方持锁）。只记
        键：用它的地方是把它从扫描与点名的结果里去掉，用不着原样路径。"""
        for k in self._keys(raws, None):
            self._seen_read[k] = None
        self._trim(self._seen_read)

    def _note_shot(self, raws):
        """截图调用的输出里出现的路径：记作「截图产物」（调用方持锁）。各层级核实
        （_fresh 与 _scan）都跳过它们——之后回复点名、扫目录扫到也不开。"""
        for k in self._keys(raws, None):
            self._shot_paths[k] = None
        self._trim(self._shot_paths)

    def _note_mine(self, raws, bases):
        """写类调用的输入 / 输出里出现的路径：记作「本会话写过它的名字」（调用方持
        锁）。跨回合留着（上限同回合候选，淘汰最旧的）——上一回合启动的后台任务这一
        回合才落盘，它的路径只在这里；只读命令读到它时不能当成别人的文档。"""
        for k in self._keys(raws, bases):
            self._mine[k] = None
        self._trim(self._mine)

    def _keys(self, raws, bases):
        return [os.path.normcase(p) for r in raws for p in self._resolve(r, bases)]

    @staticmethod
    def _trim(paths):
        excess = len(paths) - MAX_TURN_PATHS
        for k in list(paths)[:max(excess, 0)]:
            del paths[k]

    def _own(self, found):
        """found（核实出来的 [(原样路径, 修改时间)]）里去掉「本回合只在只读调用里见过、本会话
        的写类文本里从没点过名、而且这一版落盘在本回合第一次写盘**之前**」的：那是别的会话
        或用户刚改的文档，被这里的一条 ls / grep 列了出来，不是本会话产出的（调用方持锁）。
        第一次写盘之后落盘的不去掉——脚本生成了文档、输出里没打印路径，AI 随后 find /
        git status 看到它、回复里点名它：那是本会话的产物，只是名字没在写类文本里出现过；
        落盘时刻与本会话的写盘重叠，分不清是谁的，照旧。"""
        if not self._seen_read:
            return found
        first = self._first_write
        return [f for f in found
                if os.path.normcase(f[0]) not in self._seen_read
                or os.path.normcase(f[0]) in self._mine
                or (first is not None and f[1] >= first - MTIME_EPS)]

    def _is_image(self, path):
        return os.path.splitext(path)[1].lstrip(".").lower() in self._images

    def _is_minor(self, path):
        """次要类型：图片。图片本身可以是交付物（出一张图），但同一回合里已有交付物
        落盘之后就不再切走面板。次要类型现在只有图片；哪天又有别的，在这里判。"""
        return self._is_image(path)

    def on_boundary(self):
        """用户消息边界：回合状态清零（与审计记账同一个口径——回合以用户的消息为界）。
        在飞的工具调用不清：后台任务会跨回合返回。"""
        with self._lock:
            self._turn_paths = collections.OrderedDict()
            self._turn_t0 = self._now()
            self._turn_office = False
            self._first_write = None
            self._seen_read = collections.OrderedDict()
            self._anon_kind.clear()      # 上一回合没回来的无 id 调用不再与下一回合配对
            self._opened = {}
            self._retries = {}
            self._cased = {}

    def close(self):
        """会话关闭：不再打开，叫醒打开线程让它退出（排队的不再开）。"""
        with self._lock:
            self._stopping = True
            self._pending.clear()
            self._idle.notify_all()

    def wait_idle(self, timeout=5.0):
        """等排队的打开全部做完（单测用）。"""
        with self._lock:
            return self._idle.wait_for(lambda: not self._pending and not self._busy, timeout)

    # ---- 抽取与核实 ----

    def _extract(self, texts):
        """从几段文本里抽出「以受支持的扩展名结尾」的路径样字符串（去重、保序、有上限）。"""
        out, seen = [], set()

        def add(raw):
            raw = raw.strip()
            head = _NON_ASCII_HEAD.match(raw)
            # 变体 = 去掉开头那串自然语言之后的：`已生成deck.pptx` → `deck.pptx`。
            # `已生成方案.pptx` 去完只剩 `.pptx`（没有主干），那种分不出文件名，不要
            variants = (raw, raw[head.end():]) if head and head.end() < len(raw) else (raw,)
            for i, r in enumerate(variants):
                if r and r not in seen and not (i and r.startswith(".")):
                    seen.add(r)
                    out.append(r)

        ext_at, quoted, absolute, msys, relative = self._patterns
        for t in texts:
            if not t or not isinstance(t, str) or len(t) > MAX_TEXT:
                continue
            checked = False               # 这段文本的盘符起点找过没有（有扩展名锚才找）
            for m in quoted.finditer(t):
                add(m.group(1))
            # 可含空格的绝对路径：以扩展名为锚，取它前面**最近**的盘符起点作为路径开头
            # （同一行、不超过 MAX_SPAN）。`python D:\\tools\\build.py --out D:\\out\\x.pptx`
            # 取到的是 D:\\out\\x.pptx，不会把前面的 build.py 吞进来；真有几个连在一起，
            # 由文件系统裁决哪个存在。盘符起点整段只找一遍、再用二分取最近的一个：
            # 每个锚各切一段窗口、各跑一遍 finditer的话，`ls` 出四十万个 .png 就是
            # 四十万个 600 字符的窗口——线性变成锚数 × 窗口
            for m in ext_at.finditer(t):
                if not checked:
                    checked = True
                    starts = [d.start() for d in _DRIVE_AT.finditer(t)]
                if not starts:
                    break                              # 这段里没有盘符形态：不存在这种路径
                i = bisect.bisect_right(starts, m.start()) - 1
                if i < 0:
                    continue
                s = starts[i]
                if m.start() - s > MAX_SPAN:
                    continue
                if "\n" in t[s:m.start()] or "\r" in t[s:m.start()]:
                    continue                          # 最近的起点在别的行上：更远的更不行
                add(t[s:m.end()])
            for m in absolute.finditer(t):
                add(m.group(0))
            for m in msys.finditer(t):
                add(m.group(0))
            for m in relative.finditer(t):
                add(m.group(0))
            if len(out) >= MAX_CANDS:
                break
        return out[:MAX_CANDS]

    @staticmethod
    def _expand(raw):
        """AI 文本里常见的两种写法：`~/out/a.pptx`（家目录）与 Git Bash 的盘符形态
        `/c/out/a.pptx`。**不展开环境变量**：文本里若出现 %变量%，拼进路径的可能是
        这个进程的密钥，而路径是会进日志的。"""
        if raw.startswith(("~/", "~\\")):
            return os.path.expanduser(raw)
        m = _MSYS.match(raw)
        if m:
            return m.group(1).upper() + ":\\" + m.group(2)
        return raw

    def _resolve(self, raw, bases):
        """候选字符串 → 原样的绝对路径（可能几个：相对路径按会话目录、再按脚本所在
        目录），按小写键去重。

        没有盘符的根相对写法（`/tmp/x.pdf`、`/out/a.pptx`）在本机不算绝对路径
        （Windows 上 os.path.isabs 只认带盘符 / UNC 的），于是走下面的拼接：落在会话
        所在盘的根下（`D:\\tmp\\x.pdf`）。Git Bash 里 /tmp 其实在家目录的 Temp 下，
        这里不去猜那种映射——多半不存在，不会误开；真要认得，让 AI 写盘符形态。"""
        if _net(raw):
            return []                                  # UNC：不碰（stat 会去连 SMB，面板也不收）
        raw = self._expand(raw)
        if _net(raw):
            return []
        # 设备名逐个组件查：reject_win_devpath 只看文件名，`ok\\CON\\a.pptx` 这种中间
        # 组件是设备名的过不了它——不去赌「中间的 CON 不是设备」，整条不碰
        if any(reject_win_devpath(part) for part in _SPLIT.split(raw)):
            return []
        # 映射的网络盘照常给出去：去不去 stat、等多久由 _fresh 管（_net_io）
        if os.path.isabs(raw):
            return [os.path.normpath(raw)]
        roots = [self._cwd] + list(bases or ())
        out, seen = [], set()
        for b in roots:
            p = os.path.normpath(os.path.join(b, raw))
            if _net(p):
                continue                           # 基准目录是 UNC：拼出来的也是，不碰
            k = os.path.normcase(p)
            if k not in seen:
                seen.add(k)
                out.append(p)
        return out

    def _mtime(self, path):
        """文件存在、是普通文件、体积在面板上限内 → 修改时间；否则 None。"""
        try:
            if not os.path.isfile(path) or os.path.getsize(path) > MAX_BYTES:
                return None
            return os.path.getmtime(path)
        except OSError:
            return None

    def _fresh(self, cands, since):
        """候选里修改时间不早于 since 的 → [(原样路径, 修改时间)]。本地盘的直接 stat；
        映射的网络盘上的放后台线程里 stat、这里只等一小会儿（_fresh_net）。"""
        out, seen, net = [], set(), []
        for c in cands:
            for p in self._resolve(c.raw, c.bases):
                k = os.path.normcase(p)
                if k in seen or k in self._shot_paths:
                    continue
                seen.add(k)
                place = _net_place(p)
                if place is None:
                    m = self._mtime(p)
                    if m is not None and m >= since - MTIME_EPS:
                        out.append((p, m))
                else:
                    net.append((p, place))
        return out + self._fresh_net(net, since)

    def _fresh_net(self, net, since):
        """网络位置上的候选 [(原样路径, 位置)]：一趟放后台线程里 stat（调用方持锁）。刚超时过
        的位置不碰也不等——那里的文档这一级就算没核实到，之后回合候选与回合兜底还会再来。"""
        todo, places = [], []
        for p, place in net:
            if self._net_down(place):
                continue
            if place not in places:
                places.append(place)
            todo.append((p, place))
        if not todo:
            return []

        def stat_all():
            return [(p, self._mtime(p)) for p, _place in todo]

        got = self._net_io(places, stat_all)
        if got is None:
            return []
        return [(p, m) for p, m in got if m is not None and m >= since - MTIME_EPS]

    def _net_io(self, places, fn):
        """把 fn 放到后台线程里跑一次，调用方（事件线程，持着锁）最多等 self._net_wait 秒。
        等到了返回 fn 的结果；超时 / 起不了线程 / fn 抛了异常，返回 None。

        fn 里只有文件系统调用，**不取 self._lock**——调用方正持着它。超时了那个线程还卡在
        SMB 上，它不再碰这里的任何状态；places 各记一笔（_net_trip），一阵子内不再去碰。
        跑成了把它们的记录清掉：盘恢复正常了。"""
        box, done = [], threading.Event()

        def run():
            try:
                box.append((True, fn()))
            except BaseException as e:      # 后台线程里的异常没人接：带回去
                box.append((False, e))
            done.set()

        try:
            threading.Thread(target=run, daemon=True, name="doc-watch-net").start()
        except Exception as e:
            log.warning("文档监视起不了访问网络位置的线程：%s", e)
            return None
        if not done.wait(self._net_wait):
            for place in places:
                self._net_trip(place)
            log.info("文档监视：网络位置 %s 没在 %.1f 秒内应答，这一级先不算，一阵子内不再去碰",
                     "、".join(places), self._net_wait)
            return None
        ok, got = box[0]
        if not ok:
            log.warning("文档监视：访问网络位置出错（%s）：%s", "、".join(places), got)
            return None
        for place in places:
            self._net_bad.pop(place, None)
        return got

    def _net_down(self, place):
        """这个网络位置刚超时过、还没到再试的时候（调用方持锁）。"""
        bad = self._net_bad.get(place)
        return bool(bad) and self._now() < bad[1]

    def _net_trip(self, place):
        """网络位置超时了一次：连续的次数加一，按次数定这一阵多久不碰（调用方持锁）。"""
        n = (self._net_bad.get(place) or [0, 0.0])[0] + 1
        self._net_bad[place] = [n, self._now() + NET_BACKOFF[min(n, len(NET_BACKOFF)) - 1]]

    def _scan(self, since):
        """会话目录及其一级子目录里，修改时间不早于 since 的受支持类型文件。限时；
        隐藏目录、依赖目录、构建输出目录不进——那里不是 AI 放产物的地方。

        **会话目录就是用户主目录时不扫**（新建会话不选项目时就是这样）：那等于盯着
        桌面 / 文档 / 下载，用户自己存的、浏览器刚下载的一份文件会被当成 AI 的产物
        打开。这时只剩文本候选那两级。UNC 不扫；会话目录在映射的网络盘上时整个扫描
        放后台线程里做、这里只等一小会儿（_net_io）。Office 的锁文件（`~$xxx.pptx`）与
        带隐藏属性的文件也跳过。"""
        root = self._cwd
        cwd = os.path.normcase(root)                 # 比较用小写键；路径本身保留原样写法
        # 取不到用户主目录时同样不扫（宁可少开，不去猜）：下面那条判定的前提是「知道家
        # 在哪」，不知道就等于对「会话目录是不是家目录」不设防
        if not self._home or cwd == self._home or self._home.startswith(cwd + os.sep):
            return []
        if _net(root):
            return []
        place = _net_place(root)
        if place is None:
            return self._scan_dir(since)
        if self._net_down(place):
            return []
        got = self._net_io([place], lambda: self._scan_dir(since))
        return got or []

    def _scan_dir(self, since):
        out = []
        deadline = time.perf_counter() + SCAN_BUDGET
        exts = self._ext_set
        cwd = os.path.normcase(self._cwd)

        def walk(d):
            """扫一个目录；超时返回 False（调用方据此停）。"""
            top = os.path.normcase(d) == cwd          # 只有会话目录这一层决定进哪些子目录
            try:
                it = os.scandir(d)
            except OSError:
                return True
            subs = []
            with it:
                for e in it:
                    if time.perf_counter() > deadline:
                        return False
                    try:
                        name = e.name
                        if name.startswith("~$"):         # Office 打开文档时放的锁文件
                            continue
                        if e.is_dir(follow_symlinks=False):
                            # 目录联接可能指向网络位置（单次 scandir 的连接超时不受
                            # 预算约束），不进
                            is_junction = getattr(e, "is_junction", None)
                            if (top and not name.startswith(".") and name not in SKIP_DIRS
                                    and not (is_junction and is_junction())):
                                subs.append(e.path)       # 只进一级子目录
                            continue
                        i = name.rfind(".")
                        if i <= 0:
                            continue
                        ext = name[i + 1:].lower()
                        if ext not in exts:
                            continue
                        info = e.stat(follow_symlinks=False)
                        if not e.is_file(follow_symlinks=False) or info.st_size > MAX_BYTES:
                            continue
                        if getattr(info, "st_file_attributes", 0) & 0x2:   # 隐藏属性
                            continue
                        m = info.st_mtime
                    except OSError:
                        continue
                    if os.path.normcase(os.path.abspath(e.path)) in self._shot_paths:
                        continue
                    if m >= since - MTIME_EPS:
                        out.append((os.path.abspath(e.path), m))
            for s in sorted(subs):
                if not walk(s):
                    return False
            return True

        walk(self._cwd)
        return out

    # ---- 选择与打开 ----

    def _open_best(self, found, force=False):
        """这一轮核实出来的新文档里挑一个打开：有交付物（办公文档与 Markdown）就取最新的
        那个；只有次要类型（图片）时，本回合已有交付物落盘的话不切走面板（force 时不受
        这条限制：回复里点名的图片，交付物多半就是它）。调用方持锁。"""
        if not found or self._stopping:
            return
        deliver = [f for f in found if not self._is_minor(f[0])]
        minor = [f for f in found if self._is_minor(f[0])]
        pool = deliver or (minor if (force or not self._turn_office) else [])
        if not pool:
            return
        path, m = max(pool, key=lambda f: (f[1], f[0]))
        key = os.path.normcase(path)
        if self._opened.get(key) == m:
            return                                  # 同一份、同一版：不重复开
        self._opened[key] = m
        if deliver:
            self._turn_office = True
        # 同一个文件这一回合始终用第一次那种写法：AI 文本里写的与目录里扫出来的
        # 大小写可以不同，前端按字符串比路径——换了写法它就把标签销毁重建，用户
        # 正看着的那一页被顶回第 1 页
        path = self._cased.setdefault(key, path)
        # 队列里只留最新的一份。面板本来就只显示最新那一份，旧版的待办逐个开过去，
        # 用户回来看到的是一场旧版幻灯片；页面不响应时每份都要等满一轮超时，只会积得更多
        self._pending.clear()
        self._pending.append((path, m))
        self._last = (key, m)
        if self._thread is None:
            t = threading.Thread(target=self._serve, daemon=True, name="doc-watch-open")
            try:
                t.start()
            except Exception as e:
                # 起不了线程（线程数到了上限）：这一条撤回，下次再试。不留一个没启动的
                # 线程对象在 _thread 上——那样这个会话再也起不了线程，队列只进不出
                self._pending.clear()
                self._opened.pop(key, None)
                self._forget_last(key, m)
                log.warning("文档面板自动打开的线程起不来：%s", e)
                return
            self._thread = t
        self._idle.notify_all()

    def _serve(self):
        """串行打开：队列里后到的在后，面板最终停在最新那一份。空闲够久或会话关闭就
        退出——常驻的话这条线程会把整个会话对象拖在内存里回收不掉。"""
        while True:
            with self._lock:
                while not self._pending and not self._stopping:
                    woke = self._idle.wait(timeout=IDLE_EXIT)
                    if not woke and not self._pending and not self._stopping:
                        self._thread = None          # 空闲够了：下次要用再懒启动
                        return
                if self._stopping:
                    self._pending.clear()
                    self._idle.notify_all()
                    return
                path, m = self._pending.popleft()
                self._busy += 1
            self._open(path, m)
            with self._lock:
                self._busy -= 1
                self._idle.notify_all()

    def _open(self, path, m):
        """打不开只记日志——自动打开不许打断会话。"""
        try:
            ok, why = self._opener(path)
        except Exception as e:
            ok, why = False, "%s: %s" % (type(e).__name__, e)
        if not ok:
            log.warning("文档面板自动打开没成（%s）：%s", why, path)
            self._retry_later(path, m)
        elif why:
            # 打开入口据实说了「面板里已经是这一份、没有动」（主进程的 shown 判定）：
            # 别记成「打开了」——排查「为什么没切回来」时两条日志会互相矛盾
            log.info("文档面板自动打开：%s（%s）", path, why)
        else:
            log.info("文档面板自动打开：%s", path)

    def _forget_last(self, key, m):
        """「最后排进队列的那份」只在它就是这一份时撤掉（调用方持锁）。它记的是
        「面板里现在应该是这一版」；这一版其实没开成，留着它，回合兜底就以为面板里
        已经有了、不再补开（最终回复点名它时面板里是空的）。"""
        if self._last == (key, m):
            self._last = None

    def _retry_later(self, path, m):
        """打开没成多半是暂时的（面板正在重载、分屏模块还没补齐）：把「已打开」的
        记录撤掉，之后核实再碰到同一版时再试——每一版只多给一次。持久性的失败
        （文件坏了、根本没有页面）不值得之后每次核实都再等一轮超时。"""
        with self._lock:
            key = os.path.normcase(path)
            if self._stopping or self._retries.get(key) == m:
                self._forget_last(key, m)
                return
            self._retries[key] = m
            self._opened.pop(key, None)
            self._forget_last(key, m)


def _net(path):
    r"""网络路径（\\server\share、//server/share，以及混用两种分隔符的写法）。访问前
    先判——stat 会去连 SMB。先把正斜杠归一成反斜杠再判：`/\server\share`、`\/server`
    这类写法 Windows 一样认，只看前两个字符的字面会漏（doc_store._net_path 同一个教训）。"""
    s = str(path or "").replace("/", "\\")
    return s.startswith("\\\\")


def _remote_drive(path):
    r"""「盘符 + 分隔符」开头的路径落在映射的网络盘上（DRIVE_REMOTE）。映射盘是盘符
    形态，_net 看不出来。只对带盘符的路径查，其余一律不算。"""
    s = str(path or "")
    if len(s) < 3 or s[1] != ":" or s[2] not in "\\/" or not s[0].isalpha():
        return False
    try:
        return ctypes.windll.kernel32.GetDriveTypeW(s[:3]) == 4      # DRIVE_REMOTE
    except Exception:
        return False


def _net_place(path):
    r"""路径落在哪个网络位置上：映射的网络盘给盘符（小写），UNC 给共享根，本地路径给
    None。同一个位置上的访问一起等、超时了一起记（_net_io）。"""
    s = str(path or "")
    if _net(s):
        parts = s.replace("/", "\\")[2:].split("\\")[:2]
        return "\\\\" + "\\".join(p.lower() for p in parts)
    return s[:2].lower() + "\\" if _remote_drive(s) else None     # 两种分隔符算同一个位置


_MAX_STRINGS = 500            # 一次工具调用的输入里最多看多少个字符串值


def _user_home():
    """用户主目录的小写绝对路径；取不到（expanduser 把 `~` 原样返回）就是 None。
    单独一个函数是为了单测能只换掉它，不必去动全局的 os.path.expanduser。"""
    try:
        home = os.path.expanduser("~")
    except Exception:
        return None
    return os.path.normcase(os.path.abspath(home)) if home and home != "~" else None


def _strings(value, out=None, depth=0):
    """输入里的全部字符串值：字符串本身、列表，或 input 那个字典（嵌套的也算——
    MultiEdit 的正文在 edits[].new_string 里，只看顶层会整段漏掉）。深度与个数有界。"""
    out = [] if out is None else out
    if len(out) >= _MAX_STRINGS:
        return out
    if isinstance(value, str):
        out.append(value)
    elif depth < 4 and isinstance(value, dict):
        for v in value.values():
            _strings(v, out, depth + 1)
    elif depth < 4 and isinstance(value, (list, tuple)):
        for v in value:
            _strings(v, out, depth + 1)
    return out
