# -*- coding: utf-8 -*-
"""lanzi 网关的请求体护栏（纯函数，不碰网络、不落盘）。

lanzi 网关对请求体有 20 MB 字节死线（网关回 400
``{"error":"request body so large (20480)"}``）——这个形状 Claude Code 不认识，
不会触发它的自动压缩，直接把出错的那一轮（常是跑到收尾的子代理）判死。
CLI 认的是 Anthropic 官方形状 ``prompt is too long: N tokens > M maximum``
（CLI 内置识别正则，命中即自动压缩、压缩后重试）。

本模块把「字节死线」翻译成「CLI 认的错误」：重试代理经能力表取本模块
（net 侧不出现内网地址），发往网关前与网关 400 回来后各查一道，该拦就替
网关先说 prompt is too long，让 CLI 压缩后重跑，请求一个字节都不发给上游。

为什么必须翻译而不是透传：正常文本在 20 MB 字节墙前早已由 CLI 按窗口 90% 的
token 压缩线处理；护栏兜底的是字节数相对 token 数异常偏大的请求（JSON 转义、
非常规长串等）与网关 20 MB 拒绝的翻译——让 CLI 走 prompt-too-long 自动压缩，
而不是收到一个它不认识的 400 把那一轮（常是跑到收尾的子代理）直接判死。
子代理读 tests / diff / 日志、历史最胖，最容易中招，而且撞线时任务已近完成，
重派损失最大。

只服务 lanzi 网关：host 不是网关的一律放行。对外发行版裁掉 lanzi 域 =
能力不在表里 = 代理行为与从前完全一致（用户拍板「lanzi 的改动不影响工具，
lanzi 是随时可以去掉的」）。
"""
import re
from urllib.parse import urlsplit

from src.lanzi import gateway

# 网关的请求体字节死线（网关错误信息里的 20480 = 20480 KB）
GATEWAY_BODY_LIMIT = 20480 * 1024
# 主动护栏触发线：死线 9 折（给「CLI 压缩 → 重发」留出余量）
GUARD_TRIGGER = 18432 * 1024
# 报给 CLI 的压缩目标（M）：CLI 把对话剪到这个 token 数以下再重发。
# 15 万 token 的请求体约 1.2~1.5 MB，一次压缩就远离字节墙
TOO_LONG_MAX_TOKENS = 150000
# 网关 400 的特征片段：body 含它才认定是「请求体过大」这一类
_UPSTREAM_MARK = "so large"
# 图片等附件的特征：连续 base64 字符 ≥ 100 KB。图片请求体字节大但 token 不大，
# CLI 的对话压缩摘不掉图片、压了也过不了线——不主动拦，放给网关按自己的
# 死线判，拒了走 response_gate 兜底转换
_BASE64_RUN = re.compile(rb"[A-Za-z0-9+/=]{100000}")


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
    # 挂的服务不能被误拦。port 给 None（没带端口的调用）只比主机名
    if port is None:
        return True
    try:
        return int(port) == gp
    except (TypeError, ValueError):
        return False


def intercepts_host(host, port=None):
    """这个上游归不归护栏管（host+端口判定）。net 侧在读上游响应体**之前**先问
    一次：非网关的上游一字节都不改道——护栏只作用于 lanzi 网关。"""
    return _is_gateway(host, port)


def _too_long_payload(body_len):
    # N 只要大于 M 就能触发 CLI 的判定。按 10 字节/token 估（JSON 转义+中文
    # UTF-8 的实测口径：约 10 字节/token），报个接近真实的数
    est = max(int(body_len) // 10, TOO_LONG_MAX_TOKENS + 1)
    # message 必须以 CLI 的识别正则结尾（`prompt is too long: N tokens > M maximum`），
    # 后面多一个字 CLI 都不认
    return {"type": "error", "error": {
        "type": "invalid_request_error",
        "message": "prompt is too long: %d tokens > %d maximum"
                   % (est, TOO_LONG_MAX_TOKENS)}}


def request_gate(body, host, port=None):
    """发往上游前的护栏：该拦 → 官方形状 payload dict；放行 → None。

    放行的三种：目标不是 lanzi 网关；请求体没到触发线；内有大块 base64
    （图片附件，压缩救不了，见上方说明）。"""
    if not isinstance(body, (bytes, bytearray)) or len(body) < GUARD_TRIGGER:
        return None
    if not _is_gateway(host, port):
        return None
    if _BASE64_RUN.search(body):
        return None
    return _too_long_payload(len(body))


def response_gate(status, body_text, host, port=None):
    """网关的 400 → 该转换 → 官方形状 payload dict；其余 → None。

    只认 400 + body 带 so large 特征的「请求体过大」；网关的其他错误
    （参数错、鉴权错）语义不同，原样透传给 CLI 自己处理。"""
    if status != 400 or not body_text:
        return None
    if not _is_gateway(host, port):
        return None
    if _UPSTREAM_MARK not in body_text:
        return None
    return _too_long_payload(GATEWAY_BODY_LIMIT)
