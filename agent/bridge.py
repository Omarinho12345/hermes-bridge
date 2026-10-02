# -*- coding: utf-8 -*-
# bridge.py — GENERIC live browser verbs over the hermes-bridge. NO site-specific logic.
# Any page, any site: look at it -> act on it -> look again. That's the whole idea.
#
#   python bridge.py open <url>                      create a tab with that url
#   python bridge.py look [match]                    map the page -> numbered elements
#   python bridge.py click <n|"x,y"> [--hand] [match]    click element #n (or coords)
#   python bridge.py type <n> <text...> [match]      focus #n, then type the text like a human
#   python bridge.py keys <Enter|Tab|...> [match]    press one key
#   python bridge.py scroll <dy> [match]             wheel-scroll (dy = pixels, negative = up)
#   python bridge.py nav <url> [match]               navigate an existing tab
#   python bridge.py eval "<js>" [match]             run raw js (for one-off reads/overlays)
#   python bridge.py shot [match] [path]             screenshot (server auto-saves)
import json, sys, time

sys.path.insert(0, ".")
from hands import run, js, cdp, gesture, human_path, shot as shot_fn, detach

DEFAULT = "*://*/*"

MAP_JS = r"""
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
    els.push(el);
    out.push({ i: out.length, kind: el.tagName.toLowerCase(), x: Math.round(r.left + r.width/2), y: Math.round(r.top + r.height/2), w: Math.round(r.width), h: Math.round(r.height), text, href: (el.href || '').toString().slice(0, 90), dis: !!el.disabled, ce: el.isContentEditable || false });
  });
  window.__hermesEls = els;
  return { url: location.href, title: document.title, scrollY: Math.round(scrollY), vh: vh,
           docH: document.documentElement.scrollHeight, count: out.length, elements: out.slice(0, 120) };
})()
"""

def J(tab, expr):
    r = js(tab, expr)
    if r is None or (isinstance(r, dict) and r.get("ok") is False):
        print("ERROR:", json.dumps(r)); sys.exit(1)
    return r

def cmd_look(tab):
    m = J(tab, MAP_JS)
    print("URL:", m["url"])
    print("TITLE:", m["title"])
    print("scrollY:", m["scrollY"], "| viewport:", m["vh"], "| docheight:", m["docH"], "| elements:", m["count"])
    for e in m["elements"]:
        dis = " [disabled]" if e.get("dis") else ""
        ce = " [editable]" if e.get("ce") else ""
        print("[%3d] %-10s (%4d,%4d) %3dx%-3d %s%s  %r %s" % (
            e["i"], e["kind"], e["x"], e["y"], e["w"], e["h"], dis, ce, e["text"], e["href"]))

def cmd_click(tab, arg, hand=False):
    if "," in arg and arg.replace(",", "").replace("-", "").isdigit() and " " not in arg:
        x, y = [int(v) for v in arg.split(",")]
        r = {"ok": True, "rect": {"x": x, "y": y}, "text": "(coords)"}
    else:
        n = int(arg)
        if hand:
            r = J(tab, "(() => { const e=(window.__hermesEls||[])[%d]; if(!e) return {ok:false,error:'no ref %d'}; e.scrollIntoView({block:'center'}); const r=e.getBoundingClientRect(); return {ok:true,text:(e.innerText||'').toString().slice(0,60),rect:{x:r.left+r.width/2,y:r.top+r.height/2}}; })()" % (n, n))
        else:
            r = J(tab, "(() => { const e=(window.__hermesEls||[])[%d]; if(!e) return {ok:false,error:'no ref %d'}; e.scrollIntoView({block:'center'}); const r=e.getBoundingClientRect(); e.click(); return {ok:true,text:(e.innerText||'').toString().slice(0,60),rect:{x:r.left+r.width/2,y:r.top+r.height/2}}; })()" % (n, n))
    if isinstance(r, dict) and r.get("ok"):
        cx, cy = r.get("rect", {}).get("x"), r.get("rect", {}).get("y")
        if hand and cx is not None:
            path = human_path(cx + 180, cy + 140, cx, cy)
            g = gesture(tab, path, click={"button": "left", "holdMs": 95})
            print("HAND CLICK:", json.dumps(g)[:160], "| target:", r.get("text"))
        else:
            print("CLICKED:", r.get("text"), "at", (cx, cy))
    else:
        print("CLICK FAIL:", json.dumps(r)); sys.exit(1)

def cmd_type(tab, n, text):
    f = J(tab, "(() => { const e=(window.__hermesEls||[])[%d]; if(!e) return {ok:false,error:'no ref'}; e.focus(); return {ok:true, focused: document.activeElement===e, tag: e.tagName}; })()" % int(n))
    if not f.get("focused"):
        print("WARN: focus not confirmed:", json.dumps(f))
    VK = {" ": (32, "Space"), ".": (190, "Period"), ",": (188, "Comma"), "/": (191, "Slash"),
          ";": (186, "Semicolon"), "'": (222, "Quote"), "-": (189, "Minus"), "=": (187, "Equal"),
          "[": (219, "BracketLeft"), "]": (221, "BracketRight"), "\\": (220, "Backslash"),
          "`": (192, "Backquote"), "*": (106, "NumpadMultiply"), ":": (186, "Semicolon"),
          "!": (49, "Digit1"), "?": (191, "Slash"), "@": (50, "Digit2"), "#": (51, "Digit3"),
          "&": (55, "Digit7"), "%": (53, "Digit5"), "+": (187, "Equal"), "_": (189, "Minus"),
          "(": (57, "Digit9"), ")": (48, "Digit0")}
    keys = []
    for c in text:
        if c in VK:
            vk, code = VK[c]
        elif c.isalpha():
            vk, code = ord(c.upper()), "Key" + c.upper()
        elif c.isdigit():
            vk, code = ord(c), "Digit" + c
        else:
            vk, code = 0, "Unidentified"
        keys.append({"key": c, "code": code, "vk": vk, "text": c, "dt": 60 + (hash(c) % 80)})
    r = run({"op": "keys", "tabMatch": tab, "keys": keys}, 60.0)
    if isinstance(r, dict) and r.get("ok"):
        print("TYPED (%s chars):" % r.get("dispatched"), repr(text))
    else:
        print("keys op failed -> fallback insertText:", json.dumps(r)[:100])
        f2 = J(tab, "(() => { const e=document.activeElement; if(!e) return {ok:false}; return {ok:true, tag:e.tagName}; })()")
        rr = run({"op": "cdp", "tabMatch": tab, "method": "Input.insertText", "params": {"text": text}}, 30.0)
        print("insertText:", json.dumps(rr)[:120])

def cmd_keys(tab, key):
    vk = {"Enter": 13, "Tab": 9, "Escape": 27}.get(key, 0)
    for t in ("keyDown", "keyUp"):
        cdp(tab, "Input.dispatchKeyEvent", {"type": t, "key": key, "code": key, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk})
    print("KEY:", key)

def cmd_scroll(tab, dy):
    cdp(tab, "Input.dispatchMouseEvent", {"type": "mouseWheel", "x": 760, "y": 420, "deltaX": 0, "deltaY": int(dy)})
    print("SCROLLED:", dy)

def main():
    if len(sys.argv) < 2:
        print(__doc__); sys.exit(0)
    c = sys.argv[1]
    a = [x for x in sys.argv[2:] if not x.startswith("--")]
    hand = "--hand" in sys.argv
    tab = a[-1] if a and ("://" in a[-1] or a[-1].startswith("*")) else DEFAULT
    try:
        if c == "open":
            r = run({"op": "open", "url": a[0]}, 30.0)
            print("OPEN:", json.dumps(r)[:200])
            time.sleep(3)
        elif c == "look":
            cmd_look(tab)
        elif c == "click":
            cmd_click(tab, a[0], hand)
        elif c == "type":
            body = a[1:]
            if body and (body[-1].startswith("*") or "://" in body[-1]):
                body = body[:-1]
            cmd_type(tab, a[0], " ".join(body))
        elif c == "keys":
            cmd_keys(tab, a[0])
        elif c == "scroll":
            cmd_scroll(tab, a[0])
        elif c == "nav":
            cdp(tab, "Page.navigate", {"url": a[0]}); print("NAV:", a[0])
        elif c == "eval":
            print(json.dumps(js(tab, a[0]))[:600])
        elif c == "evalf":
            code = open(a[0], "r", encoding="utf-8").read()
            print(json.dumps(js(tab, code))[:600])
        elif c == "shot":
            p = a[0] if a and a[0].endswith(".jpg") else "bridge_shot.jpg"
            r = shot_fn(tab, path=p)
            print("SHOT:", str(r)[:160])
        else:
            print("unknown verb:", c); print(__doc__)
    finally:
        try: detach()
        except Exception: pass

if __name__ == "__main__":
    main()
