'use strict';

// Use the host monotonic clock, never the virtual clock that drives the UI.
// Each browser slot has one current phase. Parallel slots can overlap in wall time.
function profiler(now = () => performance.now()) {
  const start = now(), opens = [], merges = [];
  let ready;
  function begin(route, shot, type, queuedAt) {
    const at = now();
    const phases = {}, operations = {}, requests = new WeakMap();
    const api = { started: 0, finished: 0, failed: 0, elapsedMs: 0, maxMs: 0 };
    let current = 'setup', since = at, closed = false;
    function phase(next) {
      if (closed) return;
      const time = now();
      if (time > since) phases[current] = (phases[current] || 0) + time - since;
      const previous = current;
      current = next;
      since = time;
      return previous;
    }
    function action(name) {
      operations[name] = (operations[name] || 0) + 1;
      phase(name);
    }
    function observe(page, isApi) {
      page.on('request', req => {
        if (isApi(req)) {
          requests.set(req, now());
          api.started++;
        }
      });
      function done(req, failed) {
        if (closed || !requests.has(req)) return;
        const ms = now() - requests.get(req);
        requests.delete(req);
        api[failed ? 'failed' : 'finished']++;
        api.elapsedMs += ms;
        api.maxMs = Math.max(api.maxMs, ms);
      }
      page.on('requestfinished', req => done(req, false));
      page.on('requestfailed', req => done(req, true));
    }
    function finish(hung) {
      phase('end');
      closed = true;
      opens.push({ route, shot, type, hung, queueMs: at - queuedAt, startMs: at - start,
        elapsedMs: since - at, phases, operations, api });
    }
    return { phase, action, observe, finish };
  }
  function report() {
    const phases = {};
    for (const row of opens) {
      for (const [name, ms] of Object.entries(row.phases)) phases[name] = (phases[name] || 0) + ms;
    }
    return { wallMs: now() - start, startupMs: ready, slotMs: opens.reduce((v, x) => v + x.elapsedMs, 0),
      phases, opens, merges };
  }
  return { begin, report, ready() { ready = now() - start; },
    merge(route, at) { merges.push({ route, elapsedMs: now() - at }); } };
}
module.exports = { profiler };
