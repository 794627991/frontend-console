# -*- coding: utf-8 -*-
"""AI 供应商模板：选供应商、粘贴密钥，其余全部自动配好。

用户令（2026-12-05）：「AI 的 api，一定要尽可能少让用户配置，最好是只配置一个方案，
比如 deepseek，然后填入 apikey，剩下的模型配置都给用户配置好……一定要仔细看看
zcode 怎么做的！开箱即用！」

ZCode 的做法（它的内置表 resources/config/provider/zcode-builtin.json）：每个供应商
一个模板——接口地址、密钥管理页、这家能用的模型清单；用户选一个、粘贴密钥就完事，
哪个模型顶哪个档位由模板决定。本模块照此，只做三件事：

  · PROVIDERS  内置模板表。Claude Code 只认 Anthropic Messages 协议，所以只收提供
               Anthropic 兼容端点的国内供应商；地址、密钥页、模型清单取自 ZCode 内置表
               （revision 47），上下文窗口与识图能力按它给各模型标的
  · plan_env   档位映射规则：旗舰模型顶 主模型 / Opus，中档顶 Sonnet，轻快模型顶
               Haiku / Flash / Fable / 子代理（档位是别名，见 claude_default._MODEL_SLOTS）；
               上下文窗口按主模型。写出来就是一份完整的 env
  · 连接       先拿密钥对主模型发一条最小的消息请求，不通就不写（错误翻译成人话）；
               通了才整份配好——settings.json 的 env、识图端点与密钥、存成一个方案
               并激活。切换本身复用 claude_default 的方案切换（代理联动、会话续命
               都在里面），不另写一套

可裁剪域那一条不在本模块：它属于可裁剪的域，由那个域的 gateway 模块经能力表提供
（对外发行版没有那个域，表里就没有它）。本模块不 import claude_default（那会成环）
——路由由 register() 挂到它的蓝图上，用到的东西都从传进来的模块对象上取。
"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

# 模板字段：
#   id / name        标识与显示名（方案名就用显示名：同一家重复连接 = 更新密钥）
#   base_url         Anthropic 兼容端点（Claude Code 自己在后面拼 /v1/messages）
#   key_url          密钥管理页（界面上「获取密钥」指过去）
#   flagship / mid / fast / sub   旗舰 / 中档 / 轻快 / 子代理 四个档各用哪个模型；
#                   mid、sub 缺省分别落到 flagship、fast
#   vision           识图用哪个模型（空 = 这家不给识图配置）
#   ctx              主模型的上下文窗口（tokens）
#   models           这家每个模型的 (模型名, 上下文窗口, 是否识图)——ZCode 给各模型
#                   标的属性；False 是它明确标了不支持。方案的模型表缺省从这里来
#                   （launch_cfg.profile_models），用户可以按模型改
#   recommend        界面上的推荐标记；note 是一句话介绍
# 窗口与识图：ZCode 给各模型标的属性——1M 是它的缺省值；kimi-k2.7-code 与
# step-3.7-flash 是 262144，所以阶跃的子代理档不用轻快模型（子代理的上下文长短不可控）。
# 1M 一律写十进制 1000000：ZCode 把 Kimi 的 1M 标成 1048576（二进制 1M）、豆包的标成
# 1024000（1000×1024），这里不照抄——Claude Code 认的窗口上限是 1000000
# （model_table.CLI_WINDOW_MAX），再大它也不按那个数运行，Kimi 方案的会话还因 --agents
# 里的子代理窗口超限起不来（2026-12-06 真机实锤）。
PROVIDERS = (
    {"id": "deepseek", "name": "DeepSeek", "recommend": True,
     "base_url": "https://api.deepseek.com/anthropic",
     "key_url": "https://platform.deepseek.com/api_keys",
     "flagship": "deepseek-v4-pro", "mid": "", "fast": "deepseek-flash",
     "vision": "deepseek-flash", "ctx": 1000000,
     "models": (("deepseek-v4-pro", 1000000, False), ("deepseek-flash", 1000000, True)),
     "note": "注册即送额度、价格便宜——第一次用推荐选它"},

    {"id": "bigmodel", "name": "智谱 BigModel",
     "base_url": "https://open.bigmodel.cn/api/anthropic",
     "key_url": "https://bigmodel.cn/coding-plan/personal/overview",
     "flagship": "GLM-5.4", "mid": "GLM-5.3", "fast": "GLM-5.3-Flash",
     "vision": "GLM-5.3-Flash", "ctx": 1000000,
     "models": (("GLM-5.4", 1000000, True), ("GLM-5.3", 1000000, True),
                ("GLM-5.3-Flash", 1000000, True)),
     "note": "GLM 系列；有 Coding Plan 套餐（按量付费的密钥在 bigmodel.cn 的 API Keys 页）"},

    {"id": "kimi", "name": "Kimi",
     "base_url": "https://api.moonshot.cn/anthropic",
     "key_url": "https://platform.kimi.com/console/api-keys",
     "flagship": "kimi-k3.1-pro", "mid": "kimi-k3", "fast": "kimi-k2.7-code", "sub": "kimi-k3",
     "vision": "kimi-k2.7-code", "ctx": 1000000,
     # ZCode 内置表把 k3 / k3-256k / kimi-k2.7-code-highspeed 标为停用，不列
     "models": (("kimi-k3.1-pro", 1000000, True), ("kimi-k3.1-pro-highspeed", 1000000, True),
                ("kimi-k3", 1000000, True), ("kimi-k2.7-code", 262144, True),
                ("kimi-k2.6", 262144, True)),
     "note": "月之暗面 Moonshot 的 Kimi 系列，长上下文"},

    {"id": "minimax", "name": "MiniMax",
     "base_url": "https://api.minimaxi.com/anthropic",
     "key_url": "https://platform.minimaxi.com/console/access?tab=api-keys",
     "flagship": "MiniMax-M3.1-Flash", "mid": "MiniMax-M3.1-Flash", "fast": "MiniMax-M3.1-Flash",
     "vision": "MiniMax-M3.1-Flash", "ctx": 1000000,
     "models": (("MiniMax-M3.1-Flash", 1000000, True),
                ("MiniMax-M3.1-Flash-Preview", 1000000, True)),
     "note": "MiniMax M 系列"},

    {"id": "qwen", "name": "阿里云百炼",
     "base_url": "https://dashscope.aliyuncs.com/apps/anthropic",
     "key_url": "https://bailian.console.aliyun.com/cn-beijing?tab=model",
     "flagship": "qwen3.8-max", "mid": "qwen3.8-max", "fast": "qwen3.8-flash",
     "vision": "qwen3.8-flash", "ctx": 1000000,
     "models": (("qwen3.8-max", 1000000, True), ("qwen3.8-flash", 1000000, True)),
     "note": "通义千问 Qwen 系列；阿里云账号通用"},

    {"id": "volcengine", "name": "火山方舟",
     "base_url": "https://ark.cn-beijing.volces.com/api/compatible",
     "key_url": "https://ark.volcengine.com/region:cn-beijing/apikey",
     "flagship": "doubao-seed-2-1-pro-260915", "mid": "doubao-seed-2-1-pro-260915",
     "fast": "doubao-seed-2-1-lite-260915", "vision": "doubao-seed-2-1-lite-260915",
     "ctx": 1000000,
     "models": (("doubao-seed-2-1-pro-260915", 1000000, True),
                ("doubao-seed-2-1-lite-260915", 1000000, True),
                ("doubao-seed-evolving", 1000000, True),
                ("doubao-seed-2-1-turbo-260628", 256000, True)),
     "note": "字节跳动的豆包 Seed 系列（按量付费的 API Key）"},

    {"id": "stepfun", "name": "阶跃星辰",
     "base_url": "https://api.stepfun.com",
     "key_url": "https://platform.stepfun.com/interface-key",
     "flagship": "step-5-preview", "mid": "step-5-preview", "fast": "step-3.7-flash",
     "sub": "step-5-preview", "vision": "step-3.7-flash", "ctx": 1000000,
     "models": (("step-5-preview", 1000000, True), ("step-3.7-flash", 262144, True)),
     "note": "Step 系列（按量付费的 API Key）"},

    {"id": "mimo", "name": "小米 MiMo",
     "base_url": "https://api.xiaomimimo.com/anthropic",
     "key_url": "https://platform.xiaomimimo.com/",
     "flagship": "mimo-v2.6-pro", "mid": "mimo-v2.6-pro", "fast": "mimo-v2.6-flash",
     "vision": "mimo-v2.6-flash", "ctx": 1000000,
     "models": (("mimo-v2.6-pro", 1000000, True), ("mimo-v2.6-flash", 1000000, True),
                ("mimo-v2.5", 1000000, True), ("mimo-v2.5-pro", 1000000, False)),
     "note": "小米 MiMo 系列"},
)

VERIFY_TIMEOUT = 25.0          # 一条最小请求的上限：境内部署的接口正常一两秒就回


def _company(cd):
    """可裁剪域那一条（gateway 模块提供；那个域不在就是 None）。"""
    gw = cd._gateway()
    p = getattr(gw, "PROVIDER", None) if gw else None
    if not p:
        return None
    t = dict(p)
    t["base_url"] = gw.BASE_URL
    return t


def all_providers(cd=None):
    """整张表：可裁剪域那一条（有就排第一）+ 内置的。每次给新对象，调用方随便改。"""
    out = []
    if cd is not None:
        c = _company(cd)
        if c:
            out.append(c)
    out.extend(dict(t) for t in PROVIDERS)
    return out


def default_id(cd=None):
    """界面上默认选中哪一个：有那一条就是它（零成本），否则推荐的那一家。"""
    for t in all_providers(cd):
        if t.get("recommend"):
            return t["id"]
    return PROVIDERS[0]["id"]


def _same_vendor(prof, t):
    """方案 prof 是不是模板 t 这一家建的（向导建的方案带着 provider = 模板 id）。

    模板改过 id 的（模板里的 was）按旧 id 建的一样算：存量方案表里记的还是旧的。"""
    pid = str((prof or {}).get("provider") or "").strip()
    return bool(pid) and (pid == t["id"] or pid in (t.get("was") or ()))


def find(pid, cd=None):
    pid = str(pid or "").strip()
    for t in all_providers(cd):
        if t["id"] == pid or pid in (t.get("was") or ()):
            return t
    return None


def models_of(t):
    """这家用到的模型（去重，保持先后）。"""
    out = []
    for m in (t.get("flagship"), t.get("mid"), t.get("fast"), t.get("sub"), t.get("vision")):
        m = str(m or "").strip()
        if m and m not in out:
            out.append(m)
    return out or [str(t.get("flagship") or "")]


def plan_env(t, key, slots=None):
    """按模板生成一份完整的 env（claude_default._MODEL_SLOTS 的七个档位 + 端点 + 密钥 +
    上下文窗口）。slots 由调用方传入（档位表归 claude_default 管，这里不 import 它）。
    每个档位都给值：写入是「只改给出的键」，上一家残留的档位键不清掉会打到不存在的模型。"""
    slots = slots or _SLOTS_FALLBACK
    flagship = str(t.get("flagship") or "").strip()
    mid = str(t.get("mid") or "").strip() or flagship
    fast = str(t.get("fast") or "").strip() or flagship
    sub = str(t.get("sub") or "").strip() or fast
    # haiku 默认跟 fast（内置模板全都这样）；模板可以单独给 "haiku" 覆盖——给了识图模型的模板
    # 小任务档用识图模型 Lanz-Medium-V，与它那份 gateway.MODELS 的映射逐键一致
    # （两条路配出来不能打架，测试钉着）。
    haiku = str(t.get("haiku") or "").strip() or fast
    by = {"main": flagship, "opus": flagship, "sonnet": mid, "haiku": haiku,
          "fable": fast, "flash": fast, "subagent": sub}
    env = {"ANTHROPIC_AUTH_TOKEN": str(key).strip(),
           # 另一把凭据键写空串：用户以前手放过 ANTHROPIC_API_KEY 的话不清掉，走全局
           # settings 的终端 claude / 机器人会同时带两种鉴权头（与 launch_cfg.launch_env
           # 给覆盖文件的双写同一个口径）
           "ANTHROPIC_API_KEY": "",
           "ANTHROPIC_BASE_URL": str(t.get("base_url") or "").strip()}
    for slot, k, nk in slots:
        if slot in by:
            env[k] = by[slot]
            if nk:
                env[nk] = by[slot]           # _NAME 是显示名：不带 [1M] 这类窗口后缀
    ctx = int(t.get("ctx") or 0)
    if ctx > 0:
        env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(ctx)
        env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(ctx)
        env["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"] = "90"
    return env


# 调用方没给档位表时的兜底（与 claude_default._MODEL_SLOTS 同形）
_SLOTS_FALLBACK = (
    ("main", "ANTHROPIC_MODEL", None),
    ("opus", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL_NAME"),
    ("sonnet", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL_NAME"),
    ("haiku", "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL_NAME"),
    ("fable", "ANTHROPIC_DEFAULT_FABLE_MODEL", "ANTHROPIC_DEFAULT_FABLE_MODEL_NAME"),
    ("flash", "ANTHROPIC_DEFAULT_FLASH_MODEL", "ANTHROPIC_DEFAULT_FLASH_MODEL_NAME"),
    ("subagent", "CLAUDE_CODE_SUBAGENT_MODEL", None),
)


# ---------------------------------------------------------------- 验证密钥

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随重定向：3xx 一律当错误交给调用方。标准库的 urlopen 跟随重定向时只剔掉
    content-* 头，Authorization 原样发往跳转目标——拿着密钥去别的主机不可以。"""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)

# **验证与列模型的请求必须自称 Claude 客户端**（2026-12-07 用户实锤：内网网关粘贴
# 正确密钥仍报「密钥不对或没有权限」）。内网 lanz 网关按 UA 白名单放行 Anthropic
# 协议——`Python-urllib/*` 一律 403 `Anthropic protocol is restricted to Claude
# clients`（vision_mcp / skills_repo / routes.py 三处早已是这个口径，本模块漏了）。
# verify() 把所有 403 归成 bad_key，于是正确密钥被报成错密钥，用户无从判断。
# 同一个 UA 发给外部供应商也无害：Anthropic 兼容端点不按 UA 鉴权。
_API_UA = "claude-cli/2.0.0 (external, cli)"


def _open(req, timeout):
    """本模块唯一发请求的口（测试把它整体换成替身）。

    UA 在这里统一补：调用方都没设 `User-Agent` 时 urllib 会填 `Python-urllib/x`，
    而该网关只放行 claude-cli。调用方自己设了的（目前没有）不覆盖。"""
    if not req.has_header("User-agent"):
        req.add_header("User-Agent", _API_UA)
    return _OPENER.open(req, timeout=timeout)


def _is_message_reply(raw):
    """200 的响应体得是模型应答：Anthropic Messages 的 message 对象（兼容端点至少带
    非空的 content 或 choices）。登录页、{"error": …} 都不算；只带空键的 200 错误页
    （{"choices": null}、{"content": []}）也不算——判键不判值的话它们能混过验证，
    错密钥照样落盘（对抗审计 2026-12-06）。"""
    try:
        j = json.loads((raw or b"").decode("utf-8", "replace") or "{}")
    except Exception:
        return False
    if not isinstance(j, dict) or j.get("error") or j.get("type") == "error":
        return False
    # type=message 的照常放行：合法应答的 content 可以是空数组（输出被 max_tokens 截在
    # 开头），它已经有 type 把关
    return j.get("type") == "message" or bool(j.get("content")) or bool(j.get("choices"))


def _snip(raw, n=60):
    """响应体开头的一小段（给人看「返回的是什么」，不回显整页）。"""
    s = re.sub(r"\s+", " ", (raw or b"").decode("utf-8", "replace")).strip()
    return (s[:n] + "…") if len(s) > n else s


def verify(base_url, key, model, timeout=VERIFY_TIMEOUT):
    """拿密钥对模型发一条最小的消息请求（一个字、最多 16 个输出 token）。
    返回 (ok, why, detail, status)；why：
      ok / bad_key（401、403）/ no_quota（402）/ no_model（404）/ rate_limited（429）/
      server（5xx）/ redirect（3xx，不跟随）/ not_api（200 但不是模型应答）/
      rejected（其余 4xx）/ unreachable（连不上、超时）

    通不通不只看状态码：200 也要是模型应答。只认状态码的话，200 的登录页、200 的
    {"error": …} 都算通过——错密钥照样落盘（对抗评审 2026-12-06 实锤）。
    3xx 不跟随：密钥不发往别的主机。"""
    url = str(base_url or "").rstrip("/") + "/v1/messages"
    body = json.dumps({"model": model, "max_tokens": 16,
                       "messages": [{"role": "user", "content": "ping"}]}).encode("utf-8")
    headers = {"Content-Type": "application/json", "anthropic-version": "2023-06-01",
               "Authorization": "Bearer " + str(key).strip()}
    try:
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with _open(req, timeout=timeout) as r:
            raw = r.read(262144)
            status = int(getattr(r, "status", 0) or getattr(r, "code", 0) or 200)
    except urllib.error.HTTPError as e:
        code = int(e.code)
        try:
            eraw = e.read(8192).decode("utf-8", "replace")
        except Exception:
            eraw = ""
        if 300 <= code < 400:
            return False, "redirect", "HTTP %d" % code, code
        detail = _err_text(eraw) or ("HTTP %d" % code)
        why = ("bad_key" if code in (401, 403) else
               "no_quota" if code == 402 else
               "no_model" if code == 404 else
               "rate_limited" if code == 429 else
               "server" if code >= 500 else "rejected")
        return False, why, detail, code
    except Exception as e:                      # URLError / 超时 / 连接被重置
        return False, "unreachable", _short(str(e) or type(e).__name__), 0
    if not _is_message_reply(raw):
        return False, "not_api", _snip(raw), status
    return True, "ok", "", status


def _err_text(raw):
    """从错误响应里摘一句人能看懂的话（Anthropic 的 error.message，或 OpenAI 形态的
    message，或原样一小段）。"""
    try:
        j = json.loads(raw or "{}")
    except Exception:
        return _short(raw)
    if isinstance(j, dict):
        err = j.get("error")
        if isinstance(err, dict) and err.get("message"):
            return _short(str(err["message"]))
        if isinstance(err, str) and err:
            return _short(err)
        if j.get("message"):
            return _short(str(j["message"]))
    return ""


def _short(s, n=160):
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n] + "…"


def list_models(base_url, key, timeout=6.0, budget=15.0):
    """这把密钥能用的模型清单（GET {base}/v1/models，两种鉴权头都试）。拿不到返回 None
    ——只是连接后的核对，不拿它当门槛：有的家这个接口不开放，或清单里的名字与可调用的
    名字不是一个写法。

    它在配置落盘**之后**才跑，是连接接口里唯一还要让用户等的一段：每个请求最多
    timeout 秒、整次合计不超过 budget 秒（四种组合各等 8 秒就是半分钟，按钮一直转、
    提示还写「正在验证密钥」）。"""
    base = str(base_url or "").strip().rstrip("/")
    if not base or not key:
        return None
    cands = [] if re.search(r"/v\d+$", base) else [base + "/v1"]
    cands.append(base)
    auths = ({"Authorization": "Bearer " + str(key).strip()},
             {"x-api-key": str(key).strip(), "anthropic-version": "2023-06-01"})
    deadline = time.monotonic() + budget
    for stem in cands:
        for h in auths:
            left = deadline - time.monotonic()
            if left <= 0.2:
                return None
            try:
                req = urllib.request.Request(stem + "/models", headers=h)
                with _open(req, timeout=min(timeout, left)) as r:
                    j = json.loads(r.read(262144).decode("utf-8", "replace") or "{}")
            except Exception:
                continue
            items = j.get("data") if isinstance(j, dict) and isinstance(j.get("data"), list) else \
                (j.get("models") if isinstance(j, dict) else None)
            ids = []
            for m in items or []:
                mid = str(m.get("id") or m.get("name") or "").strip() if isinstance(m, dict) else \
                    (str(m).strip() if isinstance(m, str) else "")
                if mid:
                    ids.append(mid)
            if ids:
                return ids
    return None


def explain(why, t, detail=""):
    """把验证结论说成小白能照着做的一句话。"""
    name = t.get("name") or t.get("id") or "这家供应商"
    key_url = t.get("key_url") or ""
    host = urllib.parse.urlparse(str(t.get("base_url") or "")).netloc or t.get("base_url") or ""
    if why == "bad_key":
        return "密钥不对或没有权限：请到 %s 重新复制一遍（不要带空格和引号）" % (
            key_url or (" %s 的控制台" % name))
    if why == "no_quota":
        return "%s 那边说余额或额度不足：请到它的控制台看一下" % name
    if why == "no_model":
        return "%s 说没有「%s」这个模型：可能要先在它的控制台开通，或这把密钥属于另一种套餐" % (
            name, t.get("flagship") or "")
    if why == "rate_limited":
        return "请求太频繁，被限流了：稍等一会儿再点一次"
    if why == "server":
        return "%s 的服务暂时出错（%s）：稍后再试" % (name, detail)
    if why == "unreachable":
        return "连不上 %s：请检查网络后重试（%s）" % (host, detail)
    if why == "redirect":
        return "%s 的接口地址被重定向到了别处（%s），没有继续：请确认接口地址" % (name, detail)
    if why == "not_api":
        return ("%s 的接口返回的不是模型应答（%s）：多半是接口地址不对，或网络被门户 / 代理拦住了"
                % (name, detail))
    if why == "rejected":
        return "%s 拒绝了这条测试请求（%s）" % (name, detail)
    return detail or why


# ---------------------------------------------------------------- 路由

def _current_base_url(cd, env):
    """当前配置实际在用的端点（用来标「当前是哪家」）。代理模式下 settings.json 里写的
    是本机代理入口，真实上游在代理的直连记忆里——只比 settings 的话，明明用着某一家，
    向导卡却显示「已配置（不是下面这些服务商）」。"""
    cur = str(env.get("ANTHROPIC_BASE_URL") or "").strip()
    try:
        proxy = cd._proxy_mod()
        if cur and proxy._is_own_proxy_url(cur):
            cur = str(proxy.saved_direct_url() or "").strip()
    except Exception:
        pass
    return cur.rstrip("/")


def _public(t, cur_base):
    """给界面的一条模板（不含密钥）；current = 当前配置用的就是这家。"""
    cur = str(cur_base or "").rstrip("/")
    return {"id": t["id"], "name": t["name"], "base_url": t["base_url"],
            "key_url": t.get("key_url") or "", "models": models_of(t),
            "flagship": t.get("flagship") or "", "fast": t.get("fast") or "",
            "vision": t.get("vision") or "", "ctx": int(t.get("ctx") or 0),
            "note": t.get("note") or "", "recommend": bool(t.get("recommend")),
            "current": bool(cur) and cur == str(t["base_url"]).rstrip("/")}


def _free_name(base, profiles):
    """「名字（2）」「名字（3）」……第一个没被占用的。"""
    n = 2
    while any(p.get("name") == "%s（%d）" % (base, n) for p in profiles):
        n += 1
    return "%s（%d）" % (base, n)


def _same_origin(a, b):
    """两个地址是不是同一台服务器（协议 + 主机 + 端口，不分大小写）。"""
    try:
        pa, pb = urllib.parse.urlparse(str(a or "")), urllib.parse.urlparse(str(b or ""))
    except Exception:
        return False
    return bool(pa.netloc) and (pa.scheme.lower(), pa.netloc.lower()) == (pb.scheme.lower(), pb.netloc.lower())


def _vision_section(cd, t):
    """向导方案携带的识图配置；None = 不带节（切换时按「本方案从没配过识图」清残留、
    回落 settings 同源 + 默认模型）。

    模板给了识图模型：模型用它，端点与密钥**留空**——识图与主会话同源（vision_mcp._endpoints：
    配置留空就去读 settings.json 的 ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN）。早前把
    端点和密钥也抄一份进 config.json：密钥多落一处，换家时上一家的识图配置还会被带走
    （对抗评审 2026-12-06）。开关沿用用户现值——他在识图面板里关掉的，不替他打开；
    从没配过识图的（新用户）默认开：连上就能识图。

    keep_vision：网关上哪个模型能识图由用户在识图面板定，模板不替他改——
    现配置的端点就是网关（或留空、同源）时原样带走；指向别家（外部供应商）就不带：
    带了等于切到网关之后，图片还带着外部密钥发往外部。

    **用户已经配过、且端点指向本网关时，用户那份优先**（2026-12-07 用户令）：
    模板给的识图模型只是个缺省；用户改过（如把识图模型换成别的一个、开了开关）就
    照用户的来。keep_vision 的模板 vision 只用于「用户从没配过」时的起步。
    **用户那份指向别家（外部供应商）时不带节**——带了等于切到网关之后，图片还带着
    外部密钥发往外部（对抗评审 2026-12-06 复现）。"""
    prev = cd._harness_vision_user_read()
    prev_same = prev is not None and (not prev.get("base_url")
                                      or _same_origin(prev["base_url"], t.get("base_url")))
    if t.get("vision"):
        if t.get("keep_vision"):
            # 用户配过的、同源的：原样带走（他的模型与开关优先）
            return prev if prev_same else (
                None if prev is not None else
                {"enabled": True, "model": str(t["vision"]), "mcp_prompt": "",
                 "base_url": "", "api_key": ""})
        return {"enabled": True if prev is None else bool(prev.get("enabled")),
                "model": str(t["vision"]),
                "mcp_prompt": (prev or {}).get("mcp_prompt", ""),
                "base_url": "", "api_key": ""}
    if t.get("keep_vision") and prev is not None:
        return prev if prev_same else None
    return None


def _write_mm_user(t):
    """把模板给各模型标的识图结论写进人工判定表（config.json 的 harness_vision.mm_user
    ——判定链最高优先级，全局按模型名）。不写的话运行时只能靠起进程探测或名字正则，
    GLM-5.3-Flash 这类名字里没有 vl 的识图模型会被判成不识图。keep_vision 的那一家
    （keep_vision 那家）不写：那上面哪个模型能识图由用户在识图面板定。写失败静默（识图仍有
    探测兜底，不该让连接失败）。"""
    if t.get("keep_vision"):
        return
    ms = t.get("models")
    if not isinstance(ms, (list, tuple)):
        return
    try:
        from . import vision as _v

        def _merge(cur):
            # cur 是锁内现读的整表：只改模板点名的这些模型名，别的写方刚标的不碰
            for m in ms:
                try:
                    mid, vision = str(m[0]).strip().lower(), m[2]
                except (TypeError, IndexError):
                    continue
                if mid and vision is not None:
                    cur[mid] = bool(vision)
        _v._vision_update("mm_user", _merge)
    except Exception:
        pass


def register(bp, cd):
    """把两条路由挂到 claude_default 的蓝图上（cd = claude_default 模块对象）。"""

    @bp.route("/api/claude/providers")
    def ai_providers_get():
        """供应商模板表 + 当前配没配好。只读，不探网。"""
        cur = cd._read_settings()
        env = cur.get("env", {}) if isinstance(cur.get("env"), dict) else {}
        base = _current_base_url(cd, env)
        items = [_public(t, base) for t in all_providers(cd)]
        return cd.jsonify({
            "ok": True, "providers": items, "default": default_id(cd),
            # 两种鉴权环境变量都算配过：只认 AUTH_TOKEN 的话，用 ANTHROPIC_API_KEY 的
            # 用户每个页面会话都被提醒「还没连接 AI」
            "configured": bool(str(env.get("ANTHROPIC_AUTH_TOKEN")
                                   or env.get("ANTHROPIC_API_KEY") or "").strip()),
            "active": cd.active_scheme_name(),
        })

    @bp.route("/api/claude/providers/connect", methods=["POST"])
    def ai_provider_connect():
        """选供应商 + 粘贴密钥 → 验证 → 整份配好并激活。body: {id, key, verify?}
        verify 缺省为真（发一条最小请求）；false = 不验证直接写——这是「验证不过一个字
        不写」唯一的例外，只给用户在网络一时不通时自己点（界面上的「跳过验证」），
        回答里带 verified=false 如实说明这次没验证。"""
        data = cd.request.get_json(force=True, silent=True) or {}
        t = find(data.get("id"), cd)
        if not t:
            return cd.jsonify({"ok": False, "err": "没有这家供应商，请刷新页面后重选"}), 404
        key = str(data.get("key") or "").strip()
        if not key:
            return cd.jsonify({"ok": False, "err": "请先粘贴 API 密钥"}), 400
        if data.get("verify", True):
            ok, why, detail, _code = verify(t["base_url"], key, t.get("flagship"))
            if not ok:
                return cd.jsonify({"ok": False, "why": why, "detail": detail,
                                   "err": explain(why, t, detail)})
        name = t["name"]
        verified = bool(data.get("verify", True))
        proxy = cd._proxy_mod()
        if proxy.profile_switch_in_flight():
            return cd.jsonify({"ok": False,
                               "err": "上一个方案仍在切换中（后台同步代理上游），请稍候几秒再试"}), 409
        with proxy.switch_lock():
            # 读不出来就别写：往「空配置」里写几个键再落盘 = 把 settings.json 换成只剩
            # 这些键的空壳（与 claude_api_config_set 是同一条铁律）
            try:
                cur = cd._load_json_for_update(cd._settings_path(), "~/.claude/settings.json")
            except cd._CfgUnreadable as e:
                return cd.jsonify({"ok": False, "err": str(e)})
            # 方案表同样是读-改-写：读不出来（半截、被占用、结构不对）就别写——往「空表」
            # 里加一条再落盘 = 用户手动存的方案全没了，而这个文件没有备份（对抗评审
            # 2026-12-06：早前这里用的宽松读把「读不出」当成「空表」）
            try:
                d = cd._load_profiles_for_update()
            except cd._CfgUnreadable as e:
                return cd.jsonify({"ok": False, "err": str(e)})
            env = cur.setdefault("env", {})
            if not isinstance(env, dict):
                env = cur["env"] = {}
            env.update(plan_env(t, key, cd._MODEL_SLOTS))
            # 三角色不带节：切换时走「本方案从没配过三角色」那条——清掉上一家残留的
            # 显式模型档，各档回落联动本方案的 Opus / Sonnet / Haiku 档。
            # provider：这一条是向导建的。同一家重复连接 = 更新它（密钥换了）。
            # 找它按 provider 认、不按名字：用户可能给它改过名（方案改名），按名字找
            # 认不出的话，重连会多出一条、改过名的那条成孤儿。名字被用户手动存的方案
            # 占着、这家又没建过时不覆盖——「DeepSeek」「Kimi」正是人最爱起的名字
            prof = {"name": name, "settings": cur, "provider": t["id"]}
            vs = _vision_section(cd, t)
            if vs is not None:
                prof["harness_vision"] = vs
            renamed = ""
            own = next((p for p in d["profiles"] if _same_vendor(p, t)), None)
            if own is not None:
                # 名字、模型表与默认模型、角色定义、路由标签是用户在这个方案上做过的配置：
                # 换把密钥重新连接不该把它们重置。标签尤其——运行中的会话入口地址里带着
                # 它（claude_default._freeze_route_tags），换了又是改名之前那个老毛病
                for k in ("name", "models", "default_model", "harness_roles", "route_tag"):
                    if k in own:
                        prof[k] = own[k]
                name = str(prof["name"])
                # 模板名被手动存的方案占着、自己这一条用的是另起的名字：照旧说一声
                if name != t["name"] and any(p.get("name") == t["name"] for p in d["profiles"]):
                    renamed = name
            else:
                mine = next((p for p in d["profiles"] if p.get("name") == name), None)
                if mine is not None:
                    # 没有旧的可接着用：新起一个不重名的
                    name = _free_name(name, d["profiles"])
                    renamed, prof["name"] = name, name
            for i, p in enumerate(d["profiles"]):
                if p.get("name") == name:
                    d["profiles"][i] = prof
                    break
            else:
                d["profiles"].append(prof)
            try:
                err, warn, applied = cd._apply_profile_locked(d, prof, name)
            except Exception as e:
                # 写到一半出错（settings 已换、方案表没记上……）：给一句结构化的说明，不是
                # 一个 500 页面。切换事务的收尾在 _apply_profile_locked 里，这里只如实报告
                return cd.jsonify({"ok": False,
                                   "err": "配置写到一半出了问题（%s: %s）——请到下方高级设置里"
                                          "核对当前配置，或重新连接一次" % (type(e).__name__, e)}), 500
        if err:
            return cd.jsonify({"ok": False, "err": err})
        if applied:
            cd._last_applied_profile["name"] = name
            _write_mm_user(t)
        notice = ("已有同名的手动方案，没有动它；这次的配置存成了「%s」" % renamed) if renamed else ""
        if verified:
            # 连上了再核一遍模型清单：清单里一个模板模型都没有时不拦（这个接口不一定准），
            # 只提醒——真不对的话新会话会报「模型不存在」，到高级设置里改。
            # 选了不验证（网络一时不通）就一并跳过：那一下不该再探网
            try:
                ids = list_models(t["base_url"], key)
            except Exception:
                ids = None
            if ids is not None:
                low = {str(x).strip().lower() for x in ids}
                if not [m for m in models_of(t) if m.lower() in low]:
                    tip = ("这把密钥的模型清单里没有 %s——连接后如果新会话提示模型不存在，"
                           "请到供应商控制台确认已开通它" % "、".join(models_of(t)[:3]))
                    notice = (notice + "。" + tip) if notice else tip
        out = {"ok": True, "name": name, "verified": verified, "warning": warn or None,
               "models": models_of(t), "base_url": t["base_url"]}
        if notice:
            out["notice"] = notice
        return cd.jsonify(out)
