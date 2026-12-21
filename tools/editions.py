# -*- coding: utf-8 -*-
"""发行版开关（用户拍板：打包脚本加一项「对外发布版本」，把纯内网功能整个裁掉）。

为什么要有它：Lanzi 专栏、HikLink 机器人这类功能只在内网有意义，对外发行的版本必须
不带——不是运行时藏起来，是构建结果里就没有。裁哪些、裁掉后还要查什么，只在这一个
文件里声明；打包链（打包.bat → build.py → Cython / PyInstaller）、自检、守卫都读它。

怎么选发行版：环境变量 FC_EDITION（打包.bat 的第 3 项设 public；不设 = internal）。
运行时**不读它**——装好的包里有没有某个功能域，看的是目录在不在：后端按目录发现插件
（src/core/registry.py），前端入口按目录在不在加载可选模块（web/js/main.js 的
OPTIONAL_MODULES）。所以同一份源码，内部版与对外版的差别只在「哪些文件进了包」。

对外版守卫查两件事：
  1. 裁掉的路径一个都不在包里（build.py 清理后核对）；
  2. 包里工程自己的文件搜不到**内网标识**（INTERNAL_MARKERS）——**零容忍**：命中一处
     就禁止出包，没有「登记了就可以留」的口子（2026-12-05 用户令：对外发布的，内网的
     必须一个不留）。内网的东西要么挪进被裁的域、要么由域在运行时登记进来（底座只留
     登记接口），要么换成对外的通用缺省。

两份数据源、同一套判据：真包（package_items，打包时扫 dist）与源码树预演
（source_items，按打包规则推算哪些文件会进包——全量测试里跑，不打包也能查）。

本模块不依赖工程里任何其它模块（build.py、cythonize_build.py、spec、测试都要 import
它）；除了读文件不做任何 I/O，也不删任何东西。
"""
import io
import os
import re
import tokenize

EDITIONS = {
    "internal": {
        "title": "内部版",
        "trim_domains": {},          # 域名 → 说明；全量，什么都不裁
        "trim_files": (),            # 随域一起裁掉、但不在这两个目录里的文件（相对项目根，正 slash）
    },
    "public": {
        "title": "对外发布版本",
        # 裁掉的功能域。前端 web/js/<域名>/ 与后端 src/<域名>/ 同进同退；
        # 与 web/js/main.js 的 OPTIONAL_MODULES、src/core/registry.py 的 TRIMMABLE_PLUGINS
        # 由 tests/test_trim_internal_features.py 钉着一致
        "trim_domains": {"lanzi": "Lanzi 专栏与 HikLink 机器人（纯内网）"},
        # 机器人图标；本域的样式表（index.html 不引用它，由 web/js/lanzi/style.js 运行时补）
        "trim_files": ("ico/lanz.png", "web/style/lanzi.css"),
    },
}

# 对外版包里不许出现的**内网标识**（不区分大小写）。小写的 lanzi 是代号——能力表的键、
# 页签类型名、注册表常量、入口的可选模块清单——它是「发行版开关」本身，必须留着，
# 所以不在此列。真正不能外带的是下面这些：内网域名、公司名、品牌名、凭据文件名。
# 「内网」两个字整个收：进包的注释 / 文档串 / 界面文案 / 技能文档里，既不许拿它指代发行方
# 的内部事物（内网域、内网网关、内网报告），也不拿它描述用户的网络环境（统一说「离线 /
# 受限网络 / 内部站点」）——对外版包里这两个字零出现，好守也好验。.py 的 # 注释不进包
# （预演去注释、真包是 pyd），不受此限。「小助手」是内部对机器人的称呼，同理。
# 不收 "SSO"：src/sys/file_assoc.py 的变量名 ASSOC_EXTS 含这个子串，字节扫描会误报——
# 手册由 tests/test_trim_internal_features.py 的词表另查。不收 "App ID" / "App Secret"
# 这种通用英文词：太宽（app identity 都能撞上），机器人凭据由文件名标识兜住。
INTERNAL_MARKERS = (
    "hikvision",              # 内网域名：lanz / hiklink-blue / hiklink-red.hikvision.com
    "hiklink",                # 机器人平台名（HikLink、hiklink-claw-cli、hiklink_session.json）
    "MOAREST",                # 机器人内网接口
    "海康",
    "专栏",
    "内网",                    # 见上：对外版包里这两个字零出现
    "小助手",
    "lanz.png",
    # 凭据文件名逐个登记（src/lanzi/data_files.json 的 user_data）：漏一个，手写文件名的
    # 文案就会把它带进对外版包
    "lanz_credentials", "lanz_login_marks", "lanz_web_bridge",
    # 内网 IP、真实用户名、内部主机名与工程名——曾在文档串示例、输入框占位、系统提示的
    # 举例里出现（示例一律换成 192.0.2.10 这类文档专用写法），钉着不许回潮
    "gaoyi",
    "10.1.74.239", "10.17.97.239", "10.20.115.193",
    "maas-log-prod", "maas-kb-management",
    "g10_trunk", "P_SD_STORE",
)
# 要区分大小写的：只有首字母大写才是品牌名（界面文案、网关的模型名 Lanz-*），
# 小写是代号
CASED_MARKERS = ("Lanz",)


def current():
    """当前发行版键。环境变量没设 = internal；设了但不认识就抛——拼错（publci）若静默
    当成内部版，打出来的就是带内网功能的「对外版」。"""
    v = (os.environ.get("FC_EDITION") or "").strip().lower()
    if not v:
        return "internal"
    if v not in EDITIONS:
        raise ValueError("FC_EDITION=%r 不认识，只能是 %s 之一" % (v, " / ".join(sorted(EDITIONS))))
    return v


def spec(edition=None):
    return EDITIONS[current() if edition is None else edition]


def is_public():
    return current() == "public"


def trimmed_rel_paths(edition=None):
    """本发行版要裁掉的路径（相对项目根 / 包内 _internal，正斜杠）——PyInstaller 整目录
    收集之后再按它清理。"""
    sp = spec(edition)
    out = []
    for dom in sorted(sp["trim_domains"]):
        out += ["src/" + dom, "web/js/" + dom]
    out += sorted(sp["trim_files"])
    return tuple(out)


# ---------------- 帮助手册 ----------------

# README.md 是工具内的帮助手册，内部版与对外版同一份源。只在内网有意义的内容**不在
# README 里做标记**（工具内的 markdown 渲染器都是 html:false，注释标记会原样显示成
# 一串文字），而是在这里按「章节标题 / 表格行 / 问句」声明，对外版打包时按声明剔除。
# 声明对不上 README 时 trim_readme 直接抛——README 改了标题、删了那一行，就要同步这里。
README_INTERNAL = {
    # 整节剔除：标题行（井号 + 标题开头的文字）。从这行起，到下一个同级或更高级标题之前
    "sections": (
        "## 十四、机器人",        # 机器人（HikLink 远程控制）整章
        "### 13.3 Lanz 额度",     # 代理一章里指向内网专栏的小节
    ),
    # 表格行剔除：以 | 开头、含这些片段之一的行
    "rows": ("lanz_credentials.json", "hiklink_session.json", "机器人 / 账号"),
    # 常见问题剔除：问句里含这些片段的那一问（**Q：…**），连同紧随的答案段
    "faq": ("机器人收不到消息", "SSO 登录提示账号被锁定"),
    # 逐字替换：(原文, 新文)。留给不带内网标识、但只在内网才说得通的说法
    "replace": (
        ("[Claude Proxy（代理与额度）]", "[Claude Proxy]"),           # 目录行
        ("内网 Claude Code 的流量管家", "Claude Code 的流量管家"),
        ("顶栏左侧机器人图标打开设置", "顶栏左侧的图标按钮打开设置"),
        ("SSO 认证与连接协议、MCP 集成", "MCP 集成"),
    ),
}
_HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_TOC_ITEM = re.compile(r"^\s*\d+\.\s+\[([^\]]+)\]\(#[^)]*\)\s*$")
_NUMBER = re.compile(r"^(?:[\d.\s]+|[一二三四五六七八九十百零]+、)\s*")
_FENCE = re.compile(r"^\s*(```|~~~)")


def _readme_heads(lines):
    """[(行号, 级别, 标题)]——围栏代码块里的 # 行不算标题。"""
    out, fenced = [], False
    for i, line in enumerate(lines):
        if _FENCE.match(line):
            fenced = not fenced
            continue
        m = _HEAD.match(line) if not fenced else None
        if m:
            out.append((i, len(m.group(1)), m.group(2).strip()))
    return out


def trim_readme(text, edition=None):
    """按发行版处理帮助手册：内部版原样返回；对外发布版本按 README_INTERNAL 剔除内网
    内容（整节连目录里的那一行、表格行、常见问题的一问一答、逐字替换），切口两边因此
    多出来的连续空行收成一个（空行会把列表拆成两个）。

    声明里的章节 / 表格行片段 / 问句片段 / 替换原文在 README 里对不上时抛——宁可不
    出版本，不出带着内网说明的手册，也不悄悄漏剔。"""
    if not spec(edition)["trim_domains"]:
        return text
    for old, new in README_INTERNAL["replace"]:
        if old not in text:
            raise ValueError("README_INTERNAL 声明的替换原文 %r 在 README.md 里找不到" % old)
        text = text.replace(old, new)
    lines = text.split("\n")
    drop = set()
    heads = _readme_heads(lines)
    titles = []
    for pre in README_INTERNAL["sections"]:
        pm = _HEAD.match(pre)
        level, title = len(pm.group(1)), pm.group(2).strip()
        hit = [h for h in heads if h[1] == level and h[2].startswith(title)]
        if len(hit) != 1:
            raise ValueError(
                "README_INTERNAL 声明的章节 %r 在 README.md 里对上 %d 个标题（应恰好 1 个）"
                "——README 改了标题就同步 tools/editions.py" % (pre, len(hit)))
        i0 = hit[0][0]
        after = [h for h in heads if h[0] > i0 and h[1] <= level]
        drop.update(range(i0, after[0][0] if after else len(lines)))
        titles.append(_NUMBER.sub("", hit[0][2]).strip())
    for i, line in enumerate(lines):          # 目录里指向被剔章节的那一行
        m = _TOC_ITEM.match(line)
        if m and m.group(1).strip() in titles:
            drop.add(i)
    for frag in README_INTERNAL["rows"]:
        hit = [i for i, l in enumerate(lines) if l.lstrip().startswith("|") and frag in l]
        if not hit:
            raise ValueError("README_INTERNAL 声明的表格行片段 %r 在 README.md 里找不到" % frag)
        drop.update(hit)
    for frag in README_INTERNAL["faq"]:
        hit = [i for i, l in enumerate(lines)
               if l.lstrip().startswith("**Q") and frag in l]
        if not hit:
            raise ValueError("README_INTERNAL 声明的常见问题 %r 在 README.md 里找不到" % frag)
        for i0 in hit:
            i1 = i0 + 1
            while i1 < len(lines) and lines[i1].strip():      # 答案段到下一个空行
                i1 += 1
            drop.update(range(i0, i1 + 1))                    # 连答案后面那个空行
    out, prev_blank, cut = [], False, False
    for i, line in enumerate(lines):
        if i in drop:
            cut = True
            continue
        if cut and prev_blank and not line.strip():
            continue                          # 切口两边各有一个空行：留一个
        cut = False
        out.append(line)
        prev_blank = not line.strip()
    return "\n".join(out)


# ---------------- 包里工程自己的文件 ----------------

# spec 的 datas 与 encrypt_pkg 摆进 _internal 的工程文件就落在这几处。守卫只扫它们：
# 标识是工程自己的用词，第三方库（_internal 根下的 dll/pyd、web/vendor、docenv）里有
# 同名巧合也不关我们的事，还省掉几百 MB 的读取
PACKAGE_ROOTS = ("src", "web", "ico", "README.md", "skills")
# 壳的源码进 app.asar，清单就是打包配置的 build.files。内部版（正式包）读
# electron/package.json，对外版读 electron/electron-builder.public.json（调试版另有
# electron-builder.debug.json，它的 files 与内部版必须一致——tests 钉着）。清单里的
# 通配按目录展开；对外版那份不带 internal/，所以内部功能的源码连预演都进不来
_SHELL_CONFIGS = {"internal": "electron/package.json",
                  "public": "electron/electron-builder.public.json"}
_VENDOR = "web/vendor"          # 前端第三方库
_PYG_EXTS = (".html", ".js", ".mjs", ".css", ".json", ".blob", ".md", ".txt")
_SRC_EXCLUDE = ("build.py", "update_server.py", "secure_boot.py")   # 纯文件名，与 cythonize_build._EXCLUDE 同
_PYD_TAG = re.compile(r"\.cp\d+-[A-Za-z0-9_]+\.pyd$")   # plugin.cp314-win_amd64.pyd → plugin.py


def _join(*parts):
    return "/".join(p for p in parts if p)


def _walk(base, prefix):
    """base 下的全部文件（相对 base 的正斜杠路径，前面接 prefix，排序），跳过 _VENDOR
    与字节码缓存。"""
    base = os.path.abspath(base)
    out = []
    for dp, dns, fns in os.walk(base):
        rel_dir = os.path.relpath(dp, base).replace("\\", "/")
        full = prefix if rel_dir == "." else _join(prefix, rel_dir)
        dns[:] = sorted(d for d in dns
                        if _join(full, d) != _VENDOR and d != "__pycache__")
        for fn in sorted(fns):
            out.append(_join(full, fn))
    return out


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _py_without_comments(data, rel):
    """.py 源码只留代码与字符串（去掉 # 注释）：编译成 pyd 后注释不存在，docstring 与
    字符串常量还在。语法错误、解析失败直接抛——跳过等于那个文件完全不设防。"""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise ValueError("%s 不是 UTF-8，预演读不了：%s" % (rel, e))
    try:
        compile(text, rel, "exec")            # 语法错误同样报（分词器不看语法，光靠它会放过坏文件）
        toks = tokenize.generate_tokens(io.StringIO(text).readline)
        return "\n".join(t.string for t in toks if t.type != tokenize.COMMENT).encode("utf-8")
    except (tokenize.TokenError, SyntaxError, IndentationError) as e:
        raise ValueError("%s 解析失败，预演读不了：%r" % (rel, e))


def package_items(app_dir):
    """真实包：_internal 下工程自己的文件，外加主程序 exe → [(包内相对路径, 字节)]。
    pyd 的 ABI 标签去掉（plugin.cp314-win_amd64.pyd 记作 plugin.py），与源码树预演
    同一个键——两边写法一致。
    exe 也要扫：入口脚本（src/main.py）被编进 exe，不在 _internal/src 下——预演按源码
    扫得到它，真包这边只有扫 exe 的字节（入口脚本的字符串常量在里面是 UTF-8 明文）。"""
    app_dir = os.path.abspath(app_dir)
    intdir = os.path.join(app_dir, "_internal")
    items = []
    for top in PACKAGE_ROOTS:
        p = os.path.join(intdir, top)
        if os.path.isfile(p):
            items.append((_PYD_TAG.sub(".py", top), _read(p)))
        elif os.path.isdir(p):
            for rel in _walk(p, top):
                items.append((_PYD_TAG.sub(".py", rel), _read(os.path.join(intdir, rel))))
    if os.path.isdir(app_dir):
        for fn in sorted(os.listdir(app_dir)):
            if fn.lower().endswith(".exe"):
                items.append((fn, _read(os.path.join(app_dir, fn))))
    return sorted(items)


def shell_files(project_root, edition=None):
    """壳的源码：按发行版的打包配置 build.files 展开 → [(相对 electron/ 的正斜杠路径,
    字节)]。清单里出现字符串以外的条目（electron-builder 也接受对象写法）直接抛——
    本函数不认识那种写法，跳过等于那些文件不设防。
    electron/package.json 不看 files：electron-builder 总会把它放进 app.asar（应用
    清单），它的 description / author 等元数据随包走——无条件带上。"""
    import glob
    import json
    root = os.path.abspath(project_root)
    key = current() if edition is None else edition
    with open(os.path.join(root, _SHELL_CONFIGS[key]), encoding="utf-8-sig") as f:
        cfg = json.load(f)
    patterns = (cfg.get("build") or cfg).get("files") or []
    out, seen = [], set()
    for pat in patterns:
        if not isinstance(pat, str) or pat.startswith("!"):
            raise ValueError("%s 的 files 条目 %r 不是本函数认识的字符串通配写法"
                             % (_SHELL_CONFIGS[key], pat))
        hits = [p for p in glob.glob(os.path.join(root, "electron", *pat.split("/")), recursive=True)
                if os.path.isfile(p)]
        if not hits:
            raise ValueError("%s 的 files 条目 %r 在 electron/ 下对不上任何文件"
                             % (_SHELL_CONFIGS[key], pat))
        for p in sorted(hits):
            rel = os.path.relpath(p, os.path.join(root, "electron")).replace("\\", "/")
            if rel not in seen:
                seen.add(rel)
                out.append((rel, _read(p)))
    pj = os.path.join(root, "electron", "package.json")
    if "package.json" not in seen and os.path.isfile(pj):
        out.append(("package.json", _read(pj)))
    return sorted(out)


def source_items(project_root, edition=None):
    """源码树预演：按打包规则，这份源码会有哪些工程自己的文件进包、内容是什么。
    只读、不落盘。

    与真包的差别：.py 是「去注释的源码」而不是 pyd——字符串常量两边都有，所以预演
    报出的命中真包里一定有（字符串都在），是保守的超集。壳的源码（进 app.asar 的那
    几个文件，键记作 electron/<名>，清单见 shell_files）只在这里查：build.py 跑在
    electron-builder 之前，那时还没有 asar。"""
    root = os.path.abspath(project_root)
    trimmed = trimmed_rel_paths(edition)

    def cut(rel):
        """被裁掉的路径（目录：其下一切；文件：它自己）。"""
        return any(rel == t or rel.startswith(t + "/") for t in trimmed)

    items = []
    src_root = os.path.join(root, "src")
    if os.path.isdir(src_root):
        for rel in _walk(src_root, "src"):
            if cut(rel):
                continue
            name = os.path.basename(rel)
            ext = os.path.splitext(name)[1].lower()
            data = _read(os.path.join(root, rel))
            if ext == ".py":
                if name in _SRC_EXCLUDE:
                    continue
                items.append((rel, _py_without_comments(data, rel)))
            elif ext in _PYG_EXTS:
                items.append((rel, data))
    for top in ("web", "ico", "skills"):
        if os.path.isdir(os.path.join(root, top)):
            for rel in _walk(os.path.join(root, top), top):
                if not cut(rel):
                    items.append((rel, _read(os.path.join(root, rel))))
    readme = os.path.join(root, "README.md")
    if os.path.isfile(readme):
        # 对外版进包的是按标记剔除了内网章节的那一份（build.py 写包时同样处理）
        text = _read(readme).decode("utf-8-sig")
        items.append(("README.md", trim_readme(text, edition).encode("utf-8")))
    for rel, data in shell_files(root, edition):
        items.append(("electron/" + rel, data))
    return sorted(items)


# ---------------- 内网标识 ----------------

def _marker_bytes():
    return [(m.encode("utf-8"), True) for m in CASED_MARKERS] + \
           [(m.encode("utf-8"), False) for m in INTERNAL_MARKERS]


def marker_hits(items):
    """[(包内相对路径, 命中的标识)]（排序、去重）。一律按**字节**搜（标识的 UTF-8 编码）
    ——文本文件是 UTF-8，Cython 的 pyd 里字符串常量也是 UTF-8 字节，不必分两种读法。
    不区分大小写的标识两边都 lower 后比。对外版守卫拿它当违规清单：非空即禁止出包。"""
    marks = _marker_bytes()
    hits = set()
    for rel, data in items:
        low = data.lower()
        for mb, cased in marks:
            if (mb in data) if cased else (mb.lower() in low):
                hits.add((rel, mb.decode("utf-8")))
    return sorted(hits)
