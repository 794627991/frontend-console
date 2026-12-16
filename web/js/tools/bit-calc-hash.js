// 程序员计算器 · 文件哈希面板的控制器：拖入 / 打开文件 → /api/hash_file → 全套哈希（点值复制）。
// 不碰界面结构；React 组件（bit-calc.jsx 的 HashPanel）订阅它、画状态。
import { showBanner } from '../core/util.js';
import { guard } from '../core/guard.js';

export const HASH_NAMES = [['md5', 'MD5'], ['sha1', 'SHA1'], ['sha256', 'SHA256'], ['sha512', 'SHA512'], ['crc32', 'CRC32']];

export const fmtSize = (n) => (n >= 1024 * 1024 * 1024 ? (n / 1024 / 1024 / 1024).toFixed(2) + ' GB'
  : n >= 1024 * 1024 ? (n / 1024 / 1024).toFixed(1) + ' MB' : n >= 1024 ? (n / 1024).toFixed(1) + ' KB' : n + ' B');

/** 建一个哈希面板控制器。signal 是宿主标签页的销毁信号：标签页关了之后回来的结果不写。
 *  opt.fetch 默认全局 fetch；opt.pick 是文件选择器（默认 pywebview.api.pick_any）；
 *  opt.copy 是复制（默认 navigator.clipboard.writeText）；opt.banner 默认 showBanner。
 *  返回 { get, subscribe, hashFile, pickFile, copyValue, setDrag }。 */
export function createHashPanel(signal, opt = {}) {
  const doFetch = opt.fetch || ((...a) => fetch(...a));
  const doPick = opt.pick || (() => pywebview.api.pick_any());
  const doCopy = opt.copy || ((t) => navigator.clipboard.writeText(t));
  const banner = opt.banner || showBanner;
  const req = guard(signal);
  let state = { file: '拖入文件到此处，或点「打开文件」', rows: null, drag: false };
  const subs = new Set();
  const get = () => state;
  const subscribe = (fn) => { subs.add(fn); return () => subs.delete(fn); };
  const emit = (patch) => {
    state = Object.assign({}, state, patch);
    for (const fn of Array.from(subs)) {
      try { fn(state); } catch (e) { console.error('[bitcalc] 哈希订阅者抛错', e); }
    }
  };

  async function hashFile(path) {
    if (!path) return;
    const my = req.claim();
    const name = String(path).split(/[\\/]/).pop();
    emit({ file: name + '（计算中…）', rows: null });
    try {
      const r = await doFetch('/api/hash_file', { method: 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path }) });
      const j = await r.json();
      if (!req.live(my)) return;
      if (!j.ok) { emit({ file: '计算失败：' + (j.err || '') }); return; }
      const rows = HASH_NAMES.map(([k, n]) => ({ name: n, value: j[k] }));
      emit({ file: `${path} （${fmtSize(j.size)}）`, rows });
    } catch (e) {
      if (!req.live(my)) return;
      emit({ file: '请求失败: ' + e });
    }
  }

  async function pickFile() {
    try {
      const p = await doPick();
      if (p) hashFile(p);
    } catch (e) { banner('文件选择器不可用: ' + e, 3000, true); }
  }

  function copyValue(value) {
    try { doCopy(value); banner('已复制 ' + value.slice(0, 16) + '…'); } catch (_) {}
  }

  const setDrag = (on) => { if (state.drag !== !!on) emit({ drag: !!on }); };

  return { get, subscribe, hashFile, pickFile, copyValue, setDrag };
}

/** 拖入视觉反馈的三个事件处理（dragover 防止浏览器打开文件并高亮，dragleave/drop 还原）。 */
export function dragHandlers(ctl) {
  return {
    onDragOver: (e) => { e.preventDefault(); e.stopPropagation(); ctl.setDrag(true); },
    onDragLeave: () => ctl.setDrag(false),
    onDrop: (e) => { e.preventDefault(); ctl.setDrag(false); },
  };
}
