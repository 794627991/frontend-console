// 排队浮层底下的留白（sessions.js 的 _qsRoll）：留白只为「让最后一条消息能滚出浮层」，内容本来就放得下时不留。
// 钉的是量法：内容高从内容列的盒子底量，不从滚动容器的 scrollHeight 量——scrollHeight 至少是 clientHeight，还带着
// 容器自己的 padding-bottom。内容不满一屏时，清零态量到的「自然高」是视口高本身、判成要补；补完再量、减掉留白又
// 判成不要，每量一次翻一次（最后一条消息间歇被浮层盖住、滚动位置跟着跳）。
// 做法：从 sessions.js 切出那两段真源码，配一个照浏览器规矩报数的假容器（带滚动维度：盒子的视口坐标随
// scrollTop 平移——没有这一维，内容超一屏又贴底时判据跟着自己补的留白翻转这类毛病现形不了），连着量几帧看留白稳不稳。
// 每条带变异对照。只依赖 Node 内置模块，不写盘。
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { projectRoot } from './helpers/load-web.mjs';
import { cut, run } from './helpers/async-rig.mjs';

const SE = fs.readFileSync(path.join(projectRoot, 'web/js/harness/sessions.js'), 'utf8').replace(/\r\n/g, '\n');
const HEIGHT = cut(SE, '  function _hgFlowContentHeight() {', '\n  }\n');
const ROLL = cut(SE, '  const _qsRoll = rafSlot((roll) => {', '\n  });\n');
/** 对照一（从 scrollHeight 里减掉自己写的留白的量法）：量到的是被撑满的视口，不是内容。 */
const OLD_HEIGHT = HEIGHT.replace(/return col\.getBoundingClientRect\(\)\.bottom[\s\S]*?\|\| 0\);/,
  'return _hgFlow.scrollHeight - (parseFloat(_hgFlow.style.paddingBottom) || 0);');
assert.notEqual(OLD_HEIGHT, HEIGHT, '对照没有命中：_hgFlowContentHeight 的量法变了');
/** 对照二（判据反过来：放得下才留）。 */
const FLIP = ROLL.replace('_hgFlowContentHeight() > _hgFlow.clientHeight - qh', '_hgFlowContentHeight() <= _hgFlow.clientHeight - qh');
assert.notEqual(FLIP, ROLL, '对照没有命中：_qsRoll 的判据变了');

/** 假的会话页：content 是内容列的高，view 是容器看得见的高，queue 是浮层的高（0 = 没有排队的话）。
 *  容器照浏览器的规矩报数——scrollHeight 是「内容 + 自己的留白」与视口高取大；内容列盒子的视口坐标随
 *  scrollTop 平移（贴底时盒子的底只到容器视口底，量到的不再是「到内容顶的距离」）。量一次算一帧。
 *  stick = 贴底的用户：写了留白就跟着新的最底走（回底链每帧把 scrollTop 送回 max）。 */
function rig({ content, view, queue = 0, column = true, height = HEIGHT, roll = ROLL, stick = false }) {
  const st = { pad: 0, content, top: 0, scroll: 0 };
  const col = { getBoundingClientRect: () => ({ bottom: st.top - st.scroll + st.content }) };
  const vars = {};
  const flow = {
    style: {
      get paddingBottom() { return st.pad + 'px'; },
      // 浏览器规矩：写 padding-bottom 不动 scrollTop，只是滚动上限跟着变；贴底的跟着新的最底走，
      // 不在底部的 clamp 进新范围
      set paddingBottom(v) {
        st.pad = parseFloat(v);
        const max = Math.max(0, st.content + st.pad - view);
        st.scroll = stick ? max : Math.min(st.scroll, max);
      },
    },
    parentElement: { style: { getPropertyValue: (k) => vars[k] || '', setProperty: (k, v) => { vars[k] = v; } } },
    clientHeight: view, clientTop: 0,
    get scrollTop() { return st.scroll; },
    get scrollHeight() { return Math.max(view, st.content + st.pad); },
    querySelector: () => (column ? col : null),
    getBoundingClientRect: () => ({ top: st.top }),
  };
  const queueEl = { style: { display: queue ? '' : 'none' }, offsetHeight: queue };
  const bottom = [];
  const one = run(height + '\n' + roll + '\nreturn _qsRoll;', {
    _hgFlow: flow, queueEl, _hgScrollBottom: () => { bottom.push(1); },
    getComputedStyle: () => ({ paddingTop: '0px' }),
    rafSlot: (fn) => fn,
  });
  return {
    bottom, one, st,
    qpad: () => vars['--hg-qpad'],
    scrollHeight: () => flow.scrollHeight,
    /** 连着量 n 帧，回每一帧量完的留白。 */
    pads: (n) => { const out = []; for (let i = 0; i < n; i++) { one(false); out.push(st.pad); } return out; },
  };
}

test('内容不满一屏、队列里有话：不留白，连着量几帧都是 0', () => {
  assert.deepEqual(rig({ content: 300, view: 600, queue: 118 }).pads(5), [0, 0, 0, 0, 0]);
  // 对照：换回从 scrollHeight 量的写法，留白在「补上 / 清零」之间交替
  assert.deepEqual(rig({ content: 300, view: 600, queue: 118, height: OLD_HEIGHT }).pads(4), [126, 0, 126, 0]);
  // 对照：量法对、判据反过来，头一帧就补白
  assert.deepEqual(rig({ content: 300, view: 600, queue: 118, roll: FLIP }).pads(2), [126, 126]);
  // 前提：假容器照浏览器的规矩报数——留白写进去之后 scrollHeight 跟着涨，所以旧量法减掉留白才是它以为的「内容高」
  const r = rig({ content: 650, view: 600, queue: 118, height: OLD_HEIGHT });
  assert.deepEqual([r.pads(1)[0], r.scrollHeight()], [126, 776]);
});

test('内容长到浮层盖得住最后一条：留出浮层那么高再加一点，连着量几帧都一样', () => {
  assert.deepEqual(rig({ content: 650, view: 600, queue: 118 }).pads(3), [126, 126, 126]);
  assert.deepEqual(rig({ content: 590, view: 600, queue: 118 }).pads(3), [126, 126, 126], '差一点到一屏，但浮层盖得住最后一条：也留');
  assert.deepEqual(rig({ content: 482, view: 600, queue: 118 }).pads(3), [0, 0, 0], '最后一条正好露在浮层上面：不留');
  // 滚动位置不参与：容器滚到哪儿，内容高都是同一个数
  const r = rig({ content: 650, view: 600, queue: 118 });
  assert.deepEqual(r.pads(2), [126, 126]);
  r.st.top = -400;
  assert.deepEqual(r.pads(2), [126, 126]);
  // 盒子的视口坐标随滚动平移，量法要加回 scrollTop：不贴底滚到一半，量到的仍是「到内容顶的距离」
  const mid = rig({ content: 650, view: 600, queue: 118 });
  mid.pads(1);
  mid.st.scroll = 200;
  assert.deepEqual(mid.pads(2), [126, 126]);
});

test('内容超一屏又贴底：补了留白、量一次、再量一次，判据不翻转', () => {
  // 贴底的用户正是翻转现场：补白跟着新的最底走，盒子的底被自己量下去——量法必须与滚动、与补上去的留白都无关
  const r = rig({ content: 650, view: 600, queue: 118, stick: true });
  assert.deepEqual(r.pads(4), [126, 126, 126, 126]);
  // 变异对照：拿掉 + scrollTop——量到的是「还看得见多少」，跟着贴底位置回落，
  // 补白把自己量下去、清白又把自己量回来，最后一条消息在浮层上沿跳
  const MUT = HEIGHT.replace(/ \+ \(_hgFlow\.scrollTop \|\| 0\);/, ';');
  assert.notEqual(MUT, HEIGHT, '对照没有命中：+ scrollTop 不在了');
  const m = rig({ content: 650, view: 600, queue: 118, stick: true, height: MUT });
  assert.deepEqual(m.pads(4), [126, 0, 126, 0], '变异体：判据跟着自己刚补的留白翻转');
});

test('队列空了、或者会话流的根还没挂上：不留白', () => {
  assert.deepEqual(rig({ content: 650, view: 600, queue: 0 }).pads(2), [0, 0]);
  assert.deepEqual(rig({ content: 650, view: 600, queue: 118, column: false }).pads(2), [0, 0], '内容列还不在：当没有内容');
});

test('留白同步写进父容器的 --hg-qpad（「回到最新」钮按它抬高）；只有带回底的那一帧回底', () => {
  const r = rig({ content: 650, view: 600, queue: 118 });
  assert.deepEqual([r.pads(2), r.qpad(), r.bottom], [[126, 126], '118px', []]);
  r.one(true);
  assert.deepEqual([r.qpad(), r.bottom], ['118px', [1]]);
  // 浮层收起之后留白撤掉，抬高的量跟着归零
  const none = rig({ content: 650, view: 600, queue: 0 });
  assert.deepEqual([none.pads(1), none.qpad()], [[0], '0px']);
});
