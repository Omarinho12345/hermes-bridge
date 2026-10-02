# -*- coding: utf-8 -*-
# hands.py — Hermes Bridge client + human motion generator (v0.2.0)
# Requires extension v0.2.0 (gesture op) for gesture(); everything else works on v0.1.0.
import base64, json, math, os, random, time, urllib.request

BASE = "http://127.0.0.1:8123"
DEFAULT_TAB = "*://*.instagram.com/*"
TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge_token.txt")

def _token():
    """Read the bridge token (server writes bridge_token.txt beside this file).
    Falls back to a one-time /handshake if the file is missing."""
    try:
        t = open(TOKEN_FILE, "r", encoding="utf-8").read().strip()
        if t:
            return t
    except Exception:
        pass
    try:
        t = json.load(urllib.request.urlopen(BASE + "/handshake", timeout=5)).get("token", "")
        if t:
            with open(TOKEN_FILE, "w", encoding="utf-8") as f:
                f.write(t)
        return t
    except Exception:
        return ""

def _post(path, obj):
    req = urllib.request.Request(BASE + path, data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json",
                                          "X-Bridge-Token": _token()})
    return json.load(urllib.request.urlopen(req, timeout=20))

def _get(path):
    req = urllib.request.Request(BASE + path, headers={"X-Bridge-Token": _token()})
    return json.load(urllib.request.urlopen(req, timeout=20))

def queue(task):
    return _post("/queue", task)["id"]

def wait(tid, timeout=25.0):
    end = time.time() + timeout
    err = None
    while time.time() < end:
        try:
            return _get("/result/%d" % tid)
        except Exception as e:
            err = e
        time.sleep(0.4)
    raise TimeoutError("no result for task %s (%s)" % (tid, err))

def run(task, timeout=25.0):
    return wait(queue(task), timeout)

def ping():
    return run({"op": "ping"})

def detach():
    return run({"op": "detach"})

def cdp(tab_match, method, params=None, timeout=30.0):
    return run({"op": "cdp", "tabMatch": tab_match, "method": method, "params": params or {}},
               timeout=timeout)

def js(tab_match, expression, user_gesture=False):
    """Evaluate JS in the page, return the value (returnByValue)."""
    p = {"expression": expression, "returnByValue": True, "awaitPromise": True}
    if user_gesture:
        p["userGesture"] = True
    r = cdp(tab_match, "Runtime.evaluate", p)
    inner = r.get("result", {})
    if "exceptionDetails" in inner:
        raise RuntimeError("JS exception: %s" % json.dumps(inner["exceptionDetails"])[:400])
    return inner.get("result", {}).get("value")

def shot(tab_match, clip=None, quality=72, path=None):
    """Screenshot (optionally clipped). Returns bytes; writes to path if given.
    NOTE: the bridge server auto-saves big screenshots to shot_<id>.png and replaces
    payload['result']['data'] with a placeholder — so read payload['saved']."""
    params = {"format": "jpeg", "quality": quality}
    if clip:
        params["clip"] = clip
    r = cdp(tab_match, "Page.captureScreenshot", params, timeout=35.0)
    saved = r.get("saved")
    if isinstance(saved, str) and os.path.exists(saved):
        with open(saved, "rb") as f:
            data = f.read()
    else:
        data = base64.b64decode((r.get("result") or {}).get("data", ""))
    if path:
        with open(path, "wb") as f:
            f.write(data)
    return data

def gesture(tab_match, path, click=None, timeout=40.0):
    """Dispatch a batched mouse path; click = {"button":"left","holdMs":85} or None."""
    task = {"op": "gesture", "tabMatch": tab_match, "path": path}
    if click:
        task["click"] = click
    return run(task, timeout=timeout)

# ---------------------------------------------------------------- motion ------
def human_path(x0, y0, x1, y1, rng=None, base_dt=9):
    """Human-like reach: curved bezier + micro-jitter + slight overshoot/correction,
    ease-in-out timing (slow start, fast middle, slow arrival). Returns [[x,y,dt],...]."""
    rng = rng or random.Random()
    dx, dy = x1 - x0, y1 - y0
    dist = math.hypot(dx, dy) or 1.0
    ux, uy = dx / dist, dy / dist
    px, py = -uy, ux
    bow = rng.uniform(0.07, 0.20) * dist * rng.choice([-1, 1])   # arc side + depth
    cx = (x0 + x1) / 2 + px * bow
    cy = (y0 + y1) / 2 + py * bow
    n = max(24, min(85, int(dist / 7) + rng.randint(0, 10)))
    over = rng.uniform(2.0, 6.0)                                  # overshoot px
    pts = []
    jx = jy = 0.0
    for i in range(1, n + 1):
        t = i / n
        inv = 1.0 - t
        bx = inv * inv * x0 + 2 * inv * t * cx + t * t * x1        # quadratic bezier
        by = inv * inv * y0 + 2 * inv * t * cy + t * t * y1
        if 0.86 < t < 0.995:                                      # overshoot & correct
            k = (t - 0.86) / 0.14
            bx += ux * over * k
            by += uy * over * k
        jx = max(-1.2, min(1.2, jx + rng.gauss(0, 0.42)))         # smooth micro-jitter
        jy = max(-1.2, min(1.2, jy + rng.gauss(0, 0.42)))
        speed = 0.2 + 0.8 * abs(math.sin(math.pi * t))            # 0..1, peak mid-reach
        dt = int(base_dt / speed)
        dt = max(5, min(70, dt + rng.randint(-3, 3)))
        pts.append([round(bx + jx, 1), round(by + jy, 1), dt])
    pts.append([x1, y1, rng.randint(70, 140)])                    # settle on target
    return pts
