# tests/regression —— 模块化回归测试（统一路径）

**所有测试脚本、样本数据、运行产物都集中在本目录**（文档见本目录 `docs/`（说明书）与 `artifacts/`（运行产物））。

```
tests/regression/
├── run_all.py               # 统一入口（L0/L1/L2/L3 编排 + 报告）
├── cdp_lib.py               # CDP 公共库（连接/求值/轮询/异常/截图）+ 回归取用名的取法
├── big_probe.py             # 超大会话探针（同一条路：合成的那份超大会话经接口桩喂给真实页面，
│                            #   量首屏 / 取到头 / 滚到底，再一步一步推增量帧量实时；L1 的 M04e）
├── boot_probe.py            # 冷启动探针（headless Chrome + 静态服务，不依赖应用）
│                            #   也是回归名单（regress.js 的 LIVE / WRITABLE）的解析处，
│                            #   与「全部模块导出名」清单（all_export_names，有 node 现跑
│                            #   分析器、没有读快照）；另有三条检查：模块图失败时的
│                            #   可见提示、启动壳退场时机、正常页上没有任何导出上 window
├── ast_checks.mjs           # 手工排查入口：转发 tools/js-tooling/analyze-modules.mjs
├── test_l0_static.py        # L0 静态门禁（不依赖应用，秒级）
├── test_l1_boot.py          # L1 启动自检（冷启动 / 回归名单可达 / 导出不上 window /
│                            #   模块图失败时的提示 / 启动壳退场时机）
├── test_l2_harness.py       # L2 Harness（切换/空会话/展开/工具卡/R1 竞态）
├── test_l2_panels.py        # L2 面板（日志/命令库/文件树/设置/代理/R3）
├── test_l2_files.py         # L2 文件链路（Monaco/Hex/Diff/终端/R2）
├── test_l3_harness.py       # L3 真实 CLI（H1-H7，按组执行，耗额度）
├── render_audit.py          # 渲染路径测绘——**已失效**（见其文件头），运行即退出
├── style_snapshot.py        # 样式快照 / 页内对比（--save/--diff）
├── fixtures/                # 样本数据（小文件，随仓库）
│   ├── sample.txt / sample.md
│   ├── sample.hex            # Intel HEX（校验和必须正确，否则 hex 打开静默失败）
│   └── diff_a.txt / diff_b.txt
└── artifacts/               # 运行产物（截图等，不入库；保留 .gitkeep）
```

## 全盘模块化之后（2026-12-03）：回归脚本怎么取界面里的函数

前端现在是真 ES module、单入口 `web/js/main.js`，**模块导出不再上 window**。回归脚本
经 CDP 取用的名字（`window.switchTab(...)` 这类）由受控入口 `web/js/regress.js`
挂回 window：

- 只在**回归页**加载：页面带 `?regression=1` 时入口动态 import 它（`cdp_lib.Page()`
  默认就带这个参数）。正常使用的页面上这些名字是 undefined。
- 名单 = `tests/regression/*.py` 对界面函数的取用 ∩ 模块导出名，由
  `node tools/js-tooling/run.mjs regress` 生成；改了回归脚本的取用或源码的导出名后
  重新生成（`--check` 钉着一致，`tests/test_js_tooling.py`）。取用两种形态都扫：
  `window.X` 字面，与裸名调用（`if(typeof _vcsHistOpen==='function')_vcsHistOpen()`，
  含经 Python 变量 `%s` 拼进 JS 的）。**两种形态都只在字符串字面量里找**——
  docstring 与 `#` 注释里举例写到 `window.tabs` 不算取用。**裸名取用了没导出的
  模块内函数时生成器直接报错点名**——2026-12-03 对抗审计 C：第一版只扫字面，
  `test_l2_vcs.py` 的 6 个函数漏在外面，回归页上是 undefined，VCS-4/5/6/7 从没
  打开过弹窗却报 PASS。
- 新写的回归脚本优先用 `window.<名单里的名字>`；要裸名调某个模块内函数，先把它
  `export`。
- 取值一律走 getter（live binding）；`_hgFlow` / `_hgInput`（别名到 `web/js/harness/domrefs.js` 的节点表）这类惰性状态另配 setter。
- 模块里原来用 `window['x']` / 裸全局（如 `connections`）的地方都已不存在——回归
  脚本里也别这么写，用 `window.<回归名单里的名字>`。

页面就绪判据是 `boot_probe.READY`（`window.__FC_BOOTED__ && window.__FC_REGRESS_READY__`）。

## 各层查什么

| 层 | 依赖应用 | 内容 |
|---|---|---|
| L0 | 否 | 模块图完整性、动态取用 / window 挂载不回潮、依赖图门禁、环基线、core 纯净与壳桥收口（数据源 `tools/js_graph.analyze`） |
| L1 | M04 / M04b / M04c / M04d 否；其余是 | 冷启动零异常 + 回归名单可达（M04）；CDP 库路径在无后端的静态服务下走通（M04b）；模块图失败时页面给出可见提示（M04c：探针让一个模块返回坏脚本，自愈重载一次仍失败后要有 `#fcBootError`）；启动壳不早于界面可用退场（M04d：每个静态请求加 300ms 延迟，比较 `fc-ui-ready` 与壳退场两个时刻）；真实后端下名单可达与惰性状态有值（M01r）；可写名读写往返（M03r）；正常形态页面上**没有任何模块导出**上 window（M05r / M04b：查全部导出名、与挂上去的写法无关）；测试期无页面异常（M04r） |

变异自检一律在沙箱副本上做（web/ 或 src/ 的 .py 拷进工程内 `.temp`，工具经
`FC_FE_ROOT` 指过去），不就地改真实源码——并行会话与构建随时在读它。
| L2 | 是 | 界面功能（经回归名单调用） |
| L3 | 是（耗额度） | 真实 CLI |

不依赖应用的两块（L0 全部、L1 的 M04 / M04b / M04c / M04d）由 `tests/test_regression_isolated.py`
拉进全量 pytest 常跑；连后端的条目只能经 `run_all.py` 由用户发起。

headless 浏览器的收尾按 PID 杀整棵进程树（`boot_probe.kill_tree`）：只终止启动器
会留下子进程，profile 目录被占着删不掉（2026-12-03 实锤）。

## 运行

```bat
python tests/regression/run_all.py --layers L0,L1,L2
python tests/regression/run_all.py --layers L3 --groups H1,H3,H4
python tools/install_regression_hooks.py     rem 提交即回归（L0 / L0-L2）
```

L2/L3 会连**正在运行的应用的后端**（建会话、发消息、改连接）——只由用户主动发起；
AI 会话不跑这两层。

## 产物策略

- **小产物**（结果表、断言详情）：写入 `artifacts/测试报告.md`，随仓库留档。
- **中间产物**（截图、临时日志）：落 `tests/regression/artifacts/<时间戳>/`，**不入库**（`.gitignore`）。
- headless Chrome 的 profile 落工程内 `.temp\`（`boot_probe.tmp_base()`；要另指位置用
  `FC_TEST_TMP`）——测试产物不进 C 盘（2026-11-26 用户令）。
- **大产物**（大文件/长日志/Office 样本等 >100KB）：不提交，用例明细里写明**构造方法**（如「用任意 `.docx` 文件放到 fixtures」），运行前手工准备。
- fixtures 只放可复现的最小样本（当前全部 <5KB）。
