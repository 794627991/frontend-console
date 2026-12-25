// 终端主面板（.term-area）的 React 壳：工具栏 + 输出区（xterm 容器 / 底垫 / 搜索分栏）。
// xterm 容器内部由 xterm 自己管（命令式区，不接管）；搜索输入框不受控（控制器直接读 value），
// 命中列表与计数走仓库；工具栏按钮经 ctl.action 分派。shell 终端不渲染工具栏。
import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import { termShellApi } from './term-shell-state.js';

termShellApi.flush = (fn) => flushSync(fn);

// 固定隐藏态用模块常量对象：React 19 按引用等值跳过，控制器改的 display 不被重渲染冲掉
const HIDE = { display: 'none' };
const SHOW_FLEX = { display: 'flex' };
const SHOW_BLOCK = { display: 'block' };
const _icoObj = new Map();
function icoObj(h) { let o = _icoObj.get(h); if (!o) { o = { __html: h }; _icoObj.set(h, o); } return o; }

function Toolbar({ st, ctl }) {
  return (
    <div className="term-toolbar">
      <button className={'lv-btn term-tb-pause' + (st.paused ? ' active' : '')} title="暂停/恢复滚屏" onClick={() => ctl.action('pause')}>
        <span dangerouslySetInnerHTML={icoObj(st.paused ? ICO16.play : ICO16.pause)} /> {st.paused ? '继续' : '暂停'}
      </button>
      <button className="lv-btn term-tb-clear" title="清屏（只清显示，缓冲历史不丢）" onClick={() => ctl.action('clear')}>⊘ 清屏</button>
      <button className="lv-btn term-tb-newlog" title="从此刻起记录到新日志文件" onClick={() => ctl.action('newlog')}>＋<span dangerouslySetInnerHTML={icoObj(ICO16.clipboard)} /> 新日志</button>
      <button className="lv-btn term-tb-ctrlc" title="发送 Ctrl-C 中断" onClick={() => ctl.action('ctrlc')}>^C</button>
      <button className="lv-btn term-tb-ctrld" title="发送 Ctrl-D (EOF)" onClick={() => ctl.action('ctrld')}>^D</button>
      <button className="lv-btn term-tb-break" title="发送 BREAK 信号（魔法键 / U-Boot 中断；快捷键 Ctrl+Break / Ctrl+Shift+Pause）" onClick={() => ctl.action('brk')}>BREAK</button>
      <button className="lv-btn term-tb-jump" title="跳到底部跟随实时 (Ctrl+End)" onClick={() => ctl.action('jump')}>⤓ 跳底</button>
      <button className={'lv-btn term-tb-ts' + (st.ts ? ' active' : '')} title="时间戳注入：新输出行首加 [HH:MM:SS.mmm]，排障定位用" onClick={() => ctl.action('ts')}>
        <span dangerouslySetInnerHTML={icoObj(ICO16.clock)} /> 时间戳
      </button>
    </div>
  );
}

function SearchResults({ st, ctl }) {
  return (
    <div className="term-search-results">
      {st.searchHits.map((l, i) => {
        const text = String(l.text || '').replace(/\r/g, '');
        return (
          <div key={i} className={'hline' + (i === st.searchActive ? ' active' : '')} data-idx={i} title={text}
               onClick={() => ctl.hitClick(i)}>
            <span className="hrow">{l.row}</span> {text}
          </div>
        );
      })}
      {st.searchDone && !st.searchHits.length ? (
        <div style={{ padding: '10px', color: 'var(--muted)' }}>无命中</div>
      ) : null}
    </div>
  );
}

export function TermShell({ portId, withToolbar, store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  return (
    <>
      {withToolbar !== false ? <Toolbar st={st} ctl={ctl} /> : null}
      <div className="output-wrap">
        <div className="xterm-wrap" data-xterm={portId}></div>
        <div className="xterm-bottom-pad"></div>
        <div className="term-search-splitter" style={st.searchOpen ? SHOW_BLOCK : HIDE}></div>
        <div className="term-search-pane" style={st.searchOpen ? SHOW_FLEX : HIDE}>
          <div className="term-search-head">
            <input type="text" name="term_search_q" className="term-search-input" placeholder="查找关键字…（回车搜索全部，Shift+回车跳下一个）" autoComplete="off" />
            <input type="text" name="term_search_ex" className="term-search-exclude" placeholder="排除（多个用 | 分隔，支持正则）" title="命中行含任一排除模式则剔除。多个用 | 分隔，支持正则。例：bsp.err | timeout" autoComplete="off" />
            <span className="term-search-count">{st.searchCount === 'busy' ? <><span className="spin">✳</span> 搜索中…</> : st.searchCount}</span>
            <button className="btn ghost term-search-collapse" title="折叠分栏" onClick={() => ctl.toggleSearch()}>{st.searchOpen ? '▾' : '▴'}</button>
          </div>
          <SearchResults st={st} ctl={ctl} />
        </div>
      </div>
    </>
  );
}

export function mountTermShell(host, store, ctl, opts) {
  const root = createRoot(host);
  const portId = opts && opts.portId;
  const withToolbar = !opts || opts.withToolbar !== false;
  try {
    termShellApi.flush(() => root.render(<TermShell portId={portId} withToolbar={withToolbar} store={store} ctl={ctl} />));
  } catch (e) {
    try { root.unmount(); } catch (_) {}
    throw e;
  }
  return { root, unmount() { try { termShellApi.flush(() => root.unmount()); } catch (_) { try { root.unmount(); } catch (_) {} } } };
}

termShellApi.mount = mountTermShell;
