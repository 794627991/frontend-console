// lanzi/style.js — 本域样式的加载入口
//
// 本域的样式不进 index.html 的基础样式表清单，单独放 web/style/lanzi.css：对外发行版
// 把本域整个裁掉，样式文件随域一起裁（tools/editions.py 的 trim_files），基础样式表
// 里不留本域的任何规则。index.html 不引用它，由本模块求值时补一个 <link>。
//
// 版本号跟基础样式表取同一个 ?v=（页面注入的 __HG_VER__）：子资源吃长缓存，不带版本
// 的话升级后 WebView 会端出旧样式。样式没加载出来功能照常可用（只是不好看）。
let _ready = null;

export function styleReady() {
  if (!_ready) {
    _ready = new Promise((resolve) => {
      const base = document.querySelector('link[href*="web/style/"]');
      const mv = /[?&]v=([^&]+)/.exec((base && base.getAttribute('href')) || '');
      const link = document.createElement('link');
      link.rel = 'stylesheet';
      link.dataset.lzStyle = '';
      link.href = '/web/style/lanzi.css' + (mv ? '?v=' + mv[1] : '');
      link.onload = () => resolve(true);
      link.onerror = () => resolve(false);
      document.head.appendChild(link);
    });
  }
  return _ready;
}
