# -*- coding: utf-8 -*-
"""After-benchmark against the live v0.5.1 bridge: same probes as the pre-change baseline."""
import json, time, urllib.request, statistics, subprocess, os

B = "http://127.0.0.1:8123"
T = json.load(urllib.request.urlopen(B + "/handshake"))["token"]

def post(p, o, t=40):
    r = urllib.request.Request(B + p, data=json.dumps(o).encode(),
        headers={"Content-Type": "application/json", "X-Bridge-Token": T})
    return json.load(urllib.request.urlopen(r, timeout=t))

def get(p, t=40):
    r = urllib.request.Request(B + p, headers={"X-Bridge-Token": T})
    return json.load(urllib.request.urlopen(r, timeout=t))

def bench(name, task, n=5):
    vals = []
    last = None
    for i in range(n):
        t0 = time.perf_counter()
        try:
            last = post("/call", dict(task, timeout=25))
        except Exception as e:
            print("%-30s FAIL %s" % (name, repr(e)[:90])); return None
        except Exception as e:
            print("%-30s FAIL %s" % (name, repr(e)[:120])); return None
        vals.append((time.perf_counter() - t0) * 1000); time.sleep(0.1)
    print("%-30s n=%d min=%6.1f median=%6.1f max=%6.1f ms" % (name, n, min(vals), statistics.median(vals), max(vals)))
    return last

ping = bench("ping", {"op": "ping"}, 5)
print("  ping version:", ping.get("version"))
p = post("/call", {"op": "ping", "timeout": 10})
tabs = [t for t in p.get("tabs", []) if (t.get("url") or "").startswith("http")]
tid = tabs[0]["id"] if tabs else None
print("target:", tid, (tabs[0]["url"][:70] if tabs else ""))

if tid:
    bench("eval (tabId)", {"op": "eval", "tabId": tid, "expression": "1+1"}, 5)
    mapjs = r"""(() => {
      const seen = new Set(); const els = []; const out = [];
      const sel = 'a, button, input, textarea, select, summary, [role="button"], [role="link"], [role="tab"], [role="option"], [role="menuitem"], [contenteditable="true"], [tabindex]';
      document.querySelectorAll(sel).forEach(el => { const r = el.getBoundingClientRect(); if (r.width<6||r.height<6) return; els.push(el); out.push(1); });
      window.__hermesEls = els; return {n: out.length};
    })()"""
    r = bench("look-map JS", {"op": "eval", "tabId": tid, "expression": mapjs}, 5)
    # background-tab shot via the new shot op (pick a non-active http tab)
    nonactive = [t for t in tabs if not t.get("active")]
    stab = (nonactive[0] if nonactive else tabs[0])["id"]
    r = bench("shot op (bg tab, auto-activate)", {"op": "shot", "tabId": stab, "format": "jpeg", "quality": 60}, 3)
    if r: print("  saved:", os.path.basename(r.get("saved") or "?"), "activated:", r.get("activated"))

# CLI wall time (python startup + HTTP + exit)
AG = r"C:\Users\omaro\Downloads\bridge-oss\agent"
walls = []
for i in range(3):
    t0 = time.perf_counter()
    subprocess.run(["python", "bridge.py", "eval", "1+1", "--tab", str(tid)], cwd=AG, capture_output=True, text=True)
    walls.append((time.perf_counter() - t0) * 1000)
print("%-30s n=3 min=%6.1f median=%6.1f max=%6.1f ms" % ("CLI `bridge.py eval` (wall)", min(walls), statistics.median(walls), max(walls)))
print("status:", json.dumps(get("/status")))
