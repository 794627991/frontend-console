# -*- coding: utf-8 -*-
"""Claude Proxy 合入模块（原 D:/AI/proxy 独立工具，tkinter 版去 GUI 平移）。

链路：Claude Code → 18788(billion-context 压缩，/bili/ URL 前缀代理) → 37349(重试代理) → 上游网关
（a201 前：8787 headroom 压缩，已退役——用户拍板"headroom 实际根本不用了，直接顶掉"）

组件（全部从 claude_proxy_gui_headroom.pyw 平移，去 tkinter）：
- BaseUrlManager     读写 ~/.claude/settings*.json 的 ANTHROPIC_BASE_URL（原子写原样保留）
- ProxyController    重试代理生命周期（core.create_server + daemon 线程）
- BiliController billion-context 压缩层子进程托管（18788；a201 前为 headroom 8787）
- （本模块只管重试代理与压缩层）
- proxy_bp           Flask 蓝图：/api/proxy/* 给前端面板
- 状态/操作供 Electron 托盘菜单直接 fetch（旧自绘托盘菜单已随 P4 退役）

退出三件套（必须完整，生产验证过的保命逻辑）：
- 退出回滚 base_url（autoswitched 标记，只有工具自己改写过才回滚）
- atexit 兜底回滚（Ctrl-C/kill 等 _quit 没走的路径）
- 启动自愈（上次强杀后 base_url 卡代理地址 → 切回直连）
"""
import atexit
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import threading
import time
from urllib.parse import urlsplit

from flask import Blueprint, jsonify, request, Response

from . import proxy_core as core
from src.app_state import BASE_DIR, DATA_DIR
from src.core import capability as _cap

log = logging.getLogger("claude_proxy")


def _notify_mirror(name):
    """a602：数据目录下的凭据/状态小文件落盘后通知 home 镜像（触发式）。"""
    try:
        import src.app_state as _st
        _st.notify_user_file_written(name)
    except Exception:
        pass


def _replace_retry(src, dst):
    """换名带重试（a602 起就有；原先失败后还会裸调 os.replace 再试一次）。备份镜像
    读文件、安全软件扫描刚写完的 tmp，都会让 os.replace 短暂报 WinError 5——委托
    app_state.replace_retry 的带上界模式。写的是 settings.json 这类配置，丢一次就是
    旧配置 / 半截文件。"""
    import src.app_state as _st
    _st.replace_retry(src, dst, budget=_st.REPLACE_WAIT)

# ---- 常量（GUI:73-233 平移）----
# v2.26 去写死：直连地址/转发上游不再是常量——真源是用户 API 配置的 BASE_URL
# （settings.json env.ANTHROPIC_BASE_URL 的非代理值）。切代理前记忆并持久化到
# proxy_state.json，停止/退出/启动自愈恢复记忆值；代理入口 = 本地端口 + 直连
# 地址的路径（转发路径原样透传，只换 host:port，两边天然对齐）。
# _default_direct_url() 仅在记忆与当前值都拿不到时兜底。
# v4.0.0-a201：压缩层换代——headroom（headroom-ai，8787）退役，换
# billion-context（bili，模型驱动分层压缩，https://github.com/ranxianglei/
# billion-context，MIT+署名条款：产品须可见标注）。链路不变思路：
# Claude Code → bili(18788，/bili/ URL 前缀代理) → 37349(重试代理) → 上游网关。
# base_url = PROXY_URL（bili 入口+/bili/+retry 绝对 URL——bili 是 URL 前缀
# 模式，上游编在地址里，不经环境变量）
def _bili_url():
    """bili 入口 base_url：/bili/ 前缀 + 重试代理【完整地址含网关路径】。
    对抗审 a206A P0 实锤（echo 探针实证）：bili 对 /bili/<upstream> 之后
    的路径逐字透传不补前缀——原常量裸写 37349 丢了 /v3/anthropic/model，
    CC 请求会打到网关的 HTML 页（API 全量不可用）。且上游随方案切换可
    变，必须函数化（_retry_url 运行时求值），不能是模块级常量"""
    return "http://127.0.0.1:%d/bili/%s" % (BILI_PORT, _retry_url())


def _default_direct_url():
    """直连的兜底 base_url（_direct_url 的第 ④ 级）：模型网关（可裁剪域的 gateway
    模块）在就是它；不在（对外发行版）时是 Claude 官方端点——与 harness 的
    claude_default.default_base_url 同一口径。网关地址不写死在本模块：它是发行版
    开关要裁掉的东西。本模块跑在 worker，查表在函数内。"""
    gw = _cap.lookup("lanzi", "gateway")
    return gw.BASE_URL if gw else core.PUBLIC_BASE_URL


LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 37349

BILI_PORT = 18788
# 外联铁闸（内网部署）：bili 默认每 3 分钟查 npm 自动更新 + advisory 轮询
# （命中缺陷版本会强制安装）——环境变量注入硬关，只跑锁定安装版
BILI_ENV_LOCKDOWN = {"ACP_AUTO_UPDATE": "0", "BILI_ADVISORY_CHECK": "0",
                      "BILI_RELEASE_NOTES_CHECK": "0"}   # 第三轮询器（对抗审 a206A 补）
BILI_READY_TIMEOUT = 90

# 模式：on/off 两档（headroom 的 full/light 档随其退役——bili 阈值体系
# 用默认值：50K 增长软提醒 / 75% 强制压缩 / 95% 紧急截断工具输出）
BILI_MODES = {
    "on":  {"label": "开启压缩（billion-context 分层压缩）", "env": {}},
    "off": {"label": "关闭压缩（bili 不启动）", "env": None},
}
# headroom 时代旧模式文件的迁移映射（full/light→on；旧文件读到即迁移）
_BILI_MODE_FROM_HR = {"full": "on", "light": "on", "off": "off"}

CLAUDE_DIR = os.path.join(os.path.expanduser("~"), ".claude")
BILI_MODE_PATH = os.path.join(CLAUDE_DIR, "bili_mode.json")
_HR_MODE_PATH_LEGACY = os.path.join(CLAUDE_DIR, "headroom_mode.json")
CLAUDE_SETTINGS_PATHS = (
    os.path.join(CLAUDE_DIR, "settings.local.json"),
    os.path.join(CLAUDE_DIR, "settings.json"),
)

try:
    from PIL import Image, ImageDraw, ImageFont   # 托盘图标绘制（原生 Win32 托盘不吃 PIL，仅保留其他用途）
except Exception:
    pass


def _fnum(n):
    """数字缩写（GUI fnum 平移）：12345 → 12.3k"""
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "-"
    if n >= 1e8:
        return "%.0f" % n
    if n >= 1e4:
        return "%.1fW" % (n / 1e4)
    if n >= 1e3:
        return "%.1fk" % (n / 1e3)
    if n == int(n):
        return "%d" % int(n)
    return "%.1f" % n


# ---- BaseUrlManager（GUI:330-396 原样，纯文件操作零 GUI）---------------
class BaseUrlManager:
    """读写 ~/.claude/settings*.json 的 env.ANTHROPIC_BASE_URL。
    只动 ANTHROPIC_BASE_URL 一个字段，其余一概不碰。
    原子写 + 撞锁重试（重试前重读磁盘合并，防 stale 快照覆盖并发改动）。"""

    def read_current_url(self):
        for path in CLAUDE_SETTINGS_PATHS:
            if not os.path.exists(path):
                continue
            try:
                with open(path, encoding="utf-8") as f:
                    d = json.load(f)
                env = d.get("env")
                url = env.get("ANTHROPIC_BASE_URL") if isinstance(env, dict) else None
                if url:
                    return url
            except (ValueError, OSError, AttributeError):
                continue
        return None

    def apply(self, target):
        changed, skipped = [], []
        # a238 P2-1（第5轮A3）：apply 全程持 switch_lock（RLock，re_point 重入
        # 安全）——「读文件→改字段→整份 os.replace」与 claude_profiles_apply 的
        # 整份写回交错时，基于旧内容合并的 JSON 会把新方案的 token/模型映射
        # 静默顶回旧值（六处调用点单独加锁不如这一处收口）
        with _switch_lock:
            for path in CLAUDE_SETTINGS_PATHS:
                if not os.path.exists(path):
                    continue
                try:
                    with open(path, encoding="utf-8") as f:
                        d = json.load(f)
                except (ValueError, OSError, AttributeError) as e:
                    log.warning("读取 %s 失败，跳过: %s", path, e)
                    continue
                env = d.get("env")
                old = env.get("ANTHROPIC_BASE_URL") if isinstance(env, dict) else None
                if old == target:
                    # 对抗审 a206A P2：base_url 已就位仍要校正 DISABLE_AUTO_
                    # COMPACT（外部工具/手改 settings 丢键时自愈）——原样 continue
                    # 会把缺键永远留在那
                    if isinstance(env, dict):
                        want = "/bili/" in target
                        has = env.get("DISABLE_AUTO_COMPACT") == "1"
                        if want != has:
                            if want:
                                env["DISABLE_AUTO_COMPACT"] = "1"
                            else:
                                env.pop("DISABLE_AUTO_COMPACT", None)
                            tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
                            try:
                                with open(tmp, "w", encoding="utf-8") as f:
                                    json.dump(d, f, indent=2, ensure_ascii=False)
                                    f.write(chr(10))
                                _replace_retry(tmp, path)
                            except OSError:
                                pass
                    skipped.append(os.path.basename(path))
                    continue
                d.setdefault("env", {})["ANTHROPIC_BASE_URL"] = target
                # bili 独占压缩联动（a201）：base_url 指向 bili（/bili/ 前缀）时写
                # DISABLE_AUTO_COMPACT=1 关掉 Claude Code 自带自动压缩（bili 分层
                # 压缩接管，两者叠加会互相打断前缀缓存）；切走（off/直连/回滚）
                # 自动移除——所有切换路径（start/stop/mode/自愈）都过 apply，单点收口
                if "/bili/" in target:
                    d["env"]["DISABLE_AUTO_COMPACT"] = "1"
                else:
                    d["env"].pop("DISABLE_AUTO_COMPACT", None)
                # P1-7（a116）：tmp 名进程+线程唯一——跨进程并发写同一配置
                # 文件时共用 path+".tmp" 会互相覆盖成半截 JSON
                tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
                for attempt in range(3):
                    try:
                        if attempt > 0:
                            with open(path, encoding="utf-8") as f:
                                d = json.load(f)
                            d.setdefault("env", {})["ANTHROPIC_BASE_URL"] = target
                            if "/bili/" in target:
                                d["env"]["DISABLE_AUTO_COMPACT"] = "1"
                            else:
                                d["env"].pop("DISABLE_AUTO_COMPACT", None)
                        with open(tmp, "w", encoding="utf-8") as f:
                            json.dump(d, f, indent=2, ensure_ascii=False)
                            f.write("\n")
                        _replace_retry(tmp, path)
                        changed.append("%s: %s -> %s" % (os.path.basename(path), old, target))
                        break
                    except OSError:
                        time.sleep(0.2)
        return changed, skipped


# ---- 直连地址：记忆 / 求值（v2.26 去写死核心）---------------------------
PROXY_STATE_PATH = os.path.join(DATA_DIR, "proxy_state.json")
# 对抗审 a206A P2：8787 保留识别（headroom 时代残留的 base_url 需被
# 自愈/回滚清理，且防 _direct_url 把死 8787 当直连真源毒化记忆）——
# 只作识别，不再监听
_OWN_PROXY_HOSTS = ("127.0.0.1", "localhost")
_OWN_PROXY_PORTS = (37349, 18788, 8787)


def _is_own_proxy_url(url):
    """base_url 是否指向自家代理入口（37349 重试代理 / 18788 bili / 8787 旧 headroom）。
    按主机 + 端口判，不按字符串前缀：前缀匹配认不出用户手写的 localhost 地址（它会被
    当成直连真源记住，停代理后恢复到一个死入口），又会把 373490 这种只是开头相同的
    端口误认成自家的（收尾审计 2026-12-06）。与 harness/launch_cfg._is_own_proxy
    同口径（tests/test_proxy_route.py 钉着两边一致）。"""
    try:
        u = urlsplit(str(url or ""))
        return (u.scheme == "http" and u.hostname in _OWN_PROXY_HOSTS
                and u.port in _OWN_PROXY_PORTS)
    except ValueError:          # 端口越界这类坏地址
        return False


_saved_direct = None    # proxy_state.json 的进程内镜像（None=未读过盘）


def _load_saved_direct():
    global _saved_direct
    if _saved_direct is None:
        try:
            with open(PROXY_STATE_PATH, encoding="utf-8") as f:
                u = (json.load(f) or {}).get("direct_url") or None
            if _is_own_proxy_url(u):
                u = None   # 脏数据防御：记忆里存了代理入口会让自愈写回代理地址
            _saved_direct = u
        except (ValueError, OSError):
            _saved_direct = None
    return _saved_direct


_state_lock = threading.RLock()   # proxy_state.json 的读-改-写串行（见 _write_proxy_state）


def _write_proxy_state(**fields):
    """往 proxy_state.json 并入几个键（其余键原样保留），原子写。
    这个文件存三样：直连地址的记忆、按方案路由的入口令牌、用户手动停过代理的标记。
    原先记忆一次直连就整份覆盖成 {"direct_url": …}——那样每切一次代理，令牌就被抹掉，
    所有会话手里的入口令牌随之失效。读不出来（半截 / 被占用）当空文件：这里只是状态
    记忆，不是配置。读-改-写整段持锁（对抗审计 2026-12-06 NET-P3）：两个线程同时并入
    不同的键，后写的会拿它读到的旧快照把先写的那个键盖掉。"""
    with _state_lock:
        try:
            with open(PROXY_STATE_PATH, encoding="utf-8") as f:
                d = json.load(f)
            if not isinstance(d, dict):
                d = {}
        except (ValueError, OSError):
            d = {}
        d.update(fields)
        tmp = "%s.%d.%d.tmp" % (PROXY_STATE_PATH, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        _replace_retry(tmp, PROXY_STATE_PATH)
        _notify_mirror("proxy_state.json")


def _remember_direct(url):
    """切代理前记忆直连地址（持久化——异常退出后重启仍能恢复真值）。"""
    global _saved_direct
    if not url or _is_own_proxy_url(url):
        return
    _saved_direct = url
    try:
        # 原子写（tmp+replace）：与并发读/方案切换链路同跑时不留半截文件
        _write_proxy_state(direct_url=url)
    except OSError as e:
        log.warning("记忆直连地址失败: %s", e)


def _profile_direct_url():
    """active 配置方案快照里的 base_url（claude_profiles.json，settings 整份
    快照制）。base_url 卡在代理地址且无 proxy_state 记忆时（旧版切的代理）
    的可靠真源——方案快照是用户显式保存的直连配置，比 DEFAULT 兜底可信。"""
    try:
        import src.app_state as _st
        p = os.path.join(_st.STATE_DIR, "claude_profiles.json")
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        name = d.get("active") or ""
        for prof in d.get("profiles") or []:
            if prof.get("name") == name:
                env = (prof.get("settings") or {}).get("env") or {}
                if isinstance(env, dict):
                    return env.get("ANTHROPIC_BASE_URL") or None
    except (ValueError, OSError, AttributeError):
        pass
    return None


def _direct_url():
    """应恢复/展示的直连 base_url，优先级从新到旧：
    ① settings 当前非代理值（最新——覆盖「代理运行中用户改了 BASE_URL」）
    ② proxy_state.json 记忆（切代理前落盘）
    ③ active 配置方案快照的 base_url（①② 都断时的真源，旧版残留场景）
    ④ _default_direct_url() 兜底（连方案都没有——首次使用）"""
    cur = _bmgr.read_current_url()
    if cur and not _is_own_proxy_url(cur):
        return cur
    u = _load_saved_direct()
    if u:
        return u
    u = _profile_direct_url()
    if u and not _is_own_proxy_url(u):
        return u
    return _default_direct_url()


def _retry_url():
    """重试代理入口 base_url：本地端口 + 直连地址的路径。
    转发路径原样透传（proxy_core 只换 host:port），因此入口带上同样路径，
    Claude Code 拼出的请求落到上游正好等价于直连时的请求。"""
    return "http://127.0.0.1:%d%s" % (LISTEN_PORT, urlsplit(_direct_url()).path or "/")


def _upstream_of(url):
    """从直连 url 解析转发上游 (host, port, scheme)。"""
    sp = urlsplit(url)
    scheme = (sp.scheme or "http").lower()
    port = sp.port or (443 if scheme == "https" else 80)
    return sp.hostname or urlsplit(_default_direct_url()).hostname, port, scheme


# ---- ProxyController（GUI:400-464 平移，本来就纯线程零 tkinter）---------
class ProxyController:
    def __init__(self):
        self.server = None
        self.stats = None
        self.stop_event = None
        self.thread = None
        self._lock = threading.Lock()

    @staticmethod
    def port_in_use(host=LISTEN_HOST, port=LISTEN_PORT):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(0.3)
                return s.connect_ex((host, port)) == 0
        except OSError:
            return False

    @staticmethod
    def ping_existing(host=LISTEN_HOST, port=LISTEN_PORT):
        try:
            import urllib.request
            r = urllib.request.urlopen(
                "http://%s:%d/__proxy/ping" % (host, port), timeout=1)
            return r.status == 200
        except Exception:
            return False

    @property
    def running(self):
        # 三件套判活：stop() 会整套清空，半残状态只可能来自旧版本/异常路径，
        # 任一缺失都按未启动算（此前 stop_event=None 时这里直接 AttributeError）
        return (self.server is not None and self.stop_event is not None
                and not self.stop_event.is_set())

    def start(self, host=LISTEN_HOST, port=LISTEN_PORT, upstream=None):
        with self._lock:
            if self.running:
                return
            if self.port_in_use(host, port):
                raise RuntimeError("端口 %d 已被占用" % port)
            try:
                server, stats, stop_event = core.create_server(
                    host, port, upstream or _upstream_of(_direct_url()))
            except OSError as e:
                # 绑定失败（被占用/Win 保留端口段/权限）——包装成可读消息，
                # 之前裸 OSError 冒到 Flask 变 500，前端只看得到「请求失败」
                raise RuntimeError(
                    "端口 %d 无法绑定（被占用或被系统保留）: %s" % (port, e))
            self.server, self.stats, self.stop_event = server, stats, stop_event
            self.server.route_resolver = _route_resolver
            self.server.route_token = route_token() if _route_resolver else ""
            self.thread = core.server_thread_start(self.server, self.stop_event)
            log.info("代理已启动 %s:%d -> %s:%s (%s)", host, port,
                     server.upstream_host, server.upstream_port,
                     server.upstream_scheme)

    def stop(self):
        with self._lock:
            srv, ev = self.server, self.stop_event
            # 三件套一起清（此前漏了 stats：停止后 snapshot() 仍拿旧快照，
            # 面板假 HEALTHY/假运行，状态机与 start_proxy 的判定对不上）
            self.server = None
            self.stats = None
            self.stop_event = None
        if srv is None or ev is None:
            return
        t = threading.Thread(target=core.stop_server, args=(srv, ev), daemon=True)
        t.start()
        log.info("代理已停止")

    def snapshot(self):
        if self.stats is None:
            return None
        return self.stats.snapshot(history_limit=500)


# ---- 压缩模式持久化（GUI:468-529 原样）--------------------------------
def load_bili_mode():
    try:
        with open(BILI_MODE_PATH, encoding="utf-8") as f:
            d = json.load(f)
        mode = d.get("mode")
        if mode in BILI_MODES:
            return mode
    except (ValueError, OSError):
        pass
    # headroom 旧模式文件迁移（full/light→on）：读到即落盘新文件（对抗审
    # a206A：原注释称"转存"实际从不落盘——旧文件被清理后迁移来源消失）
    try:
        with open(_HR_MODE_PATH_LEGACY, encoding="utf-8") as f:
            old_mode = (json.load(f) or {}).get("mode")
        if old_mode in _BILI_MODE_FROM_HR:
            new_mode = _BILI_MODE_FROM_HR[old_mode]
            try:
                _write_mode_file({"mode": new_mode})
            except OSError:
                pass
            return new_mode
    except (ValueError, OSError):
        pass
    return None


def load_ccr():
    try:
        with open(BILI_MODE_PATH, encoding="utf-8") as f:
            return bool(json.load(f).get("ccr"))
    except (ValueError, OSError):
        return False


_mode_lock = threading.RLock()     # bili_mode.json 的读-改-写串行（见 _write_mode_file）


def _write_mode_file(updates):
    """压缩模式 / CCR / 自启偏好并几个键进 bili_mode.json（其余键原样保留）。
    读-改-写整段持锁（收尾审计 2026-12-06）：与状态文件是同一个毛病——启动代理时写
    自启偏好，与压缩模式那边写 mode 并发，后写的拿旧快照把先写的键盖掉。"""
    with _mode_lock:
        d = {}
        try:
            with open(BILI_MODE_PATH, encoding="utf-8") as f:
                old = json.load(f)
            if isinstance(old, dict):
                d.update(old)
        except (ValueError, OSError):
            pass
        d.update(updates)
        with open(BILI_MODE_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)


def save_bili_mode(mode, remember=True):
    try:
        if remember and mode in BILI_MODES:
            _write_mode_file({"mode": mode})
        else:
            try:
                os.remove(BILI_MODE_PATH)
            except OSError:
                pass
    except OSError as e:
        log.warning("保存压缩模式失败: %s", e)


def save_ccr(enabled):
    try:
        _write_mode_file({"ccr": bool(enabled)})
    except OSError as e:
        log.warning("保存 CCR 状态失败: %s", e)


def load_proxy_autostart():
    """a251（用户需求：开启后保存开启状态）：上次代理在跑（记忆 autostart）
    → 本次工具启动自动拉起。与压缩模式同居 BILI_MODE_PATH 一个文件。"""
    try:
        with open(BILI_MODE_PATH, encoding="utf-8") as f:
            return bool(json.load(f).get("autostart"))
    except (ValueError, OSError):
        return False


def set_proxy_autostart(on):
    try:
        _write_mode_file({"autostart": bool(on)})
    except OSError as e:
        log.warning("保存代理自启状态失败: %s", e)


# ---- bili 定位（a201 内置方案：offline_runtime/bili 优先，系统兜底）----
# 内置（.fcpk 资源包 kind=bili 释放）：node.exe 便携运行时 + node_modules/
# billion-context 完整依赖树——内网零外联零安装。系统兜底（开发机）：
# PATH node ≥22 + npm 全局包。BILI_NODE/BILI_ENTRY 是启动二元组（路径或
# None），BILI_ERR 为不可用原因（前端展示装机指引）。
# 对抗审 a205R 实锤：释放落点权威是 res_boot.app_dir()（与 res_install.
# runtime_root 同源）——原写 DATA_DIR/../ 在 frozen 布局下错位，内置检测
# 永远落空。延迟 import 防循环（res_boot 仅标准库）
def _bili_runtime_dir():
    # 跨进程按需导入：res 是主进程域，worker 这边直接 import（两张能力表按进程隔离，
    # 查不到）。res 域不在时内置 bili 无从定位，返回空串 = 「没有内置运行时」
    try:
        from src.res.res_boot import app_dir
    except ImportError:
        return ""
    return os.path.join(app_dir(), "offline_runtime", "bili")
BILI_RUNTIME = _bili_runtime_dir()

def _detect_bili_cmd():
    import shutil, subprocess
    # 1. 内置运行时（.biliok 标记 + 关键文件齐全才算数——半装不认）
    # a336R（第7轮 P1-4）：判据抽到 res_boot.bili_ok，三处共用一份
    try:
        from src.res.res_boot import bili_ok
    except ImportError:
        bili_ok = None          # res 域不在：内置运行时整段跳过，走下面的系统 node 兜底
    node_exe = os.path.join(BILI_RUNTIME, "node.exe")
    entry = os.path.join(BILI_RUNTIME, "node_modules", "billion-context",
                         "dist", "index.js")
    if bili_ok and bili_ok():
        return node_exe, entry, None
    # 2. 系统 node ≥22 + npm 全局 billion-context（开发机兜底）
    try:
        exe = shutil.which("node")
        if exe:
            out = subprocess.run([exe, "--version"], capture_output=True,
                                 text=True, timeout=10,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                 ).stdout.strip().lstrip("v")
            major = int(out.split(".")[0]) if out.split(".")[0].isdigit() else 0
            if major >= 22:
                try:
                    prefix = subprocess.run(["npm", "prefix", "-g"],
                                             capture_output=True, text=True,
                                             timeout=15,
                                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                             ).stdout.strip().splitlines()[-1]
                    g_entry = os.path.join(prefix, "node_modules",
                                           "billion-context", "dist", "index.js")
                    if os.path.isfile(g_entry):
                        return exe, g_entry, None
                    why = "npm 全局未装 billion-context"
                except Exception:
                    why = "npm 检测失败"
            else:
                why = "node %s 过旧（需 ≥22）" % out
        else:
            why = "未找到 node"
    except Exception as e:
        why = "node 检测失败: %s" % e
    return None, None, (
        "billion-context 不可用（%s）。内置方案：用 .fcpk 资源包安装"
        "（含 Node 运行时+依赖全量，离线可用）；或自装 Node ≥22 后 "
        "npm install -g billion-context" % why)

BILI_NODE, BILI_ENTRY, BILI_ERR = _detect_bili_cmd()


def bili_reprobe():
    """重探 bili 可用性（res_install 装完资源包即调——模块级三元组是一次性
    赋值，不重探则装完仍显示"未安装"需重启工具，对抗审 a206B P2）"""
    global BILI_NODE, BILI_ENTRY, BILI_ERR
    BILI_NODE, BILI_ENTRY, BILI_ERR = _detect_bili_cmd()
    return bool(BILI_NODE and BILI_ENTRY)


# ---- a407：billion-context 唯一安装入口——代理面板联网下载 ----
# 移出默认资源包/安装库后的替代链路：npm 全局装（机器需 Node ≥22 + npm，
# 资源库有 node 安装器；内网无外联时装不上属预期，入口如实报错）。
# 检测链 _detect_bili_cmd ② 天然认 npm 全局装，装完 bili_reprobe 即生效
BILI_NPM_VERSION = "0.1.204"   # 锁定版（0.1.x 高频迭代，不跟 master；随 build.py 迁入）
_bili_inst = {"running": False, "done": False, "ok": False, "err": "", "log": []}


def _bili_install_run():
    import shutil
    import subprocess as _sp
    st = _bili_inst
    try:
        exe = shutil.which("node")
        npm = shutil.which("npm")
        if not (exe and npm):
            st["err"] = "未找到 node/npm——先装 Node.js ≥22（设置→外部依赖安装有安装器），再回来一键装"
            st["log"].append(st["err"])
            return
        out = _sp.run([exe, "--version"], capture_output=True, text=True,
                      timeout=15,
                      creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0)
                      ).stdout.strip().lstrip("v")
        major = int(out.split(".")[0]) if out.split(".")[0].isdigit() else 0
        if major < 22:
            st["err"] = "node %s 过旧（需 ≥22）——资源库 node 安装器升级后重试" % out
            st["log"].append(st["err"])
            return
        pkg = "billion-context@%s" % BILI_NPM_VERSION
        st["log"].append("npm install -g %s …（需联网，约 1-3 分钟）" % pkg)
        r = _sp.run([npm, "install", "-g", pkg], capture_output=True,
                    text=True, encoding="utf-8", errors="replace",
                    timeout=900, creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0))
        tail = ((r.stdout or "") + (r.stderr or "")).strip()
        if tail:
            st["log"].extend(tail.splitlines()[-30:])
        if r.returncode == 0:
            st["ok"] = True
            if bili_reprobe():
                st["log"].append("✓ 安装完成且引擎可用——切「开启压缩」即可启用")
            else:
                st["log"].append("✓ 安装完成（引擎检测待刷新，重启工具后可用）")
        else:
            st["err"] = "npm 安装失败（rc=%d）——检查网络/registry 可达性" % r.returncode
    except Exception as e:
        st["err"] = str(e)[:300]
    finally:
        st["running"] = False
        st["done"] = True


# ---- BiliController（GUI:533-660 平移）----------------------------
class BiliController:
    def __init__(self):
        self.proc = None
        self._err_file = None
        self._out_file = None
        self._lock = threading.Lock()

    @staticmethod
    def port_in_use(port=BILI_PORT):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(0.3)
                return s.connect_ex(("127.0.0.1", port)) == 0
        except OSError:
            return False

    @staticmethod
    def ping_existing(port=BILI_PORT):
        import urllib.request, urllib.error
        for path in ("/__bili/health", "/__bili/stats"):
            try:
                r = urllib.request.urlopen(
                    "http://127.0.0.1:%d%s" % (port, path), timeout=1)
                if 200 <= r.status < 300:
                    return True
            except urllib.error.HTTPError as e:
                # 对抗审 a206A P1：headroom 时代 5xx≈活着但坏了；bili 的
                # /__bili/health 启动期正是返 503（starting）——5xx=True 会把
                # 未就绪判成就绪，就绪门形同虚设。bili 语义只认 2xx
                continue
            except Exception:
                continue
        return False

    @property
    def running(self):
        if self.proc is not None:
            return self.proc.poll() is None
        return self.ping_existing()

    def proc_snapshot(self):
        with self._lock:
            return self.proc

    def start(self, mode="on"):
        with self._lock:
            if self.running:
                if self.proc is None:
                    log.info("bili: %d 已有实例在跑，复用（不接管）", BILI_PORT)
                return
            if self.port_in_use():
                raise RuntimeError("端口 %d 已被其他程序占用（非 billion-context）"
                                   % BILI_PORT)
            if not BILI_NODE or not BILI_ENTRY:
                raise RuntimeError(BILI_ERR or "未找到 billion-context")
            env = dict(os.environ)
            env.update(BILI_ENV_LOCKDOWN)   # 关 npm 自动更新 + advisory 轮询（内网铁闸）
            creationflags = 0x08000000 if os.name == "nt" else 0
            err_path = os.path.join(DATA_DIR, "bili_stderr.log")
            out_path = os.path.join(DATA_DIR, "bili_stdout.log")
            os.makedirs(DATA_DIR, exist_ok=True)
            self._err_file = open(err_path, "w", encoding="utf-8", errors="replace")
            self._out_file = open(out_path, "w", encoding="utf-8", errors="replace")
            # bili 是 URL 前缀代理：上游编在 base_url 的 /bili/<upstream> 里
            # （PROXY_URL），不经环境变量；--host 显式钉回环
            self.proc = subprocess.Popen(
                [BILI_NODE, BILI_ENTRY, "--host", "127.0.0.1", "--port", str(BILI_PORT)],
                env=env, creationflags=creationflags,
                stdout=self._out_file, stderr=self._err_file)
            log.info("bili 已拉起 pid=%s 模式=%s（上游经 PROXY_URL 前缀）",
                     self.proc.pid, mode)

    def startup_error(self):
        """读 stderr 尾部（启动失败诊断，前端展示）。"""
        try:
            with open(os.path.join(DATA_DIR, "bili_stderr.log"),
                      encoding="utf-8", errors="replace") as f:
                return "\n".join(f.read().splitlines()[-12:])
        except OSError:
            return ""

    def stats(self):
        """拉 bili /__bili/stats 拿压缩统计。
        返回 dict 或 None（不在线/超时），字段随 headroom 版本差异由调用方 .get 兜底。"""
        if not self.running:
            return None
        try:
            import urllib.request
            r = urllib.request.urlopen(
                "http://127.0.0.1:%d/__bili/stats" % BILI_PORT, timeout=2)
            d = json.loads(r.read().decode("utf-8"))
            # 对抗审 a205R+a206A：压缩节省（tokensSaved）不在 /stats——在
            # /__bili/sessions（含历史会话）里。a206A 统一口径：reqs/saved
            # 同源取 /sessions（历史+活），命中率从 /stats 活会话的
            # cached/input 总和算全局比——不再混两个口径在一条统计里
            try:
                r2 = urllib.request.urlopen(
                    "http://127.0.0.1:%d/__bili/sessions" % BILI_PORT, timeout=2)
                j2 = json.loads(r2.read().decode("utf-8"))
                items = j2.get("sessions") if isinstance(j2, dict) else j2
                if isinstance(items, list):
                    d["totals"] = {"tokensSaved": sum(
                        int(x.get("tokensSaved") or 0) for x in items
                        if isinstance(x, dict)),
                        "requests": sum(int(x.get("requests") or 0)
                                        for x in items if isinstance(x, dict))}
            except Exception:
                pass
            try:
                cin = sum(int(x.get("inputTokens") or 0) for x in d.get("sessions") or [])
                cch = sum(int(x.get("cachedTokens") or 0) for x in d.get("sessions") or [])
                if cin > 0:
                    d.setdefault("totals", {})["cacheHitPct"] = round(cch * 100 / cin)
            except Exception:
                pass
            return d
        except Exception:
            return None

    def stop(self):
        with self._lock:
            if self.proc is None:
                return
            proc, self.proc = self.proc, None
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        for f in (self._err_file, self._out_file):
            try:
                if f:
                    f.close()
            except Exception:
                pass
        self._err_file = self._out_file = None
        log.info("bili 子进程已停止")


# ==== 模块级单例与状态（仿 tftp.py `_tftp` 模式）========================
_bmgr = BaseUrlManager()
_ctl = ProxyController()
_bili = BiliController()
# 额度/登录/负载状态不在本模块（a672 迁出，与代理转发零耦合）

_autoswitched = False    # 工具自动改过 base_url → 退出时回滚直连
_bili_switching = False
_bili_switch_guard = threading.Lock()   # a238 P3-2：切换标志 check+set 原子化
_bili_last_err = ""      # a203：最近一次压缩模式切换失败原因（前端展示，成功则清空）
_bili_mode = None    # 当前压缩模式（init 时从记忆文件读）
_ccr = False
_tip_stop = threading.Event()   # bili 统计轮询线程的停止信号
_shutdown_done = False
_liveness_cache = {"ts": 0.0, "already": False, "busy": False}   # a239 A3-P3-9: 端口判活 2s 缓存（status 轮询防 ping 堆积）
_bili_stats_cache = None        # headroom /stats 最近一次结果（5s 缓存线程写，
                              # status 1s 轮询只读——/stats 拉取 2s 超时不能同步做）
_bili_stats_ts = 0.0


def _bili_stats_loop():
    """统计轮询（5s）+ a230 压缩链自愈：bili 中途死掉（崩溃/被杀）时
    base_url 仍指 18788 空端口——正在跑的会话全断且无人救（用户实锤
    「开启后请求 0、会话无响应」）。每拍检测：/bili/ 链 + bili 不通
    → 自动回滚直连（复用 ensure_direct_if_proxy_down 的既有自愈）。"""
    """headroom 压缩统计缓存线程：headroom 模式在（非 off）就 5s 拉 /stats
    （GUI _refresh_headroom 平移，但这里是后台循环天然防堆积，不会像 GUI 每秒探测）。
    条件不绑 _ctl.running：headroom 可独立于自家重试代理在线（端口 37349 被
    外部实例占、或 headroom 复用外部实例）——绑死则 stats 永远 null，
    面板卡「stats 拉取中/失败」（用户实锤）。_bili.stats() 内部自判 running。"""
    global _bili_stats_cache, _bili_stats_ts
    while not _tip_stop.is_set():
        try:
            if _bili_mode != "off":
                _bili_stats_cache = _bili.stats()
                _bili_stats_ts = time.time()
                # a230 自愈：统计拉取失败=不可达——若 base_url 在 bili 链上
                # 即回直连（首拍失败容忍，连续两拍才动——避免启动窗口误切）
                if _bili_stats_cache is None:
                    _bili_down = getattr(_bili_stats_loop, "_down", 0) + 1
                    _bili_stats_loop._down = _bili_down
                    if _bili_down >= 2:
                        try:
                            ensure_direct_if_proxy_down()
                        except Exception:
                            pass
                else:
                    _bili_stats_loop._down = 0
            else:
                _bili_stats_cache = None
                _bili_stats_loop._down = 0
        except Exception:
            pass
        _tip_stop.wait(5)


def _ensure_bili_stats_thread():
    t = threading.Thread(target=_bili_stats_loop, daemon=True)
    t.start()
    return t


# ---- 启停/模式核心操作（GUI _on_toggle/_set_mode/_apply_bili_mode 平移）--
def _wait_bili_ready(timeout=BILI_READY_TIMEOUT):
    """等 bili /__bili/health 就绪。Popen 返回≠可服务。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        proc = _bili.proc_snapshot()
        if proc is not None and proc.poll() is not None:
            raise RuntimeError("bili 子进程启动即退出 (code=%s)\n%s"
                               % (proc.returncode, _bili.startup_error()))
        if _bili.ping_existing():
            log.info("bili 已就绪 :%d", BILI_PORT)
            return
        time.sleep(0.5)
    raise RuntimeError("bili %ds 内未就绪\n%s" % (timeout, _bili.startup_error()))


def _proxy_mode_url():
    """代理模式目标 base_url：off→37349 直连重试代理；压缩在跑→bili 入口。"""
    if _bili_mode == "off" or not _bili.ping_existing():
        return _retry_url()
    return _bili_url()


def start_proxy(bili_mode=None):
    """启动重试代理 + headroom（按模式）+ 切 base_url（GUI _on_toggle 平移）。
    bili_mode=None 用当前记忆模式；显式传 "off" 可本次跳过 headroom（省内存）。
    headroom 冷启动慢 → 后台线程等就绪再补切 8787，期间先切 37349 会话不中断。
    返回 (ok, msg)。"""
    global _autoswitched, _bili_switching, _route_user_stopped
    mode = _bili_mode if bili_mode is None else bili_mode
    # a238 P3-2：check+set 原子化（模块锁）——原先两步无锁，压缩切换 90s 窗口
    # 内并发的 start/第二次 compression 请求双双穿过；start 也不检查标志，
    # 会 ping 到正在被 stop 的垂死实例记「复用」随即翻车
    with _bili_switch_guard:
        if _bili_switching:
            return False, "压缩层切换进行中，请稍候"
        if _ctl.running:
            return True, "已在运行"
        if _ctl.port_in_use():
            if _ctl.ping_existing():
                return False, "already_running"   # 外部自家实例在跑（前端降级展示，复用不杀）
            return False, "端口 %d 被其他程序占用，无法启动" % LISTEN_PORT
        try:
            _ctl.start()
        except Exception as e:   # 绑定失败等——给面板可读消息，别让 Flask 吞成 500
            return False, str(e)
        # 用户亲手启动 = 撤销「手动停止」：会话入口重新经过代理
        _route_user_stopped = False
        try:
            _set_route_stopped(False)
        except OSError as e:
            log.warning("撤销「手动停止」的标记没能写入 proxy_state.json: %s", e)
        # a251：代理跑起来了 → 记自启（下次工具启动自动拉起；stop 清除）
        set_proxy_autostart(True)
        _bili_switching = True
        # a250 P3（a247/a248复审）：epoch 在主线程 spawn 前捕获——若在线程首条
        # 语句捕获，guard 释放到线程启动的亚毫秒窗内 stop 已 bump，worker 反而
        # 拿到"新值"自认有效
        _ep0 = _repoint_seq

    def _worker():
        global _bili_switching, _autoswitched, _bili_mode, _bili_last_err
        _ep = _ep0
        try:
            # 先记忆当前直连地址（非代理值才记——恢复的真源），再切 37349
            # 直连重试代理（不等 headroom，会话立即可用）
            cur = _bmgr.read_current_url()
            _remember_direct(cur)
            if _is_own_proxy_url(cur) and not _load_saved_direct():
                # base_url 卡在代理地址且无记忆（旧版切的代理）——从配置
                # 方案快照找回真源并落盘，此后恢复不再依赖方案文件
                _remember_direct(_direct_url())
            target = _retry_url()
            # a250 P3：检查+apply 同锁原子化（_switch_lock 与 _bmgr.apply 内部
            # 同把 RLock 可重入；stop/手动接管的 apply 也在锁内 → 全序正确，
            # 杜绝检查后 apply 前 bump 穿透的 TOCTOU）
            with _switch_lock:
                if _ep != _repoint_seq:
                    log.info("启动中途 base_url 已被停止/接管/切方案，放弃重试代理切换")
                    return
                if cur != target:
                    _bmgr.apply(target)
                    _autoswitched = True
            if mode != "off":
                try:
                    _bili.start(mode)
                    _wait_bili_ready()
                    # a250 P3：作废不再杀 bili——epoch 同为切方案所 bump，杀掉会让
                    # 压缩静默失效到下次重启；实例保留（面板状态一致），仅不拉回入口
                    with _switch_lock:
                        if _ep != _repoint_seq:
                            log.info("bili 就绪但 base_url 已被停止/接管/切方案，不切回代理入口（bili 实例保留）")
                            return
                        if _bmgr.read_current_url() != _bili_url():
                            _bmgr.apply(_bili_url())
                            _autoswitched = True
                except Exception as e:
                    # a238 P3-3：对齐 apply_bili_mode 的回退面——原只 log，节点
                    # 滞留（idle node 常驻）且 mode 仍记 on（第 91s 起来也永不
                    # 补切链路，压缩静默失效白占内存）
                    # a251（用户需求：如果能用就保存开启状态）：运行态回退 off
                    # + 留证，但**不再抹记忆文件**——瞬时失败不该永久丢用户偏好，
                    # 下次启动按记忆再试
                    _bili_mode = "off"
                    log.warning("bili 启动失败，本次回退无压缩（记忆保留）: %s", e)
                    try:
                        _bili.stop()
                        _bili_last_err = str(e)[:200]
                    except Exception:
                        pass
        finally:
            _bili_switching = False
            _proxy_notify()   # 状态可能变化（就绪/失败），广播给前端
    threading.Thread(target=_worker, daemon=True).start()
    _proxy_notify()
    return True, "启动中（bili 冷启动需就绪探测，期间先走 37349 不断会话）"


def ensure_proxy_for_claude():
    """开启 Claude 联动：重试代理没跑就后台拉起——本次不带 headroom（省内存），
    只起 37349 重试代理（价值：用量统计 + 429/5xx 重试）。30s 内没就绪则
    停掉并把 base_url 切回直连，绝不卡死会话。幂等，后台线程执行。"""
    def _worker():
        try:
            if _ctl.running or _ctl.ping_existing():
                return   # 已在跑（含外部自家实例）：直接复用
            ok, msg = start_proxy(bili_mode="off")
            if not ok:
                # 端口被占等失败：确保 base_url 没卡在自家代理端口上
                try:
                    cur = _bmgr.read_current_url()
                    if _is_own_proxy_url(cur):
                        _bmgr.apply(_direct_url())
                except Exception:
                    pass
                log.warning("Claude 联动拉代理失败: %s", msg)
                return
            end = time.time() + 30
            while time.time() < end:
                if _ctl.running and _ctl.ping_existing():
                    log.info("Claude 联动：重试代理已就绪（%d，无 headroom）",
                             LISTEN_PORT)
                    return
                time.sleep(1)
            log.warning("Claude 联动：代理 30s 未就绪，停用并切回直连")
            stop_proxy(remember=False)   # a251：内部回退，不清自启偏好
        finally:
            _proxy_notify()   # 无论结果如何，广播一次让前端同步
    threading.Thread(target=_worker, daemon=True).start()


def stop_proxy(remember=True):
    """停止代理（GUI stop_proxy 平移）：headroom + 重试代理一起停，
    base_url 还指着自家代理（37349/8787）就一律切回直连——含手动
    「切换为代理模式」的路径（用户实锤：点停止的同时应切直连，
    之前只在 _autoswitched 时回滚，手动切过代理模式的会停在死端口）。
    幂等。a251：remember=True（用户动作）才清自启记忆；内部自动停
    （Claude 联动 30s 超时等）传 False——失败回退不抹用户偏好。"""
    global _autoswitched, _route_user_stopped
    if remember:
        set_proxy_autostart(False)
        # 用户亲手停止：会话入口不再替他拉起代理，退回直连（原因告诉用户）。
        # 内部回退（remember=False）不算——那不是用户的决定。标记要落盘：工具重启后
        # 内存里的归零，只看它的话手动停止在重启后就失效了
        _route_user_stopped = True
        try:
            _set_route_stopped(True)
        except OSError as e:
            log.warning("「手动停止」的标记没能写入 proxy_state.json: %s", e)
    _bump_repoint_epoch()   # 代理都停了：排队中的方案联动不得再动 base_url
    _bili.stop()
    _ctl.stop()
    try:
        cur = _bmgr.read_current_url()
        if _autoswitched or _is_own_proxy_url(cur):
            _bmgr.apply(_direct_url())
            log.info("代理停止，base_url 已切回直连（原: %s）", cur)
    except Exception as e:
        log.warning("代理停止后切直连失败: %s", e)
    _autoswitched = False
    _proxy_notify()
    return True, "已停止（base_url 已切回直连）"


def set_mode(mode):
    """手动切 base_url（GUI _set_mode 平移）：changed 非空才算用户接管，
    autoswitched=False 退出不回滚。返回 (ok, changed)。"""
    global _autoswitched
    if mode not in ("proxy", "direct"):
        return False, ["未知模式"]
    _bump_repoint_epoch()   # 用户手动接管 base_url：排队中的方案联动作废
    if mode == "proxy":
        # 切代理前必记忆原值——用户只点「切换为代理模式」不点启动的路径
        # 也要覆盖，否则强杀后自愈拿不到记忆，只能恢复默认兜底
        _remember_direct(_bmgr.read_current_url())
    target = _proxy_mode_url() if mode == "proxy" else _direct_url()
    changed, skipped = _bmgr.apply(target)
    if changed:
        _autoswitched = False
    log.info("手动切换 base_url -> %s: %s", target, changed)
    return True, changed


def saved_direct_url():
    """记忆中的直连地址（公开读取口——方案切换净化旧方案快照用）。"""
    return _load_saved_direct()


def current_base_url():
    """settings 当前 ANTHROPIC_BASE_URL（公开读取口——方案切换要在写回
    settings 前捕获「之前是否代理模式」，写完再读就只剩新方案的直连值）。"""
    return _bmgr.read_current_url()


def _shown_url(url):
    """给界面的地址：是自家代理入口就给空串——入口不是哪一家的地址。"""
    return "" if _is_own_proxy_url(url) else (url or "")


def display_base_url():
    """界面显示用的 base_url：永远是真实上游。settings.json 当前值指自家代理入口
    （代理模式：终端里的 claude 经它转发）时还原成直连地址；还原不了给空串。
    入口不上界面（用户令 2026-12-06：base_url 永远显示正确的上游，不能是重试代理的）
    ——末尾再挡一道：哪怕下面的推导哪天退回成入口，这里给的也不是入口。"""
    cur = _bmgr.read_current_url()
    if cur and not _is_own_proxy_url(cur):
        return cur
    return _shown_url(_direct_url())


def proxy_intent_active():
    """「链路应处于代理模式」判定（方案切换捕获 was_proxy 用，v2.27.2）：
    base_url 指自家入口，或自动代理模式（_autoswitched）且重试代理在跑。
    后者覆盖连点切方案的中间态——第一刀已把 base_url 写成新方案直连值，
    但用户从未退出代理模式，最后一刀必须把 base_url 拉回代理入口。
    手动「切直连」（set_mode → _autoswitched=False）与停代理后恒 False，
    不会把用户硬拉回代理。"""
    cur = _bmgr.read_current_url()
    if _is_own_proxy_url(cur):
        return True
    return bool(_autoswitched and _ctl.running)


# ---- 按方案路由（多方案并存；转发在 proxy_core，这里管入口 / 令牌 / 常驻）----
# 用户令（2026-12-06）：重试代理对所有模型生效，切换过程后台怎么做用户无感。
# 每个会话拿到的入口地址带自己所属方案的标签（/r/<标签>），代理逐请求换端点与密钥
# ——没有全局「当前上游」，所以多会话各用各家互不干扰，切换时代理不重启、不重指。
# 与「代理模式」是两回事：那边管 settings.json 的 base_url（终端里的 claude 走哪），
# 有记忆、有回滚；这边不改 settings.json、不动 bili、不改自启偏好。
_route_resolver = None          # 标签 → 这一家（harness 域登记：launch_cfg.resolve_route）
_route_token_cache = None       # 入口令牌（proxy_state.json；首次随机生成）
_route_user_stopped = False     # 本次进程里用户在面板手动停过：会话退回直连，不替他重新拉起
_route_stopped_disk = None      # proxy_state.json 里「手动停过」的进程内镜像（None = 还没读过）


def _route_stopped_by_user():
    """用户在面板手动停过代理、之后没再亲手启动：会话入口不替他拉起。

    内存标记只管本次进程；跨启动的那一份记在 proxy_state.json（route_stopped）。只看
    内存的话，工具重启后它归零，下一个会话照旧把代理拉起来——手动停止在重启后就失效了
    （对抗审计 2026-12-06 NET-P2）。自启偏好（autostart）不能拿来当这个标记：从没动过
    代理的机器上它也是关的，而那种机器上会话应该自动把代理拉起来（全程无感）。"""
    global _route_stopped_disk
    if _route_user_stopped:
        return True
    if _route_stopped_disk is None:
        try:
            with open(PROXY_STATE_PATH, encoding="utf-8") as f:
                _route_stopped_disk = bool((json.load(f) or {}).get("route_stopped"))
        except (ValueError, OSError):
            _route_stopped_disk = False
    return _route_stopped_disk


def _set_route_stopped(on):
    """记 / 撤销「用户手动停过代理」（见 _route_stopped_by_user）。写不进去抛 OSError，
    调用方只记日志：本次进程内照样生效。"""
    global _route_stopped_disk
    _route_stopped_disk = bool(on)
    _write_proxy_state(route_stopped=bool(on))


def set_route_resolver(fn):
    """登记「标签 → 这一家」的解析回调（None = 撤掉）。代理在跑就立刻生效。"""
    global _route_resolver
    _route_resolver = fn or None
    srv = _ctl.server
    if srv is not None:
        srv.route_resolver = _route_resolver
        srv.route_token = route_token() if _route_resolver else ""
    return True


def route_token():
    """入口令牌：代理只认带它的路由请求（本机别的进程不能借道用各家的密钥）。
    持久化在 proxy_state.json——代理重启后令牌不变，活着的会话进程不用跟着重启。
    文件写不进去（只读目录）就用本次进程内随机的一份：功能照常；代理所在进程重启后
    令牌会变，会话在下次发送时按配置指纹自动换新进程。"""
    global _route_token_cache
    # 读盘 → 生成 → 写盘 → 记缓存，整段持锁（收尾审计 2026-12-06 NET P2）：原先不持锁，
    # 文件里还没有令牌时两个会话同时来要（升级后第一批、文件丢了），各造各的——代理
    # 装的是 A、会话拿到的是 B，带标签的请求全被拒；缓存定了局，重启会话也救不回。
    # 锁内再查一次缓存：等锁的那一个进来时前一个已经造好了
    with _state_lock:
        if _route_token_cache:
            return _route_token_cache
        tok = ""
        try:
            with open(PROXY_STATE_PATH, encoding="utf-8") as f:
                tok = str((json.load(f) or {}).get("route_token") or "")
        except (ValueError, OSError):
            tok = ""
        if len(tok) < 32 or not tok.isalnum():
            tok = secrets.token_hex(24)
            try:
                _write_proxy_state(route_token=tok)
            except OSError as e:
                log.warning("入口令牌没能写入 proxy_state.json（本次进程内有效）: %s", e)
        _route_token_cache = tok
        return tok


def ensure_route_running():
    """保证本进程的重试代理在跑（多方案并存的会话入口都经它）。幂等、毫秒级：
    只起 37349——不动 bili、不改 settings.json 的 base_url、不改自启偏好。
    返回 (ok, 原因)。端口上要是跑着别的实例（外部起的，没装路由）不算数：带标签的
    请求交给它，会被当普通路径转给它自己的上游——那是另一家，宁可如实报不可用。"""
    if _ctl.running:
        return True, ""
    if _route_stopped_by_user():
        return False, "重试代理已被手动停止"
    if _ctl.port_in_use(LISTEN_HOST, LISTEN_PORT):
        if _ctl.ping_existing(LISTEN_HOST, LISTEN_PORT):
            return False, ("本机已有另一个重试代理实例在跑（不是本工具这个进程起的），"
                           "带不了按方案路由")
        return False, "端口 %d 被其他程序占用" % LISTEN_PORT
    try:
        _ctl.start(LISTEN_HOST, LISTEN_PORT)
    except Exception as e:
        return False, str(e)
    return True, ""


def route_entry(tag, resolver=None, allow_bili=True):
    """会话经重试代理的入口：((入口地址, 入口令牌), "")；走不了代理返回 (None, 原因)，
    调用方退回直连并把原因告诉用户。

    tag         会话所属方案的标签
    resolver    「标签 → 这一家」的解析回调；给了就登记（同一个函数重复登记是空操作）
    allow_bili  压缩层在跑时入口走 bili 链（/bili/ 前缀，上游是本代理的带标签地址——bili
                对前缀之后的路径逐字透传，令牌随请求头透传）。压缩层是给默认方案那一家
                用的，别的方案的会话传 False"""
    tag = str(tag or "").strip()
    if not re.fullmatch(r"[0-9A-Za-z_-]{1,64}", tag):
        return None, "方案标签不合法"
    if resolver is not None and resolver is not _route_resolver:
        set_route_resolver(resolver)
    if _route_resolver is None:
        return None, "没有登记按方案路由"
    ok, why = ensure_route_running()
    if not ok:
        return None, why
    path = "%s%s" % (core.ROUTE_PREFIX, tag)
    if allow_bili and _bili_mode != "off" and _bili.ping_existing():
        url = "http://127.0.0.1:%d/bili/http://127.0.0.1:%d%s" % (BILI_PORT, LISTEN_PORT, path)
    else:
        url = "http://127.0.0.1:%d%s" % (LISTEN_PORT, path)
    return (url, route_token()), ""


_repoint_seq = 0
_switch_lock = threading.RLock()   # 方案切换全临界区互斥锁（见 switch_lock）


def switch_lock():
    """方案切换临界区锁（claude_default.claude_profiles_apply 持它包住
    「读 settings-净化-写回-写 profiles」整段；后台 re_point worker 与
    headroom 重拉收尾也拿它——杜绝整份写回与字段级改写交错，否则后写的
    字段级 base_url 改动会把新方案 token/模型映射整份顶回旧方案）。"""
    return _switch_lock


def _bump_repoint_epoch():
    """作废所有排队中的后台重指。手动切模式/停代理/自愈回直连后调——
    这些动作之后，排队 worker 再把 base_url 拉回代理入口就是破坏
    （代理已停时更是指向死端口）。"""
    global _repoint_seq
    _repoint_seq += 1


# ---- 方案切换 in-flight 保护（用户定调：后台没稳定前禁止再切方案）----
# 快速连点切方案时多个 worker 竞态，曾出现「新 token + 旧上游」错配终态
# （一家网关的 token 打另一家网关 → Claude 卡死）。保护：apply 前查 in-flight，
# 未稳定一律 409 拒绝；worker 全部收尾（含 headroom 重拉）才放行。
_switch_busy = {"n": 0, "ts": 0.0}
_switch_busy_lock = threading.Lock()


def profile_switch_in_flight(timeout=60.0):
    """方案切换是否仍在后台进行（claude_default.apply 与前端按钮共用）。
    超时强制放行——worker 异常挂死时不能把用户永久锁在外面（epoch 机制
    仍保证最终一致）。"""
    with _switch_busy_lock:
        if _switch_busy["n"] <= 0:
            return False
        if time.time() - _switch_busy["ts"] > timeout:
            _switch_busy["n"] = 0
            return False
        return True


def _switch_busy_inc():
    with _switch_busy_lock:
        _switch_busy["n"] += 1
        _switch_busy["ts"] = time.time()


def _switch_busy_dec():
    with _switch_busy_lock:
        _switch_busy["n"] = max(0, _switch_busy["n"] - 1)


def queue_re_point(new_direct_url, was_proxy=None):
    """把 re_point_upstream 排到后台线程执行（claude_profiles_apply 在
    switch_lock 临界区内调）。秒级同步活全后台，HTTP 接口体感立即。
    epoch：worker 拿到锁后若发现已排入更新的方案（或被手动切模式作废）
    直接退出——最终状态永远等于「最后一次动作」。"""
    global _repoint_seq
    if not new_direct_url or _is_own_proxy_url(new_direct_url):
        return
    _repoint_seq += 1
    myseq = _repoint_seq

    def _worker():
        _switch_busy_inc()
        try:
            with _switch_lock:
                if myseq != _repoint_seq:
                    return   # 排队期间有更新动作：以最后一次为准，本次作废
                try:
                    re_point_upstream(new_direct_url, was_proxy=was_proxy,
                                      _epoch=myseq)
                except Exception as e:
                    log.warning("切方案后台重指代理失败: %s", e)
        finally:
            _switch_busy_dec()

    threading.Thread(target=_worker, daemon=True).start()


def re_point_upstream(new_direct_url, was_proxy=None, notify=True, _epoch=None):
    """API方案切换后重指代理上游（用户定：立即跟随，不等下次启停代理）。
    先记忆新直连地址（此后停止/退出恢复的真源），再热改重试代理上游属性
    （零停机，不 stop/start server）。base_url 此前指代理入口（=代理在链路上）则继续指代理入口
    只是换了真身；本在直连模式则不动 base_url，只换代理上游。headroom 在
    跑且新网关路径不同：其上游 env 是启动时烘死的，必须重拉——借
    apply_bili_mode 整套（停旧拉新+等就绪+切 8787），期间 base_url 先指
    37349 会话不中断。代理没在跑：只记忆，不动 base_url。返回 (ok, msg)。
    was_proxy：调用方（profiles/apply）在整份写回 settings **之前**判得的
    「base_url 是否指代理入口」——传入则优先，不传才现读（调用时 settings
    已被新方案覆盖，现读必为 False，是 v2.27 首修时的实锤时序坑）。"""
    if not new_direct_url or _is_own_proxy_url(new_direct_url):
        return False, "无效的直连地址"
    if was_proxy is None:
        was_proxy = _is_own_proxy_url(_bmgr.read_current_url())
    prev = _load_saved_direct() or _direct_url()
    old_path = urlsplit(prev).path or "/"   # 记忆此刻还是旧网关（settings
    _remember_direct(new_direct_url)          # 已被切方案写成新值，不能作旧源）
    if not _ctl.running:
        if _ctl.ping_existing():
            # 外部自家实例在跑（不归本进程管）：上游热切不了，base_url 停在
            # 代理入口只会打旧上游——退直连自保
            if was_proxy:
                _bmgr.apply(new_direct_url)
            log.warning("方案切换：37349 为外部实例，上游无法热切，已退直连")
            return False, "外部代理实例无法热切，已切直连"
        return False, "代理未运行（已记忆新直连地址）"
    # 热改上游属性而非停/起重试代理：handler 每请求读 server.upstream_*，
    # 原子换引用即可——零停机、持锁仅纳秒（早期版本 stop+start 同步停
    # server ~0.3s 且全程持 switch_lock，连点切方案时请求在锁上排队，
    # 用户实锤「卡死」）。三属性顺序赋值（scheme→host→port），GIL 下单条
    # 原子；纳秒级中间态最多让个别在途请求连错一次，网络异常重试兜底。
    h, p, s = _upstream_of(new_direct_url)
    with _ctl._lock:
        srv = _ctl.server
        if srv is not None:
            srv.upstream_scheme = s
            srv.upstream_host = h
            srv.upstream_port = p
    if srv is None:
        return False, "代理未运行（已记忆新直连地址）"
    log.info("方案切换：代理上游热切 -> %s:%d (%s)", h, p, s)
    global _autoswitched
    if not was_proxy:
        # 用户本就在直连模式：settings 里已是新网关直连，只换代理上游
        # （统计/重试跟对网关），不把用户拉回代理模式
        log.info("方案切换：代理上游 -> %s（base_url 保持直连）", new_direct_url)
        if notify:
            _proxy_notify()
        return True, "代理上游已跟随切换（base_url 保持直连）"
    new_path = urlsplit(new_direct_url).path or "/"
    # 对抗审 a206A：headroom 时代上游烘死在 env 里需重拉——bili 是 URL
    # 前缀模式，上游每请求从 /bili/<upstream> 解码，_bili_url() 已随新方
    # 案求值，重切 base_url 即完成切换，零停机零重拉（旧重拉分支只制造
    # 5s+ 停机窗口，已拆）
    if (_bili.ping_existing() and _bili_mode != "off" and new_path != old_path):
        _bmgr.apply(_bili_url())
        _autoswitched = True
        msg = "代理上游已切换（压缩链路零停机跟随）"
    else:
        target = _proxy_mode_url()
        _bmgr.apply(target)
        _autoswitched = True
        msg = "代理上游已跟随切换"
    log.info("方案切换：代理上游 -> %s，base_url -> 代理入口", new_direct_url)
    if notify:
        _proxy_notify()
    return True, msg


def apply_bili_mode(mode, ccr=None):
    """运行时切压缩模式（GUI _apply_bili_mode/_done 平移）。
    off：停 headroom 同步切 37349；full/light：停旧拉新，后台线程等就绪切 8787，
    失败回退 off 并同步记忆文件。"""
    global _bili_mode, _bili_switching, _ccr, _autoswitched
    if ccr is not None:
        _ccr = bool(ccr)
        save_ccr(_ccr)
    if mode not in BILI_MODES:
        return False, "未知压缩模式"
    # 原版行为（用户实锤顺序）：headroom 的上游是重试代理，代理没跑时
    # 拉 headroom 无意义 → 只记模式，下次启动代理时自动拉起（托盘路径）。
    # off（关闭压缩）永远立即生效。面板弹窗另有 running 门槛防误点。
    if mode != "off" and not _ctl.running:
        _bili_mode = mode
        save_bili_mode(mode, remember=True)
        log.info("压缩模式 -> %s（代理未运行，下次启动生效）", mode)
        return True, "已记住，下次启动代理时生效"
    # a238 P3-2：check+set 进锁（与 start_proxy 同一把 guard，交叉并发全挡）
    with _bili_switch_guard:
        if _bili_switching:
            return False, "压缩模式切换进行中，请稍候"
        _bili_switching = True

    def _worker():
        global _bili_mode, _bili_switching, _autoswitched, _bili_last_err
        try:
            _bili_mode = mode
            save_bili_mode(mode, remember=True)
            _bili.stop()
            if mode == "off":
                # 代理在跑才把 base_url 指回 37349；没在跑时只改记忆
                # ——否则 base_url 指向空端口，Claude Code 直接连不上
                if _ctl.running:
                    _bmgr.apply(_retry_url())
                    _autoswitched = True
                log.info("压缩模式切换 -> off（bili 已停%s）",
                         "，直连重试代理" if _ctl.running else "，代理未跑不动 base_url")
                return
            try:
                # a203：这里原写 _bili.start(mode, ccr=_ccr)——BiliController.start
                # 的签名是 start(self, mode="on")，没有 ccr（ccr 是 headroom 时代的
                # 特性，a206A 已退役）。多传一个关键字参数直接 TypeError，被
                # 下面 except 接住后静默回退 off —— 表现为「点开启压缩完全没
                # 反应」：接口返 ok「切换中」、bili_mode 永远是 off、base_url
                # 不动。runtime 切换与启动路径（:1011）保持一致。
                _bili.start(mode)
                _wait_bili_ready()
                _bmgr.apply(_bili_url())
                _autoswitched = True
                _bili_last_err = ""      # a203：成功即清空上次失败原因
                log.info("压缩模式切换 -> %s（base_url -> 8787）", mode)
            except Exception as e:
                # 失败回退 off（运行态）：a251 起不再把 off 写进记忆文件——
                # 记忆=用户偏好，实际拉不起来时运行态回退+留证，下次再试
                _bili_mode = "off"
                log.warning("切换到 %s 失败，本次回退直连（记忆保留）: %s", mode, e)
                # a203：回退必须留证据。原样只有一行 log.warning —— 前端拿到
                # ok「切换中」后再查状态只看到 off，用户完全不知道为什么
                # （a201/202 的 ccr TypeError 就这样藏了两天）。这次改成把
                # 原因同时塞进状态字段，前端弹窗直接显示。
                try:
                    _bili_last_err = "%s 切换失败：%s" % (mode, e)
                    if _bili.startup_error():
                        _bili_last_err += "\n" + _bili.startup_error()
                except Exception:
                    pass
                _bmgr.apply(_retry_url())
                _autoswitched = True
        finally:
            _bili_switching = False
    threading.Thread(target=_worker, daemon=True).start()
    return True, "切换中"


# ---- 状态字（Electron 托盘菜单/前端代理面板共用）----


def _api_status_text():
    """托盘段头状态字（GUI _refresh 四态平移）。"""
    snap = _ctl.snapshot()
    if snap is None:
        return "STOPPED"
    now = time.time()
    retrying = snap["in_flight_retries"] > 0
    recent_overload = (snap["last_overload_ts"] is not None and
                       now - snap["last_overload_ts"] < 2.0)
    last_fail = snap.get("last_fail")
    recent_fail = (last_fail is not None and now - last_fail[0] < 5.0)
    if recent_fail:
        return "FAILED"
    if retrying or recent_overload:
        return "RETRY"
    return "HEALTHY"


def ensure_direct_if_proxy_down(origin="startup"):
    """base_url 指向自家代理但对应入口没在跑 → 立即恢复直连。

    工具启动自愈与 claude 会话启动前（claude_harness HarnessSession.start）
    共用：强杀后 base_url 卡在自家代理端口，用户不点「启动代理」
    直接开 Claude 会话时，claude 进程读到的就是死端口——起进程前先修好。
    按 base_url 实际指向验活（bili 入口按 /bili/ 特征判）。幂等；直连
    base_url 时零开销直接返回。
    """
    try:
        cur = _bmgr.read_current_url()
        if not _is_own_proxy_url(cur):
            return False
        # 对抗审 a206A P1：原 ":8787" 子串对新 URL（18788）永不命中——bili 崩
        # 溃后自愈实际去 ping 37349，CC 永久连死端口。URL 特征判 "/bili/"
        alive = _bili.ping_existing() if "/bili/" in cur else _ctl.ping_existing()
        if alive:
            return False
        # 确认接管（此时才作废排队任务——此检查每次会话启动前都跑，
        # 无条件作废会误杀刚排队的方案联动 worker）
        _bump_repoint_epoch()
        changed, _ = _bmgr.apply(_direct_url())
        log.info("自愈(%s): base_url 指向未运行的代理，已恢复直连: %s", origin, changed)
        return True
    except Exception as e:
        log.warning("自愈(%s)检查失败: %s", origin, e)
        return False


def proxy_module_init():
    """server.py start_background 时调（不自动启动代理——按需启动）：
    读记忆的压缩模式/CCR；唤醒可裁剪域的常驻 worker（域不在时跳过）。"""
    global _bili_mode, _ccr
    # 对抗审 a206A P0 实锤：a201 机械替换时删了赋值行没换新——load 结果
    # 成死存储，_bili_mode 恒 None：记忆 off 被静默反转、CCR 开关失灵、
    # 面板恒显"—"（活动实例 bili_mode:null 实证）。默认 on（用户拍板直接上）
    _bili_mode = load_bili_mode() or "on"
    _ccr = load_ccr()
    # v2.26：启动自愈已移除（用户定）——自愈只发生在「启动 claude 会话前」
    # （HarnessSession.start → ensure_direct_if_proxy_down），且以代理实际
    # ping 不通为前提；工具启动不代劳，避免误判用户刻意的 base_url 状态。
    # a558（SSO 锁号实锤）：内网域的 worker 自动登录与代理自启只发生在真应用
    # 实例（FC_APP_BOOT）。测试/临时实例（python -c 起 server、pytest
    # 导入）原先每次都自动登内网平台——11-12 一天 43+ 次真实 SSO 登录触发
    # 风控锁号。无凭据唤醒路径不受影响（首次 POST /credentials 才建）
    if os.environ.get("FC_APP_BOOT") == "1":
        # 内网域的常驻 worker（有凭据自动登录；无凭据建了等 POST 唤醒）；域不在时跳过
        try:
            _facade = _cap.lookup("lanzi", "api")
            _facade.ensure_worker()
        except Exception:
            pass
        # headroom /stats 缓存线程（代理运行时 5s 拉，status 只读缓存）
        _ensure_bili_stats_thread()
    # a251（用户需求：开启后保存开启状态）：上次代理在跑（记忆 autostart）
    # → 后台自动拉起（延迟避开启动高峰；失败只记日志，不阻塞不弹窗）。
    # 压缩模式按记忆文件自动带上（瞬时失败不再抹记忆，见 start/apply 的
    # 失败回退——记忆的是用户偏好，实际拉不起来时运行态回退 off+留证）
    if os.environ.get("FC_APP_BOOT") == "1" and load_proxy_autostart():
        def _auto_restore():
            time.sleep(6)
            try:
                ok, msg = start_proxy()
                log.info("代理自启恢复: %s (%s)", "成功" if ok else "失败", msg)
            except Exception as e:
                log.warning("代理自启恢复异常: %s", e)
        threading.Thread(target=_auto_restore, daemon=True).start()
    # atexit 兜底回滚（Ctrl-C/强杀等 proxy_shutdown 没走的路径）
    atexit.register(_atexit_rollback)


def _atexit_rollback():
    """atexit 兜底：进程退出时若 base_url 还指着自家代理 → 回直连。"""
    try:
        cur = _bmgr.read_current_url()
        if _is_own_proxy_url(cur):
            if not (_ctl.ping_existing() or _bili.ping_existing()):
                _bmgr.apply(_direct_url())
                log.info("atexit 兜底: 已切回直连")
    except Exception:
        pass


def proxy_shutdown(force_rollback=False):
    """真退出链（main.py _do_real_cleanup 调，幂等）：
    停可裁剪域的 worker → 停统计线程 → 压缩层 → 重试代理 → base_url 回滚。
    （托盘归 Electron 主进程，后端不再管 tooltip/菜单。）"""
    global _shutdown_done, _autoswitched
    if _shutdown_done:
        return
    _shutdown_done = True
    _tip_stop.set()
    try:
        _facade = _cap.lookup("lanzi", "api")
        _facade.shutdown()
    except Exception:
        pass
    # 对抗审 a206A P2：回滚先行——原顺序先停 bili（proc.wait 可达 5s）再回
    # base_url，退出窗口内 CC 请求打死端口。先切直连（毫秒级）再停进程
    try:
        if force_rollback or _autoswitched:
            _bmgr.apply(_direct_url())
            _autoswitched = False
    except Exception:
        pass
    try:
        _bili.stop()
        # 同步停 server（阻塞 ~0.2s 确保端口释放）
        srv = _ctl.server
        ev = _ctl.stop_event
        if srv is not None and ev is not None and not ev.is_set():
            _ctl.server = None
            _ctl.stop_event = None
            core.stop_server(srv, ev)
        if force_rollback or _autoswitched:
            _bmgr.apply(_direct_url())
            _autoswitched = False
            log.info("退出时已切回直连 (force=%s)" % force_rollback)
    except Exception as e:
        log.error("proxy 退出收尾出错: %s", e)


# ---- Flask 蓝图 ---------------------------------------------------------
proxy_bp = Blueprint("proxy", __name__)


@proxy_bp.route("/api/proxy/ensure", methods=["POST"])
def _api_proxy_ensure():
    """开启 Claude 联动：确保重试代理在跑（无则后台拉起，无 headroom，
    30s 未就绪自动回退直连）。fire-and-forget，立即返回。"""
    try:
        ensure_proxy_for_claude()
    except Exception as e:
        log.warning("ensure 代理失败: %s", e)
    return jsonify({"ok": True, "msg": "已确保代理（后台）"})


# ---- 代理状态事件推送（SSE）：状态变化点广播信号，前端收到后拉一次
# /api/proxy/status 同步显示——取代前端轮询（用户定：事件通知不轮询） ----
_proxy_sse_clients = []          # queue.Queue 列表（每个 SSE 连接一个）
_proxy_sse_lock = threading.Lock()


def _proxy_notify():
    """向所有 SSE 客户端广播「状态变了」信号（轻量信号，状态本体前端自拉）。"""
    with _proxy_sse_lock:
        clients = list(_proxy_sse_clients)
    for q in clients:
        try:
            q.put_nowait({"type": "proxy_state"})
        except Exception:
            pass


@proxy_bp.route("/api/proxy/events")
def _api_proxy_events():
    """SSE：代理状态变化通知流。连接即挂起，15s 心跳注释行防中间层断链。"""
    from queue import Queue, Empty
    q = Queue()
    with _proxy_sse_lock:
        _proxy_sse_clients.append(q)

    def gen():
        try:
            # **建连即同步**（2026-11-27 用户实测：代理一直在跑，侧栏徽标长期
            # 显示「未运行」）。这里原来发的是**命名事件** `event: hello`，
            # 而前端只挂 `EventSource.onmessage`（只收默认事件）——那条
            # 「已连接」信号从来没被收到过。若首屏那次 `hgProxyRefreshState()`
            # 恰好失败或早于代理就绪，徽标就永远停在旧值，只能刷新页面才恢复。
            # 现在发普通 data 消息：前端 onmessage 收到就拉一次 status。
            yield "data: %s\n\n" % json.dumps({"type": "hello"}, ensure_ascii=False)
            while True:
                try:
                    item = q.get(timeout=15)
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                except Empty:
                    yield ": ping\n\n"
        finally:
            with _proxy_sse_lock:
                try:
                    _proxy_sse_clients.remove(q)
                except ValueError:
                    pass

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache",
                             "X-Accel-Buffering": "no"})


@proxy_bp.route("/api/proxy/status")
def _api_status():
    # 状态接口是面板命脉（前端 1s 轮询）——任何异常都不能 500：500 会让
    # 前端 _poll 整轮静默跳过，面板冻结在初始 STOPPED（用户实锤：代理实际
    # 在跑、settings.json 都切过去了，面板却毫无变化）。降级返回错误字段。
    try:
        return jsonify(_status_payload())
    except Exception as e:
        log.exception("status 组装失败")
        return jsonify({"ok": False, "status_err": str(e),
                        "status": "ERR", "running": _ctl.running})


def _status_payload():
    snap = _ctl.snapshot() if _ctl.running else None   # 判活与 start_proxy 同源
    now = time.time()
    st = "STOPPED"
    if snap is not None:
        retrying = snap["in_flight_retries"] > 0
        recent_overload = (snap["last_overload_ts"] is not None and
                           now - snap["last_overload_ts"] < 2.0)
        last_fail = snap.get("last_fail")
        recent_fail = (last_fail is not None and now - last_fail[0] < 5.0)
        if recent_fail:
            st = "FAILED"
        elif retrying or recent_overload:
            st = "RETRY"
        else:
            st = "HEALTHY"
    # a239（第5轮A3-P3-9）：判活结果 2s 缓存——18788/37349 被「accept 不响应」
    # 的本机进程占住时，ping 两连发 1s 超时会让 3s 轮询的 status 请求持续
    # 堆积；数据面已有 5s stats 缓存同款思路
    _now = time.time()
    if _liveness_cache["ts"] < _now - 2:
        _ar = (not _ctl.running and _ctl.port_in_use() and _ctl.ping_existing())
        _liveness_cache.update(ts=_now, already=_ar, busy=(not _ctl.running and _ctl.port_in_use() and not _ar))
    data = {
        "ok": True,
        "running": _ctl.running,
        "already_running": _liveness_cache["already"],
        "port_busy": _liveness_cache["busy"],
        "status": st,
        "snapshot": snap,
        # 给界面显示的 base_url：链路在代理上时 settings.json 里是入口，还原成真实上游
        # （display_base_url）。入口地址不给界面；要看「全局此刻指哪」用 current_base_url()
        "base_url": display_base_url(),
        "direct_url": _shown_url(_direct_url()),
        # 链路显示「真正的上游」（用户实锤批注：不能写死）——代理在跑时以
        # server 实际转发目标为准（启动后上游烘死在 server 里，与 _direct_url
        # 推导值脱节时显示真实值）；没跑时才用推导值。
        "upstream": ("%s:%d" % (_ctl.server.upstream_host,
                                _ctl.server.upstream_port)
                     if _ctl.running and _ctl.server is not None
                     else "%s:%d" % _upstream_of(_direct_url())[:2]),
        "bili_mode": _bili_mode,
        "bili_running": _bili.running if _bili_mode != "off" else False,
        "bili_switching": _bili_switching,
        "bili_last_err": _bili_last_err,   # a203：切换失败原因（前端弹窗展示）
        "ccr": _ccr,
        # v2.27.20：重试策略当前值（面板「重试配置」按钮文案用——原独立
        # 工具有此配置入口，合入面板时漏了，用户实锤「配置接口没了」）
        "retry_cfg": dict(core.RETRY_CFG),
        # v2.2.2：同事机无 headroom 时 _detect 返回 None，exists(None) 抛
        # TypeError 炸掉整个 status（面板「状态获取失败」）——先判 None
        "bili_ready": bool(BILI_NODE and BILI_ENTRY),
        # a407：联网安装进度（唯一入口=代理面板；running/log 驱动前端按钮态）
        "bili_install": {"running": _bili_inst["running"],
                         "done": _bili_inst["done"],
                         "ok": _bili_inst["ok"],
                         "err": _bili_inst["err"],
                         "log": _bili_inst["log"][-12:]},
        "bili_stats": _bili_stats_cache,
        # 按方案路由（多方案并存）：入口是否可用、用户是否手动停过、各家的请求量
        "routing": {"ready": _route_resolver is not None and _ctl.running,
                    "stopped_by_user": _route_stopped_by_user(),
                    "last": (snap or {}).get("last_route"),
                    "counts": (snap or {}).get("routes") or []},
    }
    # a672：额度/登录/负载字段全部由内网域的门面提供（与代理职责分离）。域不在时
    # 没有这些字段（也没有谁读它们）；域在但它的 status 抛错时不能拖死代理 status
    # （面板命脉）——给它自己声明的最小兜底字段（FALLBACK_STATUS），字段名不写在本模块
    _facade = _cap.lookup("lanzi", "api")
    if _facade is not None:
        try:
            data.update(_facade.status_payload())
        except Exception:
            data.update(getattr(_facade, "FALLBACK_STATUS", None) or {})
    return data




@proxy_bp.route("/api/proxy/start", methods=["POST"])
def _api_start():
    ok, msg = start_proxy()
    return jsonify({"ok": ok, "msg": msg,
                    "already_running": msg == "already_running"})


@proxy_bp.route("/api/proxy/stop", methods=["POST"])
def _api_stop():
    ok, msg = stop_proxy()
    return jsonify({"ok": ok, "msg": msg})


@proxy_bp.route("/api/proxy/mode", methods=["POST"])
def _api_mode():
    j = request.get_json(silent=True) or {}
    ok, changed = set_mode(j.get("mode", ""))
    return jsonify({"ok": ok, "changed": changed})


@proxy_bp.route("/api/proxy/compression", methods=["POST"])
def _api_compression():
    j = request.get_json(silent=True) or {}
    # ccr 缺省 None=不改（apply_bili_mode 内部判），配置弹窗一次带 {mode, ccr} 同改
    ok, msg = apply_bili_mode(j.get("mode", ""), ccr=j.get("ccr"))
    return jsonify({"ok": ok, "msg": msg})


@proxy_bp.route("/api/proxy/bili_install", methods=["POST"])
def _api_bili_install():
    """a407：billion-context 唯一安装入口——联网 npm 全局装（异步，进度走
    /api/proxy/status 的 bili_install 字段）。已在跑/已装幂等处理"""
    if BILI_NODE and BILI_ENTRY:
        return jsonify({"ok": True, "msg": "已安装，无需重复"})
    if _bili_inst["running"]:
        return jsonify({"ok": True, "msg": "安装进行中"})
    _bili_inst.update(running=True, done=False, ok=False, err="", log=[])
    import threading as _th
    _th.Thread(target=_bili_install_run, daemon=True).start()
    return jsonify({"ok": True, "msg": "安装已启动（联网下载）"})


@proxy_bp.route("/api/proxy/retry", methods=["GET", "POST"])
def _api_retry():
    """重试策略配置（原独立工具「重试配置」弹窗的能力回归）。
    GET 读当前值；POST 校验后写 retry_config.json + 热更 RETRY_CFG——
    core 的 backoff_wait/check_retry_cap 每次调用都读 RETRY_CFG，
    正在运行的代理立即生效，无需重启。字段缺省=不改该字段。"""
    if request.method == "GET":
        return jsonify({"ok": True, "cfg": dict(core.RETRY_CFG),
                        "file": core.retry_config_file()})
    j = request.get_json(silent=True) or {}
    cfg = dict(core.RETRY_CFG)
    try:
        if "max_attempts" in j:
            v = int(j["max_attempts"])
            if v < 0:
                raise ValueError("上限次数不能为负")
            cfg["max_attempts"] = v
        if "max_retry_seconds" in j:
            v = float(j["max_retry_seconds"])
            if v < 0:
                raise ValueError("最大时长不能为负")
            cfg["max_retry_seconds"] = v
        if "max_backoff_seconds" in j:
            v = float(j["max_backoff_seconds"])
            if not (0.1 <= v <= 3600):
                raise ValueError("退避封顶需在 0.1~3600 秒")
            cfg["max_backoff_seconds"] = v
        if "backoff_enabled" in j:
            cfg["backoff_enabled"] = bool(j["backoff_enabled"])
    except (TypeError, ValueError) as e:
        return jsonify({"ok": False, "msg": "参数非法：%s" % e})
    try:
        path = core.retry_config_file()
        # a623R（审计 #12）：tmp 提前置 None——原来 makedirs 抛 OSError 时
        # tmp 还没赋值，except 里 os.remove(tmp) 二次 UnboundLocalError，
        # 真错误被 500 笼统掩盖（_save_marks 同文件里是现成的正确写法）
        tmp = None
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # a602：原子写（裸 "w" 直写期间镜像线程会读到半截 JSON）
        tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        _replace_retry(tmp, path)
        _notify_mirror(os.path.basename(path))
    except OSError as e:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        return jsonify({"ok": False, "msg": "写入失败：%s" % e})
    core.RETRY_CFG.update(cfg)   # 热更（与 reload 等价，少一次盘读）
    log.info("重试策略已更新: %s", cfg)
    return jsonify({"ok": True, "cfg": dict(core.RETRY_CFG), "file": path})


@proxy_bp.route("/api/proxy/ccr", methods=["POST"])
def _api_ccr():
    j = request.get_json(silent=True) or {}
    ok, msg = apply_bili_mode(_bili_mode, ccr=bool(j.get("on")))
    return jsonify({"ok": ok, "msg": msg})


# a672：额度/凭据端点已迁到内网域自己的蓝图


