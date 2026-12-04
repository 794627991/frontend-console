# -*- coding: utf-8 -*-
"""文档「边做边看」的引导文本守卫（2026-12-04 用户令）。

用户原话：**「只要是在工具内生成任何相关文档，必须侧边栏打开，给用户看！
边做边看是关键使用场景」**。起因是实测事故：做一份 18 页 PPT，AI 全部做完
才回复，面板一次都没开，用户全程没看到中间效果。

「必须打开」由工具保证（harness 的文档监视，守卫在 tests/test_doc_watch.py），
引导文本只负责工具管不了的那一半——文件什么时候写出来。这里钉住两处都不许回退：
  1. 每条会话的系统提示带一段（bridges.doc_bridge_text，无条件注入）；
  2. 内置的生成 / 查看技能正文明写这条铁律——技能是模型真正会读的详细文档。

并钉住措辞如实：不要求 AI 为了「让面板打开」去调工具（那是自动的），也不许把
铁律收窄成「多页或多轮的活才适用」（上一版就是这么写的——单页的活被排除在外）。
引导文本向模型承诺的三件事（自动打开 / 只留最新一份 / 图片不顶走文档）各有一条
行为对照。
"""
import inspect
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module", autouse=True)
def _isolation_gate(isolation_gate):
    """闸门在 conftest.py：先自检比对函数，再让被测环境自己报告临时目录。
    （行为对照那条会导入 src 并在 tmp_path 里写文件。）"""


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8-sig") as f:
        return f.read()


GENERATORS = ("pptx", "docx", "pdf", "xlsx")
VIEWERS = ("pptx-viewer", "docx-viewer", "pdf-viewer", "xlsx-viewer")


def test_doc_brief_is_injected_into_every_session():
    """拼装点：start() 的系统提示表里必须有它，且无条件。"""
    from src.harness import bridges, session
    start_src = inspect.getsource(session.HarnessSession.start)
    assert "doc_bridge_text()" in start_src, (
        "边做边看引导段没被注入——AI 会继续把整份文档做完才交")
    txt = bridges.doc_bridge_text()
    assert txt.startswith("【文档边做边看】")
    # 如实：面板由工具自动打开；AI 要管的是「文件什么时候写出来」
    assert "自动在右侧面板打开" in txt and "不需要你调" in txt
    assert "落盘" in txt and "第一版" in txt and "每完成一轮修改" in txt
    assert "open_document" in txt and "show_in_viewer" in txt and "绝对路径" in txt
    # 不许把铁律收窄成「多页或多轮的活才适用」
    assert "多页或多轮" not in txt


def test_doc_brief_is_in_bridge_fingerprint():
    """并进指纹——否则升级后本版之前启动的活会话不热更，规矩吃不到。"""
    from src.harness import bridges
    a = bridges._bridge_fp("m")
    orig = bridges.doc_bridge_text
    try:
        bridges.doc_bridge_text = lambda: orig() + "X"
        b = bridges._bridge_fp("m")
    finally:
        bridges.doc_bridge_text = orig
    assert a != b, "_bridge_fp 不含 doc_bridge_text：升级后活会话不会换新词"


def test_generator_skills_forbid_batch_then_hand_over():
    """四个生成技能都要写明这条——模型读的是技能正文，不是只看系统提示一眼。"""
    for d in GENERATORS:
        s = _read("skills", d, "SKILL.md")
        assert "边做边看（铁律）" in s, ("生成技能缺边做边看铁律", d)
        assert "自动在 AI 会话右侧的文档面板打开" in s and "每改一轮" in s, d
        assert "open_document" in s and "show_in_viewer" in s, d


def test_viewer_skills_tell_how_to_iterate():
    """四个查看技能都写明「自动打开 → 每改一轮再落盘一次」。"""
    for d in VIEWERS:
        s = _read("skills", d, "SKILL.md")
        assert "边做边看（铁律）" in s, ("viewer 技能缺边做边看铁律", d)
        assert "自动在右侧的文档面板打开" in s and "每改一轮" in s and "show_in_viewer" in s, d


def test_no_skill_narrows_the_rule_to_multi_page_work():
    """铁律对每一份文档都成立。上一版写的是「多页或多轮的活不要攒到最后才交」——
    单页的活就被排除在外了（用户令：「只要是在工具内生成任何相关文档」）。"""
    for d in GENERATORS + VIEWERS:
        s = _read("skills", d, "SKILL.md")
        assert "边做边看（铁律）" in s, d            # 前提：这一份确实写了铁律（否则上面的检查空转）
        assert "多页或多轮" not in s, ("铁律被收窄成多页 / 多轮才适用", d)


def test_no_text_still_tells_the_ai_to_open_itself():
    """「请 AI 记得打开」的措辞不许回来（AGENTS.md）：查看技能上新段加进去之后，上面
    那句旧的「生成之后用 open_document 打开，让用户能和你一起看结果」还留着，两句话
    紧挨着互相矛盾。只查新句在、不查旧句不在，这种残留就钉不住。"""
    from src.harness import bridges
    txt = bridges.doc_bridge_text()
    assert "不用你再调" not in txt and "不需要你调" in txt        # 前提：查看技能与系统提示的措辞不同，别串了
    for d in VIEWERS:
        s = _read("skills", d, "SKILL.md")
        assert "自动在右侧的文档面板打开" in s and "不用你再调" in s, d
        assert "让用户能和你一起看结果" not in s, ("查看技能里还留着「用 open_document 打开」的旧句", d)
        assert "之后，用 `open_document` 打开" not in s, d
    # open_document 的正当用途（切回这一份）在新段里说清了
    for d in VIEWERS:
        assert "切回这一份时用 `open_document`" in _read("skills", d, "SKILL.md"), d


def test_no_text_tells_the_ai_to_stop_halfway_for_a_nod():
    """「先出前几页看方向，对了再往下扩」读作「停在半路等用户点头」。可 AI 一停下来
    提问，用户的话要走收件箱、到这一轮结束才送得到——停下的结果是一份半成品加一句
    「方向对吗」。系统提示第 2 条原先的括注「听反馈 → 再改」是同一个读法。"""
    from src.harness import bridges
    texts = [bridges.doc_bridge_text()] + [_read("skills", d, "SKILL.md") for d in GENERATORS + VIEWERS]
    for s in texts:
        assert "边做边看" in s                                     # 前提：读的是带铁律的那份文本
        assert "对了再往下扩" not in s and "听反馈" not in s
        assert "停在半路" in s and "接着往下" in s, (
            "没写明「接着往下做、不必停在半路等点头」——技能里的第一版与「要不要停」口径要一致", s[:40])
    assert "一次写出全部内容" in texts[0] and "一次生成十几页" not in texts[0]   # 铁律句不举页数，单页的活也在内
    assert "自动打开不靠你在回复里写路径" in texts[0]                   # 回复里给路径是兜底，不是打开的前提


def test_what_the_brief_promises_is_what_the_watch_does(tmp_path):
    """引导文本向模型承诺的三件事，机制里各有一条行为对照——措辞与实现不许脱节。"""
    from src.harness import bridges
    from src.harness.doc_watch import DocWatch
    txt = bridges.doc_bridge_text()
    opened = []
    w = DocWatch(str(tmp_path), ("pptx", "docx", "pdf", "xlsx", "png"), ("png",),
                 lambda p: opened.append(os.path.basename(p)) or (True, ""))

    def round_(tid, name):
        w.on_tool_use(tid, "Bash", ["build"])
        (tmp_path / name).write_bytes(b"x")
        w.on_tool_result(tid, "done")
        assert w.wait_idle()

    assert "自动在右侧面板打开" in txt and "不需要你调" in txt
    round_("b1", "Deck.pptx")                    # 不调任何工具：文件一落盘就打开
    assert opened == ["Deck.pptx"]
    assert "只留最新的一份" in txt
    round_("b2", "v2.pptx")
    assert opened == ["Deck.pptx", "v2.pptx"]     # 逐版打开，面板最终是最新那份
    assert "图片不会把文档顶走" in txt
    round_("b3", "slide-1.png")
    assert opened == ["Deck.pptx", "v2.pptx"]     # 同一回合：质检图不切走面板
