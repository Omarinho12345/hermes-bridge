# cloudflare-turnstile — agent map

updated: 2026-10-02 · bridge: v0.4.x · status: live-verified (test pages)

> Cloudflare's "verify you are human" checkbox widget. The hand path passes it because the
> input is trusted-class; fresh automation profiles get captcha-looped. If a challenge
> appears: go tier 3 immediately — do not burn JS-click attempts on it.

## Entry

- The widget is an iframe on the *embedding* site — match that site's tab.
- Typical geometry: a box ~300–1440px wide near the top of the page, checkbox ~24–30px.
- Same class of result observed on reCAPTCHA (checkbox + challenge flow).

## Recipes (verified)

### Is there a challenge on the page?
```bash
python agent/bridge.py eval "!!document.querySelector('iframe[src*=\"challenges.cloudflare.com\"], iframe[title*=\"recaptcha\" i], iframe[src*=\"turnstile\"]')"
```
- "iframe exists" ≠ challenge open: some embeds preload a hidden widget off-screen
  (rect.top ≈ −10000). Open = visible AND on-screen.

### Pass it with the hand
```bash
# 1) measure the checkbox center in the PARENT page's coordinates
#    (iframes offset their content — don't use the iframe's internal coords)
# 2) one trusted click:
python agent/bridge.py click "x,y" --hand
# 3) verify: the response field is filled
python agent/bridge.py eval "(document.querySelector('textarea[name=\"g-recaptcha-response\"]')||{}).value?.length || 0"
```

- Verified 2026-10-02: one hand-click on the checkbox center → token issued, no challenge
  escalation (test keys). On a live-site reCAPTCHA: one human-motion click → token in ~2.5s.

## Gotchas

- Aim at the visible checkbox itself, not the middle of the widget/iframe.
- Hidden preload layers: check `visibility` + on-screen rect before clicking anything.
- The solve is only worth trying once per page — repeated loops create the very pattern the
  challenge exists to catch.

## Don't

- Don't retry JS/synthetic clicks after a loop attempt — switch to the hand or stop.
- Don't use this map to farm challenges at scale — it's for a human's own session hitting an
  unexpected wall.

## Open questions

- Behavior under stricter risk scoring with the same trusted-profile hand path — contribute
  your findings.
