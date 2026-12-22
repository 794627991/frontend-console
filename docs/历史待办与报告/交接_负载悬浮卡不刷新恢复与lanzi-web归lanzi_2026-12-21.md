# 负载悬浮卡不刷新恢复 + lanzi-web 归到 lanzi：改动与功能清单（2026-12-21）

- **状态**：实现、自测完成并并入审计整改，随 a787 入库（未推送）。
- **需求来源**（用户原话）：「正常我不可能刷新的，也就是说，这就是一个bug，需要修复，并且lanzi-web 也要归到lanzi。两个一起改」。

## 1. 问题与根因

### 1.1 两个现象

1. **模型负载悬浮卡判过一次「不支持」后永久不再出卡**（不刷新页面切回 lanzi 网关也不恢复）。
   根因：`web/js/lanzi/loads-tip.js` 的 `supported` 是模块级变量。`fetchLoads` 在
   `model_loads_supported === false` 时把它置 false 并 `hide()`；而 `bindHover` 的
   `mouseover` 第一行 `if (!supported) { hide(); return; }`——不再去拉，上游切回 lanzi
   后也永远不会重拉，只有刷新页面才能恢复。
2. **切到 lanzi-web（澜智网页版）方案后负载整块消失**（悬浮卡和面板负载区都没了，
   额度区还提示「当前上游 127.0.0.1 不是 lanzi 网关」）。
   根因：`src/lanzi/state.py` 的 `is_lanz_upstream()` 只认 host 含 `lanz.hikvision.com`；
   lanzi-web 方案的 base_url 是本机桥接 `http://127.0.0.1:17891`，被判成非 lanzi 上游 →
   `status_payload` 不给 `model_loads`、`model_loads_supported=false`。
   （a786 新增的 lanzi-web 方案把 base_url 指到桥接，判定没跟着认它。）

## 2. 改动

| # | 改了什么 | 怎么改的 | 测试在哪 |
|---|---|---|---|
| F1 | 悬浮卡判过不支持后仍能恢复 | `loads-tip.js`：`fetchLoads` 返回布尔（是否支持）；`mouseover` 在 `!supported` 时不再 return，而是 `fetchLoads(anchor).then(ok => …)`，结果回来确认支持才 `paint` + `startTick`（结果回来前不画空卡）；在途的那一趟请求用 `core/guard.js` 的 `guard()` 认过期——移入取号、移出与收卡（`hide()`）时作废，迟到的结果不画；支持状态下悬停发起 fetch 回来后若变不支持则收卡。移除旧的 `if (!supported) { hide(); return; }` | `tests/js/lanzi-loads-tip.test.mjs`（5 条；退回旧逻辑时其中 2 条会红——手工对照，不是文件内置的变异） |
| F2 | lanzi-web 归到 lanzi 上游 | `state.py`：新增 `is_lanz_web_host(host, port)`（只认 `gateway.WEB_BASE_URL` 的 host + 端口 `127.0.0.1/localhost:17891`，别的本机端口如 18788/8787 不算）；`current_upstream()` 返回 `(host, port)`；`is_lanz_upstream()` 改为 `is_lanz_host(h) or is_lanz_web_host(h, p)`。（当时另留了一个只取 host 的 `current_upstream_host()` 保持旧接口，全仓无人调用，审计整改时已删，见第 5 节。） | `tests/test_lanzi_state.py` 新增 6 条（lanzi-web 直连 / 经代理 / localhost 别名 / 端口不对不算 / 别的 host 不算 / `current_upstream` 带端口；去掉 `is_lanz_web_host` 后其中 2 条会红——手工对照） |
| F3 | 登记新测试 | `tests/test_js_tooling.py` 的 `NODE_TEST_FILES` 加 `tests/js/lanzi-loads-tip.test.mjs` | `test_node_test_files_match_disk`、`test_node_unit_tests_pass` 过 |

## 3. 自测

- `pytest tests/test_lanzi_state.py` 16 过；手工对照（去掉 `is_lanz_web_host`）2 红。
- `node --test tests/js/lanzi-loads-tip.test.mjs` 5 过；手工对照（退回旧的不支持直接 return）2 红。
  （这两个文件后来随审计整改继续加用例，当前的条数见第 5 节。）
- 相关后端定向：`test_lanzi_webbridge` / `test_lanzi_webmodels` / `test_lanzi_lanzclient_locks` /
  `test_quota_worker_state` / `test_ai_providers` / `test_trim_internal_features` 163 过；
  `test_function_length` + `test_comment_hygiene` + `test_no_deep_import` + `test_lifecycle_guards` 39 过。
- **漏跑了状态层守卫 `tests/test_state_guards.py`**：原实现用自增号挡迟到结果（`_hoverSeq`），
  违反「状态层」铁律，该守卫实测红；已改走 `core/guard.js`，经过见
  `docs/历史待办与报告/交接_审计整改_lanz-web桥接与lanzi面板_2026-12-21.md`。
- 前端工具链：`analyze` PASS（187 模块）、`lint` 0 错 58 存量警告（无新增）、`guards` 0 处、`shell` PASS。
- 运行中界面（AI 浏览器，http://127.0.0.1:63059/）实测：注入 mock 让第一次悬停拿到
  `model_loads_supported=false` → 卡不出（`display:none`）；把 mock 改回真实响应、不刷新
  页面再悬停 → 卡正常恢复（`display:block`、4 行负载、坐标正常）。

## 4. 未做 / 注意

- 运行中的进程加载的是进程启动时的 Python 代码：头端（state.py）改动要**重启工具**才对
  lanzi-web 判定生效（前端 JS 刷新页面即生效，但已由 F1 让不刷新也能恢复）。
- 未做窗口操作与真机拖动等检查；未跑全量测试（按纪律）。

## 5. 审计整改带来的后续改动

需求来源：工作流第 5 步第 1 轮对抗审计（lanzi 前端一路与桥接后端一路的回执，主会话逐条回代码核实）；
用户令「审计出来的全部……修复问题」「遗留缺陷能修复就全部修掉」。

| # | 审计条目 | 等级 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| G1 | H-P2-1 | P2 | 「移出后立刻再悬停」时，上一次悬停的那一趟请求迟到回来、说的是「不支持」：原来只在调用方拿凭据挡「画」，`fetchLoads` 体内收卡、改「支持不支持」的判定不认凭据——旧的那一趟把新一次悬停的卡收掉、定时器也停了，调用方那句 `.then(ok => hide())` 因为凭据已过期反而永远走不到。判定挪进取数的里面：凭据过期的结果什么都不动（不动卡、不改判定），下一次悬停照常按旧判定走、自愈 | `loads-tip.js`：`fetchLoads(anchor, ticket)` 体内拿到响应先认 `_hover.live(ticket)`；凭据的取法从「悬停时 `claim()`」改成「悬停时 `stamp()`」——`claim()` 每取一次就换代，取数若各自取号，悬停自己那一张当场过期；改成悬停取一张、它名下的首拉与每一拍都认它（`startTick(anchor, ticket)` 透传）。删掉调用方那句已经走不到的 `.then(ok => hide())`。同一代悬停里两次请求叠在途（一次请求超过 20 秒）时后到的旧数据会盖新数据一拍，下一拍自愈，没有另加「在途不叠」 | `tests/js/lanzi-loads-tip.test.mjs` 新增「移出后立刻再悬停：上一次悬停的『不支持』迟到回来，收不掉新一次悬停的卡」（`buildModule` 可给改源码的函数做对照：去掉取数里的凭据判定即红） |
| G2 | 函数长度守卫 | — | `lanzi/panel.js` 的 `buildLanziTab` 加了上游文案后 277 行，超了 150 / 200 的线 | `panel.js`：上游那一行的文案抽成顶层 `upstreamLabel(j)`，回到 274 行；基线同步收紧 | 同文件新增「额度区『上游』那一行」（从 `panel.js` 切出函数体真跑，带变异对照） |
| G3 | 桥接一路的 P3：死代码 | P3 | `state.py` 的 `current_upstream_host()` 全仓无人调用 | 删掉 | `tests/test_lanzi_state.py` 去掉对它的断言（其余不变） |

当前用例数：`tests/js/lanzi-loads-tip.test.mjs` 9 条全过；`tests/test_lanzi_state.py` 随桥接域定点一起跑
（`test_lanzi_webbridge` / `test_lanzi_state` / `test_lanzi_webmodels` / `test_ai_providers` 四个文件 226 过）。
