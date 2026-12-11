// harness chatctl.js：会话列表渲染、发送管线（send/dispatch）、模型切换、
// 斜杠命令与停止/排队链路。
import { ICO } from '../core/icons.js';
import { esc, showBanner } from '../core/util.js';
import { dispatchUi } from '../core/sense.js';
import { _hgAskDockEl, _hgConn, _hgCwdEl, _hgInput, _hgListEl, _hgQ, _hgScrollBottom,
  _hgSearchEl, _hgTitleEl, _hgWrap, saveCache } from './state.js';
import { _HG, _HG_EYE, _harnessRelTime, _hgHistAppend, _hgHistRead, _hgWinTag } from './base.js';
import { _hgAskDismiss } from './ask-md.js';
import { _hgRollbackTurn, _hgTailAdopt, addRow, grpFinalize } from './groups.js';
import { renderExit } from './relay.js';
import { endThinking } from './hist.js';
import { _hgCtxPoll, _hgDrawCtxRing, setBusy } from './fx.js';
import { V4Main } from './v4main.js';
import { _hgMm, _hgSchemeBadge, queuePush, refreshSessions, setQuote, switchTo } from './sessions.js';
import { _hgAgentsSweep, _hgTurnEnd } from './panel.js';
import { _subEnd } from './subpane.js';
import { attsUploaded, attsUploading, clearAtts, closePop, openPop, renderAtts, renderOverlay } from './input-fx.js';
import { _HG_PERMS, _HG_THINKS, _hgSaveCwd, fetchModels, projChipLabel } from './chips.js';
import { _hgOpenModelPop } from './main.js';
import { _ddConfirm } from '../core/dialog.js';
import { TEAM_MEMBER_NO_SEND, teamOf, teamPaint } from './teampanel.js';
import { directOutcome, mayDirect } from './teamdirect.js';
import { guard } from '../core/guard.js';
  function renderList() {
    const kw = (_hgSearchEl.value || '').trim().toLowerCase();
    // Agent Teams：团队成员的会话不列在左栏——它们在标题行的成员 tab 条上
    const items = _HG.sessions.filter(s => !s.team_root && (!kw || (s.title || '').toLowerCase().includes(kw)
      || (s.cwd || '').toLowerCase().includes(kw)));
    // 项目分组视图（用户需求：一个项目多个会话归一组查找）：
    // 按 cwd basename 分组、组按组内最近活跃排序、组内会话按活跃排序。
    // 单会话组同样可折叠（用户实锤「单会话不能收缩」）——组头带
    // chev、点击开合，多会话组额外有计数徽章；开合 localStorage 持久化。
    const groups = new Map();   // proj -> {items: [], latest: 0, cwd: ''}
    for (const s of items) {
      const proj = (s.cwd || '').split(/[\\/]/).pop() || '~';
      let g = groups.get(proj);
      if (!g) { g = { items: [], latest: 0, cwd: s.cwd || '' }; groups.set(proj, g); }
      g.items.push(s);
      if ((s.last_active || 0) > g.latest) g.latest = s.last_active;
    }
    const ordered = [...groups.entries()].sort((a, b) => (b[1].latest || 0) - (a[1].latest || 0));
    // 折叠态：localStorage hg-grp:<proj>:closed（单会话组同权可折）
    const html = ordered.map(([proj, g]) => {
      g.items.sort((a, b) => (b.last_active || 0) - (a.last_active || 0));
      const multi = g.items.length > 1;
      const closed = (() => { try { return localStorage.getItem('hg-grp:' + proj + ':closed') === '1'; } catch(_) { return false; } })();
      const anyBusy = g.items.some(s => s.busy);
      // 组内有无待回答提问——组折叠时也要能看见（用户可能停在 B 会话）
      // 当前会话不算——它就摆在眼前，提问卡已渲染，再挂徽章是噪音
      const anyAsk = g.items.some(s => s.ask_pending && s.sid !== _HG.sid);
      const hasActive = g.items.some(s => s.sid === _HG.sid);
      let h = '';
      // 组头（所有组可折叠；多会话组带计数徽章）
      h += `<div class="hg-grp${closed ? ' closed' : ''}${hasActive ? ' active-grp' : ''}"
             data-grp="${esc(proj)}"
             title="${esc(g.cwd)}">
              <span class="hg-grp-chev">▸</span>
              <span class="hg-grp-name">${esc(proj)}</span>
              <span class="hg-grp-count">${multi ? g.items.length : ''}</span>
              ${anyBusy ? '<span class="hg-item-busy" title="回复中">●</span>' : ''}
              ${anyAsk ? '<span class="hg-ask-pend" title="有会话在等你回答">?</span>' : ''}
              <span class="hg-grp-time">${_harnessRelTime(g.latest)}</span>
            </div>`;
      if (!closed) {
        // 子项统一 grp-child 分层（缩进+左侧竖线）——单会话组也要
        // 同款层次（用户实锤「单会话没有像多会话有分层效果」）；时间只在
        // 组头显示（单会话组头时间即该会话活跃时间，不重复出独立时间行）
        h += g.items.map(s => `
          <div class="hg-item${s.sid === _HG.sid ? ' active' : ''}${s.busy ? ' running' : ''} grp-child" data-sid="${esc(s.sid)}" title="${esc(s.cwd || '')} · ${esc(s.title || '')}">
            <div class="hg-item-row">
              <span class="hg-item-title">${s.busy ? '<span class="hg-item-run" title="回复中"></span>' : ''}${esc(s.title || '新会话')}</span>
              ${(s.ask_pending && s.sid !== _HG.sid) ? '<span class="hg-ask-pend" title="该会话在等你回答，点击切换过去">待答</span>' : ''}
              <span class="hg-item-acts">
                <button class="hg-item-act" data-act="rename" data-sid="${esc(s.sid)}" title="重命名">${ICO.pencil}</button>
                <button class="hg-item-act del" data-act="del" data-sid="${esc(s.sid)}" title="删除会话">✕</button>
              </span>
            </div>
            <div class="hg-item-row">
              <span class="hg-item-sub">${s.model ? esc(s.model) + (_hgMm(s.model) ? ' ' + _HG_EYE : '') : ''}${_hgSchemeBadge(s)}</span>
            </div>
          </div>`).join('');
      }
      return h;
    }).join('');
    _hgListEl.innerHTML = html || '<div class="hg-list-empty">暂无会话</div>';
    // （用户实锤「完全新开的会话，左上角会话显示不对」）：新会话首条
    // 消息后端派生标题，侧栏列表已显示真名，而头部/连接 tab 还停在占位
    // （ensureSession 先写「新会话」，v4PaintHeader 在 sessions 刷新前拿
    // 不到 meta 落「会话」——此后无人回填）。列表每次渲染就地纠偏：当前
    // 会话标题与头部不同步时，头部+连接 tab 一并刷（v4PaintHeader 标题段
    // 的等价逻辑，不整头重画避免模型/目录 chip 抖动）
    try {
      const _cur = (_HG.sessions || []).find(s => s && s.sid === _HG.sid);
      const _t = _cur && _cur.title;
      if (_t && typeof _hgTitleEl !== 'undefined' && _hgTitleEl
          && _hgTitleEl.textContent !== _t) {
        _hgTitleEl.textContent = _t;
        if (typeof _hgConn !== 'undefined' && _hgConn) {
          _hgConn.meta = _hgConn.meta || {};
          _hgConn.meta.label = _t;
          const lb = _hgConn.tab && _hgConn.tab.querySelector('.label');
          if (lb) lb.textContent = _t;
        }
      }
    } catch (_) {}
    // Agent Teams：会话列表变了，标题行的成员 tab 条跟着对（成员的忙闲、
    // 有没有成员）。列表每次重画（10 秒轮询 / 搜索 / 删除）之后都对一次
    try { teamPaint(); } catch (_) {}
  }
  function newChat() {
    saveCache(); switchTo(null);
    // 新建 = 无工程默认状态——上个会话的项目目录不继承（用户实测
    // 「点新建会话，打开的还是串口控制台Pro，不对」）。发消息时 cwd 为空
    // 即开在默认 ~；chip 回显「选择项目」。切回历史会话仍跟随恢复该会话的
    // 项目；localStorage 的 hg-last-cwd 不动，留给下次启动恢复。
    if (_HG.cwd) { _HG.cwd = null; projChipLabel(); }
  }
  // 模型名和方案名的配对校准（用户实锤「已经指定了模型却不让用」）：
  // 模型 chip 的名字与 _HG.vendor（它属于哪一家）必须成对下发——只带名字不带方案时，
  // 同名模型好几家都有，后端定不了端点就拒收。这里按模型表重新认一次归属：
  //   · 表里没有这个名字（纯 settings.json 手填的时代）：不带方案，后端按老路子走
  //   · 当前方案确实有它：照旧
  //   · 否则取默认方案（有它的话），再不行取第一个有它的方案
  function _hgConnForModel(m) {
    const groups = (_HG.models && _HG.models.groups) || [];
    if (!m || !groups.length) return _HG.vendor || '';
    const owners = groups.filter(g => (g.models || []).some(x => x.id === m));
    if (!owners.length) return '';
    const v = _HG.vendor || '';
    if (owners.some(g => g.name === v)) return v;
    const act = owners.find(g => g.active);
    return (act && act.name) || owners[0].name;
  }
  // 建会话的请求在途时又有人来要（还没回来，用户又发了一条）：共用同一趟。各发各的会建出
  // 两个会话，先发的那条消息留在没人看的那个里。在途标记跟着这一趟结束——失败不过夜，
  // 下一次来要重新发
  let _hgSessionReq = null;
  function ensureSession() {
    if (_HG.sid) return Promise.resolve(_HG.sid);
    if (!_hgSessionReq) {
      _hgSessionReq = _hgSessionNew().finally(() => { _hgSessionReq = null; });
    }
    return _hgSessionReq;
  }
  async function _hgSessionNew() {
    if (!_HG.models) {        // 冷启动还没拉到模型表时补一次，配对才有依据
      try { await fetchModels(); } catch (_) {}
    }
    const _conn = _hgConnForModel(_HG.model || '');
    const r = await fetch('/api/harness/connect', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({model: _HG.model || '', cwd: _HG.cwd || '',
                            // 多方案并存：发消息前在模型菜单里选的方案（空 = 默认方案）
                            conn: _conn,
                            permission: _HG.perm || 'auto', think: _HG.thinkLv || ''})});
    const j = await r.json();
    if (!j.ok) {
      // 恢复的「上次项目目录」已被删/移动 → 清记录回退 ~ 重试一次，
      // 而不是卡在报错里让用户手动重选。
      if (j.err && j.err.includes('目录不存在') && _HG.cwd) {
        showBanner('上次的项目目录已不存在：' + _HG.cwd, 3500, true);
        _HG.cwd = null; _hgSaveCwd(null); projChipLabel();
        return _hgSessionNew();     // 重试是新的一趟，不经在途标记——此刻在途的就是自己
      }
      // 经指令总线发 open_settings（settings.js 登记处理者）——对话域不直接
      // 依赖设置页
      if (j.err && j.err.includes('未检测到 claude')) {
        dispatchUi({ action: 'open_settings', section: 'resources' });
      }
      showBanner(j.err || '会话创建失败', 3500, true);
      return null;
    }
    _HG.sid = j.sid; _HG.seq = 0; _HG.alive = true;
    // 多方案并存：以服务端落账的为准（同名模型好几家都有时，建会话前 conn 为空
    // 后端只在唯一命中时才认——它回了方案名就记下，免得下条消息重选）
    _HG.vendor = j.conn || _HG.vendor || '';
    (_HG.connBySid || (_HG.connBySid = {}))[j.sid] = _HG.vendor;
    _hgTitleEl.textContent = '新会话';
    _hgCwdEl.textContent = (j.cwd || '').split(/[\\/]/).pop() || '~';
    // 把后端回的 cwd 一并传给 v4——此刻 _HG.sessions 还没刷新到本
    // 会话，v4PaintHeader 查不到 meta 会把工程路径画成空白
    V4Main.switch(j.sid, false, j.cwd);
    refreshSessions();
    return j.sid;
  }
  /** 发送没成，把话与附件放回输入卡。输入框里已经有字（等结果的这会儿又写了、或者并发失败的那
   *  几条先后回来）就接在后面，别把人家的字盖掉。附件回到发它的那个会话名下（sid 是发起时的
   *  会话）：等结果的这会儿切走了会话，放进眼前的附件条会被这个会话的下一条消息带走 */
  function _hgRestoreInput(text, atts, sid) {
    if (text) {
      _hgInput.value = _hgInput.value ? (_hgInput.value + '\n' + text) : text;
      // 输入卡要真的「回来了」：高度跟着文字走、@ 引用的高亮层重画（发送那一刻都清掉了）。
      // 会话页藏着的时候量不到文字的高度（读到 0）：高度不动，切回去一打字它自己会重算
      const h = _hgInput.scrollHeight;
      if (h > 0) {
        _hgInput.style.height = 'auto';
        _hgInput.style.height = Math.min(h, 200) + 'px';
      }
      renderOverlay(_hgInput.value, teamOf(_HG.sessions, _HG.sid));
    }
    if (atts && atts.length) {
      if (sid && sid !== _HG.sid) _HG.attsBy[sid] = atts.concat(_HG.attsBy[sid] || []);
      else { _HG.atts = atts.concat(_HG.atts); renderAtts(); }
    }
  }
  async function dispatch(text, images, files, restoreInput, atts) {
    // 建会话没成（网络失败，或者后端拒了——没装命令行、目录没了……）：send 已经把输入框和附件
    // 条清掉了，这里不放回去（atts 是清掉之前的那些），那一句话和附件就无声丢失。
    // 泵与重发入口传的 restoreInput 是 false：它们有自己的回队
    const undo = () => { if (restoreInput) _hgRestoreInput(text, atts, sid); };
    // 建会话的 catch 必须在下面主 try 之外：并进去的话它的失败会走「发送失败」的收尾
    // （拆一个根本没建过的回合、把空闲态清掉）
    let sid = null;
    try { sid = await ensureSession(); }
    catch (e) {
      showBanner('连接失败：' + e, 3000, true);
      undo();
      return false;
    }
    if (!sid) { undo(); return false; }
    // Agent Teams：所有上行路径在这里汇合，成员会话兜底拦住（send 与重发入口各已拦过一次）
    if (sendRefusedByTeam(sid)) return false;
    // 引用拼装在 send() 入口做（排队路径同享），此处不重复
    _hgHistAppend(sid, text);          // 输入历史（记录到真实会话 scope）
    _HG.histNav = null;
    // 纯 ZCode 式（用户拍板「接受延迟感，ZCode 实际无感」）：**不乐观
    // 渲染**——本地不先画气泡，user_echo 从后端事件流回来经 dispatch 渲
    // 染（唯一真相源=后端事件，ZCode zcodeSessionProjection 同款），乐观
    // 渲染一族的蒸发/双画/守卫/兜底问题构造性消失。失败回滚分支
    // 保留 el=null 传参（_hgRollbackTurn 幂等）
    const el = null;
    setBusy(true);
    // v4 归一管线：命令上行带 cmd 锚——成功 ACK 即 markPending，
    // 投影 2s 内未回显本命令则自动重订阅恢复权威投影（绝不重放/伪造）
    const _v4cmd = V4Main.newCmd();
    try {
      const r = await fetch('/api/harness/send', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({sid, text, images, files, cmd: _v4cmd})});
      const j = await r.json();
      if (j.ok && _v4cmd) V4Main.markPending(_v4cmd);
      if (!j.ok) {
        endThinking(); _hgRollbackTurn(el);    // 气泡+乐观空组一起拆（残空壳组=「两个工作区」）
        dispatch.rej = String(j.err || '');    // 失败原因外显（queuePump 据此判可回队）
        // 后端「正在回复」= 后端真忙（前端误判空闲的竞态）——
        // 同步置 busy 而非清空闲：清空闲会连锁触发泵链把整队消息逐条打进
        // 拒收丢弃；置 busy 则泵链挂起、排队条目由 queuePump 回队首，真回合
        // 结束再发。直发（非泵）命中则按排队语义入队，消息不丢。其余失败
        // 维持原行为（清空闲 + 文本回输入框）
        if (/正在回复/.test(dispatch.rej)) {
          setBusy(true);
          if (restoreInput) queuePush({ text: text || '', images: images || [], files: files || [] });
        }
        else {
          setBusy(false);
          undo();
        }
        showBanner(j.err || '发送失败', 3000, true);
        return false;
      }
      dispatch.rej = '';
      _HG.dirty = true;
      // POST 成功后不调 phResume：POST 响应先回（本地快）、user_echo 后到
      //（30ms 合帧），先建的组会被 echo 的 renderUser→grpFinalize 定稿=20ms
      // 「已工作 0 秒」孤儿组（用户实锤「组头都改错了」「孤儿 0 秒组」）。
      // v4 的组头/占位由 echo 后内容行链自建（用户实测「工作中 Ns」正常即
      // 证据），此处跳过
      refreshSessions();
      return true;
    } catch(e) {
      dispatch.rej = 'network';
      endThinking(); _hgRollbackTurn(el); setBusy(false);   // 同上：空组随气泡拆
      undo();
      showBanner('发送失败：' + e, 3000, true);
      return false;
    }
  }
  const HG_SLASH = [
    ['/help', '内建命令一览'],
    ['/resume', '切换会话（左侧列表高亮）'],
    ['/clear', '新建会话（原会话保留可切回）'],
    ['/model', '打开模型菜单；/model 名 直接切换（模糊匹配）'],
    ['/status', '会话状态与上下文用量'],
    ['/compact', '手动压缩上下文（可附保留要点：/compact 保留串口配置等）'],
    ['/rescue', '超窗救援：保留首回合任务定义与最近内容，裁中部最大回合回安全余量，末回合被裁时自动重发指令续跑（API 400 爆窗、/compact 压不动的爆死态专用）'],
    ['/rewind', '回退最近 N 个完整回合，默认 1（爆窗/坏回合逃生门；历史自动备份）'],
    ['/mcp', 'MCP 服务器列表与连接状态（代跑 claude mcp list）'],
    ['/exit', '退出 claude 进程（会话保留，发送自动恢复）'],
  ];
  const HG_SLASH_DEAD = [
    ['/ide', '连接 IDE（headless 无此通道，用终端交互模式操作）'],
    ['/vim', 'vim 编辑模式（交互 TUI 专属）'],
    ['/terminal-setup', '终端按键配置（交互 TUI 专属）'],
    ['/statusline', '状态栏定制（交互 TUI 专属）'],
    ['/login', '账号登录（交互流程，headless 无法弹授权页）'],
    ['/logout', '账号登出（同上，在终端交互模式里操作）'],
    ['/doctor', '安装诊断（交互 TUI 专属）'],
    ['/install-github-app', 'GitHub App 引导（需浏览器授权流程）'],
    ['/migrate-installer', '安装迁移（交互 TUI 专属）'],
    ['/release-notes', '版本说明（交互 TUI 专属）'],
    ['/privacy-settings', '隐私设置（交互 TUI 专属）'],
    ['/config', '设置面板（headless 下改配置用本工具 设置 → API 配置）'],
    ['/permissions', '权限面板（会话级权限在工具栏「权限」切换）'],
    ['/hooks', 'Hooks 管理（直接改 ~/.claude/settings.json）'],
    ['/memory', '记忆文件（直接编辑 CLAUDE.md / 项目 memory）'],
    ['/add-dir', '追加工作目录（本工具按会话指定 cwd，无需追加）'],
    ['/context', '上下文明细（/status 已展示用量环）'],
    ['/cost', '费用统计（v2.3 起不显示金额，用量见 /status）'],
    ['/agents', '子代理面板（对话流里可看子代理过程抽屉）'],
    ['/plugins', '插件管理（直接改 ~/.claude 配置）'],
    ['/rewind', '回退检查点（交互 TUI 专属）'],
    ['/todos', '任务列表（模型回复中会展示任务进度）'],
    ['/export', '导出对话（暂不支持，可在 ~/.claude/projects 找转写）'],
  ];
  function renderSysCard(title, rows) {
    const d = document.createElement('div');
    d.className = 'h-syscard';
    d.innerHTML = '<div class="h-syscard-t">' + esc(title) + '</div>' +
      rows.map(r => '<div class="h-syscard-r"><b>' + esc(r[0]) + '</b><span>' + esc(r[1]) + '</span></div>').join('');
    addRow(d);
    _hgScrollBottom();
  }
  async function _hgOverWindow(j, prev, retry) {
    // 切到小窗口模型、会话已放不下：问一句要不要先压缩再切（用户令）。
    // j      后端 409 的响应体 {used, window, model, conn}
    // retry  true = 这是压缩之后的那次重试——还放不下就不再自动循环，把出路说清
    // 压缩由当前模型完成（/compact 走正常发送），回合结束后由 setBusy(false) 取走
    // _HG.onIdle 重试切换。
    const name = j.model || '';
    if (retry) {
      showBanner('压缩后仍放不进「' + name + '」的窗口（已用 ' + _hgWinTag(j.used) + ' / 窗口 '
        + _hgWinTag(j.window) + '）——可 /rescue 裁剪中部大回合、换一个大窗口的模型，或新建会话'
        + '（历史消息仍可在列表中回看）', 9000, true);
      return;
    }
    const ok = await _ddConfirm('放不进这个模型的窗口',
      '本会话已用上下文约 ' + _hgWinTag(j.used) + '，模型「' + name + '」的窗口是 ' + _hgWinTag(j.window)
      + '，直接切过去第一条消息就会被拦下。\n\n先压缩上下文再切换？压缩由当前模型（'
      + (prev || '默认') + '）完成，结束后自动切换。', '先压缩再切');
    if (!ok) { showBanner('没有切换，仍用 ' + (prev || '默认'), 2600); return; }
    const msid = _HG.sid;
    if (!msid) return;
    // sent：压缩到底发没发出去。没发出去时 dispatch 的失败路径里已经收过一次空闲态、
    // onIdle 被取走排了队——回调靠它认出来，不去重试一次注定失败的切换
    let sent = null;
    _HG.onIdle = () => {
      if (sent !== true) return;
      if (_HG.sid !== msid) { showBanner('已切到别的会话——「' + name + '」没有切换', 3200); return; }
      applyModel(j.model, j.conn, true);
    };
    sent = await dispatch('/compact', null, null, false);
    if (!sent) {
      // 没发出去（后端正在回复、发送失败……）：压缩不会发生，也就没有「结束后自动切换」
      // ——必须把话说清楚并把回调清掉；只清回调的话，对话框说好的「结束后
      // 自动切换」静默落空
      _HG.onIdle = null;
      showBanner('压缩没有发出去——「' + name + '」没有切换，仍用 ' + (prev || '默认')
        + '；回复结束后重新切换一次', 6000, true);
    }
  }
  // 快速连切（先点 A 再点 B）：两次请求的响应可能乱序回来，A 的回调会把芯片 / 模型
  // 改成 A 之前的值或 A，而会话实际在 B 上。回调发现自己不是最后一次就什么都不动
  //（界面以后来的那次为准）
  const _modelReq = guard();
  function applyModel(m, conn, retry) {
    // 乐观更新失败必须回滚芯片——切模型被拒（回复中 409）时
    // 芯片已显示新模型而会话实际还是旧模型（用户实锤：以为切到多模态
    // flash，实际一直跑非多模态 glm-5.3，发图全变 CDN 链接还以为坏了）
    // 多方案并存（用户令）：conn = 这个模型属于哪个方案。切到别的方案时
    // 新进程的端点、密钥、子代理模型、窗口都跟着换（后端按「方案 · 模型」下发），
    // 历史保留，重试代理不重启。放不下目标窗口时后端回 409 over——先压缩再切
    const prev = _HG.model;
    const mine = _modelReq.claim();
    const chip = _hgQ('[data-hg-model]');
    const setChip = (mm) => { chip.innerHTML = esc(mm || '默认') + ' ▾'; };   // 纯值形态（切模型路径不带图标）
    _HG.model = m;
    setChip(m);
    // 发起时的会话 id：回调返回可能已过了数百毫秒~数秒（后端 kill+revive），
    // 用户可能已切到别的会话，那时读 _HG.sid 会误删新会话的缓存
    const msid = _HG.sid;
    if (msid) {
      // 多方案并存：会话还没建时在菜单里选的方案，要跟着进新会话
      const prevConn = _HG.vendor;
      _HG.vendor = conn || '';
      fetch('/api/harness/set_model', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({sid: msid, model: m, conn: conn || ''})})
        .then(r => r.json())
        .then(j => {
          if (!_modelReq.live(mine)) return;     // 之后又切过：这次的结果作废
          if (!j.ok) {
            // 等结果的这会儿切走了会话：眼前的芯片与方案是别的会话的，不回滚；「先压缩再切」
            // 也不弹——它会去压缩眼前这个会话。发起时那个会话的模型本来就没变，只把结果说一声
            if (_HG.sid !== msid) {
              showBanner((j.err || '切换模型失败') + '（那个会话仍用 ' + (prev || '默认') + '）', 3500, true);
              return;
            }
            _HG.model = prev; setChip(prev);   // 回滚：芯片如实反映会话模型
            _HG.vendor = prevConn;
            if (j.over) { _hgOverWindow(j, prev, retry); return; }
            showBanner((j.err || '切换模型失败') + '（仍用 ' + (prev || '默认') + '）', 3500, true);
          } else {
            (_HG.connBySid || (_HG.connBySid = {}))[msid] = j.conn || '';
            // 切模型成功：后端已作废 last_result，旧模型的权威窗口/坏数据
            // 阈值/环分母必须同步作废——否则下一次 /ctx（≤5s）前切走再切回，
            // _hgCtxRestore 会拿旧模型的分母画新会话；首帧实时链也会用旧
            // 分母画环
            try {
              if (_HG.ctxWinBy) delete _HG.ctxWinBy[msid];
              if (_HG.ctxBadMaxBy) delete _HG.ctxBadMaxBy[msid];
              // 归属真源改用响应体回报的实际配置名（后端 sync_meta 已落盘），
              // 用户清单里该会话的 s.model 此刻还是旧值
              (_HG.modelBySid || (_HG.modelBySid = {}))[msid] =
                j.model || m || '';
              if (msid === _HG.sid) _HG.ctxRing = null;
              // 记忆里的归属也要改写成新配置名——否则旧归属（可能是网关
              // 实报名）与新 mname 不等，切回时被判 mismatch 清 0。分母
              // 归零由 /ctx 重新给，避免旧模型窗口继续当显示分母。
              // JSON 放在任何 delete 之前解析：解析失败也不留「内存清空 +
              // 旧归属」的中间态
              const k = 'hg-ctx:' + msid;
              let rec = null;
              try { rec = JSON.parse(localStorage.getItem(k) || 'null'); } catch (_) { rec = null; }
              rec = rec || {};
              rec.model = j.model || m || rec.model || '';
              rec.max = 0;
              delete rec.badMax;
              localStorage.setItem(k, JSON.stringify(rec));
            } catch (_) {}
            // 立即拉一次权威窗口，别让「分母已作废」的空白态等满 5s。
            // 同时清掉旧 SVG：只清内存不重画，圆环会停在上一帧的旧百分比，
            // 与胶囊空白、容量卡「首轮回复后统计」三处不一致
            try { if (msid === _HG.sid) _hgDrawCtxRing(0, 0); } catch (_) {}
            try { _hgCtxPoll(); } catch (_) {}
            // 会话列表放在成功之后再刷：先刷会在 set_model 落盘前读到旧
            // meta.model（GET 先于 POST 返回），把陈旧名灌回 _HG.sessions
            try { refreshSessions(); } catch (_) {}
            // 用户实锤「压缩结束后没自动切，又手动切了一次」：自动
            // 重试其实成功了（后端 quiet 重启进程），但前端一声不响——用户看不到
            // 「切好了」，以为没切就又点一次（幂等返回）。这里补一句明确回执
            if (retry) showBanner('上下文已压缩，已切换到「' + (j.model || m) + '」', 3600);
          }
        })
        .catch(() => {
          if (!_modelReq.live(mine)) return;     // 之后又切过：这次的结果作废
          if (_HG.sid !== msid) { showBanner('切换模型失败（那个会话仍用 ' + (prev || '默认') + '）', 3000, true); return; }
          _HG.model = prev; setChip(prev); _HG.vendor = prevConn; showBanner('切换模型失败', 3000, true);
        });
    } else { _HG.vendor = conn || ''; showBanner('模型 ' + m + ' 将用于新会话', 2200); }
  }
  async function execSlash(raw) {
    const m = raw.match(/^\/([a-z0-9_-]+)(?:\s+([\s\S]*))?$/i);
    if (!m) return false;
    const cmd = m[1].toLowerCase(), arg = (m[2] || '').trim();
    if (!HG_SLASH.some(x => x[0] === '/' + cmd) && !HG_SLASH_DEAD.some(x => x[0] === '/' + cmd)) return false;
    // CLI 纯交互命令——本地拦下说明去向，不进对话
    const dead = HG_SLASH_DEAD.find(x => x[0] === '/' + cmd);
    if (dead && cmd !== 'help') {
      renderSysCard('CLI 交互命令（headless 不可用）', [[dead[0], dead[1]]]);
      return true;
    }
    if (cmd === 'help') {
      renderSysCard('内建命令（本地执行，不进入对话）', HG_SLASH);
      renderSysCard('CLI 交互命令（headless 不可用，已本地拦截）', HG_SLASH_DEAD);
    } else if (cmd === 'mcp') {
      // headless 没有 CLI 的 MCP 面板——后端代跑 claude mcp list，
      // 原文按行渲染（server 名拆到左列，其余含连接状态在右列）
      (async () => {
        let j = null;
        try { j = await (await fetch('/api/harness/mcp_list')).json(); } catch(_) {}
        if (!j || !j.ok) {
          renderSysCard('MCP 服务器', [['查询失败', (j && j.err) || '网络错误']]);
          return;
        }
        const rows = String(j.output || '').split(/\r?\n/).filter(s => s.trim()).map(s => {
          const i = s.indexOf(':');
          return (i > 0 && i < 40) ? [s.slice(0, i).trim(), s.slice(i + 1).trim()] : ['', s.trim()];
        });
        renderSysCard('MCP 服务器（claude mcp list 实时状态）', rows.length ? rows : [['（空）', '没有配置任何 MCP 服务器']]);
      })();
    } else if (cmd === 'resume') {
      const side = _hgWrap.querySelector('.hg-side');
      if (side) { side.classList.remove('flash'); void side.offsetWidth; side.classList.add('flash'); }
      _hgSearchEl.focus();
      showBanner('点击左侧会话即可切换', 2200);
    } else if (cmd === 'clear') {
      newChat();
      showBanner('已新建会话', 2000);
    } else if (cmd === 'model') {
      // 窄屏下模型 chip 被收进「⋯」菜单（display:none），直接 .click() 会把
      // 弹层锚定到 (0,0)。统一走 _hgOpenModelPop，它自己挑可见锚点。
      if (!arg) { if (_hgOpenModelPop) _hgOpenModelPop(); return true; }
      await fetchModels();      // 每次重新拉（配置方案切换后模型映射变了）
      const kw = arg.toLowerCase();
      // 多方案并存：从分组清单里找——同名模型可能好几家都有，带上它属于哪个方案
      const all = [];
      (_HG.models.groups || []).forEach(g => (g.models || []).forEach(m => all.push({id: m.id, conn: g.name})));
      const hits = all.filter(x => x.id.toLowerCase().includes(kw));
      if (hits.length === 1) { applyModel(hits[0].id, hits[0].conn); showBanner('已切换模型 · ' + hits[0].id, 2400); }
      else if (!hits.length) showBanner('没有匹配「' + arg + '」的模型', 3000, true);
      else showBanner('匹配到多个：' + hits.map(x => x.id).join(' / '), 3400, true);
    } else if (cmd === 'status') {
      let ctx = null;
      if (_HG.sid) {
        try { ctx = await (await fetch('/api/harness/ctx?sid=' + encodeURIComponent(_HG.sid))).json(); } catch(_) {}
      }
      const rows = [
        ['会话', _HG.sid ? _HG.sid.slice(0, 8) + '…' : '未创建'],
        ['模型', _HG.model || (_HG.models && _HG.models.default) || '默认'],
        ['项目', _HG.cwd || '未选择'],
        ['进程', _HG.alive ? (_HG.busy ? '运行中 · 正在生成回复' : '空闲待命') : '未运行（发送消息自动恢复）'],
        ['权限', _HG_PERMS[_HG.perm] || '自动执行'],
        ['思考', _HG.thinkLv ? (_HG_THINKS[_HG.thinkLv] || _HG.thinkLv) : '默认'],
      ];
      if (ctx && ctx.ok && ctx.window) {
        // 与圆环/侧栏同口径 clamp：badMax 放行后 used 可合法超过显示分母
        const pct = ctx.used
          ? Math.min(100, Math.round(ctx.used / ctx.window * 100)) + '%' : '—';
        const u = ctx.used ? (ctx.used / 1000).toFixed(1) + 'K / ' + (ctx.window / 1000).toFixed(0) + 'K (' + pct + ')' : '';
        rows.push(['上下文', ctx.compacted ? (u ? u + ' · ' : '') + '压缩后待首轮回复' : (u || '首轮回复后统计')]);
      }
      renderSysCard('会话状态', rows);
    } else if (cmd === 'compact') {
      // 实测 headless（stream-json stdin）下，用户消息里的斜杠命令会被真实
      // 执行——发 /compact 触发 compacting 状态事件 →压缩→重新 init（事件流
      // 已有分割线渲染）。走正常发送管线，压缩过程与耗时照常显示；arg 作为
      // 保留要点附给 CLI。后端超窗守卫已放行 /compact。
      await dispatch('/compact' + (arg ? ' ' + arg : ''), null, null, false);
    } else if (cmd === 'rescue') {
      // 超窗救援——API 400 爆窗（/compact 压不动的爆死态）时丢中部
      // 最大回合回安全余量：首回合任务定义与最近内容保留，末回合被裁时
      // 后端自动重发该回合指令续跑。历史全量备份。
      if (!_HG.sid) { showBanner('当前没有活动会话', 2200); return true; }
      try {
        const r = await fetch('/api/harness/rescue', {method:'POST',
          headers:{'Content-Type':'application/json'},
          body: JSON.stringify({sid: _HG.sid})});
        const j = await r.json();
        showBanner(j.ok ? j.msg : ('救援失败：' + (j.err || '未知')), 5200, !j.ok);
      } catch(e) { showBanner('救援失败：' + e, 3000, true); }
    } else if (cmd === 'rewind') {
      // 会话回退——截断转写到最后第 N 个完整回合（备份保全量），
      // 杀进程，下次发消息 --resume 续上回退后的上下文。爆死态（/compact
      // 都压不动）与「上一轮搞砸了」的统一逃生门。
      if (!_HG.sid) { showBanner('当前没有活动会话', 2200); return true; }
      const n = Math.max(1, Math.min(50, parseInt(arg, 10) || 1));
      try {
        const r = await fetch('/api/harness/rewind', {method:'POST',
          headers:{'Content-Type':'application/json'},
          body: JSON.stringify({sid: _HG.sid, turns: n})});
        const j = await r.json();
        showBanner(j.ok ? (j.msg + '——发送消息即续上')
                        : ('回退失败：' + (j.err || '未知')), 4600, !j.ok);
      } catch(e) { showBanner('回退失败：' + e, 3000, true); }
    } else if (cmd === 'exit') {
      if (!_HG.sid) { showBanner('当前没有活动会话', 2200); return true; }
      fetch('/api/harness/kill', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({sid: _HG.sid})}).catch(() => {});
      showBanner('进程退出中，发送消息自动恢复', 2600);
    }
    return true;
  }
  // 技能的中文说明表（键 = 技能名小写连字符）。这里只放通用技能；只在某个环境里才
  // 有的技能（只在特定环境里才有的技能仓库）的说明由对应模块经
  // registerSkillZh 并进来，对外发行版不带那个模块时表里就没有它们。
  const SKILL_ZH = {
    'data-analysis': '数据分析与可视化：查库、报表、表格自动化',
    'database-operations': '数据库设计/迁移/SQL优化/索引/N+1 治理',
    'doc-coauthoring': '结构化文档协作撰写（方案/规格/决策文档）',
    'find-skills': '发现并安装新技能',
    'kernel-weekly': '抓 LWN 周刊生成中文内核周报档案',
    'log-analyzer': '日志解析/检索/错误模式/堆栈分析',
    'mermaid-diagram': '生成 Mermaid 图（流程/架构/时序/脑图）',
    'office': 'Excel/Word/PPT/Google 文档处理与自动化',
    'pdf-text-extractor': 'PDF 文本提取（支持 OCR）',
    'playwright-scraper-skill': 'Playwright 网页抓取（带反爬处理）',
    'self-improving-agent': '沉淀纠错与经验，持续自我改进',
    'stop-slop-zh': '去除中文 AI 腔，让文字更自然',
    'windows-ui-automation': 'Windows GUI 自动化（鼠标/键盘/窗口）',
    'dataviz': '图表/仪表盘设计系统（配色/可访问性）',
    'claude-api': 'Claude API/SDK 参考（模型/定价/流式）',
    'planning-with-files': '文件式任务计划（task_plan/findings/progress）',
    'code-review': '审查当前 diff/PR 的正确性与可简化点',
    'simplify': '对当前改动做复用/简化/效率清理并应用',
    'security-review': '对当前分支改动做安全审查',
    'init': '生成 CLAUDE.md 项目说明文件',
    'run': '启动项目应用并驱动验证改动',
    'loop': '按周期重复运行某个提示词/命令',
  };
  // 并入一批技能中文说明（可选功能模块在模块求值时调；同名覆盖）
  function registerSkillZh(map) { Object.assign(SKILL_ZH, map || {}); }
  function _skillDesc(s) {
    // 键归一化：技能 name 可能是「Data Analysis」（大写+空格）而映射键是
    // data-analysis（小写连字符）——统一 lower+空格/下划线转连字符再查
    const n = (s.name || '').toLowerCase().replace(/[\s_]+/g, '-');
    const d = s.desc || s.description || '';
    return SKILL_ZH[n] || (_HG.skillZh || {})[n] || (_HG.skillZh || {})[d] || d;
  }
  function _skillZhSync() {
    const norm = (n) => (n || '').toLowerCase().replace(/[\s_]+/g, '-');
    const need = (_HG.skills || []).filter(s => {
      const d = (s.desc || '').trim();
      return d && !/[一-鿿]/.test(d) && !SKILL_ZH[norm(s.name)];
    });
    if (!need.length) return;
    fetch('/api/harness/skill_zh/translate', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({items: need.map(s => ({name: s.name, desc: s.desc}))})})
      .then(r => r.json()).then(j => {
        if (!j.ok || !j.map) return;
        _HG.skillZh = Object.assign({}, _HG.skillZh, j.map);
        // 菜单若开着：热替换各项描述，不用关了重开（openPop 不带 kind 类
        // 的话 .hg-pop.skill 永远查不到，热替换从未生效）
        const pop = _hgWrap.querySelector('.hg-pop.skill');
        if (pop) pop.querySelectorAll('[data-skill]').forEach(el => {
          const s = (_HG.skills || []).find(x => x.name === el.dataset.skill);
          if (!s) return;
          const span = el.querySelector('span');
          if (span) span.textContent = _skillDesc(s).slice(0, 60);
        });
        if (_HG.pop === 'slash') slashMenuUpdate();
      }).catch(() => {});
  }
  function slashMenuUpdate() {
    const mm = _hgInput.value.match(/^\/([a-z0-9_-]*)$/i);
    if (!mm) { if (_HG.pop === 'slash') closePop(); return; }
    const kw = mm[1].toLowerCase();
    const built = HG_SLASH.filter(x => x[0].slice(1).startsWith(kw))
      .map(x => ({ slash: x[0].slice(1), desc: x[1] }));
    const sk = (_HG.skills || []).filter(s => (s.name || '').toLowerCase().startsWith(kw))
      .map(s => ({ skill: s.name, desc: _skillDesc(s).slice(0, 70) }));
    const list = built.concat(sk);
    if (!list.length) { if (_HG.pop === 'slash') closePop(); return; }
    _HG.slashList = list; _HG.slashSel = 0;
    const html = '<div class="hg-pop-list">' + list.map((x, i) =>
      `<div class="hg-pop-item${i === 0 ? ' on' : ''}" data-i="${i}"><b>/${esc(x.slash || x.skill)}</b><span>${esc(x.desc || '')}</span></div>`).join('') +
      '</div><div class="hg-pop-foot">ⓘ 输入内容以搜索命令、技能</div>';
    const p = openPop('slash', _hgInput, html);
    // openPop 的 left/bottom 按 card-wrap 坐标系算，而挂载点 .hg-input-stack
    // 自身是定位元素——照搬会错位（菜单飘进消息区）。这里按 stack 原位
    // 重定位：与 textarea 同宽、贴其上缘 6px（参考 CLI 的命令面板位置）
    if (p) {
      p.style.left = '0';
      p.style.right = '0';
      p.style.width = 'auto';
      p.style.bottom = 'calc(100% + 6px)';
    }
    // 技能懒加载：首次敲 / 后台拉一次，到了重弹把技能补进菜单
    if (!_HG.skills) {
      _HG.skills = [];
      fetch('/api/harness/skills').then(r => r.json()).then(j => {
        _HG.skills = (j.ok && j.skills) || [];
        _HG.skillZh = (j.ok && j.zh) || {};
        _skillZhSync();
        if (_HG.pop === 'slash') slashMenuUpdate();
      }).catch(() => {});
    }
  }
  function slashHighlight() {
    const p = _hgWrap.querySelector('.hg-pop.slash');
    if (!p) return;
    const items = p.querySelectorAll('.hg-pop-item');
    items.forEach((el, i) => el.classList.toggle('on', i === _HG.slashSel));
    const cur = items[_HG.slashSel];
    if (cur) cur.scrollIntoView({ block: 'nearest' });
  }
  function handleSlashKey(e) {
    if (_HG.pop !== 'slash') return false;
    const list = _HG.slashList || [];
    if (!list.length) return false;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const n = list.length;
      _HG.slashSel = e.key === 'ArrowDown' ? (_HG.slashSel + 1) % n : (_HG.slashSel - 1 + n) % n;
      slashHighlight();
      return true;
    }
    if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey && !e.isComposing)) {
      e.preventDefault();
      slashPick(list[_HG.slashSel >= 0 ? _HG.slashSel : 0]);
      return true;
    }
    if (e.key === 'Escape') { e.preventDefault(); closePop(); return true; }
    return false;
  }
  function slashPick(x) {
    if (!x) return;
    closePop();
    _hgInput.value = ''; _hgInput.style.height = 'auto'; renderOverlay('');
    if (x.slash) {
      if (x.slash === 'model') {
        if (_hgOpenModelPop) _hgOpenModelPop();
        else _hgQ('[data-hg-model]').click();
      }
      else execSlash('/' + x.slash);
    } else {
      _hgInput.value = '/' + x.skill + ' ';           // 技能：插入待补参（同⚡按钮行为）
      renderOverlay(_hgInput.value, teamOf(_HG.sessions, _HG.sid));
      _hgInput.focus();
    }
  }
  /** Agent Teams：成员会话只听负责人的。用户的话有几条路通向一个会话——发送键 / 回车
   *  （send）、气泡上的重发（main.js）、忙时改走的排队账本（queuePush）、它们汇合的
   *  dispatch——每条路进来先问这里一次（后端 /send 与 /queue 同样拒收，这里是让用户
   *  当场看到原因）。挂着的附件一并清掉（留着也发不出去，还会按会话暂存带回来）；
   *  文本不放回输入框（成员会话的输入框是禁用的）。不是成员会话返回 false；
   *  sid 缺省指当前会话。 */
  function sendRefusedByTeam(sid) {
    if (teamOf(_HG.sessions, sid === undefined ? _HG.sid : sid).role !== 'member') return false;
    if (_HG.atts.length) { clearAtts(); if (_HG.sid) delete _HG.attsBy[_HG.sid]; }
    showBanner(TEAM_MEMBER_NO_SEND, 3000, true);
    return true;
  }
  /** 引用消息拼在正文前面的那一段（发送与「排队」共用一份写法）。 */
  function quoteHead(q) {
    const qt = q.text.length > 2000 ? q.text.slice(0, 2000) + '…（引用已截断）' : q.text;
    return `[引用 ${q.who} 的消息]\n${qt}\n\n[我的问题]\n`;
  }
  /** Agent Teams：行首「@岗位名 …」先问后端是不是直达（POST /api/harness/team/direct）。
   *  是 → 后端直接投给成员，负责人会话流里的那一行由后端的事件画回来（这里不先画）；
   *  不是 → 返回 false，调用方照常往下发。
   *  返回 true = 这一条处理完了（送到了成员，或者被后端拒了、原因已经提示、原文留在
   *  输入框里）。网络异常按「不确定」处理：返回 false 走普通发送——宁可多问负责人一句，
   *  不能让这句话无声消失。不看负责人忙不忙：直达不进负责人的队列。 */
  async function sendDirect(text) {
    const sid = _HG.sid;
    const quote = _HG.quote && text ? quoteHead(_HG.quote) : '';
    const images = _HG.atts.filter(a => a.isImg).map(a => a.path);
    const files = _HG.atts.filter(a => !a.isImg).map(a => a.path);
    let j = null;
    try {
      const r = await fetch('/api/harness/team/direct', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({sid, text, prefix: quote, images, files})});
      j = await r.json();
    } catch (_) { return false; }
    if (!j) return false;
    if (!j.direct) {
      // 后端说不算直达：是岗位规则判的就照常发；是「这个会话此刻用不了团队」的也照常发
      // （前端的会话列表慢半拍才会出现），其余的拒收留话给用户看
      if (j.ok === false && j.code !== 'TEAM_DISABLED' && j.code !== 'TEAM_CALLER_UNKNOWN') {
        showBanner(j.err || '发送失败', 4200, true);
        return true;
      }
      return false;
    }
    _hgInput.value = ''; _hgInput.style.height = 'auto'; renderOverlay('');
    clearAtts();
    if (sid) delete _HG.attsBy[sid];
    if (quote) setQuote(null);
    _hgHistAppend(sid, text);          // 输入历史记用户原话（带 @）
    _HG.histNav = null;
    const out = directOutcome(j.results);
    if (out) showBanner(out.text, out.warn ? 5200 : 2600, !!out.warn);
    refreshSessions();                 // 可能有岗位是刚被 @ 起来的：成员条要跟上
    return true;
  }
  // 有一次发送还在「等后端判定行首的 @ 是不是直达」
  let _hgDirectAsking = false;
  async function send() {
    // Agent Teams：成员会话只听负责人的——输入框是禁用的，但附件、截图还有路可走；
    // 也要排在「忙时改成排队」之前（排队的条目由后端在回合结束时真发）
    if (sendRefusedByTeam()) return;
    // 附件还在上传（贴图、选文件之后立刻回车是常事）：等它传完再取，不然这条消息发出去时
    // 不带它。等的时候不快照输入框——传完按当下的内容发；这会儿切走了会话就不发了。
    // 等待中再按回车也只是多一个在等的：先醒的那个同步把输入框取走，后醒的读到空的就退出
    if (attsUploading()) {
      const sid0 = _HG.sid;
      while (attsUploading()) {
        await attsUploaded();
        if (_HG.sid !== sid0) return;
      }
    }
    let text = _hgInput.value.trim();
    if (!text && !_HG.atts.length) return;
    // Agent Teams（用户拍板「@ 就是给该角色发消息」）：行首 @ 的先看是不是直达——排在
    // 拼引用之前（引用另走 prefix）与忙时排队之前（直达不等负责人）。
    // 等后端判定的这会儿输入框还没取走：再按回车会把同一句再判一次、再发一次
    if (mayDirect(text) && teamOf(_HG.sessions, _HG.sid).role === 'lead') {
      if (_hgDirectAsking) return;
      _hgDirectAsking = true;
      let direct = false;
      try { direct = await sendDirect(text); } finally { _hgDirectAsking = false; }
      if (direct) return;
    }
    // （用户实锤「排队消息没带引用，引用条一直堆积」）：引用拼装
    // 上移到发送入口（dispatch 与 busy 排队共用）——只在 dispatch 内拼的
    // 话 busy 分支直接把裸 text 入队，服务端泵发出的是无引用裸文本，且引用
    // 条无人清=永久堆积。此处拼好完整文本再分发，两路同享；泵逐条 dispatch
    // 时只有第一条带引用的既定语义不变（后续排队项是新输入的独立消息）
    if (_HG.quote && text) {
      text = quoteHead(_HG.quote) + text;
      setQuote(null);
    }
    // 内建斜杠命令本地执行（附件与命令互斥，命令不需要附件）
    if (!_HG.atts.length && text.startsWith('/')) {
      const c0 = text.split(/\s/, 1)[0].toLowerCase();
      // DEAD 表命中也本地执行（拦下 CLI 交互命令，不发后端白耗一轮）
      if (HG_SLASH.some(x => x[0] === c0) || HG_SLASH_DEAD.some(x => x[0] === c0)) {
        _hgInput.value = ''; _hgInput.style.height = 'auto'; renderOverlay('');
        execSlash(text);
        return;
      }
    }
    const images = _HG.atts.filter(a => a.isImg).map(a => a.path);
    const files = _HG.atts.filter(a => !a.isImg).map(a => a.path);
    const atts = _HG.atts.slice();       // 没发成时要放回去的那些（clearAtts 之后就取不到了）
    // 回复执行中不拦「正在回复中」——排进队列（ZCode 式），
    // 结束后自动发送；排队条上可 ↑立即 / ✎编辑 / 🗑丢弃
    if (_HG.busy) {
      queuePush({ text, images, files });
      _hgInput.value = ''; _hgInput.style.height = 'auto'; renderOverlay('');
      clearAtts();
      if (_HG.sid) delete _HG.attsBy[_HG.sid];   // 已随消息带走，暂存别再还回来
      return;
    }
    _hgInput.value = ''; _hgInput.style.height = 'auto'; renderOverlay('');
    clearAtts();
    if (_HG.sid) delete _HG.attsBy[_HG.sid];
    dispatch(text, images, files, true, atts);
  }
  async function stopGen() {
    if (!_HG.sid) return;
    const sid = _HG.sid;
    // （用户常用「停止后立刻续发」）：记录**停止请求时刻**——本地收尾
    // 冒 2.3s 超时，期间新回合可能已开始；所有「是否属于停止回合」的判定
    // 都必须用这个时刻与回合 startedAt 比较，而不是本地收尾执行时刻。
    _HG._stopReqAt = Date.now();
    // （用户实锤「工作中 6s 头挂着点开空的」）本地收尾：与后端
    // interrupted 帧同构（exit 行入组+定稿中断态+子代理收尾+窗格收起），
    // 防组头永挂「工作中 Ns」。时间戳供 v4bridge 侧迟到帧去重（_stopLocalAt）
    function _stopLocalFinish(why) {
      // 停止请求后用户可能已续发（新回合活组已建立）——此时本地
      // 收尾绝不能定格/记账新回合，也不得把 stopLocalAt 设到未来（会误标
      // 下一回合）。stale 判定：当前组开始时刻晚于停止请求 500ms。
      try {
        const _reqAt = _HG._stopReqAt || 0;
        const _g = _HG.grp;
        if (_reqAt && _g && _g.t0 && _g.t0 > _reqAt + 500) return;
      } catch (_) {}
      try { renderExit('已中断回复'); } catch (_) {}
      try { grpFinalize(true, { interrupted: true, hist: _hgTailAdopt(), turnEnd: true }); } catch (_) {}
      _HG._stopLocalAt = _HG._stopReqAt || Date.now();
      _HG._stopLocalSid = _HG.sid;   // 闸按会话归属，跨会话不误吞
      setBusy(false);
      try { showBanner('中断' + why + '，已本地收尾', 3000); } catch (_) {}
      try { _hgAskDismiss(_hgAskDockEl && _hgAskDockEl.querySelector('.h-ask:not(.done)'),
                          '已随会话中断失效'); } catch (_) {}   // 对齐 interrupted 分支（ask 面板不空挂）
      try { _hgAgentsSweep(true); } catch (_) {}
      try { _hgTurnEnd('interrupt', 0); } catch (_) {}
      try { _subEnd(); } catch (_) {}
    }
    // （用户底线：中断必须立刻生效）本地收尾先行，0ms 定格 UI 并
    // 释放输入；后端 interrupt 只做后台通知，绝不 await 网络——先 fetch 再
    // 等事件兜底的话，主服务繁忙/连接卡死时按钮长时间无反应，busy 不释放，
    // 用户「既不能发也不能停」。迟到 interrupted 帧由
    // _HG._stopLocalAt/_stopLocalSid 闸（v4bridge 终态收口）去重。
    _stopLocalFinish('已请求');
    try {
      const r = await fetch('/api/harness/interrupt', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({sid})});
      const j = await r.json().catch(() => null);
      // 后端明确拒绝（没有进行中的回复）：本地已收尾，仅提示原因
      if (j && !j.ok && j.err && _HG.sid === sid) showBanner(j.err, 2500);
    } catch (_) {
      // 连接异常：本地已定格，无需回滚（后端进程由 worker 监护自愈）
    }
  }
  function handleHistoryKey(e) {
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return false;
    if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return false;
    const value = _hgInput.value;
    const nav = _HG.histNav;
    const untouched = nav && value === nav.recalled;
    if (e.key === 'ArrowUp') {
      if (value !== '' && !untouched) return false;
      const history = untouched ? nav.history : _hgHistRead(_HG.sid || 'draft');
      if (!history.length) return false;
      e.preventDefault();
      if (untouched && nav.index === 0) return true;
      const idx = untouched ? nav.index - 1 : history.length - 1;
      const draft = untouched ? nav.draft : value;
      _HG.histNav = { history, index: idx, draft, recalled: history[idx] };
      _hgInput.value = history[idx];
      _hgInput.style.height = 'auto'; _hgInput.style.height = Math.min(_hgInput.scrollHeight, 200) + 'px';
      renderOverlay(_hgInput.value, teamOf(_HG.sessions, _HG.sid));
      requestAnimationFrame(() => _hgInput.setSelectionRange(_hgInput.value.length, _hgInput.value.length));
      return true;
    }
    if (!untouched) return false;
    e.preventDefault();
    if (nav.index >= nav.history.length - 1) {
      _hgInput.value = nav.draft; _HG.histNav = null;
      renderOverlay(_hgInput.value, teamOf(_HG.sessions, _HG.sid));
    } else {
      _HG.histNav = { history: nav.history, index: nav.index + 1, draft: nav.draft, recalled: nav.history[nav.index + 1] };
      _hgInput.value = _HG.histNav.recalled;
      renderOverlay(_hgInput.value, teamOf(_HG.sessions, _HG.sid));
    }
    return true;
  }

export { _skillDesc, _skillZhSync, applyModel, dispatch, handleHistoryKey, handleSlashKey, newChat, registerSkillZh, renderList };
export { send, sendRefusedByTeam, slashMenuUpdate, slashPick, stopGen };
