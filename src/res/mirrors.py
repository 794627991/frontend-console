# -*- coding: utf-8 -*-
"""在线安装镜像源注册表（a595 二批，用户定调「镜像要多、可自选、默认加速」）。

为什么独立成模块：镜像档位同时被四处消费——claude_setup 的下载器（node/git
安装器）、_npm_install_global / codegraph 分支（npm registry）、install_online
的 pydeps 分支（pip index）、net_check 预检（探测口径必须与真实下载源一致）。
注册表放一处，任何一处改判据都不会分裂成「预检说通、下载走另一条」。

档位（config.json 的 `online_mirror` 键，用户在 设置→外部依赖安装 选择）：
  auto      默认——国内镜像优先、官方兜底（每通道取首选镜像，见 _PREFERRED）
  official  官方直连优先、镜像兜底（外网无障碍机器）
  off       纯官方直连（镜像完全不参与）
  <pid>     指定服务商优先；该家没覆盖的通道回退 auto 行为

pip / npm / node_bin / git_bin 四个通道的镜像 URL 均 2026-11-16 curl 实测 200/302（含
node msi/zip 与 git exe 的完整路径拼接）；后加的三个通道（python_embed / github_rel /
libreoffice，2026-11-30 起）见各自条目的注释。换 URL 前必须重测——仓库铁律
（_GIT_URL 曾 404 的教训）。
"""

# 服务商 → 各通道镜像基址（None = 该家不镜像此通道）
_PROVIDERS = {
    "npmmirror": {"name": "淘宝 npmmirror",
                  "pip": None,
                  "npm": "https://registry.npmmirror.com",
                  "node_bin": "https://registry.npmmirror.com/-/binary/node",
                  "git_bin": "https://registry.npmmirror.com/-/binary/git-for-windows",
                  "python_embed": "https://registry.npmmirror.com/-/binary/python"},
    "tencent":   {"name": "腾讯云",
                  "pip": "https://mirrors.cloud.tencent.com/pypi/simple/",
                  "npm": "https://mirrors.cloud.tencent.com/npm/",
                  "node_bin": "https://mirrors.cloud.tencent.com/nodejs-release",
                  "git_bin": None,
                  "libreoffice": "https://mirrors.cloud.tencent.com/libreoffice/libreoffice"},
    "huawei":    {"name": "华为云",
                  "pip": "https://mirrors.huaweicloud.com/repository/pypi/simple",
                  "npm": "https://mirrors.huaweicloud.com/repository/npm/",
                  "node_bin": "https://mirrors.huaweicloud.com/nodejs",
                  # Git 免安装版（PortableGit）的镜像（2026-12-05 实测 206，字节数与官方一致）；
                  # 腾讯云、阿里云没有这个目录
                  "git_bin": "https://mirrors.huaweicloud.com/git-for-windows",
                  "python_embed": "https://mirrors.huaweicloud.com/python"},
    "aliyun":    {"name": "阿里云",
                  "pip": "https://mirrors.aliyun.com/pypi/simple/",
                  "npm": None,
                  "node_bin": "https://mirrors.aliyun.com/nodejs-release",
                  "git_bin": None},
    "tuna":      {"name": "清华 TUNA",
                  "pip": "https://pypi.tuna.tsinghua.edu.cn/simple",
                  "npm": None, "node_bin": None, "git_bin": None},
    "ustc":      {"name": "中国科大",
                  "pip": "https://mirrors.ustc.edu.cn/pypi/simple/",
                  "npm": None, "node_bin": None, "git_bin": None},
    "bfsu":      {"name": "北京外国语",
                  "pip": "https://mirrors.bfsu.edu.cn/pypi/web/simple/",
                  "npm": None, "node_bin": None, "git_bin": None},
    # GitHub Releases 文件的加速中转（2026-11-30 加入，用户令 D29）。qpdf / pandoc /
    # poppler 只有 GitHub 一个来源，国内直连时通时断（2026-11-30 实测：同一个地址
    # 连续 5 次全败，过一会儿 5 次全通；npmmirror 等正规镜像站不收录它们）。
    # 中转站是第三方，内容可信度靠校验值把关：**只有登记了 sha256 的下载才走它**
    # （见 res_install.doc_online_urls）。
    #
    # 首选与备选（2026-12-01 用与产品相同的 Python 栈实测，用户令「一定优先国内
    # 镜像」）：原先首选的 gh-proxy.com 在用户的网络里每次都报
    # CERTIFICATE_VERIFY_FAILED: Missing Authority Key Identifier——查实是网络里的
    # 深信服上网行为管理（证书签发者 SANGFOR-AC）对这个域名做了 HTTPS 解密，重签
    # 的证书没有 AKI 扩展，Python 自带的 OpenSSL 3.5 严格校验直接拒绝；ghfast.top、
    # gh.ddlc.top、gh.con.sh、ghps.cc、ghproxy.cc 同样被解密。三个 GitHub 文件因此
    # 全部回退官方直连，「优先国内镜像」落空。ghproxy.net 证书正常、可达，三个
    # 文件都在，总字节数与官方一致（qpdf 28,183,147、poppler 43,709,956）。
    # 它在 11-30 的探测里是不通的——这类站随时间、随网络变，所以两个都登记、
    # 逐个试，而不是只留一个。清华 / 华为云 / 中科大的 github-release 镜像目录、
    # 淘宝的二进制镜像都不收录这三个项目（华为云返回的是网页，不是文件）。
    "ghproxy":  {"name": "GitHub 加速 ghproxy.net",
                 "pip": None, "npm": None, "node_bin": None, "git_bin": None,
                 "github_rel": "https://ghproxy.net/https://github.com",
                 # 同一通道的备用前缀：紧跟在主前缀之后、官方之前（见 github_release_urls）
                 "github_rel_alt": ["https://gh-proxy.com/https://github.com"]},
}
# LibreOffice 通道只登记腾讯云（2026-11-30 真实下载实测）：清华、中科大、北外的
# 高校镜像站对真实下载请求一律返回 403（只对探测请求头放行，光发 HEAD 会误判成
# 可用——当初就是凭探测把它们当成首选的），华为云那条返回的是网页，阿里云、网易
# 没有这个文件。腾讯云走代理和不经代理都是 0.3 秒左右，文件大小与官方一致。
# 后来加的通道（python_embed / github_rel / libreoffice）：老服务商的条目里没有这几个
# 键，统一补成 None——describe() 与各 *_urls 都是按通道名直接索引的
for _p in _PROVIDERS.values():
    for _ch in ("python_embed", "github_rel", "libreoffice"):
        _p.setdefault(_ch, None)

# auto 档每通道的首选镜像（国内实测最稳的组合）。
# pip 的首选从清华换成腾讯云（2026-12-05，用户令「尽可能全部国内镜像」+ 要开箱即用）：
# 高校镜像站（清华 / 中科大 / 北外）对**真实的包文件**请求一律返回 403——只对探测
# 请求放行，光发 HEAD 会误判成可用。pip 装到一半撞上 403 就是失败换源，小白用户看到
# 的就是「装不上」。云厂商的镜像没有这个问题。三个高校站在 _order 里一律排到最后。
_PREFERRED = {"pip": "tencent", "npm": "npmmirror",
                "node_bin": "npmmirror", "git_bin": "npmmirror",
                "python_embed": "npmmirror", "github_rel": "ghproxy", "libreoffice": "tencent"}
# 真实包文件会 403 的服务商：任何档位下都排在其它镜像之后（官方之前）
_UNRELIABLE = ("tuna", "ustc", "bfsu")

_CHANNEL_NAMES = {"pip": "pip 依赖", "npm": "npm 包",
                  "node_bin": "Node 安装器", "git_bin": "Git 安装器",
                  "python_embed": "嵌入式 Python", "github_rel": "GitHub Releases 文件",
                  "libreoffice": "LibreOffice 安装包"}

_OFFICIAL = {"pip": "https://pypi.org/simple",
             "npm": "https://registry.npmjs.org",
             "node_bin": "https://nodejs.org/dist",
             "git_bin": "https://github.com/git-for-windows/git/releases/download",
             # 文档工具的三个通道（2026-11-30，用户令 D29）
             "python_embed": "https://www.python.org/ftp/python",
             "github_rel": "https://github.com",
             "libreoffice": "https://download.documentfoundation.org/libreoffice"}

MODES = ("auto", "official", "off")


def mode_ids():
    """全部合法档位 id（auto/official/off + 服务商 pid）——API 校验用。"""
    return set(MODES) | set(_PROVIDERS)


def mode():
    """当前档位。config 读不到/非法值一律回 auto（默认镜像优先）。"""
    try:
        from src.app_state import _load_config
        m = (_load_config().get("online_mirror") or "auto").strip()
    except Exception:
        return "auto"
    return m if (m in MODES or m in _PROVIDERS) else "auto"


def options():
    """前端下拉的完整选项表 [{id, name}]（auto/official/off + 服务商）。"""
    out = [{"id": "auto", "name": "智能·镜像优先（推荐）"},
           {"id": "official", "name": "官方直连优先（镜像兜底）"},
           {"id": "off", "name": "纯官方直连（不走镜像）"}]
    out += [{"id": pid, "name": p["name"] + " 优先"} for pid, p in _PROVIDERS.items()]
    return out


def _order(channel, official_url, prov_urls):
    """按档位排出该通道的候选 URL（首位=首选，官方恒在列兜底）。

    prov_urls: {pid: url}——该通道有镜像的服务商。
    """
    m = mode()
    if m == "off":
        return [official_url]
    if m == "official":
        return [official_url] + _others(prov_urls, None)
    if m in prov_urls:
        return [prov_urls[m], official_url] + _others(prov_urls, m)
    # auto（或指定服务商不覆盖此通道 → 回退 auto 行为）
    pref = _PREFERRED.get(channel)
    ordered = []
    if pref and pref in prov_urls:
        ordered.append(prov_urls[pref])
    ordered += _others(prov_urls, pref)
    ordered.append(official_url)
    return ordered


def _others(prov_urls, skip):
    """除 skip 以外的镜像，按「可靠的在前、真实包文件会 403 的在后」排。"""
    rest = [(pid, u) for pid, u in prov_urls.items() if pid != skip]
    rest.sort(key=lambda pu: pu[0] in _UNRELIABLE)      # 稳定排序：只把不可靠的挪到最后
    return [u for _pid, u in rest]


def pip_index_list():
    """pip -i 候选（有序）。"""
    return _order("pip", _OFFICIAL["pip"],
                  {pid: p["pip"] for pid, p in _PROVIDERS.items() if p["pip"]})


def npm_registry_list():
    """npm --registry 候选（有序）。"""
    return _order("npm", _OFFICIAL["npm"],
                  {pid: p["npm"] for pid, p in _PROVIDERS.items() if p["npm"]})


def node_bin_urls(ver_dir, fname):
    """Node 安装器候选（有序）：ver_dir 如 v24.19.0，fname 如 node-v24.19.0-x64.msi。"""
    official = "%s/%s/%s" % (_OFFICIAL["node_bin"], ver_dir, fname)
    provs = {pid: "%s/%s/%s" % (p["node_bin"], ver_dir, fname)
             for pid, p in _PROVIDERS.items() if p["node_bin"]}
    return _order("node_bin", official, provs)


def git_bin_urls(tag, fname):
    """Git 安装器候选（有序）：tag 如 v2.55.0.windows.5，fname 如 Git-2.55.0.5-64-bit.exe。"""
    official = "%s/%s/%s" % (_OFFICIAL["git_bin"], tag, fname)
    provs = {pid: "%s/%s/%s" % (p["git_bin"], tag, fname)
             for pid, p in _PROVIDERS.items() if p["git_bin"]}
    return _order("git_bin", official, provs)


def docenv_python_urls(ver, fname):
    """嵌入式 Python 安装包候选（有序）：ver 如 3.12.10，fname 如 python-3.12.10-embed-amd64.zip。"""
    official = "%s/%s/%s" % (_OFFICIAL["python_embed"], ver, fname)
    provs = {pid: "%s/%s/%s" % (p["python_embed"], ver, fname)
             for pid, p in _PROVIDERS.items() if p["python_embed"]}
    return _order("python_embed", official, provs)


def github_release_urls(repo_path):
    """GitHub Releases 文件候选（有序）：repo_path 如 qpdf/qpdf/releases/download/v12.4.2/x.zip。

    每个服务商的备用前缀（github_rel_alt）紧跟在它的主前缀之后——主前缀不通或
    被解密时马上换下一个。官方排在哪由档位决定：智能档在最后兜底，官方优先档在
    首位（后面才是主前缀、备用前缀）。"""
    official = "%s/%s" % (_OFFICIAL["github_rel"], repo_path)
    provs = {pid: "%s/%s" % (p["github_rel"], repo_path)
             for pid, p in _PROVIDERS.items() if p["github_rel"]}
    out = []
    for u in _order("github_rel", official, provs):
        out.append(u)
        for pid, main in provs.items():
            if u == main:
                out += ["%s/%s" % (alt, repo_path)
                        for alt in (_PROVIDERS[pid].get("github_rel_alt") or ())]
    return out


def libreoffice_urls(rel_path):
    """LibreOffice 安装包候选（有序）：rel_path 如 stable/26.8.3/win/x86_64/LibreOffice_x.msi。"""
    official = "%s/%s" % (_OFFICIAL["libreoffice"], rel_path)
    provs = {pid: "%s/%s" % (p["libreoffice"], rel_path)
             for pid, p in _PROVIDERS.items() if p["libreoffice"]}
    return _order("libreoffice", official, provs)


def npm_tarball_urls(rel):
    """npm 平台包的下载候选（有序）：rel 是相对 registry 根的包路径，如
    @anthropic-ai/claude-code-win32-x64/-/claude-code-win32-x64-2.1.337.tgz。
    各家镜像的 tarball 路径与官方一致，只换根（2026-12-05 实测 npmmirror / 腾讯云 /
    华为云对 Claude CLI 与 codegraph 的平台包都是 206，字节数与官方一致）。"""
    official = "%s/%s" % (_OFFICIAL["npm"], rel)
    provs = {pid: "%s/%s" % (p["npm"].rstrip("/"), rel)
             for pid, p in _PROVIDERS.items() if p["npm"]}
    return _order("npm", official, provs)


def catalog_urls(channel, rel):
    """依赖清单（catalog）里一项的下载候选：通道 + 相对官方根的路径 → 有序地址。
    官方恒在列兜底；智能档把它排在最后。"""
    if channel == "node_bin":
        ver_dir, _sep, fname = rel.partition("/")
        return node_bin_urls(ver_dir, fname)
    if channel == "git_bin":
        tag, _sep, fname = rel.partition("/")
        return git_bin_urls(tag, fname)
    if channel == "github_rel":
        return github_release_urls(rel)
    if channel == "libreoffice":
        return libreoffice_urls(rel)
    if channel == "npm":
        return npm_tarball_urls(rel)
    raise ValueError("没有这个下载通道：%r" % (channel,))


def describe():
    """当前镜像计划的人话（日志首行 / 设置页提示共用一份口径）。"""
    m = mode()
    if m == "off":
        return "镜像加速：已关闭（纯官方直连）"
    if m == "official":
        return "镜像加速：官方直连优先，失败自动换镜像"
    if m in _PROVIDERS:
        cov = [name for ch, name in _CHANNEL_NAMES.items() if _PROVIDERS[m][ch]]
        return "镜像加速：%s 优先（覆盖：%s；未覆盖通道回退智能）" % (
            _PROVIDERS[m]["name"], "、".join(cov) or "无")
    pref = "、".join("%s→%s" % (_CHANNEL_NAMES[ch], _PROVIDERS[p]["name"])
                     for ch, p in _PREFERRED.items())
    return "镜像加速：智能模式（%s · 微软下载走官方 fwlink）" % pref
