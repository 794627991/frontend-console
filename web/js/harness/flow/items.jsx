// 会话流的一个回合里的各条目：用户气泡、助手正文、子代理行、待办条目、被叫醒回合的标题头、回合在跑时的
// 运行指示，以及并进回合的分割线与团队的两张卡。DOM 是投影的纯函数：开合与展开
// 从视图记忆读（每个组件自己订阅），点击写回视图记忆。条目的类型在回合那里逐个点名（turn.jsx）。
//
// 用户消息上的复制 / 重发 / 编辑、结论上的复制 / 回滚、附件大图与正文点击：组件把事件经 hooks 交给会话页（main.js
// 的 flowAct）；子代理窗格里重发 / 编辑 / 回滚不画（它们动的是主会话），复制就地在按钮上亮一下 ✓。
import { memo, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { timeout } from '../../core/timers.js';
import { ICO16 } from '../../core/icons.js';
import { _hgModelName } from '../base.js';
import { _codeLazyEnhance, attChipsHtml, codeBlockEnhance, copyText, mdBlockStarts, renderMd } from '../ask-md.js';
import { directCard, replyCard } from './teamcard.js';
import { srcText } from './model.js';
import { faceColor, FACE_HTML, paintFace, faceStop } from './face.js';
import { agentBrief, agentDisplayName, agentKey, agentStateWord, agentStatus, agentText, todoBrief } from './toolmeta.js';
import { durationText, elapsedMs, oneLine, placeholderText, timeLabel, toMs } from './text.js';
import { FlowCtx, Html, Icon, MarkRow, STILL, useNow, usePress, useSource } from './bits.js';
import { createStreamMd } from './mdstream.js';
import { histFoldable, histOpen } from './viewmem.js';
import { PreviewCards } from './cards.js';

const FOLD_CHARS = 300;        // 超过这么多字的用户消息先折叠，点「展开全文」才看全
const REWIND_ANCHOR = 60;      // 回滚锚点：回复正文的前 60 字（后端按它定位回合）
const txt = (v) => String(v || '');
/** 不订实况的那一头：做完的子代理行不跟着实况重画。 */
const STILL_EMPTY = Object.freeze({ get: () => '', subscribe: () => () => {} });

// 子代理窗格里的复制：亮一下 ✓ 再换回图标（与宿主的 msgCopy 同一套样子）。那一下的定时器随视图的销毁信号停
function copyHere(btn, text, signal) {
  copyText(text.trim()).then((ok) => {
    if (!ok) return;
    btn.textContent = '✓';
    timeout(() => { btn.innerHTML = ICO16.clipboard; }, 900, signal);
  });
}

/** 用户气泡：右对齐，纯文本（用户拍板「忽略用户消息的一切特殊字符，不做显示变化和排版」）。 */
export const UserBubble = memo(function UserBubble({ row }) {
  const { vm, sub, hooks } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const text = txt(row.text);
  const imgs = Array.isArray(row.images) ? row.images : [];
  const files = Array.isArray(row.files) ? row.files : [];
  const long = text.trim().length > FOLD_CHARS;
  const open = vm.mem.fold.has(row.rowId);
  const atts = imgs.length || files.length;
  // 一个字都没打、只有附件：附着在空气泡上还留着，操作栏（复制 / 重发 / 编辑）就要照旧可用，
  // 所以这一类仍标成 fl-user；只是不画气泡本体
  return (
    <div className={long ? (open ? 'fl-row fl-user longfold open' : 'fl-row fl-user longfold')
                        : (text.trim() || !atts ? 'fl-row fl-user' : 'fl-row fl-user no-bubble')}
         data-row={'r' + row.rowId} data-turn-hi={String(row.rowId)} data-rtext={text}
         onContextMenu={(e) => call(hooks, 'quoteMenu', e)}>
      {atts ? <Html as="div" className="fl-atts" html={attChipsHtml(imgs, files)}
                    onClick={(e) => { const img = e.target.closest && e.target.closest('[data-img]'); if (img) call(hooks, 'openImg', img.dataset.img); }} /> : null}
      {/* 只发图/文件、一个字都没打的消息：不许画一个空气泡（那会是一块空白）。
          以前这里直接画 text，空串就渲染成一个只剩内边距的空盒子（用户截图标红）。
          有文字才画气泡；没文字时附件片自己就是这条消息的全部内容 */}
      {text.trim() ? <div className="fl-bubble">{text}</div> : null}
      {long ? (
        <button type="button" className="fl-fold" data-fl-fold="1" onClick={(e) => { press(e); vm.flip('fold', row.rowId); }}>
          {open ? '收起 ▴' : '展开全文 ▾'}
        </button>
      ) : null}
      {/* 子代理窗格里的「用户消息」是派给它的任务，不是这个人在这儿的输入：没有复制、重发、编辑 */}
      {sub ? null : (
        <div className="fl-acts">
          <button type="button" title="复制" dangerouslySetInnerHTML={{ __html: ICO16.clipboard }}
                  onClick={(e) => call(hooks, 'msgCopy', e.currentTarget, text)} />
          <button type="button" title="重新发送" dangerouslySetInnerHTML={{ __html: ICO16.refresh }}
                  onClick={() => call(hooks, 'msgResend', row)} />
          <button type="button" title="编辑后重发" dangerouslySetInnerHTML={{ __html: ICO16.pencil }}
                  onClick={() => call(hooks, 'msgEdit', row)} />
        </div>
      )}
    </div>
  );
});

/** 正文里的两类可点东西（文档路径链接、代码块复制钮）：它们是渲染出来的 HTML 串里的节点，由正文容器的 onClick 接住；
 *  文档路径必须先判（排在代码块之前）。代码块分支要拦冒泡：分屏页体上还有一层容器级复制（main.js 的 subBodyClick），
 *  不拦会一下复制两次。 */
function mdClick(hooks) {
  return (e) => {
    const doc = e.target.closest && e.target.closest('[data-doc-open]');
    if (doc) { e.preventDefault(); e.stopPropagation(); call(hooks, 'openDocLink', doc); return; }
    const cp = e.target.closest && e.target.closest('.hg-code-copy');
    if (cp) {
      e.stopPropagation();
      const box = cp.closest('.hg-code');
      const code = box && box.querySelector('pre > code');
      if (code) call(hooks, 'copyCode', cp, code.textContent.replace(/\n$/, ''));
    }
  };
}

/** 助手正文：Markdown 渲染出来的一块。代码块的增强与高亮挂在画出来之后：滚到附近才亮；刚逐字流出完定稿的那一次
 *  （eager）在提交里同步做——流出中的时候代码块就带着壳在长，定稿换成整段渲染不许先矮下去一拍再长回来。 */
const Markdown = memo(function Markdown({ text, eager }) {
  const { hooks } = useContext(FlowCtx);
  const ref = useRef(null);
  const html = useMemo(() => renderMd(text), [text]);
  useLayoutEffect(() => {
    if (eager && ref.current) codeBlockEnhance(ref.current);
  }, [html, eager]);
  useEffect(() => {
    if (!eager && ref.current) _codeLazyEnhance(ref.current);
  }, [html, eager]);
  return <div className="fl-md" ref={ref} onClick={mdClick(hooks)} dangerouslySetInnerHTML={{ __html: html }} />;
});

/** 还在长的那一块：每拍换 HTML，换完就把里面的代码块套上壳（只套壳、不高亮——每拍重新高亮一段代码是白花钱，颜色等它
 *  稳定下来再上）。单独一个组件、位置固定，不与带着记号的稳定块排在一个列表里。 */
const LiveBlock = memo(function LiveBlock({ html }) {
  const ref = useRef(null);
  useLayoutEffect(() => { if (ref.current) codeBlockEnhance(ref.current, true); });
  return html ? <div className="fl-md-part" ref={ref} dangerouslySetInnerHTML={{ __html: html }} /> : null;
});

/** 流出中的正文（按块稳定的做法见 mdstream.js）：稳定下来的部分一个容器一个容器地接在前面，画上去就不再动，代码块
 *  在并进来的时候增强并高亮；还在长的最后一块每拍重画。
 *  定稿之后换成 Markdown 整段渲染一次，与定格态完全一样。 */
const MarkdownLive = memo(function MarkdownLive({ text }) {
  const { hooks } = useContext(FlowCtx);
  const [step] = useState(() => createStreamMd(mdBlockStarts, renderMd));
  const { done, live } = step(text);
  const doneRef = useRef(null);
  useLayoutEffect(() => { if (doneRef.current) codeBlockEnhance(doneRef.current); });
  return (
    // 稳定下来的块装在自己那个容器里、只往里加：还在长的那一个排在它后面、位置才是固定的，每拍换内容的只是它
    <div className="fl-md fl-md-stream" onClick={mdClick(hooks)}>
      <div className="fl-md-done" ref={doneRef}>
        {done.map((b) => <Html key={b.key} as="div" className="fl-md-part" html={b.html} />)}
      </div>
      <LiveBlock html={live} />
    </div>
  );
});

/** 助手正文行：结论与夹在工具之间的中间说明都是它，各成一行、不折叠。isLast = 它是这个回合的结论：回合做完
 *  了才有操作栏（复制、回滚到这里、展开 / 收起本回合的过程、实跑的模型、完成时刻）。
 *  回滚只给还有下文的回复：最后一个回合的结论就是最新一条回复，它之后没有可删的回合——不画回滚按钮。 */
export const TextRow = memo(function TextRow({ item, unit, isLast }) {
  const { vm, model, sub, signal, hooks } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  // 今天是哪天单独订：定格的回合复用上一次装配的结果，不订的话过了午夜它上面的时刻不会改写成「昨天」；
  // 订整个结构快照又会让挂着的结论行跟着每一帧重画
  const dayAt = useSource(model.dayAt);
  const row = item.row;
  // 流出中订逐字的拍数：行上的文本是就地往后追加的，条目对象的引用不变，不订的话这一行不重画
  const streaming = item.streaming === true && !!unit.running;
  // 这一行是不是从流出中定稿来的（只看它第一次画出来的时候）：是的话定稿的那一次代码块同步增强，见 Markdown
  const [wasLive] = useState(streaming);
  useSource(streaming ? model.live : STILL);
  const done = isLast && !unit.running;        // 还在跑的时候这个位置是运行指示
  const foldable = histFoldable(unit, sub);    // 结论之前有过程、收得进「已工作」
  const shown = histOpen(vm.mem, unit, sub);   // 本回合的「已工作」此刻摊开着没有
  // 行上的模型名只写模型名本身（带着供应方标识的写法不上面，规则在 base.js）
  const name = _hgModelName(txt(row.model)).split('[')[0];
  // 回滚滚的是主会话：子代理窗格里的结论不带那个入口；最新一条回复之后没有可删的回合，也不带
  const units = model && typeof model.get === 'function' ? (model.get() || {}).units || [] : null;
  let lastTurn = null;
  if (units) for (let i = units.length - 1; i >= 0; i--) { if (!units[i].loose) { lastTurn = units[i]; break; } }
  // 右键引用在子代理窗格也开着（主窗与子窗格同一套 hooks，甩掉成员的话当「我」引用由宿主自己处理）
  const rewind = done && !sub && !(lastTurn && lastTurn.key === unit.key);
  const rwa = txt(row.text).trim().slice(0, REWIND_ANCHOR);
  // 结论上的「复制」：子代理窗格里就地在按钮上亮一下 ✓（copyHere）；主会话里交宿主（渲染后纯文本走剪贴板）
  const onCopy = sub ? (e) => copyHere(e.currentTarget, txt(row.text), signal)
    : (e) => {
      const host = e.currentTarget.closest('.fl-text');
      const md = host && host.querySelector('.fl-md');
      const t = ((md && md.textContent) || txt(row.text)).trim();
      if (t) call(hooks, 'msgCopy', e.currentTarget, t);
    };
  return (
    <div className={rewind ? 'fl-row fl-text can-rewind' : 'fl-row fl-text'} data-row={'r' + row.rowId}
         onContextMenu={(e) => call(hooks, 'quoteMenu', e)}>
      {streaming ? <MarkdownLive text={txt(row.text)} /> : <Markdown text={txt(row.text)} eager={wasLive} />}
      {item.cards ? <PreviewCards unit={unit} /> : null}
      {done ? (
        <div className="fl-acts">
          <button className="h-acopy" type="button" title="复制" dangerouslySetInnerHTML={{ __html: ICO16.clipboard }}
                  onClick={onCopy} />
          {rewind ? (
            <button type="button" data-hg-rewind="" title="回滚到这里"
                    onClick={(e) => call(hooks, 'msgRewind', e.currentTarget, rwa, (row.at || 0) + (Number(row.durMs) || 0))}
                    dangerouslySetInnerHTML={{ __html: ICO16.restore }} />
          ) : null}
          {foldable ? (
            // 与「已工作」那颗头是同一件事：摊开着就收起，收着就展开。收不起来的回合（出了事、没有结论）
            // 过程本来就摊着，没有这颗按钮
            <button type="button" className="wide" data-fl-collapse="1"
                    title={(shown ? '收起过程' : '展开过程') + '本回合的过程'}
                    onClick={(e) => { press(e); vm.toggle('hist', unit.key); }}>
              {shown ? '收起过程' : '展开过程'}
            </button>
          ) : null}
          {name ? <span className="fl-model">{name}</span> : null}
          <time>{timeLabel(toMs(row.at), dayAt)}</time>
        </div>
      ) : null}
    </div>
  );
});

/** 子代理的头像：动作只改 SVG 的属性、不重建节点——壳由 React 出（一次），画与停走 face.js。
 *  交给 React 的那个对象必须是同一个引用：它比的是 dangerouslySetInnerHTML 这个对象本身，每次给新的就重写一遍
 *  innerHTML，把 paintFace 写在 svg 上的机身色与表情抹掉（机身色没有样式表兜底，一抹就是黑的）。 */
const FACE_HTML_OBJ = { __html: FACE_HTML };
function Face({ name, status }) {
  const { signal, still } = useContext(FlowCtx);
  const ref = useRef(null);
  const ctx = useMemo(() => ({ signal, still }), [signal, still]);
  useEffect(() => {
    paintFace(ref.current, name, status, ctx);
  }, [name, status, ctx]);
  // 节点要在挂上的时候存进闭包：卸载时 React 已经把 ref 清成 null，收尾里再去读就什么都没有了
  useEffect(() => {
    const el = ref.current;
    return () => faceStop(el);
  }, []);
  return <span className="fl-facebox" ref={ref} dangerouslySetInnerHTML={FACE_HTML_OBJ} />;
}

/** 子代理条目：单独成行、不折叠。行首是头像，接着是名字（身份色）和这一趟在做什么；点一下打开它的会话窗格。
 *  运行与做完由头像区分，只有等待、失败、停止才写状态词。 */
export const AgentRow = memo(function AgentRow({ item }) {
  const { vm, agents, hooks } = useContext(FlowCtx);
  useSource(vm.version);
  const b = agentBrief(item);
  const aid = agentKey(item.row, item.sub);
  const src = useMemo(() => agents.of(aid), [agents, aid]);
  const end = useMemo(() => agents.state(aid), [agents, aid]);
  // 档案比投影行先结束的（会话被打断、完成的通知丢了）行要跟着停：结束状态一直订着，不看这一刻是不是运行中——
  //  只在运行中才订的话，这一行画出来之后才落定的那一回就没人通知它
  const settled = useSource(end);
  const st = agentStatus(item, settled);
  const latest = useSource(st === 'running' ? src : STILL_EMPTY);
  const line = agentText(item, st === 'running' ? latest : '', settled);
  return (
    <div className={'fl-agent' + (st === 'running' ? ' run' : '') + (st === 'failed' ? ' fail' : '')} data-row={item.key}>
      <button type="button" className="fl-arow" data-fl-agent={aid} onClick={() => call(hooks, 'openAgent', aid)}>
        <Face name={b.name} status={st} />
        <span className="fl-aname" style={{ color: faceColor(b.name) }}>{agentDisplayName(b.name)}</span>
        <span className="fl-atext" data-fl-alive={st === 'running' ? aid : undefined} title={line}>{line}</span>
        <span className="fl-tstate" title={st === 'failed' ? oneLine(txt(item.sub && item.sub.summary) || txt(item.row.output), 400) : undefined}>
          {agentStateWord(st)}
        </span>
      </button>
    </div>
  );
});

/** 待办条目：单独成行（用户拍板「zcode的代办是独立的一个…并且可以点开」）。行里写「待办」、当前做到的那一条、
 *  做完了几条；点开是整张清单。 */
export const TodoRow = memo(function TodoRow({ item }) {
  const { vm } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const b = todoBrief(item.row);
  const open = vm.mem.todo.has(item.key);
  const failed = item.row.status === 'error';
  return (
    <div className={'fl-tool fl-todoitem' + (open ? ' open' : '') + (failed ? ' fail' : '')} data-row={item.key}>
      <button type="button" className="fl-trow" data-fl-todo={item.key} onClick={(e) => { press(e); vm.flip('todo', item.key); }}>
        <Icon n="todo" />
        <span className="fl-tname">待办</span>
        <span className="fl-ttext fl-todocur" title={b.current || undefined}>{b.current || '待办'}</span>
        <span className="fl-stat fl-todocount">{b.total ? b.done + '/' + b.total : ''}</span>
        <Icon n="chevD" />
      </button>
      {open && !failed && b.plan.length ? (
        <div className="fl-tbody">
          <div className="fl-todo">
            {b.plan.map((p, i) => (
              // 进行中的那项用 activeForm（「正在做某事」的说法），其余用 content
              <div className={'fl-todo-row ' + p.status} key={i}>
                <span className="fl-todo-ico" dangerouslySetInnerHTML={{ __html: todoMark(p.status) }} />
                <span className="fl-todo-txt">{txt(p.status === 'in_progress' && p.active ? p.active : p.text)}</span>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
});

// 清单每一行的状态图标：做完打勾，进行中是箭头（静态的：这个状态会在页面上停很久，转圈会跟加载混在一起），没做的空心圆
function todoMark(status) {
  return status === 'completed' ? ICO16.checkCircle : status === 'in_progress' ? ICO16.arrowRight : ICO16.dotOff;
}

/** 被叫醒的回合开头的标题头：纯文字、次要色、不带图标——照 ZCode 的后台结果头。 */
export const SourceHead = memo(function SourceHead({ unit }) {
  return <div className="fl-src" data-row="src"><span>{srcText(unit)}</span></div>;
});

/** 回合在跑时跟在尾上的运行指示：小球 + 一句话 + 计时。一个字都还没说时轮换占位文案，说上了就写「工作中」。 */
export function LiveRow({ unit }) {
  const { signal } = useContext(FlowCtx);
  const now = useNow(true, signal);
  const ms = elapsedMs(unit, now);
  const fresh = !unit.said;
  return (
    <div className="fl-live">
      <span className="fl-orbs"><i></i><i></i><i></i></span>
      <span className={fresh ? 'fl-flow fl-ph' : 'fl-flow'}>
        {fresh ? placeholderText(ms, unit.rows.length ? unit.rows[0].rowId : 0) : '工作中'}
      </span>
      <time hidden={fresh}>{fresh ? '' : durationText(ms)}</time>
    </div>
  );
}

/** 回合里不属于 AI 过程的那几行：团队直达与成员答复两张卡、分割线。它们并进前面最近的那个回合、按原位单独成行，
 *  不随过程折叠（见 model.js）。 */
export const CardRow = memo(function CardRow({ row }) {
  if (row.mkind === 'team_direct') {
    // 投影行是后端写的，键名跟后端走：图片张数在行上是 n_images——读错名字不会有报错，只是那一行上永远不出「N 张图」；
    // 两头对不对得上由后端的 tests/test_v4feed.py 拿真投影出来的行对着这里的源码比
    const e = { text: txt(row.text), to: row.to || [], results: row.results || [], nImages: row.n_images || 0, files: row.files || [] };
    return <TeamCard kind="direct" row={row} v={directCard(e)} />;
  }
  if (row.mkind === 'team_reply') {
    const e = { text: txt(row.text), member: row.member || '', msid: row.msid || '' };
    return <TeamCard kind="reply" row={row} v={replyCard(e)} />;
  }
  return <MarkRow row={row} />;
});

/** 团队的一张卡（视图算法见 teamcard.js）。外观与回合里的条目同一套（flow.css 的 .fl-tcard）：一条淡边、圆角、头是
 *  一行弱色的小字，没有强调色的侧条（用户批注「风格严重不符修改一下风格？现在格格不入！」）；卡与卡上的信息照旧
 *  （用户拍板「这个红框内的回来的通知卡我很喜欢，务必保留」）。正文长了的展开记在视图记忆里，与用户气泡的「展开全文」
 *  同一份。「查看完整过程」经 hooks.teamGo 交给会话页切到那个成员的会话。 */
function TeamCard({ kind, row, v }) {
  const { vm, hooks } = useContext(FlowCtx);
  const press = usePress();
  useSource(vm.version);
  const reply = kind === 'reply';
  const open = vm.mem.fold.has(row.rowId);
  // 成员的答复经 Markdown 画出来（与会话流的正文同一套）；画不出来就照纯文本画，卡片不能因为画不出来就没了
  const html = useMemo(() => (reply && !v.empty ? safeMd(v.body) : ''), [reply, v.empty, v.body]);
  return (
    <div className={'fl-tcard ' + kind + (v.fold ? (open ? ' longfold open' : ' longfold') : '')} data-row={'r' + row.rowId}>
      <div className="fl-tchead">
        <Icon n={reply ? 'users' : 'send'} />
        <span className="fl-tcwho">{reply ? v.member : '→ ' + v.who}</span>
        {reply ? (
          <>
            <span className="fl-tcstate">答复了用户</span>
            <button type="button" className="fl-tcgo" title="切到这个成员的会话"
              onClick={() => call(hooks, 'teamGo', v.msid)}>查看完整过程<Icon n="arrowRight" /></button>
          </>
        ) : <span className={'fl-tcstate ' + v.state}>{v.word}</span>}
      </div>
      {html ? <Markdown text={v.body} /> : null}
      {!html && (reply || v.body.trim()) ? <div className="fl-tcbody">{reply && v.empty ? '（这一轮没有文字答复）' : v.body}</div> : null}
      {v.att ? <div className="fl-tcatt">{v.att}</div> : null}
      {(v.bad || []).map((b) => <div className="fl-tcbad" key={b.post}>{'「' + b.post + '」没送到：' + b.err}</div>)}
      {v.fold ? (
        <button type="button" className="fl-fold" data-fl-fold="1" onClick={(e) => { press(e); vm.flip('fold', row.rowId); }}>
          {open ? '收起 ▴' : '展开 ▾'}
        </button>
      ) : null}
    </div>
  );
}

/** 正文经 Markdown 画出来的 HTML：渲染器抛了、或者画出一片空白，给空串（调用方照纯文本画）。 */
function safeMd(body) {
  try {
    return String(renderMd(body) || '').trim();
  } catch (_) {
    return '';
  }
}

/** 手里没有回合可并的几行（快照从分割线或两卡开头）：按行序各成一截。 */
export const Loose = memo(function Loose({ unit }) {
  return (
    <section className="fl-loose" data-turn={unit.key}>
      {unit.rows.map((row) => <CardRow row={row} key={row.rowId} />)}
    </section>
  );
});

// 钩子是外面会话页的入口：它们抛错不许拖垮这一层，报到控制台就够
function call(hooks, name, ...args) {
  const fn = hooks && hooks[name];
  if (!fn) return;
  try { fn(...args); }
  catch (e) { console.error('[flow] 钩子出错', e); }
}
