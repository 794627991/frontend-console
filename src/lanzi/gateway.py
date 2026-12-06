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
MODELS = {
    "ANTHROPIC_DEFAULT_FLASH_MODEL": "Lanz-Flash",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "Lanz-Flash",
    "ANTHROPIC_DEFAULT_OPUS_MODEL": "Lanz-Auto",
    "ANTHROPIC_DEFAULT_SONNET_MODEL": "Lanz-Medium",
    "ANTHROPIC_MODEL": "Lanz-Auto",
}

# 「连接 AI」向导里本公司网关那一条（harness/ai_providers 经能力表取本模块后读它；
# base_url 用上面的 BASE_URL）。档位与 MODELS 一致：主模型用自动档、轻快档用 Flash。
# recommend：它排在表首，向导默认选中它。
# keep_vision：这家网关上哪个模型能识图由用户自己在识图面板定，模板不替他改——现识图
# 配置的端点就是本网关（或留空、与主会话同源）时原样带走；指向别家时不带（带了等于
# 切到网关之后，图片还带着外部密钥发往外部供应商）。判定在 ai_providers._vision_section。
# ctx 按 statusline 的口径（256K）。
PROVIDER = {
    "id": "company-gateway", "name": "公司网关", "recommend": True,
    "key_url": "",
    "flagship": "Lanz-Auto", "mid": "Lanz-Medium", "fast": "Lanz-Flash",
    "vision": "", "keep_vision": True, "ctx": 256000,
    # 每个模型的 (模型名, 上下文窗口, 是否识图)；识图那一项是 None = 由用户在识图面板定
    "models": (("Lanz-Auto", 256000, None), ("Lanz-Medium", 256000, None),
               ("Lanz-Flash", 256000, None)),
    "note": "本公司的模型网关，用工号开通的那把密钥",
}
