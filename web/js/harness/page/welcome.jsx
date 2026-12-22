// 没有会话时消息区的欢迎页：按界面状态 _UI.welcome 画（sessions.js 的 showWelcome 写），由 page/frame.jsx 的
// FlowExtras 放进流容器。
import { ICO16 } from '../../core/icons.js';

export function Welcome() {
  return (
    <div className="hg-welcome">
      <div className="hg-welcome-ico"><span className="claude-ico big"></span></div>
      <div className="hg-welcome-title">你好，我是 Claude</div>
      <div className="hg-welcome-desc">直接输入开始新对话，或从左侧选择历史会话继续。<br />支持 <span style={{ verticalAlign: '-2.5px' }} dangerouslySetInnerHTML={{ __html: ICO16.clip }} /> 附件、@ 文件引用、<span style={{ verticalAlign: '-2.5px' }} dangerouslySetInnerHTML={{ __html: ICO16.zap }} /> 技能、<span style={{ verticalAlign: '-2.5px' }} dangerouslySetInnerHTML={{ __html: ICO16.brain }} /> 模型切换。
      </div>
    </div>
  );
}
