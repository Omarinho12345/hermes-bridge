# <domain> — agent map

updated: <YYYY-MM-DD> · bridge: v0.4.x · status: draft | live-verified | broken

> One or two lines: what this map covers, what profile it expects (logged-in human? guest?).

## Entry

- tabMatch: `*://*.<domain>/*`
- Core URLs: `/` · `/...` · `/...`

## Recipes (verified)

| action | how (verb-level) | tier | evidence |
|---|---|---|---|
| <open X> | `bridge.py open "https://<domain>/..."` then `click <n> --hand` | 3 | <date>: <what happened> |
| <submit a form> | focus the field, `type`, assert value, Enter | 2 | <date>: ... |

Write recipes as the exact command sequence. Example:

```bash
python agent/bridge.py open "https://<domain>/"
python agent/bridge.py look "*://*.<domain>/*"        # note the ref numbers you need
python agent/bridge.py click 7 --hand                  # e.g. the "Sign in" button
python agent/bridge.py look "*://*.<domain>/*"        # verify the phase changed
```

## Gotchas

- <layout quirk, virtualization, lazy render, overlay...>
- <things that look broken but aren't>

## Don't

- <traps: destructive buttons next to useful ones, rate limits, actions that log the user out...>

## Open questions

- <what you couldn't verify — someone else might>
