// Hermes Bridge v0.5.0 - local control bridge (continuous long-poll + chrome.debugger relay)
// v0.5.0 changes vs v0.4.4:
//   - Transport: continuous GET /next?wait=20 long-poll loop (no periodic poll timer),
//     idempotent ensureLoop(), X-Bridge-Version header, sleep(150) after non-200.
//   - Multi-tab sticky debugger attachment: Set of attached tabs, never detach
//     the previous tab on switch; onDetach/onRemoved cleanup.
//   - cdp() error policy: quarantine ONLY on bridge-timeout; attachment/context
//     errors reattach+retry without quarantine; other errors throw immediately.
//   - resolveTab(task): address by tabId OR tabMatch (error if neither).
//   - New ops: eval (alias of evalId), batch, wait, shot, touch; ping/query carry
//     active/windowId flags and attached list; every payload carries ms.
// v0.4.2: "gesture" — batched human-like mouse path + click in ONE task.
// v0.3.0: "open" — create a tab; "keys" — batched human-paced typing.
// v0.4.0: token auth — auto-handshake with the local server (GET /handshake);
//         every request carries X-Bridge-Token.
const SERVER = "http://127.0.0.1:8123";
const VERSION = "0.5.1";
let TOKEN = "";
let CLIENT_ID = "";

// Per-instance id so several Chrome profiles can share one bridge.
async function getClientId() {
  if (CLIENT_ID) return CLIENT_ID;
  try {
    const s = await chrome.storage.local.get("bridge_cid");
    CLIENT_ID = String(s.bridge_cid || "");
    if (!CLIENT_ID) {
      CLIENT_ID = "c-" + Math.random().toString(36).slice(2, 10);
      await chrome.storage.local.set({ bridge_cid: CLIENT_ID });
    }
  } catch (e) {
    CLIENT_ID = "c-unknown";
  }
  return CLIENT_ID;
}

async function getToken(force) {
  if (TOKEN && !force) return TOKEN;
  try {
    const r = await fetch(SERVER + "/handshake", { cache: "no-store" });
    if (r.ok) {
      const j = await r.json();
      TOKEN = String(j.token || "");
    }
  } catch (e) {}
  return TOKEN;
}

async function api(path, opts) {
  let t = await getToken(false);
  const cid = await getClientId();
  const send = (tk) => fetch(SERVER + path, Object.assign({}, opts, {
    headers: Object.assign({}, (opts && opts.headers) || {}, { "X-Bridge-Token": tk || "", "X-Bridge-Client": cid, "X-Bridge-Version": VERSION })
  }));
  let r = await send(t);
  if (r.status === 401) {           // token rotated/restarted — re-handshake once
    t = await getToken(true);
    r = await send(t);
  }
  return r;
}

// Time-bounded debugger calls. A wedged tab renderer can make
// chrome.debugger.attach()/sendCommand() hang forever, freezing the whole
// poll loop. Every debugger call races a timeout; a tab that times out is
// quarantined for 60s so its tasks fail fast instead of re-hanging the loop.
let badTabs = {};
function withTimeout(p, ms, label) {
  return Promise.race([p, new Promise((_, rej) => setTimeout(() => rej(new Error("bridge-timeout:" + label)), ms))]);
}
function quarantine(tabId) { badTabs[tabId] = Date.now(); }
function isBad(tabId) {
  const t = badTabs[tabId];
  if (!t) return false;
  if (Date.now() - t > 60000) { delete badTabs[tabId]; return false; }
  return true;
}

// Multi-tab sticky attachment: several tabs may stay attached at once.
const attached = new Set();

async function cdp(tabId, method, params) {
  if (isBad(tabId)) throw new Error("tab quarantined");
  const args = params || {};
  try {
    const r = await withTimeout(chrome.debugger.sendCommand({ tabId }, method, args), 12000, "sendCommand");
    delete badTabs[tabId];
    return r;
  } catch (e) {
    const msg = String((e && e.message) || e);
    // Timeout: quarantine, detach+reattach once, retry once.
    if (/bridge-timeout/.test(msg)) {
      quarantine(tabId);
      try { await withTimeout(chrome.debugger.detach({ tabId }), 3000, "detach1"); } catch (e2) {}
      try {
        await withTimeout(chrome.debugger.attach({ tabId }, "1.3"), 5000, "attach");
        attached.add(tabId);
        delete badTabs[tabId];
      } catch (e2) {
        quarantine(tabId);
        throw e2;
      }
      try {
        const r2 = await withTimeout(chrome.debugger.sendCommand({ tabId }, method, args), 12000, "sendCommand2");
        delete badTabs[tabId];
        return r2;
      } catch (e3) {
        quarantine(tabId);
        throw e3;
      }
    }
    // Attachment/context errors: NO quarantine; reattach and retry once.
    if (/not attached|another debugger|no target with given id|detached while handling|cannot find context|execution context/i.test(msg)) {
      attached.delete(tabId);
      try { await withTimeout(chrome.debugger.detach({ tabId }), 3000, "detachfix2"); } catch (e2) {}
      await withTimeout(chrome.debugger.attach({ tabId }, "1.3"), 5000, "attach");
      attached.add(tabId);
      const r2 = await withTimeout(chrome.debugger.sendCommand({ tabId }, method, args), 12000, "sendCommand2");
      delete badTabs[tabId];
      return r2;
    }
    // Any other error: throw immediately, no quarantine, no detach.
    throw e;
  }
}

async function attachTo(tabId) {
  if (isBad(tabId)) throw new Error("tab quarantined");
  if (attached.has(tabId)) return;
  try {
    await withTimeout(chrome.debugger.attach({ tabId }, "1.3"), 5000, "attach");
  } catch (e) {
    if (/already attached/i.test(String((e && e.message) || e))) {
      try { await withTimeout(chrome.debugger.detach({ tabId }), 3000, "detachfix"); } catch (e2) {}
      try {
        await withTimeout(chrome.debugger.attach({ tabId }, "1.3"), 5000, "attach");
      } catch (e3) {
        quarantine(tabId);
        throw e3;
      }
    } else {
      quarantine(tabId);
      throw e;
    }
  }
  attached.add(tabId);
}

if (chrome.debugger && chrome.debugger.onDetach && chrome.debugger.onDetach.addListener) {
  chrome.debugger.onDetach.addListener((src) => { if (src && src.tabId != null) attached.delete(src.tabId); });
}
if (chrome.tabs && chrome.tabs.onRemoved && chrome.tabs.onRemoved.addListener) {
  chrome.tabs.onRemoved.addListener((id) => { attached.delete(id); delete badTabs[id]; });
}

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

async function resolveTab(task) {
  if (task.tabId !== undefined && task.tabId !== null && task.tabId !== "") {
    const tabId = Number(task.tabId);
    let t;
    try { t = await chrome.tabs.get(tabId); }
    catch (e) { throw new Error("no tab " + tabId); }
    return { tabId, url: (t && t.url) || "" };
  }
  if (task.tabMatch) {
    const tabs = await chrome.tabs.query({ url: task.tabMatch });
    if (!tabs.length) return { error: "no tab matching " + task.tabMatch };
    return { tabId: tabs[0].id, url: tabs[0].url || "" };
  }
  return { error: "need tabId or tabMatch" };
}

function tabShape(t) {
  return { id: t.id, url: (t.url || "").slice(0, 160), title: (t.title || "").slice(0, 80), active: !!t.active, windowId: t.windowId };
}

async function dispatch(task) {
  if (task.op === "ping") {
    const tabs = await chrome.tabs.query({});
    const clientId = await getClientId();
    return {
      ok: true, version: VERSION, clientId,
      tabs: tabs.slice(0, 120).map(tabShape),
      attached: [...attached]
    };
  }
  if (task.op === "query") {
    const tabs = await chrome.tabs.query({});
    return { ok: true, tabs: tabs.map(tabShape), attached: [...attached] };
  }
  if (task.op === "detach") {
    const out = [];
    for (const t of await chrome.debugger.getTargets()) {
      if (t.attached) { try { await chrome.debugger.detach({ tabId: t.tabId }); out.push(t.tabId); } catch (e) {} }
    }
    attached.clear();
    return { ok: true, detached: out };
  }
  if (task.op === "open") {
    const url = String(task.url || "about:blank");
    const tab = await chrome.tabs.create({ url, active: task.active !== false });
    return { ok: true, tabId: tab.id, url: (tab.url || url).slice(0, 160) };
  }
  if (task.op === "batch") {
    const ops = Array.isArray(task.ops) ? task.ops.slice(0, 50) : [];
    if (!ops.length) return { ok: false, error: "empty ops" };
    const results = [];
    for (const sub of ops) {
      if (sub && sub.op === "batch") { results.push({ ok: false, error: "no nested batch" }); continue; }
      const inherited = Object.assign({}, sub);
      if ((inherited.tabId === undefined || inherited.tabId === null || inherited.tabId === "") &&
          task.tabId !== undefined && task.tabId !== null && task.tabId !== "") inherited.tabId = task.tabId;
      if (!inherited.tabMatch && task.tabMatch) inherited.tabMatch = task.tabMatch;
      results.push(await handle(inherited));
    }
    return { ok: true, results, count: results.length };
  }

  if (task.op === "eval" || task.op === "evalId") {
    const resolved = await resolveTab(task);
    if (resolved.error) return { ok: false, error: resolved.error };
    const { tabId, url } = resolved;
    await attachTo(tabId);
    const r = await cdp(tabId, "Runtime.evaluate", {
      expression: String(task.expression || "1"),
      returnByValue: true,
      awaitPromise: task.awaitPromise !== false,
      userGesture: !!task.userGesture
    });
    return { ok: true, tabId, url, result: r };
  }

  if (task.op === "cdp") {
    const resolved = await resolveTab(task);
    if (resolved.error) return { ok: false, error: resolved.error };
    const { tabId, url } = resolved;
    await attachTo(tabId);
    const result = await cdp(tabId, String(task.method || ""), task.params || {});
    return { ok: true, tabId, url, result };
  }

  if (task.op === "gesture") {
    const resolved = await resolveTab(task);
    if (resolved.error) return { ok: false, error: resolved.error };
    const { tabId, url } = resolved;
    await attachTo(tabId);
    const steps = Array.isArray(task.path) ? task.path.slice(0, 200) : [];
    if (!steps.length) return { ok: false, tabId, url, error: "empty path" };
    const t0 = Date.now();
    let sent = 0, aborted = false;
    for (const s of steps) {
      if (Date.now() - t0 > 9000) { aborted = true; break; }
      const x = Number(s[0]) || 0, y = Number(s[1]) || 0, dt = Math.max(0, Math.min(200, Number(s[2]) || 10));
      await cdp(tabId, "Input.dispatchMouseEvent", {
        type: "mouseMoved", x, y, buttons: 0, pointerType: "mouse", timestamp: Date.now() / 1000
      });
      await sleep(dt);
      sent++;
    }
    const last = steps[Math.min(sent, steps.length) - 1] || steps[steps.length - 1];
    const x = Number(last[0]) || 0, y = Number(last[1]) || 0;
    if (task.click && !aborted) {
      const hold = Math.max(40, Math.min(300, Number(task.click.holdMs) || 90));
      const button = task.click.button || "left";
      await cdp(tabId, "Input.dispatchMouseEvent", {
        type: "mousePressed", x, y, button, buttons: 1, clickCount: 1, pointerType: "mouse", timestamp: Date.now() / 1000
      });
      await sleep(hold);
      await cdp(tabId, "Input.dispatchMouseEvent", {
        type: "mouseReleased", x, y, button, buttons: 0, clickCount: 1, pointerType: "mouse", timestamp: Date.now() / 1000
      });
    }
    return { ok: true, tabId, url, dispatched: sent, total: steps.length, aborted, last: [x, y], clicked: !!task.click && !aborted };
  }

  if (task.op === "keys") {
    const resolved = await resolveTab(task);
    if (resolved.error) return { ok: false, error: resolved.error };
    const { tabId, url } = resolved;
    await attachTo(tabId);
    const keys = Array.isArray(task.keys) ? task.keys.slice(0, 400) : [];
    if (!keys.length) return { ok: false, tabId, url, error: "empty keys" };
    const t0 = Date.now();
    let sent = 0, aborted = false;
    for (const k of keys) {
      if (Date.now() - t0 > 12000) { aborted = true; break; }
      const dt = Math.max(5, Math.min(400, Number(k.dt) || 60));
      const base = { key: String(k.key || ""), code: String(k.code || ""),
                     windowsVirtualKeyCode: Number(k.vk) || 0, nativeVirtualKeyCode: Number(k.vk) || 0 };
      if (k.text) { base.text = String(k.text); }
      await cdp(tabId, "Input.dispatchKeyEvent", Object.assign({ type: "keyDown" }, base));
      await cdp(tabId, "Input.dispatchKeyEvent", Object.assign({ type: "keyUp" }, base));
      await sleep(dt);
      sent++;
    }
    return { ok: true, tabId, url, dispatched: sent, total: keys.length, aborted };
  }

  if (task.op === "wait") {
    const resolved = await resolveTab(task);
    if (resolved.error) return { ok: false, error: resolved.error };
    const { tabId, url } = resolved;
    await attachTo(tabId);
    const kind = String(task.kind || "");
    const val = task.value != null ? String(task.value) : "";
    let timeoutMs = Number(task.timeoutMs);
    if (!isFinite(timeoutMs)) timeoutMs = 8000;
    timeoutMs = Math.max(200, Math.min(9000, Math.round(timeoutMs)));
    const visible = task.visible === false ? "false" : "true";
    const expression =
      "(async () => { const t0 = performance.now(); const kind = " + JSON.stringify(kind) +
      ", val = " + JSON.stringify(val) + ", deadline = t0 + " + timeoutMs + ";" +
      " const seen = () => { try {" +
      " if (kind === \"selector\") { const el = document.querySelector(val); if (!el) return false;" +
      " if (" + visible + " === false) return true; const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; }" +
      " if (kind === \"text\") return document.body && (document.body.innerText || \"\").includes(val);" +
      " if (kind === \"url\") return location.href.includes(val);" +
      " if (kind === \"gone\") return !document.querySelector(val);" +
      " if (kind === \"ready\") return document.readyState === \"complete\";" +
      " return false; } catch (e) { return false; } };" +
      " while (performance.now() < deadline) { let ok = false; try { ok = seen(); } catch (e) {}" +
      " if (ok) return { ok: true, met: true, after_ms: Math.round(performance.now() - t0) };" +
      " await new Promise(r => setTimeout(r, 100)); }" +
      " return { ok: true, met: false, after_ms: Math.round(performance.now() - t0) }; })()";
    const r = await cdp(tabId, "Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    const v = (r && r.result && r.result.value) || {};
    return { ok: true, tabId, url, met: !!v.met, after_ms: Number(v.after_ms) || 0 };
  }

  if (task.op === "shot") {
    const resolved = await resolveTab(task);
    if (resolved.error) return { ok: false, error: resolved.error };
    const { tabId, url } = resolved;
    await attachTo(tabId);
    const format = task.format === "png" ? "png" : "jpeg";
    let quality = Number(task.quality);
    if (!isFinite(quality)) quality = 72;
    quality = Math.max(1, Math.min(100, Math.round(quality)));
    let activated = false, restoreId = null, switched = false;
    try {
      if (task.activate !== false) {
        const t = await chrome.tabs.get(tabId);
        const windowId = t && t.windowId;
        const prev = await chrome.tabs.query({ active: true, windowId });
        if (prev[0] && prev[0].id !== tabId) {
          await chrome.tabs.update(tabId, { active: true });
          await sleep(90);
          restoreId = prev[0].id;
          switched = true;
          activated = true;
        }
      }
      const params = { format, fromSurface: true };
      if (format === "jpeg") params.quality = quality;
      if (task.fullPage) {
        const m = await cdp(tabId, "Page.getLayoutMetrics", {});
        const size = (m && m.cssContentSize) || { width: 0, height: 0 };
        params.clip = { x: 0, y: 0, width: Number(size.width) || 0, height: Math.min(Number(size.height) || 0, 12000), scale: 1 };
        params.captureBeyondViewport = true;
      } else if (task.clip) {
        params.clip = task.clip;
      }
      const result = await cdp(tabId, "Page.captureScreenshot", params);
      return { ok: true, tabId, url, result, activated };
    } finally {
      if (switched) {
        try { await chrome.tabs.update(restoreId, { active: true }); } catch (e) {}
        await sleep(30);
      }
    }
  }

  if (task.op === "touch") {
    const resolved = await resolveTab(task);
    if (resolved.error) return { ok: false, error: resolved.error };
    const { tabId, url } = resolved;
    await attachTo(tabId);
    const action = String(task.action || "tap");
    const x = Math.max(0, Number(task.x) || 0), y = Math.max(0, Number(task.y) || 0);
    const x2 = task.x2 != null ? Math.max(0, Number(task.x2) || 0) : x;
    const y2 = task.y2 != null ? Math.max(0, Number(task.y2) || 0) : y;
    const clampMs = (v, dflt, lo, hi) => { let n = Number(v); if (!isFinite(n)) n = dflt; return Math.max(lo, Math.min(hi, n)); };
    if (task.emulate === true) {
      await cdp(tabId, "Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 1 });
    }
    const pt = (px, py) => ({ x: px, y: py, id: 1, radiusX: 4, radiusY: 4, force: 1 });
    if (action === "swipe") {
      let steps = Math.round(Number(task.steps));
      if (!isFinite(steps)) steps = 12;
      steps = Math.max(1, Math.min(100, steps));
      const durationMs = clampMs(task.durationMs, 300, 0, 10000);
      await cdp(tabId, "Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [pt(x, y)] });
      for (let i = 1; i <= steps; i++) {
        const px = x + (x2 - x) * (i / steps), py = y + (y2 - y) * (i / steps);
        await cdp(tabId, "Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [pt(px, py)] });
        await sleep(durationMs / steps);
      }
      await cdp(tabId, "Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    } else {
      // tap (default) / longpress
      const holdMs = action === "longpress" ? clampMs(task.holdMs, 650, 0, 10000) : clampMs(task.holdMs, 80, 0, 10000);
      await cdp(tabId, "Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [pt(x, y)] });
      await sleep(holdMs);
      await cdp(tabId, "Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    }
    return { ok: true, tabId, url, action };
  }

  return { ok: false, error: "unknown op " + task.op };
}

async function handle(task) {
  const t0 = Date.now();
  let payload;
  try { payload = await dispatch(task); }
  catch (e) { payload = { ok: false, error: String((e && e.message) || e) }; }
  if (payload && typeof payload === "object" && payload.ms === undefined) payload.ms = Date.now() - t0;
  return payload;
}

async function loop() {
  while (true) {
    let r;
    try { r = await api("/next?wait=20"); } catch (e) { await sleep(1000); continue; }
    if (r.status === 200) {
      lastTaskAt = Date.now();
      let task;
      try { task = await r.json(); } catch (e) { await sleep(150); continue; }
      let payload;
      try { payload = await handle(task); } catch (e) { payload = { ok: false, error: String((e && e.message) || e) }; }
      try { await api("/done", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: task.id, payload }) }); } catch (e) {}
      continue;
    }
    await sleep(150);
    await maybeIdleDetach();
  }
}

// v0.5.1: sticky attachment keeps the debugger warm between tasks, but the
// "started debugging" infobar would otherwise stay forever. After 3 idle
// minutes, detach every kept tab (the next task re-attaches automatically).
let lastTaskAt = Date.now();
const IDLE_DETACH_MS = 180000;
async function maybeIdleDetach() {
  if (!attached.size || Date.now() - lastTaskAt < IDLE_DETACH_MS) return;
  const ids = [...attached];
  for (const id of ids) {
    try { await withTimeout(chrome.debugger.detach({ tabId: id }), 3000, "detachIdle"); } catch (e) {}
    attached.delete(id);
  }
}

let looping = false;
function ensureLoop() { if (!looping) { looping = true; loop(); } }

// Self-keepalive — an extension-API call every 20s resets Chrome's 30s
// service-worker idle timer, so the poll loop stays alive indefinitely.
if (chrome.alarms && chrome.alarms.create) chrome.alarms.create("revive", { periodInMinutes: 1 });
if (chrome.alarms && chrome.alarms.onAlarm && chrome.alarms.onAlarm.addListener) chrome.alarms.onAlarm.addListener(() => ensureLoop());
setInterval(function(){ try { chrome.runtime.getPlatformInfo(function(){}); } catch (e) {} }, 20000);
ensureLoop();
if (chrome.runtime && chrome.runtime.onStartup && chrome.runtime.onStartup.addListener) chrome.runtime.onStartup.addListener(() => ensureLoop());
if (chrome.runtime && chrome.runtime.onInstalled && chrome.runtime.onInstalled.addListener) chrome.runtime.onInstalled.addListener(() => ensureLoop());
