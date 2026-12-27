'use strict';

// Workers share a queue per route. Keep controls adjacent and merge results in plan order.
function create(spec, candidates, append) {
  const report = { order: [], activated: [], rejected: [] };
  const pending = new Map(), finished = new Map(), entries = new Map(), cost = new Map();
  const risks = new Set(), covered = new Set(), suspicious = new Set(), decided = new Set();
  function enqueue(index, followup) {
    const c = candidates[index], id = c.id.replace(/^function:/, '');
    const { steps, budgetGroup } = c.mutate.scenario;
    const group = budgetGroup || id;
    if (!pending.has(group)) pending.set(group, {
      risk: followup || spec.risks[id], todo: [], functions: [...new Set(steps.map(s => s.function))],
      actions: c.mutate.actions.length, followup: !!followup,
    });
    pending.get(group).todo.push(index);
  }
  candidates.forEach((_, i) => enqueue(i));
  let batch;
  function take() {
    if (!batch?.todo.length) {
      if (!pending.size) return;
      let best = -Infinity, key;
      for (const [group, g] of pending) {
        const first = g.functions[0];
        const estimated = (cost.get(first) ?? g.actions * 350) * g.todo.length;
        const score = (g.followup ? 12 : 0) + (risks.has(g.risk) ? 0 : 5)
          + (g.functions.some(f => !covered.has(f)) ? 3 : 0)
          + (g.functions.some(f => suspicious.has(f)) ? 2 : 0)
          + (['R01','R03','R09','delete'].includes(g.risk) ? 2 : 0) - Math.min(5, estimated / 5000);
        if (score > best) { best = score; key = group; }
      }
      batch = pending.get(key);
      batch.score = Number(best.toFixed(2));
      pending.delete(key);
      risks.add(batch.risk);
      batch.functions.forEach(f => covered.add(f));
    }
    const i = batch.todo.shift();
    const entry = { id: candidates[i].id.slice('function:'.length), risk: batch.risk, score: batch.score };
    entries.set(i, entry);
    report.order.push(entry);
    return i;
  }
  function complete(i, run, ms) {
    const entry = entries.get(i), scenario = candidates[i].mutate.scenario;
    entry.durationMs = ms;
    if (run.budgetSkipped) { entry.skipped = true; return; }
    const fid = scenario.steps[0].function;
    cost.set(fid, Math.round(((cost.get(fid) ?? ms) + ms) / 2));
    const t = run.trace, points = t?.checkpoints || [];
    if (run.hung || run.actionErrors?.length || t?.blocked?.length || t?.unused?.length ||
        points.length !== scenario.steps.length || points.some(p => p.edit?.validationBlocked)) return;
    const failed = points.flatMap((p, step) => p.checks.filter(c => !c.ok).map(c => ({ ...c, step })));
    const reads = (t.requests || []).filter(q => q.step === -1 && q.via === 'seed' &&
      q.key.startsWith('GET ') && q.finishedAtStep === -1 && q.status === 200);
    finished.set(entry.id, { failed, guarded: t.searchGuard, mask: points.at(-1)?.edit?.guard === 'loading-mask',
      read: reads.length === 1 ? reads[0].key : null });
    if (failed.length) suspicious.add(fid);
    for (const tr of spec.triggers) {
      const token = tr.token || tr.parent;
      if (decided.has(token) || !finished.has(tr.control) || !finished.has(tr.parent)) continue;
      decided.add(token);
      const v = finished.get(tr.parent), base = finished.get(tr.control);
      if (base.failed.length || v.guarded) continue;
      if (tr.signal === 'guard-release') {
        if (v.failed.length || !v.mask || !v.read || v.read !== base.read) continue;
      } else {
        if (!v.failed.length) continue;
        const match = tr.signal === 'stale-search'
          ? v.failed.every(c => c.step === 2 && 'visible' in c.check) &&
            v.failed.some(c => c.check.visible === false && c.actual === true)
          : v.failed.every(c => c.step === 1 && c.check.request && c.check.count === 0 && c.actual > 0);
        if (!match) continue;
      }
      // A saved candidate file can already contain the pair that the
      // original run activated. Never enqueue either id a second time.
      const localId = item => item.id.replace(/^function:/, '');
      const ids = new Set(candidates.map(localId));
      if (tr.pair.some(item => ids.has(localId(item)))) {
        report.rejected.push({ parent: tr.parent, reason: 'already scheduled' });
        continue;
      }
      if (spec.limit && candidates.length + tr.pair.length > spec.limit) {
        report.rejected.push({ parent: tr.parent, reason: 'limit' });
        continue;
      }
      const start = candidates.length;
      if (tr.signal === 'guard-release') {
        for (const item of tr.pair) item.scenario.delayedRead = v.read;
      }
      if (!append(tr.pair)) {
        report.rejected.push({ parent: tr.parent, reason: 'fixture' });
        continue;
      }
      if (tr.signal === 'guard-release') (report.releaseReads ??= {})[token] = v.read;
      report.activated.push(token);
      tr.pair.forEach((_, j) => enqueue(start+j, tr.signal));
    }
  }
  return { take, complete, report };
}
module.exports = { create };
