# -*- coding: utf-8 -*-
"""合成超大会话：一份与「连续工作一整天的会话」形态相同的会话，喂给真的账本与归约器，产出各测试面要用的帧。

为什么要它：合成的「小而整齐」的剧本撞不上的缺陷，拿那种会话一跑就露馅——一个回合上千行一万多像素、回合被
压缩线和插进来的小回合切成几段又回来、窗口第一行所属的回合没有回合头、往前取页后序号整体后移。会话原文不入库，
这里只有形态：每一段几行、各类内容多长、哪些地方被隔开。内容是固定种子生成的占位文字与代码样子的行。

形态怎么来的：出线快照保最后 22 个「有字的用户消息行」，从倒数第 22 个起（v4proto.wire_start_row）——窗口第一行
是用户消息，它所属回合的回合头在它前一行、落在窗口外。所以剧本在那 22 个用户回合之前还排了几个回合，专门被裁掉。

两种合成剧本（build 的 script、命令行的 --script 选）：
  day   连续工作一整天：十几个回合、每个都大——上面说的那些形态（回合被压缩线和插进来的小回合切成几段又回来、
        窗口第一行所属的回合没有回合头）都在它身上；默认；
  many  回合多、数据量大：上百个回合，规模照真实的长会话量的分档抽——做完的回合过程收进「已工作」之后全篇还有
        几十屏，从头滚到底要上百步。快速翻滚、导轨远跳这类跟滚动距离与回合数走的问题只在它身上量得到。
用法：
    from tests.helpers import big_session as bs
    built = bs.build()                       # 落账本、归约、换进程形态重建
    bs.wire(built)                           # 出线帧：整份快照、首屏、往前补的各页
    bs.judge(bs.shape(bs.rows(built)))       # 形态断言，返回问题列表（空 = 过）
真数据走同一条路：bs.steps_from_turns(回合清单) 换掉合成的剧本，其余一样。
命令行（给前端各测试面出数据）：python tests/helpers/big_session.py --out <文件> [--tail 60] [--real 回合清单] [--script many]
  --real 给了就用真数据的回合清单换掉合成的剧本（同一个归约器、同一套出线帧），meta 里记着是哪个源；
  形态规则对不上就非零退出。
"""
import argparse
import json
import math
import os
import random
import string
import sys
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("FC_TEST_CHILD", "1")     # 被前端测试当命令拉起来时也要有测试身份：账本落工程内沙箱
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

SEED = 20261213
SID = "big-session"                         # 会话号的前缀；构建时再带上进程号
MODELS = ("glm-air", "glm-pro")
TAIL_ROWS = 60                              # 首屏给尾部多少行（照真后端的首屏协议）
PAGE_ROWS = 200                             # 往前补页一页最多多少行

# 剧本：窗口里的每一段 (回合, 用户消息行数, 思考行数, 正文行数, 工具行数)。大回合 A~G 被压缩分割线（"|"）和
# 两行的小回合（m*：只有回合头与一条很长的用户消息）隔成几段又回来——中断后接着跑沿用同一个回合号。
SEGMENTS = [
    ("A", 1, 39, 5, 78),
    ("B", 1, 86, 36, 151), ("|", 0, 0, 0, 0), ("B", 0, 66, 27, 104), ("m1", 1, 0, 0, 0), ("B", 2, 63, 27, 84),
    ("|", 0, 0, 0, 0), ("B", 0, 45, 42, 68), ("m2", 1, 0, 0, 0),
    ("C", 1, 80, 42, 92), ("D", 2, 10, 9, 11), ("E", 2, 29, 23, 36), ("|", 0, 0, 0, 0), ("E", 0, 29, 25, 32),
    ("m3", 1, 0, 0, 0), ("E", 1, 77, 46, 89),
    ("F", 4, 49, 27, 56), ("|", 0, 0, 0, 0), ("F", 0, 34, 5, 48), ("m4", 1, 0, 0, 0),
    ("G", 1, 97, 14, 148), ("|", 0, 0, 0, 0), ("G", 0, 157, 35, 272), ("|", 0, 0, 0, 0), ("G", 0, 64, 28, 97),
    ("m5", 1, 0, 0, 0), ("m6", 1, 0, 0, 0), ("G", 2, 37, 12, 51),
]
# 窗口之前：这几回合整段落在回合窗之外，只留第一回合的用户消息行当窗口的第一行（它的回合头在窗口外）
BEFORE = [("A", 1, 22, 9, 31), ("P2", 1, 14, 6, 20), ("P3", 1, 30, 12, 44), ("P4", 1, 9, 4, 12), ("P5", 1, 18, 7, 26)]
# 只带附件、没有字的那条用户消息排在哪一段的第几条（它不算一个用户回合）
NO_TEXT = ("E", 2)

# 「回合多」剧本。规模档位 (累计占比, (思考条数下限, 上限, 正文下限, 上限, 工具下限, 上限))：近一半回合只有几行，
# 两成多几十行，近三成上百行——分界照真实的长会话量的（一半的回合不超过十来行，两成的回合上百行）。
# 压缩：MANY_HUGE 里那几个回合上千行，各自被切成三段——跑一段、压缩、再跑一段、续接总结插进来（只有回合头和一条
# 上万字的消息）、接着跑完；最后一个回合（MANY_LAST）也是这样切的大回合，尾部与实时那几趟接在它的最后一段后面；
# 其余每隔 MANY_EVERY 个回合压缩一次，压缩线与续接总结排在那个回合之前
SCRIPTS = ("day", "many")
MANY_TURNS = 150
MANY_SIZE = ((0.42, (0, 2, 0, 2, 0, 3)), (0.66, (3, 9, 2, 6, 3, 12)), (1.0, (15, 70, 5, 28, 12, 90)))
MANY_HUGE = ((300, 600, 20, 60, 250, 700), (10, 60, 120))     # (上千行的回合的规模范围, 哪几个回合)
MANY_LAST = (90, 18, 120)           # 最后一个回合的 (思考行数, 正文行数, 工具行数)：切出来的最后一段八十来行，盖过尾部一窗
MANY_EVERY = 5
MANY_NO_TEXT = ("T007", 2)            # 只带附件、没有字的那条用户消息排在哪个回合的第几条
# 各类内容的长度（字符）按分位数给：(累计占比, 长度)。思考、正文、工具输出是那种会话出线快照的实测值；工具输出这张是
# 截断之前的——投影把超过 8000 的裁到 8000。改文件、写文件、浏览器脚本这几样是入参里那个大字段的量级：过了 4000
# 这条线的会被截断，行上带着截断标记（那种会话里这样的行有几十条）。
QUANT = {
    "think": ((0, 60), (0.5, 690), (0.9, 4877), (0.99, 13335), (1.0, 19671)),
    "text": ((0, 20), (0.5, 99), (0.9, 231), (0.99, 375), (1.0, 660)),
    "tool": ((0, 60), (0.5, 596), (0.9, 5121), (0.95, 8000), (0.99, 19405), (1.0, 46927)),
    "edit": ((0, 120), (0.5, 900), (0.84, 2600), (0.9, 4100), (1.0, 5200)),
    "write": ((0, 300), (0.5, 1500), (0.82, 3000), (0.9, 4600), (1.0, 7023)),
    "code": ((0, 200), (0.5, 700), (0.9, 2200), (1.0, 3000)),
}
SMALL_RANGE = (16000, 25643)                # 压缩续接总结那条消息的长度区间
FAIL_RATE = 0.011                           # 工具调用出错的比例
# 压缩续接的总结：上下文压缩之后客户端注入的一条很长的消息，以这一句开头（前端照它认）
CONTINUED = "This session is being continued from a previous conversation that ran out of context. The conversation is summarized below:"
# 工具及其占比；名字是 CLI 的工具名
TOOL_MIX = (("Bash", 45), ("Edit", 22), ("Read", 18), ("Write", 7), ("mcp__node_repl__js", 5), ("TodoWrite", 3))

T0 = 1_797_000_000_000                      # 剧本起点（毫秒）
STREAM_TICK = 50                            # 读线程的时间窗（HarnessSession.STREAM_TICK × 1000）

_WORDS = ("归约器 投影 快照 增量 游标 回合 窗口 像素 视口 锚点 前插 补页 序号 代次 凭据 闸门 守卫 夹具 沙箱 转译 产物 "
          "feed snapshot delta cursor rowId turnId virtualizer measure scroll prepend landing follow guard react vendor "
          "把这一段搬到独立的小函数 依赖显式传参 原处只留一次调用 没量过的按一屏估 位置按住不跳 列表总高一拍塌回去再弹回来 "
          "先落账本再归约 事后重放信封不等价于实时 权威快照整体替换 增量只在区间衔接时才落 断档转为不可信不猜不缓存补偿").split()
_CODE = ("import os", "def _row(self, kind, ts, seq, **flds):", "    return self._upsert(rid, **_flds)", "    with self._lock:",
         "        if not rows or rows[0]['rowId'] >= before:", "            return page, more", "const changed = measure();",
         "  if (changed) force();", "export function prependShift(prevFirst, units, atOf) {", "  return units.some((u) => u.key === prevFirst)",
         "} else {", "try {", "} catch (e) { console.error('[flow]', e); }", "    assert s.count(a) == 1, (path, s.count(a))",
         "        for a, b in steps:", "            s = s.replace(a, b)", "# 注释只写代码自己说不出来的东西", "```python",
         "| 列 | 含义 |", "|---|---|", "- 第一条", "1. 先证实再修", "> 引用一段说明")
_B64 = string.ascii_letters + string.digits + "+/"
_UTF8 = "utf-8"


def _length(rng, key):
    """按分位数表取一个长度：先均匀抽一个分位点，落在哪两档之间就在那两档里按对数均匀取。"""
    table = QUANT[key]
    u = rng.random()
    for (p0, v0), (p1, v1) in zip(table, table[1:]):
        if u <= p1:
            w = (u - p0) / (p1 - p0)
            return int(pow(10.0, math.log10(v0) + w * (math.log10(v1) - math.log10(v0))))
    return table[-1][1]


def _text(rng, sents, longs, n, code, spine=False):
    """拼出 n 个字符左右的一段：句子与代码行混排、分几段；code=True 时代码行占多数。spine=True 的是工具输出，
    偶尔带一条很长的无空格串（哈希、地址这种形态）。"""
    out, size = [], 0
    while size < n:
        if rng.random() < (0.62 if code else 0.12):
            k = rng.randint(3, 14)
            part = "\n".join(rng.choice(_CODE) if rng.random() < 0.7 else rng.choice(sents) for _ in range(k))
        else:
            part = " ".join(rng.choice(sents) for _ in range(rng.randint(1, 5)))
        if spine and rng.random() < 0.04:
            part += " " + rng.choice(longs)[:rng.randint(1500, 6000)]
        out.append(part)
        size += len(part) + 2
    return "\n\n".join(out)


def _tool(rng, sents, longs):
    """挑一个工具，给它的入参与输出。返回 (名字, 入参, 输出)。"""
    name = rng.choices([n for n, _ in TOOL_MIX], weights=[w for _, w in TOOL_MIX])[0]
    path = "src/%s/mod_%02d.py" % (rng.choice(("harness", "core", "editor", "eventlog")), rng.randint(1, 40))
    def body(code=True):
        return _text(rng, sents, longs, _length(rng, "tool"), code, spine=code)
    if name == "Bash":
        cmd = rng.choice(("cd /d/AI_PROJECT/demo && grep -n ", "cd /d/AI_PROJECT/demo && python -m pytest -q ",
                          "cd /d/AI_PROJECT/demo && git diff --stat ", "cd /d/AI_PROJECT/demo && node --test "))
        return name, {"command": cmd + rng.choice(("prependShift", "tests/test_x.py", "HEAD~3", "tests/js/a.test.mjs"))}, body()
    if name == "Read":
        off = rng.randint(1, 900)
        lines = body().split("\n")
        return name, {"file_path": path, "offset": off, "limit": len(lines)}, "\n".join("%6d\t%s" % (off + i, x) for i, x in enumerate(lines))
    if name in ("Edit", "Write"):
        old = _text(rng, sents, longs, _length(rng, "edit" if name == "Edit" else "write"), True)
        lines = old.split("\n")
        for _ in range(rng.randint(1, max(1, len(lines) // 3))):
            lines[rng.randrange(len(lines))] = "    " + rng.choice(_CODE)
        if name == "Edit":
            out = "The file %s has been updated. Here's the result of running `cat -n` on a snippet of the edited file:\n" % path
            return name, {"file_path": path, "old_string": old, "new_string": "\n".join(lines)}, out
        return name, {"file_path": path, "content": "\n".join(lines)}, "File created successfully at: %s" % path
    if name == "mcp__node_repl__js":
        words = ("看", "量", "取", "核对", "滚动位置", "首帧", "帧头帧末", "逐行偏移")
        inp = {"title": " ".join(rng.choices(words, k=rng.randint(3, 7))),
               "code": _text(rng, sents, longs, _length(rng, "code"), True), "timeout_ms": rng.choice((30000, 60000, 120000))}
        out = '{"done": true, "count": %d, "rows": %d}' % (rng.randint(1, 400), rng.randint(1, 3000))
        return name, inp, (body(False) if rng.random() < 0.4 else out)
    plan = [{"content": " ".join(rng.choices(_WORDS, k=rng.randint(4, 10))), "status": rng.choice(("pending", "completed", "in_progress")),
             "activeForm": "正在" + rng.choice(_WORDS)} for _ in range(rng.randint(3, 12))]
    return name, {"todos": plan}, "Todos have been modified successfully. Ensure you continue to use the todo list."


class _Maker(object):
    """把剧本念成事件：内容、耗时、哪几段思考逐字流出都在这里按种子定。"""

    def __init__(self, seed):
        self.rng = random.Random(seed)
        self.sents = [" ".join(self.rng.choices(_WORDS, k=self.rng.randint(6, 16))) for _ in range(240)]
        self.longs = ["".join(self.rng.choices(_B64, k=9000)) for _ in range(6)]
        self.clock = T0
        self.steps = []            # [(回合号或 None, 事件)]；回合号 None 的事件不属于任何回合
        self.thinks = []           # 定稿事件里带思考的那些步骤的下标（给逐字流出挑）
        self.seen = set()
        self.no_text = NO_TEXT    # 只带附件、没有字的那条用户消息排在哪一段的第几条

    def play(self, script="day"):
        self.no_text = NO_TEXT if script == "day" else MANY_NO_TEXT
        for i, seg in enumerate(BEFORE + SEGMENTS if script == "day" else many_script(), 1):
            if seg[0] == "|":
                self._compact()
            else:
                self._segment(i, *seg)
        return self.steps

    def _emit(self, turn, kind, data, **more):
        item = {"kind": kind, "data": data, "ts": self.clock, "turn": turn}
        item.update(more)
        self.steps.append((turn, item, None))

    def _wait(self, lo, hi):
        self.clock += self.rng.randint(lo, hi)

    def _segment(self, i, tag, users, thinks, texts, tools):
        small = tag[0] == "m"
        turn = ("turn_msg_%s%d" % (tag[1:], i)) if small else ("turn_%s" % tag)
        model = "" if small else MODELS[i % 2]
        # 同一个回合号再开跑不出第二个回合头——归约器只认第一次
        self._emit(turn, "turn_started", {"origin": "userInput", "model": model})
        for u in range(1, users + 1):
            self._wait(400, 9000)
            self._emit(turn, "user_echo", self._user_text(small, (tag, u) == self.no_text))
        while thinks or texts or tools:
            thinks, texts, tools = self._message(turn, model, thinks, texts, tools)
        self._wait(20_000, 3_000_000)
        if not small:
            self._emit(turn, "turn_complete", {})

    def _user_text(self, small, blank):
        """用户消息：小回合是压缩续接的总结——很长的一条，以固定的一句英文开头（那时前面的回合还没跑完）；
        只带附件的那条没有字；其余是短短一句。"""
        if blank:
            return {"text": "", "files": [{"filename": "shot.png"}], "images": 0, "cmd": ""}
        text = CONTINUED + "\n\n" + _text(self.rng, self.sents, self.longs, self.rng.randint(*SMALL_RANGE), False) if small \
            else " ".join(self.rng.choices(_WORDS, k=self.rng.randint(4, 30)))
        return {"text": text, "files": [], "images": [], "cmd": ""}

    def _message(self, turn, model, thinks, texts, tools):
        """一条助手消息：一份思考、零到几段正文、零到几个工具调用；工具的结果紧跟着到。返回三类各还剩多少。"""
        rng = self.rng
        blocks, timing, results = [], {}, []
        if thinks:
            thinks -= 1
            span = rng.randint(800, 90_000)
            timing[str(len(blocks))] = [self.clock, self.clock + span]
            blocks.append({"type": "thinking", "thinking": _text(rng, self.sents, self.longs, _length(rng, "think"), False)})
            self.clock += span
        # 没带思考的那条消息至少带走一段正文或一个工具调用：都是零的话剩下的计数永远减不完
        n_text, n_tool = min(texts, rng.randint(0, 2)), min(tools, rng.randint(0, 3))
        if not timing and not n_text and not n_tool:
            n_text, n_tool = (1, 0) if texts else (0, 1)
        for _ in range(n_text):
            texts -= 1
            blocks.append({"type": "text", "text": _text(rng, self.sents, self.longs, _length(rng, "text"), rng.random() < 0.3)})
        for _ in range(n_tool):
            tools -= 1
            name, inp, out = _tool(rng, self.sents, self.longs)
            # 偶尔出一个错的：失败的行在超大会话里也要有
            bad = name not in ("TodoWrite", "mcp__node_repl__js") and rng.random() < FAIL_RATE
            tid = "toolu_%012x" % rng.getrandbits(48)
            blocks.append({"type": "tool_use", "id": tid, "name": name, "input": inp})
            results.append((tid, out, bad))
        self._wait(20, 400)
        data = {"type": "assistant", "message": {"model": model, "content": blocks}}
        self._emit(turn, "event", data, timing=timing)
        if timing:
            self.thinks.append(len(self.steps) - 1)
        for tid, out, bad in results:
            self._wait(60, 180_000)
            item = {"type": "tool_result", "tool_use_id": tid, "content": out + ("\nError: this step failed." if bad else "")}
            if bad:
                item["is_error"] = True
            self._emit(turn, "event", {"type": "user", "message": {"content": [item]}})
        return thinks, texts, tools

    def _compact(self):
        """上下文压缩：提示出现、一条没有回合号的分割线、提示消失。"""
        turn = self.steps[-1][0]
        self._emit(turn, "event", {"type": "system", "subtype": "status", "status": "compacting"})
        self._wait(3000, 60_000)
        self._emit(None, "renew", {"text": "上下文压缩"})
        self._wait(500, 3000)
        self._emit(turn, "event", {"type": "system", "subtype": "status", "status": "requesting"})
        self._wait(200, 2000)


def many_script(seed=SEED):
    """「回合多」剧本：每回合 (回合号, 用户消息行数, 思考行数, 正文行数, 工具行数)，规模按档位抽（见 MANY_SIZE、MANY_HUGE）。
    固定种子、逐回合定：改回合数不动前面回合的内容。"""
    rng = random.Random(seed + 1)
    out, marks = [], 0
    huge, where = MANY_HUGE
    for i in range(1, MANY_TURNS + 1):
        tag, line = "T%03d" % i, ("|", 0, 0, 0, 0)
        users = 2 if i % 7 == 0 else 1
        if i == MANY_TURNS or i in where:
            # 上千行的回合、最后一个回合：跑一段，压缩，再跑一段，续接总结插进来，用户又续了一句、接着跑完。续话夹在
            # 过程中间：这一回合的「已工作」被它隔成几段，后面几段没有头（贴底那一趟要量得到收着的后段不占行距）
            n = MANY_LAST if i == MANY_TURNS else [rng.randint(a, b) for a, b in zip(huge[0::2], huge[1::2])]
            a, b = [v // 3 for v in n], [(v - v // 3) // 2 for v in n]
            marks += 1
            out += [(tag, users, *a), line, (tag, 0, *b), ("m%d" % marks, 1, 0, 0, 0),
                    (tag, 1, *[v - x - y for v, x, y in zip(n, a, b)])]
            continue
        r = rng.random()          # 抽一次再落档：逐档各抽一次的话，越靠后的档越难落到
        lim = next(v for top, v in MANY_SIZE if r <= top)
        n = [rng.randint(a, b) for a, b in zip(lim[0::2], lim[1::2])]
        if not any(n):
            n[1] = 1              # 一条正文也没有的回合是空回合：至少答一句
        if i % MANY_EVERY == 0:
            marks += 1
            out += [line, ("m%d" % marks, 1, 0, 0, 0), (tag, users, *n)]
        else:
            out.append((tag, users, *n))
    return out


def synthetic(seed=SEED, script="day"):
    """合成的剧本（两种剧本见文件头）。"""
    return _Maker(seed).play(script)


# ---------------------------------------------------------------- 真数据的回合清单 → 同一种剧本
def steps_from_turns(turns, order=(("think", 0), ("text", 1), ("tool", 2))):
    """export_real.py 导出的回合清单 → 剧本。块按 CLI 的顺序排（思考在前、正文居中、工具在后）：清单里存下的块序
    不是这样，照它排的话同一条消息里思考会排到工具后面，和实时路对不上。"""
    rank = {k: i for k, i in order}
    steps = []
    def step(turn, kind, data, ts, **more):
        steps.append((turn, dict({"kind": kind, "data": data, "ts": ts, "turn": turn}, **more), None))
    for t in turns:
        turn, model, ts = t["id"], t.get("model") or "", t["start"]
        step(turn, "turn_started", {"origin": "userInput", "model": model}, ts)
        if t.get("user"):
            files = [f["filename"] for f in t["user"]["files"]]
            step(turn, "user_echo", {"text": t["user"]["text"], "files": files, "images": [], "cmd": ""}, ts)
        for m in t["msgs"]:
            steps.extend(_message_steps(turn, model, m, rank, step))
        step(turn, "turn_complete", {}, t["end"])
    return steps


def _message_steps(turn, model, m, rank, step):
    at = m["at"]
    if m.get("compact"):
        step(turn, "event", {"type": "system", "subtype": "status", "status": "compacting"}, at)
        step(None, "renew", {"text": "上下文压缩"}, at)
        step(turn, "event", {"type": "system", "subtype": "status", "status": "requesting"}, at)
    blocks, timing = [], {}
    ordered = sorted(enumerate(m["blocks"]), key=lambda p: (rank.get(p[1]["kind"], 9), p[0]))
    for i, b in ordered:
        if b["kind"] == "think":
            timing[str(len(blocks))] = [b["start"], b["end"]]
            blocks.append({"type": "thinking", "thinking": b["text"]})
        elif b["kind"] == "text":
            blocks.append({"type": "text", "text": b["text"]})
        else:
            blocks.append({"type": "tool_use", "id": b["id"], "name": b["name"], "input": b["input"]})
    out = []
    if blocks:
        done = max([at] + [b["end"] for b in m["blocks"] if "end" in b])
        out.append((turn, {"kind": "event", "data": {"type": "assistant", "message": {"model": model, "content": blocks}},
                           "ts": done, "turn": turn, "timing": timing}, None))
    for b in m["blocks"]:
        if b["kind"] == "tool":
            item = {"type": "tool_result", "tool_use_id": b["id"], "content": b["output"]}
            if b["error"]:
                item["is_error"] = True
            out.append((turn, {"kind": "event", "data": {"type": "user", "message": {"content": [item]}}, "ts": b["end"], "turn": turn}, None))
    return out


# ---------------------------------------------------------------- 逐字流出
def _stream_batches(text, model, t0, t1):
    """一段思考逐字流出的帧，照读线程的攒法分批：块边界立刻递，其余攒满一个时间窗递一次。
    每片 2~4 个字，间隔是这段思考实际用时均分出来的。"""
    start = {"type": "message_start", "message": {"id": "msg_x", "type": "message", "role": "assistant",
                                                  "model": model, "content": [], "stop_reason": None}}
    frames = [(start, t0), ({"type": "content_block_start", "index": 0,
                             "content_block": {"type": "thinking", "thinking": "", "signature": ""}}, t0 + 1)]
    pieces, i = [], 0
    while i < len(text):
        k = 2 + (i * 7) % 3
        pieces.append(text[i:i + k])
        i += k
    step = max(1, (t1 - t0 - 4) // len(pieces)) if pieces else 1
    t = t0 + 2
    for piece in pieces:
        frames.append(({"type": "content_block_delta", "index": 0,
                        "delta": {"type": "thinking_delta", "thinking": piece, "estimated_tokens": None}}, t))
        t += step
    frames += [({"type": "content_block_stop", "index": 0}, t), ({"type": "message_stop"}, t + 1)]
    batches, cur, last = [], [], None
    for item, ts in frames:
        edge = item["type"] != "content_block_delta"
        if cur and (edge or ts - last >= STREAM_TICK):
            batches.append(cur)
            cur = []
        cur.append((item, ts))
        last = ts
    if cur:
        batches.append(cur)
    return batches


def with_stream(plan, last):
    """把剧本末尾这么多条思考改成逐字流出：定稿事件之前先到几批流式帧。返回 (新剧本, 改了几条)。
    last 为 0 原样返回。"""
    picks = set([i for i, (_, item, _) in enumerate(plan) if item.get("timing")][-last:]) if last else set()
    out, n = [], 0
    for i, (turn, item, _) in enumerate(plan):
        if i in picks:
            think = item["data"]["message"]["content"][0]["thinking"]
            t0, t1 = item["timing"]["0"]
            for batch in _stream_batches(think, item["data"]["message"]["model"], t0, max(t1, t0 + 10)):
                out.append((turn, None, batch))
            n += 1
        out.append((turn, item, None))
    return out, n


# ---------------------------------------------------------------- 构建
class Built(object):
    """一次构建的结果：剧本、实时路的投影（边落账本边归约）、换进程形态重建出的投影、两本账、耗时。"""

    def __init__(self, sid, plan, streamed, live, cold, logs, reduce_ms, rebuild_ms):
        self.sid, self.plan, self.streamed = sid, plan, streamed
        self.live, self.cold, self.logs = live, cold, logs
        self.reduce_ms, self.rebuild_ms = reduce_ms, rebuild_ms

    @property
    def rows(self):
        """出线快照的行（整个回合窗）。"""
        return self.cold.snapshot_wire()["rows"]

    def close(self):
        from src.eventlog import store as ES
        for lg in self.logs:
            for shut in (lg.store.close_wseq, lambda j=lg.store.journal: j.close()):
                try:
                    shut()
                except Exception:
                    pass
        forget(self.live)
        forget(self.cold)
        ES.drop_journal(self.sid)
        ES.drop_wseq_file(self.sid)


def build(seed=SEED, stream_last=0, plan=None, script="day"):
    """把剧本落进真账本，每落一条就归约（实时路）；再换一个进程形态（新账本续号续代）读回持久日志重建
    （刷新、重启后看到的样子）。会话号带进程号：同一进程里建几份互不相干。plan 给了就不看 script。

    实时路必须边落边归约，不能「先落一遍账本记下信封、再拿信封重放」：账本返回的信封就是它保留窗里的那个对象，
    保留窗超过阈值后，每个新回合开跑时会把旧回合的大事件就地折叠。"""
    from src.eventlog.log import SessionEventLog
    from src.harness import v4feed as F
    from src.harness import v4rebuild as RB

    plan, streamed = with_stream(synthetic(seed, script) if plan is None else plan, stream_last)
    sid = "%s-%d" % (SID, os.getpid())
    live_log = SessionEventLog(sid)
    live = F.V4Feed(epoch=live_log.epoch, wseq_base=0)
    live.log_store = live_log
    t0 = time.perf_counter()
    for turn, item, batch in plan:
        if batch is not None:
            live.stream(batch, turn)
        else:
            live.ingest(live_log.emit(item, turn=turn))
    reduce_ms = int((time.perf_counter() - t0) * 1000)
    cold_log = SessionEventLog(sid)
    cold_log.restore(live_log.epoch, live_log.last_seq, live_log.wseq_hwm)
    cold = F.V4Feed(epoch=cold_log.epoch, wseq_base=cold_log.wseq_hwm)
    cold.log_store = cold_log
    sess = types.SimpleNamespace(sid=sid, session_id=None, _turn_id="", _held=False, busy=False, busy_since=0,
                                 queue_list=lambda: [], log=cold_log)
    t1 = time.perf_counter()
    assert RB.rebuild_main(cold, sess), "重建没有产出"
    rebuild_ms = int((time.perf_counter() - t1) * 1000)
    return Built(sid, plan, streamed, live, cold, (live_log, cold_log), reduce_ms, rebuild_ms)


def sandbox_paths(built):
    """被测代码自己报的落盘位置：数据目录、状态目录、用户目录、临时目录、账本的日志与高水位文件。"""
    import tempfile
    from src import app_state as st
    from src.eventlog import store as ES
    out = [st.DATA_DIR, st.STATE_DIR, st.HOME_DIR, tempfile.gettempdir(), ES._JOURNAL_DIR, ES._WSEQ_DIR]
    for lg in built.logs:
        out += [lg.store.journal.path, lg.store._wseq_path]
    return [os.path.realpath(p) for p in out if p]


def assert_sandboxed(paths, root=None):
    """这些落盘位置都得在工程内 .temp 里。判定先拿盘根比一次——它得报「不在」，不然空结果是瞎的。"""
    from tests.helpers.sandbox_guard import under
    root = os.path.realpath(root or os.path.join(ROOT, ".temp"))
    assert not under(root, os.path.abspath(os.sep)), "判定坏了：盘根被当成在 .temp 里"
    bad = [p for p in paths if not under(root, p)]
    assert bad == [], "有落盘位置在工程内 .temp 之外：%r" % bad
    return len(paths)


# ---------------------------------------------------------------- 出线
def frame(snap):
    """订阅推下来的一帧快照（与路由出口同形态）。"""
    return {"event": "frame", "data": {"kind": "snapshot", "fromSeq": 0, "toSeq": snap["seq"], "snapshot": snap}}


_ALL = {}                 # 全量投影的缓存：构建完之后两个投影都不再动（键是投影的对象号与游标）
PAGE_ROWS = 200           # 一页最多给多少行（协议上限）


def all_rows(feed):
    """全量投影（冻结区 + 热区 + 游离行）：照前端翻页的口径从末尾一页页往前取到头。主投影分层之后内存里只有
    热区，全量只能这么拿——它同时就是「逐页翻到头正好铺满全量」这条规矩的量具。构建完之后投影不再动，按投影缓存。
    只对经 Built 建出来、teardown 会 forget 的 feed 安全（键含对象号，feed 被回收后 CPython 可能复用地址）。"""
    key = (id(feed), feed.snap.get("seq"))
    if key not in _ALL:
        rows, before = [], 1 << 62
        while True:
            pg = feed.older_page(before, PAGE_ROWS)
            assert not pg.get("broken"), "取页报冻结区坏了：%r" % pg
            if not pg["rows"]:
                break
            rows = pg["rows"] + rows
            before = rows[0]["rowId"]
            if not pg["more"]:
                break
        _ALL[key] = rows
    return _ALL[key]


def forget(feed):
    """投影要销毁了：放掉它的全量缓存。"""
    for key in [k for k in _ALL if k[0] == id(feed)]:
        del _ALL[key]


def wire(built, tail=TAIL_ROWS, page=PAGE_ROWS):
    """出线帧（给前端各测试面）：
      full     整份快照（整个回合窗）
      head     首屏：只给尾部 tail 行
      pages    首屏之前一页一页往前补的页（与 /v4/older 的返回同形态），从紧挨首屏的那页起，补到投影的第一行
      lead     回合窗之前的那些行（投影里更早的）：与 full 的行接起来就是全量投影，前端自己切页时用
      since    带垫片订阅时给的：从窗口第一行起到末尾
      sinceFar 上次翻到了回合窗里面更前的地方：从那一行起到末尾（已经取到的页不用重取）
      older    再往前翻一页（默认一页 60 行）"""
    cold = built.cold
    head = cold.snapshot_wire(last_rows=tail)
    pages, before = [], head["firstRowId"]
    while True:
        pg = cold.older_page(before, page)
        if not pg["rows"]:
            break
        pages.append(dict([("ok", True)] + list(pg.items())))
        before = pg["rows"][0]["rowId"]
        if not pg["more"]:
            break
    full = cold.snapshot_wire()
    whole = all_rows(cold)
    ids = [r["rowId"] for r in whole]
    far = ids[max(0, ids.index(full["firstRowId"]) - FAR_BACK)]
    return {"epoch": cold.epoch, "inc": cold.incarnation, "full": frame(full), "head": frame(head), "pages": pages,
            "lead": whole[:ids.index(full["firstRowId"])],
            "since": frame(cold.snapshot_wire(since_row=full["firstRowId"])),
            "sinceFar": frame(cold.snapshot_wire(since_row=far)),
            "older": dict([("ok", True)] + list(cold.older_page(head["firstRowId"], 60).items()))}


# ---------------------------------------------------------------- 形态：度量与断言
SMALL_TEXT = 12000          # 小回合的用户消息至少这么长（字）
TAIL = 60                   # 尾部这么多行当「首屏」看
FAR_BACK = 150              # 「上次翻到了更前面」的那个起点：窗口第一行之前这么多行


def _segments(rows):
    """按回合号切连续段：回合号变了就另起一段。"""
    segs = []
    for r in rows:
        tid = r.get("turnId") or ""
        if segs and segs[-1]["tid"] == tid:
            segs[-1]["rows"].append(r)
        else:
            segs.append({"tid": tid, "rows": [r]})
    return segs


def shape(rows):
    """一份快照的形态度量。合成数据与真数据都量这几样，断言对着它下。"""
    segs = _segments(rows)
    by = {}
    for s in segs:
        if s["tid"]:
            by.setdefault(s["tid"], []).append(s)
    turns = {t: [r for s in ss for r in s["rows"]] for t, ss in by.items()}
    smalls = [ss[0] for t, ss in by.items() if len(ss) == 1 and ss[0]["rows"][0].get("kind") == "turn_header"
              and len(ss[0]["rows"]) == 2 and ss[0]["rows"][1].get("kind") == "user_input"]
    small_text = [len(str(s["rows"][1].get("text") or "")) for s in smalls]
    smalls = [s for s, n in zip(smalls, small_text) if n >= SMALL_TEXT]
    tail = rows[-TAIL:]
    longest = {}
    for kind, field in (("think", "reasoning"), ("text", "assistant_text"), ("tool", "tool_call")):
        longest[kind] = max([len(str(r.get("text") if field != "tool_call" else r.get("output") or "")) for r in rows
                             if r.get("kind") == field] or [0])
    biggest = max(turns.values(), key=len) if turns else []
    return {
        "rows": len(rows), "firstRowId": rows[0]["rowId"] if rows else 0, "lastRowId": rows[-1]["rowId"] if rows else 0,
        "firstKind": rows[0].get("kind") if rows else "",
        "firstHeadless": bool(rows) and not any(r.get("kind") == "turn_header" and r.get("turnId") == rows[0].get("turnId") for r in rows),
        "segments": len(segs), "turns": len(turns), "markers": sum(1 for s in segs if not s["tid"]),
        "headers": sum(1 for r in rows if r.get("kind") == "turn_header"),
        "userTurns": sum(1 for r in rows if r.get("kind") == "user_input" and str(r.get("text") or "").strip()),
        "splitTurns": sum(1 for ss in by.values() if len(ss) >= 2),
        "maxTurnRows": len(biggest), "maxTurnSegs": len(by.get(biggest[0].get("turnId"), [])) if biggest else 0,
        "smallTurns": len(smalls), "smallTextMin": min(small_text) if small_text else 0,
        "smallBetween": any(0 < i < len(segs) - 1 and segs[i] in smalls and segs[i - 1]["tid"]
                            and segs[i - 1]["tid"] == segs[i + 1]["tid"] for i in range(len(segs))),
        "tailTurns": len({r.get("turnId") for r in tail}), "tailHasHead": any(r.get("kind") == "turn_header" for r in tail),
        "longest": longest, "toolKinds": len({r.get("tool") for r in rows if r.get("kind") == "tool_call"}),
        "failedTools": sum(1 for r in rows if r.get("kind") == "tool_call" and r.get("status") == "error"),
        "truncTools": sum(1 for r in rows if r.get("kind") == "tool_call" and r.get("trunc")),
        "kinds": sorted({r.get("kind") for r in rows}),
        "bytes": len(json.dumps(rows, ensure_ascii=False).encode(_UTF8)),
    }


RULES = (
    ("窗口第一行是用户消息", lambda m: m["firstKind"] == "user_input"),
    ("窗口第一行所属的回合在窗口里没有回合头", lambda m: m["firstHeadless"]),
    ("窗口里不少于 22 个用户回合", lambda m: m["userTurns"] >= 22),
    ("窗口不少于 2500 行", lambda m: m["rows"] >= 2500),
    ("窗口不少于 25 个连续段", lambda m: m["segments"] >= 25),
    ("至少 4 个回合被隔开又回来", lambda m: m["splitTurns"] >= 4),
    ("最大的回合不少于 1000 行", lambda m: m["maxTurnRows"] >= 1000),
    ("最大的回合被切成不少于 4 段", lambda m: m["maxTurnSegs"] >= 4),
    ("至少 6 个两行的小回合", lambda m: m["smallTurns"] >= 6),
    ("小回合的用户消息不少于 12000 字", lambda m: m["smallTextMin"] >= SMALL_TEXT),
    ("至少 6 条没有回合号的分割线", lambda m: m["markers"] >= 6),
    ("有小回合夹在同一个大回合的两段之间", lambda m: m["smallBetween"]),
    ("尾部 60 行只落在一个回合里", lambda m: m["tailTurns"] == 1),
    ("尾部 60 行里没有回合头", lambda m: not m["tailHasHead"]),
    ("有 15000 字以上的思考", lambda m: m["longest"]["think"] >= 15000),
    ("工具输出长到了上限（8000）；入参超长被截断的工具行不少于 30 条", lambda m: m["longest"]["tool"] >= 8000 and m["truncTools"] >= 30),
    ("至少 4 种工具", lambda m: m["toolKinds"] >= 4),
    ("出过错的工具行不少于 5 条", lambda m: m["failedTools"] >= 5),
    ("整窗不少于 7MB", lambda m: m["bytes"] >= 7 * 1024 * 1024),
)
# 合成数据是逐段照剧本生成的，数目要对得上剧本
EXACT = (
    # 剧本的 6 处压缩各叠着两种机制：工程自己的续命事件一条线，加 CLI 压缩完成（compacting 翻回那一拍）落的一条线
    ("正好 2829 行", lambda m: m["rows"] == 2829),
    ("正好 28 段", lambda m: m["segments"] == 28),
    ("13 个回合号、12 个回合头、6 条分割线", lambda m: (m["turns"], m["headers"], m["markers"]) == (13, 12, 6)),
    ("窗口里正好 22 个用户回合", lambda m: m["userTurns"] == 22),
    ("最大的回合正好 1016 行、4 段", lambda m: (m["maxTurnRows"], m["maxTurnSegs"]) == (1016, 4)),
)


# 「回合多」剧本的形态在整份投影上量（它的窗口只有全量的一个零头）。剧本是按规则抽的，这里只卡下界
MANY_RULES = (
    ("不少于 170 个回合", lambda m: m["turns"] >= 170),
    ("不少于 9000 行", lambda m: m["rows"] >= 9000),
    ("不少于 28 条没有回合号的分割线", lambda m: m["markers"] >= 28),
    ("至少 28 个两行的小回合", lambda m: m["smallTurns"] >= 28),
    ("最大的回合不少于 1100 行、被切成 3 段", lambda m: m["maxTurnRows"] >= 1100 and m["maxTurnSegs"] == 3),
    ("有小回合夹在同一个大回合的两段之间", lambda m: m["smallBetween"]),
    ("至少 4 个回合被隔开又回来", lambda m: m["splitTurns"] >= 4),
    ("尾部 60 行只落在一个回合里、没有回合头", lambda m: m["tailTurns"] == 1 and not m["tailHasHead"]),
    ("有 15000 字以上的思考", lambda m: m["longest"]["think"] >= 15000),
    ("工具输出长到了上限（8000）；入参超长被截断的工具行不少于 30 条", lambda m: m["longest"]["tool"] >= 8000 and m["truncTools"] >= 30),
    ("至少 4 种工具", lambda m: m["toolKinds"] >= 4),
    ("出过错的工具行不少于 5 条", lambda m: m["failedTools"] >= 5),
)


def judge(m, exact=False, script="day"):
    """形态断言：返回没满足的几条，空列表 = 过。exact 给「一整天」的合成数据用；「回合多」对着全量投影量（MANY_RULES）。"""
    if script == "many":
        return [name for name, ok in MANY_RULES if not ok(m)]
    return [name for name, ok in RULES + (EXACT if exact else ()) if not ok(m)]


def differ(a, b):
    return json.dumps(a, sort_keys=True, ensure_ascii=False) != json.dumps(b, sort_keys=True, ensure_ascii=False)


# ---------------------------------------------------------------- 从头到尾查一遍
MAX_REDUCE_MS = 20_000         # 边落账本边归约的耗时上限（实测两三秒，留足慢机器的余量）
MAX_REBUILD_MS = 10_000        # 换进程形态重建的耗时上限（实测不到一秒）


def _check_window(built, exact, say, script="day"):
    rows = built.rows
    m = shape(rows) if script != "many" else shape(all_rows(built.cold))
    for name in judge(m, exact, script):
        say("形态：" + name)
    try:
        assert_sandboxed(sandbox_paths(built))
    except AssertionError as e:
        say("落盘位置：%s" % e)
    for x in compare(built.live, built.cold):
        say("实时路与重建路：" + x)
    whole = all_rows(built.cold)
    users = [r["rowId"] for r in whole if r.get("kind") == "user_input" and str(r.get("text") or "").strip()]
    if len(users) < 22 or not rows or rows[0]["rowId"] != users[-22] or rows[-1]["rowId"] != whole[-1]["rowId"]:
        say("窗口不是从倒数第 22 个用户回合起到末尾")
    first = rows[0].get("turnId") if rows else None
    heads = [r["rowId"] for r in whole if r.get("kind") == "turn_header" and r.get("turnId") == first]
    if not heads or heads[0] >= rows[0]["rowId"]:
        say("窗口第一行所属回合的回合头应当在窗口之外")
    ids = [r["rowId"] for r in rows]
    if ids != sorted(ids) or len(set(ids)) != len(ids):
        say("行号不是严格递增的")
    for r in rows:
        if not {"rowId", "turnId", "kind", "at", "atSeq"} <= set(r):
            say("行上缺字段：%s" % sorted(r))
            break
    if built.reduce_ms > MAX_REDUCE_MS or built.rebuild_ms > MAX_REBUILD_MS:
        say("太慢：归约 %d 毫秒、重建 %d 毫秒" % (built.reduce_ms, built.rebuild_ms))
    return m


def _check_pages(built, say):
    w = wire(built)
    head, full = w["head"]["data"]["snapshot"], w["full"]["data"]["snapshot"]
    whole = [r["rowId"] for r in all_rows(built.cold)]
    tiled = [r["rowId"] for r in head["rows"]]
    if len(tiled) != min(TAIL_ROWS, len(whole)) or head["older"] is not (whole[0] < head["firstRowId"]):
        say("首屏不是尾部一窗，或者没说前面还有")
    before, more_ok = head["firstRowId"], True
    for n, pg in enumerate(w["pages"]):
        if pg.get("ok") is not True or pg.get("epoch") != w["epoch"] or not all(r["rowId"] < before for r in pg["rows"]):
            more_ok = False
        tiled = [r["rowId"] for r in pg["rows"]] + tiled
        before = pg["rows"][0]["rowId"]
        if pg["more"] is not (n < len(w["pages"]) - 1):
            more_ok = False
    if tiled != whole or tiled[-len(full["rows"]):] != [r["rowId"] for r in full["rows"]]:
        say("首屏加各页没有正好铺满全量投影")
    if not more_ok:
        say("页的标记或走向不对")
    since = w["since"]["data"]["snapshot"]
    if [r["rowId"] for r in since["rows"]] != [r["rowId"] for r in full["rows"]]:
        say("从首行起到末尾的快照与整窗不是同一批行")
    top = built.cold.older_page(whole[0], 60)
    if top["rows"] or top["more"]:
        say("投影第一行之前还有行")
    for want, limit in ((60, 0), (200, 999), (5, 5)):
        if len(built.cold.older_page(whole[-TAIL_ROWS], limit)["rows"]) != want:
            say("补页要 %s 行没给对" % (limit or "默认"))


def check(built, exact=False, script="day"):
    """把一份构建从头到尾查一遍，返回问题列表（空 = 过）。合成数据与真数据走的是这同一个函数：
    落盘位置、形态、实时路与重建路一致、窗口从哪起、行完好、首屏与补页、耗时。exact 给「一整天」的合成数据用。"""
    out = []
    _check_window(built, exact, out.append, script)
    _check_pages(built, out.append)
    return out


def compare(live, cold):
    """实时路的终态与重建出的投影对拍：行数、行号序列、每行的种类与回合、状态。返回差异说明（空 = 一致）。
    比对函数先过自检：行号改了、内容改了都得报不同。"""
    probe = live.snap["rows"][0]
    assert differ(probe, dict(probe, rowId=-1)) and differ(probe, dict(probe, kind="x")), "比对函数失效"
    lr, cr = all_rows(live), all_rows(cold)
    out = []
    if len(lr) != len(cr):
        out.append("行数：实时 %d，重建 %d" % (len(lr), len(cr)))
    for i, (a, b) in enumerate(zip(lr, cr)):
        if a.get("rowId") != b.get("rowId") or a.get("kind") != b.get("kind") or a.get("turnId") != b.get("turnId"):
            out.append("第 %d 行不同：实时 %s/%s，重建 %s/%s" % (i, a.get("rowId"), a.get("kind"), b.get("rowId"), b.get("kind")))
            break
    same = sum(1 for a, b in zip(lr, cr) if not differ(a, b))
    if same != min(len(lr), len(cr)):
        out.append("内容不同的行：%d" % (min(len(lr), len(cr)) - same))
    if differ(live.snap["state"], cold.snap["state"]):
        out.append("状态不同：%s / %s" % (json.dumps(live.snap["state"], ensure_ascii=False)[:200],
                                         json.dumps(cold.snap["state"], ensure_ascii=False)[:200]))
    return out


def main(argv=None):
    """命令行：python tests/helpers/big_session.py --out <文件> [--real 回合清单] [--script many]。不写文件就打到
    标准输出（一份 JSON）。返回 1 是形态规则没对上——各测试面按返回码拦。"""
    ap = argparse.ArgumentParser(description="超大会话（合成，或 --real 给的真数据）的出线帧")
    ap.add_argument("--out", help="写到这个文件（UTF-8 的 JSON）")
    ap.add_argument("--tail", type=int, default=TAIL_ROWS, help="首屏给尾部多少行")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--script", choices=SCRIPTS, default="day", help="合成剧本：day 连续工作一整天（默认）、many 回合多数据量大")
    ap.add_argument("--real", help="真数据的回合清单（只读导出的）：给了就换掉合成的剧本")
    a = ap.parse_args(argv)
    plan = None
    if a.real:
        with open(a.real, encoding="utf-8") as f:
            plan = steps_from_turns(json.load(f)["turns"])
    built = build(a.seed, plan=plan, script=a.script)
    try:
        assert_sandboxed(sandbox_paths(built))
        data = wire(built, a.tail)
        m = shape(all_rows(built.cold)) if (a.script == "many" and not plan) else shape(built.rows)
        data["meta"] = {"source": "real" if plan else "synthetic", "script": "real" if plan else a.script, "shape": m,
                        "problems": judge(m, exact=plan is None, script=a.script), "steps": len(built.plan),
                        "reduceMs": built.reduce_ms, "rebuildMs": built.rebuild_ms}
        text = json.dumps(data, ensure_ascii=False)
        if a.out:
            with open(a.out, "w", encoding=_UTF8) as f:
                f.write(text)
            sys.stdout.write(json.dumps({"out": a.out, "bytes": len(text.encode(_UTF8)), **data["meta"]}, ensure_ascii=False))
        else:
            sys.stdout.write(text)
    finally:
        built.close()
    return 1 if data["meta"]["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
