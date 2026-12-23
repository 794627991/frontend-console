# -*- coding: utf-8 -*-
"""ZCode 基座的替身：HarnessSession.start() 走真的，基座那头的三样换成假的。

谁在用：tests/test_zcode_translate.py（会话里的接线）、tests/test_session_launch.py、
tests/test_subagent_model_panel.py。按路径加载（tests/conftest.py 的 fake_zcode 夹具），
不依赖 pytest 的 import 模式。

三样替身：
  · zcode_conn.resolve_zcode        基座程序在哪
  · zcode_launch_cfg.prepare_session  会话准备——按启动配置模块的返回形状给一份固定值
                                      （它怎么按方案算出来归那边的用例管，这里只看会话把
                                      它放到了哪儿）
  · zcode_proto.ZcodeClient         协议客户端（FakeZcode）：记下每次调用，按剧本回应；
                                      不起进程。基座的事件由用例经 push / notify 递进会话
                                      （真实现里是协议客户端的派发线程）
"""
import os
import types


class FakeZcode(object):
    pid = 4242

    def __init__(self, argv, env, cwd, on_event=None, handlers=None, **kw):
        self.argv, self.env, self.cwd = list(argv), dict(env), cwd
        self.on_event, self.on_stderr = on_event, kw.get("on_stderr")
        self.on_user_input = kw.get("on_user_input")
        self.runtime_prefs = kw.get("runtime_prefs")    # 会话若覆盖了基座的运行时偏好，会记在这里
        self.handlers = handlers
        self.calls, self.replies = [], []
        self.alive, self.closed, self.started = True, False, False
        self.script = {}          # 方法 → 返回值；callable(参数) → 返回值（也可以抛）
        self.new_session = "zc-new-1"
        # 基座 node 子进程的句柄（每个客户端各一份：会话拿它认「当代进程」）
        self.proc = types.SimpleNamespace(pid=self.pid, poll=lambda: None)
        # 续会话时基座里存着的模型选择；与 want_model 相同就不该再落一次
        self.resumed = {"settings": {"model": {"current": {
            "providerId": "fc-zhipu", "modelId": "glm-5.3-flash"}}}}

    def start(self):
        self.started = True

    def call(self, method, params=None, timeout=30.0):
        self.calls.append((method, params))
        if method not in self.script:
            if method == "session/create":
                return {"session": {"sessionId": self.new_session}}
            if method == "session/resume":
                return self.resumed
            return {}
        r = self.script[method]
        if isinstance(r, Exception):
            raise r
        return r(params) if callable(r) else r

    def close(self, timeout=5.0):
        self.closed, self.alive = True, False

    def reply(self, rid, result=None, error=None):
        self.replies.append((rid, result, error))

    # ---- 用例这边 ----
    def push(self, *rows):
        """把基座的事件递进会话。"""
        for o in rows:
            self.on_event("session/event", o)

    def notify(self, method, params=None):
        self.on_event(method, params or {})

    def called(self, method):
        """这个客户端上某方法的全部调用参数。"""
        return [p for m, p in self.calls if m == method]

    def order(self):
        """调用过的方法的先后顺序。"""
        return [m for m, _p in self.calls]


def refused(code, message, method):
    """一条「基座回错误帧」的剧本：call 到这个方法就抛。"""
    def _raise(_params):
        raise _proto_error(code, message, method)
    return _raise


def _proto_error(code, message, method):
    from src.harness import zcode_proto as zp
    return zp.ZcodeProtoError(code, message, method=method)


def install(monkeypatch, home, default_model="glm-5.3", env=None):
    """把三样换成替身。home 是会话私有 home 的上一级（指令文件写在它下面）；env 是会话
    准备给的进程环境（默认只带一个记号 ZCODE_FAKE，用例拿它认「进程拿到的就是这一份」）。
    返回的命名空间：clients（起出来的每个假客户端）、prepares（每次会话准备拿到的入参）、
    written（写进指令文件的 (目录, 全文)）、argv / envs（每次起进程的参数与环境）、
    script（之后新建的客户端带的剧本，用例往里填）。"""
    from src.harness import zcode_conn as zc
    from src.harness import zcode_launch_cfg as zl
    from src.harness import zcode_proto as zp
    ns = types.SimpleNamespace(clients=[], prepares=[], written=[], argv=[], envs=[], script={})
    home_dir = os.path.join(str(home), "zcode-home")
    env = {"ZCODE_FAKE": "1"} if env is None else dict(env)

    def _prepare(sid, cwd, profile=None, model_id=None, thought=None,
                 via="direct", entry=None):
        ns.prepares.append({"sid": sid, "cwd": cwd, "profile": profile,
                            "model_id": model_id, "thought": thought})
        return {"env": dict(env), "home": home_dir,
                "model": {"providerId": "fc-zhipu", "modelId": model_id or default_model,
                          "options": {"reasoningLevel": "medium"}},
                "thought_level": "medium", "fp": "fp-fake"}

    def _client(argv, env, cwd, on_event=None, handlers=None, **kw):
        c = FakeZcode(argv, env, cwd, on_event, handlers, **kw)
        c.script.update(ns.script)
        ns.clients.append(c)
        ns.argv.append(list(c.argv))
        ns.envs.append(dict(c.env))
        return c

    monkeypatch.setattr(zc, "resolve_zcode", lambda: (["node", "zcode.cjs"], ""))
    monkeypatch.setattr(zl, "prepare_session", _prepare)
    monkeypatch.setattr(zl, "write_agents_md", lambda h, t: ns.written.append((h, t)))
    monkeypatch.setattr(zp, "ZcodeClient", _client)
    return ns
