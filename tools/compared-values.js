'use strict';

// The values a source file compares a name with. A page shows a different branch when a field of a response holds
// another of the values its code asks for ("status === 'rejected'", "case 2:", "[1, 2].includes(row.type)"), and
// the recording holds only the values the backend happened to return. Read from the syntax tree of the templates'
// expressions and of the scripts, never from the text:
//   x.name === 'a'   x.name != 3   'a' === name          comparison with a literal
//   switch (x.name) { case 'a': ... }                     the cases of a switch
//   ['a', 'b'].includes(x.name)                           a list of literals asked for the name
// The name is the last property of the expression (or a bare identifier); which response it belongs to is decided
// by the caller, which knows the files that mention each response field. A value given through a constant or an
// enum member is not a literal and is not found here.
//
// valuesIn(root, file) -> Map(name -> [{ value, line }])   (cached per file; a file that cannot be parsed gives null)

const fs = require('fs');
const path = require('path');
const babel = require('@babel/parser');

// JSX and TypeScript's <T>x casts cannot both be read: JSX only where the file says so
const pluginsFor = (jsx) => ['typescript', 'decorators-legacy', ...(jsx ? ['jsx'] : [])];
const PLUGINS = pluginsFor(false);
const cache = new Map();

const literal = (n) => {
  if (!n) return undefined;
  if (n.type === 'StringLiteral' || n.type === 'NumericLiteral' || n.type === 'BooleanLiteral') return { value: n.value };
  if (n.type === 'UnaryExpression' && n.operator === '-' && n.argument.type === 'NumericLiteral') return { value: -n.argument.value };
  if (n.type === 'TemplateLiteral' && n.expressions.length === 0) return { value: n.quasis[0].value.cooked };
  return undefined;
};
const unwrap = (n) => { while (n && ['TSNonNullExpression', 'TSAsExpression', 'ParenthesizedExpression', 'ChainExpression'].includes(n.type)) n = n.expression; return n; };
const nameOf = (n) => {
  n = unwrap(n);
  if (!n) return null;
  if (n.type === 'Identifier') return n.name;
  if ((n.type === 'MemberExpression' || n.type === 'OptionalMemberExpression')) {
    if (!n.computed && n.property.type === 'Identifier') return n.property.name === 'value' ? nameOf(n.object) : n.property.name; // a ref: status.value
    if (n.computed && n.property.type === 'StringLiteral') return n.property.value;
  }
  return null;
};

function collect(ast, lineOffset, out) {
  const add = (name, lit, node) => {
    if (!name || !lit) return;
    if (!out.has(name)) out.set(name, []);
    const list = out.get(name);
    if (!list.some((x) => x.value === lit.value)) list.push({ value: lit.value, line: (node.loc ? node.loc.start.line : 0) + lineOffset });
  };
  const walk = (n) => {
    if (!n || typeof n.type !== 'string') return;
    if (n.type === 'BinaryExpression' && ['===', '==', '!==', '!='].includes(n.operator)) {
      add(nameOf(n.left), literal(n.right), n);
      add(nameOf(n.right), literal(n.left), n);
    } else if (n.type === 'SwitchStatement') {
      const name = nameOf(n.discriminant);
      for (const c of n.cases) add(name, literal(c.test), c);
    } else if ((n.type === 'CallExpression' || n.type === 'OptionalCallExpression') && n.arguments.length === 1) {
      const callee = unwrap(n.callee);
      if (callee && (callee.type === 'MemberExpression' || callee.type === 'OptionalMemberExpression') && !callee.computed && callee.property.name === 'includes' && unwrap(callee.object).type === 'ArrayExpression') {
        const name = nameOf(n.arguments[0]);
        for (const e of unwrap(callee.object).elements) add(name, literal(e), n);
      }
    }
    for (const k of Object.keys(n)) {
      if (k === 'loc' || k === 'start' || k === 'end' || k.endsWith('Comments')) continue;
      const v = n[k];
      if (Array.isArray(v)) v.forEach(walk);
      else if (v && typeof v === 'object') walk(v);
    }
  };
  walk(ast);
}

// the expressions of a template: directive values and {{ }} (the compiler's own tree)
function templateExpressions(node, out) {
  if (!node) return;
  if (node.type === 5 && node.content && node.content.content) out.push({ code: node.content.content, line: node.loc.start.line }); // interpolation
  for (const p of node.props || []) {
    if (p.type !== 7 || !p.exp || !p.exp.content) continue; // directive
    if (p.name === 'for') { const m = /\s(?:in|of)\s([\s\S]*)$/.exec(p.exp.content); if (m) out.push({ code: m[1], line: p.loc.start.line }); continue; }
    if (p.name === 'slot') continue;
    out.push({ code: p.exp.content, line: p.loc.start.line, statement: p.name === 'on' });
  }
  for (const c of node.children || []) templateExpressions(c, out);
  for (const b of node.branches || []) templateExpressions(b, out);
}

function valuesIn(root, file) {
  const full = path.join(root, file);
  if (cache.has(full)) return cache.get(full);
  let out = new Map();
  try {
    const text = fs.readFileSync(full, 'utf8').replace(/ data-(?:u|uxb)="[^"]*"/g, '');
    if (file.endsWith('.vue')) {
      const { parse } = require('@vue/compiler-sfc');
      const { descriptor } = parse(text, { filename: file });
      for (const s of [descriptor.script, descriptor.scriptSetup]) {
        if (s && s.content) collect(babel.parse(s.content, { sourceType: 'module', plugins: pluginsFor(/sx$/.test(s.lang || '')), errorRecovery: true }), s.loc.start.line - 1, out);
      }
      if (descriptor.template && descriptor.template.ast) {
        const exps = []; templateExpressions(descriptor.template.ast, exps);
        for (const e of exps) {
          // one expression that cannot be read (a statement list in a handler, a filter) leaves the others readable
          try { collect(e.statement ? babel.parse(e.code, { sourceType: 'module', plugins: PLUGINS, errorRecovery: true, allowReturnOutsideFunction: true }) : babel.parseExpression(e.code, { plugins: PLUGINS }), e.line - 1, out); }
          catch (err) { try { collect(babel.parse(e.code, { sourceType: 'module', plugins: PLUGINS, errorRecovery: true, allowReturnOutsideFunction: true }), e.line - 1, out); } catch (err2) { /* not an expression of the language */ } }
        }
      }
    } else if (/\.(?:[cm]?[jt]sx?)$/.test(file)) {
      collect(babel.parse(text, { sourceType: 'module', plugins: pluginsFor(/sx$/.test(file)), errorRecovery: true }), 0, out);
    }
  } catch (e) { out = null; }
  cache.set(full, out);
  return out;
}

module.exports = { valuesIn };
