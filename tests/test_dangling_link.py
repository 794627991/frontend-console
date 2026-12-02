# -*- coding: utf-8 -*-
"""skills_repo._drop_dangling_link 的三种情况（2026-12-01 评审）：

  · 本地盘符在、目标路径不在  → 真悬空，摘掉链接本身
  · 目标还在                  → 不摘（可能是用户特意建的，比如把技能目录指到别的盘）
  · 目标所在的盘符暂时够不着   → 不是悬空，不摘。U 盘没插、subst 的临时盘符撤了都是
    这种；摘掉它、换成内置技能，等于擅自拆了用户特意建的链接，盘一接回来内置的那份
    还会盖在用户自己的技能上

连接点用真实的 mklink /J 建；「暂时够不着」用 subst 挂一个临时盘符、建完连接点再
撤掉来模拟，用完即删。只在测试身份的临时目录里建东西。"""
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("FC_TEST_CHILD", "1")
import src.app_state as _app_state  # noqa: F401  触发测试自隔离（临时目录钉进工程内 .temp）
from src.harness import skills_repo as sr  # noqa: E402


def _junction(link, target):
    r = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", link, target], capture_output=True)
    return r.returncode == 0


@pytest.fixture
def arena(tmp_path):
    """隔离自证：建连接点的临时目录必须在 FC_STATE_DIR 所在的工程内 .temp 下——
    没有隔离开关就直接失败，不在别处建任何东西。"""
    iso = os.environ.get("FC_STATE_DIR")
    top = os.path.normcase(os.path.dirname(iso)) if iso else ""
    assert iso and os.path.normcase(os.path.abspath(str(tmp_path))).startswith(top), (
        "测试自隔离未生效（FC_STATE_DIR 为空或临时目录不在它旁边）——拒绝运行：%s" % tmp_path)
    yield tmp_path


def _free_drive():
    for cand in "ZYXWVUTSRQPONMLKJIHGF":
        if not os.path.exists(cand + ":\\"):
            return cand + ":"
    return None


def test_truly_dangling_link_is_dropped_and_live_one_is_kept(arena):
    # 本地盘符在、目标路径不在：真悬空
    gone = os.path.join(str(arena), "早已不存在", "docx")
    a = os.path.join(str(arena), "a")
    assert _junction(a, gone), "这台机器上建不了连接点"
    assert not os.path.exists(a)
    assert sr._target_root_reachable(a)
    assert sr._drop_dangling_link(a) is True and not os.path.lexists(a)
    assert not os.path.exists(gone)                    # 目标本来就没有，也没被建出来
    # 目标还在：不摘
    live = os.path.join(str(arena), "还在", "docx")
    os.makedirs(live)
    c = os.path.join(str(arena), "c")
    assert _junction(c, live)
    assert sr._drop_dangling_link(c) is False and os.path.lexists(c)
    assert os.path.isdir(live)
    # 不是链接的普通目录、空落点：不动，也不报错
    plain = os.path.join(str(arena), "plain")
    os.makedirs(plain)
    assert sr._drop_dangling_link(plain) is False and os.path.isdir(plain)
    assert sr._drop_dangling_link(os.path.join(str(arena), "没有这个")) is False


def test_link_whose_drive_is_only_temporarily_unreachable_is_kept(arena):
    """盘符暂时够不着（subst 的临时盘符撤掉）：不是悬空，不摘。"""
    drv = _free_drive()
    if not drv:
        pytest.skip("没有空余盘符，这一种没法模拟")
    mounted = os.path.join(str(arena), "挂载点")
    os.makedirs(os.path.join(mounted, "skills", "docx"))
    r = subprocess.run(["subst", drv, mounted], capture_output=True)
    if r.returncode != 0 or not os.path.isdir(drv + "\\skills\\docx"):
        pytest.skip("这台机器上 subst 挂不上临时盘符（rc=%s）" % r.returncode)
    b = os.path.join(str(arena), "b")
    try:
        assert _junction(b, drv + "\\skills\\docx")
        assert os.path.isdir(b)                        # 盘符在：目标是活的
        assert sr._drop_dangling_link(b) is False
    finally:
        subprocess.run(["subst", drv, "/D"], capture_output=True)
    # 盘符撤了：目标访问不到，但它所在的盘只是暂时够不着
    assert not os.path.exists(b)
    assert sr._target_root_reachable(b) is False
    assert sr._drop_dangling_link(b) is False and os.path.lexists(b)
    assert os.path.isdir(os.path.join(mounted, "skills", "docx"))   # 目标内容原样
    # 盘接回来，链接又是活的——这正是不能摘的理由
    r = subprocess.run(["subst", drv, mounted], capture_output=True)
    if r.returncode == 0:
        try:
            assert os.path.isdir(b)
        finally:
            subprocess.run(["subst", drv, "/D"], capture_output=True)


def test_targets_that_cannot_be_told_apart_are_left_alone_and_not_probed(tmp_path, monkeypatch):
    """目标在 UNC 共享、没有盘符的卷上，或是空的：一律算「够不着」，不摘，而且**不去
    探测**（UNC 探一下可能卡住几十秒）。链接在本地（tmp_path 下），readlink 换成
    「返回给定的目标」。

    对抗审更正：原来把链接路径和目标写成了同一个值——去掉 UNC 的专门判断也测不出来，
    看着像冗余。真实情形下 dirname(链接) 是本地目录，剥掉前缀后的「UNC\\主机\\…」
    会被当成相对路径拼到它下面，算出一个在的盘符，于是判成「真悬空」。"""
    link = os.path.join(str(tmp_path), "docx")
    assert os.path.isdir(os.path.dirname(link))
    real_exists = os.path.exists

    def never(p):
        raise AssertionError("对分不清在不在的目标不该去探测：" + p)

    def tells(target):
        monkeypatch.setattr(os, "readlink", lambda p: target)
        os.path.exists = never                 # 探测即失败
        try:
            return sr._target_root_reachable(link)
        finally:
            os.path.exists = real_exists

    for target in ("\\\\?\\UNC\\server\\share\\dir",       # 连接点指向网络共享
                   "\\\\server\\share\\dir",              # 目录符号链接指向网络共享
                   "\\\\?\\Volume{01234567-89ab-cdef-0123-456789abcdef}\\dir",   # 无盘符的卷
                   "\\\\?\\", ""):                          # 前缀后面什么都没有
        assert tells(target) is False, target
    assert os.path.exists is real_exists
    # 对照：本地盘符路径要靠探测回答（盘符在不在），这里允许调 exists
    gone = _free_drive()
    if gone:
        monkeypatch.setattr(os, "readlink", lambda p: "\\\\?\\" + gone + "\\nope\\dir")
        assert sr._target_root_reachable(link) is False
    monkeypatch.setattr(os, "readlink", lambda p: "\\\\?\\" + os.path.dirname(link) + "\\nope\\dir")
    assert sr._target_root_reachable(link) is True


def test_relative_target_is_resolved_next_to_the_link(tmp_path, monkeypatch):
    """创建时给相对路径的符号链接，readlink 返回的就是相对路径、不带扩展前缀：按链接
    所在目录解析后再判。（对抗审：原用例说测这个，输入却全是绝对路径——把整段相对
    解析删掉它照样绿，而真相对目标的结果已经从 True 变成 False。）"""
    link = os.path.join(str(tmp_path), "docx")
    monkeypatch.setattr(os, "readlink", lambda p: "..\\..\\" + os.path.basename(str(tmp_path)) + "\\nope")
    assert sr._target_root_reachable(link) is True      # 解析到本地固定盘上一个不存在的位置


def test_remote_and_optical_drives_count_as_unreachable(tmp_path, monkeypatch):
    """网络映射盘、光驱在不在随时会变，一律算「够不着」；盘符本身不在也算；可移动盘
    （U 盘）盘符在就是插着，照常判。打桩系统的两个调用，不依赖这台机器的硬件。"""
    import ctypes
    k32 = ctypes.windll.kernel32
    link = os.path.join(str(tmp_path), "docx")
    monkeypatch.setattr(os, "readlink", lambda p: "\\\\?\\E:\\skills\\docx")
    state = {"kind": 4, "mask": 1 << (ord("E") - ord("A"))}
    monkeypatch.setattr(k32, "GetDriveTypeW", lambda root: state["kind"])
    monkeypatch.setattr(k32, "GetLogicalDrives", lambda: state["mask"])
    for kind, want in ((4, False),                    # DRIVE_REMOTE：网络映射盘
                       (5, False),                    # DRIVE_CDROM
                       (6, False),                    # DRIVE_RAMDISK
                       (0, False), (1, False),        # 未知 / 没有根目录
                       (3, True),                     # DRIVE_FIXED
                       (2, True)):                    # DRIVE_REMOVABLE
        state["kind"] = kind
        assert sr._target_root_reachable(link) is want, kind
    state["kind"] = 3
    state["mask"] = 0
    assert sr._target_root_reachable(link) is False     # 盘符本身不在：U 盘没插、临时盘符撤了
