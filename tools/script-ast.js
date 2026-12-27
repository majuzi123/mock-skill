'use strict';

// Script analysis on the syntax tree, with the scope analysis of @babel/traverse (used by block-graph.js).
//
// Question answered: when this handler runs, which variables outside it can change, and which other functions run?
//
//   scope       every name is resolved to its binding (the declaration it refers to) by @babel/traverse: block scopes,
//               shadowing, parameters, catch clauses and hoisting follow the language rules. A write counts as an outside
//               effect when the binding is declared outside the function, or there is no binding at all (this.x, a global,
//               an auto-imported name).
//   parameters  `row.status = x` in handle(row) writes into the caller's object. It is kept as "member <sub> of parameter
//               <index>", so that the caller can substitute what it passed (`@click="handle(scope.row)"`).
//   aliases     `const d = dialog; d.visible = true` and `const vm = this; vm.show = true` are followed to the original.
//   calls       where a call goes is not read by rules for particular ways of writing code:
//                 function of the same file          -> its binding (scope analysis)
//                 everything else                    -> the TypeScript language service with the Vue language tools
//                                                       (language-service.js): imports, re-exports, aliases, names a
//                                                       function hands back, members of objects, exposed methods of
//                                                       child components, auto-imported names
//                 without types only                 -> this.load() is the method `load` of the same component; a method
//                                                       called through a template ref (this.$refs.edit.show(),
//                                                       editRef.value.show()) belongs to the child component the ref sits on
//
// Parsers: @vue/compiler-sfc for the blocks of a .vue file, @babel/parser for scripts. Line numbers are those of the file.

const fs = require('fs');
const path = require('path');
const { parse: parseSfc } = require('@vue/compiler-sfc');
const babel = require('@babel/parser');
const traverse = require('@babel/traverse').default;
const { createService, createModuleResolver } = require('./language-service');

const MARK = / data-(?:u|uxb)="[^"]*"/g;
// members every Vue component has, and those the common component libraries add: their effect is known or read elsewhere
const INSTANCE = /^\$(emit|nextTick|set|delete|watch|forceUpdate|on|off|once|mount|destroy|t|tc|te|d|n|message|confirm|alert|prompt|notify|msgbox|loading|router|route|store|refs|el|parent|root|children|slots|attrs|listeners|options|data|props)$/;
const isFnNode = (n) => n && /^(FunctionDeclaration|FunctionExpression|ArrowFunctionExpression|ObjectMethod|ClassMethod|ClassPrivateMethod)$/.test(n.type);
// wrappers of TypeScript that do not change what is referred to
const bare = (n) => { let x = n; while (x && /^(TSNonNullExpression|TSAsExpression|TSSatisfiesExpression|TSTypeAssertion|ParenthesizedExpression)$/.test(x.type)) x = x.expression; return x; };
// Options API writes this.x, refs write x.value: both mean the component variable x
const plain = (p) => p.replace(/\.value(?=\.|$)/g, '');

function parseCode(code, startLine, lang) {
  const base = { sourceType: 'module', errorRecovery: true, startLine: startLine || 1, allowReturnOutsideFunction: true };
  const plugins = ['typescript', 'decorators-legacy'];
  for (const p of /x$/.test(lang || '') ? [[...plugins, 'jsx']] : [plugins, [...plugins, 'jsx']]) {
    try { return babel.parse(code, { ...base, plugins: p }); } catch (e) { /* try the next set */ }
  }
  return null;
}

// the parsed script blocks of a file as [{ ast, code, offset }]; offsets of the tree point into `code`, which starts at `offset` of the file
function astsOf(file, text) {
  if (!file.endsWith('.vue')) { const a = parseCode(text, 1, file.split('.').pop()); return a ? [{ ast: a, code: text, offset: 0 }] : []; }
  let d; try { d = parseSfc(text, { filename: file }).descriptor; } catch (e) { return []; }
  // the line of a block is counted from its offset: the line the Vue parser reports is one too high in some files
  const lineAt = (offset) => text.slice(0, offset).split('\n').length;
  return [d.script, d.scriptSetup].filter(Boolean).map((b) => ({ ast: parseCode(b.content, lineAt(b.loc.start.offset), b.lang || 'js'), code: b.content, offset: b.loc.start.offset })).filter((x) => x.ast);
}

// `a.b.c`, `this.a.b` as { root, rest[], viaThis }; null when the expression is not a plain path
function pathOf(node) {
  const rest = []; let n = bare(node);
  while (n && (n.type === 'MemberExpression' || n.type === 'OptionalMemberExpression')) {
    if (n.computed) rest.length = 0; // a[i].b = ...  counts as a write to a
    else rest.unshift(n.property.name || (n.property.id && n.property.id.name) || '');
    n = bare(n.object);
  }
  if (!n) return null;
  if (n.type === 'ThisExpression') return { root: null, rest, viaThis: true };
  if (n.type !== 'Identifier') return null;
  return { root: n.name, rest, viaThis: false };
}
// the names of a plain path with their places: `a.b.c` -> [a, b, c] as { name, start }; the same reading as pathOf
function segmentsOf(node) {
  let segs = []; let n = bare(node);
  while (n && (n.type === 'MemberExpression' || n.type === 'OptionalMemberExpression')) {
    if (n.computed) segs = []; else if (n.property.type === 'Identifier') segs.unshift({ name: n.property.name, start: n.property.start });
    n = bare(n.object);
  }
  if (n && n.type === 'Identifier') segs.unshift({ name: n.name, start: n.start });
  return n && (n.type === 'Identifier' || n.type === 'ThisExpression') ? segs : [];
}
const patternIds = (p, out) => {
  if (!p) return out;
  if (p.type === 'Identifier') out.push(p);
  else if (p.type === 'ObjectPattern') p.properties.forEach((q) => patternIds(q.type === 'RestElement' ? q.argument : q.value, out));
  else if (p.type === 'ArrayPattern') p.elements.forEach((q) => patternIds(q, out));
  else if (p.type === 'AssignmentPattern') patternIds(p.left, out);
  else if (p.type === 'RestElement') patternIds(p.argument, out);
  return out;
};

// ---- one file ----------------------------------------------------------------------------------------------

// template refs of a .vue file: ref name -> tag of the element that carries it (`<user-edit ref="edit" />`)
function refsOf(file, text) {
  const out = new Map(); if (!file.endsWith('.vue')) return out;
  let ast = null; try { const d = parseSfc(text, { filename: file }).descriptor; ast = d.template && d.template.ast; } catch (e) { ast = null; }
  const walk = (n) => { if (!n) return; if (n.type === 1) for (const a of n.props || []) if (a.type === 6 && a.name === 'ref' && a.value && a.value.content && !out.has(a.value.content)) out.set(a.value.content, { tag: n.tag, line: n.loc.start.line }); (n.children || []).forEach(walk); (n.branches || []).forEach(walk); };
  walk(ast); return out;
}

function analyse(file, text, inspectFunction) {
  const mod = { file, parsed: false, fns: new Map(), byName: new Map(), methods: new Map(), reexportAll: [], tops: [], imports: new Map(), computed: new Map(), computedAt: new Map(), models: new Map(), constants: new Map(), importedNames: new Map(), members: new Map(), refs: refsOf(file, text) };
  for (const { ast, code, offset } of astsOf(file, text)) {
    mod.parsed = true;
    const fnOfBinding = new Map(); const fnOfNode = new Map(); const records = []; let programPath = null;

    // what a name stands for at this place
    const importOf = (b) => { const d = b.path.parentPath && b.path.parentPath.node; if (!d || d.type !== 'ImportDeclaration') return null; const s = b.path.node; return { source: d.source.value, imported: s.type === 'ImportDefaultSpecifier' ? 'default' : s.type === 'ImportNamespaceSpecifier' ? '*' : (s.imported.name || s.imported.value) }; };
    // `pos`: the place in the file where the language service is asked what the name stands for — the place of use
    // (`at`, an offset into this block), or the declaration when the name comes from the template
    const classify = (name, scope, at) => {
      const b = scope.getBinding(name);
      if (!b) return { kind: 'free', name, pos: at == null ? null : offset + at };
      const pos = offset + (at == null ? b.identifier.start : at);
      if (b.kind === 'module') { const im = importOf(b); return im ? { kind: 'import', name, pos, ...im } : null; }
      if (fnOfBinding.has(b.identifier)) return { kind: 'local', name, fn: fnOfBinding.get(b.identifier).id };
      // a variable or a parameter: what it holds is not written at this place. `hook`: it was handed back by a call
      // (`const { open } = useModal()`, `const go = useGo()`), so it is a function made somewhere else.
      let init = b.path.isVariableDeclarator() ? bare(b.path.node.init) : null; if (init && init.type === 'AwaitExpression') init = bare(init.argument);
      const hook = !!init && init.type === 'CallExpression' && !/^(ref|shallowRef|reactive|computed|toRef|toRefs|defineProps|withDefaults|defineModel|defineEmits|useTemplateRef)$/.test((bare(init.callee) || {}).name || '');
      return { kind: 'name', name, pos, hook, param: b.kind === 'param' };
    };
    // const { ids, has } = useSelection(): the key a local name was taken out under, and the function that handed it back
    const takenFrom = (b) => {
      if (!b.path.isVariableDeclarator()) return null;
      const id = b.path.node.id; let init = bare(b.path.node.init); if (init && init.type === 'AwaitExpression') init = bare(init.argument);
      if (id.type !== 'ObjectPattern' || !init || init.type !== 'CallExpression' || bare(init.callee).type !== 'Identifier') return null;
      const prop = id.properties.find((q) => q.type === 'ObjectProperty' && patternIds(q.value, []).includes(b.identifier));
      const callee = classify(bare(init.callee).name, b.path.scope, bare(init.callee).start);
      return prop && prop.key.type === 'Identifier' && callee ? { key: prop.key.name, of: callee } : null;
    };

    // what a called expression stands for
    const targetOf = (node, scope) => {
      const c = bare(node);
      if (!c) return null;
      if (c.type === 'Identifier') return classify(c.name, scope, c.start);
      if (!/MemberExpression$/.test(c.type) || c.computed || c.property.type !== 'Identifier') return null;
      const pos = offset + c.property.start;
      // a method of a child component, reached through its template ref:
      //   this.$refs.edit.show() / this.$refs['edit'].show() / proxy.$refs.edit.show()   (Options API)
      //   editRef.value.show() / editRef.value?.show()                                     (a variable that holds the ref)
      const o = bare(c.object); const om = o && /MemberExpression$/.test(o.type) ? o : null;
      if (om) {
        const holder = bare(om.object); const key = om.computed ? (bare(om.property).type === 'StringLiteral' ? bare(om.property).value : null) : om.property.name;
        if (holder && /MemberExpression$/.test(holder.type) && !holder.computed && holder.property.name === '$refs' && key) return { kind: 'ref', refName: key, method: c.property.name, pos };
        if (holder && holder.type === 'Identifier' && key === 'value' && !om.computed) { const b = scope.getBinding(holder.name); if (b && b.kind !== 'param' && b.kind !== 'module') return { kind: 'ref', refName: holder.name, method: c.property.name, pos }; }
      }
      const t = pathOf(c);
      if (t && t.viaThis && t.rest.length === 1) return { kind: 'this', name: t.rest[0], pos }; // this.load()
      // Dialog.open() on an imported module object: the module is kept, to recognise a dialog opened by an imported function
      if (t && !t.viaThis) { const b = scope.getBinding(t.root); const im = b && b.kind === 'module' ? importOf(b) : null; if (im && (im.imported === 'default' || im.imported === '*')) return { kind: 'importMember', name: [t.root, ...t.rest].join('.'), pos, ...im }; }
      // a method of some other object (store.open(), useStore().logout()): where it goes is asked from the language service
      return { kind: 'member', name: t ? [...(t.viaThis ? ['this'] : [t.root]), ...t.rest].join('.') : c.property.name, pos };
    };

    // ---- guards: under which conditions a place inside a function is reached ---------------------------------
    // Read from the structure of the code only (if / early return / await / try-catch / promise chain / callback).
    // Every guard covers a range of the function; the guards of a place are the ranges that contain it.
    //   test      `if (t)`, `t ? a : b`, `t && a`, and the code after `if (t) return`
    //   resolves  the code after `await call()`, and the callback of `call().then(...)`
    //   rejects   the catch block around awaited calls, and the callback of `.catch(...)`
    //   callback  a function given to some other call (formRef.validate((valid) => ...))
    const src = (n) => code.slice(n.start, n.end).replace(/\s+/g, ' ').slice(0, 140);
    const chainRoot = (node) => { // a().then(f).catch(g) -> a()
      let c = bare(node);
      for (;;) {
        if (c && c.type === 'AwaitExpression') { c = bare(c.argument); continue; }
        const cal = c && /CallExpression$/.test(c.type) ? bare(c.callee) : null;
        if (cal && /MemberExpression$/.test(cal.type) && !cal.computed && /^(then|catch|finally)$/.test(cal.property.name || '')) { c = bare(cal.object); continue; }
        return c;
      }
    };
    const describe = (node, scope) => {
      const c = chainRoot(node); if (!c) return null;
      if (!/CallExpression$/.test(c.type)) return { callee: src(c), last: null, root: null, import: null, target: null, line: c.loc.start.line };
      const cal = bare(c.callee); const t = pathOf(cal);
      let im = null; if (t && !t.viaThis) { const b = scope.getBinding(t.root); if (b && b.kind === 'module') im = importOf(b); }
      // the called name itself, also behind a computed step: proxy.$refs['form'].validate -> validate
      const own = /MemberExpression$/.test(cal.type) && !cal.computed ? (cal.property.name || null) : cal.type === 'Identifier' ? cal.name : null;
      return { callee: src(cal), last: own || (t ? (t.rest.length ? t.rest[t.rest.length - 1] : t.root) : null), root: t ? (t.viaThis ? 'this' : t.root) : null, member: t ? t.rest.join('.') : null, import: im, target: targetOf(cal, scope), line: c.loc.start.line };
    };
    const regionsOf = (F) => {
      const regions = []; const sites = [];
      const inside = (b) => b.scope.path === F || b.scope.path.isDescendant(F);
      const add = (from, to, g) => { if (g && to > from) regions.push({ from, to, ...g }); };
      const flip = (m) => (m === 'all' ? 'any' : m === 'any' ? 'all' : m);
      // What a condition reads, with the direction in which each value counts: +1 the condition holds when the value is
      // truthy / not empty, -1 when it is falsy / empty, 0 when a particular value is compared. Local constants are
      // replaced by what they were set from, so that `const ids = id ?? selected.join(",")` reads `id` and `selected`.
      const readsOf = (tp) => {
        const reads = []; let mode = 'one';
        const push = (r) => { if (!reads.some((x) => JSON.stringify(x) === JSON.stringify(r))) reads.push(r); };
        const ownerCall = (fnPath) => { // the call a nested function is handed to
          const par = fnPath.parentPath; if (!par || !/CallExpression$/.test(par.node.type)) return null;
          const index = par.node.arguments.indexOf(fnPath.node); if (index < 0) return null;
          const cal = bare(par.node.callee); const m = /MemberExpression$/.test(cal.type) && !cal.computed ? cal.property.name : null;
          return /^(then|catch|finally)$/.test(m || '') ? describe(cal.object, par.scope) : describe(par.node, par.scope);
        };
        const resolve = (t, rest, scope, pol, hops, extra, top) => {
          const path0 = plain(rest.join('.'));
          if (t.viaThis) return push({ origin: 'outer', path: path0, polarity: pol, ...extra });
          const b = scope.getBinding(t.root);
          const full = plain([t.root, ...rest].join('.'));
          if (!b) return push({ origin: 'outer', path: full, polarity: pol, ...extra });
          if (b.kind === 'module') return push({ origin: 'import', path: full, polarity: pol, ...extra });
          if (!inside(b)) return push({ origin: 'outer', path: full, polarity: pol, ...extra });
          if (b.kind === 'param') {
            const owner = b.scope.path; const index = owner.node.params.findIndex((q) => q === b.identifier || (q.type === 'AssignmentPattern' && q.left === b.identifier));
            if (owner === F) return push({ origin: 'param', index, path: path0, polarity: pol, ...extra });
            const call = ownerCall(owner);
            return push(call ? { origin: 'callback', call, index, path: path0, polarity: pol, ...extra } : { origin: 'unknown', text: full, polarity: pol, ...extra });
          }
          if (b.path.isVariableDeclarator() && hops < 3) {
            const id = b.path.node.id; const raw = bare(b.path.node.init); const init = raw && raw.type === 'AwaitExpression' ? bare(raw.argument) : raw;
            if (init && /CallExpression$/.test(init.type) && !/^(computed|ref|reactive|toRef|toRefs|unref)$/.test((bare(init.callee) || {}).name || '')) {
              // const res = await api()  /  const { data } = await api()
              let key = [];
              if (id.type === 'ObjectPattern') { const prop = id.properties.find((q) => q.type === 'ObjectProperty' && patternIds(q.value, []).includes(b.identifier)); key = prop && prop.key.type === 'Identifier' ? [prop.key.name] : []; }
              return push({ origin: 'result', call: describe(init, b.path.scope), path: plain([...key, ...rest].join('.')), polarity: pol, ...extra });
            }
            if (id.type === 'Identifier' && init && !rest.length) return visit(init, b.path.scope, pol, hops + 1, !!top, extra);
            if (id.type === 'Identifier' && init) { const s2 = pathOf(init); if (s2) return resolve(s2, [...s2.rest, ...rest], b.path.scope, pol, hops + 1, extra); }
          }
          return push({ origin: 'unknown', text: full, polarity: pol, ...extra });
        };
        function visit(node, scope, pol, hops, top, extra) {
          const n = bare(node); if (!n) return;
          if (n.type === 'UnaryExpression') return visit(n.argument, scope, n.operator === '!' ? -pol : 0, hops, n.operator === '!' && top, extra);
          if (n.type === 'AwaitExpression') return visit(n.argument, scope, pol, hops, top, extra);
          if (n.type === 'LogicalExpression') {
            if (top) { const m0 = n.operator === '&&' ? 'all' : 'any'; // `a ?? b` counts as `a || b`
              const m = pol < 0 ? flip(m0) : m0; mode = mode === 'one' || mode === m ? m : 'mixed'; }
            visit(n.left, scope, pol, hops, top, extra); visit(n.right, scope, pol, hops, top, extra); return;
          }
          if (n.type === 'BinaryExpression') {
            const lit = (x0) => { const x = bare(x0); return x && (/Literal$/.test(x.type) || (x.type === 'Identifier' && x.name === 'undefined')) ? x : null; };
            const L = lit(n.left); const R = lit(n.right); const l = R || L; const other = R ? n.left : L ? n.right : null; const op = n.operator;
            if (other && l) {
              const empty = l.type === 'NullLiteral' || l.type === 'Identifier' || l.value === 0 || l.value === '' || l.value === false;
              if (/^[!=]==?$/.test(op)) { const eq = op[0] === '='; if (empty) return visit(other, scope, eq ? -pol : pol, hops, false, extra); return visit(other, scope, 0, hops, false, { ...extra, [eq === (pol >= 0) ? 'equals' : 'differs']: src(l) }); }
              if (R && typeof l.value === 'number') {
                if ((op === '>' && l.value === 0) || (op === '>=' && l.value === 1)) return visit(other, scope, pol, hops, false, extra);
                if ((op === '<' && l.value === 1) || (op === '<=' && l.value === 0)) return visit(other, scope, -pol, hops, false, extra);
              }
            }
            visit(n.left, scope, 0, hops, false, { ...extra, compared: src(n) }); visit(n.right, scope, 0, hops, false, { ...extra, compared: src(n) }); return;
          }
          if (/CallExpression$/.test(n.type)) {
            const cal = bare(n.callee);
            // x.join(), x.trim(), String(x): as true as the value itself
            if (/MemberExpression$/.test(cal.type) && !cal.computed && /^(join|trim|toString|slice|concat|filter|map)$/.test(cal.property.name || '')) return visit(cal.object, scope, pol, hops, false, extra);
            if (cal.type === 'Identifier' && /^(Boolean|String|unref|toRaw)$/.test(cal.name) && n.arguments.length === 1) return visit(n.arguments[0], scope, pol, hops, false, extra);
            return push({ origin: 'result', call: describe(n, scope), path: '', polarity: 0, ...extra });
          }
          if (n.type === 'Identifier' || /MemberExpression$/.test(n.type)) {
            const t = pathOf(n); if (!t) return push({ origin: 'unknown', text: src(n), polarity: 0, ...extra });
            let rest = t.rest; if (rest.length && /^(length|size)$/.test(rest[rest.length - 1])) rest = rest.slice(0, -1);
            return resolve(t, rest, scope, pol, hops, extra, top);
          }
          if (/Literal$/.test(n.type)) return;
          push({ origin: 'unknown', text: src(n), polarity: 0, ...extra });
        }
        visit(tp.node, tp.scope, 1, 0, true, {});
        return { reads, mode };
      };
      const test = (tp, negated) => ({ kind: 'test', negated, text: src(tp.node), line: tp.node.loc.start.line, ...readsOf(tp) });
      const exits = (s) => { const n = s && s.node; if (!n) return false; if (n.type === 'ReturnStatement' || n.type === 'ThrowStatement') return true; return n.type === 'BlockStatement' && n.body.some((x) => x.type === 'ReturnStatement' || x.type === 'ThrowStatement'); };
      const after = (s) => { if (s.listKey == null) return null; const next = s.getAllNextSiblings(); return next.length ? [next[0].node.start, s.parentPath.node.end] : null; };
      const awaitedIn = (bp) => { const out = []; bp.traverse({ Function(q) { q.skip(); }, AwaitExpression(q) { out.push(q); } }); return out; };
      F.traverse({
        IfStatement(p) {
          const c = p.get('consequent'); const a = p.get('alternate'); const t = p.get('test');
          add(c.node.start, c.node.end, test(t, false)); if (a.node) add(a.node.start, a.node.end, test(t, true));
          const g = exits(c) && !(a.node && exits(a)) ? test(t, true) : a.node && exits(a) && !exits(c) ? test(t, false) : null;
          if (!g) return;
          // what follows this statement runs only when it did not leave the function; the same holds for what follows the
          // if statements around it:  if (user) { if (isSelf) { warn(); return } }  rest()
          for (let cur = p; cur; ) {
            const r = after(cur); if (r) add(r[0], r[1], g);
            const blk = cur.parentPath; const up = blk && blk.isBlockStatement() ? blk.parentPath : null;
            cur = up && up.isIfStatement() && (blk.key === 'consequent' || blk.key === 'alternate') ? up : null;
          }
        },
        ConditionalExpression(p) { const c = p.node.consequent; const a = p.node.alternate; add(c.start, c.end, test(p.get('test'), false)); add(a.start, a.end, test(p.get('test'), true)); },
        LogicalExpression(p) { if (p.node.operator === '??') return; const r = p.node.right; add(r.start, r.end, test(p.get('left'), p.node.operator === '||')); },
        AwaitExpression(p) {
          const d = describe(p.node.argument, p.scope); const s = p.getStatementParent();
          if (!d || !s || s.getFunctionParent() !== p.getFunctionParent()) return;
          const g = { kind: 'resolves', text: d.callee, line: d.line, call: d };
          // the rest of the same statement runs after the awaited call: `x = await api()`, `if (await ok()) {...}`
          add(s.node.start, p.node.start, g); add(p.node.end, s.node.end, g);
          let r = after(s); if (r) add(r[0], r[1], g);
          // the code after a try block runs with the awaited call resolved when the catch block leaves the function
          for (let b = s.parentPath; b && b.isBlockStatement() && b.parentPath.isTryStatement() && b.key === 'block';) {
            const t = b.parentPath; const h = t.get('handler'); if (h.node && !exits(h.get('body'))) break;
            r = after(t); if (r) add(r[0], r[1], g); b = t.parentPath;
          }
        },
        TryStatement(p) {
          const h = p.get('handler'); if (!h.node) return;
          const calls = awaitedIn(p.get('block')).map((q) => describe(q.node.argument, q.scope)).filter(Boolean);
          add(h.node.start, h.node.end, calls.length ? { kind: 'rejects', text: calls.map((c) => c.callee).join(' | '), line: h.node.loc.start.line, calls } : { kind: 'throws', text: 'an error inside the try block', line: h.node.loc.start.line });
        },
        Function(p) {
          let par = p.parentPath;
          // Modal.confirm({ onOk() {...} }): a function that is a property of an object given to a call
          const holder = p.isObjectMethod() ? p : par.isObjectProperty() && par.node.value === p.node ? par : null;
          if (holder && holder.parentPath.isObjectExpression() && /CallExpression$/.test(holder.parentPath.parentPath.node.type) && !holder.node.computed && holder.node.key.type === 'Identifier') {
            const call = holder.parentPath.parentPath; const d = describe(call.node, call.scope);
            if (d) add(p.node.start, p.node.end, { kind: 'callback', text: `${d.callee} { ${holder.node.key.name} }`, line: d.line, call: d, prop: holder.node.key.name });
            return;
          }
          if (!/CallExpression$/.test(par.node.type)) return;
          const i = par.node.arguments.indexOf(p.node); if (i < 0) return;
          const cal = bare(par.node.callee); const m = /MemberExpression$/.test(cal.type) && !cal.computed ? cal.property.name : null;
          if (m === 'finally') return;
          if (m === 'then' || m === 'catch') {
            const d = describe(cal.object, par.scope); if (!d) return;
            add(p.node.start, p.node.end, m === 'then' && i === 0 ? { kind: 'resolves', text: d.callee, line: d.line, call: d } : { kind: 'rejects', text: d.callee, line: d.line, calls: [d] });
          } else { const d = describe(par.node, par.scope); if (d) add(p.node.start, p.node.end, { kind: 'callback', text: d.callee, line: d.line, call: d, index: i }); }
        },
        'CallExpression|OptionalCallExpression|NewExpression'(p) { sites.push({ line: p.node.loc.start.line, at: p.node.start }); },
      });
      return { regions, sites };
    };

    // pass 1: the named functions and the bindings they belong to
    try {
    traverse(ast, {
      Program(p) { programPath = p; },
      Function(p) {
        const n = p.node; const par = p.parentPath; let name = null; let bindId = null; let method = false; let start = n.loc.start.line;
        const viaDeclarator = (d) => { if (d.node.id.type !== 'Identifier') return; name = d.node.id.name; const b = d.scope.getBinding(name); bindId = b && b.identifier; start = d.node.loc.start.line; };
        if (n.type === 'FunctionDeclaration' && n.id) { name = n.id.name; const b = par.scope.getBinding(name); bindId = b && b.identifier; }
        else if (par.isVariableDeclarator() && bare(par.node.init) === n) viaDeclarator(par);
        // a function given to a wrapper counts as the function of that name: const save = useDebounceFn(async () => {...}, 300)
        else if (par.isCallExpression() && par.node.arguments.includes(n) && par.parentPath.isVariableDeclarator() && bare(par.parentPath.node.init) === par.node) viaDeclarator(par.parentPath);
        else if ((n.type === 'ObjectMethod' || n.type === 'ClassMethod') && !n.computed && n.key.type === 'Identifier') { name = n.key.name; method = true; }
        else if ((par.isObjectProperty() || par.isClassProperty()) && par.node.value === n && !par.node.computed && par.node.key.type === 'Identifier') { name = par.node.key.name; method = true; start = par.node.loc.start.line; }
        // export default function () {...}
        if (!name && par.isExportDefaultDeclaration()) name = 'default';
        if (!name) return;
        let depth = 0; for (let q = p.getFunctionParent(); q; q = q.getFunctionParent()) depth += 1;
        const fn = { id: `${file}#${name}@${start}`, name, file, from: start, to: n.loc.end.line, method, depth, path: p };
        records.push(fn); fnOfNode.set(n, fn); if (bindId) fnOfBinding.set(bindId, fn);
      },
    });
    } catch (e) { mod.errors = (mod.errors || 0) + 1; continue; } // scope analysis refuses the block (e.g. a name declared twice)
    if (!programPath) continue;

    // effects of the code under `root`; `F` is the function whose inside counts as local (null for the whole program / an expression)
    const effectsIn = (root, F, withArgs) => {
      const eff = { assigned: new Set(), writes: [], paramWrites: [], calls: [], emits: [], opaque: false, why: [] };
      const inside = (b) => !!F && (b.scope.path === F || b.scope.path.isDescendant(F));
      const unalias = (t, scope, hops) => {
        if (t.viaThis || hops > 3) return t;
        const b = scope.getBinding(t.root);
        if (!b || !b.constant || !b.path.isVariableDeclarator() || b.path.node.id.type !== 'Identifier') return t;
        const init = bare(b.path.node.init);
        if (init && init.type === 'ThisExpression') return { root: null, rest: t.rest, viaThis: true };
        const src = init ? pathOf(init) : null;
        // only a plain path is an alias; `const list = ref([])`, `const x = fn()` are the variable itself
        if (!src || (init.type !== 'Identifier' && init.type !== 'MemberExpression' && init.type !== 'OptionalMemberExpression')) return t;
        return unalias({ root: src.root, rest: [...src.rest, ...t.rest], viaThis: src.viaThis }, b.path.scope, hops + 1);
      };
      const write = (left, p, value) => {
        // `pos`: the place of the written name itself (`visible` of `dialog.visible = true`, `list` of `list.value = []`),
        // where the language service is asked which variable or property this is
        const note = (name, pos) => { if (value !== false && value !== null) eff.assigned.add(name); eff.writes.push({ name, at: p.node.start, pos: pos == null ? null : offset + pos, ...(value !== undefined ? { value } : {}) }); };
        if (left.type === 'ObjectPattern' || left.type === 'ArrayPattern') { patternIds(left, []).forEach((id) => { const b = p.scope.getBinding(id.name); if (!b || !inside(b)) note(id.name, id.start); }); return; }
        const leaf = (() => { const s = segmentsOf(left).filter((x) => x.name !== 'value'); return s.length ? s[s.length - 1].start : null; })();
        let t = pathOf(left); if (!t) return;
        t = unalias(t, p.scope, 0);
        if (t.viaThis) { if (t.rest.length) note(plain(t.rest.join('.')), leaf); return; }
        const b = p.scope.getBinding(t.root);
        if (!b || !inside(b)) { note(plain([t.root, ...t.rest].join('.')), leaf); return; }
        // a member of a parameter of F itself: the object comes from the caller
        if (b.kind === 'param' && b.scope.path === F && t.rest.length) {
          const index = F.node.params.findIndex((q) => q === b.identifier || (q.type === 'AssignmentPattern' && q.left === b.identifier));
          if (index >= 0 && value !== false && value !== null) eff.paramWrites.push({ index, sub: plain(t.rest.join('.')), at: p.node.start });
        }
      };
      const visitor = {
        AssignmentExpression(p) {
          // an assignment of false / null closes or hides something: it is not counted in `assigned`; `writes` keeps it
          // with its value, because a block whose condition is negated (`v-if="!collapsed"`) appears through it
          const r = bare(p.node.right);
          const value = !r ? undefined : r.type === 'BooleanLiteral' ? r.value : r.type === 'NullLiteral' || (r.type === 'Identifier' && r.name === 'undefined') ? null : undefined;
          write(p.node.left, p, value);
        },
        UpdateExpression(p) { write(p.node.argument, p); },
        'CallExpression|OptionalCallExpression|NewExpression'(p) {
          const t = targetOf(p.node.callee, p.scope);
          // a method of something received as a parameter (`e.stopPropagation()`, `item.onClick()`): what it is, is asked
          // from the language service where the call is followed (see effects)
          const c0 = bare(p.node.callee); const cp0 = c0 ? pathOf(c0) : null; const b0 = cp0 && !cp0.viaThis ? p.scope.getBinding(cp0.root) : null;
          const onParam = !!(t && t.pos != null && b0 && b0.kind === 'param' && cp0.rest.length > 0);
          if (t) eff.calls.push({ ...t, at: p.node.start, args: p.node.arguments.map((a) => code.slice(a.start, a.end)), ...(onParam ? { onParam: cp0.root } : {}) });
          // a function handed over by name: .then(reload), debounce(save)
          for (const a of p.node.arguments) { const x = bare(a); if (x && x.type === 'Identifier') { const r = classify(x.name, p.scope, x.start); if (r && (r.kind === 'local' || r.kind === 'import' || (r.kind === 'name' && r.hook))) eff.calls.push({ ...r, ref: true, at: p.node.start }); } }
          // a call whose effect is outside what can be read here: an event sent to the parent component, a function received as a parameter or property
          const c = bare(p.node.callee); const cp = c ? pathOf(c) : null;
          if (cp) {
            const nm = cp.viaThis ? cp.rest[0] : cp.root; const b = cp.viaThis ? null : p.scope.getBinding(cp.root);
            // an event with a fixed name sent to the component that uses this one: kept, the listener is found on the tag of
            // this component (see block-graph.js)
            const ev = /^\$?emit$/.test(nm || '') && cp.rest.length === (cp.viaThis ? 1 : 0) && !(b && b.kind === 'param') ? p.node.arguments[0] : null;
            if (ev && ev.type === 'StringLiteral') eff.emits.push({ event: ev.value, at: p.node.start, args: p.node.arguments.slice(1).map((a) => code.slice(a.start, a.end)) });
            else if (/^\$?emit$/.test(nm || '') || (b && b.kind === 'param' && !onParam) || /^props$/.test(nm || '')) { eff.opaque = true; eff.why.push(/^\$?emit$/.test(nm || '') ? 'an event whose name is not a fixed text' : /^props$/.test(nm || '') ? `a function received as a property: props.${cp.rest[0] || ''}` : `a function received as a parameter: ${nm}`); }
            // a helper the application put on every component (this.$baseConfirm(...)): what it shows is not written here
            if (cp.viaThis && cp.rest.length === 1 && /^\$/.test(nm) && !INSTANCE.test(nm)) { eff.opaque = true; eff.why.push(`a helper put on every component: this.${nm}`); }
          }
        },
      };
      if (F) F.traverse(visitor); else root.traverse(visitor);
      return eff;
    };

    for (const fn of records) {
      const e = effectsIn(null, fn.path, null);
      fn.assigned = e.assigned; fn.writes = e.writes; fn.paramWrites = e.paramWrites; fn.calls = e.calls; fn.emits = e.emits; fn.opaque = e.opaque; fn.why = e.why;
      try { const g = regionsOf(fn.path); fn.regions = g.regions; fn.sites = g.sites; } catch (err) { fn.regions = []; fn.sites = []; mod.errors = (mod.errors || 0) + 1; }
      if (inspectFunction) inspectFunction(fn);
      fn.params = fn.path.node.params.length;
      // the names a component's setup() declares are visible to its template
      if (fn.name === 'setup' && fn.method) { const sp = fn.path; mod.tops.push((name) => (sp.scope.getBinding(name) ? classify(name, sp.scope) : null)); }
      mod.fns.set(fn.id, fn);
      const rank = fn.depth + (fn.method ? 50 : 0);
      const old = mod.byName.get(fn.name); if (!old || old.rank > rank) mod.byName.set(fn.name, { rank, fn });
      if (fn.method && !mod.methods.has(fn.name)) mod.methods.set(fn.name, fn);
    }
    // computed values and what they are computed from: const has = computed(() => ids.value.length > 0); computed: { has() { return this.ids.length } }
    // `sites`: for every path read, the places of its names in the file (for the language service)
    const readsIn = (fp, into, sites) => fp.traverse({
      'MemberExpression|OptionalMemberExpression|Identifier'(q) {
        if (q.isIdentifier() && !q.isReferencedIdentifier()) return;
        const t = pathOf(q.node); if (!t) return;
        const b0 = t.viaThis ? null : q.scope.getBinding(t.root);
        if (t.viaThis || !(b0 && (b0.scope.path === fp || b0.scope.path.isDescendant(fp)))) sites.push(segmentsOf(q.node).filter((x) => !/^(value|length|size)$/.test(x.name)).map((x) => offset + x.start));
        if (t.viaThis) { if (t.rest.length) into.add(plain(t.rest.join('.'))); q.skip(); return; }
        const b = q.scope.getBinding(t.root);
        if (b && (b.kind === 'module' || b.scope.path === fp || b.scope.path.isDescendant(fp))) { q.skip(); return; }
        if (!/^(Math|JSON|Object|Array|Number|String|Boolean|undefined|console|window|document)$/.test(t.root)) into.add(plain([t.root, ...t.rest].join('.').replace(/\.(length|size)$/, '')));
        q.skip();
      },
    });
    try {
      programPath.traverse({
        VariableDeclarator(p) {
          const init = bare(p.node.init); if (!init || init.type !== 'CallExpression' || p.node.id.type !== 'Identifier') return;
          // `const visible = defineModel()` is the property `modelValue` of the component, `defineModel('open')` the property `open`
          if ((bare(init.callee) || {}).name === 'defineModel') { const a = init.arguments[0]; mod.models.set(a && a.type === 'StringLiteral' ? a.value : 'modelValue', offset + p.node.id.start); return; }
          if ((bare(init.callee) || {}).name !== 'computed') return;
          const set = new Set(); const sites = []; readsIn(p.get('init'), set, sites); mod.computed.set(p.node.id.name, [...set]); mod.computedAt.set(offset + p.node.id.start, sites);
        },
        ObjectProperty(p) {
          if (p.node.computed || p.node.key.name !== 'computed' || !p.get('value').isObjectExpression()) return;
          for (const q of p.get('value').get('properties')) { if (!q.node.key || q.node.key.type !== 'Identifier') continue; const set = new Set(); const sites = []; readsIn(q, set, sites); mod.computed.set(q.node.key.name, [...set]); mod.computedAt.set(offset + q.node.key.start, sites); }
        },
      });
    } catch (e) { mod.errors = (mod.errors || 0) + 1; }
    // constants with a plain value (the constant evaluation of @babel/traverse), and where imported names come from
    for (const [name, b] of Object.entries(programPath.scope.bindings)) {
      if (b.kind === 'module') { const im = importOf(b); if (im) mod.importedNames.set(name, { ...im, pos: offset + b.identifier.start }); continue; }
      { const t = takenFrom(b); if (t) mod.members.set(name, t); }
      if (!b.constant || !b.path.isVariableDeclarator() || !b.path.node.init) continue;
      try { const ev = b.path.get('init').evaluate(); if (ev.confident && (ev.value === null || /^(string|number|boolean)$/.test(typeof ev.value))) mod.constants.set(name, ev.value); } catch (e) { /* not a constant */ }
    }
    // names visible to the template and to importers: the bindings of the top scope
    mod.tops.push((name) => (programPath.scope.getBinding(name) ? classify(name, programPath.scope) : null));
    for (const st of ast.program.body) {
      if (st.type === 'ImportDeclaration' && st.importKind !== 'type') for (const s of st.specifiers) if (!mod.imports.has(s.local.name)) mod.imports.set(s.local.name, st.source.value);
      if (st.type === 'ExportAllDeclaration') mod.reexportAll.push(st.source.value);
    }
    for (const fn of records) delete fn.path;
  }
  return mod;
}

// ---- a project: files, imports between them -------------------------------------------------------------------

function createProject(root, inspectFunction) {
  const mods = new Map();
  const moduleOf = (file) => {
    if (!mods.has(file)) { let text = null; try { text = fs.readFileSync(path.join(root, file), 'utf8').replace(MARK, ''); } catch (e) { text = null; } const m = text === null ? null : analyse(file, text, inspectFunction); if (m) m.text = text; mods.set(file, m); }
    return mods.get(file);
  };
  // the file of the project an import stands for, as { file, base (the same without extension and without /index) };
  // null when it leads outside the project. Resolved by TypeScript (language-service.js).
  let resolver = null;
  const resolveImport = (from, source) => {
    if (!resolver) resolver = createModuleResolver(root);
    const file = resolver(from, source);
    return file ? { file, base: file.replace(/\.\w+$/, '').replace(/\/index$/, '') } : null;
  };
  // the language service of the project, created when the first question is asked
  let service; const serviceOf = () => { if (service === undefined) service = process.env.UX_NO_LANGUAGE_SERVICE ? null : createService(root); return service; };
  // what the language service says a call target stands for; null when there is no place to ask at
  const answerOf = (file, t) => {
    if (!t || t.kind === 'local') return null;
    let pos = t.pos;
    // an import named without a place (asked by another tool): the place of that import in the file
    if (pos == null && t.kind === 'import') { const m = moduleOf(file); const im = m ? [...m.importedNames.values()].find((x) => x.source === t.source && x.imported === t.imported) : null; pos = im ? im.pos : null; }
    const sv = pos == null ? null : serviceOf();
    return sv ? sv.at(file, pos) : null;
  };
  // the function that starts at a place the language service named
  const recordAt = (d) => {
    const m = moduleOf(d.file); if (!m) return null;
    const fns = [...m.fns.values()];
    return fns.find((f) => f.name === d.name && f.from === d.line)
      || fns.filter((f) => f.name === d.name && f.from <= d.line && d.line <= f.to).sort((x, y) => (x.to - x.from) - (y.to - y.from))[0]
      || (/^(default|\(Anonymous function\))$/.test(d.name || '') ? fns.find((f) => f.from === d.line) : null) || null;
  };
  // The function a call target stands for, or null.
  //   function of the same file   the binding found by the scope analysis
  //   everything else             the language service: imports, re-exports, aliases, names handed back by a function,
  //                               members of objects, methods a child component exposes, auto-imported names
  //   without types               `this.load()` -> the method of the same component; a method called through a template
  //                               ref -> the child component the ref sits on. Only these two are read by rule, because a
  //                               component in plain JavaScript (Options API) and a ref declared as `ref()` carry no type.
  function follow(file, t) {
    const m = moduleOf(file); if (!m || !t) return null;
    if (t.kind === 'local') return m.fns.get(t.fn) || null;
    const a = answerOf(file, t);
    if (a && a.kind === 'function') return recordAt(a);
    if (a && a.kind !== 'none') return null; // a library, or a member with several implementations
    if (t.kind === 'this') return m.methods.get(t.name) || null;
    if (t.kind === 'ref') {
      // ref name -> element of the template -> the component file imported under that tag -> its method
      const tag = (m.refs.get(t.refName) || {}).tag; if (!tag) return null;
      const norm = (x) => x.replace(/-/g, '').toLowerCase();
      const name = [...m.importedNames.keys()].find((k) => norm(k) === norm(tag)); if (!name) return null;
      const r = resolveImport(file, m.importedNames.get(name).source);
      return r && r.file && r.file.endsWith('.vue') ? handlerOf(r.file, t.method) : null;
    }
    return null;
  }
  // a name used in the template of a component file: a name of the script (asked at its declaration), or a method of the component
  const handlerOf = (file, name) => {
    const m = moduleOf(file); if (!m) return null;
    for (const top of m.tops) { const t = top(name); const fn = t ? follow(file, t) : null; if (fn) return fn; }
    return m.methods.get(name) || null;
  };
  // effects of an expression written in the template: `visible = true`, `open(row)`, `() => { a = 1; b() }`
  const expressionEffects = (code) => {
    const src = String(code || '').trim(); const empty = { assigned: new Set(), paramWrites: [], calls: [] };
    if (!src) return { ...empty, parsed: true };
    for (const [text, shift] of [[src, 0], [`(${src})`, 1]]) {
      const ast = (() => { try { return babel.parse(text, { sourceType: 'module', allowReturnOutsideFunction: true, plugins: ['typescript'] }); } catch (e) { return null; } })();
      if (!ast) continue;
      const eff = { assigned: new Set(), paramWrites: [], calls: [], emits: [], code: src, places: new Map() };
      const wrote = (name, node) => { eff.assigned.add(name); const sg = segmentsOf(node).filter((x) => x.name !== 'value'); if (sg.length && !eff.places.has(name)) eff.places.set(name, sg[sg.length - 1].start - shift); };
      const only = ast.program.body.length === 1 && ast.program.body[0].type === 'ExpressionStatement' ? bare(ast.program.body[0].expression) : null;
      if (only && only.type === 'Identifier') { eff.calls.push({ kind: 'template', name: only.name, args: null, rel: only.start - shift }); return { ...eff, parsed: true }; }
      traverse(ast, {
        // `places`: where the written name stands inside the expression (`visible` of `dialog.visible = true`)
        AssignmentExpression(p) { const r = bare(p.node.right); if (r && r.type === 'BooleanLiteral' && r.value === false) return; const t = pathOf(p.node.left); if (t && !t.viaThis && !p.scope.getBinding(t.root)) wrote(plain([t.root, ...t.rest].join('.')), p.node.left); },
        UpdateExpression(p) { const t = pathOf(p.node.argument); if (t && !t.viaThis && !p.scope.getBinding(t.root)) wrote(plain([t.root, ...t.rest].join('.')), p.node.argument); },
        'CallExpression|OptionalCallExpression'(p) {
          const c = bare(p.node.callee);
          if (c.type === 'Identifier' && /^\$?emit$/.test(c.name)) { const ev = p.node.arguments[0]; if (ev && ev.type === 'StringLiteral') { eff.emits.push({ event: ev.value, args: p.node.arguments.slice(1).map((a) => text.slice(a.start, a.end)) }); return; } eff.opaque = true; }
          if (c.type === 'Identifier' && !p.scope.getBinding(c.name)) eff.calls.push({ kind: 'template', name: c.name, rel: c.start - shift, args: p.node.arguments.map((a) => text.slice(a.start, a.end)) });
          // store.open(row): a method of an object of the component
          if (/MemberExpression$/.test(c.type) && !c.computed && c.property.type === 'Identifier' && bare(c.object).type === 'Identifier' && !p.scope.getBinding(bare(c.object).name)) eff.calls.push({ kind: 'templateMember', root: bare(c.object).name, name: c.property.name, rel: c.property.start - shift, args: p.node.arguments.map((a) => text.slice(a.start, a.end)) });
        },
      });
      return { ...eff, parsed: true };
    }
    return { ...empty, parsed: false };
  };
  // The guards of a place inside a function, outermost first. A read of a parameter gets what the caller passed for it
  // (`arg`): the source text of the argument, null when nothing was passed, '(event)' for a handler named without a call.
  const bind = (guards, fn, args, byName) => guards.map((g) => (!g.reads ? g : { ...g, reads: g.reads.map((r) => (r.origin !== 'param' ? r : { ...r, arg: args ? (r.index < args.length ? args[r.index] : null) : byName && r.index === 0 ? '(event)' : byName ? null : '(unknown)' })) }));
  const guardsAt = (fn, at, args, byName) => bind((fn.regions || []).filter((r) => r.from <= at && at < r.to).sort((a, b) => a.from - b.from || b.to - a.to).map(({ from, to, ...g }) => ({ ...g, file: fn.file })), fn, args, byName);
  const guardsAtLine = (fn, line, args, byName) => { const st = (fn.sites || []).filter((x) => x.line === line).sort((a, b) => a.at - b.at)[0]; return st ? guardsAt(fn, st.at, args, byName) : []; };
  // Everything a handler can change. The functions it calls are followed to the end, with no limit on the number of levels:
  // a function is not read again under the same conditions, and not entered again while it is being read (recursion).
  //   assigned   component variables written (dotted paths)
  //   writes     the same, one entry per place, with the guards under which that place runs
  //   passed     template paths written through a parameter: handle(scope.row) + `row.status = x` -> scope.row.status
  //   ranges     every function that runs: { file, from, to, fn, chain (guards of the call that leads to it), args, byName }
  //   bases      modules whose functions are called (to recognise a dialog opened by calling an imported function)
  //   refCalls   methods called on a template element through its ref, when the element is not a component of the project
  //   opaque     something is called whose effect cannot be read here (an event sent to the parent, a function received as parameter)
  const effects = (file, start) => {
    // where the expression stands in the file (as the value of an attribute), to ask the language service at the names in it
    const base = (() => { if (!start.code) return -1; const m = moduleOf(file); const text = m ? m.text : ''; for (const q of ['"', "'"]) { const i = text.indexOf(`=${q}${start.code}${q}`); if (i >= 0) return i + 2; } return -1; })();
    const out = { assigned: new Set(), writes: [], passed: new Set(), passedWrites: [], ranges: [], bases: new Set(), baseCalls: [], refCalls: [], emits: [], loose: false, opaque: !!start.opaque, why: [] }; const seen = new Set(); const stack = new Set();
    // `home`: the component file whose variables a write belongs to (the page itself, or the child component a method of which was called)
    const walk = (eff, at, depth, args, byName, chain, fn, home) => {
      const here = (pos) => (fn && pos != null ? [...chain, ...guardsAt(fn, pos, args, byName)] : chain);
      eff.assigned.forEach((x) => out.assigned.add(x));
      if (eff.opaque) { out.opaque = true; (eff.why || []).forEach((x) => out.why.push(x)); }
      if (eff.writes && eff.writes.length) eff.writes.forEach((w) => out.writes.push({ name: w.name, guards: here(w.at), home, file: at, pos: w.pos, ...(w.value !== undefined ? { value: w.value } : {}) })); else eff.assigned.forEach((x) => out.writes.push({ name: x, guards: chain, home, file: at, pos: eff === start && base >= 0 && eff.places && eff.places.has(x) ? base + eff.places.get(x) : null }));
      if (args) for (const w of eff.paramWrites) { const a = args[w.index]; if (a && /^[\w$]+(\??\.[\w$]+)*$/.test(a.trim())) { const pth = `${a.trim().replace(/\?\./g, '.')}.${w.sub}`; out.passed.add(pth); out.passedWrites.push({ name: pth, guards: here(w.at) }); } }
      // an event sent to the component that uses `home`
      for (const e of eff.emits || []) out.emits.push({ component: home, event: e.event, args: e.args, guards: here(e.at) });
      for (const c of eff.calls) {
        const chain2 = here(c.at);
        if (c.kind === 'import' || c.kind === 'importMember') { const r = resolveImport(at, c.source); if (r) { out.bases.add(r.base); out.baseCalls.push({ base: r.base, guards: chain2 }); } }
        // a call written in the template is asked at its place in the template; a name the service has no answer for
        // (a component without types) is looked up among the names and methods of the component
        const placed = (c.kind === 'template' || c.kind === 'templateMember') && base >= 0 && c.rel != null ? { kind: 'member', name: c.name, pos: base + c.rel } : null;
        const answer = answerOf(at, placed || c);
        const target = placed && answer && answer.kind !== 'none' ? follow(at, placed) : c.kind === 'template' ? handlerOf(at, c.name) : c.kind === 'templateMember' ? null : follow(at, c);
        // what the call does cannot be read: a function a hook handed back that the service places neither in the project nor in a library, or a
        // member of a declared type that several places implement (a callback each page passes in)
        if (!target && ((c.kind === 'name' && c.hook && (!answer || answer.kind !== 'library')) || (answer && answer.kind === 'several'))) { out.opaque = true; out.why.push(answer && answer.kind === 'several' ? `a member of a declared type that ${answer.count} places implement: ${answer.name || c.name || c.method || ''}` : `a function handed back by a call that the service cannot place: ${c.name || ''}`); }
        // a method of something received as a parameter: read when the service leads to a function of the project, without
        // effect here when the service places it in a library (`e.stopPropagation()`), not readable otherwise
        if (!target && c.onParam && !(answer && answer.kind === 'library')) { out.opaque = true; out.why.push(`a method of something received as a parameter: ${c.onParam}.${c.name || c.method || ''}`); }
        // a method of an element that is not a component of the project (a dialog of the component library: modalRef.value.open()):
        // the element it is called on is kept, with its line in the template
        if (c.kind === 'ref' && !target) { const m = moduleOf(home); const el = m && m.refs.get(c.refName); if (el) out.refCalls.push({ file: home, line: el.line, tag: el.tag, method: c.method, guards: chain2 }); }
        // the same function called at two places is read twice when the conditions of the two calls differ (if (x) open(row); else open())
        const key = target ? `${target.id}|${chain2.map((g) => `${g.kind}:${g.negated ? '!' : ''}${g.text || ''}@${g.line || ''}`).join('&')}` : '';
        if (!target || stack.has(target.id) || seen.has(key) || (seen.size > 60 && seen.has(target.id))) continue;
        seen.add(key); seen.add(target.id);
        const passedArgs = c.ref ? null : (c.args || null); const named = c.kind === 'template' && !c.args;
        out.ranges.push({ file: target.file, from: target.from, to: target.to, fn: target, chain: chain2, args: passedArgs, byName: named });
        stack.add(target.id); walk(target, target.file, depth + 1, passedArgs, named, chain2, target, c.kind === 'ref' ? target.file : home); stack.delete(target.id);
      }
    };
    walk(start, file, 0, null, false, [], null, file);
    return out;
  };
  // Which variable or property the name at a place is: the place of its declaration as "file:offset", by the language
  // service; null when the service has no answer (no types) or the name belongs to a library.
  const variableAt = (file, pos) => { const sv = pos == null ? null : serviceOf(); const a = sv ? sv.at(file, pos) : null; return a && a.kind === 'function' ? `${a.file}:${a.start}` : null; };
  // The declaration of a name as the service gives it, without further steps: the name of an attribute on a component tag
  // (`<user-dialog :visible="x">`) and a read of that property inside the component have the same answer. A property that
  // the component declares with defineModel stands for the variable of that call.
  const propertyAt = (file, pos) => {
    const sv = pos == null ? null : serviceOf(); if (!sv) return [];
    return sv.declarations(file, pos).map((d) => { const m = d.what === 'property' ? moduleOf(d.file) : null; const model = m ? m.models.get(String(d.name).replace(/^['"]|['"]$/g, '')) : undefined; return `${d.file}:${model === undefined ? d.start : model}`; });
  };
  // The component file a tag of a template stands for: by the service at the place of the tag name; without an answer
  // (no types) the file imported under the name of the tag.
  const pascal = (tag) => tag.replace(/(^|-)([a-z])/g, (x, a, c) => c.toUpperCase());
  const componentOf = (file, pos, tag) => {
    const sv = serviceOf(); const a = sv ? sv.at(file, pos) : null;
    if (a && a.kind === 'function' && a.file.endsWith('.vue') && a.file !== file) return a.file;
    const m = moduleOf(file); const im = m ? (m.importedNames.get(tag) || m.importedNames.get(pascal(tag))) : null; const r = im ? resolveImport(file, im.source) : null;
    return r && r.file && r.file.endsWith('.vue') ? r.file : null;
  };
  // the property a variable declared with defineModel() stands for: { file, name }, or null for any other variable
  const modelOf = (key) => { const cut = key.lastIndexOf(':'); const m = moduleOf(key.slice(0, cut)); const hit = m ? [...m.models].find((x) => x[1] === Number(key.slice(cut + 1))) : null; return hit ? { file: key.slice(0, cut), name: hit[0] } : null; };
  // A variable declared inside a function exists once per call of that function: `const loading = ref(false)` inside
  // usePageTable() is a different variable in every component that calls it, although it is declared at one place.
  const perCall = new Map();
  const declaredPerCall = (key) => {
    if (!perCall.has(key)) { const cut = key.lastIndexOf(':'); const m = moduleOf(key.slice(0, cut)); const line = m ? m.text.slice(0, Number(key.slice(cut + 1))).split('\n').length : 0; perCall.set(key, !!m && [...m.fns.values()].some((fn) => fn.from <= line && line <= fn.to)); }
    return perCall.get(key);
  };
  // The variables a read depends on, given the places of the names of its path (`dialog.visible` -> dialog, visible):
  //   own       the declarations of those names
  //   all       the same, and for a computed value what it is computed from (two levels), in whichever file it is declared
  //   resolved  the first name of the path was found
  //   declared  where the service says those names are declared, as it stands (see propertyAt); `direct`: of the path itself
  const variablesRead = (file, places) => {
    const own = new Set(); const all = new Set(); const declared = new Set(); const direct = new Set(); let resolved = false;
    const add = (f, list, depth, first) => list.forEach((pos, i) => {
      propertyAt(f, pos).forEach((k) => { declared.add(k); if (first) direct.add(k); });
      const key = variableAt(f, pos); if (!key) return;
      if (first && i === 0) resolved = true;
      if (first) own.add(key);
      if (all.has(key)) return; all.add(key);
      const cut = key.lastIndexOf(':'); const df = key.slice(0, cut); const m = moduleOf(df); const from = m ? m.computedAt.get(Number(key.slice(cut + 1))) : null;
      if (from && depth < 2) from.forEach((sites) => add(df, sites, depth + 1, false));
    });
    add(file, places, 0, true);
    return { own, all, resolved, declared, direct };
  };
  // the variables a path really depends on: a computed value is replaced by what it is computed from (two levels)
  // A computed value that a composable hands back (`const { has } = useSelection()`) is looked up inside that composable;
  // the names it is computed from are those of the composable, which the page usually takes over under the same names.
  const sourcesOf = (file, p0) => {
    const out = new Set();
    const go = (f, p, d) => {
      const m = moduleOf(f); const root = p.split('.')[0];
      let c = m && m.computed.get(root); let home = f;
      if (!c && m && m.members.has(root) && d <= 2) { const t = m.members.get(root); const outer = follow(f, t.of); const om = outer ? moduleOf(outer.file) : null; if (om && om.computed.has(t.key)) { c = om.computed.get(t.key); home = outer.file; } }
      if (!c || d > 2) { out.add(p); return; }
      c.forEach((x) => go(home, x, d + 1));
    };
    go(file, p0, 0); return [...out];
  };
  // the value of a constant used in a file: its own, or an exported constant of the file it is imported from
  const constantOf = (file, name, hops = 0) => {
    const m = moduleOf(file); if (!m || hops > 3) return undefined;
    if (m.constants.has(name)) return m.constants.get(name);
    const im = m.importedNames.get(name); const r = im ? resolveImport(file, im.source) : null;
    if (r && r.file && !r.file.endsWith('.vue')) { const v = constantOf(r.file, im.imported, hops + 1); if (v !== undefined) return v; const tm = moduleOf(r.file); for (const src of (tm ? tm.reexportAll : [])) { const r2 = resolveImport(r.file, src); const v2 = r2 && r2.file ? constantOf(r2.file, im.imported, hops + 1) : undefined; if (v2 !== undefined) return v2; } }
    return undefined;
  };
  return { moduleOf, resolveImport, handlerOf, expressionEffects, effects, follow, guardsAtLine, sourcesOf, constantOf, variableAt, variablesRead, declaredPerCall, propertyAt, componentOf, modelOf };
}

module.exports = { createProject, analyse, pathOf, plain, segmentsOf };
