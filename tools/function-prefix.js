'use strict';

// Share one action path only when the entire remaining branch is a read-only
// visibility assertion. Each group belongs to one route and one recording.
function groups(candidates, risks) {
  const paths = new Map();
  candidates.forEach((c, index) => {
    const id = c.id.slice('function:'.length);
    if (c.source !== 'function' || c.expect || !['R06', 'R08'].includes(risks[id])) return;
    const { actions, scenario } = c.mutate;
    if (!scenario?.fixture?.inferred || scenario.budgetGroup !== id) return;
    const { budgetGroup, steps, ...setup } = scenario;
    const last = steps.at(-1);
    if (steps.length < 2 || !['visible', 'hidden', 'refresh'].includes(last.outcome) ||
        last.respond.length || !last.checks.length || !last.checks.every(check =>
          Object.keys(check).length === 2 && check.selector && typeof check.visible === 'boolean')) return;
    if (actions.at(-2)?.begin !== steps.length - 1 || actions.at(-1)?.checkpoint !== steps.length - 1) return;
    // Keep all prior requests, checks, inputs, and response effects in the key.
    const key = JSON.stringify([setup, actions, steps.slice(0, -1)]);
    if (!paths.has(key)) paths.set(key, []);
    paths.get(key).push(index);
  });
  const byIndex = new Map();
  for (const indices of paths.values()) {
    if (indices.length < 2) continue;
    const leader = indices[0];
    const { scenario, actions } = candidates[leader].mutate;
    const combined = structuredClone(scenario);
    const checks = combined.steps.at(-1).checks = [];
    const branches = new Map();
    for (const i of indices) {
      const last = candidates[i].mutate.scenario.steps.at(-1);
      branches.set(i, { last, start: checks.length });
      checks.push(...last.checks);
    }
    const group = { leader, indices, branches, actions, scenario: combined };
    for (const i of indices) byIndex.set(i, group);
  }
  return byIndex;
}

function split(group, run) {
  const t = run.trace;
  if (run.hung || run.errors?.length || run.actionErrors?.length || run.skippedActions?.length ||
      !t || t.blocked.length || t.unused.length || t.checkpoints.length !== group.scenario.steps.length ||
      t.checkpoints.some(p => p.edit?.validationBlocked || p.checks.some(c => !c.ok)) ||
      t.checkpoints.at(-1).checks.length !== group.scenario.steps.at(-1).checks.length) return null;
  const results = new Map();
  for (const [i, { last, start }] of group.branches) {
    // Python later appends UX assertions per scenario. Don't share mutable evidence.
    const trace = structuredClone(t);
    const point = trace.checkpoints.at(-1);
    point.function = last.function;
    point.outcome = last.outcome;
    point.checks = point.checks.slice(start, start + last.checks.length);
    results.set(i, { ...run, trace });
  }
  return results;
}

// The short scenario stops at a failed submission; the longer one continues
// with a retry. No page or mutable mock is ever shared between two continuations.
function retryGroups(candidates, risks) {
  const pairs = new Map(), short = new Map();
  for (const [index, c] of candidates.entries()) {
    const id = c.id.slice('function:'.length);
    const s = c.mutate.scenario;
    // A failure probe normally belongs to the success control's budget group.
    // Preserve that grouping in the planner. Timed runs never enter this path.
    if (c.source !== 'function' || c.expect || !s?.fixture?.inferred || !s.budgetGroup) continue;
    const kind = risks[id];
    if (!['create', 'delete'].includes(kind) || s.writeProbe !== kind + '-failure' ||
        s.steps.length !== 2 || s.steps[0].outcome !== 'open' || s.steps[1].outcome !== 'failure' ||
        c.mutate.actions.at(-1)?.checkpoint !== 1) continue;
    short.set(s.steps[0].function, index);
  }
  for (const [leader, c] of candidates.entries()) {
    const id = c.id.slice('function:'.length);
    const { actions, scenario: s } = c.mutate;
    if (c.source !== 'function' || c.expect || risks[id] !== 'R07' || s?.budgetGroup !== id ||
        !['create-retry', 'delete-retry'].includes(s.writeRetry)) continue;
    const prefix = short.get(s.steps[0].function);
    if (prefix === undefined || pairs.has(prefix)) continue;
    const first = candidates[prefix].mutate;
    const { budgetGroup, writeRetry, steps, ...setup } = s;
    const { budgetGroup: group, writeProbe, steps: prior, ...initial } = first.scenario;
    if (writeRetry !== writeProbe.replace('-failure', '-retry') ||
        JSON.stringify(setup) !== JSON.stringify(initial) ||
        JSON.stringify(steps.slice(0, 2)) !== JSON.stringify(prior) ||
        actions[first.actions.length]?.begin !== 2 ||
        JSON.stringify(actions.slice(0, first.actions.length)) !== JSON.stringify(first.actions)) continue;
    const pair = {leader, prefix, indices: [prefix, leader]};
    pairs.set(leader, pair);
    pairs.set(prefix, pair);
  }
  return pairs;
}

function snapshot(trace, errors = []) {
  // The framework may rethrow the injected failure verbatim. Keep that evidence.
  // An unexpected script exception still requires an independent run.
  if (errors.length && (!errors.every(e => /^(AxiosError|Error): (Request failed with status code 500|服务器内部错误)$/.test(e)) ||
      !trace.requests.some(e => e.step === 1 && e.via === 'mock' && e.status === 500 && e.finishedAtStep === 1))) return null;
  if (trace.blocked.length || trace.unused.some(x => x.step === undefined || x.step < 2) ||
      trace.checkpoints.length !== 2 || !trace.checkpoints[1].ux?.settled ||
      trace.checkpoints.some(p => p.edit?.validationBlocked || p.checks.some(c => !c.ok))) return null;
  // Future responses are deliberately unused at this point.
  return structuredClone({ ...trace, unused: [] });
}

module.exports = { groups, split, retryGroups, snapshot };
