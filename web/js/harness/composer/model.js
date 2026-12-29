// 输入卡这一块、从它弹出来的弹层与模态、上下文容量卡的视图模型（纯函数）：界面状态仓库里的数怎么变成看到的样子。
// 组件只管画。
import { _hgModelIsCurrent, _hgModelName, _hgWarnPct, _hgWinTag } from '../base.js';

/** 上下文圆环。ring 是 { used, max }（max = 0 是分母还不知道；null 是还没有这个会话的数），base 是这个会话方案的
 *  压缩线（窗口的百分之几）。有用量才画弧与百分比：显示用 floor——99.5% 不能看起来像 100%，那正是「界面满格但
 *  CLI 没压缩」；到预警线变橙、95% 起变红，判色用 round，与胶囊、侧栏同一个口径（否则 79.6% 会出现「胶囊橙、圆环蓝」
 *  的同屏矛盾）。 */
export function ringView(ring, base) {
  const used = (ring && ring.used) || 0;
  const max = (ring && ring.max) || 0;
  if (!(max > 0)) return { used: 0, max: 0, full: false, pct: 0, text: '', col: '', warn: false };
  const pct = Math.min(100, used / max * 100);
  const warnAt = _hgWarnPct(max, base);
  const full = used > 0;
  const band = Math.round(pct);
  return {
    used, max, full, pct,
    text: Math.floor(pct) + '%',
    col: band >= 95 ? 'var(--neon-red, #e06c75)' : band >= warnAt ? 'var(--neon-orange, #d29922)' : 'var(--accent)',
    warn: full && band >= warnAt,
  };
}

// chip 与弹层共用的文案表（chips.js 把它们按这几个名字转出去）
export const PERMS = { auto: '自动执行', confirm: '变更前确认' };
// 思考档位的中文名。档位值是基座的写法，各家模型不一样（有的只有关 / 开，有的最高一档叫 xhigh）：
// xhigh 出现在哪个模型上它就是那个模型的最高档，照「最高」写，内部传的还是原值
export const THINKS = { low: '低', medium: '中', high: '高', xhigh: '最高', max: '最高', disabled: '关', enabled: '开' };
// 权限弹层每一项右边的说明
export const PERM_SUB = { auto: '工具直接执行', confirm: '写文件/改状态前弹卡片确认' };
// 思考弹层每一项右边的说明
const THINK_SUB = { low: '想得少、回得快', medium: '想得适中', high: '想得多', xhigh: '想得最充分',
  max: '想得最充分', disabled: '不发思考', enabled: '发思考' };

/** 当前模型的思考档位，弱到强（模型表 groups 里那一行的 levels）。当前模型没给（欢迎页刚打开的那一瞬
 *  model 还是空的）、或者模型表里没有它带的档位：退到模型表默认模型那一行的档位——新会话用的就是它；
 *  两边都没有给 null（弹层只画「默认」）。不退回写死的四档：那四档当前模型未必有，点了发出去的就是一个
 *  它没有的档位名。比模型名用去掉窗口后缀的裸名（会话选的模型带着 [1M] 这类后缀，模型表里那一行不带）。
 *  同名模型可能好几家方案都有：档位只由模型名决定，取头一家带的就够，不用看会话选的方案。 */
export function modelLevels(model, models) {
  const bare = (x) => String(x == null ? '' : x).replace(/\[[^\]]*\]$/, '').trim();
  const row = (ref) => {
    const name = bare(_hgModelName(ref));
    if (!name) return null;
    const g = ((models && models.groups) || []).find((x) => (x.models || [])
      .some((m) => bare(m.id) === name && Array.isArray(m.levels) && m.levels.length));
    const m = g ? g.models.find((x) => bare(x.id) === name) : null;
    return (m && Array.isArray(m.levels)) ? m.levels.slice() : null;
  };
  return row(model) || row(models && models.default);
}

/** 思考弹层画哪几档：当前模型真有的档位，弱到强，返回 [{ value, label, sub }]。value 是档位的原名，
 *  点下去原样交回宿主——弹层只画真有的档位，用户点的是哪一档，发出去的就是哪一档。当前模型的档位
 *  取不到时按 modelLevels 的规矩退到默认模型那一行；连它也没有就只剩「默认」一项。 */
export function thinkView(model, models) {
  const levels = modelLevels(model, models) || [];
  return levels.map((v, i) => ({
    value: v,
    label: v === 'xhigh' && i < levels.length - 1 ? '极高' : (THINKS[v] || v),
    sub: THINK_SUB[v] || '',
  }));
}

/** 权限 chip 与菜单里写的字：认不出的档位按默认的「自动执行」写。 */
export const permText = (perm) => PERMS[perm] || PERMS.auto;
/** 思考深度 chip 与菜单里写的字：没设就是「默认」。 */
export const thinkText = (lv) => (lv ? THINKS[lv] || lv : '默认');
/** 模型 chip 上写的名字：会话选了的；没选就是模型表里的默认；表还没到写「模型」。写的都是模型名本身
 *  （base.js 的 _hgModelName）——带着供应方标识的写法不上面。 */
export const modelText = (model, models) => _hgModelName(model) || _hgModelName(models && models.default) || '模型';
/** 拼进 HTML 串的文字转义（与 core/util.js 的 esc 同一套；这里不依赖那个模块——它顶层碰界面）。 */
export const escText = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

/** 项目目录 chip 上写的字：目录的最后一段；没选就是「选择项目」。 */
export const projText = (cwd) => (cwd ? (String(cwd).split(/[\\/]/).pop() || cwd) : '选择项目');
/** 引用条：谁说的、原文（悬浮提示里给全文）、写在条上的那句——正文里的空白压成单个空格，超过 60 个字截断。 */
export function quoteView(quote) {
  if (!quote) return null;
  const text = String(quote.text || '');
  const brief = text.replace(/\s+/g, ' ').trim();
  return { who: quote.who, text, label: quote.who + '：' + (brief.length > 60 ? brief.slice(0, 59) + '…' : brief) };
}
/** 附件缩略图的地址：走只读路由，不直接拿本地路径当图片地址（http 页面加载不了盘符路径）。路径里带分隔线的按整条路径
 *  回源——拖进来的图片是磁盘绝对路径，按文件名查上传目录会 404；上传 / 贴图来的按文件名。 */
export const attUrl = (a) => {
  const p = String((a && a.path) || '');
  return '/api/harness/file?' + (/[\\/]/.test(p) ? 'path=' + encodeURIComponent(p) : 'name=' + encodeURIComponent(p));
};

/** 排队账本按会话分桶的键：还没建会话（新会话里排的话）落在 _new 这一桶。账本的读写（sessions.js 的 queueOf / setQueue /
 *  dropQueue）与画它的组件都从这里取，别处不再各写一份这个字面量。 */
export const queueKey = (sid) => sid || '_new';

/** 排队条目写在条上的字：正文里的空白压成单个空格；带了附件的在后面写「附件×N」（事件路径入列的条目只有 att 计数，
 *  POST 乐观条目才有完整数组）；超过 60 个字截断。没有字返回空串——画的时候写「（空）」。 */
export function queueText(it) {
  let t = String((it && it.text) || '').replace(/\s+/g, ' ').trim();
  if (!it) return t;
  const nAt = ((it.images || []).length + (it.files || []).length) || (it.att || 0);
  if (nAt) t = (t ? t + ' ' : '') + '附件×' + nAt;
  return t.length > 60 ? t.slice(0, 59) + '…' : t;
}

/** 拖动排序的落点。rects 是各条目此刻的矩形（按顺序），clientY 是指针的纵坐标：指针在某一条的中线之上，就插到它前面
 *  （target = 那条的下标，after = false）；过了某条的中线、还没到下一条的中线，就插到它后面（target = 那条的下标 + 1，
 *  after = true）；全在下面就是末尾（target = 条数）。target 是「插在第几项之前」的下标，被拖的那条还没拿走时算的。 */
export function dropTarget(rects, clientY) {
  let target = rects.length;
  let after = false;
  for (let k = 0; k < rects.length; k++) {
    const r = rects[k];
    if (clientY < r.top + r.height / 2) { target = k; after = false; break; }
    target = k + 1; after = true;
  }
  return { target, after };
}

/** 松手之后被拖的那条落在哪个下标：从 i 拿走之后，原来排在它后面的目标左移一位；夹在 0 到 n - 1 之间（n 是拿走之前的条数）。 */
export function dropTo(i, target, n) {
  const to = target - (target > i ? 1 : 0);
  return Math.max(0, Math.min(n - 1, to));
}

/** 这一桶排队此刻的样子：各条目的 id 按顺序连起来。拖动排序按下时记一份、松手时比对，对不上就不提交。比条数严——
 *  服务端的帧先删一条又补回一条时条数复原，记着的下标却已经指到别的条目上；比引用松——状态帧带全量队列把同一份内容
 *  重发一遍（换了数组、内容没变）不打断正在进行的拖动。没有 id 的条目（只有服务端下发的条目缺 id 时才会出现）按文字认。 */
export function queueSig(list) {
  let s = '';
  for (let k = 0; k < (list ? list.length : 0); k++) {
    const it = list[k];
    s += ((it && it.id) || ('~' + ((it && it.text) || ''))) + '\u0001';
  }
  return s;
}

// ---- 弹层与输入框衬底的视图模型 ----

/** 模型菜单（多方案并存）：后端按方案分组，这里一组一项组头加它的模型；后端没给分组（没有方案、只有手填的 settings.json）
 *  时平铺成没有名字的一组。每一行 { id, conn, on, win, def, vision }：conn 是它属于哪个方案（平铺时是空串）；on 是「当前在用」——
 *  同名模型好几家都有，只有会话用的那一家的那一行算（判法是 base.js 的 _hgModelIsCurrent）；win 是窗口标签（读不到是空串）；
 *  def 是不是默认；vision 是不是支持图片输入（菜单里打「视觉」标签）。groups 是空数组 = 模型表没读到。
 *  multi = 不止一个方案（要画组头）。cur 是会话当前模型：比的是模型名本身（base.js 的 _hgModelName），
 *  带着供应方标识的写法照样认得出来是哪一行。 */
export function modelMenuView(models, cur, vendor) {
  const now = _hgModelName(cur);
  const groups = ((models && models.groups) || []).filter((g) => (g.models || []).length);
  if (!groups.length) {
    const flat = ((models && models.models) || []).map((m) => ({ id: m, conn: '', on: m === now, win: '', def: m === _hgModelName(models.default), vision: false }));
    return { multi: false, groups: flat.length ? [{ name: '', active: false, models: flat }] : [] };
  }
  return {
    multi: groups.length > 1,
    groups: groups.map((g) => ({
      name: g.name, active: !!g.active,
      models: g.models.map((m) => ({
        id: m.id, conn: g.name,
        on: _hgModelIsCurrent(groups, g.name, m.id, cur, vendor || ''),
        win: _hgWinTag(m.ctx), def: !!m.default, vision: !!m.vision,
      })),
    })),
  };
}

/** 输入框衬底的高亮：把这句话切成一段段，标出哪几段要衬底色。files 是 @ 引用过的文件路径、agents 是
 *  @ 提及过的子代理名（用户拍板「@ 子代理提及……只插标记显示，不直达不派发」——它只是消息文本里的
 *  一个记号，发出去就是纯文本）——两个表合成一个正则，长的先匹配，短的路径先把长的切碎就对不上了。
 *  返回 [{ t, k }]：t 是原文的一段，k 是 'file' | 'agent' | ''。 */
export function overlaySegs(text, files, agents) {
  const str = String(text || '');
  const marks = [
    ...(files || []).map((p) => [String(p), 'file']),
    ...(agents || []).map((p) => [String(p), 'agent']),
  ].sort((a, b) => b[0].length - a[0].length);
  if (!str) return [];
  if (!marks.length) return [{ t: str, k: '' }];
  const quote = (p) => p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  // 同名记号（路径与子代理名撞了）先出现的为准（files 在前），后出现的类别不覆盖
  const table = new Map();
  marks.forEach(([p, k]) => { if (!table.has(p)) table.set(p, k); });
  const re = new RegExp('(' + marks.map(([p]) => quote(p)).join('|') + ')', 'g');
  const out = [];
  str.split(re).forEach((p) => { if (p) out.push({ t: p, k: table.get(p) || '' }); });
  return out;
}

/** @ 引用下拉里的行：子代理候选在前（用户拍板「@ 子代理提及」），文件在后。项上的 mi 是它在表里的
 *  下标（键盘选中与点选都认它）；子代理的项带 kind，画的时候给「子代理」徽标。 */
export function mentionItems(m) {
  const files = (m && m.files) || [];
  return files.map((f, i) => ({
    mi: i, name: f.name,
    sub: f.agent ? (f.desc || '子代理') : f.path,
    kind: f.agent ? 'agent' : 'file',
  }));
}

/** @ 之后这一拍下拉里该有的候选：子代理（名字含 query 的，启用的才提——停用的派不出活）在前、
 *  文件在后。defRows 是管理页清单里的自定义定义（[{name, desc, disabled, scope}]）；files 是后端
 *  文件搜索的应答行，后端已按它的口径搜过，前端原样透传（名字里没有 query 的文件也是合法的
 *  结果——按名字再滤一遍会错杀）。 */
export function mentionCandidates(defRows, files, query) {
  const q = String(query || '').toLowerCase();
  const hit = (s) => !q || String(s || '').toLowerCase().includes(q);
  const agents = (defRows || [])
    .filter((d) => d && !d.disabled && hit(d.name))
    .map((d) => ({ name: d.name, agent: true, desc: d.desc || '' }));
  return agents.concat((files || []).filter(Boolean));
}

/** MCP 弹层「最近调用」的行：最多 20 条、新的在上；ts 是秒级时间戳，写成时:分:秒。 */
export function mcpCallRows(calls) {
  return (calls || []).slice(-20).reverse().map((c) => ({
    ts: new Date(c.ts * 1000).toTimeString().slice(0, 8), tool: c.tool, args: c.args || '', ok: !!c.ok,
  }));
}

/** MCP 弹层的数据：后端在不在、后端地址、已注册的工具、最近调用。接口没给可用数据时返回 null（弹层接着写「检测中…」）。 */
export function mcpInfoView(j) {
  if (!j || !j.ok) return null;
  return {
    on: !!j.backend_url, url: j.backend_url || '—（endpoint.json 未找到）',
    tools: j.tools || [], calls: mcpCallRows(j.recent_calls),
  };
}

// ---- 模态与容量卡的视图模型 ----

/** 子代理模型模态（多方案并存：每个方案一份子代理模型）。init 是后端 /api/harness/subagent_model 的应答；picked 是入口
 *  给的方案名（没给时后端按会话算、在 name 里带回）；dfltName 是默认方案的名字；vendors 是全部方案名。
 *  vendors 只在不止一个方案时才有（面板顶部的「方案」下拉），第一项的值用默认方案的名字而不是空串——入口那里的空串表示
 *  「按当前会话判」，在别的方案的会话里选它等于没选。curTxt 是「当前」那一句：指定了就说指定的是什么，不在这一家表里的
 *  如实说实际按哪个派发。 */
/** 迁移账上一条记录的说法（子代理面板「从 Claude 时代迁过来的定义」那一块）。d 是 /subagent_model 的
 *  legacy_defs 里的一条，dir 是定义目录。要把「原来写的什么、现在算什么、没迁成的怎么办」一句说清：
 *  用户在 Claude 时代写的定义迁过来之后改了样子，不说的话他不知道自己的定义现在指着哪个模型。 */
export function legacyText(d, dir) {
  const wrote = d.source_model == null ? '原来没写模型' : '原来写的是 ' + d.source_model;
  // 钉上的模型带着导入时补的档位（指定了具体模型的定义必须带着档位，基座才肯派它）
  const pin = d.profile ? '方案「' + d.profile + '」的 ' + (d.model_id || '')
    + (d.level ? '，' + (THINKS[d.level] || d.level) + '档' : '') : '';
  switch (d.status) {
    case 'kept': return wrote + '；迁不了：' + (d.why || '解析不出模型') + '。已原样导入，按跟随主会话的模型走；要指定模型，改它的 model 行';
    case 'failed': return wrote + '；导入没成：' + (d.why || '原因不明') + '。可以手动把 ' + (d.source || '旧的那一份') + ' 放到 ' + (dir || '定义目录');
    case 'skipped_exists': return wrote + '；这边已经有同名的定义，旧的那份没导入（现有的那一份不动）';
    case 'absent': return wrote + '；钉在' + pin + '。没有这个模型的方案里派它起不来，可以改成跟随当前模型';
    case 'user_edited': return wrote + '；model 行你改过，不再跟着会话的方案走';
    case 'projected': return wrote + '；钉在' + pin + '，每条会话启动时校正成它自己方案的同一个模型';
    default:
      if (d.kind === 'model') return wrote + '；钉在' + pin + '，下一条会话启动时校正成它自己方案的同一个模型';
      if (d.kind === 'fixed') return wrote + '；是基座认的具体写法，原样导入';
      return wrote + '，跟随主会话的模型；已原样导入';
  }
}

/** 子代理面板里「从 Claude 时代迁过来的定义」那一块的视图模型（没迁过 rows 是空数组，面板不画）。
 *  每行 { type, file, text, bad }：text 是 legacyText 的说法；bad 是迁不了 / 导入没成 / 这家方案没有
 *  它的那几类。ok 是这份账读没读出来——没读出来要说一声，不然看着像没迁过。 */
export function legacyView(init) {
  const src = init || {};
  const dir = src.legacy_dir || '';
  const rows = Array.isArray(src.legacy_defs) ? src.legacy_defs : [];
  return {
    ok: src.legacy_ok !== false, dir,
    rows: rows.map((d) => ({ type: d.name || d.file, file: d.file, text: legacyText(d, dir),
      bad: ['kept', 'failed', 'absent'].includes(d.status) })),
  };
}

export function subagentView(init, picked, dfltName, vendors) {
  const scoped = init.is_default === false;
  const models = init.models || [];
  const cur = init.chosen || '';
  const ms = models.slice();
  if (cur && !ms.includes(cur)) ms.push(cur);   // 配置值不在当前方案表也保留可选项
  // 留空时会用的（后端 fallback）：方案快照自带的子代理档位；空 = 跟随主会话模型。
  // 指定了的时候 subagent 就是指定值，不能拿它当「留空后的值」
  const fb = String(init.fallback || '').trim();
  const resolved = String(init.subagent || '').trim();
  const bare = (m) => String(m || '').split('[')[0].trim();
  const curTxt = cur
    ? '指定 ' + cur + (resolved && bare(resolved) !== bare(cur) ? '，实际按 ' + resolved + ' 派发' : '')
    : (fb ? '没指定，用方案自带的 ' + fb : '没指定，跟随主会话模型');
  const others = (vendors || []).filter((n) => n !== dfltName).map((n) => [n, n]);
  const list = [[dfltName || '', dfltName ? '默认方案 · ' + dfltName : '默认方案']].concat(others);
  // 定义文件里表外模型名的子代理（后端单列）：显示「模型（不可用）」与「改成跟随当前模型」按钮
  const invalidDefs = (init.invalid_defs || []).map((d) => ({
    type: d.type, model: d.model, label: d.model + '（不可用）',
  }));
  return {
    scoped, scopeName: init.name || '', cur,
    options: [{ id: '', text: '默认（' + (fb || '跟随主会话模型') + '）' }].concat(ms.map((m) => ({ id: m, text: m }))),
    vendors: list.length > 1 ? list.map(([id, text]) => ({ id, text })) : [],
    viewing: picked || init.name || dfltName || '',
    curTxt, defaultModel: init.default_model || '未设置',
    invalidDefs,
    legacy: legacyView(init),
  };
}

/** 容量卡上的数写成什么样子：百万 / 千带一位小数，不到一千取整。 */
export const ctxCardFmt = (n) => (n >= 1000000 ? (n / 1000000).toFixed(1) + 'M'
  : n >= 1000 ? (n / 1000).toFixed(1) + 'K' : String(Math.round(n)));

// 空态的那一句：后端说不出占比时为什么（zcode_context_breakdown 的 why）
const EMPTY_NOTE = {
  not_running: '发送一条消息后可看',
  unsupported: '当前基座版本不支持占比',
  failed: '占比暂时读不到',
};

/** 「估算占比」这一块写什么。bd 是后端 /ctx_breakdown 的应答：没给 → null，整块不出；state 不是 ok → 只有空态那一句；
 *  拿到了 → parts 照后端给的次序（占比降序），是预演相时另带一句。只整形不改数：占比、合计 100、0 值不出现
 *  都在后端定好，这里不再算一遍。 */
export function ctxPartsView(bd) {
  if (!bd || typeof bd !== 'object') return null;
  if (bd.state !== 'ok') return { note: EMPTY_NOTE[bd.why] || EMPTY_NOTE.failed, parts: null };
  return {
    note: bd.phase === 'draft-preview' ? '预估下一次请求' : '',
    parts: (bd.parts || []).map((p) => ({
      id: p.id, label: p.label, pct: p.pct + '%', items: p.items || [],
    })),
  };
}

/** 上下文容量卡（仿 ZCode）。总量、百分比与红条只显示 API 实报的真数；分类占比是另一路数——基座对自己上下文组成的估算
 *  （用户拍板「按推荐」：总量条仍实报，下面另加一条标明「估算占比」的分段条），两路各画各的、不互相换算：估算值是实报的
 *  两倍多，拿它去对总量条上的数没有意义。ring 是 { used, max }（max = 0 是分母还不知道），base 是这个会话方案的压缩线，
 *  busy 是回合在不在跑，tps 是速度与缓存统计 { last, avg, all, sub, hit, liveToks, ttft, live, liveAt }，bd 是占比那一份（没有就给 null）。
 *  last 是最近回合速率（output_tokens ÷ 纯生成窗口，工具等待不计入；没有流式时间才退回整轮时长），
 *  avg 是全会话加权均速，ttft 是最近回合首字延迟毫秒；live 是流式期按滑动窗估算的 tok/s（每秒上下的字数按
 *  校准过的 chars/token 换算），liveAt 是推这一帧时的时间戳——停更超 2 秒就算过期（工具执行 / 请求间隔里
 *  不算速度），显示回「思考中…」。now 缺省取 Date.now()（用例注入固定值）。
 *  waiting 是此刻在等什么（取法见 ctxWaitKind）：'hold' 等后台子代理（只有旧盘面事件流重放时会出现——新回合主链 result 到即收尾、
 *  不再进 hold）、'ask' 等用户回答交互提问。这两种时候回合
 *  还在跑（busy）而模型并没有在想——主链已经出了 result、流式帧停了——第一行写等待，不写「思考中…」/「生成中」；
 *  没给（undefined / ''）就当没在等，照 liveAt 的时效写。
 *  百分比与红条只按已进入上下文的 used 算，与圆环、胶囊同口径：生成中的估值要等下一轮请求才变成 input，
 *  混进分母会让忙碌期恒虚高——它只在下方旁注里给一行。分母未知时不出百分比：回落一个假分母会画出假 100% 红条。
 *  判色与圆环统一用四舍五入的档；显示用向下取整，99.5% 不能看起来像 100%。 */
const LIVE_FRESH_MS = 2000;
export function ctxCardView(ring, base, busy, tps, now, waiting, bd) {
  const r = ring || {}, t = tps || {};
  const est = (busy && t.liveToks) || 0;
  const used = Math.max(0, r.used || 0);
  const max = r.max > 0 ? r.max : 0;
  // 取到两位小数：这个数会原样写进进度条的宽度，除出来的长尾小数没有意义
  const pct = max > 0 ? Math.min(100, Math.round(used / max * 10000) / 100) : 0;
  const band = Math.round(pct);
  const bits = [];
  if (busy) {
    const waitLine = waiting === 'hold' ? '等待后台任务' : waiting === 'ask' ? '等待你的回答' : '';
    if (waitLine) {
      bits.push(waitLine);
    } else {
      const at = now === undefined ? Date.now() : now;
      const fresh = t.live > 0 && t.liveAt > 0 && at - t.liveAt <= LIVE_FRESH_MS;
      bits.push(fresh ? '生成中（实时估算）' + t.live + ' tok/s' : '思考中…');
    }
  }
  if (t.last) bits.push('最近 ' + t.last + ' tok/s');
  if (t.avg) bits.push('均速 ' + t.avg + ' tok/s');
  if (t.ttft > 0) bits.push('首字 ' + (t.ttft / 1000).toFixed(1) + 's');
  if (t.all) bits.push('累计输出 ' + ctxCardFmt(t.all));
  if (t.sub) bits.push('子代理 ' + ctxCardFmt(t.sub));
  return {
    used, max, pct,
    head: max > 0 && used > 0 ? ctxCardFmt(used) + '/' + _hgWinTag(max) + '（' + Math.floor(pct) + '%）'
      : max > 0 ? '首轮回复后统计' : '等待窗口 · 分母将由后端补',
    barCol: band >= 95 ? 'var(--neon-red, #e06c75)'
      : band >= _hgWarnPct(max, base) ? 'var(--neon-orange, #d29922)' : 'var(--accent)',
    parts: ctxPartsView(bd),
    hit: t.hit > 0 ? t.hit + '%' : '—',
    bits: bits.join(' · '),
    est: est > 0 ? '生成中 +' + ctxCardFmt(est) + '（估值，不计入上方）' : '',
  };
}

/** 容量卡此刻在等什么（ctxCardView 的 waiting）：hold 是旧盘面留下的大回合保活旗（后台子代理在飞时老事件流才带），asks 是当前会话的提问卡——
 *  没答完、也没被收走的那一张说明模型正阻塞着等用户回答。两样同时在时等回答在前：那是用户此刻做得了的事，
 *  写「等待后台任务」会让人白等。返回 'hold' | 'ask' | ''（没在等）。 */
export function ctxWaitKind(hold, asks) {
  if ((asks || []).some((c) => c && !c.done && !c.leaving)) return 'ask';
  return hold ? 'hold' : '';
}
