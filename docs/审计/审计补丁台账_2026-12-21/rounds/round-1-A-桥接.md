# 第 1 轮 · A 路：lanz-web 桥接与 lanzi 面板（后端）

> **关于原文**：本路子代理回执的原文没有保留下来（主会话上下文压缩时丢失）。下面是主会话收执时
> 逐条回代码核实后的条目、等级与整改结果，按回执的内容整理；除 A-P3-3 外，回执里各条的编号没有
> 随核实结论留下来，这里用内容称呼，不补编号。分级按 `docs/规范/审计规范.md`，证据等级是主会话
> 核实后的认定。

- **计数**：P0 0 / P1 0 / **P2 1** / **P3 5**
- **处置**：修 5 条；不改、交裁定 1 条（A-P3-3；用户随后裁定先遗留）。

## 发现与整改

| 条目 | 等级 | 发现（核实后） | 证据 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| 写流没有互斥 | P2 | `src/lanzi/webbridge.py` 的 `_LiveStream.event` 在处理请求的线程里写，攒稿期间的 `keepalive` 在定时器线程里写，写的是同一个 socket，两路各写各的。探活那行 SSE 注释可能插进一个事件的字节中间，客户端解析出坏事件 | 【已证实】（两处写入确实无锁；字节交错靠推演，触发条件是探活拍点恰好落在一次写的中间） | `_LiveStream` 加 `_wlock`，`event` 与 `keepalive` 的「stop 判定 + 写」都在锁内（`keepalive` 先判 writer 有没有 `comment` 再加锁，测试桩不受影响） | `tests/test_lanzi_webbridge.py` 新增 `test_the_keepalive_waits_while_an_event_is_being_written`：事件写到一半时放另一线程调 `keepalive()`，断言它等事件写完才写；对照是把锁换成不互斥的 `_NoLock`。变异体 `wlock_removed`（连跑 3 次）抓到 |
| 非流式路径审计留痕缺口 | P3 | `_buffered` 的流中途断掉时不写审计：第一轮的流没读完没有 `turn`、追问的流没读完没有 `retry_result`、追问回来还是拒答没有 `retry_fallback`——事后看日志分不清「流断了」和「拒答没拉回来」；流式路径这几条都有 | 【已证实】 | `_buffered` 加 `stage`（first / retry / done）与 `why`，`finally` 里按断在哪一轮补一条；追问不可用处补 `retry_fallback` | 同文件新增 `test_the_buffered_path_leaves_a_trace_when_a_stream_breaks`（三种情形的事件序与字段）。变异体 `buffered_first_no_trace`、`buffered_retry_no_trace` 各自抓到 |
| 响应头发不出去时清理会话只捕 `WebError` | P3 | `_stream_live` 里 `send_sse()` 抛之后的 `wm.delete_conversation` 只捕 `WebError`：取凭据那一步抛别的（Crypto 内部错误）会盖掉「响应头没发出去」这个原委，并穿出到处理线程——客户端既没有响应也没有错误体 | 【已证实】（读码；触发条件是清理会话时抛非 `WebError`） | 清理包 `except Exception`，注释写明为什么不只捕 `WebError` | 同文件新增 `test_a_cleanup_failure_after_the_headers_could_not_be_sent_stays_an_error`：真行为断言 + 源码替换的对照（去掉包裹后同一个场景异常穿出 `handle_messages`）。变异体 `cleanup_guard_removed` 抓到 |
| Host 比对用忽略大小写的正则 | P3 | 原实现 `re.match(r"^(127\.0\.0\.1\|localhost\|\[::1\])…", host, re.I)`：Python 正则的 `re.I` 是全折叠，`localhoſt`（长 s，U+017F）也匹配得上 `localhost` | 【已证实】（函数级：本机 Python 3.14.7 实测 `re.I` 正则对 `localhoſt`、`localhoſt:17891` 都匹配）；**HTTP 层不可利用**：头值按 latin-1 解码，U+017F 的 UTF-8 字节到服务端是 `localhoÅ¿t`、单字节 0xBF 是 `localho¿t`，到不了比对处（实测 `http.client.parse_headers`）。改法是纵深防御 | 改成 `_split_local_host(value)`：正则只管拆「主机名 + 可选端口」，白名单按 `str.lower()` 精确比对；`_guard` 与 `_origin_allowed` 共用它（后者原来自己再解析一遍 Host 的端口） | 同文件新增 `test_host_matching_folds_case_by_lower_not_by_a_case_insensitive_regex`（函数级，对照是换回 `re.I` 正则）与 `test_bridge_rejects_a_host_header_made_of_non_ascii_bytes`（HTTP 层，裸 socket 发非 ASCII 字节的 Host 一律 403）。变异体 `host_case_fold_regex` 抓到；既有变异体 `host_re_unanchored` 原来改的是已删除的 `_LOCAL_HOST_RE`，已同步成改 `_split_local_host` 的正则，仍抓到 |
| 死代码 `current_upstream_host` | P3 | `src/lanzi/state.py` 的 `current_upstream_host()` 全仓无人调用 | 【已证实】 | 删掉 | `tests/test_lanzi_state.py` 去掉对它的断言 |
| A-P3-3 追问词表可能误伤 | P3 | `webprompt.py` 的拒答词表里有「请…改用 / 更换…模型」这类句子：模型正常建议换模型时也可能被判成拒答、触发追问 | 【推演】（没有真实样本） | **不改**：漏判的后果是拒答正文当成正常回复交给调用方（任务失败），误判的后果是多一次追问、回落时正文照旧是第一轮的；漏判重于误伤。交用户裁定——**用户裁定先遗留**；可能的现象与建议见总览第 4 节 4.2 第 23 条 | 既有 `test_refusal_detection` |

## 没有采纳的

- 无（回执里没有建议修法不成立的条目）。

## 核实手段

- 定点：`tests/test_lanzi_webbridge.py`、`test_lanzi_state.py`、`test_lanzi_webmodels.py`、`test_ai_providers.py`
  四个文件 **226 过**（`.temp/selftest/bridge_r1.log`）。
- 变异自检（`.temp/audit_probe/mutate_lanzi.py`）：对照组 27 条绿；本路相关的 14 个变异体全部抓到
  （`host_re_unanchored`、`host_case_fold_regex`、`wlock_removed` ×3、`buffered_first_no_trace`、
  `buffered_retry_no_trace`、`cleanup_guard_removed`、`origin_any_scheme`、`origin_any_port`、
  `buffered_retry_auth_swallowed`、`auth_prefix_in_status`、`silent_audit`、`token_no_readback`、`token_read_no_check`）。
