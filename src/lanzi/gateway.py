# -*- coding: utf-8 -*-
"""内网模型网关的缺省值（纯常量，不 import 域内任何模块）。

谁在用：harness/claude_default.py（方案体系的缺省 base_url 与模型名映射）、
net/proxy.py（代理在记忆与当前值都拿不到时的直连兜底）。两处都在函数内经能力表
取本模块（键 "lanzi/gateway"）——对外发行版不带 lanzi 域，查不到就各走通用缺省
（Claude 官方端点、不指定模型名）。

放在 lanzi 域、不放在用它的两个模块里：这是内网才有的地址与模型名，是发行版开关
要裁掉的东西（tools/editions.py 的对外版守卫钉着 src/harness、src/net 里不许出现
内网标识）。本模块必须保持零域内 import——底座取它要取得起、取得快。
"""
BASE_URL = "http://lanz.hikvision.com/v3/anthropic/model"

# 写进 ~/.claude/settings.json env 的模型名映射（Claude Code 的档位 → 网关的模型）
# 网关上的真实名字是 Lanz-Medium-V（**带 -V**，"Lanz-Medium" 在网关上不存在）；
# Lanz-Medium-V 的窗口是 500K。按用户在方案表里亲手配对的正确值同步
# （用户原话：「我这个 lanzi 才是对的配置」）。
MODELS = {
    "ANTHROPIC_DEFAULT_FLASH_MODEL": "Lanz-Flash",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "Lanz-Medium-V",
    "ANTHROPIC_DEFAULT_OPUS_MODEL": "Lanz-Auto",
    "ANTHROPIC_DEFAULT_SONNET_MODEL": "Lanz-Medium-V",
    "ANTHROPIC_MODEL": "Lanz-Auto",
}

# 「连接 AI」向导里 lanzi 那一条（harness/ai_providers 经能力表取本模块后读它；
# base_url 用上面的 BASE_URL）。档位与 MODELS 一致：主模型用自动档、轻快档用 Flash。
# recommend：它排在表首，向导默认选中它。
# ctx 按 statusline 的口径（256K）。
PROVIDER = {
    # 名字用 lanzi（用户令）；模型与窗口按用户在方案表里配对好的正确值
    # ——Lanz-Medium-V 是 500K 档。
    "id": "lanzi", "name": "lanzi", "recommend": True,
    # 这一条以前的 id。向导把模板 id 记在它建的方案上（provider），别的机器的方案表里
    # 躺着的还是旧的：认不出的话，那些方案找不到模板（模型表退化）、重新连接也认不出
    # 是同一家，会多出一条新的、旧的成孤儿。ai_providers 按 id 找模板、找「自己建的那
    # 一条」时连它一起认
    "was": ("company-gateway",),
    "key_url": "",
    "flagship": "Lanz-Auto", "mid": "Lanz-Medium-V", "fast": "Lanz-Flash",
    # 小任务档与下面 MODELS 的 HAIKU 槽一致（用户方案表里就是这个配对）
    "haiku": "Lanz-Medium-V",
    "ctx": 256000,
    # 每个模型的 (模型名, 上下文窗口)
    "models": (("Lanz-Auto", 256000), ("Lanz-Medium-V", 500000), ("Lanz-Flash", 256000)),
    "note": "本公司的模型网关（lanzi），用工号开通的那把密钥",
}

# 网页版 lanz-v3 的模型（用户拍板「我的 sso 已经登录了……这个网页是支持更多的
# 模型，我希望做一个转发，让我的 API 方案能直接对接上这个网页中的外网模型」）。
# 它不是网关：网页只认 SSO 会话 Cookie、协议是任务事件流，由本域的 webbridge 在
# 127.0.0.1:17891 桥接成 Anthropic Messages 兼容端点——这个地址就是向导方案用的
# base_url。免密钥（no_key）：connect 不要求粘贴密钥、不调 verify，改为要求 SSO
# 已登录；模型显示名与窗口须与 webmodels.WEB_MODELS 一致（tests 钉着）。
WEB_BASE_URL = "http://127.0.0.1:17891"
# 桥接入口令牌落盘在数据目录的这个文件里（字段 WEB_TOKEN_KEY）。ai_providers 的
# 向导连接时按这两个名字读走写进方案快照的 AUTH_TOKEN——两边同一份声明，别各写
# 一份字面量；合不合格也只认 web_token_ok 这一份判据。
WEB_TOKEN_FILE = "lanz_web_bridge.json"
WEB_TOKEN_KEY = "bridge_token"


def web_token_ok(tok):
    """桥接入口令牌合不合格：至少 32 位、只用字母数字。读写两侧都认它——读走一份残缺的
    令牌写进方案，会话的请求会全部 401，不如不写、让向导报「读不到」。"""
    return len(tok) >= 32 and tok.isalnum()

WEB_PROVIDER = {
    "id": "lanz-web", "name": "澜智网页版", "was": (),
    "base_url": WEB_BASE_URL,
    "key_url": "", "no_key": True, "models_full": True,
    "flagship": "E-MiniMax-M4", "mid": "Lanz-Medium", "fast": "E-DeepSeek-V4.1(1214)",
    "haiku": "E-DeepSeek-V4.1(1214)",
    "ctx": 512000,
    "models": (("E-MiniMax-M4", 512000), ("E-Kimi-K3.1-Pro", 512000),
               ("E-DeepSeek-V4.1(1214)", 256000), ("Lanz-Medium", 256000)),
    "note": "澜智网页版 lanz-v3 的模型（E-MiniMax-M4、E-Kimi-K3.1-Pro、"
            "E-DeepSeek-V4.1(1214)、Lanz-Medium），免密钥、用当前 SSO 登录态；"
            "外网模型，请注意信息安全",
}
# 「连接 AI」向导的完整表：网关那一条（PROVIDER，用 BASE_URL）+ 网页版这条。
# harness/ai_providers 经能力表取本模块后把 PROVIDERS 并入模板表。
PROVIDERS = (WEB_PROVIDER,)
