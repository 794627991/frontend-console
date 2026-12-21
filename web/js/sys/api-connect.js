// 「连接 AI」向导卡：选服务商、粘贴密钥，其余全自动配好。
//
// 用户令：「AI 的 api，一定要尽可能少让用户配置，最好是只配置一个方案，
// 比如 deepseek，然后填入 apikey，剩下的模型配置都给用户配置好……开箱即用！」
// 照 ZCode 的做法：内置一张服务商表（后端 ai_providers 给），每家带接口地址、密钥页、
// 能用的模型；这里只让用户做两件事——选一家、粘贴密钥。
//
// 连接 = 一次 POST /api/claude/providers/connect：后端先拿密钥发一条最小的测试请求，
// 通了才把端点、七个模型档位、上下文窗口一起写好并存成方案激活。不通就一个字
// 不写，把原因说成能照着做的话带回来。
//
// 本模块只依赖 core（util / icons / sense），挂载点由设置页给（mountConnectWizard(host, {onDone})）
// ——以后别处要放这张卡（首启引导等）不用改这里。界面上不出彩色 emoji（单色文本字形可以）。
import { esc, notifyPop, showBanner } from '../core/util.js';
import { ICO16 } from '../core/icons.js';
import { dispatchUi, hasUiAction } from '../core/sense.js';

// 密钥框的眼睛（与设置页 Token 框同义：显示中 = 开眼）
const eyeSvg = (showing) => (showing ? ICO16.eye : ICO16.eyeOff);

/** 拉服务商表（读接口，不探网）。失败抛错，由挂载方决定怎么显示。 */
export async function fetchProviders() {
  const r = await fetch('/api/claude/providers');
  const j = await r.json();
  if (!j || !j.ok) throw new Error((j && j.err) || '读取失败');
  return j;
}

let _nudging = false;     // 这一下提醒正在准备（延时 + 读状态）：别叠两次

/**
 * 打开工具后提醒一次：还没连接 AI 就给一条可点的通知，点了直达设置页「API 配置」的
 * 连接向导（走指令总线上设置页登记的 open_settings，本模块不认识设置页）。
 * 已配过密钥、或这个页面会话里提醒过了，什么都不做。
 *
 * 为什么要它：密钥没配时对话面板的「新建会话」那一关是过得去的（CLI 起得来），报错
 * 出现在消息流里、还是英文原文——第一次用的人不知道该去哪。每个页面会话只提醒一次，
 * 免得每次刷新都弹。
 *
 * 「提醒过了」的标记在**真弹了之后**才置：读状态失败（后端还没起来）、没人接这条指令的
 * 时候不算提醒过——那样新用户这一整个页面会话都不会再被提醒。
 */
export function nudgeIfNotConnected(delayMs = 3500) {
  let seen = false;
  try { seen = sessionStorage.getItem('fc_ai_nudge') === '1'; } catch (_) { /* 存储不可用：每次都提醒 */ }
  if (seen || _nudging) return;
  _nudging = true;
  setTimeout(async () => {
    let j = null;
    try { j = await fetchProviders(); } catch (_) { _nudging = false; return; }    // 没读到：不算提醒过
    _nudging = false;
    if (!j || j.configured || !(j.providers || []).length) return;
    if (!hasUiAction('open_settings')) return;       // 没人接这条指令（极简页面）：不弹一条点不动的通知
    try { sessionStorage.setItem('fc_ai_nudge', '1'); } catch (_) { /* 同上 */ }
    const d = notifyPop('还没连接 AI：选一家服务商、粘贴密钥就能用——点这条通知去连接', 12000);
    if (!d || !d.addEventListener) return;
    d.style.cursor = 'pointer';
    d.addEventListener('click', () => {
      dispatchUi({ action: 'open_settings', section: 'api' });
    });
  }, delayMs);
}

/**
 * 往 host 里挂一张向导卡。
 * @param {HTMLElement} host   容器（内容会被整段替换）
 * @param {{onDone?: (host: HTMLElement) => void}} opts   onDone：连上之后调一次，参数是这张卡的
 *   容器（设置页用它刷新下面的手动表单与方案列表；容器已不在页面上就说明用户切走了）
 */
export async function mountConnectWizard(host, opts = {}) {
  const onDone = typeof opts.onDone === 'function' ? opts.onDone : () => {};
  let j;
  try {
    j = await fetchProviders();
  } catch (e) {
    host.innerHTML = `<div class="dd-sub" style="color:var(--neon-red);">服务商列表读取失败：${esc(e.message || e)}</div>`;
    return;
  }
  const list = (j.providers || []).map(p => Object.assign({}, p));
  if (!list.length) {
    host.innerHTML = `<div class="dd-sub">没有可选的服务商——请到下方高级设置里手动填写。</div>`;
    return;
  }
  const configured = !!j.configured;
  let pick = list.find(p => p.current) || list.find(p => p.id === j.default) || list[0];

  // 可点的文字一律用 button，不用 <a href="#">：init.js 的全局链接拦截在捕获阶段就把
  // 带 href 的链接截停（防 WebView 就地导航），挂在 <a> 上的点击处理根本不会执行。
  // 「去获取」是真链接（https），拦截器会把它开成工具内的网页 tab——正是要的效果。
  host.innerHTML = `
    <style>
      .aiw-link { color: var(--accent); text-decoration: none; }
      .aiw-link:hover { text-decoration: underline; }
      .aiw-btnlink { background: none; border: none; padding: 0; margin: 0; font: inherit; cursor: pointer; }
    </style>
    <div class="dd-label" style="display:flex;align-items:center;gap:6px;">
      <span>${ICO16.key}</span><span>连接 AI</span>
      <span id="aiwNow" class="dd-sub" style="margin:0 0 0 auto;"></span>
    </div>
    <div class="dd-sub">选一家服务商、粘贴密钥——接口地址、各档位用哪个模型、上下文窗口全部自动配好，不用再填别的。</div>
    <div class="dd-label" style="margin-top:12px;">服务商</div>
    <select id="aiwProvider" class="dd-input" autocomplete="off" style="margin-top:6px;cursor:pointer;"></select>
    <div class="dd-sub" id="aiwNote"></div>
    <div class="dd-label" id="aiwKeyLbl" style="margin-top:12px;">API 密钥</div>
    <div class="dd-row" id="aiwKeyWrap" style="margin-top:6px;">
      <input type="password" id="aiwKey" class="dd-input" autocomplete="off" spellcheck="false"
             placeholder="粘贴密钥" style="min-width:0;">
      <button type="button" class="pass-eye" id="aiwEye" title="显示/隐藏密钥" style="width:32px;height:32px;flex-shrink:0;">${eyeSvg(false)}</button>
    </div>
    <div class="dd-sub" id="aiwKeyRow">还没有密钥？<a id="aiwKeyLink" class="aiw-link" href="#" target="_blank" rel="noopener noreferrer">去获取</a></div>
    <!-- 这一行刻意不用 .dd-row：base.css 的 .dd-cur .dd-row 会把 margin-top 按成 0
         （本卡挂在 .dd-cur 里），按钮会贴住密钥框（2026-12-07 用户实拍）。
         用普通 div 自己撑间距，不参与那条规则。注意：模板字符串里不要写反引号。 -->
    <div style="display:flex;align-items:center;gap:10px;margin-top:16px;">
      <button class="btn primary" id="aiwGo"><span>${ICO16.link}</span> 连接并自动配置</button>
      <span class="dd-sub" id="aiwState" style="margin:0;min-width:0;"></span>
    </div>
    <div class="dd-sub" id="aiwSkip" style="display:none;">确认密钥没错、只是网络一时不通？<button type="button" id="aiwSkipLink" class="aiw-link aiw-btnlink">跳过验证，直接保存</button></div>`;

  const q = (s) => host.querySelector(s);
  const sel = q('#aiwProvider'), inp = q('#aiwKey'), eye = q('#aiwEye'), btn = q('#aiwGo');
  const note = q('#aiwNote'), keyLink = q('#aiwKeyLink'), keyRow = q('#aiwKeyRow');
  const keyLbl = q('#aiwKeyLbl'), keyWrap = q('#aiwKeyWrap');
  const stateEl = q('#aiwState'), nowEl = q('#aiwNow'), skip = q('#aiwSkip'), skipLink = q('#aiwSkipLink');

  const optionText = (p) => p.name + (p.recommend ? '（推荐）' : '') + (p.current ? ' · 当前' : '');
  sel.innerHTML = list.map(p => `<option value="${esc(p.id)}">${esc(optionText(p))}</option>`).join('');
  sel.value = pick.id;

  const currentNames = () => list.filter(p => p.current).map(p => p.name);
  const renderMeta = () => {
    const p = pick;
    note.textContent = [p.note, `主力模型 ${p.flagship}，小任务用 ${p.fast}`]
      .filter(Boolean).join('。');
    // 免密钥模板（如网页版模型）：隐藏密钥 label / 输入行 / 去获取链接与跳过验证，
    // 连接只看 SSO 登录态。只动这几个节点——keyRow 的父元素是整张向导卡宿主，绝不能动。
    const useKey = !p.no_key;
    keyLbl.style.display = useKey ? '' : 'none';
    keyWrap.style.display = useKey ? '' : 'none';
    keyRow.style.display = (useKey && p.key_url) ? '' : 'none';
    keyLink.style.display = useKey ? '' : 'none';
    keyLink.href = p.key_url || '#';
    inp.style.display = useKey ? '' : 'none';
    eye.style.display = useKey ? '' : 'none';
    const cur = currentNames();
    nowEl.textContent = configured || cur.length
      ? '当前：' + (cur.length ? cur.join('、') + ' 已连接' : '已配置（不是下面这些服务商）')
      : '还没连接';
    // 下拉里的「当前」标记跟着变（连上之后那一家要标出来）
    [...sel.options].forEach(o => {
      const p2 = list.find(x => x.id === o.value);
      if (p2) o.textContent = optionText(p2);
    });
  };
  renderMeta();

  const state = (msg, bad) => {
    stateEl.textContent = msg || '';
    stateEl.style.color = bad ? 'var(--neon-red)' : 'var(--neon-green)';
  };

  sel.onchange = () => {
    pick = list.find(p => p.id === sel.value) || pick;
    skip.style.display = 'none';
    state('');
    renderMeta();
  };
  inp.oninput = () => { skip.style.display = 'none'; state(''); };
  inp.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); connect(true); } };
  eye.onclick = () => {
    const show = inp.type === 'password';
    inp.type = show ? 'text' : 'password';
    eye.innerHTML = eyeSvg(show);
  };
  btn.onclick = () => connect(true);
  skipLink.onclick = (e) => { e.preventDefault(); connect(false); };
  let busy = false;       // 一次连接进行中

  async function connect(verify) {
    // 进行中只算一次：回车、连点主按钮、验证还没回来就点「跳过验证」——并发两次的话，两家
    // 的验证耗时不同，后到的会把先到的覆盖。主按钮已经 disabled，
    // 但回车和「跳过验证」不经过它
    if (busy) return;
    const useKey = !pick.no_key;
    const key = useKey ? inp.value.trim() : '';
    if (useKey && !key) { state('请先粘贴密钥', true); inp.focus(); return; }
    busy = true;
    btn.disabled = true;
    state(useKey
      ? (verify ? '正在连接：验证密钥，并核对你的账号能用哪些模型（最长约半分钟）…' : '正在保存…')
      : '正在连接：检查 SSO 登录态与网页模型桥接…');
    try {
      const r = await fetch('/api/claude/providers/connect', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ id: pick.id, key, verify }),
      });
      const res = await r.json();
      if (!res.ok) {
        state(res.err || '连接失败', true);
        skip.style.display = (useKey && verify && res.why === 'unreachable') ? '' : 'none';
        return;
      }
      inp.value = '';
      skip.style.display = 'none';
      for (const p of list) p.current = (p.id === pick.id);
      // 跳过验证的那一次不能说成「已连接」：密钥没验证过，界面文案得让人知道
      state(res.verified === false
        ? `已保存到「${res.name}」——这次没有验证（网络不通时跳过了）：网络恢复后新开一个会话试一下`
        : `已连接到「${res.name}」——模型已配好，新开的会话就能用`);
      if (res.warning) showBanner(res.warning, 9000, true);
      if (res.notice) showBanner(res.notice, 9000, true);
      renderMeta();
      onDone(host);
    } catch (e) {
      state('连接失败：' + (e && e.message ? e.message : e), true);
    } finally {
      btn.disabled = false;
      busy = false;
    }
  }
}
