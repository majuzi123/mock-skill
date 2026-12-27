#!/usr/bin/env node
'use strict';

require('./project-temp');

const fs = require('fs');
const path = require('path');
const L = require('./_lib');

function loadPlaywright() {
  for (const name of ['playwright', 'playwright-core']) {
    try { return require(name); } catch (err) { /* next */ }
  }
  return null;
}

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i += 1) {
    const item = argv[i];
    if (item.startsWith('--')) {
      const next = argv[i + 1];
      if (next && !next.startsWith('--')) { out[item.slice(2)] = next; i += 1; }
      else out[item.slice(2)] = true;
    }
  }
  return out;
}

function pngWidth(file) {
  const buf = fs.readFileSync(file);
  if (buf.length < 24 || buf.toString('ascii', 1, 4) !== 'PNG') return null;
  return buf.readUInt32BE(16);
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const root = path.resolve(args.root || process.cwd());
  const flowsDir = path.join(root, 'preview/tmp/flows');
  const definitions = L.listFiles(flowsDir, (f) => f.endsWith('.js'));
  if (!definitions.length) {
    console.error(`no flow definitions under ${flowsDir}`);
    process.exit(4);
  }
  const pw = loadPlaywright();
  if (!pw) {
    console.error('playwright not installed; run npm ci in preview/tmp');
    process.exit(3);
  }
  const browser = await pw.chromium.launch({ headless: true });
  const sources = [];
  const errors = [];
  try {
    for (const file of definitions) {
      const flow = require(file);
      const steps = [];
      for (const step of flow.steps || []) {
        const images = [];
        for (const shot of step.shots || []) {
          const full = path.join(root, 'preview/pages', shot);
          if (!fs.existsSync(full)) { errors.push(`missing:${shot}`); continue; }
          images.push({ file: `preview/pages/${shot}`, width: pngWidth(full) });
        }
        steps.push({ label: step.label, images });
      }
      const html = `<!doctype html><meta charset="utf-8"><style>
        body{font-family:"Source Han Sans SC",sans-serif;margin:24px;color:#111}
        h1{font-size:24px} .desc{color:#555;margin-bottom:20px}
        .step{display:inline-flex;flex-direction:column;vertical-align:top;width:320px;margin:0 16px 24px 0}
        .label{font-weight:600;margin-bottom:8px} img{width:100%;border:1px solid #ddd}
      </style><h1>${escapeHtml(flow.title || '流程')}</h1>
      <div class="desc">${escapeHtml(flow.desc || '')}</div>
      <div>${steps.map((s) => `<div class="step"><div class="label">${escapeHtml(s.label)}</div>
        ${s.images.map((img) => `<img src="data:image/png;base64,${fs.readFileSync(path.join(root, img.file)).toString('base64')}">`).join('')}</div>`).join('')}</div>`;
      const page = await browser.newPage();
      await page.setContent(html, { waitUntil: 'load' });
      const out = path.join(root, 'preview/flows', `${flow.title || path.basename(file, '.js')}.pdf`);
      fs.mkdirSync(path.dirname(out), { recursive: true });
      await page.pdf({ path: out, format: 'A4', printBackground: true });
      await page.close();
      sources.push({ pdf: path.relative(root, out).split(path.sep).join('/'),
        images: steps.flatMap((s) => s.images) });
    }
  } finally {
    await browser.close();
  }
  L.writeJson(path.join(root, 'preview/run/diagram-sources/flow.json'), { images: sources.flatMap((s) => s.images) });
  console.log(JSON.stringify({ ok: errors.length === 0, flows: sources.length, errors }, null, 2));
  process.exit(errors.length ? 1 : 0);
}

main().catch((err) => { console.error(String(err.message || err)); process.exit(1); });
