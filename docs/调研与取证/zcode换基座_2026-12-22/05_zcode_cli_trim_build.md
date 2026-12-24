# 05 · ZCode CLI：源码结构、可裁剪性、构建链与二开成本

> 对象：源码 `D:\AI_PROJECT\zcode`（HEAD `82a618d4 chore: sync ZCode source v4.2.0`，根 `package.json` version 4.2.0）；已装桌面版 `D:\AI\Zcode`（`@zcode/desktop` 4.2.1）。
> 方法：全程只读。数字均由 `find / wc / grep` 与 node 单行脚本（stdin 喂入、不落盘）实测；行数一律排除 `node_modules`、`dist`、`.turbo`。「源码」= 非测试 `.ts`；「测试」= `*.test.ts|*.spec.ts` 或位于 `tests/|test/|__tests__/e2e/testing`。
> 未做：未装依赖、未构建、未跑测试、未启动 CLI（启动会写 `~/.zcode`，在 C 盘）。凡标「估算」「推断」的是判断，不是实测。下文路径省略前缀 `apps/zcode-cli/` 时即相对该目录。

## 0. 结论速览

1. 规模：`apps/zcode-cli/packages` 33 个目录（32 个 `package.json`），TS 共 87.4 万行，其中非测试源码 1745 文件 / 36.7 万行、测试 1136 文件 / 约 49.3 万行。另需带上根仓库 6 个包（约 8.1 万行源码），其中 `@zcode/shared` 一个就 7.0 万行。
2. 分层在包边界上是干净的：`contracts <- core / adapters <- bootstrap <- cli`；TUI 是 esbuild 外置项 + 惰性 `import()`；17 个插件是独立包。这三块「可去」的部分接缝清楚。
3. 难拆的是三条横切线：动态工作流（dynamic-workflow，连带把 TypeScript 编译器 5.9.3 内联进运行时 bundle）、ZCode 协议 v1/v4（占 bootstrap 源码 57%）、根 `@zcode/shared` 大杂烩。`zcode-cli` 整棵树在它自己的架构治理里登记为 `managed: false`。
4. 构建：逐包 `tsc` 出 ESM `dist`，再由一步 esbuild 打成单个 CJS `dist/zcode.cjs`（`target: node22`）。外置 4 项：`@zcode/tui`、`playwright-core`、`koffi`、`@napi-rs/keyring`。必须用根 workspace 构建，CLI 子 workspace 不能独立构建。源码仓库是干净树，没有任何 `node_modules` 与 `dist`。
5. Node 24.14.0 是工具链的精确锁定（`engines`、`.nvmrc`、`mise.toml`、SEA 注入要求同版本），源码里没有运行期版本断言；产物声明目标是 node22，仓库自己记录远端用独立 Node 22.16.0 跑同一份 `zcode.cjs`。硬下限来自 `node:sqlite`。
6. 桌面版 `resources/glm/zcode.cjs`（16,198,741 字节）就是本 CLI 的 `--desktop-agent` 压缩产物，内嵌版本串 `4.2.0`、zcode-cli `0.18.4`，18 个插件版本号与源码逐一吻合；桌面版不带 TUI。
7. 许可：Apache-2.0，无硬著佐权依赖（命中著佐权字样的 4 个包都是双许可且带宽松选项）。改名不受许可阻拦（第 6 条不授予商标权，仓库也没有单独的商标政策），但命名足迹很重：119 个 `ZCODE_*` 环境变量、1864 处 `@zcode/` 包引用、104 处 `.zcode` 目录字面量。
8. 推荐：以路线 (i) 的「浅裁剪」为主线，用路线 (ii) 的黑盒方式做第 0 步验证；不建议把 (ii) 说成「逐步替换内部模块」，因为运行时是单文件压缩 bundle，内部没有接缝。

## 1. 包结构与职责

### 1.1 apps/zcode-cli/packages/*（33 目录 / 32 个 package.json）

| 包 | 职责 | 源码 文件/行 | 测试 文件/行 |
|---|---|---|---|
| `@zcode/contracts` | 契约层：port、event、error、capability；只依赖 `@zcode/shared` | 124 / 24,592 | 44 / 7,417 |
| `@zcode/core` | 业务状态机：agent loop、runtime、tool、permission、hooks、mcp、compact、context、subagent、memory、skills、workflow | 625 / 123,209 | 370 / 183,482 |
| `@zcode/adapters` | 外部 I/O 实现，24 个子域：storage（`node:sqlite`）、fs、exec、model、mcp、plugins、config、auth、http、logging 等 | 256 / 64,706 | 240 / 93,640 |
| `@zcode/bootstrap` | 组合根：`app/`（113 文件 27,642 行，`create-app.ts` 1715 行）+ `zcode-protocol/`（87 文件 22,154 行）+ `zcode-protocol-v4/`（69 文件 27,835 行） | 345 / 86,679 | 319 / 150,850 |
| `@zcode/cli` | 入口与命令路由；headless `--prompt` 与 stream-json 在 `prompt-command.ts`；含 15 个 `tui-*.ts`（1,553 行）与 `command-center/`（25 文件 2,791 行） | 86 / 11,246 | 31 / 15,006 |
| `@zcode/tui` | 终端界面；依赖 `@mbears/opentui-core/react`、react 19、shiki、web-tree-sitter、ws | 91 / 13,851 | 30 / 6,876 |
| `@zcode/dynamic-workflow` | 工作流脚本的编译与静态分析；**运行时依赖 `typescript ^5.9.0`** | 112 / 23,877 | 361 / 22,068 |
| `@zcode/dynamic-workflow-runtime` | 工作流脚本的世界读取 / `world.run` 执行面 | 6 / 1,749 | 21 / 3,979 |
| `@zcode/i18n` | 文案（只依赖 contracts） | 5 / 1,161 | 1 / 61 |
| `@zcode/telemetry` | OpenTelemetry OTLP 导出 | 12 / 3,902 | 9 / 1,914 |
| `@zcode/shared-types` | CLI 侧公共类型 | 1 / 57 | 0 |
| `debug` | 独立调试面板（hono + react + vis-timeline），无任何 CLI 引用 | 12 / 4,781 | 4 / 1,036 |
| `@zcode/swift-bridge` | iOS 桥接 | 1 / 20 | 0 |
| `@zcode/node-repl-host` | Browser Use / Computer Use 共用的 node_repl 宿主（MCP） | 13 / 1,969 | 10 / 2,419 |
| `@zcode/office-runtime` | 文档 / PDF / PPT / 表格查看面板 server，构建进各 office 插件 `dist` | 55 / 9,308 | 15 / 900 |
| `@zcode/android-emulator-plugin` | 插件，带 MCP server | 16 / 2,390 | 2 / 475 |
| `@zcode/ios-simulator-plugin` | 插件，带 MCP server | 11 / 1,408 | 1 / 276 |
| `@zcode/design-plugin` | 设计技能与资源 | 2 / 1,212 | 5 / 1,511 |
| `@zcode/zcode-site-plugin` | 发布到 ZCode Sites，带 MCP server | 18 / 4,286 | 6 / 816 |
| `@zcode/browser-use-plugin` | 浏览器自动化 runtime（构建产物 `scripts/browser-client.mjs`） | 1 / 17 | 3 / 380 |
| `@zcode/superpowers-plugin` | 技能包 | 1 / 158 | 0 |
| 纯资源型 12 个目录 | `bundled-skills`（无 package.json）、`documents-`、`pdf-`、`presentations-`、`spreadsheets-`、`image-search-`、`plugin-creator-`、`skill-creator-`、`restore-legacy-sessions-`、`visualize-`、`zcode-cua-`（`.mjs` 脚本）、`zcode-guide-plugin` | 0 | 0 |

说明：任务清单里的 `shared` 不在 `apps/zcode-cli/packages` 下，而是根仓库的 `packages/shared`。`apps/zcode-cli/tools/` 另有 3 个工具包：`@zcode/prompt-trajectory`、`@zcode/provider-regression`、`@zcode/typescript`（只是共享 tsconfig）。

### 1.2 包间依赖（读各 package.json 的 `workspace:*` 依赖）

- `@zcode/cli` -> adapters、bootstrap、contracts、core、dynamic-workflow-runtime、i18n、provider-node、shared、shared-types、tui
- `@zcode/bootstrap` -> adapters、contracts、core、dynamic-workflow、dynamic-workflow-runtime、i18n、provider、provider-node、session-control、shared、telemetry
- `@zcode/core` -> contracts、dynamic-workflow、session-control、shared、shared-types、zcode-cua
- `@zcode/adapters` -> contracts、dynamic-workflow、model-option-map、provider、shared、zcode-cua
- `@zcode/contracts` -> shared；`@zcode/i18n` -> contracts；`@zcode/telemetry` -> contracts
- `@zcode/dynamic-workflow-runtime` -> dynamic-workflow；`@zcode/dynamic-workflow` -> 仅 `typescript`
- `@zcode/tui` -> contracts、i18n、shared
- `@zcode/node-repl-host` -> contracts、core、shared、zcode-cua；`@zcode/browser-use-plugin` -> contracts、core、node-repl-host、shared；`@zcode/zcode-cua-plugin` -> zcode-cua
- turbo 任务：`turbo.json:3-9` `build` 依赖 `^build`；`turbo.json:68-91` 给 `@zcode/cli#build` 单列了指向根 `packages/shared|provider|model-option-map` 与 `config/provider` 的输入。

### 1.3 zcode-cli 依赖的根仓库包

| 根包 | 源码 文件/行 | 被 CLI 侧谁依赖 |
|---|---|---|
| `@zcode/shared` | 409 / 69,983（35 个 exports） | 几乎全部；`zcode-protocol-v4/` 一项 71 文件 13,103 行 |
| `@zcode/provider` | 23 / 4,886 | adapters、bootstrap、provider-node |
| `@zcode/provider-node` | 17 / 2,101 | cli、bootstrap |
| `@zcode/session-control` | 16 / 2,416 | core、bootstrap、shared |
| `@zcode/model-option-map` | 8 / 867 | adapters、provider、shared |
| `@zcode/zcode-cua` | 14 / 640 | core、adapters |

`@zcode/rpc`、`@zcode/ui`、`services`、`client`、`server`、`desktop` 只属于桌面 / Web，CLI 闭包不依赖。

### 1.4 与文档不一致处

- 架构文档写「core 只依赖 contracts」「core 不依赖文件系统、`process.env`」（`docs/design/v2/architecture.md:127-135`）。实测 core/src 引用：`@zcode/contracts` 438 次、`@zcode/shared` 67、`@zcode/zcode-cua` 8、`@zcode/dynamic-workflow` 8（其中 5 个文件是值导入）、`@zcode/session-control` 3；`node:fs` 16 个文件、`process.env` 3 个文件；`node:child_process` 0。
- `architecture-policy.yaml:187-189` 把 `id: zcode-cli`、`roots: [apps/zcode-cli]` 登记为 `managed: false`；全局的 800 行上限、禁环、禁深层导入配合 `managedOnly: true`（`:2102-2107`）不管这棵树，只有 8 个小模块单独纳管。

## 2. 最小可裁剪集合

### 2.1 core/src 内部（各目录直接计 `.ts`，合计 624 文件 / 123,455 行；与 1.1 的非测试口径 123,209 行相差 0.2%，差在极少数与源码同目录的测试文件）

| 目录 | 文件 / 行 | 职责 |
|---|---|---|
| `runtime/` | 216 / 49,868 | `AgentRuntime` 本体与全部方法。`methods/` 109 / 31,578，`helpers/` 63 / 10,748，`session-fork-commit/` 6 / 1,067，`context-composition/` 6 / 812，`off-peak/` 4 / 718，其余小 |
| `tool/` | 236 / 41,633 | `handlers/` 144 / 27,754，`executor/` 39 / 8,317，`search/` 9 / 1,194，顶层 `types.ts` 689 行 |
| `subagent/` | 24 / 5,699 | 子代理；`runner.ts` 单文件 3,380 行 |
| `workflow/` | 31 / 5,251 | 专家工作流 |
| `agent/` | 14 / 3,280 | 消息历史等 |
| `hooks/` | 19 / 3,044 | 生命周期 hook |
| `browser-client/` | 7 / 3,119 | 浏览器 facade |
| `memory/` | 14 / 1,706 | 项目记忆、提取 |
| `mcp/` | 8 / 1,542 | MCP 客户端 |
| `runtime-task/` | 6 / 1,396 | 后台任务与通知 |
| `permission/` | 6 / 1,168 | `PermissionService`、broker |
| `repl/` | 5 / 953 | node REPL 会话 |
| `compact/` | 6 / 919 | 压缩 |
| `system-reminder/` | 3 / 540 | 提醒注入 |
| `plugin-reference/` | 4 / 497 | `@` 插件引用 |
| `errors/`、`context/`、`skills/`、`telemetry/`、`model/`、`embedded-search/`、`session-context/` | 合计 27 / 2,527 | 其中 `context/` 16 / 1,660，其余都是小文件 |
| 顶层散文件 | 4 / 313 | `index.ts` 233 行、`runtime.ts` 45 行、`environment.ts`、`output.ts` |

`tool/handlers` 按文件名粗分（有重叠）：bash 39 文件 / 7,774 行；read / edit / write / patch 33 / 7,844；workflow / dwf / hole 41 / 7,388；plan / todo / ask / escalate 9 / 1,850；webfetch 14 / 1,759；agent / subagent / task 5 / 1,286；cron 与 off-peak 2 / 760；node-repl / browser 2 / 455。`builtInTools` 数组（`tool/handlers/index.ts:89` 起）登记 47 个工具条目，其中 10 个是工作流工具。

### 2.2 core/src 顶层目录间的 import（按 import 语句计）

- `runtime` -> agent 71、tool 66、subagent 30、runtime-task 21、context 20、memory 18、mcp 12、system-reminder 8、compact 7、hooks 5……出度合计 274
- `tool` -> permission 12、runtime-task 11、mcp 7、runtime 4、hooks 3、memory 3……
- `subagent` -> runtime-task 8、context 8、mcp 3、runtime 2、agent 2、memory 2
- `memory` -> tool 9、agent 3、runtime 3、model 2；`agent` -> tool 6、context 5、system-reminder 3、skills 2、runtime 1
- 被引用最多：tool 106、agent 82、runtime-task 41、context 36、subagent 32、memory 27、runtime 24。

环：`runtime <-> tool`（66 / 4）、`runtime <-> agent`（71 / 1）、`runtime <-> memory`（18 / 3）、`runtime <-> subagent`（30 / 2）。即运行时、工具、子代理、记忆四块互相引用，不能按目录整块摘除。

### 2.3 去掉 TUI 与多余插件后的「纯 Agent 运行时 + stream-json」

已有的证据是桌面版：它跑的就是去掉 TUI 的 `--desktop-agent` 产物（`packages/desktop/electron-builder.config.js:963-968`）。

**可去（接缝干净）**

- `@zcode/tui` 整包：esbuild 外置项（`cli/scripts/build.mjs:15-20`），CLI 经 `tui-runtime-loader.ts:36-46` 惰性 `import("@zcode/tui")`；只有 `cli/src` 的 15 个 `tui-*.ts`（1,553 行）与 `run.ts:716-730` 的 `tui` 分支引用它。
- 17 个插件目录 + `bundled-skills`：独立包，由 `bootstrap/src/app/official-plugin-definitions.ts`（572 行）、`bundled-plugins.ts`（921 行）、`bundled-skills.ts`（225 行）登记种子；桌面版靠 `glm/packages/*` 携带。
- `node-repl-host`、`office-runtime`、`browser-use-plugin`、`zcode-cua-plugin`：只服务上述插件。
- `debug`（无引用）、`swift-bridge`、`superpowers-plugin`。
- 以上合计约 4.1 万行源码，连带甩掉 opentui / react / shiki / web-tree-sitter / playwright 等依赖。

**必需**

- `cli` 的非 TUI 部分、`bootstrap` 的 `app/` 装配、`core` 的 agent / runtime / tool（bash、read、edit、write、glob、grep、webfetch、agent、task、todo、ask、skill）/ permission / hooks / mcp / compact / context / subagent / system-reminder、`adapters` 全部基础域、`contracts`、`i18n`、`shared-types`，以及 1.3 节的 6 个根包。
- headless 链路：`run.ts:635-653` `runPrompt` -> `prompt-command.ts:192` 懒加载 `@zcode/bootstrap` -> `createZCodeApp` -> `app.submitPrompt`（`prompt-command.ts:337`）；事件经 `mapSessionEvent`（`bootstrap/src/index.ts:75-76` 注明「与协议 server 同一事件形状」）写成 NDJSON，末行 `type: "result"`（`prompt-command.ts:393-416`）。

**可留可去（体积大、耦合深）**

- 动态工作流全线：`dynamic-workflow` + runtime 2.6 万行；按文件名统计 core 61 文件 11,555 行（占 9.4%）、bootstrap 77 文件 17,624 行（20.2%）、adapters 11 文件 2,894 行（4.5%）；`subagent/runner.ts`、`runtime/methods` 的 workflow 方法、`dwf_*` 存储表与迁移都在其上。
- ZCode 协议 v1 / v4：只服务 `app-server` / `agent-server`（`run.ts:682-690`），共 5.0 万行；但 stream-json 复用其中的 `session-mapper.ts`（1,559 行），不能整目录删。
- `telemetry`：默认关闭，见 3.6。

### 2.4 裁剪风险

1. 工作流线是横切的：`AgentRuntime` 的方法、47 个内置工具里的 10 个、子代理 runner、SQLite 表与迁移都挂着它。按文件名统计合计约 5.8 万行。现实做法是「保留但不注册」，而不是物理删除。
2. TypeScript 编译器随 `dynamic-workflow` 进包：core 有 5 个文件值导入 `@zcode/dynamic-workflow`（如 `tool/handlers/fill-workflow-hole-splice.ts:11`、`workflow-script-analysis.ts:13`），桌面版 `zcode.cjs` 里实测含 `version = "5.9.3"` 与 `getPreEmitDiagnostics` 等编译器符号。不拆工作流就甩不掉这份体积。
3. `@zcode/shared` 是桌面与 CLI 共用的大杂烩（顶层散文件 182 个 / 34,789 行），bootstrap 引用它 132 次、`@zcode/shared/zcode-protocol-v4` 92 次。深裁必然动到根包。
4. SQLite schema 与桌面版共用：`shared/src/sqlite-migrations` 有 10 个文件，迁移以 `appVersion` 标注（桌面版 bundle 内可见 `appVersion:"0.18.4"` 的 `0028_dwf_run_quota_resume`）。裁表必须保留迁移链，否则读不了既有会话库。
5. 大文件多：非测试源码 1745 个里超过 800 行的 51 个、超过 1500 行的 16 个；最大的是 `bootstrap/src/zcode-protocol-v4/product-projection.ts` 7,197 行、`zcode-protocol/server-operations.ts` 4,551 行、`v4-gateway.ts` 4,001 行、`core/src/subagent/runner.ts` 3,380 行、`adapters/src/mcp/index.ts` 3,023 行。改动面容易落到这些文件上。
6. 上游节奏快：本地仓库的提交就是整包同步（v3.14.3 于 2026-09-23，到 12 月的 v4.2.0；`README.md:28-31`）。fork 后每次同步都是一次三方合并，改动越靠近 core 大文件越贵。

## 3. 构建与运行

### 3.1 构建链

- workspace：根 `pnpm-workspace.yaml:1-6` 包含 `apps/dev-docs`、`packages/*`、`apps/zcode-cli`、`apps/zcode-cli/packages/*`、`apps/zcode-cli/tools/*`。`.npmrc`：`node-linker=hoisted`、`registry=https://registry.npmjs.org`；`mise.toml:6` 只配了 `ELECTRON_MIRROR`。
- CLI 不能脱离根 workspace 构建：`build.mjs:5-7` 引用根 `packages/shared/package.json`、`scripts/builtin-provider-config.mjs`、`scripts/third-party-notices.mjs`；`docs/cli-ci-packaging.md:14-15` 明写「不能只使用 CLI 子 workspace 的 Turbo 图，否则会漏掉根 model-option-map」。`apps/zcode-cli/pnpm-lock.yaml`（227,924 字节，12 个 importer）是独立时期的旧锁，已不完整。
- 没有 tsup：各包 `build = tsc`（ESM `dist` + d.ts，`tsconfig.base.json` 为 `module: nodenext`），再由 `cli/scripts/build.mjs` 做一步 esbuild：`bundle: true`、`format: "cjs"`、`platform: "node"`、`target: "node22"`（`:179-214`），别名把 `@zcode/shared*`、`@zcode/core`、`@zcode/shared-types` 指到 dist（`:141-157`），带一个 zod 去重插件并断言包内只有一份 zod 4（`:63-117`），`legalComments: "none"`（`:201`）。
- 桌面 agent 的构建顺序在 `scripts/build-desktop-agent-cli.mjs:35-54`：shared-types -> contracts -> dynamic-workflow -> dynamic-workflow-runtime -> core -> adapters -> i18n -> telemetry -> bootstrap，再加 7 类插件 runtime（`:61-`），最后 `build:desktop-agent`（`:187`）；`:8` 把堆上限提到 8 GB。
- `--desktop-agent` 与普通构建的差别只有压缩（`build.mjs:129-139`：压缩且不留 sourcemap，`keepNames` 保留函数 / 类名）。
- 安装钩子：根 `package.json:28` `prepare` 会跑 `husky && pnpm build:cua`。

### 3.2 产物形态

- 单文件 `dist/zcode.cjs`，首行 shebang；伴随 `dist/provider/`（内置 provider 配置，`build.mjs:173-177`）、`dist/THIRD-PARTY-NOTICES.md`（`:222`）、非压缩构建另有 `zcode.cjs.map`。
- 外置 4 项必须在运行时可解析：`@zcode/tui`、`playwright-core`、`koffi`、`@napi-rs/keyring`（`build.mjs:15-20`）。后三者都是惰性加载并带降级：keyring 见 `packages/shared/src/credential-security/systemCredentialCipher.ts:257`，koffi 只在 Windows 给 MCP 子进程挂 Job Object（`adapters/src/mcp/windows-job-object.ts:30-35`）。桌面版 `glm` 下其实没有给 `zcode.cjs` 配 `node_modules`，`koffi.node` 只在 `packages/zcode-cua-plugin/node_modules` 里。
- 统一分发另有 `scripts/build-zcode.mjs`（把 `zcode.cjs`、provider、NOTICE 收进 `agent/` 再打 tar，`:160-193`）。

### 3.3 Node 24.14.0

| 证据 | 位置 |
|---|---|
| `engines.node` 精确等于 `24.14.0` | `apps/zcode-cli/package.json:55-57` |
| `.nvmrc`、`.node-version` = 24.14.0；根 `.nvmrc` = 24 | `apps/zcode-cli/`，根目录 |
| `mise.toml` node 24.14.0、pnpm 10.33.2 | `mise.toml:1-3` |
| 根 `engines` `>=24.0.0` | 根 `package.json:134-136` |
| CI 只校验大版本 >= 24 | `scripts/assert-node-version.mjs:5-9` |
| README 要求 | `README.md:35` |

- 源码里没有运行期的 Node 版本断言（`process.versions.node` 只在 `adapters/src/memory-diagnostics/index.ts:90` 做上报）。`.npmrc` 没设 `engine-strict`，pnpm 是否硬拦未实测。
- 产物目标却是 node22：`build.mjs:209-212` 的注释写明远端 SSH 复用已部署的独立 Node v22.16.0 跑同一份 `zcode.cjs`；`third-party/runtime/sources.json` 同时登记了 22.16.0 与 24.14.0 两份 Node 许可。
- 为什么钉死（推断）：SEA 注入要求 Node 二进制与执行构建脚本的 Node 同版本（`build-sea.mjs:308`；`docs/design/v2/sea-cross-target-packaging.md`「目标」一节），加上 `node:sqlite` 在各版本上的实验状态不同。真正的硬下限是 `node:sqlite`：adapters/storage 下 34 个非测试文件用到它。

### 3.4 SEA

- 设计文档在 `apps/zcode-cli/docs/design/v2/sea-cross-target-packaging.md`（任务给的根路径 `docs/design/v2/` 下只有 3 个条目，不是它）。定位是「可选的单文件分发路径」，默认形态仍是 Node CLI 包。
- 目标 6 个：darwin / linux / win 的 arm64 与 x64（`cli/scripts/sea-targets.mjs:3-10`）。
- 流程（`build-sea.mjs:144-209`、`:266-290`）：先收集 TUI 资产、官方插件、内置技能、运行时工具、Playwright、provider 配置写进 `sea-config`，`node --experimental-sea-config` 生成 blob；复制同版本 Node 二进制，找出 `NODE_SEA_FUSE_`，用 postject 注入；Windows 下先抹掉失效的 Authenticode 签名（`:218-231`）；本机目标跑 `--version` 冒烟（`:240-264`）。
- Node 二进制从 `https://nodejs.org/dist/v<版本>/` 下载并校验（`sea-targets.mjs:66-67`、`sea-node-download.mjs:90,121`），没有配镜像。
- 运行时把内嵌的 rg / ugrep 释放到 `ZCODE_STORAGE_DIR` 或 `~/.zcode/cache`（`cli/src/sea-runtime-tools.ts:68-104`，入口 `main.ts:66`）；TUI 资产释放到 `%LOCALAPPDATA%\zcode\Cache\sea-assets`（`tui-runtime-loader.ts:118-125`）。冒烟测试用系统临时目录（`build-sea.mjs:242`）。这三处都与「测试产物不落 C 盘」的纪律冲突，需要显式改 `ZCODE_STORAGE_DIR` 与 `TMP/TEMP`。
- 签名只到 macOS ad-hoc；Windows Authenticode、公证都是文档列明的非目标。

### 3.5 外部二进制与原生模块

| 项 | 事实 |
|---|---|
| ripgrep 14.1.1、ugrep 7.8.4、bfs 4.1.1 | 版本在 `scripts/native-search-tools-config.mjs:40-44`；Windows 只带 ugrep 与 ripgrep（`:114`）。可由 `ZCODE_RG_BINARY`、`ZCODE_UGREP_BINARY`、`ZCODE_BFS_BINARY` 覆盖（`packages/shared/src/runtime-tool-runtime.ts:23-37`）。上游从源码构建，源码取自 `codeload.github.com`（`:62-104`） |
| npm `ripgrep@0.3.1` | adapters 依赖，`adapters/src/fs/index.ts:98` 惰性加载 |
| node-runtime | 桌面版 `glm/node-runtime` 里只有 npm 12.2.0，没有 node 二进制；桌面用 Electron 自带 Node（`ELECTRON_RUN_AS_NODE`） |
| cua-helper | 桌面版 `resources/tools/cua-helper`（24.3 MB），服务 Computer Use；公开仓库的 `packages/zcode-cua` 在 NOTICE 里标为「不可用占位实现」 |
| `@napi-rs/keyring@2.1.2` | 系统凭据库，外置 |
| `koffi@2.15.6` | Windows Job Object，外置 |
| `playwright-core@1.59.1` | 仅 `--browser-use=headless` 时用，外置 |
| `packages/desktop/bundled-tools` | 仓库里不存在（`.gitignore:13`），SEA 与桌面打包都要求事先准备好 |

### 3.6 仓库现状

`node_modules`、`apps/zcode-cli/node_modules`、各包 `dist`、`packages/shared/dist`、`packages/desktop/bundled-agents`、`.turbo` 全部不存在；全仓 `dist` 目录数 0、`node_modules` 目录数 0。要用只能自己构建，或取桌面版里那份产物。

遥测：没有 `OTEL_EXPORTER_OTLP_*_ENDPOINT` 时不加载 OTel SDK（`telemetry/src/bootstrap.ts:75-78`、`:124-126`）。

### 3.7 Windows 上运行

- shell：用户配置 -> 自动发现 Git Bash（注册表安装根与默认目录）-> 回落 `%ComSpec%` 的 cmd.exe（`adapters/src/exec/bash-shell-provider.ts:169-244`）。Git Bash 不是硬要求，但缺了它模型看到的方言就变成 cmd。
- 运行时：Node（官方 24.14.0；仓库记录 22.16.0 也能跑）或 Electron 的 Node。外置原生模块若要用需随包放在可解析的 `node_modules`。
- 数据目录：默认 `~/.zcode`，可用 `ZCODE_DATA_BASE_DIR`（`adapters/src/config/config-factory.ts:603-609`）与 `ZCODE_STORAGE_DIR` 改走。
- 构建期：Node 24.14.0、pnpm 10.33.2、`tar`（`build-zcode.mjs:229`）；原生搜索工具在 Windows 另有一套脚本（`scripts/native-search-tools-windows*.mjs`）。

## 4. 桌面版对照（D:\AI\Zcode）

- 版本：`app.asar` 内 `package.json` 为 `@zcode/desktop` 4.2.1（只读解析 asar 头部取得，未解包）。`zcode.cjs` 内 `4.2.0` 出现 4 次（即 `__CLI_VERSION__` 的替换值，对应源码根版本 4.2.0），`0.18.4` 出现 4 次（对应 `apps/zcode-cli/package.json` 的 zcode-cli 版本，其中一处是 SQL 迁移的 `appVersion`）。即桌面壳比 agent 源码快照多一个补丁号，agent 基本同源。
- `resources/glm/`：`.node-bundle-meta.json` 写明 `runtime: electron-node`、`entry: zcode.cjs`、`platform: win32-x64`、`source: apps/zcode-cli/packages/cli/dist/zcode.cjs`；`zcode.cjs` 16,198,741 字节 / 16,000 行，标识符已压缩、函数类名保留（`AgentRuntime` 5 次、`createZCodeApp` 6 次）；`node-runtime/npm`；`packages/` 19 个目录。整个 `glm` 142,459 KB。
- `zcode.cjs` 确实是 CLI + bootstrap + core + adapters 的整包：内含 TypeScript 编译器符号、`marked`、`zod`、AI SDK、OpenTelemetry；`import("@zcode/tui")` 只作为外置字符串出现 1 次，而 `glm/packages` 里没有 `tui`，所以桌面从不走 TUI 分支。
- `glm/packages` 版本与源码 `package.json` 逐一对上：android-emulator 0.1.3、browser-use 0.5.3、design 0.8.0、documents 0.2.10、image-search 0.1.1、ios-simulator 0.1.0、node-repl-host 0.7.2、pdf 0.2.11、plugin-creator 0.1.1、presentations 0.2.10、restore-legacy-sessions 0.1.0、skill-creator 0.1.0、spreadsheets 0.2.10、visualize 0.1.2、zcode-cua-plugin 0.6.6、zcode-guide 0.3.0、zcode-site 0.5.1。另有一个空的 `document-skills-plugin` 目录（源码里没有，日期为 9 月 19 日）。
- 体积大头：`node-repl-host` 25.2 MB（其中 `node_modules` 20.2 MB）、`zcode-cua-plugin` 22.0 MB、`browser-use-plugin` 20.4 MB、`pdf-plugin` 14.0 MB、`spreadsheets-plugin` 11.1 MB。`resources/tools`：cua-helper 24.3 MB、ripgrep 5.7 MB、ugrep 2.6 MB、runtime-host 344 KB（两个 exe）。
- `glm` 下的原生模块只有 4 个：3 份 `sharp-win32-x64.node`、1 份 `koffi.node`，都在插件自己的 `node_modules` 里。
- 结论：桌面版运行时就是这套 CLI 的打包产物，由 `packages/desktop/scripts/stage-agent-bundle.mjs:64-69` 暂存、`electron-builder.config.js:963-968` 收进安装包。

## 5. 许可与合规

- `LICENSE` 为 Apache-2.0，版权行 `Copyright 2026 Z.AI Co., Ltd`（`LICENSE:190`）。再分发义务在第 4 条（`LICENSE:90-120`）：附许可副本、保留原有声明、标明修改过的文件（4b）、随附 NOTICE 文件（4d）。构建链已把这件事半自动化：`build.mjs:221-222` 在 `dist` 旁生成 THIRD-PARTY-NOTICES。
- `NOTICE.md` 73 行、四节：AI 输出与执行风险、上传接口与对外请求、本地数据与凭据、第三方许可。它是一份产品行为披露，裁剪版的行为（权限默认值、外联）变了就得同步改，不能原样带走。其中写明「官方 Coding Plan 的两个 Anthropic 兼容端点命中即自动改发 ZCode 网关」且不逐次确认，这是裁剪版必须处理的对外行为。
- `THIRD-PARTY-NOTICES.md` 76,948 行，是「各发行形态的保守并集」；npm 条目 1200 个：MIT 978、ISC 80、Apache-2.0 61、BSD-3 38、BSD-2 18、BlueOak 7。命中著佐权字样的只有 4 个，全是双许可且带宽松选项：dompurify（MPL-2.0 OR Apache-2.0）、elkjs（EPL-2.0 OR GPL-3.0+）、jszip（MIT OR GPL-3.0+）、node-forge（BSD-3 OR GPL-2.0）。
- 需要一并承接的东西：被修改的 npm 包以补丁形式存在（根 `package.json:145-156`），其中与 CLI 相关的是 `@ai-sdk/anthropic@3.0.81`、`@ai-sdk/openai-compatible@2.0.60`、`chokidar@4.0.3`；复制进来的组件标注「原始导入版本未记录」，如 Fig 自动补全登记表（MIT，已生成进 `core/src/tool/handlers/generated/bash-command-registry.ts`）。
- 商标：Apache-2.0 第 6 条（`LICENSE:139-142`）不授予商标权；仓库里没有单独的商标政策（README、NOTICE 均无「商标 / trademark」字样）。所以裁剪版改成自己的名字不受许可阻拦；「ZCode」「GLM」是否为注册商标无法从仓库判断，需另行确认。
- 改名的实际成本在命名足迹（非测试源码）：119 个不同的 `ZCODE_*` 环境变量、1864 处 `@zcode/` 包名引用、104 处 `.zcode` 目录字面量、820 行含 `ZCode` 标识或文案、13 个文件名，以及 `zcode-protocol`、`zcode-protocol-v4`、`.zcode-plugin` 等目录名。对外还有 `zcode://` 协议、`~/.zcode` 数据目录、进程名。环境变量前缀与数据目录改名会破坏与既有用户数据、官方插件的兼容，需要单独决策。

## 6. 代码质量与测试体系

**AGENTS.md 要点**

- 根 `AGENTS.md`（87 行）：先改 spec 再改代码；`pnpm typecheck` 与 `pnpm lint` 必须执行并如实报告；跨包只走公开入口、禁止循环依赖；App 业务单测已退役，只保留 CLI、CUA、E2E 与工程门禁测试；协议改动必须同步 `packages/shared/src/zcode-protocol/index.ts` 并带运行时校验。
- `apps/zcode-cli/AGENTS.md`（103 行）：spec 在 `docs/design/v2/`；改任何 tool 前必须先过 `tool/00-tool-change-chain.md`；单文件默认上限 800 行；`ZCODE_` 环境变量不得随意新增；跨平台（Windows / macOS / Linux）默认全支持；跨边界数据优先用可运行时校验的 schema；traceId 全链路；错误向上冒泡、底层不得 `process.exit`。

**文档完备度**

- `apps/zcode-cli/docs/design/v2/`：141 个 md、39,620 行。有总架构（`architecture.md`，分层、依赖方向、启动顺序、接口成熟度 L0-L3）、每个工具一份（`tool/` 23 个）、模型适配（`model/` 18 个）、主循环（`loop/` 13 个），以及 compact、rewind、memory、permission、hooks、mcp、skill、session 持久化、SEA 等专题。`usage/` 14 篇 777 行。
- 根 `docs/` 顶层 292 个 md，多为桌面与业务专题；根 `docs/design/v2/` 只有 3 个条目 148 行。CLI 的规范重心在子目录。

**测试**

| 维度 | 实测 |
|---|---|
| 测试文件 / 行 | 1136 个，约 49.3 万行；测试行数约为源码的 1.34 倍 |
| 各包测试 / 源码比 | bootstrap 1.74、core 1.49、adapters 1.45、cli 1.33、dynamic-workflow 0.92、tui 0.50、contracts 0.30 |
| 运行器 | core / adapters / bootstrap / contracts / telemetry / i18n / dynamic-workflow 用 vitest；cli 与 tui 用 `node --test` + tsx |
| 端到端目录 | `e2e/compact-microcompact`、`e2e/file-tools-atomic-write`、`e2e/memory` |

CLI 包 `test` 脚本点名 38 个文件：`cli.unit`、`argument-parsing/contract`、9 个 `tui-*`、`clipboard-text`、`clipboard-image`、`cwd-option`、`browser-state-option`、`dwf-command`、`dwf-child-command`、`headless-workflow`、`workflow-mode-option`、`headless-workflow-option`、`output-format-stream-json`、`skills-command`、`hooks-trust-command`、`internal-search`、`zcode-cua-plugin-host-authority`、`standalone-cua-credentials`、`provider-runtime-env`、`sea-runtime-tools`、`process-errors`、`memory-bench`、`plugins-command`、`plugin-host-entry`、`build`、`build-sea`、`sea-official-plugin-assets`、`sea-cua-runtime-assets`、`upload-sea-smb`、`process-name`。

**工程友好度判断**

- 加分：TypeScript `strict`，基座开 `noUncheckedIndexedAccess` 与 `verbatimModuleSyntax`；zod 4.6.5 精确锁定并在构建期断言唯一；包边界分层清楚；文档与测试密度都很高；注释大量写「为什么」，对接手者友好。
- 减分：`zcode-cli` 整树不受自家架构治理约束；4 组目录级循环依赖；51 个超 800 行的文件；注释里夹带大量修复经过与根因叙事，噪声不小；`docs/design/v2` 的「core 只依赖 contracts」与实测不符。

## 7. 两条路线对比与推荐

### 7.1 对比（工作量均为估算）

| 维度 | (i) fork `apps/zcode-cli` 整包裁剪 | (ii) 只用 CLI 产物 + Python 适配层 |
|---|---|---|
| 要带走的东西 | 36.7 万行 CLI 源码 + 8.1 万行根包 + 根 `scripts`、`config/provider`、`third-party`、`patches`；Node 24.14.0、pnpm 10.33.2 | 一份 `zcode.cjs` + 伴随 NOTICE + 一个 Node 运行时；Python 适配层 |
| 首次打通 | 浅裁剪约 2 到 4 人周：裁 workspace、删 TUI / 插件 / debug、改 `turbo.json` 与 SEA 资产、让保留包的类型检查与测试转绿、改名 | 约 1 到 2 人周：拉起进程、翻译 NDJSON、生命周期与退出码、环境隔离 |
| 能改什么 | 全部：prompt、权限语义、工具集、状态投影、协议 | 只有命令行与配置暴露的：`--mode`、`--disallowedTools`、`--resume`、`--cwd`、环境变量 |
| 体积 | 甩掉 TUI 与插件依赖；不拆工作流则 TypeScript 编译器仍在包里 | 固定 16.2 MB，其中大半与本工程无关 |
| 上游升级 | 每次都是三方合并，估计 2 到 5 天，改动越靠近 core 越贵 | 换文件即可，但事件形状与行为可能变，每次都要回归适配层 |
| 内部模块替换 | 天然支持 | 不成立：运行时是单文件压缩 bundle，没有内部接缝 |
| 许可合规 | 承接全部义务：许可、NOTICE 重写、第三方声明、修改标记 | 只需随分发物附许可、NOTICE、第三方声明（构建已生成） |
| 主要风险 | 同步成本长期存在；深裁工作流会动到 5.8 万行横切代码与存储迁移 | 协议不稳定（文档自己把 Tool、Transport 等列为「不能提前稳定」）；对外行为（网关改发、登录、插件市场）只能靠配置压制；自带 Node 运行时 |

### 7.2 推荐

推荐路线 (i)，但按三步走，并且第 0 步用路线 (ii) 的做法。

1. **第 0 步（黑盒验证）**：从源码自行构建一份未改动的 `zcode.cjs`，在隔离目录（`ZCODE_DATA_BASE_DIR`、`ZCODE_STORAGE_DIR` 指到 D 盘，不给 OTLP 端点）实跑 `-p … --output-format stream-json`，核对事件形状、`--resume`、`--mode`、退出码、Windows shell 选择。这一步同时产出 Python 适配层的输入契约。
2. **第 1 步（浅裁剪）**：只动接缝干净的部分——删 TUI、17 个插件、debug、swift-bridge、office-runtime、node-repl-host 及其种子登记，源码从 36.7 万行降到约 32 万行。构建链原样保留，只裁 workspace 成员并换国内镜像。
3. **第 2 步（按需深裁）**：工作流、协议 v1/v4、记忆等先「保留不注册」。只有当体积或攻击面成为硬需求时再拆，并把「动存储迁移」列为单独决策。

依据：

- 长期目标是「自己的 harness」，实质是改 prompt、权限、工具集与投影，这些在黑盒产物里都碰不到。
- (ii) 里「逐步替换内部模块」这句不成立；真要替换内部模块，迟早要回到源码，不如一开始就把 fork 定位为「构建用的薄 fork」。
- 浅裁剪风险低是有证据的：TUI 外置 + 惰性加载、插件独立包、桌面版已经在跑无 TUI 产物。
- 深裁风险高同样有证据：`runtime <-> tool <-> subagent <-> memory` 四组循环、工作流横跨三层与存储、`@zcode/shared` 与桌面共用。

### 7.3 无论走哪条线都要先落实的事

- 实跑验证（本次未做，见文首）。
- Node 运行时的分发方案：系统 Node（下限需实测）、自带 24.14.0、或 SEA；SEA 的 Windows 签名要自己补。
- 隔离：SEA 资产与构建冒烟默认写 `%LOCALAPPDATA%` 与系统临时目录，需改环境变量。
- `NOTICE.md` 按裁剪版实际行为重写；确认网关改发、登录、插件市场等对外行为在新形态下的去留。
- 搜索二进制可直接用环境变量指向工程已有的一份 ripgrep，省掉从源码构建 ugrep 的一整套工具链（需核实版本兼容）。

## 8. 未验证事项

- 未构建、未实跑，所以「裁剪后能编译通过」「bundle 能在 Node 22.16 上跑」「pnpm 是否因 `engines` 硬拦」都没有实测。
- 裁剪后的体积、TypeScript 编译器在 bundle 里的占比，需要构建后测量。
- 桌面版 `glm/packages` 不含 `superpowers-plugin`，它在源码里存在；是否经别的渠道分发未查。
- 外置的 keyring、koffi 在独立部署下缺失时的具体降级路径，只读到入口处的守卫，没有逐条跟到末尾。
