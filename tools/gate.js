#!/usr/bin/env node
'use strict';

const fs = require('fs');
const path = require('path');
const { execSync } = require('child_process');
const L = require('./_lib');

const RESCAN_KEYS = { routes: 'routes', branches: 'branches', clickmap: 'clickmap', navgraph: 'navgraph', fields: 'fields', 'branch-eval': 'branchEval' };
const ALLOWED_VERDICTS = new Set(['route', 'external', 'overlay', 'native', 'noop', 'data-onClick', 'custom-event']);
const AUDIT_EXCLUDE = new Set(['AUDIT.json', 'validate-report.json', 'run-index.json', 'workspace-meta.json']);

function parseArgs(argv) {
  const args = { _: [] };
  for (let i = 0; i < argv.length; i += 1) {
    const item = argv[i];
    if (item.startsWith('--')) {
      const key = item.slice(2);
      const next = argv[i + 1];
      if (next && !next.startsWith('--')) {
        args[key] = next;
        i += 1;
      } else {
        args[key] = true;
      }
    } else {
      args._.push(item);
    }
  }
  return args;
}

function check(list, id, ok, detail) {
  list.push({ id, ok: Boolean(ok), detail: detail || '' });
}

function requireFile(root, rel) {
  return fs.existsSync(path.join(root, rel));
}

const PLAN_SECTIONS = ['范围与环境', '视口', '页面与预估', '缺失与阻塞', '需要人工确认', '工具链与启动'];

function planIssues(root, scope) {
  const file = path.join(root, 'preview/PLAN.md');
  if (!fs.existsSync(file)) return ['PLAN.md 不存在'];
  const text = readText(file);
  const issues = PLAN_SECTIONS.filter((name) => !text.includes(name)).map((name) => `缺章节:${name}`);
  for (const page of scope.pages || []) {
    if (!text.includes(page)) issues.push(`缺页面:${page}`);
  }
  return issues;
}

function viewportIssues(scope) {
  const legalDevice = ['pc', 'mobile', 'both'].includes(scope.device);
  const viewports = scope.viewports || {};
  const required = legalDevice ? (scope.device === 'both' ? ['pc', 'mobile'] : [scope.device]) : [];
  const bad = required.filter((name) => {
    const vp = viewports[name];
    return !vp || !Number.isFinite(vp.width) || !Number.isFinite(vp.height) || !Number.isFinite(vp.dpr)
      || vp.width <= 0 || vp.height <= 0 || vp.dpr <= 0;
  });
  return { legalDevice, bad };
}

function specFor(specs, page) {
  return specs.get(page) || null;
}

function plan(root) {
  const checks = [];
  const scope = L.loadScope(root);
  const inv = L.loadInventory(root);
  const specs = L.loadSpecs(root);

  const names = ['routes', 'branches', 'clickmap', 'navgraph', 'fields', 'branch-eval'];
  const missing = names.filter((n) => !inv[n]);
  check(checks, 'inventory-files', missing.length === 0, missing.length ? `missing: ${missing}` : 'all six present');

  const emptyScanner = names.filter((n) => inv[n] && !String(inv[n].scanner || '').trim());
  check(checks, 'inventory-scanner', emptyScanner.length === 0, emptyScanner.length ? `empty scanner: ${emptyScanner}` : 'scanner present');

  const rescanMismatch = names.filter((n) => {
    if (!inv[n]) return true;
    const key = RESCAN_KEYS[n];
    return String(scope.rescan?.[key] || '').trim() !== String(inv[n].scanner || '').trim();
  });
  check(checks, 'scanner-rescan', rescanMismatch.length === 0, rescanMismatch.length ? `mismatch: ${rescanMismatch}` : 'scanner matches rescan');

  const allPages = (inv.routes?.routes || []).map((r) => r.page);
  const declared = [...(scope.pages || []), ...((scope.excluded || []).map((e) => e.page))];
  const expectedKeys = L.computePageKeys(declared);
  const keyMismatch = Object.keys(expectedKeys).filter((k) => scope.pageKeys?.[k] !== expectedKeys[k]);
  const keyCoverage = declared.filter((p) => !scope.pageKeys?.[p]);
  check(checks, 'page-keys', keyMismatch.length === 0 && keyCoverage.length === 0,
    keyMismatch.length || keyCoverage.length ? `mismatch=${keyMismatch} missing=${keyCoverage}` : 'page keys valid');

  const declaredSet = new Set(declared);
  const routeSet = new Set(allPages);
  const onlyRoute = [...routeSet].filter((p) => !declaredSet.has(p)).sort();
  const onlyDeclared = [...declaredSet].filter((p) => !routeSet.has(p)).sort();
  const overlap = (scope.pages || []).filter((p) => (scope.excluded || []).some((e) => e.page === p));
  check(checks, 'scope-partition', onlyRoute.length === 0 && onlyDeclared.length === 0 && overlap.length === 0,
    `onlyRoute=${onlyRoute} onlyDeclared=${onlyDeclared} overlap=${overlap}`);

  const noSpec = (scope.pages || []).filter((p) => !specFor(specs, p));
  check(checks, 'specs-exist', noSpec.length === 0, noSpec.length ? `missing specs: ${noSpec}` : 'all pages have specs');

  const badEstimate = (scope.pages || []).filter((p) => {
    const spec = specFor(specs, p);
    const e = spec?.estimate?.expected;
    return !e || !Number.isInteger(e.main) || !Number.isInteger(e.edge) || e.main < 0 || e.edge < 0;
  });
  check(checks, 'estimate', badEstimate.length === 0, badEstimate.length ? `bad estimate: ${badEstimate}` : 'main/edge estimates present');

  const coveredBranches = new Set();
  for (const spec of specs.values()) {
    for (const scene of spec.scenarios || []) for (const id of scene.covers || []) coveredBranches.add(id);
    for (const item of spec.blocked || []) if (item.branchId) coveredBranches.add(item.branchId);
  }
  const branchIds = (inv.branches?.branches || []).map((b) => b.id);
  const unowned = branchIds.filter((id) => !coveredBranches.has(id)).sort();
  check(checks, 'branch-attribution', unowned.length === 0, unowned.length ? `unowned branches: ${unowned}` : 'every branch owned');

  const evalIds = new Set((inv['branch-eval']?.results || []).map((item) => item.id));
  const missingEval = branchIds.filter((id) => !evalIds.has(id)).sort();
  check(checks, 'branch-eval-coverage', missingEval.length === 0,
    missingEval.length ? `branch-eval missing: ${missingEval.slice(0, 20)}` : 'branch-eval covers every branch');

  const badScene = [];
  for (const spec of specs.values()) {
    for (const scene of spec.scenarios || []) {
      const id = String(scene.id || '');
      if (!id || /[\/\\\s]/.test(id) || id.startsWith('-') || id.includes('..')) badScene.push(`${spec.page}:${id}`);
      if (scene.tier && !['main', 'edge'].includes(scene.tier)) badScene.push(`${spec.page}:${id}:tier`);
    }
  }
  check(checks, 'scene-ids', badScene.length === 0, badScene.length ? `bad scene ids: ${badScene.slice(0, 10)}` : 'scene ids valid');

  const vp = viewportIssues(scope);
  check(checks, 'scope-viewports', vp.legalDevice && vp.bad.length === 0, `device=${scope.device} bad=${vp.bad}`);

  const issues = planIssues(root, scope);
  check(checks, 'plan-file', issues.length === 0, issues.slice(0, 10).join('; '));

  return checks;
}

function readText(file) {
  return fs.readFileSync(file, 'utf8');
}

function checkSnapshot(html, rel) {
  const errors = [];
  if (/<script\b/i.test(html)) errors.push(`${rel}:script`);
  const attrs = /(?:src|href)\s*=\s*["']([^"']+)["']/gi;
  let match;
  while ((match = attrs.exec(html)) !== null) {
    const value = match[1].trim();
    if (/^(https?:)?\/\//i.test(value) || value.startsWith('/')) errors.push(`${rel}:external:${value.slice(0, 60)}`);
  }
  if (/url\(\s*['"]?(?:https?:)?\/\//i.test(html)) errors.push(`${rel}:css-url`);
  if (/@import\s+(?:url\()?['"]?(?:https?:)?\/\//i.test(html)) errors.push(`${rel}:css-import`);
  const ids = new Set();
  let idMatch;
  const idRe = /\bid\s*=\s*["']([^"']+)["']/gi;
  while ((idMatch = idRe.exec(html)) !== null) ids.add(idMatch[1]);
  const useRe = /<(?:use|image)\b[^>]*(?:href|xlink:href)\s*=\s*["']#([^"']+)["']/gi;
  while ((match = useRe.exec(html)) !== null) {
    if (!ids.has(match[1])) errors.push(`${rel}:use-missing:${match[1]}`);
  }
  const imgRe = /<img\b[^>]*>/gi;
  while ((match = imgRe.exec(html)) !== null) {
    const tag = match[0];
    const w = /\bwidth\s*=\s*["']?(\d+(?:\.\d+)?)/i.exec(tag);
    const h = /\bheight\s*=\s*["']?(\d+(?:\.\d+)?)/i.exec(tag);
    if (!w || !h || Number(w[1]) <= 0 || Number(h[1]) <= 0) errors.push(`${rel}:img-size`);
  }
  return errors;
}

function runRescan(root, scope) {
  const dir = path.join(root, 'preview/run/.rescan');
  fs.mkdirSync(dir, { recursive: true });
  const results = [];
  for (const name of Object.keys(RESCAN_KEYS)) {
    const key = RESCAN_KEYS[name];
    const command = scope.rescan?.[key];
    if (!command) {
      results.push({ name, ok: false, detail: 'missing rescan command' });
      continue;
    }
    const out = path.join(dir, `${name}.json`);
    try {
      execSync(command, { cwd: root, stdio: 'pipe', env: { ...process.env, JSON_OUT: out }, timeout: 120000 });
      const fresh = L.readJson(out);
      const disk = L.readJson(path.join(root, 'preview/run/02-inventory', `${name}.json`));
      const same = L.canonical(fresh) === L.canonical(disk);
      results.push({ name, ok: same, detail: same ? 'identical' : 'rescan differs' });
    } catch (err) {
      results.push({ name, ok: false, detail: String(err.message || err).slice(0, 300) });
    }
  }
  return results;
}

function audit(root, opts) {
  const checks = [];
  const scope = L.loadScope(root);
  const inv = L.loadInventory(root);
  const specs = L.loadSpecs(root);

  const routePages = new Set((inv.routes?.routes || []).map((r) => r.page));
  const declared = new Set([...(scope.pages || []), ...((scope.excluded || []).map((e) => e.page))]);
  const pages = new Set(scope.pages || []);
  const boundaryPages = new Set((scope.excluded || []).filter((e) => e.boundary).map((e) => e.page));
  const overlap = (scope.pages || []).filter((p) => (scope.excluded || []).some((e) => e.page === p));
  check(checks, 'scope-pages', routePages.size === declared.size && [...routePages].every((p) => declared.has(p)) && overlap.length === 0,
    `routes=${routePages.size} declared=${declared.size} overlap=${overlap.length}`);

  const legalDevice = ['pc', 'mobile', 'both'].includes(scope.device);
  check(checks, 'scope-device', legalDevice, `device=${scope.device}`);
  const viewports = scope.viewports || {};
  const requiredViewports = scope.device === 'both' ? ['pc', 'mobile'] : [scope.device];
  const badViewports = legalDevice ? requiredViewports.filter((name) => {
    const vp = viewports[name];
    return !vp || !Number.isFinite(vp.width) || !Number.isFinite(vp.height) || !Number.isFinite(vp.dpr)
      || vp.width <= 0 || vp.height <= 0 || vp.dpr <= 0;
  }) : ['device-invalid'];
  check(checks, 'scope-viewports', badViewports.length === 0, `bad=${badViewports} viewports=${Object.keys(viewports)}`);

  const ownership = scope.ownership || {};
  check(checks, 'scope-ownership', Boolean(String(ownership.mount || '').trim()) && Boolean(String(ownership.note || '').trim()),
    `mount=${ownership.mount || ''} note=${ownership.note ? 'present' : ''}`);

  const badExcluded = (scope.excluded || []).filter((item) => !item.page || !String(item.reason || '').trim());
  check(checks, 'scope-excluded', badExcluded.length === 0, badExcluded.map((item) => item.page || '?').join(','));

  const branchIds = (inv.branches?.branches || []).map((b) => b.id);
  const covered = new Set();
  const feeds = new Set();
  for (const spec of specs.values()) {
    for (const scene of spec.scenarios || []) {
      for (const id of scene.covers || []) covered.add(id);
      for (const id of scene.feeds || []) feeds.add(id);
    }
    for (const item of spec.blocked || []) {
      if (item.branchId) covered.add(item.branchId);
      if (item.fieldId && item.reason === 'missing-data') feeds.add(item.fieldId);
    }
  }
  const unowned = branchIds.filter((id) => !covered.has(id)).sort();
  check(checks, 'branch-coverage', unowned.length === 0, unowned.length ? `unowned: ${unowned.slice(0, 20)}` : 'all branches covered');

  const fieldIds = (inv.fields?.fields || []).map((f) => f.id);
  const unfed = fieldIds.filter((id) => !feeds.has(id)).sort();
  check(checks, 'field-coverage', unfed.length === 0, unfed.length ? `unfed: ${unfed.slice(0, 20)}` : 'all fields fed or blocked');

  const external = new Set((inv.clickmap?.items || []).filter((i) => i.kind === 'external').map((i) => i.id));
  const exits = new Set();
  for (const spec of specs.values()) for (const exit of spec.exits || []) exits.add(exit.id);
  const missingExits = [...external].filter((id) => !exits.has(id)).sort();
  check(checks, 'external-exits', missingExits.length === 0, missingExits.length ? `missing exits: ${missingExits}` : 'external exits complete');

  const unrecognized = new Set((inv.clickmap?.items || []).filter((i) => i.kind === 'unrecognized').map((i) => i.id));
  const resolved = new Set();
  const badVerdict = [];
  for (const spec of specs.values()) {
    for (const item of spec.resolved || []) {
      if (!ALLOWED_VERDICTS.has(item.verdict)) badVerdict.push(`${item.id}:${item.verdict}`);
      resolved.add(item.id);
    }
  }
  const unresolved = [...unrecognized].filter((id) => !resolved.has(id)).sort();
  check(checks, 'unrecognized', unresolved.length === 0 && badVerdict.length === 0, `unresolved=${unresolved.slice(0, 20)} badVerdict=${badVerdict}`);

  const expected = [];
  for (const page of scope.pages || []) {
    const spec = specFor(specs, page);
    for (const scene of spec?.scenarios || []) {
      if (!L.isMainScene(scene) && !scope.diagrams?.edge) continue;
      expected.push({ page, scene, png: L.scenePng(scope, page, scene), html: L.sceneHtml(scope, page, scene) });
    }
  }
  const missingArtifacts = expected.filter((item) => !requireFile(root, path.join('preview/pages', item.png)) || !requireFile(root, path.join('preview/snapshots', item.html)));
  const expectedSet = new Set(expected.map((e) => `preview/pages/${e.png}`));
  const orphans = L.listFiles(path.join(root, 'preview/pages'), (f) => f.endsWith('.png'))
    .map((f) => path.relative(root, f).split(path.sep).join('/'))
    .filter((f) => !expectedSet.has(f));
  check(checks, 'artifact-files', missingArtifacts.length === 0 && orphans.length === 0,
    `missing=${missingArtifacts.slice(0, 10).map((m) => m.png)} orphans=${orphans.slice(0, 10)}`);

  const snapshotErrors = [];
  for (const item of expected) {
    const file = path.join(root, 'preview/snapshots', item.html);
    if (!fs.existsSync(file)) continue;
    snapshotErrors.push(...checkSnapshot(readText(file), item.html));
  }
  check(checks, 'snapshot-inline', snapshotErrors.length === 0, snapshotErrors.slice(0, 20).join('; '));

  const badDevice = [];
  for (const spec of specs.values()) {
    for (const scene of spec.scenarios || []) {
      const device = scene.device || scope.device;
      if (device !== 'both' && !scope.viewports?.[device]) badDevice.push(`${spec.page}:${scene.id}:${device}`);
    }
  }
  check(checks, 'device-scenes', badDevice.length === 0, badDevice.slice(0, 20).join('; '));

  const badImages = snapshotErrors.filter((e) => e.endsWith(':img-size'));
  check(checks, 'icon-box', badImages.length === 0, badImages.slice(0, 20).join('; '));

  const roundtrip = [];
  for (const page of scope.pages || []) {
    const spec = specFor(specs, page);
    if (!spec?.mapping) continue;
    const file = path.join(root, 'preview/run/roundtrip', `${page}.json`);
    if (!fs.existsSync(file)) roundtrip.push(`${page}:missing`);
    else if (!L.readJson(file).ok) roundtrip.push(`${page}:not-ok`);
  }
  check(checks, 'roundtrip', roundtrip.length === 0, roundtrip.slice(0, 20).join('; '));

  const assertFailures = [];
  for (const page of scope.pages || []) {
    const spec = specFor(specs, page);
    const actions = (spec?.scenarios || []).filter((s) => L.hasActions(s));
    if (!actions.length) continue;
    const file = path.join(root, 'preview/run/assertions', `${page}.json`);
    if (!fs.existsSync(file)) {
      assertFailures.push(`${page}:missing-file`);
      continue;
    }
    const data = L.readJson(file);
    const byScene = new Map((data.scenes || []).map((s) => [s.id ?? s.scene, s]));
    for (const scene of actions) {
      if (!byScene.get(scene.id)?.ok) assertFailures.push(`${page}:${scene.id}`);
    }
  }
  check(checks, 'interaction-assert', assertFailures.length === 0, assertFailures.slice(0, 20).join('; '));

  const roundtripFailures = [];
  for (const page of scope.pages || []) {
    const spec = specFor(specs, page);
    if (!spec || spec.mapping !== true) continue;
    const file = path.join(root, 'preview/run/roundtrip', `${page}.json`);
    if (!fs.existsSync(file)) { roundtripFailures.push(`${page}:missing-file`); continue; }
    const data = L.readJson(file);
    if (data.ok !== true) roundtripFailures.push(`${page}:not-ok`);
  }
  check(checks, 'roundtrip', roundtripFailures.length === 0, roundtripFailures.slice(0, 20).join('; '));

  const provenance = [];
  for (const page of scope.pages || []) {
    const spec = specFor(specs, page);
    const mainScenes = (spec?.scenarios || []).filter(L.isMainScene);
    if (!mainScenes.length) continue;
    const file = path.join(root, 'preview/run/sources', `${page}.json`);
    if (!fs.existsSync(file)) {
      provenance.push(`${page}:missing-file`);
      continue;
    }
    const data = L.readJson(file);
    const byScene = new Map((data.scenes || []).map((s) => [s.sceneId ?? s.scene, s]));
    for (const scene of mainScenes) {
      const entry = byScene.get(scene.id);
      if (!entry || !(entry.texts || []).length) provenance.push(`${page}:${scene.id}:no-texts`);
      else {
        for (const text of entry.texts || []) {
          const from = String(text.from || '');
          if (!from || from.includes('..')) { provenance.push(`${page}:${scene.id}:bad-from`); continue; }
          if (/^(api:|https?:)/.test(from)) continue;
          if (from.startsWith('@')) {
            const external = from.match(/^@([^/]+)\/(.+):(\d+)$/);
            if (!external) { provenance.push(`${page}:${scene.id}:bad-location:${from}`); continue; }
            const base = scope.evidenceRoots?.[external[1]];
            if (!base) { provenance.push(`${page}:${scene.id}:unknown-evidence-root:${external[1]}`); continue; }
            const file = path.join(base, external[2]);
            if (!fs.existsSync(file) || !fs.statSync(file).isFile()) { provenance.push(`${page}:${scene.id}:missing-file:${from}`); continue; }
            const lines = readText(file).split(/\r?\n/).length;
            const line = Number(external[3]);
            if (line < 1 || line > lines) provenance.push(`${page}:${scene.id}:line-out-of-range:${from}`);
            continue;
          }
          const match = from.match(/^(.*):(\d+)$/);
          if (!match) { provenance.push(`${page}:${scene.id}:bad-location:${from}`); continue; }
          const file = path.join(root, match[1]);
          if (!fs.existsSync(file) || !fs.statSync(file).isFile()) { provenance.push(`${page}:${scene.id}:missing-file:${match[1]}`); continue; }
          const lines = readText(file).split(/\r?\n/).length;
          const line = Number(match[2]);
          if (line < 1 || line > lines) provenance.push(`${page}:${scene.id}:line-out-of-range:${from}`);
        }
      }
    }
  }
  check(checks, 'provenance', provenance.length === 0, provenance.slice(0, 20).join('; '));

  const blockedIssues = [];
  for (const page of scope.pages || []) {
    const file = path.join(root, 'preview/run/sources', `${page}.json`);
    if (!fs.existsSync(file)) continue;
    const data = L.readJson(file);
    for (const item of data.blocked || []) {
      if (!String(item.reason || '').trim()) blockedIssues.push(`${page}:missing-reason`);
      if (!(item.evidence || []).length) blockedIssues.push(`${page}:missing-evidence`);
    }
  }
  check(checks, 'provenance-blocked', blockedIssues.length === 0, blockedIssues.slice(0, 20).join('; '));

  const envFile = path.join(root, 'preview/run/01-env.json');
  let fontOk = false;
  let fontDetail = '01-env.json missing';
  if (fs.existsSync(envFile)) {
    const env = L.readJson(envFile);
    const allowed = env.allowedFonts || [];
    const samples = env.samples || [];
    const bad = [];
    for (const sample of samples) {
      for (const font of sample.fonts || []) {
        const accepted = allowed.some((name) => font === name || font.startsWith(`${name} `));
        if (!accepted) bad.push(font);
      }
    }
    const withFonts = samples.filter((sample) => (sample.fonts || []).length > 0).length;
    fontOk = Boolean(env.playwrightOk) && withFonts > 0 && bad.length === 0;
    fontDetail = `playwrightOk=${env.playwrightOk} samples=${samples.length} withFonts=${withFonts} bad=${bad}`;
  }
  check(checks, 'font', fontOk, fontDetail);

  const badEstimate = (scope.pages || []).filter((p) => {
    const e = specFor(specs, p)?.estimate?.expected;
    return !e || !Number.isInteger(e.main) || !Number.isInteger(e.edge);
  });
  check(checks, 'estimate', badEstimate.length === 0, badEstimate.join(','));

  const allowedTargets = new Set([...pages, ...boundaryPages]);
  const flowIssues = [];
  for (const edge of inv.navgraph?.edges || []) {
    if (!allowedTargets.has(edge.from)) flowIssues.push(`from:${edge.from}`);
    if (!allowedTargets.has(edge.to)) flowIssues.push(`to:${edge.to}`);
  }
  check(checks, 'flow-closure', flowIssues.length === 0, flowIssues.slice(0, 20).join('; '));

  const entryIssues = [];
  for (const edge of inv.navgraph?.edges || []) {
    if (!edge.query) continue;
    const spec = specFor(specs, edge.from);
    const scenes = spec?.scenarios || [];
    if (!scenes.some((s) => s.entry === edge.query)) entryIssues.push(`${edge.id}`);
  }
  check(checks, 'entry-type', entryIssues.length === 0, entryIssues.slice(0, 20).join('; '));

  if (opts.final) {
    if (!scope.diagrams?.asked) check(checks, 'final-diagrams-asked', false, 'diagrams.asked is false');
    else check(checks, 'final-diagrams-asked', true, 'asked');

    if (scope.diagrams?.edge) {
      const missingEdge = [];
      for (const page of scope.pages || []) {
        const spec = specFor(specs, page);
        for (const scene of (spec?.scenarios || []).filter((s) => s.tier === 'edge')) {
          const png = L.scenePng(scope, page, scene);
          const html = L.sceneHtml(scope, page, scene);
          if (!requireFile(root, path.join('preview/pages', png))) missingEdge.push(png);
          if (!requireFile(root, path.join('preview/snapshots', html))) missingEdge.push(html);
        }
      }
      check(checks, 'final-edge', missingEdge.length === 0, missingEdge.slice(0, 20).join('; '));
    }
    if (scope.diagrams?.flow) {
      const pdfs = L.listFiles(path.join(root, 'preview/flows'), (f) => f.endsWith('.pdf'));
      check(checks, 'final-flow', pdfs.length > 0, `pdfs=${pdfs.length}`);
    }
    if (scope.diagrams?.sitemap) {
      check(checks, 'final-sitemap', requireFile(root, 'preview/flows/总图-页面关系网.pdf'), 'sitemap pdf');
    }
    if (scope.diagrams?.sections) {
      const files = L.listFiles(path.join(root, 'preview/pages/sections'), (f) => f.endsWith('.png'));
      check(checks, 'final-sections', files.length > 0, `section pngs=${files.length}`);
    }
    if (scope.diagrams?.flow || scope.diagrams?.sitemap) {
      const sources = L.listFiles(path.join(root, 'preview/run/diagram-sources'), (f) => f.endsWith('.json'));
      check(checks, 'final-diagram-sources', sources.length > 0, `diagram sources=${sources.length}`);
    }

    const planProblems = planIssues(root, scope);
    check(checks, 'final-plan', planProblems.length === 0, planProblems.slice(0, 10).join('; '));

    const run = path.join(root, 'preview/run');
    const packetsDir = path.join(run, 'transition-packets');
    const resultsDir = path.join(run, 'transition-results');
    const packetFiles = L.listFiles(packetsDir, (f) => f.endsWith('.json'));
    const reviewIssues = [];
    if (!requireFile(root, 'preview/run/interaction-bundle.json')) reviewIssues.push('interaction-bundle.json 缺失');
    if (!packetFiles.length) reviewIssues.push('无 transition packets');

    const ledgerFile = path.join(run, 'transition-review-ledger.json');
    const ledger = fs.existsSync(ledgerFile) ? L.readJson(ledgerFile) : { entries: [] };
    const entries = new Map((ledger.entries || []).map((item) => [item.transitionId, item]));
    for (const packetFile of packetFiles) {
      const packet = L.readJson(packetFile);
      const tid = packet.transitionId;
      if (!entries.has(tid)) reviewIssues.push(`${tid}:ledger 缺条目`);
      const resultFile = path.join(resultsDir, `${tid}.json`);
      if (!fs.existsSync(resultFile)) { reviewIssues.push(`${tid}:缺审查结果`); continue; }
      const result = L.readJson(resultFile);
      const expectedImages = (packet.imagesToInspect || []).slice().sort();
      const actualImages = (result.imagesInspected || []).slice().sort();
      if (L.canonical(expectedImages) !== L.canonical(actualImages)) reviewIssues.push(`${tid}:imagesInspected 不一致`);
      const expectedRules = (packet.reviewRules || []).slice().sort();
      const actualRules = (result.ruleResults || []).map((item) => item.ruleId).sort();
      if (L.canonical(expectedRules) !== L.canonical(actualRules)) reviewIssues.push(`${tid}:规则覆盖不完整`);
      if (!['pass', 'finding', 'insufficient-evidence', 'needs-runtime-check'].includes(result.verdict)) {
        reviewIssues.push(`${tid}:verdict 非法`);
      }
      if (result.verdict === 'finding' && !(result.findings || []).length) reviewIssues.push(`${tid}:finding 为空`);
    }
    for (const entry of ledger.entries || []) {
      if (entry.status === 'pending') reviewIssues.push(`${entry.transitionId}:未审查`);
    }
    check(checks, 'final-review-coverage', reviewIssues.length === 0, reviewIssues.slice(0, 20).join('; '));

    for (const [id, file] of [
      ['final-component-layout', 'preview/run/component-layout-audit.json'],
      ['final-interaction-logic', 'preview/run/interaction-logic-audit.json'],
      ['final-reproduction', 'preview/run/reproduction-gate.json'],
    ]) {
      const full = path.join(root, file);
      if (!fs.existsSync(full)) { check(checks, id, false, `${file} 缺失`); continue; }
      const data = L.readJson(full);
      check(checks, id, data.ok === true, `ok=${data.ok}`);
    }

    const styleFile = path.join(root, 'preview/run/style-deps.json');
    if (!fs.existsSync(styleFile)) {
      check(checks, 'final-style-deps', false, 'style-deps.json 缺失');
    } else {
      const style = L.readJson(styleFile);
      if (style.ok === true) {
        check(checks, 'final-style-deps', true, 'ok=true');
      } else {
        const defectsFile = path.join(root, 'preview/run/productDefects.json');
        const defects = fs.existsSync(defectsFile) ? L.readJson(defectsFile) : { defects: [] };
        const text = L.canonical(defects);
        const uncovered = (style.missingCss || []).filter((pkg) => !text.includes(pkg));
        check(checks, 'final-style-deps', uncovered.length === 0,
          uncovered.length ? `missingCss 未进入 productDefects: ${uncovered}` : '已登记 productDefects');
      }
    }
  }

  if (opts.rescan) {
    const results = runRescan(root, scope);
    check(checks, 'rescan', results.every((r) => r.ok), results.map((r) => `${r.name}:${r.ok}`).join(','));
  }

  return checks;
}

function bodyHash(root, checks) {
  const files = L.listFiles(path.join(root, 'preview'), (f) => {
    if (!/\.(json|html|png|md)$/i.test(f)) return false;
    if (f.includes(`${path.sep}.rescan${path.sep}`)) return false;
    if (AUDIT_EXCLUDE.has(path.basename(f))) return false;
    return true;
  }).map((f) => [path.relative(root, f).split(path.sep).join('/'), L.sha256File(f)]);
  return L.sha256(L.canonical({ checks, files }));
}

function main() {
  const args = parseArgs(process.argv.slice(2));
  const command = args._[0];
  const root = path.resolve(args.root || process.cwd());
  if (!['plan', 'audit'].includes(command)) {
    console.error('usage: gate.js <plan|audit> --root <root> [--final] [--rescan] [--now ISO]');
    process.exit(2);
  }
  if (!fs.existsSync(path.join(root, 'preview/run/00-scope.json'))) {
    console.error(`00-scope.json not found under ${root}`);
    process.exit(2);
  }

  const checks = command === 'plan' ? plan(root) : audit(root, args);
  const ok = checks.every((c) => c.ok);
  const result = {
    ok,
    mode: command,
    checks,
    bodySha256: bodyHash(root, checks),
    generatedAt: args.now || null,
  };
  const out = path.join(root, 'preview/run', command === 'plan' ? 'plan-gate.json' : 'AUDIT.json');
  L.writeJson(out, result);

  for (const item of checks) {
    if (!item.ok) console.error(`FAIL ${item.id}: ${item.detail}`);
  }
  console.log(`${command} ok=${ok} checks=${checks.length} bodySha256=${result.bodySha256}`);
  process.exit(ok ? 0 : 1);
}

main();
