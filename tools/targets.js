#!/usr/bin/env node
'use strict';

// 目标清单：对每个页面，算出“源码里可能显示的内容”中还有哪些从来没有显示出来过，
// 并为每一项准备一小段相关代码，交给 LLM 回答“怎样才能让它显示出来”。
//   node targets.js --root <仓库> --inventory inv.json --pages '{"/route":"src/views/x.vue"}' \
//        --reports a/report.json,b/report.json --out targets.json
// 输出里每个页面有：total（清单总数）、seen（已显示过的）、targets（还没显示过的，带代码片段）。

const fs = require('fs');
const path = require('path');
const { readLines, window, scriptSnippets } = require('./graph-to-regions');
const { originOf } = require('./origin');

function arg(name) { const a = process.argv; const i = a.indexOf(`--${name}`); return i >= 0 ? a[i + 1] : null; }

// Project files the page really uses, directly or indirectly (components, composables, API wrappers), up to 4 levels.
// An import only counts when the imported name is used: a component that is merely re-exported by an
// index file, or imported and never referenced, does not belong to the page.
function closure(root, file) {
  const seen = new Map([[file, 0]]);
  const queue = [file];
  // the file of the project an import stands for (resolved by TypeScript, see language-service.js)
  const resolve = require('./language-service').createModuleResolver(root);
  const textOf = (f) => (readLines(root, f) || []).join('\n');
  const kebab = (x) => x.replace(/([a-z0-9])([A-Z])/g, '$1-$2').toLowerCase();
  // `placed`: component files that some file of the page really puts on the page, as a tag in a template or in JSX, starting
  // at the page file. The other component files are only named in script code (a registry such as a map from field type to
  // component): whether this page ever creates them is not written in the code. See `registryOnly` on the result.
  const placed = new Set([file]); const tagEdges = new Map();
  const edge = (from, to) => { if (!to || !to.endsWith('.vue')) return; if (!tagEdges.has(from)) tagEdges.set(from, new Set()); tagEdges.get(from).add(to); };
  const add = (f, depth) => { if (f && !seen.has(f)) { seen.set(f, depth); queue.push(f); } };
  // In an index file, find where an exported name comes from. Returns a file, or null when unknown.
  const exportedFrom = (barrel, name, hops = 0) => {
    if (hops > 3 || barrel.endsWith('.vue')) return barrel;
    const src = textOf(barrel);
    let hit = null; let known = false;
    const re = /(import|export)\s+([\s\S]*?)\s+from\s+['"]([^'"]+)['"]/g;
    const locals = new Map(); // local name -> file it was imported from
    let m;
    while ((m = re.exec(src))) {
      const target = resolve(barrel, m[3]);
      const clause = m[2];
      const def = /^([A-Za-z_$][\w$]*)/.exec(clause);
      const named = /\{([\s\S]*?)\}/.exec(clause);
      const pairs = named ? named[1].split(',').map((x) => x.trim().split(/\s+as\s+/)).filter((x) => x[0]) : [];
      if (m[1] === 'import') {
        if (def) locals.set(def[1], target);
        for (const [orig, alias] of pairs) locals.set(alias || orig, target);
      } else {
        if (clause.trim().startsWith('*') && target && !hit) { const viaStar = exportedFrom(target, name, hops + 1); if (viaStar && new RegExp(`\\b${name}\\b`).test(textOf(target))) hit = viaStar; }
        for (const [orig, alias] of pairs) if ((alias || orig) === name) { known = true; hit = target ? exportedFrom(target, orig === 'default' ? 'default' : orig, hops + 1) : null; }
      }
    }
    if (known) return hit;
    // The name is declared in this file: export { X } / export const X = withInstall(Local) / const X = Local
    const fromLocal = (local, d = 0) => {
      if (locals.has(local)) return locals.get(local);
      if (d > 3) return null;
      const decl = new RegExp(`(?:const|let|var)\\s+${local.replace(/\$/g, '\\$')}\\s*=\\s*([^\\n;]*)`).exec(src);
      if (!decl) return null;
      for (const w of decl[1].match(/[A-Za-z_$][\w$]*/g) || []) { if (w === local) continue; const t = fromLocal(w, d + 1); if (t) return t; }
      return null;
    };
    let local = name;
    const alias = new RegExp(`export\\s*\\{[^}]*\\b([A-Za-z_$][\\w$]*)\\s+as\\s+${name}\\b[^}]*\\}`).exec(src);
    if (alias) local = alias[1];
    if (name === 'default') { const d = /export\s+default\s+([A-Za-z_$][\w$]*)/.exec(src); if (d) local = d[1]; }
    const t = fromLocal(local);
    if (t) return t.endsWith('.vue') ? t : exportedFrom(t, 'default', hops + 1);
    return hit || barrel;
  };
  // Components that the build registers by file name (unplugin-vue-components and similar): a tag with no import
  // is looked up among the files of src/components.
  const globals = new Map();
  const scan = (dir) => { let list = []; try { list = fs.readdirSync(path.join(root, dir), { withFileTypes: true }); } catch (e) { return; } for (const e of list) { const rel = `${dir}/${e.name}`; if (e.isDirectory()) scan(rel); else if (e.name.endsWith('.vue')) { const stem = e.name === 'index.vue' ? path.basename(dir) : e.name.slice(0, -4); if (!globals.has(kebab(stem))) globals.set(kebab(stem), rel); } } };
  scan('src/components');
  while (queue.length) {
    const f = queue.shift();
    const depth = seen.get(f);
    if (depth >= 4) continue;
    // The route table imports every page of the application. A page that reaches it (through a store, a
    // navigation helper) does not thereby use those pages: the route table is kept, its imports are not followed.
    if (f !== file && /(^|\/)routers?(\/|\.[jt]s$)/.test(f)) continue;
    const src = textOf(f);
    if (f.endsWith('.vue')) { const tpl = /<template[^>]*>([\s\S]*)<\/template>/.exec(src); for (const t of new Set(((tpl && tpl[1]) || '').match(/<[A-Za-z][\w-]*/g) || [])) { if (!/[A-Z-]/.test(t.slice(1))) continue; /* plain HTML tags (header, table) are not components */ const g = globals.get(kebab(t.slice(1))); if (g && g !== f) { add(g, depth + 1); edge(f, g); } } }
    const re = /import\s+(?:type\s+)?([\s\S]*?)\s+from\s+['"]([^'"]+)['"]/g;
    let m;
    while ((m = re.exec(src))) {
      const target = resolve(f, m[2]);
      if (!target) continue;
      const rest = src.slice(0, m.index) + src.slice(m.index + m[0].length);
      const used = (local) => new RegExp(`(^|[^\\w$])${local.replace(/\$/g, '\\$')}([^\\w$]|$)`).test(rest) || new RegExp(`<${kebab(local)}[\\s>/]`).test(rest);
      const clause = m[1];
      const def = /^([A-Za-z_$][\w$]*)/.exec(clause);
      const named = /\{([\s\S]*?)\}/.exec(clause);
      if (/^\*/.test(clause.trim())) { add(target, depth + 1); continue; }
      const asTag = (local) => new RegExp(`<(?:${local.replace(/\$/g, '\\$')}|${kebab(local)})[\\s>/]`).test(rest);
      if (def && used(def[1])) { const to = target.endsWith('.vue') ? target : exportedFrom(target, 'default'); add(to, depth + 1); if (asTag(def[1])) edge(f, to); }
      if (named) for (const part of named[1].split(',')) {
        const [orig, alias] = part.trim().replace(/^type\s+/, '').split(/\s+as\s+/);
        if (!orig || !used(alias || orig)) continue;
        const to = exportedFrom(target, orig); add(to, depth + 1); if (asTag(alias || orig)) edge(f, to);
      }
    }
    // dynamic import() and require(): no names to check, take the file as a whole
    const dyn = /(?:import\s*\(\s*|require\(\s*)['"]([^'"]+)['"]/g;
    while ((m = dyn.exec(src))) add(resolve(f, m[1]), depth + 1);
    // export ... from in a file we already decided to use
    if (!f.endsWith('.vue')) { const ex = /export\s+\*\s+from\s+['"]([^'"]+)['"]/g; while ((m = ex.exec(src))) add(resolve(f, m[1]), depth + 1); }
  }
  const todo = [file];
  while (todo.length) { const f = todo.pop(); for (const to of tagEdges.get(f) || []) if (!placed.has(to)) { placed.add(to); todo.push(to); } }
  // only when the page file itself is a component file; a page given as a script file keeps everything
  seen.registryOnly = new Set(file.endsWith('.vue') ? [...seen.keys()].filter((f) => f.endsWith('.vue') && !placed.has(f)) : []);
  return seen;
}

// For a message written in a function: the places of the same file that name this function (the button, the table
// or form configuration that calls it). Without them the packet shows the message but not what leads to it.
let project = null;
function usesOf(root, u, lines) {
  if (!project) project = require('./script-ast').createProject(root);
  const m = project.moduleOf(u.file); if (!m) return [];
  const around = [...m.fns.values()].filter((f) => f.from <= u.line && u.line <= f.to).sort((a, b) => (a.to - a.from) - (b.to - b.from));
  const out = [];
  for (const fn of around) {
    if (!/^[A-Za-z_$][\w$]*$/.test(fn.name || '') || /^(anonymous|setup|data|callback|then|catch|finally)$/.test(fn.name)) continue;
    const re = new RegExp(`(^|[^\\w$])${fn.name.replace(/\$/g, '\\$')}([^\\w$]|$)`);
    const at = []; lines.forEach((l, i) => { const n = i + 1; if ((n < fn.from || n > fn.to) && re.test(l) && !at.some((x) => Math.abs(x - n) < 6)) at.push(n); });
    for (const n of at.slice(0, 3)) out.push({ file: u.file, why: `"${fn.name}" (the function that shows this message, lines ${fn.from}-${fn.to}) is named here`, code: window(lines, n, 4, 4) });
    if (out.length) break;
  }
  return out;
}

function main() {
  const root = path.resolve(arg('root'));
  const inv = JSON.parse(fs.readFileSync(arg('inventory'), 'utf8')).units;
  const pages = JSON.parse(arg('pages'));
  const reports = (arg('reports') || '').split(',').filter(Boolean).map((f) => JSON.parse(fs.readFileSync(f, 'utf8')));
  const byId = new Map(inv.map((u) => [u.id, u]));
  const blocks = arg('blocks') && fs.existsSync(arg('blocks')) ? JSON.parse(fs.readFileSync(arg('blocks'), 'utf8')).pages : {};
  // what the block graph already knows about a hidden block: how to reach the block around it, and which button should trigger it
  const hintsOf = (route, u) => {
    const g = blocks[route]; if (!g) return [];
    const out = [];
    for (let p = u.parent; p; p = byId.get(p).parent) { const via = g.paths[g.reach[p]]; if (via) { out.push({ type: 'container', block: p, actions: via.actions, text: `block ${p} (which contains this target) is confirmed to appear after: ${via.labels.join(' > ')}` }); break; } }
    for (const e of (g.edges || []).filter((x) => x.block === u.id && x.predicted && x.status !== 'confirmed')) {
      const b = g.buttons.find((x) => x.id === e.button); const via = e.via ? g.paths[e.via] : null;
      if (e.status === 'already on screen' || e.status === 'not needed') continue;
      // the conditions the code puts between the click and this target (read from the handler: if / await / try-catch / confirmation box)
      const needs = (e.needs || []).length ? ` Conditions read from the code, all of which must hold: ${e.needs.map((n, i) => `(${i + 1}) ${n}`).join('; ')}.${e.class === 'open' ? ' The ones that name a source line are not arranged by the click tool: arrange them (a mocked answer with "respond", a changed field, filled inputs, an earlier click).' : ''}` : '';
      if (e.status === 'unconfirmed') out.push({ type: 'trigger', button: b.label, at: `${b.file}:${b.line}`, actions: via.actions, text: `according to the code, the handler of button "${b.label}" (${b.handler}) leads to this target. The button was clicked through: ${via.labels.join(' > ')}. The click worked but the target did not appear, so a condition is missing.${needs}`, respond: via.respond && via.respond.length ? via.respond : undefined });
      else out.push({ type: 'trigger', button: b.label, at: `${b.file}:${b.line}`, text: `according to the code, the handler of button "${b.label}" (${b.handler}) leads to this target. That button was ${e.status === 'button not clickable' ? 'on the click list but could not be clicked' : e.status === 'arrangement not run' ? 'clicked, but not with the arrangement this target needs' : 'never reached'}${b.inside && g.paths[g.reach[b.inside]] ? `; the block ${b.inside} that contains it appears after: ${g.paths[g.reach[b.inside]].labels.join(' > ')}` : ''}.${needs}`, actions: b.inside && g.paths[g.reach[b.inside]] ? g.paths[g.reach[b.inside]].actions : undefined });
    }
    return out.slice(0, 4);
  };
  const out = {};
  for (const [route, file] of Object.entries(pages)) {
    const files = closure(root, file);
    // 布局、全局组件里的内容不属于这个页面：只取页面文件及其 import 到的文件；提示类还要求文件离页面不超过 3 层
    const mine = inv.filter((u) => files.has(u.file) && !/\/layouts?\//.test(u.file) && (u.kind !== 'message' || files.get(u.file) <= 3));
    const seen = new Set();
    const tried = [];
    for (const rep of reports) {
      const p = rep.find((x) => x.route === route);
      if (!p) continue;
      for (const u of p.baselineUnits || []) seen.add(u);
      for (const c of p.candidates) { for (const u of c.units || []) seen.add(u); tried.push({ id: c.id, outcome: c.outcome, shown: c.units || [], errors: c.actionErrors || [] }); }
    }
    // Blocks of a component that is only named in a registry (see closure) belong to this page only once one of them was
    // seen on it. Until then they are counted apart: the code does not say that this page creates that component.
    const liveFiles = new Set(mine.filter((u) => seen.has(u.id)).map((u) => u.file));
    const apart = mine.filter((u) => files.registryOnly.has(u.file) && !liveFiles.has(u.file));
    const apartIds = new Set(apart.map((u) => u.id));
    const related = [...files.keys()].filter((f) => !f.endsWith('.vue') && files.get(f) <= 2).slice(0, 4);
    const vueFiles = [...files.keys()].filter((f) => f.endsWith('.vue'));
    const targets = [];
    for (const u of mine) {
      if (seen.has(u.id) || u.observable === 'none' || apartIds.has(u.id)) continue;
      const lines = readLines(root, u.file) || [];
      const chain = [];
      for (let p = u.parent; p; p = byId.get(p).parent) chain.push({ id: p, condition: byId.get(p).condition, text: byId.get(p).text.slice(0, 30), shownBefore: seen.has(p) });
      const names = [...new Set((u.condition.match(/[A-Za-z_$][\w$]*/g) || []).filter((x) => !['v', 'if', 'else', 'show', 'visible', 'true', 'false', 'null', 'undefined', 'length', 'value', 'row', 'scope', 'item', 'el', 'dialog', 'drawer'].includes(x)))].slice(0, 5);
      targets.push({
        target: u.id, kind: u.kind, file: u.file, line: u.line, condition: u.condition, fixedText: u.text, perRow: !!u.perRow,
        inside: chain,
        hints: hintsOf(route, u),
        code: u.kind === 'message' ? window(lines, u.line, 14, 4) : window(lines, u.line, 5, Math.min(14, (u.endLine || u.line) - u.line + 2)),
        script: u.kind === 'message' ? usesOf(root, u, lines) : scriptSnippets(root, [u.file].concat(u.file === file ? related : []), names, 60),
        // where the variables of the condition come from, followed backwards through functions, files and props
        origin: u.kind === 'message' || process.argv.includes('--no-origin') ? [] : originOf(root, u.file, names, { vueFiles }),
      });
    }
    out[route] = { file, total: mine.filter((u) => u.observable !== 'none' && !apartIds.has(u.id)).length, registryOnly: { blocks: apart.length, files: [...new Set(apart.map((u) => u.file))] }, unobservable: mine.filter((u) => u.observable === 'none').length, seen: mine.filter((u) => seen.has(u.id)).map((u) => u.id), targets, alreadyTried: tried.filter((t) => t.errors.length).slice(0, 20) };
  }
  fs.writeFileSync(arg('out'), JSON.stringify(out, null, 1) + '\n');
  console.log(Object.entries(out).map(([r, v]) => `${r}: ${v.seen.length}/${v.total} shown, ${v.targets.length} targets${v.registryOnly.blocks ? ` (${v.registryOnly.blocks} blocks of ${v.registryOnly.files.length} components that are only named in a registry are counted apart)` : ''}`).join('\n'));
}

module.exports = { closure };
if (require.main === module) main();
