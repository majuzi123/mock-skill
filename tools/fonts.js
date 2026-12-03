#!/usr/bin/env node
'use strict';

const fs = require('fs');
const path = require('path');

const DEFAULT_FALLBACK = 'Source Han Sans SC';
const SAMPLE_TEXT = '开通 Pay Score 123 订单';

function stack(projectFamily) {
  return projectFamily ? `"${projectFamily}", "${DEFAULT_FALLBACK}", sans-serif` : `"${DEFAULT_FALLBACK}", sans-serif`;
}

function probeHtml(projectFamily) {
  return `<!doctype html><meta charset="utf-8"><style>
  html,body{margin:0;padding:0;background:#fff;color:#111}
  .probe{font-family:${stack(projectFamily)};font-size:24px;padding:16px}
  </style><div class="probe">${SAMPLE_TEXT}</div>`;
}

function main() {
  const args = Object.fromEntries(process.argv.slice(2).reduce((acc, item, idx, arr) => {
    if (item.startsWith('--')) acc.push([item.slice(2), arr[idx + 1]]);
    return acc;
  }, []));
  if (args.write) {
    fs.mkdirSync(path.dirname(args.write), { recursive: true });
    fs.writeFileSync(args.write, probeHtml(args.family), 'utf8');
  }
  process.stdout.write(JSON.stringify({
    fallback: DEFAULT_FALLBACK,
    sample: SAMPLE_TEXT,
    stack: stack(args.family),
  }) + '\n');
}

main();
