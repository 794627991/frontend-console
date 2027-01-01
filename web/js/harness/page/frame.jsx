// 会话页的骨架：整棵 .hg（左栏、主区、右侧分屏、隐藏的文件框）由这一个 React 根画。类名、data-hg-*、槽容器
// 是红线：样式、探针、taskpanel.js 的面板按它们找节点，改名会坏。槽里的内容直接是骨架的子组件；原生节点
// （流容器、输入框、导轨、分屏的几个节点）经 ref 调 on.node(key, el) 交回宿主；按钮与输入框的事件都调 on 交上去的
// 入口（组件只交事件，不认识实现）。
import { useCallback, useMemo, useState } from 'react';
import { ICO16 } from '../../core/icons.js';
import { useUi } from '../useui.js';
import { SideList, SideSearch } from '../composer/side.js';
import { TaskPanelBtn, TopHead, TopState } from '../composer/topbar.js';
import { Foot } from '../composer/foot.js';
import { QueueBar } from '../composer/queue.js';
import { AttBar, Head, QuoteBar } from '../composer/upper.js';
import { InputOverlay } from '../composer/overlay.js';
import { MentionDrop } from '../pop/mention.js';
import { PopLayer } from '../pop/layer.js';
import { AskDock } from '../ask/card.js';
import { JumpBtm } from '../composer/jumpbtm.js';
import { Capsule } from '../capsule/capsule.js';
import { SubTabs } from '../subpane/tabs.js';
import { Welcome } from './welcome.js';
import { SysCards } from './syscards.js';
import { CtxMenu } from './ctxmenu.js';

/** 流容器里的两块按状态画的非流内容：欢迎页（没有会话时）与斜杠命令的本地结果卡。自订阅，不带着整页重画。 */
function FlowExtras({ store, on }) {
  const welcome = useUi(store, 'welcome');
  const cards = useUi(store, 'sysCards');
  return (
    <>
      {welcome ? <Welcome /> : null}
      <SysCards list={cards} on={on} />
    </>
  );
}

/** 左栏底部的 Proxy 钮：状态文案与类在界面状态里（proxy，shell.js 的 hgProxyRefreshState 写）。 */
function ProxyBtn({ store, on }) {
  const proxy = useUi(store, 'proxy');
  return (
    <button className="hg-prompt-btn" data-hg-proxy-btn onClick={on.proxyOpen}
      title="AI 代理：重试代理（429/5xx 自动重试）+ 用量统计。点开代理面板">
      <img src="/ico/proxy.png" alt="proxy" style={{ width: '14px', height: '14px', verticalAlign: '-2px' }} /> Proxy
      <span className={'hg-proxy-state' + (proxy && proxy.cls ? proxy.cls : '')} data-hg-proxy-state>
        {proxy ? proxy.txt : '检测中…'}
      </span>
    </button>
  );
}

/** 左边栏：新建 / 恢复会话、搜索槽、会话列表槽、技能仓库、Proxy、可选模块的入口槽。 */
function Side({ store, on }) {
  return (
    <div className="hg-side">
      <div className="hg-side-head">
        <button className="hg-new-btn" data-hg-new title="新建会话" onClick={on.newChat}>✚ 新建会话</button>
        <button className="hg-new-btn hg-recover-btn" data-hg-recover onClick={on.recoverOpen}
          title="扫描磁盘上的会话记录，找回列表里消失的会话（异常丢失/误删都可找回）">⟲ 恢复会话</button>
      </div>
      <div className="hg-search-wrap" data-hg-searchwrap><SideSearch store={store} /></div>
      <div className="hg-sessions" data-hg-sessions><SideList store={store} /></div>
      <button className="hg-prompt-btn" data-hg-skills-btn onClick={on.skillsRepo}
        title="技能仓库：发现/安装/管理 AI 技能（skills.sh），支持离线包与中文汉化">
        <span dangerouslySetInnerHTML={{ __html: ICO16.puzzle }} /> 技能仓库
      </button>
      <ProxyBtn store={store} on={on} />
      {/* 可选功能模块的入口按钮的槽位（shell.js 的 addSideExtras / mountSideExtras）：模块自己往这里放按钮；没有模块登记时它是空的 */}
      <div className="hg-side-extras" data-hg-side-extras></div>
    </div>
  );
}

/** 主区：标题行与消息区；下方输入卡（上：排队条 / 引用条 / 附件条；卡内：提问卡、头、衬底 + 输入框、@ 下拉、底部一行）；
 *  卡片外框末尾是弹层的槽。原生节点与输入框事件经 on 交回宿主。焦点在子代理详情时（focusSub），消息区换成
 *  .hg-flow-sub（同一套会话流画那个子代理自己的过程，v4main 的 v4FocusSub 挂），主会话流就地隐藏保留接线，
 *  输入框禁用（子代理详情是只读视图，用户拍板「子代理主区详情……输入卡禁用」）。 */
function Main({ store, on, flowRef, flowEl }) {
  const rf = useMemo(() => ({
    rail: (el) => on.node('rail', el),
    flowSub: (el) => on.node('flowSub', el),
    input: (el) => on.node('input', el),
    card: (el) => on.node('inputCard', el),
  }), [on]);
  const focusSub = useUi(store, 'focusSub');
  return (
    <div className="hg-main">
      <div className="hg-top">
        {/* 左边（项目目录、标题）、任务管理的入口、右边（状态词）是 React 画的（composer/topbar.jsx），包着的层自己不占盒子（样式里 display: contents） */}
        <div data-hg-tophead><TopHead store={store} /></div>
        <span className="hg-flex1"></span>
        <div data-hg-toppanel><TaskPanelBtn on={on} /></div>
        <div data-hg-topstate><TopState store={store} /></div>
      </div>
      <div className="hg-flowwrap">
        <nav className="hg-rail" data-hg-rail aria-label="回合导航（ZCode 同款快速跳转）" ref={rf.rail}></nav>
        <div className="hg-flow" data-hg-flow style={focusSub ? { display: 'none' } : undefined} ref={flowRef}><FlowExtras store={store} on={on} /></div>
        {/* 子代理主区详情（v4main.js 的 v4FocusSub 把同一套会话流挂到这里）：激活时顶替 .hg-flow */}
        <div className="hg-flow-sub" data-hg-flow-sub style={focusSub ? undefined : { display: 'none' }} ref={rf.flowSub}></div>
        {/* 「回到最新」钮（composer/jumpbtm.jsx）：滚动容器由骨架交进去（流容器挂上之后才建） */}
        <div data-hg-jumpslot>{flowEl && !focusSub ? <JumpBtm flow={flowEl} on={on} /> : null}</div>
        {/* 会话动态胶囊（capsule/capsule.jsx）：主会话的状态与右分屏的开关。焦点在子代理详情上时不画——
            它说的是主会话的事，摆在子代理的过程旁边是错位的，谁是这趟任务顶栏面包屑已经写了
            （用户拍板「这两去掉吧，多余了」） */}
        <div data-hg-capslot>{focusSub ? null : <Capsule store={store} on={on} />}</div>
      </div>
      {/* 焦点在子代理详情上时整张输入卡不显示（用户拍板「要不子代理就不显示这个好了」）：子代理详情是只读视图，
          这里的排队 / 附件 / 输入框 / 模型 chip 说的都是主会话的事。只藏不卸（外层打标记、样式里隐藏）——
          输入框节点经 ref 交给宿主，卸了主会话回去就没处接线 */}
      <div className="hg-card-wrap" data-hg-cardwrap data-hg-cardoff={focusSub ? '1' : undefined}>
        {/* 排队条、引用条、附件条（composer/queue.jsx、upper.jsx） */}
        <div data-hg-queuebar><QueueBar store={store} on={on} /></div>
        <div data-hg-quotebar><QuoteBar store={store} on={on} /></div>
        <div data-hg-attbar><AttBar store={store} on={on} /></div>
        <div className="hg-input-card" ref={rf.card}>
          {/* 提问卡（ask/card.jsx）与输入卡的头 */}
          <div data-hg-askslot><AskDock store={store} on={on} /></div>
          <div data-hg-head><Head store={store} on={on} /></div>
          <div className="hg-input-stack">
            {/* 衬底（composer/overlay.jsx） */}
            <div data-hg-overlay><InputOverlay store={store} on={on} /></div>
            <textarea name="hg_input" className="hg-input" data-hg-input rows={1}
              placeholder={focusSub ? '子代理详情是只读视图——点左上「主会话」回去说话'
                : '发消息，@ 引用文件，/ 选择技能 · 可直接粘贴图片'}
              disabled={!!focusSub} spellCheck={false}
              ref={rf.input} onKeyDown={on.inputKey} onInput={on.inputChanged}
              onScroll={on.inputScroll} onPaste={on.inputPaste}></textarea>
          </div>
          {/* @ 引用下拉（pop/mention.jsx）：贴着输入区上缘 */}
          <div data-hg-mention><MentionDrop store={store} on={on} /></div>
          {/* 底部一行整行（composer/foot.jsx） */}
          <div data-hg-foot><Foot store={store} on={on} /></div>
        </div>
      </div>
      {/* 输入卡上的几种弹层（pop/layer.jsx）：定位参照是卡片外框，排在最后才盖得住卡片里的东西 */}
      <div data-hg-popslot><PopLayer store={store} on={on} /></div>
    </div>
  );
}

/** 右侧分屏：拖宽条、tab 条（SubTabs）、收起的 ✕、页体（任务管理面板、「打开文件」、子代理窗格——各自往里建根）。 */
function SubPane({ store, on }) {
  const rf = useMemo(() => ({
    pane: (el) => on.node('subPane', el),
    res: (el) => on.node('subRes', el),
    tabs: (el) => on.node('subTabs', el),
    body: (el) => on.node('subBody', el),
  }), [on]);
  return (
    <div className="hg-subpane" data-hg-subpane style={{ display: 'none' }} ref={rf.pane}>
      <div className="hg-sub-resizer" data-hg-subres title="拖拽调宽" ref={rf.res}></div>
      <div className="hg-sub-wrap">
        <div className="hg-sub-head">
          <div className="hg-sub-tabs" data-hg-subtabs ref={rf.tabs}><SubTabs store={store} on={on} /></div>
          <button className="hg-sub-x" data-hg-subx onClick={on.subClose}
            title="收起窗格（手动打开的窗格回合结束不自动收起；收起后点动态胶囊、顶栏「任务管理」或消息流子代理行可重开）">✕</button>
        </div>
        <div className="hg-sub-body" data-hg-subbody ref={rf.body}></div>
      </div>
    </div>
  );
}

/** 整页骨架：一个根画整棵 .hg。store 是界面状态仓库（组件按需订阅）；on 是宿主交进来的入口表（见 main.js 的 pageOn）。 */
export function PageFrame({ store, on }) {
  const [flowEl, setFlowEl] = useState(null);
  const flowRef = useCallback((el) => { on.node('flow', el); setFlowEl(el); }, [on]);
  const fileRef = useCallback((el) => on.node('file', el), [on]);
  return (
    <div className="hg">
      <Side store={store} on={on} />
      <Main store={store} on={on} flowRef={flowRef} flowEl={flowEl} />
      <SubPane store={store} on={on} />
      <input type="file" data-hg-file multiple style={{ display: 'none' }} name="hg_file" ref={fileRef} onChange={on.fileChange} />
      <CtxMenu store={store} on={on} />
    </div>
  );
}
