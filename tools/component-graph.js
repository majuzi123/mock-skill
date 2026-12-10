#!/usr/bin/env node
'use strict';

// Component graph of a project's pages: which components a page is made of, which variation points
// each component has, and what decides each point.
//   component  a source file the page uses (page, dialog, form, ...); shared components appear once
//   decision   the variation points of one component that read the same data fields (the same
//              condition written on ten columns is one decision with ten members)
//   contains   component -> component it uses
//   decidedBy  decision -> field of a recorded API response, when the names can be matched;
//              otherwise the decision is left as "not linked" (not known, not ruled out)
//   owner      recorded endpoint -> component whose code names the endpoint; an endpoint that no
//              file of the page names belongs to the application shell (menu, login, layout)
// Labels are evidence for ordering and grouping. Nothing is removed on the strength of a label.
//
// Usage: node component-graph.js --root <repo> --pages '<JSON route -> file>' --run <dir with <page>/seeds.json + report.json>
//                                [--inventory inventory.json] --out graph.json

const fs = require('fs');
const path = require('path');
const { closure } = require('./targets');
const { pointsOfFile } = require('./points');

function arg(name) { const a = process.argv; const i = a.indexOf(`--${name}`); return i >= 0 ? a[i + 1] : null; }
const KW = new Set(['true', 'false', 'null', 'undefined', 'typeof', 'in', 'of', 'new', 'index']);
// data fields an expression reads, e.g. "row.status === 1 && !row.dept?.name" -> ["row.dept.name", "row.status"]
function fieldPaths(expr) {
  const bare = String(expr || '').replace(/'[^']*'|"[^"]*"|`[^`]*`/g, '');
  return [...new Set((bare.match(/[A-Za-z_$][\w$]*(?:\??\.[A-Za-z_$][\w$]*)*/g) || []).map((x) => x.replace(/\?\./g, '.')).filter((x) => !KW.has(x)))].sort();
}
function leaves(body) {
  const out = [];
  const walk = (v, p, depth) => {
    if (depth > 7) return;
    if (Array.isArray(v)) { if (v.length) walk(v[0], `${p}[]`, depth + 1); return; }
    if (v && typeof v === 'object') { for (const k of Object.keys(v)) { out.push({ path: p ? `${p}.${k}` : k, name: k }); walk(v[k], p ? `${p}.${k}` : k, depth + 1); } }
  };
  walk(body, '', 0);
  return out;
}
const stemOf = (f) => { const b = path.basename(f).replace(/\.\w+$/, ''); return b === 'index' ? path.basename(path.dirname(f)) : b; };

function main() {
  const root = path.resolve(arg('root'));
  const pages = JSON.parse(arg('pages'));
  const run = arg('run') ? path.resolve(arg('run')) : null;
  const inv = arg('inventory') ? JSON.parse(fs.readFileSync(arg('inventory'), 'utf8')).units : [];
  const read = (f) => { try { return fs.readFileSync(path.join(root, f), 'utf8').replace(/ data-(?:u|uxb)="[^"]*"/g, ''); } catch (e) { return ''; } };
  const seedsOf = {};
  if (run) for (const d of fs.readdirSync(run)) { const rf = path.join(run, d, 'report.json'); const sf = path.join(run, d, 'seeds.json'); if (fs.existsSync(rf) && fs.existsSync(sf)) seedsOf[JSON.parse(fs.readFileSync(rf, 'utf8')).route] = JSON.parse(fs.readFileSync(sf, 'utf8')); }

  const components = {}; const pageOut = {};
  for (const [route, file] of Object.entries(pages)) {
    const files = [...closure(root, file).keys()];
    const src = Object.fromEntries(files.map((f) => [f, read(f)]));
    // contains: f imports g
    const contains = [];
    for (const f of files) for (const g of files) {
      if (f === g) continue;
      const stem = stemOf(g).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      if (new RegExp(`from\\s+['"][^'"]*\\b${stem}(?:/index)?(?:\\.\\w+)?['"]|import\\(\\s*['"][^'"]*\\b${stem}(?:/index)?(?:\\.\\w+)?['"]`).test(src[f])) contains.push([f, g]);
    }
    // recorded response fields and the endpoint's owner
    const seeds = seedsOf[route] || {};
    const fields = []; const endpoints = {};
    for (const [key, s] of Object.entries(seeds)) {
      const p = key.split(' ')[1] || ''; const tail = p.split('?')[0].split('/').filter(Boolean).slice(-1)[0] || '';
      const owners = tail ? files.filter((f) => new RegExp(`['"\`][^'"\`\\n]*/${tail.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}['"\`]`).test(src[f])) : [];
      endpoints[key] = { owners, shell: owners.length === 0 };
      if (s && s.body && typeof s.body === 'object') for (const l of leaves(s.body)) fields.push({ endpoint: key, ...l });
    }
    const byName = new Map();
    for (const f of fields) { if (!byName.has(f.name)) byName.set(f.name, []); byName.get(f.name).push(f); }
    for (const f of files) {
      if (!components[f]) {
        const c = { file: f, kind: f.endsWith('.vue') ? 'vue' : /\.(tsx|jsx)$/.test(f) ? 'jsx (templates not scanned)' : 'script', pages: [], uses: [], decisions: [], units: inv.filter((u) => u.file === f).map((u) => u.id), constants: 0, events: 0 };
        if (f.endsWith('.vue')) {
          const groups = new Map();
          for (const p of pointsOfFile(f, src[f])) {
            if (p.kind === 'event') { c.events += 1; continue; }
            if (p.literal && p.via !== 'v-else') { c.constants += 1; continue; }
            const fp = fieldPaths(p.expr);
            const k = `${p.kind}|${fp.join(',')}`;
            if (!groups.has(k)) groups.set(k, { id: '', kind: p.kind, fields: fp, drivers: p.drivers, slotSources: p.slotSources, inLoop: !!p.inLoop, members: [] });
            groups.get(k).members.push({ line: p.line, via: p.via || p.attr || '', expr: p.expr.replace(/\s+/g, ' ').slice(0, 80) });
          }
          c.decisions = [...groups.values()];
          c.decisions.forEach((d, i) => { d.id = `${f}#d${i + 1}`; });
        }
        components[f] = c;
      }
      const c = components[f];
      c.pages.push(route);
      for (const [a, b] of contains) if (a === f && !c.uses.includes(b)) c.uses.push(b);
      // decidedBy for this page's recorded responses: the last name of a field path is a key of a response
      for (const d of c.decisions) {
        const hits = [];
        for (const fp of d.fields) { const seg = fp.split('.'); if (seg.length < 2 && !d.inLoop) continue; const name = seg[seg.length - 1]; for (const h of byName.get(name) || []) hits.push(`${h.endpoint} ${h.path}`); }
        if (hits.length) { d.decidedBy = d.decidedBy || {}; d.decidedBy[route] = [...new Set(hits)].slice(0, 6); }
      }
    }
    // which files mention each response field at all (templates, scripts, jsx): used to choose fields worth varying
    const mention = {};
    for (const [name, list] of byName) {
      const esc = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const re = new RegExp(`(?:\\.|\\?\\.)${esc}\\b|['"\`]${esc}['"\`]|\\b${esc}\\s*[:,}]`);
      const used = files.filter((f) => re.test(src[f]));
      for (const l of list) mention[`${l.endpoint} ${l.path}`] = used;
    }
    pageOut[route] = { file, components: files, endpoints, fieldMentions: mention };
  }
  const list = Object.values(components);
  const dec = list.flatMap((c) => c.decisions);
  const summary = {
    pages: Object.keys(pages).length, components: list.length, vue: list.filter((c) => c.kind === 'vue').length, jsxNotScanned: list.filter((c) => c.kind.startsWith('jsx')).length,
    sharedComponents: list.filter((c) => c.pages.length > 1 && c.kind === 'vue').length,
    points: dec.reduce((n, d) => n + d.members.length, 0), decisions: dec.length, constants: list.reduce((n, c) => n + c.constants, 0), events: list.reduce((n, c) => n + c.events, 0),
    decisionsByKind: dec.reduce((m, d) => { m[d.kind] = (m[d.kind] || 0) + 1; return m; }, {}),
    linkedToResponse: dec.filter((d) => d.decidedBy).length,
  };
  fs.writeFileSync(arg('out'), JSON.stringify({ summary, pages: pageOut, components }, null, 1) + '\n');
  console.log(JSON.stringify(summary));
}

main();
