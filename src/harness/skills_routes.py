# -*- coding: utf-8 -*-
"""技能仓库的路由组（积木 2.0 批 3 从组装根 server.py 下沉回本域）。

- /api/skills/*    skills.sh 网页适配 + 安装/离线包/汉化/启停/更新检查
- /api/claude/version  Claude CLI 版本探测（60s 缓存）

实现全在 skills_repo / claude_conn（同域）。本模块只有路由与其私有校验辅助，
原文逐字搬运。蓝图不设 url_prefix，URL 与下沉前一致。
"""
import re as _sk_re
import subprocess
import threading
import time

from flask import Blueprint, jsonify, request

skills_bp = Blueprint("skills", __name__)


@skills_bp.route("/api/skills/registry")
def skills_registry():
    """榜单卡片（tab=top/trending/hot；q 内存过滤搜索）。
    顺手后台补齐英文 description（首屏卡片即时出，描述几秒后渐进可见）。
    a634：skills.sh 不可达自动切官方精选兜底，响应带 source 字段。"""
    from src.harness.skills_repo import registry, _desc_backfill
    rows, source = registry(request.args.get("tab", "top"),
                            request.args.get("q", ""))
    if rows is None:
        return jsonify({"ok": False,
                        "err": "skills.sh 与官方精选兜底均不可达（检查外网）"}), 502
    miss = [r["key"] for r in rows[:40] if not r.get("desc")]
    if miss:
        threading.Thread(target=_desc_backfill, args=(miss,), daemon=True).start()
    return jsonify({"ok": True, "rows": rows, "source": source})


@skills_bp.route("/api/skills/detail")
def skills_detail():
    """技能详情（raw 原文 + 汉化缓存命中）。"""
    from src.harness.skills_repo import detail
    p = _sk_parts(request.args)
    if not p:
        return jsonify({"ok": False, "err": "非法 owner/repo/skill"}), 400
    return jsonify({"ok": True, "detail": detail(*p)})


@skills_bp.route("/api/skills/installed")
def skills_installed():
    """本地已安装（user 级目录名身份 + disabled + sha + origin）。"""
    from src.harness.skills_repo import installed
    return jsonify({"ok": True, "skills": installed(request.args.get("cwd") or None)})


@skills_bp.route("/api/skills/install", methods=["POST"])
def skills_install():
    """安装技能到 ~/.claude/skills/。a634：源间哈希不一致默认拒装
    （integrity_conflict），用户确认后带 confirm_integrity=1 强制装。"""
    from src.harness.skills_repo import install
    d = request.get_json(force=True, silent=True) or {}
    p = _sk_parts(d)
    if not p:
        return jsonify({"ok": False, "err": "非法 owner/repo/skill"}), 400
    try:
        # a636（对抗审计 P0-2）：安全闸的布尔判定必须走白名单——原来是
        # `bool(d.get("confirm_integrity"))`，任何字符串（"false"/"0"）都是
        # True，脚本/AI/第三方只要传个字符串就能越过「源间不一致默认拒装」。
        _ci = d.get("confirm_integrity")
        _ci_ok = _ci is True or _ci == 1 or (
            isinstance(_ci, str) and _ci.strip().lower() in ("1", "true", "yes"))
        r = install(*p, scope=str(d.get("scope") or "user"),
                    confirm_integrity=_ci_ok)
    except Exception as e:   # 落盘意外（盘满/权限）不炸 500，如实回错
        return jsonify({"ok": False, "err": str(e)[:150]}), 500
    return jsonify(r), (200 if r.get("ok") else 502)


@skills_bp.route("/api/skills/source", methods=["GET", "POST"])
def skills_source():
    """技能下载源档位（a634）：auto=智能（探测可达排序）/ official=官方
    直连优先 / jsdelivr=镜像优先。GET 返回档位+选项；POST 保存即时生效。"""
    from src.harness import skills_repo as sr
    if request.method == "GET":
        return jsonify({"ok": True, "mode": sr.source_mode(),
                        "options": [
                            {"id": "auto", "name": "智能（探测可达排序）"},
                            {"id": "official", "name": "官方直连优先"},
                            {"id": "jsdelivr", "name": "jsDelivr 镜像优先"},
                        ]})
    d = request.get_json(force=True, silent=True) or {}
    # a636（对抗审计 P1-12）：保存失败必须如实回 500——原来无条件 ok:true，
    # 磁盘满/只读时前端弹「已切换，即时生效」，用户被明确误导。
    try:
        _ok, _err = sr.set_source_mode(str(d.get("mode") or "").strip())
    except ValueError as e:
        return jsonify({"ok": False, "err": str(e)}), 400
    except Exception as e:
        return jsonify({"ok": False, "err": "保存失败：%s" % e}), 500
    if not _ok:
        return jsonify({"ok": False, "err": "保存失败：%s" % _err}), 500
    return jsonify({"ok": True, "mode": sr.source_mode()})


@skills_bp.route("/api/skills/uninstall", methods=["POST"])
def skills_uninstall():
    """卸载 user 级技能。"""
    from src.harness.skills_repo import uninstall
    d = request.get_json(force=True, silent=True) or {}
    return jsonify(uninstall(str(d.get("skill") or "")))


@skills_bp.route("/api/skills/disable", methods=["POST"])
def skills_disable():
    """禁用/启用（目录改名 .disabled）。body: {skill, off}"""
    from src.harness.skills_repo import disable
    d = request.get_json(force=True, silent=True) or {}
    return jsonify(disable(str(d.get("skill") or ""), bool(d.get("off"))))


@skills_bp.route("/api/skills/check_updates", methods=["POST"])
def skills_check_updates():
    """更新检测：本工具装的 user 级技能逐个比对上游 SKILL.md sha。"""
    from src.harness.skills_repo import check_updates
    return jsonify({"ok": True, "updates": check_updates()})


@skills_bp.route("/api/skills/local_detail")
def skills_local_detail():
    """本地已安装技能详情（读本地 SKILL.md，不出网）。"""
    from src.harness.skills_repo import local_detail
    name = request.args.get("name", "").strip()
    if not name:
        return jsonify({"ok": False, "err": "name 为空"}), 400
    r = local_detail(name)
    return jsonify({"ok": not r.get("err"), **r}), (200 if not r.get("err") else 404)


@skills_bp.route("/api/skills/pack/export", methods=["POST"])
def skills_pack_export():
    """勾选技能导出离线包 zip（返回文件路径）。"""
    from src.harness.skills_repo import export_pack
    d = request.get_json(force=True, silent=True) or {}
    names = [str(n) for n in (d.get("names") or []) if str(n).strip()]
    if not names:
        return jsonify({"ok": False, "err": "未选择技能"}), 400
    ok, r = export_pack(names)
    return jsonify({"ok": ok, **({"path": r} if ok else {"err": r})})


@skills_bp.route("/api/skills/pack/inspect", methods=["POST"])
def skills_pack_inspect():
    """导入第一步：上传 zip → 暂存 + 清单预览 + 冲突检测。"""
    from src.harness.skills_repo import pack_inspect
    r, err = pack_inspect(request.files.get("file"))
    if err:
        return jsonify({"ok": False, "err": err}), 400
    return jsonify({"ok": True, **r})


@skills_bp.route("/api/skills/pack/apply", methods=["POST"])
def skills_pack_apply():
    """导入第二步：按 token 从暂存包落盘。body: {token, names, overwrite}"""
    from src.harness.skills_repo import pack_apply
    d = request.get_json(force=True, silent=True) or {}
    return jsonify(pack_apply(str(d.get("token") or ""),
                              [str(n) for n in (d.get("names") or [])],
                              bool(d.get("overwrite"))))


@skills_bp.route("/api/skills/translate", methods=["POST"])
def skills_translate():
    """汉化：kind=meta 批量元数据 / kind=body 单篇正文 / kind=search 中文搜索词
    →英文关键词（缓存优先，轻主力模型）。"""
    from src.harness.skills_repo import (translate_meta, translate_body, _raw_skill_md,
                              _llm, _zh_key, _zh_load, _zh_save, light_model)
    d = request.get_json(force=True, silent=True) or {}
    kind = d.get("kind")
    if kind == "search":
        q = str(d.get("q") or "").strip()[:60]
        if not q:
            return jsonify({"ok": False, "err": "q 为空"}), 400
        key = _zh_key("search:", q)
        hit = _zh_load(key)
        if hit:
            return jsonify({"ok": True, "en": hit.get("en")})
        text, err = _llm("你是搜索词翻译引擎。把中文搜索词译成 1-3 个英文关键词"
                         "（小写、空格分隔），用于在英文技能库里搜索。只输出英文关键词。",
                         q, max_tokens=64)
        en = (text or "").strip().lower().split("\n")[0].strip() if not err else ""
        if not en:
            return jsonify({"ok": False, "err": err or "翻译失败"}), 502
        _zh_save(key, {"en": en[:80], "ts": int(time.time())})
        return jsonify({"ok": True, "en": en[:80]})
    if kind == "meta":
        items = [{"key": str(i.get("key") or ""), "name": str(i.get("name") or ""),
                  "desc": str(i.get("desc") or "")}
                 for i in (d.get("items") or []) if isinstance(i, dict) and i.get("key")]
        if not items or len(items) > 40:
            return jsonify({"ok": False, "err": "items 为空或超限"}), 400
        return jsonify({"ok": True, "map": translate_meta(items)})
    if kind == "body":
        # v3.5.310：本地已安装技能（body: {local: name}）——读本地 SKILL.md，
        # 不出网；缓存键与远端同构（内容 hash），skills.sh 装的技能两路共享译文
        local_name = str(d.get("local") or "").strip()
        if local_name:
            from src.harness.skills_repo import local_detail as _ld
            md = (_ld(local_name) or {}).get("md")
            if not md:
                return jsonify({"ok": False, "err": "本地 SKILL.md 读取失败"}), 404
        else:
            p = _sk_parts(d)
            if not p:
                return jsonify({"ok": False, "err": "非法 owner/repo/skill"}), 400
            md = _raw_skill_md(*p)   # 直取原文（不走 detail——不烧 contents 限额，全审建议3）
        if not md:
            return jsonify({"ok": False, "err": "SKILL.md 拉取失败"}), 502
        hit = _zh_load(_zh_key("body:", md))
        if hit:
            return jsonify({"ok": True, "body_zh": hit.get("body_zh"), "cached": True})
        r, err = translate_body(md)
        if err:
            return jsonify({"ok": False, "err": err}), 502
        return jsonify({"ok": True, **r})
    return jsonify({"ok": False, "err": "kind 必须是 meta/body"}), 400


@skills_bp.route("/api/skills/status")
def skills_status():
    """状态条：轻主力模型名 + 数据源可达性。"""
    from src.harness.skills_repo import status
    return jsonify({"ok": True, **status()})


# ---- Claude 实时版本（v2.27：Claude 按钮 hover 显示当前 CLI 版本）----
# 这里原有 /api/claude/sessions、/api/claude/skills、/api/claude/transcript、
# /api/claude/note、/api/claude/status 与 /api/claude_theme 六个路由：都是 CLI 终端
# 连接与终端助手「Claude」页签专用的（会话列表、备注、状态聚合、换肤通知）。2026-12-01
# 用户令，那一整套退役，路由一并去掉。会话记录的扫描与导出本身还在
# （claude_sessions.py）——harness 的技能列表与会话导出在用；顶栏悬浮版本的
# /api/claude/version 也留着。
_claude_ver_cache = {"ver": None, "at": 0.0}

@skills_bp.route("/api/claude/version")
def claude_version():
    """真跑 `claude --version` 取当前 CLI 版本。缓存 60s——版本不会秒变，
    但升级/换渠道后最多一分钟内 hover 即见新版本（实时性够且不狂拉子进程）。"""
    import time as _t
    from src.harness.claude_conn import _resolve_claude_exe
    if _t.time() - _claude_ver_cache["at"] > 60 or not _claude_ver_cache["ver"]:
        exe, is_shim = _resolve_claude_exe()
        argv = (["cmd.exe", "/c", exe] if is_shim else [exe]) + ["--version"]
        try:
            r = subprocess.run(argv, capture_output=True, timeout=30,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = (r.stdout or r.stderr or "").decode("utf-8", errors="replace").strip()
            _claude_ver_cache["ver"] = out.splitlines()[0] if out else ""
            _claude_ver_cache["at"] = _t.time()
        except Exception:
            pass
    return jsonify({"ok": bool(_claude_ver_cache["ver"]),
                    "version": _claude_ver_cache["ver"] or ""})


_SK_NAME_RE = _sk_re.compile(r"[A-Za-z0-9_.\-]{1,120}\Z")   # 防御纵深（全审建议7）


def _sk_parts(d):
    """owner/repo/skill 三元组校验（白名单外的直接拒绝）。"""
    vals = tuple(str(d.get(k) or "") for k in ("owner", "repo", "skill"))
    if not all(_SK_NAME_RE.match(v) for v in vals):
        return None
    return vals
