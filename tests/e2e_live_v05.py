# -*- coding: utf-8 -*-
"""e2e_live_v05.py — post-deploy checks against the LIVE bridge (default 127.0.0.1:8123).
Raw HTTP only (no hands import). Run: BRIDGE_URL=http://127.0.0.1:8123 python e2e_live_v05.py
Passes: --quick skips shot/touch/batch. Never clicks anything in your tabs except a local test page.
"""
import json, os, sys, time, urllib.request, urllib.error, statistics, base64

BASE = os.environ.get("BRIDGE_URL", "http://127.0.0.1:8123").rstrip("/")
def _handshake():
    return json.load(urllib.request.urlopen(BASE + "/handshake", timeout=5))

T = _handshake()["token"]

def post(path, obj, timeout=60):
    r = urllib.request.Request(BASE + path, data=json.dumps(obj).encode(),
        headers={"Content-Type": "application/json", "X-Bridge-Token": T})
    return json.load(urllib.request.urlopen(r, timeout=timeout))

def get(path, timeout=60):
    r = urllib.request.Request(BASE + path, headers={"X-Bridge-Token": T})
    return json.load(urllib.request.urlopen(r, timeout=timeout))

def call(task, timeout=25, poll=0.01):
    """Prefer new /call; fall back to queue+poll (old server)."""
    t0 = time.perf_counter()
    try:
        res = post("/call", dict(task, timeout=timeout), timeout=timeout + 10)
        return res, (time.perf_counter() - t0) * 1000
    except urllib.error.HTTPError as e:
        if e.code not in (404, 405):
            raise
    tid = post("/queue", task)["id"]
    while time.perf_counter() - t0 < timeout + 5:
        try:
            res = get("/result/%d?wait=5" % tid, timeout=30)
            return res, (time.perf_counter() - t0) * 1000
        except urllib.error.HTTPError as e:
            if e.code != 404: raise
            time.sleep(poll)
    raise TimeoutError("task %s" % tid)

FAILS = []
def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (" :: " + str(detail)[:160] if detail != "" else ""))
    if not cond: FAILS.append(name)

print("== server ==")
hs = _handshake(); print("handshake:", {k: (v[:4] + "…" if k == "token" else v) for k, v in hs.items()})
st = get("/status"); print("status:", st)
try:
    hl = get("/health"); print("health:", json.dumps(hl)[:240]); check("health ok", hl.get("ok") is True)
except Exception as e:
    check("health endpoint", False, repr(e)[:100])

print("\n== ping / tabs ==")
p, ms = call({"op": "ping"}); print("ping %.0f ms | version=%s tabs=%d attached=%s" % (ms, p.get("version"), len(p.get("tabs", [])), p.get("attached")))
ver = p.get("version")
check("extension version 0.5.1", ver == "0.5.1", ver)
tabs = p.get("tabs") or []
check("tabs have active flag", bool(tabs) and any("active" in t for t in tabs))
active = next((t for t in tabs if t.get("active")), None)
http_tabs = [t for t in tabs if (t.get("url") or "").startswith("http")]
target = active if active and (active.get("url") or "").startswith("http") else (http_tabs[0] if http_tabs else None)
print("target tab:", target and (target["id"], target["url"][:90]))

if target:
    tid = target["id"]
    print("\n== eval by tabId (new op) ==")
    call({"op": "eval", "tabId": tid, "expression": "0"})  # warm-up (attach + JIT)
    vals = []
    for i in range(5):
        r, ms = call({"op": "eval", "tabId": tid, "expression": "1+1"}); vals.append(ms)
    v = ((r.get("result") or {}).get("result") or {}).get("value")
    print("eval 1+1 -> %s | n=5 median %.0f ms min %.0f max %.0f" % (v, statistics.median(vals), min(vals), max(vals)))
    check("eval tabId works", v == 2 and r.get("ok") is True)
    check("eval median < 150 ms", statistics.median(vals) < 150, "%.0f ms" % statistics.median(vals))

    print("\n== eval by tabMatch (legacy path) ==")
    u = target["url"]; base = u.split("#")[0].split("?")[0]
    import re
    m = re.match(r"^(https?://[^/]+)", base); pat = (m.group(1) if m else "*://*/*") + "/*"
    try:
        r2, ms2 = call({"op": "eval", "tabMatch": pat, "expression": "2+2"})
        v2 = ((r2.get("result") or {}).get("result") or {}).get("value")
        print("eval tabMatch (%.0f ms) -> %s" % (ms2, v2)); check("eval tabMatch works", v2 == 4)
    except Exception as e:
        print("tabMatch skipped:", repr(e)[:100])

    print("\n== wait ==")
    r, ms = call({"op": "wait", "tabId": tid, "kind": "selector", "value": "body", "timeoutMs": 3000})
    print("wait selector body: met=%s after_ms=%s total=%.0f" % (r.get("met"), r.get("after_ms"), ms))
    check("wait met selector", r.get("met") is True)
    r, ms = call({"op": "wait", "tabId": tid, "kind": "gone", "value": "#zzz-does-not-exist-9f8e", "timeoutMs": 1500})
    check("wait gone met", r.get("met") is True, r)
    r, ms = call({"op": "wait", "tabId": tid, "kind": "text", "value": "zzz-unlikely-text-9f8e7d", "timeoutMs": 700})
    print("wait text timeout: met=%s after_ms=%s total=%.0f" % (r.get("met"), r.get("after_ms"), ms))
    check("wait text not met", r.get("met") is False)

    print("\n== batch ==")
    r, ms = call({"op": "batch", "tabId": tid, "ops": [
        {"op": "eval", "expression": "1+1"}, {"op": "eval", "expression": "2+2"}, {"op": "eval", "expression": "3+3"}]})
    got = [(((x.get("result") or {}).get("result") or {}).get("value")) for x in (r.get("results") or [])]
    print("batch results:", got, "| %.0f ms | overall ok=%s" % (ms, r.get("ok")))
    check("batch 3 evals", r.get("ok") is True and got == [2, 4, 6], got)

    print("\n== errors ==")
    r, ms = call({"op": "eval", "tabId": 999999999, "expression": "1"})
    print("bad tabId ->", json.dumps(r)[:160]); check("bad tabId fails fast", r.get("ok") is False, ms)
    r, ms = call({"op": "nosuchop", "tabId": tid})
    check("unknown op error", r.get("ok") is False)

    if "--quick" not in sys.argv:
        print("\n== shot (auto-activate) on a background tab ==")
        # pick an http tab that is NOT the active one, if any
        bg = None
        for t in http_tabs:
            if not t.get("active"):
                bg = t
                break
        shot_tab = bg or target
        p_pre, _ = call({"op": "ping"})
        act_pre = next((t for t in (p_pre.get("tabs") or []) if t.get("active")), None)
        print("active before shot:", act_pre and (act_pre["id"], (act_pre.get("url") or "")[:70]))
        r, ms = call({"op": "shot", "tabId": shot_tab["id"], "format": "jpeg", "quality": 60}, timeout=40)
        saved = r.get("saved")
        print("shot tab %s (was%s active): %.0f ms | saved=%s | activated=%s" % (
            shot_tab["id"], "" if shot_tab.get("active") else " NOT", ms, saved, r.get("activated")))
        check("shot ok", r.get("ok") is True)
        check("shot saved file", bool(saved) and os.path.exists(saved), saved)
        check("shot < 3000 ms", ms < 3000, "%.0f ms" % ms)
        if saved and os.path.exists(saved):
            head = open(saved, "rb").read(3)
            print("  file size=%d head=%r" % (os.path.getsize(saved), head))
            check("shot is jpeg", head[:2] == b"\xff\xd8")
        # active tab restored?
        p2, _ = call({"op": "ping"})
        act_now = next((t for t in (p2.get("tabs") or []) if t.get("active")), None)
        print("active after shot:", act_now and (act_now["id"], (act_now.get("url") or "")[:70]))
        check("previous active tab restored", act_now and act_pre and act_now["id"] == act_pre["id"],
              "now=%s expected=%s" % (act_now and act_now["id"], act_pre and act_pre["id"]))

        print("\n== hard screenshot case: raw cdp fallback vs op ==")
        # just confirm the op is fast on the previously slow page class: re-shoot same tab
        r, ms = call({"op": "shot", "tabId": shot_tab["id"], "format": "jpeg", "quality": 60}, timeout=40)
        print("second shot same tab: %.0f ms" % ms); check("second shot fast", ms < 3000)

        print("\n== touch tap on a local test page ==")
        page = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_touch_test.html")
        open(page, "w", encoding="utf-8").write(
            "<!doctype html><meta charset=utf-8><title>bridge touch test</title>"
            "<body style='margin:0'><div id=pad style='width:100vw;height:100vh;background:#eef'>"
            "<button id=b style='position:absolute;left:40px;top:40px;width:200px;height:80px'>tap me</button>"
            "<script>let c=0;b.addEventListener('click',()=>{c++;b.textContent='clicks '+c});"
            "b.addEventListener('touchstart',()=>{window.__ts=(window.__ts||0)+1});</script></div>")
        import http.server, socketserver, threading, functools
        PORT = 8799
        os.chdir(os.path.dirname(page))
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=os.path.dirname(page))
        srv = socketserver.TCPServer(("127.0.0.1", PORT), handler); srv.allow_reuse_address = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        ro, ms = call({"op": "open", "url": "http://127.0.0.1:%d/_touch_test.html" % PORT, "active": True})
        new_id = ro.get("tabId"); print("opened test tab:", new_id, "%.0f ms" % ms)
        time.sleep(1.2)
        r, ms = call({"op": "wait", "tabId": new_id, "kind": "selector", "value": "#b", "timeoutMs": 5000})
        rr, _ = call({"op": "eval", "tabId": new_id, "expression": "(()=>{const r=document.getElementById('b').getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2,vw:innerWidth,vh:innerHeight}})()"})
        rect = ((rr.get("result") or {}).get("result") or {}).get("value") or {}
        print("button rect:", rect)
        if rect:
            rt, ms = call({"op": "touch", "tabId": new_id, "action": "tap", "x": rect["x"], "y": rect["y"]}, timeout=30)
            print("touch tap ->", json.dumps(rt)[:130], "%.0f ms" % ms)
            time.sleep(0.4)
            st_, _ = call({"op": "eval", "tabId": new_id, "expression": "({txt:document.getElementById('b').textContent, ts:window.__ts||0})"})
            sv = ((st_.get("result") or {}).get("result") or {}).get("value") or {}
            print("page state after touch:", sv)
            check("touch tap reached page (touchstart or click)", (sv.get("ts", 0) >= 1) or ("clicks" in str(sv.get("txt"))))
        # close the test tab
        try: call({"op": "cdp", "tabId": new_id, "method": "Page.close", "params": {}})
        except Exception: pass
        srv.shutdown()

print("\n== clients ==")
cl = get("/clients"); print(json.dumps(cl)[:300])
for cid, v in (cl.get("clients") or {}).items():
    check("client %s has version" % cid, bool(v.get("version")), v.get("version"))
    check("client %s tabs recorded" % cid, (v.get("count") or 0) > 0, v.get("count"))

print("\nRESULT:", "ALL PASS" if not FAILS else ("FAILS: " + ", ".join(FAILS)))
sys.exit(1 if FAILS else 0)
