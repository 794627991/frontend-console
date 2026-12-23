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

pytest 下 CLAUDE_INLINE=1（conftest），manage_restart 被替换成探针，
不碰任何真实进程。
"""
import importlib
import json
import os
import shutil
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
