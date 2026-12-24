# -*- coding: utf-8 -*-
"""run_script 工具的脚本侧：在独立子进程里跑 AI 给的 Python 脚本（代码执行模式，用户拍板）。

只依赖标准库，不导入 app_state（不在子进程里锚定数据目录、不碰用户目录）。
冻结形态由 mcp_server 以 `--mcp-script` 启动（exe 入口），源码形态直接跑本文件：stdin 一行 JSON
{url, script}，stdout 最后一行 JSON {ok, result, stdout}（脚本自己的 print 被收集进 stdout）。

脚本里能用的名字：
  term.observe(n=50) / term.list_ports() / term.connect_serial(port, baud=115200)
  term.connect_ssh(host, username, password=None, key_path=None, port=22)
  term.send_command(port_id, cmd, wait=2.0) / term.send_raw(port_id, bytes)
  term.send_burst(port_id, steps) / term.get_buffer(port_id, n=200)
  term.disconnect(port_id) / term.list_open_logs()
  term.read_log(path, offset=0, limit=200) / term.search_log(path, query, limit=500, offset=0)
  term.compare_files(a, b) / term.diff_logs(a, b, mode="summary", context=2)
  term.tftp_status() / term.tftp_start(root_dir=None) / term.tftp_stop() / term.tftp_set_dir(root_dir)
  api.get(path, params=None, timeout=30) / api.post(path, body=None, timeout=30)  任意后端接口
  sleep(seconds)
脚本把最终结论赋给 result（任意可 JSON 化的值）；没赋值时返回收集到的 print 文本。
调用后端一律带 X-MCP-Parent（由 mcp_server 传来），后端据此认出哪个会话发起的——同屏终端
（/api/ai_term/show）也靠它。
"""
import json
import os
import sys
import time
import traceback
import uuid
import urllib.error
import urllib.parse
import urllib.request

_UA = "SerialConsoleProWebView/1"
_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_OUT_LIMIT = 20000        # 收集到的 print 文本上限（字符）
_RESULT_LIMIT = 60000     # 最终结果 JSON 文本上限（字符）


def _headers():
    h = {"User-Agent": _UA}
    parent = os.environ.get("FC_MCP_PARENT") or ""
    if parent:
        h["X-MCP-Parent"] = parent
    return h


def _request(method, url, path, params=None, body=None, timeout=30):
    q = ("?" + urllib.parse.urlencode(params)) if params else ""
    data = None
    h = _headers()
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url + path + q, data=data, headers=h, method=method)
    try:
        raw = _NO_PROXY.open(req, timeout=timeout).read()
    except urllib.error.HTTPError as e:
        raw = e.read()
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {"ok": False, "err": raw.decode("utf-8", "replace")[:500]}


class _Api:
    def __init__(self, url):
        self.url = url

    def get(self, path, params=None, timeout=30):
        return _request("GET", self.url, path, params=params, timeout=timeout)

    def post(self, path, body=None, timeout=30):
        return _request("POST", self.url, path, body=body if body is not None else {}, timeout=timeout)


class _Term:
    """后端终端接口的结构化封装：返回后端 JSON（dict），便于脚本循环 / 正则 / 分支。"""

    def __init__(self, api):
        self.api = api

    def _notify(self, port_id):
        """同屏：让前端把这条连接在 AI 会话右侧分屏里显示出来（失败不挡脚本）。"""
        try:
            self.api.post("/api/ai_term/show", {"port_id": port_id}, timeout=3)
        except Exception:
            pass

    def observe(self, n=50):
        return self.api.get("/api/ai/observe", {"n": n})

    def list_ports(self):
        return self.api.get("/api/ai/ports")

    def _connect(self, body, notify_port):
        """发起建连并等结果；等不到终态（超时 / 查不到 / 通信失败）就取消那次建连——
        它随后建成了会留下没人认领的连接，占着设备连接名额（与 mcp_server 的建连工具同款）。"""
        token = "mcp-script-" + uuid.uuid4().hex
        settled = False
        try:
            j = self.api.post("/api/connect", dict(body, conn_token=token), timeout=15)
            if not j.get("ok") or not j.get("pending"):
                settled = True
                return j
            j = self._wait_connect(j.get("port_id"), j.get("gen"))
            settled = bool(j.get("ok"))
            if j.get("ok"):
                self._notify(notify_port(j) if callable(notify_port) else notify_port)
            return j
        except Exception as e:
            return {"ok": False, "err": str(e)}
        finally:
            if not settled:
                try:
                    self.api.post("/api/connect/cancel", {"conn_token": token}, timeout=5)
                except Exception:
                    pass

    def connect_serial(self, port, baud=115200):
        return self._connect({"kind": "serial", "port": port, "baud": baud}, lambda j: j.get("port_id") or port)

    def connect_ssh(self, host, username, password=None, key_path=None, port=22):
        body = {"kind": "ssh", "host": host, "port": port, "username": username}
        if password:
            body["password"] = password
        if key_path:
            body["key_path"] = key_path
        return self._connect(body, lambda j: j.get("port_id"))

    def _wait_connect(self, port_id, gen, timeout=130):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            r = self.api.get("/api/connect/result", {"port_id": port_id, "gen": gen}, timeout=15)
            if not r.get("ok"):
                return {"ok": False, "err": r.get("err", "查不到建连结果")}
            if r.get("state") != "pending":
                return r.get("result") or {"ok": False, "err": "未知错误"}
            time.sleep(0.5)
        return {"ok": False, "err": "建连超时"}

    def send_command(self, port_id, cmd, wait=2.0):
        self._notify(port_id)
        return self.api.post("/api/ai/send", {"port_id": port_id, "cmd": cmd, "wait": wait},
                             timeout=max(30, float(wait) + 10))

    def send_raw(self, port_id, bytes_list):
        self._notify(port_id)
        return self.api.post("/api/ai/send_raw", {"port_id": port_id, "bytes": bytes_list})

    def send_burst(self, port_id, steps):
        total = sum(float(s.get("delay", 0)) + float(s.get("wait", 0)) for s in steps)
        self._notify(port_id)
        return self.api.post("/api/ai/burst", {"port_id": port_id, "steps": steps},
                             timeout=max(60, total + 30))

    def get_buffer(self, port_id, n=200):
        self._notify(port_id)
        return self.api.get("/api/ai/buffer", {"port_id": port_id, "n": n})

    def disconnect(self, port_id):
        return self.api.post("/api/disconnect", {"port_id": port_id})

    def list_open_logs(self):
        return self.api.get("/api/ai/open_logs")

    def read_log(self, path, offset=0, limit=200):
        "日志目录内文件名或绝对路径（同 MCP 的 read_log 工具）。"
        return self.api.get("/api/log_page", {"name": path, "offset": offset, "limit": limit})

    def log_count(self, path):
        return self.api.get("/api/log_count", {"name": path})

    def search_log(self, path, query, limit=500, offset=0):
        return self.api.get("/api/log_search", {"name": path, "q": query, "limit": limit,
                                                "offset": offset, "count_total": "0" if offset else "1"})

    def compare_files(self, a, b):
        return self.api.post("/api/ai/compare_files", {"a": a, "b": b})

    def diff_logs(self, a, b, mode="summary", context=2):
        return self.api.post("/api/ai/diff_logs", {"a": a, "b": b, "mode": mode, "context": context})

    def tftp_status(self):
        return self.api.get("/api/tftp/status")

    def tftp_start(self, root_dir=None):
        return self.api.post("/api/tftp/start", {"root_dir": root_dir} if root_dir else {})

    def tftp_stop(self):
        return self.api.post("/api/tftp/stop", {})

    def tftp_set_dir(self, root_dir):
        return self.api.post("/api/tftp/set_dir", {"root_dir": root_dir})


def build_env(url):
    api = _Api(url)
    return {
        "__name__": "__main__",
        "api": api,
        "term": _Term(api),
        "sleep": time.sleep,
        "json": json,
        "re": __import__("re"),
        "os": os,
        "time": time,
        "result": None,
    }


def run_script(url, script):
    """在当前进程里执行脚本，返回 {ok, result, stdout} 或 {ok: False, error, stdout}。"""
    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    env = build_env(url)
    err = None
    try:
        with redirect_stdout(buf):
            exec(compile(script, "<run_script>", "exec"), env, env)
    except SystemExit as e:
        if e.code not in (None, 0):
            err = "SystemExit: %r" % (e.code,)
    except Exception:
        err = traceback.format_exc(limit=8)
    out = buf.getvalue()
    if len(out) > _OUT_LIMIT:
        out = out[:_OUT_LIMIT] + "\n…（输出过长已截断）"
    if err:
        return {"ok": False, "error": err, "stdout": out}
    res = env.get("result")
    try:
        json.dumps(res, ensure_ascii=False)
    except Exception:
        res = str(res)
    return {"ok": True, "result": res, "stdout": out}


def script_main():
    """`--mcp-script` 入口：stdin 一行 JSON {url, script} → 执行 → stdout 一行 JSON。"""
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:
        pass
    real_out = sys.stdout
    try:
        req = json.loads(sys.stdin.read() or "{}")
    except Exception as e:
        real_out.write(json.dumps({"ok": False, "error": "请求不是合法 JSON：%s" % e}, ensure_ascii=False) + "\n")
        real_out.flush()
        return
    url = str(req.get("url") or "")
    script = str(req.get("script") or "")
    if not url or not script.strip():
        real_out.write(json.dumps({"ok": False, "error": "缺少 url 或 script"}, ensure_ascii=False) + "\n")
        real_out.flush()
        return
    res = run_script(url, script)
    text = json.dumps(res, ensure_ascii=False)
    if len(text) > _RESULT_LIMIT:
        text = json.dumps({"ok": res.get("ok"), "result": str(res.get("result"))[:_RESULT_LIMIT] + "…（结果过长已截断）",
                           "stdout": res.get("stdout", "")}, ensure_ascii=False)
    real_out.write(text + "\n")
    real_out.flush()


if __name__ == "__main__":
    script_main()
