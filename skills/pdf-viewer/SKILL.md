---
name: pdf-viewer
description: 和用户一起看 PDF 文档时用。用户想打开、阅读、检查当前项目里的 PDF，提到 PDF 里选中的或引用的某处，或者要检查刚生成的 PDF。文档显示在 AI 会话右侧的文档分屏里。
---

# PDF 文档分屏

把 PDF 显示在 AI 会话右侧的文档分屏里给用户看；你通过工具读同一份文件，并把用户的视线带到具体位置。**分屏是只读的**：不要声称通过它改了文件。要生成或修改 PDF，或者要提取内容另作他用，用 `fc-pdf` 技能。

## 位置（锚点）

每个位置写成 `路径#位置`：`page:N`（第 N 页）或 `page:N-M`（连续几页），例如 `D:\docs\paper.pdf#page:5`、`paper.pdf#page:2-4`。不带 `#位置` 就是整份文档。页码从 1 起。只用工具返回过的位置，或者按这个写法能解析的；`read_document` 的每一块前面都带着它的页码。

路径用绝对路径最稳；相对路径按当前会话的项目目录解析。

## 用法

1. `open_document(path, at?)`：在右侧分屏打开文档，返回大纲（PDF 书签）和可用的位置写法。讨论之前先打开。
2. `read_document(anchor, cursor?)`：读某一页或几页的文字。先读再答；内容长时按返回里的 `[more: … cursor N]` 续读，不要猜。
3. `search_document(path, query)`：在文档里搜，返回页码和片段。
4. `show_in_viewer(targets, note?)`：把分屏滚动到目标页并高亮。`quote` 给的是该页里的原文时，会把那句话标出来，而不是整页。`note` 写一句短话，显示在高亮旁边。所有目标必须在同一份文档里。
5. `get_view()`：用户正在看哪一页、选中了什么。用户说「这里」「这页」「选中的这部分」而没有给出位置时，调它。

用 `fc-pdf` 技能生成了文档之后，用 `open_document` 打开，让用户能和你一起看结果。

## 注意

- 文字是从 PDF 的文字层提取的。扫描件（没有文字层）读不出内容，`read_document` 会提示这一页没有可提取的文字；需要看画面时用预置的 PyMuPDF 把页渲染成图片（不需要 Poppler）——`fc-python -c "import fitz,sys; d=fitz.open(sys.argv[1]); d[int(sys.argv[2])-1].get_pixmap(dpi=110).save(sys.argv[3])" paper.pdf 3 page3.png`。
- 分屏里看到的就是 PDF 的真实版式。涉及图表、公式的含义时，不要只凭提取出的文字下结论。
- 不要把整份文档贴进对话；简短引用，用 `show_in_viewer` 指过去。
- 工具报「文档面板没有响应」时如实告诉用户（AI 会话页需要开着），不要反复重试。
