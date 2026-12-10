#!/usr/bin/env node
'use strict';

// 区域切片：把静态分析“没有解决”的每个点，连同它周围的一小段源码，整理成一个个独立的小问题，交给 LLM。
// LLM 只看这些切片，不看整个仓库。每个切片是下面三种之一：
//   branch   一个没推出触发条件的分支（或者取决于每一行数据的分支）：给出条件、原因、模板片段、脚本里相关的片段
//   endpoint 一个接口的调用位置：给出调用前后的代码，问它成功/失败/业务码是怎么处理的
//   action   一个可操作的元素（点击、输入、切换）：给出它的处理函数，问操作之后页面会出现什么
//   node graph-to-regions.js --graph state-graph.json --root <仓库> --pages '{"/route":"src/views/x.vue"}' --out regions.json

const fs = require('fs');
const path = require('path');

function arg(name) { const a = process.argv; const i = a.indexOf(`--${name}`); return i >= 0 ? a[i + 1] : null; }
const EXTS = ['', '.ts', '.tsx', '.js', '.jsx', '.vue', '/index.ts', '/index.tsx', '/index.js', '/index.vue'];

function readLines(root, file) { try { return fs.readFileSync(path.join(root, file), 'utf8').split('\n'); } catch (e) { return null; } }
function window(lines, center, before, after) {
  const a = Math.max(1, center - before); const b = Math.min(lines.length, center + after);
  return lines.slice(a - 1, b).map((l, i) => `${a + i}: ${l}`).join('\n');
}
// 页面文件用相对路径 import 的本项目文件（一层）：组合函数、同目录的组件
function relatedFiles(root, file) {
  const lines = readLines(root, file) || [];
  const out = [file];
  for (const l of lines) {
    const m = /from\s+['"](\.{1,2}\/[^'"]+)['"]/.exec(l);
    if (!m) continue;
    const base = path.join(path.dirname(file), m[1]);
    const hit = EXTS.map((e) => base + e).find((f) => fs.existsSync(path.join(root, f)) && fs.statSync(path.join(root, f)).isFile());
    if (hit && !out.includes(hit)) out.push(hit);
  }
  return out.slice(0, 6);
}
function scriptSnippets(root, files, names, limit) {
  const out = [];
  let used = 0;
  for (const f of files) {
    const lines = readLines(root, f); if (!lines) continue;
    const isVue = f.endsWith('.vue');
    let inScript = !isVue;
    const hits = [];
    lines.forEach((l, i) => {
      if (isVue && /<script/.test(l)) inScript = true;
      if (isVue && /<\/script>/.test(l)) inScript = false;
      if (inScript && names.some((n) => new RegExp(`(^|[^\\w$.])${n.replace(/\$/g, '\\$')}(\\.value)?\\s*(=[^=]|\\(|:|\\+\\+|--|\\.push|\\.splice)`).test(l))) hits.push(i + 1);
    });
    let last = -100;
    for (const h of hits) {
      if (h - last < 8) continue; last = h;
      const text = window(lines, h, 3, 10);
      used += text.split('\n').length;
      if (used > limit) return out;
      out.push({ file: f, code: text });
    }
  }
  return out;
}

function main() {
  const graph = JSON.parse(fs.readFileSync(arg('graph'), 'utf8'));
  const root = arg('root');
  const pages = JSON.parse(arg('pages'));
  const out = {};
  for (const [route, file] of Object.entries(pages)) {
    const gp = graph.pages.find((p) => p.file === file);
    const regions = [];
    out[route] = { file, regions };
    if (!gp) continue;
    const related = relatedFiles(root, file);
    for (const st of gp.states) {
      if (st.source === 'static') continue;
      const f = st.component || file;
      const lines = readLines(root, f); if (!lines) continue;
      const names = [...new Set((st.expr.match(/[A-Za-z_$][\w$]*/g) || []).filter((n) => !['true', 'false', 'null', 'undefined', 'length', 'value', 'row', 'scope', 'item', 'else'].includes(n)))].slice(0, 5);
      regions.push({
        id: `branch:${st.id}`, kind: 'branch', line: st.line, file: f, condition: st.expr,
        staticVerdict: st.source === 'per-item' ? 'depends on the data of each row' : (st.unresolved || []).map((u) => u.reason).join(',') || 'unresolved',
        template: window(lines, st.line, 6, 8),
        script: scriptSnippets(root, f === file ? related : [f], names, 70),
      });
    }
    for (const e of gp.endpoints) {
      const [f, ln] = String(e.where).split(':');
      const lines = readLines(root, f); if (!lines) continue;
      regions.push({ id: `endpoint:${e.index}`, kind: 'endpoint', request: e.resolved ? `${e.method} ${e.path}` : `unresolved: ${e.call}`, file: f, code: window(lines, Number(ln), 6, 18) });
    }
    const lines = readLines(root, file) || [];
    let n = 0;
    lines.forEach((l, i) => {
      const m = /@(click|change|submit|tab-click|confirm|select|command)(?:\.[\w.]+)?="([^"]+)"/.exec(l);
      if (!m || n >= 14) return;
      const handler = (m[2].match(/[A-Za-z_$][\w$]*/) || [])[0];
      n += 1;
      regions.push({ id: `action:${i + 1}`, kind: 'action', event: m[1], file, template: window(lines, i + 1, 2, 2), handler: m[2], script: handler ? scriptSnippets(root, related, [handler], 40).slice(0, 1) : [] });
    });
  }
  fs.writeFileSync(arg('out'), JSON.stringify(out, null, 2) + '\n');
  console.log(Object.entries(out).map(([r, v]) => `${r}: ${v.regions.length} regions`).join('  '));
}

if (require.main === module) main();

module.exports = { readLines, window, scriptSnippets };
