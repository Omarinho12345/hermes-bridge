# Hermes Bridge

Give an AI agent **hands on your real browser** — the one you're already logged into —
via a small local bridge. No cloud, no API keys, no automation profile.

An agent drives Chrome through a real mouse path (bezier curves, micro-jitter,
overshoot-with-correction), CDP (reading the DOM, screenshots, navigation), and
**your actual logged-in profile**. It survives bot challenges that loop normal
automation — not a guarantee, but closest thing to "the agent just used the computer".

## How it works

```
      ┌──────────────┐    queue/result     ┌───────────────────┐
      │  your agent  │ ──────────────────▶ │   bridge server   │
      │  (any shell) │                     │   127.0.0.1:8123  │
      └──────────────┘                     └─────────┬─────────┘
                                                     │ long-poll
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

## The four pieces

| piece | version | what it is |
|---|---|---|
| extension (`extension/sw.js`) | 0.5.1 | Chrome service worker; long-polls the server, drives tabs via `chrome.debugger` |
| server (`server/bridge_server.py`) | 3.0 | local queue/result server on `127.0.0.1:8123`, token-gated |
| agent CLI (`agent/bridge.py`) | 0.5 | shell verbs (below) on top of `agent/hands.py` |
| MCP server (`agent/mcp_server.py`) | — | stdio MCP server exposing the same verbs as tools (`mcp__bridge__*`) |

Site knowledge lives in [`library/`](library/) as markdown, never in code.

## Quickstart

1. **Start the server** (Python 3.9+, stdlib only): `python server\bridge_server.py`.
   A token is generated into `bridge_token.txt` beside it.

2. **Load the extension**: `chrome://extensions` → *Developer mode* → *Load unpacked* →
   pick the `extension/` folder. It auto-handshakes and starts long-polling.

3. **Drive it** — `look` → decide → act → `look` again:

   ```
   python agent\bridge.py open "https://www.instagram.com/"
   python agent\bridge.py tabs
   python agent\bridge.py look --tab 123        # tabId from `tabs`
   python agent\bridge.py click 3 --hand
   python agent\bridge.py type 12 "hello"
   python agent\bridge.py wait ".feed"
   python agent\bridge.py shot ig.jpg
   ```

4. **MCP (optional)**: add a `bridge` server to your Hermes config with command
   `python` and args `agent\mcp_server.py`; its tools appear as `mcp__bridge__*`
   (`mcp__bridge__look`, `mcp__bridge__click`, `mcp__bridge__type`, … — 16 tools).

## CLI verbs

| verb | what it does |
|---|---|
| `open <url> [--background]` | create a tab |
| `look [match] [--all]` | numbered map of visible interactive elements |
| `click <n\|x,y> [--hand]` | click element #n or coords; `--hand` = real mouse path |
| `type <n> <text...> [--fast]` | focus #n, type at human cadence (or `--fast` insert) |
| `keys <Enter\|Tab\|Escape\|Backspace\|ArrowUp\|ArrowDown\|Space>` | single key press |
| `scroll <dy>` | wheel scroll |
| `nav <url>` | navigate an existing tab |
| `eval "<js>"` / `evalf <file.js>` | evaluate JS in the page |
| `shot [path]` | screenshot (auto-activates a background tab, restores the previous one) |
| `wait <sel> [--text X \| --url X \| --gone sel \| --ready] [timeoutMs]` | wait in-page until met (no polling loops) |
| `tabs` | list tabs: id, `*` active, `@` attached, url, title |
| `tap x,y` / `longpress x,y` / `swipe x1,y1 x2,y2` | touch gestures |
| `batch <file.json>` | run a JSON list of low-level ops in one task |
| `health` | `GET /health` |
| `detach` | detach the debugger from all tabs (attachment is sticky; no auto-detach) |

Flags (anywhere in argv): `--tab <id>` (address by tabId — preferred), `--hand`,
`--fast`, `--background`, `--json`. Default tab is the active http tab.

Extension ops: `ping`, `query`, `detach`, `open`, `eval`, `evalId`, `cdp`,
`gesture`, `keys`, `batch`, `wait`, `shot`, `touch`.

## Server HTTP API (v3.0)

`GET /handshake` (no token); `GET /next?wait=<s>`, `GET /result/<id>?wait=<s>`,
`POST /call` (blocking queue+wait), `POST /queue`, `POST /done` — all token-gated
and JSON-only; `GET /status`, `GET /clients`, `GET /health`.
Env overrides: `BRIDGE_PORT` (8123), `BRIDGE_DIR`, `BRIDGE_RESULTS_MAX` (2000),
`BRIDGE_LOG_MAX_MB` (20). Log rotation: at 20 MB, `bridge_log.jsonl` rotates to
`bridge_log.1.jsonl`; results are pruned to the newest 2000.

## Performance (measured 2026-12-14)

| operation | before | v0.5 |
|---|---|---|
| ping (median) | 320–475 ms | 28 ms |
| eval (median) | 335–545 ms | 28 ms |
| batch of 3 evals | — | 58 ms |
| screenshot, background tab | 12.5–14.6 s | 422 ms (auto-activate) |
| CLI eval wall time | 1.4–1.8 s | 405 ms |

Long-polling replaced 600 ms polling, and attachment is now sticky across tabs.

## Security

Local-only: binds `127.0.0.1`, token-gated, Host-header check, JSON-only POSTs,
**no CORS headers ever**. Full threat model in [SECURITY.md](SECURITY.md).

## Status

v0.5.1 — extension 0.5.1, server 3.0, agent CLI 0.5. Early and honest about it;
battle-tested live on Windows + Chrome 116+. See [CHANGELOG.md](CHANGELOG.md),
[`library/PLAYBOOK.md`](library/PLAYBOOK.md), and `library/sites/` for per-site maps.

## License

MIT — do what you want, no warranty. See [LICENSE](LICENSE).
