#!/usr/bin/env node
'use strict';

// Variation points: every place in a page's templates whose rendering depends on data.
// This is the widest starting set ("layer 0"); the content inventory (branches, overlays, tabs,
// messages) is the part of it where a block of content is present or absent.
//   presence  v-if / v-else-if / v-else / v-show, <component :is>
//   repeat    v-for
//   text      {{ ... }}, v-text, v-html
//   state     bound attributes that switch a control's state (disabled, loading, readonly, ...)
//   look      :class, :style
//   input     v-model
//   data      every other bound attribute
//   event     v-on (listed so that the filter step can show what it removes)
// Each point records the variables it depends on ("drivers"). Loop variables and slot variables
// are traced back to the list they come from, so that `row.name` inside a table counts as
// depending on the table's data.
//
// Usage: node points.js --root <repo> --pages '<JSON route -> page file>' --out points.json

const fs = require('fs');
const path = require('path');
const { parse } = require('@vue/compiler-sfc');
const babel = require('@babel/parser');
const { closure } = require('./targets');

function arg(name) { const a = process.argv; const i = a.indexOf(`--${name}`); return i >= 0 ? a[i + 1] : null; }
const kebab = (t) => t.replace(/([a-z0-9])([A-Z])/g, '$1-$2').toLowerCase();
const GLOBALS = new Set(['undefined', 'null', 'true', 'false', 'NaN', 'Infinity', 'Math', 'JSON', 'Number', 'String', 'Object', 'Array', 'Date', 'Boolean', 'parseInt', 'parseFloat', 'isNaN', 'console', 'window', 'document', '$event', 'arguments', 'this', 'Symbol', 'RegExp', 'Intl']);
const I18N = new Set(['t', '$t', 'tc', '$tc', 'transformI18n', 'generateTitle']);
const STATE = /^(disabled|loading|readonly|checked|selected|active|closable|clearable|collapse|collapsed|expanded|visible|show[A-Z-]?.*|is[A-Z-].*|has[A-Z-].*|indeterminate|required|multiple|draggable|open|opened|plain|circle|round|type|status|effect|size)$/;
const NOT_DISPLAY = /^(key|ref|rules|model|before-.*|on-.*|http-request|action|headers|name|id|to|href|props|default-.*|validate-.*|filter-method|sort-method|remote-method|load|fetch-.*|format.*|.*-method|.*-fn|.*-change|teleported|append-to.*|z-index|destroy-on-close|close-on-.*|lock-scroll|trigger|placement|offset|gutter|span|xs|sm|md|lg|xl|width|height|min-width|label-width|align|fixed|row-key|prop|value-key|node-key)$/;

// Root variables an expression reads. Returns null when the expression cannot be parsed.
function rootsOf(code) {
  let ast;
  try { ast = babel.parseExpression(code, { plugins: ['typescript'] }); } catch (e) { return null; }
  const roots = new Set(); const calls = new Set();
  const walk = (n, bound) => {
    if (!n || typeof n.type !== 'string') return;
    switch (n.type) {
      case 'Identifier': if (!bound.has(n.name) && !GLOBALS.has(n.name)) roots.add(n.name); return;
      case 'MemberExpression': case 'OptionalMemberExpression': walk(n.object, bound); if (n.computed) walk(n.property, bound); return;
      case 'ObjectProperty': if (n.computed) walk(n.key, bound); walk(n.value, bound); return;
      case 'ArrowFunctionExpression': case 'FunctionExpression': { const b = new Set(bound); for (const p of n.params) for (const id of JSON.stringify(p).match(/"name":"([^"]+)"/g) || []) b.add(id.slice(8, -1)); walk(n.body, b); return; }
      case 'CallExpression': case 'OptionalCallExpression': if (n.callee.type === 'Identifier') calls.add(n.callee.name); break;
      default:
    }
    for (const k of Object.keys(n)) {
      if (k === 'loc' || k === 'start' || k === 'end' || k === 'extra') continue;
      const v = n[k];
      if (Array.isArray(v)) v.forEach((x) => walk(x, bound)); else if (v && typeof v === 'object') walk(v, bound);
    }
  };
  walk(ast, new Set());
  return { roots: [...roots], calls: [...calls], literal: !roots.size };
}
const patternNames = (s) => (s.match(/[A-Za-z_$][\w$]*/g) || []).filter((x) => !GLOBALS.has(x));

// fixed text inside an element (its label), for click inventories
function labelOf(node, limit = 40) {
  let out = '';
  const walk = (n) => { if (out.length > limit) return; if (n.type === 2) out += ` ${n.content.trim()}`; for (const p of n.props || []) if (p.type === 6 && ['title', 'label', 'content', 'aria-label', 'placeholder'].includes(p.name) && p.value) out += ` ${p.value.content}`; for (const c of n.children || []) walk(c); };
  walk(node);
  return out.replace(/\s+/g, ' ').trim().slice(0, limit);
}

function pointsOfFile(file, source) {
  const out = [];
  let sfc;
  try { sfc = parse(source, { filename: file }).descriptor; } catch (e) { return out; }
  if (!sfc.template || !sfc.template.ast) return out;
  // scope: local variable name -> drivers it stands for
  const resolve = (expr, scope) => {
    const r = rootsOf(expr);
    if (!r) return { drivers: ['?unparsed'], literal: false, i18n: false };
    const drivers = new Set();
    for (const x of r.roots) { if (scope.has(x)) scope.get(x).forEach((d) => drivers.add(d)); else drivers.add(x); }
    const i18n = drivers.size > 0 && [...drivers].every((d) => I18N.has(d));
    // locals: the names of the expression that are loop or slot variables of the template, not component variables
    return { drivers: [...drivers].filter((d) => !I18N.has(d)).sort(), literal: r.literal, i18n, locals: r.roots.filter((x) => scope.has(x)) };
  };
  // siblings in order: a v-else / v-else-if is told the conditions of the branches before it
  const visitChildren = (children, inner, innerCtx) => {
    let prev = null;
    for (const ch of children) {
      const before = out.length;
      visit(ch, inner, { ...innerCtx, siblingCond: prev });
      if (ch.type === 1) {
        const mine = out.slice(before).find((p) => p.kind === 'presence' && p.line === ch.loc.start.line && /v-(if|else-if)/.test(p.via || ''));
        const isElse = (ch.props || []).some((p) => p.type === 7 && (p.name === 'else' || p.name === 'else-if'));
        if (mine) prev = isElse && prev ? { expr: `${prev.expr} || ${mine.expr}`, drivers: [...new Set(prev.drivers.concat(mine.drivers))].sort(), locals: [...new Set((prev.locals || []).concat(mine.locals || []))] } : { expr: mine.expr, drivers: mine.drivers, locals: mine.locals || [] };
        else if (!isElse) prev = null;
      }
    }
  };
  const visit = (node, scope, ctx) => {
    if (node.type === 5) { // {{ }}
      const expr = node.content.content;
      out.push({ kind: 'text', line: node.loc.start.line, expr, ...resolve(expr, scope), inLoop: ctx.inLoop });
      return;
    }
    if (node.type !== 1) return;
    const tag = kebab(node.tag);
    const firstOwn = out.length;
    let inner = scope; let innerCtx = ctx;
    const dirs = (node.props || []).filter((p) => p.type === 7);
    // v-for first: its variables are visible to the other directives of the same element
    const vfor = dirs.find((d) => d.name === 'for');
    if (vfor && vfor.exp) {
      const m = /^([\s\S]*?)\s+(?:in|of)\s+([\s\S]*)$/.exec(vfor.exp.content);
      if (m) {
        const src = resolve(m[2], scope);
        out.push({ kind: 'repeat', line: node.loc.start.line, tag, expr: m[2].trim(), ...src, inLoop: ctx.inLoop });
        inner = new Map(inner); for (const v of patternNames(m[1])) inner.set(v, src.drivers.length ? src.drivers : [`?loop:${m[2].trim()}`]);
        innerCtx = { ...innerCtx, inLoop: true };
      }
    }
    // slot variables: traced to the nearest element above that is bound to a list (:data, :options, ...)
    const slot = dirs.find((d) => d.name === 'slot' && d.exp) || (node.props || []).find((p) => p.type === 6 && p.name === 'slot-scope' && p.value);
    if (slot) {
      const names = patternNames(slot.exp ? slot.exp.content : slot.value.content);
      inner = new Map(inner); for (const v of names) inner.set(v, ctx.listDrivers || [`?slot:${ctx.listTag || tag}`]);
      innerCtx = { ...innerCtx, inLoop: true };
    }
    const chainPrev = ctx.siblingCond;
    for (const d of dirs) {
      const line = node.loc.start.line;
      const exp = d.exp ? d.exp.content : '';
      if (d.name === 'if' || d.name === 'else-if' || d.name === 'show') out.push({ kind: 'presence', via: `v-${d.name}`, line, tag, expr: exp, ...resolve(exp, inner), inLoop: innerCtx.inLoop });
      else if (d.name === 'else') out.push({ kind: 'presence', via: 'v-else', line, tag, expr: chainPrev ? `!(${chainPrev.expr})` : '', locals: chainPrev ? chainPrev.locals || [] : [], drivers: chainPrev ? chainPrev.drivers : [], literal: false, i18n: false, inLoop: innerCtx.inLoop });
      else if (d.name === 'model') out.push({ kind: 'input', line, tag, expr: exp, ...resolve(exp, inner), inLoop: innerCtx.inLoop });
      else if (d.name === 'text' || d.name === 'html') out.push({ kind: 'text', via: `v-${d.name}`, line, tag, expr: exp, ...resolve(exp, inner), inLoop: innerCtx.inLoop });
      else if (d.name === 'on') {
        // handler(arg, ...): which data each argument stands for (a row passed to "edit" carries the row's fields)
        const m = /^\s*([A-Za-z_$][\w$]*)\s*\(([\s\S]*)\)\s*;?\s*$/.exec(exp);
        const args = m ? m[2].split(',').map((a) => a.trim()).map((a) => (/^[\w$]+(\??\.[\w$]+)*$/.test(a) ? { text: a.replace(/\?\./g, '.'), local: inner.has(a.split(/\??\./)[0]), drivers: resolve(a, inner).drivers } : null)) : [];
        out.push({ kind: 'event', line, tag, attr: d.arg ? d.arg.content : '', label: labelOf(node), expr: exp, handler: m ? m[1] : (/^[A-Za-z_$][\w$]*$/.test(exp.trim()) ? exp.trim() : null), args, drivers: [], literal: false, i18n: false, inLoop: innerCtx.inLoop });
      }
      else if (d.name === 'bind') {
        const attr = d.arg ? kebab(d.arg.content) : '(object)';
        const kind = tag === 'component' && attr === 'is' ? 'presence' : attr === 'class' || attr === 'style' ? 'look' : STATE.test(d.arg ? d.arg.content : '') ? 'state' : 'data';
        out.push({ kind, via: kind === 'presence' ? ':is' : undefined, line, tag, attr, expr: exp, ...resolve(exp, inner), noDisplay: NOT_DISPLAY.test(attr), inLoop: innerCtx.inLoop });
      }
    }
    // remember the list this element is bound to, for slot variables below it
    const list = dirs.find((d) => d.name === 'bind' && d.arg && /^(data|options|items|list|columns|tree-data|data-source|dataList|data-list)$/.test(d.arg.content) && d.exp);
    if (list) { const r = resolve(list.exp.content, inner); if (r.drivers.length) innerCtx = { ...innerCtx, listDrivers: r.drivers, listTag: tag }; }
    // every variable bound on this element or on an element above it: a slot below can only be given what these carry
    const bound = new Set(ctx.bindSources || []);
    for (const d of dirs) if (d.name === 'bind' && d.exp && !(d.arg && /^(class|style|key|ref)$/.test(d.arg.content))) for (const x of resolve(d.exp.content, inner).drivers) if (!x.startsWith('?')) bound.add(x);
    innerCtx = { ...innerCtx, bindSources: [...bound] };
    visitChildren(node.children || [], inner, innerCtx);
    if (slot && (ctx.bindSources || []).length) for (const p of out.slice(firstOwn)) if (!p.slotSources) p.slotSources = ctx.bindSources;
  };
  visitChildren(sfc.template.ast.children, new Map(), { inLoop: false });
  return out.map((p) => ({ file, ...p }));
}

function main() {
  const root = path.resolve(arg('root'));
  const pages = JSON.parse(arg('pages'));
  const out = {};
  for (const [route, file] of Object.entries(pages)) {
    const files = [...closure(root, file).keys()];
    const points = []; const notScanned = [];
    for (const f of files) {
      if (/\.(tsx|jsx)$/.test(f)) { notScanned.push(f); continue; }
      if (!f.endsWith('.vue')) continue;
      const src = fs.readFileSync(path.join(root, f), 'utf8').replace(/ data-(?:u|uxb)="[^"]*"/g, '');
      points.push(...pointsOfFile(f, src));
    }
    points.forEach((p, i) => { p.id = `p${i + 1}`; });
    out[route] = { file, files: files.length, vueFiles: files.filter((f) => f.endsWith('.vue')).length, notScanned, points };
  }
  fs.writeFileSync(arg('out'), JSON.stringify(out, null, 1) + '\n');
  for (const [r, v] of Object.entries(out)) { const by = {}; for (const p of v.points) by[p.kind] = (by[p.kind] || 0) + 1; console.log(`${r}: ${v.points.length} points in ${v.vueFiles} vue files ${JSON.stringify(by)}; jsx/tsx files not scanned: ${v.notScanned.length}`); }
}

module.exports = { pointsOfFile, rootsOf };
if (require.main === module) main();
