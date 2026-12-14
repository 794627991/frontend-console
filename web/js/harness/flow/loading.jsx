// 加载态：快照还没到的那一会儿画的那一块——一圈十二个小点依次亮起，下面一行小字。
// 简约的风格（用户：「设计没错，但是风格不好看，我想要更漂亮的设计风格，美观简约！这个后续可以作为我们工具本身的
// 设计语言」）：只用前景色一个颜色分层次（点平时两成、亮时全色），不带彩色、不带环。
// 每个点的角度与亮起的先后写在它自己的两个自定义属性上，转动的节奏在样式里；减少动画时点不转、一律半亮。
// 这一块落在消息区偏上的视觉中心、淡入晚 120 毫秒才开始（样式里）：本地有垫片的会话头一份快照几乎立刻就到，
// 看不见它，也就不闪。
const DOTS = 12;

export function Loading({ text = '正在加载…' }) {
  const dots = [];
  for (let i = 0; i < DOTS; i++) {
    dots.push(<i key={i} style={{ '--dot-turn': Math.round(i * 360 / DOTS) + 'deg', '--dot-wait': (i / DOTS).toFixed(3) + 's' }} />);
  }
  return (
    <div className="fl-loading" role="status">
      <span className="fl-dots" aria-hidden="true">{dots}</span>
      <span className="fl-loading-text">{text}</span>
    </div>
  );
}
