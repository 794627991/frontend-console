// 技能仓库（全屏独立页：发现/已安装/详情/离线包/汉化）。
// 数据源：后端 /api/skills/*（src/skills_repo.py，skills.sh 网页适配）。
// 交互约定：卡片渐进汉化（前 24 条批量元数据翻译）、中文搜索自动英译、
// 已安装区勾选导出离线包；详情页 markdown-it 渲染 + 中英切换。
import { ICO16 } from '../core/icons.js';
import { esc, showBanner } from '../core/util.js';
import { _hgWrap } from './state.js';
import { hgModal } from './modal.js';
import { guard } from '../core/guard.js';
import { timeout } from '../core/timers.js';

const SK = {
  root: null, view: 'home', tab: 'top', topic: '全部', q: '', qEn: '',
  rows: null, inst: null, sel: new Set(), updates: {},   // updates: skill->bool
  det: null, detZh: false, loading: false,
};

function _skEsc(s) {
  return esc(String(s == null ? '' : s));
}

function _skIcon(name, size) {
  // 彩色首字母色块（参考图同款；色相由名字 hash 决定，稳定不闪）
  let h = 0;
  for (const ch of String(name || '?')) h = (h * 31 + ch.charCodeAt(0)) % 360;
  const c = (String(name || '?').trim()[0] || '?').toUpperCase();
  return '<span class="sk-ico" style="background:hsl(' + h + ',55%,42%);'
    + 'width:' + (size || 34) + 'px;height:' + (size || 34) + 'px;font-size:'
    + Math.round((size || 34) * 0.5) + 'px">' + _skEsc(c) + '</span>';
}

function _skFetch(url, opts) {
  return fetch(url, opts).then(r => r.json()).catch(() => ({ ok: false, err: '网络请求失败' }));
}

// ==================== 开关与骨架 ====================

// 技能面板自己的销毁信号：开着时翻译才续跑（榜单描述是后端慢慢补的），关了就停——关了之后
// 接着翻没人看，只是白耗翻译额度；重开时 skLoadHome 重新起链，翻过的命中缓存。会话页的标签页
// 关掉时面板的根节点跟着离开页面，同样算关了
let _skAc = null;
function _skLive() { return !!(_skAc && !_skAc.signal.aborted && SK.root && SK.root.isConnected); }

function skRepoOpen() {
  if (!_hgWrap) { showBanner('请先进入 Claude 对话页', 2500, true); return; }
  // isConnected：关 Claude 页会连 root 一起摘走，重开后旧 root 成游离节点，
  // 必须重建（否则 classList 加了也永远不显示）
  if (!SK.root || !SK.root.isConnected) {
    SK.root = document.createElement('div');
    SK.root.className = 'sk-repo';
    SK.root.innerHTML =
      '<div class="sk-top">' +
        '<button class="sk-back" data-sk-back title="返回会话">←</button>' +
        '<div class="sk-title"><b>技能仓库</b><span id="skSub">发现 · 安装 · 管理 Claude 技能</span></div>' +
        '<span class="sk-status" id="skStatus"></span>' +
        '<select autocomplete="off" id="skSource" title="技能下载源：失败自动换下一源；源间内容不一致默认拒装" style="background:var(--bg-input);border:1px solid var(--border);color:var(--fg);border-radius:6px;padding:6px 8px;font-size:12px;max-width:150px;"></select>' +
        '<input autocomplete="off" class="sk-search" id="skSearch" placeholder="搜索技能（支持中文，自动英译）…">' +
        '<button class="sk-btn" data-sk-import title="导入离线包（离线安装）"><span style="vertical-align:-2.5px">' + ICO16.package + '</span> 导入离线包</button>' +
        '<input type="file" id="skFile" accept=".zip" style="display:none">' +
      '</div>' +
      '<div class="sk-body" id="skBody"></div>';
    _hgWrap.appendChild(SK.root);
    SK.root.addEventListener('click', _skOnClick);
    SK.root.addEventListener('change', _skOnChange);
    SK.root.addEventListener('keydown', _skOnKey);
  }
  if (_skAc) _skAc.abort();
  _skAc = new AbortController();
  SK.root.classList.add('show');
  skLoadStatus();
  _skInstZhRounds = 0;   // 每次打开面板重置——计数器只增不减会拦住二次打开的补译
  skLoadInstalled().then(() => { if (SK.view === 'home') skRenderHome(); skInstZhPatch(); });
  skLoadHome();
}

function skRepoClose() {
  if (_skAc) _skAc.abort();
  if (SK.root) SK.root.classList.remove('show');
}

function _skOnClick(e) {
  const t = e.target;
  const hit = s => t.closest(s);
  if (hit('[data-sk-back]')) { SK.view === 'detail' ? skShowHome() : skRepoClose(); return; }
  if (hit('[data-sk-import]')) { const f = SK.root.querySelector('#skFile'); f.value = ''; f.click(); return; }
  const tab = hit('[data-sk-tab]');
  if (tab) { SK.tab = tab.dataset.skTab; skLoadHome(); return; }
  const tp = hit('[data-sk-topic]');
  if (tp) { SK.topic = tp.dataset.skTopic; skRenderHome(); return; }
  const card = hit('[data-sk-key]');
  if (card && !hit('button,input,label')) { skOpenDetail(card.dataset.skKey); return; }
  const lcard = hit('[data-sk-local]');
  if (lcard && !hit('button,input,label')) { skOpenLocal(lcard.dataset.skLocal); return; }
  const ins = hit('[data-sk-install]');
  if (ins) { skInstall(ins.dataset.skInstall, ins); return; }
  const un = hit('[data-sk-uninstall]');
  if (un) { skUninstall(un.dataset.skUninstall); return; }
  const dis = hit('[data-sk-disable]');
  if (dis) { skDisable(dis.dataset.skDisable, dis.dataset.skOff === '1'); return; }
  if (hit('[data-sk-updates]')) { skCheckUpdates(); return; }
  if (hit('[data-sk-export]')) { skExport(); return; }
  if (hit('[data-sk-zh]')) { skDetailZh(); return; }
  if (hit('[data-sk-do-install]')) { skInstall(SK.det ? SK.det.key : '', hit('[data-sk-do-install]')); return; }
}

function _skOnChange(e) {
  const t = e.target;
  if (t.id === 'skSource') {
    // 源档位保存，即时生效（下轮拉取即按新档排序）
    _skFetch('/api/skills/source', { method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: t.value }) }).then(r => {
      showBanner(r.ok ? ('技能源已切换：' + t.value + '（即时生效）')
                      : ('保存失败：' + (r.err || '')), 3000, !r.ok);
    });
    return;
  }
  if (t.id === 'skFile' && t.files[0]) skPackInspect(t.files[0]);
  else if (t.classList.contains('sk-sel')) {
    // 已安装卡片勾选（导出离线包用）——只更新计数，不整页重渲（避免打断连续勾选）
    const n = t.dataset.skSel;
    if (t.checked) SK.sel.add(n); else SK.sel.delete(n);
    const b = SK.root.querySelector('[data-sk-export]');
    if (b) { b.disabled = !SK.sel.size; b.textContent = '导出离线包(' + SK.sel.size + ')'; }
  }
}

function _skOnKey(e) {
  if (e.target.id !== 'skSearch') return;
  if (e.key === 'Enter') {
    SK.q = e.target.value.trim();
    skLoadHome();
  }
}

// ==================== 数据加载 ====================

function skLoadStatus() {
  const el = SK.root.querySelector('#skStatus');
  _skFetch('/api/skills/status').then(r => {
    if (!r.ok) { el.innerHTML = '<i class="dot bad"></i>状态未知'; return; }
    // 三源可达性（官方 raw / jsDelivr 镜像 / GitHub API）——技能下载
    // 至少一源可用即可装；skills.sh 只影响发现/榜单（挂了自动切官方精选）
    const dl = [r.official, r.jsdelivr, r.gh_api].filter(Boolean).length;
    const dot = r.skills_sh ? (dl ? 'ok' : 'mid') : (dl ? 'mid' : 'bad');
    const parts = ['skills.sh:' + (r.skills_sh ? '通' : '挂'),
                   '下载源:' + dl + '/3'];
    el.innerHTML = '<i class="dot ' + dot + '"></i>' + parts.map(_skEsc).join(' · ') +
      ' · 汉化:' + _skEsc(r.light_model || '未配置');
  });
  skLoadSource();
}

// 源档位下拉（智能/官方优先/镜像优先）——独立于依赖安装的镜像档
function skLoadSource() {
  const sel = SK.root.querySelector('#skSource');
  if (!sel) return;
  sel.innerHTML = '<option value="">源…</option>';
  _skFetch('/api/skills/source').then(r => {
    if (!r.ok) return;
    sel.innerHTML = (r.options || []).map(o =>
      '<option value="' + _skEsc(o.id) + '"' +
      (o.id === r.mode ? ' selected' : '') + '>' + _skEsc(o.name) + '</option>').join('');
  });
}

// 哪一次榜单请求还作数：外网慢的时候连点标签，先发的后到不许盖掉后点的那个榜
const _skReq = guard();
function skLoadHome() {
  SK.loading = true;
  skRenderHome();
  _skZhRounds = 0;   // 新一批榜单——汉化续跑轮数重置
  const my = _skReq.claim();
  const ac = _skAc;                   // 这一批榜单属于这一次打开：面板关了就不再往下排
  const q = SK.q;
  const zh = /[一-鿿]/.test(q);
  const go = en => {
    if (!_skReq.live(my)) return;   // 中文词的英译还没回来就已换了请求：不再往下发
    _skFetch('/api/skills/registry?tab=' + encodeURIComponent(SK.tab) +
             '&q=' + encodeURIComponent(en || q)).then(r => {
      if (!_skReq.live(my)) return;
      SK.loading = false;
      SK.rows = r.ok ? r.rows : null;
      if (r.ok) {
        skZhPatch();
        // desc 后台补齐是异步串行（可达数十秒）——定时补跑汉化，
        // desc 陆续到位陆续翻（幂等：命中缓存的零消耗）
        timeout(skZhPatch, 6000, ac && ac.signal);
        timeout(skZhPatch, 15000, ac && ac.signal);
      }
      skRenderHome();
      if (r.ok && r.source && r.source !== 'skills.sh')
        showBanner('skills.sh 暂不可达，已切换官方精选兜底（anthropics/skills）',
                   5000);
      if (!r.ok) showBanner('榜单拉取失败：' + (r.err || ''), 3500, true);
    });
  };
  if (zh) {   // 中文搜索词→英译再过滤（失败降级原文过滤）
    _skFetch('/api/skills/translate', { method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind: 'search', q }) })
      .then(r => go(r.ok ? r.en : ''));
  } else go('');
}

// 渐进汉化：desc 由后端后台线程补齐（raw 逐个
// 串行 12-24s），registry 刚返回时大多还空——别只翻「desc 已在」的卡且
// 只跑一轮：那样永远只有缓存命中的 1 张中文。分批 8 条 + 有产出则 4s 后
// 自续下一批（desc 陆续补齐陆续翻，封顶 4 轮防长转）
let _skZhRounds = 0;
function skZhPatch() {
  if (SK.view !== 'home' || !_skLive()) return;
  const need = (SK.rows || [])
    .filter(r => r.desc && !r.zh_desc)
    .slice(0, 8)
    .map(r => ({ key: r.key, name: r.name, desc: r.desc }));
  if (!need.length) return;
  const ac = _skAc;
  _skZhRounds++;
  _skFetch('/api/skills/translate', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind: 'meta', items: need }) }).then(r => {
    if (!r.ok || !r.map) return;
    for (const row of SK.rows || []) {
      const m = r.map[row.key];
      if (m) { row.zh_name = m.zh_name; row.zh_desc = m.zh_desc; }
    }
    if (SK.view === 'home' && _skLive()) skRenderHome();
    // 还有饿着的卡（desc 刚补齐的）→ 续跑（封顶 4 轮）
    if ((SK.rows || []).some(x => x.desc && !x.zh_desc) && _skZhRounds < 4) {
      timeout(skZhPatch, 4000, ac && ac.signal);
    }
  }).catch(() => {});
}

function skLoadInstalled() {
  return _skFetch('/api/skills/installed').then(r => {
    SK.inst = r.ok ? r.skills : [];
    return SK.inst;
  });
}

// ==================== 首页渲染 ====================

const SK_TABS = [['top', '全部时间'], ['trending', '趋势 24h'], ['hot', '热门']];
const SK_TOPICS = ['全部', '开发工具', '内容创作', '数据分析', '效率提升', '其他'];

function skRenderHome() {
  if (SK.view !== 'home') return;
  const el = SK.root.querySelector('#skBody');
  const rows = (SK.rows || []).filter(r =>
    SK.topic === '全部' || (r.topic || '其他') === SK.topic);
  const inst = SK.inst || [];
  const instHtml = inst.length ? inst.map(skInstCard).join('')
    : '<div class="sk-empty">尚未安装任何技能——在下方 SkillHub 挑一个吧</div>';
  const grid = SK.loading
    ? '<div class="sk-empty">加载中…</div>'
    : (rows.length ? rows.map(skRowCard).join('')
      : '<div class="sk-empty">' + (SK.rows ? '没有匹配的技能' : '暂时拉不到技能列表（检查外网连通）') + '</div>');
  el.innerHTML =
    '<div class="sk-sec"><div class="sk-sec-h"><b>已安装 ' + inst.length + '</b>' +
      '<span class="sk-sec-ops"><button class="sk-btn sm" data-sk-updates>检查更新</button>' +
      '<button class="sk-btn sm" data-sk-export' + (SK.sel.size ? '' : ' disabled') + '>导出离线包(' + SK.sel.size + ')</button></span></div>' +
      '<div class="sk-grid inst">' + instHtml + '</div></div>' +
    '<div class="sk-sec"><div class="sk-sec-h"><b>SkillHub 发现</b></div>' +
      '<div class="sk-chips">' + SK_TABS.map(t =>
        '<button class="sk-chip' + (SK.tab === t[0] ? ' on' : '') + '" data-sk-tab="' + t[0] + '">' + t[1] + '</button>').join('') +
      '<span class="sk-chip-sep"></span>' + SK_TOPICS.map(t =>
        '<button class="sk-chip' + (SK.topic === t ? ' on' : '') + '" data-sk-topic="' + t + '">' + t + '</button>').join('') +
      '</div>' +
      '<div class="sk-grid">' + grid + '</div></div>';
}

function skRowCard(r) {
  // （用户拍板）：技能名不翻译——卡片标题恒显原名，中文名只在
  // 与原名不同（老缓存遗留）时才作副行，避免 zh_name==name 的重复行
  return '<div class="sk-card" data-sk-key="' + _skEsc(r.key) + '" title="' + _skEsc(r.desc || r.skill) + '">' +
    _skIcon(r.name) +
    '<div class="sk-card-m"><div class="sk-card-n"><b>' + _skEsc(r.name) + '</b>' +
    '</div>' +
    '<div class="sk-card-d">' + _skEsc(r.zh_desc || r.desc || r.source) + '</div>' +
    '<div class="sk-card-f"><span>' + _skEsc(r.source) + '</span><span><span style="vertical-align:-2.5px">' + ICO16.download + '</span> ' + _skEsc(r.installs || '-') + '</span></div></div>' +
    '<button class="sk-btn sm pri" data-sk-install="' + _skEsc(r.key) + '">安装</button></div>';
}

function skInstCard(s) {
  const upd = SK.updates[s.name];
  // 反馈5：已安装卡可点开本地详情（勾选框/按钮外区域）
  return '<div class="sk-card' + (s.disabled ? ' off' : '') + '"' +
    (s.source === 'user' ? ' data-sk-local="' + _skEsc(s.name) + '" style="cursor:pointer"' : '') + '>' +
    '<input type="checkbox" class="sk-sel" data-sk-sel="' + _skEsc(s.name) + '"' +
    (SK.sel.has(s.name) ? ' checked' : '') + ' title="勾选导出离线包">' +
    _skIcon(s.name) +
    '<div class="sk-card-m"><div class="sk-card-n"><b>' + _skEsc(s.name) + '</b>' +
    (s.disabled ? '<u class="sk-offtag">已禁用</u>' : '') +
    (upd === true ? '<u class="sk-updtag">可更新</u>' : '') +
    // 验证级别如实展示——单源不可当「已验安全」
    (s.integrity === 'single-source' ? '<u class="sk-srctag" title="只有一个下载源可达，源间一致性未经验证">单源未验证</u>' : '') +
    (s.integrity === 'user-override' ? '<u class="sk-srctag" title="源间内容不一致，由用户确认后强制安装">强制覆盖</u>' : '') +
    (s.source !== 'user' ? '<u class="sk-srctag">' + _skEsc(s.source) + '</u>' : '') + '</div>' +
    '<div class="sk-card-d">' + _skEsc(s.zh_desc || s.desc || '') + '</div>' +
    (upd === false && s.origin ? '<div class="sk-card-f"><span>已是最新</span></div>' : '') + '</div>' +
    '<span class="sk-ops">' +
    (s.source === 'user'
      ? '<button class="sk-btn sm" data-sk-disable="' + _skEsc(s.name) + '" data-sk-off="' + (s.disabled ? '0' : '1') + '">' + (s.disabled ? '启用' : '禁用') + '</button>' +
        '<button class="sk-btn sm danger" data-sk-uninstall="' + _skEsc(s.name) + '">卸载</button>'
      : '<span class="sk-ro">' + _skEsc(s.source) + ' 级只读</span>') +
    '</span></div>';
}

// ==================== 已安装操作 ====================

function _skRefreshInst() {
  return skLoadInstalled().then(() => {
    if (SK.view === 'home') skRenderHome();
    skInstZhPatch();   // 重建后新装技能描述回补汉化
  });
}

// 已安装卡描述渐进修译（key=local:<name>，缓存命名空间独立；
// 命中走 installed() 附带的 zh_desc，未命中的批量 8 条补译一轮）
let _skInstZhRun = false, _skInstZhRounds = 0;
function skInstZhPatch() {
  if (_skInstZhRun || SK.view !== 'home' || !_skLive()) return;
  const need = (SK.inst || []).filter(s => s.desc && !s.zh_desc)
    .slice(0, 8).map(s => ({ key: 'local:' + s.name, name: s.name, desc: s.desc }));
  if (!need.length) return;
  if (_skInstZhRounds >= 4) return;   // 封顶防空翻译投毒后无限循环
  _skInstZhRun = true;   // 这一批在途：它回来之前再进来的不叠着发，等它回来接着排
  _skInstZhRounds++;
  _skFetch('/api/skills/translate', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind: 'meta', items: need }) }).then(r => {
      _skInstZhRun = false;
      if (!r.ok || !r.map) return;
      for (const row of SK.inst || []) {
        const m = r.map['local:' + row.name];
        if (m && m.zh_desc) row.zh_desc = m.zh_desc;
      }
      if (SK.view === 'home' && _skLive()) skRenderHome();
      // 续跑认「排的时候」的信号，不认这一批发出去时那一把：面板关了马上又开，这一批回来时
      // 旧信号已经作废、新的一把活着——照旧信号排的话这次续跑不生效，链就断在这里
      if ((SK.inst || []).some(x => x.desc && !x.zh_desc)) timeout(skInstZhPatch, 4000, _skAc && _skAc.signal);
    }).catch(() => { _skInstZhRun = false; });
}

function skInstall(key, btn, confirmIntegrity) {
  const parts = String(key).split('/');
  if (parts.length !== 3) return;
  if (btn) { btn.disabled = true; btn.textContent = '安装中…'; }
  _skFetch('/api/skills/install', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ owner: parts[0], repo: parts[1], skill: parts[2],
                           confirm_integrity: !!confirmIntegrity }) })
    .then(r => {
      if (btn) { btn.disabled = false; btn.textContent = '安装'; }
      if (!r.ok && r.integrity_conflict) {
        // （安全核心）：多源内容不一致 = 疑似篡改或镜像缓存延迟——
        // 默认拒装；展示两源哈希，用户自行判断后可强制
        const hs = Object.entries(r.hashes || {})
          .map(([k, v]) => _skEsc(k + '：' + v)).join('<br>') || '（无哈希）';
        hgModal('安全拦截 · 多源内容不一致',
          '<div class="hg-modal-body">该技能从多个下载源拉到的内容<b>不一致</b>' +
          '（可能是镜像缓存延迟，也可能是上游被篡改）。安装的技能会作为 ' +
          'Claude 的指令与脚本执行，请确认来源可信后再强制安装。<br><br>' +
          '<code style="font-size:11px;word-break:break-all;user-select:text">' +
          hs + '</code></div>',
          [{ label: '取消', value: false },
           { label: '仍要安装', primary: true, value: true }])
          .then(yes => { if (yes) skInstall(key, btn, true); });
        return;
      }
      if (!r.ok) { showBanner('安装失败：' + (r.err || ''), 4000, true); return; }
      showBanner((r.conflict ? '已覆盖重装：' : '安装成功：') + parts[2] +
        (r.integrity === 'user-override' ? '（你确认了不一致内容，风险自担）' : '') +
        (r.partial ? '（辅助文件部分缺失——SKILL.md 主体已装）' : ''), 4500);
      SK.updates[parts[2]] = false;
      _skRefreshInst();
      if (SK.view === 'detail' && SK.det && SK.det.key === key) skOpenDetail(key);
    });
}

async function skUninstall(name) {
  // 破坏性操作走 hgModal（项目惯例；WebView2 下原生 confirm 行为未经验证）
  const ok = await hgModal('卸载技能',
    '<div class="hg-modal-body">卸载「' + _skEsc(name) + '」？其技能目录将被删除。</div>',
    [{ label: '取消', value: false }, { label: '卸载', primary: true, value: true }]);
  if (!ok) return;
  _skFetch('/api/skills/uninstall', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ skill: name }) }).then(r => {
    if (!r.ok) { showBanner('卸载失败：' + (r.err || ''), 3500, true); return; }
    SK.sel.delete(name);
    showBanner('已卸载：' + name, 3000);
    // 本地详情页卸载后停在该视图=继续展示已删技能，
    // 卸载按钮再点必报错——回到列表
    if (SK.view === 'detail' && SK.det && SK.det.local && SK.det.name === name) skShowHome();
    _skRefreshInst();
  });
}

function skDisable(name, off) {
  _skFetch('/api/skills/disable', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ skill: name, off }) }).then(r => {
    if (!r.ok) { showBanner('操作失败：' + (r.err || ''), 3500, true); return; }
    showBanner(off ? '已禁用（新会话不再加载）' : '已启用', 3000);
    _skRefreshInst();
  });
}

function skCheckUpdates() {
  showBanner('正在检查更新（逐个比对上游）…', 2500);
  _skFetch('/api/skills/check_updates', { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: '{}' }).then(r => {
    if (!r.ok) return;
    SK.updates = {};
    let n = 0, unver = 0;
    const warns = [];
    for (const u of r.updates || []) {
      SK.updates[u.skill] = u.has_update;
      if (u.has_update) n++;
      // 单源 → 无法判定（不推荐重装）；源间不一致 →
      // 如实透出警告。原来这两个 err 全被丢弃，用户永远看不到。
      if (u.unverified) unver++;
      if (u.err) warns.push(u.skill + '：' + u.err);
    }
    let msg;
    if (n) msg = '有 ' + n + ' 个技能可更新（卡片已标出，点发现页重装即升）';
    else if (unver) msg = '有 ' + unver + ' 个技能仅有单一源可达，无法判定是否真有更新';
    else msg = '全部已是最新';
    if (warns.length) msg += '；' + warns.slice(0, 2).join('；');
    showBanner(msg, warns.length ? 6000 : 4000, !!warns.length);
    _skRefreshInst();
  });
}

function skExport() {
  const names = [...SK.sel];
  if (!names.length) { showBanner('先勾选要导出的技能', 2500, true); return; }
  _skFetch('/api/skills/pack/export', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ names }) }).then(r => {
    if (!r.ok) { showBanner('导出失败：' + (r.err || ''), 4000, true); return; }
    showBanner('离线包已生成：' + r.path, 8000);
  });
}

// ==================== 离线包导入 ====================

function skPackInspect(file) {
  const fd = new FormData();
  fd.append('file', file);
  showBanner('解析离线包…', 2000);
  fetch('/api/skills/pack/inspect', { method: 'POST', body: fd })
    .then(r => r.json()).then(r => {
      if (!r.ok) { showBanner('导入失败：' + (r.err || ''), 4000, true); return; }
      _skPackModal(r.token, r.skills);
    });
}

function _skPackModal(token, skills) {
  const anyConflict = skills.some(s => s.conflict);
  // 复用 hg-modal 类体系（.modal-box 无 CSS 规则）；关闭即 remove（防反复导入 DOM 堆积）
  const m = document.createElement('div');
  m.className = 'hg-modal-ov';
  m.innerHTML =
    '<div class="hg-modal sk-pack-box"><div class="hg-modal-title">离线包导入预览</div>' +
    '<div class="sk-pack-list">' + skills.map(s =>
      '<label><input type="checkbox" checked value="' + _skEsc(s.name) + '"> ' +
      _skEsc(s.name) + (s.conflict ? ' <u class="sk-updtag">已装·将覆盖</u>' : '') + '</label>'
    ).join('') + '</div>' +
    (anyConflict ? '<div class="sk-pack-tip">勾选「覆盖已装」才会替换同名技能，否则跳过</div>' : '') +
    '<label class="sk-pack-ow"><input type="checkbox" data-sk-ow' + (anyConflict ? '' : ' disabled') + '> 覆盖已装技能</label>' +
    '<div class="hg-modal-acts"><button class="sk-btn" data-sk-pack-cancel>取消</button>' +
    '<button class="sk-btn pri" data-sk-pack-go>安装所选</button></div></div>';
  _hgWrap.appendChild(m);
  m.querySelector('[data-sk-pack-cancel]').onclick = () => m.remove();
  m.addEventListener('click', e => { if (e.target === m) m.remove(); });
  m.querySelector('[data-sk-pack-go]').onclick = () => {
    const names = [...m.querySelectorAll('.sk-pack-list input:checked')].map(i => i.value);
    if (!names.length) { showBanner('未选择技能', 2500, true); return; }
    m.querySelector('[data-sk-pack-go]').disabled = true;
    _skFetch('/api/skills/pack/apply', { method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token, names, overwrite: m.querySelector('[data-sk-ow]').checked }) })
      .then(r => {
        m.remove();
        if (!r.ok) { showBanner('导入失败：' + (r.err || ''), 4000, true); return; }
        const bad = (r.failed || []).map(f => f.name).join('、');
        showBanner('导入完成：装 ' + (r.installed || []).length + ' 个' +
          ((r.skipped || []).length ? '，跳过 ' + r.skipped.length + ' 个（已装未勾覆盖）' : '') +
          (bad ? '，失败：' + bad : ''), 6000);
        _skRefreshInst();
      });
  };
}

// ==================== 详情页 ====================

// 哪一篇详情还作数：连点两个技能、或者等详情的这会儿回了首页——先发的那趟回来不许动界面
const _skDetReq = guard();
function skOpenDetail(key) {
  const parts = String(key).split('/');
  if (parts.length !== 3) return;
  SK.det = null; SK.detZh = false; SK.view = 'detail';
  const el = SK.root.querySelector('#skBody');
  SK.homeScroll = el.scrollTop;   // 返回时恢复列表位置（innerHTML 重建归零）
  el.innerHTML = '<div class="sk-empty">加载详情…</div>';
  SK.root.querySelector('#skSearch').blur();
  const my = _skDetReq.claim();
  _skFetch('/api/skills/detail?owner=' + encodeURIComponent(parts[0]) +
    '&repo=' + encodeURIComponent(parts[1]) + '&skill=' + encodeURIComponent(parts[2]))
    .then(r => {
      if (!_skDetReq.live(my)) return;
      if (!r.ok) { el.innerHTML = '<div class="sk-empty">详情拉取失败</div>'; return; }
      SK.det = r.detail;
      skRenderDetail();
      // （用户拍板「未翻译的就后台翻译」）：进详情即静默译正文，
      // 译好再重渲（期间照常显示原文，不阻塞阅读、不弹错误）
      if (!SK.det.body_zh) skBodyZhAuto();
    });
}

function skShowHome() {
  _skDetReq.revoke();   // 回了首页：在途的详情回来不许动界面
  SK.view = 'home';
  skRenderHome();
  const el = SK.root.querySelector('#skBody');
  if (el) el.scrollTop = SK.homeScroll || 0;   // 回到点进前的位置
  skInstZhPatch();   // 详情页安装后返回首页，新装描述回补汉化
}

let _skMd = null;   // markdown-it 实例复用；html:false 显式锁死（skills.sh 内容是第三方可发布内容）

function _skRenderMd(src) {
  try {
    if (!window.markdownit) return '<pre>' + _skEsc(src) + '</pre>';
    if (!_skMd) _skMd = window.markdownit({ breaks: true, html: false });
    return _skMd.render(src);
  } catch (e) { return '<pre>' + _skEsc(src) + '</pre>'; }
}

function skRenderDetail() {
  const d = SK.det;
  if (!d || SK.view !== 'detail') return;
  const el = SK.root.querySelector('#skBody');
  const mdSrc = (SK.detZh && d.body_zh) ? d.body_zh : (d.md || '');
  const bodyHtml = _skRenderMd(mdSrc);
  const gloss = d.glossary && Object.keys(d.glossary).length
    ? '<div class="sk-gloss"><b>术语对照</b>' + Object.entries(d.glossary).slice(0, 12)
        .map(kv => '<span>' + _skEsc(kv[0]) + ' → ' + _skEsc(kv[1]) + '</span>').join('') + '</div>'
    : '';
  // 周安装趋势（反馈3）：8 周迷你条形图
  const wk = Array.isArray(d.weekly) ? d.weekly : [];
  const trend = wk.length
    ? '<div class="sk-trend"><b>周安装趋势</b><span class="sk-trend-bars">' +
      wk.map(v => {
        const mx = Math.max.apply(null, wk) || 1;
        return '<i style="height:' + Math.max(8, Math.round(v / mx * 40)) + 'px" title="' + v.toLocaleString() + '"></i>';
      }).join('') + '</span>' +
      '<span class="sk-trend-num">近周 ' + wk[wk.length - 1].toLocaleString() + ' · 峰值 ' + Math.max.apply(null, wk).toLocaleString() + '</span></div>'
    : '';
  const isLocal = !!d.local;
  el.innerHTML =
    '<div class="sk-sec sk-det-h">' +
      _skIcon(d.name, 40) +
      '<div class="sk-card-m"><div class="sk-card-n"><b>' + _skEsc(d.name) + '</b>' +
        (d.disabled ? '<u class="sk-offtag">已禁用</u>' : '') + '</div>' +
        '<div class="sk-card-d">' + _skEsc(d.zh_desc || d.desc || '') + '</div>' +
        '<div class="sk-card-f"><span>' + (isLocal
          ? _skEsc('本地 · ' + (d.dir || '').split('\\').slice(-1)[0])
          : _skEsc(d.owner + '/' + d.repo)) + '</span>' +
        (isLocal ? '' : '<span><span style="vertical-align:-2.5px">' + ICO16.download + '</span> ' + _skEsc(d.installs || '-') + '</span>') + '</div></div>' +
      (trend ? trend : '') +
      '<span class="sk-ops">' +
        (isLocal
          ? '<button class="sk-btn sm" data-sk-zh>' + (SK.detZh ? '看英文' : (d.body_zh ? '看中文' : '翻译正文')) + '</button>' +
            '<button class="sk-btn sm danger" data-sk-uninstall="' + _skEsc(d.name) + '">卸载</button>'
          : '<button class="sk-btn sm" data-sk-zh>' + (SK.detZh ? '看英文' : (d.body_zh ? '看中文' : '翻译正文')) + '</button>' +
            '<button class="sk-btn sm pri" data-sk-do-install>' + (d.desc || d.zh_desc ? '重装' : '安装') + '</button>') +
      '</span>' +
    '</div>' +
    (gloss || (SK.detZh && d.body_zh) ? '<div class="sk-review"><b>安装前校阅（' + (SK.detZh ? '中文译文' : '') + '）</b>' + gloss + '</div>' : '') +
    '<div class="sk-md">' + bodyHtml + '</div>';
  if (SK.detZh && !d.body_zh) skDetailZh();   // 点了「翻译正文」后自动渲染译文
}

// 本地已安装技能详情（反馈5「已安装技能点不开」）：读本地 SKILL.md
function skOpenLocal(name) {
  SK.det = null; SK.detZh = false; SK.view = 'detail';
  const el = SK.root.querySelector('#skBody');
  SK.homeScroll = el.scrollTop;   // 同上
  el.innerHTML = '<div class="sk-empty">读取本地技能…</div>';
  const my = _skDetReq.claim();
  _skFetch('/api/skills/local_detail?name=' + encodeURIComponent(name)).then(r => {
    if (!_skDetReq.live(my)) return;
    if (!r.ok) { el.innerHTML = '<div class="sk-empty">' + _skEsc(r.err || '读取失败') + '</div>'; return; }
    SK.det = { key: 'local:' + name, name: r.name, md: r.md, desc: r.desc,
               disabled: r.disabled, dir: r.dir, local: true };
    skRenderDetail();
    if (!SK.det.body_zh) skBodyZhAuto();   // 本地技能同样后台译正文
  });
}

// 后台正文翻译——不占按钮、不弹提示；失败静默（用户仍可手动点
// 「翻译正文」重试）。译完只在还停在同一篇详情时重渲，避免串稿。
function skBodyZhAuto() {
  const d = SK.det;
  if (!d || d._zhAsking) return;
  d._zhAsking = true;
  const ask = d.local ? { kind: 'body', local: d.name }
    : (() => { const parts = d.key.split('/');
        return { kind: 'body', owner: parts[0], repo: parts[1], skill: parts[2] }; })();
  _skFetch('/api/skills/translate', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(ask) })
    .then(r => {
      d._zhAsking = false;
      if (!r.ok || !r.body_zh) return;
      d.body_zh = r.body_zh;
      if (SK.det === d && SK.view === 'detail') {
        SK.detZh = true;      // 后台译好即切中文态，按钮变「看英文」
        skRenderDetail();
      }
    })
    .catch(() => { d._zhAsking = false; });
}

function skDetailZh() {
  const d = SK.det;
  if (!d) return;
  if (SK.detZh) { SK.detZh = false; skRenderDetail(); return; }
  if (d.body_zh) { SK.detZh = true; skRenderDetail(); return; }
  const btn = SK.root.querySelector('[data-sk-zh]');
  if (btn) { btn.disabled = true; btn.textContent = '翻译中…'; }
  const ask = d.local ? { kind: 'body', local: d.name }
    : (() => { const parts = d.key.split('/');
        return { kind: 'body', owner: parts[0], repo: parts[1], skill: parts[2] }; })();
  _skFetch('/api/skills/translate', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(ask) })
    .then(r => {
      if (btn) { btn.disabled = false; btn.textContent = '翻译正文'; }
      if (!r.ok) { showBanner('翻译失败：' + (r.err || ''), 4000, true); return; }
      d.body_zh = r.body_zh;
      SK.detZh = true;
      skRenderDetail();
    });
}

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { skRepoOpen };
