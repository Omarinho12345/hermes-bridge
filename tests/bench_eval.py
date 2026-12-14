# -*- coding: utf-8 -*-
"""Measure eval latency per tab: cold attach vs warm, heavy vs light pages."""
import json, time, urllib.request, statistics

B = "http://127.0.0.1:8123"
T = json.load(urllib.request.urlopen(B + "/handshake"))["token"]

def post(p, o, t=30):
    r = urllib.request.Request(B + p, data=json.dumps(o).encode(),
        headers={"Content-Type": "application/json", "X-Bridge-Token": T})
    return json.load(urllib.request.urlopen(r, timeout=t))

def get(p, t=30):
    r = urllib.request.Request(B + p, headers={"X-Bridge-Token": T})
    return json.load(urllib.request.urlopen(r, timeout=t))

def one(tid, expr="1+1"):
    t0 = time.perf_counter()
    r = post("/call", {"op": "eval", "tabId": tid, "expression": expr, "timeout": 20})
    return (time.perf_counter() - t0) * 1000, (((r.get("result") or {}).get("result") or {}).get("value"))

p = post("/call", {"op": "ping", "timeout": 10})
print("ping %.0f ms | attached=%s" % (0, p.get("attached")))
print("detach:", json.dumps(post("/call", {"op": "detach", "timeout": 10}))[:80])

for t in p.get("tabs", []):
    if not (t.get("url") or "").startswith("http"):
        continue
    tid = t["id"]
    cold, v = one(tid)
    warm = []
    for i in range(6):
        ms, v = one(tid); warm.append(ms)
    print("%-6s %-45s cold=%5.0f  warm: med=%5.1f min=%5.1f max=%5.1f  v=%s" % (
        tid, t["url"][:45], cold, statistics.median(warm), min(warm), max(warm), v))

# where is time spent inside the eval? try a trivial expression vs a DOM read
tid = next(t["id"] for t in p.get("tabs", []) if (t.get("url") or "").startswith("http"))
for expr, label in (("1", "literal"), ("performance.now()", "perf.now"),
                    ("document.readyState", "readyState"), ("document.querySelectorAll('*').length", "dom count"),
                    ("JSON.stringify({tid:1})", "json")):
    vals = [one(tid, expr)[0] for _ in range(4)]
    print("  expr %-34s median %.1f ms" % (label, statistics.median(vals)))
print("attached now:", post("/call", {"op": "ping", "timeout": 10}).get("attached"))
