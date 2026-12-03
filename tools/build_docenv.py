# -*- coding: utf-8 -*-
"""制作文档运行时 docenv/（设计 6.8；用户决策 D08：依赖全部离线预置）。

平时不用任何人手动跑它（2026-11-30 用户令 D29）：源码形态打开工具时会自动
备好（设置页的「制作」通道，src/res_install._build_docenv），打包前也会自动
备好（src/build._ensure_docenv_for_packaging）。**实施 AI 只写不跑**——它会
联网下载、跑 pip 与 npm，属于安装链（AGENTS.md 权限铁律）。

用法：
  py tools/build_docenv.py                 制作。已经做好、输入没变、自检通过才跳过；
                                           输入变了或自检不过都会重做（幂等）
  py tools/build_docenv.py --force         重做（手工排查时用）
  py tools/build_docenv.py --check         只自检现有的 docenv，不写盘
  py tools/build_docenv.py --dry-run       只打印计划：不下载、不安装、不写盘
  py tools/build_docenv.py --python 路径   指定借来的完整 Python（默认自己找 3.12）

退出码：0 = 做好了，或本来就不用做；1 = 没做成；3 = 因为自检不过重做了一遍，
做完自检仍不过（多半是安全软件在隔离刚落位的文件，见 main 末尾的提示）；
130 = 被中断。

做什么（设计 6.8.4 的五步）。全部先做在旁边的 docenv.new-<进程号>/ 里，自检
通过才换到正式位置；任何一步失败即停，原来的 docenv 原封不动：
  1. 嵌入式 Python 3.12.10：下载，核对大小与 sha256，解到 python/，改
     python312._pth（启用 site，加 Lib\\site-packages）；python.exe 改名为
     fc-python.exe（入口只有这一个名字：docenv\\python 排在 PATH 最前，留着
     python.exe 会劫持用户自己项目里的裸 python——2026-11-30 用户裁定）
  2. 26 个 Python 库：借一个完整的 Python 跑 pip，装进 python/Lib/site-packages/
  3. qpdf 12.4.2：下载，核对，解到 qpdf/
  4. 三个 Node 库：npm install 到 node_modules/
  5. 生成 MANIFEST.json，最后用运行时同一个探针自检

重复运行结果不变：
  · 下载物按 sha256 缓存在 offline_assets/.docenv_cache/，对得上就不再下载
  · Python 库优先按 skills/_shared/requirements-doc.lock.txt 精确安装；没有
    lock 时按 requirements-doc.txt 解析，结果写成 docenv/requirements-doc.lock.txt
  · npm 留着 package-lock.json

借来的解释器：pip 要在一个完整的 Python 里跑（嵌入式包没有 pip）。优先用 3.12
的（设计 6.8.4 步骤 2）；找不到就借当前能找到的，让 pip 按 3.12 的标签取
预编译包（--python-version 3.12，只下 wheel，不编译）。pip 用 --target 直接
装进 python/Lib/site-packages：交叉参数（--python-version 这一组）只允许和
--target 一起用，--prefix 不行（2026-11-30 自审 G-1，pip 26.2.1 源码
cmdoptions.py 里明写）。

测试身份下（设了 FC_TEST_CHILD 或 FC_STATE_DIR）拒绝制作：它真的会联网。
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET = os.path.join(ROOT, "docenv")
CACHE = os.path.join(ROOT, "offline_assets", ".docenv_cache")
SHARED = os.path.join(ROOT, "skills", "_shared")

MARK = "fc_docenv"       # MANIFEST.json 里的来历标记：有它才允许被本脚本替换
STAMP = "2"              # 制作方式的版本：改了制作方式就加一，旧 docenv 会被重做。
                         # 2：入口只留 fc-python.exe（python.exe 改名，不再复制 python3.exe）

PY_EMBED = {
    "version": "3.12.10",
    "url": "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip",
    "file": "python-3.12.10-embed-amd64.zip",
    "size": 11133606,
    # python.org 只公布 MD5。2026-11-30 下载后 MD5 与公布值核对一致；SHA256
    # 是那次下载算出来的，之后一律按它比对（比 MD5 牢靠）
    "md5": "fe8ef205f2e9c3ba44d0cf9954e1abd3",
    "sha256": "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3",
    "urls_env": "FC_DOCENV_PY_URLS",   # 候选地址由这个环境变量传进来，见 _download_candidates
    "mirror_key": "python",
    "pth": "python312._pth",
}

QPDF = {
    "version": "12.4.2",
    "url": "https://github.com/qpdf/qpdf/releases/download/v12.4.2/qpdf-12.4.2-msvc64.zip",
    "file": "qpdf-12.4.2-msvc64.zip",
    "urls_env": "FC_DOCENV_QPDF_URLS",  # 候选地址由这个环境变量传进来，见 _download_candidates
    "mirror_key": "qpdf",
    # 发布页的 qpdf-12.4.2.sha256 里登记的值；大小是 2026-11-30 下载到的
    "sha256": "db87077e683630c1217e0e8f9a20a9749d952ab676e881c3689187763a5de25d",
    "size": 28183147,
    "top": "qpdf-12.4.2-msvc64",
    "license": "share/doc/qpdf/manual-html/license.html",     # Apache-2.0 全文
}

# 三个 Node 库的版本：2026-11-30 核对的最新发布版，都是 MIT。技能文档按这些写
NODE_PKGS = {"docx": "9.16.2", "pptxgenjs": "4.0.1", "pdf-lib": "1.17.1"}

# 26 个 Python 库：(发行包名, 导入名)。与运行时探针用的同一份清单
# （src/doc_tools.py 的 PY_LIBS）——tests/test_docenv_scripts.py 守着两处一致，
# 所以这里不去导入 src，脚本自己零副作用
PY_LIBS = (
    ("PyMuPDF", "pymupdf"), ("numpy", "numpy"), ("pandas", "pandas"),
    ("matplotlib", "matplotlib"), ("pdfminer.six", "pdfminer"), ("pillow", "PIL"),
    ("pypdfium2", "pypdfium2"), ("lxml", "lxml"), ("pikepdf", "pikepdf"),
    ("reportlab", "reportlab"), ("python-pptx", "pptx"), ("pytz", "pytz"),
    ("pypdf", "pypdf"), ("tzdata", "tzdata"), ("python-docx", "docx"),
    ("openpyxl", "openpyxl"), ("XlsxWriter", "xlsxwriter"), ("pdfplumber", "pdfplumber"),
    ("python-dateutil", "dateutil"), ("packaging", "packaging"),
    ("defusedxml", "defusedxml"), ("pdf2image", "pdf2image"), ("et-xmlfile", "et_xmlfile"),
    ("typing_extensions", "typing_extensions"), ("deprecation", "deprecation"), ("six", "six"),
)
# 技能脚本全部写的是 import fitz（PyMuPDF 的旧别名），自检时也要能导入
PY_ALIASES = ("fitz",)


def _norm(name):
    """包名的规范写法（PEP 503）：大小写、-、_、. 的差别不算。"""
    return re.sub(r"[-_.]+", "-", name).lower()


class Fail(Exception):
    """一步做不下去。main 负责打印成一句人话。"""


def say(msg):
    print(msg, flush=True)


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass


_SLEEP = time.sleep
_REPLACE_WAIT_BUDGET = 90.0     # 刚下载完的包就位：安全软件扫它可能要几十秒
_RENAME_WAIT_BUDGET = 8.0       # 目录换位（刚解压 / 刚做好的运行时挪开、就位）：只等短暂占用


def _replace_wait(src, dst, budget=None, op=None):
    """把 src 换名到 dst（默认 os.replace；目录换位传 op=os.rename），撞上安全软件
    扫描刚写完 / 刚解压的东西时等它扫完再改名。

    Windows 上文件或目录里的文件正被别的进程打开时，改名 / 替换报 WinError 5；刚下载
    完的包、刚解压好的运行时火绒要扫一会儿。裸调一次失败就放弃的话，校验都已经通过的
    几十 MB 白下了（2026-12-03 全量测试在这一步偶发撞上：测试刚写完的 .part 正被扫）；
    目录换位同样撞过（offline_assets\\pandoc 挪不开，直接报「挪不开」）。预算内一直
    失败才把错误抛出去。"""
    fn = os.replace if op is None else op
    budget = _REPLACE_WAIT_BUDGET if budget is None else budget
    t0, delay, noted_at = time.time(), 0.2, 0.0
    while True:
        try:
            return fn(src, dst)
        except OSError:
            waited = time.time() - t0
            if waited >= budget:
                raise
            if time.time() - noted_at >= 5:
                noted_at = time.time()
                say("  改名被占用（多半是安全软件在扫描刚写好的文件），已等 %.0f 秒，继续等…"
                    % waited)
            _SLEEP(delay)
            delay = min(delay * 1.5, 2.0)


# ---------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------

def _hash(path, algo):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _run(argv, cwd=None, env=None, timeout=None, label=""):
    """跑一个外部命令。失败抛 Fail，带输出末尾几行。"""
    try:
        r = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except FileNotFoundError:
        raise Fail("找不到命令：%s" % argv[0])
    except subprocess.TimeoutExpired:
        raise Fail("%s 超时（%s 秒）" % (label or argv[0], timeout))
    if r.returncode != 0:
        tail = ((r.stderr or "") + (r.stdout or "")).strip().splitlines()[-8:]
        raise Fail("%s 失败（退出码 %s）：\n%s" % (label or argv[0], r.returncode,
                                                "\n".join(tail)))
    return (r.stdout or "").strip()


def _clean_env(extra=None):
    """给子进程的环境：不带外部的 PYTHON*，免得借来的解释器被它们带偏。"""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
    # 换成本脚本自己的：子进程打印中文（路径里有中文）时按 UTF-8 出
    env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
                "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1"})
    # pip 的落点只认命令行给的 --target：这几个环境变量会和它冲突（自审 G-14）。
    # 刻意不用 --isolated——它连 PIP_INDEX_URL / 配置文件也不认，内网靠它们指
    # 向镜像的机器会直接装不上
    for k in ("PIP_TARGET", "PIP_PREFIX", "PIP_USER"):
        env.pop(k, None)
    if extra:
        env.update(extra)
    return env


# 注意：落点一律在函数体里取模块变量，不要写成默认参数——默认参数在定义时就
# 定死了，测试把模块变量指到别处时它不会跟着走，文件会落到真实的位置上去
# （2026-11-30 写测试时真的发生过一次）。
# 单独运行本脚本、没人经环境变量传候选时用的内置国内镜像（与 src/res/mirrors.py 同源——
# 正式运行时候选由那边按设置页的镜像档位生成，设置页的「制作」与打包前那次都传）。
# qpdf 那条 2026-12-01 换成 ghproxy.net：原先的 gh-proxy.com 在用户的网络里被上网
# 行为管理设备做了 HTTPS 解密，Python 校验不过（见 src/res/mirrors.py 的说明）
_OFFICIAL_BASE = {"python": "https://www.python.org/ftp/python/",
                  "qpdf": "https://github.com/"}
_BUILTIN_MIRRORS = {"python": "https://registry.npmmirror.com/-/binary/python/",
                    "qpdf": "https://ghproxy.net/https://github.com/"}
_RETRY_WAIT = 3          # 第一轮全败后、第二轮之前的等待秒数


def _dl_err(e):
    """下载异常的人话。证书校验没过单列：多半是网络里的上网行为管理设备对这个
    域名做了 HTTPS 解密（2026-12-01 实测：SANGFOR-AC 签发的证书缺 AKI，OpenSSL 3.5
    拒绝），不是网络不通——这个源在本网络下换几次都一样。不能靠关证书校验解决。"""
    s = str(getattr(e, "reason", e) or e)
    if "CERTIFICATE_VERIFY_FAILED" in s:
        return "证书校验没过（%s）——多半是本网络的上网行为管理设备对这个域名做了" \
               "HTTPS 解密，这个源在本网络下用不了" % s[:70]
    return s[:120]


def _download_candidates(spec):
    """按顺序要试的下载地址。

    1. spec["urls_env"] 指的环境变量（分号分隔）：src/res/res_install.py 按设置页的
       镜像档位生成后传给本脚本（见 res_install.docenv_build_env），用户也可以自己设；
    2. 没设：内置的国内镜像在前、官方兜底。单独运行本脚本时没有档位上下文，按
       「一定优先国内镜像」走（2026-12-01 用户令；原来是官方在前）；镜像下到的文件
       同样要过大小与 sha256，官方恒在列兜底。"""
    cands = [u.strip() for u in (os.environ.get(spec.get("urls_env") or "") or "").split(";")
             if u.strip()]
    if cands:
        return cands
    key, base, mirror = spec.get("mirror_key"), _OFFICIAL_BASE.get(spec.get("mirror_key")), \
        _BUILTIN_MIRRORS.get(spec.get("mirror_key"))
    urls = []
    if mirror and base and spec["url"].startswith(base):
        urls.append(mirror + spec["url"][len(base):])
    urls.append(spec["url"])
    return urls


def download(spec, cache_dir=None):
    """下载到缓存目录，核对大小与 sha256。返回本地路径。

    候选地址见 _download_candidates：一个不行换下一个；一轮全败就隔几秒把所有
    地址再来一轮（境外直连时通时断——2026-11-30 实测同一个地址连续 5 次全败、
    过一会儿全通）。大小或 sha256 对不上**不换源**、直接报错：换哪个源都该是
    同一个文件。"""
    cache_dir = CACHE if cache_dir is None else cache_dir
    dst = os.path.join(cache_dir, spec["file"])
    if os.path.isfile(dst) and os.path.getsize(dst) == spec["size"] \
            and _hash(dst, "sha256") == spec["sha256"]:
        say("已缓存且校验一致：%s" % spec["file"])
        return dst
    os.makedirs(cache_dir, exist_ok=True)
    part = dst + ".part"
    import urllib.request
    urls, tried, done = _download_candidates(spec), [], False
    for rnd in (1, 2):
        for url in urls:
            say("下载 %s …" % url)
            req = urllib.request.Request(url, headers={"User-Agent": "fc-build-docenv/1"})
            try:
                with urllib.request.urlopen(req, timeout=60) as resp, open(part, "wb") as f:
                    shutil.copyfileobj(resp, f, 1 << 20)
                done = True
                break
            except BaseException as e:        # Ctrl+C 也走这里：半截的 .part 不留在缓存目录
                _rm(part)
                if not isinstance(e, Exception):
                    raise
                tried.append("%s（%s）" % (url, _dl_err(e)))
                say("没下下来：%s" % _dl_err(e))
        if done:
            break
        if rnd == 1:
            say("这些地址一轮都没下下来，隔 %d 秒再试一轮…" % _RETRY_WAIT)
            time.sleep(_RETRY_WAIT)
    if not done:
        raise Fail("下载失败：%s 的 %d 个地址都没下下来——%s。网络需要代理的话，开代理后重试"
                   % (spec["file"], len(urls), "；".join(tried)))
    size = os.path.getsize(part)
    if size != spec["size"]:
        os.remove(part)
        raise Fail("%s 的大小不对：期望 %d 字节，下到 %d 字节。上游换了文件就得同步改"
                   "本脚本里的 size 与 sha256" % (spec["file"], spec["size"], size))
    got = _hash(part, "sha256")
    if got != spec["sha256"]:
        os.remove(part)
        raise Fail("%s 的 sha256 不对（期望 %s…，实得 %s…）。文件已删，请重试；"
                   "上游换了文件就得同步改本脚本" % (spec["file"], spec["sha256"][:12], got[:12]))
    _replace_wait(part, dst)       # 刚写完的文件可能正被扫描：带上界重试，别白下
    say("校验通过：%s（%d 字节）" % (spec["file"], size))
    return dst


# ---------------------------------------------------------------------
# 第 1 步：嵌入式 Python
# ---------------------------------------------------------------------

def fix_pth(text):
    """python312._pth 的两处改法（设计 6.8.2）：启用 site，加 Lib\\site-packages。
    重复处理结果不变。"""
    lines = text.splitlines()

    def norm(ln):
        return ln.strip().lower().replace("/", "\\")

    # 先看全文有没有：只在「. 那一行后面」插的话，第二遍处理时会再插一行
    has_site_pkg = any(norm(ln) == "lib\\site-packages" for ln in lines)
    out = []
    for ln in lines:
        if ln.strip() == "#import site":
            ln = "import site"
        out.append(ln)
        if ln.strip() == "." and not has_site_pkg:
            out.append("Lib\\site-packages")
            has_site_pkg = True
    if not has_site_pkg:
        out.append("Lib\\site-packages")
    out = "\n".join(out).rstrip("\n") + "\n"
    # 自检：site 一定启用了，site-packages 一定在了，而且只出现一次
    body = [norm(x) for x in out.splitlines()]
    assert "import site" in body and body.count("lib\\site-packages") == 1, out
    return out


def _extract_zip(zip_path, dst, only=None):
    """解压 zip 到 dst。only(item) 为真才解；每个条目都不许越界。

    先把所有条目的名字检查一遍，再动手解：边查边解的话，坏条目排在后面时
    前面的已经落到盘上了。"""
    import zipfile
    bs = chr(92)
    with zipfile.ZipFile(zip_path) as z:
        picked = []
        for info in z.infolist():
            name = info.filename
            parts = name.replace(bs, "/").split("/")
            if name.startswith(("/", bs)) or ".." in parts or ":" in name:
                raise Fail("%s 里有越界的路径：%r" % (os.path.basename(zip_path), name))
            if not only or only(name):
                picked.append(info)
        for info in picked:
            z.extract(info, dst)


def step_python(stage):
    """第 1 步：解嵌入式 Python、改 ._pth、复制出入口。"""
    py = os.path.join(stage, "python")
    os.makedirs(py)
    _extract_zip(download(PY_EMBED), py)
    pth = os.path.join(py, PY_EMBED["pth"])
    with open(pth, encoding="utf-8") as f:
        text = f.read()
    with open(pth, "w", encoding="utf-8", newline="\n") as f:
        f.write(fix_pth(text))
    # 入口只有一个名字 fc-python（2026-11-30 用户裁定）：技能脚本按它找工具自带的
    # 这份 Python（设计 6.8.1）。python.exe 直接改名、不留副本——docenv\python 排在
    # PATH 最前，只要它还在，裸 python 就会落到嵌入式解释器上，劫持用户自己项目里
    # 的命令（没有 pip、不读 PYTHONPATH、脚本目录不进 sys.path）。曾经还复制过一份
    # python3.exe（上游技能文档写的是 python3），同理不要；技能文档已全部改成 fc-python。
    # pythonw.exe 也改名，别占着裸 pythonw 这个名字。
    # 改名不影响启动：解释器按同目录的 python312.dll 找 python312._pth，与 exe 叫什么
    # 无关（2026-11-30 实测：换名的副本读的就是同一份 ._pth）。
    for old, new in (("python.exe", "fc-python.exe"), ("pythonw.exe", "fc-pythonw.exe")):
        src = os.path.join(py, old)
        if os.path.isfile(src):
            _replace_wait(src, os.path.join(py, new), _RENAME_WAIT_BUDGET)   # 刚解出来的，可能正被扫
    if not os.path.isfile(os.path.join(py, "fc-python.exe")):
        raise Fail("嵌入式包里没有 python.exe，做不出 fc-python.exe")
    say("· 嵌入式 Python %s 就位（入口只有 fc-python.exe），已启用 site 与 Lib\\site-packages"
        % PY_EMBED["version"])


# ---------------------------------------------------------------------
# 第 2 步：Python 库
# ---------------------------------------------------------------------

def requirements_file():
    """优先锁定版本的那份；没有就用约束那份。返回 (路径, 是不是 lock)。"""
    lock = os.path.join(SHARED, "requirements-doc.lock.txt")
    if os.path.isfile(lock):
        return lock, True
    plain = os.path.join(SHARED, "requirements-doc.txt")
    if not os.path.isfile(plain):
        raise Fail("找不到 %s" % plain)
    return plain, False


def _version_of(exe):
    """解释器的 (主, 次) 版本和位数；起不来返回 None。-B：探测不该往借来的
    Python 里写字节码。位数要查（自审 G-14）：32 位的 pip 装不出 64 位的运行时。"""
    try:
        out = _run([exe, "-B", "-c", "import struct, sys; print('%d %d %d' % (sys.version_info[0],"
                   " sys.version_info[1], struct.calcsize('P') * 8))"],
                   env=_clean_env(), timeout=60)
    except Fail:
        return None
    m = re.search(r"(\d+) (\d+) (\d+)", out)
    return (int(m.group(1)), int(m.group(2))) if m and m.group(3) == "64" else None


def _has_pip(exe):
    try:
        _run([exe, "-B", "-m", "pip", "--version"], env=_clean_env(), timeout=60)
        return True
    except Fail:
        return False


def find_python(explicit=None):
    """找一个能跑 pip 的完整 Python。返回 (exe, (主, 次), 跳过候选的原因)。

    顺序：--python 指定的、FC_DOCENV_PYTHON、py 启动器的 3.12、PATH 里的
    python3.12、当前这个解释器。docenv 自己的入口不算（嵌入式包没有 pip）。"""
    cands = []
    if explicit:
        cands.append(explicit)
    if os.environ.get("FC_DOCENV_PYTHON"):
        cands.append(os.environ["FC_DOCENV_PYTHON"])
    launcher = shutil.which("py")
    if launcher:
        try:
            out = _run([launcher, "-3.12", "-c", "import sys; print(sys.executable)"],
                       env=_clean_env(), timeout=60)
            cands.append(out.splitlines()[-1].strip())
        except Fail:
            pass
    for name in ("python3.12", "python312"):
        p = shutil.which(name)
        if p:
            cands.append(p)
    cands.append(sys.executable)
    seen = set()
    notes = []
    for exe in cands:
        key = os.path.normcase(os.path.abspath(exe))
        if key in seen:
            continue
        seen.add(key)
        if os.path.normcase(os.path.dirname(key)) == os.path.normcase(os.path.join(TARGET, "python")):
            notes.append("跳过 %s：是 docenv 自己的入口，没有 pip" % exe)
            continue
        ver = _version_of(exe)
        if not ver:
            notes.append("跳过 %s：起不来，或者不是 64 位（docenv 是 64 位的）" % exe)
            continue
        if not _has_pip(exe):
            notes.append("跳过 %s：没有 pip" % exe)
            continue
        return exe, ver, notes
    raise Fail("找不到能跑 pip 的 64 位完整 Python。请装一个 Python 3.12（64 位），"
               "或用 --python 指定：\n" + "\n".join(notes))


def pip_argv(exe, version, target, req):
    """借来的解释器跑 pip 的命令行。target 直接给最终的 site-packages。

    --target 而不是 --prefix（自审 G-1）：借到的不是 3.12 时要加 --python-version
    这一组交叉参数，pip 只允许它们和 --target 一起用，--prefix 一上来就被拒。
    早先不用 --target 是怕它把命令行小工具装进用户目录——pip 26.2.1 上不会
    （先装进临时目录，只把库的内容搬进 target，小工具随临时目录丢弃）。
    --no-compile：字节码之后用嵌入式解释器自己编，借来的解释器编出来的字节码版本对不上。"""
    argv = [exe, "-B", "-m", "pip", "install", "--target", target,
            "--no-compile", "--only-binary=:all:", "-r", req]
    if version != (3, 12):
        # 不是 3.12：让 pip 按 3.12 的标签取预编译包
        argv += ["--python-version", "3.12", "--implementation", "cp",
                 "--abi", "cp312", "--platform", "win_amd64"]
    return argv


def dist_versions(site_packages):
    """site-packages 里每个发行包的版本：读 *.dist-info/METADATA，不靠 pip。

    包名取 METADATA 的 Name:（自审 G-2：原来从目录名里用 `-\\d+(\\.\\d+)*$` 剥
    版本号，`python_dateutil-2.9.0.post0` 这类剥不掉，发行版名字带着版本号，和
    登记的包名对不上，被误判成缺库）。Name: 读不到才退回目录名，按最后一个
    连字符剥——dist-info 的目录名里包名部分不含连字符，版本里也不含。"""
    out = {}
    for name in os.listdir(site_packages):
        if not name.endswith(".dist-info"):
            continue
        meta = os.path.join(site_packages, name, "METADATA")
        pkg, ver = "", ""
        try:
            with open(meta, encoding="utf-8") as f:
                for ln in f:
                    if ln.startswith("Name:") and not pkg:
                        pkg = _norm(ln.split(":", 1)[1].strip())
                    elif ln.startswith("Version:"):
                        ver = ln.split(":", 1)[1].strip()
                        if pkg:
                            break
        except OSError:
            pass
        if not pkg:
            pkg = _norm(name[:-len(".dist-info")].rsplit("-", 1)[0])
        out[pkg] = ver
    return out


def _source_of(env, name, default):
    """子进程环境里某个「源」变量的值，不分大小写地取（Windows 的环境变量不分
    大小写，dict(os.environ) 的键却是大写的）。"""
    for k, v in env.items():
        if k.upper() == name and v:
            return v
    return default


def step_pip(stage, py_exe, py_ver):
    """第 2 步：装 26 个库。返回 (lock 文本, {包名: 版本})。"""
    req, is_lock = requirements_file()
    site_packages = os.path.join(stage, "python", "Lib", "site-packages")
    os.makedirs(site_packages)            # pip 的 --target 把库直接装进这个目录
    env = _clean_env()
    say("· 装 Python 库（借 %s，%d.%d）%s …" % (py_exe, py_ver[0], py_ver[1],
                                             "" if is_lock else "，没有 lock，按约束解析"))
    # 实际用的是哪个源要让人看得见（2026-12-01 用户令「一定优先国内镜像」）：镜像档位
    # 经 PIP_INDEX_URL 传进来，这里没有 --isolated、也没有显式 -i，之前日志里看不出
    say("  pip 源：%s" % _source_of(env, "PIP_INDEX_URL", "pip 自己的默认配置（没有指定镜像）"))
    _run(pip_argv(py_exe, py_ver, site_packages, req), env=env,
         timeout=3600, label="pip")
    # 嵌入式解释器把字节码编好：首次运行不用现编（安装目录只读时也编不了）
    fc = os.path.join(stage, "python", "fc-python.exe")
    try:
        _run([fc, "-m", "compileall", "-q", site_packages],
             env=_clean_env({"MPLBACKEND": "Agg"}), timeout=1800, label="compileall")
    except Fail as e:
        say("  （预编译没做完，不影响使用，首次运行会现编：%s）" % str(e).splitlines()[0])
    got = dist_versions(site_packages)
    have = {_norm(k) for k in got}
    missing = [n for n, _imp in PY_LIBS if _norm(n) not in have]
    if missing:
        raise Fail("pip 装完了，但 site-packages 里没有：%s" % "、".join(missing))
    lock = "\n".join("%s==%s" % kv for kv in sorted(got.items(), key=lambda kv: kv[0].lower()))
    return lock + "\n", got


# ---------------------------------------------------------------------
# 第 3、4 步：qpdf 与 Node 库
# ---------------------------------------------------------------------

def step_qpdf(stage):
    """第 3 步：qpdf.exe、它依赖的 dll（包里自带 VC++ 运行库）、许可全文。"""
    q = os.path.join(stage, "qpdf")
    os.makedirs(q)
    top = QPDF["top"]
    # 先解到里面的 _pkg/：包里所有东西都在 <top>/ 这一层的下面
    pkg = os.path.join(q, "_pkg")
    _extract_zip(download(QPDF), pkg,
                 only=lambda n: n.startswith(top + "/bin/") or n == top + "/" + QPDF["license"])
    src = os.path.join(pkg, top)
    if not os.path.isfile(os.path.join(src, "bin", "qpdf.exe")):
        raise Fail("qpdf 包里没有 bin/qpdf.exe")
    # bin 里的东西提到 qpdf/ 根下（PATH 里只加这一个目录）
    for name in os.listdir(os.path.join(src, "bin")):
        shutil.move(os.path.join(src, "bin", name), os.path.join(q, name))
    lic = os.path.join(src, *QPDF["license"].split("/"))
    if not os.path.isfile(lic):
        # 上游换了包的布局、或者这个版本不带许可全文。随包分发必须带许可，
        # 缺了就是缺了，不能当作没事（自审 G-14：原来抛的是裸 FileNotFoundError）
        raise Fail("qpdf 包里没有许可文件 %s。随包分发必须带上它：核对新版本的包布局，"
                   "同步改本脚本的 QPDF[\"license\"]" % QPDF["license"])
    shutil.move(lic, os.path.join(q, "LICENSE.html"))
    shutil.rmtree(pkg, ignore_errors=True)      # include/、lib/、share/ 都不要
    say("· qpdf %s 就位" % QPDF["version"])


def npm_argv(prefix):
    """npm 的命令行。npm.cmd 不能直接当程序起（CreateProcess 不认 .cmd）：
    找到它旁边的 npm-cli.js，用 node 跑；找不到才退回 cmd /c。"""
    npm = shutil.which("npm")
    node = shutil.which("node")
    if not npm or not node:
        raise Fail("找不到 npm 或 node。装一份 Node.js（LTS 即可）再来")
    args = ["install", "--prefix", prefix, "--no-audit", "--no-fund", "--omit=dev",
            "--ignore-scripts"]
    cli = os.path.join(os.path.dirname(npm), "node_modules", "npm", "bin", "npm-cli.js")
    if os.path.isfile(cli):
        return [node, cli] + args
    return [os.environ.get("ComSpec", "cmd.exe"), "/d", "/c", npm] + args


def node_versions(node_modules):
    out = {}
    for name in NODE_PKGS:
        try:
            with open(os.path.join(node_modules, name, "package.json"), encoding="utf-8") as f:
                j = json.load(f)
            out[name] = {"version": j.get("version") or "", "license": j.get("license") or ""}
        except (OSError, ValueError):
            out[name] = {"version": "", "license": ""}
    return out


def step_node(stage):
    """第 4 步：三个 Node 库。"""
    with open(os.path.join(stage, "package.json"), "w", encoding="utf-8") as f:
        json.dump({"name": "fc-docenv", "version": "1.0.0", "private": True,
                   "description": "前端控制台的文档运行时。由 tools/build_docenv.py 生成，不要手改",
                   "dependencies": NODE_PKGS}, f, ensure_ascii=False, indent=2)
    env = _clean_env()
    say("· 装 Node 库（%s）…" % "、".join("%s@%s" % kv for kv in NODE_PKGS.items()))
    say("  npm 源：%s" % _source_of(env, "NPM_CONFIG_REGISTRY",
                                    "npm 自己的默认配置（没有指定镜像）"))
    _run(npm_argv(stage), env=env, cwd=stage, timeout=1800, label="npm")
    got = node_versions(os.path.join(stage, "node_modules"))
    bad = [n for n, v in got.items() if not v["version"]]
    if bad:
        raise Fail("npm 装完了，但 node_modules 里没有：%s" % "、".join(bad))
    say("· Node 库就位：%s" % "、".join("%s %s" % (n, v["version"]) for n, v in got.items()))
    return got


# ---------------------------------------------------------------------
# 第 5 步：清单与自检
# ---------------------------------------------------------------------

def probe_code(names):
    """自检时交给嵌入式解释器执行的代码：逐个导入，输出一行 JSON。
    结构与运行时探针（res_boot._DOCENV_PROBE）相同，只是把失败原因带出来。"""
    return ("import importlib, json, sys\n"
            "bad = []\n"
            "for m in %r:\n"
            "    try:\n"
            "        importlib.import_module(m)\n"
            "    except Exception as e:\n"
            "        bad.append('%%s: %%.60s' %% (m, e))\n"
            "print(json.dumps({'py': sys.version.split()[0], 'bad': bad}))\n") % (list(names),)


def probe(env_dir):
    """自检：嵌入式解释器把每个库导入一遍，qpdf 报版本，node 加载三个库。
    口径与运行时探针（res_boot.probe_docenv）一致：-E、MPLBACKEND=Agg。
    返回 {"py": 版本, "bad": [...], "qpdf": 版本或空, "node_bad": [...]}。"""
    py = os.path.join(env_dir, "python")
    fc = os.path.join(py, "fc-python.exe")
    qpdf = os.path.join(env_dir, "qpdf", "qpdf.exe")
    nm = os.path.join(env_dir, "node_modules")
    out = {"py": "", "bad": [], "qpdf": "", "node_bad": []}
    if not os.path.isfile(fc) or not os.path.isfile(qpdf) or not os.path.isdir(nm):
        out["bad"] = ["docenv 不完整：缺 fc-python.exe、qpdf.exe 或 node_modules"]
        return out
    # 入口目录里不该有裸 Python 入口（入口只留 fc-python.exe，2026-11-30 用户裁定）：
    # 工具运行时会把这种目录整个挡在 AI 会话的 PATH 外。自检判它不过，main() 才会
    # 重做，而不是「输入没变、自检通过」地跳过——那台机器上的 fc-python 永远进不了 PATH
    for _n in ("python.exe", "python3.exe", "pythonw.exe"):
        if os.path.lexists(os.path.join(py, _n)):      # 同名目录也算：与发布守卫、运行时探针同一判据
            out["bad"] = ["入口目录里有多余的 %s（旧版制作脚本留下的），要重做" % _n]
            return out
    code = probe_code([imp for _n, imp in PY_LIBS] + list(PY_ALIASES))
    env = _clean_env({"MPLBACKEND": "Agg"})
    try:
        # -B：自检只读（--check 承诺不写盘），没预编译到的库也不在这里写字节码
        r = subprocess.run([fc, "-E", "-B", "-c", code], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env, timeout=600)
    except subprocess.TimeoutExpired:
        out["bad"] = ["导入超时（10 分钟）"]
        return out
    if r.returncode != 0:
        out["bad"] = ["fc-python 异常退出：%s" % ((r.stderr or "").strip().splitlines() or [""])[-1][:80]]
        return out
    try:
        j = json.loads((r.stdout or "").strip().splitlines()[-1])
    except ValueError:
        out["bad"] = ["探针输出无法解析"]
        return out
    out["py"] = j.get("py") or ""
    out["bad"] = j.get("bad") or []
    try:
        out["qpdf"] = (_run([qpdf, "--version"], env=env, timeout=60) or "").splitlines()[0]
    except Fail as e:
        out["bad"].append("qpdf：" + str(e).splitlines()[0])
    node = shutil.which("node")
    if node:
        try:
            _run([node, "-e", "for (const n of %r) require(n)" % (list(NODE_PKGS),)],
                 env=_clean_env({"NODE_PATH": nm}), timeout=120, label="node")
        except Fail:
            out["node_bad"] = list(NODE_PKGS)
    else:
        out["node_bad"] = list(NODE_PKGS)
    return out


def write_manifest(stage, inputs, pip, node, result):
    mf = {
        MARK: STAMP,
        "made_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "maker": "tools/build_docenv.py",
        "inputs": inputs,
        "python": {"version": PY_EMBED["version"], "url": PY_EMBED["url"],
                   "sha256": PY_EMBED["sha256"],
                   "entries": ["fc-python.exe", "fc-pythonw.exe"]},
        "qpdf": {"version": QPDF["version"], "url": QPDF["url"], "sha256": QPDF["sha256"],
                 "license": "Apache-2.0（qpdf/LICENSE.html）"},
        "node": node,
        "pip": pip,
        "probe": result,
    }
    with open(os.path.join(stage, "MANIFEST.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(mf, f, ensure_ascii=False, indent=2)


def read_manifest(path):
    """读 docenv 的清单。不是本脚本生成的返回 None。"""
    try:
        with open(os.path.join(path, "MANIFEST.json"), encoding="utf-8") as f:
            j = json.load(f)
    except (OSError, ValueError):
        return None
    return j if isinstance(j, dict) and j.get(MARK) else None


# ---------------------------------------------------------------------
# 换到正式位置
# ---------------------------------------------------------------------

def assert_replaceable(target=None):
    """只替换「工程根下名叫 docenv、且是本脚本生成的」那个目录。

    防的是路径被指到别处（连接点、符号链接）或者把用户自己的目录删了。"""
    target = TARGET if target is None else target
    if os.path.basename(target) != "docenv":
        raise Fail("拒绝：目标不叫 docenv（%s）" % target)
    if os.path.normcase(os.path.dirname(os.path.abspath(target))) != os.path.normcase(ROOT):
        raise Fail("拒绝：目标不在工程根下（%s）" % target)
    if not os.path.lexists(target):
        return True
    real = os.path.realpath(target)
    want = os.path.join(os.path.realpath(ROOT), "docenv")
    if os.path.normcase(real) != os.path.normcase(want):
        raise Fail("拒绝：%s 指向别的位置（%s），不是普通目录" % (target, real))
    st = os.lstat(target)
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
        raise Fail("拒绝：%s 是链接或连接点" % target)
    if not os.path.isdir(target):
        raise Fail("拒绝：%s 不是目录" % target)
    if read_manifest(target) is None:
        raise Fail("拒绝：docenv/ 里没有本脚本写的来历标记（MANIFEST.json 的 %s）。"
                   "它不是 tools/build_docenv.py 生成的——请先确认里面是什么，"
                   "手动移走再重做" % MARK)
    return True


def replace(stage, target=None):
    """把做好的暂存目录换到正式位置：旧的先改名，新的就位，再删旧的。
    新的就位失败就把旧的搬回去。

    三种收场（自审 G-4：原先「旧的挪开」那一步在 try 之外，失败是裸 OSError；
    回滚再失败时异常会盖掉原因；而 main 的 finally 还会把刚做好的暂存删掉）：
      · 旧的挪不开（正被占用）：一切未变，抛 Fail；
      · 新的就不了位、旧的搬回去了：原来的没动，抛 Fail，暂存照常清；
      · 新的就不了位、旧的也搬不回来：旧运行时留在 .old-*，刚做好的暂存是
        唯一完整的另一份——异常上标 keep_stage，main 不删它，两边路径都告诉用户。"""
    target = TARGET if target is None else target
    assert_replaceable(target)
    old = target + ".old-%d" % os.getpid()
    had_old = os.path.lexists(target)
    # 三处换名都走 _replace_wait：刚做好的暂存目录、正被扫描的旧目录都可能被安全
    # 软件短暂占用（裸调一次失败就落到下面的收场，等一等就能过）。等满预算还失败
    # 才收场——三种收场的语义不变。
    try:
        if had_old:
            _replace_wait(target, old, _RENAME_WAIT_BUDGET, op=os.rename)
    except OSError as e:
        raise Fail("原来的 docenv 挪不开（%s）：多半正被占用。关掉前端控制台再试；"
                   "什么都没变" % e)
    try:
        _replace_wait(stage, target, _RENAME_WAIT_BUDGET, op=os.rename)
    except OSError as e:
        try:
            if had_old:
                _replace_wait(old, target, _RENAME_WAIT_BUDGET, op=os.rename)
        except OSError as e2:
            err = Fail("新的运行时就不了位（%s），原来的也搬不回来（%s）。\n"
                       "  原来的运行时留在 %s\n  新做的留在 %s\n"
                       "关掉占用它们的程序后，把 %s 改名成 %s 就恢复了"
                       % (e, e2, old, stage, old, target))
            err.keep_stage = True
            raise err from None
        raise Fail("新的运行时就不了位（%s）。原来的没动" % e)
    if had_old:
        shutil.rmtree(old, ignore_errors=True)


def leftovers(target=None):
    """上次中断留下的 docenv.old-* / docenv.new-*（里面是完整或半截的旧运行时）。"""
    target = TARGET if target is None else target
    import glob
    return sorted(glob.glob(target + ".old-*") + glob.glob(target + ".new-*"))


def current_inputs(req_sha):
    # py_libs 也要算进输入（自审 G-11）：清单里加减一个库，docenv 必须重做；
    # 而用户照说明把生成的 lock 复制进 skills/_shared/ 时 requirements_sha256 会变，
    # 那不该触发全量重做——两者分开记，才分得清是哪种变化
    return {"stamp": STAMP, "python_sha256": PY_EMBED["sha256"], "qpdf_sha256": QPDF["sha256"],
            "node": NODE_PKGS, "requirements_sha256": req_sha,
            "py_libs": [list(x) for x in PY_LIBS] + [[a, a] for a in PY_ALIASES]}


def up_to_date(manifest, req_sha):
    return bool(manifest) and manifest.get("inputs") == current_inputs(req_sha)


# ---------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------

def build(stage, py_exe, py_ver):
    os.makedirs(stage)
    step_python(stage)
    lock_text, pip = step_pip(stage, py_exe, py_ver)
    step_qpdf(stage)
    node = step_node(stage)
    say("· 自检 …")
    result = probe(stage)
    if result["bad"] or result["node_bad"]:
        raise Fail("自检没过：\n  Python：%s\n  Node：%s" % (
            "、".join(result["bad"]) or "正常", "、".join(result["node_bad"]) or "正常"))
    req, is_lock = requirements_file()
    write_manifest(stage, current_inputs(_hash(req, "sha256")), pip, node, result)
    with open(os.path.join(stage, "requirements-doc.lock.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(lock_text)
    say("· 自检通过：Python %s，%d 个库都能导入；qpdf %s；Node 库 %s" % (
        result["py"], len(PY_LIBS), result["qpdf"] or "?",
        "、".join("%s %s" % (n, v["version"]) for n, v in node.items())))
    if not is_lock:
        say("  这次没有锁定文件，库的版本是 pip 当时解析出来的。docenv/requirements-doc.lock.txt\n"
            "  已经生成：把它复制成 skills/_shared/requirements-doc.lock.txt 入库，之后重做就能\n"
            "  精确复现这一版。")
    return result


def check(target=None):
    """只自检现有的 docenv。通过返回 True。"""
    target = TARGET if target is None else target
    mf = read_manifest(target)
    if mf is None:
        say("docenv 没做好，或者不是本脚本生成的：%s" % target)
        return False
    say("docenv 做于 %s（制作方式 %s）" % (mf.get("made_at"), mf.get(MARK)))
    result = probe(target)
    ok = not result["bad"] and not result["node_bad"]
    say("Python %s：%s" % (result["py"] or "?", "、".join(result["bad"]) or "库都能导入"))
    say("qpdf：%s" % (result["qpdf"] or "跑不起来"))
    say("Node 库：%s" % ("、".join(result["node_bad"]) or "都能加载"))
    return ok


def plan(py_exe, py_ver, req, is_lock):
    """--dry-run 打印的东西。"""
    if not os.path.lexists(TARGET):
        now = "还没有 docenv"
    else:
        now = ("是本脚本生成的（制作方式 %s）" % read_manifest(TARGET).get(MARK)
               if read_manifest(TARGET) else "存在，但不是本脚本生成的——重做前需要手动移走")
    return "\n".join([
        "目标目录：%s" % TARGET,
        "现在：%s" % now,
        "下载缓存：%s" % CACHE,
        "Python %s：%s" % (PY_EMBED["version"], PY_EMBED["url"]),
        "qpdf %s：%s" % (QPDF["version"], QPDF["url"]),
        "Node 库：%s" % "、".join("%s@%s" % kv for kv in NODE_PKGS.items()),
        "依赖清单：%s%s" % (req, "（锁定版本）" if is_lock else "（没有 lock，按约束解析）"),
        "借来的解释器：%s（%d.%d%s）" % (py_exe, py_ver[0], py_ver[1],
                                    "" if py_ver == (3, 12) else "，不是 3.12：pip 按 3.12 的标签取包"),
        "pip：%s" % " ".join(pip_argv(py_exe, py_ver, "<暂存>/python/Lib/site-packages", req)),
        "npm：%s" % " ".join(npm_argv("<暂存>")),
        "自检要导入的模块：%d 个" % (len(PY_LIBS) + len(PY_ALIASES)),
    ])


def in_test_identity():
    return bool(os.environ.get("FC_TEST_CHILD") or os.environ.get("FC_STATE_DIR"))


def main(argv=None):
    ap = argparse.ArgumentParser(description="制作文档运行时 docenv/（由用户本人执行）")
    ap.add_argument("--force", action="store_true", help="已经做好也重做")
    ap.add_argument("--check", action="store_true", help="只自检现有的 docenv，不写盘")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划")
    ap.add_argument("--python", help="借来的完整 Python（能跑 pip 的）")
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    try:
        if a.check:
            return 0 if check() else 1
        req, is_lock = requirements_file()
        if a.dry_run:
            py_exe, py_ver, notes = find_python(a.python)
            for n in notes:
                say("  " + n)
            say(plan(py_exe, py_ver, req, is_lock))
            return 0
        if in_test_identity():
            raise Fail("测试身份下不能制作 docenv（它会真的联网下载、跑 pip 和 npm）。"
                       "请在普通的命令行里运行，不要设 FC_TEST_CHILD / FC_STATE_DIR")
        mf = read_manifest(TARGET)
        redo_for_check = False       # 这次是因为「输入没变、自检却不过」才重做的
        if mf and not a.force and up_to_date(mf, _hash(req, "sha256")):
            say("docenv 已经做好，输入没变（做于 %s）。" % mf.get("made_at"))
            if check():
                return 0
            # 输入没变、自检却不过（文件被安全软件隔离、磁盘上坏了一块）：它就是坏的，
            # 重做一遍才是幂等（2026-12-01 评审更正——原先直接返回 1，要人加 --force）
            say("输入没变，但自检没过——重做一遍")
            redo_for_check = True
        elif mf:
            # 带 --force 或输入变了才提示一句（没做过的时候 read_manifest 是 None，不说这句）
            if up_to_date(mf, _hash(req, "sha256")):
                say("制作输入没变，但带了 --force：重做")
            else:
                say("docenv 已经过期（制作输入变了%s），重做" % ("，且带了 --force" if a.force else ""))
        # 用户自己的 docenv/（没有本脚本的来历标记）在这里就拒绝（自审 G-4：原来
        # 要等下载、pip、npm 全做完才在 replace 里拒绝，白跑十几分钟几百 MB）
        assert_replaceable()
        py_exe, py_ver, notes = find_python(a.python)
        for n in notes:
            say("  " + n)
        if py_ver != (3, 12):
            say("注意：借到的不是 3.12（%d.%d）。pip 会按 3.12 的标签取预编译包，"
                "技能运行用的是嵌入式的 3.12，结果一样；想要更稳就装一个 3.12 再跑"
                % py_ver)
        stage = TARGET + ".new-%d" % os.getpid()
        shutil.rmtree(stage, ignore_errors=True)
        keep = False
        try:
            build(stage, py_exe, py_ver)
            try:
                replace(stage)
            except Fail as e:
                keep = bool(getattr(e, "keep_stage", False))
                raise
        finally:
            # 回滚失败时暂存是一份完整可用的运行时，留着（见 replace 的说明）
            if not keep:
                shutil.rmtree(stage, ignore_errors=True)
        say("完成：%s" % TARGET)
        for p in leftovers():
            say("上次中断留下的 %s 可以手动删除" % p)
        if redo_for_check and not check():
            # 因为自检不过才重做的，做完再验一次。仍然不过，多半是安全软件在隔离刚落位
            # 的文件（2026-12-01 对抗审）：那样每回打包都先白跑十几分钟、最后还是出不了
            # 包，却没有一句提示往那边查。独立退出码，让调用方与「没做成」区分开
            say("")
            say("重做完了，自检仍然不过（退出码 3）。多半是安全软件在隔离刚落位的文件：")
            say("  请把工程目录（含 docenv 目录）加入安全软件的排除项，再重跑一次。")
            return 3
        return 0
    except Fail as e:
        say("没做成：" + str(e))
        return 1
    except KeyboardInterrupt:
        say("已中断。原来的 docenv 没动。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
