# -*- coding: utf-8 -*-
"""lanzi 网关的请求体护栏（纯函数，不碰网络、不落盘）。

lanzi 网关对请求体有 20 MB 字节死线（网关回 400
``{"error":"request body so large (20480)"}``）——这个形状 Claude Code 不认识，
不会触发它的自动压缩，直接把出错的那一轮（常是跑到收尾的子代理）判死。
而把这条 400 翻成 CLI 认的 ``prompt is too long: N tokens > M maximum`` 会触发
CLI 的错误触发压缩（reactive compact）：压缩后保留大量原消息，压出来的上下文
反而超过窗口线，紧接着又压一次（界面上连出两条「上下文已压缩」分割线）；子代理
的大摘要打满上游 32000 输出上限被截断、重试撞 600s 超时，最终以失败退出。

所以这里的做法不是「拦下来报错」，而是**发往网关前把请求体按字节瘦身**：
请求体达到触发线时，从最旧的开始摘——先把图片块（base64 附件）换成短占位文本，
不够再摘大块文本 / 工具输出 / 工具入参，还不够再把更小的块也换成占位——降到
目标线以下。只摘**当前轮之前**的消息，以及当前轮里更早的工具往返（见
_shed_eligible：当前轮的最后一条真实用户输入与最后一组工具往返整段保护）；
system / tools 也不动；带签名的 thinking 与工具调用的配对结构
（id / name / tool_use_id / is_error）保留。token 窗口与压缩线也不动。
网关还按 UA 白名单放行 Anthropic 协议（只放 claude-cli），而且先验 token 再查 UA：会话进程
自报的 UA 跟着基座走，原样转发的话设置页的密钥验证（自称 Claude 客户端）是绿的、对话却整段
403。所以发往网关前把 UA 换成 Claude 客户端（upstream_headers）。
两样都只服务 lanzi 网关（host+端口判定），其他上游一个字节、一个头都不动；对外发行版裁掉
lanzi 域 = 能力不在表里 = 代理行为与从前完全一致（用户拍板「lanzi 的改动不影响
工具，lanzi 是随时可以去掉的」「这个改动应该放到 lanzi 域比较合适」）。
"""
import json
from urllib.parse import urlsplit

from src.lanzi import gateway

# 网关的请求体字节死线（网关错误信息里的 20480 = 20480 KB）
GATEWAY_BODY_LIMIT = 20480 * 1024
# 发往网关的客户端身份。与设置页密钥验证那一路是同一个值（harness/ai_providers._API_UA），
# 测试钉住两边相等——漂移了就是「验证是绿的、对话 403」
CLAUDE_CLIENT_UA = "claude-cli/2.0.0 (external, cli)"
# 触发瘦身的线：16 MiB（给「瘦身到目标线」与网关 20 MB 死线之间留出余量）
SHED_TRIGGER = 16 * 1024 * 1024
# 瘦身目标：12 MiB（一次降到位，避免每轮请求都再触发一次改写、反复打破缓存前缀）
SHED_TARGET = 12 * 1024 * 1024
# 网关仍回了 400「so large」时的二次瘦身目标（更狠：降到 8 MiB 再重发一次）
SHED_TARGET_AGAIN = 8 * 1024 * 1024
# 占位文本（被替换的块留在原位，模型知道这里原来有内容）
IMAGE_PLACEHOLDER = "[历史截图已省略]"
TOOL_PLACEHOLDER = "[旧工具输出已省略]"
TEXT_PLACEHOLDER = "[旧内容已省略]"
# 第二档只摘「大块」：小于这个数摘了也不省字节，留给第三档兜底
BIG_BLOCK = 32 * 1024
# 网关 400 的特征片段：body 含它才认定是「请求体过大」这一类
_UPSTREAM_MARK = "so large"


def _vbytes(s):
    """字符串在 JSON（UTF-8、不转义非 ASCII）里占的字节数。

    含孤立代理项时 encode 会抛，用 surrogatepass 算个近似值——瘦身只是估算，
    真正的字节数由序列化后的 len 决定。"""
    if not s:
        return 0
    try:
        return len(s.encode("utf-8"))
    except UnicodeEncodeError:
        return len(s.encode("utf-8", "surrogatepass"))


_PH_BYTES = {
    "image": _vbytes(IMAGE_PLACEHOLDER),
    "tool": _vbytes(TOOL_PLACEHOLDER),
    "text": _vbytes(TEXT_PLACEHOLDER),
}


def _is_gateway(host, port=None):
    # urlsplit 对端口段非法的地址是延迟解析：hostname / port 属性访问时才抛，
    # 要一并接住——判定失败一律按「不是网关」放行（安全方向）
    try:
        sp = urlsplit(gateway.BASE_URL)
        gh = (sp.hostname or "").lower()
        if not gh or str(host or "").lower() != gh:
            return False
        gp = sp.port or (443 if sp.scheme == "https" else 80)
    except ValueError:
        return False
    # 端口比对：网关地址解析出的端口要和实际连接端口一致——同主机别的端口上
    # 挂的服务不能被误动。port 给 None（没带端口的调用）只比主机名
    if port is None:
        return True
    try:
        return int(port) == gp
    except (TypeError, ValueError):
        return False


def intercepts_host(host, port=None):
    """这个上游归不归护栏管（host+端口判定）。net 侧在把 400 改成重发之前先问一次：
    非网关上游一字节都不改道。"""
    return _is_gateway(host, port)


def upstream_headers(headers, host, port=None):
    """发往网关的请求头（已去逐跳、换好密钥）：UA 不是 claude-cli 形态的（没带也算）换成 Claude
    客户端；自报 claude-cli/ 的保留它自己的版本号——网关认版本的地方，自报的才准。不是网关
    原样返回。"""
    if not _is_gateway(host, port):
        return headers
    if any(str(v).startswith("claude-cli/")
           for k, v in headers.items() if k.lower() == "user-agent"):
        return headers
    out = {k: v for k, v in headers.items() if k.lower() != "user-agent"}
    out["User-Agent"] = CLAUDE_CLIENT_UA
    return out


def response_too_large(status, body_text, host, port=None):
    """网关的 400 响应是不是「请求体过大」（决定要不要二次瘦身重发）：
    只认 400 + body 带 so large 特征 + 目标归属网关。"""
    if status != 400 or not body_text:
        return False
    if not _is_gateway(host, port):
        return False
    return _UPSTREAM_MARK in body_text


def _turn_start(messages):
    """当前轮的起点下标：最后一条「真实用户输入」消息（含文本/图片、不是
    tool_result）所在位置；当前轮 = 它和它之后的全部消息。
    找不到真实输入就退到最后一条 user 消息，再找不到就保护最后一条。"""
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, str) and c.strip():
            return i
        if isinstance(c, list):
            has_tr = any(isinstance(b, dict) and b.get("type") == "tool_result"
                         for b in c)
            if not has_tr:
                return i
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if isinstance(m, dict) and m.get("role") == "user":
            return i
    return max(len(messages) - 1, 0)


def _shed_eligible(messages):
    """可以摘的旧消息（旧→新，返回消息对象本身的列表，改它们即改原请求）：
    当前轮起点（_turn_start）之前的全部消息，加上当前轮里更早的工具往返
    （当前轮起点之后、最后一组工具往返之前）。

    当前轮的最后一条真实用户输入与最后一组工具往返（最后一个带 tool_use 的
    assistant 消息及之后）不动。只护「当前轮之前的消息」的话，一条用户输入
    接一长串工具循环的请求（子代理 / 长任务）起点就在 0，瘦身恒不生效——
    超限请求原样撞网关死线；所以轮内更早的往返也要能摘，配对结构
    （tool_use_id 等）留在原位、最后那组往返原样。"""
    upto = _turn_start(messages)
    old = list(messages[:upto]) if upto > 0 else []
    lo = (upto if upto > 0 else 0) + 1
    k = 0
    for i in range(len(messages) - 1, lo - 1, -1):
        m = messages[i]
        if not isinstance(m, dict) or m.get("role") != "assistant":
            continue
        c = m.get("content")
        if isinstance(c, list) and any(
                isinstance(b, dict) and b.get("type") == "tool_use" for b in c):
            k = i
            break
    cur = list(messages[lo:k]) if k > lo else []
    return old + cur


def _block_vbytes(blk):
    """块里可摘内容的字节数（用于累加节省量）。带签名的 thinking 不动，按 0 算。"""
    t = blk.get("type")
    if t == "text":
        return _vbytes(str(blk.get("text") or ""))
    if t == "thinking":
        return 0 if blk.get("signature") else _vbytes(str(blk.get("thinking") or ""))
    if t == "tool_use":
        return _vbytes(json.dumps(blk.get("input") or {}, ensure_ascii=False))
    if t == "tool_result":
        c = blk.get("content")
        if isinstance(c, str):
            return _vbytes(c)
        if isinstance(c, list):
            return sum(_block_vbytes(x) for x in c if isinstance(x, dict))
        return 0
    if t == "image":
        src = blk.get("source")
        return len(str((src or {}).get("data") or "")) if isinstance(src, dict) else 0
    return 0


def _iter_blocks(messages):
    """messages（_shed_eligible 给的可摘旧消息）里的所有块，旧→新；
    tool_result 的内嵌列表也展开。"""
    for msg in messages:
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, list):
            continue
        for blk in content:
            if not isinstance(blk, dict):
                continue
            yield blk
            if blk.get("type") == "tool_result" and isinstance(blk.get("content"), list):
                for sub in blk["content"]:
                    if isinstance(sub, dict):
                        yield sub


def _to_placeholder(blk, text):
    """把块换成占位 text 块；原块上的 cache_control（缓存断点）保留。"""
    cc = blk.get("cache_control")
    blk.clear()
    blk.update({"type": "text", "text": text})
    if cc:
        blk["cache_control"] = cc


def _shed_images(messages, need, saved):
    """第一档：从最旧开始，把图片块换成占位文本，直到省下的字节 ≥ need。"""
    changed = False
    for blk in _iter_blocks(messages):
        if saved[0] >= need:
            break
        if blk.get("type") != "image":
            continue
        n = _block_vbytes(blk)
        if n <= _PH_BYTES["image"]:
            continue
        saved[0] += n - _PH_BYTES["image"]
        _to_placeholder(blk, IMAGE_PLACEHOLDER)
        changed = True
    return changed


def _shed_blocks(messages, need, saved, min_bytes):
    """第二 / 三档：把最旧的块换成占位文本，直到省下的字节 ≥ need。
    min_bytes=BIG_BLOCK 时只摘大块；0 时任何大小都摘（兜底）——但小于占位文本
    本身的块不摘：换了反而变大，还会把旧历史全换成占位却省不下字节。"""
    changed = False
    for blk in _iter_blocks(messages):
        if saved[0] >= need:
            break
        t = blk.get("type")
        if t == "tool_result":
            c = blk.get("content")
            ph = _PH_BYTES["tool"]
            if isinstance(c, str):
                if c == TOOL_PLACEHOLDER:
                    continue
                n = _vbytes(c)
                if n >= min_bytes and n > ph:
                    saved[0] += n - ph
                    blk["content"] = TOOL_PLACEHOLDER
                    changed = True
            elif isinstance(c, list):
                for j, sub in enumerate(c):
                    if saved[0] >= need:
                        break
                    if not (isinstance(sub, dict) and sub.get("type") == "text"):
                        continue
                    txt = str(sub.get("text") or "")
                    if txt == TOOL_PLACEHOLDER:
                        continue
                    n = _vbytes(txt)
                    if n >= min_bytes and n > ph:
                        saved[0] += n - ph
                        _to_placeholder(sub, TOOL_PLACEHOLDER)
                        c[j] = sub
                        changed = True
        elif t == "tool_use":
            if not blk.get("input"):
                continue
            n = _block_vbytes(blk)
            if n >= min_bytes and n > 2:
                saved[0] += n - 2
                blk["input"] = {}
                changed = True
        elif t == "thinking" and not blk.get("signature"):
            th = str(blk.get("thinking") or "")
            if th == TEXT_PLACEHOLDER:
                continue
            n = _vbytes(th)
            if n >= min_bytes and n > _PH_BYTES["text"]:
                saved[0] += n - _PH_BYTES["text"]
                blk["thinking"] = TEXT_PLACEHOLDER
                changed = True
        elif t == "text":
            txt = str(blk.get("text") or "")
            if txt == TEXT_PLACEHOLDER:
                continue
            n = _vbytes(txt)
            if n >= min_bytes and n > _PH_BYTES["text"]:
                saved[0] += n - _PH_BYTES["text"]
                blk["text"] = TEXT_PLACEHOLDER
                changed = True
    return changed


def _shed_string_messages(messages, need, saved):
    """第三档的补漏：content 是字符串（不是块数组）的旧消息，整段换成占位文本；
    比占位文本还短的字符串不动（换了反而变大）。"""
    changed = False
    for msg in messages:
        if saved[0] >= need:
            break
        if not isinstance(msg, dict):
            continue
        c = msg.get("content")
        if isinstance(c, str) and c != TEXT_PLACEHOLDER:
            n = _vbytes(c)
            if n <= _PH_BYTES["text"]:
                continue
            saved[0] += n - _PH_BYTES["text"]
            msg["content"] = TEXT_PLACEHOLDER
            changed = True
    return changed


def slim_request(body, host, port=None, target=None, force=False):
    """发往上游前的瘦身：不需要动 → None；动了 → 新请求体 bytes。

    只对 lanzi 网关；请求体不到 SHED_TRIGGER 一律原样（force=True 时忽略触发线，
    用于网关仍回 400 之后的二次瘦身）。当前轮之前与当前轮里更早的工具往返可摘
    （见 _shed_eligible），最后一条真实用户输入与最后一组工具往返不动：先最旧的
    图片块，再最旧的大块（≥ BIG_BLOCK），还不够再把更小的块与字符串消息也换成
    占位。system / tools 不动。非 JSON / 非网关 / 没超线 / 没东西可摘 → None。"""
    if not isinstance(body, (bytes, bytearray)):
        return None
    if not force and len(body) < SHED_TRIGGER:
        return None
    if not _is_gateway(host, port):
        return None
    try:
        obj = json.loads(bytes(body).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(obj, dict) or not isinstance(obj.get("messages"), list):
        return None
    lim = SHED_TARGET if target is None else target
    need = len(body) - lim
    if need <= 0:
        return None
    msgs = obj["messages"]
    eligible = _shed_eligible(msgs)
    if not eligible:
        return None
    saved = [0]
    changed = _shed_images(eligible, need, saved)
    if saved[0] < need:
        changed = _shed_blocks(eligible, need, saved, BIG_BLOCK) or changed
    if saved[0] < need:
        changed = _shed_blocks(eligible, need, saved, 0) or changed
        changed = _shed_string_messages(eligible, need, saved) or changed
    if not changed:
        return None
    # 孤立代理项等编码异常按「不动原请求」处理——瘦身不能把请求弄坏
    try:
        out = json.dumps(obj, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
    except (ValueError, UnicodeError):
        return None
    # 换了占位却没变小（估算漏了转义等）：不如不动，原样交给网关判
    if len(out) >= len(body):
        return None
    return out
