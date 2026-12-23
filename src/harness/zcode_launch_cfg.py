# -*- coding: utf-8 -*-
"""harness.zcode_launch_cfg —— ZCode 会话的隔离目录、provider 配置与启动环境。

一个 harness 会话 = 一个常驻的 ZCode app-server 进程。它的全部输入分三处给：
  · 环境变量（prepare_session_env 返回的 spawn env）：四个 ZCODE_* 把数据、存储、会话库、
    provider 配置指进 工具目录\\data\\zcode（固定在工具目录，不从数据目录推），HOME /
    USERPROFILE 指进会话私有的 home。不指的话
    它读写的是用户自己的 ~/.zcode，会话库里会混进用户自己的会话，账号型 provider 还排在
    个人 provider 前面。env 是白名单拼出来的整份环境，不继承本进程的其余变量；
  · 私有 home 里的两份文件：.zcode/AGENTS.md（系统提示词，write_agents_md）与
    .zcode/cli/config.json（本工程的技能根与禁用标记，sync_skills_config）——ZCode 的
    用户级东西都跟着 HOME 走，私有 home 是空的，不写进去这个会话就没有；
  · 私有 home 里的用户配置入口（link_user_configs）：.gitconfig / .npmrc 这些文件的
    一份复制、.ssh 的一个链接——AI 在会话里跑的 git / ssh / npm 按 HOME 找它们；
  · provider_config.json（每会话一份）：方案 → ZCode 认的个人 provider 配置。密钥在里面
    是明文，与方案表、settings.json 同级，所以放会话隔离目录、随会话删除（删会话走
    remove_session_dir；存储目录里按基座会话号归档的子代理输出等也随它一起清）；
  · session/create 的参数：模型与档位，取 default_model_selection / thought_level_for。

provider_config.json 的形态：ZCode 读它时先比「解析后重新序列化」与文件原文，不一样
（多了键、必填缺了、键序不对）就先拿文件锁重写一遍再返回；重写不了（目录只读、文件被
占）这次读取按失败处理——整个进程以空配置运行，表现是没有可选模型。所以这里按它的
规范形态生成，读的时候一字不用改：键序是它 schema 各对象的键序（解析结果照 schema 的
键序出），其中模型规则是 modelId、config、providerId——与别的几层不一样，照直觉写成
providerId 在前的话每次启动都会被它重写一遍。模型规则用智能规则（providerModelRules）
把在意的叶子逐个钉死，不依赖它那张会被远端刷新的内置表，经本机代理（baseUrl 不再命中
内置的站点规则）时也不丢叶子。

模型规则取的是跑通过的最小集：档位只有 disabled / enabled 两档，enabled 不往请求体里写
思考相关的键（交给厂商缺省），disabled 显式关思考；原生联网搜索、对话中途 System、
视频 / PDF 输入一律关——这几项是 ZCode 对这几家「声称」的能力，上游端点认不认没有
验证过，开了可能在长会话里报错。窗口取方案表里存的原值（ZCode 没有 Claude Code 那道
窗口上限）。智谱端点上两档都实跑通过（disabled 那档确实不出思考流）；DeepSeek 只有 enabled
那档有实跑依据，Kimi 两档都没有。ZCode 内置表给 GLM 的那套档位（low / high / max，往请求体写
output_config.effort）智谱端点也收，本工程没有采用：它给不了「关」这一档，DeepSeek 那头
也没验证过。

密钥只在返回值与配置文件里经过：不进日志、不进异常文案；指纹（fp）是摘要。
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import subprocess
import threading
import time

from src import app_state as _st
from . import launch_cfg as _lc
from . import model_table as _mt

_log = logging.getLogger(__name__)

PROVIDER_ID_PREFIX = "fc-"       # providerId = 前缀 + 方案的路由标签：不随方案改名变
API_TYPE = "anthropic-messages"
SCHEMA_VERSION = 1
GROUP = "standard-personal"

LEVELS = ("disabled", "enabled")
# reasoningLevel.map 是一段受限 CEL（求值结果是对象字面量，两支都是对象字面量的三目也行），
# 结果按 JSON merge patch 叠到请求体上。enabled 那支给空对象 = 什么都不写
MAP_THINKING = ("reasoningLevel == 'disabled' ? { 'thinking': { 'type': 'disabled' } } : {}")
MAX_OUTPUT_TOKENS = 128000

# 用户级指令文件 ZCode 只认这一个名字，单个文件超过这个大小它不收
AGENTS_MD_MAX_BYTES = 100 * 1024
_SID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

# 各家模型的输入能力缺省：(模型名, 支持图片, 工具 Schema 要不要改写)，取 ZCode 内置表对
# 这几家的直连值。自上而下取第一个「包含」匹配（不分大小写），所以 glm-5.3-flash 要排在
# glm-5.3 前面。方案表里那条模型自己写了 vision 的以方案为准
_VENDOR_INPUTS = (
    (re.compile(r"glm-5\.3-flash", re.I), True, False),
    (re.compile(r"glm-5\.3", re.I), False, False),
    (re.compile(r"glm-5\.4", re.I), True, False),
    (re.compile(r"deepseek-flash", re.I), True, False),
    (re.compile(r"deepseek", re.I), False, False),
    (re.compile(r"kimi-k3", re.I), True, True),
    (re.compile(r"kimi-k2", re.I), True, False),
)
_VENDOR_FALLBACK = (False, False)

# 子进程环境里从本进程继承的变量：跑 node、起 shell、找系统 DLL 要的那几个，加 locale /
# 时区，加 APPDATA / LOCALAPPDATA。其余一律不带——HOME 已经换成会话私有的，HOMEDRIVE /
# HOMEPATH 再留着会让按它们找 home 的程序找歪；本进程里可能还躺着用户自己的 ZCode
# 桌面端、代理、证书之类的变量。
# APPDATA / LOCALAPPDATA 不换成私有的：ZCode 自己不往那儿写（私有 home 下连这两个目录
# 都不会被建出来），而会话里 AI 跑的工具、本工具自己的 MCP 子进程都继承这份环境——
# 前者的 npm 全局前缀 / pip 用户配置 / 各种登录态在后者的后端锚点（%APPDATA% 下的
# endpoint.json）都在真实的 AppData 里
# FC_STATE_DIR 只有后端自己被隔离（测试、沙箱实测）时才设，有才带：会话里 AI 跑的命令、
# 本工具的 MCP 子进程调到本工具的代码时，锚点 / 数据目录 / 临时目录才跟后端落同一个
# 沙箱；后端没有它，正常运行零变化。FC_TEST_CHILD 不在里面：会话进程是产品进程，不该
# 因为后端正在被测试就把自己当成测试的子进程。
_PASS_ENV = (
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "OS", "SYSTEMDRIVE",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER",
    "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
    "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "COMMONPROGRAMW6432",
    "PUBLIC", "ALLUSERSPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR",
    "LANG", "LC_ALL", "LC_CTYPE", "TZ", "USERNAME", "USERDOMAIN", "COMPUTERNAME",
    "FC_STATE_DIR",
)

# 规范形态各层的键序（ZCode 写盘的顺序）
_ORDER = {
    "": ("schemaVersion", "config"),
    "config": ("providerOrder", "providerConfigRules", "modelConfigRules", "defaultModelSelection"),
    "providerConfigRules": ("providerRules",),
    "providerRule": ("providerId", "templateId", "providerName", "enabled", "config"),
    "providerConfig": ("group", "logo", "access", "api", "personalModelIds", "modelOrder", "visibility"),
    "access": ("type", "apiKey", "apiKeyManagementUrl"),
    "api": ("type", "baseUrl", "headers"),
    "modelConfigRules": ("providerModelRules", "manualProviderModelRules"),
    # 模型规则的键序与其余各层不同：它的 schema 是「模板规则去掉 templateId、再接上
    # providerId」，解析结果照这个顺序出。写反了 ZCode 每次读都要把文件重写一遍
    "modelRule": ("modelId", "config", "providerId"),
    "modelConfig": ("enabled", "properties", "optionSpecs"),
    "properties": ("requiresMfjsToolSchema", "contextWindow", "inputFormat", "outputFormat",
                   "supportsToolCall", "supportsJsonSchemaOutput", "supportsNativeWebSearch",
                   "supportsMidConversationSystem"),
    "inputFormat": ("supportsText", "supportsImage", "supportsVideo", "supportsAudio", "supportsPdf"),
    "optionSpecs": ("reasoningLevel", "maxOutputTokens"),
    "reasoningLevel": ("values", "map"),
    "maxOutputTokens": ("max", "map"),
    "defaultModelSelection": ("providerId", "modelId", "options"),
    "options": ("reasoningLevel",),
}


# ---- 路径 ---------------------------------------------------------------

def tool_root():
    """ZCode 的工具级根目录：工具目录\\data\\zcode。家固定在工具目录，不从数据目录推、
    不随数据目录迁移走——与 config.json 同一个家，卸载重装、数据目录迁走之后会话数据
    都还在（用户拍板「ZCode 会话数据要放工具目录…卸载/重装要保留」）。"""
    return os.path.join(_st.TOOL_DATA_DIR, "zcode")


def session_dir(sid):
    """一个会话在 ZCode 根下的目录（会话库、provider 配置、私有 home 都在里面）。"""
    return os.path.join(tool_root(), "sessions", _check_sid(sid))


def _check_sid(sid):
    sid = str(sid or "").strip()
    if not _SID_RE.fullmatch(sid):
        raise ValueError("会话号只能由字母、数字、下划线、连字符组成（1~64 个），不能带路径"
                         "分隔符或其它字符：%r" % sid[:40])
    return sid


# ---- 方案 → 模型规则 ------------------------------------------------------

def provider_id(prof):
    return PROVIDER_ID_PREFIX + _mt.profile_tag(prof)


def active_profile():
    """默认方案（方案表的 active）；没有方案返回 None。"""
    name = _lc.active_name()
    return _lc.find_profile(name) if name else None


def _raw_entry(prof, mid):
    """方案表里存的那条模型记录（没存、或这条是派生出来的返回 None）。"""
    stored = prof.get("models") if isinstance(prof, dict) else None
    for m in stored if isinstance(stored, list) else []:
        if isinstance(m, dict) and _mt.same_model(m.get("id"), mid):
            return m
    return None


def session_models(prof):
    """方案模型表给 ZCode 用的形态 [{"id", "ctx", "vision"}]：id 剥掉窗口后缀（ZCode 不认
    [1M] 这类后缀，要上游真名）；窗口取方案里存的原值，没存的沿用派生值，再没有按
    model_window 兜底；vision 是方案表里那条的识图标记（没写 = None）。"""
    out, seen = [], set()
    for m in _mt.profile_models(prof):
        mid = _mt.bare(m["id"])
        if not mid or mid.lower() in seen:
            continue
        seen.add(mid.lower())
        raw = _raw_entry(prof, m["id"])
        ctx = _pos_int(raw.get("ctx") if raw else None) or _pos_int(m.get("ctx"))
        ctx = ctx or _pos_int(_mt.model_window(prof, mid)) or _mt.FALLBACK_WINDOW
        vision = raw.get("vision") if raw and isinstance(raw.get("vision"), bool) else None
        out.append({"id": mid, "ctx": ctx, "vision": vision})
    return out


def _pos_int(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def vendor_inputs(mid):
    """这个模型的输入能力缺省 (支持图片, 工具 Schema 要不要改写)。"""
    for pat, image, mfjs in _VENDOR_INPUTS:
        if pat.search(str(mid or "")):
            return image, mfjs
    return _VENDOR_FALLBACK


def model_levels(profile=None, model_id=None):
    """这个模型在 ZCode 里可选的档位（弱 → 强）。现在各家同一套；参数留着是为了往后要按
    模型分开时不用改调用方。"""
    return tuple(LEVELS)


def _profile_effort(prof):
    """方案自己设的默认思考档位（快照 env 的 CLAUDE_CODE_EFFORT_LEVEL）；没设是空串。"""
    return str(_mt._snapshot_env(prof).get("CLAUDE_CODE_EFFORT_LEVEL") or "").strip().lower()


_STRENGTH = {"disabled": 0, "low": 1, "medium": 2, "high": 3, "xhigh": 4, "max": 5}


def zcode_level(values, want="", default=""):
    """本工程的思考档位 → 该模型 ZCode 档位集合里的一个。
    同名优先；要的是强度档（low / medium / high / max）就取强度不高于它的最高档，只有
    开关档的模型取 enabled；要 disabled 取最弱的那档；没给目标取最高的非 disabled 档。"""
    values = [str(v) for v in (values or LEVELS) if v] or list(LEVELS)
    target = str(want or "").strip().lower() or str(default or "").strip().lower()
    if target in values:
        return target
    rank = _STRENGTH.get(target)
    if target == "disabled":
        return values[0]
    if rank is not None:
        weaker = [v for v in values if 0 < _STRENGTH.get(v, -1) <= rank]
        if weaker:
            return max(weaker, key=lambda v: _STRENGTH[v])
        if "enabled" in values:
            return "enabled"
    rest = [v for v in values if v != "disabled"]
    return (rest or values)[-1]


def _resolve(profile, model_id):
    """定下方案与会话模型：方案没给用默认方案；模型没给用方案默认模型；模型必须在这家
    的模型表里（不在表里的名字发给 ZCode 只会换来「模型不可用」）。"""
    prof = profile if isinstance(profile, dict) else active_profile()
    if prof is None:
        raise RuntimeError("还没有可用的 AI 配置方案：请先在设置里添加并验证一个方案")
    name = str(prof.get("name") or "")
    models = session_models(prof)
    if not models:
        raise RuntimeError("方案「%s」的模型表是空的，没法给 ZCode 会话选模型" % name)
    want = _mt.bare(model_id or "") or _mt.bare(_mt.default_model(prof))
    hit = next((m for m in models if _mt.same_model(m["id"], want)), None)
    if hit is None:
        raise ValueError("模型「%s」不在方案「%s」的模型表里" % (want, name))
    return prof, hit


def thought_level_for(profile=None, model_id=None, thought=None):
    """这个会话该用的 ZCode 档位：会话选的思考档位（thought，本工程的 low / medium /
    high / max，或直接的 ZCode 档位）按模型规则映射；没选用方案的默认档位。"""
    prof, m = _resolve(profile, model_id)
    return zcode_level(model_levels(prof, m["id"]), thought, _profile_effort(prof))


def default_model_selection(profile=None, model_id=None, thought=None):
    """session/create 的 model 参数（也是配置文件里的 defaultModelSelection）：
    {providerId, modelId, options: {reasoningLevel}}。"""
    prof, m = _resolve(profile, model_id)
    return {"providerId": provider_id(prof), "modelId": m["id"],
            "options": {"reasoningLevel": thought_level_for(prof, m["id"], thought)}}


# ---- provider_config.json ------------------------------------------------

def _model_rule(pid, m):
    image, mfjs = vendor_inputs(m["id"])
    if m.get("vision") is not None:
        image = bool(m["vision"])
    props = {}
    if mfjs:
        props["requiresMfjsToolSchema"] = True
    props["contextWindow"] = int(m["ctx"])
    props["inputFormat"] = {"supportsImage": bool(image), "supportsVideo": False, "supportsPdf": False}
    props["supportsJsonSchemaOutput"] = False
    props["supportsNativeWebSearch"] = False
    props["supportsMidConversationSystem"] = False
    return {"modelId": m["id"], "config": {
        "enabled": True,
        "properties": props,
        "optionSpecs": {
            "reasoningLevel": {"values": list(LEVELS), "map": MAP_THINKING},
            "maxOutputTokens": {"max": MAX_OUTPUT_TOKENS},
        },
    }, "providerId": pid}


def build_provider_config(prof, model_id, level, via="direct", entry=None):
    """provider_config.json 的对象（规范键序）。不写盘、不碰网络。
    via="route" 且给了 entry=(入口地址, 入口令牌) 时走本机重试代理：baseUrl 换成入口、
    密钥换成入口令牌；否则直连这一家（端点、密钥取方案）。"""
    via = "route" if (via == "route" and entry) else "direct"
    if via == "route":
        base, api_key = str(entry[0] or "").strip(), str(entry[1] or "").strip()
        if base:
            base = base.rstrip("/")
    else:
        base = _lc.real_base_url(prof).rstrip("/")
        api_key = _lc.credential(prof)[1].strip()
    name = str(prof.get("name") or "")
    if not base:
        raise RuntimeError("方案「%s」没有可用的端点，没法为 ZCode 会话生成 provider 配置" % name)
    if not api_key:
        raise RuntimeError("方案「%s」没有可用的密钥，没法为 ZCode 会话生成 provider 配置" % name)
    pid = provider_id(prof)
    models = session_models(prof)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "config": {
            "providerConfigRules": {"providerRules": [{
                "providerId": pid,
                "providerName": name,
                "enabled": True,
                "config": {
                    "group": GROUP,
                    "access": {"type": "api-key", "apiKey": api_key},
                    "api": {"type": API_TYPE, "baseUrl": base},
                    "personalModelIds": [m["id"] for m in models],
                    "visibility": "visible",
                },
            }]},
            "modelConfigRules": {
                "providerModelRules": [_model_rule(pid, m) for m in models],
                "manualProviderModelRules": [],
            },
            "defaultModelSelection": {
                "providerId": pid,
                "modelId": _mt.bare(model_id),
                "options": {"reasoningLevel": level},
            },
        },
    }


def _atomic_write_bytes(path, data):
    """原子落盘：同目录临时文件 → app_state.replace_retry（Windows 上刚写完的文件可能
    正被安全软件扫着）。失败时不留半截的临时文件。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    try:
        # 新文件只给本用户读写（Windows 上只体现为普通文件，真正的保护是目录的 ACL）
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        _st.replace_retry(tmp, path, budget=_st.REPLACE_WAIT)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return path


def _atomic_write_text(path, text):
    """UTF-8 无 BOM、LF、原子落盘。"""
    return _atomic_write_bytes(path, text.encode("utf-8"))


def write_provider_config(doc, path):
    """把 provider_config.json 写成规范形态的文本（2 空格缩进、无尾换行）。"""
    return _atomic_write_text(path, json.dumps(doc, ensure_ascii=False, indent=2))


def write_agents_md(home_dir, text):
    """把系统提示词写进会话私有 home 的 ~/.zcode/AGENTS.md（ZCode 的用户级指令文件，
    以用户上下文的形式注入每一轮）。超过它的单文件上限直接抛错——那意味着整份提示词
    被静默丢弃。返回文件路径。"""
    text = str(text)
    size = len(text.encode("utf-8"))
    if size > AGENTS_MD_MAX_BYTES:
        raise ValueError("系统提示词有 %d 字节，超过 ZCode 单个指令文件的上限（%d 字节），"
                         "整份都不会被采用——请精简" % (size, AGENTS_MD_MAX_BYTES))
    return _atomic_write_text(os.path.join(home_dir, ".zcode", "AGENTS.md"), text)


# ---- 自检 ----------------------------------------------------------------

def _chk_keys(obj, kind, where, issues, required=()):
    canonical = _ORDER[kind]
    keys = list(obj.keys())
    for k in keys:
        if k not in canonical:
            issues.append("%s 多了键 %r" % (where, k))
    for k in required:
        if k not in obj:
            issues.append("%s 缺必填键 %r" % (where, k))
    known = [k for k in keys if k in canonical]
    if known != sorted(known, key=canonical.index):
        issues.append("%s 的键序不是规范形态：%s" % (where, keys))


def _bad_str(v):
    return not (isinstance(v, str) and v and v.strip() == v)


def _check_provider(rule, issues, i):
    where = "providerRules[%d]" % i
    if not isinstance(rule, dict):
        issues.append("%s 不是对象" % where)
        return None, ()
    _chk_keys(rule, "providerRule", where, issues, required=("providerId", "config"))
    pid = rule.get("providerId")
    if _bad_str(pid):
        issues.append("%s 的 providerId 要是非空、不带首尾空白的串" % where)
    cfg = rule.get("config")
    if not isinstance(cfg, dict):
        issues.append("%s 缺 config" % where)
        return pid, ()
    _chk_keys(cfg, "providerConfig", where + ".config", issues,
              required=("group", "access", "api", "personalModelIds"))
    if cfg.get("group") != GROUP:
        issues.append("%s.config.group 只能是 %s" % (where, GROUP))
    access = cfg.get("access")
    if not isinstance(access, dict) or _bad_str(access.get("apiKey")):
        issues.append("%s.config.access 要带非空的 apiKey" % where)
    else:
        _chk_keys(access, "access", where + ".config.access", issues, required=("type", "apiKey"))
        if access.get("type") != "api-key":
            issues.append("%s.config.access.type 只能是 api-key" % where)
    api = cfg.get("api")
    if not isinstance(api, dict) or _bad_str(api.get("baseUrl")):
        issues.append("%s.config.api 要带非空的 baseUrl" % where)
    else:
        _chk_keys(api, "api", where + ".config.api", issues, required=("type", "baseUrl"))
        if api.get("type") != API_TYPE or not str(api["baseUrl"]).startswith(("http://", "https://")):
            issues.append("%s.config.api 的 type / baseUrl 不对" % where)
    ids = cfg.get("personalModelIds")
    if not isinstance(ids, list) or not ids or any(_bad_str(x) for x in ids):
        issues.append("%s.config.personalModelIds 要是非空的字符串列表" % where)
        ids = []
    if len(set(ids)) != len(ids):
        issues.append("%s.config.personalModelIds 有重复" % where)
    return pid, tuple(ids)


def _check_model_rule(rule, issues, where):
    if not isinstance(rule, dict):
        issues.append("%s 不是对象" % where)
        return None, None
    _chk_keys(rule, "modelRule", where, issues, required=("providerId", "modelId", "config"))
    pid, mid, cfg = rule.get("providerId"), rule.get("modelId"), rule.get("config")
    if _bad_str(pid) or _bad_str(mid):
        issues.append("%s 的 providerId / modelId 要是非空、不带首尾空白的串" % where)
    if not isinstance(cfg, dict):
        issues.append("%s 缺 config" % where)
        return pid, mid
    _chk_keys(cfg, "modelConfig", where + ".config", issues, required=("properties", "optionSpecs"))
    props = cfg.get("properties")
    if not isinstance(props, dict) or not isinstance(props.get("contextWindow"), int) \
            or props.get("contextWindow") <= 0:
        issues.append("%s.config.properties 要带正整数的 contextWindow" % where)
    else:
        _check_props(props, where, issues)
    specs = cfg.get("optionSpecs")
    if not isinstance(specs, dict):
        issues.append("%s 缺 optionSpecs" % where)
        return pid, mid
    _chk_keys(specs, "optionSpecs", where + ".config.optionSpecs", issues,
              required=("reasoningLevel", "maxOutputTokens"))
    _check_options(specs, where, issues)
    return pid, mid


def _check_props(props, where, issues):
    _chk_keys(props, "properties", where + ".config.properties", issues,
              required=("contextWindow", "inputFormat", "supportsJsonSchemaOutput",
                        "supportsNativeWebSearch", "supportsMidConversationSystem"))
    fmt = props.get("inputFormat")
    if not isinstance(fmt, dict) or any(not isinstance(fmt.get(k), bool)
                                        for k in ("supportsImage", "supportsVideo", "supportsPdf")):
        issues.append("%s 的 inputFormat 要带 supportsImage / supportsVideo / supportsPdf 三个布尔" % where)
    else:
        _chk_keys(fmt, "inputFormat", where + ".config.properties.inputFormat", issues)
    for k in ("requiresMfjsToolSchema", "supportsJsonSchemaOutput", "supportsNativeWebSearch",
              "supportsMidConversationSystem"):
        if k in props and not isinstance(props[k], bool):
            issues.append("%s 的 %s 要是布尔" % (where, k))


def _check_options(specs, where, issues):
    rl = specs.get("reasoningLevel")
    if not isinstance(rl, dict) or not isinstance(rl.get("values"), list) or not rl["values"] \
            or any(_bad_str(v) for v in rl["values"]):
        issues.append("%s 的 reasoningLevel.values 要是非空的字符串列表（弱 → 强）" % where)
    else:
        _chk_keys(rl, "reasoningLevel", where + ".config.optionSpecs.reasoningLevel", issues,
                  required=("values", "map"))
        if len(set(rl["values"])) != len(rl["values"]):
            issues.append("%s 的 reasoningLevel.values 有重复" % where)
        issues.extend("%s 的 reasoningLevel.map %s" % (where, x) for x in _map_issues(rl.get("map")))
    mo = specs.get("maxOutputTokens")
    if not isinstance(mo, dict) or not isinstance(mo.get("max"), int) or mo["max"] <= 0:
        issues.append("%s 的 maxOutputTokens.max 要是正整数" % where)


_MAP_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_MAP_STRING = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
_MAP_WORDS = {"reasoningLevel", "maxOutputTokens", "true", "false", "null"}


def _map_issues(expr):
    """map 表达式的静态自检（ZCode 那头是真编译，这里只拦明显的错）：整体是对象字面量，
    或「条件 ? 对象 : 对象」；标识符只认 reasoningLevel / maxOutputTokens / true / false /
    null；括号配对。"""
    s = str(expr or "")
    if not s.strip():
        return ["是空的"]
    bare = _MAP_STRING.sub("''", s)
    bad = sorted({m.group(0) for m in _MAP_IDENT.finditer(bare) if m.group(0) not in _MAP_WORDS})
    if bad:
        return ["用了不认识的标识符：%s" % "、".join(bad)]
    if any(bare.count(a) != bare.count(b) for a, b in ("{}", "()", "[]")):
        return ["括号不配对"]
    out = []
    if "?" in bare:
        head, _, rest = bare.partition("?")
        depth, cut = 0, -1
        for i, ch in enumerate(rest):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            elif ch == ":" and depth == 0:
                cut = i
                break
        if cut < 0:
            return ["三目缺了冒号"]
        for name, part in (("条件为真那支", rest[:cut]), ("条件为假那支", rest[cut + 1:])):
            if not part.strip().startswith("{"):
                out.append("%s不是对象字面量" % name)
    elif not bare.strip().startswith("{"):
        out.append("既不是对象字面量，也不是三目")
    return out


def validate_provider_config(doc):
    """按规范形态自检一份 provider_config.json，返回问题清单（空 = 合格）：键序、必填、
    值域、规则不重复、列出的模型都有规则、默认选择选得到且档位合法。"""
    issues = []
    if not isinstance(doc, dict):
        return ["不是对象"]
    _chk_keys(doc, "", "顶层", issues, required=("schemaVersion", "config"))
    if doc.get("schemaVersion") != SCHEMA_VERSION:
        issues.append("schemaVersion 只能是 %d" % SCHEMA_VERSION)
    cfg = doc.get("config")
    if not isinstance(cfg, dict):
        return issues + ["缺 config"]
    _chk_keys(cfg, "config", "config", issues, required=("providerConfigRules", "modelConfigRules"))
    rules = cfg.get("providerConfigRules")
    if not isinstance(rules, dict) or not isinstance(rules.get("providerRules"), list):
        issues.append("config.providerConfigRules 要是 {providerRules: [...]}")
        rules = {"providerRules": []}
    providers = {}
    for i, rule in enumerate(rules["providerRules"]):
        pid, ids = _check_provider(rule, issues, i)
        if pid in providers:
            issues.append("providerId 重复：%s" % pid)
        providers[pid] = ids
    levels = _check_rule_lists(cfg.get("modelConfigRules"), issues)
    for pid, ids in providers.items():
        for mid in ids:
            if (pid, mid) not in levels:
                issues.append("模型 %s/%s 列在了 personalModelIds 里却没有模型规则" % (pid, mid))
    sel = cfg.get("defaultModelSelection")
    if sel is not None:
        _check_selection(sel, providers, levels, issues)
    return issues


def _rule_levels(rule):
    """一条模型规则里声明的档位列表（读不出给空元组）。"""
    cfg = rule.get("config") if isinstance(rule, dict) else None
    specs = cfg.get("optionSpecs") if isinstance(cfg, dict) else None
    rl = specs.get("reasoningLevel") if isinstance(specs, dict) else None
    values = rl.get("values") if isinstance(rl, dict) else None
    return tuple(values) if isinstance(values, list) else ()


def _check_rule_lists(block, issues):
    """两种模型规则列表都过一遍；返回 {(providerId, modelId): 档位列表}。"""
    levels = {}
    if not isinstance(block, dict):
        issues.append("config.modelConfigRules 要是 {providerModelRules: [...], manualProviderModelRules: [...]}")
        return levels
    _chk_keys(block, "modelConfigRules", "modelConfigRules", issues,
              required=("providerModelRules", "manualProviderModelRules"))
    for kind in ("providerModelRules", "manualProviderModelRules"):
        items = block.get(kind)
        if not isinstance(items, list):
            issues.append("modelConfigRules.%s 要是列表" % kind)
            continue
        for i, rule in enumerate(items):
            pid, mid = _check_model_rule(rule, issues, "%s[%d]" % (kind, i))
            if (pid, mid) in levels:
                issues.append("模型规则重复：%s/%s" % (pid, mid))
            levels[(pid, mid)] = _rule_levels(rule)
    return levels


def _check_selection(sel, providers, levels, issues):
    if not isinstance(sel, dict):
        issues.append("defaultModelSelection 不是对象")
        return
    _chk_keys(sel, "defaultModelSelection", "defaultModelSelection", issues,
              required=("providerId", "modelId", "options"))
    key = (sel.get("providerId"), sel.get("modelId"))
    if key[0] not in providers:
        issues.append("defaultModelSelection 选的 provider 不存在：%s" % (key[0],))
    elif key[1] not in providers[key[0]]:
        issues.append("defaultModelSelection 选的模型不在 personalModelIds 里：%s" % (key[1],))
    opts = sel.get("options")
    if not isinstance(opts, dict) or _bad_str(opts.get("reasoningLevel")):
        issues.append("defaultModelSelection.options 要带 reasoningLevel")
        return
    _chk_keys(opts, "options", "defaultModelSelection.options", issues, required=("reasoningLevel",))
    if key in levels and opts["reasoningLevel"] not in levels[key]:
        issues.append("defaultModelSelection 的档位 %s 不在模型的档位列表里" % opts["reasoningLevel"])


# ---- 组装：目录 + 配置文件 + env -------------------------------------------

def _passthrough_env(src=None):
    E = os.environ if src is None else src
    return {k: E[k] for k in _PASS_ENV if E.get(k)}


def spawn_env(home, data_dir, storage_dir, db_path, config_path, extra=None, src=None):
    """ZCode 子进程的整份环境：白名单继承 + 会话私有 home + 四个 ZCODE_* 定位。"""
    env = _passthrough_env(src)
    env.update({
        "HOME": home, "USERPROFILE": home,
        "ZCODE_DATA_BASE_DIR": data_dir,
        "ZCODE_STORAGE_DIR": storage_dir,
        "ZCODE_SESSION_DB_PATH": db_path,
        "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE": config_path,
    })
    env.update(extra or {})
    return env


def sync_skills_config(home):
    """把本工程的技能根与禁用标记并进会话私有 home 的 ZCode 用户配置（skills_repo 的
    sync_zcode_user_config）。ZCode 的用户级配置跟着 HOME 走，私有 home 里是空的，不并进去
    这个会话就看不到本工程的技能。
    返回动了哪些顶层键（空列表 = 本来就一致）；没对齐返回 None（已告警）——会话照常能起，
    只是没有技能根，不为这个挡住启动。"""
    try:
        from . import skills_repo
        skills_repo.revive_zcode_home(home)     # 铺会话环境：这个 home 从此是活会话的
        return skills_repo.sync_zcode_user_config(home)
    except Exception:
        _log.warning("会话私有 home 的 ZCode 用户配置没有对齐（%s）", home, exc_info=True)
        return None


# ---- 私有 home 里的用户配置入口 ----
#
# 会话的 HOME 是私有的：AI 在会话里跑的 git / ssh / npm 都按 HOME 找用户配置，找不到就是
# 「请告诉我是谁」、推不了代码。这里把用户真实 home 里的几样在私有 home 里各建一个入口。
# 入口指向用户真实的目录：删这个 home 时只许拆链接，不许顺着进去（见 remove_session_dir）。
_USER_FILES = (".gitconfig", ".git-credentials", ".npmrc")
_USER_FILE_MAX = 1024 * 1024      # 配置文件不该这么大，超过了不复制
_USER_DIR = ".ssh"
_DIR_FILE_MAX = 256 * 1024        # 目录只能复制时，里面单个文件的上限
_JUNCTION_TIMEOUT = 20.0


def real_user_home():
    """用户真实的 home（会话私有 home 之外的那一个），私有 home 里的入口指向它。
    环境变量 FC_USER_HOME 给了就用它（只给测试用：把入口指进沙箱）；测试身份下没给
    返回空串——测试不许碰用户真实的目录。"""
    given = (os.environ.get("FC_USER_HOME") or "").strip()
    if given:
        return os.path.abspath(os.path.expanduser(given))
    if os.environ.get("FC_TEST_CHILD") or getattr(_st, "FC_TEST_ISOLATED", False):
        return ""
    home = os.path.expanduser("~")
    return "" if home == "~" else os.path.abspath(home)


def link_user_configs(home, user_home=None):
    """在会话私有 home 里为用户真实的配置建入口，返回 {名字: 形态}：文件是 "copy"
    （已经是符号链接的不动，记 "symlink"），.ssh 是 "symlink" / "junction" / "copy"；
    建不成是 "failed"。用户 home 里没有的那一样不在返回值里。user_home 不给用
    real_user_home()；空串 = 不建（测试身份、或认不出用户目录），返回空字典。

    任何失败只告警、不抛：没有这些入口会话照常能起，只是会话里的 git / ssh / npm
    不知道用户是谁。告警里只有名字，不带文件内容（.git-credentials、.npmrc 里是令牌）。"""
    home = os.path.abspath(home)
    if user_home is None:
        user_home = real_user_home()
    user_home = os.path.abspath(user_home) if user_home else ""
    out, problems = {}, []
    if not user_home:
        return out
    for name in _USER_FILES:
        src = os.path.join(user_home, name)
        if not os.path.isfile(src):
            continue
        try:
            out[name] = _entry_user_file(os.path.join(home, name), src)
        except Exception as e:            # 什么都挡不住会话启动：记一笔、告警、接着往下
            out[name] = "failed"
            problems.append("%s（%s）" % (name, _why(e)))
    ssh = os.path.join(user_home, _USER_DIR)
    if os.path.isdir(ssh):
        try:
            out[_USER_DIR] = _entry_ssh_dir(os.path.join(home, _USER_DIR), ssh)
        except Exception as e:
            out[_USER_DIR] = "failed"
            problems.append("%s（%s）" % (_USER_DIR, _why(e)))
    if problems:
        _log.warning("会话私有 home 里没有建全用户配置的入口，这个会话里 AI 跑的 git / ssh / npm "
                     "用不上它们：%s", "、".join(problems))
    return out


def _why(e):
    """失败原因只报异常类型与错误码：异常文案五花八门，不往日志里带。"""
    code = getattr(e, "winerror", None) or getattr(e, "errno", None)
    return "%s%s" % (type(e).__name__, " %s" % code if code else "")


def _entry_user_file(dst, src):
    """一个配置文件的入口：复制一份现在的。不建链接——符号链接要特权，硬链接不能跨卷
    （系统盘的用户目录、别的盘上的工具目录），复制在哪种机器上都成。代价是快照：用户
    之后改了配置，活着的会话看不到，下次起进程重铺时才刷新。"""
    if os.path.islink(dst):
        return "symlink"
    if os.path.getsize(src) > _USER_FILE_MAX:
        raise OSError("超过 %d 字节，不像配置文件" % _USER_FILE_MAX)
    with open(src, "rb") as f:
        data = f.read()
    _atomic_write_bytes(dst, data)
    return "copy"


def _entry_ssh_dir(dst, src):
    """.ssh 的入口：链接优先，建不了链接再复制小文件。链接是活的——会话里 ssh 往
    known_hosts 写的一行落到用户真实的目录，与不换 HOME 时一样；复制的是快照。
    已经是链接：指向 src 的留着，指向别处的（用户目录搬过家）拆掉重建。是普通目录
    （上回只能复制时留下的）就刷新里面的文件。"""
    if _is_link(dst):
        if _same_dir(dst, src):
            return _link_kind(dst)
        _drop_link(dst)
    elif os.path.isdir(dst):
        return _copy_dir_files(dst, src)
    for make in (_make_symlink, _make_junction):
        if make(dst, src):
            return _link_kind(dst)
    return _copy_dir_files(dst, src)


def _make_symlink(dst, src):
    """目录符号链接：要特权（或开着开发者模式），没有就抛 OSError。"""
    try:
        os.symlink(src, dst, target_is_directory=True)
    except OSError:
        return False
    return _checked(dst, src)


def _make_junction(dst, src):
    """目录联接：不要特权，可以跨卷，经 cmd 的 mklink 建。命令行整条自己拼，不走列表
    转义：路径里有空格以外的 cmd 元字符（& ^）时列表转义不加引号，命令会被截成两条、
    建出来的联接指向别处。路径里带「%变量%」的会被 cmd 先展开，同样指向别处——两种
    都靠建完核对兜住。"""
    if os.name != "nt":
        return False
    comspec = os.environ.get("COMSPEC") or "cmd.exe"
    line = '"%s" /d /v:off /c mklink /J "%s" "%s"' % (comspec, dst, src)
    try:
        subprocess.run(line, capture_output=True, timeout=_JUNCTION_TIMEOUT,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return False
    return _checked(dst, src)


def _checked(dst, src):
    """刚建的链接是不是指向 src：不是就拆掉，当没建成。"""
    if _is_link(dst) and _same_dir(dst, src):
        return True
    if os.path.lexists(dst):
        _drop_link(dst)
    return False


def _copy_dir_files(dst, src):
    """建不了链接：把 src 顶层的普通小文件复制过去，子目录、链接、大文件不动。"""
    os.makedirs(dst, exist_ok=True)
    skipped = []
    with os.scandir(src) as it:
        for e in it:
            if not e.is_file(follow_symlinks=False):
                continue
            if e.stat(follow_symlinks=False).st_size > _DIR_FILE_MAX:
                skipped.append(e.name)
                continue
            with open(e.path, "rb") as f:
                _atomic_write_bytes(os.path.join(dst, e.name), f.read())
    _log.warning("会话私有 home 的 %s 建不了链接，只复制了一份（改动不同步）%s", _USER_DIR,
                 "；没复制：%s" % "、".join(skipped) if skipped else "")
    return "copy"


def _is_link(p):
    """符号链接或目录联接。Windows 上联接在 lstat 里不是符号链接，只看得到重解析点
    属性；只拿 os.path.islink 认它，会被当成普通目录，后面的操作就顺着进到用户
    真实的 .ssh 里去了。"""
    try:
        st = os.lstat(p)
    except OSError:
        return False
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & reparse)


def _same_dir(a, b):
    """两个路径是不是同一个目录（链接与它指向的目录比）。比文件号；文件号为 0 的
    文件系统上退到比目录清单。"""
    try:
        sa, sb = os.stat(a), os.stat(b)
        if sa.st_ino:
            return (sa.st_ino, sa.st_dev) == (sb.st_ino, sb.st_dev)
        return sorted(os.listdir(a)) == sorted(os.listdir(b))
    except OSError:
        return False


def _link_kind(p):
    return "symlink" if os.path.islink(p) else "junction"


def _drop_link(p):
    """拆掉一个链接本身，不碰它指向的东西。"""
    try:
        os.unlink(p)
    except OSError:
        try:
            os.rmdir(p)
        except OSError:
            pass


def _drop_links(root):
    """把一棵树里的链接全拆掉。不走 os.walk：它不认目录联接，会顺着进到链接指向的
    目录里去。"""
    try:
        entries = list(os.scandir(root))
    except OSError:
        return
    for e in entries:
        if _is_link(e.path):
            _drop_link(e.path)
        elif e.is_dir(follow_symlinks=False):
            _drop_links(e.path)


# ---- 随会话删除 ----
#
# 一个会话在 ZCode 根下留两处东西：会话目录（会话库、带明文密钥的 provider 配置、私有
# home），和存储目录里按基座会话号归档的数据文件。存储目录是工具级共享的，不随会话
# 删，里面的条目要按会话号点名清。
#
# ZCode 给一个会话的数据文件定的位置（它自己的 session-data-files）：存储根的 cli 之下，
# artifacts / exec / agents / sessions 下各一个以会话号命名的目录，debug / rollout 下各
# 一份 model-io-<会话号>.jsonl。agents\<会话号>\ 是子代理输出（对话衍生的内容），其余
# 是产物、执行记录、模型调用轨迹。
# 子代理自己的子会话另有会话号，数据文件按它自己的会话号放。ZCode 删会话时从它的会话
# 库里查父子关系，这里用不上那套表，改从磁盘认：agents\<会话号>\ 下每一个子目录是一个
# 子代理，目录名是 agentId，它的子会话号是 sess_subagent_<agentId>（ZCode 的子代理
# runner 就这么铸的），目录里的 metadata.json 也记着 childSessionId。两处都认，取并集。
_SESSION_DATA_DIRS = ("artifacts", "exec", "agents", "sessions")
_MODEL_IO_DIRS = ("debug", "rollout")
# ZCode 拿会话号拼路径之前只认这些字符；这里同样拿它拼路径，先过同一道校验
_BASE_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
_SUBAGENT_SESSION_PREFIX = "sess_subagent_"

# 删树第一遍没删干净时，重试前先等这么久（秒），之后翻倍，封顶第二个数
_REMOVE_FIRST_WAIT = 0.05
_REMOVE_MAX_WAIT = 0.5


def _remove_tree(path):
    """删掉一个目录树或单个文件，返回没删掉的路径（空 = 删干净了）。不抛：出错的路径
    逐个记下来，由调用方决定重试还是上报——文件被占往往只占一小会儿，第一遍删不掉
    不等于删不了。

    链接只拆链接本身，不许顺着进到它指向的目录里删东西：私有 home 里有指向用户真实
    .ssh 的，会话产物里也可能有 AI 建的。"""
    if _is_link(path):
        _drop_link(path)
    else:
        _drop_links(path)
        if os.path.isdir(path):
            failed = []
            shutil.rmtree(path, onexc=lambda fn, p, exc: failed.append(p))
            if not os.path.lexists(path):
                return []            # 出错回调记过的也可能随后删掉了：以目录还在不在为准
            return failed or [path]
        if os.path.lexists(path):
            try:
                os.unlink(path)
            except OSError:
                return [path]
    return [path] if os.path.lexists(path) else []


def _remove_tree_retry(path, budget):
    """删一棵树，没删干净就带退避重试到上界 budget（秒），返回最后仍没删掉的路径。
    删会话时进程树刚退，库文件、日志句柄常常还没被系统放掉，安全软件也正扫着——都是
    短期占用。只删一遍的话，带着令牌复制件和明文密钥的目录就留在工具目录里，再没有
    代码回来删它。退避的做法同 app_state.replace_retry。"""
    deadline = time.monotonic() + budget
    delay = _REMOVE_FIRST_WAIT
    while True:
        left = _remove_tree(path)
        if not left or time.monotonic() + delay > deadline:
            return left
        time.sleep(delay)
        delay = min(delay * 2, _REMOVE_MAX_WAIT)


def _session_data_paths(cli_root, session_id):
    """一个会话号在存储根 cli 下占的条目（位置见本节开头的说明）。"""
    return ([os.path.join(cli_root, d, session_id) for d in _SESSION_DATA_DIRS]
            + [os.path.join(cli_root, d, "model-io-%s.jsonl" % session_id)
               for d in _MODEL_IO_DIRS])


def _subagent_session_ids(agents_dir, base_id):
    """agents 目录下以会话号命名的那个子目录里记着的子代理子会话号。metadata.json 里
    parentSessionId 对不上这个会话的不认；按目录名推的那一支不受这一条约束——目录
    就在它名下。"""
    out = set()
    try:
        names = os.listdir(agents_dir)
    except OSError:
        return out
    for nm in names:
        by_name = _SUBAGENT_SESSION_PREFIX + nm
        if _BASE_ID_RE.fullmatch(by_name):
            out.add(by_name)
        try:
            with open(os.path.join(agents_dir, nm, "metadata.json"), "r", encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        child, parent = meta.get("childSessionId"), meta.get("parentSessionId")
        if isinstance(child, str) and _BASE_ID_RE.fullmatch(child) and parent in (None, base_id):
            out.add(child)
    return out


def _owned_session_ids(cli_root, base_ids):
    """这些基座会话号，加上它们名下子代理的子会话号（子会话再往下照样找）。基座会话号
    是从会话元数据里来的，不合规的、不是字符串的不要——拿它拼路径之前先过校验。"""
    queue = [b for b in base_ids if isinstance(b, str) and _BASE_ID_RE.fullmatch(b)]
    seen = set()
    while queue:
        cur = queue.pop()
        if cur in seen:
            continue
        seen.add(cur)
        queue += [cid for cid in _subagent_session_ids(os.path.join(cli_root, "agents", cur), cur)
                  if cid not in seen]
    return sorted(seen)


def _remove_session_data(base_ids, budget):
    """清掉存储目录里这些基座会话号（含子代理子会话）的数据文件，返回没删掉的路径。
    先把会话号凑齐再动手：子会话号记在 agents 目录下那个会话的子目录里，目录一删
    就找不到了。"""
    cli_root = os.path.join(tool_root(), "storage", "cli")
    left = []
    for sid in _owned_session_ids(cli_root, base_ids):
        for p in _session_data_paths(cli_root, sid):
            if os.path.lexists(p):
                left += _remove_tree_retry(p, budget)
    if left:
        _log.warning("ZCode 存储目录里这个会话的数据没删干净（文件被占着）：%d 处，在 %s 下",
                     len(left), cli_root)
    return left


def _retire_home(home):
    """告诉技能同步「这个 home 不再往里写」。登记不成只告警：挡不住删除，只是少了那层
    保护（删到一半时同步可能把配置写回来）。"""
    try:
        from . import skills_repo
        skills_repo.retire_zcode_home(home)
    except Exception:
        _log.warning("会话私有 home 没能登记为正在删，技能配置可能被写回（%s）", home, exc_info=True)


def _revive_home(home):
    """撤销登记：会话目录删干净了。撤销不成也没有后果，只是清单里多留一个键。"""
    try:
        from . import skills_repo
        skills_repo.revive_zcode_home(home)
    except Exception:
        pass


def remove_session_dir(sid, base_session_ids=()):
    """删掉一个会话在 ZCode 根下留的东西，返回还有没有没删干净的（True = 有，已告警）。
    不抛。删会话时调——进程先收掉，文件才不被占。

      会话目录        会话库、带明文密钥的 provider 配置、私有 home
      存储目录的条目  按基座会话号归档的子代理输出、产物、执行记录、模型调用轨迹；
                      base_session_ids 是这个 harness 会话用过的基座会话号（当前那个与
                      换代前的历代），不给就只删会话目录

    私有 home 里可能有指向用户真实目录的链接：树里的链接只拆不进（见 _remove_tree）。
    被占着的文件带退避重试，重试后仍在的留着——会话目录里有密钥与令牌的复制件，一定
    告警；返回值让调用方知道这次没删干净。"""
    try:
        sdir = session_dir(sid)
    except ValueError:
        return False
    left = _remove_session_tree(sdir)
    left += _remove_session_data(base_session_ids, _st.REPLACE_WAIT)
    return bool(left)


def _remove_session_tree(sdir):
    """删会话目录，返回没删掉的路径。"""
    home = os.path.join(sdir, "home")
    if not os.path.lexists(sdir):
        _revive_home(home)              # 上次没删干净的残留已经不在了：登记一并撤掉
        return []
    _retire_home(home)
    left = _remove_tree_retry(sdir, _st.REPLACE_WAIT)
    if left:
        _log.warning("会话的 ZCode 目录没删干净（文件被占着）：%s——%d 处没删掉，里面有"
                     "密钥与令牌的复制件，关掉占着它的程序后手动删", sdir, len(left))
    else:
        _revive_home(home)
    return left


def prepare_session(sid, cwd, profile=None, model_id=None, thought=None,
                    via="direct", entry=None):
    """为一个会话备齐 ZCode 要的一切并返回 dict：
      env           spawn 用的整份环境（prepare_session_env 返回的就是它）
      model         session/create 的 model 参数（defaultModelSelection）
      thought_level session/create 的 thoughtLevel
      session_dir / home / db_path / config_path / data_dir / storage_dir   各处路径
      provider_id / via / fp（配置与环境的指纹，不含明文；send 前比对用）
      skills_synced 本工程的技能根与禁用标记有没有并进私有 home（False = 没对齐，已告警；
                    会话照常能起，只是看不到本工程的技能）
      user_entries  私有 home 里为用户真实配置建的入口 {名字: 形态}（link_user_configs；
                    空 = 没建：测试身份、或用户目录里没有这几样）
    cwd 是会话的工作目录（spawn 的 cwd、session/create 的 workspacePath），不存在直接抛。
    via / entry 的含义见 build_provider_config。"""
    sid = _check_sid(sid)
    cwd = os.path.abspath(str(cwd or ""))
    if not os.path.isdir(cwd):
        raise RuntimeError("会话工作目录不存在，没法为 ZCode 会话做准备：%s" % cwd)
    prof, m = _resolve(profile, model_id)
    model = default_model_selection(prof, m["id"], thought)
    doc = build_provider_config(prof, m["id"], model["options"]["reasoningLevel"], via, entry)
    issues = validate_provider_config(doc)
    if issues:
        raise RuntimeError("生成的 ZCode provider 配置没过自检：%s" % "；".join(issues[:5]))
    root = tool_root()
    data_dir, storage_dir = os.path.join(root, "data"), os.path.join(root, "storage")
    sdir = session_dir(sid)
    home = os.path.join(sdir, "home")
    db_path = os.path.join(sdir, "db.sqlite")
    config_path = os.path.join(sdir, "provider_config.json")
    for d in (data_dir, storage_dir, sdir, home, os.path.join(home, ".zcode")):
        os.makedirs(d, exist_ok=True)
    write_provider_config(doc, config_path)
    skills = sync_skills_config(home)       # 用户级配置（技能根、禁用标记）落在这个 home 里
    entries = link_user_configs(home)       # AI 跑的 git / ssh / npm 按 HOME 找的用户配置
    extra = {"ZCODE_MODEL_RETRY_MAX_RETRIES": "0"} if via == "route" and entry else None
    env = spawn_env(home, data_dir, storage_dir, db_path, config_path, extra)
    return {
        "sid": sid, "cwd": cwd, "env": env, "model": model,
        "thought_level": model["options"]["reasoningLevel"],
        "session_dir": sdir, "home": home, "db_path": db_path, "config_path": config_path,
        "data_dir": data_dir, "storage_dir": storage_dir,
        "provider_id": model["providerId"],
        "via": "route" if (via == "route" and entry) else "direct",
        "skills_synced": skills is not None,
        "user_entries": entries,
        "fp": _lc.env_fp({"doc": doc, "env": env}),
    }


def prepare_session_env(sid, cwd, profile=None, model_id=None, thought=None,
                        via="direct", entry=None) -> dict:
    """一个 ZCode 会话进程的 spawn 环境（见 prepare_session）；另需的模型 / 档位用
    default_model_selection / thought_level_for 查。"""
    return prepare_session(sid, cwd, profile, model_id, thought, via, entry)["env"]
