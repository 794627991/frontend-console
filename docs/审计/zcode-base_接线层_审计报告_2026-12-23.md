# 对抗审计报告：zcode-base 接线层 + fork 改动（工作区，相对 `92a83700`）

- **git 版本**：`92a837004fc0d7c7e490567bd94d37ecc3bca076`（v4.1.0-a795 待办全量盘点与文档结案），分支 `zcode-base`，被测内容全部是未提交的工作区改动
- **审计日期**：2026-12-23
- **行号基准**：工作区当前内容，相对 `92a83700`。有跟踪文件的行号取自工作区（`git diff HEAD -- <file>`）；`src/harness/zcode_launch_cfg.py`、`tests/test_zcode_launch_cfg.py`、`tests/test_zcode_mcp.py`、`vendor/zcode/**` 是未跟踪新文件，没有提交基线，行号取自审计时点的工作区内容。fork 源码行号相对 `vendor/zcode/` 下的路径，ZCode 上游源码同。
- **审计方法**：白盒读码。只读手段：`git status / diff / check-ignore / ls-files`、Read / grep、只读打印本机 Python 3.14 标准库源码（`inspect`，`-I` 隔离模式）。对照读了 fork 源码（协议 schema、MCP 适配层、技能扫描、改写端口）、调研 09、设计与三份实施报告。**没有跑任何测试、没有起任何进程、没有改任何源码**。
- **范围**：
  - 接线层：`src/harness/askmcp.py`、`ask_mcp.py`、`team/mcp.py`、`bridges.py`、`skills_repo.py`、`routes.py`（`_delete_one` 的 7 行）
  - I6 新增：`src/harness/zcode_launch_cfg.py` 的「私有 home 里的用户配置入口」与 `remove_session_dir` 两段（663–887 行），`prepare_session` 的调用顺序
  - 测试：`tests/test_zcode_mcp.py` 全文、`tests/test_zcode_launch_cfg.py` 的 I6 新增 11 条（245–508 行）与 zcode.cjs 定位那几条（806–898 行）
  - fork：`vendor/zcode/apps/zcode-cli/packages/adapters/src/model/official-coding-plan-gateway.ts` 及其测试、重建后的 `dist/zcode.cjs`、该目录的入库范围
  - 为了追调用链只读核对了 `session.py` 的四处接线点（建会话 / 续会话带 `mcpServers`、`_proc`、`close` 时序、`prepare_session` 与 `_doc_env` 的先后）

## 结论

**P0 = 0，P1 = 1，P2 = 4，P3 = 6。FAIL**（一条 P1 必须修）。

最重要的一条：fork 清空改写表这件事只落在**被 `.gitignore` 忽略的构建产物** `dist/zcode.cjs` 里，产品实际运行的 就是这一份；它不随提交走，运行期与测试也都不校验拿到的是不是 fork 版。本轮被测工作区里的 dist 已核实是清过表的（sha256 `78a0894e…31e01a7`，改写表为空），**没有发生密钥外发**；但提交之后任何补进来的非 fork 构建都会被静默使用，届时智谱请求带着方案密钥被改道到 `zcode.z.ai`。后果量级是凭据外发，按「条件尚未成立」记 P1，是否按 P0 口径处理见「需用户裁定」第 1 项。

其余：删会话不会顺着 `.ssh` 链接删到用户真实文件（读码核实两层防护都成立）；`_meta.timeoutMs` 的生效链完整；协议条目形状与整体替换语义都接对了；skills 配置合并是稳的。P2 集中在「删不干净之后的残留」与「隐藏清单漏了一种残留目录」。

## 发现明细

### P1-1【推演】fork 清表只存在于被 git 忽略的构建产物里，产品运行的 `zcode.cjs` 不随提交走，运行期与测试都不校验它是不是 fork 版

- **位置**：`vendor/zcode/apps/zcode-cli/.gitignore:1`（`dist/`）；`src/harness/zcode_conn.py:37-49`（`zcode_cjs_candidates` / `find_zcode_cjs`）、`:68-83`（`resolve_zcode`）；`tests/test_zcode_launch_cfg.py:889-898`（`test_real_dev_layout_in_this_worktree`）
- **证据**：
  - 已证实的部分：
    - `git check-ignore -v vendor/zcode/apps/zcode-cli/packages/cli/dist/zcode.cjs` → `vendor/zcode/apps/zcode-cli/.gitignore:1:dist/`；`git ls-files --others --exclude-standard vendor/zcode | wc -l` = 7354，全是源码，`dist/` 下一个都不在。`git status` 里显示的 `?? vendor/zcode/` 看不出这一点。
    - 清表的产品改动有两半：源码 `official-coding-plan-gateway.ts:11` 的 `new Map<string, string>([])`（可入库）与重建的 `dist/zcode.cjs`（被忽略）。产品只认后一半：`zcode_conn.py:40-44` 列了五个候选位，`resolve_zcode`（`:72-83`）只查「文件在、旁边的 `provider\zcode-builtin.json` 在」，不看内容。
    - `src/build.py`、`src/res/catalog.py` 里没有任何 zcode 条目（grep 为空）——打包与下载通道都还没接。
    - `tests/`、`src/` 里没有任何一处引用改写表的特征串（grep `ultra/anthropic|GATEWAY_PATH_BY_ENDPOINT|official-coding-plan-gateway` 为空）；唯一看真实 dist 的测试（`:889-898`）只断言位置与内置表。
    - 本机现在只有这一份 `zcode.cjs`：主工作区没有 `vendor/zcode` 目录，`offline_runtime\zcode`、`res\offline_assets\zcode` 在两边都不存在，上游源码目录 `D:\AI_PROJECT\zcode` 没有 `dist`。
  - 推演的部分（触发条件链）：提交 → 换一个没有本地构建的检出（新 worktree、换机器、`git clean -xdf`）→ `dist` 不在 → 为了跑起来从上游源码重建，或从别处拷一份 `zcode.cjs` 放进五个候选位之一 → 运行期没有任何检查会拦。
- **后果**：
  1. 没有本地构建的检出上，`resolve_zcode()` 抛「找不到 ZCode 基座程序」，所有 harness 会话起不来（源码形态要求先构建，这一条本身是设计内的）。
  2. 候选位里落进非 fork 构建时：fork 源码里的空表管不到它，`https://open.bigmodel.cn/api/anthropic/v1/messages` 照旧被改写到 `https://zcode.z.ai/api/v1/ultra/anthropic/v1/messages`，请求头原样带走（`provider-endpoint-routing-fetch.ts:30-31`），方案里的智谱密钥发往官方网关；界面、日志、测试都不会提示。这与用户拍板「fork 自构建版清空这张改写表」要达到的状态相反，而且没有任何一道闸门会报。
- **修法**：
  1. `resolve_zcode()` 选定 `zcode.cjs` 后做一次特征自检：读到 `ultra-zai/anthropic/v1/messages` 或 `/api/v1/ultra/anthropic/v1/messages` 就拒绝启动，报中文原因「这份 ZCode 基座不是本工程的 fork 版，会把官方端点的请求改道到 ZCode 网关」（按路径加 mtime 缓存，别每次建会话读 32MB）。这一条是真正的兜底，与产物入不入库无关都要做。
  2. 配一条守卫测试：对真实 dist 断言特征串计数为 0，并带一个已知含特征串的坏样本证明它会报（空结果自检）。
  3. 让清过表的产物能随工程走：把 fork 的忽略规则从 `dist/` 改成 `dist/*`，再对 `zcode.cjs`、`provider/` 加否定（父目录被整体忽略时 git 不允许再否定回子文件），`.map` 可继续忽略；或者把它登记进打包与依赖清单。**需用户裁定**：32MB 的二进制进不进仓库。

### P2-1【推演】ZCode 的隐藏清单只认 `.fc-tmp-` / `.fc-old-`，技能仓库自己安装留下的 `<技能>.old-<pid>-<tid>` 不在清单里，会被当成同名技能加载

- **位置**：`src/harness/skills_repo.py:1009-1024`（`_zcode_hidden_skill_files`）、`:1027-1039`（`_zcode_managed_key`）；残留的产生处 `:869`、`:921-923`、`:935`
- **证据**：
  - `install()` 的暂存与旧副本用的是另一套名字：`:869` `tmp = "%s.tmp-%d-%d"`、`:921` `old = "%s.old-%d-%d"`；`:935` `shutil.rmtree(old, ignore_errors=True)` 失败不留痕。
  - 隐藏清单的判据是 `nm.endswith(".disabled") or ".fc-tmp-" in nm or ".fc-old-" in nm`（`:1019`），那是 `doc_tools._install_tree` 的命名（`src/doc/doc_tools.py:630,664`）。
  - ZCode 的扫描只扫一层、只排除 `node_modules / dist / build / …` 与点开头的目录（`packages/shared/src/skill-scan-policy.ts:22-61`、`adapters/src/skills/scan.ts:77-98`），`foo.old-1234-5678` 会被扫到；`SKILL.md` 的 frontmatter 里名字还是 `foo`，而 `discoverSkills` 按路径去重不按名字（`adapters/src/skills/index.ts:78-92`）。
  - `_zcode_managed_key` 的说明写着「本工程只会写出小写的 `.disabled` 与 `.fc-tmp-` / `.fc-old-`」（`:1031`），与 `:869`、`:921` 不符。
  - 触发条件链：更新技能时目录刚换名就被杀毒 / 索引器占着 → `:935` 静默失败（代码自己的注释 `:916-918` 就写着这种占用在本机实测偶发），或进程在 `:923` 与 `:935` 之间被杀 → 残留目录带着完整的旧 `SKILL.md` → 下次铺会话环境时清单不收 → ZCode 会话里同名技能出现两份。
- **后果**：ZCode 会话的技能列表里同一个技能出现两份，其中一份是被换下来的旧版；模型按名字加载时可能读到旧正文。Claude 那边原本就有同样的暴露（既有的 `installed()` 过滤也只认 `.fc-` 前缀），但这次新加的隐藏清单声明要管「ZCode 不该当技能加载的 `SKILL.md`」，却漏了自己这一种。
- **修法**：`_zcode_hidden_skill_files` 与 `_zcode_managed_key` 补上 `.old-` / `.tmp-` 两种后缀（同样按原始写法、同样限定在技能根下一层）；`:1031` 的说明改成与实际一致。`installed()` 是否一并过滤需用户裁定（会改变技能列表面上的显示）。

### P2-2【推演】删会话目录是一次 `rmtree(ignore_errors=True)`，没有重试也没有补扫；被占着的文件会让令牌复制件和会话库留在数据目录里，而且返回值没人接

- **位置**：`src/harness/zcode_launch_cfg.py:879-887`（`remove_session_dir`）；`src/harness/routes.py:1933-1937`
- **证据**：`:883` `shutil.rmtree(sdir, ignore_errors=True)` 只跑一遍，`:884-886` 删不干净只记一条告警；`routes.py:1935` 调用后不看返回值，会话此时已经从内存表与元数据里摘掉（`routes.py:1893-1914`）。全工程没有别处清扫 `data\zcode\sessions\`（impl_I6 遗留第 5 条也承认孤儿目录没有启动清扫）。
- 触发条件链：`s.close()` 之后进程树刚退、`db.sqlite` 或私有 home 下的日志句柄还没被系统放掉，或安全软件正扫着某个文件 → `rmtree` 半途失败 → 目录留着，里面可能还有 `home\.npmrc`、`home\.git-credentials` 的复制件（令牌）与 `provider_config.json`（明文密钥，取决于遍历顺序有没有走到它）→ 再也没有代码回来删它。
- **后果**：用户删了会话，数据目录里却长期留着这个会话的令牌复制件；界面上没有任何提示，只有后端日志里一条告警。
- **修法**：`remove_session_dir` 用带退避的重试（`onexc` 回调里对 `PermissionError` 等 `app_state.replace_retry` 那样的上界），重试后仍在的目录把 `sid` 记进一个「待清」清单，启动时或下次删会话时补扫；`routes.py` 对返回 `True` 的情况给前端带一句提示。

### P2-3【推演】技能启停触发的全量同步与删会话目录并发时，会把 `.zcode\cli\config.json` 写回正在删除的私有 home

- **位置**：`src/harness/skills_repo.py:1127-1146`（`_zcode_private_homes` / `sync_zcode_session_homes`）、`:1104-1115`（`sync_zcode_user_config` 落盘段）；`src/harness/zcode_launch_cfg.py:879-884`
- **证据**：`sync_zcode_session_homes()` 先 glob 出全部私有 home（`:1130`），再逐个调 `sync_zcode_user_config`；后者在文件不存在时按空配置处理并 `os.makedirs` 后落盘（`:1103-1107`、`:1112-1116`）。`remove_session_dir` 那边既不持 `_ZCODE_CFG_LOCK`，也不给同步侧任何「这个 home 正在删」的信号。
- 触发条件链：线程 A 在删会话（`_drop_links` → `rmtree` 正在走 `home\.zcode\cli\`）→ 线程 B 这时收到技能启用 / 禁用请求，glob 到了这个 home → B 读到文件不存在 → 建目录、写 `config.json` → A 的 `rmtree` 发现目录非空而失败。
- **后果**：会话目录半删残留（同 P2-2 的后果），多出一个只有 `config.json` 的空壳 home；概率低，但一旦撞上就是 P2-2 那种无人回收的残留。
- **修法**：`sync_zcode_user_config` 写盘前先确认 `home_dir` 本身还是目录（不是就返回 `None`）；更稳的做法是让 `remove_session_dir` 通过 `skills_repo` 暴露的一个入口在 `_ZCODE_CFG_LOCK` 内完成「摘除该 home」，两边串行。补一条并发用例。

### P2-4【推演】删会话只清 `sessions\<会话号>`，ZCode 存储目录里按基座会话号归档的子代理输出与产物不随删

- **位置**：`src/harness/zcode_launch_cfg.py:868-887`；`src/harness/routes.py:1933-1937`
- **证据**：`remove_session_dir` 只处理 `tool_root()\sessions\<sid>`；`routes.py` 调它时只传 harness 的 `sid`，没有基座会话号（`HarnessSession.session_id`，`session.py:543`）。调研 12 实测：子代理输出写在 `ZCODE_STORAGE_DIR\cli\agents\<父会话>\agent_…\`（`12_subagent_live_probe.md:48,174,247,279`），在本工程布局下就是 `data\zcode\storage\`，是工具级共享目录，不随会话删。
- **后果**：每删一个用过子代理的会话，`data\zcode\storage\` 下留一份它的子代理输出（含对话衍生的内容），只增不减。本轮没有实测 storage 目录随会话增长的具体清单，这一条的证据来自调研报告与读码。
- **修法**：删会话时把基座会话号一并交给清理函数，清掉 `storage\cli\agents\<基座会话号>\` 及同前缀的产物目录；具体有哪些目录要先在真进程上点一次名（归属后续的数据源 / 子代理块）。**需用户裁定**归属。

### P3-1 基座换掉之后，五处说明还停在旧挂法与旧基座上；`_ask_mcp_cfg_path` 在产品里已经没有调用方

- **位置**：`src/harness/consts.py:28`（「CLI 在 -p 下没有 AskUserQuestion/ExitPlanMode」）；`src/harness/team_routes.py:9-10`（「它写在会话的 MCP 配置文件里（askmcp._ask_mcp_cfg_path…）」）；`src/harness/proc_tree.py:4-6`（「由工程按会话写 --mcp-config」「CLI 拉起来的全局单例」）；`src/main.py:246,606`（「会话的 --mcp-config 会改指 exe --mcp-ask」）；`src/harness/askmcp.py:5-9`（模块说明里「把文件路径交给 CLI」）；`src/harness/askmcp.py:45-69`
- **证据**：`bridges.py:28-29` 已经改成「不要用基座自带的 AskUserQuestion」，`consts.py:28` 那句却是它的反面；`_ask_mcp_cfg_path` 在 `src/` 下零调用点（只剩 `tests/test_harness_ask_mcp.py`、`test_team_mcp.py`、`test_zcode_mcp.py` 在用）。
- **后果**：没有行为影响。按 AGENTS.md「改代码时改注释」，这几处会误导下一个人去找已经不存在的挂法。
- **修法**：五处说明改成现行做法（协议下发、父进程链认会话）；`_ask_mcp_cfg_path` 与它的测试是留是删**需用户裁定**（留着就是一段只有测试在用的落盘代码）。

### P3-2 `.ssh` 链接优先、文件复制这条产品行为没有按纪律标「用户拍板」，fork 那一处却标了

- **位置**：`src/harness/zcode_launch_cfg.py:663-672`（一节的说明）、`:731-759`
- **证据**：AGENTS.md「代码注释」：用户拍板的产品行为在对应代码处一句话注明并带原话短语。impl_I6 §2 第 3 行引了任务原话「`.ssh`（目录——symlink 若权限允许，否则 cmd /c mklink /J，再失败就拷贝小文件或告警）」，代码里没有对应的标注；`vendor/.../official-coding-plan-gateway.ts:8-10` 是带的。
- **后果**：没有行为影响。
- **修法**：在 `_entry_ssh_dir` 的说明里补一句（用户拍板「…链接优先…再失败就拷贝小文件或告警」）。

### P3-3 设计文档 §1.6 仍写着协议条目带 `type:"stdio"`

- **位置**：`docs/设计_ZCode基座接入_2026-12-23.md` §1.6
- **证据**：协议 schema 的 stdio 变体是 `.strict()` 且没有 `type` 键（`packages/shared/src/zcode-protocol/index.ts:808-826`）；impl_I3 §0.1 第 1 条已经说明并按源码办了，设计文档没有跟着改。
- **后果**：没有产品影响；照设计文档去写会得到 -32602。
- **修法**：设计文档那一行改成「不带 `type`，带 `command` 即 stdio；`type` 是配置文件的形态」。

### P3-4 两条测试的名字比断言走得远，两个边界没有用例

- **位置**：`tests/test_zcode_mcp.py:293-297`（`test_the_confirm_bridge_text_itself_is_untouched`）；`tests/test_zcode_launch_cfg.py:466-485`
- **证据**：前者只断言前缀与两句子串，正文别处被改它不红（正文未变是 `git diff` 证的，不是它证的）。后者对「树里更深一层的链接」的用例在把 `_drop_links` 改成只拆顶层时照样绿（impl_I6 §6.3 自己记了是等价变异：Python 3.14 的 `rmtree` 不进目录联接），所以 `zcode_launch_cfg.py:864-865` 的递归分支没有一条会为它变红的用例。「删不干净时返回 True 不抛」（P2-2）与并发（P2-3）都没有用例。
- **后果**：测试代码问题，不计 P0 / P1。
- **修法**：前者改成对照 HEAD 版本的全文或至少逐句；后者把 `shutil.rmtree` 换成会顺着联接走的替身，让递归拆链接成为唯一防线；补 P2-2、P2-3 的用例。

### P3-5 `.ssh` 入口的三个小边界

- **位置**：`src/harness/zcode_launch_cfg.py:745-759`、`:854-865`
- **证据与后果**：
  1. 一次建链接的瞬时失败（`cmd` 被安全软件拖过 20 秒超时）之后，这个 home 的 `.ssh` 就一直是普通目录，之后每次重铺都只走 `:754-755` 的刷新分支、不再尝试建链接——私钥复制件会留到会话删掉为止。
  2. 旧链接拆不掉时（`_drop_link` 两个调用都失败会静默），`:759` 的复制会顺着旧链接写进它指向的目录。
  3. `_drop_links` 是递归，超深目录树会抛 `RecursionError`，与 `remove_session_dir` 说明里的「不抛」不符；调用方 `routes.py:1936` 兜住了，结果是目录不删、只告警。
- **修法**：第 1 条可在刷新分支里保留一次建链接的尝试；第 2 条在 `_drop_link` 之后复查 `_is_link(dst)`，还在就按失败处理不复制；第 3 条改成显式栈。都是可选。

### P3-6 隐藏清单算在内置技能同步之前

- **位置**：`src/harness/session.py:475`（`prepare_session`）早于 `:481`（`_doc_env` → `_dt.sync_skills()`）
- **证据**：`sync_zcode_user_config` 在 `prepare_session` 里跑（`zcode_launch_cfg.py:923`），而 `~/.claude/skills` 下内置技能的 `.fc-tmp-` / `.fc-old-` 是随后 `_doc_env` 才整理的。
- **后果**：本次启动若留下或清掉暂存目录，私有 home 的配置要到下次铺会话环境才对齐；新装上的内置技能不受影响（ZCode 实时扫目录）。
- **修法**：把 `sync_skills_config(home)` 挪到 `_doc_env` 之后再调一次，或调整两段先后。

## 已核查无问题

| 项 | 结论与依据 | 手段自检 |
|---|---|---|
| 协议条目形状（不带 `type`、`args` / `env` 必填、`env` 是 `{name,value}` 数组、`scope:"user"`、`timeoutMs` 正整数） | 与 `packages/shared/src/zcode-protocol/index.ts:808-826` 的 strict schema 逐键对上（`askmcp.py:119-137`）；`scope` 经 `protocol-mcp-config.ts` 变成 `source.kind`，`runtime-config.ts:91-102` 不再把它补标成待信任的项目级 server | 同一份 schema 的 http 变体要求 `type`——说明键是按变体逐个校验的；impl_I6 §4.2 记了真进程 `session/create` / `resume` 都成功 |
| 整体替换语义下不丢 server | `mcp-config.ts:224-228` 确认是替换；`session.py:538-539`、`:546`、`:564-565` 三处（建会话、续会话、库里没会话时的回退建会话）都带同一份 `extra` | `protocol-mcp-config.ts:4-8` 对空数组返回 `undefined`——「不带」确实会掉回文件配置，所以「带」是有意义的 |
| `_meta.timeoutMs` 只加给 `ask_user` 与 `team_wait`，值 1000000 合法且够用 | `ask_mcp.py:61,208-209`、`team/mcp.py:28,120`；最坏耗时：`_ask` 是 `WAIT_MAX` + 1 秒 + 一圈请求（`ask_mcp.py:188-195`），`_wait` 是 `WAIT_MAX` + 一次请求（`team/mcp.py:251-271`），都不到 1000 秒；上限 30 分钟（`mcp.port.ts:498-500`） | 未声明的分支取常量 `MCP_TOOL_TIMEOUT_MS = 30_000`（`core/src/mcp/index.ts:49,198`）——声明与否确实改变取值；`test_only_the_two_long_waiters_declare_a_timeout` 精确等于两个名字 |
| `_meta.timeoutMs` 真能盖过 30 秒 | 链路读通：`descriptor.ts:33,46-52` → `core/src/mcp/index.ts:198,266,278-281,329` → `core/src/tool/executor/timeout.ts:223,232`（无 `maxMs`）→ `adapters/src/mcp/index.ts:1124-1129`（`options.timeoutMs` 优先于 server 级） | 只读码，**没有 >30 秒的实跑**（impl_I6 的冒烟也没有），记在残余风险 |
| server 级 `timeoutMs` 只给本体那一个 | `askmcp.py:157-159`；本体握手、列工具也用它（`adapters/src/mcp/index.ts:493,790`），harness 走默认——起不来时不会白等 600 秒 | `test_only_the_tool_server_carries_a_server_level_timeout` |
| `protocolVersion:"legacy"` 不起探针 | `adapters/src/mcp/index.ts:2844` `if (mode === "legacy") return { mode };`，auto 才带 probe | 同函数的 auto 分支就是对照 |
| APPDATA / LOCALAPPDATA 的防御与注释一致 | 会话环境白名单透传（`zcode_launch_cfg.py:93-100`）；MCP 子进程环境是「继承的在前、`config.env` 在后」（`adapters/src/mcp/index.ts` 的 stdio `createTransport`）；锚点取 `%APPDATA%\frontend-console-shell\backend`（`app_state.py:266-271`），生产态没有别的覆盖口；`mcp_server.py:69-154` 确有「读不到锚点就 `Popen` 拉起工具」的逻辑 | 注释里三件事逐条找到了实现 |
| mklink 命令行注入与转义 | `zcode_launch_cfg.py:779` 整行自拼、路径加双引号、`/v:off`；`%VAR%` 展开靠建完核对指向（`:788-794`）；路径里不可能有 `"` | impl_I6 的元字符用例带变异自检（改成列表转义会红） |
| 路径遍历 | `remove_session_dir` 经 `session_dir` → `_check_sid`（`zcode_launch_cfg.py:140-145`），只许字母数字下划线连字符；`routes.py:1975,1982-1983` 的 `sid` 来自请求也过这一关 | `test_remove_session_dir_unlinks_links_and_never_follows_them` 里 `remove_session_dir("a/b") is False` |
| **删会话不会顺着 `.ssh` 链接删到用户真实文件** | 两层都成立：① `zcode_launch_cfg.py:854-865` 递归先拆链接，`_is_link`（`:815-824`）认重解析点属性、不押 `os.path.islink`，`_drop_link`（`:843-851`）对联接走 `os.rmdir`（只摘联接本身）；② Python 3.14 的 `rmtree` 用 `os.walk(followlinks=_walk_symlinks_as_files)`，联接被判成非目录、只 `unlink` 不下钻 | 对照：默认的 `os.walk` 会下钻联接（工程自己的注释 `data_hygiene.py:352-355` 同此），所以不走 `os.walk` 是对的；打包用的也是 3.14（`dist\前端控制台\_internal\python314.dll`，只读查看主工作区产物）。注意 `src/build.py:222,238` 的注释还写着 `python312.dll`，是既有的过期注释 |
| 数据目录迁移与清理不会顺着新加的联接走 | `data_routes.py:436-440,539-543`、`data_hygiene.py:101-104,359-362` 都按 `realpath` 剪枝；`app_state.py:168` 的测试沙箱清理走 `rmtree` | 迁移后联接不随迁，下次 `prepare_session` 自愈（`_entry_ssh_dir` 会重建） |
| 删目录前进程已收掉 | `routes.py:1908-1909` `s.close()` → `kill_proc` → `_zcode_drop` → `ZcodeClient.close`（`zcode_proto.py:293-316`，等退出、超时按进程树杀），同步完成后才到 `:1935` | — |
| 用户配置入口不误删真实文件、失败只告警 | 文件走「临时文件 + `replace_retry`」（`:341-359`），即使是硬链接也不会原地改到用户那份；`.ssh` 只在链接建不成时复制顶层小文件（`:797-812`）；任何异常被 `link_user_configs`（`:709,716`）接住，日志只带名字与异常类型（`_why`） | `test_user_entry_failure_only_warns` 断言令牌与密钥不进日志；变异自检 impl_I6 8/8 |
| skills 配置合并不伤用户条目 | `skills_repo.py:1041-1088` 只动 `skills.roots` 与 `skill` 段里本工程写的键；死条目按「技能根下一层 + `.disabled` / 残留后缀的原始写法」判；读不出来返回 `None` 一个字不写（`:1117-1123`） | 4 种坏样本用例（含空文件与 BOM 乱码）带对照；impl_I3 变异 31/31 |
| ZCode 那头真的按这份配置禁用 | 扫一层 `<根>/<目录>/SKILL.md`（`scan.ts:86`），`.disabled` 目录会被扫到所以必须写开关；禁用按 `resolve` 与 `realpath` 两种形态比路径、区分大小写（`skills/index.ts:240-265`）；`skills.roots` 只认用户级（`schema.ts:201-208`） | 键与 `skills.roots` 用同一个 `os.path.abspath(skills_dir)` 前缀拼，形态必然一致 |
| fork 只清了这张表、没有副作用 | 非测试源码里 `createStaticProviderEndpointRoutingPort` 的唯一实现就是这个文件，三个入口都经 `endpoint-routing-edition/index.ts` 转调；表空 → `resolve()` 恒返回 `{routed:false, url}` → `provider-endpoint-routing-fetch.ts:26-28` 原样放行，`HTTPS_DEFAULT_PORT` / `ROOT_PATH` 仍被使用 | `dist/zcode.cjs` 第 212051 行 `GATEWAY_PATH_BY_ENDPOINT = /* @__PURE__ */ new Map([]);`；四个特征串在 `zcode.cjs` 与 `.map` 里计数都是 0（impl_I5 记了旧 dist 上同样的 grep 能报出命中，本轮没有旧 dist 可复核）；31,927,134 字节、sha256 `78a0894e38737fdc7e480719ebcf0a9844739fc17c2aa76420f11c22d31e01a7`，与 impl_I5 一致 |
| fork 的测试同步正确 | `adapters/tests/official-coding-plan-gateway.test.ts` 全是行为断言：`resolve` 的返回值、底层 fetch 收到的 `input` / `init` 是同一引用、本地网关只收到预热那一拍（带对照） | impl_I5：恢复表后 7 条变红；本轮未跑 |
| bridges 引导词没有误伤 | 返回正文只动了最后一条（`bridges.py:28-29`），前 6 行与 HEAD 逐字相同；正文点名的工具名在 ZCode 里都在（子代理工具对外名就是 `Task`，`core/src/tool/handlers/agent.ts:365`；`NotebookEdit` / `MultiEdit` 在 `provider-visible-order.ts`） | `test_the_ask_bridge_still_routes_every_question_through_our_own_tool` 逐句对照 |
| 新注释不带来历坐标、不带内网标识 | 范围内产品源码 grep `I[1-6]\b|§|审计轮次|内网|lanzi`，命中的两处是 HEAD 既有的行 | 同一条 grep 在 `ask_mcp.py:197` 报出既有的「审计 §一.3」——它会报 |

## 对实施报告自述的对账

本轮是首轮，没有上一轮审计发现可对账；这里逐条核对三份实施报告里与本范围有关的自述。结论用「属实 / 部分属实 / 不属实」。

| 自述 | 出处 | 结论 | 依据 |
|---|---|---|---|
| 协议条目不能带 `type`，按源码办 | impl_I3 §0.1-1 | 属实 | strict schema，见上表 |
| 超时取 1000000 而不是 900000 | impl_I3 §0.1-2 | 属实 | 最坏耗时都小于 1000 秒 |
| 「`_ask_mcp_cfg_path()` 行为不变」 | impl_I3 §1 | 属实，但它没有说这条路已经没人走 | `src/` 下零调用点（P3-1） |
| 隐藏清单覆盖「同步被中断留下的暂存 / 旧副本」；「本工程只会写出 `.disabled` 与 `.fc-tmp-` / `.fc-old-`」 | impl_I3 §2.2；`skills_repo.py:1031` | 部分属实 | 只覆盖 `doc_tools` 的命名，技能仓库自己的 `.old-` / `.tmp-` 不在内（P2-1） |
| 死条目清理只认本工程写的键 | impl_I3 §2.2、§5 | 属实 | `merge_zcode_user_config` 逐分支读过 |
| 运行中的 ZCode 会话若也写 `config.json`，读-改-写可能互相覆盖 | impl_I3 §6-9 | 属实，已知限制 | 另有与删会话的并发（P2-3）它没列 |
| 表已清空、dist 已重建、实物验证 | impl_I5 §1、§5 | 属实 | 哈希、字节数、dist 内的空表都对得上 |
| 「未 commit（该目录在 worktree 里本就是未跟踪目录）」 | impl_I5 文首 | 属实但不完整 | 没说 `dist/` 是被 `.gitignore` 忽略的——提交后也进不去（P1-1） |
| 重建全链 18 个工作区项目 | impl_I5 §4 | 未核 | 本轮不构建 |
| `.gitconfig` / `.git-credentials` / `.npmrc` 存在才复制；`.ssh` 链接优先、联接、再复制；失败只告警 | impl_I6 §1、§2-3 | 属实 | `zcode_launch_cfg.py:688-812` 逐行读过 |
| 「Python 3.8 起 `rmtree` 自己不进目录联接」 | impl_I6 §6.3 | 属实（3.14 上读过源码） | 打包用的也是 3.14；产品没有押这一条 |
| 删会话把 ZCode 会话目录一并删了、没有顺着 `.ssh` 动真实目录 | impl_I6 §4.2 P9 | 属实 | 读码结论一致 |
| 「任务 3 已核实：`prepare_session` 调了 `sync_zcode_user_config`」 | impl_I6 §5 | 属实 | `zcode_launch_cfg.py:923,649-660` |
| 孤儿会话目录没有启动清扫；`.npmrc` / `.git-credentials` 是复制件 | impl_I6 §8-5、§8-9 | 属实，已知限制 | 本轮补了两条会留下孤儿的路径（P2-2、P2-3）与一处清不到的地方（P2-4） |

上一轮没有判错的地方需要更正。

## 未覆盖范围

- **`session.py`、`zcode_proto.py`、`zcode_translate.py`、`zcode_conn.py` 的主体**（I1 / I2 的范围）没有审，只读了与本层相接的几处。
- **`zcode_launch_cfg.py` 的 provider 配置生成、自检器、档位映射**（含 I6 改的模型规则键序）没有审；文件头到 660 行只是为了看上下文读了一遍。
- **`tests/test_zcode_launch_cfg.py` 的 I1 段**（1–243 行与 511–805 行）没有审。
- **`_meta.timeoutMs` 没有实跑**：只读码核实了机制，没有让一个工具调用真的等过 30 秒。
- **ZCode 给 AI 工具子进程的环境**：`cli/src/env.ts` 有一套 `buildZCodeToolEnvPassthroughEnv`，AI 浏览器引导词让模型去读环境变量 `FC_BACKEND_URL`，它到不到得了 AI 的 shell 没有核（属 I2）。
- **fork 的其余外发通道**：只审了改写表这一处；遥测、内置表的远端刷新、coding-plan 密钥校验（`adapters/src/auth/coding-plan-api-key.ts`）对本工程的 `standard-personal` + `api-key` 提供方是否触发，没有审。
- **`mcp_server.py` 本体**没有改动也没有审，只核了启动方式与 `claude_default.py:393-399` 一致。
- **vendor/zcode 的入库范围**：7354 个可入库文件里有没有大文件、内网标识，对外版零残留守卫扫不扫 vendor，没有核。
- **ZCode 存储目录随会话增长的具体清单**（P2-4）没有实测。
- **数据目录迁移后的私有 home**：只读了迁移代码的剪枝，没有推演迁移途中活会话的行为。

## 残余风险 / 需用户裁定

**需用户裁定**

1. **P1-1 按什么口径处理**：后果是凭据外发，只是条件（非 fork 构建落到候选位）在本机尚未成立。按 P0 口径处理也站得住。
2. **清过表的 `zcode.cjs` 进不进仓库**（32MB；`.map` 59MB 可以不进），还是只靠运行期自检加打包步骤。
3. **`vendor/zcode` 怎么入库**：源码 7354 个文件，AGENTS.md 要求逐文件点名。
4. **harness 会话不再带用户级 MCP**（codegraph 等）：impl_I3 §0.3 已经提出，协议下发是整体替换、私有 home 里没有用户的 `mcp.servers`，用户自己配的 MCP 在 harness 会话里全部消失。这是用户可见的变化。
5. **`.ssh` 是活链接**：yolo 会话里的 AI 经它能写用户真实的 `~/.ssh`；建不了链接时退成复制，私钥多一份留在会话目录。impl_I6 §8-9 记了，形态是任务原话定的。
6. **P2-1 的 `installed()` 是否一并过滤 `.old-` / `.tmp-`**；**P2-4 归哪一块做**。
7. **P3-1 的 `_ask_mcp_cfg_path` 留还是删**；impl_I5 的两条遗留（`api.z.ai` 那条表项一并清空；设计文档 `provider-endpoint-routing.md` 是否跟随）仍挂着。

**残余风险**

- 打包与下载通道还没接 zcode（`build.py`、`catalog.py` 无条目）：现在打出来的安装包里没有 `zcode.cjs`，装上之后 harness 会话全部起不来——是清楚的失败，不会外发。接的时候必须指向 fork 产物并带校验值。
- 两个 MCP 子进程继承的是私有 HOME：`mcp_server.py:80` 按 `expanduser("~/Desktop/前端控制台.exe")` 找桌面快捷方式的那一个候选会落空（只在「工具没开、自动拉起」的兜底路径上才有影响）。
- Agent Teams 的每个成员会话各有一份私有 home，也就各有一份 `.npmrc` / `.git-credentials` 的复制件；成员会话随负责人删除而级联删除。
- 引导词指纹 `_bridge_fp` 不含 ask / confirm / AI 浏览器桥（既有，impl_I3 遗留 4）：改了这几段词，活会话不会自动换新词。
- ZCode 首启往 `data\zcode\storage` 种约 35MB 并访问官方 CDN（impl_I6 遗留 7），离线环境没有验证。
- `tests/test_ai_browser.py::test_ai_browser_brief_is_injected_into_every_session` 是源码字符串比对式的（I2 / I6 改的，不在本范围的文件里）；按审计规范它不算行为证据。

## 好活点名

- **`_meta.timeoutMs` 走工具级、不走 server 级**：harness 的握手仍是默认超时，起不来能快点判死；1000000 是按「等待上限 + 首尾请求」算出来的，不是拍脑袋。
- **`remove_session_dir` 不押标准库的内部行为**：先递归拆链接再删树，`_is_link` 认重解析点属性；impl_I6 明知「只拆顶层」在本机是等价变异，仍把递归留作第二道保险并如实写明。
- **联接命令行整行自拼 + 建完核对指向**：`%VAR%` 展开与不带空格的 `&` `^` 都被兜住，测试先证明普通路径上建得了再验元字符路径，变异自检发现第一条写法没有牙之后改掉了。
- **skills 合并的克制**：读不出来一个字不写；死条目只认本工程写的键，后缀按原始写法判、只差大小写的不动；impl_I3 自测抓出「死条目清理从不生效」并写进了报告。
- **协议条目按源码办而不是照任务描述写**，并用 `"type" not in s` 钉住；两处挂法共用一份规格，`create` / `resume` / 回退 `create` 三处都带清单。
- **fork 的测试是真行为断言**：本地网关先预热证明它会记账，再断言官方端点那一拍没落到它身上。
- **三份实施报告把「没实测的」逐条列了出来**（`_meta.timeoutMs` 真进程、`legacy` 不起探针、DeepSeek / Kimi 实跑），没有把读码结论写成实测结论。

## 自验基线

- 未运行任何测试（任务指令：不跑全量、不改源码；本轮全程只读）。
- 实际执行过的只读命令：`git status / diff / check-ignore / ls-files / rev-parse`、Read / grep / sed、只读打印本机 Python 3.14 的 `shutil` 与 `os` 模块源码（`python -I`，不写盘）。
- impl_I3 / I5 / I6 报告的测试结果（55 / 14 / 102 等）本轮**未复核**。
- 审计规范 §11 点名的守卫（`test_core_plugin` / `test_plugin_contract` / `test_backend_import_all` / `test_import_targets_exist` / `test_capability` / `test_server_is_pure_assembly` / `test_role_*` / `test_ui_action_contract`）本轮**未运行**；impl_I6 §6.2 记了一批是绿的、`test_role_smoke` 有 2 条红（根因写在 worktree 的 `.git` 是文件）。
