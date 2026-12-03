# -*- coding: utf-8 -*-
"""裸调 os.replace / os.rename 的静态守卫。

为什么：Windows 上刚写完的文件、刚解压的目录会被安全软件扫上几秒，这时换名报
WinError 5；裸调一次失败就放弃 = 那一次保存 / 落位静默丢。同一个病根散落在四个
不相干的模块里，全量测试一晚各撞一次（每次不是同一条、单条复跑都过）。所以换名
一律走带等待的封装：
  app_state.replace_retry(src, dst, budget=…[, op=os.rename])     src/ 下各域用这个
  res_install._rename_wait / skills_repo._replace_retry            上面那个的薄封装
  build_docenv._replace_wait、build._replace_wait                  不引用 app_state 的脚本
这里按 AST 找「直接调用 os.replace / os.rename」的地方（认 import os as 别名、函数内
导入；字符串的 .replace、pathlib 的 .rename、只取函数对象不调用，都不算）。

tests/bare_rename_baseline.json 是尚未治理的存量（{文件: {代码片段: 处数}}），必须与
扫描结果完全一致：新增即红；治理掉之后也要收紧基线——
    python tests/test_no_bare_rename.py --update-baseline
"""
import ast
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE = os.path.join(ROOT, "tests", "bare_rename_baseline.json")
SCAN_DIRS = ("src", "tools")
SKIP_DIRS = {"__pycache__", "node_modules", "vendor", ".temp", ".git"}
OPS = ("replace", "rename")
HOW_TO_FIX = ("换名走带等待的封装：src/ 下用 app_state.replace_retry(src, dst, "
              "budget=REPLACE_WAIT)（目录换位传 op=os.rename；请求线程里的保存把预算给短）；"
              "res 域可用 res_install._rename_wait；不引用 app_state 的脚本自带一份等待"
              "（见 build_docenv._replace_wait）")


def _aliases(tree):
    """这个文件里指向 os 模块的名字（import os / import os as x， anywhere）。"""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.asname or a.name for a in node.names if a.name == "os")
    return names


def _from_os_imports(tree, src):
    """from os import replace / rename：导入本身就是绕开等待的入口，按导入行报。"""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "os" and any(
                a.name in OPS for a in node.names):
            out.append((node.lineno, ast.get_source_segment(src, node) or ""))
    return out


def scan(root):
    """{相对路径(正斜杠): [(行号, 代码片段), …]}——只读扫描，不改任何文件。

    源码里有带 UTF-8 BOM 的文件（proxy.py / version.py 等）：读取必须用 utf-8-sig，
    否则 BOM 留在首字符、ast.parse 报 U+FEFF；而解析失败**不能静默跳过**——那等于
    整个文件不设防（第一版就这样漏掉了 proxy.py 的 3 处）。"""
    found = {}
    for sub in SCAN_DIRS:
        base = os.path.join(root, sub)
        if not os.path.isdir(base):
            continue
        for dp, dns, fns in os.walk(base):
            dns[:] = [d for d in dns if d not in SKIP_DIRS and not d.startswith(".")]
            for fn in sorted(fns):
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dp, fn)
                with open(path, encoding="utf-8-sig") as f:
                    src = f.read()
                try:
                    tree = ast.parse(src, filename=path)
                except SyntaxError as e:
                    raise AssertionError("守卫读不懂这个文件，不能跳过（否则它不设防）："
                                         "%s\n%s" % (path, e)) from None
                hits = list(_from_os_imports(tree, src))
                aliases = _aliases(tree)
                if aliases:
                    for node in ast.walk(tree):
                        if (isinstance(node, ast.Call)
                                and isinstance(node.func, ast.Attribute)
                                and node.func.attr in OPS
                                and isinstance(node.func.value, ast.Name)
                                and node.func.value.id in aliases):
                            hits.append((node.lineno,
                                         ast.get_source_segment(src, node) or ""))
                if hits:
                    rel = os.path.relpath(path, root).replace("\\", "/")
                    found[rel] = sorted(hits)
    return found


def _counts(found):
    """{文件: {去空白的代码片段: 处数}}——比行号稳：行号随编辑漂移，片段不漂。"""
    out = {}
    for path, hits in found.items():
        c = out.setdefault(path, {})
        for _lineno, seg in hits:
            k = " ".join(seg.split())
            c[k] = c.get(k, 0) + 1
    return out


def _diff(base, got):
    """(新增的, 已消失的)——两边都是 {文件: {片段: 处数}}。基线里 `_` 开头的键是
    注解（_notes：每个留下来的文件为什么不接等待），不参与比较。"""
    new, gone = {}, {}
    for path, segs in got.items():
        for seg, n in segs.items():
            extra = n - base.get(path, {}).get(seg, 0)
            if extra > 0:
                new.setdefault(path, {})[seg] = extra
    for path, segs in base.items():
        if path.startswith("_"):
            continue
        for seg, n in segs.items():
            less = n - got.get(path, {}).get(seg, 0)
            if less > 0:
                gone.setdefault(path, {})[seg] = less
    return new, gone


def _fmt(d):
    return "\n".join("  %s：%s" % (p, "、".join("`%s`×%d" % (s, n) for s, n in sorted(v.items())))
                     for p, v in sorted(d.items()))


def _load_baseline():
    with open(BASELINE, encoding="utf-8") as f:
        return json.load(f)


def _write_baseline(counts):
    """按扫描结果重写基线。`_notes`（人工写的「这个文件为什么不接等待」）原样带
    过去，只丢掉已经治理掉的文件的注解——注解是判定记录，不能被更新冲掉。"""
    try:
        old_notes = _load_baseline().get("_notes", {})
    except (OSError, ValueError):
        old_notes = {}
    if not isinstance(old_notes, dict):
        old_notes = {}
    ordered = {p: dict(sorted(v.items())) for p, v in sorted(counts.items())}
    notes = {"_notes": {p: why for p, why in sorted(old_notes.items()) if p in ordered}}
    with open(BASELINE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(dict(notes, **ordered), f, ensure_ascii=False, indent=1)
        f.write("\n")


# ---- 守卫本体 ----

def test_no_new_bare_rename_calls():
    got = _counts(scan(ROOT))
    new, gone = _diff(_load_baseline(), got)
    assert not new, ("新增了裸调 os.replace / os.rename（刚写完的文件会被安全软件扫上几秒，"
                     "一次失败就丢那一次保存 / 落位）：\n%s\n%s" % (_fmt(new), HOW_TO_FIX))
    assert not gone, ("这些裸调已经治理掉了，基线要收紧——"
                      "python tests/test_no_bare_rename.py --update-baseline\n%s" % _fmt(gone))


# ---- 变异自检：扫描器在沙箱样本上「该报的报、不该报的不报」 ----

def _put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def test_scan_catches_every_spelling(tmp_path):
    """四种写法都要抓到：直呼、模块级别名、函数内别名、from os import。"""
    _put(tmp_path / "src" / "a.py", "import os\nos.replace('a', 'b')\n")
    _put(tmp_path / "src" / "d" / "b.py", "import os as _o\n_x = 1\n_o.rename('a', 'b')\n")
    _put(tmp_path / "tools" / "c.py", "def f():\n    import os as o\n    return o.replace('a', 'b')\n")
    _put(tmp_path / "tools" / "e.py", "from os import rename as rn\n")
    found = scan(str(tmp_path))
    assert set(found) == {"src/a.py", "src/d/b.py", "tools/c.py", "tools/e.py"}
    assert [ln for ln, _ in found["src/d/b.py"]] == [3]            # 行号是真的调用处


def test_scan_spares_look_alikes(tmp_path):
    """长得很像但不是裸调的，一个都不许报。"""
    _put(tmp_path / "src" / "ok.py", '''
import os
from pathlib import Path
from src.app_state import replace_retry
def f(p, tmp, s, a, b):
    replace_retry(tmp, p, budget=8.0)
    fn = os.replace if a else None        # 只取函数对象不调用（底座就是这么做的）
    s.replace("a", "b")                   # 字符串方法
    Path(p).rename("x")                   # pathlib 的方法
    x = object()
    x.replace(a, b)                       # 别的对象的方法
    os.replace_retry = 1                  # 名字像，attr 不是 replace 本身
''')
    _put(tmp_path / "tools" / "node_modules" / "k" / "z.py", "import os\nos.replace('a', 'b')\n")
    _put(tmp_path / "src" / "__pycache__" / "y.py", "import os\nos.replace('a', 'b')\n")
    assert scan(str(tmp_path)) == {}


def test_scan_reads_files_with_a_bom_and_refuses_to_skip_unparsable_ones(tmp_path):
    """带 UTF-8 BOM 的文件（proxy.py / version.py 就是）照样要扫；读不懂的文件不许
    静默跳过——那等于整个文件不设防（第一版两样都犯了）。"""
    _put(tmp_path / "src" / "bom.py", "import os\nos.replace('a', 'b')\n")
    p = tmp_path / "src" / "bom.py"
    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())
    assert set(scan(str(tmp_path))) == {"src/bom.py"}
    _put(tmp_path / "tools" / "broken.py", "def f(:\n")
    with pytest.raises(AssertionError, match="不能跳过"):
        scan(str(tmp_path))


def test_diff_reports_both_directions():
    base = {"a.py": {"os.replace(x, y)": 2}, "gone.py": {"os.rename(a, b)": 1}}
    got = {"a.py": {"os.replace(x, y)": 1, "os.rename(q, r)": 1}}
    new, gone = _diff(base, got)
    assert new == {"a.py": {"os.rename(q, r)": 1}}
    assert gone == {"a.py": {"os.replace(x, y)": 1}, "gone.py": {"os.rename(a, b)": 1}}
    assert _diff({}, {}) == ({}, {})      # 两边都空：没有差异（空转的对照在下面）


def test_notes_travel_with_the_baseline(tmp_path, monkeypatch):
    """`_notes` 是人工写的判定记录（这个文件为什么不接等待）：不参与比较、更新基线
    时原样带过去，只丢掉已经治理掉的文件的注解。"""
    monkeypatch.setattr(sys.modules[__name__], "BASELINE", str(tmp_path / "b.json"))
    base = {"_notes": {"src/a.py": "为什么不清", "src/gone.py": "已治理的文件的注解"},
            "src/a.py": {"os.replace(x, y)": 1}, "src/gone.py": {"os.rename(a, b)": 1}}
    with open(tmp_path / "b.json", "w", encoding="utf-8") as f:
        json.dump(base, f, ensure_ascii=False)
    got = {"src/a.py": {"os.replace(x, y)": 1}}
    new, gone = _diff(_load_baseline(), got)
    assert new == {} and list(gone) == ["src/gone.py"]     # _notes 自己不算「消失的文件」
    _write_baseline(got)
    back = _load_baseline()
    assert back["_notes"] == {"src/a.py": "为什么不清"}
    assert list(back)[0] == "_notes" and back["src/a.py"] == {"os.replace(x, y)": 1}


def test_guard_fails_on_a_new_bare_call_in_a_sandbox(tmp_path, monkeypatch):
    """对照：在沙箱副本里新增一处裸调，守卫本体必须红（证明不是空转）。"""
    monkeypatch.setattr(sys.modules[__name__], "ROOT", str(tmp_path))
    monkeypatch.setattr(sys.modules[__name__], "BASELINE", str(tmp_path / "b.json"))
    _put(tmp_path / "src" / "a.py", "import os\nos.replace('a', 'b')\n")
    with open(tmp_path / "b.json", "w", encoding="utf-8") as f:
        json.dump({"src/a.py": {"os.replace('a', 'b')": 1}}, f)
    test_no_new_bare_rename_calls()                          # 原样：绿
    _put(tmp_path / "src" / "new.py", "import os\nos.replace('c', 'd')\n")
    with pytest.raises(AssertionError, match="新增了裸调"):
        test_no_new_bare_rename_calls()
    _put(tmp_path / "src" / "new.py", "x = 1\n")              # 治理掉：基线外的绿回来
    test_no_new_bare_rename_calls()
    with open(tmp_path / "b.json", "w", encoding="utf-8") as f:   # 基线比实际多：要提示收紧
        json.dump({"src/a.py": {"os.replace('a', 'b')": 1},
                   "src/gone.py": {"os.rename(a, b)": 1}}, f)
    with pytest.raises(AssertionError, match="基线要收紧"):
        test_no_new_bare_rename_calls()


if __name__ == "__main__":
    import pytest
    if "--update-baseline" in sys.argv:
        _write_baseline(_counts(scan(ROOT)))
        print("基线已更新：%s" % BASELINE)
        sys.exit(0)
    sys.exit(pytest.main([__file__, "-q"] + [a for a in sys.argv[1:]]))
