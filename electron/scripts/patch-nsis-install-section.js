/* 给 electron-builder 的 installSection.nsh 补上「可见的安装阶段」。

背景（2026-12-03 用户要求，参照 ZCode 的做法）：模板一进安装段就
`SetDetailsPrint none`（installSection.nsh:5-7），之后它干的活（关进程、卸旧版、
解包、注册表、快捷方式）一行都不往详情窗口写；解包本身是
`Nsis7z::Extract` + `CopyFiles` 两次插件调用，中间插不进任何指令，所以那一两分钟
只剩进度条。能做的只有在**阶段边界**打标记：让用户在漫长的解压前后看到真实进展，
而不是一句静态文案。ZCode 也是同样的取舍。

做法与 ZCode 一致：**不复制整份上游模板**（那会在 electron-builder 升级时静默带入
旧模板），而是在打包前给磁盘上的模板打一段幂等补丁，并用结构锚点严格校验——
上游结构一变就立刻失败，逼人重新对齐，绝不静默跳过。

用法（由 打包.bat 在 electron-builder 之前调用）：
    node electron/scripts/patch-nsis-install-section.js patch
    node electron/scripts/patch-nsis-install-section.js restore

restore 是保险：即便打包中途失败，下次 patch 也会先还原再打（幂等）。
node_modules 里的模板本来就不入版本库，重装依赖即恢复原状。
*/
"use strict";
const fs = require("fs");
const path = require("path");

const MARKER = "; fc-install-stages-v1";

// electron-builder 要改的那份模板（与 node_modules 同源）
const TEMPLATE = path.join(
  __dirname, "..", "node_modules", "app-builder-lib",
  "templates", "nsis", "installSection.nsh");

function optionalMacro(name) {
  return ["!ifmacrodef " + name, "  !insertmacro " + name, "!endif"].join("\n");
}

function replaceRequired(src, needle, replacement, label) {
  const i = src.indexOf(needle);
  if (i === -1) {
    throw new Error(
      "electron-builder installSection.nsh 缺少预期锚点：" + label +
      "\n（模板结构变了。不要绕过本脚本——去 electron/build/installer.nsh 补新锚点，"
      + "或确认上游真的不需要这段了。）");
  }
  return src.slice(0, i) + replacement + src.slice(i + needle.length);
}

function patchSource(src) {
  const eol = src.includes("\r\n") ? "\r\n" : "\n";
  let s = src.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  if (s.includes(MARKER)) return src;          // 已打过，幂等

  // ① 详情区常开：none → listonly。File 指令的条目从此可见；
  //    解压那一步仍然是插件调用，出不了一条一行（上游设计，改不动）。
  s = replaceRequired(
    s,
    "${IfNot} ${Silent}\n  SetDetailsPrint none\n${endif}",
    [
      MARKER,
      "# 详情区需要同时显示 electron-builder 的 File 条目和项目自打的阶段标记。",
      "${IfNot} ${Silent}",
      "  SetDetailsPrint listonly",
      "${endif}",
      optionalMacro("customInstallSectionStarted"),
    ].join("\n"),
    "SetDetailsPrint none");

  // ② 旧版本清理（升级链路里最慢的第二步：旧卸载器逐个删文件）
  s = replaceRequired(
    s,
    "!insertmacro uninstallOldVersion SHELL_CONTEXT\n!insertmacro handleUninstallResult SHELL_CONTEXT",
    optionalMacro("customInstallCleanupStarted") +
      "\n!insertmacro uninstallOldVersion SHELL_CONTEXT\n!insertmacro handleUninstallResult SHELL_CONTEXT",
    "SHELL_CONTEXT 旧版本清理");

  const cleanupEnd =
    '${if} $installMode == "all"\n  !insertmacro uninstallOldVersion HKEY_CURRENT_USER\n'
    + '  !insertmacro handleUninstallResult HKEY_CURRENT_USER\n${endIf}';
  s = replaceRequired(s, cleanupEnd,
    cleanupEnd + "\n" + optionalMacro("customInstallCleanupCompleted"),
    "HKEY_CURRENT_USER 旧版本清理");

  // ③ 解包（最慢的一步——7z 阻塞解压，期间没有任何中间事件）
  s = replaceRequired(
    s,
    "!insertmacro installApplicationFiles",
    optionalMacro("customInstallExtractStarted") + "\n!insertmacro installApplicationFiles\n"
    + optionalMacro("customInstallExtractCompleted"),
    "应用解包");

  // ④ 快捷方式与注册表收尾
  s = replaceRequired(
    s,
    "!insertmacro addStartMenuLink $keepShortcuts\n!insertmacro addDesktopLink $keepShortcuts",
    optionalMacro("customInstallShortcutsStarted")
    + "\n!insertmacro addStartMenuLink $keepShortcuts\n!insertmacro addDesktopLink $keepShortcuts\n"
    + optionalMacro("customInstallShortcutsCompleted"),
    "快捷方式安装");

  return eol === "\r\n" ? s.replace(/\n/g, "\r\n") : s;
}

function restoreSource(src) {
  // 只删掉我们插的那几行；模板其余部分原样不动。
  // 【行尾】先归一化成 LF 再匹配、最后还原原始行尾——直接在 CRLF 文本上跑
  // LF 硬编码的正则会让 marker/注释/宏块全部残留（2026-12-03 对抗审计实测：
  // 把真实模板转 CRLF 后 patch→restore，7 个宏块全都留在文件里）。
  const eol = src.includes("\r\n") ? "\r\n" : "\n";
  let s = src.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  s = s.replace(/\n?; fc-install-stages-v1\n/, "\n");
  s = s.replace("# 详情区需要同时显示 electron-builder 的 File 条目和项目自打的阶段标记。\n", "");
  s = s.replace(/(\n)  SetDetailsPrint listonly(\n)/, "$1  SetDetailsPrint none$2");
  const macros = [
    "customInstallSectionStarted", "customInstallCleanupStarted",
    "customInstallCleanupCompleted", "customInstallExtractStarted",
    "customInstallExtractCompleted", "customInstallShortcutsStarted",
    "customInstallShortcutsCompleted",
  ];
  for (const m of macros) {
    const block = optionalMacro(m);
    s = s.split(block + "\n").join("");
  }
  return eol === "\r\n" ? s.replace(/\n/g, "\r\n") : s;
}

function main() {
  const cmd = (process.argv[2] || "patch").toLowerCase();
  if (!fs.existsSync(TEMPLATE)) {
    console.error("[nsis 补丁] 找不到模板：" + TEMPLATE + "（先 npm install）");
    process.exit(1);
  }
  const raw = fs.readFileSync(TEMPLATE, "utf8");
  // 永远从「干净模板」开始：若上次残留了补丁，先还原
  const clean = raw.includes(MARKER) ? restoreSource(raw) : raw;
  const out = cmd === "restore" ? clean : patchSource(clean);
  if (out !== raw) fs.writeFileSync(TEMPLATE, out, "utf8");
  console.log("[nsis 补丁] " + cmd + " 完成" + (out === raw ? "（无变化）" : ""));
}

if (require.main === module) main();
module.exports = { patchSource, restoreSource, MARKER, TEMPLATE };
