# -*- coding: utf-8 -*-
"""mcp_server.py — stdio MCP server for the Hermes Bridge (v0.5.0).

Runs as a Hermes stdio MCP server:  python mcp_server.py
Line-delimited JSON-RPC 2.0 on stdin/stdout; stdout carries ONLY protocol
messages (real stdout writes go to the saved binary buffer object, while
sys.stdout is redirected to stderr so tool/library prints cannot corrupt
the protocol). BRIDGE_URL is honoured by hands.py (env, default
http://127.0.0.1:8123). Stdlib only.
"""
import json, os, random, sys, time, traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hands

SERVER_NAME = "hermes-bridge"
SERVER_VERSION = "0.5.0"
DEFAULT_PROTOCOL = "2025-06-18"
MAX_TEXT = 60000
DEFAULT_TAB = "*://*/*"

_NAMED_KEYS = {"Enter": (13, "Enter", "Enter"), "Tab": (9, "Tab", "Tab"),
               "Escape": (27, "Escape", "Escape"), "Backspace": (8, "Backspace", "Backspace"),
               "ArrowUp": (38, "ArrowUp", "ArrowUp"), "ArrowDown": (40, "ArrowDown", "ArrowDown"),
               "Space": (32, " ", "Space")}


# ------------------------------------------------------------ small helpers ----

def _truncate(text):
    if len(text) > MAX_TEXT:
        return text[:MAX_TEXT] + "... [truncated]"
    return text


def _to_text(result):
    """Result -> tool text: strings as-is, everything else JSON-stringified."""
    if isinstance(result, str):
        return _truncate(result)
    try:
        return _truncate(json.dumps(result, ensure_ascii=False))
    except (TypeError, ValueError):
        return _truncate(str(result))


def _clamp(v, lo, hi):
    if hi < lo:
        return lo
    return max(lo, min(hi, v))


def _require_ok(payload, what):
    if isinstance(payload, dict) and payload.get("ok") is False:
        raise RuntimeError("%s failed: %s" % (what, json.dumps(payload, ensure_ascii=False)[:300]))
    return payload


def _check_js_value(value, what):
    if isinstance(value, dict) and value.get("ok") is False:
        raise RuntimeError("%s failed: %s" % (what, json.dumps(value, ensure_ascii=False)[:300]))
    return value


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _req_str(args, name):
    v = args.get(name)
    if not isinstance(v, str) or v == "":
        raise ValueError("%s is required (non-empty string)" % name)
    return v


def _req_num(args, name):
    v = args.get(name)
    if not _is_number(v):
        raise ValueError("%s is required (number)" % name)
    return v


def _is_unknown_op(payload):
    return (isinstance(payload, dict) and payload.get("ok") is False
            and "unknown op" in str(payload.get("error") or "").lower())


def _extract_eval(payload):
    """CDP/eval payload -> returnByValue value (same shape as hands.js)."""
    if isinstance(payload, dict) and payload.get("ok") is False:
        raise RuntimeError(str(payload.get("error") or payload))
    inner = (payload.get("result") or {}) if isinstance(payload, dict) else {}
    if isinstance(inner, dict):
        if "exceptionDetails" in inner:
            raise RuntimeError("JS exception: %s" % json.dumps(inner["exceptionDetails"], ensure_ascii=False)[:400])
        res = inner.get("result") or {}
        if isinstance(res, dict):
            return res.get("value")
    return None


def _usable_url(t):
    u = str((t or {}).get("url") or "")
    return u.startswith("http://") or u.startswith("https://") or u.startswith("file://")


def _resolve_tab(args):
    """tab argument: int tabId or str URL-match as-is; omitted/None -> the
    active tab from ping (skipping unscriptable chrome:// tabs -> first http tab);
    nothing usable (or ping fails) -> *://*/*."""
    candidate = args.get("tab") if isinstance(args, dict) else None
    if candidate is not None:
        if isinstance(candidate, bool):
            raise ValueError("tab must be an integer tabId or a string URL match")
        if isinstance(candidate, float) and candidate.is_integer():
            candidate = int(candidate)
        if isinstance(candidate, int) or (isinstance(candidate, str) and candidate):
            return candidate
        raise ValueError("tab must be an integer tabId or a string URL match")
    try:
        p = hands.ping()
    except Exception:
        return DEFAULT_TAB
    tabs = p.get("tabs") if isinstance(p, dict) else None
    if isinstance(tabs, list):
        active = next((t for t in tabs if isinstance(t, dict) and t.get("active") and t.get("id") is not None), None)
        # chrome://newtab, chrome://extensions etc. are unscriptable — use a real page instead.
        if active is not None and _usable_url(active):
            return int(active["id"])
        first_http = next((t for t in tabs if isinstance(t, dict) and t.get("id") is not None and _usable_url(t)), None)
        if first_http is not None:
            return int(first_http["id"])
        if active is not None:
            return int(active["id"])
    return DEFAULT_TAB


def _viewport(tab, default):
    """Best-effort {vw,vh} read; falls back to default (w,h) on any failure."""
    try:
        v = hands.js(tab, "({vw:innerWidth,vh:innerHeight})")
    except Exception:
        return default
    if isinstance(v, dict):
        try:
            vw = int(v.get("vw") or v.get("innerWidth") or 0)
            vh = int(v.get("vh") or v.get("innerHeight") or 0)
        except Exception:
            return default
        if vw > 0 and vh > 0:
            return (vw, vh)
    return default


# ------------------------------------------------------------------- tools ----

def tool_ping(args):
    p = hands.ping()
    _require_ok(p, "ping")
    if not isinstance(p, dict):
        return {"result": p}
    out = dict(p)
    try:
        out["health"] = hands.health()
    except Exception as e:  # ping result still carries status on its own
        out["health_error"] = str(e)
    return out


def tool_look(args):
    tab = _resolve_tab(args)
    expr = hands.build_map_js(400) if args.get("all") else hands.MAP_JS
    value = hands.js(tab, expr)
    _check_js_value(value, "look")
    return value


def tool_click(args):
    tab = _resolve_tab(args)
    ref = args.get("ref")
    hand = bool(args.get("hand"))
    if ref is not None:
        if isinstance(ref, bool):
            raise ValueError("ref must be an integer (from the latest look)")
        try:
            n = int(ref)
        except Exception:
            raise ValueError("ref must be an integer (from the latest look)")
        if hand:
            r = hands.js(tab, hands.CLICK_JS(n))
            _check_js_value(r, "click")
            if not isinstance(r, dict):
                raise RuntimeError("click failed: %s" % (r,))
            rect = r.get("rect") or {}
            cx, cy = rect.get("x"), rect.get("y")
            if cx is None or cy is None:
                raise RuntimeError("click failed: no rect in %s" % (json.dumps(r, ensure_ascii=False)[:200],))
            vw = r.get("vw") or 1536
            vh = r.get("vh") or 730
            sx = _clamp(cx + random.choice([-1, 1]) * random.randint(90, 220), 8, vw - 8)
            sy = _clamp(cy + random.randint(70, 160), 8, vh - 8)
            path = hands.human_path(sx, sy, cx, cy)
            g = hands.gesture(tab, path, click={"button": "left", "holdMs": 95})
            _require_ok(g, "hand click (gesture)")
            return {"ok": True, "clicked": True, "hand": True, "ref": n,
                    "x": cx, "y": cy, "text": r.get("text"), "target": r, "result": g}
        r = hands.js(tab, hands.DO_CLICK_JS(n))
        _check_js_value(r, "click")
        return r if isinstance(r, dict) else {"ok": True, "ref": n, "result": r}
    x, y = args.get("x"), args.get("y")
    if x is not None and y is not None:
        if not _is_number(x) or not _is_number(y):
            raise ValueError("x and y must be numbers")
        cx, cy = x, y
        if hand:
            vw, vh = _viewport(tab, (1536, 730))
            sx = _clamp(cx + random.choice([-1, 1]) * random.randint(90, 220), 8, vw - 8)
            sy = _clamp(cy + random.randint(70, 160), 8, vh - 8)
            path = hands.human_path(sx, sy, cx, cy)
            g = hands.gesture(tab, path, click={"button": "left", "holdMs": 95})
            _require_ok(g, "hand click (gesture)")
            return {"ok": True, "clicked": True, "hand": True,
                    "x": cx, "y": cy, "result": g}
        p1 = hands.cdp(tab, "Input.dispatchMouseEvent",
                       {"type": "mousePressed", "x": cx, "y": cy, "button": "left", "clickCount": 1})
        _require_ok(p1, "click (mousePressed)")
        p2 = hands.cdp(tab, "Input.dispatchMouseEvent",
                       {"type": "mouseReleased", "x": cx, "y": cy, "button": "left", "clickCount": 1})
        _require_ok(p2, "click (mouseReleased)")
        return {"ok": True, "clicked": True, "x": cx, "y": cy, "press": p1, "release": p2}
    raise ValueError("click needs ref (from the latest look) or x and y")


def tool_type(args):
    tab = _resolve_tab(args)
    ref = args.get("ref")
    if isinstance(ref, bool) or ref is None:
        raise ValueError("ref is required (integer, from the latest look)")
    try:
        n = int(ref)
    except Exception:
        raise ValueError("ref is required (integer, from the latest look)")
    text = args.get("text")
    if not isinstance(text, str):
        raise ValueError("text is required (string)")
    fast = bool(args.get("fast"))
    focus_expr = ("(() => { const e=(window.__hermesEls||[])[%d]; if(!e) return {ok:false,error:'no ref'}; "
                  "e.focus(); return {ok:true, focused: document.activeElement===e, tag: e.tagName}; })()") % n
    f = hands.js(tab, focus_expr)
    if isinstance(f, dict) and f.get("ok") is False:
        raise RuntimeError("type focus failed: %s" % (json.dumps(f, ensure_ascii=False)[:200],))
    if fast:
        rr = hands.cdp(tab, "Input.insertText", {"text": text})
        _require_ok(rr, "type (insertText)")
        return {"ok": True, "fast": True, "ref": n, "chars": len(text), "focus": f, "result": rr}
    r = hands.keys(tab, hands.build_keys(text))
    if isinstance(r, dict) and r.get("ok"):
        return {"ok": True, "fast": False, "ref": n, "chars": len(text), "focus": f, "result": r}
    rr = hands.cdp(tab, "Input.insertText", {"text": text})
    _require_ok(rr, "type (insertText fallback)")
    return {"ok": True, "fast": False, "fallback": "insertText", "ref": n,
            "chars": len(text), "focus": f, "keys_result": r, "result": rr}


def tool_keys(args):
    tab = _resolve_tab(args)
    key = _req_str(args, "key")
    if key in _NAMED_KEYS:
        vk, k, code = _NAMED_KEYS[key]
        entry = {"key": k, "code": code, "vk": vk, "text": k if len(k) == 1 else "", "dt": 60}
    elif len(key) == 1:
        entry = hands.build_keys(key)[0]
    else:
        raise ValueError("unknown key %r (want Enter/Tab/Escape/Backspace/ArrowUp/ArrowDown/Space or one character)" % (key,))
    r = hands.keys(tab, [entry])
    if isinstance(r, dict) and r.get("ok"):
        out = dict(r)
        out.setdefault("key", key)
        return out
    for t in ("keyDown", "keyUp"):
        rr = hands.cdp(tab, "Input.dispatchKeyEvent",
                       {"type": t, "key": entry["key"], "code": entry["code"],
                        "windowsVirtualKeyCode": entry["vk"], "nativeVirtualKeyCode": entry["vk"]})
        _require_ok(rr, "keys (cdp fallback %s)" % t)
    return {"ok": True, "key": key, "via": "cdp", "keys_result": r}


def tool_scroll(args):
    tab = _resolve_tab(args)
    dy = _req_num(args, "dy")
    vw, vh = _viewport(tab, (760, 420))
    x, y = int(vw / 2), int(vh / 2)
    r = hands.cdp(tab, "Input.dispatchMouseEvent",
                  {"type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": int(dy)})
    _require_ok(r, "scroll")
    return {"ok": True, "dy": int(dy), "x": x, "y": y, "result": r}


def tool_nav(args):
    tab = _resolve_tab(args)
    url = _req_str(args, "url")
    r = hands.cdp(tab, "Page.navigate", {"url": url})
    _require_ok(r, "nav")
    return {"ok": True, "url": url, "result": r}


def tool_open(args):
    url = _req_str(args, "url")
    task = {"op": "open", "url": url}
    if args.get("background"):
        task["active"] = False
    r = hands.run(task, timeout=30)
    _require_ok(r, "open")
    return r


def tool_eval(args):
    tab = _resolve_tab(args)
    expr = _req_str(args, "expression")
    if args.get("await_promise") is False:
        params = {"expression": expr, "returnByValue": True, "awaitPromise": False}
        if isinstance(tab, int) and not isinstance(tab, bool):
            task = {"op": "eval", "tabId": tab}
            task.update(params)
            r = hands.run(task, timeout=30)
            if _is_unknown_op(r):
                task2 = {"op": "evalId", "tabId": tab}
                task2.update(params)
                r = hands.run(task2, timeout=30)
        else:
            r = hands.cdp(tab, "Runtime.evaluate", params)
        return _extract_eval(r)
    return hands.js(tab, expr)


def tool_shot(args):
    tab = _resolve_tab(args)
    path = args.get("path")
    if path is not None and (not isinstance(path, str) or not path):
        raise ValueError("path must be a non-empty string")
    quality = args.get("quality", 72)
    if not _is_number(quality):
        raise ValueError("quality must be a number")
    full_page = bool(args.get("full_page") or args.get("fullPage"))
    activate = args.get("activate", True)
    if path is None:
        shots_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shots")
        try:
            os.makedirs(shots_dir, exist_ok=True)
        except Exception:
            pass
        path = os.path.join(shots_dir, "mcp_%d.jpg" % int(time.time() * 1000))
    else:
        parent = os.path.dirname(os.path.abspath(path))
        try:
            os.makedirs(parent, exist_ok=True)
        except Exception:
            pass
    data = hands.shot(tab, quality=int(quality), path=path,
                      full_page=full_page, activate=bool(activate))
    return {"saved": path, "bytes": len(data) if data is not None else 0}


def tool_wait(args):
    tab = _resolve_tab(args)
    kind = _req_str(args, "kind")
    if kind not in ("selector", "text", "url", "gone", "ready"):
        raise ValueError("kind must be one of selector/text/url/gone/ready")
    value = args.get("value")
    if value is not None and not isinstance(value, str):
        raise ValueError("value must be a string")
    timeout_ms = args.get("timeout_ms", args.get("timeoutMs", 8000))
    if not _is_number(timeout_ms):
        raise ValueError("timeout_ms must be a number")
    r = hands.wait_for(tab, kind, value, timeout_ms=int(timeout_ms))
    _require_ok(r, "wait")
    return r


def tool_touch(args):
    tab = _resolve_tab(args)
    action = _req_str(args, "action")
    if action not in ("tap", "longpress", "swipe"):
        raise ValueError("action must be one of tap/longpress/swipe")
    x = _req_num(args, "x")
    y = _req_num(args, "y")
    kw = {}
    for name in ("x2", "y2", "steps", "emulate"):
        if args.get(name) is not None:
            kw[name] = args[name]
    if args.get("hold_ms") is not None:
        kw["hold_ms"] = args["hold_ms"]
    if args.get("holdMs") is not None:
        kw["holdMs"] = args["holdMs"]
    if args.get("duration_ms") is not None:
        kw["duration_ms"] = args["duration_ms"]
    if args.get("durationMs") is not None:
        kw["durationMs"] = args["durationMs"]
    r = hands.touch(tab, action, x, y, **kw)
    _require_ok(r, "touch")
    return r


def tool_batch(args):
    tab = _resolve_tab(args)
    ops = args.get("ops")
    if not isinstance(ops, list):
        raise ValueError("ops is required (array of low-level bridge op dicts)")
    r = hands.batch(tab, ops)
    _require_ok(r, "batch")
    return r


def tool_tabs(args):
    p = hands.ping()
    _require_ok(p, "tabs (ping)")
    tabs_list = p.get("tabs") if isinstance(p, dict) else None
    attached = p.get("attached") if isinstance(p, dict) else None
    if not isinstance(tabs_list, list):
        tabs_list = []
    attached_list = list(attached) if isinstance(attached, list) else []
    attached_set = set()
    for aid in attached_list:
        try:
            attached_set.add(aid)
        except Exception:
            pass
    out = []
    for t in tabs_list:
        if not isinstance(t, dict):
            continue
        e = dict(t)
        e["attached"] = t.get("id") in attached_set
        out.append(e)
    if args.get("attached_only"):
        out = [e for e in out if e.get("attached")]
    return {"tabs": out, "attached": attached_list, "count": len(out)}


def tool_health(args):
    return hands.health()


def tool_detach(args):
    r = hands.detach()
    _require_ok(r, "detach")
    return r


_TOOL_FUNCS = {
    "ping": tool_ping, "look": tool_look, "click": tool_click, "type": tool_type,
    "keys": tool_keys, "scroll": tool_scroll, "nav": tool_nav, "open": tool_open,
    "eval": tool_eval, "shot": tool_shot, "wait": tool_wait, "touch": tool_touch,
    "batch": tool_batch, "tabs": tool_tabs, "health": tool_health, "detach": tool_detach,
}


# ------------------------------------------------------------- tool schemas ----

def _tab_prop():
    return {"anyOf": [
                {"type": "string", "description": "URL match pattern, e.g. '*://example.com/*'"},
                {"type": "integer", "description": "tabId"}],
            "description": "Target tab: accepts a tabId integer or a URL-match string; omit for the active tab (resolved from ping)"}


def _mk(name, desc, props, required=None):
    schema = {"type": "object", "properties": props, "additionalProperties": True}
    if required:
        schema["required"] = list(required)
    return {"name": name, "description": desc, "inputSchema": schema}


_TAB_DESC = "Optional tab accepts a tabId integer or a URL-match string; omit for the active tab."

_TOOLS = [
    _mk("ping",
        "Ping the bridge: extension version, tabs and attached state (plus server health).",
        {}),
    _mk("look",
        "Map the page into numbered elements; each element's ref (i) comes from the latest look and is used by click/type. " + _TAB_DESC,
        {"tab": _tab_prop()}),
    _mk("click",
        "Click element ref (from the latest look) or x,y coordinates; hand=true moves a human-like gesture path first. " + _TAB_DESC,
        {"tab": _tab_prop(),
         "ref": {"type": "integer", "description": "Element ref from the latest look"},
         "x": {"type": "number", "description": "Click x coordinate (with y, when no ref)"},
         "y": {"type": "number", "description": "Click y coordinate (with x, when no ref)"},
         "hand": {"type": "boolean", "description": "Use a human gesture path instead of a JS click"}}),
    _mk("type",
        "Type text into element ref (from the latest look): focus, then key events (fast=true uses Input.insertText). " + _TAB_DESC,
        {"tab": _tab_prop(),
         "ref": {"type": "integer", "description": "Element ref from the latest look"},
         "text": {"type": "string", "description": "Text to type"},
         "fast": {"type": "boolean", "description": "Fast insertText instead of per-key events"}},
        required=["ref", "text"]),
    _mk("keys",
        "Send one key: Enter, Tab, Escape, Backspace, ArrowUp, ArrowDown, Space, or a single character. " + _TAB_DESC,
        {"tab": _tab_prop(),
         "key": {"type": "string", "description": "Key name or single character"}},
        required=["key"]),
    _mk("scroll",
        "Mouse-wheel scroll by dy pixels (negative scrolls up) at the viewport centre. " + _TAB_DESC,
        {"tab": _tab_prop(),
         "dy": {"type": "number", "description": "Pixels to scroll; negative is up"}},
        required=["dy"]),
    _mk("nav",
        "Navigate the target tab to url (Page.navigate). " + _TAB_DESC,
        {"tab": _tab_prop(),
         "url": {"type": "string", "description": "URL to navigate to"}},
        required=["url"]),
    _mk("open",
        "Open a new tab at url; background=true opens it inactive.",
        {"url": {"type": "string", "description": "URL to open"},
         "background": {"type": "boolean", "description": "Open in the background (inactive)"}},
        required=["url"]),
    _mk("eval",
        "Evaluate a JavaScript expression in the page and return its value. " + _TAB_DESC,
        {"tab": _tab_prop(),
         "expression": {"type": "string", "description": "JavaScript expression to evaluate"},
         "await_promise": {"type": "boolean", "description": "Await a returned promise (default true)"}},
        required=["expression"]),
    _mk("shot",
        "Screenshot (JPEG) saved to path, or agent/shots/mcp_<ts>.jpg when omitted; returns {saved, bytes}. " + _TAB_DESC,
        {"tab": _tab_prop(),
         "path": {"type": "string", "description": "Output file path (default agent/shots/mcp_<ts>.jpg)"},
         "quality": {"type": "number", "description": "JPEG quality 1-100 (default 72)"},
         "full_page": {"type": "boolean", "description": "Capture the full page, not just the viewport"}}),
    _mk("wait",
        "Wait until kind is met: selector (visible), text, url, gone, or ready. " + _TAB_DESC,
        {"tab": _tab_prop(),
         "kind": {"type": "string", "enum": ["selector", "text", "url", "gone", "ready"],
                  "description": "What to wait for"},
         "value": {"type": "string", "description": "Selector / text / URL substring for the kind"},
         "timeout_ms": {"type": "number", "description": "Timeout in ms (default 8000)"}},
        required=["kind"]),
    _mk("touch",
        "Touch action tap, longpress or swipe at coordinates (x2/y2 for swipe). " + _TAB_DESC,
        {"tab": _tab_prop(),
         "action": {"type": "string", "enum": ["tap", "longpress", "swipe"], "description": "Touch action"},
         "x": {"type": "number", "description": "Touch x"},
         "y": {"type": "number", "description": "Touch y"},
         "x2": {"type": "number", "description": "Swipe end x"},
         "y2": {"type": "number", "description": "Swipe end y"},
         "hold_ms": {"type": "number", "description": "Press hold in ms"},
         "duration_ms": {"type": "number", "description": "Swipe duration in ms"}},
        required=["action", "x", "y"]),
    _mk("batch",
        "Run low-level bridge ops (cdp/eval/keys/gesture/wait/shot/touch as raw op dicts, not MCP tools) in ONE batch task; sub-ops inherit the tab. " + _TAB_DESC,
        {"tab": _tab_prop(),
         "ops": {"type": "array", "items": {"type": "object", "additionalProperties": True},
                 "description": "Raw low-level bridge op dicts, e.g. {\"op\":\"eval\",\"expression\":\"...\"}"}},
        required=["ops"]),
    _mk("tabs",
        "List tabs (id, url, title, active, attached); attached_only=true keeps only debugger-attached tabs.",
        {"attached_only": {"type": "boolean", "description": "Only tabs the debugger is attached to"}}),
    _mk("health",
        "GET the bridge server /health status.",
        {}),
    _mk("detach",
        "Detach the debugger from all tabs.",
        {}),
]


# ------------------------------------------------------------------ JSON-RPC ----

def _result(rid, result):
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _handle(req):
    """Dispatch one request (id present). Returns a response dict."""
    rid = req.get("id")
    method = req.get("method")
    params = req.get("params")
    if not isinstance(method, str) or not method:
        return _error(rid, -32602, "method is required")
    if method == "initialize":
        pv = params.get("protocolVersion") if isinstance(params, dict) else None
        version = pv if isinstance(pv, str) and pv else DEFAULT_PROTOCOL
        return _result(rid, {"protocolVersion": version,
                             "capabilities": {"tools": {}},
                             "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}})
    if method == "ping":
        return _result(rid, {})
    if method == "tools/list":
        return _result(rid, {"tools": _TOOLS})
    if method == "tools/call":
        if not isinstance(params, dict):
            return _error(rid, -32602, "tools/call params must be an object")
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return _error(rid, -32602, "tools/call needs a tool name")
        arguments = params.get("arguments", {})
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return _error(rid, -32602, "tools/call arguments must be an object")
        func = _TOOL_FUNCS.get(name)
        if func is None:
            return _result(rid, {"content": [{"type": "text", "text": _truncate("unknown tool: %s" % name)}],
                                 "isError": True})
        try:
            value = func(arguments)
            return _result(rid, {"content": [{"type": "text", "text": _to_text(value)}],
                                 "isError": False})
        except Exception as e:
            msg = str(e) or e.__class__.__name__
            print("mcp_server: tool %s failed: %s" % (name, msg), file=sys.stderr)
            return _result(rid, {"content": [{"type": "text", "text": _truncate("%s: %s" % (e.__class__.__name__, msg))}],
                                 "isError": True})
    return _error(rid, -32601, "Method not found: %s" % method)


def _send(out_buffer, obj):
    data = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    if out_buffer is not None:
        out_buffer.write(data)
        out_buffer.flush()
    else:  # pragma: no cover - stdio without .buffer should not happen
        sys.__stdout__.write(data.decode("utf-8"))
        sys.__stdout__.flush()


def main():
    try:
        out_buffer = sys.stdout.buffer
    except AttributeError:
        out_buffer = None
    # stdout carries ONLY protocol messages: redirect it to stderr for the
    # whole run (including all tool execution); protocol writes use the
    # saved binary buffer object directly.
    sys.stdout = sys.stderr
    try:
        in_buffer = sys.stdin.buffer
    except AttributeError:  # pragma: no cover
        in_buffer = sys.stdin
    while True:
        try:
            line = in_buffer.readline()
        except Exception:
            break
        if not line:
            break
        if isinstance(line, str):  # pragma: no cover - binary stdin expected
            line = line.encode("utf-8")
        if not line.strip():
            continue
        try:
            text = line.decode("utf-8")
        except UnicodeDecodeError:
            _send(out_buffer, _error(None, -32700, "Parse error"))
            continue
        if not text.strip():
            continue
        try:
            req = json.loads(text)
        except Exception:
            _send(out_buffer, _error(None, -32700, "Parse error"))
            continue
        if not isinstance(req, dict):
            _send(out_buffer, _error(None, -32600, "Invalid Request"))
            continue
        if "id" not in req:
            continue  # notification (e.g. notifications/initialized): no reply
        try:
            resp = _handle(req)
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            resp = _error(req.get("id"), -32603, "Internal error: %s" % (e,))
        if resp is not None:
            try:
                _send(out_buffer, resp)
            except BrokenPipeError:
                break
    return 0


if __name__ == "__main__":
    sys.exit(main())
