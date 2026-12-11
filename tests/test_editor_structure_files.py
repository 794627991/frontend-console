# -*- coding: utf-8 -*-
"""编辑器拒写的结构文件：Office 的宏启用 / 模板 / 放映变体。

用户原话「允许打开xlsm 以及其他类似的拓展文件」——查看器认它们（只读），编辑器照样拒写：
这些也是 zip 包，写成文本一样毁文件。tests/test_editor_binary.py 是脚本式的，全量不跑它，
这条行为防线放在这里进全量；名单本身的一致性由 tests/test_doc_anchor.py 的守卫钉着。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.editor.editor_files import _safe_ext_path, _text_kind  # noqa: E402

VARIANTS = ("docm", "dotx", "dotm", "xlsm", "xltx", "xltm",
            "pptm", "potx", "potm", "ppsx", "ppsm")


@pytest.mark.parametrize("ext", VARIANTS)
def test_editor_refuses_to_write_office_variants_whatever_the_user_picks(tmp_path, ext):
    p = tmp_path / ("a." + ext)
    p.write_bytes(b"PK\x03\x04" + b"\x00" * 500)
    assert _text_kind(p) == "binary"
    assert _safe_ext_path(str(p)) is None
    # 用户在打开方式弹窗里明确选了编辑器也不放行：另存一次文件就毁了
    assert _safe_ext_path(str(p), force=True) is None


def test_variants_that_look_like_text_are_still_refused(tmp_path):
    """结构文件看的是后缀，不看内容：内容碰巧全是可读字符也一样拒。"""
    for ext in VARIANTS:
        p = tmp_path / ("b." + ext)
        p.write_bytes(b"hello\n" * 500)
        assert _text_kind(str(p)) == "binary", ext
        assert _safe_ext_path(str(p), force=True) is None, ext
