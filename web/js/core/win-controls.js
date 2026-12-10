// 自绘窗控：壳的窗口不带原生标题栏（frame:false），顶栏右上角自绘三个窗口按钮。
// 三钮与窗态都走壳桥（core/shell.js → preload 的受控 IPC）；顶栏拖拽与双击最大化交给
// 原生拖拽区（style/base.css 的 body.hg-shell 那一段），调整大小由原生的窗缘接管。
//
// 有没有壳只看 preload 桥在不在（shell.raw）。浏览器直接开、AI 浏览器、网页标签里打开的
// 工具界面都没有窗口可控：不加壳形态的类（三钮因此不显示），什么都不绑——那种页面里
// 最小化与拖拽本来就没有意义（用户拍板「本身最小化拖拽也没用，我们已经走壳方案了」）。
import { shell } from './shell.js';

  var fcShell = shell.raw || null;
  if (fcShell) document.body.classList.add('hg-shell');

  function _apply(max) {
    var btn = document.getElementById('wcMax');
    if (btn) {
      btn.dataset.max = max ? 'true' : 'false';
      btn.title = max ? '向下还原' : '最大化';
      btn.setAttribute('aria-label', btn.title);
    }
    document.body.classList.toggle('is-max', !!max);
  }

  function init() {
    if (!fcShell) return;
    var bMin = document.getElementById('wcMin');
    var bMax = document.getElementById('wcMax');
    var bClose = document.getElementById('wcClose');
    if (!bMin || !bMax || !bClose) return;
    // 最大化按钮的字形不猜：由壳推回的窗态驱动
    bMin.addEventListener('click', function () { fcShell.winCtl('min'); });
    bMax.addEventListener('click', function () { fcShell.winCtl('max'); });
    // 关闭默认驻留托盘，去留由壳分流
    bClose.addEventListener('click', function () { fcShell.winCtl('close'); });
    try {
      fcShell.onState(function (st) { _apply(st && st.max); });
      // 冷启直接最大化时，最大化事件早于页面就绪、推不到：启动时补要一次
      fcShell.getState().then(function (st) { if (st) _apply(st.max); })
        .catch(function () {});
    } catch (_) {}
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
