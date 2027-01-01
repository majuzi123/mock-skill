// Shared by exploration and field probes. A queued open only starts its hang timer
// once it has a browser slot. Results are consumed in input order by the caller.
function queue(limit) {
  const waiting = [];
  const initial = [];
  let active = 0;
  const stats = { opens: 0, peak: 0 };
  function pump() {
    while ((initial.length || waiting.length) && active < limit) {
      const { task, resolve, reject } = (initial.length ? initial : waiting).shift();
      active += 1;
      stats.opens += 1;
      stats.peak = Math.max(stats.peak, active);
      Promise.resolve().then(task).then(resolve, reject).finally(() => { active -= 1; pump(); });
    }
  }
  const run = (task, setup = false) => new Promise((resolve, reject) => {
    (setup ? initial : waiting).push({ task, resolve, reject });
    pump();
  });
  return { run, stats };
}

function network(page, counted = () => true) {
  const pending = new Set();
  let last = Date.now();
  page.on('request', (req) => {
    if (['websocket', 'eventsource'].includes(req.resourceType()) || /sockjs|__vite_ping|hot-update/.test(req.url()) || !counted(req)) return;
    pending.add(req);
    last = Date.now();
  });
  const done = (req) => { if (pending.delete(req)) last = Date.now(); };
  page.on('requestfinished', done);
  page.on('requestfailed', done);
  return (ms) => !pending.size && Date.now() - last >= ms;
}

// The files of the application itself (scripts, styles, fonts, images) do not change while one tool runs, but
// every candidate opens in a browser context of its own and would download all of them again. They are kept
// here after the first download and answered from memory. Contexts stay separate: only these files are shared,
// never cookies or storage. Only complete answers (200) are kept; anything else goes to the server as before.
// Only files from the application's own address are kept. A file from elsewhere may differ on every request
// (a random picture service): the normal page is compared across tool runs, and a picture kept by one run
// would then differ from the next run's on every candidate.
function assetCache(origin) {
  let replay;
  const kept = new Map();
  const stats = { fetched: 0, reused: 0 };
  const DROP = new Set(['content-encoding', 'content-length', 'transfer-encoding']); // the body is kept decoded
  const cacheable = (req) => req.method() === 'GET' && ['script', 'stylesheet', 'font', 'image', 'media'].includes(req.resourceType())
    && !/sockjs|__vite_ping|hot-update/.test(req.url()) && new URL(req.url()).origin === origin;
  // who: the account the page is opened as. A file is kept per account, and not at all when the server says it is
  // meant for one user (Set-Cookie, Cache-Control private / no-store, Vary on the cookie or the authorization).
  const personal = (h) => 'set-cookie' in h || /private|no-store/i.test(h['cache-control'] || '') || /cookie|authorization/i.test(h.vary || '');
  async function serve(route, who = '') {
    const request = route.request();
    const key = request.url();
    const url = `${who}\n${key}`;
    const type = request.resourceType();
    const shared = !who && replay;
    const restored = shared && !kept.has(url) && shared.get(key,type);
    if (restored) kept.set(url,Promise.resolve(restored));
    const first = !kept.has(url);
    if (first) {
      kept.set(url, route.fetch().then(async (resp) => (resp.status() === 200 && !personal(resp.headers())
        ? { status: 200, headers: Object.fromEntries(Object.entries(resp.headers()).filter(([k]) => !DROP.has(k.toLowerCase()))), body: await resp.body() }
        : null)).catch(() => null));
    }
    const got = await kept.get(url);
    if (!got) { kept.delete(url); return route.fallback(); }
    // A login may have fetched this before the snapshot was attached. Include
    // it only once it has also been requested by the ordinary marked page.
    if (shared && !restored) shared.add(key,type,got);
    stats[first ? 'fetched' : 'reused'] += 1;
    return route.fulfill(got);
  }
  return { cacheable, serve, stats, useSnapshot: value => { replay = value; } };
}

// Observe before navigation, including navigations triggered by actions.
async function observe(page) {
  await page.addInitScript(() => {
    let last = performance.now();
    new MutationObserver(() => { last = performance.now(); }).observe(document, {
      subtree: true, childList: true, characterData: true, attributes: true,
      attributeFilter: ['class', 'hidden', 'aria-busy', 'aria-hidden', 'disabled'],
    });
    window.__uxQuiet = () => performance.now() - last;
  });
}

// A project may send a failed request again after a pause (a retry wrapper around the HTTP client).
// During the pause the page and the network are quiet, so the adaptive wait would end before the
// final answer. Nothing is configured for this: the first failure injected for an endpoint gets the
// fixed wait, and whether the same request came again, and after how long, is remembered for that
// endpoint. Later failures of it wait for the retries to stop, or not at all when none was seen.
function retryWatch(now = Date.now) {
  const learned = new Map(); // endpoint -> { gap: longest pause before a retry (ms), count: retries seen }; gap 0 = not retried
  const pause = (gap) => Math.round(gap * 1.5) + 300;
  function open(key, clock) {
    const time = clock || now; // the time of the page, when the tool moves it
    let failedAt = null; let failures = 0; let gap = 0;
    return {
      request() { if (failedAt !== null) { gap = Math.max(gap, time() - failedAt); failedAt = null; } },
      failed() { failedAt = time(); failures += 1; },
      // Milliseconds still to wait before the page can be taken as final; 0 = no retry is coming.
      // The answer after the last retry may bring a message that is only shown for a few seconds,
      // so once the number of retries is known the wait ends shortly after the last of them.
      remaining(fixed) {
        if (!failures) return 0;
        if (failedAt === null) return 50; // a retry is on its way to the route handler
        const known = learned.get(key);
        const window = known && known.gap ? (failures > known.count ? 400 : pause(Math.max(gap, known.gap)))
          : gap ? pause(gap) : known ? 0 : fixed;
        const left = window - (time() - failedAt);
        if (left > 0) return left;
        learned.set(key, { gap: Math.max(known ? known.gap : 0, gap), count: Math.max(known ? known.count : 0, failures - 1) });
        return 0;
      },
    };
  }
  return { open, learned };
}

async function settlePage(page, idle, cfg, { adaptive, probe = false, action = false, held = false }) {
  const start = Date.now();
  const settle = cfg.settle || 1200;
  const limit = probe ? 8000 : 30000;
  // Keep the original navigation barrier even in adaptive mode, to allow delayed boot requests.
  if (!action) {
    if (probe && !adaptive) await page.waitForLoadState('networkidle', { timeout: limit }).catch(() => {});
    else while (Date.now() - start < limit && (!idle(700) || Date.now() - start < 1200)) await page.waitForTimeout(100);
  }
  const budget = action ? (probe ? 900 : 600) : settle;
  if (!adaptive || held) return page.waitForTimeout(budget);
  const since = Date.now();
  const deadline = since + (action ? 5000 : budget);
  do {
    const ready = await page.evaluate((selector) => {
      const visible = (el) => el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
      if (!document.body || !window.__uxQuiet || window.__uxQuiet() < 300) return false;
      if (selector && !Array.from(document.querySelectorAll(selector)).some(visible)) return false;
      if (!document.body.innerText.trim() && !document.querySelector('canvas,svg,img,input')) return false;
      return !Array.from(document.querySelectorAll('[aria-busy="true"],.el-loading-mask,.ant-spin-spinning,.t-loading__parent .t-loading')).some(visible);
    }, action ? null : cfg.readySelector).catch(() => false);
    if (ready && idle(350) && (!action || Date.now() - since >= 400)) return;
    await page.waitForTimeout(80);
  } while (Date.now() < deadline);
}

// Time inside the page under the tool's control (the clock of Playwright: Date, timers, requestAnimationFrame,
// performance.now). A page that changes with time (a step indicator moved by a timer, a carousel, a message that goes
// away after three seconds) looked different from one capture to the next, depending on how long the load took.
// With the clock stopped, time in the page moves only when the tool moves it, and it is moved only while nothing is on
// its way: no request pending. What the page does then depends on the order of events, not on the speed of the machine.
// Transitions and animations of CSS are not on this clock; the finite ones are brought to their end at every step, as
// the screenshot does, so that what follows them (removing an element when its leave transition ends) happens too.
const STEP_MS = 100;
async function virtualClock(context, at) {
  await context.clock.install({ time: at });
  await context.clock.pauseAt(at + 1000);
  // The time limit of a request is kept by the browser itself, on the real clock: a request that never returns ran
  // into it or not depending on how long the load took. The limit is put on the clock of the page instead, with the
  // same events for the page (XMLHttpRequest: "timeout" then "loadend"; AbortSignal.timeout: an aborted signal).
  // Each limit a request was sent with is noted, so the tool knows how far to move time to see what follows it.
  await context.addInitScript(() => {
    const limit = new WeakMap(); const target = new WeakMap();
    window.__uxLimits = [];
    const X = XMLHttpRequest.prototype; const open = X.open; const send = X.send;
    Object.defineProperty(X, 'timeout', { configurable: true, get() { return limit.get(this) || 0; }, set(v) { limit.set(this, Number(v) || 0); } });
    X.open = function (method, url, ...rest) { try { target.set(this, `${String(method).toUpperCase()} ${new URL(url, location.href).pathname}`); } catch (e) { /* not a URL */ } return open.call(this, method, url, ...rest); };
    X.send = function (...a) {
      const ms = limit.get(this) || 0;
      if (ms > 0) {
        const note = { key: target.get(this) || '', ms, fired: false }; window.__uxLimits.push(note);
        const id = window.setTimeout(() => { if (this.readyState === 4 || this.readyState === 0) return; note.fired = true; this.dispatchEvent(new ProgressEvent('timeout')); this.dispatchEvent(new ProgressEvent('loadend')); }, ms);
        this.addEventListener('loadend', () => window.clearTimeout(id));
      }
      return send.apply(this, a);
    };
    // a signal does not say which request it limits: fetch does, when it is given the signal (also inside AbortSignal.any)
    const notes = new WeakMap(); // signal -> the limits behind it
    if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) AbortSignal.timeout = (ms) => {
      const c = new AbortController(); const note = { key: '', ms, fired: false }; window.__uxLimits.push(note);
      window.setTimeout(() => { note.fired = true; c.abort(new DOMException('The operation timed out.', 'TimeoutError')); }, ms);
      notes.set(c.signal, [note]);
      return c.signal;
    };
    if (typeof AbortSignal !== 'undefined' && AbortSignal.any) { const any = AbortSignal.any.bind(AbortSignal); AbortSignal.any = (signals) => { const s = any(signals); const all = [...signals].flatMap((x) => notes.get(x) || []); if (all.length) notes.set(s, all); return s; }; }
    const fetch0 = window.fetch;
    if (fetch0) window.fetch = function (input, init) {
      try {
        const signal = (init && init.signal) || (typeof Request !== 'undefined' && input instanceof Request ? input.signal : null);
        const mine = signal ? notes.get(signal) : null;
        if (mine) {
          const method = String((init && init.method) || (typeof Request !== 'undefined' && input instanceof Request ? input.method : 'GET')).toUpperCase();
          const key = `${method} ${new URL(typeof input === 'string' ? input : input.url || String(input), location.href).pathname}`;
          // one signal given to several requests: a note for each of them
          for (const n of mine) { if (!n.key) n.key = key; else if (n.key !== key) window.__uxLimits.push({ key, ms: n.ms, get fired() { return n.fired; } }); }
        }
      } catch (e) { /* the request goes out as it is */ }
      return fetch0.apply(this, arguments);
    };
  });
  const vt = { now: 0, thrown: [] };
  return vt;
}
// Let the page run for `ms` of its own time. Requests it sends on the way are awaited before time moves on.
// patience: how long (real time) a pending request is waited for; 0 when a request is held on purpose.
async function advance(page, idle, vt, ms, patience = 15000, STEP_MS = 100) {
  for (let left = ms; left > 0; left -= STEP_MS) {
    const end = Date.now() + patience;
    const previous = vt.timing && patience && !idle(20) && vt.timing.phase('networkBarrier');
    // Network events arrive on the host. Polling through the page adds a protocol round trip
    // and can block the deadline when the renderer is busy.
    while (!idle(20) && Date.now() < end && !page.isClosed()) {
      await new Promise(resolve => setTimeout(resolve, 10));
    }
    if (previous) vt.timing.phase(previous);
    if (!idle(20)) patience = 0;
    if (vt.stopOnBlankBurst && await vt.stopOnBlankBurst()) {
      vt.endedOnBurst = true;
      return 0;
    }
    // An error thrown inside a timer of the page comes back from here and not as an error event of the page: it is
    // an error of the page all the same and is kept (vt.thrown). A page that is gone is not.
    await page.clock.runFor(Math.min(left, STEP_MS)).catch((e) => {
      const m = String((e && e.message) || e).split('\n')[0].replace(/^.*?clock\.runFor:\s*/, '');
      if (m && !/closed|Execution context|Protocol error|navigat/i.test(m)) vt.thrown.push(m);
    });
    vt.now += Math.min(left, STEP_MS);
    await page.waitForTimeout(15); // a frame of the browser: layout, resize and intersection observers
  }
  return patience;
}
// The counterpart of settlePage. Quiet and limits are counted in the time of the page.
async function settleVirtual(page, idle, cfg, vt, { action = false, held = false, boot = false, awaitingData = null, requireText = false } = {}) {
  const quiet = action ? 400 : 700;
  // A page that never comes to rest (a spinner for a request that is held, a clock) is taken after the same time as
  // with settlePage: the wait for the network (700 after at least 1200) and then cfg.settle. Waiting longer is not
  // more thorough: a message shown for three seconds would be gone again.
  const limit = vt.now + (action ? 5000 : 1900 + (cfg.settle || 1200));
  const hard = Date.now() + 30000;
  let calm = 0; let patience = 15000;
  while (vt.now < limit && Date.now() < hard) {
    // Use larger clock slices only after a quiet, fully mounted frame. Recheck
    // readiness after every slice; any mutation or request resets the fast path.
    const tick = boot && !action && !held && calm >= STEP_MS && idle(20)
      ? Math.min(cfg.bootClockStep === 300 ? 300 : 200, Math.ceil(quiet - calm), limit - vt.now) : STEP_MS;
    patience = await advance(page, idle, vt, tick, patience, tick);
    if (vt.endedOnBurst) return;
    const state = await page.evaluate(({ selector, busyCounts, requireText }) => {
      let moving = 0;
      for (const x of (document.getAnimations ? document.getAnimations() : [])) {
        if (x.playState !== 'running' || !x.effect || x.effect.getComputedTiming().iterations === Infinity) continue;
        try { x.finish(); moving += 1; } catch (e) { /* an animation without an end */ }
      }
      const visible = (el) => el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
      const busy = busyCounts && Array.from(document.querySelectorAll('[aria-busy="true"],.el-loading-mask,.ant-spin-spinning,.t-loading__parent .t-loading')).some(visible);
      const ready = !!document.body && !!window.__uxQuiet
        && (!selector || Array.from(document.querySelectorAll(selector)).some(visible))
        && (!!document.body.innerText.trim() || (!requireText && !!document.querySelector('canvas,svg,img,input')))
        && !busy;
      return { moving, ready, busy, quiet: window.__uxQuiet ? window.__uxQuiet() : 0 };
    }, { selector: action ? null : cfg.readySelector, busyCounts: !held, requireText }).catch(() => null);
    vt.loading?.sample(vt.now, state?.busy, idle(20));
    // An idle splash does not establish readiness. Keep the same upper limit,
    // even when a responsive layout intentionally omits the desktop API.
    calm = state && state.ready && !state.moving && idle(20) && !awaitingData?.()
      ? Math.min(state.quiet, calm + tick) : 0;
    if (calm >= quiet) return;
  }
}

// Keep unknown handlers. A label like "删除" may be wired to an edit dialog.
function probeEntry({ label, handler }) {
  if (/编辑|修改|新增|添加|新建|查看|预览|详情|展开|edit|add|create|view|detail|open|dialog|drawer|modal|show/i.test(label + ' ' + (handler || ''))) return true;
  return !/^(?:批量删除|删除|确定|确认|取消|重置|搜索|查询|关闭|保存|刷新|下载模板|导出.*|confirm|cancel|delete|reset|search|save|close|export|refresh)$/i.test(label.replace(/\s+/g, ''));
}

// Check the clock when a browser slot becomes available. A control and its
// delayed response variant share one decision, even with a single worker.
// Reserve the longest possible browser open so a group admitted near the soft
// deadline cannot carry the whole invocation past the parent's hard deadline.
function groupBudget(seconds, now = () => performance.now(), reserveMs = 0) {
  const end = now() + Math.max(0, seconds * 1000 - reserveMs);
  const started = new Set();
  return (route, group) => {
    if (!seconds) return true;
    if (!group) return now() < end;
    const key = JSON.stringify([route, group]);
    if (started.has(key)) return true;
    if (now() >= end) return false;
    started.add(key);
    return true;
  };
}

// A soft budget only needs to move earlier when letting another full browser
// run finish would cross the surrounding hard deadline. Short budgets should
// keep their full admission window.
function deadlineReserve(seconds, hardMs, runMs) {
  if (!seconds) return 0;
  return Math.max(0, seconds * 1000 + runMs - hardMs);
}

// A shared control can appear far before some of its probes. Move every
// member of a budget group together so the reserved hang window covers all
// arms, not only the first one that happened to grab a browser slot.
function groupOrder(items, keyOf) {
  const first = new Map();
  items.forEach((item, index) => {
    const key = keyOf(item);
    if (key !== undefined && key !== null && !first.has(key)) first.set(key, index);
  });
  return items.map((_, index) => index).sort((a, b) => {
    const ka = keyOf(items[a]), kb = keyOf(items[b]);
    const fa = first.has(ka) ? first.get(ka) : a, fb = first.has(kb) ? first.get(kb) : b;
    return fa - fb || a - b;
  });
}

module.exports = { queue, network, observe, settlePage, retryWatch, assetCache, probeEntry, groupBudget, deadlineReserve, groupOrder, virtualClock, advance, settleVirtual };
