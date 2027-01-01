# -*- coding: utf-8 -*-
"""超大会话冷启动探针：合成的那份超大会话经接口桩喂给真实页面（headless Chrome），量新画法的会话流。

走的是冷启动探针（boot_probe）那条不依赖应用的路：静态服务 + headless Chrome + 隔离的调试口，不连正在运行的
工具。与它不同的只有接口——这里认三条：
  /api/harness/v4/stream    订阅流：先回 ack，再推首屏那一窗的快照，之后定时发心跳，连接一直开着
  /api/harness/v4/older     往前补页与导轨直达：按 before / limit 从全量投影里切，取法与真后端相同；导轨点窗口之外的
                            回合时前端拿它直达（before 取目标行之后 200 行、limit 取满，页从目标行起、只取一页）
  订阅流带 topic=sub:<代理号>   同一条订阅流，回的是子代理形态的那一份：整份一次给、没有更早的页
  /api/harness/agents       子代理注册表：实时趟里按应答队列回（队列空了回 {"ok": false}）
  /__probe/push、/__probe/reg    只给实时趟用的两个开关：把剧本的第 i 步推上订阅流 / 把第 i 份注册表应答放进队列
其余接口一律回 {"ok": false}。数据由 tests/helpers/big_session.py 在子进程里出（固定种子，形态照连续工作一整天的
会话），落在工程内 .temp；给了 real 就换成那份真实的回合清单（同一个归约器、同一套帧）。

量三段，数都是页面自己报的（毫秒）：
  首屏     切到这个会话，到时间线画出来；此刻挂着的行都在尾部一窗之内
  取到头   从首屏起一路往前补页，到投影的第一行
  导轨     回合导航轨出来了、历史也到了头；逐枚点过去，那个回合的顶边落在视口顶上（最后一枚贴底）——用户对导轨
           只有一个要求（用户拍板「我只有一个要求，跳转准确就行，怎么做你看着办」）
  滚到底   从头滚到底：挂着的行与回合最多到多少（屏外的不挂）、两帧之间最长的一段、最长的长任务
  子窗格   同一份会话按子代理投影的形态开在子窗格里（第三趟）：打开到时间线画出来、头上写的是谁、轮数全在
           手里、屏外的行不挂、滚到顶是最早那一轮、结论在最后一轮的最后、滚回底贴着
  实时     只有一窗的那一趟接着推增量帧（第四趟）：回合起跑、工具起跑与收尾、派出子代理、注册表比投影先说它结束、
           回合收尾、续派、点停止之后后端的中断帧、压缩——会话页跟着记的那几本账（最近工具、回合历史、子代理档案、
           发给子代理的消息）逐笔对，行跟着档案停，消息区里没有多出游离的行
  逐字     还是那一趟的后半（实时趟的剧本接到逐字上）：单独开一个回合，一条思考行点开着逐字流出——每一拍长高了，
           到达的那一帧就贴着底；每一拍动的只有这一行；每一拍从帧进仓库到画完、到下一帧开头各多久、两帧之间最长
           隔多久。另量回合在跑、一个字还没出的那一段：页面里动的全在运行指示里
  切标签页 实时趟之后、同一页上：切到别的标签页再切回来（会话流是 React 根，切走时不许对它做快照、清空）——切回之后
           内容还在，贴着底的还贴着底（内容没变的、藏着的时候最后一轮长高的各一组）；翻在历史中间再切走切回，读在哪儿
           还在哪儿、视口顶还是那个回合、不被拽底（判据见 _tab_problems）；
           滚到顶、滚回底列表都跟着换
  底部一行 输入卡的底部一行整行是 React 画的（判据见 _foot_problems）：各颗钮按顺序都是这一行的直接子元素、排在
           同一行里、起步时的字对
  上部     输入卡的头（项目目录 chip、成员说明）、附件条、引用条是 React 画的（判据见 _upper_problems）：项目 chip 写着
           「选择项目 ▾」，成员说明、附件条、引用条起步时不画
  ⋯ 菜单  第一趟页面上、子窗格那一趟之前（判据见 _menu_problems）：宽屏时 ⋯ 藏着；把输入卡挤窄 ⋯ 出来、左边的钮
           藏起来；点它开菜单、再点 / 点外面 / 变宽都收起；点菜单里的「权限」，弹层贴着 ⋯

fault 给了就是变异自检：first（首屏帧给成空的）、older（补页接口一律回失败）——探针必须报 FAIL 并说出原因；
slowpoll（只把首屏轮询的间隔拉长，页面本身不变）——探针必须照样 PASS：首屏的读数不靠轮询。

落盘只有两处，都在工程内 .temp（boot_probe.tmp_base，要另指位置用 FC_TEST_TMP）：合成器的账本与出的帧——它自己
核过；headless 浏览器的配置目录——由这里指定，浏览器自己报不出它的目录，与冷启动探针同一个口径。
"""
import datetime
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(_HERE))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import boot_probe  # noqa: E402

SID = "big-probe"               # 页面切过去的会话号：接口桩按它应答，不看有没有这个会话
WINDOW = (1280, 800)            # headless 的窗口
LIMIT_MS = 60000                # 页面里每一段（出首屏、取到头、滚到底）各自的上限
PAGE_LIMIT_MS = 15000           # 往前取页：一页等这么久还没接上就算卡住
KA_SECONDS = 5                  # 订阅流的心跳间隔
REAL_TURNS = os.path.join(ROOT, ".temp", "unify", "verify", "real_turns.json")   # 本会话真实的回合清单（不入库）
MAX_FIRST_MS = 8000             # 首屏：切过去到时间线画出来
MAX_TOP_MS = 40000              # 取到头：几十页，每页一个往返
MAX_TASK_MS = 1000              # 滚动期间最长的一个长任务
MAX_JUMP_MS = 21000             # 导轨点一枚、它的头到了手里之后到落定（校准）。产品的校准是
                                # 「没进展才放手、绝对上限 20 秒」（慢机器上一帧几百毫秒，逼近的路上不许按总时长放手），
                                # 这里要等得过它，否则产品还在逼近就被判了落点不对
MAX_PAGE_MS = 2000               # 等历史：直达只取一页，这是那一页的上限。接口桩是本地内存，一页要两秒已经是整机被拖慢到
                                # 别的判据都不可信的程度；等页的时间不计进校准的账
SUB_AGENT = "probeagent0001"      # 子窗格那一趟：这个子代理的代理号（接口桩按它应答，不看有没有这个子代理）
SUB_TID = "probe-sub-1"          # 它的 tab 键
SUB_TYPE = "Task"
SUB_LABEL = "子代理"             # 这个类型在窗格头上写出来的样子（sessions.js 的 _AGENT_LABEL 里 Task 那一项；那边改了这里跟着改）
SUB_DESC = "看看超大会话在子窗格里是什么样"
MAX_SUB_MS = 4000                 # 子窗格：打开到时间线画出来（全量一次到手）
LIVE_AGENT = "probeagent0002"      # 实时趟：剧本里派出去的子代理的代理号
LIVE_OLD_AGENT = "probeagent0009"  # 实时趟：只在注册表里有的一个做完了的子代理（回放档按类型 + 短题补代理号，对它）
LIVE_DESC = "实时趟派出去的子代理"
LIVE_OLD_DESC = "回放档里的老任务"
LIVE_TURNS = ("turn_live1", "turn_live2", "turn_live3")   # 实时趟那三个回合的回合号
LIVE_TODOS = ({"content": "实时趟的待办", "status": "in_progress", "activeForm": "正在跑实时趟"},
              {"content": "已经做完的", "status": "completed"})   # 实时趟第二个回合里 AI 更新的待办清单
MAX_LIVE_MS = 4000                 # 实时趟：一步帧推出去到页面上的账落定
STREAM_TURN = "turn_live4"           # 逐字趟：单独开的一个回合
STREAM_ROWS = 24                     # 逐字趟：思考行第一批字符之后逐字追加这么多拍
STREAM_FIRST = "先想一步。\n"        # 思考行的第一批字符
STREAM_LINE = "再往下想一步，把这一步的来龙去脉看清楚。\n"   # 之后每一拍追加的一行（带换行，展开的思考体才长高）
BODY_FIRST = "先说结论：**改完了**，正文从整块出来改成逐字流出。\n"   # 正文逐字趟：正文行的第一批字符
# 正文逐字趟：之后每一拍追加的一段——段落、标题、无序列表、有序列表、表格、引用、代码围栏各来一遍；表格与围栏一行一拍
# （还在长的那一块每拍整块重画，长表格、长代码块在长的时候每拍多久才量得到）
BODY_PARTS = (
    "\n## 改了什么\n",
    "\n- 新增 `mdstream.js`：按块稳定的推进器\n",
    "- `items.jsx` 里加了 `MarkdownLive`\n",
    "- 定稿之后整段重渲一次，与定格态一样\n",
    "\n1. 稳定下来的块画上去就不再动\n",
    "2. 还在长的最后一块每拍重画\n",
    "\n### 一张表\n",
    "\n| 项 | 之前 | 现在 |\n",
    "|---|---|---|\n",
) + tuple("| 第 %d 项 | 跟着重画 | 只在长出来那一拍 |\n" % i for i in range(1, 11)) + (
    "\n> 引用一段：逐字流出的时候，前面的块画上去就不再动。\n",
    "\n```js\n",
) + tuple("console.log('第 %d 行', step('第 %d 段'));\n" % (i, i) for i in range(1, 15)) + (
    "```\n",
    "\n最后一段收尾：[链接](https://example.com) 与 `行内代码` 都在，**粗体**也在。\n",
)
BODY_ROWS = len(BODY_PARTS)          # 正文逐字趟：正文行第一批字符之后逐字追加这么多拍
MAX_BEAT_MS = 60                     # 逐字趟：一拍从帧进仓库到下一帧开头的上限
MAX_FRAME_GAP_MS = 100               # 逐字趟：两帧之间最长隔多久
MIN_BODY_STABLE = 6                  # 正文逐字趟：这一趟里至少稳定下来这么多块（少了「稳定的不重画」量不到）
MAX_BODY_JUMP_PX = 2                 # 正文逐字趟：定稿（换成整段渲染）前后这一块的高度差上限
MAX_BODY_WAIT_MS = 1500              # 正文逐字趟：一拍从推出去到帧进仓库最多等这么久（每拍正常几毫秒；上限只给「该动的没画上」早停用）
MIN_GREW = 5                         # 逐字趟：展开的思考体至少长高这么多拍（长高了才量得到「到达那一帧就贴底」）
AT_BOTTOM = 4                        # 离底不超过这么多像素算贴着底（与 flow/follow.js 的 AT_BOTTOM_PX 是同一个数）
RACE_SHIFT = 100                 # 滚到底之后那一步：同一个帧回调里脚本把滚动位置往下挪多少
RACE_GROW = 40                   # 同一步：视口上方挂着的那一行长高多少
SUB_PUSH_TEXT = "切回这个 tab 之后到的一行"   # 子窗格趟：激活 tab 之后往它的流里推来的一行
TAB_WAIT_MS = 400                # 切标签页那一趟：切走、切回之后各等这么久再读
TAB_GROW_PX = 600                # 切标签页那一趟：贴着底切走之后，藏着的时候往最后一轮里塞多高的一块（模拟后台回复还在长）
MAX_TAB_DRIFT_PX = 4             # 切标签页那一趟：翻在历史中间切走再切回，滚动位置不许挪超过这么多像素
SLOW_POLL_MS = 500               # slowpoll：首屏那段「时间线出来没有」的轮询间隔。要长过「时间线出现 + 开头那一页补页
                                 # 接上」的最坏时刻——拿掉观察器之后轮询醒来时补页一定已经接上，那条变异自检的对照才确定
MAX_HEADER_PX = 60               # 顶栏这一行的高度上限（量到的在四十多；撑高说明里面换了行）
PRESS_WAIT_MS = 450              # 点开那一趟：点完等这么久再读（盖过过程段 0.3 秒的高度过渡）
MAX_PRESS_MOVE_PX = 1            # 点开那一趟：用户点的那颗按钮允许挪这么多像素（亚像素的抖动）
MAX_PRESS_GAP_PX = 3             # 点开那一趟：贴着底点开之后离底该是长出来的量，差这么多像素以内算对
PRESS_SCROLL_PX = 120            # 点开那一趟：点完马上往上滚这么多（用户翻走了：不许被按回那颗按钮）

# 页面里跑的那一段（切标签页）：贴着底记下消息区的样子，切到别的标签页再切回来再记一次；翻到历史中间照样切走切回
# 一趟；然后滚到顶、滚回底各记一次。挂着的行、末尾的正文、最上面挂着的那一轮、滚动位置、离底多远与列表总高，都是页面
# 自己报的数。
_DRIVE_TAB = r'''async function (CFG) {
  const out = {};
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const frame = () => new Promise((r) => requestAnimationFrame(() => r()));
  const util = await import('./web/js/core/util.js');
  const tabs = await import('./web/js/core/tabs.js');
  const host = document.querySelector('[data-hg-flow]');
  if (!host) { out.skip = '会话面板没建出来'; return out; }
  out.active = util.activePortId;
  // 空后端的页面上只有会话这一个标签页：往终端区里挂一个别的面板，切换才会把会话的面板藏起来
  const wrap = host.closest('.term-area');
  const area = document.createElement('div');
  area.className = 'term-area';
  area.dataset.portId = 'probe:other';
  // 加进去时先藏着：可见的话它跟会话面板平分终端区的高度，切走之前的读数就是在压扁到一半的视口上量的
  area.style.display = 'none';
  wrap.parentNode.appendChild(area);
  const snap = () => {
    const all = host.querySelectorAll('.fl-root [data-row]');
    const n = all[all.length - 1];
    const first = host.querySelector('.fl-root [data-key]');
    return { root: !!host.querySelector('.fl-root'), items: host.querySelectorAll('.fl-root .fl-vitem').length,
             rows: host.querySelectorAll('.fl-root [data-row]').length, last: n ? n.getAttribute('data-row') : '',
             first: first ? first.getAttribute('data-key') : '', top: host.scrollTop,
             gap: host.scrollHeight - host.scrollTop - host.clientHeight, sh: host.scrollHeight };
  };
  const settle = async () => { await frame(); await frame(); await sleep(CFG.wait); };
  // 贴着底起步（实时趟收尾之后页面本来就停在底部，这里再按一次：前提由这一趟自己保证，判据才不落空）
  host.scrollTop = host.scrollHeight;
  await settle();
  out.before = snap();
  tabs.switchTab('probe:other');
  await settle();
  out.away = { active: util.activePortId, hidden: getComputedStyle(wrap).display === 'none',
               root: !!host.querySelector('.fl-root'), items: host.querySelectorAll('.fl-root .fl-vitem').length };
  tabs.switchTab('harness:gui');
  await settle();
  out.after = snap();
  // 贴着底再切走一趟，藏着的时候最后一轮长高了（后台回复还在继续的样子）：切回来得贴回底。这一组才量得出「切回标签页
  // 谁负责贴底」——内容没变的那一组，滚动位置是浏览器自己留着的。长在最后一轮上（常驻文档流，不进虚拟列表）
  const tail = host.querySelector('.fl-root .fl-vtail');
  const pad = document.createElement('div');
  pad.style.height = CFG.grow + 'px';
  tabs.switchTab('probe:other');
  await settle();
  if (tail) tail.appendChild(pad);
  await sleep(CFG.wait);
  tabs.switchTab('harness:gui');
  await settle();
  out.grow = snap();
  out.grow.grown = out.grow.sh - out.after.sh >= CFG.grow - 4;
  pad.remove();
  await settle();
  // 翻到历史中间再切走切回一趟：读在哪儿，切回来的还在哪儿——不许被拽到底
  host.scrollTop = Math.max(0, (host.scrollHeight - host.clientHeight) / 2);
  await settle();
  out.midBefore = snap();
  tabs.switchTab('probe:other');
  await settle();
  out.midAway = { hidden: getComputedStyle(wrap).display === 'none' };
  tabs.switchTab('harness:gui');
  await settle();
  out.midAfter = snap();
  // 切回之后列表还得是活的：滚到顶再滚回底，挂着的回合要跟着换
  host.scrollTop = 0;
  await settle();
  out.top = snap();
  host.scrollTop = host.scrollHeight;
  await settle();
  out.bottom = snap();
  area.remove();
  return out;
}'''


# 页面里跑的那一段（⋯ 菜单）：输入卡底部一行整行是 React 画的（composer/foot.jsx）。宽屏先记一遍各颗钮看得见看不见；
# 把输入卡挤窄（卡片自己的宽度观察随之把「有多窄」写进界面状态）再记一遍；然后点 ⋯：开、再点关、开了点外面关、开了点
# 菜单里的「权限」看弹层贴不贴着 ⋯（模型那一项要先拉模型表，这个页面没有）、窄屏下开着菜单又变宽看它收不收。
# 点的都是合成的 click（这一条链只认 click）。排在开窗格的那些趟之前：窗格一开会话面板就窄了，起步不再是宽屏。
_DRIVE_MENU = r'''async function (CFG) {
  const out = {};
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const frame = () => new Promise((r) => requestAnimationFrame(() => r()));
  const HG = window._HG;
  const card = document.querySelector('.hg-input-card');
  const foot = card && card.querySelector('.hg-card-foot');
  const more = foot && foot.querySelector('[data-hg-more]');
  if (!more) { out.skip = '输入卡底部一行里的 ⋯ 没建出来'; return out; }
  const q = (sel) => foot.querySelector(sel);
  const shown = (sel) => { const n = q(sel); if (!n) return null; const r = n.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const menu = () => q('[data-hg-moremenu]');
  const opened = () => {
    const m = menu();
    if (!m) return { menu: false };
    const r = m.getBoundingClientRect();
    return { menu: true, open: more.classList.contains('open'), w: Math.round(r.width), h: Math.round(r.height),
             items: Array.from(m.querySelectorAll('[data-hg-more-item]')).map((b) => b.getAttribute('data-hg-more-item')),
             perm: (m.querySelector('[data-hg-more-permval]') || {}).textContent || null,
             think: (m.querySelector('[data-hg-more-thinkval]') || {}).textContent || null,
             model: (m.querySelector('[data-hg-more-modelval]') || {}).textContent || null };
  };
  const look = () => ({ narrow: HG.narrow, cls: card.className, menu: !!menu(),
                        more: shown('[data-hg-more]'), att: shown('[data-hg-att]'), think: shown('[data-hg-think]'),
                        model: shown('[data-hg-model]'), ring: shown('[data-hg-cost]'), send: shown('[data-hg-send]') });
  const settle = async () => { await frame(); await frame(); await sleep(80); };
  const until = async (ok) => {
    const t0 = performance.now();
    while (performance.now() - t0 < CFG.limit) { if (ok()) return true; await sleep(10); }
    return false;
  };
  out.wide = look();
  const before = card.style.maxWidth;
  card.style.maxWidth = '520px';
  await settle();
  out.narrow = look();
  more.click();
  await settle();
  out.opened = opened();
  more.click();
  await settle();
  out.closedByMore = opened();
  more.click();
  await settle();
  document.body.click();
  await settle();
  out.closedByOutside = opened();
  more.click();
  await settle();
  const item = menu() && menu().querySelector('[data-hg-more-item="perm"]');
  out.picked = !!item;
  if (item) {
    item.click();
    const there = await until(() => !!document.querySelector('.hg-pop.perm'));
    const pop = document.querySelector('.hg-pop.perm');
    const pr = pop ? pop.getBoundingClientRect() : null;
    const mr = more.getBoundingClientRect();
    out.pop = { there: there, menu: !!menu(),
                left: pr ? Math.round(pr.left) : null, top: pr ? Math.round(pr.top) : null,
                right: pr ? Math.round(pr.right) : null, bottom: pr ? Math.round(pr.bottom) : null,
                moreLeft: Math.round(mr.left), moreTop: Math.round(mr.top), moreRight: Math.round(mr.right) };
    // 关掉弹层：点顶栏的空白处（卡片上的点击委托把它当「点了弹层之外」）
    const top = document.querySelector('.hg-top');
    if (top) top.click();
    await settle();
    out.popGone = !document.querySelector('.hg-pop.perm');
  }
  more.click();
  await settle();
  out.reopened = opened();
  card.style.maxWidth = before;
  await settle();
  out.widened = look();
  out.closedByWiden = opened();
  card.style.maxWidth = '280px';
  await settle();
  out.tight = look();
  card.style.maxWidth = before;
  await settle();
  out.restored = look();
  return out;
}'''


# 页面里跑的那一段：切到会话，量首屏、取到头、点导轨、滚到底，把数报回来。取用 window.switchTo / window._hgFlow /
# window._HG / window.buildClaudeHarnessTab（都在回归名单里）。空后端的页面上会话面板还没建（消息区是惰性状态），
# 先把它建出来；滚动容器就是消息区自己（_hgFlow）。分两趟（CFG.mode）：scroll 照旧从头走一遍；rail 只点导轨——
# 手里只有尾部一窗的时候点窗口之外的那一枚，先把历史取到那个回合在手里再跳。滚到底之后有一步确定性实验：同一个帧
# 回调里上方一行长高、脚本把滚动位置往下挪，脚本滚的量不许被盖掉（判据见 _race_problems）。
# 子窗格是另一段（_DRIVE_SUB）：同一页上在头一趟之后跑，入口是会话页的 _subReplay；滚完之后点 tab 条上它自己那一格、
# 再推来一行——窗格的流不许被停（判据见 _sub_problems）。
# 实时是另一段（_DRIVE_LIVE）：点导轨那一趟之后、同一页上跑，接口桩一步一步推增量帧，页面每一步等账落定再读。
# 切标签页是另一段（_DRIVE_TAB）：实时趟之后、同一页上跑，贴着底切走切回、翻在历史中间切走切回，列表还得是活的、
# 滚动位置各归各（判据见 _tab_problems）。
_DRIVE = r'''async function (CFG) {
  const out = {};
  if (!window._hgFlow && typeof window.buildClaudeHarnessTab === 'function') {
    try { window.buildClaudeHarnessTab({}); } catch (e) { out.buildError = String((e && e.message) || e); }
  }
  const host = window._hgFlow;
  if (!host) { out.noHost = true; return out; }
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const frame = () => new Promise((r) => requestAnimationFrame(() => r()));
  const cur = () => (window._HG.v4Cur && window._HG.v4Cur.store) || null;
  const firstRow = () => { const s = cur(); return s && s.snap.rows.length ? s.snap.rows[0].rowId : 0; };
  const hasOlder = () => !!(cur() && cur().snap.older);
  // 取页在途的请求数（等「取页收尾了没有」用）：只认补页接口；包在页面自己改写地址的那一层 fetch 包装外面
  let olderBusy = 0;
  const fetch0 = window.fetch;
  window.fetch = function (input, init) {
    const hit = String(typeof input === 'string' ? input : (input && input.url) || '').indexOf('/api/harness/v4/older') >= 0;
    if (hit) olderBusy++;
    const p = fetch0.call(window, input, init);
    return hit ? p.then((r) => { olderBusy--; return r; }, (e) => { olderBusy--; throw e; }) : p;
  };
  // 等取页收尾、首行号稳住 ms 毫秒：开头那个被截断的回合自动补齐（一页接一页）、上一跳为它取的历史都落定之后才算。
  // 稳定窗从最近一次变化起算——首行变了、在途的请求数变了都算：后端慢的时候两页之间的空档比稳定窗还长，只看首行号
  // 稳多久（或者把等在途的时间也计进去）会在两页之间判成稳了，点下去正赶上一页在途
  const settled0 = async (ms) => {
    let calmAt = 0, was = firstRow(), busy = olderBusy;
    for (;;) {
      const row = firstRow();
      if (!calmAt || row !== was || olderBusy !== busy) { was = row; busy = olderBusy; calmAt = performance.now(); }
      if (!olderBusy && performance.now() - calmAt >= ms) return;
      await sleep(10);
    }
  };
  const query = (sel) => host.querySelectorAll('.fl-root ' + sel).length;
  const units = () => query('.fl-vitem') + (host.querySelector('.fl-root .fl-vtail') ? 1 : 0);
  const tasks = [];
  try {
    new PerformanceObserver((l) => { for (const e of l.getEntries()) tasks.push(e.duration); })
      .observe({ entryTypes: ['longtask'] });
  } catch (e) { out.noLongTask = true; }

  // 首屏的读数取自「时间线第一次出现在页面上」的那一刻：盯着消息区的变动，时间线一插进来就同步读。等到定时器
  // 轮询醒来再读靠不住——开头那个被截断的回合自动补齐的那一页，可能在轮询醒来之前就接上了，首屏慢一点的那一遍
  // 就会读成「首屏 + 一页」。观察器的回调是微任务，早于任何请求的回包
  const timelineUp = () => !!(host.querySelector('.fl-root .fl-vlist') && host.querySelector('.fl-root .fl-vtail'));
  const readFirst = () => {
    // 初次提交时虚拟行还没排上，页面上挂着的是常驻文档流的最后一轮里的行
    const ids = Array.from(host.querySelectorAll('.fl-root [data-row]'))
      .map((el) => Number(el.getAttribute('data-row').slice(1)));
    return { proj: cur() ? cur().snap.rows.length : 0, from: firstRow(), older: hasOlder(),
             rows: ids.length, min: ids.length ? Math.min.apply(null, ids) : 0,
             max: ids.length ? Math.max.apply(null, ids) : 0 };
  };
  let firstSeen = null;
  const watching = new MutationObserver(() => { if (!firstSeen && timelineUp()) firstSeen = readFirst(); });
  watching.observe(host, { childList: true, subtree: true });
  const t0 = performance.now();
  window.switchTo(CFG.sid);
  while (performance.now() - t0 < CFG.limit) {
    if (timelineUp()) break;
    if (host.querySelector('.fl-root .fl-empty')) break;
    await sleep(CFG.poll || 4);
  }
  watching.disconnect();
  out.first_ms = Math.round(performance.now() - t0);
  out.timeline = timelineUp();
  const firstBox = host.querySelector('.fl-root');
  out.painted = firstBox && firstBox.firstElementChild ? firstBox.firstElementChild.className : '';
  if (!out.timeline) {
    out.status = cur() ? cur().status : 'no store';
    return out;
  }
  // 观察器没赶上（时间线不是插进来的那种出现方式）才退回此刻同步读；是哪一种记在 firstReadBy 里
  out.first = firstSeen || readFirst();
  out.firstReadBy = firstSeen ? 'mutation' : 'poll';
  // 导轨在首屏这一拍就画齐了：刻度是快照带的回合清单，不靠手里有多少行（此刻只有尾部一窗，更早的一页都还没取）
  const rail = document.querySelector('[data-hg-rail]');
  const turns = () => (cur() && cur().snap.turns) || [];
  out.rail_first = { shown: !!(rail && rail.classList.contains('show')),
                     ticks: rail ? rail.querySelectorAll('.fl-rail-t').length : 0,
                     list: turns().length, proj: cur() ? cur().snap.rows.length : 0 };
  // 顶栏（交给 React 画的那两块，判据见 _header_problems）：标题、目录、状态词画没画出来、排在不在一行里
  const top = document.querySelector('.hg-top');
  const box = (sel) => {
    const n = top && top.querySelector(sel);
    if (!n) return null;
    const r = n.getBoundingClientRect();
    return { text: n.textContent, cy: Math.round(r.top + r.height / 2), w: Math.round(r.width) };
  };
  out.header = { h: top ? Math.round(top.getBoundingClientRect().height) : 0,
                 title: box('[data-hg-title]'), cwd: box('[data-hg-cwd]'), state: box('[data-hg-state]') };
  // 输入卡底部一行的上下文圆环（交给 React 画的，判据见 _ring_problems）：画没画出来、里面有没有底轨
  const ring = document.querySelector('[data-hg-cost]');
  out.ring = { there: !!ring, track: !!(ring && ring.querySelector('svg.hg-ctx-ring > circle')),
               pct: (ring && ring.querySelector('.hg-ctx-pct') || {}).textContent || null,
               warn: !!(ring && ring.classList.contains('warn')) };
  // 输入卡的底部一行（整行交给 React 画的，判据见 _foot_problems）：从左到右都是谁、各颗钮排在不在一行里、起步时的字
  const card = document.querySelector('.hg-input-card');
  const footEl = card && card.querySelector('.hg-card-foot');
  const fbtn = (sel) => {
    const n = card && card.querySelector(sel);
    if (!n) return null;
    const r = n.getBoundingClientRect();
    return { text: n.textContent, title: n.title || '', cy: Math.round(r.top + r.height / 2), w: Math.round(r.width) };
  };
  const KINDS = ['more', 'att', 'snip', 'perm', 'skill', 'mcp', 'team', 'cost', 'think', 'model', 'send'];
  out.foot = { order: footEl ? Array.from(footEl.children).map((n) =>
                 KINDS.find((k) => n.hasAttribute('data-hg-' + k)) || (n.classList.contains('hg-flex1') ? 'flex' : n.className)) : null,
               menu: !!(footEl && footEl.querySelector('[data-hg-moremenu]')), team: !!fbtn('[data-hg-team]'),
               narrow: !!(card && card.classList.contains('hg-narrow')) };
  KINDS.forEach((k) => { if (k !== 'team') out.foot[k] = fbtn('[data-hg-' + k + ']'); });
  // 输入卡的上部（交给 React 画的三块，判据见 _upper_problems）：头里的项目 chip 写着什么、成员说明有没有、
  // 附件条与引用条起步时画没画
  const around = (sel) => card && card.parentElement.querySelector(sel);
  const proj = around('[data-hg-proj]');
  const projName = proj && proj.querySelector('[data-hg-projname]');
  out.upper = { proj: proj ? { text: proj.textContent.replace(/\s+/g, ' ').trim(), w: Math.round(proj.getBoundingClientRect().width) } : null,
                name: projName ? projName.textContent : null, tag: !!around('[data-hg-membertag]'),
                atts: !!around('.hg-atts'), quote: !!around('.hg-quote') };

  // 导轨自己（判据见 _rail_self_problems）：没有翻页钮；刻度区的滚动条不露（既不露原生条，也不挂全站的渐隐条——锚点上
  // 不许有 .hg-fade-sb）；刻度大小统一：不带档位类名、画出来一样宽、都一样高、也没有排密的类名；高亮那一枚在轨的可见
  // 范围里；装不下时在轨上滚四下（最上面、三分之一、五分之四、最下面），每一下都停在自己滚到的地方——高亮没换就不许
  // 动轨的滚动位置（每次提交都把高亮那枚拽回正中的话，轨等于翻不动）；两头渐隐的类名跟着滚动位置走。量完滚回原处
  const railSelf = async (rail, list) => {
    const sc = rail && rail.querySelector('.fl-rail-scroll');
    if (!rail || !sc) return null;
    const items = Array.from(rail.querySelectorAll('.fl-rail-t'));
    const sizeOf = (n) => { const i = n.querySelector('i'); const r = i ? i.getBoundingClientRect() : null; return r ? [Math.round(r.width), Math.round(r.height)] : null; };
    const uniq = (a) => Array.from(new Set(a.map((x) => JSON.stringify(x))));
    // 普通刻度一样大（9/2）；高亮的那一枚照旧略宽（15 像素，按钮内宽约 14）；只有这两种，没有按行数分出来的第三档。
    // 量之前先把刻度上的过渡走完：刻度的宽度带 0.15 秒的过渡，这一段紧跟在逐枚点之后、等落定只等八帧（与过渡的时长
    // 相当），上一次的高亮偶尔还在往回收的半路上——那时量到的是中间值，不是刻度的大小
    await Promise.all(rail.getAnimations({ subtree: true })
      .filter((a) => isFinite(a.effect.getComputedTiming().endTime)).map((a) => a.finished.catch(() => {})));
    const plain = items.filter((n) => !n.classList.contains('act')).map(sizeOf).filter(Boolean);
    const actEl = items.find((n) => n.classList.contains('act'));
    const out = { pg: rail.querySelectorAll('.fl-rail-pg').length, bar: getComputedStyle(sc).scrollbarWidth,
                  fade: rail.querySelectorAll('.hg-fade-sb').length, fade_host: sc.classList.contains('hg-fade-sb-host') || !!sc._hgFadeSb,
                  over: sc.scrollHeight - sc.clientHeight, dense: /\bdense\b/.test(rail.className),
                  graded: items.filter((n) => /\bd[0-2]\b/.test(n.className)).length,
                  sizes: uniq(plain), act_size: actEl ? sizeOf(actEl) : null };
    out.sizes_ok = out.sizes.length === 1 && out.sizes[0] === '[9,2]' && (!out.act_size || (out.act_size[0] > 9 && out.act_size[0] <= 15 && out.act_size[1] === 2));
    const actIn = () => {
      const a = rail.querySelector('.fl-rail-t.act');
      if (!a) return null;
      const r = a.getBoundingClientRect(), box = sc.getBoundingClientRect();
      return r.top >= box.top - 0.5 && r.bottom <= box.bottom + 0.5;
    };
    out.act_in0 = actIn();
    out.top0 = Math.round(sc.scrollTop);
    out.steps = [];
    if (out.over > 4) {
      const max = sc.scrollHeight - sc.clientHeight;
      for (const frac of [0, 0.35, 0.8, 1]) {
        const want = Math.round(max * frac);
        sc.scrollTop = want;
        for (let i = 0; i < 10; i++) await frame();
        out.steps.push({ want, got: Math.round(sc.scrollTop), up: rail.classList.contains('more-up'), dn: rail.classList.contains('more-dn'),
                         up_want: want > 1, dn_want: want < max - 1 });
      }
      sc.scrollTop = out.top0;
      await frame();
    }
    return out;
  };

  // 导轨：量视口顶是不是那个回合的顶边。每一枚点下去等它落定（连着 8 帧停着不动、位置对）；wait 是最多等多久
  const edge = () => host.getBoundingClientRect().top + host.clientTop;
  const atTop = () => {
    for (const n of host.querySelectorAll('.fl-root [data-turn]')) {
      if (n.getBoundingClientRect().bottom > edge() + 1) return n;
    }
    return null;
  };
  // f 是那个回合第一行的行号（不知道就不限）：它的头到了手里才算落定——目标是最后一轮、此刻贴着底时，那一轮的尾巴
  // 本来就在视口里，只认「视口顶是它」会立刻判成落定。wait 是到手里用了多久、cal 是那之后到落定用了多久（毫秒）
  const landed = (want, bottom, wait, f) => new Promise((done) => {
    const t0 = performance.now();
    let calm = 0, was = -1, best = 0, got = 0;
    const seen = new Set();
    const step = () => {
      const n = atTop();
      const off = n ? Math.round((n.getBoundingClientRect().top - edge()) * 10) / 10 : null;
      const still = host.scrollTop === was;
      was = host.scrollTop;
      seen.add(Math.round(host.scrollTop));
      const gap = Math.round(host.scrollHeight - host.scrollTop - host.clientHeight);
      if (!got && !(f > 0 && firstRow() > f)) got = performance.now();
      const ok = !!got && (bottom ? gap <= 4 : !!n && n.dataset.turn === want && Math.abs(off) < 1);
      calm = ok && still ? calm + 1 : 0;
      best = Math.max(best, calm);
      if (calm >= 8 || performance.now() - t0 > wait) {
        done({ ok: calm >= 8, turn: n ? n.dataset.turn : null, off, top: Math.round(host.scrollTop), gap,
               best, spots: seen.size, wait: got ? Math.round(got - t0) : null, cal: got ? Math.round(performance.now() - got) : null });
        return;
      }
      requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });

  if (CFG.mode === 'rail') {
    // 这一趟只验导轨点了窗口之外的那一枚——手里只有尾部一窗。先等开头那个被截断的回合自动补齐落地（这一趟的补页接口
    // 没有延迟，补齐早就落了）
    await settled0(300);
    const list = Array.from(rail.querySelectorAll('.fl-rail-t'));
    const far = { before: firstRow(), older_before: hasOlder(), k: -1, mismatch: false };
    // 离窗口最近、但不在手里的那一枚：它的回合第一行排在手里第一行之前
    for (let i = list.length - 1; i >= 0; i--) {
      if (list[i].dataset.turn !== (turns()[i] || {}).t) far.mismatch = true;
      const f = (turns()[i] || {}).f;
      if (f && f < far.before && far.k < 0) far.k = i;
    }
    if (far.k >= 0) {
      // 点第 k 枚，记它落没落准、取到哪儿、用了多久。点之前先等取页收尾（否则记到的是上一跳的落地）。before 是点它那一刻
      // 手里的第一行；reach 是导轨为它直达取的那一页落地后的首行（页从目标行起、只取一页）——落地之后视口在顶附近，
      // 往前翻的预取会接着往前取，所以不看最后的首行。ms 是总耗时，wait 是等到它的头到了手里、cal 是那之后到落定
      const pick = async (name, k) => {
        await settled0(300);
        const at = firstRow(), older = hasOlder();
        const lands = [];
        const off = cur().subscribe((ev) => { if (ev && ev.kind === 'older' && ev.snap.rows.length) lands.push(ev.snap.rows[0].rowId); });
        const t1 = performance.now();
        list[k].click();
        // 那一枚是最后一轮时跳转的结果是贴底（那一轮常驻在文档流里）：落定按贴底判，不按「回合头贴视口顶」
        const last = list.length - 1;
        const r = await landed(list[k].dataset.turn, k === last, CFG.jump, turns()[k].f);
        off();
        far[name] = { k, f: turns()[k].f, before: at, older_before: older, ok: r.ok, turn: r.turn, off: r.off,
                      ms: Math.round(performance.now() - t1), wait: r.wait, cal: r.cal,
                      reach: lands.length ? lands[0] : null, lands, after: firstRow(), older_after: hasOlder() };
      };
      await pick('near', far.k);
      // 居中的那一枚：它前面的回合全没量过，按估高一步不到位，要一步一步逼近
      const mid = list.length >> 1;
      if (turns()[mid].f < firstRow()) await pick('mid', mid);
      // 清单里第一问那一枚（离窗口最远）：一路取到它的第一行再跳
      await pick('first', 0);
    }
    out.rail_far = far;
    return out;
  }

  const t1 = performance.now();
  const steps = [];
  for (let i = 0; i < 600 && performance.now() - t1 < CFG.limit; i++) {
    if (!hasOlder()) break;
    const before = firstRow();
    host.scrollTop = 0;
    const t2 = performance.now();
    while (performance.now() - t2 < CFG.page && firstRow() === before && hasOlder()) await sleep(4);
    if (firstRow() === before && hasOlder()) { out.stuck = before; break; }
    steps.push(firstRow());
    await frame();
  }
  out.to_top_ms = Math.round(performance.now() - t1);
  out.pages = steps.length;
  out.top_row = firstRow();
  out.rows = cur() ? cur().snap.rows.length : 0;

  // 历史取到了头，全部回合都在手里：导轨逐枚点，每一枚都要落在它自己的回合上
  const tR = performance.now();
  const bad = [];
  let ticks = 0, slowest = 0;
  const shown = !!(rail && rail.classList.contains('show'));
  if (shown) {
    const list = Array.from(rail.querySelectorAll('.fl-rail-t'));
    ticks = list.length;
    // 常驻文档流的最后一个回合不进虚拟列表：它的刻度点下去是贴底；最后一个回合没有提问（没有刻度）时，末一枚照样对顶边
    const tail = host.querySelector('.fl-root .fl-vtail [data-turn]');
    for (let k = 0; k < list.length; k++) {
      const t1 = performance.now();
      list[k].click();
      const r = await landed(list[k].dataset.turn, !!tail && list[k].dataset.turn === tail.dataset.turn, CFG.jump);
      slowest = Math.max(slowest, performance.now() - t1);
      if (!r.ok) bad.push(Object.assign({ k: k, tail: tail ? tail.dataset.turn : null }, r));
    }
  }
  out.rail = { shown, ticks, bad, ms: Math.round(performance.now() - tR), slowest: Math.round(slowest) };
  out.rail_scroll = await railSelf(rail, turns());

  host.scrollTop = 0;
  await frame();
  await frame();
  await frame();
  tasks.length = 0;
  const t3 = performance.now();
  let last = t3, gap = 0, mountedMax = 0, unitsMax = 0, n = 0, bottom = false;
  for (let i = 0; i < 6000 && performance.now() - t3 < CFG.limit; i++) {
    const was = host.scrollTop;
    host.scrollTop = was + Math.round(host.clientHeight * 0.8);
    await frame();
    const now = performance.now();
    if (now - last > gap) gap = now - last;
    last = now;
    mountedMax = Math.max(mountedMax, query('[data-row]'));
    unitsMax = Math.max(unitsMax, units());
    n++;
    if (host.scrollTop <= was) { bottom = true; break; }
  }
  await sleep(300);
  out.scroll = {
    ms: Math.round(performance.now() - t3), steps: n, bottom,
    mounted_max: mountedMax, units_max: unitsMax,
    worst_gap_ms: Math.round(gap), longest_task_ms: Math.round(Math.max.apply(null, [0].concat(tasks))),
    view: host.clientHeight, total: host.scrollHeight,
  };
  // 滚到底之后的一步确定性实验：同一个帧回调里「视口上方挂着的那一行长高」+「脚本把滚动位置往下挪」。下一帧滚动位置该是
  // 原位置 + 挪的量 + 长高的量（长高的那一行在视口上方，补上它视口里的内容才不动）。少掉挪的量就是被盖掉了——
  // 滚动事件要到下一帧开头才派发，这一拍虚拟列表自己记的滚动位置还是旧的。四个高度各做一遍
  const vlist = host.querySelector('.fl-root .fl-vlist');
  out.race = { runs: [] };
  for (let k = 0; k < 4; k++) {
    host.scrollTop = Math.round((host.scrollHeight - host.clientHeight) * (0.3 + 0.1 * k));
    for (let j = 0; j < 8; j++) await frame();
    // 紧贴视口上方的那一行（挂着的行里底边在视口顶及以上的最后一个）：列表只在视口上下各多挂两轮，取最上面那一行的话，
    // 往下挪这一下会让视口里的第一行换人、它掉出挂着的范围被收走，量到的就是收走之后的空壳
    const above = Array.from(vlist.querySelectorAll('.fl-vitem')).filter((n) => n.getBoundingClientRect().bottom <= edge()).pop();
    if (!above) { out.race.runs.push({ skipped: true }); continue; }
    const before = Math.round(host.scrollTop);
    const h0 = Math.round(above.getBoundingClientRect().height);
    await new Promise((done) => {
      requestAnimationFrame(() => {
        above.style.paddingBottom = CFG.grow + 'px';
        host.scrollTop = before + CFG.shift;
        requestAnimationFrame(() => done());
      });
    });
    await frame();
    out.race.runs.push({ before, after: Math.round(host.scrollTop), grew: Math.round(above.getBoundingClientRect().height - h0) });
    above.style.paddingBottom = '';
    for (let j = 0; j < 4; j++) await frame();
  }
  host.scrollTop = host.scrollHeight;
  for (let j = 0; j < 3; j++) await frame();
  return out;
}'''


_DRIVE_LIVE = r'''async function (CFG) {
  const out = {steps: []};
  const host = window._hgFlow, HG = window._HG;
  if (!host) { out.noHost = true; return out; }
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const frame = () => new Promise((r) => requestAnimationFrame(() => r()));
  const panel = await import('./web/js/harness/panel.js');
  const registry = await import('./web/js/harness/registry.js');
  const subPane = await import('./web/js/harness/subpane.js');
  const v4m = await import('./web/js/harness/v4main.js');
  // 窗格被（重）开过几次、各在什么时候：子代理在跑的整段时间里它不该被反复重开（每重开一次都是重新取一份全量投影、
  // 视图整个重建）
  const t00 = performance.now();
  const opened = [];
  const origOpen = v4m.V4Main.subOpen;
  v4m.V4Main.subOpen = function (el, key, opt) {
    opened.push(Math.round(performance.now() - t00));
    return origOpen.call(this, el, key, opt);
  };
  const A = CFG.agent, base = CFG.base;
  const sendBtn = () => document.querySelector('[data-hg-send]');
  const dyn = () => HG.dyn || { agentsRpl: [] };
  // 页面手里这一刻的投影行
  const rowsNow = () => { const s = HG.v4Cur && HG.v4Cur.store; return s && s.snap ? s.snap.rows : []; };
  // 投影里调用号是 tid 的那一笔工具：整行更新是换整行，同一笔只有一行。kind 照工具名归类（命令 / 派子代理），
  // 预览取命令或说明——会话页自己不记工具账，画的就是这些行
  const act = (tid) => {
    const list = rowsNow().filter((x) => x.kind === 'tool_call' && x.tid === tid);
    const a = list.length ? list[list.length - 1] : null;
    if (!a) return null;
    const inp = a.input || {};
    const kind = a.tool === 'Bash' ? 'bash' : (a.tool === 'Task' || a.tool === 'Agent') ? 'agent' : String(a.tool || '').toLowerCase();
    return { n: list.length, kind, preview: kind === 'bash' ? (inp.command || '') : (inp.description || inp.prompt || ''),
             done: a.status === 'success', err: a.status === 'error' };
  };
  // 这个子代理的档案：起跑阶段它以调用号为键，注册表同步之后才是代理号——按任意键形态找
  const file = () => {
    const all = HG.agents || {};
    let a = null;
    for (const k in all) if (k === A || (all[k] && (all[k].taskId === A || all[k].agentId === A))) a = all[k];
    return { keys: Object.keys(all).length, done: a ? !!a.done : null, err: a ? !!a.err : null,
             stopped: a ? !!a.stopped : null, rounds: a ? (a.rounds || 0) : 0, send: a ? !!a.sendAt : false };
  };
  // 它的窗格（这一页上实时趟之前没有别的窗格）
  const paneEl = () => document.querySelector('.hg-sub-msgs[data-tid] .fl-sub');
  const paneTid = () => { const n = paneEl(); return n && n.closest('.hg-sub-msgs') ? n.closest('.hg-sub-msgs').dataset.tid : ''; };
  // 窗格在 tab 条上是不是还标着运行中
  const tabRun = () => { const tb = subPane._sub.tabs[paneTid()]; return tb ? !!tb.run : null; };
  // 窗格里的来向消息（会话流的用户消息行）写着的文字
  const paneMsg = () => Array.from(document.querySelectorAll('.hg-sub-msgs[data-tid] .fl-user')).map((n) => n.textContent || '');
  const paneHas = (text) => paneMsg().some((t) => t.indexOf(text) >= 0);
  // 主窗里这个子代理的那一行：它在最后一个回合里，常驻文档流，一定挂着
  const rowNow = () => {
    const b = host.querySelector('.fl-root .fl-arow[data-fl-agent="' + A + '"]');
    if (!b) return null;
    const box = b.closest('.fl-agent');
    const w = b.querySelector('.fl-tstate');
    return { run: !!(box && box.classList.contains('run')), fail: !!(box && box.classList.contains('fail')),
             word: w ? w.textContent : '' };
  };
  const liveRow = () => { const n = host.querySelector('.fl-root .fl-live'); return n ? n.textContent : ''; };
  const compactRow = () => { const n = host.querySelector('.fl-root .fl-compact'); return n ? n.textContent : ''; };
  // 回合的账在投影的回合头行里（kind 是 turn_header）：这一趟开出来的是接在首屏末行之后的那三个回合，各自的翻法都量
  const hdRow = (id) => rowsNow().filter((x) => x.rowId === id && x.kind === 'turn_header');
  const headN = () => rowsNow().filter((x) => x.kind === 'turn_header').length;
  const headsOf = () => [base + 1, base + 6, base + 11].map(rowState);
  const counted = (st) => headsOf().filter((x) => x === st).length;
  const stOf = (r) => (r ? (r.state || r.status || '') : null);
  const rowState = (id) => {
    const s = HG.v4Cur && HG.v4Cur.store;
    if (!s || !s.snap) return 'no store';
    const r = s.snap.rows.filter((x) => x.rowId === id);
    return r.length ? stOf(r[0]) : null;
  };
  const kids = () => Array.from(host.children).map((c) => c.className);
  // 页面手里这一刻的投影：序号、连接状态、行数、末行的行号
  const book = () => {
    const s = HG.v4Cur && HG.v4Cur.store;
    const rows = s && s.snap ? s.snap.rows : [];
    return { seq: s ? s.seq : null, st: s ? s.status : null, rows: rows.length, last: rows.length ? rows[rows.length - 1].rowId : null };
  };
  // 一步：请接口桩把第 i 步的帧推过来，等到 until() 为真（最多 CFG.limit 毫秒），再等两帧把重画收尾
  const step = async (i, until) => {
    const t0 = performance.now();
    await fetch('/__probe/push?i=' + i);
    let ok = false;
    while (performance.now() - t0 < CFG.limit) { if (until()) { ok = true; break; } await sleep(4); }
    await frame(); await frame();
    const r = { ok, ms: Math.round(performance.now() - t0), book: book() };
    out.steps.push(r);
    return r;
  };
  // 贴着底再开始：新回合排在最后，是常驻文档流里的最后一个回合
  host.scrollTop = host.scrollHeight;
  await frame(); await frame();
  out.before = { busy: !!HG.busy, files: file().keys, turns: headN(), host: kids() };
  // 1 新回合起跑：会话是忙的、尾上跟着运行指示、发送键成了停止
  await step(0, () => HG.busy === true && !!host.querySelector('.fl-root .fl-live'));
  out.s1 = { busy: HG.busy, live: liveRow(), send: sendBtn() ? sendBtn().title : '', head: rowState(base + 1) };
  // 2 工具起跑、派出一个子代理：投影里两笔工具行都在（那条命令、派出子代理）、档案建出来并桥上代理号、主窗里它那一行在转、
  //   窗格自己亮了、派出去的那一段话已经在窗格里
  await step(1, () => !!act('probe-tool-1') && !!act('probe-task-1') && file().done === false
                      && !!(rowNow() && rowNow().run) && paneHas('去看看'));
  out.s2 = { bash: act('probe-tool-1'), task: act('probe-task-1'), file: file(), row: rowNow(),
             tidMap: (HG.tidMap || {})['probe-task-1'] || '', pane: paneTid(), ask: paneHas('去看看'), tab: tabRun() };
  // 用户正看着这个窗格：子代理做完之后，不是用户亲手打开的窗格会被自动收起——记成用户打开的，后面几步才量得到它
  const seen = subPane._sub.tabs[paneTid()];
  if (seen) seen._userOpened = true;
  // 3 工具收尾：那一行翻成做完，派出子代理的那一行不翻
  await step(2, () => !!act('probe-tool-1') && act('probe-tool-1').done === true);
  out.s3 = { bash: act('probe-tool-1'), task: act('probe-task-1') };
  // 4 自愈检查跑一轮：会话流画的窗格数据源是它自己的订阅连接，是健康的，不许被当成空壳重开（每重开一次都是重新取一份
  //   全量投影、视图整个重建，没被子投影确认的来向消息也跟着丢）。它隔两秒一轮、三秒内不重入，这里把重入的那道闸拨开、
  //   直接驱动它一轮
  const tabNow = subPane._sub.tabs[paneTid()];
  if (tabNow) tabNow._ensAt = 0;
  const t3b = performance.now();
  subPane._subThinkPollTick();
  await frame(); await frame();
  out.steps.push({ ok: true, ms: Math.round(performance.now() - t3b), book: book() });
  out.heal = { opens: opened.length };
  // 4 注册表先说它结束了（投影里它那一行还在跑）：档案落定、行跟着停；回放档里没有代理号的那一条按类型 + 短题补上
  panel._hgDyn().agentsRpl.push({ type: 'Explore', desc: '回放档里的老任务', t0: 0, done: true, doneAt: 1, replay: true, agentId: '' });
  const t4 = performance.now();
  await fetch('/__probe/reg?i=0');
  await registry._hgRegSync(CFG.sid);
  await frame(); await frame();
  out.steps.push({ ok: !!(file().done === true && rowNow() && !rowNow().run), ms: Math.round(performance.now() - t4), book: book() });
  out.s4 = { file: file(), row: rowNow(),
             back: (dyn().agentsRpl.filter((x) => x.desc === '回放档里的老任务')[0] || {}).agentId || '',
             old: !!((HG.agents || {})[CFG.oldAgent] || {}).done };
  // 5 投影里它的终态到了：档案与行都不变
  await step(3, () => rowState(base + 5) === 'success' && tabRun() === false);
  out.s5 = { file: file(), row: rowNow(), tab: tabRun() };
  // 6 回合收尾：回合头翻成成功（带着活跃时长）、忙闲落下、运行指示收走
  await step(4, () => HG.busy === false && !host.querySelector('.fl-root .fl-live'));
  out.s6 = { busy: HG.busy, turn: { st: rowState(base + 1), dur: Math.round((Number((hdRow(base + 1)[0] || {}).activeMs) || 0) / 1000) },
             n: headN(), head: rowState(base + 1) };
  // 子代理做完之后，不是用户亲手打开的窗格会被自动收起。续派之前先看它在不在，不在就照用户点开的路子开出来
  const paneOn = () => !!paneEl();
  const wasOpen = paneOn();
  if (!wasOpen) {
    const tw = performance.now();
    panel._subReopen(A);
    while (!paneOn() && performance.now() - tw < CFG.limit) await sleep(4);
    await frame(); await frame();
  }
  out.pane = { wasOpen };
  // 7 第二个回合里给它续派：档案复活成两轮、那条消息立刻在窗格里（新一轮的派发消息）。待办清单不在这里量——
  //   它现在由任务管理面板问后端要（tests/js/task-panel.test.mjs），不再跟着流帧走
  await step(5, () => file().done === false && file().rounds === 2 && paneHas('再看一眼'));
  out.s7 = { file: file(), msg: paneHas('再看一眼'), busy: HG.busy, again: null };
  // 8 窗格关掉再开一次（用户点 ✕ 再点开）：视图是重建的、什么都记不得——账上还没销的来向消息要再交一遍，那条消息还在
  const t7 = performance.now();
  panel._subDrop(A);
  panel._subReopen(A);
  let again = false;
  while (performance.now() - t7 < CFG.limit) { if (paneHas('再看一眼')) { again = true; break; } await sleep(4); }
  await frame(); await frame();
  out.steps.push({ ok: again, ms: Math.round(performance.now() - t7), book: book() });
  out.s7.again = again;
  // 8 用户点停止：本地收尾只落忙闲、不往消息区放东西——回合头此刻还是投影说的在跑（中断帧没到，本地不替它定稿）；
  //   随后后端的中断帧到——这个回合头翻成被取消、成功的那个不翻、在跑的子代理落定、消息区里只有会话流一个孩子
  const t8 = performance.now();
  sendBtn().click();
  while (HG.busy !== false && performance.now() - t8 < CFG.limit) await sleep(4);
  await frame(); await frame();
  out.steps.push({ ok: HG.busy === false, ms: Math.round(performance.now() - t8), book: book() });
  out.s8a = { busy: HG.busy, n: headN(), send: sendBtn() ? sendBtn().title : '', head: rowState(base + 6), host: kids() };
  await step(6, () => rowState(base + 6) === 'cancelled');
  out.s8 = { busy: HG.busy, interrupt: counted('cancelled'), ok: counted('success'), n: headN(),
             head: rowState(base + 6), marker: rowState(base + 10) === '', file: file(), row: rowNow(), host: kids() };
  // 9 压缩：流里出现压缩提示、计时在走；压完收走
  await step(7, () => HG.compacting === true && !!host.querySelector('.fl-root .fl-compact'));
  // 时长按四舍五入：等到它跳到下一格，记跳这一格用了多久
  out.s9a = compactRow();
  const t9 = performance.now();
  while (compactRow() === out.s9a && performance.now() - t9 < CFG.limit) await sleep(40);
  out.steps.push({ ok: compactRow() !== out.s9a, ms: Math.round(performance.now() - t9) });
  out.s9b = compactRow();
  await step(8, () => HG.compacting === false && !host.querySelector('.fl-root .fl-compact'));
  out.s9 = { compacting: HG.compacting, after: compactRow() };
  // 12 再续派一次，然后会话在别处被打断（不是在这个页面上点的停止）：没有人做本地收尾，会话页靠流里的痕迹行收场——
  //    忙闲落下、在跑的子代理落定、运行指示收走、这个回合头也翻成被取消（上一个被取消的照旧）
  await step(9, () => HG.busy === true && file().done === false && file().rounds === 3);
  out.s10 = { busy: HG.busy, file: file() };
  await step(10, () => rowState(base + 11) === 'cancelled' && file().done === true);
  out.s11 = { busy: HG.busy, file: file(), head: rowState(base + 11), marker: rowState(base + 14) === '',
              interrupt: counted('cancelled'), ok: counted('success'), live: host.querySelectorAll('.fl-root .fl-live').length };
  out.pane.times = opened.slice();
  v4m.V4Main.subOpen = origOpen;
  out.after = { host: kids(), live: host.querySelectorAll('.fl-root .fl-live').length };
  // 13 逐字趟：单独开的回合里一条思考行逐字流出（点开了看）。量三样——每一拍长高了，到达的那一帧就贴着底（不是下一帧
  //   才贴）；每一拍动的只有这一行；每一拍从帧进仓库到画完、到下一帧开头各多久、两帧之间最长隔多久。另量回合在跑、
  //   一个字还没出的那一段：页面里动的全在运行指示里
  const store = () => HG.v4Cur.store;
  const tail = () => host.querySelector('.fl-root .fl-vtail');
  const gap = () => Math.round(host.scrollHeight - host.scrollTop - host.clientHeight);
  const think = 'r' + (CFG.base + 17);
  const thinkSel = '.fl-think[data-row="' + think + '"]';
  let mineSel = thinkSel;         // 「这一行自己动了」认哪一行：思考趟是思考行，正文趟换成正文行
  const stream = { steps: [], beats: [], row: think };
  out.stream = stream;
  // 帧进仓库的时刻：耗时从这里起算，网络的往返不算
  const clock = { in: 0 };
  const orig = store()._onFrame;
  store()._onFrame = function (f) { clock.in = performance.now(); return orig.call(this, f); };
  // 页面里动了哪些地方：每一条带着它落在哪一行（新增、摘掉的节点按它们自己算）。这一行自己动了才算这一拍画上了
  let muts = [], probe = null;
  // 新挂上 / 摘掉的节点可能是一整块容器（deep）：结论之前的过程第一次到的时候，外面那层「已工作」是陪着它一起挂上来的，
  // 容器自己不带行号——它带的头一行算哪一行，这一处变动就算哪一行
  const node = (x, deep) => {
    const el = x && x.nodeType === 3 ? x.parentNode : x;
    if (!el || !el.closest) return null;
    const near = el.closest.bind(el);
    const row = near('[data-row]') || (deep && el.nodeType === 1 ? el.querySelector('[data-row]') : null);
    const part = near('.fl-md-part');
    return { row: row ? row.dataset.row : '', live: !!near('.fl-live'), mine: !!(row && row.matches(mineSel)),
             part: part ? (part.dataset.probePart || '') : '', what: row ? '' : (el.className || el.nodeName) };
  };
  // 被摘掉的节点已经不在文档里、顺着往上找不到它那一行：按这一处变动的目标算
  const where = (m) => {
    const base = node(m.target);
    const one = (x) => {
      const n = node(x, true);
      return n && base && !n.row && !n.live ? Object.assign(n, { row: base.row, live: base.live, mine: base.mine, part: n.part || base.part }) : n;
    };
    return [base].concat(Array.from(m.addedNodes || []).map(one), Array.from(m.removedNodes || []).map(one)).filter(Boolean);
  };
  const mo = new MutationObserver((list) => {
    const hit = list.flatMap(where);
    muts = muts.concat(hit);
    // 这一拍的帧进了仓库、这一行画上了：这一刻提交完，贴没贴底在这里读——在绘制之前；下一帧开头另记一个时刻
    if (probe || !clock.in || !hit.some((x) => x.mine)) return;
    const p = probe = { gap: gap(), commit: performance.now() - clock.in };
    requestAnimationFrame(() => { p.frameAt = performance.now(); });
  });
  mo.observe(tail(), { childList: true, subtree: true, characterData: true });
  // 每一帧的间隔：卡没卡看它
  let frames = [], lastFrame = 0, watching = true;
  (function loop() {
    if (!watching) return;
    const t = performance.now();
    if (lastFrame) frames.push(t - lastFrame);
    lastFrame = t;
    requestAnimationFrame(loop);
  })();
  const worst = () => Math.round(Math.max.apply(null, [0].concat(frames)));
  const touched = () => Array.from(new Set(muts.filter((x) => !x.live).map((x) => x.row)));
  // 逐字趟的一步：推第 i 步，等到 until 为真（最多 CFG.limit 毫秒），再等两帧
  const sStep = async (i, until) => {
    const t0 = performance.now();
    await fetch('/__probe/push?i=' + i);
    let ok = false;
    while (performance.now() - t0 < CFG.limit) { if (until()) { ok = true; break; } await sleep(4); }
    await frame(); await frame();
    stream.steps.push({ ok, ms: Math.round(performance.now() - t0), book: book() });
    return ok;
  };
  await sStep(11, () => HG.busy === true && !!host.querySelector('.fl-root .fl-live'));
  muts = []; frames = [];
  await sleep(2300);
  stream.timer = { ms: 2300, n: muts.length, live: muts.filter((x) => x.live).length, rows: touched(), max: worst() };
  muts = []; probe = null; clock.in = 0;
  await sStep(12, () => !!host.querySelector(thinkSel));
  stream.arrive = { gap: probe ? probe.gap : -1, ms: probe ? Math.round(probe.commit) : -1 };
  // 点开这一行：它留在原处、不再被拽着贴底（flow/press.js）。接着要量「逐字的一拍到达那一帧就贴底」，得像用户那样滚回底部
  const headEl = host.querySelector(thinkSel + ' .fl-thead');
  const headTop = headEl.getBoundingClientRect().top;
  headEl.click();
  await frame(); await frame();
  stream.open = { moved: Math.round(headEl.getBoundingClientRect().top - headTop), stick: HG.stickBtm, gap: gap() };
  host.scrollTop = host.scrollHeight;
  await frame(); await frame();
  stream.rebound = { stick: HG.stickBtm, gap: gap() };
  frames = [];
  for (let k = 0; k < CFG.streamRows; k++) {
    muts = []; probe = null; clock.in = 0;
    const t0 = performance.now();
    await fetch('/__probe/push?i=' + (13 + k));
    while (!probe && performance.now() - t0 < CFG.limit) await sleep(2);
    const b = { ok: !!probe, commit: probe ? Math.round(probe.commit) : -1, frame: -1, gap: probe ? probe.gap : -1,
                muts: muts.length, live: muts.filter((x) => x.live).length, rows: touched(),
                h: Math.round(tail().getBoundingClientRect().height) };
    stream.beats.push(b);
    await frame();
    b.frame = probe && probe.frameAt ? Math.round(probe.frameAt - clock.in) : -1;
  }
  stream.frames = { n: frames.length, max: worst(), slow: frames.filter((x) => x > 50).length };
  const n = CFG.streamRows;
  const calm = () => { const w = host.querySelector(thinkSel + ' .fl-thword'); return !!w && w.textContent.indexOf('正在') < 0; };
  await sStep(13 + n, calm);
  const word = host.querySelector(thinkSel + ' .fl-thword');
  stream.done = { word: word ? word.textContent : '' };
  // 14 正文逐字趟：思考定稿之后正文行也逐字流出（用户拍板「还是参考zcode逐字打出」）。量——每一拍这一行画上了、画面上的字
  //   在长、到达的那一帧贴着底、动的只有这一行、多久；稳定下来的块——容器只往里加、不换，里面的内容不再动；定稿之后整段在
  //   原来那一个容器里、这一块的高度不变、贴着底（离底取定稿那一步起这一块每变一次时的最大值，见下面）
  const m = CFG.bodyRows;
  const bodyRow = 'r' + (CFG.base + 18);
  const bodySel = '.fl-text[data-row="' + bodyRow + '"]';
  const mdBox = () => host.querySelector(bodySel + ' .fl-md');
  // 画面上的字数：空白与表格的竖线不算（分隔行到了，表头从一行字变成表格）
  const chars = () => { const b = mdBox(); return b ? b.textContent.replace(/[\s|]/g, '').length : -1; };
  const body = { steps: [], beats: [], row: bodyRow };
  out.body = body;
  // 按块分的容器各给一个号：节点还是同一个，号就不变。稳定下来的排在前面（只往里加），还在长的那一个永远在最后
  let partN = 0;
  const partsNow = () => {
    const box = host.querySelector(bodySel + ' .fl-md-stream');
    if (!box) return [];
    return Array.from(box.querySelectorAll('.fl-md-part'), (el) => el.dataset.probePart || (el.dataset.probePart = String(++partN)));
  };
  // 这一拍开始前已经稳定的容器的号
  let stable = [];
  const inStable = (x) => x.mine && x.part && stable.indexOf(x.part) >= 0;
  // 这一行这一拍该不该动：拿产品自己的那两个函数在页面里另走一遍（同样的文本、同样的推进器）——稳定部分的块数变了、或
  // 还在长的那一块的 HTML 变了才该动。围栏闭合这类拍画面本来就不变，不算没画上；反过来不该动的拍动了就是白重画
  const askMd = await import('./web/js/harness/ask-md.js');
  const oracle = (await import('./web/js/harness/flow/mdstream.js')).createStreamMd(askMd.mdBlockStarts, askMd.renderMd);
  const rowText = () => {
    const r = store().snap.rows.filter((x) => x.rowId === CFG.base + 18);
    return r.length ? r[r.length - 1].text : '';
  };
  let seenMd = null;
  const expect = () => {
    const o = oracle(rowText());
    const change = seenMd !== null && (o.done.length !== seenMd.done.length || o.live !== seenMd.live);
    seenMd = o;
    return change;
  };
  const bStep = async (i, until) => {
    const t0 = performance.now();
    await fetch('/__probe/push?i=' + i);
    let ok = false;
    while (performance.now() - t0 < CFG.limit) { if (until()) { ok = true; break; } await sleep(4); }
    await frame(); await frame();
    body.steps.push({ ok, ms: Math.round(performance.now() - t0), book: book() });
    return ok;
  };
  mineSel = bodySel;
  muts = []; probe = null; clock.in = 0;
  await bStep(14 + n, () => !!host.querySelector(bodySel + ' .fl-md-stream'));
  body.arrive = { chars: chars(), parts: partsNow(), gap: probe ? probe.gap : -1, ms: probe ? Math.round(probe.commit) : -1 };
  expect();                     // 建行这一拍当基准
  muts = []; frames = [];
  let dead = 0;
  for (let k = 0; k < m; k++) {
    stable = partsNow().slice(0, -1);
    muts = []; probe = null; clock.in = 0;
    const t0 = performance.now();
    await fetch('/__probe/push?i=' + (15 + n + k));
    // 帧进了仓库，再等到这一帧开头：提交一定做完了（这一行动了的话，动的时刻与那一刻的滚动位置在观察器里记着）
    while (!clock.in && performance.now() - t0 < CFG.wait) await sleep(1);
    await frame();
    const change = expect();
    const box = mdBox();
    // 还在长的那一块里的代码块（有才记）：带没带壳（与定稿之后同一个样子）
    const pre = box ? box.querySelector(':scope > .fl-md-part:last-child pre') : null;
    const b = { ok: !!clock.in && (change ? !!probe : true), change, in: !!clock.in,
                shell: pre ? !!pre.closest('.hg-code') : null,
                moved: muts.filter((x) => x.mine && !x.live).length,
                commit: probe ? Math.round(probe.commit) : -1, frame: -1, gap: probe ? probe.gap : gap(),
                rows: touched(), others: Array.from(new Set(muts.filter((x) => !x.live && !x.row).map((x) => x.what))),
                chars: chars(), parts: partsNow(), still: muts.filter(inStable).length,
                h: box ? Math.round(box.getBoundingClientRect().height) : -1 };
    body.beats.push(b);
    dead = b.ok ? 0 : dead + 1;
    if (dead >= 3) {
      // 连着三拍该动的都没动：后面的拍推掉不等了（步骤号要对得上后面的定稿与收尾），每拍记没画上
      for (let j = k + 1; j < m; j++) { await fetch('/__probe/push?i=' + (15 + n + j)); body.beats.push({ ok: false, change: true, in: true, moved: 0 }); }
      break;
    }
    await frame();
    b.frame = probe && probe.frameAt ? Math.round(probe.frameAt - clock.in) : -1;
  }
  // 定稿前后各块在哪、多高：逐块比位置（定稿换成整段渲染，块与块之间的留白不许变）
  const placesOf = (box, sels) => {
    if (!box) return [];
    const top = box.getBoundingClientRect().top;
    return sels.flatMap((sel) => Array.from(box.querySelectorAll(sel),
      (el) => [el.tagName, Math.round(el.getBoundingClientRect().top - top), Math.round(el.getBoundingClientRect().height)]));
  };
  const before = placesOf(mdBox(), [':scope > .fl-md-done > .fl-md-part > *', ':scope > .fl-md-part > *']);
  watching = false;
  body.frames = { n: frames.length, max: worst(), slow: frames.filter((x) => x > 50).length };
  // 定稿那一步起盯着正文这一行：里面每变一次（换成整段、代码块的增强）就在变化刚落地时读一次离底与这一块的高。
  // 提交之外的长高（懒的那一路增强在下一帧的 IntersectionObserver 回调里）要到再下一帧才被贴底兜回去——只在两帧之后
  // 读一次的话，读数落在「长了、还没贴回去」的那一帧里还是外面，看帧的相位。盯的是行、不是这一块：定稿时那一块整个换掉了。
  // 行还没建出来（流出中的条目不画的那种副本上就是这样）时盯宿主：observe 不收空节点，抛了这一趟就断在这一步
  const settled = [];
  const moDone = new MutationObserver(() => {
    const b = mdBox();
    settled.push({ gap: gap(), h: b ? Math.round(b.getBoundingClientRect().height) : -1 });
  });
  moDone.observe(host.querySelector(bodySel) || host, { childList: true, subtree: true, characterData: true, attributes: true });
  await bStep(15 + n + m, () => !!mdBox() && !host.querySelector(bodySel + ' .fl-md-stream'));
  await frame(); await frame();      // 懒的那一路增强在下一帧，给它留出两帧再收读数
  moDone.disconnect();
  const box = mdBox();
  body.blocks = { before, after: placesOf(box, [':scope > *']) };
  body.settled = settled;
  body.done = { md: host.querySelectorAll(bodySel + ' .fl-md').length, stream: host.querySelectorAll(bodySel + ' .fl-md-stream').length,
                h: box ? Math.round(box.getBoundingClientRect().height) : -1, chars: chars(),
                gap: Math.max(gap(), Math.max.apply(null, [0].concat(settled.map((x) => x.gap)))),
                hgCode: host.querySelectorAll(bodySel + ' .hg-code').length };
  // 15 回合收尾：回合一结束，结论之前的思考收进「已工作」（用户拍板「zcode在AI回复最后一个消息时，会将中间所有执行
  //   过程全部收起，只保留已工作和最后的结论」）——量收尾前、收尾后；再点那颗头：思考行回来、头留在原处；再点收起
  const turnSel = '.fl-turn[data-turn="' + CFG.streamTurn + '"]';
  const histEl = () => host.querySelector(turnSel + ' > .fl-hist');
  const hist = () => { const h = histEl(); return h ? h.className : null; };
  const headWord = () => { const h = histEl() ? histEl().querySelector('.fl-histhead') : null; return h ? h.textContent : ''; };
  const thinkOn = () => { const t = host.querySelector(turnSel + ' .fl-think'); return !!t && t.getBoundingClientRect().height > 0; };
  // 这一层的样子照 ZCode：头里只有一枚折叠箭头、没有图标，头底下有分隔线；展开之后里面第一个条目与结论同缩进、
  // 不带导线（缩进、导线在收着的时候量不出来，展开之后才量）
  const face = () => {
    const box = histEl(), h = box ? box.querySelector('.fl-histhead') : null;
    const fin = host.querySelector(turnSel + ' > .fl-text');
    const first = box ? box.querySelector('.fl-histbody > .fl-histin > *') : null;
    const px = (el, prop) => (el ? Math.round(parseFloat(getComputedStyle(el)[prop]) * 10) / 10 : null);
    return { svgs: h ? h.querySelectorAll('svg').length : null, rule: px(h, 'borderBottomWidth'),
             line: px(first ? first.parentElement : null, 'borderLeftWidth'),
             indent: first && fin ? Math.round((first.getBoundingClientRect().left - fin.getBoundingClientRect().left) * 10) / 10 : null };
  };
  out.fold = { live: { think: thinkOn(), hist: hist(), head: headWord() } };
  await sStep(16 + n + m, () => HG.busy === false && !host.querySelector('.fl-root .fl-live'));
  mo.disconnect();
  store()._onFrame = orig;
  stream.after = { busy: HG.busy, live: host.querySelectorAll('.fl-root .fl-live').length, gap: gap() };
  body.after = { busy: HG.busy, live: host.querySelectorAll('.fl-root .fl-live').length };
  out.fold.done = { think: thinkOn(), hist: hist(), head: headWord(), body: !!mdBox(),
                    final: !!host.querySelector(turnSel + ' > .fl-text'),
                    buttons: host.querySelectorAll(turnSel + ' > .fl-text > .fl-acts button').length, face: face() };
  const hh = histEl() ? histEl().querySelector('.fl-histhead') : null;
  if (hh) {
    host.scrollTop = host.scrollHeight;
    await frame(); await frame();
    const top = hh.getBoundingClientRect().top;
    hh.click();
    await sleep(CFG.wait); await frame(); await frame();
    out.fold.open = { think: thinkOn(), moved: Math.round(hh.getBoundingClientRect().top - top), stick: HG.stickBtm, gap: gap(), face: face() };
    hh.click();
    await sleep(CFG.wait); await frame(); await frame();
    out.fold.shut = { think: thinkOn(), moved: Math.round(hh.getBoundingClientRect().top - top), stick: HG.stickBtm };
  }
  return out;
}'''


# 页面里跑的那一段（点开）：用户点了一颗会改高度的按钮，它该留在原来的屏幕位置上；这一次变化不把贴着底的视口拽回底部
# （flow/press.js）。同一页面上先后量：贴着底——点开视口中段的一个过程段的头、收起；先摊开它、滚回底部重新贴着，点开里面
# 的一条思考行、收起；点完马上往上翻，翻走的量不许被按回去。不贴底（往上翻了一屏多）——点结论下面那颗「展开过程」
# （长出来的在它上方）、收起；摊开过程段，点开里面的思考行、收起。最后滚回底部：重新跟着。点的都是合成的 click（这一条链
# 只认 click）。排在开窗格的那些趟之前：窗格一开会话面板就窄了。位置读「离视口顶多少像素」，留一位小数。
# 编辑行另有一组三步的（用户报「任意编辑点击收起，再点击展开，直接跳底！而不是展开编辑的文件」）：贴着底与不贴底
# 各点开一颗编辑行、收起、再点开，那颗按钮三次都留在原处、不跳底。改动的详情默认收着，点第一次就是展开。
# 过程区的头有两层：做完的回合收着回合整体的「已工作」（头是 .fl-histhead），里面还有一层过程段的头（.fl-seghead）；
# 在跑的、出了事的回合只有里面那一层。这里的「头」两层都算，见得到思考行要两层都摊开。
_DRIVE_PRESS = r'''async function (CFG) {
  const out = {};
  const host = window._hgFlow, HG = window._HG;
  if (!host) { out.noHost = true; return out; }
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const frame = () => new Promise((r) => requestAnimationFrame(() => r()));
  const edge = () => host.getBoundingClientRect().top + host.clientTop;
  const viewH = () => host.clientHeight;
  const r1 = (x) => Math.round(x * 10) / 10;
  const at = (el) => r1(el.getBoundingClientRect().top - edge());
  const gap = () => r1(host.scrollHeight - host.scrollTop - host.clientHeight);
  const settle = async (ms) => { await sleep(ms == null ? CFG.wait : ms); await frame(); await frame(); };
  const toBottom = async () => { host.scrollTop = host.scrollHeight; await settle(); };
  // 画得出来的：收着的「已工作」与过程段里的条目还挂在页面上，可高度是零，不算
  const hidden = (el, body, box) => !!(el.closest(body) && el.closest(box) && el.closest(box).classList.contains('closed'));
  const seen = (el) => el.getClientRects().length > 0 && !hidden(el, '.fl-histin', '.fl-hist') && !hidden(el, '.fl-segin', '.fl-seg');
  // 视口里此刻收着的头一路点开（外层摊开了才见得到里面那层，所以一轮一轮来，点到没有新的为止）；返回点开的那几颗
  const openShut = async (skip) => {
    const opened = [];
    for (let round = 0; round < 3; round++) {
      let n = 0;
      for (const h of host.querySelectorAll('.fl-seghead, .fl-histhead')) {
        if (h === skip || opened.includes(h) || !seen(h)) continue;
        if (h.closest('.fl-hist, .fl-seg').classList.contains('closed')) { h.click(); opened.push(h); n++; }
      }
      if (!n) break;
      await settle();
    }
    await settle();
    return opened;
  };
  const shutAll = async (opened) => { for (const h of opened) if (h.isConnected) h.click(); await settle(); };
  // 视口里从 from 到 to 这一段（各占视口高的比例）画得出来的第一个
  const inView = (sel, from, to) => {
    for (const el of host.querySelectorAll(sel)) {
      const t = at(el);
      if (seen(el) && t > viewH() * from && t < viewH() * to) return el;
    }
    return null;
  };
  const middle = (sel) => inView(sel, 0.25, 0.75);
  // 视口里画得出来、离中段最近的那个：先在中段（0.25～0.75）找，没有再放宽到整个视口（上下各留一点，按钮别压在边上）。
  // 最后一轮高过视口时，头和思考行常常正好落在中段的边线外。判据不看它在视口的哪儿，只看它点开、收起前后挪没挪
  const nearMiddle = (sel) => middle(sel) || Array.from(host.querySelectorAll(sel))
    .filter((el) => seen(el) && at(el) > -4 && at(el) < viewH() - 24)
    .sort((a, b) => Math.abs(at(a) - viewH() / 2) - Math.abs(at(b) - viewH() / 2))[0] || null;
  // 过程区的头两层都算：做完的回合收着回合整体的「已工作」（.fl-histhead），里面还有一层过程段的头（.fl-seghead）
  const anyHead = () => nearMiddle('.fl-seghead, .fl-histhead');
  // 按钮所在的那个回合（不在回合里按 0 算）：此刻多高、它的顶离视口顶多远
  const turnH = (el) => { const t = el.closest('[data-turn]'); return t ? r1(t.getBoundingClientRect().height) : 0; };
  const turnTop = (el) => { const t = el.closest('[data-turn]'); return t ? at(t) : 0; };
  // 点一颗，记点之前、点之后（等它长完）：那颗按钮离视口顶多远、离底多远、贴底标记、滚动位置；这一轮长了多少
  const click = async (el) => {
    const b = { top: at(el), off: r1(at(el) - turnTop(el)), gap: gap(), stick: HG.stickBtm, scrollTop: r1(host.scrollTop) };
    const h0 = turnH(el);
    el.click();
    await settle();
    const a = { top: at(el), off: r1(at(el) - turnTop(el)), gap: gap(), stick: HG.stickBtm, scrollTop: r1(host.scrollTop) };
    // above：按钮上方长出来（正）或收回去（负）多少——它离自己那一轮的顶远了多少
    return { before: b, after: a, moved: r1(a.top - b.top), grew: r1(turnH(el) - h0), above: r1(a.off - b.off) };
  };
  // 点开、再点一下收起
  const twice = async (el) => (el ? { found: true, open: await click(el), shut: await click(el) } : { found: false });
  // 点开、收起、再点开
  const thrice = async (el) => (el ? { found: true, open: await click(el), shut: await click(el), again: await click(el) } : { found: false });
  // 视口里从 from 到 to 这一段画得出来的第一颗编辑行（类别词是「已编辑」或「已写入」）
  const editRow = (from, to) => {
    for (const el of host.querySelectorAll('.fl-trow[data-fl-tool]')) {
      const t = at(el);
      if (seen(el) && /^(已编辑|已写入)$/.test((el.querySelector('.fl-tname') || {}).textContent || '') && t > viewH() * from && t < viewH() * to) return el;
    }
    return null;
  };
  // 1 贴着底：点开视口中段的一个过程段的头，再收起
  await toBottom();
  out.start = { stick: HG.stickBtm, gap: gap() };
  // 被续话隔开的后面几段「已工作」没有头：收着的时候高度是零，上外边距也得是零——不然两段气泡之间凭空宽出一截
  const blank = Array.from(host.querySelectorAll('.fl-root .fl-hist.closed:not(.bare)')).find((el) => !el.querySelector(':scope > .fl-seghead'));
  out.blank = blank ? r1(parseFloat(getComputedStyle(blank).marginTop)) : null;
  const seg = anyHead();
  out.seg = await twice(seg);
  // 2 贴着底：先把过程区摊开（那颗头可能是「已工作」，里面那层过程段也一路摊开；这时已经不贴底了），滚回底部重新贴着，
  //   再点开里面的一条思考行、收起；摊开的都收回去
  let think = null;
  if (seg) {
    seg.click();
    await settle();
    let inner = await openShut(seg);
    await toBottom();
    // 摊开之后滚回底部，视口里换了一批收着的头（最后一轮高过视口时它在下面）：再摊一轮、再滚回底部，直到中段见得到
    // 思考行或者没有新的可摊的
    for (let i = 0; i < 3 && !nearMiddle('.fl-thead'); i++) {
      const more = await openShut();
      if (!more.length) break;
      inner = inner.concat(more);
      await toBottom();
    }
    think = nearMiddle('.fl-thead');
    out.think = await twice(think);
    // 2b 贴着底（过程区摊开着，工具行才见得到；滚回底部重新贴着）：点开一颗编辑行、收起、再点开。详情长在按钮下方：
    //   点开之后不跟着底部、离底是长出来的量；收起之后重新贴着底；再点开之后又不跟着，那颗按钮三次都留在原处
    //   （最后这一步是用户报「任意编辑点击收起，再点击展开，直接跳底」的那一下）
    await toBottom();
    out.editB = await thrice(editRow(0.1, 0.9));
    await shutAll(inner);
    seg.click();
    await settle();
  } else out.think = { found: false };
  // 3 贴着底：点完马上往上翻（没等它展开完就看别处去了）——翻走的量不许被按回那颗按钮
  await toBottom();
  const seg2 = anyHead();
  if (seg2) {
    const from = host.scrollTop, top0 = at(seg2);
    seg2.click();
    host.scrollTop = Math.max(0, from - CFG.scroll);
    await settle();
    out.scrolled = { found: true, by: r1(host.scrollTop - from), stick: HG.stickBtm, moved: r1(at(seg2) - top0) };
    seg2.click();
    await settle();
  } else out.scrolled = { found: false };
  // 4 不贴底（往上翻了一屏多）：点结论下面那颗「展开过程」——长出来的在它上方；再收起。视口上部没有就一路往上找。
  //   做完的回合收着的时候只有一行头加结论，找着的这一轮常常比它下面的内容还高：收起的时候滚动位置先被浏览器
  //   夹到底，「按住」得认出这一种、把按钮按回去（flow/press.js）。按钮到底部有多少像素记下来，看这一趟测到的是哪一种
  await toBottom();
  host.scrollTop = Math.max(0, host.scrollTop - Math.round(viewH() * 1.2));
  await settle();
  out.away = { stick: HG.stickBtm, gap: gap() };
  let col = inView('[data-fl-collapse]', 0.1, 0.7), steps = 0;
  while (!col && host.scrollTop > 0 && steps < 80) {
    host.scrollTop = Math.max(0, host.scrollTop - Math.round(viewH() * 0.7));
    await settle(0);
    col = inView('[data-fl-collapse]', 0.1, 0.7);
    steps++;
  }
  out.seek = { steps, room: col ? Math.round(host.scrollHeight - host.scrollTop - (col.getBoundingClientRect().top - host.getBoundingClientRect().top)) : null };
  out.col = await twice(col);
  // 5 不贴底：摊开视口里收着的「已工作」与过程段，点开里面的一条思考行、收起；摊开的都收回去
  const opened = await openShut();
  out.think2 = await twice(nearMiddle('.fl-thead'));
  // 5b 不贴底：历史回合上点开一颗编辑行、收起、再点开——按钮留在原处、始终不跟着底部、滚动位置不动
  out.editA = await thrice(editRow(0.1, 0.9));
  await shutAll(opened);
  // 6 滚回底部：重新跟着
  await toBottom();
  out.rolled = { stick: HG.stickBtm, gap: gap() };
  return out;
}'''


_DRIVE_SUB = r'''async function (CFG) {
  const out = {rows_max: 0, vitems_max: 0};
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const frame = () => new Promise((r) => requestAnimationFrame(() => r()));
  // 子窗格的打开入口在会话页的模块里：按入口模块图里同一个地址取，拿到的是同一个实例
  const subpaneMod = await import('./web/js/harness/subpane.js');
  const t0 = performance.now();
  try { subpaneMod._subReplay(CFG.tid, CFG.type, CFG.desc, CFG.agent, true, false, false); }
  catch (e) { out.why = String((e && e.message) || e); }
  const pane = document.querySelector('.hg-sub-msgs[data-tid="' + CFG.tid + '"]');
  if (!pane) { out.noPane = true; return out; }
  const drawn = () => !!(pane.querySelector('.fl-sub>.fl-col>.fl-vlist') && pane.querySelector('.fl-sub>.fl-col>.fl-vtail'));
  while (!drawn() && performance.now() - t0 < CFG.limit) await sleep(4);
  out.open_ms = Math.round(performance.now() - t0);
  out.timeline = drawn();
  out.inside = pane.firstElementChild ? pane.firstElementChild.className : '';
  if (!out.timeline) return out;
  await sleep(600);          // 窗格是展开出来的：等宽度稳住再量
  const head = pane.querySelector('.fl-subhead');
  const subHeadTextOf = (sel) => { const n = head.querySelector(sel); return n ? n.textContent : ''; };
  out.head = { type: subHeadTextOf('.fl-subty'), desc: subHeadTextOf('.fl-subdesc'), state: subHeadTextOf('.fl-subst'), model: subHeadTextOf('.fl-submodel') };
  out.box = { width: pane.clientWidth, height: pane.clientHeight, total: pane.scrollHeight };
  // 挂着的轮（去重）与挂着的行（只认行号形态的）
  const turnsNow = () => Array.from(new Set(Array.from(pane.querySelectorAll('.fl-sub [data-turn]')).map((n) => n.dataset.turn)));
  const rowIds = () => Array.from(pane.querySelectorAll('.fl-sub [data-row]')).map((el) => el.getAttribute('data-row'))
    .filter((v) => /^r\d/.test(v)).map((v) => Number(v.slice(1)));
  const count = () => {
    out.rows_max = Math.max(out.rows_max, rowIds().length);
    out.vitems_max = Math.max(out.vitems_max, pane.querySelectorAll('.fl-sub>.fl-col>.fl-vlist .fl-vitem').length);
  };
  // 这一拍同步读：打开之后贴着底，挂着的是末尾几轮
  const ts = turnsNow(), ii = rowIds();
  out.first = { turns: ts.length, from: ts[0] || null, to: ts[ts.length - 1] || null,
                rows: ii.length, min: ii.length ? Math.min.apply(null, ii) : 0, max: ii.length ? Math.max.apply(null, ii) : 0 };
  out.stick = pane.scrollHeight - pane.scrollTop - pane.clientHeight <= 4;
  const texts = pane.querySelectorAll('.fl-sub>.fl-col>.fl-vtail .fl-text');
  out.last_text = texts.length ? Number(texts[texts.length - 1].getAttribute('data-row').slice(1)) : null;
  count();
  const tasks = [];
  try {
    new PerformanceObserver((l) => { for (const e of l.getEntries()) tasks.push(e.duration); })
      .observe({ entryTypes: ['longtask'] });
  } catch (e) { out.noLongTask = true; }
  // 往上滚到顶：每步等一帧，记挂着的最多到多少、两帧之间最长的一段
  let last = performance.now(), gap = 0, n = 0;
  const t1 = last;
  for (let i = 0; i < 4000 && performance.now() - t1 < CFG.limit; i++) {
    pane.scrollTop = pane.scrollTop - Math.round(pane.clientHeight * 0.8);
    await frame();
    const now = performance.now();
    if (now - last > gap) gap = now - last;
    last = now; n++; count();
    if (pane.scrollTop <= 0) break;
  }
  await sleep(400);         // 挂着的稳定下来再看视口顶是哪一轮
  count();
  last = performance.now();  // 等着的这一段不算帧间隔
  const edge = pane.getBoundingClientRect().top + pane.clientTop;
  let at = null;
  for (const nd of pane.querySelectorAll('.fl-sub>.fl-col>.fl-vlist [data-turn]')) {
    if (nd.getBoundingClientRect().bottom > edge + 1) { at = nd; break; }
  }
  out.top = { reached: pane.scrollTop <= 0, turn: at ? at.dataset.turn : null,
              off: at ? Math.round((at.getBoundingClientRect().top - edge) * 10) / 10 : null };
  // 滚回底
  const t2 = performance.now();
  let m = 0;
  for (let i = 0; i < 4000 && performance.now() - t2 < CFG.limit; i++) {
    const was = pane.scrollTop;
    pane.scrollTop = was + Math.round(pane.clientHeight * 0.8);
    await frame();
    const now = performance.now();
    if (now - last > gap) gap = now - last;
    last = now; m++; count();
    if (pane.scrollTop <= was) break;
  }
  await sleep(300);         // 等挂着的稳定下来、长任务的回调派发完再读
  count();
  out.alive = drawn();      // 滚完之后时间线还在（整棵树没了的话「贴底」是假象：没内容可滚了）
  out.stuckBottom = out.alive && pane.scrollHeight - pane.scrollTop - pane.clientHeight <= 4;
  out.scroll = { steps: n + m, up: n, ms: Math.round(performance.now() - t1), worst_gap_ms: Math.round(gap),
                 longest_task_ms: Math.round(Math.max.apply(null, [0].concat(tasks))) };
  // 激活一次这个 tab（点 tab 条上它自己那一格）：窗格的流不许被停——激活之后推来的一行要出现在窗格里
  const tab = document.querySelector('.hg-sub-tab[data-hg-subtab="' + CFG.tid + '"]');
  out.activate = { tab: !!tab };
  if (tab) {
    const tA = performance.now();
    tab.click();
    await frame();
    await frame();
    await fetch('/__probe/push?i=0&to=sub');
    while (!pane.textContent.includes(CFG.subLine) && performance.now() - tA < CFG.limit) await sleep(4);
    out.activate = { tab: true, got: pane.textContent.includes(CFG.subLine), ms: Math.round(performance.now() - tA) };
  }
  return out;
}'''


def _synth(out, real=None, script=None):
    """让生成器出一份帧（real 给了就是真数据的；script 是合成剧本的名字，不给用「一整天」）。它在子进程里落账本、
    归约、重建，自己先核过落盘位置都在工程内 .temp；形态规则对不上就非零退出。"""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", FC_TEST_CHILD="1", PYTHONIOENCODING="utf-8")
    cmd = [sys.executable, os.path.join(ROOT, "tests", "helpers", "big_session.py"), "--out", out]
    if real:
        cmd += ["--real", real]
    elif script == "many":
        cmd += ["--script", "many"]
    r = subprocess.run(cmd,
                       cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    if r.returncode != 0:
        raise RuntimeError("合成器失败了：%s" % r.stderr.decode("utf-8", "replace")[-600:])
    return json.loads(r.stdout.decode("utf-8"))


def _world(path):
    """读合成器出的帧，只留接口桩要的：首屏那一窗、全量投影（回合窗之前的行接上回合窗）、纪元号，
    与全量投影翻成子代理形态的那一份。"""
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    head = d["head"]["data"]["snapshot"]
    out = {"epoch": d["epoch"], "head": head, "rows": d["lead"] + d["full"]["data"]["snapshot"]["rows"],
            "first_page": d["pages"][0] if d["pages"] else None}
    out["subPane"] = _sub_form(out["rows"])
    return out


def _turns(w):
    """快照带的回合清单每一项的第一行（行号），按行序——判「点了窗口之外的那一枚取到哪儿」要对的数。"""
    return [t["f"] for t in w["head"].get("turns") or []]


def _page(w, before, limit):
    """照真后端的取法切一页（v4proto.older_rows，行数夹在 1~200、不给按 60）：行号小于 before 的行里，
    从末尾往前取 limit 行。more：这页之前还有没有行。"""
    rows, hi, n = w["rows"], 0, len(w["rows"])
    while hi < n and rows[hi]["rowId"] < before:
        hi += 1
    limit = min(max(limit or 60, 1), 200)
    lo = hi - limit if hi > limit else 0
    # atSeq 取快照那一刻的序号：桩里投影不往前走，出页时就是它。字段与真后端的 older_page 同一套
    return {"ok": True, "before": before, "more": lo > 0, "atSeq": w["head"]["seq"], "epoch": w["epoch"], "rows": rows[lo:hi]}


def check_first_page(got, want):
    """接口桩切出来的第一页（行号序列）与合成器给的那一页逐行相同。不同就抛——桩切错了，后面「取到头」的
    结论全是假的。"""
    if got != want:
        raise RuntimeError("接口桩切出来的第一页（%d 行，%s…%s）与合成器给的那一页（%d 行，%s…%s）不一样"
                           % (len(got), got[:1], got[-1:], len(want), want[:1], want[-1:]))


def _shape(w):
    """判据要对的那几个数：全量多少行、首屏多少行、首屏从哪一行起、投影的第一行与末行。"""
    rows, tail = w["rows"], len(w["head"]["rows"])
    return {"rows": len(rows), "tail": tail, "tail0": rows[-tail]["rowId"],
            "first": rows[0]["rowId"], "last": rows[-1]["rowId"], "turns": _turns(w),
            "subPane": _sub_shape(w["subPane"])}


_CONTINUED = re.compile(r"^This session is being continued from a previous conversation", re.I)


def _opens(row):
    """这一行是不是一轮的开头：一条派发消息。压缩续接的总结也是用户消息，但它并进所在的回合。"""
    return row["kind"] == "user_input" and not _CONTINUED.match(str(row.get("text") or "").strip())


def _ms(v):
    """时刻统一成毫秒（照前端 text.js 的 toMs）：数字原样，认不出的算 0。"""
    if isinstance(v, (int, float)):
        return v
    try:
        return int(datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000)
    except Exception:
        return 0


def _squash(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _sub_form(rows):
    """全量投影翻成子代理那一份投影的形态，照服务端给子代理的口径（v4feed 的子代理分支）：没有回合头、标记行与
    子代理镜像行，行上的回合号都是同一个；派发消息压掉首尾空白、截到一千二百字（以「<」开头的、投递指令那一条
    不进行流），正文与思考截到两千字；结论不进行流，只在状态里（最后一条正文的全文，最多八千字）。最后一轮一个字
    都还没说的（只有派发消息）那一份是「在跑」——这里不看它，取做完了的样子。
    返回 { snap（订阅流回的那一份）, rounds（每一轮的行号）, final_row }：final_row 是结论该画在哪一行——正文
    就是结论的不另补，要补的排在末行之后（规则在 harness/flow/subshape.js，这里自己按规则算，不调被测的）。"""
    out = []
    for r in rows:
        if r["kind"] in ("turn_header", "marker", "subagent"):
            continue
        row = dict(r, turnId="s")
        row.pop("streaming", None)
        if row["kind"] == "user_input":
            text = str(row.get("text") or "").strip()
            if text[:1] == "<" or text.startswith("[handback-send-enforce]"):
                continue
            row["text"] = text[:1200]
        if row["kind"] in ("assistant_text", "reasoning"):
            row["text"] = str(row.get("text") or "")[:2000]
        out.append(row)

    def last_ask(rs, k):
        while k > 0 and not _opens(rs[k]):
            k -= 1
        return k
    at = last_ask(out, len(out) - 1)
    if not any(r["kind"] == "assistant_text" for r in out[at + 1:]):
        out = out[:at]
        at = last_ask(out, at - 1)
    rounds, cur = [], None
    for r in out:
        if cur is None or _opens(r):
            cur = []
            rounds.append(cur)
        cur.append(r["rowId"])
    texts = [r for r in out[at + 1:] if r["kind"] == "assistant_text"]
    final = ""
    if texts:
        final = next(str(r.get("text") or "") for r in rows if r["rowId"] == texts[-1]["rowId"])[:8000]
    state = {"done": bool(texts), "err": False, "final": final,
             "_doneAt": _ms(out[-1].get("at")) if texts else 0}
    same = bool(texts) and _squash(texts[-1]["text"]) == _squash(final)
    return {"snap": {"seq": 1, "firstRowId": out[0]["rowId"], "rows": out, "older": False, "state": state},
            "rounds": rounds, "final_row": texts[-1]["rowId"] if same else out[-1]["rowId"] + 0.25}


def _sub_shape(f):
    """子窗格那几条判据要对的数：全量多少行、分几轮、结论该画在哪一行。"""
    return {"rows": len(f["snap"]["rows"]), "turns": len(f["rounds"]), "final_row": f["final_row"]}


def _live_script(base):
    """实时趟的剧本：前十一笔是会话页记账的那一段，后面接逐字趟（新回合、思考行的第一批字符、逐字若干拍、定稿；正文行的
    第一批字符、逐字若干拍、定稿；回合收尾）。
    每一步在推的那一刻才求值（时刻就是它到达页面的时刻——点停止那一步的回合结束时刻要对得上用户点下去的那一刻），
    返回这一步的增量清单。行的形态照后端出帧的地方（v4proto.mk_row、v4feed 里各处）：整行更新是换整行，所以更新的行
    带全字段；痕迹行没有回合号；逐字追加是追加操作、不占行号。"""
    t1, t2, t3 = LIVE_TURNS
    bash = {"command": "npm test --silent"}
    task = {"description": LIVE_DESC, "subagent_type": "Explore", "prompt": "去看看"}

    def now():
        return int(time.time() * 1000)

    def row(i, turn, kind, **fields):
        d = {"rowId": base + i, "turnId": turn, "kind": kind, "at": now(), "atSeq": 0}
        d.update(fields)
        return d

    def head(i, turn, state, **fields):
        at = fields.pop("at", None) or now()
        return row(i, turn, "turn_header", at=at, state=state, origin="userInput", model="probe-model",
                   startedAt=fields.pop("startedAt", None) or at, **fields)

    def tool(i, turn, tid, name, status, inp, **fields):
        at = fields.pop("at", None) or now()
        return row(i, turn, "tool_call", at=at, tid=tid, tool=name, status=status, input=inp,
                   startedAt=fields.pop("startedAt", None) or at, **fields)

    def sub(i, turn, status, **fields):
        return row(i, turn, "subagent", tid="probe-task-1", agentType="Explore", status=status,
                   summary=fields.pop("summary", LIVE_DESC), childTopic="sub:" + LIVE_AGENT, **fields)

    def ask(i, text):
        return row(i, t1 if i < 6 else (t2 if i < 11 else t3), "user_input", text=text, files=[], images=0, cmd="")

    def added(r):
        return {"op": "row.appended", "row": r}

    def updated(r):
        return {"op": "row.upserted", "row": r}

    def state(patch):
        return {"op": "state.updated", "patch": patch}

    return [
        # 新回合起跑
        lambda: [added(head(1, t1, "running")), added(ask(2, "派一个子代理出去看看")), state({"busy": True, "curTurn": t1})],
        # 两个工具起跑，其中一个是派出子代理（镜像行跟着到）
        lambda: [added(tool(3, t1, "probe-tool-1", "Bash", "running", bash)),
                 added(tool(4, t1, "probe-task-1", "Task", "running", task)), added(sub(5, t1, "running"))],
        lambda: [updated(tool(3, t1, "probe-tool-1", "Bash", "success", bash, output="ok: 3 passed", endedAt=now()))],
        lambda: [updated(sub(5, t1, "success", summary="看完了，没问题", endedAt=now()))],
        lambda: [updated(head(1, t1, "success", endedAt=now(), activeMs=4200)), state({"busy": False})],
        # 第二个回合里给它续派，顺手更新了待办清单
        lambda: [added(head(6, t2, "running")), added(ask(7, "再让它看一眼")),
                 added(tool(8, t2, "probe-send-1", "SendMessage", "running", {"to": LIVE_AGENT, "message": "再看一眼"})),
                 added(tool(9, t2, "probe-todo-1", "TodoWrite", "success", {"todos": [dict(t) for t in LIVE_TODOS]})),
                 state({"busy": True, "curTurn": t2})],
        # 用户点了停止之后后端的中断：痕迹行、没定稿的回合头翻成被取消、置闲
        lambda: [added(row(10, "", "marker", mkind="interrupted", text="已中断")),
                 updated(head(6, t2, "cancelled", endedAt=now())), state({"busy": False})],
        lambda: [state({"compacting": True, "compactT0": now()})],
        lambda: [state({"compacting": False})],
        # 再续派一次，然后会话在别处被打断（不是用户在这个页面上点的停止）：没有人做本地收尾，后端的退出痕迹行到了
        lambda: [added(head(11, t3, "running")), added(ask(12, "最后一件事")),
                 added(tool(13, t3, "probe-send-2", "SendMessage", "running", {"to": LIVE_AGENT, "message": "收个尾"})),
                 state({"busy": True, "curTurn": t3})],
        lambda: [added(row(14, "", "marker", mkind="exit", text="")),
                 updated(head(11, t3, "cancelled", endedAt=now())), state({"busy": False})],
        # 逐字趟：再开一个回合，一条思考行先想后答
        lambda: [added(head(15, STREAM_TURN, "running")),
                 added(row(16, STREAM_TURN, "user_input", text="想清楚再答", files=[], images=0, cmd="")),
                 state({"busy": True, "curTurn": STREAM_TURN})],
        # 思考行的第一批字符：建行，带上「流出中」的记号
        lambda: [added(row(17, STREAM_TURN, "reasoning", text=STREAM_FIRST, streaming=True))],
    ] + [
        # 之后每一拍只往这一行追加一行字
        lambda: [{"op": "row.delta", "rowId": base + 17, "path": "text", "append": STREAM_LINE}]
        for _ in range(STREAM_ROWS)
    ] + [
        # 思考行定稿：整行换掉，不再流出
        lambda: [updated(row(17, STREAM_TURN, "reasoning", text=STREAM_FIRST + STREAM_LINE * STREAM_ROWS, durMs=1500))],
    ] + [
        # 正文逐字趟：思考定稿之后正文行也逐字流出——第一批字符建行，带上「流出中」的记号
        lambda: [added(row(18, STREAM_TURN, "assistant_text", text=BODY_FIRST, streaming=True, model="probe-model"))],
    ] + [
        # 之后每一拍只往这一行追加一段（默认参数绑住这一拍的值：闭包不绑）
        lambda part=part: [{"op": "row.delta", "rowId": base + 18, "path": "text", "append": part}]
        for part in BODY_PARTS
    ] + [
        # 正文定稿：整行换掉；回合收尾
        lambda: [updated(row(18, STREAM_TURN, "assistant_text", text=BODY_FIRST + "".join(BODY_PARTS), model="probe-model"))],
        lambda: [updated(head(15, STREAM_TURN, "success", endedAt=now(), activeMs=3600)),
                 state({"busy": False})],
    ]


def _reg_answer(now):
    """注册表的一份应答：实时趟派出去的那个子代理做完了（投影里它那一行还在跑），另一个是只在注册表里有的。"""
    def one(aid, desc, tid, t0, end):
        return {"agentId": aid, "found": True, "type": "Explore", "desc": desc, "status": "done", "t0": t0,
                "doneAt": end, "rounds": 1, "lastActive": end, "tids": [tid], "bg": False}
    return json.dumps({"ok": True, "rev": 1,
                       "tidMap": {"probe-task-1": LIVE_AGENT, "toolu_old_1": LIVE_OLD_AGENT},
                       "agents": {LIVE_AGENT: one(LIVE_AGENT, LIVE_DESC, "probe-task-1", now - 9000, now),
                                  LIVE_OLD_AGENT: one(LIVE_OLD_AGENT, LIVE_OLD_DESC, "toolu_old_1",
                                                      now - 60000, now - 50000)}}, ensure_ascii=False)


def _live_world(w):
    """给实时那一趟备好：剧本（行号接在全量投影的末行之后）、接口桩手里的增量帧队列与注册表应答队列、序号（接在
    快照的序号之后，增量帧的区间才接得上页面的游标）。"""
    w["liveBase"] = w["rows"][-1]["rowId"]
    w["script"] = _live_script(w["liveBase"])
    w["live"], w["regq"] = [], []
    w["liveSeq"] = w["head"]["seq"]


def _live_cfg(w):
    return {"sid": SID, "limit": MAX_LIVE_MS, "base": w["liveBase"], "agent": LIVE_AGENT, "oldAgent": LIVE_OLD_AGENT,
            "streamRows": STREAM_ROWS, "bodyRows": BODY_ROWS, "wait": MAX_BODY_WAIT_MS, "streamTurn": STREAM_TURN}


def _live_problems(m, sh):
    """实时趟的判据（m 是那一趟报回来的对象；sh 是该对的数），返回问题清单。十六步都要在上限之内落定：
      回合起跑——会话置忙、尾上跟着运行指示、发送键成了停止；
      工具与子代理起跑——投影里两笔工具行都在（那条命令、派出子代理）、档案建出来并桥上代理号、主窗里它那一行在转、
      窗格自己亮了、派出去的那一段话已在窗格里；
      工具收尾——那条命令的行翻成做完，派出子代理的那一行不翻；
      注册表比投影先说它结束——档案落定、行跟着停、回放档里没代理号的那一条补上；
      投影的终态到了——档案与行都不变（不许翻回在跑）、窗格在 tab 条上不再标着运行中；
      回合收尾——回合头翻成成功（带活跃时长）、忙闲落下；
      续派——档案复活成两轮、那条消息进了它的窗格；窗格关掉再开那条消息还在；
      窗格——自愈检查跑过之后没被重开（会话流画的窗格不许被当成空壳）；
      点停止——本地收尾只落忙闲：回合头还是投影说的在跑、不替它定稿；后端的中断帧到了之后这个回合头翻成被取消、
      成功的那个不翻、在跑的子代理落定、消息区里只有会话流一个孩子（多出来的是游离的行）；
      压缩——提示出来、计时在走（跳到下一格）、压完收走；
      再续派——档案复活成三轮；
      会话在别处被打断（不是用户点的停止）——忙闲落下、在跑的子代理落定、回合头翻成被取消、痕迹行到了、运行指示收走、
      上一个被取消的照旧。
      回合与工具的账都读投影里的行（回合头行、工具行）——会话页自己不记这些。待办清单不在这里量：它由任务管理面板
      问后端要（tests/js/task-panel.test.mjs），不跟着流帧走。
      逐字趟的四步与每一拍、正文逐字趟的两步与每一拍各有一份判据（_stream_problems、_body_problems），回合收尾自动收起
      一份（_fold_problems），并在这里一起报。"""
    if not m:
        return ["实时趟这一趟没跑"]
    if m.get("noHost"):
        return ["实时趟：会话面板没建出来"]
    bad, steps = [], m.get("steps") or []
    if len(steps) != 16:
        bad.append("实时趟记了 %s 步，该是 16 步" % len(steps))
    for i, one in enumerate(steps):
        if not one.get("ok"):
            bad.append("实时趟第 %s 步没在 %s 毫秒内落定" % (i + 1, MAX_LIVE_MS))
    show = lambda v: json.dumps(v, ensure_ascii=False)
    before = m.get("before") or {}
    s = m.get("s1") or {}
    if s.get("busy") is not True:
        bad.append("回合起跑后会话还是%s的" % ("忙" if s.get("busy") else "闲"))
    if not s.get("live"):
        bad.append("回合起跑后尾上没有运行指示")
    if s.get("send") != "停止生成":
        bad.append("回合起跑后发送键写的是「%s」，该是「停止生成」" % s.get("send"))
    if s.get("head") != "running":
        bad.append("回合起跑后回合头是「%s」" % s.get("head"))
    s = m.get("s2") or {}
    bash, task = s.get("bash") or {}, s.get("task") or {}
    if (bash.get("kind"), bash.get("preview"), bash.get("done"), bash.get("n")) != ("bash", "npm test --silent", False, 1):
        bad.append("工具起跑后投影里那条命令的行是 %s，该是 bash、预览「npm test --silent」、没翻、一行" % show(bash))
    if (task.get("kind"), task.get("done"), task.get("n")) != ("agent", False, 1):
        bad.append("派出子代理后投影里那一行是 %s，该是 agent、没翻、一行" % show(task))
    f = s.get("file") or {}
    if f.get("done") is not False or s.get("tidMap") != LIVE_AGENT:
        bad.append("子代理起跑后档案是 %s、调用号桥到的是「%s」" % (show(f), s.get("tidMap")))
    r = s.get("row")
    if not r or not r.get("run"):
        bad.append("子代理起跑后主窗里它那一行没在转：%s" % show(r))
    if not s.get("pane"):
        bad.append("子代理起跑后窗格没自己亮起来")
    if s.get("tab") is not True:
        bad.append("子代理起跑后窗格在 tab 条上没标着运行中")
    if not s.get("ask"):
        bad.append("派出去的那一段话没进窗格（窗格里是 %s）" % show((m.get("s2") or {}).get("ask")))
    s = m.get("s3") or {}
    bash, task = s.get("bash") or {}, s.get("task") or {}
    if bash.get("done") is not True or bash.get("err") or bash.get("n") != 1:
        bad.append("工具收尾后投影里那条命令的行是 %s，该是翻成做完了、没出错、一行" % show(bash))
    if task.get("done"):
        bad.append("工具收尾时把派出子代理的那一行也翻成做完了")
    s = m.get("s4") or {}
    f, r = s.get("file") or {}, s.get("row") or {}
    if f.get("done") is not True or f.get("keys") != (before.get("files") or 0) + 2:
        bad.append("注册表说它结束之后档案是 %s，该是落定了、多出两个（它和注册表里那个老的）" % show(f))
    if r.get("run") or r.get("word"):
        bad.append("注册表说它结束之后主窗里它那一行还在转（%s）" % show(r))
    if s.get("back") != LIVE_OLD_AGENT:
        bad.append("回放档里那条没代理号的补成了「%s」，该是「%s」" % (s.get("back"), LIVE_OLD_AGENT))
    if not s.get("old"):
        bad.append("注册表里那个老的子代理没进档案")
    s = m.get("s5") or {}
    if (s.get("file") or {}).get("done") is not True or (s.get("row") or {}).get("run"):
        bad.append("投影的终态到了之后档案或那一行变了：%s" % show(s))
    if s.get("tab") is not False:
        bad.append("投影的终态到了之后窗格在 tab 条上还标着运行中")
    s = m.get("s6") or {}
    t = s.get("turn") or {}
    if (t.get("st"), t.get("dur")) != ("success", 4):
        bad.append("回合收尾后回合头是「%s」、活跃 %s 秒，该是成功、4 秒" % (t.get("st"), t.get("dur")))
    if s.get("n") != (before.get("turns") or 0) + 1:
        bad.append("回合收尾后投影里回合头共 %s 个（之前 %s 个），该只多一个" % (s.get("n"), before.get("turns")))
    if s.get("busy") is not False:
        bad.append("回合收尾后会话还是忙的")
    s = m.get("s7") or {}
    f = s.get("file") or {}
    if f.get("done") is not False or f.get("rounds") != 2 or not f.get("send"):
        bad.append("续派之后档案是 %s，该是复活成两轮、带着本轮发出的时刻" % show(f))
    if not s.get("msg"):
        bad.append("续派之后那条消息没进它的窗格：%s" % show(s))
    if s.get("again") is not True:
        bad.append("窗格关掉再开之后，续派的那条消息不在窗格里了（视图是重建的，账上没销的消息要再交一遍）")
    if (m.get("heal") or {}).get("opens") != 1:
        bad.append("自愈检查跑过之后窗格被重开了：连同它自己亮起来的那一次共开了 %s 次，该只有一次"
                   % (m.get("heal") or {}).get("opens"))
    s = m.get("s8a") or {}
    if s.get("busy") is not False or s.get("send") != "发送（Enter）":
        bad.append("点了停止之后会话是%s的、发送键写的是「%s」" % ("忙" if s.get("busy") else "闲", s.get("send")))
    # 本地收尾不往消息区放东西：回合头还是续派那一步之后的那么多（多出来的那一个是续派开的回合），这一回合头还没被翻
    if s.get("n") != (m.get("s6") or {}).get("n", 0) + 1:
        bad.append("点了停止之后投影里回合头共 %s 个，该比第一回合收尾时只多续派的那一个" % s.get("n"))
    if s.get("head") != "running":
        bad.append("点了停止、中断帧还没到，回合头已经翻成「%s」了（本地收尾不许替投影定稿）" % s.get("head"))
    # 消息区的孩子此刻就该与这一趟开跑前一样：本地收尾往消息区放过东西的话，哪怕中断帧到了之后被收场摘掉，这一拍也看得见
    if s.get("host") != (m.get("before") or {}).get("host"):
        bad.append("点了停止、中断帧还没到，消息区里是 %s：本地收尾不往消息区放东西（起跑前是 %s）"
                   % (show(s.get("host")), show((m.get("before") or {}).get("host"))))
    s = m.get("s8") or {}
    if s.get("interrupt") != 1:
        bad.append("中断的帧到了之后被取消的回合头有 %s 个，该只有一个（这一回合）" % s.get("interrupt"))
    if s.get("ok") != 1:
        bad.append("成功的回合头有 %s 个，该是一个" % s.get("ok"))
    if s.get("head") != "cancelled" or s.get("marker") is not True:
        bad.append("中断的帧到了之后回合头是「%s」、痕迹行%s" % (s.get("head"), "没到" if s.get("marker") is not True else "到了"))
    f = s.get("file") or {}
    if f.get("done") is not True or not (f.get("err") or f.get("stopped")):
        bad.append("中断之后在跑的子代理没落定：%s" % show(f))
    if (s.get("row") or {}).get("run"):
        bad.append("中断之后主窗里它那一行还在转")
    if s.get("host") != ["fl-root"]:
        bad.append("点了停止之后消息区里是 %s：只该有会话流一个孩子，多出来的是游离的行" % show(s.get("host")))
    a, b = (m.get("s9a") or ""), (m.get("s9b") or "")
    if "正在压缩上下文" not in a:
        bad.append("压缩开始后流里的提示是「%s」" % a)
    if not b or b == a:
        bad.append("压缩提示的计时没在走：「%s」→「%s」" % (a, b))
    s = m.get("s9") or {}
    if s.get("compacting") is not False or s.get("after"):
        bad.append("压完之后压缩提示没收走：%s" % show(s))
    s = m.get("s10") or {}
    f = s.get("file") or {}
    if s.get("busy") is not True or f.get("done") is not False or f.get("rounds") != 3:
        bad.append("再续派之后会话是%s的、档案是 %s，该是在跑、复活成三轮" % ("忙" if s.get("busy") else "闲", show(f)))
    s = m.get("s11") or {}
    if s.get("busy") is not False or s.get("live"):
        bad.append("被别处打断之后会话还是忙的、运行指示%s" % ("没收走" if s.get("live") else "收走了"))
    f = s.get("file") or {}
    if f.get("done") is not True or not (f.get("err") or f.get("stopped")):
        bad.append("被别处打断之后在跑的子代理没落定：%s" % show(f))
    if s.get("head") != "cancelled" or s.get("marker") is not True:
        bad.append("被别处打断之后回合头是「%s」、痕迹行%s" % (s.get("head"), "没到" if s.get("marker") is not True else "到了"))
    if s.get("interrupt") != 2 or s.get("ok") != 1:
        bad.append("被别处打断之后被取消的回合头共 %s 个、成功 %s 个，该是两个、一个" % (s.get("interrupt"), s.get("ok")))
    return bad + _stream_problems(m.get("stream")) + _body_problems(m.get("body")) + _fold_problems(m.get("fold"))


def _fold_problems(f):
    """回合收尾自动收起的判据（f 是那一趟报回来的对象；用户拍板「zcode在AI回复最后一个消息时，会将中间所有执行过程
    全部收起，只保留已工作和最后的结论」），返回问题清单：
      正文流出期间——这一层还没收（不带 closed）、没有「已工作」的头、结论之前的思考行看得见；
      回合收尾——收起（带上 closed）、头写「已工作」、思考行不见了、留在外面的只有结论（正文在、带操作栏）；
      点那颗头——思考行回来、头留在原处；再点收起——思考行又不见、头还在原处；
      这一层的样子照 ZCode（用户令「zcode的已工作，前面没有笔状svg图标」「没有前面的缩进，是和最后结论是同缩进的
      (同级别)，没有前面的指引线」「ZCode 的头下面有分隔线…保持一致，都保持一致」）——头里只有一枚折叠箭头、底下有
      分隔线；点开之后展开体没有导线、里面第一个条目与结论同缩进。"""
    if not f:
        return ["回合收尾自动收起这一段没量到"]
    bad = []
    live, done = f.get("live") or {}, f.get("done") or {}
    if live.get("think") is not True:
        bad.append("正文流出期间结论之前的思考行没量到看得见（%s）" % live.get("think"))
    if live.get("hist") != "fl-hist bare" or live.get("head"):
        bad.append("正文流出期间这一层是「%s」、头是「%s」，该是摊着的、没有头" % (live.get("hist"), live.get("head")))
    if done.get("hist") != "fl-hist closed" or "已工作" not in (done.get("head") or ""):
        bad.append("回合收尾之后这一层是「%s」、头是「%s」，该收起、头写「已工作」" % (done.get("hist"), done.get("head")))
    if done.get("think") is not False:
        bad.append("回合收尾之后结论之前的思考行还看得见（%s）" % done.get("think"))
    if not done.get("final") or not done.get("body"):
        bad.append("回合收尾之后结论没留在外面（带操作栏的正文 %s、正文 %s）" % (done.get("final"), done.get("body")))
    if done.get("buttons") != 2:
        bad.append("回合收尾之后结论的操作栏里有 %s 颗按钮，该是 2 颗（复制、展开过程；最后一个回合之后没有可删的回合，不画回滚按钮）" % done.get("buttons"))
    for key, word, back in (("open", "点「已工作」的头之后", True), ("shut", "再点收起之后", False)):
        one = f.get(key)
        if not one:
            bad.append("%s没量到（视口里没找到那颗头）" % word)
            continue
        if one.get("think") is not back:
            bad.append("%s思考行%s" % (word, "没回来" if back else "还在"))
        if not _num(one.get("moved")) or abs(one["moved"]) > MAX_PRESS_MOVE_PX:
            bad.append("%s那颗头挪了 %s 像素：该留在原处" % (word, one.get("moved")))
    face = done.get("face") or {}
    if face.get("svgs") != 1:
        bad.append("回合收尾之后「已工作」的头里有 %s 枚图形：该只有一枚折叠箭头、没有图标" % face.get("svgs"))
    if face.get("rule") != 1:
        bad.append("回合收尾之后「已工作」的头底下分隔线是 %s 像素：该是 1 像素" % face.get("rule"))
    face = (f.get("open") or {}).get("face") or {}
    if face.get("line") != 0:
        bad.append("点开「已工作」之后展开体左侧的导线是 %s 像素：该没有" % face.get("line"))
    if not _num(face.get("indent")) or abs(face["indent"]) > 1:
        bad.append("点开「已工作」之后里面第一个条目与结论的左边差 %s 像素：该同缩进" % face.get("indent"))
    if (f.get("open") or {}).get("stick") is not False:
        bad.append("点「已工作」的头之后还跟着底部（用户点开的是这一块，不是底部）")
    if (f.get("shut") or {}).get("stick") is not True:
        bad.append("再点收起之后底部回到了视口里，却没重新跟着")
    return bad


def _stream_problems(m):
    """逐字趟的判据（m 是那一趟报回来的对象），返回问题清单：
      四步都落定——新回合起跑、思考行的第一批字符到了、定稿、回合收尾；
      思考行出来的那一拍——提交完就贴着底（新行到了不等绘制之后再贴）；
      回合在跑、一个字还没出的那一段——页面里动的全在运行指示里；
      逐字每一拍——都画上了；长高了的那一帧就贴着底；动的只有这一行；从帧进仓库到下一帧开头不超时；
      展开的思考体确实长高了足够的拍（不然「到达那一帧就贴底」量不到）；两帧之间没有隔得太久的；
      点开思考行——留在原处、不再跟着底部（底部被推出视口）；滚回底部——重新跟着；
      定稿之后这一行不再写着正在思考；回合收尾之后会话闲下来、运行指示收走。"""
    if not m:
        return ["逐字趟这一趟没跑"]
    bad = []
    steps = m.get("steps") or []
    if len(steps) != 4:
        bad.append("逐字趟记了 %s 步，该是 4 步" % len(steps))
    for i, one in enumerate(steps):
        if not one.get("ok"):
            bad.append("逐字趟第 %s 步没在 %s 毫秒内落定" % (i + 1, MAX_LIVE_MS))
    arrive = m.get("arrive") or {}
    if arrive.get("gap", -1) < 0 or arrive["gap"] > AT_BOTTOM:
        bad.append("思考行出来的那一拍提交完没贴着底（离底 %s 像素）" % arrive.get("gap"))
    timer = m.get("timer") or {}
    if (timer.get("n") or 0) - (timer.get("live") or 0) != 0:
        bad.append("回合在跑、一个字还没出的那一段页面里动了 %s 处，其中 %s 处不在运行指示里：%s"
                   % (timer.get("n"), (timer.get("n") or 0) - (timer.get("live") or 0), timer.get("rows")))
    beats = m.get("beats") or []
    if len(beats) != STREAM_ROWS:
        bad.append("逐字趟记了 %s 拍，该是 %s 拍" % (len(beats), STREAM_ROWS))
    think = m.get("row")
    shown = lambda i: ", ".join(str(x) for x in i[:8]) + ("…" if len(i) > 8 else "")
    lost = [i + 1 for i, b in enumerate(beats) if not b.get("ok")]
    if lost:
        bad.append("逐字趟第 %s 拍没在 %s 毫秒内画上" % (shown(lost), MAX_LIVE_MS))
    off = [(i + 1, b.get("gap")) for i, b in enumerate(beats) if b.get("ok") and b.get("gap", -1) > AT_BOTTOM]
    if off:
        bad.append("逐字趟第 %s 拍到达的那一帧没贴着底（离底 %s 像素）" % (shown([x[0] for x in off]), shown([x[1] for x in off])))
    wide = [(i + 1, b.get("rows")) for i, b in enumerate(beats) if b.get("ok") and b.get("rows") != [think]]
    if wide:
        bad.append("逐字趟第 %s 拍动的不止这一行：%s" % (shown([x[0] for x in wide]), wide[0][1]))
    grew = sum(1 for a, b in zip(beats, beats[1:]) if b.get("h", 0) - a.get("h", 0) >= 8)
    if grew < MIN_GREW:
        bad.append("展开的思考体只长高了 %s 拍，不到 %s 拍——「到达那一帧就贴底」量不到" % (grew, MIN_GREW))
    # 点开这一行：留在原处（上方没长东西、也没被拽着贴底而往上跑）；底部被推出视口就不再跟着；滚回底部重新跟着
    openedAt = m.get("open") or {}
    if not isinstance(openedAt.get("moved"), (int, float)) or abs(openedAt["moved"]) > MAX_PRESS_MOVE_PX:
        bad.append("点开思考行之后那一行挪了 %s 像素：该留在原处" % openedAt.get("moved"))
    if openedAt.get("stick") is not False:
        bad.append("点开思考行之后还跟着底部（用户点开的是这一行，不是底部）")
    if not isinstance(openedAt.get("gap"), (int, float)) or openedAt["gap"] <= AT_BOTTOM:
        bad.append("点开思考行之后离底只有 %s 像素：展开的思考体该把底部推出视口" % openedAt.get("gap"))
    rb = m.get("rebound") or {}
    if rb.get("stick") is not True or not isinstance(rb.get("gap"), (int, float)) or rb["gap"] > AT_BOTTOM:
        bad.append("点开之后滚回底部还没重新跟着（贴底标记 %s、离底 %s 像素）" % (rb.get("stick"), rb.get("gap")))
    slow = [b.get("frame") or 0 for b in beats]
    if slow and max(slow) > MAX_BEAT_MS:
        bad.append("逐字趟一拍从帧进仓库到下一帧开头最慢 %s 毫秒，超过 %s 毫秒" % (max(slow), MAX_BEAT_MS))
    fr = m.get("frames") or {}
    if (fr.get("max") or 0) > MAX_FRAME_GAP_MS:
        bad.append("逐字趟两帧之间最长隔了 %s 毫秒" % fr.get("max"))
    if ((m.get("done") or {}).get("word") or "").find("正在") >= 0:
        bad.append("定稿之后这一行还写着「%s」" % (m.get("done") or {}).get("word"))
    after = m.get("after") or {}
    if after.get("busy") is not False or after.get("live"):
        bad.append("逐字趟的回合收尾之后会话还是%s的、运行指示%s"
                   % ("忙" if after.get("busy") else "闲", "没收走" if after.get("live") else "收走了"))
    return bad


def _body_problems(m):
    """正文逐字趟的判据（m 是那一趟报回来的对象），返回问题清单：
      两步都落定——正文行的第一批字符到了、定稿（换成整段渲染）；
      正文行出来的那一拍——画面上有字、只有还在长的那一个容器、提交完就贴着底；
      逐字每一拍——该动的都画上了（画面本来就不变的拍不算）、不该动的没白重画；画面上的字不少过上一拍；到达的那一帧
      贴着底；动的只有这一行；
      稳定下来的块——还在长的那一个容器不换、稳定下来的容器只往里加（原来那几个节点还在）、里面的内容不再动；这一趟里
      确实稳定过足够的块（不然「稳定的不重画」量不到）；代码块在长的时候带着壳（与定稿之后同一个样子）；
      每拍从帧进仓库到下一帧开头不超时；两帧之间没有隔得太久的；
      定稿之后——整段在原来那一个容器里（按块分的容器收走）、这一块的高度不变、每一块都留在原来的位置上、贴着底的照旧贴着底；
      回合收尾之后会话闲下来、运行指示收走。"""
    if not m:
        return ["正文逐字趟这一趟没跑"]
    bad = []
    steps = m.get("steps") or []
    if len(steps) != 2:
        bad.append("正文逐字趟记了 %s 步，该是 2 步" % len(steps))
    for i, one in enumerate(steps):
        if not one.get("ok"):
            bad.append("正文逐字趟第 %s 步没在 %s 毫秒内落定" % (i + 1, MAX_LIVE_MS))
    beats = m.get("beats") or []
    if len(beats) != BODY_ROWS:
        bad.append("正文逐字趟记了 %s 拍，该是 %s 拍" % (len(beats), BODY_ROWS))
    shown = lambda i: ", ".join(str(x) for x in i[:8]) + ("…" if len(i) > 8 else "")
    arr = m.get("arrive") or {}
    if arr.get("chars", 0) <= 0:
        bad.append("正文行的第一批字符到了之后画面上没有字")
    if len(arr.get("parts") or []) != 1:
        bad.append("正文行的第一批字符到了之后按块分的容器是 %s 个，该只有还在长的那一个" % len(arr.get("parts") or []))
    if arr.get("gap", -1) < 0 or arr["gap"] > AT_BOTTOM:
        bad.append("正文行出来的那一拍提交完没贴着底（离底 %s 像素）" % arr.get("gap"))
    row = m.get("row")
    lost = [i + 1 for i, b in enumerate(beats) if not b.get("ok") and b.get("in", True)]
    if lost:
        bad.append("正文逐字趟第 %s 拍该动的没在 %s 毫秒内画上" % (shown(lost), MAX_BODY_WAIT_MS))
    noin = [i + 1 for i, b in enumerate(beats) if not b.get("in", True)]
    if noin:
        bad.append("正文逐字趟第 %s 拍的帧没在 %s 毫秒内进仓库" % (shown(noin), MAX_BODY_WAIT_MS))
    redo = [i + 1 for i, b in enumerate(beats) if b.get("ok") and b.get("change") is False and b.get("moved")]
    if redo:
        bad.append("正文逐字趟第 %s 拍画面没变却重画了这一行" % shown(redo))
    # 序号说变少的那一拍（相邻两拍里的后一拍）
    less = [(i + 2, a.get("chars"), b.get("chars")) for i, (a, b) in enumerate(zip(beats, beats[1:])) if b.get("chars", 0) < a.get("chars", 0)]
    if less:
        bad.append("正文逐字趟第 %s 拍画面上的字少了：%s" % (shown([x[0] for x in less]), less[0][1:]))
    off = [(i + 1, b.get("gap")) for i, b in enumerate(beats) if b.get("ok") and b.get("gap", -1) > AT_BOTTOM]
    if off:
        bad.append("正文逐字趟第 %s 拍到达的那一帧没贴着底（离底 %s 像素）" % (shown([x[0] for x in off]), shown([x[1] for x in off])))
    wide = [(i + 1, b.get("rows"), b.get("others")) for i, b in enumerate(beats)
            if b.get("ok") and b.get("change") is not False and b.get("rows") != [row]]
    if wide:
        bad.append("正文逐字趟第 %s 拍动的不止这一行：%s、%s" % (shown([x[0] for x in wide]), wide[0][1], wide[0][2]))
    lives = [i + 1 for i, b in enumerate(beats) if b.get("ok") and b.get("parts") and beats[0].get("parts")
             and b["parts"][-1] != beats[0]["parts"][-1]]
    if lives:
        bad.append("正文逐字趟第 %s 拍还在长的那一个容器被换掉了" % shown(lives))
    kept = [(i + 2, a.get("parts"), b.get("parts")) for i, (a, b) in enumerate(zip(beats, beats[1:]))
            if b.get("ok") and not set((a.get("parts") or [])[:-1]) <= set((b.get("parts") or [])[:-1])]
    if kept:
        bad.append("正文逐字趟第 %s 拍稳定下来的容器被换掉了：%s → %s" % (kept[0][0], kept[0][1], kept[0][2]))
    still = [(i + 1, b.get("still")) for i, b in enumerate(beats) if b.get("ok") and b.get("still")]
    if still:
        bad.append("正文逐字趟第 %s 拍动了已经稳定的块（%s 处）" % (shown([x[0] for x in still]), still[0][1]))
    bare = [i + 1 for i, b in enumerate(beats) if b.get("ok") and b.get("shell") is False]
    if bare:
        bad.append("正文逐字趟第 %s 拍还在长的代码块没带壳" % shown(bare))
    if sum(1 for b in beats if b.get("shell") is not None) < 5:
        bad.append("正文逐字趟里代码块在长的拍只有 %s 拍，不到 5 拍——「带着壳在长」量不到"
                   % sum(1 for b in beats if b.get("shell") is not None))
    last = (beats[-1].get("parts") or []) if beats else []
    if len(last) - 1 < MIN_BODY_STABLE:
        bad.append("正文逐字趟只稳定下来 %s 块，不到 %s 块——「稳定的不重画」量不到" % (max(len(last) - 1, 0), MIN_BODY_STABLE))
    slow = [b.get("frame") or 0 for b in beats]
    if slow and max(slow) > MAX_BEAT_MS:
        bad.append("正文逐字趟一拍从帧进仓库到下一帧开头最慢 %s 毫秒，超过 %s 毫秒" % (max(slow), MAX_BEAT_MS))
    fr = m.get("frames") or {}
    if (fr.get("max") or 0) > MAX_FRAME_GAP_MS:
        bad.append("正文逐字趟两帧之间最长隔了 %s 毫秒" % fr.get("max"))
    done = m.get("done") or {}
    if done.get("md") != 1 or done.get("stream"):
        bad.append("正文定稿之后整段的容器 %s 个、按块分的容器 %s 个，该是 1 个、0 个" % (done.get("md"), done.get("stream")))
    if not isinstance(done.get("gap"), (int, float)) or done["gap"] > AT_BOTTOM:
        bad.append("正文定稿之后离底 %s 像素：定稿那一拍要跟着贴底" % done.get("gap"))
    before = (beats[-1].get("h") if beats else None) or 0
    if done.get("h") is None or abs(done.get("h", 0) - before) > MAX_BODY_JUMP_PX:
        bad.append("正文定稿前后这一块的高度从 %s 变成 %s 像素：定稿不该跳" % (before, done.get("h")))
    # 逐块比：定稿前后块一样多、一样排，每一块都在原来的位置上、一样高
    blocks = m.get("blocks") or {}
    was, now = blocks.get("before") or [], blocks.get("after") or []
    if len(was) != len(now) or [x[0] for x in was] != [x[0] for x in now]:
        bad.append("正文定稿前后的块对不上：定稿前 %s 块、定稿后 %s 块" % (len(was), len(now)))
    else:
        off = [(i + 1, a[1], a[2], b[1], b[2]) for i, (a, b) in enumerate(zip(was, now))
               if abs(a[1] - b[1]) > MAX_BODY_JUMP_PX or a[2] != b[2]]
        if off:
            bad.append("正文定稿前后第 %s 块不在原来的位置上（离这一块的头 %s 像素、高 %s → %s、%s）" % off[0])
    after = m.get("after") or {}
    if after.get("busy") is not False or after.get("live"):
        bad.append("正文逐字趟的回合收尾之后会话还是%s的、运行指示%s"
                   % ("忙" if after.get("busy") else "闲", "没收走" if after.get("live") else "收走了"))
    return bad


def _streamOwns(w, mine, key="streamN"):
    """这条订阅流的连接能不能把待推的增量帧拿走：只有最新的那一条连接能（mine 是它自己的号；不是这一路的连接是 0）。"""
    return bool(mine) and mine == w.get(key)


def _sse(event, obj):
    return ("event:%s\ndata: %s\n\n" % (event, json.dumps(obj, ensure_ascii=False))).encode("utf-8")


def _handler(port, root, w, stop, fault, older_ms=0):
    """静态服务：沿用冷启动探针的那个（其余接口一律回 {"ok": false}），加订阅流、补页、注册表三条，与只给实时趟用的两个开关。
    older_ms：补页每个请求先等这么久（模拟慢后端）。"""
    Base = boot_probe._make_handler(port, root=root)

    class H(Base):
        def do_GET(self):
            path, _, qs = self.path.partition("?")
            if path == "/api/harness/v4/stream":
                return self._stream()
            if path == "/api/harness/v4/older":
                return self._older(qs)
            if path == "/api/harness/agents":
                return self._reg()
            if path == "/__probe/push":
                return self._probe(qs, "push")
            if path == "/__probe/reg":
                return self._probe(qs, "reg")
            return super().do_GET()

        def _stream(self):
            # 带子代理 topic 的订阅流回子代理形态的那一份；首屏帧给空的那个变异只作用在主窗上
            topic = dict(urllib.parse.parse_qsl(self.path.partition("?")[2])).get("topic", "")
            # 每条主窗连接一个递增的号：待推的帧只推给最新的那一条。上一趟页面留下的连接线程还活着的时候
            # （它要往断掉的连接上写失败才退出），两条线程抢同一个队列，帧被旧的拿走就丢了
            mine = 0
            sub = topic.startswith("sub:")
            if sub:
                # 子窗格的连接也编号：待推的帧同样只给最新的那一条（流被停掉再起、关掉再开，都是新连接）
                w["subN"] = mine = w.get("subN", 0) + 1
                snap = w["subPane"]["snap"]
            else:
                w["streamN"] = mine = w.get("streamN", 0) + 1
                snap = dict(w["head"], rows=[], older=False) if "first" in fault else w["head"]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                self.wfile.write(_sse("ack", {"mode": "snapshot", "epoch": w["epoch"], "seq": snap["seq"],
                                              "inc": SID}))
                self.wfile.write(_sse("frame", {"kind": "snapshot", "fromSeq": 0, "toSeq": snap["seq"],
                                                "snapshot": snap}))
                # 心跳照旧每 KA_SECONDS 一次；实时趟的增量帧排在队列里，只往最新的那条主窗连接上推
                beat = time.time()
                while not stop.wait(0.05):
                    if sub:
                        if w.get("subLive") and _streamOwns(w, mine, "subN"):
                            self.wfile.write(_sse("frame", json.loads(w["subLive"].pop(0))))
                    elif w["live"] and _streamOwns(w, mine, "streamN"):
                        self.wfile.write(_sse("frame", json.loads(w["live"].pop(0))))
                    if time.time() - beat >= KA_SECONDS:
                        beat = time.time()
                        self.wfile.write(b"event:ka\ndata: {}\n\n")
            except Exception:
                return                     # 页面关了、连接断了：这一条流到此为止

        def _older(self, qs):
            if older_ms:
                time.sleep(older_ms / 1000.0)
            if "older" in fault:
                return self._json(b'{"ok": false, "err": "big_probe: injected"}')
            q = dict(urllib.parse.parse_qsl(qs))
            try:
                before, limit = int(q.get("before") or 0), int(q.get("limit") or 0)
            except ValueError:
                before, limit = 0, 0
            if before <= 0:
                return self._json(b'{"ok": false, "err": "before invalid"}')
            return self._json(json.dumps(_page(w, before, limit), ensure_ascii=False).encode("utf-8"))

        def _reg(self):
            # 注册表按应答队列回；队列空了回失败（与其余接口一个口径）
            return self._json(w["regq"].pop(0) if w["regq"] else b'{"ok": false}')

        def _probe(self, qs, kind):
            # 实时趟的两个开关。push：剧本的第 i 步在这一刻求值、编上序号（区间接页面手里的游标）排进订阅流的队列；
            # reg：放一份注册表应答
            q = dict(urllib.parse.parse_qsl(qs))
            i = int(q.get("i") or 0)
            if kind == "push" and q.get("to") == "sub":
                # 往子窗格的流里追加一行正文（照子投影的形态：回合号都是同一个、没有回合头）
                snap = w["subPane"]["snap"]
                seq = w.setdefault("subSeq", snap["seq"]) + 1
                row = {"rowId": int(max(r["rowId"] for r in snap["rows"])) + 1, "turnId": "s", "kind": "assistant_text",
                       "text": SUB_PUSH_TEXT, "at": int(time.time() * 1000), "atSeq": seq}
                w.setdefault("subLive", []).append(json.dumps(
                    {"kind": "deltas", "fromSeq": seq - 1, "toSeq": seq, "deltas": [{"op": "row.appended", "row": row}]},
                    ensure_ascii=False))
                w["subSeq"] = seq
            elif kind == "push":
                seq, deltas = w["liveSeq"] + 1, w["script"][i]()
                for d in deltas:
                    if "row" in d:
                        d["row"]["atSeq"] = seq
                w["live"].append(json.dumps({"kind": "deltas", "fromSeq": w["liveSeq"], "toSeq": seq, "deltas": deltas},
                                            ensure_ascii=False))
                w["liveSeq"] = seq
            else:
                w["regq"].append(_reg_answer(int(time.time() * 1000)).encode("utf-8"))
            return self._json(b'{"ok": true}')

    return H


class _Server(boot_probe._Server):
    """静态服务。页面被收掉时在途的请求（图标之类）写不出去，会报对端关了连接——那不是这里的问题，不打印：
    打出来的是一整屏堆栈，会把真正的失败信息刷掉。别的异常照旧打印。"""

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        socketserver.ThreadingTCPServer.handle_error(self, request, client_address)


class _Session(object):
    """与 headless 页的调试会话：发一条、等它的应答，等的时候收到的事件都留着。"""

    def __init__(self, ws):
        self.ws, self.mid, self.events = ws, 0, []

    def send(self, method, params=None, timeout=30):
        self.mid += 1
        self.ws.send(json.dumps({"id": self.mid, "method": method, "params": params or {}}))
        end = time.time() + timeout
        self.ws.settimeout(0.4)
        while time.time() < end:
            try:
                msg = json.loads(self.ws.recv())
            except Exception as e:
                if type(e).__name__ != "WebSocketTimeoutException":
                    raise
                continue
            if msg.get("id") == self.mid:
                bad = boot_probe.reply_error(msg, method)
                if bad:
                    raise RuntimeError(bad)
                return msg.get("result") or {}
            if "method" in msg:
                self.events.append(msg)
        raise TimeoutError(method)


def _connect(cdp_port):
    """找到 headless 页的调试地址并连上；连不上返回 None。"""
    import websocket
    for _ in range(100):
        try:
            lst = json.load(urllib.request.urlopen("http://127.0.0.1:%d/json/list" % cdp_port, timeout=1))
            pages = [t for t in lst if t.get("type") == "page"]
            if pages:
                return websocket.create_connection(pages[0]["webSocketDebuggerUrl"], timeout=5)
        except Exception:
            pass
        time.sleep(0.2)
    return None


def _wait(s, expr, seconds, note=None):
    """轮询到页面上的表达式为真。给了 note（一个字典）就往里记最后一次求值的回包或抛的错误——
    没等到的时候靠它说得出卡在哪：是页面没立起标志，还是调试口那头回了错。"""
    end = time.time() + seconds
    while time.time() < end:
        try:
            r = s.send("Runtime.evaluate", {"expression": expr, "returnByValue": True}, timeout=5)
            if note is not None:
                note["last"] = "调试口回包 " + json.dumps(r, ensure_ascii=False)[:300]
            if (r.get("result") or {}).get("value") is True:
                return True
        except Exception as e:
            if note is not None:
                note["last"] = "求值没成：%s %s" % (type(e).__name__, str(e)[:300])
        time.sleep(0.4)
    return False


def _not_ready(note):
    """「页面没就绪」后面跟着的那一句：最后一次求值那头是什么情况。"""
    return "页面没就绪时最后一次求值那头：%s" % (note.get("last") or "一次都没求值")


def _race_problems(race):
    """滚到底之后那一步确定性实验：同一个帧回调里「视口上方挂着的那一行长高」+「脚本把滚动位置往下挪」，下一帧滚动位置
    该是 原位置 + 挪的量 + 长高的量。少掉挪的量，是虚拟列表按过期的滚动位置补的——脚本刚滚的量被盖掉了。"""
    runs = (race or {}).get("runs") or []
    if not runs:
        return ["「上方一行长高时脚本滚动」这一步没跑"]
    done = [one for one in runs if not one.get("skipped")]
    bad = []
    for one in done:
        want = one.get("before") + RACE_SHIFT + RACE_GROW
        if one.get("after") != want:
            bad.append("上方一行长高 %s 像素、脚本把滚动位置挪 %s 像素之后，滚动位置从 %s 落到 %s（该是 %s）："
                       "脚本刚滚的量被盖掉了" % (one.get("grew"), RACE_SHIFT, one.get("before"), one.get("after"), want))
        elif one.get("grew") != RACE_GROW:
            bad.append("「上方一行长高时脚本滚动」没做成：那一行只长高了 %s 像素（该是 %s）" % (one.get("grew"), RACE_GROW))
    if len(done) < 2:
        bad.append("「上方一行长高时脚本滚动」只有 %s 个位置上方挂着行，实验没做成" % len(done))
    return bad


def _rail_problems(sh, m):
    """导轨那几条判据，返回问题清单：
      首屏这一拍——导轨出来了、刻度照快照带的清单画齐、而手里只有尾部一窗（刻度不靠手里有多少行）；
      取到头之后——每一枚点过去落在它自己的回合上；
      只有一窗的那一趟——点窗口之外的三枚（离窗口最近的、居中的、清单里第一问）：落点对、那个回合取到了手里、
      为它直达取的那一页从它第一行起（没多取）、取到哪儿与前头还有没有页对得上；等那一页的时间有上限、
      到了手里之后的校准另有上限。三枚各自记在 near / mid / first 里。"""
    bad = []
    rf, rl, fx = m.get("rail_first") or {}, m.get("rail") or {}, m.get("rail_far")
    if not rf.get("shown"):
        bad.append("首屏这一拍导轨没出来（刻度 %s 枚，快照带的清单 %s 项）" % (rf.get("ticks"), rf.get("list")))
    elif rf.get("ticks") != rf.get("list") or rf.get("ticks", 0) < 2:
        bad.append("首屏导轨画了 %s 枚刻度，快照带的清单是 %s 项：刻度该照清单画齐" % (rf.get("ticks"), rf.get("list")))
    elif rf.get("proj", 0) >= sh["rows"]:
        bad.append("首屏这一拍手里已经有 %s 行（全量 %s 行）：不是只有尾部一窗，这一条没验到" % (rf.get("proj"), sh["rows"]))
    if not rl.get("shown"):
        bad.append("导轨没出来")
    elif rl.get("bad"):
        b = rl["bad"]
        bad.append("导轨 %s 枚里有 %s 枚点过去落点不对：第 %s 枚落在 %s（偏差 %s 像素、视口顶 %s），该是那一枚自己的回合"
                   % (rl.get("ticks"), len(b), b[0].get("k"), b[0].get("turn"), b[0].get("off"), b[0].get("top")))
    if not fx:
        return bad + ["导轨点了窗口之外的那一枚这一趟没跑"]
    if fx.get("mismatch"):
        bad.append("导轨上的刻度与快照带的清单对不上号")
    if fx.get("k", -1) < 0:
        return bad + ["没有窗口之外的刻度可点：点了窗口之外的那一枚没验到"]
    # 三枚共用一套：落点对、那个回合取到了手里、为它直达取的那一页从它第一行起（没多取）、
    # 取到哪儿与前头还有没有页对得上、耗时有上限
    picks = (("点了窗口之外的第 %s 枚" % fx.get("k"), fx.get("near")),
             ("点了居中的第 %s 枚" % (fx.get("mid") or {}).get("k"), fx.get("mid")),
             ("点了清单里第一问那一枚", fx.get("first")))
    for name, one in picks:
        if not one:
            bad.append("%s没点" % name)
            continue
        if one.get("lands") is None:
            bad.append("%s：没记下取页落地后的首行" % name)
            continue
        if not one.get("ok"):
            bad.append("%s落点不对：视口顶是 %s、偏差 %s 像素" % (name, one.get("turn"), one.get("off")))
        if one.get("after", 0) > one.get("f", 0):
            bad.append("%s，那个回合没取到手里：投影第一行是 %s，它的第一行是第 %s 行" % (name, one.get("after"), one.get("f")))
        # 点它那一刻那个回合还不在手里：为它直达取的那一页从它的第一行起（页是从目标行往前数的 200 行，不多取）；
        # 目标行之前不足一页时从投影第一行起
        pages = 0
        if one["before"] > one.get("f", 0):
            pages = 1
            want = max(sh["first"], one["f"])
            if one.get("reach") != want:
                bad.append("%s：为它直达取的那一页取到第 %s 行，该从第 %s 行起（没多取）" % (name, one.get("reach"), want))
        # 等那一页有上限（直达只取一页）；到了手里之后的校准另有上限（慢后端上等页的时间不该算进校准的账）
        top = MAX_PAGE_MS
        if one.get("wait") is not None and one["wait"] > top:
            bad.append("%s等历史用了 %s 毫秒，超过上限 %s 毫秒（%s 页）" % (name, one.get("wait"), top, pages))
        if one.get("cal") is not None and one["cal"] > MAX_JUMP_MS:
            bad.append("%s校准用了 %s 毫秒，超过上限 %s 毫秒" % (name, one.get("cal"), MAX_JUMP_MS))
        if one.get("after") is not None and (one.get("after") == sh["first"]) != (not one.get("older_after")):
            bad.append("%s之后投影第一行是 %s、前头%s，两头对不上" % (name, one.get("after"), "还有页" if one.get("older_after") else "没有页了"))
    bad += _rail_self_problems(m.get("rail_scroll"), m.get("rail") or {})
    return bad


def _rail_self_problems(rs, rl):
    """导轨自己那一段的判据（rs 是 railSelf 报回来的对象；rl 是逐枚点那一段，取刻度的枚数），返回问题清单：
    没有翻页钮；刻度区的滚动条不露（原生条与全站渐隐条都不许有）；刻度大小统一（不带档位类名、一样宽一样高、没有
    排密的类名）；高亮那一枚在轨的可见范围里；刻度装不下时在轨上滚的每一下都停在自己滚到的地方、两头渐隐的类名
    跟着滚动位置走。"""
    if not rs:
        return ["导轨自己那一段没跑（没量到刻度区）"]
    bad = []
    if rs.get("pg"):
        bad.append("导轨上还有 %s 个翻页钮" % rs["pg"])
    if rs.get("bar") not in (None, "none"):
        bad.append("导轨刻度区的滚动条露着（scrollbar-width 是 %s）" % rs.get("bar"))
    if rs.get("fade") or rs.get("fade_host"):
        bad.append("导轨刻度区挂上了全站的渐隐滚动条（导轨上不该有滚动条：条 %s 条、宿主标记 %s）" % (rs.get("fade"), rs.get("fade_host")))
    if rs.get("graded"):
        bad.append("导轨刻度带了档位类名（%s 枚 d0/d1/d2）：刻度大小要统一" % rs.get("graded"))
    if rs.get("dense"):
        bad.append("导轨外壳带「排密」的类名：刻度大小要统一，不排密")
    if rs.get("sizes_ok") is not True:
        bad.append("刻度画出来的大小不统一：普通刻度 %s、高亮 %s（普通该是 [9,2]，高亮略宽不超过 15）" % (rs.get("sizes"), rs.get("act_size")))
    if rs.get("act_in0") is False:
        bad.append("高亮的那一枚不在轨的可见范围里")
    steps = rs.get("steps") or []
    if (rs.get("over") or 0) > 4 and not steps:
        bad.append("轨里的刻度装不下（多出 %s 像素），在轨上滚动这一段没验到" % rs["over"])
    for st in steps:
        if abs(st.get("got", -1) - st.get("want", -2)) > 1:
            bad.append("在轨上滚到 %s，停在了 %s：轨的滚动位置被改回去了（轨翻不动）" % (st.get("want"), st.get("got")))
            break
        if [st.get("up"), st.get("dn")] != [st.get("up_want"), st.get("dn_want")]:
            bad.append("轨滚到 %s：两头渐隐的类名是 %s / %s，该是 %s / %s"
                       % (st.get("want"), st.get("up"), st.get("dn"), st.get("up_want"), st.get("dn_want")))
            break
    return bad


def _sub_problems(sh, m):
    """子窗格那一趟的判据（m 是那一趟报回来的对象；sh["subPane"] 是该对的数），返回问题清单：
      打开到画出来有上限；头上写的是这个子代理（类型、短题）、做完了的状态词、实跑的模型；
      最后一轮在手里（全部的轮一次到手）；屏外的行不挂在窗格上；滚到顶是最早那一轮；结论画在最后一轮的最后；
      滚回底贴着底；滚完之后时间线还在；打开与滚动期间的长任务有上限；
      激活一次这个 tab 之后再推来的一行出现在窗格里（窗格的流没有被激活 tab 停掉）。"""
    if not m:
        return ["子窗格这一趟没跑"]
    want, bad = sh["subPane"], []
    if m.get("noPane"):
        return bad + ["子窗格没开出来（%s）" % (m.get("why") or "没报错")]
    if not m.get("timeline"):
        return bad + ["子窗格里时间线没画出来（等了 %s 毫秒，窗格里是「%s」）" % (m.get("open_ms"), m.get("inside"))]
    h = m.get("head") or {}
    if h.get("type") != SUB_LABEL:
        bad.append("窗格头上写的类型是「%s」，该是「%s」（%s 的中文名）" % (h.get("type"), SUB_LABEL, SUB_TYPE))
    if h.get("desc") != SUB_DESC:
        bad.append("窗格头上的短题是「%s」，该是「%s」" % (h.get("desc"), SUB_DESC))
    if not str(h.get("state") or "").startswith("已完成"):
        bad.append("窗格头上写的是「%s」：这份子代理是做完了的，该写「已完成」" % h.get("state"))
    if not h.get("model"):
        bad.append("窗格头上没写实跑的模型")
    f = m.get("first") or {}
    if f.get("to") != "s%d" % want["turns"]:
        bad.append("子窗格里最后一轮是 %s，这份有 %s 轮" % (f.get("to"), want["turns"]))
    if not m.get("stick"):
        bad.append("子窗格打开之后没贴着底")
    if m.get("rows_max", 0) * 2 >= want["rows"]:
        bad.append("挂着的行到过 %s 行，全量才 %s 行：屏外的也挂在窗格上" % (m.get("rows_max"), want["rows"]))
    t = m.get("top") or {}
    if not t.get("reached") or t.get("turn") != "s1":
        bad.append("子窗格滚到顶%s，视口顶是 %s：该是最早那一轮 s1"
                   % ("" if t.get("reached") else "没滚到", t.get("turn")))
    if m.get("last_text") != want["final_row"]:
        bad.append("子窗格最后一轮的最后一条正文是第 %s 行，结论该画在第 %s 行" % (m.get("last_text"), want["final_row"]))
    if not m.get("alive"):
        bad.append("子窗格滚完之后时间线不在了")
    if not m.get("stuckBottom"):
        bad.append("子窗格滚回底没贴着底")
    if m.get("open_ms", 0) > MAX_SUB_MS:
        bad.append("子窗格打开到画出来用了 %s 毫秒，超过上限 %s 毫秒" % (m.get("open_ms"), MAX_SUB_MS))
    task = (m.get("scroll") or {}).get("longest_task_ms")
    if task is not None and task > MAX_TASK_MS:
        bad.append("子窗格滚动期间最长的长任务用了 %s 毫秒，超过上限 %s 毫秒" % (task, MAX_TASK_MS))
    act = m.get("activate") or {}
    if not act.get("tab"):
        bad.append("tab 条上没有这个子代理的那一格，激活 tab 那一步没做成")
    elif not act.get("got"):
        bad.append("激活 tab（切回它自己）之后窗格里再也没来新行：这个窗格的流被停了（等了 %s 毫秒）" % act.get("ms"))
    return bad


def _tab_problems(t):
    """切标签页那一趟：切回之后会话流还在、末尾的内容没变；贴着底的切回来还贴着底、翻在历史中间的不被拽到底（见
    _tab_bottom_problems）；滚到顶挂着的换成别的回合、滚回底贴着底。"""
    if not isinstance(t, dict):
        return ["切标签页那一趟没有报回结果"]
    if t.get("skip"):
        return []
    bad = []
    b, a = t.get("before") or {}, t.get("after") or {}
    if not b.get("root") or not b.get("rows"):
        bad.append("切走之前会话流就不在页面上（挂着的行 %s）" % b.get("rows"))
    elif not a.get("root") or not a.get("rows"):
        bad.append("切回标签页之后会话流没了（挂着的行 %s）" % a.get("rows"))
    else:
        if a.get("last") != b.get("last"):
            bad.append("切回之后末尾的内容变了：%r → %r" % (b.get("last"), a.get("last")))
        if not (t.get("away") or {}).get("hidden"):
            bad.append("切走之后会话面板没被藏起来：切标签页这一步没做成")
        bad += _tab_bottom_problems(t, b, a)
        top, bottom = t.get("top") or {}, t.get("bottom") or {}
        if not top.get("first") or top.get("first") == a.get("first"):
            bad.append("切回之后滚到顶，最上面挂着的还是切回时那一轮（%s）：列表不响应滚动" % top.get("first"))
        if not bottom.get("first") or bottom.get("first") == top.get("first"):
            bad.append("滚回底之后最上面挂着的还是顶部那一轮（%s）" % bottom.get("first"))
        if bottom.get("gap", 999) > AT_BOTTOM:
            bad.append("滚回底之后离底 %s 像素" % bottom.get("gap"))
    return bad


def _tab_bottom_problems(t, b, a):
    """切标签页那一趟的滚动位置：贴着底切走的切回来还贴着底（内容没变的一组，以及藏着的时候最后一轮长高的一组）；
    翻在历史中间切走的切回来还在原处、视口顶还是那个回合、列表总高不变、不被拽到底。
    b / a 是贴着底那一趟切走之前、切回之后的样子。两个前提（起步贴着底、中间那一趟真翻起来了）不成立时报「判不了」。"""
    bad = []
    if b.get("gap", 999) > AT_BOTTOM:
        bad.append("切走之前会话流就不贴底（离底 %s 像素）：贴底这一条判不了" % b.get("gap"))
    elif a.get("gap", 999) > AT_BOTTOM:
        bad.append("贴着底切走再切回，离底 %s 像素：没有贴回去" % a.get("gap"))
    # 藏着的时候最后一轮长高：这一组要有人把它贴回去（内容没变的那一组滚动位置是浏览器自己留着的，量不出这件事）
    g = t.get("grow") or {}
    if not g:
        bad.append("贴着底切走、藏着的时候最后一轮长高的那一趟没有报回结果")
    elif not g.get("grown"):
        bad.append("藏着的时候最后一轮没长成（切回前 %s、长高后 %s）：贴回底这一条判不了" % (a.get("sh"), g.get("sh")))
    elif g.get("gap", 999) > AT_BOTTOM:
        bad.append("贴着底切走、藏着的时候最后一轮长高，切回之后离底 %s 像素：没有贴回去" % g.get("gap"))
    mb, ma = t.get("midBefore") or {}, t.get("midAfter") or {}
    if not mb or not ma:
        bad.append("翻在历史中间切走切回的那一趟没有报回结果")
        return bad
    if not (t.get("midAway") or {}).get("hidden"):
        bad.append("翻在历史中间那一趟切走之后会话面板没被藏起来：切标签页这一步没做成")
    if not mb.get("top") or mb.get("gap", 999) <= AT_BOTTOM:
        bad.append("翻到历史中间这一步没翻起来（离底 %s 像素）：不被拽底这一条判不了" % mb.get("gap"))
        return bad
    if ma.get("gap", 999) <= AT_BOTTOM:
        bad.append("翻在历史中间切走再切回，被拽到了底（切走时离底 %s 像素）" % mb.get("gap"))
    if abs((ma.get("top") or 0) - mb.get("top")) > MAX_TAB_DRIFT_PX:
        bad.append("翻在历史中间切走再切回，滚动位置从 %s 挪到了 %s" % (mb.get("top"), ma.get("top")))
    # 滚动位置没挪还不够：藏起来的时候列表要是把挂着的行量成了零高度记下，总高当场塌掉、视口顶换成别的回合
    if ma.get("first") != mb.get("first"):
        bad.append("翻在历史中间切走再切回，滚动位置没挪、视口顶却从 %s 换成了 %s（列表总高切走时 %s、切回后 %s）"
                   % (mb.get("first"), ma.get("first"), mb.get("sh"), ma.get("sh")))
    elif abs((ma.get("sh") or 0) - (mb.get("sh") or 0)) > MAX_TAB_DRIFT_PX:
        bad.append("翻在历史中间切走再切回，列表总高从 %s 变成了 %s" % (mb.get("sh"), ma.get("sh")))
    return bad


def _header_problems(h):
    """顶栏：标题、项目目录、状态词三样都画出来，排在同一行里，这一行没被撑高。探针的页面没有会话列表，标题走兜底的
    「会话」；没有起过会话进程，目录与状态词都空着。"""
    if not isinstance(h, dict):
        return ["顶栏没有报回结果"]
    bad = []
    for name, key in (("标题", "title"), ("项目目录", "cwd"), ("状态词", "state")):
        if not h.get(key):
            bad.append("顶栏的%s没画出来" % name)
    if bad:
        return bad
    if h["title"]["text"] != "会话":
        bad.append("顶栏的标题是 %r：探针页面没有会话列表，应该是「会话」" % h["title"]["text"])
    if h["cwd"]["text"] or h["state"]["text"]:
        bad.append("顶栏的目录 %r、状态词 %r：探针页面没有会话，都该是空的" % (h["cwd"]["text"], h["state"]["text"]))
    mids = [h[k]["cy"] for k in ("title", "cwd", "state")]
    if max(mids) - min(mids) > 6:
        bad.append("顶栏的标题、目录、状态词没排在同一行里（各自的竖直中心在 %s 像素）" % mids)
    if h.get("h", 0) > MAX_HEADER_PX:
        bad.append("顶栏这一行有 %s 像素高，被撑高了（上限 %s）" % (h.get("h"), MAX_HEADER_PX))
    return bad


def _ring_problems(r):
    """输入卡底部一行的上下文圆环：画出来、里面有底轨。探针的页面给不出会话的窗口（/ctx 不应答），所以没有百分比、
    不到预警线。"""
    if not isinstance(r, dict):
        return ["上下文圆环没有报回结果"]
    bad = []
    if not r.get("there"):
        bad.append("上下文圆环没画出来")
    elif not r.get("track"):
        bad.append("上下文圆环画出来了，可里面没有底轨")
    if r.get("pct") is not None:
        bad.append("上下文圆环写了百分比 %r：探针的页面给不出窗口，不该有" % r.get("pct"))
    if r.get("warn"):
        bad.append("上下文圆环标成了预警：探针的页面没有用量")
    return bad


FOOT_ORDER = ["more", "att", "snip", "perm", "skill", "mcp", "flex", "cost", "think", "model", "send"]
# 宽屏时看得见的那几颗：要排在同一行里（⋯ 藏着、圆环在探针的页面上只有底轨，都不算）
FOOT_ROW = ("att", "snip", "perm", "skill", "mcp", "think", "model", "send")
MENU_ITEMS = ["att", "snip", "perm", "skill", "mcp", "think", "model"]
# 挤窄之后：哪颗钮看得见（None = 不要求）。宽屏与窄屏只差左边一排、思考与模型、⋯
MENU_WIDE = (("⋯", "more", False), ("附件", "att", True), ("思考", "think", True), ("模型", "model", True),
             ("上下文圆环", "ring", True), ("发送 / 停止", "send", True))
MENU_NARROW = (("⋯", "more", True), ("附件", "att", False), ("思考", "think", False), ("模型", "model", False),
               ("上下文圆环", "ring", True), ("发送 / 停止", "send", True))


def _foot_problems(f):
    """输入卡的底部一行（整行交给 React 画的）：⋯、附件、截图、权限、技能、MCP、空档、圆环、思考、模型、发送按这个顺序
    都是这一行的直接子元素；看得见的那几颗排在同一行里。起步时思考写「默认」、模型写「模型」（探针的页面没有模型表、
    没选模型）、权限只有图标（自动执行）、发送键提示「发送」（没有回合在跑）；⋯ 平时藏着；菜单没点不开；不是负责人
    会话就不画团队开关；卡片不窄。"""
    if not isinstance(f, dict):
        return ["输入卡的底部一行没有报回结果"]
    bad = []
    if f.get("order") != FOOT_ORDER:
        bad.append("底部一行从左到右是 %s：应该是 %s" % (f.get("order"), FOOT_ORDER))
    for name, key in (("⋯", "more"), ("附件", "att"), ("截图", "snip"), ("权限", "perm"), ("技能", "skill"),
                      ("MCP", "mcp"), ("上下文圆环", "cost"), ("思考", "think"), ("模型", "model"), ("发送 / 停止", "send")):
        if not f.get(key):
            bad.append("底部一行的%s没画出来" % name)
    if bad:
        return bad
    if f["think"]["text"] != "默认 ▾":
        bad.append("底部一行的思考 chip 写的是 %r：探针的页面没设思考档，应该是「默认 ▾」" % f["think"]["text"])
    if f["model"]["text"] != "模型 ▾":
        bad.append("底部一行的模型 chip 写的是 %r：探针的页面没有模型表、也没选模型，应该是「模型 ▾」"
                   % f["model"]["text"])
    if f["perm"]["text"]:
        bad.append("底部一行的权限 chip 上写了字 %r：自动执行时只有图标" % f["perm"]["text"])
    if f["send"].get("title") != "发送（Enter）":
        bad.append("底部一行的发送键提示是 %r：没有回合在跑，应该是「发送（Enter）」" % f["send"].get("title"))
    mids = [f[k]["cy"] for k in FOOT_ROW]
    if max(mids) - min(mids) > 6:
        bad.append("底部一行的钮没排在同一行里（各自的竖直中心在 %s 像素）" % mids)
    if f["more"].get("w"):
        bad.append("宽屏下 ⋯ 该是藏着的，可它有 %s 像素宽" % f["more"]["w"])
    if f.get("menu"):
        bad.append("⋯ 菜单没点就开着")
    if f.get("team"):
        bad.append("团队开关画出来了：探针的页面没有团队")
    if f.get("narrow"):
        bad.append("输入卡被标成了窄屏：探针的窗口不窄")
    return bad


def _menu_look_problems(bad, name, got, narrow, cls, want):
    """⋯ 菜单那一趟里的一次「看一眼」：界面状态里的窄屏档、卡片上的类、各颗钮看得见看不见、菜单没开着。"""
    got = got or {}
    if got.get("narrow") != narrow:
        bad.append("%s：界面状态里的窄屏档是 %r，应该是 %r" % (name, got.get("narrow"), narrow))
    for c, there in cls:
        if (c in (got.get("cls") or "")) != there:
            bad.append("%s：输入卡%s %s 类" % (name, "该带却没带" if there else "不该带", c))
    for label, key, there in want:
        if got.get(key) is not there:
            bad.append("%s：%s%s" % (name, label, "该出来的时候没出来" if there else "该藏起来的时候还看得见"))
    if got.get("menu"):
        bad.append("%s：菜单开着" % name)


def _menu_problems(x):
    """⋯ 菜单那一趟（输入卡底部一行的窄屏收纳，整行交给 React 画的）：宽屏时 ⋯ 藏着、别的都看得见；把输入卡挤窄之后
    ⋯ 出来、左边一排和思考模型藏起来、圆环与发送还在；点 ⋯ 开出七项，带着权限 / 思考 / 模型当前的值；再点一下、点
    外面都收起；点「权限」那一项，弹层贴着 ⋯（浮在它上方、左缘对齐——拿藏起来的 chip 当锚点会飞到左上角）、菜单收起、
    点别处弹层关；窄屏下开着菜单又变宽，菜单自己收起；挤到 300 像素以内是另一档；复原之后回到宽屏的样子。"""
    if not isinstance(x, dict):
        return ["⋯ 菜单那一趟没有报回结果"]
    if x.get("skip"):
        return []
    bad = []
    _menu_look_problems(bad, "宽屏时", x.get("wide"), 0, (("hg-narrow", False),), MENU_WIDE)
    _menu_look_problems(bad, "挤窄之后", x.get("narrow"), 1, (("hg-narrow", True), ("hg-narrow-300", False)), MENU_NARROW)
    o = x.get("opened") or {}
    if not o.get("menu"):
        bad.append("点了 ⋯ 菜单没出来")
    else:
        if not o.get("open"):
            bad.append("菜单开着，⋯ 按钮没标成开着")
        if not (o.get("w", 0) > 0 and o.get("h", 0) > 0):
            bad.append("菜单在页面上，可尺寸是 %s×%s" % (o.get("w"), o.get("h")))
        if o.get("items") != MENU_ITEMS:
            bad.append("菜单里是 %s：应该是 %s" % (o.get("items"), MENU_ITEMS))
        for name, key, want in (("权限", "perm", "自动执行"), ("思考", "think", "默认"), ("模型", "model", "模型")):
            if o.get(key) != want:
                bad.append("菜单里%s写的是 %r：应该是 %r" % (name, o.get(key), want))
    for name, key in (("再点一下 ⋯", "closedByMore"), ("点了菜单外面", "closedByOutside")):
        if (x.get(key) or {}).get("menu"):
            bad.append("%s之后菜单还开着" % name)
    p = x.get("pop") or {}
    if not x.get("picked"):
        bad.append("菜单里没有「权限」这一项")
    elif not p.get("there"):
        bad.append("点了菜单里的「权限」，弹层没出来")
    else:
        if p.get("menu"):
            bad.append("点了菜单项之后菜单还开着")
        if p.get("left") is None or p.get("left", 0) <= 0 or p.get("top", 0) <= 0:
            bad.append("弹层落在 (%s, %s)：锚点该是 ⋯ 按钮" % (p.get("left"), p.get("top")))
        if p.get("left") != p.get("moreLeft"):
            bad.append("弹层左缘在 %s 像素、⋯ 按钮左缘在 %s 像素：没贴着它" % (p.get("left"), p.get("moreLeft")))
        gap = (p.get("moreTop") or 0) - (p.get("bottom") or 0)
        if not 0 < gap <= 14:
            bad.append("弹层底边离 ⋯ 按钮顶边 %s 像素：应该浮在它上方 6 像素左右" % gap)
    if x.get("popGone") is False:
        bad.append("点了弹层外面，弹层还开着")
    if not (x.get("reopened") or {}).get("menu"):
        bad.append("窄屏下再点 ⋯ 菜单没出来")
    w = x.get("widened") or {}
    if w.get("narrow") != 0:
        bad.append("输入卡变宽之后界面状态里的窄屏档还是 %r" % w.get("narrow"))
    if (x.get("closedByWiden") or {}).get("menu"):
        bad.append("菜单开着的时候输入卡变宽了，菜单没收起来（⋯ 已经藏了，它成了没锚的浮层）")
    t = x.get("tight") or {}
    if t.get("narrow") != 2 or "hg-narrow-300" not in (t.get("cls") or ""):
        bad.append("挤到 300 像素以内：界面状态里的窄屏档是 %r、卡片类是 %r" % (t.get("narrow"), t.get("cls")))
    if x.get("restored") != x.get("wide"):
        bad.append("宽度复原之后没回到宽屏的样子：%s → %s" % (x.get("wide"), x.get("restored")))
    return bad


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _press_off_bottom(part):
    gap = (part or {}).get("gap")
    return (not _num(gap)) or gap > AT_BOTTOM


def _press_place_problems(one, title, grows_above):
    """点开那一趟里的一项（点一颗按钮、再收起）的通用判据，返回问题清单：那一轮确实长高了（不然量不出按没按住）；点开、
    收起之后那颗按钮都留在原处。grows_above 为真是「有长出来的内容在按钮上方」那一种（「展开过程」）：滚动位置得跟着挪了
    同样的量，按钮才留在原处——比的是按钮上方长出来的量，不是整轮的增量（一轮里还有长在按钮下方的内容）。贴没贴底由
    _press_problems 按起步时的状态另判。"""
    bad = []
    if not (one or {}).get("found"):
        return ["视口里没找到可点的%s（这一项没测到）" % title]
    openedAt, sh = one.get("open") or {}, one.get("shut") or {}
    if not _num(openedAt.get("grew")) or openedAt["grew"] <= 0:
        bad.append("%s点开之后那一轮没长高（%s 像素）：没长高就量不出按没按住" % (title, openedAt.get("grew")))
    for part, word in ((openedAt, "点开"), (sh, "收起")):
        moved = part.get("moved")
        if not _num(moved) or abs(moved) > MAX_PRESS_MOVE_PX:
            bad.append("%s%s之后那颗按钮挪了 %s 像素：该留在原处" % (title, word, moved))
        if grows_above:
            d = (part.get("after") or {}).get("scrollTop", 0) - (part.get("before") or {}).get("scrollTop", 0)
            if not _num(d) or abs(d - (part.get("above") or 0)) > MAX_PRESS_GAP_PX:
                bad.append("%s%s之后滚动位置挪了 %s 像素：该是按钮上方长出来 / 收回去的 %s 像素"
                           % (title, word, d, part.get("above")))
    return bad


def _press_edit_problems(one, title, starts_bottom):
    """点开一颗编辑行、收起、再点开（三步）的判据，返回问题清单。贴着底起步的那一种（starts_bottom）：点开之后不跟着
    底部、离底是长出来的量，收起之后重新贴着底，再点开之后又不跟着——最后这一步是用户报的那一下（「任意编辑点击收起，
    再点击展开，直接跳底」）。不贴底起步的那一种：三步都不跟着底部，详情长在按钮下方，滚动位置不动。两种都要求那颗
    按钮三次都留在原处。"""
    if not (one or {}).get("found"):
        return ["视口里没找到可点的%s里的编辑行（这一项没测到）" % title]
    bad = []
    openedAt, sh, again = one.get("open") or {}, one.get("shut") or {}, one.get("again") or {}
    for part, word in ((openedAt, "点开"), (sh, "收起"), (again, "再点开")):
        moved = part.get("moved")
        if not _num(moved) or abs(moved) > MAX_PRESS_MOVE_PX:
            bad.append("%s：%s之后那颗按钮挪了 %s 像素：该留在原处" % (title, word, moved))
    for part, word in ((openedAt, "点开"), (again, "再点开")):
        if not _num(part.get("grew")) or part["grew"] <= 0:
            bad.append("%s：%s之后那一轮没长高（%s 像素）：没长高就量不出按没按住" % (title, word, part.get("grew")))
    if starts_bottom:
        for part, word in ((openedAt, "点开之后"), (again, "再点开之后")):
            if (part.get("after") or {}).get("stick") is not False:
                bad.append("%s：%s还贴着底跟着走（用户点开的是这一行，不是底部）" % (title, word))
            gap = (part.get("after") or {}).get("gap")
            if (not _num(gap)) or abs(gap - (part.get("grew") or 0)) > MAX_PRESS_GAP_PX:
                bad.append("%s：%s离底 %s 像素：该是长出来的 %s 像素" % (title, word, gap, part.get("grew")))
        if (sh.get("after") or {}).get("stick") is not True or _press_off_bottom(sh.get("after")):
            bad.append("%s：收起之后底部回到了视口里，却没重新贴着底" % title)
    else:
        for part, word in ((openedAt, "点开之后"), (sh, "收起之后"), (again, "再点开之后")):
            if (part.get("after") or {}).get("stick") is not False:
                bad.append("%s：%s还跟着底部（跳底了）" % (title, word))
            d = (part.get("after") or {}).get("scrollTop", 0) - (part.get("before") or {}).get("scrollTop", 0)
            if not _num(d) or abs(d) > MAX_PRESS_GAP_PX:
                bad.append("%s：%s滚动位置挪了 %s 像素：详情长在按钮下方，滚动位置不该动" % (title, word, d))
    return bad


def _press_problems(x):
    """点开那一趟的判据（x 是那一趟报回来的对象），返回问题清单：
      起步贴着底；
      贴着底点开过程区的头（回合整体的「已工作」或过程段）、点开思考行——那颗按钮留在原处；这一次变化不拽回底部
      （不再跟着，离底就是长出来的量）；
      收起——那颗按钮也留在原处，底部回到视口就重新跟着；
      点完马上往上翻——翻走的量还在，没被按回那颗按钮；
      不贴底点开「展开过程」（长出来的在按钮上方；它比下面的内容还高的时候，收起那一下滚动位置会被夹到底，也要按回去）、
      点开思考行——留在原处、前后都不跟着底部；
      点开一颗编辑行、收起、再点开（贴着底与不贴底各一组）——三次都留在原处；贴着底起步的那一组收起之后重新贴着底、
      再点开之后又不跟着（用户报「任意编辑点击收起，再点击展开，直接跳底」）；
      滚回底部——重新跟着。"""
    if not x:
        return ["点开这一趟没跑"]
    if x.get("noHost"):
        return ["点开这一趟：会话面板没建出来"]
    bad = []
    startAt = x.get("start") or {}
    if startAt.get("stick") is not True or _press_off_bottom(startAt):
        bad.append("点开这一趟起步时没贴着底（贴底标记 %s、离底 %s 像素）" % (startAt.get("stick"), startAt.get("gap")))
    if x.get("blank") is None:
        bad.append("贴底时没找到被续话隔开、没有头、收着的「已工作」段（收起不占行距这一项没测到）")
    elif abs(x["blank"]) > 0.01:
        bad.append("没有头、收着的那段「已工作」还占着 %s 像素的上外边距：收着的时候该是 0" % x["blank"])
    for key, title in (("seg", "贴着底点开过程区的头"), ("think", "贴着底点开思考行")):
        bad += _press_place_problems(x.get(key), title, False)
        one = x.get(key) or {}
        if not one.get("found"):
            continue
        openedAt, sh = one["open"], one["shut"]
        if (openedAt.get("after") or {}).get("stick") is not False:
            bad.append("%s点开之后还跟着底部（用户点开的是这一块，不是底部）" % title)
        gap = (openedAt.get("after") or {}).get("gap")
        if (not _num(gap)) or abs(gap - (openedAt.get("grew") or 0)) > MAX_PRESS_GAP_PX:
            bad.append("%s点开之后离底 %s 像素：该是长出来的 %s 像素" % (title, gap, openedAt.get("grew")))
        if (sh.get("after") or {}).get("stick") is not True or _press_off_bottom(sh.get("after")):
            bad.append("%s、再收起之后底部回到了视口里，却没重新跟着" % title)
    for key, title, above in (("col", "不贴底点开「展开过程」", True), ("think2", "不贴底点开思考行", False)):
        bad += _press_place_problems(x.get(key), title, above)
        for part, word in (((x.get(key) or {}).get("open"), "点开之后"), ((x.get(key) or {}).get("shut"), "收起之后")):
            if part is not None and (part.get("after") or {}).get("stick") is not False:
                bad.append("%s%s还跟着底部" % (title, word))
    bad += _press_edit_problems(x.get("editB"), "贴着底点开编辑行、收起、再点开", True)
    bad += _press_edit_problems(x.get("editA"), "不贴底点开编辑行、收起、再点开", False)
    if (x.get("away") or {}).get("stick") is not False:
        bad.append("往上翻了一屏之后还跟着底部")
    sc = x.get("scrolled") or {}
    if not sc.get("found"):
        bad.append("视口里没找到可点的过程区的头（点完马上往上翻那一步没测到）")
    elif not _num(sc.get("by")) or abs(sc["by"] + PRESS_SCROLL_PX) > MAX_PRESS_GAP_PX:
        bad.append("点完马上往上翻：位置只变了 %s 像素（该往上 %s 像素，不许被按回那颗按钮）" % (sc.get("by"), PRESS_SCROLL_PX))
    elif sc.get("stick") is not False:
        bad.append("点完马上往上翻之后还跟着底部")
    rolledBack = x.get("rolled") or {}
    if rolledBack.get("stick") is not True or _press_off_bottom(rolledBack):
        bad.append("点开这一趟滚回底部之后没重新跟着（贴底标记 %s、离底 %s 像素）" % (rolledBack.get("stick"), rolledBack.get("gap")))
    return bad


def _upper_problems(u):
    """输入卡的上部（交给 React 画的三块）：头里项目 chip 画出来、写着「选择项目 ▾」（探针的页面没选过目录）；不是成员
    会话，成员说明不画；没有附件、没有引用，那两条不画。"""
    if not isinstance(u, dict):
        return ["输入卡的上部没有报回结果"]
    bad = []
    p = u.get("proj") or {}
    if not p or not p.get("w"):
        bad.append("输入卡头的项目 chip 没画出来")
    elif p.get("text") != "选择项目 ▾":
        bad.append("输入卡头的项目 chip 写的是 %r：探针的页面没选过目录，应该是「选择项目 ▾」" % p.get("text"))
    if u.get("name") != "选择项目":
        bad.append("项目 chip 上写目录名的位置是 %r：应该是「选择项目」" % u.get("name"))
    if u.get("tag"):
        bad.append("成员说明画出来了：探针的页面不是成员会话")
    if u.get("atts"):
        bad.append("附件条画出来了：探针的页面没有附件")
    if u.get("quote"):
        bad.append("引用条画出来了：探针的页面没有引用")
    return bad


def _verdict(shape, m, exceptions, module_errors):
    """把量到的数对成结论：ok = 一条问题都没有。problems 逐条说清是哪一件、量到多少。"""
    bad = []
    sh, tail0 = shape, shape["tail0"]
    if not m:
        bad.append("页面里那一段没有报回结果")
    elif m.get("noHost"):
        bad.append("会话面板没建出来，消息区不在页面上（%s）" % (m.get("buildError") or "没报错"))
    elif not m.get("timeline"):
        bad.append("时间线没画出来（等了 %s 毫秒，消息区里是「%s」）" % (m.get("first_ms"), m.get("painted")))
    else:
        f = m.get("first") or {}
        sc = m.get("scroll") or {}
        if m.get("firstReadBy") != "mutation":
            bad.append("首屏的读数不是在时间线出现的那一刻取的（%s）：补页可能已经接上，这一组数不作数"
                       % m.get("firstReadBy"))
        if (f.get("proj"), f.get("from"), f.get("older")) != (sh["tail"], tail0, True):
            bad.append("首屏投影是 %s 行、从第 %s 行起、前头%s：应该是尾部一窗（%s 行，从第 %s 行起）"
                       % (f.get("proj"), f.get("from"), "还有" if f.get("older") else "没有了", sh["tail"], tail0))
        if not f.get("rows") or f.get("max", 0) < tail0:
            bad.append("时间线画出来了，页面上挂着的行是 %s~%s（%s 行），没停在尾部一窗（%s~%s）里"
                       % (f.get("min"), f.get("max"), f.get("rows"), tail0, sh["last"]))
        if m.get("stuck"):
            bad.append("往前取页卡在第 %s 行之前，没取到头" % m.get("stuck"))
        if (m.get("top_row"), m.get("rows")) != (sh["first"], sh["rows"]):
            bad.append("没取到头：投影第一行是 %s、共 %s 行（全量 %s 行）" % (m.get("top_row"), m.get("rows"), sh["rows"]))
        bad += _rail_problems(sh, m)
        bad += _race_problems(m.get("race"))
        bad += _header_problems(m.get("header"))
        bad += _ring_problems(m.get("ring"))
        bad += _foot_problems(m.get("foot"))
        bad += _upper_problems(m.get("upper"))
        if not sc.get("bottom"):
            bad.append("没滚到底（滚了 %s 步）" % sc.get("steps"))
        if sc.get("mounted_max", 0) * 3 >= sh["rows"]:
            bad.append("挂着的行到过 %s 行，全量才 %s 行：屏外的也挂在页面上" % (sc.get("mounted_max"), sh["rows"]))
        for name, got, cap in (("首屏", m.get("first_ms"), MAX_FIRST_MS), ("取到头", m.get("to_top_ms"), MAX_TOP_MS),
                               ("滚动期间最长的长任务", sc.get("longest_task_ms"), MAX_TASK_MS)):
            if got is not None and got > cap:
                bad.append("%s用了 %s 毫秒，超过上限 %s 毫秒" % (name, got, cap))
    # 子窗格与实时两趟自己判：主窗没画出来（首屏帧给空的那个变异）也照判
    bad += _sub_problems(shape, m.get("subPane")) if m else []
    bad += _live_problems(m.get("live"), shape) if m else []
    bad += _tab_problems(m.get("tabSwitch")) if m else []
    bad += _menu_problems(m.get("menu")) if m else []
    bad += _press_problems(m.get("press")) if m else []
    bad += ["页面异常：%s" % e.get("desc", "")[:160] for e in exceptions]
    bad += ["模块加载失败：%s" % e[:160] for e in module_errors]
    return dict({"ok": not bad, "skip": None, "problems": bad, "exceptions": exceptions,
                 "module_errors": module_errors, "shape": dict(shape), "measured": m})


def _drive(s, cfg, mode, problems, drive=_DRIVE):
    """让页面里那一段按 mode 跑一遍（drive 是页面里跑的那一段），把它报回来的对象还回去（没报回是 None；
    页面里抛了、或这一条请求没跟调试口对上，都记进 problems）。"""
    try:
        r = s.send("Runtime.evaluate",
                   {"expression": "(%s)(Object.assign(%s, {mode: %s}))" % (drive, cfg, json.dumps(mode)),
                    "awaitPromise": True, "returnByValue": True},
                   timeout=LIMIT_MS / 1000.0 * 3 + MAX_JUMP_MS / 1000.0 * 3 + 60)
    except (RuntimeError, TimeoutError) as e:
        problems.append("页面里那一段没跑成：%s" % str(e)[:300])
        return None
    if r.get("exceptionDetails"):
        d = r["exceptionDetails"]
        problems.append("页面里那一段抛了：%s" % ((d.get("exception") or {}).get("description") or d.get("text") or "")[:300])
    # returnByValue：页面报回的那个对象到这里已经是解析好的
    out = (r.get("result") or {}).get("value")
    return json.loads(out) if isinstance(out, str) else out


def _run(chrome, work, fault, page_ms, real, root=ROOT, script=None, older_ms=0):
    profile = os.path.join(work, "profile")
    os.makedirs(profile)
    clock = {}
    t = time.time()
    meta = _synth(os.path.join(work, "synth.json"), real, script)
    clock["synth_s"] = round(time.time() - t, 1)
    t = time.time()
    w = _world(os.path.join(work, "synth.json"))
    _live_world(w)
    shape = _shape(w)
    check_first_page([r["rowId"] for r in _page(w, w["head"]["firstRowId"], 200)["rows"]],
                     [r["rowId"] for r in w["first_page"]["rows"]])
    stop = threading.Event()
    port, cdp_port = boot_probe._free_port(), boot_probe._free_port()
    srv = _Server(("127.0.0.1", port), _handler(port, root, w, stop, fault, older_ms))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    proc = subprocess.Popen(
        [chrome, "--headless=new", "--remote-debugging-port=%d" % cdp_port,
         "--user-data-dir=%s" % profile, "--window-size=%d,%d" % WINDOW, "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    measured, problems, events = None, [], []
    try:
        ws = _connect(cdp_port)
        clock["connect_s"] = round(time.time() - t, 1)
        t = time.time()
        if ws is None:
            return {"ok": False, "skip": "CDP 连接失败", "problems": [], "exceptions": [], "module_errors": []}
        try:
            s = _Session(ws)
            events = s.events
            for m in ("Runtime.enable", "Log.enable", "Page.enable"):
                s.send(m)
            s.send("Page.navigate", {"url": "http://127.0.0.1:%d/?regression=1" % port})
            note = {}
            if not _wait(s, boot_probe.READY, 60, note):
                problems += ["页面没就绪", _not_ready(note)]
                clock["ready_s"] = round(time.time() - t, 1)
            else:
                clock["ready_s"] = round(time.time() - t, 1)
                t = time.time()
                # slowpoll：首屏那段「时间线出来没有」的轮询间隔拉长（变异自检用）——读数必须不靠它
                cfg = json.dumps({"sid": SID, "limit": LIMIT_MS, "page": page_ms, "jump": MAX_JUMP_MS,
                     "shift": RACE_SHIFT, "grow": RACE_GROW, "poll": SLOW_POLL_MS if "slowpoll" in fault else 4})
                measured = _drive(s, cfg, "scroll", problems)
                clock["drive_s"] = round(time.time() - t, 1)
                t = time.time()
                # ⋯ 菜单那一趟接着在同一页上跑（输入卡底部一行的窄屏收纳；它会把输入卡挤窄再复原，不动消息区的滚动位置）。
                # 必须排在开窗格的那些趟之前：右侧窗格一开，会话面板变窄，输入卡自己就进了窄屏——起步时就不是宽屏了
                menu_out = _drive(s, json.dumps({"limit": LIMIT_MS}), "menu", problems, _DRIVE_MENU)
                if isinstance(measured, dict):
                    measured["menu"] = menu_out
                clock["drive_menu_s"] = round(time.time() - t, 1)
                t = time.time()
                # 点开那一趟接着在同一页上跑（页面停在底部；历史都在手里，视口里是真实的历史回合）：贴着底与不贴底各点开
                # 几颗会改高度的按钮，量那颗按钮有没有留在原处、之后还贴不贴底
                press_out = _drive(s, json.dumps({"limit": LIMIT_MS, "wait": PRESS_WAIT_MS, "scroll": PRESS_SCROLL_PX}),
                                   "press", problems, _DRIVE_PRESS)
                if isinstance(measured, dict):
                    measured["press"] = press_out
                clock["drive_press_s"] = round(time.time() - t, 1)
                t = time.time()
                # 子窗格那一趟接着在同一页上跑（主窗已经在底部）：同一个会话按子代理投影的形态开在窗格里
                sub_out = _drive(s, json.dumps({"tid": SUB_TID, "type": SUB_TYPE, "desc": SUB_DESC,
                                            "agent": SUB_AGENT, "limit": LIMIT_MS, "subLine": SUB_PUSH_TEXT}),
                             "subPane", problems, _DRIVE_SUB)
                if isinstance(measured, dict):
                    measured["subPane"] = sub_out
                clock["drive_sub_s"] = round(time.time() - t, 1)
                t = time.time()
                # 第二趟从干净的首屏起：本地存储里有上一趟留下的垫片，冷连接会直接垫出全量，先清掉
                s.send("Runtime.evaluate", {"expression": "try{localStorage.clear()}catch(e){}"})
                s.send("Page.navigate", {"url": "http://127.0.0.1:%d/?regression=1" % port})
                note = {}
                if not _wait(s, boot_probe.READY, 60, note):
                    problems += ["第二趟（点导轨）页面没就绪", _not_ready(note)]
                else:
                    far = _drive(s, cfg, "rail", problems)
                    if isinstance(measured, dict) and isinstance(far, dict):
                        measured["rail_far"] = far.get("rail_far")
                    elif measured is None:
                        measured = far
                    # 实时趟接着在这一页上跑（手里只有尾部一窗，最贴近刚切过来的样子）
                    live_out = _drive(s, json.dumps(_live_cfg(w)), "live", problems, _DRIVE_LIVE)
                    if isinstance(measured, dict):
                        measured["live"] = live_out
                    # 切标签页那一趟接着在这一页上跑（实时趟收尾之后，页面停在底部）
                    tab_out = _drive(s, json.dumps({"limit": LIMIT_MS, "wait": TAB_WAIT_MS, "grow": TAB_GROW_PX}),
                                "tabSwitch", problems, _DRIVE_TAB)
                    if isinstance(measured, dict):
                        measured["tabSwitch"] = tab_out
                clock["drive_rail_s"] = round(time.time() - t, 1)
        finally:
            try:
                ws.close()
            except Exception:
                pass
            exceptions, module_errors = boot_probe._boot_failures(events)
    finally:
        stop.set()
        boot_probe.kill_tree(proc)
        srv.shutdown()
    out = _verdict(shape, measured, exceptions, module_errors)
    out["problems"] = problems + out["problems"]
    out["ok"] = out["ok"] and not problems
    out["build"] = {k: meta.get(k) for k in ("reduceMs", "rebuildMs", "steps", "script")}
    out["clock"] = clock
    return out


def _never_got_up(out):
    """页面根本没跑起来（连不上调试口、没就绪）——不是被测对象的结论，值得再起一次。
    判的是「一拍都没量到、也没人说页面哪里坏了」：问题清单里跟着「页面没就绪」出来的那几句（没报回结果、
    最后一次求值那头的情况）都是它的后果，不要求清单恰好只有一句。"""
    if out.get("skip"):
        return True
    return (out.get("measured") is None and "页面没就绪" in (out.get("problems") or [])
            and not out.get("exceptions") and not out.get("module_errors"))


def _retry(run, reset):
    """跑一遍；页面根本没起来（见 _never_got_up）就收拾一下重来一次。返回 (结果, 重来次数)；
    重来过的话头一趟的问题留在结果的 first_try 里（偶发的「没就绪」靠它追）。"""
    out = run()
    retries, first = 0, None
    while _never_got_up(out) and retries < 1:
        retries += 1
        first = out["problems"]
        reset()
        out = run()
    if first is not None:
        out["first_try"] = first
    return out, retries


def probe(fault=(), page_ms=None, real=None, root=ROOT, script=None, older_ms=0):
    """跑一遍（root：从哪个工程根起页面，变异自检传沙箱副本）。返回
    {ok, skip, problems, shape, measured, exceptions, module_errors, build, source}（source：real 真实的回合清单、
    synthetic-day / synthetic-many 两种合成剧本）。没有 Chrome / Edge 时 ok 为 False、skip 说明原因。测试产生的东西
    （出好的帧、浏览器配置）都在工程内 .temp，跑完删掉。page_ms：往前取页时一页等多久（不给用 PAGE_LIMIT_MS）。
    real：真实的回合清单（不给用合成的）；script：合成剧本（见 big_session 文件头，不给用「一整天」）；
    older_ms：接口桩的补页每个请求先等这么久（毫秒，不给不延迟——慢后端的口径）。"""
    chrome = boot_probe._find_chrome()
    if not chrome:
        return {"ok": False, "skip": "未找到 Chrome/Edge", "problems": [], "exceptions": [], "module_errors": []}
    work = tempfile.mkdtemp(prefix="big-probe-", dir=boot_probe.tmp_base())
    try:
        out, retries = _retry(
            lambda: _run(chrome, work, tuple(fault), page_ms or PAGE_LIMIT_MS, real, root, script, older_ms),
            lambda: shutil.rmtree(os.path.join(work, "profile"), ignore_errors=True))
        out["retries"] = retries
        out["source"] = "real" if real else ("synthetic-%s" % (script or "day"))
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    print(json.dumps(probe(), ensure_ascii=False, indent=2))
