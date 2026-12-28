# -*- coding: utf-8 -*-
"""harness.model_table —— 方案模型表的纯函数（多方案并存，用户令）。

一个方案 = 一家供应商（端点、密钥、档位映射）加它自己的模型表。这里只管「模型表
怎么来、每个模型有什么属性」：派生（profile_models / default_model）、取窗口
（model_window）、校验与规整（catalog_entry / clean_models）、模型名与方案标签的
规整（bare / same_model / tag_of）。全部以方案记录 prof 为入参——不读方案表、不查
方案排在哪。

为什么单独一个模块：方案表的存储（claude_default）与方案查找 / 会话启动配置
（launch_cfg）都要用这些函数。claude_default 顶层 import 本模块，launch_cfg 顶层
import 本模块、再在函数内 import claude_default 读方案表——两边之间只有那一条延迟
边。别让 claude_default 去 import launch_cfg：那是环（tests/test_module_graph.py
钉着后端不许新引入环）。

对外两个入口：claude_default 直接用本模块；会话 / 路由沿用
launch_cfg（它原样转发这里的名字），不各自来认底座。"""
import hashlib
import math
import re
from urllib.parse import urlsplit

from src.core import capability as _cap

# 档位键：claude_default._MODEL_SLOTS 的 env 键（这边不 import 它，同值各写一份——
# tests/test_launch_cfg.py 钉着两处一致）
SLOT_KEYS = ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL",
             "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
             "ANTHROPIC_DEFAULT_FABLE_MODEL", "ANTHROPIC_DEFAULT_FLASH_MODEL",
             "CLAUDE_CODE_SUBAGENT_MODEL")
WINDOW_KEYS = ("CLAUDE_CODE_MAX_CONTEXT_TOKENS", "CLAUDE_CODE_AUTO_COMPACT_WINDOW")
# Claude Code 认的窗口上限，也是它自己说的「1M」：十进制 1000000（本机 CLI 的代码里，
# --agents 配置的校验写成 autoCompactWindow … .max(它)，环境变量窗口超过它时告警并
# 按它处理）。两处超限的后果不一样：--agents 里超过它，整份配置被拒（Invalid --agents
# configuration: … Too big），进程启动即退、会话起不来（多方案真机测试实锤：
# Kimi 方案的窗口表里是 1048576）；环境变量超过它只是告警，实际按上限运行。所以模型表
# 的窗口一律不超过它——模板表不写比它大的值，存量的、手填的在出口（profile_models /
# model_window）钳住：压缩线、预警线、下发的窗口键才和 CLI 实际采用的窗口是同一个数
CLI_WINDOW_MAX = 1000000
WINDOW_1M = CLI_WINDOW_MAX     # 模型名 [1m] 后缀声明的窗口 = CLI 的 1M
# 窗口未知时的保守值：宁可早压缩，不让 CLI 按 1M 假定一路涨到供应商报错
FALLBACK_WINDOW = 262144
_SUFFIX_RE = re.compile(r"\s*\[[^\]]+\]\s*$", re.I)     # [1M] 这类窗口后缀


def bare(name):
    """模型名去掉 [1M] 这类窗口后缀（CLI 发请求前自己也会剥；argv 同样要剥）。"""
    return _SUFFIX_RE.sub("", str(name or "").strip()).strip()


def tag_of(name):
    """给一个方案名派生标签：名字摘要的前 10 位，不用方案名本身是为了避开中文与特殊
    字符的编码差异。

    这只是**分配**标签用的摘要。会话入口地址里带的那个标签（/r/<标签>）取
    profile_tag：标签存进方案、不随名字变——运行中的会话进程入口里带着它，方案改名
    后还得认得出（纯按名字派生的话，改个名字旧标签就解析不到，代理回 502，正在跑
    任务的会话当场断供）。"""
    return hashlib.sha1(str(name or "").encode("utf-8")).hexdigest()[:10]


# 标签只认这些字符：与 net/proxy_core 认的入口标签同一字符集（那边是 /r/ 后的一段）
TAG_RE = re.compile(r"[0-9A-Za-z_-]{1,64}")


def profile_tag(prof):
    """方案的路由标签：方案自己存的那个（route_tag），没有就按名字派生。

    按名字派生只为「从没写过 route_tag 的方案表」兜底——读方案表的地方都会先过
    claude_default._freeze_route_tags 把标签补上，正常走不到兜底。手改坏的（格式不对）
    同样回落到按名字派生。"""
    p = prof if isinstance(prof, dict) else {}
    t = str(p.get("route_tag") or "").strip()
    return t if TAG_RE.fullmatch(t) else tag_of(p.get("name"))


# 自家代理入口的判据，harness 域内只此一份：方案切换（claude_default：脏快照回真实网关、
# 切走时净化上一家）、会话启动（launch_cfg：快照里存的是入口就不是端点）都从这里拿。
# 两个模块各写一份判据会各说各话（判据口径一变就分叉）。net/proxy 有它自己的一份
# （跨域不许 import 这里），tests/test_proxy_route.py 钉着两边一致
_OWN_PROXY_HOSTS = ("127.0.0.1", "localhost")
_OWN_PROXY_PORTS = (37349, 18788, 8787)     # 重试代理 / 压缩层 / 旧 headroom（只识别，不监听）


def is_own_proxy_url(url):
    """base_url 是不是自家代理入口（不是哪一家的端点）。按主机 + 端口判：前缀匹配认不出
    用户手写 localhost 的地址（会被当成直连真源记住，停代理后恢复到一个死入口），又会把
    373490 这种只是开头相同的端口误认成自家的。坏地址（端口越界）返回 False。"""
    try:
        u = urlsplit(str(url or ""))
        return (u.scheme == "http" and u.hostname in _OWN_PROXY_HOSTS
                and u.port in _OWN_PROXY_PORTS)
    except ValueError:
        return False


def window_of_name(name):
    """模型名自己声明的窗口：带 [1m] 后缀 = 1M（Claude Code 的 1M 上下文开关），否则 0。"""
    n = str(name or "").lower()
    return WINDOW_1M if ("[1m]" in n or n.endswith("1m")) else 0


def clamp_window(n):
    """窗口压到 CLI 认的上限以内（见 CLI_WINDOW_MAX）；读不懂或非正数给 0。"""
    try:
        n = int(n)
    except (TypeError, ValueError):
        return 0
    return min(n, CLI_WINDOW_MAX) if n > 0 else 0


class _Host:
    """ai_providers.all_providers 认的「宿主」只用到一个 _gateway()：可裁剪域登记的
    网关模板，那个域不在时 None。与 claude_default._gateway 同义；
    不直接拿它来用，是因为 claude_default 顶层 import 本模块，反过来 import 它就成环。"""

    @staticmethod
    def _gateway():
        return _cap.lookup("lanzi", "gateway")


def _snapshot_env(prof):
    """方案快照里的 env（快照制整份快照；旧格式只有 env）。读不出给空字典。"""
    snap = (prof or {}).get("settings")
    env = snap.get("env") if isinstance(snap, dict) else (prof or {}).get("env")
    return env if isinstance(env, dict) else {}


def _template_of(prof):
    """方案对应的供应商模板（向导建的方案带 provider 标记才有；手动建的是 None）。"""
    pid = str((prof or {}).get("provider") or "").strip()
    if not pid:
        return None
    try:
        from . import ai_providers as ap
        t = ap.find(pid, _Host)
        return dict(t) if t else None
    except Exception:
        return None


def endpoint_of(prof):
    """这一家的端点（纯函数，不查能力表）。快照里存的可能是自家代理入口（代理运行期
    保存的方案都这样）——那不是端点：换成这一家模板的地址；没有模板返回空串。
    会话启动（launch_cfg.real_base_url）、代理路由回调、设置页的方案列表都从这里拿：
    界面上叫 base_url 的地方永远是真实上游，入口不上界面（用户令）。
    """
    base = str(_snapshot_env(prof).get("ANTHROPIC_BASE_URL") or "").strip()
    if not is_own_proxy_url(base):
        return base
    t = _template_of(prof)
    return str(t.get("base_url") or "").strip() if t else ""


def _template_models(prof):
    """模板带的 [(模型名, 窗口)]；模板没写 models 时按它的档位推一份。"""
    t = _template_of(prof)
    if not t:
        return []
    ms = t.get("models")
    if isinstance(ms, (list, tuple)) and ms:
        out = []
        for m in ms:
            try:
                mid, ctx = m[0], m[1]
            except (TypeError, IndexError):
                continue
            mid = str(mid or "").strip()
            if mid:
                out.append((mid, _pos_int(ctx)))
        if out:
            return out
    try:
        from . import ai_providers as ap
        ids = ap.models_of(t)
    except Exception:
        ids = []
    return [(mid, _pos_int(t.get("ctx")) or 0) for mid in ids]


def _pos_int(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0



def same_model(a, b):
    """两个模型名是不是同一个：完全相等，或去掉窗口后缀后相等（不分大小写）。"""
    a, b = str(a or "").strip(), str(b or "").strip()
    return bool(a) and bool(b) and (a == b or bare(a).lower() == bare(b).lower())


def profile_models(prof):
    """方案模型表 [{"id", "ctx"}]，顺序稳定。
    ① 方案里存了的（用户在设置页改过）→ 照用；
    ② 否则派生：快照七档位里出现的模型名（窗口：模板 → 名字后缀 → 快照窗口键），
       再补模板里有、没被顶到任何档位的模型。
    窗口一律不超过 CLI_WINDOW_MAX（clamp_window）——不管它从哪来。"""
    stored = (prof or {}).get("models")
    if isinstance(stored, list) and stored:
        out, seen = [], set()
        for m in stored:
            mid = str((m.get("id") if isinstance(m, dict) else m) or "").strip()
            if not mid or mid.lower() in seen:
                continue
            seen.add(mid.lower())
            out.append({"id": mid,
                        "ctx": clamp_window(m.get("ctx")) if isinstance(m, dict) else 0,
                        "vision": bool(m.get("vision")) if isinstance(m, dict) else False})
        return out
    out, seen = [], set()
    tmpl = {}
    for mid, ctx in _template_models(prof):
        tmpl.setdefault(bare(mid).lower(), ctx)
    env = _snapshot_env(prof)
    snap_win = _snapshot_window(env)
    for k in SLOT_KEYS:
        v = str(env.get(k) or "").strip()
        if not v or v.lower() in seen:
            continue
        seen.add(v.lower())
        t = tmpl.get(bare(v).lower())
        out.append({"id": v,
                    "ctx": clamp_window((t or 0) or window_of_name(v) or snap_win),
                    "vision": False})
    for mid, ctx in _template_models(prof):
        if mid.lower() in seen:
            continue
        seen.add(mid.lower())
        out.append({"id": mid, "ctx": clamp_window(ctx), "vision": False})
    return out


def derive_slots(prof):
    """按方案模型表派生七个模型档位 env 键值 → [(env 键, 模型名)]，顺序同 SLOT_KEYS。

    用户拍板「后端按表派生」：设置页不再有模型映射表单，档位全靠这张表算。
    规则：默认模型 → 主模型（ANTHROPIC_MODEL）与 Opus 档；表里其余模型按顺序
    第 1 个 → Sonnet 档，第 2 个（没有就同第 1 个，再没有就默认模型）→
    Haiku / Fable / Flash / 子代理档。全档位都落在表内，不会打到网关没有的
    默认模型名。表为空返回 []。"""
    ms = [m["id"] for m in profile_models(prof)]
    d = default_model(prof) or (ms[0] if ms else "")
    if not d:
        return []
    rest = [x for x in ms if not same_model(x, d)]
    second = rest[0] if rest else d
    third = rest[1] if len(rest) > 1 else second
    by = {"ANTHROPIC_MODEL": d,
          "ANTHROPIC_DEFAULT_OPUS_MODEL": d,
          "ANTHROPIC_DEFAULT_SONNET_MODEL": second,
          "ANTHROPIC_DEFAULT_HAIKU_MODEL": third,
          "ANTHROPIC_DEFAULT_FABLE_MODEL": third,
          "ANTHROPIC_DEFAULT_FLASH_MODEL": third,
          "CLAUDE_CODE_SUBAGENT_MODEL": third}
    return [(k, by[k]) for k in SLOT_KEYS if by.get(k)]


def with_slot_names(slots):
    """派生的档位 → env 字典：MODEL 键与成对的 _NAME 键（显示名剥 [1M] 后缀）同写。"""
    out = {}
    for k, v in slots:
        out[k] = v
        nk = SLOT_NAME_KEYS.get(k)
        if nk:
            out[nk] = bare(v)
    return out


def _snapshot_window(env):
    for k in WINDOW_KEYS:
        v = str(env.get(k) or "").strip()
        if v.isdigit() and int(v) > 0:
            return int(v)
    return 0


def default_model(prof):
    """方案的默认模型：存了的 → 快照主模型档 → 模板旗舰 → 表里第一个。空串 = 没有。"""
    d = str((prof or {}).get("default_model") or "").strip()
    if d:
        return d
    d = str(_snapshot_env(prof).get("ANTHROPIC_MODEL") or "").strip()
    if d:
        return d
    t = _template_of(prof)
    if t and t.get("flagship"):
        return str(t["flagship"])
    ms = profile_models(prof)
    return ms[0]["id"] if ms else ""


def catalog_entry(prof, model):
    """模型名在方案模型表里的那一条（规格化后的 id 与属性）；不在表里返回 None。
    供 set_model 校验：切过去的模型必须是这个方案真有的。"""
    if not str(model or "").strip():
        return None
    for m in profile_models(prof):
        if same_model(m["id"], model):
            return m
    return None


def model_window(prof, model):
    """按模型取上下文窗口（tokens）。表里存了的 → 名字后缀 → 快照窗口键 → 保守兜底。
    不管从哪取，都不超过 CLI_WINDOW_MAX。"""
    for m in profile_models(prof):
        if same_model(m["id"], model):
            if m["ctx"] > 0:
                return m["ctx"]
            break
    return clamp_window(window_of_name(model) or _snapshot_window(_snapshot_env(prof))
                        or FALLBACK_WINDOW)


# 档位键的显示名键（MODEL 与 _NAME 成对写入，显示名剥 [1M] 后缀）；与
# claude_default._MODEL_SLOTS 的第三列同值，tests/test_launch_cfg.py 钉着一致
SLOT_NAME_KEYS = {"ANTHROPIC_DEFAULT_OPUS_MODEL": "ANTHROPIC_DEFAULT_OPUS_MODEL_NAME",
                  "ANTHROPIC_DEFAULT_SONNET_MODEL": "ANTHROPIC_DEFAULT_SONNET_MODEL_NAME",
                  "ANTHROPIC_DEFAULT_HAIKU_MODEL": "ANTHROPIC_DEFAULT_HAIKU_MODEL_NAME",
                  "ANTHROPIC_DEFAULT_FABLE_MODEL": "ANTHROPIC_DEFAULT_FABLE_MODEL_NAME",
                  "ANTHROPIC_DEFAULT_FLASH_MODEL": "ANTHROPIC_DEFAULT_FLASH_MODEL_NAME"}

# 常规窗口档位（名义值，单位 K），大档在前。用户令：现在的常规大小是
# 256K / 500K / 1M，标签按这些写。各家报窗口的进位不统一——同是 1M，智谱 / DeepSeek /
# qwen 报 1000000，豆包报 1024000，Kimi 报 1048576；同是 256K，Kimi 报 262144、豆包报
# 256000。只认一种进位，文案里就出 977K / 1000K / 250K（会话卡被用户实锤「不对」）。
# 与前端 web/js/harness/base.js 的 _hgWinTag 是同一张表、同一套规则，改一处必须改另一处
_WIN_TIERS = (2000, 1500, 1000, 500, 400, 256, 200, 128)


def window_tag(n):
    """窗口大小（tokens）写成人看的标签：256K / 500K / 1M。

    先归到常规档位（每种进位都认：k*1000、k*1024、k/1000 个二进制 M），档位外的整 M /
    整 K 照写（两种进位都认），都不是的取整到 K 或两位小数的 M。读不到给空串。
    会话卡 / 模型菜单 / 设置页模型表用前端的 _hgWinTag，拦截文案用这里；
    tests/test_launch_cfg.py 与 tests/js/model-menu.test.mjs 用同一批样例各钉一遍。"""
    try:
        # 与前端 _hgWinTag 的 Math.round 同一种取整（.5 向上）：Python 的 round 是银行家
        # 舍入，带 .5 的输入两边会对不上
        n = int(math.floor(float(n or 0) + 0.5))
    except (TypeError, ValueError, OverflowError):
        return ""
    if n <= 0:
        return ""
    for k in _WIN_TIERS:
        if n in (k * 1000, k * 1024, int(k * 1048576 / 1000.0 + 0.5)):
            return "%gM" % (k / 1000.0) if k >= 1000 else "%dK" % k
    if n % 1048576 == 0:
        return "%dM" % (n // 1048576)
    if n % 1000000 == 0:
        return "%dM" % (n // 1000000)
    if n >= 1000000:
        # 1M 以上不是整 M 的：是二进制 0.25M 的整数倍就按二进制 M 写（1310720 → 1.25M），
        # 其余按十进制写两位小数（1050000 → 1.05M）
        v = n / 1048576.0 if n % 262144 == 0 else n / 1000000.0
        return ("%.2f" % v).rstrip("0").rstrip(".") + "M"
    if n % 1024 == 0:
        return "%dK" % (n // 1024)
    if n % 1000 == 0:
        return "%dK" % (n // 1000)
    return "%dK" % max(1, int(n / 1000.0 + 0.5))


# Claude Code 算自动压缩线的办法（CLI 2.1.325 程序文件核出；tests 里对它
# 只有公式级的镜像，没有真跑到压缩的探针——升级 CLI 后压缩位置不对，先核这三个数）：
#   有效窗口 = 窗口 − 20000（输出预留，取模型最大输出与 20000 的较小者）
#   压缩线   = min(floor(有效窗口 × 百分比 / 100), 有效窗口 − 13000)
# 没给百分比就压在「有效窗口 − 13000」。百分比是按有效窗口算的，不是按窗口：同一个 90，
# 1M 上是窗口的 88.2%，256K 上只有 83.1%——各档位不在同一条线上。
# 用户令：所有档位的压缩线都设在窗口的 90%。compact_pct 按窗口把百分比换算
# 回去；256K 及以下的档位被「有效窗口 − 13000」封顶，到不了 90%，给到封顶值。
# 不走「把窗口报大一点」那条路：那会连带抬高 CLI 的硬阻断线，吃掉它给输出留的余量。
CLI_OUTPUT_RESERVE = 20000
CLI_COMPACT_SLACK = 13000
COMPACT_LINE_PCT = 90


def compact_line(win, pct):
    """CLI 的压缩线（tokens）：给窗口与填进去的百分比，按它的公式算回来。

    显示、预警、测试往返都用它——别在别处再手写一遍这个公式。pct 读不懂或不在
    (0, 100] 当没给。窗口读不懂返回 0。

    输出预留按 20000 算：Claude Code 取的是「模型最大输出与 20000 的较小者」，它对不认识的
    模型按 32000 兜底，所以第三方模型上就是 20000。模型表里配了输出上限不到 20000 的模型
    时这里会略偏低（真实有效窗口更大、压缩线略高），只有「窗口 98 万以上 + 输出上限
    1.6 万以下」这种组合才会高过后端 97% 的拦截线——目前没有这样的模型。"""
    try:
        win = int(win)
    except (TypeError, ValueError):
        return 0
    if win <= 0:
        return 0
    eff = win - CLI_OUTPUT_RESERVE
    try:
        pct = float(pct)
    except (TypeError, ValueError):
        pct = 0
    if 0 < pct <= 100:
        return min(int(math.floor(eff * (pct / 100.0))), eff - CLI_COMPACT_SLACK)
    return eff - CLI_COMPACT_SLACK


def compact_pct(win, base=None):
    """让 CLI 的压缩线落在「窗口 × base%」所要填的百分比（字符串，直接给环境变量）。

    base 省略或读不懂 = 90（用户令）。CLI 只收 100 以内，窗口 × base% 超过它的封顶
    （有效窗口 − 13000）时给 100——压在封顶处，是它能给到的最高一条线。
    小数保留 4 位、向上取整：算回来的压缩线贴着目标（差不到 1 个 token）。"""
    try:
        win = int(win)
    except (TypeError, ValueError):
        return str(COMPACT_LINE_PCT)          # 窗口读不懂：没法换算，给 90 原样
    try:
        base = float(base) if base is not None and str(base).strip() != "" else float(COMPACT_LINE_PCT)
    except (TypeError, ValueError):
        base = float(COMPACT_LINE_PCT)        # 线读不懂与没设同路：都按 90 换算
                                               # （坏值给 90 原样会与「没设」走出两条不同的线）
    if win <= 0 or not (0 < base < 100):
        return str(COMPACT_LINE_PCT)
    eff = win - CLI_OUTPUT_RESERVE
    if eff - CLI_COMPACT_SLACK <= 0 or win * base / 100.0 > eff - CLI_COMPACT_SLACK:
        return "100"
    p = math.ceil(base * win / float(eff) * 10000.0) / 10000.0
    return ("%.4f" % p).rstrip("0").rstrip(".")


# 「快满了」预警线（窗口的百分比）。前端 web/js/harness/base.js 的 _hgWarnPct 是同一套规则：
# 会话卡徽章、圆环、胶囊、侧栏详情、容量卡的变橙都按它
WARN_PCT = 80
WARN_GAP_PCT = 5


def warn_pct(win, base=None):
    """预警线（窗口的百分比，整数）：八成。压缩线不到八成的档位——小窗口被 Claude Code
    封顶在「窗口 − 33000」，128K 只压在 74.8%——预警线跟着下移到压缩线下方 5 个点，
    不然用量在预警亮起之前就被自动压缩归零，四条预警一条都不出现。读不到窗口给 80。

    base 是方案自己设的压缩线（窗口的百分之几，None = 90）：方案把阈值设成 75 时
    压缩线就在 75%，预警线也得落到 70——自定义阈值的会话同样不能在预警亮起之前
    被压缩归零。会话列表与 /ctx 把
    这一对数下发给前端（web/js/harness/base.js 的 _hgWarnPct 是同一套规则）。"""
    try:
        win = int(win)
    except (TypeError, ValueError):
        return WARN_PCT
    if win <= 0:
        return WARN_PCT
    line = compact_line(win, compact_pct(win, base))
    # 压缩线取整到 token：二进制 1M 的 85% 是 891289.6，线落在 891289，占窗口 84.9999%
    # ——不补这不到 1 个 token，预警线就无故掉一个点（79 而不是 80），而前端按未取整的
    # 数算出来是 80，会话卡亮了圆环不亮
    return max(5, min(WARN_PCT, int(math.floor((line + 1) * 100.0 / win)) - WARN_GAP_PCT))


def clean_models(items):
    """设置页提交的模型表 → 规整后可存的形态；不合法返回 (None, 原因)。
    每条 {"id" 必填, "ctx" 可选（tokens）, "vision" 可选（布尔：模型能不能看图——用户拍板
    「先只记录/展示」，不驱动行为）}。"""
    out, seen = [], set()
    for raw in items if isinstance(items, list) else []:
        m = raw if isinstance(raw, dict) else {}
        mid = str(m.get("id") or "").strip()
        if not mid:
            continue
        if mid.lower() in seen:
            return None, "模型「%s」重复了" % mid
        if len(mid) > 120 or any(ord(c) < 32 for c in mid):
            return None, "模型名「%s」里有不能用的字符" % mid[:40]
        seen.add(mid.lower())
        ctx = str(m.get("ctx") or "").strip()
        n = 0
        if ctx:
            if not ctx.isdigit() or int(ctx) < 1000:
                return None, "模型「%s」的窗口要是 1000 以上的整数（tokens）" % mid
            if int(ctx) > CLI_WINDOW_MAX:
                return None, ("模型「%s」的窗口不能超过 %d：这是 Claude Code 认的窗口上限，"
                              "再大它也不按那个数运行（子代理定义整份被拒）" % (mid, CLI_WINDOW_MAX))
            n = int(ctx)
        out.append({"id": mid, "ctx": n, "vision": bool(m.get("vision"))})
    if not out:
        return None, "至少留一个模型"
    return out, ""
