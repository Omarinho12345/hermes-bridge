# PLAYBOOK — driving a real browser with an agent

The operating manual for Hermes Bridge. Paste this into your agent's context before a task;
pair it with the site map for the domain you're working on.

## v0.5 quick reference

- **tabId-first**: address tabs with `--tab N` (from `tabs`). Match patterns can't
  express ports or `#fragments`, so `--tab` avoids those limits. With no `--tab`
  and no match, the default tab is the **active http tab**.
- **No auto-detach**: attachment is sticky across tabs and verbs. The extension
  auto-detaches after 3 idle minutes; use `detach` explicitly when you want it off now.
- **`wait` replaces polling loops**: `wait <sel>`, `wait --text X`, `wait --url X`,
  `wait --gone sel`, `wait --ready` — the page waits; don't re-`eval` in a loop.
- **`batch <file.json>`**: run a JSON list of low-level ops in one task.
- **`shot`** auto-activates a background tab and restores the previous one afterwards.
- **Touch**: `tap x,y`, `longpress x,y`, `swipe x1,y1 x2,y2`.
- **MCP**: the same verbs are available as `mcp__bridge__look` / `mcp__bridge__click` /
  `mcp__bridge__type` / … when the MCP server is configured (see README).

## The loop

`look` → decide → act → verify → repeat.

```bash
python agent/bridge.py open "https://example.com/"
python agent/bridge.py tabs                          # get the tabId
python agent/bridge.py look --tab 123                # numbered element map
python agent/bridge.py click 12 --hand               # act (hand = real mouse)
python agent/bridge.py wait ".done"                  # wait in-page, no polling loop
python agent/bridge.py look --tab 123                # verify the page changed
```

Rules that make this work:

- **Look only at phase boundaries.** A "phase" is a coherent chunk of work (send one
  message, complete one login). Within a phase, act in batches; don't re-map after every click.
- **The map is always fresh.** Every `look` rebuilds the numbered map from the *current*
  DOM — new elements appear, dead refs disappear. Never cache refs across a navigation.
- **Refs die on re-render.** If a form re-renders after you touch it, re-`look` before using
  any ref again. Stale refs into a re-rendered React form are the #1 cause of "the text
  vanished".
- **Pre-commit the route.** After the first look, write the next 5–10 commands before
  executing — it's the biggest speed lever there is.

## The two input systems

| | JS path (tier 1–2) | Hand path (tier 3) |
|---|---|---|
| how | `click <n>` (el.click()), `type <n>` | `click <n> --hand`, direct gesture() |
| speed | instant | human pace (~1–4s per reach) |
| truth | synthetic; detectable | trusted input class; reads as human |
| use for | reads, navigation, most buttons | captchas, logins, anti-bot walls, anything the JS path failed |

Hard rules for the hand:

- **Bring the tab to front first.** Hand gestures abort on background tabs (Chrome
  throttles synthetic input there). The bridge does this for you; if you're driving CDP
  directly: `Page.bringToFront` before the path.
- **`--hand` must not ALSO fire a JS click** — a double click toggles buttons
  (Start → Stop in the same instant). One click, one method.
- **Icon-only buttons expose no text** — their name is in an `aria-label` attribute
  (sometimes on a child `[aria-label]`). Text finders must fall back to it.
- **Coordinates change with layout.** Anchor to element centers from a fresh `look`,
  never to remembered pixels, unless the site map proves they're stable.

## Verification discipline (learned the hard way)

- **Assert values before committing to an action.** Before submitting any form field:
  read `field.value` and compare in-page, print only MATCH/MISMATCH — never the value.
- **Two wrong = stop.** If a server rejects a credential/input twice with a verified-exact
  transmission, the input is wrong. Stop (retry limits, lockouts) and escalate to the human.
  Credentials are case-sensitive; "incorrect" is a fact, not an opinion.
- **Phase runs need witnesses.** In a timed multi-phase run: read the clock at every phase
  boundary, screenshot at every boundary, and freeze-check timers (`two reads equal`).
  If a tab dies mid-run, the number survives in your log.
- **Screenshots**: large frames are auto-saved server-side; the result payload contains a
  `saved` path — read the FILE, never decode any inline placeholder. On a background
  tab, `shot` auto-activates it, captures, and restores the previously active tab.
- **State reads lie through overlays**: a modal's background still exposes the page text.
  Probe for the modal itself (`[role=dialog] input[type=password]`) instead of judging by
  body text.

## Setup notes

1. `python server/bridge_server.py` (leave it running; it's tiny and silent).
2. `chrome://extensions` → Developer mode → Load unpacked → `extension/`.
3. Keep `bridge_token.txt` private (server generates it; extension auto-handshakes).
4. After ANY edit to `extension/sw.js`: click the reload icon for the extension —
   unpacked extensions do not hot-reload. Verify with a ping (it returns the version — 0.5.1).

## Pitfalls (all observed live)

- `chrome://` URLs are unscriptable — you can't navigate TO them via CDP; use the
  extension's `open` op when the browser has no tabs.
- Tab-discard / accidental closes kill in-page state (stopwatches, unsaved forms).
  If a number matters, read + screenshot it often.
- Some menus are plain `div`s with no roles/links — the `look` map won't see their items;
  find them by direct text match in `eval`.
- Login forms love re-rendering: after a "wrong password", the form is often a fresh DOM —
  every ref from before the submit is dead.
- When typing programmatically, punctuation needs correct VK codes (a naive `ord()` sends
  '.' as VK_DELETE — characters silently vanish). The bundled `type` verb handles this.

## Example session (2 minutes of context, everything else is receipts)

1. `open` the site → `look` → note rail/nav refs
2. hand-click into the target area → `look` to confirm the phase
3. do the work (type / click / scroll, batched)
4. verify with a fresh `look` + a screenshot; assert any committed values
5. record what you learned in the site's map (`library/sites/<domain>.md`)
