// 程序员计算器 · 文件哈希面板：拖入 / 打开 → /api/hash_file → 全套哈希（点值复制）。
// 计算器的装配函数本来就长，这一块单独成模块、自己管自己；顶层不碰界面。
import { esc, showBanner } from '../core/util.js';
import { guard } from '../core/guard.js';

const HASH_NAMES = [['md5','MD5'],['sha1','SHA1'],['sha256','SHA256'],['sha512','SHA512'],['crc32','CRC32']];
const _hashFmtSize = (n) => n >= 1024*1024*1024 ? (n/1024/1024/1024).toFixed(2)+' GB'
  : n >= 1024*1024 ? (n/1024/1024).toFixed(1)+' MB' : n >= 1024 ? (n/1024).toFixed(1)+' KB' : n + ' B';

/**
 * 建哈希面板，返回 hashFile(path)——拖进来的、打开选中的文件都交给它算。
 * signal 是宿主标签页的销毁信号：标签页关了之后回来的结果不写。
 */
export function buildHashPanel(wrap, signal) {
  const hashBox = wrap.querySelector('[data-bc-hash]');
  const hashFileEl = wrap.querySelector('[data-bc-hash-file]');
  const hashRowsEl = wrap.querySelector('[data-bc-hash-rows]');
  const hashResultEl = wrap.querySelector('[data-bc-hash-result]');
  // 哪一次哈希还作数：连着拖两个文件时先发的后到，不许盖掉后拖的那个；标签页关了之后回来的不写
  const req = guard(signal);
  async function hashFile(path) {
    if (!path) return;
    const my = req.claim();
    hashFileEl.textContent = path.split(/[\\/]/).pop() + '（计算中…）';
    hashResultEl.style.display = 'none';
    try {
      const r = await fetch('/api/hash_file', {method:'POST',
        headers:{'Content-Type':'application/json'}, body: JSON.stringify({path})});
      const j = await r.json();
      if (!req.live(my)) return;
      if (!j.ok) { hashFileEl.textContent = '计算失败：' + (j.err || ''); return; }
      hashFileEl.textContent = `${path} （${_hashFmtSize(j.size)}）`;
      hashRowsEl.innerHTML = HASH_NAMES.map(([k, n]) =>
        `<div style="display:flex;gap:8px;align-items:baseline;">
           <span style="color:var(--muted);width:56px;flex-shrink:0;">${n}</span>
           <span data-bc-hash-v="${esc(j[k])}" style="word-break:break-all;cursor:pointer;" title="点击复制">${esc(j[k])}</span>
         </div>`).join('');
      hashResultEl.style.display = '';
      hashRowsEl.querySelectorAll('[data-bc-hash-v]').forEach(el => {
        el.onclick = () => {
          try { navigator.clipboard.writeText(el.dataset.bcHashV); showBanner('已复制 ' + el.textContent.slice(0, 16) + '…'); } catch(_){}
        };
      });
    } catch(e) {
      if (!req.live(my)) return;
      hashFileEl.textContent = '请求失败: ' + e;
    }
  }
  wrap.querySelector('[data-bc-hash-pick]').onclick = async () => {
    try {
      const p = await pywebview.api.pick_any();
      if (p) hashFile(p);
    } catch(e) { showBanner('文件选择器不可用: ' + e, 3000, true); }
  };
  // 拖入视觉反馈：dragover 高亮边框。真实路径处理不在这里——WebView2 拖文件
  // File.path 恒空（安全模型），pywebview 原生全局 drop_handler 独立于 JS 事件
  // 流（stopPropagation 阻不断），它拿 pywebviewFullPath 转 openDroppedFile，
  // 计算器 tab 激活时分发回 hashFile（editor.js 分发头）。
  hashBox.addEventListener('dragover', e => { e.preventDefault(); e.stopPropagation(); hashBox.style.borderColor = 'var(--accent)'; });
  hashBox.addEventListener('dragleave', () => { hashBox.style.borderColor = 'var(--border)'; });
  hashBox.addEventListener('drop', e => { e.preventDefault(); hashBox.style.borderColor = 'var(--border)'; });
  return hashFile;
}
