# 交接：子代理「Prompt is too long」修复（网关护栏常量对齐 20 MB 实测死线）—— 改动与功能清单

> 日期：2026-12-26　基准 HEAD `0e2e06e1` v4.1.0-a813（工作区未提交）。
> 调研与探针取证：`docs/调研与取证/调研_子代理PromptTooLong根因与修法候选_2026-12-26.md`（第 8 节为实测结论）。

## 1. 需求来源（用户原话）

> 「我实在不能接受经常这样出问题，立即先修这个毛病」（附截图：子代理条目「执行出错 · 已查阅 142 项，已执行 32 命令」「Prompt is too long」红框）
>
> 「补充，子代理也是能压缩的，也就是说，如果真上下文快满了，大可以压缩啊」（附截图：子代理消息里两次「上下文压缩」）
>
> 「修好之后，重新送审，按工作流来，最后提交」

## 2. 根因

- 子代理请求体到 2.8~2.9 MB 时，`src/lanzi/gateway_guard.py` 用旧常量
  （`GATEWAY_BODY_LIMIT = 3072*1024`、`GUARD_TRIGGER = 2816*1024`）判超线，替网关回
  400 `prompt is too long: N tokens > 150000 maximum`。
- 真网关请求体死线实测是 **20 MB**（20,971,518 字节 200；24 MB / 32 MB 回 400
  `{"error":"request body so large (20480)"}`）→ 2.8~2.9 MB 本会被接收，护栏误拦。
- 被误拦后 CLI 触发 reactive compact 摘要请求（`querySource:"compact"`）：未知模型
  `Lanz-Medium-V` 的 `max_tokens` 兜底 32000，上游输出上限实测也锁死 32000
  （发 64000/128000 网关 200 但 out 仍 32000、`stop_reason=max_tokens`）→ 摘要被截断、
  无 `<summary>` → 重试 → 撞 600s 恢复超时 → 子代理以合成 `Prompt is too long` 失败。
  日志两例：拦截 → 415.6s/408.8s ok out=32000 → 恰 600.0s `client gone during stream`。
- 为什么不是别的修法：`CLAUDE_CODE_MAX_OUTPUT_TOKENS`（方案 A）与只改摘要请求
  `max_tokens`（方案 B）都被上游输出 32000 死线否定；压低压缩线（方案 C）违背既有
  「压缩线定在窗口 90%」口径。护栏对齐真实死线后，正常文本在到 18.0 MiB（18,874,368 字节）护栏线前早已由
  CLI 自己的 token 压缩（窗口 50 万 × 90% ≈ 45 万 token ≈ 4.5 MB）处理，护栏回到最后一道保险。

## 3. 怎么改的

- `src/lanzi/gateway_guard.py`：
  - `GATEWAY_BODY_LIMIT = 20480 * 1024`（原 `3072 * 1024`）
  - `GUARD_TRIGGER = 18432 * 1024`（原 `2816 * 1024`，死线 9 折）
  - 模块 docstring 与 `_too_long_payload` 注释同步为 20 MB 口径（不写日期/来历）。
  - 未动：`TOO_LONG_MAX_TOKENS = 150000`、`_UPSTREAM_MARK`、base64 放行、主机/端口判定、
    `request_gate` / `response_gate` 逻辑、`proxy_core` 两处接线。
- `src/lanzi/plugin.py`：EXPORTS 注释「3 MB 字节死线」→「20 MB 字节死线」。
- `tests/test_lanz_gateway_guard.py`：新增 `test_constants_match_the_real_gateway_limit`
  （钉 20 MB 常量与 9 折触发线；2.9 MB 正常文本放行、过触发线必拦的正负对照）。

## 4. 验证

- `python -m pytest tests/test_lanz_gateway_guard.py -q --basetemp=.temp/gg_fix_selftest2` → 17 passed。
- 手工三态（字节口径）：2.9 MiB 放行 / 18,874,367 字节放行 / 18,874,368 字节（触发线）拦成 prompt-too-long / `response_gate` 对 `so large (20480)` 转换。
- 生效条件：护栏在 worker 进程内存里，**需用户重启工具（重拉 worker）后新常量才生效**。

## 5. 未做 / 遗留

- 未打包、未真机验证（AI 不执行打包）。
- worker 重启前，线上仍是旧 3 MB 护栏。
