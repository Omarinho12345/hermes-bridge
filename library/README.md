# The library

Per-site maps of **how an agent moves through a website using the bridge verbs**.

Code in this repo is generic — it knows nothing about any website. All site knowledge lives
here, as data: concrete command recipes, gotchas, and what was actually verified, dated.

## Read this first

- [`PLAYBOOK.md`](PLAYBOOK.md) — the operating manual: the loop, the rules, the pitfalls.
  Paste it into your agent's context before a session.
- [`TEMPLATE.md`](TEMPLATE.md) — copy it to `sites/<domain>.md` to map a new site.
- [`sites/`](sites/) — the shipped maps.

## How to use a site map

1. Open the map for the domain you're about to drive (if one exists).
2. Follow its **recipes** — they are written as exact `bridge.py` commands or short
   sequences, easiest tier first.
3. When something differs from the map (sites change!), you are the verification —
   fix the map and open a PR.

## How to contribute a map

- One file per domain: `sites/<domain>.md`, lowercase, no `www`.
- Structure over prose. Every recipe gets: **the command(s)**, a tier, and an evidence
  date. "Verified 2026-10-02: worked, no challenge" is worth more than a paragraph.
- **Never** put secrets, cookies, session data, or personal account names in a map.
- If a recipe stops working: downgrade it with the date + what happens instead — rotting
  recipes are expected, and a marked-broken recipe still saves someone an hour.

## Tier legend (try in order)

| tier | method | when |
|---|---|---|
| 1 | JS click / `eval` | fast path; fine for most buttons |
| 2 | `keys` op (keyboard) | form fields after focus; Enter to submit |
| 3 | `--hand` (real mouse path) | when JS fails, or when it must read as human: captchas, logins, anti-bot |
