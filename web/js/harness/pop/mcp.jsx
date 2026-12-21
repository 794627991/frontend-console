// 「MCP」弹层：后端在不在、后端地址、两个页签（已注册工具 / 最近调用）。数据由宿主拉——弹层挂着时每 5 秒一次、卸掉就停
//（on.mcpPoll），经界面状态里的 mcpInfo 交进来；没取到之前各处写占位。开着哪个页签记在界面状态的 mcpSheet（宿主给写入口
// on.mcpSheet），每次打开回到「工具」。
import { useEffect } from 'react';
import { useUi } from '../useui.js';
import { PopTitle } from './items.js';

export function McpPop({ store, on }) {
  const info = useUi(store, 'mcpInfo');
  const sheet = useUi(store, 'mcpSheet') || 'tools';
  const tools = info ? info.tools : [];
  const calls = info ? info.calls : [];
  useEffect(() => { on.mcpPoll(true); return () => on.mcpPoll(false); }, [on]);
  const tab = (kind, label, count, attrs) => (
    <button type="button" className={'mcp-sheet-tab' + (sheet === kind ? ' active' : '')} data-mcp-sheet={kind}
      onClick={() => on.mcpSheet(kind)}>
      {label} <span className="count" {...attrs}>{count}</span>
    </button>
  );
  return (
    <>
      <PopTitle>MCP</PopTitle>
      <div className="mcp-body">
        <div className="mcp-head">
          <span className={'dot' + (info && info.on ? ' on' : '')} data-mcp-dot></span>
          <span data-mcp-text>{info ? (info.on ? 'MCP 后端运行中' : 'MCP 后端未运行') : '检测中…'}</span>
        </div>
        <div className="mcp-section"><div className="title">后端地址</div>
          <div className="mcp-mono" data-mcp-url>{info ? info.url : '—'}</div>
        </div>
        <div className="mcp-sheets">
          {tab('tools', '工具', info ? tools.length : '', { 'data-mcp-tools-n': '' })}
          {tab('calls', '最近调用', info ? calls.length : 0, { 'data-mcp-calls-n': '' })}
        </div>
        <div className={'mcp-sheet-pane' + (sheet === 'tools' ? ' active' : '')} data-mcp-pane="tools">
          <div className="mcp-tools" data-mcp-tools>
            {!info ? '—' : tools.length ? tools.map((t) => (
              <div className="mcp-tool" key={t.name}><span className="tname">{t.name}</span><span className="tdesc">{t.desc}</span></div>
            )) : <div className="mcp-empty">—</div>}
          </div>
        </div>
        <div className={'mcp-sheet-pane' + (sheet === 'calls' ? ' active' : '')} data-mcp-pane="calls">
          <div className="mcp-calls" data-mcp-calls>
            {!info ? '—' : calls.length ? calls.map((c, i) => (
              <div className={'mcp-call' + (c.ok ? ' ok' : ' fail')} key={i}>
                <span className="ctime">{c.ts}</span><span className="ctool">{c.tool}</span> <span className="cargs">{c.args}</span>
              </div>
            )) : <div className="mcp-empty">暂无调用记录（Claude Code 调用 MCP 工具后会显示）</div>}
          </div>
        </div>
      </div>
    </>
  );
}
