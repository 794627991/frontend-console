// 测「异步回来认过期」用的脚手架：从真实源码里切出被测的那一段，配上可控的假请求、假的界面
// 元素真跑。不剪源码、不改源码、不落盘，只依赖 Node 内置模块。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot } from './load-web.mjs';

/** 读 web/js 下某个文件的原样源码。 */
export const readWeb = (rel) => fs.readFileSync(path.join(projectRoot, 'web', 'js', rel), 'utf8');

/** 从 from 起、到其后第一处 end 为止，切出一段源码（含首尾）。 */
export function cut(src, from, end) {
  const a = src.indexOf(from);
  assert.ok(a >= 0, '找不到 ' + from);
  const b = src.indexOf(end, a + from.length);
  assert.ok(b > a, '找不到收尾 ' + JSON.stringify(end));
  return src.slice(a, b + end.length);
}

/** 改坏一处源码（变异对照用）；没命中就说明对照自己失效了。 */
export function mutant(src, from, to) {
  assert.ok(src.includes(from), '变异没有命中：' + JSON.stringify(String(from).slice(0, 70)));
  return src.replace(from, to);
}

/** 让微任务排空。 */
export const tick = () => new Promise((r) => setImmediate(r));

/** 可控的请求：每一趟都挂起，测试决定谁先回来、回什么。 */
export function fakeFetch() {
  const queue = [];
  const fetch = (url, opts) => new Promise((resolve, reject) => {
    queue.push({ url: String(url), body: opts && opts.body, resolve, reject });
  });
  const settle = async (i, fn) => { fn(queue[i]); await tick(); await tick(); };
  return {
    fetch, queue,
    reply: (i, payload) => settle(i, (q) => q.resolve({ json: async () => payload })),
    fail: (i, err) => settle(i, (q) => q.reject(err)),
    raw: (i, value) => settle(i, (q) => q.resolve(value)),       // 请求封装自己 json 过了：直接回结果对象
  };
}

/** 假元素：innerHTML 与 textContent 每次赋值都记下来，子元素、监听与事件回调都留着可点。 */
export function el(tag) {
  const e = {
    tag, html: [], text: [], children: [], dataset: {}, style: {}, listeners: {}, found: {},
    value: '', checked: false,
    classList: { add() {}, remove() {}, toggle() {}, contains: () => false },
    appendChild: (c) => { e.children.push(c); },
    addEventListener: (type, fn) => { (e.listeners[type] = e.listeners[type] || []).push(fn); },
    querySelector: () => el('span'),
    querySelectorAll: (sel) => e.found[sel] || [],
  };
  Object.defineProperty(e, 'innerHTML', {
    set: (v) => { e.html.push(String(v)); },
    get: () => e.html[e.html.length - 1] || '',
  });
  Object.defineProperty(e, 'textContent', {
    set: (v) => { e.text.push(String(v)); },
    get: () => e.text[e.text.length - 1] || '',
  });
  return e;
}

/** 把切出来的源码当函数体执行；deps 的每个键是函数体里能直接用的名字。 */
export function run(body, deps, tail) {
  return new Function(...Object.keys(deps), body + '\n' + tail)(...Object.values(deps));
}
