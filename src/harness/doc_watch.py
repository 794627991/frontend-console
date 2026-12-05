# -*- coding: utf-8 -*-
"""文档监视：AI 在工具内生成了文档，工具自己把它在右侧面板打开（2026-12-04 用户令）。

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

**会话目录就是用户主目录时不扫目录**（新建会话不选项目时就是这样）——那等于盯着
桌面 / 文档 / 下载，用户自己存的文件会被当成 AI 的产物打开。Office 锁文件、隐藏
文件、构建输出目录（dist 等）也不算。

候选必须存在、不是网络路径（UNC 与映射盘）/ 设备名、体积在面板上限内。只认 doc 域
说的能显示的类型（注入的 exts：`doc_tools.PANEL_EXTS`——底表 doc_anchor.EXT_KIND
减去面板渲染不了的旧格式与 CSV）。其中「只认点名」的那几种（注入的 scan_skip：
`doc_tools.PANEL_NAMED_ONLY_EXTS`，现在是 txt / json）**不参与目录扫描**：它们是
过程副产物最多的类型（装一次依赖就落一个 package-lock.json），扫到就把面板顶走；
文本里给过路径的照常打开（2026-12-04 加文本类进面板时定的）。

「只打开一个」：前端 AI 文档标签是单例，后到的换掉先到的——面板里始终是最新那一份。
三条细化：

- **交付物优先于次要产物**：同一回合里已有交付物（Word / PPT / Excel / PDF / Markdown）
  落盘之后，图片与只认点名的文本（txt / json）不把面板切走——否则一份 PPT 做完，
  面板停在最后一张质检图上；或者先写了 md 报告、后改了 requirements.txt，面板停在
  后者（2026-12-05 用户令：「收窄成『同回合已有交付物文档时不顶走』」）。回复里点名
  了图片的除外：点名的图片多半就是交付物。点名里没有交付物时取其中最新的那一个——
  它是图片才切过来，是 txt / json 就不切。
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
# 就是「一次抽取最长卡多久」的来源——按扩展名为锚的扫描与长度成正比：2026-12-04 实测
# 2MB 全是 `a.png ` 的洪水要 1.4 秒（并行会话据此建议收紧），256KB 以内最坏约 0.2 秒，
# 与目录扫描的预算同量级。粒度是「一段文本」：写文件工具的路径字段与正文是两个字符串，
# 超长的正文被跳过不影响路径字段；被跳过的那一段里若真写了产物路径，还有回合候选与
# 目录扫描两级兜底。
MAX_TEXT = 256_000
MAX_CANDS = 200             # 单段文本抽出的候选上限
MAX_CALLS = 256             # 在飞的工具调用登记上限（后台任务长期不返回时防无界增长）
MAX_TURN_PATHS = 400        # 本回合脚本 / 命令里出现过的候选路径上限（淘汰最旧的）
MTIME_EPS = 2.0             # 修改时间的容差（FAT 卷 2 秒精度）
MAX_BYTES = 100 * 1024 * 1024    # 与面板的单文件上限一致（doc_store.MAX_FILE_BYTES）。这是**预筛**：
                                 # 文本类（md / txt / json）的上限更小（doc_store.MAX_TEXT_BYTES），
                                 # 这里不细分——预筛放过的由打开入口再判一次（doc_tools.open_in_panel
                                 # → validate_path），判不上只记日志、不动面板。本模块不 import doc 域，
                                 # 别为了这件事去读那边的常量
SCAN_BUDGET = 0.25          # 会话目录限时扫描的秒数
# 不进的目录：依赖与版本库（名字原样）、构建输出（dist / coverage——`npm run build` 出来的
# 图标与截图不是给用户看的产物）。以点开头的隐藏目录另判
SKIP_DIRS = frozenset(("node_modules", "__pycache__", "venv", ".venv", ".svn", ".hg",
                       "dist", "coverage"))
MAX_SPAN = 600               # 一条路径样的串最长认多少字符（向前找盘符起点的窗口）
IDLE_EXIT = 60.0            # 打开线程空闲多少秒自己退出
# 把文件内容写进磁盘的工具：正文里多半写着输出路径，相对路径按脚本所在目录再解析一次
EDIT_TOOLS = frozenset(("Write", "Edit", "MultiEdit", "NotebookEdit"))

Cand = collections.namedtuple("Cand", "raw bases")     # bases：相对路径的额外解析基准（脚本所在目录）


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

    def __init__(self, cwd, exts, image_exts, opener, now=time.time, scan_skip=()):
        self._cwd = os.path.abspath(cwd or ".")
        self._exts = tuple(sorted(set(exts or ())))
        self._ext_set = frozenset(self._exts)
        self._images = frozenset(image_exts or ())
        # 面板能显示、但目录扫描那一级不认的扩展名（见 _scan 与文件头）
        self._scan_skip = frozenset(scan_skip or ())
        # 不与交付物抢面板的类型（见 _is_minor）：图片加上只认点名的那几种文本
        self._minor = self._images | self._scan_skip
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
        self._opened = {}              # 小写键 → 打开它时的修改时间
        self._retries = {}             # 小写键 → 已经替它重试过的那一版（修改时间）
        self._pending = collections.deque()    # 待打开的那一份 (原样路径, 修改时间)：只留最新的
        # 最后排进队列的那一份 (小写键, 修改时间)：回合兜底据此判断面板里是不是它的这一版
        self._last = None
        self._cased = {}               # 小写键 → 这一回合第一次见到的原样写法
        self._busy = 0
        self._thread = None
        self._stopping = False         # 会话已关闭：不再打开
        # doc 域不在（exts 为空）、没有打开入口、会话目录在网络位置：整块关闭，零成本空转。
        # 映射盘也是网络位置（盘符形态，_net 看不出来）：列目录 / stat 会去连 SMB
        self._enabled = (bool(self._exts) and callable(opener) and not _net(self._cwd)
                         and not _remote_drive(self._cwd))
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
        所在目录。id 为空的块（流式未完成）只记回合候选。"""
        if not self._enabled or self._stopping:
            return
        with self._lock:
            raws = self._extract(_strings(texts))
            if tool_use_id and tool_use_id not in self._calls:
                self._calls[tool_use_id] = {"t0": self._now(), "cands": [Cand(r, None) for r in raws]}
                while len(self._calls) > MAX_CALLS:
                    self._calls.popitem(last=False)
            if not raws:
                return
            if name in EDIT_TOOLS:
                # 相对 file_path 按会话目录补全（不是本进程的工作目录——那是安装目录）
                bases = (os.path.normpath(os.path.join(self._cwd, script_dir or "")),)
            elif name == "Bash":
                bases = None
            else:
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
        （监视中途启用、或事件里缺块）只有后两级。"""
        if not self._enabled or self._stopping or not items:
            return
        with self._lock:
            rest = []
            for tid, text in items:
                cands = [Cand(r, None) for r in self._extract([text])]
                call = self._calls.pop(tid, None) if tid else None
                found = self._fresh(call["cands"] + cands, call["t0"]) if call else []
                if found:
                    self._open_best(found)
                else:
                    rest.append((call, cands))
            if not rest:
                return
            since = min((c["t0"] for c, _k in rest if c), default=None)
            found = self._scan(since) if since is not None else []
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
        回合已有交付物则次要类型不切走」的限制），是 txt / json 就不切走（2026-12-05
        用户令「同回合已有交付物文档时不顶走」）。只在本回合后来
        排过别的文档时才做：最后排的就是它的**这一版**，面板里多半已是它，不动（用户
        自己切到别处去看时不该被拽回来；版本不同就不算——上一回合开过旧版，这一回合
        改了版却没被中途核实到的，要在这里补开）。没点名的：回合候选里回合内落盘
        的，再看目录里回合内落盘的。"""
        if not self._enabled or self._stopping:
            return
        with self._lock:
            named = self._fresh([Cand(r, None) for r in self._extract([text])], self._turn_t0)
            if named:
                deliver = [f for f in named if not self._is_minor(f[0])]
                best = max(deliver or named, key=lambda f: (f[1], f[0]))
                if self._last != (os.path.normcase(best[0]), best[1]):
                    self._opened.pop(os.path.normcase(best[0]), None)   # 同一版也再开：要的是切回来
                    # 点名的里没有交付物：选中的是其中最新的那一个，只有它是图片才强行
                    # 切过来；是 txt / json 就交给 _open_best 按次要类型处理
                    self._open_best([best], force=not deliver and self._is_image(best[0]))
                return
            cands = [Cand(p, None) for p in self._turn_paths.values()]
            self._open_best(self._fresh(cands, self._turn_t0) or self._scan(self._turn_t0))

    def _is_image(self, path):
        return os.path.splitext(path)[1].lstrip(".").lower() in self._images

    def _is_minor(self, path):
        """次要类型：图片，或只认点名的那几种文本（txt / json）。它们本身可以是交付物
        （出一张图、改一份配置），但同一回合里已有交付物落盘之后就不再切走面板。"""
        return os.path.splitext(path)[1].lstrip(".").lower() in self._minor

    def on_boundary(self):
        """用户消息边界：回合状态清零（与审计记账同一个口径——回合以用户的消息为界）。
        在飞的工具调用不清：后台任务会跨回合返回。"""
        with self._lock:
            self._turn_paths = collections.OrderedDict()
            self._turn_t0 = self._now()
            self._turn_office = False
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
            return []                                  # 网络路径不去 stat（会去连 SMB）
        raw = self._expand(raw)
        if _net(raw):
            return []
        # 设备名逐个组件查：reject_win_devpath 只看文件名，`ok\\CON\\a.pptx` 这种中间
        # 组件是设备名的过不了它——不去赌「中间的 CON 不是设备」，整条不碰
        if any(reject_win_devpath(part) for part in _SPLIT.split(raw)):
            return []
        if _remote_drive(raw):
            return []                                  # 映射的网络盘：stat 会去连 SMB
        if os.path.isabs(raw):
            return [os.path.normpath(raw)]
        roots = [self._cwd] + list(bases or ())
        out, seen = [], set()
        for b in roots:
            p = os.path.normpath(os.path.join(b, raw))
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
        """候选里修改时间不早于 since 的 → [(原样路径, 修改时间)]。"""
        out, seen = [], set()
        for c in cands:
            for p in self._resolve(c.raw, c.bases):
                k = os.path.normcase(p)
                if k in seen:
                    continue
                seen.add(k)
                m = self._mtime(p)
                if m is not None and m >= since - MTIME_EPS:
                    out.append((p, m))
        return out

    def _scan(self, since):
        """会话目录及其一级子目录里，修改时间不早于 since 的受支持类型文件。限时；
        隐藏目录、依赖目录、构建输出目录不进——那里不是 AI 放产物的地方。「只认点名」
        的那几种（scan_skip）在这里跳过，见文件头。

        **会话目录就是用户主目录时不扫**（新建会话不选项目时就是这样）：那等于盯着
        桌面 / 文档 / 下载，用户自己存的、浏览器刚下载的一份文件会被当成 AI 的产物
        打开。这时只剩文本候选那两级。Office 的锁文件（`~$xxx.pptx`）与带隐藏属性的
        文件也跳过。"""
        root = self._cwd
        cwd = os.path.normcase(root)                 # 比较用小写键；路径本身保留原样写法
        # 取不到用户主目录时同样不扫（宁可少开，不去猜）：下面那条判定的前提是「知道家
        # 在哪」，不知道就等于对「会话目录是不是家目录」不设防
        if not self._home or cwd == self._home or self._home.startswith(cwd + os.sep):
            return []
        out = []
        deadline = time.perf_counter() + SCAN_BUDGET
        exts = self._ext_set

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
                        if ext not in exts or ext in self._scan_skip:
                            continue
                        info = e.stat(follow_symlinks=False)
                        if not e.is_file(follow_symlinks=False) or info.st_size > MAX_BYTES:
                            continue
                        if getattr(info, "st_file_attributes", 0) & 0x2:   # 隐藏属性
                            continue
                        m = info.st_mtime
                    except OSError:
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
        那个；只有次要类型（图片、只认点名的 txt / json）时，本回合已有交付物落盘的话
        不切走面板（force 时不受这条限制：回复里点名的图片，交付物多半就是它）。调用方
        持锁。"""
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
    形态，_net 看不出来；对它 stat / 列目录会去连 SMB，盘符断了还要等满一轮超时，
    这可是在会话的事件线程上。只对带盘符的路径查，其余一律不算。"""
    s = str(path or "")
    if len(s) < 3 or s[1] != ":" or s[2] not in "\\/" or not s[0].isalpha():
        return False
    try:
        return ctypes.windll.kernel32.GetDriveTypeW(s[:3]) == 4      # DRIVE_REMOTE
    except Exception:
        return False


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
