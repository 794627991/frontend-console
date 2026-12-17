// 日志库弹窗（React 渲染层）：目录栏、排序下拉、关闭按钮都是 index.html 里的静态节点，
// 这里只接线、并把列表状态放进仓库交给组件画。条目的 data-view / data-open / data-replay
// 三个属性是回归用例与样式的公共契约，逐字保留。
import { useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { ICO16 } from '../core/icons.js';
import { $, showBanner } from '../core/util.js';
import { openReplay } from '../term/replay.js';
import { buildLogViewer } from './log-viewer.js';
import { guard } from '../core/guard.js';
import { createStore } from '../core/store.js';

const _logsReq = guard();     // 哪一次列表请求还作数：连续切排序时旧响应晚到不再覆盖新结果

// 下面这行声明是 guard-wiring 的源码切点：按字面切，不能改写法、注释里也别再引同一句
let logsDirPath = '';

// 列表的渲染状态：status 是 loading / fail / empty / list
const _logsStore = createStore({ status: 'list', logs: [] });

function openLogFile(name) {
  fetch('/api/open_log_file', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({name})})
    .then(r => r.json())
    .then(j => {
      if (j.ok) showBanner('已在资源管理器定位：' + name);
      else showBanner('打开失败：' + (j.err || ''), 6000, true);
    })
    .catch(e => showBanner('打开失败：' + e, 6000, true));
}

function LogRow({ l }) {
  const dt = new Date(l.mtime * 1000);
  return (
    <div className="item">
      <span>
        {l.name}
        <br />
        <span className="sz">{dt.toLocaleString('zh-CN')} · {(l.size / 1024).toFixed(1)} KB</span>
      </span>
      <span className="item-actions">
        <span className="act-btn open" data-view={l.name} title="在工具内打开此日志"
              onClick={(e) => { e.stopPropagation(); $('logsModal').classList.remove('show'); buildLogViewer(l.name); }}>
          <span dangerouslySetInnerHTML={{ __html: ICO16.log }} /> 打开
        </span>
        <span className="act-btn open" data-open={l.name} title="在资源管理器中定位此文件"
              onClick={(e) => { e.stopPropagation(); openLogFile(l.name); }}>
          <span dangerouslySetInnerHTML={{ __html: ICO16.folder }} /> 定位
        </span>
        <span className="act-btn" data-replay={l.name} title="回放此日志"
              onClick={(e) => { e.stopPropagation(); $('logsModal').classList.remove('show'); openReplay(l.name); }}>▶ 回放</span>
      </span>
    </div>
  );
}

function LogsList() {
  const s = useSyncExternalStore(_logsStore.subscribe, _logsStore.get, _logsStore.get);
  if (s.status === 'loading') return '加载中…';
  if (s.status === 'fail') return '加载失败';
  if (s.status === 'empty') return <div style={{ padding: 20, color: 'var(--muted)' }}>暂无日志</div>;
  return s.logs.map((l) => <LogRow key={l.name} l={l} />);
}

// 模块顶层直接挂根（无导出函数）：#logsList 由 index.html 提供
const _listEl = document.getElementById('logsList');
if (_listEl) createRoot(_listEl).render(<LogsList />);

function loadLogDir() {
  // 加载当前日志目录到输入框
  return fetch('/api/log_dir')
    .then(r => r.json())
    .then(j => {
      if (j.ok) {
        $('logDirInput').value = j.dir || '';
        logsDirPath = j.dir || '';
      }
    })
    .catch(() => {});
}

function openLogDir() {
  fetch('/api/log_dir/open', {method:'POST', headers:{'Content-Type':'application/json'}, body: '{}'})
    .then(r => r.json())
    .then(j => {
      if (j.ok) showBanner('已在资源管理器打开日志目录');
      else showBanner('打开失败：' + (j.err || ''), 6000, true);
    })
    .catch(e => showBanner('打开失败：' + e, 6000, true));
}

async function loadLogsList() {
  _logsStore.set({ status: 'loading' });
  // 凭据必须在 try 外声明：const 放 try 块内时 catch 引用必抛
  // ReferenceError，「加载失败」提示永远显示不出来。
  let my = 0;
  try {
    const sortSel = $('logsSort');
    const sort = sortSel ? sortSel.value : 'time_desc';
    my = _logsReq.claim();
    const r = await fetch('/api/logs?sort=' + encodeURIComponent(sort));
    const j = await r.json();
    if (!_logsReq.live(my)) return;
    logsDirPath = j.dir || '';
    // 旧请求失败晚到不覆盖新结果
    if (!j.logs.length) _logsStore.set({ status: 'empty', logs: [] });
    else _logsStore.set({ status: 'list', logs: j.logs });
  } catch(e) { if (_logsReq.live(my)) _logsStore.set({ status: 'fail', logs: [] }); }
}

$('btnLogs').onclick = async () => {
  $('logsModal').classList.add('show');
  // 恢复上次排序选择（默认 time_desc 最新在前）
  try { const saved = localStorage.getItem('logsSort'); if (saved && $('logsSort')) $('logsSort').value = saved; } catch(e){}
  await loadLogDir();
  await loadLogsList();
};
// 切换排序方式立即生效并记住
if ($('logsSort')) $('logsSort').onchange = () => {
  try { localStorage.setItem('logsSort', $('logsSort').value); } catch(e){}
  loadLogsList();
};
$('logsClose').onclick = () => $('logsModal').classList.remove('show');
$('btnLogDirApply').onclick = async () => {
  const dir = $('logDirInput').value.trim();
  if (!dir) { showBanner('目录不能为空', 2000); return; }
  try {
    const r = await fetch('/api/log_dir', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({dir})
    });
    const j = await r.json();
    if (j.ok) {
      showBanner('日志目录已切换：' + j.dir, 3000);
      await loadLogsList();
    } else {
      showBanner('设置失败：' + (j.err || '未知错误'), 3000, true);
    }
  } catch(e) { showBanner('设置失败：' + e, 3000, true); }
};
$('btnLogDirReset').onclick = async () => {
  try {
    const r = await fetch('/api/log_dir', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({dir: ''})
    });
    const j = await r.json();
    if (j.ok) {
      $('logDirInput').value = j.dir;
      showBanner('已恢复默认日志目录', 2000);
      await loadLogsList();
    }
  } catch(e) {}
};
$('btnLogDirOpen').onclick = openLogDir;
