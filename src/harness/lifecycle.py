# -*- coding: utf-8 -*-
"""会话生命周期：闲置回收 GC 循环、按 sid 复活会话对象、子代理 watcher 启动。"""
import threading
import time
import logging
log = logging.getLogger(__name__)
from .consts import _IDLE_KILL_S, _sessions, _sessions_lock
from .meta import _meta, _meta_load
from .session import HarnessSession, sweep_launch_files, store_ctx_used
from .zcode_store import ZCODE


_gc_started = False


def _get_or_create(sid):
    """按 sid 取会话对象（内存没有就从元数据重建——复活路径）。"""
    with _sessions_lock:
        s = _sessions.get(sid)
        if s:
            return s
        _meta_load()
        m = _meta.get(sid)
        if not m:
            return None
        s = HarnessSession(m["sid"], cwd=m.get("cwd"), model=m.get("model"),
                           session_id=m.get("session_id"), title=m.get("title", ""),
                           name=m.get("name"), permission=m.get("permission"),
                           think=m.get("think"), lineage=m.get("lineage"),
                           engine=m.get("engine"), migrated_at=m.get("migrated_at"),
                           migrated_dropped=m.get("migrated_dropped"), migrated_cut=m.get("migrated_cut"))
        s.created = m.get("created") or s.created
        s.last_active = m.get("last_active") or s.last_active
        s.live_model = m.get("live_model") or None   # 实报模型跨重启保留
        s.scheme = m.get("scheme") or None           # 方案名跨 GC/重启保留
        s.conn = m.get("conn") or None               # 多方案并存：会话的模型属于哪个方案
        # 进程启动时的网关配置指纹跨重建保留（否则热更判定失效，
        # 重建出来的进程揣旧 token 打新网关）。值=16 位 sha256 摘要字符串；
        # 旧版本元数据里可能存过 list（早期实现），一并兼容为 None 重算
        s._env_fp = m.get("env_fp") if isinstance(m.get("env_fp"), str) else None
        # 模型来源随元数据恢复（"user" = 用户手选，同方案改配置时不强切）
        s.model_origin = m.get("model_origin") or None
        # 上下文被整体换过的时刻随元数据恢复——不带它的话，重建出来的对象只认压缩边界行
        _cra = m.get("ctx_reset_at")
        s.ctx_reset_at = int(_cra) if isinstance(_cra, int) and _cra > 0 else 0
        # 基座会话的容量读数在会话库里，不随对象重建丢——重建时先垫上，会话卡的预警不用等下一次请求
        if s.engine == ZCODE:
            s.ctx_used_live = store_ctx_used(s)
        # Agent Teams：团队开关与成员身份跨 GC/重启恢复——成员会话被回收后重建的
        # 对象靠 team_root 认回负责人，否则它下次起进程就成了「开了团队的负责人」
        s.team = bool(m.get("team", True))
        s.team_locked = bool(m.get("team_locked"))
        s.team_root = m.get("team_root") or None
        s.team_name = m.get("team_name") or None
        s.team_archetype = m.get("team_archetype") or None
        if s.team_locked:
            s.team = False
        if s.team_root:
            s.team = True
        # 事件序号与代际一起续——GC 重建不是日志重写，
        # epoch 不变，前端旧 base 仍可 resume；无 epoch 的旧 meta（升级前
        # 落盘）→ restore 内部换新代，前端旧水位作废走一次 snapshot 重建
        s.log.restore(m.get("epoch"), m.get("seq"), m.get("wseq"))
        # durable 输入账本跨 GC/重启恢复——挂起条目在新对象
        # 里续命，回合终结泵自然接手；世代号一并续（rewind 作废判定不因重建
        # 失忆）。条目结构向后兼容（无 id 的旧数据丢弃）
        s._inbox = [dict(e) for e in (m.get("inbox") or []) if isinstance(e, dict)]
        s._gen = int(m.get("gen") or 0)
        _sessions[sid] = s
        # monitor 常驻线程随重建拉起——孤儿 hold 对账挂在 _bg_monitor 巡检
        # 里，而 ensure 的唯一调用点在 bg 登记路径（重启后的孤儿会话在新进程
        # 里没跑过带后台任务的回合=无线程=30s 自行对账落空）。重建即拉起，
        # 孤儿 30s 内自动解锁成真。
        try:
            s._bg_monitor_ensure()
        except Exception:
            pass
        return s

def _idle_reap_sessions(objs, now):
    """活进程闲置超阈 kill（元数据/缓冲保留）。后台任务（子代理 / 后台命令）在飞的
    不回收：进程一死它们全陪葬。busy 只反映主对话，后台命令是 fire-and-forget 不锁
    busy——光看 busy 会把「后台还在干活」的会话当闲置杀掉（用户实锤「长后台任务
    跑不完就被回收杀掉」）。表泄漏的兜底：进程死亡路径 bg_in_flight_clear 会清表，
    到不了「进程死了还判在飞」。抽出来是为能直接测（_gc_loop 是死循环）。"""
    for s in objs:
        if s.alive and not s.busy and not s.bg_busy() \
                and (now - s.last_active) > _IDLE_KILL_S * 1000:
            s.kill_proc()


def _gc_loop():
    """闲置回收：活进程闲置超阈 kill（元数据/缓冲保留）。60s 一轮，daemon。
    内存批（用户定调「可点开 ≠ 永久驻留」）：闲置会话的三份重缓冲在此
    延迟回收——① v4 投影 feed（v4hub.v4_reap_idle，无订阅者 + 宽限无
    落账才收，重开走既有冷建链）② readmodel 事实表（真源=磁盘，下次
    /agents 冷重建——冷查询设计本义，跨会话不再累积全文）。"""
    # 起线程先扫一遍：上次进程被强杀 / 崩溃时留在数据目录里的启动文件（里面是密钥或
    # 入口令牌）。只删本进程起跑之前就在的，与本进程刚起的会话不冲突（session.sweep_
    # launch_files）。线程在第一次有会话时才起，不占 worker 的启动关键路径
    try:
        _n = sweep_launch_files()
        if _n:
            log.info("清掉上次运行留下的启动文件 %d 个", _n)
    except Exception:
        pass
    while True:
        time.sleep(60)
        try:
            now = int(time.time() * 1000)
            with _sessions_lock:
                objs = list(_sessions.values())
            _idle_reap_sessions(objs, now)
            # ① v4 feed 闲置回收（订阅者在场/活跃 feed 恒受保护）
            try:
                from . import v4hub
                v4hub.v4_reap_idle()
            except Exception:
                pass
            # ② readmodel：进程已死或不活、且不再 busy 的会话回收，另加
            # 新鲜度护栏（用户停留查看已结束会话的目录时，
            # /agents 轮询还在打 model——刚刷过的（<10 分钟）不收，防
            # 「每 60s 丢一次缓存→下轮轮询全量重扫 55MB」的循环；
            # 真闲置的模型无人刷，照收不误）
            try:
                from .subagent_readmodel import _models, _models_lock
                _now_s = time.time()
                with _models_lock:
                    for s in objs:
                        if s.busy or s.alive:
                            continue
                        _sid = getattr(s, "sid", None)
                        _m = _models.get(_sid)
                        if _m is not None and _now_s - getattr(
                                _m, "_last_refresh_at", 0.0) < 600.0:
                            continue
                        _models.pop(_sid, None)
            except Exception:
                pass
        except Exception:
            pass


def _ensure_gc():
    global _gc_started
    if not _gc_started:
        _gc_started = True
        threading.Thread(target=_gc_loop, daemon=True).start()
        try:
            from .subagent_watch import ensure_started as _sub_watch_start
            _sub_watch_start()   # 子代理转写 watcher（delta 推送，ZCode subscribe 对位）
        except Exception:
            pass
