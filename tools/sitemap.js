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

function escapeHtml(text) {
  return String(text).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
}

function pngWidth(file) {
  const buf = fs.readFileSync(file);
  if (buf.length < 24 || buf.toString('ascii', 1, 4) !== 'PNG') return null;
  return buf.readUInt32BE(16);
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const root = path.resolve(args.root || process.cwd());
  const sitemapFile = path.join(root, 'preview/tmp/_sitemap.js');
  const nav = L.readJson(path.join(root, 'preview/run/02-inventory/navgraph.json'));
  const scope = L.loadScope(root);

  let nodes = [];
  if (fs.existsSync(sitemapFile)) {
    const mod = require(sitemapFile);
    nodes = mod.nodes || [];
  }
  if (!nodes.length) {
    nodes = (scope.pages || []).map((id) => ({ id, title: id, titleFrom: 'page-id' }));
  }
  const errors = [];
  const nodeIds = new Set(nodes.map((n) => n.id));
  for (const edge of nav.edges || []) {
    if (!nodeIds.has(edge.from)) errors.push(`unknown-from:${edge.from}`);
    if (!nodeIds.has(edge.to)) errors.push(`unknown-to:${edge.to}`);
  }
  nodes = nodes.map((node) => {
    const shots = L.listFiles(path.join(root, 'preview/pages'), (f) => path.basename(f).startsWith(`${scope.pageKeys[node.id]}--`) && f.endsWith('.png'))
      .map((f) => path.relative(path.join(root, 'preview/pages'), f).split(path.sep).join('/'))
      .sort();
    return { ...node, screenshots: shots };
  });
  for (const node of nodes) {
    if (!node.title) errors.push(`missing-title:${node.id}`);
    if (!node.titleFrom) errors.push(`missing-titleFrom:${node.id}`);
    if (node.id !== nodes[0]?.id && !node.returnNote) errors.push(`missing-returnNote:${node.id}`);
  }

  const pw = loadPlaywright();
  if (!pw) {
    console.error('playwright not installed; run npm ci in preview/tmp');
    process.exit(3);
  }
  const browser = await pw.chromium.launch({ headless: true });
  const images = [];
  try {
    const cards = nodes.map((node) => {
      const shot = node.screenshots[0];
      if (shot) images.push({ file: `preview/pages/${shot}`, width: pngWidth(path.join(root, 'preview/pages', shot)) });
      return `<div class="card"><h3>${escapeHtml(node.title)}</h3>
        <div class="id">${escapeHtml(node.id)}</div>
        ${shot ? `<img src="data:image/png;base64,${fs.readFileSync(path.join(root, 'preview/pages', shot)).toString('base64')}">` : '<div class="missing">no screenshot</div>'}
        <div class="note">${escapeHtml(node.returnNote || '')}</div></div>`;
    }).join('');
    const edges = (nav.edges || []).map((e) => `<li>${escapeHtml(e.from)} → ${escapeHtml(e.to)}${e.query ? ` ?${escapeHtml(e.query)}` : ''}</li>`).join('');
    const html = `<!doctype html><meta charset="utf-8"><style>
      body{font-family:"Source Han Sans SC",sans-serif;margin:24px;color:#111}
      .card{display:inline-block;vertical-align:top;width:260px;margin:0 14px 18px 0;border:1px solid #ddd;padding:10px}
      .card img{width:100%} .id{color:#666;font-size:11px;word-break:break-all}
      .missing{height:80px;background:#fafafa;color:#999;text-align:center;line-height:80px}
      .note{font-size:12px;color:#555;margin-top:6px}
    </style><h1>页面关系总图</h1><div>${cards}</div><h2>跳转边</h2><ul>${edges}</ul>`;
    const page = await browser.newPage();
    await page.setContent(html, { waitUntil: 'load' });
    const out = path.join(root, 'preview/flows/总图-页面关系网.pdf');
    fs.mkdirSync(path.dirname(out), { recursive: true });
    await page.pdf({ path: out, format: 'A4', printBackground: true });
    await page.close();
  } finally {
    await browser.close();
  }

  L.writeJson(path.join(root, 'preview/run/sitemap-nodes.json'), { nodes });
  L.writeJson(path.join(root, 'preview/run/diagram-sources/sitemap.json'), { images });
  console.log(JSON.stringify({ ok: errors.length === 0, nodes: nodes.length, edges: (nav.edges || []).length, errors }, null, 2));
  process.exit(errors.length ? 1 : 0);
}

main().catch((err) => { console.error(String(err.message || err)); process.exit(1); });
