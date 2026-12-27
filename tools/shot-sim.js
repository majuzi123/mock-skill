#!/usr/bin/env node
'use strict';

require('./project-temp');

// Screenshot similarity between rendered page states.
//
// Each screenshot is cut into CELL x CELL pixel cells. A cell is described by its mean colour and
// the spread of its brightness. Two cells match when both values are close.
//   plain   similarity = matching cells / all cells
//   content similarity = matching cells / cells that carry content in either screenshot
// A cell "carries content" when it is not a flat single-colour area, or when it differs between
// the two screenshots. Content similarity is not diluted by the large blank areas of a page.
//
// Usage: node shot-sim.js --run <dir with <project>/<version>/<page>/report.json> [--out file.json]

const fs = require('fs');
const path = require('path');

const CELL = 8;

// Runs inside a browser page: PNG (base64) -> { w, h, cols, rows, sig: [r, g, b, spread] per cell }
async function signatureInPage([b64, cell]) {
  const im = await new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = `data:image/png;base64,${b64}`; });
  const c = document.createElement('canvas'); c.width = im.width; c.height = im.height;
  const g = c.getContext('2d', { willReadFrequently: true }); g.drawImage(im, 0, 0);
  const d = g.getImageData(0, 0, im.width, im.height).data;
  const cols = Math.ceil(im.width / cell); const rows = Math.ceil(im.height / cell);
  const sig = new Array(cols * rows * 4);
  for (let cy = 0; cy < rows; cy += 1) for (let cx = 0; cx < cols; cx += 1) {
    let r = 0; let gg = 0; let b = 0; let l = 0; let l2 = 0; let n = 0;
    for (let y = cy * cell; y < Math.min(im.height, (cy + 1) * cell); y += 1) for (let x = cx * cell; x < Math.min(im.width, (cx + 1) * cell); x += 1) {
      const i = (y * im.width + x) * 4;
      r += d[i]; gg += d[i + 1]; b += d[i + 2];
      const lum = (d[i] * 3 + d[i + 1] * 6 + d[i + 2]) / 10; l += lum; l2 += lum * lum; n += 1;
    }
    const k = (cy * cols + cx) * 4;
    sig[k] = Math.round(r / n); sig[k + 1] = Math.round(gg / n); sig[k + 2] = Math.round(b / n);
    sig[k + 3] = Math.round(Math.sqrt(Math.max(0, l2 / n - (l / n) * (l / n))));
  }
  return { w: im.width, h: im.height, cols, rows, sig };
}

const TOL = 3; // colour / spread tolerance per cell
const FLAT = 1; // spread at or below this: a flat single-colour cell

// ignore: list of pixel rectangles {x0,y0,x1,y1} that change by themselves between identical runs
function similarity(a, b, ignore = []) {
  if (!a || !b) return { plain: 0, content: 0 };
  const cols = Math.max(a.cols, b.cols); const rows = Math.max(a.rows, b.rows);
  const cellOf = (s, cx, cy) => (cx < s.cols && cy < s.rows ? (cy * s.cols + cx) * 4 : -1);
  const skip = (cx, cy) => ignore.some((r) => (cx + 1) * CELL > r.x0 && cx * CELL <= r.x1 && (cy + 1) * CELL > r.y0 && cy * CELL <= r.y1);
  let all = 0; let diff = 0; let content = 0;
  for (let cy = 0; cy < rows; cy += 1) for (let cx = 0; cx < cols; cx += 1) {
    if (ignore.length && skip(cx, cy)) continue;
    all += 1;
    const i = cellOf(a, cx, cy); const j = cellOf(b, cx, cy);
    // one screenshot is shorter or narrower: the missing part counts as different content
    if (i < 0 || j < 0) { diff += 1; content += 1; continue; }
    const d = Math.abs(a.sig[i] - b.sig[j]) > TOL || Math.abs(a.sig[i + 1] - b.sig[j + 1]) > TOL || Math.abs(a.sig[i + 2] - b.sig[j + 2]) > TOL || Math.abs(a.sig[i + 3] - b.sig[j + 3]) > TOL;
    if (d) diff += 1;
    if (d || a.sig[i + 3] > FLAT || b.sig[j + 3] > FLAT) content += 1;
  }
  return { plain: all ? 1 - diff / all : 1, content: content ? 1 - diff / content : 1 };
}

// Greedy grouping: an item joins the first group whose first member is similar enough.
function group(items, sameFn) {
  const groups = [];
  for (const it of items) {
    const g = groups.find((x) => sameFn(x[0], it));
    if (g) g.push(it); else groups.push([it]);
  }
  return groups;
}

async function main() {
  const opt = {};
  const argv = process.argv.slice(2);
  for (let i = 0; i < argv.length; i += 1) if (argv[i].startsWith('--')) { opt[argv[i].slice(2)] = argv[i + 1] && !argv[i + 1].startsWith('--') ? argv[i += 1] : true; }
  const { chromium } = require('playwright-core');
  const browser = await chromium.launch({ channel: 'chrome' });
  const helper = await browser.newPage();
  const THRESHOLDS = (opt.thresholds || '0.9,0.95,0.99').split(',').map(Number);
  const out = [];
  for (const project of fs.readdirSync(opt.run).sort()) {
    const pdir = path.join(opt.run, project);
    if (!fs.statSync(pdir).isDirectory()) continue;
    for (const version of fs.readdirSync(pdir).sort()) {
      const vdir = path.join(pdir, version);
      if (!fs.existsSync(path.join(vdir, 'report.json'))) continue;
      for (const page of fs.readdirSync(vdir).sort()) {
        const dir = path.join(vdir, page);
        const rf = path.join(dir, 'report.json');
        if (!fs.existsSync(rf) || !fs.statSync(dir).isDirectory()) continue;
        const rep = JSON.parse(fs.readFileSync(rf, 'utf8'));
        const nb = rep.noiseBox;
        const ignore = nb ? [{ x0: nb.x0 - 4, y0: nb.y0 - 4, x1: nb.x1 + 4, y1: nb.y1 + 4 }] : [];
        // baseline first, so that it leads its group
        const states = rep.states.slice().sort((x, y) => (y.id === 'baseline') - (x.id === 'baseline'));
        for (const s of states) {
          const f = path.join(dir, `${s.id}.png`);
          s.sig = fs.existsSync(f) ? await helper.evaluate(signatureInPage, [fs.readFileSync(f).toString('base64'), CELL]) : null;
        }
        const base = states[0];
        const sim = new Map();
        const simOf = (x, y) => { const k = `${x.id}|${y.id}`; if (!sim.has(k)) sim.set(k, similarity(x.sig, y.sig, ignore)); return sim.get(k); };
        const count = (sameFn) => group(states, sameFn).length - 1; // minus the group led by the baseline
        const row = { project, version, page, route: rep.route, rendered: states.length - 1, xml: count((x, y) => x.hash === y.hash), tree: count((x, y) => x.treeHash === y.treeHash) };
        for (const t of THRESHOLDS) {
          row[`xml+shot@${t}`] = count((x, y) => x.hash === y.hash && simOf(x, y).content >= t);
          row[`tree+shot@${t}`] = count((x, y) => x.treeHash === y.treeHash && simOf(x, y).content >= t);
          row[`shot@${t}`] = count((x, y) => simOf(x, y).content >= t);
          row[`plain@${t}`] = count((x, y) => simOf(x, y).plain >= t);
        }
        row.toBaseline = states.slice(1).map((s) => ({ id: s.id, from: s.from[0], differsBy: s.differsBy, sameXml: s.hash === base.hash, plain: Number(simOf(base, s).plain.toFixed(4)), content: Number(simOf(base, s).content.toFixed(4)) }));
        // pairs that share the XML code but look different, and pairs that look alike but differ in XML
        row.pairs = [];
        for (let i = 1; i < states.length; i += 1) for (let j = i + 1; j < states.length; j += 1) {
          const v = simOf(states[i], states[j]);
          row.pairs.push({ a: states[i].id, b: states[j].id, sameXml: states[i].hash === states[j].hash, sameTree: states[i].treeHash === states[j].treeHash, plain: Number(v.plain.toFixed(4)), content: Number(v.content.toFixed(4)) });
        }
        out.push(row);
        console.log(`${project} ${version} ${rep.route}: rendered=${row.rendered} xml=${row.xml} ${THRESHOLDS.map((t) => `tree+shot@${t}=${row[`tree+shot@${t}`]} shot@${t}=${row[`shot@${t}`]} plain@${t}=${row[`plain@${t}`]}`).join(' ')}`);
      }
    }
  }
  await browser.close();
  if (opt.out) fs.writeFileSync(opt.out, JSON.stringify(out, null, 1) + '\n');
}

module.exports = { CELL, signatureInPage, similarity, group };
if (require.main === module) main().catch((e) => { console.error(e); process.exit(1); });
