# -*- coding: utf-8 -*-
"""数据目录迁移回归锚（2026-11-23 评审修复）。

迁移函数此前没有任何 pytest 用例（对面的验证都是一次性沙箱脚本），
而它是全仓唯一会**删除用户数据目录**的代码。本文件锁住三件事：

  1. 设置保存失败 → 迁移中止，不切换、不删旧目录、不碰 worker
     （旧实现 _save_config 返回值被丢：保存失败也照删旧目录并报成功，
     config.data_dir 仍是旧目录——下次启动回到被删空的旧目录。）
  2. 首次迁移（旧数据目录就是 工具目录\\data，最常见形态）：config 与
     data_backup 留在工具目录，数据搬去新目录；data_backup 里的 config
     镜像副本**不随迁**（拷过去就是一份从此不再更新的过期副本）。
  3. worker 重启发生在「config 已落盘」之后、「旧目录被删」之前——
     worker 的新进程读到的必须是新 data_dir，且退出时旧目录还在
     （没有句柄占着、不再往旧目录写）。
  4. ZCode 的家（工具目录\\data\\zcode）不随数据目录迁走：不拷去新目录、不从
     工具目录删——它是会话库与带明文密钥的配置的家，与 config 同款留在工具目录。
  5. 数据目录不能与工具目录的 data 套在一起（工具目录本身、它的上级、data 里面的
     子目录）：目标这样选，预检与迁移入口都拒；旧目录是这样，迁移在拷任何东西之前
     就拒，rmtree 前的终检与清旧目录的函数各自再拦一道——config.json 与 ZCode 的家
     一个字不拷、不删。
  6. 盘符根不能当数据目录（两头都是）；目标里已经有不是本工程的东西时不迁进去；旧目录里
     有没拷成的文件、或不认识的条目时整个留着。另有一条静态守卫：代码里往数据目录下拼的
     路径，名字都得认得出来。
  7. 手改 config.json 的 data_dir 进到盘符根 / 与工具目录的 data 套在一起的现场：启动时不认
     它、回到默认目录（判据与迁移是同一份实现，在 app_state）；config 里的 log_dir 落在被拒
     的目录里时也不认。进程内直调判据，再在沙箱子进程里真导入 app_state 验一遍。
  8. 存储占用按「随不随迁移走」分两栏：固定在工具目录 data 的 ZCode 的家、config 及备份算工具数据
     空间，不算用户数据空间；面板的「共 X」与 usage 的 user 栏同一口径，名单与迁移的 _MIGRATE_STAY
     是同一份；工具数据空间单独缓存，下载落盘不让它失效，手动清理才让。
  9. 「没拷成不删旧目录」的账记到目录一级：拷贝期间列不出来的目录、stat 不出来的条目、列不出来的
     数据目录本身，都入账（旧目录不删并点名；files/ 下与关键配置直接判迁移失败）；删旧目录前再把
     新旧目录对一遍账，对不上就不删。
  10. 迁到已经有数据的目录时目标里原有的东西不丢：同名文件与源不一致，首轮把源当前版另存；尾差补拷
     要覆盖它之前先把目标那份另存——根级与子目录同一份保真；目标那份读不出来不当成「没有」。

pytest 下 CLAUDE_INLINE=1（conftest），manage_restart 被替换成探针，
不碰任何真实进程。
"""
import importlib
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import src.app_state as st
import src.server as S
# 积木 2.0 批 3：数据目录迁移族下沉 src/res/data_routes.py（S.app 仍由组装根提供，
# 蓝图经插件挂上去；迁移的实现函数直接从新模块取，不再经由 server）
import src.res.data_routes as DR
import src.res.data_hygiene as dh


def _pin_mod(monkeypatch, dotted, *names):
    """把迁移函数会改写的模块属性预先登记给 monkeypatch，用例结束后复原。

    2026-11-23 总审计 W-9：原对导入失败/属性缺失静默跳过——模块名或属性名
    写错（模块改名后最容易）会让被迁移改写的全局无人复原、泄漏给后面的
    用例，而测试照过。夹具宁可当场失败。
    """
    try:
        m = importlib.import_module(dotted)
    except Exception as e:
        pytest.fail("迁移夹具导入 %s 失败（模块改名后请同步夹具；否则迁移"
                    "改写的全局无人复原）：%r" % (dotted, e))
    for n in names:
        if not hasattr(m, n):
            pytest.fail("迁移夹具：%s 里没有属性 %s（改名后请同步夹具，否则"
                        "迁移对它的改写无人复原）" % (dotted, n))
        monkeypatch.setattr(m, n, getattr(m, n))


@pytest.fixture
def mig(tmp_path, monkeypatch):
    """形态②现场：旧数据目录 == 工具目录\\data（config 的家）。"""
    tool = tmp_path / "tool" / "data"
    new = tmp_path / "newdata"
    (tool / "data_backup").mkdir(parents=True)
    (tool / "harness_uploads").mkdir()
    (tool / "harness_uploads" / "a.png").write_bytes(b"img")
    (tool / "files").mkdir()
    (tool / "files" / "n.md").write_text("note", encoding="utf-8")
    (tool / "cmdlib.json").write_text('[{"name": "a", "cmd": "ls"}]', encoding="utf-8")
    (tool / "claude_harness.json").write_text('{"x": 1}', encoding="utf-8")
    (tool / "config.json").write_text('{"theme": "dark", "close_to_tray": true}',
                                      encoding="utf-8")
    (tool / "data_backup" / "config.json").write_text('{"theme": "dark"}',
                                                      encoding="utf-8")
    (tool / "data_backup" / "cred.json").write_text('{"c": 1}', encoding="utf-8")

    # 迁移函数读写的入口全局（积木 2.0 批 3 起迁移族在 DR：入口全局也要平移过去）
    for mod, name, val in (
            (DR, "DATA_DIR", str(tool)),
            (S, "STATE_DIR", str(tool)),   # server.py 已不再按值引用 DATA_DIR/LOG_DIR（批 3 下沉）
            (st, "DATA_DIR", str(tool)), (st, "STATE_DIR", str(tool)),
            (st, "LOG_DIR", str(tool / "logs")),
            (st, "CMD_LIB_FILE", str(tool / "cmdlib.json")),
            (st, "TOOL_DATA_DIR", str(tool)),
            (st, "CONFIG_FILE", str(tool / "config.json")),
            (st, "CONFIG_BACKUP_FILE", str(tool / "data_backup" / "config.json"))):
        monkeypatch.setattr(mod, name, val)
    # 迁移函数会补绑的模块（值不变，只为用例后复原）
    _pin_mod(monkeypatch, "src.editor.editor_files", "FILES_DIR", "IMAGES_DIR")
    _pin_mod(monkeypatch, "src.harness.skills_repo", "DATA_DIR", "_CACHE_DIR", "_ZH_DIR",
             "_EXPORT_DIR", "_META_FILE")
    _pin_mod(monkeypatch, "src.net.proxy", "DATA_DIR", "PROXY_STATE_PATH")
    _pin_mod(monkeypatch, "src.lanzi.state", "CRED_PATH", "MARKS_PATH")
    _pin_mod(monkeypatch, "src.lanzi.bot", "DATA_DIR", "SESSION_PATH")
    _pin_mod(monkeypatch, "src.net.proxy_usage", "DATA_DIR", "USAGE_PATH")
    _pin_mod(monkeypatch, "src.harness.meta", "_META_FILE")
    _pin_mod(monkeypatch, "src.harness.routes", "_UPLOAD_DIR", "_SKILL_ZH_FILE")
    _pin_mod(monkeypatch, "src.harness.consts", "_META_FILE", "_UPLOAD_DIR",
             "_SKILL_ZH_FILE")
    _pin_mod(monkeypatch, "src.eventlog.store", "_WSEQ_DIR")
    _pin_mod(monkeypatch, "src.sys.cred_mirror", "BACKUP_DIR")

    # worker 重启探针：记录调用时刻的三件事，不碰真实进程
    calls = []

    def fake_restart():
        cfg_p = tool / "config.json"
        calls.append({
            "cfg_data_dir": (json.loads(cfg_p.read_text(encoding="utf-8"))
                             .get("data_dir") if cfg_p.exists() else None),
            "old_uploads_still_there": (tool / "harness_uploads" / "a.png").exists(),
            "runtime_switched": st.DATA_DIR != str(tool),
        })
        return "restarted"

    import src.worker_app as wa
    monkeypatch.setattr(wa, "manage_restart", fake_restart)
    return {"tool": tool, "new": new, "calls": calls}


def _migrate(new):
    """走真实路由（带应用上下文，连带目标预检与迁移互斥锁）。"""
    rv = S.app.test_client().post("/api/data_dir/migrate", json={"dir": str(new)})
    return rv.status_code, rv.get_json()


def test_save_failure_aborts_before_touching_anything(mig, monkeypatch):
    tool, new = mig["tool"], mig["new"]
    monkeypatch.setattr(st, "cfg_commit", lambda _m: (False, "模拟：config.json 暂时不可读"))
    code, body = _migrate(new)
    assert code == 500
    assert body["ok"] is False and "设置保存失败" in body["err"]
    # 未切换、旧目录原封不动、没碰 worker（批 3 起 server 不再按值引用 DATA_DIR，
    # 迁移的运行时切换读 DR.DATA_DIR——mig 夹具已钉住它）
    assert st.DATA_DIR == str(tool) and DR.DATA_DIR == str(tool)
    assert (tool / "harness_uploads" / "a.png").exists()
    assert (tool / "files" / "n.md").exists()
    assert json.loads((tool / "config.json").read_text(encoding="utf-8")) \
        == {"theme": "dark", "close_to_tray": True}    # data_dir 没被写进去
    assert mig["calls"] == []


def test_first_migration_moves_data_keeps_config_home(mig):
    tool, new = mig["tool"], mig["new"]
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    # config 的家不动，且记下了新目录
    cfg = json.loads((tool / "config.json").read_text(encoding="utf-8"))
    assert cfg["data_dir"] == str(new)
    assert cfg["close_to_tray"] is True                 # 其余设置原样
    assert (tool / "data_backup").is_dir()
    assert (tool / "config.json.bak").exists()
    # 数据搬走了，旧目录里对应项已删
    assert (new / "harness_uploads" / "a.png").read_bytes() == b"img"
    assert (new / "files" / "n.md").exists()
    assert (new / "cmdlib.json").exists()
    assert not (tool / "harness_uploads").exists()
    assert not (tool / "files").exists()
    # data_backup 随迁，但 config 镜像副本不随迁（它只写工具目录那一份）
    assert (new / "data_backup" / "cred.json").exists()
    assert not (new / "data_backup" / "config.json").exists()
    assert st.DATA_DIR == str(new)
    assert body["worker_restart"] == "restarted"
    # 走能力表取到的两条补绑也真的指到了新目录
    import src.eventlog.store as _evs
    import src.sys.cred_mirror as _cm
    assert _same(_evs._WSEQ_DIR, str(new / "v4wseq")), _evs._WSEQ_DIR
    assert _same(_cm.BACKUP_DIR, str(new / "data_backup")), _cm.BACKUP_DIR


def test_worker_restart_is_ordered_after_save_before_delete(mig):
    new = mig["new"]
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert len(mig["calls"]) == 1
    seen = mig["calls"][0]
    assert seen["cfg_data_dir"] == str(new)             # 新进程能读到新目录
    assert seen["old_uploads_still_there"] is True      # 退出时旧目录还在
    assert seen["runtime_switched"] is False            # 运行时尚未切换


def _same(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def test_migrate_rebinds_the_trimmed_domain_through_the_registry(mig):
    """可裁剪域（lanzi）的路径补绑走 app_state 的登记（迁移函数不再直接 import 它——
    对外版零残留，2026-12-05）：inline 形态里真走一遍迁移路由，域模块里按值固化的
    路径必须跟着指到新目录——凭据 / 登录标记 / 机器人数据目录与会话文件。"""
    import src.lanzi.state as lz
    import src.lanzi.bot as bot
    new = mig["new"]
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert _same(lz.CRED_PATH, str(new / "lanz_credentials.json")), lz.CRED_PATH
    assert _same(lz.MARKS_PATH, str(new / "lanz_login_marks.json")), lz.MARKS_PATH
    assert _same(bot.DATA_DIR, str(new)), bot.DATA_DIR
    assert _same(bot.SESSION_PATH, str(new / "hiklink_session.json")), bot.SESSION_PATH


def test_migrate_rebind_of_trimmed_domain_comes_only_from_the_registry(mig, monkeypatch):
    """对照：把补绑登记清空再迁移，域模块的路径原地不动——证明上一条是登记在起作用，
    不是迁移函数或别处顺手改的。"""
    import src.lanzi.state as lz
    import src.lanzi.bot as bot
    new = mig["new"]
    before = (lz.CRED_PATH, lz.MARKS_PATH, bot.DATA_DIR, bot.SESSION_PATH)
    monkeypatch.setattr(st, "_DATA_DIR_REBINDS", [])
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert (lz.CRED_PATH, lz.MARKS_PATH, bot.DATA_DIR, bot.SESSION_PATH) == before
    assert st.DATA_DIR == str(new), "迁移本身照常生效（只少了那条补绑）"


def test_keystore_copy_failure_in_subdir_aborts_migration(mig, monkeypatch):
    """子目录里的证书/私钥拷失败不能当「尽力复制」跳过——旧目录随后会被删，
    那等于私钥静默丢失。（2026-11-23 总审计 F3：根级补了严格校验，子目录没补）"""
    tool, new = mig["tool"], mig["new"]
    (tool / "certs").mkdir()
    (tool / "certs" / "web_h2_key.pem").write_text("KEY", encoding="utf-8")
    (tool / "certs" / "notes.txt").write_text("x", encoding="utf-8")     # 对照：普通文件
    real_copy = DR._mig_copy_atomic

    def flaky_copy(sf, df):
        if str(sf).endswith(".pem"):
            raise PermissionError("模拟：杀软占用")
        return real_copy(sf, df)

    monkeypatch.setattr(DR, "_mig_copy_atomic", flaky_copy)
    code, body = _migrate(new)
    assert code == 500 and body["ok"] is False
    assert (tool / "certs" / "web_h2_key.pem").read_text(encoding="utf-8") == "KEY"
    assert st.DATA_DIR == str(tool)                    # 未切换


def test_ordinary_file_copy_failure_in_subdir_is_tolerated(mig, monkeypatch):
    """对照：子目录里的普通文件拷失败仍是尽力复制，不中止。"""
    tool, new = mig["tool"], mig["new"]
    (tool / "misc").mkdir()
    (tool / "misc" / "cache.bin").write_text("c", encoding="utf-8")
    real_copy = DR._mig_copy_atomic

    def flaky_copy(sf, df):
        if str(sf).endswith(".bin"):
            raise PermissionError("模拟：占用")
        return real_copy(sf, df)

    monkeypatch.setattr(DR, "_mig_copy_atomic", flaky_copy)
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert any(c.get("name") == "misc" and c.get("skipped") for c in body["copied"])


def test_migration_copy_waits_out_a_scanner(mig, monkeypatch, tmp_path, own_sleep):
    """拷完的文件正被安全软件扫描（WinError 5）：等它扫完再换名，迁移照常成功、不留
    半截。迁移是成千上万个刚写完的文件逐个换名，被扫中的概率是累积的——而换名一
    失败，_mig_copy_atomic 的 finally 就把拷好的 tmp 删掉。
    对照（函数级）：恒被占用 + 预算为 0（= 原来的裸调）→ 文件迁不过去、tmp 被清。"""
    tool, new = mig["tool"], mig["new"]
    (tool / "misc").mkdir()
    (tool / "misc" / "scanned.bin").write_text("s", encoding="utf-8")
    real_replace, blocked = os.replace, []

    def scanning_replace(src, dst):
        # tmp 名形如 scanned.bin.migtmp.<pid>.<ns>
        if (os.path.basename(str(src)).startswith("scanned.bin.migtmp.")
                and len(blocked) < 2):
            blocked.append(1)
            raise PermissionError(13, "拒绝访问", str(src), 5)       # winerror=5
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", scanning_replace)
    own_sleep(lambda s: None)     # 只认本线程（原因见 conftest）
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert blocked == [1, 1]                        # 拦了两次，第三次放行
    with open(os.path.join(str(new), "misc", "scanned.bin"), encoding="utf-8") as f:
        assert f.read() == "s"
    assert not [p for p in os.listdir(os.path.join(str(new), "misc")) if ".migtmp." in p]
    # ---- 对照：恒被占用 + 不等（裸调的行为）----
    monkeypatch.setattr(st, "REPLACE_WAIT", 0)

    def locked(src, dst):
        if os.path.basename(str(src)).startswith("d.txt.migtmp."):   # tmp 按目标名起
            raise PermissionError(13, "拒绝访问", str(src), 5)
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", locked)
    sf, df = tmp_path / "s.txt", tmp_path / "d.txt"
    sf.write_text("s", encoding="utf-8")
    with pytest.raises(PermissionError):
        DR._mig_copy_atomic(str(sf), str(df))
    assert not df.exists()                          # 没迁过去
    assert not [p for p in tmp_path.iterdir() if ".migtmp." in p.name]   # tmp 被 finally 清掉，不留半截


def test_pin_mod_fails_loudly_instead_of_skipping(monkeypatch):
    """W-9 守卫自检：模块名/属性名写错必须当场失败，不能静默跳过。
    （pytest.fail 抛的 Failed 不是 BaseException 的 Exception 子类公开名，
    这里按基类接。）"""
    with pytest.raises(BaseException, match="导入 src.no_such_module_xyz 失败"):
        _pin_mod(monkeypatch, "src.no_such_module_xyz", "DATA_DIR")
    with pytest.raises(BaseException, match="里没有属性 NO_SUCH_ATTR"):
        _pin_mod(monkeypatch, "src.net.proxy", "NO_SUCH_ATTR")


# ---------------------------------------------------------------------
# ZCode 的家不随数据目录迁走：固定在 工具目录\data\zcode，与 config.json 同款
# ---------------------------------------------------------------------

def _snapshot(root):
    """一棵树的 {相对路径: (大小, 改动时刻)}。"""
    out = {}
    for dp, _dn, fns in os.walk(root):
        for fn in fns:
            p = os.path.join(dp, fn)
            s = os.stat(p)
            out[os.path.relpath(p, root)] = (s.st_size, s.st_mtime_ns)
    return out


def _zcode_home(tool):
    """在 工具目录\\data（tool）下摆一个 ZCode 的家：会话目录（会话库、带「密钥」的 provider
    配置、私有 home）与工具级的 data / storage。密钥是假的。"""
    home = tool / "zcode"
    files = {
        "sessions/s1/db.sqlite": b"SQLite format 3\x00 session history",
        "sessions/s1/provider_config.json": b'{"apiKey": "FAKE-KEY-for-test-only"}',
        "sessions/s1/home/.zcode/cli/config.json": b'{"skills": {"roots": []}}',
        "data/.zcode/v2/runtime/state.json": b"{}",
        "storage/cli/rollout/model-io-s1.jsonl": b'{"model": "glm-5.3-flash"}\n',
    }
    for rel, body in files.items():
        p = home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)
    return home


def test_zcode_home_stays_in_the_tool_dir_through_a_migration(mig):
    """第一次改数据目录（旧目录就是工具目录的 data）：ZCode 的家不拷去新目录、不从工具目录
    删，一个字没动；预检与迁移结果里都不列它。别的目录照常迁走——对照，证明迁移真跑了。"""
    tool, new = mig["tool"], mig["new"]
    home = _zcode_home(tool)
    before = _snapshot(home)
    assert len(before) == 5 and before != _snapshot(tool / "data_backup")   # 比对函数分得清不同的树
    rv = S.app.test_client().post("/api/data_dir/check", json={"dir": str(new)})
    preview = [p["name"] for p in rv.get_json().get("preview") or []]
    assert "zcode" not in preview and {"files", "harness_uploads"} <= set(preview), preview
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert "zcode" not in [c["name"] for c in body["copied"]]
    assert not (new / "zcode").exists(), "新数据目录里不许留下 ZCode 的家（里面有明文密钥）"
    assert _snapshot(home) == before, "工具目录里的家被动了"
    assert (tool / "config.json").exists() and (tool / "data_backup" / "cred.json").exists()
    assert (new / "files" / "n.md").exists() and not (tool / "files").exists()
    assert st.DATA_DIR == str(new)


def test_a_zcode_left_in_a_redirected_data_dir_is_not_carried_along(mig, monkeypatch):
    """旧数据目录不是工具目录的 data（用户早就改过数据目录）：里面若有 zcode，不是 ZCode
    现在的家（家在工具目录）——不拷去新数据目录，随旧目录一起清掉；工具目录里的家分毫不动。"""
    tool, new = mig["tool"], mig["new"]
    old = tool.parent / "olddata"
    old.mkdir()
    for name in ("harness_uploads", "files", "cmdlib.json", "claude_harness.json"):
        shutil.move(str(tool / name), str(old / name))
    _zcode_home(old)                                # 旧物：不是现在的家，带「密钥」
    home = _zcode_home(tool)                        # 现在的家
    before = _snapshot(home)
    for mod, attr, val in ((DR, "DATA_DIR", str(old)), (S, "STATE_DIR", str(old)),
                           (st, "DATA_DIR", str(old)), (st, "STATE_DIR", str(old)),
                           (st, "LOG_DIR", str(old / "logs")),
                           (st, "CMD_LIB_FILE", str(old / "cmdlib.json"))):
        monkeypatch.setattr(mod, attr, val)
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert "zcode" not in [c["name"] for c in body["copied"]] and not (new / "zcode").exists()
    assert not old.exists(), "旧数据目录连同里面的旧物一起清掉"
    assert _snapshot(home) == before, "工具目录里的家被动了"


def test_a_zcode_already_in_the_target_is_left_alone(mig):
    """新目录里原本就有一个叫 zcode 的文件夹（用户选了个以前用过的目录）：迁移不往里写、
    也不删它——迁移对目标只合并不删，ZCode 的家在工具目录，用不到它。"""
    tool, new = mig["tool"], mig["new"]
    (new / "zcode").mkdir(parents=True)
    (new / "zcode" / "keep.txt").write_text("k", encoding="utf-8")
    _zcode_home(tool)
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert sorted(os.listdir(new / "zcode")) == ["keep.txt"]
    assert (new / "zcode" / "keep.txt").read_text(encoding="utf-8") == "k"
    assert (tool / "zcode" / "sessions" / "s1" / "db.sqlite").is_file()


def test_writes_into_the_zcode_home_during_the_migration_stay_there(mig, monkeypatch):
    """迁移进行时活着的会话还在往 ZCode 的家里写（会话库、调用轨迹）：窗口内新写进去的
    文件不会被当成「窗口内新写入」补拷去新目录，也留在工具目录没有被删。"""
    tool, new = mig["tool"], mig["new"]
    _zcode_home(tool)
    real_copy = DR._mig_copy_atomic
    written = []

    def copy_while_a_session_writes(sf, df):
        real_copy(sf, df)
        if not written:                     # 首轮拷贝进行中：会话往家里落了一个新文件
            late = tool / "zcode" / "storage" / "cli" / "rollout" / "model-io-s2.jsonl"
            late.parent.mkdir(parents=True, exist_ok=True)
            late.write_bytes(b'{"written": "during the migration"}')
            written.append(late)
    monkeypatch.setattr(DR, "_mig_copy_atomic", copy_while_a_session_writes)
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True and written, body
    assert written[0].is_file() and not (new / "zcode").exists()


def test_the_migration_listing_leaves_out_what_stays_home(tmp_path):
    """清单函数直测：列全部子目录，只去掉可重建的与不随迁的；目录读不了时退回写死的那几个
    （里面本来就没有 zcode）。"""
    root = tmp_path / "data"
    for d in ("zcode", "nav", "files", "logs"):
        (root / d).mkdir(parents=True)
    (root / "zcode" / "sessions").mkdir()
    (root / "cmdlib.json").write_text("[]", encoding="utf-8")
    assert DR._migrate_subdirs(str(root)) == ["files", "logs"]
    assert DR._migrate_subdirs(str(tmp_path / "no-such")) == [
        "logs", "files", "skill_zh", "skill_cache", "skill_exports"]
    assert DR._migrate_root_files(str(root)) == ["cmdlib.json"]


# ---------------------------------------------------------------------
# 数据目录不能与工具目录的 data 套在一起：工具目录本身、它的上级、data 里面的子目录。
# 套在一起时迁移会把工具目录的 data（config.json、ZCode 的家）当成「可迁、可删的数据」
# ---------------------------------------------------------------------

def _point_globals_to(monkeypatch, old, cmdlib):
    """把迁移读写的那几个全局指到 old——「数据目录被设成了它」的现场。"""
    for mod, attr, val in ((DR, "DATA_DIR", str(old)), (S, "STATE_DIR", str(old)),
                           (st, "DATA_DIR", str(old)), (st, "STATE_DIR", str(old)),
                           (st, "LOG_DIR", str(old / "logs")), (st, "CMD_LIB_FILE", str(cmdlib))):
        monkeypatch.setattr(mod, attr, val)


_OVERLAP_WHERES = ("tool", "parent", "inside")     # 数据目录 = 工具目录 / 它的上一级 / 工具目录 data 里的子目录


def _overlapping_layout(mig, monkeypatch, where):
    """把现场摆成「数据目录与工具目录的 data 套在一起」，返回 (旧数据目录, 工具目录的 data)。
    工具目录摆在 <沙箱>\\outer\\app：夹具建好的 config.json、data_backup 挪进它的 data，ZCode 的
    家也摆在那里；数据文件（files、harness_uploads、cmdlib.json、claude_harness.json）摆进旧数据
    目录。迁移目标仍是夹具的 new，在旧数据目录之外。"""
    tool0, new = mig["tool"], mig["new"]
    app = new.parent / "outer" / "app"
    tool = app / "data"
    tool.mkdir(parents=True)
    for name in ("config.json", "data_backup"):
        shutil.move(str(tool0 / name), str(tool / name))
    _zcode_home(tool)
    old = {"tool": app, "parent": app.parent, "inside": tool / "zcode"}[where]
    old.mkdir(parents=True, exist_ok=True)
    for name in ("files", "harness_uploads", "cmdlib.json", "claude_harness.json"):
        shutil.move(str(tool0 / name), str(old / name))
    for attr, val in (("TOOL_DATA_DIR", str(tool)), ("CONFIG_FILE", str(tool / "config.json")),
                      ("CONFIG_BACKUP_FILE", str(tool / "data_backup" / "config.json"))):
        monkeypatch.setattr(st, attr, val)
    _point_globals_to(monkeypatch, old, old / "cmdlib.json")
    return old, tool


def _data_of(old):
    """旧数据目录里那几样数据文件还在不在（「一个字没动」只看这几样与整棵工具目录 data）。"""
    return [(old / "files" / "n.md").is_file(), (old / "harness_uploads" / "a.png").is_file(),
            (old / "cmdlib.json").is_file(), (old / "claude_harness.json").is_file()]


def test_the_tool_dir_its_parent_and_its_data_subdirs_are_refused_as_a_target(mig, monkeypatch):
    """数据目录在别处时，把工具目录本身、它的上级（含盘符根）、工具目录 data 里的子目录选作目标：
    预检拒，迁移入口也拒（接口可以不经预检直接调）——不拷、不切换、目标都不建出来。
    等于工具目录 data 的目标照旧放行：迁回默认是允许的（对照，真迁一次）。"""
    tool, new = mig["tool"], mig["new"]
    elsewhere = tool.parent / "elsewhere"
    elsewhere.mkdir()
    for name in ("files", "harness_uploads", "cmdlib.json", "claude_harness.json"):
        shutil.move(str(tool / name), str(elsewhere / name))
    _point_globals_to(monkeypatch, elsewhere, elsewhere / "cmdlib.json")
    _zcode_home(tool)
    before, home_before = _snapshot(tool), _snapshot(tool / "zcode")
    c = S.app.test_client()
    for bad in (tool.parent, tool.parent.parent, tool / "zcode", tool / "not-built-yet"):
        rv = c.post("/api/data_dir/check", json={"dir": str(bad)})
        assert rv.status_code == 400 and "工具目录" in rv.get_json()["err"], (bad, rv.get_json())
        rv = c.post("/api/data_dir/migrate", json={"dir": str(bad)})
        body = rv.get_json()
        assert rv.status_code == 400 and body["ok"] is False and body["deleted"] is False, body
        assert "工具目录" in body["err"]
    assert not (tool / "not-built-yet").exists() and not new.exists(), "拒在建目标目录之前"
    # 盘符根是工具目录的上级（只走预检：万一判据失效，迁移入口会真往盘符根里拷）
    root = os.path.splitdrive(str(tool))[0] + os.sep
    rv = c.post("/api/data_dir/check", json={"dir": root})
    assert rv.status_code == 400 and "工具目录" in rv.get_json()["err"], rv.get_json()
    assert st.DATA_DIR == str(elsewhere) and DR.DATA_DIR == str(elsewhere)      # 没切换
    assert _snapshot(tool) == before and _data_of(elsewhere) == [True] * 4
    # 对照：目标就是工具目录的 data（迁回默认）放行，而且真能迁
    rv = c.post("/api/data_dir/check", json={"dir": str(tool)})
    assert rv.status_code == 200 and rv.get_json()["ok"] is True, rv.get_json()
    code, body = _migrate(tool)
    assert code == 200 and body["ok"] is True and body["deleted"] is True, body
    assert st.DATA_DIR == str(tool) and (tool / "files" / "n.md").is_file() and not elsewhere.exists()
    assert _snapshot(tool / "zcode") == home_before and (tool / "config.json").exists()


@pytest.mark.parametrize("where", _OVERLAP_WHERES)
def test_migrating_away_from_a_data_dir_overlapping_the_tool_data_is_refused(mig, monkeypatch, where):
    """数据目录被设成了工具目录本身、它的上级，或工具目录 data 里面的子目录（手改 config 进去的
    现场）：预检拒；迁移入口在拷任何东西之前就拒——config.json、ZCode 的家（会话库、带密钥的
    provider 配置）一个字不拷、不删、不切换。"""
    old, tool = _overlapping_layout(mig, monkeypatch, where)
    new = mig["new"]
    before = _snapshot(tool)
    assert before != _snapshot(old), "比对函数分得清不同的树"
    c = S.app.test_client()
    rv = c.post("/api/data_dir/check", json={"dir": str(new)})
    assert rv.status_code == 400 and "工具目录" in rv.get_json()["err"], rv.get_json()
    rv = c.post("/api/data_dir/migrate", json={"dir": str(new)})
    body = rv.get_json()
    assert rv.status_code == 400 and body["ok"] is False and body["deleted"] is False, body
    assert "工具目录" in body["err"] and str(old) in body["err"], body
    assert not new.exists(), "拒在拷之前：目标目录都没建出来"
    assert st.DATA_DIR == str(old) and DR.DATA_DIR == str(old) and old.exists()
    assert _snapshot(tool) == before, "工具目录的 data（config.json、ZCode 的家）被动了"
    assert _data_of(old) == [True] * 4 and (tool / "config.json").exists()


def test_the_final_check_alone_still_refuses_to_delete_the_tool_dir(mig, monkeypatch):
    """纵深：入口那一条被绕过时（这里把入口判据换成放行），rmtree 前的终检自己也要拦住——不切换、
    不删旧目录；拷贝清单里本来就没有套着工具目录 data 的那一层，别的数据照拷（对照）。"""
    old, tool = _overlapping_layout(mig, monkeypatch, "tool")
    new = mig["new"]
    before = _snapshot(tool)
    monkeypatch.setattr(DR, "_migrate_entry_err", lambda src, target: None)
    rv = S.app.test_client().post("/api/data_dir/migrate", json={"dir": str(new)})
    body = rv.get_json()
    assert rv.status_code == 500 and body["ok"] is False and body["deleted"] is False, body
    assert "安全校验未通过" in body["err"]
    assert st.DATA_DIR == str(old) and old.exists()
    assert _snapshot(tool) == before
    assert (new / "files" / "n.md").is_file(), "别的数据照拷——证明复制阶段真的跑过"
    assert not (new / "data").exists() and not (new / "zcode").exists()


@pytest.mark.parametrize("where", ["parent", "tool"])
def test_the_listing_skips_the_layer_that_holds_the_tool_data(mig, monkeypatch, where):
    """拷贝清单直测：数据目录是工具目录的上一级时不列 app（它套着工具目录的 data），就是工具目录时
    不列 data（它就是工具目录的 data）；别的子目录照列。"""
    old, tool = _overlapping_layout(mig, monkeypatch, where)
    assert DR._migrate_subdirs(str(old)) == ["files", "harness_uploads"]


@pytest.mark.parametrize("where", _OVERLAP_WHERES)
def test_removing_an_old_dir_that_overlaps_the_tool_data_is_refused_by_the_remover_itself(mig, monkeypatch,
                                                                                          where):
    """纵深：清旧目录的函数自己再核一次——别处以后直接调它，也不会把工具目录（或工具目录 data
    里面的子目录）删掉，返回 False；与工具目录无关的旧目录照删、返回 True（对照）。"""
    old, tool = _overlapping_layout(mig, monkeypatch, where)
    before = _snapshot(tool)
    assert DR._remove_old_data_dir(str(old)) is False and old.exists()
    assert _snapshot(tool) == before and _data_of(old) == [True] * 4
    plain = mig["new"] / "plain_old"
    plain.mkdir(parents=True)
    (plain / "x.txt").write_text("x", encoding="utf-8")
    assert DR._remove_old_data_dir(str(plain)) is True and not plain.exists()


def test_what_counts_as_overlapping_the_tool_data(mig, tmp_path):
    """判据本身：上级（工具目录、盘符根）与下级（data 里的子目录）都算；等于它不算——迁回默认
    是允许的；与工具目录无关的目录不算。盘符根自带结尾分隔符，按「拼一个分隔符再比前缀」会漏。"""
    tool, new = mig["tool"], mig["new"]
    root = os.path.splitdrive(str(tmp_path))[0] + os.sep
    a = tmp_path / "a"
    assert DR._is_ancestor(root, str(tmp_path)) and DR._is_ancestor(str(a), str(a / "b"))
    assert not DR._is_ancestor(str(a), str(tmp_path / "ab")) and not DR._is_ancestor(str(a), str(a))
    assert DR._overlaps_tool_data(root) and DR._overlaps_tool_data(str(tool.parent))
    assert DR._overlaps_tool_data(str(tool / "zcode"))
    assert not DR._overlaps_tool_data(str(tool)) and not DR._overlaps_tool_data(str(new))


def test_the_migrate_entry_still_refuses_what_it_refused_before(tmp_path, monkeypatch):
    """入口判据搬进 _migrate_entry_err 之后原样生效：与当前目录相同、互相嵌套、建不出来；
    放行时目标顺手建出来。这里工具目录的 data 摆在与当前数据目录、目标都无关的地方。"""
    cur = tmp_path / "a" / "cur"                 # 当前数据目录
    cur.mkdir(parents=True)
    far = tmp_path / "far" / "data"              # 工具目录的 data
    far.mkdir(parents=True)
    monkeypatch.setattr(st, "TOOL_DATA_DIR", str(far))
    assert DR._migrate_entry_err(str(cur), str(cur)) == "目标与当前目录相同"
    assert "互相嵌套" in DR._migrate_entry_err(str(cur), str(cur / "sub"))
    assert "互相嵌套" in DR._migrate_entry_err(str(cur), str(tmp_path / "a"))
    afile = tmp_path / "afile"
    afile.write_text("x", encoding="utf-8")
    assert "无法创建目录" in DR._migrate_entry_err(str(cur), str(afile))
    fresh = tmp_path / "not-built-yet" / "deep"
    assert DR._migrate_entry_err(str(cur), str(fresh)) is None and fresh.is_dir()


# ---------------------------------------------------------------------
# 盘符根不能当数据目录；没拷成的文件、不认识的条目还在旧目录里时旧目录删不得；
# 目标里已经有不是本工程的东西时不迁进去。
# 根因是同一对：迁移对「不是本工程专属的目录」也做「列出全部子目录拷走、再 rmtree」
# ---------------------------------------------------------------------

def _same_real_path(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _fake_drive_root(monkeypatch, root):
    """把沙箱里的一个目录当成「盘符根」：判据函数包一层，认它，其余照旧。
    真的盘符根不能拿来测——测的就是别往里写、别删它。"""
    real = DR._is_drive_root
    monkeypatch.setattr(DR, "_is_drive_root", lambda p: _same_real_path(p, root) or real(p))


def _user_stuff(root):
    """用户自己的东西：几个文件夹、散放的文档与图片。返回相对路径 → 内容。"""
    stuff = {"照片/a.jpg": b"JPG", "文档/说明.docx": b"DOCX", "程序/setup.exe": b"EXE",
             "预算.xlsx": b"XLSX", "mm_probe.png": b"PNG"}
    for rel, body in stuff.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body)
    return stuff


def _data_in(tool, where):
    """把夹具建好的数据（files、harness_uploads、cmdlib.json、claude_harness.json）挪进 where，
    并把迁移读写的那几个全局指过去。"""
    where.mkdir(parents=True, exist_ok=True)
    for name in ("files", "harness_uploads", "cmdlib.json", "claude_harness.json"):
        shutil.move(str(tool / name), str(where / name))
    return where


def test_a_drive_root_cannot_be_the_data_dir_on_either_side(mig, monkeypatch, tmp_path):
    """数据目录在另一块盘的盘符根上（工具不在那块盘）：预检拒，迁移入口在拷任何东西之前拒——
    整个盘的顶层文件夹一个不拷、一个不动，目标目录都不建出来。反过来把盘符根选作目标也一样拒。"""
    tool, new = mig["tool"], mig["new"]
    drive = _data_in(tool, tmp_path / "E-drive")          # 冒充另一块盘的盘符根
    _user_stuff(drive)
    _point_globals_to(monkeypatch, drive, drive / "cmdlib.json")
    _fake_drive_root(monkeypatch, drive)
    before = _snapshot(drive)
    c = S.app.test_client()
    rv = c.post("/api/data_dir/check", json={"dir": str(new)})
    assert rv.status_code == 400 and "盘符根" in rv.get_json()["err"], rv.get_json()
    code, body = _migrate(new)
    assert code == 400 and body["ok"] is False and body["deleted"] is False, body
    assert "盘符根" in body["err"] and str(drive) in body["err"]
    assert not new.exists() and _snapshot(drive) == before
    assert st.DATA_DIR == str(drive) and DR.DATA_DIR == str(drive)      # 没切换
    # 目标是盘符根：数据在别处时也不许迁进去
    elsewhere = _data_in(drive, tool.parent / "elsewhere")
    _point_globals_to(monkeypatch, elsewhere, elsewhere / "cmdlib.json")
    other = tmp_path / "F-drive"
    other.mkdir()
    stuff = _user_stuff(other)
    _fake_drive_root(monkeypatch, other)
    before = _snapshot(other)
    rv = c.post("/api/data_dir/check", json={"dir": str(other)})
    assert rv.status_code == 400 and "盘符根" in rv.get_json()["err"], rv.get_json()
    code, body = _migrate(other)
    assert code == 400 and body["ok"] is False and "盘符根" in body["err"], body
    assert _snapshot(other) == before and sorted(stuff) == sorted(
        str(p.relative_to(other)).replace("\\", "/") for p in other.rglob("*") if p.is_file())
    assert st.DATA_DIR == str(elsewhere)


def test_the_final_check_and_the_remover_each_refuse_a_drive_root_on_their_own(mig, monkeypatch, tmp_path):
    """纵深：入口那一条被绕过时（这里把入口判据换成放行），rmtree 前的终检自己拦住盘符根——
    不切换、不删；直接调清旧目录的函数，它自己也返回 False、一个字不动。普通旧目录照删（对照）。"""
    tool, new = mig["tool"], mig["new"]
    drive = _data_in(tool, tmp_path / "E-drive")
    _user_stuff(drive)
    _point_globals_to(monkeypatch, drive, drive / "cmdlib.json")
    _fake_drive_root(monkeypatch, drive)
    before = _snapshot(drive)
    monkeypatch.setattr(DR, "_migrate_entry_err", lambda src, target: None)
    rv = S.app.test_client().post("/api/data_dir/migrate", json={"dir": str(new)})
    body = rv.get_json()
    assert rv.status_code == 500 and body["ok"] is False and body["deleted"] is False, body
    assert "安全校验未通过" in body["err"] and st.DATA_DIR == str(drive)
    assert _snapshot(drive) == before, "盘符根上的东西被动了"
    assert DR._remove_old_data_dir(str(drive)) is False and _snapshot(drive) == before
    plain = new / "plain_old"
    plain.mkdir(parents=True)
    (plain / "x.txt").write_text("x", encoding="utf-8")
    assert DR._remove_old_data_dir(str(plain)) is True and not plain.exists()


def test_files_that_could_not_be_copied_keep_the_old_dir_and_are_named(mig, monkeypatch):
    """非严格子目录里有文件拷不过去：迁移照常完成（尽力复制），但旧目录整个留着——拷不过去的
    不能靠 rmtree 来「处理」；返回里逐个点名。"""
    tool, new = mig["tool"], mig["new"]
    (tool / "misc").mkdir()
    (tool / "misc" / "ok.txt").write_text("o", encoding="utf-8")
    (tool / "misc" / "locked.bin").write_bytes(b"L")
    real_copy = DR._mig_copy_atomic

    def flaky_copy(sf, df):
        if str(sf).endswith("locked.bin"):
            raise PermissionError("模拟：被占用")
        return real_copy(sf, df)
    monkeypatch.setattr(DR, "_mig_copy_atomic", flaky_copy)
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert (new / "misc" / "ok.txt").is_file() and st.DATA_DIR == str(new)       # 迁移照常完成
    assert body["deleted"] is False and "没能复制" in body["note"]
    assert body["not_copied"] == [os.path.join("misc", "locked.bin")]
    assert body["not_copied_total"] == 1
    assert next(c for c in body["copied"] if c["name"] == "misc")["skipped"] == 1     # 老的「跳过」计数照旧
    assert (tool / "misc" / "locked.bin").is_file() and (tool / "files" / "n.md").is_file(), "旧目录整个留着"


def test_a_root_file_that_could_not_be_copied_keeps_the_old_dir(mig, monkeypatch):
    """根级的非严格文件（日志一类）拷不过去：同样记账，旧目录不删。"""
    tool, new = mig["tool"], mig["new"]
    (tool / "server.log").write_text("x", encoding="utf-8")
    real_copy = DR._mig_copy_atomic

    def flaky_copy(sf, df):
        if str(sf).endswith("server.log"):
            raise PermissionError("模拟：正被写着")
        return real_copy(sf, df)
    monkeypatch.setattr(DR, "_mig_copy_atomic", flaky_copy)
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert body["deleted"] is False and body["not_copied"] == ["server.log"]
    assert (tool / "server.log").is_file() and st.DATA_DIR == str(new)


def test_a_file_changed_during_the_migration_whose_follow_up_copy_failed_is_kept(mig, monkeypatch):
    """尾差补拷：窗口内被改动的文件补拷失败也要记账——新目录里是旧内容，当前内容只在旧目录里。
    （以前这一处是静默容忍，然后照删旧目录。）"""
    tool, new = mig["tool"], mig["new"]
    (tool / "misc").mkdir()
    (tool / "misc" / "live.bin").write_bytes(b"v1")
    real_copy = DR._mig_copy_atomic
    copies = []

    def copy_while_a_session_writes(sf, df):
        if str(sf).endswith("live.bin"):
            copies.append(1)
            if len(copies) > 1:                  # 首轮那一次放行，之后的补拷都被占用
                raise PermissionError("模拟：补拷时被占用")
        real_copy(sf, df)
        if str(sf).endswith("cmdlib.json"):      # 首轮拷到根级文件时（子目录都已拷完），会话又写了一笔
            with open(tool / "misc" / "live.bin", "ab") as f:
                f.write(b"-v2")
    monkeypatch.setattr(DR, "_mig_copy_atomic", copy_while_a_session_writes)
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True and len(copies) == 2, body
    assert (new / "misc" / "live.bin").read_bytes() == b"v1"                    # 新目录里是旧内容
    assert (tool / "misc" / "live.bin").read_bytes() == b"v1-v2" and body["deleted"] is False
    assert body["not_copied"] == [os.path.join("misc", "live.bin")]


def test_a_target_that_already_holds_things_that_are_not_the_tool_s_is_refused(mig, monkeypatch, tmp_path):
    """目标目录里已经有不是本工程数据的东西（用户自己的文件夹、文档、图片）：预检拒、入口拒，
    一样不写进去。空目录、只放本工程东西的目录（以前用过的数据目录）照旧放行。"""
    tool, new = mig["tool"], mig["new"]
    elsewhere = _data_in(tool, tool.parent / "elsewhere")
    _point_globals_to(monkeypatch, elsewhere, elsewhere / "cmdlib.json")
    c = S.app.test_client()
    personal = tmp_path / "personal"
    _user_stuff(personal)
    before = _snapshot(personal)
    rv = c.post("/api/data_dir/check", json={"dir": str(personal)})
    assert rv.status_code == 400 and "不是本工程" in rv.get_json()["err"], rv.get_json()
    code, body = _migrate(personal)
    assert code == 400 and body["ok"] is False and "不是本工程" in body["err"], body
    assert _snapshot(personal) == before and st.DATA_DIR == str(elsewhere)
    # 只有散放的文档 / 图片也一样
    loose = tmp_path / "loose"
    loose.mkdir()
    (loose / "预算.xlsx").write_bytes(b"X")
    rv = c.post("/api/data_dir/check", json={"dir": str(loose)})
    assert rv.status_code == 400 and "不是本工程" in rv.get_json()["err"], rv.get_json()
    # 只放本工程东西的目录（以前用过的数据目录）与空目录：放行
    used = tmp_path / "used"
    (used / "harness_uploads").mkdir(parents=True)
    (used / "claude_harness.json").write_text("{}", encoding="utf-8")
    (used / "boot_error.log.seen").write_text("", encoding="utf-8")
    empty = tmp_path / "empty"
    empty.mkdir()
    for ok_target in (used, empty):
        rv = c.post("/api/data_dir/check", json={"dir": str(ok_target)})
        assert rv.status_code == 200 and rv.get_json()["ok"] is True, (ok_target, rv.get_json())


def test_an_old_dir_that_holds_things_that_are_not_the_tool_s_is_not_deleted(mig, monkeypatch, tmp_path):
    """旧目录里有不是本工程的条目（用户把自己的文件夹设成了数据目录的现场）：迁移照常完成，
    旧目录整个留着——删不得；返回里点名。用户自己的东西分毫不动。"""
    tool, new = mig["tool"], mig["new"]
    elsewhere = _data_in(tool, tmp_path / "personal")
    _user_stuff(elsewhere)
    _point_globals_to(monkeypatch, elsewhere, elsewhere / "cmdlib.json")
    theirs = _snapshot(elsewhere / "照片")
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True and st.DATA_DIR == str(new), body
    assert body["deleted"] is False and body["foreign"] == sorted(["照片", "文档", "程序", "预算.xlsx", "mm_probe.png"])
    assert body["foreign_total"] == 5 and "不是本工程" in body["note"]
    assert elsewhere.exists() and _snapshot(elsewhere / "照片") == theirs
    assert (new / "files" / "n.md").is_file(), "本工程的数据照常迁走"


def test_what_counts_as_the_tool_s_own_entry(tmp_path):
    """认法直测：目录只认本工程自己会建的那几个名字；根级文件按首段扩展名认（配置、日志、证书一类）；
    用户自己的文件夹、文档、图片、没有扩展名的文件都算「不是本工程的」。这一次迁移自己要写进去
    的名字（从旧目录带过来的）也认；目录读不了返回空。"""
    root = tmp_path / "d"
    (root / "logs").mkdir(parents=True)
    assert DR._foreign_entries(str(root)) == []
    for d in ("files", "webview_cache", "vcs_tmp", "harness_ask", "zcode"):
        (root / d).mkdir()
    for f in ("cmdlib.json", "claude_profiles.json.bak-e-20261206", "boot_error.log.seen",
              "claude_worker.heartbeat", "hiklink_bot.lock", "web_h2_key.pem", "config.json"):
        (root / f).write_text("x", encoding="utf-8")
    assert DR._foreign_entries(str(root)) == []
    _user_stuff(root)
    (root / "README").write_text("r", encoding="utf-8")
    assert DR._foreign_entries(str(root)) == sorted(["照片", "文档", "程序", "预算.xlsx", "mm_probe.png", "README"])
    assert "照片" not in DR._foreign_entries(str(root), known=["照片"])
    assert DR._foreign_entries(str(tmp_path / "no-such")) == []
    drive = os.path.splitdrive(str(tmp_path))[0] + os.sep
    assert DR._is_drive_root(drive) and not DR._is_drive_root(str(tmp_path))
    assert not DR._is_drive_root(drive + "x") and not DR._is_drive_root(str(tmp_path / "a" / "b"))


def _data_dir_literals(src_root):
    """扫 src_root 下全部 .py：os.path.join(<底>, "<名字>", …) 里 <底> 是 DATA_DIR / STATE_DIR /
    LOG_DIR / DEFAULT_LOG_DIR / CMD_LIB_FILE（含 st. / _st. 前缀与 from-import 的别名）时，返回
    「相对路径:行号:名字」。解析失败直接抛——不许静默跳过。"""
    import ast
    root = os.path.abspath(src_root.rstrip("/\\"))
    bases = {"DATA_DIR", "STATE_DIR", "LOG_DIR", "DEFAULT_LOG_DIR", "CMD_LIB_FILE"}
    out = []
    for dp, _dn, fn in os.walk(root):
        for f in sorted(fn):
            if not f.endswith(".py"):
                continue
            full = os.path.join(dp, f)
            with open(full, encoding="utf-8-sig") as fh:
                tree = ast.parse(fh.read(), filename=full)
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "join" and node.args):
                    continue
                first = node.args[0]
                base = first.id if isinstance(first, ast.Name) else (
                    first.attr if isinstance(first, ast.Attribute) else None)
                lit = node.args[1] if len(node.args) > 1 else None
                if base in bases and isinstance(lit, ast.Constant) and isinstance(lit.value, str) and lit.value:
                    out.append("%s:%d:%s" % (os.path.relpath(full, root).replace("\\", "/"), node.lineno, lit.value))
    return sorted(out)


def test_every_data_dir_entry_the_code_builds_is_recognized():
    """静态守卫：代码里往数据目录下拼的路径，第一段名字都得是「认得出来的本工程条目」——目录名在
    _TOOL_DATA_DIRS 里，或文件名像本工程写的。新加一种数据条目不登记，迁移就会把它当成
    「不是本工程的」：迁不进放着它的目标目录，或旧目录因此删不掉。"""
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
    unknown = [hit for hit in _data_dir_literals(src)
               if hit.split(":", 2)[2] not in DR._TOOL_DATA_DIRS
               and not DR._is_tool_file_name(hit.split(":", 2)[2])]
    assert unknown == [], ("这些数据目录条目没被认出来（登记进 data_routes 的 _TOOL_DATA_DIRS，"
                           "或确认它像本工程写的文件）：\n  " + "\n  ".join(unknown))
    # 守卫自己得先看见东西：现存的拼接点不止一处，且认得出的不报
    hits = _data_dir_literals(src)
    assert len(hits) > 20 and any(h.endswith(":logs") for h in hits)


def test_the_entry_guard_catches_an_unregistered_name(tmp_path):
    """对照：守卫对没登记的名字要报，对认得出的（目录名在册、文件名像本工程写的）不报，
    对不是拼在数据目录下的不管。"""
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text(
        "import os\n"
        "from src.app_state import DATA_DIR, STATE_DIR\n"
        "import src.app_state as st\n"
        "A = os.path.join(DATA_DIR, 'logs', 'idx')\n"
        "B = os.path.join(st.STATE_DIR, 'harness_ask')\n"
        "C = os.path.join(STATE_DIR, 'cmdlib.json')\n"
        "D = os.path.join(st.HOME_DIR, 'endpoint.json')\n"
        "E = os.path.join(DATA_DIR, name)\n"
        "F = os.path.join(DATA_DIR, 'my_new_thing', 'x.bin')\n", encoding="utf-8")
    hits = _data_dir_literals(str(src))
    assert hits == ["a.py:4:logs", "a.py:5:harness_ask", "a.py:6:cmdlib.json", "a.py:9:my_new_thing"]
    bad = [h for h in hits if h.split(":", 2)[2] not in DR._TOOL_DATA_DIRS
           and not DR._is_tool_file_name(h.split(":", 2)[2])]
    assert bad == ["a.py:9:my_new_thing"]


# ---------------------------------------------------------------------
# 启动拒收：手改 config.json 的 data_dir 进到盘符根 / 与工具目录的 data 套在一起的现场。
# 启动时不认它、回到默认目录；判据与迁移同一份（实现在 app_state）。这是导入期就定下来的事，
# 所以除了进程内直调，还要在子进程里真导入一遍。
# ---------------------------------------------------------------------

def _resolve_as(monkeypatch, cfg, tool):
    """摆出启动那一刻的输入（config 内容、工具目录的 data），返回 (定下来的数据目录, 被拒现场)。"""
    monkeypatch.setattr(st, "TOOL_DATA_DIR", str(tool))
    monkeypatch.setattr(st, "_HOME_CFG", cfg)
    monkeypatch.setattr(st, "DATA_DIR_REJECTED", None)
    return st._resolve_data_dir(), st.DATA_DIR_REJECTED


def test_a_configured_data_dir_that_is_a_drive_root_or_overlaps_the_tool_data_is_refused_at_startup(
        mig, monkeypatch, tmp_path):
    """config 记的 data_dir 是盘符根、工具目录的上一级、工具目录 data 里的子目录：启动不认它，
    回到默认目录，并留下「拒了谁、为什么、怎么改」。目录存在且独立 → 照旧用它；目录不存在、
    空白、不是字符串 → 回默认但不算拒收（原行为）；等于工具目录 data 的也不算拒收。"""
    tool = mig["tool"]
    root = os.path.splitdrive(str(tmp_path))[0] + os.sep      # 真的盘符根：只拿路径比一比，不往里写
    for bad, why in ((root, "drive_root"), (tool.parent, "overlaps_tool_data"),
                     (tool / "data_backup", "overlaps_tool_data")):
        got, rejected = _resolve_as(monkeypatch, {"data_dir": str(bad)}, tool)
        assert got == str(tool), (bad, got)
        assert rejected and rejected["dir"] == os.path.abspath(str(bad)) and rejected["why"] == why, rejected
        assert str(bad) in rejected["msg"] and "没有认它" in rejected["msg"], rejected
        assert str(tool) in rejected["msg"] and "独立的数据目录" in rejected["msg"], rejected
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for cfg, want in (({"data_dir": str(elsewhere)}, str(elsewhere)), ({"data_dir": str(tool)}, str(tool)),
                      ({"data_dir": str(tmp_path / "unplugged")}, str(tool)), ({"data_dir": ""}, str(tool)),
                      ({"data_dir": None}, str(tool)), ({"data_dir": 5}, str(tool)), ({}, str(tool))):
        got, rejected = _resolve_as(monkeypatch, cfg, tool)
        assert got == want and rejected is None, (cfg, got, rejected)


def test_a_log_dir_inside_the_refused_data_dir_is_not_used_either(mig, monkeypatch):
    """config 的 log_dir 落在被拒收的数据目录里面（迁移时它本来就设成 <数据目录>\\logs）：不认，
    回到 <默认数据目录>\\logs。别处自定义的 log_dir 照旧用，没有就用默认；数据目录没被拒时，
    log_dir 的老行为一字不变。"""
    monkeypatch.delenv("SERIAL_LOG_DIR", raising=False)
    tool, bad = mig["tool"], mig["tool"].parent
    inside = str(bad / "logs")
    got, rejected = _resolve_as(monkeypatch, {"data_dir": str(bad), "log_dir": inside}, tool)
    assert got == str(tool) and rejected, (got, rejected)
    assert st._resolve_log_dir({"log_dir": inside}) == st.DEFAULT_LOG_DIR
    assert st._resolve_log_dir({"log_dir": str(bad)}) == st.DEFAULT_LOG_DIR       # 就是它本身
    assert st._resolve_log_dir({}) == st.DEFAULT_LOG_DIR
    elsewhere = str(bad.parent / "mylogs")
    assert st._resolve_log_dir({"log_dir": elsewhere}) == elsewhere               # 别处的照旧
    _resolve_as(monkeypatch, {"data_dir": str(tool / "files")}, tool)             # 数据目录没被拒
    assert st._resolve_log_dir({"log_dir": inside}) == inside


def _inside(path, root):
    """path 在 root 里面（或就是它）：两边都取真实路径、忽略大小写；同前缀的兄弟目录不算。"""
    p = os.path.normcase(os.path.realpath(path))
    r = os.path.normcase(os.path.realpath(root))
    return p == r or p.startswith(r + os.sep)


_STARTUP_PROBE = r'''
import json, os, sys, tempfile
sys.path.insert(0, %(root)r)
import src.app_state as st
print(json.dumps({
    "state_dir": os.environ.get("FC_STATE_DIR"), "tmpdir": tempfile.gettempdir(),
    "data_dir": st.DATA_DIR, "tool_data_dir": st.TOOL_DATA_DIR, "home_dir": st.HOME_DIR,
    "config_file": st.CONFIG_FILE, "log_dir": st.LOG_DIR,
    "user_home": os.path.expanduser("~"), "rejected": st.DATA_DIR_REJECTED}))
'''


def _boot_with_config(tmp_path, cfg):
    """沙箱里摆一个工具目录的 data（FC_STATE_DIR 指进去：config、data、锚点全在里面），写好
    config，起一个真的子进程导入 app_state，把它自己看到的路径报回来。返回 (自报, 工具目录的 data)。"""
    state = tmp_path / "state"
    tool = state / "data"
    tool.mkdir(parents=True, exist_ok=True)
    (tool / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k not in ("FC_STATE_DIR", "TMPDIR", "TEMP", "TMP", "PYTEST_CURRENT_TEST")}
    env.update({"FC_TEST_CHILD": "1",          # `python -c` 认不出测试身份，血缘标记自己带
                "FC_STATE_DIR": str(state), "USERPROFILE": str(state), "HOME": str(state),
                "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"})
    out = subprocess.run([sys.executable, "-B", "-c", _STARTUP_PROBE % {"root": ROOT}], cwd=str(tmp_path),
                         env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                         timeout=240)
    assert out.returncode == 0, "导入 app_state 就崩了：\n%s\n%s" % (out.stdout[-600:], out.stderr[-1500:])
    return json.loads(out.stdout.strip().splitlines()[-1]), tool


def test_a_bad_data_dir_in_config_boots_on_the_default_dir_without_crashing(tmp_path):
    """端到端：沙箱里的 config.json 记着一个不能当数据目录的 data_dir，真起一个子进程导入
    app_state——导入不崩；数据目录是默认的工具目录 data；config 里的 log_dir 落在里面，也不认；
    被拒的目录一个字没动；进程自己报出来的落盘路径全在沙箱 / 工程测试目录里、不在 C 盘。
    对照：记着独立目录时照旧用它；记着不存在的目录时回默认、不算拒收。盘符根那一头只在进程内
    测——真拿盘符根当数据目录起进程，万一没拒成就是往盘符根里写。"""
    # 比对函数先自检：在里面的认、同前缀的兄弟目录不认
    assert _inside(str(tmp_path / "x"), tmp_path) and not _inside(str(tmp_path) + "x", tmp_path)
    scratch = st._fc_test_scratch_root()
    tool = tmp_path / "state" / "data"
    for bad, why in ((tool / "zcode", "overlaps_tool_data"), (tmp_path / "state", "overlaps_tool_data")):
        bad.mkdir(parents=True, exist_ok=True)
        (bad / "user_file.bin").write_bytes(b"keep")
        before = sorted(p.name for p in bad.iterdir() if p.name != "data")
        got, _ = _boot_with_config(
            tmp_path, {"data_dir": str(bad), "log_dir": str(bad / "logs"), "theme": "dark"})
        for key in ("state_dir", "data_dir", "tool_data_dir", "config_file", "log_dir", "home_dir",
                    "user_home"):
            assert got.get(key) and _inside(got[key], tmp_path), (key, got.get(key))       # 落盘全在沙箱里
        assert got.get("tmpdir") and _inside(got["tmpdir"], scratch), got.get("tmpdir")
        for key, val in got.items():                          # 一处都不在 C 盘
            if key != "rejected":
                assert os.path.splitdrive(os.path.realpath(str(val)))[0].lower() != "c:", (key, val)
        assert got["data_dir"] == str(tool) == got["tool_data_dir"], got
        assert got["log_dir"] == os.path.join(str(tool), "logs"), got
        assert got["rejected"] and got["rejected"]["why"] == why and got["rejected"]["dir"] == str(bad), got
        assert (bad / "user_file.bin").read_bytes() == b"keep", "被拒的目录里的东西被动了"
        assert sorted(p.name for p in bad.iterdir() if p.name != "data") == before
    good = tmp_path / "elsewhere"
    good.mkdir()
    got, tool = _boot_with_config(tmp_path, {"data_dir": str(good)})
    assert got["data_dir"] == str(good) and got["rejected"] is None, got
    got, tool = _boot_with_config(tmp_path, {"data_dir": str(tmp_path / "unplugged")})
    assert got["data_dir"] == str(tool) and got["rejected"] is None, got


def test_the_data_dir_info_carries_the_startup_refusal(mig, monkeypatch):
    """GET /api/data_dir 把启动时被拒的现场原样带出去（导入期的日志没人看得见，迁移面板靠它）；
    没拒收过就没有这个字段；迁移成功之后 config 记下的已经是合法目录，这份现场不再往外带。"""
    c = S.app.test_client()
    assert "rejected_dir" not in c.get("/api/data_dir").get_json()
    refusal = {"dir": "E:\\", "why": "drive_root", "msg": "config.json 里的 data_dir（E:\\）是盘符根……"}
    monkeypatch.setattr(st, "DATA_DIR_REJECTED", refusal)
    assert c.get("/api/data_dir").get_json()["rejected_dir"] == refusal
    code, body = _migrate(mig["new"])
    assert code == 200 and body["ok"] is True, body
    assert "rejected_dir" not in c.get("/api/data_dir").get_json()


def test_only_a_saved_migration_retires_the_startup_refusal(mig, monkeypatch):
    """落 config 那一步两头：保存没成，拒收现场原样留着（config 记的还是那个被拒的目录）；保存成了
    才作废。"""
    refusal = {"dir": "E:\\", "why": "drive_root", "msg": "…"}
    monkeypatch.setattr(st, "DATA_DIR_REJECTED", refusal)
    monkeypatch.setattr(st, "cfg_commit", lambda mutator: (False, "模拟：写不进去"))
    assert DR._commit_new_dirs(str(mig["new"]), str(mig["new"] / "logs")) == (False, "模拟：写不进去")
    assert st.DATA_DIR_REJECTED == refusal
    monkeypatch.setattr(st, "cfg_commit", lambda mutator: (True, None))
    assert DR._commit_new_dirs(str(mig["new"]), str(mig["new"] / "logs")) == (True, None)
    assert st.DATA_DIR_REJECTED is None


# ---------------------------------------------------------------------
# 存储占用分栏：固定在工具目录 data、不随迁移走的（ZCode 的家、config 及备份、data_backup 里的
# config 镜像）算「工具数据空间」，不算「用户数据空间」。面板的「共 X」与 usage 的 user 栏同一口径。
# ---------------------------------------------------------------------

def _bytes(p):
    """一个文件或一棵树的总字节（不在算 0）。"""
    p = str(p)
    if os.path.isfile(p):
        return os.path.getsize(p)
    return sum(sz for sz, _mt in _snapshot(p).values()) if os.path.isdir(p) else 0


def _fresh_usage():
    dh._usage_cache.update(ts=0.0, data=None)
    dh._dir_total_cache.update(key=None, ts=0.0, val=None)
    dh._tool_space_cache.update(key=None, ts=0.0, val=0)


def test_in_the_default_layout_the_zcode_home_is_tool_space_not_user_space(mig):
    """数据目录就是工具目录的 data（默认布局）：面板的「共 X」与 usage 的 user 栏都不数 ZCode 的家、
    config 与它的备份、data_backup 里的 config 镜像；tool 栏数它们；两栏相加等于目录的真实大小。
    data_backup 里别的文件随迁移走，照常算用户数据。"""
    tool = mig["tool"]
    home = _zcode_home(tool)
    (tool / "config.json.bak").write_text("{}", encoding="utf-8")
    whole, home_bytes = _bytes(tool), _bytes(home)
    fixed = (home_bytes + _bytes(tool / "config.json") + _bytes(tool / "config.json.bak")
             + _bytes(tool / "data_backup" / "config.json"))
    assert home_bytes > 0 and fixed < whole and _bytes(tool / "data_backup" / "cred.json") > 0
    _fresh_usage()
    assert dh.data_dir_total() == whole - fixed
    data = dh.usage_stats(force=True)
    assert (data["user"]["path"], data["user"]["bytes"]) == (str(tool), whole - fixed)
    assert (data["tool"]["path"], data["tool"]["bytes"]) == (str(tool), fixed)
    assert data["user"]["bytes"] + data["tool"]["bytes"] == whole
    c = S.app.test_client()
    assert c.get("/api/data_dir").get_json()["dir_total"] == whole - fixed
    usage = c.get("/api/data_dir/usage").get_json()
    assert usage["ok"] and (usage["user"]["bytes"], usage["tool"]["bytes"]) == (whole - fixed, fixed)


def test_after_a_migration_the_zcode_home_is_still_counted_as_tool_space(mig):
    """迁走之后（数据目录在别处）：user 栏只数新数据目录，tool 栏数整个工具目录的 data——以前迁走
    之后 ZCode 的家的占用哪一栏都不算。数据目录里有个同名的 zcode（不是 ZCode 现在的家）时照常算
    用户数据：只有工具目录 data 里的那一个不算。"""
    tool, new = mig["tool"], mig["new"]
    home = _zcode_home(tool)
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    (new / "zcode").mkdir()
    (new / "zcode" / "leftover.bin").write_bytes(b"old stuff")
    assert _bytes(home) > 0, "ZCode 的家应当还在工具目录里"
    _fresh_usage()
    data = dh.usage_stats(force=True)
    assert (data["user"]["path"], data["user"]["bytes"]) == (str(new), _bytes(new))
    assert (data["tool"]["path"], data["tool"]["bytes"]) == (str(tool), _bytes(tool))
    assert data["tool"]["bytes"] >= _bytes(home) > 0
    assert dh.data_dir_total() == _bytes(new)


def test_what_counts_as_staying_home_matches_what_the_migration_leaves_behind(mig):
    """名单只有一份：占用统计认的「固定在工具目录 data」的目录，就是迁移不拷的那些；config 与它的
    备份也算。数据目录在别处时名单为空——那时它们不在数据目录里。"""
    tool, new = mig["tool"], mig["new"]
    _zcode_home(tool)
    (tool / "config.json.bak").write_text("{}", encoding="utf-8")
    (tool / "config.json.bad-abcdef").write_text("{}", encoding="utf-8")
    assert dh._STAY_HOME_NAMES == DR._MIGRATE_STAY
    assert [rel for rel, _p in dh._stay_home(str(tool))] == [
        "config.json", "config.json.bad-abcdef", "config.json.bak", "zcode",
        os.path.join("data_backup", "config.json")]
    for name in ("zcode", "config.json", "config.json.bak", "config.json.bad-abcdef"):
        assert dh._is_stay_home_name(name), name
    for name in ("claude_harness.json", "cmdlib.json", "files", "data_backup", "zcode_sessions",
                 "myconfig.json"):
        assert not dh._is_stay_home_name(name), name
    assert dh._stay_home(str(new)) == [] and dh._stay_home("") == []


def test_dir_size_can_leave_entries_out(tmp_path):
    """算大小的那个函数：跳过一个目录就整棵不数，跳过一个文件只少它一个；同前缀的兄弟目录、同一
    目录里的别的文件不受影响；不传要跳过的东西时行为不变。"""
    root = tmp_path / "d"
    for rel, n in (("zcode/s/db.bin", 500), ("zcode_sessions/x.bin", 7), ("data_backup/config.json", 30),
                   ("data_backup/cred.json", 40), ("config.json", 10), ("other.bin", 60)):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * n)
    skip = [str(root / "zcode"), str(root / "config.json"), str(root / "data_backup" / "config.json")]
    assert dh._dir_size(str(root)) == 647 and dh._dir_size(str(root), []) == 647
    assert dh._dir_size(str(root), skip) == 107            # 只剩 data_backup\\cred.json 与 other.bin
    assert dh._dir_size(str(root), [str(root / "no-such")]) == 647
    assert dh._dir_size(str(tmp_path / "no-dir"), skip) == 0


def test_the_tool_space_is_scanned_much_less_often_than_the_user_space(mig, monkeypatch):
    """工具数据空间单独缓存（ZCode 的家可达 GB 级）：用户数据空间的缓存到期重算时，它不跟着重扫；
    下载落盘后的那次失效也打不穿它（动的只是用户数据空间）；手动清理后两栏一起失效；数据目录迁走
    （换了布局）不吃旧缓存。"""
    tool = mig["tool"]
    _zcode_home(tool)
    scans = []
    real = dh._dir_size

    def counting(root, skip=()):
        scans.append(str(root))
        return real(root, skip)
    monkeypatch.setattr(dh, "_dir_size", counting)

    def scans_of(root):
        return [s for s in scans if s == str(root)]
    _fresh_usage()
    assert dh.usage_stats(force=True)["tool"]["bytes"] > 0
    first = len(scans_of(tool / "zcode"))
    assert first == 1                                    # 默认布局：工具数据空间只深扫 ZCode 的家
    dh._usage_cache.update(ts=0.0, data=None)           # 用户数据空间的缓存到期
    dh.usage_stats()
    assert len(scans_of(tool / "zcode")) == first       # 工具数据空间没有跟着重扫
    users = len(scans_of(tool))                         # 用户数据空间扫的是数据目录本身
    dh.invalidate_usage_cache()                         # 下载落盘、改下载目录之后走的就是这一句
    dh.usage_stats()
    assert len(scans_of(tool)) == users + 1             # 用户数据空间重算了
    assert len(scans_of(tool / "zcode")) == first       # 工具数据空间那份缓存没有被它打穿
    # 手动清理：先把它要清的目录指进沙箱（uploads_dir 取的是 harness 常量，夹具没平移它）
    monkeypatch.setattr(dh, "uploads_dir", lambda: str(tool / "harness_uploads"))
    assert dh.manual_clean("uploads", "all")[0] == 1
    dh.usage_stats()
    assert len(scans_of(tool / "zcode")) == first + 1   # 两栏一起失效
    code, body = _migrate(mig["new"])
    assert code == 200 and body["ok"] is True, body
    before = len(scans_of(tool))
    data = dh.usage_stats(force=True)
    assert data["tool"]["path"] == str(tool) and len(scans_of(tool)) == before + 1   # 迁走后换成数整个工具目录


# ---------------------------------------------------------------------
# 「没拷成不删旧目录」的账要记到目录一级：拷贝期间列不出来的目录、stat 不出来的条目，下面 / 本身
# 一个文件都没被访问，以前被无声跳过，旧目录照删（到删除时占用多半已经放开）。删旧目录前再对一遍账。
# ---------------------------------------------------------------------

def _release_at_restart(monkeypatch, mig, failing):
    """让某个路径在拷贝阶段读不出来，到 worker 重拉那一刻（保存之后、删除之前）放开——审计的现场：
    句柄只在拷贝期间被别的进程独占，到删除时已经放得开。"""
    import src.worker_app as wa
    real_restart = wa.manage_restart

    def restart():
        failing[0] = False
        return real_restart()
    monkeypatch.setattr(wa, "manage_restart", restart)


def _unlistable(monkeypatch, path, failing):
    """os.scandir 对 path 抛「拒绝访问」，直到 failing[0] 变 False；别的路径照常。"""
    real = os.scandir
    want = os.path.normcase(os.path.abspath(str(path)))

    def scandir(p=".", *a, **k):
        if failing[0] and os.path.normcase(os.path.abspath(os.fspath(p))) == want:
            raise PermissionError(13, "模拟：目录被别的进程独占", os.fspath(p))
        return real(p, *a, **k)
    monkeypatch.setattr(os, "scandir", scandir)


def _unstatable(monkeypatch, path, failing):
    """os.stat 对 path 抛「拒绝访问」，直到 failing[0] 变 False；别的路径照常。"""
    real = os.stat
    want = os.path.normcase(os.path.abspath(str(path)))

    def stat(p, *a, **k):
        if failing[0] and not isinstance(p, int) \
                and os.path.normcase(os.path.abspath(os.fspath(p))) == want:
            raise PermissionError(13, "模拟：条目被别的进程独占", os.fspath(p))
        return real(p, *a, **k)
    monkeypatch.setattr(os, "stat", stat)


def test_a_subdir_that_cannot_be_listed_while_copying_keeps_the_old_dir(mig, monkeypatch):
    """拷贝期间某个子目录被别的进程独占着句柄（列不出来）、到删除时才放开：它下面的文件一个都没拷，
    迁移照常完成并切换，但旧目录留着、not_copied 点名那个目录。对照：放开之后列得出来、删得掉——
    要不是记了账，这些文件就随删除没了。"""
    tool, new = mig["tool"], mig["new"]
    locked = tool / "misc" / "locked"
    locked.mkdir(parents=True)
    (locked / "a.log").write_bytes(b"serial data")
    (tool / "misc" / "ok.log").write_bytes(b"o")
    failing = [True]
    _release_at_restart(monkeypatch, mig, failing)
    _unlistable(monkeypatch, locked, failing)
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert body["deleted"] is False and "没能复制" in body["note"], body
    assert body["not_copied"] == [os.path.join("misc", "locked")], body
    assert body["not_copied_total"] == 1, body                    # 三步都记了，点名只点一次
    assert (locked / "a.log").read_bytes() == b"serial data"
    assert not (new / "misc" / "locked" / "a.log").exists()
    assert (new / "misc" / "ok.log").is_file() and st.DATA_DIR == str(new)   # 迁移真跑完了
    assert failing[0] is False and os.listdir(locked) == ["a.log"]           # 删除阶段列得出来
    assert DR._remove_old_data_dir(str(tool)) is True and not locked.exists()  # 也删得掉


def test_a_note_dir_that_cannot_be_listed_fails_the_migration(mig, monkeypatch):
    """files/（笔记，严格）下面列不出来：直接判迁移失败、不切换——说不清漏了哪篇笔记。"""
    tool, new = mig["tool"], mig["new"]
    locked = tool / "files" / "locked"
    locked.mkdir()
    (locked / "n.md").write_text("note", encoding="utf-8")
    _unlistable(monkeypatch, locked, [True])
    code, body = _migrate(new)
    assert code == 500 and body["ok"] is False, body
    assert "迁移失败" in body["err"] and "无法列出目录" in body["err"] and str(locked) in body["err"], body
    assert st.DATA_DIR == str(tool) and (locked / "n.md").is_file()
    assert not json.loads((tool / "config.json").read_text(encoding="utf-8")).get("data_dir")
    assert mig["calls"] == []                                       # 没走到保存与重拉那一步


def test_a_top_level_entry_that_cannot_be_read_keeps_the_old_dir(mig, monkeypatch):
    """列清单时某个顶层子目录 stat 不出来：它整个不进清单、一个文件不拷——记进没拷成的，旧目录不删。"""
    tool, new = mig["tool"], mig["new"]
    (tool / "misc").mkdir()
    (tool / "misc" / "a.log").write_bytes(b"keep me")
    failing = [True]
    _release_at_restart(monkeypatch, mig, failing)
    _unstatable(monkeypatch, tool / "misc", failing)
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert body["deleted"] is False and body["not_copied"] == ["misc"], body
    assert (tool / "misc" / "a.log").read_bytes() == b"keep me" and not (new / "misc").exists()


def test_a_root_file_that_cannot_be_read_is_recorded_or_fails_the_migration(mig, monkeypatch):
    """根级的普通文件（日志）stat 不出来：记进没拷成的，旧目录不删；根级的关键配置（*.json）stat 不
    出来：判迁移失败、不切换——说不清有没有漏掉 cmdlib。"""
    tool, new = mig["tool"], mig["new"]
    (tool / "server.log").write_text("x", encoding="utf-8")
    failing = [True]
    _release_at_restart(monkeypatch, mig, failing)
    _unstatable(monkeypatch, tool / "server.log", failing)
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert body["deleted"] is False and body["not_copied"] == ["server.log"], body
    assert (tool / "server.log").is_file() and not (new / "server.log").exists()
    # 关键配置 stat 不出来
    tool, new = mig["tool"], mig["new"]
    _point_globals_to(monkeypatch, tool, tool / "cmdlib.json")
    (tool / "cmdlib.json").write_text('[{"name": "a", "cmd": "ls"}]', encoding="utf-8")
    failing = [True]
    _unstatable(monkeypatch, tool / "cmdlib.json", failing)
    code, body = _migrate(new)
    assert code == 500 and body["ok"] is False and "根级条目" in body["err"], body
    assert st.DATA_DIR == str(tool) and (tool / "cmdlib.json").is_file()


def test_a_data_dir_whose_top_level_cannot_be_listed_stops_the_migration(mig, monkeypatch):
    """连数据目录这一层都列不出来：中止、不切换——不知道有什么，就没法说「都拷走了」，更不能删。
    （以前清单函数此时退回写死的那几个子目录照拷，旧目录照删。）"""
    tool, new = mig["tool"], mig["new"]
    real_listdir = os.listdir
    want = os.path.normcase(os.path.abspath(str(tool)))

    def listdir(p="."):
        if os.path.normcase(os.path.abspath(os.fspath(p))) == want:
            raise PermissionError(13, "模拟：数据目录被独占", os.fspath(p))
        return real_listdir(p)
    monkeypatch.setattr(os, "listdir", listdir)
    code, body = _migrate(new)
    assert code == 500 and body["ok"] is False and body["deleted"] is False, body
    assert "无法列出当前数据目录" in body["err"], body
    assert st.DATA_DIR == str(tool) and mig["calls"] == [] and (tool / "files" / "n.md").is_file()
    assert sorted(os.listdir(new)) == []                           # 目标目录建出来了，一个字没拷


def test_the_check_before_deleting_catches_what_the_copy_steps_did_not(mig, monkeypatch):
    """删旧目录前的新旧对账看的是结果：拷完之后新目录里少了一个文件（拷贝两步都没记），对账发现
    新目录里没有它，旧目录照样不删、点名它。"""
    tool, new = mig["tool"], mig["new"]
    real_late = DR._copy_late_changes

    def late_then_lose_one(*a, **k):
        out = real_late(*a, **k)
        os.remove(os.path.join(str(new), "harness_uploads", "a.png"))     # 拷完之后新目录里少了它
        return out
    monkeypatch.setattr(DR, "_copy_late_changes", late_then_lose_one)
    code, body = _migrate(new)
    assert code == 200 and body["ok"] is True, body
    assert body["deleted"] is False and "没能复制" in body["note"], body
    assert body["not_copied"] == [os.path.join("harness_uploads", "a.png")], body
    assert (tool / "harness_uploads" / "a.png").is_file() and (new / "files" / "n.md").is_file()


def test_the_check_before_deleting_names_what_is_missing(tmp_path, monkeypatch):
    """对账函数直测：两棵已知不同的树——新目录里少一个文件、根级少一个，各报各的；完全一样报空
    （空结果有对照）；不随迁的不在对账范围里；这一轮列不出来的目录也报；files/ 下列不出来直接抛。"""
    src, dst, far = tmp_path / "old", tmp_path / "new", tmp_path / "far"
    monkeypatch.setattr(st, "TOOL_DATA_DIR", str(far))
    for rel in ("files/n.md", "files/sub/b.md", "logs/a.log", "logs/sub/c.log", "data_backup/config.json",
                "data_backup/cred.json", "nav/tags", "cmdlib.json", "claude_worker.log", "x.lock"):
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * 3)
    import shutil as _sh
    _sh.copytree(str(src), str(dst))
    carry = ["data_backup", "files", "logs"]
    assert DR._crosscheck_target(str(src), str(dst), carry) == []             # 一样的树：空（对照）
    os.remove(dst / "files" / "sub" / "b.md")
    os.remove(dst / "cmdlib.json")
    assert sorted(DR._crosscheck_target(str(src), str(dst), carry)) == sorted(
        [os.path.join("files", "sub", "b.md"), "cmdlib.json"])
    _sh.copytree(str(src), str(dst), dirs_exist_ok=True)
    assert DR._crosscheck_target(str(src), str(dst), carry) == []             # 补回来就又对上了
    _unlistable(monkeypatch, src / "logs" / "sub", [True])
    assert DR._crosscheck_target(str(src), str(dst), carry) == [os.path.join("logs", "sub")]
    _unlistable(monkeypatch, src / "files" / "sub", [True])
    with pytest.raises(RuntimeError, match="无法列出目录"):
        DR._crosscheck_target(str(src), str(dst), carry)


def test_each_copy_step_records_a_dir_it_cannot_list(tmp_path, monkeypatch):
    """三步各自记账，不靠别的步补：首轮、尾差补拷、删旧目录前的对账，单独跑时列不出来的目录都报；
    files/ 下的都抛。"""
    src, dst = tmp_path / "old", tmp_path / "new"
    for rel in ("misc/locked/a.log", "misc/ok.log", "files/locked/n.md", "files/ok.md"):
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * 5)
    _unlistable(monkeypatch, src / "misc" / "locked", [True])
    _unlistable(monkeypatch, src / "files" / "locked", [True])
    copied, conflicted = [], set()
    assert DR._copy_first_pass(str(src), str(dst), ["misc"], copied, conflicted) == [
        os.path.join("misc", "locked")]
    assert copied[0]["skipped"] == 1 and copied[0]["files"] == 1
    assert (dst / "misc" / "ok.log").is_file() and not (dst / "misc" / "locked" / "a.log").exists()
    with pytest.raises(RuntimeError, match="无法列出目录"):
        DR._copy_first_pass(str(src), str(dst), ["files"], [], set())
    late, _errs, left = DR._copy_late_changes(str(src), str(dst), ["misc"], set(), 0)
    assert (late, left) == (0, [os.path.join("misc", "locked")]), (late, left)
    with pytest.raises(RuntimeError, match="无法列出目录"):
        DR._copy_late_changes(str(src), str(dst), ["files"], set(), 0)


def test_the_listing_functions_record_what_they_cannot_read(tmp_path, monkeypatch):
    """清单函数直测：给了 problems 就把列不出来 / stat 不出来的条目记进去；没给时只求一份尽力而为的
    清单（根级列不出来时子目录清单退回写死的那几个、根级文件清单为空），不抛。"""
    root = tmp_path / "d"
    for rel in ("misc/a.log", "files/n.md", "zcode/x", "nav/tags", "cmdlib.json", "server.log", "x.lock"):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    problems = []
    assert DR._migrate_subdirs(str(root), problems) == ["files", "misc"]        # zcode 不随迁、nav 可重建
    assert DR._migrate_root_files(str(root), problems) == ["cmdlib.json", "server.log"]   # 锁文件不拷
    assert problems == []
    _unstatable(monkeypatch, root / "misc", [True])
    _unstatable(monkeypatch, root / "server.log", [True])
    unreadable = sorted([str(root / "misc"), str(root / "server.log")])
    problems = []
    assert DR._migrate_subdirs(str(root), problems) == ["files"]
    # stat 不出来时分不清是目录还是文件：两个清单函数都把读不出来的条目整个记下（迁移那边按名字去重）
    assert sorted(p for p, _e in problems) == unreadable
    problems = []
    assert DR._migrate_root_files(str(root), problems) == ["cmdlib.json"]
    assert sorted(p for p, _e in problems) == unreadable
    assert DR._migrate_subdirs(str(root)) == ["files"] and DR._migrate_root_files(str(root)) == ["cmdlib.json"]
    real_listdir = os.listdir

    def listdir(p="."):
        raise PermissionError(13, "模拟：数据目录被独占", os.fspath(p))
    monkeypatch.setattr(os, "listdir", listdir)
    problems = []
    assert DR._migrate_subdirs(str(root), problems) == ["logs", "files", "skill_zh", "skill_cache", "skill_exports"]
    assert DR._migrate_root_files(str(root), problems) == []
    assert [p for p, _e in problems] == [str(root), str(root)]
    assert DR._migrate_subdirs(str(root)) and DR._migrate_root_files(str(root)) == []   # 不给清单也不抛


def test_the_late_copy_records_a_file_it_cannot_read(tmp_path, monkeypatch):
    """尾差补拷时某个文件 stat 不出来（不是「已经不在了」）：记进没拷成的；真的已经不在了的不记。
    「stat 不出来」不许当成「不存在」：拷贝时被独占的条目，到删除时多半已经放得开。"""
    src, dst = tmp_path / "old", tmp_path / "new"
    for name in ("live.bin", "gone.bin"):
        (src / "misc").mkdir(parents=True, exist_ok=True)
        (src / "misc" / name).write_bytes(b"v")
    real = os.stat
    live = os.path.normcase(os.path.abspath(str(src / "misc" / "live.bin")))
    gone = os.path.normcase(os.path.abspath(str(src / "misc" / "gone.bin")))

    def stat(p, *a, **k):
        if not isinstance(p, int):                                 # 只拦这两个文件
            q = os.path.normcase(os.path.abspath(os.fspath(p)))
            if q == live:
                raise PermissionError(13, "模拟：被独占", str(p))
            if q == gone:
                raise FileNotFoundError(2, "模拟：窗口内被删", str(p))
        return real(p, *a, **k)
    monkeypatch.setattr(os, "stat", stat)
    late, _errs, left = DR._copy_late_changes(str(src), str(dst), ["misc"], set(), 0)
    assert (late, left) == (0, [os.path.join("misc", "live.bin")]), (late, left)
    with pytest.raises(PermissionError):
        DR._stat_here(str(src / "misc" / "live.bin"))                     # 不许当成不存在
    assert DR._stat_here(str(src / "misc" / "gone.bin")) is None           # 真的不在了才是 None
    assert DR._stat_here(str(src / "misc" / "never.bin")) is None


def test_the_follow_up_copy_keeps_what_the_target_had_before(tmp_path, monkeypatch):
    """迁到已经有数据的目录：目标预放了与源不同的同名文件时，首轮把源当前版另存（.migrate-conflict）、
    目标那份不动；窗口内源又写入，尾差补拷覆盖之前先把目标那份另存（.migrate-conflict-pre）——根级与
    子目录同一份保真（以前根级没有这一步：活跃日志一追加，目标里原有的那份就被顶掉）。-pre 只存一次，
    下一轮再变不覆盖它。目标那份读不出来时不许当成「目标里没有」、-pre 读不出来不许当成「还没存过」：
    记进没拷成的（旧目录因此不删），文件一个字不动。"""
    src, dst = tmp_path / "old", tmp_path / "new"
    own = b"target's own copy"

    def put(base, name, data):
        p = base / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p
    sub, root = os.path.join("misc", "a.log"), "r.log"
    for name in (sub, root):
        put(src, name, b"source v1")
        put(dst, name, own)
    copied, conflicted = [], set()
    assert DR._copy_first_pass(str(src), str(dst), ["misc"], copied, conflicted) == []
    assert conflicted == {sub, root}                          # 根级的冲突也记账
    for name in (sub, root):
        assert (dst / name).read_bytes() == own               # 目标那份没动
        assert (dst / (name + ".migrate-conflict")).read_bytes() == b"source v1"
        put(src, name, b"source v2")                          # 窗口内源又写入
    assert DR._copy_late_changes(str(src), str(dst), ["misc"], conflicted, 0) == (2, 0, [])
    for name in (sub, root):
        assert (dst / name).read_bytes() == b"source v2"                      # 源是最新的意图
        assert (dst / (name + ".migrate-conflict-pre")).read_bytes() == own   # 目标原有的保住了
        put(src, name, b"source v3")                          # 活跃文件下一轮又变
    assert DR._copy_late_changes(str(src), str(dst), ["misc"], conflicted, 0) == (2, 0, [])
    for name in (sub, root):
        assert (dst / (name + ".migrate-conflict-pre")).read_bytes() == own   # -pre 没被顶掉
        put(src, name, b"source v4")
        _unstatable(monkeypatch, dst / name, [True])          # 目标那份读不出来
    assert DR._copy_late_changes(str(src), str(dst), ["misc"], conflicted, 0) == (
        0, 0, sorted([sub, root]))                            # 记进没拷成的
    for name in (sub, root):
        assert (dst / name).read_bytes() == b"source v3"      # 一个字没动
    other = os.path.join("misc", "b.log")
    put(src, other, b"source v2")
    put(dst, other, b"source v1")
    # 两份内容等长：显式错开 mtime（Windows 的 mtime 约 1 毫秒一跳，连续两次写可能撞同一刻度，
    # 撞上会被「大小 + mtime 都没变」的固定点判定跳过，用例就成偶发红了）
    os.utime(src / other, (2000, 2000))
    os.utime(dst / other, (1000, 1000))
    pre = put(dst, other + ".migrate-conflict-pre", own)
    conflicted.add(other)
    _unstatable(monkeypatch, pre, [True])                     # -pre 读不出来
    assert DR._copy_late_changes(str(src), str(dst), ["misc"], conflicted, 0) == (
        0, 0, sorted([sub, root, other]))
    assert pre.read_bytes() == own and (dst / other).read_bytes() == b"source v1"


if __name__ == "__main__":
    import pytest as _pt
    sys.exit(_pt.main([__file__, "-q"]))


# ---------------------------------------------------------------------
# P1-1 回归钉（批 3 审计）：LOG_DIR 的读端必须走 _st 属性访问，不得按值 import
# ——值拷贝曾让「改日志目录 / 数据目录迁移」后 term 侧日志族整体读旧目录。
# ---------------------------------------------------------------------

def _log_dir_importers_by_value(src_root):
    """扫 src_root 下全部 .py，返回按值 `from src.app_state import … LOG_DIR …` 的
    「相对路径:行号」清单（定义者 src/app_state.py 自己除外）。按 AST 认 ImportFrom：
    多行括号、反斜杠续行、别名导入都算，DEFAULT_LOG_DIR 不会被误当 LOG_DIR。
    解析失败直接抛——不许静默跳过，跳过等于那个文件完全不设防。"""
    import ast
    root = os.path.dirname(os.path.abspath(src_root.rstrip("/\\")))
    bad = []
    for dp, _dn, fn in os.walk(src_root):
        for f in fn:
            if not f.endswith(".py"):
                continue
            full = os.path.join(dp, f)
            rel = os.path.relpath(full, root).replace("\\", "/")
            if rel == "src/app_state.py":
                continue                              # 定义者自己除外
            with open(full, encoding="utf-8-sig") as fh:
                tree = ast.parse(fh.read(), filename=full)
            for node in ast.walk(tree):
                if (isinstance(node, ast.ImportFrom) and node.module == "src.app_state"
                        and any(alias.name == "LOG_DIR" for alias in node.names)):
                    bad.append("%s:%d" % (rel, node.lineno))
    return sorted(bad)


def test_no_module_imports_log_dir_by_value():
    """静态：src 下业务模块不得 `from src.app_state import (… LOG_DIR …)`——
    改日志目录 / 迁移只同步 _st.LOG_DIR 属性，按值拷贝的读端会停在旧目录
    （用户可见回归：日志列表/状态/路径解析全部读旧目录直到重启）。"""
    src = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
    bad = _log_dir_importers_by_value(src)
    assert bad == [], ("以下模块按值 import 了 LOG_DIR（读端会停在旧目录），"
                       "改走 _st.LOG_DIR：\n  " + "\n  ".join(bad))


def test_log_dir_import_guard_catches_every_spelling(tmp_path):
    """对照：守卫自己得先证明会报。坏样本覆盖全部 import 写法（单行 / 函数内 /
    多行括号——LOG_DIR 单独成行或在续行 / 反斜杠续行 / 别名），每个都要点名到；
    合法写法（只导入 DEFAULT_LOG_DIR、属性访问、定义者自己）一个都不许误报。"""
    root = tmp_path / "repo"
    bad = {
        "a_single.py":     "from src.app_state import COMMON_BAUDS, LOG_DIR, _ports" + chr(10),
        "b_func.py":       "def f():" + chr(10) + "    from src.app_state import LOG_DIR" + chr(10),
        "c_paren_own.py":  "from src.app_state import (" + chr(10) + "    RES_DIR, STATE_DIR," + chr(10)
                           + "    LOG_DIR," + chr(10) + ")" + chr(10),
        "d_paren_tail.py": "from src.app_state import (" + chr(10) + "    DATA_DIR, LOG_DIR, _x," + chr(10) + ")" + chr(10),
        "e_backslash.py":  "from src.app_state import DATA_DIR, " + chr(92) + chr(10) + "    LOG_DIR" + chr(10),
        "f_alias.py":      "from src.app_state import LOG_DIR as _LD" + chr(10),
    }
    good = {
        "g_default_single.py": "from src.app_state import DEFAULT_LOG_DIR, _save_config" + chr(10),
        "h_attr.py":           "from src import app_state as _st" + chr(10) + "x = _st.LOG_DIR" + chr(10),
        "i_default_paren.py":  "from src.app_state import (" + chr(10) + "    DEFAULT_LOG_DIR, _x," + chr(10) + ")" + chr(10),
    }
    (root / "src").mkdir(parents=True)
    for name, text in {**bad, **good}.items():
        (root / "src" / name).write_text(text, encoding="utf-8")
    (root / "src" / "app_state.py").write_text("LOG_DIR = 'defined here'" + chr(10), encoding="utf-8")
    hits = _log_dir_importers_by_value(str(root / "src"))
    # 多行 import 报的是语句首行（ast.ImportFrom.lineno），不是 LOG_DIR 那个名字所在行
    assert hits == ["src/a_single.py:1", "src/b_func.py:2", "src/c_paren_own.py:1",
                    "src/d_paren_tail.py:1", "src/e_backslash.py:1", "src/f_alias.py:1"], hits


def test_log_dir_runtime_switch_reaches_term_reader(tmp_path, monkeypatch):
    """运行时：改 _st.LOG_DIR 后，term 侧的路径解析与日志库列表立即按新目录走
    （属性访问）。两个读端都钉——只钉路径解析的话，列表读端改回值拷贝不会红。"""
    import src.app_state as st
    from src.term import routes as TR
    new_log = tmp_path / "logs-switched"
    new_log.mkdir()
    (new_log / "serial_switch.log").write_text("x", encoding="utf-8")
    monkeypatch.setattr(st, "LOG_DIR", str(new_log))
    assert TR._resolve_log_path("serial_switch.log") == str(new_log / "serial_switch.log")
    assert TR._resolve_log_path("serial_missing.log") is None
    body = S.app.test_client().get("/api/logs").get_json()
    assert body["dir"] == str(new_log)
    assert [f["name"] for f in body["logs"]] == ["serial_switch.log"]
