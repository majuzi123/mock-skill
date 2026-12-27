'use strict';

// A schema-generated input can still be identified by its name or by a field
// declaration in the component's imported grid schema. Validate the key again
// against both requests at execution time. Never persist the recorded values.
const fs = require('fs');
const path = require('path');
// Resolve the DOM parser alongside compiler-sfc, including non-hoisted installs.
const { parse } = require('module').createRequire(require.resolve('@vue/compiler-sfc'))('@vue/compiler-dom');

function formOf(html) {
  const found = [];
  for (const [fragment] of html.matchAll(/<form\b[^>]*>[\s\S]*?<\/form>/gi)) {
    const fields = [], buttons = [];
    const visit = (n) => {
      if (n.type === 1) {
        const attr = (name) => n.props.find((p) => p.name === name)?.value?.content;
        if (n.tag === 'button') {
          const text = n.loc.source.replace(/<[^>]*>/g, '').replace(/\s+/g, ' ').trim();
          if (/^(查询|搜索|search|query)$/i.test(text.replace(/\s/g, ''))) buttons.push(text);
        }
        if (n.tag === 'input' && ['text', 'search'].includes(attr('type') || 'text') &&
            !attr('role') && !attr('data-range') && !n.props.some((p) => ['disabled', 'readonly'].includes(p.name))) {
          fields.push({ key: attr('codefield') || attr('name'), placeholder: attr('placeholder') });
        }
      }
      for (const child of n.children || []) visit(child);
    };
    visit(parse(fragment, { onError: () => {} }));
    if (buttons.length === 1 && fields.length) found.push({ fields, label: buttons[0] });
  }
  return found.length === 1 ? found[0] : null;
}

function schemaKeys(root, file, source) {
  // Follow the exact schema factory called by this page, not other forms in the module.
  const name = source.match(/\bschema:\s*(\w*GridFormSchema)\(\)/)?.[1];
  if (!name) return [];
  const rel = [...source.matchAll(/import\s*\{([^{}]+)\}\s*from\s*['"](\.[^'"]+)['"]/g)]
    .find((m) => m[1].split(',').map((s) => s.trim()).includes(name))?.[2];
  if (!rel) return [];
  const base = path.resolve(root, path.dirname(file), rel);
  const moduleFile = [base, base + '.ts', base + '.js'].find((f) => fs.existsSync(f) && fs.statSync(f).isFile());
  if (!moduleFile || !fs.realpathSync(moduleFile).startsWith(fs.realpathSync(root) + path.sep) ||
      fs.statSync(moduleFile).size > 1024 * 1024) return [];
  let ast;
  try {
    ast = require('@babel/parser').parse(fs.readFileSync(moduleFile, 'utf8'), { sourceType: 'module', plugins: ['typescript'] });
  } catch { return []; }
  const fn = ast.program.body.map((x) => x.declaration).find((x) => x?.type === 'FunctionDeclaration' && x.id.name === name);
  const returns = fn?.body.body.filter((s) => s.type === 'ReturnStatement') || [];
  const items = returns.length === 1 && returns[0].argument?.elements;
  if (!items || !items.every((x) => x?.type === 'ObjectExpression')) return [];
  const prop = (item, key) => item.properties.find((p) => p.key?.name === key)?.value?.value;
  return items.filter((i) => prop(i, 'component') === 'Input').map((i) => prop(i, 'fieldName'));
}

function identify(form, schema, source, visible) {
  if (!form) return null;
  const button = 'form button:visible:has-text(' + JSON.stringify(form.label) + ')';
  const prefix = 'form:has(button:has-text(' + JSON.stringify(form.label) + ')) ';
  for (const [i, field] of form.fields.entries()) {
    let key = field.key;
    let selector;
    if (key && form.fields.filter((f) => f.key === key).length === 1) {
      selector = prefix + 'input:is([name=' + JSON.stringify(key) + '],[codefield=' + JSON.stringify(key) + '])';
    } else if (!key && schema.length === form.fields.length && schema[i]) {
      key = schema[i];
      selector = prefix + 'input:is([type=text],[type=search],:not([type])):not([readonly],[disabled],[role],[data-range]) >> nth=' + i;
    } else if (!key && field.placeholder && form.fields.filter((f) => f.placeholder === field.placeholder).length === 1) {
      const matches = [...source.matchAll(/\bfield:\s*['"](\w+)['"]\s*,\s*itemRender:\s*\{\s*name:\s*['"]VxeInput['"][^}]*?placeholder:\s*['"]([^'"]+)['"]/g)]
        .filter((m) => m[2] === field.placeholder);
      if (matches.length !== 1) continue;
      key = matches[0][1];
      selector = prefix + 'input[placeholder=' + JSON.stringify(field.placeholder) + ']';
    }
    if (selector && visible.includes(key)) return { key, selector, button, label: form.label };
  }
  return null;
}

function observedFields(dir, collection, html) {
  const file = path.join(dir, 'seeds.json');
  if (!fs.existsSync(file)) return [];
  const [method, url] = collection.endpoint.split(' ');
  const seeds = Object.entries(JSON.parse(fs.readFileSync(file, 'utf8')))
    .filter(([k]) => k.startsWith(method + ' ') && k.endsWith(url));
  if (seeds.length !== 1) return [];
  const data = seeds[0][1].body;
  const rows = collection.items ? collection.items.split('.').reduce((v, k) => v?.[k], data) : data;
  if (!Array.isArray(rows)) return [];
  return Object.entries(rows[0] || {}).filter(([k, v]) => /^[a-zA-Z_]\w*$/.test(k) &&
    !/^(id|password|token|constructor|prototype)$/i.test(k) && typeof v === 'string' &&
    v.length > 1 && html.includes(v)).map(([k]) => k);
}

// Only trust a static, flat column order. For dynamic or nested columns we
// keep the general result selector and let the ordered control reject ambiguity.
function columnOf(source, field) {
  const root = require('@vue/compiler-sfc').parse(source).descriptor.template?.ast;
  const tables = [];
  function visit(n) {
    if (n.tag === 'el-table') tables.push(n);
    for (const child of n.children || []) visit(child);
  }
  if (root) visit(root);
  if (tables.length !== 1) return null;
  const columns = tables[0].children.filter((n) => n.type === 1);
  if (columns.some((n) => n.tag !== 'el-table-column' ||
      n.props.some((p) => ['if', 'else', 'else-if', 'for', 'fixed'].includes(p.name) || p.arg?.content === 'fixed') ||
      n.children.some((c) => c.tag === 'el-table-column'))) return null;
  const hits = columns.filter((n) => n.props.some((p) => p.name === 'prop' && p.value?.content === field));
  return hits.length === 1 ? columns.indexOf(hits[0]) + 1 : null;
}

function enrich(root, run, route, file, collection, nodes, bindings) {
  if (!collection?.endpoint || !/^(GET|POST) \//.test(collection.endpoint)) return;
  const dir = path.join(run, '5-render/endpoints', route.replace(/[^\w]+/g, '_').replace(/^_|_$/g, '') || 'root');
  if (!fs.existsSync(path.join(dir, 'baseline.html'))) return;
  const html = fs.readFileSync(path.join(dir, 'baseline.html'), 'utf8');
  const keys = observedFields(dir, collection, html);
  if (!keys.length) return;
  const queries = nodes.filter((f) => f.route === route && f.op === 'query');
  if (queries.length === 1) {
    const q = queries[0], binding = bindings[q.id];
    if (q.api && q.api !== collection.endpoint) return;
    const searches = binding.search || [];
    const exact = searches.find((s) => keys.includes(s.key) && searches.filter((x) => s.key === x.key).length === 1);
    if (!exact || !/搜索|查询|search|query/i.test(q.label)) return;
    binding.searchField = { ...exact };
    const column = columnOf(fs.readFileSync(path.join(root, file), 'utf8'), exact.key);
    if (column) binding.searchField.column = column;
    if (!q.api) {
      q.api = collection.endpoint;
      q.apis.push(q.api);
      q.observedQuery = true;
    }
    return;
  }
  if (queries.length || collection.via !== 'observed') return;
  const form = formOf(html);
  if (!form) return;
  const source = fs.readFileSync(path.join(root, file), 'utf8');
  const match = identify(form, schemaKeys(root, file, source), source, keys);
  if (!match) return;
  const { key, selector, button, label } = match;
  const id = route + '#query', api = collection.endpoint;
  nodes.push({ id, route, label, op: 'query', api, apis: [api], entity: route, reads: [key], writes: [],
    predicates: [], effects: {}, outcomes: ['success'], preconditions: [], observedQuery: true, evidence: [] });
  bindings[id] = { entry: 'search', entries: ['search'], buttons: { search: { label, action: { click: button } } },
    inputs: [], edges: [], overlays: [], fields: [key], search: [{ key, selector }],
    autoSearch: /submitOnChange:\s*true\b/.test(source), observed: { state: path.relative(run, path.join(dir, 'baseline.html')) } };
}

module.exports = { formOf, identify, schemaKeys, enrich, columnOf };
