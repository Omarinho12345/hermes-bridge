# -*- coding: utf-8 -*-
# fake_bridge_8201.py — tiny fake Hermes Bridge server for client self-tests.
# Stdlib only, binds 127.0.0.1:8201. Implements /handshake, /call, /queue,
# /result/<id>?wait=, /done, /health, /status (plus a trivial /next).
# Every /call and /queue task is appended as a JSON line to
# fake_bridge_8201_tasks.jsonl beside this file (truncated on startup).
#
# Test-double behaviours (documented, deterministic):
#   - op "shot" always returns {ok:false, error:"unknown op shot"} to simulate
#     extension v0.4.4, so hands.shot() must fall back to Page.captureScreenshot.
#   - op "eval" with tabId 555 returns {ok:false, error:"unknown op eval"} so
#     hands.js() must retry with op "evalId".
#   - a task containing "_force_legacy": true gets HTTP 404 on /call (old
#     server without /call) so hands.call() must fall back to queue+wait.
#   - a task containing "_force_504": true gets HTTP 504 {error:"timeout"}.
#   - ping reports tab 99 active (and tab 7 inactive); eval "1+1" returns 2.
import base64, json, os, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

TOKEN = "testtoken8201"
LOGFILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_bridge_8201_tasks.jsonl")
LOCK = threading.Lock()
ITEMS = []
RESULTS = {}
COUNTER = {"n": 0}
FAKE_TABS = [
    {"id": 99, "url": "https://example.com/", "title": "Example", "active": True, "windowId": 1},
    {"id": 7, "url": "https://other.example/", "title": "Other", "active": False, "windowId": 1},
]
FAKE_SHOT_BYTES = b"FAKEJPEG8201"


def log_task(path, task):
    line = json.dumps({"path": path, "task": task}, ensure_ascii=False)
    with LOCK:
        with open(LOGFILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    print(path, json.dumps(task, ensure_ascii=False)[:200], flush=True)


def _next_id():
    with LOCK:
        COUNTER["n"] += 1
        return COUNTER["n"]


def eval_value(expr):
    expr = expr or ""
    if "__hermesEls" in expr and "scrollIntoView" in expr:
        return {"ok": True, "text": "Fake el", "rect": {"x": 100, "y": 50},
                "dis": False, "vw": 1536, "vh": 730}
    if "__hermesEls" in expr and "focus()" in expr:
        return {"ok": True, "focused": True, "tag": "INPUT"}
    if "__hermesEls" in expr:  # MAP_JS canned map (full new field set)
        return {"url": "https://example.com/", "title": "Example", "scrollY": 0, "vh": 730,
                "docH": 2000, "count": 2,
                "elements": [
                    {"i": 0, "kind": "button", "role": "button", "x": 100, "y": 50, "w": 80, "h": 24,
                     "text": "Go", "val": "", "ph": "", "typ": "submit", "chk": False,
                     "href": "", "dis": False, "ce": False, "occl": False},
                    {"i": 1, "kind": "input", "role": "", "x": 120, "y": 90, "w": 160, "h": 22,
                     "text": "", "val": "abc", "ph": "Name...", "typ": "text", "chk": True,
                     "href": "", "dis": False, "ce": False, "occl": True},
                ]}
    if "1+1" in expr:
        return 2
    if "innerWidth" in expr:
        return {"vw": 1536, "vh": 730}
    return "fake-eval-value"


def make_payload(task):
    op = task.get("op")
    tab_id = task.get("tabId") if task.get("tabId") is not None else 99
    url = "https://example.com/"
    if op == "ping":
        return {"ok": True, "version": "0.5.0", "clientId": "fake8201",
                "tabs": FAKE_TABS, "attached": [99], "ms": 1}
    if op == "query":
        return {"ok": True, "tabs": FAKE_TABS, "attached": [99], "ms": 1}
    if op == "detach":
        return {"ok": True, "detached": [99], "ms": 1}
    if op == "open":
        return {"ok": True, "tabId": 123, "url": task.get("url") or "about:blank", "ms": 1}
    if op == "eval" and task.get("tabId") == 555:
        return {"ok": False, "error": "unknown op eval"}
    if op in ("eval", "evalId"):
        return {"ok": True, "tabId": tab_id, "url": url,
                "result": {"result": {"type": "number", "value": eval_value(task.get("expression"))}},
                "ms": 1}
    if op == "cdp":
        method = task.get("method") or ""
        if method == "Runtime.evaluate":
            params = task.get("params") or {}
            return {"ok": True, "tabId": tab_id, "url": url,
                    "result": {"result": {"value": eval_value(params.get("expression"))}}, "ms": 1}
        if method == "Page.captureScreenshot":
            return {"ok": True, "tabId": tab_id, "url": url,
                    "result": {"data": base64.b64encode(FAKE_SHOT_BYTES).decode()}, "ms": 1}
        return {"ok": True, "tabId": tab_id, "url": url, "result": {}, "ms": 1}
    if op == "shot":
        return {"ok": False, "error": "unknown op shot"}
    if op == "gesture":
        return {"ok": True, "tabId": tab_id, "url": url,
                "dispatched": len(task.get("path") or []), "ms": 1}
    if op == "keys":
        return {"ok": True, "tabId": tab_id, "url": url,
                "dispatched": len(task.get("keys") or []), "ms": 1}
    if op == "wait":
        return {"ok": True, "tabId": tab_id, "url": url, "met": True, "after_ms": 12, "ms": 12}
    if op == "touch":
        return {"ok": True, "tabId": tab_id, "url": url, "action": task.get("action"), "ms": 1}
    if op == "batch":
        ops = task.get("ops") or []
        return {"ok": True, "results": [{"ok": True, "op": (o or {}).get("op")} for o in ops],
                "count": len(ops), "ms": 1}
    return {"ok": False, "error": "unknown op " + str(op)}


class H(BaseHTTPRequestHandler):
    server_version = "FakeBridge8201"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _gate(self):
        if (self.headers.get("X-Bridge-Token") or "") != TOKEN:
            self._json(401, {"error": "missing/invalid token"})
            return False
        return True

    def _body(self):
        ln = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(ln) if ln > 0 else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            data = {}
        return data if isinstance(data, dict) else {}

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        if path == "/handshake":
            self._json(200, {"token": TOKEN, "version": "3.0-fake8201"})
            return
        if not self._gate():
            return
        if path == "/health":
            self._json(200, {"ok": True, "version": "3.0-fake8201", "uptime_s": 0,
                             "queued": len(ITEMS), "inflight": len(ITEMS),
                             "done": len(RESULTS), "clients": {}})
        elif path == "/status":
            self._json(200, {"queued": len(ITEMS), "done": len(RESULTS), "clients": 1,
                             "version": "3.0-fake8201", "uptime_s": 0})
        elif path.startswith("/result/"):
            raw = path.rsplit("/", 1)[-1]
            tid = int(raw) if raw.isdigit() else raw
            try:
                wait_s = float((qs.get("wait") or ["0"])[0])
            except Exception:
                wait_s = 0.0
            deadline = time.time() + max(0.0, min(wait_s, 30.0))
            while True:
                with LOCK:
                    payload = RESULTS.get(tid)
                if payload is not None:
                    self._json(200, payload)
                    return
                if time.time() >= deadline:
                    self._json(404, {"error": "not found"})
                    return
                time.sleep(0.05)
        elif path == "/next":
            try:
                wait_s = float((qs.get("wait") or ["0"])[0])
            except Exception:
                wait_s = 0.0
            deadline = time.time() + max(0.0, min(wait_s, 25.0))
            while True:
                with LOCK:
                    item = ITEMS.pop(0) if ITEMS else None
                if item is not None:
                    item.pop("client", None)
                    self._json(200, item)
                    return
                if time.time() >= deadline:
                    self.send_response(204)
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return
                time.sleep(0.05)
        else:
            self._json(404, {"error": "unknown"})

    def do_POST(self):
        if not self._gate():
            return
        data = self._body()
        path = urlparse(self.path).path
        if path == "/queue":
            log_task("/queue", data)
            tid = _next_id()
            with LOCK:
                RESULTS[tid] = make_payload(data)
            self._json(200, {"id": tid})
        elif path == "/call":
            log_task("/call", data)
            working = dict(data)
            working.pop("timeout", None)
            if working.pop("_force_504", None):
                self._json(504, {"ok": False, "error": "timeout", "id": _next_id()})
                return
            if working.pop("_force_legacy", None):
                self._json(404, {"error": "unknown"})
                return
            tid = _next_id()
            payload = make_payload(working)
            with LOCK:
                RESULTS[tid] = payload
            self._json(200, payload)
        elif path == "/done":
            tid = data.get("id")
            with LOCK:
                if tid is not None:
                    RESULTS[tid] = data.get("payload")
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "unknown"})


class Srv(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == "__main__":
    with open(LOGFILE, "w", encoding="utf-8") as f:
        f.write("")
    srv = Srv(("127.0.0.1", 8201), H)
    print("fake bridge 8201 ready", flush=True)
    srv.serve_forever()
