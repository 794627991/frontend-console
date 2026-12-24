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
        <div className="hg-cfg-hint">通用子代理 = 会话用 Task / Agent 派出去、没有专门定义的那一个（探查 / 搜索 / 并行小任务）。这里指定它用的模型，<b>保存后活着的会话从下条消息起生效</b>。团队里派出的成员会话不在这里配——按「任务管理 → 编队」里岗位配的方案与模型走，没配的跟负责人。</div>
        <label className="hg-cfg-label">通用子代理的模型
          <select name="hg_sa_model" data-hg-sa-model className="hg-subagent-model" value={model}
            title="用 Task / Agent 派出去的通用子代理（探查 / 搜索 / 并行任务，没有专门定义的那一个）用的模型。留空 = 这一家方案自带的子代理档位，没有就跟随主会话模型"
            onChange={(e) => setModel(e.target.value)}>
            {view.options.map((o) => <option key={o.id} value={o.id}>{o.text}</option>)}
          </select>
        </label>
        <div className="hg-subagent-note">留空 = 这一家方案自带的子代理档位，没有就跟随主会话模型。当前：<b>{view.curTxt}</b>；方案的默认模型：{view.defaultModel}</div>
        {view.invalidDefs && view.invalidDefs.length ? (
          <div className="hg-subagent-invalid" data-hg-sa-invalid>
            <div className="hg-cfg-label">定义文件里这个方案用不了其模型的子代理</div>
            {view.invalidDefs.map((d) => (
              <div key={d.type} className="hg-sa-inv-row" data-hg-sa-inv={d.type}>
                <b>{d.type}</b>
                <span className="hg-sa-inv-model">{d.label}</span>
                <button type="button" className="btn" data-hg-sa-fix={d.type}
                  onClick={() => onClose({ __fix: d.type })}>改成跟随当前模型</button>
              </div>
            ))}
            <div className="hg-subagent-note">改为跟随当前模型会把这个子代理定义文件里的 model 改成 inherit（写前备份原文件）；会话进程重开后生效。</div>
          </div>
        ) : null}
        {/* 定义里写了模型名、基座却不认这种写法、按跟随主会话派的：不算「用不了」，只说一声——
            不说的话用户看着定义里写着模型，以为子代理在用它 */}
        {view.followingDefs && view.followingDefs.length ? (
          <div className="hg-subagent-following" data-hg-sa-following>
            <div className="hg-cfg-label">定义文件里写了模型、基座却不认这个写法的子代理（实际跟随主会话）</div>
            {view.followingDefs.map((d) => (
              <div key={d.type} className="hg-sa-fol-row" data-hg-sa-fol={d.type}>
                <b>{d.type}</b>
                <span className="hg-sa-fol-model">定义里写的是 {d.model}</span>
              </div>
            ))}
            <div className="hg-subagent-note">基座只认「供应方标识/模型名」的完整写法，光一个模型名、大小写写错的别名都当没写。这一行不起作用，可以改成 inherit 或删掉。</div>
          </div>
        ) : null}
        {/* Claude 时代写的子代理定义迁进来之后改了样子（model 行换成「这一家的这个模型」）：每个定义
            原来写的什么、现在算什么、没迁成的怎么办，都在这几行里说清——不说的话用户不知道自己的
            定义现在指着哪个模型 */}
        {view.legacy && view.legacy.rows.length ? (
          <div className="hg-subagent-following" data-hg-sa-legacy>
            <div className="hg-cfg-label">从 Claude 时代迁过来的子代理定义</div>
            {view.legacy.rows.map((d) => (
              <div key={d.file} className="hg-sa-fol-row" data-hg-sa-leg={d.file}>
                <b>{d.type}</b>
                <span className="hg-sa-fol-model">{d.text}</span>
              </div>
            ))}
            <div className="hg-subagent-note">迁进来的定义在每条会话启动时校正成这条会话自己方案的同一个模型；你改过它的 model 行之后就不再跟着方案走。</div>
          </div>
        ) : null}
        {view.legacy && !view.legacy.ok ? (
          <div className="hg-subagent-note" data-hg-sa-legacy-bad>子代理定义的迁移记录读不出来（ZCode 存储目录下的 agents-migration.json 坏了）：Claude 时代的旧定义这会儿导不进来，面板也说不清它们迁没迁成。把那个文件改名挪走，下一条会话启动会重新对账——已经导进来的定义还在，只是不再跟着会话的方案校正。</div>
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
