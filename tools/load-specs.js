#!/usr/bin/env node
'use strict';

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

function main() {
  const args = parseArgs(process.argv.slice(2));
  const root = path.resolve(args.root || process.cwd());
  const specs = L.loadSpecs(root);
  const errors = [];
  let scenes = 0;
  for (const [page, spec] of specs) {
    if (!spec.estimate?.expected || !Number.isInteger(spec.estimate.expected.main)) errors.push(`${page}:missing-estimate`);
    for (const scene of spec.scenarios || []) {
      scenes += 1;
      if (!scene.id || /[\/\\\s]/.test(scene.id)) errors.push(`${page}:bad-scene-id`);
      if (scene.tier && !['main', 'edge'].includes(scene.tier)) errors.push(`${page}:${scene.id}:bad-tier`);
    }
  }
  console.log(JSON.stringify({ ok: errors.length === 0, pages: specs.size, scenes, errors }, null, 2));
  process.exit(errors.length ? 1 : 0);
}

main();
