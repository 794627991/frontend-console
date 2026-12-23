// 首启自动准备状态卡的纯逻辑：失败原因翻译与视图模型。
// 标记段 <auto-err-rules> / <auto-model> 原样保留，tests/js/auto-prepare.test.mjs 按标记切出直接跑。
// 控制器在 auto-prepare-ctl.js，React 渲染层在 auto-prepare.jsx（产物 auto-prepare.js）。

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
// head.text 是不随进度变的文字，head.detail 是跟着每一次进度变的那一截（字节数）。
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
    // 的项，按钮列表是空的——指路指到一个不存在的东西上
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

export { explainError, fmtSize, autoModel, TONE, BTN };
