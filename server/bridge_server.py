# -*- coding: utf-8 -*-
# Bridge server v2 — localhost:8123, token-gated. Companion to the Hermes Bridge extension.
#
# Security model (what each layer defends against):
#  - binds 127.0.0.1 ONLY            -> unreachable from LAN / internet
#  - Host header must be 127.0.0.1/localhost -> blocks DNS-rebinding attacks
#  - token required on every endpoint except GET /handshake -> blocks any caller who
#    cannot read that response (webpages are blocked by CORS from reading it)
#  - POSTs must be Content-Type: application/json -> a webpage's no-cors form POST is rejected
#  - NO CORS headers are ever sent   -> webpages can never read ANY response
#  - GET /handshake readable only by host-permission holders (the extension) or local
#    processes — same-machine processes are inside the trust boundary, by design
# Token: auto-generated on first run, stored in bridge_token.txt beside this file.
import json, queue, threading, os, base64, secrets, hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIR = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(DIR, "bridge_log.jsonl")
TOKEN_FILE = os.path.join(DIR, "bridge_token.txt")
MAX_BODY = 5 * 1024 * 1024
GOOD_HOSTS = {"127.0.0.1:8123", "localhost:8123", "127.0.0.1", "localhost", "[::1]:8123", "[::1]"}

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
Q = queue.Queue()
RESULTS = {}
LOCK = threading.Lock()
COUNTER = {"n": 0}

class H(BaseHTTPRequestHandler):
    server_version = "BridgeServer/2.0"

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

    def do_GET(self):
        if self.path.startswith("/handshake"):
            if not self._gate(need_token=False):
                return
            self._json(200, {"token": TOKEN, "version": "2.0"})
            return
        if not self._gate():
            return
        if self.path.startswith("/next"):
            try:
                task = Q.get_nowait()
                self._json(200, task)
            except queue.Empty:
                self.send_response(204)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
        elif self.path.startswith("/status"):
            self._json(200, {"queued": Q.qsize(), "done": len(RESULTS)})
        elif self.path.startswith("/result/"):
            tid = self.path.rsplit("/", 1)[-1]
            r = RESULTS.get(int(tid)) if tid.isdigit() else None
            if r is None:
                self._json(404, {"error": "not found"})
            else:
                self._json(200, r)
        else:
            self._json(404, {"error": "unknown"})

    def do_POST(self):
        if not self._gate():
            return
        ct = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ct != "application/json":
            self._json(415, {"error": "Content-Type must be application/json"})
            return
        ln = int(self.headers.get("Content-Length") or 0)
        if ln > MAX_BODY:
            self._json(413, {"error": "body too large"})
            return
        body = self.rfile.read(ln) if ln else b"{}"
        try:
            data = json.loads(body.decode("utf-8") or "{}")
        except Exception:
            self._json(400, {"error": "bad json"})
            return
        if self.path.startswith("/queue"):
            with LOCK:
                COUNTER["n"] += 1
                tid = COUNTER["n"]
            data["id"] = tid
            Q.put(data)
            self._json(200, {"id": tid})
        elif self.path.startswith("/done"):
            tid = data.get("id")
            payload = data.get("payload")
            # auto-save base64 screenshots returned by Page.captureScreenshot
            try:
                r = payload.get("result") if isinstance(payload, dict) else None
                if isinstance(r, dict) and isinstance(r.get("data"), str) and len(r["data"]) > 1000:
                    p = os.path.join(DIR, "shot_%s.png" % tid)
                    with open(p, "wb") as f:
                        f.write(base64.b64decode(r["data"]))
                    payload["saved"] = p
                    payload["result"]["data"] = "<saved %d chars to %s>" % (len(r["data"]), p)
            except Exception:
                pass
            if tid is not None:
                with LOCK:
                    RESULTS[tid] = payload
                try:
                    with open(LOG, "a", encoding="utf-8") as f:
                        f.write(json.dumps({"id": tid, "payload": payload}, ensure_ascii=False) + "\n")
                except Exception:
                    pass
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "unknown"})

if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", 8123), H)
    print("bridge server v2 on 127.0.0.1:8123 (token auth ON) | token starts: %s..." % TOKEN[:6], flush=True)
    srv.serve_forever()
