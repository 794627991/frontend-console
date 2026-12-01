# -*- coding: utf-8 -*-
"""版本单一源（v2.27.22 起升级功能配套）。

此前版本号散布硬编码在 main/mcp_server/server/serial_cli 多处，改版要逐个
找——升级功能（manifest 比对、打包发布、关于页显示）都依赖它，必须收敛到
一处。发版流程：改这里 → 跑打包.bat（三步：后端正包 + 离线资源包 → electron-builder
出安装包 → build.py --publish 把安装包发布到 dist/releases/ 并写 manifest.json）。

semver（主.次.修订）：不兼容改动动主号，新功能动次号，修 bug 动修订号。
v2.3.0：打包形态 onefile → onedir（治 exe 卡慢：启动免解压 52MB、资源
原地读），发布/升级形态随之 exe → zip。2.2.x onefile 旧版无 zip 升级
能力，升到本版需手动换装一次（发 zip 给同事解压覆盖），此后全程自动。
2026-12-01 用户令：升级 zip 形态退役，安装包是唯一发布物——发布与在线升级都走
electron-builder 的安装包（客户端升级器见 src/updater.py），上面「exe → zip」
那段是历史。装着旧版（zip 升级器）的同事需手动下载安装包安装一次。
"""
APP_VERSION = "2.4.4"
