// 子代理设置（管理页）的内容：内置子代理（general-purpose / Explore，标「内置」——不可删，可改模型与思考档位，
// 用户拍板「内置标「内置」不可删可改模型+思考等级」）+ 自定义定义（可删、可启停、可编辑，用户拍板
// 「自定义可删可启停」「自定义的也能修改」）+ 新增/编辑表单。页面上只有内置与自定义两类，没有「通用子代理」
// 这一栏（用户拍板「没有所谓的通用子代理，只有内置和自定义」）。
// 数据与动作归宿主（agentdefs.js 的 openAgentDefs）：清单与模型表是它取的（view.defs / view.models），动作经
// on.post 发后端、回来重新拉清单。后端来的文字一律当文本节点画；图标用图标库的 SVG 串。
import { useState } from 'react';
import { ICO16 } from '../../core/icons.js';
import { THINKS, agentThinkOptions, modelHasLevel } from '../composer/model.js';
import { _hgModelName } from '../base.js';

const COLOR_OPTS = ['', 'red', 'blue', 'green', 'yellow', 'purple', 'orange', 'pink', 'cyan'];
const COLOR_ZH = { red: '红', blue: '蓝', green: '绿', yellow: '黄', purple: '紫', orange: '橙', pink: '粉', cyan: '青' };
const SCOPE_ZH = { user: '全局', project: '项目' };
const EMPTY_FORM = { scope: 'user', name: '', color: '', model: '', thought: '', desc: '', tools: '', prompt: '', inject: false };

function errText(e) { return String((e && e.message) || e || '操作失败'); }

/** 模型显示：手设的写「模型名（档位）」，没手设写「跟随会话」。模型名经 _hgModelName 还原成模型名本身
 *  （定义文件里写的是内部记号 fc-<方案标签>/模型名，界面不露内部标识）。 */
function modelText(sel) {
  if (!sel.model) return '跟随会话';
  return _hgModelName(sel.model) + (sel.thought ? '（' + (THINKS[sel.thought] || sel.thought) + '）' : '');
}

function WarnBox({ text }) {
  return text ? <div className="hg-adf-warn" data-hg-adf-warn>{text}</div> : null;
}

/** 内置子代理的一行：名字 + 「内置」徽标 + 当前模型/档位；「设置」展开行内编辑（模型下拉 + 档位下拉，
 *  底下一行说明 + 取消 / 保存）。 */
function BuiltinRow({ b, on, models }) {
  const [edit, setEdit] = useState(false);
  const [model, setModel] = useState('');
  const [thought, setThought] = useState('');
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    // 模型清空 = 回到跟随会话：档位不许跟着旧值一起提交（后端会拒），由后端把覆盖清掉并写跟随标记。
    // 档位是这个模型没有的（存量脏值，下拉里标了「此模型没有这一档」）也不带着存——存下去的不起作用
    const r = await on.post('set_builtin', { name: b.name, model,
      thought: model && modelHasLevel(model, models, thought) ? (thought || '') : '' });
    setBusy(false);
    if (r && r.ok) { setEdit(false); on.reload(); } else on.fail(r && r.err);
  };
  // 换模型时档位只在新的这家也有这一档时才留着：留着的话存下去的就是一个它没有的档位名
  const pickModel = (m) => {
    setModel(m);
    if (!modelHasLevel(m, models, thought)) setThought('');
  };
  return (
    <div className="hg-adf-card" data-hg-adf-builtin={b.name}>
      <div className="hg-adf-row builtin">
        <span className="hg-adf-badge" title="基座自带的子代理，不能删">内置</span>
        <span className="hg-adf-name">{b.name}</span>
        <span className="hg-adf-mmodel" data-hg-adf-bmodel={b.name}>{modelText(b)}</span>
        <button type="button" className="btn btn-sm" data-hg-adf-bedit={b.name}
          onClick={() => {
            // 清单里的 model 是裸模型名、provider 单独带（下拉的值是「供应方标识/模型名」完整写法）——
            // 回填要拼回去，不然下拉匹配不上、原样保存会被后端拒
            setModel(b.model ? (b.provider ? b.provider + '/' + b.model : b.model) : '');
            setThought(b.thought || '');
            setEdit(!edit);
          }}>{edit ? '收起' : '设置'}</button>
      </div>
      {edit ? (
        <div className="hg-adf-bedit" data-hg-adf-beditbox={b.name}>
          <div className="hg-adf-frow">
            <label className="hg-adf-fld grow">模型
              <select value={model} data-hg-adf-bmodel-sel={b.name} onChange={(e) => pickModel(e.target.value)}>
                <option value="">跟随会话</option>
                {on.options().map((o) => <option key={o.value} value={o.value}>{o.text}</option>)}
              </select>
            </label>
            <label className="hg-adf-fld">思考档位
              <select value={thought} data-hg-adf-bthink-sel={b.name} disabled={!model}
                onChange={(e) => setThought(e.target.value)}
                title={!model ? '跟随会话时档位跟会话走' : '不选就是这一家模型的默认档'}>
                {agentThinkOptions(model, models, thought).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
              </select>
            </label>
          </div>
          <div className="hg-adf-bfoot">
            <span className="hg-adf-note">写盘即生效；活着的会话要到下一条消息（换进程）才读。</span>
            <div className="hg-adf-bacts">
              <button type="button" className="btn btn-sm" onClick={() => setEdit(false)}>取消</button>
              <button type="button" className="btn btn-sm primary" disabled={busy} onClick={save}>保存</button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/** 自定义定义的一行：色点、名字、作用域徽标、描述、模型写法（基座不认的写法给警示）、
 *  编辑 / 启停（仅全局）/ 删除（两段确认）。 */
function CustomRow({ d, onEdit }) {
  const [confirming, setConfirming] = useState(false);
  // 入参是摊平的一层（post / fail / reload / edit 都直接在 onEdit 上），与上面 AgentDefs 交下来的同一个形态——
  // 别再从它身上取 .on：取不到，启停与「确认删除」按下的那一下就抛，请求根本发不出去
  const { post, fail, reload } = onEdit;
  const toggle = async () => {
    // 发的是「点了之后的状态」：已启用的行点一下是停用，已停用的点一下是启用
    const r = await post('set_state', { name: d.name, enabled: !!d.disabled });
    if (r && r.ok) reload(); else fail(r && r.err);
  };
  const del = async () => {
    if (!confirming) { setConfirming(true); return; }
    // 按文件名删（清单行上的 file）：frontmatter 的 name 与文件名不同、或同名两份 .md/.markdown 并存时，
    // 按名字删会找不到或删错；名字带上给后端清停用登记用
    const r = await post('delete', { name: d.name, file: d.file, scope: d.scope });
    if (r && r.ok) reload(); else fail(r && r.err);
  };
  return (
    <div className={'hg-adf-card' + (d.disabled ? ' off' : '')} data-hg-adf-custom={d.name}>
      <div className="hg-adf-row custom">
        <span className="hg-adf-dot" style={{ background: d.color || '#8a8f98' }} aria-hidden="true" />
        <div className="hg-adf-cmain">
          <div className="hg-adf-l1">
            <span className="hg-adf-name" title={d.desc}>{d.name}</span>
            <span className="hg-adf-badge scope">{SCOPE_ZH[d.scope] || d.scope}</span>
            {d.model_void && d.model ? (
              <span className="hg-adf-mmodel warn" title={'定义里写的是 ' + _hgModelName(d.model) + '，基座不认这个写法，实际跟随主会话'}>模型写法基座不认</span>
            ) : (
              <span className="hg-adf-mmodel">{modelText(d)}</span>
            )}
          </div>
          <div className="hg-adf-desc" title={d.desc}>{d.desc}</div>
        </div>
        <div className="hg-adf-cacts">
          <button type="button" className="btn btn-sm" data-hg-adf-edit={d.name}
            title="修改这个子代理定义" onClick={() => onEdit.edit(d)}>修改</button>
          {d.scope === 'user' ? (
            <button type="button" className={'btn btn-sm' + (d.disabled ? '' : ' on')} data-hg-adf-toggle={d.name}
              title={d.disabled ? '已停用（基座派任务时跳过它）；点这里启用' : '已启用；点这里停用'}
              onClick={toggle}>{d.disabled ? '已停用' : '已启用'}</button>
          ) : (
            <span className="hg-adf-note">项目级</span>
          )}
          <button type="button" className={'btn btn-sm' + (confirming ? ' danger' : '')} data-hg-adf-del={d.name}
            title="删除这个定义文件（不可恢复）" onClick={del} onMouseLeave={() => setConfirming(false)}>
            {confirming ? '确认删除？' : '删除'}
          </button>
        </div>
      </div>
    </div>
  );
}

/** 新增 / 编辑共用表单：作用域 / 名称 / 颜色 / 模型 / 思考档位 / 描述 / 可用工具 / 注入 AGENTS.md / 系统提示词。 */
function DefForm({ sid, on, editing, models }) {
  const [f, setF] = useState(() => {
    if (!editing) return EMPTY_FORM;
    const d = editing;
    return {
      scope: d.scope || 'user', name: d.name || '', color: d.color || '',
      // 定义里的模型写法基座不认（model_void，实际就是跟随会话）：表单里按「不指定」显示——
      // 照原写法回填的话下拉匹配不上，受控值是空的、原样保存还会被后端拒
      model: d.model_void ? '' : (d.model || ''), thought: d.model_void ? '' : (d.thought || ''),
      desc: d.desc || '',
      tools: (d.tools || []).join(', '), prompt: d.prompt || '', inject: !!d.inject,
    };
  });
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: k === 'inject' ? e.target.checked : e.target.value });
  // 换模型时档位只在新的这家也有这一档时才留着：留着的话存下去的就是一个它没有的档位名
  const pickModel = (e) => {
    const model = e.target.value;
    setF({ ...f, model, thought: modelHasLevel(model, models, f.thought) ? f.thought : '' });
  };
  const canProject = !!sid;
  const submit = async () => {
    setBusy(true);
    // 档位是这个模型没有的（存量脏值，下拉里标了「此模型没有这一档」）不带着存——存下去的不起作用
    const thought = f.model && modelHasLevel(f.model, models, f.thought) ? f.thought : '';
    const fields = { scope: f.scope, file: editing && editing.file, name: f.name, desc: f.desc, color: f.color,
      model: f.model, thought, tools: f.tools, prompt: f.prompt, inject: f.inject };
    const r = editing
      ? await on.post('update', fields)
      : await on.post('create', { ...fields, sid });
    setBusy(false);
    if (r && r.ok) { on.created(); } else on.fail(r && r.err);
  };
  return (
    <div className="hg-adf-form" data-hg-adf-form>
      {/* 定义里的模型写法基座不认：说清现在是什么、保存后变成什么（不说的话用户只看到下拉是空的） */}
      {editing && editing.model_void ? (
        <span className="hg-adf-note" data-hg-adf-voidnote>定义里的模型写法基座不认（{_hgModelName(editing.model)}），保存后改为跟随会话模型。</span>
      ) : null}
      <div className="hg-adf-frow">
        <label className="hg-adf-fld">作用域
          <select value={f.scope} data-hg-adf-scope disabled={!!editing} onChange={set('scope')}>
            <option value="user">全局（所有会话可用）</option>
            <option value="project" disabled={!canProject}
              title={canProject ? '写在当前会话工作目录的 .zcode/agents 下' : '要有会话才知道写到哪（工作目录）'}>本项目（跟着会话工作目录）</option>
          </select>
        </label>
        <label className="hg-adf-fld grow">名称
          <input type="text" value={f.name} data-hg-adf-name maxLength={64} placeholder="如 code-reviewer"
            disabled={!!editing} onChange={set('name')} />
        </label>
        <label className="hg-adf-fld">颜色
          <select value={f.color} data-hg-adf-color onChange={set('color')}>
            {COLOR_OPTS.map((c) => <option key={c} value={c}>{c ? (COLOR_ZH[c] + '（' + c + '）') : '默认'}</option>)}
          </select>
        </label>
      </div>
      <div className="hg-adf-frow">
        <label className="hg-adf-fld grow">模型
          <select value={f.model} data-hg-adf-model onChange={pickModel}>
            <option value="">不指定（跟随会话模型）</option>
            {on.options().map((o) => <option key={o.value} value={o.value}>{o.text}</option>)}
          </select>
        </label>
        <label className="hg-adf-fld">思考档位
          <select value={f.thought} data-hg-adf-think onChange={set('thought')} disabled={!f.model}>
            {agentThinkOptions(f.model, models, f.thought).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
          </select>
        </label>
      </div>
      <label className="hg-adf-fld wide">描述
        <input type="text" value={f.desc} data-hg-adf-desc maxLength={200}
          placeholder="什么时候用这个子代理（必填，会话的 AI 按它挑人）" onChange={set('desc')} />
      </label>
      <label className="hg-adf-fld wide">可用工具
        <input type="text" value={f.tools} data-hg-adf-tools placeholder="逗号分隔，如 Read, Grep, Glob；留空 = 全部工具"
          onChange={set('tools')} />
      </label>
      <label className="hg-adf-fld wide check">
        <input type="checkbox" checked={f.inject} data-hg-adf-inject onChange={set('inject')} />
        注入 AGENTS.md（把项目根 AGENTS.md 的内容喂给这个子代理）
      </label>
      <label className="hg-adf-fld wide">系统提示词
        <textarea value={f.prompt} data-hg-adf-prompt rows={6}
          placeholder="这个子代理的做事方式与边界（正文；留空 = 只按描述干活）" onChange={set('prompt')} />
      </label>
      <div className="hg-adf-acts">
        <button type="button" className="btn" onClick={() => on.created()}>取消</button>
        <button type="button" className="btn primary" data-hg-adf-submit disabled={busy} onClick={submit}>
          {editing ? '保存修改' : '确认新增'}
        </button>
      </div>
    </div>
  );
}

/** 管理页主体：内置 / 自定义清单 + 新增 / 编辑表单。
 *  view.mode = 'list' | 'create'；view.edit 是正在编辑的自定义项（null = 不在编辑）；view.models 是模型表
 *  （档位下拉按它画）。清单在组件里存着：动作成功后经 on.refetch 重新拉一份整个换掉。 */
export function AgentDefs({ view, on, onClose }) {
  const [mode, setMode] = useState(view.mode || 'list');
  const [editing, setEditing] = useState(view.edit || null);
  const [err, setErr] = useState('');
  const [defs, setDefs] = useState(view.defs || {});
  const models = view.models || null;
  const reload = async () => {
    const j = await on.refetch();
    if (j && j.ok) setDefs(j);
    else setErr(errText(j && (j.err || j.warn)));
  };
  // 交给自己这一行（CustomRow）的动作包，摊平的一层：post 发动作、失败落错、成功重拉
  const editOn = {
    post: on.post, fail: setErr, reload,
    edit: (d) => { setErr(''); setEditing(d); setMode('create'); },
  };
  const formOn = {
    options: () => defs.model_options || [],
    post: on.post,
    fail: setErr,
    created: () => { setMode('list'); setEditing(null); reload(); },
  };
  return (
    <div className="hg-modal hg-modal-cfg hg-adf" data-hg-adf>
      <div className="hg-modal-title">
        <span style={{ verticalAlign: '-2.5px' }} dangerouslySetInnerHTML={{ __html: ICO16.users }} />
        {mode === 'create' ? (editing ? '修改子代理 · ' + editing.name : '新增子代理') : '子代理设置'}
      </div>
      <div className="hg-modal-body">
        <WarnBox text={defs.warn} />
        <WarnBox text={err} />
        {mode === 'create' ? (
          <DefForm sid={view.sid} on={formOn} editing={editing} models={models} />
        ) : (
          <div className="hg-adf-list" data-hg-adf-list>
            <div className="hg-adf-sec">
              <div className="hg-adf-sec-head">
                <span>内置子代理</span>
                <button type="button" className="btn btn-sm primary" data-hg-adf-add
                  onClick={() => { setErr(''); setEditing(null); setMode('create'); }}>
                  <span dangerouslySetInnerHTML={{ __html: ICO16.plus }} /> 新增子代理
                </button>
              </div>
              {(defs.builtin || []).map((b) => <BuiltinRow key={b.name} b={b} models={models} on={{
                options: () => defs.model_options || [],
                post: on.post, fail: setErr, reload,
              }} />)}
            </div>
            <div className="hg-adf-sec">
              <div className="hg-adf-sec-head"><span>自定义子代理</span><span className="hg-adf-count">{(defs.custom || []).length} 个</span></div>
              {(defs.custom || []).length
                ? (defs.custom || []).map((d) => <CustomRow key={d.scope + ':' + (d.file || d.name)} d={d} onEdit={editOn} />)
                : <div className="hg-adf-empty">还没有自定义子代理——点右上角「新增子代理」建一个</div>}
            </div>
            <div className="hg-adf-note foot">定义文件与状态改动都是会话建运行时（新会话，或活着的会话下一条消息换进程）时才读；改完对活着的会话不立刻生效。</div>
          </div>
        )}
      </div>
      <div className="hg-modal-acts">
        {mode === 'create'
          ? null
          : <button type="button" className="btn" onClick={() => { if (typeof onClose === 'function') onClose(null); }}>关闭</button>}
      </div>
    </div>
  );
}

export { errText };
