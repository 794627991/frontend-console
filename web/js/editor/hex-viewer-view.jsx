// 十六进制查看器（类 HxD）的 React 静态壳：工具条、跳转条、查找条、列头行、画布容器与检视栏骨架。
// 行渲染（_hxRenderRows）、列头（_hxRenderHead）、检视（_hxRenderInspector）都是命令式往容器里写，
// 本文件只画固定结构；按钮点击由控制器在 .term-area 上按 data-hx-action 委托，显隐与取值由控制器直接改节点（初值样式用固定常量，重渲染不触碰）。
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { ICO16 } from '../core/icons.js';
import { hexShellApi } from './hex-viewer-state.js';

hexShellApi.flush = (fn) => flushSync(fn);

const HIDE = { display: 'none' };
const _icoObj = new Map();
function icoObj(h) { let o = _icoObj.get(h); if (!o) { o = { __html: h }; _icoObj.set(h, o); } return o; }

export function HexShell() {
  return (
    <div className="editor">
      <div className="log-viewer-toolbar">
        <button className="lv-btn" data-hx-action="save" title="Ctrl+S"><span dangerouslySetInnerHTML={icoObj(ICO16.save)} /> 保存</button>
        <button className="lv-btn" data-hx-action="goto" title="跳转偏移（支持 0x 前缀）">⤓ 跳转</button>
        <button className="lv-btn" data-hx-action="find" title="Ctrl+F 搜索（hex 字节或文本）"><span dangerouslySetInnerHTML={icoObj(ICO16.search)} /> 搜索</button>
        <select name="hx_view" className="hx-view-sel" data-hx-view="" title="查看方式：进制 × 位宽分组（HxD 同款）" defaultValue="8">
          <option value="8">十六进制(8 位)</option>
          <option value="16">十六进制(16 位)</option>
          <option value="32">十六进制(32 位)</option>
          <option value="64">十六进制(64 位)</option>
          <option value="u8">无符号十进制(8 位)</option>
          <option value="u16">无符号十进制(16 位)</option>
          <option value="u32">无符号十进制(32 位)</option>
          <option value="u64">无符号十进制(64 位)</option>
        </select>
        <label className="hx-zero-toggle" title="0x00 字节灰色弱化显示（ImHex 同款），可配置">
          <input type="checkbox" data-hx-zero="" name="hg_hx_zero" /> 00 灰显
        </label>
        <span className="lv-info" data-hx-info=""></span>
      </div>
      <div className="hx-body">
        <div className="hx-goto-bar" style={HIDE}>
          <span>偏移(h):</span><input autoComplete="off" type="text" data-hx-goto-input="" name="hx_goto" placeholder="如 0x100 或 256" />
          <button className="lv-btn" data-hx-action="gotoOk">跳转</button>
          <button className="lv-btn" data-hx-action="gotoCancel">✕</button>
        </div>
        <div className="hx-find-bar" style={HIDE}>
          <span>查找:</span><input autoComplete="off" type="text" data-hx-find-input="" name="hx_find" placeholder="hex（如 55 AA）或文本" />
          <button className="lv-btn" data-hx-action="findNext">下一个</button>
          <button className="lv-btn" data-hx-action="findAll">全部</button>
          <button className="lv-btn" data-hx-action="findCancel">✕</button>
          <span className="hx-find-count" data-hx-find-count=""></span>
        </div>
        <div className="hx-main">
          <div className="hx-scroll" data-hx-scroll="" tabIndex={0}>
            <div className="hx-head-row"><span className="hx-off"></span><span className="hx-hexcol" data-hx-head=""></span><span className="hx-ascii"></span></div>
            <div className="hx-scroll-inner">
              <div className="hx-canvas" data-hx-canvas=""></div>
            </div>
          </div>
          <div className="hx-inspector">
            <div className="hx-insp-title">数据检视</div>
            <div className="hx-insp-grid" data-hx-insp=""></div>
            <div className="hx-insp-be"><label><input type="radio" name="hx-be" value="le" defaultChecked /> 小端序</label><label><input type="radio" name="hx-be" value="be" /> 大端序</label></div>
          </div>
        </div>
      </div>
    </div>
  );
}

export function mountHexShell(host) {
  const root = createRoot(host);
  hexShellApi.flush(() => root.render(<HexShell />));
  return { root, unmount() { try { hexShellApi.flush(() => root.unmount()); } catch (_) { try { root.unmount(); } catch (_) {} } } };
}

hexShellApi.mount = mountHexShell;
