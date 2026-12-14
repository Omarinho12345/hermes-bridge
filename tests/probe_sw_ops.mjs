// probe_sw_ops.mjs — vm self-test for extension/sw.js v0.5.0 (no deps)
// Loads sw.js in a node:vm sandbox with stubbed chrome.* / fetch, then calls
// the sandbox's handle(task) directly and asserts the CONTRACT.md §2 checklist.
// Run: node tests/probe_sw_ops.mjs   (exit 1 if any assertion fails)
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const swPath = path.join(here, '..', 'extension', 'sw.js');

function out(s) { fs.writeSync(1, s + '\n'); }

// ---------------------------------------------------------------- stubs ---
const tabsState = [
  { id: 1, url: 'https://example.com/alpha', title: 'Alpha', active: true, windowId: 100 },
  { id: 2, url: 'https://example.com/beta', title: 'Beta', active: false, windowId: 100 },
  { id: 3, url: 'https://example.com/gamma', title: 'Gamma', active: false, windowId: 100 },
];
const attachCalls = [];
const detachCalls = [];
const sendCommandCalls = [];
const tabsUpdateCalls = [];
const tabsCreateCalls = [];
const donePosts = [];
const fetchCalls = [];
const attachedStub = new Set();
const alarmCreates = [];
const sendState = { rejectOnce: null, rejectAlways: null, evalResponder: null };

function wildMatch(pattern, str) {
  const re = new RegExp('^' + String(pattern).replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*') + '$');
  return re.test(str);
}
function findTab(id) { return tabsState.find(t => t.id === Number(id)); }

const chromeStub = {
  debugger: {
    async attach(target) { attachCalls.push(target.tabId); attachedStub.add(target.tabId); },
    async detach(target) { detachCalls.push(target.tabId); attachedStub.delete(target.tabId); },
    async getTargets() { return tabsState.map(t => ({ tabId: t.id, attached: attachedStub.has(t.id) })); },
    async sendCommand(target, method, params) {
      sendCommandCalls.push({ tabId: target.tabId, method, params: params || {} });
      if (sendState.rejectOnce) { const e = sendState.rejectOnce; sendState.rejectOnce = null; throw e; }
      if (sendState.rejectAlways) throw sendState.rejectAlways;
      if (method === 'Runtime.evaluate') {
        return sendState.evalResponder ? sendState.evalResponder(params || {}) : { result: { value: 42 } };
      }
      if (method === 'Page.captureScreenshot') return { data: 'ZmFrZV9iYXNlNjQ=' };
      if (method === 'Page.getLayoutMetrics') return { cssContentSize: { width: 800, height: 2400 } };
      return {};
    },
    onDetach: { addListener(_fn) {} },
  },
  tabs: {
    async get(id) {
      const t = findTab(id);
      if (!t) throw new Error('No tab with id: ' + id);
      return { ...t };
    },
    async query(q) {
      q = q || {};
      let r = tabsState.slice();
      if (q.url) r = r.filter(t => wildMatch(q.url, t.url || ''));
      if (q.active !== undefined) r = r.filter(t => !!t.active === q.active);
      if (q.windowId !== undefined) r = r.filter(t => t.windowId === q.windowId);
      return r.map(t => ({ ...t }));
    },
    async create(props) {
      tabsCreateCalls.push(props);
      const id = Math.max(0, ...tabsState.map(t => t.id)) + 1;
      const tab = { id, url: props.url || '', title: '', active: !!props.active, windowId: 100 };
      if (tab.active) tabsState.forEach(t => { if (t.windowId === 100) t.active = false; });
      tabsState.push(tab);
      return { ...tab };
    },
    async update(tabId, props) {
      tabsUpdateCalls.push({ tabId, props: { ...props } });
      const t = findTab(tabId);
      if (!t) throw new Error('No tab with id: ' + tabId);
      if (props.active) tabsState.forEach(x => { if (x.windowId === t.windowId) x.active = false; });
      Object.assign(t, props);
      return { ...t };
    },
    onRemoved: { addListener(_fn) {} },
  },
  storage: {
    _store: { bridge_cid: 'c-probe-test' },
    async get(key) {
      if (typeof key === 'string') return { [key]: this._store[key] };
      return { ...this._store };
    },
    async set(obj) { Object.assign(this._store, obj || {}); },
  },
  alarms: {
    create(name, opts) { alarmCreates.push({ name, opts }); },
    onAlarm: { addListener(_fn) {} },
  },
  runtime: {
    getPlatformInfo(cb) { if (cb) cb({ os: 'win', arch: 'x86-64' }); },
    onStartup: { addListener(_fn) {} },
    onInstalled: { addListener(_fn) {} },
  },
};

async function fetchStub(url, opts) {
  const u = String(url);
  fetchCalls.push({ url: u, opts: opts || {} });
  if (u.includes('/handshake')) {
    return { ok: true, status: 200, json: async () => ({ token: 'probe-token', version: '3.0' }) };
  }
  if (u.includes('/done')) {
    donePosts.push(opts || {});
    return { ok: true, status: 200, json: async () => ({ ok: true }) };
  }
  // /next and anything else: 204 so the long-poll loop just idles on sleep(150)
  return { ok: false, status: 204, json: async () => ({}) };
}

// ------------------------------------------------------------- load sw.js ---
const sandbox = {
  chrome: chromeStub,
  fetch: fetchStub,
  console,
  setTimeout: (fn, ms, ...a) => setTimeout(fn, ms, ...a),
  clearTimeout,
  clearInterval,
  setInterval: (fn, ms, ...a) => { const t = setInterval(fn, ms, ...a); if (t.unref) t.unref(); return t; },
};
sandbox.globalThis = sandbox;
sandbox.self = sandbox;
vm.createContext(sandbox);
const src = fs.readFileSync(swPath, 'utf8') + '\n;globalThis.handle = handle;\n';
vm.runInContext(src, sandbox, { filename: 'sw.js' });
const handle = sandbox.handle;

// ---------------------------------------------------------------- runner ---
let passed = 0, failed = 0;
const failures = [];
function short(v) {
  try { const s = JSON.stringify(v); return s && s.length > 220 ? s.slice(0, 220) + '…' : s; } catch (e) { return String(v); }
}
function check(label, cond, extra) {
  if (cond) { passed++; out('PASS ' + label); }
  else { failed++; failures.push(label); out('FAIL ' + label + (extra !== undefined ? ' :: ' + short(extra) : '')); }
}
function lastEvalExpr() {
  for (let i = sendCommandCalls.length - 1; i >= 0; i--) {
    if (sendCommandCalls[i].method === 'Runtime.evaluate') return String(sendCommandCalls[i].params.expression || '');
  }
  return '';
}

async function main() {
  if (typeof handle !== 'function') {
    check('0 sandbox exposes handle(task)', false, typeof handle);
    return;
  }
  check('0 sandbox exposes handle(task)', true);

  // ---- 1 ping ------------------------------------------------------------
  const ping = await handle({ op: 'ping' });
  check('1 ping -> ok', ping.ok === true, ping);
  check('1 ping -> version 0.5.1', ping.version === '0.5.1', ping.version);
  check('1 ping -> tabs have active/windowId',
    Array.isArray(ping.tabs) && ping.tabs.length >= 2 &&
    ping.tabs.every(t => typeof t.active === 'boolean' && t.windowId !== undefined && 'id' in t && 'url' in t), ping.tabs);
  check('1 ping -> attached is array', Array.isArray(ping.attached), ping.attached);
  check('1 ping -> ms present', typeof ping.ms === 'number', ping.ms);
  // (loop /next check is at the end: the poll loop is async and may not have
  // reached its first /next fetch yet at ping time)

  // ---- 9 sticky attach (run early, while tab 2 is not yet attached,
  //      so the tab1 -> tab2 switch is genuinely exercised) ---------------
  const detachMark9 = detachCalls.length;
  const s1 = await handle({ op: 'eval', tabId: 1, expression: '1' });
  const s2 = await handle({ op: 'eval', tabId: 2, expression: '2' });
  check('9 sticky eval tab1 ok', s1.ok === true, s1);
  check('9 sticky eval tab2 ok', s2.ok === true, s2);
  check('9 sticky detach NOT called between tab1 and tab2 evals',
    detachCalls.length === detachMark9, { before: detachMark9, after: detachCalls.length, detachCalls });
  check('9 sticky both tabs end up attached (stub)', attachedStub.has(1) && attachedStub.has(2),
    [...attachedStub]);

  // ---- 2 eval by tabId ---------------------------------------------------
  const ev = await handle({ op: 'eval', tabId: 1, expression: '40+2' });
  check('2 eval tabId -> ok', ev.ok === true, ev);
  check('2 eval -> result passes through', !!(ev.result && ev.result.result && ev.result.result.value === 42), ev.result);
  check('2 eval -> tabId + url in payload', ev.tabId === 1 && ev.url === 'https://example.com/alpha', ev);
  check('2 eval -> ms present', typeof ev.ms === 'number', ev.ms);

  // ---- 3 batch inherits tabId --------------------------------------------
  const batch = await handle({
    op: 'batch', tabId: 1,
    ops: [{ op: 'eval', expression: '1' }, { op: 'eval', expression: '2' }],
  });
  check('3 batch -> ok', batch.ok === true, batch);
  check('3 batch -> results array of 2', Array.isArray(batch.results) && batch.results.length === 2, batch.results);
  check('3 batch -> both entries ok', Array.isArray(batch.results) && batch.results.every(r => r.ok === true), batch.results);
  check('3 batch -> sub-ops inherit tabId', Array.isArray(batch.results) && batch.results.every(r => r.tabId === 1), batch.results);

  // ---- 4 wait --------------------------------------------------------------
  sendState.evalResponder = () => ({ result: { value: { ok: true, met: true, after_ms: 50 } } });
  const w = await handle({ op: 'wait', tabId: 1, kind: 'selector', value: '#app', timeoutMs: 1000 });
  sendState.evalResponder = null;
  check('4 wait -> ok', w.ok === true, w);
  check('4 wait -> payload.met true', w.met === true, w);
  check('4 wait -> after_ms passes through (50)', w.after_ms === 50, w.after_ms);
  // timeoutMs clamp 200..9000, observed via the generated expression
  sendState.evalResponder = () => ({ result: { value: { ok: true, met: true, after_ms: 1 } } });
  await handle({ op: 'wait', tabId: 1, kind: 'selector', value: '#x', timeoutMs: 999999 });
  check('4 wait timeoutMs clamped high to 9000', lastEvalExpr().includes('t0 + 9000'), lastEvalExpr().slice(0, 160));
  await handle({ op: 'wait', tabId: 1, kind: 'selector', value: '#x', timeoutMs: 1 });
  check('4 wait timeoutMs clamped low to 200', lastEvalExpr().includes('t0 + 200'), lastEvalExpr().slice(0, 160));
  sendState.evalResponder = null;

  // ---- 5 shot on NON-active tab (tab2 while tab1 active) ------------------
  const updMark5 = tabsUpdateCalls.length;
  const shot5 = await handle({ op: 'shot', tabId: 2 });
  const upd5 = tabsUpdateCalls.slice(updMark5);
  check('5 shot non-active -> ok', shot5.ok === true, shot5);
  check('5 shot non-active -> payload.activated true', shot5.activated === true, shot5.activated);
  check('5 shot non-active -> result.data present',
    !!(shot5.result && typeof shot5.result.data === 'string' && shot5.result.data.length > 0), shot5.result);
  check('5 shot -> tabs.update activates tab2 then restores tab1',
    upd5.length === 2 && upd5[0].tabId === 2 && upd5[0].props.active === true &&
    upd5[1].tabId === 1 && upd5[1].props.active === true, upd5);

  // ---- 6 shot on already-active tab (tab1, restored active above) ---------
  const updMark6 = tabsUpdateCalls.length;
  const shot6 = await handle({ op: 'shot', tabId: 1 });
  check('6 shot active tab -> ok', shot6.ok === true, shot6);
  check('6 shot active tab -> activated false', shot6.activated === false, shot6.activated);
  check('6 shot active tab -> no switch/restore tabs.update calls',
    tabsUpdateCalls.length === updMark6, tabsUpdateCalls.slice(updMark6));

  // ---- 5b shot finally-restore even when capture fails ---------------------
  sendState.rejectOnce = new Error('boom-shot');
  const updMark5b = tabsUpdateCalls.length;
  const shotErr = await handle({ op: 'shot', tabId: 2 });
  const upd5b = tabsUpdateCalls.slice(updMark5b);
  check('5b shot capture error -> ok:false', shotErr.ok === false && String(shotErr.error).includes('boom-shot'), shotErr);
  check('5b shot finally restores previous active tab even on capture error',
    upd5b.length === 2 && upd5b[0].tabId === 2 && upd5b[1].tabId === 1 && upd5b[1].props.active === true, upd5b);

  // ---- 7 touch tap ---------------------------------------------------------
  const scMark7 = sendCommandCalls.length;
  const touch = await handle({ op: 'touch', tabId: 1, action: 'tap', x: 10, y: 20 });
  const touchCalls = sendCommandCalls.slice(scMark7).filter(c => c.method === 'Input.dispatchTouchEvent');
  check('7 touch tap -> ok', touch.ok === true, touch);
  check('7 touch tap -> exactly two dispatchTouchEvent calls', touchCalls.length === 2, touchCalls);
  check('7 touch tap -> first is touchStart with point (10,20)',
    touchCalls.length === 2 && touchCalls[0].params.type === 'touchStart' &&
    Array.isArray(touchCalls[0].params.touchPoints) && touchCalls[0].params.touchPoints.length === 1 &&
    touchCalls[0].params.touchPoints[0].x === 10 && touchCalls[0].params.touchPoints[0].y === 20, touchCalls[0]);
  check('7 touch tap -> second is touchEnd with touchPoints []',
    touchCalls.length === 2 && touchCalls[1].params.type === 'touchEnd' &&
    Array.isArray(touchCalls[1].params.touchPoints) && touchCalls[1].params.touchPoints.length === 0, touchCalls[1]);

  // ---- 8 quarantine only on timeout (isolated tab 3) -----------------------
  const detachMark8 = detachCalls.length;
  sendState.rejectOnce = new Error('boom');
  const q1 = await handle({ op: 'eval', tabId: 3, expression: '1' });
  check("8 sendCommand 'boom' once -> eval ok:false with boom",
    q1.ok === false && String(q1.error).includes('boom'), q1);
  check('8 non-timeout/non-attachment error does NOT detach (cdp other-error path)',
    detachCalls.length === detachMark8, { before: detachMark8, after: detachCalls.length });
  const q2 = await handle({ op: 'eval', tabId: 3, expression: '2' });
  check('8 next eval after boom still works (not quarantined)', q2.ok === true, q2);

  sendState.rejectAlways = new Error('bridge-timeout:sendCommand');
  const q3 = await handle({ op: 'eval', tabId: 3, expression: '3' });
  sendState.rejectAlways = null;
  check('8 bridge-timeout eval (incl. retry) -> ok:false',
    q3.ok === false && String(q3.error).includes('bridge-timeout'), q3);
  const q4 = await handle({ op: 'eval', tabId: 3, expression: '4' });
  check("8 subsequent eval -> ok:false error contains 'tab quarantined'",
    q4.ok === false && String(q4.error).includes('tab quarantined'), q4);

  // ---- 10 unknown op -------------------------------------------------------
  const unk = await handle({ op: 'nope' });
  check("10 unknown op -> ok:false error contains 'unknown op'",
    unk.ok === false && String(unk.error).includes('unknown op'), unk);

  // ---- 11 tabMatch path + neither ------------------------------------------
  const tm = await handle({ op: 'eval', tabMatch: '*://example.com/beta*', expression: '7' });
  check('11 tabMatch eval -> ok with matched tabId/url',
    tm.ok === true && tm.tabId === 2 && String(tm.url).includes('beta'), tm);
  const neither = await handle({ op: 'eval', expression: '1' });
  check("11 neither tabId nor tabMatch -> ok:false 'need tabId or tabMatch'",
    neither.ok === false && String(neither.error).includes('need tabId or tabMatch'), neither);

  // ---- extra: continuous loop reached /next?wait=20 by now -----------------
  check('extra loop polls /next?wait=20 (fetch stub saw it)',
    fetchCalls.some(c => c.url.includes('/next?wait=20')), fetchCalls.map(c => c.url).slice(0, 5));
}

try {
  await main();
} catch (e) {
  failed++;
  failures.push('uncaught: ' + ((e && e.stack) || e));
  out('FAIL uncaught exception :: ' + ((e && e.stack) || e));
}
out('TOTAL: ' + passed + ' passed, ' + failed + ' failed (' + (passed + failed) + ' assertions)');
out(failed ? 'RESULT: FAIL -> ' + failures.join(' | ') : 'RESULT: PASS');
process.exit(failed ? 1 : 0);
