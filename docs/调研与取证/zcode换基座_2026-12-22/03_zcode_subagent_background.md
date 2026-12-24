# ZCode 基座调研 03：子代理机制与后台执行

只读调研，未改任何源码、未构建、未跑测试。ZCode 检出版本 `v4.2.0`（提交 82a618d4）。

## 0. 口径与路径约定

- 证据标注：**【源码】**= 读了实现代码；**【文档】**= 只在设计文档里读到、未逐行对到代码；**【推断】**= 由源码链路推出、未实跑验证。
- 任务里点名的两份文档不在 `docs/` 根下，实际位置在 `apps/zcode-cli/docs/design/v2/`。
- 缩写（均相对 `D:\AI_PROJECT\zcode\`）：
  - `cli/` = `apps/zcode-cli/packages/`
  - `core/` = `cli/core/src/`，`D07` = `apps/zcode-cli/docs/design/v2/tool/07-subagent.md`
  - `DL` = `apps/zcode-cli/docs/design/v2/session-runtime-lifecycle.md`
  - `DI` = `apps/zcode-cli/docs/design/v2/session-idle-deactivation.md`
  - `DB` = `apps/zcode-cli/docs/design/v2/tool/04-bash.md`
  - `RID` = `docs/session-idle-deactivation.md`，`DW` = `docs/dynamic-workflow.md`
  - `DLau` = `docs/dynamic-workflow/launch.md`，`DE` = `cli/dynamic-workflow/docs/execution-engine.md`
  - `shared/` = `packages/shared/src/`

## 1. 子代理完整机制

### 1.1 工具与参数【源码】

| 项 | 事实 | 证据 |
| --- | --- | --- |
| 工具名 | 模型可见名 `Agent`，别名 `Task` | `cli/contracts/src/tools/agent.ts:11-14`；`core/tool/handlers/agent.ts:300-314, 359` |
| 基础输入 | `description`、`prompt`、可选 `subagent_type` | `contracts/src/tools/agent.ts:20-29` |
| 后台输入 | `run_in_background?: boolean`，只在「总在后台」开关关闭时进 schema | `agent.ts:32-39`；`handlers/agent.ts:227-228, 405-414` |
| 缺省后台 | `alwaysBackground = options.alwaysBackground !== false`，缺省开启；CLI 参数 `--agent-always-background on\|off` | `handlers/agent.ts:405`；`cli/cli/src/prompt-command.ts:86, 270` |
| 缺省类型 | 省略 `subagent_type` 取 `general-purpose` | `handlers/agent.ts:231` |
| 模型覆盖 | 调用级不能指定模型，只认 agent 定义 | `agent.ts:27-28`；`handlers/agent.ts:116` |
| 输出 | `completed`（前台完成）或 `async_launched`（后台已启动，带 `agentId`、`childSessionId`、`backgroundTaskId`、`outputFile`） | `agent.ts:52-76` |
| 端口 | `launch / run / start / getTask / waitForTask / stopTask / sendMessage / close` | `cli/contracts/src/interfaces/subagent.port.ts:148-171` |
| 工具属性 | 只读、并发安全、不需审批 | `handlers/agent.ts:305-311` |

### 1.2 类型定义与加载【源码】

- 内建两种：`general-purpose`（`tools: ["*"]`，注入 AGENTS.md）与 `Explore`（只读检索）；同名后加载者覆盖先加载者。`core/subagent/profile.ts:23-38, 61-77, 81-97`
- 自定义来源：用户级 `<storageRoot>/agents`、项目级 `<cwd>/.zcode/agents`、附加目录的 `.zcode/agents`，只收 Markdown；插件 agent 另一条加载线。`cli/bootstrap/src/subagents.ts:53-110, 112`
- 定义字段（`model`、`effort`、`tools`、`disallowedTools`、`permissionMode`、`background`、`skills`、`mcpServers`、`injectAgentsMd` 等）。【文档】`D07:489-512`

### 1.3 是否独立 session【源码】

- 身份：`agentId = agent_<uuid>`，`childSessionId = sess_subagent_<agentId>`，每次执行另有 `executionId`。`core/subagent/runner.ts:1220-1221, 1254`
- 子会话是会话库里一条独立记录：`parentSessionId` 指向父会话，`taskType: "subagent_child"`。`core/runtime/methods/subagent.ts:377-378`
- 追踪：子代理沿用父 `traceId`，另起 `spanId`、`parentSpanId`、`rootSessionId`。`cli/contracts/src/tracing/tracer.ts:217-243`
- 子会话历史落会话库（默认 SQLite），可按 `childSessionId` 冷恢复订阅。【文档】`D07:705, 710-712`；`DI:267-268`

### 1.4 执行载体与并发【源码】

- **同一进程**：子代理就是父进程里 `new AgentRuntime(...)`，共用父的 `eventStore`、`sessionStore`、`permissionService`、`executionPort`，不是子进程。`core/runtime/methods/subagent.ts:340, 410, 413, 441, 443`；【文档】`D07:18`
- 并发上限：单批并行工具调用上限 10（`core/tool/scheduler.ts:48`），未发现专门的子代理数量上限。子代理的模型请求统一进「同一父会话一条队列」的准入器，用来防限流风暴。`core/runtime/methods/subagent.ts:416-421`；`cli/bootstrap/src/app/create-app.ts:1057-1060`
- 子代理不能再派生 `Agent`：子运行时写死 `subagents.enabled = false`。`subagent.ts:397-401`；【文档】`D07:258`

### 1.5 上下文继承与隔离【源码】

- 子代理只拿到本次 `prompt` 与自己的系统提示，不继承父对话历史。【文档】`D07:11`
- 只复用父已解析的 AGENTS.md 快照，不继承项目上下文与项目记忆。`subagent.ts:369-374`
- 工具池按 agent 定义裁剪；权限服务继承父会话。`subagent.ts:393-394, 441`
- MCP 只借用父会话的连接快照，子代理结束不关父连接。【文档】`D07:931-942`
- 文档列出的 fork 形态（子代理继承父历史）在工具入口未见对应分支，入口缺省一律落到 `general-purpose`。`handlers/agent.ts:231`【推断：fork 门未在此入口实现或另有开关，未追到底】

## 2. 三痛点逐条实锤

### (a) 子代理能否独立执行

**结论：能。缺省形态下每次 `Agent` 调用立即返回，父回合不被阻塞；父回合结束后子代理继续跑。**

- `start()` 在子会话就绪后即返回启动回执，子代理的整轮执行放在不等待的后台任务里。`runner.ts:741-849`（回执在 848，执行在 778-824）
- 后台任务的取消控制器创建时**不挂父回合的取消信号**；前台任务才挂。`runner.ts:773` 对比 `runner.ts:343-349`
- 前台转后台时主动摘掉父信号。`runner.ts:546`
- 设计原因写明「父回合不被子代理阻塞，用户可以在子代理运行时继续交代别的工作」。【文档】`D07:899`
- 父模型不再有 `TaskOutput`，等结果的方式就是结束本轮等通知。【文档】`D07:912-920`

### (b) 主进程 / 父会话停止后的命运

**总原则：后台只脱离当前回合，不脱离所属会话。**【文档】`DL:115-116`

| 场景 | 后台子代理 | 后台 Bash | 证据 |
| --- | --- | --- | --- |
| 用户中断当前回合（Stop） | **存活** | 存活 | Stop 只中止当前前台执行的控制器：`core/runtime/methods/runtime-command-queue.ts:499-528`；范围说明 `DL:141` |
| 父回合自然结束 | 存活，完成后以通知唤起父会话新回合 | 存活 | `runtime-command-queue.ts:57-102` |
| 会话关闭（stop / restart / 闲置回收 / App 退出） | **全部停止**，记 `killed` | 全部停止 | `core/runtime/agent-runtime.ts:494-502`；`runner.ts:960-988`；`core/runtime/methods/background.ts:342-370`；【文档】`DL:111-118, 151-154` |
| 有后台任务时会话被闲置回收吗 | 不会：运行中的后台任务是会话常驻的保护事实 | 同左 | `core/runtime/methods/residency.ts:25-34`；`DI:105-115`；`RID:120-122, 151` |
| `-p --prompt` 等待结束 | 进程**不退出**，直到没有运行中的后台任务且没有在跑或排队的回合 | 同左 | `cli/cli/src/prompt-command.ts:357-365`；`cli/cli/src/headless-workflow.ts:314-329` |
| 上述等待有超时吗 | 没有，也不设逃生口；永不结束的后台 Bash 会让进程一直等 | 同左 | `headless-workflow.ts:310-312`；【文档】`DLau:2171-2177` |
| Ctrl-C / SIGTERM | 中止等待、有界清理后退出，退出码 130 / 143 | 进程树被清 | `cli/cli/src/shutdown.ts:6-10, 54-64` |
| 进程被硬杀或崩溃 | **随进程死亡**，不写终态事件 | POSIX 下自成进程组，**残留** | 【文档】`D07:330-334, 437-441`；`DB:524`；`cli/adapters/src/exec/node-execution-adapter-process.ts:154` |
| 桌面端关窗口 / 退 App | 每个 workspace 一只常驻 CLI 进程，App 退出时由 Host 清整棵进程树 | 同左 | `RID:11`；`docs/windows-agent-process-cleanup-state-machine.md:5-8` |
| `--resume` 后能续吗 | **在途的不能续**：登记表只在内存，重启后按遗留处理、显示 `lost` | 不恢复 | 【文档】`D07:420-424, 985`；`core/runtime/methods/background-notifications.ts:73-75` |

补充三点：

- 崩溃后父会话恢复时，模型会收到一条 `failed` 通知，原因固定为「上一代 runtime 意外退出」，提示先检查已做改动再重派。【文档】`D07:442-447`；入口 `background-notifications.ts:471`
- 已结束的子会话可以用 `SendMessage` 续接：在**同一个子会话**上起新一次执行，先加载旧历史再追加新消息。这是带上下文重跑，不是接着中断处跑。`runner.ts:1438-1497`；`subagent.ts:517-540`
- Windows 上只有本地 stdio MCP 进程有 Job Object 托管，Bash 没有；CLI 被硬杀时后台 Bash 进程不在任何托管内。`docs/windows-mcp-job-object-containment.md:5-11`

### (c) 子代理能否压缩

**结论：能，且自动。子代理与主会话是同一个 `AgentRuntime` 类，走同一条回合循环，压缩逻辑对子会话同样生效。**

- 每个模型步之前都先做微压缩与自动压缩判定。`core/runtime/methods/turn-loop.ts:163-188`
- 判定只看四件事：是否禁用、历史够不够、连续失败熔断（3 次）、是否到阈值；**没有按任务类型关门的分支**。`core/compact/policy.ts:95-162, 14`
- 阈值 = 模型上下文窗 − 输出预留 − 13000 缓冲；配置取自运行时的 `compact` 设置。`policy.ts:6-13, 67-93`；`core/runtime/methods/model-token-limits.ts:23-35`
- 子运行时创建时没有传 `compact` 配置，即保持缺省启用。`subagent.ts:340-403`
- 上下文超限被拒时还有一次被动压缩再重试，每个模型步只试一次。`core/runtime/methods/turn-model-step.ts:948-1000`；`compact.ts:361`
- 压缩实现里有专门为「子会话」写的分支，是子会话会压缩的直接证据。`core/runtime/methods/compact-active.ts:593-601`
- 测试旁证：`cli/core/tests/subagent-explore-permission-mode.test.ts:222`（子代理压缩后的提醒）、`subagent-explore.test.ts:877`。
- 连续「压缩后立刻又满」会触发熔断并报错。`turn-loop.ts:189-196`
- 附带发现：子运行时写了 `maxTurns`（缺省 4），但在回合循环里未发现读取点，即未见强制生效。`subagent.ts:376`【推断：检索范围为 core / bootstrap / contracts 的 src】

## 3. 通知与事件流

### 3.1 完成通知怎么回到父会话【源码】

1. 子代理终态 → 把一条 `task-notification` 命令放进父运行时命令队列（优先级 `next`），同时在输入账本留一条持久记录。`core/runtime/methods/subagent.ts:120-128`；`background-notifications.ts:25-99`
2. 父会话空闲：排空队列时把同批通知合成**一条**合成用户消息（可见性 `model-only`），并以此开一个**新的模型回合**。`runtime-command-queue.ts:360-447`；`background-notifications.ts:215-277`
3. 父会话正忙：通知在当前回合的下一个工具批次边界插进本轮。`core/runtime/methods/runtime-command-active-loop.ts:23-92`
4. 会话关闭中入队的通知被丢弃。`background-notifications.ts:35-45`

通知正文是 `<task-notification>` XML，状态只有 `completed / failed / killed`（中间态 `parked`），结构化结果另走 `originMeta.subagentResult`。【文档】`D07:90-96`；类型 `cli/contracts/src/events/session.events.ts:348-382`

另有两种非终态通知走同一条队列：无进展提醒（15 分钟首次，之后间隔加倍、上限 4 小时）与「等待自己的后台工作」的中间通知。`core/subagent/background-stall.ts:24`；【文档】`D07:116-174, 294-305`

### 3.2 事件类型【源码】

| 事件 | 落在哪 | 载荷要点 | 证据 |
| --- | --- | --- | --- |
| `subagent_spawned` / `subagent_stopped` | 父会话 | `agentId`、`executionId`、`agentType`、`childSessionId`、`parentToolCallId`、`background`、`outputFile` | `session.events.ts:186-188`；`runner.ts:398-412, 795-811` |
| `background_task_started / updated / completed` | 父会话 | `taskId`、`taskKind: bash\|subagent\|workflow`、`childSessionId`、`parked`、`cancellable`、`status` | `session.events.ts:145-147, 1037-1068` |
| 子代理的工具事件镜像 | 只推给父的外部订阅者，不落父事件库 | 带 `source: "subagent"`、`childSessionId` | `subagent.ts:481-499`；【文档】`D07:868-869` |
| 子代理正文、思考、模型事件 | **子会话** | — | `subagent.ts:472-480` |

### 3.3 stream-json 输出里长什么样【源码 + 推断】

- `--output-format stream-json`：每个事件一行 NDJSON 写到 stdout。`headless-workflow.ts:245-258`
- 事件类型映射：子代理与后台任务事件没有专属类型，落到缺省的 `session.updated`，载荷原样透传；工具事件是 `tool.updated`。`cli/bootstrap/src/zcode-protocol/session-mapper.ts:1507-1559, 432-433`
- 工作流进度是单独的定型行 `workflow.run.progress`。【文档】`DLau:2200`
- 订阅是跨回合的，通知驱动的后续回合事件也在流里。`prompt-command.ts:324-335`
- `result` 行是流的终止符，其后不再有事件行；多回合时 `response` 取最后一回合文本，另带 `turnResponses` 数组。`prompt-command.ts:374-382`
- 子代理原始事件会经父运行时的外部订阅者流出（带子 `sessionId`）。`core/runtime/methods/events.ts:550-568`；`subagent.ts:477-480`。【推断】headless 的观察者是否原样写出这些子会话行、还是被过滤，未实跑确认
- 仓库自带的示例事件日志只有 10 行，不含子代理事件，无可参考样例。`apps/zcode-cli/docs/design/v2/session-eventlog.example.jsonl`

### 3.4 前端呈现子代理窗格要消费什么【源码】

| 要呈现的 | 数据来源 | 证据 |
| --- | --- | --- |
| 父流里的子代理卡片与状态 | 父会话事件的 `subagent_*`、`background_task_*` | 见 3.2 |
| 子代理目录（运行中 + 已结束） | RPC `session/subagents`，返回 `revision / running[] / ended[]` | `shared/zcode-protocol/index.ts:4436, 1990-2014`；`cli/bootstrap/src/zcode-protocol/subagent-session-query.ts:58-61` |
| 运行中子代理的汇总（含 `parked`、停止凭据） | V4 快照的 `subagents.running` 与 `backgroundWorks` | `shared/zcode-protocol-v4/snapshot.ts:403-445` |
| 子代理正文 | 按 `childSessionId` 订阅子会话话题（V4），或读会话库 | `DI:250-269` |

即：**父会话事件流只有生命周期摘要和工具镜像，子代理正文必须按 `childSessionId` 读子会话。**

## 4. dynamic-workflow 与 Agent Teams

### 4.1 dynamic-workflow 是什么【文档】

- 主代理用**写一段 TypeScript 脚本**的方式指挥多个子代理：`agent()` 建子代理，`.ask<T>()` 派任务并返回校验过的类型结果，`phase()` 命名阶段，`report` 流式上报，`artifact.*` 发布产物。`DW:10-16`
- 多阶段编排就是脚本里的普通控制流（`await`、`Promise.all`、`for`、`while`）；同一个子代理多次被 ask 时保留自己的记忆。`DW:53-56`
- 编排的严谨性由框架从脚本恢复：类型检查、JSON Schema、依赖图、站点身份、日志（journal）。`DW:18-26`
- 脚本在**子进程**的 `vm` 单元里跑，与宿主走线协议；每个子代理是一只持久的子运行时会话。`DE:97, 306`
- 运行记录落库：`dwf_run / dwf_actor / dwf_node / dwf_event`。`DW:182`
- 独立 CLI 默认关闭，需 `--workflow-mode onDemand|alwaysOn` 显式开启；TUI 与 headless 跳过确认窗口。`cli/cli/src/workflow-mode.ts:10-16, 39-46`；`DLau:1071, 2146-2152, 2160-2167`
- headless `-p` 同样等后台工作跑完；进程失联的 run 记为 `stopped(interrupted)`，可恢复。`DLau:2170-2183`

### 4.2 有没有「团队 / 成员 / 通知」概念

| 概念 | ZCode 里的对应 | 证据 |
| --- | --- | --- |
| 团队 | 一次 run（`dwfrun-<uuid>`），有名字、阶段、并发上限 | `DW:176-177` |
| 成员 | 子代理（actor），是 run 内的会话，**不是独立进程、不是独立用户会话** | `DW:174` |
| 任务 | ask，一次 `.ask()` 实例，排队派给对应子代理 | `DW:175` |
| 成员向负责人提问 | `escalate` → 负责人收到问题通知 → `ResolveWorkflowQuestion` 回答 | `DW:144-146` |
| 完成通知 | `<task-notification>` + 结构化清单（结果、上报项、产物） | `session.events.ts:268-332` |
| 花名册 | `GetWorkflowRunRoster`，最多 64 行（名字、状态、阶段、当前任务摘要） | `cli/contracts/src/tools/get-workflow-run-roster.ts:18-38` |
| 成员之间互发消息 | 无 | 【文档】`DW:232-234` 明确否决「按名字取或建子代理」 |

### 4.3 Agent Teams（Claude 的 `team_name` / teammate）

**ZCode 未实现。** 设计文档把 `team_name + name` 列为「应作为独立工具或独立模式处理」，并写明 teammate 信箱、关停、计划审批等「ZCode 未支持的 team protocol 不进入工具说明」。【文档】`D07:16, 954-956`

源码里 `team_name` / `teammate` 只有两处纯文案命中，没有任何 spawn 分支。`core/tool/handlers/send-message.ts:85`；`core/system-reminder/incoming-message.ts:7`

另：`/expert` 走的是旧的 `Workflow` 工具，与 dynamic-workflow 是两套。`DW:58-59, 243-244`

### 4.4 与本工程「团队编队」可对照的程度

低。本工程的 Agent Teams 是「负责人 + 成员各是**独立会话进程**，共享一块落盘任务板，成员可认领、有依赖图、可 @ 直达」（见第 6 节）。ZCode 这边：

- 成员不是独立会话，没有负责人 / 成员角色，没有认领与依赖任务板；
- 编队（岗位表：岗位名 + 原型 + 触发方式 + 方案 / 模型）没有对应物，dwf 的子代理只在脚本内按 run 定义，且文档明确不做「按名字共享子代理」；
- 能对上的只有：阶段（对应任务阶段视图）、成员状态汇总（对应成员运行态）、提问与完成通知（对应成员汇报卡）。

## 5. 后台任务管理

### 5.1 登记表与判据【源码】

- 任务类型五种：`local_agent`、`local_bash`、`local_workflow`、`local_dynamic_workflow`、`monitor_mcp`。`core/runtime-task/registry.ts:12-17`
- 「还有后台工作」的唯一判据：`isBackgrounded === true && status === "running"`。`registry.ts:330-341`
- 登记表纯内存，不落盘。`registry.ts:154-324`；【文档】`D07:985`

### 5.2 后台 Bash【源码 + 文档】

- `Bash` 工具有 `run_in_background`。`cli/contracts/src/tools/bash.ts:62-66`
- 提交后台时清掉前台超时并解绑父回合取消信号。【文档】`DB:455`
- 子代理内的后台 Bash 缺省最长 1 小时，子代理被取消时一并清理。`core/runtime/helpers/runtime-tools.ts:35`；【文档】`DB:498-506`
- 子代理首轮结束后若还有自己的后台工作，进入 `parked` 等它们结束，期间不算结束也不发终态通知。`core/subagent/child-run-end.ts:39-123`；`subagent.ts:620-651`

### 5.3 列表 / 取消 / 等待【源码】

| 操作 | 入口 | 证据 |
| --- | --- | --- |
| 列表 | V4 `backgroundWorks`、RPC `session/subagents`、投影里的 `backgroundJobs` | `snapshot.ts:403-423`；`session-mapper.ts:558` |
| 单项取消 | 运行时 `stopBackgroundTask`，按类型分派；界面入口记 `initiator: "user"` | `background.ts:59-161` |
| 模型侧停止 | `TaskStop` 工具（`task_id`），可停后台子代理与后台 Bash | `cli/contracts/src/tools/task-stop.ts:6-14` |
| 模型侧读输出 | `TaskOutput` 只给工作流 actor，主代理与子代理没有 | 【文档】`D07:912-920` |
| 旧接口 | `session/cancelBackgroundTask` 已废弃，收敛到 V4 `cancelBackgroundWork` | `shared/zcode-protocol/index.ts:4451-4453` |

### 5.4 `-p` 的退出语义【源码】

- 等待条件：每 100ms 轮询，直到「无运行中后台任务」且「无在跑或排队回合」。`headless-workflow.ts:294, 314-329`
- 设计理由：Agent 缺省后台后，不等就会在第一回合结束时退出、子代理没做完。`prompt-command.ts:358-359`
- 中断不写结果，错误到 stderr，退出码取信号。`prompt-command.ts:366-368`；`shutdown.ts:6-10`

### 5.5 进程树【源码 + 文档】

- Windows：`taskkill /pid <pid> /T /F`；POSIX：先向进程树发 SIGTERM，1.5 秒后升 SIGKILL。`node-execution-adapter-process.ts:173-227`；`cli/adapters/src/exec/process-tree.ts:5`
- 根 shell 退出不代表后代退出，取消与关闭仍会清整棵树。`cli/adapters/src/exec/node-execution-adapter-run.ts:251-275`
- 文档自认边界：已脱离原进程组的第三方进程不保证杀掉，只保证 CLI 自身有界退出。`docs/cli-bounded-shutdown.md:16-17, 26, 34`
- 硬杀路径下 OS 不会自动杀这些进程组，长跑子进程会继续存活。`DB:524`

## 6. 换基座对照表

### 6.1 本工程现状（只读结论）

- 进程模型：每会话一只常驻 `claude --input-format stream-json --output-format stream-json [--resume]`；「进程是易耗品——闲置被回收、切回自动复活」。`src/harness/session.py:95-100, 419-420, 484-486, 516`
- 回收是硬杀（`proc.kill()`），文档自述后果含「子代理结果送不回来」。`session.py:564-565, 2762-2771`
- 子代理三件套本来就是 ZCode 对应模块的移植：冷查询投影、读模型、转写 watcher。`subagent_projection.py:1-29`、`subagent_readmodel.py:1-13`、`subagent_watch.py:1-20`
- 投影链 v4feed / v4hub / v4rebuild 是 ZCode V4 归一管线的移植。`v4feed.py:1-24`
- Agent Teams：负责人与成员各是独立会话，共享落盘任务板；编队存 config.json。`team/__init__.py:1-20`、`team/store.py:1-9`、`team/roster.py:1-20`

### 6.2 对照

| 现有模块 | 现数据源 | 换基座后数据从哪来 | 需要新建 | 可复用前端 |
| --- | --- | --- | --- | --- |
| `session.py` 进程与输入账本 | Claude stream-json 子进程 | 二选一：常驻 `zcode-cli app-server --stdio`（桌面同款，一会话一 record）或每会话 `zcode -p --output-format stream-json` | ZCode 协议客户端（JSON-RPC over stdio、V4 订阅 / 快照 / 增量帧） | 无（传输层全新） |
| `v4feed.py` / `v4hub.py` / `v4rebuild.py` | 自己从 jsonl 与事件日志归约 | ZCode 原生 V4 话题（快照 + 增量），不再从转写合成 | V4 帧到 `/v4/stream` 的桥接 | **高**：`v4store.js`、`v4proto.js`、`core/seqstate.js`、`flow/*`（本就是 ZCode 管线移植，`v4proto.js:1-11`） |
| `subagent_projection.py` / `subagent_readmodel.py` | 主 jsonl + 子转写尾探 + meta.json | RPC `session/subagents`；运行态看 V4 `subagents.running` | 薄适配 | `subpane/dir.js`、`subpane/model.js` |
| `subagent_watch.py` | 每秒扫子转写文件增量 | 按 `childSessionId` 订阅子会话话题 | 子话题订阅桥 | `subpane.js` 实况 tab、`flow/subflow.js` |
| 胶囊与子代理状态行 | `panel.js` 的运行态查询 | 父会话 `subagent_*`、`background_task_*` 事件；V4 `backgroundWorks`（含 `parked`） | 事件到现有状态的映射 | `capsule/*`、`agentslot.js` |
| 停止单个子代理（`routes.py` `/subagent_resolve`） | 自有接口 | V4 `cancelBackgroundWork`；子代理停止带 `stopControl {taskId, executionId}` | 命令桥 | 现有停止按钮 |
| 子代理模型配置（`/subagent_model`、`/agent_models`、`/agent_model_fix`） | 自有接口 | agent 定义 Markdown 的 `model` 字段 + 内建模型的设置项；调用级不能覆盖 | 配置文件读写 + 运行时刷新 | 设置页表单可留，后端语义要改 |
| 成员原型 `team/archetypes.py` | 启动参数 `--disallowedTools` | agent 定义的 `tools` / `disallowedTools` / `permissionMode`（只能更严） | 定义文件生成 | 无 |
| Agent Teams 任务板 `team/*`、`team_routes.py` | 落盘 JSON + MCP 工具 | **无对应物**。两条路：保留现任务板、成员改用独立 ZCode 会话；或改用 dynamic-workflow | 取决于选型：前者要重做成员拉起与消息投递；后者要重写面板 | **高（若保留任务板）**：`teampanel.js`、`teampane/*`、`roster-model.js`、`teamroster.js`、`teamdirect.js`、`flow/teamcard.js` |
| 团队编队（岗位表） | config.json | 无对应物 | — | 编队编辑器可原样留 |
| 成员汇报卡持久化 `team/marks.py` | 盘上追加行 | 通知本身落会话库，冷恢复可读 | 不需要 | `flow/teamcard.js` |
| 后台命令表（`session.py` `_bg_shells`） | 事件推断 | V4 `backgroundWorks` 的 `kind: "bash"` | 映射 | 现有后台命令列表 |
| 闲置回收（`_BG_IDLE_RELEASE`、`kill_proc` 硬杀） | 自有判据 | 必须改成 ZCode 口径：有运行中后台任务不回收，关闭走优雅链 | 回收判据重写 | 无 |

## 7. 关键风险

1. **痛点②只解决一半。** ZCode 的「停止当前回合」不杀后台子代理，但子代理仍在同一进程里，会话关闭或进程死亡就全没。本工程现在是「闲置即硬杀进程」，换基座后若沿用这套回收，痛点②原样复现。前提条件是把回收判据换成「有运行中后台任务不回收」，并用 ZCode 的会话关闭链代替硬杀。`session.py:564-565, 2762`；`RID:120-122, 151`
2. **崩溃不可续。** 进程死后在途子代理不恢复、只报 `lost`；续接是带旧历史重跑，不是接着跑。`D07:420-424`；`runner.ts:1438-1497`
3. **Agent Teams 无对应物。** 换基座意味着团队编队要么自留重接，要么放弃改用 dynamic-workflow，后者没有负责人 / 成员会话、没有任务板。`D07:16, 954-956`
4. **传输层整体重写。** 现有实现靠读 Claude 的 jsonl 文件与 stream-json；ZCode 是 stdio 协议 + V4 话题订阅。好在投影层本就是 ZCode 管线移植，是最大的可复用面。
5. **`-p` 无超时等待。** 后台 Bash 不结束，进程就不退；接入方要自己定运行时限。`headless-workflow.ts:310-312`
6. **硬杀残留后台 Bash。** POSIX 自成进程组、Windows 无 Job Object 托管，CLI 被强杀后长跑命令会留下来。`DB:524`
7. **子代理不能嵌套、不能指定调用级模型。** `subagent.ts:397-401`；`contracts/src/tools/agent.ts:27-28`
8. **未验证项**：fork 形态是否可用；headless stream-json 是否原样输出子会话事件行；`maxTurns` 是否在别处生效。
