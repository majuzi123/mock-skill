'use strict';

// Observe the mutated endpoint only. Never record payloads, query strings or headers.
// Use host time because a page clock can pause, accelerate, or reset on navigation.
function counter(now = () => performance.now()) {
  let count = 0, first, last;
  return {
    tick() {
      last = now();
      if (++count === 1) first = last;
    },
    // Only bypass the network idle barrier while a sustained burst continues. A quarter
    // second is enough to separate a retry loop from a short startup fan-out while still
    // letting the repeated-error probe stop the loop before it reaches its own cap.
    // Still advance the page clock and inspect the final rendered state.
    busy(baselineCount) {
      return baselineCount > 0 && count >= Math.max(32, 8 * baselineCount)
        && last - first >= 250 && now() - last < 150;
    },
    read() {
      return { count, spanMs: count ? Math.round(last - first) : 0 };
    },
  };
}

function blankProbe(page, active) {
  const blank = () => page.evaluate(() => !!document.body && !document.body.innerText.trim() &&
    !window.__uxMsgs?.length && !document.querySelector('button,input,canvas,[role=button]')).catch(() => false);
  return async () => {
    if (!active() || !await blank()) return false;
    // Check delayed recovery as well. A wall-clock wait alone leaves the page
    // clock frozen and can preserve a transient loading bar in the screenshot.
    if (!await page.clock.fastForward(1000).then(() => true, () => false)) return false;
    await page.waitForTimeout(500);
    return active() && await blank();
  };
}

function finding(c, state, normal) {
  const r = c.requestActivity;
  if (!r || c.hasActions || !c.key || c.mutation !== 'body' || r.count < 5 || r.spanMs < 250 ||
      r.baselineCount == null || r.count < 3 * Math.max(1, r.baselineCount) ||
      !normal?.checks?.textLen || state?.checks?.textLen !== 0 || state.messages?.length || state.toasts?.length ||
      !state.problems?.some(p => p.check === 'blank')) return;
  return {
    relation: 'blank-repeated-requests', level: 'high', endpoint: c.key,
    situations: [c.kind], candidates: [c.id], endpointVisible: true, state: state.id,
    note: '响应内容变化后页面空白且没有提示。观察到同一接口在 ' + r.spanMs +
      ' ms 内请求 ' + r.count + ' 次，正常加载时为 ' + r.baselineCount + ' 次。'
  };
}
module.exports = { counter, finding, blankProbe };

// Consecutive observations on the page clock, taken during existing settle polls.
// A retry or unrelated network activity restarts the observation.
function loadingTracker() {
  let completed = false, start, end;
  return {
    complete() { completed = true; start = end = undefined; },
    sample(ms, busy, idle) {
      if (!completed || !busy || !idle) { start = end = undefined; return; }
      start ??= ms;
      end = ms;
    },
    duration() { return start === undefined ? 0 : end - start; },
  };
}
module.exports.loadingTracker = loadingTracker;

// The page can keep rendering identical errors faster than timers remove
// them. Sample only during a sustained request burst, never on a quiet page.
// Keep the actual error text out of the performance record.
function repeatedProbe(page, active, read, detect, vt, now = () => performance.now()) {
  let before, first, deadline, atBurst;
  return async () => {
    if (vt.probedRepeatedError || !active()) return false;
    if (first === undefined) {
      before = await detect();
      if (!before) return false;
      // Advance only once. A slow renderer may still be processing the clock
      // jump when the first real-time sampling window ends.
      if (!await page.clock.fastForward(1000).then(() => true, () => false)) {
        vt.probedRepeatedError = true;
        return false;
      }
      vt.now += 1000;
      atBurst = read();
      first = atBurst.count;
      deadline = now() + 5000;
      await page.waitForTimeout(500);
    }
    // Use subsequent normal settle polls, never a second wait. A changed
    // message or expired window cancels this early exit for the whole trial.
    if (now() > deadline || (await detect()) !== before || now() > deadline) {
      vt.probedRepeatedError = true;
      return false;
    }
    if (!active() || read().count - first < 8) return false;
    vt.probedRepeatedError = true;
    vt.repeatedBurstSnapshot = atBurst;
    return true;
  };
}
module.exports.repeatedProbe = repeatedProbe;
