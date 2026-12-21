// 面板首页：已安装区（卡片、勾选、导出钮）+ SkillHub 发现区（榜单标签 / 话题筛选 / 卡片 / 空态）。
// 装配数据走 model.js 的 homeView；点击（卡片、标签、勾选、安装、禁用、卸载、导出、检查更新）
// 经 on 交回 skills.js。卡片名字行右下的角标与「已是最新」的口径在 instCardView 里。
import { useLayoutEffect, useRef } from 'react';
import { ICO16 } from '../../core/icons.js';
import { useUi } from '../useui.js';
import { SK_TABS, SK_TOPICS, homeView } from './model.js';
import { SkIco } from './ico.js';


export function SkHome({ store, on }) {
  const rows = useUi(store, 'rows');
  const tab = useUi(store, 'tab');
  const topic = useUi(store, 'topic');
  const loading = useUi(store, 'loading');
  const inst = useUi(store, 'inst');
  const sel = useUi(store, 'sel');
  const updates = useUi(store, 'updates');
  const instKeys = useUi(store, 'instKeys');
  const homeAt = useUi(store, 'homeAt');
  const v = homeView({ rows, tab, topic, loading, inst, sel, updates, instKeys });
  // 回到首页时把滚动位置恢复到点进详情前的：列表提交之后、绘制之前做（#skBody 是这一块的父节点，视图切换中不换）
  const first = useRef(null);
  useLayoutEffect(() => {
    const body = first.current ? first.current.parentElement : null;
    if (body) body.scrollTop = homeAt ? homeAt.top : 0;
  }, [homeAt]);
  return (
    <>
      <div className="sk-sec" ref={first}>
        <div className="sk-sec-h"><b>已安装 {v.instN}</b>
          <span className="sk-sec-ops">
            <button type="button" className="sk-btn sm" data-sk-updates
              onClick={() => on.checkUpdates()}>检查更新</button>
            <button type="button" className="sk-btn sm" data-sk-export
              disabled={!v.exportN} onClick={() => on.exportPack()}>导出离线包({v.exportN})</button>
          </span></div>
        <div className="sk-grid inst">
          {v.instCards.length
            ? v.instCards.map((c) => <SkInstCard key={c.name} c={c} on={on} />)
            : <div className="sk-empty">尚未安装任何技能——在下方 SkillHub 挑一个吧</div>}
        </div>
      </div>
      <div className="sk-sec">
        <div className="sk-sec-h"><b>SkillHub 发现</b></div>
        <div className="sk-chips">
          {SK_TABS.map((t) => (
            <button type="button" key={t[0]} className={'sk-chip' + (tab === t[0] ? ' on' : '')}
              data-sk-tab={t[0]} onClick={() => on.tab(t[0])}>{t[1]}</button>
          ))}
          <span className="sk-chip-sep"></span>
          {SK_TOPICS.map((t) => (
            <button type="button" key={t} className={'sk-chip' + (topic === t ? ' on' : '')}
              data-sk-topic={t} onClick={() => on.topic(t)}>{t}</button>
          ))}
        </div>
        <div className="sk-grid">
          {v.grid.kind === 'cards'
            ? v.grid.cards.map((c) => <SkRowCard key={c.key} c={c} on={on} />)
            : <div className="sk-empty">{v.grid.text}</div>}
        </div>
      </div>
    </>
  );
}

/** 发现页一张卡：点卡开详情，安装钮自己拦住冒泡（原委托里按钮不算「点卡片」）。 */
function SkRowCard({ c, on }) {
  return (
    <div className="sk-card" data-sk-key={c.key} title={c.title} onClick={() => on.open(c.key)}>
      <SkIco v={c.ico}></SkIco>
      <div className="sk-card-m">
        <div className="sk-card-n"><b>{c.name}</b></div>
        <div className="sk-card-d">{c.desc}</div>
        <div className="sk-card-f"><span>{c.source}</span>
          <span><span style={{ verticalAlign: '-2.5px' }} dangerouslySetInnerHTML={{ __html: ICO16.download }}></span> {c.installs}</span>
        </div>
      </div>
      <button type="button" className="sk-btn sm pri" data-sk-install={c.key}
        disabled={c.installing}
        onClick={(e) => { e.stopPropagation(); on.install(c.key); }}>
        {c.installing ? '安装中…' : '安装'}</button>
    </div>
  );
}

/** 已安装一张卡：勾选导出；user 源的卡勾选框/按钮之外可点开本地详情，右侧是禁用/卸载；
 *  其它来源只读。点开本地详情沿用原委托的判法：落在 button/input/label 上的不算。 */
function SkInstCard({ c, on }) {
  return (
    <div className={'sk-card' + (c.off ? ' off' : '')}
      data-sk-local={c.local ? c.name : undefined}
      style={c.local ? { cursor: 'pointer' } : undefined}
      onClick={c.local ? (e) => { if (!e.target.closest('button,input,label')) on.openLocal(c.name); } : undefined}>
      <input type="checkbox" className="sk-sel" data-sk-sel={c.name} checked={c.checked}
        title="勾选导出离线包" onChange={(e) => on.selToggle(c.name, e.target.checked)}></input>
      <SkIco v={c.ico}></SkIco>
      <div className="sk-card-m">
        <div className="sk-card-n"><b>{c.name}</b>
          {c.tags.map((t, i) => <u key={i} className={t.cls} title={t.title}>{t.text}</u>)}
        </div>
        <div className="sk-card-d">{c.desc}</div>
        {c.updDone ? <div className="sk-card-f"><span>已是最新</span></div> : null}
      </div>
      <span className="sk-ops">
        {c.ops
          ? c.ops.map((o, i) => (
            <button type="button" key={i}
              className={'sk-btn sm' + (o.danger ? ' danger' : '')}
              data-sk-disable={o.act === 'disable' ? o.name : undefined}
              data-sk-off={o.act === 'disable' ? o.off : undefined}
              data-sk-uninstall={o.act === 'uninstall' ? o.name : undefined}
              onClick={() => (o.act === 'disable' ? on.disable(o.name, o.off === '1') : on.uninstall(o.name))}>
              {o.label}</button>
          ))
          : <span className="sk-ro">{c.ro}</span>}
      </span>
    </div>
  );
}
