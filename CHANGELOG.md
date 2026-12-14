# Changelog

## v0.5.1

- Extension: auto-detaches the debugger after 180 s idle so the debugging
  infobar clears.
- Agent CLI / MCP: the ACTIVE-tab default now skips `chrome://` tabs
  (new tab, extensions page) in favour of the first http tab.
- Extension: touchEnd fix.
- CLI: `click x,y` now dispatches a real CDP mouse click (previously a silent
  no-op unless `--hand` was passed).

## v0.5.0

Server **3.0**, extension 0.5.0, agent CLI 0.5, MCP server `agent/mcp_server.py`.

- **Server 3.0** (`server/bridge_server.py`): long-polling (`GET /next?wait=`,
  `GET /result/<id>?wait=`), blocking `POST /call`, `GET /health`, `/clients`
  tabs fix (ping/query tabs recorded), RESULTS pruning, log rotation
  (20 MB → `bridge_log.1.jsonl`). Env: `BRIDGE_PORT`, `BRIDGE_DIR`,
  `BRIDGE_RESULTS_MAX`, `BRIDGE_LOG_MAX_MB`. Backwards compatible with
  extension v0.4.4.
- **Extension 0.5.0** (`extension/sw.js`): continuous long-poll loop, sticky
  multi-tab attach, timeout-only quarantine, new ops `eval`/`evalId`/`batch`/
  `wait`/`shot`/`touch`, tabId addressing (`resolveTab`), `ms` timings on payloads.
- **Client 0.5** (`agent/hands.py`, `agent/bridge.py`): `call()` /
  `wait_result()` over `/call`, tabId-first addressing with the active http tab
  as the default, new verbs (`tabs`, `wait`, `tap`, `longpress`, `swipe`,
  `batch`, `health`, `evalf`, `keys`) and flags (`--tab`, `--hand`, `--fast`,
  `--background`, `--json`), no auto-detach (explicit `detach` verb).
- **MCP server** (`agent/mcp_server.py`): stdlib-only stdio MCP server with
  16 tools (`ping`, `look`, `click`, `type`, `keys`, `scroll`, `nav`, `open`,
  `eval`, `shot`, `wait`, `touch`, `batch`, `tabs`, `health`, `detach`),
  exposed as `mcp__bridge__*`.

Tests: 16/16 server + 45/45 sw vm harness + 16/16 client + 10/10 mcp.
