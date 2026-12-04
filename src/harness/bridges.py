# -*- coding: utf-8 -*-
"""harness.bridges —— v3.0 重构自 src/claude_harness.py(机械切割,见 tools/_split_gen.py)"""
import hashlib
import logging
log = logging.getLogger(__name__)
from .vision import _vision_load, _model_vision_mode_dual


# ---- from claude_harness.py:316 (ask_bridge_text) ----


def ask_bridge_text():
    """生成注入每个会话的「交互式提问」引导段。

    v2.17：CLI 在 -p 下没有 AskUserQuestion/ExitPlanMode（模型想调也没这个
    工具），所以「给选项让用户点选」靠我们自建的 MCP 工具 ask_user 实现。
    模型默认不知道它有这个工具，必须显式告诉它——和识图转交同一个理由。
    """
    return (
        "【交互式提问】\n"
        "你需要用户在若干方案中拍板、或关键决策需要确认时，用 ask_user 工具"
        "（一个 MCP 工具，全名 mcp__harness__ask_user）向用户提问，而不是把"
        "选项写成纯文本让他回复。用户在界面上会看到可点击的选项卡片，点选并"
        "提交后，ask_user 的返回值就是用户的选择。\n"
        "- 什么时候用：方案取舍（「用 A 还是 B」）、实现路径分叉、需要用户补充"
        "偏好或约束、动手前需要授权的高风险操作。\n"
        "- 什么时候不用：纯知识问答、你自己能查证的事实、无意义的「要不要继续」"
        "式确认。\n"
        "- 一个问题的可选项 2-4 个，每个选项配一句说明（用户看说明做判断）。\n"
        "- 调用后你会停在那里等，不要在同一轮里又自己把方案做了。\n"
        "- 【禁令·高频失误】内置工具名 AskUserQuestion 在本环境（headless）不\n"
        "  存在——你的训练记忆里有它，调了必报「No such tool available」。提问\n"
        "  一律且只能用 mcp__harness__ask_user，看见这两个词就想起这条。"
    )

# ---- from claude_harness.py:338 (confirm_bridge_text) ----


def confirm_bridge_text():
    """「变更前确认」权限模式的引导段（v2.20）。

    headless -p 下没有原生确认通道，实现落在提示层：要求模型在写操作前
    用 ask_user（v2.17 的 MCP 卡片）征得同意——和 ZCode 同款「变更前确认」。
    """
    return (
        "【变更前确认】\n"
        "本会话开启了「变更前确认」权限模式：凡是要产生写入/修改/删除效果的"
        "操作——Edit/Write/MultiEdit/NotebookEdit、新建或覆盖文件、Bash/"
        "PowerShell 中会改变文件或系统状态的命令——执行前必须先用 ask_user"
        "工具（mcp__harness__ask_user）向用户简述将要做的变更（改哪个文件、"
        "执行什么命令）并征得同意，用户确认后才动手。只读操作（Read/Grep/"
        "Glob/WebSearch/查看类命令）不需要确认。\n"
        "用户拒绝或取消时不要绕过：改用只读方式继续，或说明无法继续的原因。"
    )


# ---- AI 浏览器引导段（2026-12-03 用户令：用法跟着工具走）----


def ai_browser_bridge_text():
    """「AI 浏览器」引导段：每个会话都注入。

    模型默认不知道本工具自带浏览器——它是一组 MCP 工具，名字里看不出来头；
    不显式告知，模型要么不去看页面，要么为此另装 Playwright / 拉起 Chrome。
    与 ask_bridge_text 同一个理由。这里只放「有这个东西、什么时候用、怎么
    起步」；完整用法是内置技能 fc-ai-browser（skills/ai-browser/SKILL.md，每条
    会话启动同步到用户技能目录）。工具清单变了要两边一起改：
    tests/test_ai_browser.py 第 16 节拿 mcp_server._TOOLS 对照这里和技能正文。
    """
    return (
        "【AI 浏览器】\n"
        "本工具自带浏览器：页面显示在 AI 会话右侧的分屏里，用户能看着你操作，"
        "窗口最小化时也能用。要看网页、操作网页、验证自己改的页面，都用它，"
        "不要为此另装 Playwright 或拉起 Chrome。它是一组 MCP 工具，全名前缀是 "
        "mcp__serial-console-pro__browser_，下面的短名拼在它后面：navigate 打开"
        "网址、dom 按选择器列出元素、click / type / press 操作、screenshot 截图"
        "（返回路径，用 Read 看）、console / network 看报错与请求、eval 执行 JS、"
        "wait 等待、back / forward / reload 导航、downloads 取下载结果。\n"
        "- 典型顺序：navigate → dom 定位 → click / type → screenshot 或 console 验证。\n"
        "- 验证前端控制台自己的界面：打开环境变量 FC_BACKEND_URL（端口每次启动都会"
        "变，不要记忆）；改完前端代码必须 reload 再看——不重载时页面跑的还是旧"
        "代码，看到什么都不能当结论。\n"
        "- 截图迟迟不返回：多半是用户把工具窗口最小化了，如实告诉用户「请把工具"
        "窗口点到前面」，不要反复重试。\n"
        "- 各工具的参数、完整流程与已知限制见技能 fc-ai-browser，第一次用之前先读它。"
    )

# ---- from claude_harness.py:387 (TOKEN_RULES) ----


# 角色设计：角色定义内置于 src/harness_roles.py（随工具分发，会话启动
# 自动安装到 ~/.claude/agents/，别的机器零手工配置）；角色引导词/配置
# 开关都在那个模块里。三档形态（v3.5.17 定调）：三档派发都自由（通用
# 子代理按需随时可派），差别只在强制项——轻=设计+审核（分级线全档）、
# 中=审核（审计线）、重=零强制；专职代理只留 designer（只设计）+
# reviewer（只读审核）——light/heavy 双装、mid 只装 reviewer 作审计兜底
# （旧决策者结构禁权/roles_disallow 已废除）。
from .roles import (roles_bridge_text, install_roles_agents,
                            audit_verdict, audit_gate_check)


# v2.3.7 全会话铁律（用户定调「浪费 token 极其可耻」）：注入每个会话。
TOKEN_RULES = (
    "【铁律：珍惜 token】\n"
    "1. 结论即停：工具返回已足以回答就直接用，禁止重复调用确认。\n"
    "2. 单问单调：一次调用覆盖多角度（prompt 里并列），不撒网连发。\n"
    "3. 言简意赅：回复别废话，先结论后要点；代码注释写清不写长。\n"
    "4. 不重读：上下文已有的信息（自己刚写/刚读）不重新 Read。"
)

# 2026-12-04 用户令：中文这条内置进工具，凡是工具内打开的会话都遵守——
# 与用户自定义提示词（已删）无关，代码写死、不经配置。用户是中文母语者，
# 英文回复/思考等于没回。代码、命令、专有名词保留原文即可。
LANGUAGE_RULES = (
    "【语言铁律】\n"
    "思考过程和回复一律用简体中文。代码、命令、专有名词（如 API 名）可以保留英文原文，"
    "但解释说明必须用中文——用户看不懂英文，英文的思考等于没思考，英文的回复等于没回复。"
)

# ---- from claude_harness.py:407 (_bridge_fp) ----


def _bridge_fp(model, configured=None):
    """识图引导词指纹（send 前热更检测用）：内容含三态判定结果，代码升级
    / mm_mcp 名单调整 / vision 开关都会改变指纹。未启用时空串（有→无也
    构成变化，同样触发重启换新）。v2.29：三角色引导词并入指纹——角色
    开关/词改动同样触发活会话热更换词。
    2026-12-04：LANGUAGE_RULES 也并入——否则升级后本版之前已启动的活会话
    指纹不变、不触发热更，用户会看到「升级了但老会话还不说中文」。"""
    return hashlib.md5((LANGUAGE_RULES + "\x00"
                        + vision_bridge_text(model, configured) + "\x00"
                        + roles_bridge_text(model)).encode("utf-8")).hexdigest()

# ---- from claude_harness.py:416 (vision_bridge_text) ----


def vision_bridge_text(model=None, configured=None):
    """生成注入每个主会话的识图引导段（识图未启用则空串）。

    这是问题2 的核心：主会话默认不知道自己有识图同伴，必须显式告知——
    告知它 peer 名叫什么、什么时候该转交、怎么转交、怎么收回结论。
    v2.19：主会话模型本身多模态（_model_is_multimodal）→ 反过来注入
    「直接用 Read 读图」，不再转交——通用转交引导会把能看图的会话
    也带去麻烦识图会话（用户实测吐槽）。
    v2.28：两态——inline 直读 / 其余全部走 MCP 通道（本地 analyze_image
    全面接管，识图会话与转交引导退役）。
    """
    cfg = _vision_load()
    if not cfg["enabled"]:
        return ""
    # v3.5.128（全审P1）：判定与工具面同源走 dual——live_model 是网关轮转
    # 别名（重启路径在档），单名判 mcp 会注入「调不存在工具」的引导
    mode = _model_vision_mode_dual(model, configured) if (model or configured) else None
    if mode == "inline":
        return (
            "【识图说明】\n"
            "本会话使用的模型具备多模态能力：用户发来的图片、截图、照片，"
            "直接用 Read 工具读取图片路径并分析，自己给出结论，"
            "不要转交给其他会话处理。\n"
            "【铁律（实测冗余调用）：图片内容你直读已经看到——已能描述图中"
            "内容即证明直读生效，此时禁止再调用 analyze_image 类识图工具"
            "（含网关内置的 Z.ai Built-in Tool: analyze_image）重复「确认」，"
            "一次直读即结论；调了也是浪费一轮毫无增量。\n"
            "【铁律（实测读错图事故）：只 Read 用户消息里内联出现的图片路径，"
            "禁止主动 Read 自己生成的裁剪/缩放图片文件来「看图」——该路径的"
            "回显链路会产出未编码的畸形 CDN URL 并可能回退到缓存旧图，导致"
            "你看到的图与磁盘上的不是同一张（已实测多起读图错位）。确需自查"
            "生成的图片时，改用 MCP 兜底工具传本地绝对路径分析，或让用户确认。\n"
            "【铁律（工具面实况）：本会话当前工具列表中不存在 analyze_image"
            " 类识图工具（切换到多模态模型后已按设计移除）。对话历史里出现"
            "过的 analyze_image 调用记录属于切换前的旧模型时代——那些调用"
            "如今必然失败（未知工具），禁止模仿或尝试；看图一律 Read 直读。"
        )
    # v2.28：非 inline（含并入的原 None 态）一律走 MCP 通道
    # v3.5.104（用户拍板方案B）：本地工具升主通道，网关 4_5v 降兜底
    return (
        "【识图说明（MCP 通道）】\n"
            "本会话模型自身看不了图片，但可以调识图 MCP 完成看图，不要转交"
            "其他会话：\n"
            "【铁律（工具面实况）：对话历史里出现过的「Read 直读图片」记录"
            "属于旧多模态模型时代——当前模型无法通过 Read 获得图片内容"
            "（只会拿到无意义的二进制/编码文本），禁止模仿历史里的直读"
            "调用；看图一律走识图工具（传图片路径/链接）。\n"
            "1. 主通道：调用 mcp__vision__analyze_image（本地识图工具，识图"
            "模型/端点由识图面板配置、随 API 方案走）。imageSource 优先传"
            "图片的本地绝对路径（附件消息里就有，本工具直接读盘、不占本"
            "会话上下文）；用户消息里带 CDN 图片链接（https://maas-log-prod"
            "...png?...）时也可直接传链接（后端代下载）。【禁止用 Read 读"
            "图片文件——实测教训：MCP 模式会话对图片文件 Read 一次，上下文"
            "立涨 +680K tokens 直接爆窗】链接必须原样完整（200+ 字符一个都"
            "不能少——抄坏/截断长链接是识图失败头号成因）；历史消息里的旧"
            "链接签名已过期（约 1 小时有效期），禁止复用。\n"
            "2. 【兜底阶梯】主通道报错（后端未运行/识图模型不可用/CDN 拒链 "
            "1210 等）时：若本会话工具列表里还有其他识图类工具（按各工具的"
            "描述判断它是否真能识图，如部分网关内建的 mcp__4_5v_mcp__"
            "analyze_image——并非所有环境都有）且手头有 CDN 链接，可挑一个"
            "传该链接兜底——最多试一次。没有其他识图工具、或手头只有本地"
            "路径（网关侧工具读不了本地盘）→ 都算【没有兜底】，不要白试"
            "也不要臆造不存在的识图工具；仍失败或无兜底可试 → 如实告诉"
            "用户「识图服务暂时不可用」并附最后的错误信息，不要编造图片"
            "内容，也不要反复重试。【绝禁止用 SendMessage/ListAgents 转交"
            "「识图会话」或任何其他会话看图——识图会话已退役不存在，转交"
            "出去的图永远等不到回传，等于扔进黑洞】\n"
            "【铁律：CDN 链接必须原样带完整 query 签名（?UCloudPublicKey=…"
            "&Expires=…&Signature=… 一个参数都不能少、不能截断、不能自己"
            "清洗、不能复制时改动任何字符】——去掉签名、改动一字（如 "
            "TOKEN 错成 T_TOKEN）、截断或链接过期，都会被 CDN 拒绝（400/401），"
            "拿到非图片内容报 1210「图片输入格式/解析错误」，看起来像服务"
            "故障，实际是链接问题（实测踩坑）。\n"
            "【铁律：单图单问、结论即停——一次 analyze_image 返回已足以回答"
            "问题就直接用它，禁止对同一张图再发第二次调用「确认」；多角度"
            "需求并进同一次 prompt。多余调用浪费额度还放大手滑概率（实测"
            "4 连发/2 连发被用户两次质问）。注意：兜底阶梯里的重试不算违例，"
            "那是失败后的自救】\n"
            "多张图逐张处理。兜底走完仍失败按第 2 步的收场方式处理。"
        )
