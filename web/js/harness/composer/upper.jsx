// 输入卡上部交给 React 画的三块：头（项目目录 chip、成员说明）、附件条、引用条。值取自界面状态仓库（base.js 的
// _UI）；点了之后做什么由宿主经 on 交进来（弹层怎么开、附件怎么移除、引用怎么取消、大图怎么看）。各挂在模板留的
// 槽里（样式里 display: contents），自己不占盒子。
//
// 项目 chip 与成员说明里的图标是图标库给的 SVG 串，原样放进去（同 foot.jsx）；项目目录名拼进 HTML 之前过转义，成员说明的
// 文字按文本节点画。
// 探针、样式、单测找节点用的 data-hg-* 与类名不随画法变。
import { ICO16 } from '../../core/icons.js';
import { useUi } from '../useui.js';
import { attUrl, escText, projText, quoteView } from './model.js';

/** 头：左边项目目录 chip（新会话开在哪个目录；点开是最近用过的几个与浏览），右边成员说明——切到成员会话时说明
 *  它是谁的成员、给出回负责人的入口（数据是 memberTag { name, archetype, lead }，teampanel.js 的 teamPaint 交进仓库；
 *  不是成员会话是 null，不画）。整条可点回负责人，里面的按钮只是给它一个样子。 */
export function Head({ store, on }) {
  const cwd = useUi(store, 'cwd');
  const tag = useUi(store, 'memberTag');
  return (
    <div className="hg-card-head">
      <button className="hg-proj" data-hg-proj title="选择项目目录（新会话直接在该目录下打开）"
        onClick={(e) => on.projPop(e.currentTarget)}
        dangerouslySetInnerHTML={{ __html: ICO16.folder + ' <span data-hg-projname>' + escText(projText(cwd)) + '</span> ▾' }} />
      <span className="hg-flex1" />
      {tag ? (
        <span className="hg-member-tag" data-hg-membertag onClick={on.memberBack}>
          <span className="hg-member-ico" dangerouslySetInnerHTML={{ __html: ICO16.robot }} />
          <span>{'团队成员会话 · ' + tag.name + (tag.archetype ? '（' + tag.archetype + '）' : '') +
                 (tag.lead ? ' · 负责人「' + tag.lead + '」' : '')}</span>
          <button className="hg-member-back" data-hg-member-back>回负责人</button>
        </span>
      ) : null}
    </div>
  );
}

/** 附件条：没发出去的附件，一条一个——图片带缩略图（点开看大图；加载不出来就藏起来，宁可只剩文件名，也不出破图框；
 *  alt 留空——破图时浏览器会把 alt 写在框里，紧挨着文件名又写一遍），别的带文件图标；✕ 移除。没有附件整条不画。
 *  key 带上路径：同一个节点不去显示另一张图（加载失败被藏起来的节点换一张图还是藏着的）。 */
export function AttBar({ store, on }) {
  const atts = useUi(store, 'atts');
  if (!atts || !atts.length) return null;
  return (
    <div className="hg-atts" data-hg-atts>
      {atts.map((a, i) => (
        <span className="hg-att-chip" key={(a && a.path) + '#' + i}>
          {a.isImg ? (
            <img className="hg-att-thumb" src={attUrl(a)} alt="" title={a.name}
              onError={(e) => { e.currentTarget.style.display = 'none'; }}
              onClick={() => on.attPreview(attUrl(a))} />
          ) : (
            <span className="hg-att-ico" dangerouslySetInnerHTML={{ __html: ICO16.file }} />
          )}
          <span className="hg-att-name" title={a.name}>{a.name}</span>
          <button className="hg-att-x" data-i={i} title="移除" onClick={() => on.attRemove(i)}>✕</button>
        </span>
      ))}
    </div>
  );
}

/** 引用条：右键消息选「引用」后出现在输入卡上方——只读，✕ 取消；发送时拼在正文前面。没有引用整条不画。 */
export function QuoteBar({ store, on }) {
  const q = quoteView(useUi(store, 'quote'));
  if (!q) return null;
  return (
    <div className="hg-quote" data-hg-quote>
      <span className="hg-quote-tag">引用</span>
      <span className="hg-quote-body" data-hg-quote-body title={q.text}>{q.label}</span>
      <button className="hg-quote-x" data-hg-quote-x title="取消引用" onClick={on.quoteClear}>✕</button>
    </div>
  );
}
