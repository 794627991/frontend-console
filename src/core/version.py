# -*- coding: utf-8 -*-
"""版本单一源（升级功能的配套）。

版本号硬编码在 main/mcp_server/server/serial_cli 多处的话改版要逐个
找——升级功能（manifest 比对、打包发布、关于页显示）都依赖它，必须收敛到
一处。发版流程：改这里 → 跑打包.bat（三步：后端正包 + 离线资源包 → electron-builder
出安装包 → build.py --publish 把安装包发布到 dist/releases/ 并写 manifest.json）。

semver（主.次.修订）：不兼容改动动主号，新功能动次号，修 bug 动修订号。
安装包是唯一发布物（用户令）：发布与在线升级都走 electron-builder 的安装包
（客户端升级器见 src/updater.py）；升级 zip 形态已退役，装着旧版升级器的
同事需手动下载安装包安装一次。
"""
APP_VERSION = "2.4.4"
