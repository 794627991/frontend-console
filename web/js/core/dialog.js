// ============================================================
// 通用确认弹窗（全盘模块化阶段 3，M3）
// ------------------------------------------------------------
// 两个函数原样迁入，实现不动：
//   · _ddConfirm(title, msg)：自 settings.js 迁入。入口 / 导航 / 可选模块 / 升级
//     UI 都用它——留在设置模块里，这些模块就都依赖设置页，而设置页又依赖
//     它们（升级面板、导航），依赖图成环；
//   · _edConfirm(msg)：自 editor.js 迁入。终端搜索 / 笔记双链也用它，同病。
// （_uiConfirm 是 index.html 里的静态确认框，仍在 util.js；hex 的 _hxConfirm
//   只在 hex-viewer.js 内部用，不动。）
// ============================================================

// 应用风格确认弹窗（与 hex/editor 的 confirm 同款，不用原生 confirm）
// yesLabel（可选）：确定按钮上的字，默认「确定」——要用户在两个动作之间选的时候写明动作
// （如「先压缩再切」），别让人猜「确定」是确定哪一件事。
// 坑（曾点确定无反应）：onclick 只在首次创建时绑定——第二次调用复用旧闭包里的
// resolve，旧 Promise 已 settled，新 Promise 永远 pending。照 _hxConfirm 抄：
// 每次调用都重绑，resolve 消费当前这一次的。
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

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { _ddConfirm, _edConfirm };
