// 编辑器主面板壳的 React 渲染层：工具条（保存 / 另存为 / 重命名 / 搜索 / 大纲 / 链接 / 导出 .md /
// 编码 / 配色 / 语言下拉 / 统计 / 路径）、大纲面板空壳、链接面板空壳、编辑区（.ed-holder 由 Editor.js /
// Monaco / textarea 命令式挂载）、md 预览列空壳、搜索分栏（开合、命中计数、结果列表）。
// 命令式部分仍由 editor.js 控制器持有：它经 wrap.querySelector 取节点、往 .ed-outline-list /
// .ed-holder / .ed-md-preview / 各 select 上挂逻辑；初始隐藏用固定的 HIDE 常量（React 重渲染时
// prev===next 不触碰），搜索分栏的开合由仓库的 searchOpen 决定（两个固定对象二选一），外部改写由控制器做。
import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import { editorShellApi } from './editor-state.js';

editorShellApi.flush = (fn) => flushSync(fn);

const HIDE = { display: 'none' };
const SHOW_FLEX = { display: 'flex' };
const SHOW_BLOCK = { display: 'block' };
const SLOT = { display: 'contents' };

const ENC_OPTS = [
  ['', '编码：自动'], ['utf-8', 'UTF-8'], ['gb2312', 'GB2312'], ['gbk', 'GBK'],
  ['gb18030', 'GB18030'], ['big5', 'Big5'], ['latin-1', 'Latin-1'],
];
const LANG_OPTS = [
  ['', '语言：自动'], ['shell', 'Shell'], ['python', 'Python'], ['c', 'C'], ['cpp', 'C++'],
  ['javascript', 'JavaScript'], ['typescript', 'TypeScript'], ['json', 'JSON'], ['yaml', 'YAML'],
  ['xml', 'XML'], ['html', 'HTML'], ['css', 'CSS'], ['sql', 'SQL'], ['java', 'Java'], ['rust', 'Rust'],
  ['go', 'Go'], ['bat', 'Batch'], ['powershell', 'PowerShell'], ['perl', 'Perl'], ['ruby', 'Ruby'],
  ['lua', 'Lua'], ['markdown', 'Markdown'], ['ini', 'INI'], ['plaintext', '纯文本'],
];

const _icoObj = new Map();
function icoObj(h) { let o = _icoObj.get(h); if (!o) { o = { __html: h }; _icoObj.set(h, o); } return o; }

export function EditorShell({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const hits = st.searchHits || [];
  return (
    <div className="editor">
      <div className="log-viewer-toolbar">
        <button className="lv-btn" data-ed-action="save" title="Ctrl+S" onClick={() => ctl.action('save')}><span><span dangerouslySetInnerHTML={icoObj(ICO16.save)} /></span> 保存</button>
        <button className="lv-btn" data-ed-action="saveas" title="Ctrl+Shift+S" onClick={() => ctl.action('saveas')}>另存为…</button>
        <button className="lv-btn" data-ed-action="rename" title="给这个文件改名（标签页右键菜单里也有；标签看得见时双击标题也行）" onClick={() => ctl.action('rename')}>重命名</button>
        <button className="lv-btn" data-ed-action="search" title="Ctrl+F 全局搜索（支持正则/排除）" onClick={() => ctl.action('search')}><span dangerouslySetInnerHTML={icoObj(ICO16.search)} /> 搜索</button>
        <span data-ed-slot="mdmode" style={SLOT}></span>
        <button className="lv-btn" data-ed-action="outline" title="显示/隐藏右侧大纲面板" onClick={() => ctl.action('outline')}><span dangerouslySetInnerHTML={icoObj(ICO16.note)} /> 大纲</button>
        <button className="lv-btn" data-ed-action="links" title="显示/隐藏双链面板（链入/链出/标签）" style={HIDE} onClick={() => ctl.action('links')}><span dangerouslySetInnerHTML={icoObj(ICO16.link)} /> 链接</button>
        <button className="lv-btn" data-ed-action="exportmd" title="导出为 Markdown（同目录同名 .md，图片相对路径）" style={HIDE} onClick={() => ctl.action('exportmd')}><span dangerouslySetInnerHTML={icoObj(ICO16.download)} /> .md</button>
        <select name="ed_enc" className="lv-btn ed-enc-sel" data-ed-enc="" style={HIDE} title="文件编码（切换后按所选编码重新读取；保存按当前编码回写）" defaultValue="">
          {ENC_OPTS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
        </select>
        <select name="ed_mdtheme" className="lv-btn ed-mdtheme-sel" data-ed-mdtheme="" style={HIDE} title="预览/笔记配色（即时生效）" defaultValue=""></select>
        <select name="ed_lang" className="lv-btn ed-lang-sel" data-ed-lang="" style={HIDE} title="语法高亮语言（覆盖按后缀自动判定；按文件路径记忆）" defaultValue="">
          {LANG_OPTS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
        </select>
        <span className="lv-info" data-ed-info=""></span>
        <span className="ed-path" data-ed-path="" title=""></span>
      </div>
      <div className="ed-main">
        <div className="ed-outline" style={HIDE}>
          <div className="ed-outline-head">大纲<span className="ed-outline-actions" style={HIDE}><span className="ed-outline-act" data-act="collapseAll" title="全部折叠">⤠</span><span className="ed-outline-act" data-act="expandAll" title="全部展开">⤡</span></span></div>
          <div className="ed-outline-list"></div>
          <div className="ed-outline-stats"></div>
        </div>
        <div className="ed-links" style={HIDE}>
          <div className="ed-links-head"><span><span dangerouslySetInnerHTML={icoObj(ICO16.link)} /></span> 链接</div>
          <div className="ed-links-list"></div>
        </div>
        <div className="ed-scroll">
          <div className="ed-holder"></div>
        </div>
        <div className="ed-md-splitter" style={HIDE}></div>
        <div className="ed-md-preview" style={HIDE}><div className="md-preview-body"></div></div>
      </div>
      <div className="term-search-splitter ed-search-splitter" style={st.searchOpen ? SHOW_BLOCK : HIDE} title="拖动调节查找分栏高度"></div>
      <div className="term-search-pane ed-search-pane" style={st.searchOpen ? SHOW_FLEX : HIDE}>
        <div className="term-search-head">
          <input type="text" name="ed_search_q" className="term-search-input ed-search-q" placeholder="查找…（回车搜索，正则支持）" autoComplete="off" />
          <input type="text" name="ed_search_ex" className="term-search-exclude ed-search-ex" placeholder="排除（多个用 | 分隔，支持正则）" autoComplete="off" />
          <span className="term-search-count ed-search-count">
            {st.searchCount === 'busy'
              ? <><span className="spin">✳</span> 搜索中…</>
              : (st.searchCount || '')}
          </span>
          <button className="btn ghost term-search-collapse ed-search-collapse" title="折叠分栏"
                  onClick={() => ctl.toggleSearch()}>{st.searchOpen ? '▾' : '▴'}</button>
        </div>
        <div className="term-search-results ed-search-results">
          {hits.length
            ? hits.map((l, i) => (
              <div key={i} className={'hline' + (i === st.searchActive ? ' active' : '')} data-i={i} title={l.text}
                   onClick={() => ctl.hitClick(i)}>
                <span className="hrow">{l.line}</span> {l.text.length > 200 ? l.text.slice(0, 200) + '…' : l.text}
              </div>
            ))
            : (st.searchDone ? <div style={{ padding: '10px', color: 'var(--muted)' }}>无命中</div> : null)}
        </div>
      </div>
    </div>
  );
}

export function mountEditorShell(host, store, ctl) {
  const root = createRoot(host);
  try {
    editorShellApi.flush(() => root.render(<EditorShell store={store} ctl={ctl} />));
  } catch (e) {
    try { root.unmount(); } catch (_) {}
    throw e;
  }
  return { root, unmount() { try { editorShellApi.flush(() => root.unmount()); } catch (_) { try { root.unmount(); } catch (_) {} } } };
}

editorShellApi.mount = mountEditorShell;
