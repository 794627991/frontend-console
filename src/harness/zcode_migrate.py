# -*- coding: utf-8 -*-
"""旧会话的历史带给基座：把 CLI 转写 jsonl 里的对话压成基座导入口要的消息，迁移前给档案留一份备份。

用户拍板「惰性迁移」：旧会话（换基座之前建的，历史在 CLI 的转写里）第一次被打开时，把它的对话经
`session/create` 的 `importedHistory{source:"claudeCode"}` 带给基座、建成 ZCode 会话，之后这条会话
就是基座会话。转写文件只读不动；带进库的那份既是模型接下来看的上下文，也是界面上回放这一段的
来源（迁移之后回放读库，不再读旧转写）。

转换规则对齐 ZCode 桌面端自己的 Claude 导入（claude-native 的解析器），好让两条导入路对同一份
转写出同一副对话：
  · 基座的导入口只收「用户一轮 + 助手一轮」的纯文本（没有思考、没有工具块）；
  · 用户侧只带人说过的话：机器注入的（isMeta）不算，命令回显与 IDE 注入的成对标签块整块剥掉；
    一行里混着的工具结果块只丢块、同行的文字留下；
  · 助手侧带正文，一轮里被拆开的几条并成一条，时刻记这一轮最后一条助手行；CLI 自己合成的控制
    占位（模型是 <synthetic> 的「No response requested.」之类）不算回复，正文末尾的这句也剥掉；
    API 报错那种用户在原界面里看得到的合成气泡照留；
  · 一轮没有回复的不补占位，序列里就是两条用户消息挨着——与原生导入一样，不带没有内容的轮。

与原生导入有意不同的四处：
  · 增强档：开着时把这一轮每次工具调用的摘要与结果开头附在正文后面（用户拍板「增强档默认开、
    实现成开关可关」）——不带的话模型不知道之前查过什么、改过哪个文件，接着聊就断了线索；
    回放时这段摘要还原成工具行（zcode_store），所以它不另起消息、角色序列不变；
  · 子代理的行、CLI 标成合成的注入行、跨会话消息与任务通知不进对话（原生把它们当用户话带进去）；
  · 压缩摘要行（isCompactSummary）不算一轮：它的正文并进保留下来的第一条用户消息的开头（原生把它
    当一条用户消息带在原位；放在最前面，带不下从最早丢起时它概括的正是被丢掉的那一段）；
  · 太长的从最早丢起（原生不设上限）。被丢的轮次界面照旧从旧转写回放（transcript_lines），模型
    这一侧至少给一份低价摘要：有压缩摘要的用它，没有的列出每轮用户说的第一行；
  · 转写在却读不出来（打不开、读到一半出错）不当「没有可带的对话」：抛 TranscriptUnreadable，
    调用方按「带不成」办（带不成与没有是两回事，前者本可以带）。
"""
import datetime
import glob
import json
import logging
import os
import re
import threading
import time

log = logging.getLogger(__name__)

TOOLS_KEY = "zcode_migrate_tools"       # config.json 里增强档的开关；没有这一键 = 开
BUDGET_TOKENS = 150 * 1000              # 带过去的历史最多这么多 token（估算）
# 基座每次请求都带的固定开销（指令文件、工具定义），名额里先扣掉它：历史占「窗口的一半」时，
# 加上这部分才是真正发给模型的量。实测约 2.4 万，取整留余量
BASE_OVERHEAD_TOKENS = 30 * 1000
TOKEN_CHAR_DIVISOR = 3                  # 与基座同一估算法的除数（见 estimate_tokens）
# 被丢轮次的低价摘要：每轮取用户说的第一行，只要最近这么多轮、总长封顶——几个百 token
DIGEST_TURNS = 60
DIGEST_CHARS = 4000
DIGEST_LINE_CHARS = 60
ALL_BEFORE = 1 << 53                    # 被丢的是全部轮次时的划界：任何真实时刻都早于它
TOOL_RESULT_CHARS = 400                 # 每次工具结果带开头这么多字
TOOL_INPUT_CHARS = 160                  # 每次工具调用的关键参数最多这么多字
BACKUP_NAME = "zcode_migrate_backup.jsonl"
SYNTHETIC_MODEL = "<synthetic>"         # CLI 自己合成的内容行的模型名
_backup_lock = threading.Lock()          # 迁移备份的追加写（backup）串行用
# 估算 token 时按两个字符计的那一类字：CJK 统一表意文字基本区，与基座 estimateTokens 的范围一致
_CJK_RE = re.compile("[\u4e00-\u9fff]")
# 并进保留段第一条用户消息开头的那句「丢了多少轮」——回放按它把开头这段说明剥掉（整行、形状固定）
_DROP_NOTE_RE = re.compile(r"^（更早的 (\d+) 轮对话(?:没有带过来|太长，没能带过来)）$")
TOOL_MARK = "[工具] "                   # 增强档里一次工具调用的行首
RESULT_MARK = "[结果] "                 # 增强档里一次工具结果的行首
RESULT_ERR_MARK = "[结果] （出错）"      # 这一次调用出错时的行首（回放时还原成出错的工具行）

# 成对闭合才剥的机器块。前两类与原生导入同一写法：IDE 注入的打开文件、命令回显（命令名 / 参数 / 输出）
_CMD_BLOCK_RE = re.compile(r"<(?:local-command|command)-[^>]+>[\s\S]*?</(?:local-command|command)-[^>]+>", re.I)
_IDE_FILE_RE = re.compile(r"<ide_opened_file>[\s\S]*?</ide_opened_file>", re.I)
# 本工程另外不当用户话的：提醒、任务通知、跨会话消息、协作代理的回传
_NOISE_BLOCK_RE = re.compile(
    r"<(system-reminder|ide_selection|task-notification|cross-session-message|agent-message)\b[^>]*>"
    r"[\s\S]*?</\1>\s*", re.I)
# CLI 写进用户行的机器内容，按开头认（不是人说的）。换基座前注入的团队通知同列
_SKIP_HEAD = (r"^\s*(<bash-|Another Claude session sent a message|<cross-session-message|<task-notification"
              r"|\[Request interrupted|\[Request cancelled by user|Continue from where you left off")
_SKIP_MSG_RE = None                     # 编译好的规则（_skip_msg 第一次用到时编：前缀要从 bridges 取）
_NO_RESPONSE_RE = re.compile(r"(?:\n+\s*)?No response requested\.$")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _skip_msg(text):
    """这条用户行不是人说的：CLI 写进用户行的机器内容，或者换基座前注入的团队通知。"""
    global _SKIP_MSG_RE
    if _SKIP_MSG_RE is None:
        from .bridges import RETIRED_NOTE_PREFIX
        _SKIP_MSG_RE = re.compile(_SKIP_HEAD + "|" + re.escape(RETIRED_NOTE_PREFIX) + ")")
    return bool(_SKIP_MSG_RE.match(text))


def _renew_prefix():
    """超窗续命注入那条消息的开头（在 bridges，不在 migration 这边再写一遍）。"""
    from .bridges import RENEW_NOTE_PREFIX
    return RENEW_NOTE_PREFIX


def tools_enabled():
    """增强档开没开：读全局 config.json 的 zcode_migrate_tools。没有这一键、读不出来、或写的不是
    布尔值，都当开着（用户拍板「默认开」）。"""
    try:
        from .. import app_state as _st
        v = (_st.cfg_read() or {}).get(TOOLS_KEY)
        return True if not isinstance(v, bool) else v
    except Exception:
        return True


def estimate_tokens(text):
    """一段文字约有多少 token：中文字符按两个、其余按一个，再除以 3——与基座自己的估算同一算法
    （apps/zcode-cli/packages/core/src/context/utils.ts 的 estimateTokens）。按「几个字符一个 token」
    直接除对中文为主的会话偏低两三成，名额是给基座的压缩线看的，估低了迁移完一开口就贴着压缩线。"""
    text = str(text or "")
    n_cjk = len(_CJK_RE.findall(text))
    return -(-(n_cjk * 2 + (len(text) - n_cjk)) // TOKEN_CHAR_DIVISOR)


def budget_tokens(window):
    """这次带历史的名额（token）：不超过 BUDGET_TOKENS，也不超过会话窗口的一半再扣掉基座的固定
    开销——窗口小的会话得给回复与工具留地方，而每次请求都要带的指令文件与工具定义也是从窗口里
    出的。window 未知（0）时只看 BUDGET_TOKENS；再小也留 1 个 token（带不下就是一条说明）。"""
    try:
        win = int(window or 0)
    except (TypeError, ValueError):
        win = 0
    if win <= 0:
        return BUDGET_TOKENS
    return max(1, min(BUDGET_TOKENS, win // 2 - BASE_OVERHEAD_TOKENS))


def _num_ms(n):
    if n != n or n in (float("inf"), float("-inf")):
        return None
    if n > 1000000000000:
        return int(n)
    if n > 1000000000:
        return int(n * 1000)
    return None


def _ts_ms(v):
    """行的时间戳 → epoch 毫秒；读不了返回 None（不带这一项，由基座按顺序补）。数字按秒 / 毫秒认
    （与原生导入同一阈值），字符串先当数字、再当 ISO 时刻。"""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return _num_ms(float(v))
    s = str(v or "").strip()
    if not s:
        return None
    try:
        r = _num_ms(float(s))
    except ValueError:
        r = None
    if r is not None:
        return r
    try:
        return int(datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)
    except Exception:
        return None


def _visible(text):
    """一段可见文字洗干净：整块剥掉命令回显与 IDE 注入、本工程不当用户话的机器块，去终端染色。"""
    t = _CMD_BLOCK_RE.sub(" ", text or "")
    t = _IDE_FILE_RE.sub(" ", t)
    t = _NOISE_BLOCK_RE.sub("", t)
    t = _ANSI_RE.sub("", t)
    return t.replace("\r\n", "\n").strip()


def _no_response(text):
    """助手正文末尾那句合成的「No response requested.」剥掉（与原生导入同一写法）。"""
    return _NO_RESPONSE_RE.sub("", (text or "").rstrip()).rstrip()


def _result_text(b):
    """tool_result 块 → (结果文本, 是不是出错)。"""
    c = b.get("content")
    if isinstance(c, list):
        c = "\n".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
    return ("" if c is None else str(c)).strip(), bool(b.get("is_error"))


def _tool_results(content):
    """一条用户行里的工具结果块：{tool_use_id: (结果文本, 是不是出错)}。"""
    out = {}
    if not isinstance(content, list):
        return out
    for b in content:
        if isinstance(b, dict) and b.get("type") == "tool_result":
            out[b.get("tool_use_id")] = _result_text(b)
    return out


def _user_text(content):
    """一条用户行的可见文字；不是人说的话返回空串。content 是字符串或块列表：工具结果块丢、
    图片块只计数（图片带不过去，留一句让模型知道当时贴过图），其余块的文字洗过之后用空行接起来。"""
    if isinstance(content, str):
        return _visible(content)
    if not isinstance(content, list):
        return ""
    texts, images = [], 0
    for b in content:
        if isinstance(b, str):
            texts.append(b)
        elif isinstance(b, dict):
            if b.get("type") == "tool_result":
                continue
            if b.get("type") == "image":
                images += 1
                continue
            v = b.get("text") if isinstance(b.get("text"), str) else b.get("content")
            if isinstance(v, str) and v.strip():
                texts.append(v)
    parts = [t for t in (_visible(x) for x in texts) if t]
    t = "\n\n".join(parts)
    if images:
        t = ("%s\n[图片 ×%d]" % (t, images)).strip() if t else "[图片 ×%d]" % images
    return t


def _tool_brief(name, inp):
    """一次工具调用的关键参数（一行）：读写了哪个文件、跑了什么命令、搜了什么。"""
    i = inp if isinstance(inp, dict) else {}
    for k in (("file_path", "notebook_path") if name in ("Read", "Write", "Edit", "MultiEdit", "NotebookEdit")
              else ("command", "cmd", "pattern", "url", "query", "path", "description", "prompt")):
        v = i.get(k)
        if isinstance(v, str) and v.strip():
            return k, v.strip()
    return "", ""


def _cut(text, n, total=None):
    """截到 n 字；截过的话尾部标原文长度。total 给了就用它（读库时已把超长结果截到上限，手头的是截后的，
    原长得由调用方带过来）；没给就是 text 自己的长度。"""
    text = str(text or "")
    full = len(text) if total is None else max(int(total or 0), len(text))
    return text if full <= n else text[:n] + "…（共 %d 字）" % full


def _round_text(texts, tools, results, with_tools):
    """一轮的助手消息正文：正文在前；开着增强档时把这一轮的工具调用与结果开头附在后头，不新增
    消息。每次调用两行，以 TOOL_MARK / RESULT_MARK（出错是 RESULT_ERR_MARK）起，回放时照这两个
    行首还原成工具行（zcode_store）。"""
    body = "\n".join(t for t in texts if t).strip()
    if not with_tools or not tools:
        return body
    lines = []
    for t in tools:
        key, val = _tool_brief(t.get("name"), t.get("input"))
        head = "%s%s" % (TOOL_MARK, t.get("name") or "")
        if val:
            head += " %s=%s" % (key, _cut(val.replace("\n", " "), TOOL_INPUT_CHARS))
        lines.append(head)
        r = results.get(t.get("id"))
        if not r:
            lines.append("%s（没有拿到结果）" % RESULT_MARK)
        else:
            lines.append("%s%s" % (RESULT_ERR_MARK if r[1] else RESULT_MARK,
                                   _cut(r[0], TOOL_RESULT_CHARS, r[2] if len(r) > 2 else None)))
    return (body + "\n\n" if body else "") + "\n".join(lines)


class _Collector(object):
    """把转写行攒成「一轮一轮」：一条用户消息开一轮，其后的助手行与工具结果都归这一轮，
    下一条用户消息（或文件结束）把它收成至多一条助手消息。
    skip_renew：这一代开头那条超窗续命注入（本工程注入的「上一会话上下文已超…」+ 上一代的对话主干）
    不当用户话——它概括的上一代转写还在时原样带着上一代，它就是纯重复，还占名额。"""

    def __init__(self, with_tools=True, skip_renew=False):
        self.with_tools = with_tools
        self.skip_renew = bool(skip_renew)
        self.messages = []          # 导入消息：每轮一条 user，后面至多一条 assistant
        self.stats = {"user_rows": 0, "assistant_rows": 0, "tool_use": 0, "tool_result": 0,
                      "thinking": 0, "turns": 0, "synthetic_rows": 0, "no_reply": 0}
        self.summary = ""             # 压缩摘要行（isCompactSummary）的正文
        self._cur = None            # 开着的那一轮：{"texts": […], "tools": […], "results": {…}, "ts": 最后一条助手行的时刻}

    def feed(self, o):
        typ = o.get("type")
        if typ not in ("user", "assistant"):
            return
        msg = o.get("message") if isinstance(o.get("message"), dict) else {}
        if (o.get("isSidechain") or msg.get("isSidechain") or o.get("isSynthetic")
                or o.get("parent_tool_use_id")):
            return                                  # 子代理的行、CLI 自己合成的注入行不进主对话
        if typ == "user":
            self._user(o, msg, msg.get("content"), _ts_ms(o.get("timestamp")))
        else:
            self._assistant(o, msg, msg.get("content"), _ts_ms(o.get("timestamp")))

    def _user(self, o, msg, content, ts):
        self.stats["user_rows"] += 1
        if o.get("isMeta") or msg.get("isMeta"):
            return
        if o.get("isCompactSummary"):
            self.summary = _user_text(content)
            return
        results = _tool_results(content)
        if results and self._cur is not None:
            self.stats["tool_result"] += len(results)
            self._cur["results"].update(results)
        text = _user_text(content)
        if not text or _skip_msg(text):
            return
        if self.skip_renew and text.lstrip().startswith(_renew_prefix()):
            return
        self.close()
        m = {"role": "user", "content": text}
        if ts:
            m["timestamp"] = ts
        self.messages.append(m)
        self.stats["turns"] += 1
        self._cur = {"texts": [], "tools": [], "results": {}, "ts": None}

    def _assistant(self, o, msg, content, ts):
        self.stats["assistant_rows"] += 1
        if self._cur is None:
            return                                  # 第一条用户消息之前的助手行（开场白）：没有归处
        model = str(o.get("model") or msg.get("model") or "")
        if model == SYNTHETIC_MODEL and not (o.get("isApiErrorMessage") or msg.get("isApiErrorMessage")):
            self.stats["synthetic_rows"] += 1       # CLI 自己合成的控制占位，不是模型的回复
            return
        if ts:
            self._cur["ts"] = ts                    # 这一轮的助手消息记在它最后一条助手行的时刻
        if isinstance(content, str):
            self._text(content)
            return
        for b in (content if isinstance(content, list) else []):
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and b.get("text"):
                self._text(b["text"])
            elif b.get("type") == "tool_use":
                self.stats["tool_use"] += 1
                self._cur["tools"].append({"id": b.get("id") or "", "name": b.get("name") or "",
                                           "input": b.get("input") or {}})
            elif b.get("type") == "thinking":
                self.stats["thinking"] += 1

    def _text(self, t):
        t = _no_response(t)
        if t:
            self._cur["texts"].append(t)

    def close(self):
        """把开着的那一轮收成一条助手消息；这一轮没有正文也没有工具的不收（不补占位）。"""
        if self._cur is None:
            return
        body = _round_text(self._cur["texts"], self._cur["tools"], self._cur["results"], self.with_tools)
        if body:
            m = {"role": "assistant", "content": body}
            if self._cur.get("ts"):
                m["timestamp"] = self._cur["ts"]
            self.messages.append(m)
        else:
            self.stats["no_reply"] += 1
        self._cur = None


def history_from_lines(lines, with_tools=True, skip_renew=False):
    """转写 jsonl 的行 → 导入消息。纯函数：给它行（字符串的可迭代对象），回 (messages, stats)。
    messages 每轮一条 user、后面至多一条 assistant，各带 content，读得出时刻的带 timestamp（毫秒）；
    一条都没有时是空列表。stats 里 summary 是压缩摘要行的正文。skip_renew 见 _Collector。"""
    c = _Collector(with_tools=bool(with_tools), skip_renew=bool(skip_renew))
    for raw in lines:
        raw = raw.strip() if isinstance(raw, str) else ""
        if not raw or ('"type":"user"' not in raw and '"type":"assistant"' not in raw):
            continue
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        if isinstance(o, dict):
            c.feed(o)
    c.close()
    c.stats["summary"] = c.summary
    return c.messages, c.stats


def _digest(dropped):
    """被丢轮次的低价摘要：每轮取用户说的第一行（截到 DIGEST_LINE_CHARS 字），只要最近的那几轮、
    总长封顶。模型至少知道之前问过什么，接着聊不至于完全断了线索。"""
    firsts = []
    for m in dropped:
        if m["role"] != "user":
            continue
        line = next((x.strip() for x in m["content"].splitlines() if x.strip()), "")
        if line:
            firsts.append("· " + line[:DIGEST_LINE_CHARS])
    out, used = [], 0
    for line in reversed(firsts[-DIGEST_TURNS:]):
        if used + len(line) > DIGEST_CHARS:
            break
        out.append(line)
        used += len(line)
    out.reverse()
    return out


def _lead_text(dropped, summary, n, too_long=False):
    """并进保留下来的第一条用户消息开头的说明：有压缩摘要的带上它，没有的列出被丢轮次里用户说的
    第一行；丢了轮的话最后单独一行写丢了多少（回放按这一行——形状固定——把整段说明剥掉）。
    n 是丢了的轮数，一轮没丢就只有摘要那部分。"""
    parts = []
    if summary:
        parts.append("更早的对话摘要：\n%s" % summary)
    else:
        lines = _digest(dropped)
        if lines:
            parts.append("更早的对话摘要：\n（下面是更早的对话里每一轮用户说的话的第一行，回复与细节没有带）\n%s"
                         % "\n".join(lines))
    if n:
        parts.append("（更早的 %d 轮对话%s）" % (n, "太长，没能带过来" if too_long else "没有带过来"))
    return "\n\n".join(parts)


def apply_budget(messages, budget_tok, summary=""):
    """带过去的历史超过名额时从最早丢起。返回 (messages, stats)，stats 里 dropped_turns 是丢了几轮。
    压缩摘要与「丢了多少轮」的说明并进保留下来的第一条用户消息的开头——不另起一条；没有压缩
    摘要的给一份低价摘要（_digest）。说明文字自己也占名额，每丢一轮都按当时的说明重算。"""
    budget = max(0, int(budget_tok or 0))
    toks = [estimate_tokens(m["content"]) for m in messages]
    upto = [0]
    for t in toks:
        upto.append(upto[-1] + t)
    starts = [i for i, m in enumerate(messages) if m["role"] == "user"]
    if not starts:
        return [], {"dropped_turns": 0, "turns": 0}
    # 丢到第 k 轮：messages[:starts[k]] 整段不要（开头上没有用户消息的孤儿段随第一轮一起丢）
    k = 0
    while k < len(starts):
        cut = starts[k]
        if estimate_tokens(_lead_text(messages[:cut], summary, k)) + upto[-1] - upto[cut] <= budget:
            break
        k += 1
    if k >= len(starts):
        # 一轮都放不下：留一条说明（有摘要的带上摘要），模型至少知道之前聊过。界面上全部轮次都
        # 还在旧转写里——划界取「任何时刻都早于它」
        keep = [{"role": "user", "content": _lead_text(messages, summary, len(starts), too_long=True)}]
        return keep, {"dropped_turns": len(starts), "turns": 0, "kept_from": ALL_BEFORE}
    keep = list(messages[starts[k]:])
    lead = _lead_text(messages[:starts[k]], summary, k)
    if lead:
        keep[0] = dict(keep[0], content=lead + "\n\n" + keep[0]["content"])
    # 丢了轮时记下保留段第一条的时刻：比它早的旧转写行就是被丢的那一段（首条自己没有时刻就划不了界）
    return keep, {"dropped_turns": k, "turns": sum(1 for m in keep if m["role"] == "user"),
                  "kept_from": int(keep[0].get("timestamp") or 0) if k else 0}


def strip_lead(text, dropped):
    """回放用：导入首条用户消息开头那段说明（压缩摘要 / 低价摘要 +「更早的 N 轮对话没有带过来」）
    剥掉，只留用户原话。被丢的轮次界面照旧从旧转写回放，这段说明在界面上就是重复的。
    只认开头的那一段、行里的轮数还得对得上：说明一定在用户原话之前，用户原话里哪怕抄了这一行
    也不会被当成它。对不上原样返回。"""
    t = str(text or "")
    if not dropped or not (t.startswith("更早的对话摘要：") or t.startswith("（更早的 ")):
        return t
    lines = t.split("\n")
    for i, line in enumerate(lines):
        m = _DROP_NOTE_RE.match(line)
        if m and int(m.group(1)) == int(dropped):
            return "\n".join(lines[i + 1:]).lstrip("\n")
    return t


_SID_RE = re.compile(r"^[0-9A-Za-z-]{1,64}$")


def claude_paths(session_ids, projects_dir=None):
    """这些会话号的转写文件（血统链旧→新），只认找得到的；一个都没有返回空列表。只读。
    会话号只认字母数字加连字符：它是从档案里读出来的，拼进通配模式之前先验一遍，带 * 或路径
    分隔符的不去找（否则会匹配到别的转写，把别人的对话带给基座）。"""
    root = projects_dir or os.path.join(os.path.expanduser("~"), ".claude", "projects")
    out = []
    for csid in session_ids or ():
        csid = str(csid or "").strip()
        if not _SID_RE.match(csid):
            continue
        for cand in glob.glob(os.path.join(root, "*", csid + ".jsonl")):
            out.append(cand)
            break
    return out


class TranscriptUnreadable(Exception):
    """旧转写在，却读不出来（打不开、读到一半出错）。与「转写已经不在了」「没聊过」不同：历史
    本可以带，调用方要按「带不成」办，不能当成没有可带的对话另开一条空会话。"""

    def __init__(self, path):
        Exception.__init__(self, str(path))
        self.path = str(path)


def _parts_text(m):
    return "\n".join(str(p.get("text") or "") for p in (m.get("parts") or []) if p.get("type") == "text").strip()


def store_rounds(msgs, with_tools=True):
    """基座会话库里已有的几轮（zcode_store.messages 的结果，活动链）→ 导入消息，给「历史还没带
    过去、却已经在基座会话里聊过几轮」的会话补迁移时用：这几轮接在旧转写那一段后面一起带给
    新会话。一条用户原话开一轮，其后到下一条用户原话之前的可见回复并成一条助手消息——正文在前，
    工具调用与结果开头按增强档的行首附在后头（与旧转写那一段同一个样子）。时间线、合成行不进；
    迁移带进来的消息也不再带（能走到补迁移的会话，库里不会有导入段；真有也不重复带）。"""
    out, cur = [], None

    def _close():
        nonlocal cur
        if cur is None:
            return
        body = _round_text(cur["texts"], cur["tools"], cur["results"], with_tools)
        if body:
            m = {"role": "assistant", "content": body}
            if cur.get("ts"):
                m["timestamp"] = cur["ts"]
            out.append(m)
        cur = None

    for m in msgs or ():
        if m.get("imported"):
            continue
        pol = m.get("policy")
        if pol == "user":
            _close()
            text = _parts_text(m)
            if not text:
                continue
            u = {"role": "user", "content": text}
            if m.get("time_created"):
                u["timestamp"] = int(m["time_created"])
            out.append(u)
            cur = {"texts": [], "tools": [], "results": {}, "ts": None}
        elif pol == "assistant" and cur is not None:
            for p in m.get("parts") or ():
                typ = p.get("type")
                if typ == "text" and (p.get("text") or "").strip():
                    cur["texts"].append(p["text"])
                elif typ == "tool":
                    state = p.get("state") if isinstance(p.get("state"), dict) else {}
                    call = str(p.get("callID") or "")
                    inp = state.get("input") if isinstance(state.get("input"), dict) else {}
                    out_ = state.get("output")
                    cur["tools"].append({"id": call, "name": p.get("tool") or "", "input": inp})
                    # 读库时超长的 output 已截到上限，原长在 state.output_len（zcode_store._cut_part 记的）
                    cur["results"][call] = ("" if out_ is None else str(out_), state.get("status") == "error",
                                            state.get("output_len"))
            t = m.get("time") if isinstance(m.get("time"), dict) else {}
            at = t.get("completed") or t.get("created") or m.get("time_created")
            if at:
                cur["ts"] = int(at)
    _close()
    return out


def build_import(session_ids, title="", window=0, tools=None, projects_dir=None, store_msgs=()):
    """一个旧会话要带给基座的历史：返回 (importedHistory, stats)；没有一条可带的用户消息时
    importedHistory 是 None（没聊过、只有工具结果的会话——带不成，与另开新会话没有区别）。
    找得到却读不出来的抛 TranscriptUnreadable（见那个类）。store_msgs：这条会话在基座里已经
    聊过的几轮（store_rounds 的输入），接在旧转写那一段后面。
    importedHistory 只带导入口收的键：source、messages，有值才带的 title / createdAt / updatedAt。
    stats 里 dropped_turns 是按名额丢了几轮，kept_from 是保留下来的第一条的时刻（毫秒）——被丢的
    轮次界面还从旧转写回放，以它为界。"""
    paths = claude_paths(session_ids, projects_dir)
    with_tools = tools_enabled() if tools is None else tools
    order = [str(x or "").strip() for x in (session_ids or [])]
    found = {os.path.splitext(os.path.basename(p))[0] for p in paths}
    msgs, stats, summary = [], {}, ""
    for p in paths:
        # 这一代开头若有超窗续命注入，它概括的是血统链上更早的那几代——那些转写还在就不带它
        csid = os.path.splitext(os.path.basename(p))[0]
        earlier = order[:order.index(csid)] if csid in order else []
        skip_renew = any(x in found for x in earlier)
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                part, st = history_from_lines(f, with_tools=with_tools, skip_renew=skip_renew)
        except OSError as e:
            log.warning("旧会话的转写读不出来，这次不带：%s", p, exc_info=True)
            raise TranscriptUnreadable(p) from e
        # 血统链上几代会话的压缩摘要只取最新那一代的：更早的已经被它概括过
        summary = st.pop("summary", "") or summary
        for k, v in st.items():
            stats[k] = stats.get(k, 0) + v
        msgs.extend(part)
    msgs.extend(store_rounds(store_msgs, with_tools))
    if not msgs:
        return None, stats
    msgs, st = apply_budget(msgs, budget_tokens(window), summary)
    stats.update(st)
    imp = {"source": "claudeCode", "messages": msgs}
    title = re.sub(r"\s+", " ", str(title or "")).strip()
    if title:
        imp["title"] = title
    for key, seq in (("createdAt", msgs), ("updatedAt", reversed(msgs))):
        ts = next((m["timestamp"] for m in seq if m.get("timestamp")), None)
        if ts:
            imp[key] = ts
    return imp, stats


def backup(sid, phase, **payload):
    """往迁移备份追加一行（档案同目录下的 zcode_migrate_backup.jsonl）。phase 是 before / after：
    before 存迁移前的整条档案（回滚就靠它），after 存迁到了哪个会话。写不成抛出去——调用方据此
    不迁移：没有备份不动档案。"""
    from .consts import _META_FILE
    path = os.path.join(os.path.dirname(_META_FILE), BACKUP_NAME)
    rec = {"sid": sid, "phase": phase, "at": int(time.time() * 1000)}
    rec.update(payload)
    # 两条旧会话同时首次打开就同时迁移：追加写串在一把锁里，两行记录不交错
    with _backup_lock:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path


def _backup_records():
    """迁移备份里的全部记录，按写入先后；读不了是空的。"""
    from .consts import _META_FILE
    path = os.path.join(os.path.dirname(_META_FILE), BACKUP_NAME)
    try:
        with open(path, "r", encoding="utf-8") as f:
            for raw in f:
                try:
                    rec = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    yield rec
    except OSError:
        return


def lineages_by_session():
    """迁移备份里记着的全部血统链：{基座会话号: [旧会话号…]}（按出现的先后，不重复）。读不了是空字典。"""
    out = {}
    for rec in _backup_records():
        old = rec.get("old_session_id")
        sess = str(rec.get("session_id") or "")
        if rec.get("phase") != "after" or not sess or not old:
            continue
        chain = out.setdefault(sess, [])
        if old not in chain:
            chain.append(old)
    return out


def lineage_of(session_id):
    """迁移备份里记着的：这个基座会话是从哪个旧会话迁来的。返回血统链（旧会话号的列表），没记过
    或读不了是空列表。注册表条目丢了、按会话库找回时用它把血统链带回来。"""
    return lineages_by_session().get(str(session_id or "")) or []


def recovery_of(sid, session_id):
    """注册表条目丢了、按会话库找回时能从迁移备份里带回来的：{"meta": 迁移前的整条档案, "migrated_at":
    迁移时刻, "dropped_turns": 丢了多少轮, "kept_from": 保留段第一条的时刻, "lineage": 血统链}。
    没记过返回空字典。同一会话目录迁过几次（带不成重试）的，认与这个基座会话号配对的那一次：
    before 记迁移前的档案，紧随其后的 after 记迁到了哪个会话。血统链是迁移前档案里已有的那几代
    加上直接前代——迁移前就换过几代的旧会话，找回后更早那几代的旧转写照样被认领。"""
    last_before, found = {}, None
    for rec in _backup_records():
        if rec.get("sid") != sid:
            continue
        if rec.get("phase") == "before":
            last_before = rec.get("meta") if isinstance(rec.get("meta"), dict) else {}
        elif rec.get("phase") == "after" and rec.get("session_id") == session_id:
            found = (last_before, rec)
    if found is None:
        return {}
    old, rec = found[0], found[1]
    chain = []
    for x in list(old.get("lineage") or []) + [rec.get("old_session_id")]:
        if x and x not in chain:
            chain.append(x)
    try:
        dropped, kept_from = int(rec.get("dropped_turns") or 0), int(rec.get("kept_from") or 0)
    except (TypeError, ValueError):
        dropped, kept_from = 0, 0
    return {"meta": old, "migrated_at": int(rec.get("at") or 0),
            "dropped_turns": max(0, dropped), "kept_from": max(0, kept_from), "lineage": chain}
