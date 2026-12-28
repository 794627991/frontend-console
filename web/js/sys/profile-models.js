// ============================================================
// 设置页方案卡里的配置区（多方案并存，用户令）
// ------------------------------------------------------------
// 一个方案 = 一家供应商（BASE_URL、API Key）+ 它自己的模型表。展开一张方案卡就能改
// 网关、密钥、每个模型的窗口、视觉标记与默认模型；保存走 POST /api/claude/profiles/models
// （只动这个方案自己的记录；后端按模型表派生七个档位 env 键，激活着的一并同步 settings）。
// 「获取模型」按 BASE_URL + API Key 拉网关模型清单，新增行的模型名框可下拉直选。
// 改了对新起的会话生效——用着这个方案的会话下次发送时按新配置重启。
// 模型菜单、切换预检、上下文圆环用的窗口都读这份表。
//
// 本文件是控制器与纯函数（<profile-models-rules> 标记段原样保留，单测按标记切出直接跑）；
// 渲染层在 profile-models-panel.jsx（React），挂到 host 上，状态在每张表自己的仓库里。
// ============================================================

import { showBanner } from '../core/util.js';
import { _hgWinTag } from '../harness/base.js';
import { createStore } from '../core/store.js';
import { mountProfileModelsPanel } from './profile-models-panel.js';

// <profile-models-rules>
// 纯函数（不碰 DOM）。tests/js/profile-models.test.mjs 按标记切出这一段直接测行为
// （_hgWinTag 不在本段里，测试从 harness/base.js 的 <model-pick-rules> 段切出来一并注入）。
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

// rows：界面上一行一行读出来的 [{id, ctx, dflt, vision?, orig?}] → 提交给后端的 body。
// orig = 这一行的窗口在后端的原值（字符串），没有时按「用户填的就是要存的」走。
// vision = 这个模型能不能看图（用户拍板「先只记录/展示」，不驱动行为）。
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
    if (!first) first = id;
    if (r.dflt) picked = id;
    models.push({ id, ctx, vision: !!r.vision });
  });
  if (!err && !models.length) err = '至少留一个模型——这个方案的模型菜单里要能选到东西';
  // 没勾默认（或勾的那行被删了）：取第一个
  return { name, models, default_model: picked || first, err, focus };
}
// </profile-models-rules>

let _pmSeq = 0;

// 仓库里的行：{id, ctx(显示用，pmFmtWin 归过档), orig(后端原值字符串), dflt, vision}
function _pmSeedRows(p) {
  const rows = (p.models || []).map(m => ({ id: m.id, ctx: pmFmtWin(m.ctx), orig: _pmOrigStr(m.ctx),
                                           dflt: !!m.default, vision: !!m.vision }));
  if (!rows.length) rows.push({ id: '', ctx: '', orig: '', dflt: true, vision: false });
  return rows;
}

// host：方案卡下方那块展开区；p：/api/claude/profiles 里的一个方案 {name, models, default_model, base_url, token}
// onSaved()：保存成功后的回调（settings.js 重拉方案列表）；onDirty()：用户改了表单（收起时要问）
function mountProfileModels(host, p, onSaved, onDirty) {
  const seq = ++_pmSeq;
  if (host.__pmRoot) { try { host.__pmRoot.unmount(); } catch (_) {} host.__pmRoot = null; }
  host.innerHTML = '';
  const store = createStore({ seq, rows: _pmSeedRows(p), focus: null, saving: false,
                              base: p.base_url || '', key: p.token || '', showKey: false,
                              probe: { busy: false, list: [], msg: '' } });
  let focusN = 0;
  const focusRow = (idx) => store.set({ focus: { idx, n: ++focusN } });
  const dirty = () => { if (onDirty) onDirty(); };
  const setProbe = (patch) => store.set({ probe: Object.assign({}, store.get().probe, patch) });
  const ctl = {
    store,
    setBase: (v) => { store.set({ base: v }); setProbe({ msg: '' }); dirty(); },
    setKey: (v) => { store.set({ key: v }); setProbe({ msg: '' }); dirty(); },
    toggleEye: () => store.set({ showKey: !store.get().showKey }),
    setVis: (i, on) => {
      const rows = store.get().rows.slice();
      if (!rows[i]) return;
      rows[i] = Object.assign({}, rows[i], { vision: !!on });
      store.set({ rows });
      dirty();
    },
    probe: async () => {
      const s = store.get();
      const base = String(s.base || '').trim();
      const tok = String(s.key || '').trim();
      if (!base || !tok) { showBanner('获取模型需要 BASE_URL 和 API Key 都已填写', 3500, true); return; }
      if (s.probe.busy) return;
      setProbe({ busy: true, msg: '探测中——正在向网关拉取模型列表…' });
      try {
        const r = await fetch('/api/claude/models_probe', { method: 'POST',
          headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ base_url: base, token: tok }) });
        const j = await r.json();
        if (j.ok && (j.models || []).length) {
          // template 非空：这家不提供模型清单接口，后端给的是它固有的那几档——没验证密钥
          setProbe({ busy: false, list: j.models, msg: j.template
            ? '✓ 这家不提供模型清单接口——已给出它固有的 ' + j.models.length + ' 个模型，新增模型行可下拉选择；密钥是否有效以连接结果为准'
            : '✓ 获取到 ' + j.models.length + ' 个模型——新增模型行可下拉选择' });
        } else {
          setProbe({ busy: false, list: [], msg: '✗ 获取失败：' + (j.err || '网关未返回模型列表') });
        }
      } catch (e) { setProbe({ busy: false, list: [], msg: '✗ 获取失败：' + e }); }
    },
    add: () => {
      const rows = store.get().rows;
      const next = rows.concat([{ id: '', ctx: '', orig: '', dflt: false, vision: false }]);
      store.set({ rows: next });
      focusRow(next.length - 1);
      dirty();
    },
    edit: (i, field, value) => {
      const rows = store.get().rows.slice();
      if (!rows[i]) return;
      rows[i] = Object.assign({}, rows[i], { [field]: value });
      store.set({ rows });
      dirty();
    },
    setDflt: (i) => {
      const rows = store.get().rows.map((r, k) => Object.assign({}, r, { dflt: k === i }));
      store.set({ rows });
      dirty();
    },
    del: (i) => {
      const rows = store.get().rows.slice();
      if (!rows[i]) return;
      if (rows.length <= 1) {
        // 最后一行：清空而不是删掉——表里至少得看得见一行；原值一并抹掉（这一行已经不是原来那个模型了）
        rows[0] = { id: '', ctx: '', orig: '', dflt: rows[0].dflt, vision: false };
        store.set({ rows });
        focusRow(0);
      } else {
        const wasDflt = rows[i].dflt;
        rows.splice(i, 1);
        if (wasDflt && rows.length) {
          const nb = Math.min(i, rows.length - 1);
          rows[nb] = Object.assign({}, rows[nb], { dflt: true });
        }
        store.set({ rows });
      }
      dirty();
    },
    save: async () => {
      const cur = store.get();
      const body = pmCollect(p.name, store.get().rows);
      if (body.err) {
        showBanner(body.err, 5000, true);
        focusRow(body.focus);
        return;
      }
      if (cur.saving) return;
      store.set({ saving: true });
      const payload = { name: body.name, models: body.models, default_model: body.default_model,
                        base_url: String(cur.base || '').trim() };
      const tok = String(cur.key || '').trim();
      if (tok && tok !== String(p.token || '').trim()) payload.token = tok;
      try {
        const r = await fetch('/api/claude/profiles/models', { method: 'POST',
          headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
        const j = await r.json();
        if (!j.ok) { showBanner('配置没保存：' + (j.err || ''), 5000, true); store.set({ saving: false }); return; }
        if (j.warning) showBanner(j.warning, 8000, true);
        showBanner('「' + p.name + '」的模型表已保存——新起的会话按新设置生效', 4000);
        // 保存成功后清掉表里的内容并卸载根：设置页接着重渲方案列表，会把展开着的这一份原样插回来，
        // 空的才按新数据重挂。不清的话窗口框上记的原值还是保存前的数（刚改成 500K 保存，
        // 记的仍是 1000000）
        if (host.__pmRoot) { try { host.__pmRoot.unmount(); } catch (_) {} host.__pmRoot = null; }
        host.innerHTML = '';
        if (onSaved) onSaved();
      } catch (e) {
        showBanner('配置没保存：' + e, 5000, true);
        store.set({ saving: false });
      }
    },
  };
  host.__pmRoot = mountProfileModelsPanel(host, ctl);
  // 收起（box 清空 innerHTML）/ 换方案 / 改名 / 删方案时设置页会丢弃或清空这个盒而不经过这里：
  // 宿主一旦离开页面就卸载根，别让 React 根挂在 detached 节点上
  if (typeof MutationObserver === 'function' && host.isConnected === true) {
    const mo = new MutationObserver(() => {
      if (!host.isConnected || host.hidden) {
        try { mo.disconnect(); } catch (_) {}
        const r = host.__pmRoot;
        host.__pmRoot = null;
        if (r) { try { r.unmount(); } catch (_) {} }
      }
    });
    mo.observe(document.body, { childList: true, subtree: true });
    // 收起是 box.hidden=true + 清空 innerHTML（盒还连着页面）：也要把根卸掉，再展开按新数据重挂
    mo.observe(host, { attributes: true, attributeFilter: ['hidden'] });
  }
  // 不返回句柄：调用方只经 onSaved / onDirty 两个回调知情，要收起时看 box.dataset.dirty
}

export { mountProfileModels, pmCollect, pmFmtWin, pmParseWin };
