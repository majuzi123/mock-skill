#!/usr/bin/env node
'use strict';

const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');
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
  const scope = L.loadScope(root);
  const specs = L.loadSpecs(root);
  const only = args.page ? String(args.page) : null;
  const viewportName = args.viewport || 'pc';
  const viewport = scope.viewports?.[viewportName] || scope.viewports?.pc || { width: 1440, height: 900, dpr: 1 };
  const vp = `${viewport.width}x${viewport.height}@${viewport.dpr || 1}`;
  const mount = scope.ownership?.mount || '#app';

  const jobs = [];
  for (const page of (scope.pages || [])) {
    if (only && page !== only) continue;
    const spec = specs.get(page);
    for (const scene of spec?.scenarios || []) {
      if (!L.isMainScene(scene) && !scope.diagrams?.edge) continue;
      jobs.push({ page, scene, png: L.scenePng(scope, page, scene), html: L.sceneHtml(scope, page, scene) });
    }
  }
  jobs.sort((a, b) => a.png.localeCompare(b.png));

  const report = [];
  for (const job of jobs) {
    const snapshot = path.join(root, 'preview/snapshots', job.html);
    const out = path.join(root, 'preview/pages', job.png);
    if (!fs.existsSync(snapshot)) {
      report.push({ page: job.page, scene: job.scene.id, ok: false, reason: 'snapshot-missing' });
      continue;
    }
    const proc = spawnSync(process.execPath, [path.join(__dirname, 'shot.js'),
      '--snapshot', snapshot, '--out', out, '--viewport', vp, '--mount', mount], { encoding: 'utf8' });
    let parsed = null;
    try { parsed = JSON.parse((proc.stdout || '').trim().split('\n').pop()); } catch (err) { parsed = { ok: false, reason: 'invalid-shot-output' }; }
    report.push({ page: job.page, scene: job.scene.id, png: job.png, ...parsed });
  }

  const ok = report.length > 0 && report.every((item) => item.ok);
  L.writeJson(path.join(root, 'preview/run/render-report.json'), { ok, viewport: vp, results: report });
  for (const item of report) if (!item.ok) console.error(`FAIL ${item.page}:${item.scene}: ${item.reason}`);
  console.log(`render ok=${ok} scenes=${report.length}`);
  process.exit(ok ? 0 : 1);
}

main();
