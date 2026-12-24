// #diffModeModal 的宿主逻辑（不碰 React）：外层 div.modal 按 base.css 的既有契约挂 / 摘 `show` 类
// （.modal{display:none} / .modal.show{display:flex}）；Esc 关掉 = 取消（document 级监听，显示时挂、
// 关闭即摘）；弹出后 50ms 把焦点放到「二进制对比（推荐）」按钮。画面（.box 内容）由渲染层经 render 回调画。
// 只在函数里取全局 document / setTimeout，测试可直接加载。
export function createDiffModeHost(render) {
  let host = null, resolve = null, esc = null, focusT = 0;
  function hide() {
    if (host) host.classList.remove('show');
    if (esc) { document.removeEventListener('keydown', esc); esc = null; }
    clearTimeout(focusT); focusT = 0;
  }
  function finish(v) {
    if (!resolve) return;
    const r = resolve; resolve = null;
    hide();
    r(v);
  }
  function open(names, res) {
    if (resolve) finish('cancel');
    if (!host) {
      host = document.createElement('div');
      host.className = 'modal';
      host.id = 'diffModeModal';
      document.body.appendChild(host);
    }
    resolve = res;
    host.classList.add('show');
    esc = (e) => { if (e.key === 'Escape') { e.preventDefault(); finish('cancel'); } };
    document.addEventListener('keydown', esc);
    render(host, names);
    focusT = setTimeout(() => {
      const b = host && host.querySelector('[id="diffModeHex"]');
      if (b && b.focus) { try { b.focus(); } catch (_) {} }
    }, 50);
  }
  return { open, finish, isShown: () => resolve != null };
}
