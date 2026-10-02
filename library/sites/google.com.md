# google.com — agent map

updated: 2026-10-02 · bridge: v0.4.x · status: live-verified

> Search + the built-in utilities (stopwatch / timer). The stopwatch is the best neutral
> "real UI" timer for benchmark runs — it is a third-party clock nobody can accuse you of faking.

## Entry

- tabMatch: `*://www.google.com/*`
- Search: `https://www.google.com/search?q=<query>`
- Stopwatch widget: `https://www.google.com/search?q=stopwatch`

## Recipes (verified)

### Search
```bash
python agent/bridge.py open "https://www.google.com/search?q=<query>"
python agent/bridge.py look "*://www.google.com/*"
```

### Stopwatch — switch, start, read, pause
```bash
python agent/bridge.py open "https://www.google.com/search?q=stopwatch"

# 1) switch to the Stopwatch chip (hand if you want the gesture on camera)
python agent/bridge.py click <chip-ref> --hand "*://www.google.com/*"

# 2) Start — the button is ICON-ONLY (name is in aria-label, not innerText)
python agent/bridge.py click <start-ref> --hand "*://www.google.com/*"

# 3) read the digits — regex handles both ss.xx and mm:ss.xx
python agent/bridge.py eval "(() => { for (const e of document.querySelectorAll('div,span')) { const t=(e.innerText||'').trim(); if (/^\d+(:\d{2})?\.\d{1,2}$/.test(t) && e.children.length===0) return t; } return null; })()"

# 4) Pause (same rule: find the button by aria-label, width > 300)
python agent/bridge.py click <pause-ref> --hand "*://www.google.com/*"
```

- Verified 2026-10-02: chip → Start → digits ticked (2.45 → 4.94); Pause froze at **2:32.19**
  for a timer→logout→login replay.
- Digits format goes `ss.xx` → `mm:ss.xx` after 59.99s. A reader matching only `\d+\.\d+`
  returns null from the 60-second mark — this cost two failed reads mid-run. Use the regex above.
- Start/Pause are **icon-only** buttons (empty innerText). Text finders need an aria-label
  fallback; the big button is width > 300.
- The stopwatch resets if its tab closes/discards. During a timed run: read + screenshot the
  number at every phase boundary so the value survives a tab death.

## Gotchas

- On a fresh load the widget buttons hydrate ~1s late; a finder that runs instantly can miss them.
- The Timer and Stopwatch views pre-render both button layers — filter finders by width
  (the real button is ~630px wide) to avoid clicking a hidden layer.

## Don't

- Don't time a benchmark with an injected overlay — use Google's own stopwatch. A real
  third-party UI is the honest clock.

## Open questions

- none
