# 提交漂移核对审计报告（全审 A 路）：`92a83700..a7e2b924`（v4.1.0-a796~a801）

- **git 版本**：HEAD `a7e2b9242fa11e6c641226d3bd495ae92f9b7834`（v4.1.0-a801），分支 `zcode-base`；审计区间 `92a83700`（a795）..HEAD 共 6 提交
- **审计日期**：2026-12-23
- **行号基准**：除注明外取**提交时点**（`git show <hash>:<path>`）。与既有报告对照时注明版本：第 1/2 轮指纹是**工作区**（相对 92a83700，未入库）；第 3 轮指纹是 98001dca 时点；第 4 轮指纹是 a7e2b924 时点。工作区当前有并行会话在途改动，本轮一律不读工作区产品源码。
- **审计方法**：白盒只读。逐提交 `git show/diff` 建「内容 ↔ 已审指纹」对照（sha256 前 12 位 + 行数，`python -I` 只用标准库 hashlib）；差异块逐块读；用 `D:\AI_PROJECT\test\zcode-fix-f3\` 的三份副本（pre_f3 / baseline）独立重建第 4 轮的 F3/C2 增量链；`git fsck --dangling` 只读找第 2 轮工作区版本的悬空 blob；敏感内容用 `git grep -E` 扫 a796 文档与 a799 fixtures（命中片段截断查看，不整行打印）。
  **未跑 pytest、未起任何进程、未联网、未 `git add`、未改任何源码**。唯一写入是本报告与 `.temp\audit_a\` 下的取证脚本。
- **范围**：6 个提交的全部非 vendor 改动与 a797 的 vendor 提交信息一致性核对。派单写的 a798 括号内容（zcode_translate / session.py 改造）与实际不符——这两份在 **a799** 首次入库（a798 实际只有 8 个文件，见对照表），以 git 内容为准。

## 结论

**P0 = 0，P1 = 0，P2 = 0，P3 = 3。PASS。**

四轮已审内容与实际提交内容之间**不存在未被发现的产品源码增量**：

- a800（18 文件）与 a801（10 文件）的提交清单与第 3 / 4 轮报告「范围」一节**逐文件吻合，无一清单外文件**；两轮报告记的全部提交时点指纹（a800 十个文件、a801 五个文件）逐字节复验一致。
- a799 的 `session.py`（efe71c4d8e7d / 3592）三提交同一份**独立验证通过**；其相对第 2 轮工作区版的增量链（pre_f3 `4874ebdddbdf` → baseline `eceab8718fb2` → 提交 `efe71c4d8e7d`）三份指纹全部复验成立——增量被第 4 轮 F3/C2 审计完整覆盖，无漏网块（A→B→C 路径数学上覆盖全部变更）。
- a799 的 `zcode_translate.py`（efbaf4cc88d0 / 811）与 a798 的 `zcode_proto.py`（7fef5a6ca121 / 642）与第 2 轮工作区已审版**逐字节一致**。
- 第 2 轮已审工作区与提交之间仅有两处真差异：`zcode_conn.py` 的 3 行 docstring 改写（已逐行读，纯注释修正，见好活点名）与 `zcode_launch_cfg.py` 约 5 行增量（插入点在 746~908 区间，**本轮已把 700–940 区间全文补审，无发现问题**，见 P3-1）。
- 从未被任何一轮审过的 a799 增量——6 个既有测试文件的适配改动（±479 行）与 2 个事件 fixtures（134 行）——本轮已逐块读完，全部是「Popen/stdin 替身 → fake_zcode 假客户端」的测试基建迁移，断言是行为级的，无发现问题；fixtures 敏感扫描干净。
- routes.py / skills_repo.py / claude_conn.py / bridges.py 等接线层文件在 a799 时点**仍等于 92a83700 基线**（指纹复验），它们的全部改动在 a800 首次入库、被第 3 轮完整 diff 覆盖——**无「工作区审过但提交时被换掉」的内容**。

三条 P3 都是流程与留痕事项，不阻塞。

## 发现明细

### P3-1【已证实】a798 提交的 `zcode_launch_cfg.py` 含约 5 行未经任何一轮审计的增量，且第 2 轮工作区版无指纹副本可字节级重建——本轮以区间补审闭合

- **位置**：`src/harness/zcode_launch_cfg.py`，插入点在提交版（`b5f3830c`，f912dc50bc6a / 1114 行）的 746~908 区间某处
- **证据**：第 2 轮复审记的工作区指纹 a4d4c10159af / 1109 ≠ 提交版 f912dc50bc6a / 1114（差 +5）。第 2 轮报告引用的工作区行号与提交版实测对照：onexc `:908`→`913`（+5）、`_remove_tree_retry` `:920-932`→`925-937`（+5）、`_remove_session_data` 的 REPLACE_WAIT 段 `:989-992`→`994-997`（+5）、删前登记调用 `:1045`→`1050`（+5）——四个锚点一致 +5，插入点在 746~908 之间（`:747-751`→`753-757` 一处显示 +6，与 ±1 的手写行号误差不能区分）。第 2 轮版本无文件副本（`zcode-fix-f3` 只留了 session.py 与 zcode_conn.py）、`git fsck --dangling` 的 7 个悬空 blob 无一匹配 a4d4c10159af，故这 5 行**无法点认**。
- **后果**：无——本轮已把提交版 700–940 区间（`link_user_configs` / `_why` / `_entry_user_file` / `_entry_ssh_dir` / `_make_symlink` / `_make_junction` / `_checked` / `_copy_dir_files` / `_is_link` / `_same_dir` / `_link_kind` / `_drop_link` / `_drop_links` / 随会话删除注释块 / `_remove_tree` / `_remove_tree_retry`）全文补审，实现自洽、异常路径完整，无发现问题；插入量级被四个锚点钉死在 5（至多 6）行，全部落在已补审区间内。残留的不确定性只有「747 之前是否还有 ±1 行」这一点，见未覆盖范围。
- **修法**：流程项——每轮审计收笔时对被审文件记指纹的做法只覆盖了第 3/4 轮（提交时点），第 1/2 轮工作区版与全部测试文件没有留指纹，事后无法重建。后续轮次收笔时把被审文件指纹抄进报告头部（第 3/4 轮已是这么做的，保持即可），实施会话在审计收笔后继续改码的，改动文件在提交前补一次指纹对照。需用户裁定是否把「审计收笔后冻结被审文件直至提交」立为纪律。

### P3-2【已证实】a799 提交时点接线层尚未入库：单独取 a799 部署，会话能起但删会话/技能同步/桥文案的配套不在——分阶段提交的设计内中间态，a800 已补齐

- **位置**：a799（`d654e9dc`）树内的 `src/harness/routes.py`（18c6273d1a81 / 2824）、`skills_repo.py`（bf17f17d9d27 / 1604）——均与 92a83700 基线**同指纹**（本轮复验）；`claude_conn.py` 亦未改（基线 0307d39f1df8 / 170，a800 才到 9ea5bd56ecfe / 178）
- **证据**：`git diff b5f3830c..d654e9dc --stat`（排除 vendor）只有 11 个文件：session.py、zcode_translate.py 与 9 个测试/fixture——第 2 轮工作区审过的 routes / skills_repo / claude_conn 改动不在这批提交里，它们随 a800 首次入库（a800 diff 含三者，第 3 轮范围覆盖）。
- **后果**：a799 提交信息自述「会话层与事件翻译」，未声称接线完成，提交信息与内容相符；四提交在 09:56~10:48 连续落地，HEAD 完整自洽。唯一影响是有人单独 checkout a799 时 zcode 会话的删会话与技能同步不走新逻辑——一个已知的分层中间态，无用户在 HEAD 上可见的后果。
- **修法**：无需改代码。若希望每个提交独立可部署，属工作流取舍，需用户裁定；现状（分阶段连续提交、HEAD 完整）与工程「分阶段一口气做完」的工作流一致。

### P3-3【已证实】既有报告引用的行号在 HEAD 有两处系统漂移：`zcode_launch_cfg.py` 第 3 轮引用整体 +3，`skills_repo.py` 1177 行之后的引用 +6——后续对账需换算

- **位置**：a801（`a7e2b924`）对两文件的改动块：`zcode_launch_cfg.py` 在模块头 +1、`_ORDER` 表附近 +2（共 +3，全在 740 行之前）；`skills_repo.py` 在 `sync_zcode_user_config` 内 `@@ -1177,10 +1177,16 @@`（+6）
- **证据**（提交时点 → HEAD 实测，HEAD = a7e2b924）：第 3 轮引用 `zcode_launch_cfg.py:1004-1010`（`_retire_home`）→ HEAD 1007-1013；`:1023-1039`（删会话链）→ 1026-1042；`:1044-1056`（`_remove_session_tree`）→ 1047 起；`:897`（退避 0.5 秒）→ `_REMOVE_MAX_WAIT = 0.5` 在 900；第 3 轮引用 `skills_repo.py:1186-1196`（`sync_zcode_session_homes`）→ HEAD def 在 1192。同表可证不漂的引用：`zcode_launch_cfg.py:136-139`（`tool_root`，HEAD 137）、`skills_repo.py:1007`（锁）、`:1074-1086`（`retire_zcode_home`）、`:1138-1176`（`sync_zcode_user_config`）均原位；第 4 轮引用的 `session.py:654/674/676/678` 逐行吻合；第 3 轮引用的 `routes.py:1945/:1981-2000` 不漂（a801 未改 routes.py，指纹仍为 588e01d1b548）。
- **后果**：无——纯报告对账换算问题。规则一句话：a801 的改动只落在 `zcode_launch_cfg.py` 前部与 `skills_repo.py` 1177 行之后，凡第 3 轮（a800 时点）引用这两个文件的行号，前者 ≥740 的 +3、后者 ≥1177 的 +6；第 1/2 轮引用的工作区行号换算到 HEAD 是 `zcode_launch_cfg.py` +8（+5 入库 +3 a801）、`session.py` 不可换算（当时版本从未入库）。
- **修法**：无需改码。引用第 3 轮之前报告的 zcode_launch_cfg / skills_repo 行号复核时按上述规则换算，或直接按函数名重定位。

## 对照表：提交 ↔ 已审指纹（本轮独立复验）

| 提交 | 文件 | 提交时点指纹（本轮复验） | 已审基准 | 结论 |
|---|---|---|---|---|
| a796 | 14 个文档（AGENTS.md +10、docs/README.md、12 份新 md） | — | — | 纯文档 ✓；敏感扫描：8 处命中全是 `ta**sk-notification**` 误报，补扫 sk-ant/ghp/AKIA/私钥块/JWT 零命中 ✓；提交信息（五路调研/六路设计/C1 设计/待办/交接/两轮审计报告/worktree 纪律）与文件清单一致 ✓ |
| a797 | vendor/zcode 7357 文件（全部 A，无 vendor 外文件） | `zcode.cjs` 78a0894e3873… / 31,927,134 字节 = 第 2 轮记录 | 第 2 轮记同指纹 | 提交信息三项声称（完整源码+LICENSE/NOTICE、official-coding-plan-gateway.ts 在清单、zcode.cjs/`.gitignore`/zcode-builtin.json 入库）全部对上 ✓；清表与入库范围细节归 B 路 |
| a798 | `zcode_proto.py` | 7fef5a6ca121 / 642 | 第 2 轮工作区同 | **逐字节一致** ✓ |
| a798 | `zcode_conn.py` | 4397577e847f / 193 | 第 2 轮 82b1e71df3a5 / 192（pre_f3 副本复验） | 差异仅 1 处：模块 docstring 3 行（「产物是被忽略的构建物、不随提交走」→「vendor 下那份产物已不被忽略、可以随提交走；另两个候选位……在这里认」），本轮逐行读：纯注释修正、与 a797 的 `.gitignore` 放行配套 ✓ |
| a798 | `zcode_launch_cfg.py` | f912dc50bc6a / 1114 | 第 2 轮 a4d4c10159af / 1109 | 约 5 行未审增量，插入点 746~908；**本轮补审 700–940 区间全文，无发现问题**（P3-1） |
| a798 | `fake_zcode.py` | fc04874e7437 / 126 | 第 4 轮记同指纹 | 一致 ✓（且仅在 a798 改过一次） |
| a798 | conftest / test_zcode_proto / test_zcode_conn / test_zcode_launch_cfg | a40e0582983f/361、88c8e9462c06/661、fc544ffd8761/226、c4df0067f31c/1159 | 第 1/2 轮审过工作区版，**无指纹基准** | 无法核漂移（P3-1 根因）；前三个后续提交未再改（=HEAD）；test_zcode_launch_cfg 在 a801 的增量第 4 轮已审 |
| a799 | `session.py` | **efe71c4d8e7d / 3592，a799=a800=a801 三处相同** | 第 4 轮 F3/C2 链：pre_f3 4874ebdddbdf/3474（=第 2 轮，副本复验）→ baseline eceab8718fb2/3514（副本复验）→ 提交 | 三份副本与两轮声称指纹全部复验成立，增量无漏块 ✓ |
| a799 | `zcode_translate.py` | efbaf4cc88d0 / 811 | 第 2 轮工作区同 | **逐字节一致** ✓ |
| a799 | fixtures ×2 | a82a5a451d88/115、d2e434b0e779/19 | 从未审，**本轮已读** | 真实事件采样，敏感命中同为 task-notification 误报 ✓ |
| a799 | 6 个既有测试（session_launch ±401、claude_entry_mode ±32、ai_browser ±29、subagent_model_panel ±11、scheme_capacity ±3、v4stream ±3） | 998d83a073ac/1326 等 | 从未审，**本轮逐块读完** | 全部是替身迁移适配，断言行为级，无发现问题 ✓ |
| a799 | routes / skills_repo / claude_conn | =92a83700 基线 | 基线未动 | 改动全部随 a800 首次入库，第 3 轮完整覆盖 ✓ |
| a800 | 18 文件（产品 9 + 测试 9） | 10 个关键文件指纹全部复验：ai_browser ea1d01b122e8/1994、ask_mcp 8dae0578f039/347、askmcp 0d1b2fb307fb/193、bridges 5d555a8fbc72/240、claude_conn 9ea5bd56ecfe/178、routes 588e01d1b548/2843、team/mcp fb8067be36d7/289、chatctl d51498cdaac4/786、skills_repo f800c2294b9e/1820、zcode_launch_cfg f912dc50bc6a/1114 | 第 3 轮「范围」18 文件清单 | **清单逐文件吻合、零清单外；指纹全部一致** ✓ |
| a801 | 10 文件（产品 3 + 测试 4 + 文档 3） | zcode_launch_cfg eb58e99223c4/1117、skills_repo 8738fb4e9fa2/1826、data_routes 937440014ef9/831、test_zcode_translate 6e2f92c418d0/2585、fake_zcode fc04874e7437/126 | 第 4 轮「范围」10 文件清单 | **清单逐文件吻合、零清单外；指纹全部一致** ✓ |

## 已核查无问题

| 项 | 结论 |
|---|---|
| a800/a801 是否夹带清单外文件 | 无。`git diff --stat`（排除 vendor）与第 3/4 轮报告范围逐文件比对，数目与名单全同 |
| session.py 三提交同一份（第 4 轮声称） | 独立验证成立：三个 `git show` 的 sha256 前 12 位与行数逐一相同 |
| 第 4 轮 F3/C2 增量链是否可信 | 成立：pre_f3/baseline 两份副本的指纹与报告声称一致，A→B→C 路径覆盖全部变更，无「绕过 baseline 直达提交」的可能 |
| a799 树的会话层是否自洽（bridges 引用） | `session.py@a799` 引用的 `bridges.*` 全部在 `bridges.py@a799` 有定义（`_bridge_fp` 在其 :219）；缺的只是 a800 的接线层新增，属设计内分层 |
| a799 的 6 个测试文件改动（从未被审） | 本轮逐块读：Popen/stdin 替身 → fake_zcode 假客户端的系统迁移，断言具体（workspacePath/mode=yolo/modelId 剥后缀/toolDenylist/错误文案逐字/事件序列），无放水、无删断言 |
| fixtures 敏感内容 | 无真实密钥/令牌（命中为 task-notification 误报）；含 deepseek 公开 baseURL 的真实请求遥测，无隐私 |
| zcode_conn.py 的 docstring 差异 | 把第 2 轮工作区版里已过期的「产物不随提交走」声明修准，与 a797 放行 zcode.cjs 配套——**声明与实现重新对齐**，好活 |
| 第 1 轮→第 2 轮之间 core 层五文件的演进 | 第 2 轮以「修复 diff 当新改动审」覆盖（其范围 A/B 项），且第 2 轮指纹=最终入库版（proto/translate 逐字节一致佐证），链路闭合 |
| worktree 在途改动 | 全程未读工作区产品源码、未受影响；报告指纹全部取自提交时点 |

## 未覆盖范围

1. **a798 的 zcode_launch_cfg.py 未审增量的字节级点认**（P3-1）：第 2 轮工作区版（a4d4c10159af）无副本、无悬空 blob，无法给出「这 5 行是什么」的逐行答案；已用「四锚点 +5 钉位 + 700–940 区间全文补审」闭合到「区间内且无问题」，747 之前是否另有 ±1 行不能排除（该段 1~746 是模块头、常量与 provider 配置生成，第 1/2 轮都审过大段，风险很低）。
2. **a798/a799 测试文件与第 1/2 轮工作区版的漂移核对**：第 1/2 轮未记测试文件指纹，无法逐字节对照（test_zcode_proto/test_zcode_conn/conftest/fake_zcode 后续未再改、=HEAD，但「a798 入库版=当时工作区版」是推断不是证实）。测试代码按《审计规范》不计 P0/P1。
3. **tests/test_zcode_translate.py 全文（2585 行）**：从未被逐行审（第 2 轮读 1695–2110、第 4 轮读 1163–1232 与 2533–2564 等段）；本轮只核了指纹与归属。
4. **vendor/zcode 的入库内容**（7357 文件本体、端点改写表清空、构建脚本裁剪）：派单明确归 B 路，本轮只核了提交信息与 stat 的一致性。
5. **四轮报告对 a796 文档与 a797 vendor 之外内容的结论对账**（逐条四选一）：属全审 B/C 路对账范围，本轮只核「提交内容=已审内容」，不重审已审结论本身。

## 残余风险 / 需用户裁定

1. （P3-1 修法）要不要立「审计收笔后冻结被审文件、收笔后改动补指纹」的纪律——需用户裁定。
2. （P3-2）分阶段提交的中间态是否要求每个提交独立可部署——现状与工作流一致，不改也成立。
3. 第 2 轮工作区版的 session.py（4874ebdddbdf）只在 `D:\AI_PROJECT\test\zcode-fix-f3\pre_f3\` 有副本——这类审计证据在 test 目录，不受版本管理。若长期留档需要用户决定放哪（按工程纪律不建议入 git）。

## 自验基线

- 指纹计算：`python -I`（仅 hashlib/subprocess 标准库）对 `git show <hash>:<path>` 输出算 sha256 前 12 位 + `\n` 计数；与四份报告头部记载、`zcode-fix-f3` 两份副本、`zcode-impl-I1` 副本交叉验证。脚本与中间产物在 worktree `.temp\audit_a\`（不落 C 盘）。
- 敏感扫描：两轮正则（密钥形态 / 内网 IP / 私钥块 / JWT）跑在 a796 全部 14 文档与 a799 fixtures 上；所有命中逐一人工核为 `task-notification` 词中误报；「无命中」的第二轮正则曾在本仓历史文档上报过命中（手段会报，非恒空）。
- diff 阅读：a798 差异 2 文件（zcode_conn 3 行、zcode_launch_cfg 区间补审 240 行）；a799 测试增量 6 文件 + 2 fixtures 全读；a800/a801 内容不重审（第 3/4 轮已审，本轮只对清单与指纹）。
- 未运行任何 pytest、未起基座进程、未构建、未联网、未改源码、未动 git 状态（fsck 为只读）。

## 好活点名

1. **提交纪律与报告指纹的真实性**：a800/a801 两个提交没有一个清单外文件，第 3/4 轮报告头部记的 15 个提交时点指纹（含行数）全部与 git 实际逐字节吻合——没有「报告指纹随手抄」的成分。
2. **session.py 三提交冻结**：a799 落地后 a800/a801 两次提交都没碰它，第 4 轮「三个提交里是同一份」的声称经得起独立复核，这让 F3/C2 的行号基准至今有效。
3. **zcode_conn.py 的收笔后小改**：唯一一处第 2 轮后的 docstring 改动不是夹带，而是把「产物不随提交走」的过期声明修准——声明与实现重新对齐，且改动本身只有注释。
4. **a799 的测试迁移质量**：6 个测试文件从「断言 Popen argv 字符串」迁到「断言 session/create 参数形状、假客户端调用序列与错误文案」，是行为级断言的真迁移，不是把断言改松让绿灯。
