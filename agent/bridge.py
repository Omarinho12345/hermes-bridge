# -*- coding: utf-8 -*-
"""bridge.py — GENERIC live browser verbs over the hermes-bridge (v0.5.0). NO site-specific logic.
Any page, any site: look at it -> act on it -> look again. That's the whole idea.

  python bridge.py open <url> [--background]         create a tab with that url
  python bridge.py look [match] [--all]              map the page -> numbered elements
  python bridge.py click <n|"x,y"> [--hand] [match]  click element #n (or coords)
  python bridge.py type <n> <text...> [--fast] [match]  focus #n, then type the text
  python bridge.py keys <Enter|Tab|Escape|Backspace|ArrowUp|ArrowDown|Space> [match]
  python bridge.py scroll <dy> [match]               wheel-scroll (dy = pixels, negative = up)
  python bridge.py nav <url> [match]                 navigate an existing tab
  python bridge.py eval "<js>" [match]               run raw js (for one-off reads/overlays)
  python bridge.py evalf <file.js> [match]           run js from a file
  python bridge.py shot [path] [match]               screenshot (server auto-saves)
  python bridge.py wait <sel> [timeoutMs] [--text X | --url X | --gone sel | --ready]
  python bridge.py tabs                              list tabs (id, * active, @ attached, url, title)
  python bridge.py tap x,y [match]                   touch tap
  python bridge.py longpress x,y [match]             touch longpress
  python bridge.py swipe x1,y1 x2,y2 [match]         touch swipe
  python bridge.py batch <file.json> [match]         run a JSON list of low-level ops in one task
  python bridge.py health                            GET /health
  python bridge.py detach                            detach the debugger from all tabs

Global flags (anywhere in argv): --tab <id>  --hand  --fast  --background  --json
  --text <s>  --url <s>  --gone <sel>  --ready  --all
Tab resolution: --tab <id> wins; else a trailing match positional (contains ://
or starts with *); else the ACTIVE tab from ping; else *://*/*.
--json prints a single JSON value and suppresses the final [N ms] timing line.
Every other verb prints a final '[N ms]' timing line. Exit 0 ok, 1 fail.
NOTE: v0.5.0 no longer auto-detaches on exit — use the explicit `detach` verb.
"""
import json, os, random, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hands
from hands import run, js, cdp, gesture, human_path, shot as shot_fn, detach
from hands import ping as ping_fn, health as health_fn, build_keys, CLICK_JS, DO_CLICK_JS
from hands import keys as keys_fn, touch as touch_fn, wait_for, batch as batch_fn

DEFAULT = "*://*/*"

# Re-exported for backwards compat (the map JS now lives in hands.py).
MAP_JS = hands.MAP_JS


def J(tab, expr):
    """js() that treats a {ok:false,...} *value* as an error and raises."""
    r = js(tab, expr)
    if isinstance(r, dict) and r.get("ok") is False:
        raise RuntimeError(json.dumps(r)[:300])
    return r


def _clamp(v, lo, hi):
    if hi < lo:
        return lo
    return max(lo, min(hi, v))


def _looks_like_match(s):
    return isinstance(s, str) and ("://" in s or s.startswith("*"))


def _parse_xy(arg):
    parts = str(arg).split(",")
    if len(parts) != 2:
        raise RuntimeError("bad coords %r (want x,y)" % (arg,))
    return int(float(parts[0])), int(float(parts[1]))


def _usable_url(t):
    u = str((t or {}).get("url") or "")
    return u.startswith("http://") or u.startswith("https://") or u.startswith("file://")


def resolve_tab(candidate):
    """candidate: int tabId, str tabMatch, or None -> active tab from ping,
    falling back to first http(s) tab, then *://*/* (or ping failure)."""
    if candidate is not None:
        return candidate
    try:
        p = ping_fn()
    except Exception:
        return DEFAULT
    tabs = p.get("tabs") if isinstance(p, dict) else None
    if isinstance(tabs, list):
        active = next((t for t in tabs if isinstance(t, dict) and t.get("active") and t.get("id") is not None), None)
        # An active chrome:// tab (new tab, extensions page) is unscriptable — use a real page instead.
        if active is not None and _usable_url(active):
            return int(active["id"])
        first_http = next((t for t in tabs if isinstance(t, dict) and t.get("id") is not None and _usable_url(t)), None)
        if first_http is not None:
            return int(first_http["id"])
        if active is not None:
            return int(active["id"])
    return DEFAULT


def cmd_look(tab, all_flag=False, json_mode=False):
    expr = hands.build_map_js(400) if all_flag else MAP_JS
    m = J(tab, expr)
    if json_mode:
        print(json.dumps(m))
        return
    if not isinstance(m, dict) or "elements" not in m:
        raise RuntimeError("look: unexpected map %s" % (json.dumps(m)[:200],))
    tab_id = m.get("tabId", tab if isinstance(tab, int) else "-")
    print("tabId:", tab_id, end="")
    if isinstance(tab, str):
        print(" | tabMatch:", tab, end="")
    print()
    print("URL:", m.get("url"))
    print("TITLE:", m.get("title"))
    print("scrollY:", m.get("scrollY"), "| viewport:", m.get("vh"),
          "| docheight:", m.get("docH"), "| elements:", m.get("count"))
    cap = 400 if all_flag else 150
    for e in (m.get("elements") or [])[:cap]:
        dis = " [disabled]" if e.get("dis") else ""
        ce = " [editable]" if e.get("ce") else ""
        chk = " [checked]" if e.get("chk") else ""
        occl = " [occluded]" if e.get("occl") else ""
        extra = ""
        if e.get("role"):
            extra += " role=%s" % e["role"]
        if e.get("typ"):
            extra += " type=%s" % e["typ"]
        if e.get("val"):
            extra += " val=%r" % (e["val"],)
        if e.get("ph"):
            extra += " ph=%r" % (e["ph"],)
        print("[%3d] %-10s (%4d,%4d) %3dx%-3d %s%s%s%s%s  %r %s" % (
            e.get("i"), e.get("kind"), e.get("x"), e.get("y"), e.get("w"), e.get("h"),
            dis, ce, chk, occl, extra, e.get("text"), e.get("href")))


def _raw_click(tab, x, y):
    """Real trusted mouse click at viewport coords (CDP Input), no hand path."""
    for t, buttons in (("mouseMoved", 0), ("mousePressed", 1), ("mouseReleased", 0)):
        rr = cdp(tab, "Input.dispatchMouseEvent", {"type": t, "x": x, "y": y, "button": "left",
                                                   "buttons": buttons, "clickCount": 1})
        if isinstance(rr, dict) and rr.get("ok") is False:
            raise RuntimeError("CLICK FAIL (%s): %s" % (t, json.dumps(rr)[:200]))
        time.sleep(0.03)


def cmd_click(tab, arg, hand=False):
    r = None
    coords_only = False
    if isinstance(arg, str) and "," in arg and " " not in arg:
        try:
            x, y = _parse_xy(arg)
            r = {"ok": True, "rect": {"x": x, "y": y}, "text": "(coords)"}
            coords_only = True
        except Exception:
            r = None  # not coords after all -> treat as element ref below
    if r is None:
        n = int(arg)
        r = js(tab, CLICK_JS(n) if hand else DO_CLICK_JS(n))
    if not isinstance(r, dict) or not r.get("ok"):
        raise RuntimeError("CLICK FAIL: %s" % json.dumps(r)[:200])
    cx, cy = (r.get("rect") or {}).get("x"), (r.get("rect") or {}).get("y")
    if hand and cx is not None and cy is not None:
        vw = r.get("vw") or 1536
        vh = r.get("vh") or 730
        sx = _clamp(cx + random.choice([-1, 1]) * random.randint(90, 220), 8, vw - 8)
        sy = _clamp(cy + random.randint(70, 160), 8, vh - 8)
        path = human_path(sx, sy, cx, cy)
        g = gesture(tab, path, click={"button": "left", "holdMs": 95})
        if isinstance(g, dict) and g.get("ok") is False:
            raise RuntimeError("HAND CLICK FAIL: %s" % json.dumps(g)[:200])
        print("HAND CLICK:", json.dumps(g)[:160], "| target:", r.get("text"))
    elif coords_only and cx is not None and cy is not None:
        _raw_click(tab, cx, cy)
        print("CLICKED (coords, real mouse) at", (cx, cy))
    else:
        print("CLICKED:", r.get("text"), "at", (cx, cy))


def cmd_type(tab, n, text, fast=False):
    f = js(tab, "(() => { const e=(window.__hermesEls||[])[%d]; if(!e) return {ok:false,error:'no ref'}; "
                "e.focus(); return {ok:true, focused: document.activeElement===e, tag: e.tagName}; })()" % int(n))
    if not (isinstance(f, dict) and f.get("focused")):
        print("WARN: focus not confirmed:", json.dumps(f)[:200])
    if fast:
        rr = cdp(tab, "Input.insertText", {"text": text})
        if isinstance(rr, dict) and rr.get("ok") is False:
            raise RuntimeError("insertText failed: %s" % json.dumps(rr)[:200])
        print("TYPED (%s chars, fast):" % len(text), repr(text))
        return
    r = keys_fn(tab, build_keys(text))
    if isinstance(r, dict) and r.get("ok"):
        print("TYPED (%s chars):" % r.get("dispatched"), repr(text))
    else:
        print("keys op failed -> fallback insertText:", json.dumps(r)[:100])
        rr = cdp(tab, "Input.insertText", {"text": text})
        if isinstance(rr, dict) and rr.get("ok") is False:
            raise RuntimeError("insertText failed: %s" % json.dumps(rr)[:200])
        print("insertText:", json.dumps(rr)[:120])


_NAMED_KEYS = {"Enter": (13, "Enter", "Enter"), "Tab": (9, "Tab", "Tab"),
               "Escape": (27, "Escape", "Escape"), "Backspace": (8, "Backspace", "Backspace"),
               "ArrowUp": (38, "ArrowUp", "ArrowUp"), "ArrowDown": (40, "ArrowDown", "ArrowDown"),
               "Space": (32, " ", "Space")}


def cmd_keys(tab, key):
    if key in _NAMED_KEYS:
        vk, k, code = _NAMED_KEYS[key]
        entry = {"key": k, "code": code, "vk": vk, "text": k if len(k) == 1 else "", "dt": 60}
    elif len(key) == 1:
        entry = build_keys(key)[0]
    else:
        raise RuntimeError("unknown key %r (want one of %s)" % (key, "|".join(_NAMED_KEYS)))
    r = keys_fn(tab, [entry])
    if isinstance(r, dict) and r.get("ok"):
        print("KEY:", key)
        return
    # Legacy fallback: raw CDP keyDown/keyUp pair, as in v0.4.
    for t in ("keyDown", "keyUp"):
        cdp(tab, "Input.dispatchKeyEvent",
            {"type": t, "key": entry["key"], "code": entry["code"],
             "windowsVirtualKeyCode": entry["vk"], "nativeVirtualKeyCode": entry["vk"]})
    print("KEY:", key)


def cmd_scroll(tab, dy):
    cdp(tab, "Input.dispatchMouseEvent",
        {"type": "mouseWheel", "x": 760, "y": 420, "deltaX": 0, "deltaY": int(dy)})
    print("SCROLLED:", dy)


def _require_ok(payload, what):
    if isinstance(payload, dict) and payload.get("ok") is False:
        raise RuntimeError("%s failed: %s" % (what, json.dumps(payload)[:300]))
    return payload


def parse_args(argv):
    """Split argv into (opts dict, positional list). Global flags are recognised
    anywhere in argv; unknown --flags are ignored (v0.4 behaviour)."""
    opts = {"hand": False, "fast": False, "background": False, "json": False,
            "ready": False, "all": False, "tab": None,
            "text": None, "url": None, "gone": None}
    pos = []
    i = 0
    value_flags = {"--tab": "tab", "--text": "text", "--url": "url", "--gone": "gone"}
    bool_flags = {"--hand": "hand", "--fast": "fast", "--background": "background",
                  "--json": "json", "--ready": "ready", "--all": "all"}
    while i < len(argv):
        tok = argv[i]
        handled = False
        for flag, name in value_flags.items():
            if tok == flag:
                if i + 1 >= len(argv):
                    raise RuntimeError("%s needs a value" % flag)
                val = argv[i + 1]
                opts[name] = int(val) if name == "tab" else val
                i += 2
                handled = True
                break
            if tok.startswith(flag + "="):
                val = tok[len(flag) + 1:]
                opts[name] = int(val) if name == "tab" else val
                i += 1
                handled = True
                break
        if handled:
            continue
        if tok in bool_flags:
            opts[bool_flags[tok]] = True
            i += 1
            continue
        if tok.startswith("--"):
            i += 1  # unknown flag: ignore the token only (v0.4 behaviour)
            continue
        pos.append(tok)
        i += 1
    return opts, pos


# Minimum positional args each verb needs before a trailing match may be stripped.
_MIN_MAIN = {"click": 1, "keys": 1, "scroll": 1, "tap": 1, "longpress": 1,
             "swipe": 2, "batch": 1}


def extract_tab(verb, args, opts):
    """Return (tab_candidate_or_None, remaining_args). Does NOT resolve the
    default (ping) — see resolve_tab. shot/wait parse their args specially."""
    if opts.get("tab") is not None:
        return opts["tab"], list(args)
    a = list(args)
    if not a or verb in ("shot", "wait", "open", "tabs", "health", "detach"):
        return None, a
    if verb == "look":
        if a:
            return a.pop(), a
        return None, a
    if verb == "nav":
        if len(a) >= 2 and _looks_like_match(a[-1]):
            return a.pop(), a
        return None, a
    if verb in ("eval", "evalf"):
        if len(a) >= 2 and _looks_like_match(a[-1]):
            return a.pop(), a
        return None, a
    if verb == "type":
        if len(a) >= 3 and _looks_like_match(a[-1]):
            return a.pop(), a
        return None, a
    if _looks_like_match(a[-1]) and len(a) > _MIN_MAIN.get(verb, 0):
        return a.pop(), a
    return None, a


def cmd_shot(args, opts):
    match = None
    path = None
    for a in args:
        if opts.get("tab") is None and match is None and _looks_like_match(a):
            match = a
        elif path is None:
            path = a
    tab = resolve_tab(opts["tab"] if opts.get("tab") is not None else match)
    p = path or "bridge_shot.jpg"
    data = shot_fn(tab, path=p)
    if opts.get("json"):
        print(json.dumps({"path": p, "bytes": len(data)}))
    else:
        print("SHOT:", p, "(%d bytes)" % len(data))
    return tab


def cmd_wait(args, opts):
    a = list(args)
    tab_candidate = opts.get("tab")
    has_selector = opts.get("text") is None and opts.get("url") is None \
        and opts.get("gone") is None and not opts.get("ready")
    # Trailing tab match (unless it is the sole selector positional).
    if tab_candidate is None and a and _looks_like_match(a[-1]) \
            and (len(a) > 1 or not has_selector):
        tab_candidate = a.pop()
    # Trailing numeric timeoutMs.
    timeout_ms = 8000
    if a and (len(a) > 1 or not has_selector):
        try:
            timeout_ms = int(float(a[-1]))
            a.pop()
        except Exception:
            pass
    if opts.get("text") is not None:
        kind, value = "text", opts["text"]
    elif opts.get("url") is not None:
        kind, value = "url", opts["url"]
    elif opts.get("gone") is not None:
        kind, value = "gone", opts["gone"]
    elif opts.get("ready"):
        kind, value = "ready", None
    else:
        if not a:
            raise RuntimeError("wait needs a selector, or --text/--url/--gone/--ready")
        kind, value = "selector", a[0]
    tab = resolve_tab(tab_candidate)
    r = wait_for(tab, kind, value, timeout_ms=timeout_ms)
    _require_ok(r, "wait")
    if opts.get("json"):
        print(json.dumps(r))
    else:
        print("WAIT:", kind, repr(value), "| met:", (r.get("met") if isinstance(r, dict) else None),
              "| after_ms:", (r.get("after_ms") if isinstance(r, dict) else None))
    if not (isinstance(r, dict) and r.get("met")):
        raise RuntimeError("wait not met: %s %r" % (kind, value))
    return tab


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    try:
        opts, pos = parse_args(list(argv))
    except Exception as e:
        print("ERROR:", e)
        return 1
    if not pos:
        print(__doc__)
        return 0
    verb, args = pos[0], pos[1:]
    t0 = time.time()
    code = 0
    try:
        if verb == "open":
            if not args:
                raise RuntimeError("open needs a url")
            task = {"op": "open", "url": args[0]}
            if opts["background"]:
                task["active"] = False
            r = _require_ok(run(task, 30.0), "open")
            if opts["json"]:
                print(json.dumps(r))
            else:
                print("OPEN:", json.dumps(r)[:200])
                time.sleep(3)
        elif verb == "tabs":
            p = _require_ok(ping_fn(), "ping")
            if opts["json"]:
                print(json.dumps(p))
            else:
                attached = set(p.get("attached") or [])
                for t in (p.get("tabs") or []):
                    mark_a = "*" if t.get("active") else " "
                    mark_d = "@" if t.get("id") in attached else " "
                    print("%s%s %s %s %s" % (mark_a, mark_d, t.get("id"),
                                             t.get("url"), t.get("title")))
        elif verb == "health":
            h = health_fn()
            print(json.dumps(h))
        elif verb == "detach":
            r = _require_ok(detach(), "detach")
            print("DETACH:", json.dumps(r)[:200])
        elif verb == "shot":
            cmd_shot(args, opts)
        elif verb == "wait":
            cmd_wait(args, opts)
        elif verb == "look":
            cand, _a = extract_tab(verb, args, opts)
            cmd_look(resolve_tab(cand), all_flag=opts["all"], json_mode=opts["json"])
        elif verb == "click":
            if not args:
                raise RuntimeError("click needs <n|x,y>")
            cand, a = extract_tab(verb, args, opts)
            cmd_click(resolve_tab(cand), a[0], hand=opts["hand"])
        elif verb == "type":
            if len(args) < 2:
                raise RuntimeError("type needs <n> <text...>")
            cand, a = extract_tab(verb, args, opts)
            cmd_type(resolve_tab(cand), a[0], " ".join(a[1:]), fast=opts["fast"])
        elif verb == "keys":
            if not args:
                raise RuntimeError("keys needs a key name")
            cand, a = extract_tab(verb, args, opts)
            cmd_keys(resolve_tab(cand), a[0])
        elif verb == "scroll":
            if not args:
                raise RuntimeError("scroll needs <dy>")
            cand, a = extract_tab(verb, args, opts)
            cmd_scroll(resolve_tab(cand), a[0])
        elif verb == "nav":
            if not args:
                raise RuntimeError("nav needs a url")
            cand, a = extract_tab(verb, args, opts)
            cdp(resolve_tab(cand), "Page.navigate", {"url": a[0]})
            print("NAV:", a[0])
        elif verb == "eval":
            if not args:
                raise RuntimeError("eval needs a JS expression")
            cand, a = extract_tab(verb, args, opts)
            v = js(resolve_tab(cand), a[0])
            print(json.dumps(v) if opts["json"] else json.dumps(v)[:600])
        elif verb == "evalf":
            if not args:
                raise RuntimeError("evalf needs a file")
            cand, a = extract_tab(verb, args, opts)
            with open(a[0], "r", encoding="utf-8") as f:
                code_js = f.read()
            v = js(resolve_tab(cand), code_js)
            print(json.dumps(v) if opts["json"] else json.dumps(v)[:600])
        elif verb == "tap":
            if not args:
                raise RuntimeError("tap needs x,y")
            cand, a = extract_tab(verb, args, opts)
            x, y = _parse_xy(a[0])
            r = _require_ok(touch_fn(resolve_tab(cand), "tap", x, y), "tap")
            print("TAP:", x, y, json.dumps(r)[:120])
        elif verb == "longpress":
            if not args:
                raise RuntimeError("longpress needs x,y")
            cand, a = extract_tab(verb, args, opts)
            x, y = _parse_xy(a[0])
            r = _require_ok(touch_fn(resolve_tab(cand), "longpress", x, y), "longpress")
            print("LONGPRESS:", x, y, json.dumps(r)[:120])
        elif verb == "swipe":
            if len(args) < 2:
                raise RuntimeError("swipe needs x1,y1 x2,y2")
            cand, a = extract_tab(verb, args, opts)
            x, y = _parse_xy(a[0])
            x2, y2 = _parse_xy(a[1])
            r = _require_ok(touch_fn(resolve_tab(cand), "swipe", x, y, x2=x2, y2=y2), "swipe")
            print("SWIPE:", (x, y), "->", (x2, y2), json.dumps(r)[:120])
        elif verb == "batch":
            if not args:
                raise RuntimeError("batch needs a JSON file")
            cand, a = extract_tab(verb, args, opts)
            with open(a[0], "r", encoding="utf-8") as f:
                ops = json.load(f)
            if not isinstance(ops, list):
                raise RuntimeError("batch file must contain a JSON list of op dicts")
            r = _require_ok(batch_fn(resolve_tab(cand), ops), "batch")
            if opts["json"]:
                print(json.dumps(r))
            else:
                results = r.get("results") or []
                failed = 0
                for idx, entry in enumerate(results):
                    print("[%d] %s" % (idx, json.dumps(entry)[:300]))
                    if isinstance(entry, dict) and entry.get("ok") is False:
                        failed += 1
                if failed:
                    raise RuntimeError("%d/%d batch ops failed" % (failed, len(results)))
        else:
            print("unknown verb:", verb)
            print(__doc__)
            code = 1
    except Exception as e:
        print("ERROR:", e)
        code = 1
    if not opts.get("json"):
        print("[%d ms]" % int((time.time() - t0) * 1000))
    return code


if __name__ == "__main__":
    sys.exit(main())
