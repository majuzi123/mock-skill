#!/usr/bin/env node
'use strict';

// Relation checks between page states whose cause is known (no LLM).
//
// For every recorded endpoint the renderer builds the same situations: the request never returns
// (pending), fails (http500), is refused (http403), or returns an empty list (empty). The cause of
// each state is therefore known, and so is a relation that should hold: situations with different
// causes should not look the same to the user. A violated relation is a suspected issue.
//   no-reaction                 a failed request leaves the page identical to the normal page
//   failure-looks-like-loading  a failed request looks identical to a request still in progress
//   failure-looks-like-empty    a failed request looks identical to "there is no data"
//   loading-looks-like-empty    a request in progress looks identical to "there is no data"
//   forbidden-looks-like-error  "no permission" looks identical to a server error
// "Identical" is the renderer's state identity: same structure, same text, same pixels.
//
// Usage: node relations.js --run <dir> [--out file.json]
//   <dir> is searched for report.json files that carry a "states" list (one per rendered page).

const fs = require('fs');
const path = require('path');

const LEVEL = { 'no-reaction': 'medium', 'failure-looks-like-loading': 'high', 'failure-looks-like-empty': 'high', 'loading-looks-like-empty': 'medium', 'forbidden-looks-like-error': 'low', 'empty-access-not-found': 'medium' };

function showsNotFound(state) {
  const text = state?.text || '';
  return (/\b404\b/.test(text) || /(?:\/|#)404(?:[?#/]|$)/.test(state?.finalUrl || '')) &&
    /页面不存在|页面未找到|page not found/i.test(text) &&
    !/暂无权限|无访问权限|没有权限|无可用菜单|权限不足|access denied|no permission/i.test(text);
}

// Reports written before the "key"/"mutation" fields existed: recover them from the candidate id.
function situationOf(c) {
  if (c.hasActions) return null;
  // "timeout": the request never returns and the time limit of the page has passed. Without such a limit nothing
  // happened that the page could react to, and the candidate says nothing.
  if (c.mutation === 'timeout') return c.timedOutAfter ? { key: c.key, sit: 'timeout' } : null;
  if (c.key && c.mutation && c.source === 'checklist') return { key: c.key, sit: c.mutation === 'body' ? 'empty' : c.mutation };
  const m = /^(pending|http500|http403|empty) (\S+ \S+)/.exec(c.id);
  return m && (c.source === 'checklist' || !c.source) ? { key: m[2], sit: m[1] } : null;
}

// Images can differ even when a pending and a completed empty list
// show the same zero total. Keep both screenshots and qualify the claim.
function sameZeroTotal(rep, pending, empty, key) {
  const base = rep.states.find(s => s.id === 'baseline');
  if (!rep.stable || !(base?.checks?.paginationTotal > 0) || base.checks.busy !== false ||
      !(rep.seeds || []).some(x => x.key === key && x.status >= 200 && x.status < 300)) return false;
  const start = base.finalUrl || rep.finalUrl;
  const states = [pending,empty].map(x => rep.states.find(s => s.id === x.state));
  return !!start && states.every((s,i) => {
    const id = i ? empty.id : pending.id;
    const trials = rep.candidates.filter(c => c.id === id);
    const c = trials[0];
    return s && trials.length === 1 && c.source === 'checklist' && c.key === key &&
      (i ? c.kind === 'empty' && c.mutation === 'body' : c.mutation === 'pending') &&
      !c.hasActions && !c.actionErrors?.length && !c.skippedActions?.length &&
      (c.outcome === 'new:' + s.id || c.outcome === 'merged:' + s.id) &&
      s.finalUrl === start && s.hash && s.hash === states[0].hash && s.treeHash && s.treeHash === states[0].treeHash &&
      s.checks?.paginationTotal === 0 && s.checks.busy === false && s.checks.tableRows === 0 &&
      !s.actionErrors?.length && !s.messages?.length && !s.toasts?.length && !s.errors?.length;
  });
}

function check(rep) {
  const stateOf = new Map();
  const notFound = new Set(rep.states.filter(showsNotFound).map(s => s.id));
  for (const s of rep.states) for (const f of s.from) stateOf.set(f, s.id);
  const byKey = new Map();
  for (const c of rep.candidates || []) {
    const s = situationOf(c);
    if (!s) continue;
    if (!byKey.has(s.key)) byKey.set(s.key, []);
    byKey.get(s.key).push({ sit: s.sit, id: c.id, state: stateOf.get(c.id) });
  }
  const findings = [];
  for (const [key, list] of byKey) {
    const of = (sit) => list.filter((x) => x.sit === sit && x.state);
    const pending = of('pending')[0]; const empties = of('empty');
    const failures = [...of('http500'), ...of('http403'), ...of('timeout')];
    // the endpoint feeds something visible when at least one situation changes the page
    const visible = list.some((x) => x.state && x.state !== 'baseline');
    const add = (relation, items, state, note) => findings.push({ relation, level: relation === 'no-reaction' && !visible ? 'low' : LEVEL[relation], endpoint: key, situations: items.map((x) => x.sit), candidates: items.map((x) => x.id), state, endpointVisible: visible, note });
    const explained = new Set();
    const silent = failures.filter((x) => x.state === 'baseline');
    if (silent.length) { add('no-reaction', silent, 'baseline', visible ? 'The page is the same as when the request succeeds.' : 'No situation of this endpoint changes the page: its data is not shown on first load, and its failure is not announced.'); silent.forEach((x) => explained.add(x.id)); }
    const rest = failures.filter((x) => x.state !== 'baseline');
    if (pending && pending.state !== 'baseline') {
      const hit = rest.filter((x) => x.state === pending.state);
      if (hit.length) { add('failure-looks-like-loading', hit, pending.state, 'After the request has failed the page still looks as if it were loading.'); hit.forEach((x) => explained.add(x.id)); }
    }
    for (const e of empties) {
      if (e.state === 'baseline') continue;
      if (!notFound.has('baseline') && notFound.has(e.state) &&
          /^empty \S+ \S+/.test(e.id) && /(?:[./_-](?:menus?|routes?|permissions?|authorities|roles))\b/i.test(e.id)) {
        add('empty-access-not-found', [e], e.state, '菜单、路由或权限数据成功返回空列表，页面却显示 404 页面不存在。');
      }
      const hit = rest.filter((x) => x.state === e.state);
      if (hit.length) { add('failure-looks-like-empty', hit, e.state, `Same page as the empty list (${e.id}).`); hit.forEach((x) => explained.add(x.id)); }
      if (pending && pending.state === e.state) add('loading-looks-like-empty', [pending], e.state, `Same page as the empty list (${e.id}).`);
    }
    if (pending && pending.state !== 'baseline' && !empties.some(e => e.state === pending.state)) {
      const match = empties.find(e => e.state !== 'baseline' && sameZeroTotal(rep,pending,e,key));
      if (match) {
        add('loading-looks-like-empty', [pending], pending.state,
          '正常页分页总数大于零。请求等待中和返回空列表时分页均显示零条，未检测到加载指示或提示。两次页面文字和结构相同，截图有差异。');
        Object.assign(findings.at(-1), {comparedState:match.state, comparedCandidate:match.id});
      }
    }
    const e500 = of('http500')[0]; const e403 = of('http403')[0];
    if (e500 && e403 && e500.state === e403.state && !explained.has(e500.id) && !explained.has(e403.id)) add('forbidden-looks-like-error', [e403], e403.state, 'Same page as the server error.');
  }
  const impacts = require('./task-impact').interruption(rep, stateOf, showsNotFound);
  for (const impact of impacts) {
    // An identical loading state already explains the same candidate.
    if (impact.relation === 'failed-list-still-loading') {
      const existing = findings.find(f=>f.endpoint===impact.endpoint && f.relation==='failure-looks-like-loading' &&
        impact.observations.some(o => o.state === f.state && f.candidates.includes(o.candidate)));
      if (existing) {
        existing.note += ' ' + impact.note;
        existing.observations = impact.observations;
        existing.loadingObservation = impact.note;
        continue;
      }
    }
    if (impact.relation.startsWith('server-error-to-')) {
      const other = findings.findIndex(f => f.endpoint === impact.endpoint &&
        f.state === impact.state && f.relation === 'forbidden-looks-like-error');
      if (other !== -1) {
        const [same] = findings.splice(other,1);
        impact.note += ' HTTP 403 时页面表现相同。';
        impact.candidates.push(...same.candidates);
        impact.situations.push(...same.situations);
        for (const candidate of same.candidates) impact.observations.push({candidate, state:same.state});
      }
    }
    findings.push(impact);
  }
  const pairs = require('./commit-evidence').pairs(rep.candidates || []);
  for (const c of rep.candidates || []) {
    const pair = pairs.get(c.id);
    if (c.loadingAfterResponseMs >= 1500 && stateOf.has(c.id) && !c.hasActions && c.key &&
        ['body','http500','http403'].includes(c.mutation) &&
        !findings.some(f => (f.relation === 'failure-looks-like-loading' && f.candidates.includes(c.id)) ||
          f.observations?.some(o => o.candidate === c.id))) {
      findings.push({ relation:'loading-after-response', level:'medium', state:stateOf.get(c.id),
        endpoint:c.key, candidates:[c.id], endpointVisible:true, situations:[c.mutation],
        note:'接口已返回且网络空闲，仍连续观察到加载指示至少 ' + c.loadingAfterResponseMs +
          ' 毫秒（页面时钟）。需确认是否能够自行恢复。' });
    }
    if (pair && c.id === pair.failureId && pair.http500.successMessage && stateOf.has(c.id)) {
      findings.push({ relation: 'success-on-write-error', level:'high', state:stateOf.get(c.id),
        endpoint:pair.endpoint, candidates:[c.id], control:pair.controlId, endpointVisible:true,
        situations:['mock-success','http500'], note:'同一提交操作在模拟成功和写请求返回 HTTP 500 后均出现成功文案。需核对提示对应的操作。' });
    }
    if (c.requestActivity) {
      const current = rep.states.find(s => s.id === stateOf.get(c.id));
      const loop = require('./request-activity').finding(c, current, rep.states.find(s => s.id === 'baseline'));
      if (loop) findings.push(loop);
    }
    const item = require('./commit-evidence').finding(c);
    if (item && stateOf.has(c.id)) findings.push({ ...item, state: stateOf.get(c.id) });
  }
  return findings;
}

function reports(dir, out = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) reports(p, out);
    else if (e.name === 'report.json') { try { const r = JSON.parse(fs.readFileSync(p, 'utf8')); if (Array.isArray(r.states) && r.route) out.push({ file: p, rep: r }); } catch (err) { /* not a page report */ } }
  }
  return out;
}

function main() {
  const opt = {};
  const argv = process.argv.slice(2);
  for (let i = 0; i < argv.length; i += 1) if (argv[i].startsWith('--')) { opt[argv[i].slice(2)] = argv[i + 1] && !argv[i + 1].startsWith('--') ? argv[i += 1] : true; }
  if (!opt.run) { console.error('usage: node relations.js --run <dir> [--out file.json]'); process.exit(2); }
  const pages = [];
  for (const { file, rep } of reports(path.resolve(opt.run)).sort((a, b) => a.file.localeCompare(b.file))) {
    const findings = check(rep).map((f) => ({ ...f, screenshot: path.join(path.dirname(file), `${f.state}.png`) }));
    pages.push({ report: file, route: rep.route, stable: rep.stable, findings });
    console.log(`${path.relative(path.resolve(opt.run), path.dirname(file))} ${rep.route}: ${findings.length} finding(s)`);
    for (const f of findings) console.log(`  [${f.level}] ${f.relation}: ${f.endpoint} (${f.situations.join(', ')}) -> ${f.state}`);
  }
  const count = {};
  for (const p of pages) for (const f of p.findings) count[`${f.level} ${f.relation}`] = (count[`${f.level} ${f.relation}`] || 0) + 1;
  console.log(`total: ${JSON.stringify(count)}`);
  if (opt.out) fs.writeFileSync(opt.out, JSON.stringify({ pages, count }, null, 1) + '\n');
}

module.exports = { check };
if (require.main === module) main();
