#!/usr/bin/env node
'use strict';

// Click candidates: the third group of the fixed checklist. For every labelled @click of a page's
// templates, one candidate that changes no data and performs that single click. The candidates use
// the ordinary candidate format, so explore.js renders them like any other (screenshot, frozen page,
// units shown, program checks).
//
// Usage: node click-candidates.js --root <repo> --graph <graph.json> --out <candidates.json> [--max 25]

const fs = require('fs');
const path = require('path');
const { pointsOfFile } = require('./points');

function arg(name) { const a = process.argv; const i = a.indexOf(`--${name}`); return i >= 0 ? a[i + 1] : null; }

function main() {
  const root = path.resolve(arg('root'));
  const graph = JSON.parse(fs.readFileSync(arg('graph'), 'utf8'));
  const max = Number(arg('max')) || 25;
  const out = {}; let n = 0;
  for (const [route, pg] of Object.entries(graph.pages)) {
    const list = []; const seen = new Set();
    for (const f of pg.components.filter((x) => x.endsWith('.vue'))) {
      let src; try { src = fs.readFileSync(path.join(root, f), 'utf8').replace(/ data-(?:u|uxb)="[^"]*"/g, ''); } catch (e) { continue; }
      for (const p of pointsOfFile(f, src)) {
        if (p.kind !== 'event' || p.attr !== 'click' || !p.label) continue;
        const k = `${p.label}|${p.handler || p.expr}`; if (seen.has(k)) continue; seen.add(k);
        const label = p.label.replace(/"/g, '\\"');
        list.push({ id: `click "${p.label}" ${f}:${p.line}`, source: 'click', kind: 'click', why: `single click on the control labelled "${p.label}" (${f}:${p.line}, handler ${p.handler || p.expr})`, actions: [{ click: `:is(button, a, [role=button], li, .link-type, span, i):text-is("${label}")` }] });
      }
    }
    out[route] = list.slice(0, max); n += out[route].length;
  }
  fs.writeFileSync(arg('out'), JSON.stringify(out, null, 1) + '\n');
  console.log(`${n} click candidates on ${Object.keys(out).length} pages`);
}

main();
