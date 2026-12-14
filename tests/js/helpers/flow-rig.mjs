// 会话流的 React 组件在 node 里渲染的公共夹具：装极简 DOM、把碰界面的依赖换成只写被用到的那几个导出的替身、
// 加载组件，再给出「造一份投影 → 拿到展示单元 → 渲染成 HTML 串」的三样。
//
// 渲染走 react-dom/server 的 renderToStaticMarkup：组件挂载之后才做的事（effects、布局效果、订阅）一件都不跑，
// 量的是「把一份数据画成 HTML」这一件——开合靠视图记忆（viewmem.js）的初值给，点击之后的重画不在这里测。
// Markdown 的渲染在这里用最简单的替身（整段转义包一个 <p>）：真的渲染器由 big-session.test.mjs 带着跑；附件片是真的
// （ask-md.js 里那一段函数的源码——那个模块的其余部分要真界面，整个加载不了）。流出中的正文要找顶层块（按块
// 稳定），那一个函数也取真身：取实例与围栏归一化走真的 base.js，Markdown-it 从 vendor 装。
// 只依赖 Node 内置模块与工程 vendor 里的 React。每个测试文件一个进程，这里装的东西互不影响。
import fs from 'node:fs';
import path from 'node:path';
import { MD_BLOCK_STARTS } from './ask-md-stub.mjs';
import { install } from './fake-dom.mjs';
import { loadSource, projectRoot, stubWeb, web } from './load-web.mjs';
import { serverRenderer } from './react-server.mjs';

const esc = '(s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")';

/** 造一份现场。调用一次就够（同一个进程里再调，已经加载过的模块换不掉）。 */
export async function flowRig() {
  install();
  stubWeb('core/util.js', 'export const esc = ' + esc + ';\nexport const showBanner = () => {};\n');
  const ask = fs.readFileSync(path.join(projectRoot, 'web/js/harness/ask-md.js'), 'utf8').replace(/\r\n/g, '\n');
  const chipsAt = ask.indexOf('  function attChipsHtml(images, files) {');
  const chipsEnd = ask.indexOf('\n  }\n', chipsAt);
  if (chipsAt < 0 || chipsEnd < chipsAt) throw new Error('ask-md.js 里找不到 attChipsHtml');
  stubWeb('harness/ask-md.js',
    "import { ICO16 } from '../core/icons.js';\nimport { esc } from '../core/util.js';\n"
    + "import { _harnessMdInstance, _hgNormalizeFences } from './base.js';\n"
    + "import MarkdownIt from '../../../vendor/markdown-it/dist/markdown-it.min.js';\n"
    + 'window.markdownit = MarkdownIt;\n'
    + 'export ' + ask.slice(chipsAt + 2, chipsEnd + 4) + '\n'
    + 'export function renderMd(s) { return "<p>" + String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;") + "</p>"; }\n'
    + MD_BLOCK_STARTS
    + 'export const _codeLazyEnhance = () => {};\nexport const codeBlockEnhance = () => {};\n'
    + 'export function copyText() { return Promise.resolve(true); }\n');
  stubWeb('harness/teamdirect.js', 'export const renderTeamDirect = () => {};\nexport const renderTeamReply = () => {};\n');
  stubWeb('harness/agentslot.js', 'export const lived = [];\nexport function setAgentLiveSink(fn) {}\n'
    + 'export function agentLiveTo(pid, txt) { return true; }\n');
  // 裸名 react 要等加载器装好才解析得了，所以在这儿动态取
  const { createElement } = await import('react');
  const render = await serverRenderer();
  const bits = await web('harness/flow/bits.js');
  const items = await web('harness/flow/items.js');
  const work = await web('harness/flow/work.js');
  const turn = await web('harness/flow/turn.js');
  const conv = await web('harness/flow/conv.js');
  const { viewMem } = await web('harness/flow/viewmem.js');
  const { convModel } = await web('harness/flow/convmodel.js');
  const { agentLive } = await web('harness/flow/agtlive.js');
  const { forgetSession } = await web('harness/flow/memory.js');

  const NOW = 1790000000000 + 3600e3;
  let sidN = 0;
  /** 一个会话视图的世界：给投影行（与可选的会话状态），快照进仓库，返回 { ctx, vm, model, units() }。
   *  「此刻」是整份夹具固定的那一个（最后一个回合之后一小时）。 */
  const world = (rows, state) => {
    const listeners = [];
    const store = {
      snap: { rows, state: state || {}, seq: 0, epoch: 'e1' }, sid: 'rig-' + (++sidN),
      subscribe(fn) { listeners.push(fn); return () => { const i = listeners.indexOf(fn); if (i >= 0) listeners.splice(i, 1); }; },
      push(ev) { for (const fn of listeners.slice()) fn(ev); },
    };
    const model = convModel(store, { quiet: true, now: () => NOW });
    store.push({ kind: 'snapshot', snap: store.snap });
    const vm = viewMem(store.sid);
    // 滚动容器是会话页自己的那一个（宿主交在 ctx.scrollEl 上）：时间线渲染时要问它多高
    const scrollEl = { clientHeight: 600, clientTop: 0, scrollTop: 0, getBoundingClientRect: () => ({ top: 0 }) };
    const ctx = { model, vm, agents: agentLive(), hooks: {}, signal: new AbortController().signal, still: true, scrollEl };
    return { store, model, vm, ctx, sid: store.sid, units: () => model.get().units };
  };
  /** 把一个组件连同上下文渲染成 HTML 串。 */
  const draw = (ctx, Ctor, props) => render(createElement(bits.FlowCtx.Provider, { value: ctx },
    createElement(Ctor, props || {})));
  /** 整个回合画出来。pick 是从展示单元里挑一个的判据（不给就取第一个）。 */
  const turnHtml = (w, pick) => {
    const u = pick ? w.units().find(pick) : w.units()[0];
    if (!u) throw new Error('没有这样的回合');
    return draw(w.ctx, turn.Turn, { unit: u });
  };
  /** 用完清掉这个会话的视图记忆（每个会话号只用一次，其实不清也不串；留给要反复用同一个号的用例）。 */
  const forget = (sid) => forgetSession(sid);
  return { createElement, render, world, draw, turnHtml, forget, bits, items, work, turn, conv };
}

/** 渲染期间 React 报的错与警告（key 重复、属性类型不对都是 console.error）：用例结束前必须一条都没有。 */
export function watchErrors(t) {
  const errs = [];
  const said = console.error;
  console.error = (...a) => { errs.push(a.map((x) => (x && x.stack) || String(x)).join(' ')); };
  t.after(() => {
    console.error = said;
    if (errs.length) throw new Error('渲染期间报了错：' + errs.join('\n'));
  });
}

/** 改坏一处产物源码再加载；没命中就说明对照自己失效了。rel 是 web/js 下的位置（如 'harness/flow/items.js'）。 */
export async function mutantOf(rel, from, to) {
  const src = fs.readFileSync(path.join(projectRoot, 'web', 'js', rel), 'utf8').replace(/\r\n/g, '\n');
  const bad = src.replace(from, to);
  if (bad === src) throw new Error('变异没有命中：' + String(from).slice(0, 60));
  return loadSource(bad + '\n// ' + Math.random() + '\n', rel);
}
