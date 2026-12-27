'use strict';

// Retain only unconditional, unambiguous scalar assignments in the handler itself.
// Never execute application code to discover a value.
const { createProject, pathOf, plain } = require('./script-ast');

function inspect(fn) {
  fn.assignments = [];
  // A shared submit often selects an imported API by testing form.id.
  // Accept only a locally bound function actually invoked with that same form.
  fn.conditionalUpdates = [];
  fn.path.traverse({
    VariableDeclarator(p) {
      const { id, init } = p.node;
      if (id.type !== 'Identifier' || init?.type !== 'ConditionalExpression') return;
      const { test, consequent, alternate } = init;
      if (test.type !== 'BinaryExpression' || !['==', '===', '!=', '!=='].includes(test.operator) ||
          !(test.right.type === 'NullLiteral' || (test.right.type === 'Identifier' && test.right.name === 'undefined'))) return;
      const field = pathOf(test.left);
      if (field?.rest.at(-1) !== 'id') return;
      const update = test.operator.startsWith('!') ? consequent : alternate;
      const binding = p.scope.getBinding(id.name);
      if (update.type !== 'Identifier' || p.scope.getBinding(update.name)?.kind !== 'module' ||
          !binding?.constant || binding.referencePaths.length !== 1) return;
      const ref = binding.referencePaths[0], call = ref.parentPath.node;
      if (call.type !== 'CallExpression' || call.callee !== ref.node) return;
      const data = pathOf(call.arguments[0]);
      if (!data || data.root !== field.root || data.rest.join('.') !== field.rest.slice(0, -1).join('.')) return;
      fn.conditionalUpdates.push(update.name);
    },
  });
  const body = fn.path.node.body.body;
  const arg = body?.length === 1 && body[0].type === 'ReturnStatement' && body[0].argument?.arguments?.[0];
  if (arg?.type === 'ObjectExpression' && arg.properties.every((p) => p.type === 'ObjectProperty' && !p.computed)) {
    const literal = (key) => arg.properties.find((p) => p.key.name === key)?.value.value;
    const method = String(literal('method')).toUpperCase(), url = literal('url');
    if (['PUT', 'PATCH'].includes(method) && typeof url === 'string' && /^\/?[\w/-]+$/.test(url))
      fn.updateRequest = { method, url };
  }
  fn.path.traverse({
    Function(p) { p.skip(); },
    AssignmentExpression(p) {
      const target = pathOf(p.node.left);
      if (!target) return;
      const name = plain([target.root, ...target.rest].filter(Boolean).join('.'));
      const binding = p.scope.getBinding(target.root);
      if (binding && binding.kind !== 'param' && binding.scope.getFunctionParent() === fn.path.scope) return;
      const direct = p.parentPath.isExpressionStatement() && p.parentPath.parentPath === fn.path.get('body');
      const row = { name };
      fn.assignments.push(row);
      if (!direct || p.node.operator !== '=') return;
      const rhs = p.get('right');
      if (rhs.isIdentifier()) row.constant = rhs.node.name;
      else if (rhs.isLiteral() || rhs.isUnaryExpression({ operator: '-' })) {
        const v = rhs.evaluate();
        if (v.confident && ['number', 'boolean', 'string'].includes(typeof v.value)) row.value = v.value;
      }
    },
  });
}

function analyseValues(root) {
  const project = createProject(root, inspect);
  return (file) => {
    const mod = project.moduleOf(file);
    const updateFor = (handler, list) => {
      const choices = mod.byName.get(handler)?.fn.conditionalUpdates;
      if (choices?.length !== 1 || !list?.startsWith('GET /')) return;
      const imp = mod.importedNames.get(choices[0]);
      const target = imp && project.resolveImport(file, imp.source);
      const fn = target && project.moduleOf(target.file)?.byName.get(imp.imported)?.fn;
      const req = fn?.updateRequest;
      if (!req) return;
      const pathname = list.slice(4);
      if (req.url.startsWith('/') ? pathname !== req.url : !pathname.endsWith('/' + req.url)) return;
      return { api: req.method + ' ' + pathname, file: target.file, handler: imp.imported, line: fn.from };
    };
    return { byName: mod.byName, updateFor, constants: { get: (name) => project.constantOf(file, name) } };
  };
}

// A publish endpoint plus a named state is a hypothesis about a server mutation.
// Keep that separate from an actual assignment found in the component.
function effectsFor(entry, op, api, module, predicates) {
  const effects = {};
  const evidence = [];
  const fn = module.byName.get(entry.handler)?.fn;
  const writes = fn?.assignments || [];
  for (const w of writes) {
    if (writes.filter((x) => x.name === w.name).length !== 1) continue;
    const value = w.constant ? module.constants.get(w.constant) : w.value;
    if (value == null) continue;
    const field = w.name.split('.').pop();
    if (!predicates.some((g) => g.path === w.name)) continue;
    effects[field] = value;
    evidence.push({ field, value, path: w.name, basis: 'assignment', handler: fn.name, file: entry.file });
  }
  if (['publish', 'revoke'].includes(op) && /^(POST|PATCH|PUT) /.test(api || '')) {
    const suffix = op === 'publish' ? 'PUBLISHED' : 'REVOKED';
    for (const guard of predicates) {
      if (!/status$/i.test(guard.field) || !/_PUBLISHED$/.test(guard.constant || '')) continue;
      const symbol = guard.constant.replace(/PUBLISHED$/, suffix);
      const value = module.constants.get(symbol);
      if (value == null || Object.hasOwn(effects, guard.field)) continue;
      effects[guard.field] = value;
      evidence.push({ field: guard.field, value, basis: 'inferred-lifecycle', symbol, file: entry.file });
    }
  }
  return { effects, effectEvidence: evidence };
}

module.exports = { analyseValues, effectsFor };
