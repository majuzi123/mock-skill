'use strict';

// One projection for planning, one for grounding. Button and block ids are local to a route.
const fs = require('fs');
const path = require('path');
const { parse } = require('@vue/compiler-sfc');
const { analyse } = require('./script-ast');
const { analyseValues, effectsFor } = require('./function-effects');
const { buildPage, edgesOf } = require('./block-graph');

const uniq = (xs) => [...new Set(xs.filter(Boolean))];
const names = {
  create: /新增|新建|添加|创建|\b(create|add|new)\b/i, update: /编辑|修改|\b(edit|update)\b/i,
  delete: /删除|移除|\b(delete|remove)\b/i, revoke: /撤回|撤销|\brevoke\b/i,
  publish: /发布|\bpublish\b/i, query: /搜索|查询|刷新|\b(search|query|refresh)\b/i,
  preview: /查看|预览|详情|\b(view|preview|details?)\b/i, import: /导入|\bimport\b/i,
  export: /导出|\bexport\b/i, 'reset-password': /重置密码|reset.?password/i,
};
const verb = (s) => Object.keys(names).find((k) => names[k].test(s));
const endpointOf = (b) => uniq([...(b.apis || []), ...b.edges.flatMap((e) => e.needs.map((n) =>
  n.match(/^((?:GET|POST|PUT|PATCH|DELETE) \/\S+) succeeds$/)?.[1]))]);

// A text input of a dialog is addressed by its placeholder or by the static label of its form item,
// whichever names exactly one input of that dialog. Both are scoped by the ARIA dialog role, not by
// a UI library class name, so a search field of the page with the same text is not matched.
function inputSelector(placeholder, label) {
  const ok = (s) => s && !/["']/.test(s);
  if (ok(placeholder)) return { by: 'placeholder', selector: 'xpath=//*[@role="dialog"]//input[@placeholder="' + placeholder + '"]' };
  if (ok(label)) return { by: 'label', selector: 'xpath=//*[@role="dialog"]//label[normalize-space()="' + label.trim() +
    '"]/ancestor::*[.//input][1]//input' };
  return null;
}

function templateInfo(src) {
  const buttons = new Map(), found = [], filters = [], dictionaries = [];
  function walk(n, guards, dialog, label) {
    if (n.type === 1) {
      const attrs = n.props.filter((p) => p.type === 7);
      const text = (name) => n.props.find((p) => p.type === 6 && p.name === name)?.value?.content;
      if (/^(?:el-|a-|t-)?(?:dialog|drawer|modal)$/i.test(n.tag)) dialog = n.loc.start.line;
      if (/form-?item$/i.test(n.tag)) label = text('label');
      if (dialog && /^dict-?select$/i.test(n.tag) && /^[\w-]+$/.test(text('code') || '')) {
        const model = attrs.find((p) => p.name === 'model')?.exp?.content;
        if (model) dictionaries.push({ dialog, field: model.split('.').pop(), code: text('code') });
      }
      if (/^(?:el-|a-|t-)?input$/i.test(n.tag)) {
        const field = attrs.find((p) => p.name === 'model')?.exp?.content;
        if (field && !n.props.some((p) => ['disabled', 'readonly', 'type'].includes(p.arg?.content || p.name))) {
          const input = { field, dialog, line: n.loc.start.line, placeholder: text('placeholder'), label };
          if (dialog) found.push(input);
          else if (input.placeholder && !attrs.some((p) => p.name === 'on' && ['input', 'change'].includes(p.arg?.content))) {
            filters.push(input);
          }
        }
      }
      const perm = attrs.find((p) => /perm|auth/i.test(p.name))?.exp?.content;
      guards = guards.concat(attrs.filter((p) => ['if', 'else-if', 'show'].includes(p.name)).map((p) => p.exp?.content));
      const click = attrs.find((p) => p.name === 'on' && p.arg?.content === 'click');
      if (click) buttons.set(n.loc.start.line, {
        dialog, permission: perm?.match(/[\w-]+(?::[\w-]+)+/)?.[0], guards,
        disabled: attrs.find((p) => p.arg?.content === 'disabled')?.exp?.content,
      });
    }
    for (const child of n.children || []) walk(child, guards, dialog, label);
  }
  const ast = parse(src).descriptor.template?.ast;
  if (ast) walk(ast, []);
  const inputs = [], unaddressed = [];
  for (const { placeholder, label, ...at } of found) {
    const once = (k, v) => v && found.filter((x) => x.dialog === at.dialog && x[k] === v).length === 1;
    const selector = inputSelector(once('placeholder', placeholder) && placeholder, once('label', label) && label);
    if (selector) inputs.push({ ...at, ...selector }); else unaddressed.push(at);
  }
  const search = filters.flatMap(({ field, placeholder, label }) => {
    if (filters.filter((f) => f.placeholder === placeholder).length !== 1) {
      if (!label || filters.filter((f) => f.label === label).length !== 1 || label.includes('"')) return [];
      const key = field.match(/^(?:\w+\.)*(\w+)$/)?.[1];
      return key ? [{ key, selector: 'xpath=//form[not(ancestor::*[@role="dialog"])]//label[normalize-space()="' +
        label + '"]/ancestor::*[.//input][1]//input' }] : [];
    }
    const key = field.match(/^(?:\w+\.)*(\w+)$/)?.[1];
    return key ? [{ key, selector: 'input[placeholder=' + JSON.stringify(placeholder) + ']' }] : [];
  });
  return { buttons, inputs, unaddressed, search, dictionaries };
}

// Parse only simple equality guards. An unresolved expression stays in the graph as text.
function predicate(text, constants) {
  const negative = text.startsWith('!(') && text.endsWith(')');
  const parts = (negative ? text.slice(2, -1) : text).trim().match(/^([\w$]+(?:\.[\w$]+)*)\s*([!=]==?)\s*([\w$-]+|"[^"]*"|'[^']*')$/);
  if (!parts) return null;
  const [, path, op, rhs] = parts;
  const field = path.split('.').pop();
  if (typeof constants === 'string') constants = analyse('input.js', constants).constants;
  const constant = /^[a-z_$]/i.test(rhs) && constants.get(rhs) !== undefined ? rhs : undefined;
  if (!constant && !/^(?:-?\d+|true|false|"[^"]*"|'[^']*')$/.test(rhs)) return null;
  const value = constant ? constants.get(rhs) : /^['"]/.test(rhs) ? rhs.slice(1, -1) : JSON.parse(rhs);
  return { field, path, value, constant, equals: op.startsWith('=') !== negative, text };
}

function project(root, route, page, flow, inspect = analyseValues(root)) {
  const scripts = new Map();
  const templates = new Map();
  const groups = new Map();
  const sources = new Map();
  const skipped = [];
  const buttons = page.buttons;
  const edges = page.edges || edgesOf(page);
  const links = flow.links?.[page.file] || [];
  const listLink = links.find((l) => /^(GET|POST) /.test(l.endpoint) && /^(list|rows|tableData|dataList|records)$/i.test(l.target) && !l.derived);
  const list = listLink?.endpoint;
  const lookup = (b) => {
    if (!templates.has(b.file)) {
      const text = fs.readFileSync(path.join(root, b.file), 'utf8');
      templates.set(b.file, templateInfo(text));
      scripts.set(b.file, inspect(b.file));
      sources.set(b.file, text);
    }
    if (b.action.or && !sources.get(b.file).includes('data-uxb="')) b.action = { click: b.action.or };
    return templates.get(b.file).buttons.get(b.line) || {};
  };
  for (const b of buttons) {
    const { permission, guards = [], disabled } = lookup(b);
    const suffix = permission?.split(':').pop();
    const direct = endpointOf(b);
    const write = direct.find((s) => /^(POST|PUT|DELETE|PATCH) /.test(s));
    const label = b.label.replace(/^\(icon\) /, '');
    const nested = page.kinds[b.inside] === 'overlay';
    const generic = /^(确定|确认|保存|取消|关闭|重置|提交|ok|cancel|save|submit|close|confirm)$/i.test(label);
    const method = write?.split(' ')[0];
    const matches = Object.keys(names).filter((k) => names[k].test(label));
    const op = suffix ? (verb(suffix) || suffix) : (!nested && !generic &&
      ((matches.length === 1 && matches[0]) || (method && (verb(write.split('/').pop()) ||
        ({ DELETE: 'delete', POST: 'create', PUT: 'update', PATCH: 'update' })[method]))));
    if (!op || b.registryOnly) { skipped.push(b.id); continue; }
    const entity = permission?.split(':').slice(0, -1).join(':') || route;
    const key = permission || (route + '#' + op + (write ? '@' + write : ''));
    if (!groups.has(key)) groups.set(key, { op, entity, permission, entries: [] });
    groups.get(key).entries.push({ b, guards: uniq(guards), disabled });
  }
  const functions = [], bindings = {};
  for (const { op, entity, permission, entries } of groups.values()) {
    let id = route + '#' + op;
    if (bindings[id]) id += '-' + entries[0].b.id;
    const main = entries.map((e) => e.b);
    const overlays = uniq(main.flatMap((b) => [...b.predicted, ...edges.filter((e) => e.button === b.id && e.status === 'confirmed').map((e) => e.block)]))
      .filter((u) => page.kinds[u] === 'overlay');
    const inner = buttons.filter((b) => overlays.includes(b.inside));
    const members = [...main, ...inner];
    // "POST /x/update" is an update, "POST /x/doEdit" says nothing about which of the two it is.
    let shared = [];
    const named = (ep) => verb(ep.replace(/ succeeds$/, '').split('/').pop());
    const matches = (ep) => !(op === 'create' && (/^(PUT|PATCH) |^GET .*\/form$/.test(ep) || (/^POST /.test(ep) && named(ep) === 'update'))) &&
      !(op === 'update' && /^POST /.test(ep) && named(ep) !== 'update' && !shared.includes(ep.replace(/ succeeds$/, '')));
    let direct = members.flatMap(endpointOf).filter(matches);
    const isWrite = (ep) => /^(POST|PUT|PATCH) /.test(ep);
    // An edit form without a write of its own saves through the request of the shared submit button.
    const sharedSave = op === 'update' && !direct.some(isWrite) ? uniq(inner.flatMap(endpointOf).filter((ep) => isWrite(ep) && !named(ep) && ep !== list)) : [];
    if (sharedSave.length === 1) direct = direct.concat(shared = sharedSave);
    // A refresh control in a detail panel can load a different resource than the page list.
    const loadsList = list && (direct.includes(list) || main.some((b) => b.writes?.includes(listLink.target)));
    const queryApi = op === 'query' && (loadsList ? list : direct.find((ep) => /^GET .*\{[^}]*\}/.test(ep)) ||
      direct.find((ep) => ep.startsWith('GET ')) || (!direct.length && list));
    const apis = uniq([...direct, queryApi]);
    const core = queryApi ||
      apis.find((ep) => !ep.startsWith('GET ') && ep !== list) ||
      apis.find((ep) => !ep.endsWith('/options') && ep !== list);
    const subEdges = edges.filter((e) => members.some((b) => b.id === e.button) &&
      !e.needs.some((n) => !matches(n)));
    const states = uniq([...main.map((b) => b.inside), ...overlays, ...subEdges.map((e) => e.block)]);
    const controls = (re) => inner.find((b) => re.test(b.label.replace(/\s/g, '')))?.id;
    const entry = entries.find((e) => !e.disabled) || entries[0];
    const preconditions = entries.map((e) => ({ button: e.b.id, all: uniq([...e.guards, e.disabled && '!(' + e.disabled + ')']) }));
    const predicates = preconditions.flatMap((p, i) => p.all.map((g) =>
      predicate(g, scripts.get(entries[i].b.file).constants)).filter(Boolean));
    const writes = uniq(members.flatMap((b) => b.writes || []));
    const reads = uniq(preconditions.flatMap((p) => p.all.flatMap((s) => s.match(/[\w$]+(?:\.[\w$]+)+/g) || [])));
    const node = {
      id, route, op, entity, permission, label: entry.b.label, preconditions, predicates, reads, writes,
      api: core, apis: uniq([core, ...apis]), effects: {}, outcomes: uniq(['success', core && 'failure', overlays.length && 'cancel']),
      evidence: main.map((b) => ({ button: b.id, file: b.file, line: b.line, handler: b.handler })),
    };
    functions.push(node);
    const submit = controls(/^(确定|确认|提交|保存|save|submit|ok|confirm)$/i);
    const submitButton = inner.find((b) => b.id === submit);
    const dialog = submitButton && lookup(submitButton).dialog;
    const inDialog = (xs) => dialog ? xs.filter((x) => x.dialog === dialog) : [];
    const inputs = inDialog(templates.get(submitButton?.file)?.inputs || []);
    if (op === 'update' && inputs.length) node.editField = inputs[0].field;
    bindings[id] = {
      sharedSave: sharedSave.length === 1 || undefined,
      unaddressedInputs: inDialog(templates.get(submitButton?.file)?.unaddressed || []),
      entry: entry.b.id, entries: main.map((b) => b.id), overlays, states, edges: subEdges,
      inputs, submit, cancel: controls(/^(取消|关闭|cancel|close)$/i),

      dictionaries: inDialog(templates.get(submitButton?.file)?.dictionaries || []),
      search: op === 'query' ? templates.get(entry.b.file)?.search : undefined,
      // The dialog is open when the submit button is clicked, so setting its visibility variable to false closes it.
      submitCloses: !!submitButton && overlays.some((u) => (submitButton.closes || []).some((w) => (page.conditions[u] || '').includes('"' + w + '"'))),
      buttons: Object.fromEntries(members.map((b) => [b.id, { label: b.label, action: b.action, handler: b.handler, file: b.file, line: b.line }])),
      paths: Object.values(page.paths).filter((p) => main.some((b) => p.keys?.[0] === b.id)),
      conditions: Object.fromEntries(states.map((u) => [u, page.conditions[u]])),
      messages: Object.fromEntries(states.filter((u) => page.texts?.[u]).map((u) => [u, page.texts?.[u]])),
      fields: uniq(members.flatMap((b) => [...sources.get(b.file).matchAll(/v-model(?:[.:][\w.-]+)?="([^"]+)"/g)].map((m) => m[1]))),
    };
  }
  for (const node of functions) {
    const entry = bindings[node.id].buttons[bindings[node.id].entry];
    const guards = functions.filter((f) => f.evidence.some((b) => b.file === entry.file)).flatMap((f) => f.predicates);
    Object.assign(node, effectsFor(entry, node.op, node.api, scripts.get(entry.file), guards));
  }
  const collection = list && { endpoint: list, items: listLink.path,
    total: links.find((l) => l.endpoint === list && l.target === 'total' && !l.derived)?.path,
    file: page.file, variable: listLink.target, via: listLink.via };
  return { functions, bindings, list, collection, skipped: skipped.filter((id) => !Object.values(bindings).some((b) => b.buttons[id])) };
}

function dependencies(nodes, bindings) {
  const edges = [];
  for (const a of nodes) for (const b of nodes) {
    if (a.id === b.id || a.route !== b.route) continue;
    const add = (type, reason, basis) => edges.push({ from: a.id, to: b.id, type, reason, basis });
    const sameEntity = a.entity === b.entity || a.entity === a.route || b.entity === b.route;
    const common = bindings[a.id].overlays.filter((u) => bindings[b.id].overlays.includes(u));
    const writes = a.writes.filter((w) => b.writes.includes(w) && /form|dialog|drawer|model/i.test(w));
    const sameForm = bindings[a.id].observed?.form && bindings[a.id].observed.form === bindings[b.id].observed?.form;
    if (common.length || writes.length) add('shares', common.concat(writes).join(', '), 'source');
    else if (sameForm) add('shares', '两个入口点开后是同一组输入框', 'observed');
    if (!sameEntity) continue;
    const condition = b.predicates.find((g) => Object.hasOwn(a.effects, g.field) &&
      (a.effectEvidence || []).every((e) => e.field !== g.field || !e.path || e.path === g.path));
    if (condition) {
      const satisfied = (a.effects[condition.field] === condition.value) === condition.equals;
      const evidence = a.effectEvidence?.find((e) => e.field === condition.field);
      const reason = (evidence?.symbol || condition.field) + '=' + JSON.stringify(a.effects[condition.field]) + ' → ' + condition.text;
      add(satisfied ? 'enables' : 'disables', reason, evidence?.basis || 'effect-and-guard');
    } else if (a.op === 'create' && ['update', 'delete', 'preview'].includes(b.op)) add('enables', '新记录提供目标 id', 'inferred');
    else if (a.op === 'delete' && ['update', 'preview'].includes(b.op)) add('disables', '同一记录已删除', 'inferred');
    else if (['publish', 'revoke'].includes(a.op)) {
      // Only infer a lifecycle transition when the target actually has a status guard.
      const guard = b.preconditions.flatMap((p) => p.all).find((s) => /status\s*[!=]==?\s*\w*PUBLISHED\b/i.test(s));
      if (guard) add((guard.includes('!=') === (a.op === 'publish')) ? 'disables' : 'enables', guard, 'guard-inference');
    }
    if (a.api && a.op !== 'query' && !a.api.startsWith('GET ') && b.op === 'query' && b.api) add('affects', a.api + ' → ' + b.api, 'api-inference');
  }
  return edges;
}

async function main() {
  const read = (file) => JSON.parse(fs.readFileSync(file, 'utf8'));
  const opts = read(process.argv[2]);
  const { root, pages, out } = opts;
  const flow = read(opts.flow);
  const inv = read(opts.inventory);
  const inspect = analyseValues(root);
  const old = opts.blocks && read(opts.blocks).pages;
  const functions = [], bindings = {}, skipped = {}, lists = {}, collections = {};
  for (const [route, file] of Object.entries(pages)) {
    const pg = old ? old[route] : buildPage(root, route, file, inv.units, inv, flow, {});
    if (!pg || pg.file !== file) throw Error('state graph and config disagree on ' + route);
    const res = project(root, route, pg, flow, inspect);
    functions.push(...res.functions);
    Object.assign(bindings, res.bindings);
    skipped[route] = res.skipped;
    lists[route] = res.list;
    collections[route] = res.collection || (opts.blocks ? require('./function-observe').collectionOf(path.resolve(path.dirname(opts.blocks), '..'), route) : res.collection);
    lists[route] = lists[route] || collections[route]?.endpoint;
    if (opts.blocks) require('./function-search').enrich(root, path.resolve(path.dirname(opts.blocks), '..'),
      route, file, collections[route], functions, bindings);
  }
  for (const f of functions) {
    const b = bindings[f.id], submit = b.buttons[b.submit];
    if (f.op !== 'update' || f.api || !submit?.file || !f.editField) continue;
    const observed = inspect(submit.file).updateFor(submit.handler, lists[f.route]);
    if (observed) {
      f.api = observed.api;
      f.apis.push(f.api);
      f.evidence.push(observed);
    }
  }
  // With a breadth run, read forms the source did not show from the states it saved.
  if (opts.blocks) await require('./function-observe').observe(path.resolve(path.dirname(opts.blocks), '..'), functions, bindings);
  const graph = { functions, edges: dependencies(functions, bindings), lists, collections, skipped };
  fs.writeFileSync(path.join(out, 'functions.json'), JSON.stringify(graph, null, 2));
  fs.writeFileSync(path.join(out, 'bindings.json'), JSON.stringify(bindings, null, 2));
  console.log(functions.length + ' functions, ' + graph.edges.length + ' relations');
}

if (require.main === module) main().catch((e) => { console.error(e); process.exit(1); });
module.exports = { project, dependencies, predicate, templateInfo };
