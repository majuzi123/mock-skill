'use strict';

// Where does a variable come from? Starting from the variables of a block's condition, walk backwards through the
// code and collect the pieces passed on the way: the declaration, the places that assign it, the functions those
// call (also in other files: composables, stores, API wrappers), and for a component prop the place in the parent
// that passes it. The result is context for the LLM step, not a conclusion: a step that cannot be resolved exactly
// is still included as a piece of code, and a piece too many only costs a few lines. Nothing is decided from it.
//
//   originOf(root, file, names, opts) -> [{ file, why, code }]
//   opts: { vueFiles: [files of the page], maxSnippets: 12, maxLines: 170, maxDepth: 3 }

const fs = require('fs');
const path = require('path');

const SKIP = new Set(['const', 'let', 'var', 'function', 'return', 'await', 'async', 'if', 'else', 'for', 'while', 'new', 'typeof', 'true', 'false', 'null', 'undefined', 'this', 'value', 'length',
  'ref', 'reactive', 'computed', 'watch', 'watchEffect', 'toRefs', 'toRef', 'unref', 'shallowRef', 'onMounted', 'nextTick', 'defineProps', 'defineEmits', 'withDefaults', 'props', 'emit',
  'console', 'JSON', 'Object', 'Array', 'Promise', 'Math', 'Number', 'String', 'Boolean', 'Date', 'window', 'document', 'then', 'catch', 'finally', 'map', 'filter', 'find', 'forEach', 'some', 'every', 'includes', 'push', 'res', 'data', 'e', 'err', 'error']);
const esc = (x) => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const kebab = (x) => x.replace(/([a-z0-9])([A-Z])/g, '$1-$2').toLowerCase();

function makeReader(root) {
  const cache = new Map();
  const lines = (f) => { if (!cache.has(f)) { try { cache.set(f, fs.readFileSync(path.join(root, f), 'utf8').replace(/ data-(?:u|uxb)="[^"]*"/g, '').split('\n')); } catch (e) { cache.set(f, null); } } return cache.get(f); };
  const exists = (f) => { try { return fs.statSync(path.join(root, f)).isFile(); } catch (e) { return false; } };
  // the file of the project an import stands for (resolved by TypeScript, see language-service.js)
  const resolve = require('./language-service').createModuleResolver(root);
  // imported name -> { file, orig }
  const importsOf = (f) => {
    const out = new Map(); const src = (lines(f) || []).join('\n');
    const re = /import\s+(?:type\s+)?([\s\S]*?)\s+from\s+['"]([^'"]+)['"]/g; let m;
    while ((m = re.exec(src))) {
      const target = resolve(f, m[2]); if (!target) continue;
      const def = /^([A-Za-z_$][\w$]*)/.exec(m[1]); if (def) out.set(def[1], { file: target, orig: 'default' });
      const named = /\{([\s\S]*?)\}/.exec(m[1]);
      if (named) for (const part of named[1].split(',')) { const [orig, alias] = part.trim().replace(/^type\s+/, '').split(/\s+as\s+/); if (orig) out.set(alias || orig, { file: target, orig }); }
    }
    return out;
  };
  // names that the build makes available without an import (composables, stores): exported name -> file
  let globals = null;
  const globalOf = (name) => {
    if (!globals) {
      globals = new Map();
      const scan = (dir, depth) => { let list = []; try { list = fs.readdirSync(path.join(root, dir), { withFileTypes: true }); } catch (e) { return; }
        for (const e of list) { const rel = `${dir}/${e.name}`; if (e.isDirectory()) { if (depth < 3) scan(rel, depth + 1); } else if (/\.(ts|js|tsx|jsx)$/.test(e.name) && !/\.d\.ts$/.test(e.name)) { const src = (lines(rel) || []).join('\n'); const re = /export\s+(?:default\s+)?(?:async\s+)?(?:function|const|let)\s+([A-Za-z_$][\w$]*)/g; let m; while ((m = re.exec(src))) if (!globals.has(m[1])) globals.set(m[1], rel); } } };
      for (const d of ['src/composables', 'src/hooks', 'src/stores', 'src/store', 'src/utils', 'src/api']) scan(d, 0);
    }
    return globals.get(name) || null;
  };
  return { lines, resolve, importsOf, globalOf };
}

// the statement that starts at line i (1-based): extend until brackets are balanced, at most `cap` lines
function statement(lines, i, cap) {
  let depth = 0; let end = i;
  for (let j = i; j <= Math.min(lines.length, i + cap - 1); j += 1) {
    const l = lines[j - 1].replace(/(['"`])(?:\\.|(?!\1).)*\1/g, '""').replace(/\/\/.*$/, '');
    for (const ch of l) { if ('({['.includes(ch)) depth += 1; else if (')}]'.includes(ch)) depth -= 1; }
    end = j;
    if (depth <= 0 && j > i - 1 && (j > i || /[;)}\]]\s*$/.test(l) || !/[,(\[{=]\s*$/.test(l))) break;
  }
  return [i, end];
}

function originOf(root, file, names, opts = {}) {
  const R = makeReader(root);
  const maxSnippets = opts.maxSnippets || 12; const maxLines = opts.maxLines || 170; const maxDepth = opts.maxDepth || 3;
  const out = []; let used = 0; const taken = new Map(); // file -> [[a, b]] line ranges already given
  const seen = new Set();
  const queue = names.filter((n) => !SKIP.has(n)).map((n) => ({ file, name: n, depth: 0, why: `"${n}" is used in the condition` }));

  const give = (f, a, b, why) => {
    const lines = R.lines(f); if (!lines) return false;
    const ranges = taken.get(f) || []; if (ranges.some(([x, y]) => a >= x && b <= y)) return true;
    const n = b - a + 1;
    if (out.length >= maxSnippets || used + n > maxLines) return false;
    ranges.push([a, b]); taken.set(f, ranges); used += n;
    out.push({ file: f, why, code: lines.slice(a - 1, b).map((l, i) => `${a + i}: ${l}`).join('\n') });
    return true;
  };

  while (queue.length) {
    const { file: f, name, depth, why } = queue.shift();
    const key = `${f}|${name}`; if (seen.has(key)) continue; seen.add(key);
    const lines = R.lines(f); if (!lines) continue;
    const isVue = f.endsWith('.vue');
    const n = esc(name);
    // sites: declaration (also by destructuring), function or method of that name, object key (data(), computed, store state), assignment
    const reDecl = new RegExp(`(?:const|let|var)\\s+(?:${n}\\b|\\{[^}=]*\\b${n}\\b[^}=]*\\}|\\[[^\\]=]*\\b${n}\\b[^\\]=]*\\])\\s*(?::[^=]+)?=`);
    const reFn = new RegExp(`(?:^|\\s)(?:export\\s+)?(?:default\\s+)?(?:async\\s+)?function\\s+${n}\\s*(?:<[^(]*>)?\\s*\\(|^\\s*(?:async\\s+)?${n}\\s*\\([^)]*\\)\\s*(?::[^{]+)?\\{`);
    const reKey = new RegExp(`^\\s*${n}\\s*:\\s*\\S`);
    const reAssign = new RegExp(`(^|[^\\w$.])(?:this\\.)?${n}(?:\\.value)?(?:\\.[\\w$]+)*\\s*(?:=[^=>]|\\.push\\(|\\.splice\\()`);
    const reProp = new RegExp(`defineProps|^\\s*props\\s*:`);
    const reMember = new RegExp(`^\\s*(?:[\\w$]+\\s*:\\s*)?${n}\\s*,?\\s*$`);
    let inScript = !isVue; const sites = []; let propBlock = null;
    lines.forEach((l, i) => {
      if (isVue && /<script/.test(l)) { inScript = true; return; }
      if (isVue && /<\/script>/.test(l)) { inScript = false; return; }
      if (!inScript) return;
      if (reProp.test(l)) propBlock = i + 1;
      // one name per line inside "const {" ... "} = call(...)": the declaration starts at the "const {" above
      if (reMember.test(l)) { for (let k = i - 1; k >= Math.max(0, i - 30); k -= 1) { if (/\}/.test(lines[k])) break; if (/(?:const|let|var)\s*\{\s*$/.test(lines[k])) { if (!sites.some((s) => s.line === k + 1)) sites.push({ line: k + 1, kind: 'declared', cap: 45 }); break; } } }
      if (reDecl.test(l)) sites.push({ line: i + 1, kind: 'declared', cap: 14 });
      else if (reFn.test(l)) sites.push({ line: i + 1, kind: 'function', cap: depth === 0 ? 30 : 40 });
      else if (reAssign.test(l)) sites.push({ line: i + 1, kind: 'assigned', cap: 6 });
      else if (reKey.test(l) && propBlock && i + 1 - propBlock < 40 && !sites.some((s) => s.kind === 'prop')) sites.push({ line: i + 1, kind: 'prop', cap: 3 });
      else if (reKey.test(l) && (!isVue || sites.filter((s) => s.kind === 'key').length < 2)) sites.push({ line: i + 1, kind: 'key', cap: isVue ? 2 : 6 }); // data() of the Options API, state of a store
    });
    // Vue's two-way bindings assign the variable too. They are not in the script, so without this pass a
    // checkbox such as v-model="showReviewer" looks like a state that is never assigned and the target packet
    // encourages the model to skip a perfectly reachable branch.
    if (isVue) {
      const binding = /v-model(?:[:.][\w-]+)*\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))/g;
      let script = false;
      const seenTemplate = new Set();
      for (let i = 0; i < lines.length; i += 1) {
        if (/<script\b/.test(lines[i])) { script = true; continue; }
        if (/<\/script\s*>/.test(lines[i])) { script = false; continue; }
        if (script || !/v-model(?:[:.]|[\s=])/.test(lines[i])) continue;
        const joined = lines.slice(i, Math.min(lines.length, i + 6)).join('\n');
        let m;
        binding.lastIndex = 0;
        while ((m = binding.exec(joined))) {
          const expr = m[1] || m[2] || m[3] || '';
          if (m.index > lines[i].length || seenTemplate.has(i)) continue;
          if (!(expr.match(/[A-Za-z_$][\w$]*/g) || []).includes(name)) continue;
          let end = i;
          let open = lines[i].slice(m.index);
          while (end < Math.min(lines.length - 1, i + 7) && !/>/.test(open)) { end += 1; open += `\n${lines[end]}`; }
          if (!/\/>\s*$/.test(open.trim())) {
            const label = lines[end + 1] || '';
            if (label.trim() && !/^<\//.test(label.trim())) end += 1;
          }
          if (give(f, i + 1, end + 1, `${why}; v-model two-way binding here`)) seenTemplate.add(i);
          break;
        }
      }
    }
    const imports = R.importsOf(f);
    let n1 = 0;
    for (const s of sites) {
      if (s.kind === 'assigned' && (n1 += 1) > 4) continue; // the first few assignments are enough
      const [a, b] = statement(lines, s.line, s.cap);
      const from = s.kind === 'assigned' ? Math.max(1, a - 2) : a; // two lines above an assignment show where its value comes from
      if (!give(f, from, b, `${why}; ${s.kind} here`)) continue;
      if (depth >= maxDepth) continue;
      const text = lines.slice(a - 1, b).join('\n').replace(/(['"`])(?:\\.|(?!\1).)*\1/g, '""');
      // names destructured together with this one come from the same call: look for them in the callee as well
      const destructured = s.kind === 'declared' ? ((/\{([^}=]*)\}\s*(?::[^=]+)?=/.exec(text) || [])[1] || '').split(',').map((x) => x.trim().split(/\s*:\s*/)).filter((x) => (x[1] || x[0]) === name).map((x) => x[0]) : [];
      const calls = [...text.matchAll(/\b([A-Za-z_$][\w$]*)\s*(?:<[^()=;]*>)?\s*\(/g)].map((m) => m[1]); // also f<T>(...)
      const idents = s.kind === 'declared' ? [...text.slice(text.indexOf('=') + 1).matchAll(/[A-Za-z_$][\w$]*/g)].map((m) => m[0]) : []; // other sites: only the functions they call
      let followed = 0;
      for (const x of [...new Set([...calls, ...idents])]) {
        if (x === name || SKIP.has(x) || followed >= 5) continue;
        const imp = imports.get(x); const glob = !imp && calls.includes(x) ? R.globalOf(x) : null;
        if (imp || glob) {
          const g = imp ? imp.file : glob; const orig = imp && imp.orig !== 'default' ? imp.orig : x;
          followed += 1;
          queue.push({ file: g, name: orig, depth: depth + 1, why: `"${x}" is ${calls.includes(x) ? 'called' : 'used'} where "${name}" gets its value` });
          for (const dname of destructured) queue.push({ file: g, name: dname, depth: depth + 1, why: `"${dname}" is returned by "${x}"` });
        } else if (calls.includes(x) || s.kind !== 'function') {
          // a local function or variable on the way
          if (new RegExp(`(?:function\\s+${esc(x)}\\s*\\(|(?:const|let|var)\\s+${esc(x)}\\b)`).test(lines.join('\n'))) { followed += 1; queue.push({ file: f, name: x, depth: depth + 1, why: `"${x}" is ${calls.includes(x) ? 'called' : 'used'} where "${name}" gets its value` }); }
        }
      }
    }
    // an index file that only passes the name on: export { x } from './x', export * from './x'
    if (!sites.length && !isVue) {
      const src = lines.join('\n'); const re = /export\s+(\*|\{[^}]*\})\s+from\s+['"]([^'"]+)['"]/g; let m;
      while ((m = re.exec(src))) { if (m[1] !== '*' && !new RegExp(`\\b${n}\\b`).test(m[1])) continue; const g = R.resolve(f, m[2]); if (g) queue.push({ file: g, name, depth, why }); }
    }
    // a prop: what does the parent pass?
    if (isVue && sites.some((s) => s.kind === 'prop') || (isVue && !sites.length && depth === 0)) {
      const stem = path.basename(f) === 'index.vue' ? path.basename(path.dirname(f)) : path.basename(f, '.vue');
      for (const parent of (opts.vueFiles || []).filter((x) => x !== f)) {
        const pl = R.lines(parent); if (!pl) continue;
        const tag = new RegExp(`<${kebab(stem).split(/[-_]/).map(esc).join('[-_]?')}[\\s>/]`, 'i'); // TableCustom, table-custom
        for (let i = 0; i < pl.length; i += 1) {
          if (!tag.test(pl[i])) continue;
          let b = i; while (b < pl.length - 1 && b - i < 14 && !/>/.test(pl[b])) b += 1;
          const open = pl.slice(i, b + 1).join('\n');
          const bind = new RegExp(`(?::|v-bind:|v-model:)${esc(kebab(name))}="([^"]+)"|(?::|v-bind:|v-model:)${n}="([^"]+)"`).exec(open);
          if (!bind) continue;
          if (give(parent, i + 1, b + 1, `"${name}" is a prop; the parent passes it here`)) for (const x of ((bind[1] || bind[2]).match(/[A-Za-z_$][\w$]*/g) || []).filter((y) => !SKIP.has(y)).slice(0, 2)) queue.push({ file: parent, name: x, depth: depth + 1, why: `"${x}" is passed as prop "${name}"` });
          break;
        }
      }
    }
  }
  return out;
}

module.exports = { originOf };
