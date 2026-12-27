'use strict';

// "Where is this name defined?", answered by the TypeScript language service (the engine behind "go to definition"
// in editors), with .vue files read through the Vue language tools (Volar). Used by script-ast.js to find the function a
// call goes to, instead of rules written for particular ways of writing code.
//
//   createService(root).at(file, offset)   file relative to root, offset into the text of the file without marks
//     { kind: 'function', file, line, start, name }   a place in the project: the declaration of a function, a variable
//                                              or a property (the caller checks what starts there)
//     { kind: 'several', count, name }         a member of a declared type with more than one implementation
//     { kind: 'library', name }                declared in node_modules or in a declaration file
//     { kind: 'none' }                         the service has no answer (untyped value, `any`)
//
// The service follows: imports and re-exports, path aliases of tsconfig, names taken out of what a function returns
// (`const { open } = useX()`, `const [reg, { open }] = useX()`), members of objects (`store.open()`), methods a child
// component exposes, auto-imported names, and `a ? f : g`.
// Steps added here, all at the level of the language: a renamed name in a pattern (`{ open: show }` -> `open`), a property
// set from a name (`return { open: show }` -> `show`), a name
// declared for auto-import (`typeof import('./x')['name']` -> `name`), and a member of a declared type -> its implementation.
//
// Packages: typescript, @vue/language-core, @volar/typescript. When they are missing createService returns null.
// createModuleResolver (which file an import stands for) needs typescript only.

const fs = require('fs');
const path = require('path');

const MARK = / data-(?:u|uxb)="[^"]*"/g;

function loadTs() { try { return require('typescript'); } catch (e) { return null; } }

function load() {
  try {
    return {
      ts: require('typescript'),
      core: require('@vue/language-core'),
      decorate: require('@volar/typescript/lib/node/decorateLanguageServiceHost').decorateLanguageServiceHost,
      proxyOf: require('@volar/typescript/lib/node/proxyLanguageService').createProxyLanguageService,
      languageId: require('@volar/typescript/lib/common').resolveFileLanguageId,
    };
  } catch (e) { return null; }
}

// Compiler options and file list of the project, by TypeScript itself. `config`: the configuration file they come from,
// or null for a project without one (plain JavaScript), which is read as src/ with the usual aliases.
const DEFAULTS = {
  compilerOptions: { allowJs: true, checkJs: false, target: 'esnext', module: 'esnext', moduleResolution: 'bundler', baseUrl: '.', paths: { '@/*': ['src/*'], '~/*': ['src/*'] }, jsx: 'preserve', noImplicitThis: true },
  include: ['src/**/*'],
};
function configOf(ts, root) {
  const vueExt = [{ extension: 'vue', isMixedContent: true, scriptKind: ts.ScriptKind.Deferred }];
  for (const name of ['tsconfig.app.json', 'tsconfig.json', 'jsconfig.json']) {
    const file = path.join(root, name).replace(/\\/g, '/');
    if (!fs.existsSync(file)) continue;
    const parsed = ts.parseJsonSourceFileConfigFileContent(ts.readJsonConfigFile(file, ts.sys.readFile), ts.sys, root, {}, file, undefined, vueExt);
    if (parsed.fileNames.length) return { parsed, config: file };
  }
  return { parsed: ts.parseJsonConfigFileContent(DEFAULTS, ts.sys, root, {}, path.join(root, 'jsconfig.json'), undefined, vueExt), config: null };
}

// The file an import stands for: createModuleResolver(root)(from, spec) -> a path relative to root, or null when the
// import does not lead to a file of the project. Relative paths, the aliases of tsconfig / jsconfig (`paths`, `baseUrl`,
// `extends`), index files and extensions are resolved by TypeScript (ts.resolveModuleName).
// Two things TypeScript does not know are added: a .vue file is a module, and an import without extension may stand
// for a .vue file (`./Edit` -> ./Edit.vue, ./Edit/index.vue), as the bundlers of Vue 2 projects resolve it.
const resolvers = new Map();
function createModuleResolver(root0) {
  const ts = loadTs(); if (!ts) throw new Error('the package "typescript" is not installed next to the tools (see NODE_PATH)');
  const root = fs.realpathSync(path.resolve(root0));
  if (resolvers.has(root)) return resolvers.get(root);
  const options = { ...configOf(ts, root).parsed.options, allowJs: true, resolveJsonModule: true };
  // TypeScript looks for the declaration `X.vue.d.ts` of a module `X.vue`: the .vue file itself counts as that declaration
  const host = { ...ts.sys, getCurrentDirectory: () => root, fileExists: (f) => ts.sys.fileExists(f) || (/\.vue\.d\.ts$/.test(f) && ts.sys.fileExists(f.slice(0, -5))) };
  const cache = ts.createModuleResolutionCache(root, (x) => (ts.sys.useCaseSensitiveFileNames ? x : x.toLowerCase()), options);
  const answers = new Map();
  const one = (from, spec) => { const r = ts.resolveModuleName(spec, from, options, host, cache).resolvedModule; return r ? r.resolvedFileName.replace(/\.vue\.d\.ts$/, '.vue') : null; };
  const resolve = (fromRel, spec) => {
    const key = `${path.dirname(fromRel)}|${spec}`; if (answers.has(key)) return answers.get(key);
    const from = path.join(root, fromRel); let file = one(from, spec);
    if (!file && !/\.\w+$/.test(spec)) file = one(from, `${spec}.vue`) || one(from, `${spec}/index.vue`);
    if (file && fs.existsSync(file)) file = fs.realpathSync(file);
    const out = file && file.startsWith(`${root}/`) && !/\/node_modules\//.test(file) && !/\.d\.ts$/.test(file) ? path.relative(root, file) : null;
    answers.set(key, out); return out;
  };
  resolvers.set(root, resolve);
  return resolve;
}

function createService(root0) {
  const lib = load(); if (!lib) return null;
  const { ts, core } = lib;
  const root = fs.realpathSync(path.resolve(root0));
  const { parsed, config } = configOf(ts, root);
  const vueOptions = config ? core.createParsedCommandLine(ts, ts.sys, config).vueOptions : core.createParsedCommandLineByJson(ts, ts.sys, root, DEFAULTS).vueOptions;
  const options = { ...parsed.options, allowJs: true, noEmit: true, skipLibCheck: true, allowNonTsExtensions: true };
  // a project without the `vue` package (a test fixture): the types of the copy next to these tools
  if (!ts.sys.fileExists(path.join(root, 'node_modules/vue/package.json'))) {
    try { const own = path.dirname(require.resolve('vue/package.json')); options.paths = { ...(options.paths || {}), vue: [own] }; if (!options.baseUrl && !options.pathsBasePath) options.baseUrl = root; } catch (e) { /* no copy */ }
  }
  const fileNames = parsed.fileNames.slice();
  const snapshots = new Map(); const texts = new Map();
  const textOf = (file) => { if (!texts.has(file)) { const t = ts.sys.readFile(file); texts.set(file, t === undefined ? undefined : file.endsWith('.vue') ? t.replace(MARK, '') : t); } return texts.get(file); };
  const snapshot = (file) => { if (!snapshots.has(file)) { const t = textOf(file); snapshots.set(file, t === undefined ? undefined : ts.ScriptSnapshot.fromString(t)); } return snapshots.get(file); };
  const host = {
    getCompilationSettings: () => options,
    getScriptFileNames: () => fileNames,
    getScriptVersion: () => '0',
    getScriptSnapshot: snapshot,
    getScriptKind: (f) => (f.endsWith('.vue') ? ts.ScriptKind.Deferred : ts.getScriptKindFromFileName(f)),
    getCurrentDirectory: () => root,
    getDefaultLibFileName: (o) => ts.getDefaultLibFilePath(o),
    fileExists: ts.sys.fileExists, readFile: ts.sys.readFile, readDirectory: ts.sys.readDirectory,
    directoryExists: ts.sys.directoryExists, getDirectories: ts.sys.getDirectories, realpath: ts.sys.realpath,
    useCaseSensitiveFileNames: () => ts.sys.useCaseSensitiveFileNames,
  };
  const cache = ts.createModuleResolutionCache(root, (x) => (ts.sys.useCaseSensitiveFileNames ? x : x.toLowerCase()), options);
  host.getModuleResolutionCache = () => cache;
  host.resolveModuleNameLiterals = (literals, containing, redirected, opts, sourceFile) => literals.map((l) => ts.resolveModuleName(l.text, containing, opts, host, cache, redirected, sourceFile ? ts.getModeForUsageLocation(sourceFile, l, opts) : undefined));
  const language = core.createLanguage(
    [core.createVueLanguagePlugin(ts, options, vueOptions, (id) => id), { getLanguageId: lib.languageId }],
    new core.FileMap(ts.sys.useCaseSensitiveFileNames),
    (file) => { const s = snapshot(file); if (s) language.scripts.set(file, s); else language.scripts.delete(file); },
  );
  lib.decorate(ts, language, host);
  const { proxy, initialize } = lib.proxyOf(ts.createLanguageService(host));
  initialize(language);

  const inProject = (f) => f.startsWith(`${root}/`) && !/\/node_modules\//.test(f);
  const lineOf = (file, offset) => (textOf(file) || '').slice(0, offset).split('\n').length;
  // Definitions reached through multiple import chains share one immutable
  // project snapshot. Cache the raw service call before path-specific filtering.
  const queries = new Map();
  const ask = (method, file, offset) => {
    const key = method + ':' + file + ':' + offset;
    if (!queries.has(key)) {
      try { queries.set(key, proxy[method](file, offset) || []); }
      catch (e) { return []; }
    }
    return queries.get(key);
  };
  const answers = new Map();

  function at(rel, offset) {
    const key = `${rel}:${offset}`; if (answers.has(key)) return answers.get(key);
    let cur = { file: path.join(root, rel), start: offset }; let last = null; let implementations = 0; let asked = false; let stepped = false;
    const been = new Set();
    for (let hop = 0; hop < 8; hop += 1) {
      been.add(`${cur.file}:${cur.start}`);
      const fresh = (list) => list.map((d) => ({ file: d.fileName, start: d.textSpan.start, kind: d.kind, name: d.name })).filter((d) => !been.has(`${d.file}:${d.start}`));
      let defs = fresh(ask('getDefinitionAtPosition', cur.file, cur.start));
      // stopped at a member of a declared type (`load: () => Promise<void>` of an interface): who implements it
      if (!defs.length && last && /^(property|method)$/.test(last.kind) && !asked) {
        asked = true;
        defs = fresh(ask('getImplementationAtPosition', cur.file, cur.start)).filter((d) => inProject(d.file)).map((d) => ({ ...d, name: last.name }));
        implementations = defs.length;
      }
      if (!defs.length) break;
      // a place in the source of the project before a declaration file, that before a library
      const rank = (d) => (!inProject(d.file) ? 2 : /\.d\.ts$/.test(d.file) ? 1 : 0);
      const d = defs.slice().sort((x, y) => rank(x) - rank(y))[0];
      // the name after a property was the type of that property (`visible: Boolean`, `detail: NoticeDetail`), not a value
      // it is set from: the property is the answer
      if (stepped && (!inProject(d.file) || /^(interface|type|type parameter|enum|class|module|alias)$/.test(d.kind))) break;
      stepped = false;
      last = d;
      if (!inProject(d.file)) break;
      cur = { file: d.file, start: d.start };
      const text = textOf(d.file) || '';
      if (/\.d\.ts$/.test(d.file)) {
        // a name declared for auto-import: `const useX: typeof import('../store/user')['useX']`
        const end = text.indexOf('\n', d.start); const line = text.slice(d.start, end < 0 ? undefined : end);
        const m = /typeof import\((['"])[^'"]+\1\)(?:\.default)?(?:\[(['"])([\w$]+)\2\]|\.([\w$]+))/.exec(line);
        if (m) cur = { file: d.file, start: d.start + line.lastIndexOf(m[3] || m[4]) };
      } else if (d.kind === 'property') {
        // a property set from a name: `return { open: show }` -> `show`
        const m = /^[\w$]+\s*:\s*([\w$]+)\s*[,}\n]/.exec(text.slice(d.start, d.start + 200));
        if (m) { cur = { file: d.file, start: d.start + m[0].lastIndexOf(m[1]) }; stepped = true; }
      } else if (/^(const|let|var)$/.test(d.kind)) {
        // a renamed name taken out of an object: `const { open: show } = useX()` -> `open`
        const m = /([\w$]+)\s*:\s*$/.exec(text.slice(Math.max(0, d.start - 80), d.start));
        if (m) cur = { file: d.file, start: d.start - m[0].length };
      }
    }
    let out;
    if (!last) out = { kind: 'none' };
    else if (!inProject(last.file) || /\.d\.ts$/.test(last.file)) out = { kind: 'library', name: last.name };
    else if (implementations > 1) out = { kind: 'several', count: implementations, name: last.name };
    else out = { kind: 'function', file: path.relative(root, last.file), line: lineOf(last.file, last.start), start: last.start, name: last.name, what: last.kind };
    answers.set(key, out);
    return out;
  }
  // The declarations of the name at a place, as the service gives them, without the steps of `at`: for a name that has
  // to be compared with another one as it stands (a property of a component, written on its tag and read inside it).
  const declared = new Map();
  function declarations(rel, offset) {
    const key = `${rel}:${offset}`;
    if (!declared.has(key)) declared.set(key, ask('getDefinitionAtPosition', path.join(root, rel), offset).filter((d) => inProject(d.fileName) && !/\.d\.ts$/.test(d.fileName)).map((d) => ({ file: path.relative(root, d.fileName), start: d.textSpan.start, line: lineOf(d.fileName, d.textSpan.start), name: d.name, what: d.kind })));
    return declared.get(key);
  }
  return { at, declarations, root };
}

module.exports = { createService, createModuleResolver };
