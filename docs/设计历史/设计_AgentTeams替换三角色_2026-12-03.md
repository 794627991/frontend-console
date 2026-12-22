# 设计：三角色 → Agent Teams 全面替换

> 用户令（2026-12-03）：
> **「三角色不要，完全升级成 Agent Teams，这是更高级的用法」**
> 审计强制机制（`audit.py` + `audit_hook.py`）**「不要了，全删」**。
> 先出设计文档，不写代码。

> **实施状态（2026-12-08）**：已按本文实施，三角色与审计机制从代码里整体退役（留工作区，
> 未提交、未打包，真机未验）。**第七·补节的架构降级已被推翻**——成员是独立会话，身份在
> 进程级，不需要降级。与本文的出入、用户拍板、留下来的通用件、真机待验项都写在
> **第十三节**；读本文时以第十三节为准。第一到十二节保持设计当时的原样。

---

## 零、结论先行

**这是一次「从纪律约束换成协作编排」的范式切换，不是功能增强。**

| | 三角色（现状） | Agent Teams（目标） |
|---|---|---|
| 谁决定派谁 | 机制（hook 拦：直改 150 行必须派 designer） | 模型（Lead 看任务板自决） |
| 审计什么时候做 | 回合结算自动兜底 | Lead 建一条带依赖的审核任务 |
| 子代理之间能否协作 | 不能，只能回报给我 | 能，共享任务板 + 任务依赖 |
| 并行任务怎么分工 | 我口头分配，无账本 | 任务板 CAS 抢任务，防重复 |
| 一次能做多复杂 | 单人串行 + 3 个专职代理 | 一棵树，任务 DAG |

**代价要明说**：删掉审计机制后，「直改 150 行必须出方案」这类约束**彻底消失**。以后改得对不对，取决于 Lead（也就是当前会话的模型）自己建不建审核任务。这是用户明确要的取舍，写在这里防止将来有人当 bug 报。

---

## 一、DSH 的 Agent Teams 是什么（调研事实）

### 1.1 不是一个包，是三个

| 包 | 行数 | 干什么 |
|---|---|---|
| `dsh-agent-team` | 1110 | 领域层：任务板（`task-board.ts` 282）、DAG 校验（`task-graph.ts` 69）、投影（`projection.ts` 217）、事件日志（`journal.ts` 75） |
| `dsh-tool-agent-team` | 235 | 模型侧四个工具：`team_task_create` / `team_task_list` / `team_task_get` / `team_task_update` |
| `dsh-client-ui-agent-team` | React | 前端面板：根会话页头，Subagent 树下方的只读任务板 |

`dsh-web-app` 的 `cordis.patch.yml` 默认加载。**不是 DSH 核心自带**，是可选 bundle。

### 1.2 核心数据模型（`types.ts` 原文）

```ts
export interface TeamTaskSnapshot {
  readonly id: TeamTaskId            // "task-1" 递增
  readonly revision: number          // 每次改 +1（CAS 用）
  readonly subject: string           // ≤200 字符
  readonly description: string       // ≤16384 字符
  readonly status: 'pending' | 'in_progress' | 'completed' | 'deleted'
  readonly ownerId?: SessionId
  readonly ownerName?: string        // 如 "reviewer/checker"
  readonly blockedBy: TeamTaskId[]   // DAG 依赖
  readonly writeScopes: string[]     // 建议性写入范围（仅提示）
}
```

### 1.3 DAG 校验（`task-graph.ts`）

四条拒绝规则，全部在每次写入前全量校验：

- **missing**：依赖的任务不存在或已删除
- **duplicate**：同一 `blockedBy` 重复
- **cycle**：自己阻塞自己（自引用），或成环
- **唯一性**：一个 Team 的 task id 不能重复

**没有优先级、没有预计工时、没有标签。** 就这四个字段。这是刻意做小的。

### 1.4 八个动作（`TeamTaskAction`）

```ts
'claim' | 'release' | 'edit' | 'set_dependencies' | 'complete' | 'reopen' | 'reassign' | 'delete'
```

权限模型（`task-board.ts` 原文）：

- `claim`：任何人都能抢**自己可开始**（ready = 所有 blockedBy 都 completed）的任务；已被别人抢则拒绝
- 其余需 **owner 或 Lead**（`lead = caller === root`）
- 所有修改带 `expectedRevision`，不符报 `TEAM_TASK_STALE_REVISION`

**这是乐观锁**：两个代理同时改同一个任务，后到的那个报错重读，不会静默覆盖。

### 1.5 四个模型工具（`dsh-tool-agent-team` 原文）

```
team_task_create(subject, description, blocked_by?, write_scopes?)
team_task_list(status?)
team_task_get(task_id)
team_task_update(task_id, expected_revision, action, ...)
```

**模型的用法**（README 原文）：

> *"Shared-task workflow is list, get, claim with the current revision, perform the work, then complete. Task readiness never starts an owner. The root agent must wait for required teammates before giving the final answer."*

关键：**claim 了任务 ≠ 自动开始干活**。任务板只是账本，干活还是靠 `send_message` 叫醒队友（或队友自己在轮询）。

### 1.6 DSH 自己的已知限制（README 原文，照抄防我们踩同样的坑）

- **单进程**：不提供 worktree、远程成员、合并或文件系统锁
- **write scope 仅作提示**：Bash / formatter / 代码生成器都能绕过，Lead 必须自己检查最终 diff
- **不会自动释放 owner**：成员死了、被 interrupt、进程退出，任务仍挂在它名下
- **任务更新不会唤醒成员**：需要成员继续工作要发明确消息
- **通信限定在一棵树内**：不能跨 Team 发消息
- **全量广播**：每次变更把整个未删除任务板推给所有浏览器

---

## 二、现状盘点（我们要删的和要建的）

### 2.1 要删的

| 文件 | 行数 | 内容 |
|---|---|---|
| `src/harness/roles.py` | 928 | 三角色定义、模型档位、安装 agent md、`audit_gate_check`、`roles_bridge_text` |
| `src/harness/audit.py` | 317 | 回合结算审计：工具调用记录解析、直改行数统计、违规判定 |
| `src/harness/audit_hook.py` | 104 | 审计子进程入口 |
| 合计 | **1349** | |

**连带改动点**：

| 位置 | 现在 | 之后 |
|---|---|---|
| `src/harness/bridges.py:66` | `from .roles import roles_bridge_text, install_roles_agents, audit_verdict, audit_gate_check` | 删；`bridges.py` 里的 `TOKEN_RULES` 保留（与会话注入无关） |
| `src/harness/session.py:14,306` | `install_roles_agents(eff_model)` + `design_limit` | 删；会话启动不再装 agent md |
| `src/harness/routes.py:17,1458,1482` | `audit_gate_check` 事中闸 | 删 |
| `src/harness/routes.py:2323-2480` | `harness_roles_info` 等角色配置路由 | 删（换成 team 路由） |
| `src/harness/plugin.py:29,46` | `audit_hook` 子进程入口、`roles` 在 EXPORTS | 删 |
| `src/harness/claude_default.py:717-1112` | `harness_roles` 节的读写、方案快照同步 | 删（配置键整体退役） |
| `web/js/harness/chatctl.js:448` | 角色状态展示 | 删 |
| `web/js/harness/managers.js:172` | 方案切换同步 `harness_roles` | 删 |
| `config.json` 的 `harness_roles` 节 | 用户已有配置 | **保留不删**（未知键透传，见 `roles_cfg` 注释）；新代码不读 |

**测试也要删**：`tests/test_roles_routing.py`、`tests/test_audit_and_stop.py`、`tests/test_audit_boundary.py`。

### 2.2 要建的

| 件 | 规模估计 | 说明 |
|---|---|---|
| `src/harness/team/` 子包 | ~900 行 | 领域层：task store + DAG + CAS |
| `src/harness/team_mcp.py` | ~250 行 | 四个 MCP 工具的独立 server |
| `src/harness/routes.py` 新增 team 路由 | ~150 行 | 前端读写任务板 |
| `web/js/harness/teamboard.js` | ~300 行 | 任务板面板 |
| 测试 | ~500 行 | DAG / CAS / 权限 / 工具契约 |

**为什么不放 `src/harness/team/` 而做成子包**：任务板会有 store / graph / 工具 schema 三部分，塞在 `harness/` 顶层会让本来 34 个文件的目录更长。但**必须放 harness 下**——它是 AI 会话的一部分，与 `subagent_projection.py`（679 行，已经在做子代理树投影）同域。

---

## 三、目标架构

### 3.1 后端结构

```
src/harness/
├── team/
│   ├── __init__.py         # 说明（零导入）
│   ├── store.py            # TeamTaskStore：持久化 + CAS + revision
│   ├── graph.py            # DAG 校验（missing/duplicate/cycle）
│   ├── types.py            # TaskSnapshot / TaskView dataclass
│   └── service.py          # TeamService：create/list/get/update 高层 API
├── team_mcp.py             # 四个工具的 MCP server（独立子进程，仿 ask_mcp.py）
└── routes.py               # + team 路由（读/写/SSE 推送）
```

### 3.2 存储：文件还是内存？

**选文件**，理由：

- DSH 的 Team 状态存在**会话日志**里（事件溯源）。我们的会话日志是 Claude Code 的 jsonl，写不进去。
- 我们的进程重启后任务板不能丢——Lead 和子代理可能跨越多轮对话。
- 落点：`<数据目录>/team/<root_sid>.json`。`root_sid` = 会话 id（`HARNESS_SID`）。
- 写入用 `app_state.replace_retry` 已有的原子写（临时文件 + `os.replace`），不要自己写。

**单个文件的格式**（整体重写，不做增量追加——任务板最多 256 条，全量重写 100KB 以内）：

```json
{
  "version": 1,
  "root_sid": "abc123",
  "next_task_number": 4,
  "enabled": true,
  "tasks": [
    {"id": "task-1", "revision": 2, "subject": "探查前端模块化现状",
     "description": "...", "status": "in_progress", "ownerId": "...",
     "ownerName": "scout", "blockedBy": [], "writeScopes": []}
  ]
}
```

### 3.3 并发：一个进程内，还是多进程？

**现实约束**：我们的 MCP server（`ask_mcp.py`、`vision_mcp.py`）是**独立子进程**，由 Claude Code 拉起。如果 `team_mcp.py` 也是独立进程，它会和主后端（Flask）抢着写同一个文件。

**方案**：**MCP 工具不直接写文件，走 HTTP 调后端**。

这是现成的模式——`src/harness/mcp_server.py`（1767 行）就是这么做的：所有 `tool_xxx(url, ...)` 都是 `_get`/`_post` 到后端路由。`ask_mcp.py` 也是（`POST /api/harness/ask/reply`）。

```
Claude Code
  ├── team_mcp.py（子进程）--HTTP--> 后端 Flask --写--> team/<sid>.json
  └── 主会话工具调用
```

**后端内用一把锁**：`threading.Lock` 保护读改写。Flask 是多线程的，CAS 判定必须在锁内完成。

### 3.4 权限模型（照抄 DSH，但要适配我们的实际情况）

| 动作 | 谁能做 | 我们的实现 |
|---|---|---|
| `create` | 任何人（根或子代理） | MCP 工具带 `HARNESS_SID`，后端记 `caller_sid` |
| `claim` | 任何 ready 任务，或已被自己占用 | 同上；`ready` = 所有 `blockedBy` 都 `completed` |
| `release/edit/set_dependencies/complete/reopen/delete` | owner 或 Lead | `caller_sid == task.ownerId` 或 `caller_sid == root_sid` |
| `reassign` | **仅 Lead** | 严格 `caller_sid == root_sid` |

**「Lead」怎么识别**：`root_sid` 存在任务板文件的头部。MCP server 启动时拿 `HARNESS_SID`——主会话的 sid 与子代理的 sid 不同（Claude Code 给每个子代理独立会话）。**需要验证一件事**：子代理的 `HARNESS_SID` 是否与主会话相同？如果相同，就分不出 Lead 和成员。

> **这是设计的第一风险点**，见第七节「待验证」。

### 3.5 前端面板（**布局已按 DSH 原图定稿，2026-12-03 用户两次纠错**）

**三条布局铁律（用户原话逐条对位，不许再改）：**

1. **「队员会话 tab」在标题行**——与「项目路径 + 会话名」同一行，横向可滚动。
   点哪个 tab 就把主区切到那个成员的会话。**这是「去哪点开队员会话」的唯一答案**；
   不要再造额外的 tab 行（我们主线 tab 条本来就装不下）。
2. **右侧面板叫「任务管理」，不叫「编队」**。DSH 截图里就是 `任务管理 · <会话标题>`
   + `1 个子代理 · 1 运行中`。
3. **成员树 / 共享任务板 / 后台任务三区全在右侧分屏里**，形态沿用
   `docs/调研与取证/dsh-agent-teams/proto/agent-teams-mainview.html` 定稿版。

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ 📁 D:\AI\前端控制台 │ 开发 │ 主会话·开发 │ 提取寄存器·A │ GPIO配置表·B │ … │ ●3运行中 │
└──────────────────────────────────────────────────────────────────────────────┘
                                ↑ 队员会话 tab：在标题行，横向滚动，点谁切谁
┌────────────────────────────────────────┬─────────────────────────────────────┐
│                                        │ 任务管理 · <会话标题>   1子代理 1运行中 │
│           当前选中会话                  │ 团队任务板 · 团队 6 成员 · 5 任务      │
│       （对话 / 某成员的会话）            ├─────────────────────────────────────┤
│                                        │  [树状图/平铺] [64%] [−][+][⟲]      │
│                                        │      ┌──────────────┐               │
│                                        │      │ 主代理 Lead  │               │
│                                        │      │ 97K/500K     │               │
│                                        │      └──────┬───────┘               │
│                                        │     ┌───────┴────────┐              │
│                                        │  ┌──┴───┐      ┌─────┴────┐         │
│                                        │  │子代理 │      │子代理    │         │
│                                        │  │470K ⚠ │      │61K       │         │
│                                        │  └───────┘      └──────────┘         │
│                                        ├─────────────────────────────────────┤
│                                        │ 共享任务板 5  → 后台任务 4            │
└────────────────────────────────────────┴─────────────────────────────────────┘
```

**联动规则**：树节点和标题行 tab 是同一份数据的两个入口——
点树节点 = 打开/切换到该成员的 tab；点 tab = 主区切过去。

**成员卡新增「上下文用量条」**（见 7.8）：子代理不能自动压缩，必须在面板上
提前看见谁快满了，而不是事后发现超窗。

**原 DSH 截图对位表**（用户 2026-12-03 给的原图）：

```
┌─────────────────────────────────────────┐
│ 任务管理 · <会话标题>      1个子代理 1运行中 │
│ 团队任务板  团队 1成员 · 0任务              │
│ [全部] [lead]              [+ 新建任务]     │
│ ┌─────────────────────────────────────┐ │
│ │ 暂无共享任务                          │ │
│ └─────────────────────────────────────┘ │
│                                          │
│         ┌──────────────┐                │
│         │ 主代理        │                │
│         │ 无按键产品U-Boot│              │
│         │ 短接调试模式方案│              │
│         │ 正在分析请求   │                │
│         └──────┬───────┘                │
│                │                        │
│         ┌──────┴───────┐                │
│         │ 子代理 可连接 │                │
│         │ Extract UART/ │                │
│         │ pinmux registers              │
│         │ 正在分析请求  │                │
│         └──────────────┘                │
│                        [树状图] [123%]   │
├─────────────────────────────────────────┤
│ 后台任务 4                    4 个后台任务 │
│ • pwsh  $p="\\10.1.74.239\...\uboot"; 已完成 │
│ • pwsh  $p="\\10.1.74.239\...\uboot"; 已完成 │
│ • pwsh  $tmp="C:\Users\...\pwdfork"; 已终止 │
│ • pwsh  $root="\\10.1.74.239\...\uboot" 已完成│
└─────────────────────────────────────────┘
```

**上区（Agent 树状图）——被我的初稿完全漏掉了**：

- 每个成员一个卡片：**角色标签**（主代理 / 子代理·可连接）+ **当前在干什么**
  （「正在分析请求」/「Extract UART/pinmux registers from PDF」）
- 有**父子连线**，画成一棵树
- 卡片有状态色（运行中高亮边框）
- 右上「树状图 / 123%」是布局切换与缩放

**这才是「能看到每一个成员在干什么」**——不是我初稿写的「只读任务列表」。

**下区（后台任务）**：

- `run_in_background` 的 Bash/pwsh 命令，每条一行摘要 + 状态（已完成 / 已终止）
- 与子代理树分开——一个是 AI 代理，一个是本地进程

**UI 上我们有什么**：`web/js/harness/subpane.js`（子代理窗格，已有胶囊/tab 形态）
+ `src/harness/subagent_projection.py`（679 行，已能算出每个子代理的状态、当前
工具、最后动作）。**投影侧的数据基本够用**，缺的是「树状图布局」这种画法。

**数据流**：

```
GET /api/harness/team/board?sid=xxx     → 任务板（上区下半）
GET /api/harness/team/members?sid=xxx   → 成员树（上区上半，复用现有投影）
GET /api/harness/team/jobs?sid=xxx      → 后台任务（下区）
前端 2s 轮询三者 → 渲染
```

**为什么轮询不用 SSE**：三份数据量都很小，变更频率低。复用现有 harness SSE
（`routes.py:1182`）要改事件类型，侵入太大。DSH 也是全量广播（见 1.6）。

**只读**：任务板不提供修改控件（与 DSH 一致）。模型通过工具改，用户只看。
**但**「+ 新建任务」按钮 DSH 是有的——那是给用户直接在界面上建任务的入口。
我们要不要做，见第七节新增风险点。

**布局形态（已定稿，见 3.6 原型）**：

不是缩进列表，也不是 SVG 自由画布，而是**嵌套 `ul` 树 + CSS 连线**：

- 主干：`ul::before` 一条竖线，长度由 JS 实测「最后一张子卡中心」写入 `--trunk-h`
- 横线：每张子卡自己的 `.node::before`，`top:50%` 相对卡片定位
- 视口固定 400px + `transform` 平移缩放 + 树状图/平铺切换

**为什么不用 SVG 画布**：原型实测发现 `getBoundingClientRect` 受 `transform`
缩放干扰，线会跑偏；换成「JS 只算长度、CSS 画线」后四组 `dx=0/dy=0` 精确对齐。

**为什么横线必须挂在卡片上**：挂在 `li` 上时 `top:50%` 算的是 `li` 高度，而
`li` 内含嵌套子 `ul`，高度 ≠ 卡片高度——这是前 4 轮对不齐的根因。

### 3.6 效果原型（**定稿版**，可打开看）

**定稿文件**：`docs/调研与取证/dsh-agent-teams/proto/agent-teams-mainview.html`
（一个文件，自已带全部样式与脚本）。打开方式：

```
cd docs/调研与取证/dsh-agent-teams/proto
python -m http.server 8791 --bind 127.0.0.1
# 然后用 AI 浏览器打开 http://127.0.0.1:8791/agent-teams-mainview.html
```

> 历史文件 `agent-teams-panel.html` 是**早期只有右侧面板**的版本（用户曾说「这版本可以了」，
> 但之后按 DSH 原图纠正了整体布局）。**以 mainview 为准**，panel 只作三区样式的参考。

三区布局（从上到下）：成员树 → 共享任务板 → 后台任务。与 DSH 截图的对应关系：

| 截图元素 | 原型里的实现 |
|---|---|
| 右栏「任务管理」标题 + 「1 个子代理 1 运行中」 | `.phead`（含脉冲绿点） |
| 「团队任务板 · 团队 N 成员 · M 任务」 | `.phead .sub` |
| 「全部 / lead / scout」筛选 chip | `.filters .chip` |
| 任务卡片（状态点 + 主题 + 负责人） | `.task .t-row`，点开 `.t-detail` |
| Agent 树状图（主代理 → 子代理，带连线） | `.tree` 嵌套 `ul.tnode` + CSS 连线，节点 `.node` |
| 每张卡的「正在分析请求」 | `.n-act`，旋转 spinner + 已运行时长 |
| 下区「后台任务 4」 | `.jobs .job`（bash 前缀 + 摘要 + 已完成/已终止） |

**成员树（核心，压测 11 个节点）**：

- **嵌套 `ul.tnode`** 表达层级，每张卡显示：角色标签（主代理 / 子代理·可连接 /
  已完成 / 已中断 / 待派发）+ 任务标题 + 当前动作 + 已运行时长
- **连线**：`ul::before` 一条主干竖线（长度由 JS 按「最后一张子卡垂直中心」
  实测写入 `--trunk-h`），每个子卡的 `.node::before` 画一条横线（`top:50%`
  相对卡片定位，永远落在垂直中心）。**横线必须挂在卡片上而不是 `li` 上**——
  `li` 内有嵌套 `ul`，高度不等于卡片高度，这是前 4 轮对不齐的根因。
- **视口**：`clamp(300px, 50vh, 600px)` 高，首次进入按树高自适应缩放（双 rAF 等布局稳定），
  `overflow:hidden`，靠 `transform` 平移，不挤下面的区
- **缩放**：滚轮（以鼠标为锚点）/ ± 按钮 / ⟲ 复位，范围 50%~200%
- **布局切换**：树状图 ⇄ 平铺（平铺隐藏连线、卡片流式排布），右上按钮
- **上下文用量条**（每个成员卡底部）：`▓▓▓░░ 97K/500K`，≥75% 转橙、≥90% 转红并挂
  「建议换代」标签——见 7.8
- **点击节点 = 打开该成员的会话 tab**（标题行那头）

**状态色**：运行中 = 青 `--accent`（脉冲边框 + 光晕）/ 已完成 = 绿 / 被依赖阻塞 =
橙 / 待办 = 灰 / 已中断 = 红边。

**与 DSH 截图的差异（已定，不再改）**：

- **没有「+ 新建任务」按钮**——用户直接在对话框说（见 7.6）
- **任务是只读的**——模型通过 MCP 工具改，面板只展示
- **任务板在成员树下面**（DSH 是任务板在上）——按「先看人在干什么」排序，用户已认可
- **配色用本工程主题变量**（深空蓝），不是 DSH 的
- **不做自由画布**——我们是严格父子树，缩进树 + 视口平移已足够；自由拖拽节点 /
  碰撞检测 / 自动布局成本高且无必要
- **多出的上下文用量条**：DSH 没有，我们必须有——子代理不能压缩（7.8）

---

## 四、审计怎么办（这是替换的核心问题）

用户已裁定**全删审计机制**。那么「谁来审」要靠任务板自己约定。

### 4.1 我们要建立的约定（写进系统提示词）

**不是 hook 强制，是 Lead 的责任**：

```
建任务时，凡是会产生代码改动的任务，必须同时建一条「审核」任务，
blockedBy 指向被审核的任务。
审核任务的 description 里写明：审什么、按什么标准、PASS/FAIL。
审核任务完成后，Lead 才能向用户交付。
```

**这条约定靠什么落地**：

- 系统提示词里写清楚（`bridges.py` 的 `TOKEN_RULES` 旁边加一段）
- 前端面板显示「有 N 个任务未审核」的提醒
- **不做强制拦截**——这是用户的选择

### 4.2 与原来的差异（必须让用户知道）

| 场景 | 三角色时代 | Teams 时代 |
|---|---|---|
| 我直改 200 行 | hook 拦：「必须派 reviewer」 | 不拦。我不建审核任务就没人审 |
| 我改了 3 个文件 | 回合结算自动审计 | 同上 |
| reviewer 说 FAIL | hook 自动续派复审 | 我自己建 `reopen` 任务 |
| designer 出方案 | 150 行必定触发 | 我自己判断要不要建「设计」任务 |

**结论：纪律从「机制强制」变成「模型自律 + 用户监督」。** 用户如果发现我不建审核任务，可以当场要求——这比 hook 更灵活，但依赖用户在场。

---

## 五、实施顺序

### 阶段 1：建 Team（先不删三角色）

1. `src/harness/team/types.py` — dataclass，220 行以内
2. `src/harness/team/graph.py` — 四条 DAG 规则，纯函数，80 行
3. `src/harness/team/store.py` — 文件读写 + 锁 + CAS，250 行
4. `src/harness/team/service.py` — 八个动作的实现，300 行
5. `src/harness/team_mcp.py` — 四个工具，250 行（仿 `ask_mcp.py` 的结构）
6. `src/harness/routes.py` 加路由：`GET /api/harness/team/tasks`、`GET /api/harness/team/config`
7. `askmcp.py` 注入第三个 server（`team`）
8. 测试：`tests/test_team_graph.py`、`tests/test_team_store.py`、`tests/test_team_service.py`

### 阶段 2：前端面板（照 `docs/调研与取证/dsh-agent-teams/proto/agent-teams-panel.html` 定稿实现）

**原型即规格**——样式、结构、交互全部以原型为准，按它写生产代码。

1. `web/js/harness/teampanel.js` — 面板容器 + 三区 + 轮询
   - 宽度可拖（仿 `subpane.js` 的宽度记忆，独立 key）
   - **面板标题固定「任务管理」**，副标题 `· <会话标题>`
   - **不造新的 tab 行**：队员会话 tab 挂在标题行（`main.js` 的 `.hg-top`），
     与 `.hg-cwd` / `.hg-title` 同一行，横向可滚动
2. **成员树区**（上）
   - 嵌套 `ul.tnode` + 角色标签 + 当前动作 + 状态色（原型 `.tree` 部分）
   - 主干 `ul::before` + 横线 `.node::before`，长度由 `layoutTrunks()` 实测写入
   - 视口固定 400px，`transform` 平移 + 缩放（滚轮 / ± / ⟲，50%~200%）
   - 树状图 ⇄ 平铺切换
   - 数据源：`GET /api/harness/team/overview?sid=`（三区一次给，保证快照一致）
3. **任务板区**（中）：状态点 + 主题 + 负责人 chip + 筛选 + 点开展详情，只读
4. **后台任务区**（下）：`run_in_background` 的 Bash/AI 任务，摘要 + 终态
   —— 复用 `subpane.js` 已有的后台命令数据
5. 挂载：右侧分屏（复用 `subpane.js` 的容器/宽度记忆），**标题「任务管理」**
6. **队员会话 tab**：`main.js` 的 `.hg-top` 里加一条横向可滚动条，
   每项 = 一个成员；点击切主区到该成员会话；与树节点共享同一个 `mid`
7. **成员上下文用量条**（7.8 的硬要求）：树节点底部显示 `97K/500K`，
   ≥75% 橙 / ≥90% 红 +「建议换代」
8. 测试：`tests/js/team-panel.test.mjs`（三区渲染 + 连线长度计算 + 平铺切换
   + 用量条阈值 + 标题行 tab 切换）

**样式落 `web/style/harness.css`**（不要内联到 JS），主题变量用 `base.css` 的。
**新增变量** `--line: rgba(0,212,255,.38)` 放 `base.css` 的 `:root`。

### 阶段 3：验证跑通

1. 真实会话里建任务、抢任务、完成、建依赖
2. 两个子代理并行抢同一任务，验证 CAS 拒绝
3. 子代理抢任务后，Lead 能 `reassign`
4. **面板能看到成员在干什么**：派 2 个子代理，面板同时显示两行，各自当前动作正确
5. **后台任务区**：起一个 `run_in_background` 的 Bash，面板出现一行，结束后状态变「已完成」

### 阶段 4：删三角色

1. 删 `roles.py` / `audit.py` / `audit_hook.py`
2. 清 `bridges.py` / `session.py` / `routes.py` / `plugin.py` / `claude_default.py` 的引用
3. 删前端 `chatctl.js:448` / `managers.js:172` 的角色展示
4. 删对应测试
5. 加 `tests/test_roles_removed.py`：断言 `roles.py` 不存在、`audit_gate_check` 无处引用、`harness_roles` 配置键无人读

### 阶段 5：系统提示词

1. `bridges.py` 的 `TOKEN_RULES` 旁边加 Teams 使用约定
2. 写清楚「改代码的任务必须配审核任务」

---

## 六、不做什么

| 不做 | 理由 |
|---|---|
| 事件溯源（DSH 的 `journal.ts`） | 75 行换不来什么；我们全量重写 100KB 文件足够 |
| 投影机制（DSH 的 `projection.ts`） | 我们没有 React 那套响应式；轮询更简单 |
| 多 Team（DSH 也只有一个树一棵 Team） | 一个会话一个任务板 |
| 跨 Team 通信 | DSH 自己也不支持 |
| worktree 隔离 | DSH 明确说不做，我们也别开这个口子 |
| 自动释放 owner | DSH 不做，我们也不做；Lead 手动 `reassign` |
| 任务更新唤醒成员 | 靠 `send_message`，与 DSH 一致 |
| 优先级 / 预计工时 / 标签 | DSH 只有 8 个字段，我们也只做这 8 个 |
| 成员卡片上的「点开看完整对话」 | DSH 靠 Subagent 导航跳转；我们已有胶囊/子代理目录，不重复做 |
| 用户直接建任务（DSH 的「+ 新建任务」） | 见 7.5 待定 |

---

## 七、风险点（**三条已实测完毕，2026-12-03**）

> 实测方式：派两个 `general-purpose` 子代理做只读诊断（查环境变量、进程树、
> 会话文件、MCP 进程归属）。结论对架构有**颠覆性影响**，见 7.2b。

### 7.1 子代理与主会话的标识 —— **已答（部分可行）**

**实测结论**：

| 项 | 事实 |
|---|---|
| `CLAUDE_CODE_SESSION_ID` | **主会话 id**，子代理**也能看到**（值相同） |
| `CLAUDE_CODE_CHILD_SESSION=1` | 存在，可判断「我是子代理」 |
| **agentId** | **不在任何环境变量里**。只存在于：自己 jsonl 的 `agentId` 字段、`tasks/<agentId>.output` 文件名、`subagents/agent-<agentId>.jsonl` 文件名 |
| `HARNESS_*` | **没有任何 HARNESS_ 变量**（harness 只以 MCP 工具形式存在） |
| `SendMessage` | 存在，`to` 吃 **agentId** |
| `list_agents` | **不存在**（子代理工具列表里没有） |

**所以**：MCP server 拿到的 `HARNESS_SID` **恒等于主会话 id**，无法区分主会话与子代理。

### 7.2 MCP 工具的条件可见性 —— **已答（做不到）**

**实测结论**：

- 每个 `claude.exe` 进程挂**一整套独立 MCP server**（实测 2 个 claude.exe → 2 个
  `mcp_server.py`、2 个 `ask_mcp.py`）
- **但 MCP server 是按 `claude.exe` 进程分的，不是按 agent 分的**——同一进程内
  并发的多个子代理**共享**同一套 MCP server
- **MCP 的 `tools/call` 请求不携带任何调用者身份**；工具 schema 里也没有身份字段
- MCP 握手的 `clientInfo` 是连接级一次性信息，区分不了同一会话内的不同 agent

**所以**：DSH 那种「工具按会话条件可见」在我们这儿**做不到**（MCP 工具是进程级
常驻，Claude Code 不会因为团队开关重读 `tools/list`）。

### 7.2b 成员身份 —— **实测推翻原设计（致命）**

**结论：子代理不能在运行时自主证明「我是我」。**

三条证据链：

1. **环境层面**：无 agentId 变量，只有主会话 id
2. **MCP 层面**：请求不带身份，server 按进程而非按 agent 划分
3. **模型层面**：系统提示词与任务描述里**都没有 agentId 字符串**

**唯一能做的**是事后反查：`ls -t .../subagents/*.jsonl` 取最新 → 读首行
`agentId`。但**并发派发时会认错**——实测同时存在多个近期文件，子代理只能靠
「首行正文与本任务描述逐字比对」确认自己是谁，**这是文本比对不是程序化判据**。

---

## 七·补、架构降级（实测后定的新方案）

### 核心变化：**取消「成员自己 claim 任务」**

| 原设计（照 DSH） | 实测后（可行方案） |
|---|---|
| 成员调 `team_task_claim` 自己领任务 | **成员不碰任务板工具**，只通过 `send_message` 汇报 |
| 工具按会话条件可见 | 工具**只有主会话能用**（`HARNESS_SID` 就是主会话 id） |
| `ownerName` = 成员路径名 | `ownerName` = **Lead 在 create/reassign 时手填的描述** |

**这不是妥协，是与 DSH 的设计精神一致**——它文档原话就是：

> "Task readiness never starts an owner."

任务板本来就是账本，不是调度器。少了「成员自己领」，多的只是 Lead 多一步转发。

### 具体形态

```
主会话（Lead，唯一能调 team_task_* 的角色）
  │
  ├─ create 任务 → 用 send_message 把 task_id 告诉子代理
  ├─ 子代理干活，做完用 send_message 汇报
  └─ Lead 收到汇报后 complete 任务（附上子代理的名字作为 owner）

子代理
  └─ 只有 SendMessage 一个沟通通道，看不到也调不到 team_task_*
```

**好处**：

1. **完全可行**——不依赖任何拿不到的身份信息
2. **与现有 MCP 架构兼容**——`HARNESS_SID` 已经够用
3. **不影响删三角色**——`ownerName` 由 Lead 手填，不需要角色名

**代价**：

1. 失去并发认领（两个子代理不会自动抢同一个任务）
2. 多一次 send_message 往返

**但要注意**：DSH 的 `claim/release/reassign` 三个动作仍然保留——只是**只能由
Lead 调用**（模拟「我替你领了」）。模型工具的 schema 不变，变的只是权限：
所有 `team_task_update` 的 caller 恒为 Lead，`owner` 参数由 Lead 填子代理名字。

### 那 `ownerId` 怎么办？

**去掉**。既然只有一个 caller（Lead），`ownerId` 没有区分意义。
`ownerName` 保留为**纯字符串标签**（Lead 填「子代理 A」「探查 1」这类）。

数据模型从 8 字段减到 7（`ownerId` → 删，`ownerName` → 保留并改为纯标签）。

### 待你拍板

这个降级影响不小，**开工前必须你点头**：

- **接受降级**（推荐）：现在就能做，工作量不增反减（少一个身份解析模块）
- **不接受**：那需要先解决「怎么让子代理自报身份」，可能要做「让子代理读自己
  jsonl 首行 → 用 `send_message` 把 agentId 报给 Lead → Lead 建映射表」这种
  迂回方案，复杂度高且并发下不可靠

### 7.3 `writeScopes` 该不该做

DSH 明说「仅作提示，Bash 能绕过」。我们做不做？

**建议做**：成本极低（一个字符串数组），价值是「两个代理改同一批文件时能看见彼此」。但不做强制检查。

### 7.4 任务板与现有子代理树 UI 的关系

`subagent_projection.py`（679 行）已经在做子代理树投影和状态。任务板是**另一棵树**（任务树，不是代理树）。两者在 UI 上并排显示，后端不需要合并。

**但两个区的数据要一起到前端**：截图里「团队任务板」和「Agent 树图」在同一个
面板上下叠。所以三份数据（members / board / jobs）由同一个 `/api/harness/team/overview`
一次给回更省事——减少轮询次数，也保证三块同一时刻的快照一致。

### 7.5 成员树区的数据从哪来

`subagent_projection.py` 已经能算出：
- 每个子代理的 `agentId`、`subtype`（general-purpose / Explore / …）
- 当前状态（running / done / interrupted）
- 最后动作（`last_tool`、`brief`）

**但「当前在干什么」这句话**（截图里的「正在分析请求」）是 Claude Code 自己的
状态文案，我们能看到的是「最后一条 assistant 消息的 tool_use 名」。要渲染成
人话需要一层映射（`Bash` → 「正在执行命令」等）。这层映射大概 30 行。

**还要验证**：主会话自己的状态怎么拿（投影是给子代理算的，主会话呢？）。

### 7.6 「+ 新建任务」按钮做不做

DSH 的面板有这个按钮（截图里在任务区右上）。它让**用户**直接在界面上建任务，
不经过模型。

**做**：用户能「下一个指令」而不必打字到对话框。

**不做**：用户本来就能在对话框里说；建了任务还得模型去 claim，体验割裂。

**建议先不做**——等 Team 跑顺了再看有没有这个需求。

### 7.7 后台任务区与现有「后台命令」分区的关系

`subpane.js:95` 已经有「后台命令」分区（`run_in_background` 的 Bash，显示摘要
+ 运行时长）。截图下区的「后台任务」就是同一类数据。

**复用，不新建**：把 `subpane.js` 的后台命令区搬到团队面板下区即可，数据源不变。

### 7.8 子代理的上下文与压缩 —— **实测结论（2026-12-03）**

> 这一节推翻了此前两处错误判断，写在这里防复犯。

**事实一：窗口是 500K，主会话 / 子代理 / 后台会话全部生效。**
`~/.claude/settings.json` 的 `CLAUDE_CODE_MAX_CONTEXT_TOKENS` 与
`CLAUDE_CODE_AUTO_COMPACT_WINDOW` 均为 `500000`（用户实际配置）。
实测证据：一个子代理跑到 **313,496 tokens 且正常完成**；主会话请求日志
`in 310.23k` 正常。

**别再被 CLI TUI 的 `Context: 41K / 200K` 骗了**——那是 Claude Code 内置
`context_window.context_window_size` 的默认显示值，不是真实窗口；本工具
statusline 读 `CLAUDE_CODE_MAX_CONTEXT_TOKENS` 才是真值。两套口径，别混。

**事实二：子代理没有自动压缩能力（这条成立，且无法绕开）。**
扫本机 172 个子代理转写（含最新 2.1.330）：

| | 含 `compact_boundary` 事件 |
|---|---|
| 主会话 15 个 | **8 个** |
| 子代理 172 个 | **0 个** |

根因在 `claude.exe` 的 autocompact 入口（`async function xEs(...)`）：
`nde(e)` 判 `Pr(e) === "main"`，`sZ()` 返回的 `enabled` 对子代理为 false，
`swt()` 里 `if (r.enabled && e >= y) return { level: "compact" }` 永不成立——
子代理的 `level` 只可能是 `ok / warn / blocked`，**没有任何配置能打开它**。
`CLAUDE_CODE_SUBAGENT_*` 一长串开关里也没有压缩相关项。

**事实三：「超窗」其实是两类不同故障，处置方式相反。**

| 类型 | 现象 | 实测 | 处置 |
|---|---|---|---|
| A. 真超窗口 | 子代理上下文接近 500K 后硬失败 | 172 个里 19 个超 250K，最高 313K（成功） | **主动换代**：接近上限派新成员接手 |
| B. 单次请求体过大 | `API Error: 400 {"error":"request body so large (2048)"}` | 8 个子代理撞过；撞它的那个最后成功 usage 仅 **139K** | **别一次塞大文件**：分块读、截断工具输出 |

两者容易混为一谈——B 的 token 数远低于窗口，不是超窗。

**对 Team 设计的三条硬要求：**

1. **成员面板必须显示每个成员的上下文用量**（数据源：
   `subagents/agent-*.jsonl` 最后一条 usage）。≥75% 转橙、≥90% 转红并提示换代。
   这是把「事后发现超窗」变成「事前可见」的唯一手段。
2. **`TEAM_POLICY` 写死单任务规模**：估算超过 200K 就拆成子任务，别让一个成员从头扛到尾。
3. **换代交接**：Lead 派新成员时必须带「前任已完成 X/Y/Z」摘要，否则新成员要从零重建。

**为什么不能照抄 DSH**：DSH 的成员是 continuable subagent，跑在自己的 turn-loop 里，
而它的压缩逻辑（`packages/core/src/compact/policy.ts`）**完全不看 agent 身份**
——`shouldAutoCompact()` 签名里没有 agent/agentType 参数，子代理进同一个循环自然就有压缩。
Claude Code 是在入口按 `querySource` 挡掉的，我们改不了。

**ZCode 的对位做法（可抄的部分）**：它有两层——
`microcompact`（把旧工具结果正文换成 `[Old tool result content cleared]`，保留最近 5 条，几乎零成本）
+ `autocompact`（调模型做摘要）。我们只能在**自己的 MCP 工具层面**模仿第一层，
省不掉真正的上下文增长。所以「换代」仍是唯一可靠解法。

---

## 八、数据模型定稿（**已按 DSH 源码校对**，见
`docs/调研与取证/调研_DSH_AgentTeams_原版深度解读_2026-12-03.md`）

```python
# src/harness/team/types.py
from dataclasses import dataclass, field
from typing import List, Optional, Literal

Status = Literal["pending", "in_progress", "completed", "deleted"]

@dataclass(frozen=True)
class Task:
    """落盘的任务快照。字段与 DSH TeamTaskSnapshot 一一对应（8 个，不多不少）。"""
    id: str                       # "task-1"，递增
    revision: int = 1             # 从 1 起，每次改 +1（CAS + 连续性校验）
    subject: str = ""             # ≤200，trim 后非空
    description: str = ""         # ≤16384，trim 后非空
    status: Status = "pending"
    owner_id: Optional[str] = None       # 认领者会话标识
    owner_name: Optional[str] = None     # 认领者 agent 路径名（模型只见这个）
    blocked_by: List[str] = field(default_factory=list)
    write_scopes: List[str] = field(default_factory=list)   # 建议性，不是锁

@dataclass
class Board:
    """<数据目录>/team/<root_sid>.json 的全部内容。"""
    version: int = 1
    root_sid: str = ""
    next_task_number: int = 1
    enabled: bool = True          # 模式开关（DSH 存在 team/mode 事件里）
    tasks: List[Task] = field(default_factory=list)

@dataclass(frozen=True)
class TaskView:
    """给工具/前端的派生视图。"""
    task: Task
    ready: bool                   # status=='pending' 且所有 blocked_by 都 completed
    write_scope_warnings: List[str]   # 与其它 in_progress 任务的写范围重叠
```

**三条从 DSH 抄来的不变量**（读回时必须校验，否则报损坏）：

1. 新任务 `revision == 1`；已有任务每次改动 `revision` 严格 +1
2. 每次改动后**全量**跑 DAG 校验（不是只验本次的边）
3. 落盘失败但内存已变 → 抛独立错误码，**要求先读再重试**

## 八·补、错误码（照 DSH 的语义，我们的 Python 对应物）

```python
class TeamError(Exception):
    def __init__(self, message, code): ...

TEAM_DISABLED                     # 未开启团队模式
TEAM_INVALID_ARGUMENT
TEAM_INVALID_WRITE_SCOPE
TEAM_TASK_NOT_FOUND
TEAM_TASK_LIMIT                   # 超过 maxTasks（默认 256，按未删除计）
TEAM_TASK_STALE_REVISION          # CAS 失败
TEAM_TASK_DELETED
TEAM_TASK_BLOCKED                 # 未 ready 就 claim
TEAM_TASK_ALREADY_CLAIMED
TEAM_TASK_UNAUTHORIZED            # 不是 owner 也不是 Lead
TEAM_TASK_INVALID_TRANSITION
TEAM_TASK_HAS_DEPENDENTS          # 删除时还有依赖方
TEAM_TASK_DEPENDENCY_CYCLE
TEAM_LEAD_REQUIRED
TEAM_MEMBER_NOT_FOUND             # reassign 目标不可继续
TEAM_TASK_PERSISTENCE_UNCONFIRMED # 落了内存但 flush 失败
```

## 八·补二、模型提示词（照抄 DSH 的 TEAM_POLICY，中文化）

```
本会话已启用智能体团队协作。

团队成员共享同一个工作目录与文件系统，编辑对所有人立即可见。把写入工作拆成
互不重叠的范围，在共享任务上记录预期的写入范围，需要先后顺序时用任务依赖。
写入范围重叠只是提示，不是锁。

用 subagent / list_agents 返回的名字作为 owner 指派或筛选共享任务。根会话可以把
任务指派给自己或任何可继续后代；其他成员自行认领就绪的任务。共享任务流程是
list → get → 用当前 revision claim → 干活 → complete。任务就绪不会自动唤醒
owner。根会话必须在给出最终答复前等齐必要的队友。

任务变化不会结束 wait_agent、不会写入收件箱、不会启动空闲的代理。需要另一个
代理行动时，用 send_message。
```

## 八·补三、级联行为（DSH 有、我们也要有）

| 行为 | 实现位置 |
|---|---|
| 删除任务时若有依赖方 → 拒绝 | `update('delete')` 里查 `blocked_by.includes(id)` |
| claim 自己已占用的任务 → 幂等通过 | `ownerId === caller.id` 视为合法 |
| reassign 只能指向可继续成员 | 先解析成员，查不到报 `TEAM_MEMBER_NOT_FOUND` |
| release / reopen 清 owner | 两者都 `withoutOwner(...)` |
| 列表 `owner` 与 `unowned` 互斥 | 同时给报参数错 |
| 列表分页 | `cursor` + `limit`(1~100)，返回 `next_cursor` |

## 九、MCP 工具 schema 定稿

```python
TEAM_TOOLS = [
    {"name": "team_task_create",
     "description": "在共享任务板上建一个任务。改代码的任务必须同时建一条审核任务"
                    "（blocked_by 指向被审任务），否则 Lead 不得向用户交付。",
     "inputSchema": {"type": "object", "properties": {
         "subject": {"type": "string", "description": "任务标题，≤200 字符"},
         "description": {"type": "string", "description": "完整说明，≤16384 字符"},
         "blocked_by": {"type": "array", "items": {"type": "string"},
                        "description": "必须完成后才能开始的 task id 列表"},
         "write_scopes": {"type": "array", "items": {"type": "string"},
                          "description": "计划改动的文件/目录（建议性，不强制）"}},
         "required": ["subject", "description"]}},

    {"name": "team_task_list",
     "description": "列出共享任务：就绪状态、负责人、revision、依赖、写范围冲突。",
     "inputSchema": {"type": "object", "properties": {
         "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]},
         "owner": {"type": "string", "description": "按负责人名字筛；不能与 unowned 同用"},
         "unowned": {"type": "boolean", "description": "只看无负责人的；不能与 owner 同用"},
         "ready": {"type": "boolean"},
         "cursor": {"type": "integer", "description": "偏移，默认 0"},
         "limit": {"type": "integer", "description": "1~100，默认 50"}}},
     # 返回 {tasks: [...], next_cursor?: int}
     }},

    {"name": "team_task_get",
     "description": "读一个任务的完整最新值——改之前必须先读。",
     "inputSchema": {"type": "object", "properties": {
         "task_id": {"type": "string"}}, "required": ["task_id"]}},

    {"name": "team_task_update",
     "description": "按 CAS 改任务：带上次读到的 revision，不符会被拒。",
     "inputSchema": {"type": "object", "properties": {
         "task_id": {"type": "string"},
         "expected_revision": {"type": "integer"},
         "action": {"type": "string",
                    "enum": ["claim", "release", "edit", "set_dependencies",
                             "complete", "reopen", "reassign", "delete"]},
         # action 字段全部可选，按 action 决定哪些必需：
         #   edit → subject / description / write_scopes（至少一个）
         #   set_dependencies → blocked_by（完整列表）
         #   reassign → owner（agent 名字；省略 = 取消指派）
         "subject": {"type": "string"}, "description": {"type": "string"},
         "blocked_by": {"type": "array", "items": {"type": "string"}},
         "write_scopes": {"type": "array", "items": {"type": "string"}},
         "owner": {"type": "string", "description": "reassign 的目标 agent 名字"}},
         "required": ["task_id", "expected_revision", "action"]}},
]
```

**模型看到的 owner 是名字不是 id**（照 DSH `withOwnerName`）——id 对模型没意义，
名字才能拿去 `send_message`。

## 十、验收判据

替换成功的标准（可测）：

1. **建任务 -> 抢任务 -> 完成**：主会话建，子代理举牌抢到并完成，主会话看到 `completed`
2. **依赖阻塞**：任务 B `blocked_by=[A]`，A 未完成时 claim B 报 `TEAM_TASK_BLOCKED`
3. **CAS 拒绝**：两个调用带同一个 `expected_revision` 改同一任务，第二个报 `TEAM_TASK_STALE_REVISION`
4. **claim 幂等**：同一成员重复 claim 自己已占用的任务，成功且不报 `ALREADY_CLAIMED`
5. **权限**：子代理尝试 `reassign` 报 `TEAM_LEAD_REQUIRED`
6. **删除保护**：删一个还有依赖方的任务 → `TEAM_TASK_HAS_DEPENDENTS`
7. **revision 连续性**：手改 JSON 把某任务 revision 跳号，读回时报损坏 —— **不做**（用户拍板 2026-12-08，理由见 13.8）
8. **落盘**：进程重启后任务板还在
9. **三角色已删**：`roles.py` / `audit.py` / `audit_hook.py` 不存在，全仓无 `audit_gate_check` 引用。
   原文还有半句「`harness_roles` 配置键无人读」——**作废**：节名 `harness_roles` 保留，节里只剩
   `subagent_model` 一个键（见 13.3 第 11 条）
10. **不退化**：删完后会话启动、子代理派发、文档工具、串口、AI 浏览器全部正常

---

## 十一、规模评估

| 项 | 行数 |
|---|---|
| 删除 | 1349（三角色）+ 约 200（各处引用） |
| 新增后端 | ~900（team 子包）+ 250（MCP）+ 200（overview 路由）= 1350 |
| 新增前端 | ~600（成员树 250 含连线/缩放 + 任务板 200 + 后台任务 150） |
| 新增测试 | ~600 |
| **净增** | **约 +1000 行** |

**净增 1000 行换「任务编排 + 实时成员视图 + 删掉一套强制的纪律机制」**——这是用户要的取舍。

前端多出的 50 行来自原型定稿的树连线 + 缩放平移（比最初的「缩进列表」方案多一点）。

---

## 十二、下一步

1. **先验证 7.1 / 7.2 / 7.5 三个风险点**（子代理 sid、MCP 工具白名单、主会话状态怎么拿）——这决定架构能不能成立
2. 验证通过后，按阶段 1 开始建 `src/harness/team/`
3. **不在这次改动里顺手删三角色**——先让 Teams 跑通，再删（阶段 4）

如果 7.1 验证失败（子代理 sid 与主会话相同），架构要改：Lead 身份可能要靠「第一个建任务板的会话」或其他标记，需要重新设计。**所以 7.1 必须先答。**

---

## 十三、实施修订（2026-12-08）

代码于 2026-12-07 至 12-08 写完，随 a734 入库：**未打包，真机一项没验**。真机验收条目在
`docs/待办_多方案并存与小白化_真机验收_2026-12-06.md` 的 M 组。

### 13.1 第七·补节的降级被推翻

降级的前提是「子代理拿不到自己的身份」。实施前把代码摸清后，这个前提不成立：

- `--mcp-config` 是**按会话**生成的（`src/harness/askmcp.py`），`HARNESS_SID` 随之进该会话的 MCP server；
- 工程里已有三个先例：程序建会话并发消息（`src/lanzi/bot.py`）、切会话（`web/js/harness/sessions.js`
  的 `switchTo`）、MCP 长轮询（`ask_mcp.py`）。

所以**成员自己就是一个会话**，身份在进程级，不需要子代理自报。成员能自己 `claim` / `complete` /
`team_report`；`owner` 是成员会话（`reassign` 仍只有负责人能调）。七·补整节作废。

**连带作废的还有 7.8**（它是七·补的子节；正文里四处「见 7.8」指的都是它——成员卡的上下文
用量条、「建议换代」标签、用量条的理由、第五节第 7 条）。7.8 的三条硬要求里：

- 硬要求 1（成员面板显示每个成员的上下文用量，转橙 / 转红）：**已做**，与成员形态无关。
- 硬要求 2（估算超过 200K 就拆）、硬要求 3（换代交接带前任摘要）：**随节作废**。它们要解决的
  是「成员不能自动压缩、只能换代」，而那是 Task 子代理的限制（7.8 事实二：压缩入口只对主
  会话开）；成员现在是独立会话，不在其列。成员的自动压缩按「启动方式与普通会话相同」推断，
  **没有实测**（见 13.6）。
- 7.8 事实三的 B 类（单次请求体过大报 2048）与成员是不是独立会话无关，仍然适用：别一次塞
  大文件。

### 13.2 用户拍板（2026-12-07）

| 问题 | 拍板 |
|---|---|
| 成员的形态 | **独立会话成员**（不是 Task 子代理） |
| designer / reviewer 提示词 | **留作成员原型**（另加 explorer、worker，共四种） |
| 团队工具与协作约定 | **会话级开关，默认开** |

### 13.3 与设计稿的出入

| # | 设计稿 | 实际 | 为什么 |
|---|---|---|---|
| 1 | 新增 `team_mcp.py`（stdio）与 `main.py` 的 `--mcp-team` 入口 | 团队工具挂进每个会话现成的 `harness` MCP server（`ask_mcp.py`，工具名 `mcp__harness__team_*`），按 `HARNESS_TEAM_ROLE` 裁剪 `tools/list` | 少一个进程；`main.py` 是组装根，新子模式要过组装根守卫与请求看门狗 |
| 2 | `team_wait` 长轮询上限 15 分钟（仿 `/api/harness/ask/reply`） | MCP 进程内短轮询：每次 `POST /api/harness/team/poll` 最多挂 4 秒，到点没结果就回去再 poll | 后端请求看门狗会转储长请求（`team_routes.POLL_MAX_WAIT`） |
| 3 | 任务字段 = DSH 的 8 个 + `archetype / result / created_at / started_at / completed_at` | 另有 `reports`（成员的中途汇报，每个任务最多 20 条） | 干到一半的进展要能在面板上看到 |
| 4 | `/delete` 级联删成员与任务板 | 经 `routes.register_delete_hook` 登记口挂上去 | `routes` 不 import `team_routes`，否则两条延迟边成环 |
| 5 | — | 后端 `/api/harness/send` 对成员会话返回 400 | 用户不直接跟成员对话，成员由负责人派活 |
| 6 | 成员树滚轮缩放 | 滚轮留给滚动面板，Ctrl/⌘ + 滚轮才缩放；拖拽平移；树状图 / 平铺两种布局 | — |
| 7 | 负责人 tab 标「Lead」 | 只写「负责人」 | 界面统一中文 |
| 8 | — | 连线颜色变量用局部定义的 `--hg-team-line` | 不动全局主题变量 |
| 9 | — | 面板开着时切到同团队的另一个会话，面板跟着切 | — |
| 10 | — | 自动展开面板只认本次页面加载之后新派的成员 | 刷新页面不该因为历史成员弹出面板 |
| 11 | 删 `harness_roles` 读写链，只留 `subagent_model` | **节名 `harness_roles` 保留**，节里只有 `subagent_model` 一个键 | 改名要迁移 config 与方案快照两处存量数据，不值得 |
| 12 | `~/.claude/agents/` 里本工具写的角色文件做一次性清理 | **不做**（运行时与一次性都不做）；本机残留的文件只盘点，由用户决定 | 历史上两次误清用户真目录；运行时删用户主目录文件的风险大于收益 |
| 13 | 旧会话里的审计卡降级成系统提示行 | **保持 `role: "audit"` 红卡渲染**，只读回放；事件 kind `'audit'` 的名字保留 | 搬函数不改语义，风险最低；kind 名后台保活的警示卡还在用 |
| 14 | 面板接口沿用 `/roles` | 新路由 `GET / POST /api/harness/subagent_model`；前端面板缩成只有「通用子代理模型」一项；`/roles` 命令整条删除 | 面向界面的名字不该再叫 roles |
| 15 | — | 读取接口多给 `is_default` 与 `fallback` 两个字段 | 浏览器实测抓到：默认方案也有名字，按「有没有名字」判会把默认方案当成别的方案；「留空后用什么」是方案快照自带的子代理档位键，不是指定值 |

### 13.4 从审计机制里留下来的通用件（不是漏删）

| 件 | 去处 | 谁在用 |
|---|---|---|
| 警示卡 | `session._notice_card` → 事件 kind `'audit'` + `transcript._notice_log_*`（文件仍是 `harness_audit_log.jsonl`） | 后台保活的探活提示 |
| 后台命令描述记账、最近工具 | `session._tool_track` | 会话动态、团队面板 |
| 启动文件清扫 | `session.sweep_launch_files`：worker 起跑时清掉上一代留下的启动文件，仍认旧版的 `_agents.json`（认它的是 `session._LAUNCH_FILE_RE`；`_launch_files_cleanup` 只删本进程自己的 `--settings` 文件） | worker 起跑；进程退出、拉起失败时删自己的 |
| 审计续发行的跳过判定 | `transcript._AUDIT_MSG_PREFIX` | 旧会话回放 |
| 模型徽章样式 | `.h-mmodel` | 回复的实跑模型、子代理的模型 |

守卫 `tests/test_roles_removed.py` 两头都钉：退役的不回潮（每条规则带变异自检），保留件的还在（逐个
缺一次都要报）。

### 13.5 实际规模

| 项 | 行数 |
|---|---|
| 删除（roles / audit / audit_hook 与两个测试文件） | 2396 |
| 新增后端（team 子包 1432 + `team_routes.py` 649） | 2081 |
| 新增前端（`teampanel.js`） | 865 |
| 新增测试（团队六件 3703 + 前端单测 441 + 退役守卫） | 约 4200 |

比第十一节估的大：多出来的主要是测试。

### 13.6 我这边做不了、要真机验的

真实拉起成员、MCP 工具全链路、`team_wait`、成员会话的自动压缩（按「启动方式与普通会话相同」做的
**推断**，没实测）、删三角色后的首次启动（引导词指纹变了，活着的会话在下一条消息前各换一次进程，
一次性）、真实壳里的面板观感（悬停、拖拽、缩放手感、窄窗口）。

### 13.7 仍待用户决定

1. 本机 `~/.claude/agents/` 下旧版留下的 `designer.md`、`reviewer.md` 删不删。不删的话，会话里仍能
   手动派这两个代理类型，只是工具不再注入、也不再提示 AI 用它们。
2. 删掉审计后，「直改超线自动审计」没有机制兜底——靠负责人建审核任务的约定与面板的未审核计数。

### 13.8 审计整改时的三条修订（2026-12-08，用户拍板）

a734 入库后做了一轮严格审计（`docs/审计/18d9635c_a734_审计报告_2026-12-08.md`），其中三条涉及
设计本身，用户拍板如下：

| # | 事项 | 拍板 | 落在哪 |
|---|---|---|---|
| 1 | 设计 4.1 对审核任务的两条要求——建任务的同时建审核任务、说明里写明审什么与 PASS / FAIL 怎么判——没进引导词；原引导词写的是「做完后建」 | **补进**负责人引导词与 `team_task_create` 的工具说明 | `src/harness/bridges.py`、`src/harness/team/mcp.py` |
| 2 | `team_spawn` 可以把成员派到负责人以外的方案（另一家服务商） | **收窄：成员一律用负责人的方案**。`model` 还是可以给，但只认负责人这个方案模型表里的（给它换个档位）；`conn` 入参删除，点名别的方案报 `TEAM_INVALID_ARGUMENT`。已经派出的成员不跟着变（各自是独立会话），之后新派的成员用负责人当时的方案。切换模型的接口对成员只许在本方案内换（界面上成员的模型按钮本来就是置灰的，接口是兜底） | `src/harness/team_routes.py`、`src/harness/team/mcp.py`、`src/harness/routes.py`；测试 `tests/test_team_routes.py` |
| 3 | 第十节验收判据 7：手改任务板文件把某任务的 revision 跳号，读回时报损坏 | **不做** | 第十节第 7 条已标注 |

- 第 1 条：原引导词「做完后建审核任务」会让审核永远排在交付之后，与 4.1「建任务的同时建」不符。
- 第 2 条：工作目录和代码交给哪家服务商，由用户在负责人的模型菜单里定；负责人的模型不该替用户
  决定。
- 第 3 条：它防的是有人手改任务板文件。任务板是工具自己的数据文件，没有手改的合理场景；而且
  现在的数据模型里没有可对照的依据——每个任务只记当前的 revision，操作流水只记板级序号，
  「连不连续」无从校验，要做就得改数据模型。已有的校验保留：revision 必须是不小于 1 的整数，
  不合法报损坏；文件本身坏了（读不出来、不是 UTF-8）按损坏处理——坏件改名留档、重建空板。
