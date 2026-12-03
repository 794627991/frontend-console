# -*- coding: utf-8 -*-
"""把文档工具的三项（Pandoc、Poppler、LibreOffice）下载并解好到 offline_assets/。

**由用户本人执行。实施 AI 只写不跑**——它会联网下载几百 MB 到 1 GB 多
（AGENTS.md 权限铁律：不执行安装链）。

用法：
  py tools/fetch_doc_tools.py                    三项都做
  py tools/fetch_doc_tools.py pandoc poppler     只做这几项
  py tools/fetch_doc_tools.py --check            只核对现有的，不下载不写盘
  py tools/fetch_doc_tools.py --force            已经解好的也重做
  py tools/fetch_doc_tools.py --dry-run          只打印计划
  py tools/fetch_doc_tools.py --print-hashes     打印三项的 sha256 与回填位置

Poppler 与 LibreOffice 的官方发布页没有给校验值（2026-11-30 用户裁定）：第一次
下载成功后，脚本会把实际算出的 sha256 打出来，由发布者核对来源后回填到
src/res/res_install.py 的 ONLINE_DOC；回填之后每次下载都强制比对。

做什么（每项）：
  1. 下载安装包到 offline_assets/install/<包名>（已经下过且校验一致就不再下载）
  2. 核对大小与 sha256（规格与在线安装是同一份：src/res/res_install.py 的 ONLINE_DOC）
  3. 解开、摆成 offline_assets/<kind>/ 目录树——离线安装器与打包脚本认的就是
     这个布局（目录下直接是入口文件：pandoc.exe、library/bin/pdftoppm.exe、
     program/soffice.exe）。解包用安装器自己的 unpack_doc_tool，按入口文件定位
     根目录，不靠猜包里的顶层目录名
  4. 在 offline_assets/.doc_tools.json 里记一笔

任何一步失败即停。解好一项先放在旁边的 <kind>.new-<进程号>/，验过入口文件才
换到正式位置；换不上就把旧的搬回去。

做完之后刷新离线资源清单（python src/build.py --offline --manifest），
那个也是用户本人跑。
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
ASSETS = os.path.join(ROOT, "offline_assets")
STATE = os.path.join(ASSETS, ".doc_tools.json")     # 三项的完成记录（不入库）


class Fail(Exception):
    pass


def say(msg):
    print(msg, flush=True)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _count_files(d):
    return sum(len(fs) for _r, _ds, fs in os.walk(d))


def spec_of(kind):
    """这一项的规格与入口。只有安装器认识的三项。

    规格的唯一来源是 src/res/res_install.py 的 ONLINE_DOC——离线包、在线安装、
    这里的下载用的是同一个包、同一组校验值。导入它会走 app_state 的启动期
    逻辑，所以放到现在才导入：--help 之类的只读路径碰不到它。"""
    from src.res import res_install as ri
    if kind not in ri._DOC_TOOLS:
        raise Fail("不认识的一项：%s（只有 %s）" % (kind, "、".join(ri._DOC_TOOLS)))
    return ri, ri.ONLINE_DOC[kind], ri._DOC_TOOLS[kind][0]


def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            j = json.load(f)
        return j if isinstance(j, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state):
    with open(STATE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def fetch_archive(kind, dry=False):
    """下载（或复用）安装包，核对大小、字节数与 sha256。返回 (本地路径, 实际算出的 sha256)。

    已经下过、大小够、（登记了就）sha256 对得上，才不再下载。
    下载先落到 .part：字节数与 Content-Length 一致、大小够、校验值对得上，才
    改成正式文件名。原来直接写正式文件名，下次只看「存在且不小于 min_size」
    ——中断留下的半截会被当成好包，之后怎么重试都解不开（2026-11-30 自审 G-5）。"""
    from src.res import res_install as ri
    spec = ri.ONLINE_DOC[kind]
    want = (spec.get("sha256") or "").lower()
    dst = os.path.join(ASSETS, "install", spec["file"])
    part = dst + ".part"
    done = dst + ".ok"          # 下载完成标记，里面是当时算出的 sha256
    if os.path.isfile(dst):
        got = _sha256(dst)
        whole = os.path.getsize(dst) >= spec["min_size"]
        if whole and not want:
            # 官方没给校验值：认下载完成标记。来历不明的文件不算——它可能是旧版本
            # 直接写正式文件名时中断留下的半截，大小过了下限也一样
            try:
                with open(done, encoding="utf-8") as f:
                    whole = f.read().strip() == got
            except OSError:
                whole = False
        if whole and (not want or got == want):
            say("· %s 已下载且对得上：%s" % (kind, dst))
            return dst, got
        say("· %s 已有的文件不完整或与校验值不符，重新下载" % kind)
        try:
            os.remove(dst)
        except OSError as e:
            raise Fail("%s 删不掉（%s）：它正被别的程序占用，关掉后重试" % (dst, e))
        _rm(done)                  # 完成标记指着的是刚删掉的那个文件
    if dry:
        say("· %s 需要下载：%s" % (kind, spec["url"]))
        return dst, ""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    say("· 下载 %s" % kind)
    try:
        # 与在线安装同一套：候选地址逐个试（按设置页的镜像档位排，官方恒在列兜底），
        # 边下边报进度，下完核对字节数
        ri._download_from_sources(ri.doc_online_urls(kind), part, kind, None, say)
        size = os.path.getsize(part)
        if size < spec["min_size"]:
            raise Fail("%s 的安装包太小（%d 字节，不足 %d）：下载中断或被劫持，请重试"
                       % (kind, size, spec["min_size"]))
        got = _sha256(part)
        if want and got != want:
            raise Fail("%s 的 sha256 不对（期望 %s…，实得 %s…）。上游换了文件就得同步改 "
                       "src/res/res_install.py 的 ONLINE_DOC" % (kind, want[:12], got[:12]))
        with open(done + ".tmp", "w", encoding="utf-8") as f:
            f.write(got)
        # 刚下载完的包就位：安全软件可能正扫它，带上界等待（同 build_docenv.download）
        ri._rename_wait(part, dst, ri._RENAME_WAIT_NEW, say)      # 到这里才算一份完整的包
        ri._rename_wait(done + ".tmp", done, ri._RENAME_WAIT_OLD)
    except (Fail, KeyboardInterrupt, SystemExit):
        _rm(part)
        _rm(done + ".tmp")
        raise
    except Exception as e:              # 网络层的各种异常、下载器的 InstallError
        _rm(part)                       # 没下完、没校验过的不改成正式文件名
        _rm(done + ".tmp")
        raise Fail("下载失败或没下完（%s）——请检查网络后重试" % e)
    _say_hash(kind, size, got, want)
    return dst, got


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass


def _say_hash(kind, size, got, want):
    """下载校验的结果；没登记校验值的，把回填要用的那一行打出来（用户裁定 D-10）。"""
    if want:
        say("· %s 校验通过（%d 字节）" % (kind, size))
        return
    say("· %s 下载完成（%d 字节）。官方没有给校验值，这一次没有比对来源。"
        % (kind, size))
    for line in _backfill_lines(kind, got):
        say("  " + line)


def _backfill_lines(kind, got):
    """没登记校验值时给用户的回填提示：先说填到哪，再给可以照抄的那一行。"""
    return ['核对来源无误后，把这一行填进 src/res/res_install.py 的 ONLINE_DOC["%s"]：'
            % kind,
            '    "sha256": "%s",' % got]


def print_hashes(kinds):
    """打印三项的 sha256：已登记的照抄，没登记的给完成记录里实际算出的那个。"""
    from src.res import res_install as ri
    state = load_state()
    for kind in kinds:
        spec = ri.ONLINE_DOC[kind]
        want = (spec.get("sha256") or "").lower()
        rec = state.get(kind)
        got = str(rec.get("sha256") or "") if isinstance(rec, dict) else ""
        if want:
            say("%-11s 已登记 sha256=%s" % (kind, want))
        elif got:
            say("%-11s 还没登记；上次下载（%s）实际算出：" % (kind, spec["file"]))
            for line in _backfill_lines(kind, got):
                say("  " + line)
        else:
            say("%-11s 还没登记，也还没下载过：跑一次 py tools/fetch_doc_tools.py %s"
                % (kind, kind))
    return 0


def assert_ours(kind, dst):
    """offline_assets/<kind>/ 已存在时，确认它是这个脚本放的（有完成记录）。

    那是用户自己的目录：手工放进去的一棵树，不能因为名字对得上就被换掉。"""
    if os.path.isdir(dst) and not isinstance(load_state().get(kind), dict):
        raise Fail("offline_assets/%s/ 已经存在，但不是这个脚本放的（没有完成记录）。"
                   "请先把它移走或改名，再跑本脚本" % kind)


# 目录换位撞上安全软件扫描（刚解压的树、刚写完的文件）时最多等这么久（秒）。
# 2026-12-03 全量测试在「旧的挪开」那一步撞过一次：裸调 os.rename 直接报
# WinError 5，换不上还把刚下好校验过的树当没就位的清掉。
_PLACE_WAIT = 8.0


def place(kind, tree_root):
    """把解出来的一棵目录树换到 offline_assets/<kind>/。

    先放到旁边的 <kind>.new-<进程号>/ 并验入口文件，再换到正式位置；换不上就
    把旧的搬回去——任何一步失败都不留半截目录，也不弄丢能用的旧副本。
    现有的目录先确认是这个脚本放的（assert_ours），用户的目录不动。
    三步换名都走 _rename_wait（撞上扫描时等），收场语义不变。"""
    _ri, _spec, entry = spec_of(kind)
    stage = os.path.join(ASSETS, "%s.new-%d" % (kind, os.getpid()))
    old = os.path.join(ASSETS, "%s.old-%d" % (kind, os.getpid()))
    dst = os.path.join(ASSETS, kind)
    os.makedirs(ASSETS, exist_ok=True)
    shutil.rmtree(stage, ignore_errors=True)
    shutil.rmtree(old, ignore_errors=True)
    assert_ours(kind, dst)
    try:
        # 解包用的临时目录随后整个删掉，先挪出来（move：与来源不在同一卷时也能挪）
        _ri._rename_wait(tree_root, stage, _PLACE_WAIT, say, op=shutil.move)
        if not os.path.isfile(os.path.join(stage, entry)):
            raise Fail("%s 解出来缺 %s（包不完整或版本不认识）" % (kind, entry))
        if os.path.isdir(dst):
            _ri._rename_wait(dst, old, _PLACE_WAIT, say, op=os.rename)
        _ri._rename_wait(stage, dst, _PLACE_WAIT, say, op=os.rename)
    except BaseException as e:
        if os.path.isdir(old) and not os.path.isdir(dst):
            try:
                _ri._rename_wait(old, dst, _PLACE_WAIT, say, op=os.rename)
            except OSError:
                pass                        # 搬不回去就留着 .old-* 当取证
        shutil.rmtree(stage, ignore_errors=True)     # 没就位的新内容不留
        if isinstance(e, Fail) or not isinstance(e, Exception):
            raise
        raise Fail("摆放 %s 时出错（%s）" % (kind, e))   # move / rename 的各种 OSError
    shutil.rmtree(old, ignore_errors=True)
    return dst


def done_one(kind):
    """这一项解好了没有：目录在、入口文件在、记录与安装包对得上。

    只看解好的目录和记录，不看 install/ 下的安装包还在不在——解好之后那个
    可以删掉省地方。"""
    _ri, spec, entry = spec_of(kind)
    rec = load_state().get(kind)
    if not os.path.isfile(os.path.join(ASSETS, kind, entry)) or not isinstance(rec, dict):
        return False
    return (rec.get("package") == spec["file"]
            and rec.get("spec_sha256") == (spec.get("sha256") or "").lower())


def do_one(kind, force=False, dry=False):
    from src.res import res_install as ri
    if not force and done_one(kind):
        say("· %s 已经解好，跳过（要重做加 --force）" % kind)
        return True
    archive, got = fetch_archive(kind, dry=dry)
    if dry:
        return True
    work = tempfile.mkdtemp(prefix="fetch_%s_" % kind, dir=ASSETS)
    try:
        tree = ri.unpack_doc_tool(kind, archive, work, say)
        if not tree:
            raise Fail("%s 的包里找不到入口文件，解不出目录树" % kind)
        try:
            dst = place(kind, tree)
        except ri.InstallError as e:
            # msiexec 的失败在这里翻成脚本自己的 Fail：main 只对 Fail 给人话
            raise Fail(str(e))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _ri, spec, entry = spec_of(kind)
    state = load_state()
    state[kind] = {"package": spec["file"],
                   "version": spec.get("version") or "",        # 打包时跟着进包（设计 6.9.2）
                   "sha256": got,                                   # 这份安装包实际的
                   "spec_sha256": (spec.get("sha256") or "").lower(),   # 官方登记的（没有就空）
                   "url": spec["url"], "files": _count_files(dst),
                   "entry": entry, "done_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    save_state(state)
    say("· %s 完成：%s（%d 个文件）" % (kind, dst, state[kind]["files"]))
    return True


def check(kinds):
    """逐项核对解好的目录。全部就绪返回 True。"""
    ok = True
    for kind in kinds:
        _ri, spec, entry = spec_of(kind)
        d = os.path.join(ASSETS, kind)
        rec = load_state().get(kind)
        if not os.path.isdir(d):
            say("%-10s 没有解好的目录（offline_assets/%s/）" % (kind, kind))
            ok = False
        elif not os.path.isfile(os.path.join(d, entry)):
            say("%-10s 目录在，但缺入口 %s" % (kind, entry))
            ok = False
        elif not isinstance(rec, dict) or rec.get("package") != spec["file"]:
            say("%-10s 入口在，但没有记录或记录的是另一个包（重做一次会补上）" % kind)
            ok = False
        else:
            note = ""
            if rec.get("sha256") and os.path.isfile(os.path.join(ASSETS, "install", rec["package"])):
                same = _sha256(os.path.join(ASSETS, "install", rec["package"])) == rec["sha256"]
                note = "，安装包%s记录的指纹" % ("与" if same else "**不等于**——上游可能换了文件，建议 --force 重做")
            say("%-10s 就绪：%s，%s 个文件%s" % (kind, rec["package"], rec.get("files"), note))
    return ok


def plan(kinds, force):
    out = ["落点：%s" % ASSETS, "记录：%s" % STATE]
    for kind in kinds:
        _ri, spec, entry = spec_of(kind)
        if done_one(kind) and not force:
            out.append("%s：已经解好，跳过" % kind)
            continue
        out.append("%s：%s → offline_assets/%s/（入口 %s）" % (kind, spec["url"], kind, entry))
        if not os.path.isfile(os.path.join(ASSETS, "install", spec["file"])):
            out.append("    安装包还没下（至少 %d 字节）" % spec["min_size"])
        if spec["unpack"] == "msi":
            out.append("    用 msiexec /a 解成管理镜像，几分钟，不装进系统、不写注册表")
    return "\n".join(out)


def in_test_identity():
    return bool(os.environ.get("FC_TEST_CHILD") or os.environ.get("FC_STATE_DIR"))


def main(argv=None):
    ap = argparse.ArgumentParser(description="下载并解好文档工具的三项到 offline_assets/（由用户本人执行）")
    ap.add_argument("kinds", nargs="*", help="pandoc / poppler / libreoffice，不给就是三项")
    ap.add_argument("--check", action="store_true", help="只核对现有的，不下载不写盘")
    ap.add_argument("--force", action="store_true", help="已经解好的也重做")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划")
    ap.add_argument("--print-hashes", action="store_true",
                    help="打印三项的 sha256 与回填位置（不联网、不写盘）")
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    try:
        kinds = list(a.kinds) or ["pandoc", "poppler", "libreoffice"]
        for k in kinds:
            spec_of(k)                       # 不认识的名字在这里就报
        if a.print_hashes:
            return print_hashes(kinds)
        if a.dry_run:
            say(plan(kinds, a.force))
            return 0
        if a.check:
            return 0 if check(kinds) else 1
        if in_test_identity():
            raise Fail("测试身份下不能跑（它会真的联网下载几百 MB）。"
                       "请在普通的命令行里运行，不要设 FC_TEST_CHILD / FC_STATE_DIR")
        if not os.path.isdir(ASSETS):
            os.makedirs(ASSETS)
        for kind in kinds:
            do_one(kind, force=a.force)
        say("完成。接着刷新离线资源清单：python src/build.py --offline --manifest")
        return 0
    except Fail as e:
        say("没做成：" + str(e))
        return 1
    except KeyboardInterrupt:
        say("已中断。已经解好的几项保持不动。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
