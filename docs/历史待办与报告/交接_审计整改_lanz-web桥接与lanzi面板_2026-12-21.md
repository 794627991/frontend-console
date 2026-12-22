# 审计整改：lanz-web 桥接与 lanzi 面板——改动与功能清单（2026-12-21）

- **状态**：实现、自测、审计整改完成，随 a787 入库（未推送）；第 4、5 步的记录见文末。
- **需求来源**（用户原话）：「工作区内的全部，以及审计出来的全部，都由你来接管，修复问题，然后按照工作流去走」「是你审计过的全部+工作区内你审计过的全部，要全部都归你管」。
- **范围**：两份审计里属于本域的条目——区间审计 `docs/审计/abb6aa85-2a429ee0_a779-a786_审计报告_2026-12-21.md` 的 Lanz 专项（P0-1、P1-2、P2-1～P2-4、P3-1～P3-12）与工作区审计 `docs/审计/工作区_a786后_审计报告_2026-12-21.md` 的全部条目（P0-1、P1-1、P1-2、P2-1～P2-9、P3-1～P3-12、存量 S-1～S-7）。其他域的分片见 `docs/历史待办与报告/交接_审计整改总览_a779-a786与a786后工作区_2026-12-21.md`。
- **行号基准**：改动前的工作区（审计快照 11:23），下文条目编号沿用两份审计报告。

## 1. 接管的工作区改动（原会话没留记录，在这里补记）

这批改动在 a786（带工具的流式整轮缓冲）之后做的，当时没有任何改动记录（工作区审计 P2-5）。内容如下，现已由本会话接管并整改：

| # | 改了什么 | 怎么改的 | 测试在哪 |
|---|---|---|---|
| X-1 | 带工具的流式请求改为边收边发 | `src/lanzi/webbridge.py`：新增 `_LiveStream` 发射器；带工具时短正文（≤ 1500 字）先攒着以保留拒答追问，超长或出现工具块即转实时下发；`<tool_call>` 块解析出一条立即转成 `tool_use` 块。删掉 `_write_message_start` / `_emit_stream` / `_fail_pre_or_post` / `_sse_close` | `tests/test_lanzi_webbridge.py` 新增 6 条 |
| X-2 | 解析器加 `on_tool_call` 回调 | `src/lanzi/webprompt.py`：`ToolCallStreamParser(on_content, on_tool_call)`，`_add_tool_call` 统一收口 | 同上（间接） |
| X-3 | 切方案不再提示「已清掉子代理模型」 | `src/harness/claude_default.py`：清成功与空清一律静默，只有清失败才告警（用户拍板「这个应该是没必要的吧」） | 无（本整改补，见第 4 步） |
| X-4 | 假 lanz 的 `read1` 不消费缓冲 | `tests/test_lanzi_webmodels.py`：`read` 改消费式、`read1` 调 `read` | — |
| X-5 | 两个文件被整文件写成 CRLF | `webprompt.py`、`test_lanzi_webmodels.py` | — |

## 2. 整改清单（一条改动一行）

### 2.1 桥接后端

| 条目 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|
| 区间 P0-1 对外版包带出 `lanz_web_bridge.json` | harness 不被裁剪，文案里手写文件名就把内网凭据文件名带进对外版包；守卫的清单里没有它所以放行 | `src/harness/ai_providers.py` 文案改成经 `cd._gateway()` 的 `WEB_TOKEN_FILE` 拼，源码里不再有文件名字面量；`tools/editions.py` 的 `INTERNAL_MARKERS` 加 `lanz_web_bridge`，并注明凭据文件名要逐个登记 | 第 4 步：`data_files.json` 的 user_data 条目必须逐个出现在清单里的同步守卫 |
| 区间 P1-2、工作区 P1-2 拒答词表太宽 | 词表把「只读模式」「切换到深色模式」「没有写权限」这类客观陈述当拒答，丢掉正确回答再花一次上游生成；宁可漏判——漏判只是把拒答给用户看 | `src/lanzi/webprompt.py`：`_REFUSAL_PATTERNS` 重写，只认两类语境：第一人称的能力自述（「我只有只读…」「我无法…」）、本会话没有可调用的东西；「请切换…」只认任务模式这类网页概念 | 第 4 步：11 条曾误判的正常回答进正向对照表 |
| 区间 P2-1 逐块解码出替换符 | 事件流是原始 UTF-8，一次 `read1` 的边界会切在多字节字符中间 | `src/lanzi/webmodels.py`：`stream_task` 用增量解码器跨块拼，结尾 `decode(b"", True)` | 第 4 步：块边界切在多字节字符中间的用例 |
| 区间 P2-2、工作区 P2-4 参数含 `</tool_call>` | 取第一个闭合标签会落在参数字符串内部：调用丢失、残片当正文、按 `end_turn` 正常结束 | `src/lanzi/webprompt.py`：`ToolCallStreamParser._close_outside_strings` 跟踪 JSON 字符串状态找闭合标签，进度记在 `_scan` 里增量扫（大参数每来一块不从头扫）；`feed` / `finish` 改用它 | 第 4 步 |
| 区间 P2-3 业务性失败回 500 → 重试代理无限重试 | 内容安全、额度、权限这类失败重试也一样，回 500 会让会话一直转圈、每次重试再建一个任务烧额度 | `src/lanzi/webmodels.py`：`_check_body` 业务错误按 4xx 回（HTTP 本身 4xx 照原样，否则 422）；`create_task` 没返回 task_id 按可重试的 502 回。`src/lanzi/webbridge.py`：`_err_status(e)` 统一算状态（可重试 502、lanz 回的 4xx 照原样、其余 500）；`_buffered` 里任务已建的确定性失败与空回复 / 坏格式回 422 | `test_messages_upstream_error_event_is_reported` 断言改 422；第 4 步补 `_check_body` 用例 |
| 工作区 P1-1 追问已发出内容后失败，回落把两段拼在一起 | 回落假定「追问期间什么都没发出去」，可追问一超长或一出工具块就已经实时发出了；发出去的撤不回 | `src/lanzi/webbridge.py`：`_live_refusal_retry` 与 `_fallback_first`——追问期间 `live.emitted_any` 变真之后失败不回落，把失败原因交回 `_stream_live` 发 error 事件 | 第 4 步：长正文后中断 / 任务失败、出工具后失败 / 中断四条 |
| 工作区 P2-1 追问时 SSO 失效被吞成正常回复 | 没有 error 事件、`last_error` 为空，CLI 拿不到重新登录的信号 | 同上：追问建任务或读流时的 `WebAuthError`（`err2` 以 `auth:` 开头）直接返回，走 `live.fail(…, "authentication_error")` 并 `_note_error` | 第 4 步：建任务 / 读流各一条 |
| 工作区 P2-2 流式喂完 `final_answer` 不置 `saw_delta` | 与非流式的 `saw_text` 不同口径（注释却写同口径）：上游连发两次 `final_answer` 时正文、甚至 `tool_use` 块出两遍 | `src/lanzi/webbridge.py`：`_live_on_event` 喂完 `final_answer` 置 `saw_delta`，注释改写 | 第 4 步：两次 `final_answer` 只出一份（正文 / tool_use 各一） |
| 工作区 P2-8 追问建任务抛非 `WebError` 时异常穿出 | `http.client.IncompleteRead` / `BadStatusLine` 不是 `OSError`，urllib 不包装；流被掐断、没有 error 事件、第一轮回复丢失 | `src/lanzi/webbridge.py`：`_live_refusal_retry` 的 except 放宽到 `Exception`（`WebAuthError` 单列）再回落；`src/lanzi/webmodels.py`：`_request` / `stream_task` 把 `HTTPException` 映射成 `WebError(code="network", retryable=True)` | 第 4 步 |
| 工作区 P3-9 工具块之后只剩空白多出一个空白文本块 | 模型习惯性收个尾换行，旧实现是一个文本块加一个 `tool_use` | `src/lanzi/webbridge.py`：`_LiveStream` 加 `after_tool` / `ws_held`，工具块之后的纯空白先扣着，非空白来了再一起发，收尾时丢弃 | 第 4 步 |
| 工作区 P3-1、子代理 P3-1 注释仍写「整轮结束转成 tool_use 块」 | 与实现相反，正是 P1-1 回落段的错误前提 | `src/lanzi/webbridge.py`：模块说明与 `handle_messages` 的注释改成现行做法 | — |
| 区间 P3-1 Origin 不比 scheme；P3-3 IPv6 死分支 | `https://127.0.0.1:<端口>` 实测被放行；`[::1]` 的白名单分支正则吃不了冒号、永远到不了（桥接也只监听 IPv4） | `src/lanzi/webbridge.py`：`_origin_allowed` 要求 `scheme == "http"`，Origin 的 host 只认 `127.0.0.1` / `localhost` | 第 4 步：`https://` 同源被拒的反向用例 |
| 区间 P3-2 读请求体无 socket 超时；拒绝后排空请求体 | 声明 Content-Length 不发 body，处理线程挂在 read 上，线程数随半开连接涨；无令牌被拒的请求也卡在 `_drain_body` | `src/lanzi/webbridge.py`：`_Handler.timeout = 120`；拒绝后一律关连接，删掉 `_drain_body` 与它的调用 | 第 4 步：半开连接后线程数回落的用例 |
| 区间 P3-6 模块说明把令牌来源写反 | 写的是「本进程启动时随机生成」「占位令牌」，实际是数据目录落盘的令牌、方案密钥就是它——照说明把密钥改回占位符会直接 401 | `src/lanzi/webbridge.py` 模块说明改写；a786 交接文档第 3 节的两处设计条目同步 | — |
| 区间 P3-7 图片 / 附件占位没说明「未上传」 | 模型只看到 `[图片]`，不知道内容没上传 | `src/lanzi/webprompt.py`：占位标记自带说明「内容未上传，你看不到它」 | `test_build_prompt_image_placeholder` 断言同步 |
| 区间 P3-8 `max_tokens` 等参数被静默丢弃；`is_error` 丢失 | 任务接口没有对应参数，不声明会让人以为设了 16 个 token 就只回 16 个；工具出错时模型分不清报错 | `src/lanzi/webprompt.py`：模块说明写明不透传的字段；`_tool_result_text` 在出错的结果前加「（执行出错）」 | 第 4 步 |
| 区间 P3-4 双实例令牌竞态 | 两进程同时首启，后写的盖掉先写的，先启动的进程拿着旧令牌、方案里是新令牌 → 请求全部 401 | `src/lanzi/api.py`：`load_web_bridge_token` 写盘后以磁盘为准回读 | 第 4 步 |
| 区间 P3-10 令牌落盘失败 tmp 残留；端口被占时每次操作都重建实例、重复告警 | `replace_retry` 抛错只打日志；`ensure_web_bridge` 没有退避 | `src/lanzi/api.py`：`except` 里删 tmp；起不来之后 60 秒内不再尝试（`WEB_BRIDGE_RETRY_SECS`） | 第 4 步 |
| 区间 P3-11 `cookie_header` 锁外迭代 CookieJar | 迭代期间被 worker 线程写入会抛 `RuntimeError`，这次请求就 401 | `src/lanzi/quota.py`：快照在锁内取（`list(jar)`） | 既有 `test_lanzi_lanzclient_locks.py` |
| 工作区存量 S-1 攒稿期间客户端断开感知不到、追问照发 | 攒稿期一个字节都不写，`live.stop` 只在写失败时才置位 | `src/lanzi/webbridge.py`：`_live_attempt` 读流期间另起线程每 15 秒写一行 SSE 注释（`_LiveStream.keepalive` → `_W.comment`），写失败即置 stop；追问条件加 `not live.stop`。读循环阻塞到 900 秒那一半没动（见第 4 节） | 第 4 步 |
| 工作区存量 S-2 读超时异常文本裸奔 | 客户端收到 `{"message": "timed out"}` | `src/lanzi/webmodels.py`：读循环包 `socket.timeout`，翻成「澜智事件流读取超时（N 秒没有收到数据）」 | — |
| 工作区存量 S-3 上游响应体片段进日志 | 定位需要，留在给用户的 error 里；日志侧不必带 | `src/lanzi/webbridge.py`：`_live_refusal_retry` 的 warning 截到 200 字 | — |
| 工作区存量 S-5 两条路径的 `usage` 口径不同 | 流式累加、非流式覆盖 | `src/lanzi/webbridge.py`：`_consume` 改累加 | 第 4 步 |
| 工作区存量 S-6 工具参数不是对象时静默置空 | 数组、数字被当成空参数照常产出 `tool_use` | `src/lanzi/webprompt.py`：`_normalize_tool_call` 对非对象参数返回 `None`（计 malformed）；没给参数仍是无参调用 | 第 4 步 |

### 2.2 lanzi 前端与上游判定

| 条目 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|
| 工作区 P0-1 `_hoverSeq` 手写代次号、P2-3 宿主收卡后迟到结果重新出卡 | 状态层铁律点名禁止手写号（守卫 `test_state_guards` 实测红）；手写号只在移入 / 移出时变，宿主 teardown 调 `hide()` 不 bump，迟到的结果把卡重新画出来并起定时器 | `web/js/lanzi/loads-tip.js`：模块级 `const _hover = guard()`，移入 `claim()`、回来 `live()` 才画；`hide()` 里 `revoke()`（移出与宿主收卡都走它），支持支迟到的「不支持」结果也先判 `live()` 再收卡；删掉 `_hoverSeq`（凭据的取法与判定的位置后来又调过一次，见第 8 节 H-P2-1） | `tests/js/lanzi-loads-tip.test.mjs` 的上下文提供真 `guard`；第 4 步补「宿主收卡后迟到结果不画」 |
| 工作区 P3-2 `supported` 注释过时 | 仍写「已知不支持后不再出卡」 | `loads-tip.js` 注释改成现行做法；头注补「收卡顺带作废在途」 | — |
| 工作区 P3-5 lanz-web 下面板显示「上游：127.0.0.1」 | 那是桥接入口不是真实上游 | `src/lanzi/api.py` 的 `status_payload` 加 `upstream_kind`（`web_bridge` / `gateway`）；`web/js/lanzi/panel.js` 据此显示「澜智网页版（经本机桥接）」；`panel.js` 头注同步 | 第 4 步 |
| 工作区 P2-9 lanz-web 下负载取自网关模型清单、P3-8 `localhost` 别名 | 两条都是产品取舍（见第 4 节），不擅自改行为 | `src/lanzi/state.py`：两处 docstring 如实写明数据来源与别名的取舍；模块说明里「认上游 host」改成「认上游（桥接入口还要看端口）」 | — |
| 工作区 P3-10 行尾混入 | 工程 `.gitattributes` 锁 LF | `webprompt.py`、`test_lanzi_webmodels.py` 转回 LF | `git ls-files --eol`：`i/lf w/lf` |
| 工作区 P3-11 三处注释仍写「认上游 host」；`cleared` 死返回值 | 现在桥接入口靠 host + 端口也算；`_clear_stale_subagent_model` 的第三个返回值全仓零消费，docstring 还写「调用方据此静默」 | `src/lanzi/state.py`、`web/js/lanzi/panel.js`、`tests/test_lanzi_state.py` 的注释；`src/harness/claude_default.py` 去掉 `cleared`，返回 `(ok, err)` | 既有测试（第 4 步补「清成功静默、清失败告警」） |
| 工作区 P3-4 测试替身失真 | `_up_of` 把 `127.0.0.1:18788` 兜底成别的 host，「别的端口不算」实际验的是 host | `tests/test_lanzi_state.py`：`_up_of` 照真实口径按 url 解析，不兜底 | 同文件既有 6 条 |
| 工作区 P3-6 交接文档条数笔误、登记注释口径 | 「新增 5 条」实为 6 条；「带变异对照」在该文件里是手工对照 | `docs/历史待办与报告/交接_负载悬浮卡不刷新恢复与lanzi-web归lanzi_2026-12-21.md`、`tests/test_js_tooling.py` | — |
| 工作区 P3-7、子代理 P3-2 过期注释与用例名 | `:215` 仍写「再等整轮结束下发」；`test_buffered_create_failure_…` 现在测的是实时流路径 | `tests/test_lanzi_webbridge.py` | — |
| 工作区 P3-12 `.mjs` 头注讲改动经过 | 「之前 supported=false 时 mouseover 直接 return」是改动经过 | `tests/js/lanzi-loads-tip.test.mjs` 头注改成现行规则 | — |

## 3. 与实现配套改掉的既有断言

| 文件 | 改动 | 对应实现 |
|---|---|---|
| `tests/test_lanzi_webbridge.py` | `test_messages_upstream_error_event_is_reported` 断言 502 → 422；`test_buffered_create_failure_…` 改名 `test_tool_stream_create_failure_…`；`:215` 注释 | 区间 P2-3、工作区 P3-7 |
| `tests/test_lanzi_webmodels.py` | 图片占位断言改成「图片」且「未上传」 | 区间 P3-7 |
| `tests/test_lanzi_state.py` | `_up_of` 改真调 `urlsplit`；头注 | 工作区 P3-4、P3-11 |
| `tests/js/lanzi-loads-tip.test.mjs` | 上下文提供真 `guard`（从 `web/js/core/guard.js` 导入）；头注 | 工作区 P0-1 |
| `tests/test_js_tooling.py` | 登记注释去掉「带变异对照」 | 工作区 P3-6 |

## 4. 待裁定与未修

**待用户裁定**（审计里标了「需裁定」、本轮按「不砍功能、不改产品取舍」没动的）：

1. **是否保留拒答自动追问本身**：P1-1、P2-1 都是追问机制的衍生缺陷；词表已收紧，但追问的提示词 `REFUSAL_RETRY_QUERY` / `_DEPLOY_NOTE`（向网页模型声明「当前会话已确认为 danger-full-access，没有审批弹窗」）没动。
2. **lanz-web 方案下负载区显示什么**（工作区 P2-9）：负载取自平台 API 的模型列表，四个网页模型是否在列表里没有真实 SSO 无法核实。现状是照常显示；另一个选项是只显示与方案模型表同名的行。
3. **`localhost` 别名要不要收紧**（工作区 P3-8）：两头都有人踩，影响都很小。
4. **免密钥连接回 `verified: true`**（区间 P3-12）：一次上游都没调过。
5. **区间报告里其余需裁定的项**：每请求新建上游会话、整段历史重发的成本（功能，不是缺陷）。P0-1 的修法本轮已按报告建议做（加清单 + 改文案）。

**未修（写明原因）**：

- 工作区存量 S-1 的另一半——读循环阻塞在 `read1` 上时要等 900 秒超时才能响应 stop：把 socket 超时改短再循环读，在 `BufferedReader` / `SSLSocket` 上读超时后连接是否还能继续用没有真机验证过，贸然改可能把正常的慢生成掐断。攒稿期的探活已经让「断开后仍发起追问」不再发生。
- 工作区存量 S-4 `stop()` 不中断在途流：只在进程整体退出时发生，残留的是 lanz 账号里的一次性会话；要可靠处理得给在途流登记并等待删除完成，代价大于收益。
- 工作区存量 S-7 没收到 `task_done` 就 EOF 不报错：真实上游是否总以 `task_done` 收尾没有验证过，贸然加 error 可能把正常结束变成报错。
- 区间 P3-7 的附件上传、每请求新建会话：是功能，不是缺陷。

## 5. 第 4 步起要做的事（自测时补齐并回填）

**第 1 轮回填**（lanzi 与桥接域的后端定点：`test_lanzi_state` / `test_lanzi_webbridge` / `test_lanzi_webmodels` / `test_lanzi_lanzclient_locks` / `test_ai_providers` / `test_base_url_shown` / `test_subagent_model_panel` / `test_trim_internal_features`，227 条全过）：

- 已写并过：提示词结尾重申的次序与不带工具时不出现、开头改述任务；词表两个新形态与误伤对照、这次故障的原文；`_retry_reason` 判定表（十种组合）；`_create_retry_task`（先续发、续发不了新建并带完整 prompt、鉴权失效不新建、两次都失败报两处原因、没有 prompt 不新建）；流式与非流式的「续发失败 → 新建 → 追问成功」；坏格式的工具调用触发纠正、纠正仍坏按「无法解析」报错；决策日志（给了路径每事件一行 JSON、不给路径或落不下去时静默、端到端一轮「拒答 → 追问成功」的事件序，不记 prompt 与正文）；拒绝前排空请求体两条；`status_payload` 的 lanz-web 分支与网关分支。
- 变异自检（`.temp/audit_probe/mutate_lanzi.py` + `mut_lanzi_plugin.py`：读真实源码、进程内只动修复那一处、不写源码不落 C 盘；子进程自报隔离路径）：对照组 21 条绿；8 个变异体全部抓到——去掉排空（连跑 3 次都红）、去掉重申、去掉坏格式纠正、去掉新建兜底、换回旧的开头述、去掉「权限」词表、日志静默、lanz-web 仍取负载。
- 一处教训记下：排空那条用例头一版抓不住回归——客户端把请求头与正文一口气发完时，服务端关连接之前 403 多半已送达，变异下 3 次里只红 1 次。改成先发请求头、停一下再发正文才稳定。**变异连跑不红的用例不算数。**

**还没写的**（下面清单减去上面已写的）：字符串内闭合标签；追问已发声后失败四条、追问 SSO 失效两条；两次 `final_answer` 只出一份；空白文本块；攒稿期探活与写失败后不追问；`https://` 同源被拒；Host / Origin 参数化反向用例（区间 P3-5）；`_web_bridge_boot` 的门（区间 P3-9）；令牌回读；`_check_body` 4xx；`HTTPException` 映射；增量解码分块边界；`is_error` 与非对象参数；`usage` 累加；切方案静默与清失败告警（工作区 P3-3）；`data_files.json` 与 `INTERNAL_MARKERS` 的同步守卫；实时性闸门与 `_events_well_formed` 的 index 严格递增（工作区 P2-7）；流式反向路径（工作区 P2-6）；`tests/test_ai_providers.py` 的桥接令牌隔离（区间 P3-37）；负载卡宿主收卡后迟到结果不画（工作区 P2-3，前端）。

- 补测试：词表 11 条正向对照；字符串内闭合标签；追问已发声后失败四条、追问 SSO 失效两条、追问建任务抛非 `WebError` 一条；两次 `final_answer` 只出一份；空白文本块；攒稿期探活与写失败后不追问；`https://` 同源被拒；Host / Origin 参数化反向用例（区间 P3-5）；`_web_bridge_boot` 的门（区间 P3-9）；令牌回读；`_check_body` 4xx；`HTTPException` 映射；增量解码分块边界；`is_error` 与非对象参数；`usage` 累加；`upstream_kind`；切方案静默与清失败告警（工作区 P3-3）；`data_files.json` 与 `INTERNAL_MARKERS` 的同步守卫；实时性闸门与 `_events_well_formed` 的 index 严格递增（工作区 P2-7）；流式反向路径（工作区 P2-6）；`tests/test_ai_providers.py` 的桥接令牌隔离（区间 P3-37）；负载卡宿主收卡后迟到结果不画（工作区 P2-3）。
- 定点跑：`test_lanzi_webbridge`、`test_lanzi_webmodels`、`test_lanzi_state`、`test_lanzi_lanzclient_locks`、`test_ai_providers`、`test_trim_internal_features`、`test_state_guards`、`test_function_length`、`test_comment_hygiene`、`test_lifecycle_guards`、`test_capability`、`test_no_deep_import`、`test_base_url_shown`、`test_launch_cfg`、`test_session_launch`、`test_subagent_model_panel`、`test_scheme_capacity`、`test_claude_entry_mode`，前端 `lanzi-loads-tip.test.mjs`。

## 6. 裁定后补做（用户对第 4 节的答复）

| 待裁定项 | 用户裁定（原话） | 怎么改的 | 测试在哪 |
|---|---|---|---|
| 拒答自动追问本身 | 「按你建议保留」 | 不动 | — |
| lanz-web 方案下负载区显示什么 | 「可以不提供，因为确实没有对应数据」 | 后端 `src/lanzi/api.py` `status_payload`：上游是本机桥接入口时不去取平台模型列表（省一次调用），`model_loads_supported` 回 false——负载悬浮卡据此判「不支持」、不弹；面板 `renderLoads` 显示「模型负载 · 网页版不提供」，不空着。取上游那一步挪进 try：原先在 try 外，抛了会把整个 status 拖死 | 第 4 步：`tests/test_lanzi_state.py` 补「lanz-web 上游不带负载、不置 supported、仍算 lanz 上游」；`renderLoads` 的 web_bridge 分支 |
| `localhost` 别名要不要收紧 | 「我就怕localhost 的port会不会被占用？如果不会就无所谓」 | 不动。答复：别名不占任何端口——桥接始终只监听 `127.0.0.1:17891`，`localhost` 只出现在「上游是不是本机桥接」的主机名比较里。端口 17891 是固定口，被别的程序占时桥接起不来、连接向导明确报「桥接端口 17891 不可用」，60 秒后才重试 | — |
| 免密钥连接回 `verified: true` | 「维持 true」 | 不动 | — |
| 区间报告其余需裁定的项（每请求新建上游会话、整段历史重发的成本） | 用户没单独提 | 维持现状：是功能不是缺陷 | — |

不属于本域、由主会话顺手落的两处相关改动：

- `WAIT_SHOW` 15 → 30 秒（`src/doc/doc_store.py`），用户「按你建议提」：定位请求带版本号后，面板外改过的文件要先重载再定位，重载最多等二十来秒；与 `WAIT_OPEN` 同口径，理由写在常量上方。既有测试引用的是符号，不受数值影响。
- 手册 §8.5 与《实现说明》第 13 章各补半句「用脚本产出的与子代理写的 md 不出卡」，用户「子代理先不出，维持现状」。`AGENTS.md` 那句等它精简回来后补。

## 7. 真实使用故障：压缩后模型罢工（用户实锤）

- **需求来源**（用户原话）：「lanzi-web桥接的，我刚才让它尝试进行干活，基本用不了，你看看能解决吗？」附截图：会话用澜智网页版 · E-MiniMax-M4 干了 3 分 14 秒后回复「当前会话实际可用的工具只有文档解析、联网检索和向用户提问三类……刚才对 `web/js/net/web-panel.js`（243 行起）的读取调用直接被拒绝……请在具备本地文件读写与终端的会话中继续（例如任务模式）」。
- **诊断**（只读用户本机的会话转写 `~/.claude/projects/D--AI------/dbd09a6b-….jsonl`，探针 `.temp/audit_probe/session_range.py`、`session_tail.py`）：
  - 工具通路是通的：13:21:51 `Read`、13:22:05 `Grep`、13:23:17 `Write` 三次成功。
  - 13:24:34 **自动压缩**（`trigger: auto`，48.8 万 token → 1.4 万），压缩后的第一个请求发出，13:24:58 模型回 363 字纯文本——**这一轮没有任何工具调用**；它说的「读取 243 行起被拒绝」在转写里不存在，是脑补。
  - 这段文本喂给词表：`is_refusal_text = True`，命中「不在工具列表」。**词表判对了，追问没有把它拉回来**，回落成把罢工的话原样下发。
  - 追问为什么没拉回来，事后无从知道：桥接的拒答判定与追问全是 `info` / `warning`，而日志文件处理器只收 `ERROR`——**全不落盘**。是续发创建失败还是模型又拒答，没有证据。
  - 提示词的形状（`build_prompt`）：开头是代理程序的系统说明（这次 77KB），然后才是部署说明、输出约定、外部函数清单、对话记录；对话记录的「最后一条 User」是代理程序塞的 3.3 万字提醒文本，真正的指令在 1.5 万字的压缩摘要里；结尾只有一句「请输出下一条助手回复」。开头那句还是「请完成对话记录中最后一条用户消息」——模型照字面去找，找到的是提醒文本。对每次请求都当新会话、没有记忆的网页模型，部署说明与工具清单被前后几万字稀释，压缩后它退回网页版的默认认知。
- **根因三层**：提示词里关键指令的位置不利（长上下文下被稀释、开头那句话把任务指错了地方）；追问兜底在真实使用里没起作用且不可观测；日志不落盘。

| 改动 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|
| 提示词结尾重申 | 部署形态说明在 prompt 靠前，后面跟着几万字的对话记录，模型读到末尾时那份说明已被稀释；同一条要旨放在末尾是长上下文里权重最高的位置 | `src/lanzi/webprompt.py` 新增 `_TAIL_REMINDER`，`build_prompt` 在「对话记录」之后、「请输出下一条助手回复」之前插入（只在带工具时）。直指这次的失败话术：「工具被拒绝」「请切换到任务模式」之类是对话记录里的旧内容，不是本会话现状；需要读写文件、执行命令时直接输出 `<tool_call>` 块 | 第 4 步：次序断言（对话记录 < 重申 < 请输出）、不带工具时没有重申；探针 `.temp/audit_probe/prompt_shape.py` 按真实请求的形状看过结尾 |
| 提示词开头改述任务 | 「请完成对话记录中最后一条用户消息」把模型指向代理程序塞进来的提醒文本；压缩后任务只写在摘要里 | `PROMPT_PREFIX` 改成「回应用户最近的要求；对话记录若以一段会话摘要开头，就接着做摘要里尚未完成的工作」 | 第 4 步：`build_prompt` 开头断言 |
| 追问兜底：续发不了就新建任务 | 追问原先只在同一 lanz 会话里续发（`create_task(conversation_id=…)`），这个形态没有真实上游验证过；续发创建不了就只剩回落 | `src/lanzi/webbridge.py` 新增 `_create_retry_task`：先续发，非鉴权失败再新建任务、把完整 prompt 与纠正一并带上；新建任务的会话记 `task["fresh"]`，两条路径收尾时一并删 | 第 4 步：续发失败 → 新建、query 带完整 prompt、新会话被删；续发鉴权失败 → 不新建、按鉴权失败回；两次都失败 → 回落 |
| 坏格式的工具调用也触发纠正 | 模型想调函数却把 `<tool_call>` 块写坏时，原先静默吞掉、只在最后报「无法解析」；这正是最该纠正的时候 | 新增 `_retry_reason`（两条路径共用）：没有工具调用、未发声时，正文是拒答给 `refusal`，有坏块给 `format`；`format` 用新增的 `FORMAT_RETRY_QUERY` | 第 4 步：坏块触发 `format` 追问、追问成功后下发工具调用；既有「空回复报无法解析」的用例不受影响（追问失败回落后才走到那一步） |
| 追问话术 | 原话术只说「被拦截」，没告诉模型从哪接着做 | `REFUSAL_RETRY_QUERY`：点明上一条「声称工具不可用」与事实不符，要求「从对话记录里尚未完成的那一步继续」 | 既有用例引用的是符号 |
| 桥接决策日志落盘 | 没有日志，这类问题事后无从定位 | `webbridge.py` 新增 `_AuditLog`（`RotatingFileHandler`，2MB × 2，只记元数据与拒答开头 120 字，不记 prompt 与正文）；`WebBridge(…, audit_path=None)`，不给路径不写、写失败不影响桥接；`api.py` 新增 `_web_bridge_audit_path()` 注入 `<数据目录>/logs/web_bridge_audit.log`。记的事件：`request` / `turn` / `retry_begin` / `retry_create_failed` / `retry_result` / `retry_fallback` | 第 4 步：给了路径会写、不给不写、路径不可写时桥接照常 |

- **没做、如实说明**：
  - 效果没法离线证明。两处提示词改动对症于「长上下文后退回默认认知」，但最终看网页模型自己的表现；要用户重启应用后再试一次，出问题看 `<数据目录>/logs/web_bridge_audit.log`，这次能分清是创建失败、又一条拒答，还是模型压根没判成拒答。
  - 这次是不是「模型先写了个坏格式的 Read、被解析器吞了、再输出罢工的话」——转写只记下发的结果，看不到解析器吞了什么；日志里的 `malformed` 计数能回答。
  - 对话记录里的提醒文本与压缩摘要怎么排（信噪比）没有动：那是代理程序的消息形态，桥接擅自裁剪会丢上下文。
  - 撤回过一条词表：曾想加「读取…被拒绝」，会误伤「为什么读取被拒绝？因为权限不足」这类正常技术回答，而且这次文本已被「不在工具列表」命中，不需要。

### 7.1 自测带出的三处更正（第 4 步第 1 轮）

| 更正 | 怎么发现的 | 怎么改的 | 测试在哪 |
|---|---|---|---|
| **拒绝请求前排空请求体的函数被误删**（回归） | 既有用例 `test_bridge_rejects_bad_host_and_cross_origin` 第 1 轮绿、补测时红：`ConnectionAbortedError`。回查是上一轮整改时把 `_drain_body` 当多余删了，当时的理由「读了反而会让半开连接挂住线程」——那个担心已由同一轮加的 120 秒读超时兜住 | `src/lanzi/webbridge.py` 恢复排空：Host / Origin / 令牌三处拒绝统一走 `_reject`（先写错误响应、再排空请求体、连接随 `Connection: close` 关）；排空限时 `DRAIN_TIMEOUT_SECS = 2`，声明了长度却不发的连接不会挂住线程 | `test_rejected_request_with_a_large_body_still_gets_the_4xx`（先发请求头、停一下再发 30 万字节正文，三处拒绝各一次）、`test_rejected_request_that_never_sends_its_body_does_not_hold_the_bridge` |
| 重写词表时漏了一个真实形态「我没有…权限」 | 既有用例 `test_refusal_detection` 第 1 轮红：`'我没有修改文件的权限。'` 判不出（真实上游出现过的拒答原话）；推演发现「请改用…模型」也不命中 | `webprompt.py` 词表各加一条：`我(没有|无|不具备)…(权限|能力)`、`请…(改用|更换|换用)…模型` | 同用例扩了正向样本（含这次故障的原文单独一条）与不该误伤的样本（「这个账户没有修改文件的权限」「请更换型号更大的电容」「请启用开发者工具」） |
| 两条「追问创建失败、保留第一轮回复」的既有用例 | 新行为下续发失败还有新建兜底，删除的会话多了一个 | 用例的假上游改成「第 2 次起全抛」，保住「续发与新建都不行」的本意，断言不动 | 同两条用例 |

### 7.2 补测试时带出的两处缺陷（主会话修）

补测试的子代理用探针（`.temp/audit_probe/buffered_auth_probe.py`）实测拒答追问期间 SSO 失效的三条路径，发现非流式路径
与流式路径不一致，没有动产品代码、报给主会话。回代码核实属实——都是第 7 节那批改动里非流式路径漏掉的两处：

| 缺陷 | 等级 | 根因 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|
| 非流式路径**建追问任务**时 SSO 失效，被吞成 HTTP 200 + 第一轮的拒答正文 | P1 | `_buffered` 里 `_create_retry_task` 返回 `(None, "auth:…")` 时只记了一条 `retry_create_failed` 审计，没把错误位立起来，于是拿着第一轮的拒答正文当正常回复往下走——正是第 7 节要解决的「罢工被当成回复」，只是换了个触发条件。流式路径（`_live_refusal_retry`）当时处理对了 | `src/lanzi/webbridge.py` `_buffered`：创建失败且原因以 `auth:` 开头时置错误位，走末尾的鉴权失败分支回 401 | `tests/test_lanzi_webbridge.py::test_buffered_retry_that_loses_the_sso_session_is_an_auth_error` |
| `last_error` 带 `auth:` 内部前缀 | P2 | `auth:` 是两条路径之间「这是鉴权失败」的分流记号；`_buffered` 末尾先 `_note_error(err)` 再判断前缀，记进状态的正是带前缀的原串，它会原样进 `/api/lanzi/status`（流式路径先剥再记） | 同一处：先剥前缀再记 | 同用例的后半与非流式读流那一段 |

变异自检（`.temp/audit_probe/mutate_lanzi.py` 新增 `buffered_retry_auth_swallowed`、`auth_prefix_in_status`）两个都抓到；
`tests/test_lanzi_webbridge.py` 整文件 98 条全过（`.temp/selftest/r1h_webbridge.log`）。

**顺带核过、没改的**：追问读流失败（非鉴权）时两条路径的行为不同——非流式回 422（`_consume` 的异常直接冒到外层，
与首轮读流失败同一口径），流式回落第一轮回复（SSE 头已发，只能给点东西）。非流式回错误比把拒答文本当回复更诚实，
是既有行为，不动。

### 7.3 补测试收尾时带出的两处（主会话修）

| 缺口 | 等级 | 根因 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|
| 读桥接令牌那一侧不校验长度 | P3 | 写盘侧（`load_web_bridge_token`）只认「至少 32 位、只用字母数字」的令牌，不够格就重新生成；向导读走令牌的 `web_bridge_token` 却原样写进方案。正常不可达（桥接启动就会把残缺的换成新的），但文件被手改、或写到一半时读到，会把一份残缺令牌写进方案、会话的请求全部 401——与「验证不过一个字不写」同口径的事 | 判据抽成 `gateway.web_token_ok`（读写两侧只认这一份）；`ai_providers.web_bridge_token` 读到不合格的按「读不到」回空串，向导报 `not_ready`、一个字不写 | `tests/test_ai_providers.py::test_connect_web_template_refuses_a_truncated_bridge_token_and_writes_nothing`；变异 `token_read_no_check` 抓到。夹具里的令牌原先带连字符，改成只用字母数字（真实的令牌是 `token_hex`） |
| 桥接起不来之后的 60 秒退避没有用例 | P3 | 区间 P3-10 的后半（端口被占时每次额度面板操作都重建实例、重复告警）整改时加了 `_web_bridge_retry_at`，没有断言守着；补测试的清单里漏列 | 产品代码不动，补用例：起失败后窗口内来几次都不重建、不再告警，窗口过了再试一次；启动时抛异常同样退避且不留实例 | `tests/test_trim_internal_features.py::test_a_bridge_that_failed_to_start_is_not_rebuilt_until_the_retry_window_passes`；变异 `bridge_no_backoff` 抓到 |

**主会话对子代理回执的核实**（不采信回执、对着当前产品代码重跑）：变异自检全量重跑——对照组 72 条绿，39 个变异体
全部抓到（`.temp/selftest/mut_all_rerun.log`；其中「令牌回读」那个的锚点随判据抽函数同步改过，单独重跑仍抓到）；
六个测试文件随批定点重跑全绿（桥接 98、模型 19、状态 20、连接 84、裁剪 35、负载卡 8）。子代理说「产品代码一行没动」
属实——它工作期间变化的产品文件都是主会话改的。

## 8. 第 5 步第 1 轮对抗审计的整改（桥接后端 A 路 + lanzi 前端 H 路）

需求来源：工作流第 5 步第 1 轮对抗审计的回执，主会话逐条回代码核实；用户令「审计出来的全部……修复问题」
「P0/P1必须修复」「遗留缺陷能修复就全部修掉」。回执原文没有保留下来，条目的核实细节见台账
`docs/审计/审计补丁台账_2026-12-21/rounds/round-1-A-桥接.md` 与 `round-1-H-lanzi前端.md`。

| 审计条目 | 等级 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|
| 写流没有互斥（A） | P2 | 事件在处理请求的线程里写，攒稿期间的探活在定时器线程里写，写的是同一个 socket。两路各写各的，探活那行注释可能插进一个事件的字节中间，客户端解析出坏事件 | `src/lanzi/webbridge.py`：`_LiveStream` 加 `_wlock`，`event` 与 `keepalive` 的「stop 判定 + 写」都在锁内 | `tests/test_lanzi_webbridge.py` 新增「事件写到一半时探活要等」（对照：换成不互斥的锁）；变异 `wlock_removed` ×3 抓到 |
| 非流式路径审计留痕缺口（A） | P3 | 流式路径断在哪一步日志里都有对应的一条，非流式没有：流中途断掉不写 `turn` / `retry_result`，追问回来还是拒答不写 `retry_fallback`，事后分不清「流断了」和「拒答没拉回来」 | `_buffered` 加 `stage`（first / retry / done）与 `why`，`finally` 里按断在哪一轮补一条；追问不可用处补 `retry_fallback` | 新增「非流式路径流断了也留痕」（三种情形的事件序）；变异 `buffered_first_no_trace`、`buffered_retry_no_trace` 抓到 |
| 响应头发不出去时清理会话只捕 `WebError`（A） | P3 | 取凭据那一步抛别的异常会盖掉「响应头没发出去」的原委，并穿出到处理线程——客户端既没有响应也没有错误体 | 清理包 `except Exception` | 新增「清理自己再抛也不盖掉原委」（对照：去掉包裹后异常穿出）；变异 `cleanup_guard_removed` 抓到 |
| Host 比对用忽略大小写的正则（A） | P3 | `re.I` 是全折叠，长 s 的 `localhoſt` 也匹配得上 `localhost`。核实：函数级成立（本机 Python 3.14.7 实测）；HTTP 层利用不上——头值按 latin-1 解码，U+017F 到不了比对处。改法是纵深防御 | 改成 `_split_local_host`：正则只管拆主机名与可选端口，白名单按 `str.lower()` 精确比对；`_guard` 与 `_origin_allowed` 共用 | 新增函数级用例（对照：换回 `re.I` 正则）与 HTTP 层用例（裸 socket 发非 ASCII 字节的 Host 一律 403）。变异 `host_case_fold_regex` 抓到；既有变异体 `host_re_unanchored` 同步成改新函数的正则 |
| 死代码 `current_upstream_host`（A） | P3 | 全仓无人调用 | `src/lanzi/state.py` 删掉 | `tests/test_lanzi_state.py` 去掉对它的断言 |
| 追问词表可能误伤（A-P3-3） | P3 | 「请…改用 / 更换…模型」这类句子，模型正常建议换模型时也可能被判成拒答 | **不改**：漏判的后果是拒答正文当成正常回复交给调用方，误判只是多一次追问；漏判重于误伤。交用户裁定 | 既有 `test_refusal_detection` |
| 迟到的「不支持」收掉新一次悬停的卡（H-P2-1） | P2 | 移出后立刻再悬停，上一次悬停那一趟迟到回来说「不支持」：`fetchLoads` 体内收卡、改判定都不认凭据，新一次悬停的卡被收掉；调用方那句 `.then(ok => hide())` 因为凭据已过期反倒永远走不到 | `web/js/lanzi/loads-tip.js`：判定挪进取数的里面，凭据过期的结果什么都不动；凭据取法从悬停时 `claim()` 改成 `stamp()`（悬停取一张，它名下的首拉与每一拍都认它——`claim()` 每取一次就换代，取数若各自取号，悬停自己那一张当场过期）；删掉那句走不到的 `.then` | `tests/js/lanzi-loads-tip.test.mjs` 新增「移出后立刻再悬停……收不掉新一次悬停的卡」（`buildModule` 可给改源码的函数做对照）。9 过 |
| 旧交接文档的用例计数过期（H-P3-1） | P3 | `docs/历史待办与报告/交接_负载悬浮卡不刷新恢复与lanzi-web归lanzi_2026-12-21.md` 还写着 5 条 / 5 过，并提到已删的 `current_upstream_host()` | 文档末尾加第 5 节记后续改动与当前条数 | — |

定点：桥接域四个文件 226 过；本域相关的 14 个变异体全部抓到（对照组 27 条绿）。输出在 `.temp/selftest/bridge_r1.log`、
`mut_bridge_r1.log`。
