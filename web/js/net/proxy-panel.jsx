// 代理面板（React 渲染层）：工具栏（状态徽章 / 启停 / 模式切换）与正文（提示、统计卡、上游地址、
// 最近请求、billion-context 压缩与安装行、重试策略、用量统计）以及两个配置弹窗（挂 body）。
// 控制器与轮询在 proxy-panel-ctl.js，纯逻辑在 proxy-pure.js，用量数据仓库在 proxy-usage.js。
import { useEffect, useRef, useSyncExternalStore } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { createPortal } from 'react-dom';
import { pxApi, buildProxyTab } from './proxy-panel-ctl.js';
import { uStore, pxUsageSetRange } from './proxy-usage.js';
import { fnum, HR_CARDS, HR_NOTE } from './proxy-pure.js';

/** 用量统计段：档位按钮、汇总三卡、堆叠柱状图、色标图例、模型明细表。 */
function UsageSection() {
  const u = useSyncExternalStore(uStore.subscribe, uStore.get, uStore.get);
  const v = u.view;
  const ranges = [['hour', '当日按小时'], ['7d', '近 7 日'], ['30d', '近 30 日']];
  return (
    <div className="px-sec">
      <div className="px-sec-title">用量统计
        <span className="px-rank-ago">按模型堆叠 · 保留最近 <span data-px-u-keep>{v ? v.keep : 180}</span> 天</span>
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 8 }}>
        <div className="px-tabs" style={{ margin: 0 }}>
          {ranges.map(([k, label]) => (
            <button key={k} className={'px-tab' + (u.range === k ? ' px-tab-act' : '')}
                    data-px-u-range={k} onClick={() => pxUsageSetRange(k)}>{label}</button>
          ))}
        </div>
      </div>
      <div className="px-stats" data-px-u-total>
        {v ? v.totals.map(([k, val]) => (
          <div className="px-card" key={k}><div className="px-card-k">{k}</div><div className="px-card-v">{val}</div></div>
        )) : null}
      </div>
      <div className="px-sec" style={{ margin: '10px 0 0' }}>
        <div className="px-sec-title" data-px-u-title>{v ? v.title : 'Token 用量（输入+输出）'}</div>
        <div className="px-usage-chart" data-px-u-chart>
          {u.error
            ? <div className="px-hint">{u.error}</div>
            : v
              ? (v.hasCols
                ? v.cols.map((c, i) => (
                  <div className="px-u-col" key={i} title={c.title || undefined}>
                    {c.empty
                      ? <div className="px-u-empty"></div>
                      : c.segs.map((s, j) => <div className="px-u-seg" key={j} style={{ height: s.h + '%', background: s.bg }}></div>)}
                  </div>
                ))
                : <div className="px-hint">暂无数据——代理转发请求后这里开始累积</div>)
              : null}
        </div>
        <div className="px-usage-x" data-px-u-x style={v && v.hasCols ? undefined : { display: 'none' }}>
          {v && v.hasCols ? v.xs.map((x, i) => <div className="px-u-lb" key={i}>{x.label}</div>) : null}
        </div>
        <div className="px-legend" data-px-u-legend>
          {v
            ? (v.legend.hasData
              ? (<>
                  <span className="px-lg-item">低</span>
                  <i className="px-lg-heat" style={{ background: v.legend.gradient }}></i>
                  <span className="px-lg-item">高 · 按用量着色</span>
                </>)
              : <span className="px-hint">暂无数据</span>)
            : null}
        </div>
      </div>
      <div className="px-sec" style={{ margin: '10px 0 0' }}>
        <div className="px-sec-title">模型明细</div>
        <div data-px-u-table>
          {v ? (v.table.hasRows
            ? (
              <table className="px-u-table">
                <tbody>
                  <tr><th>模型</th><th>请求</th><th>输入</th><th>输出</th><th>合计</th></tr>
                  {v.table.rows.map((r) => (
                    <tr key={r.m}>
                      <td><i className="px-lg-dot" style={{ background: r.color }}></i>{r.m}</td>
                      <td>{r.req}</td><td>{r.inT}</td><td>{r.outT}</td><td>{r.tot}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )
            : <div className="px-hint">暂无数据</div>) : null}
        </div>
      </div>
    </div>
  );
}

/** 联网下载安装压缩引擎行：引擎在（bili 为 null）时不显示；日志变化时滚到底。 */
function BiliInstallRow({ bili, busy, onInstall }) {
  const logRef = useRef(null);
  const txt = bili ? bili.log : '';
  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [txt]);
  if (!bili) return null;
  return (
    <div id="px-bili-inst" style={{ marginTop: 6, padding: '8px 10px', border: '1px dashed var(--border)', borderRadius: 8, fontSize: 12 }}>
      <div>
        <button className="btn primary" style={{ padding: '2px 10px', fontSize: 11, marginRight: 8 }}
                disabled={!!busy} title="npm install -g billion-context（机器需 Node ≥22 + 可达外网；离线时装不上属预期）"
                onClick={onInstall}>联网下载安装压缩引擎</button>
        <span style={{ color: 'var(--muted)' }}>billion-context 未安装（压缩不可用；重试代理不受影响）</span>
      </div>
      <div id="px-bili-inst-log" ref={logRef}
           style={{ marginTop: 4, maxHeight: 90, overflow: 'auto', fontSize: 11, fontFamily: 'var(--font-mono)', whiteSpace: 'pre-wrap', color: 'var(--muted)' }}>{txt}</div>
    </div>
  );
}

/** 重试策略配置弹窗（挂 body）。字段受控，保存即热生效。 */
function RetryModal({ form, busy, ctl }) {
  const f = form || { attempts: '', seconds: '', backoff: false, cap: '' };
  return (
    <div className="modal show" id="pxRetryModal">
      <div className="box" style={{ maxWidth: 480 }}>
        <div className="head"><strong>重试策略配置</strong>
          <div className="head-actions"><button className="btn ghost icon-btn" data-rt-x onClick={() => ctl.closeModal()}>✕</button></div></div>
        <div style={{ padding: '14px 18px 4px', display: 'flex', flexDirection: 'column', gap: 10, fontSize: 13 }}>
          <label style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span style={{ width: 110, flexShrink: 0 }}>重试上限次数</span>
            <input type="number" name="px_rt_attempts" min="0" step="1" data-rt-attempts style={{ width: 90 }}
                   value={f.attempts == null ? '' : f.attempts} onChange={(e) => ctl.setRetryField('attempts', e.target.value)} />
            <span className="px-hint">0 = 无限重试（默认）</span></label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span style={{ width: 110, flexShrink: 0 }}>最大重试时长（秒）</span>
            <input type="number" name="px_rt_seconds" min="0" step="1" data-rt-seconds style={{ width: 90 }}
                   value={f.seconds == null ? '' : f.seconds} onChange={(e) => ctl.setRetryField('seconds', e.target.value)} />
            <span className="px-hint">0 = 不限时；超时即放弃并返回错误</span></label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span style={{ width: 110, flexShrink: 0 }}>阶梯退避</span>
            <input type="checkbox" name="px_rt_backoff" data-rt-backoff checked={!!f.backoff}
                   onChange={(e) => ctl.setRetryField('backoff', e.target.checked)} />
            <span className="px-hint">关 = 不逐次加长等待（固定最短间隔）</span></label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span style={{ width: 110, flexShrink: 0 }}>退避封顶（秒）</span>
            <input type="number" name="px_rt_cap" min="0.1" step="0.5" data-rt-cap style={{ width: 90 }}
                   value={f.cap == null ? '' : f.cap} onChange={(e) => ctl.setRetryField('cap', e.target.value)} />
            <span className="px-hint">单次等待上限，实际带随机抖动</span></label>
          <div className="px-hint" style={{ marginTop: 4 }}>保存即写 retry_config.json 并热更正在运行的代理，无需重启。命中上限后该请求以最后一次错误返回给客户端。</div>
        </div>
        <div style={{ display: 'flex', gap: 10, justifyContent: 'flex-end', padding: '12px 18px 16px' }}>
          <button className="btn ghost" data-rt-cancel onClick={() => ctl.closeModal()}>取消</button>
          <button className="btn primary" data-rt-save disabled={!!busy} onClick={() => ctl.saveRetry(form || f)}>保存</button>
        </div>
      </div>
    </div>
  );
}

/** billion-context 压缩配置弹窗（挂 body）：模式卡 + 说明。off 永远可选，on 需已装且代理在跑。 */
function HrModal({ form, busy, ctl }) {
  return (
    <div className="modal show" id="pxHrModal">
      <div className="box" style={{ maxWidth: 600 }}>
        <div className="head"><strong>billion-context 压缩配置</strong>
          <div className="head-actions"><button className="btn ghost icon-btn" data-hr-x onClick={() => ctl.closeModal()}>✕</button></div></div>
        <div style={{ padding: '14px 18px 4px' }}>
          <div data-hr-warn>
            {form.hasHr ? null
              : <div style={{ color: 'var(--neon-orange)', fontSize: 12, marginBottom: 8 }}> 未检测到 billion-context（需 Node ≥22 + npm install -g billion-context），压缩不可用；重启工具可再试</div>}
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {HR_CARDS.map(([k, t, sub, d]) => {
              const dis = (form.cards || []).some((c) => c.k === k && c.dis);
              return (
                <label className={'px-hr-card' + (dis ? ' px-dis' : '')} data-hr-card={k} key={k}>
                  <input type="radio" name="pxhrmode" value={k} checked={form.mode === k} disabled={!!dis}
                         onChange={() => ctl.pickHr(k)} />
                  <span className="px-hr-card-t">{t}</span>
                  <span className="px-hr-card-sub">{sub}</span>
                  <span className="px-hr-card-d">{d}</span>
                </label>
              );
            })}
          </div>
          <div className="px-hint" style={{ margin: '10px 0 0' }}>{HR_NOTE}</div>
        </div>
        <div style={{ display: 'flex', gap: 10, justifyContent: 'flex-end', padding: '12px 18px 16px' }}>
          <button className="btn ghost" data-hr-cancel onClick={() => ctl.closeModal()}>取消</button>
          <button className="btn primary" data-hr-apply disabled={!!busy} onClick={() => ctl.applyHr(form.mode)}>应用</button>
        </div>
      </div>
    </div>
  );
}

/** 代理面板主体：按每连接仓库快照画工具栏与正文；事件交回控制器。 */
export function ProxyPane({ conn }) {
  const store = conn._pxStore;
  const st = useSyncExternalStore(store.subscribe, store.get, store.get);
  const ctl = conn._pxCtl;
  const rv = st.routes;
  return (
    <>
      <div className="editor">
        <div className="log-viewer-toolbar">
          <span className={st.badgeCls} data-px-status-badge>{st.status}</span>
          {/* 顶部只显示状态，不放地址（用户令）：各方案的上游地址在正文「上游地址」一块 */}
          <span style={{ flex: 1 }}></span>
          <button className="lv-btn" data-px-toggle disabled={!!st.busy} onClick={() => ctl.toggle()}>{st.running ? '■ 停止代理' : '▶ 启动代理'}</button>
          <button className="lv-btn" data-px-mode="proxy" title="终端里的 claude 经重试代理转发到上游（界面显示的始终是上游地址）" onClick={() => ctl.setMode('proxy')}>切换为代理模式</button>
          <button className="lv-btn" data-px-mode="direct" title="终端里的 claude 不经重试代理，直连上游" onClick={() => ctl.setMode('direct')}>切换为直连模式</button>
        </div>
        <div className="px-body" data-px-page="main">
          <div className="px-msg" data-px-msg data-keep={st.msgKeep ? '1' : undefined}
               data-keep-until={st.msgKeep ? String(st.msgKeepUntil) : undefined}
               style={{ color: st.msg.bad ? 'var(--danger,#ff5468)' : 'var(--muted)', display: st.msg.text ? '' : 'none' }}>{st.msg.text}</div>

          {/* 统计卡行：请求/成功率/重试/失败 + tokens */}
          <div className="px-stats" data-px-stats>
            {st.stats === null
              ? <div className="px-hint" style={{ gridColumn: '1/-1', padding: '10px 0' }}>代理未运行，无统计数据</div>
              : st.stats.map(([k, v]) => <div className="px-card" key={k}><div className="px-card-k">{k}</div><div className="px-card-v">{v}</div></div>)}
          </div>

          {/* 上游地址（多方案并存）：一家一行——名称、这一家的真实地址、本次运行走了多少请求。
              面板里显示上游地址的只有这里，永远是各家的真实上游；重试代理的入口不是上游，不上界面
              （用户令）。没有方案表时显示状态接口给的那一个上游；地址都读不到才整段不显示 */}
          <div className="px-sec" data-px-routes-sec hidden={!rv || rv.secHidden}>
            <div className="px-sec-title"><span data-px-routes-title>{rv ? rv.title : '上游地址'}</span>
              <span className="px-rank-ago" data-px-routes-state style={{ marginLeft: 8 }} title={rv ? rv.state.title : ''}>{rv ? rv.state.text : ''}</span>
            </div>
            <div className="px-hint" data-px-routes>
              {rv && !rv.secHidden
                ? (<>
                    <table className="px-up-table">
                      <tbody>
                        {rv.rows.map((r, i) => (
                          <tr key={i}>
                            {rv.named ? <td className="px-up-name">{r.name}{r.active ? <i>默认</i> : null}</td> : null}
                            <td className="px-up-url">{r.url || '地址读不到'}</td>
                            {rv.counted ? <td className="px-up-n">{r.n === null ? '' : fnum(r.n) + ' 次'}</td> : null}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <div className="px-hint px-up-note">{rv.note}</div>
                  </>)
                : null}
            </div>
          </div>

          {/* 最近请求历史表（后端 snapshot req_history，增量插行） */}
          <div className="px-sec">
            <div className="px-sec-title">最近请求</div>
            <div className="px-hist" data-px-hist>
              {st.hist.length
                ? st.hist.map((r, i) => (
                  <div className={'px-hrow' + (r.bad ? ' px-hrow-bad' : '')} title={r.brief} key={i}>
                    <span className="px-h-t">{r.t}</span><span className="px-h-m">{r.model}</span>
                    <span className="px-h-b">{r.brief}</span>
                    <span className="px-h-i">{r.inTxt}</span><span className="px-h-o">{r.outTxt}</span>
                    <span className="px-h-e">{r.elapsedTxt}</span>
                  </div>
                ))
                : <div className="px-hint">{st.histSnap === -1 ? '代理未运行' : (st.histSnap ? '暂无请求' : '代理启动后这里显示每个请求的模型/tokens/耗时（429 重试过的标红）')}</div>}
            </div>
          </div>

          {/* billion-context 压缩：一个配置按钮 + 状态条（内联 radio 易误点——改原版弹窗式） */}
          <div className="px-sec">
            <div className="px-sec-title">billion-context 压缩</div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 8 }}>
              <button className="lv-btn" data-px-hr-cfg style={{ minWidth: 170 }} title={st.hrCfg.title} onClick={() => ctl.openHr()}>{st.hrCfg.text}</button>
              <span className="px-hr-stats" data-px-hr-stats style={{ fontFamily: 'var(--font-mono)', fontSize: 12, color: st.hrStats.color }}>{st.hrStats.text}</span>
              <BiliInstallRow bili={st.bili} busy={st.biliBusy} onInstall={() => ctl.installBili()} />
            </div>
            <div className="px-hint">点「压缩模式」选择策略并立即生效：停旧实例 → 拉起 billion-context → 就绪自动切 base_url（期间走重试代理不断会话）。失败自动回退关闭压缩。模型驱动分层压缩（可逆，decompress 可恢复原文）；签名 thinking 块逐字节透传不可压缩，收益主要来自子代理与工具输出。需 Node ≥22 + npm install -g billion-context。压缩引擎 github.com/ranxianglei/billion-context（MIT，按条款署名）。</div>
          </div>

          {/* 重试策略：一个配置按钮 + 只读说明，编辑进弹窗（与压缩配置同款防误点） */}
          <div className="px-sec">
            <div className="px-sec-title">重试策略</div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 8 }}>
              <button className="lv-btn" data-px-retry-cfg style={{ minWidth: 170 }} title={st.retryCfg.title} onClick={() => ctl.openRetry()}>{st.retryCfg.text}</button>
            </div>
            <div className="px-hint">429/5xx/网络异常自动重试（阶梯退避 1s→封顶，带抖动）。点「重试配置」编辑上限次数/最大时长/退避开关/退避封顶，保存即热生效——正在运行的代理立即应用，无需重启。默认无限重试（0=无限）。</div>
          </div>

          {/* 用量统计（原独立子 tab，现与概览同页——转发数据是一体的） */}
          <UsageSection />
        </div>
      </div>
      {st.modal === 'retry' ? createPortal(<RetryModal form={st.retryForm} busy={st.retryBusy} ctl={ctl} />, document.body) : null}
      {st.modal === 'hr' && st.hrForm ? createPortal(<HrModal form={st.hrForm} busy={st.hrBusy} ctl={ctl} />, document.body) : null}
    </>
  );
}

/** 把面板挂到 wrap 上（同步提交：建 tab 后立刻要查 DOM、绑事件）。返回 React 根。 */
export function mountProxyPane(conn) {
  const root = createRoot(conn.wrap);
  flushSync(() => root.render(<ProxyPane conn={conn} />));
  return root;
}
pxApi.mountPane = mountProxyPane;

export { buildProxyTab, RetryModal, HrModal };
