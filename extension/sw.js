// Hermes Bridge v0.4.2 - local control bridge (poll loop + chrome.debugger relay)
// v0.2.0: "gesture" — batched human-like mouse path + click in ONE task.
// v0.3.0: "open" — create a tab with no existing tab needed (chrome.tabs.create);
//         "keys" — batched human-paced typing (keyDown/keyUp pairs in ONE task).
// v0.4.0: token auth — auto-handshake with the local server (GET /handshake; readable
//         only with host permission for 127.0.0.1:8123); every request carries
//         X-Bridge-Token. A webpage can neither read the token nor send custom headers,
//         so the bridge is unreachable from the web even while it runs.
const SERVER = "http://127.0.0.1:8123";
const VERSION = "0.4.2";
let attachedTab = -1;
let busy = false;
let TOKEN = "";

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
  const send = (tk) => fetch(SERVER + path, Object.assign({}, opts, {
    headers: Object.assign({}, (opts && opts.headers) || {}, { "X-Bridge-Token": tk || "" })
  }));
  let r = await send(t);
  if (r.status === 401) {           // token rotated/restarted — re-handshake once
    t = await getToken(true);
    r = await send(t);
  }
  return r;
}

// v0.4.2: time-bounded debugger calls. A wedged tab renderer can make
// chrome.debugger.attach()/sendCommand() hang forever, freezing the whole
// poll loop (busy never clears, keepalive prevents idle-kill). Every debugger
// call now races a timeout; a tab that times out is quarantined for 60s so
// its tasks fail fast instead of re-hanging the loop.
let badTabs = {};
function withTimeout(p, ms, label) {
  return Promise.race([p, new Promise((_, rej) => setTimeout(() => rej(new Error("bridge-timeout:" + label)), ms))]);
}
function quarantine(tabId) { badTabs[tabId] = Date.now(); attachedTab = -1; }
function isBad(tabId) {
  const t = badTabs[tabId];
  if (!t) return false;
  if (Date.now() - t > 60000) { delete badTabs[tabId]; return false; }
  return true;
}

async function cdp(tabId, method, params) {
  if (isBad(tabId)) throw new Error("tab quarantined");
  try {
    return await withTimeout(chrome.debugger.sendCommand({ tabId }, method, params || {}), 12000, "sendCommand");
  } catch (e) {
    quarantine(tabId);
    try { await withTimeout(chrome.debugger.detach({ tabId }), 3000, "detach1"); } catch (e2) {}
    try {
      await withTimeout(chrome.debugger.attach({ tabId }, "1.3"), 5000, "attach");
      attachedTab = tabId;
      delete badTabs[tabId];
      return await withTimeout(chrome.debugger.sendCommand({ tabId }, method, params || {}), 12000, "sendCommand2");
    } catch (e3) {
      quarantine(tabId);
      throw e3;
    }
  }
}

async function attachTo(tabId) {
  if (isBad(tabId)) throw new Error("tab quarantined");
  if (attachedTab !== tabId) {
    if (attachedTab !== -1) { try { await withTimeout(chrome.debugger.detach({ tabId: attachedTab }), 3000, "detach"); } catch (e) {} }
    await withTimeout(chrome.debugger.attach({ tabId }, "1.3"), 5000, "attach");
    attachedTab = tabId;
  }
}

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

async function handle(task) {
  if (task.op === "ping") {
    const tabs = await chrome.tabs.query({});
    return {
      ok: true, version: VERSION,
      tabs: tabs.slice(0, 60).map(t => ({ id: t.id, url: (t.url || "").slice(0, 160), title: (t.title || "").slice(0, 80) }))
    };
  }
  if (task.op === "detach") {
    const out = [];
    for (const t of await chrome.debugger.getTargets()) {
      if (t.attached) { try { await chrome.debugger.detach({ tabId: t.tabId }); out.push(t.tabId); } catch (e) {} }
    }
    attachedTab = -1;
    return { ok: true, detached: out };
  }
  if (task.op === "open") {
    const url = String(task.url || "https://www.instagram.com/");
    const tab = await chrome.tabs.create({ url });
    return { ok: true, tabId: tab.id, url: (tab.url || url).slice(0, 160) };
  }
  const match = task.tabMatch || "*://*.instagram.com/*";
  const tabs = await chrome.tabs.query({ url: match });
  if (!tabs.length) return { ok: false, error: "no tab matching " + match };
  const tabId = tabs[0].id;
  await attachTo(tabId);

  if (task.op === "gesture") {
    const steps = Array.isArray(task.path) ? task.path.slice(0, 200) : [];
    if (!steps.length) return { ok: false, error: "empty path" };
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
    return { ok: true, dispatched: sent, total: steps.length, aborted, last: [x, y], clicked: !!task.click && !aborted, url: tabs[0].url };
  }

  if (task.op === "keys") {
    const keys = Array.isArray(task.keys) ? task.keys.slice(0, 400) : [];
    if (!keys.length) return { ok: false, error: "empty keys" };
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
    return { ok: true, dispatched: sent, total: keys.length, aborted };
  }

  const result = await cdp(tabId, task.method, task.params);
  return { ok: true, tabId, url: tabs[0].url, result };
}

async function tick() {
  if (!busy) {
    busy = true;
    try {
      const r = await api("/next", { cache: "no-store" });
      if (r.status === 200) {
        const task = await r.json();
        let payload;
        try { payload = await handle(task); }
        catch (e) { payload = { ok: false, error: String((e && e.message) || e) }; }
        try {
          await api("/done", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id: task.id, payload })
          });
        } catch (e) {}
      }
    } catch (e) { /* server offline - keep trying */ }
    busy = false;
  }
  setTimeout(tick, 600);
}

// v0.4.1: self-keepalive — an extension-API call every 20s resets Chrome's 30s
//         service-worker idle timer, so the poll loop stays alive indefinitely.
chrome.alarms.create("revive", { periodInMinutes: 1 });
chrome.alarms.onAlarm.addListener(() => tick());
setInterval(function(){ try { chrome.runtime.getPlatformInfo(function(){}); } catch (e) {} }, 20000);
tick();
chrome.runtime.onStartup.addListener(() => tick());
chrome.runtime.onInstalled.addListener(() => tick());
