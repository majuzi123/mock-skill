#!/usr/bin/env node
'use strict';

// Data-shape candidates (no LLM): take the recorded API responses and change one value at a time
// into a shape the page may not be prepared for. The content that is shown stays the same kind of
// content; what changes is its form.
//   null     the value is missing            (every field of a list's first row, lists, objects)
//   long     a very long text without spaces (text fields)
//   huge     a very large number             (number fields)
//   many     the list has many rows          (lists)
//   value    another value the code asks for (with --root and --graph: a field that a source file of the page compares
//            with literals, e.g. status === 'rejected', gets each of those values that the recording does not hold)
//   other    a value the code does not name  (the same fields: what the page shows when no comparison matches)
// Output follows the candidate file format read by explore.js (--candidates).
//
// Two savings, both measured to lose nothing on the test projects:
//   - an endpoint that every page requests (menu, routes, current user) is changed on the first page only;
//   - with --probe: a text field that the click probe marked and never saw on the page (at start or after
//     any single click) does not get the "long" change. Its "null" change is kept, because the page may
//     still read the field in a condition. Numbers, dates and booleans are never skipped.
//   - with --graph: a field that none of the page's source files mentions is not changed at all, when the page
//     sends the request itself (a request of the surrounding layout is read by files outside the page) and the
//     click probe did not see the field on the page. Source files name the fields they read (.name, 'name',
//     { name }); a field read only through a computed key, or by a library component under a built-in name,
//     is not found this way. Measured on seven projects: 58 changes skipped, none of them changed the page.
// Skipped changes are listed in <out>.skipped.json.
//
// Usage: node data-shapes.js --run <dir with <page>/seeds.json> --out <candidates.json> [--max 0]
//                            [--probe probe.json] [--graph graph.json] [--root <repo>] [--all-pages]

const fs = require('fs');
const path = require('path');

function arg(name) { const a = process.argv; const i = a.indexOf(`--${name}`); return i >= 0 ? a[i + 1] : null; }
const LONG = 'Averyveryverylongvaluewithoutanyspace0123456789'.repeat(4);
const HUGE = 987654321987654;
const isObj = (v) => v && typeof v === 'object' && !Array.isArray(v);

function shapes(key, body, max) {
  const out = [];
  const add = (shape, p, value, note) => out.push({ id: `${shape} ${key} ${p}`, source: 'shape', kind: `shape-${shape}`, why: note, endpoint: key, set: [{ path: p, value }] });
  const leaf = (p, v) => {
    add('null', p, null, 'the value is missing');
    if (typeof v === 'string' && !/^https?:|^data:|^\//.test(v)) add('long', p, LONG, 'a very long text without spaces');
    if (typeof v === 'number') add('huge', p, HUGE, 'a very large number');
  };
  const walk = (v, p, depth, inRow) => {
    if (Array.isArray(v)) {
      if (p) add('null', p, null, 'the list is missing (null instead of an empty list)');
      if (v.length && isObj(v[0])) {
        if (p) add('many', p, Array.from({ length: 60 }, (_, i) => ({ ...v[i % v.length], id: v[i % v.length].id !== undefined && typeof v[i % v.length].id === 'number' ? 100000 + i : v[i % v.length].id })), 'the list has 60 rows');
        if (depth < 6) walk(v[0], `${p ? `${p}.` : ''}0`, depth + 1, true);
      }
      return;
    }
    if (isObj(v)) {
      if (p && !/\.0$|^0$/.test(p)) add('null', p, null, 'the object is missing');
      if (depth < 6) for (const k of Object.keys(v)) walk(v[k], p ? `${p}.${k}` : k, depth + 1, inRow);
      return;
    }
    if (p && inRow) leaf(p, v);
  };
  walk(body, '', 0, false);
  // fields of list rows first, then the structure around them
  return out.slice(0, max);
}

// "value" and "other" candidates of one response. valuesOf(path) gives the literals the code compares the field with
// (in the order of the page's files), or null when a file that mentions the field could not be read.
const PER_FIELD = 4; const PER_ENDPOINT = 12;
function valueShapes(key, body, valuesOf, unreadable) {
  const out = [];
  const leaf = (p, v) => {
    if (!['string', 'number', 'boolean'].includes(typeof v)) return;
    const named = valuesOf(p);
    if (named === null) { unreadable.push(`${key} ${p}`); return; }
    const same = named.filter((x) => typeof x === typeof v);
    if (!same.length) return;
    for (const x of same.filter((y) => y !== v).slice(0, PER_FIELD)) out.push({ id: `value ${key} ${p} = ${JSON.stringify(x)}`, source: 'shape', kind: 'shape-value', why: 'another value the code compares this field with', endpoint: key, set: [{ path: p, value: x }] });
    if (typeof v === 'boolean') return;
    let other = typeof v === 'number' ? 987001 : 'value-the-code-does-not-name';
    while (same.includes(other)) other = typeof v === 'number' ? other + 1 : `${other}-`;
    out.push({ id: `other ${key} ${p}`, source: 'shape', kind: 'shape-other', why: 'a value that no comparison in the code names', endpoint: key, set: [{ path: p, value: other }] });
  };
  const walk = (v, p, depth) => {
    if (depth > 6) return;
    if (Array.isArray(v)) { if (v.length && isObj(v[0])) walk(v[0], `${p ? `${p}.` : ''}0`, depth + 1); return; }
    if (isObj(v)) { for (const k of Object.keys(v)) walk(v[k], p ? `${p}.${k}` : k, depth + 1); return; }
    if (p) leaf(p, v);
  };
  walk(body, '', 0);
  return out.slice(0, PER_ENDPOINT);
}

function main() {
  const run = path.resolve(arg('run'));
  const cap = Number(arg('max') ?? 0);
  if (!Number.isSafeInteger(cap) || cap < 0) throw new Error('--max must be a nonnegative integer');
  const max = cap === 0 ? Infinity : cap;
  const out = {}; let n = 0;
  const probe = arg('probe') && fs.existsSync(arg('probe')) ? JSON.parse(fs.readFileSync(arg('probe'), 'utf8')).pages : {};
  const graph = arg('graph') && fs.existsSync(arg('graph')) ? JSON.parse(fs.readFileSync(arg('graph'), 'utf8')).pages : {};
  const pagesDirs = fs.readdirSync(run).sort().filter((d) => fs.existsSync(path.join(run, d, 'seeds.json')) && fs.existsSync(path.join(run, d, 'report.json')));
  const seenOn = {};
  for (const d of pagesDirs) for (const key of Object.keys(JSON.parse(fs.readFileSync(path.join(run, d, 'seeds.json'), 'utf8')))) seenOn[key] = (seenOn[key] || 0) + 1;
  const shared = (key) => !process.argv.includes('--all-pages') && pagesDirs.length >= 2 && seenOn[key] === pagesDirs.length;
  const doneShared = new Set();
  const skipped = {};
  const root = arg('root') ? path.resolve(arg('root')) : null;
  const { valuesIn } = require('./compared-values');
  const unreadable = {};
  for (const page of fs.readdirSync(run).sort()) {
    const sf = path.join(run, page, 'seeds.json'); const rf = path.join(run, page, 'report.json');
    if (!fs.existsSync(sf) || !fs.existsSync(rf)) continue;
    const route = JSON.parse(fs.readFileSync(rf, 'utf8')).route;
    const seeds = JSON.parse(fs.readFileSync(sf, 'utf8'));
    out[route] = [];
    skipped[route] = [];
    const pr = probe[route];
    // fields the probe marked on this page, and those it saw (probe paths write list rows as "[]", candidates as ".0")
    const marked = new Set((pr && pr.healthy === true && pr.markedFields) || []);
    const seen = new Set(pr ? [...pr.visibleAtStart, ...pr.clicks.flatMap((c) => (c.newFields || []).map((f) => f.field))] : []);
    const pg = graph[route];
    // the page's own request, and a field no source file of the page mentions (an empty list; a missing entry means not known)
    const unread = (key, f) => !!pg && !!pg.endpoints && !!pg.endpoints[key] && !pg.endpoints[key].shell && (pg.endpoints[key].owners || []).length > 0
      && Array.isArray((pg.fieldMentions || {})[f]) && pg.fieldMentions[f].length === 0;
    const probePath = (p) => p.split('.').map((x, i) => (x === '0' ? '[]' : (i ? '.' : '') + x)).join('');
    for (const [key, s] of Object.entries(seeds)) {
      if (!(s && s.body && typeof s.body === 'object')) continue;
      const list = shapes(key, s.body, max);
      if (root && pg && pg.fieldMentions) {
        const valuesOf = (p) => {
          const files = pg.fieldMentions[`${key} ${probePath(p)}`]; const name = p.split('.').pop();
          const found = [];
          for (const file of files || []) { const m = valuesIn(root, file); if (m === null) return null; for (const x of m.get(name) || []) if (!found.includes(x.value)) found.push(x.value); }
          return found;
        };
        list.push(...valueShapes(key, s.body, valuesOf, unreadable[route] = unreadable[route] || []));
      }
      if (shared(key) && doneShared.has(key)) { skipped[route].push(...list.map((c) => ({ id: c.id, why: 'endpoint shared by every page: changed on the first page only' }))); continue;}
      for (const c of list) {
        const f = `${key} ${probePath(c.set[0].path)}`;
        if (unread(key, f) && !seen.has(f)) skipped[route].push({ id: c.id, why: 'field not mentioned in any source file of this page' });
        else if (c.kind === 'shape-long' && marked.has(f) && !seen.has(f)) skipped[route].push({ id: c.id, why: 'text field never shown on this page (marked by the click probe, not seen)' });
        else out[route].push(c);
      }
    }
    for (const key of Object.keys(seeds)) if (shared(key)) doneShared.add(key);
    n += out[route].length;
    console.log(`${route}: ${out[route].length} data-shape candidates`);
  }
  fs.writeFileSync(arg('out'), JSON.stringify(out, null, 1) + '\n');
  const ns = Object.values(skipped).reduce((a, v) => a + v.length, 0);
  const nu = Object.values(unreadable).reduce((x, v) => x + v.length, 0);
  if (nu) { for (const [r, v] of Object.entries(unreadable)) for (const f of v) skipped[r].push({ id: `value ${f}`, why: 'a source file that mentions this field could not be read: its compared values are not known' }); console.log(`${nu} fields: a source file that mentions them could not be read (no "value" candidates for them)`); }
  fs.writeFileSync(arg('out').replace(/\.json$/, '') + '.skipped.json', JSON.stringify(skipped, null, 1) + '\n');
  console.log(`total ${n} (skipped ${ns}: ${Object.values(skipped).flat().filter((x) => x.why.startsWith('endpoint')).length} repeats of shared endpoints, ${Object.values(skipped).flat().filter((x) => x.why.startsWith('text')).length} text fields never shown, ${Object.values(skipped).flat().filter((x) => x.why.startsWith('field not')).length} fields not mentioned in the page's source)`);
}

module.exports = { shapes };
if (require.main === module) main();
