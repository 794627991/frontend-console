// 弹层里的通用件：标题、一项、组头、空态。各弹层的内容组件用它们拼；类名与 data-* 不随画法变（探针、样式、单测找节点用）。
// 项是按钮（可点的文字动作用 <button>），样子只由样式表里 .hg-pop-item 那条规则定；按下时不抢焦点——斜杠菜单开着时
// 上下键、回车要继续落在输入框上。

export function PopTitle({ children }) {
  return <div className="hg-pop-title">{children}</div>;
}

export function PopEmpty({ children }) {
  return <div className="hg-pop-empty">{children}</div>;
}

/** 组头：模型菜单里一个方案一行。tag 是右边的补充字（「默认方案」），没有就不画。 */
export function PopGroup({ name, tag }) {
  return <div className="hg-pop-group">{name}{tag ? <span>{tag}</span> : null}</div>;
}

/** 一项。attrs 是写到按钮上的 data-*（探针找节点用；点了之后宿主按 pick 收到的值办，不回读这些属性）；
 *  on = 当前在用的那一项（名字染强调色）；badge 是紧挨名字的小标签（模型菜单的「视觉」），没有就不画；
 *  subs 是右边的说明，一段或几段，空串的那段不画。 */
export function PopItem({ attrs, on, pick, name, badge, subs }) {
  const list = subs ? (Array.isArray(subs) ? subs : [subs]) : [];
  return (
    <button type="button" className={'hg-pop-item' + (on ? ' on' : '')} {...attrs}
      onMouseDown={(e) => e.preventDefault()} onClick={pick}>
      <b>{name}</b>
      {badge ? <span className="hg-pop-badge">{badge}</span> : null}
      {list.map((t, i) => (t ? <span key={i}>{t}</span> : null))}
    </button>
  );
}
