# -*- coding: utf-8 -*-
"""JSX 转译与 vendor 的守卫：.jsx 是源、同目录同名的 .js 是入库的转译产物（tools/web-build/build.mjs），不许手改产物。

看着五样（探针 tests/helpers/web_build_probe.mjs，只读、不写盘）：
  1. 入库的这一份产物与源一致——改了源没重转、手改了产物、缺产物、源删了产物还在、产物路径上是手写的文件，都拦；
  2. 页面的 importmap（web/index.html）里，裸名清单（tools/web-build/bare-names.mjs）登记的每一条都在、路径相同；
  3. 清单指到的 vendor 文件都在、首行是生成标记；
  4. vendor 的三张表互相咬合（tools/web-build/vendor-spec.mjs）：裸名清单、留成裸名的依赖表、产物里实际留下的裸 import；
     另看 npm 下载的参数（下载源钉在镜像上）与生成脚本调的就是这组参数；
  5. 进仓库的转译器（tools/js-tooling/vendor/esbuild，登记在 vendor-spec.mjs 的 ESBUILD）：登记的每个文件都在、校验值与登记一致，
     登记与 tools/js-tooling 的开发依赖、锁文件是同一组值；工程里没有 node_modules 时照样转译得了（另搭一个只带前端源码、转译脚本
     与这份转译器的沙箱，直接跑命令入口）。
另在沙箱副本上证明这几样确实报得出、点名得准（副本落工程内 .temp，不就地改真实源码）。

vendor.mjs --check「只比对、不写盘」在沙箱里用替身真跑（探针的 --write-check 模式：不联网、不起 esbuild）。
「与重新生成的结果逐字节一致」要联网下载 npm 包，是发布前的检查（node tools/web-build/vendor.mjs --check），
不在这里常跑：测试结果不许取决于网络。"""
import json
import os
import shutil
import subprocess
from contextlib import contextmanager

from tests.helpers import web_copy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = os.path.join(ROOT, "tests", "helpers", "web_build_probe.mjs")


def _run(args, cwd=ROOT):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)


def _probe(root):
    p = _run(["node", PROBE, str(root)])
    assert p.returncode == 0, "探针没跑完：\n%s\n%s" % (p.stderr[-1200:], p.stdout[-400:])
    return json.loads(p.stdout)


def _write_check(home, root=ROOT):
    """「只比对不写盘」的沙箱实验（探针的 --write-check 模式）：在空目录 home 里搭假工程根，跑 root 那一份的生成脚本。"""
    p = _run(["node", PROBE, "--write-check", str(home), str(root)])
    assert p.returncode == 0, "实验没跑完：\n%s\n%s" % (p.stderr[-1500:], p.stdout[-400:])
    return json.loads(p.stdout)


def _inside(outer, inner):
    """inner 是不是 outer 之下的路径：两边先 realpath 再比，大小写按系统的规矩。"""
    a = os.path.normcase(os.path.realpath(outer))
    b = os.path.normcase(os.path.realpath(inner))
    return b == a or b.startswith(a + os.sep)


def _sandbox(tmp_path):
    """能过守卫的最小副本：前端源码、入口页、入口页 importmap 指到的文件（探针按裸名清单查的就在这些里），
    以及探针从被查的那一份里取的 vendor 规格与生成脚本（变异自检要改它们）。"""
    sb = tmp_path / "sb"
    web_copy.copy_web(sb, ROOT)
    spec = sb / "tools" / "web-build"
    spec.mkdir(parents=True)
    for name in ("bare-names.mjs", "vendor-spec.mjs", "vendor.mjs", "esbuild.mjs"):
        shutil.copy2(os.path.join(ROOT, "tools", "web-build", name), spec / name)
    return sb


@contextmanager
def _changed(path, data):
    """临时动一个文件、出来时还原：data 是 None 就删掉，否则写成它。原先没有的文件还原时删掉。"""
    keep = path.read_bytes() if path.exists() else None
    if data is None:
        os.remove(path)
    else:
        path.write_bytes(data)
    try:
        yield
    finally:
        if keep is None:
            os.remove(path)
        else:
            path.write_bytes(keep)


def _rel(path, root):
    return path.relative_to(root).as_posix()


def test_products_match_sources():
    rep = _probe(ROOT)
    assert _inside(ROOT, rep["root"]) and _inside(rep["root"], ROOT), "探针查的根不是本工程：%s" % rep["root"]
    assert rep["jsx"]["files"] >= 6, rep["jsx"]
    assert rep["jsx"]["problems"] == [], rep["jsx"]["problems"]


def test_command_line_check_passes():
    """命令入口没坏：--check 退出码零（比对那段从脚本里拆出去导出之后，这一条盯着「直接运行」的那一半）。"""
    p = _run(["node", "tools/web-build/build.mjs", "--check"])
    assert p.returncode == 0, p.stderr
    assert "个 .jsx" in p.stdout


def test_importmap_matches_table_and_vendor_files_are_there():
    rep = _probe(ROOT)
    assert rep["importmapError"] is None, rep["importmapError"]
    assert rep["importmap"] == [], rep["importmap"]
    assert rep["vendor"], "清单是空的：探针没读到裸名清单"
    assert [v["name"] for v in rep["vendor"] if not v["exists"]] == []
    assert [v["name"] for v in rep["vendor"] if not v["marked"]] == []


def test_sandbox_stays_in_project_temp(tmp_path):
    """沙箱副本落工程内 .temp、不在 C 盘。判定函数先拿一个明知不在里面的路径比一次，确认它报「不在」。"""
    sb = _sandbox(tmp_path)
    assert _inside(os.path.join(ROOT, ".temp"), sb), "副本不在工程内 .temp：%s" % sb
    c_drive = os.environ.get("SystemDrive", "C:") + os.sep
    assert not _inside(os.path.join(ROOT, ".temp"), c_drive), "判定坏了：C 盘根被当成在 .temp 里"
    rep = _probe(sb)
    assert _inside(sb, rep["root"]), "探针自报的根不是副本：%s" % rep["root"]


def test_probe_catches_each_kind_of_bad_product(tmp_path):
    """变异自检：沙箱副本上逐个弄坏，探针必须说是哪一种、哪个文件，别的不许跟着误报。"""
    sb = _sandbox(tmp_path)
    assert _probe(sb)["jsx"]["problems"] == [], "对照：没改坏的副本不该报"
    src = sorted((sb / "web" / "js").rglob("*.jsx"))[0]
    out = src.with_suffix(".js")
    rel_src, rel_out = _rel(src, sb), _rel(out, sb)
    src_bytes, out_bytes = src.read_bytes(), out.read_bytes()

    def only(rel, kind):
        rep = _probe(sb)
        got = rep["jsx"]["problems"]
        assert [p["kind"] for p in got] == [kind] and [p["file"].replace("\\", "/") for p in got] == [rel], \
            "%s 应只报 %s，实际 %s" % (rel, kind, got)

    with _changed(src, src_bytes + b"\nexport const ZZZ_PROBE = 1;\n"):
        only(rel_out, "stale")                 # 改了源没重新转译
    with _changed(out, out_bytes + b"// probe\n"):
        only(rel_out, "stale")                 # 手改了产物
    with _changed(out, None):
        only(rel_out, "missing")               # 缺产物
    with _changed(src, None):
        only(rel_out, "orphan")                # 源删了产物还在
    with _changed(out, b"export const handwritten = 1;\n"):
        only(rel_out, "handwritten")           # 产物路径上是一份手写的文件
    new = src.with_name("zz_probe.jsx")
    with _changed(new, b"export const Z = () => null;\n"):
        only(_rel(new.with_suffix(".js"), sb), "missing")       # 新写的源没有产物
    assert _probe(sb)["jsx"]["problems"] == [], "都还原了还在报"


def test_probe_catches_importmap_and_vendor_drift(tmp_path):
    """变异自检：页面里的路径和清单对不上、清单指到的 vendor 文件没了或者首行的生成标记被抹了，探针要点名是哪一个。"""
    sb = _sandbox(tmp_path)
    base = _probe(sb)
    assert base["importmap"] == [] and all(v["exists"] and v["marked"] for v in base["vendor"]), "对照：没改坏的副本不该报"
    page = sb / "web" / "index.html"
    html = page.read_bytes()
    assert html.count(b'"/vendor/react/react.js"') == 1, "入口页里这条路径应当只出现一次"
    with _changed(page, html.replace(b'"/vendor/react/react.js"', b'"/vendor/react/other.js"')):
        rep = _probe(sb)
        assert [(x["name"], x["page"], x["table"]) for x in rep["importmap"]] == [("react", "/vendor/react/other.js", "/vendor/react/react.js")], rep["importmap"]
    with _changed(page, None):
        assert _probe(sb)["importmap"] and len(_probe(sb)["importmap"]) == len(base["vendor"]), "入口页没了：清单里每一条都该报"
    one = sb / "vendor" / "tanstack-virtual" / "react-virtual.js"
    data = one.read_bytes()
    with _changed(one, None):
        assert [v["name"] for v in _probe(sb)["vendor"] if not v["exists"]] == ["@tanstack/react-virtual"]
    with _changed(one, b"/* someone edited this */\n" + data.split(b"\n", 1)[1]):
        assert [v["name"] for v in _probe(sb)["vendor"] if not v["marked"]] == ["@tanstack/react-virtual"]
    assert _probe(sb)["vendor"] == base["vendor"], "都还原了还在报"


BARE_IMPORTS = [
    "vendor/react-dom/client.js <- react", "vendor/react-dom/client.js <- react-dom",
    "vendor/react-dom/index.js <- react", "vendor/react-dom/server.js <- react",
    "vendor/react-dom/server.js <- react-dom", "vendor/tanstack-virtual/react-virtual.js <- react",
    "vendor/tanstack-virtual/react-virtual.js <- react-dom",
]
WRITTEN = ["vendor/react-dom/LICENSE", "vendor/react-dom/client.js", "vendor/react-dom/index.js",
           "vendor/react-dom/server.js", "vendor/react/LICENSE", "vendor/react/jsx-runtime.js",
           "vendor/react/react.js", "vendor/tanstack-virtual/LICENSE", "vendor/tanstack-virtual/react-virtual.js"]


def test_vendor_tables_close_over_each_other():
    """vendor 的三张表互相咬合：裸名清单里的每一条要么被留成裸名、要么自己是一个出口的包；留成裸名的每一项在清单里有登记；
    产物里实际留下的裸 import 既在清单里也被留成裸名。加包时漏改任何一边，这里点名。"""
    rep = _probe(ROOT)
    assert rep["specProblems"] == [], rep["specProblems"]
    assert sorted("%s <- %s" % (x["file"], x["name"]) for x in rep["bareImports"]) == BARE_IMPORTS, rep["bareImports"]
    a = rep["actions"]
    assert a["check"] == {"write": False, "copyLic": False, "unequal": True, "licMissing": True}, "只比对：都不写，缺的照报"
    assert a["write"] == {"write": True, "copyLic": True, "unequal": True, "licMissing": True}, "写模式：缺的补上"
    assert a["have"] == {"write": False, "copyLic": False, "unequal": False, "licMissing": False}, "都在：什么都不动"


def test_probe_catches_vendor_table_drift(tmp_path):
    """变异自检：沙箱副本上把三张表逐个弄散，探针必须说是哪条规则、哪个名字。"""
    sb = _sandbox(tmp_path)
    assert _probe(sb)["specProblems"] == [], "对照：没改坏的副本不该报"
    spec, names = sb / "tools" / "web-build" / "vendor-spec.mjs", sb / "tools" / "web-build" / "bare-names.mjs"
    client = sb / "vendor" / "react-dom" / "client.js"
    table, book, product = spec.read_bytes(), names.read_bytes(), client.read_bytes()

    def only(path, data, want):
        """把 path 临时换成 data：探针的咬合检查必须恰好报 want。"""
        with _changed(path, data):
            got = _probe(sb)["specProblems"]
        assert got == want, got

    def swap(data, a, b):
        assert data.count(a) == 1, a
        return data.replace(a, b)

    only(spec, swap(table, b"'react-dom/*'", b"'react-dom'"),                              # 依赖表漏了子路径
         [{"rule": 1, "kind": "bareNotExternal", "name": "react-dom/client"},
          {"rule": 1, "kind": "bareNotExternal", "name": "react-dom/server"}])
    only(spec, swap(table, b"'react', 'react/*', ", b"'react', 'react/*', 'scheduler', "),   # 留了个没人解析的裸名
         [{"rule": 2, "kind": "externalNotBare", "name": "scheduler"}])
    only(spec, swap(table, b"'react-dom/*'", b"'react-dom/*', '@tanstack/react-virtual/*',"),  # 带作用域的包名整体算一个：在清单里
         [])
    line = b"  '@tanstack/react-virtual': '/vendor/tanstack-virtual/react-virtual.js',\n"
    only(names, swap(book, line, line + b"  'hooks': '/vendor/react/hooks.js',\n"),          # 清单里多了一条没人留的裸名
         [{"rule": 1, "kind": "bareNotExternal", "name": "hooks"}])
    only(client, product + b'import{x}from"scheduler";\n',                                  # 产物里多了一条没人解析的裸 import
         [{"rule": 3, "kind": "importNotInTable", "file": "vendor/react-dom/client.js", "name": "scheduler"}])
    only(client, product + b'import{a}from"@tanstack/react-virtual";\n',                    # import 了清单里有、却没留成裸名的
         [{"rule": 3, "kind": "importNotExternal", "file": "vendor/react-dom/client.js", "name": "@tanstack/react-virtual"}])
    only(client, None, [{"rule": 3, "kind": "productMissing", "file": "vendor/react-dom/client.js"}])
    assert _probe(sb)["specProblems"] == [], "都还原了还在报"


def test_check_mode_reports_without_writing_and_write_mode_fills_in(tmp_path):
    """vendor.mjs --check 只比对、不写盘：产物与许可证都缺的假工程上跑完，目录树一个字节不变，缺的逐个报出来；
    写模式把它们补齐（补齐不算失败），再跑一遍什么都不变。下载与打包是替身，不联网、不起 esbuild。"""
    home = tmp_path / "wc"
    home.mkdir()
    assert _inside(os.path.join(ROOT, ".temp"), home), "实验目录不在工程内 .temp：%s" % home
    r = _write_check(home)
    assert r["selfTest"] is True, "目录树比对函数失效：多一个文件、改一个字节都该报不同"
    assert (r["filesBefore"], r["badCheck"], r["fixedCheck"]) == ([], 12, 0), r
    assert [(x["same"], x["licMissing"]) for x in r["rowsCheck"]] == [(False, True)] * 6
    assert r["unchangedAfterCheck"] is True, "只比对之后假工程根变了"
    assert (r["badWrite"], r["fixedWrite"], r["badWrite2"]) == (0, 9, 0), "写模式：补齐九处，补齐不算失败"
    assert r["filesWritten"] == WRITTEN and r["stableAfterWrite"] is True, r["filesWritten"]
    assert r["written"]["vendor/react/react.js"] == (
        "/* React 19 — tools/web-build/vendor.mjs 从 react@19.2.7（https://registry.npmmirror.com）生成，别手改 */\n"
        'export const made = "vendor/react/react.js";\n')
    assert r["written"]["vendor/tanstack-virtual/LICENSE"] == "license of @tanstack/react-virtual\n"


def test_write_check_goes_red_when_check_mode_writes_or_write_mode_skips(tmp_path):
    """变异自检：沙箱副本上把生成脚本逐个改坏——只比对也写产物、只比对也拷许可证、只比对不报缺的、写模式不写产物、
    写模式不补许可证——实验必须看得出来。"""
    sb = _sandbox(tmp_path)
    script, spec = sb / "tools" / "web-build" / "vendor.mjs", sb / "tools" / "web-build" / "vendor-spec.mjs"
    src, table = script.read_bytes(), spec.read_bytes()
    n = [0]

    def run():
        n[0] += 1
        home = tmp_path / ("wc%d" % n[0])
        home.mkdir()
        return _write_check(home, sb)

    def red(path, data, name, seen):
        with _changed(path, data):
            assert seen(run()), "%s：实验没看出来" % name

    good = run()
    assert (good["unchangedAfterCheck"], good["badCheck"], good["fixedWrite"], good["filesWritten"]) == \
        (True, 12, 9, WRITTEN), "对照：没改坏的副本先过"
    call = b"actions({ write, same, licMissing"
    rule = b"write: write && !same, copyLic: write && !!licMissing"
    count = b"    if (write) fixed += found;\n    else bad += found;\n"
    assert src.count(call) == 1 and src.count(count) == 1 and table.count(rule) == 1
    red(script, src.replace(call, b"actions({ write: true, same, licMissing"), "只比对也写",
        lambda r: not r["unchangedAfterCheck"])
    red(spec, table.replace(rule, b"write: write && !same, copyLic: !!licMissing"), "只比对也拷许可证",
        lambda r: not r["unchangedAfterCheck"])
    red(spec, table.replace(rule, b"write: !!same, copyLic: write && !!licMissing"), "写模式不写产物",
        lambda r: r["filesWritten"] != WRITTEN)
    red(spec, table.replace(rule, b"write: write && !same, copyLic: false"), "写模式不补许可证",
        lambda r: r["filesWritten"] != WRITTEN)
    red(script, src.replace(count, b"    if (write) fixed += found;\n"), "只比对不报缺的",
        lambda r: r["badCheck"] != 12)
    assert run()["filesWritten"] == WRITTEN, "都还原了还不对"


def test_download_source_is_pinned_to_the_mirror_and_the_script_uses_those_arguments(tmp_path):
    """下载源钉在镜像上：npm pack 的参数里带 --registry=<镜像>，与产物首行写的是同一个常量；生成脚本调 npm 用的就是这组参数
    （读源码钉住接线——真跑 npm 要联网，不在测试里做）。对照：脚本绕开它自己拼参数、参数里去掉镜像，都要红。"""
    rep = _probe(ROOT)
    mirror = "https://registry.npmmirror.com"
    assert rep["mirror"] == mirror
    assert rep["pack"] == ["<npm>", "pack", "@tanstack/react-virtual@3.13.23", "--registry=" + mirror,
                           "--pack-destination", "<dest>", "--silent"]
    assert rep["firstLine"] == "/* React 19 — tools/web-build/vendor.mjs 从 react@19.2.7（" + mirror + "）生成，别手改 */"
    call = "execFileSync(process.execPath, packArgs(npmCli, name, ver, tgzDir), {"
    assert rep["script"].count(call) == 1 and rep["script"].count("packArgs(") == 1, "参数只在规格里拼一处、脚本里用一处"
    assert "'pack'" not in rep["script"] and "--registry" not in rep["script"], "脚本不许自己再拼一份 npm 的参数"
    sb = _sandbox(tmp_path)
    s, t = sb / "tools" / "web-build" / "vendor.mjs", sb / "tools" / "web-build" / "vendor-spec.mjs"
    src, table = s.read_bytes(), t.read_bytes()
    assert src.count(call.encode("utf-8")) == 1
    with _changed(s, src.replace(call.encode("utf-8"), b"execFileSync(process.execPath, [npmCli, 'pack'], {")):
        assert "'pack'" in _probe(sb)["script"], "对照：脚本绕开规格自己拼参数"
    pin = b"`--registry=${MIRROR}`, "
    assert table.count(pin) == 1
    with _changed(t, table.replace(pin, b"")):
        assert "--registry=" not in " ".join(_probe(sb)["pack"]), "对照：参数里去掉镜像"


def _copy_vendored_esbuild(dst, reg):
    """按登记把进仓库的转译器拷进沙箱副本（变异自检从拷齐了的那一份开始改坏）。"""
    for f in reg["files"]:
        out = dst / "tools" / "js-tooling" / "vendor" / "esbuild" / f["out"]
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(os.path.join(ROOT, "tools", "js-tooling", "vendor", "esbuild", f["out"]), str(out))


def test_vendored_esbuild_matches_the_registry(tmp_path):
    """进仓库的转译器：登记的四个文件都在、每个的校验值与登记一致，登记的版本与包的校验值跟 tools/js-tooling 的开发依赖和锁文件
    是同一组值——没跑 npm install 的开发机靠它转译，少一个文件、改一个字节这里都得报。对照：副本里没有它（四个都报缺）、拷齐了不报、
    改一个字节、删一个文件、登记的版本与下载表对不上，探针必须点名是哪一种、哪个文件。"""
    rep = _probe(ROOT)
    assert rep["esbuild"] == {"main": "tools/js-tooling/vendor/esbuild/lib/main.js", "vendored": True}, rep["esbuild"]
    assert rep["esbuildProblems"] == [], rep["esbuildProblems"]
    reg = rep["esbuildRegistry"]
    assert [f["out"] for f in reg["files"]] == ["package.json", "LICENSE.md", "lib/main.js", "esbuild.exe"], reg["files"]
    tooling = os.path.join(ROOT, "tools", "js-tooling")
    with open(os.path.join(tooling, "package.json"), encoding="utf-8") as fh:
        assert json.load(fh)["devDependencies"]["esbuild"] == reg["version"], "登记的版本与开发依赖对不上"
    with open(os.path.join(tooling, "package-lock.json"), encoding="utf-8") as fh:
        lock = json.load(fh)["packages"]
    for name, (ver, sha) in reg["pkgs"].items():
        got = lock["node_modules/" + name]
        assert (got["version"], got["integrity"]) == (ver, sha), "登记的 %s 与锁文件对不上：%s" % (name, got)
    sb = _sandbox(tmp_path)
    kind = lambda rel: {"kind": rel[0], "file": "tools/js-tooling/vendor/esbuild/" + rel[1]}  # noqa: E731
    assert _probe(sb)["esbuildProblems"] == [kind(x) for x in [("missing", f["out"]) for f in reg["files"]]], "副本里没有它：四个都该报缺"
    _copy_vendored_esbuild(sb, reg)
    assert _probe(sb)["esbuildProblems"] == [], "对照：拷齐了不该报"
    base = sb / "tools" / "js-tooling" / "vendor" / "esbuild"
    main, exe = base / "lib" / "main.js", base / "esbuild.exe"
    data = exe.read_bytes()
    with _changed(main, main.read_bytes() + b"\n"):
        assert _probe(sb)["esbuildProblems"] == [kind(("changed", "lib/main.js"))]
    with _changed(exe, data[:-1] + bytes([data[-1] ^ 1])):
        assert _probe(sb)["esbuildProblems"] == [kind(("changed", "esbuild.exe"))]
    with _changed(exe, None):
        assert _probe(sb)["esbuildProblems"] == [kind(("missing", "esbuild.exe"))]
    spec = sb / "tools" / "web-build" / "vendor-spec.mjs"
    table = spec.read_bytes()
    old = b"  version: '" + reg["version"].encode("ascii") + b"',\n  dir: 'tools/js-tooling/vendor/esbuild',"
    assert table.count(old) == 1, "这个对照失效了：登记表里找不到版本那一行"
    with _changed(spec, table.replace(old, old.replace(b"version: '" + reg["version"].encode("ascii") + b"'", b"version: '0.0.0'"))):
        got = _probe(sb)["esbuildProblems"]
        assert [(p["kind"], p["file"]) for p in got] == [("versionMismatch", n) for n in ("esbuild", "@esbuild/win32-x64")], got
    assert _probe(sb)["esbuildProblems"] == [], "都还原了还在报"


def test_build_works_without_npm_install(tmp_path):
    """没跑 npm install 的开发机：工程里没有 tools/js-tooling/node_modules，转译照样做得了。沙箱里搭一个这样的工程（前端源码、
    转译脚本、进仓库的转译器，不带 node_modules），直接跑命令入口 --check 必须过；拿掉进仓库的可执行文件必须非零退出、报出
    「找不到转译器」——证明命令入口走的确实是进仓库的那一份，不是本机 node_modules 里的。"""
    sb = tmp_path / "np"
    assert _inside(os.path.join(ROOT, ".temp"), sb), "沙箱不在工程内 .temp：%s" % sb
    web_copy.copy_web(sb, ROOT)
    scripts = sb / "tools" / "web-build"
    scripts.mkdir(parents=True)
    for name in ("build.mjs", "esbuild.mjs", "vendor-spec.mjs"):
        shutil.copy2(os.path.join(ROOT, "tools", "web-build", name), str(scripts / name))
    shutil.copytree(os.path.join(ROOT, "tools", "js-tooling", "vendor"), str(sb / "tools" / "js-tooling" / "vendor"))
    assert not (sb / "tools" / "js-tooling" / "node_modules").exists(), "这个沙箱不该带 node_modules"
    p = _run(["node", "tools/web-build/build.mjs", "--check"], cwd=str(sb))
    assert p.returncode == 0 and "个 .jsx" in p.stdout, (p.returncode, p.stdout, p.stderr)
    os.remove(str(sb / "tools" / "js-tooling" / "vendor" / "esbuild" / "esbuild.exe"))
    p = _run(["node", "tools/web-build/build.mjs", "--check"], cwd=str(sb))
    assert p.returncode != 0 and "找不到转译器" in p.stderr, "拿掉进仓库的可执行文件必须报：%s\n%s" % (p.returncode, p.stderr)
