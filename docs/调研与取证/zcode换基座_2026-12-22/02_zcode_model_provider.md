# ZCode CLI 模型 / Provider 基座调研（02）

> 只读调研，未改任何源码、未构建、未跑测试。证据等级：【源码】= 读过源码行；【文档】= 仅设计/用法文档；
> 【推断】= 由源码语义推出、未在本仓库实锤。本检出**未安装 node_modules**，`@ai-sdk/*`、undici 等
> 依赖内部行为一律标【推断】。
>
> 路径别名（均相对 `D:\AI_PROJECT\zcode\`）：`cli/`=`apps/zcode-cli/packages/cli/src/`，
> `bootstrap/`=`apps/zcode-cli/packages/bootstrap/src/`，`core/`=`apps/zcode-cli/packages/core/src/`，
> `adapters/`=`apps/zcode-cli/packages/adapters/src/`，`contracts/`=`apps/zcode-cli/packages/contracts/src/`，
> `telemetry/`=`apps/zcode-cli/packages/telemetry/src/`，`provider/`=`packages/provider/src/`，
> `provider-node/`=`packages/provider-node/src/`，`shared/`=`packages/shared/src/`，
> `cli-docs/`=`apps/zcode-cli/docs/`，`内置配置`=`config/provider/zcode-builtin.json`（schemaVersion 1，revision 53）。
>
> 任务书里的三处路径在仓库里实际位于 `apps/zcode-cli/` 之下：压缩实现在
> `apps/zcode-cli/packages/core/src/compact/`，设计文档在 `apps/zcode-cli/docs/design/v2/{model,compact}/`，
> 用法文档在 `apps/zcode-cli/docs/usage/`。

---

## 1. 个人模型配置文件 schema 与协议实现

### 1.1 文件骨架【源码】

`provider-node/provider-config-file-codec.ts:18-30`，外层与 `config` 层都是 `.strict()`：

```text
{ schemaVersion: 1,                       # :12 只认 1；缺 schemaVersion 直接抛错 :45-47
  config: {
    providerOrder?: string[],             # 可选，非空串数组
    providerConfigRules: { providerRules: [...] },     # :73 → personalProviderConfigRulesSchema
    modelConfigRules: { providerModelRules: [...], manualProviderModelRules: [...] },  # :74-76
    defaultModelSelection?: ModelSelection,
  } }
```

- **没有 `options` 键**：`options.baseURL` 是旧格式（`cli-docs/usage/03-config.md:20`），现行 schema 顶层与
  `config` 层均 strict，多一个键整份文件解析失败。
- `providerRules` 里也不允许 `templateRules`（个人层只有 `providerRules`，`provider/rule-data-schema.ts:144-156`）。
- 写入形态（`:112-124`）：`providerConfigRules: { providerRules }`、`modelConfigRules: { providerModelRules, manualProviderModelRules }`。

### 1.2 provider 规则（个人层）【源码】

`provider/rule-data-schema.ts:108-123`：

```text
{ providerId, templateId?, providerName?, enabled?,
  config: {
    group?: "standard-personal" | null,          # 个人层只能取这一个值 :111
    logo?, visibility?: "visible" | "hidden",
    access?: { type: "api-key" | "zhipu-coding-plan-api-key", apiKey?, apiKeyManagementUrl? },  # provider-data-schema.ts:35-41
    api?: { type?, baseUrl?: string | null, headers?: Record<string,string> },                   # :83-85
    personalModelIds?: string[], modelOrder?: string[],
  } }
```

- 个人层**不允许** `builtinModelIds`（`:110` omit）；`providerId` 以 `account:` 开头不能声明 `access`（`:116-122`）。
- 个人 `api.baseUrl` 只要求是字符串（允许暂存编辑中的值，`provider-data-schema.ts:82-85`）；装配成 Registry 时按
  完整 schema 校验：`baseUrl` 非空且是合法 URL，`headers` 是字符串映射（`:69-75`）。**对协议、主机、端口没有限制**，
  `http://127.0.0.1:端口/xxx` 合法。
- `templateId` 可引用内置 37 个模板之一（继承 `logo/access/api/builtinModelIds`，`rule-data-schema.ts:96-102`）；
  自建中转端点不需要它。

### 1.3 `api.type` 支持的协议【源码】

`provider/config/provider-data-schema.ts:4-11`：`anthropic-messages`、`openai-chat-completions`、`openai-responses`、
`google-interactions`、`google-generative-ai`。与 SDK 的对应（`adapters/model/model-execution.ts:339-390, 436-443`）：

| api.type | SDK 工厂 | 鉴权头 | 备注 |
|---|---|---|---|
| `anthropic-messages` | `@ai-sdk/anthropic` `createAnthropic` | `x-api-key` + 额外 `Authorization: Bearer` | baseURL 自动补 `/v1` |
| `openai-responses` | `createOpenAI().responses` | SDK 默认 | |
| `openai-chat-completions` | `createOpenAICompatible` | SDK 默认 | `includeUsage: true`（`:368`） |
| `google-*` | `createGoogleGenerativeAI` | SDK 默认 `x-goog-api-key`（`:377`） | |

密钥不在 `api` 里，而在 `access.apiKey`；仅当 `access.type !== "zhipu-account"` 时下发给 SDK（`model-execution.ts:428-430`）。
文档明示密钥是明文、**不承诺 `${ENV}` 替换**（`cli-docs/usage/03-config.md:57`）。

### 1.4 `anthropic-messages` 实现细节【源码，SDK 内部除外】

- **URL 拼接**：`normalizeAnthropicBaseURL`（`model-execution.ts:537-561`）去掉尾部斜杠后，路径不以 `/v1` 结尾就
  **自动追加 `/v1`**；SDK 再追加 `/messages`（注释 `:551-552`）。
  例：`https://open.bigmodel.cn/api/anthropic` → `…/api/anthropic/v1/messages`；`http://127.0.0.1:9/scheme-x` →
  `http://127.0.0.1:9/scheme-x/v1/messages`；query 原样保留。
- **鉴权头**：SDK 用 `apiKey` 发 `x-api-key`【推断，SDK 默认】；ZCode 另外补 `Authorization: Bearer <apiKey>`
  （`model-execution.ts:514-527`）。`api.headers` 里显式写了 `Authorization` 则以显式值为准、不再补。
- **自定义 headers**：`api.headers` 原样并入（`:237-240`），但会剔除三个只归上下文所有的头
  `x-zcode-query-source / x-zcode-session-features / x-zcode-anomaly-guard`（`model-request-headers.ts:7-22`）。
  请求里还会带默认平台头 `X-Platform / X-Os-Category / X-Os-Version`（`bootstrap/runtime-platform-headers.ts:10-12`）、
  来源头 `HTTP-Referer: https://zcode.z.ai`（`shared/zcode-source-headers.ts:5`，装配于 `bootstrap/model-config.ts:33`）、
  追踪头 `x-zcode-trace-id / x-request-id / x-session-id`（`model-execution.ts:614-632`）。
- **请求体**：推理档位与输出上限不是写死的，由模型规则的 `optionSpecs.*.map`（受限 CEL 表达式）算成 JSON merge patch
  叠到请求体（`packages/model-option-map/src/option-maps.ts:19-34`、`types.ts:8-19`）。内置对 `anthropic-messages` 的默认映射
  （`内置配置` → `modelConfigRules.modelApiRules`，`modelMatch: ".*"`）：
  - `reasoningLevel == "disabled"` → `{"thinking":{"type":"disabled"}}`
  - 否则 → `{"thinking":{"type":"adaptive"},"output_config":{"effort": …}}`
  - `maxOutputTokens` → `{'max_tokens': maxOutputTokens}`
  **兼容性风险【推断】**：`thinking.type: "adaptive"` 与 `output_config.effort` 是较新的 Anthropic 字段，国内中转站未必支持；
  可在手动模型规则里覆盖 `optionSpecs.reasoningLevel.map`（见 3.3）。
- **流式**：主路径 `streamText`（`adapters/model/runner-stream.ts:367`），非流式回退 `generateText`
  （`runner-generate.ts:207`）；流空闲超时默认 600000ms（`contracts/config/index.ts:284`），每次重试加 30000ms
  （`adapters/model/stream-idle-timeout.ts:5, 7-25`）。
- **兼容层**：`createAnthropicCompatFetch` 只做请求体整理与响应流过滤/思考块重写
  （`adapters/model/anthropic-stream-compat.ts:11-16`）。对 `@ai-sdk/anthropic@3.0.81` 的补丁只加了 `video/*` 内容块
  （`patches/@ai-sdk__anthropic@3.0.81.patch`），**未改请求头**。
- **`anthropic-version` / `anthropic-beta`**：由 SDK 默认添加【推断】；本仓库只在 `tool-search.ts:21` 读取 `anthropic-beta`。

---

## 2. 一进程一方案

### 2.1 环境变量生效范围与优先级【源码】

CLI 入口 `cli/main.ts:80-89` 先算出两个路径再 `Object.assign(process.env, …)`（`--prepare-storage` 与存储迁移命令除外）：

`cli/provider-runtime-env.ts:58-76, 98-102`
```text
dataBaseDir        = 入口入参 ?? ZCODE_DATA_BASE_DIR ?? homedir()          # :60
个人配置文件        = ZCODE_PERSONAL_PROVIDER_CONFIG_FILE ?? <dataBaseDir>/.zcode/v2/provider_config.json   # :59,75-76
内置配置(打包文件)  = ZCODE_BUILTIN_PROVIDER_CONFIG_FILE ?? 入口旁 config/provider/zcode-builtin.json 或 SEA 资产   # :68-74,132-156
```

- 下层 `resolveNodeProviderRuntimePaths`（`provider-node/runtime-paths.ts:21-31`）要求两个变量**同时存在**，否则抛错；
  但 CLI 入口总会把两个都算好，所以**实际只设 `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` 一个即可**（`:61-66` 只给一个也走后续补全）。
- 生效入口：`--prompt`、`--target`、无命令（TUI）、`tui`、`app-server`、`agent-server`、`login`、`logout`（`:105-130`）。
- 个人文件在**进程启动时读一次**得到默认模型（`bootstrap/app/process-provider-registry-runtime.ts:155-159`），
  之后每 1000ms 轮询一次内容 revision，变了就刷新 Registry（`provider-node/personal-provider-config-repository.ts:52, 183-226`）。

各变量的真实管辖范围：

| 变量 | 读取处 | 管什么 | 不管什么 |
|---|---|---|---|
| `ZCODE_DATA_BASE_DIR` | `cli/provider-runtime-env.ts:60`；`adapters/config/config-factory.ts:603-610`；`adapters/auth/shared-credentials.ts:416`；`adapters/device/cli-device-mid.ts:58` | `<base>/.zcode/v2/` 下的 provider_config、credentials.json、内置配置运行态缓存、设备标识、受管 worktree 信任 | **不管** `~/.zcode/cli/config.json`、会话库、存储目录、`.env` 查找 |
| `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` | 同上 `:59`；`bootstrap/auth-login.ts:344` | 个人 provider/模型/默认选择文件 | 其余一切 |
| `ZCODE_STORAGE_DIR` | `adapters/config/env-config.adapter.ts:26-28` → `storage.dir` | 存储根（默认 `~/.zcode`，`contracts/config/index.ts:302`） | provider/凭据（CLI 里另有两处 SEA 运行时工具/剪贴板读取，`cli/sea-runtime-tools.ts:68`、`cli/clipboard-image.ts:33`） |
| `ZCODE_SESSION_DB_PATH` / `ZCODE_SESSION_DB` | `env-config.adapter.ts:29-32` → `storage.sessionDbPath` | 会话 SQLite（默认 `~/.zcode/cli/db/db.sqlite`，`contracts/config/index.ts:303`） | 其余一切 |
| `ZCODE_CREDENTIALS_FILE` | `adapters/auth/shared-credentials.ts:409-415` | 凭据文件路径（优先于数据基目录） | 只对账号型 provider 有意义 |
| `ZCODE_HTTP_PROXY` / `ZCODE_NO_PROXY` / `ZCODE_AGENT_CA_CERT` / `ZCODE_HTTP_TIMEOUT` | `env-config.adapter.ts:35-47` | 网络 | |
| `ZCODE_BASE_URL` / `ZCODE_ENDPOINT_ORIGIN` | `shared/zcodeEndpoint.ts:204-222` | **ZCode 产品服务端点**（默认 `https://zcode.z.ai`，`:3`）：内置配置下载、网关改写目标 | **不是模型 API 地址**（`cli-docs/usage/03-config.md:70` 同此） |

`~/.zcode/cli/config.json`（权限、网络、功能开关等运行配置）走 `homedir()` 字面量
（`adapters/config/file-config.adapter.ts:62-63, 78-84, 519-521`），**没有任何环境变量能改它的位置**。
运行配置合并优先级（`adapters/config/config-factory.ts:224-233`）：内置默认 < 用户文件 < 项目文件 < `ZCODE_*` 环境变量 < 入口覆盖。

`.env` 风险：CLI 会从工作目录向上找 `.env` 并载入，**已有环境变量不被覆盖**（`cli/env.ts:64-122`，`override: false` 在 `:101-106`）。
只要启动器显式设了变量就不受影响；没设的变量可能被工作目录链上的 `.env` 注入。

### 2.2 项目级配置能覆盖什么【源码】

- 文件名：`zcode.json` 与 `.zcode/config.json`，逐级父目录向上发现（`shared/workspace-hook-config.ts:185-186`）。
- 项目作用域 schema 只 `pick` 了 `mcp / hooks / skill / command`，再放开 `plugins.enabledPlugins|dirs` 与 `skills`，
  其余 `.strip()` 剔除（`adapters/config/schema.ts:319-326, 358`；注释 `:319-320`：「只开放扩展声明，在校验前剔除运行参数」）。
- 结论：**项目级不能覆盖**代理、CA、存储目录、功能开关，更没有模型 / provider 段（用户配置 schema 里也没有，
  `schema.ts:297-317`）。模型配置只认 `provider_config.json`。

### 2.3 CLI 参数里有没有模型/配置入口【源码，文档属实】

- `cli/arguments.ts:3-118` 用 `parseArgs({ strict: true })`，全部选项：
  `help json output-format no-color no-browser browser-use browser-executable browser-state no-browser-state prompt(-p)
  memory-bench attach cwd locale resume target target-replace continue(-c) force(-f) toolsearch-mode total-tokens-reminder
  agent-always-background force-mcs mode verbose version(-v) prepare-storage stdio surface workflow-mode all(-a) available
  keep-data scope(-s) sparse`，另有预提取的 `--disallowed-tools`（`:137-173`）。
- **没有** `--model`、`--settings`、`--provider`、`--reasoning`、`--config`。`strict: true`（`:117`）下传未知参数直接报错，
  不是文档保守（`cli-docs/usage/02-cli-reference.md:38` 与源码一致）。
- 模型只能经 `defaultModelSelection`（新会话）或会话内 `/model` 指定（见 3.5）。

### 2.4 文件被 ZCode 改写/降级的陷阱【源码】

`provider-node/personal-provider-config-repository.ts`：
- 文件内容与规范编码逐字节不等（`JSON.stringify` 比较，**键顺序敏感**，`:122`）→ 加文件锁 → **重写为规范形态**（`:139-143`）。
- 重写失败（目录只读等）→ `read()` 捕获 → 按内存空配置降级并保留原文件（`:168-173`）→ 结果是「没有可选模型」。
- 文件不存在 → 尝试从旧 `~/.zcode/cli/config.json` 的 `model/provider` 一次性导入
  （`process-provider-registry-runtime.ts:124-130`，默认路径 `bootstrap/app/legacy-cli-personal-provider-config-importer.ts:142`）。
- `/model`、`/effort` 成功后会把新的 `defaultModelSelection` 写回本文件（`cli/tui-prompt-handler.ts:301-307` →
  `provider-node/model-selection-config-repository.ts:22-31`）。

### 2.5 评估：能否可靠实现多方案并存

**可行，入口比 Claude CLI 的 `--settings` 更直接：每进程一个 `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE`。**

推荐每会话下发：
```text
ZCODE_PERSONAL_PROVIDER_CONFIG_FILE=<会话目录>/provider_config.json   # 规范形态、目录可写、原子写入、0600
ZCODE_DATA_BASE_DIR=<会话或工具级隔离目录>          # 隔离 credentials.json / 设备标识 / 内置配置缓存
ZCODE_SESSION_DB_PATH=<隔离目录>/db.sqlite          # 默认在 ~/.zcode 下
ZCODE_STORAGE_DIR=<隔离目录>/.zcode                 # 默认 ~/.zcode
```
文件示例（自建 anthropic 中转、1M 窗口、经本机重试代理）：
```json
{ "schemaVersion": 1, "config": {
  "providerOrder": ["scheme-x"],
  "providerConfigRules": { "providerRules": [ {
    "providerId": "scheme-x", "providerName": "方案X",
    "config": { "group": "standard-personal",
      "access": { "type": "api-key", "apiKey": "<KEY>" },
      "api": { "type": "anthropic-messages", "baseUrl": "http://127.0.0.1:18080/scheme-x",
               "headers": { "X-Scheme-Id": "scheme-x" } },
      "personalModelIds": ["glm-4.6"], "visibility": "visible" } } ] },
  "modelConfigRules": { "providerModelRules": [], "manualProviderModelRules": [ {
    "providerId": "scheme-x", "modelId": "glm-4.6",
    "config": { "enabled": true,
      "properties": { "contextWindow": 1000000, "supportsJsonSchemaOutput": false,
                      "supportsNativeWebSearch": false, "supportsMidConversationSystem": false,
                      "inputFormat": { "supportsImage": true, "supportsVideo": false, "supportsPdf": true } },
      "optionSpecs": { "reasoningLevel": { "values": ["disabled", "enabled"], "map": "{}" },
                       "maxOutputTokens": { "max": 128000 } } } } ] },
  "defaultModelSelection": { "providerId": "scheme-x", "modelId": "glm-4.6", "options": { "reasoningLevel": "enabled" } } } }
```
必须同时满足的条件（否则会静默走到别的 provider 或没有模型）：
1. `defaultModelSelection` 必须完整有效且带 `options.reasoningLevel`，否则回退到「注册表第一个可见模型」（见 3.1）。
2. 用 `ZCODE_DATA_BASE_DIR` 隔离凭据，避免本机已登录的官方账号 provider 变成可选、成为回退目标。
3. 文件按规范形态生成、目录可写（否则见 2.4）；会话运行期间把它当作 ZCode 拥有的文件，不要并发重写。
4. `--resume` 用会话库里保存的模型选择并与当前 Registry 校验（`bootstrap/app/create-app.ts:690-720`），
   恢复时必须用同一方案的环境（`providerId` 得存在）。
5. 用户级 `~/.zcode/cli/config.json` 无法按会话隔离（走 `homedir()`），其权限/网络/功能开关会被所有会话读到。

---

## 3. 模型选择与规则

### 3.1 不传模型时怎么选【源码】

- headless `--prompt` 与 TUI 都用 `modelSelectionMode: "cli-default"`（`cli/prompt-command.ts:247, 258`；`cli/tui-prompt-handler.ts:163`）。
- 新会话初始选择 `resolveInitialRegistrySelection`（`bootstrap/app/runtime-config.ts:201-232`）：显式运行时选择 > 会话已存选择（resume）>
  `resolveInitialModelSelection({ configuredDefault, registry })`。
- `provider/model-selection-config.ts:28-55`：`defaultModelSelection` 可选（模型存在、未隐藏、档位合法，`:96-104`）→ `configured-default`；
  **否则静默回退** `registry-fallback` = 注册表顺序里第一个可见 provider 的第一个模型，并补该模型的最高档（`:58-72`）。
- 注册表顺序（`provider/resolver.ts:376-397`、`provider/owned-order.ts:7-23`）：`zai-family / bigmodel-family` 永远最前 → 未排序的内置 →
  用户 `providerOrder` → 未排序的个人。内置 10 个 provider 全是 `account:*` 账号型（`内置配置` → `providerConfigRules.providerRules`），
  未登录时 `entitled=false` 不进注册表（`resolver.ts:270-276, 345`）；**本机若登录过且凭据目录共享，回退就会打到官方端点**。
- 没有任何可选模型时：TUI 提示需要登录（`cli/command-center/create.ts:395-401`、`cli/tui-login-state.ts:9-17`）；
  发送时报 `Select a model before sending a message`（`bootstrap/app/cli-default-selection.ts:34`）。

### 3.2 规则如何定义窗口/能力/档位【源码】

- 完整模型配置（`shared/model-config.ts:68-79, 88-93, 102-108`）：
  `properties: { requiresMfjsToolSchema, contextWindow(正整数), inputFormat{supportsText/Image/Video/Audio/Pdf}, outputFormat{supportsText},
  supportsToolCall, supportsJsonSchemaOutput, supportsNativeWebSearch, supportsMidConversationSystem }`，
  `optionSpecs: { reasoningLevel{values[], map}, maxOutputTokens{max, map} }`，`enabled`。
- 个人可写的两种精确规则（`provider/rule-data-schema.ts:46-53, 64-84`，同一 provider/model 不能同时出现）：
  - `providerModelRules`（「智能」）：完整 `modelConfigDataSchema` 的稀疏覆盖，系统叶子靠内置规则命中。
  - `manualProviderModelRules`（「手动」）：只开放 `enabled`、`contextWindow`、`supportsJsonSchemaOutput`、`supportsNativeWebSearch`、
    `supportsMidConversationSystem`、`inputFormat.{supportsImage,Video,Pdf}`、`reasoningLevel`（含 `map`）、`maxOutputTokens.max`
    （`provider/config/manual-model-config.ts:6-27`）。
- 合成顺序（`provider/config/model-config.ts:379-423`）：内置 `.*` 兜底 → 内置按模型名正则（忽略大小写，`:408`）→ 按 api 类型 → 按
  baseUrl → 模板规则 → 个人精确规则。手动规则命中时**先清掉已累计的手动叶子再覆盖**（`:395-399`），
  系统叶子（`supportsToolCall`、`inputFormat.supportsText/Audio`、`requiresMfjsToolSchema`、两个 `map` 之外的项）沿用内置结果。
  因此手动规则**必须把上面列出的手动叶子全部写全**，否则配置不完整 → 模型不可执行 → 不进注册表（`resolver.ts:299-301, 333-345`）。
- 内置兜底规则（`内置配置` → `modelConfigRules.modelRules[0]`）：`modelMatch: ".*"`、`enabled: true`、`contextWindow: 1000000`、
  `reasoningLevel.values: ["disabled","enabled"]`（`map: "{}"`）、`maxOutputTokens.max: 128000`、`supportsToolCall: true`、仅支持文本输入。

### 3.3 context window 从哪来、有没有上限【源码】

- 来源：规则合成后的 `model.properties.contextWindow`。自动压缩策略直接读它，可被运行时配置 `compact.contextWindow` 覆盖
  （`core/runtime/methods/model-token-limits.ts:23-35`）；`config.json` 没有这一项。
- **代码里没有上限**：schema 只要求正整数（`shared/model-config.ts:71`）；core/bootstrap/adapters/provider 里搜不到任何钳制常量；
  内置数据自身就有 1,050,000（`.*gpt-5\.6.*`、`.*gpt-6-astra.*`）。想要多大写多大，风险自负。
- 输出上限：`resolveNormalRequestMaxOutputTokens` 取模型 `maxOutputTokens.max`，未声明时 32000（`model-token-limits.ts:6-16`）；
  每次请求再按「窗口 − 当前用量 − 1000」收紧（`:37-61`）。

### 3.4 模型名后缀【源码】

- **没有任何后缀处理**：全仓源码搜不到 `[1M]` 之类；模型 ID 原样传给 SDK（`model-execution.ts:283`），
  规则匹配也「只放宽推荐规则匹配，不改真实请求里的模型 ID」（`model-config.ts:407`）。
- 现有工程里的 `[1M]` 标记不需要了：直接在手动规则写 `contextWindow: 1000000`、`modelId` 用上游真实名字。
- 注意 `modelMatch` 正则忽略大小写且是「包含」语义（如 `.*glm-4\.6.*`），自定义模型名可能意外命中内置规则，
  但手动规则的叶子会覆盖它，系统叶子才是继承来的。

### 3.5 会话中切换模型 / 档位【源码】

- 载体：每条用户输入都带 `intent.modelSelection`（`bootstrap/app/cli-default-selection.ts:20-57`）；运行时按 `"main"`（取会话当前选择）
  或 `"providerId/modelId"` 解析（`bootstrap/app/provider-registry-selection.ts:60-92`）。展示串格式 `providerId/modelId$档位`
  （`shared/model-selection.ts:46-75`）。
- TUI：`/model <provider/model>[$档位]`（`cli/command-center/handlers/model.ts:36-38, 62-91`，新选择默认取该模型最高档 `:77`）、
  `/effort <level>`（别名 `/variant`，`handlers/effort.ts:55-65`）。切换成功即持久化为新会话默认
  （`command-center/model-selection.ts:4-23`），回合进行中也生效（`cli/tui-prompt-handler.ts:346-357`）。
- 用量归属：按模型步骤开始时的模型快照记账，运行中换模不会把旧请求算到新模型（`core/runtime/methods/turn-model-step-usage.ts:41-43`）。
- 换到更小窗口的模型会触发「降档压缩」（`CompactReason.ModelDownshift`，`contracts/compact/index.ts:41-46`）。

---

## 4. 压缩（compact）

### 4.1 自动压缩触发条件【源码】

`core/compact/policy.ts`：
```text
输出预留 reserve   = min(模型 maxOutputTokens ?? 32000, max(21000, floor(contextWindow × 0.08)))     # :75-87
有效窗口 effective = contextWindow − reserve                                                      # :67-73
阈值 threshold     = effective − 13000                                                             # :89-93
触发：tokenCount ≥ threshold                                                                      # :153-161
```
| 窗口 / 输出上限 | reserve | 触发阈值 |
|---|---|---|
| 1,000,000 / 128,000 | 80,000 | **907,000** |
| 1,050,000 / 未声明(32000) | 32,000 | 1,005,000 |
| 200,000 / 131,072 | 21,000 | 166,000 |
| 131,072 / 98,304 | 21,000 | 97,072 |

- `tokenCount` 优先用 provider 真实用量 + 其后新增消息的本地估算，无用量锚点才全量估算
  （`core/runtime/methods/compact.ts:322-349, 351-359`；设计 `cli-docs/design/v2/rewind-compact.md:16-32`）。
  估算按 `ESTIMATED_TOKEN_CHAR_DIVISOR = 3` 字符/token 向上取整（`core/compact/manual.ts:106-118`）。
- 其它闸门：历史不足两轮（`manual.ts:70-76`）；连续失败 3 次熔断（`policy.ts:14, 143-151`）；快速回填熔断（`compact.ts:220-235`）；
  `compact.enabled === false` 关闭（`policy.ts:131-133`、`compact.ts:371`）。`features.compact` 默认 true
  （`contracts/config/index.ts:308-310`），从 `config.json` 读入（`adapters/config/index.ts:117-118, 284`）；
  它到运行时 `compact.enabled` 的桥接未逐行追到。`thresholdPercentOverride` 在配置类型里声明但判定函数里未使用（`policy.ts:23, 108`）。
- 微压缩（本地清旧工具结果，不发请求）：阈值 `min(0.9 × 自动阈值, 自动阈值 − 2000)`，保留最近 5 条，空闲 60 分钟触发，
  最少省 256 token（`core/compact/microcompact.ts:12-29, 77-81`）。1M 窗口时约 816,300 开始清。
- 被动压缩：provider 报上下文溢出时 `CompactTrigger.Reactive` + `CompactReason.ProviderOverflow`（`compact.ts:437-440`）。

### 4.2 实现位置与流程【源码 + 文档】

- 策略/提示词/手动：`core/compact/{policy,manual,prompt,microcompact,rounds}.ts`；
  执行：`core/runtime/methods/{compact,compact-active,compact-persistence,compact-summary-model-request,microcompact}.ts`。
- 时机：每个模型步骤请求前，第 0 步为 `PreRequest`，之后为 `MidTurn`（`core/runtime/methods/turn-loop.ts:163-200`）。
- 流程【文档】`cli-docs/design/v2/compact/README.md:63-78`：取边界后活跃消息 → 轻量裁剪 → 判策略 → `PreCompact` hook → 摘要 prompt →
  调 provider 生成摘要 → 建 `CompactBoundary` + `CompactSummary` → 生成恢复上下文 → 写事件库 → `PostCompact` hook。
  摘要为空时自动压缩同次最多试 3 次，手动与被动只 1 次（`compact-active.ts:235`；文档 `README.md:86`）。
- 全量压缩是**有损摘要**（调一次模型）；微压缩只清工具结果、不删原始记录（`README.md:102-119`）。
- `rewind-compact.md` 要点【文档】：事件日志是事实源、只追加不删（`:36`）；全量压缩后只承诺回退到边界之后（`README.md:224-237`）；
  resume 恢复的是压缩后的活跃链（`:239-248`）。

### 4.3 事件流 / 存储里的表示【源码】

- 事件类型（`contracts/events/session.events.ts:176-180`）：`compact_started`、`compact_completed`、`compact_failed`、
  `compact_boundary`、`microcompact_boundary`。发射点：`compact-active.ts:278`（started）、`:735`（boundary）、`:259, 755`（completed）、
  `compact-persistence.ts:185`（failed）、`core/runtime/methods/microcompact.ts:75`。
- `compact_boundary` 载荷 `SessionCompactedPayload { compactBoundary, summary?, preservedEventCount?, removedEventCount? }`
  （`session.events.ts:237-242`）；`CompactBoundaryPayload` 含 `trigger / phase / compactReason / preCompactTokenCount /
  postCompactTokenCount / truePostCompactTokenCount / autoCompactThreshold / willRetriggerNextTurn / summarizedMessageCount /
  keptMessageCount / preservedSegment …`（`contracts/compact/index.ts:227-236`）。
- 枚举：触发 `manual|auto|partial|reactive|session_memory`（`:9-15`）；阶段 `standalone_turn|pre_request|mid_turn|reactive`（`:32-37`）；
  原因 `user_requested|context_limit|model_downshift|provider_overflow`（`:41-46`）。
- 生命周期事件是 `CompactTimelinePayload`（`operationId, messageId, status, trigger, phase, compactReason, display:"separator"`，`:92-130`），
  渲染文案由客户端自己生成（`README.md:201-206`）。另有一条 `SystemMessage { type: "compact_boundary", compactBoundary }`（`session.events.ts:739-743`）。
- 存储：时间线 part + 摘要消息持久化到会话库（`compact-persistence.ts:84-92, 123, 288, 377-395`），旧消息不物理删除（按 `rewind-compact.md:36-38`、`README.md:135-147`）。

### 4.4 子代理有没有自己的压缩【源码 + 推断】

- 有。子代理是独立子运行时（`taskType: "subagent_child"`，`core/runtime/methods/subagent.ts:378`），走同一个回合循环，
  因此同样有微压缩与自动压缩（`turn-loop.ts:163-200` 无按任务类型的门控）。默认 `maxTurns` 为 4（`subagent.ts:376`），通常到不了阈值。
- 设计文档明确「subagent compact 不应清掉主线程共享的模块级状态」（`README.md:162`），并按 `querySource` 防递归（`:51`）。

### 4.5 手动入口【源码】

- `/compact [附加指令]`：TUI 侧识别后作为 prompt 提交（`cli/command-center/create.ts:203-207`；`cli/slash-commands.ts:50-57`），
  核心在 `core/runtime/methods/turn.ts:177-180` 用 `parseCompactCommand`（`core/runtime/helpers/commands.ts:5-15`）截获，
  原因 `user_requested`（`compact.ts:87`）、阶段 `standalone_turn`。手动压缩前会先初始化 MCP（`compact-active.ts:284`）。
- headless 下同样可用 `--prompt "/compact …"`（普通 prompt 路径）。

---

## 5. 用量口径

### 5.1 字段结构与粒度【源码】

- **单次请求**：`model_complete` 事件载荷 `ModelCompletePayload`（`contracts/events/session.events.ts:898-919`）：
  `usage: TokenUsage | ModelUsage`、`contextWindow?`、`contextUsageBreakdown?`、`cacheHit?`、`querySource?`、`stopReason`、`toolCallCount?`。
- **整回合累加**：`turn_complete` 载荷 `TurnCompletePayload { tokenCount, usage?: ModelUsageSummary, toolCallCount, duration, resultType … }`
  （`:682-698`）。`usage` 由 `createModelUsageSummaryFromEvents` 把本回合各次 `model_complete.usage`（外加失败请求已报告的用量）**相加**
  （`:1353-1372`）。
- headless `--output-format stream-json` 的结束行（`cli/prompt-command.ts:393-417`）：
  `{ type:"result", sessionId, traceId, turnId?, response, usage?, eventCount,
     projection:{ status, turnCount, totalTokenCount, contextUsed, contextWindow } }`，`usage` 即回合累加值。
- 与 Claude CLI 的差别：**两层都给**。回合总量取 `turn_complete.usage` / `result.usage`，单次取 `model_complete.usage`。

### 5.2 当前上下文已用量怎么算【源码】

- 归约器只在 `querySource === "main_turn"` 的 `model_complete` 上更新 `contextUsed`
  （`contracts/events/event-reducer.ts:61-69, 213-226`；标题生成、压缩摘要、子代理、工具内部调用都是 sidecar，不能拿来当主会话上下文）。
- 口径 `getModelUsageContextTokens`（`contracts/model/index.ts:633-645`）：`输入窗口 + outputTokens`（>0 时），否则 `totalTokens`。
  **AI SDK v6 下 Anthropic 的 `inputTokens` 已含缓存读写**，不再叠加 cache 字段（`:647-661`、`turn-model-step-usage.ts:140-142, 174-196`）。
- 持久化基线（`core/agent/message-history-usage.ts:11-38`）：`contextUsageTokens = outputTokens > 0 ? input + output : total`。
  最新一条带用量的 assistant 即当前水位（`turn-model-step-usage.ts:62-78`）。
- 容量卡可直接用：`result.projection.contextUsed / contextWindow`，或实时取最近一条 `main_turn` 的 `model_complete`
  （`bootstrap/zcode-protocol/session-mapper.ts:663-691` 同此口径，并带 `contextUsageBreakdown`）。
- 缓存命中率：`cacheRead / (input 已含缓存)`（`turn-model-step-usage.ts:80-172`）。

---

## 6. 网络 / 重试 / 代理

### 6.1 重试【源码】

- 默认：重试 10 次（含首次共 11 次尝试）、指数退避 2s 起、倍率 2、封顶 60s、带抖动，`Retry-After` 优先
  （`adapters/model/retry-policy.ts:13-30`）。环境变量：`ZCODE_MODEL_RETRY_MAX_RETRIES / _BASE_DELAY_MS / _BACKOFF_FACTOR / _MAX_DELAY_MS`
  （`:18-21, 73-81`）。
- 可重试：429、529（过载）、`>= 500`、代理连接失败、网络连接失败、provider 标记可重试的业务超时/网络错
  （`adapters/model/failure-classifier.ts:216-238, 280-290, 303-325, 408-490`）。
  不可重试：401、403、400、422、TLS 校验失败（`:240-266, 292-301`）。
- 三个重试点共用退避：generate、stream 外层、stream 内 SSE error chunk（`runner-retry.ts:84-90`）；**已向用户吐出内容后不再重试**
  （`retry-budget.ts:8-10`）。预算档位 `Unbounded / SingleAttempt`（`:4-13`）。
- 另有空补全重试（`empty-completion-retry.ts`）与账号请求重试（`account-request-retry.ts`）。

### 6.2 超时【源码】

- 流空闲超时默认 600000ms，`config.json` 的 `modelStream.idleTimeoutMs` 可改（`contracts/config/index.ts:284`；
  `adapters/config/schema.ts:9-11`）。
- 控制面 HTTP 客户端默认 180000ms（`adapters/http/index.ts:32, 58`），`network.timeout` / `ZCODE_HTTP_TIMEOUT` 可改。
- 模型请求传输层自身不设超时，全靠调用方 signal（`adapters/network/proxy-fetch.ts:109-195`）。

### 6.3 代理【源码】

- 模型请求的代理解析顺序（`adapters/network/http-config.ts:57-96`）：`NO_PROXY` 命中则直连 → `config.json` 的 `network.httpProxy` →
  `ZCODE_HTTP_PROXY`。**标准 `HTTPS_PROXY / HTTP_PROXY / ALL_PROXY` 对模型请求不生效**（仅 WebFetch 有回退，`:94-110`）。
- 有代理或 CA 时走自实现的 `http.request` + `proxy-agent` 的 `ProxyAgent`（`proxy-fetch.ts:46-63, 207-225`）；否则直接用全局 `fetch`。
- CA：`ZCODE_AGENT_CA_CERT` / `network.caCertFile`（`http-config.ts:114-127`）。

### 6.4 baseUrl 指向本机重试代理【源码】

- schema 允许任意 URL（见 1.2）；开源版 `requestSecurity.protectTransport` 是直通、`take()` 返回空
  （`adapters/model/request-security-edition/index.ts:3-10`）；模型传输层搜不到域名白名单。
- **静态端点路由**（`adapters/model/endpoint-routing-edition/index.ts:5-9` → `official-coding-plan-gateway.ts:6-11, 25-35`）：
  只对 `https:` 且**精确等于** `https://open.bigmodel.cn:443/api/anthropic/v1/messages`、`https://api.z.ai:443/api/anthropic/v1/messages`
  的请求改写目标到 `<ZCode 端点>/api/v1/ultra(-zai)/anthropic/v1/messages`（删 `host` 头，其余头原样带过去）。
  第三方中转、`http://127.0.0.1` 一律不改写。
- **结论：现有重试代理可以直接插在 baseUrl 与上游之间**，而且比直连更可控：
  - 直连官方 BigModel / Z.AI 的 anthropic 端点会被 ZCode 透明改写到 `zcode.z.ai` 网关——界面显示的「真实地址」与实际去向不一致，
    且必须能连 `zcode.z.ai`；经本机代理则完全不经过这条改写。
  - 代理会收到：`x-api-key`、`Authorization: Bearer <key>`、自定义 `api.headers`（建议放方案标签做路由键）、`HTTP-Referer: https://zcode.z.ai`、
    `X-Platform/X-Os-Category/X-Os-Version`、追踪头。
  - ZCode 自身 10 次重试会与代理里的重试叠加，必要时用 `ZCODE_MODEL_RETRY_MAX_RETRIES` 调小。
  - 代理→上游这一跳由代理自己控制，可继续强制 `Accept-Encoding: identity`。
- `Accept-Encoding`：ZCode 源码**没有**设置该请求头，只在改写响应体时删除响应的 `content-encoding`
  （`anthropic-stream-compat.ts:124, 160`、`model-execution.ts:860`、`openai-responses-json-compat.ts:24`）。
  实际发出的值取决于传输实现【推断】：直连走 Node 内置 fetch（undici 默认 `gzip, deflate`）；走代理/CA 分支的 `http.request` 不自动加。

---

## 7. 认证与离线

### 7.1 `access.type: "api-key"` 是否需要官方账号【源码】

- **不需要**。api-key provider 的密钥来自个人配置文件明文（`model-execution.ts:428-430`）；凭据库只在
  `zhipu-account` 账号型 provider 与内置配置下载的可选登录头上使用（`process-provider-registry-runtime.ts:55-57, 81, 90-121`）。
- 登录门禁只看「注册表里有没有可选模型」，个人 provider 满足即放行（`cli/command-center/create.ts:395-401`、`cli/tui-login-state.ts:9-17`）。
- 未登录时官方账号 provider `entitled=false`，不进注册表（`resolver.ts:270-276, 345`；`standalone-account-provider-runtime.ts:163-172`）。

### 7.2 凭据存储【源码】

- 文件：`<ZCODE_DATA_BASE_DIR|homedir>/.zcode/v2/credentials.json`，或 `ZCODE_CREDENTIALS_FILE`（`adapters/auth/shared-credentials.ts:402-418`）。
- 加密：文件态 AES-256-GCM（`shared/credential-security/systemCredentialCipher.ts:33`），密钥回落值由 `platform:homedir:username` 派生
  （`:184`）；非 Windows 才校验文件权限位（`:239`）。**不是系统钥匙串**。
- 个人 api-key provider 的密钥不进这里，只在 `provider_config.json`（明文）。

### 7.3 官方服务 / telemetry 强依赖【源码】

| 依赖 | 何时发生 | 失败后果 |
|---|---|---|
| 内置 provider 配置远端刷新 | 启动后后台检查，之后每 60s 定时器按 TTL 判断（`provider-node/provider-config-runtime.ts:120-123`）；`GET <ZCode 端点>/api/v1/client/configs` 再下 CDN（`zcode-builtin-download.ts:67, 74-88`），节流约 1 小时 | **非致命**：读取始终有打包文件兜底（`zcode-builtin-provider-config-source.ts:49-63`），失败退避重试（`zcode-builtin-remote-synchronizer.ts:206, 243`），stderr 打一行「刷新失败」（`cli/provider-runtime-env.ts:24-28`） |
| 模型 OTLP telemetry | 仅当设了 `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` / `OTEL_EXPORTER_OTLP_ENDPOINT` 才启用，否则连 SDK 都不加载（`telemetry/bootstrap.ts:75-85, 118-124`）；`ZCODE_MODEL_TELEMETRY_ENABLED=0/false/off/disabled` 强制关（`:414-415`） | 默认关闭 |
| 端点路由配置 GET | 开源版是静态实现，**不发请求**（`endpoint-routing-edition/index.ts:5-9`） | 无 |
| 设备标识 | 本地文件，数据基目录下（`adapters/device/cli-device-mid.ts:58`） | 无网络 |

自管端点在完全离线（除模型端点外）时可用【推断：以上四项均非致命】。想把控制面调用也导向本地，可把 `ZCODE_BASE_URL` 指向本机
（`shared/zcodeEndpoint.ts:139-149` 接受 http/https），但它同时是网关改写目标，属有副作用的办法。

### 7.4 内网 / 域名白名单

- 模型端点：无（见 6.4）。
- 存在的限制只有「凭据/身份头只发往 ZCode 端点下两个路径族」的路由规则（`cli-docs/design/v2/model/provider-endpoint-routing.md:93-107`），
  以及 Web 搜索工具的域名白名单（`docs/websearch-provider-domain-allowlist.md`），都与模型 baseUrl 无关。

---

## 8. 结论

**多方案并存可行**：`ZCODE_PERSONAL_PROVIDER_CONFIG_FILE`（每进程一份）+ `ZCODE_DATA_BASE_DIR`（隔离凭据与账号态）+
`ZCODE_SESSION_DB_PATH` / `ZCODE_STORAGE_DIR`（隔离会话与存储），配合规范的 `provider_config.json`，
即可做到每会话独立端点、密钥、模型、档位、窗口，且不需要 `[1M]` 后缀（手动规则直接写 `contextWindow`）。

主要风险（按严重度）：
1. **静默回退**：`defaultModelSelection` 无效时落到注册表第一个可见模型；不隔离 `ZCODE_DATA_BASE_DIR` 时可能是官方端点。
2. **文件降级陷阱**：个人配置非规范形态会被加锁重写，写不了则按空配置运行（2.4）。
3. **请求体兼容**：`anthropic-messages` 默认发 `thinking.type: "adaptive"` + `output_config.effort`，中转站需支持或在手动规则覆盖 `map`，或由代理改写。
4. **官方端点透明改写**：直连 BigModel / Z.AI 的 anthropic 端点会被改到 `zcode.z.ai`；经本机代理可避开，重试代理可直接复用。
5. **用户级运行配置无法按会话隔离**：`~/.zcode/cli/config.json`、默认会话库与存储都挂在 `homedir()`。
6. **重试叠加**：ZCode 默认 10 次重试与代理重试叠加。

未实锤项：`@ai-sdk/*` 默认请求头与 `accept-encoding` 实际取值（未装依赖）；`features.compact` 到运行时开关的桥接；
app-server / v4 协议层对用量事件的字段映射（只核实到核心事件与 headless stream-json 两层）。
