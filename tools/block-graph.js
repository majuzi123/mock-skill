#!/usr/bin/env node
'use strict';

// Block dependency graph: which content block depends on which interaction.
//
// Nodes   content blocks of the page (from the content inventory) and the labelled buttons of its templates.
// Edges   contains  a button or block is written inside a block (read from the template nesting: certain)
//         trigger   clicking a button makes a block appear. Read from the code as a prediction (the button's
//                   handler assigns the variable of the block's condition, or contains the message call), then
//                   confirmed or left unconfirmed by running the click on the real page.
//
// An edge carries the conditions under which the code reaches the place that shows the block (the guards read by
// script-ast.js), translated into what has to be arranged before or after the click:
//   confirm   a confirmation box must be answered (OK / Cancel)            -> one more click
//   request   a request the handler sends must succeed / fail              -> a mocked answer ("respond") or a changed recorded one
//   select    a table row must be ticked / must not be ticked              -> one click before
//   form      the form must pass / fail its validation                     -> nothing is arranged; it depends on how the dialog was opened
//   open      anything else (component state, a value of the response)     -> not arranged here; the text is handed to the LLM step
// certain  no condition          planned  every condition is arranged          open  at least one condition is left open
// An edge whose condition contradicts what this button passes (`if (!id)` on a button that passes the row id) is dropped.
// One click path is run per different arrangement ("variant") of a button, and only for buttons that have an edge to
// a block not shown yet (or whose handler could not be read to the end).
//
// The graph drives the clicks level by level. Level 1 clicks the buttons that are on the page when it opens.
// Every later level clicks the buttons that sit inside a block which the previous level brought on screen, so a
// button is never clicked before the block that contains it is visible, and a path is as long as the nesting
// requires (up to --depth). After each level the rendered result is read back:
//   - a block that appeared after the click      -> trigger edge confirmed (and added, if the code did not predict it)
//   - a predicted block that did not appear       -> edge kept as "unconfirmed": the click worked, a condition is
//                                                    missing (form values, a selected row, a response); this is
//                                                    what the LLM step is asked to supply, with the path so far
//   - the button could not be clicked             -> the path is wrong at this point; nothing is concluded
//
// Usage: node block-graph.js --root <repo> --pages '{"/route":"src/views/x.vue"}' --inventory inv.json
//                            --baseline <endpoints/report.json> --state blocks.json --out <candidates.json>
//                            [--report <report.json of the level rendered last>] [--max 0] [--depth 4]
//                            [--flow flow.json (API functions)] [--run <recording dir>] [--click-all]
// Writes the candidates of the next level (an empty object per page when there is nothing left to click).

const fs = require('fs');
const path = require('path');
const { pointsOfFile } = require('./points');
const { closure } = require('./targets');
const babel = require('@babel/parser');
const { parse: parseSfc } = require('@vue/compiler-sfc');
const { createProject, pathOf, plain, segmentsOf } = require('./script-ast');
const projects = new Map();
const projectOf = (root) => { if (!projects.has(root)) projects.set(root, createProject(root)); return projects.get(root); };

function arg(name) { const a = process.argv; const i = a.indexOf(`--${name}`); return i >= 0 ? a[i + 1] : null; }
const esc = (x) => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
// a disabled control with the same label (a toolbar "Delete" that needs a selection) must not hide the enabled one (the "Delete" of a row)
const selectorOf = (label) => `:is(button, a, [role=button], li, .link-type, span, i):not([disabled]):not(.is-disabled):not([aria-disabled="true"]):not([disabled] *):not(.is-disabled *):text-is("${label.replace(/"/g, '\\"')}")`;
// the two buttons of a confirmation box that the component library draws itself (they are not in any template)
const CONFIRM = [
  { key: 'confirm:ok', label: '(confirm box: OK)', selector: '.el-message-box__btns .el-button--primary, .ant-modal-confirm-btns .ant-btn-primary' },
  { key: 'confirm:cancel', label: '(confirm box: Cancel)', selector: '.el-message-box__btns .el-button:not(.el-button--primary), .ant-modal-confirm-btns .ant-btn:not(.ant-btn-primary)' },
];

const SELECT = { key: 'select-row', label: '(tick the first row)', action: { click: '.el-table__body .el-table-column--selection .el-checkbox, .ant-table-tbody .ant-table-selection-column .ant-checkbox-wrapper, .el-table__body .el-checkbox' } };

// ---- static part -------------------------------------------------------------------------------------------

// Variable paths a template expression reads: `dialog.visible && !row.locked` -> dialog.visible, row.locked.
// Names bound inside the expression (arrow parameters) are left out. null when the text is not an expression.
// `places` (optional): filled with path -> the offsets, inside `code`, of the names of that path (`a.b` -> a, b)
function readPaths(code, places) {
  let ast; try { ast = babel.parseExpression(code, { plugins: ['typescript'] }); } catch (e) { return null; }
  const out = [];
  const keep = (name, node) => { if (places && !places.has(name)) places.set(name, segmentsOf(node).filter((x) => x.name !== 'value').map((x) => x.start)); };
  const walk = (n, bound) => {
    if (!n || typeof n.type !== 'string') return;
    if (n.type === 'Identifier') { if (!bound.has(n.name)) { out.push(n.name); keep(n.name, n); } return; }
    if (n.type === 'MemberExpression' || n.type === 'OptionalMemberExpression') {
      const t = pathOf(n);
      if (t && !t.viaThis) { if (!bound.has(t.root)) { out.push(plain([t.root, ...t.rest].join('.'))); keep(plain([t.root, ...t.rest].join('.')), n); } } else walk(n.object, bound);
      for (let m = n; m && (m.type === 'MemberExpression' || m.type === 'OptionalMemberExpression'); m = m.object) if (m.computed) walk(m.property, bound);
      return;
    }
    if (n.type === 'ArrowFunctionExpression' || n.type === 'FunctionExpression') { const b = new Set(bound); (JSON.stringify(n.params).match(/"name":"([^"]+)"/g) || []).forEach((x) => b.add(x.slice(8, -1))); walk(n.body, b); return; }
    if (n.type === 'ObjectProperty') { if (n.computed) walk(n.key, bound); walk(n.value, bound); return; }
    for (const k of Object.keys(n)) { if (k === 'loc' || k === 'start' || k === 'end' || k === 'extra') continue; const v = n[k]; if (Array.isArray(v)) v.forEach((x) => walk(x, bound)); else if (v && typeof v === 'object') walk(v, bound); }
  };
  walk(ast, new Set());
  return out;
}


// ---- conditions of an edge ---------------------------------------------------------------------------------

const VALIDATE = /^(validate|validateFields|validateField|validateForm)$/;
const isConfirm = (c) => !!c && /^\$?confirm$/.test(c.last || '') && c.root !== 'window';
const isAlert = (c) => !!c && /^\$?alert$/.test(c.last || '') && c.root !== 'window';
const isValidate = (c) => !!c && VALIDATE.test(c.last || '');
const literal = (text) => { const t = String(text == null ? '' : text).trim(); if (/^(true|false|null|-?\d+(\.\d+)?)$/.test(t)) return { value: JSON.parse(t) }; if (t === 'undefined') return { value: undefined }; const m = /^(['"`])([^'"`$]*)\1$/.exec(t); return m ? { value: m[2] } : null; };

// What the analysis needs to know about the project besides the code of the page: the API functions (from flow.json)
// and the recorded responses (to copy the response envelope, and to know which requests are in the recording).
function contextOf(project, flow, seeds) {
  const api = (flow && flow.api) || {}; const byName = new Map();
  for (const [f, fns] of Object.entries(api)) for (const [name, ep] of Object.entries(fns)) { if (!byName.has(name)) byName.set(name, []); byName.get(name).push(ep); }
  const endpointOf = (file, call) => {
    if (!call || !call.import) return null;
    const r = project.resolveImport(file, call.import.source);
    const names = [...new Set([call.import.imported, call.last].filter((x) => x && x !== 'default' && x !== '*'))];
    if (r && r.file && api[r.file]) for (const n of names) if (api[r.file][n]) return api[r.file][n];
    for (const n of names) { const l = byName.get(n); if (l && new Set(l).size === 1) return l[0]; } // re-exported through an index file
    return null;
  };
  // the envelope the project's responses share: a recorded body with its payload emptied
  const bodies = Object.values(seeds || {}).map((x) => x && x.body).filter((b) => b && typeof b === 'object' && !Array.isArray(b));
  const shapes = new Map(); for (const b of bodies) { const k = Object.keys(b).sort().join(','); shapes.set(k, [...(shapes.get(k) || []), b]); }
  const common = [...shapes.values()].sort((a, b) => b.length - a.length)[0];
  const envelope = common ? Object.fromEntries(Object.entries(common[0]).map(([k, v]) => [k, v && typeof v === 'object' ? null : v])) : {};
  // the key of the envelope that carries the payload: the one that holds an object in most recorded bodies
  const payloadKey = common ? (Object.keys(common[0]).map((k) => [k, common.filter((b) => b[k] && typeof b[k] === 'object').length]).sort((a, b) => b[1] - a[1])[0] || [null, 0]) : [null, 0];
  const payload = payloadKey[1] ? payloadKey[0] : null;
  const withPayload = (fields) => { // an answer whose payload has the given fields: [[path, value], ...]
    const data = {};
    for (const [pth, value] of fields) { const keys = pth.split('.').filter(Boolean); let o = data; keys.forEach((k, i) => { if (i === keys.length - 1) o[k] = value; else { o[k] = o[k] && typeof o[k] === 'object' ? o[k] : {}; o = o[k]; } }); }
    return payload ? { ...envelope, [payload]: data } : data;
  };
  // the response field a variable of a file is filled from (the traced links of flow.json)
  const linkOf = (file, name) => ((flow && flow.links && flow.links[file]) || []).find((l) => l.target === name && !l.derived) || null;
  const recordedKey = (endpoint) => {
    const [m, url] = endpoint.split(' '); const re = new RegExp(`${url.split(/\{[^}]*\}/).map(esc).join('[^/]+')}/?$`);
    return Object.keys(seeds || {}).find((k) => k.split(' ')[0] === m && re.test((k.split(' ')[1] || '').split('?')[0])) || null;
  };
  return { endpointOf, envelope, payload, withPayload, linkOf, recordedKey, sourcesOf: project.sourcesOf, constantOf: project.constantOf };
}

// The ways one guard can be met: a list of alternatives, each a list of needs. [] of alternatives = it cannot be met
// by this button; [[]] = nothing to arrange.
function optionsOf(g, ctx, selection) {
  const open = [[{ type: 'open', text: `${g.kind === 'test' ? (g.negated ? 'not ' : '') : `${g.kind}: `}${g.text}`, file: g.file, line: g.line }]];
  const callNeed = (c, ok) => {
    if (isConfirm(c)) return { type: 'confirm', ok };
    if (isAlert(c)) return ok ? { type: 'confirm', ok: true } : null;
    if (isValidate(c)) return { type: 'form', valid: ok };
    const ep = ctx.endpointOf(g.file, c);
    return ep ? { type: 'request', endpoint: ep, ok } : null;
  };
  if (g.kind === 'resolves') { const n = callNeed(g.call, true); return n ? [[n]] : [[]]; } // a call that is none of these is assumed to return
  if (g.kind === 'rejects') {
    // any awaited call of the try block may be the one that fails; the ones before it have succeeded
    const alts = [];
    g.calls.forEach((c, i) => { const n = callNeed(c, false); if (n) alts.push([...g.calls.slice(0, i).map((x) => callNeed(x, true)).filter(Boolean), n]); });
    return alts.length ? alts.slice(0, 3) : open;
  }
  if (g.kind === 'callback') {
    // { onOk() {...} } of a confirmation box; any other callback is assumed to run
    if (g.prop && isConfirm(g.call)) return /^on(Ok|Confirm)$/i.test(g.prop) ? [[{ type: 'confirm', ok: true }]] : /^on(Cancel|Close)$/i.test(g.prop) ? [[{ type: 'confirm', ok: false }]] : open;
    return [[]];
  }
  if (g.kind === 'condition') return [g.needs || [{ type: 'open', text: g.text, file: g.file, line: g.line }]];
  if (g.kind !== 'test') return open;
  // every value the condition reads: 'given' (already as wanted), 'violated' (fixed the other way), a need, or 'open'
  const states = g.reads.map((r) => {
    const want = r.polarity === 0 ? null : (r.polarity > 0) !== !!g.negated;
    if (r.origin === 'param') {
      if (r.arg === '(unknown)') return 'open';
      if (r.path) { // a field of the row the button belongs to
        const lit = r.equals !== undefined ? literal(r.equals) : null;
        if (lit && !g.negated && r.arg && /^[\w$.]+$/.test(r.arg)) return { type: 'rowField', field: r.path.split('.').pop(), value: lit.value };
        return 'open';
      }
      if (want === null) return 'open';
      const lit = r.arg == null ? { value: undefined } : r.arg === '(event)' ? { value: true } : literal(r.arg);
      const truthy = lit ? !!lit.value : true; // a path of the template (scope.row.id): the value of a row, taken as present
      return truthy === want ? 'given' : 'violated';
    }
    const call = (r.origin === 'callback' || r.origin === 'result') ? r.call : null;
    if (call && isValidate(call)) return want === null ? 'open' : { type: 'form', valid: want };
    if (call && isConfirm(call)) return want === null ? 'open' : { type: 'confirm', ok: want };
    if (call) {
      // a value of the response decides: the normal answer is taken to satisfy the positive form (`res.code === 200`, `res.success`)
      const ep = ctx.endpointOf(g.file, call);
      if (ep && (want === true || (r.equals !== undefined && !g.negated))) return { type: 'request', endpoint: ep, ok: true, assumed: true };
      return 'open';
    }
    if (r.origin === 'outer' && want !== null && ctx.sourcesOf(g.file, r.path).some((x) => [...selection].some((v) => v === x || x.startsWith(`${v}.`)))) return { type: 'select', on: want };
    return 'open';
  });
  if (!states.length) return open;
  const mode = g.negated ? (g.mode === 'all' ? 'any' : g.mode === 'any' ? 'all' : g.mode) : g.mode;
  if (mode === 'any') {
    if (states.includes('given')) return [[]];
    const alts = states.filter((x) => typeof x === 'object').map((x) => [x]);
    return alts.length ? alts.slice(0, 2) : states.every((x) => x === 'violated') ? [] : open;
  }
  if (states.includes('violated')) return [];
  if (mode === 'mixed' && states.some((x) => x !== 'given')) return open;
  if (states.includes('open')) return open;
  return [states.filter((x) => typeof x === 'object')];
}

// All guards of a place -> alternatives of needs (at most 4). null when no alternative is left.
// Two places that show the same block and differ only in the two directions of one test (`if (t) open(row); else open()`)
// together do not depend on that test: they are merged into one place without it.
function mergeBranches(lists) {
  const keyOf = (g) => `${g.kind}|${g.file || ''}|${g.line || ''}|${g.text || ''}`;
  let out = [...new Map(lists.map((l) => [l.map((g) => `${keyOf(g)}|${g.negated ? 1 : 0}`).join('&'), l])).values()];
  for (let round = 0; round < 4; round += 1) {
    let merged = null;
    for (let i = 0; i < out.length && !merged; i += 1) for (let j = i + 1; j < out.length && !merged; j += 1) {
      const a = out[i]; const b = out[j]; if (a.length !== b.length) continue;
      const diff = a.map((g, k) => (keyOf(g) === keyOf(b[k]) && !!g.negated === !!b[k].negated ? -1 : k)).filter((k) => k >= 0);
      if (diff.length === 1 && a[diff[0]].kind === 'test' && keyOf(a[diff[0]]) === keyOf(b[diff[0]])) merged = { i, j, list: a.filter((g, k) => k !== diff[0]) };
    }
    if (!merged) break;
    out = [merged.list, ...out.filter((l, k) => k !== merged.i && k !== merged.j)];
  }
  return out;
}

function needsOf(guards, ctx, selection, fixed) {
  let alts = [fixed || []];
  for (const g of guards) {
    const opts = optionsOf(g, ctx, selection); const next = [];
    for (const a of alts) for (const o of opts) {
      const all = [...a]; let bad = false;
      for (const n of o) {
        const same = all.find((x) => x.type === n.type && (n.type !== 'request' || x.endpoint === n.endpoint) && (n.type !== 'response' || (x.endpoint === n.endpoint && x.path === n.path)) && n.type !== 'open' && n.type !== 'rowField');
        if (!same) all.push(n);
        else if ((n.type === 'confirm' && same.ok !== n.ok) || (n.type === 'request' && same.ok !== n.ok) || (n.type === 'select' && same.on !== n.on) || (n.type === 'form' && same.valid !== n.valid) || (n.type === 'response' && same.value !== n.value)) bad = true;
      }
      if (!bad) next.push(all);
    }
    alts = next.slice(0, 4);
    if (!alts.length) return null;
  }
  return alts;
}

// How a list of needs is arranged around the click
//   select    tick a row first            steps     answers to confirmation boxes, in order
//   respond   answers for requests that are not in the recording
//   change    one change of a recorded response (the candidate format allows one)
//   fallback  answers to add when the plain click did not bring the block: a read that the server was expected to answer
function variantOf(needs, ctx) {
  const v = { select: needs.some((n) => n.type === 'select' && n.on), steps: needs.filter((n) => n.type === 'confirm').map((n) => (n.ok ? 'confirm:ok' : 'confirm:cancel')), respond: [], change: null, fallback: [] };
  // fields a response must carry, per endpoint
  const fields = new Map(); for (const n of needs) if (n.type === 'response') fields.set(n.endpoint, [...(fields.get(n.endpoint) || []), [n.path, n.value]]);
  for (const [endpoint, list] of fields) {
    const rec = ctx.recordedKey(endpoint);
    if (rec) { if (!v.change) v.change = { endpoint: rec, set: list.map(([pth, value]) => ({ path: [ctx.payload, pth].filter(Boolean).join('.'), value })) }; continue; }
    v.respond.push({ endpoint, status: 200, body: ctx.withPayload(list), exact: true, note: list.map(([pth, value]) => `${pth} = ${JSON.stringify(value)}`).join(', ') });
  }
  for (const n of needs) {
    if (n.type === 'rowField' && !v.change) v.change = { rowField: { field: n.field, value: n.value } };
    if (n.type !== 'request' || fields.has(n.endpoint)) continue;
    const rec = ctx.recordedKey(n.endpoint);
    if (rec) { if (!n.ok && !v.change) v.change = { endpoint: rec, status: 500 }; continue; } // a recorded request answers by itself when it has to succeed
    // a request that changes data never goes to the server; a read is let through when it has to succeed, and answered
    // with an empty payload only when that did not work
    if (!n.ok) v.respond.push({ endpoint: n.endpoint, status: 500, body: ctx.envelope, exact: true });
    else if (!/^GET /.test(n.endpoint)) v.respond.push({ endpoint: n.endpoint, status: 200, body: ctx.envelope, exact: true });
    else v.fallback.push({ endpoint: n.endpoint, status: 200, body: ctx.withPayload([]), exact: true });
  }
  return v;
}
const needText = (n) => (n.type === 'confirm' ? `confirmation box: ${n.ok ? 'OK' : 'Cancel'}` : n.type === 'request' ? `${n.endpoint} ${n.ok ? 'succeeds' : 'fails'}` : n.type === 'select' ? (n.on ? 'a row is ticked' : 'no row is ticked') : n.type === 'form' ? `the form ${n.valid ? 'passes' : 'fails'} validation` : n.type === 'rowField' ? `row field ${n.field} = ${JSON.stringify(n.value)}` : n.type === 'response' ? `${n.endpoint} answers with ${n.path} = ${JSON.stringify(n.value)}` : `${n.text} (${n.file}:${n.line})`);

// A block condition that compares fields of a response with constants (`detail?.status === STATUS_DRAFT`), as needs:
// each compared variable must be filled from a response by a traced link. null when any part is something else.
function conditionNeeds(exprs, file, ctx) {
  const needs = [];
  for (const code of exprs) {
    let ast; try { ast = babel.parseExpression(code, { plugins: ['typescript'] }); } catch (e) { return null; }
    const parts = []; const split = (n) => { if (n.type === 'LogicalExpression' && n.operator === '&&') { split(n.left); split(n.right); } else parts.push(n); };
    split(ast);
    for (const n of parts) {
      if (n.type !== 'BinaryExpression' || !/^===?$/.test(n.operator)) return null;
      const side = (x) => { const t = (x.type === 'Identifier' || /MemberExpression$/.test(x.type)) ? pathOf(x) : null; return t && !t.viaThis ? t : null; };
      const value = (x) => { if (/^(String|Numeric|Boolean)Literal$/.test(x.type)) return { v: x.value }; if (x.type === 'NullLiteral') return { v: null }; if (x.type === 'Identifier') { const c = ctx.constantOf(file, x.name); return c === undefined ? null : { v: c }; } return null; };
      let t = side(n.left); let val = value(n.right);
      if (!t || !val || (n.left.type === 'Identifier' && value(n.left))) { t = side(n.right); val = value(n.left); }
      if (!t || !val || !t.rest.length) return null;
      const link = ctx.linkOf(file, t.root); if (!link) return null;
      needs.push({ type: 'response', endpoint: link.endpoint, path: [link.path.replace(/\[\]/g, '.0'), plain(t.rest.join('.'))].filter(Boolean).join('.'), value: val.v });
    }
  }
  return needs.length ? needs : null;
}

// 'positive' for `a.b`, 'negative' for `!a.b`, null for anything more than one variable
function simpleOf(code) {
  let n; try { n = babel.parseExpression(code, { plugins: ['typescript'] }); } catch (e) { return null; }
  let positive = true;
  for (;;) {
    if (n.type === 'UnaryExpression' && n.operator === '!') { positive = !positive; n = n.argument; continue; }
    if (n.type === 'ParenthesizedExpression' || n.type === 'TSNonNullExpression') { n = n.expression; continue; }
    break;
  }
  if (n.extra && n.extra.parenthesized) { /* (a) is the same node */ }
  const t = (n.type === 'Identifier' || n.type === 'MemberExpression' || n.type === 'OptionalMemberExpression') ? pathOf(n) : null;
  return t && !t.viaThis ? (positive ? 'positive' : 'negative') : null;
}

function buildPage(root, route, file, inv, marks, flow, seeds) {
  const project = projectOf(root);
  const ctx = contextOf(project, flow, seeds);
  const files = closure(root, file);
  const units = inv.filter((u) => files.has(u.file) && !/\/layouts?\//.test(u.file) && (u.kind !== 'message' || files.get(u.file) <= 3) && u.observable !== 'none');
  const byId = new Map(inv.map((u) => [u.id, u]));
  const buttons = [];
  // what the condition of each block of a file reads: variable paths, and which of them start at a loop or slot
  // variable of the template (those are not component variables, whatever their name)
  const infos = new Map();
  // What the pages hand to the components they use: for every attribute bound on a component tag (`:visible="x"`,
  // `v-model="x"`, `v-model:open="x"`), the property of the component it sets (as the language service names it) and the
  // variables of the file that the expression reads.  property -> [{ parent, keys, declared, simple }]
  // And what they listen to: for every event of a component tag (`@saved="reload"`, and v-model, which listens to
  // `update:<property>` and writes the variable), the component file of the tag and what runs.
  //   "<component file>|<event>" -> [{ parent, expr } | { parent, write: { name, pos } }]
  let handed = null; const listeners = new Map();
  const eventName = (x) => String(x).replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`);
  const handedOf = () => {
    if (handed) return handed;
    handed = new Map();
    const listen = (child, event, entry) => { const k = `${child}|${eventName(event)}`; if (!listeners.has(k)) listeners.set(k, []); listeners.get(k).push(entry); };
    for (const f of [...files.keys()].filter((x) => x.endsWith('.vue'))) {
      let ast = null; try { ast = parseSfc(fs.readFileSync(path.join(root, f), 'utf8').replace(/ data-(?:u|uxb)="[^"]*"/g, '')).descriptor.template.ast; } catch (e) { ast = null; }
      const go = (n) => {
        if (!n) return;
        if (n.type === 1) {
          const child = n.tagType === 1 ? project.componentOf(f, n.loc.start.offset + 1, n.tag) : null;
          if (child) for (const p of n.props) {
            if (p.type !== 7 || !p.exp || !p.exp.content || (p.arg && !p.arg.isStatic)) continue;
            if (p.name === 'on' && p.arg) listen(child, p.arg.content, { parent: f, expr: p.exp.content });
            if (p.name === 'model') { const sites = new Map(); const r = readPaths(p.exp.content, sites); if (r && r.length === 1 && simpleOf(p.exp.content) === 'positive') listen(child, `update:${p.arg ? p.arg.content : 'modelValue'}`, { parent: f, write: { name: r[0], pos: p.exp.loc.start.offset + (sites.get(r[0]) || []).slice(-1)[0] } }); }
          }
          if (n.tagType === 1) for (const p of n.props) {
            if (p.type !== 7 || !/^(bind|model)$/.test(p.name) || !p.exp || !p.exp.content || (p.arg && !p.arg.isStatic) || (p.name === 'bind' && !p.arg)) continue;
            const props = project.propertyAt(f, p.arg ? p.arg.loc.start.offset : p.loc.start.offset); if (!props.length) continue;
            const sites = new Map(); const r = readPaths(p.exp.content, sites); if (!r || !r.length) continue;
            const keys = new Set(); const declared = new Set();
            for (const x of r) { const v = project.variablesRead(f, (sites.get(x) || []).map((o) => p.exp.loc.start.offset + o)); v.all.forEach((k) => keys.add(k)); v.declared.forEach((k) => declared.add(k)); }
            if (!keys.size && !declared.size) continue;
            const entry = { parent: f, keys, declared, simple: r.length === 1 && simpleOf(p.exp.content) === 'positive' };
            for (const k of props) { if (!handed.has(k)) handed.set(k, []); handed.get(k).push(entry); }
          }
          (n.children || []).forEach(go);
        } else if (n.type === 9) (n.branches || []).forEach(go);
        else if (n.type === 10 || n.type === 11) (n.children || []).forEach(go);
      };
      if (ast) (ast.children || []).forEach(go);
    }
    return handed;
  };
  // the variables outside the component that a property it reads is set from; a property handed down twice is followed up (3 levels)
  const outerOf = (vars) => {
    const out = [];
    const up = (declared, direct, simple, depth, been) => {
      for (const k of declared) for (const e of handedOf().get(k) || []) {
        if (been.has(e)) continue;
        const s = simple && e.simple && direct.has(k);
        out.push({ parent: e.parent, keys: e.keys, simple: s });
        if (depth < 3) up(e.declared, e.declared, s, depth + 1, new Set([...been, e]));
      }
    };
    up(vars.declared, vars.direct, true, 1, new Set());
    return out;
  };
  // What a click does, with what the components above do when they hear the events it sends (3 levels up). A variable of
  // defineModel() that is written is the event `update:<property>`. An event nobody of the page listens to leaves the
  // button as one whose effect cannot be read.
  const heard = (eff0) => {
    handedOf();
    const seen = new Set();
    const up = (eff, depth) => {
      const sent = eff.emits.map((e) => ({ ...e, value: /^(true|false)$/.test((e.args[0] || '').trim()) ? e.args[0].trim() === 'true' : undefined }));
      for (const w of eff.writes) { const key = w.pos != null ? project.variableAt(w.file, w.pos) : null; const m = key ? project.modelOf(key) : null; if (m) sent.push({ component: m.file, event: `update:${m.name}`, args: [], guards: w.guards, value: w.value, model: true }); }
      for (const e of sent) {
        const list = listeners.get(`${e.component}|${eventName(e.event)}`) || [];
        if (!list.length) { if (!e.model) { eff0.opaque = true; eff0.why.push(`event '${e.event}' of ${e.component}: no component of the page listens to it`); } continue; }
        for (const l of list) {
          const k = `${e.component}|${e.event}|${l.parent}|${l.expr || l.write.name}`; if (seen.has(k) || depth > 3) continue; seen.add(k);
          if (l.write) { eff0.writes.push({ name: l.write.name, guards: e.guards, home: l.parent, file: l.parent, pos: l.write.pos, ...(e.value !== undefined ? { value: e.value } : {}) }); eff0.assigned.add(l.write.name); continue; }
          const more = project.effects(l.parent, project.expressionEffects(l.expr));
          const g = (x) => [...e.guards, ...(x || [])];
          more.writes.forEach((w) => eff0.writes.push({ ...w, guards: g(w.guards) })); more.assigned.forEach((x) => eff0.assigned.add(x));
          more.ranges.forEach((r) => eff0.ranges.push({ ...r, chain: g(r.chain) })); more.baseCalls.forEach((c) => eff0.baseCalls.push({ ...c, guards: g(c.guards) })); more.refCalls.forEach((c) => eff0.refCalls.push({ ...c, guards: g(c.guards) }));
          more.bases.forEach((x) => eff0.bases.add(x)); if (more.opaque) { eff0.opaque = true; more.why.forEach((x) => eff0.why.push(x)); } if (more.loose) eff0.loose = true;
          up(more, depth + 1);
        }
      }
    };
    up(eff0, 1);
    return eff0;
  };
  const infoOf = (f) => {
    if (infos.has(f)) return infos.get(f);
    let src = null; try { src = fs.readFileSync(path.join(root, f), 'utf8').replace(/ data-(?:u|uxb)="[^"]*"/g, ''); } catch (e) { src = null; }
    const info = src === null || !f.endsWith('.vue') ? null : { points: pointsOfFile(f, src), reads: new Map(), condExprs: new Map(), typed: new Map(), mine: units.filter((u) => u.file === f) };
    infos.set(f, info); if (!info) return null;
    for (const u of info.mine) {
      if (u.kind === 'message') continue;
      const own = info.points.filter((p) => p.kind === 'presence' && p.line === u.line);
      const exprs = own.length ? own.map((p) => [p.expr, new Set(p.locals || [])]) : ((u.condition || '').match(/"([^"]*)"/g) || []).map((x) => [x.slice(1, -1), new Set()]);
      const paths = []; let ok = exprs.length > 0;
      // where an expression of the template stands in the file: on the element of the block, or (v-else) on an element before it
      const lineStart = src.split('\n').slice(0, u.line - 1).join('\n').length + (u.line > 1 ? 1 : 0);
      const whereIs = (expr) => {
        const inner = /^!\(([\s\S]*)\)$/.exec(expr); const text = inner ? inner[1] : expr; const shift = inner ? 2 : 0;
        for (const q of ['"', "'"]) { let i = src.indexOf(`=${q}${text}${q}`, lineStart); if (i < 0 || i > lineStart + 4000) i = src.lastIndexOf(`=${q}${text}${q}`, lineStart); if (i >= 0) return i + 2 - shift; }
        return null;
      };
      for (const [expr, locals] of exprs) {
        const sites = new Map(); const base = expr ? whereIs(expr) : null;
        const r = expr ? readPaths(expr, sites) : []; if (!r) { ok = false; continue; }
        const shape = simpleOf(expr); // the condition is one variable, possibly negated: then a write decides it alone
        r.forEach((x) => { const local = locals.has(x.split('.')[0]); paths.push({ path: x, local, simple: shape && r.length === 1 ? shape : null, places: base === null || local ? null : (sites.get(x) || []).map((o) => base + o) }); if (!local) project.sourcesOf(f, x).filter((y) => y !== x).forEach((y) => paths.push({ path: y, local: false, simple: null, derived: true })); });
      }
      // The variables the condition reads, as the language service names them. `typed`: every component variable of the
      // condition was found, so a write is matched by being the same variable, not by having the same name.
      const mainPaths = paths.filter((y) => !y.local && !y.derived);
      for (const y of mainPaths) { y.vars = y.places && y.places.length ? project.variablesRead(f, y.places) : null; y.outer = y.vars ? outerOf(y.vars) : []; }
      const typed = ok && mainPaths.length > 0 && mainPaths.every((y) => y.vars && y.vars.resolved);
      info.typed.set(u.id, typed);
      info.reads.set(u.id, ok ? paths : null); info.condExprs.set(u.id, exprs.map((x) => x[0]).filter(Boolean));
    }
    return info;
  };
  for (const f of [...files.keys()].filter((x) => x.endsWith('.vue') && !/\/layouts?\//.test(x))) {
    const info = infoOf(f); if (!info) continue;
    const { points, mine } = info;
    const hit = (written, read) => read === written || read.startsWith(`${written}.`);
    // the variables that hold the ticked rows of a table: what the handler of @selection-change writes
    const selection = new Set();
    for (const p of points) if (p.kind === 'event' && /^selection-?change$/i.test(p.attr || '')) { const e = project.effects(f, project.expressionEffects(p.expr || p.handler || '')); e.assigned.forEach((x) => selection.add(x)); }
    const seen = new Set();
    for (const p of points) {
      if (p.kind !== 'event' || p.attr !== 'click') continue;
      // the mark written on this element (data-uxb): the exact target of the click. Without a mark the button is found by its text.
      const mk = (marks.buttons || []).find((b) => b.file === f && b.line === p.line);
      if (!p.label && !mk) continue;
      const k = mk ? mk.id : `${p.label}|${p.handler || p.expr}`; if (seen.has(k)) continue; seen.add(k);
      const label = p.label || (mk.tip ? `(icon) ${mk.tip}` : `(icon button, ${path.basename(f)}:${p.line})`);
      const byMark = mk ? `[data-uxb~="${mk.id}"]:not([disabled]):not(.is-disabled):not([aria-disabled="true"])` : null;
      const action = byMark ? (p.label ? { click: byMark, or: selectorOf(p.label) } : { click: byMark }) : { click: selectorOf(p.label) };
      // innermost block of the same file whose lines hold the button
      const holders = mine.filter((u) => u.kind !== 'message' && u.line <= p.line && p.line <= (u.endLine || u.line)).sort((a, b) => (a.endLine - a.line) - (b.endLine - b.line));
      // prediction: handler -> the places that show a block (a written variable, a message call) and their guards
      const called = new Set(p.handler ? [p.handler] : []);
      const start = project.expressionEffects(p.expr || p.handler || '');
      const eff = heard(project.effects(f, start));
      const found = p.handler ? !!project.handlerOf(f, p.handler) : start.parsed;
      // the button itself can only be clicked under a condition: :disabled="selected.length === 0"
      const fixed = [];
      for (const st of points) if (st.kind === 'state' && st.line === p.line && /^disabled$/.test(st.attr || '')) { const r = readPaths(st.expr || '') || []; if (r.some((x0) => project.sourcesOf(f, x0).some((x) => [...selection].some((v) => x === v || x.startsWith(`${v}.`))))) fixed.push({ type: 'select', on: true }); else if (r.length) fixed.push({ type: 'open', text: `the button is disabled while: ${(st.expr || '').slice(0, 80)}`, file: f, line: p.line }); }
      const places = new Map(); // block -> guard lists of the places that show it
      const via = new Set(); // blocks reached through a property handed to their component
      const at = (id, guards) => { if (!places.has(id)) places.set(id, []); places.get(id).push(guards); };
      for (const u of units) {
        if (holders.includes(u)) continue;
        // a block written inside the lines of a function that runs (a message, a dialog call), in whichever file that function is
        const inFn = eff.ranges.filter((r) => r.file === u.file && r.from <= u.line && u.line <= r.to);
        if (inFn.length) { for (const r of inFn) { let g = project.guardsAtLine(r.fn, u.line, r.args, r.byName); for (let l = u.line + 1; !g.length && l <= (u.endLine || u.line); l += 1) g = project.guardsAtLine(r.fn, l, r.args, r.byName); at(u.id, [...r.chain, ...g]); } continue; }
        // a dialog opened by calling an imported function (addDialog(...)): the dialog blocks of the component that function belongs to
        if (u.kind === 'overlay') { const via = eff.baseCalls.filter((d) => u.file === d.base || u.file.startsWith(`${d.base}/`) || u.file.startsWith(`${d.base}.`)); if (via.length) { via.forEach((d) => at(u.id, d.guards)); continue; } }
        // a dialog of the component library opened by calling a method on it: <x-modal ref="m"> + m.value.open()
        if (u.kind === 'overlay') { const via = eff.refCalls.filter((c) => c.file === u.file && c.line === u.line && !/^(close|hide|cancel|destroy|clear|reset|validate|focus|blur|scroll)/i.test(c.method)); if (via.length) { via.forEach((c) => at(u.id, c.guards)); continue; } }
        if (u.kind === 'message') continue;
        // The block is shown by a variable its condition reads.
        //   with types     a write shows it when the language service says it is the same variable or property the condition
        //                  reads (directly, or through a computed value). State declared once for the whole application
        //                  (a store, a module variable) is matched across files; a variable that exists once per call of a
        //                  function (inside a composable) only inside the component that made the call
        //   without types  (a component in plain JavaScript, a name the service cannot place) a write shows it when it has
        //                  the same name and belongs to the component of the block
        const ui = infoOf(u.file); const r = ui ? ui.reads.get(u.id) : null; const condExprs = ui ? ui.condExprs : new Map();
        const typed = !!(ui && ui.typed.get(u.id));
        const mineWrites = eff.writes.filter((w) => (w.home || f) === u.file);
        const placed = typed ? eff.writes.filter((w) => w.pos != null && project.variableAt(w.file, w.pos)) : [];
        if (!mineWrites.length && !placed.length) continue;
        const passed = u.file === f ? eff.passedWrites : [];
        if (r) {
          // a component variable the handler writes, read by the condition as a component variable; or the same template object written through a parameter
          const cond = { kind: 'condition', text: `block condition: ${(u.condition || '').slice(0, 100)}`, file: u.file, line: u.line, needs: conditionNeeds(condExprs.get(u.id) || [], u.file, ctx) };
          const byName = [...mineWrites.filter((w) => !placed.includes(w)), ...passed];
          const shows = [];
          for (const w of placed) {
            const key = project.variableAt(w.file, w.pos);
            // a variable that exists once per call (declared inside a composable, or the data of a component) is the same
            // one only inside the component that made the call
            const perCall = project.declaredPerCall(key); const home = w.home || f;
            const y = perCall && home !== u.file ? null : r.find((q) => q.vars && q.vars.all.has(key));
            if (y) { shows.push([w, y.vars.own.has(key) ? y : { ...y, simple: null }]); continue; }
            // the condition reads a property of the component, and the component that uses it sets that property from the
            // variable written (`<user-dialog :visible="dialogVisible">`): the same restriction applies one component up
            for (const q of r) { const o = (q.outer || []).find((e) => e.keys.has(key) && !(perCall && home !== e.parent)); if (o) { shows.push([w, o.simple ? q : { ...q, simple: null }]); via.add(u.id); break; } }
          }
          for (const w of byName) { const y = r.find((q) => (!q.local || passed.includes(w)) && (!typed || passed.includes(w)) && hit(w.name, q.path)); if (y) shows.push([w, y]); }
          for (const [w, x] of shows) {
            // `x = true` cannot show a block that waits for !x, `x = false` / `x = null` cannot show one that waits for x
            if (x.simple && w.value !== undefined && (x.simple === 'positive') !== (w.value === true)) continue;
            if (!x.simple && (w.value === false || w.value === null)) continue;
            // a condition that is more than this one variable also depends on what the other values are
            at(u.id, x.simple ? w.guards : [...w.guards, cond]);
          }
        } else for (const w of mineWrites) if (new RegExp(`(^|[^\\w$.])${esc(w.name)}([^\\w$]|$)`).test(u.condition || '')) at(u.id, w.guards); // condition text that is not an expression
      }
      const edges = []; const dropped = [];
      for (const [id, lists] of places) {
        // every place that shows the block, every way to meet its guards; the way with the least left open comes first
        const alts = []; for (const g of mergeBranches(lists).slice(0, 6)) for (const a of needsOf(g, ctx, selection, fixed) || []) alts.push(a);
        if (!alts.length) { dropped.push(id); continue; }
        const rank = (a) => a.filter((n) => n.type === 'open').length * 10 + a.length;
        const uniq = [...new Map(alts.sort((a, b) => rank(a) - rank(b)).map((a) => [JSON.stringify(variantOf(a, ctx)) + a.filter((n) => n.type === 'open').length, a])).values()].slice(0, 3);
        const fixedOpen = fixed.filter((n) => n.type === 'open').length;
        for (const needs of uniq) {
          const opens = needs.filter((n) => n.type === 'open'); void fixedOpen;
          edges.push({ block: id, class: opens.length || needs.some((n) => n.type === 'form') ? 'open' : needs.length > fixed.filter((n) => n.type !== 'open').length ? 'planned' : 'certain', needs: needs.map(needText), variant: variantOf(needs, ctx) });
        }
      }
      const predicted = [...new Set(edges.map((e) => e.block))];
      buttons.push({ id: `b${buttons.length + 1}`, type: p.label ? 'button' : 'icon button', action, ...(mk?.hoverBefore ? { hoverBefore: mk.hoverBefore } : {}), label, file: f, registryOnly: files.registryOnly.has(f), line: p.line, handler: p.handler || p.expr, handlerFound: found, loose: eff.loose, opaque: eff.opaque, opaqueWhy: [...new Set(eff.why)], viaProperty: [...via], inside: holders.length ? holders[0].id : null, predicted, edges, dropped, called: [...called], writes: [...eff.assigned], closes: [...new Set(eff.writes.filter((w) => w.value === false).map((w) => w.name))], apis: [...new Set(eff.ranges.map((r) => flow?.api?.[r.file]?.[r.fn.name]).filter(Boolean))] });
    }
  }
  // a marked button that cannot be clicked must not be replaced by another button that happens to carry the same text
  for (const b of buttons) if (b.action.or && buttons.some((x) => x !== b && x.label === b.label)) delete b.action.or;
  // tabs: clicking the tab header shows its pane
  for (const t of marks.tabs || []) {
    // a pane that also carries a condition (v-if) is listed as a conditional block: its header is clicked all the same
    const u = units.find((x) => x.kind !== 'message' && x.file === t.file && x.line === t.line);
    if (!u || (!t.name && !t.label)) continue;
    const byText = t.label ? `.el-tabs__item:text-is("${t.label}"), .ant-tabs-tab:has-text("${t.label}")` : null;
    const action = t.name ? (byText ? { click: `#tab-${t.name}`, or: byText } : { click: `#tab-${t.name}` }) : { click: byText };
    buttons.push({ id: `b${buttons.length + 1}`, type: 'tab', action, label: `(tab) ${t.label || t.name}`, file: t.file, line: t.line, handler: 'tab header', handlerFound: true, inside: u.parent || null, predicted: [u.id], edges: [{ block: u.id, class: u.kind === 'tab' ? 'certain' : 'open', needs: u.kind === 'tab' ? [] : [`block condition: ${(u.condition || '').slice(0, 100)}`], variant: { select: false, steps: [], respond: [], change: null, fallback: [] } }], dropped: [], called: [] });
  }
  // files of the page that hold a table whose rows can be ticked
  const selectable = [...new Set((marks.selections || []).filter((x) => files.has(x.file)).map((x) => x.file))];
  // how the condition of each block is matched with writes: 'variable' (the language service names what it reads) or 'name'
  const matching = Object.fromEntries(units.filter((u) => u.kind !== 'message').map((u) => { const i = infoOf(u.file); return [u.id, i && i.typed.get(u.id) ? 'variable' : 'name']; }));
  return { file, selectable, matching, units: units.map((u) => u.id), buttons, baseline: [], paths: {}, reach: {}, level: 0, kinds: Object.fromEntries(units.map((u) => [u.id, u.kind])), texts: Object.fromEntries(units.filter((u) => u.kind === 'message').map((u) => [u.id, (u.pattern && u.pattern.length ? u.pattern.join('|') : u.text) || ''])), conditions: Object.fromEntries(units.map((u) => [u.id, (byId.get(u.id).condition || '').slice(0, 80)])) };
}

// ---- dynamic part ------------------------------------------------------------------------------------------

function ingest(page, report, retryRow = false) {
  const byCid = new Map(Object.values(page.paths).map((p) => [p.cid, p]));
  const hung = new Set();
  for (const st of report.states || []) if ((st.problems || []).some((x) => x.check === 'unresponsive')) for (const f of st.from || []) hung.add(f);
  for (const c of report.candidates || []) {
    const p = byCid.get(c.id) || byCid.get(String(c.id).replace(/^[a-z]+:/, ''));
    if (!p || p.status !== 'pending') continue;
    const prefixShown = p.parent ? new Set(page.paths[p.parent].shown) : new Set();
    p.shown = (c.units || []).filter((u) => page.units.includes(u));
    // Messages are recognised by their text. When several message blocks have the same text ("Success"), the screen
    // cannot tell which one fired: keep the ones the clicked button's handler leads to, if there are any.
    const btn = page.buttons.find((b) => b.id === p.button);
    const sameText = (u) => p.shown.filter((v) => v !== u && page.kinds[v] === 'message' && page.texts && page.texts[v] && page.texts[v] === page.texts[u]);
    if (btn) p.shown = p.shown.filter((u) => page.kinds[u] !== 'message' || btn.predicted.includes(u) || !sameText(u).some((v) => btn.predicted.includes(v)));
    p.ambiguous = p.shown.filter((u) => page.kinds[u] === 'message' && sameText(u).length > 0);
    // a path that starts from a data change: what that change shows by itself is not the work of the click
    p.fresh = p.shown.filter((u) => !prefixShown.has(u) && !(p.seed && (page.dataShown || []).includes(u)));
    p.outcome = c.outcome;
    p.status = hung.has(c.id) ? 'unresponsive' : (c.actionErrors || []).length ? 'not-clickable' : 'ok';
    // Only try a different row after a completed row action displayed a message
    // instead of the planned confirmation. Do not repeat a submitted request.
    if (retryRow && report.stable && p.level === 1 && !p.parent && !p.seed && !p.change &&
        p.status === 'not-clickable' && c.actionErrors?.length === 1 && !c.mockedWrites?.length &&
        stepOf(p.keys.at(-1)) && p.fresh.some(u => page.kinds[u] === 'message') &&
        c.actionErrors[0].startsWith(JSON.stringify(p.actions.at(-1)) + ': TimeoutError:')) {
      p.confirmUnreached = true;
    }
    if (p.status !== 'ok') { p.error = (c.actionErrors || [])[0] ? String(c.actionErrors[0]).split(': ').slice(-1)[0].slice(0, 80) : 'page stopped responding'; continue; }
    for (const u of p.fresh) if (!page.reach[u]) page.reach[u] = p.id;
  }
}

const PLAIN = { select: false, steps: [], respond: [], change: null, fallback: [] };
const stepOf = (key) => CONFIRM.find((c) => c.key === key);
const variantLabel = (v) => [...v.respond.map((r) => `${r.endpoint} -> ${r.status}${r.note ? ` with ${r.note}` : ''}`), ...(v.change ? [v.change.rowField ? `row ${v.change.rowField.field} = ${JSON.stringify(v.change.rowField.value)}` : `${v.change.endpoint} -> ${v.change.status}`] : [])].join(', ');

function nextLevel(page, inv, max, depth, clickAll, retryRow = false) {
  const byId = new Map(inv.map((u) => [u.id, u]));
  const level = page.level + 1;
  const out = [];
  page.skipped = page.skipped || {};
  // one click path: the path so far, then (a ticked row), the button, (the answers to confirmation boxes); mocked answers ride along
  const add = (parent, button, variant, synthetic, seed, second = false) => {
    if (out.length >= max) return;
    const pp = parent ? page.paths[parent] : null;
    const { useFallback, ...v } = variant || PLAIN;
    if (pp && pp.keys.includes(synthetic ? synthetic.key : button.id)) return; // never the same button twice on one path
    const reveal = !synthetic && button.hoverBefore
      ? [{ hover: `[data-uxb~="${button.hoverBefore}"]:visible:not([disabled]):not(.is-disabled):not([aria-disabled="true"])` }] : [];
    const mine = [...(v.select ? [SELECT.action] : []), ...reveal, synthetic ? { click: synthetic.selector } : button.action, ...v.steps.map((k) => ({ click: stepOf(k).selector }))];
    if (second) {
      // Keep the selector local to a second table row. A page-wide text fallback
      // could silently target the first item again.
      if (v.select) {
        mine[0] = { click: '.el-table__body tbody > tr:nth-child(2) .el-table-column--selection .el-checkbox:visible, .ant-table-tbody > tr:nth-child(2) .ant-table-selection-column .ant-checkbox-wrapper:visible' };
      } else {
        if (!button.action.click?.startsWith('[data-uxb') || reveal.length) return;
        mine[0] = { click: 'tbody > tr:nth-child(2) ' + button.action.click + ':visible' };
      }
    }
    const respond = [...(pp ? pp.respond || [] : []), ...v.respond, ...(useFallback ? v.fallback || [] : [])];
    // the candidate format allows one change of a recorded response: the one the path starts from wins
    const start = (pp ? pp.change : null) || (seed ? seed.change : null);
    if (start && v.change) return;
    const change = start || v.change || null;
    // two buttons that give the same click: one path is enough
    const sig = JSON.stringify([[...(pp ? pp.actions : []), ...mine], respond, change]);
    if (Object.values(page.paths).some((x) => JSON.stringify([x.actions, x.respond || [], x.change || null]) === sig)) return;
    const id = `p${Object.keys(page.paths).length + 1}`;
    const label = synthetic ? synthetic.label : button.label;
    const labels = [...(pp ? pp.labels : seed ? [seed.label] : []), ...(v.select ? [SELECT.label] : []), label, ...v.steps.map((k) => stepOf(k).label)];
    if (second) labels[0] = v.select ? '(tick the second row)' : labels[0] + ' (second row)';
    const where = synthetic ? 'confirmation box' : `${button.file}:${button.line}`;
    const extra = variantLabel({ ...v, respond: respond.slice(pp ? (pp.respond || []).length : 0) });
    const p = { id, cid: `click ${labels.map((l) => `"${l}"`).join(' > ')} ${where}${extra ? ` [${extra}]` : ''}`, parent: parent || null, level, button: synthetic ? synthetic.key : button.id, variant: JSON.stringify(v),
      keys: [...(pp ? pp.keys : []), ...(v.select ? [SELECT.key] : []), synthetic ? synthetic.key : button.id, ...v.steps], labels,
      actions: [...(pp ? pp.actions : []), ...mine], respond, change, seed: seed ? seed.block : (pp ? pp.seed : null) || null, fallback: !!useFallback, status: 'pending', shown: [], fresh: [] };
    page.paths[id] = p; out.push(p);
  };
  // shown already: when the page opens, after an earlier click, or in a state of the data checklist (a changed response)
  const known = new Set([...page.baseline, ...Object.keys(page.reach), ...(page.dataShown || [])]);
  // Which arrangements of a button are worth a click: those of its edges to blocks not shown yet. A button whose
  // handler was read to the end and promises nothing new is not clicked.
  const click = (parent, b, seed) => {
    if (b.type === 'tab') { if (!known.has(b.predicted[0])) add(parent, b, null, null, seed); return; }
    // a component that is only named in a registry (see closure in targets.js): its buttons count once one of its blocks was seen
    if (b.registryOnly && !clickAll && ![...known].some((id) => byId.has(id) && byId.get(id).file === b.file)) { page.skipped[b.id] = 'its component is only named in a registry and was not seen on this page'; return; }
    const todo = (b.edges || []).filter((e) => !known.has(e.block));
    const variants = [...new Map(todo.map((e) => [JSON.stringify(e.variant), e.variant])).values()];
    // an open condition may hold as the page is: the click alone, with what the button itself needs (a ticked row)
    for (const e of todo.filter((x) => x.class === 'open')) { const bare1 = { ...PLAIN, select: e.variant.select }; if (!variants.some((v) => JSON.stringify(v) === JSON.stringify(bare1))) variants.push(bare1); }
    if (!variants.length) {
      if (clickAll || !b.handlerFound || b.opaque) add(parent, b, null, null, seed); else page.skipped[b.id] = 'handler read to the end: no block that is not shown yet';
      return;
    }
    // the plain click first: it shows what the arrangements start from
    variants.sort((x, y) => (x.steps.length + x.respond.length) - (y.steps.length + y.respond.length)).forEach((v) => add(parent, b, v, null, seed));
  };
  if (level === 1) {
    const base = new Set(page.baseline);
    for (const b of page.buttons) if (!b.inside || base.has(b.inside)) click(null, b);
    // a button inside a block that only a changed response brings on screen (a row action shown for one status only):
    // the same change, then the click
    for (const b of page.buttons) { const d = b.inside && !base.has(b.inside) ? (page.byData || {})[b.inside] : null; if (d) click(null, b, { block: b.inside, change: d.change, label: `(data: ${d.id})` }); }
  } else if (level <= depth) {
    const prev = Object.values(page.paths).filter((p) => p.level === level - 1 && p.status === 'ok' && p.fresh.length);
    // buttons that could not be clicked on the opened page and are not inside any block of their own file: they
    // may belong to a component that is drawn inside a dialog
    const orphans = page.buttons.filter((b) => !b.inside && b.file !== page.file && Object.values(page.paths).some((p) => p.level === 1 && p.button === b.id && p.status === 'not-clickable'));
    for (const p of prev) {
      const fresh = new Set(p.fresh);
      for (const b of page.buttons) if (b.inside && fresh.has(b.inside)) click(p.id, b);
      // a block nested in a fresh block may already be on screen as well; its buttons are found through the same test
      if (p.fresh.some((u) => page.kinds[u] === 'overlay')) for (const b of orphans) click(p.id, b);
      // a confirmation box that the code did not announce: answer it both ways
      const btn = page.buttons.find((b) => b.id === p.button);
      const planned = btn && (btn.edges || []).some((e) => e.variant.steps.length);
      if (!planned && !p.keys.some((k) => String(k).startsWith('confirm:')) && p.fresh.some((u) => page.kinds[u] === 'message' && /confirm/i.test((byId.get(u) || {}).condition || ''))) for (const c of CONFIRM) add(p.id, null, null, c);
    }
  }
  // A read request that was expected to be answered by the server and brought nothing: the same click again, with
  // the request answered by the tool (an empty payload)
  if (level >= 2 && level <= depth) {
    for (const q of Object.values(page.paths).filter((x) => x.level === level - 1 && x.status === 'ok' && !x.fallback)) {
      const b = page.buttons.find((x) => x.id === q.button); const v = b && q.variant ? JSON.parse(q.variant) : null;
      if (!v || !(v.fallback || []).length) continue;
      if ((b.edges || []).some((e) => JSON.stringify(e.variant) === q.variant && !known.has(e.block))) add(q.parent, b, { ...v, useFallback: true }, null, q.seed && !q.parent ? { block: q.seed, change: q.change, label: q.labels[0] } : null);
    }
  }
  if (retryRow && level === 2 && level <= depth) {
    for (const f of Object.values(page.paths).filter(p => p.confirmUnreached)) {
      const b = page.buttons.find(x => x.id === f.button);
      if (!b || !(page.selectable || []).includes(b.file) || b.hoverBefore) continue;
      const v = JSON.parse(f.variant);
      if (!v || v.steps.length !== 1 || v.change || f.actions.length !== (v.select ? 3 : 2)) continue;
      add(null, b, v, null, null, true);
      f.retriedRow = true;
    }
  }
  // A button that could not be clicked on a page with a tickable table probably needs a selected row
  // (a toolbar "Delete selected" is disabled until then): tick the first row, then click it again.
  if (level >= 2 && level <= depth) {
    for (const f of Object.values(page.paths).filter((p) => p.level === level - 1 && p.status === 'not-clickable' && !p.retriedRow && !p.keys.includes(SELECT.key))) {
      const b = page.buttons.find((x) => x.id === f.button);
      if (b && (page.selectable || []).includes(b.file)) add(f.parent, b, { ...JSON.parse(f.variant || JSON.stringify(PLAIN)), select: true });
    }
  }
  // Two different parent controls can have the same label and open the
  // same final button. Name each colliding path before candidates, faults
  // and references are exported. Preserve all existing unique descriptions.
  const taken = new Set(), collisions = new Set();
  for (const { cid } of Object.values(page.paths)) {
    if (taken.has(cid)) collisions.add(cid);
    taken.add(cid);
  }
  for (const p of out) {
    if (!collisions.has(p.cid)) continue;
    do { p.cid += ' [path ' + p.id + ']'; } while (taken.has(p.cid));
    taken.add(p.cid);
  }
  page.level = level;
  return out;
}

function edgesOf(page) {
  const edges = [];
  const done = Object.values(page.paths).filter((p) => p.status !== 'pending');
  const ok = done.filter((p) => p.status === 'ok');
  const base = new Set(page.baseline);
  for (const b of page.buttons) {
    const runs = ok.filter((p) => p.button === b.id);
    const tried = done.filter((p) => p.button === b.id);
    const observed = new Map(); for (const p of runs) for (const u of p.fresh) if (!observed.has(u)) observed.set(u, p.id);
    const classOf = (u) => { const e = (b.edges || []).filter((x) => x.block === u); return e.some((x) => x.class === 'certain') ? 'certain' : e.some((x) => x.class === 'planned') ? 'planned' : e.length ? 'open' : null; };
    const needsOf1 = (u) => { const e = (b.edges || []).find((x) => x.block === u); return e ? e.needs : []; };
    for (const [u, via] of observed) edges.push({ type: b.type, button: b.id, label: b.label, block: u, predicted: b.predicted.includes(u), class: classOf(u), needs: needsOf1(u), status: 'confirmed', via });
    for (const u of b.predicted) {
      if (observed.has(u)) continue;
      const mine = (b.edges || []).filter((x) => x.block === u);
      // the edge counts as tested only when one of its own arrangements ran
      const ran = runs.filter((p) => mine.some((e) => JSON.stringify(e.variant) === p.variant || (e.class === 'open' && p.variant === JSON.stringify({ ...PLAIN, select: e.variant.select }))));
      const status = base.has(u) || runs.some((p) => p.shown.includes(u)) ? 'already on screen' : ran.length ? 'unconfirmed' : tried.length ? (runs.length ? 'arrangement not run' : 'button not clickable') : page.skipped && page.skipped[b.id] ? 'not needed' : 'button not reached';
      edges.push({ type: b.type, button: b.id, label: b.label, block: u, predicted: true, class: classOf(u), needs: needsOf1(u), status, via: ran.length ? ran[0].id : null });
    }
  }
  for (const p of ok) if (String(p.button).startsWith('confirm:')) for (const u of p.fresh) edges.push({ type: 'confirm box', button: p.button, label: p.labels[p.labels.length - 1], block: u, predicted: false, class: null, needs: [], status: 'confirmed', via: p.id });
  return edges;
}

function main() {
  const root = path.resolve(arg('root'));
  const pages = JSON.parse(arg('pages'));
  const marks = JSON.parse(fs.readFileSync(arg('inventory'), 'utf8'));
  const inv = marks.units;
  const stateFile = arg('state');
  const cap = Number(arg('max') ?? 0);
  if (!Number.isSafeInteger(cap) || cap < 0) throw new Error('--max must be a nonnegative integer');
  const max = cap === 0 ? Infinity : cap;
  const depth = Number(arg('depth')) || 4;
  let state = stateFile && fs.existsSync(stateFile) && arg('report') ? JSON.parse(fs.readFileSync(stateFile, 'utf8')) : null;
  if (!state) {
    // The source graph depends on the recording and static analysis only.
    // Runtime reachability must still be computed from the completed browser runs.
    const prepared = arg('prepared');
    if (prepared) {
      state = JSON.parse(fs.readFileSync(prepared, 'utf8'));
      if (JSON.stringify(state.inputs) !== JSON.stringify({ root, pages }))
        throw Error('Prepared graph does not match the selected project and routes');
      delete state.inputs;
    } else {
      state = { pages: {} };
      const flow = arg('flow') && fs.existsSync(arg('flow')) ? JSON.parse(fs.readFileSync(arg('flow'), 'utf8')) : null;
      const seedsOf = {};
      if (arg('run')) for (const d of fs.readdirSync(arg('run'))) { const rf = path.join(arg('run'), d, 'report.json'); const sf = path.join(arg('run'), d, 'seeds.json'); if (fs.existsSync(rf) && fs.existsSync(sf)) seedsOf[JSON.parse(fs.readFileSync(rf, 'utf8')).route] = JSON.parse(fs.readFileSync(sf, 'utf8')); }
      for (const [route, file] of Object.entries(pages)) {
        state.pages[route] = buildPage(root, route, file, inv, marks, flow, seedsOf[route]);
      }
      if (arg('prepare')) {
        fs.writeFileSync(arg('prepare'), JSON.stringify({ ...state, inputs: { root, pages } }), { mode: 0o600 });
        return;
      }
    }
    const baseline = JSON.parse(fs.readFileSync(arg('baseline'), 'utf8'));
    for (const route of Object.keys(pages)) {
      const pg = state.pages[route];
      pg.baseline = ((baseline.find((p) => p.route === route) || {}).baselineUnits || []);
      // what the data checklist already brought on screen, and by which change (so that a click can start from it)
      pg.dataShown = []; pg.byData = {};
      const defs = arg('data-candidates') && fs.existsSync(arg('data-candidates')) ? (JSON.parse(fs.readFileSync(arg('data-candidates'), 'utf8'))[route] || []) : [];
      for (const rf of (arg('data') || '').split(',').filter((x) => x && fs.existsSync(x))) {
        const rep = (JSON.parse(fs.readFileSync(rf, 'utf8')).find((p) => p.route === route) || {});
        for (const c of rep.candidates || []) for (const u of c.units || []) {
          if (pg.baseline.includes(u) || !pg.units.includes(u)) continue;
          if (!pg.dataShown.includes(u)) pg.dataShown.push(u);
          const def = defs.find((d) => `${d.source || 'ext'}:${d.id}` === c.id);
          if (def && !pg.byData[u] && !(def.actions || []).length) { const { id, source, kind, why, actions, expect, ...change } = def; pg.byData[u] = { id, change }; }
        }
      }
    }
  }
  if (arg('report')) { const rep = JSON.parse(fs.readFileSync(arg('report'), 'utf8')); for (const r of rep) if (state.pages[r.route]) ingest(state.pages[r.route], r, process.argv.includes('--retry-confirm-row')); }
  const out = {}; let n = 0;
  const summary = { level: 0, buttons: 0, paths: 0, clicked: 0, notClickable: 0, predicted: 0, confirmedPredicted: 0, unconfirmed: 0, notTested: 0, alreadyShown: 0, confirmedNotPredicted: 0, blocksReached: 0, longestPath: 0, buttonsNotClicked: 0, dropped: 0, byClass: {} };
  for (const [route, page] of Object.entries(state.pages)) {
    const cands = nextLevel(page, inv, max, depth, process.argv.includes('--click-all'), process.argv.includes('--retry-confirm-row'));
    out[route] = cands.map((p) => ({ id: p.cid, source: 'click', kind: 'click', why: `click path from the block graph, level ${p.level}: ${p.labels.join(' > ')}`, ...(p.change || {}), actions: p.actions, ...(p.respond.length ? { respond: p.respond } : {}) }));
    n += cands.length;
    page.edges = edgesOf(page);
    const done = Object.values(page.paths).filter((p) => p.status !== 'pending');
    summary.level = Math.max(summary.level, page.level); summary.buttons += page.buttons.length; summary.paths += done.length;
    summary.clicked += done.filter((p) => p.status === 'ok').length; summary.notClickable += done.filter((p) => p.status !== 'ok').length;
    const pred = page.edges.filter((e) => e.predicted);
    summary.predicted += pred.length; summary.confirmedPredicted += pred.filter((e) => e.status === 'confirmed').length;
    summary.unconfirmed += pred.filter((e) => e.status === 'unconfirmed').length; summary.notTested += pred.filter((e) => /^(button|arrangement|not needed)/.test(e.status)).length;
    summary.alreadyShown += pred.filter((e) => e.status === 'already on screen').length;
    summary.buttonsNotClicked += Object.keys(page.skipped || {}).filter((id) => !done.some((p) => p.button === id)).length;
    summary.dropped += page.buttons.reduce((n, b) => n + (b.dropped || []).length, 0);
    for (const e of pred) { if (e.status === 'already on screen') continue; const c = summary.byClass[e.class || 'none'] = summary.byClass[e.class || 'none'] || { edges: 0, confirmed: 0, unconfirmed: 0 }; c.edges += 1; if (e.status === 'confirmed') c.confirmed += 1; if (e.status === 'unconfirmed') c.unconfirmed += 1; }
    summary.confirmedNotPredicted += page.edges.filter((e) => !e.predicted && e.status === 'confirmed').length;
    summary.blocksReached += Object.keys(page.reach).length;
    summary.longestPath = Math.max(summary.longestPath, ...done.filter((p) => p.status === 'ok' && p.fresh.length).map((p) => p.labels.length), 0);
  }
  state.summary = summary;
  fs.writeFileSync(stateFile, JSON.stringify(state, null, 1) + '\n');
  fs.writeFileSync(arg('out'), JSON.stringify(out, null, 1) + '\n');
  const cls = Object.entries(summary.byClass).map(([k, c]) => `${k} ${c.confirmed}/${c.edges}`).join(', ');
  console.log(`level ${summary.level}: ${n} click paths to run | so far: ${summary.clicked} clicked, ${summary.notClickable} not clickable, ${summary.buttonsNotClicked} buttons not clicked (nothing new expected), ${summary.blocksReached} blocks reached; predicted edges ${summary.predicted} (confirmed ${summary.confirmedPredicted}, unconfirmed ${summary.unconfirmed}, not tested ${summary.notTested}, already on screen ${summary.alreadyShown}); confirmed by class: ${cls || '-'}; dropped as impossible ${summary.dropped}; edges found only by running ${summary.confirmedNotPredicted}`);
}

module.exports = { ingest, buildPage, readPaths, nextLevel, edgesOf, needsOf, contextOf };
if (require.main === module) main();
