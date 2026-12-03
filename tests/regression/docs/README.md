# 模块化回归测试（js-modularization 分支）

本目录是「harness/前端模块化改动」的饱和式回归测试存档。

> **2026-12-03 更新（全盘模块化阶段 3）**：前端已是真 ES module、单入口
> `web/js/main.js`，模块导出不再上 window。下面三份文档是**模块化一期时**的计划与
> 记录（`_g('name')` 动态取用、window 挂载矩阵、44 个存取器……），留作历史存档；
> 现行各层查什么、回归脚本怎么取界面里的函数，见 `../README.md`。对应关系：
> L0 的 M01/M02/M03 改钉「不回潮」，M05/M07 改以模块图分析器为数据源，新增
> M10（环基线）/ M11（core 纯净 + 壳桥收口）；L1 的 M01r/M02r/M03r/M06/M08 合并为
> 「回归名单可达 / 可写名读写往返 / 导出不上 window」。

## 目录

| 文件 | 用途 |
|---|---|
| `测试计划.md` | 分层、判据、环境、执行策略、额度预算（模块化一期） |
| `用例明细.md` | 约 100 条用例全表（ID / 前置 / 操作 / 断言 / 层 / 脚本映射）（模块化一期） |
| `测试报告.md` | 每次执行的结果留档（PASS/FAIL/SKIP + 证据） |
| `../README.md` | **现行**说明：各层内容、回归受控入口、产物策略 |

## 快速执行

```bat
rem 全量（跳过 L3 真实 CLI）
python tests\regression\run_all.py --layers L0,L1,L2

rem 单层
python tests\regression\run_all.py --layers L1

rem L3（真实消耗 Claude CLI 额度）
python tests\regression\run_all.py --layers L3 --groups H1,H3,H4

rem 结果自动追加到 tests\regression\artifacts\测试报告.md
```

前置条件：L1（M04 除外）/ L2 / L3 需要前端控制台应用正在运行——地址从锚点
`endpoint.json` 取，**不直连工具的 CDP 口**（a706 评审 B1-2）。L0 静态层不需要应用。
靠分析器下结论的条目（L0 的 M05/M07/M09/M10/M11）需要 node 与 `tools/js-tooling`
下的 `npm install`（espree / eslint-scope / globals）；headless 模式需要 Chrome/Edge。

## 结构治理工具（a654）

```bat
python tools/check_graph.py                  rem 依赖图门禁（M09 同源；数据源 tools/js_graph.analyze）
python tools/check_graph.py --update-baseline rem 结构变更后刷新趋势基线
python tools/js_dep_graph.py                  rem 刷新 tests/js/dep-graph.json（import 图快照）
python tools/js_script_manifest.py            rem 刷新 loaded / modules / orphans 三份清单
python tools/js_script_manifest.py --check    rem 只比对磁盘上的清单、不写文件（守卫用这个）
python tools/js_collect_globals.py            rem 刷新 app-globals.json（window 上合法的工程属性）
node tools/js-tooling/run.mjs regress         rem 重新生成回归受控入口 web/js/regress.js
node tools/js-tooling/run.mjs regress --check rem 只比对（回归脚本取用或导出名变了会退出 1）
node tools/js-tooling/run.mjs analyze         rem 模块图体检（AST 级）
node tools/js-tooling/run.mjs shell           rem 壳桥两侧 + 调用点对照
python tests/regression/run_all.py --smoke   rem 真机冒烟（用户发起制，1 条额度）
python tests/regression/style_snapshot.py    rem 样式快照/页内对比（--save/--diff）
```

`tests/regression/render_audit.py`（渲染路径测绘）**已失效**：它靠给 window 上的
渲染函数赋值来打点，对 ES module 的模块内部调用不起作用，运行即退出（见其文件头）。

## 提交即回归（推荐一次性启用）

```bat
python tools/install_regression_hooks.py
rem 之后：每次 commit 自动跑 L0；每次 push 自动跑 L0/L1/L2
rem 卸载：python tools/install_regression_hooks.py --remove
```

## 背景

本次模块化把 69 个文件转为 ES module（harness 25 个）。子类风险：

1. **动态取用漏挂**：`_g('name')` 字符串引用，eslint 看不见（已修 24 个）；
2. **业务逻辑判据失效**：如工作头 `:scope >` 查不到时间线内正文（已修）；
3. **加载顺序**：module 全 defer，classic→module 调用链；
4. **严格模式/顶层 this**：sloppy 隐式全局在 module 中抛错；
5. **共享可变态**：let/var 走 defineProperty 存取器，读写语义。

用例设计针对以上五类 + 全功能面主路径/边界/竞态。
