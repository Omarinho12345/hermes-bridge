# -*- coding: utf-8 -*-
# Bridge server v3.0 — localhost, token-gated. Companion to the Hermes Bridge extension.
# v3.0 adds long-polling (GET /next?wait=N, GET /result/<id>?wait=N), blocking POST /call,
# RESULTS pruning, log rotation, GET /health, and env overrides (BRIDGE_PORT, BRIDGE_DIR,
# BRIDGE_RESULTS_MAX, BRIDGE_LOG_MAX_MB). Backwards compatible with extension v0.4.4.
# Client routing (v2.1, unchanged): the extension identifies itself (X-Bridge-Client) and a
# task can be addressed to one client ({"client": "<id>"}).
#
# Security model (unchanged):
#  - binds 127.0.0.1 ONLY            -> unreachable from LAN / internet
#  - Host header must be 127.0.0.1/localhost -> blocks DNS-rebinding attacks
#  - token required on every endpoint except GET /handshake
#  - POSTs must be Content-Type: application/json
#  - NO CORS headers are ever sent   -> webpages can never read ANY response
import json, threading, os, base64, secrets, hmac, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

VERSION = "3.0"
PORT = int(os.environ.get("BRIDGE_PORT", "8123"))
DIR = os.environ.get("BRIDGE_DIR") or os.path.dirname(os.path.abspath(__file__))
try:
    os.makedirs(DIR, exist_ok=True)
except Exception:
    pass
LOG = os.path.join(DIR, "bridge_log.jsonl")
LOG1 = os.path.join(DIR, "bridge_log.1.jsonl")
TOKEN_FILE = os.path.join(DIR, "bridge_token.txt")
MAX_BODY = 16 * 1024 * 1024
RESULTS_MAX = int(os.environ.get("BRIDGE_RESULTS_MAX", "2000"))
try:
    LOG_MAX_BYTES = int(float(os.environ.get("BRIDGE_LOG_MAX_MB", "20")) * 1024 * 1024)
except Exception:
    LOG_MAX_BYTES = 20 * 1024 * 1024
GOOD_HOSTS = {"127.0.0.1:%d" % PORT, "localhost:%d" % PORT, "127.0.0.1", "localhost", "[::1]:%d" % PORT, "[::1]"}
START = time.time()

def load_token():
    try:
        t = open(TOKEN_FILE, "r", encoding="utf-8").read().strip()
        if t:
            return t
    except Exception:
        pass
    t = secrets.token_urlsafe(24)
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        f.write(t)
    return t

TOKEN = load_token()
ITEMS = []            # queued tasks: {"id":.., "client": <id or None>, ...}
CLIENTS = {}          # cid -> {"last": ts, "tabs": [...], "version": str, "attached": [...]}
RESULTS = {}
LOCK = threading.Lock()
COND = threading.Condition(LOCK)
LOG_LOCK = threading.Lock()
COUNTER = {"n": 0}

def _append_log(line):
    # File I/O only; caller must NOT hold COND. Rotation guarded by LOG_LOCK.
    try:
        with LOG_LOCK:
            try:
                if os.path.exists(LOG) and os.path.getsize(LOG) > LOG_MAX_BYTES:
                    os.replace(LOG, LOG1)
            except Exception:
                pass
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass

def _id_key(k):
    if isinstance(k, int) and not isinstance(k, bool):
        return (0, k, "")
    try:
        return (0, int(k), "")
    except Exception:
        return (1, 0, str(k))

def _prune_locked():
    # Caller must hold COND.
    excess = len(RESULTS) - RESULTS_MAX
    if excess > 0:
        for k in sorted(RESULTS.keys(), key=_id_key)[:excess]:
            RESULTS.pop(k, None)

def _pick_locked(cid):
    # Caller must hold COND.
    for i, it in enumerate(ITEMS):
        if not it.get("client") or it.get("client") == cid:
            return ITEMS.pop(i)
    return None

def _clients_snapshot():
    # Caller must hold COND. Returns the per-client mapping used by /clients and /health.
    now = time.time()
    out = {}
    for k, v in CLIENTS.items():
        tabs = v.get("tabs") or []
        if not isinstance(tabs, list):
            tabs = []
        urls = []
        for t in tabs[:12]:
            if isinstance(t, dict):
                urls.append(str(t.get("url", ""))[:90])
            elif isinstance(t, str):
                urls.append(t[:90])
            else:
                urls.append("")
        att = v.get("attached")
        last_ts = v.get("last")
        out[k] = {
            "last": round(now - last_ts, 1) if isinstance(last_ts, (int, float)) else 0.0,
            "tabs": urls,
            "count": len(tabs),
            "version": str(v.get("version") or ""),
            "attached": list(att) if isinstance(att, list) else [],
        }
    return out

class _Srv(ThreadingHTTPServer):
    daemon_threads = True

class H(BaseHTTPRequestHandler):
    server_version = "BridgeServer/3.0"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _gate(self, need_token=True):
        host = (self.headers.get("Host") or "").strip().lower()
        if host not in GOOD_HOSTS:
            self._json(403, {"error": "bad host"})
            return False
        if need_token:
            got = self.headers.get("X-Bridge-Token") or ""
            if not hmac.compare_digest(got, TOKEN):
                self._json(401, {"error": "missing/invalid token", "hint": "GET /handshake"})
                return False
        return True

    def _cid(self):
        return (self.headers.get("X-Bridge-Client") or "default").strip()[:64]

    def _wait_param(self, qs, cap):
        raw = (qs.get("wait") or [None])[0]
        try:
            w = float(raw) if raw is not None else 0.0
        except Exception:
            w = 0.0
        if w != w or w < 0:  # NaN or negative
            w = 0.0
        return min(w, float(cap))

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        if path == "/handshake":
            if not self._gate(need_token=False):
                return
            self._json(200, {"token": TOKEN, "version": VERSION})
            return
        if not self._gate():
            return
        if path == "/next":
            cid = self._cid()
            ver = (self.headers.get("X-Bridge-Version") or "").strip()[:64]
            wait = self._wait_param(qs, 25)
            pick = None
            with COND:
                entry = CLIENTS.setdefault(cid, {})
                entry["last"] = time.time()
                if ver:
                    entry["version"] = ver
                deadline = time.time() + wait if wait > 0 else None
                while True:
                    pick = _pick_locked(cid)
                    if pick is not None:
                        break
                    if deadline is None:
                        break
                    remaining = deadline - time.time()
                    if remaining <= 0:
                        break
                    COND.wait(remaining)
            if pick is None:
                self.send_response(204)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            pick.pop("client", None)
            self._json(200, pick)
        elif path == "/clients":
            with COND:
                out = _clients_snapshot()
            self._json(200, {"clients": out})
        elif path == "/status":
            with COND:
                obj = {"queued": len(ITEMS), "done": len(RESULTS), "clients": len(CLIENTS),
                       "version": VERSION, "uptime_s": round(time.time() - START, 1)}
            self._json(200, obj)
        elif path == "/health":
            with COND:
                obj = {"ok": True, "version": VERSION, "uptime_s": round(time.time() - START, 1),
                       "queued": len(ITEMS), "inflight": len(ITEMS), "done": len(RESULTS),
                       "clients": _clients_snapshot()}
            self._json(200, obj)
        elif path.startswith("/result/"):
            raw = path.rsplit("/", 1)[-1]
            tid = int(raw) if raw.isdigit() else raw
            wait = self._wait_param(qs, 30)
            result = None
            with COND:
                deadline = time.time() + wait if wait > 0 else None
                while True:
                    result = RESULTS.get(tid)
                    if result is not None:
                        break
                    if deadline is None:
                        break
                    remaining = deadline - time.time()
                    if remaining <= 0:
                        break
                    COND.wait(remaining)
            if result is None:
                self._json(404, {"error": "not found"})
            else:
                self._json(200, result)
        else:
            self._json(404, {"error": "unknown"})

    def do_POST(self):
        if not self._gate():
            return
        ct = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ct != "application/json":
            self._json(415, {"error": "Content-Type must be application/json"})
            return
        try:
            ln = int(self.headers.get("Content-Length") or 0)
        except Exception:
            self._json(400, {"error": "bad Content-Length"})
            return
        if ln < 0:
            self._json(400, {"error": "bad Content-Length"})
            return
        if ln > MAX_BODY:
            self._json(413, {"error": "body too large"})
            return
        body = self.rfile.read(ln) if ln else b"{}"
        try:
            data = json.loads(body.decode("utf-8") or "{}")
        except Exception:
            self._json(400, {"error": "bad json"})
            return
        if not isinstance(data, dict):
            self._json(400, {"error": "bad body"})
            return
        parsed_path = urlparse(self.path).path
        if parsed_path == "/queue":
            with COND:
                COUNTER["n"] += 1
                tid = COUNTER["n"]
                data["id"] = tid
                ITEMS.append(data)
                COND.notify_all()
            self._json(200, {"id": tid})
        elif parsed_path == "/call":
            raw_timeout = data.pop("timeout", 25)
            try:
                timeout = float(raw_timeout)
            except Exception:
                timeout = 25.0
            if timeout != timeout:  # NaN
                timeout = 25.0
            timeout = max(1.0, min(120.0, timeout))
            with COND:
                COUNTER["n"] += 1
                tid = COUNTER["n"]
                data["id"] = tid
                ITEMS.append(data)
                COND.notify_all()
                deadline = time.time() + timeout
                result = None
                while True:
                    result = RESULTS.get(tid)
                    if result is not None:
                        break
                    remaining = deadline - time.time()
                    if remaining <= 0:
                        break
                    COND.wait(remaining)
            if result is None:
                self._json(504, {"ok": False, "error": "timeout", "id": tid})
            else:
                self._json(200, result)
        elif parsed_path == "/done":
            tid = data.get("id")
            payload = data.get("payload")
            cid = self._cid()
            tabs = None
            attached = None
            try:
                if isinstance(payload, dict):
                    r = payload.get("result")
                    try:
                        if isinstance(r, dict) and isinstance(r.get("data"), str) and len(r["data"]) > 1000:
                            p = os.path.join(DIR, "shot_%s.png" % tid)
                            with open(p, "wb") as f:
                                f.write(base64.b64decode(r["data"]))
                            payload["saved"] = p
                            payload["result"]["data"] = "<saved %d chars to %s>" % (len(r["data"]), p)
                    except Exception:
                        pass
                    # v2.1 bug fix: ping/query return tabs/attached at the TOP level of payload.
                    tabs = payload.get("tabs")
                    if not isinstance(tabs, list) and isinstance(r, dict):
                        tabs = r.get("tabs")  # legacy nested fallback
                    attached = payload.get("attached")
            except Exception:
                pass
            if tid is not None:
                # Log before waking waiters so the line is flushed by the time /call returns.
                # File I/O happens outside COND.
                try:
                    _append_log(json.dumps({"id": tid, "client": cid, "payload": payload}, ensure_ascii=False) + "\n")
                except Exception:
                    pass
                with COND:
                    if isinstance(tabs, list) or isinstance(attached, list):
                        entry = CLIENTS.setdefault(cid, {})
                        now = time.time()
                        if isinstance(tabs, list):
                            entry["tabs"] = list(tabs)
                        if isinstance(attached, list):
                            entry["attached"] = list(attached)
                        entry["seen"] = now
                        if not isinstance(entry.get("last"), (int, float)):
                            entry["last"] = now
                    RESULTS[tid] = payload
                    _prune_locked()
                    COND.notify_all()
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "unknown"})

if __name__ == "__main__":
    srv = _Srv(("127.0.0.1", PORT), H)
    print("bridge server v3.0 on 127.0.0.1:%d (token auth ON, client routing ON)" % PORT, flush=True)
    srv.serve_forever()
