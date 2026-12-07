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
# 2026-12-07 用户实锤：网关上的真实名字是 Lanz-Medium-V（**带 -V**），旧写法
# "Lanz-Medium" 在网关上不存在；Lanz-Medium-V 支持识图，窗口 500K。这里按用户
# 在方案表里亲手配对的正确值同步（用户原话：「我这个 lanzi 才是对的配置」）。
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
# keep_vision：这家网关上哪个模型能识图由用户自己在识图面板定，模板不替他改——现识图
# 配置的端点就是本网关（或留空、与主会话同源）时原样带走；指向别家时不带（带了等于
# 切到网关之后，图片还带着外部密钥发往外部供应商）。判定在 ai_providers._vision_section。
# ctx 按 statusline 的口径（256K）。
PROVIDER = {
    # 2026-12-07 用户令：名字叫 lanzi（原来叫「公司网关」）；模型与窗口按用户在方案表
    # 里配对好的正确值——Lanz-Medium-V 是识图档、500K。
    "id": "lanzi", "name": "lanzi", "recommend": True,
    # 这一条以前的 id。向导把模板 id 记在它建的方案上（provider），别的机器的方案表里
    # 躺着的还是旧的：认不出的话，那些方案找不到模板（模型表退化）、重新连接也认不出
    # 是同一家，会多出一条新的、旧的成孤儿。ai_providers 按 id 找模板、找「自己建的那
    # 一条」时连它一起认
    "was": ("company-gateway",),
    "key_url": "",
    "flagship": "Lanz-Auto", "mid": "Lanz-Medium-V", "fast": "Lanz-Flash",
    # 小任务档用识图模型——与下面 MODELS 的 HAIKU 槽一致（用户方案表里就是这个配对）
    "haiku": "Lanz-Medium-V",
    "vision": "Lanz-Medium-V", "keep_vision": True, "ctx": 256000,
    # 每个模型的 (模型名, 上下文窗口, 是否识图)；识图那一项 None = 由用户在识图面板定。
    # vision 给了具体模型时以它为准（keep_vision 仍然生效）。
    "models": (("Lanz-Auto", 256000, False), ("Lanz-Medium-V", 500000, True),
               ("Lanz-Flash", 256000, False)),
    "note": "本公司的模型网关（lanzi），用工号开通的那把密钥",
}
