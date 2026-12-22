// 「子代理模型」模态的内容：每个方案一份子代理模型——选通用子代理用的模型，或者换个方案看那一份。view 是视图模型
//（composer/model.js 的 subagentView）；选了什么只在本组件里，保存时经 onClose 交回 { subagent_model }，换方案交回
// { __switch: 方案名 }，取消交回 null。
import { useState } from 'react';
import { ICO16 } from '../../core/icons.js';

export function SubagentCfg({ view, onClose }) {
  const [model, setModel] = useState(view.cur);
  return (
    <div className="hg-modal hg-modal-cfg hg-subagent">
      <div className="hg-modal-title">
        <span style={{ verticalAlign: '-2.5px' }} dangerouslySetInnerHTML={{ __html: ICO16.robot }} /> 子代理模型
        {view.vendors.length ? (
          <select className="hg-subagent-vendor" data-hg-sa-vendor value={view.viewing}
            title="每个方案有自己的子代理模型——换一个方案就换一份"
            onChange={(e) => onClose({ __switch: e.target.value })}>
            {view.vendors.map((v) => <option key={v.id} value={v.id}>{v.text}</option>)}
          </select>
        ) : null}
      </div>
      <div className="hg-modal-body">
        {view.scoped ? (
          <div className="hg-subagent-note" data-hg-sa-scope>这是方案「{view.scopeName}」自己的子代理模型——用着它的会话按这里派的模型走。</div>
        ) : null}
        <div className="hg-cfg-hint">通用子代理 = 会话用 Task 派出去、定义里没写 model 的那一类（探查 / 搜索 / 并行小任务）。这里指定它用的模型，<b>保存后活着的会话从下条消息起生效</b>。团队里派出的成员会话不在这里配——按「任务管理 → 编队」里岗位配的方案与模型走，没配的跟负责人。</div>
        <label className="hg-cfg-label">通用子代理的模型
          <select name="hg_sa_model" data-hg-sa-model className="hg-subagent-model" value={model}
            title="Task 派出去的通用子代理（探查 / 搜索 / 并行任务，定义里没写 model 的那一类）用的模型。留空 = 这一家方案自带的子代理档位，没有就跟随主会话模型"
            onChange={(e) => setModel(e.target.value)}>
            {view.options.map((o) => <option key={o.id} value={o.id}>{o.text}</option>)}
          </select>
        </label>
        <div className="hg-subagent-note">留空 = 这一家方案自带的子代理档位，没有就跟随主会话模型。当前：<b>{view.curTxt}</b>；方案的默认模型：{view.defaultModel}</div>
        {view.invalidDefs && view.invalidDefs.length ? (
          <div className="hg-subagent-invalid" data-hg-sa-invalid>
            <div className="hg-cfg-label">定义文件里模型不可用的子代理</div>
            {view.invalidDefs.map((d) => (
              <div key={d.type} className="hg-sa-inv-row" data-hg-sa-inv={d.type}>
                <b>{d.type}</b>
                <span className="hg-sa-inv-model">{d.label}</span>
                <button type="button" className="btn" data-hg-sa-fix={d.type}
                  onClick={() => onClose({ __fix: d.type })}>改成跟随当前模型</button>
              </div>
            ))}
            <div className="hg-subagent-note">改为跟随当前模型会把这个子代理定义文件里的 model 改成 inherit（写前备份原文件）。</div>
          </div>
        ) : null}
      </div>
      <div className="hg-modal-acts">
        <button type="button" className="btn" onClick={() => onClose(null)}>取消</button>
        <button type="button" className="btn primary"
          onClick={() => onClose({ subagent_model: String(model || '').trim() })}>保存</button>
      </div>
    </div>
  );
}
