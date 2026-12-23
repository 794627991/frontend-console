# 01 · ZCode CLI 事件协议与长期驱动方式调研

> 只读调研，未改任何源码、未构建、未跑测试。每条结论标注【源码】或【文档】。
> 路径缩写：`ZC/`=`D:\AI_PROJECT\zcode\`；`cli/`=`ZC/apps/zcode-cli/packages/cli/`；
> `bootstrap/`=`ZC/apps/zcode-cli/packages/bootstrap/src/`；`contracts/`=`ZC/apps/zcode-cli/packages/contracts/src/`；
> `core/`=`ZC/apps/zcode-cli/packages/core/src/`；`shared/`=`ZC/packages/shared/src/`；
> `v4/`=`shared/zcode-protocol-v4/`；`docs/`=`ZC/apps/zcode-cli/docs/`；`FC/`=`D:\AI_PROJECT\frontend-console\src\harness\`。
> ZCode 版本：`package.json` 4.2.0，Apache-2.0，Node >= 24（`ZC/package.json:2-3,135,158`）。

## 0. 结论速览

| 问题 | 结论 |
| --- | --- |
| 有无 `--input-format stream-json` 持续 stdin 多轮 | **没有**。`-p` 一进程一回合（外加后台通知回合），`runPrompt` 只调一次 `submitPrompt` 就退出 |
| `-p` + `--output-format stream-json` | stdout 逐行 NDJSON：每条会话事件一行（**不过滤**），最后一行 `type:"result"` |
| `app-server` | **stdio NDJSON** 上的 JSON-RPC 式协议，legacy `session/*` 与 V4 `v4/*` 并存；定位是 Desktop 的**私有** agent server，依赖 Host 推 Provider 配置、应答权限/凭据 |
| 运行中中断 | `-p`：只能发信号（杀进程）；`app-server`：`session/stop`（或 V4 `stop` 命令），不杀进程 |
| 杀进程后 | 后台任务与子代理**不续命**；下次 resume 向模型注入「上个 runtime 意外退出、Agent 随之停止」提醒 |
| `--resume` 恢复 | 模型可见上下文、mode、标题、todo、goal、compact 时间线、读文件状态；**不**恢复运行态、待答权限、排队输入 |
| 持久化 | SQLite `~/.zcode/cli/db/db.sqlite`，真相是 `message`+`part` 两张表；**没有事件表**，事件流只在内存 |
| 推荐 | 近期走 (a) 一轮一进程 + `--resume` + stream-json（与本工程现行「杀进程即中断、--resume 复活」同构）；要常驻多轮/原地中断/权限问答再评估 (b) 或改源码 |

---

## 1. 非交互 `--prompt` + `--output-format stream-json`

### 1.1 入口与参数【源码】

- 全局参数表 `cli/src/arguments.ts:7-116`，`strict: true`（:117）——未知参数直接报错并打帮助退出 1（`cli/src/run.ts:372-381`）。
- `--output-format` 只认 `text|json|stream-json`（`run.ts:131-144`）。
- `--prompt` 缺省权限模式 **yolo**（`run.ts:53,643`）；`--resume <id>` 与 `--continue` 互斥（`run.ts:438-445`）。
- `--stdio` 只在参数表登记（`arguments.ts:87-89`），`run.ts` **从不读取**——`app-server` 恒走 stdio。
- `--resume` 的值原样当 sessionId 用，不做校验（`cli/src/resume.ts:12-14`）；`--continue` 取当前目录最近会话（:16-29）。

### 1.2 一次 `-p` 的生命周期【源码】

`cli/src/prompt-command.ts`：
1. `createApp({sessionId, resume: sessionId!==undefined, runtimeConfig:{mode, modelStreaming:"on", ...}})`（:246-282）。resume 是**惰性**的：首次 `submitPrompt` 的执行边界才 `resumeFromStore`（`bootstrap/app/create-app.ts:726-781`）。
2. 挂常驻订阅 `subscribeEvents({onSessionEvent: observer.observe})`（:334-335；订阅只加入 sink 集合、不回放，`core/runtime/methods/config.ts:166-171`）。
3. `app.submitPrompt(text|{text,attachments}, {abortSignal, onEvent?})` **只调一次**（:337-352）。
4. `waitForHeadlessSettle`：等后台任务（Agent / Bash / workflow）与通知回合全部结束，**不设超时**（`cli/src/headless-workflow.ts:314-329`）。
5. 摘订阅 → 写 `result` 行 → 退出 0（:374-416）。

### 1.3 一行 NDJSON 的信封【源码】

`bootstrap/zcode-protocol/session-mapper.ts:320-336`（`mapSessionEvent`）：

| 字段 | 来源 |
| --- | --- |
| `eventId` | `event.id`（随机 UUID，`contracts/events/session.events.ts:1342`） |
| `sessionId` | `event.sessionId`；子代理原始事件的这里是**子会话 id** |
| `turnId` | 有才出现 |
| `seq` | `event.sequenceNumber`（内存序号，进程内单调） |
| `timestamp` | 毫秒整数 |
| `traceId` | 每条事件一个 UUID（:1347），**不是**回合级 id |
| `type` | 见 1.4 |
| `payload` | 见 1.5 |

`deliveryKind` 为 undefined，被 `JSON.stringify` 丢掉。内部事件基座：`contracts/events/session.events.ts:73-82`。

### 1.4 输出事件类型清单

`-p` 用的是 `mapSessionEvent`（**不带**协议过滤），除 dwf 进度外每条内部事件都出一行（`headless-workflow.ts:245-258`）。内部 90+ 种类型（`session.events.ts:84-193`）经 `mapSessionEventType` 收敛（`session-mapper.ts:1507-1559`）：

| 输出 `type` | 内部事件 | 备注 |
| --- | --- | --- |
| `session.resumed` | `session_resumed` | `--resume` 时为**流的第一行**（resume 在订阅之后、submit 之前执行） |
| `session.created` | `session_created` | 当前 live 运行时未见发射点，仅冷恢复合成（`bootstrap/zcode-protocol-v4/transcript-hydration.ts:1746`） |
| `session.titleUpdated` / `session.closed` | `session_title_updated` / `session_ended` | `session_ended` 同样未见 live 发射点（core/bootstrap 仅 mapper 与 reducer 引用） |
| `turn.started` | `turn_started` | payload 去掉 `isFirstMessage`（:398-404） |
| `turn.steerQueued` / `turn.steerDrained` | `turn_steer_queued` / `turn_steer_drained` | 运行中追加输入 |
| `turn.completed` | `turn_complete` | 含 `resultType:"cancelled"` |
| `turn.failed` | `turn_error` | |
| `message.upserted` | `user_message` / `assistant_message` / `system_message` | **三种消息同一 type**，靠 payload 形状区分 |
| `model.streaming` | `model_streaming` | 逐字增量与工具入参流 |
| `tool.updated` | `tool_call_scheduled/started/progress/result/error`、`tool_batch_complete` | payload 加 `kind: scheduled\|started\|progress\|result\|error\|batch`（:416-427） |
| `permission.requested` | `permission_requested` | |
| `permission.resolved` | `permission_resolved` / `permission_denied`（后者强制 `decision:"deny"`，:437-445） | |
| `checkpoint.created` / `rewind.triggered` | `checkpoint_created` / `rewind_triggered` | |
| `streamRecovery.updated` | `stream_recovery_*` 六种 | 断流恢复 |
| `session.updated` | **其余全部**（default 分支 :1556-1557） | 含 `model_request`（瘦身后只留 `messageCount/providerId/modelId/...`，:481-509）、`model_complete`（**完整**载荷）、`model_selected`、`background_task_*`、`subagent_spawned/message/stopped`、`compact_*`、`session_compacted`、`session_mode_changed`、`hook_run_*`、`interrupt/cancel/resume/error` 等 |
| `workflow.run.progress` | `dynamic_workflow_run_progress` | 仅 stream-json 的定型行，不带 `turnId`（`headless-workflow.ts:61-105`） |

### 1.5 关键载荷字段【源码】`contracts/events/session.events.ts`

| 事件 | 字段 | 行 |
| --- | --- | --- |
| `turn.started` | `turnNumber, input, messageId?, inputId?, executionKind?, attachments?, backgroundSource?("bash"\|"subagent"), originMeta?` | :522-567 |
| `turn.completed` | `response, tokenCount, usage?, toolCallCount, historyRoundCount?, duration, inputId?, resultType: success\|cancelled\|error_*` | :682-717 |
| `turn.failed` | `error{type,message,code?,attribution?}, turnPhase` | :700-708 |
| `message.upserted`(user) | `content, attachments?` | :719-722 |
| `message.upserted`(assistant) | `content, toolCalls?[{id,name,input}]`；**无 messageId、无 thinking** | :724-727 |
| `message.upserted`(system) | `type: init\|compact_boundary\|interrupted, content, compactBoundary?` | :739-743 |
| `model.streaming` | `delta, done, kind, assistantMessageId?, partId?, toolCallId?, toolName?, input?`；kind ∈ start/text_start/text_delta/text_end/reasoning_start/reasoning_delta/reasoning_end/tool_input_start/tool_input_delta/tool_input_end/tool_call/finish/error | :827-852 |
| `session.updated`(model_complete) | `content, usage, stopReason, contextWindow?, contextUsageBreakdown?, cacheHit?, toolCallCount?, querySource?` | :898-919 |
| `tool.updated` scheduled | `toolCallId, assistantMessageId?, toolName, input, dependencies?, parallelGroupIndex?, schedule` | :960-970 |
| `tool.updated` result | `toolCallId, result{success, content, error?, truncated?, display?, artifactPath?}, duration` | :1003-1011, :1263-1274 |
| `session.updated`(background_task_*) | `taskId, taskKind: bash\|subagent\|workflow, childSessionId?, toolCallId?, status: running\|completed\|failed\|timed_out\|cancelled\|spawn_error\|lost, command?, description?, pid?, outputPath?, outputTail?` | :1028-1078 |
| `permission.requested` | `requestId?, toolCallId, toolName, riskLevel, reason, input, optionsPolicy?` | :1106-1123 |
| `session.resumed` | `directory, interruptedToolCount, messageCount, partCount, recoveredCompactTimelineCount?, recoveredSteerInputCount?, resumedTodoCount?` | :207-215 |

消息 id 不在 `message.upserted` 里，只能从 `model.streaming.assistantMessageId/partId` 与 `turn.started.messageId` 取。

### 1.6 终止行 `result`【源码】`prompt-command.ts:393-416`

```
{type:"result", sessionId, traceId, turnId?, response, turnResponses?, usage?,
 eventCount, projection:{status, turnCount, totalTokenCount, contextUsed, contextWindow}}
```
- 结果行之后不再有事件行（:374-375）；多回合（通知回合）时 `response` 取最后一回合，`turnResponses` 给全部。
- 被中断时**不写**结果行，错误进 stderr（:366-368）。
- 测试契约：`cli/tests/output-format-stream-json.test.ts:88-115`。
- 【文档】`docs/usage/02-cli-reference.md:54-58`：stream-json 是 NDJSON，逐行 `JSON.parse`，未知事件类型保留原记录、不按固定事件数判成功；stdout 业务输出、stderr 诊断。

### 1.7 有无持续 stdin 多轮输入

**没有。**【源码】参数表无 `input-format`（`arguments.ts:7-116`）；`runPrompt` 全程不读 `ctx.stdin`；一次 `submitPrompt` 后即进入收尾。【文档】帮助文案 `-p, --prompt <text>  Run a single prompt`（`ZC/apps/zcode-cli/packages/i18n/src/locales/en-US.ts:31`）；`docs/usage/13-automation.md:38` 明确「不要使用未经解析器支持的 `--print`、`--model`、`--settings`、`--max-turns`、`--allowed-tools` 或 `--permission-mode`」。

`-p` 能触发的斜杠命令很有限：`/help`、`/login`、`/logout`、`/skill` 直接本地处理，`/expert`、`/goal` 走命令中心，其余未知名报 `Unknown command`（`prompt-command.ts:93-128,310-322,496-504`）。**`/compact`、`/model`、`/mode`、`/resume` 不能靠 `-p` 驱动。**

所以外部程序只有两条路：(a) 一轮一进程 + `--resume`；(b) `app-server` 长连接。

---

## 2. 长期驱动一个会话的路径

### 2.(a) 每轮 spawn `--prompt --resume <id> --output-format stream-json`

- 多轮 = 外部保存 `result.sessionId`，下一轮带 `--resume`（【文档】`docs/usage/06-sessions.md:5-16`）。
- 每轮是完整冷启动：建 app → 惰性 resume → 回合 → 等后台 → 退出。
- 同一进程内可以有多个回合，但都是**后台通知驱动**的（子代理/Bash/workflow 完成后 runtime 自驱），用户无法插入第二条输入。

### 2.(b) `app-server` / ZCode Protocol 长连接

**传输层**【源码】：stdio，一行一个 JSON（`JSON.stringify(message)+"\n"`），只按 LF 分帧（`bootstrap/zcode-protocol/transport.ts:138-156`；【文档】`ZC/docs/zcode-protocol.md:28`）。stdout 被进程级 console 边界独占（`cli/src/main.ts:44-49`、`cli/src/protocol-console.ts:10-20`）。没有 HTTP/WS/IPC 入口——`WebSocket 留给 cloud IDE/remote sandbox`（【文档】`docs/design/v2/zcode-protocol-agent-server.md:12`）。

**入口命令**：
- `zcode app-server`（`agent-server` 为别名，`run.ts:682-690`、`arguments.ts:121-135`）；可选 `--surface desktop|terminal`、`--cwd`。
- Desktop 实际拉起：`[zcode.cjs, "app-server", "--stdio", "--surface", "desktop"]`，env `ELECTRON_RUN_AS_NODE=1`，cwd=工作区（`ZC/packages/services/src/zcode-agent/zcodeAgentProcessManager.ts:371-380,432-439,498-501`）。

**消息形态**【源码】`shared/zcode-protocol/index.ts:460-507`：请求 `{id, method, params?, trace?}`、响应 `{id, result}`、错误 `{id, error:{code,message,data?}}`、通知 `{method, params?}`；全部 `.strict()`，多余字段回 `-32600`（`transport.ts:320-326`）。**无握手步骤**，`handleMessage` 直接分派（`bootstrap/zcode-protocol/server.ts:565-596`）。

**会话类方法**【源码】`server.ts:657-854`（legacy）+ `:660-793`（V4）：

| 能力 | legacy 方法 | V4 |
| --- | --- | --- |
| 建会话 | `session/create {workspace{workspacePath,workspaceKey}, mode?, model?, mcpServers?, toolDenylist?...}`（`index.ts:2031-2056`） | `v4/command type:"createSession"`（`v4/command.ts:91-128`） |
| 恢复会话 | `session/resume {sessionId, workspace?}`（:2059-2076） | 冷恢复随 `subscribe` |
| 列会话 | `session/list {workspace?, sessionIds?, limit?}`（:2079-2085） | `v4/sessionsIndex/reconcile` |
| 发消息 | `session/send {sessionId, content, ...}` → 立即 ACK `{accepted:true}`，回合后台跑（`server-operations.ts:2294-2401`） | `v4/command type:"sendText" {text, requestedDelivery?: startNow\|queue\|guide}`（`v4/command.ts:142-201`） |
| 中断 | `session/stop {sessionId}` | `v4/command type:"stop" {expectedForegroundExecutionId?}`（:211-214） |
| 取消后台 | `session/cancelBackgroundTask {sessionId, taskId}` | `cancelBackgroundWork {workId}`、`stopSubagent {taskId, executionId}`（:215-220,363） |
| 权限应答 | 反向请求 `interaction/requestPermission` → 客户端回 `{decision: allow\|deny\|escalate\|modify, modifiedInput?, permissionUpdates?}`（`server-operations`… 见 `bootstrap/zcode-protocol/interaction-broker.ts:104-140`、`shared/zcode-protocol-legacy-types.ts:67-74`） | V4 `resolveInteraction {interactionId, answer}`（`v4/command.ts:318-330`） |
| 用户输入 | 反向请求 `interaction/requestUserInput` | 同上 |
| 订阅事件 | `session/subscribe {sessionId, deliveryKind, afterSeq?, includeSnapshot?}`（`index.ts:1966-1973`） | `v4/conversation/subscribe`（topic `conversation/<sessionId>`）→ snapshot + delta |
| 读历史 | `session/messages`（:2138-2147）、`session/read`、`session/events` | `v4/conversation/rowsRange` |
| 关闭 | `session/close {sessionId}` | `deleteSession` |
| 其他 | `fork`、`compact`、`setModel`、`setMode`、`setThoughtLevel`、`session/subagents` | `forkAssistant`、`compact`、`switchModelConfig`、`switchCollaborationMode`、`editUserQuery`、`retryTurn`、队列族命令 |

**事件流格式**：
- legacy：订阅后服务端推 `{method:"session/event", params:<ZCodeSessionEvent>}`（`server-operations.ts:3619-3632`）。**必须先 `session/subscribe` 设 `deliveryKind`**，否则事件不出（:2272, :3558）。
- 该流经过两层裁剪（`session-mapper.ts:358-393`）：丢 `streaming_tool_ledger_updated`、`dynamic_workflow_run_progress`；`model_streaming` 只放行带非空 delta 的 `text_delta/reasoning_delta` 与 `tool_input_*`/`tool_call`；相邻 delta 还会被合批（`server-operations.ts:3559-3584`）。协议 `seq` 重新连续编号，不等于内部序号（:722-727）。
- **子代理原始事件不走 `session/event`**：`event.sessionId` 不等于父会话的被转去 V4 网关后直接 return（:3519-3530）；父流里只有镜像事件（`tool.updated` 带 `source:"subagent", agentId, childSessionId, childToolCallId, parentToolCallId`，`core/subagent/tool-event-mirror.ts:38-83`）。
- V4：`v4/conversation/frame` 下行帧（snapshot / delta），按 seq 连续应用（`v4/transport.ts:440-458`；【文档】`ZC/docs/zcode-protocol.md:30-50`）。命令信封 `{commandId, clientId, sessionId, baseRevision?, baseLogEpoch?, type, payload, issuedAt, workspace}`，ACK `accepted|rejected|stale|duplicate|noop|failed`（`v4/command.ts:440-458,570`）。

**app-server 的宿主依赖**（外部 harness 必须补的洞）【源码】：
1. Provider 账号配置由 Host 推：`app-server` 启动 Registry 时**不带** `standalone`（`bootstrap/zcode-protocol-entrypoint.ts:247-252`），账号源初始为 fail-closed（`ZC/packages/provider-node/src/provider-registry-runtime.ts:41-52`），等 `provider/updateAccountConfig`（`bootstrap/app/process-provider-registry-runtime.ts:163-170`）。个人 API-Key provider 走磁盘个人配置文件，不走这条（注释「普通 API 不进入此端口」，`bootstrap/zcode-protocol/provider-runtime-headers.ts:24-29`）——**需实测**。
2. 账号型鉴权每次模型请求前反向要头：`interaction/requestProviderRuntimeHeaders`，180s 超时（`provider-runtime-headers.ts:16-99`）。
3. 凭据加解密只委托 Host：`interaction/requestCredentialCipher`，无应答则 `CREDENTIAL_SECURE_STORAGE_UNAVAILABLE`（`zcode-protocol-entrypoint.ts:569-599`）。
4. stdin EOF 即退出（100ms 排空，`transport.ts:28,158-173`；`cli/src/protocol-lifecycle.ts:43-46`）——Python 端必须常驻写端。
5. 回合进行中再发 `session/send` 被拒 `-32010`（`server-operations.ts:2305-2314`）——排队要自己做或用 V4 队列。

**协议稳定性**：【文档】`docs/design/v2/zcode-protocol-agent-server.md:5`「只把 zcode-cli 作为私有 agent server 集成」；`ZC/docs/zcode-protocol.md:3,162`「旧 session schema 只服务尚未删除的兼容调用，不是新增功能入口」「只能缩减兼容面」。`session/send|stop|cancelBackgroundTask|fork` 在方法表里已标 `@deprecated`（`shared/zcode-protocol/index.ts:4445-4457`）。

### 2.(c) Desktop 怎么用这层

- 安装包自带 CLI bundle：`D:\AI\Zcode\resources\glm\zcode.cjs`（16 MB），`.node-bundle-meta.json` 写明 `source: apps/zcode-cli/packages/cli/dist/zcode.cjs`、`runtime: electron-node`；同目录 `packages/` 是内置插件，`node-runtime/npm`。
- bundle 内含 `"app-server"`、`"agent-server"`、`"--stdio"` 字面量（grep 计数 7 / 6 / 1），与源码入口一致。
- 链路：Renderer →（MessagePort RPC）→ Host Process →（stdio NDJSON）→ `zcode-cli app-server`（【文档】`ZC/docs/zcode-protocol.md:15-26`、`ZC/docs/architecture/communication-protocol-layers.md:129-139`）。每个 workspaceKey 最多一个 CLI 进程（`ZC/docs/zcode-protocol.md:99-113`），多会话共用同一进程。
- `packages/server`（`zcode-server`）是另一层：给远程 Host 用的 `@zcode/rpc` 二进制 RPC（VSBuffer/SocketProtocol，`ZC/packages/server/src/stdio.ts:20-45`），不是文本协议，与本调研无关。

### 2.(d) 能力边界对照

| 能力 | (a) 一轮一进程 | (b) app-server |
| --- | --- | --- |
| 多轮对话 | 每轮冷启动 + `--resume` | 常驻，同一会话连续发 |
| 运行中中断 | 不能，只能杀进程 | 能：`session/stop`，会话回到 idle，进程不死 |
| 交互权限 / AskUserQuestion | 不能：headless broker 全拒（仅放行 CreateWorkflow，`headless-workflow.ts:31-51`），只能 `--mode yolo` | 能：反向请求由宿主应答 |
| 多会话并发 | 多进程，共用同一 SQLite；不要用 `--continue`（`13-automation.md:77`） | 单进程多会话（`server.ts` 的 `context.sessions`） |
| 事件流完整度 | **最全**：全部内部事件 + 子代理原始事件（子运行时把 raw 事件推给父 sink，`core/runtime/methods/subagent.ts:455-501`）+ 镜像事件 | 裁剪 + 合批；子代理原始事件需另订阅子 topic |
| 断线续传 | 无（每轮独立） | `afterSeq` / V4 `resync` |
| 版本耦合 | 只依赖 CLI 文档化的自动化面 | 私有协议，随版本变；Desktop 自带 bundle 锁版 |
| 额外宿主义务 | 无 | Provider 配置、鉴权头、凭据、权限应答、保活 stdin |

---

## 3. 中断 / 取消语义

### 3.1 `-p` 模式

- **无 stdin 通道**，只有信号：win32 监听 `SIGINT|SIGTERM`，posix 加 `SIGHUP`（`cli/src/shutdown.ts:93-95`）；收到后 abort 回合 → 限时清理 → 退出码 129/130/143（:6-10,54-64）。
- 中断时不写 `result` 行，stdout 无结果、错误进 stderr（`prompt-command.ts:366-368`）；等待循环见到 abort 立即返回（`headless-workflow.ts:323-328`）。【文档】`13-automation.md:65` 同述。
- 进程内优雅取消的落点（信号到达时能否在退出前写完 stdout，**需实测**）：取消发 `turn.completed{resultType:"cancelled"}` 而非 `turn.failed`（`core/runtime/helpers/turn-errors.ts:144-194`）；会话 `last_outcome="interrupted"`（`core/runtime/methods/events.ts:271-285`）；追加隐藏 user 标记 `[Request interrupted by user]`（工具批次中被停则 `...for tool use`，`core/runtime/methods/interrupt-marker.ts:11-12,43-69`）；被取消的工具给模型固定文字「The user doesn't want to proceed with this tool use…」（:15-16）。

### 3.2 `app-server` 模式

- `session/stop`：abort 当前回合的 controller，幂等，空闲会话 no-op；同时把活跃 goal 置 `paused`（`server-operations.ts:3054-3109`）。停止请求**旁路串行队列**，不被长回合挡住（`transport.ts:259-268,331-341`）。
- 后台任务：`session/cancelBackgroundTask`（:3112-3140）；V4 `cancelBackgroundWork{workId}`、`stopSubagent`。
- 文档漂移：`docs/design/v2/turn-cancellation.md:6,20,48-53` 写的是 `session/cancel` / `session/prompt`，源码实为 `session/stop` / `session/send`。

### 3.3 杀进程 / 超时后，后台任务与子代理

- **不续命**。下次 resume 时对账：找出上个 runtime 启动、仍 `running/parked` 且本进程没有登记的后台 Agent，向模型注入「The previous ZCode runtime process … exited unexpectedly … still running and stopped with it」，状态 `failed`，原因 `the ZCode runtime process exited before it finished`（`core/runtime/methods/background-notifications.ts:385,471-556`）。
- workflow run 被孤儿收敛记成 `stopped(interrupted)`，可 resume（`headless-workflow.ts:310-312`；`adapters`… `session-store/repositories/dwf-journal-codecs.ts:119`）。
- 【文档】`13-automation.md:63`：不能只杀父进程就假设所有 Bash、MCP 和后台任务都结束，需由启动器清进程树。

### 3.4 `--resume` 恢复什么【源码】`core/runtime/methods/resume.ts:224-314`；【文档】`session-persistence.md:452-491`

| 恢复 | 不恢复 |
| --- | --- |
| 模型可见上下文（`message`+`part` 活链，按最后一个 compact 边界截断） | 进程内 runner、shell、待答权限、未完成外部 I/O（文档 :454） |
| mode / 执行状态（:237-250） | 运行中后台任务（报中断，见 3.3） |
| 标题（:270-274）、todo（:289 → `resumedTodoCount`）、goal（:290） | 排队未消费的 steer 输入：落盘的 admitted 输入一律转 `discarded`，`recoveredSteerInputCount=0`（:275,288） |
| compact 时间线（:182）、读文件状态、dwf 激活、权限授予标记（:253-258） | 动态上下文（AGENTS.md、工具声明、环境）重新解析（文档 :466）；`traceId` 每进程新建 |
| — | `pending/running` 工具 part → 失败结果 `[Tool execution was interrupted before resume]`（文档 :481） |

---

## 4. 会话持久化

### 4.1 位置与驱动

- 默认 `~/.zcode/cli/db/db.sqlite`（【文档】`session-persistence.md:62`、`docs/usage/06-sessions.md:28`）；`ZCODE_SESSION_DB_PATH`（别名 `ZCODE_SESSION_DB`）、`ZCODE_DATA_BASE_DIR`、`ZCODE_STORAGE_DIR` 可重定向（文档 :62；`docs/usage/03-config.md:14,92`）。路径解析 `bootstrap/app/session-store.ts:139-145`。
- 驱动：Node 内置 `node:sqlite` `DatabaseSync`（`ZC/apps/zcode-cli/packages/adapters/src/storage/session-target.ts:6`）。文档提到备份需处理 WAL（`06-sessions.md:30`）。

### 4.2 表模型【源码】`ZC/apps/zcode-cli/packages/adapters/src/storage/session-store/schema.baseline.sql`

| 表 | 行 | 存什么 |
| --- | --- | --- |
| `session` | :162-184 | 元信息；`parent_id`、`directory`、`title`、`task_type`（interactive/fork/subagent_child/…）、`revert` JSON、`last_outcome`（completed/error/interrupted）、`time_compacting` |
| `message` | :93-99 | 一条消息，主体在 `data` JSON（`MessageInfo`） |
| `part` | :144-151 | 消息内容块，`data` JSON：text / reasoning / tool / file / patch / compaction / step… |
| `session_entry` | :186-193 | 轻量 timeline（checkpoint、rewind、文件变更摘要、执行状态） |
| `session_input` | :195-208 | 输入账本：`admitted/promoted/cancelled/discarded/failed` |
| `todo` | :259-268 | 会话待办（整表替换语义） |
| `session_target` | :227-237 | goal：objective、status、token_budget |
| `model_usage` / `turn_usage` / `tool_usage` | :101-142 / :300 / :270 | 用量账 |
| `session_task_link` | :239-257 | 父子会话关系（子代理） |
| `session_runtime_presence` | :220-225 | 哪个进程（owner_id, process_id）持有哪个会话 |
| `dwf_*` / `workflow_*` | :1-70 / :330-417 | 动态工作流 run、事件、节点 |

**没有事件表。**【文档】`session-persistence.md:41`「不做额外的 operation journal、checkpoint 表、tool call 表、event store 表」；运行中状态不落库（:56）。【源码】会话事件只在内存 `InMemorySessionEventStore`，瞬态事件按回合窗口淘汰（`contracts/events/in-memory-session-event-store.ts:26-37`；`docs/design/v2/session-event-store-retention.md:19-27,85`）。`session-eventlog.example.jsonl` 是早期原型（带 `spanId`/`envelopeVersion`），**不是**落盘格式。

### 4.3 外部只读程序怎么拿历史

| 途径 | 能拿到 | 依据 |
| --- | --- | --- |
| 只读打开 SQLite | `message`+`part` 全量（含 tool 调用与结果、compact 摘要、rewind 后的 `session.revert`）；**拿不到**逐字 delta | 【文档】`06-sessions.md:28-30`（结构属实现细节、用只读连接） |
| `app-server` → `session/messages` | 分页的 `MessageWithParts`，冷会话也可读（不激活 runtime） | 【源码】`server-operations.ts:2178-2253` |
| `app-server` → `session/events` | **仅本进程内存窗口**：已完成回合的 `model.streaming` 不回放 | `server-operations.ts:2255-2264,741-819`；retention 文档 :81 |
| `app-server` → `session/read` | 快照（messages、projection、runtime、settings、todos） | `session-mapper.ts:60-137` |
| `-p --output-format stream-json` | 仅本次运行的事件 | 1.4 |
| model-io 日志 | `cli/{debug\|rollout}/model-io-<sid>.jsonl`，请求/响应，有裁剪 | `bootstrap/app/paths.ts:18-19`；`13-automation.md:81,91` |
| 子代理产物 | `cli/agents/` | `paths.ts:10-11` |

### 4.4 rewind / fork / compact 在存储里的表示

- **rewind**：会话级 `session.revert = {messageID, partID?, snapshot?, diff?}` + `summary_additions/deletions/files/diffs` 列，不建 checkpoint 表（【文档】`session-persistence.md:117-134,558-575`）；事件 `checkpoint_created` / `rewind_triggered` 另落 `session_entry`（【源码】`core/runtime/methods/events.ts:293-301`）。V4 把「对话回退」与「文件回退」拆开：`editUserQuery`（切会话分支）+ `applyFileRewind`（只动文件）（`v4/command.ts:233-256`；【文档】`ZC/docs/zcode-protocol.md:73`）。
- **fork**：新 `session` 行，`parent_id` 指源会话，`task_type='fork'`，`message`/`part` 按值复制（【文档】`session-persistence.md:577-586`）；事件 `session_forked`（`contracts/events/session.events.ts:217-227`）；V4 `forkAssistant{target, targetCwd?}`（`v4/command.ts:225-232`）。
- **compact**：不是表。一条带 `compaction` part 的 user 消息 + 一条 `summary:true` 的 assistant 摘要消息，`compaction.tail_start_id` 指向保留尾部；`session.time_compacting` 防重入（【文档】`session-persistence.md:513-526`）；事件 `compact_started/completed/failed/boundary`、`session_compacted`、`microcompact_boundary`（【源码】`session.events.ts:90,176-180`）。
- **子代理**：子会话是独立 `session` 行（`parent_id`、`task_type='subagent_child'`），经 `session_task_link` 关联；子事件按子 `sessionId` 落库。

---

## 5. 与 Claude CLI stream-json 事件模型差异

本工程消费侧：`FC/session.py:418-423`（`-p --input-format stream-json --output-format stream-json --verbose --include-partial-messages --permission-mode auto`）、`:445-450`（`--mcp-config`、`--allowedTools`）、`:474`（`--settings`）、`:479`（`--disallowedTools`）、`:481`（`--append-system-prompt`）、`:483`（`--name`）、`:486`（`--resume`）、`:492`（`--model`）；stdin 写 `{"type":"user","message":{"role":"user","content":…}}`（:1085-1093）；读循环 `:2017-2154`；流式帧 `:2416-2428`；`FC/v4feed.py:1109-1234`（`_reduce_cli`）、`:1349-1369`（`_stream_step`）；中断=杀进程（`FC/session.py:1141-1162`）。

| Claude stream-json | ZCode `-p` stream-json | ZCode app-server `session/event` | 判定 |
| --- | --- | --- | --- |
| `system/init`（session_id、model、tools、permissionMode） | 无对应首行；`--resume` 时首行 `session.resumed`；model 在 `session.updated`(model_selected/model_request) | 同左 | **异**：拿不到工具清单；sessionId 在末行 `result` |
| `stream_event`（`message_start`/`content_block_start/delta/stop`，Anthropic SSE 原样） | `model.streaming{kind, delta, assistantMessageId, partId}`，provider 无关 | 同左，但仅 4 种 kind 且合批 | **异**：无 index/content_block 结构，思考与正文靠 `kind` 区分；块边界靠 `assistantMessageId/partId` |
| `assistant.message.content[]`：`text` / `thinking` / `tool_use{id,name,input}` | 定稿文本 `message.upserted{content, toolCalls[]}`；thinking **只在** `model.streaming(reasoning_delta)`，定稿消息不带 | 同左 | **异**：thinking 无定稿帧，必须自己攒 delta |
| `assistant.message.usage` + `message.model` | 每次请求：`session.updated`(model_complete)`{usage, contextWindow, …}`；每回合：`turn.completed.usage`；模型名 `providerId/modelId` | 同左 | **异**：字段名不同，单请求用量位置更明确 |
| `user.message.content[]`：`tool_result{tool_use_id, content, is_error}` | 独立事件 `tool.updated(kind=result)` `{toolCallId, result{success, content, error?}}` | 同左 | **异**：工具结果不再是 user 消息 |
| `user` 文本 / 图片 / 附件 | `message.upserted{content, attachments?}` + `turn.started{input, attachments[]}` | 同左 | 近似同 |
| 子代理镜像：`parent_tool_use_id` / `isSidechain` / `isMeta` | 镜像事件 `tool.updated{source:"subagent", agentId, childSessionId, parentToolCallId}`；子代理**原始**事件 `sessionId`=子会话 id | 仅镜像；原始事件需订阅子 topic | **异**：分流键完全不同 |
| `system/task_started` / `task_notification` | `session.updated`(subagent_spawned/stopped、background_task_*)；通知到达时是**新回合** `turn.started{backgroundSource:"subagent"}` + user 消息 | 同左 | **异**：通知是独立回合，不是 user 行 |
| `system/status{status:compacting}` | `session.updated`(compact_started/completed/failed/boundary) | 同左 | 异（同为 `session.updated` 兜底，需看 payload） |
| `result{is_error, result, duration_ms, num_turns, total_cost, usage, modelUsage, permission_denials}` | `{type:"result", sessionId, traceId, turnId, response, turnResponses, usage, eventCount, projection{…}}`；无 `is_error/num_turns/total_cost/modelUsage/permission_denials`，错误走 stderr + 退出码 | **无 result 行**，只有 `turn.completed`/`turn.failed` | **异**：缺成本、轮数、拒绝清单 |
| `control_request` / `control_response`（can_use_tool 权限、hook 回调、interrupt） | **无** | 反向请求 `interaction/requestPermission`、`interaction/requestUserInput`（应答带同 id） | **缺**（`-p`）/ **异**（app-server） |
| `--include-partial-messages` 开关 | 恒开（`modelStreaming:"on"`，`prompt-command.ts:274`） | 恒开 | 同 |
| `keep_alive` / `ping` | 无 | 无 | 多（Claude 有） |
| ZCode 独有 | `turn.steerQueued/Drained`（运行中追加输入）、`streamRecovery.updated`、`checkpoint.created`、`rewind.triggered`、`permission.*`、`workflow.run.progress`、`model.streaming(kind=tool_input_*)` 工具入参流 | 同左（无 `workflow.run.progress`） | **多** |

**启动参数对照**（本工程依赖项）：`--input-format`、`--include-partial-messages`、`--permission-mode`、`--mcp-config`、`--allowedTools`、`--settings`、`--append-system-prompt`、`--name`、`--model` 在 ZCode **全部不支持**（`arguments.ts:7-116`；【文档】`13-automation.md:38`）。ZCode 可用：`--mode`、`--disallowed-tools`、`--attach`、`--cwd`、`--resume`、`--continue`、`--agent-always-background`、`--toolsearch-mode`、`--workflow-mode`、`--total-tokens-reminder`、`--force-mcs`。端点/密钥/模型走配置文件（`~/.zcode/v2/provider_config.json`，可用 `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` 指定；`03-config.md:8-14,22-53`）。

**转写对照**：本工程读 Claude 的 `~/.claude/projects/<slug>/<sid>.jsonl`（`FC/transcript.py:300-310,565-605,841-937`：`user`/`assistant`/`result`/summary 行、`isCompactSummary`、`tool_use`/`tool_result`/`thinking` 块）；ZCode 对应物是 SQLite `message`+`part`，没有逐会话 jsonl 转写。

---

## 6. 结论与推荐

### 推荐

**主路：(a) 一轮一进程 + `--resume` + `--output-format stream-json`，`--mode yolo`，中断=杀进程。**

依据：
1. 与本工程现行模型**同构**：现在对 Claude 的中断本就是「杀进程、下次 `--resume` 复活」（`FC/session.py:1141-1162`），持续 stdin 只用来发下一条消息；ZCode 把「发下一条消息」也变成一次冷启动，语义不变。
2. 事件流最全：不过滤、含子代理原始事件与镜像事件，子代理观测最省事。
3. 零宿主依赖、走的是文档化的自动化面（`13-automation.md`、`06-sessions.md`），版本风险最低。
4. 隔离手段现成：`ZCODE_DATA_BASE_DIR` / `ZCODE_STORAGE_DIR` / `ZCODE_SESSION_DB_PATH` / `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` 可按会话或按方案隔离（`13-automation.md:9,34`）。

风险与缺口：
- **每轮冷启动开销**：建 app、插件预热、MCP 重连、历史重建；Windows 官方插件 seed 约 3 秒（`zcode-protocol-entrypoint.ts:182-184`）。需实测每轮启动耗时。
- **参数面缺口**：`--settings`/`--model`/`--append-system-prompt`/`--mcp-config`/`--allowedTools`/`--name` 全无。端点密钥可落个人配置文件；系统提示词与 ask_user MCP 怎么注入（项目 `zcode.json`、`.mcp.json`、hooks、AGENTS.md）**待另篇调研**。
- **无交互权限与 AskUserQuestion**：headless 只能 yolo；`confirm` 模式无法在 `-p` 下实现。
- **中断粒度粗**：杀进程丢 `result` 行，后台任务随之终止并在下轮报中断。
- **`--resume` 丢排队输入**、运行态不恢复。
- **用量/成本字段缺失**：`result` 无 `total_cost/num_turns/modelUsage`，需从 `turn.completed.usage` 与 `model_complete.usage` 自行累计；上下文读数在 `projection.contextUsed/contextWindow` 与 `model_complete.contextWindow`。
- **traceId 非回合级**：每条事件一个 UUID，回合关联只能靠 `turnId`。

**备路：(b) `app-server`**——仅当「常驻多轮 + 原地中断 + 权限问答」是硬需求时。要接受：私有协议无稳定性承诺（legacy 方法已标 deprecated）、需模拟 Host 的 Provider/鉴权/凭据/应答义务、事件流被裁剪、版本必须与 CLI 锁死。建议只用 legacy 最小子集（`create/resume/send/stop/subscribe/messages/close` + `interaction/requestPermission`），不碰 V4 的 snapshot/delta 行模型。动手前先做三件实测：个人 API-Key provider 不推 `updateAccountConfig` 能否出话、`requestCredentialCipher` 不应答的影响、stdin 保活下的回合时序。

**改源码**：技术上是第三条路，也是最干净的常驻方案——`runPrompt` 已具备全部零件（`createApp`、常驻 `subscribeEvents`、带 `abortSignal` 的 `submitPrompt`、单写者 observer），在 `prompt-command.ts` 加一个 stdin 控制循环（发消息 / 取消 / 退出）即可得到「持续 stdin 多轮 + 原地中断 + 完整事件流」。代价：维护 fork（Apache-2.0 允许）、自行构建、不能用 Desktop 自带 bundle。若 (a) 的冷启动开销实测不可接受，优先评估此路而非 (b)。

### 待实测清单

1. `-p` 每轮冷启动耗时（含插件预热、MCP）。
2. `SIGINT` 到达时 stdout 能否收到 `turn.completed(cancelled)` 再退出。
3. `-p` 下 `AskUserQuestion` 的实际表现（预期被拒）。
4. 多进程并发读写同一 SQLite 的锁行为。
5. `app-server` 不推账号配置时个人 API-Key provider 是否可用。
6. 系统提示词、MCP、ask 类工具在 ZCode 的注入入口（配置文件面）。
