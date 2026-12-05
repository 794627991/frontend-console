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
