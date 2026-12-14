# -*- coding: utf-8 -*-
# probe_mcp.py — self-test for agent/mcp_server.py (stdio MCP, v0.5.0)
# Starts a tiny fake bridge (http.server on 127.0.0.1:8202 implementing
# /handshake, /call, /health with canned ping/eval/health results), spawns
# mcp_server.py as a subprocess with BRIDGE_URL=http://127.0.0.1:8202, and
# drives it over stdin/stdout: initialize, notifications/initialized,
# tools/list (16 tools), tools/call ping, tools/call eval {"1+1"},
# tools/call unknown-tool, then an unknown JSON-RPC method.
# Asserts valid JSON-RPC responses, isError for the unknown tool, and that
# NO non-JSON line ever appears on the server's stdout. Stops the fake.
# NO live bridge traffic (8123 untouched). Exit 0 iff all checks pass.
import json, os, queue, subprocess, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
AGENT = os.path.join(HERE, "..", "agent")
MCP = os.path.join(AGENT, "mcp_server.py")
TOKEN_FILE = os.path.join(AGENT, "bridge_token.txt")
URL = "http://127.0.0.1:8202"
TOKEN = "testtoken8202"
EXPECTED_TOOLS = ["ping", "look", "click", "type", "keys", "scroll", "nav",
                  "open", "eval", "shot", "wait", "touch", "batch", "tabs",
                  "health", "detach"]

CHECKS = []
NON_JSON_LINES = []


def check(name, cond, detail=""):
    CHECKS.append((name, bool(cond)))
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, detail if not cond else ""))


# --------------------------------------------------------------- fake bridge --

class FakeHandler(BaseHTTPRequestHandler):
    server_version = "FakeBridge8202"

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

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/handshake":
            self._json(200, {"token": TOKEN, "version": "3.0-fake8202"})
            return
        if not self._gate():
            return
        if path == "/health":
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "unknown"})

    def do_POST(self):
        if not self._gate():
            return
        ln = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(ln) if ln > 0 else b"{}"
        try:
            task = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            task = {}
        if not isinstance(task, dict):
            task = {}
        if self.path.split("?", 1)[0] != "/call":
            self._json(404, {"error": "unknown"})
            return
        op = task.get("op")
        if op == "ping":
            self._json(200, {"ok": True, "version": "0.5.0",
                             "tabs": [{"id": 1, "url": "https://x", "title": "t", "active": True}],
                             "attached": []})
        elif op in ("eval", "evalId"):
            self._json(200, {"ok": True, "tabId": task.get("tabId", 1), "url": "https://x",
                             "result": {"result": {"type": "number", "value": 2}}})
        elif op == "cdp":
            if (task.get("method") or "") == "Runtime.evaluate":
                self._json(200, {"ok": True, "tabId": task.get("tabId", 1), "url": "https://x",
                                 "result": {"result": {"type": "number", "value": 2}}})
            else:
                self._json(200, {"ok": True, "tabId": task.get("tabId", 1), "url": "https://x",
                                 "result": {}})
        elif op == "detach":
            self._json(200, {"ok": True, "detached": []})
        else:
            self._json(200, {"ok": False, "error": "unknown op " + str(op)})


class FakeSrv(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


# ---------------------------------------------------------------- MCP client --

def recv_json(lines_q, timeout=15):
    """Next stdout line -> parsed JSON (records non-JSON lines). Returns
    (obj_or_None, raw_line_str). Raises TimeoutError / EOFError."""
    item = lines_q.get(timeout=timeout)
    if item is None:
        raise EOFError("mcp_server stdout closed")
    raw = item.decode("utf-8", errors="replace").strip()
    if not raw:
        return recv_json(lines_q, timeout=timeout)
    try:
        return json.loads(raw), raw
    except Exception:
        NON_JSON_LINES.append(raw)
        return None, raw


def send(proc, obj):
    proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
    proc.stdin.flush()


def tool_text(resp):
    try:
        return resp["result"]["content"][0]["text"]
    except Exception:
        return ""


def main():
    backup = None
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "rb") as f:
            backup = f.read()
    srv = None
    proc = None
    lines_q = queue.Queue()
    try:
        srv = FakeSrv(("127.0.0.1", 8202), FakeHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        ready = False
        for _ in range(50):
            try:
                urllib.request.urlopen(URL + "/handshake", timeout=1)
                ready = True
                break
            except Exception:
                time.sleep(0.1)
        check("fake bridge ready on 8202", ready and os.path.exists(MCP),
              "ready=%r mcp_exists=%r" % (ready, os.path.exists(MCP)))
        if not ready:
            return 1

        env = dict(os.environ)
        env["BRIDGE_URL"] = URL
        proc = subprocess.Popen([sys.executable, MCP], cwd=AGENT, env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)

        def _reader():
            try:
                for line in proc.stdout:
                    lines_q.put(line)
            except Exception:
                pass
            lines_q.put(None)

        threading.Thread(target=_reader, daemon=True).start()

        # initialize -> echo protocolVersion, capabilities, serverInfo
        send(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "probe_mcp", "version": "0"}}})
        r, _raw = recv_json(lines_q)
        res = (r or {}).get("result") or {}
        check("initialize echoes protocolVersion + capabilities + serverInfo",
              r is not None and r.get("id") == 1
              and res.get("protocolVersion") == "2025-06-18"
              and res.get("capabilities") == {"tools": {}}
              and (res.get("serverInfo") or {}).get("name") == "hermes-bridge"
              and (res.get("serverInfo") or {}).get("version") == "0.5.0",
              "resp=%s" % (str(r)[:300],))

        # notifications/initialized -> NO reply (next line must be tools/list)
        send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

        # tools/list -> exactly the 16 contract tools, in order
        send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        r, _raw = recv_json(lines_q)
        tools = ((r or {}).get("result") or {}).get("tools") or []
        names = [t.get("name") for t in tools if isinstance(t, dict)]
        schemas_ok = all(isinstance(t.get("inputSchema"), dict)
                         and t["inputSchema"].get("type") == "object"
                         and isinstance(t["inputSchema"].get("properties"), dict)
                         for t in tools if isinstance(t, dict))
        look = next((t for t in tools if t.get("name") == "look"), {})
        tab_anyof = (((look.get("inputSchema") or {}).get("properties") or {})
                     .get("tab") or {}).get("anyOf") or []
        tab_types = sorted(x.get("type") for x in tab_anyof if isinstance(x, dict))
        check("tools/list has 16 tools (ping..detach, in order) + object schemas + tab anyOf",
              r is not None and r.get("id") == 2 and names == EXPECTED_TOOLS
              and len(names) == 16 and schemas_ok and tab_types == ["integer", "string"],
              "names=%r schemas_ok=%r tab_types=%r" % (names, schemas_ok, tab_types))

        # tools/call ping -> fake ping payload (version + tab), isError false
        send(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "ping", "arguments": {}}})
        r, _raw = recv_json(lines_q)
        txt = tool_text(r or {})
        check("tools/call ping ok (0.5.0 + tab https://x)",
              r is not None and r.get("id") == 3
              and ((r.get("result") or {}).get("isError") is False)
              and "0.5.0" in txt and "https://x" in txt,
              "resp=%s txt=%s" % (str(r)[:300], txt[:120]))

        # tools/call eval 1+1 (no tab -> active tab 1 from ping, fake returns 2)
        send(proc, {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                    "params": {"name": "eval", "arguments": {"expression": "1+1"}}})
        r, _raw = recv_json(lines_q)
        txt = tool_text(r or {})
        val = None
        try:
            val = json.loads(txt)
        except Exception:
            val = txt.strip()
        check("tools/call eval 1+1 -> 2, isError false",
              r is not None and r.get("id") == 4
              and ((r.get("result") or {}).get("isError") is False) and val == 2,
              "resp=%s txt=%s" % (str(r)[:300], txt[:120]))

        # tools/call unknown tool -> tool-level isError true (not JSON-RPC error)
        send(proc, {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                    "params": {"name": "no-such-tool", "arguments": {}}})
        r, _raw = recv_json(lines_q)
        txt = tool_text(r or {})
        check("tools/call unknown-tool -> isError true",
              r is not None and r.get("id") == 5 and "error" not in r
              and ((r.get("result") or {}).get("isError") is True)
              and "no-such-tool" in txt,
              "resp=%s txt=%s" % (str(r)[:300], txt[:120]))

        # unknown JSON-RPC method -> -32601
        send(proc, {"jsonrpc": "2.0", "id": 6, "method": "no/such/method", "params": {}})
        r, _raw = recv_json(lines_q)
        err = (r or {}).get("error") or {}
        check("unknown method -> -32601",
              r is not None and r.get("id") == 6 and err.get("code") == -32601,
              "resp=%s" % (str(r)[:300],))

        # JSON-RPC ping method -> {}
        send(proc, {"jsonrpc": "2.0", "id": 7, "method": "ping"})
        r, _raw = recv_json(lines_q)
        check("JSON-RPC ping -> {}",
              r is not None and r.get("id") == 7 and (r.get("result") == {}),
              "resp=%s" % (str(r)[:300],))

        # unparseable line -> -32700 with id null
        proc.stdin.write(b"this is not json\n")
        proc.stdin.flush()
        r, _raw = recv_json(lines_q)
        err = (r or {}).get("error") or {}
        check("parse error -> -32700 (id null)",
              r is not None and r.get("id") is None and err.get("code") == -32700,
              "resp=%s" % (str(r)[:300],))
    except Exception as e:
        check("probe completed without exception", False, "%s: %s" % (type(e).__name__, e))
    finally:
        # Close MCP stdin (EOF -> clean exit), drain any remaining stdout
        # lines into the queue, then reap the process.
        if proc is not None:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            # Reader thread pushes a None sentinel at EOF; drain until it.
            try:
                while True:
                    item = lines_q.get(timeout=3)
                    if item is None:
                        break
                    raw = item.decode("utf-8", errors="replace").strip()
                    if raw:
                        try:
                            json.loads(raw)
                        except Exception:
                            NON_JSON_LINES.append(raw)
            except Exception:
                pass
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
        try:
            if backup is None:
                if os.path.exists(TOKEN_FILE):
                    os.remove(TOKEN_FILE)
            else:
                with open(TOKEN_FILE, "wb") as f:
                    f.write(backup)
        except Exception:
            pass

    check("no non-JSON line on stdout", not NON_JSON_LINES,
          "bad=%r" % (NON_JSON_LINES[:3],))
    passed = sum(1 for _n, ok in CHECKS if ok)
    print("%d/%d checks passed" % (passed, len(CHECKS)))
    return 0 if passed == len(CHECKS) and CHECKS else 1


if __name__ == "__main__":
    sys.exit(main())
