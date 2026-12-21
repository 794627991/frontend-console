// 结论下方的附件卡片：照 ZCode 的 AssistantPreviewCards——圆角边框的一张卡，左边是类型图标的底板，
// 中间是文件名与类型文案，右边「打开」。整卡可点，点开走会话页交进来的 openDoc（用户文档标签）。
// 卡片候选怎么算在 cardrefs.js（纯函数）；这里只管画与存在性校验。
import { memo, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { guard } from '../../core/guard.js';
import { _UI } from '../base.js';
import { useUi } from '../useui.js';
import { FlowCtx, Icon } from './bits.js';
import { buildCards, changedFromRows, resolveVisibleCards, settledKnown, turnText } from './cardrefs.js';

const CARD_ICONS = {
  markdown: 'note',
  docx: 'file',
  xlsx: 'chart',
  pptx: 'layers',
  pdf: 'book',
  image: 'eye',
};

/** 问后端这份文件在不在：/api/doc/stat 回 {ok: true} 就是在。 */
function checkPath(path) {
  return fetch('/api/doc/stat?path=' + encodeURIComponent(path))
    .then((r) => r.json())
    .then((j) => !!(j && j.ok), () => false);
}

/** 整卡点开：交给会话页交进来的 openDoc；没有这个入口或它抛错都只记日志，不把界面带崩。 */
export function openCard(hooks, path) {
  const fn = hooks && hooks.openDoc;
  if (!fn) return;
  try { fn(path); }
  catch (e) { console.error('[flow] 打开附件出错', e); }
}

export const PreviewCards = memo(function PreviewCards({ unit }) {
  const { hooks, signal } = useContext(FlowCtx);
  const dir = useUi(_UI, 'hdrCwd') || '';
  const cards = useMemo(() => buildCards({
    text: turnText(unit.rows), cwd: dir, changed: changedFromRows(unit.rows, dir),
  }), [unit.rows, dir]);
  const g = useRef(null);
  if (!g.current) g.current = guard(signal);
  const [visible, setVisible] = useState(() => settledKnown(cards) || []);
  useEffect(() => {
    if (!cards.length) { setVisible([]); return; }
    const settled = settledKnown(cards);
    if (settled) { setVisible(settled); return; }
    const ticket = g.current.claim();
    resolveVisibleCards(cards, checkPath).then((v) => {
      if (g.current.live(ticket)) setVisible(v);
    }, () => { if (g.current.live(ticket)) setVisible([]); });
  }, [cards]);
  if (!visible.length) return null;
  return (
    <div className="fl-acards" data-fl-acards={unit.key}>
      {visible.map((c) => (
        <button type="button" key={c.id} className="fl-acard" data-fl-acard={encodeURIComponent(c.path)}
                title={c.path} onClick={() => openCard(hooks, c.path)}>
          <span className="fl-acard-ico"><Icon n={CARD_ICONS[c.kind] || 'file'} /></span>
          <span className="fl-acard-body">
            <span className="fl-acard-title">{c.title}</span>
            <span className="fl-acard-sub">{c.subtitle}</span>
          </span>
          <span className="fl-acard-open">打开</span>
        </button>
      ))}
    </div>
  );
});
