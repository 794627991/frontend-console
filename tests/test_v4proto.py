# -*- coding: utf-8 -*-
"""v4 协议纯函数黄金夹具测试（Python 端）。

与 web/js/harness/v4proto.js 跑同一份 tests/v4_golden/golden.json——
双端语义一致是「投影+apply 纯函数共用」的可执行替身（ZCode 双端共享
代码，我们用共享夹具）。另含 wire_snapshot 尾窗与 removed 屏障的单测。
"""
import copy
import importlib.util
import json
import os
import random
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# v4proto 是纯函数模块，直接按文件加载（包 __init__ 牵连 consts/app_state）
_spec = importlib.util.spec_from_file_location(
    "v4proto", os.path.join(ROOT, "src", "harness", "v4proto.py"))
P = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P)

GOLDEN = os.path.join(ROOT, "tests", "v4_golden", "golden.json")


class TestGoldenApplyCoalesce(unittest.TestCase):
    def _cases(self):
        with open(GOLDEN, "r", encoding="utf-8") as f:
            return json.load(f)

    def test_python_apply_and_coalesce(self):
        for c in self._cases():
            with self.subTest(case=c["name"]):
                snap = copy.deepcopy(c["snapshot0"]) if c.get("snapshot0") \
                    else P.new_snapshot("")
                P.apply_deltas(snap, c["deltas"])
                self.assertEqual(snap, c["expect"], c["name"])
                if c.get("expect_coalesced"):
                    co = P.coalesce(c["deltas"])
                    self.assertEqual(co, c["expect_coalesced"], c["name"])
                    # 语义保持：apply(coalesce(ds)) ≡ apply(ds)
                    snap2 = copy.deepcopy(c["snapshot0"]) if c.get("snapshot0") \
                        else P.new_snapshot("")
                    P.apply_deltas(snap2, co)
                    self.assertEqual(snap2, snap, c["name"] + " equiv")

    def test_js_golden_same_cases(self):
        """JS 端跑同一夹具（node 在场则校验，不在场跳过不误报）。"""
        js = os.path.join(ROOT, "web", "js", "harness", "v4proto.js")
        try:
            r = subprocess.run(
                [sys.executable.replace("python", "node").replace("python3", "node"),
                 js, "--golden", GOLDEN]
                if False else ["node", js, "--golden", GOLDEN],
                capture_output=True, text=True, timeout=30,
                shell=(os.name == "nt"))
        except (OSError, subprocess.TimeoutExpired):
            self.skipTest("node 不可用")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("GOLDEN OK", r.stdout + r.stderr)


class TestWireSnapshot(unittest.TestCase):
    def test_tail_window(self):
        snap = P.new_snapshot("e")
        for i in range(1, 11):
            P.apply_delta(snap, P.d_row_appended(
                P.mk_row(i, "t", "marker", i, i, mkind="sysnote", text="x")))
        w = P.wire_snapshot(snap, tail=4)
        self.assertEqual([r["rowId"] for r in w["rows"]], [7, 8, 9, 10])
        self.assertEqual(w["total"], 10)          # total 仍是全量账
        self.assertEqual(w["firstRowId"], 7)

    def test_tail_turns_window(self):
        # a41：按回合裁窗——窗保最后 N+1 个完整回合（user 行数），回合内
        # 行（thinking/tool）不拦腰截断；行数 tail 作绝对上限兜底
        snap = P.new_snapshot("e")
        rid = 0
        for t in range(1, 6):                     # 5 轮，每轮 user+thinking+tool
            for kind, txt in (("user_input", "u%d" % t),
                              ("reasoning", "th"), ("tool_call", "tl")):
                rid += 1
                P.apply_delta(snap, P.d_row_appended(
                    P.mk_row(rid, "t%d" % t, kind, rid, rid, text=txt)))
        w = P.wire_snapshot(snap, tail_turns=2)   # 保最后 2+1=3 个 user 行起
        kinds = [r["kind"] for r in w["rows"]]
        self.assertEqual(kinds.count("user_input"), 3)
        self.assertEqual(kinds[0], "user_input")   # 窗起点=完整回合头
        self.assertEqual(w["turnsTotal"], 5)       # 真源仍是全量
        self.assertEqual(w["firstRowId"], 7)       # 第 3 轮 user 行=rowId 7
        # 行数兜底：tail_turns 裁完后仍超 tail 再按行裁
        w2 = P.wire_snapshot(snap, tail=4, tail_turns=99)
        self.assertEqual(len(w2["rows"]), 4)

    def test_unknown_op_noop(self):
        snap = P.new_snapshot("")
        P.apply_delta(snap, {"op": "row.moved", "rowId": 1})   # 封闭集外
        self.assertEqual(snap["rows"], [])
        self.assertEqual(snap["total"], 0)

class TestOlderPages(unittest.TestCase):
    """往上翻时取更早的一页、首屏只给尾部一窗（用户拍板「全按照zcode来，只读模式可以退役」）：页只按行数取，
    取到投影的第一行为止，不看回合——回合的行在投影里不一定连在一起，按回合找头靠不住；首屏被截断的回合
    由前端再取一页补齐。"""

    def _snap(self, turns=30):
        """每个回合三行：回合头、用户消息、一段思考；行号 1 起连续（第 k 回合是 3k-2、3k-1、3k）。"""
        snap = P.new_snapshot("e")
        rid = 0
        for t in range(1, turns + 1):
            for kind in ("turn_header", "user_input", "reasoning"):
                rid += 1
                P.apply_delta(snap, P.d_row_appended(P.mk_row(
                    rid, "t%d" % t, kind, rid, rid,
                    text="u%d" % t if kind == "user_input" else "")))
        return snap

    def test_a_page_is_the_rows_right_before_the_cursor(self):
        rows = self._snap()["rows"]
        page, more = P.older_rows(rows, 85, 4)
        self.assertEqual([r["rowId"] for r in page], [81, 82, 83, 84])      # 游标之前的最后 4 行，从半截回合开始也不管
        self.assertTrue(more)
        page, more = P.older_rows(rows, 85, 0)                              # 不限行数：游标之前的全给
        self.assertEqual(([r["rowId"] for r in page][:2], page[-1]["rowId"], more), ([1, 2], 84, False))
        page, more = P.older_rows(rows, 4, 10)                              # 前面的不够一页：有多少给多少
        self.assertEqual(([r["rowId"] for r in page], more), ([1, 2, 3], False))
        self.assertEqual(P.older_rows(rows, 1, 4), ([], False))             # 前面一行都没有
        self.assertEqual(P.older_rows(rows, 0, 4), ([], False))
        self.assertEqual(P.older_rows([], 5, 4), ([], False))

    def test_pages_walk_back_to_the_very_first_row(self):
        rows = self._snap(40)["rows"]
        got, before, pages = [r["rowId"] for r in rows[-7:]], rows[-7]["rowId"], 0
        more = True
        while more:
            page, more = P.older_rows(rows, before, 9)
            self.assertEqual(page[-1]["rowId"] + 1, before)                 # 紧接着接上，不重不漏
            got = [r["rowId"] for r in page] + got
            before = page[0]["rowId"]
            pages += 1
        self.assertEqual((got, before, more), (list(range(1, 121)), 1, False))   # 取到第一行为止
        self.assertEqual(pages, 13)                                         # 113 行：12 页 9 行 + 最后一页 5 行

    def test_turns_do_not_have_to_be_contiguous(self):
        # 真实形态：回合 a 的行被回合 w 的两行隔开。页与首屏只认行号，不看回合
        snap = P.new_snapshot("e")
        spec = ((1, "a", "turn_header"), (2, "a", "user_input"), (3, "a", "reasoning"), (4, "w", "turn_header"),
                (5, "w", "assistant_text"), (6, "a", "assistant_text"), (7, "a", "tool_call"),
                (8, "b", "turn_header"), (9, "b", "user_input"), (10, "b", "assistant_text"))
        for rid, tid, kind in spec:
            P.apply_delta(snap, P.d_row_appended(P.mk_row(rid, tid, kind, rid, rid, text="")))
        page, more = P.older_rows(snap["rows"], 6, 2)
        self.assertEqual(([r["rowId"] for r in page], more), ([4, 5], True))   # 离游标最近的 2 行，不是回合 a 的头
        w = P.wire_snapshot(snap, tail_turns=0, last_rows=4)
        self.assertEqual(([r["rowId"] for r in w["rows"]], w["firstRowId"], w["older"]), ([7, 8, 9, 10], 7, True))
        w = P.wire_snapshot(snap, tail_turns=0, since_row=6)
        self.assertEqual([r["rowId"] for r in w["rows"]], [6, 7, 8, 9, 10])

    def test_snapshot_comes_out_for_a_range(self):
        snap = self._snap()
        w = P.wire_snapshot(snap, tail_turns=5)                # 旧画法：整个回合窗口，从最上面那个回合的用户消息行起
        self.assertEqual((w["firstRowId"], len(w["rows"]), w["turnsTotal"], w["older"]), (74, 17, 30, True))
        self.assertNotIn("windowTurns", w)
        w = P.wire_snapshot(snap, tail_turns=5, last_rows=10)   # 首屏只看行数：回合窗口管不着它
        self.assertEqual((w["firstRowId"], len(w["rows"]), w["older"], w["turnsTotal"]), (81, 10, True, 30))
        w = P.wire_snapshot(snap, tail_turns=0, last_rows=10)
        self.assertEqual((w["firstRowId"], len(w["rows"]), w["older"]), (81, 10, True))
        w = P.wire_snapshot(snap, tail_turns=5, last_rows=500)  # 要的行数比有的多：整个都给，前面没有了
        self.assertEqual((w["firstRowId"], len(w["rows"]), w["older"]), (1, 90, False))
        w = P.wire_snapshot(snap, tail_turns=5, since_row=10)   # 前端带着它已有的第一行来：从那一行出到末尾，不受回合窗口限制
        self.assertEqual((w["rows"][0]["rowId"], w["rows"][-1]["rowId"], w["older"]), (10, 90, True))
        w = P.wire_snapshot(snap, tail_turns=5, since_row=74)   # 正好从窗口起点开始：前面还有
        self.assertEqual((w["firstRowId"], w["older"]), (74, True))
        w = P.wire_snapshot(snap, tail_turns=5, since_row=1)    # 它有的就是从头起：不用再往前翻
        self.assertEqual((w["firstRowId"], w["older"]), (1, False))
        w = P.wire_snapshot(P.new_snapshot("e"), tail_turns=21, last_rows=10)   # 空会话
        self.assertEqual((w["rows"], w["firstRowId"], w["older"]), ([], 0, False))

    def test_woken_turns_count_no_turn_but_their_rows_still_come(self):
        # 被叫醒的回合没有用户消息（b，夹在 c 与 d 之间）：不计回合数，行照给
        woken = P.new_snapshot("e")
        rowspec = ((1, "a", "turn_header"), (2, "a", "user_input"), (3, "a", "assistant_text"),
                   (4, "c", "turn_header"), (5, "c", "user_input"), (6, "c", "assistant_text"),
                   (7, "b", "turn_header"), (8, "b", "assistant_text"),
                   (9, "d", "turn_header"), (10, "d", "user_input"), (11, "d", "assistant_text"))
        for rid, tid, kind in rowspec:
            P.apply_delta(woken, P.d_row_appended(P.mk_row(rid, tid, kind, rid, rid, text="x")))
        w = P.wire_snapshot(woken, tail_turns=1)              # 旧画法的回合窗口：最后 2 个用户回合，连同夹在后面的 b
        self.assertEqual(([r["rowId"] for r in w["rows"]], w["turnsTotal"], w["older"]),
                         ([5, 6, 7, 8, 9, 10, 11], 3, True))
        w = P.wire_snapshot(woken, tail_turns=0, last_rows=4)  # 首屏只看行数：从 b 的中间截断
        self.assertEqual(([r["rowId"] for r in w["rows"]], w["older"]), ([8, 9, 10, 11], True))


if __name__ == "__main__":
    unittest.main()


class TestIndexIsOnlyAnAccelerator(unittest.TestCase):
    """索引只让找行变快：带它推进与不带它推进，投影必须逐行相同；它自己要与行始终对得上。"""

    def test_random_walks_match_the_plain_apply(self):
        for seed in (11, 23, 977):
            with self.subTest(seed=seed):
                self._walk(seed)

    def _walk(self, seed):
        rng = random.Random(seed)
        plain, quick, ix = P.new_snapshot("e"), P.new_snapshot("e"), P.Index()
        used = []
        for step in range(4000):
            # 行号多半取出现过的（才撞得上「已存在」「换行」「流式追加」），操作另抽：砍尾的居多、偶尔砍掉一大半
            rid = rng.choice(used) if used and rng.random() < 0.6 else step + 1
            if rid not in used:
                used.append(rid)
            kind = rng.choice(("user_input", "assistant_text", "tool_call", "user_input", "marker"))
            text = rng.choice(("", "问", "答" * 5, "  ", "续接"))
            op = rng.random()
            if op < 0.3:
                d = P.d_row_appended(P.mk_row(rid, "t%d" % (rid % 7), kind, step, step, text=text))
            elif op < 0.55:
                d = P.d_row_upserted(P.mk_row(rid, "t%d" % (rid % 7), kind, step, step,
                                              text=text, status="success"))
            elif op < 0.98:
                d = P.d_row_delta(rid, rng.choice(("text", "summary", "nope")), text)
            else:
                cut = rng.randrange(len(used))
                d = P.d_row_removed(used[min(cut, len(used) * 19 // 20)] if rng.random() < 0.7 else used[cut])
            P.apply_delta(plain, d)
            P.apply_delta(quick, d, ix)
            rows = plain["rows"]
            self.assertEqual((quick["rows"], quick["total"]), (rows, plain["total"]), (step, d))
            self.assertEqual(ix.at, {r["rowId"]: i for i, r in enumerate(rows)}, step)
            self.assertEqual(P.wire_first(rows, 3, ix), P.wire_start_row(rows, 3), step)
            self.assertEqual(P.wire_first(rows, 22, ix), P.wire_start_row(rows, 22), step)
        self.assertGreater(len(plain["rows"]), 100, "前提：真的攒下了上百行")
        self.assertTrue(3 < sum(1 for r in plain["rows"] if P._user_turn(r)), "前提：用户回合头够裁一个窗口")

    def test_rows_changed_behind_the_apply_still_find_their_way(self):
        """有人绕过推进直接改了 rows（测试、巡检会这么干）：行数变了，下一次找行发现对不上，索引自己重建；
        登记的那一格对不上的，退回线性找。只改行号、行数不变的那种改法不在保证范围里（见 Index）。"""
        snap, ix = P.new_snapshot("e"), P.Index()
        for rid in range(1, 6):
            P.apply_delta(snap, P.d_row_appended(P.mk_row(rid, "t", "assistant_text", rid, rid, text="")), ix)
        snap["rows"][:] = snap["rows"][1:4]
        self.assertEqual(P.row_at(snap, 2, ix), 0)
        self.assertEqual(ix.at, {2: 0, 3: 1, 4: 2})
        snap["rows"][0] = dict(snap["rows"][0], rowId=77)
        self.assertEqual(P.row_at(snap, 2, ix), -1, "登记的那一格不是它：退回线性找")
        snap["rows"].append(P.mk_row(99, "t", "user_input", 9, 9, text="后塞的"))
        self.assertEqual((P.wire_first(snap["rows"], 1, ix), P.wire_first(snap["rows"], 0, ix)), (0, 0))
        self.assertEqual(ix.heads, [99])

    def test_finding_a_row_does_not_walk_the_rows(self):
        """索引是全的时候找一行只看一眼登记：没登记就是没有，不把全部行扫一遍确认——每追加一行都要查一次重，
        扫一遍就是重放一个上万行的会话时最贵的一项。"""
        touched = []

        class Counted(list):
            def __iter__(self):
                for x in list.__iter__(self):
                    touched.append(1)
                    yield x

            def __getitem__(self, k):
                touched.append(1)
                return list.__getitem__(self, k)
        snap, ix = P.new_snapshot("e"), P.Index()
        snap["rows"] = Counted()
        for rid in range(1, 51):
            P.apply_delta(snap, P.d_row_appended(P.mk_row(rid, "t", "marker", rid, rid)), ix)
        del touched[:]
        self.assertEqual(P.row_at(snap, 51, ix), -1)
        self.assertEqual(touched, [], "没登记的行号把全部行扫了一遍")
        self.assertEqual(P.row_at(snap, 50, ix), 49)
        self.assertEqual(len(touched), 1)
        del touched[:]
        P.apply_delta(snap, P.d_row_appended(P.mk_row(1, "t", "marker", 0, 0)), ix)      # 重复追加：查重后不动
        self.assertLessEqual(len(touched), 2, "重复的追加把全部行扫了一遍")

    def test_a_duplicate_row_id_still_answers_like_the_plain_apply(self):
        """两行同一个行号（不该有，可它来了）：谁先来认谁，与线性找一致。"""
        plain, quick, ix = P.new_snapshot("e"), P.new_snapshot("e"), P.Index()
        for snap in (plain, quick):
            P.apply_delta(snap, P.d_row_appended(P.mk_row(1, "t", "assistant_text", 1, 1, text="甲")))
            snap["rows"].append(dict(snap["rows"][0], text="乙"))      # 手工塞出来的重复行号
        d = P.d_row_upserted(P.mk_row(1, "t", "assistant_text", 2, 2, text="丙"))
        P.apply_delta(plain, d)
        P.apply_delta(quick, d, ix)
        self.assertEqual([r["text"] for r in quick["rows"]], ["丙", "乙"])
        self.assertEqual(quick, plain)
