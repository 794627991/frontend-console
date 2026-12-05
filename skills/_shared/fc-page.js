'use strict';
// 页面对象：pdf 技能的三个脚本（html2pdf-next.js / html2poster.js /
// cover_validate.js）用它打开本地 HTML、执行函数、导出 PDF。
//
// 用户决策 D14：不随包带独立的浏览器内核，复用 Electron 壳的。这三个脚本原本
// 各自拉起浏览器，现在每个方法换成一次到后端的往返：后端经 SSE 把调用推给主
// 界面，主界面转给壳，壳在自己的隐藏窗口里执行（设计 6.7）。
//
// 用法：
//   const { launchPage } = require(process.env.FC_SKILLS_DIR + '/_shared/fc-page.js');
//   const page = await launchPage({ viewport: { width: 720, height: 1200 } });
//   await page.goto('file://' + absIn, { waitUntil: 'networkidle' });
//   const h = await page.evaluate(() => document.body.scrollHeight);
//   await page.pdf({ path: absOut, printBackground: true });
//   await page.close();
//
// 只在工具的 AI 会话里能用：后端地址与本轮的令牌由工具注入环境变量
// （FC_BACKEND_URL / FC_DOC_TOKEN，设计 6.8.3）。别的进程没有令牌，后端会拒。

const http = require('http');
const https = require('https');
const path = require('path');
const { fileURLToPath } = require('url');

const BASE = (process.env.FC_BACKEND_URL || '').replace(/\/+$/, '');
const TOKEN = process.env.FC_DOC_TOKEN || '';
// 与 MCP 进程同一个自家标记（src/mcp_server.py 的 _SELF_UA）
const UA = 'SerialConsoleProWebView/1';

// 各步骤等后端的上限（毫秒）。后端那边另有自己的超时（等前端回传），这里比它
// 略长。按方法分开给（2026-11-30 自审 S-13：原来一个 T_CALL 管所有 call，
// evaluate、pdf 在后端没响应时也要干等 130 秒才报错）
const T_OPEN = 40000;      // 后端 25 秒
const T_GOTO = 60000;      // 后端 35 秒
const T_EVAL = 20000;      // 后端 15 秒
const T_PDF = 70000;       // 后端 65 秒
const T_TAG = 30000;       // 后端 25 秒
const T_VIEW = 20000;      // 后端 15 秒
const T_CLOSE = 30000;     // 后端 15 秒
// waitForFunction：后端是「参数 + 15 秒」，这里是「参数 + 20 秒」
const T_WAIT_EXTRA = 20000;
// 别的 AI 会话正占着时最多排这么久的队（设计 6.7.3 串行；自审 S-16：原来第二个
// 会话立刻失败）。两个环境变量只给测试用（把排队缩短），正常运行不设
const T_QUEUE = Number(process.env.FC_PAGE_QUEUE_MS) || 30000;
const QUEUE_RETRY_MS = Number(process.env.FC_PAGE_RETRY_MS) || 2000;

class PageError extends Error {
  constructor(msg, code) {
    super(msg);
    this.name = 'PageError';
    this.code = code || 'page_error';
  }
}

/** POST 一个 JSON 对象到后端，解析 JSON 响应。非 2xx 抛 PageError（带后端的中文 err）。 */
function post(route, body, timeoutMs) {
  return new Promise((resolve, reject) => {
    if (!BASE || !TOKEN) {
      reject(new PageError(
        '缺少 FC_BACKEND_URL / FC_DOC_TOKEN：网页转 PDF 只能在工具的 AI 会话里用'
        + '（由工具启动 AI 时注入）', 'no_env'));
      return;
    }
    let u;
    try { u = new URL(BASE + route); } catch (_) {
      reject(new PageError('FC_BACKEND_URL 不是合法的地址：' + BASE, 'bad_env'));
      return;
    }
    const mod = u.protocol === 'https:' ? https : http;
    const data = JSON.stringify(body || {});
    const req = mod.request({
      protocol: u.protocol, hostname: u.hostname, port: u.port,
      path: u.pathname + u.search, method: 'POST',
      headers: {
        'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(data),
        'X-FC-Token': TOKEN, 'User-Agent': UA,
      },
    }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8');
        let j = null;
        try { j = JSON.parse(text); } catch (_) { /* 不是 JSON：下面按原文报 */ }
        if (res.statusCode >= 200 && res.statusCode < 300 && j && j.ok) {
          resolve(j);
          return;
        }
        const err = (j && j.err) ? j.err : (text.slice(0, 200) || ('HTTP ' + res.statusCode));
        reject(new PageError(err, (j && j.code) || ('http_' + res.statusCode)));
      });
    });
    req.setTimeout(timeoutMs || 90000, () => {
      req.destroy(new PageError('后端 ' + timeoutMs + ' 毫秒没有响应', 'timeout'));
    });
    req.on('error', (e) => reject(e instanceof PageError ? e
      : new PageError('连不上后端（' + BASE + '）：' + e.message, 'connect')));
    req.end(data);
  });
}

/** 函数或表达式字符串 → 源码。三个脚本传进来的多数是函数字面量，原样序列化；
 *  cover_validate.js 有一处传的是拼好的表达式字符串（原渲染器也接受这种用法），
 *  包成箭头函数发过去；不是合法表达式的在这里就拒绝。 */
function fnSrc(fn, method) {
  if (typeof fn === 'string') {
    if (!fn.trim()) throw new PageError(method + '：表达式不能为空', 'bad_args');
    // 拼错的表达式在这里就拒绝：只编译不执行地检查一遍，免得白跑一趟往返、
    // 最后拿到一句「页面里的错误」
    try { new Function('return (' + fn + ')'); }
    catch (_) {
      throw new PageError(method + '：表达式字符串不是合法的 JavaScript：' + fn.slice(0, 80), 'bad_args');
    }
    return '(() => (' + fn + '))';
  }
  const s = String(fn);
  if (typeof fn !== 'function') {
    throw new PageError(method + '：第一个参数必须是函数', 'bad_args');
  }
  // 是不是能编译的函数源码，用编译来判（只编译不执行）。靠正则认开头会漏掉
  // 参数带默认值的箭头函数 `(a = f()) => a`、对象方法简写、.bind() 过的函数
  // （2026-11-30 自审 S-9）
  try { new Function('return (' + s + ')'); }
  catch (_) {
    throw new PageError(method + '：第一个参数无法当作函数源码', 'bad_args');
  }
  return s;
}

/** 建一个 page。只实现三个脚本用到的方法，外加 setViewportSize。 */
function makePage(viewport) {
  let sessionId = '';

  // 建会话的接口要一个已存在的文件；launchPage 时脚本还没给出，所以放到
  // 第一次 goto 再建。在那之前调用别的方法一律报错，别让脚本悄悄操作上一个页面
  const ensure = () => {
    if (!sessionId) throw new PageError('页面还没打开：先 page.goto(地址) 再操作', 'no_session');
    return sessionId;
  };
  const T_BY_METHOD = { evaluate: T_EVAL, pdf: T_PDF, addScriptTag: T_TAG,
                        addStyleTag: T_TAG, setViewportSize: T_VIEW };
  const call = (method, args, timeout) => post('/api/doc/page/call',
    { session_id: ensure(), method, args }, timeout || T_BY_METHOD[method] || T_GOTO);

  return {
    /** 打开本地 HTML。waitUntil 的 'networkidle' 由壳近似（加载完成后静默 500ms，
     *  再等字体）；别的取值也按这个处理——壳返回时页面一定是稳定的。 */
    async goto(url) {
      const u = String(url || '');
      let file = '';
      try { file = u.startsWith('file://') ? fileURLToPath(u) : ''; } catch (_) { file = ''; }
      if (!file || !/\.(html?|htm)$/i.test(file)) {
        throw new PageError('goto 只支持本地 .html / .htm 的 file:// 地址：' + u.slice(0, 120),
                            'bad_url');
      }
      if (!sessionId) {
        const deadline = Date.now() + T_QUEUE;
        for (;;) {
          try {
            const r = await post('/api/doc/page/open',
              { input: path.resolve(file), viewport: viewport || {} }, T_OPEN);
            sessionId = r.session_id;
            break;
          } catch (e) {
            // 另一个 AI 会话正占着：排一会儿队再试（后端 120 秒没调用会自动放）
            if (e.code === 'busy' && Date.now() < deadline) {
              await new Promise((res) => setTimeout(res, QUEUE_RETRY_MS));
              continue;
            }
            // 建会话失败时后端那边可能已经把窗口建起来了（加载到一半、或刚超时）。
            // 补发一条不带 session_id 的 close，让它把本会话名下的页面一并收掉
            // （2026-11-30 自审 S-12）；close 吞错，收不掉还有空闲回收兜底
            if (e.code !== 'busy' && e.code !== 'no_env' && e.code !== 'bad_env'
                && e.code !== 'bad_token') {
              try { await post('/api/doc/page/close', {}, T_CLOSE); } catch (_) { /* 上面已说 */ }
            }
            throw e;
          }
        }
        return null;
      }
      await post('/api/doc/page/call', { session_id: sessionId, method: 'goto', args: [u] },
                 T_GOTO);
      return null;
    },

    /** 把函数转成源码发过去执行，返回结果。函数原样序列化，一行都不用改。 */
    async evaluate(fn, arg) {
      const args = [fnSrc(fn, 'evaluate')];
      if (arguments.length >= 2) args.push(arg === undefined ? null : arg);
      return (await call('evaluate', args)).value;
    },

    /** 导出 PDF 并写到 opts.path。 */
    async pdf(opts) {
      const o = opts || {};
      const r = await call('pdf', [o]);
      // 壳没映射的导出选项（scale、pageRanges…）静默不生效，在这里说一声
      if (Array.isArray(r.ignored) && r.ignored.length) {
        console.warn('[fc-page] 这些 pdf 选项在本工具里不生效，已忽略：' + r.ignored.join('、'));
      }
      return undefined;      // 脚本都带 path，Puppeteer 带路径时也返回 undefined
    },

    /** 插入外链脚本 / 样式并等它加载。加载不上返回 false，不抛错
     *  （这两处是注入 KaTeX 的 CDN 资源，离线时不可达只是告警）。 */
    async addScriptTag(a) {
      return (await call('addScriptTag', [a || {}])).value === true ? undefined : false;
    },
    async addStyleTag(a) {
      return (await call('addStyleTag', [a || {}])).value === true ? undefined : false;
    },

    /** 等条件成立。轮询在壳里做（间隔 200ms），这里只等结果。 */
    async waitForFunction(fn, opts) {
      const args = [fnSrc(fn, 'waitForFunction')];
      const o = (arguments.length >= 2 && opts && typeof opts === 'object') ? opts : {};
      args.push(o);
      const t = Number(o.timeout);
      await call('waitForFunction', args, (isFinite(t) && t >= 1 ? Math.min(t, 120000) : 30000)
                + T_WAIT_EXTRA);
      return undefined;
    },

    async setViewportSize(vp) {
      await call('setViewportSize', [vp || {}]);
      return undefined;
    },

    /** 关窗。关不成也不抛——调用方多半在 finally 里，后面的错误更要紧。 */
    async close() {
      if (!sessionId) return undefined;
      const id = sessionId;
      sessionId = '';
      try {
        await post('/api/doc/page/close', { session_id: id }, T_CLOSE);
      } catch (_) { /* 会话可能已被后端按空闲回收 */ }
      return undefined;
    },
  };
}

/** 建一个页面。viewport 可选（像素）。这一步不联网，真正建会话在第一次 goto。 */
async function launchPage(opts) {
  const vp = (opts && opts.viewport) || null;
  if (vp && !(Number.isFinite(vp.width) && Number.isFinite(vp.height))) {
    throw new PageError('viewport 需要数值的 width 与 height', 'bad_args');
  }
  return makePage(vp ? { width: vp.width, height: vp.height } : null);
}

module.exports = { launchPage, PageError };
