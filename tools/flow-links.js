#!/usr/bin/env node
'use strict';

// Flow links: which field of which API response ends up in which template decision.
// The chain is cut into three segments, each handled by the means that is reliable for it:
//   script    response of an API call -> variable of a component      (this file: syntax-tree tracking)
//   seam      component variable -> name used in the template         (framework rule: same name)
//   template  name in the template -> condition / loop / text         (points.js, component-graph.js)
// Script segment, recognised forms:
//   api function   a function whose body calls a request helper with a URL  (request({url}), http.get('/x'), ...)
//   response       `const {data} = await api()`, `x = await api()`, `api().then(res => ...)`
//   aliases        `const d = res.data`, destructuring, `a || []`, `.map/.filter/...`, wrapper calls
//   target         `this.list = ...`, `list.value = ...`, `state.total = ...`, `list.push(...x)`
//   composable     `const {dataList} = useX()` inherits the targets of the same name in useX's file
//   api as value   `useTable({ request: UserAPI.getPage })`: inside useTable the call `request(...)` is a call of a
//                  parameter. Which parameter (and which member of it) is read from the bindings of @babel/traverse;
//                  the call sites of useTable are the references of its binding (and of the imports that resolve to
//                  it). Each call site supplies the endpoint, and the variables it takes from the result get the links.
// Seam between components: `<Child :rows="tableData">` gives the child's prop `rows` the links of `tableData`.
// A link is "verified" when its field path exists in the recorded response of that endpoint.
// What is not recognised stays "not linked" (not known, not ruled out).
//
// Usage: node flow-links.js --root <repo> --graph <graph.json from component-graph.js>
//                           --run <dir with <page>/seeds.json + report.json> --out flow.json

const fs = require('fs');
const path = require('path');
const { parse: parseSfc } = require('@vue/compiler-sfc');
const babel = require('@babel/parser');
const traverse = require('@babel/traverse').default;
const { pointsOfFile } = require('./points');
const { createProject } = require('./script-ast');

function arg(name) { const a = process.argv; const i = a.indexOf(`--${name}`); return i >= 0 ? a[i + 1] : null; }
const HTTP = new Set(['get', 'post', 'put', 'delete', 'patch', 'head']);
const ARRAY_SAME = new Set(['map', 'filter', 'slice', 'concat', 'sort', 'reverse', 'flat', 'splice']);
const ARRAY_EACH = new Set(['forEach', 'map', 'filter', 'find', 'some', 'every', 'findIndex']);
const SKIP = new Set(['loc', 'start', 'end', 'extra', 'range', 'leadingComments', 'trailingComments', 'innerComments']);

function listSrc(root, dir, out = []) {
  const abs = path.join(root, dir);
  if (!fs.existsSync(abs)) return out;
  for (const e of fs.readdirSync(abs, { withFileTypes: true })) {
    if (e.name === 'node_modules' || e.name.startsWith('.')) continue;
    const rel = path.join(dir, e.name);
    if (e.isDirectory()) listSrc(root, rel, out); else if (/\.(vue|ts|tsx|js|jsx)$/.test(e.name) && !/\.d\.ts$/.test(e.name)) out.push(rel);
  }
  return out;
}
function scriptsOf(file, source) {
  if (!file.endsWith('.vue')) return [source];
  try { const d = parseSfc(source, { filename: file }).descriptor; return [d.script, d.scriptSetup].filter(Boolean).map((s) => s.content); } catch (e) { return []; }
}
function parseJs(code) {
  try { return babel.parse(code, { sourceType: 'module', errorRecovery: true, plugins: ['typescript', 'jsx', 'decorators-legacy'] }).program; } catch (e) { return null; }
}
function walk(node, fn, anc = []) {
  if (!node || typeof node.type !== 'string') return;
  if (fn(node, anc) === false) return;
  anc.push(node);
  for (const k of Object.keys(node)) {
    if (SKIP.has(k)) continue;
    const v = node[k];
    if (Array.isArray(v)) for (const x of v) walk(x, fn, anc); else if (v && typeof v === 'object') walk(v, fn, anc);
  }
  anc.pop();
}
const isFn = (n) => n && /^(FunctionDeclaration|FunctionExpression|ArrowFunctionExpression|ObjectMethod|ClassMethod)$/.test(n.type);
const keyName = (k) => (k ? (k.type === 'Identifier' ? k.name : k.type === 'StringLiteral' ? k.value : null) : null);
function strOf(n) {
  if (!n) return null;
  if (typeof n.$str === 'string') return n.$str; // resolved through the bindings (pass 1b)
  if (n.type === 'StringLiteral') return n.value;
  if (n.type === 'TemplateLiteral') return n.quasis.map((q) => q.value.cooked).join('{}');
  if (n.type === 'BinaryExpression' && n.operator === '+') { const l = strOf(n.left); return l == null ? null : `${l}{}`; }
  return null;
}
// a call that names a URL: { method, url } or null
function urlCall(call) {
  const callee = call.callee;
  let method = null;
  if (callee.type === 'MemberExpression' && callee.property.type === 'Identifier' && HTTP.has(callee.property.name.toLowerCase())) method = callee.property.name.toUpperCase();
  const args = call.arguments;
  for (let i = 0; i < Math.min(args.length, 2); i += 1) {
    const a = args[i]; const s = strOf(a);
    if (s != null) {
      if (HTTP.has(s.toLowerCase())) { method = s.toUpperCase(); continue; }
      if (/^(\{\})?(\/|\.\/|https?:)/.test(s)) return { method: method || 'GET', url: s, guessedMethod: !method };
    } else if (a.type === 'ObjectExpression') {
      let url = null; let m = null;
      for (const p of a.properties) { const k = keyName(p.key); if (k === 'url') url = strOf(p.value); if (k === 'method') m = strOf(p.value); }
      if (url != null && /\//.test(url)) return { method: (m || method || 'GET').toUpperCase(), url, guessedMethod: !(m || method) };
    }
  }
  return null;
}
// name of the function that encloses a node (nearest one that has a name)
function fnNameOf(anc) {
  for (let i = anc.length - 1; i >= 0; i -= 1) {
    const n = anc[i];
    if (!isFn(n)) continue;
    if (n.id) return n.id.name;
    if (n.key) return keyName(n.key);
    const p = anc[i - 1];
    if (p && p.type === 'VariableDeclarator' && p.id.type === 'Identifier') return p.id.name;
    if (p && (p.type === 'ObjectProperty' || p.type === 'ClassProperty')) return keyName(p.key);
    if (p && p.type === 'AssignmentExpression' && p.left.type === 'Identifier') return p.left.name;
  }
  return null;
}
const add = (p, k) => (p ? `${p}.${k}` : k);

function main() {
  const root = path.resolve(arg('root'));
  const graph = process.argv.includes('--source-only') ? { components: {} } : JSON.parse(fs.readFileSync(arg('graph'), 'utf8'));
  const run = arg('run') ? path.resolve(arg('run')) : null;
  const files = listSrc(root, 'src');
  const exists = new Set(files);
  // the source file an import stands for (resolved by TypeScript, see language-service.js)
  const resolveModule = require('./language-service').createModuleResolver(root);
  const resolveImport = (from, spec) => { const f = resolveModule(from, spec); return f && exists.has(f) ? f : null; };

  // ---- pass 1: parse, imports, facts of each file -------------------------------------------
  const info = {};
  for (const f of files) {
    const source = fs.readFileSync(path.join(root, f), 'utf8');
    const progs = scriptsOf(f, source).map(parseJs).filter(Boolean);
    const imports = {}; const props = new Set(); const computed = new Set(); const declared = new Set();
    for (const prog of progs) {
      for (const st of prog.body) {
        if (st.type === 'ImportDeclaration') { const to = resolveImport(f, st.source.value); for (const s of st.specifiers) imports[s.local.name] = { file: to, spec: st.source.value, imported: s.type === 'ImportSpecifier' ? keyName(s.imported) : s.type === 'ImportDefaultSpecifier' ? 'default' : '*' }; }
        const decl = st.type === 'ExportNamedDeclaration' && st.declaration ? st.declaration : st;
        if (decl.type === 'VariableDeclaration') for (const d of decl.declarations) walk(d.id, (m, anc) => { if (m.type === 'Identifier' && !(anc.length && anc[anc.length - 1].type === 'ObjectProperty' && anc[anc.length - 1].key === m && anc[anc.length - 1].value !== m)) declared.add(m.name); });
        if (decl.type === 'FunctionDeclaration' && decl.id) declared.add(decl.id.name);
      }
      walk(prog, (n) => {
        if (n.type === 'ObjectProperty' || n.type === 'ObjectMethod') {
          const k = keyName(n.key);
          if (k === 'props' && n.value) { if (n.value.type === 'ObjectExpression') for (const p of n.value.properties) { const x = keyName(p.key); if (x) props.add(x); } if (n.value.type === 'ArrayExpression') for (const e of n.value.elements) if (e && e.type === 'StringLiteral') props.add(e.value); }
          if (k === 'computed' && n.value && n.value.type === 'ObjectExpression') for (const p of n.value.properties) { const x = keyName(p.key); if (x) computed.add(x); if (p.type === 'SpreadElement') walk(p, (m) => { if (m.type === 'StringLiteral') computed.add(m.value); if (m.type === 'ObjectProperty') { const y = keyName(m.key); if (y) computed.add(y); } }); }
          if (k === 'data' || k === 'methods' || k === 'setup') walk(n, (m) => { if (m.type === 'ReturnStatement' && m.argument && m.argument.type === 'ObjectExpression') for (const p of m.argument.properties) { const x = keyName(p.key); if (x) declared.add(x); } if (k === 'methods' && (m.type === 'ObjectMethod' || m.type === 'ObjectProperty')) { const x = keyName(m.key); if (x) declared.add(x); } });
        }
        if (n.type === 'CallExpression' && n.callee.type === 'Identifier' && n.callee.name === 'defineProps') {
          const a = n.arguments[0];
          if (a && a.type === 'ObjectExpression') for (const p of a.properties) { const x = keyName(p.key); if (x) props.add(x); }
          const t = n.typeParameters && n.typeParameters.params[0];
          if (t && t.type === 'TSTypeLiteral') for (const m of t.members) { const x = keyName(m.key); if (x) props.add(x); }
        }
        if (n.type === 'VariableDeclarator' && n.id.type === 'Identifier' && n.init && n.init.type === 'CallExpression' && n.init.callee.type === 'Identifier' && n.init.callee.name === 'computed') computed.add(n.id.name);
      });
    }
    info[f] = { progs, imports, props, computed, declared, api: {}, links: [], fromHook: {}, columnFields: {}, requestParams: {} };
  }

  // ---- pass 1b: URL texts that are built from constants ------------------------------------
  // `url: USER_BASE_URL`, `${BASE}/${id}/form`, BASE + '/page': the constant parts are computed by the evaluator of
  // @babel/traverse (it follows const bindings); a part that is not constant becomes {}.
  // A variable is identified by its binding, so two variables with the same name in different scopes stay apart.
  // A name without a binding (a global, an auto-import) is identified by its spelling.
  const bindingOf = new WeakMap();
  const keyOf = (id) => (process.env.FLOW_BY_NAME ? id.name : bindingOf.get(id) || id.name);
  // string constants a file exports (`export const PORT1 = '/api'`), for URLs that are put together across files
  const constsOf = (file) => {
    const i = info[file]; if (!i) return {};
    if (!i.consts) { i.consts = {}; for (const prog of i.progs) for (const st of prog.body) { const d = st.type === 'ExportNamedDeclaration' && st.declaration ? st.declaration : st; if (d.type === 'VariableDeclaration') for (const x of d.declarations) if (x.id.type === 'Identifier' && x.init && x.init.type === 'StringLiteral') i.consts[x.id.name] = x.init.value; } }
    return i.consts;
  };
  let current = null; // the file being traversed
  const textOf = (p) => {
    if (!p || !p.node) return null;
    const ev = p.evaluate();
    if (ev.confident && typeof ev.value === 'string') return ev.value;
    if (p.isIdentifier()) { const b = p.scope.getBinding(p.node.name); const im = b && b.kind === 'module' ? info[current].imports[p.node.name] : null; const v = im && im.file ? constsOf(im.file)[im.imported] : undefined; return typeof v === 'string' ? v : null; }
    if (p.isTemplateLiteral()) { const ex = p.get('expressions'); return p.node.quasis.map((q, i) => q.value.cooked + (i < ex.length ? (() => { const e = ex[i].evaluate(); if (e.confident && (typeof e.value === 'string' || typeof e.value === 'number')) return String(e.value); const t = textOf(ex[i]); return t == null ? '{}' : t; })() : '')).join(''); }
    if (p.isBinaryExpression({ operator: '+' })) {
      const l = textOf(p.get('left')); const r = textOf(p.get('right'));
      if (l == null) return r != null && r.startsWith('/') ? `{}${r}` : null; // PREFIX + '/user/list' with a prefix that is not a constant
      return l + (r == null ? '{}' : r);
    }
    return null;
  };
  for (const f of files) for (const prog of info[f].progs) {
    current = f;
    try {
      traverse({ type: 'File', program: prog }, {
        // every occurrence of a name -> the declaration it refers to (the def-use information of @babel/traverse)
        Identifier(p) {
          const par = p.parent;
          if ((/MemberExpression$/.test(par.type) && par.property === p.node && !par.computed) || ((par.type === 'ObjectProperty' || par.type === 'ObjectMethod') && par.key === p.node && !par.computed && par.value !== p.node)) return;
          const b = p.scope.getBinding(p.node.name); if (b) bindingOf.set(p.node, b);
        },
        'CallExpression|OptionalCallExpression'(p) {
          p.get('arguments').slice(0, 2).forEach((a) => {
            const note = (x) => { if (x.isStringLiteral()) return; const t = textOf(x); if (t != null) x.node.$str = t; };
            if (a.isObjectExpression()) a.get('properties').forEach((q) => { if (q.isObjectProperty() && ['url', 'method'].includes(keyName(q.node.key))) note(q.get('value')); });
            else if (a.isIdentifier() || a.isTemplateLiteral() || a.isBinaryExpression() || a.isMemberExpression()) note(a);
          });
        },
      });
    } catch (e) { info[f].scopeError = String(e.message).slice(0, 120); if (process.env.DBG) console.error('scope error (1b)', f, info[f].scopeError); }
  }

  // ---- pass 2: api functions (name -> endpoint), then wrappers that return an api call ------
  for (const f of files) for (const prog of info[f].progs) walk(prog, (n, anc) => {
    if (n.type !== 'CallExpression') return;
    const u = urlCall(n); if (!u) return;
    n.$endpoint = u;
    const name = fnNameOf(anc); if (name && !info[f].api[name]) info[f].api[name] = u;
  });
  const endpointOfCall = (f, call) => {
    if (call.$endpoint) return call.$endpoint;
    const c = call.callee;
    if (c.type === 'Identifier') { const im = info[f].imports[c.name]; if (im && im.file && info[im.file]) return info[im.file].api[im.imported] || null; return info[f].api[c.name] && !call.$self ? info[f].api[c.name] : null; }
    if (c.type === 'MemberExpression' && c.object.type === 'Identifier' && c.property.type === 'Identifier') { const im = info[f].imports[c.object.name]; if (im && im.file && info[im.file]) return info[im.file].api[c.property.name] || null; }
    return null;
  };
  // ---- pass 2b: calls of a function that was handed in as a parameter (the endpoint is decided by the caller) ----
  const project = createProject(root);
  const bareOf = (n) => { let x = n; while (x && /^(TSNonNullExpression|TSAsExpression|TSSatisfiesExpression|ParenthesizedExpression|AwaitExpression)$/.test(x.type)) x = x.expression || x.argument; return x; };
  const chainOf = (node) => { const rest = []; let n = bareOf(node); while (n && /MemberExpression$/.test(n.type)) { if (n.computed) return null; rest.unshift(n.property.name); n = bareOf(n.object); } return n && n.type === 'Identifier' ? { root: n.name, rest } : null; };
  // key path of an identifier inside a destructuring pattern: { a: { b } } -> ['a', 'b'] for b
  const keysIn = (pat, id) => {
    if (pat === id) return [];
    if (pat.type === 'AssignmentPattern') return keysIn(pat.left, id);
    if (pat.type === 'ObjectPattern') for (const q of pat.properties) { if (q.type !== 'ObjectProperty') continue; const k = keyName(q.key); const r = k ? keysIn(q.value, id) : null; if (r) return [k, ...r]; }
    return null;
  };
  // where a name comes from, read from its binding: parameter <index> of function F, member path <keys>
  const paramOrigin = (binding, rest, hops = 0) => {
    if (!binding || hops > 3) return null;
    if (binding.kind === 'param') {
      const F = binding.scope.path; if (!F.isFunction()) return null;
      for (let i = 0; i < F.node.params.length; i += 1) { const keys = keysIn(F.node.params[i], binding.identifier); if (keys) return { F, index: i, keys: [...keys, ...rest] }; }
      return null;
    }
    // const props = defineProps<...>()   /   const { requestApi } = withDefaults(defineProps<...>(), {...})
    if (binding.path.isVariableDeclarator() && binding.path.node.init) {
      let init = bareOf(binding.path.node.init);
      if (init.type === 'CallExpression' && init.callee.type === 'Identifier' && init.callee.name === 'withDefaults') init = bareOf(init.arguments[0]);
      if (init && init.type === 'CallExpression' && init.callee.type === 'Identifier' && init.callee.name === 'defineProps') {
        const keys = [...(keysIn(binding.path.node.id, binding.identifier) || []), ...rest];
        return keys.length ? { prop: keys[0], keys: keys.slice(1) } : null;
      }
    }
    // const { request } = options   /   const req = options.request
    if (binding.path.isVariableDeclarator() && binding.constant && binding.path.node.init) {
      const keys = keysIn(binding.path.node.id, binding.identifier); const src = chainOf(binding.path.node.init);
      if (keys && src) return paramOrigin(binding.path.scope.getBinding(src.root), [...src.rest, ...keys, ...rest], hops + 1);
    }
    return null;
  };
  const nameOfFunction = (F) => {
    if (F.node.type === 'FunctionDeclaration' && F.node.id) return { name: F.node.id.name, binding: F.parentPath.scope.getBinding(F.node.id.name) };
    const d = F.parentPath; if (d.isVariableDeclarator() && d.node.id.type === 'Identifier') return { name: d.node.id.name, binding: d.scope.getBinding(d.node.id.name) };
    return null;
  };
  const handedIn = []; const scopes = {}; const propEps = [];
  // a function received as a property of the component: the parent that uses the component decides the endpoint
  const propEp = (f, prop, keys) => {
    let ep = propEps.find((x) => x.file === f && x.prop === prop && x.keys.join('.') === keys.join('.'));
    if (!ep) { ep = { handedIn: true, file: f, prop, keys, method: 'GET', url: `(property ${prop}${keys.length ? '.' + keys.join('.') : ''} of ${f})` }; propEps.push(ep); }
    return ep;
  };
  // this.load(...) in an Options API component whose props declare `load`
  const thisProp = (f, node) => { const seg = []; let n = bareOf(node); while (n && /MemberExpression$/.test(n.type)) { if (n.computed) return null; seg.unshift(n.property.name); n = bareOf(n.object); } return n && n.type === 'ThisExpression' && seg.length && info[f].props.has(seg[0]) ? { prop: seg[0], keys: seg.slice(1) } : null; };
  const originOfValue = (f, node, scope) => { const t = thisProp(f, node); if (t) return t; const c = chainOf(node); return c ? paramOrigin(scope.getBinding(c.root), c.rest) : null; };
  for (const f of files) for (const prog of info[f].progs) {
    try {
      traverse({ type: 'File', program: prog }, {
        Program(p) { (scopes[f] = scopes[f] || []).push(p); },
        'CallExpression|OptionalCallExpression'(p) {
          if (p.node.$endpoint) return;
          const o = originOfValue(f, p.node.callee, p.scope); if (!o) return;
          if (o.prop) { p.node.$endpoint = propEp(f, o.prop, o.keys); return; }
          const fn = nameOfFunction(o.F); if (!fn || !fn.binding) return;
          let ep = handedIn.find((x) => x.binding === fn.binding && x.index === o.index && x.keys.join('.') === o.keys.join('.'));
          if (!ep) { ep = { handedIn: true, file: f, name: fn.name, line: o.F.node.loc.start.line, binding: fn.binding, index: o.index, keys: o.keys, method: 'GET', url: `(parameter ${o.index}${o.keys.length ? '.' + o.keys.join('.') : ''} of ${fn.name})` }; handedIn.push(ep); }
          p.node.$endpoint = ep;
        },
      });
    } catch (e) { info[f].scopeError = String(e.message).slice(0, 120); if (process.env.DBG) console.error("scope error", f, info[f].scopeError); }
  }
  for (let round = 0; round < 2; round += 1) for (const f of files) for (const prog of info[f].progs) walk(prog, (n, anc) => {
    if (n.type !== 'CallExpression' || n.$endpoint) return;
    let up = anc.length - 1; while (up >= 0 && /^(AwaitExpression|TSAsExpression|TSNonNullExpression|ParenthesizedExpression)$/.test(anc[up].type)) up -= 1;
    const parent = anc[up]; const inner = anc[up + 1] || n;
    const returned = parent && (parent.type === 'ReturnStatement' || (parent.type === 'ArrowFunctionExpression' && parent.body === inner));
    if (!returned) return;
    const name = fnNameOf(anc); if (!name || info[f].api[name]) return;
    const self = n.callee.type === 'Identifier' && n.callee.name === name;
    const ep = self ? null : endpointOfCall(f, n);
    if (ep) info[f].api[name] = ep;
  });

  // ---- pass 3: from each api call, follow the response to the variables it is stored in ----
  const targetName = (left) => {
    const seg = [];
    let n = left;
    while (n && (n.type === 'MemberExpression' || n.type === 'OptionalMemberExpression')) { if (n.computed) return null; seg.unshift(n.property.name); n = n.object; }
    if (!n) return null;
    if (n.type === 'Identifier') seg.unshift(n.name); else if (n.type !== 'ThisExpression') return null;
    if (seg.length > 1 && seg[seg.length - 1] === 'value') seg.pop();
    if (seg[0] === 'state' && seg.length > 1) seg.shift();
    return seg.join('.') || null;
  };
  function follow(f, scope, env, ep, onEvent) {
    const resolve = (e) => {
      if (!e) return null;
      switch (e.type) {
        case 'Identifier': return env.has(keyOf(e)) ? env.get(keyOf(e)) : null;
        case 'MemberExpression': case 'OptionalMemberExpression': {
          const b = resolve(e.object); if (!b) return null;
          if (e.computed) return e.property.type === 'NumericLiteral' ? { path: `${b.path}[]`, derived: b.derived } : null;
          if (e.property.name === 'value' && b.ref) return b;
          return { path: add(b.path, e.property.name), derived: b.derived };
        }
        case 'AwaitExpression': case 'TSAsExpression': case 'TSNonNullExpression': case 'ParenthesizedExpression': case 'TSSatisfiesExpression': return resolve(e.argument || e.expression);
        case 'LogicalExpression': return resolve(e.left) || resolve(e.right);
        case 'ConditionalExpression': return resolve(e.consequent) || resolve(e.alternate);
        case 'ArrayExpression': { for (const x of e.elements) if (x && x.type === 'SpreadElement') { const r = resolve(x.argument); if (r) return { path: r.path, derived: true }; } return null; }
        case 'CallExpression': case 'OptionalCallExpression': {
          const c = e.callee;
          if ((c.type === 'MemberExpression' || c.type === 'OptionalMemberExpression') && c.property.type === 'Identifier' && ARRAY_SAME.has(c.property.name)) { const r = resolve(c.object); if (r) return { path: r.path, derived: true }; }
          for (const a of e.arguments) { const r = resolve(a.type === 'SpreadElement' ? a.argument : a); if (r) return { path: r.path, derived: true }; }
          return null;
        }
        case 'ObjectExpression': { for (const x of e.properties) if (x.type === 'SpreadElement') { const r = resolve(x.argument); if (r) return { path: r.path, derived: true }; } return null; }
        default: return null;
      }
    };
    const bind = (pat, base) => {
      if (!pat) return;
      if (pat.type === 'Identifier') env.set(keyOf(pat), base);
      else if (pat.type === 'AssignmentPattern') bind(pat.left, base);
      else if (pat.type === 'ObjectPattern') for (const p of pat.properties) if (p.type === 'ObjectProperty') { const k = keyName(p.key); if (k) bind(p.value, { path: add(base.path, k), derived: base.derived }); }
    };
    const link = (target, r, line) => { if (target) info[f].links.push({ target, endpoint: ep, path: r.path, derived: !!r.derived, line, onEvent }); };
    walk(scope, (n) => {
      if (n.type === 'VariableDeclarator' && n.init) { const r = resolve(n.init); if (r) bind(n.id, r); }
      if (n.type === 'AssignmentExpression' && n.operator === '=') {
        const r = resolve(n.right);
        if (r) { if (n.left.type === 'Identifier') env.set(keyOf(n.left), r); link(targetName(n.left), r, n.loc && n.loc.start.line); }
      }
      if (n.type === 'CallExpression' && (n.callee.type === 'MemberExpression' || n.callee.type === 'OptionalMemberExpression') && n.callee.property.type === 'Identifier') {
        const m = n.callee.property.name;
        if (m === 'push' || m === 'unshift') for (const a of n.arguments) { const r = resolve(a.type === 'SpreadElement' ? a.argument : a); if (r) link(targetName(n.callee.object), { path: r.path, derived: true }, n.loc && n.loc.start.line); }
        if (ARRAY_EACH.has(m) && isFn(n.arguments[0]) && n.arguments[0].params[0]) { const r = resolve(n.callee.object); if (r) bind(n.arguments[0].params[0], { path: `${r.path}[]`, derived: r.derived }); }
      }
    });
  }
  for (const f of files) for (const prog of info[f].progs) walk(prog, (n, anc) => {
    if (n.type !== 'CallExpression') return;
    const ep = endpointOfCall(f, n); if (!ep) return;
    // variables sent with the request are inputs of the endpoint, not something it returns
    for (const a of n.arguments) walk(a, (m, an) => {
      const par = an[an.length - 1];
      if (m.type === 'Identifier' && !(par && /MemberExpression$/.test(par.type) && par.property === m && !par.computed) && !(par && par.type === 'ObjectProperty' && par.key === m && !par.shorthand)) info[f].requestParams[m.name] = ep;
      if (/MemberExpression$/.test(m.type) && m.object.type === 'ThisExpression' && !m.computed) info[f].requestParams[m.property.name] = ep;
    });
    // climb through await / as / parentheses
    let i = anc.length - 1; let cur = n;
    while (i >= 0 && /^(AwaitExpression|TSAsExpression|TSNonNullExpression|ParenthesizedExpression)$/.test(anc[i].type)) { cur = anc[i]; i -= 1; }
    const parent = anc[i];
    const enclosing = () => { for (let k = i; k >= 0; k -= 1) if (isFn(anc[k])) return anc[k]; return prog; };
    const root0 = { path: '', derived: false };
    if (parent && parent.type === 'VariableDeclarator' && parent.init === cur && cur !== n) {
      const env = new Map(); const scope = enclosing();
      // bind the declared names, then follow the rest of the function
      const bindTop = (pat, base) => { if (pat.type === 'Identifier') env.set(keyOf(pat), base); else if (pat.type === 'ObjectPattern') for (const p of pat.properties) if (p.type === 'ObjectProperty') { const k = keyName(p.key); if (k) bindTop(p.value.type === 'AssignmentPattern' ? p.value.left : p.value, { path: add(base.path, k), derived: false }); } };
      bindTop(parent.id, root0);
      follow(f, scope, env, ep);
    } else if (parent && parent.type === 'AssignmentExpression' && parent.right === cur && cur !== n) {
      const env = new Map(); const t = targetName(parent.left);
      if (parent.left.type === 'Identifier') env.set(keyOf(parent.left), root0);
      if (t) info[f].links.push({ target: t, endpoint: ep, path: '', derived: false, line: n.loc && n.loc.start.line });
      follow(f, enclosing(), env, ep);
    } else if (parent && (parent.type === 'MemberExpression' || parent.type === 'OptionalMemberExpression') && parent.object === n && parent.property.name === 'then') {
      const thenCall = anc[i - 1]; const cb = thenCall && thenCall.arguments && thenCall.arguments[0];
      if (isFn(cb) && cb.params[0]) {
        const env = new Map();
        const bindTop = (pat, base) => { if (pat.type === 'Identifier') env.set(keyOf(pat), base); else if (pat.type === 'ObjectPattern') for (const p of pat.properties) if (p.type === 'ObjectProperty') { const k = keyName(p.key); if (k) bindTop(p.value.type === 'AssignmentPattern' ? p.value.left : p.value, { path: add(base.path, k), derived: false }); } };
        bindTop(cb.params[0], root0);
        follow(f, cb.body, env, ep);
      }
    }
  });

  // ---- pass 3b: each call site of such a function supplies the endpoint ----
  const endpointOfValue = (g, v0) => {
    const v = bareOf(v0); if (!v) return null;
    if (v.type === 'Identifier' || /MemberExpression$/.test(v.type)) { const ep = endpointOfCall(g, { callee: v }); return ep && !ep.handedIn ? { ep, prefix: '' } : null; }
    // (page) => listUser({ ...query, ...page })   /   p => getList(p).then(res => res.result)
    if (isFn(v)) { let found = null; walk(v.body, (m) => { if (!found && m.type === 'CallExpression') { const ep = endpointOfCall(g, m); if (ep && !ep.handedIn) found = ep; } }); return found ? { ep: found, prefix: '' } : null; }
    return null;
  };
  const argValue = (callPath, ep) => {
    let v = callPath.node.arguments[ep.index];
    for (const k of ep.keys) {
      v = bareOf(v); if (!v) return null;
      // an options object kept in a variable: read its declaration through the binding
      if (v.type === 'Identifier') { const b = callPath.scope.getBinding(v.name); v = b && b.constant && b.path.isVariableDeclarator() ? bareOf(b.path.node.init) : null; if (!v) return null; }
      if (v.type !== 'ObjectExpression') return null;
      const q = v.properties.find((x) => (x.type === 'ObjectProperty' || x.type === 'ObjectMethod') && keyName(x.key) === k);
      if (!q) return null;
      v = q.type === 'ObjectMethod' ? q : q.value;
    }
    return v;
  };
  if (process.env.DBG) console.error('handedIn', handedIn.map((e) => `${e.file}:${e.name}#${e.index}.${e.keys.join('.')} links=${info[e.file].links.filter((l) => l.endpoint === e).map((l) => l.target + '<-' + l.path).join(',')}`));
  for (let at = 0; at < handedIn.length && at < 500; at += 1) {
    const ep = handedIn[at];
    const pending = ep.pending || info[ep.file].links.filter((l) => l.endpoint === ep);
    if (!pending.length) continue;
    // call sites: the references of the function's own binding, and of every import that resolves to it
    const sites = [];
    const take = (g, refs) => refs.forEach((r) => { const call = r.parentPath; if (call && (call.isCallExpression() || call.isOptionalCallExpression()) && call.node.callee === r.node) sites.push([g, call]); });
    take(ep.file, ep.binding.referencePaths);
    for (const g of files) {
      if (g === ep.file) continue;
      for (const [local, im] of Object.entries(info[g].imports)) {
        if (!im.spec || im.imported === '*') continue;
        const fn = project.follow(g, { kind: 'import', source: im.spec, imported: im.imported });
        if (!fn || fn.file !== ep.file || fn.name !== ep.name) continue;
        for (const sp of scopes[g] || []) { const b = sp.scope.getBinding(local); if (b) take(g, b.referencePaths); }
      }
    }
    if (process.env.DBG) console.error(' sites', ep.name, sites.map(([g, c]) => `${g}:${c.node.loc.start.line} ep=${JSON.stringify((endpointOfValue(g, argValue(c, ep)) || {}).ep || null)}`));
    for (const [g, call] of sites) {
      const value = argValue(call, ep);
      let got = endpointOfValue(g, value);
      if (!got) {
        // the caller only passes on what it received itself
        const first = call.node.arguments[ep.index];
        const o = value ? originOfValue(g, value, call.scope) : null;
        const o0 = !o && first ? originOfValue(g, first, call.scope) : null;
        // ... as a property of its component: useTable(props.requestApi)
        if (o && o.prop) got = { ep: propEp(g, o.prop, o.keys), prefix: '' };
        else if (o0 && o0.prop) got = { ep: propEp(g, o0.prop, [...o0.keys, ...ep.keys]), prefix: '' };
        // ... as its own parameter, and hands the result back unchanged: function useTable(config) { return useTableImpl(config) }
        const op = o && o.F ? { ...o } : o0 && o0.F ? { ...o0, keys: [...o0.keys, ...ep.keys] } : null;
        const back = call.parentPath.isReturnStatement() || (call.parentPath.isArrowFunctionExpression() && call.parentPath.node.body === call.node);
        if (!got && op && back) {
          const fn = nameOfFunction(op.F);
          if (fn && fn.binding && !handedIn.some((x) => x.binding === fn.binding && x.index === op.index && x.keys.join('.') === op.keys.join('.'))) handedIn.push({ handedIn: true, file: g, name: fn.name, binding: fn.binding, index: op.index, keys: op.keys, pending, method: 'GET', url: `(parameter ${op.index} of ${fn.name})` });
        }
      }
      if (!got) continue;
      // what the caller takes from the result: const { list, total: count } = useTable(...)   /   const table = useTable(...)
      const d = call.parentPath; if (!d.isVariableDeclarator() || d.node.init !== call.node) continue;
      const taken = [];
      if (d.node.id.type === 'ObjectPattern') for (const q of d.node.id.properties) { if (q.type !== 'ObjectProperty') continue; const k = keyName(q.key); const v = q.value.type === 'AssignmentPattern' ? q.value.left : q.value; if (k && v.type === 'Identifier') taken.push([k, v.name]); }
      else if (d.node.id.type === 'Identifier') taken.push([null, d.node.id.name]);
      for (const [key, local] of taken) {
        if (key) info[g].fromHook[local] = { file: ep.file, key };
        for (const l of pending) {
          if (key === null) info[g].links.push({ ...l, endpoint: got.ep, target: `${local}.${l.target}`, via: ep.file, handedIn: ep.name });
          else if (l.target === key || l.target.startsWith(`${key}.`)) info[g].links.push({ ...l, endpoint: got.ep, target: local + l.target.slice(key.length), via: ep.file, handedIn: ep.name });
        }
      }
    }
  }
  // ---- pass 4: composables: `const {a, b: c} = useX()` inherits the links of useX's file ----
  for (const f of files) for (const prog of info[f].progs) walk(prog, (n) => {
    if (n.type !== 'VariableDeclarator' || n.id.type !== 'ObjectPattern' || !n.init) return;
    const call = n.init.type === 'CallExpression' ? n.init : null; if (!call || call.callee.type !== 'Identifier') return;
    const im = info[f].imports[call.callee.name]; if (!im || !im.file || !info[im.file]) return;
    for (const p of n.id.properties) {
      if (p.type !== 'ObjectProperty') continue;
      const k = keyName(p.key); const local = p.value.type === 'Identifier' ? p.value.name : k;
      info[f].fromHook[local] = { file: im.file, key: k };
      for (const l of info[im.file].links) if (l.target === k || l.target.startsWith(`${k}.`)) info[f].links.push({ ...l, target: local + l.target.slice(k.length), via: im.file });
    }
  });
  // computed values that read a linked variable are derived from it
  for (const f of files) for (const prog of info[f].progs) walk(prog, (n) => {
    let name = null; let body = null;
    if (n.type === 'VariableDeclarator' && n.id.type === 'Identifier' && n.init && n.init.type === 'CallExpression' && n.init.callee.type === 'Identifier' && n.init.callee.name === 'computed') { name = n.id.name; body = n.init; }
    if ((n.type === 'ObjectMethod' || n.type === 'ObjectProperty') && info[f].computed.has(keyName(n.key)) && isFn(n.type === 'ObjectMethod' ? n : n.value)) { name = keyName(n.key); body = n; }
    if (!name || info[f].links.some((l) => l.target === name)) return;
    const seen = new Set();
    walk(body, (m) => { if (m.type === 'Identifier') seen.add(m.name); });
    for (const l of info[f].links.slice()) if (!l.computedFrom && seen.has(l.target.split('.')[0]) && l.target.split('.')[0] !== name) info[f].links.push({ ...l, target: name, derived: true, computedFrom: l.target });
  });

  // ---- pass 5: props: `<Child :prop="expr">` in a parent template passes the parent's links on ----
  const kebab = (t) => t.replace(/([a-z0-9])([A-Z])/g, '$1-$2').toLowerCase();
  const camel = (t) => t.replace(/-(\w)/g, (m, c) => c.toUpperCase());
  const known = (f, r) => { const i = info[f]; return i.declared.has(r) || i.props.has(r) || i.computed.has(r) || !!i.imports[r]; };
  const vueFiles = Object.values(graph.components).map((c) => c.file).filter((f) => f.endsWith('.vue') && info[f]);
  const pointsOf = {};
  for (const f of vueFiles) pointsOf[f] = pointsOfFile(f, fs.readFileSync(path.join(root, f), 'utf8').replace(/ data-(?:u|uxb)="[^"]*"/g, ''));
  for (let round = 0; round < 3; round += 1) for (const f of vueFiles) {
    const childOf = {};
    for (const [local, im] of Object.entries(info[f].imports)) if (im.file && info[im.file] && im.file.endsWith('.vue')) childOf[kebab(local)] = im.file;
    for (const p of pointsOf[f]) {
      const child = childOf[p.tag]; if (!child || !p.attr || !/^[\w$]+(\??\.[\w$]+)*$/.test((p.expr || '').trim())) continue;
      const expr = p.expr.trim().replace(/\?\./g, '.'); const prop = camel(p.attr);
      const passed = [];
      for (const l of info[f].links) {
        if (expr === l.target || expr.startsWith(`${l.target}.`)) passed.push({ ...l, path: expr === l.target ? l.path : add(l.path, expr.slice(l.target.length + 1)) });
        else if (p.inLoop && !known(f, expr.split('.')[0]) && (p.drivers || []).includes(l.target)) { const rest = expr.split('.').slice(1).join('.'); passed.push({ ...l, path: rest ? `${l.path}[].${rest}` : `${l.path}[]` }); }
      }
      for (const l of passed) if (!info[child].links.some((x) => x.target === prop && x.endpoint === l.endpoint && x.path === l.path)) info[child].links.push({ ...l, target: prop, via: l.via || f, prop: true });
    }
  }

  // ---- pass 5b: a row handed to an event handler: `@click="handleUpdate(row)"` -> what the handler stores ----
  const fnOf = (f, name, depth = 0) => {
    let found = null;
    for (const prog of info[f].progs) walk(prog, (n, anc) => {
      if (found) return false;
      if (n.type === 'FunctionDeclaration' && n.id && n.id.name === name) found = n;
      if ((n.type === 'ObjectMethod' || n.type === 'ClassMethod') && keyName(n.key) === name) found = n;
      if (n.type === 'ObjectProperty' && keyName(n.key) === name && isFn(n.value)) found = n.value;
      if (n.type === 'VariableDeclarator' && n.id.type === 'Identifier' && n.id.name === name && isFn(n.init)) found = n.init;
      return undefined;
    });
    if (found) return { file: f, fn: found };
    if (info[f].fromHook[name] && depth < 2) return fnOf(info[f].fromHook[name].file, info[f].fromHook[name].key, depth + 1);
    return null;
  };
  const doneEv = new Set();
  for (const f of vueFiles) for (const p of pointsOf[f]) {
    if (p.kind !== 'event' || !p.handler || !(p.args || []).length) continue;
    const h = fnOf(f, p.handler); if (!h) continue;
    p.args.forEach((a, i) => {
      if (!a || !a.local || !h.fn.params[i] || h.fn.params[i].type !== 'Identifier') return;
      const rest = a.text.split('.').slice(1).filter((x, k) => !(k === 0 && x === 'row')).join('.');
      for (const drv of new Set([...(a.drivers || []), ...(p.slotSources || [])])) for (const l of info[f].links.filter((x) => x.target === drv && !x.onEvent)) {
        const key = `${h.file}|${p.handler}|${i}|${l.endpoint.url}|${l.path}|${rest}`; if (doneEv.has(key)) continue; doneEv.add(key);
        const env = new Map([[keyOf(h.fn.params[i]), { path: rest ? `${l.path}[].${rest}` : `${l.path}[]`, derived: false }]]);
        const before = info[h.file].links.length;
        follow(h.file, h.fn.body, env, l.endpoint, p.handler);
        // the handler may live in a composable: make its targets visible in the component that uses them
        if (h.file !== f) for (const x of info[h.file].links.slice(before)) for (const [local, src] of Object.entries(info[f].fromHook)) if (src.file === h.file && (x.target === src.key || x.target.startsWith(`${src.key}.`))) info[f].links.push({ ...x, target: local + x.target.slice(src.key.length), via: h.file });
      }
    });
  }

  // ---- pass 5c: a component that fetches by itself: `<ProTable :request-api="getUserList" :columns="columns">` ----
  // The component calls the function it received as a property. Each parent tag that passes an API function decides the
  // endpoint; the link is put on the expression of that attribute, so that the column config next to it (pass 6) is
  // read as the fields of that endpoint.
  const tagFile = (f, tag) => {
    const pascal = tag.replace(/(^|-)(\w)/g, (m, a, c) => c.toUpperCase());
    for (const name of [pascal, tag]) { const im = info[f].imports[name]; if (im && im.file) return im.file; }
    const hits = files.filter((x) => x.endsWith('.vue') && (x.endsWith(`/${pascal}.vue`) || x.endsWith(`/${pascal}/index.vue`) || x.endsWith(`/${tag}.vue`) || x.endsWith(`/${tag}/index.vue`)));
    return hits.length === 1 ? hits[0] : null; // a globally registered component, found by its file name when that is unambiguous
  };
  for (const ep of propEps) {
    const pending = info[ep.file].links.filter((l) => l.endpoint === ep);
    for (const f of vueFiles) for (const p of pointsOf[f]) {
      if (!p.attr || p.kind === 'event' || kebab(p.attr) !== kebab(ep.prop) || tagFile(f, p.tag) !== ep.file) continue;
      let node = null; try { node = babel.parseExpression(p.expr, { plugins: ['typescript'] }); } catch (e) { node = null; }
      for (const k of ep.keys) { node = node && node.type === 'ObjectExpression' ? (node.properties.find((q) => q.type === 'ObjectProperty' && keyName(q.key) === k) || {}).value : null; }
      const got = node ? endpointOfValue(f, node) : null; if (!got) continue;
      const target = p.expr.trim();
      // where the component keeps the rows tells which part of the response they are; without that the whole response is linked
      const paths = pending.length ? [...new Set(pending.map((l) => l.path))] : [''];
      for (const pth of paths) info[f].links.push({ target, endpoint: got.ep, path: pth, derived: !pending.length, line: p.line, via: ep.file, handedIn: `property ${ep.prop}` });
    }
  }
  // what stays undecided (no call site names an endpoint) is not a link
  for (const f of files) {
    info[f].links = info[f].links.filter((l) => !l.endpoint.handedIn);
    for (const k of Object.keys(info[f].api)) if (info[f].api[k].handedIn) delete info[f].api[k];
    for (const k of Object.keys(info[f].requestParams)) if (info[f].requestParams[k].handedIn) delete info[f].requestParams[k];
  }

  // ---- pass 6: column configs: `<Table :data="list" :columns="columns">` where `columns` is a literal ------
  // The row fields are named inside the config (`prop: 'name'`, `row.status` in a cell renderer). They are
  // candidates only: one is kept when the recorded rows of that list really have a field of that name.
  const declOf = (f, name, depth = 0) => {
    let found = null;
    for (const prog of info[f].progs) walk(prog, (n) => { if (found) return false; if (n.type === 'VariableDeclarator' && n.id.type === 'Identifier' && n.id.name === name && n.init) found = n.init; if (n.type === 'ObjectProperty' && keyName(n.key) === name && n.value && /^(ArrayExpression|CallExpression)$/.test(n.value.type)) found = n.value; return undefined; });
    if (!found && info[f].fromHook[name] && depth < 2) return declOf(info[f].fromHook[name].file, info[f].fromHook[name].key, depth + 1);
    return found;
  };
  for (const f of vueFiles) {
    const byEl = new Map();
    for (const p of pointsOf[f]) if (p.attr && p.kind !== 'event') { const k = `${p.line}|${p.tag}`; if (!byEl.has(k)) byEl.set(k, []); byEl.get(k).push(p); }
    for (const group of byEl.values()) {
      const lists = group.map((p) => (p.expr || '').trim()).filter((e) => info[f].links.some((l) => l.target === e));
      if (!lists.length) continue;
      // configs bound on the same element, or on an element above when the table sits in a slot
      const configs = new Set(group.map((p) => (p.expr || '').trim()));
      for (const p of group) for (const x of p.slotSources || []) configs.add(x);
      for (const v of configs) {
        if (!/^[\w$]+$/.test(v) || lists.includes(v)) continue;
        const decl = declOf(f, v); if (!decl) continue;
        const names = new Set();
        walk(decl, (n) => {
          if (n.type === 'ObjectProperty' && n.value.type === 'StringLiteral' && /^[\w$.]+$/.test(n.value.value)) names.add(n.value.value);
          if ((n.type === 'MemberExpression' || n.type === 'OptionalMemberExpression') && !n.computed && n.object.type === 'Identifier' && /^(row|record|item|scope)$/.test(n.object.name)) names.add(n.property.name);
        });
        for (const l of lists) { if (!info[f].columnFields[l]) info[f].columnFields[l] = { config: v, names: new Set() }; names.forEach((x) => info[f].columnFields[l].names.add(x)); }
      }
    }
  }

  // ---- recorded responses ---------------------------------------------------------------------
  const seedsOf = {};
  if (run) for (const d of fs.readdirSync(run)) { const rf = path.join(run, d, 'report.json'); const sf = path.join(run, d, 'seeds.json'); if (fs.existsSync(rf) && fs.existsSync(sf)) seedsOf[JSON.parse(fs.readFileSync(rf, 'utf8')).route] = JSON.parse(fs.readFileSync(sf, 'utf8')); }
  const leavesOf = (body) => { const out = new Set(); const w = (v, p, depth) => { if (depth > 8) return; if (Array.isArray(v)) { if (v.length) w(v[0], `${p}[]`, depth + 1); return; } if (v && typeof v === 'object') for (const k of Object.keys(v)) { out.add(add(p, k)); w(v[k], add(p, k), depth + 1); } }; w(body, '', 0); return out; };
  const recorded = {};
  for (const [route, seeds] of Object.entries(seedsOf)) recorded[route] = Object.entries(seeds).map(([key, s]) => ({ key, method: key.split(' ')[0], path: (key.split(' ')[1] || '').split('?')[0], leaves: s && s.body && typeof s.body === 'object' ? leavesOf(s.body) : new Set() }));
  const matchRecorded = (route, ep) => {
    const u = ep.url.replace(/^\./, '').split('?')[0];
    const re = new RegExp(`${u.replace(/[.*+?^$()|[\]\\]/g, '\\$&').replace(/\{\}/g, '[^/]+')}$`);
    const hits = (recorded[route] || []).filter((r) => re.test(r.path));
    return hits.find((r) => r.method === ep.method) || (ep.guessedMethod ? hits[0] : null) || null;
  };
  const verify = (rec, cand) => {
    const c = cand.replace(/\[\]$/, '');
    if (!c) return { path: '', ok: true };
    // the code may see the body directly, or wrapped once by the HTTP client (`res.data` is the body)
    for (const l of rec.leaves) if (l === c || c === `data.${l}`) return { path: l, ok: true };
    for (const l of rec.leaves) if (l.endsWith(`.${c}`)) return { path: l, ok: true };
    return { path: c, ok: false };
  };

  // ---- join with the template decisions of the component graph -----------------------------
  const stat = { decisions: 0, flowVerified: 0, flowUnverified: 0, flowNotRecorded: 0, nameLinked: 0, both: 0, agree: 0, flowOnly: 0, nameOnly: 0, nameOnlyOrigin: {}, unlinkedOrigin: {} };
  const examples = { disagree: [], flowOnly: [], nameOnly: [] };
  const linksFor = (f, name) => { const out = []; for (const l of info[f] ? info[f].links : []) if (name === l.target || name.startsWith(`${l.target}.`)) out.push({ l, rest: name.slice(l.target.length).replace(/^\./, '') }); const max = Math.max(0, ...out.map((o) => o.l.target.length)); return out.filter((o) => o.l.target.length === max); };
  const paramOf = (f, r, depth = 0) => { const i = info[f]; if (!i) return null; if (i.requestParams[r]) return i.requestParams[r]; const h = i.fromHook[r]; return h && depth < 2 ? paramOf(h.file, h.key, depth + 1) : null; };
  const originOf = (f, name) => { const i = info[f]; const r = name.split('.')[0]; if (!i) return 'unknown'; if (!i.links.some((l) => l.target.split('.')[0] === r) && paramOf(f, r)) return 'request parameter'; if (i.links.some((l) => l.target.split('.')[0] === r)) return 'response (other field)'; if (i.props.has(r)) return 'prop'; if (i.computed.has(r)) return 'computed'; if (i.imports[r]) return 'import'; if (i.declared.has(r)) return 'local'; return 'unknown'; };
  for (const c of Object.values(graph.components)) {
    for (const d of c.decisions || []) {
      stat.decisions += 1;
      d.flow = {};
      for (const route of c.pages) {
        const found = [];
        for (const fp0 of d.fields) {
          const fp = fp0.replace(/^props\./, '');
          let cands = linksFor(c.file, fp).map((o) => ({ l: o.l, path: o.rest ? add(o.l.path, o.rest) : o.l.path, field: fp }));
          const cf = info[c.file] && info[c.file].columnFields[fp];
          if (cf) for (const o of linksFor(c.file, fp)) for (const x of cf.names) cands.push({ l: o.l, path: `${o.l.path.replace(/\[\]$/, '')}[].${x}`, field: `${fp} (column config ${cf.config}: ${x})`, guess: true });
          // a row field: only when the name is the loop or slot variable, not something the script declares
          if (!cands.length && d.inLoop && !known(c.file, fp.split('.')[0])) for (const drv of new Set([...(d.drivers || []), ...(d.slotSources || [])])) for (const o of linksFor(c.file, drv)) {
            if (o.rest) continue;
            const seg = fp.split('.').slice(1); if (seg[0] === 'row' || seg[0] === 'item') seg.shift();
            cands.push({ l: o.l, path: seg.length ? `${o.l.path.replace(/\[\]$/, '')}[].${seg.join('.')}` : `${o.l.path}[]`, field: fp, guess: !(d.drivers || []).includes(drv) });
          }
          for (const k of cands) {
            const rec = matchRecorded(route, k.l.endpoint);
            const v = rec ? verify(rec, k.path) : null;
            // a row field guessed through a slot counts only when the recording has it
            if (k.guess && !(v && v.ok)) continue;
            found.push({ field: k.field, endpoint: rec ? rec.key : `${k.l.endpoint.method} ${k.l.endpoint.url}`, recorded: !!rec, path: v ? v.path : k.path, verified: !!(v && v.ok), derived: k.l.derived, afterEvent: k.l.onEvent, from: `${k.l.via || c.file}:${k.l.line}` });
          }
        }
        const uniq = [...new Map(found.map((x) => [`${x.endpoint} ${x.path}`, x])).values()];
        if (uniq.length) d.flow[route] = uniq;
      }
      const all = Object.values(d.flow).flat();
      const hasFlow = all.some((x) => x.verified); const name = !!d.decidedBy;
      if (!Object.keys(d.flow).length) delete d.flow;
      if (hasFlow && all.filter((x) => x.verified).every((x) => x.afterEvent)) stat.flowAfterEvent = (stat.flowAfterEvent || 0) + 1;
      if (hasFlow) stat.flowVerified += 1; else if (all.some((x) => !x.recorded)) stat.flowNotRecorded += 1; else if (all.length) stat.flowUnverified += 1;
      if (name) stat.nameLinked += 1;
      const roots = d.inLoop && (d.drivers || []).length ? d.drivers : d.fields;
      const origin = [...new Set(roots.map((r) => originOf(c.file, r)))].sort().join('+') || 'none';
      if (hasFlow && name) {
        stat.both += 1;
        const nameSet = new Set(Object.values(d.decidedBy).flat());
        if (all.some((x) => x.verified && nameSet.has(`${x.endpoint} ${x.path}`))) stat.agree += 1; else if (examples.disagree.length < 12) examples.disagree.push({ id: d.id, fields: d.fields, flow: all.filter((x) => x.verified).map((x) => `${x.endpoint} ${x.path}`), name: [...nameSet] });
      } else if (hasFlow) { stat.flowOnly += 1; if (examples.flowOnly.length < 12) examples.flowOnly.push({ id: d.id, kind: d.kind, fields: d.fields, flow: all.filter((x) => x.verified).map((x) => `${x.endpoint} ${x.path}`) }); } else if (name) {
        stat.nameOnly += 1; stat.nameOnlyOrigin[origin] = (stat.nameOnlyOrigin[origin] || 0) + 1;
        if (examples.nameOnly.length < 20) examples.nameOnly.push({ id: d.id, kind: d.kind, fields: d.fields, drivers: d.drivers, origin, name: Object.values(d.decidedBy).flat().slice(0, 2) });
      } else stat.unlinkedOrigin[origin] = (stat.unlinkedOrigin[origin] || 0) + 1;
      d.origin = origin;
      // a name match on a variable that is sent to the server, not received from it, is a coincidence
      if (name && !hasFlow && origin === 'request parameter') { d.nameRejected = 'request parameter'; stat.nameRejected = (stat.nameRejected || 0) + 1; }
      // nothing is dropped: the label only orders what is tried first and says how far a link can be trusted
      d.linkedBy = hasFlow ? 'flow' : name ? (d.nameRejected ? 'name only (likely coincidence: request parameter)' : 'name only (unconfirmed)') : 'none';
    }
  }
  const apiCount = files.reduce((n, f) => n + Object.keys(info[f].api).length, 0);
  const links = Object.fromEntries(files.filter((f) => info[f].links.length).map((f) => [f, info[f].links.map((l) => ({ target: l.target, endpoint: `${l.endpoint.method} ${l.endpoint.url}`, path: l.path, derived: l.derived, line: l.line, via: l.via, computedFrom: l.computedFrom, handedIn: l.handedIn }))]));
  const summary = { files: files.length, apiFunctions: apiCount, filesWithLinks: Object.keys(links).length, links: Object.values(links).reduce((n, l) => n + l.length, 0), ...stat };
  // the API functions of the project (file -> function name -> "METHOD url"): block-graph.js uses it to tell which request a handler waits for
  const api = Object.fromEntries(files.filter((f) => Object.keys(info[f].api).length).map((f) => [f, Object.fromEntries(Object.entries(info[f].api).filter(([, e]) => e && e.url && !e.handedIn).map(([k, e]) => [k, `${e.method} ${e.url}`]))]));
  fs.writeFileSync(arg('out'), JSON.stringify({ summary, examples, links, api, components: graph.components }, null, 1) + '\n');
  console.log(JSON.stringify(summary));
}

main();
