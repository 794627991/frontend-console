# -*- coding: utf-8 -*-
"""给测试建「够起一个页面」的前端副本。

拷 web/js 与指定的页面，再把页面 importmap 里登记的文件一并带上。入口模块图静态依赖 react 这类裸名
（web/js/main.js → harness/v4main.js → flow/convhost.js），全靠 importmap 解析到 /vendor/…；副本里没有
这些文件，入口模块图就加载失败、页面永远不就绪——报出来是「headless 页面未就绪」，看着像浏览器起不来，
其实是副本缺件。importmap 从被拷的那份页面里现读（页面会请求什么就带什么），这里不手抄一份清单。
"""
import json
import os
import re
import shutil

_IM = re.compile(r'<script\s+type="importmap"[^>]*>([\s\S]*?)</script>')


def importmap_files(page):
    """页面 importmap 里登记的文件：相对工程根的路径，去掉开头的斜杠。页面没有 importmap 就是空表。"""
    with open(page, encoding="utf-8-sig") as f:
        html = f.read()
    m = _IM.search(html)
    if not m:
        return []
    vals = json.loads(m.group(1)).get("imports", {}).values()
    bad = [v for v in vals if not isinstance(v, str) or not v.startswith("/")]
    if bad:
        raise ValueError("入口页 importmap 里有不是站内绝对路径的条目，这里不会带：%r" % bad)
    return sorted({v.lstrip("/") for v in vals})


def copy_web(dst, root, pages=("index.html",)):
    """把 root 的前端拷到 dst：web/js、pages（web/ 下的页面）、页面 importmap 指到的文件。
    返回带上的 importmap 文件（相对工程根）。"""
    web = os.path.join(root, "web")
    os.makedirs(os.path.join(str(dst), "web"))
    shutil.copytree(os.path.join(web, "js"), os.path.join(str(dst), "web", "js"))
    taken = set()
    for name in pages:
        shutil.copy2(os.path.join(web, name), os.path.join(str(dst), "web", name))
        for rel in importmap_files(os.path.join(web, name)):
            if rel in taken:
                continue
            out = os.path.join(str(dst), *rel.split("/"))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copy2(os.path.join(root, *rel.split("/")), out)
            taken.add(rel)
    return sorted(taken)
