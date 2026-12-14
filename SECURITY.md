# Security model

The bridge lets an agent execute commands in your **real, logged-in browser**. That power is
the point — so the design is paranoid about *who can reach the bridge*, while trusting
*your own machine*.

## Layers — what stops whom

| Layer | Stops | Why it works |
|---|---|---|
| binds `127.0.0.1` only | LAN / internet | the socket is unreachable off-machine |
| `Host` header check | DNS-rebinding attacks | a page on `evil.com` that resolves to 127.0.0.1 still sends `Host: evil.com` → `403` |
| token (`X-Bridge-Token`) on every endpoint except `/handshake` | anything that can't READ `/handshake` | webpages can't read cross-origin responses — and the server never sends CORS headers |
| `Content-Type: application/json` required on POSTs | webpage "simple" form/fetch POSTs | no-cors POSTs can only be `text/plain` → `415` |
| no CORS headers, ever | webpage reads of `/result/<id>` | even if a request fires, the response is unreadable |
| body cap (5 MB) | local memory abuse | — |

## v0.5 notes (server 3.0) — trust model unchanged

- `POST /call` (blocking queue+wait) is **token-gated and JSON-only** like every
  other mutating endpoint; `/next?wait=` and `/result/<id>?wait=` are long-polls
  over the same token-gated endpoints. No CORS headers are sent — unchanged.
- Env overrides (`BRIDGE_PORT`, `BRIDGE_DIR`, `BRIDGE_RESULTS_MAX`,
  `BRIDGE_LOG_MAX_MB`) only relocate the port/token/log/results; with `BRIDGE_DIR`
  set, `bridge_token.txt`, `bridge_log.jsonl`, and saved screenshots live there
  instead of beside the server.
- Auto-screenshot save is unchanged: large `result.data` payloads are written
  server-side as `shot_<id>.png` and replaced with a `saved` path.
- Nothing in the trust boundary below changed in v0.5.

## The trust boundary

**Same-machine processes are trusted.** Any process running as your user can read
`bridge_token.txt`, attach debuggers, and so on. This tool defends your browser from *the
web* and from *the network* — not from malware already running on your computer. That's the
same boundary Chrome itself draws.

## The token

- Generated on first server run with `secrets.token_urlsafe(24)`.
- Stored in `bridge_token.txt` next to the server; never sent anywhere.
- The extension fetches it once via `GET /handshake` (readable only by extensions holding a
  host permission for `127.0.0.1:8123`, or by local processes), keeps it **in memory**, and
  attaches it to every request.
- Rotate: delete `bridge_token.txt` and restart the server. The extension re-handshakes on
  its next 401 automatically.

## What this tool can do — so you know what you're opting into

- read any open tab's DOM, take screenshots, evaluate JS
- move the mouse and type in any tab it is pointed at
- do all of the above **as you**, including logged-in sessions

Only run it while you intend to use it. Remove or pause it any time:
`chrome://extensions` → Hermes Bridge → Remove / toggle off.

## The password policy note

The bridge types **exactly what it is told** — that's its job. Treat a password you give an
agent the way you'd treat an API key: if it ends up in a chat log, rotate it. The tool never
stores credentials anywhere itself.
