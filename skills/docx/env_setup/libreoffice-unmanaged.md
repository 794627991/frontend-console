# 没装 LibreOffice 时怎么办

`.doc` → `.docx`、DOCX → PDF、把 Word 页面转成图片目检（第一步是 DOCX → PDF；之后 PDF 转图片这一步不依赖 LibreOffice）这些步骤依赖 LibreOffice。LibreOffice 在前端控制台里是**可选项**（装后约 1.6GB），装不装由用户决定。

启动器 `${FC_SKILLS_DIR}/_shared/fc_libreoffice.py` 先找资源包里的版本，再找用户系统里装的。两个都找不到时：

1. 告诉用户：这一步需要 LibreOffice，没装的话哪些事做不了（见上一行）。
2. 请用户到「设置 → 外部依赖安装」安装（离线资源包或在线安装都行）。页面顶部的红条也会提示。
3. **不要自行联网安装**，也不要用 winget、brew 或包管理器去装——离线 / 受限网络里会卡住或失败，而且这该由用户决定。
4. 用户暂时不想装：把能做的部分做完，如实说明哪些步骤没做（比如转 PDF、目检），**不要悄悄跳过并声称已完成**。

装好之后继续用启动器，先跑一次 `fc-python "${FC_SKILLS_DIR}/_shared/fc_libreoffice.py" check`，能打印出版本再继续。
