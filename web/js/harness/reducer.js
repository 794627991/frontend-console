// harness reducer.js：前端事件投影——实时流与回放共用，对照 ZCode event-reducer
  // ==================== 前端投影（进程面板读它）====================
  // 纪律与后端 src/eventlog/reducer.py 同款：_HG.proj 只由事件信封归约得到；入口只有
  // store.js 的 _hgDispatch——消息流里的每一行（实时的与回放的）先变成转写行
  //（hist.js 的 renderHistLine），识图回传的实时代播（v4bridge.js）直接派发。本文件
  // 不碰 DOM 状态机（这里只管状态 + 触发 renderSideStatus）。
import { esc } from '../core/util.js';
import { _hgFlow, _hgScrollBottom } from './state.js';
import { _HG } from './base.js';
import { _hgQueueKey, renderQueue } from './sessions.js';
  function _hgEmptyTools() {
    return { calls: 0, reads: 0, searches: 0, edits: 0, bash: 0, agents: 0 };
  }
  function _hgProjInit(sid) {
    // 进程面板（panel.js）读 status / turnTools / lastTurnTools 画「本回合活动计数行」。
    // 现在没有任何事件会把它们改成别的值，计数行因此不画；字段留着是因为有人读
    return { sid: sid || _HG.sid || '', status: 'idle',
             turnTools: _hgEmptyTools(), lastTurnTools: null };
  }
  function _hgReduce(p, it, fx) {
    // 分派走 handlers map（对位 event-reducer.ts 的 this.handlers[event.type]）。
    // 与 ZCode 的环境适配两处：
    // · ZCode immutable spread（{...p} 每 handler）——本工程大状态 mutate
    // · ZCode reducer 零副作用——本工程副作用走 fx 出参描述（_hgRunFx 执行）
    const t = it.type || it.kind || it.t;
    const h = _HG_REDUCERS[t];
    if (h) h(p, it, fx);
  }
  const _HG_REDUCERS = {
    turn_interrupted(p, it, fx) {
      _hgEntryPush(p, { t: 'turn_interrupted', text: it.text,
                         hist: !!it.hist }, fx);
      fx.push({ op: 'render_side' });
    },
    turn_exit(p, it, fx) {
      _hgEntryPush(p, { t: 'turn_exit', text: it.text, hist: !!it.hist }, fx);
    },
    renew(p, it, fx) {
      _hgEntryPush(p, { t: 'renew', text: it.text }, fx);
    },
    audit(p, it, fx) {
      _hgEntryPush(p, { t: 'audit', text: it.text }, fx);
    },
    raw(p, it, fx) {
      _hgEntryPush(p, { t: 'raw', text: it.text }, fx);
    },
    // Agent Teams：负责人会话流里的两行——用户 @ 成员的那一行、成员答复的回显。
    // 信封字段在顶层（team_direct）或在 it 里（hist 回放）都读得到：同一个形状
    team_direct(p, it, fx) {
      _hgEntryPush(p, { t: 'team_direct', text: it.text || '', to: it.to || [],
                         results: it.results || [], nImages: it.nImages || 0,
                         files: it.files || [] }, fx);
    },
    team_reply(p, it, fx) {
      _hgEntryPush(p, { t: 'team_reply', text: it.text || '', member: it.member || '',
                         msid: it.msid || '' }, fx);
    },
    sysnote(p, it, fx) {
      _hgEntryPush(p, { t: 'sysnote', kind: it.kind || '', text: it.text }, fx);
    },
    assistant_text(p, it, fx) {
      _hgEntryPush(p, { t: 'assistant_text', text: it.text || '',
                         model: it.model || '', live: !!it.live }, fx);
    },
    assistant_thinking(p, it, fx) {
      _hgEntryPush(p, { t: 'assistant_thinking', text: it.text || '',
                         hi: it.hi, ts: it.ts || 0, prevTs: it.prevTs || 0,
                         live: !!it.live }, fx);
    },
    user_message(p, it, fx) {
      // user 气泡（组管线边界由 renderUser 内部承担）
      _hgEntryPush(p, { t: 'user_message', text: it.text || '',
                         images: it.images || [], files: it.files || [],
                         ts: it.ts || 0, live: !!it.live }, fx);
    },
    peer_return(p, it, fx) {
      // 跨会话回传（识图结论/协作回传）——由 store.js 的渲染 case 消费；ZCode 无
      // 转交对位（识图转交为本产品特有形态）
      _hgEntryPush(p, { t: 'peer_return', name: it.name || '', text: it.text || '',
                         to: it.to, tid: it.tid,
                         hist: !!it.hist, live: !!it.live }, fx);
    },
  };
  function _hgEntryPush(p, entry, fx) {
    // entries=行级读模型（ZCode entries 对位）。渲染由 store.js 的副作用执行器
    // 消费（render_entries → _hgRenderEntries）
    p.entries = p.entries || [];
    entry.i = p.entries.length;
    p.entries.push(entry);
    fx.push({ op: 'render_entries' });
  }
  async function _hgQueueSeed(sid) {
    // 切会话：拉服务端账本初始化本地队列（durable 队列的真源在后端，
    // 本地数组只是渲染缓存——事件驱动保持同步）
    if (!sid) { renderQueue(); return; }
    try {
      const j = await (await fetch('/api/harness/queue?sid=' + encodeURIComponent(sid))).json();
      if (!j || !j.ok || _HG.sid !== sid) return;
      const key = _hgQueueKey();
      _HG.queues[key] = (j.queue || []).map(e =>
        ({ id: e.id, text: e.text || '', images: e.images || [], files: e.files || [] }));
      renderQueue();
    } catch(_) {}
  }

  // ==================== 流底 spinner（ZCode 式运行指示行）====================
  function _hgSpinShow(b) {
    let el = _hgFlow.querySelector(':scope > .hg-spin-row');
    if (b) {
      if (!el) {
        el = document.createElement('div');
        el.className = 'hg-spin-row';
        el.innerHTML = '<span class="hg-spin"></span><span>正在执行…</span>';
        _hgFlow.appendChild(el);
      }
      _hgScrollBottom();
    } else if (el) el.remove();
  }

  // ==================== 工具行徽标（文件类型块 + diff 增删计数）====================
  function _hgFileExt(p) {
    const m = String(p || '').match(/\.([a-zA-Z0-9_]+)$/);
    return m ? m[1].slice(0, 4).toLowerCase() : '';
  }
  const _HG_EXT_CLS = { js: 'ext-js', ts: 'ext-ts', jsx: 'ext-js', tsx: 'ext-ts',
    py: 'ext-py', md: 'ext-md', json: 'ext-json', css: 'ext-css', html: 'ext-html',
    yml: 'ext-yml', yaml: 'ext-yml', c: 'ext-c', h: 'ext-c', cpp: 'ext-c',
    sh: 'ext-sh', bat: 'ext-sh', go: 'ext-go', rs: 'ext-rs', java: 'ext-java' };
  function _hgPlusMinus(a, b) {
    // 前后缀等值裁剪后的行数差（O(n) 逼近，行级 LCS 留给抽屉全文 diff）
    const ol = String(a || '').split('\n'), nl = String(b || '').split('\n');
    let i = 0;
    while (i < ol.length && i < nl.length && ol[i] === nl[i]) i++;
    let j = 0;
    while (j < ol.length - i && j < nl.length - i
           && ol[ol.length - 1 - j] === nl[nl.length - 1 - j]) j++;
    return { add: nl.length - i - j, del: ol.length - i - j };
  }
  function _hgDiffStat(name, input) {
    if (!input) return null;
    if (name === 'Edit' && typeof input.old_string === 'string'
        && typeof input.new_string === 'string')
      return _hgPlusMinus(input.old_string, input.new_string);
    if (name === 'MultiEdit' && Array.isArray(input.edits)) {
      let add = 0;
      let rmv = 0;
      for (const e of input.edits) {
        if (!e) continue;
        const r = _hgPlusMinus(e.old_string, e.new_string);
        add += r.add;
        rmv += r.del;
      }
      return { add, del: rmv };
    }
    if (name === 'Write' && typeof input.content === 'string')
      return { add: input.content.split('\n').length, del: 0 };
    return null;
  }
  function _hgToolBadges(name, input) {
    // ZCode 式行内徽标：文件类型色块（Edit/Write/Read 族）+ `+N -N` 增删
    const out = [];
    const fp = input && String(input.file_path || input.path || input.notebook_path || '');
    if (fp) {
      const ext = _hgFileExt(fp);
      out.push('<span class="hg-file-badge ' + (_HG_EXT_CLS[ext] || '') + '" title="'
        + esc(fp) + '">' + esc(ext || 'TXT') + '</span>');
    }
    const ds = _hgDiffStat(name, input);
    if (ds && (ds.add || ds.del))
      out.push('<span class="hg-diffstat"><i class="add">+' + ds.add
        + '</i> <i class="del">-' + ds.del + '</i></span>');
    return out.join('');
  }

export { _hgProjInit, _hgQueueSeed, _hgReduce, _hgSpinShow, _hgToolBadges };
