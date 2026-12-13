// 极简的可运行 DOM：给「节点怎么被改」的用例用——对账、就地更新、只动了一个节点这一类。
//
// 只做会话流渲染层用到的那一部分：建元素与文本、类名、属性与 data-*、遍历、增删替换、按类名 / 属性 / 标签
// 找（带「>」的父子组合与 :scope）、innerHTML 的极简解析（标签、属性、文本与五个常用实体、自闭合）。
// 不做样式与排版：尺寸是普通属性，用例自己设。看不懂的选择器直接报错，不悄悄当成「没找到」。
// 监听可以带销毁信号（{ signal }）：信号作废就摘掉，跟浏览器一样。
//
// 用法：const dom = install(); 之后再去加载被测的模块（有的模块顶层就要 document）。用完 dom.uninstall()。
// 等渲染帧是假的：dom.frame() 把这一帧排着的回调跑完（跑的时候新排的进下一帧）。
let doc = null;

const camels = (k) => k.replace(/-([a-z])/g, (_m, c) => c.toUpperCase());
const dashes = (k) => 'data-' + k.replace(/[A-Z]/g, (c) => '-' + c.toLowerCase());
const decode = (s) => s.replace(/&(amp|lt|gt|quot|#39);/g, (_m, k) => (
  { amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" }[k]));
const VOID = new Set(['BR', 'IMG', 'INPUT', 'HR', 'META', 'LINK', 'WBR', 'SOURCE']);

// 挂监听：带了销毁信号的，信号作废即摘。不摘的话，切走的视图留在共用容器上的监听会被之后的点击再叫起来
// 一遍——两个视图各处理一次同一下点击，量出来的就不是被测代码的行为
function listen(target, type, fn, opts) {
  (target._l[type] = target._l[type] || []).push(fn);
  const signal = opts && opts.signal;
  if (!signal) return;
  const off = () => target.removeEventListener(type, fn);
  if (signal.aborted) off();
  else signal.addEventListener('abort', off, { once: true });
}

class MText {
  constructor(text) { this.nodeType = 3; this.parentNode = null; this.data = String(text); }
  get textContent() { return this.data; }
  set textContent(v) { this.data = String(v); }
  get nodeValue() { return this.data; }
  appendData(s) { this.data += s; }
  remove() { detach(this); }
  cloneNode() { return new MText(this.data); }
}

function detach(n) {
  const p = n.parentNode;
  if (!p) return;
  const i = p.childNodes.indexOf(n);
  if (i >= 0) p.childNodes.splice(i, 1);
  n.parentNode = null;
}

// 复合选择器：标签、.类名、[属性]、[属性="值"] 连写，外加 :scope
function compound(s) {
  if (/\s/.test(s)) throw new Error('minidom 不支持带空格（后代）的选择器：' + s);
  const out = { tag: '', classes: [], attrs: [], scope: false };
  let rest = s;
  const re = /^(:scope|[a-zA-Z][\w-]*|\.[\w-]+|\[[^\]=]+(?:="?[^"\]]*"?)?\])/;
  while (rest) {
    const m = re.exec(rest);
    if (!m) throw new Error('minidom 看不懂的选择器：' + s);
    const t = m[0];
    rest = rest.slice(t.length);
    if (t === ':scope') out.scope = true;
    else if (t[0] === '.') out.classes.push(t.slice(1));
    else if (t[0] === '[') {
      const a = t.slice(1, -1);
      const eq = a.indexOf('=');
      out.attrs.push(eq < 0 ? [a, null] : [a.slice(0, eq), a.slice(eq + 1).replace(/^"|"$/g, '')]);
    } else out.tag = t.toUpperCase();
  }
  return out;
}

function fits(el, c, scope) {
  if (c.scope) return el === scope;
  if (c.tag && el.tagName !== c.tag) return false;
  for (const k of c.classes) if (!el.classList.contains(k)) return false;
  for (const [k, v] of c.attrs) {
    if (!(k in el.attrs)) return false;
    if (v !== null && el.attrs[k] !== v) return false;
  }
  return true;
}

// 选择器只支持「>」连起来的几段；从右往左对，每一段必须是下一段的直接子级
function path(el, parts, scope) {
  if (!fits(el, parts[parts.length - 1], scope)) return false;
  let node = el;
  for (let i = parts.length - 2; i >= 0; i--) {
    node = node.parentNode;
    if (!node || node.nodeType !== 1 || !fits(node, parts[i], scope)) return false;
  }
  return true;
}

const partsOf = (sel) => String(sel).split(/\s*>\s*/).map(compound);
// 逗号分开的几个候选，命中任一个就算：被测的委托常写 '.h-msg.user, .fl-user' 这种新旧两套并认的选择器
const alternatives = (sel) => String(sel).split(',').map((s) => s.trim()).filter((s) => s !== '').map(partsOf);

class MElement {
  constructor(tag) {
    this.nodeType = 1;
    this.parentNode = null;
    this.tagName = String(tag).toUpperCase();
    this.childNodes = [];
    this.attrs = {};
    // 样式既能当普通对象用，也有浏览器的三个方法（设 CSS 变量要走 setProperty）
    this.style = {
      setProperty(k, v) { this[k] = String(v); },
      getPropertyValue(k) { return this[k] || ''; },
      removeProperty(k) { const v = this[k]; delete this[k]; return v || ''; },
    };
    this.hidden = false;
    this.scrollTop = 0;
    this.scrollLeft = 0;
    this.scrollWidth = 0;
    this.scrollHeight = 0;
    this.clientWidth = 0;
    this.clientHeight = 0;
    this._l = {};
    this._cls = '';
    this.classList = new ClassList(this);
    this._ds = new Proxy({}, {
      get: (_t, k) => this.attrs[dashes(k)],
      set: (_t, k, v) => { this.attrs[dashes(k)] = String(v); return true; },
      has: (_t, k) => dashes(k) in this.attrs,
      deleteProperty: (_t, k) => { delete this.attrs[dashes(k)]; return true; },
    });
  }
  get className() { return this._cls; }
  set className(v) { this._cls = String(v); }
  get dataset() { return this._ds; }
  get children() { return this.childNodes.filter((c) => c.nodeType === 1); }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get firstElementChild() { return this.children[0] || null; }
  get nextSibling() { return this._sib(1); }
  get previousSibling() { return this._sib(-1); }
  _sib(step) {
    const p = this.parentNode;
    if (!p) return null;
    return p.childNodes[p.childNodes.indexOf(this) + step] || null;
  }
  get isConnected() {
    for (let n = this; n; n = n.parentNode) if (n === doc) return true;
    return false;
  }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(''); }
  set textContent(v) {
    for (const c of this.childNodes) c.parentNode = null;
    this.childNodes = [];
    if (v !== '' && v != null) this.appendChild(new MText(v));
  }
  get innerHTML() { return this.childNodes.map(serialize).join(''); }
  set innerHTML(html) {
    for (const c of this.childNodes) c.parentNode = null;
    this.childNodes = [];
    for (const n of parse(String(html))) this.appendChild(n);
  }
  appendChild(n) {
    detach(n);
    n.parentNode = this;
    this.childNodes.push(n);
    return n;
  }
  insertBefore(n, ref) {
    if (ref == null) return this.appendChild(n);
    const i = this.childNodes.indexOf(ref);
    if (i < 0) throw new Error('insertBefore：参照节点不是它的子节点');
    detach(n);
    n.parentNode = this;
    this.childNodes.splice(i, 0, n);
    return n;
  }
  replaceChildren(...ns) {
    for (const c of this.childNodes) c.parentNode = null;
    this.childNodes = [];
    for (const n of ns) this.appendChild(n);
  }
  append(...ns) { for (const n of ns) this.appendChild(typeof n === 'string' ? new MText(n) : n); }
  replaceWith(next) {
    const p = this.parentNode;
    if (!p) return;
    detach(next);
    p.childNodes[p.childNodes.indexOf(this)] = next;
    next.parentNode = p;
    this.parentNode = null;
  }
  remove() { detach(this); }
  contains(n) { for (let x = n; x; x = x.parentNode) if (x === this) return true; return false; }
  cloneNode(deep) {
    const n = new MElement(this.tagName);
    n.className = this.className;
    Object.assign(n.attrs, this.attrs);
    if (deep) for (const c of this.childNodes) n.appendChild(c.cloneNode(true));
    return n;
  }
  querySelectorAll(sel) {
    const alts = alternatives(sel);
    const out = [];
    const walk = (box) => {
      for (const c of box.childNodes) {
        if (c.nodeType !== 1) continue;
        if (alts.some((parts) => path(c, parts, this))) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  closest(sel) {
    const alts = alternatives(sel);
    const last = alts.map((parts) => parts[parts.length - 1]);
    for (let n = this; n && n.nodeType === 1; n = n.parentNode) {
      if (last.some((c) => fits(n, c, null))) return n;
    }
    return null;
  }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === 'class') this._cls = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  hasAttribute(k) { return k in this.attrs; }
  toggleAttribute(k, force) {
    const on = force === undefined ? !this.hasAttribute(k) : !!force;
    if (on) this.setAttribute(k, ''); else this.removeAttribute(k);
    return on;
  }
  addEventListener(type, fn, opts) { listen(this, type, fn, opts); }
  removeEventListener(type, fn) { this._l[type] = (this._l[type] || []).filter((f) => f !== fn); }
  fire(type, init) { for (const fn of (this._l[type] || []).slice()) fn(init || {}); }
  toString() {
    return '<' + this.tagName.toLowerCase() + (this.className ? ' class="' + this.className + '"' : '') + '>'
      + (this.childNodes.length ? '…' : '') + '</' + this.tagName.toLowerCase() + '>';
  }
}

class ClassList {
  constructor(el) { this.el = el; }
  _set() { return new Set(this.el.className.split(/\s+/).filter(Boolean)); }
  _write(s) { this.el.className = [...s].join(' '); }
  add(...ns) { const s = this._set(); for (const n of ns) s.add(n); this._write(s); }
  remove(...ns) { const s = this._set(); for (const n of ns) s.delete(n); this._write(s); }
  contains(n) { return this._set().has(n); }
  toggle(n, force) {
    const s = this._set();
    const on = force === undefined ? !s.has(n) : !!force;
    if (on) s.add(n); else s.delete(n);
    this._write(s);
    return on;
  }
  replace(a, b) {
    if (!this.contains(a)) return false;
    this.remove(a);
    this.add(b);
    return true;
  }
}

function serialize(n) {
  if (n.nodeType === 3) return n.data.replace(/&/g, '&amp;').replace(/</g, '&lt;');
  const attrs = Object.entries(n.attrs).map(([k, v]) => ' ' + k + '="' + v + '"').join('');
  const cls = n.className && n.attrs.class !== n.className ? ' class="' + n.className + '"' : '';
  const inner = n.childNodes.map(serialize).join('');
  const tag = n.tagName.toLowerCase();
  return inner || attrs || cls ? '<' + tag + attrs + cls + '>' + inner + '</' + tag + '>'
    : '<' + tag + '/>';
}

// 极简解析：闭标签、开标签（带属性、可自闭合）、文本、注释。闭标签对不上就忽略。记号之间有认不出的字符
// （没转义的小于号、文档声明、没闭合的注释）直接报错——悄悄丢掉的话，用例拿着少了字的树照样往下跑；选择器那一侧
// 看不懂也是报错
const TOKEN = /<!--[\s\S]*?-->|<\/([a-zA-Z][\w:-]*)\s*>|<([a-zA-Z][\w:-]*)((?:\s+[\w:.-]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>|([^<]+)/g;

function parse(html) {
  const out = [];
  const stack = [];
  // 根上的节点只收进结果、不挂父节点：挂了的话，调用方往元素里放它们时会先「摘下来」，正好改到这份结果
  const add = (n) => (stack.length ? stack[stack.length - 1].appendChild(n) : out.push(n));
  let m;
  let at = 0;                   // 上一个记号停在哪：下一个记号不是紧跟着的，中间就有认不出的字符
  const reject = () => {
    throw new Error('minidom 认不出这段 HTML（第 ' + at + ' 个字符起）：' + JSON.stringify(html.slice(at, at + 40)));
  };
  TOKEN.lastIndex = 0;
  while ((m = TOKEN.exec(html))) {
    if (m.index !== at) reject();
    at = m.index + m[0].length;
    if (m[1] !== undefined) {
      for (let i = stack.length - 1; i >= 0; i--) {
        if (stack[i].tagName === m[1].toUpperCase()) { stack.length = i; break; }
      }
    } else if (m[2] !== undefined) {
      const el = new MElement(m[2]);
      for (const a of m[3].matchAll(/([\w:.-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) {
        el.attrs[a[1]] = a[2] !== undefined ? a[2] : a[3] !== undefined ? a[3] : a[4] !== undefined ? a[4] : '';
      }
      el._cls = el.attrs.class || '';
      add(el);
      if (!m[4] && !VOID.has(el.tagName)) stack.push(el);
    } else if (m[5] !== undefined) {
      add(new MText(decode(m[5])));        // 空白文本也照留，与浏览器一致
    }
  }
  if (at !== html.length) reject();        // 结尾还剩认不出的
  return out;
}

class MDocument {
  constructor() {
    this.nodeType = 9;
    this.childNodes = [];
    this.hidden = false;
    this._l = {};
    this.body = new MElement('body');
    this.documentElement = new MElement('html');
    this.appendChild(this.documentElement);
    this.documentElement.appendChild(this.body);
  }
  createElement(tag) { return new MElement(tag); }
  createTextNode(t) { return new MText(t); }
  appendChild(n) { n.parentNode = this; this.childNodes.push(n); return n; }
  getElementById(id) {
    const found = this.querySelectorAll('[id="' + id + '"]');
    return found[0] || null;
  }
  addEventListener(type, fn, opts) { listen(this, type, fn, opts); }
  removeEventListener(type, fn) { this._l[type] = (this._l[type] || []).filter((f) => f !== fn); }
  querySelectorAll(sel) {
    const alts = alternatives(sel);
    const out = [];
    const walk = (box) => {
      for (const c of box.childNodes) {
        if (c.nodeType !== 1) continue;
        if (alts.some((parts) => fits(c, parts[parts.length - 1], this) && path(c, parts, this))) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

/** 把 document、window 与等渲染帧装到全局上。返回卸载函数与推帧函数。 */
export function install() {
  const names = ['document', 'window', 'requestAnimationFrame', 'cancelAnimationFrame'];
  const saved = new Map(names.map((n) => [n, Object.getOwnPropertyDescriptor(globalThis, n)]));
  doc = new MDocument();
  let pending = new Map();
  let seq = 0;
  globalThis.document = doc;
  globalThis.window = {
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    addEventListener() {}, removeEventListener() {},
    location: { search: '', hash: '', href: 'http://127.0.0.1/' },
  };
  globalThis.requestAnimationFrame = (fn) => { pending.set(++seq, fn); return seq; };
  globalThis.cancelAnimationFrame = (id) => { pending.delete(id); };
  return {
    document: doc,
    /** 排着几帧没跑 */
    queued: () => pending.size,
    /** 跑一帧：先清队列再逐个调——调的时候新排的进下一帧 */
    frame() {
      const run = [...pending.values()];
      pending.clear();
      for (const fn of run) fn();
    },
    uninstall() {
      for (const n of names) {
        if (saved.get(n)) Object.defineProperty(globalThis, n, saved.get(n));
        else delete globalThis[n];
      }
      doc = null;
    },
  };
}
