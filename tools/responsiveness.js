'use strict';

// A slow network alone is insufficient. Only end an already mounted replay
// when two consecutive evaluation requests cannot reach the renderer.
function monitor(page, stalled, { start = 15000, timeout = 5000 } = {}) {
  let active = true, timer;
  function probe(attempt = 1) {
    if (!active || page.isClosed()) return;
    let expired = false;
    timer = setTimeout(() => {
      expired = true;
      if (!active || page.isClosed()) return;
      if (attempt === 1) probe(2);
      else stalled();
    }, timeout);
    function answered() {
      // Rejected evaluations (for instance, navigation) are still responses.
      if (!active || expired) return;
      clearTimeout(timer);
      timer = setTimeout(probe, timeout);
    }
    page.evaluate(() => 1).then(answered, answered);
  }
  timer = setTimeout(probe, start);
  return () => { active = false; clearTimeout(timer); };
}
module.exports = { monitor };
