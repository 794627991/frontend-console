// AI 浏览器的页面内脚本（src/harness/ai_browser_refs.py 的 *_FN、ai_browser.py 的 _SELECT_FN）：从 Python 源码里
// 切出来，在 node 的真 JS 引擎里跑。页面是一个手写的最小假 DOM——标签与属性、树、视口坐标里的矩形、滚动对齐、
// 命中测试（谁在最上面）、焦点、label 关联、禁用与可编辑；不做排版，矩形由用例摆。
//
// 每条带变异对照（改坏脚本的一处再跑，同一组断言必须红）。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot } from './helpers/load-web.mjs';

const refsPy = fs.readFileSync(path.join(projectRoot, 'src/harness/ai_browser_refs.py'), 'utf8');
const abPy = fs.readFileSync(path.join(projectRoot, 'src/harness/ai_browser.py'), 'utf8');

/** 从 Python 源码里切出一段页面脚本（NAME = r"""…"""）。 */
function pageSrc(py, name) {
  const m = py.match(new RegExp('^' + name + ' = r"""([\\s\\S]*?)"""', 'm'));
  assert.ok(m, '源码里没找到 ' + name);
  return m[1];
}
const compile = (src) => new Function('return (' + src + ');')();

const between = (py, start, end) => {
  const i = py.indexOf(start);
  assert.ok(i >= 0, '源码里没找到 ' + start);
  return py.slice(i, py.indexOf(end, i));
};
// 动作表与「哪些角色能操作」跟产品取同一份：产品改了这边不跟着改，用例就该红
const INTERACTIVE = [...between(refsPy, 'INTERACTIVE = frozenset((', '))').matchAll(/"([^"]+)"/g)]
  .map((m) => m[1]).sort();
const NEEDS = Object.fromEntries([...between(refsPy, 'NEEDS = {', '\n}').matchAll(/"(\w+)": \(([^)]*)\)/g)]
  .map((m) => [m[1], Object.fromEntries([...m[2].matchAll(/"(\w+)"/g)].map((x) => [x[1], true]))]));

const SRC = {};
for (const name of ['SNAP_FN', 'FIND_FN', 'PROBE_FN', 'KEY_ARM_FN', 'KEY_TAKE_FN', 'EDITABLE_FN',
  'FIRST_EDITABLE_FN', 'CENTER_FN', 'FOCUS_FN', 'FOCUS_OWNER_FN', 'CHECKED_FN', 'WAIT_FN']) {
  SRC[name] = pageSrc(refsPy, name);
}
SRC.SELECT_FN = pageSrc(abPy, '_SELECT_FN');
const FN = Object.fromEntries(Object.entries(SRC).map(([k, v]) => [k, compile(v)]));

/** 改坏脚本的一处再求值；没命中说明对照自己失效了。 */
function mutant(name, from, to) {
  const bad = SRC[name].replace(from, to);
  assert.notEqual(bad, SRC[name], '变异没有命中：' + from);
  return compile(bad);
}
/** 跑一个「必须失败」的对照：不抛、抛的不是断言错，都说明这条用例没在测那段逻辑。 */
function mustGoRed(fn) {
  assert.throws(fn, (e) => e && e.code === 'ERR_ASSERTION');
}

// ---------------- 最小假 DOM ----------------

class ShadowRoot {}
class Text {
  constructor(s) { this.nodeType = 3; this.nodeValue = String(s); this.parentNode = null; }
  get textContent() { return this.nodeValue; }
}

const g = globalThis;
let doc = null;

// 选择器只认页面脚本与用例用到的那几种写法：标签、#id、.类名、[属性]、[属性=值]（带不带引号）、:not(…)、逗号分组
const classesOf = (el) => (el.attrs.class || '').split(/\s+/).filter(Boolean);
function compound(s) {
  const parts = [];
  let rest = s;
  while (rest) {
    let m;
    if ((m = /^([a-zA-Z][\w-]*)/.exec(rest))) parts.push({ tag: m[1].toUpperCase() });
    else if ((m = /^#([\w-]+)/.exec(rest))) parts.push({ id: m[1] });
    else if ((m = /^\.([\w-]+)/.exec(rest))) parts.push({ cls: m[1] });
    else if ((m = /^\[([\w:-]+)(?:=(?:"([^"]*)"|([^\]]*)))?\]/.exec(rest))) {
      const has = m[2] !== undefined || m[3] !== undefined;
      parts.push({ attr: m[1].toLowerCase(), value: has ? (m[2] ?? m[3]) : null });
    } else if ((m = /^:not\(([^()]*)\)/.exec(rest))) parts.push({ not: compound(m[1]) });
    else throw new Error('测试假 DOM 看不懂的选择器：' + s);
    rest = rest.slice(m[0].length);
  }
  return parts;
}
const compoundsOf = (sel) => sel.split(',').map((s) => compound(s.trim()));
function fits(el, parts) {
  for (const p of parts) {
    if (p.tag && el.tagName !== p.tag) return false;
    if (p.id && el.id !== p.id) return false;
    if (p.cls && !classesOf(el).includes(p.cls)) return false;
    if (p.attr && (!(p.attr in el.attrs) || (p.value !== null && el.attrs[p.attr] !== p.value))) return false;
    if (p.not && fits(el, p.not)) return false;
  }
  return true;
}
function queryAll(root, sel) {
  const alts = compoundsOf(sel);
  const out = [];
  const walk = (box) => {
    for (const c of box.childNodes) {
      if (c.nodeType !== 1) continue;
      if (alts.some((p) => fits(c, p))) out.push(c);
      walk(c);
    }
  };
  walk(root);
  return out;
}

const VOID = new Set(['br', 'img', 'input', 'hr', 'meta', 'link']);
/** 极简 HTML：标签、属性（值带引号或不带）、文本、注释、自闭合。闭标签对不上就忽略。 */
function parse(html) {
  const root = new El('root');
  const stack = [root];
  const re = /<!--[\s\S]*?-->|<\/([\w-]+)\s*>|<([\w-]+)((?:\s+[\w:-]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>|([^<]+)/g;
  let m;
  while ((m = re.exec(html))) {
    const top = stack[stack.length - 1];
    if (m[1]) {
      const i = stack.findLastIndex((e) => e.tagName === m[1].toUpperCase());
      if (i > 0) stack.length = i;
    } else if (m[2]) {
      const el = new El(m[2]);
      for (const a of m[3].matchAll(/([\w:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) {
        el.setAttribute(a[1], a[2] ?? a[3] ?? a[4] ?? '');
      }
      top.appendChild(el);
      if (!m[4] && !VOID.has(m[2].toLowerCase())) stack.push(el);
    } else if (m[5] !== undefined && m[5].trim()) {
      top.appendChild(new Text(m[5]));
    }
  }
  return root;
}

class El {
  constructor(tag) {
    this.nodeType = 1;
    this.tagName = tag.toUpperCase();
    this.attrs = {};
    this.childNodes = [];
    this.parentNode = null;
    this._style = {};
    this._box = { left: 0, top: 0, width: 0, height: 0 };
    this._scrolls = [];
    const self = this;
    const reflect = (prop, attr) => Object.defineProperty(self, prop, {
      get: () => attr in self.attrs, set: (v) => (v ? self.setAttribute(attr, '') : self.removeAttribute(attr)),
      enumerable: true, configurable: true,
    });
    if (this.tagName === 'INPUT') {
      // 没被脚本改过之前：勾选看有没有 checked 属性，值取 value 属性（构造完才有属性，所以到读的时候再取）
      Object.defineProperties(self, {
        checked: { get: () => self._checked ?? ('checked' in self.attrs),
          set: (v) => { self._checked = !!v; }, enumerable: true },
        value: { get: () => self._value ?? self.attrs.value ?? '', set: (v) => { self._value = String(v); },
          enumerable: true },
      });
    }
    if (this.tagName === 'TEXTAREA') {
      this._value = '';
      Object.defineProperty(self, 'value', {
        get: () => self._value, set: (v) => { self._value = String(v); }, enumerable: true });
    }
    if (this.tagName === 'SELECT') {
      this._value = '';
      Object.defineProperty(self, 'value', {
        get: () => self._value,
        set: (v) => { const o = self.options.find((x) => x.value === String(v)); self._value = o ? o.value : ''; },
        enumerable: true });
    }
    if (this.tagName === 'OPTION') {
      Object.defineProperties(self, {
        value: { get: () => ('value' in self.attrs ? self.attrs.value : self.text), enumerable: true },
        text: { get: () => self.textContent.trim(), enumerable: true },
      });
    }
    reflect('disabled', 'disabled');
    reflect('required', 'required');
  }
  get id() { return this.attrs.id || ''; }
  get type() { return (this.attrs.type || '').toLowerCase(); }
  get readOnly() { return 'readonly' in this.attrs; }
  get multiple() { return 'multiple' in this.attrs; }
  get hidden() { return 'hidden' in this.attrs; }
  get shadowRoot() { return null; }
  get children() { return this.childNodes.filter((c) => c.nodeType === 1); }
  get firstChild() { return this.childNodes[0] || null; }
  get nextSibling() { return this.parentNode ? this.parentNode.childNodes[this.parentNode.childNodes.indexOf(this) + 1] || null : null; }
  get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(''); }
  get innerText() { return this.textContent; }
  get isConnected() {
    for (let n = this; n; n = n.parentNode) if (n.nodeType === 9) return true;
    return false;
  }
  get options() { return this.children.filter((c) => c.tagName === 'OPTION'); }
  get labels() {
    const out = [];
    const walk = (box) => { for (const c of box.children) {
      if (c.tagName === 'LABEL' && ((c.attrs.for && c.attrs.for === this.id) || c.contains(this))) out.push(c);
      walk(c);
    } };
    walk(doc.body);
    return out;
  }
  get isContentEditable() {
    for (let n = this; n && n.nodeType === 1; n = n.parentNode) {
      const v = n.attrs.contenteditable;
      if (v === undefined) continue;
      return v === '' || v === 'true' || v === 'plaintext-only';
    }
    return false;
  }
  /** 自己或哪一级祖先带了 disabled 属性（fieldset 禁用整片控件也是这个意思） */
  get _disabled() {
    for (let n = this; n && n.nodeType === 1; n = n.parentNode) if ('disabled' in n.attrs) return true;
    return false;
  }
  setAttribute(k, v) {
    k = k.toLowerCase();
    this.attrs[k] = String(v);
    if (k === 'style') for (const d of String(v).split(';')) {
      const i = d.indexOf(':');
      if (i > 0) this._style[d.slice(0, i).trim()] = d.slice(i + 1).trim();
    }
  }
  getAttribute(k) { k = k.toLowerCase(); return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k.toLowerCase() in this.attrs; }
  removeAttribute(k) { delete this.attrs[k.toLowerCase()]; }
  appendChild(n) { n.parentNode = this; this.childNodes.push(n); return n; }
  removeChild(n) {
    const i = this.childNodes.indexOf(n);
    if (i >= 0) this.childNodes.splice(i, 1);
    n.parentNode = null;
    return n;
  }
  contains(n) { for (let x = n; x; x = x.parentNode) if (x === this) return true; return false; }
  getRootNode() { return doc; }
  querySelectorAll(sel) { return queryAll(this, sel); }
  querySelector(sel) { return queryAll(this, sel)[0] || null; }
  closest(sel) {
    const alts = compoundsOf(sel);
    for (let n = this; n && n.nodeType === 1; n = n.parentNode) if (alts.some((p) => fits(n, p))) return n;
    return null;
  }
  matches(sel) { return sel.trim() === ':disabled' ? this._disabled : compoundsOf(sel).some((p) => fits(this, p)); }
  getBoundingClientRect() {
    const b = this._box;
    return { left: b.left, top: b.top, width: b.width, height: b.height,
      right: b.left + b.width, bottom: b.top + b.height, x: b.left, y: b.top };
  }
  /** 真浏览器按对齐方式把它滚进视口；假 DOM 照对齐方式改它的纵坐标。用例给了 _onScroll 就听它的。 */
  scrollIntoView(o) {
    this._scrolls.push(o);
    if (this._onScroll) return this._onScroll(o);
    const b = this._box;
    b.top = o && o.block === 'center' ? (g.innerHeight - b.height) / 2
      : o && o.block === 'end' ? g.innerHeight - b.height : 0;
    b.left = o && o.inline === 'center' ? (g.innerWidth - b.width) / 2
      : o && o.inline === 'end' ? g.innerWidth - b.width : 0;
  }
  focus() { if (this.isConnected) doc.activeElement = this; }
  dispatchEvent(ev) {
    for (let n = this; n && n.nodeType === 1; n = n.parentNode) (n._events = n._events || []).push(ev.type);
    return true;
  }
}

const keyListeners = {};
Object.defineProperty(g, 'document', { get: () => doc, configurable: true });
Object.defineProperty(g, 'innerWidth', { get: () => 1280, configurable: true });
Object.defineProperty(g, 'innerHeight', { get: () => 720, configurable: true });
Object.defineProperty(g, 'location', { get: () => state.location, configurable: true });
Object.defineProperty(g, 'window', { get: () => state.window, configurable: true });
g.ShadowRoot = ShadowRoot;
g.getComputedStyle = (el) => {
  for (let n = el; n && n.nodeType === 1; n = n.parentNode) {
    if (n._style.display === 'none') return { display: 'none', visibility: 'visible' };
  }
  return { display: el._style.display || 'block', visibility: el._style.visibility || 'visible' };
};
const state = { location: { href: 'https://shop.test/cart' }, window: null };

function makeDoc() {
  const d = {
    nodeType: 9, title: '', readyState: 'complete', activeElement: null, childNodes: [],
    getElementById(id) { return queryAll(this, '[id="' + id + '"]')[0] || null; },
    querySelectorAll(sel) { return queryAll(this, sel); },
    /** 视口里这个点上画在最上面的那个：文档顺序靠后的画在先访问的上面，带 _z 的再往上 */
    elementFromPoint(x, y) {
      let best = null;
      const visit = (box) => {
        const b = box._box;
        if (box !== this && !box._noHit && b.width > 0 && b.height > 0 && x >= b.left && y >= b.top
          && x <= b.left + b.width && y <= b.top + b.height && g.getComputedStyle(box).display !== 'none'
          && (!best || (box._z || 0) >= (best._z || 0))) best = box;
        for (const c of box.childNodes) if (c.nodeType === 1) visit(c);
      };
      visit(this.body);
      return best;
    },
  };
  d.body = new El('body');
  d.body._box = { left: 0, top: 0, width: 1280, height: 720 };
  d.body.parentNode = d;
  d.childNodes.push(d.body);
  return d;
}

/** 把一段 HTML 装进一个干净的页面：兄弟元素自上而下依次排开（互不重叠），孩子排在父元素后面一行。 */
function page(html) {
  state.window = { addEventListener(t, fn) { (keyListeners[t] = keyListeners[t] || []).push(fn); } };
  for (const k of Object.keys(keyListeners)) delete keyListeners[k];
  delete g.__fcRefs;
  delete g.__fcKeyArm;
  delete g.__fcKeys;
  doc = makeDoc();
  let y = 0;
  const root = parse(html);
  const place = (box) => { for (const c of box.children) {
    c._box = { left: 0, top: y, width: 120, height: 30 };
    y += 40;
    place(c);
  } };
  place(root);
  for (const c of [...root.childNodes]) doc.body.appendChild(c);
  return doc.body;
}
const at = (el, left, top, width = 120, height = 30) => { el._box = { left, top, width, height }; return el; };
const all = (root, sel) => root.querySelectorAll(sel);

function snap(body, { MAX = 400, OPT_MAX = 20 } = {}) {
  const info = FN.SNAP_FN(MAX, INTERACTIVE, OPT_MAX);
  return Object.assign(info, { body });
}
const probe = (el, kind, align = 'center') => FN.PROBE_FN.call(el, { needs: NEEDS[kind], align });

// ---------------- 每段脚本都能被引擎解析 ----------------

test('每段页面脚本都能被 JS 引擎解析', () => {
  for (const [name, src] of Object.entries(SRC)) assert.equal(typeof compile(src), 'function', name);
  // 自检：解析得了不等于切对了——切错地方会得到不成函数的东西
  assert.throws(() => compile(SRC.SNAP_FN.replace(/^function \(MAX, ACT, OPT_MAX\) \{/, 'function (MAX, ACT, OPT_MAX) { {')));
});

// ---------------- 快照：引用号与层级 ----------------

test('快照：能操作的节点按文档顺序拿引用号，其余有名字的只列出来', () => {
  const body = page(`<h1>订单</h1>
    <button>登录</button>
    <a href="/a">详情</a>
    <input type="text" placeholder="账号">
    <input type="checkbox" aria-label="记住我">
    <select aria-label="省份"><option value="a">甲</option><option value="b">乙</option></select>
    <img src="x.png"><img src="y.png" alt="  商标  ">
    <p>一段说明</p>`);
  const s = snap(body);
  assert.equal(s.lines.join('\n'), [
    '- heading "订单" [level=1]',
    '- button "登录" [ref=e1]',
    '- link "详情" [ref=e2] [href=/a]',
    '- textbox "账号" [ref=e3]',
    '- checkbox "记住我" [ref=e4]',
    '- combobox "省份" [ref=e5]',
    '  - option "甲"',
    '  - option "乙"',
    '- img "商标"',
    '- paragraph "一段说明"',
  ].join('\n'));
  assert.equal(s.refs, 5);
  assert.deepEqual(s.meta, {
    e1: { role: 'button', name: '登录' }, e2: { role: 'link', name: '详情' },
    e3: { role: 'textbox', name: '账号' }, e4: { role: 'checkbox', name: '记住我' },
    e5: { role: 'combobox', name: '省份' },
  });
  const login = all(body, 'button')[0];
  assert.equal(g.__fcRefs.e1, login, '引用号对到元素本身');
  assert.equal(s.title, '');
  assert.equal(s.cut, false);
  mustGoRed(() => {
    const bad = mutant('SNAP_FN', 'ACT.indexOf(role) >= 0', 'ACT.indexOf(role) < 0').call(null, 400, INTERACTIVE, 20);
    assert.match(bad.lines.join('\n'), /- button "登录" \[ref=e1\]/);
  });
});

test('快照：引用表跟标题与网址一起交给调用方', () => {
  page('<button>甲</button>');
  doc.title = '购物车';
  const s = snap(doc.body);
  assert.deepEqual([s.title, s.url], ['购物车', 'https://shop.test/cart']);
  assert.equal(s.lines[0], '- button "甲" [ref=e1]');
});

test('快照：没名字的图片不占行，没角色没名字的容器压平（孩子顶到它的位置上）', () => {
  const body = page('<div><div><button>内层按钮</button></div><section>纯文字容器</section></div>');
  const s = snap(body);
  assert.deepEqual(s.lines, ['- button "内层按钮" [ref=e1]', '- text: "纯文字容器"']);
  mustGoRed(() => {
    page('<div><div><button>内层按钮</button></div></div>');
    const bad = mutant('SNAP_FN', 'walk(e, line ? depth + 1 : depth);', 'walk(e, depth + 1);')
      .call(null, 400, INTERACTIVE, 20);
    assert.equal(bad.lines[0], '- button "内层按钮" [ref=e1]');
  });
});

test('快照：看不见的整棵跳过', () => {
  const body = page(`<button style="display:none">甲</button>
    <button style="visibility:hidden">乙</button>
    <div style="display:none"><button>丙</button></div>
    <button hidden>丁</button>
    <button aria-hidden="true">戊</button>
    <button aria-hidden="false">己</button>
    <button id="flat">庚</button>
    <div id="crushed"><button>辛</button></div>`);
  at(all(body, '#flat')[0], 0, 0, 0, 0);              // 自己没尺寸、也没孩子：没东西可列
  at(all(body, '#crushed')[0], 0, 0, 0, 0);           // 容器没尺寸：不列自己，孩子照看
  const s = snap(body);
  assert.deepEqual(s.lines, ['- button "己" [ref=e1]', '- button "辛" [ref=e2]']);
  assert.deepEqual(Object.keys(s.meta), ['e1', 'e2']);
  mustGoRed(() => {
    const b = page('<button style="display:none">甲</button><button>乙</button>');
    const bad = mutant('SNAP_FN', "if (st.display === 'none' || st.visibility === 'hidden') continue;",
      "if (st.visibility === 'hidden') continue;").call(null, 400, INTERACTIVE, 20);
    assert.deepEqual(bad.lines, ['- button "乙" [ref=e1]']);
  });
});

test('快照：自己看不见的可操作元素不占引用号——头部「可操作的 N 条」就是行里找得到的数', () => {
  const mk = () => {
    const body = page('<button>看得见</button><button><span>裹在按钮里的字</span></button>');
    const [shown, flat] = all(body, 'button');
    at(shown, 0, 0);
    at(flat, 0, 0, 0, 0);                            // 按钮自己没尺寸、有孩子：不列自己，孩子照看
    at(all(body, 'span')[0], 0, 0);
    return body;
  };
  const s = snap(mk());
  assert.equal(s.lines[0], '- button "看得见" [ref=e1]');
  assert.ok(!s.lines.some((l) => l.includes('[ref=e2]')), '看不见的那个行上没有引用号');
  assert.equal(s.refs, 1);
  assert.deepEqual(Object.keys(s.meta), ['e1']);
  mustGoRed(() => {                                  // 对照：看不见的也占引用号——数比行里的多
    mk();
    const bad = mutant('SNAP_FN', 'if (role && shown && ACT.indexOf(role) >= 0)',
      'if (role && ACT.indexOf(role) >= 0)').call(null, 400, INTERACTIVE, 20);
    assert.equal(bad.refs, 1);
  });
});

test('快照：状态跟在名字后面——禁用、必填、勾选、展开、选中、无效、当前值、链接地址', () => {
  const long = 'https://shop.test/' + 'x'.repeat(90);
  const body = page(`<button disabled>甲</button>
    <input type="text" required value="填好的" aria-invalid="true">
    <input type="checkbox" checked aria-label="勾着的">
    <input type="checkbox" aria-checked="mixed" aria-label="半选">
    <input type="checkbox" aria-checked="false" aria-label="没勾">
    <button aria-expanded="true" aria-pressed="false">展开的</button>
    <li role="option" aria-selected="true">选中的</li>
    <input type="text" disabled aria-required="true" value="被禁用的">
    <a href="${long}">长链接</a>`);
  const s = snap(body);
  assert.deepEqual(s.lines, [
    '- button "甲" [ref=e1] [disabled]',
    '- textbox [ref=e2] [required] [invalid] = "填好的"',
    '- checkbox "勾着的" [ref=e3] [checked]',
    '- checkbox "半选" [ref=e4] [checked=mixed]',
    '- checkbox "没勾" [ref=e5]',
    '- button "展开的" [ref=e6] [expanded]',
    '- option "选中的" [selected]',
    '- textbox [ref=e7] [disabled] [required] = "被禁用的"',
    '- link "长链接" [ref=e8] [href=' + long.slice(0, 80) + '…]',
  ]);
  mustGoRed(() => {
    page('<span role="switch" aria-checked="true">开</span>');
    const bad = mutant('SNAP_FN', "if (ck === true || ar === 'true') b.push('[checked]');",
      "if (ck === true) b.push('[checked]');").call(null, 400, INTERACTIVE, 20);
    assert.equal(bad.lines[0], '- switch "开" [ref=e1] [checked]');
  });
});

test('快照：名字按 无障碍标签 → 引用的标签 → 关联的 label → 自身文字 → 占位符 → 提示 的次序取', () => {
  const body = page(`<button aria-label="甲" title="丙" aria-labelledby="lb">文字</button>
    <label id="lb">标签乙</label>
    <input id="i1" aria-labelledby="lb"><label for="i1">标签丁</label>
    <input id="i2"><label for="i2">标签丁</label>
    <input id="i3" placeholder="占位戊" title="提示己">
    <input id="i4" title="提示己">
    <button><span>多</span><span>段   文 字  </span></button>
    <button aria-label="   ">空白标签</button>`);
  const s = snap(body);
  assert.deepEqual(s.lines.filter((l) => /button|textbox/.test(l)).map((l) => l.replace(/ \[ref=e\d+\]/, '')), [
    '- button "甲"',
    '- textbox "标签乙"',
    '- textbox "标签丁"',
    '- textbox "占位戊"',
    '- textbox "提示己"',
    '- button "多段 文 字"',
    '- button "空白标签"',
  ]);
});

test('快照：角色先看显式声明，没有再按标签和类型推', () => {
  const body = page(`<div role="button">自定义按钮</div>
    <div onclick="go()">可点区域</div>
    <div contenteditable>可编辑区</div>
    <span role="switch" aria-checked="true">开关</span>
    <a>没有地址的锚</a>
    <input type="submit" value="提交">
    <input type="range" aria-label="音量">
    <input type="number" value="42" aria-label="数量">
    <input type="hidden" value="x"><input type="file">
    <ul><li>一项</li></ul>
    <nav><a href="/h">首页</a></nav>
    <table><tr><td>格</td></tr></table>`);
  const s = snap(body);
  assert.deepEqual(s.lines, [
    '- button "自定义按钮" [ref=e1]',
    '- button "可点区域" [ref=e2]',
    '- textbox "可编辑区" [ref=e3]',
    '- switch "开关" [ref=e4] [checked]',
    '- text: "没有地址的锚"',
    '- button "提交" [ref=e5]',                      // 按钮类 input 的名字是它上面的字（value）
    '- slider "音量" [ref=e6]',
    '- spinbutton "数量" [ref=e7] = "42"',
    '- list:',                                      // 容器类角色不拿孩子的文字当自己的名字
    '  - listitem "一项"',
    '- navigation:',
    '  - link "首页" [ref=e8] [href=/h]',
    '- table:',
    '  - row:',                                    // 无名的容器也占一行：多行表格才分得清哪几个是一行
    '    - cell "格"',
  ]);
});

test('快照：多行表格按行分开；分组太常见，不占行', () => {
  const body = page('<table><tr><td>甲</td><td>乙</td></tr><tr><td>丙</td><td>丁</td></tr></table>'
    + '<div role="group"><button>一</button></div><div role="tablist"><div role="tab">页一</div></div>');
  const s = snap(body);
  assert.deepEqual(s.lines, [
    '- table:',
    '  - row:',
    '    - cell "甲"',
    '    - cell "乙"',
    '  - row:',
    '    - cell "丙"',
    '    - cell "丁"',
    '- button "一" [ref=e1]',
    '- tablist:',
    '  - tab "页一" [ref=e2]',
  ]);
});

test('快照：显式说「什么都不是」的，就算能点也不推成按钮', () => {
  const body = page('<div role="presentation" onclick="x()">装饰</div><div role="none">无名</div>');
  const s = snap(body);
  assert.deepEqual(s.lines, ['- text: "装饰"', '- text: "无名"']);
  assert.equal(s.refs, 0);
  mustGoRed(() => {
    page('<div role="presentation" onclick="x()">装饰</div>');
    const bad = mutant('SNAP_FN', "if (r === 'presentation' || r === 'none') return '';", '')
      .call(null, 400, INTERACTIVE, 20);
    assert.deepEqual(bad.lines, ['- text: "装饰"']);
  });
});

test('快照：下拉框没标签时名字留空——选项文字拼起来不是它的名字', () => {
  const body = page('<select><option value="a">甲</option><option value="b">乙</option></select>'
    + '<select aria-label="省份"><option value="c">丙</option></select>');
  const s = snap(body);
  assert.deepEqual(s.lines, ['- combobox [ref=e1]', '  - option "甲"', '  - option "乙"',
    '- combobox "省份" [ref=e2]', '  - option "丙"']);
  mustGoRed(() => {
    page('<select><option value="a">甲</option><option value="b">乙</option></select>');
    const bad = mutant('SNAP_FN', "if (NOOWN.test(role) || BOXED.test(role)) return '';", '')
      .call(null, 400, INTERACTIVE, 20);
    assert.equal(bad.lines[0], '- combobox [ref=e1]');
  });
});

test('快照：关联着控件的 label 只作为控件的名字出现一次，不再当正文重复列', () => {
  const body = page('<input type="checkbox" id="c1"><label for="c1">记住我</label>'
    + '<label><input type="radio"> 收藏</label><label>没关联控件的标签</label>');
  const s = snap(body);
  assert.deepEqual(s.lines, ['- checkbox "记住我" [ref=e1]', '- radio "收藏" [ref=e2]',
    '- text: "没关联控件的标签"']);
  mustGoRed(() => {
    page('<input type="checkbox" id="c1"><label for="c1">记住我</label>');
    const bad = mutant('SNAP_FN', 'shown && !lab && ownText(e)', 'shown && ownText(e)')
      .call(null, 400, INTERACTIVE, 20);
    assert.deepEqual(bad.lines, ['- checkbox "记住我" [ref=e1]']);
  });
});

test('快照：下拉框的选项最多列 OPT_MAX 个；整份最多 MAX 条，超了标出来', () => {
  const body = page('<select aria-label="省份"><option>一</option><option>二</option><option>三</option>'
    + '<option>四</option></select><button>甲</button><button>乙</button>');
  const s = snap(body, { MAX: 3, OPT_MAX: 2 });
  assert.deepEqual(s.lines, ['- combobox "省份" [ref=e1]', '  - option "一"', '  - option "二"']);
  assert.equal(s.cut, true);
  assert.equal(s.refs, 1);
  const full = snap(body);
  assert.equal(full.cut, false);
  assert.equal(full.lines.filter((l) => l.includes('option')).length, 4);
});

// ---------------- 可操作性检查 ----------------

test('检查：节点不在页面上了、看不见、被禁用、不能输，各报各的原因', () => {
  const body = page(`<button>正常</button>
    <button disabled>自己禁用</button>
    <fieldset disabled><button>随组禁用</button></fieldset>
    <div aria-disabled="true"><button>无障碍禁用</button></div>
    <div aria-disabled="false"><button>没有禁用</button></div>
    <div>不是输入框</div>
    <input readonly value="x">
    <input type="checkbox" aria-label="勾">
    <textarea></textarea>
    <div contenteditable>可编辑区</div>`);
  const find = (sel, text) => all(body, sel).find((e) => e.textContent.trim() === text || e.getAttribute('aria-label') === text);
  assert.equal(probe(find('button', '正常'), 'click').actionable, true);
  assert.deepEqual(probe(find('button', '自己禁用'), 'click'), { actionable: false, reason: 'disabled' });
  assert.deepEqual(probe(find('button', '随组禁用'), 'click'), { actionable: false, reason: 'disabled' });
  assert.deepEqual(probe(find('button', '无障碍禁用'), 'click'), { actionable: false, reason: 'disabled' });
  assert.equal(probe(find('button', '没有禁用'), 'click').actionable, true);
  const [ro, cb, ta] = [all(body, 'input[readonly]')[0], all(body, 'input[type="checkbox"]')[0], all(body, 'textarea')[0]];
  const plain = find('div', '不是输入框');
  assert.deepEqual(probe(find('div', '不是输入框'), 'fill'), { actionable: false, reason: 'not-editable' });
  assert.deepEqual(probe(ro, 'fill'), { actionable: false, reason: 'not-editable' });
  assert.deepEqual(probe(cb, 'fill'), { actionable: false, reason: 'not-editable' });
  assert.equal(probe(ta, 'fill').actionable, true);
  assert.equal(probe(find('div', '可编辑区'), 'fill').actionable, true);
  assert.equal(probe(plain, 'scroll').actionable, true, '只要求看得见的动作不查禁用与命中');
  // 摘下来：不在页面上了
  const gone = find('button', '正常');
  gone.parentNode.removeChild(gone);
  assert.deepEqual(probe(gone, 'click'), { actionable: false, reason: 'detached' });
  mustGoRed(() => {
    const b = page('<fieldset disabled><button>随组禁用</button></fieldset>');
    const bad = mutant('PROBE_FN', "if (el.matches(':disabled')) return false;", '');
    assert.equal(bad.call(all(b, 'button')[0], { needs: NEEDS.click, align: 'center' }).reason, 'disabled');
  });
});

test('检查：先按这一轮的对齐滚进视野，再量中心点与矩形', () => {
  const body = page('<button id="b">甲</button>');
  const b = at(all(body, '#b')[0], 100, 200, 40, 60);
  assert.deepEqual(probe(b, 'click'), { actionable: true, x: 640, y: 360, rect: [620, 330, 40, 60] });
  assert.deepEqual(b._scrolls, [{ block: 'center', inline: 'center', behavior: 'instant' }]);
  b._box = { left: 100, top: 200, width: 40, height: 60 };
  assert.equal(probe(b, 'hover', 'end').actionable, true);
  assert.equal(b._scrolls[1].block, 'end');
});

test('检查：滚不进视野的不算能操作', () => {
  const body = page('<button>甲</button>');
  const b = all(body, 'button')[0];
  b._box = { left: 0, top: 2000, width: 40, height: 60 };
  b._onScroll = () => {};                           // 页面把它钉在视口外面，怎么滚都不进来
  assert.deepEqual(probe(b, 'click'), { actionable: false, reason: 'outside-viewport', rect: [0, 2000, 40, 60] });
});

test('检查：中心点被别的东西盖着就不算能操作，并说出是谁盖的；只要求看得见的动作不受影响', () => {
  const body = page('<button id="b">甲</button><div id="cover" aria-label="遮罩">关闭</div>');
  const b = at(all(body, '#b')[0], 0, 0, 100, 40);
  b._onScroll = () => {};                           // 页面把它钉在这儿，怎么滚都不动
  at(all(body, '#cover')[0], 0, 0, 300, 100);        // 浮层盖在按钮上
  assert.deepEqual(probe(b, 'click'), {
    actionable: false, reason: 'covered', rect: [0, 0, 100, 40], obstruction: '<div#cover> 遮罩' });
  assert.equal(probe(b, 'scroll').actionable, true, '只要求看得见的动作不查中心点');
  const open = all(body, '#cover')[0];
  open.removeAttribute('aria-label');
  open.attrs.id = '';
  assert.equal(probe(b, 'click').obstruction, '<div> 关闭');
  open._box = { left: 0, top: 200, width: 300, height: 100 };    // 浮层挪开了
  assert.equal(probe(b, 'click').actionable, true);
  mustGoRed(() => {
    const bd = page('<button id="b">甲</button><div id="cover">关闭</div>');
    at(all(bd, '#b')[0], 0, 0, 100, 40)._onScroll = () => {};
    at(all(bd, '#cover')[0], 0, 0, 300, 100);
    const bad = mutant('PROBE_FN', 'if (n2 === el) {', 'if (n2 !== null) {');
    assert.equal(bad.call(all(bd, '#b')[0], { needs: NEEDS.click, align: 'center' }).reason, 'covered');
  });
});

test('检查：中心点落在自己里面的东西上也算；自己收不到指针事件时如实说落到了谁身上', () => {
  const body = page('<button id="b"><span>甲</span></button><button id="ghost">乙</button>');
  const b = all(body, '#b')[0];
  at(all(b, 'span')[0], 20, 5, 80, 20);              // 点在里面的文字上
  assert.equal(probe(b, 'click').actionable, true);
  const ghost = all(body, '#ghost')[0];
  ghost._onScroll = () => {};
  ghost._noHit = true;                               // 指针事件穿过去，落在外层上
  const r = probe(ghost, 'click');
  assert.equal(r.reason, 'covered');
  assert.match(r.obstruction, /^自己收不到指针事件（落到了外层 <body>/);
});

test('检查：下拉选项的检查落在它所属的下拉框上', () => {
  const body = page('<select aria-label="省份"><option value="a">甲</option></select>');
  const opt = all(body, 'option')[0];
  assert.equal(probe(opt, 'click').actionable, true);
  assert.equal(all(body, 'select')[0]._scrolls.length, 1);
});

// ---------------- 节点被换掉之后按角色加名字重找 ----------------

test('重找：只认看得见的、同名里唯一的那个', () => {
  const body = page(`<button>登录</button>
    <button style="display:none">登录</button>
    <input type="text" aria-label="账号">
    <input type="checkbox"><label for="c">记住我</label>
    <div role="button">自定义</div>`);
  all(body, 'input[type="checkbox"]')[0].attrs.id = 'c';
  const [login, hidden, account, cb, custom] = all(body, 'button, input, div[role="button"]');
  assert.equal(FN.FIND_FN('button', '登录'), login);
  assert.equal(FN.FIND_FN('button', ' 登录 '), login, '名字两头的空白不算');
  assert.equal(FN.FIND_FN('textbox', '账号'), account);
  assert.equal(FN.FIND_FN('checkbox', '记住我'), cb, '关联的 label 也算名字');
  assert.equal(FN.FIND_FN('button', '自定义'), custom, '显式声明角色的也算按钮');
  assert.equal(FN.FIND_FN('button', '登 录'), null);
  assert.equal(FN.FIND_FN('textbox', '密码'), null);
  hidden._style = {};
  at(hidden, 0, 0, 120, 30);
  assert.equal(FN.FIND_FN('button', '登录'), null, '两个看得见的同名：不知道是哪个，不认');
  mustGoRed(() => {
    const bd = page('<button>登录</button><button>登录</button>');
    const bad = mutant('FIND_FN', 'return out.length === 1 ? out[0] : null;', 'return out.length >= 1 ? out[0] : null;');
    assert.equal(bad('button', '登录'), null);
  });
});

// ---------------- 聚焦、勾选状态、能不能输 ----------------

test('聚焦：成了说明焦点在它或它里面的东西上；按键前核一下焦点还在不在它身上', () => {
  const body = page('<input id="i"><div id="e" contenteditable><span id="s">字</span></div>'
    + '<div id="pop" aria-label="弹层"></div>');
  const [i, e, s, pop] = all(body, '#i, #e, #s, #pop');
  assert.equal(FN.FOCUS_FN.call(i), true);
  assert.equal(doc.activeElement, i);
  assert.equal(FN.FOCUS_FN.call(s), true, '焦点落在它里面的文字上');
  assert.deepEqual(FN.FOCUS_OWNER_FN.call(e), { ok: true });
  FN.FOCUS_FN.call(pop);
  assert.deepEqual(FN.FOCUS_OWNER_FN.call(i), { ok: false, why: '被 <div> 弹层 抢走了' });
  pop.removeAttribute('aria-label');
  assert.deepEqual(FN.FOCUS_OWNER_FN.call(i), { ok: false, why: '被 <div> pop 抢走了' });
  doc.activeElement = null;
  assert.deepEqual(FN.FOCUS_OWNER_FN.call(i), { ok: false, why: '被 <?>  抢走了' });
  i.parentNode.removeChild(i);
  assert.equal(FN.FOCUS_FN.call(i), null);
  assert.deepEqual(FN.FOCUS_OWNER_FN.call(i), { ok: false, why: 'detached' });
});

test('勾选状态：原生控件看 checked，自己画的看 aria-checked', () => {
  const body = page('<input type="checkbox" checked><span role="switch" aria-checked="true">开</span>'
    + '<span role="checkbox" aria-checked="mixed">半</span><span role="checkbox" aria-checked="false">关</span>'
    + '<span role="checkbox">没说</span>');
  const [native, on, mixed, off, none] = all(body, 'input, span');
  assert.deepEqual([native, on, mixed, off, none].map((e) => FN.CHECKED_FN.call(e)), [true, true, true, false, false]);
  native.checked = false;
  assert.equal(FN.CHECKED_FN.call(native), false);
  native.parentNode.removeChild(native);
  assert.equal(FN.CHECKED_FN.call(native), null);
  mustGoRed(() => {
    const bd = page('<span role="checkbox" aria-checked="mixed">半</span>');
    const bad = mutant('CHECKED_FN', "a === 'true' || a === 'mixed';", "a === 'true';");
    assert.equal(bad.call(all(bd, 'span')[0]), true);
  });
});

test('能不能输：原生输入框、多行框、可编辑区；只读的、按钮类的、勾选类的不算', () => {
  const body = page(`<input><input readonly><input type="checkbox"><input type="button">
    <input type="range"><input type="search"><textarea></textarea><div contenteditable></div><div></div>
    <input type="hidden"><input disabled>`);
  const els = all(body, 'input, textarea, div');
  assert.deepEqual(els.map((e) => FN.EDITABLE_FN.call(e)),
    [true, false, false, false, false, true, true, true, false, false, true]);
  assert.equal(FN.FIRST_EDITABLE_FN.call(null), els[0]);
  all(body, 'input')[0]._box = { left: 0, top: 0, width: 0, height: 0 };
  assert.equal(FN.FIRST_EDITABLE_FN.call(null), els[5], '看不见的输入框跳过');
  const gone = all(body, 'div')[1];
  gone.parentNode.removeChild(gone);
  assert.equal(FN.EDITABLE_FN.call(gone), false);
  mustGoRed(() => {
    const bd = page('<input readonly><input>');
    const bad = mutant('EDITABLE_FN', '!el.readOnly &&', 'true &&');
    assert.equal(bad.call(all(bd, 'input')[0]), false);
  });
});

test('取中心点：先滚进视野再量；不在页面上的返回空', () => {
  const body = page('<button id="b">甲</button>');
  const b = all(body, '#b')[0];
  b._box = { left: 10, top: 3000, width: 40, height: 20 };
  assert.deepEqual(FN.CENTER_FN.call(b), { x: 640, y: 360 });
  b.parentNode.removeChild(b);
  assert.equal(FN.CENTER_FN.call(b), null);
});

// ---------------- 等条件、键盘探针、下拉框选项 ----------------

test('等条件：文字出现 / 消失、加载状态', () => {
  page('<p>加载中</p>');
  const run = (o) => FN.WAIT_FN(o);
  assert.equal(run({ text: '加载' }), true);
  assert.equal(run({ text: '完成' }), false);
  assert.equal(run({ text_gone: '完成' }), true);
  assert.equal(run({ text_gone: '加载' }), false);
  for (const [state, load, loaded] of [['loading', false, false], ['interactive', true, false], ['complete', true, true]]) {
    doc.readyState = state;
    assert.deepEqual([run({ load: true }), run({ loaded: true })], [load, loaded]);
  }
  assert.equal(run({}), true, '没给条件：立刻成立');
});

test('键盘探针：挂一次监听，取走记下的按键并清空', () => {
  page('');
  assert.equal(FN.KEY_ARM_FN.call(null), true);
  assert.equal(FN.KEY_ARM_FN.call(null), true);
  assert.equal(keyListeners.keydown.length, 1, '不重复挂');
  assert.deepEqual(FN.KEY_TAKE_FN.call(null), [], '还没按键：空的');
  for (const fn of keyListeners.keydown) fn({ key: 'Shift' });
  assert.deepEqual(FN.KEY_TAKE_FN.call(null), ['Shift']);
  assert.deepEqual(FN.KEY_TAKE_FN.call(null), []);
  mustGoRed(() => {
    const bad = mutant('KEY_TAKE_FN', 'globalThis.__fcKeys = [];', '');
    for (const fn of keyListeners.keydown) fn({ key: 'Shift' });
    assert.deepEqual(bad.call(null), []);
  });
});

test('下拉框选一项：不是下拉框、没这一项各报各的；选上了派发 input 与 change 并冒泡', () => {
  const body = page('<select id="s"><option value="a">甲</option><option>乙</option></select><button id="b">不是</button>');
  const [s, b] = [all(body, '#s')[0], all(body, '#b')[0]];
  assert.equal(FN.SELECT_FN.call(b, '', '甲'), '{"ok":false,"why":"notselect"}');
  assert.equal(FN.SELECT_FN.call(s, 'z', ''), '{"ok":false,"why":"noopt","opts":"a=甲 | 乙=乙"}');
  assert.equal(FN.SELECT_FN.call(s, '', '没有'), '{"ok":false,"why":"noopt","opts":"a=甲 | 乙=乙"}');
  assert.deepEqual(JSON.parse(FN.SELECT_FN.call(s, 'a', '')), { ok: true, value: 'a', text: '甲' });
  assert.deepEqual(JSON.parse(FN.SELECT_FN.call(s, '', '乙')), { ok: true, value: '乙', text: '乙' },
    '没给 value 的选项按文字选');
  assert.equal(s.value, '乙');
  assert.deepEqual(s._events, ['input', 'change', 'input', 'change'], '每选一次派发一对');
  assert.deepEqual(body._events, ['input', 'change', 'input', 'change'], '事件冒泡到上层');
  mustGoRed(() => {
    const bd = page('<select id="s"><option>甲</option></select>');
    const bad = mutant('SELECT_FN', "(v && o.value === v) || (t && (o.text || '').trim() === t)", '(v && o.value === v)');
    assert.deepEqual(JSON.parse(bad.call(all(bd, '#s')[0], '', '甲')), { ok: true, value: '甲', text: '甲' });
  });
});
