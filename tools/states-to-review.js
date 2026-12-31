#!/usr/bin/env node
'use strict';

// Bridge from rendered page states (explore.js) to the rule walkthrough of the original skill (S8).
// It lays the states out the way the original review scripts expect, so that review_method.py,
// review_queue.py and the 20 UX rules are used unchanged:
//   <out>/preview/pages/<page>--<label>.png|.html     one picture and one frozen page per state
//   <out>/preview/run/interaction-bundle.json         pages (nodes) with their screenshots
//   <out>/preview/run/transition-packets/TR-*.json    written by review_method.py: normal page -> state
// What the original packets do not carry is added here: the CAUSE of each state (which response
// was changed and how, which actions were performed), what the program saw change on screen, and
// what the program checks already reported. With --no-cause the packets are left as the original
// scripts write them (used to compare reviews with and without the cause).
//
// Usage: node states-to-review.js --runs <dir>[,<dir>...] --out <review root> [--candidates <file>[,...]]
//          [--inventory inventory.json] [--select <file with one "<run label>/<page>/<state id>" per line>] [--no-cause]
//   <dir> holds <page>/report.json as written by explore.js; its last path segment is the run label (v0, v5, ...).

const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');

const opt = {};
{ const a = process.argv.slice(2); for (let i = 0; i < a.length; i += 1) if (a[i].startsWith('--')) opt[a[i].slice(2)] = a[i + 1] && !a[i + 1].startsWith('--') ? a[i += 1] : true; }
if (!opt.out || (!opt.runs && !opt.depth)) { console.error('usage: node states-to-review.js --runs <dir>[,...] --out <review root> [--depth <dir>] [--candidates f1,f2] [--inventory f] [--select f] [--no-cause]'); process.exit(2); }

const SKILL = path.resolve(__dirname, '..');
const out = path.resolve(opt.out);
const depthDir = opt.depth ? path.resolve(opt.depth) : null;
const pagesDir = path.join(out, 'preview/pages'); const runDir = path.join(out, 'preview/run');
fs.mkdirSync(pagesDir, { recursive: true }); fs.mkdirSync(runDir, { recursive: true });
const units = new Map();
if (opt.inventory) for (const u of JSON.parse(fs.readFileSync(opt.inventory, 'utf8')).units) units.set(u.id, u);
const proposals = new Map(); // candidate id as written by the proposer -> candidate
for (const f of String(opt.candidates || '').split(',').filter(Boolean)) { const d = JSON.parse(fs.readFileSync(f, 'utf8')); for (const list of Object.values(d)) for (const c of list) proposals.set(c.id, c); }
const select = opt.select ? new Set(fs.readFileSync(opt.select, 'utf8').split('\n').map((s) => s.trim()).filter(Boolean)) : null;

const unitText = (id) => { const u = units.get(id); return u ? `${u.kind} "${(u.text || u.condition || '').slice(0, 50)}" (${u.file}:${u.line})` : id; };

// One sentence that says what was done to obtain the state.
function describe(c) {
  const id = c.id.replace(/^[\w-]+:/, '');
  const p = proposals.get(id);
  let key = c.key || (p && p.endpoint) || '';
  const acts = p && p.actions ? p.actions.map((a) => (a.click ? `click ${a.click}` : a.fill ? `fill ${a.fill[0]} with "${a.fill[1]}"` : a.hover ? `hover ${a.hover}` : JSON.stringify(a))) : [];
  let s, requestAtAction;
  const shape = /^(null|long|huge|many) (\S+ \S+) (.*)$/.exec(id);
  const empty = /^empty (\S+ \S+) (.*)$/.exec(id);
  const named = /^(value|other) (\S+ \S+) (\S+)(?: = (.*))?$/.exec(id);
  if (c.kind === 'shape-combined') s = `In the response of ${key}, ${(c.fields || []).length} fields are very long (text) or very large (number) at the same time, each list field in a different row: ${(c.fields || []).map((f) => `\`${f}\``).join(', ')}. Each change is the same as if only that field had been changed.`;
  else if (shape) s = `In the response of ${shape[2]}, ${{ null: `the value at \`${shape[3]}\` is null (missing)`, long: `the text at \`${shape[3]}\` is very long (about 190 characters, no spaces)`, huge: `the number at \`${shape[3]}\` is very large`, many: `the list at \`${shape[3]}\` has 60 rows` }[shape[1]]}. Everything else is the recorded normal response.`;
  else if (named) s = named[1] === 'value' ? `In the response of ${named[2]}, \`${named[3]}\` holds ${named[4]}: another value that the code of the page compares this field with.` : `In the response of ${named[2]}, \`${named[3]}\` holds a value that no comparison in the code of the page names.`;
  else if (c.kind === 'click-then') {
    const m = /^(.*) then (http500|pending|empty) (\S+ \S+)$/.exec(id);
    const pathLabel = String(c.controlId || m?.[1] || id).replace(/^click:/, '').replace(/^click /, '');
    // The label describes a path. It is not a list of executable selectors.
    if (!acts.length) acts.push('click path ' + pathLabel);
    key = c.followup?.key || m?.[3] || key;
    const result = {http500:'fails with HTTP 500', pending:'never returns', empty:'returns an empty list'}[m?.[2]];
    const observed = c.followup;
    const step = observed && Number.isInteger(observed.step) ? ' at action ' + observed.step : '';
    s = 'The user attempts the click path ' + pathLabel + '. ';
    if (observed) {
      const applied = Boolean(result && observed.key && observed.key === m[3] &&
        observed.applied === true && Number.isInteger(observed.step) && observed.step > 0);
      requestAtAction = {step: observed.step, applied};
    }
    if (!key || !result || (observed && !requestAtAction.applied)) {
      s += 'The intended request change' + step + ' was not verified. Do not infer a product failure from this attempt.';
    } else {
      s += 'The request ' + key + step + (observed ? ' ' : ' is configured so that it ') + result + '.';
    }
  }
  else if (c.kind === 'identity') s = `The page is opened by another account of the project ("${id.replace(/^as /, '')}") with the responses the backend gives that account.`;
  else if (id === 'all http500') s = 'Every request of the page fails with HTTP 500 at the same time (the backend as a whole is down).';
  else if (/^narrow (\d+)px$/.test(id)) s = `All requests return their recorded normal responses; the browser window is ${/^narrow (\d+)px$/.exec(id)[1]} px wide instead of 1440 px.`;
  else if (/^url without /.test(id)) s = `The page is opened without the parameter \`${id.replace(/^url without /, '')}\` in its address.`;
  else if (id === 'url unknown id') s = 'The page is opened for an object that does not exist (the number at the end of its address is replaced).';
  else if (empty) s = `The list \`${empty[2]}\` in the response of ${empty[1]} is empty (the request itself succeeds).`;
  else if (c.mutation === 'timeout') s = c.timedOutAfter ? `The request ${key} never returns, and the time limit the page gave it (${c.timedOutAfter} ms) has passed.` : `The request ${key} never returns: the user is still waiting for it (the page set no time limit for it).`;
  else if (c.mutation === 'pending' || /^pending /.test(id)) s = `The request ${key || id.replace(/^pending /, '')} never returns: the user is still waiting for it.`;
  else if (/^http\d+/.test(c.mutation || '') || /^http\d+ /.test(id)) s = `The request ${key || id.replace(/^http\d+ /, '')} fails with HTTP ${(/http(\d+)/.exec(c.mutation || id) || [])[1]}.`;
  else if (p && p.set) s = `In the response of ${p.endpoint}, ${p.set.map((x) => `\`${x.path}\` is set to ${JSON.stringify(x.value)}`).join(', ')}.`;
  else if (p && p.rowField) s = `In the first row of the list, \`${p.rowField.field}\` is set to ${JSON.stringify(p.rowField.value)}.`;
  else if (p && p.status) s = `The request ${p.endpoint} fails with HTTP ${p.status}.`;
  else if (p && p.body !== undefined) s = `The response of ${p.endpoint} is replaced by another body.`;
  else if (acts.length) s = 'All requests return their recorded normal responses.';
  else s = `Candidate "${id}".`;
  if (acts.length && c.kind !== 'click-then') s += ` Then the user performs: ${acts.join('; ')}.`;
  if ((c.mockedWrites || []).length) s += ` Nothing was sent to the backend: the tool itself answered ${c.mockedWrites.join(', ')} with a synthetic success${c.commitEvidence?.syntheticId ? ' including a simulated identifier' : ''}, so content that depends on the real answer may be missing.`;
  return { summary: s, requestAtAction, endpoint: key || null, actions: acts, proposerNote: p && p.why ? p.why : null };
}

function cleanText(value, limit = 180) {
  return String(value || '').replace(/\s+/g, ' ').trim().slice(0, limit);
}

function requestTimeline(trace) {
  return (trace?.requests || []).map((r, index) => ({
    index: index + 1,
    step: r.step,
    endpoint: r.key,
    status: r.status,
    via: r.via,
    background: !!r.background,
    hold: r.hold,
    deliveredAtStep: r.deliveredAtStep,
    finishedAtStep: r.finishedAtStep,
    repeatedPending: !!r.repeatedPending,
    cancelled: !!r.cancelled,
  }));
}

function visibleTimeline(trace) {
  return (trace?.checkpoints || []).map((cp, index) => ({
    step: index + 1,
    image: cp.image,
    outcome: cp.outcome || null,
    treeHash: cp.treeHash || null,
    hash: cp.hash || null,
    units: cp.units || [],
    messages: cp.messages || [],
    guard: cp.guard || null,
    ux: cp.ux || null,
  }));
}

function writeDepthPackets(reviewRoot, folder) {
  if (!fs.existsSync(path.join(folder, 'results.json'))) return 0;
  const results = JSON.parse(fs.readFileSync(path.join(folder, 'results.json'), 'utf8'));
  const graph = JSON.parse(fs.readFileSync(path.join(folder, 'graph.json'), 'utf8'));
  const pairs = (results.pairs || []).filter((p) => ['observed', 'candidate', 'guarded'].includes(p.status));
  if (!pairs.length) return 0;
  const rows = new Map();
  for (const reportPath of [path.join(folder, 'render/report.json'), path.join(folder, 'llm/render/report.json')]) {
    if (!fs.existsSync(reportPath)) continue;
    for (const page of JSON.parse(fs.readFileSync(reportPath, 'utf8'))) {
      for (const row of page.candidates || []) rows.set(row.id, row);
    }
  }
  const route = graph.route;
  const slug = route.replace(/[^a-zA-Z0-9]+/g, '_').replace(/^_|_$/g, '') || 'root';
  const edges = new Map([...(graph.edges || []), ...(graph.supplemental || [])].map((e) => [e.id, e]));
  const rules = JSON.parse(fs.readFileSync(path.join(reviewRoot, 'preview/run/ux-rules.json'), 'utf8')).rules.map((r) => r.ruleId);
  const pdir = path.join(reviewRoot, 'preview/run/transition-packets');
  for (const file of fs.readdirSync(pdir)) if (file.startsWith('DR-')) fs.unlinkSync(path.join(pdir, file));
  const packets = [];
  const ledgerPath = path.join(reviewRoot, 'preview/run/transition-review-ledger.json');
  const ledger = fs.existsSync(ledgerPath) ? JSON.parse(fs.readFileSync(ledgerPath, 'utf8')) : { entries: [] };
  ledger.entries = (ledger.entries || []).filter((e) => !String(e.transitionId).startsWith('DR-'));
  let index = 0;
  for (const pair of pairs) {
    const armRows = {};
    const traces = {};
    for (const arm of ['control', 'probe']) {
      const row = rows.get('transition:' + pair[arm]);
      if (!row?.trace) break;
      armRows[arm] = row;
      traces[arm] = row.trace;
    }
    if (!traces.control || !traces.probe) continue;
    index += 1;
    const tid = `DR-${String(index).padStart(4, '0')}`;
    const images = [];
    const copyArm = (arm) => (traces[arm].checkpoints || []).map((cp, stepIndex) => {
      if (!cp.image) return null;
      const prefix = pair.origin === 'llm' ? 'llm/' : '';
      const source = path.join(folder, prefix, 'render', slug, cp.image);
      if (!fs.existsSync(source)) return null;
      const target = `depth-${tid.slice(3)}-${arm}-${stepIndex + 1}.png`;
      fs.copyFileSync(source, path.join(pagesDir, target));
      const ref = `pages/${target}`;
      if (!images.includes(ref)) images.push(ref);
      return ref;
    });
    const controlImages = copyArm('control');
    const probeImages = copyArm('probe');
    if (!images.length) continue;
    const pathEdges = (pair.path || []).map((eid, i) => {
      const edge = edges.get(eid) || {};
      return { step: i + 1, edgeId: eid, source: edge.source || null, action: edge.action || null, to: edge.to || null };
    });
    const actions = pathEdges.map((e) => e.action?.click || e.source || e.edgeId);
    const visibleDiff = [];
    const maxSteps = Math.max(traces.control.checkpoints?.length || 0, traces.probe.checkpoints?.length || 0);
    for (let i = 0; i < maxSteps; i += 1) {
      const a = traces.control.checkpoints?.[i] || null;
      const b = traces.probe.checkpoints?.[i] || null;
      const fields = [];
      for (const field of ['outcome', 'hash', 'treeHash', 'guard']) {
        if (JSON.stringify(a?.[field] ?? null) !== JSON.stringify(b?.[field] ?? null)) fields.push(field);
      }
      if (JSON.stringify(a?.units || []) !== JSON.stringify(b?.units || [])) fields.push('units');
      if (JSON.stringify(a?.messages || []) !== JSON.stringify(b?.messages || [])) fields.push('messages');
      if (fields.length) visibleDiff.push({ step: i + 1, fields, control: { outcome: a?.outcome, units: a?.units, guard: a?.guard }, probe: { outcome: b?.outcome, units: b?.units, guard: b?.guard } });
    }
    const guard = traces.probe.checkpoints?.map((cp, i) => cp.guard ? { step: i + 1, ...cp.guard } : null).find(Boolean) || null;
    const actionTypes = [];
    if (/query|older query|retry|chose/.test(String(pair.reason))) actionTypes.push('query');
    if (pair.endpoint && /^(POST|PUT|PATCH|DELETE) /.test(pair.endpoint)) actionTypes.push('submit');
    if (guard) actionTypes.push('operation');
    const transition = {
      id: tid,
      type: 'depth-comparison',
      pageId: slug,
      action: `${pair.control} 对照 / ${pair.probe} 实验：${cleanText(pair.reason, 120)}`,
      confidence: 'trace-backed',
      depth: {
        route, controlId: pair.control, probeId: pair.probe,
        endpoint: pair.endpoint, status: pair.status, reason: pair.reason,
        path: pair.path, relation: pair.relation, mode: pair.mode,
      },
    };
    const packet = {
      schemaVersion: 1,
      transitionId: tid,
      reviewPriority: 'depth-comparison',
      goalContext: [],
      transition,
      assertions: [],
      imagesToInspect: images,
      frozenPages: [],
      reviewRules: rules,
      interactionLogic: {
        actionTypes: [...new Set(actionTypes)],
        checks: [
          '请求加载中或加载失败时，确认、提交、保存类按钮是否仍可点击，并给出与当前状态无关的校验提示',
          '请求尚未结束时，同一操作或同一行按钮是否能重复发出写请求',
          '列表加载中再次点击查询、重置或切换筛选，是否可能出现新响应先返回、旧响应后返回覆盖新结果',
        ],
      },
      depthEvidence: {
        page: route,
        controlId: pair.control,
        probeId: pair.probe,
        endpoint: pair.endpoint,
        operationPath: pathEdges,
        control: { screenshots: controlImages, checkpoints: visibleTimeline(traces.control), requests: requestTimeline(traces.control), actionErrors: armRows.control.actionErrors || [] },
        probe: { screenshots: probeImages, checkpoints: visibleTimeline(traces.probe), requests: requestTimeline(traces.probe), actionErrors: armRows.probe.actionErrors || [] },
        visibleDifference: visibleDiff,
        guard,
        rootCause: {
          page: route,
          endpoint: pair.endpoint,
          operations: actions,
          phenomenon: cleanText(pair.reason, 120),
        },
      },
      instructions: [
        '必须实际读取 imagesToInspect 中两组逐步截图的 PNG 像素；同一编号分别对应对照组和实验组。',
        '把 control 与 probe 的每一步请求时序、截图、操作错误和受限原因对齐检查；不要只看最后一张图。',
        '只有两组证据能证明同一可观察原因时才能报 finding；请求无法隔离、动作不完整或证据不足时不能推断产品问题。',
        '重点核查：加载中或失败时提交类按钮仍可点击且只给无关校验提示；请求未结束时重复写；查询/重置/筛选并发导致旧响应覆盖新结果。',
        'finding 必须新增 depthTrace，原样抄入 depthEvidence 的 controlId、probeId、endpoint、operationPath，并在 screenshots 中引用本包实际检查过的图片；evidence 同时引用对应截图，并沿用该根因的 issueKey。',
      ],
      requiredOutput: {
        verdict: ['pass', 'finding', 'insufficient-evidence', 'needs-runtime-check'],
        depthFindingTrace: ['depthTrace.controlId', 'depthTrace.probeId', 'depthTrace.endpoint',
          'depthTrace.operationPath', 'depthTrace.screenshots'],
      },
    };
    fs.writeFileSync(path.join(pdir, `${tid}.json`), JSON.stringify(packet, null, 2) + '\n');
    packets.push(transition);
    ledger.entries.push({ transitionId: tid, status: 'pending', findings: [] });
  }
  // Always persist the ledger after removing stale DR-* entries. An empty
  // depth result must not leave queued packets that no longer exist on disk.
  fs.writeFileSync(ledgerPath, JSON.stringify(ledger, null, 2) + '\n');
  if (packets.length) {
    const transitionsPath = path.join(reviewRoot, 'preview/run/transitions.json');
    const doc = fs.existsSync(transitionsPath) ? JSON.parse(fs.readFileSync(transitionsPath, 'utf8')) : { transitions: [] };
    doc.transitions = [...(doc.transitions || []).filter((t) => !String(t.id).startsWith('DR-')), ...packets];
    fs.writeFileSync(transitionsPath, JSON.stringify(doc, null, 2) + '\n');
    const coveragePath = path.join(reviewRoot, 'preview/run/coverage-report.json');
    const coverage = fs.existsSync(coveragePath) ? JSON.parse(fs.readFileSync(coveragePath, 'utf8')) : { schemaVersion: 1 };
    coverage.transitionCoverage = { total: ledger.entries.length, reviewed: 0 };
    coverage.depthStepCoverage = { total: pairs.reduce((n, p) => n + p.path.length, 0), reviewed: 0 };
    fs.writeFileSync(coveragePath, JSON.stringify(coverage, null, 2) + '\n');
  }
  return packets.length;
}

const nodes = []; const causes = {}; let nStates = 0;
const byPage = new Map();
for (const run of String(opt.runs || '').split(',').filter(Boolean)) {
  const label = path.basename(path.resolve(run));
  for (const page of fs.readdirSync(run).sort()) {
    const rf = path.join(run, page, 'report.json');
    if (!fs.existsSync(rf) || !fs.statSync(path.join(run, page)).isDirectory()) continue;
    const rep = JSON.parse(fs.readFileSync(rf, 'utf8'));
    if (!byPage.has(page)) byPage.set(page, { route: rep.route, shots: [], assertions: [], hasBase: false });
    const node = byPage.get(page);
    const rel = fs.existsSync(path.join(run, 'relations.json')) ? (JSON.parse(fs.readFileSync(path.join(run, 'relations.json'), 'utf8')).pages.find((p) => p.route === rep.route) || { findings: [] }).findings : [];
    const pairs = require('./commit-evidence').pairs(rep.candidates || []);
    const cand = new Map((rep.candidates || []).map((c) => [c.id, c]));
    for (const s of rep.states) {
      const isBase = s.id === 'baseline';
      if (isBase && node.hasBase) continue;
      if (!isBase && select && !select.has(`${label}/${page}/${s.id}`)) continue;
      const png = path.join(run, page, `${s.id}.png`);
      if (!fs.existsSync(png)) continue;
      const lab = isBase ? '正常态' : `${label}-${s.id}`;
      const file = `${page}--${lab}.png`;
      fs.copyFileSync(png, path.join(pagesDir, file));
      const html = path.join(run, page, `${s.id}.html`);
      if (!opt['images-only'] && fs.existsSync(html)) fs.copyFileSync(html, path.join(pagesDir, `${page}--${lab}.html`));
      node.shots.push({ file: `pages/${file}`, label: lab });
      if (isBase) { node.hasBase = true; continue; }
      nStates += 1;
      const from = s.from.map((id) => cand.get(id)).filter(Boolean);
      const first = from[0] || { id: s.from[0] };
      const d = describe(first);
      const reached = from.filter((c) => c.target).map((c) => ({ target: c.target, reached: c.targetReached }));
      node.assertions.push({ scene: lab, ok: reached.length ? reached.some((r) => r.reached) : true });
      causes[`pages/${file}`] = {
        summary: d.summary, endpoint: d.endpoint, actions: d.actions, proposerNote: d.proposerNote,
        alsoReachedBy: from.slice(1, 6).map((c) => describe(c).summary),
        observedDifference: {
          differsBy: s.differsBy || [],
          contentNewlyShown: [...new Set(from.flatMap((c) => c.units || []))].slice(0, 12).map(unitText),
          contentNoLongerShown: [...new Set(from.flatMap((c) => c.lost || []))].slice(0, 12).map(unitText),
          messagesOnScreen: s.toasts || [],
          ...(pairs.has(first.id) ? { sameFormComparison: pairs.get(first.id) } : {}),
          ...(d.requestAtAction ? { requestAtAction: d.requestAtAction } : {}),
          ...(first.commitEvidence ? { submit: first.commitEvidence } : {}),
          actionErrors: s.actionErrors || [],
        },
        intendedTarget: reached.length ? reached.map((r) => `${unitText(r.target.split(/\s+/)[0])}: ${r.reached ? 'visible' : 'NOT visible'}`) : [],
        programFindings: (s.problems || []).map((p) => `${p.check}: ${p.detail}`).concat(require('./task-impact').forState(rel, s.id)),
      };
    }
  }
}
for (const [page, n] of byPage) nodes.push({ id: page, title: n.route, screenshots: n.shots, assertions: n.assertions, jumpNote: '', returnNote: '', outgoing: 0 });
fs.writeFileSync(path.join(runDir, 'interaction-bundle.json'), JSON.stringify({ schemaVersion: 1, nodes, edges: [], actions: [], unmatchedVisualState: [], candidates: [] }, null, 2) + '\n');
fs.writeFileSync(path.join(runDir, 'state-causes.json'), JSON.stringify(causes, null, 2) + '\n');

// The original script turns the bundle into transition packets and the review ledger.
const r = spawnSync('python3', [path.join(SKILL, 'scripts/review_method.py'), '--root', out], { encoding: 'utf8' });
if (r.status !== 0) { console.error(r.stderr || r.stdout); process.exit(1); }
let withCause = 0;
const pdir = path.join(runDir, 'transition-packets');
for (const f of fs.readdirSync(pdir)) {
  const p = JSON.parse(fs.readFileSync(path.join(pdir, f), 'utf8'));
  const to = p.imagesToInspect[p.imagesToInspect.length - 1];
  p.frozenPages = opt['images-only'] ? [] : p.imagesToInspect.map((x) => x.replace(/\.png$/, '.html')).filter((x) => fs.existsSync(path.join(out, 'preview', x)));
  if (!opt['no-cause'] && causes[to]) {
    p.cause = causes[to];
    p.instructions.push(
      'The first image is the normal page. The second image is the same page in the situation described in `cause`: the cause is known and exact, it is what was done to the page.',
      'Judge the reaction of the page to this cause. Can the user tell what happened? Does what is shown match what really happened (a failed request must not look like "no data" or like loading forever)? Is there a way forward (retry, back, close)?',
      '`cause.observedDifference` is what the program measured between the two pages; `cause.programFindings` are problems the program checks already reported. Confirm or refute them with what you see, and look for what they cannot see.',
      'The page runs on replayed recordings: a write (create, edit, delete) does not change what later requests return. Do not report "the list did not change after a successful write"; do judge the feedback of the write itself (message, button state, dialog closing).',
      'Report only problems of the product. A value that the cause itself set (for example the long text) is test input, not a problem; how the page copes with it is what counts.',
    );
    withCause += 1;
  }
  fs.writeFileSync(path.join(pdir, f), JSON.stringify(p, null, 2) + '\n');
}
let depthPackets = 0;
if (depthDir) depthPackets = writeDepthPackets(out, depthDir);
console.log(`pages=${nodes.length} states=${nStates} packets=${fs.readdirSync(pdir).length} depthPackets=${depthPackets} withCause=${withCause} -> ${out}`);
