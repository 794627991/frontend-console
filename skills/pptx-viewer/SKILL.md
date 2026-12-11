---
name: pptx-viewer
description: 和用户一起看演示文稿（.pptx）时用。用户想打开、翻看、检查当前项目里的 PPT，提到某一张幻灯片或选中的内容，或者要检查刚生成的演示文稿。文档显示在 AI 会话右侧的文档分屏里。
---

# 演示文稿文档分屏

把演示文稿显示在 AI 会话右侧的文档分屏里给用户看；你通过工具读同一份文件，并把用户的视线带到具体位置。**分屏是只读的**：不要声称通过它改了文件。要创建或修改演示文稿，或者要提取内容另作他用，用 `fc-pptx` 技能。

## 位置（锚点）

每个位置写成 `路径#位置`：`slide:N`（第 N 张）或 `slide:N-M`（连续几张），例如 `D:\docs\deck.pptx#slide:3`、`deck.pptx#slide:2-4`。不带 `#位置` 就是整份演示文稿。页码从 1 起。

`slide:N/shape:M`（第 N 张的第 M 个形状）也是合法的写法，`read_document`、`search_document` 认它；但分屏只定位、高亮到幻灯片这一级，`show_in_viewer` 的目标别带 `/shape:M`（带了会定位不到）。

路径用绝对路径最稳；相对路径按当前会话的项目目录解析。

## 用法

1. `open_document(path, at?)`：在右侧分屏打开演示文稿，返回每张幻灯片的标题大纲。讨论之前先打开。
2. `read_document(anchor, cursor?)`：读某一张或几张幻灯片上的文字。先读再答；内容长时按 `[more: … cursor N]` 续读，不要猜。
3. `search_document(path, query)`：在演示文稿里搜，返回幻灯片号和片段。
4. `show_in_viewer(targets, note?)`：把分屏滚动到那张幻灯片并高亮整张。只要回答涉及具体某几张就用它，比如指出两页上的数字对不上。`note` 写一句短话，显示在旁边。所有目标必须在同一份演示文稿里。
5. `get_view()`：用户正在看哪一张、选中了什么。用户说「这张」「这里」而没有给出位置时，调它。

**边做边看（铁律）**：不要攒到全部做完才交。用生成技能写出或修改了演示文稿，工具检测到文件落盘就会自动在右侧的文档面板打开（不用你再调）——用户什么时候看到，取决于你什么时候把文件写出来。先落一版能看的，之后每改一轮就再落盘一次；多页内容把已经写好的前几页先存出来，再接着往下做，不必停在半路等用户点头（用户的话要到这一轮结束才送得到）。用户要看一份现成的演示文稿、或面板正显示别的文档要切回这一份时用 `open_document`；要定位到某一张用 `show_in_viewer`。

## 注意

- 支持 .pptx，以及与它同构的 .pptm（启用宏的演示文稿）、.potx / .potm（模板）、.ppsx / .ppsm（放映）；分屏里只读显示，宏不会运行。旧格式 .ppt 不能直接打开：装了 LibreOffice（设置 → 外部依赖安装）时，用启动器转成 .pptx 再打开——`fc-python "${FC_SKILLS_DIR}/_shared/fc_libreoffice.py" run -- --convert-to pptx --outdir out 文件.pptx`；没装就请用户在 PowerPoint 里另存为 .pptx。
- 读到的是文字。图表里的数据、图片的内容读不出来；需要看画面时，装了 LibreOffice 才能把幻灯片转成图片：先用启动器转成 PDF（`… run -- --convert-to pdf --outdir out deck.pptx`），再用预置的 PyMuPDF 渲染——`fc-python -c "import fitz,sys; d=fitz.open(sys.argv[1]); d[int(sys.argv[2])-1].get_pixmap(dpi=110).save(sys.argv[3])" out/deck.pdf 3 slide3.png`。没装 LibreOffice 就如实告诉用户你看不到画面。
- 分屏里的排版接近、但不完全等于 PowerPoint；这台机器上没有的字体会被替换成相近的。评论细微的版式之前先确认，并说明差异可能来自渲染器。
- 分屏的定位和高亮只到幻灯片这一级；要指到某个形状，`quote` 给出那句话的原文，它会在这张幻灯片里被标出来，或者用文字说明它在画面上的位置。
- 不要把整份演示文稿的文字贴进对话；简短引用，用 `show_in_viewer` 指过去。
- 工具报「文档面板没有响应」时如实告诉用户（AI 会话页需要开着），不要反复重试。
