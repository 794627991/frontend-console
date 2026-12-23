# -*- coding: utf-8 -*-
"""ZCode 基座的替身：HarnessSession.start() 走真的，基座那头的三样换成假的。

谁在用：tests/test_zcode_translate.py（会话里的接线）、tests/test_session_launch.py、
tests/test_subagent_model_panel.py。按路径加载（tests/conftest.py 的 fake_zcode 夹具），
不依赖 pytest 的 import 模式。

四样替身：
  · zcode_conn.resolve_zcode        基座程序在哪
  · zcode_launch_cfg.prepare_session  会话准备——按启动配置模块的返回形状给一份固定值
                                      （它怎么按方案算出来归那边的用例管，这里只看会话把
                                      它放到了哪儿）
  · zcode_launch_cfg.sync_skills_config  会话起来后对着私有 home 再对一次技能配置——只记下
                                      是哪个 home（真的那份要读技能目录、拿跨进程的锁）
  · zcode_proto.ZcodeClient         协议客户端（FakeZcode）：记下每次调用，按剧本回应；
                                      不起进程。基座的事件由用例经 push / notify 递进会话
                                      （真实现里是协议客户端的派发线程）。斜杠命令往
                                      client.commands 登记，它照真基座的次序递那一回合的
                                      起止事件（见 FakeZcode._command）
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
        # 基座里确实存在的会话：建出来的、续成功的。真基座对不存在的会话号一律回 -32004，
        # 订阅也不例外——拿着被拒的旧号去订阅，在这里同样会被拒
        self.known = set()
        # 基座 node 子进程的句柄（每个客户端各一份：会话拿它认「当代进程」）
        self.proc = types.SimpleNamespace(pid=self.pid, poll=lambda: None)
        # 续会话时基座里存着的模型选择；与 want_model 相同就不该再落一次
        self.resumed = {"settings": {"model": {"current": {
            "providerId": "fc-zhipu", "modelId": "glm-5.3-flash"}}}}
        # 斜杠命令：命令文本（或认命令文本的判定函数）→ 它那一回合的终态载荷（见 _command）。真基座
        # 对 session/send 只应答「收下了」，命令执行成没成写在随后那一回合的终态事件里——两样分开
        # 给，照读应答里的回执文本的实现在这里拿不到东西
        self.commands = {}
        self.command_log = []

    def start(self):
        self.started = True

    def call(self, method, params=None, timeout=30.0):
        self.calls.append((method, params))
        p = params if isinstance(params, dict) else {}
        if method == "session/subscribe":
            sid = str(p.get("sessionId") or "")
            if sid not in self.known:
                raise _proto_error(-32004, "Session not found: %s" % sid, method)
        spec = self._command_spec(str(p.get("content") or "")) if method == "session/send" else None
        if spec is not None:
            return self._command(p, spec)
        r = self._call(method, p, timeout)
        if method == "session/create":
            self.known.add(str(((r or {}).get("session") or {}).get("sessionId") or ""))
        elif method == "session/resume":
            self.known.add(str(p.get("sessionId") or ""))      # 没被拒就是续上了
        return r

    def _command_spec(self, text):
        """这条内容是不是登记过的斜杠命令：先按原文认，再问登记的判定函数。"""
        if text in self.commands:
            return self.commands[text]
        return next((v for k, v in self.commands.items() if callable(k) and k(text)), None)

    def _command(self, p, spec):
        """一条登记过的斜杠命令：先递它那一回合的起止事件，再应答「收下了」（事件抢在应答前面到，
        是最刁的次序）。登记值是终态载荷——{"response": …, "resultType": …}，或 {"error": …} 记
        turn.failed；可以带 on_call(text)（发出去那一刻的回调，用例借它改库）、reply（并进应答里的
        键，模拟应答里也写了回执文本）与 _silent（只应答、不递终态，模拟基座一直不报）。"""
        text = str(p.get("content"))
        spec = dict(spec or {})
        hook, reply = spec.pop("on_call", None), spec.pop("reply", None)
        if callable(hook):
            hook(text)
        self.command_log.append(text)
        if not spec.get("_silent"):
            n = len(self.command_log)
            base = {"sessionId": p.get("sessionId"), "turnId": "turn-cmd-%d" % n}
            self.on_event("session/event", dict(base, type="turn.started", eventId="ev-cmd-%d-start" % n))
            failed = "error" in spec
            self.on_event("session/event", dict(
                base, type="turn.failed" if failed else "turn.completed",
                eventId="ev-cmd-%d-end" % n, payload=spec))
        return dict({"accepted": True, "sessionId": p.get("sessionId"), "stateRevision": len(self.command_log)},
                    **(reply or {}))

    def _call(self, method, params, timeout):
        if method not in self.script:
            if method == "session/create":
                return {"session": {"sessionId": self.new_session}}
            if method == "session/resume":
                return self.resumed
            if method == "session/send":
                return {"accepted": True, "sessionId": params.get("sessionId"), "stateRevision": 1}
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


class CommandBase(object):
    """只会执行斜杠命令的基座（挂在会话的 _zc 上用）：照真基座的次序，先递这一回合的终态事件、
    再应答「收下了」——应答里没有回执文本。land(text) 在命令发出去那一刻调用，用例借它写库
    （zcode_testdb.rewinder）。payload 是终态载荷，缺省是回退成功。"""

    pid = 4242
    alive = True

    def __init__(self, session, land=None, payload=None):
        self.session, self.land, self.sent = session, land, []
        self.payload = ({"response": "Rewound conversation to before message x.", "resultType": "success"}
                        if payload is None else payload)

    def call(self, method, params=None, timeout=30.0):
        assert method == "session/send", method
        self.sent.append(params)
        p = params or {}
        if callable(self.land):
            self.land(str(p.get("content")))
        failed = "error" in self.payload
        self.session._on_zcode_event(self, "session/event", {
            "type": "turn.failed" if failed else "turn.completed", "eventId": "ev-cmd", "turnId": "turn-cmd",
            "sessionId": p.get("sessionId"), "payload": dict(self.payload)})
        return {"accepted": True, "sessionId": p.get("sessionId"), "stateRevision": 1}

    def close(self, timeout=5.0):
        self.alive = False


def _proto_error(code, message, method):
    from src.harness import zcode_proto as zp
    return zp.ZcodeProtoError(code, message, method=method)


def install(monkeypatch, home, default_model="glm-5.3", env=None):
    """把四样换成替身。home 是会话私有 home 的上一级（指令文件写在它下面）；env 是会话
    准备给的进程环境（默认只带一个记号 ZCODE_FAKE，用例拿它认「进程拿到的就是这一份」）。
    返回的命名空间：clients（起出来的每个假客户端）、prepares（每次会话准备拿到的入参）、
    written（写进指令文件的 (目录, 全文)）、argv / envs（每次起进程的参数与环境）、
    script（之后新建的客户端带的剧本，用例往里填）、resyncs（会话起来后每次再对技能配置
    时拿到的私有 home）与 resync_result（那一次的对齐结果，缺省是空列表 = 本来就一致）、
    real_resync（换掉之前记下的真对齐函数，端到端的用例把它换回去）。"""
    from src.harness import zcode_conn as zc
    from src.harness import zcode_launch_cfg as zl
    from src.harness import zcode_proto as zp
    ns = types.SimpleNamespace(clients=[], prepares=[], written=[], argv=[], envs=[], script={},
                               resyncs=[], resync_result=[])
    home_dir = os.path.join(str(home), "zcode-home")
    env = {"ZCODE_FAKE": "1"} if env is None else dict(env)
    ns.real_resync = zl.sync_skills_config

    def _prepare(sid, cwd, profile=None, model_id=None, thought=None,
                 via="direct", entry=None):
        ns.prepares.append({"sid": sid, "cwd": cwd, "profile": profile,
                            "model_id": model_id, "thought": thought})
        return {"env": dict(env), "home": home_dir,
                "model": {"providerId": "fc-zhipu", "modelId": model_id or default_model,
                          "options": {"reasoningLevel": "medium"}},
                "thought_level": "medium", "fp": "fp-fake"}

    def _resync(h):
        ns.resyncs.append(h)
        return list(ns.resync_result)

    def _client(argv, env, cwd, on_event=None, handlers=None, **kw):
        c = FakeZcode(argv, env, cwd, on_event, handlers, **kw)
        c.script.update(ns.script)
        ns.clients.append(c)
        ns.argv.append(list(c.argv))
        ns.envs.append(dict(c.env))
        return c

    monkeypatch.setattr(zc, "resolve_zcode", lambda: (["node", "zcode.cjs"], ""))
    monkeypatch.setattr(zl, "prepare_session", _prepare)
    monkeypatch.setattr(zl, "sync_skills_config", _resync)
    monkeypatch.setattr(zl, "write_agents_md", lambda h, t: ns.written.append((h, t)))
    monkeypatch.setattr(zp, "ZcodeClient", _client)
    return ns
