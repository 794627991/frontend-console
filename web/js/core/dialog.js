// ============================================================
// 通用确认弹窗
// ------------------------------------------------------------
//   · _ddConfirm(title, msg)：入口 / 导航 / 可选模块 / 升级 UI 都用它——
//     独立成本模块，别并进设置或编辑器：消费方互相依赖，放进任何一方
//     依赖图都成环；
//   · _edConfirm(msg)：编辑器 tab 共用。
// （tabs 的 _uiConfirm 与 hex 的 _hxConfirm 各自留在自己的模块，不归这里。）
// ============================================================

// 应用风格确认弹窗（与 hex/editor 的 confirm 同款，不用原生 confirm）
// yesLabel（可选）：确定按钮上的字，默认「确定」——要用户在两个动作之间选的时候写明动作
// （如「先压缩再切」），别让人猜「确定」是确定哪一件事。
// 坑：别只在首次创建时绑 onclick——第二次调用会复用旧闭包里的
// resolve，旧 Promise 已 settled，新 Promise 永远 pending。每次调用
// 都重绑，resolve 消费当前这一次的（照 _hxConfirm 的做法）。
import { $ } from './util.js';
function _ddConfirm(title, msg, yesLabel) {  return new Promise(resolve => {
    let m = $('ddConfirmModal');
    if (!m) {
      m = document.createElement('div');
      m.className = 'modal';
      m.id = 'ddConfirmModal';
      m.innerHTML = `
        <div class="box" style="max-width:400px;">
          <div class="head"><strong id="ddcTitle"></strong>
            <div class="head-actions"><button class="btn ghost icon-btn" id="ddcClose">✕</button></div></div>
          <div style="padding:16px 20px;white-space:pre-wrap;font-size:12px;line-height:1.7;color:var(--fg);" id="ddcMsg"></div>
          <div style="display:flex;gap:10px;justify-content:flex-end;padding:0 20px 18px;">
            <button class="btn ghost" id="ddcNo">取消</button>
            <button class="btn primary" id="ddcYes">确定</button>
          </div>
        </div>`;
      document.body.appendChild(m);
    }
    m.querySelector('#ddcTitle').textContent = title;
    m.querySelector('#ddcMsg').textContent = msg;
    m.querySelector('#ddcYes').textContent = yesLabel || '确定';
    const finish = v => { m.classList.remove('show'); resolve(v); };
    m.querySelector('#ddcYes').onclick = () => finish(true);
    m.querySelector('#ddcNo').onclick = () => finish(false);
    m.querySelector('#ddcClose').onclick = () => finish(false);
    m.classList.add('show');
  });
}

// 通用确认弹窗（编辑器 tab 共用；仿 hex-viewer 的 _hxConfirm 画风）
function _edConfirm(msg) {
  return new Promise(resolve => {
    let m = document.getElementById('edConfirmModal');
    if (!m) {
      m = document.createElement('div');
      m.className = 'modal';
      m.id = 'edConfirmModal';
      m.innerHTML = `
        <div class="box" style="max-width:380px;">
          <div class="head"><strong>确认</strong>
            <div class="head-actions"><button class="btn ghost icon-btn" id="edConfirmClose">✕</button></div>
          </div>
          <div style="padding:18px 20px;">
            <div id="edConfirmMsg" style="color:var(--muted);font-size:12px;line-height:1.6;margin-bottom:16px;word-break:break-all;"></div>
            <div style="display:flex;gap:10px;justify-content:flex-end;">
              <button class="btn ghost" id="edConfirmNo">取消</button>
              <button class="btn primary" id="edConfirmYes">确定</button>
            </div>
          </div>
        </div>`;
      document.body.appendChild(m);
    }
    m.querySelector('#edConfirmMsg').textContent = msg;
    const finish = v => { m.classList.remove('show'); resolve(v); };
    m.querySelector('#edConfirmYes').onclick = () => finish(true);
    m.querySelector('#edConfirmNo').onclick = () => finish(false);
    m.querySelector('#edConfirmClose').onclick = () => finish(false);
    m.classList.add('show');
  });
}

// 对外表面只有 ES module 导出
export { _ddConfirm, _edConfirm };
