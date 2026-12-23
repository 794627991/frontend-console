// 结论下方的附件卡片：照 ZCode 的 AssistantPreviewCards——圆角边框的一张卡，左边是类型图标的底板，
// 中间是文件名与类型文案，右边「打开」。整卡可点，点开走会话页交进来的 openDoc（用户文档标签）。
// 卡片候选怎么算在 cardrefs.js（纯函数）；这里只管画与存在性校验。
import { memo, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { guard } from '../../core/guard.js';
import { _UI } from '../base.js';
import { useUi } from '../useui.js';
import { FlowCtx, Icon } from './bits.js';
import { buildCards, changedFromRows, resolveVisibleCards, settledCached, settledKnown, turnText } from './cardrefs.js';

const CARD_ICONS = {
  markdown: 'note',
  docx: 'file',
  xlsx: 'chart',
  pptx: 'layers',
  pdf: 'book',
  image: 'eye',
};

/** 问后端这份文件在不在、最后改于何时。/api/doc/stat 回的 JSON 里 ok 是布尔就是在 / 不在（文件不存在、网络路径与设备名
 *  被拒都回 ok:false）；在时另带 mtime（秒，浮点）。返回布尔或 {ok, mtime(毫秒)}——解析不了的回包按布尔或无效处理。
 *  网络错误、非 JSON 的响应（5xx 的错误页、后端重启那一会儿）算没问到——抛出去，
 *  调用方这一次按不在出卡，但不把它当「不在」记进缓存。 */
export function checkPath(path) {
  return fetch('/api/doc/stat?path=' + encodeURIComponent(path))
    .then((r) => r.json())
    .then((j) => {
      if (!j || typeof j.ok !== 'boolean') throw new Error('存在性查询没有给出结论');
      const mt = Number(j.mtime);
      if (j.ok && isFinite(mt) && mt > 0) return { ok: true, mtime: mt < 1e11 ? mt * 1000 : mt };
      return j.ok;
    });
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
  // 本回合改过的文件：写类工具行 + 后端从 CLI 结果里记下的变更集（turn_header.changedFiles）；
  // 脚本改的由 stat 的 mtime 落回合窗判定（门控见 cardrefs 的 turnGate / madeInTurn）
  const changed = useMemo(() => {
    const list = changedFromRows(unit.rows, dir);
    const seen = new Set(list.map((p) => p.toLowerCase()));
    const rec = unit.header && Array.isArray(unit.header.changedFiles) ? unit.header.changedFiles : [];
    for (const p of rec) {
      if (typeof p !== 'string' || !p.trim()) continue;
      const low = p.replace(/\\/g, '/').toLowerCase();
      if (seen.has(low)) continue;
      seen.add(low);
      list.push(p);
    }
    return list;
  }, [unit.rows, dir, unit.header]);
  const turn = useMemo(() => ({
    changed,
    win: (unit.startedAt && unit.endedAt) ? { from: unit.startedAt, to: unit.endedAt } : null,
  }), [changed, unit.startedAt, unit.endedAt]);
  const cards = useMemo(() => buildCards({
    text: turnText(unit.rows), cwd: dir, changed,
  }), [unit.rows, dir, changed]);
  const g = useRef(null);
  if (!g.current) g.current = guard(signal);
  // 初值：结论齐全（哪怕是过了时效的旧结论）就先画。回合被虚拟列表卸载再挂载时缓存多半已过期，
  // 不先画旧结论的话首帧是空的，下面的 effect 查完再回填会把滚动位置顶一下
  const [visible, setVisible] = useState(() => settledKnown(cards, undefined, turn) || settledCached(cards, turn) || []);
  useEffect(() => {
    if (!cards.length) { setVisible([]); return; }
    const settled = settledKnown(cards, undefined, turn);
    if (settled) { setVisible(settled); return; }
    const ticket = g.current.claim();
    // 旧结论过期、或还有没查过的：重查一遍再换成新的。查询失败的那几条这一次不出卡
    resolveVisibleCards(cards, checkPath, undefined, turn).then((v) => {
      if (g.current.live(ticket)) setVisible(v);
    }, () => { if (g.current.live(ticket)) setVisible([]); });
  }, [cards, turn]);
  if (!visible || !visible.length) return null;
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
