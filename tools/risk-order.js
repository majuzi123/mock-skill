'use strict';

// Priority predicts the impact of a *possible* failure. It does not classify a finding.
// Do not read application names, route names, previous findings or response values.
function predict(c) {
  const m = c.mutate;
  const label = String(c.id).split(/\s+\S+\.(?:vue|jsx?|tsx?):\d+/)[0].replace(/\s+/g, '');
  const actions = m.actions || [];
  if (actions.length) {
    if (/保存|提交|删除|确定|确认|发布|撤回|授权|付款|save|submit|delete|confirm|publish|approve|checkout/i.test(label))
      return [100, 'commit'];
    if (actions.length > 1 || c.kind === 'click-then') return [80, 'interaction'];
    if (/新增|添加|新建|编辑|修改|创建|create|add|new|edit/i.test(label)) return [75, 'form'];
    return [50, 'control'];
  }
  if (['identity', 'url', 'error-all'].includes(c.kind)) return [90, 'access'];
  if (['error', 'timeout', 'empty', 'forbidden', 'loading'].includes(c.kind))
    return [{ error: 89, timeout: 85, empty: 82, forbidden: 78, loading: 76 }[c.kind], 'availability'];
  if (c.kind === 'shape-null' && c.container) return [86, 'missing-structure'];
  if (c.kind === 'shape-null') return [58, 'missing-field'];
  if (['shape-huge', 'shape-long', 'shape-many', 'viewport'].includes(c.kind)) return [30, 'layout'];
  return [65, 'other'];
}

// Diversify within a priority band. Keep the original array for merging and shot IDs.
function rank(candidates) {
  const seen = new Map();
  return candidates.map((c, index) => {
    const [score, reason] = predict(c);
    const key = JSON.stringify([c.mutate.key, reason]);
    const repetition = seen.get(key) || 0;
    seen.set(key, repetition + 1);
    return { index, reason, score, repetition };
  }).sort((a, b) => Math.floor(b.score / 20) - Math.floor(a.score / 20)
    || a.repetition - b.repetition || b.score - a.score || a.index - b.index);
}

module.exports = { predict, rank };

// Same field, different literal choices. Do not prune a path based on the
// behaviour of a different field. Only defer the tail of its explicit examples.
function variants(candidates) {
  const groups = new Map();
  for (const [i,c] of candidates.entries()) {
    if (c.kind !== 'shape-value' || !c.valuePath || c.mutate.actions?.length || c.expect || c.target) continue;
    const key = JSON.stringify([c.mutate.key, c.valuePath]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(i);
  }
  const deferred = new Map();
  for (const ids of groups.values()) {
    if (ids.length < 3) continue;
    const controls = [ids[0], ids.at(-1)];
    for (const i of ids.slice(1,-1)) deferred.set(i, controls);
  }
  return deferred;
}

function unchanged(run, base) {
  return run && !run.hung && run.sameAsBase?.same && run.checks &&
    !run.errors?.length && !run.actionErrors?.length && !run.skippedActions?.length &&
    JSON.stringify(run.checks.ux || []) === JSON.stringify(base.checks.ux || []) && run.requestActivity?.count === 1 &&
    JSON.stringify(run.fp.toastsEver || []) === JSON.stringify(base.fp.toastsEver || []) &&
    run.finalUrl === base.finalUrl;
}

module.exports.variants = variants;
module.exports.unchanged = unchanged;

// A successful click may exercise only client-side validation. For generated
// response variants, first check whether that HTTP method was used at all.
function writeVariants(candidates) {
  const controls = new Map(), delayed = new Map();
  for (const [i,c] of candidates.entries()) {
    const m = c.mutate;
    if (c.source !== 'click' || c.kind !== 'click' || !m.actions?.length || c.target || c.expect ||
        m.kind !== 'none' || m.key || m.scenario) continue;
    const k = JSON.stringify(m.actions);
    if (!m.respond?.length) {
      controls.set(k,i);
      continue;
    }
    if (m.respond.length !== 1 || !controls.has(k)) continue;
    const method = /^(POST|PUT|PATCH|DELETE) /.exec(m.respond[0].endpoint)?.[1];
    if (method) delayed.set(i, { control: controls.get(k), method });
  }
  return delayed;
}
function unused(run, method) {
  return !!run?.fp && !run.hung && !run.actionErrors?.length && !run.skippedActions?.length &&
    !run.errors?.length && run.unrecordedMethods instanceof Set && !run.unrecordedMethods.has(method);
}
module.exports.writeVariants = writeVariants;
module.exports.unused = unused;
