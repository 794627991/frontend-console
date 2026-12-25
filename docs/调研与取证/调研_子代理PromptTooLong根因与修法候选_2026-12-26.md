# 调研：子代理执行中途报「Prompt is too long」的根因与修法候选

日期：2026-12-26　范围：只读调研（未改任何源码）；第 8 节为同日实施后的实测结论补充。

## 1. 需求来源（用户原话）

> 「我实在不能接受经常这样出问题，立即先修这个毛病」（附截图：对抗审计子代理条目
> 「执行出错 · 已查阅 142 项，已执行 32 命令」「Prompt is too long」红框）
>
> 「补充，子代理也是能压缩的，也就是说，如果真上下文快满了，大可以压缩啊」（附截图：
> 另一子代理消息里两次「上下文压缩」）

## 2. 现场

`D:/Frontend Console/claude_worker.log` 与本会话子代理转写
（`~/.claude/projects/D--AI------/930c071d-.../subagents/`）互相印证：

| 子代理 | 拦截（本地时间） | 请求体 | 之后摘要请求 | 结果 |
|---|---|---|---|---|
| aa7fc8（域 C 审计） | 11:03:46 | 2896323 B | 11:03:46 起 186.5s，in=256552 out=15154 | 11:06:53 compact_boundary，继续 |
| aa7fc8 | 12:49:17 | 2916863 B | 12:49:17 起 199.1s，in=221245 out=23038 | 12:52:36 compact_boundary，继续 |
| 另一子代理 | 12:00:13 | 2887129 B | 12:00:14 起 208s，in=324360 out=18260 | 成功 |
| 另一子代理 | 13:59:44 | 2888247 B | 13:59:44 起 ~187s，in=354206 out=17516 | 成功 |
| **ac7c71（域 B 审计）** | 11:26:46 | 2884958 B | 11:26:46 起 408.8s，in=268891 **out=32000** | 11:36:46 client gone；失败 |
| **a36cdc（对抗审计）** | 17:19:05 | 2890753 B | 17:19:05 起 415.6s，in=302630 **out=32000** | 17:29:05 client gone；失败 |

两例失败子代理转写末条均为合成消息 `content:"Prompt is too long"`、`errorDetails` 为
`400 ... "prompt is too long: N tokens > 150000 maximum"`、`isApiErrorMessage:true`、
`resendCannotCure:true`；无 `compact_boundary`。

关键时间差：
- 11:26:46.811 拦截 → 11:36:46.840 `client gone during stream`，正好 600s；
- 17:19:05.666 拦截 → 17:29:05.844 `client gone during stream`，正好 600s。

## 3. 根因链（已证实的部分）

1. 请求体达到护栏触发线 `GUARD_TRIGGER = 2816 KB`，`src/lanzi/gateway_guard.py` 回
   400 `prompt is too long: N tokens > 150000 maximum`（N = 字节数 // 10）。
2. CLI 2.1.332 的 `y7e` 分支认得这条 message，归一化成合成 `Prompt is too long` 消息，
   随后 `wK(w)` 命中 → 进入 `ie` 分支 → `jho()` → `pwr()` → `$4n()` 发起 reactive compact
   的摘要请求（`querySource:"compact"`，side query，不写转写）。**子代理确实走了压缩**，
   与用户截图里「上下文压缩」一致。
3. 摘要请求的 `max_tokens` 来自 CLI 对未知模型（`Lanz-Medium-V` 不在内置模型表）的兜底
   值：`Tk()` 返回 default=32000 / upperLimit=128000（`iWs=32000, sWs=128000`），
   除非环境变量 `CLAUDE_CODE_MAX_OUTPUT_TOKENS` 设了值（`S$r()` 读取，封顶 128000）。
   本工具的 launch env 未设该变量（`harness_ask/*_launch.json` 14 个 env 键里没有）。
4. 两例失败的摘要请求 `out=32000`——输出打满 `max_tokens` 被截断，回复里没有闭合的
   `<summary>` 块 → `$4n` 返回 `{ok:false, reason:"error", errorKind:"no_summary_block"}`。
5. CLI 的 `K0l()`（默认 true）在无 summary 块时用 `qbt` 追加指令重试一次；重试同样是
   大输入（约 26~30 万 token）、长耗时（单次 400s+）。
6. 整个 prompt-too-long 恢复过程挂在一个 600s 下限的超时 abort controller 上
   （`DVs(e)=min(3600000, max(600000, round(e*1.5)))`，本次 actualTokens≈29 万 →
   round(1.5×29万)=43.5 万 < 60 万 → 取 10 分钟）。第一次摘要 415s 用掉大半，重试撞上
   600s 超时被 abort（日志 `client gone during stream`），子代理以合成 `Prompt is too long`
   失败退出。
7. 成功案例的摘要请求输出 12k~25k token，未打满 32000，一次就拿到 `<summary>`，因此
   没走到重试与超时。

所以根因是**护栏触发的 reactive compact 摘要请求输出上限 32000 不足**：大对话的摘要
（含 thinking）写满 32000 被截断，重试在 600s 恢复超时内跑不完。

## 4. 未验证、决定修法的关键未知

- **网关/上游是否接受 `max_tokens > 32000`**：全量日志里 `out` 最大值恰为 32000，
  从未出现过更大的 `max_tokens` 请求；CLI 默认就发 32000，所以「能不能发 64000 /
  128000、网关会不会 400 或静默截断」没有实测证据。
- 超时边界在 CLI 内（600s 下限）不可调；单次摘要若仍 >600s 也会失败（本次成功的
  几次摘要耗时 174~208s，失败的重试路径首次即 408~415s）。

## 5. 修法候选（均未实施）

| 候选 | 做法 | 改动面 | 风险/前提 |
|---|---|---|---|
| A 提高全局输出上限 | `launch_cfg.launch_env` 给识别级模型下发 `CLAUDE_CODE_MAX_OUTPUT_TOKENS=64000`（CLI 封顶 128000） | 一处 env 派生 + 守卫/测试 | 全局所有请求（含普通对话）的 `max_tokens` 变大；网关若拒 >32000 会 400；无法确定性验证 |
| B 只对摘要请求改 max_tokens | 代理侧识别 reactive compact 摘要请求（请求体特征：`source:"compact"` 或摘要指令「Respond with TEXT ONLY」等）并把 `max_tokens` 抬到 64000 | `proxy_core` 请求体改写 + 特征判定 + 测试 | 依赖特征识别准确（不能误改普通请求）；同样依赖网关接受更大输出；`source:"compact"` 是否随请求上送未验证 |
| C 让主动压缩提前到字节墙前 | 降低 `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` / 窗口，让子代理在 ~2.8MB 对应 token 线之前走常规主动压缩（输入更小、摘要输出更短） | `launch_cfg` / `model_table` 压缩线口径 | 改全局压缩线，违背「压缩线定在窗口 90%」的既有拍板；影响正常会话的上下文容量与界面显示口径 |
| D 先记录不修 | 本节结论归档，待网关上先实测一次 `max_tokens>32000` 再定 | 仅文档 | 问题暂不解决 |

## 8. 实测结论与已实施修法（2026-12-26 补充）

用户令「修好之后，重新送审，按工作流来，最后提交」——按实测结论实施，不再在 A/B/C/D 间等待拍板。

### 8.1 真网关探针结论

用 `http://lanz.hikvision.com/v3/anthropic/model`（带 `User-Agent: claude-cli/2.1.332 (external, cli)`）实测：

- **请求体死线 = 20 MB（20480 KB）**：16 MB → 200；20,971,518 字节 → 200；24 MB / 32 MB → 400 `{"error":"request body so large (20480)"}`。旧护栏常量 `GATEWAY_BODY_LIMIT = 3072 * 1024`、`GUARD_TRIGGER = 2816 * 1024` 与真实死线差 6.7 倍。
- **上游输出上限锁在 32000**：`max_tokens` 改 64000 / 128000 发出去网关都 200，但长输出探针 `out` 仍停在 32000、`stop_reason=max_tokens`。→ 方案 A（全局 `CLAUDE_CODE_MAX_OUTPUT_TOKENS`）与方案 B（只改摘要请求 `max_tokens`）均无效。
- 图片 base64 请求网关回 415；8 MB 纯文本先撞 `maximum context length is 1048576 tokens`（token 上限，不是字节）。

### 8.2 根因修正

原第 3 节把「摘要输出上限 32000 截断」当根因——那只是次生环节。**直接根因是护栏用陈旧常量把 2.8~2.9 MB 的正常请求提前拦了**：
该体量对应约 29 万 token，远未到模型窗口 50 万 token 的 90% 压缩线（`CLAUDE_CODE_AUTO_COMPACT_WINDOW=500000`、
`CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=90` → 45 万 token，约 4.5 MB），CLI 本不会走 reactive compact；且网关 20 MB 以内一直接受。
护栏误拦后 CLI 发起长摘要请求（415s、out 打满 32000 被截断）→ 重试撞 600s 超时 → 子代理失败。
修复后正常文本在到达 18.0 MiB（18.87 MB）护栏线之前，早已由 CLI 自己的 token 压缩（约 4.5 MB）处理；护栏回到「最后一道保险」的本位，
网关 20 MB 真拒绝时仍由 `response_gate` 兜底翻译成 prompt-too-long。

### 8.3 已实施修法（方案 E：常量对齐实测死线）

`src/lanzi/gateway_guard.py`：

- `GATEWAY_BODY_LIMIT = 20480 * 1024`（20 MB，与网关错误信息一致）
- `GUARD_TRIGGER = 18432 * 1024` = 18.0 MiB = 18,874,368 字节（死线 9 折）
- docstring 与注释同步为 20 MB 口径；`TOO_LONG_MAX_TOKENS = 150000`、`_UPSTREAM_MARK = "so large"`、base64 放行、端口/主机判定、两处接线（`proxy_core._gate_request_reject` / `_rewrite_gateway_400`）均未动。

`src/lanzi/plugin.py`：EXPORTS 注释里的「3 MB 字节死线」改为「20 MB 字节死线」。

方案 C（提前压低压缩线）不做：违背「压缩线定在窗口 90%」的既有口径，且 45 万 token 的正常压缩在修复后才会真正被触发。
方案 D 不再保留。

### 8.4 生效条件

护栏模块加载在 worker 进程（`src/net/proxy_core.py` 同进程持有），**已有 worker 进程内存里仍是旧常量**；需重启工具（重拉 worker）后新常量才生效，AI 不代杀用户进程。

### 8.5 测试

`tests/test_lanz_gateway_guard.py` 17 passed（用例按 `gg.GUARD_TRIGGER` 动态拼体，无旧常量写死；新增 `test_constants_match_the_real_gateway_limit` 钉常量与 2.9 MB 放行）。

