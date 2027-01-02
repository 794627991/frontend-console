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
  M04e  超大会话在新画法的会话流上的表现（big_probe：合成的两种剧本——连续工作一整天、
        回合多——与本会话真实的回合清单，经接口桩喂给真实页面）：切到首屏、往前取到头、
        从头滚到底三段的耗时与挂着的行数都有上限，期间 0 异常
  M01r  连应用后端（cdp_lib.Page 的 headless 回归页）：回归名单在真实后端下可达，
        惰性状态（_hgFlow / _hgInput）在面板构建后要有值——探针页是空后端，
        验不到这一层
  M03r  回归名单里的可写名字读写往返不抛
  M05r  模块导出不上 window：另开一个**正常形态**的 headless 页（不带回归参数），
        查**全部**模块导出名（boot_probe.all_export_names，669 个），与挂上去的写法
        无关——2026-12-03 对抗审计 D：原来只查回归名单里的几十个，名单外的导出经
        globalThis / 别名 / Object.assign 挂回去全链路全绿
  M04r  测试期无页面异常

应用未运行时，M04 / M04b / M04c / M04d / M04e 之外用 SKIP 记录（这五条不依赖应用，也被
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
import big_probe  # noqa: E402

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
        # 75 秒：整份套件满载时界面可用可能十几秒才来，splash 的 30 秒兜底要有跑完的窗口
        r = boot_probe.probe(timeout_s=75, delay=0.3, splash=True)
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


def _sub_line(r):
    """探针结果里子窗格那一段：打开到画出来多久、几轮、挂着的最多多少行、滚到顶与贴底。"""
    m = (r.get("measured") or {}).get("subPane") or {}
    f, t, sc = m.get("first") or {}, m.get("top") or {}, m.get("scroll") or {}
    if not m:
        return "子窗格这一趟没跑"
    return ("子窗格 %s 毫秒画出来、宽 %s 像素，%s 轮（最后一轮 %s），挂着的最多 %s 行、共 %s 轮；"
            "滚到顶 %s（视口顶 %s），两帧之间最长 %s 毫秒、最长的长任务 %s 毫秒，%s"
            % (m.get("open_ms"), (m.get("box") or {}).get("width"), f.get("turns"), f.get("to"),
               m.get("rows_max"), m.get("vitems_max"), "到了" if t.get("reached") else "没到", t.get("turn"),
               sc.get("worst_gap_ms"), sc.get("longest_task_ms"), "贴着底" if m.get("stuckBottom") else "没贴着底"))


def _live_line(r):
    """探针结果里实时那一段：几步、落定了几步、最慢的一步是第几步、用了多久；压缩提示跳一格用了多久；自愈检查跑过之后
    窗格开过几次；逐字趟画上了几拍、到下一帧开头最慢多久、离底最多几像素、两帧之间最长多久。"""
    lv = (r.get("measured") or {}).get("live") or {}
    steps = lv.get("steps") or []
    if not lv:
        return "实时趟这一趟没跑"
    slow = max(range(len(steps)), key=lambda i: steps[i].get("ms") or 0) if steps else -1
    st = lv.get("stream") or {}
    beats = [b for b in st.get("beats") or [] if b.get("ok")]
    worst = lambda k: max([b.get(k) or 0 for b in beats] or [0])
    return ("实时趟 %s 步、落定 %s 步，最慢第 %s 步 %s 毫秒，压缩提示跳一格 %s 毫秒，自愈检查跑过之后窗格共开过 %s 次；"
            "逐字 %s 拍、画上 %s 拍，到下一帧开头最慢 %s 毫秒，离底最多 %s 像素，两帧之间最长 %s 毫秒"
            % (len(steps), sum(1 for x in steps if x.get("ok")), slow + 1, steps[slow].get("ms") if slow >= 0 else None,
               steps[12].get("ms") if len(steps) > 12 else None, (lv.get("heal") or {}).get("opens"),
               len(st.get("beats") or []), len(beats), worst("frame"), worst("gap"), (st.get("frames") or {}).get("max")))


def _m04e_line(label, r):
    """一份探针结果的结论行：(哪个源, 过没过, 量到了什么)。"""
    m = r.get("measured") or {}
    sc = m.get("scroll") or {}
    rf, fx, rl = m.get("rail_first") or {}, m.get("rail_far") or {}, m.get("rail") or {}
    return (label, "PASS" if r.get("ok") else "FAIL",
            "全量 %s 行；首屏 %s 毫秒，这一拍导轨 %s 枚（清单 %s 项、手里 %s 行）；取到头 %s 毫秒、%s 页；"
            "滚到底 %s 步 %s 毫秒，两帧之间最长 %s 毫秒、最长的长任务 %s 毫秒，挂着的行最多 %s、回合最多 %s；"
            "历史都在手里时导轨 %s 枚逐枚点最慢一跳 %s 毫秒；只有一窗时点窗口之外的第 %s 枚 %s 毫秒、"
            "点第一问 %s 毫秒；%s；%s；分段计时 %s；问题=%s"
            % (r.get("shape", {}).get("rows"), m.get("first_ms"), rf.get("ticks"), rf.get("list"), rf.get("proj"),
               m.get("to_top_ms"), m.get("pages"),
               sc.get("steps"), sc.get("ms"), sc.get("worst_gap_ms"), sc.get("longest_task_ms"),
               sc.get("mounted_max"), sc.get("units_max"),
               rl.get("ticks"), rl.get("slowest"), fx.get("k"), fx.get("ms"), (fx.get("first") or {}).get("ms"),
               _sub_line(r), _live_line(r), r.get("clock"), r.get("problems")))


def m04e_big_session(bases=None, with_real=True):
    """M04e：超大会话在新画法的会话流上的表现（big_probe：合成的两种剧本与本会话真实的回合清单经接口桩喂给真实页面，
    不依赖应用）。切到首屏、往前取到头、从头滚到底三段的耗时与挂着的行数都有上限，期间 0 异常；导轨在首屏这一拍就照快照带的清单
    画齐，历史都在手里时逐枚点落点都对，只有尾部一窗时点窗口之外的那一枚先把历史取到那个回合再跳。三个数据源各跑一遍：
    合成的「一整天」（十几个回合、每个都大）、合成的「回合多」（一百五十个回合、近万行：做完的回合过程收进「已工作」之后
    全篇还有几十屏），与本会话真实的回合清单（只留工程内 .temp，不在就只有合成的两份）。bases：合成的两份里已经跑过的
    结果，按剧本名给（{"day": 结果, "many": 结果}），给了的不再跑；with_real 为假不要本会话的那份。
    实时是第四趟：手里只有尾部一窗的时候接口桩一步一步推增量帧（回合起跑、工具与子代理起跑、注册表比投影先说它结束、
    回合收尾、续派、点停止之后后端的中断帧、压缩），会话页跟着记的账逐笔对——最近工具、回合历史、子代理档案、发给
    子代理的消息、待办清单；行跟着档案停，点停止之后消息区里没有游离的行。另量三笔：自愈检查跑过之后子代理窗格没被
    重开；续派的消息在窗格关掉再开之后还在；逐字趟——单独开的回合里一条思考行点开着逐字流出，每一拍长高了到达的那一帧
    就贴着底、动的只有这一行、每拍从帧进仓库到下一帧开头多久。"""
    name = "超大会话：首屏 / 取到头 / 滚到底 / 实时"
    lines, skips = [], []
    for label, real, script in (("合成", None, "day"), ("合成·回合多", None, "many"), ("本会话", big_probe.REAL_TURNS, None)):
        if real and not (with_real and os.path.isfile(real)):
            continue
        try:
            r = None if real else (bases or {}).get(script)
            if r is None:
                r = big_probe.probe(real=real, script=script)
        except Exception as e:
            return result("M04e", name, "L1", "P1", "SKIP", "%s：探针失败 %r" % (label, e))
        if r.get("skip"):
            skips.append("%s：%s" % (label, r["skip"]))
            continue
        lines.append(_m04e_line(label, r))
    if not lines:
        return result("M04e", name, "L1", "P1", "SKIP", "；".join(skips))
    return result("M04e", name, "L1", "P1", "PASS" if all(s == "PASS" for _, s, _ in lines) else "FAIL",
                  " | ".join("%s %s：%s" % (label, s, d) for label, s, d in lines))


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
           m04c_boot_fault_shows_error(), m04d_splash_waits_for_ui(), m04e_big_session()]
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
