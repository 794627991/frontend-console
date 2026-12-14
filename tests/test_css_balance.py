# -*- coding: utf-8 -*-
"""样式表的花括号必须平衡：web/style/*.css 逐个扫，剥掉注释与引号串之后数深度——任何位置深度为负（多出一个右花括号）、
文件末尾不为零（有块没收尾）、注释或引号没收尾，都报出行号。
样式是从出错处开始错误恢复的：多出一个右花括号，后面整份规则的解析都错位，页面的高度悄悄变了，却不报任何错
（单测全绿、探针也报通过——只有滚动趟的步数对不上才看得出来）。"""
import io
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STYLE = os.path.join(ROOT, "web", "style")


def scan(text):
    """扫一份样式表的文本，返回问题清单：每条 (行号, 说明)。注释与引号串里的花括号不算。"""
    bad = []
    depth = 0
    i, n, line = 0, len(text), 1
    quote = None               # 正在引号串里：引号本身；否则 None
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
            continue
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c in "\"'":
            quote = c
            i += 1
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                bad.append((line, "注释没有收尾"))
                return bad
            line += text.count("\n", i, end)
            i = end + 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth < 0:
                bad.append((line, "多出一个右花括号"))
                depth = 0
        i += 1
    if quote:
        bad.append((line, "引号没有收尾"))
    if depth != 0:
        bad.append((line, "文件末尾还有 %d 个块没有收尾" % depth))
    return bad


def _styles():
    return sorted(n for n in os.listdir(STYLE) if n.endswith(".css"))


def test_style_sheets_are_balanced():
    names = _styles()
    assert names, "没找到样式表"
    bad = []
    for name in names:
        with io.open(os.path.join(STYLE, name), encoding="utf-8-sig") as f:
            for line, why in scan(f.read()):
                bad.append("%s 第 %d 行 %s" % (name, line, why))
    assert not bad, "样式表的花括号不平衡：\n" + "\n".join(bad)


@pytest.mark.parametrize("text, want", [
    # 会报的
    ("a { b: c; }\n}\n", [(2, "多出一个右花括号")]),                        # 孤立的右花括号：这次事故的形态
    ("a { b: c;", [(1, "文件末尾还有 1 个块没有收尾")]),                   # 块没有收尾
    ("@media print {\n  a { }\n", [(3, "文件末尾还有 1 个块没有收尾")]),    # 嵌套的块只收了一层（行号是文件末尾那一行）
    ("/* 没有收尾的注释", [(1, "注释没有收尾")]),
    ("a { content: \"没有收尾; }", [(1, "引号没有收尾"), (1, "文件末尾还有 1 个块没有收尾")]),
    # 不报的
    ("", []),
    ("/* { } 这里的花括号在注释里 { */\na { }\n", []),
    ('a::before { content: "{"; }\nb::after { content: \'}\'; }\n', []),   # 引号串里的花括号
    ("a::before { content: '\\\"'; }\n", []),                              # 转义的引号不结束引号串
    ("@media (min-width: 760px) {\n  html:root .a { color: red; }\n  html:root .b { &:hover { color: blue; } }\n}\n", []),
    ("/* 第一行 {\n   第二行 */\n}\n", [(3, "多出一个右花括号")]),          # 跨行的注释：行号照数
])
def test_scan(text, want):
    assert scan(text) == want
