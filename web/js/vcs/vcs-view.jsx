// 版本面板 React 渲染层：主区 tab 面板（工程选择 / 头部 / 操作条 / 改动列表 / 最近提交 / 展开清单）、
// 提交历史弹窗的壳（工具条 / 列表与详情容器 / 分页器）、提交确认弹窗、SSH 远端加速弹窗、
// 分支/Stash/标签对话框与确认框的壳。
// 控制器在 vcs-panel.js（面板 + 历史弹窗）与 vcs-git-ops.js（操作对话框），共享状态在 vcs-state.js。
// 列表与详情的内容由控制器按纯逻辑片段（vcs-pure.js）写进容器；壳里的交互由 React 回调转给控制器。
import { useMemo, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import { dlgStore, cfmStore, vcsApi } from './vcs-state.js';
import { VCS_ST_CLS, VCS_ST_TXT, vcsChgText, vcsGroupFiles, vcsRemoteChipInfo } from './vcs-pure.js';

vcsApi.flush = (fn) => flushSync(fn);

// dangerouslySetInnerHTML 要的是对象；React 按引用比较它，每次渲染新建对象会让
// 同一段 HTML 被整块重写（内含的输入框/按钮被换新，控制器手里捕获的节点全部过期）。
// 按 HTML 字符串做依赖，字符串没变就返回同一个对象。
function useHtml(html) {
  return useMemo(() => ({ __html: html || '' }), [html]);
}

function Icon({ h }) {
  const d = useHtml(h);
  return <span style={{ display: 'inline-flex', verticalAlign: '-2.5px' }} dangerouslySetInnerHTML={d} />;
}

// ---- 面板 ----
function RootRow({ st, ctl }) {
  const roots = st.roots;
  const has = !!(roots && roots.length);
  return (
    <div className="hg-vcs-rootrow">
      <span className="hg-vcs-roott">工程</span>
      <select name="hg_vcs_root" className="hg-vcs-root" value={st.root}
              onChange={(e) => ctl.switchRoot(e.target.value)}>
        {has
          ? roots.map(r => <option value={r} key={r}>{r}</option>)
          : <option value="">{roots ? '（文件树为空）' : '加载中…'}</option>}
      </select>
      <button className="btn ghost icon-btn" name="hg_vcs_refresh" title="刷新状态" style={{ flexShrink: 0 }}
              onClick={() => ctl.refresh()}>⟳</button>
    </div>
  );
}

function Head({ D, chgBusy, ctl }) {
  if (D.err && D.vcs) {
    return <div className="hg-vcs-head"><span className="hg-vcs-badge">{D.vcs}</span>
      <span className="hg-vcs-warn">{D.err}</span></div>;
  }
  if (!D.vcs) {
    return <div className="hg-vcs-head"><span className="hg-vcs-badge none">非版本控制目录</span>
      <span className="hg-vcs-warn">当前工程目录没有 .git / .svn 标记。</span></div>;
  }
  if (!D.tool) {
    return <div className="hg-vcs-head"><span className="hg-vcs-badge">{D.vcs}</span>
      <span className="hg-vcs-warn">{D.vcs} 客户端未安装——安装 {D.vcs} 命令行并重启工具后可用（查看不受影响的数据以缓存为准）。</span></div>;
  }
  const rev = D.rev ? ' · ' + D.rev : '';
  const ab = (D.vcs === 'git' && (D.ahead || D.behind)) ? ` · ↑${D.ahead || 0} ↓${D.behind || 0}` : '';
  const chip = vcsRemoteChipInfo(D);
  return (
    <div className="hg-vcs-head">
      <span className={'hg-vcs-badge ' + (D.vcs || '')}>{D.vcs}</span>
      <button className="hg-vcs-branch hg-vcs-branchbtn" name="hg_vcs_branch"
              title={D.vcs === 'git' ? '点击切换 / 管理分支' : 'svn 无分支概念'}
              onClick={(e) => { e.stopPropagation(); ctl.branch(); }}>⎇ {D.branch || '(游离 HEAD)'}{rev}{ab}</button>
      <span className="hg-vcs-count">{vcsChgText(D, chgBusy)}</span>
      {chip ? <button className={'hg-vcs-rmchip' + (chip.cls ? ' ' + chip.cls : '')} name="hg_vcs_remote"
                     title={chip.title} onClick={(e) => { e.stopPropagation(); ctl.remote(); }}>{chip.label}</button> : null}
    </div>
  );
}

function Acts({ D, busy, nSel, ctl }) {
  const canOp = !!(D.tool && !busy);
  const git = D.vcs === 'git';
  return (
    <div className="hg-vcs-acts">
      <button className="btn ghost" name="hg_vcs_commit" disabled={!(canOp && nSel)} onClick={() => ctl.commit()}>☑ 提交（{nSel}）</button>
      <button className="btn ghost" name="hg_vcs_update" disabled={!canOp} onClick={() => ctl.update()}>⇩ {git ? 'Pull' : 'Update'}</button>
      {git ? <button className="btn ghost" name="hg_vcs_push" disabled={!canOp} title="推送到远端（不自动执行）" onClick={() => ctl.push()}>⇧ Push</button> : null}
      {git ? <button className="btn ghost" name="hg_vcs_unstage" disabled={!(canOp && nSel)} title="把勾选文件移出暂存区（相当于 git restore --staged）" onClick={() => ctl.unstage()}>撤销暂存</button> : null}
      <button className="btn ghost hg-vcs-danger" name="hg_vcs_discard" disabled={!(canOp && nSel)}
              title={git ? '丢弃勾选文件的工作区改动（不可逆，会先自动快照）' : 'revert 勾选文件（不可逆，会先自动快照）'}
              onClick={() => ctl.discard()}>丢弃改动</button>
      {git ? <button className="btn ghost" name="hg_vcs_stash" disabled={!canOp} title="暂存管理（stash 列表 / 存入 / 取出）" onClick={() => ctl.stash()}>Stash</button> : null}
      {git ? <button className="btn ghost" name="hg_vcs_fetch" disabled={!canOp} title="只取远端更新不合并，先看清再决定" onClick={() => ctl.fetch()}>Fetch</button> : null}
      {git ? <button className="btn ghost" name="hg_vcs_tags" disabled={!canOp} title="标签管理（创建 / 删除）" onClick={() => ctl.tags()}>标签</button> : null}
      <span className="hg-vcs-hint">勾选后提交；点行看改动</span>
    </div>
  );
}

function FileRow({ f, i, selected, ctl }) {
  const cls = VCS_ST_CLS[f.st] || 'm';
  return (
    <div className="hg-vcs-frow" data-i={i} onClick={(e) => { if (e.target.closest('input') || e.target.closest('button')) return; ctl.fileClick(f); }}>
      <span className={'hg-vcs-st ' + cls} title={VCS_ST_TXT[f.st] || f.st}>{f.st}</span>
      <input type="checkbox" name="hg_vcs_f" className="hg-vcs-ck" data-rel={f.rel} checked={selected}
             title="勾选纳入提交" onChange={(e) => ctl.toggleFile(f.rel, e.target.checked)} />
      <span className="hg-vcs-fpath" title={f.path}>
        {f.st === 'R' && f.old_rel ? <span className="hg-vcs-ren">{f.old_rel} →</span> : null}{f.rel}
      </span>
      {f.st === '?' ? <button className="btn ghost icon-btn" name="hg_vcs_addone" data-rel={f.rel}
                             title="svn add / git add 纳入版本控制" style={{ flexShrink: 0 }}
                             onClick={(e) => { e.stopPropagation(); ctl.addOne(f.rel); }}>＋</button> : null}
    </div>
  );
}

function FilesBlock({ st, ctl }) {
  const D = st.data;
  const g = vcsGroupFiles(D, st.showUnv);
  const sel = st.selSet;
  const row = ([f, i]) => <FileRow key={i} f={f} i={i} selected={!!(sel && sel.has(f.rel))} ctl={ctl} />;
  return (
    <>
      {g.coreN
        ? <div className="hg-vcs-files">{g.core.map(row)}</div>
        : null}
      {g.coreN && D.truncated ? <div className="hg-vcs-more">还有 {D.truncated} 个实质改动未显示（用命令行查看）</div> : null}
      {g.coreN && D.changes_timeout && D.changes_shallow
        ? <div className="hg-vcs-more">以上为顶层扫描结果（全树扫描未完成，完整改动请用命令行 svn status 查看或点 ⟳ 重试）</div> : null}
      {!g.coreN ? (
        D.changes_timeout
          ? <div className="hg-vcs-empty">全树改动扫描超时（网络盘大仓库）——版本信息已就绪；改动列表请用命令行 svn status 查看。</div>
          : (D.changes_pending && (st.chgBusy || D.changes_shallow))
            ? <div className="hg-vcs-empty">改动列表扫描中…（网络盘大仓库可能需要数十秒）</div>
            : (g.svn && (g.unv.length || D.truncated_unv))
              ? <div className="hg-vcs-empty">没有实质改动（{g.unv.length ? '另有 ' + g.unv.length + ' 个未版本控制文件已折叠，点下方展开可 svn add' : D.truncated_unv + ' 个未版本控制文件因 500 条额度截断未显示'}）。</div>
              : <div className="hg-vcs-empty">工作区干净，没有未提交的改动。</div>
      ) : null}
      {g.svn && (g.unv.length || D.truncated_unv) ? (
        <div className="hg-vcs-unv" data-vcs-unv="1"
             onClick={(e) => { if (e.target.closest('input') || e.target.closest('button') || e.target.closest('.hg-vcs-frow')) return; ctl.toggleUnv(); }}>
          {g.showUnv
            ? <>
                <div className="hg-vcs-unv-t">▾ 未版本控制 {g.unv.length}{D.truncated_unv ? '+' : ''} 个（点收起）——勾选后提交时先 svn add 再提交{D.truncated_unv ? '；另有 ' + D.truncated_unv + ' 个未列出' : ''}</div>
                <div className="hg-vcs-files">{g.unv.map(row)}</div>
              </>
            : <div className="hg-vcs-unv-t">▸ 未版本控制 {g.unv.length || D.truncated_unv}{D.truncated_unv && g.unv.length ? '+' : ''} 个（{g.unv.length ? '编译产物/临时文件为主——点展开' + (D.truncated_unv ? '，仅列出前 ' + g.unv.length + ' 个' : '') : '全部因 500 条额度截断未列出——实质改动占满了额度'}）</div>}
        </div>
      ) : null}
    </>
  );
}

function CfBlock({ on, html, rev }) {
  const d = useHtml(on ? html : '');
  return <div className="hg-vcs-cfiles" data-vcsfiles={rev} style={on ? undefined : { display: 'none' }}
              dangerouslySetInnerHTML={d} />;
}

function Recent({ st, ctl }) {
  const log = st.log;
  if (!log) return null;
  const exp = st.expSet || new Set();
  const cfHtml = st.cfHtml || {};
  return (
    <>
      <div className="hg-vcs-sec">最近提交（点行看该提交改了什么）</div>
      {log.slice(0, 20).map(c => {
        const rev = c.rev || '';
        const on = exp.has(rev);
        return (
          <div key={rev}>
            <div className="hg-vcs-logrow" data-vcsrev={rev} title={c.msg || ''} style={{ cursor: 'pointer' }}
                 onClick={() => ctl.toggleExp(rev)}>
              <span className="hg-vcs-logrev">{c.short || c.rev || ''}</span>
              <span className="hg-vcs-logmsg">{(c.msg || '').slice(0, 60)}</span>
              {c.ins != null ? <span className="hg-vcs-stat"><b className="up">+{c.ins || 0}</b> <b className="del">-{c.del || 0}</b></span> : null}
              <span className="hg-vcs-logau">{c.author || ''}</span>
            </div>
            <CfBlock rev={rev} on={on} html={cfHtml[rev] || ''} />
          </div>
        );
      })}
      {log.length > 20
        ? <div className="hg-vcs-hlfoot">已显示最近 20 / 共 {st.total || log.length} 条——点上方历史按钮看全部</div> : null}
    </>
  );
}

/** 版本面板主体：按快照画工程选择 / 头部 / 操作条 / 改动列表 / 最近提交。 */
export function VcsPanel({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const D = st.data;
  return (
    <div className="hg-vcs-pane" data-vcs-root>
      <RootRow st={st} ctl={ctl} />
      {D == null ? (st.roots && !st.roots.length
        ? <div className="hg-vcs-empty">先在左侧文件树「＋」打开一个工程目录，这里会显示它的 git / svn 状态。</div>
        : <div className="hg-vcs-loading">加载中…</div>) : null}
      {D != null && D.err && D.code !== 'not_wc' ? (
        <>
          <div className="hg-vcs-empty">{D.err}</div>
          <div className="hg-vcs-acts"><button className="btn ghost" name="hg_vcs_refresh" onClick={() => ctl.refresh()}>⟳ 重试</button></div>
        </>
      ) : null}
      {D != null && !(D.err && D.code !== 'not_wc') ? <Head D={D} chgBusy={st.chgBusy} ctl={ctl} /> : null}
      {D != null && D.vcs ? (
        <>
          <Acts D={D} busy={st.busy} nSel={st.selSize} ctl={ctl} />
          <FilesBlock st={st} ctl={ctl} />
          {st.out ? <div className="hg-vcs-out"><div className="hg-vcs-out-t">上次命令输出</div><pre>{st.out.slice(0, 4000)}</pre></div> : null}
          <div className="hg-vcs-acts">
            <button className="btn ghost" name="hg_vcs_logbtn" disabled={!(D.tool && !st.busy)}
                    title={st.busy ? '状态扫描中，稍候再点' : ''} onClick={() => ctl.histOpen()}>
              <Icon h={ICO16.log} /> 提交历史{st.busy ? '（扫描中…）' : ''}</button>
            <button className="btn ghost" name="hg_vcs_refresh" disabled={!!st.busy} onClick={() => ctl.refresh()}>⟳ 刷新</button>
          </div>
          <Recent st={st} ctl={ctl} />
        </>
      ) : null}
    </div>
  );
}

/** 提交历史弹窗的壳：工具条 inputs / 列表容器 / 详情容器 / 分页器 / 动作条。
 *  页大小与图形按钮是受控的；文本 / 日期输入与「清除筛选」按钮由控制器挂载后绑定（不走 React 值，防抖输入不受重渲染影响）。 */
export function VcsHistOverlay({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  if (!st.open) return null;
  return (
    <div className="hg-modal hg-modal-vcslog">
      <div className="hg-modal-title"><Icon h={ICO16.log} /> 提交历史 · {st.vcs}{st.branch ? ' · ⎇ ' + st.branch : ''}</div>
      <div className="hg-vcs-htool">
        <input autoComplete="off" name="hg_vcs_hsearch" className="hg-vcs-hsearch" data-vcs-hq="text"
               placeholder={st.searchPh} spellCheck={false} />
        {st.isSvn ? null : (
          <>
            <input autoComplete="off" name="hg_vcs_hauthor" className="hg-vcs-hauthor" data-vcs-hq="author"
                   list="hg-vcs-authors" placeholder="作者" spellCheck={false} />
            <datalist id="hg-vcs-authors" />
          </>
        )}
        <button className={'btn ghost hg-vcs-chip' + (st.chipOn === 'today' ? ' on' : '')} data-vcs-chip="today" type="button"
                onClick={() => ctl.chip('today')}>今天</button>
        <button className={'btn ghost hg-vcs-chip' + (st.chipOn === '7d' ? ' on' : '')} data-vcs-chip="7d" type="button"
                onClick={() => ctl.chip('7d')}>近7天</button>
        <button className={'btn ghost hg-vcs-chip' + (st.chipOn === '30d' ? ' on' : '')} data-vcs-chip="30d" type="button"
                onClick={() => ctl.chip('30d')}>近30天</button>
        <input type="date" name="hg_vcs_hdate_since" className="hg-vcs-hdate" data-vcs-hq="since" title="起始日期" />
        <span className="hg-vcs-hsep">~</span>
        <input type="date" name="hg_vcs_hdate_until" className="hg-vcs-hdate" data-vcs-hq="until" title="结束日期" />
        {st.isSvn ? null : (
          <button className={'btn ghost hg-vcs-chip' + (st.graph ? ' on' : '')} data-vcs-graph type="button"
                  title={st.graph ? '图形视图已开（--graph --all）——点击关闭' : '显示分叉 / 合并连线（--graph --all）'}
                  onClick={() => ctl.graph()}>图形</button>
        )}
        <button className="btn ghost" data-vcs-hclear type="button" style={{ display: st.clearShow ? undefined : 'none' }}>✕ 清除筛选</button>
      </div>
      <div className="hg-vcs-hbody">
        <div className="hg-vcs-hlist" data-vcs-hlist />
        {/* 详情区不放 React 子节点：内容由控制器写 innerHTML，React 不持有这里的子树 */}
        <div className="hg-vcs-hdetail" data-vcs-hdetail />
      </div>
      <div className="hg-vcs-hpager">
        <button className="btn ghost icon-btn" data-vcs-hprev type="button" title="上一页" onClick={() => ctl.prev()}>‹</button>
        {/* 页码 / 计数内容由控制器写 innerHTML：React 不持有这里的子树 */}
        <span data-vcs-hpginfo className="hg-vcs-hpginfo"></span>
        <button className="btn ghost icon-btn" data-vcs-hnext type="button" title="下一页（末页自动加载更早）" onClick={() => ctl.next()}>›</button>
        <span className="hg-vcs-hsep">每页</span>
        <select name="hg_vcs_hsize" className="hg-vcs-hsize" data-vcs-hsize value={String(st.size)}
                onChange={(e) => ctl.size(e.target.value)}>
          {[20, 50, 100].map(n => <option value={String(n)} key={n}>{n}</option>)}
        </select>
        <span style={{ flex: 1 }}></span>
        <span data-vcs-hcount className="hg-vcs-hpginfo"></span>
      </div>
      <div className="hg-modal-acts">
        <button className="btn ghost" data-vcs-hrefresh type="button" onClick={() => ctl.refresh()}>⟳ 刷新</button>
        <span style={{ flex: 1 }}></span>
        <button className="btn ghost" data-vcs-hclose type="button" onClick={() => ctl.close()}>关闭</button>
      </div>
    </div>
  );
}

/** 提交确认弹窗（遮罩 + 卡片）。 */
export function VcsCommitModal({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const listD = useHtml(st.open ? st.listHtml : '');
  const newD = useHtml(st.open && st.newHtml ? st.newHtml : '');
  if (!st.open) return null;
  return (
    <div className="hg-modal">
      <div className="hg-modal-title">{st.title}</div>
      <div className="hg-modal-body">
        <div dangerouslySetInnerHTML={listD} />
        {st.newHtml ? <div dangerouslySetInnerHTML={newD} /> : null}
        <textarea name="hg_vcs_msg" className="hg-vcs-msg" rows={3}
                  placeholder="提交说明（必填，Ctrl+Enter 提交）" spellCheck={false} defaultValue=""
                  onChange={(e) => { ctl.setMsg(e.target.value); }}
                  onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); ctl.doCommit(); } }} />
      </div>
      <div className="hg-modal-acts">
        <button className="btn" type="button" onClick={() => ctl.cancel()}>取消</button>
        <button className="btn primary" type="button" onClick={() => ctl.doCommit()}>提交</button>
      </div>
    </div>
  );
}

/** SSH 远端加速弹窗（读配置 / 新建连接表单 / 测试 / 部署公钥 / 断开）。 */
export function VcsRemoteDlg({ store, ctl }) {
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  if (!st.open) return null;
  if (st.loading) {
    return <div className="hg-vcs-rdlg-card"><div className="hg-vcs-rdlg-sub">读取配置…</div></div>;
  }
  if (st.err) {
    return <div className="hg-vcs-rdlg-card"><div className="hg-vcs-rdlg-msg err">配置读取失败：{st.err}</div></div>;
  }
  const p = st.probe || {};
  const entry = p.entry || {};
  const isNet = !!p.is_network;
  const profiles = p.profiles || [];
  const hasProf = profiles.length > 0;
  const selPid = st.profileId != null ? st.profileId : (entry.profile_id || (hasProf ? profiles[0].id : ''));
  const curProf = profiles.find(x => String(x.id) === String(selPid)) || {};
  const f = st.fields || {};
  const pick = (k, d) => (f[k] != null ? f[k] : (d != null ? d : (curProf[k] != null ? curProf[k] : '')));
  const auth = f.auth != null ? f.auth : (curProf.auth || 'password');
  const showNew = st.newConn != null ? st.newConn : !hasProf;
  const sub = isNet
    ? (p.configured
      ? <>当前工程在<b>网络盘 {p.drive || ''}</b> 上，已接入 SSH 加速——版本命令在构建机上执行，全树扫描从数十秒降到 2 秒级。</>
      : <>检测到工程位于<b>网络盘 {p.drive || ''}</b>——本地 svn 需逐个文件走网络，全树扫描通常要数十秒。<br />接入构建机后改为远端执行，一次扫描约 2 秒。</>)
    : <>当前工程在<b>本地盘 {p.drive || ''}</b> 上，本地 svn 已是毫秒级，无需 SSH 加速。<br />若该目录其实是映射盘但没被识别出来，可在此手动配置。</>;
  return (
    <div className="hg-vcs-rdlg-card">
      <div className="hg-vcs-rdlg-title">{p.configured ? 'SSH 加速（已配置）' : '启用 SSH 加速'}</div>
      <div className="hg-vcs-rdlg-sub">{sub}</div>
      <div className="hg-vcs-rdlg-row"><label>工程（本地）</label>
        <input data-rm-f="local_root" value={st.root || ''} readOnly /></div>
      {hasProf ? (
        <div className="hg-vcs-rdlg-row"><label>连接</label>
          <select data-rm-f="profile_id" value={String(selPid)} onChange={(e) => ctl.pickProfile(e.target.value)}>
            {profiles.map(x => (
              <option value={String(x.id)} key={x.id}>{(x.name || x.host) + '  ·  ' + x.user + '@' + x.host + ':' + x.port}</option>
            ))}
            <option value="__new">＋ 新建连接…</option>
          </select>
        </div>
      ) : null}
      <div className="hg-vcs-rdlg-row"><label>远端位置</label>
        <input data-rm-f="remote_root_readonly" readOnly
               value={st.remoteRoot != null ? st.remoteRoot : (entry.remote_root || '')}
               placeholder="保存时自动定位（无需填写）" /></div>
      <div data-rm-newconn style={{ display: showNew ? undefined : 'none' }}>
        <div className="hg-vcs-rdlg-row"><label>名称</label>
          <input data-rm-f="name" placeholder="构建机（可留空）" value={pick('name', '')}
                 onChange={(e) => ctl.setField('name', e.target.value)} /></div>
        <div className="hg-vcs-rdlg-row"><label>主机</label>
          <input data-rm-f="host" placeholder="192.0.2.10" value={pick('host', '')}
                 onChange={(e) => ctl.setField('host', e.target.value)} /></div>
        <div className="hg-vcs-rdlg-row"><label>端口</label>
          <input data-rm-f="port" value={pick('port', String(curProf.port || 22))}
                 onChange={(e) => ctl.setField('port', e.target.value)} /></div>
        <div className="hg-vcs-rdlg-row"><label>用户名</label>
          <input data-rm-f="user" placeholder="用户名" value={pick('user', '')}
                 onChange={(e) => ctl.setField('user', e.target.value)} /></div>
        <div className="hg-vcs-rdlg-row"><label>认证方式</label>
          <select data-rm-f="auth" value={auth} onChange={(e) => ctl.setAuth(e.target.value)}>
            <option value="password">密码登录</option>
            <option value="key">私钥文件</option>
            <option value="agent">SSH Agent</option>
          </select></div>
        <div className="hg-vcs-rdlg-row" data-rm-pwd style={{ display: auth === 'password' ? undefined : 'none' }}>
          <label>密码</label><input type="password" data-rm-f="password" placeholder="填写登录密码"
                                 value={f.password || ''} onChange={(e) => ctl.setField('password', e.target.value)} /></div>
        <div className="hg-vcs-rdlg-row" data-rm-key style={{ display: auth === 'key' ? undefined : 'none' }}>
          <label>私钥文件</label><input data-rm-f="key_path" placeholder="留空 = 自动生成 ~/.ssh/id_ed25519"
                                       value={pick('key_path', '')} onChange={(e) => ctl.setField('key_path', e.target.value)} /></div>
      </div>
      <div className={'hg-vcs-rdlg-msg ' + (st.msgKind || 'info')} data-rmr-msg style={{ display: st.msg ? undefined : 'none' }}>{st.msg || ''}</div>
      <div className="hg-vcs-rdlg-acts">
        {p.configured ? <button className="btn ghost" type="button" data-rm="del" disabled={st.busy} onClick={() => ctl.act('del')}>断开此工程</button> : null}
        {hasProf && p.configured ? <button className="btn ghost" type="button" data-rm="deploy" disabled={st.busy} onClick={() => ctl.act('deploy')}>一键部署公钥（免密）</button> : null}
        <button className="btn ghost" type="button" data-rm="test" disabled={st.busy} onClick={() => ctl.act('test')}>测试连接</button>
        <button className="btn ghost" type="button" data-rm="cancel" onClick={() => ctl.act('cancel')}>取消</button>
        <button className="btn primary" type="button" data-rm="save" disabled={st.busy} onClick={() => ctl.act('save')}>保存</button>
      </div>
    </div>
  );
}

/** 分支 / Stash / 标签对话框壳 + 确认框（同一个 React 根里的两张卡）。 */
export function VcsDialogs({ store, cfm, ctl }) {
  const d = useSyncExternalStore(store.subscribe, store.get, store.get);
  const c = useSyncExternalStore(cfm.subscribe, cfm.get, cfm.get);
  const bodyD = useHtml(d.open ? d.bodyHtml : '');
  const actsD = useHtml(d.open ? d.actsHtml : '');
  const cfmD = useHtml(c.open ? c.bodyHtml : '');
  return (
    <>
      {d.open ? (
        <div className="hg-vcs-rdlg" onClick={(e) => { if (e.target === e.currentTarget) ctl.closeDlg(); }}>
          <div className="hg-vcs-rdlg-card">
            <div className="hg-vcs-rdlg-title">{d.title}
              {d.sub ? <span className="hg-vcs-rdlg-sub2">{d.sub}</span> : null}
              <button className="btn ghost hg-vcs-rdlg-x" type="button" name="dlg_close" onClick={() => ctl.closeDlg()}>✕</button></div>
            <div className="hg-vcs-rdlg-body" dangerouslySetInnerHTML={bodyD} />
            <div className="hg-vcs-rdlg-acts" dangerouslySetInnerHTML={actsD} />
          </div>
        </div>
      ) : null}
      {c.open ? (
        <div className="hg-vcs-rdlg hg-vcs-cfm" onClick={(e) => { if (e.target === e.currentTarget) ctl.cfmDismiss(); }}>
          <div className="hg-vcs-rdlg-card">
            <div className="hg-vcs-rdlg-title">{c.title}</div>
            <div className="hg-modal-body hg-pre" dangerouslySetInnerHTML={cfmD} />
            <div className="hg-vcs-rdlg-acts">
              {(c.buttons || []).map((b, i) => (
                <button key={i} type="button" className={'btn' + (b.primary ? ' primary' : '')} data-vcs-cfm-btn={i}
                        autoFocus={!!b.primary} onClick={() => ctl.cfmPick(i)}>{b.label}</button>
              ))}
            </div>
          </div>
        </div>
      ) : null}
    </>
  );
}

// ---- 挂载入口（控制器调；全部 flushSync 同步渲染，挂完立刻能查 DOM） ----
function mkRoot(host, render) {
  const root = createRoot(host);
  flushSync(() => root.render(render));
  return root;
}
export function mountPanel(host, store, ctl) {
  const r = mkRoot(host, <VcsPanel store={store} ctl={ctl} />);
  return { root: r, unmount() { try { r.unmount(); } catch (_) {} } };
}
export function mountHist(ov, store, ctl) {
  const root = mkRoot(ov, <VcsHistOverlay store={store} ctl={ctl} />);
  return { root, unmount() { try { flushSync(() => root.unmount()); } catch (_) {} } };
}
export function mountCommit(ov, store, ctl) {
  return mkRoot(ov, <VcsCommitModal store={store} ctl={ctl} />);
}
export function mountRemote(host, store, ctl) {
  const ov = document.createElement('div');
  ov.id = 'hgVcsRemoteDlg';
  ov.className = 'hg-vcs-rdlg';
  ov.addEventListener('click', (e) => { if (e.target === ov) ctl.act('cancel'); });
  host.appendChild(ov);
  const r = mkRoot(ov, <VcsRemoteDlg store={store} ctl={ctl} />);
  return { ov, root: r, unmount() { try { r.unmount(); } catch (_) {} try { ov.remove(); } catch (_) {} } };
}
export function mountDialogs(ctl) {
  const host = document.createElement('div');
  host.id = 'vcsDlgRoots';
  document.body.appendChild(host);
  const r = mkRoot(host, <VcsDialogs store={dlgStore} cfm={cfmStore} ctl={ctl} />);
  return { host, root: r };
}
vcsApi.mountPanel = mountPanel;
vcsApi.mountHist = mountHist;
vcsApi.mountCommit = mountCommit;
vcsApi.mountRemote = mountRemote;
vcsApi.mountDialogs = mountDialogs;
