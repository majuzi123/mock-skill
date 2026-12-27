'use strict';

// Judge only what a user could observe. The runtime never reads project names,
// reference cases, or the priority assigned before a candidate ran.
function loginPath(url) {
  try {
    const { pathname, hash } = new URL(url);
    const route = /^#!?\//.test(hash) ? hash.split('?')[0] : pathname;
    return /(?:^|\/)(?:login|log-in|sign-in|signin)\/?$/i.test(route);
  } catch { return false; }
}

// A technical message and a return to login are one observation. Only
// annotate the original cause of this state, never another merged trial.
function explainLoginReturn(rep) {
  const base = rep.states.find(s => s.id === 'baseline');
  const start = base?.finalUrl || rep.finalUrl;
  if (!rep.stable || !start || loginPath(start) || !base?.checks?.textLen) return;
  const candidates = new Map();
  for (const c of rep.candidates) candidates.set(c.id, candidates.has(c.id) ? null : c);
  const ok = new Set(rep.seeds.filter(r => r.status >= 200 && r.status < 300).map(r => r.key));
  for (const s of rep.states) {
    const c = candidates.get(s.from[0]);
    if (!c || s === base || c.hasActions || c.actionErrors?.length || c.skippedActions?.length ||
        s.actionErrors?.length || c.outcome !== 'new:' + s.id || !ok.has(c.key) || c.mutation !== 'body' ||
        c.requestActivity?.count !== 1 || c.requestActivity.baselineCount !== 1) continue;
    const empty = c.source === 'checklist' && c.kind === 'empty';
    if (!empty && !(c.source === 'shape' && c.kind === 'shape-null')) continue;
    if (!loginPath(s.finalUrl) || !/登\s*录|\blog\s*in\b|\bsign\s*in\b/i.test(s.text || '')) continue;
    const messages = s.messages || [];
    if (/登录已过期|会话已过期|session (?:has )?expired/i.test([s.text,...messages].join(' '))) continue;
    for (const p of s.problems || []) {
      if (p.check !== 'raw-value' || p.taskImpact || !p.at?.text || !messages.includes(p.at.text)) continue;
      p.taskImpact = 'invalid-data-to-login';
      p.detail += '。正常页可用，模拟' + (empty ? '空列表' : '字段为空值') +
        '后返回登录界面，原任务中断。未验证会话是否失效。';
    }
  }
}

function interruption(rep, stateOf, showsNotFound) {
  if (!rep.stable) return [];
  const states = new Map(rep.states.map(s => [s.id,s]));
  const base = states.get('baseline');
  const start = base?.finalUrl || rep.finalUrl;
  if (!base || !start || !base.checks?.textLen || loginPath(start) || showsNotFound(base)) return [];
  const ok = new Set((rep.seeds || []).filter(s => s.status >= 200 && s.status < 300).map(s=>s.key));
  const groups = new Map();
  for (const c of rep.candidates || []) {
    const s = states.get(stateOf.get(c.id));
    if (!ok.has(c.key) || !s || s === base || c.hasActions || c.actionErrors?.length ||
        c.skippedActions?.length || !s.checks || s.actionErrors?.length) continue;
    const serverError = c.source === 'checklist' && c.mutation === 'http500';
    const failed = serverError || (c.source === 'checklist' && (c.mutation === 'http403' ||
      (c.mutation === 'timeout' && c.timedOutAfter)));
    const badData = c.source === 'shape' && c.mutation === 'body' && c.kind === 'shape-null';
    if (!failed && !badData) continue;
    const add = (relation, note, level='high') => {
      // Different missing fields can be different bugs. Keep the causes
      // separate even if they remove exactly the same table.
      const cause = badData ? c.id : c.key;
      const key = JSON.stringify([relation,cause]);
      let group = groups.get(key);
      if (!group) {
        group = {relation, level, endpoint:c.key, endpointVisible:true, state:s.id,
          candidates:[], situations:[], observations:[], note};
        groups.set(key,group);
      }
      group.candidates.push(c.id);
      group.situations.push(c.mutation);
      group.observations.push({candidate:c.id,state:s.id,
        ...(c.loadingAfterResponseMs >= 1500 ? {loadingAfterResponseMs:c.loadingAfterResponseMs} : {})});
    };
    if (serverError && loginPath(s.finalUrl) && /登\s*录|\blog\s*in\b|\bsign\s*in\b/i.test(s.text || '') &&
        !/登录已过期|会话已过期|session (?:has )?expired/i.test([s.text,...(s.messages || [])].join(' '))) {
      add('server-error-to-login', '正常页可用。接口返回 HTTP 500 后页面转到登录界面，当前任务被中断。仅确认页面跳转，未验证会话是否失效。');
      continue;
    }
    if (serverError && showsNotFound(s)) {
      add('server-error-to-not-found', '正常页可用。接口返回 HTTP 500 后出现 404 页面不存在，用户无法继续原任务。');
      continue;
    }
    if (!s.finalUrl || s.finalUrl !== start) continue;
    // An error belonging to another candidate merged into this screen is
    // insufficient. Require the current trial's own script failure.
    const script = (s.from[0] === c.id && s.problems?.some(p=>p.check==='script-error')) ||
      c.problems?.some(p=>p.check==='script-error');
    if (badData && !script) continue;
    const rowsGone = base.checks.tableRows >= 2 && s.checks.tableRows === 0;
    const busy = base.checks.busy === false && s.checks.busy === true;
    if (badData && rowsGone) {
      add('script-error-lost-table', '响应字段为空值后出现新的脚本错误。正常页最多显示 ' +
        base.checks.tableRows + ' 行数据的表格，当前未见任何表格数据行。' + (busy ? '仍可见加载指示。' : ''));
    } else if (badData && busy) {
      add('script-error-with-loading', '响应字段为空值后出现新的脚本错误，采样时仍可见正常页没有的加载指示。需核实影响范围和恢复时间。','medium');
    } else if (failed && busy && rowsGone) {
      add('failed-list-still-loading', '请求失败后表格数据行消失，采样时仍可见加载指示。需核实后续是否自行恢复。','medium');
    }
  }
  return [...groups.values()];
}

// A review packet describes one screenshot. A grouped finding may have
// additional evidence in other states, which must never be attributed here.
function forState(findings, state) {
  const notes = [];
  for (const f of findings) {
    const observations = (f.observations || []).filter(o => o.state === state);
    if (f.state !== state && !observations.length) continue;
    const ids = new Set(f.state === state && !f.observations ? f.candidates : []);
    for (const o of observations) ids.add(o.candidate);
    if (f.state === state && f.relation === 'failure-looks-like-loading')
      for (const id of f.candidates) ids.add(id);
    const related = f.state !== state && f.loadingObservation;
    notes.push((related ? 'failed-list-still-loading' : f.relation) + ': ' +
      (related || f.note) + ' (' + [...ids].join(', ') + ')');
    for (const o of observations) if (o.loadingAfterResponseMs)
      notes.push(o.candidate + ' 响应完成且网络空闲后仍连续显示加载指示至少 ' +
        o.loadingAfterResponseMs + ' 毫秒（页面时钟）。');
  }
  return notes;
}

module.exports = { interruption, forState, explainLoginReturn };
