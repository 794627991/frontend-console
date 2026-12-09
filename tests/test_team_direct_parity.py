# -*- coding: utf-8 -*-
"""用户 @ 岗位的写法：后端与前端两份实现对拍。

规则由后端定（roster.parse_direct，发送时它裁决）。前端为了在输入框里把「会被送达的
@ 记号」标出颜色，把同一段切分规则又写了一遍（teamdirect.js 标记段里的 parseDirect）。
两份实现各测各的测不出漂移——这里拿同一批句子同时喂两边，目标岗位、正文、每个记号在
原文里的位置都必须一致；颜色才等于「一定送得到」。

钉住的写法（用户拍板「一个@接一个成员，并且不支持@加空格这种」；顿号连写不支持）：
@ 审核 不算点名；@设计、执行 只点了设计；@设计 @执行 才是两个。

对拍分两层：
  · 字符层——全码点上两端各认哪些「名字字符」与空白。后端认的名字字符前端必须都认
    （前端少认一个，记号就短一截、看着像岗位名，后端却读得更长不认：标了色却送不到）；
    前端多认的只许是后端那边还没分配的码点（用户打不出来，多认只会漏标）；
  · 句子层——每个已分配、又不算名字字符的字符都拿来当「行首那个字符」「名字后面那个
    字符」「两个目标之间那个字符」试一遍，另加确定性枚举的多目标与固定种子的随机句。

起一个 node 子进程跑前端那段纯函数（做法同 tests/js 的用例：切出标记段放进 vm）；脚本与
数据走 stdin，不落盘、不联网。岗位表是这里自己造的，不读真实的 config.json。
"""
import functools
import json
import os
import random
import shutil
import subprocess
import sys
import unicodedata

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.harness.team import roster as R                     # noqa: E402

needs_node = pytest.mark.skipif(not shutil.which("node"), reason="本机没有 node")

# 默认四个岗位，外加三个名字里带连字符、带罗马数字、带 CJK 扩展区汉字的岗位——名字字符
# 的认定靠它们盯
POSTS = R.default_roster() + R.clean_roster([
    {"name": "ui-review", "archetype": "explorer"}, {"name": "Ⅷ号", "archetype": "worker"},
    {"name": "\U00020000号", "archetype": "worker"}])
NAMES = [p["name"] for p in POSTS]

# 与 tests/test_team_roster.py 的解析表同一批句子，再加两份实现容易走样的边界：
# BOM、零宽字符、控制字符、组合重音、代理对（emoji）、罗马数字、上标数字、CJK 扩展区的汉字
FIXED = [
    "@审核 帮我看下刚才的改动有没有越界", "@设计 @执行 接口按 v2 来", "@审核 @张三 再看一眼",
    "@审核\n帮我看看", "@审核\u3000全角空格也算空白", "   @审核 前后有空白   ", "@审核 @审核 重复点名只算一次",
    "@审核", "@设计 @不存在正文紧挨着它", "你好 @审核", "叫审核 看一下", "@x.y 是配置文件",
    "@审核审核 帮我", "@审 核 帮我", "@张三 @审核 你看", "", "@@审核 帮我",
    "@审核，帮我把这段改一下", "@审核：帮我看下", "@设计、执行 接口按 v2 来", "@审核，",
    "@审核：：连着几个分隔标点都算", "@审核,半角标点不替用户删", "@设计 ::before 怎么写",
    "@审核#2 看看", "@审核2 名字后面还是名字字符", "@张三，你看看", "@，审核 前面没有名字",
    "@ 审核 看一下", "@设计 @ 执行 接口按 v2 来", "@设计，@执行 接口按 v2 来",
    "@ui-review，看一下", "@ui-reviewer 看一下", "@ui-review-2 看一下", "@Ⅷ号 看一下", "@Ⅷ 看一下",
    "@审核² 看一下", "@审核\U0001f600 看一下", "@审核\U0001f600看一下", "@审核\U0001f680\U0001f600 看一下",
    "@审核\u0301 看一下", "@审核\u200b 看一下", "@审核\u0085看一下", "@审核\u001c看一下",
    "@审核\u001f\u001d 看一下", "\ufeff@审核 看一下", "@审核 \ufeff 看一下", "@审核\ufeff看一下",
    "@审核\u2003\u2029 看一下", "@审核\u3000\u3000\n  看一下",
    "@审核\U00020000看一下", "@审核\U0002a6df 看一下", "@审核\U0001f600\U00020000看一下",
    "@\U00020000号 看一下", "@\U00020000 看一下", "@设计 @\U00020000号，看一下", "@审核@\U00020000号 看一下",
    "\u001c@审核 看一下", "\u0085 @审核，看一下", "\u001f\r\n@设计 @执行 接口按 v2 来",
]

# 比对函数：目标岗位（去重后的顺序）与正文都要相等
def _differs(text, got):
    targets, body = R.parse_direct(text, POSTS)
    seen = []
    for m in got["targets"]:
        if m["name"] not in seen:
            seen.append(m["name"])
    return seen != [p["name"] for p in targets] or got["body"] != body


def _node(script):
    """起一个 node 跑完这段脚本，取回它写出来的 JSON。脚本与数据走 stdin，不落盘。"""
    p = subprocess.run(["node", "--input-type=commonjs"], input=script, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=ROOT, timeout=300)
    assert p.returncode == 0, "前端那段没跑起来：\n" + p.stderr[-1500:]
    return json.loads(p.stdout)


def _front_end(pure, texts):
    """把 teamdirect.js 的纯函数段放进 node 的 vm 里跑，一趟跑完整批句子。输入框着色的两步
    原样走：mayDirect 说不用看的，前端不会标色——目标按空的算，后端要是认，这一句就报出来。"""
    return _node("const vm = require('node:vm');\n"
                 "const PURE = %s;\nconst DATA = %s;\n"
                 "const ctx = { DATA };\n"
                 "vm.runInNewContext(PURE + '\\nthis.parseDirect = parseDirect; this.mayDirect = mayDirect;', ctx);\n"
                 "process.stdout.write(JSON.stringify(DATA.texts.map(t => {\n"
                 "  const r = ctx.parseDirect(t, DATA.names);\n"
                 "  return ctx.mayDirect(t) ? r : { targets: [], body: r.body };\n"
                 "})));\n"
                 % (json.dumps(pure, ensure_ascii=False),
                    json.dumps({"texts": texts, "names": NAMES}, ensure_ascii=False)))


def _pure_segment():
    """teamdirect.js 的标记段原文。标记没了必须报，不许静默跳过。"""
    with open(os.path.join(ROOT, "web", "js", "harness", "teamdirect.js"), encoding="utf-8-sig") as f:
        src = f.read()
    a, b = src.find("// <team-direct>"), src.find("// </team-direct>")
    assert a >= 0 and b > a, "teamdirect.js 里找不到标记段 <team-direct>（挪了位置就改这里）"
    return src[a:b]


def _every_char():
    """全部码点拼成一串（跳过代理区：孤立代理不是字符）。"""
    return "".join(chr(cp) for cp in range(0x110000) if not 0xD800 <= cp <= 0xDFFF)


@functools.lru_cache(maxsize=None)
def _predicates():
    """全码点上两端各认哪些字符。后端拿它真正用的那几样（记号的正则、str.isspace、分隔标点
    的常量）在整串码点上跑；前端把标记段里的 NAME_CHAR、isSpace、SEPARATORS 在同一串上跑。
    返回 {"name": {字符}, "space": {字符}, "separators": "…"} 各一份。"""
    every = _every_char()
    back = {"name": set("".join(m.group() for m in R._RE_TOKEN.finditer(every))),
            "space": {c for c in every if c.isspace()}, "separators": R._SEPARATORS}
    front = _node("const vm = require('node:vm');\n"
                  "const PURE = %s;\n"
                  "const ctx = {};\n"
                  "vm.runInNewContext(PURE + '\\nthis.NAME_CHAR = NAME_CHAR; this.SEPARATORS = SEPARATORS;"
                  " this.isSpace = isSpace;', ctx);\n"
                  "let all = '';\n"
                  "for (let cp = 0; cp < 0x110000; cp++) if (cp < 0xD800 || cp > 0xDFFF) all += String.fromCodePoint(cp);\n"
                  "const name = Array.from(all.match(new RegExp(ctx.NAME_CHAR.source, ctx.NAME_CHAR.flags + 'g')) || [])\n"
                  "  .map(c => c.codePointAt(0));\n"
                  "const space = [];\n"
                  "for (const c of all) if (ctx.isSpace(c)) space.push(c.codePointAt(0));\n"
                  "process.stdout.write(JSON.stringify({ name, space, separators: ctx.SEPARATORS }));\n"
                  % json.dumps(_pure_segment(), ensure_ascii=False))
    front = {"name": {chr(cp) for cp in front["name"]}, "space": {chr(cp) for cp in front["space"]},
             "separators": front["separators"]}
    return back, front


def _not_seen(seen, wanted):
    """wanted 认、seen 不认的码点（从小到大）。"""
    return sorted(ord(c) for c in wanted - seen)


def _unassigned(codepoints):
    return [cp for cp in codepoints if unicodedata.category(chr(cp)) != "Cn"]


def _name_samples():
    """名字字符的抽样：后端的记号正则在整串码点上吃出来的每一段，各取头、尾和中间几个。
    字符层证明的是「正则认这个字符」，证明不了前端是拿着它怎么问的——非 BMP 的字符在 JS
    字符串里是两个码元，按码元问的实现在这儿露馅。"""
    out = []
    for m in R._RE_TOKEN.finditer(_every_char()):
        seg = m.group()
        step = max(1, len(seg) // 6)
        out += [seg[k] for k in sorted(set(range(0, len(seg), step)) | {len(seg) - 1})]
    return out


def _sweep():
    """句子层的字符扫描。每个「已分配、又不算名字字符」的字符各造三句：行首那个字符
    （算不算空白）、名字后面那个字符（算不算分隔标点，还是正文）、两个目标之间那个字符。
    名字字符另按段抽样造后两句。未分配的码点与私用区不进来：前端在未分配码点上的认定
    本来就比后端宽（见字符层那条用例），句子层只对两端认定一致的字符要求逐句一致。"""
    back, _ = _predicates()
    out = []
    for c in _every_char():
        if c in back["name"] or unicodedata.category(c) in ("Cn", "Co"):
            continue
        out.append(c + "@审核 看一下")             # 行首：算不算空白
        out.append("@审核" + c + "看一下")          # 名字后面：算不算分隔标点，还是正文
        out.append("@设计" + c + "@执行 看一下")    # 两个目标之间
    for c in _name_samples():
        out.append("@审核" + c + "看一下")          # 名字字符：记号跟着变长，不再是岗位
        out.append("@设计" + c + "@执行 看一下")
    return out


def _sentences():
    """固定的一批；确定性枚举的两个目标（每个岗位 × 每种间隔 × 每个岗位 × 正文前的几种
    写法——多目标、分隔标点靠枚举，不靠运气）；字符扫描；固定种子生成的随机句子。"""
    rng = random.Random(20261209)
    anywhere = ["@", "审核", "设计", "执行", "探查", "张三", " ", "\u3000", "\n", "，", "、", "；", "：", ":",
                ",", ".", "#", "-", "2", "看", "一下", "\U0001f600", "\ufeff", "\u200b", "ui-review",
                "Ⅷ号", "²", "x", "Ⅷ", "\u0085", "\U00020000", "\U00020000号"]
    out = list(FIXED)
    gaps = [" ", "\u3000", "\n", " \n", "，", "、", "；", "：", "， ", "、\u3000", "\u3000，\u3000", "：："]
    tails = [("", "看一下"), (" ", "接口按 v2 来"), ("，", ""), ("：", "在吗"), (" ", "@张三 你看"),
             ("、", "看看"), ("\n", "@审核 再看一眼")]
    out += ["@%s%s@%s%s%s" % (a, gap, b, tail, body)
            for a in NAMES for gap in gaps for b in NAMES for tail, body in tails]
    out += _sweep()
    out += ["".join(rng.choice(anywhere) for _ in range(rng.randint(1, 10))) for _ in range(500)]
    leading = ["审核", "设计", "执行", "探查", "张三", " ", " ", "，", "、", "；", "：", "@", "@", "\n", "2",
               "#", "-", "看", "ui-review", "Ⅷ号", "\U0001f600", ",", ".", "执行", "审核"]
    out += [rng.choice(["", " ", "\u3000", " \n"]) + "@" + "".join(
        rng.choice(leading) for _ in range(rng.randint(1, 7))) for _ in range(700)]
    return out


def _u16(text, start, end):
    """按 JS 的下标切：前端的 start / end 是 UTF-16 码元的下标，不是码点的。"""
    raw = text.encode("utf-16-le")
    return raw[2 * start:2 * end].decode("utf-16-le")


@needs_node
def test_the_front_end_never_fails_to_see_a_name_character_the_back_end_sees():
    """颜色等于「一定送得到」，靠的是字符层这三条。"""
    back, front = _predicates()
    # 自检：「前端少认」得报得出来——先拿一个已知少认了的结果试一次
    assert _not_seen(front["name"] - {"审"}, back["name"])[:1] == [ord("审")], "比对不会报「前端少认」"
    assert not _not_seen(front["name"], back["name"]), "后端认的名字字符里有前端不认的：会标了色却送不到"
    # 前端多认的：只许是后端那边还没分配的码点。自检——多认一个已分配的标点得报得出来
    assert _unassigned(_not_seen(back["name"], front["name"] | {"#"})) == [ord("#")], "比对不会报「前端多认」"
    extra = _not_seen(back["name"], front["name"])
    assert not _unassigned(extra), "前端把后端已分配、却不算名字字符的字符当成了名字的一部分（只会漏标）：%r" % [
        "U+%04X" % cp for cp in _unassigned(extra)[:20]]
    assert front["space"] == back["space"], "两端的空白认定不一样"
    assert back["space"] - {" "} != front["space"], "比对不会报空白不一样"
    assert front["separators"] == back["separators"], "两端的分隔标点不一样"


@needs_node
def test_the_front_end_marking_agrees_with_the_back_end_on_every_rule():
    texts = _sentences()
    got = _front_end(_pure_segment(), texts)
    assert len(got) == len(texts), "前端那段跑丢/跑多了句子"
    # 比对自检：「不一致」这个结论只能来自证明过会报不同的比对——先拿一个已知不同的结果
    # 试一次，再把真实结果逐句比过去
    assert _differs(FIXED[0], {"targets": [], "body": "x"}), "比对函数不会报不同"
    bad = [(t, g) for t, g in zip(texts, got) if _differs(t, g)]
    assert not bad, "前后端解析不一致 %d 句，头一句：%r → %r" % (len(bad), bad[0][0], bad[0][1])
    # 每个记号在原文里的位置：切出来必须正好是「@岗位名」（着色按这个区间画）
    for t, g in zip(texts, got):
        for m in g["targets"]:
            assert _u16(t, m["start"], m["end"]) == "@" + m["name"], (t, m)


def test_the_agreed_sentences_actually_reach_every_branch():
    """空结果先问一句会报吗：这批句子要真的走到过命中、多个目标、分隔标点、带正文这几条
    路，不然上面的「全部一致」只是一堆不命中的句子在对拍。"""
    stat = {"hit": 0, "multi": 0, "separator": 0, "body": 0}
    for t in _sentences():
        targets, body = R.parse_direct(t, POSTS)
        if targets:
            stat["hit"] += 1
            stat["multi"] += len(targets) > 1
            stat["separator"] += any(c in t for c in "，、；：")
            stat["body"] += bool(body)
    assert stat["hit"] >= 150 and stat["multi"] >= 25, stat
    assert stat["separator"] >= 40 and stat["body"] >= 100, stat


def test_the_writing_the_user_settled_on_is_what_the_back_end_accepts():
    """用户拍板「一个@接一个成员，并且不支持@加空格这种」，顿号连写不支持。"""
    assert R.parse_direct("@ 审核 看一下", POSTS) == ([], "@ 审核 看一下"), "@ 后面加空格不算点名"
    assert [p["name"] for p in R.parse_direct("@设计、执行 接口按 v2 来", POSTS)[0]] == ["设计"], \
        "顿号连写的第二个名字不带 @：不是目标，是正文"
    assert [p["name"] for p in R.parse_direct("@设计 @执行 接口按 v2 来", POSTS)[0]] == ["设计", "执行"]
    assert [p["name"] for p in R.parse_direct("@设计 @ 执行 接口按 v2 来", POSTS)[0]] == ["设计"], \
        "第二个 @ 后面加空格：从它开始全是正文"
