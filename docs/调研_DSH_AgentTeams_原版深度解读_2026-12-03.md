# DSH Agent Teams 原版深度调研（源码级）

> 2026-12-03。用户令：**「关于团队，必须摸清，摸透，我希望 dsh 的原版本，
> 设计稿要有对应的相关资料」**
>
> 本文是 Agent Teams 的逐文件源码解读，**不是二手概述**。所有结论都能在
> `docs/调研与取证/dsh-agent-teams/` 下的原版源码里核实（已归档，不依赖网络）。
>
> 调研对象：`@deepseek-ai/dsh-agent-team@0.2.2-rc.2`、`dsh-tool-agent-team@0.2.2-rc.2`、
> `dsh-client-ui-agent-team@0.2.2-rc.2`、`dsh-subagent`

---

## 零、归档清单（本地可查）

```
docs/调研与取证/dsh-agent-teams/
├── README-agent-team.md      领域层官方说明（中文全文）
├── README-tool.md            工具包官方说明
├── README-ui.md              UI 包官方说明（含逐像素规格）
├── README-subagent.md        subagent seam 官方说明（重要：Team 的依赖基座）
├── agent-team-src/           领域层 TypeScript 源码，10 文件 1110 行
│   ├── index.ts     (165)    TeamService：服务门面 + 模式开关
│   ├── task-board.ts(282)    任务板：8 个动作 + 权限 + CAS
│   ├── projection.ts(217)    投影定义：从事件流折叠状态
│   ├── types.ts     (192)    全部数据模型
│   ├── task-view.ts (56)     readiness + write scope 冲突推导
│   ├── journal.ts   (75)     事务队列 + 落盘确认
│   ├── task-graph.ts(69)     DAG 校验（missing/duplicate/cycle）
│   ├── validation.ts(34)     输入归一（requiredText / writeScope）
│   ├── client.ts    (9)      客户端可用的类型出口
│   └── error.ts     (11)     TeamError
├── tool-src/index.ts  (235)  四个模型工具 + TEAM_POLICY 提示词
└── ui-src/                    React 面板，11 文件 981 行
    ├── TeamBoard.tsx          (112)  任务板组件
    ├── mount.ts               (71)   槽位挂载
    ├── TeamModeToggle.tsx     (70)   模式开关
    ├── TeamDisableConfirmation.tsx(76) 停用确认弹窗
    ├── TeamCommandRow.tsx     (65)   /team 命令回执
    ├── locales.ts             (279)  8 语言文案（含中文全文）
    └── *.module.css           CSS 逐像素规格
└── proto/                    我们自己的效果原型（不是 DSH 的）
    └── agent-teams-panel.html  单文件静态原型，浏览器直接打开
```

**`proto/` 是「目标形态的实物」**——按本调研的结论 + DSH 截图做的可交互原型，
用户 2026-12-03 已确认。设计稿的「阶段 2 前端面板」以它为准。

---

## 一、整体架构：三层 + 一个基座

```
┌─────────────────────────────────────────────────────────────┐
│ UI 层  dsh-client-ui-agent-team                              │
│   TeamBoard（任务板，只读）                                    │
│   TeamModeToggle（模型菜单里的开关）                            │
│   TeamDisableConfirmation（停用确认）                          │
│   TeamCommandRow（/team on|off 历史回执）                      │
└──────────────────────┬──────────────────────────────────────┘
                       │ 读 projection（wire 视图）
┌──────────────────────▼──────────────────────────────────────┐
│ 领域层  dsh-agent-team                                        │
│   TeamService（cordis Service，名 agentTeams）                 │
│   ├── TeamTaskBoard    八动作 + 权限 + CAS + DAG              │
│   ├── TeamJournal      事务串行 + 落盘确认                     │
│   └── teamProjectionDefinition  事件流折叠                     │
│                                                              │
│   状态存哪：**会话日志的 team/task 事件**，不是独立文件           │
└──────────────────────┬──────────────────────────────────────┘
                       │ 写 team/task 事件
┌──────────────────────▼──────────────────────────────────────┐
│ 工具层  dsh-tool-agent-team                                   │
│   4 个模型工具 + TEAM_POLICY 系统提示词段                       │
│   条件可见：ctx.agentTeams.isEnabled(agent)                   │
└──────────────────────┬──────────────────────────────────────┘
                       │
┌──────────────────────▼──────────────────────────────────────┐
│ 基座  dsh-subagent（ctx.subagents）                            │
│   rootOf / namesOf / resolveName / listDescendants / followup │
│   所有「谁是 Lead」「成员叫什么」都靠它                          │
└─────────────────────────────────────────────────────────────┘
```

**关键设计：Team 不自己存任务**。任务存在**会话日志**里（`root.session.append('team/task', …)`），
投影层从事件流折叠出当前状态。好处：沿用了会话持久化、历史回放、压缩保护；
代价：必须接 `ctx.sessions.flush()` 确认落盘。

---

## 二、数据模型（types.ts 逐字段）

### 2.1 TeamTaskSnapshot —— 落盘的任务快照

```ts
export interface TeamTaskSnapshot {
  readonly id: TeamTaskId            // "task-1" / "task-2" …，递增
  readonly revision: number          // 从 1 起，每次改 +1（CAS 用）
  readonly subject: string           // ≤200 字符，trim 后非空
  readonly description: string       // ≤16384 字符
  readonly status: TeamTaskStatus    // 'pending'|'in_progress'|'completed'|'deleted'
  readonly ownerId?: SessionId       // 认领者会话 id
  readonly ownerName?: string        // 认领者 agent 路径，如 "reviewer/checker"
  readonly blockedBy: TeamTaskId[]   // DAG 前驱（必须全部 completed 才能开始）
  readonly writeScopes: string[]     // 建议性写入范围（不是锁！）
}
```

**只有 8 个字段。** 没有优先级、没有标签、没有预计工时、没有创建时间、
没有截止时间。这是刻意做小的。

### 2.2 TeamTaskView —— 给工具和 UI 的派生视图

```ts
export interface TeamTaskView {
  // 上面 8 个字段全有
  readonly ready: boolean                    // 派生：status==='pending' && 所有 blockedBy 都 completed
  readonly writeScopeWarnings: string[]      // 派生：与其它 in_progress 任务的写范围重叠
}
```

### 2.3 TeamProjection —— 推给浏览器的整块状态

```ts
export interface TeamProjection {
  readonly enabled: boolean
  readonly tasks: TeamTaskView[]             // 已过滤 deleted
  readonly failure?: string                  // 投影失败时的错误，任务停在最后有效态
}
```

### 2.4 状态机（task-board.ts 的实际转移）

```
                  create
                    ↓
    ┌──────────> pending ────claim────> in_progress ──complete──> completed
    │              ↑  ↑                    │                        │
    │         release│ │reassign            │                        │
    │              │  └────────────────────┘                        │
    │              │  ↑                                             │
    │              └──┴──────────────reopen─────────────────────────┘
    │
    └── delete（任何状态 → deleted，但有依赖方时拒绝）
```

**权限矩阵**（源码 `task-board.ts` 的 `update()` 逐条）：

| 动作 | 谁能做 | 前置条件 |
|---|---|---|
| `claim` | 任何人 | 该任务 `status==='pending'` 且 `ready===true`；已被别人占用则拒绝 |
| `release` | owner 或 Lead | 必须 `in_progress` |
| `edit` | owner 或 Lead | 至少给一个字段（subject/description/write_scopes） |
| `set_dependencies` | owner 或 Lead | 必须给 `blockedBy`；不能自引用/重复/指向不存在或已删任务 |
| `complete` | owner 或 Lead | 必须 `in_progress` |
| `reopen` | owner 或 Lead | 必须 `completed`；清 owner，回到 `pending` |
| `reassign` | **仅 Lead** | 必须 `pending` 或 `in_progress`；目标必须是 root 或 continuable 后代 |
| `delete` | owner 或 Lead | 不能还有未删除的任务依赖它（`TEAM_TASK_HAS_DEPENDENTS`） |

`lead = caller === root`，`owner = current.ownerId === caller.id`。

### 2.5 错误码（error → 稳定 code，可编程处理）

```ts
TEAM_DISABLED                      // 未开启团队模式
TEAM_INVALID_CONFIG                // 配置键非法（已移除的键）
TEAM_INVALID_ARGUMENT              // 参数不合法
TEAM_INVALID_WRITE_SCOPE           // writeScope 不是合法的相对路径
TEAM_TASK_NOT_FOUND
TEAM_TASK_LIMIT                    // 超过 maxTasks（默认 256）
TEAM_TASK_STALE_REVISION           // CAS 失败
TEAM_TASK_DELETED                  // 操作已删任务
TEAM_TASK_BLOCKED                  // 未 ready 就 claim
TEAM_TASK_ALREADY_CLAIMED          // 被别人抢了
TEAM_TASK_UNAUTHORIZED             // 不是 owner 也不是 Lead
TEAM_TASK_INVALID_TRANSITION       // 状态机不允许这个转移
TEAM_TASK_HAS_DEPENDENTS           // 删除时还有依赖方
TEAM_TASK_DEPENDENCY_CYCLE
TEAM_LEAD_REQUIRED                 // 非 Lead 请求 Lead 专属操作
TEAM_MEMBER_NOT_FOUND              // reassign 目标不是可继续后代
TEAM_TASK_PERSISTENCE_UNCONFIRMED  // 落了事件但 flush 失败（**重要**）
```

**`TEAM_TASK_PERSISTENCE_UNCONFIRMED` 是个好设计**：任务在内存里可见，但落盘
没确认。此时**不能盲目重试**——重试可能产生重复事件。DSH 的文档明确写
「read the task before retrying」。我们要照抄这个语义。

---

## 三、任务板实现（task-board.ts 全文逻辑）

### 3.1 create()

```ts
async create(caller, root, request, signal) {
  return this.journal.transact(root.id, async () => {
    signal?.throwIfAborted()
    const state = this.state(root)                        // 未开启 → TEAM_DISABLED
    const active = state.tasks.filter(t => t.status !== 'deleted').length
    if (active >= this.maxTasks) throw TEAM_TASK_LIMIT
    const id = TeamTaskId(`task-${state.nextTaskNumber}`)
    if (state.tasks.some(t => t.id === id)) throw TEAM_TASK_LIMIT
    const task = {
      id, revision: 1,
      subject: requiredText(request.subject, 'subject', 200),
      description: requiredText(request.description, 'description', 16_384),
      status: 'pending',
      blockedBy: this.dependencies(request.blockedBy ?? [], state),   // 校验存在/去重
      writeScopes: this.writeScopes(request.writeScopes ?? []),       // writeScope() 归一
    }
    this.assertTaskGraph(state, task)
    this.ctx.subagents.rootOf(caller)      // 确保 caller 还活着（副作用检查）
    await this.journal.appendAndFlush(root, task)
    return projectTaskView(state, task)
  })
}
```

**要点**：

1. **整个操作在事务队列里**（`journal.transact`），同一 Lead 的操作严格串行
2. **创建即 pending、无 owner**
3. `blockedBy` 在创建时就要全部校验存在
4. **`revision` 从 1 开始**
5. 数量上限按「未删除」计（删掉的腾出名额）

### 3.2 update() 的 CAS 骨架

```ts
const current = state.tasks.find(t => t.id === request.taskId)
if (!current) throw TEAM_TASK_NOT_FOUND
if (current.revision !== request.expectedRevision) throw TEAM_TASK_STALE_REVISION
if (current.status === 'deleted') throw TEAM_TASK_DELETED
// …switch(action) 按上面权限矩阵分派
const task = { ...next, revision: current.revision + 1 }
this.assertTaskGraph(state, task)
await this.journal.appendAndFlush(root, task)
return projectTaskView(state, task)
```

**乐观锁 + 全量 DAG 复验**：每次改动都重新校验整张图，不只校验本次改动涉及的边。

### 3.3 claim 的细节（最常用）

```ts
case 'claim': {
  if (current.ownerId !== undefined && current.ownerId !== caller.id)
    throw TEAM_TASK_ALREADY_CLAIMED
  if (current.status !== 'pending' || !taskReady(state, current))
    throw TEAM_TASK_BLOCKED
  const name = this.ctx.subagents.namesOf(caller).self
  next = { ...this.withoutOwner(current), status: 'in_progress', ownerId: caller.id,
           ...(name === caller.id ? {} : { ownerName: name }) }
}
```

- **自己已占用的可以重复 claim**（幂等）
- `ownerName` 从 `ctx.subagents.namesOf(caller).self` 取——即该 agent 在树里的路径名
- 如果名字等于 id 就不写，避免冗余

### 3.4 reassign 的 owner 解析

```ts
private async resolveAssignee(root, target: SessionId, signal) {
  if (target === root.id) return { ownerId: target, ownerName: this.ctx.subagents.namesOf(root).self }
  const descendants = await this.ctx.subagents.listDescendants(root.id, signal)
  const member = descendants.find(e =>
    e.kind !== 'diagnostic' && e.mode === 'continuable' && e.id === target)
  if (member) return { ownerId: target, ...(member.path ? { ownerName: member.path } : {}) }
  throw TEAM_MEMBER_NOT_FOUND
}
```

**只有「可继续后代」（continuable）能被指派**。一次性子代理（one-shot）
不行——它跑完就没了，任务会挂在一个不存在的 owner 上。

### 3.5 dependencies() 的三重校验

```ts
for (const id of values) {
  if (id === self) throw TEAM_TASK_DEPENDENCY_CYCLE      // 自引用
  if (seen.has(id)) throw TEAM_INVALID_ARGUMENT          // 重复
  const task = state.tasks.find(t => t.id === id)
  if (!task || task.status === 'deleted') throw TEAM_TASK_NOT_FOUND
  seen.add(id); result.push(id)
}
```

---

## 四、DAG 校验（task-graph.ts 全文）

```ts
export function assertTaskGraphCandidate(current, candidate) {
  const tasks = new Map(current.map(t => [t.id, t]))
  tasks.set(candidate.id, candidate)

  for (const task of tasks.values()) {
    if (task.status === 'deleted') continue
    const seen = new Set()
    for (const blockerId of task.blockedBy) {
      if (blockerId === task.id) throw cycle
      if (seen.has(blockerId)) throw duplicate
      const blocker = tasks.get(blockerId)
      if (!blocker || blocker.status === 'deleted') throw missing
      // 从这里开始检测环（源码后续部分）
    }
  }
}
```

**全量重扫**，不是增量。任务上限 256，O(n²) 完全可接受（256²=65536 次比较）。

---

## 五、投影机制（projection.ts）——为什么不用文件

### 5.1 事件驱动

```ts
function applyProjectionEvent(state, event) {
  if (event.type === 'team/mode') return { ...state, ...parse(event.data) }
  if (event.type !== 'team/task') return state
  if (selector.teamId !== state.id) return state        // 只认本 Team 的事件
  return applyTask(state, parse(event.data).task)
}

function applyTask(state, task) {
  const index = state.tasks.findIndex(t => t.id === task.id)
  const prior = state.tasks[index]
  if (!prior && task.revision !== 1) throw 'must begin at revision 1'
  if (prior && task.revision !== prior.revision + 1) throw 'revision is not contiguous'
  assertTaskGraphCandidate(state.tasks, task)          // 每次折叠都复验
  // 更新 nextTaskNumber
  return { ...state, enabled: state.enabled ?? true, tasks: ..., nextTaskNumber }
}
```

**两条不变量**（每次折叠都检查）：

1. 新任务必须从 `revision === 1` 开始
2. 已有任务的 revision 必须严格 +1（连续，不能跳）

这保证了**事件流可重放且顺序敏感**——乱序或丢事件会立刻被检出。

### 5.2 失败处理

```ts
catch (error) {
  return { ...state, failure: state.failure ?? String(error) }
}
```

**投影失败不抛异常，而是记到 `failure` 字段**，任务停在最后有效态。UI 单独显示
这个错误（不挡住任务列表）。

### 5.3 视图缓存的坑（我们也可能踩）

```ts
const teamProjectionViews = new WeakMap<readonly TeamTaskSnapshot[], TeamProjection>()

export function teamProjectionView(state) {
  if (state.failure !== undefined) return buildTeamProjection(state)   // 失败时不缓存
  let view = teamProjectionViews.get(state.tasks)
  if (view === undefined || view.enabled !== (state.enabled === true)) {
    view = buildTeamProjection(state)
    teamProjectionViews.set(state.tasks, view)
  }
  return view
}
```

**用 `state.tasks` 数组对象身份做缓存键**。因为 `applyTask` 每次返回新数组，
身份变了就重算。**`enabled` 变化也要重算**（模式切换不改 tasks 数组，所以单独判）。

---

## 六、事务与落盘（journal.ts 全文）

### 6.1 串行化

```ts
private readonly tails = new Map<SessionId, Promise<void>>()

async transact(rootId, operation) {
  const prior = this.tails.get(rootId) ?? Promise.resolve()
  const run = prior.then(operation, operation)      // 前一个失败也继续
  const tail = run.then(() => undefined, () => undefined)   // 吞掉错误做尾巴
  this.tails.set(rootId, tail)
  try { return await run }
  finally { if (this.tails.get(rootId) === tail) this.tails.delete(rootId) }
}
```

**这是 Promise 链式互斥**，不是锁。同一 Lead 的所有操作排队执行，且
**前一个操作失败不会阻塞后一个**（`.then(operation, operation)` 两个分支都跑）。

### 6.2 落盘确认（最容易漏的一环）

```ts
async appendAndFlush(root, task) {
  root.session.append('team/task', { version: 2, teamId: TeamId(root.id), task })
  try {
    const participated = await this.ctx.sessions.flush(root.session)
    if (!participated) throw new Error('No session durability listener participated')
  } catch (error) {
    throw new TeamError(
      `task "${task.id}" revision ${task.revision} is visible, but persistence was not confirmed; read the task before retrying`,
      'TEAM_TASK_PERSISTENCE_UNCONFIRMED', { cause: error })
  }
}
```

**必须先 append 再 flush，且 flush 失败要单独报错**——不能当成普通失败，
因为任务实际已经进了内存状态。

---

## 七、模型工具（tool-src/index.ts 全文）

### 7.1 四个工具的参数

| 工具 | 参数 | 说明 |
|---|---|---|
| `team_task_create` | `subject`(必), `description`(必), `blocked_by?`, `write_scopes?` | 建任务 |
| `team_task_list` | `status?`, `owner?`, `unowned?`, `ready?`, `cursor?`, `limit?` | 列表（默认 50，上限 100） |
| `team_task_get` | `task_id`(必) | 单读 |
| `team_task_update` | `task_id`(必), `expected_revision`(必), `action`(必), 各动作字段 | CAS 改 |

**列表工具的两个细节**：
- `owner` 和 `unowned` **不能同时给**（明确报错）
- 分页返回 `nextCursor`，模型要自己翻页

### 7.2 TEAM_POLICY 提示词（全文，直接可抄）

```
Agent Teams is available in this session.

The Team Lead and all teammates share the same working directory and filesystem.
Edits are immediately visible to every member. Split write work into disjoint
scopes, record expected write scopes on shared tasks, and use task dependencies
when work must be ordered. Write-scope overlap is advisory, not a lock.

Use the names returned by subagent, subagent_fork, or list_agents as owner when
assigning or filtering shared tasks. The root can reassign tasks to itself or any
continuable descendant; other agents claim ready tasks themselves. Shared-task
workflow is list, get, claim with the current revision, perform the work, then
complete. Task readiness never starts an owner. The root agent must wait for
required teammates before giving the final answer.

Task changes do not end wait_agent calls, add inbox messages, or start idle
agents. Use send_message when another agent needs to act on a task.
```

**三句话概括**：
1. 同一个文件系统，写范围只是建议，分工要自己拆
2. 用 agent 名字做 owner；root 能指派，其他人自己 claim
3. **任务变化不会唤醒任何 agent**——要对方动，必须 `send_message`

### 7.3 条件可见性（重要机制）

```ts
ctx.tools.register(defineTool({...}), { when: ({ agent }) => enabled(agent) })

const enabled = (agent) => {
  if (agent === undefined) return false
  try { return ctx.agentTeams.isEnabled(agent) }
  catch (error) {
    if (error instanceof SubagentError && error.code === 'UNAUTHORIZED') return false
    throw error
  }
}
```

**工具在会话级动态可见**：团队模式关闭时，模型根本看不到这四个工具。
提示词段也一样：

```ts
ctx.systemPrompt.section({
  name: 'team:policy',
  text: ({ agent }) => enabled(agent) ? TEAM_POLICY : '',
})
```

**这就是「开关」的实现方式**——不是运行时判断，是**注册时就按条件过滤**。

### 7.4 owner 在工具层的转换

```ts
const withOwnerName = ({ ownerId, ownerName, ...task }) =>
  ownerId === undefined ? task : { ...task, owner: ownerName ?? ownerId }
```

**模型只看到 `owner`（名字），看不到 `ownerId`（会话 id）**。这是刻意的：
id 对模型没意义，名字才能用来 `send_message`。

---

## 八、UI 层（React，逐组件）

### 8.1 TeamBoard（任务板）—— 源码 112 行

**结构**：

```tsx
<section className={css.board} data-with-members={hasMembers} data-team-panel>
  <h3 className={css.header}>
    <span className={css.lead}><IconChecklistOutlineRegular size={14}/></span>
    <span className={css.title}>{t('tasks')}</span>          {/* "共享任务" */}
    <span className={css.progress}>{progressLabel(tasks, t)}</span>
  </h3>
  {failure}                                                   {/* 投影失败时单独一行 */}
  <ul className={css.tasks}>
    {tasks.map(task => <TaskRow ... />)}
  </ul>
</section>
```

**进度文案**：

```ts
function progressLabel(tasks, t) {
  const completed = tasks.filter(t => t.status === 'completed').length
  const active = tasks.filter(t => t.status === 'in_progress').length
  const pending = tasks.length - completed - active
  return [
    ...completed > 0 ? [t('progress.completed', { count: completed })] : [],
    ...active > 0 ? [t('progress.active', { count: active })] : [],
    ...pending > 0 ? [t('progress.pending', { count: pending })] : [],
  ].join(' · ')     // ← 用 EN SPACE + 中点分隔，不是普通空格
}
```

零值省略，只显示非零项。中文是「3 已完成 · 2 进行中 · 1 待处理」。

**TaskRow 的细节**：

```tsx
const blocked = task.status === 'pending' && !task.ready
const owner = task.ownerName ?? task.ownerId ?? t('unowned')   // "未分配"
```

- 状态点：`blocked` → `warning`(橙)；否则 `pending`→`idle`、`in_progress`→`ongoing`、`completed`→`done`
- 主题超长时 `text-overflow: ellipsis`，**悬停 500ms 才显示 tooltip**，且只在被截断时显示（`onlyWhenClipped`）
- 展开后主题 `white-space: pre-wrap`，箭头旋转 180°
- **一次只能展开一个**：`expandedTaskId === task.id`，点另一个会切过去
- 详情只显示 `description` 和 `owner`，**不显示依赖和 writeScopes**（DSH 明确的取舍）

**返回 null 的条件**（重要）：

```tsx
if (!team?.enabled) return null                             // 团队模式没开
if (tasks.length === 0) return failure === null ? null : <只显示 failure>
```

**任务为 0 且无错误时，整块不渲染**——连标题都不显示。

### 8.2 mount.ts —— 挂载到三个槽位

```ts
export function registerAgentTeamUi(ctx) {
  // 1) 语言字典
  ctx.effect(() => ctx.locale.register(NS, { zh, en, ja, es, fr, de, ru, pt }), '...')

  // 2) /team 命令的历史回执渲染
  ctx.slots.inject('conversation.chat.commandview', () => ctx.slots.register({
    name: 'conversation.chat.commandview', key: 'team', locale: NS,
  }, TeamCommandRow))

  ctx.inject(['remote', 'remote.agentTeams'], (scope) => {
    scope.slots.inject('shell.overlay', function* () {
      const disableRequest = createSnapshotStore(null)
      const selectTeamMode = async (sessionId, enabled) => {
        const response = await scope.remote.agentTeams.setEnabled(sessionId, enabled)
        return response.ok ? null : response.error.message
      }
      yield () => { disableRequest.set(null) }              // effect 反注册
      // 停用确认弹窗（整窗浮层）
      yield scope.slots.register({ name: 'shell.overlay', id: 'agent-team.disable', ... },
                                 TeamDisableConfirmation)
      // 模型菜单里的开关
      yield scope.slots.inject('conversation.input.model.options', () =>
        scope.slots.register({ name: 'conversation.input.model.options', id: 'agent-team', ... },
                             TeamModeToggle))
    })
  })

  // 3) 任务板：挂在「Subagent 目录的下半部分」
  ctx.slots.inject('conversation.session.header.actions.subagent.footer', () =>
    ctx.slots.register({
      name: 'conversation.session.header.actions.subagent.footer', id: 'agent-team', locale: NS,
    }, TeamBoard))
}
```

**四个挂载点，各司其职**：

| 槽位 | 组件 | 作用 |
|---|---|---|
| `conversation.chat.commandview` (key='team') | TeamCommandRow | `/team on` 命令的历史回执 |
| `shell.overlay` (id='agent-team.disable') | TeamDisableConfirmation | 停用确认浮层 |
| `conversation.input.model.options` | TeamModeToggle | 模型菜单里的开关行 |
| **`...subagent.footer`** | **TeamBoard** | **任务板，挂在子代理目录下面** |

**最后一个槽位名就是答案**：`conversation.session.header.actions.subagent.footer`
——「会话页头 → 子代理动作 → 页脚」，即**子代理目录的下半部分**。

### 8.3 TeamModeToggle —— 只在根会话显示

```tsx
export function TeamModeToggle(props) {
  const addressedChild = props.useSession(s => s.subagent !== null)
  const listedChild = props.useSessions(s => s.byId[props.sessionId]?.origin === 'subagent')
  if (addressedChild || listedChild) return null        // 子会话不显示
  return <RootTeamModeToggle {...props} />
}
```

**两个判据都用**：一个是 session 快照里的 `subagent` 字段，一个是全局列表里的
`origin === 'subagent'`。覆盖「正在跟子代理对话」和「子代理在列表里」两种情况。

**停用要确认**：

```tsx
const select = (enabled: boolean) => {
  if (!enabled && modelSelection !== undefined && modelSelection.lastUsed !== null) {
    dismiss()                                  // 关掉模型菜单
    requestDisableConfirmation()               // 弹浮层确认
    return
  }
  // …直接切换
}
```

**只在「已经有模型调用历史」时才确认**（`lastUsed !== null`）——刚开的会话直接关，
不烦人。

### 8.4 TeamDisableConfirmation / TeamCommandRow

**停用确认**（76 行）：标题「确认停用智能体团队协作？」，正文说明「会停止共享任务
工具和团队协调指令」，警告「可能影响缓存复用、增加后续 token 用量」。

**命令回执**（65 行）：处理 `/team on|off` 的历史记录。**失败的显示 Users 图标 +
「智能体团队协作」+「执行失败：<原因首行>」**，展开看完整错误；成功的保留原文
（空则显示「已完成」）。

### 8.5 CSS 逐像素规格（可抄的具体数值）

```css
.board { padding: 8px 7px; }
.board[data-with-members='true'] { margin-top: 4px; }   /* 上面有 agent 列表时留 4px */

.header { display:flex; align-items:center; flex-wrap:wrap; gap:4px 7px; margin:0 0 4px; }
.title  { font-size:13px; font-weight:500; line-height:24px; }
.progress { margin-inline-start:4px; font-size:13px; font-weight:400;
            font-variant-numeric: tabular-nums; line-height:20px; }

.taskRow {
  display:flex; align-items:center; gap:7px;
  width: calc(100% + 12px);     /* 负边距，让 hover 底色比内容宽 */
  margin: 0 -6px;
  padding: 7px 6px;
  border-radius: var(--dsw-radius-md);
  font-size: 13px; line-height: 17px;
}
.taskRow:hover { background: var(--dsw-alias-interactive-bg-hover); }

.glyph { width:14px; height:17px; }
.chevron { width:28px; height:17px; }
.details { padding: 0 0 8px 21px; font-size:12px; line-height:18px; }
```

**三个具体数字值得记**：
- 行内边距 `7px 6px`（垂直 7 / 水平 6）
- 详情左缩进 `21px`（= 状态点 14 + gap 7）
- 悬停底色用负边距扩宽 12px

### 8.6 中文文案全文（可直接复用）

```ts
'progress.completed': '{count} 已完成',
'progress.active': '{count} 进行中',
'progress.pending': '{count} 待处理',
'command.title': '智能体团队协作',
'command.running': '执行中',
'command.done': '已完成',
'command.failed': '执行失败',
'command.failedReason': '执行失败：{reason}',
trigger: '任务板',
'mode.label': '启用智能体团队协作',
'mode.infoLabel': '关于智能体团队协作',
'mode.description': '通过共享任务板协调多个智能体的分工与进度，复杂任务表现更佳，token 开销也相应更高。',
'mode.failed': '无法确认智能体团队协作设置已保存，请重试：{message}',
'disable.title': '确认停用智能体团队协作？',
'disable.description': '对话过程中停用智能体团队协作，将停止共享任务工具和团队协调指令。',
'disable.warning': '停用后可能影响缓存复用、增加后续 token 用量与开销，并影响当前任务的协作效果。',
'disable.cancel': '取消',
'disable.confirm': '确认停用',
'disable.close': '关闭',
loading: '正在加载任务板…',
unavailable: '任务板暂不可用',
failure: '任务记录无效：{message}',
empty: '暂无共享任务，可以通过对话创建',
tasks: '共享任务',
owner: '负责人',
unowned: '未分配',
blocked: '被依赖阻塞',
'status.pending': '待处理',
'status.in_progress': '进行中',
'status.completed': '已完成',
```

---

## 九、与 subagent 基座的关系（README-subagent 摘）

**Team 完全建立在 `ctx.subagents` 之上**，自己不管理任何 agent：

| 需要什么 | 用什么 |
|---|---|
| 找 Lead | `ctx.subagents.rootOf(caller)` |
| 成员叫什么 | `ctx.subagents.namesOf(caller).self` |
| 按名字找成员 | `ctx.subagents.resolveName(caller, name)` |
| 列所有后代 | `ctx.subagents.listDescendants(root.id)` |
| 谁能被指派 | 必须 `kind !== 'diagnostic' && mode === 'continuable'` |

**关键约束（README 原文）**：

> 「可继续创建对应可选的 `SubagentProvider.prepareContinuable?()` 方法：方法的
> 存在就是能力检查」

> 「一次性 `SubagentRun` 表示一次可 dispose 的前台委派，只有一个结果，且没有
> 冷恢复操作。」

**所以**：Team 的成员**必须是可继续子代理**。一次性子代理跑完就消失了，
不能承载任务。

---

## 十、DSH 自己承认的局限（README 原文，防我们踩）

- **全量视图广播** — 每次任务变更向已连接浏览器发送完整的未删除任务板
- **单进程** — 不提供 worktree、远程成员、合并或文件系统锁
- **write scope 仅作提示** — Bash / formatter / 代码生成器都能绕过，Lead 必须
  自己检查最终 diff
- **任务更新不会恢复成员** — 需要成员继续工作要发明确消息
- **通信限定在一棵树内** — 成员不能向无关 Team 发消息；只有祖先能中断后代
- **成员关系需要在线 Team 根** — 中间创建者完成后成员保留 Team 身份，但根
  缺失时不再属于活动 Team
- **不会自动释放 owner** — 成员不活动、interrupt、进程退出与工作失败都不会
  释放任务 owner
- **历史排队消息保持未投递** — 没有投递记录的 `team/message/queued` 仍在
  Lead 日志里可读，但不会有成员收到

---

## 十一、对我们（前端控制台）的直接对照

### 11.1 我们有什么 / 缺什么

| DSH 有 | 我们对应物 | 状态 |
|---|---|---|
| `ctx.subagents.rootOf/namesOf/listDescendants` | Claude Code 的 Agent 工具 + `subagent_projection.py`（679 行） | **部分**：能读子代理状态，但没有「按名字解析」的能力 |
| 会话日志追加 `team/task` 事件 | Claude Code 的 jsonl（**只读，我们写不进去**） | **缺**：必须自建存储 |
| `ctx.sessions.flush()` 落盘确认 | 无 | **须自建** |
| 投影 + wire 视图 | 我们的 SSE 推送 | 不同机制 |
| 工具条件可见 | MCP 工具白名单（静态） | **不同**：我们的 MCP 工具是进程级，不按会话变 |
| 模型菜单开关 | 无 | 须自建 |
| SlotRegistry 挂载 | 我们的 harness 面板手写 DOM | 不同机制 |

### 11.2 我们必须解决的三个差异（比原设计文档更细）

**差异 1：存储**

DSH 把任务存在会话日志里，我们写不进 Claude Code 的 jsonl。
**方案**：自建 `<数据目录>/team/<root_sid>.json`，用 `app_state.replace_retry` 原子写。

**但要注意 DSH 的做法给我们的启示**：
- 每次改动都要**落盘确认**（不是 fire-and-forget）
- 落盘失败要**单独报错**，不能当普通失败（因为内存状态已变）
- revision 必须连续，便于检出损坏

**差异 2：成员身份**

DSH 有 `ctx.subagents.namesOf()` 拿 agent 路径名。
我们的 `subagent_projection.py` 能算出 `agentId` 和 `subtype`，但：
- **能不能拿到「名字」**？Claude Code 的子代理有没有稳定的名字/路径？
- 读完 `subagent_projection.py:366` 的 `external_ids {角色名→agentId}`——我们
  确实有「角色名」概念（来自 meta.json），但那依赖三角色机制。

**这条直接和「删三角色」冲突**：三角色删掉后，子代理就没有「角色名」了。
需要确认 Claude Code 的 `SendMessage` 用什么标识子代理。

**差异 3：工具可见性**

DSH 的工具是**按会话条件注册**的（团队关闭时模型看不到工具）。
我们的 MCP server 是**进程级常驻**的，`tools/list` 一次性返回所有工具。

**方案**：MCP 协议支持工具列表动态变化吗？Claude Code 会重读 `tools/list` 吗？
**这是必须验证的点。**

如果不行，退路是：工具常驻可见，但 `team_task_*` 在团队关闭时返回
「团队模式未启用」的错误。

---

## 十二、对设计的修正（基于源码调研）

### 12.1 原设计稿需要改的地方

| 原设计 | 源码事实 | 修正 |
|---|---|---|
| 「参照 task-graph.ts 的四条规则」 | 实际是**全量重扫**不是增量 | 我们的小规模也全量扫，简单可靠 |
| 「journal 用事件溯源」 | 不是通用事件溯源，是**会话日志追加 + 投影折叠** | 我们不需要事件溯源，直接存 JSON + revision |
| 「owner 用 session id」 | 模型只看 `ownerName`，id 藏在下面 | 我们也要有 name 概念，否则模型无法 `send_message` |
| 「writeScopes 做提示」 | DSH 的冲突检测只比 `in_progress` 的任务 | 照抄：只在任务已经进行中时才比 |
| 「256 条上限」 | 确认是 `maxTasks` 默认 256，按未删除计 | 一致 |
| 「一次只能展开一个任务」 | 确认（`expandedTaskId` 单值） | 一致 |
| 「任务为 0 不渲染」 | 确认（`tasks.length === 0 && !failure` → null） | 一致 |

### 12.2 新增必须实现的细节（原设计遗漏）

1. **`TEAM_TASK_PERSISTENCE_UNCONFIRMED` 语义**：落盘失败但内存已变，重试前要先读
2. **revision 连续性校验**：读回时检查 `revision === prior.revision + 1`，不连续报损坏
3. **claim 幂等**：自己已占用的任务可以重复 claim
4. **`reassign` 只认可继续成员**：一次性子代理不能当 owner
5. **`ownerName` 的生成**：从 agent 树路径取，不是随便起的名字
6. **DAG 全量复验**：每次改动都验整张图，不只验本次的边
7. **列表工具分页**：`cursor` + `limit`（1-100），返回 `nextCursor`
8. **`owner` 与 `unowned` 互斥**：同时给要报错
9. **进度文案零值省略**：只显示非零项
10. **停用确认的条件**：只在有模型调用历史时才弹

---

## 十三、下一步（仍需验证的三件事）

1. **Claude Code 子代理的身份标识**：`SendMessage` 按什么寻址？我们能否拿到稳定的
   名字/路径？（决定 `ownerName` 和 Lead 判定）
2. **MCP `tools/list` 动态性**：Claude Code 会不会重读？（决定工具条件可见的可行性）
3. **主会话在 `subagent_projection.py` 里的状态**：投影是给子代理算的，根会话自己
   的「当前动作」怎么拿？（决定成员树根卡片）

这三条不确认，架构细节定不了。

---

## 十四、一句话总结

**DSH 的 Agent Teams = 8 字段任务模型 + 8 个动作 + 4 条 DAG 校验 + 乐观锁 +
会话日志投影 + 4 个条件可见的 MCP 工具 + 一个只读 React 面板。**

它刻意做得极小：没有优先级、没有标签、没有自动释放、没有跨 Team、没有
worktree 隔离。**它把复杂度全部压给了模型**（靠 TEAM_POLICY 提示词约定分工），
框架只负责「账本正确」。

我们要照抄的是这些「小」，不是加上更多。**特别值得抄的三条**：
1. `revision` 连续 + CAS：并发安全的最小实现
2. `TEAM_TASK_PERSISTENCE_UNCONFIRMED`：承认「内存变了但没落盘」这个中间态
3. **工具按会话条件可见**：团队关着的时候模型根本不知道有这套工具
