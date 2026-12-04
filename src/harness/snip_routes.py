# -*- coding: utf-8 -*-
"""内置截图的路由组（积木 2.0 批 3 从组装根 server.py 下沉回本域）。

- /api/snip/*  抓屏 / 底图 / 窗口识别 / 触发截图 / 标注保存（Electron 覆盖窗链路）

实现全在 harness.snip（同域）。本模块只有路由，原文逐字搬运。
蓝图不设 url_prefix，URL 与下沉前一致。
"""
import os

from flask import Blueprint, jsonify, request

from src.app_state import _broadcast_to_ai

snip_bp = Blueprint("snip", __name__)


@snip_bp.route("/api/snip/img")
def snip_img():
    """内置截图底图：TEMP 一次性文件，DPI 子进程抓屏产出。

    Electron 覆盖页按自身实测视口传 x/y/w/h 裁剪（多显示器/混合 DPI 必需）。
    裁剪一律回 BMP——PNG 编码全屏要 1~2s（P4 首版实锤：底图迟迟不到 =
    全屏黑罩），BMP 免压缩仅像素拷贝，localhost 传输差量可忽略。
    no-store：每次截图都是新图，绝不能吃缓存。
    """
    import src.harness.snip as _snip
    import time as _t
    for _ in range(15):
        if os.path.isfile(_snip._TMP_BMP):
            break
        _t.sleep(0.2)
    if not os.path.isfile(_snip._TMP_BMP):
        return "no image", 404
    crop = []
    for k in ("x", "y", "w", "h"):
        try:
            crop.append(int(request.args.get(k)))
        except (TypeError, ValueError):
            crop = []
            break
    if len(crop) == 4 and crop[2] > 0 and crop[3] > 0:
        try:
            import io as _io
            from PIL import Image
            x, y, w, h = crop
            im = Image.open(_snip._TMP_BMP).convert("RGB").crop((x, y, x + w, y + h))
            buf = _io.BytesIO()
            im.save(buf, format="BMP")
            return buf.getvalue(), 200, {"Content-Type": "image/bmp",
                                         "Cache-Control": "no-store, max-age=0"}
        except Exception:
            pass   # 裁剪失败回落整张 BMP（至少不黑屏）
    with open(_snip._TMP_BMP, "rb") as f:
        data = f.read()
    return data, 200, {"Content-Type": "image/bmp",
                       "Cache-Control": "no-store, max-age=0"}


@snip_bp.route("/api/snip/geo")
def snip_geo():
    """抓屏子进程落盘的虚拟桌面物理矩形（Electron 裁剪换算用）。"""
    import src.harness.snip as _snip
    g = _snip.read_geo()
    return jsonify({"ok": bool(g), "geo": g})


@snip_bp.route("/api/snip/hittest")
def snip_hittest():
    """QQ/微信同款 hover 窗口识别：物理坐标 (x,y) 处目标窗口的可见矩形。

    覆盖页 mousemove 节流轮询本接口（~30Hz，localhost 往返 1~2ms），
    命中即画高亮框；点击由前端合成拖拽选区。skip=覆盖窗句柄（逗号分隔，
    壳经 preload 提供）——不排除则永远命中盖全屏的自己。
    """
    import src.harness.snip as _snip
    try:
        x = int(request.args.get("x", ""))
        y = int(request.args.get("y", ""))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "err": "x/y 参数无效"}), 400
    rect = _snip.window_at_point(x, y, (request.args.get("skip") or "").split(","))
    return jsonify({"ok": rect is not None, "rect": rect})


@snip_bp.route("/api/snip/grab", methods=["POST"])
def snip_grab():
    """抓屏（v2.3.12）：DPI 子进程全屏截图落 TEMP（/api/snip/img 的数据源，
    独立截图窗页面加载用）。"""
    import src.harness.snip as _snip
    return jsonify({"ok": bool(_snip.grab())})


@snip_bp.route("/api/snip/start", methods=["POST"])
def snip_start():
    """触发截图：抓屏 → SSE snip_open → Electron 壳建覆盖窗（P4 迁移）。
    完成/另存走壳 IPC，保存结果经 /api/snip/save + SSE snip_done 回前端。"""
    import src.harness.snip as _snip
    try:
        port = int((request.host or "").rsplit(":", 1)[-1])
    except Exception:
        port = 80
    ok, info = _snip.launch_window(port)
    return jsonify({"ok": ok, "info": info})


@snip_bp.route("/api/snip/save", methods=["POST"])
def snip_save():
    """标注完成：{data_url} → 落 harness_uploads + 复制剪贴板 → SSE
    snip_done 让主窗挂附件（Electron 覆盖窗完成/另存路径共用）。"""
    import src.harness.snip as _snip
    data = request.get_json(force=True, silent=True) or {}
    ok, r = _snip.save_png(data.get("data_url") or "")
    if ok:
        try:
            _broadcast_to_ai({"kind": "ui_action", "action": "snip_done",
                              "path": r})
        except Exception:
            pass
    return jsonify({"ok": ok, "path": r if ok else None, "err": None if ok else r})
