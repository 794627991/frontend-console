# -*- coding: utf-8 -*-
"""打包链守卫测试（2026-12-02 模块化审查根治）。

覆盖四条曾经会静默出死包的缺口：
  1. tools/cythonize_build 增量缓存清理（stale_outputs / clean_stale）：
     模块搬家/删改后旧位置的 .pyd/.c 必须被清掉，变空的子目录也要删（防进包变命名空间包）。
  2. 发布守卫 verify_staged：_internal/src/ 的 pyd 集合必须与应编译源码逐文件一致——
     缺 pyd（空包/漏编）与多出 pyd（旧缓存/被排除模块/旧 Python ABI）一律阻断。
  3. 打包.bat 正式包流程 :body_release 必须跑真 exe --selftest 并校验 selftest FAIL，
     且保持 GBK + 纯 CRLF。
  4. electron/package.json 正式包 extraResources 必须过滤 data/ 与 selftest_result.txt，
     防止 selftest 生成物被打进安装包。
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools import cythonize_build as cb  # noqa: E402


def _touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"")


# ---------------- 1. 缓存陈旧产物清理 ----------------

def test_clean_stale_removes_moved_pyd_c_old_abi_and_empty_dirs(tmp_path):
    tag = cb._TAG
    mods = ["app_state.py", os.path.join("core", "version.py"), os.path.join("net", "tftp.py")]
    exp = cb.expected_outputs(mods)

    # 现存应留的产物
    keep_files = [
        tmp_path / f"app_state.{tag}.pyd",
        tmp_path / "app_state.c",
        tmp_path / "core" / f"version.{tag}.pyd",
        tmp_path / "core" / "version.c",
        tmp_path / "net" / f"tftp.{tag}.pyd",
    ]
    # 应被清掉的陈旧产物：旧顶层 version、旧子包里的已搬走文件、旧 Python ABI 标签
    stale_files = [
        tmp_path / f"version.{tag}.pyd",
        tmp_path / "version.c",
        tmp_path / "legacy_pkg" / f"old_mod.{tag}.pyd",
        tmp_path / "legacy_pkg" / "old_mod.c",
        tmp_path / "net" / "tftp.cp311-win_amd64.pyd",
    ]
    # 非构建产物不应被碰
    unrelated = tmp_path / "README.txt"

    for p in keep_files + stale_files + [unrelated]:
        _touch(str(p))

    found = cb.stale_outputs(str(tmp_path), exp)
    assert len(found) == len(stale_files), found

    removed = cb.clean_stale(str(tmp_path), exp)
    assert removed == len(stale_files)
    for p in keep_files:
        assert p.is_file(), f"应保留的产物被误删：{p}"
    for p in stale_files:
        assert not p.exists(), f"陈旧产物未清理：{p}"
    assert not (tmp_path / "legacy_pkg").exists(), "变空的子目录未清理"
    assert unrelated.is_file(), "非 .pyd/.c 文件不应被触碰"
    assert cb.stale_outputs(str(tmp_path), exp) == []


def test_clean_stale_handles_missing_dir(tmp_path):
    ghost = tmp_path / "no_such_dir"
    assert cb.stale_outputs(str(ghost), set()) == []
    assert cb.clean_stale(str(ghost), set()) == 0


# ---------------- 2. 发布前逐文件核对 verify_staged ----------------

def test_verify_staged_passes_only_on_exact_match(tmp_path):
    tag = cb._TAG
    mods = ["app_state.py", os.path.join("core", "version.py"), os.path.join("vcs", "plugin.py")]

    # 完整一致 → 通过
    for rel in (f"app_state.{tag}.pyd",
                os.path.join("core", f"version.{tag}.pyd"),
                os.path.join("vcs", f"plugin.{tag}.pyd")):
        _touch(str(tmp_path / rel))
    # 夹带非 pyd 资源（如 .blob）不影响通过
    _touch(str(tmp_path / "extra.blob"))
    assert cb.verify_staged(str(tmp_path), mods=mods) == []

    # 反向自检 1：多出旧位置的顶层 version.pyd → 必须报「多出」
    stale = tmp_path / f"version.{tag}.pyd"
    _touch(str(stale))
    probs = cb.verify_staged(str(tmp_path), mods=mods)
    assert len(probs) == 1 and "多出 pyd" in probs[0] and "version" in probs[0], probs
    stale.unlink()

    # 反向自检 2：多出被排除的 update_server.pyd → 必须报「多出」
    excl = tmp_path / f"update_server.{tag}.pyd"
    _touch(str(excl))
    probs = cb.verify_staged(str(tmp_path), mods=mods)
    assert len(probs) == 1 and "多出 pyd" in probs[0], probs
    excl.unlink()

    # 反向自检 3：多出旧 ABI 标签产物 → 必须报「多出」
    old_abi = tmp_path / "core" / "version.cp311-win_amd64.pyd"
    _touch(str(old_abi))
    probs = cb.verify_staged(str(tmp_path), mods=mods)
    assert len(probs) == 1 and "多出 pyd" in probs[0], probs
    old_abi.unlink()

    # 反向自检 4：缺一个子包 plugin.pyd → 必须报「缺 pyd」
    (tmp_path / "vcs" / f"plugin.{tag}.pyd").unlink()
    probs = cb.verify_staged(str(tmp_path), mods=mods)
    assert len(probs) == 1 and "缺 pyd" in probs[0] and "vcs/plugin" in probs[0], probs


def test_verify_staged_rejects_missing_dir(tmp_path):
    probs = cb.verify_staged(str(tmp_path / "nonexistent"), mods=["app_state.py"])
    assert probs and "不存在" in probs[0]


# ---------------- 3. 接线与脚本结构断言 ----------------

def test_build_py_and_encrypt_pkg_wired_to_new_guards():
    build_src = open(os.path.join(ROOT, "src", "build.py"), encoding="utf-8").read()
    assert "from tools.cythonize_build import verify_staged" in build_src
    # 按本发行版应进包的源核对（edition_py_sources：全量减去裁掉的域）——对外发布版本
    # 的接线由 tests/test_trim_internal_features.py 钉着
    assert "verify_staged(_src_dir, edition_py_sources())" in build_src

    enc_src = open(os.path.join(ROOT, "tools", "encrypt_pkg.py"), encoding="utf-8").read()
    assert "os.walk(_src_dir)" in enc_src, "encrypt_pkg 的 _has_pyd 必须递归找子包里的 version.pyd"

    cy_src = open(os.path.join(ROOT, "tools", "cythonize_build.py"), encoding="utf-8").read()
    assert "clean_stale(OUT, expected_outputs(mods))" in cy_src


def test_pack_bat_release_runs_selftest_and_stays_gbk_crlf():
    bat_path = os.path.join(ROOT, "打包.bat")
    raw = open(bat_path, "rb").read()
    assert b"\r\r\n" not in raw, "打包.bat 出现双 CR"
    stripped = raw.replace(b"\r\n", b"")
    assert b"\n" not in stripped and b"\r" not in stripped, "打包.bat 必须是纯 CRLF"
    txt = raw.decode("gbk")  # 纯 GBK 可解码

    i_rel = txt.index(":body_release")
    i_dbg = txt.index(":body_debug", i_rel)
    rel_block = txt[i_rel:i_dbg]

    assert r'"dist\前端控制台\前端控制台.exe" --selftest' in rel_block
    assert r'if not exist "dist\前端控制台\selftest_result.txt"' in rel_block, (
        "selftest_result.txt 缺失时必须失败退出，不能静默放行")
    assert 'findstr /C:"selftest FAIL"' in rel_block
    assert 'findstr /C:"selftest PASS"' in rel_block, (
        "必须正向校验 selftest PASS（防止半截/空结果文件放行）")
    assert r'dist\前端控制台\selftest_result.txt' in rel_block
    # selftest 在 [1/3] 与 [2/3] 之间
    assert rel_block.index("[1/3]") < rel_block.index("--selftest") < rel_block.index("[2/3]")


def test_release_electron_extra_resources_filters_runtime_artifacts():
    for rel in ("electron/package.json", "electron/electron-builder.debug.json",
                "electron/electron-builder.public.json"):
        raw = json.load(open(os.path.join(ROOT, rel), encoding="utf-8"))
        extras = (raw.get("build") or raw)["extraResources"]
        assert len(extras) == 1
        flt = extras[0].get("filter") or []
        for must in ("**/*", "!data/**", "!selftest_result.txt",
                     "!**/_fc_debug.txt", "!**/__pycache__/**"):
            assert must in flt, f"{rel} 的 extraResources 缺少过滤项 {must!r}：{flt}"
        assert "!_fc_debug.txt" not in flt, (
            f"{rel} 仍含浅层 '!_fc_debug.txt'（_fc_debug.txt 写在 _internal/ 下，浅层过滤不到）")


def test_py_sources_covers_all_domain_plugins_and_excludes_publish_only():
    """直接校验生产 _py_sources()：11 个域的 plugin.py 都在，发布机专用排除项不在。"""
    mods = [m.replace("\\", "/") for m in cb._py_sources()]
    assert len(mods) >= 70, len(mods)
    for dom in ("doc", "editor", "eventlog", "harness", "lanzi", "net", "res", "sys", "term", "vcs"):
        assert f"{dom}/plugin.py" in mods, f"生产 _py_sources() 漏掉 {dom}/plugin.py"
    assert "core/plugin.py" in mods and "core/registry.py" in mods
    for excl in ("main.py", "build.py", "sys/update_server.py", "sys/secure_boot.py"):
        assert excl not in mods, f"排除模块 {excl} 不该进入 _py_sources()"


def test_hiklink_blob_lives_in_lanzi_next_to_its_reader():
    """_hiklink_his.blob 与 HikLink 机器人强相关（2026-12-02 用户定）：自 src/ 根
    搬进 src/lanzi/。三处必须同步——文件本身、lanzi/bot.py 的读取路径（同目录）、
    PyInstaller spec 的 datas。漏一处：打包后 bot._his() FileNotFoundError，
    机器人一登录注册就炸（2026-09-16 实锤过一次）。"""
    old = os.path.join(ROOT, "src", "_hiklink_his.blob")
    new = os.path.join(ROOT, "src", "lanzi", "_hiklink_his.blob")
    assert os.path.isfile(new), "blob 不在 src/lanzi/ 下：%s" % new
    assert not os.path.exists(old), "旧位置 src/_hiklink_his.blob 还在（会进包并遮蔽新位置）"

    bot = open(os.path.join(ROOT, "src", "lanzi", "bot.py"), encoding="utf-8-sig").read()
    i = bot.index('"_hiklink_his.blob"')
    seg = bot[max(0, i - 260):i]          # 读 blob 的路径表达式
    assert "os.path.dirname(os.path.abspath(__file__))" in seg, "bot.py 没按同目录找 blob"
    assert "os.path.dirname(os.path.dirname(os.path.abspath(__file__)))" not in seg, (
        "bot.py 还在上溯一级找 blob（a672 的旧写法，blob 已搬进 lanzi/）")

    spec = open(os.path.join(ROOT, "前端控制台.spec"), encoding="utf-8-sig").read()
    assert "('src/lanzi/_hiklink_his.blob', 'src/lanzi')" in spec, "spec 的 datas 没指向新位置"
    assert "'src/_hiklink_his.blob'" not in spec, "spec 的 datas 还指着旧位置"


def test_ensure_fcpk_key_migrates_legacy_key_and_gitignore_keeps_both(tmp_path, monkeypatch):
    """审计 P2-E：新路径缺失而旧位置 src/_fcpk_key.py 仍在时，自动迁移复用旧密钥
    （确保旧 .fcpk 资源包仍可读）；且 .gitignore 同时忽略新旧两处防误提交。"""
    import src.build as b
    (tmp_path / "src" / "res").mkdir(parents=True)
    legacy = tmp_path / "src" / "_fcpk_key.py"
    legacy.write_text("# legacy\nBUILD_KEY = 'deadbeef00112233'\n", encoding="utf-8")
    monkeypatch.setattr(b, "BASE", str(tmp_path))

    got = b._ensure_fcpk_key()
    new_kp = tmp_path / "src" / "res" / "_fcpk_key.py"
    assert os.path.normcase(got) == os.path.normcase(str(new_kp))
    assert new_kp.is_file()
    assert "deadbeef00112233" in new_kp.read_text(encoding="utf-8"), "未复用旧密钥，生成了新密钥"

    gi = open(os.path.join(ROOT, ".gitignore"), encoding="utf-8-sig").read().splitlines()
    assert "src/res/_fcpk_key.py" in gi and "src/_fcpk_key.py" in gi


# ---------------- 5. 离线资源包的完整性（2026-12-03 用户实锤「打完了，资源包还是这么小」） ----------------

def test_release_build_prepares_doc_tools_and_names_missing_kinds():
    """正式打包（打包.bat → build()）也会打全量离线资源包，所以两件事都得在这条路上：

    ① 打包前自动备好文档工具三项。`_ensure_doc_tools_cached` 原先只接在
       `build.py --offline`（offline_main），正式打包直接 `_build_offline_fcpk()`——
       出的「全量包」里没有 pandoc / poppler / libreoffice。且要在 PyInstaller 之前：
       缺了就地停，不白跑几分钟的后端打包。
    ② 全量包缺项要点名。本机 offline_assets/ 里没有本体的项不进包，输出原先一字
       不提——「953 个文件 / 1111 MB」看着是全量，其实只有三项。沿用旧包的分支
       也要提示，所以检查放在指纹判断之前。"""
    b = open(os.path.join(ROOT, "src", "build.py"), encoding="utf-8").read()
    body = b[b.index("\ndef build():"):b.index("\ndef _sync_electron_version(")]
    i_prep = body.index("_ensure_doc_tools_cached(None)")
    # 找真正的调用行（不是注释里提到的字样）。_build_offline_fcpk() 现在在 else 分支里
    # （对外发布版本不出资源包，不进那个分支），缩进会变——按行首找调用
    m_fcpk = re.search(r"(?m)^\s+_build_offline_fcpk\(\)", body)
    assert m_fcpk, "build() 里找不到 _build_offline_fcpk() 的调用"
    # 找真正的调用行（不是注释里提到的字样）
    assert i_prep < body.index('"-m", "PyInstaller"'), "文档工具三项必须在后端打包之前备好"
    assert i_prep < m_fcpk.start()
    pkg = b[b.index("\ndef _build_offline_fcpk("):b.index("\ndef _write_offline_manifest(")]
    i_miss = pkg.index("_offline_missing_kinds(")
    assert i_miss < pkg.index("fp_file = os.path.join("), "缺项检查必须在指纹判断之前（沿用旧包也要提示）"
    assert i_miss < pkg.index('资源包: 打包 %d 个文件')
    # 文档头登记的用法要与实现一致（有人只看 build.py 开头那几行）
    assert "build.py             正式打包的第 1 步：后端正包 + 离线资源包（打包.bat 调）" in b


def test_offline_missing_kinds_follows_manifest_and_skips_retired(tmp_path, monkeypatch):
    """缺项口径 = MANIFEST 登记的 kind − 这次进包的 − 有意退役的（沙箱清单，
    不碰真实 offline_assets/）。"""
    import src.build as b
    kinds = ["electron", "claude", "codegraph", "git", "libreoffice", "node",
             "onlyoffice", "pandoc", "poppler", "pydeps"]
    mf = tmp_path / "offline_assets" / "MANIFEST.json"
    mf.parent.mkdir(parents=True)
    mf.write_text(json.dumps({"items": [{"kind": k} for k in kinds] + [{"kind": "bili"}]}),
                  encoding="utf-8")
    monkeypatch.setattr(b, "BASE", str(tmp_path))
    # 2026-12-03 实况：本机只有三项 → 缺 7 项；electron / bili 退役，不算缺
    got = b._offline_missing_kinds({"claude", "codegraph", "electron"})
    assert got == ["git", "libreoffice", "node", "onlyoffice", "pandoc", "poppler", "pydeps"]
    # 对照：全都在 → 不报（证明上面不是「永远报 7 项」的空转）
    assert b._offline_missing_kinds(set(kinds)) == []
    # 读不到清单（新检出仓库）→ 不凭空报缺；坏 JSON 同理
    mf.unlink()
    assert b._offline_missing_kinds(set()) == []
    mf.write_text("{not json", encoding="utf-8")
    assert b._offline_missing_kinds(set()) == []
