# -*- coding: utf-8 -*-
"""harness.launch_cfg —— 方案模型表与会话启动配置（多方案并存）。

用户令：填进去的每个方案里的任意模型，在任何会话里随时能切到用；多个
会话同时各用各家；一个会话同一时刻只用一家，子代理也用这一家的模型；重试代理全程
生效、切换无感。

做法：一个方案 = 一家供应商（端点、密钥、档位映射）加它自己的模型表；会话档案记着
自己选的「方案 · 模型」；进程启动时由这里算出它该用的端点、密钥、档位与窗口，经
--settings 覆盖文件下发（Claude Code 官方：--settings 的 env 优先于用户级 settings 的
同名变量；隔离探针实测成立，另见「没写的键不会被清」——所以两个凭据键都要写）。
于是全局 ~/.claude/settings.json 只剩「默认方案」一个角色：终端里的 claude、机器人、
没选过模型的会话读它，「设为默认」不再改写已有会话。

端点两种形态：
  · route   常态：经本机重试代理。入口地址带方案标签 http://127.0.0.1:37349/r/<标签>，
            代理按标签逐请求换成这一家的端点与密钥（net/proxy_core）。没有全局「当前
            上游」——多会话各用各家、会话切换时代理什么都不用做，429/5xx 重试与用量
            统计对所有方案生效
  · direct  代理没起来 / 用户在面板手动停了：直接写这一家的端点与密钥，功能照常，
            只是没有重试

窗口必须按模型下发：CLI 从 2.1.323 起对不认识的模型名默认按 1M 假定并据此压缩，
小窗口模型不告知就会涨到供应商报错才被动压缩。

本模块顶层只 import 域内的 model_table（模型表的纯函数，它不 import 任何域内模块）；
方案表在函数内取——claude_default 顶层 import model_table，本模块再在函数内 import
claude_default 读方案表，两边之间只有这一条延迟边。不许反过来让 claude_default
import 本模块（那是环，tests/test_module_graph.py 钉着）。
密钥只在返回值里经过，不落日志、不进指纹（env_fp 只出摘要）。"""
import hashlib
import json
import logging
import os

from src.core import capability as _cap

# 模型表的纯函数与常量在 model_table；这里原样转发调用方在用的那些——会话 / 路由
# 沿用 launch_cfg 这一个入口，不各自去认底座
from .model_table import (SLOT_KEYS, WINDOW_KEYS, FALLBACK_WINDOW,   # noqa: F401
                          COMPACT_LINE_PCT, CLI_WINDOW_MAX, WINDOW_1M, clamp_window,
                          bare, tag_of, profile_tag, same_model, _snapshot_env, _template_of,
                          profile_models, default_model, catalog_entry, model_window,
                          clean_models, window_tag, compact_pct, compact_line, warn_pct,
                          is_own_proxy_url, endpoint_of)

_log = logging.getLogger(__name__)
_WARNED = set()       # 坏的子代理模型指定只告警一次（launch_env 每条消息都会算）

PCT_KEY = "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"
DEFAULT_PCT = str(COMPACT_LINE_PCT)     # 压缩线定在窗口的 90%（用户令）
ROUTE_PREFIX = "/r/"


# ---- 方案表 ----------------------------------------------------------

# 方案表的进程内缓存（只给界面轮询用的那条路：窗口账本每几秒读一次）。键是文件的
# 修改时间 + 大小——文件一变就失效。路由回调与写方不走它：密钥换了、方案删了必须
# 下一个请求就生效（同毫秒内的等长改写靠大小兜不住，所以那边永远现读）。
_prof_cache = {"path": None, "key": None, "data": None}


def _profiles(cached=False):
    """整张方案表（claude_profiles.json）。读不出来当空表：调用方各自降级。"""
    try:
        from . import claude_default as cd
        p = cd._profiles_path()
    except Exception:
        return {}
    key = None
    if cached:
        try:
            st = os.stat(p)
            key = (st.st_mtime_ns, st.st_size)
        except OSError:
            key = None
        if key is not None and _prof_cache["path"] == p and _prof_cache["key"] == key:
            return _prof_cache["data"]
    try:
        d = cd._read_profiles()
    except Exception:
        return {}
    d = d if isinstance(d, dict) else {}
    if cached and key is not None:
        _prof_cache.update(path=p, key=key, data=d)
    return d


def profiles_stamp():
    """方案表文件此刻的样子（修改时间纳秒 + 大小）；读不到是空元组。只 stat、不读内容——给
    「起不来之后等方案变了再自动重试」这类退避当指纹用。"""
    try:
        from . import claude_default as cd
        st = os.stat(cd._profiles_path())
        return (st.st_mtime_ns, st.st_size)
    except Exception:
        return ()


def active_name(cached=False):
    """默认方案名（= 写在全局 settings.json 里的那一家）。空串 = 没有方案。"""
    return str(_profiles(cached).get("active") or "").strip()


def all_profiles(cached=False):
    """全部方案（方案表里填了的那些，原样）；读不出来是空列表。"""
    return [prof for prof in _profiles(cached).get("profiles") or [] if isinstance(prof, dict)]


def find_profile(name, cached=False):
    name = str(name or "").strip()
    if not name:
        return None
    profs = _profiles(cached).get("profiles") or []
    for prof in profs:
        if isinstance(prof, dict) and str(prof.get("name") or "") == name:
            return prof
    if not profs:
        return None
    # 拿着旧名来的、正好撞上这个方案在改名（方案表已是新名、会话档案还没改完）：在这份
    # 表里改找新名。找不到的话调用方会把它当成「方案已删」（发送前核对会把会话回落到
    # 默认方案，改名救不回来）。映射只在改名那一段里有内容，平时是空的
    try:
        from . import claude_default as cd
        new = str(cd._RENAMING.get(name) or "")
    except Exception:
        new = ""
    if not new or new == name:
        return None
    return next((prof for prof in profs
                 if isinstance(prof, dict) and str(prof.get("name") or "") == new), None)


def is_default_conn(conn, cached=False):
    """会话档案里的 conn 是不是「默认方案」。没选过（空）= 跟着默认方案走；显式选的
    正好是当前默认那一家也算。默认方案的会话走原来那条路（端点以全局 settings.json
    现值为准、压缩层可用、通用子代理模型用全局那一份），别的方案的会话各走各的。"""
    conn = str(conn or "").strip()
    return (not conn) or conn == active_name(cached)


def _profile_of_meta(meta, cached=True):
    """一份会话档案（会话对象不在内存时用：会话列表里的闲置会话）属于哪个方案：
    conn 为空 = 默认方案。找不到返回 None。"""
    meta = meta if isinstance(meta, dict) else {}
    name = str(meta.get("conn") or "").strip()
    return find_profile(name, cached) if name else find_profile(active_name(cached), cached)


def window_of_meta(meta, cached=True):
    """按会话档案算窗口：conn 为空 = 默认方案，model 为空 = 那个方案的默认模型。
    没有方案返回 0。"""
    prof = _profile_of_meta(meta, cached)
    if prof is None:
        return 0
    meta = meta if isinstance(meta, dict) else {}
    model = str(meta.get("model") or "").strip() or default_model(prof)
    return int(model_window(prof, model) or 0) if model else 0


def compact_base(prof):
    """方案自己设的压缩线——窗口的百分之几（None = 没设，按 90）。取值口径与 launch_env
    下发时用的同一个键（快照 env 的 CLAUDE_AUTOCOMPACT_PCT_OVERRIDE）：读不懂、或不在
    (0, 100) 里的都当没设，两边不分叉。给预警线用（model_table.warn_pct）。"""
    v = str(_snapshot_env(prof).get(PCT_KEY) or "").strip()
    try:
        f = float(v)
    except ValueError:
        return None
    return f if 0 < f < 100 else None


def compact_base_of_meta(meta, cached=True):
    """按会话档案取它那个方案的压缩线（None = 90）。"""
    prof = _profile_of_meta(meta, cached)
    return compact_base(prof) if prof is not None else None


# ---- 端点与密钥 -------------------------------------------------------

def _is_own_proxy(url):
    """方案快照里的 base_url 是不是自家代理入口（不是端点）。判据在 model_table
    （is_own_proxy_url），与 net/proxy 那一份同口径——tests/test_proxy_route.py 钉着。"""
    return is_own_proxy_url(url)


def real_base_url(prof):
    """这一家的真实端点（会话启动、代理路由回调用——跑在挂了能力表的进程里）。
    endpoint_of（在 model_table，设置页的方案列表也用它）之上只多一种情况：默认方案的
    快照存着自家代理入口、又没有模板地址——用代理记下的直连网关（那是它真实用过的
    那一个）。"""
    base = endpoint_of(prof)
    if base or str((prof or {}).get("name") or "") != active_name():
        return base
    try:
        u = _cap.lookup("net", "proxy").saved_direct_url()
    except Exception:
        u = ""
    return u if (u and not _is_own_proxy(u)) else base


def credential(prof):
    """这一家的密钥与发法：("bearer", 密钥) → Authorization: Bearer；
    ("x-api-key", 密钥) → x-api-key；都没有 ("", "")。"""
    env = _snapshot_env(prof)
    tok = str(env.get("ANTHROPIC_AUTH_TOKEN") or "").strip()
    if tok:
        return "bearer", tok
    k = str(env.get("ANTHROPIC_API_KEY") or "").strip()
    return ("x-api-key", k) if k else ("", "")


def _subagent_override(prof):
    """方案指定的通用子代理模型（方案快照 harness_roles.subagent_model，多方案并存
    用户令）→ 该写进 env 的值；方案没指定返回 ""。
    指定的必须是这一家模型表里的：表外的名字每次派发都撞 400，回退这一家的重档
    并告警；重档也没有就不动槽里的值。"""
    sub = str(((prof or {}).get("harness_roles") or {}).get("subagent_model") or "").strip()
    if not sub:
        return ""
    if catalog_entry(prof, sub) is not None:
        return bare(sub)
    name = str((prof or {}).get("name") or "")
    if (name, sub) not in _WARNED:
        _WARNED.add((name, sub))
        _log.warning("方案「%s」的通用子代理模型「%s」不在它的模型表内，回退重档", name, sub)
    heavy = str(_snapshot_env(prof).get("ANTHROPIC_DEFAULT_OPUS_MODEL") or "").strip()
    return bare(heavy) if heavy else ""


def global_subagent_model():
    """全局 config.json 里指定的通用子代理模型——默认方案的会话用它（那个值不记在方案
    快照里，面板保存后由 claude_default 同步过去，但以 config 现值为准）。没指定 / 读不到
    返回空串。"""
    try:
        from . import claude_default as cd
        return str(cd._subagent_model_read() or "").strip()
    except Exception:
        return ""


def launch_env(prof, model, via="route", entry=None):
    """会话进程的 env 覆盖（写进 --settings 文件的 env 节）。

    model  会话选的模型（空 = 方案默认模型）
    via    "route" 经重试代理（entry = (入口地址, 入口令牌)）/"direct" 直连
    内容：该方案七档位键、端点与密钥、ANTHROPIC_MODEL = 所选模型（剥窗口后缀，
    让按模型下发的窗口生效——带 [1m] 的名字 CLI 一律按 1M）、窗口三键。
    两个凭据键都写：覆盖文件里没写的键沿用全局 settings 的值，另一个凭据键残留
    会让请求同时带两种鉴权头（探针实测）。"""
    env = _snapshot_env(prof)
    out = {}
    for k in SLOT_KEYS:
        v = str(env.get(k) or "").strip()
        if v:
            # 模型名键一律剥窗口后缀（[1M] 等）——铁律「模型名进 env 前剥后缀」
            # 对七个键全部生效。用户实锤：方案快照的 env 里躺着
            # CLAUDE_CODE_SUBAGENT_MODEL=glm-5.3-flash[1M]（带后缀），原样下发会让
            # CLI 按字面名字找模型。
            out[k] = bare(v) if k.endswith("_MODEL") else v
    # 通用子代理（Task 派出去、定义里没写 model 的那一类）的模型：方案里指定了就用
    # 指定的，否则是上面槽里的值，再没有就不设（CLI 跟随主会话模型）
    sub = _subagent_override(prof)
    if sub:
        out["CLAUDE_CODE_SUBAGENT_MODEL"] = sub
    auth, key = credential(prof)
    if via == "route" and entry:
        base = str(entry[0] or "").strip()
        out["ANTHROPIC_AUTH_TOKEN"] = str(entry[1] or "").strip()
        out["ANTHROPIC_API_KEY"] = ""
    else:
        base = real_base_url(prof)
        if auth == "x-api-key":
            out["ANTHROPIC_API_KEY"] = key
            out["ANTHROPIC_AUTH_TOKEN"] = ""
        else:
            out["ANTHROPIC_AUTH_TOKEN"] = key
            out["ANTHROPIC_API_KEY"] = ""
    out["ANTHROPIC_BASE_URL"] = base
    if model:
        out["ANTHROPIC_MODEL"] = bare(model)
    win = model_window(prof, model or out.get("ANTHROPIC_MODEL", ""))
    for k in WINDOW_KEYS:
        out[k] = str(win)
    # 压缩线定在窗口的 90%，所有档位一致（用户令）。CLI 的百分比不是按窗口算的
    # ——直接给 90，1M 上压在窗口的 88.2%、256K 上只有 83.1%——按这个模型的窗口换算
    # （model_table.compact_pct）。方案里显式设过百分比的以它为线，含义是「窗口的百分之几」
    out[PCT_KEY] = compact_pct(win, str(env.get(PCT_KEY) or "").strip() or DEFAULT_PCT)
    # bili 独占压缩联动（同 net/proxy.BaseUrlManager.apply）：入口在 bili 链上就关掉
    # CLI 自带自动压缩，切走时清掉——覆盖文件里写空串等于 unset
    out["DISABLE_AUTO_COMPACT"] = "1" if "/bili/" in base else ""
    return out


def env_fp(env):
    """会话生效 env 的指纹（16 位 hex，不含明文）。随会话档案落盘，send 前比对：
    变了就重启进程换配置。"""
    raw = json.dumps(env or {}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# ---- 代理路由 ---------------------------------------------------------

def resolve_route(tag):
    """重试代理的路由回调（net/proxy.set_route_resolver 登记）：标签 → 这一家。
    返回 {"name", "base_url", "auth", "key"}；标签不认识 / 这一家没有可用端点或
    密钥 → None（代理回 502，会话报错而不是把请求打到错的地方）。
    每次请求都现读方案表：用户改了密钥立刻生效，不需要通知代理。"""
    tag = str(tag or "").strip()
    if not tag:
        return None
    for prof in _profiles().get("profiles") or []:
        if not isinstance(prof, dict):
            continue
        # 标签取方案自己存的那个（profile_tag），不是现名的摘要——运行中的会话入口里
        # 带着改名前的标签，方案改了名也得路由到这一家
        if profile_tag(prof) != tag:
            continue
        name = str(prof.get("name") or "")
        base, (auth, key) = real_base_url(prof), credential(prof)
        if not base or not key:
            return None
        return {"name": name, "base_url": base, "auth": auth, "key": key}
    return None


def model_catalog():
    """全部方案的模型清单（给 /api/harness/models 与设置页）：
    [{"name", "tag", "active", "models": [{"id", "ctx", "default"}]}]。"""
    active = active_name()
    out = []
    for prof in _profiles().get("profiles") or []:
        if not isinstance(prof, dict):
            continue
        name = str(prof.get("name") or "")
        dflt = default_model(prof)
        out.append({"name": name, "tag": profile_tag(prof), "active": name == active,
                    "models": [dict(m, default=same_model(m["id"], dflt))
                               for m in profile_models(prof)]})
    return out
