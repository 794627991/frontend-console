# harness 彻底接入 React：改动与功能清单

- **日期**：2026-12-21 起。**状态**：三块全部完成（第一块已随 a788、第二块已随 a789、第三块已随 a790 提交推送；待用户验收）。
- **需求来源**：用户令「你的工作可以继续推进了，目标是彻底做完harness部分接入react。按照工作流执行」；特殊授权（原话）「针对你的特殊授权：每完成一大块，你可以直接提交+推送，等到全部完成后，我们最后对齐遗留缺陷和问题」。
  方向性指令沿用：「React也用上吧！要搞就搞全套」「现在我们做的是Harness全线接入recat架构统一嘛？能统一的都统一掉」「凡是没用的代码，删！退役的旧代码，一个不留！」
  「性能绝对不能卡，这是终极铁律」「子代理和zcode看齐，也就是和我们主界面保持同步」。
- **基准**：a787（`cb7587cc`）。前几块的记录在主清单 `docs/交接_流式与重渲整合归一_改动与功能清单_2026-12-12.md` 与
  `docs/交接_全线第4块_改动与功能清单_2026-12-16.md`。并行会话的提交信息里用「全线第 4 块第 N 批」指它们自己的批次，与主线清单的块号不是一回事。
- **调研**（不入库，`.temp/unify/block5/`）：现状盘点 `survey.txt`；`调研_建页模板与点击委托.md`；`调研_分屏壳与弹层_a787.md`。
- **怎么走**：按 `AGENTS.md`「工作流」八步。剩余的手写界面分**三大块**，每块走完八步（实现 → 自测 → 审计 → 终审）就提交推送一个号；
  每块内部再分两个实现阶段（每阶段做完就记录、期间不跑测试）。途中碰到的遗留缺陷与要用户裁定的问题记在第 5 节，全部做完后统一对齐。
- **沿用的做法**（前几块定下来的）：界面状态仓库（`web/js/core/store.js`，受管字段在 `web/js/harness/base.js` 的 `_UI`）→ React 组件按需订阅
  （`web/js/harness/useui.js`）→ `core/` 公共件；组件挂在宿主留的槽里（`web/js/harness/composer/host.js`）；**组件只交事件、不认识实现**（组件不 import
  harness 的 vanilla 模块，动作经宿主的入口表回到现有函数）；`data-hg-*` 与类名不变；`.jsx` 是源、同名 `.js` 是转译产物。

## 1. 范围

**做**（三大块，按风险从低到高）：

| 块 | 内容 | 存量规模 |
|---|---|---|
| **一、弹层** | 通用弹层机制（`openPop / closePop`）、输入卡上的五个弹层（权限 / 思考 / 模型 / 技能 / 项目目录）、斜杠菜单、@ 提及下拉与输入框的高亮衬底、MCP 弹层、子代理模型模态、技能仓库、团队编制模态、容量悬浮卡 | `input-fx.js` 240、`mcp-pop.js` 117、`managers.js` 129、`skills.js` 654、`teamroster.js` 298，另有 `main.js` / `chatctl.js` / `fx.js` 里的弹层组、斜杠菜单、容量卡 |
| **二、右侧分屏** | 目录页、动态页（六分区）、壳本体（tab 条、开合、宽度档位、逐出与清场的界面） | `subpane.js` 1132、`panel.js` 708 |
| **三、页面骨架与委托** | `buildClaudeHarnessTab` 的手写模板换成 React 根画的页面骨架（现有槽变成骨架里的子组件）、恢复会话模态、欢迎页；点击委托（`_hgFlowClick / _hgFlowClick2 / _hgMsgAct` 与右键引用菜单）换成组件事件；`state.js` 的 DOM 元素引用清零；`main.js` 缩成装配入口 | `main.js` 1187（建页函数 981）、`state.js` 66，另有会话流组件上的操作栏 / 回滚 |

**保留不迁**（是机制、渲染出口或别的域，不是「手写界面」；调研里逐个核实过）：`modal.js`（模态机制）、`ask-md.js` 的 markdown 渲染与代码块增强（渲染出口，
会话流与占位窗格共用）、`ai-browser.js`（AI 浏览器面板，独立功能域，三处实现注释里的实测约束不许动）、`web/js/doc/view/harness-pane.js`（文档面板伪 tab 的内容，
doc 域）、`flow/face.js`（React 组件调用的渲染 helper）、`shell.js` 里与 harness 无关的终端区空态。

**完成判据**（三大块做完时必须归零，数字由脚本从源码取）：`main.js` 的模板串与 `innerHTML`；`main.js` 的流级点击委托；`state.js` 的 DOM 元素引用；
`subpane.js` / `panel.js` 的 `innerHTML` 拼接；`mcp-pop.js` / `skills.js` / `managers.js` 三个文件退役或只剩非界面逻辑；壳与面板靠读 `style.display` 判开合的活代码；
`_HG.rowById`、`todoSeen / todoRowId`、`.h-switch[data-peer]`、`.h-tool.agentline[data-hg-subr]`、`addRow / hideWelcome`；`buildClaudeHarnessTab` 不在超线基线里；
生命周期守卫里属于本范围的存量条目（原生定时器、原生帧回调）。

## 2. 调研列出的拍板点与我的决定

最后统一对齐时都可以改。用户的口径是遗留最后一起对齐，所以下面每条我先选一个做法记下来，不中途来问。

| 拍板点 | 决定 | 为什么 |
|---|---|---|
| 换根路径 | 渐进：先做叶子界面（弹层、分屏），最后做页面骨架；不一次性整页重写 | 骨架先换的话，13 个现有槽要先平移一遍，弹层与分屏做完还要再改一遍骨架；叶子先做完，骨架里的子组件位置一次定稿。坏一处的回滚粒度也小 |
| 被测试切段真跑的宿主函数（`capsuleClick`、`_hgPollBoot`、`_subDirRowClick`、`<side-memo>` 五函数、`<sub-resize>` 段、`_subIsPseudo`、`tb.conv` 两行） | 函数名与签名原样保留，只换函数体内部 | 它们是宿主接线与数据语义，不是界面；「组件只交事件」约束的是组件那一侧 |
| `buildClaudeHarnessTab` 这个入口名 | 保留（回归工具登记表与探针按名调用） | 它换根后仍是建页入口，只是内部改成挂一个 React 根 |
| `_sub.tabs` | 保留为模块内状态（三个伪 tab 的内容直读直写它）；`_sub.active` 改成从受管字段取的访问器，真值只剩 `subActive` 一处 | 升字段要牵动 doc / AI 浏览器 / 任务面板三个域；开合与激活页已经有受管字段 |
| P32 右侧面板点活动项 / 待办跳行不灵 | 修：活动项带上行的 `rowId`，按 React 行上的 `data-row` 跳；行没挂载时先按导轨同款的跳转落到那一回合 | 点了没反应是明确的功能缺陷，而且活动项的来源行上现成有 `rowId` |
| P54 两处恒空的查询 | 删（随 P33 一并，第二块） | 死代码 |
| P33 协作转交线的呈现 | **不恢复，残留全删**（用户纠正「这个是不是旧时代的东西了？按理说应该全部退役了吧？」）：`panel.js` 的 `_hgPeerLines / _hgLocalResendPeer / _hgPeerPending`、输入框「等待协作回传」占位那一支、动态页的 `data-hg-peer-row` 分支与 `_hgDynClick` 的 peer 分支、胶囊视图模型头部那段说明与样式表的 `.wait` 规则；P54（两处恒空查询）并入 | 转交线的产出方是三角色时代的跨会话 relay 协作，已随 Agent Teams 替换三角色退役，`relay.js` 早删了——现在全前端只有读点、没有产出点。SendMessage 续派是同会话给已派子代理再发消息，它的呈现（续派卡、窗格来向消息、子代理投影）本来就是活的、React 化的，不需要转交线；用户此前两次定调「等待啥呢？」「是不是有问题？」。原先写的「从投影 SendMessage 行派生重做」是把这两件事混了 |
| P34 斜杠命令的结果卡 | 由会话流的 React 根画成本地系统卡（状态驱动，不直接往消息区追加节点）；进不进投影记进第 5 节 | 进投影要给会话流加一种本地行类型、动后端口径；先把「游离的旧画法」消掉 |
| 同步挂载的那条失效对照（主清单 P61） | 页面骨架换根后处置：现场还在就改写对照，不在就删 | 那条对照等的正是整页换根 |
| 动态页的自愈链（`set_dynEl` / `data-hg-dyn` / 每秒走字） | 随动态页组件化退役，组件自己计时；重建由伪 tab 的重建登记负责；`data-hg-dyn` 属性保留给 L2 探活（`subpane.js` 已注明「产品代码不读它，别删」） | 外部每秒来问「动态页在不在、该不该走字」是旧画法的脚手架；`data-hg-dyn` 仍被 `tests/regression/test_l2_harness.py` 按它认动态页，删了 L2 探活会红 |

## 3. 改动与功能清单

表里「测试在哪」一栏写**实际的用例**。每块做完走完八步，在第 4 节记自测 / 审计 / 终审。

### 第一块　弹层

#### 阶段 5a　通用弹层、输入卡上的六个弹层、斜杠菜单、@ 引用下拉、输入框衬底

现状（改之前）：弹层的内容全是 `innerHTML` 拼串，点选靠 `_hgWrap` 上的一个 click 委托按 `data-*` 分派；`_HG.pop / mention / skills` 不是受管字段；
@ 下拉与输入框衬底各由 `input-fx.js` 直接往节点里写 HTML。MCP 弹层自己 `setInterval` 每 5 秒重建一遍列表。

| 编号 | 改动 | 需求来源 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| F5a-1 | 界面状态新增 11 个受管字段：`pop / popAnchor / skills / skillZh / slash / mention / overlay / cwdHist / mcpInfo / mcpSheet`，`vendor` 从普通字段升上来 | 「Harness全线接入react架构统一嘛？能统一的都统一掉」 | 组件只认界面状态：开了哪种弹层、贴着谁开、@ 下拉的候选、衬底要画的高亮，都得是组件能盯的字段。`pop` 仍是种类字符串（`_HG.pop === 'slash'` 这类判法满处都是，不动）；锚点另放 `popAnchor`，值是节点、只当句柄用。受管字段不许就地改：`mention.sel`、`mention.posts`、`slash.sel` 原来都是就地改，现在一律整个换一份，否则仓库判它没变、组件不重画 | `web/js/harness/base.js` | `tests/js/topbar.test.mjs` 与 `capsule.test.mjs` 里钉字段集合的两条用例跟着加字段 |
| F5a-2 | 通用弹层的开合只写状态，画与定位归组件：`openPop(kind, anchor)` 不再接 HTML、不再建节点；新增 `PopLayer`（壳：按种类分派内容组件、定位、点外面关掉）与纯函数 `popPos` | 同上 | 定位算法原样搬（底边贴锚点上缘 6 像素、左缘对齐、先夹卡片外框再夹视口；斜杠菜单与输入区同宽），只是从「建完节点改 style」变成「提交之后量、上色之前写」（`useLayoutEffect`），不会闪在左下角。内容后到改了宽、窗口缩放改了参照盒时重量（`ResizeObserver`，随弹层卸掉断开）。「点外面关掉」从 `_hgWrap` 的委托末尾那一支，换成弹层挂着时才挂在 `document` 上的监听——哪些算「外面」由宿主的 `popKeep` 判（弹层自己、会开弹层的 chip 与项目目录按钮不算，它们自己管开关） | `web/js/harness/input-fx.js`（`openPop / closePop` 变薄）、`web/js/harness/pop/pos.js`、`web/js/harness/pop/layer.jsx`、`web/js/harness/pop/items.jsx`（通用件：标题 / 一项 / 组头 / 空态） | 新增 `tests/js/pop-layer.test.mjs`：`popPos` 的夹取（宽窗、窄窗、锚点不在页面上、斜杠菜单）；`PopLayer` 渲染出的类名与内容分派 |
| F5a-3 | 输入卡上的六个弹层（权限 / 思考 / 模型 / 技能 / 项目目录 / MCP）的内容换成组件：`pop/perm.jsx`、`think.jsx`、`model.jsx`、`skill.jsx`、`proj.jsx`、`mcp.jsx`；模型菜单的拼串 `_hgModelMenu` 换成纯函数 `modelMenuView` | 同上 | 每个弹层按当前状态现画，不再在打开那一刻拼一份快照——技能的中文说明后到、模型表刷新，弹层自己重画（原先技能弹层要查 `.hg-pop.skill` 里的节点逐个改文字，那段删了）。`permPopOpen / thinkPopOpen / modelPopOpen / skillPopOpen / projPopOpen` 的名字与签名不变，函数体缩成「备数据 + `openPop`」。`data-perm / data-think / data-model / data-conn / data-skill / data-dir / data-i / data-mcp-*` 与类名全部保留（探针靠它们找节点） | `web/js/harness/pop/*.jsx`、`web/js/harness/composer/model.js`（新增 `modelMenuView / PERM_SUB / mentionItems / overlaySegs / mcpCallRows / mcpInfoView`）、`web/js/harness/main.js` | `modelMenuView` 的分组 / 平铺 / 「当前在用」判法（`tests/js/model-menu.test.mjs` 里钉 main.js 源码文本的两条改成钉它）；各弹层渲染（新增用例并进 `pop-layer.test.mjs`） |
| F5a-4 | 弹层里的点选从 `_hgWrap` 的 click 委托换成组件事件，经入口表的 `popPick(kind, 值, 方案)` 回到会话页；`_hgWrap` 上那个 61 行的 click 监听整段删除 | 同上；「凡是没用的代码，删！退役的旧代码，一个不留！」 | 委托里六支 `data-*` 分支各对应一个弹层，换成组件后没有存在的理由；它末尾那一支「点弹层之外就关」搬进了 `PopLayer`。各分支的行为（权限 / 思考的横幅与丢空会话、模型 `applyModel`、技能名插进输入框、目录的浏览与切换）逐条搬进 `popPick`，一条不少 | `web/js/harness/main.js`（`popPick / popPickProj`、`composerMount` 入口表新增 `popPick / popClose / popKeep / skillDesc / mcpPoll / mcpSheet / mentionPick / overlayEl`） | `tests/js/composer.test.mjs` 的接线用例钉住入口表的 8 个新成员（`popPick / popClose / popKeep / skillDesc / mcpPoll / mcpSheet / mentionPick / overlayEl`）；`popPick` 分派逐支真跑（`tests/js/pop-layer.test.mjs` 的 `pickRig` 一组）；`PopLayer` 挂载之后的行为（document 监听挂 / 卸、`popKeep` 豁免表、提交之后的定位与尺寸观察）真跑（同文件「弹层的壳·挂载之后」一组） |
| F5a-5 | 斜杠菜单：列表与选中项并成受管字段 `_HG.slash = { list, sel }`（原 `slashList / slashSel` 两个普通字段退役）；`slashHighlight`（查节点改类名）删除；选中项滚到看得见归组件 | 同上 | 上下键只改状态，不再找节点。技能项右边的说明由弹层现算（经 `skillDesc` 入口），所以中文说明后到不用重算整张列表 | `web/js/harness/chatctl.js`（`slashMenuUpdate / handleSlashKey / _skillZhSync`）、`web/js/harness/pop/slash.jsx` | `handleSlashKey` 换选中项（新增用例）；`slashMenuUpdate` 的过滤与前缀匹配（新增用例） |
| F5a-6 | @ 引用下拉换成组件 `MentionDrop`：`_hgMentionEl` 及其 setter 从 `state.js` 退役；`renderMention` 只留「两路都没结果就关掉」的判断 | 同上 | 下拉画什么完全由 `mention` 决定（等待中写「搜索文件…」、两组都在时各带组名），组件按它现画。原来那句不可达的「无匹配文件」空态（走到它之前已经被关掉）随之消失。鼠标点选用 `onMouseDown`（抢在输入框失焦之前），与原来的 `mousedown` 委托一个时序 | `web/js/harness/input-fx.js`、`web/js/harness/pop/mention.jsx`、`web/js/harness/state.js`、`web/js/harness/main.js` | `tests/js/team-direct.test.mjs` 与 `guard-harness-gaps.test.mjs` 里切 `closeMention / updateMention / renderMention / handleMentionKey / selectMention` 真跑的用例：断言对象从 `innerHTML` 换成 `mention` 状态与 `mentionItems`；`mentionItems` 的组名与下标（新增用例） |
| F5a-7 | 输入框衬底换成组件 `InputOverlay`：`renderOverlay(text, team)` 只算「会被送达的 @ 记号」并写 `overlay = { text, files, marks }`；切片（文件路径长的先匹配、记号里面不再找路径）抽成纯函数 `overlaySegs` | 同上 | 衬底要逐字重合，排版属性仍由样式表那一条共用规则管，组件只输出文本段与两种底色的 `span`。衬底节点经入口表 `overlayEl` 交给会话页——输入框滚动时同步它的滚动位置（原有监听不动） | `web/js/harness/input-fx.js`、`web/js/harness/composer/overlay.jsx`、`web/js/harness/composer/model.js` | `overlaySegs` 的切片（长短路径、记号与路径相邻、转义字符）与 `renderOverlay` 写状态（`team-direct.test.mjs` 里切 `renderOverlay / directMarks / _hgMentionReset` 真跑的那批改成断言 `overlay`） |
| F5a-8 | MCP 弹层：内容换成组件 `McpPop`；原生 `setInterval(refreshMcpInfo, 5000)` 换成 `core/poll.js` 的 `poller`——弹层挂着才拉、卸掉就停、标签页不可见不发、在途不叠；脏检查的两把 key 换成整份数据的签名 | 用户令「MCP 弹层挂在 harness 输入卡『技能』旁边」；`AGENTS.md`「周期性向后端要数据只走 poller」 | 原先靠「这一拍发现 `.hg-pop.mcp` 不在了就停表」，关掉之后总要多发一次请求；现在由组件挂上 / 卸掉驱动。`refreshMcpInfo` 与两把 key 退役，导出换成 `mcpPoll`。`mcpStateRefresh`（输入卡那颗钮的状态，`init.js` 直调）不动 | `web/js/harness/mcp-pop.js`、`web/js/harness/pop/mcp.jsx` | `tests/js/mcp-pop.test.mjs` 15 条按新形态改写：`mcpInfoView / mcpCallRows` 纯函数、`mcpPoll` 的开与停（轮询器打桩）、`McpPop` 两个页签；`tests/test_lifecycle_guards.py` 的 `NATIVE_INTERVAL_LEFT` 收掉 mcp-pop.js 那一条 |
| F5a-9 | 弹层与 @ 下拉的项从 `div` 改成 `<button>`，样式补上按钮自带的边框 / 底色 / 字体 / 对齐的归零；按下时不抢焦点 | `AGENTS.md`「可点的文字动作用 `<button>`」 | 顺带键盘可达（Tab 进得去、回车选中）；斜杠菜单开着时上下键与回车仍落在输入框上（按下不抢焦点） | `web/style/harness.css`（`.hg-pop-item`、`.hg-mention-item`、`.mcp-sheet-tab`） | 样式文本断言（`model-menu.test.mjs` 三条不变；新增一条钉归零属性） |
| F5a-10 | 槽：模板里 `.hg-input-overlay` 与 `.hg-mention-drop` 两个节点变成槽 `[data-hg-overlay]`、`[data-hg-mention]`（节点归组件画），卡片外框末尾新增槽 `[data-hg-popslot]`；三个槽登记进 `composerMount`，进样式表「槽自己不占盒子」那条规则 | 同上 | 弹层挂在卡片外框末尾：它的定位参照就是外框（`offsetParent`），排在最后才盖得住卡片里的东西 | `web/js/harness/main.js`（模板）、`web/js/harness/composer/host.js`、`web/style/harness.css` | `tests/js/composer.test.mjs` 的槽清单用例加三个槽 |
| F5a-11 | 关面板时把开着的弹层、斜杠菜单、@ 下拉、衬底、目录下拉、MCP 弹层的数据一并复位 | 同上 | 锚点是旧面板的节点，带去下一场会开出一个贴着游离节点的弹层（原实现靠节点跟着面板一起被摘掉掩盖了这一点，重开后第一次点 chip 只关不开） | `web/js/harness/shell.js` | `tests/js/tab-signal.test.mjs` 的关闭链用例加这几项 |

**自测时要跟着改的既有锚点**（实现期不跑测试，先记在这）：`topbar.test.mjs` 与 `capsule.test.mjs` 的受管字段集合；`model-menu.test.mjs` 里钉 `main.js` 的 `_hgModelIsCurrent(...)` 调用与 `data-conn="${…}"` 两句（搬去了 `composer/model.js` 与 `pop/model.jsx`）、`const win = _hgWinTag(m.ctx);`；`team-direct.test.mjs` 的 `_HG.mention.posts` 文本与 `main.js` 的 mousedown 文本；`mcp-pop.test.mjs` 全份；`test_module_exports.py` 的 mcp-pop 导出集；函数长度基线 `buildClaudeHarnessTab` 981 → 923；依赖图快照（`main.js` 少了 `_hgModelIsCurrent / _hgWinTag / _hgMentionEl / set__hgMentionEl`，`chatctl.js` 少了 `slashHighlight`，新增 `pop/` 一组与 `overlay`）。

**阶段 5a 的自检**（实现期只做了不写盘的核对）：改过的 22 个前端文件语法解析全过；`node tools/web-build/build.mjs --check` 产物与源一致；全前端搜 `_hgMentionEl / set__hgMentionEl / _HG.slashList / _HG.slashSel / slashHighlight / refreshMcpInfo / _hgModelMenu / renderMention(true)` 为零；`pop/` 与 `overlay.jsx` 没有 import 会话页的任何模块。

#### 阶段 5b　子代理模型模态、团队编队模态、上下文容量卡、技能仓库

现状（改之前）：两个模态各建一个遮罩节点、`innerHTML` 拼内容、手工建按钮与查节点取值；容量卡挂在 body 上、`innerHTML` 拼内容、原生 `setInterval` 每秒重画一遍（顺带重锚位置）；技能仓库整页是 `innerHTML` + 三个事件委托。

| 编号 | 改动 | 需求来源 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| F5b-1 | 模态共用的壳 `pop/modalroot.js`：`openModal(host, 组件, 属性, 焦点选择器)` 建遮罩、登记收口表、挂 React 根、点遮罩与 Esc 取消、返回 Promise；`mountInto(节点, 组件, 属性)` 把组件挂进一个现成的节点（body 上的浮层用） | 「能统一的都统一掉」 | 模态机制（`modal.js` 的收口表：关面板时统一关、挂着的 Promise 也要落定）保留不动；两个模态原先各写一遍「建遮罩 → 登记 → 建按钮 → 查节点取值 → 挂监听」，现在壳只写一份，内容归组件。遮罩与 Esc 的监听挂在短命的遮罩节点上，随节点回收 | `web/js/harness/pop/modalroot.js` | 两个模态的用例（下面两条） |
| F5b-2 | 「子代理模型」模态的内容换成组件 `SubagentCfg`；`managers.js` 只留问后端、保存与提示 | 同上 | `hgSubagentManager` 的 Promise 接口不变（`openSubagentCfg` 之后的保存链一行没动）；选了哪个模型是组件的局部状态，保存时经 `onClose` 交回 | `web/js/harness/managers.js`、`web/js/harness/pop/subagent.jsx`、`web/js/harness/composer/model.js`（`subagentView`） | `tests/js/subagent-panel.test.mjs`（钉的 `_subagentQuery` 与 `openSubagentCfg` 两处不动）；`subagentView` 的「当前」一句、方案下拉只在多方案时给（新增用例） |
| F5b-3 | 团队编队模态：规则与视图模型从 `teamroster.js` 的标记段抽成独立模块 `roster-model.js`；行与表换成组件 `RosterEditor / RosterRow`；`rosterCollect` 的输入从 DOM 根换成编辑中的岗位列表；新增 `rosterInit`（后端编队 → 编辑中的岗位，带本地键、补缺省）与 `rosterSet`（改一格） | 同上 | 组件不能 import 宿主模块（`teamroster.js` 顶层要界面），纯函数只能搬出来。每一格是受控输入：原来「正在打字的那一格不重画」的补丁、每次 change 后收一遍再重画整表，都不需要了。每行带本地键——删一行、加一行之后输入框的焦点与光标不串行。原型 / 触发方式缺着的在初始化时补上（表格里的下拉第一项显示的就是它们，保存下来的要与看到的一致）。换方案清模型、动了方案或模型就清掉后端那句「用不了」——两条规则都在 `rosterSet` 里 | `web/js/harness/teamroster.js`、`web/js/harness/roster-model.js`、`web/js/harness/pop/roster.jsx`、`web/js/harness/pop/roster-row.jsx` | `tests/js/team-roster.test.mjs`：`<team-roster>` 段改成直接加载 `roster-model.js`；`<team-roster-render>` 段的转义用例改成组件渲染后不漏字符；`rosterCollect` 的假 DOM 用例改成喂岗位列表；新增 `rosterInit / rosterSet`；`tests/js/team-panel.test.mjs` 里给 `teamroster.js` 做的替身改从 `roster-model.js` 切 |
| F5b-4 | 上下文容量卡：内容换成组件 `CtxCard`；原生 1 秒 `setInterval` 删除——`tps` 升成受管字段，圆环、压缩线、忙闲、速度四个字段变了自己重画；位置改成每次重画与窗口缩放时重贴（原先靠每秒那一拍重锚）；卡上的监听（悬浮、点外面、Esc）挂在卡的销毁信号上，悬浮延迟走 `core/timers.js` 的 `timeout` 并挂标签页的销毁信号 | `AGENTS.md`「生命周期」；「能统一的都统一掉」 | 原先面板没了之后挂着的那一下悬浮延迟照跑：圆环节点已被摘走、矩形全是 0，会往 body 上开一张贴着左下角的孤儿卡——现在随标签页销毁取消。`ctxRingHost / _hgCtxCardBind` 的名字与关键行不动 | `web/js/harness/fx.js`、`web/js/harness/pop/ctxcard.jsx`、`web/js/harness/composer/model.js`（`ctxCardFmt / ctxCardView`）、`web/js/harness/base.js`（`tps`） | `tests/js/model-menu.test.mjs` 里钉 `fx.js` 的两句（用量那句模板串、判橙那一句）改成钉 `composer/model.js`；`ctxCardView` 的三段文案、判色、估值只在旁注（新增用例）；`tests/test_lifecycle_guards.py` 的 `NATIVE_INTERVAL_LEFT` 收掉 fx.js 那一条 |
| F5b-5 | 技能仓库整页换成组件：`skills.js`（654 → 504 行）只留数据与动作，三个事件委托 `_skOnClick / _skOnChange / _skOnKey` 与全部 `innerHTML` 拼串退役（面板自己不再拼任何 HTML，剩下的两个出口是 `hgModal` 弹窗与 markdown 渲染 `_skRenderMd`）；界面状态另起一个仓库 `skills/store.js`（`SK_UI`，19 个受管字段；审计整改加 `homeAt` 后 20 个，见 F5-修 10）；视图模型抽成纯函数模块 `skills/model.js`（`skIconView / statusView / rowCardView / instCardView / homeView / detailBody / detailView / packView`）；组件六个：`SkRepo`（根）、`SkTop`（顶栏：返回、状态条、来源下拉、搜索、导入）、`SkHome`（已安装区 + 发现区）、`SkDetail`（详情）、`SkPackModal`（离线包导入预览）、`SkIco`（首字母色块）；组件只交事件，经 `_skOn` 入口表（19 个入口）回到 `skills.js`。开发分工：由子代理（同模型）按主会话写的任务书做，主会话审 diff、落共享文件上的事项 | 同上；用户令「你可以派 1-2 个子代理…协助你完成开发任务」 | 面板是独立的一块（不依赖会话页的模块状态），仓库就独立、不往 `base.js` 的 `_UI` 里塞。榜单、已安装、更新检查的真身仍在 `SK` 上被各条异步链就地改（三份既有测试钉着这些链的守卫与变异锚，不动它们），每条链回来经落库口 `skRenderHome / skRenderDetail / skLoadInstalled` 把新的引用写进仓库——与「受管字段不许就地改」不冲突。按钮的在途态（安装中、翻译中）从「直接改 DOM 按钮」改成仓库字段 `instKey / zhBusy`（`instKey` 经审计整改改成在途集合 `instKeys`，见 F5-修 9）：原来面板因别的数据回来整页重建时在途态会丢、可以重复点；现在重画后照样禁用到请求回来。详情拉取失败从「只把正文换成占位」改成显式落 `view: 'detail' + detErr`。根组件的挂载是 `createRoot` + `flushSync`（外壳 `.sk-repo` 由 `skills.js` 建、挂 `_hgWrap`；外壳被摘走重建时先卸旧根再挂新的）。样式 `base.css` 的 `.sk-*` 一条没改，类名、id、`data-sk-*` 全部沿用。**主会话审查后的三处把关修正**：离线包模态按包的 token 当 `key`（每导入一个包各是一轮，换一个包要重挂，默认勾选才按新包的清单算——子代理漏了）；开详情时读的 `#skBody`（记滚动位置）与 `#skSearch`（收键盘）两个节点是组件画的，查不到不炸（子代理自己在报告里提了）；详情正文没变不重渲 markdown（`useMemo`，子代理报告里的疑虑 3）。另把 `pop/pos.js`、`roster-model.js`、`harness.css`、`skills/model.js` 四处「讲改动经过」或带编号的注释改成讲现行规则 | `web/js/harness/skills.js`、`web/js/harness/skills/`（`store.js / model.js` 与 `ico / top / home / detail / pack / root.jsx` 及转译产物） | 新增 `tests/js/skills-react.test.mjs`（17 条：视图模型纯函数 8 条 + 变异对照 3 条 + 组件经服务端渲染出来的样子 6 条）；`tests/js/skills-close.test.mjs`、`tests/js/guard-gaps.test.mjs`、`tests/js/guard-harness-gaps.test.mjs` 里技能面板的用例跟着改（断言对象从假元素的 `innerHTML` 换成仓库状态；被钉的函数头、声明与变异锚一条没动，用例数 11 / 22 / 29 不变）；`tests/test_js_tooling.py` 的 `NODE_TEST_FILES` 登记新测试 |

**自测时要跟着改的既有锚点**：`team-roster.test.mjs` 整份按新形态改（见 F5b-3）；`team-panel.test.mjs` 第 752 行（读 `pop/subagent.jsx`）与第 828 行的替身（从 `roster-model.js` 切）；`model-menu.test.mjs` 钉 `fx.js` 的两句；`NATIVE_INTERVAL_LEFT` 收掉 `fx.js` 与 `mcp-pop.js` 两条；`tests/test_module_exports.py` 里 `main.js` 从 `mcp-pop.js` import 的名单加 `mcpPoll`；依赖图快照（`managers.js / teamroster.js / fx.js` 少了一批名字，新增 `roster-model.js` 与 `pop/` 下的 `modalroot / subagent / roster / roster-row / ctxcard`）。

**阶段 5b 的自检**（实现期只做了不写盘的核对）：`skills.js` 里 `innerHTML / onclick / 事件委托 / setInterval / requestAnimationFrame / setTimeout` 搜索为零；`pop/` 与 `skills/` 下的组件只 import `react`、同伴组件的产物、`core/icons.js` 与 `useui.js`，不 import 会话页与技能面板的宿主模块；两个模态与容量卡的宿主模块里退役的函数名、原生定时器、`innerHTML` 搜索为零；改过的全部前端文件语法解析通过；`node tools/web-build/build.mjs --check` 产物与源一致（49 个 `.jsx`）；四个快照已刷新（依赖图：域间环仍是 2 组、文件级环仍是 2 个，成员与改之前一样——`pop/` 与 `skills/` 没有卷进任何环）；分析器 `analyze` 结论 PASS、`lint` 0 error（改动文件没有新 warning）。

**自测带出来的产品修正**（实现期没跑测试，第 4 步第一回实跑才露出来的；都是产品源码，按「改动记录」一并列在这里）：

| 编号 | 改动 | 需求来源 | 为什么这么改 | 改在哪 | 测试在哪 |
|---|---|---|---|---|---|
| F5-修 1 | 输入框衬底里文件路径的底色类名输出成了 `hg-mention-file`，改成按切片种类查表：`file → hg-mention-hl`、`post → hg-mention-post` | 自测 `pop-layer.test.mjs`「输入框衬底」第一条断言 | 样式表里只有 `.hg-input-overlay .hg-mention-hl`（文件）与 `.hg-mention-post`（岗位）两条规则，`overlay.jsx` 写的是 `'hg-mention-' + s.k`、而切片种类的键是 `file`——**文件路径的底色丢了**（视觉回归，真机之前测试是唯一的防线）。查表把「切片种类的键」与「样式表的类名」这两套名字显式对上，以后谁改名一眼看得见 | `web/js/harness/composer/overlay.jsx` | `pop-layer.test.mjs`「输入框衬底」；`team-direct.test.mjs`「真跑高亮层」「着色的接线」（后者钉查表与样式表两个类名都在） |
| F5-修 2 | 容量卡进度条的百分比取到两位小数 | 自测 `pop-layer.test.mjs`「容量卡」 | 这个数会原样写进 `<i style="width:…%">`，`427300 / 1000000 * 100` 除出来是 `42.730000000000004`——视觉上没差别，内联样式串里拖着长尾没有意义（改之前也是原样写，这次顺手收掉） | `web/js/harness/composer/model.js`（`ctxCardView`） | `pop-layer.test.mjs`「ctxCardView」「容量卡」 |
| F5-修 3 | 技能详情页本地技能的卸载钮补回找节点属性 `data-sk-uninstall` | 自测 `skills-react.test.mjs`「详情的中英切换与翻译在途」；主会话拿脚本把改前改后的 `data-sk-*` 逐个比对 | 改之前的详情页卸载钮带着这个属性（已安装卡片上的那一颗还在），子代理写视图模型时漏了——「`data-sk-*` 不变」是清单定的硬要求 | `web/js/harness/skills/model.js`（`detailView`） | `skills-react.test.mjs` 同一条 |
| F5-修 4 | 技能详情页主钮写「安装」还是「重装」：改成看这台机器装没装同名技能（视图模型多一个参数 `installed`，组件从界面状态里的已安装列表算） | 同上（`skills-react.test.mjs`「详情装配」第一条断言） | 子代理原样搬过来的判定是「有没有描述」，而发现页的技能都有描述——**主钮恒为「重装」**（改之前就这样，是存量缺陷；主会话审 diff 时没看出来，自测那条「没装过：主钮是『安装』」的断言把它钉出来了）。卸载、更新的提示语都说明主钮的语义是「装过才能重装」（「点发现页重装即升」） | `web/js/harness/skills/model.js`、`web/js/harness/skills/detail.jsx` | `skills-react.test.mjs`「详情装配」（未安装「安装」、已安装「重装」、有描述不等于装过，带变异对照） |
| F5-修 5 | `openPop` 先写锚点再写种类的理由写进注释；`composer/model.js` 一句「以原来的名字」的注释改成讲现行规则 | 自测期通读 | 两行写入顺序是有讲究的（盯着种类挂出来的弹层第一眼量到的得是这一次的锚点），代码自己说不出来；后一句是改动经过的口吻 | `web/js/harness/input-fx.js`、`web/js/harness/composer/model.js` | —（注释） |
| F5-修 6 | `pop/roster-row.jsx` 里画一格下拉的函数 `pick` 改名 `selectCell` | 自测跑读前端源码的 Python 守卫：`test_js_tooling.py` 七条红 | 它与超大会话探针注入页面的脚本里的局部变量 `pick` 撞名，工具链 `regress` 的裸名扫描把它当成「回归脚本取用了没导出的模块函数」报了出来（假引用）。改名比动扫描规则或回归脚本都小 | `web/js/harness/pop/roster-row.jsx` | `tests/js/team-roster.test.mjs`（渲染与事件两组）；`node tools/js-tooling/run.mjs regress --check` 一致 |
| F5-基线 | 函数长度基线收紧：`buildClaudeHarnessTab` 981 → 923 | `AGENTS.md`「超线的存量只许缩短…拆短了就 `--update-baseline` 收紧」 | 两个弹层与 @ 下拉、衬底的建节点代码搬走之后短了 58 行 | `tests/function_length_baseline.json` | `tests/test_function_length.py` |

**审计第 1 轮带出的产品修正**（正式报告 `docs/审计/工作区_a787后_harness弹层_审计报告_2026-12-21.md`；逐条的补丁号与测试见第 4 节第 5 步记录）：

| 编号 | 改动 | 需求来源 | 为什么这么改 | 改在哪 | 测试在哪 |
|---|---|---|---|---|---|
| F5-修 7 | `popPos` 把宽高都是 0 的锚点矩形当作不在页面上（按参照盒左下角贴边开）；`_hgNarrowSync` 的档位一变就关掉开着的弹层（斜杠菜单除外） | 审计第 1 轮甲路 P2-1 | 弹层开着缩窗口跨过窄屏阈值时，锚点 chip 被 `display:none`、矩形全 0，照 0 去算弹层会飞到输入卡上方、左缘贴视口。两条都做：矩形全 0 走现成的兜底，档位变化直接关（与「⋯ 菜单变宽就收」同一个做法），互为兜底 | `web/js/harness/pop/pos.js`、`web/js/harness/main.js`（`_hgNarrowSync`） | `tests/js/mcp-pop.test.mjs` 全 0 矩形用例 + 变异对照；`tests/js/composer.test.mjs` 的档位变化关弹层用例 + 三处变异对照 |
| F5-修 8 | MCP 弹层的数据在打开那一刻就清（`mcpSheet` 回「工具」、`mcpInfo` 置空）；关面板的清场段补 `mcpSheet` | 审计第 1 轮乙路 P2-1 | 清空原在 `mcpPoll` 的 effect 里跑，晚于弹层挂出来的第一帧——重开的头一瞬间画出上一场的列表与页签；清场清单漏了页签 | `web/js/harness/mcp-pop.js`（`mcpPopOpen`）、`web/js/harness/shell.js` | `tests/js/mcp-pop.test.mjs` 打开那一刻清状态 + 两处变异对照；`tests/js/side-list.test.mjs` 复位段加 `mcpSheet` + 对照 |
| F5-修 9 | 技能安装在途态从单值 `instKey` 改成集合 `instKeys`（数组整个换引用） | 审计第 1 轮丙路 P2-1 | 共用一个 key 时装 A 在途点装 B，A 的按钮立即复活、可以重复点（并发重复安装）；集合让每一颗安装钮各管各的，与改前「每张按钮各自禁用」一致 | `web/js/harness/skills/store.js`、`skills.js`、`skills/model.js`、`skills/home.jsx`、`skills/detail.jsx` | `tests/js/skills-react.test.mjs`（在途集合的视图模型与渲染、变异对照） |
| F5-修 10 | 回首页的滚动位置恢复挪进 `SkHome` 的 `useLayoutEffect`（仓库字段 `homeAt`，每次回首页换新对象）；`skShowHome` 不再排下一帧（`raf` 的 import 随之删掉） | 审计第 1 轮丙路 P2-2 | 异步回调里回首页时 React 不一定已提交，`raf` 下一帧设 `scrollTop` 会被钳在详情内容的高度里；布局效果在列表提交之后、绘制之前跑，位置一定恢复得准；`homeAt` 每次换新对象让「位置相同也重做」 | `web/js/harness/skills/store.js`、`skills.js`、`skills/home.jsx` | `tests/js/skills-react.test.mjs`（桩链真跑布局效果 + 变异对照）；`tests/js/guard-harness-gaps.test.mjs`（回首页带 `homeAt`、换新对象、变异对照） |
| F5-修 11 | 编队编辑器「恢复默认」给每一行换新的本地键（整表重挂） | 审计第 1 轮乙路 P3-2 | 同 `_k` 的行组件被复用，交代框的展开态沿用上一个岗位的（改前每次重建 innerHTML 按有无 brief 重算） | `web/js/harness/pop/roster.jsx` | `tests/js/team-roster.test.mjs` 恢复默认换新键 + 变异对照 |
| F5-修 12 | 技能组件不在模块顶层取用 `ICO16`（`skills/top.jsx`、`home.jsx`、`detail.jsx` 三处顶层常量删掉，改成 JSX 内渲染期取）；`composer/model.js` 容量卡两条「用户令 / 用户定调」标注删掉（原话找不到，不冒充，只讲规则）；`skPackInspect` 的裸 `fetch` 换成 `_skFetch`；`composer/foot.jsx` 一句过时注释改成现在的理由 | 审计第 1 轮丙路 P3-1～P3-3、甲路 P3-1 | 模块顶层不取用别的模块的 const 导出；用户拍板要带原话短语，查不到原话就不冒充；同模块其余请求都走 `_skFetch` 有兜底；注释不能引用已删的机制 | `web/js/harness/skills/top.jsx`、`home.jsx`、`detail.jsx`、`skills.js`、`composer/model.js`、`composer/foot.jsx` | 同文件既有断言；`build.mjs --check` 一致 |

### 第二块　右侧分屏

现状（改之前）：右侧分屏 = `subpane.js` 1132 行（tab 条 / 开合 / 宽度档 / 逐出 / 清场 / 目录页 / 动态页骨架）＋ `panel.js` 708 行（动态页六分区、点击委托、跳行）。调研报告不入库：`.temp/unify/block5/block2_调研_5c.md`、`block2_调研_5d.md`。

#### 阶段 5c-1　清场与数据侧（不换画法）

| 编号 | 改动 | 需求来源 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| F5c1-1 | P33 + P54 协作转交线残留全删 | 用户纠正「这个是不是旧时代的东西了？按理说应该全部退役了吧？」＋清单第 2 节拍板（不恢复、残留全删） | 产出方（三角色时代的跨会话 relay）早随退役删了，全前端只有读点、没有产出点；恒空查询、死分支、死样式留着只会误导。清单之外还清了：`_ROLE_AGENTS / _isCollabWrap`（无调用）、`_hgWrap` 未用导入、`main.js` 两段孤儿注释、`registry.js` 引用 `relay._PEER_STALE_MS` 的注释、`subpane.js` 引用已删 `_dynAgents` 的注释、`fx.js` 的「协作等待」 | `panel.js`（删 `_hgPeerLines / _hgLocalResendPeer / _hgPeerPending / _ROLE_AGENTS / _isCollabWrap`；`_hgInputState` 的 peer 分支；`_dynStat` 的 peerWait 四处；`_hgDynClick` 的五个死分支——`data-hg-copy / data-hg-agdir / data-hg-replay / data-hg-peer-row / data-hg-ag` 全前端没有产出点，只留 `data-hg-proc-tgl / data-hg-actcp / data-hg-act / data-hg-todo` 四支活的；导出表去两名；`_hgWrap / _hgFlow` 导入去掉）；`capsule/model.js` 头三行；`harness.css`（`.wait` 五处）；`main.js`（两段孤儿注释）；`registry.js / fx.js / subpane.js` 三行注释。**防回潮**：`tests/test_roles_removed.py` 的 `BANNED` 加 `_hgPeerPending / _hgPeerLines / _hgLocalResendPeer / data-hg-peer-row` | `tests/test_roles_removed.py`（扫到即红）；`capsule.test.mjs` 那条「等待协作回传」断言消息改口径 |
| F5c1-2 | P29：删死字段 `todoSeen` 与死计数器 `turnTools`（连同待办的时间列、回合历史的「N 工具」与两截样式） | 清单第 2 节「P29 死字段」＋用户令「凡是没用的代码，删！」 | `todoSeen` 只读不写、时间列永远不出；`turnTools` 从 0 反复清零、全前端没有累加，「N 工具」永不出现（存量缺陷，按死代码删；要让它活是加功能，另议） | `panel.js`（`_hgDyn` 初值去两字段；`_dynTodos` 去 `seen` 与 `hg-proc-ts`；`_hhmm` 删；`_hgTurnEnd` 去 `tools`；`_dynTurns` 去「N 工具」）；`harness.css`（`.hg-proc-ts` 两条、`.hg-dyn-tt2` 一条）；`base.js` 的注释 | 既有 `panel.js` 相关断言（`capsule.test.mjs`、`model-menu.test.mjs`） |
| F5c1-3 | P32 数据侧：活动项带 `rowId`、待办行号有正式产出点；会话流交出 `reveal(rowId)`；`_hgJumpRow` 变成一行转调；闪行改属性 | 清单第 2 节「P32 修法」 | 旧 `_hgJumpRow` 查已删的 `_HG.rowById`（全前端最后一个读点）→ 点了不做事。就算按 `data-row="r<rowId>"` 找到行，做完的回合默认把过程收进「已工作」、过程段与查阅组还各有一层折叠，行不在 DOM 里；回合不在挂载区还要靠导轨同款跳转，而 `nav` 没从 `mountConversation` 交出来 | `flow/ledger.js`（`actOf` 带 `rowId`；新增 `todoRowAt(rows)`）；`flow/convhost.js`（`todoList` 钩子多交 `row.rowId`；`nav` 变量化；`reveal(rowId)`：逐层摊开 `hist` / `seg` / `groups`（全走视图记忆写口；查阅组里被同键去重掉的行改落到该组第一条）→ 回合没挂就 `nav.jump` → `raf` 等行落定（跳过的等滚动停三帧）再 `scrollIntoView` + `data-fl-flash`（重闪先清旧摘除定时器并先摘属性），`timeout` 1600ms 后摘掉；不预先关跟底（跟底由滚动事件判：`follow.js` 的 `onScroll` 在底上分支把锚点记成此刻的 top，审计第 2 轮 A-P2-1）；不在手里的行返回 false）；`v4main.js`（快照 replay 在还没有清单时把 `_HG.todos = todosOf(rows)` 与 `d.todoRowId = todoRowAt(rows)` 同出同进——往前取页不重写；`todoList(list, rowId)` 写 `todoRowId`）；`panel.js`（`_hgJumpRow(rowId)` 转调 `_HG.v4Cur.render.reveal`，返回 false 时给横幅；`subpane/model.js` 的 `actsView` 带 `rowId`（没有给 null）、`subpane/dyn.jsx` 的 `data-hg-act` 写它）；`harness.css`（`.hg-dyn-jump` 选择器换成 `[data-fl-flash]`） | `flow-ledger.test.mjs`（`actOf` 的夹具与期望加 `rowId`；新增 `todoRowAt` 用例与变异对照）；`reveal` 的真跑用例在 `flow-live.test.mjs`（不在手里 false、三层摊开、查阅组代表行、已挂不跳、未挂跳并等三帧、180 帧停、重闪、销毁信号、不预关跟底；replay 的清单与行号同出同进；`_hgJumpRow` 横幅；关键断言带变异对照） |

**自测时要跟着改的既有锚点**（先记着）：`capsule.test.mjs:239` 的消息（t271）；`flow-ledger.test.mjs:31-32` 的 `deepEqual`（t271）；`model-menu.test.mjs:177 / 195` 的状态卡两行（5c-2 搬 `subpane/model.js` 后改读它）；`flow-live.test.mjs:405-409` 的 `'已停止'` 靶子（5c-3 换文件）；`side-memo.test.mjs` 三处 `_subDirTickStop`（5c-3）；`capsule.test.mjs:356-358` 的走字守卫（5c-2）；`tests/test_lifecycle_guards.py:66 / 101`（5c-3 / 5c-2）。

#### 阶段 5c-2　动态页迁 React（自愈链退役）

| 编号 | 改动 | 需求来源 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| F5c2-1 | 动态页六分区（会话状态 / 进程 / 后台命令 / 最近工具 / 回合历史 / 当前文件）换成组件：`web/js/harness/subpane/model.js`（纯函数视图模型）+ `web/js/harness/subpane/dyn.jsx`（`DynPage`） | 「Harness全线接入react架构统一嘛？能统一的都统一掉」；增量清单「动态页六分区」 | 手写 innerHTML + 一个 9 支的点击委托；六区里五个分支是死的。`_HG.dyn / todos / agents` 不是受管字段（产出方到处就地改、探针直接读形状），**不升受管**——照胶囊的做法：`renderSideStatus()` 每次调就记一拍（`capsuleRev` 计数，零新增字段），组件盯计数、按 `now` 向宿主要整份视图（`_hgDynOn.view`），只在激活时重算；一秒的钟只在有在跑计时时走（`core/timers.js` 的 `interval`，卸载即停）；分区独立 `try/catch`（一区抛只画那区占位） | `subpane/model.js`（`statView / shellsView / todosView / actsView / turnsView / filesView` 与 `THINK_TXT / TURN_ICO / FILE_TOOLS`；只 import `../base.js`、`../duration.js`）；`subpane/dyn.jsx`（`DynPage` + 六个分区组件，行是 button、`.hg-dyn-act` 里是并列的两颗 button 不嵌套）；`panel.js`（删 `_hgDynRender / _sec / _dynShells / _dynStat / _dynTodos / _dynActs / _dynTurns / _dynFiles / _hgDynClick` 与三个常量；新增 `_hgDynStatInput / dynView(now) / _hgDynOn`；`renderSideStatus` 改成只记一拍 + `_hgInputState`）；`subpane.js`（删 `_HG_DYN_SKELETON`；`_subDynEnsure` 改成 `mountInto(sc, DynPage, { store: _UI, on: _hgDynOn, tid: _SUB_DYN })` 并把卸根记 `tb.onDestroy`；`_subReset` 去 `set_dynEl(null)`）；`main.js`（删 `_hgDynTick` 走字定时器段与 `set__dynRaf(0)`、退役注释、相关 import）；`state.js`（`dynEl / _dynRaf` 与两个 setter 退役）；`harness.css`（`.hg-proc-row` 改成 button 的归零；新 `.hg-dyn-actb` 归零） | 新增 `tests/js/subpane-react.test.mjs`（初版视图模型 9 条 + DynPage/DirPage 服务端渲染 3 条 + 接线 1 条 = 13 条；审计整改后加分区隔离与秒表门控真跑，为 17 条；关键断言带变异对照）；`model-menu.test.mjs` 状态卡两行改读 `subpane/model.js`；`capsule.test.mjs` 的走字守卫断言换掉、`!_HG.subOpen` 计数 2→1、定时器那条测试改写；`hg-poll.test.mjs` 去掉 `_hgDynTick` 段；`NATIVE_RAF_LEFT` 收掉 panel.js |
| F5c2-2 | 自愈链退役：「动态页失联重联 + 每秒走字」的 `_hgDynTick` 整段删；`renderSideStatus` 不再 rAF 合帧；`_dynRaf` 退役 | 清单第 2 节拍板「动态页的自愈链随动态页组件化退役，组件自己计时；重建由伪 tab 的重建登记负责」 | 旧画法每秒重建 innerHTML 才要「失联重联」与「只改 textContent 的走字」两件补丁；组件挂在 sc 里、走字归自己的拍子，两件补丁都没有存在的理由。rAF 合帧原本是防 innerHTML 重建把点击挤落空——React 自己合批 | 同 F5c2-1 的 `main.js / state.js / panel.js`；测试锚点同步同上一行 | 同上 |
| F5c2-3 | 活动行 / 待办行点击接通 P32（组件 `on.jumpRow(rowId)` → `_hgJumpRow` → 会话流 `reveal(rowId)`） | 清单第 2 节「P32 修法」 | P32 的数据侧在 5c-1 已落；这里把动态页的点击接到新入口（原委托分支随 `_hgDynClick` 退役） | `subpane/dyn.jsx`：活动行 button 的 `onClick={() => on.jumpRow(a.rowId)}`、待办行用视图带的 `todos.rowId`（`_HG.dyn.todoRowId`）→ `on.jumpRow`；`panel.js` 的 `_hgDynOn.jumpRow` 转 `_hgJumpRow` | `subpane-react.test.mjs`（DynPage 渲染里 `data-hg-act="9"` 写的是行号） |

#### 阶段 5c-3　目录页迁 React（列表秒表退役）

| 编号 | 改动 | 需求来源 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| F5c3-1 | 子智能体目录换组件：`subpane/model.js` 加 `briefDupDesc / dirRows / dirRowView`；新 `web/js/harness/subpane/dir.jsx`（`DirPage`） | 「Harness全线接入react架构统一嘛？能统一的都统一掉」 | 目录整页 innerHTML 重建 + 1 秒原生 `setInterval`。行算法抽纯函数、rid 补发留宿主（`_hgRplSeq` 持久发号）；组件自己秒表（只在有运行行时起拍，卸载即停）；折叠态 `_dirExpanded` 留模块内（跨会话的宿主状态）；`_subDirRows / _subDirRowHtml / _subDirTick / _subDirTickStop / _subDirPaint / _hgBriefDupDesc` 删；`_subDirRowClick` 冻结不动（测试按函数头切） | `subpane.js`（新增 `dirView(now)` 与 `_hgDirOn`；`_subDirEnsure` 改成 `mountInto(sc, DirPage, …)` + `onDestroy`；`_subDirOpen` 改走 `_subDirEnsure`；`_subReset` 去 `_subDirTickStop`、`_subActivate` 去 `_subDirPaint`；导出表去 `_subDirPaint / _subDirTickStop`）；`panel.js`（`_subDrop` 去 `_subDirTickStop` 与 `_SUB_DIR` 导入）；`main.js`（`_subBodyEl` 委托的 `[data-hg-dir]` 分支删——行自己接点击；导入去 `_subDirRowClick`） | `subpane-react.test.mjs`（`dirRows` 去重排序发号、`dirRowView` 三态与摘要让位、`DirPage` 渲染 + 变异对照）；`side-memo.test.mjs` 去掉 `_subDirTickStop` 替身 / 两条断言与变异；`flow-live.test.mjs` 的 `'已停止'` 靶子换到 `subpane/model.js`；`NATIVE_INTERVAL_LEFT` 收掉 subpane.js |

#### 阶段 5d-1　壳本体的字段与读点（不碰画法）

| 编号 | 改动 | 需求来源 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| F5d1-1 | `_sub.active` 变成访问器（真值只剩仓库的 `subActive`）：5 处「`_sub.active = x; _HG.subActive = x;`」并成一句；`display` 读点 3 处换读 `_HG.subOpen`（清场记侧边、`_subShow` 早退、`_subRestoreActive` 的 `paneHidden`）；`teampanel._paneShown` 换字段读；`_subShow` 的 rAF 换 `core/raf.js` 的 `raf` + `tabSignal(_hgConn)`；`base.js` 加受管字段 `subTabs: []` | 清单第 2 节「`_sub.active` 改成从受管字段取的访问器，真值只剩 `subActive` 一处」；`AGENTS.md`「等渲染帧只走 `core/raf.js`」 | 每次写激活要记得写两处（漏一处胶囊与壳就对不上）；节点上的 display 与字段成对写，但读的地方仍然在问节点；`_subShow` 的下一帧是最后一个原生 rAF 存量 | `subpane.js`（声明处 `get active() / set active(v)`；4 处写点并句；3 处读点换 `_HG.subOpen`；`_subShow` 的 rAF 换 `raf(…, _hgConn ? tabSignal(_hgConn) : undefined)`，导入 `raf / tabSignal / _hgConn`）；`panel.js`（`_subDrop` 的 active 写点并句）；`teampanel.js`（`_paneShown` 读 `_HG.subOpen && _sub.active === _SUB_TEAM`；导入去 `_subPaneEl`）；`base.js`（`subTabs: []` 与注释） | `capsule.test.mjs` 写点计数与原文钉（subpane `_HG.subActive =` 4→1、panel 1→0；补访问器两条 + setter 不写仓库的变异）；`side-memo.test.mjs` 的 `runReset` 替身换 `_HG.subOpen`、变异 ② 换原文；`topbar.test.mjs` 字段集加 `subTabs`；`NATIVE_RAF_LEFT` 收掉 subpane.js |

#### 阶段 5d-2 / 5d-3　tab 条的数据出口 + 组件 + 撤委托

| 编号 | 改动 | 需求来源 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| F5d2-1 | `_subTabsPaint` 拆成 `_subTabsView`（纯读：画序、类名、图标、悬浮说明、✕ 提示）+ `_subTabsSame`（逐格比）+ `_subTabsPaint`（没变不写、变了写仓库 `subTabs`）；`_subReset` 的 `_subTabsEl.innerHTML = ''` 换成 `_subTabsPaint()`（空快照）；`subpane.js` 的导入表去 `_subTabsEl`（`state.js` 里的声明与导出处留到第三块清） | 清单第 2 节「`_sub.tabs` 保留为模块内状态」、`subTabs` 升受管字段 | 切会话时 React 根还挂着，用 innerHTML 清空就是把 React 管的 DOM 挖掉；自愈 tick 每 2 秒调一次 publish，幂等后只是一次快照比较 | `subpane.js`（三个函数；`_subReset` 那一句；导入表；`_subTabsPaint` 名字保留导出） | `tests/js/sub-tabs.test.mjs`（`_subTabsView` 画序 / 类名 / 提示、`_subTabsPaint` 幂等与空数组，带变异对照） |
| F5d3-1 | tab 条换成组件 `web/js/harness/subpane/tabs.jsx`（`SubTabs`），挂在 `composer/host.js` 的 `SLOTS` 末尾（`SLOTS` 共 17 项，槽节点是模板里现成的 `[data-hg-subtabs]`）；`main.js` 的 `_subTabsEl.onclick` 委托整段删，换成 `subTabPick / subTabClose` 两个函数挂进 `composerMount` 入口表；模板槽上方加一句注释；`harness.css` 的 `.hg-sub-x2` 补 button 归零（✕ 从 span 改成 button） | 「Harness全线接入react架构统一嘛？能统一的都统一掉」 | tab 条是壳里唯一由 innerHTML 画的一块；不另起根（关闭链 `_harnessClose` 的 `composerClose` 卸全部根，被 `tab-signal.test.mjs` 整切真跑钉着）；外层 `.hg-sub-tab` 保持 div 自己接点击（冷启动探针 `tab.click()` 点的是外层；里面还有 ✕，不能嵌套 button） | `subpane/tabs.jsx`（+ 转译产物）；`composer/host.js`（import + 槽 + 头注释）；`main.js`（删委托、加两个函数、入口表加两项、模板注释） | `sub-tabs.test.mjs`（SubTabs SSR、`subTabPick / subTabClose` 切出来真跑、接线钉、变异对照）；`test_js_tooling.py` 的 `NODE_TEST_FILES` 登记两个新测试 |

**自测时要跟着改的既有锚点**（第二块全部阶段，先记着）：`capsule.test.mjs`（写点计数、走字守卫、定时器那条）；`side-memo.test.mjs`（`runReset` 的替身与变异 ②、`_subDirTickStop` 三处）；`flow-live.test.mjs` 的 `'已停止'` 靶子；`model-menu.test.mjs` 状态卡两行；`hg-poll.test.mjs` 的 `_hgDynTick` 段；`topbar.test.mjs` 字段集；`test_lifecycle_guards.py` 的 `NATIVE_INTERVAL_LEFT`（subpane.js）与 `NATIVE_RAF_LEFT`（panel.js、subpane.js）；`function_length_baseline.json`（`buildClaudeHarnessTab` 删了 tab 条委托后收紧）；四个快照（新增 `subpane/*` 两个组件与 `model.js`，`subpane.js` 少 `_subTabsEl` 多 `raf / tabSignal / _hgConn`，`host.js` 多 `SubTabs`，`teampanel.js` 少 `_subPaneEl`）。

### 第三块　页面骨架与委托

现状（改之前）：`main.js` 1042 行（`buildClaudeHarnessTab` 842 行）——手写 innerHTML 模板画整棵 `.hg` + 17 个空槽（`composer/host.js` 的 `SLOTS` 每槽一个 `createRoot`）+ 三段流级点击委托（`_hgFlowClick` / `_hgFlowClick2` / `_hgMsgAct`）+ 右键引用菜单（`contextmenu` 委托建 `.hg-ctxmenu` 挂 `body`）+ 欢迎页 `showWelcome()` 与斜杠结果卡 `renderSysCard / addRow / hideWelcome` 往 `_hgFlow` 写 `innerHTML` / 追加节点 + 恢复会话模态拼串自建 `.hg-modal-ov`；`state.js` 59 行放 DOM 节点引用。调研：`.temp/unify/block5/block3_调研.md`、`block3_设计.md`（不入库）。

#### 阶段 5e-1　页面骨架换 React 根（模板串与「每槽一个根」退役）

| 编号 | 改动 | 需求来源 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| F5e1-1 | 整页骨架换成一个 React 根：新 `web/js/harness/page/frame.jsx`（`PageFrame` 画 `.hg` 整棵：`Side` / `Main` / `SubPane` + 隐藏的文件框 + `CtxMenu`）与 `page/host.js`（`pageMount(wrap, on)` = `createRoot(wrap)` + `flushSync(() => _root.render(...))`；`pageClose()` 先把 `_root` 置空再 `unmount`——卸根时抛了也不残留）；17 个槽变成骨架里的子组件直接放进原容器（`data-hg-*` 槽容器逐节点保留）；删 `composer/host.js`（`SLOTS / composerMount / composerClose` 退役），`shell.js` 的 `composerClose()` 换 `pageClose()`；Proxy 状态从 `shell.js` 直接改 DOM 变成受管字段 `_UI.proxy = { txt, cls }`（`hgProxyRefreshState` 写、`ProxyBtn` 订阅），`shell.js` 在 `document` 上的 Proxy 点击委托删；`main.js` 的模板串与 `_hgQ` 查询删，新建 `pageOn` 入口表（原 `composerMount` 的 on + 静态按钮 `newChat / recoverOpen / subagentCfg / skillsRepo / proxyOpen / subClose` + 输入框事件 `inputKey / inputChanged / inputScroll / inputPaste / fileChange` + `node(key, el)` 原生节点回调） | 「Harness全线接入react架构统一嘛？能统一的都统一掉」「凡是没用的代码，删！退役的旧代码，一个不留！」（清单第 1 节表「三、页面骨架与委托」） | 模板是最后一块手写整页结构；每槽一个根要靠 `unmountAll` 收集卸根，一个根一次卸完；整棵骨架同步提交（`flushSync`）后续装配（`V4Main` 等同步取 `nodes.*`）才立即可用（隔离套件 P61 的现场随换根重新核对，见 F5e3-1）；保留类名 / `data-hg-*` / 槽容器是因为样式（`[data-hg-*] { display: contents }` 一条规则列全部槽名）与冷启动探针 / `teamMount` 按这些节点找 | `page/frame.jsx`（+转译 `page/frame.js`）：`Side`（新建 / 恢复 / 搜索槽 / 会话列表槽 / 子代理模型 / 技能仓库 / `ProxyBtn` / 扩展槽）、`Main`（top / mtabs / flowwrap（rail + flow（`FlowExtras`） + jumpslot + capslot） / card-wrap（queuebar / quotebar / attbar / input-card（askslot / Head / input-stack（overlay + textarea） / mention / foot）） / popslot）、`SubPane`；原生节点经 `on.node(key, el)` 交回宿主（`subRes` 交 `_subBindResize`、`subBody` 挂 `subBodyClick`、`subTabs` 挂 `subTabsWheel`）；`page/host.js` 新增；`shell.js`（`pageClose`、`hgProxyRefreshState` 写 `_UI.proxy`、删 proxy 点击委托、清场复位 _UI 四字段 `_UI.set({ ctxMenu: null, welcome: false, sysCards: [], proxy: { txt: '检测中…', cls: '' } })`——q263）；`base.js` 的 `_UI` 新字段 `proxy / welcome / sysCards / ctxMenu`；`main.js`（删模板、删 `_hgQ`、`pageOn` 表、`bindNode` 用 `node` 回调、`wrap` 改局部变量） | 新增 `tests/js/page-shell.test.mjs`（子组件 stub 后真渲染 `PageFrame`：类名 / data 位 / 初始隐藏 / 槽里画的是哪个组件与收到的入口 / Proxy 钮读 `proxy` 状态、无状态写「检测中…」+ 变异对照）；`composer.test.mjs`（槽断言改读 `page/frame.jsx`、卸根改成 `pageClose` 真跑「抛了不残留」、`flushSync` 断言改 `page/host.js` 的 `_root.render(`、`setQuote / _hgNarrowSync / harnessPerm` 真跑换 `nodes`、`_hgCostEl` 改本地变量）；`tab-signal.test.mjs`（关闭链 `pageClose`）、`team-panel.test.mjs`、`topbar.test.mjs`、`side-list.test.mjs`、`sub-tabs.test.mjs`、`queue-bar.test.mjs`、`jump-btm.test.mjs`、`split-drag.test.mjs`、`side-memo.test.mjs`、`capsule.test.mjs`、`mcp-pop.test.mjs`、`pop-layer.test.mjs`、`proxy-badge.test.mjs`、`skills-close.test.mjs` 锚点同步（t285～t289）；`test_trim_internal_features.py`（侧栏扩展槽挪 `page/frame.jsx`、`mountSideExtras(wrap)`，t292） |

#### 阶段 5e-2　欢迎页 / 斜杠结果卡（P34）/ 恢复会话模态状态化

| 编号 | 改动 | 需求来源 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| F5e2-1 | 欢迎页与 P34 斜杠结果卡改由状态画：`_UI.welcome`（bool）与 `_UI.sysCards`（数组，整份换引用）；新 `page/welcome.jsx`（`Welcome`）与 `page/syscards.jsx`（`SysCards`，`{ title, rows }`）；`PageFrame` 的 `.hg-flow` 容器里画 `FlowExtras`（`welcome ? <Welcome /> : null` + `<SysCards list={cards} />`，自订阅不带着整页重画）；`sessions.showWelcome()` → `_UI.set({ welcome: true, sysCards: [] })`；`chatctl.renderSysCard(title, rows)` → `_UI.set({ welcome: false, sysCards: get().sysCards.concat([{ title, rows }]) })`（q266 起不自己回底：回底由 `SysCards` 的 layout effect 经 `on.cardsLanded` 做）；`v4main.v4Switch` 的 null 分支去 `_hgFlow.innerHTML = ''` 留 `showWelcome()`、非空分支 `_UI.set({ welcome: false, sysCards: [] })`；`flow/convhost.mountConversation` 从 `host.replaceChildren()` 改为只摘上一次的 `.fl-root`（`close()` 补 `el.remove()`）——流容器里 React 画的欢迎页 / 卡与流根共存 | 「React也用上吧！要搞就搞全套」；清单第 1 节「欢迎页、恢复会话模态」、第 2 节 P34 拍板（本地系统卡留在状态里，不进投影；切会话 / 新会话 / 进会话时清掉） | 旧写法把 React 管的容器当 vanilla 容器写 innerHTML / 清空（`convhost` 的 `replaceChildren` 会把 PageFrame 画的欢迎页 / 卡连根拔掉）；状态化后两件东西与仓库同一条时序（切会话那一句写状态），组件只按状态画 | `page/welcome.jsx`、`page/syscards.jsx`（+转译）新增；`page/frame.jsx` 的 `FlowExtras`；`base.js` 字段；`sessions.js`、`chatctl.js`、`v4main.js`、`flow/convhost.js` 如上；`chatctl.js` 删 `addRow / hideWelcome` 与 `esc / _hgFlow` 未用导入 | `page-shell.test.mjs`（欢迎页出 / 有卡时欢迎页不在 / 系统卡按行画 / 空列表不画 + 变异对照；`showWelcome` 与 `renderSysCard` 切出真跑：状态、追加不覆盖、整份换引用（不自己回底）；`v4Switch` 两处状态写入口；`convhost` 只摘 `.fl-root` 与 `close` 摘根）；`jump-btm.test.mjs`（`chatctl` 零处回底、`SysCards` 的 layout effect 与入口表 `cardsLanded` 源码钉）、`flow-sub.test.mjs`、`v4-store.test.mjs`、`flow-turn.test.mjs`、`ask-card.test.mjs` |
| F5e2-2 | 恢复会话模态改组件：新 `page/recover.jsx`（`RecoverModal({ rows, onRecover, onClose })`：空态一句话、逐行「恢复」钮（`onRecover(i)` 成功才标「已恢复到列表」并去掉按钮）、关闭钮 `data-hg-r-close`）；`main.js` 的 `recoverOpen` 仍先 fetch `/api/harness/recoverable`、宿主算好 `rows: { i, title, meta, done }` 再 `openModal(wrap, RecoverModal, { rows, onRecover }, '[data-hg-r-close]')`；旧 `ov.innerHTML` 拼串与自建遮罩删 | 清单第 1 节「恢复会话模态」 | 模态机制（`pop/modalroot.js` 的 `openModal`）早就有，这里只是把拼串内容换成组件；行的文本（相对时间 / 大小 / 项目名）是宿主算的，组件不认识会话页模块 | `page/recover.jsx`（+转译）；`main.js`（`recoverOpen` 改 `openModal`、`RecoverModal` 导入） | `page-shell.test.mjs`（空表文案、两条行（一条已恢复）的结构与按钮、关闭钮、`data-i`、变异对照「已恢复的行又给恢复按钮」、`recoverOpen` 的 `openModal(..., '[data-hg-r-close]')` 源码钉） |

#### 阶段 5f-1　点击委托与右键引用菜单换组件事件

| 编号 | 改动 | 需求来源 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| F5f1-1 | 流级点击委托退役，按钮动作改由组件经 `hooks` 交宿主：`flow/items.jsx` 的 `call(hooks, name, ...args)`（钩子缺失 / 抛错不上抛）；`UserBubble` 的 `.h-ucopy / .h-resend / .h-edit`、`TextRow` 的 `.h-acopy / [data-hg-rewind]`、`TeamCard` 的「查看完整过程」各加 `onClick` 调 `msgCopy / msgResend / msgEdit / msgRewind / teamGo`；附件片 `.fl-atts` 的 `[data-img]` 调 `openImg`；正文两类可点（文档路径链接、代码块复制钮）由 `mdClick(hooks)` 挂 `Markdown` 与 `MarkdownLive` 的根 `onClick`（文档路径先判，`stopPropagation`）；`main.js` 新建 `flowAct` 对象（`msgCopy / msgResend / msgEdit / msgRewind / copyCode / openDocLink / openImg / quoteMenu / teamGo`，每支按新形态显式传参、行为体搬自三段旧委托）经 `V4Main.setFlowHooks(flowAct)` 注册；`v4main.js` 的 `allHooks()` = `agentHooks + _flowExtra`（主窗 `flowHooks()` 与子窗格 `v4SubOpen` 都并上）；`main.js` 的 `_hgFlowClick / _hgFlowClick2 / _hgMsgAct` 三段委托与监听删；`teamdirect.js` 的 `teamRowClick` 退役（导出去一名） | 清单第 1 节「点击委托换成组件事件」；「凡是没用的代码，删！」 | 旧委托靠 `e.target.closest(选择器)` 从 DOM 上反找宿主再读 `dataset` 数据位（两边任何一处改名都是静默失效）；组件本来就知道是哪一行，直接面对传值即可；HTML 串渲染出来的链接与代码块钮由容器根的 React 事件接住（React 在根上合成，不需要流级监听） | `flow/items.jsx`（+转译）：`call`、`mdClick`、`UserBubble`（根 `onContextMenu`、`.fl-atts` onClick、三颗按钮）、`Markdown` / `MarkdownLive` 根 `onClick`、`TextRow`（`rwa`、根 `onContextMenu`、`[data-hg-rewind]` 的 `onClick`、`onCopy`）、`TeamCard` 的 `teamGo`；`main.js`：`flowAct`、删三段委托与监听；`v4main.js`：`_flowExtra / allHooks / flowHooks`、`setFlowHooks`（导出表）；`teamdirect.js` 删 `teamRowClick`；`harness.css` `.hg-ctx-item` 补 button 归零（见 F5f1-2） | `tests/js/flow-delegate.test.mjs` 整份按新形态重写（t296 补两份组件事件真跑后 10 条）：组件 SSR 量按钮 / 数据位（`data-rtext`、`data-rwa` 前 60 字 + 变异）；`flowAct` 切出真跑（复制 trim / 空串 / 失败不亮勾、重发闲发忙排队被拒不动、编辑回填与附件顺序、回滚三道拦（忙 / 无会话 / 无锚点）+ POST + `realign` + 成功/失败/断网三路（第四道「资格」由组件侧决定：中间说明不画回滚钮）、代码块复制、文档链接、大图、右键菜单、teamGo + 变异）；`mdClick` 真跑（文档优先、代码块去尾换行、都不是不动 + 变异）；`_hgQuoteOf` 原地真跑保留；组件调的 hooks 名与 `flowAct` 方法双向对账；旧类名只留在有意沿用的六颗按钮上；`team-direct.test.mjs`（`teamGo` 入口与 `teamRowClick` 退役）、`flow-turn.test.mjs`（`rwa` 变异）、`v4-store.test.mjs`（`allHooks`） |
| F5f1-2 | 右键引用菜单状态化：`_UI.ctxMenu = { x, y, who, text } | null`；新 `page/ctxmenu.jsx`（`CtxMenu`：状态有菜单才画 `.hg-ctxmenu`（`position: fixed` 贴鼠标，`useLayoutEffect` 夹在视口内）、一颗「❝ 引用此消息」钮 `data-hg-ctx-quote` → `on.ctxQuote()`；`useEffect` 在 0ms 后挂 `mousedown / resize / keydown(Esc)`（点外面 / Esc / 缩放 → `on.ctxClose()`），清时摘掉）；`PageFrame` 挂它；`main.js` 的 `_hgFlow` `contextmenu` 监听与旧菜单 DOM 构建删，`_hgQuoteOf` 保留（宿主入口 `flowAct.quoteMenu(e)` 调它，命中才 `preventDefault()` 并写 `ctxMenu`）；`pageOn` 加 `ctxClose`（`_UI.set({ ctxMenu: null })`）与 `ctxQuote`（读菜单 → 清空 → `setQuote({ who, text })`）；`shell.js` 清场复位 `_UI` 四字段（q263，见 F5e1-1） | 同 F5f1-1；清单第 2 节「右键引用菜单状态化」 | 旧菜单是 `body` 上的一个裸节点，靠全局点击文档关；状态化后菜单跟页内其余浮层同一条路（状态 ← 事件），关菜单的三种手势收在组件自己的 effect 里 | `page/ctxmenu.jsx`（+转译）；`page/frame.jsx` 挂载；`base.js` 字段；`harness.css`（`.hg-ctx-item` 归零：button 化）；`main.js`（`flowAct.quoteMenu`、`pageOn.ctxClose / ctxQuote`、删旧监听与菜单构建）；`shell.js` 清场 | `page-shell.test.mjs`（无菜单不占位、有菜单 fixed + 按钮 + 无状态读的变异；`ctxClose / ctxQuote` 切出真跑：写引用条并收起、无菜单不动、变异不清菜单）；`flow-delegate.test.mjs`（`quoteMenu` 命中/不命中 + 变异）；`topbar.test.mjs`（`_UI` 字段集加 `ctxMenu`）；`page-shell.test.mjs`（清场四字段切行真跑）；`tab-signal.test.mjs`（关闭链真跑断言 `_UI.set` 收到四字段） |

#### 阶段 5f-2　`state.js` 的 DOM 引用清零 + `main.js` 缩成装配

| 编号 | 改动 | 需求来源 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| F5f2-1 | 新 `web/js/harness/domrefs.js`：`nodes = { wrap, flow, input, rail, file, inputCard, subPane, subBody, subTabs }`（全 null 初值；`overlay` 只有 `main.js` 一处读写，改闭包变量了——q267）+ `bindNode(key, el)`（只认表里的键）+ `set__hgFlow / set__hgInput`（回归页的写入口）；`state.js` 重写成只剩非 DOM 共享状态（`_hgConn / _hgCtxInFlight / _hgCtxPollPending / isNearBottom`（读 `nodes.flow`）/`_hgHasHistory` 与三个 setter）——原来 20 多个节点 / DOM setter 全删；各模块改 `import { nodes } from './domrefs.js'` 并把 `_hgWrap / _hgFlow / _hgInput / _hgSubPaneEl / _hgSubBodyEl / _hgSubTabsEl / _hgOverlayEl / _hgFileEl / _hgRailEl / _hgInputCard` 等换成 `nodes.*`（`mcp-pop / ask-md / skills / modal / managers / teamroster / uistate / teampanel / subpane / sessions / state / input-fx / chatctl / panel / v4main / main`；`fx.js` 只是把 `_hgCostEl` 搬本地）；`_hgCostEl` 搬进 `fx.js` 模块级 let（只本模块用）；`_codeIO` 搬进 `ask-md.js` 本地 let + 导出 `resetCodeIO()`；`_hgQ` 退役（`chatctl` 一处改 `nodes.wrap.querySelector`）；`tools/js-tooling/gen-regress.mjs` 加 `NODE_ALIAS = { _hgFlow: 'flow', _hgInput: 'input' }`（`NODE_FILE = 'js/harness/domrefs.js'`）并重生成 `web/js/regress.js`（`REG` 改 `() => nodes.flow` 等、`WRITABLE` 指 `set__hgFlow / set__hgInput`） | 清单第 1 节「`state.js` 的 DOM 元素引用清零」与完成判据「`state.js` 的 DOM 元素引用归零」；`AGENTS.md` 状态与路径 | 节点引用与共享状态混在一起，新骨架的 ref 回调要写它们却分不清谁是 DOM；`nodes` 表收拢成一处置空 / 覆盖，`state.js` 只留与 DOM 无关的共享状态。只本模块用的两个节点（容量卡锚点、代码块 IO）搬回本地变量（模块顶层 `let`，测试可切出真跑），不留只有一处用的全局表项 | `domrefs.js` 新增；`state.js` 重写；16 个模块改成 `nodes.*`；`fx.js / ask-md.js` 本地变量；`chatctl.js` 的 `_hgQ` 改 `nodes.wrap.querySelector`；`gen-regress.mjs` 与重生成的 `regress.js`；四快照刷新（`dep-graph.json` 223 模块、`modules.txt`、`dep-graph-baseline.json`；`app-globals.json` 重算后与入库一致） | `page-shell.test.mjs`（`domrefs` 九键初值 / `bindNode` 只认表里的键 / 两个写入口 + 变异；`state.js` 导出清单 / 源码无 DOM 名字 / `isNearBottom` 三条边界 + 阈值变异 / `_hgHasHistory`；`regress.js` 与生成器别名断言）；受影响 JS 批 52 份全绿（新增 1 份 `page-shell` + 重写 1 份 `flow-delegate` + 改 24 份锚点，t285～t299 / t300～t305）；`test_module_exports.py`、`test_state_guards.py`、`test_lifecycle_guards.py` 等 42 份扫 `web/js` 的 Python 守卫 1228 条全绿 |
| F5f2-2 | `main.js` 缩成装配入口：清 7 个存量未用导入（`ICO / _hgRailEl / _peerDesc / _SUB_AIBR / _SUB_DIR / _subReplay / _HG_THINK_TOK`，L2-6 顺手清）；输入框事件体搬出（`inputKey / inputChanged / inputScroll / inputPaste / fileChange`）；`buildClaudeHarnessTab` 从 842 行缩到 716 行（整改两次收紧：721 → 718 → 716），`tests/function_length_baseline.json` 收紧 842 → 721 → 718 → 716 | 「`main.js` 缩成装配入口」（清单第 1 节）；`AGENTS.md`「超线的存量只许缩短，拆短了就 `--update-baseline` 收紧」；L2-6 | 模板、`_hgQ`、三段委托、流动作都搬走后，建页函数只剩装配：建 wrap → `pageMount` → 注册 `flowAct` / `teamMount` / 轮询；未用导入是第二块审计指出的存量，动这个文件时一并清 | `main.js` 如上；`function_length_baseline.json` 收紧 | `test_function_length.py`、`test_module_exports.py`、`test_comment_hygiene.py` 全绿；L2-6 了结 |

#### 阶段 5e-3　P61 处置

| 编号 | 改动 | 需求来源 | 为什么这么改 | 怎么改的 | 测试在哪 |
|---|---|---|---|---|---|
| F5e3-1 | P61（`tests/test_regression_isolated.py::test_composer_roots_do_not_push_the_first_timeline_behind_the_leading_fill`）按新骨架改写：同步挂载的落点从 `composer/host.js` 换成 `page/host.js`；拿掉 `flushSync` 后的期望从「探针报『首屏投影是 260 行』」换成「探针报出『页面里那一段抛了』或『会话面板没建出来』」 | 清单第 2 节 P61 拍板（「现场还在就按新文件改写对照，不在就删」）；第二块终审遗留 P61 的待办 | 实跑（沙箱副本 `_full_web_copy` + `big_probe`：空跑一遍 + `flushSync` 在的两遍 + 拿掉的一遍，`.temp/unify/block5/p61_try.py` 结果 `p61_try.txt`）：带同步挂载 `good ok=True`；拿掉后 `bad ok=False`，第一条 `TypeError: Cannot read properties of undefined (reading 'store')`（`页面里那一段抛了`）加「会话面板没建出来，消息区不在页面上」——整页骨架不再同步提交时 `pageMount` 返回后 `nodes.*` 全是 null，后续装配直接抛错。旧的「同进程第二遍调度顺序把首屏投影推到补页后」现场随「每槽一个根」退役，但「同步挂载必需」这条守卫仍然有效（更硬：拿掉就建不出页面），所以按「按新文件改写对照」保留 | `tests/test_regression_isolated.py` 这一条用例的 docstring 与对照路径 / 计数（`_root.render(` 各一处）/ 断言（t295）；`composer.test.mjs` 的 `flushSync` 断言已同步到 `page/host.js`（F5e1-1） | `tests/test_regression_isolated.py::test_composer_roots_do_not_push_the_first_timeline_behind_the_leading_fill` 实跑（t295 改写后单跑，见第 4 节） |

## 4. 自测、审计、终审的记录

### 第一块　弹层

**口径**：实现全部落定（阶段 5a、5b 与子代理的技能仓库都审查完）之后统一自测；只测改动面——「读了被改源码的」测试清单由脚本每次从磁盘重新生成（`.temp/unify/block5/mklist.py`：`tests/js` 114 个单测文件里 40 个读到了被改的源码，`tests/` 169 个 Python 测试里 13 个），跑法与输出都在 `.temp/unify/block5/`；不跑全量、不跑隔离套件整文件。

**第 1 轮**（2026-12-21，实现落定后首跑）：

| 面 | 结果 | 红的归因与处置 |
|---|---|---|
| 新测试 `mcp-pop.test.mjs`（按新形态重写 15 条） | 12 绿 3 红 → 15 绿 | 全是测试自己的毛病：不带值的属性经服务端渲染是 `="true"`（既有断言的同一写法）、`mcpCallRows` 最多 20 条而最旧一条的下标写成了 24、「新的在上」的切片点撞了页签上 `data-mcp-calls-n` 的前缀 |
| 新测试 `pop-layer.test.mjs`（新建：视图模型 4、组件 8、弹层开合 1、会话页接线 3） | 7 绿 9 红 → 16 绿 | **两处产品问题**：输入框衬底里文件路径的底色类名丢了（F5-修 1）、容量卡百分比的长尾小数（F5-修 2）；其余是测试自己的毛病（记号范围多算一个字符、受控下拉只在选中的那一项带 `selected`、输入框的 `value` 排在最后、vm 那边造的对象原型不同要化成本 realm 的值、`popPick` 是同步入口要等微任务、预警线那条样本拿 85% 当成「变红」——红是 95 起）。纯函数与切出来的真函数补了 13 处变异对照 |
| 37 份读了被改源码的既有单测 | 585 条 571 绿 14 红 + 1 份加载失败 → 见第 2 轮 | **两处产品问题**（都在子代理的技能仓库里）：详情页卸载钮丢了找节点属性 `data-sk-uninstall`（F5-修 3）、主钮「安装 / 重装」的判定（F5-修 4，存量缺陷）；`pop/roster-row.jsx` 的函数名 `pick` 与超大会话探针注入脚本里的局部变量撞名，工具链 `regress` 的裸名扫描报假引用（函数改名 `selectCell`）；其余是测试锚点没跟到实现：主会话自己写的 `t246` 把 @ 下拉与衬底照组件的画法另拼了一份、拼错两处（改成直接渲染真组件）；`side-list` 关面板复位段多清的七样；`topbar` 拿 `pop` 当「没受管」的例子；`team-panel` 的替身切法；`guard-harness-gaps` 五处还盯着假元素；`team-direct` 的下拉文案位置与组头下标；子代理写的 `skills-react` 四处样本错。另 1 条是存量：`flow-cards` 的性能断言（见下） |
| 读前端源码的 Python 守卫（16 个文件，`test_js_tooling` 不跑其中跑全部单测的那一条） | 471 条 462 绿 9 红 → 见第 2 轮 | `test_claude_entry_mode.py` 两条钉着 MCP 弹层改前的源码（`mcpPopHtml / refreshMcpInfo` 已退役）——改成钉现在的事实并加两条（两处读同一个接口、弹层挂着才拉）；`test_js_tooling.py` 七条同根因——上面那个 `pick` 撞名 |
| 函数长度守卫 | 1 红 | `buildClaudeHarnessTab` 981 → 923，基线收紧 |

**第 2 轮**（修完复跑）：

| 面 | 结果 |
|---|---|
| 37 份既有单测 + `team-roster.test.mjs`（子代理按新形态整份改写，24 条、24 处变异对照） | 598 条 597 绿；唯一的红是存量 `flow-cards`「带空格硬段清单耗时」超过 1 秒上限——**在 HEAD 的导出副本上同一条同红**（`git archive HEAD web tests/js tools/web-build vendor` 导出到工程内 `.temp`，1307ms），本块没动 `web/js/harness/flow/`，记进第 5 节 |
| `pop-layer.test.mjs` | 21 绿（补了模态的壳 5 条：`openModal / mountInto` 真跑——三条关闭的路、点在模态里面不关、收口表统一关、登记失败照常开、`mountInto`，带 5 处变异对照；子代理报告里点明这一半原先是缺的） |
| `mcp-pop.test.mjs`、`skills-react.test.mjs` | 15 绿、17 绿 |
| 读前端源码的 Python 守卫 | 50 绿（`test_claude_entry_mode` + `test_js_tooling`；其余 15 个文件第 1 轮已绿、第 1 轮之后产品只动了 `roster-row.jsx` 的一个函数名与技能视图模型，这两个文件的重跑覆盖到了） |
| 工具链 | `analyze` PASS、`lint` 0 error、`regress --check` 一致（30 个名字）、`guards --check` PASS（恒真的 import 守卫 0 处）、`shell` PASS（壳桥 31 个成员、15 个模块 85 处调用）；`test` 子命令跑的是全部单测，留终审那一轮 |
| 第三轮（函数改名、模态壳用例落盘之后的整体复跑） | 37 份 598 条 597 绿，唯一的红仍是存量 `flow-cards` 性能断言 |
| 冷启动探针 `python tests/regression/big_probe.py`（合成数据，真实页面 + headless Chrome，不连正在运行的工具） | `ok`、`problems` 空。与本块直接相关的是「⋯ 菜单」那一趟：把输入卡挤窄 → ⋯ 出来、左边的钮藏起来 → 点它开菜单 → 点菜单里的「权限」→ **权限弹层贴着 ⋯ 出来了**（弹层左缘 524 = ⋯ 钮左缘 524、弹层底 647 与 ⋯ 钮顶 653 之间 6 像素——定位算法照设计落在真实页面上）→ 点 `.hg-top` 弹层收起 → 再开 / 点外面 / 变宽都收起。首屏、取到头、导轨、滚到底、子窗格、实时 16 步、逐字、切标签页、底部一行、上部各趟都过；读数在 `.temp/unify/block5/probe.txt` |

**没跑的**：隔离套件 `tests/test_regression_isolated.py`（61 分钟级，它的变异对照里有一支改 `chatctl.js`，留给终审按段跑）；全量（终审那一轮）；真机（用户验收）。

**第 5 步 审计**（2026-12-21，三路子代理白盒对抗，一轮）：三路都按 `docs/规范/审计规范.md` 只审不改、不动 git、不跑全量。正式报告 `docs/审计/工作区_a787后_harness弹层_审计报告_2026-12-21.md`（三路原文与整改台账都在里面）。

| 路 | 范围 | 结论 | 计数 |
|---|---|---|---|
| 甲 | 弹层机制（`pop/pos / layer / items` 与六个内容组件）、`overlay`、`composer/model` 的视图模型、`input-fx`、斜杠菜单、`main.js` 模板与 `popPick`、入口表、`base` 受管字段、`shell` 清场、样式 | PASS | P0 0 / P1 0 / P2 3 / P3 2 |
| 乙 | 模态壳（`modalroot`）、子代理模态、编队（`roster-model` + 两个组件）、容量卡（`ctxcard` + `fx` 容量卡段）、MCP 弹层（`mcp-pop` + `pop/mcp`） | PASS | P0 0 / P1 0 / P2 2 / P3 2 |
| 丙 | 技能仓库（`skills.js` + `skills/`）、铁律横切（生命周期 / 模块化 / 状态层 / emoji / 注释）、测试质量横切 | PASS（有遗留） | P0 0 / P1 0 / P2 2 / P3 3 |

合计 **P0 = 0、P1 = 0、P2 = 7、P3 = 7**。按 `AGENTS.md`「工作流」第 5 步：3 轮内没有 P0 / P1 不开复审对抗，整改后直接进终审。

**处置**（14 条全部处置：12 条已修——产品 6 处 `q242～q247`、测试 7 份 `t264～t270`；2 条不改记 L1-5、L1-6）：

| 编号 | 等级 | 发现 | 处置 |
|---|---|---|---|
| 甲 P2-1 | P2 | 弹层开着缩窗口跨过窄屏阈值，锚点 chip 被藏（矩形全 0）弹层飞走 | `q242`（`popPos` 把全 0 矩形当作不在页面上 + `_hgNarrowSync` 档位一变关弹层、斜杠菜单除外）；测试 `t264`、`t268` |
| 甲 P2-2 | P2 | `PopLayer` 的挂载后行为（document 监听、`popKeep` 豁免表、定位与尺寸观察）零覆盖 | `t269`（`pop-layer.test.mjs` 追加「弹层的壳·挂载之后」5 条 + 监听四处 / 定位五处变异对照） |
| 甲 P2-3 | P2 | 清单 F5a-4 声明的「接线用例加新入口」没落实 | `t268`（接线用例补 8 个入口断言）；F5a-4 回填本条实际状态 |
| 甲 P3-1 | P3 | `foot.jsx` 注释还引用已删的「卡片上的点击委托」 | `q247` 改成现在的理由 |
| 甲 P3-2 | P3 | `input-fx.js` 顶层两格缩进残留 | 不改（纯排版，重排会连带改测试锚点）→ L1-6 |
| 乙 P2-1 | P2 | MCP 弹层首帧显示上一场数据（清空晚一拍）+ 清场漏 `mcpSheet` | `q243`（`mcpPopOpen` 打开那一刻清、`shell.js` 清场补 `mcpSheet`）；测试 `t264`、`t265` |
| 乙 P2-2 | P2 | 容量卡悬浮延迟带信号、重画 / 缩放重贴两项零覆盖 | `t269`（容量卡挂载之后 2 条 + 悬浮链 1 条 + 变异对照） |
| 乙 P3-1 | P3 | `core/timers.js` 的 `timeout` 被提前 clear 时 abort 监听残留 | 不改（公共件，动它影响全工程）→ L1-5 |
| 乙 P3-2 | P3 | 编队「恢复默认」复用同 `_k` 行组件，交代框展开态不重置 | `q244`（每行换新键整表重挂）；测试 `t267` |
| 丙 P2-1 | P2 | 安装在途共用一个 `instKey`：装 A 在途点装 B，A 的按钮复活 | `q245`（在途集合 `instKeys`）；测试 `t266` |
| 丙 P2-2 | P2 | `skShowHome` 的滚动恢复排下一帧，可能被钳 | `q246`（`SkHome` 的 `useLayoutEffect` + `homeAt`）；测试 `t266`、`t270` |
| 丙 P3-1 | P3 | 三个技能组件在模块顶层取用 `ICO16` | `q247`（改成 JSX 内渲染期取） |
| 丙 P3-2 | P3 | 容量卡两条注释标注「用户令 / 用户定调」不带原话 | `q247`（原话在提交信息与文档里找不到——不冒充，删标注只讲规则） |
| 丙 P3-3 | P3 | `skPackInspect` 裸 `fetch` 无兜底（存量） | `q247`（换成 `_skFetch`） |

**整改后的定点复跑**（改动面）：

- 七份改过的测试各自单跑全绿：`mcp-pop` 15、`side-list` 13、`skills-react` 20、`team-roster` 24、`composer` 33、`pop-layer` 29、`guard-harness-gaps` 30。
- 40 份「读了被改源码的」前端单测全跑：**603 条 603 绿**（上一轮唯一存量红 `flow-cards` 性能断言这一轮也绿——整条 1142.8ms，上一轮 1151ms 超 1 秒上限）。
- 12 个读前端源码的 Python 守卫（`test_js_tooling` 排除跑全部单测那条）：445 条 444 绿 1 红——`dep-graph.json` 快照过期（`skills.js` 删了 `raf` 的 import）→ 刷四个快照（`tools/js_dep_graph.py`、`js_script_manifest.py`、`js_collect_globals.py`、`check_graph.py --update-baseline`）→ `test_js_tooling` 18 绿。
- 工具链静态项：`build.mjs --check` 一致（49 个 `.jsx`）、`analyze` PASS、`lint` 0 error（56 条存量 warning）、`regress --check` 一致（30 个名字）、`shell` PASS、`guards --check` PASS。
- 残留核对：`instKey`（单数）／`skills.js` 里的 `raf`／顶层 `const DL|PKG` 三组 grep 为空。

**第 6 步 终审**（2026-12-22，只这一轮全量；审计 3 轮内无 P0 / P1 不再对抗，只跑测试脚本）：全量清单由脚本从磁盘重新生成（`.temp/unify/block5/full/run_full.py`：`tests/test_*.py` 169 个 = 后端 168 个 + 隔离套件 1 个；后端 168 个分 4 批、隔离套件 31 个用例分 4 段，并发 3 跑，输出在 `.temp/unify/block5/full/`）。

| 面 | 结果 | 红的定性（每条红都单独重跑过，输出在 `full/rr_*.txt`） |
|---|---|---|
| 后端批 1（42 个文件） | 1361 passed, 2 skipped | — |
| 后端批 2（42 个文件） | 692 passed, **6 failed** | **产品 2**：`test_function_length` 的 `buildClaudeHarnessTab` 927 行（基线 923——q242 给 `_hgNarrowSync` 加的 `const was` + 两行注释 + `if` 共 4 行撑长）→ **L1-7**；`test_node_unit_tests_pass` 在 `tests/js/big-session.test.mjs` 的「本会话」源上红（`PreviewCards2` 的 null.length，同 L1-8）。**跑法 4**：`test_installer_dir_rule` 的 4 条断言 `tmp_path` 在 `tempfile.gettempdir()` 之下，全量批传的 `--basetemp` 在 `.temp/unify/block5/full/bt_b2`（不在下面）→ 不带 basetemp 单跑 9 passed |
| 后端批 3（42 个文件） | 686 passed, **16 failed** | 全是 `test_res_prepare.py`：全量批的 `--basetemp` 不在 `STATE_DIR` / `tempfile.gettempdir()` 下，`_writable` 拒写、状态回滚 → 不带 basetemp 单跑 29 passed（不是产品问题） |
| 后端批 4（42 个文件） | 1315 passed（+13 subtests） | — |
| 隔离套件段 1（8 个用例） | 7 passed, **1 failed** | `test_l1_boot_without_backend` 的 M04e「本会话」FAIL：页面异常 `PreviewCards2 … Cannot read properties of null (reading 'length')`（`flow/cards.js:60`）→ 同 **L1-8**；单跑两次：一次 SKIP（探针 CDP WebSocket 断连）、一次同红（本会话 FAIL，稳定复现） |
| 隔离套件段 2（8 个用例） | 7 passed, **1 failed** | `test_script_scroll_survives_a_resize_above_the_viewport`：长任务 3494ms 超 1000ms 上限 → 单跑 1 passed（113 秒）——并发负载下的噪声 |
| 隔离套件段 3（8 个用例） | 8 passed | — |
| 隔离套件段 4（7 个用例） | 6 passed, **1 failed** | `test_history_fold_looks_like_zcode_and_takes_no_room_when_shut`：CDP `WebSocketConnectionClosedException` → 单跑 1 passed（281 秒）——并发时 Chrome 连接断的噪声 |

**全量合计**：后端 4054 passed / 22 failed（2 条产品·L1-7 与 L1-8 + 20 条全量批 basetemp 位置不满足约定、单跑绿）/ 2 skipped；隔离套件 28 passed / 3 failed（1 条产品·L1-8 + 2 条并发噪声、单跑绿）。

**终审定性**（按用户令「只有产品本身出现问题，才算问题，测试脚本问题不算」「终审过后，无论有没有问题，主会话都不可以再修改代码了，只汇报问题，简单盘点做遗留」）：

- 产品本身的问题 2 条，**不修（终审后主会话不改代码），记 L1-7、L1-8 由用户决策**：
  - **L1-7**：`buildClaudeHarnessTab` 927 行 > 基线 923（第一块 q242 在 `_hgNarrowSync` 里加的 4 行撑长）。第 5 步整改后跑的 12 个 Python 守卫里没有 `test_function_length`（它不在「读了被改源码的」清单里），漏到终审才露。
  - **L1-8**：`PreviewCards`（`web/js/harness/flow/cards.jsx`，a787 引入的存量，本块未动 `flow/`）的 `useState(() => settledKnown(cards) || settledCached(cards))` 两者都为 null 时初值是 null，紧接着 `if (!visible.length)` 抛 `TypeError: Cannot read properties of null (reading 'length')`。触发：回合里有附件卡片候选（`buildCards` 非空）且这一组候选都还没有结论缓存。本会话数据源现在带出了卡片候选，于是 `big-session.test.mjs` 的「本会话」源与隔离套件 M04e 的「本会话」段都崩在这里（真页面上遇到同样情形首帧渲染会抛错）。
- 跑法 / 并发噪声 22 条（不是测试脚本的毛病，也不是产品问题）：全量批的 `--basetemp` 指到 `.temp/unify/block5/full/bt_bN`，不满足 `test_res_prepare` 的 `_writable`（要求落点在 `STATE_DIR` 或 `tempfile.gettempdir()` 之下）与 `test_installer_dir_rule` 的 tmp_path 断言——各单跑不带 basetemp 全绿（29 / 9）；两条隔离用例在并发下超时 / CDP 断连——单跑绿（113 秒 / 281 秒）。
- 没跑 / 没重跑的：`test_js_tooling.py::test_node_unit_tests_pass` 在 big-session 处红后其余文件没继续（前端单测的改动面由 40 份 603 绿覆盖；全量 NODE_TEST_FILES 未跑全）；隔离段 1 的单跑红是产品 bug 稳定复现，未再重跑。

### 第二块　右侧分屏

**口径**：同第一块；「读了被改源码的」清单由 `mklist.py` 重新生成（JS 42 个文件、Python 13 个文件）；只测改动面。

**第 4 步 自测**（2026-12-22，第一轮复跑）：

| 面 | 结果 |
|---|---|
| 新测试 `tests/js/sub-tabs.test.mjs`（7 条）+ `tests/js/subpane-react.test.mjs`（13 条） | **20 条全绿**。首跑 4 条红全是测试草稿的期望错（`filesView` 是新的在前；`dirRows` 的回放档夹具要带 `done: true`；服务端渲染里不带值的 `data-*` 属性是 `="true"`；变异串把三元破坏了），改完 20 绿。**事后审计查出**：两份新测试里有 3 处「对照（变异）」实际调的是原函数、不是真变异，其余若干断言只到渲染串没有事件行为——第 5 步审计第 1 轮甲 P2-4 / 乙 P2-3 / 丙 P2-2～P2-4 指出后已改成真变异并补了行为用例（见下） |
| 39 份读了被改源码的 JS 单测（`runjs.py`）+ 它跳过的 3 份补跑（`mcp-pop / pop-layer / team-roster`） | **623 条全绿**、**68 条全绿**（首跑 1 红：`flow-live.test.mjs` 的「待办清单不交」变异串没跟上 `todoList` 多交的行号 → `t276`）。**事后审计查出**：当时 `flow-ledger` 实际是红的（新增 `todoRowAt` 抢走 `todosOf` 变异串第一处命中，第 1 轮甲 / 丙 P2-1；受影响清单漏了它），已随第 5 步整改修（`t277`） |
| 12 个读前端源码的 Python 守卫（`test_js_tooling` 排除跑全部单测那条） | 445 条 442 绿 3 红——全是快照过期（`dep-graph.json` / `modules.txt`）→ 刷四个快照（217 模块、域间环 2、文件级环 2；磁盘 218 js、未引用 0；window 属性 12 个、回归页 31 个）→ `test_js_tooling` **18 绿** |
| 函数长度 / 注释卫生 / 状态层 / ui 契约 / 禁 emoji | 函数长度 1 红（`buildClaudeHarnessTab` 923 → 842，基线收紧）→ 收紧后 11 绿；其余 36 绿 |
| 工具链静态项 | `build.mjs --check` 一致（52 个 `.jsx`）；`analyze` PASS（217 模块、域间环 2、文件级环 2）；`lint` 0 error（56 条存量 warning）；`regress --check` 一致（30 个名字）；`shell` PASS；`guards --check` PASS |
| 冷启动探针 `python tests/regression/big_probe.py`（合成数据、真实页面 + headless Chrome） | `ok = True`、`problems = []`；⋯ 菜单 → 权限弹层照旧（弹层左缘 524 = ⋯ 钮左缘 524）；子窗格那趟 `timeline: true`、`inside: "fl-root"`（3074 行、22 轮）；tab 切换趟正常；读数在 `.temp/unify/block5/probe_b2.txt` |

**没跑的**：隔离套件 `tests/test_regression_isolated.py`（终审按段）；全量（终审）；真机（用户验收）。

**第 5 步 审计（第 1 轮）**（2026-12-22，三路子代理白盒对抗；只审不改、不动 git、不跑全量）：正式报告 `docs/审计/工作区_a788后_harness第二块_审计报告_2026-12-22.md`（三路原文与整改台账都在里面）。

| 路 | 范围 | 结论 | 计数 |
|---|---|---|---|
| 甲 | P32（揭示 / 跳行）+ 数据侧（`panel.js` 视图模型与入口表、flow 改动、`v4main`） | FAIL（1 条产品 P1） | P0 0 / P1 1 / P2 7 / P3 6 + 存疑 1 |
| 乙 | 动态页、目录页（组件化 + 状态模型）与 `_subReset` 相关 | PASS | P0 0 / P1 0 / P2 3 / P3 5 |
| 丙 | 壳本体 5d（访问器、读点换字段、tab 条组件、撤委托）+ 铁律横切 + 测试质量横切 | PASS | P0 0 / P1 0 / P2 5 / P3 6 + 存疑 1 |

三路原始计数相加 P2 15、P3 17；三路互相报了同一条的合并去重后 **P0 = 0、P1 = 1、P2 = 13、P3 = 13**（甲 P2-1 与丙 P2-1 同一条；甲 P2-4 与乙 P2-3 同一条；甲 P3-1 / 乙 P3-2 / 丙 P3-1 三条同是过期注释与死引用；甲 P3-4 与丙 P3-3 同一条；甲 P3-6 与丙 P3-6 同一条）。另有存疑 2 条不进统计（甲 存疑-1、丙 S1）。产品源码有 1 条 P1，按 `AGENTS.md`「工作流」第 5 步必须修完开第 2 轮复审确认。

**处置**（逐条，P2 / P3 不阻塞但照修）：

| 编号 | 等级 | 发现 | 处置 |
|---|---|---|---|
| 甲 P1-1 | P1 | 往前取到一页就无条件重写 `todoRowId`：页里没清单时清成 null（点待办行没反应）、页里有更早清单时跳旧行（长会话 + 首屏 `fillLeading` 自动补页必然触发） | `q253`（`v4main.js` 的 replay：`if (!_HG.todos) { _HG.todos = todosOf(rows); d.todoRowId = todoRowAt(rows); }`，清单与行号同出同进）；测试 `t280`（replay 钩子真跑：快照 / added 无清单 / added 有更早清单 / 还没有清单时 added，带变异） |
| 甲 P2-1 / 丙 P2-1 | P2 | 本块引入的红单测：新增 `todoRowAt` 抢走了 `todosOf` 变异串第一处命中 | `t277` / `t277b`（变异串带上下文）；复核 `flow-ledger.test.mjs` 全绿 |
| 甲 P2-2 | P2 | `reveal` 零测试（清单写着「自测里补」） | `t280`（切出 `reveal` 真跑：不在手里 false / 三层摊开 / 查阅组代表行 / 已挂不跳 / 未挂跳并等三帧 / 180 帧停 / 重闪 / 销毁信号 / 不预关跟底，7 处变异对照） |
| 甲 P2-3 | P2 | `todoList` 钩子多交的行号无断言 | `t277`（钩子收两个参、断言 6；加「不带行号」变异） |
| 甲 P2-4 / 乙 P2-3 | P2 | `subpane-react.test.mjs` 3 处假「对照（变异）」＋ 4 条 `dirRows` 规则改坏照样过 ＋ 若干夹具缺 | `t279` / `t279b`（三处改真 `spoil` 变异；补夹具：busy 无 actStart、70 / 60 / 80 / 120 字截断、运行中按 t0 升序、键序反转的让位、回放 `agentId` 撞 live 档、`filesView` 去重窗口、DynPage SSR 行内次序、`subOpen` 门控；`actsView` 的 `rowId` 改 null） |
| 甲 P2-5 | P2 | `reveal` 无条件 `follow.set(false)`：贴着底点屏上的行后不再跟底、也不出回底钮 | `q253`（不预先关跟底：真离开底部时 `jump` 或滚动事件自己关）；`t280` 钉子 |
| 甲 P2-6 | P2 | 查阅组里被同键去重掉的行永远找不到，等满 180 帧静默放弃 | `q253`（落到该组同 `quietKey` 的第一条 `target`）；`t280` 带变异 |
| 甲 P2-7 | P2 | `_hgJumpRow` 丢弃 `reveal` 返回值：行不在手里点了没提示 | `q253`（返回 false 给横幅「那一行还没取回来，往上翻一翻再看」）；`t280` 带变异 |
| 甲 P3-1 / 乙 P3-2 / 丙 P3-1 | P3 | 过期注释 / 死引用（panel / registry / shell / base / 样式表 / convhost docstring / ledger 的 `actOf` docstring / `model.js` 头注释） | `q253` 逐处改成现行规则 |
| 甲 P3-2 | P3 | 1.6 秒内连点不重启动画、第二次还被旧定时器提前摘 | `q253`（`__flFlashT` 清旧定时器 + 先 `removeAttribute` + reflow 再写）；`t280` 带两处变异 |
| 甲 P3-3 | P3 | `actsView` 缺 rowId 时回落 `a.tid`（一个属性两种语义） | `q253`（回落改 null；组件里判空不跳）；`t279` |
| 甲 P3-4 / 丙 P3-3 | P3 | `data-hg-dyn` 留着写、清单说随自愈链退役；读它的只有 L2 探活 | `q253`（`subpane.js` 那行注明「回归探活按它认动态页，别删」）；第 2 节拍板表同步 |
| 甲 P3-5 | P3 | `capsule.test.mjs` 「等待协作回传」断言空转 | `t277`（改成 `!MODEL_SRC.includes(...)`） |
| 甲 P3-6 / 丙 P3-6 | P3 | 清单 F5c1-3 指着已删的 `_dynActs`；槽数写 19（实为 17）；`sub-tabs` 头注释「每条带变异对照」不实；测试名「壳外三处读点」不实 | `t278` / `t279` 改头注释与测试名；清单随本补丁回写（F5c1-3 / F5d2-1 / F5d3-1） |
| 乙 P2-1 | P2 | 分区隔离只隔组件本体：视图模型层（`on.view`）与嵌套子组件（`ProcRow / ProcGrp / DirRow`）抛错不经 `guard`，整页渲染失败 | `q253`（`panel.js` 的 `dynView` 每区 `_dynSec`；`subpane.js` 的 `dirView` 整体 try → `{ err, ticking:false }`；组件 `on.view` 包 try；`guard` 改直接调用组件函数（含嵌套行）并把 hook 红线写进注释；`DirPage` 整页 try）；重写 `dyn.jsx / dir.jsx` 并重转译 |
| 乙 P2-2 | P2 | `_subDirOpen` 在目录已是激活页时不再重绘（静默注册表同步后目录不更新） | `q253`（补 `renderSideStatus()`，与 `_subDynOpen` 同口径） |
| 乙 P3-1 | P3 | 秒表没带旧 tick 的 `subOpen` 与 `document.hidden` 守卫 | `q253`（两页组件都加回 `useUi(store, 'subOpen')` 门控与 `document.hidden` 判断） |
| 乙 P3-3 | P3 | 死导入：`subpane.js` 两个、`main.js` 一个 | `q253` 删 |
| 乙 P3-4 | P3 | `.hg-dyn-el` 挪到复制钮前了（Bash 行耗时不再贴右缘） | `q253`（放回 `actcp` 之后）；`t279` SSR 次序断言 |
| 乙 P3-5 | P3 | `guard` 把组件函数当普通函数调，日后加 hook 违规 | `q253`（在 `guard` 上方注明红线：「被 guard 直接调的函数不许用 hook」） |
| 丙 P2-2 | P2 | `_subTabsSame` 8 字段只测 2 个 | `t278`（8 字段逐个改断言不同 + 顺序 / 长度 / 空） |
| 丙 P2-3 | P2 | `_sub.active` 访问器、`_subShow`、`_paneShown` 只有源码钉没有行为测试 | `t278`（访问器配真 `base.js` 仓库；`_subShow` 切出来真跑早退与 `raf` 信号；`_paneShown` 三条件各带变异） |
| 丙 P2-4 | P2 | `SubTabs` 点击行为零测试 | `t278`（桩链直接调编译产物：点格交 `subTabPick`；点 ✕ `stopPropagation` 不冒泡，带两处变异；删掉两条钉注释文字 / JSX 正则的接线断言） |
| 丙 P2-5 | P2 | 三份守卫扫描面有洞（不扫 `.jsx` 源、`web/css` 路径不存在、码点转义不认）——存量 | **未修，记 L2-1**（存量守卫，改扫描面牵动全仓守卫与基线，留给用户定） |
| 丙 P3-2 | P3 | 两处注释说伪 tab「无 ✕」，实现给每个 tab 都画了 ✕ | `q253` 改注释 |
| 丙 P3-4 | P3 | `teampanel._stopPoll` 里 `&& _sub.active === _SUB_TEAM` 冗余 | `q253` 去掉（`_paneShown` 已含）；`t277` 同步 |
| 丙 P3-5 | P3 | 新入口 `subTabPick / subTabClose` 写在超线函数 `buildClaudeHarnessTab` 体内（同 L1-7 类） | **未修，记 L2-2**（等用户与 L1-7 一并定） |
| 甲 存疑-1 | 存疑 | `reveal` 的滚动落点与导轨校准只差一帧，可能被拽回回合顶 | **未验证，记 L2-3**（需真机） |

**第 1 轮整改后的定点复跑**（改动面）：

- 改过的测试各自单跑全绿：`flow-ledger.test.mjs` 12、`sub-tabs.test.mjs` 12、`subpane-react.test.mjs` 13、`flow-live.test.mjs` 17。
- 41 份「读了被改源码的」前端单测（`mklist2.py` 重新生成清单）：**697 条 697 绿**。
- 14 个读前端源码的 Python 守卫（`test_js_tooling` 排除跑全部单测那条）：471 条 471 绿（刷快照之后；先去重 `dep-graph.json / dep-graph-baseline.json / modules.txt` 重算）。
- 工具链静态项：`build.mjs --check` 一致（52 个 `.jsx`）；`analyze` PASS；`lint` 0 error（56 条存量 warning）；`regress --check` 一致；`shell` PASS；`guards --check` PASS；`test_function_length` 11 绿。


**第 5 步 审计 第 2 轮（复审）**（2026-12-22，两路子代理按 `docs/规范/审计规范.md` §7 对账；只审不改）：因第 1 轮有 1 条产品 P1，必须复审确认。报告 `docs/审计/工作区_a788后_harness第二块_审计报告_2026-12-22.md`（两路原文与整改台账都在里面）。

| 路 | 范围 | 对账（第 1 轮条目） | 本轮新发现 | 结论 |
|---|---|---|---|---|
| A | 产品·修复审（`q253` 的 12 个产品文件 + 两个重写的 jsx） | 19 条：已修 17、部分修 1（乙 P2-1 产品侧已修、测试没补）、未修 1（丙 P3-5，已记 L2-2）、改成别的问题 0 | P0 0 / P1 0 / P2 2 / P3 1 | PASS |
| B | 测试·文档·遗留审（`t277～t280b` + 遗留 + 快照） | 15 条：已修 12、部分修 2（乙 P2-3、丙 P2-3）、未修 1（丙 P2-5，已记 L2-1）、改成别的问题 0 | P0 0 / P1 0 / P2 7 / P3 7 | PASS |

两路都没有 P0 / P1 → 按 `AGENTS.md`「工作流」第 5 步不开第 3 轮，整改 P2 / P3 后直接进终审。

**第 2 轮新发现处置**（产品 1 条 + 测试 13 条，均已修）：

| 编号 | 等级 | 发现 | 处置 |
|---|---|---|---|
| A-P2-1 | P2（产品） | 甲 P2-5 的修法在一个时序下不成立：用户不跟底期间内容长高、自己滚回底部后 `follow.js` 的锚点 `self` 过期，点行离开底部时跟底关不掉、下一拍新内容拽回底部 | `q254`（`follow.js` 的 `onScroll` 在底上分支 `self = top`）；`t284` / `t284b`（`follow.test.mjs` 补真跑 + 变异；旧「记最大值」对照改 silent 假容器复现滚动事件异步到达） |
| A-P2-2 / B-P2-1 | P2（测试） | 分区隔离、`_subDirOpen` 补记拍无行为测试 | `t283`（`subpane-react.test.mjs` 补 `_dynSec / dynView / dirView` 真跑、组件 SSR 整页/分区占位、产物 catch 照抛变异）；`t282`（`_subDirOpen` / `_subDynOpen` 真跑） |
| A-P3-1 / B-P2-3 | P3 / P2（测试） | 秒表门控只有源码钉 | `t283`（桩链真跑两页组件两条 effect 的五态与四道门控变异；删两条 `includes`） |
| B-P2-2 | P2（测试） | `_hgDynOn / _hgDirOn` 五个入口零覆盖 | `t282`（入口对象真跑各带变异；`_subDirEnsure` 真跑；`_subRestoreActive` 的 `paneHidden` 真跑） |
| B-P2-4 | P2（测试） | `statView`「当前会话优先」零覆盖 | `t281`（两者都给的夹具 + 四处对调变异） |
| B-P2-5 | P2（测试） | 目录页回放标记链零覆盖 | `t281`（`dirRowView` 的 `rpl` + 变异；SSR 回放行） |
| B-P2-6 | P2（测试） | `_subShow` 的 display 成对写断言空转 | `t282`（b 场景改真实收起态 + 删写 display 行的变异） |
| B-P2-7 | P2（文档） | 乙 P2-3 / 丙 P2-3 写成已处置、各有一半未修 | 已补齐（`t282` / `t283`）；清单 F5c2-1 条数随 `d010` 照实 |
| B-P3-1 | P3（测试） | `reveal` 续帧销毁信号无人盯 | `t281`（四帧与 180 帧两处 `rafs.every` + 变异） |
| B-P3-2 | P3（测试） | `_subTabsPaint` 死钉 | `t282` 删掉 |
| B-P3-3 | P3（测试） | 两处边界防线无夹具（分母 0、`briefDupDesc` 另一边） | `t281` 补夹具 + 变异 |
| B-P3-4 | P3（文档） | 清单几处数字 / 说法不符 | `d010` 回写 |
| B-P3-5 / B-P3-6 | P3（测试） | 两处测试注释、`test_js_tooling.py` 登记注释不符 | `t281` 改 |
| B-P3-7 | P3（测试） | `dirRows` 双运行中留先入没有直接夹具 | `t281` 补夹具 + 变异 |

**第 2 轮整改复跑**：`follow / subpane-react / sub-tabs / flow-live / team-panel` 108 条全绿；follow 相关回归面 10 份 151 条全绿；42 份「读了被改源码的」前端单测 722 条全绿；18 个 Python 守卫 495 条全绿（含 `test_web_build` 52 个 jsx 产物一致）；工具链静态项全过。


**第 6 步 终审**（2026-12-22，只这一轮全量；两轮复审都没有 P0 / P1 不再对抗，只跑测试脚本）：全量清单由脚本从磁盘重新生成（`.temp/unify/block5/full2/run_full2.py`：169 个 = 后端 168 + 隔离套件 1；后端 4 批并发 3、隔离套件 31 用例 4 段串行；**不传 `--basetemp`**——默认 `tmp_path` 根在 `tempfile.gettempdir()` 下的工程 `.temp/tmp_<pid>`；输出 `full2/`，总耗时 5087.3 秒）。

| 面 | 结果 | 红的定性 |
|---|---|---|
| 后端批 1（42 个文件） | 1361 passed, 2 skipped | — |
| 后端批 2（42 个文件） | 697 passed, **1 failed** | `test_js_tooling::test_node_unit_tests_pass`：`big-session.test.mjs` 第 22 条（「本会话」源）`PreviewCards` null.length → **L1-8 存量**（产品；逐文件循环在第一个失败文件即停） |
| 后端批 3（42 个文件） | 702 passed | —（**`test_function_length` 已绿**：`buildClaudeHarnessTab` 842 = 基线 842，**L1-7 转绿**） |
| 后端批 4（42 个文件） | 1315 passed（+13 subtests） | — |
| 隔离套件段 1（8 个用例） | 7 passed, **1 failed** | `test_l1_boot_without_backend` 的 M04e「本会话」（`PreviewCards2` null.length）→ 同 **L1-8**；合成、回合多 PASS |
| 隔离套件段 2（8 个用例） | 6 passed, **2 failed** | `test_sub_pane_keeps_its_stream_after_activating_its_tab`（加载 `turn.js` 连接超时）、`test_ctx_ring_is_painted_from_the_ui_state`（探针 fetch `Failed to fetch`）→ 环境 / 时序噪声：单跑一次 **2 passed**（`full2/rr_iso2.txt`，319 秒） |
| 隔离套件段 3（8 个用例） | 8 passed | — |
| 隔离套件段 4（7 个用例） | 6 passed, **1 failed** | `test_composer_roots_do_not_push_the_first_timeline_behind_the_leading_fill`：拿掉 `flushSync` 后 `problems == []` → **P61 存量测试对照失效**（第一块终审同样红；不改脚本，记遗留，等页骨架换根处置） |

**全量合计**：后端 4075 passed / 1 failed / 2 skipped（+13 subtests）；隔离套件 27 passed / 4 failed → 定性后**产品本身的问题只有 L1-8**（存量）；P61 是测试脚本存量；2 条环境噪声单跑绿。终审后主会话没有再改产品代码。

### 第三块　页面骨架与委托

**第 1～3 步 实现（分阶段）**：5e-1（骨架换根）→ 5e-2（欢迎页 / 系统卡 / 恢复会话模态状态化）→ 5f-1（点击委托与右键菜单换组件事件）→ 5f-2（`state.js` DOM 引用清零 + `main.js` 缩装配）→ 5e-3（P61 实跑与改写）。各阶段改动见第 3 节表；实现期间不跑测试。

**第 4 步 自测（只测改动范围，严禁全量）**：

- 受影响面清单由脚本从磁盘生成（`.temp/unify/block5/mklist3.py` → `affected3.json`）：JS 单测 52 / 116 份、Python 守卫 16 份（读了被改源码的）；另补跑扫 `web/js` 全局的 27 份 Python 守卫与 web 构建 4 份、注释卫生 / 函数长度两份。
- **新增测试**：`tests/js/page-shell.test.mjs`（26 条：`PageFrame` 槽 / 类名 / data 位 / 初始隐藏 / 槽里画的组件与收到的入口；Proxy 钮读 `_UI.proxy`；欢迎页与系统卡；右键引用菜单；恢复会话模态；`domrefs` 节点表；`state.js` 导出面与 `isNearBottom / _hgHasHistory`；`pageOn.node` 分派真跑；`ctxClose / ctxQuote` 真跑；`showWelcome / renderSysCard` 真跑；`v4Switch` 两分支状态；`convhost` 只摘 `.fl-root`；回归页别名；关面板清场复位四字段；整改后补 11 组真跑：CtxMenu 的 effect（Esc 拦截 / cleanup 取消定时器）与夹视口（含画到 style）、恢复模态交互（busy 互斥 / finally 复位 / 关钮）、骨架 ref 接线（九个节点 + ref(null) + SysCards 收到 on）、`inputKey` 两种事件形态、`v4Switch`、convhost 挂根段、回归页安装段、`SysCards` 的 cardsLanded、骨架 on.* ↔ pageOn 双向对账、`_hgInputState` 与关面板在途回调七处判空（切片 / 函数真跑 + 删判空变异）——每条带变异对照）；`tests/js/flow-delegate.test.mjs` 按新形态整份重写（10 条：组件 SSR 的按钮 / 数据位与变异、`flowAct` 九个入口真跑与变异、`mdClick` 真跑与变异、`_hgQuoteOf` 原地真跑、hooks 名与 `flowAct` 双向对账、借用类名只留在六个节点上）。`tests/test_js_tooling.py` 的 `NODE_TEST_FILES` 登记 `page-shell.test.mjs`（t293）。
- **既有测试锚点同步**（t285～t294，24 份）：skills-close / mcp-pop / pop-layer / proxy-badge / side-memo / split-drag / flow-sub / flow-turn / v4-store / team-roster（t285）；ask-card / gaps-failure-handling / guard-harness-gaps / capsule / topbar / tab-signal / jump-btm / team-roster（t286、t286b）；team-direct / team-panel（t287）；composer / sub-tabs / side-list / queue-bar（t288、t289）；flow-delegate 补丁（t290、t291）；`test_trim_internal_features.py`（t292）；tab-signal / side-list / page-shell（t294）。
- **自测自查挖出的产品修正**：
  - q262：过时注释同步——仍指向已删的 `composerMount` / `composer/host.js` / 模板的注释（`main.js` 4 处、`skills.js`、`teampanel.js` 两处、`doc/view/harness-pane.js` 一处）。
  - q263：关面板清场写错对象——`_HG.ctxMenu = null`（`_HG` 上没有这个字段，`ctxMenu` 是 `_UI` 的）→ 改成 `_UI.set({ ctxMenu: null, welcome: false, sysCards: [], proxy: { txt: '检测中…', cls: '' } })`，把四个全局仓库字段一起复位（它们不跟面板 DOM 消失：不清会带到下一场——上一场的右键菜单在重开面板时立刻弹出、系统卡残留、Proxy 钮先显示上一场的旧状态）。
  - 基线收紧：`tests/function_length_baseline.json` 的 `buildClaudeHarnessTab` 842 → 721 → 718 → 716（两次收紧）。
- **结果**：
  - 受影响 JS 批 52 份 906 条：唯一红是 `big-session.test.mjs`（「本会话」源）`PreviewCards` null.length = **L1-8 存量**（不属本块）；其余全绿（含新增 1 份 + 重写 1 份 33 条）。
  - Python 面：读了被改源码的 15 份 636 passed + 1 failed（`test_trim_internal_features` 的侧栏扩展槽锚点 → t292 修后单跑绿）；扫 `web/js` 的 27 份 592 passed（+13 subtests）；`test_web_build / test_web_fetch / test_web_mime / test_v4rebuild` 72 passed；`test_comment_hygiene + test_function_length` 20 passed；`test_js_tooling`（除 `test_node_unit_tests_pass`）18 passed（含 regress --check / eslint / dep-graph / script-manifest）。
  - 工具链静态：build 57 源（JSX 产物一致）、lint 0 error、analyze 223 模块 PASS、regress --check 一致、四快照已刷新（`dep-graph.json` / `dep-graph-baseline.json` / `modules.txt` / `app-globals.json`）。
  - P61 隔离用例：原样跑先在 `composer/host.js` 处 `FileNotFoundError`（文件已删；空跑与两遍 good 探针都过）；按新骨架改写（t295）后单跑通过。
  - 冷启动探针 `big_probe`：在 `_full_web_copy` 副本上 `good ok=True`（P61 实跑里）；空跑一遍偶发 `Failed to fetch`（`workerbase.js` 的 fetch 桩，环境噪声，第二块终审同款）。
  - 隔离套件其余用例本阶段未跑（61 分钟级，按八步工作流只在终审那一轮按段跑）。

**第 5 步 审计（子代理白盒对抗；三方原文落盘 `.temp/unify/block5/audit3/round1-{甲,乙,丙}.md`，正式报告另存 `docs/审计/`）**：

- **第 1 轮**（三路并行：甲 骨架与状态化 / 乙 流动作与委托退役 / 丙 读点搬家与横切；任务书 `.temp/unify/block5/audit3/round1_task.md`）：
  - **甲路 FAIL**：P0 = 0 / P1 = 2 / P2 = 6 / P3 = 5。P1 两条：右侧分屏拖动调宽失效（React 挂载时 ref 回调子先于父，`_subBindResize` 按值捕获的 `nodes.subPane` 还是 null，按下分隔条抛 TypeError）；斜杠命令结果卡不回底（写状态那一拍 `toBottom()` 量不到还没落 DOM 的卡，贴底执行 `/help` 卡落在视口外）。P2：`isComposing` 在合成事件上恒 undefined、右键菜单 `resize` 对 window 调 `contains` 抛错、关面板后节点表清空在途回调抛错、原生 `setTimeout`、测试缺口（分隔条与回底时机等零覆盖）、清单仍写 `_HG.ctxMenu = null`。
  - **乙路 PASS**：P0 = 0 / P1 = 0 / P2 = 2 / P3 = 7。P2 两条：右键菜单开着按 Esc 关菜单连带把同一个 Esc 送到输入框（AI 在回复就停生成）；组件事件到 hooks 的接线与 `CtxMenu` 的 effect 无行为测试（18 条变异 9 条全绿，含「主窗不并 `flowAct`、所有按钮都哑」）。P3：委托退役后十处过期注释、三处原生 `setTimeout`、子窗格右键引用（旧版没有）、六个死类名 / 数据位、清单四处不符、测试假对照名 `flowCtxMenu`、`mdClick` 的 `stopPropagation` 没注明理由。
  - **丙路 有条件 PASS**：P0 = 0 / P1 = 0 / P2 = 8 / P3 = 10。开工时点 1 条产品 P1（输入框键盘链搬进 JSX 后 `e.isComposing` 在 React 合成事件上恒 undefined，输入法合成中的回车直接发送 / 执行斜杠 / 选中 @ 项）已在审计期间由 q266 修掉并复审通过，但缺测试钉住；P2 八条：关面板后三处在途回调读空节点抛错、`page-shell` 4 条源码字符串比对、isComposing 修复无测试、`CtxMenu` 夹视口无行为测试、`test_js_tooling` 死守卫对照退化（`_hgFlow` 不再是 let 导出）、函数长度基线 721 > 实际 718、`dep-graph.json` 过期与 `dep-graph-baseline.json` 漂移、清单第 3/4 节数字不符。
- **整改**（产品 `q264～q267`、测试 `t296～t305`、文档 `d015 / d016`）：

| 来源 | 等级 | 事项 | 处置 |
|---|---|---|---|
| 甲 P1-1 | P1（产品） | 分屏拖动调宽失效（ref 子先于父，捕获到 null 窗格） | `q266`：`_subBindResize` 的 `pane` 改 getter 每次现取；`t300`：`split-drag.test.mjs` 夹具按运行时顺序（先绑定后窗格到位）+ 断言改 getter |
| 甲 P1-2 | P1（产品） | 斜杠结果卡不回底（写状态同拍滚不到卡） | `q266`：`SysCards` 加 `useLayoutEffect` → `on.cardsLanded` → `pageOn.cardsLanded: () => toBottom()`；`renderSysCard` 不再自己 `toBottom()`；`t300`/`t301`：`page-shell` 的 SysCards 真跑 + 变异、`jump-btm` 锚点改写 |
| 丙 开工 P1 / 甲 P2-1 / 丙 P2-3 | P1（产品） | `isComposing` 在合成事件上恒 undefined（三处） | `q266` 改读 `e.nativeEvent.isComposing`；`q267` 归一成 `!(e.isComposing || (e.nativeEvent && e.nativeEvent.isComposing))`（两种事件形态都认）；`t304`：`page-shell` 的 `inputKey` 真跑（两种形态 + 两条变异）、`pop-layer` 变异串同步 |
| 乙 P2-1 | P2（产品） | Esc 关菜单连带触发输入框「Esc 停生成」 | `q264`：`ctxmenu.jsx` 的 `onKey` 命 Esc 先 `ev.stopPropagation()`；`t296`：CtxMenu 的 effect 真跑含 Esc 拦截断言与变异 |
| 甲 P2-2 | P2（产品） | 右键菜单 `resize` 对 window 调 `contains` 抛错关不掉 | `q266`：`close` 先判 `t.nodeType`；`t300`：resize 用 `{ target: win }` + 变异 |
| 甲 P2-3 / 丙 P2-1 | P2（产品） | 关面板后节点表清空，在途回调读空节点抛错 | `q266`：`isNearBottom` 判空返回 false、`main.js` 的 finally、`chatctl` 四处、`ask/host` 注释；`q267`：`panel._hgInputState`、`main.harnessAddFilesByPath`、`input-fx.directMarks` 三处守卫；`t300`/`t304`：`page-shell` 的 state 判空断言、tab-signal 关闭链真跑 |
| 甲 P2-4 / 乙 P3-2 / 丙 P3-1 | P2 / P3（产品） | 一次性 `setTimeout` 三处（ctxmenu 0ms、msgCopy 900ms、copyCode 1500ms）不走 `core/timers.js` | `q267`：三处改 `timeout(fn, ms)`；`t304`：`flow-delegate` 的 actRig 改传 `timeout` |
| 甲 P2-5 / 乙 P2-2 / 丙 P2-2·P2-4 | P2（测试） | 行为测试缺口（组件事件接线、CtxMenu effect / 夹视口、RecoverModal 交互、frame ref、v4Switch、convhost、regress 安装段、清场真跑） | `t296～t305`：`flow-delegate` 加两份组件事件真跑（`items.js` 桩版，组件事件 6 处变异 + t306 的 `call` 兜错 1 条）；`v4-store` 加 `allHooks` 真跑；`page-shell` 加 CtxMenu effect / 夹视口 / RecoverModal / frame ref / SysCards / v4Switch / convhost / regress 安装段真跑与清场行真跑，源码钉测试名如实；`tab-signal` 关闭链断言 `_UI.set` 四字段 |
| 丙 P2-5 | P2（测试） | `test_js_tooling` 死守卫对照用已不是导出的 `_hgFlow` | `q267`：改用 `state.js` 的 `_hgConn`（`subpane.js` import 的 let 导出），docstring 同步；`dead-guards.mjs` / `gen-regress.mjs` 举例同步（`regress.js` 重生成） |
| 丙 P2-6 / P2-7 | P2（守卫） | 函数长度基线 721 > 实际 718；`dep-graph.json` 过期、`dep-graph-baseline.json` 漂移 | 两次收紧基线（721 → 718 → 716）；重算 `tools/js_dep_graph.py` 与 `check_graph.py --update-baseline`、重跑工具链六项 |
| 甲 P2-6 / 乙 P3-5 / 丙 P2-8 | 文档 | 清单数字与磁盘不符、整改未回写 | `d016` 本批回写 |
| 乙 P3-1 / P3-7 | P3 | 委托退役后十处过期注释 + `subBodyClick` 与 `flowAct.copyCode` 两份实现 | `q265`：注释逐处改成现行规则；`subBodyClick` 改调 `flowAct.copyCode`；`mdClick` 头注释写明拦冒泡的理由 |
| 甲 P3-1~P3-5 / 乙 P3-6 / 丙 P3-2·P3-4~P3-7·P3-10 | P3 | 头注释搬家记录、v4main 死守卫、domrefs 措辞、恢复模态 busy、convhost try/finally、main.js 过期注释、注释余量、`.hg-ctx-item` line-height、`nodes.overlay` 入表、`renderSideStatus` 时序、`resetCodeIO` disconnect、假对照名 | `q265` / `q266` / `q267` / `t299` 逐条改 |
| 甲 P3-2 裁定 / 乙 P3-3 / 乙 P3-4 / 甲 存疑-1 / 丙 P3-3 / 丙 P3-8 | 待用户 / 说明 | 见第 5 节 L3-3～L3-8 | 留遗留 |

- **整改后复跑**（只测改动面）：受影响 JS 批由 `mklist3.py` 重新生成（117 份里读到被改源码的 53 份，含 `page-shell.test.mjs`；t308 补测后 994 条）：994 条里 993 绿、1 红（`big-session` L1-8 存量）；Python 守卫面 220 passed（含 `test_js_tooling` 18 项、`test_web_build`）；工具链静态六项全过（build --check 57 一致、analyze 223 PASS、lint 0 error、regress 一致、shell PASS、guards --check PASS）；快照重算一致；函数长度基线收紧到 716。

**第 2 轮复审**（两路并行：A 产品·修复审 / B 测试 · 文档 · 遗留审；任务书 `.temp/unify/block5/audit3/round2_task.md`，原文 `round2-A.md` / `round2-B.md`）：

- **A 路 PASS**：P0 = 0 / P1 = 0 / P2 = 4 / P3 = 3。三条 P1 的修复在真 React 探针（vendor 19.2.7 + 极简 DOM 垫片）下逐条证实：分屏拖动 `get pane()` 按下不抛、拖动开始、宽度写进去（换回按值捕获即抛）；系统卡落 DOM 之后才回底，追加 / 清空 / 不贴底 / 关面板四种边界都对；三处 isComposing 在合成事件与原生事件两种形态下 12 格全对。改后没有引入新的 P0 / P1。P2：甲 P1-2 修复链中段（骨架递 `on` 给 `SysCards`）无测试钉住、假绿还剩 5 条（convhost 逐个 remove 清容器、`call` 的 try/catch、三条「切函数喂替身」的固有盲区）、七处关面板判空无测试、`send()` 在等后端判直达之后读空节点（产品同型，`chatctl.js:658-691`）。P3：`handleMentionKey` 合成态只有字符串钉、三处整改无测试、`ctxmenu` 的 `close` 里局部变量 `t` 遮蔽外层 `const t = timeout(...)`。
- **B 路 PASS**：P0 = 0 / P1 = 0 / P2 = 6 / P3 = 6。P2：链中段同条、骨架 `on.*` ↔ `pageOn` 的 12 个键无入库对账（Proxy 任何键都返回函数）、CtxMenu 的 cleanup 早于 0ms 与夹视口画到 style 没验、`call` 兜错零测试、convhost 反向正则漏 `childNodes / textContent`、清单第 3/4 节不符（「52 份」那批不含 `page-shell`——`affected3.json` 停在 04:07 没重生成；F5e2-1 / F5f2-2 / F5f1-2 等四处没回写）。P3：RecoverModal 第一条内置对照空转、桩 hooks 不比依赖数组、同义反复自检 4 处、测试里 `composerMount` 残留、三处小断言、清单漏记。
- **第 2 轮整改**（产品 `q268`、测试 `t306～t310`、文档 `d017 / d018`）：
  - `q268`：`chatctl` 的 `send()` 在等直达判定之后补 `if (!nodes.input) return;`（同甲 P2-3 型）；`ctxmenu.jsx` 的 `close` 里局部变量 `t` 改名 `tgt`（外层是 `const t = timeout(...)`）。
  - `t306 / t307`：`page-shell` 的 CTX_HOOKS 加游标、加 `MENU` deps 断言、CtxMenu 补「cleanup 早于 0ms」段 + 变异（删 `clearTimeout`）、夹视口补「画到 style 上」段 + 变异、SysCards 补 deps 断言、`FR_SUB` 输出 `data-keys` 并断言 `SysCards` 收到 `list,on`（+ 骨架删 `on`、FlowExtras 没收到 `on` 两条变异）、ref 真跑补 `ref(null)`、新增「骨架与槽组件 on.* ↔ pageOn 键双向对账」（19 个文件 50 个键 + 拼错键变异）、`inputKey` 的 Escape 补 `pd` 断言、regress 安装段补 `configurable`、RecoverModal 的 r1b 改变异体重画、删 4 处同义反复自检（第 23 条名加「源码钉」）、convhost 反向正则扩宽到 `childNodes / firstChild / lastChild / textContent`、头注释标注桩 hooks 不验 deps；`flow-delegate` 补 `call` 兜错测试（钩子抛错不上抛 + 报 `[flow] 钩子出错` + 钩子缺失静默 + 去 try/catch 变异）；`composer / pop-layer / team-panel / topbar` 的 `composerMount` → `pageOn` 与 composer 两段注释按现状改写；`tests/regression/README.md` 注明 `_hgFlow` 别名来历。A 路 P2-2 的三条固有盲区（`v4main` / `shell` 的 `_UI` 换空操作、`showWelcome` 换空函数）记遗留 L3-9。`t308～t310`：A 路 P2-3 / P2-4 / P3-1 的补测——`panel._hgInputState` 函数级真跑（节点表清空不抛 + 占位文案 + 删判空变异）、关面板在途回调七处切片 / 函数真跑（`finally` 行、`sendDirect` 清理句、`_hgRestoreInput` 函数、rAF 行、`input-fx` 的 then 行、`send` 两处 return 行、`harnessAddFilesByPath` 函数）+ 删判空变异、`handleMentionKey` 合成态在两种事件形态下的行为真跑 + 两条变异；`page-shell` 24 → 26 条。
- **第 2 轮整改后复跑**：受影响 JS 批由 `mklist3.py` 重新生成（53 份，含 `page-shell.test.mjs`）994 条：993 绿、1 红（`big-session` L1-8 存量）；Python 守卫面 220 passed（含 `test_js_tooling` 18 项、`test_web_build`）；工具链静态六项全过；dep-graph 与基线一致。
- **第 6 步 终审**（2026-12-22，唯一一轮全量，只跑测试脚本核对；`.temp/unify/block5/full3/run_full3.py`：169 个 = 后端 168 + 隔离套件 1，后端 4 批并发 3、隔离套件 31 用例 4 段串行，不传 `--basetemp`，总耗时 5316.2 秒）：后端 4075 passed / 1 failed / 2 skipped（+13 subtests）——唯一红是 `test_js_tooling::test_node_unit_tests_pass` 的 `big-session`「本会话的超大会话」`PreviewCards` null.length = **L1-8 存量**（不属本块）；隔离套件 30 passed / 1 failed——`test_l1_boot_without_backend` 的 M04e「本会话」段同 **L1-8**（合成、回合多 PASS；前一轮终审的 2 条噪声未复现）；段 4 含改写后的 P61 对账用例通过。**产品本身的问题只有 L1-8 存量**；终审后主会话没有再改代码。遗留与待裁定见第 5 节（L3-1、L3-3～L3-12）。

## 5. 遗留与待对齐（全部做完后与用户统一对齐）

途中碰到的遗留缺陷、需要用户裁定的问题都记在这里，不中途逐条问。更早的待裁定项照主清单第 2 节与第 4 块清单第 5 节。

### 第一块（弹层）自测带出来的

| 编号 | 事项 | 类别 | 现状 | 要用户定的是什么 |
|---|---|---|---|---|
| L1-1 | `tests/js/flow-cards.test.mjs`「长正文与嵌套结构不卡」：「带空格硬段清单耗时」超过 1 秒上限（本机 1.3～1.8 秒） | 存量·测试红（浮动） | a787 的提交信息里已记录（当时 1151ms、根因待分流）；本块在 HEAD 的导出副本上复现同一条同红（1307ms）；第 5 步整改后复跑 40 份单测它转了绿（整条 1142.8ms，低于 1 秒上限）——同一台机器同一份没改过的测试，阈值贴着实测、随负载浮动 | 是否放宽这个 1 秒阈值（或给性能断言留余量）要你定；本块没动 `web/js/harness/flow/` |
| L1-2 | 第一块的全部界面改动没有真机验证 | 真机没验 | 单测与服务端渲染只证明「画出来的串对」；冷启动探针只覆盖了「⋯ 菜单 → 权限弹层」这一条路径的定位与关闭 | 六个弹层的外观与定位（尤其窄窗口下比输入卡宽的 MCP 弹层、与输入区同宽的斜杠菜单）、@ 下拉、衬底两种底色、两个模态、容量卡悬浮、技能仓库整页——要你在真机上过一遍 |
| L1-3 | 技能详情页主钮恒为「重装」是存量缺陷，这次顺手修了（F5-修 4） | 存量·产品·已修 | 修了；审计第 1 轮丙路拿改前的实现逐项对照了 22 类交互：除主会话已修的 2 处外未再发现「旧判定本身错」的；丙路另提 1 条存量（`skPackInspect` 裸 `fetch` 无兜底）已顺手修（F5-修 12） | 不用定 |
| L1-4 | 隔离套件 `tests/test_regression_isolated.py` 在自测阶段没跑 | 终审按段跑 | 61 分钟级，不整文件跑；终审那一轮按段跑，结果见第 4 节 | 不用定 |
| L1-5 | `core/timers.js` 的 `timeout` 被提前 `clearTimeout` 时，挂在销毁信号上的 abort 监听要到标签页销毁才清（审计乙路 P3-1） | 审计发现·公共件·不改 | 无功能影响；容量卡悬浮每扫过圆环一轮多留一个不再起作用的监听，一个标签页生命周期内线性累积少量闭包。属公共件既有行为，动它影响全工程定时器用法 | 要不要另立项给 `timeout` 加「清时顺带摘监听」（或改掉返回句柄）——改公共件，本轮不动 |
| L1-6 | `input-fx.js` 顶层 11～176 行整段残留两格缩进（审计甲路 P3-2，改前就是如此） | 审计发现·排版·不改 | 纯排版、无行为影响；重排是纯空白改动，但会连带改十几处测试锚点 | 不用定；下次改该文件时顺带做 |
| L1-7 | 终审全量红：`tests/test_function_length.py` 的 `buildClaudeHarnessTab` 927 行 > 基线 923 | 终审发现·产品·本块引入·未修 | q242 在 `_hgNarrowSync` 里加的 `const was` + 两行注释 + `if` 共 4 行把这个超线函数从 923 撑到 927（改超线函数应当把要改的那一段搬成小函数）。第 5 步的 12 个 Python 守卫没含 `test_function_length`，漏到终审判定；按用户令终审之后主会话不改代码。**第二块已把 `buildClaudeHarnessTab` 缩到 842 行（基线收紧到 842），第二块终审 `test_function_length` 已绿 → 转绿，不用再定** | 已不用定 |
| L1-8 | 终审全量与隔离套件红：`PreviewCards` 的 `visible.length` 在初值为 null 时抛 `TypeError: Cannot read properties of null (reading 'length')`（`web/js/harness/flow/cards.jsx:60`，a787 引入的存量，本块未动 `flow/`） | 终审发现·产品·存量·未修 | `useState(() => settledKnown(cards) || settledCached(cards))` 两者都返回 null 时初值是 null → `if (!visible.length)` 崩。回合一有附件卡片候选且那组还没结论缓存就触发（真页面首帧渲染也会抛错）。本会话数据源带出了卡片候选，`tests/js/big-session.test.mjs`「本会话」源 1 条红、隔离套件 `test_l1_boot_without_backend` 的 M04e「本会话」段 FAIL 都是它（第二块终审核实仍红：后端 `test_js_tooling::test_node_unit_tests_pass` 的 `big-session`「本会话」与隔离套件 `test_l1_boot_without_backend` 的 M04e 同源两处）；按用户令终审之后主会话不改代码 | 由用户定：初值兜成 `|| []` 或 `if (!visible || !visible.length)`（一行） |

### 第二块（右侧分屏）自测与审计带出来的

| 编号 | 事项 | 类别 | 现状 | 要用户定的是什么 |
|---|---|---|---|---|
| L2-1 | 三份守卫扫描面有洞：`tests/helpers/fe_scan.py` 的 `.files()` 只收 `.js`；`test_roles_removed.py` 的 frontend 只扫 `.js / .html`；`test_ui_no_emoji.py` 扫的 `web/css/*.css` 路径不存在；`\u{1F514}` 这类码点转义不认（审计丙路 P2-5，存量，非本块引入） | 审计发现·守卫·存量 | 按现在的扫描面，`.jsx` 源与码点转义里的回潮报不出来；守卫扫的是 `.js` 转译产物，`.jsx` 源改了没重转译时守卫看不到 | 是否立项把三份守卫的扫描面补上（会牵动既有守卫的扫描集合与基线，本块没动） |
| L2-2 | 新入口 `subTabPick / subTabClose` 写在超线函数 `buildClaudeHarnessTab` 体内（`main.js`），测试靠 `cutFn` 剪源码（审计丙路 P3-5） | 审计发现·产品·与 L1-7 同类 | 函数行数从 923 缩到 842（基线收紧，没有新冒超线函数）；两个函数的依赖全是模块导入，能直接搬到模块级导出 | 与 L1-7 一并定：是否要求把这类新入口搬到模块级、测试直接 import |
| L2-3 | `reveal` 的居中滚动与导轨校准只差一帧，可能被校准拽回回合顶（审计甲路 存疑-1） | 审计发现·需真机 | 按两个 rAF 回调登记顺序推算：`reveal` 在导轨校准第 5 个安定帧发起平滑滚动，第 6 帧若已动 ≥0.5px 校准会摆回回合顶；Chromium 平滑滚动首帧动不动没验 | 真机过一遍：单回合很长、贴底后点该回合靠后的一条最近工具，看停在行居中还是回合顶 |
| L2-4 | 第二块的全部界面改动没有真机验证（同 L1-2） | 真机没验 | 动态页六分区、目录页、走字秒表、tab 条（点格 / ✕ / 回放徽章）、重闪、分区隔离实际表现只有单测 / SSR / 冷启动探针覆盖 | 真机上过一遍：P32 点三类行（最近工具最新一条[贴底时]、做完回合里的查阅类工具、待办区任意一行）、目录展开与收起、动态页走字、关 tab 与伪 tab 关法 |
| L2-5 | 第二块里我做的三个取舍（等对齐） | 待确认 | (a) `reveal` 不预先关跟底：行在屏上照旧跟底，行在最后一屏上半部、居中后离底不到 350px 时跟底会关掉而「回到最新」钮不出现（既有 350px 门限，滚轮上挪一点也如此）；跟底的锚点在「在底上的滚动事件」里跟上（第 2 轮 A-P2-1 修的）；(b) 行不在手里只给横幅「那一行还没取回来，往上翻一翻再看」，不自动取页跳过去（审计甲 P2-7 的 (a) 方案）；(c) `data-hg-dyn` 留着给 L2 探活并加注释（审计甲 P3-4 / 丙 P3-3） | 三条是否认可；要「自动取页跳行」需另做 |
| L2-6 | `main.js` 有 7 个导入了没用的名字（`ICO / _hgRailEl / _peerDesc / _SUB_AIBR / _SUB_DIR / _subReplay / _HG_THINK_TOK`，基准 a788 里就有；第 2 轮 A 路指出的存量） | 审计发现·存量·第三块已清 | 第三块已顺手清掉（F5f2-2），`test_module_exports` 等守卫全绿 | 已了结，不用定 |

注：L1-5（`core/timers.js` 的 `timeout` 被提前 clear 时 abort 监听残留）的面在第二块多了一处——`reveal` 重闪清旧摘除定时器也是提前 clear，不另立项。

### 第三块（页面骨架与委托）自测带出来的

| 编号 | 事项 | 类别 | 现状 | 要用户定的是什么 |
|---|---|---|---|---|
| L3-1 | 第三块的全部界面改动没有真机验证（同 L1-2 / L2-4） | 真机没验 | 整页骨架换一个 React 根、欢迎页 / 系统卡 / 恢复会话模态、右键引用菜单、`items.jsx` 的按钮与正文点击换组件事件——只有单测（含组件 SSR、入口真跑、变异对照）、冷启动探针在沙箱副本上的 `good` 与隔离用例改写后的实跑覆盖 | 真机上过一遍：页面建起（左右栏、输入卡、分屏布局与旧版逐节点一样）、左栏 Proxy 钮状态、没有会话时的欢迎页、斜杠命令的系统卡（贴底执行 `/help` 卡出现后视图回到底——甲 P1-2 修复）、恢复会话模态（遮罩范围见 L3-6）、**右侧分屏拖动调宽**（甲 P1-1 修复）、右键消息引用菜单（点外面 / Esc 关、**Esc 不许连带停生成**、缩放关、贴右缘 / 下缘夹在视口内、菜单项高度）、**输入法合成中按回车不发消息 / 不执行斜杠**（中文输入法）、用户气泡的复制 / 重发 / 编辑、回复的复制 / 回滚、附件大图、正文里的文档路径链接与代码块复制、团队卡「查看完整过程」、关面板再开（上一场的菜单 / 卡 / Proxy 状态不带过去） |
| L3-2 | 回滚失败（后端回 `ok:false`）时按钮保持 disabled、不能再点（旧委托同款存量，本块把它搬进 `flowAct.msgRewind` 时照原样保留；网络异常 / 成功都会复位） | 存量·产品·未改 | `if (!j.ok) { showBanner(...); return; }` 早退跳过了 `btn.disabled = false;`（`main.js` 的 `msgRewind`）；旧版 `_hgFlowClick2` 同一写法 | 要不要顺手修（早退前补一句复位，一行；本块未动行为） |
| L3-3 | 一次性定时器的口径（乙 P3-2 / 甲 P2-4 / 丙 P3-1 三路同条）：铁律字面「定时器走 `core/timers.js`」，守卫只管 `setInterval` 与给原生定时器传信号 | 审计发现·纪律口径·待裁定 | 三处已在整改里按字面改走 `core/timers.js` 的 `timeout`（`q267`：`ctxmenu.jsx` 的 0ms、`flowAct.msgCopy` 的 900ms、`copyCode` 的 1500ms；无销毁信号的一次性调用）；守卫口径与铁律字面仍未对齐（全前端 vanilla 代码里还有一次性原生 `setTimeout`） | 是否把「一次性定时器也走公共件」明确成铁律并把 `NATIVE_TIMER` 守卫扩到一次性（会牵动大量存量），还是维持「守卫管周期定时器与帧回调、一次性不拦」并在 AGENTS.md 写明 |
| L3-4 | 子代理窗格里现在右键也能「引用此消息」、点附件图能开大图、正文里的文档路径能点开（乙 P3-3）：旧版只有主消息区能（监听挂在主消息区上）；本块把 `flowAct` 并进子窗格 hooks 后顺带带上，清单原未声明 | 审计发现·行为差异·待裁定 | 无害（子窗格里引用的 who 可能是成员但文案写「我」）；同类增强还有子窗格里文档路径可点、大图可开 | 有意保留（在清单与 `items.jsx` 注释里写明「子窗格也能引用」）还是收回（`onContextMenu` 等加 `sub ? undefined :`） |
| L3-5 | 委托退役后六个死类名 / 数据位（乙 P3-4）：`.h-ucopy / .h-resend / .h-edit`（组件按钮类名）、`data-ratts`、`data-rwa`、`data-hg-team-go` 在产品源码里已无读点（旧委托读过），只剩单测当锚点（`.h-acopy` 与 `[data-hg-rewind]` 探针还在读） | 审计发现·死代码·待裁定 | 与「凡是没用的代码，删！」相悖；删要动 `flow-delegate / flow-turn / flow-teamcard / team-direct` 的锚点（改按 `title` / 位置找） | 删，还是留作测试锚点并在注释写明 |
| L3-6 | 恢复会话模态的遮罩范围从全窗缩到会话页区域（`openModal(wrap, …)`，`.hg-modal-ov { position: absolute; inset: 0 }`），并新增点遮罩 / Esc 可关（甲存疑-1） | 审计发现·存疑·待确认 | 与第一块的子代理模型 / 团队编队两个模态同一做法，像迁进通用模态机制的预期结果；旧版是自建全窗遮罩 | 是否认可（若要保持全窗遮罩需改通用模态壳，影响第一块两个模态） |
| L3-7 | `isComposing` 的触发环境（甲 P2-1）：合成事件不拷 `isComposing` 只在 Firefox 这类「合成期 key 报真实键名」的浏览器里表现成「回车发半截拼音」（Chromium 壳里 key 报 `'Process'`，看不出差别） | 审计发现·产品·已修（q266 / q267） | 已按工程既有写法修并归一两种事件形态（`t304` 钉住）；按后果与触发环境判 P2 | 工具网页是否支持在 Firefox 打开使用——若支持，这条本应按 P1 计（已修） |
| L3-8 | 清单第 1 节完成判据「`main.js` 的模板串与 `innerHTML` 归零」：`main.js:82` 还有一处标签页标签条的 `tab.innerHTML = \`<span class="led">…\``（与其它 tab 类型同一写法，属 `core/tabs.js` / 建页装配，不是页面骨架） | 审计发现·判据口径·待裁定 | 页面模板（94～167）已删、`_hgQ` 查询清零；这一处是标签条 | 完成判据是否包含标签页标签条——包含则要跟着改（其它 tab 类型同样处理）；不包含则在第 1 节写明「不含标签页标签条」 |
| L3-9 | 「切函数喂替身」的固有盲区（第 2 轮 A P2-2）：`v4main` 的 `_UI` 换空操作、`shell` 的 `_UI` 换空操作、`showWelcome` 换空函数——变异改的是模块 import 行，切出来的函数体 / vm 跑的函数体不含那一行，测试不报（同一行被改坏时会红） | 审计发现·测试手法·待裁定 | 三条没有对应的当前实现缺陷；要堵得整模块加载后跑，成本高于收益 | 是否立项堵 |
| L3-10 | `pageMount` 之前的 `switchTab(portId)` 此刻 `wrap` 是空的（旧版此刻模板已在里面；同一段同步代码随后挂骨架，按事件循环不会画出空帧，未实跑）（第 2 轮 B P3-6 引甲 存疑-2） | 审计发现·存疑·未实跑 | 与第一块同写法（新建 tab 先 switchTab 再灌内容） | 真机看一眼新建会话标签页有没有空帧闪现（并入 L3-1 真机过一遍） |
| L3-11 | 存量：`ask-md.js` 的 `renderMd` 在临时节点上给 `a[href]` 绑的 click 监听随 `return t.innerHTML` 丢掉（正文里的普通 `<a href>` 点击不经过那里；是否有全局拦截兜底未查）（乙第 1 轮「顺带看到的存量」） | 存量·未查 | 与本块无关 | 要不要另立项查 |
| L3-12 | P61 改写后对照红的特征是两个泛化信息之「或」（「页面里那一段抛了」或「会话面板没建出来」），不如旧版「首屏投影是 260 行」具体（第 1 轮丙 P3-8，第 2 轮 B 提醒整改表没记） | 审计发现·测试脚本·未修（不阻塞） | 三趟对照（空跑绿 / 带同步绿 / 拿掉同步红）仍成立 | 要不要再补一个具体特征（如异常里含 `Cannot read properties of undefined` / `null`） |

### 之前各块留下的、这一轮继续带着的

| 编号 | 事项 | 现状 |
|---|---|---|
| L0-1 | P60：超大会话探针的桩请求偶发被丢（第 3 次），根因未查清 | 本块跑了三次探针没有复现；根因仍未查 |
| L0-2 | 归档更正的 3 份文档（`docs/交接_全线第4块_…`、`docs/交接_流式与重渲整合归一_…`、`docs/审计/工作区_a777后_…`）还没提交 | 随第一块的提交一并带上 |
| L0-3 | 等用户裁定的旧项：问题 5「模型」一键改成跟当前模型；「保留会话右侧分屏」是我的理解（待确认）；慢速逐字；P55～P57 的修法；P61（页面骨架换根之后处置） | 原样带着，全部做完后统一对齐 |
