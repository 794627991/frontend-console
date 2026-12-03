// ============================================================
// 内置截图（P4 Electron 覆层形态）：
// 📷 按钮/全局热键 → 后端 DPI 子进程抓屏 → SSE snip_open → Electron 壳
// 建无边框置顶 BrowserWindow（vendor js-web-screen-shot 框选/标注，
// 底图 1:1 原生分辨率）→ 完成 → 主进程收图（uploads+剪贴板）→
// SSE snip_done → 挂附件。工具窗口只当触发器，不参与显示。
// ============================================================
// 模块化一期（js-modularization 分支）：已转 ES module——IIFE 壳已剥。
// 对外表面仅 window.harnessSnipStart（harness/main.js:1800 的 onclick
// 守卫调用，运行时）；showBanner 是 util.js 全局，fetch 回调期解析，
// 模块执行时经典脚本已全部就位。
import { shell } from '../core/shell.js';
import { showBanner } from '../core/util.js';
import { onUiAction } from '../core/sense.js';
  const harnessSnipStart = async function () {
    try {
      const j = await (await fetch('/api/snip/start', {method: 'POST'})).json();
      if (!j.ok) showBanner(j.info || '截图窗启动失败', 3000, true);
      // SSE 可能先到/后到；壳侧对同窗去重，这里直调保证按钮路径不依赖
      // SSE 连接状态。仅壳形态有 openSnip，浏览器直开时静默跳过。
      else if (shell.available && shell.has('openSnip')) {
        shell.openSnip();
      }
    } catch (e) { showBanner('截图窗启动失败：' + e, 3000, true); }
  };

// 全盘模块化阶段 3（M2）：后端广播的截图触发指令登记到指令总线（core/sense.js）。
// 仅壳形态有 openSnip，浏览器直开时空转（不「不登记」——后端推指令时得有人接）
onUiAction('snip_open', () => {
  if (shell.available && shell.has('openSnip')) shell.openSnip();
});

// 全盘模块化阶段 3：原 window 挂载 / classic 全局声明的对外表面，改为 ES module 导出
export { harnessSnipStart };
