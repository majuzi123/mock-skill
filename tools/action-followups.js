'use strict';

// Group by observed action and endpoint. Repeated attempts in one step share
// the injected response, but a lookup during a previous step must stay intact.
function remember(events, key, recorded, step) {
  if (!events.some(e => e.key === key && e.step === step))
    events.push({key, recorded, step});
}

function writes(key) {
  return /^(POST|PUT|PATCH|DELETE) /.test(key);
}

// Retain the original setup requests. Give the last action a chance even
// when the first two calls only load the form. If an endpoint repeats, the
// last action is the target and earlier steps use their normal responses.
function choose(events, last) {
  const distinct = events.filter((e,i) => events.findIndex(x=>x.key===e.key)===i);
  const terminal = events.filter(e => e.step === last);
  const primary = terminal.find(e => writes(e.key)) || terminal[0];
  if (!primary) return distinct.slice(0,2);
  const setup = distinct.slice(0,2).filter(e => e.key !== primary.key);
  const secondary = terminal.find(e => e.key !== primary.key && writes(e.key));
  if (secondary) return [primary,secondary,...setup.filter(e=>e.key!==secondary.key).slice(0,1)];
  return [primary,...setup];
}

// Keep the existing page limit. Prioritize failures at the final action, and
// give different actions a turn before probing multiple variants of a path.
function select(items, limit) {
  const seen = new Set();
  const rank = items.map((item, index) => {
    const m = item.mutate, {key, step} = m.followup;
    // An empty result, a delayed response and a failure exercise different
    // UI branches. Only deprioritize the same fault at the same action.
    const signature = JSON.stringify([m.actions, step, key, m.identity, m.kind]);
    const repeat = seen.has(signature);
    seen.add(signature);
    const terminal = step === m.actions.length;
    const score = (terminal ? 2 : 0) + (writes(key) ? 2 : 0) - (repeat ? 5 : 0);
    return {index,score};
  });
  const picked = new Set(rank.sort((a,b) => b.score-a.score || a.index-b.index)
    .slice(0,limit).map(x => x.index));
  return items.filter((_,i) => picked.has(i));
}

module.exports = {remember,choose,select};
