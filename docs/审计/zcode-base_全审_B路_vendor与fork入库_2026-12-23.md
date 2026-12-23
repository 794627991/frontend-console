# 全审 B 路审计报告：vendor/zcode 入库合规与 fork 改动（HEAD `a7e2b924`，v4.1.0-a801）

- **git 版本**：`a7e2b924`（v4.1.0-a801），分支 `zcode-base`；被审提交 `f1bee39e`（v4.1.0-a797「vendor/zcode 完整源码 + 清空官方端点改写表 + zcode.cjs 产物随工程入库」），相对基线 `92a83700`
- **审计日期**：2026-12-23
- **行号基准**：全部取**提交时点 HEAD `a7e2b924`**（`git show HEAD:<path>` / `git ls-files -s` / `git check-ignore`）。工作区虽有一批未提交改动（I4 阶段），但 `git diff HEAD --stat` 对 `vendor/zcode`、`src/harness/zcode_conn.py`、`tests/test_zcode_conn.py`、`vendor/zcode/apps/zcode-cli/.gitignore`、`前端控制台.spec`、`tools/editions.py`、`src/build.py`、`src/res/catalog.py` 均无输出——本报告行号在当前工作区同样有效
- **审计方法**：白盒只读。`git ls-files / show / cat-file / check-ignore / check-attr / log / rev-list / count-objects / grep`、Read、`python -I`（只做字节比对，不导入工程、不写盘，临时文件落 `D:\AI_PROJECT\test\`）。与上游参照 `D:\AI_PROJECT\zcode`（v4.2.0，提交 `82a618d4`）做了**全量逐文件对比**。未跑 pytest、未构建、未起任何进程、未 git add/commit/checkout
- **范围**：`vendor/zcode` 全部 7357 个入库文件 + 与 fork 有关的工程文件（`前端控制台.spec`、`src/build.py`、`src/res/catalog.py`、`tools/editions.py`、`tests/test_trim_internal_features.py`、`src/harness/zcode_conn.py`、`tests/test_zcode_conn.py`）。第 1 轮报告「未覆盖范围」点名的「vendor/zcode 的入库范围：7354 个可入库文件里有没有大文件、内网标识，对外版零残留守卫扫不扫 vendor」是本轮主目标；前轮已核的运行期自检、产物守卫、.gitignore 放行按「提交时点」复核

## 结论

**P0 = 0，P1 = 0，P2 = 1，P3 = 0。PASS**（P2 不阻塞；其处置口径需用户裁定，见 P2-1 与「需用户裁定」第 1 项）。

入库本身是干净的：fork 相对上游 v4.2.0 的全部差异只有 6 个源文件 + dist 三样，逐文件对比零夹带；`dist/zcode.cjs` 入库 blob 与工作区产物逐字节同（sha256 `78a0894e…31e01a7`），四条旧特征串 0 命中、空表标记在；无真实凭据、无 `lanzi`、无 node_modules / .map / 锁文件泄漏入库；`.gitignore` 放行三样在提交时点成立。

唯一一条 P2：**打包 spec 的 datas 收整个 `vendor/` 目录，a797 之后 `vendor/zcode`（118.5MB，含上游自带的「内网」字样 16 个文件、`10.0.0.100`、跨平台预编译归档约 25MB）会整树进安装包，而对外版零残留守卫与裁剪链都只扫 src/web/ico/skills/README 五处工程自有目录，不会拦也不会裁**。上游自带字样算不算「内网标识」是口径问题，需用户裁定；体积膨胀是确定后果。

## 发现明细

### P2-1【已证实】打包 spec 会把 vendor/zcode 全量带进安装包，而对外版零残留守卫与裁剪链都不扫 vendor——包里将出现上游自带的「内网」「10.0.0.100」等字样与约 25MB 跨平台归档，守卫不报

- **位置**：`前端控制台.spec:21`（`datas=[('web','web'), ('ico','ico'), ('vendor','vendor'), ('README.md','.')]`）；`tools/editions.py:221`（`PACKAGE_ROOTS = ("src", "web", "ico", "README.md", "skills")`）、`:339-364`（`source_items` 源码树预演只扫这五处 + electron 壳清单）、`:101-109`（`trimmed_rel_paths` 只裁 `src/lanzi`、`web/js/lanzi`、`ico/lanz.png`、`web/style/lanzi.css`）；`src/build.py:463`（真包守卫 `editions.marker_hits(editions.package_items(app_dir))`，同样只扫 `PACKAGE_ROOTS`）、`:435-440`（`_trim_edition_paths` 只清 `trimmed_rel_paths`）
- **证据**：
  - `spec:21` 的 datas 把项目根 `vendor/` 整目录收进包（`_internal/vendor/`），唯一过滤是 `spec:135-139` 的 luckysheet 防线，对 `vendor/zcode` 无任何过滤；`spec:126` 注释自己写明「datas 里的 ('vendor','vendor') 会整个目录收进包」。`vendor/zcode` 里无 MZ 头文件（exe/dll/node/so 计数 0），不会被 PyInstaller 平铺改判，布局不受影响——整树原样进包
  - `vendor/zcode` 内网字样实测：`git grep -l '内网' -- vendor/zcode` = 16 个文件（如 `packages/shared/src/intranetProbe.ts`、`apps/zcode-cli/docs/design/v2/sea-cross-target-packaging.md:69`「内网依赖源」）；`git grep -n '10\.0\.0\.100'` 命中 `apps/zcode-cli/scripts/download-glm.sh:10`（`INTRANET_MACHINE_HOST="${INTRANET_MACHINE_HOST:-10.0.0.100}"`）与 `apps/zcode-cli/docs/design/v2/sea-smb-upload.md:46,91`；`lanzi` 0 命中
  - 大于 1MB 的入库文件里，`dependencies/native-search/` 下有 18 个 ripgrep / ugrep / bfs 的 **Linux/macOS/Windows 三平台预编译归档**（tar.gz/zip，单个 1.9–2.2MB，合计约 25MB）——上游构建期资产，包里每个平台形态都带全
  - 守卫范围核实：`tests/test_trim_internal_features.py:1239-1251`（`test_codename_only_in_wiring`）与 `src/build.py:460-463` 的预演/真包两道标识检查都经 `editions.source_items` / `package_items`，二者只产五处工程自有目录的文件；`editions.py:218-220` 注释明确登记了豁免口径：「守卫只扫它们：……第三方库……有同名巧合也不关我们的事」
- **后果**：从含 `vendor/zcode` 的树（本 worktree、合流后的主仓）打包时，安装包固定多带 118.5MB 原始字节（NSIS 压缩后估 +40–70MB），其中约 25MB 是与目标平台无关的构建期归档；打**对外版**时，包内 `_internal/vendor/zcode/**` 能搜到「内网」二字（16 个文件）与 `10.0.0.100`，而零残留守卫（预演 + 真包两道）按登记口径都不扫 vendor，不会拦——与 `tools/editions.py:51-54` 写的「对外版包里这两个字零出现」的字面口径相抵触，是否违反取决于「上游自带字样算不算工程内网标识」的裁定
- **修法**：三选一，需用户裁定——(a) 在 spec/build.py 对 `vendor/zcode` 做进包瘦身（只带 `packages/cli/dist/` 三样 + 运行期确需的目录，剥离 docs / .agents / scripts / `dependencies/native-search` 归档），同时把瘦身钉进守卫；(b) 显式登记「vendor/zcode 属第三方豁免、不进守卫也不瘦身」，把 `editions.py:51-54` 的「零出现」口径改窄到工程自有文件；(c) 对外版整个裁掉 `vendor/zcode`、包形态改走 `offline_assets` 通道（需先接 catalog）。在裁定之前，任何对外版打包都不应从含 vendor/zcode 的树上进行

## 大文件清单（入库文件 > 1MB，共 16 个，合计约 62MB）

| 大小 | 文件 | 用途推断 |
|---|---|---|
| 30.45MB | `apps/zcode-cli/packages/cli/dist/zcode.cjs` | fork 构建产物（运行期基座，入库是本提交的目的） |
| 3.31MB | `apps/zcode-cli/packages/cli/dist/THIRD-PARTY-NOTICES.md` | 第三方声明（CLI 分发形态要求，放行名单点名） |
| 3.31MB | `THIRD-PARTY-NOTICES.md`（vendor/zcode 根） | 同一份的源码树副本（上游结构自带，双份重复 6.6MB） |
| 2.18MB | `dependencies/native-search/ripgrep-v14.1.1-1/…-x86_64-unknown-linux-musl.tar.gz` | 上游构建期归档（Linux musl） |
| 1.92MB | `dependencies/native-search/ripgrep-v14.1.1-1/…-x86_64-pc-windows-msvc.zip` | 同上（Windows） |
| 1.91MB | `dependencies/native-search/ripgrep-v14.1.1-1/…-aarch64-unknown-linux-musl.tar.gz` | 同上（Linux arm64） |
| 1.82MB | `packages/core/src/tool/handlers/generated/bash-command-registry.ts` | 上游生成的命令登记表（源码） |
| 1.78MB | `dependencies/native-search/ripgrep-v14.1.1-1/…-aarch64-pc-windows-msvc.zip` | 构建期归档（Windows arm64） |
| 1.77MB | `dependencies/native-search/ripgrep-v14.1.1-1/…-x86_64-apple-darwin.tar.gz` | 构建期归档（macOS x64） |
| 1.65MB | `third-party/inventory.json` | 上游第三方清单 |
| 1.60MB | `dependencies/native-search/ripgrep-v13.0.0-10/…-x86_64-apple-darwin.tar.gz` | 旧版 ripgrep 归档（macOS） |
| 1.57MB | `dependencies/native-search/ripgrep-v14.1.1-1/…-aarch64-apple-darwin.tar.gz` | 构建期归档（macOS arm64） |
| 1.49MB | `scripts/architecture/upstream-snapshot.json` | 上游架构快照 |
| 1.42MB | `dependencies/native-search/ugrep-v7.8.4-1/…-x86_64-unknown-linux-gnu.tar.gz` | 构建期归档（Linux） |
| 1.39MB | `dependencies/native-search/ripgrep-v13.0.0-10/…-aarch64-apple-darwin.tar.gz` | 旧版归档（macOS arm64） |
| 1.37MB | `dependencies/native-search/ugrep-v7.8.4-1/…-aarch64-unknown-linux-gnu.tar.gz` | 构建期归档（Linux arm64） |

其余 17 个 0.5–1MB 的同类构建期归档（bfs / ugrep / ripgrep-v13 的其余平台形态）未逐个列出。二进制/可疑形态盘点：**无 node_modules、无 .map、无 exe/dll/node 等 MZ 头文件**；锁文件只有 `pnpm-lock.yaml` ×2（上游原样）；归档 18 个 tar.gz/zip、pdf 3 个、png 1 个（均为上游测试 fixture）；`xlc/xlb/xba/xcu` 24 个是 LibreOffice 配置 fixture（上游原样）；cjs 8 个中 7 个是上游脚本/测试 fixture，`dist/zcode.cjs` 是放行的产物本体。

## 已核查无问题

| 项 | 结论与手段自检 |
|---|---|
| **fork 改动面（核心项）** | 与上游 `D:\AI_PROJECT\zcode`（v4.2.0，`82a618d4`；fork 的两份 package.json 版本 `4.2.0`/`0.18.4` 与上游一致，基线对上）全量逐文件对比：共同文件 7354 个中，6463 个只有 CRLF→LF 行尾差（根 `.gitattributes` 的 `* text=auto eol=lf` 所致），**真内容差异只有 6 个文件**：① `packages/adapters/src/model/official-coding-plan-gateway.ts:8-12`——表清成 `new Map<string, string>([])` + 「【本 fork 已修改】」注释带用户拍板短语，函数体逐行同；② `packages/adapters/tests/official-coding-plan-gateway.test.ts`——配套测试镜像改写（断言 `routed:false`、官方端点不出网），第 1 轮已核是行为断言；③ `apps/zcode-cli/.gitignore`——`dist/` 改放行三样 + 注释；④ `.npmrc`——registry 改 `registry.npmmirror.com`（符合「全部走国内镜像」纪律）；⑤ `package.json`——删 `"prepare": "husky && pnpm build:cua"` 与 4 条 `patchedDependencies`（radix/wdio/@arms，指向被裁掉的上游包的 patch，不删则 `pnpm install` 因 patch 文件缺失而失败，属配合裁包的必要改动）；⑥ `pnpm-lock.yaml`——对应 lock 解析差异（fork 少 12787 行=被裁上游包的条目，fork 独有 57 行全是 optional 依赖/patch_hash 形态的解析结果）。fork 独有文件仅 dist 三样。**无夹带**。手段自检：同一套对比在上游树上能报出差异（上游 `official-coding-plan-gateway.ts` 的两行表条目、两个测试差异都如实报出） |
| **dist/zcode.cjs 入库 blob** | `git show HEAD:…dist/zcode.cjs | sha256sum` = `78a0894e38737fdc7e480719ebcf0a9844739fc17c2aa76420f11c22d31e01a7`、31,927,134 字节——与第 2 轮工作区时点、impl_I5 的记录完全一致，**入库未被 eol 规范化改写**。blob 内四条旧特征串（`ultra-zai/anthropic/v1/messages`、`ultra/anthropic/v1/messages`、`open.bigmodel.cn:443/api/anthropic/v1/messages`、`api.z.ai:443/api/anthropic/v1/messages`，即 `zcode_conn.py:44-49` 的 `_UPSTREAM_REWRITE`）各 0 命中；空表标记在 blob 第 212051 行 `GATEWAY_PATH_BY_ENDPOINT = /* @__PURE__ */ new Map([])`，与 `_FORK_EMPTY_TABLE` 正则的两种容忍形态吻合。手段自检：同一 `grep -c -F` 对自拼坏样本报 1 |
| **入库树里的特征串** | 全部 7357 个入库文件 `git grep`：`ultra-zai/anthropic` 仅 1 个文件命中——`apps/zcode-cli/docs/design/v2/model/provider-endpoint-routing.md`（上游设计文档，讲改写机制本身）；源码与 dist 均 0。运行期自检只读 dist blob（`zcode_conn.check_fork_build`），文档字样不影响判级 |
| **provider/zcode-builtin.json 入库行尾** | blob 295,214 字节、CRLF=0；工作区 304,989 字节、CRLF=9,775；`blob == 工作区去 CRLF` 成立——入库正是工作区内容的 LF 规范化版，**除行尾外零差异**；消费方是 `JSON.parse` 后重序列化（第 2 轮已核 `zcode-builtin-provider-config-materializer.ts`），行尾变化无行为影响。表内容是上游内置 provider 模板（Z.ai Coding Plan 等公开厂商端点），非凭据 |
| **.gitignore 放行（提交时点）** | `git show HEAD:vendor/zcode/apps/zcode-cli/.gitignore`：`**/dist/` + `!packages/cli/dist/` + `packages/cli/dist/*` + `!packages/cli/dist/zcode.cjs` + `!packages/cli/dist/provider/` + `!packages/cli/dist/THIRD-PARTY-NOTICES.md`。`git check-ignore` 实测：三样 NOT-ignored；`zcode.cjs.map`、假想的 `dist/anything-else.js`、`dist/extra/dist2.js` 均 IGNORED。父目录否定回子文件的写法正确：先把 `packages/cli/dist/` 目录自身从 `**/dist/` 里摘出（否则 git 不进目录、子规则全无效），再用 `dist/*` 忽略一层内容后否定三个具体目标。dist 下入库的正好只有三样（`git ls-files …/dist/`）。工作区 .gitignore 与 HEAD 无 diff，check-ignore 结果对提交时点有效 |
| **运行期自检与产物守卫（提交时点）** | `src/harness/zcode_conn.py` 与 `tests/test_zcode_conn.py` 在 HEAD 与工作区逐字节一致（`git diff HEAD --stat` 为空）；守卫测试 `test_the_real_dist_in_this_worktree_is_a_fork_build` 在 HEAD 的 `tests/test_zcode_conn.py:210` 存在。第 2 轮复核节对这两样的结论在提交时点原样成立，本轮不重做 |
| **二进制归档入库完好** | 抽查 `bfs-v4.1.1-1-x86_64-apple-darwin.tar.gz` 与 `ripgrep-v14.1.1-1-x86_64-pc-windows-msvc.zip`：入库 blob 与上游文件逐字节 identical——`text=auto` 的二进制检测把它们跳过了，归档未被行尾规范化损坏 |
| **敏感信息** | 高置信模式（`sk-` 长串、`BEGIN … PRIVATE KEY`、`ghp_`/`AKIA`/`xox*`/`glpat_`、字面量长值 secret/token 赋值）扫描：无真实凭据。命中的全是非凭据——`sk-` 命中是 `task-list…` 之类普通词；唯一私钥块在 `packages/shared/src/feedback-privacy/contract.example.ts:20`，是脱敏测试的 `FAKE_SECRET` 占位（行注释自证）；token/secret 字面量集中在 9 个 tests/ 文件的 fixture（`explicit-secret-0123456789` 等明显假值）；`ghp_…` 是 error-sanitizer 测试的假令牌；`.env.template` 只有 `BIGMODEL_API_KEY=xxx` 占位。无 .pem/.key/.env 实值/id_rsa 等凭据文件入库。手段自检：各模式对上游树（含旧表）能报出命中 |
| **vendor 内无工程内网代号** | `git grep -i 'lanzi' -- vendor/zcode` 0 命中（铁律「lanzi 只许在接线处」——vendor 里连接线处都没有）；`.internal`/`.corp`/`.intranet` 0 命中，`.local` 命中全是上游 localhost 判定逻辑与 `.env.local` 忽略规则 |
| **仓库健康** | `git count-objects -v`：pack 共 228.31 MiB（含主仓全部历史）。a797 新增 vendor blob 6,934 个、原始 113.1MB（文本为主，pack 压缩后实际增量明显更小）。定性：一次性引入对 clone/pack/grep 有可感知但可接受的代价；入库树无符号链接、无嵌套 .git（`git ls-files` 全部为普通 blob，无 mode 120000/160000） |
| **AGENTS.md vendor 布局纪律** | `vendor/zcode/` 是 `vendor/<库名>/` 形态，根下无散落文件 |

## 对既有结论的对账（第 1/2 轮 → 提交时点）

| 前轮结论 | 本轮判定 | 依据 |
|---|---|---|
| 接线 P1-1 三件修复（运行期自检、真实产物守卫、.gitignore 放行） | **已修，提交时点仍成立** | 见「已核查无问题」三行 |
| 第 2 轮残余风险「现在打包产物里没有 zcode.cjs，装上之后 harness 会话全部起不来」 | **部分过时（更正）** | `前端控制台.spec:21` datas 收整个 `vendor/`——a797 起仓库保证 `vendor/zcode` 在场，打包产物会带 `_internal/vendor/zcode/apps/zcode-cli/packages/cli/dist/zcode.cjs`，恰是 `zcode_conn.py:68` 第一个候选位；配套 node 走 `runtime\node`（spec:169-186）或 PATH。「从**不含** vendor/zcode 的树打包（如未合流的旧主工作区）仍然没有 zcode.cjs」这半句仍成立 |
| 第 1 轮「未覆盖范围：vendor 入库范围、零残留守卫扫不扫 vendor」 | **本轮已覆盖** | 即本报告主体；答案是「守卫不扫 vendor」→ P2-1 |
| 第 2 轮残余 5「provider/ 是整目录放行」 | **沿用，仍成立** | `!packages/cli/dist/provider/` 目录级放行，现下只有 zcode-builtin.json；将来放入其它文件也会随提交走 |
| 第 2 轮残余 6「压缩产物会被自检拒」 | **沿用，仍成立** | `zcode_conn.py:42-43` 只容忍空表标记两种形态；与本轮无关的既有结论，未重核 |

## 未覆盖范围

- **未构建**：fork 源码树能否从裁剪后的 workspace（缺 packages/desktop、ui、web、services 等上游包）完整重建 `zcode-cli`，只按 pnpm-lock 与 package.json 的同步改动推断，未实跑构建（任务指令禁止构建）。
- **未跑任何测试**：第 1/2 轮报告与实施方记录的测试通过数、变异自检（含 `test_the_real_dist…` 与 impl_I5 的恢复表变红）均未复核；本轮只核了 HEAD 时点这些测试存在且源文件未漂移。
- **上游归档的运行期消费关系**：`dependencies/native-search/` 的 18 个归档在 zcode.cjs 运行期是否被读取（还是纯构建期资产）未核实——只影响 P2-1 的瘦身方案选择，不影响判级。
- **electron 壳（app.asar）侧**：`electron/package.json` 与 `electron-builder.public.json` 的 files 清单是否引用 vendor 未逐条展开（`editions.shell_files` 只展开 electron/ 下清单，vendor 不在其内，风险面在 spec 的 PyInstaller datas 一侧，已审）。
- **`official-coding-plan-gateway` 的三个调用入口**（`endpoint-routing-edition/index.ts` 转调链）：第 1 轮已核（表空 → `resolve` 恒原样放行），本轮以「fork 与上游 v4.2.0 除 6 文件外逐字节同」覆盖了同一事实，未重走调用链。
- 工作区未提交改动（I4 阶段的 `src/harness/*` 等）不属本报告范围，仅核对了其与 vendor/fork 相关文件零交集。

## 残余风险 / 需用户裁定

1. **P2-1 的口径**：上游 ZCode 自带的「内网」字样、`10.0.0.100`、内网依赖源描述随 fork 入库、随包分发——算不算违反「对外发布的，所有内网的必须一个不留」？vendor/zcode 算「第三方库」还是「工程自己的文件」？裁定后按 P2-1 修法 (a)/(b)/(c) 之一办理。
2. **对外版打包前置条件**：在 P2-1 处置之前，对外版不应从含 `vendor/zcode` 的树上打包（本 worktree、合流后的主仓都算）。
3. **从旧主工作区打包**：主工作区目前没有 `vendor/zcode`，打出来的包没有 zcode.cjs，harness 会话起不来（第 2 轮残余风险在那一侧仍成立）——worktree 合流前不要从主工作区出包。
4. `provider/` 整目录放行（沿用第 2 轮残余 5）；`zcode.cjs.map`（约 59MB）留在工作区、被忽略，注意不要手工 `git add -f`。
5. fork 源码树的「可重建性」未验证（见未覆盖范围第 1 条）；在验证之前，`dist/zcode.cjs` 入库 blob 是唯一受支持的基座产物形态，运行期自检是最后防线。

## 好活点名

- **fork 改动克制到极致**：7354 个共同文件对上游 v4.2.0 只有 6 个真差异，每处都带「【本 fork 已修改】」标注，源码处还按纪律带用户拍板原话短语——对照上游逐文件比对零夹带，这比「自称只改一张表」硬得多。
- **.gitignore 的目录级否定写法正确**：先摘目录再否定内容的顺序（`**/dist/` → `!packages/cli/dist/` → `dist/*` → `!三样`）避开了「父目录被忽略则子规则全无效」的坑，`check-ignore` 三正三反全对。
- **空表标记与自检正则互相咬合**：真实产物第 212051 行的 `/* @__PURE__ */ new Map([])` 正是 `_FORK_EMPTY_TABLE` 两种容忍形态之一；四条旧串计数 0 有坏样本对照。
- **`.npmrc` 改 npmmirror** 符合「全部走国内镜像」纪律，且 pnpm-lock 同步改过，两处一致。

## 自验基线

- **pytest：未运行**（任务指令禁止）；**构建 / 起基座进程 / 联网：均未发生**；**git add/commit/stash/checkout：未发生**。
- 实际执行的只读手段：`git ls-files / show / cat-file / ls-files -s / check-ignore / check-attr / log / diff / rev-list --objects / count-objects / grep`（全部限定路径或仅跟踪文件）；Read；`python -I` 字节比对脚本（临时文件全部落 `D:\AI_PROJECT\test\b_route*`、`b_fork_files.txt` 等前缀，不在 C 盘；报告落盘后已清理）。
- 空结果自检记录：特征串 grep 的「0 命中」对自拼坏样本报 1、对上游树报出旧表；「无 MZ 头文件」用扩展名清单交叉验证；「fork 无夹带」的对比脚本在上游树上能报出全部已知差异。
- 本报告是本轮唯一写入文件（任务指定路径）。
