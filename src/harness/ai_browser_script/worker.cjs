'use strict';
/*
 * AI 浏览器脚本工具的运行器（browser_script 的执行端）：随包 node 起的一次性进程。
 *
 * 一次调用一个进程：stdin 第一行是配置（脚本原文、预算、返回值上限），之后每一行是后端对一条动作的答复；
 * stdout 每一行是一条 JSON：动作请求、日志、结束。跑完即退，不留任何状态。
 *
 * 脚本在哪跑：node:vm 的受限上下文里，只有 page / console / assert / log / 定时器。红线四条——
 *   1. 宿主的对象与函数一个都不许进沙箱：沙箱里拿得到任何一个宿主函数，顺着 .constructor 就能拿到宿主的
 *      Function，require / process / fs 全都出来。所以 page 这一套 API 整个定义在沙箱上下文里
 *      （分成几段源码在上下文里求值，见下面「沙箱里的环境」），宿主只留它交回的那一个对象。
 *      宿主往沙箱里递的**只有原始值与 JSON 字符串**：答复的结果与错误说明、中止的说明都先 JSON 化、由沙箱自己
 *      解开，沙箱要动作就往自己的 outbox 里放、宿主轮询去取，不往沙箱里塞回调。import() 被拒时交回的错也是
 *      请沙箱自己造的（在宿主这边 new 出来的错原型在宿主，脚本 catch 到它就出得去）。URL / TextEncoder 这类
 *      宿主类也因此不给。动作失败的那个错造在微任务里（脚本的续体那边）。
 *      反方向一样：沙箱交给宿主的每一条消息都是它自己序列化好的 JSON 文本，宿主不碰沙箱的对象图。
 *      同一个进程、同一个调用栈是 node:vm 改不了的事，所以宿主在它自己的调用栈上直接执行沙箱代码的时刻只留三个：
 *      脚本的同步段；错误栈的格式化（V8 的 Error.prepareStackTrace）；读一条没被接住的拒绝的说明（没 await 的动作失败
 *      之类）。格式化回调锁成沙箱自己写的一个函数（不可写、不可重配）。V8 取它的规矩：错误所属那一套 Error 上这个属性
 *      是函数就用它，不是函数就退回整个进程共用的那一个。不锁，脚本把自己写的函数设上去，运行器每读一次任何错误的
 *      stack 都会在运行器的调用栈上执行它、并把那个错误对象交给它；锁成 undefined 也不够——宿主那边谁设过，沙箱读栈时
 *      执行的就是那个函数，它交回来的宿主对象原样落到脚本手里。后两个时刻跑的只有运行器自己那几行，用的全是脚本跑
 *      起来之前记下的引用，不读对象上的取值函数——Proxy 除外：脚本把 Proxy 挂到错误对象的原型链上、或拿它当拒绝的
 *      理由，这两处读属性时它的 trap 会在运行器的调用栈上执行（实测拿不到宿主函数：读属性的只有运行器这几行，本文件
 *      与沙箱各段都是严格模式）。答复到达、中止、定时器到点这几个桥接点同样只记下原始值、把活排进沙箱的微任务，
 *      用到的内建全是脚本跑起来之前记下的原始引用（全局与原型上的同名属性脚本都改得动）。
 *      本文件必须是严格模式：V8 不经 caller / callee 交出严格模式的调用者，万一哪天又有宿主函数直接调到脚本能
 *      换掉的函数，这一条还挡着。它同时也是错误栈帧 API 的墙：Node 24.19.0 上实测，V8 从第一个严格模式函数帧起
 *      就不交出帧上的函数与 this（沙箱六段的首行同理）。那是那个版本上的行为，不是这里的防线——格式化回调已经
 *      锁死，帧对象进不了沙箱。
 *   2. 进程带 --permission 起：万一还是从 vm 里出去了，读文件、起子进程都被 Node 拒掉。这个模式下连
 *      require 同目录的兄弟文件都读不了，所以本文件必须是自足的单文件。
 *   3. 沙箱里没有网络、没有文件、没有调试口：脚本够得到的只有后端放出来的动作（CDP 仍只有后端一条路）。
 *      import() 没有模块系统可走（进程带 --experimental-vm-modules 起，脚本里的 import() 都进下面那个一律拒绝的回调；
 *      不带这个开关时 Node 自己也会拒绝，只是报的是一句英文的技术错）。
 *   4. 不追求密码学强度：node:vm 不是安全边界。目的是让「随手写个脚本裸连」第一次就报错。
 *
 * 超时：脚本在第一个 await 之前的同步代码受 runInContext 的 timeout 保护（停不下来会被打断）；之后的续体跑在
 * 事件循环里，这里打断不了——主循环每隔一会儿发一条心跳，后端在答复发出去之后过了一定的时限还收不到任何
 * 消息，就杀进程（卡住的脚本占着主循环，心跳发不出去）。
 *
 * 不 await 的动作不保证执行：脚本先结束的，还在排队的动作直接丢掉。
 *
 * node 单测直接 require 本文件的 run（见 tests/js/ai-browser-worker.test.mjs）。
 */

const vm = require('node:vm');
const readline = require('node:readline');

// 脚本包成异步函数体：顶层 await、顶层 return 都能用。HEAD 占一行，脚本的行号从 1 起（lineOffset -1）
const WRAP_HEAD = '(async function () {\n';
const WRAP_TAIL = '\n})';
const SYNC_MS = 4000;        // 第一个 await 之前的同步段最多跑这么久（毫秒）：过了按死循环打断
const PING_GAP = 200;        // 空闲等定时器时心跳的最小间隔（毫秒）

/*
 * 沙箱里的全部环境，分成六段。每一段的函数体都在 vm 上下文里求值：**只能引用自己的参数（前面几段交回的对象）
 * 和上下文自己的全局**（Object / JSON / Promise …），不许引用本文件其它任何变量——运行时那些变量不在上下文里。
 * 段与段之间只经返回值交接，传的全是沙箱自己的对象：
 *   sbBase     状态、两个错误类、参数整形
 *   sbSelector 选择器的拼法、门面、鼠标位置
 *   sbBridge   交回宿主的接力对象 fc（发动作、收答复、日志、定时器驱动、结束）
 *   sbLocator  定位器类与入口
 *   sbPage     页面对象
 *   sbEnv      沙箱的全局：page、console、assert、log、定时器、缺席全局的说明
 */
function sbBase() {
  'use strict';
  var G = globalThis;
  // 内建的原始引用，在脚本跑起来之前记下。宿主在它自己的调用栈上执行的那几段沙箱代码（setup / start 的前半、
  // reply / fatal / tick）只经这些引用去用内建：全局与原型上的同名属性脚本都改得动，直接用就等于把脚本代码
  // 塞进运行器的调用栈里执行
  var parse = JSON.parse, stringify = JSON.stringify, now = Date.now, isInt = Number.isInteger, Str = String,
    PromiseCtor = Promise, resolveP = Promise.resolve.bind(Promise), then = Promise.prototype.then,
    mapGet = Map.prototype.get, mapSet = Map.prototype.set, mapDelete = Map.prototype.delete,
    push = Array.prototype.push, splice = Array.prototype.splice, map = Array.prototype.map, join = Array.prototype.join,
    getProto = Object.getPrototypeOf, gopd = Object.getOwnPropertyDescriptor, capture = Error.captureStackTrace,
    isArray = Array.isArray;
  // 错误栈的格式化回调锁成这里写的一个（为什么不是 undefined 见文件头）。它跑在「谁读这个错误的 stack」的调用栈上，
  // 运行器读沙箱里造的错时就是运行器的调用栈：所以只用上面记下的引用，错误对象上的取值函数一概不调
  var siteToString = null;
  Error.prepareStackTrace = function (e, sites) { siteToString = sites.length ? sites[0].toString : null; return ''; };
  void new Error().stack;                                              // 此刻上下文里还没有脚本的代码：取到的只能是 V8 自己的
  // 自己的和原型上的数据属性；碰到取值函数就当没有
  function ownData(o, k) {
    for (var d; o && !d; o = getProto(o)) { d = gopd(o, k); if (d && !('value' in d)) return undefined; }
    return d ? d.value : undefined;
  }
  // 栈的首行只收得出来的说明：对象、函数转成字符串就是执行它们的代码
  function stackFormat(error, sites) {
    var name = ownData(error, 'name'), msg = ownData(error, 'message');
    var head = typeof name === 'string' && name ? name : 'Error';
    if (typeof msg === 'string' ? msg : (typeof msg === 'number' || typeof msg === 'boolean' ? Str(msg) : '')) head += ': ' + msg;
    var lines = [head];
    for (var i = 0; i < sites.length; i++) push.call(lines, '    at ' + (siteToString ? siteToString.call(sites[i]) : '<没有栈>'));
    return join.call(lines, '\n');
  }
  Object.defineProperty(Error, 'prepareStackTrace', { value: stackFormat, writable: false, configurable: false, enumerable: false });
  // 各段共享的状态。outbox：交给宿主的动作 / 日志 / 结束（每条都是沙箱里序列化好的 JSON 文本）；pending：在途的动作；
  // timers：沙箱自己的定时器表；fc：接力对象；members：定位器的成员名单（方法名写错时列出来）
  var S = { outbox: [], pending: new Map(), timers: [], seq: 0, dead: false, maxLen: 4000, budgetEnd: Infinity,
    mouseAt: null, fc: null, members: '' };
  var ACTION_MAX = 30000, FIXED_MAX = 10000, LOG_MAX = 2000;
  class BrowserError extends Error {
    constructor(message, info) {
      // 说明里只收原始值（字符串、整数）：对象一概不留——挂到脚本领得到的错误上，就是一条把别的东西带进沙箱的路
      super(message);
      this.name = 'BrowserError';
      info = info || {};
      this.code = str(info.code) || 'page';
      if (isInt(info.step)) this.step = info.step;
      if (str(info.op)) this.op = str(info.op);
      if (capture) capture(this, BrowserError);
    }
  }
  class AssertionError extends Error {
    constructor(message) {
      super(message);
      this.name = 'AssertionError';
      this.code = 'assert';
      if (capture) capture(this, AssertionError);
    }
  }
  function str(v) { return typeof v === 'string' ? v : null; }
  function err(text, code) { return new BrowserError(text, { code: code || 'argument' }); }
  function isRe(v) { return Object.prototype.toString.call(v) === '[object RegExp]'; }
  // 是不是一个错误对象：按长相认，不看 instanceof——脚本 throw 出来的可以是任何东西
  function isErr(v) { return !!v && typeof v === 'object' && typeof v.name === 'string' && typeof v.message === 'string'; }
  function fmt(v) {
    if (typeof v === 'string') return v;
    if (isErr(v)) return v.name + ': ' + v.message;
    if (isRe(v)) return Str(v);
    try { var s = stringify(v); return s === undefined ? Str(v) : s; } catch (e) { return Str(v); }
  }
  // 用在「期望什么、实际什么」的说明里：字符串带上引号，'1' 与 1、'' 与 undefined 才分得开
  // 脚本 throw 出来的不是错误对象时，它的说明：能序列化就给 JSON，不行就字串化
  function safeStringify(v) { try { var s = JSON.stringify(v); return s === undefined ? String(v) : s; } catch (e) { return String(v); } }
  // 给模型看的栈：首行（错在哪）加上脚本自己的帧。运行器自己的帧对改脚本没用，还带着它所在的路径
  function scriptStack(e) {
    var lines = String(e.stack || '').split('\n'), out = [], n = 0;
    for (var i = 0; i < lines.length && n < 12; i++) {
      var l = lines[i];
      if (i === 0 && !/^\s+at /.test(l)) { out.push(l); n++; continue; }
      if (/^\s+at .*script\.js:\d+:\d+/.test(l)) { out.push(l); n++; }
    }
    return out.join('\n');
  }
  // 交给后端的错误说明里只有原始值：脚本 throw 出来的可以是任何东西，对象不往外带
  function errorInfo(e) {
    if (isErr(e)) {
      var msg = String(e.message);
      if (/dynamic import callback/i.test(msg)) {
        return { name: 'Error', message: '脚本里不能 import()：这个运行环境没有模块系统（也拿不到文件与网络）',
          stack: scriptStack(e), code: 'scope', step: null, op: null };
      }
      return { name: str(e.name) || 'Error', message: msg, stack: scriptStack(e), code: str(e.code) || null,
        step: Number.isInteger(e.step) ? e.step : null, op: str(e.op) || null };
    }
    return { name: 'Throw', message: typeof e === 'string' ? e : safeStringify(e), stack: '', code: 'throw', step: null, op: null };
  }
  function show(v) { return typeof v === 'string' ? JSON.stringify(v) : fmt(v); }
  // 等待时长（秒）：脚本给的夹到上限以内，再压到剩余预算以内——给了再长的等待，也不许超过这次脚本的总预算
  function cap(ms, top, dflt) {
    var left = Math.max(50, Math.min(top, S.budgetEnd - now()));
    var t = (ms === undefined || ms === null) ? dflt : Number(ms);
    if (typeof t !== 'number' || !(t >= 0)) t = dflt;
    return Math.max(50, Math.min(t, left)) / 1000;
  }
  function reqStr(v, what) {
    if (typeof v === 'string' && v.trim()) return v;
    throw err(what + ' 要给一个非空字符串');
  }
  function looksLikeFn(s) {
    return /^\s*(?:async\s+)?function\b/.test(s) ||
      /^\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>/.test(s);
  }
  // 页面函数的原文：传函数就取它的源码，传字符串必须是函数的写法
  function fnSrc(fn, what, allowExpr) {
    if (typeof fn === 'function') return String(fn);
    if (typeof fn === 'string' && fn.trim() && (looksLikeFn(fn) || allowExpr)) return fn.trim();
    throw err(what + ' 要给一个函数（如 el => el.innerText）' + (allowExpr ? '或一个表达式' : ''));
  }
  return { G: G, S: S, ACTION_MAX: ACTION_MAX, FIXED_MAX: FIXED_MAX, LOG_MAX: LOG_MAX, BrowserError: BrowserError,
    AssertionError: AssertionError, str: str, err: err, isRe: isRe, isErr: isErr, fmt: fmt, show: show, cap: cap,
    reqStr: reqStr, looksLikeFn: looksLikeFn, fnSrc: fnSrc, scriptStack: scriptStack, errorInfo: errorInfo,
    parse: parse, stringify: stringify, now: now, isInt: isInt, Str: Str, PromiseCtor: PromiseCtor, resolveP: resolveP,
    then: then, mapGet: mapGet, mapSet: mapSet, mapDelete: mapDelete, push: push, splice: splice, map: map,
    ownData: ownData, isArray: isArray };
}

function sbSelector(E) {
  'use strict';
  var err = E.err, isRe = E.isRe, S = E.S;
  // ---- 选择器的拼法（与 Playwright 同一套内部写法）----
  function reSrc(re) {
    return String(re).replace(/(^|[^\\])(\\\\)*(["'`])/g, '$1$2\\$3').replace(/>>/g, '\\>\\>');
  }
  function textQ(v, exact) { return isRe(v) ? reSrc(v) : JSON.stringify(String(v)) + (exact ? 's' : 'i'); }
  function attrQ(v, exact) {
    if (isRe(v)) return reSrc(v);
    return '"' + String(v).replace(/\\/g, '\\\\').replace(/"/g, '\\"') + '"' + (exact ? 's' : 'i');
  }
  // 裸引用号（e12）与快照里的写法（[ref=e12]）当成 ref=e12：模型常把快照里的引用号直接当选择器写
  function refSel(sel) {
    var m;
    if (/^e\d+$/.test(sel)) return 'ref=' + sel;
    if ((m = /^\[ref=(e\d+)\]$/.exec(sel))) return 'ref=' + m[1];
    return sel;
  }
  // 门面：方法名写错时报「xxx 不存在」并列出可用成员，不给脚本一句「undefined is not a function」
  function facade(obj, title, names) {
    return new Proxy(obj, {
      get: function (t, k) {
        if (typeof k !== 'string' || k in t) return t[k];
        if (k === 'then' || k === 'toJSON' || k.charAt(0) === '_') return undefined;
        return function () { throw err(title + '.' + k + ' 不存在。可用：' + names, 'argument'); };
      }
    });
  }
  // 鼠标最近一次被放到的地方：mouse.wheel 滚在这里——Playwright 的滚轮滚在鼠标所在处，不是每次都滚在视口中心。
  // 坐标动作记脚本给的坐标、定位器的点与悬停记后端回执里的落点，都是成了才记
  function moveTo(x, y, p) {
    return p.then(function (r) { S.mouseAt = [Number(x), Number(y)]; return r; });
  }
  function where(p) {
    return p.then(function (r) {
      if (r && typeof r.x === 'number' && typeof r.y === 'number') S.mouseAt = [r.x, r.y];
      return r;
    });
  }
  return { textQ: textQ, attrQ: attrQ, refSel: refSel, facade: facade, moveTo: moveTo, where: where };
}

function sbBridge(E) {
  'use strict';
  var S = E.S, outbox = S.outbox, pending = S.pending, BrowserError = E.BrowserError, err = E.err, fmt = E.fmt,
    LOG_MAX = E.LOG_MAX, scriptStack = E.scriptStack, errorInfo = E.errorInfo;
  var parse = E.parse, stringify = E.stringify, now = E.now, isInt = E.isInt, PromiseCtor = E.PromiseCtor,
    resolveP = E.resolveP, then = E.then, mapGet = E.mapGet, mapSet = E.mapSet, mapDelete = E.mapDelete,
    push = E.push, splice = E.splice, ownData = E.ownData, isArray = E.isArray;
  // 下一个微任务里跑 fn：那时调用栈上没有运行器的函数。答复到达、中止、定时器到点这几个桥接点上，运行器只记下
  // 原始值、把活排到这里——解开 JSON、造错、读脚本抛出来的错、执行脚本的回调，都不在运行器的调用栈上做
  function later(fn) { return then.call(resolveP(), fn); }
  // 交给宿主的每一条消息都是沙箱里序列化好的 JSON 文本：宿主不碰沙箱的对象图，顺着取值函数、toJSON 执行不到脚本
  function send(o) { push.call(outbox, stringify(o)); }
  // 返回值在这里序列化，用的也是记下的 stringify：脚本把自己的 JSON.stringify 换掉之后，结束消息照常交得出去
  function finish(value) {
    var text;
    try { text = value === undefined ? null : stringify(value); }
    catch (e) {
      fail(err('脚本的返回值转不成 JSON（' + e.message + '）：返回纯数据（字符串、数字、布尔、数组、对象）', 'return'));
      return;
    }
    // 结束消息不带步数：真正发出去多少条动作只有宿主数得准（没 await 就被丢掉的动作不算），由宿主在写出时填
    var m = { type: 'done', ok: true, result: null, truncated: null };
    if (typeof text === 'string' && text.length > S.maxLen) m.truncated = { total: text.length, head: text.slice(0, S.maxLen) };
    else if (typeof text === 'string') m.result = text;
    send(m);
  }
  function fail(e) { send({ type: 'done', ok: false, error: errorInfo(e) }); }

  // 接力对象：不挂在 globalThis 上，宿主经 sandboxApi 的返回值拿它。脚本够得到的话，能绕开定位器那一层的参数
  // 整形直接发动作、还能自己伪造答复。
  // 下面的 setup / reply / fatal / tick / refuseImport 与 start 的 fn() 之外的部分，宿主会在它自己的调用栈上直接调：
  // 只用脚本跑起来之前记下的内建引用（parse / now / then / mapSet …），不读沙箱的全局与原型
  var fc = {
    outbox: outbox,
    setup: function (maxLen, budgetMs) { S.maxLen = maxLen; S.budgetEnd = now() + budgetMs; },
    // import() 被拒时交回的错：在沙箱的微任务里造。宿主那个回调的调用栈上不 new 任何东西——在那里造出来的错原型
    // 在宿主，脚本 catch 到它，顺着 .constructor.constructor 就能拿到宿主的 process
    refuseImport: function () {
      return later(function () {
        var e = new Error('脚本里不能 import()：这个运行环境没有模块系统（也拿不到文件与网络）');
        e.code = 'scope';
        e.stack = 'Error: ' + e.message;        // 不带运行器的帧
        throw e;
      });
    },
    // 把一条动作交给后端：放进 outbox 等宿主来取；脚本被中止（预算、步数）之后再来的一律不答复
    call: function (op, params) {
      var id = ++S.seq, line;
      // 参数在这里就序列化好：留到宿主那边再序列化，对象上的取值函数、toJSON 就是在运行器的调用栈上被调用的
      try { line = stringify({ type: 'call', id: id, op: op, params: params || {} }); }
      catch (e) {
        var bad = err('动作的参数转不成 JSON（多半是循环引用）：' + e.message);
        bad.step = id;
        return later(function () { throw bad; });
      }
      var raw = new PromiseCtor(function (resolve, reject) {
        if (S.dead) return;
        // 答复到达时只把原始值交进来（give）；解开、造错都在脚本的续体那边做
        mapSet.call(pending, id, { give: function (result, errJson) {
          if (errJson === undefined) resolve(result); else reject(errJson);
        } });
        push.call(outbox, line);
      });
      // 失败的错在这里造，不造在答复到达的那一刻：这是脚本的续体，跑在微任务里，调用栈上没有运行器的函数
      // （错误的栈是从造它的地方往外采的）
      return then.call(raw, function (result) { return result === undefined ? undefined : parse(result); },
        function (errJson) {
          var info = errJson === undefined ? {} : parse(errJson);
          if (!isInt(info.step)) info.step = id;        // 后端没给（或给的不是一个序号）：就是这一条
          throw new BrowserError(info.message || '动作失败', info);
        });
    },
    // 答复：结果和说明都是 JSON 字符串，不解开（沙箱全局的 JSON.parse 脚本换得掉，换了就等于在运行器的调用栈上
    // 执行脚本的函数）——只把原始值交给在途的那一条
    reply: function (id, ok, result, errJson) {
      var p = mapGet.call(pending, id);
      if (!p) return;
      mapDelete.call(pending, id);
      p.give(ok ? result : undefined, ok ? undefined : errJson);
    },
    // 中止：这类错脚本接不住。在途的都不答复了，排着的消息作废，结束消息在微任务里拼
    fatal: function (errJson, id) {
      S.dead = true;
      outbox.length = 0;
      later(function () {
        var info = errJson === undefined ? {} : parse(errJson);
        if (!isInt(info.step)) info.step = id === undefined ? null : id;
        send({ type: 'done', ok: false, error: errorInfo(new BrowserError(info.message || '脚本被中止', info)) });
      });
    },
    log: function (level, args) {
      var text = args.map(fmt).join(' ');
      if (text.length > LOG_MAX) text = text.slice(0, LOG_MAX) + '…（这一行已截断，全长 ' + text.length + ' 字符）';
      send({ type: 'log', level: level, text: text });
    },
    // 到点的定时器挑出来，回调排进微任务——不在这一行（运行器的调用栈）上执行。
    // 表只认那一张数组：它要是被换成了别的东西，往下读 length、下标、at 读的就全是脚本的取值函数。判数组用记下的 isArray
    tick: function () {
      var timers = ownData(S, 'timers');
      if (!isArray(timers)) return;
      var at = now(), due = [];
      for (var i = 0; i < timers.length; i++) {
        var t = timers[i];
        if (t.at > at) continue;
        if (t.every) t.at = at + t.every;      // 周期的留着，下次再到点
        else splice.call(timers, i--, 1);
        push.call(due, t);
      }
      if (due.length) later(function () { runDue(due); });
    },
    start: function (fn) {
      var r;
      // 同步段就在这一行的调用栈上，受 runInContext 的 timeout 保护；之后的部分交给微任务
      try { r = fn(); } catch (e) { later(function () { fail(e); }); return; }
      later(function () { return then.call(resolveP(r), finish, fail); });
    }
  };
  function runDue(due) {
    for (var j = 0; j < due.length; j++) {
      try { due[j].fn(); } catch (e) { fc.log('error', ['定时器回调出错：' + (e && e.message ? e.message : e)]); }
    }
  }
  S.fc = fc;
  return fc;
}

function sbLocator(E, K) {
  'use strict';
  var S = E.S, fc = S.fc, err = E.err, fmt = E.fmt, cap = E.cap, reqStr = E.reqStr, fnSrc = E.fnSrc, ACTION_MAX = E.ACTION_MAX;
  var textQ = K.textQ, attrQ = K.attrQ, refSel = K.refSel, facade = K.facade, moveTo = K.moveTo, where = K.where;
  function toSel(x) {
    if (x instanceof Locator) return x._s;
    return refSel(reqStr(typeof x === 'string' ? x.trim() : x, '定位器'));
  }
  function toName(x) {
    if (x instanceof Locator) return x._n;
    var s = reqStr(typeof x === 'string' ? x.trim() : x, '定位器');
    return /^e\d+$/.test(s) ? '引用 ' + s : s;
  }
  // 落点的线上形态：后端据此建定位目标（ai_browser_locators.Target）
  function target(x) { return { selector: toSel(x), label: String(toName(x)).slice(0, 80) }; }

  class Locator {
    constructor(s, n) {
      this._s = s;
      this._n = n || s;
      return facade(this, '定位器', S.members);     // 方法名写错时列出可用成员
    }
    _sub(s, n) { return new Locator(s, n); }
    _call(op, extra) {
      var p = { ref: target(this) };
      if (extra) for (var k in extra) if (extra[k] !== undefined) p[k] = extra[k];
      return fc.call(op, p);
    }
    // ---- 动作 ----
    click(o) { o = o || {}; return where(this._call('click', { button: o.button, double: !!o.double, timeout: cap(o.timeout, ACTION_MAX, 3000) })); }
    dblclick(o) { return this.click(Object.assign({}, o, { double: true })); }
    fill(text, o) { return this._call('type', { text: reqStr(text, 'fill 的文字'), clear: true, timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    type(text, o) { return this._call('type', { text: reqStr(text, 'type 的文字'), clear: false, slow: true, timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    press(key, o) { return this._call('press', { key: reqStr(key, 'press 的按键'), timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    check(o) { return this._call('check', { checked: true, timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    uncheck(o) { return this._call('check', { checked: false, timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    setChecked(value, o) { return value ? this.check(o) : this.uncheck(o); }
    hover(o) { return where(this._call('hover', { timeout: cap(o && o.timeout, ACTION_MAX, 3000) })); }
    scrollIntoViewIfNeeded(o) { return this._call('scroll', { timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    dragTo(to) {
      var plain = to && typeof to === 'object' && !(to instanceof Locator);
      return this._call('drag', plain ? { to_x: Number(to.x), to_y: Number(to.y) } : { to_ref: target(to) });
    }
    async selectOption(value, o) {
      var t = cap(o && o.timeout, ACTION_MAX, 3000), pick;
      if (value && typeof value === 'object' && !Array.isArray(value)) {
        if (value.index !== undefined) {
          pick = { value: await this._call('loc_option', { index: Number(value.index), timeout: t }), timeout: t };
        } else {
          pick = { value: value.value, label: value.label, timeout: t };
        }
      } else if (Array.isArray(value)) {
        throw err('selectOption 一次只选一项：多选下拉框请对每一项各调一次');
      } else {
        // 字符串同时按值和按显示文字找（Playwright 同口径）
        pick = { value: String(value), label: String(value), timeout: t };
      }
      await this._call('select', pick);
    }
    // ---- 读取 ----
    count() { return this._call('loc_count'); }
    allTextContents() { return this._call('loc_all', { what: 'textContent' }); }
    allInnerTexts() { return this._call('loc_all', { what: 'innerText' }); }
    textContent(o) { return this._call('loc_read', { what: 'textContent', timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    innerText(o) { return this._call('loc_read', { what: 'innerText', timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    getAttribute(name, o) { return this._call('loc_read', { what: 'getAttribute', arg: reqStr(name, 'getAttribute 的属性名'), timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    inputValue(o) { return this._call('loc_read', { what: 'inputValue', timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    isChecked(o) { return this._call('loc_read', { what: 'isChecked', timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    isEnabled(o) { return this._call('loc_read', { what: 'enabled', timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    isVisible() { return this._call('loc_read', { what: 'visible' }); }        // 不等待：此刻看不见就是 false
    evaluate(fn, arg, o) { return this._call('loc_eval', { fn: fnSrc(fn, 'evaluate'), arg: arg, timeout: cap(o && o.timeout, ACTION_MAX, 3000) }); }
    evaluateAll(fn, arg) { return this._call('loc_eval', { fn: fnSrc(fn, 'evaluateAll'), arg: arg, all: true }); }
    // ---- 等待与组合 ----
    waitFor(o) { o = o || {}; return this._call('loc_wait', { state: o.state || 'visible', timeout: cap(o.timeout, ACTION_MAX, 3000) }); }
    first() { return this._sub(this._s + ' >> nth=0', this._n + ' 的第一个'); }
    last() { return this._sub(this._s + ' >> nth=-1', this._n + ' 的最后一个'); }
    nth(i) {
      i = Math.trunc(Number(i));
      if (!(i >= 0)) throw err('nth 的下标要是非负整数（最后一个用 last()）');
      return this._sub(this._s + ' >> nth=' + i, this._n + ' 的第 ' + (i + 1) + ' 个');
    }
    filter(o) {
      o = o || {};
      var s = this._s, more = '';
      if (o.hasText !== undefined) { s += ' >> internal:has-text=' + textQ(o.hasText, false); more += ' 含文字 ' + fmt(o.hasText); }
      if (o.hasNotText !== undefined) { s += ' >> internal:has-not-text=' + textQ(o.hasNotText, false); }
      if (o.hasNot) { if (!(o.hasNot instanceof Locator)) throw err('filter 的 hasNot 要给一个定位器'); s += ' >> internal:has-not=' + JSON.stringify(o.hasNot._s); }
      if (o.has) { if (!(o.has instanceof Locator)) throw err('filter 的 has 要给一个定位器'); s += ' >> internal:has=' + JSON.stringify(o.has._s); }
      if (o.visible !== undefined) { s += ' >> visible=' + (o.visible ? 'true' : 'false'); more += o.visible ? '（可见的）' : '（不可见的）'; }
      return this._sub(s, this._n + more);
    }
    // 在它的后代里再找：与 A >> B 串联同一个意思（Playwright 最常见的写法之一，不给的话模型一写就报成员不存在）
    locator(sel, o) {
      var child = scoped(sel, o);
      return this._sub(this._s + ' >> ' + child._s, this._n + ' 里的 ' + child._n);
    }
    toString() { return this._s; }
  }
  S.members = Object.getOwnPropertyNames(Locator.prototype)
    .filter(function (k) { return k !== 'constructor' && k.charAt(0) !== '_'; }).sort().join(' / ');

  function scoped(sel, o) {
    // 选择器是字符串，也可以是另一个定位器（page.locator(page.getByRole('link')) 与 Playwright 同口径）
    var base = sel instanceof Locator ? sel
      : new Locator(refSel(reqStr(sel, 'locator 的选择器')), sel);
    return (o && (o.hasText !== undefined || o.has !== undefined || o.hasNot !== undefined || o.visible !== undefined))
      ? base.filter(o) : base;
  }
  function loc(x) { return new Locator(toSel(x), toName(x)); }
  function getByRole(role, o) {
    o = o || {};
    var s = 'internal:role=' + reqStr(role, 'getByRole 的角色').toLowerCase();
    if (o.checked !== undefined) s += '[checked=' + !!o.checked + ']';
    if (o.disabled !== undefined) s += '[disabled=' + !!o.disabled + ']';
    if (o.selected !== undefined) s += '[selected=' + !!o.selected + ']';
    if (o.expanded !== undefined) s += '[expanded=' + !!o.expanded + ']';
    if (o.includeHidden) s += '[include-hidden=true]';
    if (o.level !== undefined) s += '[level=' + Number(o.level) + ']';
    if (o.pressed !== undefined) s += '[pressed=' + !!o.pressed + ']';
    if (o.name !== undefined) s += '[name=' + attrQ(o.name, !!o.exact) + ']';
    return new Locator(s, role + (o.name === undefined ? '' : ' "' + fmt(o.name) + '"'));
  }
  function getByText(text, o) { return new Locator('internal:text=' + textQ(text, !!(o && o.exact)), '文字 "' + fmt(text) + '"'); }
  function getByLabel(text, o) { return new Locator('internal:label=' + textQ(text, !!(o && o.exact)), '标签 "' + fmt(text) + '"'); }
  function getByAttr(attr, text, o, what) {
    return new Locator('internal:attr=[' + attr + '=' + attrQ(text, !!(o && o.exact)) + ']', what + ' "' + fmt(text) + '"');
  }
  function getByTestId(id) { return new Locator('internal:testid=[data-testid=' + attrQ(id, true) + ']', 'data-testid=' + fmt(id)); }
  return { Locator: Locator, target: target, scoped: scoped, loc: loc, getByRole: getByRole, getByText: getByText,
    getByLabel: getByLabel, getByAttr: getByAttr, getByTestId: getByTestId };
}

function sbPage(E, K, L) {
  'use strict';
  var S = E.S, fc = S.fc, reqStr = E.reqStr, looksLikeFn = E.looksLikeFn, fnSrc = E.fnSrc, cap = E.cap;
  var ACTION_MAX = E.ACTION_MAX, FIXED_MAX = E.FIXED_MAX;
  var moveTo = K.moveTo, target = L.target, scoped = L.scoped, loc = L.loc;
  var getByRole = L.getByRole, getByText = L.getByText, getByLabel = L.getByLabel, getByAttr = L.getByAttr,
    getByTestId = L.getByTestId;

  function txt(r) { return r && r.text; }
  function none() { return undefined; }
  function evalArgs(fn, arg) {
    var p = { fn: fnSrc(fn, 'evaluate') };
    if (arg !== undefined) p.arg = arg;
    return p;
  }

  var page = {
    // ---- 导航 ----
    goto(url, o) { o = o || {}; return fc.call('goto', { url: reqStr(url, 'goto 的网址'), waitUntil: o.waitUntil, timeout: cap(o.timeout, 60000, 10000) }); },
    back() { return fc.call('back').then(none); },
    forward() { return fc.call('forward').then(none); },
    reload(o) { return fc.call('reload', { waitUntil: o && o.waitUntil, timeout: cap(o && o.timeout, 10000, 10000) }).then(none); },
    url() { return fc.call('url'); },
    title() { return fc.call('title'); },
    // ---- 读页面 ----
    snapshot() { return fc.call('snapshot').then(txt); },
    evaluate(fn, arg) {
      if (typeof fn === 'string' && !looksLikeFn(fn)) return fc.call('page_eval', { expr: fnSrc(fn, 'evaluate', true) });
      return fc.call('page_eval', evalArgs(fn, arg));
    },
    console(o) { o = o || {}; return fc.call('console', { tail: o.tail, level: o.level, live_seconds: o.liveSeconds }).then(txt); },
    network(o) { o = o || {}; return fc.call('network', { seconds: o.seconds, filter: o.filter }).then(txt); },
    downloads(o) { return fc.call('downloads', { wait: o && o.wait }).then(txt); },
    // ---- 定位器入口 ----
    locator: scoped, getByRole, getByText, getByLabel,
    getByPlaceholder(text, o) { return getByAttr('placeholder', text, o, '占位文字'); },
    getByAltText(text, o) { return getByAttr('alt', text, o, '替代文字'); },
    getByTitle(text, o) { return getByAttr('title', text, o, '标题'); },
    getByTestId,
    // ---- 页级快捷（等同 locator(sel).xxx()）----
    click(sel, o) { return loc(sel).click(o); },
    dblclick(sel, o) { return loc(sel).dblclick(o); },
    fill(sel, text, o) { return loc(sel).fill(text, o); },
    type(sel, text, o) { return loc(sel).type(text, o); },
    press(sel, key, o) { return loc(sel).press(key, o); },
    hover(sel, o) { return loc(sel).hover(o); },
    check(sel, o) { return loc(sel).check(o); },
    uncheck(sel, o) { return loc(sel).uncheck(o); },
    selectOption(sel, value, o) { return loc(sel).selectOption(value, o); },
    // ---- 等待 ----
    waitForSelector(sel, o) { o = o || {}; return fc.call('page_wait_selector', Object.assign(target(sel), { state: o.state || 'visible', timeout: cap(o.timeout, ACTION_MAX, 3000) })).then(none); },
    waitForURL(url, o) { return fc.call('page_wait_url', { url: reqStr(url, 'waitForURL 的网址'), timeout: cap(o && o.timeout, ACTION_MAX, 3000) }).then(none); },
    waitForLoadState(state, o) { return fc.call('page_wait_load', { state: state || 'load', timeout: cap(o && o.timeout, ACTION_MAX, 3000) }).then(none); },
    waitForFunction(fn, arg, o) { return fc.call('page_wait_function', Object.assign(evalArgs(fn, arg), { timeout: cap(o && o.timeout, ACTION_MAX, 3000) })); },
    waitForTimeout(ms) {
      var ms2 = Math.min(FIXED_MAX, Math.max(0, Number(ms) || 0), Math.max(0, S.budgetEnd - Date.now()));
      return fc.call('wait', { ms: ms2 }).then(none);
    },
    // ---- 坐标与键盘 ----
    mouse: {
      click(x, y, o) { return moveTo(x, y, fc.call('click', { x: Number(x), y: Number(y), button: o && o.button })).then(none); },
      move(x, y) { return moveTo(x, y, fc.call('hover', { x: Number(x), y: Number(y) })).then(none); },
      // 鼠标还没放过（哪儿都没点过、挪过）就不带坐标：后端落在视口中心
      wheel(dx, dy) {
        var p = { dx: Number(dx) || 0, dy: Number(dy) || 0 };
        if (S.mouseAt) { p.x = S.mouseAt[0]; p.y = S.mouseAt[1]; }
        return fc.call('scroll', p).then(none);
      }
    },
    keyboard: {
      press(key) { return fc.call('press', { key: reqStr(key, 'press 的按键') }).then(none); },
      type(text) { return fc.call('type', { text: reqStr(text, 'type 的文字'), slow: true }).then(none); },
      insertText(text) { return fc.call('type', { text: reqStr(text, 'insertText 的文字') }).then(none); }
    },
    // ---- 其它 ----
    drag(from, to) {
      var p = { ref: target(from) };
      if (to && typeof to === 'object' && !(to instanceof L.Locator)) { p.to_x = Number(to.x); p.to_y = Number(to.y); }
      else p.to_ref = target(to);
      return fc.call('drag', p).then(none);
    },
    screenshot(o) { return fc.call('screenshot', { full: !!(o && o.full) }); }
  };
  return { page: page };
}

function sbEnv(E, K, L, P) {
  'use strict';
  var G = E.G, S = E.S, fc = S.fc, err = E.err, AssertionError = E.AssertionError, show = E.show;
  var facade = K.facade, page = P.page;

  // 沙箱里没有的宿主全局：点了就给一句去向，别让模型对着「xxx is not defined」猜。
  // require / process / Buffer / global / fetch 这些是一个字都不给——留成 undefined，用到的第一下就露底
  function stub(name, hint) {
    Object.defineProperty(G, name, { configurable: true, enumerable: false, get: function () { throw err('脚本里没有 ' + name + '。' + hint, 'scope'); } });
  }
  stub('document', '脚本不在网页里跑：读页面用 page.evaluate(el => …) 或定位器的 evaluate，看页面结构用 page.snapshot()');
  stub('window', '脚本不在网页里跑：要读页面的全局变量用 page.evaluate(() => …)');
  stub('location', '当前网址用 page.url()');
  stub('navigator', '脚本不在网页里跑：要读页面的 navigator 用 page.evaluate(() => navigator.userAgent)');
  stub('localStorage', '脚本环境是隔离的：要读页面的存储用 page.evaluate(() => localStorage.getItem(…))');
  stub('URL', '这里不给 URL 类：拿网址用 page.url()，再用字符串方法拆');
  stub('URLSearchParams', '这里不给 URLSearchParams：查询串用 page.evaluate(() => location.search) 取回来再拆');
  stub('TextEncoder', '这里不给 TextEncoder');
  stub('TextDecoder', '这里不给 TextDecoder');

  var console = {
    log: function () { fc.log('log', [].slice.call(arguments)); }, info: function () { fc.log('info', [].slice.call(arguments)); },
    warn: function () { fc.log('warn', [].slice.call(arguments)); }, error: function () { fc.log('error', [].slice.call(arguments)); },
    debug: function () { fc.log('debug', [].slice.call(arguments)); }
  };
  function log() { fc.log('log', [].slice.call(arguments)); }
  function assert(cond, msg) { if (!cond) throw new AssertionError(msg || '断言失败'); return true; }
  assert.equal = function (actual, expected, msg) {
    if (actual !== expected) throw new AssertionError((msg ? msg + '：' : '') + '期望 ' + show(expected) + '，实际 ' + show(actual));
    return true;
  };

  // 定时器记在沙箱自己的表里，由宿主每拍调 tick() 触发：沙箱拿不到宿主的定时器函数。时间取记下的 Date.now：
  // 定时什么时候到、等待压在预算以内，都按这一只表算，脚本换掉全局的 Date 改不了它；登记进表、从表里删都用记下的内建：
  // 脚本换掉数组原型上的 push、filter 之后定时器照常登记、照常取消，表也不会被换成别的东西
  var tid = 0, now = E.now, push = E.push, splice = E.splice;
  function addTimer(fn, ms, every) {
    if (typeof fn !== 'function') throw err('定时器要给一个函数');
    var t = { id: ++tid, fn: fn, at: now() + (Number(ms) || 0), every: every };
    push.call(S.timers, t);
    return t.id;
  }
  G.setTimeout = function (fn, ms) { return addTimer(fn, ms, 0); };
  G.setInterval = function (fn, ms) { var gap = Math.max(4, Number(ms) || 0); return addTimer(fn, gap, gap); };
  // 就地删，不整张表重建：重建得给 S.timers 重新赋值，而「重建」用到的内建是脚本能换的
  G.clearTimeout = G.clearInterval = function (id) {
    for (var i = S.timers.length - 1; i >= 0; i--) if (S.timers[i].id === id) splice.call(S.timers, i, 1);
  };

  G.page = facade(page, 'page', Object.keys(page).sort().join(' / '));
  G.page.mouse = facade(page.mouse, 'page.mouse', 'click / move / wheel');
  G.page.keyboard = facade(page.keyboard, 'page.keyboard', 'insertText / press / type');
  G.console = console;
  G.assert = assert;
  G.log = log;
}

function sandboxApi() {
  var E = (sbBase)();
  var K = (sbSelector)(E);
  var fc = (sbBridge)(E);
  var L = (sbLocator)(E, K);
  var P = (sbPage)(E, K, L);
  (sbEnv)(E, K, L, P);
  return fc;
}

// 沙箱环境的全部源码：六段函数的定义加上组装的那一行，在上下文里一次求值
const SB_SRC = '(function () {\n' + [sbBase, sbSelector, sbBridge, sbLocator, sbPage, sbEnv].map((f) => f.toString()).join('\n')
  + '\nreturn (' + sandboxApi.toString() + ')();\n})()';

// 语法错误 → 交回后端的错误说明。位置落在包装尾巴上的，指回脚本自己的最后一行
function syntaxError(e, script) {
  // 语法错误的栈头几行是「文件:行、出错的那一行、箭头、原因」；后面跟的是运行器的调用栈，对改脚本没用
  const keep = String(e.stack || '').split('\n').filter((l) => !/^\s+at /.test(l)).join('\n');
  let stack = keep.slice(0, 2000);
  let message = String(e.message || e);
  const lines = script.split('\n');
  const m = /^script\.js:(\d+)\n([\s\S]*)/.exec(keep);
  if (m && Number(m[1]) > lines.length) {
    // 脚本自己的行号之外只剩包装的尾巴：多半是最后一行没写完（少右括号、引号没配对）
    const last = lines[lines.length - 1] || '';
    stack = 'script.js:' + lines.length + '\n' + last + '\n' + ' '.repeat(last.length) + '^\n\nSyntaxError: ' + message;
    message = '脚本到最后一句还没有结束（少了个右括号、引号或花括号没配对）：' + message;
  }
  return { name: e.name || 'SyntaxError', code: 'syntax', message, stack, step: null, op: null };
}

/*
 * 跑一段脚本。cfg = { script, budgetMs, maxLen }；io.emit 收日志与结束（可以交回一个「已写出」的 Promise），
 * io.call(请求) 交回后端的答复 { ok, result | err, fatal }。返回结束消息（type=done），返回前等最后一条写出去了。
 */
async function run(cfg, io) {
  let flushed = Promise.resolve();
  const emit = (m) => {
    try {
      const r = io.emit(m);
      if (r && typeof r.then === 'function') flushed = r;
    } catch (e) { /* 输出端已经关了：后端那边自有收尾 */ }
    return m;
  };
  const done = await execute(cfg, io, emit);
  await flushed.catch(() => {});
  return done;
}

async function execute(cfg, io, emit) {
  const ctx = vm.createContext(Object.create(null));
  // 整个环境在上下文里求值；宿主只拿到它交回的那一个对象，沙箱的全局上不留运行器的入口
  const fc = vm.runInContext(SB_SRC, ctx, { filename: 'fc-sandbox.js' });
  fc.setup(cfg.maxLen | 0, cfg.budgetMs);
  let fn;
  try {
    // 脚本里的 import() 都走到这个回调（进程带 --experimental-vm-modules 起）：没有模块系统，一律拒绝。
    // 拒绝的错请沙箱自己造（refuseImport）：这个回调是宿主函数，在它的调用栈上 new 出来的任何东西原型都在宿主，
    // 脚本 catch 到它，顺着 .constructor.constructor 就能拿到宿主的 process
    fn = new vm.Script(WRAP_HEAD + cfg.script + WRAP_TAIL, {
      filename: 'script.js', lineOffset: -1,
      importModuleDynamically: () => fc.refuseImport(),
    }).runInContext(ctx);
  } catch (e) {
    return emit({ type: 'done', ok: false, steps: 0, syntax: true, error: syntaxError(e, cfg.script) });
  }
  // start 与脚本函数经上下文的全局交给那一行代码去调：宿主直接调沙箱函数的话，timeout 管不到脚本的同步段
  Object.defineProperty(ctx, '__start', { value: fc.start, configurable: true });
  Object.defineProperty(ctx, '__fn', { value: fn, configurable: true });
  try {
    // 同步段的上限比后端判「不出声」的时限短一截：这种情况由这里先报，文案更准
    vm.runInContext('__start(__fn)', ctx, { timeout: Math.max(1, Math.min(cfg.budgetMs, SYNC_MS)) });
  } catch (e) {
    // 这里拿到的只该是执行超时：脚本自己抛的错由沙箱那头的 start 接住。判定只看自有数据属性（超时异常就是 V8 在沙箱的
    // 上下文里造的，instanceof 认不出它）
    const timedOut = ownData(e, 'code') === 'ERR_SCRIPT_EXECUTION_TIMEOUT';
    return emit({ type: 'done', ok: false, steps: 0, error: timedOut
      ? { name: 'Error', code: 'sync-loop', message: '脚本在第一个 await 之前有停不下来的同步代码（多半是死循环），已被打断', stack: '', step: null, op: null }
      : { name: 'Error', code: 'runner', message: '脚本没能启动：运行环境出了问题', stack: '', step: null, op: null } });
  }
  const queue = [];
  let done = null, busy = true, sent = 0, pinged = Date.now();     // sent：真的交给后端的动作数（结束消息里的 steps）
  const drain = () => {
    // 沙箱交来的每一条都是它自己序列化好的 JSON 文本，这里解开成宿主自己的对象再往下走。取的时候不调 outbox 上的
    // 方法（数组原型上的 splice 脚本换得掉，换了就等于在运行器的调用栈上执行脚本的函数）：按下标读、把长度清零
    const box = fc.outbox, taken = [];
    for (let i = 0; i < box.length; i++) taken.push(box[i]);
    box.length = 0;
    for (const line of taken) {
      if (typeof line !== 'string') continue;
      let m;
      try { m = JSON.parse(line); } catch (e) { continue; }
      if (!m || typeof m !== 'object') continue;
      if (m.type === 'log' && typeof m.text === 'string') emit({ type: 'log', level: typeof m.level === 'string' && m.level ? m.level : 'log', text: m.text });
      else if (m.type === 'done') { done = m; queue.length = 0; }      // 脚本结束了：还没发出去的动作丢掉
      else if (m.type === 'call' && Number.isInteger(m.id) && typeof m.op === 'string') queue.push(m);
    }
  };
  while (!done) {
    drain();
    if (done) break;
    try {
      if (queue.length) {
        // 发出去之前先让一拍：脚本可能在同步段里丢下动作就 return 了，它的结束消息要到那一拍的微任务里才到
        await new Promise((r) => setImmediate(r));
        drain();
        if (done) break;
        const req = queue.shift();
        sent++;
        let rep;
        try { rep = await io.call({ type: 'call', id: req.id, op: req.op, params: req.params }); }
        catch (e) { rep = { ok: false, err: { code: 'cdp', message: '与后端通信失败：' + (e && e.message) } }; }
        // 说明先 JSON 化再递进去：沙箱那头只认原始值与 JSON 字符串，不收宿主的对象
        if (rep && rep.fatal) {
          fc.fatal(rep.err === undefined ? undefined : JSON.stringify(rep.err), req.id);
          await new Promise((r) => setImmediate(r));                   // 结束消息在沙箱的微任务里拼：让一拍再取
          continue;
        }
        fc.reply(req.id, !!(rep && rep.ok), rep && rep.ok ? JSON.stringify(rep.result === undefined ? null : rep.result) : undefined,
          rep && rep.err ? JSON.stringify(rep.err) : undefined);
        busy = true;
      } else {
        fc.tick();
        busy = false;
      }
    } catch (e) {
      // 只记下、不写出：循环外面统一写结束消息（写出两次的话后端取第一条，第二条没人读）
      done = { type: 'done', ok: false, steps: 0, error: { name: 'Error', code: 'runner',
        message: '脚本运行环境出了问题：' + (typeof ownData(e, 'message') === 'string' ? ownData(e, 'message') : ''), stack: '', step: null, op: null } };
      break;
    }
    // 刚答复过就让一拍（微任务跑脚本的续体，不等定时器）；沙箱闲着时才真睡，不空转
    if (busy) await new Promise((r) => setImmediate(r));
    else await sleep(1);
    // 心跳：脚本在等定时器时这里隔一会儿报一声。后端答复发出去之后过了一定的时限还一点动静没有，就认定脚本
    // 卡在停不下来的同步代码里（那时的主循环被占着，这一句发不出去）并把进程杀掉
    if (Date.now() - pinged >= PING_GAP) { pinged = Date.now(); emit({ type: 'ping' }); }
  }
  // 步数换成宿主数出来的（done 是沙箱交来的文本在宿主这边解开的对象）
  return emit(Object.assign({}, done, { steps: sent }));
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// 读沙箱里造的对象的属性，只认自有的数据属性：它的原型上可能挂着脚本的取值函数，读属性就是执行脚本
function ownData(o, k) {
  try { const d = Object.getOwnPropertyDescriptor(o, k); return d && 'value' in d ? d.value : undefined; } catch (e) { return undefined; }
}

// stdio 接线：第一行是配置，之后每一行是对在途那条动作的答复
function main() {
  const out = (m) => new Promise((r) => process.stdout.write(JSON.stringify(m) + '\n', () => r()));
  const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
  let waiting = null, cfg = null, cfgReady = null;
  const first = new Promise((r) => { cfgReady = r; });
  rl.on('line', (line) => {
    if (!line.trim()) return;
    let msg;
    try { msg = JSON.parse(line); } catch (e) { return; }
    if (!cfg) { cfg = msg; cfgReady(msg); return; }
    if (waiting) { const w = waiting; waiting = null; w(msg); }
  });
  rl.on('close', () => {
    if (!cfg) cfgReady(null);
    if (waiting) { const w = waiting; waiting = null; w({ fatal: true, err: { code: 'cdp', message: '后端把输入通道关了' } }); }
  });
  const io = {
    emit: out,
    call: (m) => new Promise((resolve) => { waiting = resolve; out(m); }),
  };
  first.then((c) => {
    if (!c || typeof c.script !== 'string') {
      out({ type: 'done', ok: false, steps: 0, error: { name: 'Error', code: 'runner', message: '运行器没收到脚本', stack: '', step: null, op: null } });
      return;
    }
    return run(c, io);
  }).then(() => process.exit(0), () => process.exit(0));
}

// 没被 await 接住的动作失败：不这样的话 Node 默认直接崩，后端只看得到「运行器意外退出」
process.on('unhandledRejection', (e) => {
  out(process.stdout, { type: 'log', level: 'error',
    text: '有一条动作失败了但没有被 await 接住：' + (typeof ownData(e, 'message') === 'string' ? ownData(e, 'message') : '') });
});

function out(stream, m) { try { stream.write(JSON.stringify(m) + '\n', () => {}); } catch (e2) { /* 退出途中输出端关了 */ } }

module.exports = { run, SB_PARTS: [sbBase, sbSelector, sbBridge, sbLocator, sbPage, sbEnv], SB_SRC, WRAP_HEAD, WRAP_TAIL };
if (require.main === module) main();
