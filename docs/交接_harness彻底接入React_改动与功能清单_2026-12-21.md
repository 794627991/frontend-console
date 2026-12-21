# harness 彻底接入 React：改动与功能清单

- **日期**：2026-12-21 起。**状态**：进行中（第一块已随 a788 提交推送；第二块未开始）。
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
| 动态页的自愈链（`set_dynEl` / `data-hg-dyn` / 每秒走字） | 随动态页组件化退役，组件自己计时；重建由伪 tab 的重建登记负责 | 外部每秒来问「动态页在不在、该不该走字」是旧画法的脚手架 |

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

（待填。）

### 第三块　页面骨架与委托

（待填。）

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
| L1-7 | 终审全量红：`tests/test_function_length.py` 的 `buildClaudeHarnessTab` 927 行 > 基线 923 | 终审发现·产品·本块引入·未修 | q242 在 `_hgNarrowSync` 里加的 `const was` + 两行注释 + `if` 共 4 行把这个超线函数从 923 撑到 927（改超线函数应当把要改的那一段搬成小函数）。第 5 步的 12 个 Python 守卫没含 `test_function_length`，漏到终审判定；按用户令终审之后主会话不改代码 | 由用户定：把 `_hgNarrowSync` 里新加的几行搬出成小函数（或把 `_hgNarrowSync` 本体搬出），再收紧基线 |
| L1-8 | 终审全量与隔离套件红：`PreviewCards` 的 `visible.length` 在初值为 null 时抛 `TypeError: Cannot read properties of null (reading 'length')`（`web/js/harness/flow/cards.jsx:60`，a787 引入的存量，本块未动 `flow/`） | 终审发现·产品·存量·未修 | `useState(() => settledKnown(cards) || settledCached(cards))` 两者都返回 null 时初值是 null → `if (!visible.length)` 崩。回合一有附件卡片候选且那组还没结论缓存就触发（真页面首帧渲染也会抛错）。本会话数据源带出了卡片候选，`tests/js/big-session.test.mjs`「本会话」源 1 条红、隔离套件 `test_l1_boot_without_backend` 的 M04e「本会话」段 FAIL 都是它；按用户令终审之后主会话不改代码 | 由用户定：初值兜成 `|| []` 或 `if (!visible || !visible.length)`（一行） |

### 之前各块留下的、这一轮继续带着的

| 编号 | 事项 | 现状 |
|---|---|---|
| L0-1 | P60：超大会话探针的桩请求偶发被丢（第 3 次），根因未查清 | 本块跑了三次探针没有复现；根因仍未查 |
| L0-2 | 归档更正的 3 份文档（`docs/交接_全线第4块_…`、`docs/交接_流式与重渲整合归一_…`、`docs/审计/工作区_a777后_…`）还没提交 | 随第一块的提交一并带上 |
| L0-3 | 等用户裁定的旧项：问题 5「模型」一键改成跟当前模型；「保留会话右侧分屏」是我的理解（待确认）；慢速逐字；P55～P57 的修法；P61（页面骨架换根之后处置） | 原样带着，全部做完后统一对齐 |
