# -*- coding: utf-8 -*-
"""把 Node.js / npm 的免安装包下载、解好到工程根 runtime/node/——随安装包自带的运行时。

打包时 build.py 会自动调它。它会联网下载三十几 MB——能不能由 AI 执行、要满足
什么安全前提，见 AGENTS.md 权限铁律。

用户令（2026-12-05）：安装包里只自带 Node.js / npm，其余资源首启自动下载；所有资源
尽可能装进工具目录。这个目录进包后是 _internal\\runtime\\node\\（打包规格与 docenv
同一套收集方式），运行时由 src/res/res_runtime.py 前置进 PATH。

用法：
  py tools/fetch_runtime.py            备好 runtime/node（已经好且版本一致就跳过）
  py tools/fetch_runtime.py --check    只核对，不下载不写盘：好了退出 0，没好退出 1
  py tools/fetch_runtime.py --force    已经解好的也重做
  py tools/fetch_runtime.py --dry-run  只打印计划

做什么：
  1. 取包：offline_assets/install/ 里已经有校验一致的同一个包就不下载；否则按设置页的
     镜像档位逐个候选下载（国内镜像在前、官方兜底），下到 offline_assets/install/
  2. 核对大小与 sha256——规格与在线安装是同一份（src/res/catalog.py）
  3. 解到旁边的 runtime/node.new-<进程号>/，按 node.exe 在哪定位根目录（不靠猜包里的
     顶层目录名），验过 node.exe 与 npm.cmd 都在、node --version 与清单的版本一致，
     才换到正式位置；换不上把旧的搬回去
  4. 在 runtime/.node_meta.json 里记一笔（版本、校验值、来源、时间）

任何一步失败即停，退出码非 0。测试身份下（设了 FC_TEST_CHILD / FC_STATE_DIR）只允许
--check：测试不该联网，也不该往工程里写几十 MB。
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
KIND = "node"


class Fail(Exception):
    pass


def say(msg):
    print(msg, flush=True)


def in_test_identity():
    return bool(os.environ.get("FC_TEST_CHILD") or os.environ.get("FC_STATE_DIR"))


def _replace_retry(src, dst, budget=30.0, op=None):
    """改名 / 换位，撞上安全软件扫描刚落盘的文件时等它扫完（与 app_state.replace_retry
    同义；本脚本不引用 app_state——导入它有启动期逻辑）。op 默认 os.replace；回滚搬回
    旧版本时传 os.rename——正式位置若被占了就得失败，不能盖上去。预算用尽才把错误抛出去。"""
    op = op or os.replace
    delay, t0 = 0.2, time.time()
    while True:
        try:
            op(src, dst)
            return
        except OSError:
            if time.time() - t0 >= budget:
                raise
            time.sleep(delay)
            delay = min(delay * 1.5, 2.0)


# ---------------------------------------------------------------- 规格（惰性取自依赖清单）

def spec():
    """Node 这一项在依赖清单里的那条（src/res/catalog.py）。清单是纯常量模块，导入它
    不碰 app_state。"""
    from src.res import catalog
    it = catalog.get(KIND)
    if not it or not it.get("file"):
        raise Fail("依赖清单 src/res/catalog.py 里没有 %s 的下载规格" % KIND)
    return it


def urls(it):
    """下载候选（有序）。mirrors 的档位要读 config（app_state），所以也是惰性导入；
    读不到档位时它自己回 auto。"""
    from src.res import mirrors
    return mirrors.catalog_urls(it["channel"], it["rel"])


def _hash(path, alg):
    h = hashlib.new(alg)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- 可替换的动作（测试里换掉）

def _download(urls_, dst):
    """逐个候选下载到 .part，下完核对 Content-Length；成功的地址返回。全都不行时把
    每个源的失败原因都列出来，别只说「请重试」。"""
    tried = []
    for i, u in enumerate(urls_):
        say("  源 %d/%d：%s" % (i + 1, len(urls_), u))
        part = dst + ".part"
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                got = 0
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    if got % (5 << 20) < (1 << 20):
                        say("    已下载 %.1f / %.1f MB" % (got / 1048576.0, total / 1048576.0))
            if total and got != total:
                raise OSError("下载不完整（%d / %d 字节）" % (got, total))
            _replace_retry(part, dst, 10.0)
            return u
        except Exception as e:
            tried.append("%s（%s: %s）" % (u, type(e).__name__, str(e)[:120]))
            say("  这个源没下下来：%s" % tried[-1])
            try:
                os.remove(part)
            except OSError:
                pass
    raise Fail("下载失败：%d 个源都没下下来，各源的原因：%s——联网后重跑即可"
               % (len(urls_), "；".join(tried)))


def _version_of(node_exe):
    r = subprocess.run([node_exe, "--version"], capture_output=True, text=True,
                       timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return (r.stdout or "").strip()


# ---------------------------------------------------------------- 编排

def _verify(path, it):
    alg, want = (("sha256", it["sha256"]) if it.get("sha256") else ("sha512", it["sha512"]))
    size = os.path.getsize(path) if os.path.isfile(path) else 0
    if size < int(it.get("size") or 0):
        raise Fail("%s 大小不对（%d 字节，应为 %s）——不是完整的包" % (it["file"], size, it["size"]))
    got = _hash(path, alg)
    if got != want.lower():
        raise Fail("%s 的%s 对不上（期望 %s…，实得 %s…）——上游换了东西，或被改动过"
                   % (it["file"], alg, want[:12], got[:12]))


def _ready(node_dir, it, version_of):
    """这个目录是不是一份可用的、版本与清单一致的 Node。返回 (可用否, 说明)。"""
    node = os.path.join(node_dir, "node.exe")
    if not (os.path.isfile(node) and os.path.isfile(os.path.join(node_dir, "npm.cmd"))):
        return False, "缺 node.exe 或 npm.cmd"
    try:
        v = version_of(node)
    except Exception as e:
        return False, "node --version 跑不起来（%s）" % e
    want = "v" + it["version"]
    if v != want:
        return False, "版本是 %s，清单要 %s" % (v or "(没有输出)", want)
    return True, v


def _sweep(runtime, node_dir):
    """清上次中断留下的 node.new-* / node.old-*。.old-* 而正式位置空着：那里面是用户
    唯一还能用的旧版本，先搬回去。"""
    if not os.path.isdir(runtime):
        return
    for name in sorted(os.listdir(runtime)):
        p = os.path.join(runtime, name)
        if name.startswith("node.new-"):
            shutil.rmtree(p, ignore_errors=True)
        elif name.startswith("node.old-"):
            if not os.path.isdir(node_dir):
                try:
                    _replace_retry(p, node_dir)
                    say("· 上次中断了，先把原来的 Node 放回 " + node_dir)
                except OSError:
                    say("· 上次中断了，原来的 Node 没能放回（可能正被占用），还在 " + p)
            else:
                shutil.rmtree(p, ignore_errors=True)


def ensure(runtime, *, force=False, dry_run=False, check=False, downloader=None,
           version_of=None, it=None):
    """把 runtime/node 备好。返回 (退出码, 说明)。

    runtime    : runtime 目录的绝对路径（工程根下那个）
    downloader : (候选地址列表, 目标文件) -> 来源地址；默认真下载
    version_of : node.exe 的绝对路径 -> 版本串；默认真跑一次 node --version
    """
    downloader = downloader or _download
    version_of = version_of or _version_of
    it = it or spec()
    node_dir = os.path.join(runtime, KIND)
    ok, why = _ready(node_dir, it, version_of) if os.path.isdir(node_dir) else (False, "还没有")
    if check:
        say("runtime/node：%s" % ("已就绪（%s）" % why if ok else "没就绪——" + why))
        return (0 if ok else 1), why
    if ok and not force:
        say("runtime/node 已就绪（%s），跳过（--force 可重做）" % why)
        return 0, why
    if dry_run:
        say("计划：下载 %s（约 %.0f MB）→ 核对 sha256 → 解压到 %s"
            % (it["file"], int(it.get("size") or 0) / 1048576.0, node_dir))
        for u in urls(it):
            say("  候选：" + u)
        return 0, "dry-run"

    os.makedirs(runtime, exist_ok=True)
    install = os.path.join(ROOT, "offline_assets", "install")
    dst = os.path.join(install, it["file"])
    src = ""
    if os.path.isfile(dst):
        try:
            _verify(dst, it)
            src = "offline_assets/install/" + it["file"]
            say("· offline_assets/install 里已有校验一致的 %s，不用下载" % it["file"])
        except Fail as e:
            say("· " + str(e) + "，重新下载")
    if not src:
        os.makedirs(install, exist_ok=True)
        for p in (dst, dst + ".part"):
            if os.path.isfile(p):
                os.remove(p)
        src = downloader(urls(it), dst)
    _verify(dst, it)

    _sweep(runtime, node_dir)
    tmp = os.path.join(runtime, "node.new-%d" % os.getpid())
    shutil.rmtree(tmp, ignore_errors=True)
    old = os.path.join(runtime, "node.old-%d" % os.getpid())
    shutil.rmtree(old, ignore_errors=True)
    try:
        say("解压 %s …" % it["file"])
        with zipfile.ZipFile(dst) as z:
            z.extractall(tmp)
        root = _locate_root(tmp)
        ok, why = _ready(root, it, version_of)
        if not ok:
            raise Fail("解出来的 Node 不可用：%s——包的版本与依赖清单对不上，改 catalog 里的那一条" % why)
        if root != node_dir:
            if os.path.isdir(node_dir):
                # 先把旧的改名让位，而不是删：换不上还能搬回去
                _replace_retry(node_dir, old, 8.0)
            try:
                _replace_retry(root, node_dir)
            except OSError:
                if os.path.isdir(old) and not os.path.exists(node_dir):
                    _replace_retry(old, node_dir, 8.0, op=os.rename)   # 正式位置被占了就得失败，不盖上去
                raise
        say("✓ Node %s 已备好：%s" % (why, node_dir))
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(old, ignore_errors=True)
    with open(os.path.join(runtime, ".node_meta.json"), "w", encoding="utf-8") as f:
        json.dump({"kind": KIND, "version": it["version"], "sha256": it.get("sha256"),
                   "sha512": it.get("sha512"), "size": it.get("size"), "source": src,
                   "at": time.strftime("%Y-%m-%d %H:%M:%S")}, f, ensure_ascii=False, indent=1)
    return 0, why


def _locate_root(tmp):
    """解压树里 node.exe 所在的那一层就是根（官方包有一个顶层目录；别的布局也能认）。"""
    hits = []
    for r, _ds, fs in os.walk(tmp):
        if "node.exe" in fs:
            hits.append(r)
    if not hits:
        raise Fail("解出来找不到 node.exe——包的版本不认识")
    return min(hits, key=len)


def main(argv=None):
    ap = argparse.ArgumentParser(description="备好随安装包自带的 Node.js / npm（runtime/node）")
    ap.add_argument("--check", action="store_true", help="只核对，不下载不写盘")
    ap.add_argument("--force", action="store_true", help="已经解好的也重做")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划")
    a = ap.parse_args(argv)
    runtime = os.path.join(ROOT, "runtime")
    try:
        if not a.check and in_test_identity():
            say("[Node 运行时] 检测到测试身份（设了 FC_TEST_CHILD 或 FC_STATE_DIR）：不下载、不写盘。"
                "自己的终端里正式打包请先清掉这两个环境变量")
            return 3
        rc, _why = ensure(runtime, force=a.force, dry_run=a.dry_run, check=a.check)
        return rc
    except Fail as e:
        say("✗ " + str(e))
        return 2
    except Exception as e:
        say("✗ 备好 Node 运行时失败（%s: %s）" % (type(e).__name__, e))
        return 2


if __name__ == "__main__":
    sys.exit(main())
