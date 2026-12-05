# -*- coding: utf-8 -*-
"""Cython 源码保护编译器（v2.3.2，用户定调「治本」）：自有 .py → .pyd 机器码。

威胁模型：防「本机翻文件」——pyc 反编译工具成熟，但 .pyd 是原生机器码，
逆向=IDA 级；磁盘上不存在明文/可反编译形态，无需加密无密钥（web 前端源码
仍走 AES：JS 不是 Python，Cython 管不到——见 encrypt_pkg.py）。

产物：build/_cython/src/<相对路径>/<name>.cp314-win_amd64.pyd（v3.0 镜像目录，含子包），
encrypt_pkg 负责摆到 _internal/src/。main.py 不编译（PyInstaller 入口脚本）。

编译链：cython --3 → cl /O2（vcvars64 环境）→ python314.lib 链接。
增量：源 mtime <= 产物 mtime 跳过（日常打包只重编译改动过的模块）。
"""
import os, sys, subprocess, glob

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(BASE, "src")
OUT = os.path.join(BASE, "build", "_cython", "src")
_TAG = "cp%d%d-win_amd64" % sys.version_info[:2]

# 发布机专用模块不进同事包（用户定调「服务分发不要随打包」）：
#   update_server——升级分发门户（8765）：同事机不需要，带着还多一个可被
#     利用的假门户面；updater（升级客户端）保留。
#   build——打包脚本，只在发布机跑。
#   secure_boot——加密器（tools/encrypt_pkg）在 dev 引用；exe 的自举解密
#     逻辑已内联在 main.py 顶部，同事包不需要它。
_EXCLUDE = {"update_server.py", "build.py", "secure_boot.py"}   # 按纯文件名：src/sys/ 下的同名文件同样命中


def _find_vcvars():
    for pat in (r"C:\Program Files (x86)\Microsoft Visual Studio\*\BuildTools\VC\Auxiliary\Build\vcvars64.bat",
                r"C:\Program Files\Microsoft Visual Studio\*\BuildTools\VC\Auxiliary\Build\vcvars64.bat",
                r"C:\Program Files (x86)\Microsoft Visual Studio\*\Community\VC\Auxiliary\Build\vcvars64.bat",
                r"C:\Program Files\Microsoft Visual Studio\*\Community\VC\Auxiliary\Build\vcvars64.bat"):
        hit = sorted(glob.glob(pat))
        if hit:
            return hit[-1]      # 最高版本
    return None


def _msvc_env():
    r"""v2.3.3 绕过 vcvars64（本机 VsDevCmd 深处报「找不到网络路径」，SDK 装了
    也起不来）——直接枚举 MSVC/Windows SDK 目录手工构造 INCLUDE/LIB/PATH。
    返回 (env_dict, cl_path) 或 (None, None)。
    v4.1 换壳批：FC_MSVC_BT 指 BuildTools 安装根（用户令装非系统盘，本机
    D:\AI_PROJECT\msvc-buildtools）——其下 VC\Tools\MSVC\* 取最高版本。
    env 指**根目录**而非带版本号的 MSVC 目录：MSVC 小版本升级不打断打包
    环境。标准盘 glob 照旧兜底；Windows SDK 微软固定装
    C:\Program Files (x86)\Windows Kits，无需配置。"""
    msvc_root = None
    _cands = []
    if os.environ.get("FC_MSVC_BT"):
        _bt = os.environ["FC_MSVC_BT"]
        _cands.extend(sorted(glob.glob(
            os.path.join(_bt, "VC", "Tools", "MSVC", "*"))))
    for pat in (r"C:\Program Files (x86)\Microsoft Visual Studio\*\BuildTools\VC\Tools\MSVC\*",
                r"C:\Program Files\Microsoft Visual Studio\*\BuildTools\VC\Tools\MSVC\*",
                r"C:\Program Files (x86)\Microsoft Visual Studio\*\Community\VC\Tools\MSVC\*",
                r"C:\Program Files\Microsoft Visual Studio\*\Community\VC\Tools\MSVC\*"):
        _cands.extend(sorted(glob.glob(pat)))
    # 取排序后第一个可用（升序=最低版本——任一可用即可，非注释曾说的"最高"）
    for _c in _cands:
        if os.path.isfile(os.path.join(_c, "bin", "Hostx64", "x64", "cl.exe")):
            msvc_root = _c
            break
    sdk_inc = sorted(glob.glob(r"C:\Program Files (x86)\Windows Kits\10\Include\*"))
    sdk_lib = sorted(glob.glob(r"C:\Program Files (x86)\Windows Kits\10\Lib\*"))
    if not (msvc_root and sdk_inc and sdk_lib):
        return None, None
    sdk_ver_inc, sdk_ver_lib = sdk_inc[-1], sdk_lib[-1]
    inc = [os.path.join(msvc_root, "include"),
           os.path.join(sdk_ver_inc, "ucrt"),
           os.path.join(sdk_ver_inc, "um"),
           os.path.join(sdk_ver_inc, "shared")]
    lib = [os.path.join(msvc_root, "lib", "x64"),
           os.path.join(sdk_ver_lib, "ucrt", "x64"),
           os.path.join(sdk_ver_lib, "um", "x64")]
    env = dict(os.environ)
    env["INCLUDE"] = ";".join(inc)
    env["LIB"] = ";".join(lib)
    cl = os.path.join(msvc_root, "bin", "Hostx64", "x64", "cl.exe")
    if not os.path.isfile(cl):
        return None, None
    env["PATH"] = os.path.dirname(cl) + os.pathsep + env.get("PATH", "")
    return env, cl


def _py_sources():
    """v3.0：递归收集 src/ 下全部 .py（main.py 与 _EXCLUDE 除外），
    返回相对 src/ 的路径列表（如 ["__init__.py", "harness\\session.py"]）。
    镜像目录：产物 .pyd/.c 放 OUT/<相对目录>/，保住包结构（src/harness/ 子包）。"""
    mods = []
    for r, _ds, fs in os.walk(SRC):
        for f in fs:
            if not f.endswith(".py"):
                continue
            rel = os.path.relpath(os.path.join(r, f), SRC)
            if rel.replace("\\", "/") == "main.py" or f in _EXCLUDE:
                continue
            mods.append(rel)
    return sorted(mods)


def _edition_spec():
    """发行版声明（tools/editions.py）。本模块被当包用（from tools.cythonize_build import …）
    或当脚本直接跑（sys.path[0] 是 tools/）两种形态都要能导入。"""
    try:
        from tools import editions
    except ImportError:
        import editions
    return editions.spec()


def edition_py_sources():
    """本发行版**应进包**的源：全量减去裁剪域目录下的（对外发布版本把纯内网功能域整个
    裁掉，2026-12-05 用户拍板）。

    只管「进不进包」。编译缓存始终按全量维护（build_all / clean_stale / expected_outputs
    用 _py_sources()）——对外版打包不许清掉内网域的 pyd，下一次内部版打包还要用。"""
    doms = set(_edition_spec()["trim_domains"])
    if not doms:
        return _py_sources()
    return [f for f in _py_sources()
            if f.replace("\\", "/").split("/")[0] not in doms]


def expected_outputs(mods=None):
    """每个应编译源对应的产物（.pyd 与 .c），相对 OUT、正斜杠的集合。
    源文件被删/改名/搬走后，它的旧产物就不再出现在这里。"""
    out = set()
    for f in (_py_sources() if mods is None else mods):
        stem = os.path.splitext(os.path.basename(f))[0]
        d = os.path.dirname(f).replace("\\", "/")
        for name in ("%s.%s.pyd" % (stem, _TAG), stem + ".c"):
            out.add(d + "/" + name if d else name)
    return out


def stale_outputs(out_dir=None, expected=None):
    """OUT 里不再对应任何源的产物（.pyd 与 .c）：源被删/改名/搬走，或 Python
    升级换了 ABI 标签（_TAG）。返回绝对路径列表。

    为什么要有它（2026-12-02 全盘模块化审查实锤）：build_all 只增量编译、从不
    清理，模块搬进子包后旧位置的 19 个 pyd 留在缓存里，被 _stage_src_pyd 整树
    拷进正式包。旧 pyd 进包真正的危险是**掩盖**——源码里写了旧路径，源码形态
    立刻 ImportError，打包形态却因旧 pyd 还在而「能跑」，跑的是旧代码。
    """
    out_dir = os.path.abspath(out_dir or OUT)
    if not os.path.isdir(out_dir):
        return []
    keep = {os.path.normcase(e) for e in (expected_outputs() if expected is None else expected)}
    stale = []
    for r, _ds, fs in os.walk(out_dir):
        for f in fs:
            if not f.endswith((".pyd", ".c")):
                continue
            rel = os.path.relpath(r, out_dir)
            key = f if rel == "." else rel.replace("\\", "/") + "/" + f
            if os.path.normcase(key) not in keep:
                stale.append(os.path.join(r, f))
    return sorted(stale)


def clean_stale(out_dir=None, expected=None):
    """删掉陈旧产物与随之变空的子目录，返回删掉的文件数。

    只碰 OUT（build/_cython/src，纯构建缓存）下的 .pyd 与 .c；别的一概不动。
    单个文件删不掉不挡编译——verify_staged 还会把它拦在发布之前。
    """
    out_dir = os.path.abspath(out_dir or OUT)
    if not os.path.isdir(out_dir):
        return 0
    stale = stale_outputs(out_dir, expected)
    for p in stale:
        try:
            os.remove(p)
        except OSError:
            pass
    for r, _ds, _fs in os.walk(out_dir, topdown=False):
        # 空的包目录进包会被 import 当成命名空间包
        if os.path.normcase(r) != os.path.normcase(out_dir) and not os.listdir(r):
            os.rmdir(r)
    return len(stale)


def verify_staged(staged_root, mods=None):
    """发布守卫：核对 _internal/src/ 的 pyd 集合与应编译源码逐文件一致。
    返回问题列表（空 = 通过）。

    ① 缺 pyd：每个应编译源（mods；打包时传 edition_py_sources()——对外版是
       全量减去裁掉的域）都必须有 <stem>.<_TAG>.pyd。空 src/ 的包
       启动就 ModuleNotFoundError（a635）；原守卫只看「≥1 个 pyd 且有
       version.pyd」，搬家后旧位置的 version.pyd 留在缓存里就会假阳性放行。
    ② 多出 pyd：_internal/src/ 里出现任何不在应编译集合里的 pyd——源被搬走/
       删除/改名、本该排除的模块（_EXCLUDE）、或旧 Python ABI 标签残留。
    """
    mods = _py_sources() if mods is None else mods
    staged_root = os.path.abspath(staged_root)
    if not os.path.isdir(staged_root):
        return ["目录不存在：%s" % staged_root]
    want_map = {}
    for f in mods:
        stem = os.path.splitext(os.path.basename(f))[0]
        d = os.path.dirname(f).replace("\\", "/")
        name = "%s.%s.pyd" % (stem, _TAG)
        rel = (d + "/" + name) if d else name
        want_map[os.path.normcase(rel)] = (f.replace("\\", "/"), rel)
    have_map = {}
    for r, _ds, fs in os.walk(staged_root):
        for f in fs:
            if not f.endswith(".pyd"):
                continue
            d = os.path.relpath(r, staged_root)
            rel = f if d == "." else (d.replace("\\", "/") + "/" + f)
            have_map[os.path.normcase(rel)] = rel
    problems = []
    for key in sorted(want_map):
        if key not in have_map:
            src_rel, pyd_rel = want_map[key]
            problems.append("缺 pyd（源 %s 没有编译产物）：%s" % (src_rel, pyd_rel))
    for key in sorted(have_map):
        if key not in want_map:
            problems.append("多出 pyd（源码里已没有对应应编译模块，疑为陈旧产物）：%s" % have_map[key])
    return problems


def build_all(force=False):
    """编译 src/**/*.py（main.py 除外）→ OUT 镜像目录 *.pyd。返回 (成功数, 失败列表)。"""
    env, cl = _msvc_env()
    if not cl:
        raise RuntimeError("未找到 MSVC/SDK 组合（cl.exe 或 Windows Kits）")
    py_inc = sysconfig_include()
    os.makedirs(OUT, exist_ok=True)
    mods = _py_sources()
    # 先清陈旧产物（源已删/改名/搬走）：不清的话它们会被整树拷进包
    _stale = clean_stale(OUT, expected_outputs(mods))
    if _stale:
        print("  清理陈旧产物 %d 个（源已删/改名/搬走，或 Python 换了 ABI 标签）" % _stale)
    ok, fails = 0, []
    for i, f in enumerate(mods):
        stem = os.path.splitext(os.path.basename(f))[0]
        out_dir = os.path.abspath(os.path.join(OUT, os.path.dirname(f)))
        os.makedirs(out_dir, exist_ok=True)
        pyd = os.path.abspath(os.path.join(out_dir, "%s.%s.pyd" % (stem, _TAG)))
        cfile = os.path.abspath(os.path.join(out_dir, stem + ".c"))
        if not force and os.path.isfile(pyd) and \
                os.path.getmtime(pyd) >= os.path.getmtime(os.path.abspath(os.path.join(SRC, f))):
            ok += 1
            continue
        # cython：纯编译（不自动调编译器，我们自己用 cl 控制 flag）
        r = subprocess.run([sys.executable, "-m", "cython", "--3", "-o", cfile,
                            os.path.abspath(os.path.join(SRC, f))],
                           capture_output=True, text=True)
        if r.returncode != 0:
            fails.append((f, "cython: " + (r.stderr or r.stdout)[-200:]))
            continue
        # cl：手工 env（INCLUDE/LIB 注入，绕过本机起不来的 vcvars64）。
        # /Fo 把 .obj 中间产物收进 build/_cython/obj——默认落在 cwd（项目根），
        # 每次编译在根目录拉 35 个 .obj 垃圾（用户实锤）。
        objdir = os.path.join(os.path.dirname(OUT), "obj")
        os.makedirs(objdir, exist_ok=True)
        r = subprocess.run(
            [cl, "/nologo", "/O2", "/LD", "/DWIN32", "/D_WINDOWS",
             "/I" + py_inc, cfile,
             "/Fo:" + objdir + os.sep,
             "/Fe:" + pyd,
             "/link", "/LIBPATH:" + os.path.join(os.path.dirname(sys.executable), "libs"),
             "python%d%d.lib" % sys.version_info[:2]],
            capture_output=True, text=True, encoding="gbk", errors="replace",
            env=env)
        if r.returncode != 0 or not os.path.isfile(pyd):
            fails.append((f, "cl: " + ((r.stderr or "") + (r.stdout or ""))[-300:]))
            continue
        ok += 1
        print("  ✓ %s.pyd" % stem)
    return ok, fails


def sysconfig_include():
    import sysconfig
    return sysconfig.get_paths()["include"]


def staged_pyd_paths():
    """编译产物清单（encrypt_pkg 摆包用）：OUT 下全部 .pyd 绝对路径（递归）。"""
    return glob.glob(os.path.join(OUT, "**", "*.pyd"), recursive=True)


if __name__ == "__main__":
    n, fails = build_all(force="--force" in sys.argv)
    print("\n编译完成: %d/%d" % (n, len(_py_sources())))
    for f, why in fails:
        print("  ✗ %s: %s" % (f, why))
    sys.exit(1 if fails else 0)
