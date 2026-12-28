// 离线资源状态与安装的纯逻辑（不碰 DOM）：红条文案模型、缺失项筛选、doc 分组、
// 尺寸格式化。控制器在 resources-ctl.js，React 渲染层在 resources.jsx（产物 resources.js）。

// <res-bar-rules>
// 红条说什么、给不给「去安装」（纯函数；tests/js/res-pick-rules.test.mjs 按标记
// 切出这一段直接测行为）。miss 是缺失项的列表（已排除 unknown 与被忽略的）。
// 每项的 offline / online 是它的安装通道。两条通道都没有的（安装包形态下随
// 安装包自带的文档运行时、qpdf）单独说，并且不给「去安装」——那个页面装不了
// 它们，按钮把人引过去只会看到「未知资源」。
// busy：首启自动准备正在进行——能在线装的项都在这一轮里，不再说「缺少」。不在
// 这一轮里的照旧说：随包自带却缺了的（还是「安装包不完整」）、不自动装的（OnlyOffice）
function _resBarModel(miss, busy) {
  var all = miss || [];
  var names = function (xs) {
    return xs.map(function (m) { return m.name; }).join(' / ');
  };
  var fixable = function (m) { return !!m.offline || !!m.online; };
  if (busy) {
    // 正在装的不是「缺少」，是在路上。「去安装」不给正在装的那些——点过去只会看到
    // 一个已经在跑的任务，要暂停去设置页
    var bundledBusy = all.filter(function (m) { return !fixable(m); });
    var rest = all.filter(function (m) { return fixable(m) && !m.online; });
    var hardRest = rest.filter(function (m) { return m.hard; });
    var busyParts = ['正在自动准备运行环境…（设置 → 外部依赖安装可查看进度或暂停）'];
    if (rest.length) {
      busyParts.push('另外缺少 ' + names(rest) +
        (hardRest.length ? ' —— 工具无法正常运行' : ' —— 相关功能不可用'));
    }
    if (bundledBusy.length) {
      busyParts.push(names(bundledBusy) + ' 随安装包自带却缺失：安装包不完整，请重新安装前端控制台');
    }
    return { text: busyParts.join('　'), showInstall: rest.length > 0 };
  }
  var bundled = all.filter(function (m) { return !fixable(m); });
  var etc = all.filter(function (m) { return m.group !== 'doc' && fixable(m); });
  var doc = all.filter(function (m) { return m.group === 'doc' && fixable(m); });
  var hard = all.filter(function (m) { return m.hard; });
  var parts = [];
  if (etc.length) {
    parts.push('缺少 ' + names(etc) +
      (hard.length ? ' —— 工具无法正常运行' : ' —— 相关功能不可用'));
  }
  if (doc.length) {
    parts.push('缺少文档工具：' + names(doc) +
      ' —— 只影响 AI 的文档技能，其它功能照常');
  }
  if (bundled.length) {
    parts.push(names(bundled) + ' 随安装包自带却缺失：安装包不完整，请重新安装前端控制台');
  }
  return { text: parts.join('　'), showInstall: !!(etc.length || doc.length) };
}
// </res-bar-rules>

// unknown=探测没跑出结论（超时/杀毒首扫），不是缺失。后端 res_install 已专门为 unknown 写了
// 「不是失败」分支，这里若把它算进红条，会把「装了、只是慢」报成「缺少，请重装」。
// 可选安装的项（用户拍板「onlyoffice 因为是可选安装，缺少这个不在提示要求安装」）：
// 缺了不进红条，设置页清单里照常列出、可手动勾装
var _RES_OPTIONAL = ['onlyoffice'];
function _resMissing(state) {
  if (!state) return [];
  var ignored = state.ignored || [];
  return (state.items || []).filter(function (it) {
    if (it.state === 'unknown') return false;
    if (_RES_OPTIONAL.indexOf(it.kind) >= 0) return false;
    return !it.ok && ignored.indexOf(it.kind) < 0;
  });
}

// 清单条目按「非文档工具 / 文档工具」分组，文档工具单独成句（只服务 AI 的文档技能）
function resGroupItems(items) {
  var its = items || [];
  return {
    main: its.filter(function (it) { return it.group !== 'doc'; }),
    doc: its.filter(function (it) { return it.group === 'doc'; }),
  };
}

export { _resBarModel, _resMissing, resGroupItems };
