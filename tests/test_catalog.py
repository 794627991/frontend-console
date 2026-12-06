# -*- coding: utf-8 -*-
"""外部依赖唯一清单的守卫（src/res/catalog.py）。

清单是探测、在线安装、打包前备齐、状态中心的共同来源——它错一处，四处在同一处
一起错，所以这里钉的是「清单自己必须成立」的几条不变量：
  · 每个下载项都有官方校验值、解包方式、官方地址，且登记了国内可达的通道；
  · 所有东西都装进工具目录（卸载时随用户数据保留）；
  · 首启自动准备的顺序先让 AI 能用、最慢的放最后，安装包形态不去做源码形态的事；
  · 清单模块保持纯净（不 import app_state、不读环境、不碰文件）。
末尾两个用例是守卫的自检：拿一份故意改坏的副本证明这些检查会报。"""
import ast
import hashlib
import importlib.util
import os
import re
import sys

import pytest

from src.res import catalog, mirrors

HEX = {"sha256": re.compile(r"^[0-9a-f]{64}$"), "sha512": re.compile(r"^[0-9a-f]{128}$")}
UNPACKS = {catalog.UNPACK_ZIP, catalog.UNPACK_TGZ, catalog.UNPACK_7Z_SFX, catalog.UNPACK_MSI}
SOURCES = {"bundled", "download", "dev", "optional"}


def _spec_problems(cat, k, spec):
    """一条下载规格（主规格或兜底规格）自己必须成立的东西。校验值、大小、解包方式、
    通道、官方地址都是**按规格**登记的——只查主规格的话，给兜底包漏写校验值时这里
    全绿，而运行时它会从镜像下回来、再在校验那一步出问题（对抗评审 2026-12-06）。"""
    out = []
    tag = k if spec is cat.get(k) else "%s（兜底包 %s）" % (k, spec.get("file"))
    if spec.get("unpack") not in UNPACKS:
        out.append("%s 的解包方式不认识：%r" % (tag, spec.get("unpack")))
    alg, hexv = cat.hash_spec(spec)
    if not alg or not HEX[alg].match(hexv or ""):
        out.append("%s 没有合法的官方校验值（%s=%r）" % (tag, alg, hexv))
    if cat.min_size(spec) <= 0:
        out.append("%s 没登记大小（下载分不清半截包与完整包）" % tag)
    ch = spec.get("channel")
    if ch not in cat.OFFICIAL_ROOT:
        out.append("%s 的下载通道没登记：%r" % (tag, ch))
    else:
        url = cat.official_url(spec)
        if not url or not url.startswith(cat.OFFICIAL_ROOT[ch] + "/") or not url.endswith(spec["file"]):
            out.append("%s 的官方地址拼不出来：%r" % (tag, url))
    return out


def _problems(cat):
    """清单的全部不变量检查；返回问题清单（空 = 清单成立）。测试与变异自检共用。"""
    out = []
    seen = set()
    for it in cat.items():
        k = it.get("kind")
        if not k or k in seen:
            out.append("kind 缺失或重复：%r" % (k,))
            continue
        seen.add(k)
        for f in ("kind", "name", "source", "effect"):
            if not it.get(f):
                out.append("%s 缺 %s" % (k, f))
        if it.get("source") not in SOURCES:
            out.append("%s 的 source 不认识：%r" % (k, it.get("source")))
        if not it.get("file"):
            continue
        if it["source"] not in ("bundled", "download"):
            out.append("%s 有下载规格却不自动装（source=%s）" % (k, it["source"]))
        # 主规格与兜底规格逐条查：运行时会分别拿它们去下载、校验
        for spec in cat.specs(k):
            out += _spec_problems(cat, k, spec)
        ch = it.get("channel")
        if ch not in cat.OFFICIAL_ROOT:
            out.append("%s 的下载通道没登记：%r" % (k, ch))
            continue
        # 国内可达的通道：至少登记一个，且每个都在镜像表里真有根地址
        oks = cat.MIRROR_OK.get(k) or ()
        if not oks:
            out.append("%s 没有登记任何国内可达的通道" % k)
        for pid in oks:
            prov = mirrors._PROVIDERS.get(pid) or {}
            if not prov.get(ch):
                out.append("%s 登记的通道 %s 在镜像表里没有「%s」根地址" % (k, pid, ch))
        # 落位：必须在工具目录下、有入口文件
        home = cat.installed_dir(k, r"D:\tool")
        if not re.match(r"(?i)^D:\\tool\\offline_runtime\\[^\\]+$", home):
            out.append("%s 没装进工具目录：%r" % (k, home))
        if not it.get("entry") or not it.get("dir"):
            out.append("%s 没有登记落位目录或入口文件" % k)
    return out


def test_the_catalog_itself_holds():
    """清单成立 = _problems 为空。空结果是「检查过没报」，所以还要看末尾两个自检。"""
    assert _problems(catalog) == []
    assert set(catalog.kinds()) == set(catalog.AUTO_ORDER) | set(catalog.DEV_EXTRA) | {"electron", "onlyoffice"}
    # 自动范围（用户令 2026-12-05）：所有资源都自动装；唯一的例外是装进系统的 OnlyOffice
    assert "onlyoffice" not in catalog.auto_order(frozen=True)
    assert "onlyoffice" not in catalog.auto_order(frozen=False)
    for k in ("git", "claude", "codegraph", "pandoc", "poppler", "libreoffice"):
        assert catalog.is_auto(k, frozen=True), k


def test_every_download_is_verified_against_official_checksum():
    for it in catalog.download_items():
        alg, want = catalog.hash_spec(it["kind"])
        assert alg in HEX, it["kind"]
        assert HEX[alg].match(want), it["kind"]
        assert want == want.lower()
        # 没登记校验值就不能从加速站 / 镜像下东西——所以不许有空校验的下载项
        assert catalog.official_url(it["kind"]).startswith("https://"), it["kind"]


def test_node_is_the_only_thing_bundled_as_runtime():
    """安装包里只自带 Node.js / npm（用户令）；文档运行时走 docenv 目录，不进 runtime。"""
    bundled = [it["kind"] for it in catalog.items()
               if it["source"] == "bundled" and not it.get("bundled_in")]
    assert bundled == ["node"]
    assert catalog.bundled_dir("node", r"D:\x\_internal") == os.path.join(r"D:\x\_internal", "runtime", "node")
    assert catalog.bundled_dir("docenv", r"D:\x\_internal") == os.path.join(r"D:\x\_internal", "docenv", "python")
    assert catalog.bundled_dir("qpdf", r"D:\x\_internal") == os.path.join(r"D:\x\_internal", "docenv", "qpdf")


def test_auto_order_puts_ai_first_and_the_slowest_last():
    frozen = catalog.auto_order(frozen=True)
    src = catalog.auto_order(frozen=False)
    assert frozen == catalog.AUTO_ORDER
    assert src == catalog.AUTO_ORDER + catalog.DEV_EXTRA
    assert frozen[0] == "node"            # 随包自带，只验证
    assert frozen[1] == "claude"          # AI 立刻可用
    assert "git" in frozen[:3]            # AI 会话要用
    assert frozen[-1] == "libreoffice"    # 300MB 起步、解包几分钟
    # 安装包形态不做源码形态的事：起壳的 Electron、当前 Python 的依赖、文档运行时的制作
    assert not set(frozen) & {"electron", "pydeps", "docenv", "qpdf"}
    assert set(catalog.DEV_EXTRA) == {"pydeps", "docenv", "qpdf"}   # Electron 不在后端自动范围（起壳前就要它）
    # 当前进程按是否安装包形态自动判
    assert catalog.auto_order() == catalog.auto_order(frozen=bool(getattr(sys, "frozen", False)))


def test_git_does_not_shadow_windows_tools_in_path():
    """PortableGit 的 usr\bin、mingw64\bin 里有一批与 Windows 同名的小工具（find / sort），
    只能追加到 PATH 末尾；能前置的只有 cmd（git.exe）与 bin（bash.exe）。"""
    front, back = catalog.path_dirs("git", r"D:\tool\offline_runtime\git")
    assert front == (os.path.join(r"D:\tool\offline_runtime\git", "cmd"),
                     os.path.join(r"D:\tool\offline_runtime\git", "bin"))
    assert set(back) == {os.path.join(r"D:\tool\offline_runtime\git", "mingw64", "bin"),
                         os.path.join(r"D:\tool\offline_runtime\git", "usr", "bin")}
    # node / claude 只前置自己的根目录；codegraph 由调用方直接给绝对路径，不进 PATH
    for k in ("node", "claude"):
        f, b = catalog.path_dirs(k, os.path.join("D:" + os.sep, "h"))
        assert f == (os.path.join("D:" + os.sep, "h"),) and b == (), k
    assert catalog.path_dirs("codegraph", os.path.join("D:" + os.sep, "h")) == ((), ())


def test_verify_bytes_follows_the_registered_algorithm(monkeypatch):
    node = catalog.get("node")
    monkeypatch.setitem(node, "sha256", hashlib.sha256(b"pkg").hexdigest())
    assert catalog.verify_bytes("node", b"pkg") is True
    assert catalog.verify_bytes("node", b"other") is False
    cg = catalog.get("codegraph")
    monkeypatch.setitem(cg, "sha512", hashlib.sha512(b"pkg").hexdigest())
    assert catalog.verify_bytes("codegraph", b"pkg") is True
    assert catalog.verify_bytes("codegraph", b"other") is False
    monkeypatch.setitem(node, "sha256", "")
    monkeypatch.setitem(node, "sha512", "")
    assert catalog.hash_spec("node") == ("", "")
    assert catalog.verify_bytes("node", b"pkg") is False


def test_manifest_item_shape():
    for k in catalog.kinds():
        m = catalog.manifest_item(k)
        assert m["kind"] == k and m["name"] == catalog.name(k) and m["hard"] is False
        assert m["fix"], k
        it = catalog.get(k)
        if it.get("group") == "doc":
            assert m["group"] == "doc" and m["effect"] == it["effect"]
        if "ttl" in it:
            assert m["ttl"] == it["ttl"]


def test_catalog_module_stays_pure():
    """清单会被 worker 进程与打包脚本直接导入：顶层只许 import 标准库，任何地方都不许
    碰 app_state / 环境变量 / 文件读写。"""
    src = open(catalog.__file__, encoding="utf-8-sig").read()
    tree = ast.parse(src)
    bad = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            bad += [a.name for a in n.names if a.name.split(".")[0] not in ("os", "sys", "hashlib")]
        elif isinstance(n, ast.ImportFrom):
            if (n.module or "").split(".")[0] not in ("os", "sys", "hashlib"):
                bad.append(n.module)
        elif isinstance(n, ast.Call):
            fn = n.func
            nm = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            if nm in ("open", "urlopen", "remove", "rmtree", "makedirs", "mkdir", "getenv", "expanduser"):
                bad.append(nm)
            if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and fn.value.id == "os" \
                    and fn.attr == "environ":
                bad.append("os.environ")
        elif isinstance(n, ast.Attribute) and n.attr == "environ":
            bad.append("environ")
    assert bad == []
    for n in tree.body:
        assert isinstance(n, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.Expr, ast.Assign)), \
            "清单模块顶层不该有这种语句：%s" % type(n).__name__


def test_the_places_that_spell_out_the_tool_dir_match_the_catalog():
    """清单是唯一真源，但有两处为了不跨进程依赖而抄了字面量（worker 进程里 res 域的
    插件不挂载）：Claude CLI 的查找、codegraph 的查找。这里钉住它们和清单一致。"""
    import inspect
    from src.editor import nav_codegraph as ncg
    from src.harness import claude_conn as cc
    assert cc._TOOL_CLAUDE_DIR == catalog.get("claude")["dir"]
    assert tuple(os.path.normpath(e) for e in cc._TOOL_CLAUDE_ENTRIES) == \
        tuple(os.path.normpath(e) for e in catalog.entries("claude"))
    src = inspect.getsource(ncg._cg_argv)
    assert 'os.path.join(_APP, "offline_runtime", "%s")' % catalog.get("codegraph")["dir"] in src
    # 落位根就叫 offline_runtime（卸载时安装器保留的也是这个名字）
    assert os.path.basename(os.path.dirname(catalog.installed_dir("claude", r"D:\x"))) == "offline_runtime"
    # 守卫自检：抄错了会报
    assert "claude.exe" in cc._TOOL_CLAUDE_ENTRIES
    assert 'os.path.join(_APP, "offline_runtime", "nope")' not in src


# ---------------------------------------------------------------- 守卫的自检
# 上面那些「空结果 / 为空」的断言，要拿已知该报的坏样本证明它们真会报。变异一律在
# 沙箱副本上做（tmp_path 在测试隔离的 .temp 下），不就地改真实源码。

def _load_variant(tmp_path, mutate):
    src = open(catalog.__file__, encoding="utf-8-sig").read()
    src = mutate(src)
    p = tmp_path / ("catalog_%d.py" % (abs(hash(src)) % 10 ** 9,))
    p.write_text(src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("catalog_variant_%d" % (abs(hash(src)) % 10 ** 9,), str(p))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_guard_reports_a_download_item_without_checksum(tmp_path):
    """删掉一项的校验值 → 必须被点名。没有校验值的东西不许从镜像下。"""
    def drop(src):
        assert '"sha256": "5aa8a20f' in src
        return src.replace('"sha256": "5aa8a20f6e9abb2c755f0e73c91c687701a46b309ad84a0ca6509380fa4ae290",',
                           '"sha256": "",')
    mod = _load_variant(tmp_path, drop)
    bad = _problems(mod)
    assert any("git" in m and "校验值" in m for m in bad), bad


def test_guard_reports_a_fallback_package_without_checksum(tmp_path):
    """兜底包（Git 的 MinGit）漏写校验值：守卫必须点名它。回归：早前只查主规格，这里全绿。"""
    def drop(src):
        assert '"sha256": "56d7b226' in src
        return src.replace('"sha256": "56d7b226b7693196cfc71fef26568f536c4a021ab6c37ff2db4287bed908e96e",',
                           '"sha256": "",')
    mod = _load_variant(tmp_path, drop)
    bad = _problems(mod)
    assert any("git" in m and "兜底包" in m and "MinGit" in m and "校验值" in m for m in bad), bad
    assert not any("PortableGit" in m for m in bad), bad          # 主规格没被牵连


def test_every_spec_of_every_item_is_checked_by_the_guard():
    """守卫的覆盖面：清单里有几条下载规格（主 + 兜底），守卫就查几条。"""
    n = sum(len(catalog.specs(k)) for k in catalog.kinds())
    assert n > len(catalog.download_items()), "清单里现在有兜底包，这条断言才有意义"
    assert _problems(catalog) == []


def test_guard_reports_an_item_with_no_domestic_channel(tmp_path):
    def drop(src):
        assert '"git": ("npmmirror", "huawei"),' in src
        return src.replace('"git": ("npmmirror", "huawei"),', '"git": (),')
    mod = _load_variant(tmp_path, drop)
    bad = _problems(mod)
    assert any("git" in m and "国内可达" in m for m in bad), bad


def test_guard_reports_a_channel_the_mirror_table_does_not_have(tmp_path):
    """清单登记了一个通道，镜像表里却没有它的根地址——下载时静默少一个源。"""
    def swap(src):
        assert '"libreoffice": ("tencent",),' in src
        return src.replace('"libreoffice": ("tencent",),', '"libreoffice": ("tencent", "huawei"),')
    mod = _load_variant(tmp_path, swap)
    bad = _problems(mod)
    assert any("libreoffice" in m and "huawei" in m and "根地址" in m for m in bad), bad


def test_guard_reports_something_installed_outside_the_tool_dir(tmp_path):
    def move(src):
        assert 'return os.path.join(app_dir, "offline_runtime", _dir_of(kind))' in src
        return src.replace('return os.path.join(app_dir, "offline_runtime", _dir_of(kind))',
                           'return os.path.join(os.path.expanduser("~"), "AppData", "Roaming", _dir_of(kind))')
    mod = _load_variant(tmp_path, move)
    bad = _problems(mod)
    assert sum("没装进工具目录" in m for m in bad) == len(mod.download_items()), bad


def test_guard_reports_a_tiny_or_unknown_size(tmp_path):
    def zero(src):
        assert '"size": 58960208,' in src
        return src.replace('"size": 58960208,', '"size": 0, "min_size": 0,')
    mod = _load_variant(tmp_path, zero)
    bad = _problems(mod)
    assert any("git" in m and "大小" in m for m in bad), bad


def test_guard_self_check_runs_on_a_copy_not_the_real_file(tmp_path):
    """变异自检不许就地改真实源码：跑完之后真实清单原样。"""
    assert _problems(catalog) == []
    _load_variant(tmp_path, lambda s: s.replace('"kind": "git"', '"kind": "gitx"'))
    assert catalog.get("git") is not None and catalog.get("gitx") is None
    assert _problems(catalog) == []


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
