# -*- coding: utf-8 -*-
"""资源包文件名分类（零依赖，可被门户/闸门/打包侧共同引用）。

三个边界：
- **零依赖**：只 import 标准库——发布机门户为分一个文件名不该背上加密库，
  frozen 机上也不该连累哪个被裁剪的模块（两处都踩过坑）。
- **结构化分解**：把 basename 拆成「资源包」左侧 / 右侧两段分别判，每段的
  规则互不干扰；不靠叠正则（叠正则的形态是反复"修 A 坏 B"）。
- **对资源包名永不返回 None / 不会错杀**：闸门的目的是"找到能用的包"，
  不该因为叫 `-old`/`-备份` 就找不到；门户的可见性由 filter_backup 控制。
"""

import re

# 应用名：门户与闸门的前缀过滤共用。build.py 有自己的 APP_NAME；
# 改名时三处需同步（tests 会兜住）。
APP_NAME = "前端控制台"

# 子集包语义关键字。英文短词加词边界——`digital`/`legit` 含 git、
# `nodejs` 含 node，无边界会把 `前端控制台-digital资源包.fcpk` 判成子集。
# webview2/dotnet 只为识别历史资源包文件名（那两代硬项已退役，不再有
# 语义优先级）；新增 codegraph。
_SUBSET_KW = (r"拓展|扩展|claude|基础|onlyoffice|bili|pydeps|codegraph|"
              r"webview2|dotnet|"
              r"(?<![a-z])(?:node|git|office)(?:js|s)?(?![a-z0-9])")

# 浏览器重名下载：`资源包 (1).fcpk`。序号必须在空白/括号里。
_RE_COPY = re.compile(r"资源包[ \t]*[()（）][ \t]*\d+[ \t]*[)）][ \t]*\.fcpk$")
# 版本尾巴：`-v2` 这类（v 后接点分数字，小数段可有可无；放右侧判定，见 pkg_class）
_RE_VER = re.compile(r"[-_]v\d+(?:\.\d+)*")
# 副本链：`-副本`、`- 副本 (2)`、`-副本副本`、`-copy2`。
# 序号用 `\d*`（不限长）——限长会让 `-副本2024` 剥不掉、整名落兜底判子集；
# lookahead 放在重复组**外**，否则第二个副本词紧贴第一个时整组首次迭代即失败。
_RE_COPYWORD = re.compile(r"(?:[-_]?(?:副本|copy)\d*)+(?=[-_]|\.)")
# 备份/历史文件。规则要点：
# · **全串搜索**（不限位置）：备份词在「资源包」左侧（`备份-资源包`）、
#   右侧还挂版本尾（`资源包-副本-备份-v2`）都要认——只认「紧跟资源包」
#   或「文件名结尾」两种位置会把前者漏成主包、后者判成正牌。
# · **左右对称**：让位词不论出现在「资源包」左侧还是右侧都要认。
# · 备份词必须**独立成段**（前后是 串首/分隔符/数字/「资源包」/结尾）：
#   `备份中心`/`双备份切换` 不误伤。
# · 不含英文 `old`（`-old` 是"要发的旧版全量"的常见命名，误杀会让闸门空手）；
#   `旧` 限定为 `旧版/旧包/-旧/_旧/旧.fcpk`（含 `旧2`/`（旧）`/`资源包旧`），
#   避免误伤「怀旧」「旧金山」。
# · 英文 bak/backup 加词边界——`bakery`/`baked`/`abak` 是正常命名。
_RE_BACKUP = re.compile(r"(?:^|[-_.]|资源包)备份(?:$|[-_.\d]|资源包)|"
                        r"(?<![a-z])(?:bak|backup)\d*(?![a-z])")
_RE_OLD = re.compile(r"(?:^|[-_.]|资源包)旧(?:$|[-_.\d版包]|资源包)|"
                     r"(?<![a-z])old(?![a-z])")


def _norm(s):
    """去掉空白与括号，并把全角连字符折叠成 `-`（`资源包－拓展` 是输入法常见
    产物，不折叠会整个漏判）。故意不扩大折叠范围。"""
    s = re.sub(r"[－—–―﹣]", "-", s)
    return re.sub(r"[\s()（）]+", "", s)


def _base(name):
    return str(name or "").replace("\\", "/").rsplit("/", 1)[-1].lower()


def is_res_pkg(name, require_prefix=None, filter_backup=False):
    """是不是资源包文件名（两侧共用的前置判定）。

    判定必须两侧同一份：autofind 与门户各写一份的话，分裂会转移到可见性
    （闸门选得中、门户看不见）。要点：
    · 前缀比对先过 _norm（`前端控制台 - 资源包.fcpk` 这种带空格的全角
      排版不折叠的话门户看不见）；前缀后须接 -/_/「资源包」。
    · 备份过滤是独立开关 filter_backup，只有门户传 True——闸门也传
      require_prefix，若把过滤绑在 require_prefix 上，同事机唯一一份包叫
      `-备份`/`-bak2` 时闸门会直接返回空（"工具无法启动"）。
    """
    b = _base(name)
    if not (b.endswith(".fcpk") and "资源包" in b):
        return False
    nb = _norm(b)
    if filter_backup and _RE_BACKUP.search(nb):
        return False
    if require_prefix:
        _pn = _norm(str(require_prefix).lower())
        _rest = nb[len(_pn):] if nb.startswith(_pn) else None
        if _rest is None:
            # 用户去掉应用名前缀的 `资源包…`
            if not nb.startswith("资源包"):
                return False
        elif not (_rest.startswith("-") or _rest.startswith("_")
                  or _rest.startswith("资源包")):
            return False
    return True


def pkg_rank(name, require_prefix=None, filter_backup=False):
    """选包优先级：同名同类里必须让「正牌」赢。只分 full/subset 两档不够
    ——副本/备份/带版本尾巴的包也是 full，绝不该顶替正牌（同 rank 按
    mtime 竞争时，`资源包-副本副本` 这类 mtime 更新的会顶掉真主包）。

      3 = 正牌主包（`<前缀>-资源包.fcpk`，无副本词、无版本尾巴）
      2 = 派生全量（重名副本 / `-副本` 链 / `-v2` / `-2024` 这类无名 tag，
          以及「没有应用名前缀」的包——闸门允许它救急，但不该压过正牌）
      1 = 子集包；备份全量与正规子集同档
      0 = 改名/留档的子集与备份子集（有正牌或正规子集就让位；只剩它们时
          仍会被选中——唯一候选比空手强）
      -1 = 不可见（不是资源包 / 前缀不符 / 门户侧的备份文件）

    注意：本函数内部的 `pkg_class(name)` **不传** require_prefix —— class 描述
    的是"这个文件是什么"，与"这个部署该不该看见它"是两件事。调用方判断可见性
    请用返回的 -1，不要直接调 pkg_class。
    """
    if not is_res_pkg(name, require_prefix=require_prefix,
                      filter_backup=filter_backup):
        return -1
    cls = pkg_class(name)
    if cls is None:
        return -1
    b = _base(name)
    t = _norm(b)
    _bk = bool(_RE_BACKUP.search(t))
    if cls == "subset":
        # 备份子集不能直接判死：用户唯一一份包是 `-资源包-基础-备份.fcpk`
        # 时它仍可能含用户需要的集成（claude/pydeps 等）。
        # 档位差：备份全量(1) > 备份子集(0)；改名/留档子集(0) 让位于正规子集(1)。
        # 「只有备份子集」仍能装（它是唯一候选）。
        return 1 if (not _bk and not pkg_derived(name)) else 0
    if _bk:
        return 1                     # 备份全量：与正规子集同档，让位于全量
    # 没有应用名前缀（闸门的救急路径）：降一档，别压过带前缀的正规包
    if require_prefix:
        _pn = _norm(str(require_prefix).lower())
        if not t.startswith(_pn):
            return 2
    # 派生判定统一走 pkg_derived（副本/版本尾/无名 tag 两处各写一份会漂移：
    # `-基础-old`（子集 + 旧 tag）会被判成正牌子集、与正规子集同档抢包）
    if pkg_derived(name):
        return 2
    return 3                         # 正牌主包


def pkg_backup(name):
    """是不是备份件。

    备份全量（rank 1）与正规子集（rank 1）同档，但它是**完整包**，
    至少能覆盖全部可选集成，理应优先。单列一个决胜维度，不再塞进
    pkg_pref 的数值里。
    """
    return bool(_RE_BACKUP.search(_norm(_base(name))))


# 子集包的语义分组（与 build.py 的 presets 对齐）。
# 没有「能让工具起来的硬项子集」——所有资源都是可选集成。
# 同档排序取「常用集成面」：claude 包（node/git/claude/codegraph）> 基础
# （pydeps）> 拓展（onlyoffice）。
_PREF_CLAUDE = re.compile(r"claude|(?<![a-z])node(?:js)?(?![a-z0-9])"
                          r"|(?<![a-z])git(?![a-z])|codegraph|bili")
_PREF_BASE = re.compile(r"基础|(?<![a-z])base(?![a-z])|pydeps")
_PREF_EXT = re.compile(r"拓展|扩展|(?<![a-z])ext(?![a-z])|onlyoffice")

# 规范名形：`<前缀>-资源包.fcpk` / `资源包.fcpk`。
# 变体（`（资源包）`、` - 资源包`、`前端控制台资源包`）在正牌档里让位于它。
_CANON = re.compile(r"(?:^|[-_])资源包\.fcpk$")


def pkg_pref(name):
    """同档内的语义优先分（越高越优先）。**只在 rank 相同**时有意义。

    同档决胜不能按文件大小或 mtime：体积与"能不能装上"无关（按大小决胜
    时 `-拓展` 会按体积压掉该装的 `-基础`，装完仍缺，点再多次都是同一个
    包，确定性死循环）；mtime 只对"重打的包更新"这一种情形自愈。

    按语义分档内决胜：
      子集：claude(3.0) > 基础/pydeps(2.0) > 拓展(1.0) > 其它(0.5)
      全量：带版本尾（-v2 这类）取其自然数值，规范名 0.9，其余 0
            —— `-2024`/`-1` 这类无名 tag 是旧版留档，不得压过 `-v2`
    """
    b = _base(name)
    t = _norm(b)
    cls = pkg_class(name)
    if cls == "subset":
        if _PREF_CLAUDE.search(t):
            return 3.0
        if _PREF_BASE.search(t):
            return 2.0
        if _PREF_EXT.search(t):
            return 1.0
        return 0.5
    m = re.search(r"v(\d+(?:\.\d+)*)", t)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return 0.0
    if _CANON.search(b):
        return 0.9          # 正牌规范名，压过带空格/全角/括号的变体
    return 0.0


def pkg_derived(name):
    """是不是"派生/留档"包：重名副本、副本链、版本尾巴、备份件。

    与 rank 是两个语义：rank 是"选谁"，derived 是"要不要提示用户这可能
    不是最新完整包"。用 rank==2 推断会把无应用名前缀的正牌包也算成派生
    （它只是因为"没前缀"被降档）。
    """
    b = _base(name)
    t = _norm(b)
    if _RE_COPY.search(b) or _RE_VER.search(b) or _RE_COPYWORD.search(t):
        return True
    # 让位词左右对称扫（`备份资源包`、`旧-资源包` 都算）
    if _RE_BACKUP.search(t) or _RE_OLD.search(t):
        return True
    core = _RE_COPYWORD.sub("", t)[:-5]
    i = core.find("资源包")
    if i < 0:
        return False
    after = core[i + 3:].lstrip("-_.")
    if not after:
        return False
    if re.fullmatch(r"v\d+(?:\.\d+)*", after):
        return True
    # 右侧没有子集关键字 ⇒ 是**无名 tag**（`-2024` / `-1` / 带点的日期尾），
    # 即用户把旧版全量改名留档——当正规产物的话它会与真主包按 mtime 抢
    # 且不报"可能不是最新"。
    if not re.search(_SUBSET_KW, after):
        return True
    # 正规子集（`-基础`/`-拓展`/`-claude`…）是 build.py --preset 的唯一规范
    # 产物，不算留档；但 `-基础-old`、`-拓展-2024`、`-拓展-v3` 剥掉关键字后
    # 还剩无名 tag → 是留档。
    # 剥掉子集关键字与版本/日期尾后，剩下能**独立成段**的留档词才算留档：
    # `-拓展-bakery` / `-拓展-旧金山` 是带注释的正规子集，不打"派生/留档包"
    # 标（与备份词"旧金山/备份中心不误杀"同口径）。
    rest = re.sub(_SUBSET_KW, "", after)
    rest = re.sub(r"v\d+(?:\.\d+)*", "", rest)
    rest = re.sub(r"[-_.\d]", " ", rest).strip()
    # 剩下的每一段都必须是「已认可的无名 tag」才算留档：纯数字已在上一步
    # 抹掉；含字母/中文的段——只有 old / 旧 / 备份 类才是留档标记，
    # 其余（bakery / 旧金山 / 备份中心 之类）是注释，属正规子集。
    for seg in rest.split():
        if _RE_BACKUP.search(seg) or _RE_OLD.search(seg):
            return True
    return False


def pkg_class(name):
    """资源包分类：'full' | 'subset' | None。

    只看 basename。结构：`<前缀>资源包<右侧>.fcpk`，左右两段分别判。

      full   : 右侧为空（`-资源包.fcpk`）、右侧是版本号（`-v2` 这类）、
               浏览器重名副本（`资源包 (1).fcpk`）、纯副本链（`-副本`）
      subset : 右侧出现子集关键字（`-拓展` / `-claude` / `-node`…），或
               右侧有任意 tag（`-2024` / `-1` / `-基础资源`）；关键字紧贴
               资源包左侧（`claude资源包.fcpk`）也算子集
      None   : 不是资源包
    """
    if not is_res_pkg(name):
        return None
    b = _base(name)
    t = _norm(b)
    if _RE_COPY.search(b):
        return "full"          # `资源包 (1).fcpk`：浏览器重名下载
    core = _RE_COPYWORD.sub("", t)[:-5]        # 剥副本链 + 去 `.fcpk`
    i = core.find("资源包")
    if i < 0:
        return "full"
    before, after = core[:i], core[i + 3:]
    after_s = after.lstrip("-_.")
    if not after_s:
        # `资源包.fcpk` / `资源包-副本.fcpk`；但 `claude资源包.fcpk` 这类
        # 「关键字紧贴资源包左侧」是子集
        if re.search(r"(?:%s)[-_]?$" % _SUBSET_KW, before):
            return "subset"
        return "full"
    if re.fullmatch(r"v\d+(?:\.\d+)*", after_s):
        return "full"                      # `资源包-<v 点分版本尾>.fcpk`：版本尾判 full
    if re.search(_SUBSET_KW, after_s):
        return "subset"                    # `资源包-拓展` / `资源包2024-拓展`
    if re.search(r"(?:%s)[-_]?$" % _SUBSET_KW, before):
        return "subset"
    # 右侧是**无名 tag**（`-2024` / `-old` / `-1` / `.old`）时判 full ——
    # 用户把旧版全量改名留档是常规操作，判成子集会让它与真子集同档、
    # 重新回到 mtime 抢包。build.py 产出的子集包永远带关键字
    # （`-基础/-claude/-拓展/…`），不受影响。
    return "full"
