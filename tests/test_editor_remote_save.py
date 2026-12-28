# -*- coding: utf-8 -*-
"""编辑器文本保存的网盘兜底：tmp+换名在 SMB/UNC/映射盘上被拒（共享冲突/权限）时
改为就地覆写，不因换名被拒就存不进；本地盘保持原样报错。

用户原话「我内网环境是：网盘，两个文件做对比，A->B 把A的改动同步到B上，然后保存不了！必须修复」。
先自检隔离（isolation_gate）：落盘只在测试自己的沙箱里。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import src.editor.editor_files as ef  # noqa: E402


@pytest.fixture(autouse=True)
def _gate(isolation_gate):
    """落盘测试：先过隔离闸门（被测进程自报的临时目录与状态目录都在工程内/非 C 盘）。"""


def _deny(tmp, dst):
    raise PermissionError(13, "拒绝访问", str(dst), 5)


def test_remote_path_replace_denied_falls_back_to_in_place(tmp_path, monkeypatch, own_sleep):
    p = tmp_path / "B.txt"
    p.write_bytes(b"old-content\r\n")
    monkeypatch.setattr(ef, "_is_remote_path", lambda x: True)
    monkeypatch.setattr(os, "replace", _deny)          # 网盘上换名被拒
    own_sleep(lambda s: None)
    ok, err, conflict = ef._write_text_atomic(str(p), "A-synced\r\n", "utf-8", False)
    assert (ok, err, conflict) == (True, None, False), err
    assert p.read_bytes() == b"A-synced\r\n"
    assert list(tmp_path.iterdir()) == [p], "临时文件已清掉"


def test_local_path_replace_denied_still_reports_error(tmp_path, monkeypatch, own_sleep):
    """对照：本地盘换名被拒不兜底，照旧报错、原文件不动。"""
    p = tmp_path / "B.txt"
    p.write_bytes(b"old\r\n")
    monkeypatch.setattr(ef, "_is_remote_path", lambda x: False)
    monkeypatch.setattr(os, "replace", _deny)
    own_sleep(lambda s: None)
    ok, err, conflict = ef._write_text_atomic(str(p), "new\r\n", "utf-8", False)
    assert ok is False and err and conflict is False
    assert p.read_bytes() == b"old\r\n", "原文件未被破坏"
    assert list(tmp_path.iterdir()) == [p], "临时文件已清掉"


def test_remote_fallback_rechecks_expect_mtime(tmp_path, monkeypatch, own_sleep):
    """网盘兜底前按 expect_mtime 复检：磁盘已变则 409，不静默覆盖。"""
    p = tmp_path / "B.txt"
    p.write_bytes(b"old\r\n")
    old_m = os.path.getmtime(p)
    os.utime(p, (old_m + 10, old_m + 10))
    monkeypatch.setattr(ef, "_is_remote_path", lambda x: True)
    monkeypatch.setattr(os, "replace", _deny)
    own_sleep(lambda s: None)
    ok, err, conflict = ef._write_text_atomic(str(p), "new\r\n", "utf-8", False, old_m)
    assert ok is False and conflict is True and "已被其他程序修改" in err
    assert p.read_bytes() == b"old\r\n"


def test_remote_in_place_write_failure_restores_original(tmp_path, monkeypatch):
    """就地覆写中途失败（open r+b 已成功后 write 抛 ENOSPC）：同一句柄写回原字节。"""
    p = tmp_path / "B.txt"
    p.write_bytes(b"old-bytes\r\n")
    real_open = open

    class _FailWrite:
        def __init__(self, f):
            self.f = f
            self.n = 0
        def __enter__(self):
            return self
        def __exit__(self, *a):
            self.f.close()
        def seek(self, *a):
            return self.f.seek(*a)
        def truncate(self, *a):
            return self.f.truncate(*a)
        def flush(self):
            return self.f.flush()
        def write(self, data):
            self.n += 1
            if self.n == 1:
                # 主写：已写进半截新内容后失败（模拟网盘中途失败/配额用尽）
                self.f.seek(0)
                self.f.write(data[:3])
                raise OSError(28, "磁盘已满")
            return self.f.write(data)

    def bad_open(path, mode="r", *a, **k):
        f = real_open(path, mode, *a, **k)
        if str(path) == str(p) and "r+b" in mode:
            return _FailWrite(f)
        return f

    monkeypatch.setattr("builtins.open", bad_open)
    monkeypatch.setattr(ef, "DATA_DIR", str(tmp_path / "data"))
    with pytest.raises(OSError):
        ef._overwrite_in_place(str(p), b"new\r\n")
    assert p.read_bytes() == b"old-bytes\r\n", "失败后原字节写回"
    assert not list((tmp_path / "data").rglob("*.bak")) if (tmp_path / "data").exists() else True


def test_remote_in_place_rollback_failure_keeps_backup_and_names_it(tmp_path, monkeypatch):
    """写入失败且回滚也失败：备份文件留在数据目录，错误信息带备份路径。"""
    p = tmp_path / "B.txt"
    p.write_bytes(b"old-bytes\r\n")
    real_open = open

    class _FailAll:
        def __init__(self, f):
            self.f = f
        def __enter__(self):
            return self
        def __exit__(self, *a):
            self.f.close()
        def seek(self, *a):
            return self.f.seek(*a)
        def truncate(self, *a):
            return self.f.truncate(*a)
        def flush(self):
            return self.f.flush()
        def write(self, data):
            raise OSError(28, "磁盘已满")

    def bad_open(path, mode="r", *a, **k):
        f = real_open(path, mode, *a, **k)
        if str(path) == str(p) and "r+b" in mode:
            return _FailAll(f)
        return f

    monkeypatch.setattr("builtins.open", bad_open)
    monkeypatch.setattr(ef, "DATA_DIR", str(tmp_path / "data"))
    with pytest.raises(OSError) as ei:
        ef._overwrite_in_place(str(p), b"new\r\n")
    baks = list((tmp_path / "data").rglob("*.bak"))
    assert len(baks) == 1 and str(baks[0]) in str(ei.value)
    assert baks[0].read_bytes() == b"old-bytes\r\n"


def test_replace_enc_is_rejected(tmp_path):
    """utf-8(replace) 文件（无法无损解码）：拒存，不把 U+FFFD 固化进原文件。"""
    p = tmp_path / "B.txt"
    p.write_bytes(b"caf\xe9\n")
    ok, err, conflict = ef._write_text_atomic(str(p), "caf\ufffd\n", "utf-8(replace)", False)
    assert ok is False and conflict is False and "无法无损解码" in err
    assert p.read_bytes() == b"caf\xe9\n"


def test_is_remote_path_unc_and_mapped_drive(monkeypatch):
    import ctypes
    monkeypatch.setattr(ctypes.windll.kernel32, "GetDriveTypeW", lambda d: 4)
    assert ef._is_remote_path("Z:\\share\\a.txt") is True
    monkeypatch.setattr(ctypes.windll.kernel32, "GetDriveTypeW", lambda d: 3)
    assert ef._is_remote_path("Z:\\share\\a.txt") is False
    bs = "\\"
    assert ef._is_remote_path(bs + bs + "server" + bs + "share" + bs + "a.txt") is True
    assert ef._is_remote_path("/" + bs + "server" + bs + "share" + bs + "a.txt") is True
    assert ef._is_remote_path("//server/share/a.txt") is True
    assert ef._is_remote_path(bs + bs + "?" + bs + "UNC" + bs + "server" + bs + "share" + bs + "a.txt") is True
    assert ef._is_remote_path(bs + bs + "?" + bs + "C:" + bs + "dir" + bs + "a.txt") is False


def test_read_text_marks_lossy_decode_as_replace(tmp_path, monkeypatch):
    """/api/read_text 兜底 replace 解码时 enc 标 utf-8(replace)——保存侧据此拒写。"""
    from flask import Flask
    import src.eventlog.ui_routes as ur
    p = tmp_path / "bad.log"
    p.write_bytes(b"boot ok \x80\x81\x82 tail\n")
    monkeypatch.setattr(ur, "_resolve_log_path", lambda q: str(p))
    app = Flask(__name__)
    app.register_blueprint(ur.log_bp)
    r = app.test_client().get("/api/read_text?q=bad.log")
    j = r.get_json()
    assert j["ok"] is True
    assert "\ufffd" in j["text"]
    assert j["enc"] == "utf-8(replace)"


def test_ed_save_files_name_branch_checks_expect_mtime(tmp_path, monkeypatch):
    """files/ 内文件保存同样按 mtime CAS：过期 409、非数值 400、匹配 200。"""
    from flask import Flask
    import src.editor.editor_files as ef2
    files = tmp_path / "files"
    files.mkdir()
    p = files / "b.txt"
    p.write_text("old", encoding="utf-8")
    monkeypatch.setattr(ef2, "FILES_DIR", str(files))
    app = Flask(__name__)
    app.register_blueprint(ef2.edit_bp)
    c = app.test_client()
    m = os.path.getmtime(p)
    r = c.post("/api/ed/save", json={"name": "b.txt", "text": "new1"})
    assert r.status_code == 200 and r.get_json()["ok"] is True
    r = c.post("/api/ed/save", json={"name": "b.txt", "text": "new2", "expect_mtime": m - 10})
    assert r.status_code == 409 and r.get_json().get("conflict") is True
    r = c.post("/api/ed/save", json={"name": "b.txt", "text": "new3", "expect_mtime": "x"})
    assert r.status_code == 400
    r = c.post("/api/ed/save", json={"name": "b.txt", "text": "new4", "expect_mtime": os.path.getmtime(p)})
    assert r.status_code == 200
    assert p.read_text(encoding="utf-8") == "new4"
