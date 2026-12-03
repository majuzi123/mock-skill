#!/usr/bin/env node
'use strict';

const fs = require('fs');
const path = require('path');
const L = require('./_lib');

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

function main() {
  const args = parseArgs(process.argv.slice(2));
  const root = path.resolve(args.root || process.cwd());
  const minWidth = Number(args['min-width'] || 800);
  const dir = path.join(root, 'preview/run/diagram-sources');
  const errors = [];
  const entries = [];
  for (const file of L.listFiles(dir, (f) => f.endsWith('.json'))) {
    const data = L.readJson(file);
    for (const image of data.images || []) {
      const src = path.join(root, image.file);
      if (!fs.existsSync(src)) { errors.push(`missing:${image.file}`); continue; }
      const width = pngWidth(src);
      if (!width) { errors.push(`not-png:${image.file}`); continue; }
      if (width < minWidth) errors.push(`too-small:${image.file}:${width}`);
      entries.push({ file: image.file, width });
    }
    if (data.pdf) {
      const pdf = path.join(root, data.pdf);
      if (!fs.existsSync(pdf)) errors.push(`missing-pdf:${data.pdf}`);
    }
  }
  console.log(JSON.stringify({ ok: errors.length === 0 && entries.length > 0, images: entries.length, errors }, null, 2));
  process.exit(errors.length || entries.length === 0 ? 1 : 0);
}

main();
