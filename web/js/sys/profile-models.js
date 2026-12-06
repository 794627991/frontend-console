// ============================================================
// 设置页方案卡里的模型表（多方案并存，2026-12-06 用户令）
// ------------------------------------------------------------
// 一个方案 = 一家供应商 + 它自己的模型表。这里改的是每个模型的窗口大小与是否识图，
// 可以添加模型、指定默认模型；保存走 POST /api/claude/profiles/models（只动这个方案
// 自己的记录）。改了对新起的会话生效——用着这个方案的会话下次发送时按新配置重启。
// 模型菜单、切换预检、上下文圆环用的窗口都读这份表。
// ============================================================

import { esc, showBanner } from '../core/util.js';
import { _hgWinTag } from '../harness/base.js';

// <profile-models-rules>
// 纯函数（不碰 DOM）。tests/js/profile-models.test.mjs 按标记切出这一段直接测行为
// （_hgWinTag 不在本段里，测试从 harness/base.js 的 <model-pick-rules> 段切出来一并注入）。
const PM_VISION = [['', '未设置'], ['yes', '是'], ['no', '否']];   // 列宽不到 100px，文案要短；说明在 title 与表下的提示里

// 窗口的写法：tokens 整数，或 1M / 256K / 500K 这类简写（M 按 1000×1000、K 按 1000，
// 与模型表模板里多数值同一种进位）
function pmParseWin(s) {
  s = String(s == null ? '' : s).trim().toLowerCase().replace(/_/g, '');
  if (!s) return 0;                      // 留空 = 未设置
  const m = s.match(/^(\d+(?:\.\d+)?)\s*([km]?)$/);
  if (!m) return -1;                     // 不认识的写法
  const n = parseFloat(m[1]);
  return Math.round(m[2] === 'm' ? n * 1000000 : m[2] === 'k' ? n * 1000 : n);
}

// 窗口上限 = Claude Code 认的窗口上限（十进制 1000000，也是它自己说的 1M），与后端
// model_table.CLI_WINDOW_MAX 同值：超过它的窗口 CLI 不按那个数运行，--agents 里的子代理
// 窗口超过它还会让会话起不来。后端保存时也会拒；这里先拦一道，让人在输入框就看到原因
const PM_WIN_MAX = 1000000;

// 窗口显示成人看的样子：与会话卡、模型菜单同一个函数（harness/base.js 的 _hgWinTag——先归到
// 常规档位：1000000 / 1024000 / 1048576 都写 1M，256000 / 262144 都写 256K）
function pmFmtWin(n) {
  return _hgWinTag(n);
}

// 窗口输入框里记的「后端给的原值」的字符串形式（'' = 没有原值：未设置，或新加的行）
function _pmOrigStr(ctx) {
  return ctx == null || ctx === '' ? '' : String(ctx);
}

// rows：界面上一行一行读出来的 [{id, ctx, vision, dflt, orig?}] → 提交给后端的 body。
// orig = 这一行的窗口在后端的原值（字符串），没有时按「用户填的就是要存的」走。
// 返回 {name, models, default_model, err, focus}：err 非空 = 不能提交（focus 指出是哪一行）。
function pmCollect(name, rows) {
  const models = [], seen = new Set();
  let first = '', picked = '', err = '', focus = -1;
  rows.forEach((r, i) => {
    if (err) return;
    const id = String(r.id || '').trim();
    if (!id) { err = '第 ' + (i + 1) + ' 行还没填模型名（不想要这一行就点右边的 ✕）'; focus = i; return; }
    if (seen.has(id.toLowerCase())) { err = '模型「' + id + '」列了两次'; focus = i; return; }
    seen.add(id.toLowerCase());
    // 输入框原样没动：沿用后端的原值。显示出来的 1M / 256K 是归过档的写法，照字面读回去
    // 得不到原来的数（1000000 会变成别的数）——没改过的窗口不该在保存时被改写
    const raw = String(r.ctx == null ? '' : r.ctx);
    const keep = r.orig != null && r.orig !== '' && raw === pmFmtWin(Number(r.orig));
    // 没动的行沿用后端原值。原值自己就超过上限的（老数据里有 1024000 / 1048576；后端现在
    // 给出来的都已压到上限）压到上限：它实际就是按上限运行的，原样提交后端也会拒
    const ctx = keep ? Math.min(Number(r.orig) || 0, PM_WIN_MAX) : pmParseWin(raw);
    if (ctx < 0) { err = '模型「' + id + '」的窗口写法不认识——填 tokens 整数，或 1M / 256K 这种'; focus = i; return; }
    if (ctx && ctx < 1000) { err = '模型「' + id + '」的窗口太小了（不到 1000 tokens）——单位是 tokens，可以写 1M / 256K'; focus = i; return; }
    if (ctx > PM_WIN_MAX) { err = '模型「' + id + '」的窗口不能超过 1M（1000000）——这是 Claude Code 认的窗口上限，再大它也不按那个数运行'; focus = i; return; }
    const vision = r.vision === 'yes' ? true : r.vision === 'no' ? false : null;
    if (!first) first = id;
    if (r.dflt) picked = id;
    models.push({ id, ctx, vision });
  });
  if (!err && !models.length) err = '至少留一个模型——这个方案的模型菜单里要能选到东西';
  // 没勾默认（或勾的那行被删了）：取第一个
  return { name, models, default_model: picked || first, err, focus };
}
// </profile-models-rules>

function _pmRowHtml(r, i, seq) {
  const v = r.vision === true ? 'yes' : r.vision === false ? 'no' : '';
  return `<div class="pm-row" data-pm-i="${i}">
    <input autocomplete="off" type="text" class="dd-input pm-id" data-pm-id value="${esc(r.id || '')}"
           placeholder="模型名（供应商给的 ID）" spellcheck="false">
    <input autocomplete="off" type="text" class="dd-input pm-ctx" data-pm-ctx data-orig="${esc(_pmOrigStr(r.ctx))}" value="${esc(pmFmtWin(r.ctx))}"
           placeholder="未设置" spellcheck="false" title="上下文窗口大小：tokens 整数，或 1M / 500K / 256K 这种（1M = 1000000，最大就是 1M）。留空 = 未设置（按保守值算，宁可早压缩）">
    <select class="dd-input pm-vision" data-pm-vision title="这个模型能不能读图。未设置 = 自动判定；拿不准就别动">
      ${PM_VISION.map(([val, txt]) => `<option value="${val}"${val === v ? ' selected' : ''}>${txt}</option>`).join('')}
    </select>
    <label class="pm-dflt" title="这个方案新建会话、没选模型时用它"><input type="radio" name="pm-dflt-${seq}" data-pm-dflt${r.dflt ? ' checked' : ''}><span>默认</span></label>
    <button class="btn ghost icon-btn" data-pm-del title="从模型表里移除这一行" style="flex-shrink:0;">✕</button>
  </div>`;
}

// orig = 窗口框里记的后端原值（data-orig）：没改过的行保存时沿用它
function _pmRead(host) {
  return [...host.querySelectorAll('[data-pm-i]')].map(row => {
    const ctxEl = row.querySelector('[data-pm-ctx]');
    return {
      id: row.querySelector('[data-pm-id]').value,
      ctx: ctxEl.value,
      orig: ctxEl.dataset.orig || '',
      vision: row.querySelector('[data-pm-vision]').value,
      dflt: row.querySelector('[data-pm-dflt]').checked,
    };
  });
}

let _pmSeq = 0;

// host：方案卡下方那块展开区；p：/api/claude/profiles 里的一个方案 {name, models, default_model}
// onSaved()：保存成功后的回调（settings.js 重拉方案列表）；onDirty()：用户改了表单（收起时要问）
function mountProfileModels(host, p, onSaved, onDirty) {
  const seq = ++_pmSeq;
  const rows = (p.models || []).map(m => ({ id: m.id, ctx: m.ctx, vision: m.vision, dflt: !!m.default }));
  if (!rows.length) rows.push({ id: '', ctx: '', vision: null, dflt: true });
  host.innerHTML = `<div class="pm-table" data-pm-host>
    <div class="pm-head"><span>模型</span><span>窗口（tokens）</span><span>识图</span><span>默认</span><span></span></div>
    <div data-pm-rows>${rows.map((r, i) => _pmRowHtml(r, i, seq)).join('')}</div>
    <div class="pm-acts">
      <button class="btn ghost" data-pm-add>＋ 添加模型</button>
      <button class="btn primary" data-pm-save>保存模型表</button>
      <span class="pm-tip">窗口留空 = 未设置（按保守值，宁可早压缩）；识图未设置 = 自动判定。保存后对新起的会话生效。</span>
    </div>
  </div>`;
  const table = host.querySelector('[data-pm-host]');
  const rowsEl = host.querySelector('[data-pm-rows]');
  const add = (r) => {
    const i = rowsEl.querySelectorAll('[data-pm-i]').length;
    rowsEl.insertAdjacentHTML('beforeend', _pmRowHtml(r || { id: '', ctx: '', vision: null, dflt: false }, i, seq));
    rowsEl.lastElementChild.querySelector('[data-pm-id]').focus();
  };
  host.querySelector('[data-pm-add]').onclick = () => { add(); if (onDirty) onDirty(); };
  host.querySelector('[data-pm-save]').onclick = async () => {
    const body = pmCollect(p.name, _pmRead(host));
    if (body.err) {
      showBanner(body.err, 5000, true);
      const row = host.querySelector('[data-pm-i="' + body.focus + '"]');
      if (row) (row.querySelector('[data-pm-id]') || row).focus();
      return;
    }
    try {
      const r = await fetch('/api/claude/profiles/models', { method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: body.name, models: body.models, default_model: body.default_model }) });
      const j = await r.json();
      if (!j.ok) { showBanner('模型表没保存：' + (j.err || ''), 5000, true); return; }
      if (j.warning) showBanner(j.warning, 8000, true);
      showBanner('「' + p.name + '」的模型表已保存——新起的会话按新设置生效', 4000);
      // 保存成功后清掉表里的内容：设置页接着重渲方案列表，会把展开着的这一份原样插回来，
      // 空的才按新数据重挂。不清的话窗口框上记的原值还是保存前的数（刚改成 500K 保存，
      // 记的仍是 1000000）
      host.innerHTML = '';
      if (onSaved) onSaved();
    } catch (e) { showBanner('模型表没保存：' + e, 5000, true); }
  };
  // 监听器挂在这次挂载新建的表上，不挂在 host 上（对抗审计 2026-12-06 FE-P2）：保存成功后
  // host.innerHTML 清空、设置页重渲方案列表时又拿**同一个 host** 重挂一次——挂在 host 上
  // 的话每保存一次就叠一套，点一下「删行」被处理多遍：先删掉的那行已经脱离文档，后面的
  // 监听器还照着它把「默认」勾给别的行，剩下的行里默认单选钮就空了
  table.addEventListener('click', (e) => {
    const del = e.target.closest('[data-pm-del]');
    if (!del) return;
    const row = del.closest('[data-pm-i]');
    const wasDflt = row.querySelector('[data-pm-dflt]').checked;
    const rowsNow = [...rowsEl.querySelectorAll('[data-pm-i]')];
    if (rowsNow.length <= 1) {
      // 最后一行：清空而不是删掉——表里至少得看得见一行
      row.querySelector('[data-pm-id]').value = '';
      row.querySelector('[data-pm-ctx]').value = '';
      delete row.querySelector('[data-pm-ctx]').dataset.orig;   // 这一行已经不是原来那个模型了
      row.querySelector('[data-pm-vision]').value = '';
      row.querySelector('[data-pm-id]').focus();
    } else {
      const idx = rowsNow.indexOf(row);
      row.remove();
      if (wasDflt) (rowsNow[idx + 1] || rowsNow[idx - 1]).querySelector('[data-pm-dflt]').checked = true;
      rowsNow.filter(x => x.isConnected).forEach((x, i) => { x.dataset.pmI = String(i); });
    }
    if (onDirty) onDirty();
  });
  table.addEventListener('input', () => { if (onDirty) onDirty(); });
  table.addEventListener('change', () => { if (onDirty) onDirty(); });
  // 不返回句柄：调用方只经 onSaved / onDirty 两个回调知情，要收起时看 box.dataset.dirty
}

export { mountProfileModels, pmCollect, pmFmtWin, pmParseWin };
