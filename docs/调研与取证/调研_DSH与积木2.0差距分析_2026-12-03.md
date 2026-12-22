# DSH（DeepSeek Harness）调研与积木 2.0 差距分析

> 调研日期：2026-12-03
> 调研对象：`@deepseek-ai/dsh` 0.2.2-rc.5 / `@deepseek-ai/cordis` 4.1.0 / `@deepseek-ai/dsh-web-app` / `dsh-cordis-client-runner` / `dsh-client-ui-slots` / `dsh-client-ui-renderer` / `dsh-app-boot` / `cordis-plugin-loader`
> 目的：为「积木 2.0（后端零耦合热插拔 + 前端插件化）」提供可执行的参考实现，对照本工程模块化 1.0 现状，给出差距清单与实施顺序。
> 本文**不是**实施计划，是调研 + 差距分析。实施顺序见第七节，具体排期由你拍板。

---

## 零、结论先行

三句话：

1. **DSH 的即插即用不是靠目录约定，是靠一个运行时服务容器（cordis）+ 一个声明式插件树（Loader + patch 层）+ 一个渲染槽位表（SlotRegistry）三件套。** 我们的积木 1.0 只有「目录 + 声明」，缺的全部在运行时层。
2. **我们缺的不是「怎么写 plugin.py」，是「插件之间怎么不互相 import」。** DSH 用 `inject: ['svc']` 声明依赖、用 `ctx.provide()` 注册能力、用 fiber 卸载级联清理；我们用的是函数内延迟 `from src.x import y`——看着像解耦，实际上仍是硬编码依赖，删掉那个域照样 ImportError。
3. **前端差距比后端大一个数量级。** DSH 的前端插件是一个被 `evaluate()` 求值的纯 JS async 函数，拿到的是白名单 `ctx`（只有 `effect/on/provide/timeout/...` + 自己 inject 声明的服务），注册 UI 靠 `ctx.slots.register()`；我们的前端还有 517 处 `window.X =` 挂载、42 处 `typeof window.X` 探测、114 个 script 标签。`core/sense.js` 和 `core/tabs.js` 已经建对了形状，但只是「总线」，不是「容器」。

**能真按你的即插即用设想做到吗？—— 能，但要接受两个前提：**

- **前提 A：插件跑在同一个进程里，隔离是「API 纪律」不是「安全边界」。** DSH 自己的 guard.ts 头注释写得很直白：*"This is API discipline, not a security boundary: a dynamic package's code is as trusted as the host process that accepted its definition."* 我们做档 1（前端插件）时也必须是这个定位——防误用，不防恶意。
- **前提 B：要做到「删掉任意业务域目录，其余一切照常」，`server.py` 必须真的变成空壳。** 现在它还有 119 个 `@app.route`，其中 108 个是业务路由（`api/ai` 16 个、`api/skills` 14 个、`api/update` 6 个、`api/snip` 6 个、`api/data_dir` 5 个……）。这一步是纯体力活，但没有它，「热插拔验收判据」永远不成立。

---

## 一、DSH 是什么（事实，不是印象）

| 项 | 事实 | 来源 |
|---|---|---|
| 包名 | `@deepseek-ai/dsh`，CLI 名 `dsh` | npm registry |
| 当前版本 | `0.2.2-rc.5`（latest = next = rc 版，还没正式发） | npm registry |
| 许可证 | BSD-3-Clause | npm registry |
| 仓库 | `github.com/deepseek-ai/deepseek-harness`（monorepo） | npm repository 字段 |
| 底层框架 | `@deepseek-ai/cordis` ~4.1.0（BSD，`vendor/cordis` 在仓库内） | dsh 的 dependencies |
| 直接依赖数 | 40+ 个 `@deepseek-ai/*` 包，逐个对应一个能力/工具/UI 面 | npm registry |
| 运行形态 | `dsh --profile <name>`，profile 决定加载哪些 bundle | dsh README |

依赖清单本身已经说明了架构：**每个能力是一个独立包**，不是一个大包里的一个文件。抽样（全部来自 `@deepseek-ai/dsh` 的 dependencies）：

```
dsh-base / dsh-web-app / dsh-acp-app / dsh-sdk-app      ← 表层（surface）
dsh-persona / dsh-agent-instructions / dsh-time-context  ← agent 层
dsh-tool-bash / dsh-tool-pwsh / dsh-tool-fs / dsh-tool-web / dsh-tool-todo / ...  ← 工具
dsh-skill / dsh-skill-filesystem / dsh-tool-skill        ← 技能
dsh-plan-mode / dsh-compaction-basic / dsh-goal          ← 上下文治理
dsh-mcp-client / dsh-http-proxy / dsh-terminal           ← 外设接入
dsh-client-* / dsh-cordis-client-runner                  ← 浏览器侧
dsh-plugin-manager / dsh-app-boot / dsh-home-paths       ← 装配
```

**关键观察：连「读一个文件」这样的能力都是独立包（`dsh-tool-fs`）。** 这是即插即用的极致形态——用户不装 `dsh-tool-fs`，模型就没有 fs 工具，其他一切照常。

---

## 二、cordis：即插即用的真正机制

cordis 源码只有 2811 行 TypeScript（9 个文件），核心概念四个。以下全部基于 `@deepseek-ai/cordis@4.1.0` 的实际源码。

### 2.1 Context：可派生的依赖容器

`src/context.ts`，146 行。要点：

- `Context` 是一个 **Proxy**（`ReflectService.handler`），属性读取走服务解析器——所以 `ctx.logger` 实际是「查 logger 服务」。
- `ctx.extend(meta)` 派生子上下文（原型继承，不改父）；`ctx.isolate(name, label)` 给某个服务名独立作用域；`ctx.intercept(name, config)` 给某服务的配置加一层覆盖。
- 四个内置服务挂在 context 上：`events`（事件总线）、`logger`、`reflect`（`ctx.get`/`ctx.provide` 的实现）、`registry`（插件注册表）。

我们对照：**没有对应物。** `app_state` 是全局单例模块，各域直接 `import src.app_state as _st`。这不算错——app_state 是底座——但**域与域之间**也没有容器，直接互相 import。

### 2.2 Service：能力即服务

`src/service.ts`，115 行。要点：

```ts
export abstract class Service<out T = never> {
  constructor(protected ctx: Context, name: string) {
    // 构造即注册：ctx.reflect.provide(name, self, check)
    // 随所属 fiber 卸载自动注销
  }
  [symbols.resolveConfig](base?, head?)  // 合并祖先 intercept 配置
}
```

一个能力 = 一个继承 `Service` 的类，构造时把自己注册到 `ctx` 上。**其他插件不 import 这个类，只写 `inject: ['counter']`，然后 `ctx.counter.next()`。**

README 里的最小例子就是这个：

```ts
class Counter extends Service {
  value = 0
  constructor(ctx: Context) { super(ctx, 'counter') }
  next() { return ++this.value }
}

const greeter = Object.assign((ctx) => {
  ctx.on('app/ready', (m) => ctx.logger.info('%s #%d', m, ctx.counter.next()))
}, { inject: ['counter'] })
```

**注意 `ctx.counter` 不是从任何模块 import 来的**——是容器注入的。删掉 Counter 插件，greeter 就停在 PENDING 状态，不会崩。

### 2.3 Fiber：生命周期与级联销毁

`src/fiber.ts`，820 行。这是整个框架最重的部分。六个状态（源码原文）：

```
PENDING  — 等待所需服务
LOADING  — 插件回调执行中
ACTIVE   — 已加载，正在提供服务
FAILED   — 回调或配置抛错
UNLOADING— 清理器执行中
DISPOSED — 已移除，不可重启
```

核心机制：

- **`ctx.effect(() => disposer)`**：插件注册的每样东西（事件监听、定时器、服务提供、UI 槽位）都包在 effect 里，返回一个反注册函数。fiber 卸载时**按注册逆序**依次执行。
- **`inject` 驱动自动重载**：`_checkImpl(name)` 在依赖服务出现/消失时触发 `_refresh()` → 计算 epoch → 变则 `_reload()`（重跑插件）或 `_unload()`。**依赖方永远不会因为依赖缺失而抛错，它只是停在那**。
- **`DisposableList` + `_disposables`**：所有清理器挂在 fiber 上，父 fiber 卸载会级联到子 fiber。

对照我们：**没有生命周期**。`PLUGIN` 是 frozen dataclass，`register(app, plugin)` 挂完就结束了。没有「卸载」概念，没有「注册即自带反注册」。我们的服务（如 `_state`、后台线程、SSE 连接）都是模块级全局，进程退出才释放。

### 2.4 Registry + Inject：声明式依赖

`src/registry.ts`，337 行。要点：

- 插件形状三种：函数 `(ctx, config) => any`、类 `new (ctx, config)`、对象 `{ apply(ctx, config) }`。
- `Plugin.Base` 的可选字段：`name`、`Config`（standard-schema 校验器）、**`inject`**（依赖声明）、`provide`、`intercept`。
- `ctx.plugin(plugin, config)` 创建 fiber；`ctx.inject(['svc'], cb)` 是它的语法糖。
- **`Inject.resolve()` 把数组/对象/类继承的 inject 归一成 map**——数组形式表示「只需要服务，不需要配置」，对象形式表示「服务名 → 该服务给我的配置覆盖」。

对照我们：**`requires` 是插件名，不是服务名。** 语义是「加载顺序」，不是「能力依赖」。差别很关键：

| | cordis `inject` | 我们 `requires` |
|---|---|---|
| 依赖对象 | 运行时服务 | 静态插件名 |
| 缺失时 | 停在 PENDING，不崩 | 拓扑排序阶段抛 `ValueError` |
| 提供者换了 | 自动重载依赖方 | 无感（编译期就绑死了） |
| 检测方式 | `ctx.get('x') !== undefined` | 静态扫描 import |

---

## 三、Loader：声明式插件树 + patch 层

`@deepseek-ai/cordis-plugin-loader` 1.1.0 + `@deepseek-ai/dsh-app-boot`（1286 + 762 + ... 行）。

### 3.1 三层结构

```
patch 层（YAML，声明式）
   ├── bundle 的 cordis.patch.yml（每个包自带）
   ├── profile 自己的 cordis.patch.yml
   ├── $DSH_HOME/cordis.patch.yml（用户级）
   └── --patch 命令行覆盖
        ↓ 叠成一张最终配置
Loader 配置树（EntryTree / EntryGroup / Entry）
        ↓ 每个 Entry 对应一个 ctx.plugin()
运行中的 fiber 图
```

`dsh-web-app` 的 `cordis.patch.yml` 第 1-10 行原文说明了叠层顺序：

> *"Applied after dsh-base's insert; rows here override base rows by id, with the profile's own cordis.patch.yml and any --patch overlays still to come. A patch replaces the targeted row's whole `config`, so each row below restates every key it owns."*

### 3.2 Entry 的能力

`config/entry.ts`。一个 Entry 有：

- `id`（patch 按 id 覆盖，前面那句「override base rows by id」就是靠它）
- `name`（包名 / 插件路径）
- `config`（该插件的配置，**整体替换**不深合并）
- `disabled`：`boolean | null`，还可以是 `!!js` 表达式——**按运行时条件禁用**。`dsh-web-app` 里就有实例：

```yaml
- id: tool-bash
  name: '@deepseek-ai/dsh-tool-bash'
  disabled: !!js process.platform === 'win32'
- id: tool-pwsh
  name: '@deepseek-ai/dsh-tool-pwsh'
  disabled: !!js process.platform !== 'win32'
```

Windows 上不装 bash 工具，装 pwsh 工具——**同一个 bundle，两行 `!!js` 表达式**。这正对应我们的 `process="main"|"worker"|"both"` 过滤，但 DSH 的粒度更细（可以按任意运行时条件，不限于进程角色）。

- `isolate: { planMode: true }`：给这棵子树的服务名独立作用域（`cordis-plugin-group` 的 isolate）。`dsh-web-app` 的 preset 里用它做「plan 模式下独立的 planMode 服务」。

### 3.3 required 与 fail-loud

`dsh-app-boot/src/index.ts` 的 `requiredStartupEntryIds`：少数 entry 标记为 required，失败会**阻止整棵树通过启动检查**；其余 entry 失败只记 warning，不影响启动。`profile-boot.ts` 的注释说得清楚：

> *"Optional plugin failures do not block the readiness announcement; required startup failures or a tree released mid-startup announce nothing."*

对照我们：没有 required 概念。`registry.register()` 失败抛异常（大声报错，这是对的），但没有「哪些失败可以容忍」的分级。我们现在是 `report_load_error` 记下来 + 调用方自己决定——粒度有，语义没定义。

### 3.4 profile / bundle

- **bundle** = 一个包自带的 patch 文件（`cordis.patch.yml` + `presets/`）。包在 `package.json` 里声明自己是 bundle。
- **profile** = 用户的一个装配方案，`package.json` 里列 `dsh.profile.bundles`。`dsh plugin --profile X add Y` 就是往 profile 里挂 bundle。
- **profile 目录** = 独立的 pnpm 工作区（`resolveProfileDir`），装的是 npm 包，不是源码拷贝。

这一层给我们的启示：**「装一个功能」应该是「往配置里加一行 + 装一个包」，不是「改源码」。**

---

## 四、前端：三套机制

DSH 前端比后端更「插件化」——因为它是浏览器，模块边界更硬。

### 4.1 浏览器名录：`dsh.client` 行 + `window.__DSH_BOOT__`

`dsh-web-app/cordis.patch.yml` 第 34-35 行原文：

> *"`dsh.client` rows are the browser roster the modules node half scans into `window.__DSH_BOOT__`; the modules row is simultaneously a host row."*

也就是说：**哪些浏览器插件要加载，写在服务端的 patch YAML 里，服务端扫成一个 JS 数组塞进页面的 `window.__DSH_BOOT__`**。页面启动时按这份名录逐个加载。

对照我们：`index.html` 硬编码 114 个 `<script>` 标签（78 个 module）。**加载哪些前端模块是写在 HTML 里的，不是配置驱动的。**

### 4.2 槽位系统：`SlotRegistry`

`@deepseek-ai/dsh-client-ui-slots`（`src/index.ts` 1000+ 行）+ `dsh-client-ui-renderer`（`client/registry.ts` 764 行）。

槽位类型五种（源码原文）：

```ts
export type SlotKind = 'single' | 'list' | 'keyed' | 'chain' | 'hoc'
```

- `single`：单占位，后注册的 **shadow** 前者（按 priority 排序，高优先级胜出）。`root` 槽就是 single。
- `list`：追加，多条目共存。
- `keyed`：按 key 区分，同 key 内按 priority。
- `chain`：链条式，按 priority 升序依次执行（中间件模式）。
- `hoc`：高阶组件包裹。

`root` 槽的注释（registry.ts 第 43-52 行）说明了一个重要的设计取舍：

> *"DO NOT register here. This is a single slot, so a second entry does not sit beside the frame — it shadows it... For a surface of your own that floats over the whole app, register into `shell.overlay` instead (a list slot: additive, and click-through until your entry opts into pointer events)."*

**「加一个界面」= 注册到某个槽**，而不是改 `editor.js` 里的 `if (kind === 'xxx')`。

对照我们：`core/tabs.js` 的 `registerTabKind(kind, spec)` 已经是对的形状（1256 行，够大），但它只管「tab 类型」一件事。DSH 的槽位系统管的是**界面上所有可插入的位置**（侧栏、状态栏、设置页、命令面板、overlay……）。

`registry.ts` 的 `SlotCore.register` 还做了一件我们没做的事：**注册即记账（ledger）**。每个包的每次注册都记一行 `{slot, priority}`，卸载时按 ledger 反查清理。这是「可卸载」的前提。

### 4.3 动态包：`dsh-cordis-client-runner`

这是最接近「第三方插件」的形态。README 原文说明了浏览器半的运行环境：

> *"浏览器半用纯 JavaScript 编写——无 JSX、无 TypeScript、不能 import 模块——并作为一个 async 函数运行。它拿到一组固定的名字——`React`、`console`、`styles` 与 `host`——而 `fetch`、`setTimeout` 这类浏览器全局不可用。返回的插件只能使用生命周期动词，以及它自己在 `inject` 里声明的服务。"*

`src/client/guard.ts` 的两组白名单（源码原文）：

```ts
const CTX_VERBS = new Set([
  'effect', 'on', 'once', 'provide', 'timeout', 'interval',
  'setTimeout', 'setInterval', 'throttle', 'debounce',
])
```

guard.ts 的头注释又强调了定位：

> *"This is API discipline, not a security boundary: a dynamic package's code is as trusted as the host process that accepted its definition."*

**这正是我们的 `设计_积木框架与插件接口` 里「档 1 前端插件」该长的样子。** 你文档里写的 `export default { name, title, actions, activate(ctx) }` 和 DSH 的 `activate(ctx)` 是同一个思路；差别在 **DSH 的 `ctx` 是 guard 包装的 façade（白名单 + 服务注入 + 定时器归 fiber）**，而我们的 `ctx` 还没定义。

### 4.4 一次动态包 run 的完整流程（README 原文摘译）

> *"一条 `cordis/request-run` 事件问这一页要不要运行某个定义。作答的一方——审批后的页面，或按下运行的用户——驱动编排：先 host 半（host 半失败会在浏览器动作之前短路），再取源码，再浏览器半，最后一次结算带上发生的一切。浏览器半源码作为 async 函数体求值，符号面就是参数；返回的插件经 guard 包装后通过 loader 挂载；结算报告已装载的 revision，或失败阶段加闭包、guard 或 fiber 的消息。"*

关键设计：**先跑宿主半，成功了才跑浏览器半**——避免「UI 跑起来了但后端能力没有」。我们有类似约束的地方（`typeof window.fcShell` 判断），但那是调用点各自判断，不是框架级编排。

---

## 五、逐条差距表

### 5.1 后端

| 能力 | DSH | 我们（积木 1.0，a721） | 差距 | 工作量 |
|---|---|---|---|---|
| 依赖声明 | `inject: ['svc']`，按服务名 | `requires=("harness",)`，按插件名 | **语义不同**：我们的是加载顺序，不是能力依赖 | 中 |
| 能力注册 | `Service` 构造即 `ctx.provide()` | 无 | **缺整套机制** | 大 |
| 缺失依赖行为 | 停 PENDING，不崩 | 拓扑排序抛错 | 我们要的是「不崩」 | 小（机制改动大） |
| 生命周期 | fiber 六态 + effect 反注册级联 | 无（模块级全局） | **缺整套机制** | 大 |
| 卸载 | `fiber.dispose()` 逆序清 effect | 无 | 缺 | 大 |
| 热重载 | `fiber.update()` / HMR | 无 | 缺（非 2.0 必需） | —— |
| 配置驱动加载 | YAML patch 层 + `!!js` 条件 | `plugin.py` 硬编码声明 | 我们的是「代码即配置」 | 中 |
| 进程角色过滤 | `!!js process.platform === 'win32'` 任意条件 | `process="main"/"worker"/"both"` | 我们够用，粒度粗 | 小 |
| 分级容错 | required vs optional | 全部「大声报错」 | 缺分级语义 | 小 |
| 组装根 | `dsh` CLI 只做 profile boot | `server.py` 还有 108 个业务路由 | **必须拆空** | **大** |
| 域间依赖 | 容器注入，零直接 import | 35 处函数内延迟 `from src.x import y` | 延迟 import 不解决耦合 | 大 |

**后端 2.0 的核心矛盾一句话：**

> `from src.harness.claude_conn import make_conpty`（延迟执行）和 `import ...`（顶层执行）在「能不能删掉 harness 域」这个问题上**完全等价**——两者都是编译期绑定，都会 ImportError。延迟 import 只是把错误从启动期挪到了运行期，**不是解耦**。

要真正解耦，必须改成：

```python
# harness 域提供
ctx.provide("conpty", make_conpty)

# term 域消费（现在是这样）
from src.harness.claude_conn import make_conpty      # ← 硬绑

# 改成
conpty = ctx.lookup("conpty")                       # ← 可选能力
if conpty is None:
    raise RuntimeError("term 域需要 conpty 能力，请安装 harness 域")
    # 或者降级：用 subprocess 替代
```

### 5.2 前端

| 能力 | DSH | 我们（当前进度） | 差距 |
|---|---|---|---|
| 加载入口 | 单入口 + `window.__DSH_BOOT__` 名录 | `index.html` 114 个 script（78 module） | **大**：名录要配置化 |
| 模块边界 | ES module + `index.js` 出口 | docview/ 有 index.js，harness/ lanzi/ 没有 | 中 |
| 全局挂载 | 无（React + 槽位） | **517 处 `window.X =`** | **大** |
| 运行时探测 | guard 白名单 | **42 处 `typeof window.X`** | 中（core/shell.js 未建） |
| 指令总线 | cordis events | `core/sense.js` 116 行，**已建对** | 小（补守卫） |
| Tab 注册 | SlotRegistry 五种槽位 | `core/tabs.js` 1256 行，只管 tab | 中（要不要扩成通用槽位？见第八节） |
| 界面插入点 | 全槽位（侧栏/状态栏/设置/命令/overlay） | 无统一机制，各写各的 | 大 |
| 第三方插件 | `evaluate()` + guard façade | 无 | 大 |
| 热重载 | `dsh-client-hmr`（SSE 重建） | 无 | 非必需 |

### 5.3 守卫（这是 DSH 没写但我们更需要的东西）

DSH 靠 TypeScript 类型系统 + `schemastery` 运行时校验，很多错误编不出来。我们是 Python + 裸 JS，**只能靠守卫测试**。你文档里已经列了这几条，我核对了一下现状：

| 守卫 | 现状 |
|---|---|
| `test_app_state_path_formula.py` | **已有** |
| `test_plugin_contract.py` | **已有** |
| `test_no_deep_import.py` | **已有**（静态强制 EXPORTS） |
| `test_core_plugin.py` | **已有** |
| `test_backend_import_all.py` | **已有**（子进程真实导入） |
| `test_import_targets_exist.py` | **已有**（静态引用目标存在） |
| `test_tab_kinds_registered.py` | **缺** |
| `test_sense_actions_registered.py` | **缺** |
| `test_module_graph.py` | **缺**（前端循环依赖基线） |
| 7 处「恒绿」守卫自检 | **未做**（`test_no_undefined_names.py` / `test_p4_cleanup.py` / `test_module_exports.py` 等扫空目录也报绿） |

---

## 六、可以做 / 不要做（基于 DSH 的实证取舍）

### 6.1 值得照搬的

1. **服务容器 + `inject` 声明**——这是 2.0 的地基，没有它一切白谈。
2. **effect 反注册**——我们的服务（后台线程、SSE、定时器）现在都是模块级全局，进程不退就释放不了。改成 effect 是「可卸载」的前提。
3. **required vs optional 分级**——DSH 里 optional 插件失败不阻止启动，required 失败才 fail-loud。我们现在全大声，容易「一个可选插件坏了整个工具起不来」。
4. **前端 guard façade**——`ctx` 白名单 + 服务注入 + 定时器归 fiber，这三条是第三方插件安全可用的最低要求。
5. **注册 ledger**——每个注册记一行，卸载时按 ledger 反查。这是「可卸载」的账本。
6. **配置驱动加载**——`window.__DSH_BOOT__` 的名录机制，把 `index.html` 的 114 个 script 收成一份配置。

### 6.2 不必照搬的

1. **cordis 的 Proxy 上下文实现**——TS 的 Proxy + symbol 隔离是为多 realm 设计的，我们 Python 用简单的字典服务表就够。**机制学，实现不必抄。**
2. **五种槽位类型**——`single/list/keyed/chain/hoc` 是为 React 组件树设计的。我们的 UI 是原生 DOM，`list`（追加）和 `single`（替换）两种够用，最多加 `keyed`。
3. **patch YAML 叠层**——DSH 的 4 层 patch 是为了支持「用户级覆盖 + 命令行覆盖」的发行形态。我们是内部工具，2 层（默认 + 用户配置）足够。
4. **动态包 evaluate + guard 全套**——这是给「用户写第三方 UI 插件」用的。我们档 1 插件可以先做成「丢进 `data/plugins/` 的 JS 文件 + 一个 manifest」，不做沙箱求值，用普通的 `import()`。**等真的有人写第三方插件了，再上 guard。**
5. **file fiber / reload / HMR**——热重载是开发体验，不是即插即用。2.0 不做。

### 6.3 DSH 自己也没解决的（别当成标杆）

- **重启丢失**：README 明写「刷新按设计从干净状态开始——host 仍持有定义，本页在再次被要求之前不运行它」。动态包不持久。
- **动态包崩溃**：只上报，不自动恢复（`renderFailures` 给面板看）。
- **进程隔离**：不做（`档 3` 在 DSH 里也没有；它全是同进程不同包）。
- **配置同源**：patch 覆盖是「整体替换」不是深合并，每行都要重述自己的全部键——这是**代价**不是优点，`dsh-web-app` 的 YAML 里到处是「restates every key it owns」的注释。

---

## 七、推荐实施顺序（供你完成 1.0 后开工）

**用户定调（2026-12-03）**：交付按补丁代次递进，**2.x 整个系列就是追赶 DSH 的过程**。
- **1.x** = 目录与声明（后端已完成，前端在做）
- **2.0** = 追赶 DSH 的**第一步，只做简单的**：机制地基 + 一眼可见的解耦，够用即止
- **2.1 / 2.2 / …** = 在这个地基上继续往 DSH 的形态靠拢，每步独立可交付

所以下面表格的「代次」列标的是**哪个 2.x 补丁**做，不是「做 / 不做」：

| 阶段 | 项 | 代次 |
|---|---|---|
| A1 | `src/core/capability.py`（provide/lookup/require） | 2.0 |
| A2 | `Plugin.provides` 声明 + 一致性核对 | 2.0 |
| A3 | 35 处延迟 import 改 lookup（**分批，先做被删即崩的那几条**） | 2.0 起，2.1 收尾 |
| A4 | `test_capability.py` | 2.0 |
| B1 | 按功能分组下沉路由 | 2.0 起，2.1 收尾 |
| B2 | server.py 只留静态伺服 + 总线 | 2.0 |
| B3 | `test_server_is_pure_assembly.py` | 2.0 |
| C1-C3 | required / optional 分级 | 2.0 |
| C4 | 热插拔验收（移走一个域照常跑） | **2.0 验收判据** |
| D1 | `core/shell.js`（42 处 typeof 收口） | 2.0 |
| E1 | 7 处恒绿守卫补自检 | 2.0 |
| E2-E3 | 文档收尾 | 2.0 |
| D2 | 单入口 + 名录驱动加载 | 2.1 |
| D3-D4 | 档 1 插件加载器 + `/plugins/` 路由 | 2.1 |
| D5-D6 | 插件守卫 + 端到端示例 | 2.1 / 2.2 |

**2.0 的一句话目标**：**后端可以物理删掉任意一个非底座域目录而不改其他文件，整台工具照常起、其余域照常跑；前端 `typeof window` 全部收口到 `core/shell.js`。** 就这两条，不多做。做到这里 2.0 就收工，剩下的交给 2.1。

**核心原则仍然是：先建机制，再搬代码。** 顺序反了会返工。

### 阶段 A：能力容器（后端，最优先）

**为什么最先：** 没有 `provide/lookup`，域间耦合永远解不开，后面的搬运全是白搬。

1. **A1 建 `src/core/capability.py`**：极简服务表。
   ```python
   _capabilities: dict[str, Any] = {}
   def provide(key: str, impl): ...      # 幂等，重复提供报错
   def lookup(key: str, default=None): ...
   def require(key: str) -> Any: ...     # 缺失抛错，带清晰文案
   def provided() -> dict: ...           # 诊断/自检用
   ```
   **不要一开始就做 cordis 的 isolate/intercept**——我们没多 realm 需求，YAGNI。

2. **A2 给 `Plugin` 加 `provides: Tuple[str, ...]`**，在 `register()` 里核对：插件声明的能力与实际情况一致（提供了没声明 → 报错；声明了没提供 → 报错）。

3. **A3 把 35 处延迟 import 逐个改成 `lookup`**。每个改动配套：
   - 定义能力名（无点号小写，如 `conpty` / `download_dir` / `office_engine`）
   - 调用点改成 `lookup` 或 `require`
   - 缺失时的降级行为要**明确写出来**（报错？跳过？用替代实现？）

   **验收：`python -c "import src.server"` 在删掉任一非核心域目录后仍成功。**

4. **A4 建 `test_capability.py`**：每条能力都有提供者、无重复提供、无孤儿 lookup。

### 阶段 B：拆空 server.py（后端，体力活）

**为什么必须做：** 「删掉 `src/lanzi/` 照常跑」的前提是 server.py 不 import lanzi 的任何东西。

1. **B1 按功能分组，把 108 个路由下沉回各域蓝图**：
   ```
   api/ai (16)          → harness（AI 会话/流式）
   api/skills (14)      → harness（技能仓库已归 harness）
   api/update (6)       → sys
   api/update_server(3) → sys
   api/snip (6)         → harness
   api/data_dir (5)     → res 【已拍板，见 8.2】
   api/backend_log (4)  → core
   api/log_dir (2)      → core
   api/office (3)       → doc
   api/claude (3)       → harness
   api/proxy (2) / api/usage (2) → net
   api/lanzi (2)        → lanzi
   api/harness (2)      → harness
   api/connect (2)      → term
   api/cmd_lib (2)      → term 【已拍板，见 8.3】
   ```
   归属问题已全部裁定（第八节），不再有「？」。

2. **B2 保留在 server.py 的**：静态伺服（`web/`、`vendor/`、`ico/`、`favicon`）、`api/status`、`api/stream`（SSE 总线）、`api/theme`、`api/worker_endpoint`、`api/shell_log`。这些是「组装根自身的职责」，不该下沉。

3. **B3 验收：`server.py` 顶层只剩 `import src.app_state`、`from src.core.registry import mount_all`、Flask 自身。** 加守卫钉住：`test_server_is_pure_assembly.py` 断言 server.py 里没有 `from src.<业务域>`。

### 阶段 C：可选能力 + required 分级（后端，补齐语义）

1. **C1** `Plugin` 加 `required: bool = True`（默认 required，保持现状语义）。
2. **C2** `mount_all` 里：required 插件失败 → 抛；optional 失败 → 记 `LOAD_ERRORS`，继续。
3. **C3** 主界面展示「哪些 optional 插件没起来」（复用现有的状态条/日志）。
4. **C4 热插拔验收测试**：`test_hotplug_removal.py`——在临时副本里 `shutil.move` 掉 `src/lanzi/`，起后端，断言 `/api/status` 200 且没有 lanzi 路由。**这个测试要跑在 D 盘临时目录**（AGENTS.md 铁律：不许在 C 盘跑测试）。

### 阶段 D：前端容器（前端，最关键）

**前置：前端模块化 1.0（阶段 3/4）已完成。**

1. **D1 建 `web/js/core/shell.js`**（你文档 2.1 已经写好了形状）——42 处 `typeof window.fcShell` 收口。
2. **D2 名录驱动加载**：`index.html` 只引 `web/js/main.js`，`main.js` 按一份清单（先可以是静态数组，后续可配置化）逐个 `import()`。
3. **D3 建 `web/js/core/plugins.js`**：档 1 插件加载器。
   ```js
   export async function loadPlugins(names) {
     for (const name of names) {
       const mod = await import(`/plugins/${name}/index.js`);
       const p = mod.default;
       if (!p || !p.name || typeof p.activate !== 'function') { /* 大声报错 */ continue; }
       await p.activate(PLUGIN_API);   // PLUGIN_API = { registerAction, registerTabKind, shell, api }
     }
   }
   ```
   **先不做 guard**（见 6.2 第 4 条）。
4. **D4 后端加两条路由**：`GET /api/plugins/list`（扫 `st.DATA_DIR/plugins/*/index.js`）、静态挂载 `/plugins/`。
5. **D5 加守卫**：`test_plugin_actions_registered.py`（后端广播的 action 都有前端处理者）、`test_module_graph.py`（无循环依赖）。
6. **D6 「加一个 tab」的端到端验证**：写一个最小示例插件（`data/plugins/demo/index.js`），注册一个 tab kind + 一个 action，在真实界面点开。**用 AI 浏览器验证**（AGENTS.md 铁律：不许直接操作工具本体）。

### 阶段 E：收尾

1. **E1** 7 处恒绿守卫补自检（这是「测试可信」的前提，DSH 靠 TS 类型系统兜，我们只能靠这个）。
2. **E2** 更新 AGENTS.md 的积木框架条目。
3. **E3** 写 `docs/积木2.0_接口文档.md`（给未来的插件作者看）。

---

## 八、已拍板的决策点（2026-12-03 用户裁定）

原「待拍板」五条已全部裁定，结论如下。**2.0 一律照此执行，不再讨论。**

### 8.1 `core/tabs.js` → **不扩**成通用槽位系统（2.x 均不做）

`tabs.js` 只管 tab 类型（1256 行已够用）。侧栏、状态栏、设置页等界面插入点
各写各的，不统一。通用槽位是 DSH 的形态，**当前 2.x 不做**（真要做另行立项评估）。

**理由**：用户定调「2.0 只做简单的」。档 1 插件能给 tab + action 已够用；
把 1256 行的 `tabs.js` 抽成 `slots.js` 是翻倍体量换「未来可能用得上」，不值。

### 8.2 `api/data_dir`（5 个路由）→ **归 `res` 域**

```
/api/data_dir           (GET，概览)
/api/data_dir/clean     (POST，清理)
/api/data_dir/usage     (GET，占用)
/api/data_dir/check     (POST，校验)
/api/data_dir/migrate   (POST，迁移)
```

**理由**：`src/res/data_hygiene.py` 原本就在 res 域，且已实现 `data_dir_total()`
占用统计与缓存失效——这套「数据目录资源管理」是同一件事，路由与实现不该分家。
放到 core 会让「core 不得依赖业务域」破例；放到 sys 会与 `data_hygiene` 拆成两处。

**迁移动作（2.0 阶段 B）**：把 5 个 `@app.route` 搬进 `src/res/` 的一个蓝图
（如 `src/res/data_dir_bp.py`），`res/plugin.py` 的 `blueprints` 加上它。
`data_hygiene` 已在 `res/plugin.py` 的 `EXPORTS` 里，无需再动。

### 8.3 `api/cmd_lib`（2 个路由）→ **归 `term` 域**

```
/api/cmd_lib   (GET，读命令库)
/api/cmd_lib   (POST，写命令库)
```

**理由**：命令库是终端功能。`cmdlib.json` 放数据目录不影响归属——业务归属看
「谁用」，数据位置看 `st.DATA_DIR` 常量，两件事不冲突。

**迁移动作（2.0 阶段 B）**：搬进 `src/term/` 的蓝图，`term/plugin.py` 的
`blueprints` 加上它。

### 8.4 档 1 插件 → **不上 guard 沙箱**（2.1 起也不上）

插件用普通 `import()` 加载，`activate(ctx)` 拿的是普通对象（`registerAction` /
`registerTabKind` / `shell` / `api`）。插件作者能碰任何东西——**这是明说的，
不是假装不存在**。

**理由**：DSH 自己的 `guard.ts` 头注释就写着 *"This is API discipline, not a
security boundary: a dynamic package's code is as trusted as the host process
that accepted its definition."* 同一进程内的 JS 无法真正沙箱化；上一套白名单
只防手滑，不防恶意。我们的插件是内部同事写的，写文档说清楚比上假防线有用。

### 8.5 后端动态发现 `src/ext/` → **不做**

后端插件清单保持 `src/core/registry.py` 的 `KNOWN_PLUGINS` 硬清单，
`test_plugin_contract.py` 继续钉「清单与实际发现必须一致」。

**理由**：内部工具场景下硬清单是优点——可审计、可自检、打错字立刻报错。
动态扫目录会让「少了一个插件」变成静默事故，正是 DSH 那条
「optional failure 只记 warning」的反面。真正的第三方后端插件（进程内跑
任意 Python）风险远高于收益，**不在 2.x 范围内**。

---

## 八·补、2.0 明确不做的事（防跑偏）

以下是 DSH 有、但**2.0 一律不做**的清单，写在文档里是为了将来有人提「顺手加一下」时能直接否掉：

| 不做 | 为什么 |
|---|---|
| fiber 式热重载（`fiber.update()` / HMR） | 开发体验，不是即插即用；我们重启工具只要几秒 |
| 五态槽位（`single/list/keyed/chain/hoc`） | 原生 DOM 用不上 React 那套；见 8.1 |
| patch YAML 四层叠（bundle / profile / home / `--patch`） | 内部工具两层够（默认 + 用户配置） |
| `isolate()` 服务作用域 | 没有多 realm 需求；YAGNI |
| 动态包 `evaluate()` 求值 + 沙箱 | 见 8.4 |
| 进程级插件隔离（DSH 的「档 3」） | DSH 自己也没做 |
| 后端插件热插拔（运行中装卸） | 2.0 只要求「**重启后**删掉一个域照常跑」 |

---

## 九、调研方法与可复现性

### 9.1 已获取的材料（本地）

```
D:\AI\FrontendHarness\
├── deepseek-harness\          # 仓库克隆（depth 50，46M，仍在进行/可能不完整）
└── _research\
    ├── package\src\           # @deepseek-ai/cordis 4.1.0 完整源码（9 文件 2811 行）
    ├── loader\package\src\    # cordis-plugin-loader 1.1.0（438 行）
    ├── appboot\package\src\   # dsh-app-boot 0.2.2-rc.5（3084 行）
    ├── dsh\package\src\       # dsh CLI 0.2.2-rc.5（1065 行）
    ├── webapp\package\        # dsh-web-app（含 cordis.patch.yml + presets/）
    ├── runner\package\src\    # dsh-cordis-client-runner（浏览器半加载器）
    ├── renderer\package\src\  # dsh-client-ui-renderer（SlotRegistry）
    └── slots\package\src\     # dsh-client-ui-slots（槽位核心）
```

> 注：仓库克隆在本会话中多次超时（`.git` 已达 47M）。**上面的分析全部基于 npm tarball 解出的源码**，不依赖仓库克隆——每个包都是独立可读的。仓库克隆只用于看 monorepo 的目录组织，不影响本文结论。

### 9.2 引用的原文位置

| 结论 | 文件:行 |
|---|---|
| Context 是 Proxy | `_research/package/src/context.ts:74` |
| 六态生命周期 | `_research/package/src/fiber.ts:140-155` |
| `inject` 归一化 | `_research/package/src/registry.ts:71-89` |
| guard 白名单 | `_research/runner/package/src/client/guard.ts:24-30` |
| "not a security boundary" | `_research/runner/package/src/client/guard.ts:15` |
| 槽位五种类型 | `_research/slots/package/src/index.ts:101` |
| root 槽警告 | `_research/renderer/package/src/client/registry.ts:43-52` |
| patch 整体替换 | `_research/webapp/package/cordis.patch.yml:4` |
| `!!js` 条件禁用 | `_research/webapp/package/presets/standard.patch.yml:24-30` |
| required vs optional | `_research/appboot/package/src/index.ts:966` |
| profile boot 流程 | `_research/dsh/package/src/profile-boot.ts:1-10` |

### 9.3 复核方式

想验证本文任何一条结论，直接读上表对应的源码——都已解压在本地，不需要网络。

---

## 十、一句话总结

**DSH 的即插即用 = 服务容器（cordis）+ 声明式插件树（Loader/patch）+ 渲染槽位（SlotRegistry）。我们的积木 1.0 = 目录清晰 + 声明式蓝图挂载 + 静态依赖检查。**

**2.x 路线（2026-12-03 用户定调：整个 2.x 系列就是追赶 DSH 的过程）**：

- **1.x**（后端已完成，前端在做）：目录与声明。不追求任何运行时能力。
- **2.0**（本文档的执行目标，只做简单的）：拿到两件事——① 后端**重启后**能物理删掉任意非底座域目录、其余照常跑；② 前端 42 处 `typeof window.X` 全部收口到 `core/shell.js`。为此需要三样机制：能力表（`provide/lookup`）、`server.py` 拆空、required/optional 分级。
- **2.1**：档 1 前端插件加载器、`/plugins/` 路由、单入口 + 名录驱动加载。
- **2.2+**：插件守卫（若届时认为需要）、端到端示例、以及第四/六节里其余「值得照搬」的项，按需推进。
- **明确不做**（任意 2.x）：见八·补的否定清单。

**2.0 最该先做的一件事：阶段 A1——写 `src/core/capability.py`（百来行）。** 没有它，后面全是白搬。
