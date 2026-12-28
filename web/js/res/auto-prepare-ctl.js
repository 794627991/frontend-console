// 首启自动准备的状态卡的控制器。
//
// 用户令：所有资源首启自动装，用户不用点任何东西。但装到哪了、为什么没装成、怎么暂停 /
// 继续 / 重试，得有个地方看得到、点得动。装什么、失败几次不再试全在后端（res_prepare）；
// 这里只读 /api/resources/prepare 与任务轮询，不自己决定任何事。
//
// 进度不另起轮询器：订阅 resources.js 的任务轮询（ResPanel.onPoll），全应用仍然只有
// 跟随任务的那一个在发请求。没任务在跑、又有没装好的项时，隔几秒重读一次状态（后端
// 的探测有 60 秒缓存，这一次读只是读文件）。
//
// 纯逻辑在 auto-prepare-pure.js（两个纯函数按标记切出来测）；React 渲染层在
// auto-prepare.jsx（注册 mountPane 回调，挂载与对外导出也在那里）。
import { createStore } from '../core/store.js';
import { timeout } from '../core/timers.js';
import { ResPanel } from './resources.js';
import { autoModel } from './auto-prepare-pure.js';

export const apApi = { mountPane: null };

// 仓库快照：snap = /api/resources/prepare 的回答，poll = 最近一次任务进度（读不到为 null），
// headErr = 读取失败时整行替换的文案（空串 = 没失败），say = 操作失败提示（显示在卡底部）。
const INIT = {
  snap: null, poll: null, headErr: '', say: '',
  swDisabled: false, failMs: 0, loaded: false,
};

// 往 host 里挂一张状态卡。返回撤掉它的函数（停刷新、退订进度）。
// opts.follow：任务开始（或发现已有任务在跑）后让设置页去跟随它；其余默认走 resources.js 与后端接口，测试可以换。
export function mountAutoPrepare(host, opts = {}) {
  const act = opts.act || ((action, kind) => ResPanel.prepareAct(action, kind));
  const follow = opts.follow || (() => ResPanel.follow({}));
  const fetchPrepare = opts.fetchPrepare ||
    (async () => (await fetch('/api/resources/prepare')).json());
  const setEnabled = opts.setEnabled || (async (on) => (await fetch('/api/resources/auto_prepare', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on }),
  })).json());
  const onPoll = opts.onPoll || ((fn) => ResPanel.onPoll(fn));

  const sig = new AbortController();
  const store = createStore({ ...INIT });
  let stopped = false, watching = false, inFlight = false, timer = null, offPoll = null;
  let root = null, mo = null;

  function stop() {
    if (stopped) return;
    stopped = true;
    sig.abort();
    if (timer) { clearTimeout(timer); timer = null; }
    if (offPoll) { offPoll(); offPoll = null; }
    try { if (root && root.unmount) root.unmount(); } catch (_) {}
    if (mo) { try { mo.disconnect(); } catch (_) {} }
  }

  // 状态读不到（后端重启、连接断了）不能就此卡死在「状态读取失败」：隔一会儿再读，越失败
  // 越慢（6 秒起、最长一分钟），读到了就恢复常速。任务轮询器断掉之后，这张卡全靠这
  // 一次次重读自己缓过来——后端回来了、任务还在跑，refresh 会重新把它接上
  function _retryLater() {
    const fm = store.get().failMs;
    const next = Math.min(fm ? fm * 2 : 6000, 60000);
    store.set({ failMs: next });
    schedule(next);
  }

  function schedule(ms) {
    if (timer) clearTimeout(timer);
    timer = timeout(() => { timer = null; refresh(); }, ms, sig.signal);
  }

  async function refresh() {
    if (stopped) return;
    if (!host.isConnected) { stop(); return; }
    if (inFlight) return;
    inFlight = true;
    try {
      const j = await fetchPrepare();
      if (stopped) return;
      if (!j || !j.ok || !Array.isArray(j.order)) {
        store.set({ snap: null, headErr: '状态读取失败' });
        _retryLater();
        return;
      }
      store.set({ failMs: 0, snap: j, headErr: '', loaded: true });   // 读到了恢复常速
      if (j.running) {
        if (!watching) { watching = true; follow(); }
      } else {
        watching = false;
        store.set({ poll: null });
      }
    } catch (e) {
      if (!stopped) {
        store.set({ headErr: '状态读取失败：' + (e && e.message ? e.message : e) });
        _retryLater();
      }
      return;
    } finally {
      inFlight = false;
    }
    if (stopped) return;
    // 没任务在跑、又有没装好的：隔几秒再看一眼（这一轮可能马上由后端开始）
    const s = store.get();
    const m = autoModel(s.snap, s.poll);
    if (!m.running && !m.done) schedule(6000);
  }

  offPoll = onPoll((s) => {
    if (stopped) return;
    if (s && s.done) { watching = false; store.set({ poll: null }); refresh(); }
    else store.set({ poll: s });
  });

  async function doAct(action, kind) {
    store.set({ say: '' });
    try {
      const j = await act(action, kind);
      if (stopped) return;
      const err = String((j && j.err) || '');
      if (j && j.ok && j.started) { watching = true; follow(); }
      else if (j && j.ok === false && /已有安装任务/.test(err)) { watching = true; follow(); }
      else if (j && j.ok === false) store.set({ say: err || '操作没有成功' });
      await refresh();
    } catch (e) {
      if (!stopped) store.set({ say: '操作没有成功：' + (e && e.message ? e.message : e) });
    }
  }

  async function toggle(on) {
    store.set({ swDisabled: true });
    try {
      const j = await setEnabled(on);
      if (stopped) return;
      if (!j || !j.ok) {
        store.set({ swDisabled: false, say: '开关没有保存成功：' + ((j && j.err) || '') });
        return;
      }
      store.set({ swDisabled: false });
      await refresh();
    } catch (e2) {
      if (!stopped) {
        store.set({ swDisabled: false, say: '开关没有保存成功：' + (e2 && e2.message ? e2.message : e2) });
      }
    }
  }

  const ctl = {
    act: (action, kind) => doAct(action, kind),
    toggle: (on) => toggle(on),
    compact: !!opts.compact,
  };
  if (typeof opts.onState === 'function') store.subscribe((s) => { opts.onState(s); });
  if (typeof opts.onCtl === 'function') opts.onCtl(ctl);

  if (apApi.mountPane) root = apApi.mountPane(host, store, ctl);
  // 分区被换掉了 / 宿主收起：卸载根、停一切（与 profile-models 的观察器同一做法）
  if (typeof MutationObserver === 'function' && host.isConnected === true) {
    mo = new MutationObserver(() => { if (!host.isConnected || host.hidden) { mo.disconnect(); stop(); } });
    mo.observe(document.body, { childList: true, subtree: true });
    mo.observe(host, { attributes: true, attributeFilter: ['hidden'] });
  }
  refresh();
  return stop;
}
