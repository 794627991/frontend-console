// 首启自动准备的状态卡（设置 → 外部依赖安装 最上面那块）。
//
// 用户令（2026-12-05）：所有资源首启自动装，用户不用点任何东西。但装到哪了、为什么
// 没装成、怎么暂停 / 继续 / 重试，得有个地方看得到、点得动。装什么、失败几次不再试
// 全在后端（res_prepare）；这里只读 /api/resources/prepare 与任务轮询，不自己决定任何事。
//
// 进度不另起轮询器：订阅 resources.js 的任务轮询（ResPanel.onPoll），全应用仍然只有
// 跟随任务的那一个在发请求。没任务在跑、又有没装好的项时，隔几秒重读一次状态（后端
// 的探测有 60 秒缓存，这一次读只是读文件）。
//
// 两个纯函数（explainError / autoModel）按标记切出来放进 vm 直接测：
// tests/js/auto-prepare.test.mjs。界面上不出彩色 emoji（✓ ✗ 这类单色文本字形可以）。
import { ICO16 } from '../core/icons.js';
import { ResPanel } from './resources.js';

// <auto-err-rules>
// 把「没装成的原因」说成小白看得懂的话。原则：**只翻译看不懂的**——安装器自己的
// 中文文案已经带着「请重试 / 开代理后再试」这类指引，原样显示；从异常里冒出来的英文
// 原文（超时、403、连接被重置、权限、磁盘满……）才翻译。没有原因返回空串。
function explainError(err) {
  const s = String(err == null ? '' : err).trim();
  if (!s) return '';
  const rules = [
    [/用户取消安装|已取消|^cancel/i, '已取消'],
    [/timed out|timeout|超时/i, '连接超时：网络不稳定，或者被安全软件 / 代理拦住了——检查网络后点「重试」'],
    [/\b403\b|Forbidden/i, '下载源拒绝了请求（403）：这个地址现在下不了——点「重试」会换别的下载源'],
    [/\b404\b|Not Found/i, '下载地址失效（404）：源站上已经没有这个文件——点「重试」会换别的源，仍不行请更新工具'],
    [/1006[01]|refused|reset|aborted|disconnected|getaddrinfo|Name or service|远程主机|无法解析|名称有效|urlopen error|URLError/i,
      '连不上下载源：检查网络（公司网络可能需要代理）后点「重试」'],
    [/SSL|CERTIFICATE|证书/i, '安全连接被拦住了：多半是安全软件或代理——放行后再点「重试」'],
    // 文件占用要排在权限前面：文件被占用的原文也是 PermissionError 开头
    [/WinError 32|另一个程序正在使用|being used by another process/i,
      '文件正被别的程序占用：关掉可能用到它的程序后点「重试」'],
    [/WinError 5|拒绝访问|PermissionError|Access is denied/i,
      '没有权限写入安装目录：把工具装在有写权限的目录，或以管理员身份运行一次'],
    [/WinError 112|No space|磁盘空间不足|not enough space/i, '磁盘空间不足：清理出一些空间后点「重试」'],
    [/HTTP(?: Error)? ?(\d{3})/, '下载源返回了错误（HTTP $1）：稍后点「重试」'],
  ];
  for (const [re, text] of rules) {
    const m = s.match(re);
    if (m) return text.replace('$1', m[1] || '');
  }
  return s.length > 200 ? s.slice(0, 200) + '…' : s;
}

function fmtSize(n) {
  n = Number(n) || 0;
  if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
  if (n >= 1024) return Math.round(n / 1024) + ' KB';
  return n + ' B';
}
// </auto-err-rules>

// <auto-model>
// 状态卡的视图模型（纯函数）。snap 是 /api/resources/prepare 的回答，poll 是最近一次
// /api/resources/poll（任务进度）；哪个读不到就传 null。
// 一行：state（此刻的状态）、tone（ok / bad / busy / muted / warn）、why（没装成的原因，
// 已翻译）、progress（正在下载时的字节进度）、actions（这行能点的动作）。
// head.text 是不随进度变的文字，head.detail 是跟着每一次进度变的那一截（字节数）——
// 界面据此只更新数字、不重建按钮。
function autoModel(snap, poll) {
  const s = snap || {}, p = poll || {};
  const running = !!(s.running || p.running);
  const busy = running && !p.done;
  const auto = !!(s.auto_running || (p.running && p.auto));
  const order = s.order || [];
  const todo = order.filter(x => x.action !== 'ready');
  const ready = order.filter(x => x.action === 'ready');
  const rows = todo.map(x => {
    const r = { kind: x.kind, name: x.name, effect: x.effect || '', state: '', tone: 'muted',
                why: '', progress: null, size: x.download_mb || 0, actions: [] };
    if (x.action === 'do') {
      // cur_kind 是后端给的显示名：正在装的就是这一行
      const installing = busy && !!p.cur_kind && p.cur_kind === x.name;
      if (installing) {
        if (p.cur_total) {
          r.state = '正在下载';
          r.progress = { got: p.cur_bytes || 0, total: p.cur_total };
        } else {
          r.state = '正在安装';
        }
        r.tone = 'busy';
      } else if (auto && busy) {
        r.state = '排队中'; r.tone = 'busy';
      } else if (s.paused) {
        r.state = '已暂停';
      } else if (s.enabled === false) {
        r.state = '自动准备已关闭';
      } else {
        const failed = x.status === 'failed';
        r.state = failed ? '上次没装成' : '等待安装';
        r.tone = failed ? 'bad' : 'muted';
      }
      if (!installing && !busy) {
        r.why = explainError(x.err);
        r.actions.push('skip');
      }
    } else if (x.action === 'gave_up') {
      r.state = '试了 ' + (x.tries || 0) + ' 次没装成'; r.tone = 'bad';
      r.why = explainError(x.err);
      // 有任务在跑时行内不给动作：重试会被拒（后端只有一个任务槽），先不装只对
      // 下一轮生效——这一轮的名单已经定了，点了没反应只会让人困惑
      if (!busy) r.actions.push('retry', 'skip');
    } else if (x.action === 'user_skipped') {
      r.state = '已跳过';
      r.actions.push('unskip');
    } else {
      r.state = '装不了'; r.tone = 'bad';
      r.why = x.why || '';
    }
    return r;
  });
  const left = todo.length ? '——还差 ' + todo.length + ' 项' : '';
  let head = { tone: 'muted', text: '', detail: '' };
  // 「现在开始」：没任务在跑、这一轮的计划里还有要装的项、开关开着、没暂停。
  // 只看 action === 'do' 的项——「试了多次没装成」「已跳过」不在计划里，点了什么都不会发生
  const canStart = !busy && order.some(x => x.action === 'do') && s.enabled !== false && !s.paused;
  if (busy && auto) {
    head = { tone: 'busy', text: '正在自动准备运行环境', detail: p.cur_kind ? '：' + p.cur_kind : '' };
  } else if (busy) {
    head = { tone: 'busy', text: '有一个安装任务正在进行', detail: '' };
  } else if (s.enabled === false) {
    head = { tone: 'muted', text: '自动准备已关闭' + left, detail: '' };
  } else if (s.paused) {
    head = { tone: 'muted', text: '自动准备已暂停' + left, detail: '' };
  } else if (!todo.length) {
    head = { tone: 'ok', text: '运行环境已就绪' + (ready.length ? '：' + ready.length + ' 项都已装好' : ''), detail: '' };
  } else if (s.net_wait) {
    // 「也可以现在点现在开始」只在真有这个按钮时才说：剩下的要是只有「试了多次没装成」
    // 的项，按钮列表是空的——指路指到一个不存在的东西上（对抗评审 2026-12-06）
    head = { tone: 'warn',
             text: '上次打开时没有网络，这次没有下载——联网后再打开工具会自动继续'
                   + (canStart ? '，也可以现在点「现在开始」' : ''),
             detail: '' };
  } else {
    head = { tone: 'muted', text: '还差 ' + todo.length + ' 项——打开工具时会自动准备', detail: '' };
  }
  return {
    enabled: s.enabled !== false, paused: !!s.paused, running: busy, auto,
    head, rows, readyNames: ready.map(x => x.name),
    buttons: [
      ...((busy && auto) ? ['pause'] : []),
      ...((!busy && s.paused) ? ['resume'] : []),
      ...(canStart ? ['start'] : []),
    ],
    done: !todo.length,
  };
}
// </auto-model>

const TONE = { ok: 'var(--accent)', bad: 'var(--neon-red)', busy: 'var(--accent)',
               muted: 'var(--muted)', warn: 'var(--warn, #c90)' };
const BTN = {
  // 如实说：暂停是马上断（正在下的那一项被取消、已下载的部分不保留），不是「这一项做完再停」
  pause: ['暂停', '马上停下正在装的那一项（已下载的部分不保留），之后的不再开始；以后打开工具不再自动开始，点「继续」才接着装'],
  resume: ['继续', '解除暂停，并把这一轮该装的接着装完'],
  start: ['现在开始', '不等下次打开工具，现在就把缺的装上'],
  retry: ['重试', '失败次数清零，现在再装一次'],
  skip: ['先不装', '这一项不自动装了（随时可以恢复）'],
  unskip: ['恢复', '以后自动装它'],
};

function el(tag, props, children) {
  const n = document.createElement(tag);
  for (const k of Object.keys(props || {})) {
    const v = props[k];
    if (k === 'text') n.textContent = v;
    else if (k === 'title') n.title = v;
    else if (k === 'style') n.style.cssText = v;
    else if (k === 'class') n.className = v;
    else if (k === 'type') n.type = v;
    else if (k === 'disabled') n.disabled = !!v;
    else if (k === 'data') for (const d of Object.keys(v)) n.setAttribute('data-' + d, v[d]);
    else n[k] = v;
  }
  for (const c of children || []) if (c) n.appendChild(c);
  return n;
}

/**
 * 往 host 里挂一张状态卡。返回撤掉它的函数（停刷新、退订进度）。
 * @param {HTMLElement} host
 * @param {{follow?: () => void, act?: (action: string, kind?: string) => Promise<any>,
 *          fetchPrepare?: () => Promise<any>,
 *          setEnabled?: (on: boolean) => Promise<any>,
 *          onPoll?: (fn: (s: any) => void) => () => void}} opts
 *   follow：任务开始（或发现已有任务在跑）后让设置页去跟随它（接上进度条与日志）；
 *   其余默认走 resources.js 与后端接口，测试可以换。
 */
export async function mountAutoPrepare(host, opts = {}) {
  const act = opts.act || ((action, kind) => ResPanel.prepareAct(action, kind));
  const follow = opts.follow || (() => ResPanel.follow({}));
  const fetchPrepare = opts.fetchPrepare ||
    (async () => (await fetch('/api/resources/prepare')).json());
  const setEnabled = opts.setEnabled || (async (on) => (await fetch('/api/resources/auto_prepare', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on }),
  })).json());
  const onPoll = opts.onPoll || ((fn) => ResPanel.onPoll(fn));

  let snap = null, poll = null, sig = '', watching = false, stopped = false, timer = null;
  let inFlight = false, offPoll = null, failMs = 0;

  host.innerHTML = '';
  const ttl = el('div', { class: 'dd-label',
    style: 'display:flex;align-items:center;justify-content:space-between;gap:8px;' });
  const name = el('span', { style: 'display:flex;align-items:center;gap:6px;' });
  const ico = el('span');
  ico.innerHTML = ICO16.package;                      // 图标库里的 SVG（可信常量）
  ico.style.display = 'flex';
  name.appendChild(ico);
  name.appendChild(el('span', { text: '运行环境自动准备' }));
  ttl.appendChild(name);
  const sw = el('label', {
    title: '关掉后打开工具不再自动下载安装；下面的「现在开始」仍可以手动装',
    style: 'display:flex;align-items:center;gap:6px;font-weight:400;font-size:11px;cursor:pointer;' });
  const swBox = el('input', { type: 'checkbox' });
  sw.appendChild(swBox);
  sw.appendChild(el('span', { text: '打开工具时自动准备' }));
  ttl.appendChild(sw);
  const intro = el('div', { class: 'dd-sub',
    text: '第一次打开工具时，自动把缺少的组件下载并装进工具目录（卸载时会保留）。需要网络；没有网络就等下次打开再试，不影响工具本身的使用。' });
  const head = el('div', { class: 'ap-head', style: 'margin-top:10px;' });
  const headTxt = el('span');
  const headNum = el('span', { class: 'ap-num', style: 'color:var(--muted);font-weight:400;' });
  head.appendChild(headTxt);
  head.appendChild(headNum);
  const bar = el('div', { class: 'ap-bar', style: 'display:none;' });
  const barIn = el('i');
  bar.appendChild(barIn);
  const btns = el('div', { class: 'ap-btns', style: 'margin:6px 0 0;' });
  const rowsBox = el('div', { style: 'margin-top:4px;' });
  const readyLine = el('div', { class: 'dd-sub' });
  const msg = el('div', { class: 'dd-sub', style: 'display:none;color:var(--neon-red);' });
  for (const n of [ttl, intro, head, bar, btns, rowsBox, readyLine, msg]) host.appendChild(n);

  const say = (text) => { msg.textContent = text || ''; msg.style.display = text ? '' : 'none'; };

  function stop() {
    stopped = true;
    clearTimeout(timer);
    if (offPoll) { offPoll(); offPoll = null; }
  }

  // 跟着每一次进度变的只有数字：标题后面的（x / y）与那一行的字节数、进度条宽度
  function drawProgress(m) {
    const cur = m.rows.find(r => r.progress);
    if (cur && cur.progress.total) {
      const t = fmtSize(cur.progress.got) + ' / ' + fmtSize(cur.progress.total);
      headNum.textContent = '（' + t + '）';
      bar.style.display = '';
      barIn.style.width = Math.min(100, Math.round(cur.progress.got * 100 / cur.progress.total)) + '%';
      const num = rowsBox.querySelector('.ap-num');
      if (num && num.textContent !== t) num.textContent = t;
    } else {
      headNum.textContent = '';
      bar.style.display = 'none';
    }
  }

  function render() {
    if (stopped) return;
    if (!host.isConnected) { stop(); return; }         // 分区被换掉了：没人看，别再刷新
    const m = autoModel(snap, poll);
    if (!swBox.disabled) swBox.checked = m.enabled;
    headTxt.textContent = m.head.text;
    head.style.color = TONE[m.head.tone] || '';
    // 结构没变就不重建按钮（进度每 0.7 秒来一次，重建会吃掉悬停与点击）
    const now = JSON.stringify([m.head.text, m.buttons, m.enabled, m.readyNames,
                                m.rows.map(r => [r.state, r.tone, r.why, r.actions, !!r.progress])]);
    if (now === sig) { drawProgress(m); return; }
    sig = now;
    btns.innerHTML = '';
    for (const b of m.buttons) {
      btns.appendChild(el('button', { class: 'btn ghost', type: 'button', text: BTN[b][0],
                                     title: BTN[b][1], data: { act: b } }));
    }
    rowsBox.innerHTML = '';
    for (const r of m.rows) {
      const row = el('div', { class: 'ap-row' });
      row.appendChild(el('span', { class: 'ap-name', text: r.name, title: r.effect || '' }));
      row.appendChild(el('span', { class: 'ap-state', text: r.state, style: 'color:' + TONE[r.tone] }));
      if (r.why) row.appendChild(el('span', { class: 'ap-why dd-sub', text: r.why }));
      if (r.progress) {
        row.appendChild(el('span', { class: 'ap-why dd-sub ap-num', text: '' }));
      } else if (!r.why && r.size && r.state !== '已跳过') {
        row.appendChild(el('span', { class: 'ap-why dd-sub', text: '约 ' + fmtSize(r.size * 1048576) }));
      }
      const rb = el('span', { class: 'ap-btns' });
      for (const a of r.actions) {
        rb.appendChild(el('button', { class: 'btn ghost', type: 'button', text: BTN[a][0],
                                     title: BTN[a][1], data: { act: a, kind: r.kind } }));
      }
      row.appendChild(rb);
      rowsBox.appendChild(row);
    }
    readyLine.textContent = m.readyNames.length ? '✓ 已就绪：' + m.readyNames.join('、') : '';
    drawProgress(m);
  }

  function schedule(ms) {
    clearTimeout(timer);
    timer = setTimeout(() => { timer = null; refresh(); }, ms);
  }

  // 状态读不到（后端重启、连接断了）不能就此卡死在「状态读取失败」：隔一会儿再读，越失败
  // 越慢（6 秒起、最长一分钟），读到了就恢复常速。任务轮询器断掉之后，这张卡全靠这
  // 一次次重读自己缓过来——后端回来了、任务还在跑，refresh 会重新把它接上
  function _retryLater() {
    failMs = Math.min(failMs ? failMs * 2 : 6000, 60000);
    schedule(failMs);
  }

  async function refresh() {
    if (stopped) return;
    if (!host.isConnected) { stop(); return; }
    if (inFlight) return;
    inFlight = true;
    try {
      const j = await fetchPrepare();
      if (stopped) return;
      if (!j || !j.ok || !Array.isArray(j.order)) {
        snap = null;
        headTxt.textContent = '状态读取失败';
        head.style.color = TONE.bad;
        _retryLater();
        return;
      }
      failMs = 0;
      snap = j;
      if (j.running) {
        if (!watching) { watching = true; follow(); }
      } else {
        watching = false;
        poll = null;
      }
    } catch (e) {
      if (!stopped) {
        headTxt.textContent = '状态读取失败：' + (e && e.message ? e.message : e);
        head.style.color = TONE.bad;
        _retryLater();
      }
      return;
    } finally {
      inFlight = false;
    }
    render();
    // 没任务在跑、又有没装好的：隔几秒再看一眼（这一轮可能马上由后端开始）
    const m = autoModel(snap, poll);
    if (!m.running && !m.done) schedule(6000);
  }

  offPoll = onPoll((s) => {
    if (stopped) return;
    if (s && s.done) { poll = null; watching = false; refresh(); }
    else { poll = s; render(); }
  });

  async function doAct(action, kind) {
    say('');
    try {
      const j = await act(action, kind);
      if (stopped) return;
      const err = String((j && j.err) || '');
      if (j && j.ok && j.started) { watching = true; follow(); }
      else if (j && j.ok === false && /已有安装任务/.test(err)) { watching = true; follow(); }
      else if (j && j.ok === false) say(err || '操作没有成功');
      await refresh();
    } catch (e) {
      say('操作没有成功：' + (e && e.message ? e.message : e));
    }
  }

  btns.addEventListener('click', (e) => {
    const b = e.target.closest('button[data-act]');
    if (b && !b.disabled) doAct(b.dataset.act);
  });
  rowsBox.addEventListener('click', (e) => {
    const b = e.target.closest('button[data-act]');
    if (b && !b.disabled) doAct(b.dataset.act, b.dataset.kind);
  });
  swBox.addEventListener('change', async () => {
    const on = swBox.checked;
    swBox.disabled = true;
    try {
      const j = await setEnabled(on);
      if (stopped) return;
      if (!j || !j.ok) { swBox.checked = !on; say('开关没有保存成功：' + ((j && j.err) || '')); return; }
      await refresh();
    } catch (e2) {
      if (!stopped) { swBox.checked = !on; say('开关没有保存成功：' + (e2 && e2.message ? e2.message : e2)); }
    } finally {
      swBox.disabled = false;
    }
  });

  headTxt.textContent = '读取中…';
  await refresh();
  return stop;
}
