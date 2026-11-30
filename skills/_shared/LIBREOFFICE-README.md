# LibreOffice 启动器的用法与约定

各文档技能（docx / pdf / xlsx / pptx）共用同一份启动器 `_shared/fc_libreoffice.py` 和宏模板
`_shared/libreoffice-profile/`。位置由工具在启动 AI 会话时注入的 `FC_SKILLS_DIR` 给出。

```sh
fc-python "${FC_SKILLS_DIR}/_shared/fc_libreoffice.py" check
fc-python "${FC_SKILLS_DIR}/_shared/fc_libreoffice.py" run --timeout 120 -- --convert-to pdf --outdir output input.docx
fc-python "${FC_SKILLS_DIR}/_shared/fc_libreoffice.py" recalc --timeout 120 workbook.xlsx
```

启动器只用 Python 标准库。每次调用按这个顺序找程序：

1. 资源包里的 LibreOffice：`FC_LIBREOFFICE` 指向的可执行文件（装了资源包里的 LibreOffice 才有这个变量）。
2. 没有受管版本时，再找用户系统里装的 LibreOffice，不要求最低版本。

每次探测和操作都用一个全新的临时配置目录，调用方的参数不能覆盖它。重算（`recalc`）会关掉文档宏和
外部链接更新，计算并保存，而且要求拿到自己的成功回执；用户自己的默认配置不受影响。

受管版本启动失败（包括找到之后入口又被删了）、退出码非零、超时或没有回执，会在清理之后用系统版本
重试一次。用户取消和调用方参数错误不重试。启动器会报告用的是哪个版本、受管版本为什么没用上。

两个都用不了时：把原因告诉用户，保留已经完成的文件，并请用户到「设置 → 外部依赖安装」安装
（LibreOffice 是可选项）。启动器自己从不自动安装。

```text
找受管入口 → 隔离配置 → 调用 → 清理
                失败 ──► 用系统版本隔离重试一次 → 清理
                取消 ──► 停掉子进程 → 清理 → 把取消传给调用方
```

超时：`--version` 探测最多等 30 秒（每次调用都新建配置目录，等于冷启动，Windows 上十几秒是常事）；
转换和重算的默认上限是 120 秒，大文件用 `--timeout` 放宽。

Windows 上的已知限制：超时或取消时，启动器用 `taskkill /T` 结束整棵进程树，而它要靠根进程还活着
才能找到后代。启动器自己被强杀（比如 AI 会话被中断）时来不及收，`soffice.bin` 可能残留——
遇到这种情况请在任务管理器里结束它。
