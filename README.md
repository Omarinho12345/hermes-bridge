# Hermes Bridge

Give an AI agent **hands on your real browser** — the one you're already logged into —
via a ~650-line local bridge. No cloud, no API keys, no automation profile.

An agent (Hermes, or anything that can run shell commands) drives Chrome through:

- a **real mouse path** — bezier curves, micro-jitter, overshoot-with-correction, human press-hold
- **CDP** (Chrome DevTools Protocol) — reading the DOM, screenshots, navigation
- **your actual logged-in profile** — no cookie copying, no fresh fingerprint

...and it **survives bot challenges that loop normal automation**, because the input is
trusted-class and the profile is a real human's. Not a guarantee — some sites will still
fight — but it is the closest thing to "the agent just used the computer" that exists today.

## How it works

```
      ┌──────────────┐    queue/result     ┌───────────────────┐
      │  your agent  │ ──────────────────▶ │   bridge server   │
      │  (any shell) │                     │   127.0.0.1:8123  │
      └──────────────┘                     └─────────┬─────────┘
                                                     │ poll (600ms)
                                           ┌─────────▼─────────┐
                                           │ browser extension │
                                           │  (load unpacked)  │
                                           └─────────┬─────────┘
                                                     │ chrome.debugger → CDP
                                           ┌─────────▼─────────┐
                                           │   your real Chrome│
                                           │  (logged-in tabs) │
                                           └───────────────────┘
```

Three small pieces, all local: **extension** (~190 lines) + **server** (~150) +
**agent verbs** (~300). Site knowledge lives in [`library/`](library/) as markdown, never in code.

## Quickstart

1. **Start the server** (Python 3.9+, stdlib only):

   ```
   python server/bridge_server.py
   ```

   A token is generated into `bridge_token.txt` beside it; the console prints a masked version.

2. **Load the extension**: `chrome://extensions` → enable *Developer mode* → *Load unpacked* →
   pick the `extension/` folder. It auto-handshakes with the server and starts polling.

3. **Drive it** — the generic verbs:

   ```
   python agent/bridge.py open "https://www.instagram.com/"
   python agent/bridge.py look "*://*.instagram.com/*"
   python agent/bridge.py click 3 --hand
   python agent/bridge.py type 12 "hello"
   python agent/bridge.py shot ig.jpg
   ```

   `look` → decide → `do` → `look` again. That's the whole loop. The agent stays live in it;
   you don't script sites, you drive them.

## Verbs

| verb | what it does |
|---|---|
| `open <url>` | create a tab |
| `look [match]` | numbered map of visible interactive elements (name, position, size) |
| `click <n\|"x,y"> [--hand]` | click element #n or coords; `--hand` = real mouse path + press |
| `type <n> <text>` | focus element #n, then type at a human cadence |
| `keys <Enter\|Tab\|Escape>` | single key press |
| `scroll <dy>` | wheel scroll |
| `nav <url>` | navigate an existing tab |
| `eval "<js>"` / `evalf file.js` | evaluate JS in the page (reads, one-offs) |
| `shot [path]` | screenshot (large frames auto-save server-side) |

## Security

Local-only by design: binds `127.0.0.1`, token-gated, Host-header check (anti DNS-rebinding),
JSON-only POSTs, and **no CORS headers ever** — a webpage can never talk to it.
Full threat model in [SECURITY.md](SECURITY.md). The trust boundary: your own machine.

## The library — per-site maps for agents

[`library/`](library/) is the community half of this repo: markdown maps of *how an agent moves
through site X with these verbs* — concrete command recipes, gotchas, verified dates.

- [`library/PLAYBOOK.md`](library/PLAYBOOK.md) — the operating manual (workflow, rules, pitfalls)
- [`library/TEMPLATE.md`](library/TEMPLATE.md) — copy this to add your own site
- [`library/sites/`](library/sites/) — shipped maps: `instagram` · `google` · `cloudflare-turnstile`

If you teach your agent a site, drop the map in `library/sites/` and open a PR — it makes the
bridge smarter for everyone.

## Status

v0.4.2 — early and honest about it. Built and battle-tested in live sessions on
Windows + Chrome 116+: infinite scrolling, DM sending, logout/login flows, captcha walls.
macOS/Linux: the core is portable (plain Python + the extension); only the optional
keepalive helper is Windows-flavored. No packaged installer yet — deliberate, see
[SECURITY.md](SECURITY.md).

## License

MIT — do what you want, no warranty. See [LICENSE](LICENSE).
