// 会话流里的文案与时刻：时长怎么写、回合头与工具行各状态叫什么。纯函数。
// 这一层不引 flow 里的别的模块（model 与 toolmeta 都引它）：几个模块共用的时刻解析放这儿。

/** 行上的时刻：毫秒数或时间字符串都认；读不出来给 0。 */
export function toMs(v) {
  if (typeof v === 'number') return v;
  if (!v) return 0;
  const n = Date.parse(v);
  if (n > 0) return n;
  const num = Number(v);
  return num > 0 ? num : 0;
}

/** 回合已经用了多久：进行中吃到此刻，已结束取头上的权威工时（没有就按起止时刻算）。 */
export function elapsedMs(unit, now) {
  if (unit.running && unit.startedAt) {
    return Math.max(unit.activeMs, Math.max(0, now - unit.startedAt));
  }
  if (unit.activeMs > 0) return unit.activeMs;
  return (unit.endedAt && unit.startedAt) ? Math.max(0, unit.endedAt - unit.startedAt) : 0;
}

// 时长写成「3 分 12 秒」「1 时 2 分」：按天 / 时 / 分 / 秒拆开，只写不是零的段、最多两段；不足一秒按一秒算
// （进行中的回合头一秒跳一次，不能开头几秒一直是 0）。
export function durationText(ms) {
  let s = Math.round((ms || 0) / 1000);
  if (ms > 0 && s < 1) s = 1;
  const d = Math.floor(s / 86400);
  s -= d * 86400;
  const h = Math.floor(s / 3600);
  s -= h * 3600;
  const m = Math.floor(s / 60);
  s -= m * 60;
  const parts = [];
  if (d) parts.push(d + ' 天');
  if (h) parts.push(h + ' 时');
  if (m) parts.push(m + ' 分');
  if (s) parts.push(s + ' 秒');
  return parts.length ? parts.slice(0, 2).join(' ') : '0 秒';
}

/** 工具行的状态词：只写还在跑的和出了事的，做完的不写（用户拍板「已执行也去掉吧，zcode也没有这个
 *  东西」）。子代理行在的时候以它为准——派出去的回执早就让工具行成了「成功」，真没完的是子代理。 */
export function toolStatusText(row, sub) {
  if (sub) {
    if (sub.status === 'running') return '执行中';
    if (sub.status === 'failed') return '执行失败';
    if (sub.status === 'cancelled') return '已停止';
    return '';
  }
  const s = row.status;
  if (s === 'running' || s === 'streaming_input') return '执行中';
  if (s === 'error') return '执行失败';
  if (s === 'cancelled') return '已停止';
  return '';
}

/** 思考行的类别词：还在想「正在思考」，想完了「思考」。 */
export function thinkWord(streaming) {
  return streaming ? '正在思考' : '思考';
}

/** 想完了跟在「思考」后面的时长：知道秒数写「持续了 N 秒」，估不出来写「持续了几秒」。思考行永远带时长
 *  （用户拍板「思考时间没有了」「zcode有的」）。估不出来的很常见：思考和紧跟着的工具调用出自同一条消息，
 *  时刻相同。 */
export function thinkDuration(ms) {
  return ms > 0 ? '持续了 ' + Math.max(1, Math.ceil(ms / 1000)) + ' 秒' : '持续了几秒';
}

/** 思考流出中，头部跟着显示的那一行：最后一个非空行（照 ZCode）。从末尾往回找，不切整段文本——
 *  流出的时候一秒要算几十遍。 */
export function thinkLine(text) {
  const t = String(text || '');
  let end = t.length;
  while (end > 0) {
    const cut = Math.max(t.lastIndexOf('\n', end - 1), t.lastIndexOf('\r', end - 1));
    const line = t.slice(cut + 1, end).trim();
    if (line) return line;
    end = cut;
  }
  return '';
}

/** 摘要这一拍算不算「换了行」：新的一行是接着上一行往下写的（同一行长了一点）就不算。逐字流出的一整段思考常常没有
 *  换行符，每一拍都是同一行长了一点；当换行去滚的话，同一句话一直在上下跳（用户报「收起状态的思考打字效果会一直
 *  重复首行，不停的跳动」）。 */
export function sameLineGrew(prev, next) {
  return prev !== '' && next.length > prev.length && next.startsWith(prev);
}

/** 这一行此刻用了多久：有始有终用行上的，还在跑吃到此刻。 */
export function rowElapsedMs(row, now) {
  const s = toMs(row.startedAt);
  if (!s) return 0;
  const e = toMs(row.endedAt);
  return (e > s) ? e - s : Math.max(0, now - s);
}

export function baseName(p) {
  const s = String(p || '');
  return s.split(/[\\/]/).pop() || '';
}

/** 团队通知这一行写什么：「团队通知 · 摘要」。摘要是去掉「[团队] 」前缀后的第一行（通知没有 <summary> 标签），
 *  空白压成单行，超过 80 字截断——它是哪个成员完成了什么，不写出来看不出这一回合是谁叫醒的。全文在悬浮里。 */
export function teamNoteLine(text) {
  const sum = String(text || '').replace(/^\s*\[团队\]\s*/, '').split(/\r?\n/)[0].replace(/\s+/g, ' ').trim();
  return '团队通知' + (sum ? ' · ' + (sum.length > 80 ? sum.slice(0, 80) + '…' : sum) : '');
}

/** 压成一行：换行与连续空白收成一个空格，超长截断。 */
export function oneLine(s, n) {
  const t = String(s || '').replace(/\s+/g, ' ').trim();
  if (!n || t.length <= n) return t;
  return t.slice(0, n) + '…';
}

/** 截到前 n 个字符。按字符数（码点）算、不按码元：占两个码元的字符（增补平面的 emoji 等）正好跨在第 n 个
 *  码元上时，按码元切会剩半个——悬空的高代理在界面上显示成替换符。后端的截断（Python 的切片）按的就是字符，
 *  这里同口径，两端截出来的是同一段文字。 */
export function clipChars(s, n) {
  s = String(s == null ? '' : s);
  if (s.length <= n) return s;                 // 码元数都没超，字符数更不会超
  const chars = Array.from(s);
  return chars.length <= n ? s : chars.slice(0, n).join('');
}

// 回合刚起跑、AI 一个字还没说的时候运行指示写的话：按回合已经跑了多久轮换（用户拍板「活泼文案轮换，
// 每轮独立」）。每条回合从第一句起、按时间取，同一个时刻同屏只有一个回合在跑，不会出现两处各说各的
export const PLACEHOLDERS = ['AI 正在思考中…', 'AI 正在翻阅资料…', 'AI 正在敲代码…',
  'AI 正在整理思路…', 'AI 正在细细品你的话…', 'AI 正在路上狂奔…',
  'AI 正在灵光乍现…', 'AI 马上就好了…'];
const PH_MS = 3500;

/** 此刻该写哪一句占位。 */
export function placeholderText(elapsed, idx) {
  return PLACEHOLDERS[(Math.floor((elapsed || 0) / PH_MS) + (idx || 0)) % PLACEHOLDERS.length];
}

const pad2 = (n) => (n < 10 ? '0' : '') + n;

/** 正文完成时刻怎么写：当天只写时刻，昨天带「昨天」，同年带月日，跨年带年份。 */
export function timeLabel(ms, now) {
  if (!ms) return '';
  const d = new Date(ms);
  if (isNaN(d.getTime())) return '';
  const t = pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(new Date(now)) - day(d)) / 86400000);
  if (diff <= 0) return t;
  if (diff === 1) return '昨天 ' + t;
  const md = (d.getMonth() + 1) + '/' + d.getDate();
  return d.getFullYear() === new Date(now).getFullYear() ? md + ' ' + t : d.getFullYear() + '/' + md + ' ' + t;
}
