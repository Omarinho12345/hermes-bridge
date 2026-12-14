# -*- coding: utf-8 -*-
# hands.py — Hermes Bridge client + human motion generator (v0.5.0)
# Works with extension v0.5.0 (eval/shot/wait/touch/batch ops, tabId addressing)
# and falls back to the v0.4.4 shapes (evalId, raw CDP evaluate, legacy
# Page.captureScreenshot, legacy queue+result polling) when the peer is old.
import base64, json, math, os, random, re, time, urllib.error, urllib.request

BASE = (os.environ.get("BRIDGE_URL") or "http://127.0.0.1:8123").rstrip("/")
DEFAULT_TAB = None
TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge_token.txt")


class BridgeHTTPError(Exception):
    """HTTP error from the bridge server, carrying the status code and body."""

    def __init__(self, code, payload, path=""):
        super().__init__("HTTP %s on %s: %s" % (code, path, payload))
        self.code = code
        self.payload = payload
        self.path = path


def _handshake():
    try:
        t = json.load(urllib.request.urlopen(BASE + "/handshake", timeout=5)).get("token", "")
    except Exception:
        return ""
    if t:
        try:
            with open(TOKEN_FILE, "w", encoding="utf-8") as f:
                f.write(t)
        except Exception:
            pass
    return t


def _token(force=False):
    """Read the bridge token (server writes bridge_token.txt beside this file).

    Falls back to a one-time /handshake if the file is missing. With force=True
    always re-handshakes and rewrites the token file (used after a 401)."""
    if not force:
        try:
            t = open(TOKEN_FILE, "r", encoding="utf-8").read().strip()
            if t:
                return t
        except Exception:
            pass
    return _handshake()


def _request(method, path, obj=None, timeout=30, _retry=True):
    headers = {"X-Bridge-Token": _token()}
    data = None
    if method != "GET":
        data = json.dumps(obj if obj is not None else {}).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        code = e.code
        payload = None
        try:
            raw = e.read().decode("utf-8")
            if raw:
                payload = json.loads(raw)
        except Exception:
            pass
        if code == 401 and _retry:
            # Stale token: force a fresh handshake, rewrite the token file, retry once.
            _token(force=True)
            return _request(method, path, obj, timeout=timeout, _retry=False)
        raise BridgeHTTPError(code, payload, path)
    if not body:
        return None
    return json.loads(body.decode("utf-8"))


def _post(path, obj, timeout=30):
    return _request("POST", path, obj, timeout=timeout)


def _get(path, timeout=30):
    return _request("GET", path, None, timeout=timeout)


def queue(task):
    return _post("/queue", task)["id"]


def wait_result(tid, timeout=25):
    """Poll GET /result/<id>?wait=<...> until the result exists or time runs out.

    New servers block server-side for up to `wait` seconds; old servers ignore
    the parameter and 404 immediately, hence the short 0.15s sleep between tries."""
    end = time.time() + timeout
    err = None
    while True:
        remaining = end - time.time()
        if remaining <= 0:
            raise TimeoutError("no result for task %s (%s)" % (tid, err))
        w = min(20.0, remaining)
        try:
            return _get("/result/%s?wait=%s" % (tid, w), timeout=w + 5)
        except BridgeHTTPError as e:
            if e.code != 404:
                raise
            err = e
        except Exception as e:  # connection blips etc: keep polling until deadline
            err = e
        if time.time() >= end:
            raise TimeoutError("no result for task %s (%s)" % (tid, err))
        time.sleep(0.15)


def wait(tid, timeout=25):
    return wait_result(tid, timeout)


def call(task, timeout=None):
    """Blocking call via POST /call. Falls back to legacy queue+wait_result on
    404/405 (old server without /call). Raises TimeoutError on a 504."""
    t = timeout if timeout is not None else 25
    body = dict(task)
    body["timeout"] = t
    try:
        return _post("/call", body, timeout=max(30.0, float(t) + 10))
    except BridgeHTTPError as e:
        if e.code in (404, 405):
            return wait_result(queue(task), t)
        if e.code == 504:
            raise TimeoutError(e.payload if e.payload is not None else "timeout")
        raise


def run(task, timeout=25):
    return call(task, timeout=timeout)


def ping():
    return run({"op": "ping"})


def detach():
    return run({"op": "detach"})


def health():
    return _get("/health")


def status():
    return _get("/status")


def _tab_task(op, tab, extra=None):
    """Build a task dict addressed by tab: int -> tabId, anything else -> tabMatch."""
    task = {"op": op}
    if isinstance(tab, int) and not isinstance(tab, bool):
        task["tabId"] = tab
    else:
        task["tabMatch"] = tab
    if extra:
        task.update(extra)
    return task


def _unknown_op(payload):
    if isinstance(payload, dict) and payload.get("ok") is False:
        return bool(re.search(r"unknown op", str(payload.get("error") or ""), re.I))
    return False


def cdp(tab, method, params=None, timeout=30):
    return run(_tab_task("cdp", tab, {"method": method, "params": params or {}}),
               timeout=timeout)


def _eval_value(payload):
    if isinstance(payload, dict) and payload.get("ok") is False:
        raise RuntimeError(str(payload.get("error") or payload))
    inner = (payload.get("result") or {}) if isinstance(payload, dict) else {}
    if isinstance(inner, dict) and "exceptionDetails" in inner:
        raise RuntimeError("JS exception: %s" % json.dumps(inner["exceptionDetails"])[:400])
    if isinstance(inner, dict):
        res = inner.get("result") or {}
        if isinstance(res, dict):
            return res.get("value")
    return None


def js(tab, expression, user_gesture=False):
    """Evaluate JS in the page, return the value (returnByValue).

    Int tab: try the `eval` op, fall back to `evalId` on an unknown-op error
    (old extension). Str tab: raw CDP Runtime.evaluate via the cdp op."""
    p = {"expression": expression, "returnByValue": True, "awaitPromise": True}
    if user_gesture:
        p["userGesture"] = True
    if isinstance(tab, int) and not isinstance(tab, bool):
        r = run(_tab_task("eval", tab, p), timeout=30)
        if _unknown_op(r):
            r = run(_tab_task("evalId", tab, p), timeout=30)
    else:
        r = cdp(tab, "Runtime.evaluate", p)
    return _eval_value(r)


def shot(tab, clip=None, quality=72, path=None, full_page=False, activate=True):
    """Screenshot (optionally clipped / full-page). Returns bytes; writes to
    path if given.

    Tries the extension `shot` op first; on an unknown-op error (old
    extension) falls back to legacy CDP Page.captureScreenshot.
    NOTE: the bridge server auto-saves big screenshots to shot_<id>.png and
    replaces payload['result']['data'] with a placeholder — read payload['saved']."""
    task = _tab_task("shot", tab, {"format": "jpeg", "quality": quality,
                                   "activate": activate})
    if clip:
        task["clip"] = clip
    if full_page:
        task["fullPage"] = True
    r = run(task, timeout=40)
    if _unknown_op(r):
        params = {"format": "jpeg", "quality": quality}
        if clip:
            params["clip"] = clip
        r = cdp(tab, "Page.captureScreenshot", params, timeout=40)
    saved = r.get("saved") if isinstance(r, dict) else None
    if isinstance(saved, str) and os.path.exists(saved):
        with open(saved, "rb") as f:
            data = f.read()
    else:
        b64 = None
        if isinstance(r, dict):
            res = r.get("result") or {}
            if isinstance(res, dict):
                b64 = res.get("data")
        if not b64:
            raise RuntimeError("shot failed: %s" % (json.dumps(r)[:300] if r is not None else r))
        data = base64.b64decode(b64)
    if path:
        with open(path, "wb") as f:
            f.write(data)
    return data


def gesture(tab, path, click=None, timeout=40):
    """Dispatch a batched mouse path; click = {"button":"left","holdMs":85} or None."""
    task = _tab_task("gesture", tab, {"path": path})
    if click:
        task["click"] = click
    return run(task, timeout=timeout)


def keys(tab, keys, timeout=60):
    """Send key dicts (see build_keys) via the extension `keys` op."""
    return run(_tab_task("keys", tab, {"keys": keys}), timeout=timeout)


def touch(tab, action, x, y, **kw):
    """Touch op: action tap|longpress|swipe; kw may carry x2, y2, holdMs,
    steps, durationMs, emulate (extension-side names, passed through).
    Snake_case aliases hold_ms/duration_ms are converted to the extension
    names; a stray timeout kwarg is used as the call timeout, not forwarded."""
    extra = {"action": action, "x": x, "y": y}
    extra.update(kw)
    timeout = extra.pop("timeout", 30)
    if "hold_ms" in extra:
        extra.setdefault("holdMs", extra.pop("hold_ms"))
    if "duration_ms" in extra:
        extra.setdefault("durationMs", extra.pop("duration_ms"))
    return run(_tab_task("touch", tab, extra), timeout=timeout)


def wait_for(tab, kind, value=None, timeout_ms=8000):
    """Wait op: kind selector|text|url|gone|ready. Returns the wait payload."""
    extra = {"kind": kind, "timeoutMs": timeout_ms}
    if value is not None:
        extra["value"] = value
    return run(_tab_task("wait", tab, extra),
               timeout=max(25.0, float(timeout_ms) / 1000.0 + 15))


def batch(tab, ops):
    """Send one `batch` task; sub-ops inherit tabId/tabMatch extension-side.
    Returns {ok, results: [...], count}."""
    return run(_tab_task("batch", tab, {"ops": ops}), timeout=90)


# ---------------------------------------------------------------- shared JS ---
_MAP_TEMPLATE = r"""
(() => {
  const seen = new Set(); const out = []; const els = [];
  const sel = 'a, button, input, textarea, select, summary, [role="button"], [role="link"], [role="tab"], [role="option"], [role="menuitem"], [contenteditable="true"], [tabindex]';
  const vh = innerHeight, vw = innerWidth;
  document.querySelectorAll(sel).forEach(el => {
    if (seen.has(el)) return; seen.add(el);
    const r = el.getBoundingClientRect();
    if (r.width < 6 || r.height < 6) return;
    if (r.bottom < -40 || r.top > vh + 80) return;
    if (r.right < -40 || r.left > vw + 40) return;
    const text = (el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('title') || el.name || el.alt ||
      (el.querySelector('[aria-label]') && el.querySelector('[aria-label]').getAttribute('aria-label')) || '').toString().trim().replace(/\s+/g, ' ').slice(0, 70);
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    let occl = false;
    if (cx >= 0 && cy >= 0 && cx <= vw && cy <= vh) {
      const hit = document.elementFromPoint(cx, cy);
      occl = !!hit && !(el === hit || el.contains(hit) || hit.contains(el));
    }
    const isField = (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT');
    els.push(el);
    out.push({ i: out.length, kind: el.tagName.toLowerCase(), role: el.getAttribute('role') || '',
               x: Math.round(cx), y: Math.round(cy), w: Math.round(r.width), h: Math.round(r.height),
               text, val: isField ? (el.value ?? '').toString().slice(0, 40) : '', ph: el.placeholder || '',
               typ: el.type || '', chk: !!el.checked, href: (el.href || '').toString().slice(0, 90),
               dis: !!el.disabled, ce: el.isContentEditable || false, occl });
  });
  window.__hermesEls = els.slice(0, {CAP});
  return { url: location.href, title: document.title, scrollY: Math.round(scrollY), vh: vh,
           docH: document.documentElement.scrollHeight, count: out.length, elements: out.slice(0, {CAP}) };
})()
"""


def build_map_js(cap=150):
    """MAP_JS with the element cap substituted (bridge.py --all uses 400)."""
    return _MAP_TEMPLATE.replace("{CAP}", str(int(cap)))


MAP_JS = build_map_js(150)


def CLICK_JS(n):
    """JS that scrolls element #n (window.__hermesEls[n]) into view and returns
    {ok, text, rect:{x,y}, dis, vw, vh} WITHOUT clicking — for hand clicks."""
    n = int(n)
    return ("(() => { const e=(window.__hermesEls||[])[%d]; if(!e) return {ok:false,error:'no ref %d'}; "
            "e.scrollIntoView({block:'center'}); const r=e.getBoundingClientRect(); "
            "return {ok:true, text:(e.innerText||e.value||e.getAttribute('aria-label')||'').toString().slice(0,60), "
            "rect:{x:r.left+r.width/2,y:r.top+r.height/2}, dis:!!e.disabled, vw:innerWidth, vh:innerHeight}; })()") % (n, n)


def DO_CLICK_JS(n):
    """Like CLICK_JS but also calls e.click()."""
    n = int(n)
    return ("(() => { const e=(window.__hermesEls||[])[%d]; if(!e) return {ok:false,error:'no ref %d'}; "
            "e.scrollIntoView({block:'center'}); const r=e.getBoundingClientRect(); e.click(); "
            "return {ok:true, text:(e.innerText||e.value||e.getAttribute('aria-label')||'').toString().slice(0,60), "
            "rect:{x:r.left+r.width/2,y:r.top+r.height/2}, dis:!!e.disabled, vw:innerWidth, vh:innerHeight}; })()") % (n, n)


# ------------------------------------------------------------------- keys -----
VK = {" ": (32, "Space"), ".": (190, "Period"), ",": (188, "Comma"), "/": (191, "Slash"),
      ";": (186, "Semicolon"), "'": (222, "Quote"), "-": (189, "Minus"), "=": (187, "Equal"),
      "[": (219, "BracketLeft"), "]": (221, "BracketRight"), "\\": (220, "Backslash"),
      "`": (192, "Backquote"), "*": (106, "NumpadMultiply"), ":": (186, "Semicolon"),
      "!": (49, "Digit1"), "?": (191, "Slash"), "@": (50, "Digit2"), "#": (51, "Digit3"),
      "&": (55, "Digit7"), "%": (53, "Digit5"), "+": (187, "Equal"), "_": (189, "Minus"),
      "(": (57, "Digit9"), ")": (48, "Digit0")}


def build_keys(text):
    """Per-char key dicts for the extension `keys` op (VK table + letters/digits)."""
    out = []
    for c in text:
        if c in VK:
            vk, code = VK[c]
        elif c.isalpha():
            vk, code = ord(c.upper()), "Key" + c.upper()
        elif c.isdigit():
            vk, code = ord(c), "Digit" + c
        else:
            vk, code = 0, "Unidentified"
        out.append({"key": c, "code": code, "vk": vk, "text": c, "dt": 60 + (hash(c) % 80)})
    return out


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
