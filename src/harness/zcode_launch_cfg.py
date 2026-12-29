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

思考档位同理、由这里写全（MODEL_LEVELS）：每个模型的 values（弱 → 强）与 map（档位怎么进请求体）都取基座
随包的内置规则对这一家的值，个人规则把它们钉死——起进程前算出的默认档位才一定在基座认的档位里。用户纠正
「ZCode 思考档位也是有最高，高，低的」：GLM-5.x、Kimi K3 是 low / high / max，往请求体写 output_config.effort。
智谱 GLM-5.3-Flash 三档实跑通过（三档的请求体不同、都收）；DeepSeek、Kimi、阿里这几家的档位只读源码与内置
规则得出，没有实跑。内置表里只有兜底规则的模型（MiniMax、豆包、阶跃这几家）保持两档开关、不写 effort：
兜底规则写的 thinking: adaptive 各家端点认不认没有验证过。原生联网搜索、对话中途 System、视频 / PDF 输入
一律关——这几项是 ZCode 对这几家「声称」的能力，上游端点认不认没有验证过，开了可能在长会话里报错。窗口取
方案表里存的原值（ZCode 没有 Claude Code 那道窗口上限）。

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
from contextlib import contextmanager

from src import app_state as _st
from . import launch_cfg as _lc
from . import model_table as _mt

_log = logging.getLogger(__name__)

PROVIDER_ID_PREFIX = "fc-"       # providerId = 前缀 + 方案的路由标签：不随方案改名变
API_TYPE = "anthropic-messages"
SCHEMA_VERSION = 1
GROUP = "standard-personal"

# 思考档位怎么进请求体：每个模型的个人规则把 values（弱 → 强）与 map 写全，运行时生效的档位与映射
# 就完全由这里决定。靠基座内置的表不行——它有远程同步，表一变，起进程前算出的默认档位就可能不在
# 基座认的列表里，被它静默换成别的模型的最高档。
# map 是一段受限 CEL（求值结果是对象字面量，两支都是对象字面量的三目也行；对象字面量里还能再嵌三元），
# 结果按 JSON merge patch 叠到请求体上。
# 表里没有的模型只有开关：enabled 不往请求体里写思考相关的键（交给厂商缺省），disabled 显式关思考
LEVELS = ("disabled", "enabled")
MAP_THINKING = ("reasoningLevel == 'disabled' ? { 'thinking': { 'type': 'disabled' } } : {}")

# 各家模型的档位与映射：照抄基座随包的内置规则对这一家的值（tests/test_zcode_levels_builtin.py 拿那份
# 规则逐条比对，基座升级后不同步就红）。自上而下取第一个「包含」匹配，不分大小写。
# 内置表里只有兜底规则的那几家（MiniMax、豆包、阶跃）不列：兜底规则写的 thinking: adaptive 各家端点
# 认不认没有验证过，它们照旧走上面那两档
_EFFORT_ON = ('{\n  "thinking": {\n    "type": "enabled"\n  },\n'
              '  "output_config": {\n    "effort": reasoningLevel\n  }\n}')
_EFFORT_ONLY = '{\n  "output_config": {\n    "effort": reasoningLevel\n  }\n}'
_EFFORT_OFF_ON = ('reasoningLevel == "disabled"\n  ? {\n      "thinking": {\n        "type": "disabled"\n      }\n    }\n'
                  '  : {\n      "thinking": {\n        "type": "enabled"\n      },\n'
                  '      "output_config": {\n        "effort": reasoningLevel\n      }\n    }')
_SWITCH = ('{\n  "thinking": {\n    "type": reasoningLevel == "enabled" ? "enabled" : "disabled"\n  }\n}')
_ALWAYS_ON = ('{\n  "thinking": {\n    "type": reasoningLevel == "disabled" ? "disabled" : "enabled"\n  }\n}')
_THREE = ("low", "high", "max")
MODEL_LEVELS = (
    (re.compile(r"glm-5\.[34]", re.I), _THREE, _EFFORT_ON),
    (re.compile(r"kimi-k3", re.I), _THREE, _EFFORT_ONLY),
    (re.compile(r"deepseek-(?:v4(?:[.-]1)?-flash|v4-pro|flash)", re.I), ("disabled",) + _THREE, _EFFORT_OFF_ON),
    (re.compile(r"qwen3\.8-(?:max|flash)", re.I), ("low", "medium", "xhigh"), _EFFORT_ON),
    (re.compile(r"kimi-k2\.7-code", re.I), ("enabled",), _ALWAYS_ON),
    (re.compile(r"kimi-k2\.6", re.I), LEVELS, _SWITCH),
    (re.compile(r"mimo-v2\.6-(?:pro|flash)", re.I), LEVELS, _SWITCH),
    (re.compile(r"mimo-v2\.5(?:-pro)?", re.I), LEVELS, _SWITCH),
)
# 基座认得的档位名全集 = 上面两处表里出现过的档位。会话层存档位（新开、从档案重建、找回、成员继承）
# 与切换接口收档位都只认这里：各写一份的话，往表里加一档就会有一处存不住，用户选了的档位被悄悄换成
# 默认档（用户拍板「Zcode 思考档位也是有最高，高，低的」——档位名不止低 / 中 / 高 / 最高）
THOUGHT_LEVELS = tuple(dict.fromkeys(
    LEVELS + tuple(level for _pat, values, _mp in MODEL_LEVELS for level in values)))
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


def profile_by_provider(pid, cached=False):
    """基座里的 providerId 反查方案：它是方案的固定路由标签算出来的，不随方案改名变。找不到
    （方案被删了）返回 None。注册表条目丢了、按会话库找回时靠它把会话归回原来的方案。"""
    pid = str(pid or "").strip()
    if not pid:
        return None
    return next((prof for prof in _lc.all_profiles(cached) if provider_id(prof) == pid), None)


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


def model_vision(prof, mid):
    """这个模型是否支持图片输入（模型菜单「视觉」标签用，口径与 provider_config 的 supportsImage
    同源）：方案表存的那条显式写了 vision 以它为准，否则按 _VENDOR_INPUTS 的缺省。"""
    raw = _raw_entry(prof, mid)
    if raw and isinstance(raw.get("vision"), bool):
        return raw["vision"]
    return bool(vendor_inputs(_mt.bare(mid))[0])


def levels_of(model_id):
    """这个模型在 ZCode 下的思考档位（弱 → 强）与映射：MODEL_LEVELS 里第一个命中的；表里没有的模型
    只有开关（LEVELS / MAP_THINKING）。"""
    for pat, values, mapping in MODEL_LEVELS:
        if pat.search(_mt.bare(str(model_id or ""))):
            return values, mapping
    return LEVELS, MAP_THINKING


def model_levels(profile=None, model_id=None):
    """这个模型在 ZCode 里可选的档位（弱 → 强），按模型名查（MODEL_LEVELS）；profile 参数留着是为了
    往后要按方案分开时不用改调用方。"""
    return tuple(levels_of(model_id)[0])


def _profile_effort(prof):
    """方案自己设的默认思考档位（快照 env 的 CLAUDE_CODE_EFFORT_LEVEL）；没设是空串。"""
    return str(_mt._snapshot_env(prof).get("CLAUDE_CODE_EFFORT_LEVEL") or "").strip().lower()


_STRENGTH = {"low": 1, "medium": 2, "high": 3, "xhigh": 4, "max": 5}


def zcode_level(values, want="", default=""):
    """本工程的思考档位 → 该模型 ZCode 档位集合里的一个。
    同名优先。要的是强度档（low / medium / high / xhigh / max）而这个模型没有它：取强度不高于它的
    最高档；比它低的强度档一个也没有，取最接近的那档；只有开关档的模型取 enabled。要 disabled
    取最弱的那档。
    没给目标：方案设的默认档（default），再没有取最后一档——基座的默认档也是最后一档（主会话暂按
    推荐口径「默认档位 = 跟基座一致取最高档」，待用户最终确认）。"""
    values = [str(v) for v in (values or LEVELS) if v] or list(LEVELS)
    target = str(want or "").strip().lower() or str(default or "").strip().lower()
    if target in values:
        return target
    rank = _STRENGTH.get(target)
    if target == "disabled":
        return values[0]
    if rank is not None:
        strength = sorted((_STRENGTH[v], v) for v in values if _STRENGTH.get(v, 0) > 0)
        weaker = [v for s, v in strength if s <= rank]
        if weaker:
            return weaker[-1]
        if strength:
            return strength[0][1]
        if "enabled" in values:
            return "enabled"
    rest = [v for v in values if v != "disabled"]
    return (rest or values)[-1]


def model_level_default(profile=None, model_id=None):
    """这个模型不选档位时实际会用的那一档：方案设的默认档（这个模型没有就就近落），没设是它的
    最高档。"""
    return zcode_level(model_levels(profile, model_id), "", _profile_effort(profile))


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
    """这个会话该用的 ZCode 档位：会话选的思考档位（thought，模型真有的那一档；模型没有的就近落，
    见 zcode_level）；没选用方案的默认档位。"""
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
    values, mapping = levels_of(m["id"])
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
            "reasoningLevel": {"values": list(values), "map": mapping},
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
    null；括号配对。对象字面量里面的值可以再嵌三元——基座的受限 CEL 认，开关式的映射就是这么写的。"""
    s = str(expr or "")
    if not s.strip():
        return ["是空的"]
    bare = _MAP_STRING.sub("''", s)
    bad = sorted({m.group(0) for m in _MAP_IDENT.finditer(bare) if m.group(0) not in _MAP_WORDS})
    if bad:
        return ["用了不认识的标识符：%s" % "、".join(bad)]
    if any(bare.count(a) != bare.count(b) for a, b in ("{}", "()", "[]")):
        return ["括号不配对"]
    if bare.strip().startswith("{"):
        return []
    out = []
    if "?" in bare:
        _head, _, rest = bare.partition("?")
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
    else:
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


# 铺会话环境时等技能同步的跨进程锁最多这么久（秒），与删会话前的登记同档。技能启停触发的全量同步在
# 主进程，盘慢、home 多时一次要好几秒——只等它自己默认的那一小会儿，这一回这条会话就没有本工程的
# 技能根
_SKILLS_SYNC_WAIT = 10.0


def sync_skills_config(home):
    """把本工程的技能根与禁用标记并进会话私有 home 的 ZCode 用户配置（skills_repo 的
    sync_zcode_user_config）。ZCode 的用户级配置跟着 HOME 走，私有 home 里是空的，不并进去
    这个会话就看不到本工程的技能。
    等跨进程的同步锁等 _SKILLS_SYNC_WAIT 秒（比技能启停的全量同步那一处等得久）：会话环境
    只在起进程的时候铺，这一次没并进去，运行中的会话没有别的时机再对，这一回它就是没有本工程的
    技能根。返回动了哪些顶层键（空列表 = 本来就一致）；没对齐返回 None（已告警）——会话照常能起，
    只是没有技能根，不为这个挡住启动。"""
    try:
        from . import skills_repo
        skills_repo.revive_zcode_home(home)     # 铺会话环境：这个 home 从此是活会话的
        return skills_repo.sync_zcode_user_config(home, wait=_SKILLS_SYNC_WAIT)
    except Exception:
        _log.warning("会话私有 home 的 ZCode 用户配置没有对齐（%s）", home, exc_info=True)
        return None


# ---- 通用子代理的模型（基座的 agents-state.json）----
#
# 没有桌面宿主时，基座给内置子代理（general-purpose / Explore）定模型的唯一入口是这个文件。它在
# ZCode 的存储根下、所有会话共用一份。基座不是进程启动时读它，是给一条会话建运行时的时候读（处理
# session/create、运行时不在时的 session/resume），读到的固化进那条运行时的配置，之后不重读。
# 「每个方案有自己的子代理模型」因此是这样做成的：建运行时之前，把它所属方案的值写进去；等建会话的
# 请求回来了（那时基座已经读完）再放锁，让下一个会话启动。放早了，后启动的会话会把文件换成它的
# 投影，先启动的那条读到的就是别人的——它的 provider 配置里没有那一家，通用子代理起不来。
# 盘上的内容永远只是最后一个建运行时的会话的投影，真源是方案表——被后启动的会话改掉不算丢，
# 哪个会话重建运行时就按它的方案重写。
# 基座对显式覆盖是「解析不成功就让子代理起不来、不回落」：覆盖指向的 provider 必须在这个会话的
# provider 配置里，所以只写当前方案的模型，指向别家的旧覆盖一并摘掉。

SUBAGENT_STATE_FILE = ("v2", "agents-state.json")
SUBAGENT_STATE_REVISION = 1        # 基座见到缺它的文件，会先把内置覆盖清空一次再补上标记
SUBAGENT_GENERIC = "general-purpose"
_SUBAGENT_BUILTIN = (SUBAGENT_GENERIC, "Explore")
_SUBAGENT_STATE_WAIT = 45.0        # 等别的会话建完运行时：正常一次只占几秒
_SUBAGENT_FILE_WAIT = 15.0         # 等别的进程：只在不止一个后端实例时才有竞争
# 跨进程的锁文件放在状态文件旁边，名字不与基座自己那把锁相同：基座每次建运行时前对状态文件做迁移，
# 要动文件时在 <状态文件>.lock 建一个目录当锁，见到同名普通文件会当成升级前留下的删掉。两边用同一个
# 名字，并发启动时互相等，还会把对方的锁文件删掉
_SUBAGENT_LOCK_SUFFIX = ".fc-lock"
_subagent_state_lock = threading.Lock()
# 前台优先（用户拍板「后台预起让路」）：正在等启动锁的前台会话数。后台预起来拿锁时它不为零就
# 不抢，等前台拿到、用完再试——后台预起的临界段里有历史迁移导入，可长达半分钟，不该让主动点开
# 别的会话的用户排在它后面
_fg_waiters = 0
_fg_waiters_lock = threading.Lock()
_YIELD_SLEEP = 0.1                  # 后台预起让路时每一步的间隔


class SubagentStateError(Exception):
    """子代理状态文件读不出、写不进。文案给用户看：说清哪个文件、还能怎么办。"""


def agents_dir():
    """基座加载用户级自定义子代理定义的目录（只认这一层直接的 .md / .markdown）。"""
    return os.path.join(tool_root(), "storage", "agents")


def subagent_state_path():
    """基座的 agents-state.json（见本节开头的说明）。"""
    return os.path.join(tool_root(), "storage", *SUBAGENT_STATE_FILE)


def subagent_model_for(prof, thought=None):
    """这条会话的通用子代理该用的模型选择（基座的 ModelSelection）；None = 跟随主会话。
    两级取值，与原来下发给 CLI 的同一个口径：方案指定的通用子代理模型（面板写的
    harness_roles.subagent_model）优先，没指定用方案快照自带的子代理档位键。取到的必须在这家方案的
    模型表里——理由见本节开头；指定的名字在表外时照原口径回退这一家的重档，重档也没有（或重档也
    不在表里）才当没指定、跟随主会话，告警。档位跟会话此刻的一样。"""
    picked = str(_lc._subagent_override(prof) or "").strip() \
        or str(_lc._snapshot_env(prof).get("CLAUDE_CODE_SUBAGENT_MODEL") or "").strip()
    if not picked:
        return None
    try:
        p, m = _resolve(prof, picked)
    except (RuntimeError, ValueError):
        _log.warning("方案「%s」的通用子代理模型「%s」不在它的模型表里，这个方案的通用子代理跟随主会话",
                     str((prof or {}).get("name") or ""), picked)
        return None
    return default_model_selection(p, m["id"], thought)


def manual_builtin_from_state(state):
    """状态文件里的手设登记（{name: selection}）。只认管理页 set_builtin 明确写进 fcManualBuiltIn
    的值登记（dict）；旧文件没有登记、或上一轮中间形态的名单键都不算手设——分不清来源的旧值一律按
    投影值处理（默认状态：回跟随会话，用户可再配置）。用户令：有冲突就用默认状态，万无一失。"""
    base = dict(state) if isinstance(state, dict) else {}
    out = {}
    man = base.get("fcManualBuiltIn")
    if isinstance(man, dict):
        for k, v in man.items():
            if k in _SUBAGENT_BUILTIN and isinstance(v, dict):
                out[str(k)] = v
    return out


def merge_subagent_state(state, selection, provider):
    """把「这条会话的通用子代理用哪个模型」并进状态文件的内容，返回新的整份。
    只动内置子代理那两项与修订标记；禁用清单、插件子代理的覆盖、不认识的键有就原样留着。
    指向别家 provider 的内置覆盖摘掉（这条会话的 provider 配置里没有它，留着派那个子代理就起不来）。

    管理页手设（用户拍板「内置标「内置」不可删可改模型+思考等级」）：状态文件的 fcManualBuiltIn 存
    {name: selection}（手设的值本身，含 providerId）——方案没指定通用子代理模型时手设值持续生效
    （provider 对得上时写进覆盖；对不上照摘，基座硬约束）；方案指定了则仍以方案的值为准（方案指定
    的优先级高于手设），手设登记不动，方案清空后折回手设值。没有登记手设的 general-purpose 覆盖
    是投影写进去的旧值（升前旧文件也一样：没有登记就分不清来源），方案没指定时摘掉、回跟随
    （默认状态，用户可再配置）。"""
    base = dict(state) if isinstance(state, dict) else {}
    manual = manual_builtin_from_state(base)
    old_ov = base.get("builtInModelSelectionOverrides")
    old_ov = old_ov if isinstance(old_ov, dict) else {}
    overrides = {}
    # 别的内置（Explore 等）与文件里不认识的键：provider 对得上的原样带着；手设登记的按登记值写回
    for name, sel in old_ov.items():
        if name == SUBAGENT_GENERIC:
            continue
        if isinstance(sel, dict) and str(sel.get("providerId") or "") == provider:
            overrides[name] = sel
    for name, sel in manual.items():
        if name == SUBAGENT_GENERIC or name not in _SUBAGENT_BUILTIN:
            continue
        if str(sel.get("providerId") or "") == provider:
            overrides[name] = sel
    inherit = base.get("builtInModelInheritParent")
    inherit = [n for n in (inherit if isinstance(inherit, list) else []) if n in _SUBAGENT_BUILTIN]
    # 「跟随主模型」与具体覆盖互斥，这里只对 general-purpose 不让两者并存——这条会话只定它用哪个
    # 模型。别的内置子代理（Explore）的覆盖与跟随标记是文件里原有的，原样留着；两者并存时基座以
    # 覆盖为准。手设的覆盖在场时也不写跟随标记（基座以覆盖为准，写了是误导）
    if selection is not None:
        overrides[SUBAGENT_GENERIC] = dict(selection)
        if SUBAGENT_GENERIC in inherit:
            inherit.remove(SUBAGENT_GENERIC)
    else:
        gsel = manual.get(SUBAGENT_GENERIC)
        if isinstance(gsel, dict) and str(gsel.get("providerId") or "") == provider:
            overrides[SUBAGENT_GENERIC] = gsel
            if SUBAGENT_GENERIC in inherit:
                inherit.remove(SUBAGENT_GENERIC)      # 手设在场：跟随标记拿掉
        elif SUBAGENT_GENERIC not in inherit:
            inherit.append(SUBAGENT_GENERIC)
    rev = base.get("builtInModelDefaultsRevision")
    revs = [SUBAGENT_STATE_REVISION]
    if isinstance(rev, int) and not isinstance(rev, bool):
        revs.append(rev)
    out = {"disabledAgentIds": base.get("disabledAgentIds", []),
           "builtInModelSelectionOverrides": overrides,
           "builtInModelInheritParent": inherit,
           "pluginAgentModelSelectionOverrides": base.get("pluginAgentModelSelectionOverrides", {}),
           "builtInModelDefaultsRevision": max(revs)}
    for k, v in base.items():
        out.setdefault(k, v)
    out["fcManualBuiltIn"] = manual
    out.pop("fcManualBuiltInOverrides", None)   # 旧旁路键（中间形态）不再使用
    return out


def read_subagent_state(path=None):
    """读状态文件的整份内容，返回 (内容, 写回用的原始字节)。文件不存在返回 ({}, None)。
    读不出、或不是 JSON 对象就抛，不拿一份空的盖上去（与 provider 配置同一个口径：无效的文件
    原样留着，等用户修）——盖上去会把它记着的禁用清单、插件覆盖一起弄丢。"""
    path = path or subagent_state_path()
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return {}, None
    except OSError as e:
        raise SubagentStateError(
            "读不了基座的子代理状态文件 %s：%s。这条会话的通用子代理按文件里现有的值走，可能起不来；"
            "修好这个文件后重开会话" % (path, e))
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        raise SubagentStateError(
            "基座的子代理状态文件不是合法的 JSON：%s。这条会话的通用子代理按文件里现有的值走，可能起不来；"
            "修好或删掉这个文件后重开会话" % path)
    if not isinstance(doc, dict):
        raise SubagentStateError(
            "基座的子代理状态文件里不是一个 JSON 对象：%s。这条会话的通用子代理按文件里现有的值走，可能起不来；"
            "修好或删掉这个文件后重开会话" % path)
    return doc, raw


def write_subagent_state(doc, path=None):
    """状态文件原子落盘（同目录临时文件 → app_state.replace_retry）。写不进就抛。"""
    path = path or subagent_state_path()
    try:
        _atomic_write_text(path, json.dumps(doc, ensure_ascii=False, indent=2))
    except Exception as e:
        raise SubagentStateError(
            "写不进基座的子代理状态文件 %s：%s。这条会话的通用子代理可能起不来；"
            "检查这个目录能不能写，然后重开会话" % (path, e))
    return path


def _file_lock(path, wait):
    """状态文件旁边的跨进程锁（文件名见 _SUBAGENT_LOCK_SUFFIX）：操作系统级的字节范围锁，进程一
    退出就自动松开，不会留下没人持有的锁。拿到了返回描述符（交给 _file_unlock）；等满 wait 秒没
    拿到返回 None；-1 = 这个平台没有这种锁，调用方只靠模块锁。锁文件建不了、打不开就抛 OSError
    ——与「等满没拿到」是两回事，提示不同。"""
    lock_path = path + _SUBAGENT_LOCK_SUFFIX
    os.makedirs(os.path.dirname(os.path.abspath(lock_path)), exist_ok=True)
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT)
    try:
        import msvcrt
    except ImportError:
        os.close(fd)
        return -1
    deadline = time.monotonic() + wait
    while True:
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return fd
        except OSError:
            if time.monotonic() >= deadline:
                os.close(fd)
                return None
            time.sleep(0.02)


def _file_unlock(fd, lock_path=None):
    """放掉 _file_lock 拿到的锁。锁文件不删：放锁后删掉它，另一个进程恰好在 os.open 与
    msvcrt.locking 之间被调度时，会在新文件上加锁而与持旧 fd 的进程不互斥（字节锁跟着 fd 走，
    文件被删重建就是两个 inode）；留着它永远是同一个文件、字节锁照样互斥。进程退出时系统自动松锁。
    lock_path 留着只为既有调用点照旧传。"""
    if fd is None or fd < 0:
        return
    try:
        import msvcrt
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except Exception:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _lock_failure(lock_path):
    """锁文件建不了的原因与处置（都给用户看）：路径被一个目录占着、它所在的这一层不是目录、目录
    写不了——三种处置不同，不能都归到「检查目录能不能写」。"""
    if os.path.isdir(lock_path):
        return "这个路径被一个目录占着", "把它挪走"
    if not os.path.isdir(os.path.dirname(lock_path)):
        return "它所在的这一层不是一个目录（被文件占着）", "把那个文件挪走"
    return "这个目录写不了", "检查这个目录能不能写"


class SubagentStateScope(object):
    """建会话运行时那一段的账：状态文件换成了这条会话的内容、两把锁还在不在手里。"""

    def __init__(self):
        self.path = subagent_state_path()
        self.locked = False      # 状态文件已是这条会话的内容，两把锁都在手里；release 之后是 False，出作用域就不回滚
        self.error = None        # 没能应用的原因（给用户看的文案）
        self.backup = None       # 写入前的原始字节；None = 原本没有这个文件
        self._fd = -1
        self._lock_path = None   # 拿到文件锁时记下锁文件在哪（放锁不删它，只记路径供排错看）
        self._held = False       # 模块锁还在手里

    def release(self):
        """基座已经给这条会话建好了运行时（建会话 / 续会话的请求回来了，它读完了状态文件）：放锁，
        之后出错也不再回滚。建会话回来之前不许调——那之前基座还没读，放了锁别的会话就会把文件
        换成它的投影。"""
        if not self.locked:
            return
        self.locked = False
        self._unlock()

    def rollback(self):
        """基座没读到就写进去的那份撤回：原本有文件就写回原文，原本没有就删掉。撤不回只告警——
        别的会话下次建运行时会按它自己的方案重写。"""
        self.locked = False
        try:
            if self.backup is None:
                if os.path.exists(self.path):
                    os.remove(self.path)
            else:
                _atomic_write_bytes(self.path, self.backup)
        except Exception as e:
            self.error = ("基座的子代理状态文件没能恢复成写入前的样子（%s: %s）：%s。别的会话下次启动"
                          "会按它自己的方案重写" % (type(e).__name__, e, self.path))
            _log.warning("子代理状态文件没能恢复成写入前的样子 path=%s", self.path, exc_info=True)

    def _unlock(self):
        if self._fd not in (-1, None):
            _file_unlock(self._fd, self._lock_path)
            self._fd = -1
        if self._held:
            self._held = False
            _subagent_state_lock.release()


def _prepare_subagent_state(scope, prof, thought):
    """把状态文件换成这条会话的内容（模块锁已拿到）。没成只写 scope.error：文件不动，不挡会话启动。"""
    try:
        selection = subagent_model_for(prof, thought)
    except Exception as e:
        scope.error = ("这个方案的通用子代理模型算不出来（%s: %s）：这条会话的通用子代理按状态文件里现有的值走，"
                       "可能起不来；重新打开会话再试" % (type(e).__name__, e))
        return
    scope._lock_path = scope.path + _SUBAGENT_LOCK_SUFFIX
    try:
        scope._fd = _file_lock(scope.path, _SUBAGENT_FILE_WAIT)
    except OSError as e:
        why, fix = _lock_failure(scope._lock_path)
        scope.error = ("基座的子代理状态文件旁边建不了锁文件（%s：%s）：%s。这条会话的通用子代理按状态文件里"
                       "现有的值走，可能起不来；%s，然后重开会话"
                       % (why, getattr(e, "strerror", None) or e, scope._lock_path, fix))
        scope._lock_path = None
        return
    if scope._fd is None:
        scope.error = ("别的进程正占着基座的子代理状态文件，等了 %d 秒没等到：这条会话的通用子代理按文件里现有的值走，"
                       "可能起不来；重新打开会话再试" % int(_SUBAGENT_FILE_WAIT))
        return
    try:
        state, raw = read_subagent_state(scope.path)
        write_subagent_state(merge_subagent_state(state, selection, provider_id(prof)), scope.path)
    except SubagentStateError as e:
        scope.error = str(e)
        return
    except Exception as e:
        scope.error = ("基座的子代理状态文件没能换成这个方案的值（%s: %s）：%s。这条会话的通用子代理按文件里现有的值走，"
                       "可能起不来；重新打开会话再试" % (type(e).__name__, e, scope.path))
        return
    scope.backup, scope.locked = raw, True


def _acquire_state_lock(wait, background):
    """拿启动保护的模块锁：拿到了返回 True，等满 wait 秒没拿到返回 False。
    background 是后台预起（warmup 那一趟）：有前台会话在等这把锁就让路，不参与竞争，等它们拿到、
    用完再试；总时限与等满之后的处置和前台一样。只有「前台已经在等」的那一刻才分得出先后——后台
    预起已经拿着锁在建运行时的时候前台才来，前台照旧等它做完。"""
    global _fg_waiters
    if not background:
        with _fg_waiters_lock:
            _fg_waiters += 1
        try:
            return _subagent_state_lock.acquire(timeout=wait)
        finally:
            with _fg_waiters_lock:
                _fg_waiters -= 1
    deadline = time.monotonic() + wait
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        if _fg_waiters:
            time.sleep(min(_YIELD_SLEEP, left))
        elif _subagent_state_lock.acquire(timeout=min(_YIELD_SLEEP, left)):
            return True


@contextmanager
def subagent_state_scope(prof, thought=None, background=False):
    """基座给这条会话建运行时前后的那一段（session.start 在这里起进程并建会话；运行时被卸载后的
    重新续会话也走它）。

    进来：算出这条会话的通用子代理模型，拿模块锁（线程之间）与文件锁（进程之间），都带超时；把状态
    文件换成这条会话的内容，原文留在手里。基座读完了（建会话 / 续会话的请求回来了）之后，调用方调
    scope.release() 放锁。Claude 时代的子代理定义也在这一段里导入、投影到这条会话的方案（基座读定义
    与读状态文件是同一时机）。
    出去：还没 release 就说明基座没读到（起不来、建会话被拒或没应答）——把文件恢复成写入前的样子，
    再放锁。

    任何一步没成都不挡会话启动：scope.error 里是给用户看的原因。只有「模块锁等满没拿到」是真的空手
    进来（锁不在手里）；其余几种没成（模型算不出、锁文件建不了、文件锁没拿到、状态文件读不出或
    写不进）时模块锁还在手里，到出作用域才放——文件没换成这条会话的内容，这条会话的整个启动期间
    别的会话照样进不来。
    background：这一趟是后台预起——拿模块锁时给前台让路（_acquire_state_lock）。"""
    scope = SubagentStateScope()
    if not _acquire_state_lock(_SUBAGENT_STATE_WAIT, background):
        scope.error = ("别的会话正在启动，等了 %d 秒没轮到：这条会话的通用子代理按状态文件里现有的值走，"
                       "可能起不来；重新打开会话再试" % int(_SUBAGENT_STATE_WAIT))
        yield scope
        return
    scope._held = True
    try:
        _prepare_subagent_state(scope, prof, thought)
        _sync_legacy_agent_defs(scope, prof)
        yield scope
    finally:
        if scope.locked:
            scope.rollback()
        scope._unlock()


# ---- Claude 时代的子代理定义（保真迁移）----
#
# 基座只读它自己存储根下的 agents 目录，Claude 时代的 ~/.claude/agents 它不读；那里的定义写 model 多是
# 光一个模型名或 sonnet / opus 这类别名，在基座眼里都等于「跟随主会话」（要 providerId/modelId 才算
# 指定了模型）。用户拍板「选b，保真」：把旧定义导入进来，把原来指定的模型显式写出来。
#
# 一个定义只能钉一个 provider，定义目录又是所有方案共用的一份；Claude 时代「跟着会话的方案走」的
# 原意靠两步还原——
#   · 导入（幂等）：目标目录里没有同名文件的才从旧目录导入，能解析出模型的把 model 行换成那一家的
#     写法，其余原样；源目录只读，不改一个字。导入结果记在 agents-migration.json；记过账的不再看
#     （上一次没成的除外）。
#   · 投影（每条会话建运行时之前，_sync_legacy_agent_defs）：导入来的定义记着「解析出的模型名」，
#     这条会话所属方案的模型表里有它、文件里现在又不是这一家，就把 model 行换成这一家的——每条会话
#     的运行时里，定义都指向自己方案的同一个模型。文件里的写法与上次写进去的对不上 = 用户改过，
#     一律不动。不撤回：每次启动都重新校正。
# 两步都只在启动保护的锁在手里时做（与状态文件同一把）：并发启动时不会互相覆盖。
#
# model 行的改写规则：
#   光一个模型名 → 各方案模型表里找它（去窗口后缀比）：只有一家有就用它，好几家都有优先默认方案；
#                  一个都没有 → 原样留着（= 跟随主会话），面板里说一声
#   main / opus / sonnet / haiku → 默认方案对应档位的模型；该档位是空的同样原样留着
#   inherit、已经带 providerId/modelId 或 custom: 编码的 → 原样
# 解析出了具体模型的，model 行后面补 / 对齐一行 thoughtLevel（这个模型在这家方案的默认档位）：基座规定
# 指定了具体模型的定义必须带着档位，没有的话派它时报「未选择思考档位」（reasoning-level-missing）。
# 导入时源定义已经带着这一行的就换成默认档——这个键是 ZCode 的概念，Claude 时代的旧定义不会带着；
# 投影换到别的方案时只补缺的，已有的一行不动。
# 投影这一步在多方案下才完整（主会话暂按推荐口径「做」，待用户最终确认）。

AGENTS_MIGRATION_FILE = ("storage", "agents-migration.json")
_LEGACY_AGENTS = (".claude", "agents")
AGENTS_MIGRATION_SCHEMA = 1
_DEF_SUFFIXES = (".md", ".markdown")
_DEF_NAME = re.compile(r"[^/\\]{1,200}")
_LEGACY_SLOTS = {"main": "ANTHROPIC_MODEL", "opus": "ANTHROPIC_DEFAULT_OPUS_MODEL",
                 "sonnet": "ANTHROPIC_DEFAULT_SONNET_MODEL", "haiku": "ANTHROPIC_DEFAULT_HAIKU_MODEL"}
_FRONTMATTER_OPEN = re.compile(r"^\ufeff?---[ \t]*\r?\n")
_FRONTMATTER_CLOSE = re.compile(r"^---[ \t]*(?:\r?\n|$)", re.M)
_MODEL_LINE = re.compile(r"^model:[ \t]*([^\r\n]*?)[ \t]*(?:\r?)$", re.M)
_THOUGHT_LINE = re.compile(r"^thoughtLevel:[ \t]*([^\r\n]*?)[ \t]*(?:\r?)$", re.M)


def legacy_agents_dir():
    """Claude 时代的用户级子代理定义目录。只迁这一层（项目级的定义随仓库走，不迁）；认不出用户
    目录（测试身份、没给 FC_USER_HOME）给空串 = 没有旧定义可迁。"""
    home = real_user_home()
    return os.path.join(home, *_LEGACY_AGENTS) if home else ""


def agents_migration_path():
    """迁移记录（导入过哪些定义、各自解析出了什么、钉在哪一家）。"""
    return os.path.join(tool_root(), *AGENTS_MIGRATION_FILE)


def frontmatter_bounds(src):
    """定义文件源码里的 frontmatter：返回 (正文起点, 结束点, frontmatter 文本) 或 None。
    首行的 --- 与下一行独占的 --- 之间；BOM 不算内容。"""
    m1 = _FRONTMATTER_OPEN.match(src)
    if not m1:
        return None
    i1 = m1.end()
    m2 = _FRONTMATTER_CLOSE.search(src[i1:])
    if not m2:
        return None
    return i1, i1 + m2.start(), src[i1:i1 + m2.start()]


def frontmatter_model(src):
    """frontmatter 里 model 一行的原写法（首尾空白去掉，引号留着）；没有 frontmatter 或没有这一行
    返回 None。"""
    bounds = frontmatter_bounds(src)
    if bounds is None:
        return None
    m = _MODEL_LINE.search(bounds[2])
    return m.group(1) if m else None


def with_frontmatter_model(src, value):
    """把 frontmatter 里 model 一行的值换成 value，其余一个字节不动（正文、别的键、BOM、CRLF、
    model 是 frontmatter 末行时闭合 --- 仍独占一行）。返回 (新文本, 有没有 model 行)。"""
    bounds = frontmatter_bounds(src)
    if bounds is None:
        return src, False
    i1, i2, fm = bounds
    # 只换值那一段（不吃换行）
    m = _MODEL_LINE.search(fm)
    if not m:
        return src, False
    return src[:i1] + fm[:m.start(1)] + value + fm[m.end(1):] + src[i2:], True


def frontmatter_thought(src):
    """frontmatter 里 thoughtLevel 一行的原写法；没有 frontmatter 或没有这一行返回 None。"""
    bounds = frontmatter_bounds(src)
    if bounds is None:
        return None
    m = _THOUGHT_LINE.search(bounds[2])
    return m.group(1) if m else None


def with_frontmatter_choice(src, model_value, level=None):
    """换 model 一行的值；level 给了就同时保证 thoughtLevel 一行是这个值（有就换、没有就紧跟 model 行
    后面添一行，换行符跟 model 行的一样）。其余一个字节不动。返回 (新文本, 有没有 model 行)。"""
    out, has = with_frontmatter_model(src, model_value)
    if not has or level is None:
        return out, has
    i1, i2, fm = frontmatter_bounds(out)
    m = _THOUGHT_LINE.search(fm)
    if m:
        return out[:i1] + fm[:m.start(1)] + level + fm[m.end(1):] + out[i2:], True
    # 闭合的 --- 必须独占一行，所以 model 行后面一定有换行：新行添在它后面
    end = i1 + _MODEL_LINE.search(fm).end() + 1
    if out[end - 1:end] != "\n":
        return out, True
    nl = "\r\n" if out[end - 2:end] == "\r\n" else "\n"
    return out[:end] + "thoughtLevel: " + level + nl + out[end:], True


def _plain(text):
    return str(text or "").strip().strip("\"'")


def _read_def(path):
    """原样读一份定义（BOM、换行风格都留着）。读不了抛。"""
    with open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def model_ref(prof, model_id):
    """定义文件里「这一家的这个模型」的写法：providerId/modelId；模型名自己带分隔符或 $（与解析
    格式冲突）时用基座的 custom: 编码。"""
    mid = str(model_id or "")
    if "/" in mid or "$" in mid:
        from urllib.parse import quote
        return "custom:%s:%s" % (quote(provider_id(prof), safe=""), quote(mid, safe=""))
    return "%s/%s" % (provider_id(prof), mid)


def resolve_legacy_model(raw):
    """旧定义里 model 的写法 → (类别, 解析出的模型名, 该用哪个方案, 要写进去的写法)。
    类别：model（解析出了具体模型，投影跟着它走）、inherit（没写或写 inherit）、fixed（本来就是
    基座认的具体写法）、unresolved（解析不出：原样留着，= 跟随主会话）。
    档位别名按默认方案解析：Claude 时代这几个名字指的是「当前方案」的某一档，哪个方案都一样是它自己的
    那一档，解析出的模型名记下来之后，投影那一步会把它换成每条会话自己方案的同一个模型。"""
    text = _plain(raw).strip()
    if not text or text == "inherit":
        return "inherit", None, None, text
    if "/" in text or text.startswith("custom:"):
        return "fixed", None, None, text
    if text in _LEGACY_SLOTS:
        base = active_profile()
        slot = _mt.bare(str(_mt._snapshot_env(base).get(_LEGACY_SLOTS[text]) or "")) if base else ""
        hit = next((m["id"] for m in (session_models(base) if base else [])
                    if _mt.same_model(m["id"], slot)), None)
        if not hit:
            return "unresolved", slot or None, None, text
        return "model", hit, base, model_ref(base, hit)
    want = _mt.bare(text)
    if not want:
        return "unresolved", None, None, text
    hits = [p for p in _lc.all_profiles()
            if any(_mt.same_model(m["id"], want) for m in session_models(p))]
    if not hits:
        return "unresolved", want, None, text
    active = _lc.active_name()
    pick = next((p for p in hits if str(p.get("name") or "") == active), hits[0])
    mid = next(m["id"] for m in session_models(pick) if _mt.same_model(m["id"], want))
    return "model", mid, pick, model_ref(pick, mid)


def read_agents_migration(path=None):
    """迁移记录整份。返回 (记录, 读到了没有)：没有这个文件是空记录、算读到了；读不出、坏了、
    版本认不得也是空记录、但算没读到——调用方这时候不写回，不拿一份空账盖掉。"""
    path = path or agents_migration_path()
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            doc = json.load(f)
    except FileNotFoundError:
        return {}, True
    except (OSError, ValueError):
        return {}, False
    if not isinstance(doc, dict) or doc.get("schemaVersion", AGENTS_MIGRATION_SCHEMA) != AGENTS_MIGRATION_SCHEMA:
        return {}, False
    return doc, True


def _write_agents_migration(doc, path=None):
    path = path or agents_migration_path()
    doc["schemaVersion"] = AGENTS_MIGRATION_SCHEMA
    return _atomic_write_text(path, json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True))


def _def_name(text, fname):
    """定义的名字：frontmatter 的 name，没有就用文件名去后缀（基座也这么认）。"""
    bounds = frontmatter_bounds(text)
    m = re.search(r"^name:[ \t]*(.+?)[ \t]*\r?$", bounds[2], re.M) if bounds else None
    return _plain(m.group(1)) if m and _plain(m.group(1)) else os.path.splitext(fname)[0]


def _imported_def(src, fname):
    """一份旧定义导入后的样子：解析出了具体模型的把 model 行换成那一家的写法，并补上这个模型的默认
    档位（指定了具体模型的定义必须同时有档位，没有的话基座派它时报「未选择思考档位」）；其余原样
    （一个字节不动——解析不出的留着就等于跟随主会话）。返回 (写进目标文件的文本, 账上的字段)。"""
    raw = frontmatter_model(src)
    kind, mid, hit, written = ("inherit", None, None, None) if raw is None else resolve_legacy_model(raw)
    rec = {"status": "imported", "kind": kind, "name": _def_name(src, fname), "source_model": raw,
           "model_id": mid, "written": None, "level": None, "profile": str((hit or {}).get("name") or "") or None}
    if kind != "model":
        if kind == "unresolved":
            rec["status"] = "kept"
            rec["why"] = ("默认方案没有给 %s 档位配模型" % _plain(raw) if _plain(raw) in _LEGACY_SLOTS
                          else "哪个方案的模型表里都没有「%s」" % (mid or _plain(raw)))
        return src, rec
    rec["written"] = written
    rec["level"] = model_level_default(hit, mid)
    return with_frontmatter_choice(src, written, rec["level"])[0], rec


def import_legacy_agent_defs(src_dir=None):
    """把 Claude 时代的用户级子代理定义导入基座的定义目录（第一步，幂等）：旧目录里每一个定义，
    目标目录里还没有同名文件的才导入；已有的一律不动（用户在 ZCode 下自己建的）。源目录只读。
    每导入一个记一笔账；记过账的不再看，只有上一次没成的（failed）下次对账再试一回——读不出、写不进
    多半是占着、满了一类过后就好的事，自愈了比让用户手动放强。返回这次的账 {文件名: 记录}——
    没有旧目录、账读不出都是空账。"""
    src_dir = legacy_agents_dir() if src_dir is None else src_dir
    if not src_dir:
        return {}
    try:
        names = sorted(n for n in os.listdir(src_dir)
                       if n.lower().endswith(_DEF_SUFFIXES) and _DEF_NAME.fullmatch(n)
                       and os.path.isfile(os.path.join(src_dir, n)))
    except OSError:
        return {}
    doc, readable = read_agents_migration()
    if not readable:
        _log.warning("子代理定义的迁移记录读不出，旧定义这次没有导入 path=%s", agents_migration_path())
        return {}
    defs = doc.setdefault("defs", {})
    todo = [n for n in names if n not in defs or defs[n].get("status") == "failed"]
    if not todo:
        return {}
    out = {}
    try:
        os.makedirs(agents_dir(), exist_ok=True)
    except OSError:
        _log.warning("建不了基座的子代理定义目录，旧定义没有导入 dir=%s", agents_dir(), exc_info=True)
        return {}
    for name in todo:
        rec = {"source": os.path.join(src_dir, name), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
        out[name] = defs[name] = rec
        target = os.path.join(agents_dir(), name)
        if os.path.exists(target):
            rec["status"] = "skipped_exists"
            continue
        try:
            src = _read_def(rec["source"])
            text, fields = _imported_def(src, name)
            _atomic_write_bytes(target, text.encode("utf-8"))
        except Exception as e:
            rec.update(status="failed", why="%s: %s" % (type(e).__name__, e))
            _log.warning("导入旧子代理定义没成 file=%s", rec["source"], exc_info=True)
            continue
        rec.update(fields)
    try:
        _write_agents_migration(doc)
    except Exception:
        # 文件已经进来了却没记上账：下次对账这一份算「目标已有」、跳过，也不会再跟着方案投影
        _log.warning("迁移记录写不进 path=%s", agents_migration_path(), exc_info=True)
    return out


def project_legacy_agent_defs(prof, path=None):
    """把导入来的定义投影到这条会话所属的方案（第二步）：记录里解析出了具体模型的，这家方案的模型表
    里有它、文件里现在又不是这一家，就把 model 行换成这一家的。文件里的写法与上次写进去的对不上 =
    用户改过，记下、不再动。这家方案没有这个模型的，文件不动（仍指向上一次那一家）、记一笔。
    上一次就是投影到这一家的直接跳过（不读写）。返回这次的账 {文件名: 记录}。"""
    if not isinstance(prof, dict):
        return {}
    doc, readable = read_agents_migration(path)
    defs = doc.get("defs")
    if not readable or not isinstance(defs, dict):
        return {}
    tag, mine = _mt.profile_tag(prof), session_models(prof)
    out = {}
    for fname, rec in sorted(defs.items()):
        if not (isinstance(rec, dict) and rec.get("kind") == "model" and _DEF_NAME.fullmatch(str(fname))
                and rec.get("status") in ("imported", "projected", "absent")
                and rec.get("projected") != tag):
            continue
        target = os.path.join(agents_dir(), fname)
        try:
            src = _read_def(target)
        except (OSError, ValueError):
            continue                     # 文件被挪走或改坏了：不动账，用户自己会看到
        if _plain(frontmatter_model(src)) != rec.get("written"):
            rec["status"] = "user_edited"    # 用户改过这一行：从此不再跟着方案走
            out[fname] = rec
            continue
        want_id = str(rec.get("model_id") or "")
        hit = next((m["id"] for m in mine if _mt.same_model(m["id"], want_id)), None)
        if hit is None:
            rec.update(status="absent", projected=tag)
            out[fname] = rec
            continue
        want = model_ref(prof, hit)
        if want != rec.get("written"):
            try:
                # 档位行只在缺的时候补（导入时写过；用户删了它会派不起来）；用户改过的档位不动
                text = with_frontmatter_choice(src, want, model_level_default(prof, hit)
                                               if frontmatter_thought(src) is None else None)[0]
                if _read_def(target) != src:
                    raise RuntimeError("定义文件在这期间被改过")
                _atomic_write_bytes(target, text.encode("utf-8"))
            except Exception:
                _log.warning("子代理定义没能换成这个方案的模型 file=%s", target, exc_info=True)
                continue
        rec.update(status="projected", written=want, projected=tag,
                   profile=str(prof.get("name") or "") or None)
        out[fname] = rec
    if out:
        try:
            _write_agents_migration(doc, path)
        except Exception:
            _log.warning("迁移记录写不进 path=%s", path or agents_migration_path(), exc_info=True)
    return out


def legacy_agent_defs(path=None):
    """给面板的迁移账 {defs, dir, readable}：defs 每个对过账的定义一条，按文件名排——
    {file, name, source, source_model, model_id, level, profile, status, kind, why, written, projected}
    （level 是导入时补的档位）；dir 是定义目录（导入没成时面板让用户手动往这里放）；readable 是
    这份账读没读出来（没读出来面板要说一声，不然「迁不了」的定义看着像没迁过）。"""
    doc, readable = read_agents_migration(path)
    rows = []
    for fname, rec in sorted((doc.get("defs") or {}).items()):
        if isinstance(rec, dict) and _DEF_NAME.fullmatch(str(fname)):
            rows.append({"file": fname, "name": str(rec.get("name") or os.path.splitext(fname)[0]),
                         "source": rec.get("source"), "source_model": rec.get("source_model"),
                         "model_id": rec.get("model_id"), "level": rec.get("level"),
                         "profile": rec.get("profile"),
                         "status": rec.get("status"), "kind": rec.get("kind"), "why": rec.get("why"),
                         "written": rec.get("written"), "projected": rec.get("projected")})
    return {"defs": rows, "dir": agents_dir(), "readable": readable}


def _sync_legacy_agent_defs(scope, prof):
    """启动保护里的那一步：导入 Claude 时代的子代理定义、把导入来的定义投影到这条会话的方案。只在
    文件锁在手里时做（与状态文件同一把锁：并发启动时别的进程不会同时改同一批定义）。任何一步没成都
    不挡会话启动，也不占 scope.error——状态文件那句提示更要紧；这里的账记在迁移记录里，面板看得见。"""
    if scope._fd in (-1, None):
        return
    try:
        import_legacy_agent_defs()
        project_legacy_agent_defs(prof)
    except Exception:
        _log.warning("子代理定义的导入 / 投影没做成，这条会话按定义目录里现有的走", exc_info=True)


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
_SSH_LINK_RETRY_FILE = ".fc-ssh-link-failed"    # 上次建不了 .ssh 链接的时刻，记在私有 home 根下
_SSH_LINK_RETRY_S = 24 * 3600                   # 建不了链接之后隔这么久，重铺时才再试一回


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
    """.ssh 的入口：链接优先，建不了链接再复制小文件（用户拍板「.ssh（目录——symlink 若权限允许，
    否则 cmd /c mklink /J，再失败就拷贝小文件或告警）」）。链接是活的——会话里 ssh 往 known_hosts
    写的一行落到用户真实的目录，与不换 HOME 时一样；复制的是快照。
    已经是链接：指向 src 的留着；指向别处的（用户目录搬过家）拆掉重建，拆不掉就按建不成报上去——
    链接还在的话，后面的复制会顺着它写进它指向的那个别的目录。是普通目录（上回只能复制时留下的）
    就刷新里面的文件；隔了 _SSH_LINK_RETRY_S 之后重铺时先再试一回建链接（上回也许只是一时建不成）。"""
    if _is_link(dst):
        if _same_dir(dst, src):
            return _link_kind(dst)
        _drop_link(dst)
        if _is_link(dst):
            raise OSError("指向别处的旧链接拆不掉")
    elif os.path.isdir(dst):
        if _ssh_link_retry_due(dst) and _swap_dir_for_link(dst, src):
            return _link_kind(dst)
        return _copy_dir_files(dst, src)
    for make in (_make_symlink, _make_junction):
        if make(dst, src):
            return _link_kind(dst)
    _note_ssh_link_failed(dst)
    return _copy_dir_files(dst, src)


def _ssh_retry_mark(dst):
    return os.path.join(os.path.dirname(dst), _SSH_LINK_RETRY_FILE)


def _note_ssh_link_failed(dst):
    """建不了 .ssh 的链接：记下这一刻。写不成就算了——后果只是下次重铺白再试一回。"""
    try:
        with open(_ssh_retry_mark(dst), "w", encoding="utf-8") as f:
            f.write(str(int(time.time() * 1000)))
    except OSError:
        pass


def _ssh_link_retry_due(dst):
    """.ssh 现在是普通目录（上回只能复制）：这回重铺要不要再试一回建链接。没记过上回失败、或者
    记的已经很旧了才试——不然建不了链接的机器每起一次进程都要陪着等一回 mklink。"""
    try:
        with open(_ssh_retry_mark(dst), "r", encoding="utf-8") as f:
            at = int(f.read().strip() or 0)
    except (OSError, ValueError):
        return True
    return time.time() * 1000 - at >= _SSH_LINK_RETRY_S * 1000


def _swap_dir_for_link(dst, src):
    """dst 是个普通目录（复制件）：把它挪到一边，试着建链接。建成了，挪开的复制件删掉、返回 True；
    建不成，挪回原处、返回 False（调用方照旧刷新里面的复制件）。挪不动也返回 False。"""
    aside = dst + ".fc-aside"
    try:
        if os.path.lexists(aside):
            _remove_tree(aside)
        _st.replace_retry(dst, aside, budget=_st.REPLACE_WAIT, op=os.rename)
    except OSError:
        return False
    if any(make(dst, src) for make in (_make_symlink, _make_junction)):
        _remove_tree(aside)
        _remove_tree(_ssh_retry_mark(dst))
        return True
    try:
        _st.replace_retry(aside, dst, budget=_st.REPLACE_WAIT, op=os.rename)
    except OSError:
        _log.warning("会话私有 home 的 %s 挪回原处没成，重新复制一份", _USER_DIR)
    return False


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
    目录里去。也不递归：会话产物可以很深，递归到头是 RecursionError，调用方只兜得住
    「目录不删、告警」。"""
    stack = [root]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for e in entries:
            if _is_link(e.path):
                _drop_link(e.path)
            elif e.is_dir(follow_symlinks=False):
                stack.append(e.path)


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


def _clear_readonly(p):
    """路径带着只读位就清掉，返回清没清成；本来就能写、或者已经不在了返回 False。只动
    交给它的这一个条目，不往别处扩展。"""
    try:
        st = os.stat(p)
    except OSError:
        return False
    readonly = (getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_READONLY", 0x1)
                or not st.st_mode & stat.S_IWRITE)
    if not readonly:
        return False
    try:
        os.chmod(p, stat.S_IWRITE)
    except OSError:
        return False
    return True


def _on_left(fn, p, failed):
    """删树时有一个条目没删掉：只读的清掉只读位马上再删一次——Windows 上删只读文件报的
    就是「拒绝访问」，不清位的话重试多少遍结果都一样，白等满预算。其余的记下来，交给
    带退避的重试。"""
    if _clear_readonly(p):
        try:
            fn(p)
        except OSError:
            pass
    if os.path.lexists(p):
        failed.append(p)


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
            shutil.rmtree(path, onexc=lambda fn, p, _exc: _on_left(fn, p, failed))
            if not os.path.lexists(path):
                return []            # 出错回调记过的也可能随后删掉了：以目录还在不在为准
            return failed or [path]
        if os.path.lexists(path):
            try:
                os.unlink(path)
            except OSError:
                if not _clear_readonly(path):
                    return [path]
                try:
                    os.unlink(path)
                except OSError:
                    return [path]
    return [path] if os.path.lexists(path) else []


def _remove_all_retry(paths, budget):
    """删一批路径（目录树或文件），没删干净的带退避一起重试到上界 budget（秒），返回最后
    仍没删掉的路径。预算是这一批共用的，每一遍先把整批各删一遍再等：不然先碰到的那个
    被占着的条目会把预算等满，排在它后面的连一次重试都轮不上。退避的做法同
    app_state.replace_retry。"""
    deadline = time.monotonic() + budget
    todo = [p for p in paths if os.path.lexists(p)]
    left, delay = [], _REMOVE_FIRST_WAIT
    while todo:
        left = []
        for p in todo:
            left += _remove_tree(p)
        todo = [p for p in todo if os.path.lexists(p)]      # 根还在的下一遍整棵重删
        if not todo or time.monotonic() + delay > deadline:
            break
        time.sleep(delay)
        delay = min(delay * 2, _REMOVE_MAX_WAIT)
    return [p for p in left if os.path.lexists(p)]


def _remove_tree_retry(path, budget):
    """删一棵树，没删干净就带退避重试到上界 budget（秒），返回最后仍没删掉的路径。
    删会话时进程树刚退，库文件、日志句柄常常还没被系统放掉，安全软件也正扫着——都是
    短期占用。只删一遍的话，带着令牌复制件和明文密钥的目录就留在工具目录里，再没有
    代码回来删它。"""
    return _remove_all_retry([path], budget)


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
    """清掉存储目录里这些会话号（含子代理子会话）的数据文件，返回没删掉的路径。
    先把会话号凑齐再动手：子会话号记在 agents 目录下那个会话的子目录里，目录一删
    就找不到了。全部条目共用一份重试预算。"""
    cli_root = os.path.join(tool_root(), "storage", "cli")
    paths = [p for sid in _owned_session_ids(cli_root, base_ids)
             for p in _session_data_paths(cli_root, sid)]
    left = _remove_all_retry(paths, budget)
    if left:
        _log.warning("ZCode 存储目录里这个会话的数据没删干净（文件被占着）：%d 处，在 %s 下",
                     len(left), cli_root)
    return left


def _retire_home(home):
    """告诉技能同步「这个 home 不再往里写」，返回登记上了没有——没登上调用方就不删这个会话
    目录。登记落在磁盘标记上，主进程的技能同步看得见；等不到跨进程的锁、标记写不上，那一边
    就看不见，这会儿删的话同步会把配置写回来，建出来的目录挡住删除，留下带着令牌复制件的
    半截目录。不删的记进待清清单，下次启动补扫再登记。"""
    try:
        from . import skills_repo
        skills_repo.retire_zcode_home(home)
    except Exception:
        _log.warning("会话私有 home 没能在技能同步那儿登记为正在删，它的会话目录这一回不删、留到下次启动"
                     "补扫（%s）", home, exc_info=True)
        return False
    return True


def _revive_home(home):
    """撤销登记：会话目录删干净了。撤销不成也没有后果，只是清单里多留一个键。"""
    try:
        from . import skills_repo
        skills_repo.revive_zcode_home(home)
    except Exception:
        pass


def remove_session_dir(sid, base_session_ids=(), budget=None):
    """删掉一个会话在 ZCode 根下留的东西，返回还有没有没删干净的（True = 有，已告警）。
    不抛。删会话时调——进程先收掉，文件才不被占。

      会话目录        会话库、带明文密钥的 provider 配置、私有 home
      存储目录的条目  按基座会话号归档的子代理输出、产物、执行记录、模型调用轨迹；
                      base_session_ids 是要清存储条目的全部会话号（当前那个、换代前的
                      历代、它们名下的附属会话），不给就只删会话目录

    私有 home 里可能有指向用户真实目录的链接：树里的链接只拆不进（见 _remove_tree）。
    先在技能同步那儿登记「不再往这个 home 里写」，登记不上时会话目录不删（见 _retire_home）。
    被占着的文件带退避重试（会话目录一份 budget 秒、存储条目合一份，不给用 app_state 的上界），
    重试后仍在的留着——会话目录里有密钥与令牌的复制件，一定告警；返回值让调用方知道这次没删干净。
    没删干净的记进待清清单，下一次启动补扫（sweep_pending）；删干净了销号。"""
    try:
        sdir = session_dir(sid)
    except ValueError:
        return False
    budget = _st.REPLACE_WAIT if budget is None else max(0.0, float(budget))
    ids = [b for b in (base_session_ids or []) if isinstance(b, str) and _BASE_ID_RE.fullmatch(b)]
    _pending_set(sid, ids)                 # 动工之前先记下：删到一半进程没了，补扫还找得回它
    left = _remove_session_tree(sdir, budget)
    left += _remove_session_data(ids, budget)
    if left:
        _pending_set(sid, ids, left)
        return True
    _pending_forget(sid)
    return False


def _remove_session_tree(sdir, budget):
    """删会话目录，返回没删掉的路径。先登记、后删：登记不上整个目录不动（home 之外的也
    不动——会话目录是一整个要消失的东西，留一半比留着更难认）。"""
    home = os.path.join(sdir, "home")
    if not os.path.lexists(sdir):
        _revive_home(home)              # 上次没删干净的残留已经不在了：登记一并撤掉
        return []
    if not _retire_home(home):
        return [sdir]
    left = _remove_tree_retry(sdir, budget)
    if left:
        _log.warning("会话的 ZCode 目录没删干净（文件被占着）：%s——%d 处没删掉，里面有"
                     "密钥与令牌的复制件，关掉占着它的程序后手动删", sdir, len(left))
    else:
        _revive_home(home)
    return left


# ---- 删不干净的补扫 ----
#
# 删会话没删干净的记在 ZCode 根下的这份清单里：{会话号: {"ids": [要清存储条目的会话号…],
# "left": [没删掉的路径…], "at": 毫秒}}。补扫只动两类：清单里记过的（档案里还有的不算——档案说它
# 活着，就不是待删的，见 release_pending），与清单之外认得出来的残骸（见 _stale_dirs——会话目录里
# 还有会话库、库里有会话行的是找回功能的对象，不碰）。
_REMOVE_PENDING = "remove_pending.json"
_SWEEP_TOTAL_WAIT = 30.0        # 一次补扫最多花这么久（秒）：每一条从这里头分
_DB_FILE = "db.sqlite"
_LOADED_AT = time.time()        # 这个模块装进进程的时刻：清单之外的残骸只认比它更早的


def _pending_load():
    """待清清单；读不了、写坏了当空的。"""
    try:
        with open(os.path.join(tool_root(), _REMOVE_PENDING), "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {}
    return {str(k): v for k, v in doc.items() if isinstance(v, dict)} if isinstance(doc, dict) else {}


def _pending_set(sid, ids, left=None):
    """记下「这个会话要删」（已有条目就更新），没删掉的路径一并记。写不成只告警：挡不住删除，
    只是少了补扫这一层。"""
    try:
        doc = _pending_load()
        rec = doc.get(sid) if isinstance(doc.get(sid), dict) else {}
        rec.update({"ids": [i for i in ids if isinstance(i, str)], "at": int(time.time() * 1000)})
        if left is not None:
            rec["left"] = [str(p) for p in left][:50]
        doc[sid] = rec
        _atomic_write_text(os.path.join(tool_root(), _REMOVE_PENDING),
                           json.dumps(doc, ensure_ascii=False, indent=2))
    except Exception:
        _log.warning("ZCode 的待清清单没写成，这个会话的残留下次启动不会被补扫 sid=%s", sid, exc_info=True)


def _pending_forget(sid):
    """删干净了：销掉这一条。"""
    try:
        doc = _pending_load()
        if doc.pop(sid, None) is not None:
            _atomic_write_text(os.path.join(tool_root(), _REMOVE_PENDING),
                               json.dumps(doc, ensure_ascii=False, indent=2))
    except Exception:
        pass


def pending_sessions():
    """待清清单里的会话号：用户删过、目录还没删干净的。找回列表不列它们。"""
    return [sid for sid in _pending_load() if _BASE_ID_RE.fullmatch(sid)]


def release_pending(sid):
    """这条会话又活着了——从库里找回来了，或者补扫的时候档案里还有它：待清清单里销号，撤销
    「正在删」的登记。找回与正在删不能同时成立：清单留着，下一次补扫会把它的会话库连目录删掉；
    登记留着，技能同步会一直跳过这个活会话的 home。不抛。"""
    _pending_forget(sid)
    try:
        _revive_home(os.path.join(session_dir(sid), "home"))
    except (ValueError, TypeError):
        pass


def _stale_dirs(known, virgin=None):
    """清单之外认得出来的残骸：不在 known（档案里与内存里的会话号）里、而且是这个进程装进来之前
    就留下的，没有会话库的是；有会话库的是找回功能的对象，不碰——除非 virgin 给了、它说这个库里
    一条会话行都没有（基座建会话时只发会话号，第一条消息到了才落行：没有行就是什么都没聊过，
    找不回任何东西，里面剩下的只是密钥与令牌的复制件）。virgin 是 zcode_store 的判据，由调用方
    传进来（这边不能导入它）。这个进程装进来之后才建的目录一概不碰（可能是正要起的新会话，库还
    没来得及建）。是链接的也不碰（_is_link：符号链接与目录联接都算），不进去、也不拆。"""
    root = os.path.join(tool_root(), "sessions")
    try:
        names = os.listdir(root)
    except OSError:
        return []
    out = []
    for name in names:
        sdir = os.path.join(root, name)
        try:
            if (name in known or not _BASE_ID_RE.fullmatch(name) or not os.path.isdir(sdir)
                    or _is_link(sdir) or os.stat(sdir).st_mtime >= _LOADED_AT):
                continue
            if os.path.lexists(os.path.join(sdir, _DB_FILE)) and not _says_virgin(virgin, name):
                continue
        except OSError:
            continue
        out.append(sdir)
    return out


def _says_virgin(virgin, name):
    """virgin 说这个会话目录里的库一条会话行都没有才回 True；没给判据、说不清、出了错都是 False
    ——说不清的不当残骸。"""
    if virgin is None:
        return False
    try:
        return virgin(name) is True
    except Exception:
        return False


def sweep_pending(known=(), total_wait=_SWEEP_TOTAL_WAIT, virgin=None):
    """补扫删会话留下的残留，返回 {"cleaned": [会话号…], "left": [会话号…]}——启动时调（后端
    把档案里与内存里的会话号当 known 传进来）。
      · 待清清单里的：known 里还有的销号、不动它的目录（档案说它活着——找回过，或者别的来路——
        就不是待删的；见 release_pending）；其余照清单重新删一遍（会话目录，加上它用过的会话号在
        存储目录里的条目），删干净了销号；
      · 清单之外的残骸（_stale_dirs）：删它的会话目录，没删干净的从此进清单。virgin 的含义见
        _stale_dirs。
    整次补扫共用 total_wait 秒：每一条从里面分，排在前头的没删干净不至于让后头的各等一份满额。"""
    end = time.monotonic() + max(0.0, float(total_wait))
    out = {"cleaned": [], "left": []}
    known = set(known or ())

    def _one(sid, ids):
        budget = max(0.0, min(_st.REPLACE_WAIT, end - time.monotonic()))
        if remove_session_dir(sid, ids, budget=budget):
            out["left"].append(sid)
        else:
            out["cleaned"].append(sid)
    pending = _pending_load()
    for sid, rec in pending.items():
        if not _BASE_ID_RE.fullmatch(sid):
            continue
        if sid in known:
            release_pending(sid)
            _log.info("待清清单里的会话 %s 在档案里还活着：不是待删的，销号、目录不动", sid)
            continue
        _one(sid, [i for i in (rec.get("ids") or []) if isinstance(i, str)])
    for sdir in _stale_dirs(known, virgin):
        sid = os.path.basename(sdir)
        if sid in pending:
            continue        # 步①已按清单处理过（删不掉时还在清单里、登录的会话号也在）——这一步不再以空清单重删，免得把会话号抹掉
        _one(sid, [])
    if out["left"]:
        _log.warning("ZCode 那头还有 %d 个会话的数据没删干净（文件被占着），下次启动再试：%s",
                     len(out["left"]), "、".join(out["left"][:20]))
    return out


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
