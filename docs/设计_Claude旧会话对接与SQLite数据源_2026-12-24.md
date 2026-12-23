# 设计 · Claude 旧会话无缝对接与 ZCode SQLite 数据源（I4，2026-12-24）

> 工作区 `D:\AI_PROJECT\worktrees\zcode-base`（分支 zcode-base）。**本文只做调研、实测与方案设计，未改任何产品源码**；
> 实测全部在隔离沙箱 `D:\AI_PROJECT\test\zcode-i4-survey\` 里做，原始流水见
> `D:\AI_PROJECT\test\zcode-base-research\impl_I4_survey.md`。
> 用户令「Claude 原会话要能无缝对接！这个是必须的！」；规划见《计划_ZCode换基座_第二阶段规划》A / B 两块。
> 每条结论标注来源：【实测】= 沙箱里跑出来的；【源码】= 读代码得出并给了位置；【推断】= 由前两者推出、未实跑。

## 0. 结论速览

| 问题 | 结论 |
|---|---|
| 旧会话能不能看 | **能**。【实测】旧会话照常出现在 `/sessions`，`/transcript`、`/v4/stream`、`/v4/older` 都能回历史（全程从 Claude jsonl 合成；26MB 的会话冷合成 6.3 秒） |
| 旧会话能不能接着聊 | **不能，而且比「丢上下文」更糟**。【实测】`/connect` 与 `/send` 都回 400，模型根本没被调用。根因是会话层的一个缺陷：续会话被拒后回退建了新会话，却拿着**旧的会话号**去订阅（§3） |
| 修掉那个缺陷之后呢 | 能聊，但**是空的**：回退新建的会话里没有旧历史，模型看不到之前聊过什么；每重试一次血统链变长一节、旧会话号被从元数据里换掉（§2.2） |
| ZCode 有没有官方的导入口 | **有**。【源码】`session/create` 带 `importedHistory: {source: "claudeCode", messages: [{role, content, timestamp?}]}`，由基座自己走存储接口写库；ZCode 桌面端导入 Claude Code 会话用的就是它 |
| 导入后模型看得到旧历史吗 | **看得到，跨进程也在**。【实测】直接带导入历史建会话 → 下发模型与档位 → 模型准确复述了导入的真实旧会话首条消息；另起一个基座进程续上后仍答得出 |
| 推荐方案 | **惰性迁移**：旧会话第一次要发消息时，把旧 jsonl 压成「用户一轮 + 助手一轮」的文本，经 `importedHistory` 建成 ZCode 会话，此后走基座原生续聊；界面回放仍读旧 jsonl（全保真），旧数据只读不动（§5） |
| 新 ZCode 会话的数据源现状 | 历史靠本工程自己的持久日志重放（没丢）；但 `/transcript` 为空、重启后容量读数归零、`/rewind` `/rescue` 回「找不到会话转写文件」、`/agents` 为空——四处读源仍是 Claude jsonl（§2.3） |
| 回退在基座下可达吗 | **可达**。【实测】`session/send` 发 `/rewind message <消息号>` 被当斜杠命令执行（不调模型、出 `rewind.triggered`），库里记 `session.revert`，不硬删消息，新进程续会话仍生效。旧协议 `session/rewind` 已删（-32601） |

## 1. 现状盘点

### 1.1 两套数据的形态

| | 旧（Claude Code） | 新（ZCode） |
|---|---|---|
| 位置 | `~/.claude/projects/<项目编码>/<会话号>.jsonl`；子代理在 `<会话号>/subagents/agent-<id>.jsonl` 与 `<会话号>/tool-results/` | `<工具目录>\data\zcode\sessions\<harness sid>\db.sqlite`（**每个 harness 会话一个库**，WAL 模式，另有 `-wal` / `-shm`） |
| 会话号 | UUID（`e0af7551-f492-…`） | `sess_<uuid>`；子代理子会话 `sess_subagent_agent_<id>`，`parent_id` 指向父会话，**与父会话同库** |
| 一行的形态 | 一行一个事件，`type` 有 user / assistant / attachment / api-request / last-prompt 等 10 种；assistant 行按 `apiBlockIndex` 拆成多行（每行一个内容块），同一回答共享 `message.id` | `message`（一条消息一行，`data` JSON，`sequence` 每会话从 0 连续）+ `part`（一块内容一行：`text` / `reasoning` / `tool` / `step-start` / `step-finish` / `timeline`，`sequence` 每条消息内从 0 连续） |
| 用户输入怎么认 | `type=user` 且 `message.content` 是字符串、`promptSource` 为 typed / sdk，或 `origin.kind == human`；噪音靠 `isMeta`、`isSidechain`、`isCompactSummary`、各种前缀正则挡 | `role=user` 且 `semantics.kind == "user_prompt"`、`synthetic` 为假；基座自己注入的环境提示是 `synthetic=true`、`visibility:"model-only"` 的 `system_reminder` 行 |
| 工具 | assistant 行 `content[]` 里的 `tool_use` 块 + 下一条 user 行里的 `tool_result` 块（按 `tool_use_id` 配对） | `part.type == "tool"`：`callID`、`tool`、`state{status,input,output,title}`、`time{start,end}`；另有 `tool_usage` 表 |
| 思考 | `content[]` 里的 `thinking` 块 | `part.type == "reasoning"`（`text` 带全文） |
| 用量 | assistant 行 `message.usage` | `message.data.tokens`、`part step-finish.tokens`；明细在 `turn_usage` / `model_usage`（单次请求一行，含 `input_tokens`、`cache_read_input_tokens`、`cache_creation_input_tokens`） |
| 时间 | `timestamp`（ISO-8601 字符串） | 毫秒整数（`time_created`、`message.data.time`、`part.data.time`） |
| 回退 | 无记录（本工程直接截断 jsonl，另留 `.bak-` 全量备份） | `session.revert`（JSON：`keptMessageIDs[]`、`targetMessageID`、`branchCutAfterMessageID`、`branchGeneration`、`kind:"conversation_rewind"`）；**消息不删** |
| 其余表 | — | `session_entry`（`<会话号>:runtime-model-selection` 等三行：模型选择、执行状态、提示词快照）、`todo`、`session_input`、`input_history`、`permission`、`schema_migration`（27 个版本） |

本工程的会话元数据 `data/claude_harness.json`（每个会话一条）：`sid`、`session_id`（**基座那头的会话号**）、`lineage`（血统链：换过的历代会话号）、`title`、`model`、`conn`、`scheme`、`cwd`、`permission`、`think`、`created`、`last_active`、`seq`、`epoch`、`wseq`、`inbox`、`gen`、`live_model`、`team*` 等。worktree 里 12 条，其中 3 条有真实的 Claude 会话号，其余是没聊过的空会话。

### 1.2 哪些函数在读哪套数据

| 读取方 | 现在读什么 | 位置 | 换基座后的状态 |
|---|---|---|---|
| `transcript_for(s)` | 按 `lineage + session_id` 找 `~/.claude/projects/*/<会话号>.jsonl`，解析成气泡行（含子代理段注入、编辑行号注入） | `src/harness/transcript.py:235-723`（250 取血统链、254 拼目录） | 旧会话可用；ZCode 会话找不到文件 → 返回空 |
| `export_session_transcript(session_id)` | 同上目录，导出干净对话行（覆盖层用） | `src/harness/claude_sessions.py:74-144` | 同上 |
| `rebuild_main(feed, s)` → `journal_plan` → `synthesize_history` | 先看本工程持久日志（`data/journal/<sid>.<epoch>.jsonl`）；覆盖全程就纯重放，否则「日志开始之前」的那段走 `transcript_for` 合成 | `src/harness/v4rebuild.py:95-156`、`354-412` | 旧会话：合成（可用）。ZCode 会话：纯重放（可用） |
| `harness_v4_older` | 投影内存分页，不读盘 | `src/harness/routes.py:1106-1122` | 可用 |
| `harness_sessions` | 只读 `claude_harness.json` | `src/harness/routes.py:1394-1535` | 可用；`has_history` 就是「有没有会话号」 |
| `_session_ctx_used(s)` | `~/.claude/projects/*/<会话号>.jsonl` 尾部 1MB 倒扫最新 usage；读不到才用进程里记的实时值 | `src/harness/session.py:3447-3514`（3465 拼目录） | 旧会话可用；ZCode 会话只有进程活着时有读数，**重启后归零** |
| `/rewind` 三个 `_rewind_jsonl*`、`/rescue` 的 `_rescue_plan` | 读并改写 jsonl | `src/harness/routes.py:326-650`、`653-809` | 旧会话可用；ZCode 会话 400「找不到会话转写文件」 |
| `/recoverable` 的 `_recover_scan`、`/recover` | 扫 `~/.claude/projects` 里不在注册表的 jsonl | `src/harness/routes.py:2003-2100`、`2105-2161` | 只认 Claude 孤儿 |
| `_check_peer_lines`（团队回传线实时检测） | 转写 jsonl | `src/harness/session.py:2329` | 无源（I2 报告已记） |
| 子代理三件：`SubagentReadModel`、`collect_main_facts`、watcher | 主 jsonl + `agent-*.meta.json` + `subagents/agent-*.jsonl` + `tasks/*.output` | `subagent_readmodel.py:84-165`、`subagent_projection.py:90-196`、`subagent_watch.py:84-312` | 全部无源 |
| 导出 / 斜杠 / 其它散点 | `routes.py:245-248`、`1153-1173`、`1663`、`1810` 各自拼了一遍 `~/.claude/projects` | — | 同上 |

### 1.3 各接口现在的数据源

| 接口 | 会话列表 | 历史 | 容量读数 |
|---|---|---|---|
| `GET /sessions` | `claude_harness.json` | — | `_session_ctx_used`（jsonl） |
| `GET /transcript` | — | `transcript_for`（jsonl） | — |
| `GET /v4/stream`、`/v4/older` | — | 持久日志重放 + 不足部分 jsonl 合成 | — |
| `GET /ctx` | — | — | `_session_ctx_used`（jsonl）+ 实时值兜底 |
| 发消息（`/connect`、`/send` → `revive_if_dead` → `start`） | — | — | 模型上下文来自 **ZCode 会话库**（经 `session/resume`） |

### 1.4 「旧会话」和「新会话」现在怎么区分

**没有任何字段区分**。`HarnessSession` 与元数据里只有一个 `session_id`：Claude 时代它是 UUID，ZCode 时代它是 `sess_…`。代码里唯一的事实判据是 `revive_if_dead` 的 `if not self.session_id and not fresh: return False`（`session.py:1116`）——只看有没有会话号，不看它是哪家的。一切按「有会话号就去 `session/resume`」处理，旧会话因此撞上 §3 的路径。

## 2. 实测结果

隔离口径同 I7（`FC_STATE_DIR` / `FC_ENDPOINT_FILE` / `--headless`，用户目录、临时目录、`APPDATA` 全指进沙箱，被测进程自报路径过闸门 46/46）。旧会话数据是 C 盘原件的**只读拷贝**，放在沙箱的假用户目录下，被测进程看不到 C 盘。详见研究记录 §1。

### 2.1 旧会话：看历史

样本三条（worktree 元数据里有真实会话号的那三条）：

| 旧会话 | jsonl | `/transcript` | `/v4/stream` 首屏 | `/v4/older` |
|---|---|---|---|---|
| `70bc25dd`（原 DeepSeek，沙箱副本改到智谱） | 7.7MB | 826 行，296ms | 630 行，`older: true`，5.5 秒 | 能翻更早的行 |
| `36a8cc71`（智谱） | 26.5MB | 2390 行（含 7 段子代理），741ms | 990 行，`older: true`，6.3 秒 | 能翻更早的行 |

【实测】链路：沙箱里没有这几条的持久日志 → `journal_plan` 返回空 → `synthesize_history` 全程合成 → `transcript_for` 读 jsonl。用户真实环境里主工作区 `data/journal` 有旧会话的日志，会是「前段合成 + 后段重放」，行数只会更多。冷合成 5～6 秒值得记一笔：旧会话第一次打开要等这么久，之后投影常驻。

### 2.2 旧会话：接着聊

【实测】`POST /connect {sid}` → **400** `{"err": "会话已失效（无法恢复上下文）"}`，5.2 秒。`POST /send {sid, text}` → **400** `{"err": "会话已失效，请新建会话"}`，4.4 秒。两次都没有发出任何模型请求。

重试的副作用（【实测】两次失败之后）：

- 元数据里这条旧会话的 `session_id` 从 UUID 变成了回退时建的空会话号 `sess_72cf0de3…`，`lineage` 变成 `[旧 UUID, sess_72cf0de3…]`；
- `/recoverable` 里冒出这个旧 UUID 的 jsonl——它被当成「孤儿会话」了（因为注册表里已经没有这个会话号）；
- 每失败一次都会回退新建一个空会话（没发过消息，库里不落会话行），它的会话号被写进元数据与血统链；下次重试拿这个空会话号去续，又因「库里没有」被拒，再回退、再失败，血统链再长一节。

界面回放不受影响（血统链里留着旧 UUID，`transcript_for` 照样读得到 jsonl）。

### 2.3 新 ZCode 会话

【实测】新建会话（智谱 · `glm-5.3-flash`）发两轮，再派一个 Explore 子代理：

| 接口 | 进程在时 | 后端重启后 |
|---|---|---|
| `/sessions` | 在列表里，`session_id` 是 `sess_…`，`ctxUsed: 24344` | 在列表里，`alive: false`，**`ctxUsed: 0`** |
| `/transcript` | **0 行** | **0 行** |
| `/v4/stream` 首屏 | 8 行（持久日志重放） | 9 行（多一条退出标记），代际不变 |
| `/v4/older` | 0 行、`more: false`（本来就只有 8 行，正确） | 同 |
| `/ctx` | `used: 24344`，`usedSource: lastResult` | **`used: 0`，`usedSource: none`** |
| `/rewind turns=1` | — | 400「找不到会话转写文件」 |
| `/rescue` | — | 400「找不到会话转写文件」 |
| `/agents`（派过子代理之后） | `{}` | — |
| 主窗里的子代理行 | 有：`subagent{agentType: Explore, status: success, summary}` 与 `tool_call` | — |

【实测】子会话 `sess_subagent_agent_9417500e…` 与父会话**在同一个 `db.sqlite`**：`parent_id` 指向父会话、`task_type: subagent_child`；它的 `reasoning`（两段）、`tool: Bash`、结论文本、`tool_usage` 行都在，只读打开就能读全。也就是说子代理窗格「过程内容」的读源是现成的，只是现在没人去读。

### 2.4 基座探针（独立于被测后端的另一套沙箱根）

| 探针 | 结果 |
|---|---|
| R：`session/resume` 一个库里没有的 UUID，再 `session/create`，再 `session/subscribe` | 【实测】续会话回 `-32603 project.session-lineage-invalid`（2088ms，进程存活）；建会话成功、订阅成功、8 秒后仍存活、退出码 0 |
| R2：同上，建会话带 2 个 MCP server | 【实测】同样全通（建会话 1111ms） |
| H：照会话层的方式构造 `HarnessSession` 调 `start()` | 【实测】稳定失败：`start()` 4.9 秒抛 `session/subscribe 失败：[-32004] Session runtime is not ready` |
| I：`session/create` 带 `importedHistory`，不先续会话 | 【实测】建会话成功（3082ms，快照里 25 条导入消息，标题按导入的来）；**但返回快照里 `model_current` 是 `null`、档位未启用**，随后发消息回合失败 `Select a model before continuing` |
| I + 补法：建会话后 `session/setModel` + `session/setThoughtLevel` | 【实测】两轮提问都正常收口。问「我发的第一条消息是什么」→ 模型原样复述了导入的真实旧会话首条消息（连同两个截图附件的路径）；问暗号 → `ZEBRA-I4-7731` |
| X：另起一个基座进程 `session/resume` 导入后的会话 | 【实测】成功（2945ms，35 条消息），模型仍答出暗号，并复述了最早那条报错以及导入历史里的排查结论。续会话后不必再下发模型 |
| W：`session/send` 发 `/rewind message <消息号>` | 【实测】被当斜杠命令执行：30ms 收口、不调模型、响应 `Rewound conversation to before message …`、期间出 `rewind.triggered` |
| W2：回退之后 | 【实测】库里 `session.revert` 记了 35 条保留消息号与回退目标，消息一条没删（仍 37 条）；**新进程续会话后模型只记得回退点之前的内容**；`session/read` 返回的仍是全部 37 条（没按 `revert` 裁）。无参 `/rewind` → `No workspace checkpoint is available yet.` |
| 方法是否注册 | 【实测】`session/rewind`、`session/rewindCascade` → -32601 已删；`session/fork` 在（参数形状不同）；`v4/command` 在（回的是载荷校验失败，说明通道可达）；`session/messages`、`session/list`、`session/events` 可用 |

## 3. 根因：旧会话续聊失败的缺陷

【源码 + 实测 H】`src/harness/session.py` 的 `_zcode_open`（654-676）：

```python
sid = self.session_id                                  # 656  此时是旧的 Claude UUID
...
else:
    try:
        res = client.call("session/resume", dict(base, sessionId=sid, **extra))      # 670
    except Exception as e:
        res = self._zcode_resume_fallback(client, e, prepared, base, extra)           # 672 里面把 self.session_id 换成了新会话号
    self._zcode_align_model(client, res, prepared)
client.call("session/subscribe", {"sessionId": sid, ...})                             # 674 ← sid 还是旧的 UUID
if self._ztr is not None:
    self._ztr.bind(sid)                                                               # 676 ← 同样过期
```

`_zcode_resume_fallback`（678-695）在 692 行把新会话号写进 `self.session_id`，但调用方手里的局部变量 `sid` 没跟着换。于是订阅发给了那个续会话失败的旧 UUID——它的运行时状态是 `unloaded`（`ensureReady` 失败 `project.session-lineage-invalid`）——基座回 `-32004 Session runtime is not ready`。`_zcode_boot` 的 `except` 随即 `_zcode_drop` 把刚建好的新会话关掉。

探针 H 的协议调用序列把它钉死了：`resume`（2023ms，-32603）→ `create`（1237ms，成功）→ `subscribe`（**2ms**，-32004）→ `close`（883ms）；通知序列里新会话 3197ms 已经 `ready`、两个 MCP 都连上了，订阅却给了另一个会话号。裸客户端走同样顺序（探针 R / R2）是通的，差别只在这一处。

这是 I2 报告 §6.4 里自己标注「没经实跑」的那条回退路径。它不影响 ZCode 会话（它们的 `session/resume` 成功，不走回退）。

**但修掉它并不等于旧会话能聊**：回退新建的会话是空的，模型看不到旧历史（I2 报告与第二阶段规划都已指出）。所以 §5 的方案让旧会话**根本不走** `session/resume`，从源头绕开这条路径；这个缺陷照样要修，因为「ZCode 会话库被清过」的场景仍会走到它。

## 4. 方案对比：旧会话怎么接上

目标：旧会话照常看历史 + 继续对话不丢上下文；旧数据只读不动；迁移前可备份、可回滚。

| | A. 官方导入口 `importedHistory` | B. 直接写 SQLite 当种子 | C. 首轮上下文注入（第一条消息里带历史文本） | D. 不迁移，只修回退缺陷 |
|---|---|---|---|---|
| 做法 | 旧 jsonl → 「用户一轮 + 助手一轮」文本 → `session/create` 带 `importedHistory` → 下发模型与档位 | 自己按 ZCode 的表结构往 `message` / `part` 写行，再 `session/resume` | 新建空会话，把历史压成一段文本放进第一条用户消息 | 修 §3 的缺陷，旧会话发消息时开一个空的新会话 |
| 可行性 | 【实测】通，含跨进程 | 未实跑；表结构见 §1.1 | 未实跑；协议上没有障碍 | 【实测】修后可聊 |
| 模型看得到历史 | 是，持久 | 取决于写行是否合规（`anchor`、`semantics`、`sequence`、`session_entry` 一个都不能少） | 是，但只在那一条消息里 | **否** |
| 历史能回退 / 分叉 | 能（基座原生能力） | 理论上能 | 不能（历史不是消息） | — |
| 保真度 | 纯文本：思考、工具调用与结果不进模型上下文（ZCode 官方解析器同款取舍；可增强，见 §5.3） | 可以更高，但得自己保证每一行都让基座认 | 可以更高 | 无 |
| 风险 | 低：写库的是基座自己，走它的存储接口，表结构变了是它自己的事 | **高**：ZCode 对表结构没有承诺（27 个迁移版本摆在那里），没有校验，没有迁移；写坏一个字段，会话轻则续不上、重则把整个库弄坏；还有 WAL 并发 | 低～中：历史塞进一条消息，后续每次压缩都带着它；超长会话首轮就爆窗 | 中：丢上下文是用户明确不能接受的 |
| 工作量 | 小：一个解析函数 + 建会话参数 + 修缺陷 | 中～大：要逆向所有必填字段并长期跟着基座升级 | 小 | 最小 |
| 旧数据 | 只读 | 只读 | 只读 | 只读 |

**不选 B 的理由**：任务书已点明「风险 = ZCode 无 schema 承诺 / 校验 / 迁移」。实测里导入路径落下的行给了旁证——导入的 user 行没有 `anchor`，assistant 行的 `parentID` 指向上一条 user 行，`session_entry` 一行都不写（所以模型是空的）；这些都得踩准。`restore-legacy-sessions-plugin` 是 ZCode 官方做过的同类事，但它迁的是**旧版 ZCode 自己**的会话快照（`~/.zcode/v2/sessions` → `cli/db/db.sqlite`），不是 Claude 会话，而且明确「不启动旧 runtime」——它只求列表里看得见，不要求能接着聊。

**不选 C 的理由**：历史不是「消息」，基座的回退、分叉、压缩都把它当一条普通输入对待；本工程的回退与容量判定也要另起一套语义。D 被用户令直接排除。

**选 A**，并把 D 的缺陷修掉作为兜底。

## 5. 推荐方案：惰性迁移

### 5.1 一句话

旧会话**看**，照旧读 jsonl；旧会话**聊**，第一次发消息时把旧历史导入基座成一个 ZCode 会话，之后就是普通的 ZCode 会话。

### 5.2 流程

1. **加来源标记**。`HarnessSession` 与元数据新增 `engine` 字段：`"claude"`（旧会话）/ `"zcode"`（新会话）。元数据里没有这个键的老条目按会话号形态判：`sess_` 开头是 `"zcode"`，否则 `"claude"`。新会话建档时写 `"zcode"`。`to_meta()`、`_get_or_create()` 同步。
2. **发消息入口分流**。`start()` 里（`_zcode_open` 之前）：`engine == "claude"` 且尚未迁移 → 走「迁移建会话」，**不发 `session/resume`**。已迁移（`engine == "zcode"`）→ 现有逻辑。`/connect` 与 `/send` 都经 `revive_if_dead → start()`，一个入口覆盖两路。
3. **迁移建会话**（新函数，建议 `src/harness/zcode_migrate.py`）：
   1. 解析旧 jsonl → 导入消息（§5.3），纯函数、不认识会话、不调模型；
   2. 备份元数据条目（§5.5）；
   3. `session/create{workspace, mode: "yolo", model, thoughtLevel, mcpServers, importedHistory}`；
   4. **紧接着** `session/setModel` + `session/setThoughtLevel`（【实测】导入后快照里模型是空的，不下发第一回合就 `Select a model before continuing`）——这一步可以直接交给 `_zcode_align_model`，它本来就是「比对快照里的当前模型，不一样就下发」，迁移路径把它的返回值改成必调；
   5. 旧会话号进 `lineage`，`self.session_id = 新会话号`，`engine = "zcode"`，`sync_meta()` **立刻落盘**；
   6. 往会话流里发一条提示（`sysnote`）：「已把 N 轮历史带给基座，从这里起接着聊」；
   7. 之后订阅、绑定翻译器——用 `self.session_id`，不再用局部 `sid`（§3 的修法）。
4. **界面回放不变**。`lineage` 里留着旧 UUID，`transcript_for` 照旧从 jsonl 合成旧历史；新回合由持久日志重放。现有 `journal_plan` 的分界机制天然支持：迁移后的持久日志头 `seq > 0` → 标 `partial`（可信）→ 日志开始之前合成、之后重放（`eventlog/journal.py:247-252`、`v4rebuild.py:95-123`）。**不换代、不动前端游标**。ZCode 库里的导入历史只服务模型上下文，与界面回放各走各的。
5. **幂等**。判定靠元数据：`engine == "zcode"` 就不再迁移。崩溃窗口是「建会话成功」到 `sync_meta()` 之间——这一下里崩了，下次会再导入一遍，库里多出一个只含导入历史、没有你发的消息的 ZCode 会话。首版接受（它不含新的用户数据，`/delete` 连带清目录）；要收紧就在建会话前先往元数据里写一个 `migrating` 标记、成功后清掉。

### 5.3 导入消息的取舍

`importedHistory.messages[]` 只有 `role: user | assistant` 与 `content: string`，所以只能给模型**文本**。分三档：

| 档 | 内容 | 适用 |
|---|---|---|
| 标准（默认） | 用户可见文本（跳过 `isMeta`、`tool_result`、命令回显、附件标注）+ 助手正文（`text` 块拼接，一轮内多条 assistant 行聚成一条） | 全部旧会话。与 ZCode 官方解析器同一取舍（`claudeNativeSessionImportParser.ts:154-235`、`267-368`） |
| 增强（可选开关，默认关） | 标准档 + 每次工具调用一行摘要（工具名 + 关键参数）+ 工具结果截断到 400 字 | 用户觉得「接着聊时它忘了之前查过什么」再开 |
| 超长会话 | 按预算从最新往前截；最早的部分若有 Claude 的压缩摘要行（`isCompactSummary`）就以一条「早期对话摘要」放在最前 | 导入后估算超过预算的会话 |

规模参考（【实测】三个真实旧会话，token 按 4 字符估）：

| 旧会话 | jsonl | 用户轮 | 消息数 | 标准档 | 增强档 |
|---|---|---|---|---|---|
| `e0af7551` | 7.7MB | 36 | 72 | 37K 字符 ≈ 9K token | ≈ 55K token |
| `c342fa38` | 1.1MB | 1 | 2 | 4.5K 字符 | ≈ 6K token |
| `18ad684d` | 26.5MB | 78 | 155 | 235K 字符 ≈ 59K token | ≈ 205K token |

标准档最大的才 59K token，1M 窗口毫无压力；增强档能到 205K，所以增强档必须带预算上限（建议 150K token，超了从最早的轮次开始丢，并在提示里说明丢了多少轮）。

协议细节（【实测】）：可选字段不能显式给 `null`，没有就整个不带（`updatedAt: null` 会被 `-32602` 拒收）；`messages` 至少一条；时间戳基座会自己收敛成单调递增；没有一条可见消息的会话（空会话、只有工具结果的会话）不导入，直接当新会话。

### 5.4 旧数据只读不动

- jsonl 只读：迁移不写、不改名、不搬家。迁移之后旧会话的 `/rewind` 不再截断 jsonl（§7.1）。
- 界面回放继续读 jsonl。哪天用户清了 `~/.claude/projects`，迁移过的会话**模型上下文不受影响**（在 ZCode 库里），只是界面回放没了迁移前的那段——这与「未迁移的旧会话」行为一致，不是回归。

### 5.5 备份与回滚

- **备份**：迁移前把该会话的元数据条目原样追加到 `data/zcode_migrate_backup.jsonl`（一行一条，带 `sid` 与迁移前后的会话号）；jsonl 本来就不动，不需要拷。
- **回滚**（手动，出问题时）：把元数据里的 `engine` 改回 `"claude"`、`session_id` 改回旧 UUID、`lineage` 去掉迁移那一节，重启后端即回到迁移前（旧历史照旧可看，发消息会重新迁移）。迁移产生的 ZCode 会话目录随 `/delete` 一起清。
- 首版不做界面上的回滚按钮。

## 6. ZCode SQLite 数据源：`zcode_store.py`

### 6.1 定位

**只读**。一个模块把 `sessions/<harness sid>/db.sqlite` 读成统一模型，别的模块只跟它打交道，不许自己拼 SQL。写库的事一律交给基座（经协议）。

```python
# src/harness/zcode_store.py
def db_path(sid) -> str | None                       # 存在且非空才返回
def open_ro(sid) -> sqlite3.Connection               # uri mode=ro；WAL 库照常能读到已提交数据（实测）
def session_row(sid, base_session_id) -> dict        # session 行：title、time_created、time_updated、revert、last_outcome、parent_id
def child_sessions(sid, base_session_id) -> list     # parent_id 指向它的子会话（子代理）
def messages(sid, base_session_id, active_only=True) -> list[Message]
    # Message: {id, role, sequence, time_created, kind(semantics.kind), synthetic, model, tokens, parts[], anchor}
    #   parts: [{type: text|reasoning|tool|step-start|step-finish|timeline, text, tool, callID, state{status,input,output}, time}]
    #   active_only=True 时按 session.revert.keptMessageIDs 裁剪活动链（session/read 自己不裁，实测）
def last_context_used(sid, base_session_id) -> int   # 最近一次主链请求的输入侧：model_usage 里 query_source=='main_turn'
                                                    #   的最新一行 input_tokens + cache_read + cache_creation
                                                    #   （基座的 input_tokens 已含缓存读写，同翻译层口径）
def usage_summary(sid, base_session_id) -> dict      # turn_usage / model_usage 汇总（累计、回合数）
def list_sessions(root=None) -> list[dict]           # 扫 data/zcode/sessions/*/db.sqlite 的 session 行（/recoverable 用）
```

约定：库文件不存在、表不存在、JSON 解析失败一律返回空并记一条日志，**不抛**——读源坏了不能挡住会话列表。扫描前先认 `schema_migration` 的最新版本号，超出已验证范围（实测 0.18.4、27 个版本）只告警不拒绝。

### 6.2 双源并存与分流

按会话的 `engine` 分流，旧会话不改：

| 读源 | `engine == "claude"`（未迁移） | `engine == "zcode"`（含迁移后的旧会话） |
|---|---|---|
| 界面回放（`transcript_for`） | jsonl | **迁移前的段仍读 jsonl**（血统链）；迁移后的段靠持久日志重放（现有机制，不改） |
| `/transcript` 接口 | jsonl | 持久日志里的历史行 + 旧 jsonl 的前段（新函数，把两段按时刻并起来） |
| 容量读数（`_session_ctx_used`） | jsonl 尾扫（不改） | `zcode_store.last_context_used`，实时值兜底 |
| 会话列表 | `claude_harness.json` | 同左；标题、时间可用 ZCode 库的补充（基座会自己生成标题） |
| 子代理（读模型、投影、监视） | Claude 盘（不改） | `child_sessions` + 子会话的 `messages`（同库）+ `session/subagents` 查询 |
| 回退、救援 | jsonl 截断（不改） | 基座语义（§7） |
| 孤儿恢复 | 扫 jsonl | 扫 `data/zcode/sessions/*/db.sqlite`（两类都列） |

分流点只放一处：建议在 `HarnessSession` 上给一个 `store()` 访问器（按 `engine` 返回「jsonl 读源」或「ZCode 读源」两个适配器），各读取方改成向它要数据，不在每个读取方各写一遍 `if engine == ...`。

### 6.3 列表、历史、容量怎么切

- **`/sessions`**：列表来源不变（本工程注册表）。`ctxUsed` 改走分流读源；`has_history` 对 ZCode 会话改成「库里有非合成消息」。
- **`/transcript`**：ZCode 会话现在恒为空。两条路可选，推荐后者：
  - 读 `zcode_store.messages()`，再把 ZCode 的消息翻成气泡行（role: user / assistant / thinking / tool / sysnote）——多一套翻译；
  - **直接从持久日志取历史行**（`synthesize_history` 已经会产出与实时同形的信封，`V4Feed` 里已经有行）——给 `/transcript` 加一个「从投影取」的分支。前端若已全面走 v4 投影，这个接口可以标废弃。
- **`/v4/older`**：不用动（投影内存分页）。要记一笔的是冷建耗时：旧会话全程合成 5～6 秒；可以考虑在迁移时把合成的信封固化成一份「前段快照」，但首版不做。
- **容量读数**：重启后 `/ctx`、`/sessions.ctxUsed` 归零（【实测】）。切到 `last_context_used` 后即有值，顺带关掉 I7 的观察 1。

### 6.4 子代理三件

【实测】子会话的思考、工具、结论、`tool_usage` 全在同库，`storage/cli/agents/<会话号>/<agentId>/` 下还有输出文件。三件都可以换成：

- 读模型（`SubagentReadModel`）：ZCode 会话的事实表从 `child_sessions` + 子会话 `messages` 构建；`agentId` 取自子会话号（`sess_subagent_agent_<agentId>`）与父会话里 Agent 工具 `tool` part 的 `metadata.agentId`。
- 投影（`collect_main_facts` / `project`）：输入从 jsonl 行换成 `messages()`；镜像事件（翻译层已经在发）照旧。
- 监视（`subagent_watch`）：基座模式下不需要扫盘——`v4_sub_ingest` 已在有人订阅时喂行；冷建改为按需从库里取子会话消息喂一遍。

这一块是 I4 里工作量最大的，建议排在迁移与容量读数之后单独立项。

## 7. 回退、救援、恢复的替代实现

### 7.1 `/rewind`

- **ZCode 会话**：【实测】可达路径是 `session/send{content: "/rewind message <用户消息号>"}`。实现：从 `zcode_store.messages()` 取活动链里倒数第 n 条用户消息的消息号 → 发斜杠命令 → 等 `turn.completed`（响应 `Rewind conversation to before message …`）与 `rewind.triggered` 事件 → 翻译层把它翻成本工程的 `raw` 标记并换代。**不调模型、不杀进程**（比旧实现快，也没有「截断时进程在写」的竞态）。
  - 需要一个「发命令不发气泡」的发送通道：现有 `send_message` 会先发 `user_echo`，斜杠命令不能走它。
  - 消息级回退（`anchor` / `ts`）：在活动链里找匹配的用户消息号即可。
  - 基座约束：目标被压缩边界覆盖时会被拒绝或要求分叉——如实把基座的原话给用户。
  - 界面：基座不删消息，靠 `revert` 裁活动链。本工程的界面回放读的是持久日志，需要在换代后的重建里知道「从哪条起不画」——把回退目标对应的时刻记进现有的 `_rewind_mark` 区间即可（`transcript._rewind_mark`）。
- **迁移后的旧会话**：首版只允许回退到**迁移点之后**的回合（界面上就是迁移提示之后的内容）。迁移前的历史是只读档案，不开放回退；用户点了就提示「这一段是迁移前的时间线，不能回退」。理由：jsonl 不动，界面回放的那一段没法跟着裁，开放会造成界面与模型上下文不一致。
- **未迁移的旧会话**：维持现状（【实测】仍可用：截断 jsonl、留全量备份、换代），不改。

### 7.2 `/rescue`

- **ZCode 会话**：基座自带自动压缩，爆窗的概率本身低了很多。`/rescue` 的新语义 = 「立即压缩」：调 `session/compact`（方法在表里，【未验证】实跑形状与事件）；「丢中部最大回合」的逻辑不再需要——压缩后容量读数从 `last_context_used` 取。自动续跑末回合的那一段可以保留。
- **旧会话**：未迁移照旧；迁移后同 ZCode 会话。

### 7.3 `/recoverable`、`/recover`

- 现状只认 Claude 孤儿。改成两类都列：jsonl 孤儿（原有逻辑）+ `data/zcode/sessions/*/db.sqlite` 的 `session` 行里不在注册表的会话（`parent_id` 为空、`task_type == "interactive"`）。会话目录名就是 harness sid，恢复时补一条元数据（`engine: "zcode"`、`session_id`、标题与时间取库里的行）。
- 迁移会消除现在那种「重试把会话号换掉、旧 jsonl 变孤儿」的假孤儿（§2.2）。

## 8. 改动文件清单（实施时的预估）

| 文件 | 改动 |
|---|---|
| `src/harness/zcode_migrate.py` | **新**：jsonl → 导入消息（三档）、备份与回滚标记、迁移建会话的参数拼装。纯函数为主 |
| `src/harness/zcode_store.py` | **新**：§6.1 的只读接口 |
| `src/harness/session.py` | `engine` 字段与持久化；`start()` 分流；迁移建会话；`_zcode_open` 改用 `self.session_id`（§3 的修法）；发命令的通道；`_session_ctx_used` 走分流读源 |
| `src/harness/lifecycle.py` | `_get_or_create` 恢复 `engine`（缺省按会话号形态判） |
| `src/harness/zcode_translate.py` | 翻译 `rewind.triggered`；斜杠命令回合不画用户气泡 |
| `src/harness/routes.py` | `/rewind`、`/rescue`、`/recoverable`、`/recover`、`/transcript`、`/sessions` 按 `engine` 分流；`_rewind_jsonl*`、`_rescue_plan` 保留给未迁移的旧会话 |
| `src/harness/transcript.py` | 迁移会话的回退区间对 jsonl 前段生效的判据（首版只需「迁移点之前不可回退」） |
| `src/harness/subagent_readmodel.py`、`subagent_projection.py`、`subagent_watch.py` | 换读源（建议单独立项，见 §6.4） |
| `tests/test_zcode_migrate.py`、`tests/test_zcode_store.py` | 新 |
| `tests/test_session_launch.py`、`test_zcode_translate.py`、`test_v4stream.py` | 补分流与迁移的用例 |

规模预估：不含子代理三件，源码改动 6～7 个文件、约 800～1200 行；含子代理三件再加 3 个文件。

## 9. 测试与验收

### 9.1 测试（与实现一一对应）

- 解析：三个真实旧会话的裁剪副本 → 导入消息的条数、角色序列、与 §5.3 的规模表对拍；`isMeta`、`tool_result`、命令回显、附件标注、压缩摘要行各自的取舍各一条；无可见消息的会话返回空。
- 迁移状态机：未迁移 → 发消息 → 只发 `session/create`（不发 `resume`）→ 建会话参数里带 `importedHistory` → 紧跟 `setModel` + `setThoughtLevel` → 元数据立刻落盘（`engine`、`session_id`、`lineage`）；已迁移 → 走 `resume`；建会话失败 → 元数据不变、备份在；建会话成功但落盘前抛错 → 下次重新迁移且不重复导入到同一个会话。
- §3 的回归：`session/resume` 被拒 → 回退建会话 → 订阅用的是**新**会话号、翻译器绑的也是新会话号（拿探针 H 的序列做断言）。
- 分流读源：`engine == "zcode"` 的会话 `/ctx` 在进程没起时也有读数；`/rewind`、`/rescue` 对它不再回「找不到会话转写文件」。
- `zcode_store`：用实测留下的库样本（stage0 的、沙箱里的）做只读断言——消息与片段的顺序、合成行被排除、子会话按 `parent_id` 归位、`revert` 裁剪、库文件损坏时返回空不抛。
- 守卫：`zcode_store` 里不许出现写语句（`insert` / `update` / `delete` / `create`），连接一律 `mode=ro`。

### 9.2 验收（用户可见）

1. 升级后打开工具：旧会话都在列表里，点开能看完整历史（与升级前一致）。
2. 给旧会话发一条消息：先看到一行「已把 N 轮历史带给基座」，然后正常回复；**问它之前聊过的内容，它答得上来**。
3. 关掉工具再打开，接着聊：上下文还在；列表里这条会话的容量读数不是 0。
4. 新 ZCode 会话：回退最近一轮生效（再问，它不记得那一轮）；重启后容量读数还在。
5. `~/.claude/projects` 下没有任何文件被改名、改写；`data/zcode_migrate_backup.jsonl` 里有迁移记录。

## 10. 风险

| 风险 | 说明 | 对策 |
|---|---|---|
| 导入后模型为空 | 【实测】带 `importedHistory` 的建会话即便传了 `model` 与 `thoughtLevel`，返回里模型仍是 `null` | 迁移路径强制下发模型与档位；用例钉住 |
| 基座升级改了导入口 | `importedHistory` 是 ZCode 桌面端在用的口，被删的概率低；但 fork 自构建，升级时要重验 | 升级清单里加一条「重跑迁移冒烟」 |
| 保真度不如人意 | 标准档只有对话文本，模型不知道之前调过什么工具、看过什么文件 | 增强档开关；提示里如实说明「工具过程没有带过来」 |
| 增强档超预算 | 最大样本 205K token | 预算上限 + 从最早丢 + 提示丢了多少轮 |
| 模型换家 | 旧会话原是 DeepSeek、现在切到智谱（或反之）：导入的是纯文本，与模型无关 | 无需处理；迁移用的是会话当前选的模型 |
| 团队成员会话 | 成员会话 `/send` 被拒（`_MEMBER_NO_SEND`），不会触发迁移；它被负责人唤醒时走 `revive_if_dead(fresh=…)` 那几处 | 分流点在 `start()`，两条路都覆盖；成员会话的迁移要带 `toolDenylist`（现有 `_zcode_session_extra` 已处理） |
| 只读打开 WAL 库 | 【实测】`mode=ro` 能读到已提交数据；但基座进程正写时读到的可能略旧 | 容量读数容忍一拍延迟；需要精确值时经协议问基座 |
| 冷合成耗时 | 旧会话第一次打开 5～6 秒 | 首版接受；记录在案，后续可做前段快照固化 |
| 回退与界面不一致 | 基座不删消息，界面回放读持久日志 | 换代 + 回退区间；迁移前的段不开放回退 |

## 11. 待用户拍板

1. **增强档默认开还是关**（§5.3）：默认关与 ZCode 官方一致、省 token；默认开则「接着聊」更连贯，但最长要多吃约 150K token。
2. **迁移时机**：本文推荐惰性迁移（第一次发消息时）。另一种是升级后启动时后台批量迁移——打开就能聊、没有第一次的等待，但一次导入几十个会话、每个都建一个基座会话，且用户可能再也不聊其中大部分。
3. **迁移后的旧会话能不能回退到迁移前**：本文推荐首版不开放（§7.1）。
4. **`/transcript` 接口**：ZCode 会话是否直接改成从投影取、或者标废弃（§6.3）。
5. **子代理三件换读源**是否单独立项（§6.4，工作量最大）。
