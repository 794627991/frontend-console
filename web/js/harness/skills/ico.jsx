// 卡片与详情头的彩色首字母色块。数据（首字母、色相、尺寸）由 model.js 的 skIconView 算。
export function SkIco({ v }) {
  return (
    <span className="sk-ico" style={{
      background: 'hsl(' + v.hsl + ',55%,42%)',
      width: v.size + 'px', height: v.size + 'px', fontSize: v.fs + 'px',
    }}>{v.ch}</span>
  );
}
