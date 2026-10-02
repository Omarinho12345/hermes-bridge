# instagram.com — agent map

updated: 2026-10-02 · bridge: v0.4.x · status: live-verified

> Drives the user's REAL logged-in Instagram: feed, reels, DMs, logout/login.
> Never use a fresh automation profile for this site — captcha loop. The bridge rides the
> trusted profile with trusted input; that is the whole point.

## Entry

- tabMatch: `*://*.instagram.com/*`
- Core URLs: `/` feed · `/reels/` reels · `/direct/inbox/` DMs · `/explore/` search

## Recipes (verified)

### Read the page (always start here)
```bash
python agent/bridge.py open "https://www.instagram.com/"
python agent/bridge.py look "*://*.instagram.com/*"
```
The left rail maps as refs: `[0] Instagram` · `[1] Home` · `[2] Reels` · `[3] Messages` ·
`[4] Search` · `[5] Notifications` · `[6] New post` · `[7] <you>` (profile) · `[9] Settings`.

### Advance through reels (one scroll = one reel)
```bash
python agent/bridge.py open "https://www.instagram.com/reels/"
for i in 1 2 3 4 5 6 7 8 9 10; do
  python agent/bridge.py scroll 900 "*://*.instagram.com/*"; sleep 1.5;
done
```
- Verified 2026-10-02: each `scroll 900` advances exactly one reel; verify by reel-id change,
  not by visual guess. 10 scrolls = 10 new reels seen.

### Send a DM
```bash
python agent/bridge.py click 3 --hand "*://*.instagram.com/*"   # Messages (rail)
python agent/bridge.py look "*://*.instagram.com/*"             # find the thread row
python agent/bridge.py click <thread-ref> --hand "*://*.instagram.com/*"
python agent/bridge.py type <composer-ref> "hello how are you"  # composer ref from the look
python agent/bridge.py keys Enter "*://*.instagram.com/*"       # submit
```
- Done-when: composer empty + exact text present in the thread.
- Story bubbles and thread rows appear in `look` with names; the composer is a textarea.

### Log out (reliable path)
```bash
python agent/bridge.py nav "https://www.instagram.com/accounts/logout/" "*://*.instagram.com/*"
```
- Verified 2026-10-02: lands on the logged-out welcome; assert by welcome text + no
  `a[href="/<you>/"]`. The gear-menu flyout is plain divs without roles — skip it.

### Log back in (saved-profile modal — the clean path)
```bash
python agent/bridge.py look "*://*.instagram.com/*"   # find the "<you>" profile row (width > 300)
python agent/bridge.py click <row-ref> --hand         # opens the password prompt modal
# the modal is [role=dialog] containing input[type=password]; focus + type + verify + submit:
python agent/bridge.py type <modal-pw-ref> "<PASSWORD>"
python agent/bridge.py keys Enter
```
- Verified 2026-10-02: row → modal → typed (value asserted char-exact before submit) → hand-click
  `Log in` = clean pass, no captcha, ~30s door to door.
- The modal reads **through** its backdrop — body text still shows the welcome page. Probe for
  `[role=dialog] input[type=password]` explicitly; don't judge by page text.
- Credentials are case-sensitive. Two server-side "incorrect" answers with a verified-exact
  transmission = stop and escalate to the human — retry limits are real.

## Gotchas

- DM thread lists are virtualized — live DOM probes can return 0 items; trust the `look` map
  and screenshots over scrape attempts.
- Feed posts mount/unmount as you scroll; refs from before a scroll are gone.
- Foreign extensions can inject overlays on the page (sidebars, HUDs) — keep blind clicks away
  from screen edges.
- Synthetic input on a hidden/minimized tab crawls or aborts; the tab must be visible for hand work.
- IG theme CSS is constructed in JS; read computed styles, don't scrape stylesheet text.

## Don't

- Log in from a fresh automation profile (captcha loop). Real profile + hands only.
- Fire an extra JS click alongside a hand click (double-toggle).
- Drive a password-reset flow without an explicit human decision.

## Open questions

- reCAPTCHA on modal login: not seen 2026-10-02. If it appears: tier 3 + the
  cloudflare-turnstile map's challenge flow.
