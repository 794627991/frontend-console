# -*- coding: utf-8 -*-
"""升级分发门户（发布机专用，v2.1.0→v2.2.0）：Web 界面 + 下载 + 自动更新源。

方案 B（用户定调）：无共享盘/无制品库，发布机起 HTTP 服务，同事浏览器访问
http://<本机内网IP>:8765/ 看版本/下整包，同事的工具也从同一地址自动热更。

双通道并存：
- 浏览器门户：密码登录（config.update_portal_password，默认 888888——内网
  务实默认，发布者可在工具「设置→关于与升级」改）→ 版本列表 + 整包下载
- 工具自动更新：GET /manifest.json + /<包文件> 不走登录（同事工具没有
  浏览器态；完整性靠 sha1——manifest 指纹在发布端 build 时算死）

工程约束：ThreadingHTTPServer 单文件自持——HTML/CSS/JS 全内嵌，不依赖
项目 web/ 目录（发布机丢了前端资源也能跑）；路径限定 dist/releases；
0.0.0.0 监听，首次启动防火墙弹窗需允许。
"""
import os, sys, json, time, html, re, secrets, threading, socket
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import unquote, quote

PORT = 8765
# a339R（第10轮 P3-3）：门户放宽可见性门槛后（判「含资源包」而非「-资源包」），
# 同目录的 `别家工具-资源包.fcpk` / `资源包备份.fcpk` 会被误当成发行包发给
# 同事。要求 basename 以本应用名开头。a341R：常量挪到 src.pkgname，与闸门
# 共用（原先只有门户有，闸门会把别家的包选走）。
try:
    from src.core.pkgname import APP_NAME
except ImportError:      # 单文件运行（python src/update_server.py）时无包上下文
    APP_NAME = "前端控制台"
_MAX_AGE = 60          # manifest 缓存友好：发布后同事 1 分钟内必见新版
_SESSION_TTL = 12 * 3600
_DEFAULT_PWD = "888888"
try:
    from src.core.version import APP_VERSION as _APP_VER   # 单一源（version.py）
except Exception:
    _APP_VER = "2.3.0"


# ---------------------------------------------------------------------------
# 基础设施
# ---------------------------------------------------------------------------
def _releases_dir():
    """dist/releases 绝对路径（源码跑=项目根/dist/releases；frozen=exe 旁）。
    发布机是源码形态（要跑打包.bat），frozen 分支只是兜底。"""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))   # onedir: exe 所在应用目录
    else:
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "dist", "releases")


def _notes_dir():
    """docs/release-notes 绝对路径——发布说明的**唯一归档地**（2026-12-02 用户令：
    发布说明全部移到 docs/release-notes/，门户也从这里读）。

    与 _releases_dir() 分开：安装包（含 sha256 等要下载的大文件）仍在
    dist/releases/，属于构建产物；说明是文档，归 docs。源码形态两者都在项目根
    下；frozen 形态下 docs/ 与 dist/ 都在 exe 旁（发布机实际只跑源码形态）。"""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "docs", "release-notes")


def _lan_ip():
    """本机内网 IP（UDP connect 让路由选源地址；失败回退 hostname 解析）。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"


def _safe_path(root, name):
    """拼路径并校验没跑出 root（防 ../ 穿越）。"""
    p = os.path.realpath(os.path.join(root, name))
    root = os.path.realpath(root)
    if p == root or not p.startswith(root + os.sep):
        return None
    return p


def _portal_password():
    """门户登录密码（config.update_portal_password，未设=默认）。"""
    try:
        from src.app_state import _load_config
        return str((_load_config().get("update_portal_password") or "").strip()
                   or _DEFAULT_PWD)
    except Exception:
        return _DEFAULT_PWD


def _set_portal_password(pwd):
    from src.app_state import _load_config, _save_config
    cfg = _load_config()
    cfg["update_portal_password"] = (pwd or "").strip()
    _save_config(cfg)


_sessions = {}   # token -> expiry（内存态：服务重启即失效，重新登录，可接受）


def _ver_tuple(v):
    out = []
    for seg in str(v or "").split("."):
        digits = "".join(ch for ch in seg if ch.isdigit())
        out.append(int(digits) if digits else 0)
    while len(out) < 3:
        out.append(0)
    return tuple(out[:3])


def _versions():
    """releases 目录的版本清单（降序）：manifest 定「最新」，历史版全列。"""
    root = _releases_dir()
    items = []
    try:
        names = os.listdir(root)
    except OSError:
        names = []
    latest = ""
    try:
        with open(os.path.join(root, "manifest.json"), encoding="utf-8") as f:
            latest = str(json.load(f).get("version") or "")
    except Exception:
        pass
    notes = {}
    # v2.2.1：每版独立说明文件 notes-v<ver>.md；manifest 的 notes 只保最新版——
    # 历史版的说明也能显示（用户需求）。
    # 2026-12-02 用户令：说明归档从 dist/releases/ 移到 docs/release-notes/，
    # 门户也从那里读。旧位置若还有残留（迁移前的构建产物）也读一份兜底，
    # 但新写的都以 docs/release-notes/ 为准。
    for d in (_notes_dir(), root):
        try:
            dn = os.listdir(d)
        except OSError:
            continue
        for n in dn:
            if n.startswith("notes-v") and n.endswith(".md"):
                ver = n[7:-3]
                if ver in notes:      # docs/ 优先（先读），旧位置不覆盖
                    continue
                try:
                    with open(os.path.join(d, n), encoding="utf-8") as f:
                        notes[ver] = f.read().strip()[:4000]
                except OSError:
                    pass
    try:
        with open(os.path.join(root, "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
        notes[str(m.get("version"))] = notes.get(str(m.get("version"))) \
            or str(m.get("notes") or "")
    except Exception:
        pass
    # 只认安装包 前端控制台-Setup-<版本>.exe（2026-12-01 用户令：升级 zip 退役，安装包
    # 是唯一发布物）。原先是按「.zip/.exe 且文件名含 -v」筛、再从 -v 后截版本号——
    # Setup-<版本>.exe 这种命名根本进不了列表。大小写不敏感（a333R：Windows 上
    # .EXE 同样可下载）。离线资源包不是应用版本（用户定调「离线包和实际包分开」）：
    # 它的命名不匹配这里的正则，自然不进来，由 _offline_pkg() 单独通道出去
    setup_re = re.compile(re.escape(APP_NAME) + r"-Setup-(.+)\.exe$", re.I)
    for n in names:
        m = setup_re.match(n)
        if not m:
            continue
        ver = m.group(1)
        p = os.path.join(root, n)
        try:
            st = os.stat(p)
        except OSError:
            continue
        items.append({
            "file": n, "version": ver,
            "size": st.st_size, "mtime": int(st.st_mtime * 1000),
            "url": "/" + quote(n), "latest": ver == latest and bool(latest),
            "notes": notes.get(ver, ""),
        })
    # v2.3.2：纯说明条目（notes-v<ver>.md 有归档但无安装包的早期版本）也进
    # 日志——用户定调「过往的历史也要」；无包不可下载，仅展示（前端日志区
    # 本就不渲染下载按钮）。mtime 用说明文件的。
    have = {it["version"] for it in items}
    for ver, note in notes.items():
        if ver in have or not note:
            continue
        # 2026-12-02：说明在 docs/release-notes/，mtime 也从那里取（旧位置兜底）
        mtime = 0
        for d in (_notes_dir(), root):
            nf = os.path.join(d, "notes-v%s.md" % ver)
            try:
                mtime = int(os.path.getmtime(nf) * 1000)
                break
            except OSError:
                continue
        items.append({"file": "", "version": ver, "size": 0, "mtime": mtime,
                      "url": "", "latest": False, "notes": note})
    items.sort(key=lambda x: _ver_tuple(x["version"]), reverse=True)
    return items


def _offline_pkg():
    """离线资源包单独通道。v4.1 起统一为加密的 `<应用名>-资源包.fcpk`。
    旧 zip（`-offline-pkg.zip`）通道已退役（用户令「彻底退役，不要了」），
    不再产出新 zip——仅在没有 fcpk 时回退兼容读取历史 release 目录里的 zip。

    a341R（第12轮）：档位扩到三档——连续三轮的事故都是「同档按 mtime 抢」：
      rank 3 = 正牌主包（`pkg_rank(n) == 3`）
      rank 2 = 派生全量（重名副本 / `-副本` 链 / `-v2` 尾巴 / 无应用名前缀）
      rank 1 = 子集包
      （备份件在门户侧不可见；zip 通道已退役，不再作为回退）
    a334（第20轮）：同档决胜不再是 mtime，也不是大小，而是 pkgname.pkg_pref
    的语义分（子集 基础>claude>拓展，全量按版本号，备份先行）。可见性与
    分类统一由 src.pkgname 判定（第 8~12 轮出现过四轮口径分裂，别再各写一套正则）。

    不进版本清单/更新日志——它不是应用版本，只是无外网机器的部署资源。
    sha1 不提供：manifest 刻意不收它（updater 不能把它当应用更新推下去），
    700MB 级大文件也不宜每请求现算。"""
    root = _releases_dir()
    try:
        names = os.listdir(root)
    except OSError:
        return None
    best = None
    # a330（第14轮 P2-1）：zip 通道已退役——只有目录里**一个资源包都没有**时
    # 才允许回退。原实现把 zip 与「被过滤掉的备份 fcpk」同置 rank，mtime 决胜
    # 时 zip 会赢，门户就把 3.9 时代的旧格式包发给同事（客户端根本不认）。
    from src.core.pkgname import (pkg_rank as _pr, pkg_derived as _derived,
                             pkg_class as _cls, is_res_pkg as _is_res,
                             pkg_pref as _pref, pkg_backup as _bk)
    # a338R（第9轮 P2-3）：可见性判定与客户端选包同口径（统一走
    # pkgname.is_res_pkg）——原先后端各处各写包含判断，改名包会出现
    # 「客户端选得中、门户看不见」的分裂。
    for n in sorted(names):
        _ln = n.lower()
        # a331（第15轮 P2-1）：zip 通道已按用户命令彻底退役——客户端
        # （res_boot / res_install）只认 .fcpk，把 zip 发给同事等于给一个
        # 打不开的文件。原先「没有 fcpk 时回退 zip」+ 备份被过滤后又回退
        # zip 的两条路径，都只是在喂废数据。
        if not _is_res(n):
            continue
        p = os.path.join(root, n)
        # a330（第14轮 P2-5）：同名**目录**也会命中 glob/文件名判定
        # （解压残留、OneDrive 占位），门户会把它当 0 字节资源包展示，
        # 点下载直接 500
        if not os.path.isfile(p):
            continue
        try:
            st = os.stat(p)
        except OSError:
            continue
        # a341R（第12轮）：rank 从两档扩到三档——正牌主包(3) > 派生全量(2，
        # 重名副本/`-副本`/`-v2`) > 子集包(1)。只分 full/subset 时，
        # `资源包-副本副本.fcpk`（mtime 更新）会与真主包同档，按 mtime 抢赢
        # 后把错包发给同事——这是连续三轮的同一类事故。
        rank = _pr(n, require_prefix=APP_NAME, filter_backup=True)
        if rank < 0:
            continue
        # a334（第20轮 P1-1，实锤）：a333 的「按大小决胜」方向错了——体积与
        # "能不能装上"无关，641MB 的 `-基础`（含 webview2+dotnet 两个硬项）
        # 被 874MB 的 `-拓展`（只有 onlyoffice）压掉，装完仍缺 → 死循环。
        # 改用语义优先分 pkg_pref：子集按 基础>claude>拓展，全量按版本号；
        # 备份全量（完整包）先于正规子集；size/mtime 只做最后兜底。
        key = (rank, 1 if _bk(n) else 0, _pref(n), st.st_size, st.st_mtime)
        if best and key <= best[1]:
            continue
        best = (n, key, st.st_size, "", "fcpk")
    if not best:
        return None
    return {"file": best[0], "version": best[3], "size": best[2],
            "mtime": int(best[1][4] * 1000), "format": best[4],
            # a332（第16轮）：subset 不能用 rank==1 推断——备份全量也是 1，
            # 会被误标成「子集包，不能用于全新机器」。用分类函数判。
            "subset": _cls(best[0]) == "subset",
            # a330（第14轮 P3-2）：派生/留档包（rank 2）与备份件（rank 0）
            # 也要能标注——它们可能是旧版本，不该被当成最新完整包
            # a331（第15轮 P3-1）：derived 只由派生特征判定，不再用 rank
            # 值域推断——无前缀的正牌包 rank 也是 2，会被误标成「派生/留档」。
            "derived": _derived(best[0]),
            "url": "/" + quote(best[0])}


# ---------------------------------------------------------------------------
# 页面（全内嵌：深色玻璃拟态门户，不依赖项目 web/ 资源）
# ---------------------------------------------------------------------------
def _esc(s):
    return html.escape(str(s or ""), quote=True)


_CSS = """
/* ============ 布局骨架（无色彩，皮肤只改变量+特化覆盖） ============ */
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:var(--font);color:var(--fg);min-height:100vh;
  background:var(--bg);overflow-x:hidden;transition:background .35s,color .35s}
.wrap{position:relative;z-index:1;max-width:880px;margin:0 auto;padding:40px 24px 80px}
.brand{display:flex;align-items:center;gap:14px;margin-bottom:38px;flex-wrap:wrap}
.logo{width:44px;height:44px;border-radius:var(--rad);display:grid;place-items:center;
  font-size:22px;background:var(--logoBg);box-shadow:var(--logoShadow)}
.brand h1{font-size:19px;font-weight:650;letter-spacing:.5px}
.brand .sub{font-size:12px;color:var(--muted);margin-top:3px}
.spacer{flex:1}
.status{display:flex;align-items:center;gap:7px;font-size:12px;color:var(--muted);
  background:var(--card);border:1px solid var(--line);padding:7px 13px;border-radius:99px}
.dot{width:7px;height:7px;border-radius:50%;background:var(--ok);
  box-shadow:0 0 8px var(--okGlow);animation:pulse 2.2s infinite}
@keyframes pulse{50%{opacity:.45}}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radL);
  backdrop-filter:var(--blur);-webkit-backdrop-filter:var(--blur)}
.hero{padding:28px 30px;margin-bottom:28px;position:relative;overflow:hidden}
.hero::before{content:'';position:absolute;inset:0;pointer-events:none;
  background:var(--heroGlow)}
.hero .lab{font-size:12px;color:var(--lab);letter-spacing:2px;margin-bottom:10px}
.hero h2{font-size:34px;font-weight:750;font-family:var(--fontMono)}
.hero .meta{display:flex;gap:18px;flex-wrap:wrap;margin-top:12px;font-size:13px;color:var(--muted)}
.hero .notes{margin-top:16px;font-size:13.5px;line-height:1.75;color:var(--notes);
  max-height:360px;overflow:auto}
/* a352R：更新说明现在按 Markdown 渲染（原先整块 esc + pre-wrap，标题表格
   全是裸符号）。样式按说明文档实际用到的元素定，不做通用排版。 */
.notes>*:first-child{margin-top:0}
.notes>*:last-child{margin-bottom:0}
.notes h1,.notes h2,.notes h3,.notes h4{font-weight:700;line-height:1.35;
  margin:18px 0 8px;color:var(--fg)}
.notes h1{font-size:19px}.notes h2{font-size:17px}
.notes h3{font-size:15px}.notes h4{font-size:14px}
.notes p,.notes li{font-size:13.5px;line-height:1.75;color:var(--notes);margin:8px 0}
.notes ul,.notes ol{margin:8px 0;padding-left:22px}
.notes li{margin:4px 0}
.notes li>p{margin:0}
.notes strong,.notes b{color:var(--fg);font-weight:650}
.notes code{font-family:var(--fontMono);font-size:12.5px;padding:1px 5px;
  border-radius:4px;background:var(--codeBg,rgba(127,127,127,.16))}
.notes pre{background:var(--codeBg,rgba(127,127,127,.12));border-radius:8px;
  padding:12px 14px;overflow:auto;margin:10px 0}
.notes pre code{padding:0;background:none}
.notes blockquote{margin:10px 0;padding:2px 0 2px 14px;
  border-left:3px solid var(--muted);color:var(--muted)}
.notes hr{border:0;border-top:1px solid var(--line,rgba(127,127,127,.3));margin:18px 0}
.notes a{color:var(--btnFg);text-decoration:underline}
.notes table{border-collapse:collapse;margin:12px 0;font-size:13px;
  display:block;overflow:auto;max-width:100%}
.notes th,.notes td{border:1px solid var(--line,rgba(127,127,127,.35));
  padding:6px 12px;text-align:left;vertical-align:top}
.notes th{background:var(--codeBg,rgba(127,127,127,.12));font-weight:650;
  color:var(--fg);white-space:nowrap}
/* 降级态：markdown-it 没能注入时退回纯文本，保留换行（不可裸着排版） */
.notes.plain{white-space:pre-wrap}
.btn{display:inline-flex;align-items:center;gap:8px;cursor:pointer;
  font-size:13.5px;font-weight:600;color:var(--btnFg);padding:10px 20px;
  border-radius:var(--rad);border:var(--btnBorder);background:var(--btnBg);
  box-shadow:var(--btnShadow);transition:.18s;text-decoration:none;font-family:inherit}
.btn:hover{transform:var(--btnHoverTf);box-shadow:var(--btnHoverShadow);filter:var(--btnHoverFlt)}
.btn:disabled{opacity:.5;cursor:default;transform:none}
.btn.ghost{background:var(--card);border:1px solid var(--line);box-shadow:none;color:var(--fg)}
.btn.ghost:hover{border-color:var(--lineHover);filter:none;transform:none}
.hero .row{display:flex;align-items:center;gap:14px;margin-top:22px;flex-wrap:wrap}
.badge{font-size:10.5px;font-weight:700;letter-spacing:1.5px;padding:4px 11px;
  border-radius:var(--badgeRad);background:var(--badgeBg);color:var(--badgeFg)}
.vlist{display:flex;flex-direction:column;gap:12px}
/* v2.3.5 鼠标跟随辉光 + 粒子背景（用户要「背景特效，鼠标跟随」） */
.fx-glow{position:fixed;inset:0;pointer-events:none;z-index:0;
  background:radial-gradient(560px circle at var(--mx,50%) var(--my,30%),
    var(--fxGlow,transparent),transparent 62%);opacity:0;transition:opacity .6s}
body:hover .fx-glow{opacity:1}
#fxCanvas{position:fixed;inset:0;pointer-events:none;z-index:0}
body[data-skin=dark]{--fxGlow:rgba(79,140,255,.10)}
body[data-skin=paper]{--fxGlow:rgba(90,80,60,.07)}
body[data-skin=term]{--fxGlow:rgba(74,246,38,.05)}
.vitem{display:flex;align-items:center;gap:18px;padding:18px 22px;transition:.18s}
.vitem:hover{border-color:var(--lineHover);background:var(--cardHover)}
.vmain{flex:1;min-width:0}
.vname{font-family:var(--fontMono);font-size:16.5px;font-weight:650}
.vmeta{font-size:12px;color:var(--muted);margin-top:5px;display:flex;gap:14px;flex-wrap:wrap}
.sha{font-family:var(--fontMono)}
.empty{text-align:center;color:var(--muted);padding:70px 0;font-size:14px}
.tip{margin-top:26px;margin-bottom:28px;font-size:12.5px;color:var(--muted);line-height:1.9;
  background:var(--card);border:1px solid var(--line);border-radius:var(--radL);padding:16px 20px}
.tip b{color:var(--tipB)}
/* 换肤按钮（登录页/门户页共用） */
.skinbtn{position:fixed;right:18px;bottom:18px;z-index:50;font-size:12px;
  padding:8px 14px}
.skinbtn::after{display:none}   /* v2.3.6 关扫光——fixed 按钮上光带周期穿过形成残影（用户实锤）*/
.login-wrap{min-height:100vh;display:grid;place-items:center;position:relative;z-index:1}
.login{width:min(380px,92vw);padding:38px 34px;text-align:center}
.login .logo{margin:0 auto 18px;width:56px;height:56px;font-size:28px}
.login h1{font-size:18px;font-weight:680;margin-bottom:6px}
.login .sub{font-size:12.5px;color:var(--muted);margin-bottom:28px}
.login input{width:100%;padding:12px 16px;font-size:14px;color:var(--fg);
  background:var(--inputBg);border:1px solid var(--line);border-radius:var(--rad);
  outline:none;transition:.18s;margin-bottom:14px;font-family:inherit}
.login input:focus{border-color:var(--accent);box-shadow:var(--inputFocus)}
.login .btn{width:100%;justify-content:center;padding:12px}
.err{color:var(--err);font-size:12.5px;min-height:18px;margin-bottom:8px}
.shake{animation:shake .4s}
@keyframes shake{20%,60%{transform:translateX(-6px)}40%,80%{transform:translateX(6px)}}

/* ============ 皮肤一：璃青（深色玻璃，精修） ============ */
body[data-skin=dark]{
  --font:system-ui,-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;
  --fontMono:ui-monospace,Consolas,'Cascadia Mono',monospace;
  --bg:#0a0f1e;--fg:#eaeffa;--muted:#86909f;--notes:#c5cddd;--tipB:#aab6cc;
  --card:rgba(255,255,255,.045);--cardHover:rgba(255,255,255,.07);
  --line:rgba(255,255,255,.09);--lineHover:rgba(255,255,255,.2);
  --rad:11px;--radL:18px;
  --accent:#5b9dff;--lab:#39c8d8;--ok:#34d399;--okGlow:#34d39988;--err:#f87171;
  --btnBg:linear-gradient(135deg,#4f8cff,#2bd4c4);--btnFg:#fff;--btnBorder:none;
  --btnShadow:0 4px 18px rgba(79,140,255,.28);--btnHoverTf:translateY(-1px);
  --btnHoverShadow:0 8px 26px rgba(79,140,255,.4);--btnHoverFlt:none;
  --logoBg:linear-gradient(135deg,#4f8cff,#2bd4c4);--logoShadow:0 6px 22px rgba(79,140,255,.32);
  --badgeBg:linear-gradient(135deg,#34d399,#22d3ee);--badgeFg:#04121a;--badgeRad:99px;
  --blur:blur(16px);--heroGlow:linear-gradient(120deg,rgba(79,140,255,.09),transparent 55%);
  --inputBg:rgba(255,255,255,.05);--inputFocus:0 0 0 3px rgba(79,140,255,.18)}
body[data-skin=dark]::before,body[data-skin=dark]::after{content:'';position:fixed;
  border-radius:50%;filter:blur(110px);opacity:.22;pointer-events:none;z-index:0}
body[data-skin=dark]::before{width:520px;height:520px;left:-150px;top:-170px;background:#1d4ed8}
body[data-skin=dark]::after{width:480px;height:480px;right:-170px;bottom:-150px;background:#0d9488}

/* ============ 皮肤二：素白（纸感极简，衬线标题） ============ */
body[data-skin=paper]{
  --font:system-ui,-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;
  --fontMono:'SF Mono',ui-monospace,Consolas,monospace;
  --bg:#f7f5f0;--fg:#1c1a17;--muted:#8a857b;--notes:#3d3a34;--tipB:#1c1a17;
  --card:#ffffff;--cardHover:#fdfcf9;
  --line:#e6e2d8;--lineHover:#c9c3b4;
  --rad:10px;--radL:12px;
  --accent:#1c1a17;--lab:#9a6b2f;--ok:#3d8b5f;--okGlow:#3d8b5f44;--err:#c0392b;
  --btnBg:#1c1a17;--btnFg:#f7f5f0;--btnBorder:1px solid #1c1a17;
  --btnShadow:0 1px 2px rgba(28,26,23,.18);--btnHoverTf:translateY(-1px);
  --btnHoverShadow:0 3px 10px rgba(28,26,23,.22);--btnHoverFlt:none;
  --logoBg:#1c1a17;--logoShadow:0 2px 10px rgba(28,26,23,.25);--logoFg:#f7f5f0;
  --badgeBg:#1c1a17;--badgeFg:#f7f5f0;--badgeRad:3px;
  --blur:none;--heroGlow:none;
  --inputBg:#ffffff;--inputFocus:0 0 0 3px rgba(28,26,23,.08)}
body[data-skin=paper] .logo{color:#f7f5f0}
body[data-skin=paper]::before{content:'';position:fixed;inset:0;pointer-events:none;z-index:0;
  background-image:radial-gradient(#d8d2c4 1px,transparent 1px);background-size:26px 26px;
  opacity:.5}
body[data-skin=paper] .hero h2{font-family:Georgia,'Times New Roman','STSong','SimSun',serif;
  font-weight:600;letter-spacing:-.5px}
body[data-skin=paper] .hero .lab{font-family:Georgia,serif;font-style:italic;
  letter-spacing:1px;text-transform:none}
body[data-skin=paper] .card{box-shadow:0 1px 3px rgba(28,26,23,.05)}
body[data-skin=paper] .vitem:hover{box-shadow:0 2px 8px rgba(28,26,23,.06)}

/* ============ 皮肤三：终端（全等宽荧光绿，扫描线） ============ */
body[data-skin=term]{
  --font:ui-monospace,Consolas,'Cascadia Mono','Courier New',monospace;
  --fontMono:inherit;
  --bg:#0a0d0a;--fg:#c9f5c9;--muted:#5d7a5d;--notes:#a8e0a8;--tipB:#7dd87d;
  --card:#0e130e;--cardHover:#121a12;
  --line:#1d2e1d;--lineHover:#3a5c3a;
  --rad:0px;--radL:0px;
  --accent:#4af626;--lab:#4af626;--ok:#4af626;--okGlow:#4af62666;--err:#ff5f5f;
  --btnBg:transparent;--btnFg:#4af626;--btnBorder:1px solid #4af626;
  --btnShadow:none;--btnHoverTf:none;--btnHoverShadow:none;
  --btnHoverFlt:none;
  --logoBg:transparent;--logoShadow:none;--logoBorder:1px solid #4af626;
  --badgeBg:#4af626;--badgeFg:#0a0d0a;--badgeRad:0px;
  --blur:none;--heroGlow:none;
  --inputBg:#0a0d0a;--inputFocus:0 0 0 1px #4af626}
body[data-skin=term] .logo{border:1px solid #4af626;color:#4af626;
  text-shadow:0 0 10px #4af62688}
body[data-skin=term] .hero h2,body[data-skin=term] .vname,body[data-skin=term] .brand h1{
  text-shadow:0 0 12px rgba(74,246,38,.35)}
body[data-skin=term] .btn{font-family:inherit}
body[data-skin=term] .btn:hover{background:#4af626;color:#0a0d0a;
  text-shadow:none;box-shadow:0 0 18px rgba(74,246,38,.5)}
body[data-skin=term] .btn.ghost:hover{background:transparent;color:#4af626;
  box-shadow:none;border-color:#4af626}
body[data-skin=term] .hero .lab::before{content:'> '}
body[data-skin=term] .status{border-radius:0}
body[data-skin=term]::after{content:'';position:fixed;inset:0;pointer-events:none;z-index:40;
  background:repeating-linear-gradient(0deg,rgba(0,0,0,.16) 0 1px,transparent 1px 3px)}
body[data-skin=term] .dot{animation:none}

/* ============ v2.3.3 动效层（三皮肤通用骨架 + 各自风格化） ============ */
/* 1) 入场编排：卡片依次上浮淡入（stagger） */
@keyframes fcUp{from{opacity:0;transform:translateY(18px)}to{opacity:1;transform:none}}
.wrap>.brand{animation:fcUp .5s .05s cubic-bezier(.2,.7,.3,1) both}
.wrap>.tip{animation:fcUp .5s .15s cubic-bezier(.2,.7,.3,1) both}
.card.hero{animation:fcUp .6s .22s cubic-bezier(.2,.7,.3,1) both}
.vlist .card{animation:fcUp .5s both}
.vlist .card:nth-child(1){animation-delay:.32s}
.vlist .card:nth-child(2){animation-delay:.40s}
.vlist .card:nth-child(3){animation-delay:.48s}
.vlist .card:nth-child(4){animation-delay:.56s}
.vlist .card:nth-child(5){animation-delay:.62s}
.vlist .card:nth-child(n+6){animation-delay:.68s}
.card.login{animation:fcUp .55s .1s cubic-bezier(.2,.7,.3,1) both}
/* 2) 版本号/徽标呼吸 */
@keyframes fcBreath{0%,100%{transform:scale(1)}50%{transform:scale(1.045)}}
.hero .badge{animation:fcBreath 2.6s ease-in-out infinite}
.hero .logo,.login .logo{animation:fcBreath 3.4s ease-in-out infinite}
/* 3) 状态点涟漪（更立体） */
.dot{position:relative}
@keyframes fcPing{from{box-shadow:0 0 0 0 var(--okGlow)}to{box-shadow:0 0 0 9px transparent}}
.dot{animation:pulse 2.2s infinite,fcPing 2.2s infinite}
/* 4) 按钮 shimmer 扫光（仅主按钮） */
.btn:not(.skinbtn){position:relative;overflow:hidden}   /* 不覆盖 skinbtn 的 fixed（用户实锤按钮掉左下）*/
.btn::after{content:'';position:absolute;top:0;left:-70%;width:45%;height:100%;
  background:linear-gradient(105deg,transparent,rgba(255,255,255,.28),transparent);
  transform:skewX(-18deg);animation:fcShimmer 3.6s ease-in-out infinite}
@keyframes fcShimmer{0%,55%{left:-70%}85%,100%{left:130%}}
/* 5) 卡片 hover 精修：轻抬 + 亮度 */
.card.hero,.vlist .card{transition:transform .25s cubic-bezier(.2,.7,.3,1),box-shadow .25s,border-color .25s}
.card.hero:hover{transform:translateY(-3px)}
/* 6) 滚动条主题化 */
::-webkit-scrollbar{width:9px;height:9px}
::-webkit-scrollbar-thumb{background:var(--lineHover);border-radius:99px}
::-webkit-scrollbar-thumb:hover{background:var(--accent)}
::-webkit-scrollbar-track{background:transparent}
/* 7) reduced-motion：全套关闭（无障碍/低端机） */
@media (prefers-reduced-motion: reduce){
  *,*::before,*::after{animation:none!important;transition:none!important}
}

/* ---- 皮肤一 dark：光斑漂移 + 版本号流光 ---- */
@keyframes fcDrift1{0%,100%{transform:translate(0,0) scale(1)}50%{transform:translate(70px,50px) scale(1.12)}}
@keyframes fcDrift2{0%,100%{transform:translate(0,0) scale(1)}50%{transform:translate(-60px,-44px) scale(1.08)}}
body[data-skin=dark]::before{animation:fcDrift1 22s ease-in-out infinite}
body[data-skin=dark]::after{animation:fcDrift2 27s ease-in-out infinite}
@keyframes fcFlow{to{background-position:220% 0}}
body[data-skin=dark] .hero h2{
  background:linear-gradient(100deg,#eaeffa 20%,#5b9dff 42%,#2bd4c4 58%,#eaeffa 80%);
  background-size:220% 100%;-webkit-background-clip:text;background-clip:text;
  -webkit-text-fill-color:transparent;color:transparent;
  animation:fcFlow 5s linear infinite}
body[data-skin=dark] .card.hero{border-image:none}
body[data-skin=dark] .card.hero::after{content:'';position:absolute;inset:-1px;pointer-events:none;
  border-radius:inherit;padding:1px;
  background:linear-gradient(120deg,rgba(91,157,255,.55),transparent 30%,transparent 70%,rgba(43,212,196,.5));
  -webkit-mask:linear-gradient(#000 0 0) content-box,linear-gradient(#000 0 0);
  -webkit-mask-composite:xor;mask-composite:exclude;
  animation:fcBorderGlow 4.5s ease-in-out infinite}
@keyframes fcBorderGlow{0%,100%{opacity:.35}50%{opacity:1}}

/* ---- 皮肤二 paper：墨迹呼吸 + 卡片提笔感 ---- */
@keyframes fcInk{0%,100%{letter-spacing:1px}50%{letter-spacing:2.4px}}
body[data-skin=paper] .hero .lab{animation:fcInk 5s ease-in-out infinite}
body[data-skin=paper] .hero .badge{animation:fcBreath 3.6s ease-in-out infinite}
body[data-skin=paper] .vlist .card:hover{transform:translateY(-2px)}
body[data-skin=paper] .hero h2{transition:letter-spacing .5s}
body[data-skin=paper] .hero:hover h2{letter-spacing:1.5px}

/* ---- 皮肤三 term：扫描线滚动 + 光标闪烁 + 输入呼吸 ---- */
@keyframes fcScan{from{background-position:0 0}to{background-position:0 120px}}
body[data-skin=term]::after{animation:fcScan 9s linear infinite;opacity:.75}
@keyframes fcBlink{0%,49%{opacity:1}50%,100%{opacity:0}}
body[data-skin=term] .hero .lab::after{content:'_';animation:fcBlink 1.1s steps(1) infinite;
  color:#4af626;margin-left:2px}
body[data-skin=term] .hero h2{animation:fcGlow 3s ease-in-out infinite}
@keyframes fcGlow{0%,100%{text-shadow:0 0 12px rgba(74,246,38,.3)}50%{text-shadow:0 0 22px rgba(74,246,38,.65)}}
body[data-skin=term] .btn::after{display:none}
body[data-skin=term] .vlist .card{animation:fcUp .4s both,fcGlow2 4s ease-in-out infinite}
@keyframes fcGlow2{0%,100%{border-color:#1d2e1d}50%{border-color:#2a452a}}

/* ---- v3.5.290 工具说明书 tab ---- */
.pgtabs { display:flex; gap:10px; margin:0 0 18px; }
.pgtab { padding:9px 22px; border-radius:99px; border:1px solid var(--line);
  background:var(--card); color:var(--muted); cursor:pointer; font-size:13.5px; font-weight:600; }
.pgtab.on { background:var(--accent,#4f8fff); color:#fff; border-color:transparent; }
.mn-hero { padding:6px 4px 14px; }
.mn-hero h2 { font-size:22px; font-weight:700; }
.mn-hero p { color:var(--muted); font-size:13.5px; margin-top:6px; }
.mn-sec { font-size:15px; font-weight:700; margin:22px 0 12px; }
.mn-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(260px,1fr)); gap:12px; }
.mn-card { background:var(--card); border:1px solid var(--line); border-radius:10px;
  padding:14px 16px; font-size:13px; line-height:1.7; color:var(--muted); }
.mn-card b { display:block; color:var(--fg); font-size:13.5px; margin-bottom:4px; }
.mn-step { background:var(--card); border:1px solid var(--line); border-radius:10px;
  padding:16px 18px; margin-bottom:16px; }
.mn-step-t { font-size:14.5px; font-weight:700; margin-bottom:8px; }
.mn-step p { font-size:13px; line-height:1.75; color:var(--muted); margin-bottom:10px; }
.mn-step img { width:100%; border-radius:8px; border:1px solid var(--line); display:block; }
.mn-tip { font-size:12.5px; color:var(--muted); }

.mn-svg { width:100%; max-width:720px; height:auto; display:block; margin:4px 0 12px;
  color:var(--fg); background:color-mix(in srgb, var(--bg) 40%, transparent);
  border-radius:8px; padding:6px 4px; }
"""

_LOGIN_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>前端控制台 · 发布中心</title>
<link rel="icon" type="image/png" href="__ICON__">
<style>__CSS__</style></head><body data-skin="dark">
<div class="login-wrap"><div class="card login">
  <div class="logo"><img src="__ICON__" style="width:36px;height:36px;" alt=""></div>
  <h1>前端控制台 · 发布中心</h1>
  <div class="sub">版本下发与升级门户 · 仅限内网</div>
  <div class="err" id="err"></div>
  <input type="password" id="pwd" placeholder="访问密码" autofocus autocomplete="current-password">
  <button class="btn" id="go">进入</button>
  <div class="sub" style="margin:22px 0 0;">默认密码 __DEFPWD__（发布者可在工具 设置→关于与升级 中修改）</div>
</div></div>
<button class="btn ghost skinbtn" id="skin" title="切换界面风格">换肤</button>
<canvas id="fxCanvas"></canvas>
<div class="fx-glow"></div>
<script>
// ---- v2.3.6 背景特效（三皮肤差异化，用户定调「不能全是粒子」）----
// dark 璃青：粒子星野（鼠标推开）+ 辉光跟随
// paper 素白：墨晕拖尾——鼠标划过宣纸留下淡淡墨痕，慢慢晕开消散
// term 终端：数据雨——稀疏绿色字符列下落（克制的 Matrix）
(function(){
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  // 共用：鼠标辉光缓动跟随（三皮肤都有，颜色各异 CSS 已定）
  var tx=innerWidth/2, ty=innerHeight*0.3, cx=tx, cy=ty;
  addEventListener('mousemove', function(e){ tx=e.clientX; ty=e.clientY; }, {passive:true});
  (function glide(){
    cx += (tx-cx)*0.08; cy += (ty-cy)*0.08;
    document.documentElement.style.setProperty('--mx', cx+'px');
    document.documentElement.style.setProperty('--my', cy+'px');
    requestAnimationFrame(glide);
  })();
  var cv = document.getElementById('fxCanvas'), ctx = cv.getContext('2d');
  function resize(){ cv.width=innerWidth; cv.height=innerHeight; }
  resize(); addEventListener('resize', resize);
  var mouse={x:-999,y:-999,lx:-999,ly:-999};
  addEventListener('mousemove', function(e){ mouse.lx=mouse.x; mouse.ly=mouse.y;
    mouse.x=e.clientX; mouse.y=e.clientY; }, {passive:true});
  function skin(){ return document.body.dataset.skin; }

  // ---- 模式一 dark：粒子星野 ----
  var P=[], N=Math.min(46, Math.floor(innerWidth/30));
  for (var i=0;i<N;i++) P.push({x:Math.random()*cv.width, y:Math.random()*cv.height,
    vx:(Math.random()-.5)*.22, vy:(Math.random()-.5)*.22,
    r:Math.random()*1.6+.5, a:Math.random()*.5+.15});
  function fxDark(){
    for (var i=0;i<P.length;i++){ var p=P[i];
      var dx=p.x-mouse.x, dy=p.y-mouse.y, d2=dx*dx+dy*dy;
      if (d2<8100){ var d=Math.sqrt(d2)||1, f=(90-d)/90*.6; p.x+=dx/d*f; p.y+=dy/d*f; }
      p.x+=p.vx; p.y+=p.vy;
      if (p.x<-9)p.x=cv.width+9; if (p.x>cv.width+9)p.x=-9;
      if (p.y<-9)p.y=cv.height+9; if (p.y>cv.height+9)p.y=-9;
      ctx.beginPath(); ctx.arc(p.x,p.y,p.r,0,6.283);
      ctx.fillStyle='rgba(120,160,255,'+p.a+')'; ctx.fill();
    }
  }

  // ---- 模式二 paper：墨晕拖尾（鼠标在宣纸上划出墨痕，晕开淡出）----
  var ink=[];
  function fxPaper(){
    // 鼠标移动才产墨点（间距>7px 一个，带随机偏移像笔锋）
    var mdx=mouse.x-mouse.lx, mdy=mouse.y-mouse.ly;
    if (mdx*mdx+mdy*mdy>49){
      ink.push({x:mouse.x+(Math.random()-.5)*6, y:mouse.y+(Math.random()-.5)*6,
                r:2+Math.random()*3, life:1});
      mouse.lx=mouse.x; mouse.ly=mouse.y;
    }
    for (var i=ink.length-1;i>=0;i--){ var k=ink[i];
      k.life-=0.006;                       // 慢慢消散
      k.r+=0.06;                           // 墨在纸里晕开
      if (k.life<=0){ ink.splice(i,1); continue; }
      ctx.beginPath(); ctx.arc(k.x,k.y,k.r,0,6.283);
      ctx.fillStyle='rgba(70,60,45,'+(k.life*0.10).toFixed(3)+')'; ctx.fill();
    }
    if (ink.length>140) ink.splice(0, ink.length-140);
  }

  // ---- 模式三 term：数据雨（稀疏字符列，克制下落）----
  var CH='01<>/{}[]#$%&*+=?'; 
  var rain=[];
  (function mkRain(){ var cols=Math.floor(innerWidth/90);   // 90px 一列，很稀
    for (var i=0;i<cols;i++) rain.push({x:i*90+20, y:Math.random()*-innerHeight,
      v:1.2+Math.random()*1.6, len:5+Math.floor(Math.random()*7), t:0});
  })();
  function fxTerm(){
    ctx.font='12px Consolas,monospace';
    for (var i=0;i<rain.length;i++){ var rp=rain[i];
      rp.y+=rp.v; rp.t++;
      for (var j=0;j<rp.len;j++){ var y=rp.y-j*14;
        if (y<-14||y>cv.height+14) continue;
        var a=(1-j/rp.len)*(j===0?0.9:0.45);   // 头亮尾淡
        ctx.fillStyle='rgba(74,246,38,'+a+')';
        ctx.fillText(CH[(i*7+j*3+rp.t)%CH.length|0], rp.x, y);
      }
      if (rp.y-rp.len*14>cv.height){ rp.y=-Math.random()*300; rp.v=1.2+Math.random()*1.6; }
    }
  }

  (function loop(){
    ctx.clearRect(0,0,cv.width,cv.height);
    var s=skin();
    if (s==='paper') fxPaper();
    else if (s==='term') fxTerm();
    else fxDark();
    requestAnimationFrame(loop);
  })();
})();

// ---- 三套皮肤切换（登录页/门户页共用逻辑，选择存 localStorage）----
const SKINS=[['dark','璃青'],['paper','素白'],['term','终端']];
let _fcCur=localStorage.getItem('fc_skin')||'dark';
if(!SKINS.some(s=>s[0]===_fcCur))_fcCur='dark';
function _fcSkinApply(){document.body.dataset.skin=_fcCur;
  const b=document.getElementById('skin');if(b)b.textContent=SKINS.find(s=>s[0]===_fcCur)[1];}
_fcSkinApply();
document.getElementById('skin').onclick=()=>{
  _fcCur=SKINS[(SKINS.findIndex(s=>s[0]===_fcCur)+1)%SKINS.length][0];
  localStorage.setItem('fc_skin',_fcCur);_fcSkinApply();};
const go=document.getElementById('go'),pwd=document.getElementById('pwd'),err=document.getElementById('err');
async function login(){
  go.disabled=true;go.textContent='验证中…';
  try{
    const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({password:pwd.value})});
    const j=await r.json();
    if(j.ok){location.replace('/');return}
    err.textContent=j.err||'密码不对';
    document.querySelector('.login').classList.remove('shake');
    void document.querySelector('.login').offsetWidth;
    document.querySelector('.login').classList.add('shake');
  }catch(e){err.textContent='网络异常：'+e}
  go.disabled=false;go.textContent='进入';
}
go.onclick=login;pwd.addEventListener('keydown',e=>{if(e.key==='Enter')login()});
</script></body></html>"""

def _app_icon_b64():
    """工具图标 base64（ico/app.png，发布机源码运行必有）——门户 favicon
    与页内 logo 用真图标替换 emoji（用户定调：和工具相同图标）。"""
    import base64
    for p in (os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
                    os.path.abspath(__file__)))), "ico", "app.png"),
              os.path.join(_releases_dir(), "..", "..", "ico", "app.png")):
        try:
            with open(p, "rb") as f:
                return base64.b64encode(f.read()).decode()
        except OSError:
            continue
    return ""


# 说明里的 HTML 一律不放行：更新说明是发布者写的，但门户对同事开放，
# 放行原始 HTML 等于把服务端页面让给 markdown 输出（XSS 面）。禁到零。
_MD_OPTS = ("{html:false,linkify:false,typographer:false,"
            "breaks:true}")

# 门户 Markdown 渲染的兜底脚本：markdown-it 未注入（文件缺失/读取失败）时
# 退回纯文本——绝不能让页面白屏或把裸 markdown 当正文塞进去。
_MD_BOOT = """
window.__md=null;
(function(){
  try{
    if(typeof markdownit==='function'){
      var m=markdownit(%s);
      // 外链一律新窗口打开，避免把发布中心页面导航走
      var rl=m.renderer.rules.link_open||function(t,i,o,e,s){return s.renderToken(t,i,o)};
      m.renderer.rules.link_open=function(t,i,o,e,s){
        t[i].attrSet('target','_blank');t[i].attrSet('rel','noopener noreferrer');
        return rl(t,i,o,e,s);};
      window.__md=m;
    }
  }catch(e){window.__md=null}
})();
function mdRender(txt,cls,attrs){
  var a=attrs?' '+attrs:'';
  var s=String(txt==null?'':txt);
  if(window.__md){
    try{return '<div class="'+cls+'"'+a+'>'+window.__md.render(s)+'</div>'}catch(e){}
  }
  // 降级：纯文本 + 保留换行（页面里 esc 定义在后面，这里自带一份）
  return '<div class="'+cls+' plain"'+a+'>'+s.replace(/[&<>"']/g,function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
  })+'</div>';
}
""" % _MD_OPTS


def _md_lib_path():
    """markdown-it 文件路径（门户 /vendor/markdown-it.min.js 路由用）。

    a352R：早先想把整个 min.js 内联进 <script>，但压缩产物里含 `<!--`——
    HTML 解析器会把它当注释起始，吞掉后续脚本。改为独立路由提供。
    """
    for p in (os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
                    os.path.abspath(__file__)))),
                "vendor", "markdown-it", "dist", "markdown-it.min.js"),
              os.path.join(_releases_dir(), "..", "..", "vendor",
                           "markdown-it", "dist", "markdown-it.min.js")):
        if os.path.isfile(p):
            return p
    return ""


_PORTAL_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>前端控制台 · 发布中心</title>
<link rel="icon" type="image/png" href="__ICON__">
<style>__CSS__</style>
<script src="/vendor/markdown-it.min.js"></script>
<script>__MDBOOT__</script></head><body data-skin="dark">
<div class="wrap">
  <div class="brand">
    <div class="logo"><img src="__ICON__" style="width:30px;height:30px;" alt=""></div>
    <div><h1>前端控制台 · 发布中心</h1>
      <div class="sub">__URL__ · 发布目录只读分发</div></div>
    <div class="spacer"></div>
    <div class="status"><span class="dot"></span>服务在线</div>
    <button class="btn ghost" id="out" style="padding:7px 14px;font-size:12px;">退出</button>
  </div>
  <!-- v2.3.2 使用说明提到最前（用户定调：一眼看到），原在页尾被日志顶到看不见 -->
  <div class="tip">
    <b>安装</b>：下载最新版安装包，运行即安装；已经装过的机器运行它就是升级（装回原目录，用户数据保留）。<br>
    <b>工具内在线升级</b>：把地址 <b>__URL__</b> 填到工具「设置 → 关于与升级 → 升级服务器地址」，
    以后有新版会自动提醒，点「下载更新」再点「重启以更新」即可（自动装回原目录并重启）。
    <br><b>装着旧版（v2.4.4 及更早）的同事</b>：旧版的升级器只认已退役的 zip，请先在这里手动下载安装包安装一次，之后就能在工具里在线升级。
  </div>
  <div class="pgtabs">
    <button class="pgtab on" data-pg="dl" onclick="pgSwitch('dl')">版本下载</button>
    <button class="pgtab" data-pg="mn" onclick="pgSwitch('mn')">工具说明书</button>
  </div>
  <div id="pg-dl"><div id="body"><div class="empty">版本加载中…</div></div></div>
  <div id="pg-mn" style="display:none">
    <div class="mn-hero">
      <h2>前端控制台 —— 一站式嵌入式调试工作台</h2>
      <p>常用工具全部集成 × Claude AI 深度赋能，装一个顶一堆</p>
    </div>
    <div class="mn-sec"><b>产品亮点</b></div>
    <div class="mn-grid">
      <div class="mn-card"><b>调试工具全家桶</b>串口 · SSH · Telnet · TFTP · HFS 文件服务，一个窗口全搞定</div>
      <div class="mn-card"><b>大文件友好</b>1GB+ 级日志阅读器（缩放虚拟列表，再大也不卡）、文本编辑器、二进制查看、文件对比、程序员计算器</div>
      <div class="mn-card"><b>Claude AI 深度集成</b>AI 会话多开并行、子代理全程实况跟随、Agent Teams 团队任务管理面板，AI 直接帮你操作和排查</div>
      <div class="mn-card"><b>Agent Teams 团队协作</b>负责人会话在共享任务板上派活，每个成员是独立会话（实施 / 设计 / 审核 / 探查四种原型），任务板与成员进度实时可见</div>
      <div class="mn-card"><b>内置 MCP 识图</b>截图发给 AI 即懂——真多模态模型直读，其余自动走内置识图通道，面板一键配置</div>
      <div class="mn-card"><b>稳定性基建</b>请求看门狗（超时自动打断+留证）、SSE 断线水位续传、会话恢复、热更新带备份回退</div>
    </div>
    <div class="mn-sec"><b>快速上手 · 三个配置</b></div>
    <div class="mn-step">
      <div class="mn-step-t"><b>1.</b> 接入 Claude Code —— 让 AI 在工具里跑起来</div>
      <svg class="mn-svg" viewBox="0 0 720 96" xmlns="http://www.w3.org/2000/svg">
        <defs><linearGradient id="g1" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stop-color="#4f8fff"/><stop offset="1" stop-color="#8957e5"/></linearGradient></defs>
        <rect x="10" y="18" width="200" height="56" rx="10" fill="none" stroke="url(#g1)" stroke-width="1.5"/>
        <text x="110" y="42" text-anchor="middle" fill="currentColor" font-size="13" font-weight="600">① 自动检测环境</text>
        <text x="110" y="62" text-anchor="middle" fill="#8899aa" font-size="11">Claude CLI / Node / Git</text>
        <path d="M 218 46 H 262" stroke="url(#g1)" stroke-width="1.5" marker-end="url(#ar1)"/>
        <rect x="270" y="18" width="200" height="56" rx="10" fill="none" stroke="url(#g1)" stroke-width="1.5"/>
        <text x="370" y="42" text-anchor="middle" fill="currentColor" font-size="13" font-weight="600">② 引导安装（缺啥装啥）</text>
        <text x="370" y="62" text-anchor="middle" fill="#8899aa" font-size="11">资源包一键装</text>
        <path d="M 478 46 H 522" stroke="url(#g1)" stroke-width="1.5"/>
        <rect x="530" y="18" width="180" height="56" rx="10" fill="none" stroke="url(#g1)" stroke-width="1.5"/>
        <text x="620" y="42" text-anchor="middle" fill="currentColor" font-size="13" font-weight="600">③ 自动拉起 Claude</text>
        <text x="620" y="62" text-anchor="middle" fill="#8899aa" font-size="11">API Token 配好即用</text>
      </svg>
      <p><b>怎么配：</b>在「设置 → 外部依赖安装」里选资源包（.fcpk），勾选所需项一键装（无网机器把资源包拷过去即可）。装好即用。<br>
      <b>API 接入：</b>打开「设置 → API 配置」，最上面是「<b>连接 AI</b>」向导——<b>选一家服务商、粘贴密钥</b>，点「连接并自动配置」。接口地址、各档位模型、上下文窗口、识图会自动配好并存成方案，不用再填别的。想用官方账号的，装好 CLI 后登录即可。<br>
      <b>提示：</b>还没连接 AI 时，工具会弹一条可点的通知，点它直达这个向导。之后每个会话页签就是一个独立 AI，互不干扰。</p>
    </div>
    <div class="mn-step">
      <div class="mn-step-t"><b>2.</b> 配置识图 —— 让 AI 看懂你的截图</div>
      <svg class="mn-svg" viewBox="0 0 720 96" xmlns="http://www.w3.org/2000/svg">
        <rect x="10" y="18" width="170" height="56" rx="10" fill="none" stroke="#4f8fff" stroke-width="1.5"/>
        <rect x="30" y="30" width="44" height="32" rx="4" fill="none" stroke="#4f8fff" stroke-width="1.2"/>
        <circle cx="44" cy="40" r="4" fill="#4f8fff"/><path d="M 36 58 L 52 46 L 66 58" stroke="#4f8fff" stroke-width="1.2" fill="none"/>
        <text x="95" y="50" text-anchor="middle" fill="currentColor" font-size="12">截图拖进会话</text>
        <path d="M 190 46 H 300" stroke="#4f8fff" stroke-width="1.5"/>
        <rect x="308" y="18" width="120" height="56" rx="28" fill="none" stroke="#8957e5" stroke-width="1.5"/>
        <text x="368" y="50" text-anchor="middle" fill="currentColor" font-size="13" font-weight="600">AI 识图</text>
        <path d="M 436 46 H 546" stroke="#8957e5" stroke-width="1.5"/>
        <rect x="554" y="18" width="160" height="56" rx="10" fill="none" stroke="#3fb950" stroke-width="1.5"/>
        <text x="634" y="50" text-anchor="middle" fill="currentColor" font-size="12">分析结论 / 修改建议</text>
      </svg>
      <p><b>怎么配：</b>工具页点 <b>识图配置</b> 按钮（Claude 会话页输入区上方）→<br>
      ① 勾选「<b>启用识图</b>」；<br>
      ② 「识图模型」下拉选择一个多模态模型（如 glm-5.3-flash，带识图标记的都是）；<br>
      ③ 企业内网 / 自建网关用户：展开高级配置填专用 <b>端点 + 密钥</b>（留空自动跟随主会话 API）；<br>
      ④ 点「保存」——即改即生效，无需重启。<br>
      <b>智能通道：</b>真多模态模型（如 glm-5.3）AI 直接看图；非多模态模型自动走内置 MCP 识图通道——<b>切换模型无需改任何配置</b>，工具自动判定。<br>
      <b>用法：</b>把截图拖进会话输入框（或粘贴），AI 直接分析图内内容。</p>
    </div>
    <div class="mn-step">
      <div class="mn-step-t"><b>3.</b> 用 Agent Teams 派活 —— 一群 AI 帮你干活</div>
      <svg class="mn-svg" viewBox="0 0 720 110" xmlns="http://www.w3.org/2000/svg">
        <rect x="10" y="35" width="170" height="40" rx="8" fill="none" stroke="#4f8fff" stroke-width="1.5"/>
        <text x="95" y="60" text-anchor="middle" fill="currentColor" font-size="12">负责人会话（派活 · 汇总）</text>
        <path d="M 185 50 H 243" stroke="#8899aa" stroke-width="1.2" stroke-dasharray="5 4"/>
        <path d="M 243 62 H 185" stroke="#8899aa" stroke-width="1.2" stroke-dasharray="5 4"/>
        <rect x="250" y="35" width="140" height="40" rx="8" fill="none" stroke="#8957e5" stroke-width="1.5"/>
        <text x="320" y="60" text-anchor="middle" fill="currentColor" font-size="12">共享任务板</text>
        <path d="M 395 48 C 420 30 420 20 443 20" stroke="#8899aa" stroke-width="1.2" fill="none" stroke-dasharray="5 4"/>
        <path d="M 395 55 H 443" stroke="#8899aa" stroke-width="1.2" fill="none" stroke-dasharray="5 4"/>
        <path d="M 395 62 C 420 80 420 90 443 92" stroke="#8899aa" stroke-width="1.2" fill="none" stroke-dasharray="5 4"/>
        <rect x="450" y="6" width="260" height="28" rx="8" fill="none" stroke="#4f8fff" stroke-width="1.2"/>
        <text x="580" y="25" text-anchor="middle" fill="currentColor" font-size="12">实施者（改代码 · 跑验证）</text>
        <rect x="450" y="41" width="260" height="28" rx="8" fill="none" stroke="#8957e5" stroke-width="1.2"/>
        <text x="580" y="60" text-anchor="middle" fill="currentColor" font-size="12">设计者（只出方案，不动代码）</text>
        <rect x="450" y="76" width="260" height="28" rx="8" fill="none" stroke="#3fb950" stroke-width="1.2"/>
        <text x="580" y="95" text-anchor="middle" fill="currentColor" font-size="12">审核者（只读，PASS / FAIL）</text>
      </svg>
      <p><b>怎么用：</b>不用配置，默认开着——在会话里对 AI 说「组个团队，把这件事拆开做」就行。<br>
      ① 负责人会话（你直接对话的这个）在<b>共享任务板</b>上建任务、派成员；<br>
      ② 每个成员是一个<b>独立会话</b>，四种原型可选：<b>实施者</b>（改代码、跑验证）/ <b>设计者</b>（只出方案）/ <b>审核者</b>（只读，结论 PASS 或 FAIL）/ <b>探查者</b>（只读查代码与文档）；<br>
      ③ 成员各自认领、干活、汇报，做完的活可以派审核者把关，负责人等结果、汇总答复你；<br>
      ④ 点标题栏里的成员名就能切到那个成员的会话看它在干什么；右侧「<b>任务管理</b>」面板看任务板、成员与后台命令。<br>
      <b>子代理模型：</b>工具页左下角「<b>子代理模型</b>」可以指定小探查类子代理用哪个模型（每个 API 方案一份，留空跟随主会话）；团队成员默认跟随负责人，派发时可单独指定。<br>
      <b>成员上限：</b>同时在干活的成员最多 6 个。团队开关在输入卡上，关掉后这个会话回到单干。</p>
    </div>
    <div class="mn-sec"><b>提示</b></div>
    <p class="mn-tip">识图与子代理模型均支持按 API 方案独立配置（切方案各配各的）；识图配置即改即生效，子代理模型从下条消息起生效，都无需重启。</p>
  </div>
</div>
<script>
function pgSwitch(pg){
  document.querySelectorAll('.pgtab').forEach(function(b){ b.classList.toggle('on', b.dataset.pg === pg); });
  document.getElementById('pg-dl').style.display = pg === 'dl' ? '' : 'none';
  document.getElementById('pg-mn').style.display = pg === 'mn' ? '' : 'none';
}
</script>
<button class="btn ghost skinbtn" id="skin" title="切换界面风格">换肤</button>
<canvas id="fxCanvas"></canvas>
<div class="fx-glow"></div>
<script>
// ---- v2.3.6 背景特效（三皮肤差异化，用户定调「不能全是粒子」）----
// dark 璃青：粒子星野（鼠标推开）+ 辉光跟随
// paper 素白：墨晕拖尾——鼠标划过宣纸留下淡淡墨痕，慢慢晕开消散
// term 终端：数据雨——稀疏绿色字符列下落（克制的 Matrix）
(function(){
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  // 共用：鼠标辉光缓动跟随（三皮肤都有，颜色各异 CSS 已定）
  var tx=innerWidth/2, ty=innerHeight*0.3, cx=tx, cy=ty;
  addEventListener('mousemove', function(e){ tx=e.clientX; ty=e.clientY; }, {passive:true});
  (function glide(){
    cx += (tx-cx)*0.08; cy += (ty-cy)*0.08;
    document.documentElement.style.setProperty('--mx', cx+'px');
    document.documentElement.style.setProperty('--my', cy+'px');
    requestAnimationFrame(glide);
  })();
  var cv = document.getElementById('fxCanvas'), ctx = cv.getContext('2d');
  function resize(){ cv.width=innerWidth; cv.height=innerHeight; }
  resize(); addEventListener('resize', resize);
  var mouse={x:-999,y:-999,lx:-999,ly:-999};
  addEventListener('mousemove', function(e){ mouse.lx=mouse.x; mouse.ly=mouse.y;
    mouse.x=e.clientX; mouse.y=e.clientY; }, {passive:true});
  function skin(){ return document.body.dataset.skin; }

  // ---- 模式一 dark：粒子星野 ----
  var P=[], N=Math.min(46, Math.floor(innerWidth/30));
  for (var i=0;i<N;i++) P.push({x:Math.random()*cv.width, y:Math.random()*cv.height,
    vx:(Math.random()-.5)*.22, vy:(Math.random()-.5)*.22,
    r:Math.random()*1.6+.5, a:Math.random()*.5+.15});
  function fxDark(){
    for (var i=0;i<P.length;i++){ var p=P[i];
      var dx=p.x-mouse.x, dy=p.y-mouse.y, d2=dx*dx+dy*dy;
      if (d2<8100){ var d=Math.sqrt(d2)||1, f=(90-d)/90*.6; p.x+=dx/d*f; p.y+=dy/d*f; }
      p.x+=p.vx; p.y+=p.vy;
      if (p.x<-9)p.x=cv.width+9; if (p.x>cv.width+9)p.x=-9;
      if (p.y<-9)p.y=cv.height+9; if (p.y>cv.height+9)p.y=-9;
      ctx.beginPath(); ctx.arc(p.x,p.y,p.r,0,6.283);
      ctx.fillStyle='rgba(120,160,255,'+p.a+')'; ctx.fill();
    }
  }

  // ---- 模式二 paper：墨晕拖尾（鼠标在宣纸上划出墨痕，晕开淡出）----
  var ink=[];
  function fxPaper(){
    // 鼠标移动才产墨点（间距>7px 一个，带随机偏移像笔锋）
    var mdx=mouse.x-mouse.lx, mdy=mouse.y-mouse.ly;
    if (mdx*mdx+mdy*mdy>49){
      ink.push({x:mouse.x+(Math.random()-.5)*6, y:mouse.y+(Math.random()-.5)*6,
                r:2+Math.random()*3, life:1});
      mouse.lx=mouse.x; mouse.ly=mouse.y;
    }
    for (var i=ink.length-1;i>=0;i--){ var k=ink[i];
      k.life-=0.006;                       // 慢慢消散
      k.r+=0.06;                           // 墨在纸里晕开
      if (k.life<=0){ ink.splice(i,1); continue; }
      ctx.beginPath(); ctx.arc(k.x,k.y,k.r,0,6.283);
      ctx.fillStyle='rgba(70,60,45,'+(k.life*0.10).toFixed(3)+')'; ctx.fill();
    }
    if (ink.length>140) ink.splice(0, ink.length-140);
  }

  // ---- 模式三 term：数据雨（稀疏字符列，克制下落）----
  var CH='01<>/{}[]#$%&*+=?'; 
  var rain=[];
  (function mkRain(){ var cols=Math.floor(innerWidth/90);   // 90px 一列，很稀
    for (var i=0;i<cols;i++) rain.push({x:i*90+20, y:Math.random()*-innerHeight,
      v:1.2+Math.random()*1.6, len:5+Math.floor(Math.random()*7), t:0});
  })();
  function fxTerm(){
    ctx.font='12px Consolas,monospace';
    for (var i=0;i<rain.length;i++){ var rp=rain[i];
      rp.y+=rp.v; rp.t++;
      for (var j=0;j<rp.len;j++){ var y=rp.y-j*14;
        if (y<-14||y>cv.height+14) continue;
        var a=(1-j/rp.len)*(j===0?0.9:0.45);   // 头亮尾淡
        ctx.fillStyle='rgba(74,246,38,'+a+')';
        ctx.fillText(CH[(i*7+j*3+rp.t)%CH.length|0], rp.x, y);
      }
      if (rp.y-rp.len*14>cv.height){ rp.y=-Math.random()*300; rp.v=1.2+Math.random()*1.6; }
    }
  }

  (function loop(){
    ctx.clearRect(0,0,cv.width,cv.height);
    var s=skin();
    if (s==='paper') fxPaper();
    else if (s==='term') fxTerm();
    else fxDark();
    requestAnimationFrame(loop);
  })();
})();

// ---- 三套皮肤切换（登录页/门户页共用逻辑，选择存 localStorage）----
const SKINS=[['dark','璃青'],['paper','素白'],['term','终端']];
let _fcCur=localStorage.getItem('fc_skin')||'dark';
if(!SKINS.some(s=>s[0]===_fcCur))_fcCur='dark';
function _fcSkinApply(){document.body.dataset.skin=_fcCur;
  const b=document.getElementById('skin');if(b)b.textContent=SKINS.find(s=>s[0]===_fcCur)[1];}
_fcSkinApply();
document.getElementById('skin').onclick=()=>{
  _fcCur=SKINS[(SKINS.findIndex(s=>s[0]===_fcCur)+1)%SKINS.length][0];
  localStorage.setItem('fc_skin',_fcCur);_fcSkinApply();};
const fmtSize=n=>n>=1073741824?(n/1073741824).toFixed(2)+' GB'
  :n>=1048576?(n/1048576).toFixed(1)+' MB':(n/1024).toFixed(0)+' KB';
const fmtTs=ms=>{const d=new Date(ms);return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')
  +'-'+String(d.getDate()).padStart(2,'0')+' '+String(d.getHours()).padStart(2,'0')
  +':'+String(d.getMinutes()).padStart(2,'0')};
const esc=s=>String(s||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function load(){
  try{
    const j=await(await fetch('/api/versions')).json();
    if(!j.ok){location.replace('/');return}
    const el=document.getElementById('body');
    if(!j.items.length){el.innerHTML='<div class="card empty">还没有发布过版本——发布者跑一次打包.bat 再来</div>';return}
    const top=j.items[0];
    let h='<div class="card hero"><div class="lab">LATEST RELEASE · 最新版本</div>'
      +'<div style="display:flex;align-items:center;gap:14px;flex-wrap:wrap"><h2>v'+esc(top.version)+'</h2>'
      +'<span class="badge">LATEST</span></div>'
      +'<div class="meta"><span>'+fmtTs(top.mtime)+'</span><span>'+fmtSize(top.size)+'</span>'
      +((top.sha256||top.sha1)?'<span class="sha" title="'+esc(top.sha256||top.sha1)+'">'+(top.sha256?'sha256 ':'sha1 ')+esc((top.sha256||top.sha1).slice(0,12))+'…</span>':'')+'</div>'
      +(top.notes?mdRender(top.notes,'notes')
        :'<div class="notes plain" style="color:var(--muted)">（本版未写更新说明——发布者在 docs/release-notes/notes-v&lt;版本&gt;.md 写好后再发布，说明会随版本带上）</div>')
      +'<div class="row"><button class="btn" data-dl="'+top.url+'" data-n="'+esc(top.file)+'">下载安装包</button>'
      +'<span data-dlst style="font-size:12px;color:var(--muted)">运行即安装；已经装过的机器运行它就是升级</span></div></div>';
    // 离线资源包独立卡片（用户定调「离线包和实际包分开」）：不是应用版本，
    // 不占 hero、不进更新日志；包名不带版本号——内容与工具版本无关
    if(j.offline&&j.offline.url){
      h+='<div class="card" style="padding:16px 22px;margin-bottom:28px;display:flex;align-items:center;gap:16px;flex-wrap:wrap">'
        +'<div style="flex:1;min-width:240px">'
        +'<div style="font-size:14px;font-weight:650">离线资源包'
        +'<span style="font-size:11px;font-weight:400;color:var(--muted);margin-left:8px">OFFLINE PKG</span></div>'
        +'<div style="font-size:12px;color:var(--muted);margin-top:5px">'+fmtTs(j.offline.mtime)+' · '+fmtSize(j.offline.size)
        +(j.offline.subset
          ? ' · <b style="color:#e8a33d">子集包——只含部分资源，不能用于全新机器</b>，请让发布者上传完整资源包'
          : (j.offline.format==='fcpk'
            ?' · 无外网机器部署资源（WebView2 / .NET / Node / Git / claude-code / Python 依赖 / OnlyOffice），加密资源包，<b style="color:var(--fg)">须用工具安装（双击打不开）</b>'
            :' · 无外网机器部署资源（Git / Node / claude-code / Python 依赖），与工具版本无关'))
        +(j.offline.derived
          ? '<br><b style="color:#e8a33d">这是派生/留档包（副本、改名版本或备份），可能不是最新完整包</b>'
          : '')
        +'</div></div>'
        +'<button class="btn" data-dl="'+esc(j.offline.url)+'" data-n="'+esc(j.offline.file)+'" style="flex-shrink:0">下载'+(j.offline.format==='fcpk'?'资源包':'离线包')+'</button></div>';
    }
    const rest=j.items.slice(1);
    if(rest.length){
      // 历史更新日志默认收起（用户定调「只有点开才显示」）：标题条兼开关，
      // 默认页面只呈现最新版大卡 + 离线资源包，点标题才展开历史条目
      h+='<div id="hlog" title="点击展开/收起历史更新日志" style="font-size:12px;color:var(--muted);letter-spacing:2px;margin:26px 0 12px;cursor:pointer;user-select:none">▸ 更新日志 · 历史版本 '+rest.length+' 条</div>'
        +'<div class="vlist" id="hlogList" style="display:none">';
      for(const it of rest){
        h+='<div class="card vitem" style="align-items:flex-start"><div class="vmain">'
          +'<div class="vname">v'+esc(it.version)
          +' <span style="font-size:11px;font-weight:400;color:var(--muted);margin-left:6px">'
          +(it.file?fmtTs(it.mtime):'历史回溯')+'</span></div>'
          +(it.notes?mdRender(it.notes,'notes','style="margin-top:8px;font-size:12.5px"')
            :'<div class="vmeta" style="margin-top:6px">（该版无记录说明）</div>')
          +'</div></div>';
      }
      h+='</div>';
    }
    el.innerHTML=h;
    const hlog=document.getElementById('hlog'), hlist=document.getElementById('hlogList');
    if(hlog) hlog.onclick=()=>{
      const open=hlist.style.display!=='none';
      hlist.style.display=open?'none':'';
      hlog.textContent=(open?'▸':'▾')+' 更新日志 · 历史版本 '+rest.length+' 条';
    };
  }catch(e){document.getElementById('body').innerHTML=
    '<div class="card empty">加载失败：'+esc(e)+'</div>'}
}
// v2.2.1 下载走 fetch→Blob→a.download：Chrome/Edge 对 HTTP（非 HTTPS）
// 站点的可执行文件下载默认静默拦截（insecure download blocking），直接
// <a href> 点击毫无反应（用户两次实锤）。Blob 是页面内本地生成，不受该
// 策略限制；fetch 失败（网络异常）兜底退回导航式让浏览器给提示条。
el_body=document.getElementById('body');
el_body.addEventListener('click', async (e)=>{
  const b=e.target.closest('[data-dl]');
  if(!b) return;
  const url=b.dataset.dl, name=b.dataset.n||'download.exe';
  const st=document.querySelector('[data-dlst]');
  const old=b.textContent;
  b.disabled=true; b.textContent='下载中…';
  if(st) st.textContent='正在拉取 '+name+' …';
  try{
    const r=await fetch(url);
    if(!r.ok) throw new Error('HTTP '+r.status);
    const blob=await r.blob();
    const u=URL.createObjectURL(blob);
    const a=document.createElement('a');
    a.href=u; a.download=name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(()=>URL.revokeObjectURL(u), 60000);
    // 2026-11-24 工具内 AI 实测：壳里没有下载列表，不能说「浏览器下载列表可见」
    // （AI 照着这句汇报，用户却哪儿都找不到）。且 Blob 路线下走到这里数据已在
    // 内存，是「已下载完」。页面分不清自己开在哪，所以不对保存位置做任何断言：
    // AI 浏览器里文件自动存进数据目录的 download 文件夹（AI 用 browser_downloads
    // 查真实路径）；系统浏览器里看它自己的下载记录
    if(st) st.textContent='已下载完成 '+name;
  }catch(err){
    if(st) st.textContent='浏览器下载失败，尝试直接打开…';
    location.href=url;
  }
  b.disabled=false; b.textContent=old;
});
document.getElementById('out').onclick=async()=>{
  try{await fetch('/api/logout',{method:'POST'})}catch(_){}
  location.replace('/');
};
load();
</script></body></html>"""


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------
class _Handler(BaseHTTPRequestHandler):
    # 类属性由 start() 注入（handler 每请求新建实例，闭包不可用）
    root = ""

    # ---- 工具方法 ----
    def _cookie_token(self):
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "fc_token":
                return v
        return ""

    def _session_ok(self):
        tok = self._cookie_token()
        exp = _sessions.get(tok)
        if exp is None or exp < time.time():
            _sessions.pop(tok, None)
            return False
        return True

    def _text(self, code, body, ctype="text/plain; charset=utf-8", extra=None):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj, extra=None):
        self._text(code, json.dumps(obj, ensure_ascii=False),
                   "application/json; charset=utf-8", extra)

    def _file(self, path, ctype):
        try:
            size = os.path.getsize(path)
            # 对抗审 P2：706MB 资源包无断点续传——断线从零重来。支持
            # Range: bytes=start-end / bytes=start-（206 + Content-Range）
            rng = (self.headers.get("Range") or "").strip()
            m = re.match(r"bytes=(\d+)-(\d*)$", rng) if rng else None
            if m:
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
                # 对抗审二轮 P3-1：反转区间/越界起点一律 416（曾算出负长度）
                if start >= size or end < start:
                    self._text(416, '{"ok":false,"err":"range not satisfiable"}',
                               "application/json; charset=utf-8")
                    return
                end = min(end, size - 1)
                self.send_response(206)
                self.send_header("Content-Range",
                                 "bytes %d-%d/%d" % (start, end, size))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Content-Disposition",
                                 "attachment; filename=download.bin; "
                                 "filename*=UTF-8''%s"
                                 % quote(os.path.basename(path)))
                self.end_headers()
                if self.command != "HEAD":
                    with open(path, "rb") as f:
                        f.seek(start)
                        left = end - start + 1
                        while left > 0:
                            chunk = f.read(min(1 << 18, left))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            left -= len(chunk)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Accept-Ranges", "bytes")
            # manifest 短缓存（发布后 1 分钟内必见）；exe 长缓存（文件名含版本号，内容不可变）
            self.send_header("Cache-Control",
                             "max-age=%d" % (_MAX_AGE if ctype.startswith("application/json")
                                             else 3600))
            # 浏览器直接打开 → 下载而不是尝试执行；中文文件名走 RFC 5987
            self.send_header("Content-Disposition",
                             "attachment; filename=download.bin; filename*=UTF-8''%s"
                             % quote(os.path.basename(path)))
            self.end_headers()
            with open(path, "rb") as f:
                while True:
                    chunk = f.read(1 << 18)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass   # 客户端中断（下载取消/工具端断开），正常
        except Exception as e:
            try:
                self._text(500, str(e)[:200])
            except Exception:
                pass

    # ---- GET ----
    def do_GET(self):
        root = _Handler.root or _releases_dir()
        raw = self.path.split("?", 1)[0].split("#", 1)[0]
        name = unquote(raw.lstrip("/"))

        if name in ("", "index.html"):
            # Host 头自带端口（ip:port）——直接用；缺失才自拼（v2.3.2 修
            # 端口重复 bug：Host 含端口时再拼 :PORT 得出 :8765:8765，用户实锤）
            host = self.headers.get("Host") or "%s:%d" % (_lan_ip(), PORT)
            url = "http://%s/" % host
            icon = "data:image/png;base64," + _app_icon_b64()
            if self._session_ok():
                page = (_PORTAL_HTML.replace("__CSS__", _CSS)
                        .replace("__MDBOOT__", _MD_BOOT)
                        .replace("__URL__", _esc(url))
                        .replace("__ICON__", icon))
                self._text(200, page, "text/html; charset=utf-8")
            else:
                page = (_LOGIN_HTML.replace("__CSS__", _CSS)
                        .replace("__DEFPWD__", _DEFAULT_PWD)
                        .replace("__ICON__", icon))
                self._text(200, page, "text/html; charset=utf-8")
            return

        if name == "api/versions":
            if not self._session_ok():
                self._json(401, {"ok": False, "err": "未登录"})
                return
            items = _versions()
            # sha256 / sha1 只在 manifest（最新版）——历史版没有，不现算（发布目录可能
            # 几十个包）。sha256 是同事端在线升级校验用的那个
            try:
                with open(os.path.join(root, "manifest.json"), encoding="utf-8") as f:
                    m = json.load(f)
                for it in items:
                    if it["version"] == str(m.get("version")):
                        it["sha256"] = str(m.get("sha256") or "")
                        it["sha1"] = str(m.get("sha1") or "")
            except Exception:
                pass
            self._json(200, {"ok": True, "items": items,
                             "offline": _offline_pkg()})
            return

        if name == "manifest.json":
            p = _safe_path(root, name)
            if p and os.path.isfile(p):
                self._file(p, "application/json")
            else:
                self._text(404, "not found")
            return

        # v3.5.290（工具说明书 tab）：配置教程截图（manual/*.png，登录态
        # 可见；_safe_path 防穿越；只放行 png）
        if name.startswith("manual/"):
            if not self._session_ok():
                self._text(401, "not found")
                return
            p = _safe_path(root, name)
            if p and os.path.isfile(p) and p.lower().endswith(".png"):
                self._file(p, "image/png")
            else:
                self._text(404, "not found")
            return

        # a352R：门户更新说明按 Markdown 渲染所需的库（vendor 里已有，
        # 不额外引入依赖）。不做登录校验——静态 JS，无敏感信息；读不到
        # 返回 404，页面脚本自动降级成纯文本。
        if name == "vendor/markdown-it.min.js":
            p = _md_lib_path()
            if p:
                self._file(p, "application/javascript; charset=utf-8")
            else:
                self._text(404, "not found")
            return

        # 版本包文件：manifest/整包下载双通道共用，不做登录校验
        # （同事工具无浏览器态；完整性由 manifest sha1 保证）
        # a333R（第4轮 P1-1，实测死链）：这里漏了 lower——_offline_pkg 能把
        # `…-资源包.FCPK` 认成主包并在门户展示，但点下载必 404。
        if name.lower().endswith((".zip", ".exe", ".fcpk")):
            p = _safe_path(root, name)
            if p and os.path.isfile(p):
                self._file(p, "application/octet-stream")
                return
        self._text(404, "not found")

    # ---- POST ----
    def do_POST(self):
        raw = self.path.split("?", 1)[0].lstrip("/")
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(n, 4096)).decode("utf-8")) if n else {}
        except Exception:
            body = {}
        # a238 P3：JSON 数组/字符串顶替对象时 (body or {}).get 抛 AttributeError →
        # BaseHTTPRequestHandler 打 traceback；统一归一到 dict
        if not isinstance(body, dict):
            body = {}
        if raw == "api/login":
            time.sleep(0.3)   # 轻微节流：暴力试密码的成本下限
            # a238 P3：常数时间比较（secrets.compare_digest）
            _pw = str(body.get("password") or "")
            if not secrets.compare_digest(_pw, _portal_password()):
                self._json(401, {"ok": False, "err": "密码不对"})
                return
            tok = secrets.token_urlsafe(24)
            # a238 P3：登录路径顺手清过期 token（字典长开服务无界增长）
            _now = time.time()
            for k in [k for k, exp in _sessions.items() if exp < _now]:
                _sessions.pop(k, None)
            _sessions[tok] = _now + _SESSION_TTL
            self._json(200, {"ok": True}, [("Set-Cookie",
                          "fc_token=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d"
                          % (tok, _SESSION_TTL))])
            return
        if raw == "api/logout":
            _sessions.pop(self._cookie_token(), None)
            self._json(200, {"ok": True}, [("Set-Cookie",
                          "fc_token=; Path=/; Max-Age=0")])
            return
        self._json(404, {"ok": False, "err": "not found"})

    def log_message(self, fmt, *args):
        pass   # 静默：不刷屏（下载日志无价值）


_server = None
_lock = threading.Lock()


def is_running():
    return _server is not None


def start():
    """按需拉起（幂等）。返回 (ok, msg)。"""
    global _server
    with _lock:
        if _server is not None:
            return True, "已在运行"
        root = _releases_dir()
        if not os.path.isdir(root):
            return False, "发布目录不存在：%s（先跑一次打包.bat）" % root
        _Handler.root = root
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", PORT), _Handler)
        except OSError as e:
            return False, "端口 %d 起不来（被占用/防火墙拒）：%s" % (PORT, e)
        srv.daemon_threads = True
        _server = srv
        threading.Thread(target=srv.serve_forever, daemon=True,
                         name="update-server").start()
        return True, "http://%s:%d/ （发布目录 %s）" % (_lan_ip(), PORT, root)


def stop():
    global _server
    with _lock:
        srv, _server = _server, None
    if srv is not None:
        # v2.2.1 同步收尾（原异步 shutdown）：热重载要立刻重新 bind 同端口，
        # 等旧 listener 干净退出再返回
        # a238 P2（第5轮A1）：BaseServer.shutdown 签名是 (self)——传 timeout=
        # 必抛 TypeError 且被 except 吞掉，serve_forever 线程从未被真正停过，
        # 热重载 rebind 撞旧线程的「端口被占用」假报错由此而来
        try:
            srv.shutdown()
        except Exception:
            pass
        try:
            srv.server_close()
        except Exception:
            pass


def status():
    """设置页显示用：运行态 + 同事升级地址 + 已发布版本。
    code_ver=本模块代码版本（_APP_VER）：热重载后随之变化，发布者开关一次
    即可肉眼确认新代码已生效。"""
    base = {"code_ver": _APP_VER, "port": PORT,
            "dir": _releases_dir(), "lan_ip": _lan_ip()}
    if _server is None:
        return {"running": False, **base}
    m = None
    try:
        with open(os.path.join(_releases_dir(), "manifest.json"),
                  encoding="utf-8") as f:
            m = json.load(f)
    except Exception:
        pass
    return {"running": True, **base,
            "published": (m or {}).get("version") or "",
            "url": "http://%s:%d/" % (_lan_ip(), PORT)}
