#!/usr/bin/env node
'use strict';

// Data-shape candidates (no LLM): take the recorded API responses and change one value at a time
// into a shape the page may not be prepared for. The content that is shown stays the same kind of
// content; what changes is its form.
//   null     the value is missing            (every field of a list's first row, lists, objects)
//   long     a very long text without spaces (text fields)
//   huge     a very large number             (number fields)
//   many     the list has many rows          (lists)
// Output follows the candidate file format read by explore.js (--candidates).
//
// Two savings, both measured to lose nothing on the test projects:
//   - an endpoint that every page requests (menu, routes, current user) is changed on the first page only;
//   - with --probe: a text field that the click probe marked and never saw on the page (at start or after
//     any single click) does not get the "long" change. Its "null" change is kept, because the page may
//     still read the field in a condition. Numbers, dates and booleans are never skipped.
// Skipped changes are listed in <out>.skipped.json.
//
// Usage: node data-shapes.js --run <dir with <page>/seeds.json> --out <candidates.json> [--max 40]
//                            [--probe probe.json] [--all-pages]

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

function main() {
  const run = path.resolve(arg('run'));
  const max = Number(arg('max')) || 40;
  const out = {}; let n = 0;
  const probe = arg('probe') && fs.existsSync(arg('probe')) ? JSON.parse(fs.readFileSync(arg('probe'), 'utf8')).pages : {};
  const pagesDirs = fs.readdirSync(run).sort().filter((d) => fs.existsSync(path.join(run, d, 'seeds.json')) && fs.existsSync(path.join(run, d, 'report.json')));
  const seenOn = {};
  for (const d of pagesDirs) for (const key of Object.keys(JSON.parse(fs.readFileSync(path.join(run, d, 'seeds.json'), 'utf8')))) seenOn[key] = (seenOn[key] || 0) + 1;
  const shared = (key) => !process.argv.includes('--all-pages') && pagesDirs.length >= 2 && seenOn[key] === pagesDirs.length;
  const doneShared = new Set();
  const skipped = {};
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
    const probePath = (p) => p.split('.').map((x, i) => (x === '0' ? '[]' : (i ? '.' : '') + x)).join('');
    for (const [key, s] of Object.entries(seeds)) {
      if (!(s && s.body && typeof s.body === 'object')) continue;
      const list = shapes(key, s.body, max);
      if (shared(key) && doneShared.has(key)) { skipped[route].push(...list.map((c) => ({ id: c.id, why: 'endpoint shared by every page: changed on the first page only' }))); continue;}
      for (const c of list) {
        const f = `${key} ${probePath(c.set[0].path)}`;
        if (c.kind === 'shape-long' && marked.has(f) && !seen.has(f)) skipped[route].push({ id: c.id, why: 'text field never shown on this page (marked by the click probe, not seen)' });
        else out[route].push(c);
      }
    }
    for (const key of Object.keys(seeds)) if (shared(key)) doneShared.add(key);
    n += out[route].length;
    console.log(`${route}: ${out[route].length} data-shape candidates`);
  }
  fs.writeFileSync(arg('out'), JSON.stringify(out, null, 1) + '\n');
  const ns = Object.values(skipped).reduce((a, v) => a + v.length, 0);
  fs.writeFileSync(arg('out').replace(/\.json$/, '') + '.skipped.json', JSON.stringify(skipped, null, 1) + '\n');
  console.log(`total ${n} (skipped ${ns}: ${Object.values(skipped).flat().filter((x) => x.why.startsWith('endpoint')).length} repeats of shared endpoints, ${Object.values(skipped).flat().filter((x) => x.why.startsWith('text')).length} text fields never shown)`);
}

module.exports = { shapes };
if (require.main === module) main();
