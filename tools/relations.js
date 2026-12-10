#!/usr/bin/env node
'use strict';

// Relation checks between page states whose cause is known (no LLM).
//
// For every recorded endpoint the renderer builds the same situations: the request never returns
// (pending), fails (http500), is refused (http403), or returns an empty list (empty). The cause of
// each state is therefore known, and so is a relation that should hold: situations with different
// causes should not look the same to the user. A violated relation is a suspected issue.
//   no-reaction                 a failed request leaves the page identical to the normal page
//   failure-looks-like-loading  a failed request looks identical to a request still in progress
//   failure-looks-like-empty    a failed request looks identical to "there is no data"
//   loading-looks-like-empty    a request in progress looks identical to "there is no data"
//   forbidden-looks-like-error  "no permission" looks identical to a server error
// "Identical" is the renderer's state identity: same structure, same text, same pixels.
//
// Usage: node relations.js --run <dir> [--out file.json]
//   <dir> is searched for report.json files that carry a "states" list (one per rendered page).

const fs = require('fs');
const path = require('path');

const LEVEL = { 'no-reaction': 'medium', 'failure-looks-like-loading': 'high', 'failure-looks-like-empty': 'high', 'loading-looks-like-empty': 'medium', 'forbidden-looks-like-error': 'low' };

// Reports written before the "key"/"mutation" fields existed: recover them from the candidate id.
function situationOf(c) {
  if (c.hasActions) return null;
  if (c.key && c.mutation && c.source === 'checklist') return { key: c.key, sit: c.mutation === 'body' ? 'empty' : c.mutation };
  const m = /^(pending|http500|http403|empty) (\S+ \S+)/.exec(c.id);
  return m && (c.source === 'checklist' || !c.source) ? { key: m[2], sit: m[1] } : null;
}

function check(rep) {
  const stateOf = new Map();
  for (const s of rep.states) for (const f of s.from) stateOf.set(f, s.id);
  const byKey = new Map();
  for (const c of rep.candidates || []) {
    const s = situationOf(c);
    if (!s) continue;
    if (!byKey.has(s.key)) byKey.set(s.key, []);
    byKey.get(s.key).push({ sit: s.sit, id: c.id, state: stateOf.get(c.id) });
  }
  const findings = [];
  for (const [key, list] of byKey) {
    const of = (sit) => list.filter((x) => x.sit === sit && x.state);
    const pending = of('pending')[0]; const empties = of('empty');
    const failures = [...of('http500'), ...of('http403')];
    // the endpoint feeds something visible when at least one situation changes the page
    const visible = list.some((x) => x.state && x.state !== 'baseline');
    const add = (relation, items, state, note) => findings.push({ relation, level: relation === 'no-reaction' && !visible ? 'low' : LEVEL[relation], endpoint: key, situations: items.map((x) => x.sit), candidates: items.map((x) => x.id), state, endpointVisible: visible, note });
    const explained = new Set();
    const silent = failures.filter((x) => x.state === 'baseline');
    if (silent.length) { add('no-reaction', silent, 'baseline', visible ? 'The page is the same as when the request succeeds.' : 'No situation of this endpoint changes the page: its data is not shown on first load, and its failure is not announced.'); silent.forEach((x) => explained.add(x.id)); }
    const rest = failures.filter((x) => x.state !== 'baseline');
    if (pending && pending.state !== 'baseline') {
      const hit = rest.filter((x) => x.state === pending.state);
      if (hit.length) { add('failure-looks-like-loading', hit, pending.state, 'After the request has failed the page still looks as if it were loading.'); hit.forEach((x) => explained.add(x.id)); }
    }
    for (const e of empties) {
      if (e.state === 'baseline') continue;
      const hit = rest.filter((x) => x.state === e.state);
      if (hit.length) { add('failure-looks-like-empty', hit, e.state, `Same page as the empty list (${e.id}).`); hit.forEach((x) => explained.add(x.id)); }
      if (pending && pending.state === e.state) add('loading-looks-like-empty', [pending], e.state, `Same page as the empty list (${e.id}).`);
    }
    const e500 = of('http500')[0]; const e403 = of('http403')[0];
    if (e500 && e403 && e500.state === e403.state && !explained.has(e500.id) && !explained.has(e403.id)) add('forbidden-looks-like-error', [e403], e403.state, 'Same page as the server error.');
  }
  return findings;
}

function reports(dir, out = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) reports(p, out);
    else if (e.name === 'report.json') { try { const r = JSON.parse(fs.readFileSync(p, 'utf8')); if (Array.isArray(r.states) && r.route) out.push({ file: p, rep: r }); } catch (err) { /* not a page report */ } }
  }
  return out;
}

function main() {
  const opt = {};
  const argv = process.argv.slice(2);
  for (let i = 0; i < argv.length; i += 1) if (argv[i].startsWith('--')) { opt[argv[i].slice(2)] = argv[i + 1] && !argv[i + 1].startsWith('--') ? argv[i += 1] : true; }
  if (!opt.run) { console.error('usage: node relations.js --run <dir> [--out file.json]'); process.exit(2); }
  const pages = [];
  for (const { file, rep } of reports(path.resolve(opt.run)).sort((a, b) => a.file.localeCompare(b.file))) {
    const findings = check(rep).map((f) => ({ ...f, screenshot: path.join(path.dirname(file), `${f.state}.png`) }));
    pages.push({ report: file, route: rep.route, stable: rep.stable, findings });
    console.log(`${path.relative(path.resolve(opt.run), path.dirname(file))} ${rep.route}: ${findings.length} finding(s)`);
    for (const f of findings) console.log(`  [${f.level}] ${f.relation}: ${f.endpoint} (${f.situations.join(', ')}) -> ${f.state}`);
  }
  const count = {};
  for (const p of pages) for (const f of p.findings) count[`${f.level} ${f.relation}`] = (count[`${f.level} ${f.relation}`] || 0) + 1;
  console.log(`total: ${JSON.stringify(count)}`);
  if (opt.out) fs.writeFileSync(opt.out, JSON.stringify({ pages, count }, null, 1) + '\n');
}

module.exports = { check };
if (require.main === module) main();
