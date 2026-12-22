// 技能仓库（全屏独立页：发现/已安装/详情/离线包/汉化）。
// 数据源：后端 /api/skills/*（src/skills_repo.py，skills.sh 网页适配）。
// 交互约定：卡片渐进汉化（前 24 条批量元数据翻译）、中文搜索自动英译、
// 已安装区勾选导出离线包；详情页 markdown-it 渲染 + 中英切换。
// 界面画法：skills/ 下的 React 组件订阅 SK_UI 重画，这里只管数据与动作，组件的事件
// 经 _skOn 入口表回到本模块；hgModal 的弹窗与 _skRenderMd 是仅剩的两处 HTML 出口。
import { createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { esc, showBanner } from '../core/util.js';
import { nodes } from './domrefs.js';
import { hgModal } from './modal.js';
import { guard } from '../core/guard.js';
import { timeout } from '../core/timers.js';
import { SK_UI } from './skills/store.js';
import { statusView } from './skills/model.js';
import { SkRepo } from './skills/root.js';

// 真身与纯过程量：rows/inst/updates/det 被各条异步链就地改（翻译回来补 zh_desc / body_zh），
// 快照经 skRenderHome / skRenderDetail 换引用进 SK_UI 组件才重画；q 只进请求参数。界面要盯的
// 字段都在 skills/store.js 的 SK_UI 上。
const SK = {
  root: null, q: '',
  rows: null, inst: null, updates: {},   // updates: skill->bool
  det: null, homeScroll: 0, _zhAsking: false,   // _zhAsking: 后台正文翻译在途（换详情时复位）
};

function _skEsc(s) {
  return esc(String(s == null ? '' : s));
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

// 面板外壳与 React 根：外壳是普通节点（挂 nodes.wrap，.sk-repo 的 show 类管显示），内容由
// skills/ 下的组件画。关面板只收起、根不卸（面板会反复开）；外壳被摘走重建时旧根连着
// 游离节点，先卸再挂新的。
let _skRootR = null;
function _skMount() {
  if (_skRootR) { _skRootR.unmount(); _skRootR = null; }
  SK.root = document.createElement('div');
  SK.root.className = 'sk-repo';
  nodes.wrap.appendChild(SK.root);
  _skRootR = createRoot(SK.root);
  // flushSync 同步挂：面板骨架随 .show 那一拍一起出来，不走调度排队（同 page/host.js 的理由）
  flushSync(() => _skRootR.render(createElement(SkRepo, { store: SK_UI, on: _skOn })));
}

function skRepoOpen() {
  if (!nodes.wrap) { showBanner('请先进入 Claude 对话页', 2500, true); return; }
  // isConnected：关 Claude 页会连 root 一起摘走，重开后旧 root 成游离节点，
  // 必须重建（否则 classList 加了也永远不显示）
  if (!SK.root || !SK.root.isConnected) _skMount();
  if (_skAc) _skAc.abort();
  _skAc = new AbortController();
  SK.root.classList.add('show');
  skLoadStatus();
  _skInstZhRounds = 0;   // 每次打开面板重置——计数器只增不减会拦住二次打开的补译
  skLoadInstalled().then(() => { skInstZhPatch(); });
  skLoadHome();
}

function skRepoClose() {
  if (_skAc) _skAc.abort();
  if (SK.root) SK.root.classList.remove('show');
}

// 组件交回动作的唯一入口表（各入口收什么见 skills/ 下组件的调用点）：顶栏的返回 / 搜索 /
// 换源 / 选文件，首页的标签、话题、卡片、安装、勾选、导出、检查更新、卸载、禁用，详情的
// 中英切换与重装，模态的取消与安装所选。
const _skOn = {
  back: () => { SK_UI.get().view === 'detail' ? skShowHome() : skRepoClose(); },
  search: (q) => { SK.q = q; skLoadHome(); },
  sourceChange: (mode) => skSourceSet(mode),
  packFile: (file) => skPackInspect(file),
  tab: (id) => { SK_UI.set({ tab: id }); skLoadHome(); },
  topic: (name) => SK_UI.set({ topic: name }),
  open: (key) => skOpenDetail(key),
  openLocal: (name) => skOpenLocal(name),
  install: (key) => skInstall(key),
  uninstall: (name) => skUninstall(name),
  disable: (name, off) => skDisable(name, off),
  checkUpdates: () => skCheckUpdates(),
  exportPack: () => skExport(),
  selToggle: (name, on) => {
    // 已安装卡片勾选（导出离线包用）——只动 sel，组件自己跟上（计数与禁用态按 sel 画）
    const cur = SK_UI.get().sel;
    SK_UI.set({ sel: on ? cur.concat([name]) : cur.filter((x) => x !== name) });
  },
  detailZh: () => skDetailZh(),
  doInstall: () => skInstall(SK.det ? SK.det.key : ''),
  md: (src) => _skRenderMd(src),
  packCancel: () => SK_UI.set({ pack: null }),
  packGo: (names, ow) => skPackApply(SK_UI.get().pack ? SK_UI.get().pack.token : '', names, ow),
};

// 源档位保存，即时生效（下轮拉取即按新档排序）
function skSourceSet(mode) {
  _skFetch('/api/skills/source', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode }) }).then(r => {
    showBanner(r.ok ? ('技能源已切换：' + mode + '（即时生效）')
                    : ('保存失败：' + (r.err || '')), 3000, !r.ok);
  });
}

// ==================== 数据加载 ====================

function skLoadStatus() {
  _skFetch('/api/skills/status').then(r => { SK_UI.set({ status: statusView(r) }); });
  skLoadSource();
}

// 源档位下拉（智能/官方优先/镜像优先）——独立于依赖安装的镜像档
function skLoadSource() {
  _skFetch('/api/skills/source').then(r => {
    if (!r.ok) return;
    SK_UI.set({ srcOpts: r.options || [], srcMode: r.mode || '' });
  });
}

// 哪一次榜单请求还作数：外网慢的时候连点标签，先发的后到不许盖掉后点的那个榜
const _skReq = guard();
function skLoadHome() {
  SK_UI.set({ loading: true });
  _skZhRounds = 0;   // 新一批榜单——汉化续跑轮数重置
  const my = _skReq.claim();
  const ac = _skAc;                   // 这一批榜单属于这一次打开：面板关了就不再往下排
  const q = SK.q;
  const zh = /[一-鿿]/.test(q);
  const go = en => {
    if (!_skReq.live(my)) return;   // 中文词的英译还没回来就已换了请求：不再往下发
    _skFetch('/api/skills/registry?tab=' + encodeURIComponent(SK_UI.get().tab) +
             '&q=' + encodeURIComponent(en || q)).then(r => {
      if (!_skReq.live(my)) return;
      SK.rows = r.ok ? r.rows : null;
      SK_UI.set({ loading: false });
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
  if (SK_UI.get().view !== 'home' || !_skLive()) return;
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
    if (SK_UI.get().view === 'home' && _skLive()) skRenderHome();
    // 还有饿着的卡（desc 刚补齐的）→ 续跑（封顶 4 轮）
    if ((SK.rows || []).some(x => x.desc && !x.zh_desc) && _skZhRounds < 4) {
      timeout(skZhPatch, 4000, ac && ac.signal);
    }
  }).catch(() => {});
}

function skLoadInstalled() {
  return _skFetch('/api/skills/installed').then(r => {
    SK.inst = r.ok ? r.skills : [];
    skRenderHome();
    return SK.inst;
  });
}

// ==================== 首页渲染 ====================

// 首页的数据落库口：SK 上的真身（rows/inst/updates）被各条异步链就地改，这里换成新的
// 数组 / 对象引用进仓库，组件才会重画（受管字段就地改仓库判它没变）。
function skRenderHome() {
  SK_UI.set({ rows: SK.rows && SK.rows.slice(), inst: SK.inst && SK.inst.slice(),
              updates: Object.assign({}, SK.updates) });
}

// ==================== 已安装操作 ====================

function _skRefreshInst() {
  return skLoadInstalled().then(() => {
    skInstZhPatch();   // 重建后新装技能描述回补汉化
  });
}

// 已安装卡描述渐进修译（key=local:<name>，缓存命名空间独立；
// 命中走 installed() 附带的 zh_desc，未命中的批量 8 条补译一轮）
let _skInstZhRun = false, _skInstZhRounds = 0;
function skInstZhPatch() {
  if (_skInstZhRun || SK_UI.get().view !== 'home' || !_skLive()) return;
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
      if (SK_UI.get().view === 'home' && _skLive()) skRenderHome();
      // 续跑认「排的时候」的信号，不认这一批发出去时那一把：面板关了马上又开，这一批回来时
      // 旧信号已经作废、新的一把活着——照旧信号排的话这次续跑不生效，链就断在这里
      if ((SK.inst || []).some(x => x.desc && !x.zh_desc)) timeout(skInstZhPatch, 4000, _skAc && _skAc.signal);
    }).catch(() => { _skInstZhRun = false; });
}

function skInstall(key, confirmIntegrity) {
  const parts = String(key).split('/');
  if (parts.length !== 3) return;
  SK_UI.set({ instKeys: SK_UI.get().instKeys.concat([key]) });   // 这一颗变「安装中…」并禁用；在途的可以有好几个
  _skFetch('/api/skills/install', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ owner: parts[0], repo: parts[1], skill: parts[2],
                           confirm_integrity: !!confirmIntegrity }) })
    .then(r => {
      SK_UI.set({ instKeys: SK_UI.get().instKeys.filter((k) => k !== key) });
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
          .then(yes => { if (yes) skInstall(key, true); });
        return;
      }
      if (!r.ok) { showBanner('安装失败：' + (r.err || ''), 4000, true); return; }
      showBanner((r.conflict ? '已覆盖重装：' : '安装成功：') + parts[2] +
        (r.integrity === 'user-override' ? '（你确认了不一致内容，风险自担）' : '') +
        (r.partial ? '（辅助文件部分缺失——SKILL.md 主体已装）' : ''), 4500);
      SK.updates[parts[2]] = false;
      _skRefreshInst();
      if (SK_UI.get().view === 'detail' && SK.det && SK.det.key === key) skOpenDetail(key);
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
    SK_UI.set({ sel: SK_UI.get().sel.filter((x) => x !== name) });
    showBanner('已卸载：' + name, 3000);
    // 本地详情页卸载后停在该视图=继续展示已删技能，
    // 卸载按钮再点必报错——回到列表
    if (SK_UI.get().view === 'detail' && SK.det && SK.det.local && SK.det.name === name) skShowHome();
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
      // 单源 → 无法判定（不推荐重装）；源间不一致 → 如实透出警告，一句都不丢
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
  const names = SK_UI.get().sel.slice();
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
  _skFetch('/api/skills/pack/inspect', { method: 'POST', body: fd })
    .then(r => r.json()).then(r => {
      if (!r.ok) { showBanner('导入失败：' + (r.err || ''), 4000, true); return; }
      SK_UI.set({ pack: { token: r.token, skills: r.skills } });
    });
}

// 安装所选（apply 的 token 只能用一次）：在途时按钮禁用、模态还开着，回来整模态关掉
function skPackApply(token, names, ow) {
  if (!names.length) { showBanner('未选择技能', 2500, true); return; }
  SK_UI.set({ packBusy: true });
  _skFetch('/api/skills/pack/apply', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token, names, overwrite: ow }) })
    .then(r => {
      SK_UI.set({ pack: null, packBusy: false });
      if (!r.ok) { showBanner('导入失败：' + (r.err || ''), 4000, true); return; }
      const bad = (r.failed || []).map(f => f.name).join('、');
      showBanner('导入完成：装 ' + (r.installed || []).length + ' 个' +
        ((r.skipped || []).length ? '，跳过 ' + r.skipped.length + ' 个（已装未勾覆盖）' : '') +
        (bad ? '，失败：' + bad : ''), 6000);
      _skRefreshInst();
    });
}

// ==================== 详情页 ====================

// 哪一篇详情还作数：连点两个技能、或者等详情的这会儿回了首页——先发的那趟回来不许动界面
const _skDetReq = guard();
function skOpenDetail(key) {
  const parts = String(key).split('/');
  if (parts.length !== 3) return;
  SK.det = null; SK._zhAsking = false;
  const el = SK.root.querySelector('#skBody');
  if (el) SK.homeScroll = el.scrollTop;   // 返回时恢复列表位置（列表重建归零）
  SK_UI.set({ view: 'detail', det: null, detErr: null, detWait: '加载详情…', detZh: false });
  const search = SK.root.querySelector('#skSearch');
  if (search) search.blur();
  const my = _skDetReq.claim();
  _skFetch('/api/skills/detail?owner=' + encodeURIComponent(parts[0]) +
    '&repo=' + encodeURIComponent(parts[1]) + '&skill=' + encodeURIComponent(parts[2]))
    .then(r => {
      if (!_skDetReq.live(my)) return;
      // 失败也要回详情视图占位：live 已挡住过期的那趟，走到这的就是当前在等的那趟
      if (!r.ok) { SK_UI.set({ view: 'detail', det: null, detWait: null, detErr: '详情拉取失败' }); return; }
      SK.det = r.detail;
      skRenderDetail();
      // （用户拍板「未翻译的就后台翻译」）：进详情即静默译正文，
      // 译好再重渲（期间照常显示原文，不阻塞阅读、不弹错误）
      if (!SK.det.body_zh) skBodyZhAuto();
    });
}

function skShowHome() {
  _skDetReq.revoke();   // 回了首页：在途的详情回来不许动界面
  // 回到点进前的位置：列表挂出来之后才赋值才有效，这件事由 SkHome 在提交之后做（homeAt 每次换新对象，位置相同也重做）
  SK_UI.set({ view: 'home', detErr: null, detWait: null, homeAt: { top: SK.homeScroll || 0 } });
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

// 详情真身的落库口：SK.det 被翻译链就地补 body_zh，这里换一份浅快照进仓库组件才重画；
// 末尾顺带兜「点了翻译正文但译文是空的」：detZh 已开、真身还没有译文时回到翻译入口
function skRenderDetail() {
  if (!SK.det || SK_UI.get().view !== 'detail') return;
  SK_UI.set({ det: Object.assign({}, SK.det) });
  if (SK_UI.get().detZh && !SK.det.body_zh) skDetailZh();   // 点了「翻译正文」后自动渲染译文
}

// 本地已安装技能详情：读本地 SKILL.md
function skOpenLocal(name) {
  SK.det = null; SK._zhAsking = false;
  const el = SK.root.querySelector('#skBody');
  if (el) SK.homeScroll = el.scrollTop;   // 同上
  SK_UI.set({ view: 'detail', det: null, detErr: null, detWait: '读取本地技能…', detZh: false });
  const my = _skDetReq.claim();
  _skFetch('/api/skills/local_detail?name=' + encodeURIComponent(name)).then(r => {
    if (!_skDetReq.live(my)) return;
    if (!r.ok) { SK_UI.set({ view: 'detail', det: null, detWait: null, detErr: r.err || '读取失败' }); return; }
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
  if (!d || SK._zhAsking) return;
  SK._zhAsking = true;
  const ask = d.local ? { kind: 'body', local: d.name }
    : (() => { const parts = d.key.split('/');
        return { kind: 'body', owner: parts[0], repo: parts[1], skill: parts[2] }; })();
  _skFetch('/api/skills/translate', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(ask) })
    .then(r => {
      SK._zhAsking = false;
      if (!r.ok || !r.body_zh) return;
      d.body_zh = r.body_zh;
      if (SK.det === d && SK_UI.get().view === 'detail') {
        SK_UI.set({ detZh: true });      // 后台译好即切中文态，按钮变「看英文」
        skRenderDetail();
      }
    })
    .catch(() => { SK._zhAsking = false; });
}

function skDetailZh() {
  const d = SK.det;
  if (!d) return;
  const cur = SK_UI.get();
  if (cur.detZh) { SK_UI.set({ detZh: false }); skRenderDetail(); return; }
  if (d.body_zh) { SK_UI.set({ detZh: true }); skRenderDetail(); return; }
  SK_UI.set({ zhBusy: true });   // 按钮变「翻译中…」并禁用（组件按 zhBusy 画）
  const ask = d.local ? { kind: 'body', local: d.name }
    : (() => { const parts = d.key.split('/');
        return { kind: 'body', owner: parts[0], repo: parts[1], skill: parts[2] }; })();
  _skFetch('/api/skills/translate', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(ask) })
    .then(r => {
      SK_UI.set({ zhBusy: false });
      if (!r.ok) { showBanner('翻译失败：' + (r.err || ''), 4000, true); return; }
      d.body_zh = r.body_zh;
      SK_UI.set({ detZh: true });
      skRenderDetail();
    });
}

export { skRepoOpen };
