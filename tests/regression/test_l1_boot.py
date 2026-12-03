# -*- coding: utf-8 -*-
"""L1 启动自检：冷启动零错误 + 回归名单可达 + 模块导出不上 window。

全盘模块化阶段 3 之后（2026-12-03），原 L1 的 M01r/M02r/M03r（window 挂载时代的
运行期可达性）、M05r（隐式全局泄漏）、M06（classic↔module 交叉调用）、M08（同名
挂载包装链）的前提都没了：模块导出不再上 window，回归脚本取用的名字由受控入口
web/js/regress.js 挂回（名单 = tests/regression/*.py 里 window.X 的取用）。

现在 L1 钉这几件：
  M04   冷启动探针（boot_probe：headless Chrome + 静态服务，不依赖应用、不耗
        额度）：0 异常、0 模块加载失败、入口与回归入口就绪、回归名单全部可达
  M04b  不依赖应用的 CDP 路径验证：用探针同款的静态服务把 cdp_lib.Page 的 headless
        路径走一遍（就绪判据、回归名单可达、可写名往返、正常页上没有任何模块导出）
  M04c  模块图失败时页面必须把失败说出来：让一个模块返回坏脚本，自愈重载一次
        仍失败后要有 #fcBootError 与重试钮（2026-12-03 对抗审计 B）
  M04d  启动壳不许抢在界面可用之前退场（每个静态请求加 300ms 延迟下观测两个
        时刻；2026-12-03 对抗审计 B）
  M01r  连应用后端（cdp_lib.Page 的 headless 回归页）：回归名单在真实后端下可达，
        惰性状态（_hgFlow / _hgInput）在面板构建后要有值——探针页是空后端，
        验不到这一层
  M03r  回归名单里的可写名字读写往返不抛
  M05r  模块导出不上 window：另开一个**正常形态**的 headless 页（不带回归参数），
        查**全部**模块导出名（boot_probe.all_export_names，669 个），与挂上去的写法
        无关——2026-12-03 对抗审计 D：原来只查回归名单里的几十个，名单外的导出经
        globalThis / 别名 / Object.assign 挂回去全链路全绿
  M04r  测试期无页面异常

应用未运行时，M04 / M04b / M04c / M04d 之外用 SKIP 记录（这四条不依赖应用，也被
tests/test_regression_isolated.py 拉进全量 pytest 常跑）。M05r 要多开一个 headless
页，起不来只记 CHECK（不影响其余各条的结论）。
"""
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from cdp_lib import Page, result, regress_names, regress_lazy, READY   # noqa: E402
import boot_probe  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(_HERE))

# 正常运行时仍在 window 上的工程属性（与分析器 WINDOW_WRITE_OK 一致）：
# 启动标志与壳托盘入口在入口求值后就在；MonacoEnvironment 要等 monaco 懒加载。
# openSettingsPanel 同时是模块导出名——它是有意保留的那一个，查泄漏时要减掉
MUST_STAY = ("openSettingsPanel", "__FC_BOOTED__")
MAY_STAY = ("MonacoEnvironment",)


def export_leaks(pg, root=None):
    """正常形态的页面上出现在 window 上的模块导出名（有意保留的减掉）。

    查的是**全部**导出名（boot_probe.all_export_names），不只是回归名单——静态检查
    只认有限的写法，这一条与写法无关（2026-12-03 对抗审计 D：名单外的导出经
    globalThis / 别名 / Object.assign 挂回 window，原来全链路全绿）。"""
    names = (set(regress_names(root)) | boot_probe.all_export_names(root)) - set(MUST_STAY + MAY_STAY)
    return sorted(json.loads(pg.ev(boot_probe.export_leak_expr(names)) or "{}"))


def m04_boot_clean():
    """M04：headless Chrome 冷启动，0 exception / 0 module 加载失败 / 回归名单可达。"""
    # 就绪等待上限 30 秒：空载实测就绪最大 3.3 秒（对抗审计 B，n=12）；机器满载 /
    # 两个沙箱并行时观测过 22 秒才就绪（对抗审计 D 在 9 秒的旧上限下报出环境性
    # 假红）——上限只够空载时会报出假红
    try:
        r = boot_probe.probe(timeout_s=30)
    except Exception as e:
        return result("M04", "冷启动零错误", "L1", "P0", "SKIP", "探针失败: %r" % e)
    if r.get("skip"):
        return result("M04", "冷启动零错误", "L1", "P0", "SKIP", r["skip"])
    ok = r.get("ok")
    return result("M04", "冷启动零错误", "L1", "P0",
                  "PASS" if ok else "FAIL",
                  "exceptions=%s module=%s ready=%s 回归名单 %s 个，不可达=%s"
                  % (r.get("exceptions", [])[:3], r.get("module_errors", [])[:3],
                     (r.get("mounts") or {}).get("ready"), r.get("regress_total"),
                     r.get("regress_missing")))


def m04c_boot_fault_shows_error():
    """M04c：模块图失败时页面必须把失败说出来（2026-12-03 对抗审计 B）。

    入口只有一个模块图：任一模块加载失败或求值期抛错，后面的模块（含 init.js）
    都不执行，整页不可操作——原来 81 个标签各自独立，同样的故障只坏一个功能。
    探针让 harness/fx.js 返回没有导出的脚本（依赖它的 import 在链接期就失败），
    打开非回归页：index.html 的自愈脚本重载一次仍失败后必须给出 #fcBootError
    与重试钮，而不是静默死页。"""
    try:
        r = boot_probe.probe(timeout_s=25, fault=("js/harness/fx.js",))
    except Exception as e:
        return result("M04c", "模块图失败时给出可见提示", "L1", "P1", "SKIP", "探针失败: %r" % e)
    if r.get("skip"):
        return result("M04c", "模块图失败时给出可见提示", "L1", "P1", "SKIP", r["skip"])
    return result("M04c", "模块图失败时给出可见提示", "L1", "P1",
                  "PASS" if r.get("ok") else "FAIL",
                  "ready=%s 页面状态=%s 异常=%s"
                  % (r.get("ready"), json.dumps(r.get("boot_error") or {}, ensure_ascii=False)[:300],
                     [e.get("desc", "")[:80] for e in r.get("exceptions", [])[:2]]))


def m04d_splash_waits_for_ui():
    """M04d：启动壳不许抢在界面可用之前退场（2026-12-03 对抗审计 B）。

    全盘模块化后入口不阻塞解析，壳脚本在 HTML 解析到 body 尾就开始计时；uiOk
    的兜底若从那里起算 3 秒，慢加载 / 满载下壳会先于界面可用而退场，用户面对
    一段按钮无响应的静态界面。探针给每个静态请求加 300ms 延迟，在文档创建前注入
    观测脚本，比较界面可用（fc-ui-ready）与壳开始退场（html.fc-ui-ready）的时刻。"""
    try:
        r = boot_probe.probe(timeout_s=45, delay=0.3, splash=True)
    except Exception as e:
        return result("M04d", "启动壳不早于界面可用退场", "L1", "P2", "SKIP", "探针失败: %r" % e)
    if r.get("skip"):
        return result("M04d", "启动壳不早于界面可用退场", "L1", "P2", "SKIP", r["skip"])
    sp = r.get("splash") or {}
    return result("M04d", "启动壳不早于界面可用退场", "L1", "P2",
                  "PASS" if r.get("ok") else "FAIL",
                  "界面可用 %s ms，壳退场 %s ms，异常=%s 模块错误=%s"
                  % (sp.get("uiReadyAt"), sp.get("exitAt"), r.get("exceptions", [])[:2],
                     r.get("module_errors", [])[:2]))


def _page(**kw):
    try:
        return Page(**kw)
    except Exception:
        return None


def m04b_cdp_paths_without_backend(root=None):
    """M04b：不依赖应用的 CDP 路径验证——用冷启动探针同款的静态服务（/api/ 全返回
    假 JSON）把 cdp_lib.Page 的 headless 路径走一遍。

    验证的是「回归脚本怎么取界面函数」这条链在真实页面上成立，而不碰正在运行的
    应用：就绪判据（READY / BOOTED）、回归名单经 regress.js 可达、可写名读写往返、
    L2 的典型调用形态（window.switchTab 是函数）、正常形态页面上**没有任何模块
    导出**上 window（全部导出名，不只是回归名单）。空后端下惰性状态（_hgFlow /
    _hgInput）尚未赋值，这里只核属性存在。
    应用未运行时本条照样能跑（M04 之外唯一不依赖应用的一条）。root：静态服务的
    工程根（默认本工程；变异自检传沙箱副本）。"""
    import socketserver
    import threading
    import cdp_lib
    port = boot_probe._free_port()
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", port), boot_probe._make_handler(port, root=root))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    real_url = cdp_lib._app_url
    cdp_lib._app_url = lambda: "http://127.0.0.1:%d/" % port   # 不读真实锚点
    bad = []
    try:
        pg = _page()
        if pg is None:
            return result("M04b", "CDP 库路径（无后端）", "L1", "P1", "FAIL",
                          "headless 回归页起不来（Chrome/Edge 缺失或 25 秒内未就绪）")
        try:
            if pg.ev(READY) is not True:
                bad.append("回归页未就绪")
            if pg.regress_unreachable():
                bad.append("回归名单不可达=%s" % pg.regress_unreachable())
            types = pg.regress_types()
            if not all(types.get(n) == "present" for n in regress_lazy()):
                bad.append("惰性状态属性缺失=%s" % {n: types.get(n) for n in regress_lazy()})
            rt = pg.regress_writable_roundtrip()
            if rt:
                bad.append("可写名读写往返=%s" % rt[:3])
            for expr, want in (("typeof window.switchTab", "function"), ("typeof window.connections", "object"),
                               ("typeof window._HG", "object")):
                if pg.ev(expr) != want:
                    bad.append("%s != %s" % (expr, want))
        finally:
            pg.close()
        pg2 = _page(regression=False)
        if pg2 is None:
            return result("M04b", "CDP 库路径（无后端）", "L1", "P1", "FAIL",
                          "headless 正常页起不来")
        try:
            if pg2.ev(boot_probe.BOOTED) is not True:
                bad.append("正常页未就绪")
            if pg2.ev("typeof window.__FC_REGRESS_READY__") != "undefined":
                bad.append("正常页加载了回归入口")
            leaked = export_leaks(pg2, root)
            if leaked:
                bad.append("正常页上模块导出出现在 window=%s（共查 %d 个导出名）"
                           % (leaked[:8], len(boot_probe.all_export_names(root))))
            # 对照：探针这条查询本身要能看见「挂上去」——壳托盘入口 openSettingsPanel
            # 是有意保留在 window 上的导出名，它在查询结果里，减掉之后才是泄漏
            if pg2.ev("typeof window.openSettingsPanel") != "function":
                bad.append("壳托盘入口 openSettingsPanel 不在 window 上（或泄漏查询本身是瞎的）")
        finally:
            pg2.close()
    finally:
        cdp_lib._app_url = real_url
        srv.shutdown()
    return result("M04b", "CDP 库路径（无后端）", "L1", "P1",
                  "PASS" if not bad else "FAIL", "；".join(bad)[:400])


def _skip_all(out, rows):
    for cid, name, pri in rows:
        out.append(result(cid, name, "L1", pri, "SKIP", "应用未运行（endpoint.json 不可达）"))
    return out


def run():
    out = [m04_boot_clean(), m04b_cdp_paths_without_backend(),
           m04c_boot_fault_shows_error(), m04d_splash_waits_for_ui()]
    pg = _page()
    if pg is None:
        return _skip_all(out, [
            ("M01r", "回归名单在应用下可达", "P0"),
            ("M03r", "回归可写名读写往返", "P0"),
            ("M05r", "模块导出不上 window", "P1"),
            ("M04r", "测试期无页面异常", "P0")])
    try:
        pg.clear_errs()
        # M01r：回归名单在真实后端下可达（惰性状态此时也该有值——面板已构建）
        lazy = sorted(regress_lazy())
        miss = pg.regress_unreachable()
        types = pg.regress_types()
        lazy_ready = sorted(n for n in lazy if types.get(n) in ("function", "object"))
        out.append(result("M01r", "回归名单在应用下可达", "L1", "P0",
                          "PASS" if not miss and len(lazy_ready) == len(lazy) else "FAIL",
                          "共 %d 名，不可达=%s；惰性状态已就绪 %d/%d（%s）"
                          % (len(regress_names()), miss[:10], len(lazy_ready), len(lazy),
                             lazy_ready)))
        # M03r：可写名字读写往返
        bad = pg.regress_writable_roundtrip()
        out.append(result("M03r", "回归可写名读写往返", "L1", "P0",
                          "PASS" if not bad else "FAIL",
                          "%d 个可写名，异常=%s" % (len(lazy), bad[:5])))
        errs = pg.drain_errs()
        out.append(result("M04r", "测试期无页面异常", "L1", "P0",
                          "FAIL" if errs else "PASS",
                          json.dumps(errs[:5], ensure_ascii=False) if errs else ""))
    finally:
        pg.close()

    # M05r：正常形态的页面（不带回归参数）上，没有任何模块导出在 window 上
    pg2 = _page(regression=False)
    if pg2 is None:
        out.append(result("M05r", "模块导出不上 window", "L1", "P1", "CHECK",
                          "正常形态的 headless 页起不来"))
        return out
    try:
        leaked = export_leaks(pg2)
        out.append(result("M05r", "模块导出不上 window", "L1", "P1",
                          "PASS" if not leaked else "FAIL",
                          "全部导出名里出现在 window 上的=%s（共查 %d 个）"
                          % (leaked[:10], len(boot_probe.all_export_names()))))
    except Exception as e:
        out.append(result("M05r", "模块导出不上 window", "L1", "P1", "CHECK", repr(e)))
    finally:
        pg2.close()
    return out


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
