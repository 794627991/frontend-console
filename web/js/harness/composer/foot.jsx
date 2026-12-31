// 输入卡底部一行：左边一排工具钮（⋯、附件、截图、权限、技能、MCP），中间上下文圆环、思考深度、模型，右边
// 发送 / 停止。值都取自界面状态仓库（base.js 的 _UI）；点了之后做什么由宿主经 on 交进来（弹层怎么开、文件怎么选）。
// 回合在跑时发送键前多一颗「回车：插话 / 排队」（SteerChip）：这时回车不是发送，是插话或排队，点了互换。
// 这一行里没有活动条：状态词只在动态胶囊上，计时在任务管理面板里（用户定调「状态唯一面=胶囊」）。
//
// 窄屏（卡片宽度不到 600 像素，narrow > 0）：样式按卡片上的 hg-narrow 类把左边的钮和思考、模型都藏起来、⋯ 露出来，
// 点开是同一个菜单（用户原话「左边的 UI 全部收起到一个列表中，右边只保留停止，和上下文环，其他也收到左侧同一个
// 列表中」）。菜单项点的是弹层时锚点换成「⋯」按钮——原来的 chip 这时被藏起来、矩形全是 0。
//
// 按钮里的图标是图标库给的 SVG 串，原样放进按钮，不把 SVG 拆成 JSX：拆了每一枚都要另写一份属性表，图标库换了
// 这里不跟。放进去的文字只来自文案表，模型名过转义。探针、样式、单测找节点用的 data-hg-* 与类名不随画法变。
import { useEffect, useRef, useState } from 'react';
import { ICO, ICO16 } from '../../core/icons.js';
import { useUi } from '../useui.js';
import { escText, modelText, permText, ringView, thinkText } from './model.js';

/** 发送 / 停止：回合在跑是停止（图标换成方块、键染红），不跑是发送。onSend 是宿主给的（忙时停止、闲时发送）。 */
export function SendKey({ store, onSend }) {
  const busy = useUi(store, 'busy');
  const focusSub = useUi(store, 'focusSub');
  const off = !!focusSub;
  return (
    <button
      className={'hg-send' + (busy ? ' stop' : '')}
      data-hg-send disabled={off || undefined}
      title={off ? '子代理详情是只读视图' : (busy ? '停止生成' : '发送（Enter）')}
      aria-label={off ? '子代理详情是只读视图' : (busy ? '停止生成' : '发送')}
      onClick={off ? undefined : onSend}>
      <svg className="hg-ic-send" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19.4 21 12 4 4.6v5.5l10.6 1.9L4 13.9z" /></svg>
      <svg className="hg-ic-stop" viewBox="0 0 24 24" aria-hidden="true"><rect x="4.5" y="4.5" width="15" height="15" rx="3" /></svg>
    </button>
  );
}

/** 回合在跑时才有的一颗：这时按回车是什么意思——插话（交给当前回合，它下一次调模型时带上）还是排队（这一回合
 *  结束后再发）。点了切换（onToggle 由宿主给，记进界面状态与会话页的 send 共用）。回合不在跑时回车就是发送，不画。 */
export function SteerChip({ store, onToggle }) {
  const busy = useUi(store, 'busy');
  const focusSub = useUi(store, 'focusSub');
  const mode = useUi(store, 'steerMode');
  const off = !!focusSub;
  if (!busy) return null;
  const steer = mode !== 'queue';
  return (
    <button className="hg-chip" data-hg-steermode={steer ? 'steer' : 'queue'} disabled={off}
      title={steer ? '现在按回车是插话：交给这一回合，它下一次调模型时带上。点了改成排队'
                   : '现在按回车是排队：这一回合结束后再发。点了改成插话'}
      onClick={off ? undefined : onToggle}>
      {'回车：' + (steer ? '插话' : '排队')}
    </button>
  );
}

/** 上下文圆环：已用的上下文占窗口的百分之几。分母未知（等 /ctx）或还没有用量时只画底轨、不写百分比——「0%」会被
 *  读成「上下文被清空」，而真实语义是「还没统计」。viewBox 与显示尺寸一致（24），r=10 加 3 的描边 → 直径 23，
 *  不裁边。onEl：宿主把这一块的节点接走（容量卡的悬浮与定位还认它），卸载时交回 null。 */
export function CtxRing({ store, onEl }) {
  const ring = useUi(store, 'ctxRing');
  const base = useUi(store, 'compactBase');
  const v = ringView(ring, base);
  const C = 2 * Math.PI * 10;
  return (
    <span className={'hg-cost' + (v.warn ? ' warn' : '')} data-hg-cost ref={onEl}>
      <svg className="hg-ctx-ring" viewBox="0 0 24 24">
        <circle cx="12" cy="12" r="10" fill="none" stroke="var(--border)" strokeWidth="3" />
        {v.full ? (
          <circle cx="12" cy="12" r="10" fill="none" stroke={v.col} strokeWidth="3" strokeDasharray={C}
            strokeDashoffset={C * (1 - v.pct / 100)} strokeLinecap="round" transform="rotate(-90 12 12)" />
        ) : null}
      </svg>
      {v.full ? <span className="hg-ctx-pct">{v.text}</span> : null}
    </span>
  );
}

const MCP_TIP = {
  on: 'MCP：后端运行中。点开看后端地址 / 已注册工具 / 最近调用',
  off: 'MCP：后端未运行。点开看详情',
  unknown: 'MCP：状态未知（没取到后端状态）。点开看详情',
};

/** 底部一行。on 是宿主给的入口：
 *  send（忙时停止、闲时发送）、att（选文件）、snip（截图标注）、
 *  pop(kind, 锚点)（开权限 / 技能 / MCP / 思考 / 模型的弹层）、ringEl（接走圆环的节点）、
 *  beforeMore（开 ⋯ 菜单之前先做：把同一个层叠高度上的弹层关掉）、moreItem(kind, 锚点)（点了菜单里的哪一项）。 */
export function Foot({ store, on }) {
  const perm = useUi(store, 'perm');
  const thinkLv = useUi(store, 'thinkLv');
  const model = useUi(store, 'model');
  const models = useUi(store, 'models');
  const mcpOn = useUi(store, 'mcpOn');
  const narrow = useUi(store, 'narrow');
  const focusSub = useUi(store, 'focusSub');
  const busy = useUi(store, 'busy');
  const steer = useUi(store, 'steerMode') !== 'queue';
  const off = !!focusSub;       // 焦点在子代理详情（只读）：整张输入卡的钮都不可操作（宿主入口也有同样的拦截）
  const [moreOpen, setMoreOpen] = useState(false);
  const moreRef = useRef(null);
  const menuRef = useRef(null);
  // 点菜单外面关掉。监听挂在 document 上，只在开着的那段时间在——面板会反复重建，常驻的会一次叠一个
  useEffect(() => {
    if (!moreOpen) return undefined;
    const outside = (e) => {
      const menu = menuRef.current, more = moreRef.current;
      if (menu && more && !menu.contains(e.target) && !more.contains(e.target)) setMoreOpen(false);
    };
    document.addEventListener('click', outside);
    return () => document.removeEventListener('click', outside);
  }, [moreOpen]);
  // 变宽之后「⋯」被藏起来，菜单开着就成了无锚浮层
  useEffect(() => { if (!narrow) setMoreOpen(false); }, [narrow]);
  const toggleMore = (e) => {
    e.stopPropagation();                   // 不冒泡：弹层的「点外面关掉」挂在 document 上，不拦会被当成点了别处
    if (!moreOpen) on.beforeMore();
    setMoreOpen(!moreOpen);
  };
  const pick = (kind, e) => {
    e.stopPropagation();                   // 同上
    setMoreOpen(false);
    on.moreItem(kind, moreRef.current);
  };
  const confirmPerm = perm === 'confirm';
  const mcpUp = mcpOn === true;
  const mcpTip = mcpUp ? MCP_TIP.on : mcpOn === false ? MCP_TIP.off : MCP_TIP.unknown;
  return (
    <div className="hg-card-foot">
      <button className={'hg-chip hg-chip-ico hg-more' + (moreOpen ? ' open' : '')} data-hg-more title="更多选项"
        ref={moreRef} disabled={off} onClick={toggleMore}>⋯</button>
      <button className="hg-chip hg-chip-ico" data-hg-att title="添加附件（文档会以路径给模型读取）" disabled={off} onClick={on.att}
        dangerouslySetInnerHTML={{ __html: ICO.plus }} />
      <button className="hg-chip hg-chip-ico" data-hg-snip
        title="截图并标注（Snipaste 式框选/箭头/马赛克/文字；确认后自动挂为附件并复制剪贴板）"
        disabled={off} onClick={on.snip} dangerouslySetInnerHTML={{ __html: ICO.camera }} />
      <button className={'hg-chip' + (confirmPerm ? ' perm-confirm' : '')} data-hg-perm
        title="工具执行权限：自动执行（点击切换每次确认）" disabled={off} onClick={(e) => on.pop('perm', e.currentTarget)}
        dangerouslySetInnerHTML={{ __html: ICO.shield + (confirmPerm ? ' 变更前确认 ▾' : '') }} />
      <button className="hg-chip hg-chip-ico" data-hg-skill title="加载技能（插入 /技能名）"
        disabled={off} onClick={(e) => on.pop('skill', e.currentTarget)} dangerouslySetInnerHTML={{ __html: ICO.zap }} />
      <button className={'hg-chip hg-chip-ico' + (mcpUp ? '' : ' off')} data-hg-mcp title={mcpTip}
        disabled={off} onClick={(e) => on.pop('mcp', e.currentTarget)} dangerouslySetInnerHTML={{ __html: mcpUp ? ICO16.plug : ICO16.plugOff }} />
      <span className="hg-flex1" />
      <CtxRing store={store} onEl={on.ringEl} />
      <button className="hg-chip" data-hg-think disabled={off} title="思考深度（当场生效；只有这个模型真有的档位）"
        onClick={(e) => on.pop('think', e.currentTarget)}>{thinkText(thinkLv) + ' ▾'}</button>
      <button className="hg-chip" data-hg-model disabled={off} title="选择模型（当场生效；换到别的方案会重开会话进程）"
        onClick={(e) => on.pop('model', e.currentTarget)}>
        {modelText(model, models) + ' ▾'}
      </button>
      <SteerChip store={store} onToggle={on.steerToggle} />
      <SendKey store={store} onSend={on.send} />
      {moreOpen ? (
        <MoreMenu menuRef={menuRef} perm={perm} thinkLv={thinkLv} model={model} models={models} busy={busy} off={off} steer={steer} onPick={pick} />
      ) : null}
    </div>
  );
}

/** ⋯ 菜单：窄屏下从底部一行收起来的那些，一项一个按钮（顺序同宽屏那一行）。权限、思考、模型三项带着当前的值——
 *  那三个 chip 这时看不见，值只在菜单里看得到；模型名过转义后才拼进 HTML（它是外部来的文本）。
 *  回合在跑时多一项「回车：插话 / 排队」（宽屏时是底部那颗 SteerChip）；输入卡只读时没有它——只读时发不了，
 *  切它没有意义。off：输入卡只读。
 *  onPick(kind, 事件)：点了哪一项（Foot 收起菜单再交给宿主）。 */
export function MoreMenu({ menuRef, perm, thinkLv, model, models, busy, off, steer, onPick }) {
  const item = (kind, html) => (
    <button className="hg-more-item" data-hg-more-item={kind} onClick={(e) => onPick(kind, e)} dangerouslySetInnerHTML={{ __html: html }} />
  );
  return (
    <div className="hg-more-menu" data-hg-moremenu ref={menuRef}>
      {item('att', ICO.plus + ' 添加附件')}
      {item('snip', ICO.camera + ' 截图标注')}
      {item('perm', ICO.shield + ' 权限：<span data-hg-more-permval>' + permText(perm) + '</span>')}
      {item('skill', ICO.zap + ' 加载技能')}
      {item('mcp', ICO.plug + ' MCP')}
      {item('think', ICO.zap + ' 思考深度：<span data-hg-more-thinkval>' + escText(thinkText(thinkLv)) + '</span>')}
      {item('model', '模型：<span data-hg-more-modelval>' + escText(modelText(model, models)) + '</span>')}
      {busy && !off ? item('steer', ICO.next + ' 回车：<span data-hg-more-steerval>' + (steer ? '插话' : '排队') + '</span>') : null}
    </div>
  );
}
