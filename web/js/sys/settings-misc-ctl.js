// 设置页「帮助」分区控制器 + 「文件关联」分区控制器 + 「关于与升级」分区控制器：
// 绑事件、调接口、写动态区（React 只画静态骨架）。
import { ICO16 } from '../core/icons.js';
import { showBanner, esc } from '../core/util.js';
import { openFileSmart } from '../editor/editor.js';
import { FC_UPDATE } from './updater-ui.js';

// ---- 帮助 ----
export function bindHelpPane(pane) {
  const b = pane.querySelector('#hpOpenReadme');
  if (b) b.onclick = () => {
    fetch('/api/help_readme').then(r => r.json()).then(j => {
      if (j.ok && j.path) openFileSmart(j.path, 'auto');
      else showBanner('未找到 README.md', 3000, true);
    }).catch(() => showBanner('帮助打开失败', 3000, true));
  };
}

// ---- 文件关联 ----
// 已接管 / 未接管 两组后缀胶囊：点已接管的胶囊 → 还原；点未接管的 → 接管。
export function bindAssocPane(pane) {
  const onBox = pane.querySelector('#assocOn'), offBox = pane.querySelector('#assocOff');
  const refresh = async () => {
    if (!onBox || !offBox) return;
    try {
      const j = await (await fetch('/api/assoc/status')).json();
      if (j.ok) paint(j.items || []);
    } catch (_) { onBox.innerHTML = '<span class="dd-sub">状态读取失败</span>'; }
  };
  const chip = (it, cls, label) =>
    `<button type="button" class="assoc-chip ${cls}" data-ext="${esc(it.ext)}" data-act="${cls === 'on' ? 'restore' : 'takeover'}" title="${cls === 'on' ? '点一下还原为系统默认' : '点一下接管'}" style="cursor:pointer;">${esc(it.ext)}</button>`;
  const paint = (items) => {
    const on = items.filter(i => i.taken), off = items.filter(i => !i.taken);
    onBox.innerHTML = on.length ? on.map(i => chip(i, 'on')).join('') : '<span class="dd-sub">还没有接管任何后缀</span>';
    offBox.innerHTML = off.length ? off.map(i => chip(i, 'off')).join('') : '<span class="dd-sub">全部已接管</span>';
    const sum = pane.querySelector('#assocSum');
    if (sum) sum.textContent = `已接管 ${on.length} / ${items.length} 项`;
    [onBox, offBox].forEach(box => {
      box.querySelectorAll('.assoc-chip').forEach(btn => {
        btn.onclick = async () => {
          const act = btn.dataset.act;
          btn.disabled = true;
          try {
            const r = await fetch('/api/assoc/' + act, { method: 'POST',
              headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ exts: [btn.dataset.ext] }) });
            const j = await r.json();
            if (!j.ok) showBanner((act === 'takeover' ? '接管' : '还原') + '失败：' + (j.err || ''), 4000, true);
            else showBanner((act === 'takeover' ? '已接管 ' : '已还原 ') + btn.dataset.ext, 2500);
          } catch (e) { showBanner('请求失败: ' + e, 4000, true); }
          refresh();
        };
      });
    });
    const allBtn = pane.querySelector('#assocAll'), resBtn = pane.querySelector('#assocRestoreAll');
    if (allBtn) allBtn.disabled = !off.length;
    if (resBtn) resBtn.disabled = !on.length;
  };
  const bulk = async (act) => {
    try {
      const st = await (await fetch('/api/assoc/status')).json();
      const exts = (st.items || []).filter(i => act === 'takeover' ? !i.taken : i.taken).map(i => i.ext);
      if (!exts.length) return;
      const r = await fetch('/api/assoc/' + act, { method: 'POST',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ exts }) });
      const j = await r.json();
      if (!j.ok) showBanner((act === 'takeover' ? '接管' : '还原') + '失败：' + (j.err || ''), 4000, true);
      else showBanner((act === 'takeover' ? '已接管 ' : '已还原 ') + exts.join(' '), 3000);
    } catch (e) { showBanner('请求失败: ' + e, 4000, true); }
    refresh();
  };
  const allBtn = pane.querySelector('#assocAll'), resBtn = pane.querySelector('#assocRestoreAll');
  if (allBtn) allBtn.onclick = () => bulk('takeover');
  if (resBtn) resBtn.onclick = () => bulk('restore');
  refresh();
}

// ---- 关于与升级 ----
export function bindUpdatePane(pane) {
  const $p = (id) => pane.querySelector('#' + id);
  const up = $p('upCur');
  if (up) up.textContent = '—';
  // 当前版本 + 地址预填
  (async () => {
    try {
      const j = await (await fetch('/api/update/state')).json();
      if (j.ok) {
        $p('upCur').textContent = 'v' + j.current;
        $p('upUrl').value = j.url || '';
        const mode = j.mode || 'setup';
        // 在线升级只对正式安装包开放：调试版与正式版安装身份相同；源码形态没有「安装」
        if (mode === 'debug') {
          $p('upCheck').disabled = true;
          $p('upResult').innerHTML = '<span style="color:var(--neon-orange);">调试版不支持在线升级（会被正式版覆盖）——请用 打包_debug.bat 重新打包</span>';
        } else if (mode === 'dev') {
          $p('upCheck').disabled = true;
          $p('upResult').innerHTML = '<span style="color:var(--neon-orange);">源码形态不支持在线升级</span>';
        } else if (j.dl && (j.dl.kind === 'update-downloaded' || j.dl.kind === 'download-progress')) {
          // 上次下好了没装 / 正在下载（下载中打开设置页也要看得到进度与取消入口）
          FC_UPDATE.mount($p('upResult'),
            { has_update: true, latest: j.dl.version || '', current: j.current,
              size: j.dl.size, notes: '', downloaded: j.dl.kind === 'update-downloaded' });
        }
      }
      // 打包版（同事机）隐藏分发服务区块（发布版本不能有这部分 UI）
      if (j.frozen) {
        const srv = pane.querySelector('[data-fx-srv]');
        if (srv) srv.style.display = 'none';
        const sp = pane.querySelector('#upCardSrv');
        if (sp) sp.style.display = 'none';
      }
    } catch (_) {}
  })();

  const saveUrl = $p('upSaveUrl');
  if (saveUrl) saveUrl.onclick = async () => {
    try {
      const r = await fetch('/api/update/url', { method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: $p('upUrl').value }) });
      const j = await r.json();
      if (!j.ok) { showBanner(j.err || '保存失败', 3000, true); return; }
      $p('upUrl').value = j.url;   // 后端规范化（补尾 /）
      showBanner('升级地址已保存', 2500);
    } catch (e) { showBanner('保存失败: ' + e, 3000, true); }
  };

  const upCheck = $p('upCheck');
  if (upCheck) upCheck.onclick = async () => {
    const btn = $p('upCheck'), res = $p('upResult');
    btn.disabled = true; btn.textContent = '检查中…'; res.textContent = '';
    try {
      const j = await (await fetch('/api/update/check', { method: 'POST' })).json();
      if (j.unreachable) {
        res.innerHTML = '<span style="color:var(--neon-orange);">连不上升级服务器（发布者机器可能没开机）</span>';
      } else if (j.edition_mismatch) {
        // 发布端是另一个发行版的：把后端的说明原样给用户
        res.innerHTML = '<span style="color:var(--neon-orange);">' + esc(j.err || '发布端不是本发行版的') + '</span>';
      } else if (j.has_update) {
        // 两段式：「下载更新」→「重启以更新」，与启动弹窗共用一套
        FC_UPDATE.mount(res, j);
      } else if (j.configured) {
        res.innerHTML = `已是最新版本（v${esc(j.current)}${j.latest ? '，服务器最新 v' + esc(j.latest) : ''}）`;
      } else {
        res.innerHTML = '<span style="color:var(--neon-orange);">先填写升级服务器地址</span>';
      }
    } catch (e) { res.textContent = '检查失败: ' + e; }
    btn.disabled = false; btn.textContent = '检查更新';
  };

  // 发布机分发服务状态 + 开关
  async function _srvRefresh() {
    try {
      const j = await (await fetch('/api/update_server/status')).json();
      if (!j.ok) { $p('upSrvInfo').textContent = '状态获取失败'; return; }
      const tgl = $p('upSrvToggle');
      tgl.textContent = j.running ? '■ 停止分发服务' : '▶ 开启分发服务';
      const ver = j.code_ver ? ` · 代码 v${esc(j.code_ver)}` : '';
      $p('upSrvInfo').innerHTML = j.running
        ? `<span style="color:var(--neon-green);vertical-align:-2px">${ICO16.dotOn}</span> 运行中 · 已发布 <b>${esc(j.published || '（无版本——先跑打包.bat）')}</b>${ver}<br>` +
          `同事升级地址（发给同事）：<span style="font-family:var(--font-monospace,monospace);user-select:all;">${esc(j.url)}</span>`
        : `<span style="color:var(--muted);vertical-align:-2px">${ICO16.dotOff}</span> 未运行 · 分发目录 ${esc(j.dir)}${ver}`;
    } catch (_) { $p('upSrvInfo').textContent = '状态获取失败'; }
  }
  const tgl = $p('upSrvToggle');
  if (tgl) tgl.onclick = async () => {
    tgl.disabled = true;
    try {
      const st = await (await fetch('/api/update_server/status')).json();
      const r = await fetch('/api/update_server/toggle', { method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !st.running }) });
      const j = await r.json();
      if (!j.ok) showBanner(j.err || '操作失败', 4000, true);
    } catch (e) { showBanner('操作失败: ' + e, 3000, true); }
    tgl.disabled = false;
    _srvRefresh();
  };
  const pwdSave = $p('upPwdSave');
  if (pwdSave) pwdSave.onclick = async () => {
    try {
      const r = await fetch('/api/update_server/password', { method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: $p('upPwd').value }) });
      const j = await r.json();
      if (!j.ok) { showBanner(j.err || '保存失败', 3000, true); return; }
      $p('upPwd').value = '';
      showBanner('门户密码已保存（已登录的浏览器不受影响，新登录用新密码）', 3500);
    } catch (e) { showBanner('保存失败: ' + e, 3000, true); }
  };
  _srvRefresh();
}
