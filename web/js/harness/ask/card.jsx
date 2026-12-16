// 提问卡：模型调 mcp__harness__ask_user 问用户要选择时，浮在输入卡上方的那张（多题分页、选项、自由输入、忽略 / 提交；
// 答完之后回显已选、随即收起）。卡与草稿都在界面状态仓库里（base.js 的 _UI，读写在 ask/host.js），这里只管画；
// 点了之后做什么经 on 交回宿主。挂在模板留的槽里（[data-hg-askslot]）。
// 样式、探针找节点用的类名与 data-hg-* 不随画法变。
import { useLayoutEffect, useRef, useState } from 'react';
import { useUi } from '../useui.js';
import { EMPTY_DRAFT, askReady, doneView, hintText, optionTexts } from './model.js';

const NO_DRAFTS = {};

function AskOption({ qi, oi, o, multi, picked, locked, onPick }) {
  const { label, desc } = optionTexts(o);
  return (
    <button type="button" className={'h-ask-opt' + (picked ? ' on' : '')} data-hg-ask-opt={qi}
      data-hg-ask-label={label} data-hg-ask-multi={multi ? '1' : ''} disabled={locked}
      onClick={() => onPick(qi, label)}>
      <span className="h-ask-num">{oi + 1}</span>
      <span className="h-ask-opt-txt">
        <b>{label}</b>
        {desc ? <span className="h-ask-desc">{desc}</span> : null}
      </span>
    </button>
  );
}

/** 答完之后接在选项末尾的那张「补充说明」卡：复用选项的样子，不可点。题里带选项的照选项画序号位（这里写 ✎），
 *  纯自由输入的题没有选项，画选项的圆点位。 */
function Xopt({ withNum, text }) {
  return (
    <div className="h-ask-opt hg-ask-xopt on" title="用户的补充说明（已随作答提交）">
      {withNum ? <span className="h-ask-num">✎</span> : <span className="h-ask-radio"></span>}
      <span className="h-ask-opt-txt"><b><span className="hg-ask-xbadge">补充说明</span>{text}</b></span>
    </div>
  );
}

/** 一道题：题头（徽章、题面、「可多选」、多题时的翻页器）、选项、自由输入。多题时只有当前页可见（样式表按 .cur 认）；
 *  翻页器每页的头里都有，只在当前页露出来。 */
function AskQuestion({ q, qi, page, pages, draft, picked, extraShown, finished, act }) {
  const paged = pages > 1;
  const multi = !!q.multiSelect;
  const opts = q.options || [];
  const sel = (draft.sel || {})[qi] || [];
  const isOn = (o) => (finished ? picked : sel).indexOf(optionTexts(o).label) >= 0;
  return (
    <div className={'h-ask-q' + (paged ? ' h-ask-page' : '') + (paged && qi === page ? ' cur' : '')}>
      <div className="h-ask-head">
        <span className="h-ask-badge">{q.header || '请选择'}</span>
        <span className="h-ask-title">{q.question || ''}</span>
        {multi ? <span className="h-ask-multi">可多选</span> : null}
        {paged ? (
          <span className="h-ask-pgr">
            <button type="button" className="h-ask-pgv" data-hg-pg="-1" title="上一题" disabled={page === 0}
              onClick={() => act.askPage(-1)}>‹</button>
            <span className="h-ask-pgn">{page + 1}/{pages}</span>
            <button type="button" className="h-ask-pgv" data-hg-pg="1" title="下一题" disabled={page === pages - 1}
              onClick={() => act.askPage(1)}>›</button>
          </span>
        ) : null}
      </div>
      <div className="h-ask-opts">
        {opts.map((o, oi) => (
          <AskOption key={oi} qi={qi} oi={oi} o={o} multi={multi} picked={isOn(o)} locked={finished}
            onPick={act.askPick} />
        ))}
        {finished && extraShown ? <Xopt withNum={opts.length > 0} text={extraShown} /> : null}
      </div>
      {finished ? null : (
        <div className="h-ask-extra">
          {/* 每题可以自由输入（用户定调「选项不够时要能自己打字」）：留空提交就是纯选项，只打字不点选也放行。
              这个输入框不能让浏览器当成可记忆的表单字段（用户实锤「黑色弹窗与 UI 风格不符」：Edge 的自动填充建议面板
              会弹出来，样式管不了）。autocomplete=off 在 Chromium 对「疑似登录 / 地址」的字段会被忽略，所以三样一起上：
              off、type=search（浏览器不把它当表单字段存）、不设 name（没有 name 的字段不进自动填充库）。
              组合输入（中文输入法选字）里的回车是确认候选词，不提交——主输入框同款判断 */}
          <input className="h-ask-x" type="search" data-hg-askx={qi} spellcheck="false" autoComplete="off"
            aria-autocomplete="none" placeholder="输入你的回答…" title="回车提交"
            value={(draft.extra || {})[qi] || ''}
            onChange={(e) => act.askExtra(qi, e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== 'Enter' || e.nativeEvent.isComposing || !act.ready) return;
              e.preventDefault();
              act.askSubmit(false);
            }} />
        </div>
      )}
    </div>
  );
}

/** 一张卡。答完（done）与被收走（leaving：会话中断、结束）都要收起——收起要先量现在的高度当过渡的起点
 *  （样式表里写的封顶值到 0 不播动画），再挂收起的类；这两步必须在同一拍里做完，所以分两次渲染、中间不画到屏幕上。
 *  收完由宿主从名单里摘掉（ask/host.js 的 _leave）。 */
function AskCard({ card, draft, on }) {
  const { questions } = card;
  const finished = card.done;
  const going = card.done || card.leaving;
  const page = draft.page || 0;
  const ready = askReady(questions, draft);
  const view = finished ? doneView(questions, card) : null;
  const root = useRef(null);
  const [closing, setClosing] = useState(false);
  useLayoutEffect(() => {
    if (!going || closing) return;
    const el = root.current;
    if (el) { el.style.maxHeight = el.offsetHeight + 'px'; void el.offsetWidth; }
    setClosing(true);
  }, [going, closing]);
  const act = {
    askPick: (qi, label) => on.askPick(card.reqId, qi, label),
    askPage: (delta) => on.askPage(card.reqId, delta),
    askExtra: (qi, text) => on.askExtra(card.reqId, qi, text),
    askSubmit: (ignore) => on.askSubmit(card.reqId, ignore),
    ready,
  };
  return (
    <div className={'h-ask h-ask-dock' + (closing ? ' done hg-out' : '')} data-hg-ask={card.reqId} data-hg-page={page} ref={root}>
      {questions.map((q, qi) => (
        <AskQuestion key={qi} q={q} qi={qi} page={page} pages={questions.length} draft={draft} finished={finished}
          picked={view ? view[qi].chosen : null} extraShown={view ? view[qi].extra : ''} act={act} />
      ))}
      {finished ? (
        <div className="h-ask-foot"><span className="h-ask-done">✓ 已提交</span></div>
      ) : (
        <div className="h-ask-foot">
          <span className="h-ask-hint">{hintText(questions, draft)}</span>
          <button type="button" className="h-ask-ignore" data-hg-ask-send={card.reqId} disabled={card.submitting}
            onClick={() => act.askSubmit(true)}>忽略</button>
          <button type="button" className="h-ask-submit" data-hg-ask-send={card.reqId} disabled={!ready || card.submitting}
            onClick={() => act.askSubmit(false)}>{card.submitting ? '提交中…' : '提交'}</button>
        </div>
      )}
    </div>
  );
}

/** 提问卡的停靠处：当前会话有卡才画（没卡时这里什么都没有）。草稿按会话分桶，取当前会话、这张卡的那一份。 */
export function AskDock({ store, on }) {
  const cards = useUi(store, 'askCards');
  const sid = useUi(store, 'sid');
  const drafts = useUi(store, 'askDrafts');
  if (!cards.length) return null;
  const mine = drafts[sid] || NO_DRAFTS;
  return (
    <div className="hg-ask-dock" data-hg-askdock>
      {cards.map((card) => (
        <AskCard key={card.reqId + ':' + card.seq} card={card} draft={mine[card.reqId] || EMPTY_DRAFT} on={on} />
      ))}
    </div>
  );
}
