#!/usr/bin/env node
'use strict';

const fs = require('fs');
const path = require('path');

function readArg(name, fallback) {
  const idx = process.argv.indexOf(`--${name}`);
  return idx >= 0 ? process.argv[idx + 1] : fallback;
}

function normalize(html) {
  const stats = { moved: 0, lists: 0, header: 0, images: 0, scripts: 0, externalHrefs: 0 };
  let out = html;

  out = out.replace(/<link\b[^>]*rel=["']?(?:shortcut\s+)?icon["']?[^>]*>\s*/gi, '');

  const scriptBefore = (out.match(/<script\b/gi) || []).length;
  out = out.replace(/<script\b[\s\S]*?<\/script>\s*/gi, '');
  out = out.replace(/<script\b[^>]*\/>\s*/gi, '');
  stats.scripts = scriptBefore;

  out = out.replace(/(href\s*=\s*)(["'])(?:https?:)?\/\/[^"']*\2/gi, (m, prefix, quote) => {
    stats.externalHrefs += 1;
    return `${prefix}${quote}#${quote}`;
  });

  out = out.replace(/<img\b[^>]*>/gi, (tag) => {
    if (/\bwidth\s*=\s*["']?\d/i.test(tag) && /\bheight\s*=\s*["']?\d/i.test(tag)) return tag;
    const dataW = /\bdata-width\s*=\s*["']?(\d+)/i.exec(tag);
    const dataH = /\bdata-height\s*=\s*["']?(\d+)/i.exec(tag);
    const styleW = /width\s*:\s*(\d+(?:\.\d+)?)px/i.exec(tag);
    const styleH = /height\s*:\s*(\d+(?:\.\d+)?)px/i.exec(tag);
    const w = Math.max(1, Math.round(Number((dataW && dataW[1]) || (styleW && styleW[1]) || 16)));
    const h = Math.max(1, Math.round(Number((dataH && dataH[1]) || (styleH && styleH[1]) || 16)));
    let fixed = tag;
    if (!/\bwidth\s*=/i.test(fixed)) fixed = fixed.replace(/<img\b/i, `<img width="${w}"`);
    if (!/\bheight\s*=/i.test(fixed)) fixed = fixed.replace(/<img\b/i, `<img height="${h}"`);
    stats.images += 1;
    return fixed;
  });

  // Wrap stray <li> runs that are not already inside a list.
  out = out.replace(/(?:<div\b[^>]*>\s*)((?:<li\b[\s\S]*?<\/li>\s*)+)<\/div>/gi,
    (m, items) => `<div><ul>${items}</ul></div>`);
  if (out !== html) {
    stats.lists = (html.match(/<li\b/gi) || []).length && (html.match(/<ul\b/gi) || []).length === 0 ? 1 : 0;
  }

  // Framework layout hoisting cannot be repaired generically; count and report it.
  stats.moved = (out.match(/\bdata-layout-hoisted\b/gi) || []).length;
  stats.header = (out.match(/\bdata-header-hoisted\b/gi) || []).length;

  return { html: out, stats };
}

function main() {
  const input = readArg('in');
  const output = readArg('out', input);
  const report = readArg('report');
  if (!input) {
    console.error('usage: normalize-snapshot.js --in <html> [--out <html>] [--report <json>]');
    process.exit(2);
  }
  const html = fs.readFileSync(input, 'utf8');
  const { html: normalized, stats } = normalize(html);
  fs.mkdirSync(path.dirname(output), { recursive: true });
  fs.writeFileSync(output, normalized, 'utf8');
  if (report) {
    fs.mkdirSync(path.dirname(report), { recursive: true });
    fs.writeFileSync(report, JSON.stringify({
      schemaVersion: 1,
      input: path.basename(input),
      stats,
    }, null, 2) + '\n', 'utf8');
  }
  const stable = stats.moved === 0 && stats.lists === 0 && stats.header === 0;
  process.stdout.write(JSON.stringify({ ok: stable, stats }) + '\n');
}

if (require.main === module) main();

module.exports = { normalize };
